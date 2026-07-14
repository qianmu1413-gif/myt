from __future__ import annotations

import asyncio
import contextlib
import hashlib
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import threading
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import quote, urlparse

import requests
from loguru import logger

from app.config import get_settings
from app.services.benfuip_api import (
    BenFuIPAPIError,
    BenFuIPConfigError,
    build_benfuip_client_from_settings,
    resolve_benfu_cityid,
    resolve_benfu_cityids_by_region,
)
from app.services.canghaiip_api import build_canghaiip_client_from_settings
from app.services.moyunteng_host_api import MoyuntengHostAPI
from app.services.proxy_order_lease_service import ProxyOrderLeaseService
from app.services.xhs_slot_proxy_binding_service import XHSSlotProxyBindingService
from app.services.xhs_backup_snapshot import (
    build_device_client,
    build_device_payload_from_cloud_item,
    capture_xhs_readonly_snapshot,
    compare_xhs_snapshots,
    extract_host_port,
    sanitize_label,
    sha256_file,
)
from app.services.xhs_readonly_scan import RemoteFileInfo, XHSReadonlyScanService


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUTPUT_ROOT = PROJECT_ROOT / "run-logs" / "xhs-app-backups"
XHS_PACKAGE = "com.xingin.xhs"
REMOTE_WORK_ROOT = "/sdcard/Download/moyunteng_xhs_app_backups"
DEFAULT_ADB_SERVER_PORT = "5038"
APP_STATE_BACKUP_PROFILE = "state"
DEFAULT_BACKUP_PROFILE = APP_STATE_BACKUP_PROFILE
DEFAULT_INCLUDE_EXTERNAL = False
DEDICATED_REGISTER_BACKUP_CLOUD_PREFIX = "xhs-regbackup-slot"
DEDICATED_REGISTER_RESTORE_CLOUD_PREFIXES = (
    DEDICATED_REGISTER_BACKUP_CLOUD_PREFIX,
    "xhs-reg-device",
)
DEVICE_FINGERPRINT_SNAPSHOT_REMOTE_PATHS = (
    "/data/local/tmp/moyunteng_last_device_fingerprint.json",
    "/sdcard/Download/moyunteng_last_device_fingerprint.json",
    "/storage/emulated/0/Download/moyunteng_last_device_fingerprint.json",
)
PRIVATE_ROOT_CANDIDATES = (
    "/data/data/com.xingin.xhs",
    "/data/user/0/com.xingin.xhs",
)
EXTERNAL_ROOT_CANDIDATES = (
    "/sdcard/Android/data/com.xingin.xhs",
    "/storage/emulated/0/Android/data/com.xingin.xhs",
)
CORE_WEBVIEW_STATE_FILE_SUFFIXES = (
    "app_webview/Cookies",
    "app_webview/Cookies-journal",
    "app_webview/Cookies-wal",
    "app_webview/Cookies-shm",
    "app_webview/Default/Cookies",
    "app_webview/Default/Cookies-journal",
    "app_webview/Default/Cookies-wal",
    "app_webview/Default/Cookies-shm",
    "app_webview/Default/Web Data",
    "app_webview/Default/Web Data-journal",
    "app_webview/pref_store",
    "app_webview_com.xingin.xhs/Default/Cookies",
    "app_webview_com.xingin.xhs/Default/Cookies-journal",
    "app_webview_com.xingin.xhs/Default/Cookies-wal",
    "app_webview_com.xingin.xhs/Default/Cookies-shm",
    "app_webview_com.xingin.xhs/Default/Web Data",
    "app_webview_com.xingin.xhs/Default/Web Data-journal",
    "app_webview_com.xingin.xhs/pref_store",
)
CORE_WEBVIEW_STATE_DIR_SUFFIXES = (
    "app_webview/Default/Local Storage/leveldb",
    "app_webview/Default/shared_proto_db",
    "app_webview_com.xingin.xhs/Default/Local Storage/leveldb",
    "app_webview_com.xingin.xhs/Default/shared_proto_db",
)
CORE_STATE_EXTRA_DIR_SUFFIXES = (
    "files/login",
)
VOLATILE_STATE_FILE_SUFFIXES = (
    ".xml.bak",
    ".bak",
    "-journal",
    "-wal",
    "-shm",
)
VOLATILE_STATE_FILE_NAMES = {
    "sp_cold_start.xml",
    "sp_cold_start.xml.bak",
}
VOLATILE_STATE_FILE_PREFIXES = (
    "robuster_",
)
DEVICE_PROP_DESCRIPTIONS = (
    "ro.product.manufacturer",
    "ro.product.brand",
    "ro.product.model",
    "ro.product.name",
    "ro.product.device",
    "ro.build.display.id",
    "ro.build.fingerprint",
    "ro.serialno",
    "ro.build.version.release",
    "ro.build.version.sdk",
    "persist.sys.timezone",
    "gsm.sim.operator.numeric",
    "gsm.sim.operator.alpha",
    "gsm.operator.numeric",
    "gsm.operator.alpha",
    "gsm.operator.iso-country",
    "sim.imsi",
    "net.wifi.mac",
    "wifi.ssid",
    "persist.sys.locale",
    "android.id",
)
STRICT_CLONE_REQUIRED_SUMMARY_FIELDS = (
    "model",
    "serial_number",
    "android_id",
    "imei",
    "imsi",
    "iccid",
    "operator_code",
    "operator_name",
    "timezone",
    "language",
    "country",
)
STRICT_CLONE_OPTIONAL_SUMMARY_FIELDS = (
    "gaid",
    "wifi_mac",
    "wifi_ssid",
    "wifi_bssid",
    "lac",
    "cid",
    "latitude",
    "longitude",
    "phone_number",
)
TARGET_RUNTIME_REBIND_OVERLAY_FIELDS = (
    "operator_code",
    "operator_name",
)
STRICT_CLONE_REQUIRED_PERMISSION_NAMES = (
    "android.permission.POST_NOTIFICATIONS",
    "android.permission.READ_MEDIA_IMAGES",
    "android.permission.READ_MEDIA_VIDEO",
    "android.permission.READ_MEDIA_VISUAL_USER_SELECTED",
)
STRICT_CLONE_REQUIRED_ENV_FIELDS = (
    "android_type",
    "image",
    "model_path",
    "webview_package",
    "webview_version",
    "wm_size",
    "wm_density",
)
STRICT_CLONE_REQUIRED_HOST_FIELDS = (
    "android_type",
    "model_path",
    "image",
    "dns",
    "dobox_fps",
)
EXPECTED_EXTERNAL_APP_CONTEXT_PREFIX = "u:object_r:media_rw_data_file:s0"
EXTERNAL_STORAGE_HEALTH_ERROR_MARKERS = (
    "Failed to ensure /storage/emulated/0/Android/data/com.xingin.xhs/cache/files",
    "Failed to ensure /sdcard/Android/data/com.xingin.xhs/cache/files",
    "get project id.: Permission denied",
    "File.getFreeSpace() on a null object reference",
)
LIVE_UI_LOGGED_OUT_MARKERS = (
    "账号下线提示",
    "账号已退出登录",
    "已退出登录",
    "重新登录",
)
LIVE_UI_DEVICE_RISK_MARKERS = (
    "设备异常",
    "当前设备环境异常",
    "异常登录",
    "风险提示",
    "账号存在风险",
    "安全验证",
)
LIVE_UI_LOGIN_PROMPT_MARKERS = (
    "登录/注册",
    "注册/登录",
    "手机号登录",
    "验证并登录",
    "获取验证码",
    "其他登录方式",
)
REMOTE_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def build_ascii_remote_archive_name(filename: str, *, default_stem: str = "xhs-archive") -> str:
    """生成只包含 ASCII 的远端归档名，避免中文文件名在 V3 上传校验时失真。"""
    raw_name = str(filename or "").strip()
    if raw_name.lower().endswith(".tar.gz"):
        stem = raw_name[:-7]
        suffix = ".tar.gz"
    else:
        path = Path(raw_name)
        stem = path.stem
        suffix = path.suffix or ".tar.gz"
    normalized = REMOTE_SAFE_NAME_RE.sub("-", stem).strip("-._")
    if not normalized:
        normalized = default_stem
    digest = hashlib.sha1(raw_name.encode("utf-8", errors="ignore")).hexdigest()[:10]
    normalized = normalized[:48]
    return f"{normalized}-{digest}{suffix}"
LIVE_UI_SERVER_ERROR_MARKERS = (
    "服务器出错",
    "工程薯正在努力抢修",
    "刷新试试",
    "返回上一页",
)
LIVE_UI_NETWORK_ERROR_MARKERS = (
    "网络异常",
    "当前网络不可用",
    "网络不给力",
    "请检查网络",
)
LIVE_UI_HOME_HINT_MARKERS = (
    "首页",
    "消息",
    "我",
    "关注",
    "发现",
)


@dataclass
class CloudRuntime:
    host_api_url: str
    cloud_name: str
    host_ip: str
    api_port: int
    adb_port: Optional[int]
    api_version: str
    v3_bridged_mode: bool
    device_payload: dict[str, Any]
    cloud_item: dict[str, Any]


