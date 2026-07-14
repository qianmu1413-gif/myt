"""
小红书注册流水线编排。

当前目标：
1. 现有云机注册新号前，优先走“设备侧一键新机（V3 同步 modifydev?cmd=2，异步 modifydev?cmd=2&isasync=true）”。
2. 如明确要求 fresh cloud，再兼容 create / import / copy 三种云机准备方式。
3. 保护已注册成功云机不被复用清数据。
4. 统一调用 xiaohongshu_register_optimized.py。
5. 注册前确保小红书安装层与应用数据都处于可清理、可注册状态。
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
from contextlib import AsyncExitStack
import inspect
import json
import os
import random
import re
import shlex
import threading
import subprocess
import sys
import time
import socket
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse
from uuid import uuid4

import requests
from sqlalchemy import select

from app.config import get_settings
from app.models.account import Account
from app.models.device import Device
from app.services.account_manager import AccountManager
from app.services.account_profile_observation_service import AccountProfileObservationService
from app.services.cache_service import cache_service
from app.services.content_reference_service import ContentReferenceService
from app.services.benfuip_api import (
    BenFuIPAPIError,
    BenFuIPConfigError,
    benfuip_line_health_key,
    build_benfuip_client_from_settings,
    _index_benfu_cityids,
    resolve_benfu_cityid,
    resolve_benfu_cityids_by_region,
)
from app.services.moyunteng_host_api import MoyuntengHostAPI
from app.services.moyunteng_endpoint_resolver import resolve_device_host, resolve_host_api_config
from app.services.moyunteng_v3_client import MoyuntengV3Client
from app.services.canghaiip_api import (
    CanghaiIPAPIError,
    CanghaiIPConfigError,
    build_canghaiip_client_from_settings,
)
from app.services.proxy_order_lease_service import ProxyOrderLeaseService
from app.services.xhs_app_backup_restore import (
    DEFAULT_BACKUP_PROFILE,
    DEFAULT_INCLUDE_EXTERNAL,
    XHSAppBackupRestoreService,
)
from app.services.samsung_device_generator import generate_samsung_device_info
from app.services import xhs_note_publish_runner
from app.services.xhs_publish_defaults import (
    DEFAULT_PUBLISH_ALBUM_NAME,
    DEFAULT_PUBLISH_REMOTE_ALBUM_DIR,
)
from app.services.xhs_note_publish_runner import (
    XHSNotePublishOptions,
    XHSNotePublishRuntime,
    run_xhs_environment_repair_sync,
)
from app.services.xhs_nurture_runner import (
    XHSNurtureOptions,
    XHSNurtureSearchTask,
    XHSNurtureRuntime,
    run_nurture,
)
from app.services.xhs_cloud_safety import (
    assert_cloud_safe_for_registration,
    is_registered_cloud,
    mark_registered_cloud,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
REG_LOG_DIR = PROJECT_ROOT / "run-logs" / "registrations"
REGISTER_BACKUP_ARCHIVE_DIR = PROJECT_ROOT / "小红书专属备份汇总" / "local_packed_backups"
RESULT_PREFIX = "RESULT_JSON:"
OPTIMIZED_SCRIPT_PATH = PROJECT_ROOT / "xiaohongshu_register_optimized.py"
XHS_PACKAGE = "com.xingin.xhs"
TARGET_SLOT_MAX = 7
DEVICE_FINGERPRINT_SNAPSHOT_REMOTE_PATH = "/data/local/tmp/moyunteng_last_device_fingerprint.json"
CANGHAI_PROXY_CACHE_FILE = PROJECT_ROOT / "canghaiip_proxies_2026-04-01.json"
CAPTCHA_AI_SETTINGS_FILE = PROJECT_ROOT / "run-logs" / "settings" / "register_captcha_ai.json"
POST_REGISTER_NURTURE_HEARTBEAT_SECONDS = 60.0
PROFILE_UPDATE_SCRIPT_PATH = PROJECT_ROOT / "xiaohongshu_update_profile.py"
SDCARD_CLEAR_DIRS = [
    "/sdcard/Android/data/com.xingin.xhs",
    "/storage/emulated/0/Android/data/com.xingin.xhs",
    "/sdcard/Android/obb/com.xingin.xhs",
    "/storage/emulated/0/Android/obb/com.xingin.xhs",
    "/sdcard/Android/media/com.xingin.xhs",
    "/storage/emulated/0/Android/media/com.xingin.xhs",
    "/sdcard/xhs",
    "/storage/emulated/0/xhs",
    "/sdcard/xiaohongshu",
    "/storage/emulated/0/xiaohongshu",
    "/sdcard/Download/moyunteng_account_profile",
    "/storage/emulated/0/Download/moyunteng_account_profile",
    "/sdcard/upload/xiaohongshu (1).apk",
    "/storage/emulated/0/upload/xiaohongshu (1).apk",
]
DEFAULT_XHS_INSTALL_APK = PROJECT_ROOT / "tmp" / "apk_inspect" / "xhs_base.apk"
XHS_ANDROID_ENV_PREFLIGHT_SCRIPT = PROJECT_ROOT / "tools" / "xhs_android_env_preflight.py"
MYT_V3_RUNTIME_FIX_SCRIPT = (
    PROJECT_ROOT / "selfbuilt-myt-image" / "rootfs" / "usr" / "local" / "bin" / "myt-v3-runtime-fix.sh"
)


def ensure_adb_path() -> None:
    current = os.environ.get("PATH", "")
    candidates = [
        "/opt/homebrew/bin",
        str(Path.home() / "Library/Android/sdk/platform-tools"),
        str(Path.home() / "Android/Sdk/platform-tools"),
        "/usr/local/bin",
    ]
    for candidate in candidates:
        if candidate and candidate not in current:
            current = f"{candidate}:{current}" if current else candidate
    os.environ["PATH"] = current


def default_jshook_command() -> str:
    shell_candidate = PROJECT_ROOT / "jshook"
    if shell_candidate.exists():
        return str(shell_candidate)
    py_candidate = PROJECT_ROOT / "jshook.py"
    if py_candidate.exists():
        return f"{sys.executable} {py_candidate}"
    return ""


def _is_truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "on", "ai", "openai", "hybrid"}


class XHSRegistrationPipeline:
    _DEFAULT_LOCAL_CAPTCHA_AI_URL = "http://127.0.0.1:18081/solve"
    _IMPORT_SEMAPHORES: Dict[int, asyncio.Semaphore] = {}
    _PREPARE_SEMAPHORES: Dict[int, asyncio.Semaphore] = {}
    _PROXY_ASSIGN_LOCKS: Dict[str, asyncio.Lock] = {}
    _IMPORT_SEMAPHORE_LOCK = threading.Lock()
    _PREPARE_SEMAPHORE_LOCK = threading.Lock()
    _PROXY_ASSIGN_LOCK = threading.Lock()
    _PROXY_QUALITY_FILE_LOCK = threading.Lock()
    _CAPTCHA_AI_SERVICE_LOCK = threading.Lock()
    _CAPTCHA_AI_SERVICE_PROCESS: Optional[subprocess.Popen] = None
    _PROXY_QUALITY_COOLDOWN_FILE = PROJECT_ROOT / ".cache" / "xhs_proxy_quality_cooldowns.json"

    @staticmethod
    def _load_register_captcha_ai_settings_sync() -> Dict[str, Any]:
        if not CAPTCHA_AI_SETTINGS_FILE.exists():
            return {}
        try:
            payload = json.loads(CAPTCHA_AI_SETTINGS_FILE.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _config_or_saved_value(config: Dict[str, Any], saved: Dict[str, Any], key: str) -> Any:
        value = config.get(key)
        if value not in (None, ""):
            return value
        return saved.get(key)

    def __init__(self, db: Any = None, event_callback: Optional[Callable[[Dict[str, Any]], Any]] = None):
        self.db = db
        self.event_callback = event_callback
        ensure_adb_path()
        self.settings = get_settings()
        host_api_config = resolve_host_api_config(timeout=max(int(self.settings.MYT_HOST_API_TIMEOUT), 45))
        self.host_api = MoyuntengHostAPI(
            host_api_config.base_url,
            timeout=int(host_api_config.timeout),
        )
        self.host_api_config = host_api_config
        self._log_file_path: Optional[Path] = None
        self._checkpoint_path: Optional[Path] = None
        self._checkpoint_state: Dict[str, Any] = {}
        self._allow_reuse_registered_cloud = False
        self._last_profile_update_context: Dict[str, Any] = {}
        resolved_host_ip = (
            getattr(host_api_config, "host_ip", "")
            or getattr(host_api_config, "canonical_host_ip", "")
            or urlparse(str(getattr(host_api_config, "base_url", "") or "")).hostname
            or self.settings.MYT_HOST_IP
            or ""
        )
        self._active_host_ip = str(resolved_host_ip).strip()

    def _assert_cloud_safe(self, name: Optional[str]) -> None:
        if self._allow_reuse_registered_cloud:
            return
        assert_cloud_safe_for_registration(
            name,
            host_api_url=self.host_api.base_url,
            host_ip=self._active_host_ip,
        )

    @classmethod
    def _get_import_semaphore(cls, limit: int) -> asyncio.Semaphore:
        normalized = max(1, int(limit))
        with cls._IMPORT_SEMAPHORE_LOCK:
            semaphore = cls._IMPORT_SEMAPHORES.get(normalized)
            if semaphore is None:
                semaphore = asyncio.Semaphore(normalized)
                cls._IMPORT_SEMAPHORES[normalized] = semaphore
            return semaphore

    @classmethod
    def _get_prepare_semaphore(cls, limit: int) -> asyncio.Semaphore:
        normalized = max(1, int(limit))
        with cls._PREPARE_SEMAPHORE_LOCK:
            semaphore = cls._PREPARE_SEMAPHORES.get(normalized)
            if semaphore is None:
                semaphore = asyncio.Semaphore(normalized)
                cls._PREPARE_SEMAPHORES[normalized] = semaphore
            return semaphore

    @classmethod
    def _get_proxy_assign_lock(cls, lock_key: str = "global") -> asyncio.Lock:
        loop_id = id(asyncio.get_running_loop())
        cache_key = f"{loop_id}:{str(lock_key or 'global').strip() or 'global'}"
        with cls._PROXY_ASSIGN_LOCK:
            lock = cls._PROXY_ASSIGN_LOCKS.get(cache_key)
            if lock is None:
                lock = asyncio.Lock()
                cls._PROXY_ASSIGN_LOCKS[cache_key] = lock
            return lock

    def _build_proxy_assign_lock_key(self, target: Dict[str, Any], config: Dict[str, Any]) -> str:
        provider = str(config.get("proxy_provider") or "benfuip").strip().lower()
        if str(config.get("proxy_endpoint") or "").strip():
            endpoint = str(config.get("proxy_endpoint") or "").strip()
            return f"manual:{provider}:{endpoint}"

        if provider == "benfuip":
            ipids = sorted(
                {
                    str(item).strip()
                    for item in self._normalize_text_list(config.get("benfuip_ipids"))
                    if str(item).strip()
                }
            )
            if ipids:
                return f"benfuip:ipids:{','.join(ipids)}"

        if provider == "canghaiip":
            order_ids = sorted({int(item) for item in self._normalize_int_list(config.get("canghaiip_order_ids"))})
            if order_ids:
                return "canghaiip:orders:" + ",".join(str(item) for item in order_ids)

        slot_index = self._resolve_proxy_context_slot_index(target, config)
        if slot_index is not None:
            return f"{provider}:slot:{int(slot_index)}"

        cloud_name = self._resolve_proxy_context_cloud_name(target, config)
        if cloud_name:
            return f"{provider}:cloud:{cloud_name}"

        device_name = str((target.get("cloud") or {}).get("name") or target.get("device_name") or "").strip()
        if device_name:
            return f"{provider}:device:{device_name}"
        return f"{provider}:global"

    @classmethod
    def _ensure_local_captcha_ai_service_sync(
        cls,
        service_url: str,
        *,
        timeout_seconds: float = 15.0,
    ) -> Dict[str, Any]:
        parsed = urlparse(str(service_url or "").strip())
        host = (parsed.hostname or "").strip().lower()
        if host not in {"127.0.0.1", "localhost"}:
            return {"started": False, "checked": False, "reason": "non_local_url"}

        health_url = f"{parsed.scheme or 'http'}://{host}:{parsed.port or 18081}/health"
        test_url = f"{parsed.scheme or 'http'}://{host}:{parsed.port or 18081}/test"

        def _healthcheck() -> Optional[Dict[str, Any]]:
            try:
                response = requests.get(health_url, timeout=5)
                if response.ok:
                    return response.json()
            except Exception:
                return None
            return None

        def _selftest() -> Optional[Dict[str, Any]]:
            try:
                response = requests.post(test_url, json={}, timeout=8)
                data = response.json() if response.content else {}
                return data if isinstance(data, dict) else {"success": False, "error": str(data)}
            except Exception as exc:
                return {"success": False, "error": f"self_test_failed: {exc}"}

        healthy = _healthcheck()
        if healthy and healthy.get("configured"):
            selftest = _selftest()
            if selftest and selftest.get("success"):
                return {"started": False, "checked": True, "health": healthy, "selftest": selftest}
            return {
                "started": False,
                "checked": True,
                "health": healthy,
                "selftest": selftest,
                "reason": f"self_test_failed:{(selftest or {}).get('error') or 'unknown'}",
            }

        service_script = PROJECT_ROOT / "xhs_captcha_ai_service.py"
        if not service_script.exists():
            return {"started": False, "checked": True, "reason": f"service_script_missing:{service_script}"}

        with cls._CAPTCHA_AI_SERVICE_LOCK:
            process = cls._CAPTCHA_AI_SERVICE_PROCESS
            if process is not None and process.poll() is not None:
                cls._CAPTCHA_AI_SERVICE_PROCESS = None
                process = None
            if process is None:
                log_path = PROJECT_ROOT / "run-logs" / "xhs_captcha_ai_service.auto.log"
                log_path.parent.mkdir(parents=True, exist_ok=True)
                log_handle = open(log_path, "a", encoding="utf-8")
                env = os.environ.copy()
                env.setdefault("PYTHONUNBUFFERED", "1")
                cls._CAPTCHA_AI_SERVICE_PROCESS = subprocess.Popen(
                    [sys.executable, str(service_script)],
                    cwd=str(PROJECT_ROOT),
                    env=env,
                    stdout=log_handle,
                    stderr=subprocess.STDOUT,
                    start_new_session=True,
                )

        deadline = time.time() + max(timeout_seconds, 3.0)
        while time.time() < deadline:
            healthy = _healthcheck()
            if healthy and healthy.get("configured"):
                selftest = _selftest()
                if selftest and selftest.get("success"):
                    return {"started": True, "checked": True, "health": healthy, "selftest": selftest}
                return {
                    "started": True,
                    "checked": True,
                    "health": healthy,
                    "selftest": selftest,
                    "reason": f"self_test_failed:{(selftest or {}).get('error') or 'unknown'}",
                }
            time.sleep(0.5)

        return {"started": True, "checked": True, "reason": "health_timeout", "health": _healthcheck()}

    async def run(self, config: Dict[str, Any], device: Optional[Any] = None) -> Dict[str, Any]:
        config = dict(config or {})
        self._allow_reuse_registered_cloud = bool(config.get("allow_reuse_registered_cloud"))
        label = self._build_log_label(config, device)
        self._log_file_path = self._resolve_log_file_path(config, label)
        self._checkpoint_path = self._resolve_checkpoint_path(config, label, device) if self._resume_enabled(config) else None
        self._checkpoint_state = self._load_checkpoint_state() if self._checkpoint_path is not None else {"version": 1, "stages": {}}
        await self._stage(0, "开始执行小红书注册流水线")
        if self._checkpoint_path is not None:
            await self._log(f"断点续跑 checkpoint: {self._checkpoint_path}")
        if config.get("skip_cloud_safety_check"):
            await self._log("已忽略 skip_cloud_safety_check；已注册小红书云机保护为最高优先级", level="warning")
        if self._allow_reuse_registered_cloud:
            await self._log("已显式允许复用已备份并已清理的小红书云机，本次将跳过注册安全锁", level="warning")

        target = self._normalize_device(device)
        device_host_api_url = str(
            config.get("host_api_url")
            or config.get("moyunteng_host_api_url")
            or config.get("host_api_base_url")
            or ""
        ).strip()
        if isinstance(device, dict):
            device_host_api_url = str(
                device.get("host_api_url")
                or device.get("moyunteng_host_api_url")
                or device.get("host_api_base_url")
                or device_host_api_url
            ).strip()
        if device_host_api_url and device_host_api_url.rstrip("/") != str(self.host_api.base_url).rstrip("/"):
            with contextlib.suppress(Exception):
                await self.host_api.close()
            self.host_api = MoyuntengHostAPI(
                device_host_api_url,
                timeout=int(self.host_api_config.timeout),
            )
            parsed_host = urlparse(device_host_api_url).hostname or ""
            self._active_host_ip = str(config.get("host_ip") or parsed_host or self._active_host_ip).strip()
            await self._log(f"本次任务使用设备绑定宿主 API: {self.host_api.base_url}")
        elif str(config.get("host_ip") or "").strip():
            self._active_host_ip = str(config.get("host_ip") or "").strip()
        if target is None:
            target = self._checkpoint_get_target()
            if target:
                await self._log("检测到已有 checkpoint target，尝试断点续跑")
        created_fresh_cloud_name: Optional[str] = None
        selected_proxy: Optional[Dict[str, Any]] = None
        post_register_backup_result: Optional[Dict[str, Any]] = None
        post_register_profile_result: Optional[Dict[str, Any]] = None
        post_register_nurture_result: Optional[Dict[str, Any]] = None
        post_register_publish_result: Optional[Dict[str, Any]] = None
        order_lease_exit_stack = AsyncExitStack()
        leased_order_ids: set[int] = set()
        order_lease_owner_key: Optional[str] = None
        try:
            resume_registration_stage = self._checkpoint_get_success("registration")
            if resume_registration_stage:
                await self._log("检测到 registration 成功 checkpoint，跳过导入/注册，直接进入后续联动")
                checkpoint_target = self._checkpoint_get_target()
                if checkpoint_target:
                    old_target_name = str(((target or {}).get("cloud") or {}).get("name") or (target or {}).get("device_name") or "").strip()
                    new_target_name = str(((checkpoint_target.get("cloud") or {}).get("name") or checkpoint_target.get("device_name") or "")).strip()
                    if old_target_name and new_target_name and old_target_name != new_target_name:
                        await self._log(
                            f"断点续跑使用注册成功后的云机名: {new_target_name}（原绑定名 {old_target_name} 已改名）"
                        )
                    target = dict(checkpoint_target)
                if target is None:
                    raise RuntimeError("checkpoint 中缺少可复用 target，无法继续断点续跑")
                ready_result = await self._wait_for_device_ready(
                    target,
                    config,
                    allow_restart=True,
                    require_host_adb=True,
                )
                if not ready_result.get("success"):
                    raise RuntimeError(ready_result.get("error") or "断点续跑设备未就绪")
                script_result = dict(resume_registration_stage.get("data") or {})
                success = bool(script_result.get("success", True))
            elif config.get("use_fresh_cloud") and target is None:
                prepare_limit = max(
                    1,
                    int(
                        config.get("fresh_cloud_prepare_concurrency")
                        or config.get("fresh_cloud_import_concurrency")
                        or 1
                    ),
                )
                prepare_semaphore = self._get_prepare_semaphore(prepare_limit)
                await self._log(f"等待 fresh cloud 准备令牌（导入+起机并发上限 {prepare_limit}）")
                async with prepare_semaphore:
                    await self._stage(5, "准备 fresh cloud 导入")
                    target = await self._prepare_fresh_cloud(config)
                    created_fresh_cloud_name = str((target.get("cloud") or {}).get("name") or target.get("device_name") or "").strip() or None
                    await self._stage(15, "等待设备 ready")
                    ready_result = await self._wait_for_device_ready(
                        target,
                        config,
                        allow_restart=True,
                        require_host_adb=True,
                    )
                if not ready_result.get("success"):
                    raise RuntimeError(ready_result.get("error") or "设备未就绪")
                await self._run_new_device_environment_gate(
                    target,
                    config,
                    reason="新云机首次 ready",
                    require_xhs=False,
                    run_preflight=False,
                )
                self._checkpoint_mark_stage("fresh_cloud", status="success", data=target)
                self._checkpoint_set_target(target)
            elif target is None:
                raise RuntimeError("未提供现有设备，且未开启 fresh cloud")
            else:
                self._assert_cloud_safe(target.get("device_name"))
                await self._ensure_existing_target_started(target)
                await self._stage(15, "等待设备 ready")
                ready_result = await self._wait_for_device_ready(
                    target,
                    config,
                    allow_restart=True,
                    require_host_adb=True,
                )
                if not ready_result.get("success"):
                    raise RuntimeError(ready_result.get("error") or "设备未就绪")
                await self._run_new_device_environment_gate(
                    target,
                    config,
                    reason="现有云机启动 ready",
                    require_xhs=False,
                    run_preflight=False,
                )
                self._checkpoint_set_target(target)

            lease_order_ids = self._resolve_canghai_order_ids_for_lease(config, selected_proxy=selected_proxy)
            order_lease_owner_key = await self._ensure_order_leases(
                target=target,
                config=config,
                exit_stack=order_lease_exit_stack,
                label=label,
                leased_order_ids=leased_order_ids,
                order_ids=lease_order_ids,
                owner_key=order_lease_owner_key,
                resume_registration_stage=bool(resume_registration_stage),
            )
            if not resume_registration_stage:
                should_reset_app = bool(config.get("reset_app_before_register", True))
                should_reset_initial_fresh_cloud = bool(
                    config.get(
                        "reset_app_on_fresh_cloud_initial",
                        should_reset_app,
                    )
                )
                should_reset_after_switch_model = bool(
                    config.get(
                        "reset_app_after_switch_model",
                        should_reset_app,
                    )
                )
                should_reset_without_switch = bool(
                    config.get(
                        "reset_app_without_switch",
                        should_reset_app,
                    )
                )
                should_one_click_new_device = bool(
                    config.get(
                        "one_click_new_device_before_register",
                        not config.get("use_fresh_cloud"),
                    )
                )
                should_preclear_existing_before_prepare = bool(
                    config.get(
                        "preclear_existing_device_before_prepare",
                        (not config.get("use_fresh_cloud")) and should_reset_app,
                    )
                )

                if config.get("use_fresh_cloud") and should_reset_initial_fresh_cloud:
                    await self._stage(22, "新云机首次就绪后立即清理小红书数据")
                    await self._run_sync_device_operation_with_recovery(
                        target,
                        config,
                        "首次小红书数据清理",
                        self._preclear_xhs_data_sync,
                    )
                    await self._log("已在第一次打开小红书前完成小红书数据清理")
                elif config.get("use_fresh_cloud"):
                    await self._stage(22, "跳过首次小红书数据清理")
                    await self._log("已按配置跳过新云机首次小红书数据清理")
                elif should_preclear_existing_before_prepare:
                    await self._stage(22, "现有设备先清理原小红书数据")
                    await self._run_sync_device_operation_with_recovery(
                        target,
                        config,
                        "现有设备预清理",
                        self._preclear_xhs_data_sync,
                    )
                    await self._log("已对现有设备完成注册前预清理，避免旧号数据污染下一次注册")
                else:
                    await self._stage(22, "跳过现有设备预清理")
                    await self._log("已按配置跳过现有设备预清理")

                fresh_mode_for_switch = self._resolve_fresh_cloud_mode(config) if config.get("use_fresh_cloud") else ""
                should_switch_model = bool(
                    config.get(
                        "switch_model_after_prepare",
                        False if fresh_mode_for_switch == "create" else True,
                    )
                )
                single_switch_model_only = bool(
                    (not config.get("use_fresh_cloud"))
                    and config.get("single_switch_model_on_existing_device", True)
                )
                should_switch_model_before_one_click = bool(
                    (not config.get("use_fresh_cloud"))
                    and config.get("switch_model_before_one_click_on_existing_device", True)
                )
                switch_model_after_one_click = bool(
                    (not config.get("use_fresh_cloud"))
                    and config.get("switch_model_after_one_click_on_existing_device", True)
                )
                if single_switch_model_only and should_switch_model_before_one_click:
                    should_switch_model = False
                    switch_model_after_one_click = False
                if not config.get("use_fresh_cloud") and config.get("skip_switch_model_on_existing_device", False):
                    if int(config.get("_scheduler_job_attempt") or 1) > 1:
                        await self._log("快速重试模式：本次只清理小红书数据并复用上次已刷新的设备身份，跳过重复切机型")
                    should_switch_model = False
                    should_switch_model_before_one_click = False
                    switch_model_after_one_click = False

                if should_switch_model and not switch_model_after_one_click:
                    await self._stage(30, "切换机型刷新设备")
                    await self._switch_model_and_wait(target, config)
                elif should_switch_model and switch_model_after_one_click:
                    if single_switch_model_only:
                        await self._stage(30, "直接切换到候选机型完成一键新机")
                        await self._log("现有设备将直接切换到配置候选机型，并以核心身份变化作为一键新机成功标准，避免额外切机型拖慢效率")
                    else:
                        await self._stage(30, "一键新机后再切指定机型")
                        await self._log("现有设备将先执行一键新机，再强制切回指定机型，避免随机机型跑偏")
                else:
                    await self._stage(30, "跳过切换机型")
                    await self._log("按配置跳过切换机型，直接复用现有云机环境")

                one_click_baseline_snapshot: Optional[Dict[str, Any]] = None
                one_click_satisfied_by_transition = False
                if should_one_click_new_device and should_switch_model_before_one_click:
                    baseline_snapshot_result = await asyncio.to_thread(
                        self._capture_one_click_identity_snapshot_sync,
                        target,
                    )
                    if baseline_snapshot_result.get("success"):
                        one_click_baseline_snapshot = dict(baseline_snapshot_result.get("snapshot") or {})
                    dynamic_single_switch_model = bool(
                        config.get("dynamic_single_switch_model_selection", True)
                    )
                    transition_online_model: Dict[str, Any] = {}
                    if single_switch_model_only and dynamic_single_switch_model:
                        transition_local_model, transition_online_model = await self._resolve_dynamic_switch_model(
                            current_model=self._clean_text((one_click_baseline_snapshot or {}).get("model")),
                            config=config,
                        )
                    else:
                        transition_local_model = str(
                            (config.get("local_model") if single_switch_model_only else None)
                            or config.get("one_click_transition_local_model")
                            or ("SM-S721B_v9" if single_switch_model_only else "SM-F7410_v9")
                        ).strip()
                    if single_switch_model_only and one_click_baseline_snapshot:
                        current_model = self._clean_text(one_click_baseline_snapshot.get("model"))
                        if transition_local_model and self._local_model_matches_device_model(transition_local_model, current_model):
                            transition_local_model = self._resolve_non_same_local_model(
                                desired_model=transition_local_model,
                                current_model=current_model,
                                config=config,
                            )
                            if self._local_model_matches_device_model(transition_local_model, current_model):
                                transition_local_model, transition_online_model = await self._resolve_dynamic_switch_model(
                                    current_model=current_model,
                                    config=config,
                                )
                            else:
                                transition_online_model = {}
                            await self._log(
                                "当前云机已是目标机型，单次再切同机型可能只变 SIM 字段；"
                                f"本轮改为单次切换到备用候选机型 {transition_local_model}，避免二次切机型"
                            )
                    await self._stage(33, "一键新机前切换机型")
                    await self._switch_model_and_wait(
                        target,
                        config,
                        local_model_override=(transition_local_model or None),
                        current_model_hint=self._clean_text((one_click_baseline_snapshot or {}).get("model")),
                        stage_label=("一键新机前切换一次候选机型" if single_switch_model_only else "一键新机前切换到过渡机型"),
                    )
                    await self._log(
                        (
                            "已在一键新机前切换一次候选机型，优先用单次切机型完成核心身份刷新"
                            if single_switch_model_only
                            else f"已在一键新机前切到过渡机型 {transition_local_model}，提高核心设备字段完整变化概率"
                        )
                    )
                    if one_click_baseline_snapshot:
                        verify_deadline = time.monotonic() + max(
                            8,
                            int(config.get("one_click_new_device_verify_timeout_seconds") or 45),
                        )
                        verify_poll_seconds = max(
                            1.0,
                            float(config.get("one_click_new_device_verify_poll_seconds") or 3.0),
                        )
                        last_transition_diff: Dict[str, Any] = {}
                        transition_supplement_applied = False
                        while time.monotonic() < verify_deadline:
                            transition_snapshot_result = await asyncio.to_thread(
                                self._capture_one_click_identity_snapshot_sync,
                                target,
                            )
                            if transition_snapshot_result.get("success"):
                                transition_snapshot = dict(transition_snapshot_result.get("snapshot") or {})
                                transition_diff = self._diff_one_click_identity(
                                    one_click_baseline_snapshot,
                                    transition_snapshot,
                                )
                                last_transition_diff = transition_diff
                                if transition_diff.get("success"):
                                    one_click_satisfied_by_transition = True
                                    await self._log(
                                        (
                                            "单次切换目标机型后，IMEI、Android ID、Serial、IMSI 已变化；本轮跳过额外随机设备接口，直接进入注册准备。"
                                            if single_switch_model_only
                                            else "过渡机型切换后，IMEI、Android ID、Serial、IMSI 已变化；本轮跳过额外随机设备接口，提高一键新机效率。"
                                        )
                                    )
                                    break
                                can_patch_transition_fingerprint = (
                                    single_switch_model_only
                                    and not transition_supplement_applied
                                    and "android_id" in (transition_diff.get("changed_fields") or {})
                                    and "serial_number" in (transition_diff.get("changed_fields") or {})
                                    and any(
                                        field in (transition_diff.get("missing_required_fields") or [])
                                        for field in ("imei", "imsi", "iccid")
                                    )
                                )
                                if can_patch_transition_fingerprint:
                                    transition_supplement_applied = True
                                    supplement_result = await asyncio.to_thread(
                                        self._supplement_one_click_identity_sync,
                                        target,
                                        one_click_baseline_snapshot,
                                    )
                                    if supplement_result.get("success"):
                                        supplemented_snapshot = self._merge_supplemented_identity_snapshot(
                                            transition_snapshot,
                                            supplement_result,
                                        )
                                        supplemented_diff = self._diff_one_click_identity(
                                            one_click_baseline_snapshot,
                                            supplemented_snapshot,
                                        )
                                        last_transition_diff = supplemented_diff
                                        await self._log(
                                            "单次切机型后核心字段已变化，但仍有 SIM/指纹字段未更新；已调用官方指纹更新接口补齐 imei/imsi/iccid。",
                                            level="info",
                                        )
                                    if supplemented_diff.get("success"):
                                        one_click_satisfied_by_transition = True
                                        await self._log(
                                            "单次切机型身份校验已用官方补齐指纹通过: "
                                            + ", ".join(supplemented_diff.get("required_changed_fields") or []),
                                        )
                                        break
                                    else:
                                        await self._log(
                                            f"单次切机型补齐指纹失败: {supplement_result.get('error') or 'unknown'}",
                                            level="warning",
                                        )
                            await asyncio.sleep(verify_poll_seconds)
                        if not one_click_satisfied_by_transition and last_transition_diff:
                            strict_single_switch = single_switch_model_only and bool(
                                config.get("fail_if_single_switch_identity_unchanged", False)
                            )
                            await self._log(
                                (
                                    "切换机型后身份字段尚未稳定到位，按单次切机型策略停止。"
                                    if strict_single_switch
                                    else "切换机型后身份字段尚未稳定到位，继续进入官方随机设备接口补齐。"
                                )
                                + (
                                    f" 已变化={', '.join(last_transition_diff.get('required_changed_fields') or []) or '无'}"
                                    f" / 未变化={', '.join(last_transition_diff.get('missing_required_fields') or []) or '无'}"
                                ),
                                level="info",
                            )

                if should_one_click_new_device:
                    if one_click_satisfied_by_transition:
                        await self._stage(
                            35,
                            "单次切机型已完成设备刷新" if single_switch_model_only else "过渡机型切换已完成一键新机",
                        )
                        await self._log(
                            "已通过单次切换最终机型完成设备关键身份刷新，继续沿用同一台云机注册新号"
                            if single_switch_model_only
                            else "已通过切换过渡机型完成一键新机关键身份刷新，继续沿用同一台云机注册新号"
                        )
                        await self._run_new_device_environment_gate(
                            target,
                            config,
                            reason="切机型完成新设备身份刷新",
                            require_xhs=False,
                            run_preflight=bool(config.get("preflight_after_new_device_identity_refresh", False)),
                        )
                    elif single_switch_model_only and bool(config.get("fail_if_single_switch_identity_unchanged", False)):
                        await self._stage(35, "单次切机型身份校验失败")
                        raise RuntimeError("单次切换最终机型后身份字段未全部变化，已按配置停止，不执行额外一键新机")
                    else:
                        await self._stage(35, "现有设备执行一键新机")
                        await self._run_one_click_new_device(
                            target,
                            config,
                            baseline_snapshot=one_click_baseline_snapshot,
                        )
                        await self._log("已在原云机上完成设备侧一键新机，继续沿用同一台云机注册新号")
                        await self._run_new_device_environment_gate(
                            target,
                            config,
                            reason="一键新机",
                            require_xhs=False,
                            run_preflight=bool(config.get("preflight_after_new_device_identity_refresh", False)),
                        )
                else:
                    await self._stage(35, "跳过一键新机")
                    await self._log("已按配置跳过设备侧一键新机")

                if should_switch_model and switch_model_after_one_click and not single_switch_model_only:
                    await self._stage(38, "一键新机后切回指定机型")
                    await self._switch_model_and_wait(target, config)
                    await self._log("已在一键新机后切回指定机型，后续注册统一沿用固定外观环境")
                    await self._run_new_device_environment_gate(
                        target,
                        config,
                        reason="一键新机后切回机型",
                        require_xhs=False,
                        run_preflight=bool(config.get("preflight_after_new_device_identity_refresh", False)),
                    )

                await self._ensure_final_model_after_new_device(target, config)

                if should_switch_model:
                    if should_reset_after_switch_model:
                        await self._stage(40, "切换机型后再次清理小红书数据")
                        await asyncio.sleep(3)
                        await self._run_sync_device_operation_with_recovery(
                            target,
                            config,
                            "切换机型后二次清理",
                            self._preclear_xhs_data_sync,
                        )
                        await self._log("切换机型后已再次完成小红书数据清理，确保注册脚本首次打开前为干净状态")
                    else:
                        await self._stage(40, "跳过切换机型后二次清理")
                        await self._log("已按配置跳过切换机型后二次清理")
                elif should_one_click_new_device:
                    if should_reset_without_switch:
                        await self._stage(40, "一键新机后清理小红书数据")
                        await asyncio.sleep(3)
                        await self._run_sync_device_operation_with_recovery(
                            target,
                            config,
                            "一键新机后清理",
                            self._preclear_xhs_data_sync,
                        )
                        await self._log("一键新机后已完成小红书数据清理，确保新环境首次打开小红书前是干净状态")
                    else:
                        await self._stage(40, "跳过一键新机后清理")
                        await self._log("已按配置跳过一键新机后清理")
                else:
                    if should_reset_without_switch:
                        await self._stage(40, "现有设备注册前清理小红书数据")
                        await asyncio.sleep(1)
                        await self._run_sync_device_operation_with_recovery(
                            target,
                            config,
                            "现有设备注册前清理",
                            self._preclear_xhs_data_sync,
                        )
                        await self._log("已对现有设备完成注册前小红书数据清理")
                    else:
                        await self._stage(40, "跳过注册前小红书数据清理")
                        await self._log("已按配置跳过注册前小红书数据清理")

                await self._stage(50, "校准分辨率")
                await self._run_sync_device_operation_with_recovery(
                    target,
                    config,
                    "校准分辨率",
                    self._apply_resolution_baseline_sync,
                )

                await self._stage(55, "设置代理")
                selected_proxy = await self._assign_proxy_if_needed(target, config)
                if selected_proxy:
                    self._checkpoint_mark_stage("proxy_assignment", status="success", data=selected_proxy)
                    post_proxy_wait_seconds = int(config.get("post_proxy_device_ready_timeout_seconds") or 60)
                    if post_proxy_wait_seconds > 0:
                        await self._log(
                            f"代理设置后等待设备/API 稳定，避免未稳定就进入注册脚本: {post_proxy_wait_seconds}s"
                        )
                        post_proxy_ready_config = dict(config)
                        post_proxy_ready_config["device_ready_timeout_seconds"] = post_proxy_wait_seconds
                        post_proxy_ready_config["device_ready_check_interval_seconds"] = float(
                            config.get("post_proxy_device_ready_check_interval_seconds") or 2.0
                        )
                        post_proxy_ready_config["device_ready_stable_checks"] = int(
                            config.get("post_proxy_device_ready_stable_checks") or 2
                        )
                        post_proxy_ready_config["device_restart_attempts"] = 0
                        ready_after_proxy = await self._wait_for_device_ready(
                            target,
                            post_proxy_ready_config,
                            allow_restart=False,
                            require_host_adb=True,
                        )
                        if not ready_after_proxy.get("success"):
                            raise RuntimeError(
                                "代理设置后设备/API 未稳定，已停止继续注册，避免买号浪费: "
                                + str(ready_after_proxy.get("error") or ready_after_proxy)
                            )
                        await self._wait_for_proxy_api_ready(target, config)
                        await self._run_new_device_environment_gate(
                            target,
                            config,
                            reason="代理设置稳定",
                        )
                    if not leased_order_ids:
                        order_lease_owner_key = await self._ensure_order_leases(
                            target=target,
                            config=config,
                            exit_stack=order_lease_exit_stack,
                            label=label,
                            leased_order_ids=leased_order_ids,
                            order_ids=self._resolve_canghai_order_ids_for_lease(config, selected_proxy=selected_proxy),
                            owner_key=order_lease_owner_key,
                            resume_registration_stage=False,
                        )

                await self._stage(58, "清理前台干扰页面")
                await self._run_sync_device_operation_with_recovery(
                    target,
                    config,
                    "清理前台干扰页面",
                    self._reset_foreground_noise_sync,
                )
                await self._run_new_device_environment_gate(
                    target,
                    config,
                    reason="注册脚本启动前",
                )

                if config.get("prepare_only"):
                    result = {
                        "success": True,
                        "prepared_only": True,
                        "device": target,
                        "proxy": selected_proxy,
                        "log_file": str(self._log_file_path) if self._log_file_path else None,
                        "checkpoint_path": str(self._checkpoint_path) if self._checkpoint_path else None,
                    }
                    self._checkpoint_mark_stage("prepare_only", status="success", data=result)
                    await self._stage(100, "仅准备云机完成")
                    return result

                await self._stage(60, "开始执行注册脚本")
                script_result = await self._run_registration_script(target, config)
                success = bool(script_result.get("success"))
                fallback_account = None
                need_fallback_collect = bool(config.get("collect_account_fallback", True))
                collect_after_failed_script = bool(config.get("collect_account_after_failed_script", False))
                has_xhs_user_id = bool(str(script_result.get("xhs_user_id") or "").strip())

                if need_fallback_collect and (
                    (success and not has_xhs_user_id)
                    or (collect_after_failed_script and not success)
                ):
                    fallback_account = await self._try_collect_account_after_script(
                        target,
                        script_result,
                        config,
                        selected_proxy=selected_proxy,
                    )
                    fallback_record = dict((fallback_account or {}).get("record") or {})
                    fallback_xhs_user_id = str(fallback_record.get("xhs_user_id") or "").strip()
                    if fallback_xhs_user_id:
                        script_result.setdefault("fallback_account_record", fallback_record)
                        script_result["xhs_user_id"] = fallback_xhs_user_id
                        script_result["nickname"] = script_result.get("nickname") or fallback_record.get("nickname")
                        script_result["registration_phone"] = (
                            script_result.get("registration_phone")
                            or script_result.get("sms_phone")
                            or fallback_record.get("registration_phone")
                            or fallback_record.get("sms_phone")
                        )
                        script_result["sms_phone"] = (
                            script_result.get("sms_phone")
                            or fallback_record.get("sms_phone")
                            or fallback_record.get("registration_phone")
                        )
                        script_result.setdefault("account_report", {
                            "csv_path": fallback_account.get("csv_path"),
                            "jsonl_path": fallback_account.get("jsonl_path"),
                            "summary_path": fallback_account.get("summary_path"),
                        })
                        if not success:
                            success = True
                            script_result["success"] = True
                            script_result["fallback_collected_success"] = True
                            await self._log(
                                "注册脚本返回失败，但已从当前云机兜底采集到小红书号，按成功处理",
                                level="warning",
                            )

                require_xhs_user_id_for_success = bool(config.get("require_xhs_user_id_for_success", True))
                if success and require_xhs_user_id_for_success:
                    effective_xhs_user_id = str(script_result.get("xhs_user_id") or "").strip()
                    if not effective_xhs_user_id:
                        script_result.setdefault("login_likely_success", True)
                        script_result["error"] = (
                            script_result.get("error")
                            or "account_not_collected_after_login"
                        )
                        script_result["account_collect_error"] = (
                            script_result.get("account_collect_error")
                            or "登录疑似成功但未采集到小红书号，未计入有效成功"
                        )
                        await self._log(
                            "登录疑似成功但未采集到小红书号：为避免误点笔记/误采旧号，本轮不继续资料和备份",
                            level="warning",
                        )
                        success = False
                        script_result["success"] = False
                        script_result["strict_account_collect_gate"] = True
                        signal_reason = self._is_xhs_network_bad_ip_signal(script_result)
                        if signal_reason:
                            await self._mark_proxy_bad_for_xhs_flow(
                                selected_proxy,
                                config,
                                reason=signal_reason,
                            )

                if not success:
                    signal_reason = self._is_xhs_network_bad_ip_signal(script_result)
                    if signal_reason:
                        await self._mark_proxy_bad_for_xhs_flow(
                            selected_proxy,
                            config,
                            reason=signal_reason,
                        )

                if success:
                    try:
                        await self._persist_registration_categories(
                            script_result=script_result,
                            config=config,
                        )
                    except Exception as exc:
                        await self._log(f"注册成功后写入账号分类失败: {exc}", level="warning")
                    try:
                        await self._persist_registration_proxy_observation(
                            target=target,
                            script_result=script_result,
                            selected_proxy=selected_proxy,
                        )
                    except Exception as exc:
                        await self._log(f"注册成功后回填代理 IP 失败: {exc}", level="warning")
                if success:
                    current_name = str(((target.get("cloud") or {}).get("name") or target.get("device_name") or "")).strip()
                    xhs_user_id = str(script_result.get("xhs_user_id") or "").strip()
                    if current_name and xhs_user_id:
                        preserve_cloud_name = self._should_preserve_registered_cloud_name(current_name)
                        final_cloud_name = current_name if preserve_cloud_name else xhs_user_id
                        if preserve_cloud_name:
                            await self._log(
                                f"检测到注册/备份专用云机，保留原云机名: {current_name}（账号 {xhs_user_id}）"
                            )
                        elif current_name != xhs_user_id:
                            await self._rename_cloud(current_name, xhs_user_id)
                        else:
                            await self._log(f"云机名已是小红书号: {xhs_user_id}")
                        target = dict(target)
                        if isinstance(target.get("cloud"), dict):
                            cloud = dict(target.get("cloud") or {})
                            cloud["name"] = final_cloud_name
                            target["cloud"] = cloud
                        target["device_name"] = final_cloud_name
                        self._checkpoint_set_target(target)
                        mark_registered_cloud(
                            final_cloud_name,
                            {
                                "source_cloud": current_name,
                                "host_api_url": self.host_api.base_url,
                                "host_ip": self._active_host_ip,
                                "runtime_ip": target.get("runtime_ip"),
                                "registered_at": datetime.now().isoformat(timespec="seconds"),
                                "phone": script_result.get("registration_phone"),
                                "xhs_user_id": xhs_user_id,
                            },
                        )
                    elif current_name:
                        await self._log(
                            "注册成功，但暂未提取到小红书号，本次不把改名失败视为整体失败",
                            level="warning",
                        )
                        mark_registered_cloud(
                            current_name,
                            {
                                "source_cloud": current_name,
                                "host_api_url": self.host_api.base_url,
                                "host_ip": self._active_host_ip,
                                "runtime_ip": target.get("runtime_ip"),
                                "registered_at": datetime.now().isoformat(timespec="seconds"),
                                "phone": script_result.get("registration_phone"),
                                "pending_xhs_user_id": True,
                            },
                        )
                self._checkpoint_mark_stage(
                    "registration",
                    status="success" if success else "failed",
                    data=script_result,
                    error="" if success else str(script_result.get("error") or "registration_failed"),
                )

            should_continue_post_register = bool(success)
            if not should_continue_post_register:
                registration_phone_hint = str(
                    script_result.get("registration_phone")
                    or script_result.get("sms_phone")
                    or ""
                ).strip()
                xhs_user_id_hint = str(script_result.get("xhs_user_id") or "").strip()
                if (
                    bool(script_result.get("login_likely_success"))
                    or bool(xhs_user_id_hint)
                ):
                    if bool(script_result.get("strict_account_collect_gate")) and not bool(xhs_user_id_hint):
                        await self._log(
                            "检测到账号采集严格门禁且缺少小红书号，跳过资料/备份，避免误采旧号",
                            level="warning",
                        )
                    elif bool(xhs_user_id_hint):
                        should_continue_post_register = True
                        await self._log(
                            "虽然主流程判失败，但已采集到小红书号，继续执行资料/备份收口",
                            level="warning",
                        )

            if should_continue_post_register:
                profile_payload = self._resolve_post_register_profile_payload(config)
                resume_profile_stage = self._checkpoint_get_success("post_register_profile")
                if resume_profile_stage and not self._profile_checkpoint_matches(
                    dict(resume_profile_stage.get("data") or {}),
                    profile_payload,
                ):
                    resume_profile_stage = None
                if resume_profile_stage:
                    checkpoint_profile_data = dict(resume_profile_stage.get("data") or {})
                    recovered_timeout_verified = bool(checkpoint_profile_data.get("recovered_after_timeout")) and (
                        bool(checkpoint_profile_data.get("profile_snapshot_verified"))
                        or bool(checkpoint_profile_data.get("recovered_from_script_result"))
                        or bool(checkpoint_profile_data.get("profile_steps_confirmed"))
                    )
                    if (
                        (bool(checkpoint_profile_data.get("recovered_after_timeout")) and not recovered_timeout_verified)
                        or bool(checkpoint_profile_data.get("recovered_after_failure"))
                    ):
                        await self._log(
                            "检测到 post_register_profile checkpoint 来自超时/失败快照恢复，严格门禁要求重新执行资料更新",
                            level="warning",
                        )
                        resume_profile_stage = None
                    else:
                        post_register_profile_result = checkpoint_profile_data
                        await self._log("检测到 post_register_profile 成功 checkpoint，跳过资料更新")
                if not resume_profile_stage:
                    profile_timeout_seconds = self._resolve_post_register_profile_timeout_seconds(
                        profile_payload,
                        config,
                    )
                    try:
                        post_register_profile_result = await asyncio.wait_for(
                            self._run_post_register_profile_if_enabled(target, config),
                            timeout=profile_timeout_seconds,
                        )
                    except asyncio.TimeoutError:
                        # 资料脚本必须明确返回 success RESULT_JSON 才允许发布；
                        # 但注册成功的账号不能丢，所以资料超时仍继续做账号备份。
                        recovered_profile_result: Optional[Dict[str, Any]] = None
                        try:
                            recovered_profile_result = await asyncio.to_thread(
                                self._collect_profile_snapshot_after_timeout,
                                target,
                                profile_payload,
                                script_result,
                            )
                        except Exception as recover_exc:  # noqa: BLE001
                            await self._log(f"资料超时后快照验收失败: {recover_exc}", level="warning")
                        if recovered_profile_result:
                            post_register_profile_result = recovered_profile_result
                            await self._log(
                                "资料脚本超时，但当前资料页快照已满足昵称/头像/账号一致性验收，按资料成功收口",
                                level="warning",
                            )
                        else:
                            post_register_profile_result = {
                                "success": False,
                                "error": f"资料更新超过 {profile_timeout_seconds:.0f}s，本轮会先备份账号但跳过发布",
                                "timeout_seconds": profile_timeout_seconds,
                                "strict_profile_gate": True,
                            }
                            await self._log(
                                str(post_register_profile_result["error"]),
                                level="warning",
                            )
                    except Exception as exc:  # noqa: BLE001
                        post_register_profile_result = {
                            "success": False,
                            "error": f"资料更新失败，本轮会先备份账号但跳过发布: {exc}",
                            "strict_profile_gate": True,
                        }
                        await self._log(str(post_register_profile_result["error"]), level="warning")

                if (
                    isinstance(post_register_profile_result, dict)
                    and not bool(post_register_profile_result.get("success"))
                ):
                    await self._log(
                        "资料更新脚本未明确成功：继续备份保账号，但严格门禁禁止发布；后续可补跑资料后再发",
                        level="warning",
                    )
                    post_register_profile_result["strict_profile_gate"] = True
                if post_register_profile_result is not None and bool(post_register_profile_result.get("success")):
                    try:
                        await self._persist_post_register_profile_record(
                            target=target,
                            script_result=script_result,
                            profile_result=post_register_profile_result,
                            selected_proxy=selected_proxy,
                        )
                    except Exception as exc:
                        await self._log(f"资料更新后回写账号记录失败: {exc}", level="warning")
                if post_register_profile_result is not None:
                    self._checkpoint_mark_stage(
                        "post_register_profile",
                        status="success" if post_register_profile_result.get("success") else "failed",
                        data=post_register_profile_result,
                        error="" if post_register_profile_result.get("success") else str(post_register_profile_result.get("error") or ""),
                    )

                profile_ready_for_publish = (
                    post_register_profile_result is None
                    or bool(post_register_profile_result.get("success"))
                )

                backup_payload = self._resolve_post_register_backup_payload(config)
                resume_backup_stage = self._checkpoint_get_success("post_register_backup")
                if resume_backup_stage and not self._post_register_backup_checkpoint_matches(
                    dict(resume_backup_stage.get("data") or {}),
                    backup_payload,
                    profile_result=post_register_profile_result,
                ):
                    resume_backup_stage = None
                if resume_backup_stage:
                    post_register_backup_result = dict(resume_backup_stage.get("data") or {})
                    await self._log("检测到注册收口备份 checkpoint，跳过备份")
                else:
                    post_register_backup_result = await self._run_post_register_backup_if_enabled(
                        target,
                        config,
                        profile_result=post_register_profile_result,
                        script_result=script_result,
                    )
                    if post_register_backup_result is not None:
                        self._checkpoint_mark_stage(
                            "post_register_backup",
                            status="success" if post_register_backup_result.get("success") else "failed",
                            data=post_register_backup_result,
                            error="" if post_register_backup_result.get("success") else str(post_register_backup_result.get("error") or ""),
                        )

                nurture_payload = self._resolve_post_register_nurture_payload(config)
                resume_nurture_stage = self._checkpoint_get_success("post_register_nurture")
                if resume_nurture_stage and not self._nurture_checkpoint_matches(
                    dict(resume_nurture_stage.get("data") or {}),
                    nurture_payload,
                ):
                    resume_nurture_stage = None
                if not profile_ready_for_publish and bool(nurture_payload.get("enabled")):
                    post_register_nurture_result = {
                        "success": False,
                        "skipped": True,
                        "error": "资料更新未完成，本轮已备份账号但跳过养号",
                    }
                    self._checkpoint_mark_stage(
                        "post_register_nurture",
                        status="failed",
                        data=post_register_nurture_result,
                        error=str(post_register_nurture_result.get("error") or ""),
                    )
                elif resume_nurture_stage:
                    post_register_nurture_result = dict(resume_nurture_stage.get("data") or {})
                    await self._log("检测到 post_register_nurture 成功 checkpoint，跳过注册后养号")
                else:
                    post_register_nurture_result = await self._run_post_register_nurture_if_enabled(target, config)
                    if post_register_nurture_result is not None:
                        self._checkpoint_mark_stage(
                            "post_register_nurture",
                            status="success" if post_register_nurture_result.get("success") else "failed",
                            data=post_register_nurture_result,
                            error="" if post_register_nurture_result.get("success") else str(post_register_nurture_result.get("error") or ""),
                        )

                publish_payload = self._resolve_post_register_publish_payload(config)
                resume_publish_stage = self._checkpoint_get_success("post_register_publish")
                if resume_publish_stage and not self._publish_checkpoint_matches(
                    dict(resume_publish_stage.get("data") or {}),
                    publish_payload,
                ):
                    resume_publish_stage = None
                if not profile_ready_for_publish and bool(publish_payload.get("enabled")):
                    post_register_publish_result = {
                        "success": False,
                        "skipped": True,
                        "error": "资料更新未完成，本轮已备份账号但跳过发布",
                    }
                    self._checkpoint_mark_stage(
                        "post_register_publish",
                        status="failed",
                        data=post_register_publish_result,
                        error=str(post_register_publish_result.get("error") or ""),
                    )
                elif resume_publish_stage:
                    post_register_publish_result = dict(resume_publish_stage.get("data") or {})
                    await self._log("检测到 post_register_publish 成功 checkpoint，跳过自动发布")
                else:
                    post_register_publish_result = await self._run_post_register_publish_if_enabled(target, config)
                    if post_register_publish_result is not None:
                        self._checkpoint_mark_stage(
                            "post_register_publish",
                            status="success" if post_register_publish_result.get("success") else "failed",
                            data=post_register_publish_result,
                            error="" if post_register_publish_result.get("success") else str(post_register_publish_result.get("error") or ""),
                        )

            final_success = bool(success)
            final_error = str(script_result.get("error") or "").strip() if not final_success else ""
            final_success_requirements: list[str] = []
            final_failed_requirements: list[str] = []
            post_register_warnings: list[Dict[str, Any]] = []

            profile_payload_for_final = self._resolve_post_register_profile_payload(config)
            if bool(profile_payload_for_final.get("enabled")):
                final_success_requirements.append("post_register_profile")
                if not (isinstance(post_register_profile_result, dict) and bool(post_register_profile_result.get("success"))):
                    final_failed_requirements.append("post_register_profile")
                    profile_error = str((post_register_profile_result or {}).get("error") or "资料更新未成功")
                    post_register_warnings.append(
                        {
                            "stage": "post_register_profile",
                            "error": profile_error,
                            "message": "资料更新未完成，账号已先备份保留；补跑资料后再执行养号/发布",
                        }
                    )
                    final_success = False
                    final_error = final_error or profile_error

            backup_payload_for_final = self._resolve_post_register_backup_payload(config)
            if bool(backup_payload_for_final.get("enabled")):
                final_success_requirements.append("post_register_backup_after_profile")
                if not (isinstance(post_register_backup_result, dict) and bool(post_register_backup_result.get("success"))):
                    final_success = False
                    final_failed_requirements.append("post_register_backup_after_profile")
                    final_error = final_error or str((post_register_backup_result or {}).get("error") or "资料后备份未成功")
                elif not bool(post_register_backup_result.get("after_profile_update")):
                    final_success = False
                    final_failed_requirements.append("post_register_backup_after_profile")
                    final_error = final_error or "备份不是资料成功后生成，拒绝作为最终成功"

            publish_payload_for_final = self._resolve_post_register_publish_payload(config)
            if bool(publish_payload_for_final.get("enabled")):
                final_success_requirements.append("post_register_publish")
                if not (isinstance(post_register_publish_result, dict) and bool(post_register_publish_result.get("success"))):
                    final_failed_requirements.append("post_register_publish")
                    publish_error = str((post_register_publish_result or {}).get("error") or "发布未成功")
                    post_register_warnings.append(
                        {
                            "stage": "post_register_publish",
                            "error": publish_error,
                            "message": "发布未完成，可在账号资料补齐后单独补跑",
                        }
                    )
                    if bool(publish_payload_for_final.get("fail_pipeline_on_error")):
                        final_success = False
                        final_error = final_error or publish_error

            final_message = "流水线完成" if final_success else "流水线完成但有必需阶段失败"
            if final_success and post_register_warnings:
                final_message = "注册与备份完成，注册后动作待补跑"
            await self._stage(100, final_message)
            result = {
                "success": final_success,
                "error": final_error,
                "device": target,
                "proxy": selected_proxy,
                "registration": script_result,
                "post_register_backup": post_register_backup_result,
                "post_register_profile": post_register_profile_result,
                "post_register_nurture": post_register_nurture_result,
                "post_register_publish": post_register_publish_result,
                "published_link": (post_register_publish_result or {}).get("note_link"),
                "log_file": str(self._log_file_path) if self._log_file_path else None,
                "checkpoint_path": str(self._checkpoint_path) if self._checkpoint_path else None,
                "post_register_executed_after_failure": bool(not success and should_continue_post_register),
                "success_requirements": final_success_requirements,
                "failed_requirements": final_failed_requirements,
                "post_register_warnings": post_register_warnings,
            }
            self._checkpoint_mark_stage("final_result", status="success" if final_success else "failed", data=result)
            return result
        except Exception as exc:
            await self._log(f"流水线失败: {exc}", level="error")
            should_delete_failed_fresh_cloud = bool(config.get("delete_failed_fresh_cloud", True))
            if config.get("prepare_only"):
                should_delete_failed_fresh_cloud = bool(config.get("delete_failed_fresh_cloud_prepare_only", False))
            if created_fresh_cloud_name and should_delete_failed_fresh_cloud:
                await self._cleanup_failed_fresh_cloud(created_fresh_cloud_name)
            result = {
                "success": False,
                "error": str(exc),
                "device": target,
                "proxy": selected_proxy,
                "log_file": str(self._log_file_path) if self._log_file_path else None,
                "checkpoint_path": str(self._checkpoint_path) if self._checkpoint_path else None,
            }
            self._checkpoint_mark_stage("final_result", status="failed", data=result, error=str(exc))
            return result
        finally:
            await order_lease_exit_stack.aclose()

    def _build_log_label(self, config: Dict[str, Any], device: Optional[Any]) -> str:
        if config.get("cloud_name"):
            return str(config["cloud_name"])
        if isinstance(device, dict):
            return str(device.get("device_name") or "xhs-reg")
        if device is not None:
            return str(getattr(device, "device_name", "xhs-reg"))
        return "xhs-reg"

    def _resolve_log_file_path(self, config: Dict[str, Any], label: str) -> Path:
        if config.get("log_file_path"):
            path = Path(str(config["log_file_path"]))
            path.parent.mkdir(parents=True, exist_ok=True)
            return path
        REG_LOG_DIR.mkdir(parents=True, exist_ok=True)
        safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "-", label).strip("-._") or "xhs-reg"
        return REG_LOG_DIR / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe_label}.jsonl"

    async def _emit(self, event: Dict[str, Any]) -> None:
        payload = dict(event)
        payload.setdefault("ts", datetime.now().isoformat(timespec="seconds"))
        if self._log_file_path is not None:
            self._log_file_path.parent.mkdir(parents=True, exist_ok=True)
            with self._log_file_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, ensure_ascii=False) + "\n")
        if self.event_callback is not None:
            maybe = self.event_callback(payload)
            if inspect.isawaitable(maybe):
                await maybe

    async def _stage(self, progress: int, message: str) -> None:
        await self._emit({"type": "stage", "progress": progress, "message": message})

    async def _log(self, message: str, level: str = "info") -> None:
        await self._emit({"type": "log", "level": level, "message": message})

    @staticmethod
    def _safe_checkpoint_value(value: Any) -> Any:
        try:
            return json.loads(json.dumps(value, ensure_ascii=False))
        except Exception:
            return value

    def _resume_enabled(self, config: Dict[str, Any]) -> bool:
        return bool(config.get("resume_enabled", True))

    def _resolve_checkpoint_key(self, config: Dict[str, Any], device: Optional[Any]) -> str:
        explicit = str(config.get("checkpoint_key") or "").strip()
        if explicit:
            return explicit
        candidates = [
            config.get("cloud_name"),
            config.get("device_name"),
        ]
        if isinstance(device, dict):
            candidates.extend(
                [
                    device.get("device_name"),
                    f"{device.get('host_ip') or device.get('ip_address')}-{device.get('api_port') or device.get('port')}",
                ]
            )
        elif device is not None:
            candidates.extend(
                [
                    getattr(device, "device_name", None),
                    f"{getattr(device, 'ip_address', None)}-{getattr(device, 'port', None)}",
                ]
            )
        if config.get("target_index") not in {None, ""}:
            candidates.append(f"slot-{int(config.get('target_index'))}")
        for candidate in candidates:
            text = str(candidate or "").strip()
            if text:
                return text
        return "xhs-registration"

    def _resolve_checkpoint_path(self, config: Dict[str, Any], label: str, device: Optional[Any]) -> Path:
        checkpoint_dir = Path(
            str(config.get("checkpoint_dir") or (PROJECT_ROOT / "run-logs" / "checkpoints"))
        )
        checkpoint_dir.mkdir(parents=True, exist_ok=True)
        safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "-", self._resolve_checkpoint_key(config, device) or label).strip("-._") or "xhs-registration"
        return checkpoint_dir / f"{safe_label}.json"

    def _load_checkpoint_state(self) -> Dict[str, Any]:
        if self._checkpoint_path is None or not self._checkpoint_path.exists():
            return {"version": 1, "stages": {}}
        try:
            payload = json.loads(self._checkpoint_path.read_text(encoding="utf-8"))
        except Exception:
            payload = {}
        if not isinstance(payload, dict):
            payload = {}
        payload.setdefault("version", 1)
        payload.setdefault("stages", {})
        return payload

    def _write_checkpoint_state(self) -> None:
        if self._checkpoint_path is None:
            return
        self._checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        payload = dict(self._checkpoint_state or {})
        payload["updated_at"] = datetime.now().isoformat(timespec="seconds")
        temp_path = self._checkpoint_path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_path.replace(self._checkpoint_path)

    def _checkpoint_get_stage(self, stage_name: str) -> Optional[Dict[str, Any]]:
        stages = self._checkpoint_state.get("stages") or {}
        stage = stages.get(stage_name)
        return dict(stage) if isinstance(stage, dict) else None

    def _checkpoint_get_success(self, stage_name: str) -> Optional[Dict[str, Any]]:
        stage = self._checkpoint_get_stage(stage_name)
        if stage and stage.get("status") == "success":
            return stage
        return None

    def _checkpoint_get_incomplete_publish_attempt(self, payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        stage = self._checkpoint_get_stage("post_register_publish")
        if not stage or stage.get("status") != "submitted":
            return None
        stage_data = dict(stage.get("data") or {})
        if not self._publish_checkpoint_matches(stage_data, payload):
            return None
        return stage

    def _checkpoint_mark_stage(
        self,
        stage_name: str,
        *,
        status: str,
        data: Any = None,
        error: str = "",
    ) -> None:
        if self._checkpoint_path is None:
            return
        stages = dict(self._checkpoint_state.get("stages") or {})
        payload = {
            "status": status,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
        if data is not None:
            payload["data"] = self._safe_checkpoint_value(data)
        if error:
            payload["error"] = str(error)
        stages[stage_name] = payload
        self._checkpoint_state["stages"] = stages
        self._write_checkpoint_state()

    def _checkpoint_set_target(self, target: Optional[Dict[str, Any]]) -> None:
        if self._checkpoint_path is None or not target:
            return
        self._checkpoint_state["target"] = self._safe_checkpoint_value(target)
        self._write_checkpoint_state()

    def _checkpoint_get_target(self) -> Optional[Dict[str, Any]]:
        target = self._checkpoint_state.get("target")
        return dict(target) if isinstance(target, dict) else None

    def _normalize_device(self, device: Optional[Any]) -> Optional[Dict[str, Any]]:
        if device is None:
            return None

        if isinstance(device, dict):
            api_port = device.get("api_port") or device.get("port")
            adb_port = device.get("adb_port") or self._infer_adb_port(api_port)
            return {
                "device_name": device.get("device_name") or device.get("name"),
                "host_ip": device.get("host_ip") or device.get("ip_address") or self.settings.MYT_HOST_IP,
                "runtime_ip": device.get("runtime_ip") or device.get("ip_address"),
                "api_port": int(api_port) if api_port else None,
                "adb_port": int(adb_port) if adb_port else None,
                "api_version": device.get("api_version") or "v3",
                "v3_bridged_mode": bool(device.get("v3_bridged_mode")),
                "cloud": device.get("cloud"),
            }

        api_port = getattr(device, "port", None)
        adb_port = self._infer_adb_port(api_port)
        return {
            "device_name": getattr(device, "device_name", None),
            "host_ip": getattr(device, "ip_address", None) or self.settings.MYT_HOST_IP,
            "runtime_ip": getattr(device, "ip_address", None),
            "api_port": int(api_port) if api_port else None,
            "adb_port": int(adb_port) if adb_port else None,
            "api_version": getattr(device, "api_version", "v3") or "v3",
            "v3_bridged_mode": bool(getattr(device, "v3_bridged_mode", False)),
            "cloud": None,
        }

    async def _ensure_existing_target_started(self, target: Dict[str, Any]) -> None:
        cloud_name = str((target.get("cloud") or {}).get("name") or target.get("device_name") or "").strip()
        if not cloud_name:
            return
        try:
            payload = await self.host_api.list_android_clouds(name=cloud_name)
            items = self.host_api.extract_items(payload)
        except Exception as exc:
            await self._log(f"读取现有云机状态失败，继续按 ready 检查处理: {cloud_name} -> {exc}", level="warning")
            return
        matched = next((item for item in items if str(item.get("name") or "").strip() == cloud_name), None)
        if not matched:
            return
        cloud = self._summarize_cloud(matched)
        target["cloud"] = cloud
        target["device_name"] = cloud.get("name") or cloud_name
        target["runtime_ip"] = cloud.get("runtime_ip")
        target["api_port"] = cloud.get("apiPort") or target.get("api_port")
        target["adb_port"] = cloud.get("adbPort") or target.get("adb_port")
        status = str(matched.get("status") or "").strip().lower()
        if status == "running":
            return
        await self._log(f"现有备份坑位云机未运行，先启动: {cloud_name}（当前状态 {status or 'unknown'}）", level="warning")
        start_result = await self.host_api.start_android_cloud(cloud_name)
        if not self.host_api.is_success(start_result):
            raise RuntimeError(start_result.get("message") or start_result.get("error") or f"启动云机失败: {cloud_name}")
        running = await self.host_api.wait_for_cloud(cloud_name, desired_status="running", timeout=240)
        if not running:
            raise RuntimeError(f"云机 {cloud_name} 启动后未进入 running")
        cloud = self._summarize_cloud(running)
        target["cloud"] = cloud
        target["device_name"] = cloud.get("name") or cloud_name
        target["runtime_ip"] = cloud.get("runtime_ip")
        target["api_port"] = cloud.get("apiPort") or target.get("api_port")
        target["adb_port"] = cloud.get("adbPort") or target.get("adb_port")

    def _resolve_target_host_ip(self, target: Dict[str, Any], preferred_port: Any = None) -> str:
        raw_host_ip = str(target.get("host_ip") or self.settings.MYT_HOST_IP or "").strip()
        port = preferred_port
        if port in (None, ""):
            port = target.get("api_port") or target.get("adb_port")
        try:
            resolved = resolve_device_host(raw_host_ip, int(port) if port not in (None, "") else None)
        except Exception:
            resolved = raw_host_ip
        return str(resolved or raw_host_ip or "").strip()

    @staticmethod
    def _infer_adb_port(api_port: Any) -> Optional[int]:
        try:
            port = int(api_port)
        except Exception:
            return None
        if port == 9082:
            return None
        if port % 100 == 1:
            return port - 1
        return None

    @staticmethod
    def _clean_text(value: Any) -> str:
        return str(value or "").strip()

    @staticmethod
    def _normalize_category_tags(*groups: Any) -> List[str]:
        seen: set[str] = set()
        items: List[str] = []
        for value in groups:
            if not value:
                continue
            bucket = value if isinstance(value, (list, tuple, set)) else [value]
            for item in bucket:
                if isinstance(item, dict):
                    nested = [
                        item.get("category_label"),
                        *(item.get("custom_categories") or []),
                        *(item.get("category_tags") or []),
                    ]
                elif isinstance(item, str):
                    nested = re.split(r"[\n,，]+", item)
                else:
                    nested = [item]
                for candidate in nested:
                    text = str(candidate or "").strip()
                    key = text.casefold()
                    if not text or key in seen:
                        continue
                    seen.add(key)
                    items.append(text)
        return items

    async def _find_registered_account(
        self,
        *,
        script_result: Dict[str, Any],
    ) -> Optional[Account]:
        if self.db is None:
            return None
        registration_phone = self._clean_text(
            script_result.get("registration_phone") or script_result.get("sms_phone")
        )
        xhs_user_id = self._clean_text(script_result.get("xhs_user_id"))
        if not registration_phone and not xhs_user_id:
            return None

        account: Optional[Account] = None
        if registration_phone:
            account = await AccountManager.get_account_by_phone(self.db, registration_phone)
        if account is None and xhs_user_id:
            result = await self.db.execute(
                select(Account).where(Account.xhs_user_id == xhs_user_id).order_by(Account.id.desc())
            )
            account = result.scalars().first()
        return account

    async def _persist_registration_categories(
        self,
        *,
        script_result: Dict[str, Any],
        config: Dict[str, Any],
    ) -> None:
        if self.db is None:
            return
        category_tags = self._normalize_category_tags(
            config.get("category_label"),
            config.get("category_tags"),
        )
        if not category_tags:
            return

        account = await self._find_registered_account(script_result=script_result)
        if account is None:
            return

        existing_tags = self._normalize_category_tags(getattr(account, "tags", None))
        merged_tags = self._normalize_category_tags(existing_tags, category_tags)
        if merged_tags == existing_tags:
            return
        account.tags = merged_tags
        await self.db.commit()

    async def _persist_registration_proxy_observation(
        self,
        *,
        target: Dict[str, Any],
        script_result: Dict[str, Any],
        selected_proxy: Optional[Dict[str, Any]],
    ) -> None:
        if self.db is None or not isinstance(selected_proxy, dict):
            return

        proxy_ip = self._clean_text(selected_proxy.get("ip"))
        if not proxy_ip:
            return

        account = await self._find_registered_account(script_result=script_result)
        if account is None:
            registration_phone = self._clean_text(
                script_result.get("registration_phone") or script_result.get("sms_phone")
            )
            xhs_user_id = self._clean_text(script_result.get("xhs_user_id"))
            await self._log(
                f"注册成功后未找到对应账号，跳过代理 IP 回填: phone={registration_phone or '-'} xhs_user_id={xhs_user_id or '-'}",
                level="warning",
            )
            return

        proxy_region = self._resolve_proxy_display_region(selected_proxy)
        proxy_city = self._resolve_proxy_display_city(selected_proxy)
        previous_proxy_ip = self._clean_text(selected_proxy.get("previous_proxy_ip"))

        account.current_ip = proxy_ip
        if proxy_region:
            account.proxy_region = proxy_region

        device: Optional[Device] = None
        if getattr(account, "device_id", None):
            device = await self.db.get(Device, int(account.device_id))
        if device is not None:
            device.proxy_ip = proxy_ip
            if proxy_region:
                device.proxy_region = proxy_region

        await AccountProfileObservationService.record_observation(
            self.db,
            account=account,
            source="register_proxy_assignment",
            device=device,
            payload_json={
                "selected_proxy": dict(selected_proxy),
                "proxy_ip": proxy_ip,
                "proxy_region": proxy_region or None,
                "proxy_city": proxy_city or None,
                "previous_proxy_ip": previous_proxy_ip or None,
                "host_ip": target.get("host_ip"),
                "adb_port": target.get("adb_port"),
            },
        )
        await self.db.commit()

    @staticmethod
    def _extract_host_port(item: Dict[str, Any], container_port: str) -> Optional[int]:
        bindings = (item.get("portBindings") or {}).get(container_port) or []
        if not bindings:
            return None
        try:
            return int(bindings[0].get("HostPort"))
        except Exception:
            return None

    def _summarize_cloud(self, item: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": item.get("id"),
            "name": item.get("name"),
            "status": item.get("status"),
            "indexNum": item.get("indexNum"),
            "runtime_ip": item.get("ip"),
            "modelPath": item.get("modelPath"),
            "adbPort": self._extract_host_port(item, "5555/tcp"),
            "apiPort": self._extract_host_port(item, "9082/tcp") or self._extract_host_port(item, "3001/tcp"),
        }

    async def _prepare_fresh_cloud(self, config: Dict[str, Any]) -> Dict[str, Any]:
        target_index = self._resolve_target_index(config)
        cloud_name = str(
            config.get("cloud_name")
            or f"{config.get('cloud_name_prefix') or 'xhs-reg'}-{int(time.time())}-{target_index}"
        )
        fresh_mode = self._resolve_fresh_cloud_mode(config)
        template_cloud_name = str(
            config.get("template_cloud_name")
            or self.settings.MYT_XHS_TEMPLATE_CLOUD_NAME
            or ""
        ).strip()
        cleanup_delete_all_nonregistered = bool(config.get("cleanup_delete_all_nonregistered_clouds", False))

        payload = await self.host_api.list_android_clouds(index_num=target_index)
        items = self.host_api.extract_items(payload)
        cleanup_nonregistered = bool(config.get("cleanup_stale_unregistered_clouds_before_import", True))
        if cleanup_nonregistered:
            stale_items = [
                item
                for item in items
                if str(item.get("name") or "").strip()
                and not is_registered_cloud(
                    str(item.get("name") or "").strip(),
                    host_api_url=self.host_api.base_url,
                    host_ip=self._active_host_ip,
                    runtime_ip=item.get("ip"),
                )
                and str(item.get("name") or "").strip() != template_cloud_name
                and (
                    cleanup_delete_all_nonregistered
                    or (
                        "_" in str(item.get("name") or "").strip()
                        and str(item.get("name") or "").strip().startswith("20")
                    )
                    or "slot" in str(item.get("name") or "").strip().lower()
                )
            ]
            if stale_items:
                await self._log(
                    f"坑位 {target_index} 先清理 {len(stale_items)} 个未注册旧云机，减少导入/ready 干扰",
                    level="warning",
                )
                for item in stale_items:
                    stale_name = str(item.get("name") or "").strip()
                    try:
                        if str(item.get("status") or "").lower() == "running":
                            await self.host_api.stop_android_cloud(stale_name)
                            await asyncio.sleep(2)
                        await self.host_api.delete_android_cloud(stale_name, timeout=180)
                        await self._log(f"已清理旧云机: {stale_name}")
                    except Exception as exc:
                        await self._log(f"清理旧云机失败，继续导入: {stale_name} -> {exc}", level="warning")
                await asyncio.sleep(2)
                payload = await self.host_api.list_android_clouds(index_num=target_index)
                items = self.host_api.extract_items(payload)
        protected_names = [
            str(item.get("name") or "").strip()
            for item in items
            if str(item.get("name") or "").strip()
            and is_registered_cloud(
                str(item.get("name") or "").strip(),
                host_api_url=self.host_api.base_url,
                host_ip=self._active_host_ip,
                runtime_ip=item.get("ip"),
            )
        ]
        if protected_names:
            await self._log(
                f"坑位 {target_index} 含已注册云机 {', '.join(protected_names[:3])}，按“关机让位、不清数据不删除”策略继续导入",
                level="warning",
            )
        before_ids = {str(item.get("id")) for item in items}
        running_items = [item for item in items if str(item.get("status") or "").lower() == "running"]
        for item in running_items:
            running_name = str(item.get("name") or "").strip()
            if running_name:
                if is_registered_cloud(running_name):
                    protected_running = is_registered_cloud(
                        running_name,
                        host_api_url=self.host_api.base_url,
                        host_ip=self._active_host_ip,
                        runtime_ip=item.get("ip"),
                    )
                else:
                    protected_running = False
                if protected_running:
                    await self._log(
                        f"坑位 {target_index} 当前在线云机 {running_name} 已注册，执行关机让位但不清数据/不删除",
                        level="warning",
                    )
                else:
                    await self._log(f"坑位 {target_index} 当前已有在线云机，先关机让位: {running_name}", level="warning")
                await self.host_api.stop_android_cloud(running_name)
        if running_items:
            await asyncio.sleep(3)

        if fresh_mode == "copy":
            if not template_cloud_name:
                raise RuntimeError("未配置固定母体云机 template_cloud_name")
            await self._log(f"从固定母体 {template_cloud_name} 复制新云机到坑位 {target_index}")
            copy_result = await self.host_api.copy_android_cloud(template_cloud_name, index_num=target_index, count=1)
            if not self.host_api.is_success(copy_result):
                raise RuntimeError(copy_result.get("message") or copy_result.get("error") or "复制云机失败")

            imported = await self._wait_for_new_cloud_on_index(target_index, before_ids=before_ids, timeout=240)
            if not imported:
                raise RuntimeError(f"复制后未在坑位 {target_index} 发现新云机")

            created_name = str(imported.get("name") or "").strip()
            if created_name and created_name != cloud_name:
                rename_result = await self.host_api.rename_android_cloud(created_name, cloud_name)
                if self.host_api.is_success(rename_result):
                    imported = await self.host_api.wait_for_cloud(cloud_name, desired_status=None, timeout=60) or imported
                else:
                    await self._log(f"复制后重命名失败，继续使用宿主机自动命名: {created_name}", level="warning")
                    cloud_name = created_name
        elif fresh_mode == "create":
            image_name = await self._resolve_fresh_create_image(config, template_cloud_name)
            dns_value = self._resolve_fresh_create_dns(config)
            local_model = str(
                config.get("local_model")
                or config.get("target_model")
                or self.settings.MYT_XHS_TARGET_MODEL
                or ""
            ).strip()
            create_payload: Dict[str, Any] = {
                "name": cloud_name,
                "imageUrl": image_name,
                "dns": dns_value,
                "indexNum": target_index,
                "sandboxSize": str(config.get("fresh_create_sandbox_size") or "16GB"),
                "start": True,
                "adbPort": 5555,
                "doboxFps": str(self.settings.MYT_V3_DOBOX_FPS or "24"),
                "doboxWidth": str(self.settings.MYT_V3_DOBOX_WIDTH or "1080"),
                "doboxHeight": str(self.settings.MYT_V3_DOBOX_HEIGHT or "2340"),
                "doboxDpi": str(self.settings.MYT_V3_DOBOX_DPI or "450"),
                "randomFile": True,
                "enforce": True,
            }
            if local_model:
                create_payload["LocalModel"] = local_model
            await self._log(f"新建云机：在坑位 {target_index} 创建云机 {cloud_name}（镜像 {image_name}）")
            create_result = await self.host_api.create_android_cloud(create_payload)
            if not self.host_api.is_success(create_result):
                raise RuntimeError(create_result.get("message") or create_result.get("error") or "新建云机失败")
            imported = await self.host_api.wait_for_cloud(cloud_name, desired_status=None, timeout=240)
            if not imported:
                imported = await self._wait_for_new_cloud_on_index(target_index, before_ids=before_ids, timeout=240)
            if not imported:
                raise RuntimeError(f"新建云机后未在坑位 {target_index} 发现新云机")
            created_name = str(imported.get("name") or "").strip()
            if created_name and created_name != cloud_name:
                rename_result = await self.host_api.rename_android_cloud(created_name, cloud_name)
                if self.host_api.is_success(rename_result):
                    imported = await self.host_api.wait_for_cloud(cloud_name, desired_status=None, timeout=60) or imported
                else:
                    await self._log(f"新建云机后重命名失败，继续使用宿主机自动命名: {created_name}", level="warning")
                    cloud_name = created_name
        else:
            backup_path = await self._resolve_backup_file(config)
            import_concurrency = max(1, int(config.get("fresh_cloud_import_concurrency") or 2))
            semaphore = self._get_import_semaphore(import_concurrency)
            await self._log(f"等待 fresh cloud 导入令牌（并发上限 {import_concurrency}）")
            async with semaphore:
                await self._log(f"从固定完整备份 {backup_path.name} 导入新云机到坑位 {target_index}")
                import_attempts = max(1, int(config.get("fresh_cloud_import_attempts") or 3))
                import_retry_delay_seconds = max(1.0, float(config.get("fresh_cloud_import_retry_delay_seconds") or 5.0))
                template_backup_server_name = str(
                    config.get("template_backup_server_name")
                    or self.settings.MYT_XHS_TEMPLATE_BACKUP_SERVER_NAME
                    or ""
                ).strip() or None
                import_result: Dict[str, Any] = {}
                last_error_text = ""
                for import_attempt in range(1, import_attempts + 1):
                    import_result = await self.host_api.import_android_cloud_auto(
                        backup_path,
                        name=cloud_name,
                        index_num=target_index,
                        timeout=1800,
                        explicit_server_backup_name=template_backup_server_name,
                    )
                    if self.host_api.is_success(import_result):
                        import_meta = dict(import_result.get("_import_meta") or {})
                        import_mode = str(import_meta.get("mode") or "").strip()
                        if import_mode == "server_local":
                            server_backup_name = str(import_meta.get("server_backup_name") or "").strip() or backup_path.name
                            await self._log(f"命中服务器本地备份池，直接本地导入: {server_backup_name}")
                        elif import_mode == "upload":
                            await self._log("未命中服务器本地备份池，已回退为上传整包导入", level="warning")
                        break
                    last_error_text = str(import_result.get("message") or import_result.get("error") or "")
                    lowered_error = last_error_text.lower()
                    if (
                        import_attempt < import_attempts
                        and (
                            "tls handshake timeout" in lowered_error
                            or "拉取镜像请求失败" in last_error_text
                            or "tar extract failed" in lowered_error
                            or "read timeout" in lowered_error
                            or "output.img.gz" in lowered_error
                            or "no such file or directory" in lowered_error
                            or "connection reset by peer" in lowered_error
                            or "recv failure" in lowered_error
                            or "curl 导入失败(code=56)" in last_error_text
                        )
                    ):
                        await self._log(
                            "导入失败，直接基于同一份完整备份重新导入"
                            f"（不重新复制备份，{import_attempt + 1}/{import_attempts}）",
                            level="warning",
                        )
                        await asyncio.sleep(import_retry_delay_seconds)
                        continue
                    break
                if not self.host_api.is_success(import_result):
                    await self._log(
                        f"完整备份导入失败: {import_result.get('message') or import_result.get('error') or import_result}",
                        level="error",
                    )
                    raise RuntimeError(import_result.get("message") or import_result.get("error") or "导入云机失败")
                imported = await self.host_api.wait_for_cloud(cloud_name, desired_status=None, timeout=240)
                if not imported:
                    raise RuntimeError(f"导入后未找到云机 {cloud_name}")

        start_name = str(imported.get("name") or cloud_name)
        start_result = await self.host_api.start_android_cloud(start_name)
        if not self.host_api.is_success(start_result):
            raise RuntimeError(start_result.get("message") or start_result.get("error") or f"启动云机失败: {start_name}")

        running = await self.host_api.wait_for_cloud(start_name, desired_status="running", timeout=240)
        if not running:
            raise RuntimeError(f"云机 {start_name} 启动后未进入 running")

        cloud = self._summarize_cloud(running)
        device_host_ip = resolve_device_host(
            self._active_host_ip or self.settings.MYT_HOST_IP,
            cloud.get("apiPort") or cloud.get("adbPort"),
        )
        return {
            "device_name": cloud.get("name"),
            "host_ip": device_host_ip or self._active_host_ip or self.settings.MYT_HOST_IP,
            "runtime_ip": cloud.get("runtime_ip"),
            "api_port": cloud.get("apiPort"),
            "adb_port": cloud.get("adbPort"),
            "api_version": "v3",
            "v3_bridged_mode": False,
            "cloud": cloud,
        }

    def _resolve_fresh_cloud_mode(self, config: Dict[str, Any]) -> str:
        if bool(config.get("website_batch_register_import_only")):
            return "import"
        mode = str(
            config.get("fresh_cloud_mode")
            or self.settings.MYT_XHS_FRESH_CLOUD_MODE
            or "import"
        ).strip().lower()
        if mode in {"create", "import", "copy"}:
            return mode
        return "import"

    async def _resolve_fresh_create_image(self, config: Dict[str, Any], template_cloud_name: str) -> str:
        explicit = str(
            config.get("fresh_create_image")
            or self.settings.MYT_XHS_CREATE_IMAGE_NAME
            or ""
        ).strip()
        if explicit:
            return explicit
        if template_cloud_name:
            payload = await self.host_api.list_android_clouds(name=template_cloud_name)
            items = self.host_api.extract_items(payload)
            for item in items:
                if str(item.get("name") or "").strip() == template_cloud_name:
                    image_name = str(item.get("image") or "").strip()
                    if image_name:
                        await self._log(f"新建云机未显式指定镜像，回退复用母体镜像: {image_name}")
                        return image_name
        raise RuntimeError("未配置新建云机镜像 fresh_create_image，也无法从母体云机推断镜像")

    def _resolve_fresh_create_dns(self, config: Dict[str, Any]) -> str:
        return str(
            config.get("fresh_create_dns")
            or self.settings.MYT_XHS_CREATE_DNS
            or "223.5.5.5"
        ).strip() or "223.5.5.5"

    async def _wait_for_new_cloud_on_index(
        self,
        index_num: int,
        *,
        before_ids: set[str],
        timeout: int = 240,
        interval: float = 2.0,
    ) -> Optional[Dict[str, Any]]:
        deadline = time.time() + timeout
        while time.time() < deadline:
            payload = await self.host_api.list_android_clouds(index_num=index_num)
            items = self.host_api.extract_items(payload)
            for item in items:
                if str(item.get("id")) not in before_ids:
                    return item
            await asyncio.sleep(interval)
        return None

    async def _resolve_backup_file(self, config: Dict[str, Any]) -> Path:
        candidate = str(config.get("template_backup_file") or self.settings.MYT_XHS_TEMPLATE_BACKUP_FILE or "").strip()
        if candidate:
            path = Path(candidate).expanduser()
            if path.exists():
                return path

            await self._log(f"固定完整备份文件不存在，尝试自动回补: {path}", level="warning")

            template_cloud_name = str(
                config.get("template_cloud_name")
                or self.settings.MYT_XHS_TEMPLATE_CLOUD_NAME
                or ""
            ).strip()
            if not template_cloud_name:
                raise RuntimeError(f"固定完整备份文件不存在，且未配置 template_cloud_name: {path}")

            backup_dir = path.parent
            backup_dir.mkdir(parents=True, exist_ok=True)
            latest_cached = self._find_latest_template_backup(backup_dir, template_cloud_name)
            if latest_cached is not None:
                await self._log(f"找到同母体最近导出备份，直接复用: {latest_cached.name}")
                return latest_cached

            await self._log(f"从固定母体实时导出完整备份: {template_cloud_name}")
            export_result = await self.host_api.export_android_cloud(template_cloud_name, timeout=1800)
            data = export_result.get("data") or {}
            export_name = data.get("exportName") or export_result.get("exportName")
            if not export_name:
                raise RuntimeError(export_result.get("message") or export_result.get("error") or "导出完整备份失败")
            destination = backup_dir / str(export_name)
            await self._log(f"开始下载完整备份: {export_name}")
            download_result = await self.host_api.download_backup(str(export_name), destination)
            if not download_result.get("success"):
                raise RuntimeError(download_result.get("message") or download_result.get("error") or "下载完整备份失败")
            await self._log(f"完整备份已回补: {destination.name}")
            return destination

        template_cloud_name = str(
            config.get("template_cloud_name")
            or self.settings.MYT_XHS_TEMPLATE_CLOUD_NAME
            or ""
        ).strip()
        if not template_cloud_name:
            raise RuntimeError("未配置固定完整备份文件 template_backup_file，也未配置 template_cloud_name")

        backup_dir = PROJECT_ROOT / "tmp-backups"
        backup_dir.mkdir(parents=True, exist_ok=True)
        latest_cached = self._find_latest_template_backup(backup_dir, template_cloud_name)
        if latest_cached is not None:
            await self._log(f"未显式指定备份文件，复用最近导出备份: {latest_cached.name}")
            return latest_cached

        await self._log(f"未找到本地完整备份，开始从固定母体导出: {template_cloud_name}")
        export_result = await self.host_api.export_android_cloud(template_cloud_name, timeout=1800)
        data = export_result.get("data") or {}
        export_name = data.get("exportName") or export_result.get("exportName")
        if not export_name:
            raise RuntimeError(export_result.get("message") or export_result.get("error") or "导出完整备份失败")
        destination = backup_dir / str(export_name)
        download_result = await self.host_api.download_backup(str(export_name), destination)
        if not download_result.get("success"):
            raise RuntimeError(download_result.get("message") or download_result.get("error") or "下载完整备份失败")
        await self._log(f"完整备份已下载到本地缓存: {destination.name}")
        return destination

    @staticmethod
    def _find_latest_template_backup(directory: Path, template_cloud_name: str) -> Optional[Path]:
        if not directory.exists():
            return None
        pattern = f"{template_cloud_name}-*.tar.gz"
        candidates = [item for item in directory.glob(pattern) if item.is_file()]
        if not candidates:
            return None
        return max(candidates, key=lambda item: item.stat().st_mtime)

    def _resolve_target_index(self, config: Dict[str, Any]) -> int:
        if config.get("target_index") is not None:
            index_num = int(config["target_index"])
            if not 1 <= index_num <= TARGET_SLOT_MAX:
                raise RuntimeError(f"target_index 超出范围: {index_num}")
            return index_num
        start = int(config.get("index_scan_start") or 1)
        end = int(config.get("index_scan_end") or TARGET_SLOT_MAX)
        for index_num in range(start, min(end, TARGET_SLOT_MAX) + 1):
            return index_num
        raise RuntimeError("没有可用坑位")

    async def _switch_model_and_wait(
        self,
        target: Dict[str, Any],
        config: Dict[str, Any],
        *,
        local_model_override: Optional[str] = None,
        current_model_hint: Optional[str] = None,
        stage_label: str = "导入后切换到指定机型",
    ) -> None:
        cloud = target.get("cloud") or {}
        cloud_name = str(cloud.get("name") or target.get("device_name") or "").strip()
        if not cloud_name:
            raise RuntimeError("缺少云机名称，无法切换机型")
        dynamic_single_switch_model = bool(config.get("dynamic_single_switch_model_selection", True))
        current_model_hint = self._clean_text(current_model_hint) or self._resolve_current_model_hint(target)
        if not current_model_hint and bool(config.get("probe_current_model_before_switch", False)):
            try:
                snapshot_result = await asyncio.to_thread(
                    self._capture_one_click_identity_snapshot_sync,
                    target,
                )
                if snapshot_result.get("success"):
                    current_model_hint = self._clean_text(
                        (snapshot_result.get("snapshot") or {}).get("model")
                    )
            except Exception:
                current_model_hint = ""
        local_model = str(local_model_override or "").strip()
        online_model: Dict[str, Any] = {}
        if not local_model:
            if dynamic_single_switch_model:
                local_model, online_model = await self._resolve_dynamic_switch_model(
                    current_model=current_model_hint,
                    config=config,
                )
            else:
                local_model = str(
                    config.get("local_model")
                    or config.get("target_model")
                    or self.settings.MYT_XHS_TARGET_MODEL
                ).strip()
        if bool(config.get("prevent_same_model_switch", True)):
            if not dynamic_single_switch_model:
                resolved_model = self._resolve_non_same_local_model(
                    desired_model=local_model,
                    current_model=current_model_hint,
                    config=config,
                )
                if resolved_model != local_model:
                    await self._log(
                        f"禁止切换相同机型：当前 {current_model_hint or '未知'}，"
                        f"原目标 {local_model}，已改切候选备用机型 {resolved_model}"
                    )
                    local_model = resolved_model
        if current_model_hint and self._local_model_matches_device_model(local_model, current_model_hint):
            raise RuntimeError(
                f"禁止切换相同机型：当前机型={current_model_hint} 目标机型={local_model}"
            )
        previous_switch_target = getattr(self, "_current_switch_target", None)
        self._current_switch_target = target
        await self._log(
            f"{stage_label} {local_model}"
            + (f"（切换前机型 {current_model_hint}）" if current_model_hint else "")
        )
        try:
            if bool(config.get("allow_online_model_fallback", True)) and not online_model:
                online_model = await self._resolve_online_model_for_local_model(
                    local_model=local_model,
                    current_model=current_model_hint,
                    config=config,
                )
                if online_model:
                    await self._log(
                        "本地机型包可能不存在或需在线拉取，改用线上机型 "
                        f"{online_model.get('name')} modelId={online_model.get('id')} 进行切换"
                    )
            if online_model:
                result = await self.host_api.switch_android_model(
                    cloud_name,
                    model_id=str(online_model.get("id") or ""),
                )
            else:
                result = await self.host_api.switch_android_model(cloud_name, local_model=local_model)
        finally:
            if previous_switch_target is None:
                with contextlib.suppress(Exception):
                    delattr(self, "_current_switch_target")
            else:
                self._current_switch_target = previous_switch_target
        if not self.host_api.is_success(result):
            raise RuntimeError(result.get("message") or result.get("error") or f"切换机型失败: {local_model}")
        await self._log(
            f"切换机型执行完成，切换前={current_model_hint or '未知'} "
            f"切换后={online_model.get('name') if online_model else local_model}"
        )
        switch_ready_config = dict(config)
        switch_ready_config["device_ready_timeout_seconds"] = int(
            config.get("switch_model_ready_timeout_seconds") or 90
        )
        switch_ready_config["device_restart_attempts"] = int(
            config.get("switch_model_restart_attempts")
            or config.get("device_restart_attempts")
            or 2
        )
        switch_ready_config["device_ready_stable_checks"] = int(
            config.get("switch_model_ready_stable_checks")
            or max(3, int(config.get("device_ready_stable_checks") or 2))
        )
        switch_ready_config["device_ready_extra_wait_before_restart_seconds"] = int(
            config.get("switch_model_extra_wait_before_restart_seconds")
            or max(10, int(config.get("device_ready_extra_wait_before_restart_seconds") or 0))
        )
        ready = await self._wait_for_device_ready(
            target,
            switch_ready_config,
            allow_restart=True,
            require_host_adb=True,
        )
        if not ready.get("success"):
            raise RuntimeError(ready.get("error") or "切换机型后设备未就绪")

    async def _ensure_final_model_after_new_device(
        self,
        target: Dict[str, Any],
        config: Dict[str, Any],
    ) -> None:
        if not bool(config.get("ensure_final_model_after_new_device", False)):
            return

        final_model = self._clean_text(
            config.get("final_local_model_after_new_device")
            or config.get("final_local_model")
            or config.get("target_final_model")
        )
        if not final_model:
            return

        current_model = self._clean_text(self._resolve_current_model_hint(target))
        try:
            snapshot_result = await asyncio.to_thread(
                self._capture_one_click_identity_snapshot_sync,
                target,
            )
            if snapshot_result.get("success"):
                snapshot_model = self._clean_text(
                    (snapshot_result.get("snapshot") or {}).get("model")
                )
                if snapshot_model:
                    current_model = snapshot_model
        except Exception:
            pass

        if current_model and self._local_model_matches_device_model(final_model, current_model):
            await self._log(f"一键新机后最终机型已符合要求: {current_model}")
            return

        await self._stage(38, "一键新机后校正最终机型")
        await self._log(
            f"一键新机后当前机型 {current_model or '未知'}，按配置切回最终机型 {final_model}"
        )
        final_switch_config = dict(config)
        final_switch_config["dynamic_single_switch_model_selection"] = False
        final_switch_config["prevent_same_model_switch"] = False
        final_switch_config["local_model"] = final_model
        await self._switch_model_and_wait(
            target,
            final_switch_config,
            local_model_override=final_model,
            current_model_hint=current_model,
            stage_label="一键新机后校正最终机型",
        )
        await self._run_new_device_environment_gate(
            target,
            config,
            reason="一键新机后校正最终机型",
            require_xhs=False,
            run_preflight=bool(config.get("preflight_after_new_device_identity_refresh", False)),
        )

    @staticmethod
    def _is_device_offline_error(exc: Exception) -> bool:
        text = str(exc or "").strip().lower()
        if not text:
            return False
        indicators = (
            "device offline",
            "adb 设备未就绪",
            "设备未就绪",
            "unable to connect to uiautomator2 server",
            "offline",
            "closed",
            "timed out",
            "timeoutexpired",
        )
        return any(indicator in text for indicator in indicators)

    async def _run_sync_device_operation_with_recovery(
        self,
        target: Dict[str, Any],
        config: Dict[str, Any],
        operation_name: str,
        operation: Callable[[Dict[str, Any]], None],
    ) -> None:
        try:
            await asyncio.to_thread(operation, target)
            return
        except Exception as exc:
            if not self._is_device_offline_error(exc):
                raise
            await self._log(
                f"{operation_name} 时检测到设备离线，尝试等待恢复后重试",
                level="warning",
            )
            recovery_config = dict(config)
            recovery_config["device_ready_timeout_seconds"] = max(
                120,
                int(config.get("device_ready_timeout_seconds") or 180),
            )
            recovery_config["device_restart_attempts"] = max(
                1,
                int(config.get("device_restart_attempts") or 1),
            )
            recovery_config["device_ready_stable_checks"] = max(
                3,
                int(config.get("device_ready_stable_checks") or 2),
            )
            recovery_config["device_ready_extra_wait_before_restart_seconds"] = max(
                8,
                int(config.get("device_ready_extra_wait_before_restart_seconds") or 0),
            )
            ready = await self._wait_for_device_ready(
                target,
                recovery_config,
                allow_restart=True,
                require_host_adb=True,
            )
            if not ready.get("success"):
                raise RuntimeError(
                    f"{operation_name} 前恢复设备失败: {ready.get('error') or str(exc)}"
                ) from exc
            await self._log(f"{operation_name} 前设备已恢复，开始重试")
            await asyncio.to_thread(operation, target)

    async def _wait_for_device_ready(
        self,
        target: Dict[str, Any],
        config: Dict[str, Any],
        allow_restart: bool = True,
        require_host_adb: bool = True,
    ) -> Dict[str, Any]:
        timeout_seconds = int(config.get("device_ready_timeout_seconds") or 180)
        interval_seconds = float(config.get("device_ready_check_interval_seconds") or 5.0)
        restart_attempts = int(config["device_restart_attempts"]) if config.get("device_restart_attempts") is not None else 1
        stable_checks = max(1, int(config.get("device_ready_stable_checks") or 2))
        extra_wait_before_restart_seconds = max(
            0,
            int(config.get("device_ready_extra_wait_before_restart_seconds") or 0),
        )

        for attempt in range(restart_attempts + 1):
            async def _probe_until(deadline_ts: float) -> Optional[Dict[str, Any]]:
                consecutive_ready = 0
                while time.time() < deadline_ts:
                    host_ip = self._resolve_target_host_ip(target, preferred_port=target.get("api_port") or target.get("adb_port"))
                    api_port = target.get("api_port")
                    adb_port = target.get("adb_port")
                    if api_port and not self._tcp_port_open_sync(host_ip, int(api_port), timeout=2.0):
                        consecutive_ready = 0
                        await asyncio.sleep(interval_seconds)
                        continue
                    if require_host_adb and adb_port and not self._tcp_port_open_sync(host_ip, int(adb_port), timeout=2.0):
                        consecutive_ready = 0
                        await asyncio.sleep(interval_seconds)
                        continue
                    if require_host_adb:
                        api_result, adb_result = await asyncio.gather(
                            asyncio.to_thread(self._device_api_ready_sync, target),
                            asyncio.to_thread(self._host_adb_ready_sync, target),
                            return_exceptions=True,
                        )
                        api_ok = api_result is True
                        adb_ok = adb_result is True
                    else:
                        api_result = await asyncio.to_thread(self._device_api_ready_sync, target)
                        api_ok = api_result is True
                        adb_ok = False
                    if api_ok and (adb_ok or not require_host_adb):
                        consecutive_ready += 1
                        if consecutive_ready < stable_checks:
                            await asyncio.sleep(min(interval_seconds, 2.0))
                            continue
                        return {
                            "success": True,
                            "api_ok": api_ok,
                            "adb_ok": adb_ok,
                            "attempt": attempt + 1,
                        }
                    consecutive_ready = 0
                    await asyncio.sleep(interval_seconds)
                return None

            deadline = time.time() + timeout_seconds
            ready_result = await _probe_until(deadline)
            if ready_result:
                return ready_result

            if extra_wait_before_restart_seconds > 0 and allow_restart and attempt < restart_attempts:
                await self._log(
                    f"设备未就绪，先额外等待 {extra_wait_before_restart_seconds}s 后再决定是否重启",
                    level="warning",
                )
                extended_ready_result = await _probe_until(time.time() + extra_wait_before_restart_seconds)
                if extended_ready_result:
                    return extended_ready_result

            if allow_restart and attempt < restart_attempts:
                cloud_name = str((target.get("cloud") or {}).get("name") or target.get("device_name") or "").strip()
                if cloud_name:
                    await self._log(f"设备未就绪，尝试启动/重启恢复: {cloud_name}", level="warning")
                    start_succeeded = False
                    try:
                        start_result = await self.host_api.start_android_cloud(cloud_name)
                        start_succeeded = self.host_api.is_success(start_result)
                    except Exception as exc:
                        await self._log(f"启动云机失败，改用重启恢复: {cloud_name} -> {exc}", level="warning")
                    if not start_succeeded:
                        await self.host_api.restart_android_cloud(cloud_name)
                    await asyncio.sleep(8)

        return {
            "success": False,
            "error": f"设备在 {timeout_seconds}s 内未 ready: api_port={target.get('api_port')} adb_port={target.get('adb_port')}",
        }

    @staticmethod
    def _tcp_port_open_sync(host: str, port: int, timeout: float = 2.0) -> bool:
        if not host or not port:
            return False
        try:
            with socket.create_connection((str(host), int(port)), timeout=timeout):
                return True
        except Exception:
            return False

    def _device_api_ready_sync(self, target: Dict[str, Any]) -> bool:
        api_port = target.get("api_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=api_port)
        if not api_port:
            return False
        try:
            client = MoyuntengV3Client(str(host_ip), int(api_port), timeout=10)
            try:
                result = client.execute_adb_command("echo ready")
                if isinstance(result, dict):
                    code = result.get("code")
                    text = str(result.get("data") or result.get("msg") or result.get("raw") or result).lower()
                    return code in (None, 0, 200) or "ready" in text
                return True
            finally:
                client.close()
        except Exception:
            # 设备 API 有时 TCP 探测会被本机网络/代理策略误判；真实请求失败后再兜底做端口探测。
            return self._tcp_port_open_sync(host_ip, int(api_port), timeout=2.0)

    def _proxy_api_ready_sync(self, target: Dict[str, Any]) -> bool:
        api_port = target.get("api_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=api_port)
        if not api_port:
            return False
        if not self._tcp_port_open_sync(host_ip, int(api_port), timeout=2.0):
            return False
        try:
            client = MoyuntengV3Client(str(host_ip), int(api_port), timeout=10)
            try:
                client.query_proxy_status()
                return True
            finally:
                client.close()
        except Exception:
            return False

    def _host_adb_ready_sync(self, target: Dict[str, Any]) -> bool:
        adb_port = target.get("adb_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=adb_port)
        if not adb_port:
            return False
        if not self._tcp_port_open_sync(host_ip, int(adb_port), timeout=2.0):
            return False
        serial = f"{host_ip}:{int(adb_port)}"
        try:
            subprocess.run(["adb", "connect", serial], check=False, capture_output=True, text=True, timeout=15)
            state = subprocess.run(
                ["adb", "-s", serial, "get-state"],
                check=False,
                capture_output=True,
                text=True,
                timeout=15,
            )
            state_output = "\n".join(
                part.strip() for part in (state.stdout, state.stderr) if part and part.strip()
            ).lower()
            if state.returncode != 0 or "device" not in state_output or "offline" in state_output:
                return False
            probe = subprocess.run(
                ["adb", "-s", serial, "shell", "echo ready"],
                check=False,
                capture_output=True,
                text=True,
                timeout=15,
            )
            probe_output = "\n".join(
                part.strip() for part in (probe.stdout, probe.stderr) if part and part.strip()
            ).lower()
            return probe.returncode == 0 and "ready" in probe_output and "offline" not in probe_output
        except Exception:
            return False

    def _adb_shell_sync(self, target: Dict[str, Any], command: str, timeout: int = 20) -> subprocess.CompletedProcess:
        adb_port = target.get("adb_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=adb_port)
        if not adb_port:
            raise RuntimeError("缺少 adb_port")
        serial = f"{host_ip}:{int(adb_port)}"
        subprocess.run(["adb", "connect", serial], check=False, capture_output=True, text=True, timeout=15)
        state = subprocess.run(
            ["adb", "-s", serial, "get-state"],
            check=False,
            capture_output=True,
            text=True,
            timeout=15,
        )
        state_output = "\n".join(
            part.strip() for part in (state.stdout, state.stderr) if part and part.strip()
        ).lower()
        if state.returncode != 0 or "device" not in state_output or "offline" in state_output:
            raise RuntimeError(f"ADB 设备未就绪: {serial} ({state_output or 'unknown'})")
        result = subprocess.run(
            ["adb", "-s", serial, "shell", command],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        output = "\n".join(
            part.strip() for part in (result.stdout, result.stderr) if part and part.strip()
        ).lower()
        if result.returncode != 0 or "offline" in output:
            raise RuntimeError(f"ADB shell 执行失败: {serial} {command} ({output or f'rc={result.returncode}'})")
        return result

    def _adb_serial_for_target(self, target: Dict[str, Any]) -> str:
        adb_port = target.get("adb_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=adb_port)
        if not host_ip or not adb_port:
            raise RuntimeError("缺少 host_ip/adb_port")
        return f"{host_ip}:{int(adb_port)}"

    def _run_v3_runtime_fix_once_sync(self, target: Dict[str, Any]) -> Dict[str, Any]:
        serial = self._adb_serial_for_target(target)
        return run_xhs_environment_repair_sync(serial)

    def _run_android_env_preflight_sync(
        self,
        target: Dict[str, Any],
        *,
        require_xhs: bool = True,
        require_runtime_fix_embedded: bool = False,
    ) -> Dict[str, Any]:
        if not XHS_ANDROID_ENV_PREFLIGHT_SCRIPT.exists():
            return {
                "success": False,
                "error": f"preflight_script_missing:{XHS_ANDROID_ENV_PREFLIGHT_SCRIPT}",
            }
        serial = self._adb_serial_for_target(target)
        cmd = [
            sys.executable,
            str(XHS_ANDROID_ENV_PREFLIGHT_SCRIPT),
            "--serial",
            serial,
            "--json",
        ]
        if require_xhs:
            cmd.append("--require-xhs")
        if require_runtime_fix_embedded:
            cmd.append("--require-runtime-fix-embedded")
        if require_xhs or require_runtime_fix_embedded:
            cmd.append("--require-phone-baseline-embedded")
        completed = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True,
            cwd=str(PROJECT_ROOT),
            timeout=90,
        )
        stdout = completed.stdout or ""
        stderr = completed.stderr or ""
        try:
            payload = json.loads(stdout)
        except Exception:
            payload = {
                "serial": serial,
                "ok": False,
                "checks": [],
                "parse_error": True,
                "stdout_tail": stdout[-3000:],
                "stderr_tail": stderr[-2000:],
            }
        payload["success"] = bool(payload.get("ok")) and completed.returncode == 0
        payload["returncode"] = completed.returncode
        if stderr.strip():
            payload["stderr_tail"] = stderr[-2000:]
        return payload

    @staticmethod
    def _summarize_required_preflight_failures(preflight: Dict[str, Any]) -> List[str]:
        failures: List[str] = []
        for item in preflight.get("checks") or []:
            if item.get("ok") or not item.get("required", True):
                continue
            name = str(item.get("name") or "unknown")
            detail = str(item.get("detail") or "").strip()
            failures.append(f"{name}: {detail}" if detail else name)
        return failures

    async def _run_new_device_environment_gate(
        self,
        target: Dict[str, Any],
        config: Dict[str, Any],
        *,
        reason: str,
        require_xhs: bool = True,
        run_preflight: bool = True,
    ) -> Dict[str, Any]:
        if not bool(config.get("new_device_environment_gate_enabled", True)):
            return {"success": True, "skipped": True, "reason": "disabled"}

        require_self_heal = bool(config.get("require_new_device_self_healing_image", False))
        if require_self_heal:
            await self._log(f"{reason}后执行只读自愈底座验收，确认系统层已内置运行态修复链")
            preflight = await asyncio.to_thread(
                self._run_android_env_preflight_sync,
                target,
                require_xhs=require_xhs,
                require_runtime_fix_embedded=True,
            )
            if not preflight.get("success"):
                failures = self._summarize_required_preflight_failures(preflight)
                raise RuntimeError(
                    f"{reason}后系统自愈底座未通过，停止继续操作: "
                    + ("; ".join(failures[:6]) if failures else str(preflight)[-1200:])
                )
            await self._log(f"{reason}后系统自愈底座验收通过")
            return {"success": True, "self_healing_image": True, "preflight": preflight}

        await self._log(f"{reason}后执行运行态环境修复，恢复 DNS/网络时间/Private DNS 基线")
        fix_result = await asyncio.to_thread(self._run_v3_runtime_fix_once_sync, target)
        if not fix_result.get("success"):
            raise RuntimeError(
                f"{reason}后运行态环境修复失败: "
                f"{fix_result.get('reason') or fix_result.get('run_output') or fix_result.get('push_output') or fix_result}"
            )

        settle_seconds = float(config.get("new_device_environment_settle_seconds") or 2.0)
        if settle_seconds > 0:
            await asyncio.sleep(settle_seconds)

        if not run_preflight:
            await self._log(f"{reason}后运行态环境修复已完成；严格联网预检将在代理稳定/注册或发布前执行")
            return {"success": True, "runtime_fix": fix_result, "preflight_skipped": True}

        preflight = await asyncio.to_thread(
            self._run_android_env_preflight_sync,
            target,
            require_xhs=require_xhs,
        )
        if not preflight.get("success"):
            failures = self._summarize_required_preflight_failures(preflight)
            raise RuntimeError(
                f"{reason}后环境预检未通过，停止继续操作: "
                + ("; ".join(failures[:6]) if failures else str(preflight)[-1200:])
            )
        await self._log(f"{reason}后环境预检通过，DNS/网络时间/Private DNS 已稳定")
        return {"success": True, "runtime_fix": fix_result, "preflight": preflight}

    def _resolve_xhs_install_apk_path(self) -> Optional[Path]:
        candidate = str(getattr(self.settings, "MYT_XHS_INSTALL_APK_PATH", "") or "").strip()
        if candidate:
            path = Path(candidate).expanduser()
            if path.exists():
                return path.resolve()
        if DEFAULT_XHS_INSTALL_APK.exists():
            return DEFAULT_XHS_INSTALL_APK.resolve()
        return None

    def _adb_install_local_apk_sync(self, target: Dict[str, Any], apk_path: Path, timeout: int = 240) -> subprocess.CompletedProcess:
        adb_port = target.get("adb_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=adb_port)
        if not adb_port:
            raise RuntimeError("缺少 adb_port")
        serial = f"{host_ip}:{int(adb_port)}"
        subprocess.run(["adb", "connect", serial], check=False, capture_output=True, text=True, timeout=15)
        result = subprocess.run(
            ["adb", "-s", serial, "install", "-r", str(apk_path)],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        output = "\n".join(
            part.strip() for part in (result.stdout, result.stderr) if part and part.strip()
        )
        lowered_output = output.lower()
        if result.returncode != 0 or "failure" in lowered_output:
            raise RuntimeError(
                f"ADB 安装小红书失败: {serial} {apk_path} ({output or f'rc={result.returncode}'})"
            )
        return result

    def _wait_for_boot_and_xhs_ready_sync(self, target: Dict[str, Any], timeout_seconds: int = 150) -> None:
        deadline = time.time() + max(timeout_seconds, 30)
        last_error: Optional[Exception] = None
        install_attempted = False
        apk_path = self._resolve_xhs_install_apk_path()

        while time.time() < deadline:
            try:
                boot = self._adb_shell_sync(target, "getprop sys.boot_completed", timeout=15)
                boot_value = (boot.stdout or "").strip()
                if boot_value != "1":
                    raise RuntimeError(f"系统尚未完全启动: sys.boot_completed={boot_value or '-'}")

                try:
                    package_result = self._adb_shell_sync(target, f"pm path {XHS_PACKAGE}", timeout=20)
                    package_output = "\n".join(
                        part.strip() for part in (package_result.stdout, package_result.stderr) if part and part.strip()
                    )
                except Exception as pm_exc:
                    # `pm path` 在包不存在时会返回 rc=1，旧逻辑会直接抛出，
                    # 导致下面的自动补装 APK 分支永远走不到；6 号坑位就是这个问题。
                    package_output = str(pm_exc)
                if "package:" not in package_output.lower():
                    transient_device_error = any(
                        marker in package_output.lower()
                        for marker in ("offline", "unauthorized", "device not found", "no devices")
                    )
                    if apk_path is not None and not install_attempted and not transient_device_error:
                        self._adb_install_local_apk_sync(target, apk_path)
                        install_attempted = True
                        time.sleep(6)
                        continue
                    raise RuntimeError(
                        f"新机中未发现小红书安装层，且无法自动补装: {package_output or 'package missing'}"
                    )

                clear_result = self._adb_shell_sync(target, f"pm clear {XHS_PACKAGE}", timeout=60)
                clear_output = "\n".join(
                    part.strip() for part in (clear_result.stdout, clear_result.stderr) if part and part.strip()
                )
                if "success" not in clear_output.lower():
                    raise RuntimeError(f"pm clear 返回异常: {clear_output or 'unknown'}")
                return
            except Exception as exc:
                last_error = exc
                time.sleep(3)

        if last_error is not None:
            raise last_error
        raise RuntimeError("等待小红书安装层可清理超时")

    def _preclear_xhs_data_sync(self, target: Dict[str, Any]) -> None:
        cloud_name = str((target.get("cloud") or {}).get("name") or target.get("device_name") or "").strip() or None
        self._assert_cloud_safe(cloud_name)
        commands = [
            ("input keyevent HOME", 20),
            (f"am force-stop {XHS_PACKAGE}", 20),
            (f"pm clear {XHS_PACKAGE}", 60),
            *((f"rm -rf {shlex.quote(directory)}", 40) for directory in SDCARD_CLEAR_DIRS),
            (f"rm -f {shlex.quote('/data/local/tmp/xiaohongshu (1).apk')}", 20),
            ("sync >/dev/null 2>&1 || true", 20),
            ("input keyevent HOME", 20),
        ]
        last_error: Optional[Exception] = None
        for attempt in range(1, 6):
            try:
                self._wait_for_boot_and_xhs_ready_sync(target)
                for command, timeout in commands:
                    self._adb_shell_sync(target, command, timeout=timeout)
                self._verify_preclear_xhs_data_sync(target)
                return
            except Exception as exc:
                last_error = exc
                if attempt >= 5:
                    break
                time.sleep(min(2 * attempt, 6))
        if last_error is not None:
            raise last_error

    def _verify_preclear_xhs_data_sync(self, target: Dict[str, Any]) -> None:
        checks = {
            "/data/data/com.xingin.xhs": 16,
            "/data/user/0/com.xingin.xhs": 16,
            "/data/user_de/0/com.xingin.xhs": 16,
        }
        for path, limit_kb in checks.items():
            result = self._adb_shell_sync(
                target,
                f"sh -c 'du -sk {path} 2>/dev/null | awk \"{{print $1}}\" || true'",
                timeout=20,
            )
            size_kb = 0
            output = (result.stdout or "").strip()
            if output.isdigit():
                size_kb = int(output)
            if size_kb > limit_kb:
                raise RuntimeError(f"小红书数据清理不完整: {path}={size_kb}KB")

        external_dirs = [
            path
            for path in SDCARD_CLEAR_DIRS
            if str(path).strip()
            and "xiaohongshu (1).apk" not in str(path)
        ]
        for path in external_dirs:
            result = self._adb_shell_sync(
                target,
                (
                    f"sh -c \"if [ -d {shlex.quote(path)} ]; then "
                    f"find {shlex.quote(path)} -mindepth 1 -print -quit 2>/dev/null; fi\""
                ),
                timeout=20,
            )
            leftover = str(result.stdout or "").strip()
            if leftover:
                raise RuntimeError(f"小红书外置残留未清干净: {path} -> {leftover}")

    def _apply_resolution_baseline_sync(self, target: Dict[str, Any]) -> None:
        width = str(self.settings.MYT_V3_DOBOX_WIDTH)
        height = str(self.settings.MYT_V3_DOBOX_HEIGHT)
        dpi = str(self.settings.MYT_V3_DOBOX_DPI)
        self._adb_shell_sync(target, f"wm size {width}x{height}")
        self._adb_shell_sync(target, f"wm density {dpi}")

    def _reset_foreground_noise_sync(self, target: Dict[str, Any]) -> None:
        commands = [
            'input keyevent HOME',
            'am force-stop com.android.ext',
            'input keyevent HOME',
        ]
        for command in commands:
            try:
                self._adb_shell_sync(target, command, timeout=20)
            except Exception:
                continue

    async def _assign_proxy_if_needed(self, target: Dict[str, Any], config: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        if not bool(config.get("assign_proxy_before_register")):
            return None

        provider = str(config.get("proxy_provider") or "benfuip").strip().lower()
        if provider not in {"canghaiip", "benfuip"}:
            await self._log(f"当前未接入该代理链路，跳过 provider={provider}", level="warning")
            return None

        lock_key = self._build_proxy_assign_lock_key(target, config)
        async with self._get_proxy_assign_lock(lock_key):
            manual_endpoint = str(config.get("proxy_endpoint") or "").strip()
            selection_attempts = max(1, int(config.get("proxy_selection_attempts") or 1))
            speedtest_retry_limit = max(0, int(config.get("proxy_speedtest_retry_limit") or 1))
            retry_only_on_speedtest = bool(config.get("proxy_retry_only_on_speedtest", True))
            retry_delay_seconds = max(1.0, float(config.get("proxy_selection_retry_delay_seconds") or 8.0))
            base_latency = float(config.get("proxy_max_latency_seconds") or 3.5)
            base_download = float(config.get("proxy_min_download_kbps") or 12.0)
            relaxed_latency = float(config.get("proxy_relaxed_max_latency_seconds") or max(base_latency, base_latency + 2.0))
            relaxed_download = float(
                config.get("proxy_relaxed_min_download_kbps")
                or max(1.0, min(base_download, base_download * 0.5))
            )
            relax_after_speedtest_failures = max(
                1,
                int(config.get("proxy_relax_after_speedtest_failures") or 1),
            )
            recent_errors: List[str] = []
            dynamic_exclude_ips = {
                str(item).strip()
                for item in self._normalize_text_list(config.get("exclude_proxy_ips"))
                if str(item).strip()
            }
            current_cloud_name = self._resolve_proxy_context_cloud_name(target, config)
            current_slot_index = self._resolve_proxy_context_slot_index(target, config)
            if provider == "benfuip" and current_slot_index is not None:
                slot_order_id = self._resolve_active_slot_benfu_order_id(current_slot_index)
                if slot_order_id:
                    requested_ipids = self._normalize_text_list(config.get("benfuip_ipids"))
                    if requested_ipids != [str(slot_order_id)]:
                        await self._log(
                            "奔富订单已按当前坑位绑定覆盖: "
                            f"slot={current_slot_index} ipid={slot_order_id}"
                            + (f" old={requested_ipids}" if requested_ipids else ""),
                            level="warning",
                        )
                    config = dict(config)
                    config["benfuip_ipids"] = [str(slot_order_id)]
            total_attempts = max(selection_attempts, 1 + speedtest_retry_limit)
            speedtest_retries_used = 0
            relax_next_attempt = False
            force_benfuip_live_exchange_next_attempt = False
            benfuip_exchange_min_interval_seconds = max(
                retry_delay_seconds,
                float(config.get("benfuip_exchange_min_interval_seconds") or 21.0),
            )
            last_benfuip_exchange_attempt_at = 0.0

            for attempt in range(1, total_attempts + 1):
                attempt_config = dict(config)
                if current_cloud_name and not str(attempt_config.get("_current_cloud_name") or "").strip():
                    attempt_config["_current_cloud_name"] = current_cloud_name
                if current_slot_index is not None and attempt_config.get("_current_slot_index") in {None, ""}:
                    attempt_config["_current_slot_index"] = current_slot_index
                if dynamic_exclude_ips:
                    attempt_config["exclude_proxy_ips"] = sorted(dynamic_exclude_ips)
                if force_benfuip_live_exchange_next_attempt and provider == "benfuip":
                    attempt_config["benfuip_live_exchange"] = True
                    attempt_config["require_new_proxy_ip"] = True
                    await self._log(
                        "上一轮奔富代理测速失败，本轮先换线拿新 IP，避免重复测试同一条慢线",
                        level="warning",
                    )
                    force_benfuip_live_exchange_next_attempt = False
                if relax_next_attempt:
                    attempt_config["proxy_max_latency_seconds"] = relaxed_latency
                    attempt_config["proxy_min_download_kbps"] = relaxed_download
                    await self._log(
                        "上一轮代理测速失败，本轮仅放宽一次测速阈值后重试: "
                        f"latency<={relaxed_latency:.3f}s download>={relaxed_download:.3f}KB/s",
                        level="warning",
                    )
                    relax_next_attempt = False
                candidate_ips: List[str] = []
                try:
                    candidates: List[Dict[str, Any]]
                    if manual_endpoint:
                        parsed = self._parse_proxy_endpoint(
                            manual_endpoint,
                            attempt_config.get("proxy_username"),
                            attempt_config.get("proxy_password"),
                        )
                        parsed["source"] = "manual"
                        candidates = [parsed]
                    elif provider == "benfuip":
                        if bool(attempt_config.get("benfuip_live_exchange")):
                            now_monotonic = time.monotonic()
                            elapsed = now_monotonic - last_benfuip_exchange_attempt_at
                            if last_benfuip_exchange_attempt_at > 0 and elapsed < benfuip_exchange_min_interval_seconds:
                                wait_seconds = benfuip_exchange_min_interval_seconds - elapsed
                                await self._log(
                                    "奔富换线需满足平台间隔限制，等待后再换线，避免浪费尝试次数: "
                                    f"{wait_seconds:.1f}s",
                                    level="warning",
                                )
                                await asyncio.sleep(wait_seconds)
                            last_benfuip_exchange_attempt_at = time.monotonic()
                        candidates = await self._collect_benfuip_proxy_candidates(attempt_config)
                    else:
                        candidates = await self._collect_canghai_proxy_candidates(attempt_config)
                    candidate_ips = [
                        str(item.get("ip") or item.get("endpoint_host") or "").strip()
                        for item in candidates
                        if str(item.get("ip") or item.get("endpoint_host") or "").strip()
                    ]
                    if not candidates:
                        provider_label = "奔富" if provider == "benfuip" else "沧海"
                        raise RuntimeError(f"未找到可用的{provider_label}代理候选")

                    selected = await self._select_best_proxy_candidate(candidates, attempt_config)
                    await self._apply_proxy_to_device(target, selected, attempt_config)
                    if attempt > 1:
                        await self._log(
                            f"代理在第 {attempt}/{total_attempts} 次尝试时设置成功: "
                            f"{selected.get('ip')}:{selected.get('port')}"
                        )
                    return selected
                except Exception as exc:
                    error_text = str(exc).strip() or exc.__class__.__name__
                    recent_errors.append(error_text)
                    is_speedtest_error = self._is_proxy_speedtest_error(error_text)
                    is_selection_refresh_error = self._is_proxy_selection_refresh_error(error_text)
                    is_retryable_error = (
                        is_speedtest_error
                        or self._is_retryable_proxy_assignment_error(error_text)
                        or is_selection_refresh_error
                    )
                    if is_speedtest_error and candidate_ips:
                        dynamic_exclude_ips.update(candidate_ips)
                        if (
                            provider == "benfuip"
                            and not bool(config.get("benfuip_live_exchange"))
                            and bool(config.get("proxy_auto_exchange_on_speedtest_failure", True))
                        ):
                            force_benfuip_live_exchange_next_attempt = True
                    await self._log(
                        f"代理第 {attempt}/{total_attempts} 次尝试失败: {error_text}",
                        level="warning",
                    )
                    if attempt >= total_attempts:
                        break
                    if is_speedtest_error and speedtest_retries_used < speedtest_retry_limit:
                        speedtest_retries_used += 1
                        relax_next_attempt = speedtest_retries_used >= relax_after_speedtest_failures
                        if not relax_next_attempt:
                            await self._log(
                                "代理测速未达标准阈值，继续按标准阈值重试寻找更快线路: "
                                f"{speedtest_retries_used}/{relax_after_speedtest_failures}",
                                level="warning",
                            )
                        await asyncio.sleep(retry_delay_seconds)
                        continue
                    if provider == "benfuip" and "20秒允许切换一次" in error_text:
                        await self._log(
                            "奔富提示换线过频，本次不计为有效筛选，按平台 20 秒限制补等后继续",
                            level="warning",
                        )
                        await asyncio.sleep(max(benfuip_exchange_min_interval_seconds, 20.0))
                        continue
                    if retry_only_on_speedtest and not is_retryable_error:
                        break
                    await asyncio.sleep(retry_delay_seconds)

            raise RuntimeError("代理连续尝试失败，已停止继续注册: " + " | ".join(recent_errors[-3:]))

    @staticmethod
    def _resolve_active_slot_benfu_order_id(slot_index: Any) -> Optional[int]:
        try:
            slot_value = int(slot_index)
        except Exception:
            return None
        if slot_value <= 0:
            return None
        try:
            from app.services.register_slot_binding_service import collect_register_slot_bindings

            for binding in collect_register_slot_bindings():
                try:
                    binding_slot = int(binding.get("slot") or 0)
                    order_id = int(binding.get("order_id") or 0)
                except Exception:
                    continue
                if binding_slot == slot_value and order_id > 0:
                    return order_id
        except Exception:
            return None
        return None

    async def _collect_benfuip_proxy_candidates(self, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        proxy_type = str(config.get("benfuip_proxy_type") or "socks5").strip().lower()
        ipids = self._normalize_text_list(config.get("benfuip_ipids"))
        target_regions = self._normalize_text_list(config.get("proxy_target_region") or config.get("proxy_region") or [])
        target_cities = self._normalize_text_list(config.get("proxy_target_city") or config.get("proxy_city") or [])
        exclude_proxy_ips = {
            str(item).strip()
            for item in self._normalize_text_list(config.get("exclude_proxy_ips"))
            if str(item).strip()
        }
        live_exchange = bool(config.get("benfuip_live_exchange"))
        require_new_proxy_ip = bool(config.get("require_new_proxy_ip", False))
        raw_verify_attempts = config.get("benfuip_exchange_verify_attempts")
        if raw_verify_attempts in {None, ""}:
            raw_verify_attempts = 3 if live_exchange else 1
        raw_verify_delay = config.get("benfuip_exchange_verify_delay_seconds")
        if raw_verify_delay in {None, ""}:
            raw_verify_delay = 2.0
        verify_attempts = max(1, int(raw_verify_attempts))
        verify_delay_seconds = max(0.0, float(raw_verify_delay))
        change_cityid = 0
        explicit_random_cityid = False
        if config.get("benfuip_change_cityid") not in {None, ""}:
            change_cityid = int(config.get("benfuip_change_cityid"))
            explicit_random_cityid = change_cityid == 0 and not (target_regions or target_cities)
        raw_selected_city_is_explicit = config.get("selected_proxy_city_is_explicit")
        if raw_selected_city_is_explicit is None:
            selected_city_is_explicit = bool(target_cities)
        elif isinstance(raw_selected_city_is_explicit, str):
            selected_city_is_explicit = raw_selected_city_is_explicit.strip().lower() in {"1", "true", "yes", "on"}
        else:
            selected_city_is_explicit = bool(raw_selected_city_is_explicit)
        auto_selected_city_target = bool(target_regions and target_cities and not selected_city_is_explicit)
        client = build_benfuip_client_from_settings(self.settings, config)
        try:
            lines: List[Dict[str, Any]] = []
            previous_proxy_ip_by_ipid: Dict[str, str] = {}
            initial_candidates: List[Dict[str, Any]] = []
            if ipids:
                for ipid in ipids:
                    current_line = await asyncio.to_thread(client.get_line, ipid, pt=proxy_type)
                    previous_proxy_ip_by_ipid[str(ipid)] = str(current_line.get("outip") or "").strip()
                    current_candidate = client.line_to_proxy_candidate(current_line, pt=proxy_type)
                    _index_benfu_cityids([current_candidate])
                    initial_candidates.append(current_candidate)
                    current_matches_region = True
                    if target_regions or target_cities:
                        current_matches_region = self._proxy_region_matches(
                            current_candidate,
                            ["中国"],
                            target_regions,
                            target_cities,
                            match_source="provider_preferred",
                        )
                    if (
                        require_new_proxy_ip
                        and previous_proxy_ip_by_ipid[str(ipid)]
                        and previous_proxy_ip_by_ipid[str(ipid)] in exclude_proxy_ips
                    ):
                        live_exchange = True
                    if not change_cityid and (target_regions or target_cities) and not current_matches_region:
                        live_exchange = True
                    if live_exchange and require_new_proxy_ip and previous_proxy_ip_by_ipid[str(ipid)]:
                        exclude_proxy_ips.add(previous_proxy_ip_by_ipid[str(ipid)])

                if live_exchange and not change_cityid and not explicit_random_cityid:
                    region_cityids = resolve_benfu_cityids_by_region(target_regions)
                    if region_cityids and target_regions and (not target_cities or auto_selected_city_target):
                        change_cityid = random.choice(region_cityids)
                        await self._log(
                            "奔富按省份匹配到多个 cityid，本轮随机命中省内城市: "
                            f"regions={target_regions} cityid={change_cityid}",
                            level="info",
                        )
                    else:
                        resolved_cityid = resolve_benfu_cityid(
                            target_cities=target_cities,
                            target_regions=target_regions,
                            candidates=initial_candidates,
                        )
                        if resolved_cityid:
                            change_cityid = int(resolved_cityid)
                        else:
                            change_cityid = 0
                            if target_cities or target_regions:
                                await self._log(
                                    "奔富未解析到可用 cityid，本轮先用随机换线获取可缓存城市信息",
                                    level="warning",
                                )

                for ipid in ipids:
                    current_line = await asyncio.to_thread(client.get_line, ipid, pt=proxy_type)
                    if live_exchange:
                        if not explicit_random_cityid and target_regions and (not target_cities or auto_selected_city_target):
                            region_cityids = resolve_benfu_cityids_by_region(target_regions)
                            if len(region_cityids) > 1:
                                try:
                                    current_cityid = int(current_line.get("cityid") or 0)
                                except Exception:
                                    current_cityid = 0
                                cityid_pool = [item for item in region_cityids if item != current_cityid] or region_cityids
                                change_cityid = random.choice(cityid_pool)
                                await self._log(
                                    "奔富按省份换线，本次随机切换省内城市: "
                                    f"regions={target_regions} cityid={change_cityid}",
                                    level="info",
                                )
                        await asyncio.to_thread(client.change_city, ipid, cityid=change_cityid)
                        previous_ip = previous_proxy_ip_by_ipid[str(ipid)]
                        for verify_index in range(1, verify_attempts + 1):
                            current_line = await asyncio.to_thread(client.get_line, ipid, pt=proxy_type)
                            current_ip = str(current_line.get("outip") or "").strip()
                            if not require_new_proxy_ip or not previous_ip or current_ip != previous_ip:
                                break
                            if verify_index < verify_attempts and verify_delay_seconds > 0:
                                await asyncio.sleep(verify_delay_seconds)
                        current_ip = str(current_line.get("outip") or "").strip()
                        if require_new_proxy_ip and previous_ip and current_ip == previous_ip:
                            raise RuntimeError(
                                f"奔富线路换线后仍是旧 IP: ipid={ipid} old_ip={previous_ip}"
                            )
                    lines.append(current_line)
            else:
                lines = await asyncio.to_thread(client.list_lines, pt=proxy_type)
                if live_exchange:
                    initial_candidates = [
                        client.line_to_proxy_candidate(item, pt=proxy_type)
                        for item in lines
                    ]
                    for candidate in initial_candidates:
                        _index_benfu_cityids([candidate])

                    if not change_cityid and not explicit_random_cityid:
                        region_cityids = resolve_benfu_cityids_by_region(target_regions)
                        if region_cityids and target_regions and (not target_cities or auto_selected_city_target):
                            change_cityid = random.choice(region_cityids)
                            await self._log(
                                "奔富默认随机换线命中省内随机 cityid: "
                                f"regions={target_regions} cityid={change_cityid}",
                                level="info",
                            )
                        else:
                            resolved_cityid = resolve_benfu_cityid(
                                target_cities=target_cities,
                                target_regions=target_regions,
                                candidates=initial_candidates,
                            )
                            if resolved_cityid:
                                change_cityid = int(resolved_cityid)

                    eligible_lines: List[Dict[str, Any]] = []
                    for item in lines:
                        ipid = str(item.get("ipid") or "").strip()
                        if not ipid:
                            continue
                        current_ip = str(item.get("outip") or "").strip()
                        if current_ip and current_ip in exclude_proxy_ips:
                            continue
                        eligible_lines.append(item)
                    if not eligible_lines:
                        eligible_lines = [item for item in lines if str(item.get("ipid") or "").strip()]

                    selected_line = random.choice(eligible_lines) if len(eligible_lines) > 1 else eligible_lines[0]
                    selected_ipid = str(selected_line.get("ipid") or "").strip()
                    previous_proxy_ip_by_ipid[selected_ipid] = str(selected_line.get("outip") or "").strip()
                    await self._log(
                        "奔富默认随机换线仅对单条线路执行，避免影响其他云机: "
                        f"ipid={selected_ipid} old_ip={previous_proxy_ip_by_ipid[selected_ipid] or '-'}",
                        level="info",
                    )

                    refreshed_lines: List[Dict[str, Any]] = []
                    await asyncio.to_thread(client.change_city, selected_ipid, cityid=change_cityid)
                    current_line = await asyncio.to_thread(client.get_line, selected_ipid, pt=proxy_type)
                    previous_ip = previous_proxy_ip_by_ipid.get(selected_ipid) or ""
                    for verify_index in range(1, verify_attempts + 1):
                        current_ip = str(current_line.get("outip") or "").strip()
                        if not require_new_proxy_ip or not previous_ip or current_ip != previous_ip:
                            break
                        if verify_index < verify_attempts and verify_delay_seconds > 0:
                            await asyncio.sleep(verify_delay_seconds)
                            current_line = await asyncio.to_thread(client.get_line, selected_ipid, pt=proxy_type)
                    current_ip = str(current_line.get("outip") or "").strip()
                    if require_new_proxy_ip and previous_ip and current_ip == previous_ip:
                        raise RuntimeError(
                            f"奔富随机换线后仍是旧 IP: ipid={selected_ipid} old_ip={previous_ip}"
                        )
                    refreshed_lines.append(current_line)
                    if refreshed_lines:
                        lines = refreshed_lines

            normalized: List[Dict[str, Any]] = []
            seen: set[tuple[str, int, str, str]] = set()
            for item in lines:
                candidate = client.line_to_proxy_candidate(item, pt=proxy_type)
                _index_benfu_cityids([candidate])
                ipid = str(candidate.get("ipid") or "").strip()
                previous_proxy_ip = previous_proxy_ip_by_ipid.get(ipid)
                if previous_proxy_ip:
                    candidate["previous_proxy_ip"] = previous_proxy_ip
                key = (
                    str(candidate.get("endpoint_host") or candidate.get("ip") or "").strip(),
                    int(candidate.get("port") or 0),
                    str(candidate.get("username") or "").strip(),
                    str(candidate.get("password") or "").strip(),
                )
                if key in seen:
                    continue
                seen.add(key)
                if live_exchange:
                    candidate["source"] = "live_exchange"
                    candidate["exchange_cityid"] = str(change_cityid or candidate.get("cityid") or "").strip()
                normalized.append(candidate)

            if exclude_proxy_ips:
                filtered = [
                    item for item in normalized
                    if str(item.get("ip") or "").strip() not in exclude_proxy_ips
                ]
                if filtered:
                    normalized = filtered
                elif bool(config.get("require_new_proxy_ip", False)):
                    raise RuntimeError(
                        "当前奔富线路候选都不是新 IP: "
                        f"ipids={ipids or ['*']} exclude={sorted(exclude_proxy_ips)}"
                    )

            if not normalized:
                raise RuntimeError("未找到可用的奔富代理线路")

            if live_exchange:
                await self._log(
                    "奔富实时换线成功: "
                    + ", ".join(
                        f"ipid={item.get('ipid')} old_ip={item.get('previous_proxy_ip') or '-'} new_ip={item.get('ip')}"
                        for item in normalized
                    )
                )
            return normalized
        except (BenFuIPConfigError, BenFuIPAPIError, RuntimeError) as exc:
            raise RuntimeError(f"奔富代理拉取失败: {exc}") from exc
        finally:
            client.close()

    async def _wait_for_proxy_api_ready(
        self,
        target: Dict[str, Any],
        config: Dict[str, Any],
    ) -> None:
        timeout_seconds = float(config.get("proxy_api_ready_timeout_seconds") or 35.0)
        interval_seconds = float(config.get("proxy_api_ready_check_interval_seconds") or 2.0)
        stable_checks = max(1, int(config.get("proxy_api_ready_stable_checks") or 2))
        deadline = time.time() + timeout_seconds
        consecutive_ready = 0
        while time.time() < deadline:
            if self._proxy_api_ready_sync(target):
                consecutive_ready += 1
                if consecutive_ready >= stable_checks:
                    settle_seconds = float(config.get("proxy_api_settle_seconds") or 1.5)
                    if settle_seconds > 0:
                        await asyncio.sleep(settle_seconds)
                    return
            else:
                consecutive_ready = 0
            await asyncio.sleep(interval_seconds)
        raise RuntimeError(
            "代理下发前 API 未稳定就绪: "
            f"api_port={target.get('api_port')} timeout={timeout_seconds}s"
        )

    def _parse_bandwidth_priority(self, value: Any) -> List[int]:
        if value is None:
            return [300, 200, 100]
        if isinstance(value, str):
            raw_items = [part.strip() for part in value.split(",") if part.strip()]
        else:
            raw_items = list(value)
        result: List[int] = []
        for item in raw_items:
            try:
                number = int(str(item).lower().replace("m", "").strip())
            except Exception:
                continue
            if number not in result:
                result.append(number)
        return result or [300, 200, 100]

    def _is_proxy_speedtest_error(self, error_text: str) -> bool:
        lowered = str(error_text or "").lower()
        return (
            "代理测速全部失败" in error_text
            or "测速失败" in error_text
            or "speedtest" in lowered
            or "首包" in error_text
        )

    def _is_retryable_proxy_assignment_error(self, error_text: str) -> bool:
        lowered = str(error_text or "").lower()
        non_retryable_markers = (
            "月卡调换额度已用完",
            "次月重置",
            "节点卡片均调换失败",
            "订单代理租约占用",
            "调换后仍返回旧 ip",
            "同地区调换后仍返回旧 ip",
            "都不是新 ip",
        )
        if any(marker in lowered for marker in non_retryable_markers):
            return False
        markers = (
            "代理下发前 api 未稳定就绪",
            "沧海实时换 ip 失败",
            "未返回可用代理",
            "未找到可用的沧海代理候选",
            "奔富代理拉取失败",
            "未找到可用的奔富代理线路",
            "未找到满足指定地区要求的代理候选",
            "当前候选代理全部命中阿里云特征",
            "api.benfuip.com",
            "nameresolutionerror",
            "failed to resolve",
            "temporary failure in name resolution",
            "max retries exceeded",
            "read timed out",
            "connecttimeout",
        )
        return any(marker in lowered for marker in markers)

    def _is_proxy_selection_refresh_error(self, error_text: str) -> bool:
        lowered = str(error_text or "").lower()
        return (
            "调换后仍返回旧 ip" in lowered
            or "同地区调换后仍返回旧 ip" in lowered
            or "都不是新 ip" in lowered
            or "当前候选代理全部命中阿里云特征" in lowered
        )

    def _detect_proxy_bandwidth_rank(self, item: Dict[str, Any], priority: Optional[List[int]] = None) -> int:
        texts = [
            str(item.get(field) or "").lower()
            for field in ("node_title", "project_title", "remark")
        ]
        ordered = priority or [300, 200, 100]
        best = 0
        for text in texts:
            for match in re.finditer(r"(\d{2,4})\s*m", text):
                try:
                    number = int(match.group(1))
                except Exception:
                    continue
                for index, tier in enumerate(ordered):
                    if number >= int(tier):
                        best = max(best, len(ordered) - index)
                        break
        return best

    async def _collect_live_canghai_proxy_candidates(self, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        bound_order_ids = self._normalize_int_list(config.get("canghaiip_order_ids"))
        if not bound_order_ids:
            raise RuntimeError("启用沧海实时换 IP 时，必须提供 canghaiip_order_ids")
        if len(bound_order_ids) != 1:
            raise RuntimeError("当前沧海实时换 IP 仅支持单个 order_id 调度")

        order_id = int(bound_order_ids[0])
        target_regions = self._normalize_text_list(config.get("proxy_target_region") or config.get("proxy_region") or [])
        target_cities = self._normalize_text_list(config.get("proxy_target_city") or config.get("proxy_city") or [])
        target_area_name = str(
            config.get("canghaiip_exchange_area_name")
            or (target_regions[0] if target_regions else "")
        ).strip()
        prefer_keyword = str(
            config.get("canghaiip_exchange_prefer_keyword")
            or (target_cities[0] if target_cities else "")
        ).strip()
        exclude_proxy_ips = sorted(
            {
                str(item).strip()
                for item in self._normalize_text_list(config.get("exclude_proxy_ips"))
                if str(item).strip()
            }
        )
        mode = str(config.get("canghaiip_exchange_mode") or ("by_area" if target_area_name else "same")).strip().lower()
        bandwidth_priority = self._parse_bandwidth_priority(
            config.get("canghaiip_bandwidth_priority") or [300, 200, 100]
        )
        proxy_username = str(config.get("canghaiip_exchange_proxy_username") or config.get("proxy_username") or "").strip()
        proxy_password = str(config.get("canghaiip_exchange_proxy_password") or config.get("proxy_password") or "").strip()
        exchange_port = config.get("canghaiip_exchange_port")
        if exchange_port in {None, ""}:
            exchange_port = config.get("proxy_port")
        exchange_attempts = max(1, int(config.get("canghaiip_exchange_attempts") or 5))
        client = build_canghaiip_client_from_settings(self.settings, config)
        try:
            exchange_cid = int(config.get("canghaiip_exchange_cid") or self.settings.CANGHAIIP_DEFAULT_CID or 30)
            current_proxy = await asyncio.to_thread(
                client.get_current_child_proxy,
                order_id,
                cid=exchange_cid,
            )
            await self._assert_current_canghai_proxy_not_foreign_running(current_proxy, config)
            result = await asyncio.to_thread(
                client.exchange_for_registration,
                order_id=order_id,
                mode=mode,
                target_area_name=target_area_name,
                prefer_keyword=prefer_keyword,
                exclude_proxy_ips=exclude_proxy_ips,
                bandwidth_priority=bandwidth_priority,
                max_attempts=exchange_attempts,
                cid=exchange_cid,
                pid=config.get("canghaiip_exchange_pid") or "",
                proxy_username=proxy_username,
                proxy_password=proxy_password,
                port=int(exchange_port) if exchange_port not in {None, ""} else int(self.settings.CANGHAIIP_DEFAULT_PORT or 0),
                isrand=config.get("canghaiip_exchange_isrand") or self.settings.CANGHAIIP_DEFAULT_ISRAND,
                isp_id=config.get("canghaiip_exchange_isp_id") or "",
                random_isp=config.get("canghaiip_exchange_random_isp"),
                dry_run=bool(config.get("canghaiip_exchange_dry_run", False)),
                force_fresh_ip=bool(config.get("require_new_proxy_ip", False)),
                reuse_current_proxy_ignore_bandwidth=bool(
                    config.get("reuse_current_proxy_ignore_bandwidth", False)
                ),
                city_fallback_to_region=bool(config.get("proxy_city_fallback_to_region", True)),
            )
            previous_proxy_ip = str(result.get("previous_proxy_ip") or "").strip()
            proxies = list(result.get("proxies") or [])
            if not proxies and bool(config.get("canghaiip_exchange_dry_run", False)):
                payload = (result.get("response") or {}).get("data") or {}
                raise RuntimeError(f"沧海换 IP dry_run 已生成 payload，但未执行真实调换: {payload}")
            if not proxies:
                raise RuntimeError("沧海实时换 IP 未返回可用代理")
            required_match_source = "geo_preferred" if bool(config.get("canghaiip_require_current_region_match", True)) else str(
                config.get("proxy_region_match_source") or "provider_preferred"
            ).strip().lower()
            strict_regions = self._normalize_text_list(config.get("proxy_target_region") or config.get("proxy_region") or [])
            strict_cities = self._normalize_text_list(config.get("proxy_target_city") or config.get("proxy_city") or [])
            strict_countries = self._normalize_text_list(config.get("proxy_target_country") or config.get("proxy_country") or [])
            normalized: List[Dict[str, Any]] = []
            for item in proxies:
                candidate = dict(item)
                strategy = str(result.get("strategy") or "").strip()
                if strategy:
                    candidate.setdefault("strategy", strategy)
                if result.get("match_scope"):
                    candidate.setdefault("match_scope", result.get("match_scope"))
                if strategy.startswith("current_proxy_fast_path"):
                    candidate.setdefault("source", "current_proxy_reuse")
                else:
                    candidate.setdefault("source", "live_exchange")
                candidate.setdefault("order_id", order_id)
                if previous_proxy_ip:
                    candidate.setdefault("previous_proxy_ip", previous_proxy_ip)
                normalized.append(candidate)
            if strict_regions or strict_cities or strict_countries:
                verified_candidates: List[Dict[str, Any]] = []
                for candidate in normalized:
                    geo = await asyncio.to_thread(
                        self._lookup_ip_location_sync,
                        str(candidate.get("ip") or "").strip(),
                    )
                    enriched = dict(candidate)
                    if isinstance(geo, dict):
                        enriched.update(geo)
                    if self._proxy_region_matches(
                        enriched,
                        strict_countries,
                        strict_regions,
                        strict_cities,
                        match_source=required_match_source,
                    ):
                        verified_candidates.append(enriched)
                if not verified_candidates:
                    raise RuntimeError(
                        "沧海实时换 IP 成功但未命中指定地区: "
                        f"area={target_area_name or '-'} city={prefer_keyword or '-'} "
                        f"regions={strict_regions or ['*']} cities={strict_cities or ['*']} "
                        f"match_source={required_match_source} "
                        f"ips={[str(item.get('ip') or '-') for item in normalized]}"
                    )
                normalized = verified_candidates
            await self._log(
                "沧海实时换 IP 成功: "
                f"order_id={order_id} mode={mode} area={target_area_name or '-'} "
                f"attempt={result.get('attempt')} "
                f"old_ip={previous_proxy_ip or '-'} "
                f"new_ip={','.join(str(item.get('ip')) for item in normalized)}"
            )
            return normalized
        except (CanghaiIPConfigError, CanghaiIPAPIError, RuntimeError) as exc:
            if not bool(config.get("canghaiip_live_exchange_fallback_to_cache", False)):
                raise RuntimeError(f"沧海实时换 IP 失败: {exc}") from exc
            await self._log(f"沧海实时换 IP 失败，回退本地 cache/inventory: {exc}", level="warning")
            return []
        finally:
            client.close()

    async def _collect_canghai_proxy_candidates(self, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        candidates: List[Dict[str, Any]] = []
        seen: set[tuple[str, int, str, str]] = set()
        bound_order_ids = self._normalize_int_list(config.get("canghaiip_order_ids"))
        bound_order_id_set = set(bound_order_ids)
        exclude_proxy_ips = {
            str(item).strip()
            for item in self._normalize_text_list(config.get("exclude_proxy_ips"))
            if str(item).strip()
        }
        foreign_running_proxy_ips = await self._load_foreign_running_proxy_ips(config)
        for ip_value in foreign_running_proxy_ips:
            exclude_proxy_ips.add(ip_value)
        if foreign_running_proxy_ips:
            config = dict(config)
            config["exclude_proxy_ips"] = sorted(exclude_proxy_ips)
            await self._log(
                "已加入运行中云机 IP 保护，避免换到仍在使用的代理: "
                f"{', '.join(foreign_running_proxy_ips)}"
            )
        prefer_bound_orders = bool(bound_order_id_set)
        include_inventory_for_bound_orders = bool(config.get("include_host_inventory_for_bound_orders"))
        inventory_slot = config.get("canghaiip_inventory_slot")
        cached_items: List[Dict[str, Any]] = []
        cache_meta_by_key: Dict[tuple[str, int, str, str], Dict[str, Any]] = {}
        cache_meta_by_order: Dict[int, Dict[str, Any]] = {}
        try:
            inventory_slot_int = int(inventory_slot) if inventory_slot not in {None, ""} else None
        except Exception:
            inventory_slot_int = None

        if bool(config.get("canghaiip_live_exchange")):
            live_candidates = await self._collect_live_canghai_proxy_candidates(config)
            if live_candidates:
                candidates = live_candidates
                if exclude_proxy_ips:
                    filtered_candidates = [
                        item for item in candidates
                        if str(item.get("ip") or "").strip() not in exclude_proxy_ips
                    ]
                    if not filtered_candidates and bool(config.get("require_new_proxy_ip", False)):
                        raise RuntimeError(
                            "当前 order 的候选代理都不是新 IP: "
                            f"order_ids={bound_order_ids or ['*']} exclude={sorted(exclude_proxy_ips)}"
                        )
                    candidates = filtered_candidates or candidates
                return candidates

        if CANGHAI_PROXY_CACHE_FILE.exists():
            try:
                cached = json.loads(CANGHAI_PROXY_CACHE_FILE.read_text(encoding="utf-8"))
            except Exception:
                cached = []
            cached_items = cached if isinstance(cached, list) else []
            for item in cached_items:
                ip = str(item.get("ip") or "").strip()
                port = item.get("port")
                raw = str(item.get("raw") or "").strip()
                username = ""
                password = ""
                cache_order_id = item.get("order_id")
                if cache_order_id in {None, ""}:
                    cache_order_id = item.get("id")
                try:
                    cache_order_id_int = int(cache_order_id) if cache_order_id not in {None, ""} else None
                except Exception:
                    cache_order_id_int = None
                if raw:
                    parts = raw.split(":")
                    if len(parts) >= 4:
                        username = parts[2]
                        password = parts[3]
                try:
                    port_int = int(port)
                except Exception:
                    port_int = None
                metadata = {
                    "order_id": cache_order_id_int,
                    "node_title": item.get("node_title"),
                    "project_title": item.get("project_title"),
                    "remark": item.get("remark"),
                    "status": item.get("status"),
                }
                if ip and port_int and username and password:
                    cache_meta_by_key[(ip, port_int, username, password)] = metadata
                if cache_order_id_int is not None:
                    cache_meta_by_order[cache_order_id_int] = metadata

        if not prefer_bound_orders or include_inventory_for_bound_orders or inventory_slot_int is not None:
            payload = await self.host_api.list_android_clouds(index_num=inventory_slot_int) if inventory_slot_int is not None else await self.host_api.list_android_clouds()
            inventory_items = list(self.host_api.extract_items(payload))
            if (
                bool(config.get("use_fresh_cloud"))
                and bool(config.get("require_new_proxy_ip", False))
                and not bound_order_id_set
                and inventory_slot_int is not None
            ):
                slot_items = [
                    item for item in inventory_items
                    if int(item.get("indexNum") or item.get("index_num") or 0) == inventory_slot_int
                ]
                running_items = [
                    item for item in slot_items
                    if str(item.get("status") or "").strip().lower() == "running"
                ]
                running_with_proxy = [
                    item for item in running_items
                    if str(item.get("s5IP") or "").strip()
                ]
                historical_with_proxy = [
                    item for item in slot_items
                    if str(item.get("status") or "").strip().lower() != "running"
                    and str(item.get("s5IP") or "").strip()
                ]
                if not running_with_proxy and historical_with_proxy:
                    stale_example = historical_with_proxy[0]
                    raise RuntimeError(
                        "fresh cloud 注册缺少实时换 IP 所需的 order_id，已阻止回退复用历史 inventory 旧代理："
                        f"slot={inventory_slot_int} "
                        f"running_cloud={','.join(str(item.get('name') or '') for item in running_items) or '-'} "
                        f"stale_proxy_example={str(stale_example.get('name') or '').strip() or '-'}@"
                        f"{str(stale_example.get('s5IP') or '').strip() or '-'} "
                        "请补充 slot_order_bindings / canghaiip_order_ids 后再重试"
                    )
            for item in inventory_items:
                ip = str(item.get("s5IP") or "").strip()
                port = item.get("s5Port")
                user = str(item.get("s5User") or "").strip()
                password = str(item.get("s5Password") or "").strip()
                if not ip or not port or not user or not password:
                    continue
                try:
                    port_int = int(port)
                except Exception:
                    continue
                key = (ip, port_int, user, password)
                if key in seen:
                    continue
                seen.add(key)
                inferred_order_id = None
                if prefer_bound_orders and len(bound_order_ids) == 1:
                    inferred_order_id = bound_order_ids[0]
                cache_metadata = cache_meta_by_key.get(key) or (
                    cache_meta_by_order.get(inferred_order_id) if inferred_order_id is not None else None
                ) or {}
                candidates.append(
                    {
                        "ip": ip,
                        "port": port_int,
                        "username": user,
                        "password": password,
                        "protocol": str(config.get("proxy_protocol") or "socks5"),
                        "source": "host_inventory",
                        "cloud_name": item.get("name"),
                        "status": item.get("status"),
                        "slot": item.get("indexNum") or item.get("index_num"),
                        "order_id": inferred_order_id,
                        "node_title": cache_metadata.get("node_title") or item.get("node_title"),
                        "project_title": cache_metadata.get("project_title") or item.get("project_title"),
                        "remark": cache_metadata.get("remark") or item.get("remark"),
                    }
                )

        if cached_items:
            for item in cached_items:
                ip = str(item.get("ip") or "").strip()
                port = item.get("port")
                raw = str(item.get("raw") or "").strip()
                username = ""
                password = ""
                cache_order_id = item.get("order_id")
                if cache_order_id in {None, ""}:
                    cache_order_id = item.get("id")
                try:
                    cache_order_id_int = int(cache_order_id) if cache_order_id not in {None, ""} else None
                except Exception:
                    cache_order_id_int = None
                if prefer_bound_orders and cache_order_id_int not in bound_order_id_set:
                    continue
                if raw:
                    parts = raw.split(":")
                    if len(parts) >= 4:
                        username = parts[2]
                        password = parts[3]
                if not ip or not port or not username or not password:
                    continue
                try:
                    port_int = int(port)
                except Exception:
                    continue
                key = (ip, port_int, username, password)
                if key in seen:
                    continue
                seen.add(key)
                candidates.append(
                    {
                        "ip": ip,
                        "port": port_int,
                        "username": username,
                        "password": password,
                        "protocol": "socks5",
                        "source": "cache_file",
                        "order_id": cache_order_id_int,
                        "node_title": item.get("node_title"),
                        "status": item.get("status"),
                    }
                )
        if prefer_bound_orders:
            candidates = [item for item in candidates if item.get("order_id") in bound_order_id_set]
            if not candidates:
                raise RuntimeError(f"未找到指定 order_ids={bound_order_ids} 对应的沧海代理候选")
        if exclude_proxy_ips:
            filtered_candidates = [item for item in candidates if str(item.get("ip") or "").strip() not in exclude_proxy_ips]
            if not filtered_candidates and bool(config.get("require_new_proxy_ip", False)):
                raise RuntimeError(
                    "当前 order 的候选代理都不是新 IP: "
                    f"order_ids={bound_order_ids or ['*']} exclude={sorted(exclude_proxy_ips)}"
                )
            candidates = filtered_candidates or candidates
        return candidates

    async def _select_best_proxy_candidate(self, candidates: List[Dict[str, Any]], config: Dict[str, Any]) -> Dict[str, Any]:
        provider = str(config.get("proxy_provider") or "benfuip").strip().lower()
        target_countries = self._normalize_text_list(config.get("proxy_target_country") or config.get("proxy_country") or [])
        target_regions = self._normalize_text_list(config.get("proxy_target_region") or config.get("proxy_region") or [])
        target_cities = self._normalize_text_list(config.get("proxy_target_city") or config.get("proxy_city") or [])
        if provider == "canghaiip" and target_regions and not target_cities:
            config = dict(config)
            config.setdefault("proxy_prefer_city_match", False)
            config.setdefault("proxy_city_fallback_to_region", True)
        bandwidth_priority = self._parse_bandwidth_priority(config.get("canghaiip_bandwidth_priority") or [300, 200, 100])
        strict_match = bool(config.get("require_proxy_region_match"))
        prefer_city_match = bool(config.get("proxy_prefer_city_match"))
        allow_city_fallback = bool(config.get("proxy_city_fallback_to_region", False))
        raw_selected_city_is_explicit = config.get("selected_proxy_city_is_explicit")
        if raw_selected_city_is_explicit is None:
            selected_city_is_explicit = bool(target_cities)
        elif isinstance(raw_selected_city_is_explicit, str):
            selected_city_is_explicit = raw_selected_city_is_explicit.strip().lower() in {"1", "true", "yes", "on"}
        else:
            selected_city_is_explicit = bool(raw_selected_city_is_explicit)
        match_source = str(config.get("proxy_region_match_source") or "provider_preferred").strip().lower()
        if provider == "benfuip" and (strict_match or target_regions or target_cities):
            if not bool(config.get("allow_benfuip_geo_region_match")):
                match_source = "provider_preferred"
        # 沧海这条链路的“平台标签”经常和真实出口地不一致；只要用户要求地区严格匹配，
        # 就优先按真实 geo 过滤。若 geo 服务临时无返回，再回退平台标签，避免纯网络波动导致全量失败。
        if provider == "canghaiip" and (strict_match or bool(config.get("canghaiip_require_current_region_match", True))):
            match_source = "geo_preferred"
        max_latency_seconds = float(config.get("proxy_max_latency_seconds") or 3.5)
        min_download_kbps = float(config.get("proxy_min_download_kbps") or 12.0)
        default_preferred_latency = min(max_latency_seconds, 1.2 if provider == "benfuip" else max_latency_seconds)
        default_preferred_download = max(min_download_kbps, 150.0 if provider == "benfuip" else min_download_kbps)
        preferred_latency_seconds = float(
            config.get("proxy_preferred_max_latency_seconds") or default_preferred_latency
        )
        preferred_download_kbps = float(
            config.get("proxy_preferred_min_download_kbps") or default_preferred_download
        )
        provider_geo_conflict_penalty = bool(
            config.get("proxy_provider_geo_conflict_penalty", provider != "benfuip")
        )
        if provider == "benfuip" and (strict_match or target_regions or target_cities):
            provider_geo_conflict_penalty = match_source in {"geo_only", "geo_preferred"}
        speedtest_timeout_seconds = float(config.get("proxy_test_timeout_seconds") or 12.0)
        speedtest_settle_seconds = float(config.get("proxy_speedtest_settle_seconds") or 2.5)
        raw_same_ip_retest_attempts = config.get("proxy_same_ip_retest_attempts")
        if raw_same_ip_retest_attempts in {None, ""}:
            raw_same_ip_retest_attempts = 1
        raw_same_ip_retest_delay = config.get("proxy_same_ip_retest_delay_seconds")
        if raw_same_ip_retest_delay in {None, ""}:
            raw_same_ip_retest_delay = 3.0
        raw_slow_ip_cooldown_seconds = config.get("proxy_slow_ip_cooldown_seconds")
        if raw_slow_ip_cooldown_seconds in {None, ""}:
            raw_slow_ip_cooldown_seconds = 7200 if provider == "benfuip" else 1800
        same_ip_retest_attempts = max(0, int(raw_same_ip_retest_attempts))
        same_ip_retest_delay_seconds = max(0.0, float(raw_same_ip_retest_delay))
        slow_ip_cooldown_seconds = max(0, int(raw_slow_ip_cooldown_seconds))
        provider_candidate_limit = 0
        if provider == "canghaiip":
            raw_provider_limit = config.get("canghaiip_max_speedtest_candidates")
            if raw_provider_limit in {None, ""}:
                raw_provider_limit = config.get("proxy_max_speedtest_candidates")
            if raw_provider_limit in {None, ""}:
                raw_provider_limit = 3 if target_cities else 4
            provider_candidate_limit = max(0, int(raw_provider_limit))

        cooled_candidates: List[Dict[str, Any]] = []
        active_candidates: List[Dict[str, Any]] = []
        for candidate in candidates:
            ip_value = str(candidate.get("ip") or "").strip()
            cooldown = await self._get_proxy_quality_cooldown(provider, ip_value)
            if cooldown:
                cooled = dict(candidate)
                cooled["_quality_cooldown"] = cooldown
                cooled_candidates.append(cooled)
            else:
                active_candidates.append(candidate)
        if active_candidates:
            if cooled_candidates:
                await self._log(
                    "已跳过慢线冷却中的代理: "
                    + ", ".join(
                        f"{item.get('ip')}({((item.get('_quality_cooldown') or {}).get('reason') or '慢线冷却')})"
                        for item in cooled_candidates[:5]
                    ),
                    level="warning",
                )
            candidates = active_candidates
        elif cooled_candidates:
            await self._log(
                "候选代理全部处于慢线冷却中，本轮忽略冷却做一次兜底挑选",
                level="warning",
            )
            candidates = [dict(item) for item in cooled_candidates]

        enriched: List[Dict[str, Any]] = []
        for candidate in candidates:
            geo = await asyncio.to_thread(self._lookup_ip_location_sync, candidate["ip"])
            candidate = dict(candidate)
            candidate.update(geo)
            candidate["provider_geo_conflict"] = self._provider_geo_conflicts(candidate)
            enriched.append(candidate)

        if bool(config.get("exclude_aliyun_proxy_candidates", True)):
            non_aliyun = [item for item in enriched if not self._is_aliyun_proxy_candidate(item)]
            aliyun_candidates = [item for item in enriched if self._is_aliyun_proxy_candidate(item)]
            if non_aliyun:
                if aliyun_candidates:
                    await self._log(
                        "已过滤阿里云代理候选: "
                        + ", ".join(
                            f"{item.get('ip')}({self._resolve_proxy_display_city(item) or self._resolve_proxy_display_region(item) or '阿里云'})"
                            for item in aliyun_candidates[:8]
                        ),
                        level="warning",
                    )
                enriched = non_aliyun
            elif aliyun_candidates:
                raise RuntimeError("当前候选代理全部命中阿里云特征，已全部过滤，请重新换线")

        region_filtered = [
            item for item in enriched
            if self._proxy_region_matches(
                item,
                target_countries,
                target_regions,
                [],
                match_source=match_source,
            )
        ]
        city_filtered = [
            item for item in enriched
            if self._proxy_region_matches(
                item,
                target_countries,
                target_regions,
                target_cities,
                match_source=match_source,
            )
        ]
        if strict_match and (target_countries or target_regions or target_cities):
            if target_cities:
                if city_filtered:
                    filtered = city_filtered
                elif allow_city_fallback and not (selected_city_is_explicit or prefer_city_match) and region_filtered:
                    filtered = region_filtered
                else:
                    filtered = []
            else:
                filtered = region_filtered
            if not filtered:
                raise RuntimeError(
                    "未找到满足指定地区要求的代理候选: "
                    f"countries={target_countries or ['*']} regions={target_regions or ['*']} cities={target_cities or ['*']} "
                    f"match_source={match_source}"
                )
        else:
            if target_cities and (prefer_city_match or selected_city_is_explicit):
                if city_filtered:
                    filtered = city_filtered
                elif allow_city_fallback:
                    filtered = region_filtered or enriched
                else:
                    filtered = city_filtered
            elif target_cities:
                filtered = city_filtered or region_filtered or enriched
            else:
                filtered = region_filtered
                filtered = filtered or enriched

        if provider == "benfuip":
            filtered = await self._prioritize_benfuip_candidates_for_speedtest(filtered, config)
        elif provider == "canghaiip" and provider_candidate_limit and len(filtered) > provider_candidate_limit:
            filtered = filtered[:provider_candidate_limit]

        usable: List[Dict[str, Any]] = []
        speedtested: List[Dict[str, Any]] = []
        speedtest_batches = [filtered]
        if provider == "benfuip":
            limit = self._benfuip_speedtest_candidate_limit(config)
            if limit and len(filtered) > limit:
                speedtest_batches = [filtered[:limit], filtered[limit:]]
                await self._log(
                    "奔富候选较多，先按线路健康分测速前 "
                    f"{limit}/{len(filtered)} 条；其余作为失败兜底",
                    level="info",
                )

        for batch_index, batch in enumerate(speedtest_batches):
            if batch_index > 0:
                await self._log(
                    "奔富优先线路测速未通过，继续测速剩余候选作为兜底",
                    level="warning",
                )
            for candidate in batch:
                candidate = dict(candidate)
                if str(candidate.get("source") or "").strip().lower() == "live_exchange" and speedtest_settle_seconds > 0:
                    await self._log(
                        f"实时换 IP 后等待 {speedtest_settle_seconds:.1f}s 再测速: {candidate.get('ip')}:{candidate.get('port')}"
                    )
                    await asyncio.sleep(speedtest_settle_seconds)
                metrics = await asyncio.to_thread(
                    self._speedtest_proxy_sync,
                    candidate,
                    speedtest_timeout_seconds,
                )
                if not metrics.get("speedtest_ok") and same_ip_retest_attempts > 0:
                    for retry_index in range(1, same_ip_retest_attempts + 1):
                        if same_ip_retest_delay_seconds > 0:
                            await self._log(
                                f"代理首轮测速失败，等待 {same_ip_retest_delay_seconds:.1f}s 后对同一 IP 复测 "
                                f"{retry_index}/{same_ip_retest_attempts}: {candidate.get('ip')}:{candidate.get('port')}",
                                level="warning",
                            )
                            await asyncio.sleep(same_ip_retest_delay_seconds)
                        retry_metrics = await asyncio.to_thread(
                            self._speedtest_proxy_sync,
                            candidate,
                            speedtest_timeout_seconds,
                        )
                        metrics = retry_metrics
                        if metrics.get("speedtest_ok"):
                            await self._log(
                                f"代理同 IP 复测成功: {candidate.get('ip')}:{candidate.get('port')}"
                            )
                            break
                endpoint_host = str(candidate.get("endpoint_host") or "").strip()
                public_ip = str(candidate.get("ip") or "").strip()
                latency = float(metrics.get("best_latency_seconds") or 999.0)
                download = float(metrics.get("best_download_kbps") or 0.0)
                should_probe_public_ip = bool(
                    provider == "benfuip"
                    and endpoint_host
                    and public_ip
                    and endpoint_host != public_ip
                    and (
                        not metrics.get("speedtest_ok")
                        or latency > max_latency_seconds
                        or download < min_download_kbps
                    )
                )
                if should_probe_public_ip:
                    direct_candidate = dict(candidate)
                    direct_candidate["endpoint_host"] = public_ip
                    direct_metrics = await asyncio.to_thread(
                        self._speedtest_proxy_sync,
                        direct_candidate,
                        speedtest_timeout_seconds,
                    )
                    direct_latency = float(direct_metrics.get("best_latency_seconds") or 999.0)
                    direct_download = float(direct_metrics.get("best_download_kbps") or 0.0)
                    if (
                        direct_metrics.get("speedtest_ok")
                        and direct_latency <= max_latency_seconds
                        and direct_download >= min_download_kbps
                    ):
                        candidate["provider_endpoint_host"] = endpoint_host
                        candidate["endpoint_host"] = public_ip
                        metrics = direct_metrics
                        await self._log(
                            "代理域名节点测速未达硬门槛，真实出口 IP 复测通过，"
                            f"本轮固定使用 {public_ip}:{candidate.get('port')}"
                        )
                candidate = dict(candidate)
                candidate.update(metrics)
                if candidate.get("speedtest_ok"):
                    latency = float(candidate.get("best_latency_seconds") or 999.0)
                    download = float(candidate.get("best_download_kbps") or 0.0)
                    candidate["preferred_speed_ok"] = (
                        latency <= preferred_latency_seconds and download >= preferred_download_kbps
                    )
                    if not candidate.get("preferred_speed_ok"):
                        candidate["slow_speed_reason"] = (
                            f"首包 {latency:.3f}s / 下载 {download:.3f} KB/s 低于优选阈值 "
                            f"(<= {preferred_latency_seconds:.3f}s, >= {preferred_download_kbps:.3f} KB/s)"
                        )
                    if latency > max_latency_seconds or download < min_download_kbps:
                        candidate["speedtest_ok"] = False
                        candidate["speedtest_error"] = (
                            f"首包 {latency:.3f}s / 下载 {download:.3f} KB/s 未达阈值 "
                            f"(<= {max_latency_seconds:.3f}s, >= {min_download_kbps:.3f} KB/s)"
                        )
                else:
                    candidate["preferred_speed_ok"] = False
                if provider == "benfuip":
                    line_health = await self._record_benfuip_line_quality(candidate)
                    if line_health:
                        candidate["line_health"] = line_health
                        candidate["line_health_score"] = line_health.get("score", 0)
                speedtested.append(candidate)
                if candidate.get("speedtest_ok"):
                    usable.append(candidate)
            if usable:
                break

        if not usable:
            errors = [
                f"{item.get('ip')}:{item.get('port')} {item.get('speedtest_error') or '测速失败'}"
                for item in speedtested
            ]
            if slow_ip_cooldown_seconds > 0:
                for item in speedtested:
                    await self._set_proxy_quality_cooldown(
                        provider,
                        str(item.get("ip") or "").strip(),
                        reason=str(item.get("speedtest_error") or "测速失败").strip(),
                        ttl_seconds=slow_ip_cooldown_seconds,
                        candidate=item,
                    )
            live_exchange_only = bool(filtered) and all(
                str(item.get("source") or "").strip().lower() == "live_exchange"
                for item in filtered
            )
            allow_fallback_without_speedtest = bool(
                config.get('allow_proxy_fallback_without_speedtest', False)
            )
            reuse_live_exchange_on_speedtest_failure = bool(
                config.get("proxy_reuse_live_exchange_on_speedtest_failure", False)
            )
            if filtered and (
                allow_fallback_without_speedtest
                or (live_exchange_only and reuse_live_exchange_on_speedtest_failure)
            ):
                fallback = dict(filtered[0])
                fallback.setdefault('best_latency_seconds', None)
                fallback.setdefault('best_download_kbps', None)
                if live_exchange_only and not allow_fallback_without_speedtest:
                    await self._log(
                        "刚换出的实时代理测速未通过，但为避免频繁换 IP，继续沿用当前新 IP: "
                        f"{fallback.get('ip')}:{fallback.get('port')} "
                        f"{self._resolve_proxy_display_region(fallback) or ''} {self._resolve_proxy_display_city(fallback) or ''}; "
                        f"失败详情: {'; '.join(errors[:2])}",
                        level='warning',
                    )
                else:
                    await self._log(
                        "代理测速全部失败，回退使用地域匹配代理: "
                        f"{fallback.get('ip')}:{fallback.get('port')} "
                        f"{self._resolve_proxy_display_region(fallback) or ''} {self._resolve_proxy_display_city(fallback) or ''}; "
                        f"失败详情: {'; '.join(errors[:2])}",
                        level='warning',
                    )
                return fallback
            raise RuntimeError("代理测速全部失败: " + "; ".join(errors[:5]))

        usable.sort(
            key=lambda item: (
                1 if (
                    target_cities
                    and self._proxy_region_matches(
                        item,
                        target_countries,
                        target_regions,
                        target_cities,
                        match_source=match_source,
                    )
                ) else 0,
                1 if self._proxy_region_matches(
                    item,
                    target_countries,
                    target_regions,
                    target_cities,
                    match_source=match_source,
                ) else 0,
                1 if item.get("preferred_speed_ok") else 0,
                0 if (provider_geo_conflict_penalty and item.get("provider_geo_conflict")) else 1,
                self._detect_proxy_bandwidth_rank(item, bandwidth_priority),
                float(item.get("line_health_score") or 0.0) if provider == "benfuip" else 0.0,
                float(item.get("best_download_kbps") or 0.0),
                -float(item.get("best_latency_seconds") or 999.0),
            ),
            reverse=True,
        )
        selected = usable[0]
        if slow_ip_cooldown_seconds > 0:
            for item in usable:
                ip_value = str(item.get("ip") or "").strip()
                if not ip_value:
                    continue
                if item.get("preferred_speed_ok"):
                    await self._clear_proxy_quality_cooldown(provider, ip_value)
                    continue
                if ip_value == str(selected.get("ip") or "").strip() and not selected.get("preferred_speed_ok"):
                    continue
                await self._set_proxy_quality_cooldown(
                    provider,
                    ip_value,
                    reason=str(item.get("slow_speed_reason") or "慢线降权").strip(),
                    ttl_seconds=slow_ip_cooldown_seconds,
                    candidate=item,
                )
        if not selected.get("preferred_speed_ok"):
            await self._log(
                "当前仅选到慢线兜底代理，后续会自动进入慢线冷却观测: "
                f"{selected.get('ip')}:{selected.get('port')} "
                f"{selected.get('slow_speed_reason') or ''}",
                level='warning',
            )
        if selected.get("provider_geo_conflict"):
            await self._log(
                (
                    "已选代理存在平台标注与实际地理识别冲突，已按平台标注优先: "
                    if not provider_geo_conflict_penalty
                    else "已选代理存在平台标注与实际地理识别冲突: "
                )
                +
                f"{selected.get('ip')}:{selected.get('port')} "
                f"provider={self._resolve_proxy_display_region(selected) or '-'} {self._resolve_proxy_display_city(selected) or '-'} "
                f"geo={selected.get('regionName') or '-'} {selected.get('city') or '-'}",
                level='info' if not provider_geo_conflict_penalty else 'warning',
            )
        await self._log(
            "已选代理: "
            f"{selected.get('ip')}:{selected.get('port')} "
            f"{self._resolve_proxy_display_region(selected) or ''} {self._resolve_proxy_display_city(selected) or ''} "
            f"首包 {selected.get('best_latency_seconds')}s 下载 {selected.get('best_download_kbps')} KB/s"
        )
        return selected

    @staticmethod
    def _normalize_text_list(value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            return [part.strip() for part in value.split(",") if part.strip()]
        items: List[str] = []
        for item in value:
            text = str(item).strip()
            if text:
                items.append(text)
        return items

    @staticmethod
    def _normalize_int_list(value: Any) -> List[int]:
        if value is None:
            return []
        if isinstance(value, str):
            raw_items = [part.strip() for part in value.split(",") if part.strip()]
        else:
            raw_items = list(value)
        result: List[int] = []
        for item in raw_items:
            try:
                number = int(item)
            except Exception:
                continue
            if number not in result:
                result.append(number)
        return result

    def _resolve_canghai_order_ids_for_lease(
        self,
        config: Dict[str, Any],
        *,
        selected_proxy: Optional[Dict[str, Any]] = None,
    ) -> List[int]:
        provider = str(config.get("proxy_provider") or "").strip().lower()
        if provider and provider != "canghaiip":
            return []

        result = self._normalize_int_list(config.get("canghaiip_order_ids"))
        for value in (config.get("proxy_order_id"), config.get("order_id")):
            try:
                order_id = int(value)
            except Exception:
                continue
            if order_id > 0 and order_id not in result:
                result.append(order_id)

        candidates: List[Any] = [selected_proxy]
        proxy_stage = self._checkpoint_get_success("proxy_assignment")
        if proxy_stage:
            candidates.append(proxy_stage.get("data"))
        registration_stage = self._checkpoint_get_success("registration")
        if registration_stage and isinstance(registration_stage.get("data"), dict):
            candidates.append((registration_stage.get("data") or {}).get("selected_proxy"))

        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            try:
                order_id = int(candidate.get("order_id") or candidate.get("id") or 0)
            except Exception:
                order_id = 0
            if order_id > 0 and order_id not in result:
                result.append(order_id)
        return result

    async def _ensure_order_leases(
        self,
        *,
        target: Optional[Dict[str, Any]],
        config: Dict[str, Any],
        exit_stack: AsyncExitStack,
        label: str,
        leased_order_ids: set[int],
        order_ids: List[int],
        owner_key: Optional[str],
        resume_registration_stage: bool,
    ) -> Optional[str]:
        normalized_order_ids = [
            int(item)
            for item in self._normalize_int_list(order_ids)
            if int(item) not in leased_order_ids
        ]
        if not normalized_order_ids or target is None:
            return owner_key

        lease_cloud_name = self._resolve_proxy_context_cloud_name(target, config) or label
        lease_slot_index = self._resolve_proxy_context_slot_index(target, config)
        effective_owner_key = owner_key or (
            f"registration:{lease_cloud_name or 'unknown'}:{int(time.time() * 1000)}:{uuid4().hex[:8]}"
        )
        await exit_stack.enter_async_context(
            ProxyOrderLeaseService.hold_orders(
                normalized_order_ids,
                owner_type="registration_pipeline",
                owner_key=effective_owner_key,
                holder_label=f"注册流水线:{lease_cloud_name}",
                cloud_name=lease_cloud_name,
                slot_index=lease_slot_index,
                lease_reason="registration_pipeline_run",
                lease_meta={
                    "log_label": label,
                    "resume_registration": bool(resume_registration_stage),
                    "checkpoint_path": str(self._checkpoint_path) if self._checkpoint_path else None,
                },
            )
        )
        leased_order_ids.update(normalized_order_ids)
        await self._log(
            "已锁定当前代理线路，避免与其他计划互相换 IP: "
            + ", ".join(str(item) for item in normalized_order_ids)
        )
        return effective_owner_key

    def _resolve_proxy_context_cloud_name(self, target: Dict[str, Any], config: Dict[str, Any]) -> str:
        cloud = target.get("cloud") if isinstance(target.get("cloud"), dict) else {}
        return self._clean_text(
            target.get("cloud_name")
            or cloud.get("name")
            or target.get("device_name")
            or config.get("cloud_name")
            or config.get("device_name")
            or config.get("_current_cloud_name")
        )

    def _resolve_proxy_context_slot_index(self, target: Dict[str, Any], config: Dict[str, Any]) -> Optional[int]:
        cloud = target.get("cloud") if isinstance(target.get("cloud"), dict) else {}
        for value in (
            target.get("slot"),
            target.get("slot_index"),
            target.get("target_index"),
            target.get("indexNum"),
            target.get("index_num"),
            cloud.get("indexNum"),
            cloud.get("index_num"),
            config.get("_current_slot_index"),
            config.get("target_index"),
            config.get("canghaiip_inventory_slot"),
        ):
            try:
                slot = int(value)
            except Exception:
                continue
            if slot > 0:
                return slot
        return None

    def _proxy_context_from_config(self, config: Dict[str, Any]) -> tuple[str, Optional[int]]:
        cloud_name = self._clean_text(
            config.get("_current_cloud_name")
            or config.get("cloud_name")
            or config.get("device_name")
        )
        slot_index: Optional[int] = None
        for value in (
            config.get("_current_slot_index"),
            config.get("target_index"),
            config.get("canghaiip_inventory_slot"),
        ):
            try:
                slot = int(value)
            except Exception:
                continue
            if slot > 0:
                slot_index = slot
                break
        return cloud_name, slot_index

    @staticmethod
    def _proxy_quality_cooldown_key(provider: str, ip: str) -> str:
        return f"proxy:quality-cooldown:{str(provider or '').strip().lower()}:{str(ip or '').strip()}"

    @classmethod
    def _read_proxy_quality_cooldown_file_sync(cls) -> Dict[str, Any]:
        path = cls._PROXY_QUALITY_COOLDOWN_FILE
        if not path.exists():
            return {}
        with cls._PROXY_QUALITY_FILE_LOCK:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                return {}
        return payload if isinstance(payload, dict) else {}

    @classmethod
    def _write_proxy_quality_cooldown_file_sync(cls, payload: Dict[str, Any]) -> None:
        path = cls._PROXY_QUALITY_COOLDOWN_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        with cls._PROXY_QUALITY_FILE_LOCK:
            path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    async def _get_proxy_quality_cooldown(self, provider: str, ip: str) -> Optional[Dict[str, Any]]:
        normalized_ip = str(ip or "").strip()
        if not normalized_ip:
            return None
        key = self._proxy_quality_cooldown_key(provider, normalized_ip)
        payload = await cache_service.get(key)
        if isinstance(payload, dict):
            return payload

        file_payload = await asyncio.to_thread(self._read_proxy_quality_cooldown_file_sync)
        record = file_payload.get(key) if isinstance(file_payload, dict) else None
        if not isinstance(record, dict):
            return None
        expires_at = float(record.get("expires_at") or 0.0)
        if expires_at and expires_at <= time.time():
            file_payload.pop(key, None)
            await asyncio.to_thread(self._write_proxy_quality_cooldown_file_sync, file_payload)
            return None
        return dict(record.get("payload") or {}) if isinstance(record.get("payload"), dict) else None

    async def _set_proxy_quality_cooldown(
        self,
        provider: str,
        ip: str,
        *,
        reason: str,
        ttl_seconds: int,
        candidate: Optional[Dict[str, Any]] = None,
    ) -> None:
        normalized_ip = str(ip or "").strip()
        normalized_provider = str(provider or "").strip().lower()
        if not normalized_ip or ttl_seconds <= 0:
            return
        payload = {
            "provider": normalized_provider,
            "ip": normalized_ip,
            "reason": str(reason or "").strip(),
            "ipid": str((candidate or {}).get("ipid") or "").strip(),
            "provider_region": self._resolve_proxy_display_region(candidate or {}),
            "provider_city": self._resolve_proxy_display_city(candidate or {}),
            "best_latency_seconds": (candidate or {}).get("best_latency_seconds"),
            "best_download_kbps": (candidate or {}).get("best_download_kbps"),
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        key = self._proxy_quality_cooldown_key(normalized_provider, normalized_ip)
        await cache_service.set(key, payload, ttl=int(ttl_seconds))
        file_payload = await asyncio.to_thread(self._read_proxy_quality_cooldown_file_sync)
        if not isinstance(file_payload, dict):
            file_payload = {}
        file_payload[key] = {
            "expires_at": time.time() + int(ttl_seconds),
            "payload": payload,
        }
        await asyncio.to_thread(self._write_proxy_quality_cooldown_file_sync, file_payload)

    async def _clear_proxy_quality_cooldown(self, provider: str, ip: str) -> None:
        normalized_ip = str(ip or "").strip()
        if not normalized_ip:
            return
        key = self._proxy_quality_cooldown_key(provider, normalized_ip)
        await cache_service.delete(key)
        file_payload = await asyncio.to_thread(self._read_proxy_quality_cooldown_file_sync)
        if isinstance(file_payload, dict) and key in file_payload:
            file_payload.pop(key, None)
            await asyncio.to_thread(self._write_proxy_quality_cooldown_file_sync, file_payload)

    async def _mark_proxy_bad_for_xhs_flow(
        self,
        selected_proxy: Optional[Dict[str, Any]],
        config: Dict[str, Any],
        *,
        reason: str,
    ) -> None:
        if not selected_proxy:
            return
        provider = str(config.get("proxy_provider") or "benfuip").strip().lower()
        ip_value = str((selected_proxy or {}).get("ip") or "").strip()
        if not ip_value:
            return
        raw_ttl = config.get("proxy_xhs_failure_cooldown_seconds")
        if raw_ttl in {None, ""}:
            raw_ttl = 21600 if provider == "benfuip" else 7200
        ttl_seconds = max(0, int(raw_ttl))
        if ttl_seconds <= 0:
            return
        await self._set_proxy_quality_cooldown(
            provider,
            ip_value,
            reason=str(reason or "").strip() or "XHS专项链路异常",
            ttl_seconds=ttl_seconds,
            candidate=selected_proxy,
        )
        await self._log(
            f"已将当前代理标记为 XHS 专项异常冷却: {ip_value} reason={reason} ttl={ttl_seconds}s",
            level="warning",
        )

    @staticmethod
    def _is_xhs_network_bad_ip_signal(script_result: Dict[str, Any]) -> Optional[str]:
        texts = [
            str(script_result.get("error") or "").strip(),
            str(script_result.get("account_collect_error") or "").strip(),
            str(script_result.get("registration_error") or "").strip(),
        ]
        combined = " | ".join([text for text in texts if text]).lower()
        if not combined:
            return None
        markers = [
            ("account_not_collected_after_login", "登录成功但账号采集失败"),
            ("采集到的账号信息不完整", "账号信息采集不完整"),
            ("登录疑似成功但未采集到小红书号", "登录后未采集到小红书号"),
            ("验证码空白加载超时", "验证码页空白超时"),
            ("connection reset", "连接被重置"),
            ("timed out", "请求超时"),
            ("当前网络", "网络异常"),
            ("网络异常", "网络异常"),
            ("network", "网络异常"),
        ]
        for needle, label in markers:
            if needle.lower() in combined:
                return label
        return None

    @staticmethod
    def _benfuip_line_health_key(ipid: str) -> str:
        return benfuip_line_health_key(ipid)

    @staticmethod
    def _extract_benfuip_ipid(candidate: Dict[str, Any]) -> str:
        return str(
            candidate.get("ipid")
            or candidate.get("username")
            or candidate.get("order_id")
            or ""
        ).strip()

    async def _get_benfuip_line_health(self, candidate: Dict[str, Any]) -> Dict[str, Any]:
        ipid = self._extract_benfuip_ipid(candidate)
        if not ipid:
            return {}
        payload = await cache_service.get(self._benfuip_line_health_key(ipid))
        return dict(payload or {}) if isinstance(payload, dict) else {}

    async def _prioritize_benfuip_candidates_for_speedtest(
        self,
        candidates: List[Dict[str, Any]],
        config: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        if len(candidates) <= 1:
            return candidates

        prioritized: List[Dict[str, Any]] = []
        for candidate in candidates:
            item = dict(candidate)
            health = await self._get_benfuip_line_health(item)
            if health:
                item["line_health"] = health
                item["line_health_score"] = health.get("score", 0)
            else:
                item["line_health_score"] = 0
            prioritized.append(item)

        prioritized.sort(
            key=lambda item: (
                float(item.get("line_health_score") or 0.0),
                int(((item.get("line_health") or {}).get("preferred_success_count") or 0)),
                int(((item.get("line_health") or {}).get("success_count") or 0)),
                -int(((item.get("line_health") or {}).get("consecutive_failures") or 0)),
                -int(((item.get("line_health") or {}).get("failure_count") or 0)),
            ),
            reverse=True,
        )
        return prioritized

    @staticmethod
    def _benfuip_speedtest_candidate_limit(config: Dict[str, Any]) -> int:
        raw_limit = config.get("benfuip_max_speedtest_candidates")
        if raw_limit in {None, ""}:
            raw_limit = config.get("proxy_max_speedtest_candidates")
        if raw_limit in {None, ""}:
            raw_limit = 6
        return max(0, int(raw_limit))

    async def _record_benfuip_line_quality(self, candidate: Dict[str, Any]) -> Dict[str, Any]:
        ipid = self._extract_benfuip_ipid(candidate)
        if not ipid:
            return {}
        cached = await cache_service.get(self._benfuip_line_health_key(ipid))
        payload = dict(cached or {}) if isinstance(cached, dict) else {}

        success_count = int(payload.get("success_count") or 0)
        preferred_success_count = int(payload.get("preferred_success_count") or 0)
        slow_count = int(payload.get("slow_count") or 0)
        failure_count = int(payload.get("failure_count") or 0)
        consecutive_failures = int(payload.get("consecutive_failures") or 0)

        speed_ok = bool(candidate.get("speedtest_ok"))
        preferred_speed_ok = bool(candidate.get("preferred_speed_ok"))
        if speed_ok:
            success_count += 1
            consecutive_failures = 0
            if preferred_speed_ok:
                preferred_success_count += 1
            else:
                slow_count += 1
        else:
            failure_count += 1
            consecutive_failures += 1

        score = (
            preferred_success_count * 4
            + success_count * 2
            - slow_count * 2
            - failure_count * 5
            - consecutive_failures * 3
        )
        updated = {
            "ipid": ipid,
            "score": score,
            "success_count": success_count,
            "preferred_success_count": preferred_success_count,
            "slow_count": slow_count,
            "failure_count": failure_count,
            "consecutive_failures": consecutive_failures,
            "last_ip": str(candidate.get("ip") or "").strip(),
            "last_latency_seconds": candidate.get("best_latency_seconds"),
            "last_download_kbps": candidate.get("best_download_kbps"),
            "last_error": str(candidate.get("speedtest_error") or "").strip(),
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        await cache_service.set(self._benfuip_line_health_key(ipid), updated, ttl=7 * 24 * 3600)
        return updated

    async def _load_foreign_running_proxy_ips(self, config: Dict[str, Any]) -> List[str]:
        from app.services.xhs_slot_proxy_binding_service import XHSSlotProxyBindingService

        current_cloud_name, current_slot_index = self._proxy_context_from_config(config)
        usages = await XHSSlotProxyBindingService.load_running_proxy_usages(
            config=config,
            host_api=self.host_api,
        )
        return XHSSlotProxyBindingService.filter_foreign_running_proxy_ips(
            usages,
            current_cloud_name=current_cloud_name,
            current_slot_index=current_slot_index,
        )

    async def _assert_current_canghai_proxy_not_foreign_running(
        self,
        current_proxy: Optional[Dict[str, Any]],
        config: Dict[str, Any],
    ) -> None:
        if not current_proxy:
            return
        from app.services.xhs_slot_proxy_binding_service import XHSSlotProxyBindingService

        current_cloud_name, current_slot_index = self._proxy_context_from_config(config)
        usages = await XHSSlotProxyBindingService.load_running_proxy_usages(
            config=config,
            host_api=self.host_api,
        )
        conflicts = XHSSlotProxyBindingService.filter_foreign_running_proxy_usages(
            current_proxy,
            usages,
            current_cloud_name=current_cloud_name,
            current_slot_index=current_slot_index,
        )
        if conflicts:
            detail = XHSSlotProxyBindingService.describe_running_proxy_usages(conflicts)
            order_id = current_proxy.get("order_id") or current_proxy.get("id") or "-"
            raise RuntimeError(
                "当前沧海 order 的代理仍被运行中的云机占用，已阻止换 IP: "
                f"order_id={order_id} running={detail}"
            )

    @staticmethod
    def _infer_provider_proxy_city(item: Dict[str, Any]) -> str:
        provider_city_label = str(item.get("provider_city_label") or "").strip()
        if provider_city_label:
            return provider_city_label
        node_title = str(item.get("node_title") or item.get("provider_city") or "").strip()
        for sep in ("--", "-", "【", "(", "（"):
            if sep in node_title:
                node_title = node_title.split(sep, 1)[0]
                break
        return node_title.strip()

    def _resolve_proxy_display_region(self, item: Dict[str, Any]) -> str:
        return self._clean_text(
            item.get("area_name")
            or item.get("provider_region")
            or item.get("regionName")
            or item.get("region")
        )

    def _resolve_proxy_display_city(self, item: Dict[str, Any]) -> str:
        return self._clean_text(
            item.get("provider_city_label")
            or item.get("provider_city")
            or self._infer_provider_proxy_city(item)
            or item.get("city")
        )

    def _proxy_region_matches(
        self,
        item: Dict[str, Any],
        target_countries: List[str],
        target_regions: List[str],
        target_cities: List[str],
        match_source: str = "provider_preferred",
    ) -> bool:
        def _norm(text: Any) -> str:
            value = str(text or "").strip()
            for suffix in ("省", "市", "自治区", "特别行政区"):
                if value.endswith(suffix):
                    value = value[: -len(suffix)]
            return value

        def _infer_provider_country() -> str:
            if item.get("area_name") or item.get("node_title") or item.get("project_title"):
                return "中国"
            return str(item.get("country") or item.get("countryCode") or "")

        provider_country = _norm(item.get("provider_country") or _infer_provider_country())
        provider_region = _norm(item.get("area_name") or item.get("provider_region") or "")
        provider_city = _norm(
            item.get("provider_city_label")
            or item.get("provider_city")
            or self._infer_provider_proxy_city(item)
        )
        geo_country = _norm(item.get("country") or item.get("countryCode") or "")
        geo_region = _norm(item.get("regionName") or item.get("region") or "")
        geo_city = _norm(item.get("city") or "")

        if match_source == "provider_only":
            country = provider_country
            region = provider_region
            city = provider_city
        elif match_source == "geo_only":
            country = geo_country
            region = geo_region
            city = geo_city
        elif match_source == "provider_preferred":
            country = provider_country or geo_country
            region = provider_region or geo_region
            city = provider_city or geo_city
        else:
            country = geo_country or provider_country
            region = geo_region or provider_region
            city = geo_city or provider_city

        normalized_countries = [_norm(value) for value in target_countries]
        normalized_regions = [_norm(value) for value in target_regions]
        normalized_cities = [_norm(value) for value in target_cities]
        country_ok = not normalized_countries or any(country == value or value in country for value in normalized_countries)
        region_ok = not normalized_regions or any(region == value or value in region for value in normalized_regions)
        city_ok = not normalized_cities or any(city == value or value in city for value in normalized_cities)
        return country_ok and region_ok and city_ok

    @staticmethod
    def _regions_are_compatible(left: Any, right: Any) -> bool:
        def _norm(text: Any) -> str:
            value = str(text or "").strip()
            for suffix in ("省", "市", "自治区", "特别行政区", "壮族", "回族", "维吾尔"):
                value = value.replace(suffix, "")
            return re.sub(r"\s+", "", value)

        left_value = _norm(left)
        right_value = _norm(right)
        if not left_value or not right_value:
            return True
        return left_value in right_value or right_value in left_value

    @staticmethod
    def _local_model_matches_device_model(local_model: Any, device_model: Any) -> bool:
        def _norm(value: Any) -> str:
            text = str(value or "").strip().lower()
            if not text:
                return ""
            text = re.sub(r"_v\\d+$", "", text)
            text = re.sub(r"[^a-z0-9]+", "", text)
            return text

        left = _norm(local_model)
        right = _norm(device_model)
        return bool(left and right and (left == right or left in right or right in left))

    def _resolve_current_model_hint(self, target: Dict[str, Any]) -> str:
        cloud = target.get("cloud") or {}
        candidates = [
            cloud.get("modelPath"),
            cloud.get("localModel"),
            cloud.get("model"),
            cloud.get("phoneModel"),
            target.get("modelPath"),
            target.get("localModel"),
            target.get("model"),
        ]
        for value in candidates:
            text = self._clean_text(value)
            if text:
                return text
        return ""

    def _resolve_non_same_local_model(
        self,
        *,
        desired_model: str,
        current_model: str,
        config: Dict[str, Any],
    ) -> str:
        desired_model = self._clean_text(desired_model)
        current_model = self._clean_text(current_model)
        if not desired_model or not current_model:
            return desired_model
        if not self._local_model_matches_device_model(desired_model, current_model):
            return desired_model

        candidates = self._normalize_text_list(
            config.get("single_switch_candidate_models")
            or config.get("online_model_candidate_names")
            or config.get("single_switch_alternate_local_models")
            or config.get("same_resolution_candidate_models")
            or config.get("same_resolution_samsung_models")
            or config.get("alternate_local_models")
            or []
        )
        fallback_candidates = [
            "25019PNF3C_16",
            "24129PN74C_16",
            "25113PN0EC_16",
            "24122RKC7C_16",
            "PKB110_16",
            "PKC110_16",
            "PKR110_16",
            "V2408A_16",
            "SM-F7660_16",
        ]
        for item in fallback_candidates:
            if item not in candidates:
                candidates.append(item)
        for candidate in candidates:
            if not candidate:
                continue
            if self._local_model_matches_device_model(candidate, current_model):
                continue
            return candidate
        return desired_model

    def _resolve_non_same_samsung_local_model(
        self,
        *,
        desired_model: str,
        current_model: str,
        config: Dict[str, Any],
    ) -> str:
        return self._resolve_non_same_local_model(
            desired_model=desired_model,
            current_model=current_model,
            config=config,
        )

    async def _resolve_dynamic_local_model(
        self,
        *,
        current_model: str,
        config: Dict[str, Any],
    ) -> str:
        current_model = self._clean_text(current_model)
        payload = await self.host_api.list_local_phone_models()
        items = self.host_api.extract_items(payload)
        exclude_foldables = bool(
            config.get("exclude_foldable_models", config.get("exclude_foldable_samsung_models", True))
        )
        configured_hints = self._normalize_text_list(
            config.get("single_switch_candidate_models")
            or config.get("online_model_candidate_names")
            or config.get("single_switch_alternate_local_models")
            or config.get("same_resolution_candidate_models")
            or config.get("same_resolution_samsung_models")
            or config.get("alternate_local_models")
            or []
        )

        def _base_name(value: Any) -> str:
            text = self._clean_text(value)
            text = re.sub(r"_v\d+$", "", text, flags=re.IGNORECASE)
            return text

        hinted_names = {self._clean_text(item) for item in configured_hints if self._clean_text(item)}
        hinted_bases = {
            self._clean_text(_base_name(item)).lower()
            for item in configured_hints
            if self._clean_text(_base_name(item))
        }
        configured_rank: Dict[str, int] = {}
        for index, hint in enumerate(configured_hints):
            hint_name = self._clean_text(_base_name(hint)).lower()
            if hint_name and hint_name not in configured_rank:
                configured_rank[hint_name] = index

        candidates: List[Dict[str, Any]] = []
        enforce_same_resolution = bool(
            config.get(
                "enforce_same_resolution_candidate_models",
                config.get("enforce_same_resolution_samsung_models", False),
            )
        )
        same_resolution_hints = {
            self._clean_text(item)
            for item in self._normalize_text_list(
                config.get("same_resolution_candidate_models")
                or config.get("same_resolution_samsung_models")
                or []
            )
            if self._clean_text(item)
        }
        for item in items:
            name = self._clean_text(item.get("name"))
            if not name:
                continue
            name_base = self._clean_text(_base_name(name)).lower()
            if exclude_foldables and (name.startswith("SM-F7") or name.startswith("SM-W")):
                continue
            if hinted_bases and name_base not in hinted_bases:
                continue
            if enforce_same_resolution and same_resolution_hints and name not in same_resolution_hints:
                continue
            candidates.append(
                {
                    "name": name,
                    "mtimestamp": int(item.get("mtimestamp") or 0),
                }
            )

        candidates.sort(
            key=lambda item: (
                *MoyuntengHostAPI._parse_local_model_name(str(item.get("name") or "")),
                int(item.get("mtimestamp") or 0),
            ),
            reverse=True,
        )

        preferred: List[str] = []
        fallback: List[str] = []
        for item in candidates:
            name = self._clean_text(item.get("name"))
            if not name:
                continue
            if current_model and self._local_model_matches_device_model(name, current_model):
                continue
            if hinted_names and (name in hinted_names or self._clean_text(_base_name(name)).lower() in hinted_bases):
                preferred.append(name)
            else:
                fallback.append(name)

        if configured_rank:
            preferred.sort(
                key=lambda name: (
                    configured_rank.get(self._clean_text(_base_name(name)).lower(), 10_000),
                    -int(next((item.get("mtimestamp") or 0 for item in candidates if item.get("name") == name), 0)),
                )
            )
        pool = preferred + [item for item in fallback if item not in preferred]
        if pool:
            return pool[0]

        desired_model = self._clean_text(
            config.get("local_model")
            or config.get("target_model")
            or self.settings.MYT_XHS_TARGET_MODEL
        )
        if desired_model and (not current_model or not self._local_model_matches_device_model(desired_model, current_model)):
            return desired_model
        raise RuntimeError(
            f"未找到可用的非同机型候选：current_model={current_model or '未知'}"
        )

    async def _resolve_dynamic_samsung_local_model(
        self,
        *,
        current_model: str,
        config: Dict[str, Any],
    ) -> str:
        return await self._resolve_dynamic_local_model(
            current_model=current_model,
            config=config,
        )

    async def _resolve_dynamic_switch_model(
        self,
        *,
        current_model: str,
        config: Dict[str, Any],
    ) -> tuple[str, Dict[str, Any]]:
        """动态选择本轮要切换的机型。

        旧逻辑只从宿主本地 `/phoneModel` 里选。新接入宿主经常还没缓存
        这些机型包，会导致“线上有机型、本地没有机型包”时被卡住。
        这里默认优先从 `/android/phoneModel` 线上列表选 modelId：
        - 能直接切就让主机自动下载/缓存到本地；
        - 明确关闭线上兜底时，才回退本地列表；
        - 始终排除当前同机型，避免无效切换。
        - 如果配置了候选池，按候选池选择，不再强制限制为三星 SM-。
        """
        if bool(config.get("allow_online_model_fallback", True)):
            online_model = await self._resolve_online_model_for_local_model(
                local_model="",
                current_model=current_model,
                config=config,
            )
            if online_model:
                name = self._clean_text(online_model.get("name"))
                current_version = self._clean_text(online_model.get("currentVersion"))
                local_model = f"{name}_v{current_version}" if name and current_version else name
                if local_model:
                    return local_model, dict(online_model)

        return await self._resolve_dynamic_local_model(
            current_model=current_model,
            config=config,
        ), {}

    async def _resolve_dynamic_samsung_switch_model(
        self,
        *,
        current_model: str,
        config: Dict[str, Any],
    ) -> tuple[str, Dict[str, Any]]:
        return await self._resolve_dynamic_switch_model(
            current_model=current_model,
            config=config,
        )

    async def _resolve_online_model_for_local_model(
        self,
        *,
        local_model: str,
        current_model: str,
        config: Dict[str, Any],
    ) -> Dict[str, Any]:
        """将固定流程里的 localModel 名称映射到线上 modelId。

        新接入宿主经常还没下载老宿主上的本地机型包；这时直接传 localModel
        会失败（“此机型数据本地不存在”）。v3 `switchModel` 支持传线上
        `modelId`，主机会自动拉取/缓存，所以这里优先按固定机型名找同安卓
        大版本的线上机型兜底。
        """
        local_model = self._clean_text(local_model)

        online_mode = self._clean_text(config.get("online_model_fallback_mode") or "always").lower()
        if online_mode in {"0", "false", "off", "disabled", "none", "never"}:
            return {}

        def _base_name(value: Any) -> str:
            text = self._clean_text(value)
            text = re.sub(r"_v\d+$", "", text, flags=re.IGNORECASE)
            return text

        def _android_major_from_local(value: Any) -> str:
            text = self._clean_text(value)
            match = re.search(r"_v(\d+)$", text, flags=re.IGNORECASE)
            if match:
                version = int(match.group(1))
                if version >= 14:
                    return str(version)
            return ""

        def _android_major_from_current() -> str:
            target = getattr(self, "_current_switch_target", None)
            if not isinstance(target, dict):
                return ""
            adb_port = target.get("adb_port")
            if not adb_port:
                return ""
            host_ip = self._resolve_target_host_ip(target, preferred_port=adb_port)
            serial = f"{host_ip}:{int(adb_port)}"
            try:
                subprocess.run(
                    ["adb", "connect", serial],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                completed = subprocess.run(
                    ["adb", "-s", serial, "shell", "getprop", "ro.build.version.release"],
                    check=False,
                    capture_output=True,
                    text=True,
                    timeout=8,
                )
                if completed.returncode == 0:
                    release = self._clean_text(completed.stdout)
                    match = re.search(r"\d+", release)
                    if match:
                        return match.group(0)
            except Exception:
                return ""
            return ""

        # 如果已确认本地包存在，默认仍允许走线上兜底（always），因为线上
        # modelId 对新宿主更稳：没有本地包时自动拉取，有本地包时不会抢旧宿主。
        if local_model and online_mode in {"missing", "if_missing", "missing_only"}:
            try:
                local_items = self.host_api.extract_items(await self.host_api.list_local_phone_models())
                local_names = {self._clean_text(item.get("name")) for item in local_items}
                if local_model in local_names:
                    return {}
            except Exception as exc:
                await self._log(f"检查本地机型列表失败，将继续尝试线上机型兜底: {exc}", level="warning")

        desired_base = _base_name(local_model)
        android_major = (
            self._clean_text(config.get("online_model_android_version"))
            or (_android_major_from_local(local_model) if local_model else "")
            or _android_major_from_current()
            or "14"
        )

        try:
            payload = await self.host_api.list_online_phone_models()
            items = self.host_api.extract_items(payload)
        except Exception as exc:
            await self._log(f"获取线上机型列表失败，回退本地 localModel: {exc}", level="warning")
            return {}

        desired_norm = self._clean_text(desired_base).lower()
        current_model = self._clean_text(current_model)
        configured_hints = self._normalize_text_list(
            config.get("single_switch_candidate_models")
            or config.get("online_model_candidate_names")
            or config.get("single_switch_alternate_local_models")
            or config.get("same_resolution_candidate_models")
            or config.get("same_resolution_samsung_models")
            or config.get("alternate_local_models")
            or []
        )
        hinted_bases = {
            self._clean_text(_base_name(item)).lower()
            for item in configured_hints
            if self._clean_text(_base_name(item))
        }
        configured_rank: Dict[str, int] = {}
        for index, hint in enumerate(configured_hints):
            hint_name = self._clean_text(_base_name(hint)).lower()
            if hint_name and hint_name not in configured_rank:
                configured_rank[hint_name] = index
        prefer_configured_candidates = bool(
            config.get("prefer_configured_online_models", True)
        ) and bool(configured_rank)
        candidates: List[Dict[str, Any]] = []
        for item in items:
            name = self._clean_text(item.get("name"))
            model_id = self._clean_text(item.get("id"))
            if not name or not model_id:
                continue
            if android_major and self._clean_text(item.get("android_version")) != android_major:
                continue
            if bool(config.get("exclude_foldable_models", config.get("exclude_foldable_samsung_models", True))) and (
                name.startswith("SM-F7") or name.startswith("SM-W")
            ):
                continue
            if current_model and self._local_model_matches_device_model(name, current_model):
                continue
            name_norm = self._clean_text(name).lower()
            if self._clean_text(name).lower() == desired_norm:
                return dict(item)
            if prefer_configured_candidates:
                if name_norm in configured_rank:
                    candidates.append(dict(item))
            elif name.startswith("SM-"):
                candidates.append(dict(item))

        if candidates and bool(config.get("allow_online_model_alternate", True)):
            if prefer_configured_candidates:
                candidates.sort(
                    key=lambda item: (
                        configured_rank.get(self._clean_text(item.get("name")).lower(), 10_000),
                        -int(item.get("currentVersion") or 0),
                        -int(item.get("createdAt") or 0),
                    )
                )
            else:
                candidates.sort(
                    key=lambda item: (
                        1 if not hinted_bases or self._clean_text(item.get("name")).lower() in hinted_bases else 0,
                        *MoyuntengHostAPI._parse_local_model_name(str(item.get("name") or "")),
                        int(item.get("currentVersion") or 0),
                        int(item.get("createdAt") or 0),
                    ),
                    reverse=True,
                )
            return candidates[0]

        return {}

    def _provider_geo_conflicts(self, item: Dict[str, Any]) -> bool:
        provider_region = self._clean_text(item.get("provider_region"))
        provider_city = self._clean_text(
            item.get("provider_city_label")
            or item.get("provider_city")
            or self._infer_provider_proxy_city(item)
        )
        geo_region = self._clean_text(item.get("regionName") or item.get("region"))
        geo_city = self._clean_text(item.get("city"))
        region_conflict = bool(
            provider_region and geo_region and not self._regions_are_compatible(provider_region, geo_region)
        )
        city_conflict = bool(
            provider_city and geo_city and provider_city not in geo_city and geo_city not in provider_city
        )
        return region_conflict or city_conflict

    def _is_aliyun_proxy_candidate(self, item: Dict[str, Any]) -> bool:
        texts = [
            self._clean_text(item.get("provider_city_label")),
            self._clean_text(item.get("provider_city")),
            self._clean_text(item.get("provider_region")),
            self._clean_text(item.get("cityname")),
            self._clean_text(item.get("node_title")),
            self._clean_text(item.get("project_title")),
            self._clean_text(item.get("remark")),
        ]
        combined = " | ".join(text for text in texts if text).lower()
        if not combined:
            return False
        markers = (
            "阿里",
            "阿里云",
            "aliyun",
            "ali杭州",
            "阿里杭州大带宽",
        )
        return any(marker.lower() in combined for marker in markers)

    def _lookup_ip_location_sync(self, ip: str) -> Dict[str, Any]:
        session = requests.Session()
        session.trust_env = False
        try:
            response = session.get(f"http://ip-api.com/json/{ip}?lang=zh-CN", timeout=10)
            response.raise_for_status()
            data = response.json()
            if str(data.get("status")).lower() != "success":
                return {}
            return data
        except Exception:
            return {}
        finally:
            session.close()

    def _speedtest_proxy_sync(self, candidate: Dict[str, Any], timeout_seconds: float) -> Dict[str, Any]:
        endpoint_host = str(candidate.get("endpoint_host") or candidate.get("ip") or "").strip()
        endpoint = f"{candidate['protocol']}h://{candidate['username']}:{candidate['password']}@{endpoint_host}:{candidate['port']}"
        probes = ["https://www.xiaohongshu.com/", "https://www.163.com/"]
        latencies: List[float] = []
        downloads: List[float] = []
        errors: List[str] = []
        for url in probes:
            cmd = [
                "curl",
                "-L",
                "-sS",
                "-o",
                "/dev/null",
                "-w",
                "%{http_code} %{time_starttransfer} %{speed_download}",
                "--max-time",
                str(int(timeout_seconds)),
                "-x",
                endpoint,
                url,
            ]
            completed = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=max(int(timeout_seconds) + 2, 5))
            stdout = (completed.stdout or "").strip()
            stderr = (completed.stderr or "").strip()
            parts = stdout.split()
            if len(parts) >= 3 and completed.returncode in {0, 28}:
                try:
                    http_code = int(parts[0])
                    latency = float(parts[1])
                    download_kbps = float(parts[2]) / 1024.0
                    if http_code > 0:
                        latencies.append(latency)
                        downloads.append(download_kbps)
                        continue
                except Exception:
                    pass
            errors.append(stderr or stdout or f"curl rc={completed.returncode}")

        if not latencies:
            return {"speedtest_ok": False, "speedtest_error": "; ".join(errors[:2])}
        return {
            "speedtest_ok": True,
            "best_latency_seconds": min(latencies),
            "best_download_kbps": max(downloads),
            "speedtest_error": None,
        }

    def _parse_proxy_endpoint(self, endpoint: str, username: Optional[str], password: Optional[str]) -> Dict[str, Any]:
        value = endpoint.strip()
        if "://" not in value:
            value = f"socks5://{value}"
        parsed = urlparse(value)
        if not parsed.hostname or not parsed.port:
            raise RuntimeError(f"非法代理 endpoint: {endpoint}")
        return {
            "ip": parsed.hostname,
            "port": int(parsed.port),
            "username": parsed.username or str(username or ""),
            "password": parsed.password or str(password or ""),
            "protocol": (parsed.scheme or "socks5").replace("socks5h", "socks5"),
        }

    @staticmethod
    def _parse_runtime_proxy_addr(addr: Any) -> Dict[str, Any]:
        text_value = str(addr or "").strip()
        if not text_value:
            return {}
        candidate = text_value if "://" in text_value else f"socks5://{text_value}"
        parsed = urlparse(candidate)
        host = str(parsed.hostname or "").strip()
        if not host:
            return {}
        try:
            port = int(parsed.port or 0)
        except Exception:
            port = 0
        return {
            "scheme": str(parsed.scheme or "").strip().lower() or "socks5",
            "ip": host,
            "port": port or None,
            "username": parsed.username or "",
            "password": parsed.password or "",
            "addr": text_value,
        }

    async def _apply_proxy_to_device(self, target: Dict[str, Any], proxy: Dict[str, Any], config: Dict[str, Any]) -> None:
        api_port = target.get("api_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=api_port)
        if not api_port:
            raise RuntimeError("缺少 api_port，无法设置代理")
        apply_attempts = max(1, int(config.get("proxy_apply_attempts") or 2))
        retry_delay_seconds = max(1.0, float(config.get("proxy_apply_retry_delay_seconds") or 8.0))
        last_error: Optional[Exception] = None

        for attempt in range(1, apply_attempts + 1):
            client = MoyuntengV3Client(str(host_ip), int(api_port), timeout=20)
            try:
                await self._wait_for_proxy_api_ready(target, config)
                set_result = await asyncio.to_thread(
                    client.set_proxy,
                    str(proxy.get("endpoint_host") or proxy["ip"]),
                    int(proxy["port"]),
                    str(proxy["username"]),
                    str(proxy["password"]),
                    int(config.get("proxy_type") or 2),
                )
                status = await asyncio.to_thread(client.query_proxy_status)
                if int((status.get("data") or {}).get("status") or 0) not in {1, 2} and int(status.get("status") or 0) not in {1, 2}:
                    await self._log(f"代理设置返回异常，继续按已设置处理: {status}", level="warning")

                geo_lat = proxy.get("lat")
                geo_lon = proxy.get("lon")
                if bool(config.get("require_location_sync", True)) and geo_lat is not None and geo_lon is not None:
                    try:
                        country = str(proxy.get("countryCode") or proxy.get("country") or "CN")
                        fingerprint = {
                            "lat": str(geo_lat),
                            "lon": str(geo_lon),
                            "country": country,
                            "timezone": str(proxy.get("timezone") or "Asia/Shanghai"),
                            "language": "zh",
                        }
                        await asyncio.to_thread(client.update_fingerprint, fingerprint)
                        await asyncio.to_thread(
                            self._persist_device_fingerprint_snapshot_sync,
                            target,
                            fingerprint,
                            source="proxy_location_sync_cmd7",
                        )
                        await asyncio.to_thread(
                            client.set_location,
                            float(geo_lat),
                            float(geo_lon),
                            "zh",
                            country,
                        )
                    except Exception as exc:
                        await self._log(f"代理定位同步失败: {exc}", level="warning")

                warmup = float(config.get("proxy_warmup_seconds") or 3.0)
                if warmup > 0:
                    await asyncio.sleep(warmup)

                if bool(config.get("verify_cloud_proxy_binding_after_apply", True)):
                    await self._verify_cloud_proxy_binding(target, proxy, config)

                proxy["set_result"] = set_result
                proxy["status_result"] = status
                return
            except Exception as exc:
                last_error = exc
                error_text = str(exc).strip() or exc.__class__.__name__
                is_retryable = self._is_retryable_proxy_assignment_error(error_text)
                if is_retryable:
                    try:
                        await asyncio.to_thread(client.stop_proxy)
                        await self._log("代理校验失败后先停用云机当前代理，再重试下发，避免残留旧代理状态", level="warning")
                        await asyncio.sleep(1.5)
                    except Exception:
                        pass
                if attempt >= apply_attempts or not is_retryable:
                    raise
                await self._log(
                    f"代理下发第 {attempt}/{apply_attempts} 次失败，保持同一 IP 重试: {error_text}",
                    level="warning",
                )
                await asyncio.sleep(retry_delay_seconds)
            finally:
                client.close()

        if last_error is not None:
            raise last_error

    async def _verify_cloud_proxy_binding(
        self,
        target: Dict[str, Any],
        proxy: Dict[str, Any],
        config: Dict[str, Any],
    ) -> None:
        cloud_name = self._resolve_proxy_context_cloud_name(target, config)
        if not cloud_name:
            return

        expected_ip = str(proxy.get("endpoint_host") or proxy.get("ip") or "").strip()
        expected_port = str(proxy.get("port") or "").strip()
        expected_user = str(proxy.get("username") or "").strip()
        if not expected_ip or not expected_port or not expected_user:
            return

        timeout_seconds = max(3.0, float(config.get("proxy_cloud_binding_verify_timeout_seconds") or 20.0))
        interval_seconds = max(0.5, float(config.get("proxy_cloud_binding_verify_interval_seconds") or 2.0))
        deadline = time.time() + timeout_seconds
        host_ip = self._resolve_target_host_ip(target, preferred_port=target.get("api_port"))
        api_port = target.get("api_port")
        last_actual: Dict[str, str] = {}
        runtime_match_seen = False

        while time.time() < deadline:
            runtime_payload: Dict[str, Any] = {}
            if host_ip and api_port:
                try:
                    client = MoyuntengV3Client(str(host_ip), int(api_port), timeout=12)
                    try:
                        runtime_payload = await asyncio.to_thread(client.query_proxy_status)
                    finally:
                        client.close()
                except Exception as exc:
                    last_actual = {"error": f"runtime_query_error:{exc}"}
                    await asyncio.sleep(interval_seconds)
                    continue

            runtime_data = runtime_payload.get("data") if isinstance(runtime_payload, dict) else {}
            runtime_addr = self._parse_runtime_proxy_addr(
                (runtime_data or {}).get("addr") or runtime_payload.get("addr")
            )
            if runtime_addr:
                runtime_match_seen = (
                    str(runtime_addr.get("ip") or "").strip() == expected_ip
                    and str(runtime_addr.get("port") or "").strip() == expected_port
                    and str(runtime_addr.get("username") or "").strip() == expected_user
                )
                if runtime_match_seen:
                    try:
                        inventory_payload = await self.host_api.list_android_clouds(name=cloud_name)
                        inventory_items = self.host_api.extract_items(inventory_payload)
                        matched = None
                        for item in inventory_items:
                            if str(item.get("name") or "").strip() == cloud_name:
                                matched = item
                                break
                        if matched is not None:
                            inventory_ip = str(matched.get("s5IP") or "").strip()
                            inventory_port = str(matched.get("s5Port") or "").strip()
                            inventory_user = str(matched.get("s5User") or "").strip()
                            if (
                                inventory_ip
                                and (inventory_ip != expected_ip or inventory_port != expected_port or inventory_user != expected_user)
                            ):
                                await self._log(
                                    "云机 inventory 仍显示旧代理，但 runtime proxy 已生效，按 runtime 结果继续: "
                                    f"cloud={cloud_name} inventory={inventory_ip}:{inventory_port}/{inventory_user or '-'} "
                                    f"runtime={expected_ip}:{expected_port}/{expected_user}",
                                    level="warning",
                                )
                    except Exception as exc:
                        await self._log(f"云机 inventory 复核失败，但 runtime proxy 已生效: {exc}", level="warning")
                    return
                last_actual = {
                    "ip": str(runtime_addr.get("ip") or "").strip(),
                    "port": str(runtime_addr.get("port") or "").strip(),
                    "user": str(runtime_addr.get("username") or "").strip(),
                    "addr": str(runtime_addr.get("addr") or "").strip(),
                }
            else:
                last_actual = {"error": "runtime_addr_missing"}

            try:
                inventory_payload = await self.host_api.list_android_clouds(name=cloud_name)
                inventory_items = self.host_api.extract_items(inventory_payload)
                matched = None
                for item in inventory_items:
                    if str(item.get("name") or "").strip() == cloud_name:
                        matched = item
                        break
                if matched is not None:
                    inventory_ip = str(matched.get("s5IP") or "").strip()
                    inventory_port = str(matched.get("s5Port") or "").strip()
                    inventory_user = str(matched.get("s5User") or "").strip()
                    if inventory_ip and inventory_ip == expected_ip and inventory_port == expected_port and inventory_user == expected_user:
                        # inventory 已同步，但 runtime 还没刷新，继续等下一轮
                        last_actual = {"inventory_ip": inventory_ip, "inventory_port": inventory_port, "inventory_user": inventory_user}
            except Exception:
                pass

            try:
                await asyncio.sleep(interval_seconds)
            except Exception:
                pass

        if runtime_match_seen:
            return

        if last_actual.get("addr"):
            raise RuntimeError(
                "云机 runtime 代理未同步到目标线路: "
                f"cloud={cloud_name} expected={expected_ip}:{expected_port}/{expected_user} actual={last_actual}"
            )
        await asyncio.sleep(interval_seconds)

        raise RuntimeError(
            "云机代理配置未同步到目标线路: "
            f"cloud={cloud_name} expected={expected_ip}:{expected_port}/{expected_user} actual={last_actual}"
        )

    def _perform_one_click_new_device_sync(self, target: Dict[str, Any]) -> Dict[str, Any]:
        api_port = target.get("api_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=api_port)
        if not api_port:
            return {"success": False, "error": "缺少 api_port"}
        try:
            client = MoyuntengV3Client(str(host_ip), int(api_port), timeout=30)
            try:
                method = "cmd2_sync"
                try:
                    result = client.random_device_info()
                except Exception as exc:  # noqa: BLE001
                    error_text = str(exc)
                    async_random = getattr(client, "async_random_device_info", None)
                    if "task is not support" not in error_text.lower() or not callable(async_random):
                        raise
                    result = async_random()
                    method = "cmd2_async"
            finally:
                client.close()
            return {"success": True, "method": method, "result": result}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def _capture_one_click_identity_snapshot_sync(self, target: Dict[str, Any]) -> Dict[str, Any]:
        """Fast identity probe used immediately after model switching.

        The old path captured the full backup overlay (wifi/location/dumpsys/props), which is
        accurate but can cost 40-150s while Android services are still warming up.  For the
        registration freshness decision we only need the five identity fields, so query them in
        one shell round trip and decode the service-call values locally.  If this fast probe
        fails, fall back to the full overlay to preserve reliability.
        """
        api_port = target.get("api_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=api_port)
        if not api_port:
            return {"success": False, "error": "缺少 api_port"}

        def _extract_line(raw: str, key: str) -> str:
            match = re.search(rf"(?:^|\n){re.escape(key)}=([^\n]*)", raw)
            return self._clean_text(match.group(1) if match else "")

        def _extract_section(raw: str, start: str, end: Optional[str] = None) -> str:
            try:
                start_index = raw.index(start) + len(start)
            except ValueError:
                return ""
            if end:
                try:
                    return raw[start_index:raw.index(end, start_index)]
                except ValueError:
                    pass
            return raw[start_index:]

        fast_command = " ; ".join([
            "printf 'model='",
            "getprop ro.product.model",
            "printf 'android_id='",
            "settings get secure android_id",
            "printf 'serial_number='",
            "getprop ro.serialno",
            "echo __IMEI__",
            "service call iphonesubinfo 1 s16 com.android.shell",
            "echo __IMSI__",
            "service call iphonesubinfo 8 s16 com.android.shell",
            "echo __ICCID__",
            "service call iphonesubinfo 12",
        ])

        try:
            client = MoyuntengV3Client(str(host_ip), int(api_port), timeout=6)
            try:
                result = client.execute_adb_command(fast_command)
            finally:
                client.close()
            raw_text = unquote(str(result.get("ret") or result.get("data") or result))
            imei = XHSAppBackupRestoreService._decode_service_call_digit_payload(
                _extract_section(raw_text, "__IMEI__", "__IMSI__")
            )
            imsi = XHSAppBackupRestoreService._decode_service_call_digit_payload(
                _extract_section(raw_text, "__IMSI__", "__ICCID__")
            )
            iccid = XHSAppBackupRestoreService._decode_service_call_digit_payload(
                _extract_section(raw_text, "__ICCID__")
            )
            normalized = {
                "model": _extract_line(raw_text, "model"),
                "imei": self._clean_text(imei),
                "imsi": self._clean_text(imsi),
                "iccid": self._clean_text(iccid),
                "android_id": _extract_line(raw_text, "android_id"),
                "serial_number": _extract_line(raw_text, "serial_number"),
                "phone_number": "",
                "operator_code": "",
                "operator_name": "",
            }
            if any(normalized.get(field) for field in ("imei", "android_id", "serial_number", "imsi", "iccid")):
                return {"success": True, "snapshot": normalized, "raw_summary": normalized, "fast": True}
        except Exception:
            pass

        try:
            client = MoyuntengV3Client(str(host_ip), int(api_port), timeout=12)
            try:
                overlay = XHSAppBackupRestoreService._capture_explicit_device_overlay(client)
            finally:
                client.close()
            summary = dict((overlay or {}).get("summary") or {})
            normalized = {
                "model": self._clean_text(summary.get("model")),
                "imei": self._clean_text(summary.get("imei")),
                "imsi": self._clean_text(summary.get("imsi")),
                "iccid": self._clean_text(summary.get("iccid")),
                "android_id": self._clean_text(summary.get("android_id")),
                "serial_number": self._clean_text(summary.get("serial_number")),
                "phone_number": self._clean_text(summary.get("phone_number")),
                "operator_code": self._clean_text(summary.get("operator_code")),
                "operator_name": self._clean_text(summary.get("operator_name")),
            }
            return {"success": True, "snapshot": normalized, "raw_summary": summary, "fast": False}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    @staticmethod
    def _diff_one_click_identity(before: Dict[str, Any], after: Dict[str, Any]) -> Dict[str, Any]:
        changed: Dict[str, Dict[str, str]] = {}
        for field in (
            "model",
            "imei",
            "imsi",
            "iccid",
            "android_id",
            "serial_number",
            "phone_number",
            "operator_code",
            "operator_name",
        ):
            before_value = str((before or {}).get(field) or "").strip()
            after_value = str((after or {}).get(field) or "").strip()
            if before_value != after_value:
                changed[field] = {"before": before_value, "after": after_value}
        core_required_fields = ["imei", "android_id", "serial_number"]
        sim_required_fields = ["imsi"]
        optional_identity_fields = ["iccid"]
        core_identity_changed = [field for field in core_required_fields if field in changed]
        sim_identity_changed = [field for field in ("imsi", "iccid") if field in changed]
        identity_changed = core_identity_changed + [field for field in sim_identity_changed if field not in core_identity_changed]
        required_fields = core_required_fields + sim_required_fields
        required_changed_fields: List[str] = []
        empty_after_required_fields: List[str] = []
        missing_required_fields: List[str] = []
        for field in required_fields:
            entry = changed.get(field)
            if not entry:
                missing_required_fields.append(field)
                continue
            after_value = str(entry.get("after") or "").strip()
            if not after_value:
                empty_after_required_fields.append(field)
                missing_required_fields.append(field)
                continue
            required_changed_fields.append(field)
        optional_changed_fields: List[str] = []
        optional_missing_fields: List[str] = []
        for field in optional_identity_fields:
            entry = changed.get(field)
            if not entry:
                optional_missing_fields.append(field)
                continue
            after_value = str(entry.get("after") or "").strip()
            if after_value:
                optional_changed_fields.append(field)
            else:
                optional_missing_fields.append(field)
        return {
            "changed_fields": changed,
            "identity_changed_fields": identity_changed,
            "core_identity_changed_fields": core_identity_changed,
            "sim_identity_changed_fields": sim_identity_changed,
            "required_changed_fields": required_changed_fields,
            "empty_after_required_fields": empty_after_required_fields,
            "missing_required_fields": missing_required_fields,
            "optional_changed_fields": optional_changed_fields,
            "optional_missing_fields": optional_missing_fields,
            "required_identity_policy": {
                "core_required_fields": core_required_fields,
                "sim_required_fields": sim_required_fields,
                "optional_identity_fields": optional_identity_fields,
            },
            "success": not missing_required_fields,
        }

    def _merge_supplemented_identity_snapshot(
        self,
        snapshot: Dict[str, Any],
        supplement_result: Dict[str, Any],
    ) -> Dict[str, Any]:
        merged = dict(snapshot or {})
        fingerprint = dict((supplement_result or {}).get("fingerprint") or {})
        mapping = {
            "imei": "imei",
            "imsi": "imsi",
            "iccid": "iccid",
            "phone_number": "phonenumber",
            "operator_code": "opercode",
            "operator_name": "opername",
        }
        for snapshot_key, fingerprint_key in mapping.items():
            value = self._clean_text(fingerprint.get(fingerprint_key))
            if value:
                merged[snapshot_key] = value
        return merged

    def _build_one_click_fingerprint_patch(
        self,
        before_snapshot: Dict[str, Any],
        *,
        city: str = "上海",
        attempts: int = 6,
    ) -> Dict[str, Any]:
        before_imei = self._clean_text((before_snapshot or {}).get("imei"))
        before_imsi = self._clean_text((before_snapshot or {}).get("imsi"))
        before_iccid = self._clean_text((before_snapshot or {}).get("iccid"))
        for _ in range(max(1, attempts)):
            device_info = generate_samsung_device_info(city=city, prefer_flagship=True)
            fingerprint = dict(device_info.get("fingerprint") or {})
            imei = self._clean_text(fingerprint.get("imei"))
            imsi = self._clean_text(fingerprint.get("imsi"))
            iccid = self._clean_text(fingerprint.get("iccid"))
            if imei != before_imei and imsi != before_imsi and iccid != before_iccid:
                return fingerprint
        return fingerprint

    def _persist_device_fingerprint_snapshot_sync(
        self,
        target: Dict[str, Any],
        fingerprint: Dict[str, Any],
        *,
        source: str,
        result: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        api_port = target.get("api_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=api_port)
        if not api_port:
            return {"success": False, "error": "缺少 api_port"}

        clean_fingerprint = {
            str(key): str(value).strip()
            for key, value in dict(fingerprint or {}).items()
            if str(value or "").strip()
        }
        if not clean_fingerprint:
            return {"success": False, "error": "指纹为空"}
        if not any(clean_fingerprint.get(field) for field in ("imei", "imsi", "iccid")):
            return {"success": False, "skipped": True, "reason": "no_identity_fields"}
        summary = {
            "imei": clean_fingerprint.get("imei"),
            "imsi": clean_fingerprint.get("imsi"),
            "iccid": clean_fingerprint.get("iccid"),
            "phone_number": clean_fingerprint.get("phonenumber"),
            "operator_code": clean_fingerprint.get("opercode"),
            "operator_name": clean_fingerprint.get("opername"),
            "timezone": clean_fingerprint.get("timezone"),
            "language": clean_fingerprint.get("language"),
            "country": clean_fingerprint.get("country"),
        }
        summary = {key: value for key, value in summary.items() if str(value or "").strip()}
        payload = {
            "captured_at": datetime.now(timezone.utc).isoformat(),
            "source": source,
            "fingerprint": clean_fingerprint,
            "summary": summary,
            "api_result": result or {},
        }
        # Keep the on-device snapshot ASCII-only.  The V3 cmd=6 shell channel can
        # corrupt non-ASCII bytes, which would make the JSON unreadable later.
        payload_json = json.dumps(payload, ensure_ascii=True, separators=(",", ":"))
        client = MoyuntengV3Client(str(host_ip), int(api_port), timeout=12)
        try:
            quoted_payload = shlex.quote(payload_json)
            quoted_path = shlex.quote(DEVICE_FINGERPRINT_SNAPSHOT_REMOTE_PATH)
            command = (
                f"mkdir -p {shlex.quote(str(Path(DEVICE_FINGERPRINT_SNAPSHOT_REMOTE_PATH).parent))} "
                f"/sdcard/Download /storage/emulated/0/Download >/dev/null 2>&1 || true; "
                f"printf %s {quoted_payload} > {quoted_path}; "
                f"cp {quoted_path} /sdcard/Download/moyunteng_last_device_fingerprint.json >/dev/null 2>&1 || true; "
                f"cp {quoted_path} /storage/emulated/0/Download/moyunteng_last_device_fingerprint.json >/dev/null 2>&1 || true; "
                f"chmod 0644 {quoted_path} >/dev/null 2>&1 || true"
            )
            write_result = client.execute_adb_command(command)
            return {
                "success": True,
                "remote_path": DEVICE_FINGERPRINT_SNAPSHOT_REMOTE_PATH,
                "fingerprint": clean_fingerprint,
                "summary": summary,
                "write_result": write_result,
            }
        except Exception as exc:
            adb_result = self._persist_device_fingerprint_snapshot_via_adb_sync(
                target,
                payload_json,
            )
            if adb_result.get("success"):
                return {
                    "success": True,
                    "remote_path": DEVICE_FINGERPRINT_SNAPSHOT_REMOTE_PATH,
                    "fingerprint": clean_fingerprint,
                    "summary": summary,
                    "write_result": adb_result,
                    "cmd6_error": str(exc),
                }
            return {"success": False, "error": str(exc), "adb_fallback": adb_result}
        finally:
            client.close()

    def _persist_device_fingerprint_snapshot_via_adb_sync(
        self,
        target: Dict[str, Any],
        payload_json: str,
    ) -> Dict[str, Any]:
        adb_port = target.get("adb_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=adb_port)
        if not host_ip or not adb_port:
            return {"success": False, "error": "缺少 host_ip/adb_port"}
        ensure_adb_path()
        serial = f"{host_ip}:{int(adb_port)}"
        try:
            subprocess.run(
                ["adb", "connect", serial],
                check=False,
                capture_output=True,
                text=True,
                timeout=8,
            )
            mkdir_result = subprocess.run(
                [
                    "adb",
                    "-s",
                    serial,
                    "shell",
                    "mkdir -p /data/local/tmp /sdcard/Download /storage/emulated/0/Download",
                ],
                check=False,
                capture_output=True,
                text=True,
                timeout=8,
            )
            if mkdir_result.returncode != 0:
                return {"success": False, "error": (mkdir_result.stderr or mkdir_result.stdout or "").strip()}
            quoted_payload = shlex.quote(payload_json)
            quoted_path = shlex.quote(DEVICE_FINGERPRINT_SNAPSHOT_REMOTE_PATH)
            command = (
                f"printf %s {quoted_payload} > {quoted_path}; "
                f"cp {quoted_path} /sdcard/Download/moyunteng_last_device_fingerprint.json >/dev/null 2>&1 || true; "
                f"cp {quoted_path} /storage/emulated/0/Download/moyunteng_last_device_fingerprint.json >/dev/null 2>&1 || true; "
                f"chmod 0644 {quoted_path} >/dev/null 2>&1 || true"
            )
            write_result = subprocess.run(
                ["adb", "-s", serial, "shell", command],
                check=False,
                capture_output=True,
                text=True,
                timeout=12,
            )
            if write_result.returncode != 0:
                return {"success": False, "error": (write_result.stderr or write_result.stdout or "").strip()}
            return {"success": True, "method": "adb_shell", "serial": serial}
        except Exception as exc:
            return {"success": False, "error": str(exc)}

    def _supplement_one_click_identity_sync(
        self,
        target: Dict[str, Any],
        before_snapshot: Dict[str, Any],
        *,
        city: str = "上海",
    ) -> Dict[str, Any]:
        api_port = target.get("api_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=api_port)
        if not api_port:
            return {"success": False, "error": "缺少 api_port"}
        client = MoyuntengV3Client(str(host_ip), int(api_port), timeout=30)
        try:
            fingerprint = self._build_one_click_fingerprint_patch(before_snapshot, city=city)
            result = client.update_fingerprint(fingerprint)
            persist_result = self._persist_device_fingerprint_snapshot_sync(
                target,
                fingerprint,
                source="one_click_supplement_cmd7",
                result=result,
            )
            return {
                "success": True,
                "fingerprint": fingerprint,
                "result": result,
                "persisted_fingerprint": persist_result,
            }
        except Exception as exc:
            return {"success": False, "error": str(exc)}
        finally:
            client.close()

    async def _run_one_click_new_device(
        self,
        target: Dict[str, Any],
        config: Dict[str, Any],
        *,
        baseline_snapshot: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        attempts = max(1, int(config.get("one_click_new_device_attempts") or 4))
        wait_after_failure = max(3, int(config.get("one_click_new_device_failure_wait_seconds") or 12))
        verify_timeout_seconds = max(5, int(config.get("one_click_new_device_verify_timeout_seconds") or 45))
        verify_poll_seconds = max(1.0, float(config.get("one_click_new_device_verify_poll_seconds") or 3.0))
        last_error = "设备侧一键新机失败"

        for attempt in range(1, attempts + 1):
            if baseline_snapshot is not None:
                before_snapshot = dict(baseline_snapshot or {})
                before_snapshot_result = {"success": True, "snapshot": before_snapshot}
            else:
                before_snapshot_result = await asyncio.to_thread(self._capture_one_click_identity_snapshot_sync, target)
                before_snapshot = dict(before_snapshot_result.get("snapshot") or {})
                if not before_snapshot_result.get("success"):
                    last_error = f"一键新机前无法采集设备身份: {before_snapshot_result.get('error') or 'unknown'}"
                    await self._log(
                        f"设备侧一键新机第 {attempt}/{attempts} 次失败: {last_error}",
                        level="warning",
                    )
                    if attempt < attempts:
                        await asyncio.sleep(wait_after_failure)
                    continue
            result = await asyncio.to_thread(self._perform_one_click_new_device_sync, target)
            if result.get("success"):
                ready_result = await self._wait_for_device_ready(
                    target,
                    config,
                    allow_restart=True,
                    require_host_adb=True,
                )
                if ready_result.get("success"):
                    verify_deadline = time.monotonic() + verify_timeout_seconds
                    last_after_snapshot: Dict[str, Any] = {}
                    last_diff: Dict[str, Any] = {}
                    supplement_applied = False
                    while time.monotonic() < verify_deadline:
                        after_snapshot_result = await asyncio.to_thread(
                            self._capture_one_click_identity_snapshot_sync,
                            target,
                        )
                        if after_snapshot_result.get("success"):
                            last_after_snapshot = dict(after_snapshot_result.get("snapshot") or {})
                            last_diff = self._diff_one_click_identity(before_snapshot, last_after_snapshot)
                            if last_diff.get("success"):
                                await self._log(
                                    "设备侧一键新机身份校验通过，已确认关键字段全部变化: "
                                    + ", ".join(last_diff.get("required_changed_fields") or []),
                                )
                                return {
                                    "success": True,
                                    "attempt": attempt,
                                    "method": result.get("method"),
                                    "result": result.get("result"),
                                    "ready": ready_result,
                                    "before_snapshot": before_snapshot,
                                    "after_snapshot": last_after_snapshot,
                                    "identity_diff": last_diff,
                                }
                            can_patch_fingerprint = (
                                not supplement_applied
                                and "android_id" in (last_diff.get("changed_fields") or {})
                                and "serial_number" in (last_diff.get("changed_fields") or {})
                                and any(
                                    field in (last_diff.get("missing_required_fields") or [])
                                    for field in ("imei", "imsi", "iccid")
                                )
                            )
                            if can_patch_fingerprint:
                                supplement_applied = True
                                supplement_result = await asyncio.to_thread(
                                    self._supplement_one_click_identity_sync,
                                    target,
                                    before_snapshot,
                                )
                                if supplement_result.get("success"):
                                    supplemented_snapshot = self._merge_supplemented_identity_snapshot(
                                        last_after_snapshot,
                                        supplement_result,
                                    )
                                    supplemented_diff = self._diff_one_click_identity(
                                        before_snapshot,
                                        supplemented_snapshot,
                                    )
                                    last_after_snapshot = supplemented_snapshot
                                    last_diff = supplemented_diff
                                    await self._log(
                                        "一键新机后核心字段已变化，但仍有指纹字段未更新；已追加调用官方指纹更新接口（cmd=7）补齐 imei/imsi/iccid。",
                                        level="info",
                                    )
                                    if supplemented_diff.get("success"):
                                        await self._log(
                                            "设备侧一键新机身份校验已用官方补齐指纹通过: "
                                            + ", ".join(supplemented_diff.get("required_changed_fields") or []),
                                        )
                                        return {
                                            "success": True,
                                            "attempt": attempt,
                                            "method": result.get("method"),
                                            "result": result.get("result"),
                                            "ready": ready_result,
                                            "before_snapshot": before_snapshot,
                                            "after_snapshot": supplemented_snapshot,
                                            "identity_diff": supplemented_diff,
                                            "supplemented_identity": True,
                                        }
                                else:
                                    await self._log(
                                        f"一键新机补齐指纹失败: {supplement_result.get('error') or 'unknown'}",
                                        level="warning",
                                    )
                        await asyncio.sleep(verify_poll_seconds)
                    last_error = (
                        "一键新机后设备身份变化不足"
                        + (
                            f": 已变化={', '.join((last_diff.get('required_changed_fields') or [])[:5]) or '无'}"
                            f" / 未变化={', '.join((last_diff.get('missing_required_fields') or [])[:5]) or '无'}"
                            if last_diff
                            else ""
                        )
                    )
                    await self._log(
                        "一键新机接口已返回成功，但身份校验未通过；IMEI、Android ID、Serial、IMSI 都必须变化。"
                        + (
                            f" 前={before_snapshot} 后={last_after_snapshot}"
                            if before_snapshot or last_after_snapshot
                            else ""
                        ),
                        level="warning",
                    )
                    await self._log(
                        f"设备侧一键新机第 {attempt}/{attempts} 次失败: {last_error}",
                        level="warning",
                    )
                    if attempt < attempts:
                        await asyncio.sleep(wait_after_failure)
                    continue
                last_error = ready_result.get("error") or "一键新机后设备未就绪"
            else:
                last_error = str(result.get("error") or "设备侧一键新机失败")

            await self._log(
                f"设备侧一键新机第 {attempt}/{attempts} 次失败: {last_error}",
                level="warning",
            )
            if attempt < attempts:
                await asyncio.sleep(wait_after_failure)

        raise RuntimeError(last_error)

    async def _run_registration_script(self, target: Dict[str, Any], config: Dict[str, Any]) -> Dict[str, Any]:
        return await self._run_sync_device_operation_with_result_recovery(
            target,
            config,
            "注册脚本",
            self._run_registration_script_once,
        )

    async def _run_registration_script_once(self, target: Dict[str, Any], config: Dict[str, Any]) -> Dict[str, Any]:
        script_path = OPTIMIZED_SCRIPT_PATH

        if not script_path.exists():
            raise RuntimeError(f"注册脚本不存在: {script_path}")

        adb_port = target.get("adb_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=adb_port)
        if not adb_port:
            raise RuntimeError("缺少 adb_port，无法执行注册脚本")

        cloud_name = str(target.get("name") or "").strip()
        cmd = [
            sys.executable,
            str(script_path),
            str(host_ip),
            str(adb_port),
            "--cloud-name",
            cloud_name,
            "--host-api-url",
            str(self.host_api.base_url),
            "--sms-provider",
            str(config.get("sms_provider") or config.get("sms_platform") or self.settings.XHS_SMS_PROVIDER),
            "--sms-country",
            str(config.get("sms_country") or ""),
            "--sms-operator",
            str(config.get("sms_operator") or "any"),
            "--sms-wait-retries",
            str(config.get("sms_wait_retries") or self.settings.XHS_SMS_WAIT_RETRIES),
            "--sms-wait-timeout-seconds",
            str(config.get("sms_wait_timeout_seconds") or self.settings.XHS_SMS_WAIT_TIMEOUT_SECONDS),
            "--max-used-phones",
            str(config.get("max_used_phones") or self.settings.XHS_MAX_USED_PHONES),
            "--max-acquired-phones",
            str(config.get("max_acquired_phones") or self.settings.XHS_MAX_ACQUIRED_PHONES),
        ]

        if config.get("grizzlysms_api_key"):
            cmd.extend(["--sms-api-key", str(config["grizzlysms_api_key"])])
        elif config.get("sms_api_key"):
            cmd.extend(["--sms-api-key", str(config["sms_api_key"])])

        if not config.get("non_interactive", True):
            cmd.append("--interactive")

        saved_captcha_ai_settings = self._load_register_captcha_ai_settings_sync()

        captcha_solver = str(
            config.get("captcha_solver")
            or saved_captcha_ai_settings.get("captcha_solver")
            or os.environ.get("XHS_CAPTCHA_SOLVER")
            or self.settings.XHS_CAPTCHA_SOLVER
            or "jshook"
        ).strip().lower()
        captcha_solver_uses_jshook = captcha_solver in {"jshook", "openai", "hybrid"}
        jshook_command = str(
            config.get("jshook_command")
            or saved_captcha_ai_settings.get("jshook_command")
            or os.environ.get("XHS_JSHOOK_COMMAND")
            or self.settings.XHS_JSHOOK_COMMAND
            or default_jshook_command()
            or ""
        ).strip()
        captcha_ai_url = str(
            config.get("captcha_ai_url")
            or saved_captcha_ai_settings.get("captcha_ai_url")
            or os.environ.get("XHS_CAPTCHA_AI_URL")
            or self.settings.XHS_CAPTCHA_AI_URL
            or ""
        ).strip()
        captcha_ai_api_key = str(
            config.get("captcha_ai_api_key")
            or saved_captcha_ai_settings.get("captcha_ai_api_key")
            or os.environ.get("XHS_CAPTCHA_AI_API_KEY")
            or self.settings.XHS_CAPTCHA_AI_API_KEY
            or ""
        ).strip()
        captcha_ai_timeout_seconds = self._config_or_saved_value(
            config,
            saved_captcha_ai_settings,
            "captcha_ai_timeout_seconds",
        )
        if captcha_ai_timeout_seconds in (None, ""):
            captcha_ai_timeout_seconds = os.environ.get("XHS_CAPTCHA_AI_TIMEOUT_SECONDS") or self.settings.XHS_CAPTCHA_AI_TIMEOUT_SECONDS
        try:
            captcha_ai_timeout_float = float(captcha_ai_timeout_seconds or 0)
        except Exception:
            captcha_ai_timeout_float = 0.0
        jshook_timeout_seconds = config.get("jshook_timeout_seconds")
        try:
            jshook_timeout_float = float(jshook_timeout_seconds or 0)
        except Exception:
            jshook_timeout_float = 0.0
        if captcha_ai_timeout_float > 0:
            minimum_jshook_timeout = captcha_ai_timeout_float + 15.0
            if jshook_timeout_float <= 0 or jshook_timeout_float < minimum_jshook_timeout:
                jshook_timeout_float = minimum_jshook_timeout
                await self._log(
                    f"已自动校准 jshook 超时为 {jshook_timeout_float:.0f}s，避免 AI 仍在返回时 jshook 提前退出",
                    level="warning",
                )
        captcha_upstream_base_url = str(
            config.get("captcha_upstream_base_url")
            or saved_captcha_ai_settings.get("captcha_upstream_base_url")
            or os.environ.get("XHS_CAPTCHA_UPSTREAM_BASE_URL")
            or self.settings.XHS_CAPTCHA_UPSTREAM_BASE_URL
            or ""
        ).strip()
        captcha_upstream_api_key = str(
            config.get("captcha_upstream_api_key")
            or saved_captcha_ai_settings.get("captcha_upstream_api_key")
            or os.environ.get("XHS_CAPTCHA_UPSTREAM_API_KEY")
            or self.settings.XHS_CAPTCHA_UPSTREAM_API_KEY
            or ""
        ).strip()
        captcha_upstream_model = str(
            config.get("captcha_upstream_model")
            or saved_captcha_ai_settings.get("captcha_upstream_model")
            or os.environ.get("XHS_CAPTCHA_AI_OPENAI_MODEL")
            or self.settings.XHS_CAPTCHA_AI_OPENAI_MODEL
            or ""
        ).strip()
        captcha_upstream_model_candidates = str(
            config.get("captcha_upstream_model_candidates")
            or saved_captcha_ai_settings.get("captcha_upstream_model_candidates")
            or os.environ.get("XHS_CAPTCHA_AI_OPENAI_MODEL_CANDIDATES")
            or self.settings.XHS_CAPTCHA_AI_OPENAI_MODEL_CANDIDATES
            or ""
        ).strip()
        captcha_upstream_attempts = (
            config.get("captcha_upstream_attempts")
            or saved_captcha_ai_settings.get("captcha_upstream_attempts")
            or os.environ.get("XHS_CAPTCHA_AI_OPENAI_ATTEMPTS")
            or self.settings.XHS_CAPTCHA_AI_OPENAI_ATTEMPTS
        )
        captcha_ai_prefer = (
            bool(config.get("captcha_ai_prefer"))
            or (saved_captcha_ai_settings.get("captcha_ai_prefer") is True)
            or _is_truthy(os.environ.get("XHS_CAPTCHA_AI_PREFER"))
            or _is_truthy(getattr(self.settings, "XHS_CAPTCHA_AI_PREFER", False))
            or captcha_solver in {"openai", "hybrid"}
            or (bool(captcha_ai_url) and captcha_solver == "jshook" and config.get("captcha_ai_prefer") is True)
        )
        if captcha_ai_prefer and not captcha_ai_url:
            captcha_ai_url = self._DEFAULT_LOCAL_CAPTCHA_AI_URL
            await self._log(
                f"未显式提供 captcha_ai_url，自动回落到本地 AI 服务 {captcha_ai_url}",
                level="warning",
            )
        if captcha_solver:
            cmd.extend(["--captcha-solver", captcha_solver])
        if captcha_solver_uses_jshook and not jshook_command:
            raise RuntimeError("验证码自动处理必须提供 jshook_command")
        if jshook_command:
            cmd.extend(["--jshook-command", jshook_command])

        env = os.environ.copy()
        env.setdefault("PYTHONUNBUFFERED", "1")
        env["XHS_CURRENT_CLOUD_NAME"] = cloud_name
        env["MYT_HOST_API_URL"] = str(self.host_api.base_url)
        env["XHS_CAPTCHA_SOLVER"] = captcha_solver or env.get("XHS_CAPTCHA_SOLVER", "jshook")
        if jshook_command:
            env["XHS_JSHOOK_COMMAND"] = jshook_command
        if captcha_ai_prefer:
            env["XHS_CAPTCHA_AI_PREFER"] = "1"
        if captcha_ai_url:
            env["XHS_CAPTCHA_AI_URL"] = captcha_ai_url
        if captcha_ai_api_key:
            env["XHS_CAPTCHA_AI_API_KEY"] = captcha_ai_api_key
        if captcha_ai_timeout_seconds not in (None, ""):
            env["XHS_CAPTCHA_AI_TIMEOUT_SECONDS"] = str(captcha_ai_timeout_seconds)
        if captcha_upstream_base_url:
            env["XHS_CAPTCHA_UPSTREAM_BASE_URL"] = captcha_upstream_base_url
        if captcha_upstream_api_key:
            env["XHS_CAPTCHA_UPSTREAM_API_KEY"] = captcha_upstream_api_key
        if captcha_upstream_model:
            env["XHS_CAPTCHA_AI_OPENAI_MODEL"] = captcha_upstream_model
        if captcha_upstream_model_candidates:
            env["XHS_CAPTCHA_AI_OPENAI_MODEL_CANDIDATES"] = captcha_upstream_model_candidates
        if captcha_upstream_attempts not in (None, ""):
            env["XHS_CAPTCHA_AI_OPENAI_ATTEMPTS"] = str(captcha_upstream_attempts)
        if config.get("pre_sms_flow_retries") not in (None, ""):
            env["XHS_PRE_SMS_FLOW_RETRIES"] = str(config.get("pre_sms_flow_retries"))
        if config.get("captcha_render_timeout_seconds") not in (None, ""):
            env["XHS_CAPTCHA_RENDER_TIMEOUT_SECONDS"] = str(config.get("captcha_render_timeout_seconds"))
        if config.get("captcha_solve_attempts") not in (None, ""):
            env["XHS_CAPTCHA_SOLVE_ATTEMPTS"] = str(config.get("captcha_solve_attempts"))
        if config.get("captcha_blank_recovery_polls") not in (None, ""):
            env["XHS_CAPTCHA_BLANK_RECOVERY_POLLS"] = str(config.get("captcha_blank_recovery_polls"))
        if config.get("sms_page_check_loops") not in (None, ""):
            env["XHS_SMS_PAGE_CHECK_LOOPS"] = str(config.get("sms_page_check_loops"))
        if config.get("sms_final_wait_timeout_seconds") not in (None, ""):
            env["XHS_SMS_FINAL_WAIT_TIMEOUT_SECONDS"] = str(config.get("sms_final_wait_timeout_seconds"))
        if jshook_timeout_float > 0:
            env["XHS_JSHOOK_TIMEOUT_SECONDS"] = str(int(jshook_timeout_float))
        elif config.get("jshook_timeout_seconds") not in (None, ""):
            env["XHS_JSHOOK_TIMEOUT_SECONDS"] = str(config.get("jshook_timeout_seconds"))
        if config.get("captcha_ai_request_attempts") not in (None, ""):
            env["XHS_CAPTCHA_AI_REQUEST_ATTEMPTS"] = str(config.get("captcha_ai_request_attempts"))
        grizzly_candidates = config.get("grizzly_sms_country_candidates") or config.get("grizzlysms_country_candidates")
        if grizzly_candidates is None:
            grizzly_candidates = config.get("sms_country_candidates")
        if isinstance(grizzly_candidates, (list, tuple, set)):
            grizzly_candidate_text = ",".join(str(item).strip() for item in grizzly_candidates if str(item).strip())
        else:
            grizzly_candidate_text = str(grizzly_candidates or "").strip()
        if grizzly_candidate_text:
            env["GRIZZLYSMS_COUNTRY_CANDIDATES"] = grizzly_candidate_text
        else:
            env.pop("GRIZZLYSMS_COUNTRY_CANDIDATES", None)
        sms_provider_for_env = str(config.get("sms_provider") or config.get("sms_platform") or self.settings.XHS_SMS_PROVIDER or "").strip()
        if sms_provider_for_env:
            env["XHS_SMS_PROVIDER"] = sms_provider_for_env
            env["SMS_PROVIDER"] = sms_provider_for_env
        sms_country_for_env = str(config.get("sms_country") or "").strip()
        if sms_country_for_env:
            env["GRIZZLYSMS_COUNTRY"] = sms_country_for_env
        sms_fallbacks = str(config.get("sms_provider_fallbacks") or "").strip()
        if sms_fallbacks:
            env["XHS_SMS_PROVIDER_FALLBACKS"] = sms_fallbacks
        else:
            env.pop("XHS_SMS_PROVIDER_FALLBACKS", None)

        if captcha_ai_prefer and captcha_ai_url:
            ai_bootstrap = await asyncio.to_thread(
                self._ensure_local_captcha_ai_service_sync,
                captcha_ai_url,
                timeout_seconds=float(captcha_ai_timeout_seconds or 15),
            )
            if ai_bootstrap.get("started"):
                await self._log(
                    f"已自动拉起本地 AI 验证码服务: {captcha_ai_url}",
                    level="warning",
                )
            health_payload = ai_bootstrap.get("health") or {}
            if ai_bootstrap.get("checked") and not health_payload.get("configured", False):
                await self._log(
                    "本地 AI 验证码服务未就绪，将继续走 jshook 但可能回退本地识别",
                    level="warning",
                )

        await self._log(
            "开始执行注册脚本 "
            f"{script_path}（接码平台={config.get('sms_provider') or config.get('sms_platform') or self.settings.XHS_SMS_PROVIDER}，"
            f"国家={config.get('sms_country') or '--'}，"
            f"运营商={config.get('sms_operator') or 'any'}）"
        )
        process = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(PROJECT_ROOT),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        result_payload: Optional[Dict[str, Any]] = None
        output_lines: List[str] = []

        async def _pump(stream: Any, level: str) -> None:
            nonlocal result_payload
            while True:
                line = await stream.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip()
                if not text:
                    continue
                output_lines.append(text)
                await self._log(text, level=level)
                if text.startswith(RESULT_PREFIX):
                    try:
                        result_payload = json.loads(text[len(RESULT_PREFIX):])
                    except Exception as exc:
                        await self._log(f"解析 RESULT_JSON 失败: {exc}", level="warning")

        try:
            await asyncio.gather(_pump(process.stdout, "info"), _pump(process.stderr, "warning"))
            returncode = await process.wait()
        except asyncio.CancelledError:
            await self._log("检测到批次已暂停/停止，正在终止注册脚本子进程", level="warning")
            try:
                process.terminate()
                await asyncio.wait_for(process.wait(), timeout=8)
            except Exception:
                process.kill()
                await process.wait()
            raise
        if result_payload is None:
            error = self._infer_script_error_from_output(output_lines, returncode)
            result_payload = {
                "success": returncode == 0,
                "returncode": returncode,
                "output_tail": output_lines[-50:],
            }
            if error:
                result_payload["error"] = error
        result_payload.setdefault("returncode", returncode)
        result_payload.setdefault("success", returncode == 0)
        return result_payload

    async def _run_sync_device_operation_with_result_recovery(
        self,
        target: Dict[str, Any],
        config: Dict[str, Any],
        operation_name: str,
        operation: Callable[[Dict[str, Any], Dict[str, Any]], Any],
    ) -> Any:
        try:
            return await operation(target, config)
        except Exception as exc:
            if not self._is_device_offline_error(exc):
                raise
            await self._log(
                f"{operation_name} 时检测到设备离线，尝试自动重启云机后重试",
                level="warning",
            )
            recovery_config = dict(config)
            recovery_config["device_ready_timeout_seconds"] = max(
                180,
                int(config.get("device_ready_timeout_seconds") or 180),
            )
            recovery_config["device_restart_attempts"] = max(
                1,
                int(config.get("device_restart_attempts") or 1),
            )
            recovery_config["device_ready_stable_checks"] = max(
                3,
                int(config.get("device_ready_stable_checks") or 2),
            )
            recovery_config["device_ready_extra_wait_before_restart_seconds"] = max(
                8,
                int(config.get("device_ready_extra_wait_before_restart_seconds") or 0),
            )
            ready = await self._wait_for_device_ready(
                target,
                recovery_config,
                allow_restart=True,
                require_host_adb=True,
            )
            if not ready.get("success"):
                raise RuntimeError(
                    f"{operation_name} 前恢复设备失败: {ready.get('error') or str(exc)}"
                ) from exc
            await self._log(f"{operation_name} 前设备已恢复，开始重试")
            return await operation(target, config)

    @staticmethod
    def _infer_script_error_from_output(output_lines: List[str], returncode: int) -> str:
        if returncode == 0:
            return ""
        markers = (
            "RuntimeError:",
            "AssertionError:",
            "Traceback (most recent call last):",
            "Error:",
            "Exception:",
        )
        for raw_line in reversed(output_lines[-80:]):
            line = str(raw_line or "").strip()
            if not line:
                continue
            if any(marker in line for marker in markers):
                return line
        if output_lines:
            tail = str(output_lines[-1] or "").strip()
            if tail:
                return f"注册脚本退出码 {returncode}: {tail}"
        return f"注册脚本退出码 {returncode}"

    async def _try_collect_account_after_script(
        self,
        target: Dict[str, Any],
        script_result: Dict[str, Any],
        config: Dict[str, Any],
        *,
        selected_proxy: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        adb_port = target.get("adb_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=adb_port)
        if not host_ip or not adb_port:
            return None

        registration_phone = str(
            script_result.get("registration_phone")
            or script_result.get("sms_phone")
            or ""
        ).strip() or None
        order_id = script_result.get("sms_order_id") or script_result.get("grizzly_order_id")
        sms_code = script_result.get("sms_code")
        country = script_result.get("sms_country") or script_result.get("country")
        service = script_result.get("sms_provider") or script_result.get("service")
        product = script_result.get("product") or "redbook"
        collect_attempts = max(1, int(config.get("account_collect_attempts", 6) or 6))
        collect_retry_delay_seconds = max(
            0.0,
            float(config.get("account_collect_retry_delay_seconds", 10.0) or 10.0),
        )

        def _collect() -> Dict[str, Any]:
            project_root = str(PROJECT_ROOT)
            if project_root not in sys.path:
                sys.path.insert(0, project_root)
            from xiaohongshu_account_tracker import collect_and_store_account_record
            from xiaohongshu_mobile_common import connect_device

            d, _ = connect_device(host_ip, str(adb_port))
            return collect_and_store_account_record(
                d=d,
                cloud_ip=host_ip,
                adb_port=str(adb_port),
                registration_phone=registration_phone,
                order_id=order_id,
                sms_code=sms_code,
                country=country,
                service=service,
                product=product,
                script_name="xhs_registration_pipeline.py",
                sync_backend=bool(registration_phone),
                proxy_ip=self._clean_text((selected_proxy or {}).get("ip")),
                proxy_region=self._resolve_proxy_display_region(selected_proxy or {}),
                proxy_city=self._resolve_proxy_display_city(selected_proxy or {}),
                previous_proxy_ip=self._clean_text((selected_proxy or {}).get("previous_proxy_ip")),
                proxy_order_id=(selected_proxy or {}).get("order_id"),
                profile_collect_attempts=int(config.get("profile_collect_attempts", 6) or 6),
                profile_collect_retry_delay_seconds=float(
                    config.get("profile_collect_retry_delay_seconds", 10.0) or 10.0
                ),
                expected_xhs_user_id=str(script_result.get("xhs_user_id") or "").strip() or None,
                allow_partial_profile=bool(registration_phone or script_result.get("xhs_user_id")),
            )

        last_result: Optional[Dict[str, Any]] = None
        for attempt in range(1, collect_attempts + 1):
            try:
                result = await asyncio.to_thread(_collect)
            except Exception as exc:
                await self._log(
                    f"脚本结束后兜底采集账号失败({attempt}/{collect_attempts}): {exc}",
                    level="warning",
                )
                result = None

            if result:
                last_result = result
                record = dict(result.get("record") or {})
                nickname = str(record.get("nickname") or "").strip()
                xhs_user_id = str(record.get("xhs_user_id") or "").strip()
                if xhs_user_id and nickname:
                    await self._log(
                        f"脚本结束后兜底采集到账号: 昵称={nickname} 小红书号={xhs_user_id}",
                        level="warning",
                    )
                    return result
                await self._log(
                    f"脚本结束后第{attempt}次采集信息仍不完整: 昵称={nickname or '--'} 小红书号={xhs_user_id or '--'}",
                    level="warning",
                )

            if attempt < collect_attempts:
                await self._log(
                    f"等待 {collect_retry_delay_seconds:.1f}s 后重试账号采集（{attempt + 1}/{collect_attempts}）",
                    level="warning",
                )
                await asyncio.sleep(collect_retry_delay_seconds)

        await self._log("脚本结束后兜底采集未发现已登录小红书账号", level="warning")
        return last_result

    async def _persist_post_register_profile_record(
        self,
        *,
        target: Dict[str, Any],
        script_result: Dict[str, Any],
        profile_result: Optional[Dict[str, Any]],
        selected_proxy: Optional[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        if not isinstance(profile_result, dict) or not bool(profile_result.get("success")):
            return None

        adb_port = target.get("adb_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=adb_port)
        if not host_ip or not adb_port:
            return None

        updated_profile = (
            dict(profile_result.get("updated_profile") or {})
            or dict(profile_result.get("persisted_profile") or {})
            or dict(profile_result.get("final_profile") or {})
        )
        final_nickname = str(
            updated_profile.get("nickname")
            or profile_result.get("nickname")
            or script_result.get("nickname")
            or ""
        ).strip()
        final_xhs_user_id = str(
            updated_profile.get("xhs_user_id")
            or script_result.get("xhs_user_id")
            or ""
        ).strip()
        registration_phone = str(
            script_result.get("registration_phone")
            or script_result.get("sms_phone")
            or ""
        ).strip()
        if not any((registration_phone, final_xhs_user_id, final_nickname)):
            return None

        project_root = str(PROJECT_ROOT)
        if project_root not in sys.path:
            sys.path.insert(0, project_root)
        from xiaohongshu_account_tracker import persist_account_record

        record: Dict[str, Any] = {
            "collected_at": datetime.now(timezone.utc).isoformat(),
            "script_name": "xhs_registration_pipeline.py",
            "cloud_ip": host_ip,
            "proxy_ip": self._clean_text((selected_proxy or {}).get("ip")),
            "proxy_region": self._resolve_proxy_display_region(selected_proxy or {}),
            "proxy_city": self._resolve_proxy_display_city(selected_proxy or {}),
            "previous_proxy_ip": self._clean_text((selected_proxy or {}).get("previous_proxy_ip")),
            "proxy_order_id": (selected_proxy or {}).get("order_id"),
            "adb_port": str(adb_port),
            "device_addr": f"{host_ip}:{adb_port}",
            "registration_phone": registration_phone or None,
            "sms_phone": registration_phone or None,
            "xhs_user_id": final_xhs_user_id or None,
            "nickname": final_nickname or None,
            "public_notes_count": updated_profile.get("public_notes_count") or script_result.get("public_notes_count") or 0,
            "grizzly_order_id": script_result.get("sms_order_id") or script_result.get("grizzly_order_id") or script_result.get("order_id"),
            "sms_code": script_result.get("sms_code"),
            "country": script_result.get("sms_country") or script_result.get("country"),
            "service": script_result.get("sms_provider") or script_result.get("service"),
            "product": script_result.get("product") or "redbook",
            "profile_source": "post_register_profile",
            "observation_source": "post_register_profile",
        }
        avatar_path = str(profile_result.get("avatar_path") or "").strip()
        if avatar_path:
            record["avatar_local_path"] = avatar_path

        sync_result = await asyncio.to_thread(
            persist_account_record,
            record,
            bool(registration_phone),
        )
        stored_record = dict(sync_result.get("record") or record)
        stored_nickname = str(stored_record.get("nickname") or final_nickname or "").strip()
        stored_xhs_user_id = str(stored_record.get("xhs_user_id") or final_xhs_user_id or "").strip()

        if stored_nickname:
            script_result["nickname"] = stored_nickname
            profile_result["nickname"] = stored_nickname
            updated_profile["nickname"] = stored_nickname
        if stored_xhs_user_id:
            script_result["xhs_user_id"] = stored_xhs_user_id
            updated_profile["xhs_user_id"] = stored_xhs_user_id
        if updated_profile:
            profile_result["updated_profile"] = updated_profile

        for key in (
            "backend_synced",
            "backend_account_id",
            "backend_device_id",
            "backend_device_name",
            "backend_error",
        ):
            if key in stored_record:
                script_result[key] = stored_record.get(key)

        script_result["account_report"] = {
            "csv_path": sync_result.get("csv_path"),
            "jsonl_path": sync_result.get("jsonl_path"),
            "summary_path": sync_result.get("summary_path"),
        }
        profile_result["account_record_sync"] = {
            "nickname": stored_nickname or None,
            "xhs_user_id": stored_xhs_user_id or None,
            "backend_synced": bool(sync_result.get("backend_synced")),
            "backend_account_id": sync_result.get("backend_account_id"),
            "backend_device_id": sync_result.get("backend_device_id"),
            "backend_device_name": sync_result.get("backend_device_name"),
            "backend_error": sync_result.get("backend_error"),
            "csv_path": sync_result.get("csv_path"),
            "jsonl_path": sync_result.get("jsonl_path"),
            "summary_path": sync_result.get("summary_path"),
        }
        await self._log(
            f"资料更新后已回写账号记录: 昵称={stored_nickname or '--'} 小红书号={stored_xhs_user_id or '--'}"
        )
        return sync_result

    async def _run_xhs_post_stage_preflight(
        self,
        target: Dict[str, Any],
        *,
        stage_name: str,
        require_home_network: bool = False,
        stop_proxy_on_network_issue: bool = True,
    ) -> Dict[str, Any]:
        adb_port = target.get("adb_port")
        api_port = target.get("api_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=adb_port or api_port)
        if not host_ip or not adb_port:
            raise RuntimeError(f"{stage_name} preflight 缺少 host_ip/adb_port")

        environment_result = await self._run_new_device_environment_gate(
            target,
            {"new_device_environment_settle_seconds": 0},
            reason=f"{stage_name} preflight",
        )
        runtime_proxy_result = await self._stop_runtime_proxy_for_xhs_stage(
            target,
            stage_name=stage_name,
        )

        from xiaohongshu_mobile_common import (
            connect_device,
            go_to_home,
            has_network_issue_xml,
            start_xiaohongshu,
        )

        def _inspect_surface() -> Dict[str, Any]:
            d, _ = connect_device(host_ip, str(adb_port))
            start_xiaohongshu(d, force_restart=False)
            time.sleep(1.5)
            if require_home_network:
                surface_ready = go_to_home(d)
            else:
                surface_ready = True
            xml_text = d.dump_hierarchy()
            return {
                "surface_ready": bool(surface_ready),
                "network_issue": bool(has_network_issue_xml(xml_text)),
                "xml_preview": str(xml_text[:240]),
                "activity": str((d.app_current() or {}).get("activity") or ""),
            }

        result = await asyncio.to_thread(_inspect_surface)
        if require_home_network and result.get("network_issue") and stop_proxy_on_network_issue and api_port:
            await self._log(f"{stage_name} preflight 检测到网络异常，复查并停用残留 runtime proxy", level="warning")
            runtime_proxy_result = await self._stop_runtime_proxy_for_xhs_stage(
                target,
                stage_name=stage_name,
            )
            result = await asyncio.to_thread(_inspect_surface)
        result["proxy_status"] = runtime_proxy_result
        result["environment"] = environment_result
        if not result.get("surface_ready"):
            raise RuntimeError(f"{stage_name} preflight 未恢复到可导航前台")
        if require_home_network and result.get("network_issue"):
            raise RuntimeError(f"{stage_name} preflight 检测到网络异常提示")
        return result

    @staticmethod
    def _runtime_proxy_payload_enabled(status_payload: Dict[str, Any]) -> bool:
        data = status_payload.get("data") if isinstance(status_payload, dict) else {}
        if not isinstance(data, dict):
            data = {}
        for candidate in (data.get("status"), status_payload.get("status")):
            try:
                if int(candidate) in {1, 2}:
                    return True
            except Exception:
                continue
        return any(str(data.get(field) or "").strip() for field in ("addr", "ip", "proxy", "proxyUrl", "endpoint"))

    async def _stop_runtime_proxy_for_xhs_stage(
        self,
        target: Dict[str, Any],
        *,
        stage_name: str,
    ) -> Dict[str, Any]:
        api_port = target.get("api_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=api_port)
        if not host_ip or not api_port:
            return {"success": True, "skipped": True, "reason": "missing_api_port"}

        client = MoyuntengV3Client(str(host_ip), int(api_port), timeout=20)
        try:
            before = await asyncio.to_thread(client.query_proxy_status)
            result: Dict[str, Any] = {
                "success": True,
                "before": before,
                "stopped": False,
            }
            if self._runtime_proxy_payload_enabled(before):
                await self._log(
                    f"{stage_name} preflight 检测到设备内 runtime proxy 已开启，先停用，避免 TUN/Fake-DNS 进入小红书窗口",
                    level="warning",
                )
                result["stop_result"] = await asyncio.to_thread(client.stop_proxy)
                result["stopped"] = True
                await asyncio.sleep(2.0)
            after = await asyncio.to_thread(client.query_proxy_status)
            result["after"] = after
            if self._runtime_proxy_payload_enabled(after):
                result["success"] = False
                result["reason"] = "runtime_proxy_still_enabled"
                raise RuntimeError(f"{stage_name} preflight runtime proxy 未能关闭，停止继续操作")
            return result
        finally:
            client.close()

    @staticmethod
    def _normalize_publish_sequence(value: Any) -> list[str]:
        if value in (None, ""):
            return []
        if isinstance(value, (list, tuple, set)):
            return [str(item) for item in value if str(item or "").strip()]
        return [str(value)]

    def _build_post_register_artifact_dir(self, suffix: str) -> Path:
        if self._log_file_path is not None:
            base = self._log_file_path.parent / f"{self._log_file_path.stem}_{suffix}"
        else:
            base = PROJECT_ROOT / "run-logs" / suffix / datetime.now().strftime("%Y%m%d_%H%M%S")
        base.mkdir(parents=True, exist_ok=True)
        return base

    @staticmethod
    def _resolve_post_register_backup_payload(config: Dict[str, Any]) -> Dict[str, Any]:
        payload = dict(config.get("post_register_backup") or {})
        field_aliases = {
            "backup_output_dir": "output_dir",
            "backup_profile": "profile",
            "backup_include_external": "include_external",
            "backup_strict_clone": "strict_clone",
            "backup_strict_clone_auto_fallback": "strict_clone_auto_fallback",
            "backup_stop_app": "stop_app",
            "backup_no_restart_app": "no_restart_app",
            "backup_fail_pipeline_on_error": "fail_pipeline_on_error",
        }
        for source_key, target_key in field_aliases.items():
            if source_key in config and target_key not in payload:
                payload[target_key] = config.get(source_key)

        payload["enabled"] = True
        payload.setdefault("output_dir", str(REGISTER_BACKUP_ARCHIVE_DIR))
        payload.setdefault("strict_clone_auto_fallback", True)
        payload["fail_pipeline_on_error"] = True
        return payload

    @staticmethod
    def _post_register_backup_checkpoint_matches(
        stage_data: Dict[str, Any],
        payload: Dict[str, Any],
        profile_result: Optional[Dict[str, Any]] = None,
    ) -> bool:
        if not bool(stage_data.get("success")):
            return False

        archive_local_path = str(stage_data.get("archive_local_path") or "").strip()
        manifest_local_path = str(stage_data.get("manifest_local_path") or "").strip()
        if not archive_local_path or not manifest_local_path:
            return False

        archive_path = Path(archive_local_path).expanduser()
        manifest_path = Path(manifest_local_path).expanduser()
        if not archive_path.exists() or not archive_path.is_file():
            return False
        if not manifest_path.exists() or not manifest_path.is_file():
            return False

        output_dir_value = str(payload.get("output_dir") or str(REGISTER_BACKUP_ARCHIVE_DIR)).strip()
        output_dir = Path(output_dir_value).expanduser()
        if not output_dir.is_absolute():
            output_dir = PROJECT_ROOT / output_dir
        try:
            expected_parent = output_dir.resolve()
            actual_parent = archive_path.resolve().parent
        except Exception:
            return False
        if actual_parent != expected_parent:
            return False

        # 新固定流程要求“注册收口备份”发生在资料尝试之后。
        # 资料成功：备份最终资料态；资料失败：也备份保账号，但严禁发布。
        # 旧的注册后立即备份 checkpoint 不能复用，否则会漏掉资料尝试状态。
        if profile_result is not None:
            if not bool(stage_data.get("after_profile_update")):
                return False
            # 只有资料成功时才要求指纹完全一致；资料失败后的备份是“保账号”兜底，
            # 不要因为错误文案/临时头像路径变化导致重复备份浪费时间。
            if bool((profile_result or {}).get("success")):
                expected_fingerprint = str(
                    (profile_result or {}).get("profile_fingerprint")
                    or XHSRegistrationPipeline._profile_result_fingerprint(profile_result)
                    or ""
                ).strip()
                actual_fingerprint = str(stage_data.get("profile_fingerprint") or "").strip()
                if expected_fingerprint and actual_fingerprint and expected_fingerprint != actual_fingerprint:
                    return False

        return True

    @staticmethod
    def _profile_result_fingerprint(profile_result: Optional[Dict[str, Any]]) -> str:
        """Stable small fingerprint for tying a backup checkpoint to a profile update result."""
        if not isinstance(profile_result, dict):
            return ""
        profile = (
            dict(profile_result.get("persisted_profile") or {})
            or dict(profile_result.get("updated_profile") or {})
            or dict(profile_result.get("final_profile") or {})
        )
        basis = {
            "nickname": str(
                profile_result.get("nickname")
                or profile.get("nickname")
                or profile_result.get("nickname_target")
                or ""
            ).strip(),
            "xhs_user_id": str(profile.get("xhs_user_id") or profile.get("red_id") or "").strip(),
            "avatar_path": str(profile_result.get("avatar_path") or "").strip(),
            "remote_album_dir": str(profile_result.get("remote_album_dir") or "").strip(),
            "skip_avatar": bool(profile_result.get("skip_avatar", False)),
            "skip_nickname": bool(profile_result.get("skip_nickname", False)),
        }
        if not any(str(value) for value in basis.values()):
            return ""
        return hashlib.sha256(
            json.dumps(basis, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()[:16]

    @staticmethod
    def _expected_registered_xhs_user_id(
        *,
        script_result: Optional[Dict[str, Any]] = None,
        profile_result: Optional[Dict[str, Any]] = None,
    ) -> str:
        """Best known red id for strict post-register backup/account consistency checks."""
        sources: List[Any] = []
        if isinstance(script_result, dict):
            sources.append(script_result.get("xhs_user_id"))
            sources.append(script_result.get("red_id"))
        if isinstance(profile_result, dict):
            for key in ("persisted_profile", "updated_profile", "final_profile"):
                value = profile_result.get(key)
                if isinstance(value, dict):
                    sources.append(value.get("xhs_user_id"))
                    sources.append(value.get("red_id"))
            sources.append(profile_result.get("xhs_user_id"))
            sources.append(profile_result.get("red_id"))

        for value in sources:
            text = str(value or "").strip()
            if re.fullmatch(r"\d{8,20}", text):
                return text
        return ""

    async def _run_post_register_backup_if_enabled(
        self,
        target: Dict[str, Any],
        config: Dict[str, Any],
        profile_result: Optional[Dict[str, Any]] = None,
        script_result: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        payload = self._resolve_post_register_backup_payload(config)
        if not bool(payload.get("enabled")):
            return None

        fail_pipeline_on_error = bool(payload.get("fail_pipeline_on_error", False))
        cloud_name = str(((target.get("cloud") or {}).get("name") or target.get("device_name") or "")).strip()
        if not cloud_name:
            message = "资料后备份缺少云机名，无法继续"
            await self._log(message, level="warning")
            if fail_pipeline_on_error:
                raise RuntimeError(message)
            return {"success": False, "error": message}

        output_dir_value = str(payload.get("output_dir") or str(REGISTER_BACKUP_ARCHIVE_DIR)).strip()
        output_dir = Path(output_dir_value).expanduser()
        if not output_dir.is_absolute():
            output_dir = PROJECT_ROOT / output_dir
        output_dir.mkdir(parents=True, exist_ok=True)

        profile = str(payload.get("profile") or DEFAULT_BACKUP_PROFILE).strip() or DEFAULT_BACKUP_PROFILE
        include_external = bool(payload.get("include_external", DEFAULT_INCLUDE_EXTERNAL))
        stop_app = bool(payload.get("stop_app", True))
        no_restart_app = bool(payload.get("no_restart_app", True))
        strict_clone = bool(payload.get("strict_clone", True))
        strict_clone_auto_fallback = bool(payload.get("strict_clone_auto_fallback", True))

        profile_success = bool((profile_result or {}).get("success")) if profile_result is not None else True
        await self._stage(86, "资料尝试完成，开始备份小红书数据")
        if profile_success:
            await self._log(f"资料更新成功后备份小红书数据: {cloud_name}")
        else:
            await self._log(f"资料更新未成功，仍先备份保账号: {cloud_name}", level="warning")

        try:
            runtime = await asyncio.to_thread(
                XHSAppBackupRestoreService.resolve_cloud_runtime,
                str(self.host_api.base_url),
                cloud_name,
            )
            strict_clone_fallback_reason = ""
            strict_clone_fallback_used = False
            try:
                backup_result = await asyncio.to_thread(
                    XHSAppBackupRestoreService.backup_xhs_app_data,
                    runtime,
                    output_dir=output_dir,
                    profile=profile,
                    include_external=include_external,
                    stop_app=stop_app,
                    restart_app=not no_restart_app,
                    strict_clone=strict_clone,
                )
            except Exception as backup_exc:  # noqa: BLE001
                backup_error_text = str(backup_exc)
                can_fallback_strict_clone = (
                    strict_clone
                    and strict_clone_auto_fallback
                    and "严格同构恢复字段不完整" in backup_error_text
                )
                if not can_fallback_strict_clone:
                    raise
                strict_clone_fallback_used = True
                strict_clone_fallback_reason = backup_error_text
                await self._log(
                    "严格同构备份字段不完整，自动降级为账号数据备份保号；"
                    f"原因: {backup_error_text}",
                    level="warning",
                )
                backup_result = await asyncio.to_thread(
                    XHSAppBackupRestoreService.backup_xhs_app_data,
                    runtime,
                    output_dir=output_dir,
                    profile=profile,
                    include_external=include_external,
                    stop_app=stop_app,
                    restart_app=not no_restart_app,
                    strict_clone=False,
                )
            account_summary = dict(backup_result.get("xhs_account_summary") or {})
            result = {
                "success": True,
                "cloud_name": cloud_name,
                "profile": backup_result.get("profile") or profile,
                "include_external": bool(backup_result.get("include_external", include_external)),
                "strict_clone": bool(backup_result.get("strict_clone_requested", strict_clone)),
                "archive_local_path": backup_result.get("archive_local_path"),
                "archive_name": backup_result.get("archive_name"),
                "archive_size_bytes": backup_result.get("archive_size_bytes"),
                "archive_sha256": backup_result.get("archive_sha256"),
                "manifest_local_path": backup_result.get("manifest_local_path"),
                "output_dir": str(output_dir),
                "owner_red_id": backup_result.get("owner_red_id") or account_summary.get("owner_red_id"),
                "owner_user_id": backup_result.get("owner_user_id") or account_summary.get("owner_user_id"),
                "owner_name": backup_result.get("owner_name") or account_summary.get("owner_name"),
                "account_display": backup_result.get("account_display") or account_summary.get("display_name"),
                "warnings": list(backup_result.get("warnings") or []),
                "duration_seconds": backup_result.get("duration_seconds"),
                "after_profile_update": profile_result is not None,
                "profile_success_before_backup": profile_success,
                "profile_fingerprint": self._profile_result_fingerprint(profile_result),
                "profile_nickname": str((profile_result or {}).get("nickname") or "").strip(),
                "profile_avatar_path": str((profile_result or {}).get("avatar_path") or "").strip(),
                "strict_clone_auto_fallback": strict_clone_fallback_used,
                "strict_clone_fallback_reason": strict_clone_fallback_reason,
            }
            expected_red_id = self._expected_registered_xhs_user_id(
                script_result=script_result,
                profile_result=profile_result,
            )
            actual_red_id = str(result.get("owner_red_id") or "").strip()
            if expected_red_id:
                result["expected_owner_red_id"] = expected_red_id
            if expected_red_id and actual_red_id and actual_red_id != expected_red_id:
                raise RuntimeError(
                    "注册收口备份账号不一致，已拒绝作为有效备份："
                    f"注册采集={expected_red_id} 备份识别={actual_red_id} "
                    f"归档={result.get('archive_name') or result.get('archive_local_path')}"
                )
            archive_local_path = Path(str(result.get("archive_local_path") or "")).expanduser()
            manifest_local_path = Path(str(result.get("manifest_local_path") or "")).expanduser()
            if not archive_local_path.exists() or not archive_local_path.is_file():
                raise RuntimeError(f"资料后备份未生成归档文件: {archive_local_path}")
            if not manifest_local_path.exists() or not manifest_local_path.is_file():
                raise RuntimeError(f"资料后备份未生成 manifest 文件: {manifest_local_path}")
            if archive_local_path.resolve().parent != output_dir.resolve():
                raise RuntimeError(
                    f"资料后备份目录不符合要求: expected={output_dir.resolve()} actual={archive_local_path.resolve().parent}"
                )
            await self._log(f"注册收口备份完成: {result.get('archive_name') or result.get('archive_local_path')}")
            await self._stage(87, "注册收口备份完成")
            return result
        except Exception as exc:  # noqa: BLE001
            message = f"资料后小红书数据备份失败: {exc}"
            await self._log(message, level="error" if fail_pipeline_on_error else "warning")
            failure = {
                "success": False,
                "cloud_name": cloud_name,
                "error": message,
                "output_dir": str(output_dir),
                "profile": profile,
                "include_external": include_external,
                "strict_clone": strict_clone,
                "strict_clone_auto_fallback": strict_clone_auto_fallback,
                "after_profile_update": profile_result is not None,
                "profile_success_before_backup": bool((profile_result or {}).get("success")) if profile_result is not None else True,
                "profile_fingerprint": self._profile_result_fingerprint(profile_result),
            }
            if fail_pipeline_on_error:
                raise RuntimeError(message) from exc
            return failure

    @staticmethod
    def _resolve_post_register_profile_payload(config: Dict[str, Any]) -> Dict[str, Any]:
        payload = dict(config.get("post_register_profile") or {})
        if config.get("post_register_profile_enabled") is not None:
            payload.setdefault("enabled", bool(config.get("post_register_profile_enabled")))

        field_aliases = {
            "profile_nickname": "nickname",
            "profile_avatar": "avatar_path",
            "profile_gender": "gender",
            "profile_age_range": "age_range",
            "profile_keyword_text": "keyword_text",
            "profile_remote_album_dir": "remote_album_dir",
            "profile_skip_avatar": "skip_avatar",
            "profile_skip_nickname": "skip_nickname",
            "profile_fail_pipeline_on_error": "fail_pipeline_on_error",
            "profile_wait_after_register_seconds": "wait_after_register_seconds",
        }
        for source_key, target_key in field_aliases.items():
            if source_key in config and target_key not in payload:
                payload[target_key] = config.get(source_key)

        if "enabled" not in payload:
            payload["enabled"] = any(
                payload.get(key)
                for key in ("nickname", "avatar_path", "gender", "age_range", "keyword_text")
            )
        return payload

    @staticmethod
    def _resolve_post_register_profile_timeout_seconds(
        payload: Dict[str, Any],
        config: Dict[str, Any],
    ) -> float:
        raw_timeout = (
            payload.get("timeout_seconds")
            or payload.get("profile_timeout_seconds")
            or 200.0
        )
        try:
            timeout_seconds = float(raw_timeout)
        except Exception:
            timeout_seconds = 200.0
        minimum_seconds = 60.0
        return min(200.0, max(minimum_seconds, timeout_seconds))

    @staticmethod
    def _resolve_post_register_persona_timeout_seconds(
        payload: Dict[str, Any],
        profile_timeout_seconds: float,
    ) -> float:
        raw_timeout = (
            payload.get("persona_timeout_seconds")
            or payload.get("profile_persona_timeout_seconds")
            or 8.0
        )
        try:
            timeout_seconds = float(raw_timeout)
        except Exception:
            timeout_seconds = 8.0
        remaining_guard = max(5.0, float(profile_timeout_seconds or 200.0) - 120.0)
        return min(45.0, remaining_guard, max(5.0, timeout_seconds))

    @staticmethod
    def _profile_checkpoint_matches(stage_data: Dict[str, Any], payload: Dict[str, Any]) -> bool:
        if not stage_data:
            return False
        requested_nickname = str(payload.get("nickname") or "").strip()
        requested_avatar = str(payload.get("avatar_path") or "").strip()
        if requested_nickname and requested_nickname != str(stage_data.get("nickname") or "").strip():
            return False
        if requested_avatar and requested_avatar != str(stage_data.get("avatar_path") or "").strip():
            return False
        if bool(payload.get("skip_avatar", False)) != bool(stage_data.get("skip_avatar", False)):
            return False
        if bool(payload.get("skip_nickname", False)) != bool(stage_data.get("skip_nickname", False)):
            return False
        return True

    async def _run_post_register_profile_if_enabled(
        self,
        target: Dict[str, Any],
        config: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        payload = self._resolve_post_register_profile_payload(config)
        if not bool(payload.get("enabled")):
            return None

        fail_pipeline_on_error = bool(payload.get("fail_pipeline_on_error", False))
        adb_port = target.get("adb_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=adb_port)
        if not host_ip or not adb_port:
            message = "资料更新缺少 host_ip/adb_port，无法继续"
            await self._log(message, level="warning")
            if fail_pipeline_on_error:
                raise RuntimeError(message)
            return {"success": False, "error": message}

        skip_avatar = bool(payload.get("skip_avatar", False))
        skip_nickname = bool(payload.get("skip_nickname", False))
        if skip_avatar and skip_nickname:
            message = "资料更新不能同时 skip_avatar 和 skip_nickname"
            await self._log(message, level="warning")
            if fail_pipeline_on_error:
                raise RuntimeError(message)
            return {"success": False, "error": message}

        wait_seconds = max(0.0, float(payload.get("wait_after_register_seconds", 2.0) or 0.0))
        if wait_seconds > 0:
            await self._log(f"注册成功后等待 {wait_seconds:.1f}s，再开始更新资料")
            await asyncio.sleep(wait_seconds)

        await self._stage(78, "注册成功，开始更新昵称和头像")

        artifact_dir = self._build_post_register_artifact_dir("post_register_profile")
        nickname = str(payload.get("nickname") or "").strip()
        avatar_path_value = str(payload.get("avatar_path") or "").strip()
        generated_avatar_meta: Optional[Dict[str, Any]] = None
        preflight_result: Optional[Dict[str, Any]] = None

        try:
            profile_timeout_seconds = self._resolve_post_register_profile_timeout_seconds(payload, config)
            if not nickname or (not avatar_path_value and not skip_avatar):
                from app.services.xhs_nickname_generator import XHSNicknameGenerator
                from app.services.xhs_persona_service import XHSPersonaService

                gender = str(payload.get("gender") or "female").strip()
                age_range = str(payload.get("age_range") or "25-28").strip()
                keyword_text = str(payload.get("keyword_text") or "家居,园林,苏州,豪宅").strip()
                avatar_key = str(payload.get("avatar_key") or "").strip()
                exclude_avatar_keys = [avatar_key] if avatar_key else []
                await self._log(
                    f"生成人设资料: gender={gender or '-'} age_range={age_range or '-'} keyword_text={keyword_text or '-'}"
                )
                persona_timeout_seconds = self._resolve_post_register_persona_timeout_seconds(
                    payload,
                    profile_timeout_seconds,
                )
                if not nickname and not avatar_path_value and not skip_avatar:
                    persona_dir = artifact_dir / "persona"
                    try:
                        persona = await asyncio.wait_for(
                            asyncio.to_thread(
                                XHSPersonaService.generate_one_asset,
                                persona_dir,
                                gender=gender,
                                age_range=age_range,
                                keyword_text=keyword_text,
                                exclude_avatar_keys=exclude_avatar_keys,
                                allow_remote_fetch=False,
                            ),
                            timeout=persona_timeout_seconds,
                        )
                    except (asyncio.TimeoutError, Exception) as persona_exc:
                        await self._log(
                            "人设资料生成未在快速预算内完成，改用本地头像池快速兜底: "
                            f"{persona_exc}",
                            level="warning",
                        )
                        persona = await asyncio.to_thread(
                            XHSPersonaService.generate_one_asset,
                            persona_dir,
                            gender=gender,
                            age_range=age_range,
                            keyword_text=keyword_text,
                            exclude_avatar_keys=exclude_avatar_keys,
                            remember_history=False,
                            allow_history_reuse=True,
                            allow_remote_fetch=False,
                        )
                        persona["fast_fallback_used"] = True
                    nickname = str(persona.get("nickname") or "").strip()
                    avatar_path = Path(persona["avatar_path"])
                    avatar_path_value = str(avatar_path)
                    generated_avatar_meta = dict(persona.get("avatar_candidate") or {})
                    if persona.get("fast_fallback_used"):
                        generated_avatar_meta["fast_fallback_used"] = True
                elif not nickname:
                    try:
                        nickname = (
                            await asyncio.wait_for(
                                asyncio.to_thread(
                                    XHSNicknameGenerator.generate_batch,
                                    count=1,
                                    mode="fragmented",
                                    gender=gender,
                                    age_range=age_range,
                                    keyword_text=keyword_text,
                                ),
                                timeout=persona_timeout_seconds,
                            )
                        )[0]
                    except (asyncio.TimeoutError, Exception) as nickname_exc:
                        await self._log(
                            "昵称生成未在快速预算内完成，改用无历史锁快速昵称: "
                            f"{nickname_exc}",
                            level="warning",
                        )
                        nickname = (
                            await asyncio.to_thread(
                                XHSNicknameGenerator.generate_batch,
                                count=1,
                                mode="fragmented",
                                gender=gender,
                                age_range=age_range,
                                keyword_text=keyword_text,
                                remember_history=False,
                            )
                        )[0]
                elif not avatar_path_value and not skip_avatar:
                    persona_dir = artifact_dir / "persona"
                    try:
                        persona = await asyncio.wait_for(
                            asyncio.to_thread(
                                XHSPersonaService.generate_avatar_asset,
                                persona_dir,
                                gender=gender,
                                age_range=age_range,
                                exclude_avatar_keys=exclude_avatar_keys,
                                allow_remote_fetch=False,
                            ),
                            timeout=persona_timeout_seconds,
                        )
                    except (asyncio.TimeoutError, Exception) as avatar_exc:
                        await self._log(
                            "头像生成未在快速预算内完成，改用本地头像池快速兜底: "
                            f"{avatar_exc}",
                            level="warning",
                        )
                        persona = await asyncio.to_thread(
                            XHSPersonaService.generate_avatar_asset,
                            persona_dir,
                            gender=gender,
                            age_range=age_range,
                            exclude_avatar_keys=exclude_avatar_keys,
                            remember_history=False,
                            allow_history_reuse=True,
                            allow_remote_fetch=False,
                        )
                        persona["fast_fallback_used"] = True
                    avatar_path = Path(persona["avatar_path"])
                    avatar_path_value = str(avatar_path)
                    generated_avatar_meta = dict(persona.get("avatar_candidate") or {})
                    if persona.get("fast_fallback_used"):
                        generated_avatar_meta["fast_fallback_used"] = True

                if nickname or avatar_path_value:
                    await self._log(
                        "人设资料准备完成: "
                        f"nickname={nickname or '-'} avatar={Path(avatar_path_value).name if avatar_path_value else '-'}"
                    )

            if not nickname and not skip_nickname:
                raise RuntimeError("资料更新缺少昵称")
            if not avatar_path_value and not skip_avatar:
                raise RuntimeError("资料更新缺少头像图片")

            avatar_path = Path(avatar_path_value).expanduser().resolve() if avatar_path_value else None
            if avatar_path is not None and not avatar_path.exists():
                artifact_avatar_path = str((payload.get("avatar_artifact_path") or "")).strip()
                if artifact_avatar_path:
                    fallback_avatar = Path(artifact_avatar_path).expanduser().resolve()
                    if fallback_avatar.exists():
                        avatar_path = fallback_avatar
                        avatar_path_value = str(fallback_avatar)
                if avatar_path is not None and not avatar_path.exists():
                    pool_avatar_path = str((payload.get("avatar_pool_path") or "")).strip()
                    if pool_avatar_path:
                        fallback_avatar = Path(pool_avatar_path).expanduser().resolve()
                        if fallback_avatar.exists():
                            avatar_path = fallback_avatar
                            avatar_path_value = str(fallback_avatar)
                if avatar_path is not None and not avatar_path.exists():
                    raise FileNotFoundError(f"头像文件不存在: {avatar_path}")

            from xiaohongshu_mobile_common import (
                close_share_new_avatar_prompt,
                connect_device,
                extract_profile_summary,
                start_xiaohongshu,
            )

            ready_config = dict(config)
            ready_config["device_ready_timeout_seconds"] = min(
                max(int(float(profile_timeout_seconds)) - 10, 30),
                110,
            )
            ready_config["device_ready_check_interval_seconds"] = 1.0
            ready_config["device_ready_stable_checks"] = 1
            ready_config["device_restart_attempts"] = 0
            ready_result = await self._wait_for_device_ready(
                target,
                ready_config,
                allow_restart=False,
                require_host_adb=True,
            )
            if not ready_result.get("success"):
                raise RuntimeError(f"资料更新前设备未 ready: {ready_result.get('error') or ready_result}")

            expected_nickname_variants = [nickname]
            try:
                from app.services.xhs_nickname_generator import XHSNicknameGenerator

                sanitized_nickname = XHSNicknameGenerator.sanitize_for_xhs_profile(
                    nickname,
                    keep_digits=True,
                )
                if sanitized_nickname and sanitized_nickname not in expected_nickname_variants:
                    expected_nickname_variants.append(sanitized_nickname)
            except Exception:
                pass

            def _profile_matches_expected(profile: Dict[str, Any]) -> bool:
                profile_nickname = str(profile.get("nickname") or "").strip()
                xhs_user_id = str(profile.get("xhs_user_id") or "").strip()
                if not xhs_user_id:
                    return False
                if not skip_nickname and profile_nickname not in expected_nickname_variants:
                    return False
                if not skip_avatar:
                    avatar_desc = str(profile.get("avatar_desc") or "").strip()
                    if not avatar_desc.startswith("头像,"):
                        return False
                return True

            def _collect_profile_with_retry(attempts: int = 5, delay_seconds: float = 5.0) -> Dict[str, Any]:
                last_error: Optional[str] = None
                from xiaohongshu_mobile_common import handle_system_dialogs
                for index in range(1, attempts + 1):
                    try:
                        d, _ = connect_device(host_ip, str(adb_port))
                        start_xiaohongshu(d, force_restart=False)
                        for _ in range(4):
                            try:
                                handle_system_dialogs(d, timeout=1.8)
                            except Exception:
                                pass
                            try:
                                xml_text = d.dump_hierarchy()
                            except Exception:
                                xml_text = ''
                            if any(marker in xml_text for marker in ["快来分享你的新头像", "让更多小伙伴关注你", "去发布"]):
                                with contextlib.suppress(Exception):
                                    close_share_new_avatar_prompt(d, timeout=1.5)
                            time.sleep(0.8)
                        profile = extract_profile_summary(d)
                        profile_nickname = str(profile.get("nickname") or "").strip()
                        xhs_user_id = str(profile.get("xhs_user_id") or "").strip()
                        if profile_nickname and xhs_user_id:
                            return profile
                        last_error = f"资料不完整 nickname={profile_nickname!r} xhs_user_id={xhs_user_id!r}"
                    except Exception as exc:
                        last_error = str(exc)
                    if index < attempts:
                        time.sleep(delay_seconds)
                raise RuntimeError(last_error or "账号资料采集失败")

            def _relaunch_xhs() -> None:
                d, _ = connect_device(host_ip, str(adb_port))
                start_xiaohongshu(d, force_restart=False)
                time.sleep(2.0)

            preflight_result = {
                "skipped": True,
                "reason": "precheck_disabled",
            }
            initial_profile = {"status": "skipped", "reason": "precheck_disabled"}
            if bool(payload.get("precheck_existing_profile", False)):
                try:
                    initial_profile = await asyncio.to_thread(_collect_profile_with_retry, 1, 0.0)
                    if _profile_matches_expected(initial_profile):
                        ready_nickname = str(initial_profile.get("nickname") or nickname).strip()
                        await self._log(
                            f"进入资料阶段时资料已满足验收，跳过重复编辑: 昵称={ready_nickname}"
                        )
                        result = {
                            "success": True,
                            "nickname": ready_nickname,
                            "avatar_path": str(avatar_path) if avatar_path is not None else "",
                            "initial_profile": initial_profile,
                            "updated_profile": dict(initial_profile),
                            "persisted_profile": dict(initial_profile),
                            "remote_album_dir": str(payload.get("remote_album_dir") or "/sdcard/DCIM/CodexProfile"),
                            "skip_avatar": skip_avatar,
                            "skip_nickname": skip_nickname,
                            "generated_avatar": generated_avatar_meta,
                            "artifact_dir": str(artifact_dir),
                            "preflight": {
                                "skipped": False,
                                "reason": "already_profile_ready",
                            },
                        }
                        await self._stage(84, "昵称和头像更新完成")
                        return result
                except Exception as exc:
                    initial_profile = {"status": "skipped", "reason": f"precheck_failed: {exc}"}

            update_profile_result = await self._run_update_profile_script(
                cloud_ip=host_ip,
                adb_port=str(adb_port),
                nickname=nickname,
                avatar_path=avatar_path,
                remote_album_dir=str(payload.get("remote_album_dir") or "/sdcard/DCIM/CodexProfile"),
                skip_avatar=skip_avatar,
                skip_nickname=skip_nickname,
                avatar_artifact_path=str(avatar_path) if avatar_path is not None else "",
                avatar_retry_attempts=max(1, int(payload.get("avatar_retry_attempts") or 2)),
                full_retry_attempts=max(1, int(payload.get("full_retry_attempts") or 1)),
                profile_timeout_seconds=profile_timeout_seconds,
            )
            applied_nickname = str(update_profile_result.get("nickname_applied") or "").strip()
            if applied_nickname and applied_nickname not in expected_nickname_variants:
                expected_nickname_variants.append(applied_nickname)
            updated_profile = (
                dict(update_profile_result.get("persisted_profile") or {})
                or dict(update_profile_result.get("final_profile") or {})
            )
            if not bool(update_profile_result.get("success")):
                if bool(update_profile_result.get("account_banned")):
                    raise RuntimeError(str(update_profile_result.get("error") or "账号封禁：页面明确提示封禁/违规限制，需要重新完整流程"))
                if not updated_profile:
                    raise RuntimeError(str(update_profile_result.get("error") or "资料更新脚本返回失败"))
            if not updated_profile:
                updated_profile = await asyncio.to_thread(_collect_profile_with_retry)

            if not _profile_matches_expected(updated_profile):
                await self._log(
                    "资料校验首轮未完全命中，等待 6 秒后重启小红书再复核一次",
                    level="warning",
                )
                await asyncio.to_thread(time.sleep, 6.0)
                await asyncio.to_thread(_relaunch_xhs)
                updated_profile = await asyncio.to_thread(_collect_profile_with_retry, 3, 6.0)

            if not _profile_matches_expected(updated_profile):
                raise RuntimeError(
                    f"资料校验失败，预期昵称={nickname} 实际昵称={str(updated_profile.get('nickname') or '').strip()}"
                )

            result = {
                "success": True,
                "nickname": nickname,
                "avatar_path": str(avatar_path) if avatar_path is not None else "",
                "initial_profile": initial_profile,
                "updated_profile": updated_profile,
                "remote_album_dir": str(payload.get("remote_album_dir") or "/sdcard/DCIM/CodexProfile"),
                "skip_avatar": skip_avatar,
                "skip_nickname": skip_nickname,
                "generated_avatar": generated_avatar_meta,
                "artifact_dir": str(artifact_dir),
                "preflight": preflight_result,
                "update_profile_run": update_profile_result,
            }
            await self._stage(84, "昵称和头像更新完成")
            await self._log(f"资料更新成功，昵称: {nickname}")
            return result
        except Exception as exc:
            message = f"资料更新失败: {exc}"
            await self._log(message, level="warning" if not fail_pipeline_on_error else "error")
            error_text = str(exc)
            failure = {
                "success": False,
                "error": error_text,
                "nickname": nickname,
                "avatar_path": avatar_path_value,
                "artifact_dir": str(artifact_dir),
                "generated_avatar": generated_avatar_meta,
                "preflight": preflight_result,
            }
            if "账号封禁" in error_text:
                failure["account_banned"] = True
                failure["error_type"] = "account_banned_prompt"
            elif "账号风控" in error_text or "安全保护已启动" in error_text:
                failure["account_risk_prompt"] = True
                failure["error_type"] = "account_risk_prompt"
            if fail_pipeline_on_error:
                raise RuntimeError(message) from exc
            return failure

    async def _run_update_profile_script(
        self,
        *,
        cloud_ip: str,
        adb_port: str,
        nickname: str,
        avatar_path: Optional[Path],
        remote_album_dir: str,
        skip_avatar: bool,
        skip_nickname: bool,
        avatar_artifact_path: str = "",
        avatar_retry_attempts: int = 2,
        full_retry_attempts: int = 1,
        profile_timeout_seconds: float = 200.0,
    ) -> Dict[str, Any]:
        cmd = [
            sys.executable,
            str(PROFILE_UPDATE_SCRIPT_PATH),
            "--device-ip",
            str(cloud_ip),
            "--adb-port",
            str(adb_port),
            "--remote-album-dir",
            str(remote_album_dir),
        ]
        if skip_avatar:
            cmd.append("--skip-avatar")
        if skip_nickname:
            cmd.append("--skip-nickname")
        if not skip_nickname:
            cmd.extend(["--nickname", str(nickname)])
        if not skip_avatar:
            cmd.extend(["--avatar", str((avatar_path or Path("")).expanduser().resolve())])
        if avatar_artifact_path:
            cmd.extend(["--avatar-artifact-path", str(Path(avatar_artifact_path).expanduser().resolve())])
        cmd.extend(["--avatar-retry-attempts", str(max(1, int(avatar_retry_attempts)))])
        cmd.extend(["--full-retry-attempts", str(max(1, int(full_retry_attempts)))])

        await self._log(f"开始执行资料更新脚本 {PROFILE_UPDATE_SCRIPT_PATH}")
        env = os.environ.copy()
        env.setdefault("PYTHONUNBUFFERED", "1")
        edit_budget_seconds = max(45, min(200, int(float(profile_timeout_seconds or 200))))
        env["XHS_PROFILE_EDIT_BUDGET_SECONDS"] = str(edit_budget_seconds)
        process = await asyncio.create_subprocess_exec(
            *cmd,
            cwd=str(PROJECT_ROOT),
            env=env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        result_payload: Optional[Dict[str, Any]] = None
        output_lines: List[str] = []

        def _remember_profile_update_context(payload: Dict[str, Any]) -> None:
            self._last_profile_update_context = {
                "nickname": nickname,
                "avatar_path": str((avatar_path or Path("")).expanduser().resolve()) if avatar_path else "",
                "skip_avatar": skip_avatar,
                "skip_nickname": skip_nickname,
                "result_payload": dict(payload),
                "output_tail": output_lines[-80:],
                "profile_steps": {
                    "nickname_saved": any("昵称修改成功" in str(line) for line in output_lines),
                    "avatar_uploaded": any("头像已上传到" in str(line) for line in output_lines),
                    "avatar_saved": any("头像修改成功" in str(line) for line in output_lines),
                },
            }

        async def _pump(stream: Any, level: str) -> None:
            nonlocal result_payload
            while True:
                line = await stream.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip()
                if not text:
                    continue
                output_lines.append(text)
                await self._log(text, level=level)
                if text.startswith(RESULT_PREFIX):
                    try:
                        result_payload = json.loads(text[len(RESULT_PREFIX):])
                    except Exception as exc:
                        await self._log(f"解析资料更新 RESULT_JSON 失败: {exc}", level="warning")

        try:
            await asyncio.gather(_pump(process.stdout, "info"), _pump(process.stderr, "warning"))
            returncode = await process.wait()
        except asyncio.CancelledError:
            await self._log("资料更新阶段被取消，正在终止资料脚本子进程", level="warning")
            try:
                process.terminate()
                await asyncio.wait_for(process.wait(), timeout=8)
            except Exception:
                process.kill()
                await process.wait()
            cancelled_payload = dict(result_payload or {})
            cancelled_payload.setdefault("success", False)
            cancelled_payload.setdefault("returncode", -2)
            cancelled_payload.setdefault("error", "资料更新脚本被外层超时取消")
            cancelled_payload.setdefault("output_tail", output_lines[-80:])
            _remember_profile_update_context(cancelled_payload)
            raise

        if result_payload is None:
            result_payload = {
                "success": returncode == 0,
                "returncode": returncode,
                "output_tail": output_lines[-80:],
            }
            if returncode != 0:
                result_payload["error"] = self._infer_script_error_from_output(output_lines, returncode)
        result_payload.setdefault("returncode", returncode)
        result_payload.setdefault("success", returncode == 0)
        _remember_profile_update_context(result_payload)
        return result_payload

    @staticmethod
    def _profile_script_success_from_partial_result(
        result_payload: Optional[Dict[str, Any]],
        output_lines: List[str],
    ) -> Optional[Dict[str, Any]]:
        if isinstance(result_payload, dict) and bool(result_payload.get("success")):
            recovered = dict(result_payload)
            recovered["recovered_from_script_result"] = True
            return recovered

        nickname_saved = any("昵称修改成功" in str(line) for line in output_lines)
        avatar_uploaded = any("头像已上传到" in str(line) for line in output_lines)
        avatar_saved = any("头像修改成功" in str(line) for line in output_lines)
        if nickname_saved and avatar_uploaded and avatar_saved:
            return {
                "success": True,
                "profile_steps_confirmed": True,
                "recovered_from_partial_output": True,
            }
        return None

    def _collect_profile_snapshot_after_timeout(
        self,
        target: Dict[str, Any],
        payload: Dict[str, Any],
        script_result: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        last_context = dict(getattr(self, "_last_profile_update_context", {}) or {})
        context_result = last_context.get("result_payload")
        recovered = self._profile_script_success_from_partial_result(
            context_result if isinstance(context_result, dict) else None,
            list(last_context.get("output_tail") or []),
        )
        if recovered and bool(recovered.get("recovered_from_script_result")):
            recovered_profile = (
                dict(recovered.get("persisted_profile") or {})
                or dict(recovered.get("updated_profile") or {})
                or dict(recovered.get("final_profile") or {})
            )
            expected_xhs_user_id = self._expected_registered_xhs_user_id(
                script_result=script_result,
            )
            actual_xhs_user_id = self._expected_registered_xhs_user_id(
                profile_result=recovered,
            )
            if actual_xhs_user_id and (not expected_xhs_user_id or expected_xhs_user_id == actual_xhs_user_id):
                recovered.setdefault("nickname", str(recovered_profile.get("nickname") or last_context.get("nickname") or "").strip())
                if recovered_profile:
                    recovered.setdefault("updated_profile", dict(recovered_profile))
                    recovered.setdefault("persisted_profile", dict(recovered_profile))
                recovered["recovered_after_timeout"] = True
                return recovered

        host_ip = self._resolve_target_host_ip(target, preferred_port=target.get("adb_port"))
        adb_port = target.get("adb_port")
        if not host_ip or not adb_port:
            return None

        from xiaohongshu_mobile_common import (
            close_share_new_avatar_prompt,
            connect_device,
            extract_profile_summary,
            start_xiaohongshu,
        )

        expected_nickname = str(payload.get("nickname") or last_context.get("nickname") or "").strip()
        skip_nickname = bool(payload.get("skip_nickname", False))
        skip_avatar = bool(payload.get("skip_avatar", False))

        d, _ = connect_device(host_ip, str(adb_port))
        start_xiaohongshu(d, force_restart=False)
        time.sleep(2.0)
        try:
            close_share_new_avatar_prompt(d, timeout=2.0)
        except Exception:
            pass
        profile = extract_profile_summary(d)
        nickname_ok = True if skip_nickname else (
            str(profile.get("nickname") or "").strip() == expected_nickname
        )
        expected_xhs_user_id = self._expected_registered_xhs_user_id(
            script_result=script_result,
        )
        actual_xhs_user_id = str(profile.get("xhs_user_id") or "").strip()
        xhs_user_id_ok = bool(actual_xhs_user_id) and (
            not expected_xhs_user_id or actual_xhs_user_id == expected_xhs_user_id
        )
        avatar_ok = True if skip_avatar else bool(str(profile.get("avatar_desc") or "").strip().startswith("头像,"))
        if recovered and bool(recovered.get("profile_steps_confirmed")) and nickname_ok and xhs_user_id_ok and avatar_ok:
            recovered.update(
                {
                    "nickname": str(profile.get("nickname") or "").strip(),
                    "updated_profile": dict(profile),
                    "persisted_profile": dict(profile),
                    "recovered_after_timeout": True,
                    "profile_snapshot_verified": True,
                }
            )
            return recovered
        if nickname_ok and xhs_user_id_ok and avatar_ok:
            return {
                "success": True,
                "nickname": str(profile.get("nickname") or "").strip(),
                "updated_profile": dict(profile),
                "persisted_profile": dict(profile),
                "recovered_after_timeout": True,
                "profile_snapshot_verified": True,
            }
        return None

    @staticmethod
    def _resolve_post_register_publish_payload(config: Dict[str, Any]) -> Dict[str, Any]:
        payload = dict(config.get("post_register_publish") or {})
        if config.get("post_register_publish_enabled") is not None:
            payload.setdefault("enabled", bool(config.get("post_register_publish_enabled")))

        field_aliases = {
            "publish_mode": "mode",
            "publish_title": "title",
            "publish_body": "body",
            "publish_topics": "topics",
            "publish_images": "images",
            "publish_cover_image": "cover_image",
            "publish_timeout_seconds": "timeout_seconds",
            "publish_remote_album_dir": "remote_album_dir",
            "publish_album_name": "album_name",
            "publish_fail_pipeline_on_error": "fail_pipeline_on_error",
            "publish_wait_after_register_seconds": "wait_after_register_seconds",
        }
        for source_key, target_key in field_aliases.items():
            if source_key in config and target_key not in payload:
                payload[target_key] = config.get(source_key)

        payload.setdefault("remote_album_dir", DEFAULT_PUBLISH_REMOTE_ALBUM_DIR)
        payload.setdefault("album_name", DEFAULT_PUBLISH_ALBUM_NAME)
        title = str(payload.get("title") or "").strip()
        body = str(payload.get("body") or "").replace("\r\n", "\n").strip()
        if title and body:
            lines = body.split("\n")
            while lines and not lines[0].strip():
                lines.pop(0)
            while lines and lines[0].strip() == title:
                lines.pop(0)
                while lines and not lines[0].strip():
                    lines.pop(0)
            payload["body"] = "\n".join(lines).strip()
        if "enabled" not in payload:
            payload["enabled"] = any(
                payload.get(key)
                for key in ("title", "body", "topics", "images", "cover_image")
            )
        return payload

    @staticmethod
    def _normalize_nurture_target_users(value: Any) -> List[str]:
        users: List[str] = []
        raw_values: List[Any]
        if value is None:
            raw_values = []
        elif isinstance(value, (list, tuple, set)):
            raw_values = list(value)
        else:
            raw_values = re.split(r"[\n,，]+", str(value))
        for item in raw_values:
            text = str(item or "").strip()
            if text and text not in users:
                users.append(text)
        return users

    @staticmethod
    def _normalize_nurture_note_title_keywords(value: Any) -> List[str]:
        items: List[str] = []
        raw_values: List[Any]
        if value is None:
            raw_values = []
        elif isinstance(value, (list, tuple, set)):
            raw_values = list(value)
        else:
            raw_values = re.split(r"[\n,，]+", str(value))
        for item in raw_values:
            text = str(item or "").strip()
            if text and text not in items:
                items.append(text)
        return items

    @staticmethod
    def _normalize_nurture_browse_entry_mode(value: Any) -> str:
        normalized = str(value or "").strip().lower()
        if normalized in {"home_feed", "homefeed", "home", "feed", "homepage", "首页", "信息流"}:
            return "home_feed"
        return "search"

    @staticmethod
    def _normalize_nurture_execution_strategy(value: Any) -> str:
        normalized = str(value or "").strip().lower()
        if normalized in {
            "mixed_first_session",
            "mixed",
            "hybrid",
            "recommended",
            "first_session",
            "first_nurture",
            "首轮混合",
            "混合",
        }:
            return "mixed_first_session"
        return "single"

    @staticmethod
    def _normalize_nurture_targeted_task_limit(value: Any) -> Optional[int]:
        if value in (None, "", []):
            return None
        try:
            normalized = int(value)
        except Exception:
            return None
        return max(0, min(normalized, 10))

    @staticmethod
    def _normalize_nurture_random_search_keywords(value: Any) -> List[str]:
        return XHSRegistrationPipeline._normalize_nurture_note_title_keywords(value)

    @staticmethod
    def _normalize_nurture_ratio_from_percent(
        value: Any,
        *,
        default_percent: Optional[float] = None,
    ) -> Optional[float]:
        if value in (None, "", []):
            if default_percent is None:
                return None
            value = default_percent
        try:
            normalized = float(value)
        except Exception:
            if default_percent is None:
                return None
            normalized = float(default_percent)
        normalized = max(0.0, min(normalized, 100.0))
        return normalized / 100.0

    @staticmethod
    def _nurture_probability_passes(value: Any, *, default_percent: float = 100.0) -> bool:
        ratio = XHSRegistrationPipeline._normalize_nurture_ratio_from_percent(
            value,
            default_percent=default_percent,
        )
        ratio = 1.0 if ratio is None else max(0.0, min(float(ratio), 1.0))
        if ratio >= 1.0:
            return True
        if ratio <= 0.0:
            return False
        return random.random() < ratio

    @staticmethod
    def _normalize_nurture_search_tasks(value: Any) -> List[Dict[str, Any]]:
        raw_items: List[Any]
        if value is None:
            raw_items = []
        elif isinstance(value, dict):
            raw_items = [value]
        elif isinstance(value, (list, tuple, set)):
            raw_items = list(value)
        else:
            raw_items = []

        tasks: List[Dict[str, Any]] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            keyword = str(raw.get("keyword") or raw.get("search_keyword") or "").strip()
            target_users = XHSRegistrationPipeline._normalize_nurture_target_users(
                raw.get("target_users") or raw.get("target_user")
            )
            note_title_keywords = XHSRegistrationPipeline._normalize_nurture_note_title_keywords(
                raw.get("note_title_keywords") or raw.get("note_titles") or raw.get("title_keywords")
            )
            target_note_specs = [
                dict(item)
                for item in (raw.get("target_note_specs") or ())
                if isinstance(item, dict)
            ]
            if not keyword:
                continue
            tasks.append(
                {
                    "keyword": keyword,
                    "target_users": target_users,
                    "note_title_keywords": note_title_keywords,
                    "target_note_specs": target_note_specs,
                }
            )
        return tasks

    @staticmethod
    def _resolve_post_register_nurture_payload(config: Dict[str, Any]) -> Dict[str, Any]:
        payload = dict(config.get("post_register_nurture") or {})
        if config.get("post_register_nurture_enabled") is not None:
            payload.setdefault("enabled", bool(config.get("post_register_nurture_enabled")))

        field_aliases = {
            "nurture_keyword": "keyword",
            "nurture_target_user": "target_user",
            "nurture_target_users": "target_users",
            "nurture_duration_minutes": "duration_minutes",
            "nurture_target_notes_per_user": "target_notes_per_user",
            "nurture_search_max_scrolls": "search_max_scrolls",
            "nurture_min_dwell_seconds": "min_dwell_seconds",
            "nurture_max_dwell_seconds": "max_dwell_seconds",
            "nurture_min_note_swipes": "min_note_swipes",
            "nurture_max_note_swipes": "max_note_swipes",
            "nurture_max_iterations": "max_iterations",
            "nurture_iteration_gap_seconds": "iteration_gap_seconds",
            "nurture_max_consecutive_failures": "max_consecutive_failures",
            "nurture_like": "like",
            "nurture_collect": "collect",
            "nurture_follow_author": "follow_author",
            "nurture_fast_action_confirm": "fast_action_confirm",
            "nurture_browse_only": "browse_only",
            "nurture_browse_entry_mode": "browse_entry_mode",
            "nurture_execution_strategy": "execution_strategy",
            "nurture_targeted_task_limit": "targeted_task_limit",
            "nurture_random_search_keywords": "random_search_keywords",
            "nurture_random_search_keyword_text": "random_search_keyword_text",
            "nurture_mixed_targeted_ratio_percent": "mixed_targeted_ratio_percent",
            "nurture_mixed_home_feed_ratio_percent": "mixed_home_feed_ratio_percent",
            "nurture_random_search_switch_probability_percent": "random_search_switch_probability_percent",
            "nurture_comment_pool": "comment_pool",
            "nurture_comment_pool_text": "comment_pool_text",
            "nurture_max_comments": "max_comments",
            "nurture_target_note_urls": "target_note_urls",
            "nurture_target_notes_text": "target_notes_text",
            "nurture_target_note_specs": "target_note_specs",
            "nurture_target_note_source": "target_note_source",
            "nurture_comment_generation_mode": "comment_generation_mode",
            "nurture_comment_style": "comment_style",
            "nurture_interaction_randomized": "interaction_randomized",
            "nurture_like_probability_percent": "like_probability_percent",
            "nurture_collect_probability_percent": "collect_probability_percent",
            "nurture_comment_probability_percent": "comment_probability_percent",
            "nurture_follow_probability_percent": "follow_probability_percent",
            "nurture_fail_pipeline_on_error": "fail_pipeline_on_error",
            "nurture_wait_after_profile_seconds": "wait_after_profile_seconds",
        }
        for source_key, target_key in field_aliases.items():
            if source_key in config and target_key not in payload:
                payload[target_key] = config.get(source_key)

        search_tasks = XHSRegistrationPipeline._normalize_nurture_search_tasks(
            payload.get("search_tasks") or payload.get("tasks")
        )
        target_users = XHSRegistrationPipeline._normalize_nurture_target_users(
            payload.get("target_users") or payload.get("target_user")
        )
        note_title_keywords = XHSRegistrationPipeline._normalize_nurture_note_title_keywords(
            payload.get("note_title_keywords") or payload.get("note_titles")
        )
        random_search_keywords = XHSRegistrationPipeline._normalize_nurture_random_search_keywords(
            payload.get("random_search_keywords")
            or payload.get("random_search_keyword_text")
            or payload.get("random_keywords")
        )
        comment_pool = XHSRegistrationPipeline._normalize_nurture_note_title_keywords(
            payload.get("comment_pool") or payload.get("comment_pool_text") or payload.get("comments")
        )
        if target_users:
            payload["target_users"] = target_users
        else:
            payload.pop("target_users", None)
        if note_title_keywords:
            payload["note_title_keywords"] = note_title_keywords
        else:
            payload.pop("note_title_keywords", None)
        if random_search_keywords:
            payload["random_search_keywords"] = random_search_keywords
        else:
            payload.pop("random_search_keywords", None)
        if comment_pool:
            payload["comment_pool"] = comment_pool
        else:
            payload.pop("comment_pool", None)
        payload["browse_entry_mode"] = XHSRegistrationPipeline._normalize_nurture_browse_entry_mode(
            payload.get("browse_entry_mode")
        )
        payload["execution_strategy"] = XHSRegistrationPipeline._normalize_nurture_execution_strategy(
            payload.get("execution_strategy")
        )
        targeted_task_limit = XHSRegistrationPipeline._normalize_nurture_targeted_task_limit(
            payload.get("targeted_task_limit")
        )
        if targeted_task_limit is not None:
            payload["targeted_task_limit"] = targeted_task_limit
        else:
            payload.pop("targeted_task_limit", None)
        payload["fast_action_confirm"] = bool(payload.get("fast_action_confirm", True))
        if bool(payload.get("browse_only", False)):
            payload["follow_author"] = False
        if bool(payload.get("browse_only", False)) and payload.get("browse_entry_mode") == "home_feed":
            payload["like"] = False
            payload["collect"] = False
            payload.pop("comment_pool", None)
            payload["max_comments"] = None
        elif bool(payload.get("interaction_randomized", False)):
            payload["like"] = bool(payload.get("like", True)) and XHSRegistrationPipeline._nurture_probability_passes(
                payload.get("like_probability_percent"),
                default_percent=82.0,
            )
            payload["collect"] = bool(payload.get("collect", True)) and XHSRegistrationPipeline._nurture_probability_passes(
                payload.get("collect_probability_percent"),
                default_percent=36.0,
            )
            payload["follow_author"] = bool(payload.get("follow_author", True)) and XHSRegistrationPipeline._nurture_probability_passes(
                payload.get("follow_probability_percent"),
                default_percent=18.0,
            )
            if not XHSRegistrationPipeline._nurture_probability_passes(
                payload.get("comment_probability_percent"),
                default_percent=45.0,
            ):
                payload["comment_pool"] = []
                payload["max_comments"] = 0

        if not search_tasks:
            keyword = str(payload.get("keyword") or "").strip()
            if keyword:
                search_tasks = [
                    {
                        "keyword": keyword,
                        "target_users": target_users,
                        "note_title_keywords": note_title_keywords,
                    }
                ]
        if (
            not search_tasks
            and random_search_keywords
            and payload.get("browse_entry_mode") != "home_feed"
        ):
            search_tasks = [
                {
                    "keyword": keyword,
                    "target_users": [],
                    "note_title_keywords": [],
                }
                for keyword in random_search_keywords
            ]
        if search_tasks:
            payload["search_tasks"] = search_tasks
        else:
            payload.pop("search_tasks", None)

        if "enabled" not in payload:
            payload["enabled"] = bool(search_tasks) or payload.get("execution_strategy") == "mixed_first_session"
        return payload

    @staticmethod
    def _build_post_register_nurture_requested_payload(
        payload: Dict[str, Any],
        *,
        preflight: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        search_tasks = XHSRegistrationPipeline._normalize_nurture_search_tasks(payload.get("search_tasks"))
        random_search_keywords = XHSRegistrationPipeline._normalize_nurture_random_search_keywords(
            payload.get("random_search_keywords")
        )
        browse_entry_mode = XHSRegistrationPipeline._normalize_nurture_browse_entry_mode(
            payload.get("browse_entry_mode")
        )
        execution_strategy = XHSRegistrationPipeline._normalize_nurture_execution_strategy(
            payload.get("execution_strategy")
        )
        home_feed_mode = bool(payload.get("browse_only", False)) and browse_entry_mode == "home_feed"
        has_target_note_specs = any(
            bool(item.get("target_note_specs")) for item in search_tasks
        )
        if not search_tasks and random_search_keywords and not home_feed_mode:
            search_tasks = [
                {
                    "keyword": keyword,
                    "target_users": [],
                    "note_title_keywords": [],
                }
                for keyword in random_search_keywords
            ]
        requested_payload: Dict[str, Any] = {
            "execution_strategy": execution_strategy,
            "targeted_task_limit": XHSRegistrationPipeline._normalize_nurture_targeted_task_limit(
                payload.get("targeted_task_limit")
            ),
            "search_tasks": search_tasks,
            "random_search_keywords": random_search_keywords,
            "duration_minutes": max(float(payload.get("duration_minutes") or 20.0), 0.1),
            "target_notes_per_user": max(int(payload.get("target_notes_per_user") or 1), 1),
            "search_max_scrolls": max(int(payload.get("search_max_scrolls") or 18), 0),
            "min_dwell_seconds": max(float(payload.get("min_dwell_seconds") or 5.0), 1.0),
            "max_dwell_seconds": max(
                float(payload.get("max_dwell_seconds") or 12.0),
                max(float(payload.get("min_dwell_seconds") or 5.0), 1.0),
            ),
            "min_note_swipes": max(int(payload.get("min_note_swipes") or 1), 0),
            "max_note_swipes": max(
                int(payload.get("max_note_swipes") or 4),
                max(int(payload.get("min_note_swipes") or 1), 0),
            ),
            "max_iterations": max(int(payload.get("max_iterations") or 5), 1),
            "iteration_gap_seconds": max(float(payload.get("iteration_gap_seconds") or 8.0), 1.0),
            "max_consecutive_failures": max(int(payload.get("max_consecutive_failures") or 0), 0),
            "like": False if home_feed_mode else bool(payload.get("like", True)),
            "collect": False if home_feed_mode else bool(payload.get("collect", True)),
            "follow_author": False if home_feed_mode or bool(payload.get("browse_only", False)) else bool(payload.get("follow_author", True)),
            "fast_action_confirm": bool(payload.get("fast_action_confirm", True)),
            "browse_only": bool(payload.get("browse_only", False) or home_feed_mode),
            "browse_entry_mode": browse_entry_mode,
            "mixed_targeted_ratio_percent": (
                round(
                    (
                        XHSRegistrationPipeline._normalize_nurture_ratio_from_percent(
                            payload.get("mixed_targeted_ratio_percent")
                        ) or 0.0
                    ) * 100.0,
                    2,
                )
                if payload.get("mixed_targeted_ratio_percent") not in (None, "", [])
                else None
            ),
            "mixed_home_feed_ratio_percent": (
                round(
                    (
                        XHSRegistrationPipeline._normalize_nurture_ratio_from_percent(
                            payload.get("mixed_home_feed_ratio_percent")
                        ) or 0.0
                    ) * 100.0,
                    2,
                )
                if payload.get("mixed_home_feed_ratio_percent") not in (None, "", [])
                else None
            ),
            "random_search_switch_probability_percent": round(
                (
                    XHSRegistrationPipeline._normalize_nurture_ratio_from_percent(
                        payload.get("random_search_switch_probability_percent"),
                        default_percent=75.0,
                    ) or 0.75
                ) * 100.0,
                2,
            ),
            "comment_pool": [] if home_feed_mode else XHSRegistrationPipeline._normalize_nurture_note_title_keywords(
                payload.get("comment_pool")
            ),
            "max_comments": (
                max(int(payload.get("max_comments") or 0), 0)
                if payload.get("max_comments") not in (None, "")
                else None
            ) if not home_feed_mode else None,
        }
        if preflight is not None:
            requested_payload["preflight"] = preflight
        return requested_payload

    @staticmethod
    def _build_post_register_nurture_stage_payloads(payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        execution_strategy = XHSRegistrationPipeline._normalize_nurture_execution_strategy(
            payload.get("execution_strategy")
        )
        if execution_strategy != "mixed_first_session":
            return [
                {
                    "stage_key": "single",
                    "stage_label": "单段养号",
                    "payload": dict(payload),
                }
            ]
        return [
            {
                "stage_key": "mixed_first_session",
                "stage_label": "首轮混合养号",
                "payload": dict(payload),
            }
        ]

    @staticmethod
    def _build_post_register_nurture_stage_options(
        payload: Dict[str, Any],
    ) -> Tuple[XHSNurtureOptions, Dict[str, Any]]:
        search_tasks = XHSRegistrationPipeline._normalize_nurture_search_tasks(payload.get("search_tasks"))
        random_search_keywords = XHSRegistrationPipeline._normalize_nurture_random_search_keywords(
            payload.get("random_search_keywords")
        )
        browse_entry_mode = XHSRegistrationPipeline._normalize_nurture_browse_entry_mode(payload.get("browse_entry_mode"))
        home_feed_mode = bool(payload.get("browse_only", False)) and browse_entry_mode == "home_feed"
        if not search_tasks and random_search_keywords and not home_feed_mode:
            search_tasks = [
                {
                    "keyword": keyword,
                    "target_users": [],
                    "note_title_keywords": [],
                }
                for keyword in random_search_keywords
            ]
        first_task = search_tasks[0] if search_tasks else {}
        min_dwell_seconds = max(
            float(payload.get("min_dwell_seconds") or 5.0),
            4.0 if has_target_note_specs else 1.0,
        )
        max_dwell_seconds = max(
            float(payload.get("max_dwell_seconds") or 12.0),
            min_dwell_seconds,
        )
        options = XHSNurtureOptions(
            keyword=str(first_task.get("keyword") or "").strip(),
            target_users=tuple(first_task.get("target_users") or []),
            search_tasks=tuple(
                XHSNurtureSearchTask(
                    keyword=str(item.get("keyword") or "").strip(),
                    target_users=tuple(item.get("target_users") or []),
                    note_title_keywords=tuple(item.get("note_title_keywords") or []),
                    target_note_specs=tuple(item.get("target_note_specs") or ()),
                )
                for item in search_tasks
            ),
            random_search_keywords=tuple(random_search_keywords),
            execution_strategy=XHSRegistrationPipeline._normalize_nurture_execution_strategy(
                payload.get("execution_strategy")
            ),
            targeted_task_limit=XHSRegistrationPipeline._normalize_nurture_targeted_task_limit(
                payload.get("targeted_task_limit")
            ),
            browse_entry_mode=browse_entry_mode,
            duration_minutes=max(float(payload.get("duration_minutes") or 20.0), 0.1),
            mixed_targeted_ratio=XHSRegistrationPipeline._normalize_nurture_ratio_from_percent(
                payload.get("mixed_targeted_ratio_percent")
            ),
            mixed_home_feed_ratio=XHSRegistrationPipeline._normalize_nurture_ratio_from_percent(
                payload.get("mixed_home_feed_ratio_percent")
            ),
            random_search_switch_probability=(
                XHSRegistrationPipeline._normalize_nurture_ratio_from_percent(
                    payload.get("random_search_switch_probability_percent"),
                    default_percent=75.0,
                ) or 0.75
            ),
            target_notes_per_user=max(int(payload.get("target_notes_per_user") or 1), 1),
            search_max_scrolls=max(int(payload.get("search_max_scrolls") or 18), 0),
            min_dwell_seconds=min_dwell_seconds,
            max_dwell_seconds=max_dwell_seconds,
            min_note_swipes=max(int(payload.get("min_note_swipes") or 1), 0),
            max_note_swipes=max(
                int(payload.get("max_note_swipes") or 4),
                max(int(payload.get("min_note_swipes") or 1), 0),
            ),
            max_iterations=max(int(payload.get("max_iterations") or 5), 1),
            iteration_gap_seconds=max(float(payload.get("iteration_gap_seconds") or 8.0), 1.0),
            max_consecutive_failures=max(int(payload.get("max_consecutive_failures") or 0), 0),
            like=False if home_feed_mode else bool(payload.get("like", True)),
            collect=False if home_feed_mode else bool(payload.get("collect", True)),
            follow_author=False if home_feed_mode or bool(payload.get("browse_only", False)) else bool(payload.get("follow_author", True)),
            fast_action_confirm=bool(payload.get("fast_action_confirm", True)),
            browse_only=bool(payload.get("browse_only", False) or home_feed_mode),
            comment_pool=tuple(
                [] if home_feed_mode else XHSRegistrationPipeline._normalize_nurture_note_title_keywords(
                    payload.get("comment_pool")
                )
            ),
            max_comments=(
                max(int(payload.get("max_comments") or 0), 0)
                if payload.get("max_comments") not in (None, "")
                else None
            ) if not home_feed_mode else None,
        )
        return options, {
            "search_tasks": search_tasks,
            "browse_entry_mode": browse_entry_mode,
            "home_feed_mode": home_feed_mode,
        }

    @staticmethod
    def _aggregate_post_register_nurture_stage_results(
        payload: Dict[str, Any],
        stage_results: List[Dict[str, Any]],
        *,
        preflight: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        execution_strategy = XHSRegistrationPipeline._normalize_nurture_execution_strategy(
            payload.get("execution_strategy")
        )
        search_tasks = XHSRegistrationPipeline._normalize_nurture_search_tasks(payload.get("search_tasks"))

        def _stage_nurture(item: Dict[str, Any]) -> Dict[str, Any]:
            nurture = item.get("nurture")
            return dict(nurture) if isinstance(nurture, dict) else {}

        def _stage_target_note_found(nurture: Dict[str, Any]) -> int:
            try:
                direct_count = int(nurture.get("target_note_processed") or 0)
            except Exception:
                direct_count = 0
            summary = nurture.get("target_note_package_summary")
            summary = summary if isinstance(summary, dict) else {}
            try:
                summary_count = int(summary.get("target_note_found") or 0)
            except Exception:
                summary_count = 0
            return max(direct_count, summary_count)

        def _stage_is_target_note_package(nurture: Dict[str, Any]) -> bool:
            summary = nurture.get("target_note_package_summary")
            if not isinstance(summary, dict):
                return False
            return bool(summary.get("target_note_package_mode")) or int(summary.get("target_note_total") or 0) > 0

        def _stage_completed(item: Dict[str, Any]) -> bool:
            nurture = _stage_nurture(item)
            runtime_failed = bool(nurture.get("completed_with_runtime_failed")) or bool(nurture.get("runtime_failed_search_tasks"))
            if _stage_is_target_note_package(nurture):
                if runtime_failed or _stage_target_note_found(nurture) <= 0:
                    return False
                return bool(item.get("success")) or bool(nurture.get("completed_with_unfound"))
            return bool(item.get("success"))

        successful_stage_count = sum(1 for item in stage_results if _stage_completed(item))
        iterations_total = sum(int(((item.get("nurture") or {}).get("iterations_total")) or 0) for item in stage_results)
        iterations_success = sum(int(((item.get("nurture") or {}).get("iterations_success")) or 0) for item in stage_results)
        iterations_failed = sum(int(((item.get("nurture") or {}).get("iterations_failed")) or 0) for item in stage_results)
        comments_sent_count = sum(int(((item.get("nurture") or {}).get("comments_sent_count")) or 0) for item in stage_results)
        follow_author_count = sum(int(((item.get("nurture") or {}).get("follow_author_count")) or 0) for item in stage_results)
        run_error = next(
            (
                str(item.get("error") or "").strip()
                for item in stage_results
                if not _stage_completed(item) and str(item.get("error") or "").strip()
            ),
            "",
        )
        success = bool(stage_results) and all(_stage_completed(item) for item in stage_results)
        first_stage = stage_results[0] if stage_results else {}
        last_stage = stage_results[-1] if stage_results else {}
        started_at = str(first_stage.get("started_at") or "")
        finished_at = str(last_stage.get("finished_at") or "")
        duration_seconds = round(
            sum(float(item.get("duration_seconds") or 0.0) for item in stage_results),
            3,
        )

        def _sum_action_counts() -> Dict[str, int]:
            merged: Dict[str, int] = {}
            for item in stage_results:
                actions = _stage_nurture(item).get("action_counts")
                if not isinstance(actions, dict):
                    continue
                for key, value in actions.items():
                    try:
                        amount = int(value or 0)
                    except Exception:
                        continue
                    if amount:
                        merged[str(key)] = int(merged.get(str(key), 0) or 0) + amount
            return merged

        def _concat_nurture_lists(key: str) -> List[Any]:
            rows: List[Any] = []
            for item in stage_results:
                value = _stage_nurture(item).get(key)
                if isinstance(value, list):
                    rows.extend(value)
            return rows

        def _all_stage_flag(key: str, default: bool) -> bool:
            values: List[bool] = []
            for item in stage_results:
                nurture = _stage_nurture(item)
                values.append(bool(nurture.get(key)) if key in nurture else default)
            return bool(values) and all(values)

        def _any_stage_flag(key: str) -> bool:
            return any(bool(_stage_nurture(item).get(key)) for item in stage_results)

        action_counts = _sum_action_counts()
        iterations = _concat_nurture_lists("iterations")
        search_task_progress = _concat_nurture_lists("search_task_progress")
        remaining_search_tasks = _concat_nurture_lists("remaining_search_tasks")
        unfound_search_tasks = _concat_nurture_lists("unfound_search_tasks")
        completed_all_targets = _all_stage_flag("completed_all_targets", success)
        completed_all_required_targets = _all_stage_flag("completed_all_required_targets", success)
        completed_all_expansion_targets = _all_stage_flag("completed_all_expansion_targets", success)
        all_search_tasks_attempted = _all_stage_flag("all_search_tasks_attempted", success)
        completed_with_unfound = _any_stage_flag("completed_with_unfound")

        package_summary: Dict[str, Any] = {}
        package_numeric_keys = {
            "search_task_count",
            "attempted_search_task_count",
            "completed_search_task_count",
            "unfound_search_task_count",
            "runtime_failed_search_task_count",
            "target_note_total",
            "target_note_found",
            "target_note_unfound",
            "target_note_runtime_failed",
        }
        for item in stage_results:
            summary = _stage_nurture(item).get("target_note_package_summary")
            if not isinstance(summary, dict):
                continue
            for key, value in summary.items():
                if key in package_numeric_keys:
                    try:
                        package_summary[key] = int(package_summary.get(key, 0) or 0) + int(value or 0)
                    except Exception:
                        continue
                elif key in {"unfound_target_note_specs", "runtime_failed_target_note_specs"} and isinstance(value, list):
                    package_summary.setdefault(key, []).extend(value)
                elif key == "action_counts" and isinstance(value, dict):
                    package_summary[key] = dict(action_counts)
                elif key == "completed_with_unfound":
                    package_summary[key] = bool(package_summary.get(key)) or bool(value)
                elif key == "completed_with_runtime_failed":
                    package_summary[key] = bool(package_summary.get(key)) or bool(value)
                elif key not in package_summary:
                    package_summary[key] = value
        if package_summary:
            package_summary["action_counts"] = dict(action_counts)
            package_summary["completed_with_unfound"] = bool(
                package_summary.get("completed_with_unfound") or completed_with_unfound
            )
        stage_summaries = [
            {
                "stage_key": str(item.get("stage_key") or "").strip(),
                "stage_label": str(item.get("stage_label") or "").strip(),
                "stage_index": int(item.get("stage_index") or 0),
                "success": bool(item.get("success")),
                "error": str(item.get("error") or ""),
                "run_id": str(item.get("run_id") or ""),
                "run_dir": str(item.get("run_dir") or ""),
                "summary_file": str(item.get("summary_file") or ""),
                "requested_payload": dict(item.get("requested_payload") or {}),
                "iterations_total": int(((item.get("nurture") or {}).get("iterations_total")) or 0),
                "iterations_success": int(((item.get("nurture") or {}).get("iterations_success")) or 0),
                "iterations_failed": int(((item.get("nurture") or {}).get("iterations_failed")) or 0),
                "comments_sent_count": int(((item.get("nurture") or {}).get("comments_sent_count")) or 0),
                "follow_author_count": int(((item.get("nurture") or {}).get("follow_author_count")) or 0),
                "action_counts": dict((_stage_nurture(item).get("action_counts") or {}) if isinstance(_stage_nurture(item).get("action_counts"), dict) else {}),
                "target_note_package_summary": dict((_stage_nurture(item).get("target_note_package_summary") or {}) if isinstance(_stage_nurture(item).get("target_note_package_summary"), dict) else {}),
            }
            for item in stage_results
        ]
        requested_payload = XHSRegistrationPipeline._build_post_register_nurture_requested_payload(
            payload,
            preflight=preflight,
        )
        return {
            "success": success,
            "error": "" if success else run_error,
            "run_id": str(last_stage.get("run_id") or ""),
            "run_dir": str(last_stage.get("run_dir") or ""),
            "summary_file": str(last_stage.get("summary_file") or ""),
            "device": dict(last_stage.get("device") or first_stage.get("device") or {}),
            "final_profile": dict(last_stage.get("final_profile") or first_stage.get("final_profile") or {}),
            "started_at": started_at,
            "finished_at": finished_at,
            "duration_seconds": duration_seconds,
            "preflight": preflight,
            "requested_payload": requested_payload,
            "nurture": {
                "execution_strategy": execution_strategy,
                "targeted_task_limit": XHSRegistrationPipeline._normalize_nurture_targeted_task_limit(
                    payload.get("targeted_task_limit")
                ),
                "duration_minutes": requested_payload.get("duration_minutes"),
                "target_notes_per_user": requested_payload.get("target_notes_per_user"),
                "browse_only": requested_payload.get("browse_only"),
                "browse_entry_mode": requested_payload.get("browse_entry_mode"),
                "search_tasks": search_tasks,
                "random_search_keywords": requested_payload.get("random_search_keywords") or [],
                "mixed_targeted_ratio_percent": requested_payload.get("mixed_targeted_ratio_percent"),
                "mixed_home_feed_ratio_percent": requested_payload.get("mixed_home_feed_ratio_percent"),
                "random_search_switch_probability_percent": requested_payload.get("random_search_switch_probability_percent"),
                "comment_pool": requested_payload.get("comment_pool") or [],
                "max_comments": requested_payload.get("max_comments"),
                "comments_sent_count": comments_sent_count,
                "follow_author": requested_payload.get("follow_author"),
                "fast_action_confirm": requested_payload.get("fast_action_confirm"),
                "follow_author_count": follow_author_count,
                "action_counts": action_counts,
                "completed_all_targets": completed_all_targets,
                "completed_all_required_targets": completed_all_required_targets,
                "all_search_tasks_attempted": all_search_tasks_attempted,
                "completed_with_unfound": completed_with_unfound,
                "completed_all_expansion_targets": completed_all_expansion_targets,
                "remaining_search_tasks": remaining_search_tasks,
                "unfound_search_tasks": unfound_search_tasks,
                "runtime_failed_search_tasks": _concat_nurture_lists("runtime_failed_search_tasks"),
                "search_task_progress": search_task_progress,
                "target_note_package_summary": package_summary,
                "iterations_total": iterations_total,
                "iterations_success": iterations_success,
                "iterations_failed": iterations_failed,
                "iterations": iterations,
                "stages_total": len(stage_summaries),
                "stages_success": successful_stage_count,
                "stages": stage_summaries,
                "error": "" if success else run_error,
            },
        }

    @staticmethod
    def _nurture_checkpoint_matches(stage_data: Dict[str, Any], payload: Dict[str, Any]) -> bool:
        if not stage_data:
            return False
        requested = dict(stage_data.get("requested_payload") or {})
        expected_tasks = XHSRegistrationPipeline._normalize_nurture_search_tasks(payload.get("search_tasks"))
        actual_tasks = XHSRegistrationPipeline._normalize_nurture_search_tasks(requested.get("search_tasks"))
        if expected_tasks and expected_tasks != actual_tasks:
            return False
        numeric_keys = (
            "duration_minutes",
            "target_notes_per_user",
            "search_max_scrolls",
            "min_dwell_seconds",
            "max_dwell_seconds",
            "min_note_swipes",
            "max_note_swipes",
            "max_iterations",
            "iteration_gap_seconds",
            "max_consecutive_failures",
        )
        for key in numeric_keys:
            expected = payload.get(key)
            if expected in (None, "", []):
                continue
            actual = requested.get(key)
            try:
                if abs(float(expected) - float(actual)) > 1e-6:
                    return False
            except Exception:
                if str(expected) != str(actual):
                    return False
        for key in ("like", "collect", "follow_author", "fast_action_confirm"):
            if key in payload and bool(payload.get(key)) != bool(requested.get(key)):
                return False
        if bool(payload.get("browse_only", False)) != bool(requested.get("browse_only", False)):
            return False
        if XHSRegistrationPipeline._normalize_nurture_browse_entry_mode(payload.get("browse_entry_mode")) != XHSRegistrationPipeline._normalize_nurture_browse_entry_mode(requested.get("browse_entry_mode")):
            return False
        if XHSRegistrationPipeline._normalize_nurture_execution_strategy(payload.get("execution_strategy")) != XHSRegistrationPipeline._normalize_nurture_execution_strategy(requested.get("execution_strategy")):
            return False
        if XHSRegistrationPipeline._normalize_nurture_targeted_task_limit(payload.get("targeted_task_limit")) != XHSRegistrationPipeline._normalize_nurture_targeted_task_limit(requested.get("targeted_task_limit")):
            return False
        expected_random_keywords = XHSRegistrationPipeline._normalize_nurture_random_search_keywords(
            payload.get("random_search_keywords") or payload.get("random_search_keyword_text")
        )
        actual_random_keywords = XHSRegistrationPipeline._normalize_nurture_random_search_keywords(
            requested.get("random_search_keywords") or requested.get("random_search_keyword_text")
        )
        if expected_random_keywords != actual_random_keywords:
            return False
        for key in (
            "mixed_targeted_ratio_percent",
            "mixed_home_feed_ratio_percent",
            "random_search_switch_probability_percent",
        ):
            expected_ratio = payload.get(key)
            actual_ratio = requested.get(key)
            if key == "random_search_switch_probability_percent" and expected_ratio in (None, "", []):
                expected_ratio = 75.0
            if expected_ratio in (None, "", []) and actual_ratio in (None, "", []):
                continue
            try:
                if abs(float(expected_ratio or 0.0) - float(actual_ratio or 0.0)) > 1e-6:
                    return False
            except Exception:
                if str(expected_ratio) != str(actual_ratio):
                    return False
        expected_comment_pool = XHSRegistrationPipeline._normalize_nurture_note_title_keywords(
            payload.get("comment_pool") or payload.get("comment_pool_text")
        )
        actual_comment_pool = XHSRegistrationPipeline._normalize_nurture_note_title_keywords(
            requested.get("comment_pool") or requested.get("comment_pool_text")
        )
        if expected_comment_pool != actual_comment_pool:
            return False
        expected_max_comments = payload.get("max_comments")
        actual_max_comments = requested.get("max_comments")
        if expected_max_comments not in (None, "") or actual_max_comments not in (None, ""):
            try:
                if int(expected_max_comments or 0) != int(actual_max_comments or 0):
                    return False
            except Exception:
                if str(expected_max_comments) != str(actual_max_comments):
                    return False
        return True

    async def _run_post_register_nurture_if_enabled(
        self,
        target: Dict[str, Any],
        config: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        payload = self._resolve_post_register_nurture_payload(config)
        if not bool(payload.get("enabled")):
            return None

        fail_pipeline_on_error = bool(payload.get("fail_pipeline_on_error", False))
        adb_port = target.get("adb_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=adb_port)
        if not host_ip or not adb_port:
            message = "注册后养号缺少 host_ip/adb_port，无法继续"
            await self._log(message, level="warning")
            if fail_pipeline_on_error:
                raise RuntimeError(message)
            return {"success": False, "error": message}

        search_tasks = self._normalize_nurture_search_tasks(payload.get("search_tasks"))
        execution_strategy = self._normalize_nurture_execution_strategy(payload.get("execution_strategy"))
        browse_entry_mode = self._normalize_nurture_browse_entry_mode(payload.get("browse_entry_mode"))
        home_feed_mode = bool(payload.get("browse_only", False)) and browse_entry_mode == "home_feed"
        if execution_strategy == "single" and not search_tasks and not home_feed_mode:
            message = "注册后养号缺少有效的搜索词"
            await self._log(message, level="warning")
            if fail_pipeline_on_error:
                raise RuntimeError(message)
            return {"success": False, "error": message}
        stage_payloads = self._build_post_register_nurture_stage_payloads(payload)
        if not stage_payloads:
            message = "注册后养号缺少可执行阶段"
            await self._log(message, level="warning")
            if fail_pipeline_on_error:
                raise RuntimeError(message)
            return {"success": False, "error": message}

        wait_seconds = max(0.0, float(payload.get("wait_after_profile_seconds") or 3.0))
        if wait_seconds > 0:
            await self._log(f"资料更新后等待 {wait_seconds:.1f}s，再开始养号互动")
            await asyncio.sleep(wait_seconds)

        await self._stage(84, "资料已更新，开始执行养号互动")
        await self._log(
            "养号参数: "
            f"strategy={execution_strategy} "
            f"search_tasks={len(search_tasks)} "
            f"duration={float(payload.get('duration_minutes') or 20.0):.1f}m"
        )
        if execution_strategy == "mixed_first_session":
            stage_text = " / ".join(
                f"{str(item.get('stage_label') or '').strip()} {float((item.get('payload') or {}).get('duration_minutes') or 0.0):.1f}m"
                for item in stage_payloads
            )
            await self._log(f"首轮混合方案: {stage_text}")
        preflight_result: Optional[Dict[str, Any]] = None
        nurture_heartbeat_task: Optional[asyncio.Task] = None
        try:
            preflight_result = await self._run_xhs_post_stage_preflight(
                target,
                stage_name="nurture",
                require_home_network=True,
                stop_proxy_on_network_issue=True,
            )
            heartbeat_interval_seconds = max(float(POST_REGISTER_NURTURE_HEARTBEAT_SECONDS), 0.01)
            heartbeat_started_at = time.monotonic()

            async def emit_nurture_heartbeat() -> None:
                while True:
                    await asyncio.sleep(heartbeat_interval_seconds)
                    elapsed_seconds = max(0.0, time.monotonic() - heartbeat_started_at)
                    await self._log(
                        "养号进行中，"
                        f"已执行 {int(elapsed_seconds // 60)} 分 {int(elapsed_seconds % 60)} 秒"
                    )

            nurture_heartbeat_task = asyncio.create_task(emit_nurture_heartbeat())
            runtime = XHSNurtureRuntime(
                host=host_ip,
                adb_port=int(adb_port),
                cloud_name=str(target.get("device_name") or ""),
            )
            stage_results: List[Dict[str, Any]] = []
            for stage_index, stage_plan in enumerate(stage_payloads, start=1):
                stage_key = str(stage_plan.get("stage_key") or "").strip() or f"stage_{stage_index}"
                stage_label = str(stage_plan.get("stage_label") or "").strip() or f"阶段 {stage_index}"
                stage_payload = dict(stage_plan.get("payload") or {})
                stage_options, _ = self._build_post_register_nurture_stage_options(stage_payload)
                stage_requested_payload = self._build_post_register_nurture_requested_payload(stage_payload)
                await self._log(
                    f"开始养号阶段 {stage_index}/{len(stage_payloads)}: "
                    f"{stage_label}，预计 {float(stage_requested_payload.get('duration_minutes') or 0.0):.1f} 分钟"
                )
                try:
                    stage_result = await run_nurture(runtime, options=stage_options)
                except Exception as stage_exc:
                    stage_result = {
                        "success": False,
                        "error": str(stage_exc),
                    }
                stage_result["stage_key"] = stage_key
                stage_result["stage_label"] = stage_label
                stage_result["stage_index"] = stage_index
                stage_result["stage_total"] = len(stage_payloads)
                stage_result["requested_payload"] = stage_requested_payload
                stage_results.append(stage_result)
                if stage_result.get("success"):
                    await self._log(
                        f"{stage_label}完成，成功轮次: "
                        f"{int(((stage_result.get('nurture') or {}).get('iterations_success')) or 0)}"
                    )
                else:
                    await self._log(
                        f"{stage_label}失败: {stage_result.get('error') or '未知错误'}",
                        level="warning" if not fail_pipeline_on_error else "error",
                    )
                    if fail_pipeline_on_error:
                        raise RuntimeError(
                            f"注册后养号阶段失败: {stage_label} - {stage_result.get('error') or '未知错误'}"
                        )
                if stage_index < len(stage_payloads):
                    await asyncio.sleep(2.0)
            result = self._aggregate_post_register_nurture_stage_results(
                payload,
                stage_results,
                preflight=preflight_result,
            )
            if nurture_heartbeat_task is not None:
                nurture_heartbeat_task.cancel()
                try:
                    await nurture_heartbeat_task
                except asyncio.CancelledError:
                    pass
                nurture_heartbeat_task = None
            await self._stage(87, "注册后养号完成")
            await self._log(f"注册后养号完成，成功轮次: {((result.get('nurture') or {}).get('iterations_success')) or 0}")
            return result
        except Exception as exc:
            message = f"注册后养号失败: {exc}"
            await self._log(message, level="warning" if not fail_pipeline_on_error else "error")
            failure = {
                "success": False,
                "error": str(exc),
                "requested_payload": self._build_post_register_nurture_requested_payload(
                    payload,
                    preflight=preflight_result,
                ),
                "preflight": preflight_result,
            }
            if fail_pipeline_on_error:
                raise RuntimeError(message) from exc
            return failure
        finally:
            if nurture_heartbeat_task is not None:
                nurture_heartbeat_task.cancel()
                try:
                    await nurture_heartbeat_task
                except asyncio.CancelledError:
                    pass

    @staticmethod
    def _build_post_register_publish_requested_payload(
        payload: Dict[str, Any],
        *,
        title: Optional[str] = None,
        body: Optional[str] = None,
        topics: Optional[List[str]] = None,
        images: Optional[List[str]] = None,
        cover_image: Any = None,
        mode: Optional[str] = None,
        preflight: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        requested = {
            "mode": str(mode or payload.get("mode") or "publish"),
            "title": str(title if title is not None else (payload.get("title") or "")),
            "body": str(body if body is not None else (payload.get("body") or "")),
            "topics": list(topics if topics is not None else XHSRegistrationPipeline._normalize_publish_sequence(payload.get("topics"))),
            "cover_image": str((cover_image if cover_image is not None else payload.get("cover_image")) or ""),
            "images": list(images if images is not None else XHSRegistrationPipeline._normalize_publish_sequence(payload.get("images") or payload.get("image_paths"))),
            "remote_album_dir": str(payload.get("remote_album_dir") or DEFAULT_PUBLISH_REMOTE_ALBUM_DIR),
            "album_name": str(payload.get("album_name") or DEFAULT_PUBLISH_ALBUM_NAME),
        }
        material_id = str(payload.get("material_id") or "").strip()
        material_dir = str(payload.get("material_dir") or "").strip()
        if material_id:
            requested["material_id"] = material_id
        if material_dir:
            requested["material_dir"] = material_dir
        if preflight is not None:
            requested["preflight"] = preflight
        return requested

    @staticmethod
    def _validate_post_register_publish_assets(
        *,
        mode: str,
        images: List[str],
        cover_image: Any = None,
    ) -> str:
        if str(mode or "publish").strip().lower() != "publish":
            return ""
        publish_images = [
            str(item).strip()
            for item in [cover_image, *(images or [])]
            if str(item or "").strip()
        ]
        if not publish_images:
            return "自动发布必须至少提供一张图片"
        missing_paths: List[str] = []
        for image_path in publish_images:
            try:
                candidate = Path(image_path).expanduser()
            except Exception:
                missing_paths.append(image_path)
                continue
            if not candidate.is_file():
                missing_paths.append(image_path)
        if missing_paths:
            preview = ", ".join(missing_paths[:3])
            if len(missing_paths) > 3:
                preview = f"{preview} 等 {len(missing_paths)} 个"
            return f"自动发布图片不存在或不可读取：{preview}"
        return ""

    @staticmethod
    def _publish_checkpoint_matches(stage_data: Dict[str, Any], payload: Dict[str, Any]) -> bool:
        if not stage_data:
            return False
        requested = dict(stage_data.get("requested_payload") or {})
        expected = XHSRegistrationPipeline._build_post_register_publish_requested_payload(payload)
        for key in ("title", "body", "cover_image", "remote_album_dir", "album_name"):
            expected_value = str(expected.get(key) or "")
            requested_value = str(requested.get(key) or "")
            # 旧 checkpoint 没有相册字段；现在发布默认固定 Camera。
            # 对默认值保持向后兼容，避免已提交笔记无法进入 get-link 补链。
            if key == "remote_album_dir" and not requested_value and expected_value == DEFAULT_PUBLISH_REMOTE_ALBUM_DIR:
                continue
            if key == "album_name" and not requested_value and expected_value == DEFAULT_PUBLISH_ALBUM_NAME:
                continue
            if expected_value and expected_value != requested_value:
                return False

        # draft/publish 是会改变副作用的；get-link 是同一篇笔记的恢复动作，允许匹配原 publish checkpoint。
        expected_mode = str(expected.get("mode") or "publish")
        requested_mode = str(requested.get("mode") or "publish")
        if expected_mode != "get-link" and requested_mode != expected_mode:
            return False

        expected_topics = [str(item) for item in expected.get("topics") or []]
        if expected_topics and expected_topics != [str(item) for item in requested.get("topics") or []]:
            return False
        expected_images = [str(item) for item in expected.get("images") or []]
        if expected_images and expected_images != [str(item) for item in requested.get("images") or []]:
            return False
        return True

    async def _run_post_register_publish_if_enabled(
        self,
        target: Dict[str, Any],
        config: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        payload = self._resolve_post_register_publish_payload(config)
        if not bool(payload.get("enabled")):
            return None

        fail_pipeline_on_error = bool(payload.get("fail_pipeline_on_error", False))
        adb_port = target.get("adb_port")
        api_port = target.get("api_port")
        host_ip = self._resolve_target_host_ip(target, preferred_port=adb_port or api_port)
        if not host_ip or not adb_port or not api_port:
            message = "自动发布缺少 host_ip/adb_port/api_port，无法继续"
            await self._log(message, level="warning")
            if fail_pipeline_on_error:
                raise RuntimeError(message)
            return {"success": False, "error": message}

        wait_seconds = max(0.0, float(payload.get("wait_after_register_seconds", 3.0) or 0.0))
        if wait_seconds > 0:
            await self._log(f"注册成功后等待 {wait_seconds:.1f}s，再开始自动发布")
            await asyncio.sleep(wait_seconds)

        await self._stage(88, "注册成功，开始自动发布笔记")
        title = str(payload.get("title") or "").strip()
        body = str(payload.get("body") or "").strip()
        topics = self._normalize_publish_sequence(payload.get("topics"))
        images = self._normalize_publish_sequence(payload.get("images") or payload.get("image_paths"))
        cover_image = payload.get("cover_image")
        publish_mode = str(payload.get("mode") or "publish")
        image_count = len(images) + (1 if str(cover_image or "").strip() else 0)
        await self._log(f"自动发布参数: title={title or '--'} topics={len(topics)} images={image_count}")
        preflight_result: Optional[Dict[str, Any]] = None
        requested_payload = self._build_post_register_publish_requested_payload(
            payload,
            title=title,
            body=body,
            topics=topics,
            images=images,
            cover_image=cover_image,
            mode=publish_mode,
        )
        publish_submission_seen = False

        async def _publish_line_callback(line: str) -> None:
            nonlocal publish_submission_seen
            text = str(line or "")
            await self._log(f"[publish] {text}")
            if "anti-duplicate marker written" not in text:
                return
            if publish_submission_seen:
                return
            publish_submission_seen = True
            self._checkpoint_mark_stage(
                "post_register_publish",
                status="submitted",
                data={
                    "success": False,
                    "publish_submission_possible": True,
                    "error": "publish_submitted_link_pending",
                    "requested_payload": requested_payload,
                },
                error="publish_submitted_link_pending",
            )

        try:
            resume_submitted_stage = self._checkpoint_get_incomplete_publish_attempt(payload)
            effective_mode = publish_mode
            if resume_submitted_stage and publish_mode == "publish":
                effective_mode = "get-link"
                await self._log(
                    "检测到上一轮已进入发布提交阶段；本轮只补取链接/点赞收藏，绝不再次点击发布",
                    level="warning",
                )

            asset_error = self._validate_post_register_publish_assets(
                mode=effective_mode,
                images=images,
                cover_image=cover_image,
            )
            if asset_error:
                await self._log(asset_error, level="warning" if not fail_pipeline_on_error else "error")
                failure = {
                    "success": False,
                    "error": asset_error,
                    "requested_payload": requested_payload,
                    "preflight": preflight_result,
                }
                if fail_pipeline_on_error:
                    raise RuntimeError(asset_error)
                return failure

            preflight_result = await self._run_xhs_post_stage_preflight(
                target,
                stage_name="publish",
                require_home_network=True,
                stop_proxy_on_network_issue=True,
            )
            requested_payload["preflight"] = preflight_result

            result = await xhs_note_publish_runner.run_note_publish(
                XHSNotePublishRuntime(
                    host=host_ip,
                    adb_port=int(adb_port),
                    api_port=int(api_port),
                ),
                options=XHSNotePublishOptions(
                    mode=effective_mode,
                    title=title,
                    body=body,
                    topics=tuple(topics),
                    image_paths=tuple(images),
                    cover_image=cover_image,
                    remote_album_dir=str(payload.get("remote_album_dir") or DEFAULT_PUBLISH_REMOTE_ALBUM_DIR),
                    album_name=str(payload.get("album_name") or DEFAULT_PUBLISH_ALBUM_NAME),
                    timeout_seconds=max(int(payload.get("timeout_seconds") or 420), 30),
                    environment_settle_seconds=max(float(payload.get("environment_settle_seconds", 2.0) or 0.0), 0.0),
                ),
                line_callback=_publish_line_callback,
            )
            note_link = str(result.get("note_link") or "").strip()
            if effective_mode in {"publish", "get-link"} and not note_link:
                raise RuntimeError("自动发布未返回笔记链接，按固定流程拒绝标记成功")
            await self._stage(95, "自动发布完成")
            await self._log(f"自动发布成功，链接: {result.get('note_link') or '--'}")
            result["requested_payload"] = requested_payload
            if effective_mode == "get-link":
                result["recovered_after_publish_submit"] = True
            return result
        except Exception as exc:
            message = f"自动发布失败: {exc}"
            await self._log(message, level="warning" if not fail_pipeline_on_error else "error")
            failure = {
                "success": False,
                "error": str(exc),
                "requested_payload": requested_payload,
                "preflight": preflight_result,
            }
            submitted_checkpoint = self._checkpoint_get_incomplete_publish_attempt(payload)
            exc_text = str(exc)
            submitted_after_click = publish_submission_seen or bool(submitted_checkpoint) or "anti-duplicate marker written" in exc_text
            if publish_mode == "publish" and submitted_after_click:
                try:
                    await self._log(
                        "发布已提交但后续取链/互动失败，本轮立即切到 get-link 补链/补点赞收藏，不重新发布",
                        level="warning",
                    )
                    recovery_result = await xhs_note_publish_runner.run_note_publish(
                        XHSNotePublishRuntime(
                            host=host_ip,
                            adb_port=int(adb_port),
                            api_port=int(api_port),
                        ),
                        options=XHSNotePublishOptions(
                            mode="get-link",
                            title=title,
                            body=body,
                            topics=tuple(topics),
                            remote_album_dir=str(payload.get("remote_album_dir") or DEFAULT_PUBLISH_REMOTE_ALBUM_DIR),
                            album_name=str(payload.get("album_name") or DEFAULT_PUBLISH_ALBUM_NAME),
                            timeout_seconds=max(int(payload.get("recover_timeout_seconds") or 180), 60),
                            environment_settle_seconds=max(float(payload.get("environment_settle_seconds", 2.0) or 0.0), 0.0),
                        ),
                        line_callback=_publish_line_callback,
                    )
                    recovery_note_link = str(recovery_result.get("note_link") or "").strip()
                    if not recovery_note_link:
                        raise RuntimeError("自动发布补链未返回笔记链接，按固定流程拒绝标记成功")
                    await self._stage(95, "自动发布补链完成")
                    await self._log(f"自动发布补链成功，链接: {recovery_result.get('note_link') or '--'}")
                    recovery_result["requested_payload"] = requested_payload
                    recovery_result["recovered_after_publish_submit"] = True
                    recovery_result["previous_publish_error"] = str(exc)
                    return recovery_result
                except Exception as recover_exc:
                    failure["recover_link_error"] = str(recover_exc)
                failure["publish_submission_possible"] = True
                failure["retry_policy"] = "recover_link_only_no_republish"
                self._checkpoint_mark_stage(
                    "post_register_publish",
                    status="submitted",
                    data=failure,
                    error=str(exc),
                )
                await self._log(
                    "发布失败发生在提交阶段之后，已锁定为只允许补取链接；调度器不会重跑整篇发布",
                    level="warning",
                )
                return failure
            if fail_pipeline_on_error:
                raise RuntimeError(message) from exc
            return failure

    async def _rename_cloud(self, current_name: str, new_name: str) -> None:
        await self._log(f"注册成功后重命名云机: {current_name} -> {new_name}")
        result = await self.host_api.rename_android_cloud(current_name, new_name)
        if self.host_api.is_success(result):
            return

        raw_text = json.dumps(result, ensure_ascii=False)
        if "already in use" in raw_text.lower() or "conflict" in raw_text.lower():
            payload = await self.host_api.list_android_clouds(name=new_name)
            items = self.host_api.extract_items(payload)
            conflict_item = next(
                (
                    item for item in items
                    if str(item.get("name") or "").strip() == new_name
                    and str(item.get("status") or "").strip().lower() != "running"
                ),
                None,
            )
            if conflict_item:
                archived_name = f"{new_name}-archived-{datetime.now().strftime('%m%d%H%M%S')}"
                await self._log(
                    f"检测到同名旧云机冲突，先归档旧实例: {new_name} -> {archived_name}",
                    level="warning",
                )
                archive_result = await self.host_api.rename_android_cloud(new_name, archived_name)
                if self.host_api.is_success(archive_result):
                    retry_result = await self.host_api.rename_android_cloud(current_name, new_name)
                    if self.host_api.is_success(retry_result):
                        await self._log(f"归档旧云机后重命名成功: {current_name} -> {new_name}")
                        return
                    await self._log(f"归档旧云机后重命名仍失败: {retry_result}", level="warning")
                else:
                    await self._log(f"归档同名旧云机失败: {archive_result}", level="warning")

        await self._log(f"云机重命名失败: {result}", level="warning")

    @staticmethod
    def _should_preserve_registered_cloud_name(cloud_name: str) -> bool:
        normalized = str(cloud_name or "").strip().lower()
        return (
            normalized.startswith("xhs-regbackup-slot")
            or bool(re.match(r"^xhs-reg(?:-[a-z0-9]+)*-slot\d+$", normalized))
        )

    async def _cleanup_failed_fresh_cloud(self, cloud_name: str) -> None:
        try:
            await self._log(f"本次 fresh cloud 失败，自动清理副本: {cloud_name}", level="warning")
            await self.host_api.stop_android_cloud(cloud_name)
        except Exception:
            pass
        try:
            await asyncio.sleep(2)
            await self.host_api.delete_android_cloud(cloud_name, timeout=120)
        except Exception as exc:
            await self._log(f"自动清理失败副本失败: {exc}", level="warning")