class XHSAppBackupRestoreService:
    _RESTORE_PROXY_ASSIGN_LOCKS: dict[str, threading.Lock] = {}
    _RESTORE_PROXY_ASSIGN_LOCKS_GUARD = threading.Lock()

    @staticmethod
    def _is_dedicated_register_backup_cloud(cloud_name: str) -> bool:
        normalized = str(cloud_name or "").strip().lower()
        return any(
            normalized.startswith(prefix)
            for prefix in DEDICATED_REGISTER_RESTORE_CLOUD_PREFIXES
        )

    LOW_CONFIDENCE_OWNER_NAME_RE = re.compile(r"^[0-9A-F]{6,16}$")

    @staticmethod
    def _session() -> requests.Session:
        session = requests.Session()
        session.trust_env = False
        return session

    @classmethod
    def _prefer_fast_post_restore_validation(cls, runtime: CloudRuntime) -> bool:
        if cls._is_dedicated_register_backup_cloud(getattr(runtime, "cloud_name", "")):
            return True
        host = str(getattr(runtime, "host_ip", "") or "").strip()
        if not host:
            return False
        try:
            return not ipaddress.ip_address(host).is_private
        except Exception:
            return False

    @classmethod
    def resolve_cloud_runtime(
        cls,
        host_api_url: str,
        cloud_name: str,
        *,
        timeout: int = 30,
    ) -> CloudRuntime:
        host_api_url = str(host_api_url or "").rstrip("/")
        settings = get_settings()
        if not host_api_url:
            raise ValueError("host_api_url 不能为空")
        # 兜底：若传入的是失效公网地址，且本机已配置可达的局域网 API，则优先切到局域网主机。
        lan_url = str(getattr(settings, "MYT_LAN_HOST_API_URL", "") or "").rstrip("/")
        if host_api_url and lan_url and host_api_url != lan_url:
            if "://43.155.218.15:8000" in host_api_url:
                host_api_url = lan_url
        cloud_name = str(cloud_name or "").strip()
        if not cloud_name:
            raise ValueError("cloud_name 不能为空")

        session = cls._session()
        try:
            response = session.get(
                f"{host_api_url}/android",
                params={"name": cloud_name},
                timeout=timeout,
            )
            response.raise_for_status()
            payload = response.json()
        finally:
            session.close()

        items = MoyuntengHostAPI.extract_items(payload)
        target = next((item for item in items if str(item.get("name") or "") == cloud_name), None)
        if target is None:
            raise RuntimeError(f"未找到云机: {cloud_name}")

        device_payload = build_device_payload_from_cloud_item(
            target,
            host_api_url,
            unique_suffix=f"xhs-app:{cloud_name}",
        )
        if not device_payload:
            raise RuntimeError(f"云机 {cloud_name} 缺少可用 API 端口，无法执行小红书数据备份/恢复")

        adb_port = extract_host_port(target, "5555/tcp")
        return CloudRuntime(
            host_api_url=host_api_url,
            cloud_name=cloud_name,
            host_ip=str(device_payload.get("ip_address") or ""),
            api_port=int(device_payload.get("port") or 0),
            adb_port=int(adb_port) if adb_port not in (None, "") else None,
            api_version=str(device_payload.get("api_version") or "v2"),
            v3_bridged_mode=bool(device_payload.get("v3_bridged_mode")),
            device_payload=device_payload,
            cloud_item=target,
        )

    @classmethod
    def _wait_runtime_command_ready(
        cls,
        runtime: CloudRuntime,
        *,
        timeout_seconds: int = 120,
        interval_seconds: float = 3.0,
        stable_successes_required: int = 1,
    ) -> CloudRuntime:
        deadline = time.time() + max(int(timeout_seconds or 0), 15)
        latest_runtime = runtime
        last_error = ""
        stable_successes = 0
        while time.time() < deadline:
            try:
                latest_runtime = cls.resolve_cloud_runtime(runtime.host_api_url, runtime.cloud_name)
                client = cls._client(
                    latest_runtime,
                    timeout_seconds=max(10, min(int(timeout_seconds or 30), 30)),
                )
                try:
                    cls._shell(client, "echo ready")
                    stable_successes += 1
                    if stable_successes >= max(int(stable_successes_required or 1), 1):
                        return latest_runtime
                finally:
                    with contextlib.suppress(Exception):
                        client.close()
            except Exception as exc:  # noqa: BLE001
                last_error = str(exc)
                stable_successes = 0
            time.sleep(max(float(interval_seconds or 0.0), 1.0))
        raise RuntimeError(
            f"设备接口长时间未就绪：{runtime.cloud_name} "
            f"({runtime.host_ip}:{runtime.api_port})；最后错误：{last_error or 'unknown'}"
        )

    @classmethod
    def _refresh_client_after_runtime_changes(
        cls,
        runtime: CloudRuntime,
        client: Any,
        *,
        timeout_seconds: int,
        wait_timeout_seconds: int = 90,
    ) -> tuple[CloudRuntime, Any, dict[str, Any]]:
        try:
            cls._shell(client, "echo ready")
            return runtime, client, {"refreshed": False, "reason": "current_client_ready"}
        except Exception as exc:  # noqa: BLE001
            first_error = str(exc)

        with contextlib.suppress(Exception):
            client.close()
        refreshed_runtime = cls._wait_runtime_command_ready(
            runtime,
            timeout_seconds=wait_timeout_seconds,
            interval_seconds=2.0,
            stable_successes_required=2,
        )
        refreshed_client = cls._client(refreshed_runtime, timeout_seconds=timeout_seconds)
        return refreshed_runtime, refreshed_client, {
            "refreshed": True,
            "reason": "runtime_changed_or_restarted",
            "first_error": first_error,
            "host_ip": refreshed_runtime.host_ip,
            "api_port": refreshed_runtime.api_port,
            "adb_port": refreshed_runtime.adb_port,
            "api_version": refreshed_runtime.api_version,
        }

    @staticmethod
    def _adb_environment() -> dict[str, str]:
        env = os.environ.copy()
        env.setdefault("ADB_SERVER_PORT", DEFAULT_ADB_SERVER_PORT)
        return env

    @classmethod
    def _wait_adb_endpoint_ready(
        cls,
        adb_bin: str,
        adb_endpoint: str,
        *,
        timeout_seconds: float = 90.0,
        interval_seconds: float = 2.0,
    ) -> dict[str, Any]:
        deadline = time.time() + max(float(timeout_seconds or 0.0), 5.0)
        env = cls._adb_environment()
        last_output = ""
        attempts = 0
        while time.time() < deadline:
            attempts += 1
            connect = subprocess.run(
                [adb_bin, "connect", adb_endpoint],
                capture_output=True,
                text=True,
                check=False,
                timeout=12,
                env=env,
            )
            state = subprocess.run(
                [adb_bin, "-s", adb_endpoint, "get-state"],
                capture_output=True,
                text=True,
                check=False,
                timeout=12,
                env=env,
            )
            last_output = " | ".join(
                item.strip()
                for item in (
                    connect.stdout,
                    connect.stderr,
                    state.stdout,
                    state.stderr,
                )
                if item and item.strip()
            )
            if state.returncode == 0 and str(state.stdout or "").strip() == "device":
                return {
                    "ready": True,
                    "attempts": attempts,
                    "adb_endpoint": adb_endpoint,
                    "connect_output": (connect.stdout + connect.stderr).strip(),
                    "state_output": (state.stdout + state.stderr).strip(),
                    "adb_server_port": env.get("ADB_SERVER_PORT"),
                }
            time.sleep(max(float(interval_seconds or 0.0), 0.5))
        raise RuntimeError(
            f"ADB 长时间未就绪: {adb_endpoint}; "
            f"最后输出: {last_output or 'empty'}"
        )

    @staticmethod
    def _client(runtime: CloudRuntime, *, timeout_seconds: int = 30) -> Any:
        payload = dict(runtime.device_payload)
        payload.setdefault("device_name", runtime.cloud_name)
        payload.setdefault("cloud_name", runtime.cloud_name)
        return build_device_client(payload, timeout_seconds=timeout_seconds)

    @staticmethod
    def _shell(client: Any, command: str) -> str:
        return XHSReadonlyScanService.run_adb_shell(client, command)

    @staticmethod
    def _quote(value: str) -> str:
        return XHSReadonlyScanService.quote(value)

    @classmethod
    def _path_exists(cls, client: Any, path: str) -> bool:
        return XHSReadonlyScanService.path_exists(client, path)

    @classmethod
    def _resolve_private_root(cls, client: Any) -> Optional[str]:
        for candidate in PRIVATE_ROOT_CANDIDATES:
            if cls._path_exists(client, candidate):
                return candidate
        resolved = XHSReadonlyScanService.resolve_data_root(client)
        if resolved:
            return resolved
        return None

    @classmethod
    def _resolve_external_root(cls, client: Any, *, include_external: bool = True) -> Optional[str]:
        if not include_external:
            return None
        for candidate in EXTERNAL_ROOT_CANDIDATES:
            if cls._path_exists(client, candidate):
                return candidate
        resolved = XHSReadonlyScanService.resolve_external_data_root(client)
        if resolved:
            return resolved
        return None

    @classmethod
    def _ensure_root_permission(cls, client: Any) -> None:
        setter = getattr(client, "set_app_root_permission", None)
        if not callable(setter):
            return
        try:
            setter(XHS_PACKAGE, root=True)
        except Exception as exc:  # noqa: BLE001
            logger.warning("设置小红书 root 权限失败: {}", exc)

    @classmethod
    def _set_root_permission(cls, client: Any, enabled: bool) -> dict[str, Any]:
        setter = getattr(client, "set_app_root_permission", None)
        if not callable(setter):
            return {"supported": False, "applied": False, "reason": "set_app_root_permission_unavailable"}
        try:
            result = setter(XHS_PACKAGE, root=bool(enabled))
            return {
                "supported": True,
                "applied": True,
                "enabled": bool(enabled),
                "result": result,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "supported": True,
                "applied": False,
                "enabled": bool(enabled),
                "error": str(exc),
            }

    @classmethod
    def _apply_xhs_runtime_stealth_profile(cls, client: Any) -> dict[str, Any]:
        results: dict[str, Any] = {
            "applied": False,
        }
        set_permissions = getattr(client, "set_app_permission", None)
        if callable(set_permissions):
            try:
                permission_result = set_permissions(XHS_PACKAGE)
                results["set_app_permission"] = permission_result
                results["applied"] = True
            except Exception as exc:  # noqa: BLE001
                results["set_app_permission_error"] = str(exc)
        else:
            results["set_app_permission_skipped"] = {"reason": "unsupported"}

        set_filter = getattr(client, "set_resolution_filter", None)
        if callable(set_filter):
            try:
                resolution_filter_result = set_filter(XHS_PACKAGE, True)
                results["set_resolution_filter"] = resolution_filter_result
                results["applied"] = True
            except Exception as exc:  # noqa: BLE001
                results["set_resolution_filter_error"] = str(exc)
        else:
            results["set_resolution_filter_skipped"] = {"reason": "unsupported"}

        root_disable_result = cls._set_root_permission(client, False)
        results["disable_root"] = root_disable_result
        results["applied"] = bool(results.get("applied")) or bool(root_disable_result.get("applied"))
        return results

    @classmethod
    def _is_package_running(cls, client: Any, package: str = XHS_PACKAGE) -> bool:
        try:
            output = cls._shell(client, f"pidof {cls._quote(package)} 2>/dev/null || true")
        except Exception:
            return False
        return bool(str(output or "").strip())

    @classmethod
    def _stop_package(cls, client: Any, package: str = XHS_PACKAGE) -> None:
        cls._shell(client, f"am force-stop {cls._quote(package)} >/dev/null 2>&1 || true")

    @classmethod
    def _start_package(cls, client: Any, package: str = XHS_PACKAGE) -> None:
        component = ""
        try:
            output = cls._shell(
                client,
                f"cmd package resolve-activity --brief -c android.intent.category.LAUNCHER {cls._quote(package)} 2>/dev/null || true",
            )
            for line in reversed(str(output or "").splitlines()):
                candidate = line.strip()
                if candidate.startswith(f"{package}/") or candidate.startswith(f"{package}.") or f"{package}/" in candidate:
                    component = candidate
                    break
        except Exception:
            component = ""

        commands = []
        if component:
            commands.append(f"am start -W -n {cls._quote(component)} >/dev/null 2>&1")
        commands.append(
            f"monkey -p {cls._quote(package)} -c android.intent.category.LAUNCHER 1 >/dev/null 2>&1"
        )
        cls._shell(client, " || ".join(commands) + " || true")

    @classmethod
    def _remote_file_size(cls, client: Any, remote_path: str) -> Optional[int]:
        try:
            output = cls._shell(client, f"stat -c %s {cls._quote(remote_path)} 2>/dev/null || true")
        except Exception:
            return None
        text = str(output or "").strip().splitlines()
        if not text:
            return None
        raw = text[-1].strip()
        return int(raw) if raw.isdigit() else None

    @classmethod
    def _remote_dir_size(cls, client: Any, remote_path: str) -> int:
        try:
            output = cls._shell(client, f"du -sb {cls._quote(remote_path)} 2>/dev/null || true")
        except Exception:
            return 0
        text = str(output or "").strip().splitlines()
        if not text:
            return 0
        first = text[-1].strip().split()[0] if text[-1].strip() else ""
        return int(first) if first.isdigit() else 0

    @classmethod
    def _remote_file_info(cls, client: Any, remote_path: str) -> Optional[RemoteFileInfo]:
        if not remote_path or not cls._path_exists(client, remote_path):
            return None
        try:
            output = cls._shell(client, f"stat -c '%n|%s|%Y' {cls._quote(remote_path)} 2>/dev/null || true")
        except Exception:
            return None
        for line in str(output or "").splitlines():
            cleaned = line.strip()
            if not cleaned or "|" not in cleaned:
                continue
            try:
                path, size, mtime = cleaned.split("|", 2)
                return RemoteFileInfo(
                    remote_path=path.strip(),
                    size=int(str(size).strip() or "0"),
                    mtime=int(str(mtime).strip() or "0"),
                )
            except Exception:
                continue
        return None

    @classmethod
    def _remote_file_infos_by_path(
        cls,
        client: Any,
        remote_paths: list[str],
        *,
        chunk_size: int = 50,
    ) -> dict[str, RemoteFileInfo]:
        paths = [
            str(path or "").strip()
            for path in (remote_paths or [])
            if str(path or "").strip()
        ]
        if not paths:
            return {}

        resolved: dict[str, RemoteFileInfo] = {}
        for start in range(0, len(paths), max(int(chunk_size or 1), 1)):
            chunk = paths[start : start + max(int(chunk_size or 1), 1)]
            stat_commands = [
                f"if [ -e {cls._quote(path)} ]; then stat -c '%n|%s|%Y' {cls._quote(path)} 2>/dev/null || true; fi"
                for path in chunk
            ]
            try:
                output = cls._shell(client, "; ".join(stat_commands))
            except Exception:
                output = ""
            for file_info in cls._parse_remote_file_infos(output):
                resolved[file_info.remote_path] = file_info
        return resolved

    @classmethod
    def _is_volatile_state_path(cls, remote_path: str) -> bool:
        normalized = cls._normalize_archive_entry(remote_path).lower()
        name = Path(normalized).name
        if name in VOLATILE_STATE_FILE_NAMES:
            return True
        if any(name.startswith(prefix) for prefix in VOLATILE_STATE_FILE_PREFIXES):
            return True
        return any(name.endswith(suffix) for suffix in VOLATILE_STATE_FILE_SUFFIXES)

    @classmethod
    def _refresh_backup_plan_before_archive(cls, client: Any, plan: dict[str, Any]) -> dict[str, Any]:
        if str((plan or {}).get("profile") or "").lower() == "full":
            return dict(plan or {})

        refreshed = dict(plan or {})
        selected_files: list[RemoteFileInfo] = []
        skipped_volatile_paths: list[str] = []
        missing_required_paths: list[str] = []

        original_files = list((plan or {}).get("selected_files") or [])
        latest_infos = cls._remote_file_infos_by_path(
            client,
            [str(getattr(file_info, "remote_path", "") or "").strip() for file_info in original_files],
        )
        for file_info in original_files:
            remote_path = str(getattr(file_info, "remote_path", "") or "").strip()
            latest_info = latest_infos.get(remote_path)
            if latest_info:
                selected_files.append(latest_info)
                continue
            if cls._is_volatile_state_path(remote_path):
                skipped_volatile_paths.append(remote_path)
            else:
                missing_required_paths.append(remote_path)

        if missing_required_paths:
            raise RuntimeError(
                "备份前关键账号文件已缺失: "
                + ", ".join(missing_required_paths[:8])
                + (" ..." if len(missing_required_paths) > 8 else "")
            )
        if not selected_files:
            raise RuntimeError("备份前未剩余可归档的小红书账号文件")

        refreshed["selected_files"] = cls._dedupe_file_infos(selected_files)
        refreshed["selected_remote_paths"] = [item.remote_path for item in refreshed["selected_files"]]
        refreshed["selected_file_count"] = len(refreshed["selected_files"])
        raw_size_bytes = sum(max(int(item.size or 0), 0) for item in refreshed["selected_files"])
        refreshed["raw_size_bytes"] = raw_size_bytes
        refreshed["private_size_bytes"] = raw_size_bytes
        if skipped_volatile_paths:
            refreshed["skipped_volatile_paths"] = skipped_volatile_paths
        return refreshed

    @classmethod
    def _resolve_uploaded_remote_path(
        cls,
        client: Any,
        requested_remote_path: str,
        *,
        expected_size: Optional[int] = None,
    ) -> Optional[RemoteFileInfo]:
        requested_remote_path = str(requested_remote_path or "").strip()
        if not requested_remote_path:
            return None

        basename = Path(requested_remote_path).name
        candidates = [
            requested_remote_path,
            f"/storage/emulated/0/upload/{basename}",
            f"/sdcard/upload/{basename}",
            f"/storage/emulated/0/Download/{basename}",
            f"/sdcard/Download/{basename}",
        ]
        checked: set[str] = set()
        for candidate in candidates:
            candidate = str(candidate or "").strip()
            if not candidate or candidate in checked:
                continue
            checked.add(candidate)
            file_info = cls._remote_file_info(client, candidate)
            if not file_info:
                continue
            if expected_size is None or int(file_info.size or 0) == int(expected_size):
                return file_info

        if not basename:
            return None

        find_command = (
            "for base in /storage/emulated/0/upload /sdcard/upload /storage/emulated/0/Download /sdcard/Download; do "
            "[ -d \"$base\" ] || continue; "
            f"find \"$base\" -maxdepth 2 -type f -name {cls._quote(basename)} 2>/dev/null; "
            "done"
        )
        try:
            output = cls._shell(client, find_command)
        except Exception:
            output = ""
        for line in str(output or "").splitlines():
            candidate = str(line or "").strip()
            if not candidate or candidate in checked:
                continue
            checked.add(candidate)
            file_info = cls._remote_file_info(client, candidate)
            if not file_info:
                continue
            if expected_size is None or int(file_info.size or 0) == int(expected_size):
                return file_info
        return None

    @classmethod
    def _dedupe_file_infos(cls, file_infos: list[RemoteFileInfo]) -> list[RemoteFileInfo]:
        seen: set[str] = set()
        ordered: list[RemoteFileInfo] = []
        for item in file_infos:
            path = str(item.remote_path or "").strip()
            if not path or path in seen:
                continue
            seen.add(path)
            ordered.append(item)
        return ordered

    @classmethod
    def _file_info_to_dict(cls, file_info: RemoteFileInfo) -> dict[str, Any]:
        return {
            "remote_path": str(file_info.remote_path or "").strip(),
            "size": int(file_info.size or 0),
            "mtime": int(file_info.mtime or 0),
            "name": file_info.name,
        }

    @staticmethod
    def _clean_scalar(value: Any) -> Optional[str]:
        text = str(value or "").strip()
        if not text:
            return None
        if text.lower() in {"null", "none", "unknown", "n/a", "undefined"}:
            return None
        return text

    @classmethod
    def _first_numeric_identity(cls, *values: Any) -> Optional[str]:
        for value in values:
            text = cls._clean_scalar(value)
            if text and re.fullmatch(r"\d{8,20}", text):
                return text
        return None

    @staticmethod
    def _valid_numeric_identity(value: Any, pattern: str) -> Optional[str]:
        text = str(value or "").strip()
        if text and re.fullmatch(pattern, text):
            return text
        return None

    @classmethod
    def _load_persisted_device_fingerprint_snapshot(cls, client: Any) -> dict[str, Any]:
        """Read the last official cmd=7 fingerprint payload saved by registration."""
        for remote_path in DEVICE_FINGERPRINT_SNAPSHOT_REMOTE_PATHS:
            try:
                output = cls._shell(
                    client,
                    f"if [ -s {cls._quote(remote_path)} ]; then cat {cls._quote(remote_path)}; fi",
                )
            except Exception:
                continue
            text = str(output or "").strip()
            if not text:
                continue
            json_start = text.find("{")
            json_end = text.rfind("}")
            if json_start < 0 or json_end < json_start:
                continue
            try:
                payload = json.loads(text[json_start : json_end + 1])
            except Exception:
                continue
            if not isinstance(payload, dict):
                continue
            if isinstance(payload.get("fingerprint"), dict) or isinstance(payload.get("summary"), dict):
                payload["_remote_path"] = remote_path
                return payload
        return {}

    @classmethod
    def _extract_snapshot_owner_red_id(cls, snapshot_payload: dict[str, Any]) -> Optional[str]:
        owner_profile = dict(snapshot_payload.get("owner_profile") or {})
        return cls._first_numeric_identity(
            owner_profile.get("owner_red_id"),
            owner_profile.get("owner_user_id"),
        )

    @classmethod
    def _snapshot_owner_name_needs_enrichment(cls, snapshot_payload: Optional[dict[str, Any]]) -> bool:
        owner_profile = dict((snapshot_payload or {}).get("owner_profile") or {})
        owner_name = cls._clean_scalar(owner_profile.get("owner_name"))
        if not owner_name:
            return True
        return bool(
            XHSReadonlyScanService.is_generated_owner_name(owner_name)
            or cls.LOW_CONFIDENCE_OWNER_NAME_RE.fullmatch(owner_name.strip())
        )

    @classmethod
    def _capture_visible_profile_summary(cls, runtime: CloudRuntime) -> dict[str, Any]:
        result: dict[str, Any] = {
            "status": "skipped",
            "source": "profile_ui",
            "captured_at": datetime.now().isoformat(timespec="seconds"),
        }
        if not runtime.host_ip or not runtime.adb_port:
            result["summary"] = "缺少 host_ip/adb_port，无法抓取前台个人页昵称"
            return result

        project_root = str(PROJECT_ROOT)
        if project_root not in sys.path:
            sys.path.insert(0, project_root)
        try:
            from xiaohongshu_mobile_common import connect_device, extract_profile_summary, start_xiaohongshu
        except Exception as exc:  # noqa: BLE001
            result.update({"status": "failed", "error": f"导入前台资料抓取能力失败: {exc}"})
            return result

        try:
            device, _ = connect_device(runtime.host_ip, str(runtime.adb_port))
            start_xiaohongshu(device, force_restart=False)
            profile = dict(extract_profile_summary(device) or {})
            nickname = cls._clean_scalar(profile.get("nickname"))
            xhs_user_id = cls._first_numeric_identity(profile.get("xhs_user_id"))
            public_notes_count = int(profile.get("public_notes_count") or 0)
            avatar_desc = cls._clean_scalar(profile.get("avatar_desc"))
            result.update(
                {
                    "status": "success" if (nickname or xhs_user_id) else "warning",
                    "nickname": nickname,
                    "xhs_user_id": xhs_user_id,
                    "public_notes_count": public_notes_count,
                    "avatar_desc": avatar_desc,
                    "summary": "已从前台“我的”页抓取账号资料" if (nickname or xhs_user_id) else "前台资料抓取未识别到完整昵称/小红书号",
                }
            )
            return result
        except Exception as exc:  # noqa: BLE001
            result.update({"status": "failed", "error": str(exc), "summary": f"前台资料抓取失败: {exc}"})
            return result

    @classmethod
    def _normalize_profile_name_for_compare(cls, value: Any) -> Optional[str]:
        text = cls._clean_scalar(value)
        if not text:
            return None
        text = text.strip()
        if text.startswith("小红薯") and len(text) > 3:
            return text[3:].strip() or text
        return text

    @classmethod
    def _compare_profile_name_sources(
        cls,
        snapshot_owner_name: Any,
        visible_profile_name: Any,
    ) -> dict[str, Any]:
        snapshot_name = cls._clean_scalar(snapshot_owner_name)
        visible_name = cls._clean_scalar(visible_profile_name)
        snapshot_core = cls._normalize_profile_name_for_compare(snapshot_name)
        visible_core = cls._normalize_profile_name_for_compare(visible_name)

        if snapshot_name and visible_name:
            if snapshot_name.casefold() == visible_name.casefold():
                status = "exact_match"
                summary = "本地备份昵称与前台“我的”页昵称一致"
            elif snapshot_core and visible_core and snapshot_core.casefold() == visible_core.casefold():
                status = "same_core_name"
                summary = "本地备份昵称与前台昵称核心一致，但前台昵称更完整"
            else:
                status = "mismatch"
                summary = "本地备份昵称与前台“我的”页昵称不一致"
        elif visible_name:
            status = "ui_only"
            summary = "仅前台“我的”页抓到了昵称，本地备份未抓到可信昵称"
        elif snapshot_name:
            status = "snapshot_only"
            summary = "仅本地备份抓到了昵称，前台“我的”页未抓到"
        else:
            status = "missing"
            summary = "本地备份和前台“我的”页都未抓到昵称"

        return {
            "status": status,
            "summary": summary,
            "snapshot_owner_name": snapshot_name,
            "visible_profile_name": visible_name,
            "snapshot_core_name": snapshot_core,
            "visible_core_name": visible_core,
        }

    @classmethod
    def _build_snapshot_account_summary(
        cls,
        snapshot_payload: Optional[dict[str, Any]],
        *,
        visible_profile_summary: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        owner_profile = dict((snapshot_payload or {}).get("owner_profile") or {})
        raw_owner_name = cls._clean_scalar(owner_profile.get("owner_name"))
        owner_name = raw_owner_name
        if owner_name and (
            XHSReadonlyScanService.is_generated_owner_name(owner_name)
            or bool(cls.LOW_CONFIDENCE_OWNER_NAME_RE.fullmatch(owner_name.strip()))
        ):
            owner_name = None

        visible_summary = dict(visible_profile_summary or {})
        visible_owner_name = cls._clean_scalar(visible_summary.get("nickname"))
        if visible_owner_name:
            owner_name = visible_owner_name
            owner_name_source = "visible_profile"
        elif owner_name:
            owner_name_source = "snapshot"
        else:
            owner_name_source = None

        owner_red_id = cls._first_numeric_identity(
            visible_summary.get("xhs_user_id"),
            owner_profile.get("owner_red_id"),
            owner_profile.get("owner_user_id"),
        )
        owner_user_id = cls._clean_scalar(owner_profile.get("owner_user_id"))
        display_parts = [part for part in (owner_name, owner_red_id or owner_user_id) if part]
        return {
            "owner_name": owner_name,
            "owner_red_id": owner_red_id,
            "owner_user_id": owner_user_id,
            "display_name": " / ".join(display_parts) if display_parts else None,
            "has_account_identity": bool(owner_name or owner_red_id or owner_user_id),
            "raw_owner_name": raw_owner_name,
            "visible_owner_name": visible_owner_name,
            "owner_name_source": owner_name_source,
        }

    @classmethod
    def _build_backup_artifact_basename(
        cls,
        cloud_name: Any,
        timestamp: str,
        account_summary: Optional[dict[str, Any]] = None,
    ) -> str:
        safe_cloud_name = sanitize_label(cloud_name, default="xhs-cloud")
        summary = dict(account_summary or {})
        safe_account_id = sanitize_label(
            summary.get("owner_red_id") or summary.get("owner_user_id") or "",
            default="",
            max_length=32,
        )
        safe_account_name = sanitize_label(
            summary.get("owner_name") or "",
            default="",
            max_length=32,
        )
        identity_parts = [part for part in (safe_account_name, safe_account_id) if part]
        if not identity_parts:
            identity_parts = [safe_cloud_name]
        parts = [*identity_parts, "xhs-app", timestamp]
        return "-".join([part for part in parts if part])

    @classmethod
    def _build_identity_guard(
        cls,
        *,
        source_account_id: Any,
        source_cloud_name: Any,
        target_cloud_name: Any,
        allow_identity_mismatch: bool,
        phase: str,
    ) -> dict[str, Any]:
        source_cloud_name_clean = cls._clean_scalar(source_cloud_name)
        target_cloud_name_clean = cls._clean_scalar(target_cloud_name)
        source_account_id_clean = cls._first_numeric_identity(source_account_id)
        source_registered_id = source_account_id_clean or cls._first_numeric_identity(source_cloud_name_clean)
        target_registered_id = cls._first_numeric_identity(target_cloud_name_clean)
        blocked = bool(
            not allow_identity_mismatch
            and source_registered_id
            and target_registered_id
            and source_registered_id != target_registered_id
        )
        summary = (
            f"{phase}失败：来源账号 {source_registered_id} 与目标云机 {target_registered_id} 不一致，"
            "已拒绝跨账号恢复。"
            if blocked
            else ""
        )
        return {
            "phase": phase,
            "allow_identity_mismatch": bool(allow_identity_mismatch),
            "source_account_id": source_account_id_clean,
            "source_cloud_name": source_cloud_name_clean,
            "source_registered_id": source_registered_id,
            "target_cloud_name": target_cloud_name_clean,
            "target_registered_id": target_registered_id,
            "blocked": blocked,
            "summary": summary,
        }

    @classmethod
    def _shell_value(cls, client: Any, command: str) -> Optional[str]:
        try:
            output = cls._shell(client, f"{command} 2>/dev/null || true")
        except Exception:
            return None
        lines = [line.strip() for line in str(output or "").splitlines() if cls._clean_scalar(line)]
        if not lines:
            return None
        return cls._clean_scalar(lines[-1])

    @classmethod
    def _shell_extract(
        cls,
        client: Any,
        commands: list[str],
        patterns: list[str],
        *,
        fallback_to_last_line: bool = True,
    ) -> Optional[str]:
        for command in commands:
            try:
                output = cls._shell(client, f"{command} 2>/dev/null || true")
            except Exception:
                continue
            text = str(output or "")
            if not text.strip():
                continue
            for pattern in patterns:
                match = re.search(pattern, text, flags=re.IGNORECASE)
                if match:
                    candidate = match.group(1) if match.groups() else match.group(0)
                    cleaned = cls._clean_scalar(candidate)
                    if cleaned:
                        return cleaned
            if fallback_to_last_line:
                for line in reversed(text.splitlines()):
                    cleaned = cls._clean_scalar(line)
                    if cleaned:
                        return cleaned
        return None

    @classmethod
    def _extract_patterns_from_text(cls, text: Any, patterns: list[str]) -> Optional[str]:
        raw = str(text or "")
        if not raw.strip():
            return None
        for pattern in patterns:
            match = re.search(pattern, raw, flags=re.IGNORECASE)
            if match:
                candidate = match.group(1) if match.groups() else match.group(0)
                cleaned = cls._clean_scalar(candidate)
                if cleaned:
                    return cleaned
        return None

    @classmethod
    def _read_system_property(cls, client: Any, name: str) -> Optional[str]:
        prop_name = str(name or "").strip()
        if not prop_name:
            return None

        cache_attr = "_xhs_getprop_cache"
        cache_ready_attr = "_xhs_getprop_cache_ready"
        prop_cache = getattr(client, cache_attr, None)
        cache_ready = bool(getattr(client, cache_ready_attr, False))

        if prop_cache is None and not cache_ready:
            parsed: dict[str, str] = {}
            try:
                raw_output = cls._shell(client, "getprop 2>/dev/null || true")
            except Exception:
                raw_output = ""
            for raw_line in str(raw_output or "").splitlines():
                match = re.match(r"^\[([^\]]+)\]:\s*\[(.*)\]\s*$", raw_line.strip())
                if not match:
                    continue
                parsed[match.group(1).strip()] = match.group(2)
            try:
                setattr(client, cache_attr, parsed)
                setattr(client, cache_ready_attr, True)
            except Exception:
                pass
            prop_cache = parsed
            cache_ready = True

        if isinstance(prop_cache, dict) and prop_name in prop_cache:
            return cls._clean_scalar(prop_cache.get(prop_name))

        if cache_ready:
            return None
        return cls._shell_value(client, f"getprop {cls._quote(prop_name)}")

    @staticmethod
    def _clear_system_property_cache(client: Any) -> None:
        for attr in ("_xhs_getprop_cache", "_xhs_getprop_cache_ready"):
            try:
                delattr(client, attr)
            except Exception:
                pass

    @classmethod
    def _screen_metrics(cls, client: Any) -> dict[str, Optional[str]]:
        try:
            output = cls._shell(client, "wm size 2>/dev/null || true; wm density 2>/dev/null || true")
        except Exception:
            output = ""
        return {
            "wm_size": cls._extract_patterns_from_text(
                output,
                [r"Physical size:\s*([0-9]+x[0-9]+)", r"Override size:\s*([0-9]+x[0-9]+)"],
            ),
            "wm_density": cls._extract_patterns_from_text(
                output,
                [r"Physical density:\s*([0-9]+)", r"Override density:\s*([0-9]+)"],
            ),
        }

    @classmethod
    def _capture_webview_profile(cls, client: Any) -> dict[str, Optional[str]]:
        try:
            combined = cls._shell(
                client,
                "cmd webviewupdate getCurrentWebViewPackage 2>/dev/null || true; "
                "dumpsys webviewupdate 2>/dev/null || true",
            )
        except Exception:
            combined = ""
        package_name = cls._extract_patterns_from_text(
            combined,
            [
                r"([A-Za-z0-9_.]+)\s*\(version\s*([^)]+)\)",
                r"Current WebView package.*?:\s*([A-Za-z0-9_.]+)\s*\(([^)]+)\)",
                r"\b(packageName|package)\s*[:=]\s*([A-Za-z0-9_.]+)",
            ],
        )
        version_name = cls._extract_patterns_from_text(
            combined,
            [
                r"[A-Za-z0-9_.]+\s*\(version\s*([^)]+)\)",
                r"Current WebView package.*?:\s*[A-Za-z0-9_.]+\s*\(([^)]+)\)",
                r"\bversion(?:Name)?\s*[:=]\s*([^\s,]+)",
            ],
        )
        if package_name and package_name in {"packageName", "package"}:
            package_name = None
        return {
            "package": cls._clean_scalar(package_name),
            "version": cls._clean_scalar(version_name),
            "raw_summary": cls._clean_scalar(combined[:500]),
        }

    @classmethod
    def _capture_environment_profile(cls, client: Any, runtime: CloudRuntime) -> dict[str, Any]:
        cloud_item = dict(runtime.cloud_item or {})
        screen = cls._screen_metrics(client)
        webview = cls._capture_webview_profile(client)
        return {
            "captured_at": datetime.now().isoformat(timespec="seconds"),
            "android_type": cls._clean_scalar(cloud_item.get("androidType")),
            "model_path": cls._clean_scalar(cloud_item.get("modelPath")),
            "image": cls._clean_scalar(cloud_item.get("image")),
            "gms_enabled": str(cloud_item.get("gmsenable") or "").strip() == "1",
            "mg_enabled": str(cloud_item.get("mgenable") or "").strip() == "1",
            "dobox_fps": cls._clean_scalar(cloud_item.get("doboxFps")),
            "dobox_width": cls._clean_scalar(cloud_item.get("doboxWidth")),
            "dobox_height": cls._clean_scalar(cloud_item.get("doboxHeight")),
            "dobox_dpi": cls._clean_scalar(cloud_item.get("doboxDpi")),
            "security_patch": cls._read_system_property(client, "ro.build.version.security_patch"),
            "webview_package": webview.get("package"),
            "webview_version": webview.get("version"),
            "wm_size": screen.get("wm_size"),
            "wm_density": screen.get("wm_density"),
        }

    @classmethod
    def _compare_environment_profiles(
        cls,
        source_profile: dict[str, Any],
        target_profile: dict[str, Any],
    ) -> dict[str, Any]:
        source = dict(source_profile or {})
        target = dict(target_profile or {})
        blocking_fields = ("android_type", "image", "gms_enabled", "webview_package", "webview_version")
        warning_fields = (
            "security_patch",
            "model_path",
            "dobox_width",
            "dobox_height",
            "dobox_dpi",
            "wm_size",
            "wm_density",
            "dobox_fps",
        )
        blocking_mismatches: dict[str, Any] = {}
        warning_mismatches: dict[str, Any] = {}

        for field in blocking_fields:
            source_value = source.get(field)
            target_value = target.get(field)
            if source_value in (None, "", []) or target_value in (None, "", []):
                continue
            if source_value != target_value:
                blocking_mismatches[field] = {"source": source_value, "target": target_value}

        for field in warning_fields:
            source_value = source.get(field)
            target_value = target.get(field)
            if source_value in (None, "", []) or target_value in (None, "", []):
                continue
            if str(source_value) != str(target_value):
                warning_mismatches[field] = {"source": source_value, "target": target_value}

        return {
            "compatible": not blocking_mismatches,
            "blocking_mismatches": blocking_mismatches,
            "warning_mismatches": warning_mismatches,
            "source": source,
            "target": target,
        }

    @classmethod
    def _compare_named_scalar_fields(
        cls,
        source_values: Optional[dict[str, Any]],
        target_values: Optional[dict[str, Any]],
        fields: tuple[str, ...],
        target_missing_skippable_fields: tuple[str, ...] = (),
    ) -> dict[str, Any]:
        source = dict(source_values or {})
        target = dict(target_values or {})
        mismatches: dict[str, Any] = {}
        matched_fields: list[str] = []
        skipped_fields: list[str] = []
        target_missing_fields: list[str] = []
        target_missing_skippable = set(target_missing_skippable_fields or ())
        for field in fields:
            source_value = cls._clean_scalar(source.get(field))
            target_value = cls._clean_scalar(target.get(field))
            if not source_value:
                skipped_fields.append(field)
                continue
            if not target_value and field in target_missing_skippable:
                skipped_fields.append(field)
                target_missing_fields.append(field)
                continue
            if source_value == target_value:
                matched_fields.append(field)
                continue
            mismatches[field] = {"source": source_value, "target": target_value}
        return {
            "matched_fields": matched_fields,
            "mismatches": mismatches,
            "skipped_fields": skipped_fields,
            "target_missing_fields": target_missing_fields,
            "source": source,
            "target": target,
        }

    @classmethod
    def _strict_compare_has_target_missing_mismatches(cls, compare: dict[str, Any]) -> bool:
        for mismatches in (compare.get("blocking_mismatches") or {}).values():
            if isinstance(mismatches, dict):
                for item in mismatches.values():
                    if isinstance(item, dict) and cls._clean_scalar(item.get("source")) and not cls._clean_scalar(item.get("target")):
                        return True
            elif isinstance(mismatches, list) and mismatches:
                return True
        return False

    @classmethod
    def _refresh_strict_clone_target_profiles(
        cls,
        *,
        runtime: CloudRuntime,
        client: Any,
    ) -> dict[str, Any]:
        with contextlib.suppress(Exception):
            cls._clear_system_property_cache(client)
        time.sleep(2)
        refreshed_runtime = runtime
        with contextlib.suppress(Exception):
            refreshed_runtime = cls._wait_runtime_command_ready(
                runtime,
                timeout_seconds=30,
                interval_seconds=1.0,
                stable_successes_required=1,
            )
        refreshed_client = client
        with contextlib.suppress(Exception):
            cls._clear_system_property_cache(refreshed_client)
        return {
            "runtime": refreshed_runtime,
            "client": refreshed_client,
            "environment": cls._capture_environment_profile(refreshed_client, refreshed_runtime),
            "overlay": cls._capture_explicit_device_overlay(refreshed_client),
            "permissions": cls._capture_runtime_permission_state(refreshed_client),
            "proxy": cls._capture_live_proxy_profile(refreshed_client),
            "package": cls._capture_package_profile(refreshed_client),
        }

    @classmethod
    def _compare_proxy_profiles(
        cls,
        source_proxy_profile: Optional[dict[str, Any]],
        target_proxy_profile: Optional[dict[str, Any]],
    ) -> dict[str, Any]:
        source_payload = dict(source_proxy_profile or {})
        target_payload = dict(target_proxy_profile or {})
        source_proxy = dict(source_payload.get("proxy") or {})
        target_proxy = dict(target_payload.get("proxy") or {})
        compare = cls._compare_named_scalar_fields(
            source_proxy,
            target_proxy,
            ("ip", "port", "username", "password", "type"),
        )
        source_ready = source_payload.get("ready")
        target_ready = target_payload.get("ready")
        ready_mismatch = None
        if source_ready is True and target_ready is not True:
            ready_mismatch = {"source": True, "target": target_ready}
        return {
            "matched_fields": compare.get("matched_fields") or [],
            "mismatches": compare.get("mismatches") or {},
            "skipped_fields": compare.get("skipped_fields") or [],
            "ready_mismatch": ready_mismatch,
            "source": source_payload,
            "target": target_payload,
        }

    @classmethod
    def _compare_permission_states(
        cls,
        source_permission_state: Optional[dict[str, Any]],
        target_permission_state: Optional[dict[str, Any]],
    ) -> dict[str, Any]:
        source_grants = {
            permission
            for permission in (
                cls._clean_scalar(item) for item in ((source_permission_state or {}).get("granted_permissions") or [])
            )
            if permission
        }
        target_grants = {
            permission
            for permission in (
                cls._clean_scalar(item) for item in ((target_permission_state or {}).get("granted_permissions") or [])
            )
            if permission
        }
        missing_on_target = sorted(source_grants - target_grants)
        extra_on_target = sorted(target_grants - source_grants)
        return {
            "source_count": len(source_grants),
            "target_count": len(target_grants),
            "matched_permissions": sorted(source_grants & target_grants),
            "missing_on_target": missing_on_target,
            "extra_on_target": extra_on_target,
        }

    @classmethod
    def _overlay_has_replayable_identifiers(cls, overlay: Optional[dict[str, Any]]) -> bool:
        payload = dict(overlay or {})
        summary = dict(payload.get("summary") or {})
        fingerprint = dict(payload.get("fingerprint") or {})
        checks = (
            cls._clean_scalar(summary.get("imei")),
            cls._clean_scalar(summary.get("imsi")),
            cls._clean_scalar(summary.get("iccid")),
            cls._clean_scalar(summary.get("serial_number")),
            cls._clean_scalar(summary.get("android_id")),
            cls._clean_scalar(fingerprint.get("imei")),
            cls._clean_scalar(fingerprint.get("imsi")),
            cls._clean_scalar(fingerprint.get("iccid")),
        )
        return any(checks)

    @classmethod
    def _build_strict_clone_readiness(
        cls,
        *,
        myt_device_profile: Optional[dict[str, Any]],
        environment_profile: Optional[dict[str, Any]],
        device_info_backup: Optional[dict[str, Any]],
        device_overlay: Optional[dict[str, Any]],
        runtime_permission_state: Optional[dict[str, Any]],
        live_proxy_profile: Optional[dict[str, Any]],
    ) -> dict[str, Any]:
        host_profile = dict(myt_device_profile or {})
        env_profile = dict(environment_profile or {})
        native_device_info = dict(device_info_backup or {})
        overlay_payload = dict(device_overlay or {})
        overlay_summary = dict(overlay_payload.get("summary") or {})
        permission_state = dict(runtime_permission_state or {})
        proxy_profile = dict(live_proxy_profile or {})

        missing_required_fields: list[str] = []
        warnings: list[str] = []

        for field in STRICT_CLONE_REQUIRED_ENV_FIELDS:
            if not cls._clean_scalar(env_profile.get(field)):
                missing_required_fields.append(f"environment_profile.{field}")
        for field in STRICT_CLONE_REQUIRED_HOST_FIELDS:
            if not cls._clean_scalar(host_profile.get(field)):
                missing_required_fields.append(f"myt_device_profile.{field}")
        for field in STRICT_CLONE_REQUIRED_SUMMARY_FIELDS:
            if not cls._clean_scalar(overlay_summary.get(field)) and not (
                field in {"imei", "imsi", "iccid"}
                and str(native_device_info.get("payload") or "").strip()
            ):
                missing_required_fields.append(f"device_overlay.summary.{field}")

        proxy_value = dict(proxy_profile.get("proxy") or {}) or dict(host_profile.get("proxy") or {})
        if not cls._clean_scalar(proxy_value.get("ip")):
            missing_required_fields.append("proxy.ip")
        if not cls._clean_scalar(proxy_value.get("port")):
            missing_required_fields.append("proxy.port")
        if not bool(str(native_device_info.get("payload") or "").strip()):
            warnings.append("device_info_backup.payload 缺失；将依赖显式设备覆盖而非原生整包还原。")
        if not permission_state.get("supported"):
            missing_required_fields.append("runtime_permission_state.supported")
        observed_permissions = {
            permission
            for permission in (
                cls._clean_scalar(item)
                for item in (
                    list(permission_state.get("granted_permissions") or [])
                    + list(permission_state.get("denied_permissions") or [])
                )
            )
            if permission
        }
        missing_permissions = [
            permission for permission in STRICT_CLONE_REQUIRED_PERMISSION_NAMES if permission not in observed_permissions
        ]
        for permission in missing_permissions:
            warnings.append(f"runtime_permission_state.{permission} 未在源机运行时权限清单中出现，严格比对时只能跳过该字段。")
        for field in STRICT_CLONE_OPTIONAL_SUMMARY_FIELDS:
            if not cls._clean_scalar(overlay_summary.get(field)):
                warnings.append(f"device_overlay.summary.{field} 未采到，严格比对时只能跳过该字段。")

        dedup_missing = list(dict.fromkeys(missing_required_fields))
        dedup_warnings = list(dict.fromkeys(warnings))
        return {
            "ready": not dedup_missing,
            "missing_required_fields": dedup_missing,
            "warnings": dedup_warnings,
            "source_proxy": proxy_value,
            "native_device_payload_present": bool(str(native_device_info.get("payload") or "").strip()),
            "available_overlay_fields": sorted(
                field for field, value in overlay_summary.items() if cls._clean_scalar(value)
            ),
            "summary": (
                "严格同构恢复所需字段已齐备。"
                if not dedup_missing
                else "严格同构恢复字段不完整: " + "、".join(dedup_missing[:10])
            ),
        }

    @classmethod
    def _build_strict_clone_compare(
        cls,
        *,
        source_manifest: Optional[dict[str, Any]],
        runtime: CloudRuntime,
        client: Any,
        target_environment_profile: Optional[dict[str, Any]] = None,
        target_package_profile: Optional[dict[str, Any]] = None,
        target_runtime_permission_state: Optional[dict[str, Any]] = None,
        target_live_proxy_profile: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        manifest = dict(source_manifest or {})
        refreshed_runtime = runtime
        try:
            refreshed_runtime = cls.resolve_cloud_runtime(runtime.host_api_url, runtime.cloud_name)
        except Exception:
            refreshed_runtime = runtime
        source_env = dict(manifest.get("environment_profile") or {})
        source_host = dict(manifest.get("myt_device_profile") or {})
        source_overlay_summary = dict((manifest.get("device_overlay") or {}).get("summary") or {})
        source_permissions = dict(manifest.get("runtime_permission_state") or {})
        source_proxy = dict(manifest.get("live_proxy_profile") or {})
        source_package = dict(manifest.get("package_profile") or {})

        target_env = dict(target_environment_profile or {}) or cls._capture_environment_profile(client, refreshed_runtime)
        target_host = cls._build_myt_device_profile(refreshed_runtime)
        target_overlay = cls._capture_explicit_device_overlay(client)
        target_permissions = (
            dict(target_runtime_permission_state or {})
            or cls._capture_runtime_permission_state(client)
        )
        target_proxy = dict(target_live_proxy_profile or {}) or cls._capture_live_proxy_profile(client)
        target_package = dict(target_package_profile or {}) or cls._capture_package_profile(client)

        refreshed_profiles: Optional[dict[str, Any]] = None
        for attempt in range(2):
            env_compare = cls._compare_named_scalar_fields(
                source_env,
                target_env,
                STRICT_CLONE_REQUIRED_ENV_FIELDS,
                target_missing_skippable_fields=("wm_size", "wm_density"),
            )
            host_compare = cls._compare_named_scalar_fields(source_host, target_host, STRICT_CLONE_REQUIRED_HOST_FIELDS)
            overlay_compare = cls._compare_named_scalar_fields(
                source_overlay_summary,
                dict(target_overlay.get("summary") or {}),
                STRICT_CLONE_REQUIRED_SUMMARY_FIELDS + STRICT_CLONE_OPTIONAL_SUMMARY_FIELDS,
            )
            permission_compare = cls._compare_permission_states(source_permissions, target_permissions)
            proxy_compare = cls._compare_proxy_profiles(source_proxy, target_proxy)
            package_compare = cls._compare_package_profiles(source_package, target_package)

            blocking_mismatches = {
                "environment": env_compare.get("mismatches") or {},
                "host_profile": host_compare.get("mismatches") or {},
                "device_overlay": {
                    key: value
                    for key, value in (overlay_compare.get("mismatches") or {}).items()
                    if key in STRICT_CLONE_REQUIRED_SUMMARY_FIELDS
                },
                "permissions_missing": permission_compare.get("missing_on_target") or [],
                "proxy": {
                    **(proxy_compare.get("mismatches") or {}),
                    **({"ready": proxy_compare.get("ready_mismatch")} if proxy_compare.get("ready_mismatch") else {}),
                },
                "package": package_compare.get("mismatches") or {},
            }
            blocking_mismatches = {
                key: value for key, value in blocking_mismatches.items() if value not in ({}, [], None)
            }

            warnings = {}
            optional_overlay_mismatches = {
                key: value
                for key, value in (overlay_compare.get("mismatches") or {}).items()
                if key in STRICT_CLONE_OPTIONAL_SUMMARY_FIELDS
            }
            if optional_overlay_mismatches:
                warnings["optional_device_overlay"] = optional_overlay_mismatches
            extra_permissions = permission_compare.get("extra_on_target") or []
            if extra_permissions:
                warnings["permissions_extra_on_target"] = extra_permissions
            skipped_overlay_fields = overlay_compare.get("skipped_fields") or []
            if skipped_overlay_fields:
                warnings["overlay_unverified_fields"] = skipped_overlay_fields
            skipped_environment_fields = env_compare.get("target_missing_fields") or []
            if skipped_environment_fields:
                warnings["environment_unverified_fields"] = skipped_environment_fields
            if refreshed_profiles:
                warnings["target_profiles_recaptured"] = {
                    "reason": "target_missing_fields",
                    "runtime_refreshed": refreshed_profiles.get("runtime") is not runtime,
                }

            result = {
                "exact_match": not blocking_mismatches,
                "blocking_mismatches": blocking_mismatches,
                "warnings": warnings,
                "environment_compare": env_compare,
                "host_profile_compare": host_compare,
                "device_overlay_compare": overlay_compare,
                "permission_compare": permission_compare,
                "proxy_compare": proxy_compare,
                "package_compare": package_compare,
                "target_environment_profile": target_env,
                "target_host_profile": target_host,
                "target_device_overlay": target_overlay,
                "target_runtime_permission_state": target_permissions,
                "target_live_proxy_profile": target_proxy,
                "target_package_profile": target_package,
            }
            if attempt > 0 or not cls._strict_compare_has_target_missing_mismatches(result):
                return result

            refreshed_profiles = cls._refresh_strict_clone_target_profiles(
                runtime=refreshed_runtime,
                client=client,
            )
            refreshed_runtime = refreshed_profiles["runtime"]
            client = refreshed_profiles["client"]
            target_env = refreshed_profiles["environment"]
            target_host = cls._build_myt_device_profile(refreshed_runtime)
            target_overlay = refreshed_profiles["overlay"]
            target_permissions = refreshed_profiles["permissions"]
            target_proxy = refreshed_profiles["proxy"]
            target_package = refreshed_profiles["package"]

        return result

    @classmethod
    def _snapshot_has_confident_owner_profile(cls, snapshot_payload: Optional[dict[str, Any]]) -> bool:
        snapshot = dict(snapshot_payload or {})
        owner_profile = dict(snapshot.get("owner_profile") or {})
        return bool(
            cls._clean_scalar(owner_profile.get("owner_user_id"))
            or cls._clean_scalar(owner_profile.get("owner_red_id"))
            or cls._clean_scalar(owner_profile.get("owner_name"))
        )

    @classmethod
    def _should_launch_for_runtime_validation(
        cls,
        snapshot_payload: Optional[dict[str, Any]],
        *,
        package_running: bool,
    ) -> bool:
        if package_running:
            return False
        snapshot = dict(snapshot_payload or {})
        return not (
            str(snapshot.get("status") or "").strip().lower() == "success"
            and cls._snapshot_has_confident_owner_profile(snapshot)
        )

    @classmethod
    def _build_cutover_guidance(
        cls,
        *,
        source_cloud_name: Optional[str],
        target_cloud_name: Optional[str],
    ) -> dict[str, Any]:
        return {
            "strategy": "single-device-cutover",
            "allow_parallel_online": False,
            "source_cloud_name": cls._clean_scalar(source_cloud_name),
            "target_cloud_name": cls._clean_scalar(target_cloud_name),
            "steps": [
                "备份完成后立刻停掉源机，后续不要再启动源机上的小红书。",
                "恢复时优先回放原代理；原代理不可用时，只允许切换到同市的新代理。",
                "目标机代理必须先达到 ready，再启动目标机上的小红书，避免无代理首启。",
                "恢复完成后只让目标机单点上线，不要让源机和目标机同时在线。",
                "首次启动先观察首页/消息/我的页，不要立刻执行发布、私信、改资料等重操作。",
                "如果出现重新登录、设备异常、风险提示，立即停止继续操作。",
            ],
        }

    @classmethod
    def _capture_ui_hierarchy_xml(cls, client: Any) -> dict[str, Any]:
        remote_path = "/sdcard/xhs_ui_dump.xml"
        errors: list[str] = []

        try:
            client.execute_adb_command(f"uiautomator dump --compressed {remote_path}")
            time.sleep(0.8)
            content = client.download_file(remote_path)
            xml_text = content.decode("utf-8", errors="ignore")
            if "<hierarchy" in xml_text:
                return {
                    "captured": True,
                    "method": "uiautomator.download",
                    "xml": xml_text,
                }
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))

        try:
            xml_text = cls._shell(client, f"cat {cls._quote(remote_path)} 2>/dev/null || true")
            if "<hierarchy" in str(xml_text or ""):
                return {
                    "captured": True,
                    "method": "shell.cat",
                    "xml": str(xml_text),
                }
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))

        return {
            "captured": False,
            "method": None,
            "xml": "",
            "errors": errors,
        }

    @classmethod
    def _analyze_ui_hierarchy(cls, xml_text: str, *, snapshot: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        xml = str(xml_text or "")
        snapshot_payload = dict(snapshot or {})
        owner_profile = dict(snapshot_payload.get("owner_profile") or {})
        owner_name = cls._clean_scalar(owner_profile.get("owner_name"))
        owner_uid = cls._clean_scalar(owner_profile.get("owner_user_id") or owner_profile.get("owner_red_id"))
        login_confirmed = bool(owner_profile.get("login_confirmed"))

        marker_groups = {
            "logged_out": [marker for marker in LIVE_UI_LOGGED_OUT_MARKERS if marker in xml],
            "device_risk": [marker for marker in LIVE_UI_DEVICE_RISK_MARKERS if marker in xml],
            "login_prompt": [marker for marker in LIVE_UI_LOGIN_PROMPT_MARKERS if marker in xml],
            "server_error": [marker for marker in LIVE_UI_SERVER_ERROR_MARKERS if marker in xml],
            "network_error": [marker for marker in LIVE_UI_NETWORK_ERROR_MARKERS if marker in xml],
            "home_hints": [marker for marker in LIVE_UI_HOME_HINT_MARKERS if marker in xml],
        }

        if marker_groups["logged_out"]:
            status = "logged_out"
            summary = "界面明确提示该账号已退出登录"
        elif marker_groups["device_risk"]:
            status = "device_risk"
            summary = "界面出现设备/风险校验提示"
        elif marker_groups["login_prompt"]:
            status = "login_prompt"
            summary = "界面落在登录入口"
        elif marker_groups["server_error"]:
            status = "server_error"
            summary = "界面出现服务器异常页面"
        elif marker_groups["network_error"]:
            status = "network_error"
            summary = "界面出现网络异常提示"
        elif login_confirmed or owner_name or owner_uid:
            status = "logged_in_hint"
            summary = "只读快照存在账号资料，且界面未见显式掉线提示"
        elif len(marker_groups["home_hints"]) >= 2:
            status = "app_home_hint"
            summary = "界面更像已进入应用主页，但未识别到明确账号资料"
        else:
            status = "unknown"
            summary = "未从界面判断出明确登录状态"

        return {
            "status": status,
            "summary": summary,
            "marker_groups": marker_groups,
            "owner_profile": owner_profile,
        }

    @classmethod
    def _capture_runtime_validation(
        cls,
        client: Any,
        *,
        snapshot: Optional[dict[str, Any]] = None,
        launch_if_needed: bool = True,
        settle_seconds: float = 4.0,
        package_running_before: Optional[bool] = None,
    ) -> dict[str, Any]:
        if package_running_before is None:
            package_running_before = cls._is_package_running(client)
        else:
            package_running_before = bool(package_running_before)
        started_for_validation = False
        if launch_if_needed and not package_running_before:
            try:
                cls._start_package(client)
                started_for_validation = True
            except Exception:
                started_for_validation = False

        if package_running_before or started_for_validation:
            time.sleep(max(float(settle_seconds or 0), 0.5))

        ui_dump = cls._capture_ui_hierarchy_xml(client)
        xml_text = str(ui_dump.get("xml") or "")
        analysis = cls._analyze_ui_hierarchy(xml_text, snapshot=snapshot)
        return {
            "captured_at": datetime.now().isoformat(timespec="seconds"),
            "package_running_before": package_running_before,
            "started_for_validation": started_for_validation,
            "ui_dump_captured": bool(ui_dump.get("captured")),
            "ui_dump_method": ui_dump.get("method"),
            "ui_dump_errors": list(ui_dump.get("errors") or []),
            "status": analysis.get("status"),
            "summary": analysis.get("summary"),
            "marker_groups": analysis.get("marker_groups"),
        }

    @classmethod
    def _runtime_validation_failure_reason(cls, validation: dict[str, Any], *, phase: str) -> Optional[str]:
        payload = dict(validation or {})
        status = str(payload.get("status") or "").strip().lower()
        summary = str(payload.get("summary") or "").strip()
        if status in {"logged_out", "device_risk", "login_prompt"}:
            return summary or f"{phase}阶段检测到不安全的登录状态: {status}"
        return None

    @classmethod
    def _normalize_archive_entry(cls, remote_path: str) -> str:
        normalized = str(remote_path or "").replace("\\", "/").lstrip("/")
        while normalized.startswith("./"):
            normalized = normalized[2:]
        return normalized

    @classmethod
    def _parse_remote_file_infos(cls, output: Any) -> list[RemoteFileInfo]:
        files: list[RemoteFileInfo] = []
        for line in str(output or "").splitlines():
            cleaned = line.strip()
            if not cleaned or "|" not in cleaned:
                continue
            try:
                remote_path, size, mtime = cleaned.split("|", 2)
                path = remote_path.strip()
                if not path:
                    continue
                files.append(
                    RemoteFileInfo(
                        remote_path=path,
                        size=int(str(size).strip() or "0"),
                        mtime=int(str(mtime).strip() or "0"),
                    )
                )
            except Exception:
                continue
        return files

    @classmethod
    def _list_remote_files_with_stats_no_exists(cls, client: Any, directories: list[str]) -> list[RemoteFileInfo]:
        dirs = [
            str(directory or "").strip().rstrip("/")
            for directory in (directories or [])
            if str(directory or "").strip()
        ]
        if not dirs:
            return []
        commands = [
            f"find {cls._quote(directory)} -maxdepth 1 -type f -exec stat -c '%n|%s|%Y' {{}} \\; 2>/dev/null || true"
            for directory in dirs
        ]
        try:
            output = cls._shell(client, "; ".join(commands))
        except Exception:
            return []
        return cls._parse_remote_file_infos(output)

    @classmethod
    def _collect_app_state_private_file_infos(cls, client: Any, private_root: Optional[str]) -> list[RemoteFileInfo]:
        if not private_root:
            return []

        root = private_root.rstrip("/")
        scan_dirs = [
            f"{root}/{relative_dir}"
            for relative_dir in (
                "shared_prefs",
                "files/mmkv",
                "databases",
                *CORE_STATE_EXTRA_DIR_SUFFIXES,
                *CORE_WEBVIEW_STATE_DIR_SUFFIXES,
            )
        ]
        selected = cls._list_remote_files_with_stats_no_exists(client, scan_dirs)
        selected.extend(
            cls._remote_file_infos_by_path(
                client,
                [f"{root}/{suffix}" for suffix in CORE_WEBVIEW_STATE_FILE_SUFFIXES],
            ).values()
        )

        return cls._dedupe_file_infos(selected)

    @staticmethod
    def _archive_manifest_path(archive_path: Path) -> Path:
        name = archive_path.name
        if name.endswith(".tar.gz"):
            stem = name[:-7]
        else:
            stem = archive_path.stem
        return archive_path.with_name(f"{stem}.manifest.json")

    @classmethod
    def _load_local_archive_manifest(cls, archive_path: Path) -> dict[str, Any]:
        manifest_path = cls._archive_manifest_path(Path(archive_path))
        if not manifest_path.exists():
            return {}
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _format_bytes(value: int) -> str:
        units = ["B", "KB", "MB", "GB", "TB"]
        amount = float(max(int(value or 0), 0))
        for unit in units:
            if amount < 1024 or unit == units[-1]:
                return f"{amount:.2f} {unit}"
            amount /= 1024
        return f"{amount:.2f} TB"

    @classmethod
    def _wait_package_running(
        cls,
        client: Any,
        package: str = XHS_PACKAGE,
        *,
        timeout_seconds: int = 10,
        interval_seconds: float = 1.0,
    ) -> bool:
        deadline = time.time() + max(int(timeout_seconds or 0), 0)
        original_timeout = getattr(client, "timeout", None)
        try:
            if original_timeout not in (None, ""):
                try:
                    client.timeout = min(float(original_timeout), 3.0)
                except Exception:
                    client.timeout = 3.0
            else:
                client.timeout = 3.0

            while time.time() <= deadline:
                if cls._is_package_running(client, package):
                    return True
                time.sleep(max(float(interval_seconds or 0.5), 0.2))
            return cls._is_package_running(client, package)
        finally:
            try:
                if original_timeout not in (None, ""):
                    client.timeout = original_timeout
            except Exception:
                pass

    @classmethod
    def _wait_proxy_ready(
        cls,
        client: Any,
        *,
        timeout_seconds: int = 20,
        interval_seconds: float = 1.0,
    ) -> dict[str, Any]:
        query_proxy_status = getattr(client, "query_proxy_status", None)
        if not callable(query_proxy_status):
            return {
                "supported": False,
                "ready": None,
                "reason": "query_proxy_status_unavailable",
            }

        deadline = time.time() + max(int(timeout_seconds or 0), 1)
        last_payload: Any = None
        original_timeout = getattr(client, "timeout", None)
        try:
            if original_timeout not in (None, ""):
                try:
                    client.timeout = min(float(original_timeout), 3.0)
                except Exception:
                    client.timeout = 3.0
            else:
                client.timeout = 3.0

            while time.time() <= deadline:
                try:
                    payload = query_proxy_status()
                    last_payload = payload
                    data = payload.get("data") if isinstance(payload, dict) else {}
                    status = data.get("status") if isinstance(data, dict) else None
                    status_text = str((data or {}).get("statusText") or "")
                    if status in (1, "1", True) or "已启动" in status_text or "start" in status_text.lower():
                        return {
                            "supported": True,
                            "ready": True,
                            "payload": payload,
                        }
                except Exception as exc:  # noqa: BLE001
                    last_payload = {"error": str(exc)}
                time.sleep(max(float(interval_seconds or 0.5), 0.2))
        finally:
            try:
                if original_timeout not in (None, ""):
                    client.timeout = original_timeout
            except Exception:
                pass

        return {
            "supported": True,
            "ready": False,
            "payload": last_payload,
        }

    @classmethod
    def _plan_backup(
        cls,
        client: Any,
        *,
        profile: str,
        include_external: bool,
    ) -> dict[str, Any]:
        requested_profile = str(profile or "").lower().strip()
        if requested_profile == "full":
            normalized_profile = "full"
        elif requested_profile in {"state", APP_STATE_BACKUP_PROFILE, "smart", "minimal", "default"}:
            normalized_profile = APP_STATE_BACKUP_PROFILE
        else:
            normalized_profile = DEFAULT_BACKUP_PROFILE
        private_root = cls._resolve_private_root(client)
        external_root = cls._resolve_external_root(client, include_external=include_external)

        if normalized_profile == "full":
            if not private_root and not external_root:
                raise RuntimeError("云机内未找到小红书私有目录或外置目录")
            selected_remote_paths = []
            if private_root:
                selected_remote_paths.append(private_root)
            if external_root:
                selected_remote_paths.append(external_root)
            private_size_bytes = cls._remote_dir_size(client, private_root) if private_root else 0
            external_size_bytes = cls._remote_dir_size(client, external_root) if external_root else 0
            return {
                "profile": "full",
                "private_root": private_root,
                "external_root": external_root,
                "selected_remote_paths": selected_remote_paths,
                "selected_files": [],
                "selected_file_count": 0,
                "private_size_bytes": private_size_bytes,
                "external_size_bytes": external_size_bytes,
                "raw_size_bytes": private_size_bytes + external_size_bytes,
                "scope_summary": "整目录备份（包含应用目录下全部文件）",
            }

        selected_files = cls._collect_app_state_private_file_infos(client, private_root)
        empty_message = "未识别到可用于恢复应用状态的小红书文件"
        scope_summary = "精简完整备份（账号数据 / 数据库 / MMKV / 登录资源 / WebView 状态；不含大缓存/运行库/素材）"
        if not selected_files:
            raise RuntimeError(empty_message)
        raw_size_bytes = sum(max(int(item.size or 0), 0) for item in selected_files)
        return {
            "profile": normalized_profile,
            "private_root": private_root,
            "external_root": None,
            "selected_remote_paths": [item.remote_path for item in selected_files],
            "selected_files": selected_files,
            "selected_file_count": len(selected_files),
            "private_size_bytes": raw_size_bytes,
            "external_size_bytes": 0,
            "raw_size_bytes": raw_size_bytes,
            "scope_summary": scope_summary,
        }

    @classmethod
    def _capture_package_profile(
        cls,
        client: Any,
        package: str = XHS_PACKAGE,
        *,
        package_dump: Optional[str] = None,
    ) -> dict[str, Any]:
        apk_path = cls._resolve_package_apk_path(client, package)
        profile = {
            "package": package,
            "installed": bool(apk_path),
            "apk_path": apk_path,
            "apk_path_exists": bool(apk_path and cls._path_exists(client, apk_path)),
        }
        if not apk_path:
            return profile

        if package_dump is None:
            try:
                package_dump = cls._shell(client, f"dumpsys package {cls._quote(package)} 2>/dev/null || true")
            except Exception:
                return profile
        text = str(package_dump or "")
        patterns = {
            "version_name": r"^\s*versionName=(.+?)\s*$",
            "version_code": r"^\s*versionCode=([^\s]+)",
            "first_install_time": r"^\s*firstInstallTime=(.+?)\s*$",
            "last_update_time": r"^\s*lastUpdateTime=(.+?)\s*$",
        }
        for key, pattern in patterns.items():
            match = re.search(pattern, text, flags=re.MULTILINE)
            if match:
                profile[key] = match.group(1).strip()
        return profile

    @classmethod
    def _compare_package_profiles(
        cls,
        source_profile: dict[str, Any],
        target_profile: dict[str, Any],
    ) -> dict[str, Any]:
        source = dict(source_profile or {})
        target = dict(target_profile or {})
        compared_fields = ("version_name", "version_code")
        mismatches: dict[str, Any] = {}
        for field in compared_fields:
            source_value = cls._clean_scalar(source.get(field))
            target_value = cls._clean_scalar(target.get(field))
            if source_value and target_value and source_value != target_value:
                mismatches[field] = {"source": source_value, "target": target_value}
        return {
            "compatible": not mismatches,
            "compared_fields": list(compared_fields),
            "mismatches": mismatches,
            "source": source,
            "target": target,
        }

    @classmethod
    def _capture_runtime_permission_state(
        cls,
        client: Any,
        package: str = XHS_PACKAGE,
        *,
        package_dump: Optional[str] = None,
    ) -> dict[str, Any]:
        if package_dump is None:
            try:
                package_dump = cls._shell(client, f"dumpsys package {cls._quote(package)} 2>/dev/null || true")
            except Exception as exc:  # noqa: BLE001
                return {
                    "captured_at": datetime.now().isoformat(timespec="seconds"),
                    "package": package,
                    "supported": False,
                    "granted_permissions": [],
                    "denied_permissions": [],
                    "error": str(exc),
                }

        granted: list[str] = []
        denied: list[str] = []
        in_runtime_section = False
        parsed_any = False
        for raw_line in str(package_dump or "").splitlines():
            line = str(raw_line or "")
            if re.match(r"^\s*runtime permissions:\s*$", line, flags=re.IGNORECASE):
                in_runtime_section = True
                continue
            if not in_runtime_section:
                continue
            match = re.search(r"^\s*([A-Za-z0-9_.]+):\s*granted=(true|false)\b", line, flags=re.IGNORECASE)
            if match:
                parsed_any = True
                permission = match.group(1).strip()
                if match.group(2).lower() == "true":
                    granted.append(permission)
                else:
                    denied.append(permission)
                continue
            if parsed_any and line.strip() and not line.startswith(" "):
                break

        granted = sorted({item for item in granted if cls._clean_scalar(item)})
        denied = sorted({item for item in denied if cls._clean_scalar(item)})
        return {
            "captured_at": datetime.now().isoformat(timespec="seconds"),
            "package": package,
            "supported": parsed_any,
            "granted_permissions": granted,
            "denied_permissions": denied,
        }

    @classmethod
    def _apply_runtime_permission_state(
        cls,
        client: Any,
        permission_state: Optional[dict[str, Any]],
        *,
        package: str = XHS_PACKAGE,
    ) -> dict[str, Any]:
        state = dict(permission_state or {})
        requested_grants = [
            permission
            for permission in (
                cls._clean_scalar(item) for item in (state.get("granted_permissions") or [])
            )
            if permission
        ]
        requested_revokes = [
            permission
            for permission in (
                cls._clean_scalar(item) for item in (state.get("denied_permissions") or [])
            )
            if permission
        ]
        if not requested_grants and not requested_revokes:
            return {
                "applied": False,
                "reason": "missing_granted_permissions",
                "requested_grants": [],
                "requested_revokes": [],
            }

        command_errors: list[dict[str, Any]] = []
        for permission in requested_grants:
            try:
                cls._shell(
                    client,
                    f"pm grant {cls._quote(package)} {cls._quote(permission)} >/dev/null 2>&1 || true",
                )
            except Exception as exc:  # noqa: BLE001
                command_errors.append({"permission": permission, "error": str(exc)})
        for permission in requested_revokes:
            try:
                cls._shell(
                    client,
                    f"pm revoke {cls._quote(package)} {cls._quote(permission)} >/dev/null 2>&1 || true",
                )
            except Exception as exc:  # noqa: BLE001
                command_errors.append({"permission": permission, "revoke": True, "error": str(exc)})

        verification = cls._capture_runtime_permission_state(client, package=package)
        granted_after = set(verification.get("granted_permissions") or [])
        confirmed_grants = [permission for permission in requested_grants if permission in granted_after]
        missing_grants = [permission for permission in requested_grants if permission not in granted_after]
        confirmed_revokes = [permission for permission in requested_revokes if permission not in granted_after]
        still_granted_after_revoke = [permission for permission in requested_revokes if permission in granted_after]
        return {
            "applied": bool(confirmed_grants or confirmed_revokes),
            "requested_grants": requested_grants,
            "requested_revokes": requested_revokes,
            "confirmed_grants": confirmed_grants,
            "missing_grants": missing_grants,
            "confirmed_revokes": confirmed_revokes,
            "still_granted_after_revoke": still_granted_after_revoke,
            "command_errors": command_errors,
            "verification": verification,
        }

    @classmethod
    def _clear_logcat(cls, client: Any) -> None:
        try:
            cls._shell(client, "logcat -c >/dev/null 2>&1 || true")
        except Exception:
            pass

    @classmethod
    def _read_selinux_context(cls, client: Any, path: str) -> Optional[str]:
        try:
            output = cls._shell(client, f"ls -Zd {cls._quote(path)} 2>/dev/null || true")
        except Exception:
            return None
        for line in reversed(str(output or "").splitlines()):
            cleaned = line.strip()
            if not cleaned:
                continue
            parts = cleaned.split()
            if not parts:
                continue
            context = cls._clean_scalar(parts[0])
            if context:
                return context
        return None

    @classmethod
    def _capture_external_storage_health(
        cls,
        client: Any,
        *,
        sample_log_lines: int = 250,
    ) -> dict[str, Any]:
        root_entries: list[dict[str, Any]] = []
        existing_root_count = 0
        invalid_contexts: list[dict[str, Any]] = []
        for path in EXTERNAL_ROOT_CANDIDATES:
            exists = cls._path_exists(client, path)
            context = cls._read_selinux_context(client, path) if exists else None
            context_ok = (not exists) or bool(
                str(context or "").startswith(EXPECTED_EXTERNAL_APP_CONTEXT_PREFIX)
            )
            cache_dir = f"{path.rstrip('/')}/cache"
            files_dir = f"{path.rstrip('/')}/files"
            entry = {
                "path": path,
                "exists": exists,
                "selinux_context": context,
                "context_ok": context_ok,
                "cache_dir_exists": bool(exists and cls._path_exists(client, cache_dir)),
                "files_dir_exists": bool(exists and cls._path_exists(client, files_dir)),
            }
            if exists:
                existing_root_count += 1
                if not context_ok:
                    invalid_contexts.append(entry)
            root_entries.append(entry)

        try:
            raw_logcat = cls._shell(client, f"logcat -d -t {max(int(sample_log_lines or 0), 50)} 2>/dev/null || true")
        except Exception:
            raw_logcat = ""
        raw_log_text = str(raw_logcat or "")
        error_markers = [marker for marker in EXTERNAL_STORAGE_HEALTH_ERROR_MARKERS if marker in raw_log_text]
        relevant_log_lines = [
            line.strip()
            for line in raw_log_text.splitlines()
            if line.strip()
            and (
                XHS_PACKAGE in line
                or "ContextImpl" in line
                or "AndroidRuntime" in line
                or "vold" in line
                or any(marker in line for marker in EXTERNAL_STORAGE_HEALTH_ERROR_MARKERS)
            )
        ][:30]

        if invalid_contexts or error_markers:
            status = "failed"
            summary = "小红书外置目录健康检查失败，存在异常 label 或存储错误日志"
        elif existing_root_count <= 0:
            status = "warning"
            summary = "尚未观察到小红书外置目录，需等应用首启后再确认"
        else:
            status = "success"
            summary = "小红书外置目录存在，且未观察到明显的存储异常"

        return {
            "status": status,
            "summary": summary,
            "expected_selinux_context_prefix": EXPECTED_EXTERNAL_APP_CONTEXT_PREFIX,
            "root_entries": root_entries,
            "error_markers": error_markers,
            "relevant_log_lines": relevant_log_lines,
        }

    @classmethod
    def _attempt_external_storage_auto_repair(
        cls,
        client: Any,
        *,
        restart_app: bool,
        wait_after_start_seconds: float = 3.0,
    ) -> dict[str, Any]:
        cls._stop_package(client)
        remove_commands = [f"rm -rf {cls._quote(path)}" for path in EXTERNAL_ROOT_CANDIDATES]
        remove_commands.append("sync >/dev/null 2>&1 || true")
        cls._shell(client, "; ".join(remove_commands))
        cls._clear_logcat(client)

        app_running_after_repair = False
        if restart_app:
            cls._start_package(client)
            app_running_after_repair = cls._wait_package_running(client, timeout_seconds=10)
            if app_running_after_repair:
                time.sleep(max(float(wait_after_start_seconds or 0), 0.5))

        return {
            "attempted": True,
            "app_running_after_repair": app_running_after_repair,
            "health": cls._capture_external_storage_health(client),
        }

    @classmethod
    def _decode_service_call_digit_payload(cls, raw_output: Any) -> Optional[str]:
        text = str(raw_output or "")
        if not text.strip():
            return None
        quoted_parts = re.findall(r"'([^']*)'", text)
        if quoted_parts:
            digits = re.sub(r"\D", "", "".join(quoted_parts))
            if digits:
                return digits
        digit_groups = re.findall(r"00([0-9a-fA-F]{2})", text)
        decoded = "".join(
            chr(int(group, 16))
            for group in digit_groups
            if 0x30 <= int(group, 16) <= 0x39
        )
        return decoded or None

    @classmethod
    def _capture_telephony_siminfo(cls, client: Any) -> dict[str, Any]:
        try:
            raw = cls._shell(client, "content query --uri content://telephony/siminfo 2>/dev/null | sed -n '1,8p'")
        except Exception:
            raw = ""
        line = ""
        for candidate in str(raw or "").splitlines():
            if "Row:" in candidate:
                line = candidate
                break
        if not line:
            return {"supported": False, "raw": str(raw or "").strip()}

        parsed: dict[str, Any] = {"supported": True, "raw": line}
        for field in (
            "icc_id",
            "card_id",
            "carrier_name",
            "number",
            "mcc_string",
            "mnc_string",
            "iso_country_code",
            "imsi",
            "sim_id",
        ):
            match = re.search(rf"(?:^|, ){re.escape(field)}=([^,]+)", line)
            if match:
                parsed[field] = cls._clean_scalar(match.group(1))
        return parsed

    @classmethod
    def _capture_explicit_device_overlay(cls, client: Any) -> dict[str, Any]:
        try:
            wifi_dump = cls._shell(client, "dumpsys wifi 2>/dev/null || true")
        except Exception:
            wifi_dump = ""
        try:
            telephony_dump = cls._shell(client, "dumpsys telephony.registry 2>/dev/null || true")
        except Exception:
            telephony_dump = ""
        try:
            phone_dump = cls._shell(client, "dumpsys phone 2>/dev/null || true")
        except Exception:
            phone_dump = ""
        try:
            location_dump = cls._shell(client, "dumpsys location 2>/dev/null || true")
        except Exception:
            location_dump = ""
        telephony_siminfo = cls._capture_telephony_siminfo(client)

        prop_values = {
            "ro.product.manufacturer": cls._read_system_property(client, "ro.product.manufacturer"),
            "ro.product.brand": cls._read_system_property(client, "ro.product.brand"),
            "ro.product.model": cls._read_system_property(client, "ro.product.model"),
            "ro.product.name": cls._read_system_property(client, "ro.product.name"),
            "ro.product.device": cls._read_system_property(client, "ro.product.device"),
            "ro.build.display.id": cls._read_system_property(client, "ro.build.display.id"),
            "ro.build.fingerprint": cls._read_system_property(client, "ro.build.fingerprint"),
            "ro.serialno": cls._read_system_property(client, "ro.serialno")
            or cls._read_system_property(client, "ro.boot.serialno"),
            "ro.build.version.release": cls._read_system_property(client, "ro.build.version.release"),
            "ro.build.version.sdk": cls._read_system_property(client, "ro.build.version.sdk"),
            "persist.sys.timezone": cls._read_system_property(client, "persist.sys.timezone"),
            "gsm.sim.operator.numeric": cls._read_system_property(client, "gsm.sim.operator.numeric")
            or cls._read_system_property(client, "gsm.operator.numeric"),
            "gsm.sim.operator.alpha": cls._read_system_property(client, "gsm.sim.operator.alpha")
            or cls._read_system_property(client, "gsm.operator.alpha"),
            "gsm.operator.numeric": cls._read_system_property(client, "gsm.operator.numeric"),
            "gsm.operator.alpha": cls._read_system_property(client, "gsm.operator.alpha"),
            "gsm.operator.iso-country": cls._read_system_property(client, "gsm.operator.iso-country"),
            "sim.imsi": cls._read_system_property(client, "sim.imsi"),
            "net.wifi.mac": cls._read_system_property(client, "net.wifi.mac"),
            "wifi.ssid": cls._read_system_property(client, "wifi.ssid"),
            "persist.sys.locale": cls._read_system_property(client, "persist.sys.locale"),
            "android.id": cls._shell_value(client, "settings get secure android_id")
            or cls._read_system_property(client, "android.id"),
        }
        wifi_mac = cls._shell_extract(
            client,
            ["getprop net.wifi.mac", "cat /sys/class/net/wlan0/address"],
            [r"\b([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})\b"],
            fallback_to_last_line=False,
        ) or cls._extract_patterns_from_text(
            wifi_dump,
            [r"\b([0-9a-fA-F]{2}(?::[0-9a-fA-F]{2}){5})\b"],
        )
        wifi_ssid = cls._shell_extract(
            client,
            ["getprop wifi.ssid"],
            [r'SSID[:=]\s*"?([^"\n]+)"?'],
            fallback_to_last_line=False,
        ) or cls._extract_patterns_from_text(
            wifi_dump,
            [r'SSID[:=]\s*"?([^"\n]+)"?'],
        )
        wifi_bssid = cls._extract_patterns_from_text(
            wifi_dump,
            [r"BSSID[:=]\s*([0-9a-fA-F:]{17})"],
        )
        if wifi_mac:
            prop_values["net.wifi.mac"] = wifi_mac
        if wifi_ssid:
            prop_values["wifi.ssid"] = wifi_ssid

        imei = cls._shell_extract(
            client,
            [
                "getprop persist.radio.imei",
                "getprop ril.gsm.imei",
                "getprop ro.ril.oem.imei",
                "getprop gsm.imei",
            ],
            [
                r"(?:IMEI|Imei|Device ID|DeviceId)[^0-9]*([0-9]{14,17})",
                r"\b(\d{14,17})\b",
            ],
            fallback_to_last_line=False,
        ) or cls._extract_patterns_from_text(
            phone_dump,
            [
                r"(?:IMEI|Imei|Device ID|DeviceId)[^0-9]*([0-9]{14,17})",
                r"\b(\d{14,17})\b",
            ],
        )
        if not imei:
            for command in (
                "service call iphonesubinfo 1 s16 com.android.shell",
                "service call iphonesubinfo 2 s16 com.android.shell",
                "service call iphonesubinfo 4 i32 0 s16 com.android.shell s16 com.android.shell",
                "service call iphonesubinfo 5 i32 1 s16 com.android.shell s16 com.android.shell",
            ):
                try:
                    imei = cls._decode_service_call_digit_payload(cls._shell(client, command))
                except Exception:
                    imei = None
                if imei and re.fullmatch(r"\d{14,17}", imei or ""):
                    break
        imsi = cls._shell_extract(
            client,
            [
                "getprop sim.imsi",
                "getprop ril.imsi",
            ],
            [
                r"(?:IMSI|Subscriber ID|SubscriberId)[^0-9]*([0-9]{14,16})",
                r"\b(\d{14,16})\b",
            ],
            fallback_to_last_line=False,
        ) or cls._extract_patterns_from_text(
            phone_dump,
            [
                r"(?:IMSI|Subscriber ID|SubscriberId)[^0-9]*([0-9]{14,16})",
                r"\b(\d{14,16})\b",
            ],
        ) or cls._clean_scalar(prop_values.get("sim.imsi"))
        if not imsi:
            imsi = cls._clean_scalar((telephony_siminfo or {}).get("imsi"))
        if not imsi:
            for command in (
                "service call iphonesubinfo 8 s16 com.android.shell",
                "service call iphonesubinfo 9 s16 com.android.shell",
                "service call iphonesubinfo 10 i32 1 s16 com.android.shell s16 com.android.shell",
            ):
                try:
                    imsi = cls._decode_service_call_digit_payload(cls._shell(client, command))
                except Exception:
                    imsi = None
                if imsi and re.fullmatch(r"\d{14,16}", imsi or ""):
                    break
        iccid = cls._shell_extract(
            client,
            [
                "getprop ril.iccid.sim1",
                "getprop vendor.ril.iccid.sim1",
                "getprop persist.radio.iccid",
                "getprop gsm.sim.serial",
            ],
            [
                r"(?:ICCID|Icc Serial)[^0-9]*(89\d{15,22})",
                r"\b(89\d{15,22})\b",
            ],
            fallback_to_last_line=False,
        ) or cls._extract_patterns_from_text(
            phone_dump,
            [
                r"(?:ICCID|Icc Serial)[^0-9]*(89\d{15,22})",
                r"\b(89\d{15,22})\b",
            ],
        )
        if not iccid:
            iccid = cls._clean_scalar((telephony_siminfo or {}).get("icc_id") or (telephony_siminfo or {}).get("card_id"))
        if not iccid:
            try:
                iccid = cls._decode_service_call_digit_payload(cls._shell(client, "service call iphonesubinfo 12"))
            except Exception:
                iccid = None
        gaid = cls._shell_extract(
            client,
            [
                "settings get secure advertising_id",
                "settings get global advertising_id",
            ],
            [r"\b([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\b"],
            fallback_to_last_line=False,
        )
        phone_number = cls._shell_extract(
            client,
            [
                "getprop gsm.sim.phone-number",
                "getprop persist.radio.msisdn",
                "getprop ril.msisdn",
            ],
            [
                r"(?:MSISDN|Line1 Number|line1Number|phone number)[^0-9]*(1\d{10})",
                r"\b(1\d{10})\b",
            ],
            fallback_to_last_line=False,
        ) or cls._extract_patterns_from_text(
            phone_dump,
            [
                r"(?:MSISDN|Line1 Number|line1Number|phone number)[^0-9]*(1\d{10})",
                r"\b(1\d{10})\b",
            ],
        )
        if not phone_number:
            raw_number = cls._clean_scalar((telephony_siminfo or {}).get("number"))
            if raw_number:
                phone_number = re.sub(r"^\+?86", "", raw_number)

        persisted_fingerprint_snapshot = cls._load_persisted_device_fingerprint_snapshot(client)
        persisted_fingerprint = dict((persisted_fingerprint_snapshot or {}).get("fingerprint") or {})
        persisted_summary = dict((persisted_fingerprint_snapshot or {}).get("summary") or {})
        persisted_used_fields: list[str] = []

        persisted_imei = cls._valid_numeric_identity(
            persisted_summary.get("imei") or persisted_fingerprint.get("imei"),
            r"\d{14,17}",
        )
        if not cls._valid_numeric_identity(imei, r"\d{14,17}") and persisted_imei:
            imei = persisted_imei
            persisted_used_fields.append("imei")
        persisted_imsi = cls._valid_numeric_identity(
            persisted_summary.get("imsi") or persisted_fingerprint.get("imsi"),
            r"\d{14,16}",
        )
        if not cls._valid_numeric_identity(imsi, r"\d{14,16}") and persisted_imsi:
            imsi = persisted_imsi
            persisted_used_fields.append("imsi")
        persisted_iccid = cls._valid_numeric_identity(
            persisted_summary.get("iccid") or persisted_fingerprint.get("iccid"),
            r"89\d{15,22}",
        )
        if not cls._valid_numeric_identity(iccid, r"89\d{15,22}") and persisted_iccid:
            iccid = persisted_iccid
            persisted_used_fields.append("iccid")
        if not phone_number:
            phone_number = cls._clean_scalar(
                persisted_summary.get("phone_number") or persisted_fingerprint.get("phonenumber")
            )

        operator_numeric = cls._clean_scalar(
            prop_values.get("gsm.sim.operator.numeric") or prop_values.get("gsm.operator.numeric")
        )
        operator_numeric = operator_numeric or cls._clean_scalar(
            persisted_summary.get("operator_code") or persisted_fingerprint.get("opercode")
        )
        if not operator_numeric:
            mcc_string = cls._clean_scalar((telephony_siminfo or {}).get("mcc_string"))
            mnc_string = cls._clean_scalar((telephony_siminfo or {}).get("mnc_string"))
            if mcc_string and mnc_string:
                operator_numeric = f"{mcc_string}{mnc_string}"
        operator_alpha = cls._clean_scalar(
            prop_values.get("gsm.sim.operator.alpha") or prop_values.get("gsm.operator.alpha")
        )
        operator_alpha = operator_alpha or cls._clean_scalar(
            persisted_summary.get("operator_name") or persisted_fingerprint.get("opername")
        )
        if not operator_alpha:
            operator_alpha = cls._clean_scalar((telephony_siminfo or {}).get("carrier_name"))
        mcc = operator_numeric[:3] if operator_numeric and len(operator_numeric) >= 5 else None
        mnc = operator_numeric[3:] if operator_numeric and len(operator_numeric) >= 5 else None

        locale = (
            cls._read_system_property(client, "persist.sys.locale")
            or cls._read_system_property(client, "ro.product.locale")
            or ""
        )
        locale_match = re.match(r"^\s*([a-zA-Z]{2,3})(?:[-_])([a-zA-Z]{2})", locale)
        language = locale_match.group(1).lower() if locale_match else (
            cls._read_system_property(client, "ro.product.locale.language") or None
        )
        country = locale_match.group(2).upper() if locale_match else (
            cls._read_system_property(client, "ro.product.locale.region")
            or cls._read_system_property(client, "gsm.operator.iso-country")
            or None
        )
        timezone = cls._clean_scalar(prop_values.get("persist.sys.timezone"))
        timezone = timezone or cls._clean_scalar(persisted_summary.get("timezone") or persisted_fingerprint.get("timezone"))
        language = cls._clean_scalar(language) or cls._clean_scalar(
            persisted_summary.get("language") or persisted_fingerprint.get("language")
        )
        country = cls._clean_scalar(country) or cls._clean_scalar(
            persisted_summary.get("country") or persisted_fingerprint.get("country")
        )
        lac = (
            cls._extract_patterns_from_text(telephony_dump, [r"\bmLac=(\d+)\b", r"\blac[:= ]+(\d+)\b"])
            or cls._extract_patterns_from_text(phone_dump, [r"\bmLac=(\d+)\b", r"\blac[:= ]+(\d+)\b"])
            or cls._clean_scalar(persisted_fingerprint.get("lac"))
        )
        cid = (
            cls._extract_patterns_from_text(telephony_dump, [r"\bmCid=(\d+)\b", r"\bcid[:= ]+(\d+)\b"])
            or cls._extract_patterns_from_text(phone_dump, [r"\bmCid=(\d+)\b", r"\bcid[:= ]+(\d+)\b"])
            or cls._clean_scalar(persisted_fingerprint.get("cid"))
        )
        lat = (
            cls._extract_patterns_from_text(location_dump, [r"\blat(?:itude)?[:= ]+(-?\d+(?:\.\d+)?)\b"])
            or cls._extract_patterns_from_text(phone_dump, [r"\blat(?:itude)?[:= ]+(-?\d+(?:\.\d+)?)\b"])
            or cls._clean_scalar(persisted_fingerprint.get("lat"))
        )
        lon = (
            cls._extract_patterns_from_text(location_dump, [r"\blon(?:gitude)?[:= ]+(-?\d+(?:\.\d+)?)\b"])
            or cls._extract_patterns_from_text(phone_dump, [r"\blon(?:gitude)?[:= ]+(-?\d+(?:\.\d+)?)\b"])
            or cls._clean_scalar(persisted_fingerprint.get("lon"))
        )

        fingerprint_fields = {
            "imei": imei,
            "imsi": imsi,
            "iccid": iccid,
            "gaid": gaid,
            "phonenumber": phone_number,
            "lat": lat,
            "lon": lon,
            "lac": lac,
            "cid": cid,
            "mcc": mcc,
            "mnc": mnc,
            "opercode": operator_numeric,
            "opername": operator_alpha,
            "country": country,
            "language": language,
            "timezone": timezone,
        }
        fingerprint = {
            key: value
            for key, value in fingerprint_fields.items()
            if cls._clean_scalar(value)
        }

        device_props: list[dict[str, Any]] = []
        for description in DEVICE_PROP_DESCRIPTIONS:
            value = cls._clean_scalar(prop_values.get(description))
            if not value:
                continue
            device_props.append(
                {
                    "id": 0,
                    "name": "PropRw",
                    "description": description,
                    "value": value,
                }
            )

        summary = {
            "manufacturer": cls._clean_scalar(prop_values.get("ro.product.manufacturer")),
            "brand": cls._clean_scalar(prop_values.get("ro.product.brand")),
            "model": cls._clean_scalar(prop_values.get("ro.product.model")),
            "android_release": cls._clean_scalar(prop_values.get("ro.build.version.release")),
            "serial_number": cls._clean_scalar(prop_values.get("ro.serialno")),
            "android_id": cls._clean_scalar(prop_values.get("android.id")),
            "imei": cls._clean_scalar(imei),
            "imsi": cls._clean_scalar(imsi),
            "iccid": cls._clean_scalar(iccid),
            "gaid": cls._clean_scalar(gaid),
            "phone_number": cls._clean_scalar(phone_number),
            "wifi_mac": cls._clean_scalar(wifi_mac),
            "wifi_ssid": cls._clean_scalar(wifi_ssid),
            "wifi_bssid": cls._clean_scalar(wifi_bssid),
            "operator_code": operator_numeric,
            "operator_name": operator_alpha,
            "lac": cls._clean_scalar(lac),
            "cid": cls._clean_scalar(cid),
            "latitude": cls._clean_scalar(lat),
            "longitude": cls._clean_scalar(lon),
            "timezone": timezone,
            "language": cls._clean_scalar(language),
            "country": cls._clean_scalar(country),
        }
        summary = {key: value for key, value in summary.items() if cls._clean_scalar(value)}

        return {
            "captured_at": datetime.now().isoformat(timespec="seconds"),
            "source": "adb_shell_overlay",
            "supported": bool(fingerprint or device_props or summary),
            "fingerprint": fingerprint,
            "device_props": device_props,
            "summary": summary,
            "persisted_fingerprint_snapshot": {
                "used": bool(persisted_used_fields),
                "used_fields": persisted_used_fields,
                "remote_path": (persisted_fingerprint_snapshot or {}).get("_remote_path"),
                "captured_at": (persisted_fingerprint_snapshot or {}).get("captured_at"),
                "source": (persisted_fingerprint_snapshot or {}).get("source"),
            },
        }

    @classmethod
    def _apply_explicit_device_overlay(cls, client: Any, overlay: dict[str, Any]) -> dict[str, Any]:
        payload = dict(overlay or {})
        if not payload or not payload.get("supported"):
            return {"applied": False, "reason": "missing_overlay"}

        results: dict[str, Any] = {"applied": False}
        original_timeout = getattr(client, "timeout", None)
        if original_timeout is not None:
            try:
                client.timeout = max(int(original_timeout or 0), 45)
            except Exception:
                pass
        fingerprint = payload.get("fingerprint") or {}
        summary = payload.get("summary") or {}
        try:
            if isinstance(fingerprint, dict) and fingerprint:
                try:
                    fingerprint_result = client.update_fingerprint(fingerprint)
                    cls._validate_action_payload(fingerprint_result, "回放设备指纹字段")
                    results["fingerprint"] = fingerprint_result
                    results["applied"] = True
                except Exception as exc:  # noqa: BLE001
                    results["fingerprint_error"] = str(exc)

            device_props = payload.get("device_props") or []
            if isinstance(device_props, list) and device_props:
                try:
                    device_prop_result = client.update_device_info(device_props)
                    cls._validate_action_payload(device_prop_result, "回放设备属性")
                    results["device_props"] = device_prop_result
                    results["applied"] = True
                except Exception as exc:  # noqa: BLE001
                    results["device_props_error"] = str(exc)

            language = cls._clean_scalar((fingerprint or {}).get("language"))
            country = cls._clean_scalar((fingerprint or {}).get("country"))
            lat = cls._clean_scalar((fingerprint or {}).get("lat"))
            lon = cls._clean_scalar((fingerprint or {}).get("lon"))
            if language and country and lat not in (None, "") and lon not in (None, ""):
                setter = getattr(client, "set_language_and_country", None)
                if callable(setter):
                    try:
                        locale_result = setter(language, country, float(lat), float(lon))
                        cls._validate_action_payload(locale_result, "回放语言/地区")
                        results["language_and_country"] = locale_result
                        results["applied"] = True
                    except Exception as exc:  # noqa: BLE001
                        results["language_and_country_error"] = str(exc)
            elif language and country:
                results["language_and_country_skipped"] = {
                    "reason": "missing_lat_lon_for_v3",
                    "language": language,
                    "country": country,
                }

            if lat not in (None, "") and lon not in (None, ""):
                setter = getattr(client, "set_location", None)
                if callable(setter):
                    try:
                        location_result = setter(float(lat), float(lon), language or "zh", country or "CN")
                        cls._validate_action_payload(location_result, "回放地理位置")
                        results["location"] = location_result
                        results["applied"] = True
                    except Exception as exc:  # noqa: BLE001
                        results["location_error"] = str(exc)

            requested_android_id = cls._clean_scalar(summary.get("android_id"))
            if requested_android_id:
                try:
                    current_android_id = cls._shell_value(client, "settings get secure android_id")
                except Exception as exc:  # noqa: BLE001
                    current_android_id = None
                    results["android_id_read_error"] = str(exc)
                if cls._clean_scalar(current_android_id) != requested_android_id:
                    try:
                        cls._shell(
                            client,
                            f"settings put secure android_id {cls._quote(requested_android_id)} >/dev/null 2>&1 || true",
                        )
                        verified_android_id = cls._shell_value(client, "settings get secure android_id")
                        results["android_id_shell_fallback"] = {
                            "requested": requested_android_id,
                            "verified": cls._clean_scalar(verified_android_id),
                            "matched": cls._clean_scalar(verified_android_id) == requested_android_id,
                        }
                        if cls._clean_scalar(verified_android_id) == requested_android_id:
                            results["applied"] = True
                    except Exception as exc:  # noqa: BLE001
                        results["android_id_shell_fallback_error"] = str(exc)

            requested_timezone = cls._clean_scalar(
                summary.get("timezone") or (fingerprint or {}).get("timezone")
            )
            if requested_timezone:
                try:
                    current_timezone = cls._read_system_property(client, "persist.sys.timezone")
                except Exception as exc:  # noqa: BLE001
                    current_timezone = None
                    results["timezone_read_error"] = str(exc)
                if cls._clean_scalar(current_timezone) == requested_timezone:
                    results["timezone_shell_fallback"] = {
                        "requested": requested_timezone,
                        "verified": cls._clean_scalar(current_timezone),
                        "matched": True,
                        "changed": False,
                    }
                else:
                    try:
                        for timezone_command in (
                            f"setprop persist.sys.timezone {cls._quote(requested_timezone)} >/dev/null 2>&1 || true",
                            f"settings put global time_zone {cls._quote(requested_timezone)} >/dev/null 2>&1 || true",
                            f"service call alarm 3 s16 {cls._quote(requested_timezone)} >/dev/null 2>&1 || true",
                        ):
                            cls._shell(client, timezone_command)
                        time.sleep(0.2)
                        cls._clear_system_property_cache(client)
                        verified_timezone = cls._read_system_property(client, "persist.sys.timezone")
                        matched = cls._clean_scalar(verified_timezone) == requested_timezone
                        results["timezone_shell_fallback"] = {
                            "requested": requested_timezone,
                            "previous": cls._clean_scalar(current_timezone),
                            "verified": cls._clean_scalar(verified_timezone),
                            "matched": matched,
                            "changed": True,
                        }
                        if matched:
                            results["applied"] = True
                    except Exception as exc:  # noqa: BLE001
                        results["timezone_shell_fallback_error"] = str(exc)

            requested_operator_code = cls._clean_scalar(summary.get("operator_code"))
            requested_operator_name = cls._clean_scalar(summary.get("operator_name"))
            requested_country = cls._clean_scalar(summary.get("country"))
            operator_prop_commands: list[tuple[str, str]] = []
            if requested_operator_code:
                operator_prop_commands.extend(
                    [
                        ("gsm.sim.operator.numeric", requested_operator_code),
                        ("gsm.operator.numeric", requested_operator_code),
                    ]
                )
            if requested_operator_name:
                operator_prop_commands.extend(
                    [
                        ("gsm.sim.operator.alpha", requested_operator_name),
                        ("gsm.operator.alpha", requested_operator_name),
                    ]
                )
            if requested_country:
                operator_prop_commands.append(("gsm.operator.iso-country", str(requested_country).lower()))
            if operator_prop_commands:
                operator_prop_results: list[dict[str, Any]] = []
                for prop_name, requested_value in operator_prop_commands:
                    try:
                        current_value = cls._shell_value(client, f"getprop {cls._quote(prop_name)}")
                    except Exception:
                        current_value = None
                    if cls._clean_scalar(current_value) == requested_value:
                        operator_prop_results.append(
                            {
                                "prop": prop_name,
                                "requested": requested_value,
                                "verified": cls._clean_scalar(current_value),
                                "matched": True,
                                "changed": False,
                            }
                        )
                        continue
                    try:
                        cls._shell(
                            client,
                            f"setprop {cls._quote(prop_name)} {cls._quote(requested_value)} >/dev/null 2>&1 || true",
                        )
                        cls._clear_system_property_cache(client)
                        verified_value = cls._shell_value(client, f"getprop {cls._quote(prop_name)}")
                        matched = cls._clean_scalar(verified_value) == requested_value
                        operator_prop_results.append(
                            {
                                "prop": prop_name,
                                "requested": requested_value,
                                "verified": cls._clean_scalar(verified_value),
                                "matched": matched,
                                "changed": True,
                            }
                        )
                        if matched:
                            results["applied"] = True
                    except Exception as exc:  # noqa: BLE001
                        operator_prop_results.append(
                            {
                                "prop": prop_name,
                                "requested": requested_value,
                                "error": str(exc),
                                "matched": False,
                            }
                        )
                results["operator_prop_shell_fallback"] = operator_prop_results

            requested_serial = cls._clean_scalar(summary.get("serial_number"))
            if requested_serial:
                try:
                    verified_serial = cls._shell_value(client, "getprop ro.serialno")
                    results["serial_verification"] = {
                        "requested": requested_serial,
                        "verified": cls._clean_scalar(verified_serial),
                        "matched": cls._clean_scalar(verified_serial) == requested_serial,
                    }
                    if cls._clean_scalar(verified_serial) != requested_serial:
                        serial_reason = "serial_shell_and_v3_prop_update_unavailable"
                        if "device_props_error" in results:
                            serial_reason = f"{serial_reason}: {results['device_props_error']}"
                        results["serial_locked"] = {
                            "requested": requested_serial,
                            "verified": cls._clean_scalar(verified_serial),
                            "reason": serial_reason,
                        }
                except Exception as exc:  # noqa: BLE001
                    results["serial_verification_error"] = str(exc)
        finally:
            if original_timeout is not None:
                try:
                    client.timeout = original_timeout
                except Exception:
                    pass

        return results

    @classmethod
    def _build_myt_device_profile(cls, runtime: CloudRuntime) -> dict[str, Any]:
        cloud_item = dict(runtime.cloud_item or {})
        proxy_config = {
            "ip": str(cloud_item.get("s5IP") or "").strip(),
            "port": int(str(cloud_item.get("s5Port") or "0") or "0") if str(cloud_item.get("s5Port") or "").strip().isdigit() else None,
            "username": str(cloud_item.get("s5User") or "").strip(),
            "password": str(cloud_item.get("s5Password") or "").strip(),
            "type": int(str(cloud_item.get("s5Type") or "2") or "2") if str(cloud_item.get("s5Type") or "").strip().isdigit() else 2,
        }
        if not proxy_config["ip"] or not proxy_config["port"]:
            proxy_config = {}

        return {
            "source": "myt_host_api",
            "captured_at": datetime.now().isoformat(timespec="seconds"),
            "cloud_name": runtime.cloud_name,
            "host_api_url": runtime.host_api_url,
            "android_type": str(cloud_item.get("androidType") or "").strip() or None,
            "index_num": cloud_item.get("indexNum"),
            "model_path": str(cloud_item.get("modelPath") or "").strip() or None,
            "image": str(cloud_item.get("image") or "").strip() or None,
            "network_name": str(cloud_item.get("networkName") or "").strip() or None,
            "dns": str(cloud_item.get("dns") or "").strip() or None,
            "dobox_fps": str(cloud_item.get("doboxFps") or "").strip() or None,
            "dobox_width": str(cloud_item.get("doboxWidth") or "").strip() or None,
            "dobox_height": str(cloud_item.get("doboxHeight") or "").strip() or None,
            "dobox_dpi": str(cloud_item.get("doboxDpi") or "").strip() or None,
            "random_file": bool(cloud_item.get("randomFile")),
            "enforce": bool(cloud_item.get("enforce")),
            "proxy": proxy_config,
            "raw_cloud_item": cloud_item,
        }

    @classmethod
    def _parse_proxy_endpoint(cls, endpoint: Any, proxy_type: Any = None) -> dict[str, Any]:
        raw = str(endpoint or "").strip()
        if not raw:
            return {}
        normalized = raw if "://" in raw else f"socks5://{raw}"
        parsed = urlparse(normalized)
        host = cls._clean_scalar(parsed.hostname)
        try:
            port = int(parsed.port) if parsed.port else None
        except Exception:
            port = None
        if not host or not port:
            return {}
        scheme = (parsed.scheme or "socks5").lower()
        type_map = {"http": 1, "socks5": 2, "https": 3}
        resolved_type = type_map.get(scheme, 2)
        try:
            explicit_type = int(proxy_type)
            if explicit_type > 0:
                resolved_type = explicit_type
        except Exception:
            pass
        return {
            "ip": host,
            "port": port,
            "username": str(parsed.username or "").strip(),
            "password": str(parsed.password or "").strip(),
            "type": resolved_type,
            "scheme": scheme,
            "raw_endpoint": raw,
        }

    @classmethod
    def _capture_live_proxy_profile(cls, client: Any) -> dict[str, Any]:
        query_proxy_status = getattr(client, "query_proxy_status", None)
        if not callable(query_proxy_status):
            return {
                "supported": False,
                "ready": None,
                "reason": "query_proxy_status_unavailable",
            }
        try:
            payload = query_proxy_status()
        except Exception as exc:  # noqa: BLE001
            return {
                "supported": True,
                "ready": None,
                "error": str(exc),
            }
        data = payload.get("data") if isinstance(payload, dict) else {}
        addr = (data or {}).get("addr") if isinstance(data, dict) else None
        status = (data or {}).get("status") if isinstance(data, dict) else None
        status_text = str((data or {}).get("statusText") or "")
        parsed = cls._parse_proxy_endpoint(addr, (data or {}).get("type") if isinstance(data, dict) else None)
        ready = bool(status in (1, "1", True) or "已启动" in status_text or "start" in status_text.lower())
        return {
            "supported": True,
            "ready": ready,
            "status": status,
            "status_text": status_text,
            "proxy": parsed,
            "raw_payload": payload,
        }


    @staticmethod
    def _normalize_geo_label(value: Any) -> str:
        text = str(value or "").strip()
        for suffix in ("省", "市", "自治区", "特别行政区"):
            if text.endswith(suffix):
                text = text[: -len(suffix)]
        return text.strip()

    @staticmethod
    def _normalize_geo_targets(value: Any) -> list[str]:
        if value in (None, ""):
            return []
        if isinstance(value, (list, tuple, set)):
            raw_items = value
        else:
            raw_items = re.split(r"[,，;；、\s]+", str(value))
        result: list[str] = []
        for item in raw_items:
            text = str(item or "").strip()
            if text and text not in result:
                result.append(text)
        return result

    @staticmethod
    def _extract_provider_proxy_city_label(value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        text = re.sub(r"^[A-Za-z]+", "", text)
        text = re.sub(r"(电信拨号|联通拨号|移动拨号|天翼云.*|BGP.*|机房.*)$", "", text)
        text = re.sub(r"[一二三四五六七八九十]+区$", "", text)
        return text.strip(" -_()（）[]【】")

    @staticmethod
    def _infer_provider_proxy_city(item: Optional[dict[str, Any]]) -> str:
        data = dict(item or {})
        provider_city_label = str(data.get("provider_city_label") or "").strip()
        if provider_city_label:
            return provider_city_label
        node_title = str(
            data.get("provider_city")
            or data.get("node_title")
            or data.get("project_title")
            or data.get("title")
            or ""
        ).strip()
        for sep in ("--", "-", "【", "(", "（"):
            if sep in node_title:
                node_title = node_title.split(sep, 1)[0]
                break
        return XHSAppBackupRestoreService._extract_provider_proxy_city_label(node_title) or node_title.strip()

    @classmethod
    def _resolve_proxy_location_labels(cls, item: Optional[dict[str, Any]]) -> dict[str, Any]:
        data = dict(item or {})
        raw = dict(data.get("raw") or {}) if isinstance(data.get("raw"), dict) else {}
        provider_region_raw = str(
            data.get("area_name")
            or data.get("provider_region")
            or raw.get("area_name")
            or raw.get("provider_region")
            or ""
        ).strip()
        provider_city_raw = (
            cls._infer_provider_proxy_city(data)
            or cls._infer_provider_proxy_city(raw)
            or str(data.get("provider_city") or "").strip()
        )
        geo_region_raw = str(
            data.get("regionName")
            or data.get("region")
            or raw.get("regionName")
            or raw.get("region")
            or ""
        ).strip()
        geo_city_raw = str(data.get("city") or raw.get("city") or "").strip()
        display_region_raw = provider_region_raw or geo_region_raw
        display_city_raw = provider_city_raw or geo_city_raw
        return {
            "provider_region_raw": provider_region_raw,
            "provider_city_raw": provider_city_raw,
            "geo_region_raw": geo_region_raw,
            "geo_city_raw": geo_city_raw,
            "display_region_raw": display_region_raw,
            "display_city_raw": display_city_raw,
            "provider_region": cls._normalize_geo_label(provider_region_raw),
            "provider_city": cls._normalize_geo_label(provider_city_raw),
            "geo_region": cls._normalize_geo_label(geo_region_raw),
            "geo_city": cls._normalize_geo_label(geo_city_raw),
            "display_region": cls._normalize_geo_label(display_region_raw),
            "display_city": cls._normalize_geo_label(display_city_raw),
        }

    @classmethod
    def _collect_checkpoint_proxy_records(cls, payload: Any) -> list[dict[str, Any]]:
        stages = payload.get("stages") if isinstance(payload, dict) else {}
        if not isinstance(stages, dict):
            return []
        records: list[dict[str, Any]] = []
        for stage_name in ("proxy_assignment", "final_result", "prepare_device"):
            stage = stages.get(stage_name) or {}
            if not isinstance(stage, dict):
                continue
            data = stage.get("data") or {}
            if not isinstance(data, dict):
                continue
            proxy = data.get("proxy")
            if isinstance(proxy, dict):
                records.append(dict(proxy))
            records.append(dict(data))
        return records

    @classmethod
    def _load_checkpoint_proxy_record(
        cls,
        checkpoint_path: Any,
        proxy: Optional[dict[str, Any]],
    ) -> dict[str, Any]:
        path_text = str(checkpoint_path or "").strip()
        if not path_text:
            return {}
        path = Path(path_text)
        if not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        records = cls._collect_checkpoint_proxy_records(payload)
        target = dict(proxy or {})
        target_ip = str(target.get("ip") or "").strip()
        target_username = str(target.get("username") or "").strip()
        try:
            target_port = int(target.get("port") or 0)
        except Exception:
            target_port = 0
        best_score = -1
        best_record: dict[str, Any] = {}
        for item in records:
            if not isinstance(item, dict):
                continue
            item_ip = str(item.get("ip") or item.get("s5IP") or "").strip()
            if target_ip and item_ip != target_ip:
                continue
            score = 0
            if target_ip:
                score += 10
            item_port_raw = item.get("port") or item.get("s5Port")
            try:
                item_port = int(item_port_raw) if str(item_port_raw or "").strip() else 0
            except Exception:
                item_port = 0
            if target_port > 0:
                if item_port != target_port:
                    continue
                score += 3
            item_username = str(item.get("username") or item.get("user") or item.get("s5User") or "").strip()
            if target_username:
                if item_username != target_username:
                    continue
                score += 2
            if score > best_score:
                best_score = score
                best_record = dict(item)
        return best_record

    @classmethod
    def _find_checkpoint_proxy_record_for_proxy(
        cls,
        proxy: Optional[dict[str, Any]],
        *,
        slot_index: Optional[int] = None,
        limit: int = 200,
    ) -> dict[str, Any]:
        if not XHSSlotProxyBindingService.CHECKPOINT_DIR.exists():
            return {}
        patterns: list[str] = []
        if isinstance(slot_index, int) and slot_index > 0:
            patterns.append(f"register_*slot-{slot_index}*.json")
        patterns.append("register_*.json")
        candidate_paths: list[Path] = []
        seen_paths: set[str] = set()
        for pattern in patterns:
            matched = sorted(
                XHSSlotProxyBindingService.CHECKPOINT_DIR.glob(pattern),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )
            for path in matched:
                path_key = str(path)
                if path_key in seen_paths:
                    continue
                seen_paths.add(path_key)
                candidate_paths.append(path)
                if len(candidate_paths) >= max(int(limit), 1):
                    break
            if len(candidate_paths) >= max(int(limit), 1):
                break
        for path in candidate_paths:
            record = cls._load_checkpoint_proxy_record(path, proxy)
            if record:
                return {
                    "checkpoint_path": str(path),
                    "record": record,
                }
        return {}

    @classmethod
    def _resolve_source_proxy_location(
        cls,
        manifest: Optional[dict[str, Any]],
        proxy: Optional[dict[str, Any]],
        *,
        binding: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        source_proxy = dict(proxy or {})
        binding_info = dict(binding or cls._resolve_source_proxy_order_binding(manifest) or {})
        checkpoint_path = str(binding_info.get("checkpoint_path") or "").strip()
        checkpoint_record = cls._load_checkpoint_proxy_record(checkpoint_path, source_proxy)
        host_profile = dict((manifest or {}).get("myt_device_profile") or {})
        try:
            slot_index = int(host_profile.get("index_num") or 0)
        except Exception:
            slot_index = 0
        if not checkpoint_record:
            fallback_checkpoint = cls._find_checkpoint_proxy_record_for_proxy(
                source_proxy,
                slot_index=slot_index or None,
            )
            checkpoint_record = dict(fallback_checkpoint.get("record") or {})
            if checkpoint_record and fallback_checkpoint.get("checkpoint_path"):
                checkpoint_path = str(fallback_checkpoint.get("checkpoint_path") or "").strip()
        proxy_geo = cls._lookup_ip_location_sync(str(source_proxy.get("ip") or "").strip())
        checkpoint_labels = cls._resolve_proxy_location_labels(checkpoint_record)
        proxy_labels = cls._resolve_proxy_location_labels(source_proxy)
        geo_labels = cls._resolve_proxy_location_labels(proxy_geo)
        effective_region_raw = (
            checkpoint_labels.get("display_region_raw")
            or proxy_labels.get("display_region_raw")
            or geo_labels.get("display_region_raw")
            or ""
        )
        effective_city_raw = (
            checkpoint_labels.get("geo_city_raw")
            or proxy_labels.get("geo_city_raw")
            or geo_labels.get("geo_city_raw")
            or checkpoint_labels.get("provider_city_raw")
            or proxy_labels.get("provider_city_raw")
            or checkpoint_labels.get("display_city_raw")
            or proxy_labels.get("display_city_raw")
            or geo_labels.get("display_city_raw")
            or ""
        )
        source = (
            "checkpoint_provider_metadata"
            if checkpoint_labels.get("display_region_raw") or checkpoint_labels.get("display_city_raw")
            else "proxy_payload"
            if proxy_labels.get("display_region_raw") or proxy_labels.get("display_city_raw")
            else "ip_geo_lookup"
        )
        return {
            "source": source,
            "binding": ({**binding_info, "checkpoint_path": checkpoint_path} if binding_info or checkpoint_path else None),
            "checkpoint_record": checkpoint_record or None,
            "checkpoint_labels": checkpoint_labels,
            "proxy_labels": proxy_labels,
            "geo_lookup": proxy_geo,
            "geo_labels": geo_labels,
            "effective_region_raw": str(effective_region_raw or "").strip(),
            "effective_city_raw": str(effective_city_raw or "").strip(),
            "effective_region": cls._normalize_geo_label(effective_region_raw),
            "effective_city": cls._normalize_geo_label(effective_city_raw),
        }

    @classmethod
    def _lookup_ip_location_sync(cls, ip: str) -> dict[str, Any]:
        ip_text = str(ip or "").strip()
        if not ip_text:
            return {}
        session = cls._session()
        try:
            response = session.get(f"http://ip-api.com/json/{ip_text}?lang=zh-CN", timeout=10)
            response.raise_for_status()
            data = response.json()
            if str(data.get("status") or "").lower() != "success":
                return {}
            return {
                "country": str(data.get("country") or "").strip(),
                "regionName": str(data.get("regionName") or "").strip(),
                "city": str(data.get("city") or "").strip(),
                "query": ip_text,
                "raw": data,
            }
        except Exception:
            return {}
        finally:
            session.close()

    @classmethod
    def _probe_proxy_endpoint_availability(
        cls,
        proxy: Optional[dict[str, Any]],
        *,
        timeout_seconds: float = 8.0,
    ) -> dict[str, Any]:
        profile = dict(proxy or {})
        ip = str(profile.get("endpoint_host") or profile.get("ip") or "").strip()
        port = int(profile.get("port") or 0) if str(profile.get("port") or "").strip() else 0
        if not ip or port <= 0:
            return {
                "available": False,
                "reason": "missing_proxy_endpoint",
            }
        scheme = str(profile.get("scheme") or "socks5").strip().lower() or "socks5"
        curl_scheme = "socks5h" if scheme == "socks5" else scheme
        endpoint = f"{curl_scheme}://{str(profile.get('username') or '').strip()}:{str(profile.get('password') or '').strip()}@{ip}:{port}"
        cmd = [
            'curl', '-k', '-sS', '-o', '/dev/null',
            '-w', '%{http_code} %{time_starttransfer}',
            '--max-time', str(max(int(timeout_seconds), 5)),
            '-x', endpoint,
            'https://www.xiaohongshu.com/',
        ]
        try:
            completed = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=max(int(timeout_seconds) + 2, 7))
        except Exception as exc:  # noqa: BLE001
            return {
                "available": False,
                "reason": str(exc),
                "endpoint": endpoint,
            }
        stdout = str(completed.stdout or "").strip()
        stderr = str(completed.stderr or "").strip()
        parts = stdout.split()
        http_code = 0
        latency_seconds = None
        if len(parts) >= 2:
            try:
                http_code = int(parts[0])
            except Exception:
                http_code = 0
            try:
                latency_seconds = float(parts[1])
            except Exception:
                latency_seconds = None
        available = completed.returncode == 0 and http_code > 0
        result = {
            "available": available,
            "endpoint": endpoint,
            "http_code": http_code,
            "latency_seconds": latency_seconds,
            "return_code": completed.returncode,
        }
        if stderr:
            result["stderr"] = stderr
        if stdout:
            result["stdout"] = stdout
        if not available and not stderr and not stdout:
            result["reason"] = f"curl rc={completed.returncode}"
        return result

    @classmethod
    def _resolve_target_order_proxy_override(
        cls,
        target_binding: Optional[dict[str, Any]],
        *,
        client: Any,
        runtime: Optional[CloudRuntime] = None,
        target_regions: Optional[list[str]] = None,
        target_cities: Optional[list[str]] = None,
        require_live_exchange: bool = False,
        unavailable_proxy: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        binding = dict(target_binding or {})
        try:
            order_id = int(binding.get("order_id") or 0)
        except Exception:
            order_id = 0
        if order_id <= 0:
            return {
                "status": "failed",
                "reason": "missing_target_proxy_order",
                "target_binding": binding or None,
            }

        usages: list[dict[str, Any]] = []
        try:
            usages = cls._load_running_proxy_usages_for_runtime(runtime)
        except Exception as exc:  # noqa: BLE001
            return {
                "status": "failed",
                "reason": "running_proxy_guard_failed",
                "target_binding": binding or None,
                "error": str(exc),
            }

        settings = get_settings()
        benfu_result = cls._resolve_target_benfu_proxy_override(
            order_id,
            binding=binding,
            usages=usages,
            client=client,
            settings=settings,
            target_regions=target_regions,
            target_cities=target_cities,
            require_live_exchange=require_live_exchange,
            unavailable_proxy=unavailable_proxy,
        )
        if benfu_result.get("status") == "success":
            return benfu_result

        canghai_result = cls._resolve_target_canghai_proxy_override(
            order_id,
            binding=binding,
            usages=usages,
            client=client,
            settings=settings,
        )
        if canghai_result.get("status") == "success":
            return canghai_result

        return {
            "status": "failed",
            "reason": "target_order_proxy_unavailable",
            "target_binding": binding or None,
            "attempts": {
                "benfuip": benfu_result,
                "canghaiip": canghai_result,
            },
        }

    @classmethod
    def _load_running_proxy_usages_for_runtime(
        cls,
        runtime: Optional[CloudRuntime],
    ) -> list[dict[str, Any]]:
        host_api = None
        try:
            host_api_url = str(getattr(runtime, "host_api_url", "") or "").strip()
            if host_api_url:
                host_api = MoyuntengHostAPI(base_url=host_api_url, timeout=20)
            return XHSSlotProxyBindingService.load_running_proxy_usages_sync(host_api=host_api)
        finally:
            if host_api is not None:
                with contextlib.suppress(Exception):
                    host_api.session.close()

    @classmethod
    def _resolve_target_benfu_proxy_override(
        cls,
        order_id: int,
        *,
        binding: dict[str, Any],
        usages: list[dict[str, Any]],
        client: Any,
        settings: Any,
        target_regions: Optional[list[str]] = None,
        target_cities: Optional[list[str]] = None,
        require_live_exchange: bool = False,
        unavailable_proxy: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        benfu_client = None
        target_regions = cls._normalize_geo_targets(target_regions)
        target_cities = cls._normalize_geo_targets(target_cities)
        unavailable_ip = str((unavailable_proxy or {}).get("ip") or "").strip()
        exchange_meta: dict[str, Any] = {
            "requested": bool(require_live_exchange),
            "target_regions": target_regions,
            "target_cities": target_cities,
            "previous_proxy_ip": None,
            "change_cityid": 0,
        }
        try:
            benfu_client = build_benfuip_client_from_settings(settings, {"benfuip_proxy_type": "socks5"})
            line = benfu_client.get_line(str(order_id), pt="socks5")
            previous_proxy_ip = str(line.get("outip") or "").strip()
            exchange_meta["previous_proxy_ip"] = previous_proxy_ip or None
            candidate = benfu_client.line_to_proxy_candidate(line, pt="socks5")
            if require_live_exchange:
                change_cityid = 0
                resolved_cityid = resolve_benfu_cityid(
                    target_cities=target_cities,
                    target_regions=target_regions,
                    candidates=[candidate],
                )
                if resolved_cityid:
                    change_cityid = int(resolved_cityid)
                elif target_regions and not target_cities:
                    region_cityids = resolve_benfu_cityids_by_region(target_regions)
                    if region_cityids:
                        change_cityid = int(region_cityids[0])
                exchange_meta["change_cityid"] = change_cityid
                exchange_result = benfu_client.change_city(str(order_id), cityid=change_cityid)
                exchange_meta["result"] = exchange_result
                line = benfu_client.get_line(str(order_id), pt="socks5")
                candidate = benfu_client.line_to_proxy_candidate(line, pt="socks5")
                exchange_meta["new_proxy_ip"] = str(line.get("outip") or candidate.get("ip") or "").strip() or None
                if unavailable_ip and exchange_meta.get("new_proxy_ip") == unavailable_ip:
                    exchange_meta["warning"] = "changed_line_still_matches_unavailable_proxy_ip"
        except (BenFuIPConfigError, BenFuIPAPIError, RuntimeError, Exception) as exc:  # noqa: BLE001
            return {
                "status": "failed",
                "reason": "benfuip_line_unavailable",
                "target_binding": binding or None,
                "error": str(exc),
                "exchange": exchange_meta,
            }
        finally:
            if benfu_client is not None:
                with contextlib.suppress(Exception):
                    benfu_client.close()

        selected_proxy = {
            "ip": str(candidate.get("endpoint_host") or candidate.get("ip") or "").strip(),
            "port": int(candidate.get("port") or 0),
            "username": str(candidate.get("username") or "").strip(),
            "password": str(candidate.get("password") or "").strip(),
            "type": 2,
            "scheme": str(candidate.get("protocol") or "socks5").strip().lower() or "socks5",
            "order_id": order_id,
            "provider": "benfuip",
            "public_ip": str(candidate.get("ip") or "").strip() or None,
            "endpoint_host": str(candidate.get("endpoint_host") or candidate.get("ip") or "").strip() or None,
            "ipid": str(candidate.get("ipid") or order_id).strip(),
            "cityid": str(candidate.get("cityid") or "").strip() or None,
            "provider_city": str(candidate.get("provider_city") or "").strip() or None,
            "provider_region": str(candidate.get("provider_region") or "").strip() or None,
        }
        conflicts = XHSSlotProxyBindingService.filter_foreign_running_proxy_usages(
            selected_proxy,
            usages,
            current_cloud_name=binding.get("device_name") or binding.get("cloud_name"),
            current_slot_index=binding.get("slot"),
        )
        if conflicts:
            return {
                "status": "failed",
                "reason": "target_order_still_used_by_foreign_running_cloud",
                "target_binding": binding or None,
                "running_usages": conflicts,
                "message": XHSSlotProxyBindingService.describe_running_proxy_usages(conflicts),
                "exchange": exchange_meta,
            }
        probe = cls._evaluate_proxy_candidate(client, selected_proxy)
        if not probe.get("available"):
            return {
                "status": "failed",
                "reason": "benfuip_target_proxy_unavailable",
                "target_binding": binding or None,
                "selected_proxy": selected_proxy,
                "availability": probe,
                "exchange": exchange_meta,
            }
        return {
            "status": "success",
            "provider": "benfuip",
            "target_binding": binding or None,
            "selected_proxy": selected_proxy,
            "selected_proxy_availability": probe,
            "exchange": exchange_meta,
        }

    @classmethod
    def _resolve_target_canghai_proxy_override(
        cls,
        order_id: int,
        *,
        binding: dict[str, Any],
        usages: list[dict[str, Any]],
        client: Any,
        settings: Any,
    ) -> dict[str, Any]:
        canghai_client = None
        try:
            canghai_client = build_canghaiip_client_from_settings(settings)
            exchange_cid = int(getattr(settings, "CANGHAIIP_DEFAULT_CID", 30) or 30)
            current_proxy = canghai_client.get_current_child_proxy(order_id, cid=exchange_cid)
            if not current_proxy:
                return {
                    "status": "failed",
                    "reason": "canghaiip_current_child_proxy_missing",
                    "target_binding": binding or None,
                }
            selected_proxy = dict(current_proxy)
            selected_proxy.setdefault("order_id", order_id)
            selected_proxy.setdefault("type", 2)
            selected_proxy.setdefault("scheme", selected_proxy.get("protocol") or "socks5")
            conflicts = XHSSlotProxyBindingService.filter_foreign_running_proxy_usages(
                selected_proxy,
                usages,
                current_cloud_name=binding.get("device_name") or binding.get("cloud_name"),
                current_slot_index=binding.get("slot"),
            )
            if conflicts:
                return {
                    "status": "failed",
                    "reason": "target_order_still_used_by_foreign_running_cloud",
                    "target_binding": binding or None,
                    "running_usages": conflicts,
                    "message": XHSSlotProxyBindingService.describe_running_proxy_usages(conflicts),
                }
            probe = cls._evaluate_proxy_candidate(client, selected_proxy)
            if not probe.get("available"):
                return {
                    "status": "failed",
                    "reason": "canghaiip_target_proxy_unavailable",
                    "target_binding": binding or None,
                    "selected_proxy": selected_proxy,
                    "availability": probe,
                }
            return {
                "status": "success",
                "provider": "canghaiip",
                "target_binding": binding or None,
                "selected_proxy": selected_proxy,
                "selected_proxy_availability": probe,
            }
        except Exception as exc:  # noqa: BLE001
            return {
                "status": "failed",
                "reason": "canghaiip_target_proxy_error",
                "target_binding": binding or None,
                "error": str(exc),
            }
        finally:
            if canghai_client is not None:
                with contextlib.suppress(Exception):
                    canghai_client.close()

    @classmethod
    def _probe_proxy_endpoint_with_retries(
        cls,
        proxy: Optional[dict[str, Any]],
        *,
        attempts: int = 3,
        settle_seconds: float = 2.0,
        timeout_seconds: float = 8.0,
    ) -> dict[str, Any]:
        history: list[dict[str, Any]] = []
        for attempt in range(1, max(int(attempts), 1) + 1):
            if attempt > 1 and settle_seconds > 0:
                time.sleep(settle_seconds)
            result = cls._probe_proxy_endpoint_availability(proxy, timeout_seconds=timeout_seconds)
            result['attempt'] = attempt
            history.append(result)
            if result.get('available'):
                return {
                    'available': True,
                    'attempt': attempt,
                    'history': history,
                    'final': result,
                }
        return {
            'available': False,
            'attempt': len(history),
            'history': history,
            'final': history[-1] if history else {'available': False, 'reason': 'no_probe_attempts'},
        }

    @classmethod
    def _probe_proxy_via_runtime(
        cls,
        client: Any,
        proxy: Optional[dict[str, Any]],
        *,
        timeout_seconds: float = 18.0,
    ) -> dict[str, Any]:
        profile = dict(proxy or {})
        ip = str(profile.get('endpoint_host') or profile.get('ip') or '').strip()
        port = int(profile.get('port') or 0) if str(profile.get('port') or '').strip() else 0
        if not ip or port <= 0:
            return {'available': False, 'reason': 'missing_proxy_endpoint'}
        try:
            set_result = client.set_proxy(
                ip,
                port,
                str(profile.get('username') or '').strip(),
                str(profile.get('password') or '').strip(),
                int(profile.get('type') or 2),
            )
        except Exception as exc:  # noqa: BLE001
            return {'available': False, 'reason': str(exc)}
        ready_payload = cls._wait_proxy_ready(client, timeout_seconds=timeout_seconds)
        ready = bool((ready_payload or {}).get('ready'))
        return {
            'available': ready,
            'set_result': set_result,
            'ready_payload': ready_payload,
        }

    @classmethod
    def _evaluate_proxy_candidate(
        cls,
        client: Any,
        proxy: Optional[dict[str, Any]],
    ) -> dict[str, Any]:
        endpoint_probe = cls._probe_proxy_endpoint_with_retries(proxy)
        runtime_probe = cls._probe_proxy_via_runtime(client, proxy)
        # MYT "ready" only proves the local proxy service accepted the config.
        # It does not prove the upstream SOCKS account can reach Xiaohongshu.
        available = bool(endpoint_probe.get('available'))
        return {
            'available': available,
            'endpoint_probe': endpoint_probe,
            'runtime_probe': runtime_probe,
            'accepted_by': 'endpoint_probe' if available else None,
        }

    @classmethod
    def _resolve_source_proxy_order_binding(cls, manifest: Optional[dict[str, Any]]) -> Optional[dict[str, Any]]:
        source_manifest = dict(manifest or {})
        host_profile = dict(source_manifest.get("myt_device_profile") or {})
        slot_index = host_profile.get("index_num")
        try:
            slot_index_int = int(slot_index)
        except Exception:
            slot_index_int = None
        if slot_index_int is None or slot_index_int <= 0:
            return None
        try:
            binding = XHSSlotProxyBindingService.resolve_slot_order_id_from_local_artifacts(slot_index_int)
        except Exception:
            return None
        return dict(binding or {}) if binding else None

    @classmethod
    def _resolve_target_proxy_order_binding(cls, runtime: Optional[CloudRuntime]) -> Optional[dict[str, Any]]:
        if runtime is None:
            return None
        cloud_item = dict(getattr(runtime, "cloud_item", {}) or {})
        runtime_order_id = str(cloud_item.get("s5User") or "").strip()
        slot_index = cloud_item.get("indexNum")
        if slot_index in (None, ""):
            slot_index = (dict(getattr(runtime, "device_payload", {}) or {})).get("target_index")
        try:
            slot_index_int = int(slot_index)
        except Exception:
            slot_index_int = None
        if slot_index_int is None or slot_index_int <= 0:
            return None
        try:
            from app.services.register_slot_binding_service import collect_register_slot_bindings

            binding = next(
                (
                    item
                    for item in collect_register_slot_bindings()
                    if int(item.get("slot") or 0) == int(slot_index_int)
                ),
                None,
            )
        except Exception:
            binding = None
        if binding:
            result = dict(binding)
            result["device_name"] = getattr(runtime, "cloud_name", "") or cloud_item.get("name") or result.get("device_name")
            result["cloud_name"] = getattr(runtime, "cloud_name", "") or cloud_item.get("name") or result.get("cloud_name")
            result["source"] = "active_slot_binding"
            if runtime_order_id.isdigit():
                result["runtime_proxy"] = {
                    "ip": str(cloud_item.get("s5IP") or "").strip(),
                    "port": str(cloud_item.get("s5Port") or "").strip(),
                    "username": runtime_order_id,
                    "type": str(cloud_item.get("s5Type") or "").strip(),
                }
                result["runtime_order_id"] = int(runtime_order_id)
            return result
        if runtime_order_id.isdigit():
            try:
                if XHSSlotProxyBindingService.is_retired_benfu_order_id(int(runtime_order_id)):
                    return None
            except Exception:
                return None
            return {
                "slot": slot_index_int,
                "order_id": int(runtime_order_id),
                "device_name": getattr(runtime, "cloud_name", "") or cloud_item.get("name"),
                "cloud_name": getattr(runtime, "cloud_name", "") or cloud_item.get("name"),
                "source": "runtime_cloud_inventory",
                "runtime_proxy": {
                    "ip": str(cloud_item.get("s5IP") or "").strip(),
                    "port": str(cloud_item.get("s5Port") or "").strip(),
                    "username": runtime_order_id,
                    "type": str(cloud_item.get("s5Type") or "").strip(),
                },
            }
        return None

    @classmethod
    def _get_restore_proxy_assign_lock(cls, order_id: int) -> threading.Lock:
        key = str(int(order_id))
        with cls._RESTORE_PROXY_ASSIGN_LOCKS_GUARD:
            lock = cls._RESTORE_PROXY_ASSIGN_LOCKS.get(key)
            if lock is None:
                lock = threading.Lock()
                cls._RESTORE_PROXY_ASSIGN_LOCKS[key] = lock
            return lock

    @classmethod
    def _build_registration_proxy_target(cls, runtime: CloudRuntime) -> dict[str, Any]:
        cloud_item = dict(getattr(runtime, "cloud_item", {}) or {})
        slot = cloud_item.get("indexNum") or (dict(getattr(runtime, "device_payload", {}) or {})).get("target_index")
        try:
            slot_int = int(slot)
        except Exception:
            slot_int = None
        target: dict[str, Any] = {
            "device_name": runtime.cloud_name,
            "cloud_name": runtime.cloud_name,
            "host_ip": runtime.host_ip,
            "api_port": int(runtime.api_port),
            "adb_port": int(runtime.adb_port) if runtime.adb_port not in (None, "") else None,
            "api_version": runtime.api_version or "v3",
            "v3_bridged_mode": bool(runtime.v3_bridged_mode),
            "host_api_url": runtime.host_api_url,
            "cloud": {"name": runtime.cloud_name},
        }
        if slot_int is not None and slot_int > 0:
            target["slot"] = slot_int
            target["slot_index"] = slot_int
            target["target_index"] = slot_int
            target["cloud"]["indexNum"] = slot_int
        return target

    @classmethod
    def _load_registration_proxy_config(cls) -> dict[str, Any]:
        config_path = PROJECT_ROOT / "configs" / "xhs_register_backup_standard.json"
        try:
            payload = json.loads(config_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return dict((payload or {}).get("pipeline") or {})

    @classmethod
    def _build_registration_proxy_config_for_restore(
        cls,
        runtime: CloudRuntime,
        target_binding: dict[str, Any],
        *,
        target_regions: list[str],
        target_cities: list[str],
        unavailable_proxy: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        order_id = str(target_binding.get("order_id") or "").strip()
        slot = target_binding.get("slot")
        min_download = float(
            os.environ.get("XHS_RESTORE_PROXY_MIN_DOWNLOAD_KBPS")
            or os.environ.get("XHS_PROXY_MIN_DOWNLOAD_KBPS")
            or 100.0
        )
        allow_speedtest_fallback_raw = str(
            os.environ.get("XHS_RESTORE_ALLOW_PROXY_FALLBACK_WITHOUT_SPEEDTEST", "false")
        ).strip().lower()
        allow_speedtest_fallback = allow_speedtest_fallback_raw not in {"0", "false", "no", "off"}
        config = cls._load_registration_proxy_config()
        exclude_proxy_ips = {
            str(item).strip()
            for item in config.get("exclude_proxy_ips", [])
            if str(item).strip()
        }
        unavailable_ip = str((unavailable_proxy or {}).get("ip") or "").strip()
        if unavailable_ip:
            exclude_proxy_ips.add(unavailable_ip)
        runtime_proxy = dict(target_binding.get("runtime_proxy") or {})
        runtime_proxy_ip = str(runtime_proxy.get("ip") or "").strip()
        if runtime_proxy_ip:
            exclude_proxy_ips.add(runtime_proxy_ip)
        require_region_match = bool(config.get("restore_proxy_require_region_match", False))
        exchange_target_regions = list(target_regions or []) if require_region_match else []
        exchange_target_cities = list(target_cities or []) if require_region_match else []
        config.update(
            {
                "assign_proxy_before_register": True,
                "proxy_provider": "benfuip",
                "benfuip_proxy_type": str(config.get("benfuip_proxy_type") or "socks5").strip().lower(),
                "benfuip_ipids": [order_id] if order_id else [],
                "benfuip_live_exchange": True,
                "require_new_proxy_ip": bool(unavailable_ip or runtime_proxy_ip),
                "proxy_target_country": ["中国"],
                "proxy_target_region": exchange_target_regions,
                "proxy_target_city": exchange_target_cities,
                "restore_reference_target_region": list(target_regions or []),
                "restore_reference_target_city": list(target_cities or []),
                "proxy_min_download_kbps": min_download,
                "proxy_relaxed_min_download_kbps": min_download,
                "allow_proxy_fallback_without_speedtest": allow_speedtest_fallback,
                "proxy_auto_exchange_on_speedtest_failure": True,
                "proxy_reuse_live_exchange_on_speedtest_failure": allow_speedtest_fallback,
                "require_proxy_region_match": bool(
                    require_region_match and (exchange_target_regions or exchange_target_cities)
                ),
                "proxy_region_match_source": "geo_preferred",
                "allow_benfuip_geo_region_match": True,
                "proxy_provider_geo_conflict_penalty": False,
                "proxy_prefer_city_match": bool(exchange_target_cities),
                "proxy_city_fallback_to_region": True,
                "require_location_sync": False,
                "verify_cloud_proxy_binding_after_apply": True,
                "cloud_name": runtime.cloud_name,
                "_current_cloud_name": runtime.cloud_name,
                "host_api_url": runtime.host_api_url,
                "restore_proxy_assignment": True,
                "resume_enabled": False,
                "log_file_path": str(
                    PROJECT_ROOT
                    / "run-logs"
                    / "restore-nurture-test"
                    / f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{sanitize_label(runtime.cloud_name, default='cloud')}_restore_proxy_assign.jsonl"
                ),
            }
        )
        try:
            slot_int = int(slot)
        except Exception:
            slot_int = None
        if slot_int is not None and slot_int > 0:
            config["target_index"] = slot_int
            config["_current_slot_index"] = slot_int
        if exclude_proxy_ips:
            config["exclude_proxy_ips"] = sorted(exclude_proxy_ips)
        return config

    @classmethod
    def _assign_restore_proxy_with_registration_flow(
        cls,
        runtime: Optional[CloudRuntime],
        target_binding: dict[str, Any],
        *,
        target_regions: Optional[list[str]] = None,
        target_cities: Optional[list[str]] = None,
        unavailable_proxy: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        if runtime is None:
            return {"status": "skipped", "reason": "missing_runtime"}
        try:
            order_id = int(target_binding.get("order_id") or 0)
        except Exception:
            order_id = 0
        if order_id <= 0:
            return {"status": "skipped", "reason": "missing_target_proxy_order"}

        async def _run() -> dict[str, Any]:
            from app.services.xhs_registration_pipeline import XHSRegistrationPipeline

            logs: list[dict[str, Any]] = []

            async def event_callback(event: dict[str, Any]) -> None:
                safe_event = {
                    key: value
                    for key, value in dict(event or {}).items()
                    if key in {"type", "level", "message", "progress"}
                }
                if safe_event:
                    logs.append(safe_event)

            pipeline = XHSRegistrationPipeline(db=None, event_callback=event_callback)
            try:
                target = cls._build_registration_proxy_target(runtime)
                config = cls._build_registration_proxy_config_for_restore(
                    runtime,
                    target_binding,
                    target_regions=cls._normalize_geo_targets(target_regions),
                    target_cities=cls._normalize_geo_targets(target_cities),
                    unavailable_proxy=unavailable_proxy,
                )
                log_file_path = str(config.get("log_file_path") or "").strip()
                if log_file_path:
                    pipeline._log_file_path = Path(log_file_path)
                if runtime.host_api_url.rstrip("/") != str(pipeline.host_api.base_url).rstrip("/"):
                    await pipeline.host_api.close()
                    pipeline.host_api = MoyuntengHostAPI(
                        runtime.host_api_url,
                        timeout=int(pipeline.host_api_config.timeout),
                    )
                started = time.perf_counter()
                selected = await pipeline._assign_proxy_if_needed(target, config)
                selected_proxy = {
                    "ip": str(selected.get("endpoint_host") or selected.get("ip") or "").strip(),
                    "port": int(selected.get("port") or 0),
                    "username": str(selected.get("username") or "").strip(),
                    "password": str(selected.get("password") or "").strip(),
                    "type": 2,
                    "scheme": str(selected.get("protocol") or selected.get("scheme") or "socks5").strip().lower() or "socks5",
                    "order_id": order_id,
                    "provider": "benfuip",
                    "public_ip": str(selected.get("ip") or "").strip() or None,
                    "endpoint_host": str(selected.get("endpoint_host") or selected.get("ip") or "").strip() or None,
                    "ipid": str(selected.get("ipid") or selected.get("username") or order_id).strip(),
                    "cityid": str(selected.get("cityid") or selected.get("exchange_cityid") or "").strip() or None,
                    "provider_city": str(selected.get("provider_city_label") or selected.get("provider_city") or "").strip() or None,
                    "provider_region": str(selected.get("provider_region") or selected.get("area_name") or "").strip() or None,
                    "best_latency_seconds": selected.get("best_latency_seconds"),
                    "best_download_kbps": selected.get("best_download_kbps"),
                    "preferred_speed_ok": selected.get("preferred_speed_ok"),
                    "line_health": selected.get("line_health"),
                }
                return {
                    "status": "success",
                    "provider": "benfuip",
                    "flow": "xhs_registration_pipeline._assign_proxy_if_needed",
                    "target_binding": dict(target_binding or {}),
                    "selected_proxy": selected_proxy,
                    "duration_seconds": round(time.perf_counter() - started, 3),
                    "logs": logs[-80:],
                    "log_file": str(pipeline._log_file_path) if pipeline._log_file_path else None,
                }
            except Exception as exc:  # noqa: BLE001
                return {
                    "status": "failed",
                    "provider": "benfuip",
                    "flow": "xhs_registration_pipeline._assign_proxy_if_needed",
                    "target_binding": dict(target_binding or {}),
                    "error": str(exc),
                    "logs": logs[-80:],
                    "log_file": str(pipeline._log_file_path) if pipeline._log_file_path else None,
                }
            finally:
                with contextlib.suppress(Exception):
                    await pipeline.host_api.close()

        lock = cls._get_restore_proxy_assign_lock(order_id)
        with lock:
            return asyncio.run(_run())

    @classmethod
    def _build_same_city_proxy_override(
        cls,
        manifest: Optional[dict[str, Any]],
        *,
        client: Any,
        runtime: Optional[CloudRuntime] = None,
        unavailable_proxy: Optional[dict[str, Any]],
        exchange_binding: Optional[dict[str, Any]] = None,
        location_binding: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        proxy = dict(unavailable_proxy or {})
        proxy_ip = str(proxy.get("ip") or "").strip()
        if not proxy_ip:
            return {"status": "skipped", "reason": "missing_unavailable_proxy_ip"}
        location_binding_info = dict(location_binding or cls._resolve_source_proxy_order_binding(manifest) or {})
        binding = dict(exchange_binding or location_binding_info or {})
        source_location = cls._resolve_source_proxy_location(
            manifest,
            proxy,
            binding=location_binding_info or None,
        )
        target_area_name = str(source_location.get("effective_region_raw") or "").strip()
        target_city_name = str(source_location.get("effective_city_raw") or "").strip()
        target_region = cls._normalize_geo_label(target_area_name)
        target_city = cls._normalize_geo_label(target_city_name)
        order_id = int(binding.get("order_id") or 0) if binding else 0
        if order_id <= 0:
            return {
                "status": "failed",
                "reason": "missing_proxy_order_binding",
                "source_geo": source_location,
                "binding": binding or None,
                "location_binding": location_binding_info or None,
            }
        settings = get_settings()
        canghai_client = build_canghaiip_client_from_settings(settings)
        excluded_ips = {proxy_ip}
        exchange_attempts: list[dict[str, Any]] = []
        try:
            lease_owner_key = f"backup_restore:{order_id}:{int(time.time() * 1000)}"
            with ProxyOrderLeaseService.hold_orders_sync(
                [order_id],
                owner_type="backup_restore",
                owner_key=lease_owner_key,
                holder_label="备份恢复同城代理兜底",
                lease_reason="backup_restore_same_city_proxy_override",
                lease_meta={
                    "target_area_name": target_area_name,
                    "target_city_name": target_city_name,
                },
            ):
                try:
                    exchange_cid = int(getattr(settings, 'CANGHAIIP_DEFAULT_CID', 30) or 30)
                    current_proxy = canghai_client.get_current_child_proxy(order_id, cid=exchange_cid)
                    guarded_proxy = dict(current_proxy or proxy)
                    guarded_proxy.setdefault('order_id', order_id)
                    usages = cls._load_running_proxy_usages_for_runtime(runtime)
                    conflicts = XHSSlotProxyBindingService.filter_foreign_running_proxy_usages(
                        guarded_proxy,
                        usages,
                        current_cloud_name=binding.get("device_name") or binding.get("cloud_name"),
                        current_slot_index=binding.get("slot"),
                    )
                except Exception as exc:  # noqa: BLE001
                    return {
                        "status": "failed",
                        "reason": "running_proxy_guard_failed",
                        "error": str(exc),
                        "source_geo": source_location,
                        "binding": binding or None,
                        "location_binding": location_binding_info or None,
                    }
                if conflicts:
                    return {
                        "status": "failed",
                        "reason": "proxy_order_still_used_by_running_cloud",
                        "running_usages": conflicts,
                        "message": XHSSlotProxyBindingService.describe_running_proxy_usages(conflicts),
                        "source_geo": source_location,
                        "binding": binding or None,
                        "location_binding": location_binding_info or None,
                    }
                for round_index in range(1, 4):
                    try:
                        result = canghai_client.exchange_for_registration(
                            order_id=order_id,
                            mode='by_area' if target_area_name else 'same',
                            target_area_name=target_area_name,
                            prefer_keyword=target_city_name or target_city,
                            exclude_proxy_ips=sorted(excluded_ips),
                            bandwidth_priority=[300, 200, 100],
                            max_attempts=1,
                            cid=exchange_cid,
                            force_fresh_ip=True,
                            city_fallback_to_region=True,
                        )
                    except Exception as exc:  # noqa: BLE001
                        exchange_attempts.append({
                            'round': round_index,
                            'status': 'exchange_failed',
                            'error': str(exc),
                            'excluded_ips': sorted(excluded_ips),
                        })
                        continue

                    candidates = [dict(item) for item in list(result.get('proxies') or []) if isinstance(item, dict)]
                    enriched = []
                    target_city_norm = cls._normalize_geo_label(target_city)
                    target_region_norm = cls._normalize_geo_label(target_region)
                    for item in candidates:
                        item_ip = str(item.get('ip') or '').strip()
                        if item_ip:
                            excluded_ips.add(item_ip)
                        item_geo = cls._lookup_ip_location_sync(item_ip)
                        item_location = cls._resolve_proxy_location_labels({**item, **{k: v for k, v in item_geo.items() if k not in item}})
                        item_region = cls._normalize_geo_label(item_location.get('display_region'))
                        item_city = cls._normalize_geo_label(item_location.get('display_city'))
                        item['geo'] = item_geo
                        item['location'] = item_location
                        item['region_match'] = bool(target_region_norm and item_region == target_region_norm)
                        item['city_match'] = bool(target_city_norm and item_city == target_city_norm)
                        item['availability'] = cls._evaluate_proxy_candidate(client, item)
                        enriched.append(item)

                    exchange_attempts.append({
                        'round': round_index,
                        'status': 'ok',
                        'strategy': result.get('strategy'),
                        'match_scope': result.get('match_scope'),
                        'attempt': result.get('attempt'),
                        'previous_proxy_ip': result.get('previous_proxy_ip'),
                        'candidates': enriched,
                    })

                    exact_city = [item for item in enriched if item.get('city_match') and (item.get('availability') or {}).get('available')]
                    same_region = [item for item in enriched if item.get('region_match') and (item.get('availability') or {}).get('available')]
                    available = [item for item in enriched if (item.get('availability') or {}).get('available')]
                    selected = (exact_city or same_region or available or [None])[0]
                    if not selected:
                        continue
                    selected_proxy = {
                        'ip': str(selected.get('ip') or '').strip(),
                        'port': int(selected.get('port') or 0),
                        'username': str(selected.get('username') or '').strip(),
                        'password': str(selected.get('password') or '').strip(),
                        'type': int(selected.get('type') or 2),
                        'scheme': str(selected.get('protocol') or selected.get('scheme') or 'socks5').strip().lower() or 'socks5',
                        'raw_endpoint': str(selected.get('raw_endpoint') or '').strip() or None,
                    }
                    return {
                        'status': 'success',
                        'source_geo': source_location,
                        'binding': binding or None,
                        'location_binding': location_binding_info or None,
                        'selected_proxy': selected_proxy,
                        'selected_proxy_geo': selected.get('location') or selected.get('geo') or {},
                        'selected_proxy_match_scope': 'city' if selected.get('city_match') else ('region' if selected.get('region_match') else 'available'),
                        'selected_proxy_availability': selected.get('availability') or {},
                        'exchange_attempts': exchange_attempts,
                    }
            return {
                'status': 'failed',
                'reason': 'no_available_replacement_proxy',
                'source_geo': source_location,
                'binding': binding or None,
                'location_binding': location_binding_info or None,
                'exchange_attempts': exchange_attempts,
            }
        finally:
            try:
                canghai_client.close()
            except Exception:
                pass

    @classmethod
    def _resolve_restore_proxy_plan(
        cls,
        manifest: Optional[dict[str, Any]],
        *,
        runtime: Optional[CloudRuntime],
        client: Any,
        explicit_proxy_override: Optional[dict[str, Any]] = None,
        proxy_target_regions: Optional[list[str]] = None,
        proxy_target_cities: Optional[list[str]] = None,
        trust_explicit_proxy_override: bool = False,
    ) -> dict[str, Any]:
        source_manifest = dict(manifest or {})
        explicit = dict(explicit_proxy_override or {})
        source_binding = cls._resolve_source_proxy_order_binding(source_manifest)
        target_binding = cls._resolve_target_proxy_order_binding(runtime)
        live_proxy_profile = dict(source_manifest.get("live_proxy_profile") or {})
        live_proxy = dict(live_proxy_profile.get("proxy") or {})
        host_proxy = dict((source_manifest.get("myt_device_profile") or {}).get("proxy") or {})
        explicit_has_proxy = bool(explicit.get("ip") and explicit.get("port"))
        candidate = explicit if explicit_has_proxy else live_proxy if live_proxy.get("ip") and live_proxy.get("port") else host_proxy
        source_order_id = int(source_binding.get("order_id") or 0) if source_binding else 0
        target_order_id = int(target_binding.get("order_id") or 0) if target_binding else 0
        source_slot = int(source_binding.get("slot") or 0) if source_binding and source_binding.get("slot") not in (None, "") else 0
        target_slot = int(target_binding.get("slot") or 0) if target_binding and target_binding.get("slot") not in (None, "") else 0
        source_location = (
            cls._resolve_source_proxy_location(source_manifest, candidate, binding=source_binding)
            if candidate
            else {}
        )
        explicit_target_regions = cls._normalize_geo_targets(proxy_target_regions)
        explicit_target_cities = cls._normalize_geo_targets(proxy_target_cities)
        target_regions = list(explicit_target_regions)
        target_cities = list(explicit_target_cities)
        if not target_regions and source_location.get("effective_region_raw"):
            target_regions = [str(source_location.get("effective_region_raw") or "").strip()]
        if not target_cities and source_location.get("effective_city_raw"):
            target_cities = [str(source_location.get("effective_city_raw") or "").strip()]
        source_provider_city = str(
            ((source_location.get("checkpoint_labels") or {}).get("provider_city_raw") if isinstance(source_location.get("checkpoint_labels"), dict) else "")
            or ((source_location.get("proxy_labels") or {}).get("provider_city_raw") if isinstance(source_location.get("proxy_labels"), dict) else "")
            or ""
        ).strip()
        source_provider_city_norm = cls._normalize_geo_label(source_provider_city)
        resolved_target_cities: list[str] = []
        for city in target_cities:
            city_text = str(city or "").strip()
            if not city_text:
                continue
            city_norm = cls._normalize_geo_label(city_text)
            if (
                source_provider_city
                and city_norm
                and source_provider_city_norm
                and city_norm != source_provider_city_norm
            ):
                continue
            resolved_target_cities.append(city_text)
        target_cities = resolved_target_cities
        rebind_to_target_slot = (
            target_order_id > 0
            and (
                source_order_id <= 0
                or source_order_id != target_order_id
                or (source_slot > 0 and target_slot > 0 and source_slot != target_slot)
            )
        )
        explicit_username = str(explicit.get("username") or "").strip()
        explicit_matches_target_order = bool(
            explicit_has_proxy
            and target_order_id > 0
            and explicit_username == str(target_order_id)
        )
        plan = {
            "selected_proxy": None,
            "selected_source": None,
            "source_proxy": candidate or None,
            "original_proxy_check": None,
            "fallback": None,
            "source_binding": source_binding or None,
            "target_binding": target_binding or None,
            "source_geo": source_location or None,
            "proxy_target_regions": target_regions,
            "proxy_target_cities": target_cities,
            "explicit_proxy_target_regions": explicit_target_regions,
            "explicit_proxy_target_cities": explicit_target_cities,
            "rebind_to_target_slot": rebind_to_target_slot,
            "explicit_proxy_ignored_for_target_rebind": bool(explicit_has_proxy and rebind_to_target_slot),
            "explicit_proxy_matches_target_order": explicit_matches_target_order,
            "trust_explicit_proxy_override": bool(trust_explicit_proxy_override),
        }
        if explicit_has_proxy and trust_explicit_proxy_override:
            probe = cls._evaluate_proxy_candidate(client, explicit)
            plan["original_proxy_check"] = probe
            if probe.get("available"):
                plan.update({
                    "status": "success",
                    "selected_proxy": explicit,
                    "selected_source": "trusted_explicit_proxy_override",
                    "rebind_to_target_slot": False,
                    "explicit_proxy_ignored_for_target_rebind": False,
                })
                return plan
            replacement_binding = target_binding or source_binding
            if replacement_binding and (target_regions or target_cities):
                registration_override = cls._assign_restore_proxy_with_registration_flow(
                    runtime,
                    replacement_binding,
                    target_regions=target_regions,
                    target_cities=target_cities,
                    unavailable_proxy=explicit,
                )
                plan["target_registration_proxy_assignment"] = registration_override
                if registration_override.get("status") == "success" and isinstance(
                    registration_override.get("selected_proxy"),
                    dict,
                ):
                    plan.update({
                        "status": "success",
                        "selected_proxy": dict(registration_override.get("selected_proxy") or {}),
                        "selected_source": "target_order_registration_proxy_flow",
                        "rebind_to_target_slot": False,
                        "explicit_proxy_ignored_for_target_rebind": False,
                    })
                    return plan
            plan.update({
                "status": "failed",
                "reason": "trusted_explicit_proxy_override_unavailable",
            })
            return plan
        if explicit_has_proxy and not explicit_target_cities:
            explicit_username_matches_source = bool(
                source_order_id > 0 and explicit_username == str(source_order_id)
            )
            if explicit_username_matches_source:
                probe = cls._evaluate_proxy_candidate(client, explicit)
                plan["original_proxy_check"] = probe
                if probe.get("available"):
                    plan.update({
                        "status": "success",
                        "selected_proxy": explicit,
                        "selected_source": "explicit_source_order_same_region_proxy",
                        "rebind_to_target_slot": False,
                        "explicit_proxy_ignored_for_target_rebind": False,
                    })
                    return plan
                plan.update({
                    "status": "failed",
                    "reason": "explicit_source_order_same_region_proxy_unavailable",
                })
                return plan
        if explicit_matches_target_order:
            probe = cls._evaluate_proxy_candidate(client, explicit)
            plan["original_proxy_check"] = probe
            if probe.get("available"):
                plan.update({
                    "status": "success",
                    "selected_proxy": explicit,
                    "selected_source": "explicit_target_order_proxy_locked",
                    "rebind_to_target_slot": False,
                    "explicit_proxy_ignored_for_target_rebind": False,
                })
                return plan
            plan.update({
                "status": "failed",
                "reason": "explicit_target_order_proxy_unavailable",
            })
            return plan
        if rebind_to_target_slot:
            registration_override = cls._assign_restore_proxy_with_registration_flow(
                runtime,
                target_binding,
                target_regions=target_regions,
                target_cities=target_cities,
                unavailable_proxy=candidate,
            )
            plan["target_registration_proxy_assignment"] = registration_override
            if registration_override.get("status") == "success" and isinstance(registration_override.get("selected_proxy"), dict):
                plan.update({
                    "status": "success",
                    "selected_proxy": dict(registration_override.get("selected_proxy") or {}),
                    "selected_source": "target_slot_registration_proxy_flow",
                })
                return plan
            target_override = cls._resolve_target_order_proxy_override(
                target_binding,
                client=client,
                runtime=runtime,
                target_regions=target_regions,
                target_cities=target_cities,
                require_live_exchange=bool(target_regions or target_cities),
                unavailable_proxy=candidate,
            )
            plan["target_order_override"] = target_override
            if target_override.get("status") == "success" and isinstance(target_override.get("selected_proxy"), dict):
                plan.update({
                    "status": "success",
                    "selected_proxy": dict(target_override.get("selected_proxy") or {}),
                    "selected_source": "target_slot_order_proxy",
                })
                return plan
            plan.update({
                "status": "failed",
                "reason": "target_slot_order_proxy_unavailable",
            })
            return plan
        if target_order_id > 0 and (explicit_target_regions or explicit_target_cities):
            registration_override = cls._assign_restore_proxy_with_registration_flow(
                runtime,
                target_binding or source_binding,
                target_regions=target_regions,
                target_cities=target_cities,
                unavailable_proxy=candidate,
            )
            plan["target_registration_proxy_assignment"] = registration_override
            if registration_override.get("status") == "success" and isinstance(registration_override.get("selected_proxy"), dict):
                plan.update({
                    "status": "success",
                    "selected_proxy": dict(registration_override.get("selected_proxy") or {}),
                    "selected_source": "target_order_registration_proxy_flow",
                })
                return plan
            target_override = cls._resolve_target_order_proxy_override(
                target_binding or source_binding,
                client=client,
                runtime=runtime,
                target_regions=target_regions,
                target_cities=target_cities,
                require_live_exchange=True,
                unavailable_proxy=candidate,
            )
            plan["target_order_override"] = target_override
            if target_override.get("status") == "success" and isinstance(target_override.get("selected_proxy"), dict):
                plan.update({
                    "status": "success",
                    "selected_proxy": dict(target_override.get("selected_proxy") or {}),
                    "selected_source": "target_order_live_exchange",
                })
                return plan
            plan.update({
                "status": "failed",
                "reason": "target_order_live_exchange_unavailable",
            })
            return plan
        if not candidate:
            plan.update({"status": "skipped", "reason": "missing_source_proxy"})
            return plan
        probe = cls._evaluate_proxy_candidate(client, candidate)
        plan["original_proxy_check"] = probe
        if probe.get("available"):
            plan.update({
                "status": "success",
                "selected_proxy": candidate,
                "selected_source": (
                    "explicit_proxy_override"
                    if explicit.get("ip") and explicit.get("port")
                    else "original_proxy_target_runtime_ready"
                    if rebind_to_target_slot
                    else "original_proxy"
                ),
            })
            return plan
        if target_order_id > 0:
            registration_override = cls._assign_restore_proxy_with_registration_flow(
                runtime,
                target_binding or source_binding,
                target_regions=target_regions,
                target_cities=target_cities,
                unavailable_proxy=candidate,
            )
            plan["target_registration_proxy_assignment"] = registration_override
            if registration_override.get("status") == "success" and isinstance(registration_override.get("selected_proxy"), dict):
                plan.update({
                    "status": "success",
                    "selected_proxy": dict(registration_override.get("selected_proxy") or {}),
                    "selected_source": "target_order_registration_proxy_flow",
                })
                return plan
            target_override = cls._resolve_target_order_proxy_override(
                target_binding or source_binding,
                client=client,
                runtime=runtime,
                target_regions=target_regions,
                target_cities=target_cities,
                require_live_exchange=True,
                unavailable_proxy=candidate,
            )
            plan["target_order_override"] = target_override
            if target_override.get("status") == "success" and isinstance(target_override.get("selected_proxy"), dict):
                plan.update({
                    "status": "success",
                    "selected_proxy": dict(target_override.get("selected_proxy") or {}),
                    "selected_source": "target_order_live_exchange",
                })
                return plan
        fallback = cls._build_same_city_proxy_override(
            source_manifest,
            client=client,
            runtime=runtime,
            unavailable_proxy=candidate,
            exchange_binding=target_binding if rebind_to_target_slot else None,
            location_binding=source_binding,
        )
        plan["fallback"] = fallback
        if fallback.get("status") == "success" and isinstance(fallback.get("selected_proxy"), dict):
            plan.update({
                "status": "success",
                "selected_proxy": dict(fallback.get("selected_proxy") or {}),
                "selected_source": "target_slot_same_city_fallback" if rebind_to_target_slot else "same_city_fallback",
            })
            return plan
        plan.update({
            "status": "failed",
            "reason": "target_slot_proxy_rebind_failed" if rebind_to_target_slot else "original_proxy_unavailable_and_same_city_fallback_failed",
        })
        return plan

    @classmethod
    def _relax_strict_compare_for_proxy_fallback(
        cls,
        strict_compare: Optional[dict[str, Any]],
        proxy_restore_plan: Optional[dict[str, Any]],
    ) -> dict[str, Any]:
        compare = dict(strict_compare or {})
        plan = dict(proxy_restore_plan or {})
        fallback = dict(plan.get("fallback") or {})
        selected_source = str(plan.get("selected_source") or "").strip().lower()
        if selected_source == "source_proxy":
            return compare
        if selected_source in {"explicit_proxy_override", "trusted_explicit_proxy_override"}:
            match_scope = "explicit"
        elif selected_source == "explicit_target_order_proxy_locked":
            match_scope = selected_source
        elif selected_source == "explicit_source_order_same_region_proxy":
            match_scope = "region"
        elif selected_source in {
            "target_slot_order_proxy",
            "target_order_live_exchange",
            "target_slot_registration_proxy_flow",
            "target_order_registration_proxy_flow",
        }:
            match_scope = selected_source
        elif fallback.get("status") != "success" and selected_source not in {
                    "same_city_fallback",
                    "same_region_fallback",
                    "target_slot_same_city_fallback",
                    "explicit_source_order_same_region_proxy",
                }:
            return compare
        else:
            match_scope = str(fallback.get("selected_proxy_match_scope") or "").strip().lower()
            if match_scope not in {"city", "region", "target_slot_order"}:
                match_scope = "city" if "city" in selected_source else "region" if "region" in selected_source else "fallback"
        blocking = dict(compare.get("blocking_mismatches") or {})
        if not blocking.get("proxy"):
            return compare
        warnings = dict(compare.get("warnings") or {})
        warnings["proxy_fallback"] = {
            "summary": "恢复时使用了明确指定的新出口；已放宽 strict clone 中的代理精确匹配。",
            "match_scope": match_scope,
            "selected_source": selected_source or "fallback",
            "source_geo": fallback.get("source_geo") or {},
            "selected_proxy_geo": fallback.get("selected_proxy_geo") or {},
        }
        blocking.pop("proxy", None)
        compare["blocking_mismatches"] = blocking
        compare["warnings"] = warnings
        compare["exact_match"] = not bool(blocking)
        return compare

    @classmethod
    def _relax_strict_compare_for_target_runtime_rebind(
        cls,
        strict_compare: Optional[dict[str, Any]],
        proxy_restore_plan: Optional[dict[str, Any]],
        overlay_apply: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        compare = dict(strict_compare or {})
        plan = dict(proxy_restore_plan or {})
        selected_source = str(plan.get("selected_source") or "").strip().lower()
        if not (
            plan.get("rebind_to_target_slot")
            or selected_source in {
                "target_slot_order_proxy",
                "target_order_live_exchange",
                "target_slot_same_city_fallback",
                "target_slot_registration_proxy_flow",
                "target_order_registration_proxy_flow",
                "explicit_proxy_override",
            }
        ):
            return compare

        blocking = dict(compare.get("blocking_mismatches") or {})
        overlay_blocking = dict(blocking.get("device_overlay") or {})
        relaxed_overlay = {
            field: overlay_blocking.pop(field)
            for field in TARGET_RUNTIME_REBIND_OVERLAY_FIELDS
            if field in overlay_blocking
        }
        if not relaxed_overlay:
            return compare

        if overlay_blocking:
            blocking["device_overlay"] = overlay_blocking
        else:
            blocking.pop("device_overlay", None)

        warnings = dict(compare.get("warnings") or {})
        warnings["target_runtime_rebind_overlay"] = {
            "summary": "恢复时已切到目标坑位/目标订单运行信息，运营商字段按目标运行环境记录，不再要求和来源备份完全一致。",
            "relaxed_fields": relaxed_overlay,
            "selected_proxy_source": selected_source or None,
            "overlay_apply": dict(overlay_apply or {}),
        }
        compare["blocking_mismatches"] = blocking
        compare["warnings"] = warnings
        compare["exact_match"] = not bool(blocking)
        return compare

    @classmethod
    def _apply_final_strict_clone_overlay(
        cls,
        runtime: CloudRuntime,
        local_manifest: dict[str, Any],
        *,
        client: Any,
        enabled: bool,
    ) -> dict[str, Any]:
        if not enabled:
            return {"skipped": True, "reason": "strict_clone_disabled"}
        if not dict((local_manifest or {}).get("device_overlay") or {}):
            return {"skipped": True, "reason": "missing_device_overlay"}

        result = cls._apply_manifest_device_info(
            runtime,
            local_manifest,
            client=client,
            apply_native_device_info=False,
            apply_explicit_overlay=True,
            apply_host_model=False,
            apply_proxy=False,
            allow_v3_overlay_without_native_payload=True,
        )
        result["phase"] = "final_strict_clone_overlay"
        with contextlib.suppress(Exception):
            cls._shell(client, "sync >/dev/null 2>&1 || true")
        return result

    @classmethod
    def _extract_device_info_backup_payload(cls, result: Any) -> str:
        if isinstance(result, str):
            return result.strip()
        if not isinstance(result, dict):
            return ""
        for key in ("data", "ret", "msg", "message", "raw"):
            value = result.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
        return ""

    @classmethod
    def _capture_device_info_backup(cls, client: Any) -> dict[str, Any]:
        original_timeout = getattr(client, "timeout", None)
        errors: list[str] = []
        raw_result: Any = None
        try:
            timeout_candidates: list[int] = []
            for candidate in (max(int(original_timeout or 0), 30), 60):
                if candidate not in timeout_candidates:
                    timeout_candidates.append(candidate)
            for timeout_value in timeout_candidates:
                try:
                    if original_timeout is not None:
                        client.timeout = timeout_value
                    raw_result = client.backup_device_info()
                    if isinstance(raw_result, dict):
                        reason = str(raw_result.get("reason") or raw_result.get("msg") or "").strip().lower()
                        if raw_result.get("code") == 202 and "not support" in reason:
                            return {
                                "supported": False,
                                "payload": "",
                                "error": "task is not support!",
                                "raw_result": raw_result,
                            }
                    cls._validate_action_payload(raw_result, "备份设备指纹")
                    payload = cls._extract_device_info_backup_payload(raw_result)
                    if payload:
                        return {
                            "supported": True,
                            "payload": payload,
                            "raw_result": raw_result,
                            "timeout_seconds": timeout_value,
                        }
                    errors.append(f"timeout={timeout_value}: 接口未返回可用设备指纹")
                except Exception as exc:  # noqa: BLE001
                    if "not support" in str(exc).lower():
                        return {
                            "supported": False,
                            "payload": "",
                            "error": "task is not support!",
                            "raw_result": raw_result,
                        }
                    errors.append(f"timeout={timeout_value}: {exc}")
            return {
                "supported": False,
                "payload": "",
                "error": " | ".join(errors) or "接口未返回可用设备指纹",
                "raw_result": raw_result,
            }
        finally:
            if original_timeout is not None:
                try:
                    client.timeout = original_timeout
                except Exception:
                    pass

    @classmethod
    def _stage_core_files(
        cls,
        client: Any,
        *,
        selected_files: list[RemoteFileInfo],
        remote_dir: str,
    ) -> str:
        payload_root = f"{remote_dir.rstrip('/')}/payload"
        cls._shell(client, f"mkdir -p {cls._quote(payload_root)}")
        for file_info in selected_files:
            destination = f"{payload_root.rstrip('/')}/{file_info.remote_path.lstrip('/')}"
            XHSReadonlyScanService.copy_remote_file(client, file_info.remote_path, destination)
        return payload_root

    @classmethod
    def _build_remote_archive(
        cls,
        client: Any,
        *,
        plan: dict[str, Any],
        remote_dir: str,
        remote_archive: str,
    ) -> None:
        cls._shell(client, f"mkdir -p {cls._quote(remote_dir)}")
        cls._shell(client, f"rm -f {cls._quote(remote_archive)}")

        if plan.get("profile") == "full":
            relative_paths = [str(path).lstrip("/") for path in (plan.get("selected_remote_paths") or []) if str(path).strip()]
            if not relative_paths:
                raise RuntimeError("没有可归档的小红书路径")
            tar_inputs = " ".join(cls._quote(item) for item in relative_paths)
            command = (
                f"tar -czf {cls._quote(remote_archive)} -C / {tar_inputs}; "
                f"sync >/dev/null 2>&1 || true"
            )
            cls._shell(client, command)
            return

        relative_paths = [
            str(path).lstrip("/")
            for path in (plan.get("selected_remote_paths") or [])
            if str(path).strip()
        ]
        if not relative_paths:
            raise RuntimeError("没有可归档的小红书账号文件")
        tar_inputs = " ".join(cls._quote(item) for item in relative_paths)
        command = (
            f"tar -czf {cls._quote(remote_archive)} -C / {tar_inputs}; "
            f"sync >/dev/null 2>&1 || true"
        )
        cls._shell(client, command)

    @classmethod
    def _apply_host_side_device_profile(
        cls,
        runtime: CloudRuntime,
        device_profile: dict[str, Any],
        *,
        client: Any,
        apply_model: bool = True,
        apply_proxy: bool = True,
        proxy_override: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        profile = dict(device_profile or {})
        override_proxy = dict(proxy_override or {})
        if override_proxy.get("ip") and override_proxy.get("port"):
            profile["proxy"] = {
                "ip": str(override_proxy.get("ip") or "").strip(),
                "port": int(override_proxy.get("port") or 0),
                "username": str(override_proxy.get("username") or "").strip(),
                "password": str(override_proxy.get("password") or "").strip(),
                "type": int(override_proxy.get("type") or 2),
            }
        if not profile:
            return {"applied": False, "reason": "missing_profile"}

        results: dict[str, Any] = {"applied": False}
        if override_proxy.get("ip") and override_proxy.get("port"):
            results["proxy_override"] = dict(profile.get("proxy") or {})
        host_api = MoyuntengHostAPI(base_url=runtime.host_api_url, timeout=60)
        try:
            model_path = str(profile.get("model_path") or "").strip()
            if model_path and apply_model:
                try:
                    resolved_model = model_path
                    online_model: dict[str, Any] = {}
                    try:
                        local_models = asyncio.run(host_api.list_local_phone_models())
                        local_model_items = host_api.extract_items(local_models)
                        normalized_requested = model_path.upper()
                        matched_items = [
                            item
                            for item in local_model_items
                            if str(item.get("name") or "").strip().upper() == normalized_requested
                            or str(item.get("name") or "").strip().upper().startswith(f"{normalized_requested}_")
                        ]
                        if matched_items:
                            matched_items = sorted(
                                matched_items,
                                key=lambda item: int(item.get("mtimestamp") or 0),
                                reverse=True,
                            )
                            resolved_model = str(matched_items[0].get("name") or model_path).strip() or model_path
                        results["requested_model_path"] = model_path
                        results["resolved_local_model"] = resolved_model
                    except Exception as exc:  # noqa: BLE001
                        results["resolve_model_error"] = str(exc)

                    normalized_requested_base = model_path.upper().split("_", 1)[0]
                    if resolved_model == model_path:
                        try:
                            online_models = asyncio.run(host_api.list_online_phone_models())
                            online_model_items = host_api.extract_items(online_models)
                            online_candidates = [
                                item
                                for item in online_model_items
                                if str(item.get("name") or "").strip().upper() == normalized_requested_base
                            ]
                            if online_candidates:
                                online_candidates = sorted(
                                    online_candidates,
                                    key=lambda item: int(item.get("currentVersion") or item.get("version") or 0),
                                    reverse=True,
                                )
                                online_model = dict(online_candidates[0])
                                results["resolved_online_model"] = {
                                    "id": str(online_model.get("id") or "").strip(),
                                    "name": str(online_model.get("name") or "").strip(),
                                    "currentVersion": str(online_model.get("currentVersion") or "").strip(),
                                }
                        except Exception as exc:  # noqa: BLE001
                            results["resolve_online_model_error"] = str(exc)

                    current_model_path = str((runtime.cloud_item or {}).get("modelPath") or "").strip()
                    normalized_current_model = current_model_path.upper().split("_", 1)[0]
                    normalized_requested_model = model_path.upper().split("_", 1)[0]
                    normalized_resolved_model = resolved_model.upper().split("_", 1)[0]
                    if normalized_current_model and normalized_current_model in {
                        normalized_requested_model,
                        normalized_resolved_model,
                    }:
                        results["model_skipped"] = {
                            "reason": "already_matching_model",
                            "current_model_path": current_model_path,
                        }
                    else:
                        if online_model.get("id"):
                            model_result = asyncio.run(
                                host_api.switch_android_model(
                                    runtime.cloud_name,
                                    model_id=str(online_model.get("id") or ""),
                                    model_name=str(online_model.get("name") or "") or None,
                                )
                            )
                            results["model_switch_source"] = "online_model_id"
                        else:
                            model_result = asyncio.run(host_api.switch_android_model(runtime.cloud_name, local_model=resolved_model))
                            results["model_switch_source"] = "local_model"
                        results["model"] = model_result
                        if host_api.is_success(model_result):
                            results["applied"] = True
                except Exception as exc:  # noqa: BLE001
                    results["model_error"] = str(exc)
            elif model_path:
                results["model_skipped"] = {"reason": "disabled_for_phase"}

            proxy = profile.get("proxy") or {}
            if isinstance(proxy, dict) and proxy.get("ip") and proxy.get("port") and apply_proxy:
                try:
                    proxy_result = client.set_proxy(
                        str(proxy.get("ip")),
                        int(proxy.get("port")),
                        str(proxy.get("username") or ""),
                        str(proxy.get("password") or ""),
                        int(proxy.get("type") or 2),
                    )
                    results["proxy"] = proxy_result
                    if isinstance(proxy_result, dict) and proxy_result.get("code") in (None, 0, 200):
                        results["applied"] = True
                except Exception as exc:  # noqa: BLE001
                    results["proxy_error"] = str(exc)
            elif isinstance(proxy, dict) and proxy.get("ip") and proxy.get("port"):
                results["proxy_skipped"] = {"reason": "disabled_for_phase"}
        finally:
            try:
                asyncio.run(host_api.close())
            except Exception:
                pass

        return results

    @classmethod
    def _apply_runtime_display_profile(
        cls,
        client: Any,
        environment_profile: Optional[dict[str, Any]],
    ) -> dict[str, Any]:
        profile = dict(environment_profile or {})
        requested_size = cls._clean_scalar(profile.get("wm_size"))
        requested_density = cls._clean_scalar(profile.get("wm_density"))
        if not requested_size and not requested_density:
            return {"applied": False, "reason": "missing_wm_profile"}

        results: dict[str, Any] = {
            "requested": {
                "wm_size": requested_size,
                "wm_density": requested_density,
            },
            "applied": False,
            "commands": [],
            "command_errors": [],
        }
        if requested_size:
            try:
                cls._shell(client, f"wm size {cls._quote(requested_size)}")
                results["commands"].append({"command": "wm size", "value": requested_size})
                results["applied"] = True
            except Exception as exc:  # noqa: BLE001
                results["command_errors"].append({"command": "wm size", "error": str(exc)})
        if requested_density:
            try:
                cls._shell(client, f"wm density {cls._quote(requested_density)}")
                results["commands"].append({"command": "wm density", "value": requested_density})
                results["applied"] = True
            except Exception as exc:  # noqa: BLE001
                results["command_errors"].append({"command": "wm density", "error": str(exc)})

        results["verified"] = cls._screen_metrics(client)
        results["mismatches"] = {}
        for field in ("wm_size", "wm_density"):
            requested_value = cls._clean_scalar(results["requested"].get(field))
            verified_value = cls._clean_scalar((results.get("verified") or {}).get(field))
            if requested_value and verified_value and requested_value != verified_value:
                results["mismatches"][field] = {"source": requested_value, "target": verified_value}
        return results

    @classmethod
    def _apply_manifest_device_info(
        cls,
        runtime: CloudRuntime,
        local_manifest: dict[str, Any],
        *,
        client: Any,
        apply_native_device_info: bool = True,
        apply_explicit_overlay: bool = True,
        apply_host_model: bool = True,
        apply_proxy: bool = True,
        proxy_override: Optional[dict[str, Any]] = None,
        allow_v3_overlay_without_native_payload: bool = False,
    ) -> dict[str, Any]:
        manifest = dict(local_manifest or {})
        raw_device_info = manifest.get("device_info_backup") or {}
        effective_proxy_override = dict(proxy_override or {})
        payload = ""
        if isinstance(raw_device_info, dict):
            payload = str(raw_device_info.get("payload") or "").strip()
        runtime_api_version = str(getattr(runtime, "api_version", "") or "").strip().lower()
        skip_explicit_overlay_for_v3 = (
            runtime_api_version == "v3"
            and not payload
            and not allow_v3_overlay_without_native_payload
        )

        results: dict[str, Any] = {}
        if payload and apply_native_device_info:
            try:
                restore_result = client.restore_device_info(payload)
                cls._validate_action_payload(restore_result, "恢复设备指纹")
                results["device_info_backup"] = restore_result
                results["applied"] = True
            except Exception as exc:  # noqa: BLE001
                results["device_info_backup_error"] = str(exc)
        elif payload:
            results["device_info_backup_skipped"] = {"reason": "disabled_for_phase"}

        explicit_overlay = manifest.get("device_overlay") or {}
        if explicit_overlay and apply_explicit_overlay and not skip_explicit_overlay_for_v3:
            explicit_result = cls._apply_explicit_device_overlay(client, explicit_overlay)
            results["device_overlay"] = explicit_result
            results["applied"] = bool(results.get("applied")) or bool(explicit_result.get("applied"))
        elif explicit_overlay and skip_explicit_overlay_for_v3:
            results["device_overlay_skipped"] = {
                "reason": "v3_overlay_unsupported_without_native_payload",
            }
        elif explicit_overlay:
            results["device_overlay_skipped"] = {"reason": "disabled_for_phase"}

        live_proxy_profile = manifest.get("live_proxy_profile") or {}
        live_proxy = dict(live_proxy_profile.get("proxy") or {})
        if (
            not (effective_proxy_override.get("ip") and effective_proxy_override.get("port"))
            and live_proxy_profile.get("ready") is True
            and live_proxy.get("ip")
            and live_proxy.get("port")
        ):
            effective_proxy_override = live_proxy
            results["proxy_override_source"] = "live_proxy_profile"
        elif effective_proxy_override.get("ip") and effective_proxy_override.get("port"):
            results["proxy_override_source"] = "explicit_override"

        host_profile = manifest.get("myt_device_profile") or {}
        host_side = cls._apply_host_side_device_profile(
            runtime,
            host_profile,
            client=client,
            apply_model=apply_host_model,
            apply_proxy=apply_proxy,
            proxy_override=effective_proxy_override,
        )
        results["myt_host_profile"] = host_side
        results["applied"] = bool(results.get("applied")) or bool(host_side.get("applied"))
        return results

    @classmethod
    def _resolve_app_uid(cls, client: Any) -> Optional[int]:
        commands = (
            f"cmd package list packages -U {cls._quote(XHS_PACKAGE)} 2>/dev/null || true",
            f"dumpsys package {cls._quote(XHS_PACKAGE)} 2>/dev/null | grep userId= | head -n 1 || true",
        )
        for command in commands:
            try:
                output = cls._shell(client, command)
            except Exception:
                continue
            text = str(output or "")
            for pattern in (r"\buid:(\d+)\b", r"\buserId=(\d+)\b", r"\buid=(\d+)\b", r"\b(\d{5,})\b"):
                match = re.search(pattern, text)
                if match:
                    value = int(match.group(1))
                    if value > 10000:
                        return value
        return None

    @classmethod
    def _resolve_package_apk_path(cls, client: Any, package: str = XHS_PACKAGE) -> Optional[str]:
        try:
            output = cls._shell(client, f"pm path {cls._quote(package)} 2>/dev/null || true")
        except Exception:
            return None
        for line in str(output or "").splitlines():
            cleaned = line.strip()
            if cleaned.startswith("package:"):
                path = cleaned.split(":", 1)[1].strip()
                if path:
                    return path
        return None

    @classmethod
    def _package_preflight(cls, client: Any, package: str = XHS_PACKAGE) -> dict[str, Any]:
        apk_path = cls._resolve_package_apk_path(client, package)
        return {
            "package": package,
            "installed": bool(apk_path),
            "apk_path": apk_path,
            "apk_path_exists": bool(apk_path and cls._path_exists(client, apk_path)),
        }

    @classmethod
    def _validate_action_payload(cls, payload: Any, action: str) -> Any:
        if not isinstance(payload, dict):
            return payload
        code = payload.get("code")
        if code in (None, 0, 200):
            return payload
        message = payload.get("message") or payload.get("msg") or payload.get("error") or payload
        raise RuntimeError(f"{action}返回失败: {message}")

    @classmethod
    def _download_archive(
        cls,
        client: Any,
        remote_path: str,
        local_path: Path,
        *,
        expected_size: Optional[int] = None,
    ) -> dict[str, Any]:
        local_path = Path(local_path).expanduser().resolve()
        local_path.parent.mkdir(parents=True, exist_ok=True)
        temp_path = local_path.with_name(f"{local_path.name}.part")
        errors: list[str] = []

        session = getattr(client, "session", None)
        base_url = str(getattr(client, "base_url", "") or "").rstrip("/")
        if session is not None and base_url:
            download_urls: list[str] = []
            if callable(getattr(client, "upload_file", None)):
                download_urls.append(f"{base_url}/download?path={quote(remote_path, safe='')}")
            download_urls.append(f"{base_url}/files?download={quote(remote_path, safe='')}")
            seen_urls: set[str] = set()
            for url in download_urls:
                if url in seen_urls:
                    continue
                seen_urls.add(url)
                try:
                    local_size = 0
                    digest = hashlib.sha256()
                    with session.get(url, timeout=max(getattr(client, "timeout", 30), 30), stream=True) as response:
                        response.raise_for_status()
                        with temp_path.open("wb") as file_obj:
                            for chunk in response.iter_content(chunk_size=1024 * 1024):
                                if not chunk:
                                    continue
                                file_obj.write(chunk)
                                digest.update(chunk)
                                local_size += len(chunk)
                    if expected_size is not None and local_size != int(expected_size):
                        raise RuntimeError(
                            f"下载后本地文件大小不匹配: expected={expected_size} actual={local_size}"
                        )
                    temp_path.replace(local_path)
                    return {
                        "method": "http.stream",
                        "local_size_bytes": local_size,
                        "sha256": digest.hexdigest(),
                    }
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{url} 下载失败: {exc}")
                    try:
                        temp_path.unlink(missing_ok=True)
                    except Exception:
                        pass

        try:
            content = client.download_file(remote_path)
            digest = hashlib.sha256(content).hexdigest()
            temp_path.write_bytes(content)
            local_size = temp_path.stat().st_size
            if expected_size is not None and local_size != int(expected_size):
                raise RuntimeError(f"下载后本地文件大小不匹配: expected={expected_size} actual={local_size}")
            temp_path.replace(local_path)
            return {
                "method": "client.download_file",
                "local_size_bytes": local_size,
                "sha256": digest,
            }
        except Exception as exc:  # noqa: BLE001
            errors.append(f"client.download_file 下载失败: {exc}")
            try:
                temp_path.unlink(missing_ok=True)
            except Exception:
                pass
        raise RuntimeError("下载小红书归档失败: " + " | ".join(error for error in errors if error))

    @classmethod
    def _validate_local_archive(
        cls,
        local_archive: Path,
        *,
        profile: str,
        expected_remote_paths: list[str],
    ) -> dict[str, Any]:
        local_archive = Path(local_archive).expanduser().resolve()
        file_entries: set[str] = set()
        sample_entries: list[str] = []
        file_count = 0
        with tarfile.open(local_archive, "r:gz") as tar:
            for member in tar:
                if member.isdir():
                    continue
                normalized_name = cls._normalize_archive_entry(member.name)
                if not normalized_name:
                    continue
                file_count += 1
                file_entries.add(normalized_name)
                if len(sample_entries) < 10:
                    sample_entries.append(normalized_name)
        if file_count <= 0:
            raise RuntimeError(f"本地归档为空或不可读: {local_archive}")

        missing_entries: list[str] = []
        tolerated_missing_entries: list[str] = []
        if str(profile or "").lower() != "full":
            expected_entries = {
                cls._normalize_archive_entry(path)
                for path in (expected_remote_paths or [])
                if str(path or "").strip()
            }
            missing_entries = sorted(entry for entry in expected_entries if entry and entry not in file_entries)
            tolerated_missing_entries = [entry for entry in missing_entries if cls._is_volatile_state_path(entry)]
            blocking_missing_entries = [
                entry for entry in missing_entries if entry not in set(tolerated_missing_entries)
            ]
            if blocking_missing_entries:
                raise RuntimeError(
                    "本地归档缺少关键账号文件: "
                    + ", ".join(blocking_missing_entries[:8])
                    + (" ..." if len(blocking_missing_entries) > 8 else "")
                )
        return {
            "valid": True,
            "file_entry_count": file_count,
            "sample_entries": sample_entries,
            "missing_expected_entries": missing_entries,
            "tolerated_missing_entries": tolerated_missing_entries,
        }

    @classmethod
    def _verify_restored_payload(
        cls,
        client: Any,
        local_manifest: dict[str, Any],
        *,
        profile: str,
        private_root: Optional[str],
        external_root: Optional[str],
        strict_sizes: bool = True,
    ) -> dict[str, Any]:
        normalized_profile = str(profile or DEFAULT_BACKUP_PROFILE).lower()
        if normalized_profile == "full":
            roots = {
                "private_root_exists": bool(private_root),
                "external_root_exists": bool(external_root),
            }
            if not any(roots.values()):
                raise RuntimeError("全量恢复后未发现任何小红书数据目录")
            return {
                "mode": "full",
                "roots": roots,
            }

        expected_paths = [
            str(path or "").strip()
            for path in (local_manifest.get("selected_remote_paths") or [])
            if str(path or "").strip()
        ]
        expected_entries = {
            str(entry.get("remote_path") or "").strip(): entry
            for entry in (local_manifest.get("selected_file_entries") or [])
            if isinstance(entry, dict) and str(entry.get("remote_path") or "").strip()
        }
        verified_count = 0
        missing_paths: list[str] = []
        size_mismatches: list[dict[str, Any]] = []
        for remote_path in expected_paths:
            restored_info = cls._remote_file_info(client, remote_path)
            if not restored_info:
                missing_paths.append(remote_path)
                continue
            verified_count += 1
            expected_entry = expected_entries.get(remote_path)
            if expected_entry is None:
                continue
            expected_size = int(expected_entry.get("size") or 0)
            actual_size = int(restored_info.size or 0)
            if expected_size != actual_size:
                size_mismatches.append(
                    {
                        "remote_path": remote_path,
                        "expected_size": expected_size,
                        "actual_size": actual_size,
                    }
                )
        if missing_paths or (strict_sizes and size_mismatches):
            problems: list[str] = []
            if missing_paths:
                problems.append(
                    "缺失文件: "
                    + ", ".join(missing_paths[:8])
                    + (" ..." if len(missing_paths) > 8 else "")
                )
            if size_mismatches:
                preview = ", ".join(
                    f"{item['remote_path']}({item['expected_size']}!={item['actual_size']})"
                    for item in size_mismatches[:6]
                )
                problems.append("文件大小不匹配: " + preview + (" ..." if len(size_mismatches) > 6 else ""))
            raise RuntimeError("恢复校验失败: " + " | ".join(problems))
        return {
            "mode": APP_STATE_BACKUP_PROFILE,
            "expected_file_count": len(expected_paths),
            "verified_file_count": verified_count,
            "missing_paths": missing_paths,
            "size_mismatches": size_mismatches,
            "strict_sizes": bool(strict_sizes),
        }

    @classmethod
    def _default_key_account_paths(cls) -> dict[str, str]:
        return {
            "login_user_info_kv": "/data/data/com.xingin.xhs/files/mmkv/login_user_info_kv",
            "msgDB": "/data/data/com.xingin.xhs/databases/msgDB",
            "hedwig.db": "/data/data/com.xingin.xhs/databases/hedwig.db",
            "react_resource_config.xml.bak": "/data/data/com.xingin.xhs/shared_prefs/react_resource_config.xml.bak",
        }

    @classmethod
    def _default_fast_safe_restore_paths(cls) -> dict[str, str]:
        return {
            **cls._default_key_account_paths(),
            "profile": "/data/data/com.xingin.xhs/files/mmkv/profile",
            "change_account": "/data/data/com.xingin.xhs/files/mmkv/change_account",
            "home_profile": "/data/data/com.xingin.xhs/files/mmkv/home_profile",
            "im_kv": "/data/data/com.xingin.xhs/files/mmkv/im_kv",
            "msgDB-wal": "/data/data/com.xingin.xhs/databases/msgDB-wal",
            "msgDB-shm": "/data/data/com.xingin.xhs/databases/msgDB-shm",
            "hedwig.db-wal": "/data/data/com.xingin.xhs/databases/hedwig.db-wal",
            "hedwig.db-shm": "/data/data/com.xingin.xhs/databases/hedwig.db-shm",
        }

    @classmethod
    def _verify_restored_payload_fast(
        cls,
        client: Any,
        local_manifest: dict[str, Any],
        *,
        private_root: Optional[str],
        external_root: Optional[str],
    ) -> dict[str, Any]:
        if not private_root and not external_root:
            raise RuntimeError("恢复完成后未检测到小红书数据目录")

        selected_remote_paths = {
            str(path or "").strip()
            for path in (local_manifest.get("selected_remote_paths") or [])
            if str(path or "").strip()
        }
        critical_paths = {
            name: path
            for name, path in cls._default_fast_safe_restore_paths().items()
            if not selected_remote_paths or path in selected_remote_paths
        }
        missing_paths = [
            path
            for path in critical_paths.values()
            if not cls._path_exists(client, path)
        ]
        if missing_paths:
            raise RuntimeError(
                "恢复关键文件缺失: "
                + ", ".join(missing_paths[:8])
                + (" ..." if len(missing_paths) > 8 else "")
            )
        return {
            "mode": "state.fast_safe",
            "critical_path_count": len(critical_paths),
            "verified_file_count": len(critical_paths),
            "missing_paths": [],
            "verified_paths": critical_paths,
        }

    @classmethod
    def _verify_key_account_files(cls, client: Any) -> dict[str, bool]:
        return {
            name: cls._path_exists(client, path)
            for name, path in cls._default_key_account_paths().items()
        }

    @classmethod
    def _count_remote_files(cls, client: Any, root_path: Optional[str]) -> int:
        root = str(root_path or "").strip()
        if not root:
            return 0
        try:
            output = cls._shell(client, f"find {cls._quote(root)} -type f 2>/dev/null | wc -l || true")
        except Exception:
            return 0
        text = str(output or "").strip().splitlines()
        raw = text[-1].strip() if text else ""
        return int(raw) if raw.isdigit() else 0

    @classmethod
    def _upload_archive(
        cls,
        client: Any,
        local_path: Path,
        remote_path: str,
        *,
        adb_endpoint: Optional[str] = None,
    ) -> dict[str, Any]:
        local_path = Path(local_path).expanduser().resolve()
        if not local_path.exists():
            raise FileNotFoundError(f"归档文件不存在: {local_path}")

        errors: list[str] = []
        remote_dir = str(Path(remote_path).parent).replace("\\", "/")
        requested_remote_path = str(remote_path or "").strip()
        archive_suffix = "".join(local_path.suffixes) or ".tar.gz"
        safe_remote_name = build_ascii_remote_archive_name(
            local_path.name,
            default_stem="xhs-archive",
        )
        upload_remote_path = f"{remote_dir.rstrip('/')}/{safe_remote_name}"
        expected_size = int(local_path.stat().st_size)
        try:
            cls._shell(client, f"mkdir -p {cls._quote(remote_dir)}")
        except Exception as exc:  # noqa: BLE001
            errors.append(f"mkdir 远端目录失败: {exc}")

        upload_method = getattr(client, "upload_file", None)
        if callable(upload_method):
            try:
                result = upload_method(str(local_path), upload_remote_path)
                validated_result = cls._validate_action_payload(result, "上传归档")
                uploaded_file = cls._resolve_uploaded_remote_path(
                    client,
                    upload_remote_path,
                    expected_size=expected_size,
                )
                if not uploaded_file:
                    raise RuntimeError(
                        f"client.upload_file 后远端文件校验失败: requested={upload_remote_path} expected={expected_size}"
                    )
                return {
                    "method": "client.upload_file",
                    "result": validated_result,
                    "requested_remote_path": requested_remote_path,
                    "upload_remote_path": upload_remote_path,
                    "remote_path": uploaded_file.remote_path,
                    "remote_size_bytes": int(uploaded_file.size or 0),
                }
            except Exception as exc:  # noqa: BLE001
                errors.append(f"client.upload_file 失败: {exc}")

        session = getattr(client, "session", None)
        base_url = getattr(client, "base_url", "")
        if session is not None and base_url:
            try:
                with local_path.open("rb") as file_obj:
                    response = session.post(
                        f"{str(base_url).rstrip('/')}/upload",
                        files={"file": file_obj},
                        data={"path": upload_remote_path},
                        timeout=max(getattr(client, "timeout", 30), 30),
                    )
                response.raise_for_status()
                content_type = response.headers.get("content-type", "")
                payload: Any
                if "application/json" in content_type:
                    payload = response.json()
                else:
                    try:
                        payload = response.json()
                    except Exception:
                        payload = {"raw": response.text}
                validated_payload = cls._validate_action_payload(payload, "上传归档")
                uploaded_file = cls._resolve_uploaded_remote_path(
                    client,
                    upload_remote_path,
                    expected_size=expected_size,
                )
                if not uploaded_file:
                    raise RuntimeError(
                        f"POST /upload 后远端文件校验失败: requested={upload_remote_path} expected={expected_size}"
                    )
                return {
                    "method": "http:/upload",
                    "result": validated_payload,
                    "requested_remote_path": requested_remote_path,
                    "upload_remote_path": upload_remote_path,
                    "remote_path": uploaded_file.remote_path,
                    "remote_size_bytes": int(uploaded_file.size or 0),
                }
            except Exception as exc:  # noqa: BLE001
                errors.append(f"POST /upload 失败: {exc}")

        adb_bin = shutil.which("adb")
        if adb_endpoint and adb_bin:
            try:
                adb_ready = cls._wait_adb_endpoint_ready(adb_bin, adb_endpoint)
                logger.info("ADB ready before archive upload: {}", adb_ready)
                push = subprocess.run(
                    [adb_bin, "-s", adb_endpoint, "push", str(local_path), upload_remote_path],
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=max(int(getattr(client, "timeout", 30) or 30), 30),
                    env=cls._adb_environment(),
                )
                if push.returncode != 0:
                    raise RuntimeError(push.stderr.strip() or push.stdout.strip() or "adb push failed")
                uploaded_file = cls._resolve_uploaded_remote_path(
                    client,
                    upload_remote_path,
                    expected_size=expected_size,
                )
                if not uploaded_file:
                    raise RuntimeError(
                        f"adb push 后远端文件校验失败: requested={upload_remote_path} expected={expected_size}"
                    )
                return {
                    "method": "adb push",
                    "result": {
                        "stdout": push.stdout.strip(),
                        "stderr": push.stderr.strip(),
                    },
                    "requested_remote_path": requested_remote_path,
                    "upload_remote_path": upload_remote_path,
                    "remote_path": uploaded_file.remote_path,
                    "remote_size_bytes": int(uploaded_file.size or 0),
                }
            except Exception as exc:  # noqa: BLE001
                errors.append(f"adb push 失败: {exc}")
        elif adb_endpoint:
            errors.append("系统未安装 adb，无法使用 adb push 兜底上传")

        raise RuntimeError("上传小红书归档到云机失败: " + " | ".join(error for error in errors if error))

    @classmethod
    def estimate_xhs_app_backup_size(
        cls,
        runtime: CloudRuntime,
        *,
        profile: str = DEFAULT_BACKUP_PROFILE,
        include_external: bool = DEFAULT_INCLUDE_EXTERNAL,
        stop_app: bool = True,
        restart_app: bool = True,
        timeout_seconds: int = 60,
    ) -> dict[str, Any]:
        started_at_dt = datetime.now()
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = sanitize_label(runtime.cloud_name, default="xhs-cloud")
        artifact_basename = f"{safe_name}-xhs-app-estimate-{timestamp}"
        remote_dir = f"{REMOTE_WORK_ROOT}/{artifact_basename}"
        remote_archive = f"{remote_dir}/{artifact_basename}.tar.gz"

        runtime = cls._wait_runtime_command_ready(runtime, timeout_seconds=min(max(timeout_seconds, 60), 180))
        client = cls._client(runtime, timeout_seconds=timeout_seconds)
        app_was_running = False
        backup_root_cleanup = None
        try:
            cls._ensure_root_permission(client)
            plan = cls._plan_backup(client, profile=profile, include_external=include_external)

            app_was_running = cls._is_package_running(client)
            if stop_app:
                cls._stop_package(client)
                cls._shell(client, "sync >/dev/null 2>&1 || true")

            plan = cls._refresh_backup_plan_before_archive(client, plan)
            cls._build_remote_archive(client, plan=plan, remote_dir=remote_dir, remote_archive=remote_archive)
            archive_size_bytes = cls._remote_file_size(client, remote_archive) or 0

            finished_at_dt = datetime.now()
            return {
                "status": "success",
                "type": "xhs_app_backup_size_estimate",
                "profile": plan.get("profile"),
                "scope_summary": plan.get("scope_summary"),
                "cloud_name": runtime.cloud_name,
                "host_ip": runtime.host_ip,
                "api_port": runtime.api_port,
                "adb_port": runtime.adb_port,
                "api_version": runtime.api_version,
                "private_root": plan.get("private_root"),
                "external_root": plan.get("external_root"),
                "include_external": bool(include_external and plan.get("external_root")),
                "selected_file_count": int(plan.get("selected_file_count") or 0),
                "private_size_bytes": int(plan.get("private_size_bytes") or 0),
                "external_size_bytes": int(plan.get("external_size_bytes") or 0),
                "total_raw_size_bytes": int(plan.get("raw_size_bytes") or 0),
                "estimated_archive_size_bytes": archive_size_bytes,
                "estimated_archive_size_human": cls._format_bytes(archive_size_bytes),
                "compression_ratio": round((archive_size_bytes / int(plan.get("raw_size_bytes") or 0)), 4) if int(plan.get("raw_size_bytes") or 0) else None,
                "app_was_running": app_was_running,
                "stopped_before_estimate": bool(stop_app),
                "started_at": started_at_dt.isoformat(timespec="seconds"),
                "finished_at": finished_at_dt.isoformat(timespec="seconds"),
                "duration_seconds": round((finished_at_dt - started_at_dt).total_seconds(), 3),
                "estimated_at": finished_at_dt.isoformat(timespec="seconds"),
            }
        finally:
            try:
                cls._shell(client, f"rm -rf {cls._quote(remote_dir)} >/dev/null 2>&1 || true")
            except Exception:
                pass
            if restart_app and app_was_running:
                try:
                    cls._start_package(client)
                except Exception:
                    pass
            try:
                cls._set_root_permission(client, False)
            except Exception:
                pass
            try:
                client.close()
            except Exception:
                pass

    @classmethod
    def backup_xhs_app_data(
        cls,
        runtime: CloudRuntime,
        *,
        output_dir: Optional[Path] = None,
        profile: str = DEFAULT_BACKUP_PROFILE,
        include_external: bool = DEFAULT_INCLUDE_EXTERNAL,
        stop_app: bool = True,
        restart_app: bool = True,
        strict_clone: bool = False,
        timeout_seconds: int = 60,
    ) -> dict[str, Any]:
        started_at_dt = datetime.now()
        output_root = Path(output_dir or DEFAULT_OUTPUT_ROOT).expanduser()
        output_root.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        artifact_basename = cls._build_backup_artifact_basename(runtime.cloud_name, timestamp)
        local_archive = output_root / f"{artifact_basename}.tar.gz"
        local_manifest = output_root / f"{artifact_basename}.manifest.json"
        remote_dir = f"{REMOTE_WORK_ROOT}/{artifact_basename}"
        remote_archive = f"{remote_dir}/{artifact_basename}.tar.gz"

        client = cls._client(runtime, timeout_seconds=timeout_seconds)
        app_was_running = False
        backup_root_cleanup = None
        try:
            cls._ensure_root_permission(client)
            plan = cls._plan_backup(client, profile=profile, include_external=include_external)
            myt_device_profile = cls._build_myt_device_profile(runtime)
            live_proxy_profile = cls._capture_live_proxy_profile(client)
            if (
                not dict(myt_device_profile.get("proxy") or {}).get("ip")
                and isinstance(live_proxy_profile.get("proxy"), dict)
                and live_proxy_profile.get("proxy", {}).get("ip")
                and live_proxy_profile.get("proxy", {}).get("port")
            ):
                myt_device_profile["proxy"] = {
                    "ip": live_proxy_profile["proxy"].get("ip"),
                    "port": live_proxy_profile["proxy"].get("port"),
                    "username": live_proxy_profile["proxy"].get("username") or "",
                    "password": live_proxy_profile["proxy"].get("password") or "",
                    "type": int(live_proxy_profile["proxy"].get("type") or 2),
                }
                myt_device_profile["proxy_source"] = "live_runtime_proxy_status"
            try:
                package_dump = cls._shell(client, f"dumpsys package {cls._quote(XHS_PACKAGE)} 2>/dev/null || true")
            except Exception:
                package_dump = None
            package_profile = cls._capture_package_profile(client, package_dump=package_dump)
            environment_profile = cls._capture_environment_profile(client, runtime)
            runtime_permission_state = cls._capture_runtime_permission_state(client, package_dump=package_dump)
            device_info_backup = cls._capture_device_info_backup(client)
            device_overlay = cls._capture_explicit_device_overlay(client)
            strict_clone_readiness = cls._build_strict_clone_readiness(
                myt_device_profile=myt_device_profile,
                environment_profile=environment_profile,
                device_info_backup=device_info_backup,
                device_overlay=device_overlay,
                runtime_permission_state=runtime_permission_state,
                live_proxy_profile=live_proxy_profile,
            )
            if strict_clone and not strict_clone_readiness.get("ready"):
                raise RuntimeError(
                    strict_clone_readiness.get("summary")
                    or "严格同构备份字段不完整，已拒绝继续备份。"
                )

            app_was_running = cls._is_package_running(client)
            snapshot_artifact_basename = f"{artifact_basename}-source-snapshot"
            source_xhs_snapshot = capture_xhs_readonly_snapshot(
                runtime.device_payload,
                artifact_dir=output_root,
                artifact_basename=snapshot_artifact_basename,
                include_databases=False,
                include_external_text=False,
                include_avatars=False,
                scan_namespace="moyunteng_xhs_app_backup_source",
            )
            if not cls._snapshot_has_confident_owner_profile(source_xhs_snapshot):
                source_xhs_snapshot = capture_xhs_readonly_snapshot(
                    runtime.device_payload,
                    artifact_dir=output_root,
                    artifact_basename=snapshot_artifact_basename,
                    include_databases=True,
                    include_external_text=False,
                    include_avatars=False,
                    scan_namespace="moyunteng_xhs_app_backup_source",
                )
            source_runtime_validation = cls._capture_runtime_validation(
                client,
                snapshot=source_xhs_snapshot,
                launch_if_needed=cls._should_launch_for_runtime_validation(
                    source_xhs_snapshot,
                    package_running=app_was_running,
                ),
                package_running_before=app_was_running,
            )
            validation_failure = cls._runtime_validation_failure_reason(
                source_runtime_validation,
                phase="备份前源机校验",
            )
            if validation_failure:
                raise RuntimeError(validation_failure)
            visible_profile_summary: dict[str, Any] = {"status": "skipped", "summary": "当前备份无需额外抓取前台昵称"}
            if cls._snapshot_owner_name_needs_enrichment(source_xhs_snapshot):
                visible_profile_summary = cls._capture_visible_profile_summary(runtime)
            profile_name_compare = cls._compare_profile_name_sources(
                dict(source_xhs_snapshot.get("owner_profile") or {}).get("owner_name"),
                visible_profile_summary.get("nickname"),
            )
            xhs_account_summary = cls._build_snapshot_account_summary(
                source_xhs_snapshot,
                visible_profile_summary=visible_profile_summary,
            )
            final_artifact_basename = cls._build_backup_artifact_basename(
                runtime.cloud_name,
                timestamp,
                xhs_account_summary,
            )
            if final_artifact_basename != artifact_basename:
                artifact_basename = final_artifact_basename
                local_archive = output_root / f"{artifact_basename}.tar.gz"
                local_manifest = output_root / f"{artifact_basename}.manifest.json"
            if source_runtime_validation.get("started_for_validation") and not app_was_running and not stop_app:
                try:
                    cls._stop_package(client)
                except Exception:
                    pass
            if stop_app:
                cls._stop_package(client)
                cls._shell(client, "sync >/dev/null 2>&1 || true")

            plan = cls._refresh_backup_plan_before_archive(client, plan)
            cls._build_remote_archive(client, plan=plan, remote_dir=remote_dir, remote_archive=remote_archive)
            remote_size = cls._remote_file_size(client, remote_archive)
            if not remote_size or int(remote_size) <= 0:
                raise RuntimeError(f"远端归档大小异常: path={remote_archive} size={remote_size}")
            download_result = cls._download_archive(
                client,
                remote_archive,
                local_archive,
                expected_size=int(remote_size),
            )
            selected_file_entries = [
                cls._file_info_to_dict(file_info)
                for file_info in list(plan.get("selected_files") or [])
            ]
            archive_validation = cls._validate_local_archive(
                local_archive,
                profile=str(plan.get("profile") or DEFAULT_BACKUP_PROFILE),
                expected_remote_paths=list(plan.get("selected_remote_paths") or []),
            )

            finished_at_dt = datetime.now()
            result = {
                "status": "success",
                "profile": plan.get("profile"),
                "scope_summary": plan.get("scope_summary"),
                "cloud_name": runtime.cloud_name,
                "host_ip": runtime.host_ip,
                "api_port": runtime.api_port,
                "adb_port": runtime.adb_port,
                "api_version": runtime.api_version,
                "private_root": plan.get("private_root"),
                "external_root": plan.get("external_root"),
                "include_external": bool(include_external and plan.get("external_root")),
                "selected_file_count": int(plan.get("selected_file_count") or 0),
                "selected_remote_paths": list(plan.get("selected_remote_paths") or []),
                "selected_file_entries": selected_file_entries,
                "myt_device_profile": myt_device_profile,
                "live_proxy_profile": live_proxy_profile,
                "package_profile": package_profile,
                "environment_profile": environment_profile,
                "runtime_permission_state": runtime_permission_state,
                "device_info_backup": device_info_backup,
                "device_overlay": device_overlay,
                "strict_clone_requested": bool(strict_clone),
                "strict_clone_readiness": strict_clone_readiness,
                "xhs_account_summary": xhs_account_summary,
                "source_xhs_snapshot": source_xhs_snapshot,
                "source_runtime_validation": source_runtime_validation,
                "visible_profile_summary": visible_profile_summary,
                "profile_name_compare": profile_name_compare,
                "cutover_guidance": cls._build_cutover_guidance(
                    source_cloud_name=runtime.cloud_name,
                    target_cloud_name=None,
                ),
                "app_was_running": app_was_running,
                "stopped_before_backup": bool(stop_app),
                "archive_local_path": str(local_archive),
                "archive_name": local_archive.name,
                "archive_size_bytes": local_archive.stat().st_size,
                "archive_sha256": download_result.get("sha256") or sha256_file(local_archive),
                "remote_archive_size_bytes": remote_size,
                "download": download_result,
                "archive_validation": archive_validation,
                "started_at": started_at_dt.isoformat(timespec="seconds"),
                "finished_at": finished_at_dt.isoformat(timespec="seconds"),
                "duration_seconds": round((finished_at_dt - started_at_dt).total_seconds(), 3),
                "created_at": finished_at_dt.isoformat(timespec="seconds"),
                "type": "xhs_app_backup",
            }
            if xhs_account_summary.get("owner_name"):
                result["owner_name"] = xhs_account_summary.get("owner_name")
            if xhs_account_summary.get("owner_red_id"):
                result["owner_red_id"] = xhs_account_summary.get("owner_red_id")
            if xhs_account_summary.get("owner_user_id"):
                result["owner_user_id"] = xhs_account_summary.get("owner_user_id")
            if xhs_account_summary.get("display_name"):
                result["account_display"] = xhs_account_summary.get("display_name")
            backup_warnings: list[str] = []
            if source_xhs_snapshot.get("status") in {"warning", "failed", "skipped"}:
                backup_warnings.extend(list(source_xhs_snapshot.get("warnings") or []))
            if source_runtime_validation.get("status") in {"server_error", "network_error", "unknown"}:
                backup_warnings.append(str(source_runtime_validation.get("summary") or "备份前活体校验存在告警"))
            if str(profile_name_compare.get("status") or "") == "mismatch":
                backup_warnings.append(str(profile_name_compare.get("summary") or "备份昵称与前台昵称不一致"))
            if strict_clone_readiness.get("warnings"):
                backup_warnings.extend(list(strict_clone_readiness.get("warnings") or []))
            if strict_clone and not strict_clone_readiness.get("ready"):
                backup_warnings.append(strict_clone_readiness.get("summary") or "严格同构备份字段不完整")
            if plan.get("skipped_volatile_paths"):
                backup_warnings.append(
                    "备份前跳过易变运行态文件: "
                    + ", ".join(list(plan.get("skipped_volatile_paths") or [])[:6])
                    + (" ..." if len(list(plan.get("skipped_volatile_paths") or [])) > 6 else "")
                )
            if archive_validation.get("tolerated_missing_entries"):
                backup_warnings.append(
                    "归档校验已容忍易变运行态文件缺失: "
                    + ", ".join(list(archive_validation.get("tolerated_missing_entries") or [])[:6])
                    + (" ..." if len(list(archive_validation.get("tolerated_missing_entries") or [])) > 6 else "")
                )
            if backup_warnings:
                result["warnings"] = backup_warnings
            backup_root_cleanup = cls._set_root_permission(client, False)
            result["post_backup_root_cleanup"] = backup_root_cleanup
            result["manifest_local_path"] = str(local_manifest)
            local_manifest.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            return result
        finally:
            try:
                cls._shell(client, f"rm -rf {cls._quote(remote_dir)} >/dev/null 2>&1 || true")
            except Exception:
                pass
            if restart_app and app_was_running:
                try:
                    cls._start_package(client)
                except Exception:
                    pass
            if backup_root_cleanup is None:
                try:
                    cls._set_root_permission(client, False)
                except Exception:
                    pass
            try:
                client.close()
            except Exception:
                pass

    @classmethod
    def restore_xhs_app_data(
        cls,
        runtime: CloudRuntime,
        archive_path: Path,
        *,
        stop_app: bool = True,
        restart_app: bool = True,
        clear_existing: Optional[bool] = None,
        apply_host_model: bool = False,
        allow_identity_mismatch: bool = False,
        proxy_override: Optional[dict[str, Any]] = None,
        proxy_target_regions: Optional[list[str]] = None,
        proxy_target_cities: Optional[list[str]] = None,
        trust_proxy_override: bool = False,
        strict_clone: bool = True,
        timeout_seconds: int = 120,
        restore_mode: str = "fast-safe",
    ) -> dict[str, Any]:
        started_at_dt = datetime.now()
        archive_path = Path(archive_path).expanduser().resolve()
        if not archive_path.exists():
            raise FileNotFoundError(f"归档文件不存在: {archive_path}")

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        safe_name = sanitize_label(runtime.cloud_name, default="xhs-cloud")
        remote_dir = f"{REMOTE_WORK_ROOT}/{safe_name}-restore-{timestamp}"
        remote_archive = f"{remote_dir}/{archive_path.name}"
        uploaded_remote_archive = remote_archive
        adb_endpoint = f"{runtime.host_ip}:{runtime.adb_port}" if runtime.host_ip and runtime.adb_port else None

        client = cls._client(runtime, timeout_seconds=timeout_seconds)
        app_was_running = False
        try:
            cls._ensure_root_permission(client)
            local_manifest = cls._load_local_archive_manifest(archive_path)
            dedicated_restore_target = cls._is_dedicated_register_backup_cloud(runtime.cloud_name)
            requested_restore_mode = str(restore_mode or "standard").strip().lower()
            if requested_restore_mode not in {"standard", "minimal", "auto", "fast-safe"}:
                raise ValueError(f"不支持的 restore_mode: {restore_mode}")
            resolved_restore_mode = requested_restore_mode
            effective_strict_clone = bool(strict_clone)
            strict_clone_auto_promoted = False
            if dedicated_restore_target and not effective_strict_clone:
                effective_strict_clone = True
                strict_clone_auto_promoted = True
            if resolved_restore_mode == "auto":
                resolved_restore_mode = "fast-safe" if cls._prefer_fast_post_restore_validation(runtime) else "standard"
            if dedicated_restore_target and resolved_restore_mode == "standard":
                resolved_restore_mode = "fast-safe"
            if effective_strict_clone and resolved_restore_mode == "minimal":
                resolved_restore_mode = "standard"
            dedicated_fast_path = bool(dedicated_restore_target and resolved_restore_mode == "fast-safe")
            archive_profile = str(local_manifest.get("profile") or DEFAULT_BACKUP_PROFILE).lower()
            strict_clone_readiness = cls._build_strict_clone_readiness(
                myt_device_profile=local_manifest.get("myt_device_profile") or {},
                environment_profile=local_manifest.get("environment_profile") or {},
                device_info_backup=local_manifest.get("device_info_backup") or {},
                device_overlay=local_manifest.get("device_overlay") or {},
                runtime_permission_state=local_manifest.get("runtime_permission_state") or {},
                live_proxy_profile=local_manifest.get("live_proxy_profile") or {},
            )
            if effective_strict_clone and not strict_clone_readiness.get("ready"):
                raise RuntimeError(
                    strict_clone_readiness.get("summary")
                    or "当前备份缺少严格同构恢复所需字段，已拒绝恢复。"
                )
            selected_remote_paths = [
                str(path or "").strip()
                for path in (local_manifest.get("selected_remote_paths") or [])
                if str(path or "").strip()
            ]
            has_external_payload = bool(
                local_manifest.get("include_external")
                or any(
                    any(path.startswith(root.rstrip("/")) for root in EXTERNAL_ROOT_CANDIDATES)
                    for path in selected_remote_paths
                )
            )
            archive_validation = cls._validate_local_archive(
                archive_path,
                profile=archive_profile,
                expected_remote_paths=selected_remote_paths,
            )
            pre_restore_identity_guard = cls._build_identity_guard(
                source_account_id=cls._extract_snapshot_owner_red_id(
                    dict(local_manifest.get("source_xhs_snapshot") or {})
                ),
                source_cloud_name=str((local_manifest.get("myt_device_profile") or {}).get("cloud_name") or ""),
                target_cloud_name=runtime.cloud_name,
                allow_identity_mismatch=bool(allow_identity_mismatch),
                phase="恢复前账号校验",
            )
            if pre_restore_identity_guard.get("blocked"):
                raise RuntimeError(pre_restore_identity_guard.get("summary") or "恢复前账号校验失败")
            if clear_existing is None:
                effective_clear_existing = True if dedicated_restore_target else archive_profile == "full"
            else:
                effective_clear_existing = bool(clear_existing)
            package_preflight = cls._package_preflight(client)
            if not package_preflight.get("installed"):
                raise RuntimeError("目标云机未安装小红书，不能直接恢复应用数据")
            if not package_preflight.get("apk_path_exists"):
                raise RuntimeError(
                    f"目标云机的小红书安装层异常，APK 路径不可见: {package_preflight.get('apk_path') or 'unknown'}"
                )
            target_package_profile = cls._capture_package_profile(client)
            package_profile_check = cls._compare_package_profiles(
                local_manifest.get("package_profile") or {},
                target_package_profile,
            )
            if package_profile_check.get("mismatches"):
                raise RuntimeError(
                    "目标云机的小红书版本与备份源不一致，已中止恢复: "
                    + json.dumps(package_profile_check.get("mismatches") or {}, ensure_ascii=False)
                )
            target_environment_profile = cls._capture_environment_profile(client, runtime)
            environment_profile_check = cls._compare_environment_profiles(
                local_manifest.get("environment_profile") or {},
                target_environment_profile,
            )
            if environment_profile_check.get("blocking_mismatches"):
                raise RuntimeError(
                    "目标云机环境与备份源差异过大，已中止恢复: "
                    + json.dumps(environment_profile_check.get("blocking_mismatches") or {}, ensure_ascii=False)
                )
            app_was_running = cls._is_package_running(client)
            if stop_app:
                cls._stop_package(client)
                cls._shell(client, "sync >/dev/null 2>&1 || true")

            proxy_restore_plan = cls._resolve_restore_proxy_plan(
                local_manifest,
                runtime=runtime,
                client=client,
                explicit_proxy_override=proxy_override,
                proxy_target_regions=proxy_target_regions,
                proxy_target_cities=proxy_target_cities,
                trust_explicit_proxy_override=bool(trust_proxy_override),
            )
            if proxy_restore_plan.get("status") == "failed":
                raise RuntimeError(
                    "原代理不可用，且未能自动切到同省新代理，已中止恢复: "
                    + json.dumps(proxy_restore_plan, ensure_ascii=False)
                )
            effective_proxy_override = dict(proxy_restore_plan.get("selected_proxy") or {})

            host_profile = local_manifest.get("myt_device_profile") or {}
            pre_restore_host_profile_apply = cls._apply_host_side_device_profile(
                runtime,
                host_profile,
                client=client,
                apply_model=bool(apply_host_model or effective_strict_clone or dedicated_restore_target),
                apply_proxy=False,
                proxy_override=effective_proxy_override,
            )
            runtime_rebound = {
                "refreshed": False,
                "reason": "not_needed",
            }
            if pre_restore_host_profile_apply.get("model"):
                with contextlib.suppress(Exception):
                    client.close()
                runtime = cls._wait_runtime_command_ready(
                    runtime,
                    timeout_seconds=180,
                    interval_seconds=3.0,
                    stable_successes_required=2,
                )
                runtime_rebound = {
                    "refreshed": True,
                    "host_ip": runtime.host_ip,
                    "api_port": runtime.api_port,
                    "adb_port": runtime.adb_port,
                    "api_version": runtime.api_version,
                }
                client = cls._client(runtime, timeout_seconds=timeout_seconds)
                cls._ensure_root_permission(client)
                if stop_app:
                    with contextlib.suppress(Exception):
                        cls._stop_package(client)
                        cls._shell(client, "sync >/dev/null 2>&1 || true")

            pre_restore_overlay_apply = cls._apply_manifest_device_info(
                runtime,
                local_manifest,
                client=client,
                apply_native_device_info=True,
                apply_explicit_overlay=True,
                apply_host_model=False,
                apply_proxy=False,
                proxy_override=effective_proxy_override,
                allow_v3_overlay_without_native_payload=bool(
                    effective_strict_clone
                    or cls._overlay_has_replayable_identifiers(local_manifest.get("device_overlay") or {})
                ),
            )
            pre_restore_device_profile_apply = {
                "applied": bool(pre_restore_host_profile_apply.get("applied"))
                or bool(pre_restore_overlay_apply.get("applied")),
                "runtime_rebound": runtime_rebound,
                "host_side": pre_restore_host_profile_apply,
                "overlay": pre_restore_overlay_apply,
            }
            display_profile_apply = cls._apply_runtime_display_profile(
                client,
                local_manifest.get("environment_profile") or {},
            ) if effective_strict_clone else {
                "applied": False,
                "reason": "strict_clone_disabled",
            }
            post_profile_runtime_refresh = {
                "refreshed": False,
                "reason": "not_needed",
            }
            if pre_restore_device_profile_apply.get("applied") or display_profile_apply.get("applied"):
                runtime, client, post_profile_runtime_refresh = cls._refresh_client_after_runtime_changes(
                    runtime,
                    client,
                    timeout_seconds=timeout_seconds,
                    wait_timeout_seconds=120,
                )
                cls._ensure_root_permission(client)
                if stop_app:
                    with contextlib.suppress(Exception):
                        cls._stop_package(client)
                        cls._shell(client, "sync >/dev/null 2>&1 || true")

            runtime = cls._wait_runtime_command_ready(
                runtime,
                timeout_seconds=120,
                interval_seconds=2.0,
                stable_successes_required=2,
            )
            with contextlib.suppress(Exception):
                client.close()
            client = cls._client(runtime, timeout_seconds=timeout_seconds)
            cls._ensure_root_permission(client)
            if stop_app:
                with contextlib.suppress(Exception):
                    cls._stop_package(client)
                    cls._shell(client, "sync >/dev/null 2>&1 || true")

            upload_adb_endpoint = (
                f"{runtime.host_ip}:{runtime.adb_port}"
                if runtime.host_ip and runtime.adb_port
                else adb_endpoint
            )
            upload_result = cls._upload_archive(
                client,
                archive_path,
                remote_archive,
                adb_endpoint=upload_adb_endpoint,
            )
            uploaded_remote_archive = str(upload_result.get("remote_path") or remote_archive)
            app_uid = cls._resolve_app_uid(client)
            should_reset_external_state = archive_profile != "full" and not has_external_payload

            command_parts = [
                "set -e",
                f"mkdir -p {cls._quote(remote_dir)}",
                "mkdir -p /data/data /data/user/0 /sdcard/Android/data /storage/emulated/0/Android/data",
            ]
            if effective_clear_existing:
                if archive_profile == "full":
                    for path in list(PRIVATE_ROOT_CANDIDATES + EXTERNAL_ROOT_CANDIDATES):
                        command_parts.append(f"rm -rf {cls._quote(path)}")
                else:
                    for path in list(PRIVATE_ROOT_CANDIDATES):
                        command_parts.append(
                            f"[ -d {cls._quote(path)} ] && "
                            f"(cd {cls._quote(path)} && find . -mindepth 1 -maxdepth 1 -exec rm -rf {{}} +) || true"
                        )
                    if has_external_payload:
                        for path in list(EXTERNAL_ROOT_CANDIDATES):
                            command_parts.append(
                                f"[ -d {cls._quote(path)} ] && "
                                f"(cd {cls._quote(path)} && find . -mindepth 1 -maxdepth 1 -exec rm -rf {{}} +) || true"
                            )
            if should_reset_external_state:
                for path in list(EXTERNAL_ROOT_CANDIDATES):
                    command_parts.append(f"rm -rf {cls._quote(path)}")
            if archive_profile == "full":
                command_parts.append(f"tar -xzf {cls._quote(uploaded_remote_archive)} -C /")
            else:
                command_parts.append(f"tar -xzf {cls._quote(uploaded_remote_archive)} -C /")
            if app_uid:
                for path in PRIVATE_ROOT_CANDIDATES:
                    command_parts.append(
                        f"[ -e {cls._quote(path)} ] && chown -R {app_uid}:{app_uid} {cls._quote(path)} || true"
                    )
            for path in PRIVATE_ROOT_CANDIDATES:
                command_parts.append(f"restorecon -FR {cls._quote(path)} >/dev/null 2>&1 || true")
            command_parts.append("sync >/dev/null 2>&1 || true")
            cls._shell(client, "; ".join(command_parts))

            fast_post_restore_validation = cls._prefer_fast_post_restore_validation(runtime)
            if fast_post_restore_validation or not restart_app:
                try:
                    current_timeout = getattr(client, "timeout", None)
                    client.timeout = min(float(current_timeout or 5), 5.0)
                except Exception:
                    pass

            restored_private_root = cls._resolve_private_root(client)
            restored_external_root = cls._resolve_external_root(
                client,
                include_external=bool(local_manifest.get("include_external")),
            )
            if not restored_private_root and not restored_external_root:
                # 解压私有数据后，部分 v3 云机会短暂重启设备接口。旧 client
                # 此时只会得到 connection refused，不能据此判定号档没有恢复。
                # 固定等待同一坑位恢复并重建连接，再做一次目录校验。
                runtime = cls._wait_runtime_command_ready(
                    runtime,
                    timeout_seconds=120,
                    interval_seconds=2.0,
                    stable_successes_required=2,
                )
                with contextlib.suppress(Exception):
                    client.close()
                client = cls._client(runtime, timeout_seconds=timeout_seconds)
                cls._ensure_root_permission(client)
                restored_private_root = cls._resolve_private_root(client)
                restored_external_root = cls._resolve_external_root(
                    client,
                    include_external=bool(local_manifest.get("include_external")),
                )
                if not restored_private_root and not restored_external_root:
                    raise RuntimeError("恢复完成且设备接口已稳定，但仍未检测到小红书数据目录")

            if resolved_restore_mode == "fast-safe":
                restore_verification = cls._verify_restored_payload_fast(
                    client,
                    local_manifest,
                    private_root=restored_private_root,
                    external_root=restored_external_root,
                )
            else:
                restore_verification = cls._verify_restored_payload(
                    client,
                    local_manifest,
                    profile=archive_profile,
                    private_root=restored_private_root,
                    external_root=restored_external_root,
                    strict_sizes=resolved_restore_mode != "minimal",
                )

            quick_verify = {
                "key_files": cls._verify_key_account_files(client),
                "private_file_count": cls._count_remote_files(client, restored_private_root),
                "external_file_count": cls._count_remote_files(client, restored_external_root),
            }
            xhs_runtime_stealth_profile = cls._apply_xhs_runtime_stealth_profile(client)

            if resolved_restore_mode == "minimal":
                post_restore_device_profile_apply = {
                    "skipped": True,
                    "reason": "minimal_restore_mode",
                }
                runtime_permission_restore = cls._apply_runtime_permission_state(
                    client,
                    local_manifest.get("runtime_permission_state") or {},
                )
                proxy_runtime_status = {
                    "supported": False,
                    "ready": None,
                    "reason": "minimal_restore_mode",
                }
                post_restore_app_running = None
                external_storage_health: dict[str, Any] = {
                    "status": "skipped",
                    "summary": "minimal restore 模式下未做外置目录深度检查",
                }
                external_storage_repair = None
                if restart_app:
                    cls._clear_logcat(client)
                    cls._start_package(client)
                    post_restore_app_running = cls._wait_package_running(client, timeout_seconds=6)
                    if post_restore_app_running and should_reset_external_state:
                        time.sleep(2)
                        external_storage_health = cls._capture_external_storage_health(client)
                restored_xhs_snapshot = {
                    "status": "skipped",
                    "owner_profile": {},
                    "warnings": ["minimal restore 模式下已跳过恢复后深度只读快照。"],
                }
                snapshot_comparison = {
                    "status": "skipped",
                    "matched_fields": [],
                    "warnings": ["minimal restore 模式下已跳过恢复后深度快照比对。"],
                    "summary": "已跳过恢复后深度快照比对",
                }
                post_restore_runtime_validation = {
                    "status": "skipped",
                    "summary": "minimal restore 模式下已跳过活体验收，请单独执行 verify。",
                }

                finished_at_dt = datetime.now()
                result = {
                    "status": "success",
                    "cloud_name": runtime.cloud_name,
                    "host_ip": runtime.host_ip,
                    "api_port": runtime.api_port,
                    "adb_port": runtime.adb_port,
                    "api_version": runtime.api_version,
                    "profile": archive_profile,
                    "archive_local_path": str(archive_path),
                    "archive_name": archive_path.name,
                    "archive_size_bytes": archive_path.stat().st_size,
                    "archive_sha256": sha256_file(archive_path),
                    "clear_existing": bool(effective_clear_existing),
                    "app_was_running": app_was_running,
                    "stopped_before_restore": bool(stop_app),
                    "restart_app": bool(restart_app),
                    "apply_host_model": bool(apply_host_model or effective_strict_clone or dedicated_restore_target),
                    "strict_clone_requested": bool(strict_clone),
                    "strict_clone_effective": bool(effective_strict_clone),
                    "strict_clone_auto_promoted": bool(strict_clone_auto_promoted),
                    "dedicated_restore_target": bool(dedicated_restore_target),
                    "strict_clone_readiness": strict_clone_readiness,
                    "restore_mode_requested": requested_restore_mode,
                    "restore_mode_resolved": resolved_restore_mode,
                    "package_preflight": package_preflight,
                    "package_profile_check": package_profile_check,
                    "target_environment_profile": target_environment_profile,
                    "environment_profile_check": environment_profile_check,
                    "archive_validation": archive_validation,
                    "identity_guard": pre_restore_identity_guard,
                    "upload": upload_result,
                    "restored_private_root": restored_private_root,
                    "restored_external_root": restored_external_root,
                    "detected_app_uid": app_uid,
                    "selected_file_count": int(local_manifest.get("selected_file_count") or 0),
                    "restore_verification": restore_verification,
                    "quick_verify": quick_verify,
                    "restored_xhs_snapshot": restored_xhs_snapshot,
                    "snapshot_comparison": snapshot_comparison,
                    "post_restore_identity_guard": cls._build_identity_guard(
                        source_account_id=None,
                        source_cloud_name=str((local_manifest.get("myt_device_profile") or {}).get("cloud_name") or ""),
                        target_cloud_name=runtime.cloud_name,
                        allow_identity_mismatch=bool(allow_identity_mismatch),
                        phase="恢复后账号校验",
                    ),
                    "pre_restore_device_profile_apply": pre_restore_device_profile_apply,
                    "display_profile_apply": display_profile_apply,
                    "post_restore_device_profile_apply": post_restore_device_profile_apply,
                    "runtime_permission_restore": runtime_permission_restore,
                    "xhs_runtime_stealth_profile": xhs_runtime_stealth_profile,
                    "proxy_override": dict(effective_proxy_override or {}) or None,
                    "proxy_restore_plan": proxy_restore_plan,
                    "proxy_runtime_status": proxy_runtime_status,
                    "post_restore_app_running": post_restore_app_running,
                    "external_storage_health": external_storage_health,
                    "external_storage_repair": external_storage_repair,
                    "post_restore_runtime_validation": post_restore_runtime_validation,
                    "strict_clone_compare": {
                        "exact_match": None,
                        "blocking_mismatches": {},
                        "warnings": {},
                        "summary": "minimal restore 模式下已跳过严格同构比对。",
                    },
                    "cutover_guidance": cls._build_cutover_guidance(
                        source_cloud_name=str((local_manifest.get("myt_device_profile") or {}).get("cloud_name") or ""),
                        target_cloud_name=runtime.cloud_name,
                    ),
                    "started_at": started_at_dt.isoformat(timespec="seconds"),
                    "finished_at": finished_at_dt.isoformat(timespec="seconds"),
                    "duration_seconds": round((finished_at_dt - started_at_dt).total_seconds(), 3),
                    "restored_at": finished_at_dt.isoformat(timespec="seconds"),
                    "type": "xhs_app_restore",
                }
                warnings: list[str] = []
                if not all(bool(value) for value in quick_verify.get("key_files", {}).values()):
                    warnings.append("恢复后关键账号文件仍有缺失，请执行 verify --verify-mode full 进一步确认。")
                if restart_app and post_restore_app_running is False:
                    warnings.append("恢复后轻量拉起小红书失败，请执行 verify --verify-mode full 进一步排查。")
                if warnings:
                    result["warnings"] = warnings
                if external_storage_health.get("status") == "failed":
                    raise RuntimeError(external_storage_health.get("summary") or "恢复后小红书外置目录健康检查失败")
                return result

            if fast_post_restore_validation and not restart_app and not effective_strict_clone:
                post_restore_device_profile_apply = {
                    "skipped": True,
                    "reason": "fast_restore_no_restart",
                }
                runtime_permission_restore = {
                    "applied": False,
                    "requested_grants": [],
                    "confirmed_grants": [],
                    "missing_grants": [],
                    "command_errors": [],
                    "verification": {"skipped": True, "reason": "fast_restore_no_restart"},
                }
            else:
                post_restore_device_profile_apply = cls._apply_manifest_device_info(
                    runtime,
                    local_manifest,
                    client=client,
                    apply_native_device_info=False,
                    apply_explicit_overlay=False,
                    apply_host_model=False,
                    apply_proxy=True,
                    proxy_override=effective_proxy_override,
                )
                runtime_permission_restore = cls._apply_runtime_permission_state(
                    client,
                    local_manifest.get("runtime_permission_state") or {},
                )

            proxy_runtime_status = None
            applied_proxy = bool(
                ((post_restore_device_profile_apply.get("myt_host_profile") or {}).get("proxy"))
            )
            if applied_proxy:
                proxy_runtime_status = cls._wait_proxy_ready(
                    client,
                    timeout_seconds=10 if dedicated_fast_path else 20,
                )

            post_restore_app_running = None
            external_storage_health: dict[str, Any] = {
                "status": "skipped",
                "summary": "恢复后未启动小红书，已跳过外置目录健康检查",
            }
            external_storage_repair = None
            if restart_app:
                if applied_proxy and isinstance(proxy_runtime_status, dict) and proxy_runtime_status.get("ready") is False:
                    post_restore_app_running = False
                else:
                    cls._clear_logcat(client)
                    cls._start_package(client)
                    post_restore_app_running = cls._wait_package_running(
                        client,
                        timeout_seconds=6 if dedicated_fast_path else 10,
                    )
                    if post_restore_app_running:
                        time.sleep(1 if dedicated_fast_path else 3)
                        external_storage_health = cls._capture_external_storage_health(client)
                        if external_storage_health.get("status") == "failed" and should_reset_external_state:
                            external_storage_repair = cls._attempt_external_storage_auto_repair(
                                client,
                                restart_app=True,
                            )
                            external_storage_health = dict(external_storage_repair.get("health") or external_storage_health)
                            post_restore_app_running = bool(
                                external_storage_repair.get("app_running_after_repair")
                            )

            if fast_post_restore_validation or dedicated_fast_path:
                restored_xhs_snapshot = {
                    "status": "skipped",
                    "owner_profile": {},
                    "warnings": [
                        "已跳过恢复后深度只读快照，改用更快的严格字段比对与关键文件校验。"
                    ],
                }
                snapshot_comparison = {
                    "status": "skipped",
                    "matched_fields": [],
                    "warnings": ["已跳过恢复后深度快照比对，改用更快的严格字段比对。"],
                    "summary": "已跳过恢复后深度快照比对",
                }
            else:
                restored_xhs_snapshot = capture_xhs_readonly_snapshot(
                    runtime.device_payload,
                    artifact_dir=archive_path.parent,
                    artifact_basename=f"{safe_name}-restored-snapshot-{timestamp}",
                    include_databases=True,
                    include_external_text=False,
                    include_avatars=False,
                    scan_namespace="moyunteng_xhs_app_backup_restored",
                )
                source_xhs_snapshot = local_manifest.get("source_xhs_snapshot") or {}
                snapshot_comparison = compare_xhs_snapshots(source_xhs_snapshot, restored_xhs_snapshot)

            post_restore_runtime_validation: dict[str, Any] = {
                "status": "skipped",
                "summary": "恢复时未拉起小红书，已跳过活体验收",
            }
            if restart_app and post_restore_app_running and (fast_post_restore_validation or dedicated_fast_path):
                post_restore_runtime_validation = {
                    "status": "skipped",
                    "summary": "已跳过深度活体验收，改用更快的关键文件、代理和严格字段比对。",
                }
            elif restart_app and post_restore_app_running:
                post_restore_runtime_validation = cls._capture_runtime_validation(
                    client,
                    snapshot=restored_xhs_snapshot,
                    launch_if_needed=False,
                )

            final_strict_clone_overlay_apply = cls._apply_final_strict_clone_overlay(
                runtime,
                local_manifest,
                client=client,
                enabled=bool(effective_strict_clone),
            )
            if effective_strict_clone:
                strict_clone_compare = cls._build_strict_clone_compare(
                    source_manifest=local_manifest,
                    runtime=runtime,
                    client=client,
                    target_package_profile=target_package_profile,
                    target_runtime_permission_state=dict(
                        (runtime_permission_restore or {}).get("verification") or {}
                    ),
                )
                strict_clone_compare = cls._relax_strict_compare_for_proxy_fallback(
                    strict_clone_compare,
                    proxy_restore_plan,
                )
                strict_clone_compare = cls._relax_strict_compare_for_target_runtime_rebind(
                    strict_clone_compare,
                    proxy_restore_plan,
                    overlay_apply=pre_restore_overlay_apply,
                )
            else:
                strict_clone_compare = {
                    "exact_match": None,
                    "blocking_mismatches": {},
                    "warnings": {},
                    "summary": "strict_clone 未启用，已跳过严格同构比对。",
                }
            serial_locked = dict(
                ((pre_restore_overlay_apply or {}).get("device_overlay") or {}).get("serial_locked") or {}
            )
            if effective_strict_clone and serial_locked:
                blocking = dict(strict_clone_compare.get("blocking_mismatches") or {})
                overlay_blocking = dict(blocking.get("device_overlay") or {})
                if overlay_blocking.get("serial_number"):
                    overlay_warning = {
                        "summary": "当前 V3 环境无法稳定把 serial 完全写回；已把 serial 差异降为告警，其它关键身份字段仍要求对齐。",
                        "requested": serial_locked.get("requested"),
                        "verified": serial_locked.get("verified"),
                        "reason": serial_locked.get("reason"),
                    }
                    overlay_blocking.pop("serial_number", None)
                    warnings_bucket = dict(strict_clone_compare.get("warnings") or {})
                    warnings_bucket["serial_locked"] = overlay_warning
                    strict_clone_compare["warnings"] = warnings_bucket
                    if overlay_blocking:
                        blocking["device_overlay"] = overlay_blocking
                    else:
                        blocking.pop("device_overlay", None)
                    strict_clone_compare["blocking_mismatches"] = blocking
                    strict_clone_compare["exact_match"] = not bool(blocking)

            finished_at_dt = datetime.now()
            result = {
                "status": "success",
                "cloud_name": runtime.cloud_name,
                "host_ip": runtime.host_ip,
                "api_port": runtime.api_port,
                "adb_port": runtime.adb_port,
                "api_version": runtime.api_version,
                "profile": archive_profile,
                "archive_local_path": str(archive_path),
                "archive_name": archive_path.name,
                "archive_size_bytes": archive_path.stat().st_size,
                "archive_sha256": sha256_file(archive_path),
                "clear_existing": bool(effective_clear_existing),
                "app_was_running": app_was_running,
                "stopped_before_restore": bool(stop_app),
                "restart_app": bool(restart_app),
                "apply_host_model": bool(apply_host_model or effective_strict_clone or dedicated_restore_target),
                "strict_clone_requested": bool(strict_clone),
                "strict_clone_effective": bool(effective_strict_clone),
                "strict_clone_auto_promoted": bool(strict_clone_auto_promoted),
                "dedicated_restore_target": bool(dedicated_restore_target),
                "strict_clone_readiness": strict_clone_readiness,
                "restore_mode_requested": requested_restore_mode,
                "restore_mode_resolved": resolved_restore_mode,
                "package_preflight": package_preflight,
                "package_profile_check": package_profile_check,
                "target_environment_profile": target_environment_profile,
                "environment_profile_check": environment_profile_check,
                "archive_validation": archive_validation,
                "identity_guard": pre_restore_identity_guard,
                "upload": upload_result,
                "restored_private_root": restored_private_root,
                "restored_external_root": restored_external_root,
                "detected_app_uid": app_uid,
                "selected_file_count": int(local_manifest.get("selected_file_count") or 0),
                "restore_verification": restore_verification,
                "quick_verify": quick_verify,
                "restored_xhs_snapshot": restored_xhs_snapshot,
                "snapshot_comparison": snapshot_comparison,
                "post_restore_identity_guard": cls._build_identity_guard(
                    source_account_id=cls._extract_snapshot_owner_red_id(restored_xhs_snapshot),
                    source_cloud_name=str((local_manifest.get("myt_device_profile") or {}).get("cloud_name") or ""),
                    target_cloud_name=runtime.cloud_name,
                    allow_identity_mismatch=bool(allow_identity_mismatch),
                    phase="恢复后账号校验",
                ),
                "pre_restore_device_profile_apply": pre_restore_device_profile_apply,
                "display_profile_apply": display_profile_apply,
                "post_profile_runtime_refresh": post_profile_runtime_refresh,
                "post_restore_device_profile_apply": post_restore_device_profile_apply,
                "final_strict_clone_overlay_apply": final_strict_clone_overlay_apply,
                "runtime_permission_restore": runtime_permission_restore,
                "xhs_runtime_stealth_profile": xhs_runtime_stealth_profile,
                "proxy_override": dict(effective_proxy_override or {}) or None,
                    "proxy_restore_plan": proxy_restore_plan,
                "proxy_runtime_status": proxy_runtime_status,
                "post_restore_app_running": post_restore_app_running,
                "external_storage_health": external_storage_health,
                "external_storage_repair": external_storage_repair,
                "post_restore_runtime_validation": post_restore_runtime_validation,
                "strict_clone_compare": strict_clone_compare,
                "cutover_guidance": cls._build_cutover_guidance(
                    source_cloud_name=str((local_manifest.get("myt_device_profile") or {}).get("cloud_name") or ""),
                    target_cloud_name=runtime.cloud_name,
                ),
                "started_at": started_at_dt.isoformat(timespec="seconds"),
                "finished_at": finished_at_dt.isoformat(timespec="seconds"),
                "duration_seconds": round((finished_at_dt - started_at_dt).total_seconds(), 3),
                "restored_at": finished_at_dt.isoformat(timespec="seconds"),
                "type": "xhs_app_restore",
            }
            warnings: list[str] = []
            if applied_proxy and isinstance(proxy_runtime_status, dict) and proxy_runtime_status.get("ready") is False:
                warnings.append("恢复后代理未确认 ready，已跳过自动拉起小红书，避免无代理首启。")
            if restart_app and post_restore_app_running is False:
                warnings.append("恢复后尝试拉起小红书，但进程未稳定存活，请检查目标云机安装层是否健康")
            if runtime_permission_restore.get("missing_grants"):
                warnings.append(
                    "恢复后仍有运行时权限未确认回放: "
                    + ", ".join(list(runtime_permission_restore.get("missing_grants") or [])[:6])
                    + (" ..." if len(list(runtime_permission_restore.get("missing_grants") or [])) > 6 else "")
                )
            if external_storage_health.get("status") == "warning":
                warnings.append(str(external_storage_health.get("summary") or "恢复后外置目录健康状态待确认"))
            if snapshot_comparison.get("status") in {"warning", "skipped"}:
                warnings.extend(list(snapshot_comparison.get("warnings") or []))
            if post_restore_runtime_validation.get("status") in {"server_error", "network_error"}:
                warnings.append(str(post_restore_runtime_validation.get("summary") or "恢复后活体验收存在告警"))
            if environment_profile_check.get("warning_mismatches"):
                warnings.append(
                    "目标云机环境存在非阻断差异: "
                    + json.dumps(environment_profile_check.get("warning_mismatches") or {}, ensure_ascii=False)
                )
            if effective_strict_clone and strict_clone_compare.get("warnings"):
                warnings.append(
                    "严格同构比对仍有可选差异: "
                    + json.dumps(strict_clone_compare.get("warnings") or {}, ensure_ascii=False)
                )
            if warnings:
                result["warnings"] = warnings
            runtime_failure = None
            if restart_app and post_restore_app_running:
                runtime_failure = cls._runtime_validation_failure_reason(
                    post_restore_runtime_validation,
                    phase="恢复后活体验收",
                )
            if result.get("post_restore_identity_guard", {}).get("blocked"):
                raise RuntimeError(
                    result["post_restore_identity_guard"].get("summary") or "恢复后账号校验失败"
                )
            if snapshot_comparison.get("status") == "failed":
                raise RuntimeError(snapshot_comparison.get("summary") or "恢复后小红书快照校验失败")
            if external_storage_health.get("status") == "failed":
                raise RuntimeError(external_storage_health.get("summary") or "恢复后小红书外置目录健康检查失败")
            if runtime_failure:
                raise RuntimeError(runtime_failure)
            if effective_strict_clone and not strict_clone_compare.get("exact_match"):
                raise RuntimeError(
                    "严格同构比对失败: "
                    + json.dumps(strict_clone_compare.get("blocking_mismatches") or {}, ensure_ascii=False)
                )
            return result
        finally:
            try:
                cls._shell(client, f"rm -rf {cls._quote(remote_dir)} >/dev/null 2>&1 || true")
            except Exception:
                pass
            try:
                if uploaded_remote_archive and str(uploaded_remote_archive).strip() != str(remote_archive).strip():
                    cls._shell(client, f"rm -f {cls._quote(uploaded_remote_archive)} >/dev/null 2>&1 || true")
            except Exception:
                pass
            try:
                cls._set_root_permission(client, False)
            except Exception:
                pass
            try:
                client.close()
            except Exception:
                pass

    @classmethod
    def verify_xhs_app_restore(
        cls,
        runtime: CloudRuntime,
        archive_path: Optional[Path] = None,
        *,
        verify_mode: str = "quick",
        launch_app: bool = False,
        timeout_seconds: int = 60,
    ) -> dict[str, Any]:
        requested_verify_mode = str(verify_mode or "quick").strip().lower()
        if requested_verify_mode not in {"quick", "full", "strict"}:
            raise ValueError(f"不支持的 verify_mode: {verify_mode}")

        archive_manifest: dict[str, Any] = {}
        archive_path_resolved: Optional[Path] = None
        if archive_path is not None:
            archive_path_resolved = Path(archive_path).expanduser().resolve()
            if not archive_path_resolved.exists():
                raise FileNotFoundError(f"归档文件不存在: {archive_path_resolved}")
            archive_manifest = cls._load_local_archive_manifest(archive_path_resolved)
        if requested_verify_mode == "strict" and not archive_manifest:
            raise ValueError("strict verify 必须提供带 manifest 的备份归档")

        started_at_dt = datetime.now()
        client = cls._client(runtime, timeout_seconds=timeout_seconds)
        try:
            cls._ensure_root_permission(client)
            package_preflight = cls._package_preflight(client)
            if not package_preflight.get("installed"):
                raise RuntimeError("目标云机未安装小红书")
            if not package_preflight.get("apk_path_exists"):
                raise RuntimeError(
                    f"目标云机的小红书安装层异常，APK 路径不可见: {package_preflight.get('apk_path') or 'unknown'}"
                )

            restored_private_root = cls._resolve_private_root(client)
            restored_external_root = cls._resolve_external_root(
                client,
                include_external=bool((archive_manifest or {}).get("include_external")),
            )
            if not restored_private_root and not restored_external_root:
                raise RuntimeError("未检测到小红书数据目录")

            restore_verification = None
            restore_verification_failure = None
            if archive_manifest and requested_verify_mode in {"full", "strict"}:
                try:
                    restore_verification = cls._verify_restored_payload(
                        client,
                        archive_manifest,
                        profile=str(archive_manifest.get("profile") or DEFAULT_BACKUP_PROFILE).lower(),
                        private_root=restored_private_root,
                        external_root=restored_external_root,
                    )
                except Exception as exc:  # noqa: BLE001
                    restore_verification_failure = str(exc)
                    restore_verification = {
                        "status": "failed",
                        "summary": str(exc),
                    }
            elif archive_manifest:
                restore_verification = {
                    "status": "skipped",
                    "summary": "quick verify 已跳过逐文件严格比对；如需严格校验请使用 --verify-mode full。",
                }

            quick_verify = {
                "key_files": cls._verify_key_account_files(client),
                "private_file_count": cls._count_remote_files(client, restored_private_root),
                "external_file_count": cls._count_remote_files(client, restored_external_root),
            }
            post_restore_app_running = None
            if launch_app:
                cls._clear_logcat(client)
                cls._start_package(client)
                post_restore_app_running = cls._wait_package_running(client, timeout_seconds=6)

            external_storage_health: dict[str, Any] = {
                "status": "skipped",
                "summary": "quick verify 模式下已跳过外置目录深度检查",
            }
            restored_xhs_snapshot: dict[str, Any] = {
                "status": "skipped",
                "owner_profile": {},
                "warnings": ["quick verify 模式下已跳过恢复后深度只读快照。"],
            }
            snapshot_comparison: dict[str, Any] = {
                "status": "skipped",
                "matched_fields": [],
                "warnings": ["quick verify 模式下已跳过恢复后深度快照比对。"],
                "summary": "已跳过恢复后深度快照比对",
            }
            runtime_validation: dict[str, Any] = {
                "status": "skipped",
                "summary": "quick verify 模式下已跳过活体验收。",
            }
            strict_clone_compare: dict[str, Any] = {
                "exact_match": None,
                "blocking_mismatches": {},
                "warnings": {},
                "summary": "未启用 strict verify。",
            }

            if requested_verify_mode in {"full", "strict"}:
                if launch_app and post_restore_app_running:
                    time.sleep(2)
                    external_storage_health = cls._capture_external_storage_health(client)
                elif launch_app:
                    external_storage_health = {
                        "status": "warning",
                        "summary": "full verify 请求启动小红书，但进程未稳定存活",
                    }

                if not cls._prefer_fast_post_restore_validation(runtime):
                    restored_xhs_snapshot = capture_xhs_readonly_snapshot(
                        runtime.device_payload,
                        artifact_dir=(archive_path_resolved.parent if archive_path_resolved else DEFAULT_OUTPUT_ROOT),
                        artifact_basename=f"{sanitize_label(runtime.cloud_name, default='xhs-cloud')}-verify-{datetime.now().strftime('%Y%m%d_%H%M%S')}",
                        include_databases=True,
                        include_external_text=False,
                        include_avatars=False,
                        scan_namespace="moyunteng_xhs_app_verify",
                    )
                    source_snapshot = archive_manifest.get("source_xhs_snapshot") or {}
                    snapshot_comparison = compare_xhs_snapshots(source_snapshot, restored_xhs_snapshot)
                else:
                    restored_xhs_snapshot = {
                        "status": "skipped",
                        "owner_profile": {},
                        "warnings": ["公网设备接口模式下 full verify 也跳过深度只读快照。"],
                    }
                    snapshot_comparison = {
                        "status": "skipped",
                        "matched_fields": [],
                        "warnings": ["公网设备接口模式下 full verify 已跳过深度快照比对。"],
                        "summary": "已跳过恢复后深度快照比对",
                    }

                if launch_app and post_restore_app_running:
                    runtime_validation = cls._capture_runtime_validation(
                        client,
                        snapshot=restored_xhs_snapshot,
                        launch_if_needed=False,
                    )
                if archive_manifest:
                    strict_clone_compare = cls._build_strict_clone_compare(
                        source_manifest=archive_manifest,
                        runtime=runtime,
                        client=client,
                    )

            finished_at_dt = datetime.now()
            result = {
                "status": "success",
                "type": "xhs_app_verify",
                "verify_mode": requested_verify_mode,
                "cloud_name": runtime.cloud_name,
                "host_ip": runtime.host_ip,
                "api_port": runtime.api_port,
                "adb_port": runtime.adb_port,
                "api_version": runtime.api_version,
                "archive_local_path": str(archive_path_resolved) if archive_path_resolved else None,
                "package_preflight": package_preflight,
                "restored_private_root": restored_private_root,
                "restored_external_root": restored_external_root,
                "restore_verification": restore_verification,
                "quick_verify": quick_verify,
                "strict_clone_compare": strict_clone_compare,
                "post_restore_app_running": post_restore_app_running,
                "external_storage_health": external_storage_health,
                "restored_xhs_snapshot": restored_xhs_snapshot,
                "snapshot_comparison": snapshot_comparison,
                "runtime_validation": runtime_validation,
                "started_at": started_at_dt.isoformat(timespec="seconds"),
                "finished_at": finished_at_dt.isoformat(timespec="seconds"),
                "duration_seconds": round((finished_at_dt - started_at_dt).total_seconds(), 3),
            }
            warnings: list[str] = []
            if not all(bool(value) for value in quick_verify.get("key_files", {}).values()):
                warnings.append("关键账号文件存在缺失")
            if launch_app and post_restore_app_running is False:
                warnings.append("小红书未能稳定拉起")
            if external_storage_health.get("status") == "warning":
                warnings.append(str(external_storage_health.get("summary") or "外置目录状态待确认"))
            if snapshot_comparison.get("status") == "warning":
                warnings.extend(list(snapshot_comparison.get("warnings") or []))
            if requested_verify_mode == "strict" and strict_clone_compare.get("warnings"):
                warnings.append(
                    "严格同构比对仍有可选差异: "
                    + json.dumps(strict_clone_compare.get("warnings") or {}, ensure_ascii=False)
                )
            runtime_failure = cls._runtime_validation_failure_reason(runtime_validation, phase="verify 活体验收")
            if runtime_failure:
                warnings.append(runtime_failure)
            if warnings:
                result["warnings"] = warnings
            if external_storage_health.get("status") == "failed":
                raise RuntimeError(external_storage_health.get("summary") or "外置目录健康检查失败")
            if restore_verification_failure:
                raise RuntimeError(restore_verification_failure)
            if runtime_failure:
                raise RuntimeError(runtime_failure)
            if requested_verify_mode == "strict" and archive_manifest and not strict_clone_compare.get("exact_match"):
                raise RuntimeError(
                    "严格同构校验失败: "
                    + json.dumps(strict_clone_compare.get("blocking_mismatches") or {}, ensure_ascii=False)
                )
            return result
        finally:
            try:
                cls._set_root_permission(client, False)
            except Exception:
                pass
            try:
                client.close()
            except Exception:
                pass


__all__ = [
    "CloudRuntime",
    "DEFAULT_OUTPUT_ROOT",
    "XHSAppBackupRestoreService",
]
