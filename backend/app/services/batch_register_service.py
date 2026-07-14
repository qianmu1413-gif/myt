"""
批量注册服务
支持真实设备注册链路、细粒度步骤追踪和设备级进度回传。
"""
from __future__ import annotations

import asyncio
import json
import random
import re
import shlex
import time
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.websocket import push_task_progress_update
from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models.device import Device, DeviceStatus
from app.services.cache_service import cache_service
from app.services.device_manager import DeviceManager
from app.services.xhs_cloud_safety import is_registered_cloud
from app.services.benfuip_api import resolve_benfu_cityid
from app.services.xhs_proxy_reuse_guard import XHSProxyReuseGuard
from app.services.xhs_registration_observability import get_registration_flow_steps
from app.services.xhs_registration_pipeline import XHSRegistrationPipeline
from app.services.xhs_registration_runner import normalize_device
from app.services.xhs_slot_proxy_binding_service import XHSSlotProxyBindingService


class BatchRegisterService:
    """批量注册服务。"""

    _ACTIVE_BATCH_TASKS: Dict[str, List[asyncio.Task]] = {}
    _CANCEL_REQUESTED_BATCHES: set[str] = set()
    _RECOVERY_BATCH_TASKS: Dict[str, asyncio.Task] = {}
    _ACTIVE_BATCH_RUNNERS: Dict[str, asyncio.Task] = {}
    _STALE_BATCH_TASK_SECONDS = 300
    _MAX_RESTART_RESUME_COUNT = 3
    _POST_REGISTER_RECOVERY_MIN_PROGRESS = 78
    _PROJECT_ROOT = Path(__file__).resolve().parents[3]
    _DEFAULT_PROXY_TARGET_REGIONS = []
    _DEFAULT_PROXY_CITIES_BY_REGION = {
        '江苏省': ['南京市', '苏州市', '无锡市', '常州市', '南通市'],
        '浙江省': ['杭州市', '宁波市', '温州市', '嘉兴市', '绍兴市'],
        '上海市': ['上海市'],
    }
    _DEFAULT_SLOT_BENFU_IPIDS = {
        1: '3789502',
        2: '3789503',
        3: '3352246',
        4: '3789504',
        5: '3352245',
        8: '3738310',
        9: '3738311',
        10: '3738312',
        11: '3738313',
        12: '3738314',
        13: '3738315',
        14: '3789505',
        15: '3789506',
        16: '3789507',
        17: '3789508',
    }

    def __init__(self, db: AsyncSession):
        self.db = db
        self._task_progress_id_cache: Dict[tuple[str, int], int] = {}
        self._device_progress_cache: Dict[tuple[str, int], int] = {}

    @staticmethod
    def _serialize_datetime(value: Any) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            try:
                return datetime.fromisoformat(text.replace(" ", "T")).isoformat()
            except Exception:
                return text
        if hasattr(value, "isoformat"):
            try:
                return value.isoformat()
            except Exception:
                return str(value)
        return str(value)

    @classmethod
    def _json_default(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, datetime) or hasattr(value, "isoformat"):
            serialized = cls._serialize_datetime(value)
            return serialized if serialized is not None else str(value)
        if hasattr(value, "model_dump"):
            try:
                return value.model_dump()
            except Exception:
                return str(value)
        if hasattr(value, "_asdict"):
            try:
                return value._asdict()
            except Exception:
                return str(value)
        if hasattr(value, "__dict__"):
            try:
                return {
                    key: item
                    for key, item in vars(value).items()
                    if not key.startswith("_")
                }
            except Exception:
                return str(value)
        return str(value)

    @classmethod
    def _dump_json(cls, value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, default=cls._json_default)

    @classmethod
    def _parse_datetime(cls, value: Any) -> Optional[datetime]:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        text = str(value).strip()
        if not text:
            return None
        for candidate in (text, text.replace(" ", "T")):
            try:
                return datetime.fromisoformat(candidate)
            except Exception:
                continue
        return None

    @classmethod
    def _safe_checkpoint_label(cls, value: Any) -> str:
        return re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value or "").strip()).strip("-._") or "xhs-registration"

    @classmethod
    def _checkpoint_path_for_key(cls, key: str, config: Optional[Dict[str, Any]] = None) -> Path:
        config = dict(config or {})
        checkpoint_dir = Path(
            str(config.get("checkpoint_dir") or (cls._PROJECT_ROOT / "run-logs" / "checkpoints"))
        )
        return checkpoint_dir / f"{cls._safe_checkpoint_label(key)}.json"

    @classmethod
    def _load_json_file(cls, path: Path) -> Dict[str, Any]:
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _derive_result_error(result: Dict[str, Any]) -> str:
        error_text = str(result.get('error') or '').strip()
        if error_text:
            return error_text
        registration = dict(result.get('registration') or {})
        returncode = registration.get('returncode')
        if returncode not in (None, ''):
            try:
                normalized_returncode = int(returncode)
            except Exception:
                normalized_returncode = returncode
            if normalized_returncode == -2:
                return '注册脚本被中断（returncode -2，通常表示服务重启、任务取消或子进程被终止）'
            return f'注册脚本异常退出（returncode {normalized_returncode})'
        return '注册失败'

    @staticmethod
    def _is_registered_account_protection_error(error: Any) -> bool:
        text = str(error or '').strip()
        if not text:
            return False
        return (
            '已标记为注册成功账号' in text
            or '禁止复用注册/清理数据' in text
            or '当前云机受保护' in text
            or '系统不会再清理/重置小红书' in text
        )

    @staticmethod
    def _coerce_int(value: Any, default: int, *, minimum: int = 0) -> int:
        try:
            normalized = int(value)
        except (TypeError, ValueError):
            normalized = default
        return max(minimum, normalized)

    @staticmethod
    def _normalize_text_list(value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, (list, tuple, set)):
            items = value
        else:
            items = re.split(r"[\n,，]+", str(value))
        return [str(item).strip() for item in items if str(item).strip()]

    @classmethod
    def _apply_proxy_region_strategy(cls, pipeline_config: Dict[str, Any]) -> None:
        region_pool = cls._normalize_text_list(
            pipeline_config.get('proxy_target_region') or pipeline_config.get('proxy_region')
        )
        provided_city_pool = cls._normalize_text_list(
            pipeline_config.get('proxy_target_city') or pipeline_config.get('proxy_city')
        )
        if not region_pool and not provided_city_pool:
            return

        if not region_pool and provided_city_pool:
            selected_city = random.choice(provided_city_pool) if len(provided_city_pool) > 1 else provided_city_pool[0]
            pipeline_config['proxy_target_city'] = [selected_city]
            pipeline_config['selected_proxy_city'] = selected_city
            pipeline_config['selected_proxy_city_is_explicit'] = True
            pipeline_config['canghaiip_exchange_prefer_keyword'] = selected_city
            if str(pipeline_config.get('proxy_provider') or '').strip().lower() == 'benfuip':
                explicit_random_cityid = pipeline_config.get('benfuip_change_cityid') == 0 and not (region_pool or provided_city_pool)
                benfu_cityid = resolve_benfu_cityid(
                    target_cities=[selected_city],
                    target_regions=[],
                )
                if benfu_cityid and not explicit_random_cityid and not str(pipeline_config.get('benfuip_change_cityid') or '').strip():
                    pipeline_config['benfuip_change_cityid'] = int(benfu_cityid)
                if 'benfuip_live_exchange' not in pipeline_config:
                    pipeline_config['benfuip_live_exchange'] = True
                if 'proxy_region_match_source' not in pipeline_config:
                    pipeline_config['proxy_region_match_source'] = 'provider_preferred'
            return

        selected_region = random.choice(region_pool) if len(region_pool) > 1 else region_pool[0]
        pipeline_config['proxy_target_region'] = [selected_region]
        pipeline_config['selected_proxy_region'] = selected_region
        pipeline_config['canghaiip_exchange_area_name'] = selected_region

        region_city_pool = list(cls._DEFAULT_PROXY_CITIES_BY_REGION.get(selected_region) or [])
        if provided_city_pool:
            matched_region_cities = [city for city in provided_city_pool if not region_city_pool or city in region_city_pool]
            city_pool = matched_region_cities or provided_city_pool
        else:
            city_pool = region_city_pool

        provider_is_benfuip = str(pipeline_config.get('proxy_provider') or '').strip().lower() == 'benfuip'
        use_auto_city_target = bool(city_pool) and not (provider_is_benfuip and not provided_city_pool)

        if use_auto_city_target:
            selected_city = random.choice(city_pool) if len(city_pool) > 1 else city_pool[0]
            pipeline_config['proxy_target_city'] = [selected_city]
            pipeline_config['selected_proxy_city'] = selected_city
            pipeline_config['selected_proxy_city_is_explicit'] = bool(provided_city_pool)
            pipeline_config['canghaiip_exchange_prefer_keyword'] = selected_city
            if 'proxy_city_fallback_to_region' not in pipeline_config:
                pipeline_config['proxy_city_fallback_to_region'] = not bool(provided_city_pool)
        elif provider_is_benfuip and not provided_city_pool:
            pipeline_config['proxy_target_city'] = []
            pipeline_config.pop('selected_proxy_city', None)
            pipeline_config['selected_proxy_city_is_explicit'] = False
            pipeline_config.setdefault('proxy_city_fallback_to_region', True)

        if provider_is_benfuip:
            explicit_random_cityid = pipeline_config.get('benfuip_change_cityid') == 0 and not (region_pool or provided_city_pool)
            benfu_cityid = resolve_benfu_cityid(
                target_cities=cls._normalize_text_list(pipeline_config.get('proxy_target_city') or pipeline_config.get('proxy_city') or []),
                target_regions=cls._normalize_text_list(pipeline_config.get('proxy_target_region') or pipeline_config.get('proxy_region') or []),
            )
            if benfu_cityid and not explicit_random_cityid and not str(pipeline_config.get('benfuip_change_cityid') or '').strip():
                pipeline_config['benfuip_change_cityid'] = int(benfu_cityid)
            if (
                (pipeline_config.get('proxy_target_city') or pipeline_config.get('proxy_target_region'))
                and 'benfuip_live_exchange' not in pipeline_config
            ):
                pipeline_config['benfuip_live_exchange'] = True
            if 'proxy_region_match_source' not in pipeline_config:
                pipeline_config['proxy_region_match_source'] = 'provider_preferred'

    async def _refresh_pipeline_proxy_excludes(
        self,
        pipeline_config: Dict[str, Any],
        *,
        device: Dict[str, Any],
    ) -> None:
        if not bool(pipeline_config.get('assign_proxy_before_register')):
            return
        existing_excludes = [
            str(item).strip()
            for item in (pipeline_config.get('exclude_proxy_ips') or [])
            if str(item).strip()
        ]
        current_cloud_name = str(
            pipeline_config.get('cloud_name')
            or device.get('cloud_name')
            or ''
        ).strip() or None
        refreshed_excludes = await XHSProxyReuseGuard.build_excluded_ips(
            db=self.db,
            current_device_id=device.get('id'),
            current_cloud_name=current_cloud_name,
            base_excludes=existing_excludes,
        )
        pipeline_config['proxy_exclude_historical_used_ips'] = True
        if refreshed_excludes:
            pipeline_config['exclude_proxy_ips'] = refreshed_excludes
        else:
            pipeline_config.pop('exclude_proxy_ips', None)

    @classmethod
    def _default_jshook_command(cls) -> str:
        shell_entry = cls._PROJECT_ROOT / 'jshook'
        if shell_entry.exists():
            return str(shell_entry)
        python_entry = cls._PROJECT_ROOT / 'jshook.py'
        if python_entry.exists():
            return f'python3 {python_entry}'
        return ''

    @classmethod
    def _resolve_command_script_path(cls, command: Any) -> Optional[Path]:
        text = str(command or '').strip()
        if not text:
            return None
        try:
            parts = shlex.split(text)
        except ValueError:
            return None
        if not parts:
            return None
        candidate = parts[0]
        if candidate.endswith('python') or candidate.endswith('python3') or candidate in {'python', 'python3'}:
            if len(parts) < 2:
                return None
            candidate = parts[1]
        path = Path(candidate).expanduser()
        if not path.is_absolute():
            path = cls._PROJECT_ROOT / path
        return path

    @classmethod
    def _resolve_existing_path(cls, value: Any) -> Optional[Path]:
        text = str(value or '').strip()
        if not text:
            return None
        path = Path(text).expanduser()
        if not path.is_absolute():
            path = cls._PROJECT_ROOT / path
        return path

    @classmethod
    def _device_slot_group_key(cls, device_payload: Dict[str, Any]) -> str:
        host_ip = str(
            device_payload.get('host_ip')
            or device_payload.get('device_ip')
            or device_payload.get('ip_address')
            or ''
        ).strip()
        local_target_index = device_payload.get('local_target_index')
        if host_ip and local_target_index not in (None, ''):
            try:
                return f"host-slot:{host_ip}:{int(local_target_index)}"
            except Exception:
                pass
        target_index = device_payload.get('target_index')
        if target_index not in (None, ''):
            try:
                return f"slot:{int(target_index)}"
            except Exception:
                pass
        device_id = device_payload.get('id')
        if device_id not in (None, ''):
            return f"device:{device_id}"
        return f"fallback:{device_payload.get('device_name') or id(device_payload)}"

    @classmethod
    def _ensure_website_backup_slot_parallel(
        cls,
        config: Dict[str, Any],
        device_payloads: List[Dict[str, Any]],
    ) -> None:
        """Website backup registration should run one worker per selected slot."""
        if not bool(config.get('website_backup_slot_register')):
            return

        target_indexes: List[int] = []

        def add_slot(value: Any) -> None:
            try:
                slot = int(value)
            except (TypeError, ValueError):
                return
            if slot >= 1 and slot not in target_indexes:
                target_indexes.append(slot)

        for slot in cls._normalize_target_indexes(config):
            add_slot(slot)
        for account in list(config.get('accounts') or []):
            if isinstance(account, dict):
                add_slot(account.get('target_index'))
        for device_payload in device_payloads:
            add_slot(device_payload.get('target_index') or cls._extract_target_index(device_payload))

        if not target_indexes:
            return

        account_count = len([item for item in list(config.get('accounts') or []) if isinstance(item, dict)])
        device_count = len(device_payloads)
        runnable_count = max(account_count, device_count, len(target_indexes))
        target_parallel = max(1, min(len(target_indexes), runnable_count))
        config['concurrent'] = target_parallel

        fresh_cloud_config = dict(config.get('fresh_cloud') or {})
        fresh_cloud_config['target_indexes'] = target_indexes
        fresh_cloud_config['fresh_cloud_prepare_concurrency'] = target_parallel
        fresh_cloud_config['fresh_cloud_import_concurrency'] = target_parallel
        config['fresh_cloud'] = fresh_cloud_config

    @staticmethod
    def _should_refresh_watchdog_from_event(event: Dict[str, Any]) -> bool:
        event_type = str(event.get('type') or '').strip().lower()
        if event_type == 'stage':
            return True
        if event_type != 'log':
            return False
        message = str(event.get('message') or event.get('title') or '').strip().lower()
        if not message:
            return False
        heartbeat_needles = (
            '验证码',
            'captcha',
            'jshook',
            '接码',
            'sms',
            '手机号',
            '等待',
            '收到',
            '重新发送',
            '准备',
            '启动',
            '代理',
            'proxy',
            '云机',
            'device ready',
            'fresh cloud',
            '资料更新',
            '养号',
            '发文',
        )
        return any(needle in message for needle in heartbeat_needles)

    @classmethod
    def _validate_batch_preflight_config(cls, config: Dict[str, Any]) -> None:
        workflow_mode = cls._workflow_mode(config)
        settings = get_settings()
        jshook_command = str(config.get('jshook_command') or '').strip()
        if not jshook_command:
            fallback_command = cls._default_jshook_command()
            if fallback_command:
                config['jshook_command'] = fallback_command
                jshook_command = fallback_command
        if not jshook_command:
            raise ValueError('验证码自动处理必须提供 jshook_command')
        jshook_script_path = cls._resolve_command_script_path(jshook_command)
        if jshook_script_path is None or not jshook_script_path.exists():
            raise ValueError(f'jshook 脚本不存在: {jshook_script_path or jshook_command}')

        if workflow_mode == 'fresh_cloud':
            fresh_cloud_config = dict(config.get('fresh_cloud') or {})
            template_backup_file = cls._resolve_existing_path(
                config.get('template_backup_file')
                or fresh_cloud_config.get('template_backup_file')
            )
            if template_backup_file is None:
                raise ValueError('fresh cloud 模式必须提供 template_backup_file')
            if not template_backup_file.exists():
                raise ValueError(f'导入备份文件不存在: {template_backup_file}')

        if bool(config.get('assign_proxy_before_register')):
            provider = str(config.get('proxy_provider') or 'benfuip').strip().lower()
            if provider == 'benfuip':
                userid = str(config.get('benfuip_userid') or settings.BENFUIP_USERID or '').strip()
                apikey = str(config.get('benfuip_apikey') or settings.BENFUIP_API_KEY or '').strip()
                if not userid or not apikey:
                    raise ValueError('启用奔富代理前必须提供 benfuip_userid / benfuip_apikey（可放在后台 .env）')

    @classmethod
    def _configured_canghai_order_id_for_slot(
        cls,
        target_index: Optional[int],
        *,
        config: Optional[Dict[str, Any]] = None,
    ) -> Optional[int]:
        binding = XHSSlotProxyBindingService.resolve_slot_order_id_from_local_artifacts(
            target_index,
            config=config,
        )
        if not binding:
            return None
        try:
            return int(binding.get('order_id'))
        except Exception:
            return None

    @classmethod
    def _configured_benfu_ipid_for_slot(
        cls,
        target_index: Optional[int],
        *,
        config: Optional[Dict[str, Any]] = None,
    ) -> Optional[str]:
        if target_index in (None, ''):
            return None
        try:
            target_slot = int(target_index)
        except Exception:
            return None
        candidate_bindings: List[Dict[str, Any]] = []
        if isinstance(config, dict):
            for raw_item in list(config.get('slot_bindings') or []):
                if isinstance(raw_item, dict):
                    candidate_bindings.append(raw_item)
            fresh_cloud = config.get('fresh_cloud')
            if isinstance(fresh_cloud, dict):
                for raw_item in list(fresh_cloud.get('slot_bindings') or []):
                    if isinstance(raw_item, dict):
                        candidate_bindings.append(raw_item)
        for item in candidate_bindings:
            try:
                slot_value = int(item.get('slot'))
            except Exception:
                continue
            if slot_value != target_slot:
                continue
            raw_order_id = item.get('order_id')
            try:
                order_id = int(raw_order_id)
            except Exception:
                order_id = 0
            if order_id <= 0:
                return None
            return str(order_id)
        if isinstance(config, dict) and not bool(config.get('allow_legacy_slot_benfu_ipid_fallback', False)):
            return None
        fallback = cls._DEFAULT_SLOT_BENFU_IPIDS.get(target_slot)
        return str(fallback).strip() if fallback else None

    @staticmethod
    def _format_failure_message(primary: str, detail: Optional[str] = None) -> str:
        primary_text = str(primary or '').strip() or '注册失败'
        detail_text = str(detail or '').strip()
        if detail_text and detail_text != primary_text:
            return f'{primary_text}（原始原因：{detail_text}）'
        return primary_text

    @staticmethod
    def _checkpoint_fragment(value: Any) -> str:
        return re.sub(r'[^A-Za-z0-9_.-]+', '-', str(value or '').strip()).strip('-._')

    @staticmethod
    def _normalize_category_tags(*groups: Any) -> List[str]:
        seen: set[str] = set()
        items: List[str] = []
        for group in groups:
            bucket = []
            if isinstance(group, (list, tuple, set)):
                bucket = list(group)
            elif isinstance(group, str):
                bucket = re.split(r"[\n,，]+", group)
            elif isinstance(group, dict):
                bucket = [
                    group.get("category_label"),
                    *(group.get("custom_categories") or []),
                    *(group.get("category_tags") or []),
                ]
            for item in bucket:
                text = str(item or "").strip()
                key = text.casefold()
                if not text or key in seen:
                    continue
                seen.add(key)
                items.append(text)
        return items

    @classmethod
    def _build_checkpoint_key(
        cls,
        *,
        batch_id: str,
        device: Dict[str, Any],
        account_plan: Optional[Dict[str, Any]],
        workflow_mode: str,
        target_index: Optional[int],
    ) -> str:
        plan = dict(account_plan or {})
        explicit_checkpoint_key = cls._checkpoint_fragment(plan.get('checkpoint_key'))
        if explicit_checkpoint_key:
            return explicit_checkpoint_key

        if workflow_mode != 'fresh_cloud':
            return f"{batch_id}-device-{device.get('id') or device.get('device_name') or 'device'}"

        fragments = [str(batch_id).strip() or 'register']
        if target_index not in (None, ''):
            fragments.append(f"slot-{int(target_index)}")
        plan_key = cls._checkpoint_fragment(plan.get('plan_key'))
        if plan_key:
            fragments.append(plan_key)
        else:
            wave_index = plan.get('wave_index') or device.get('wave_index')
            account_index = plan.get('account_index') or device.get('account_index')
            if wave_index not in (None, ''):
                fragments.append(f"wave-{int(wave_index)}")
            if account_index not in (None, ''):
                fragments.append(f"account-{int(account_index)}")
        if device.get('id') not in (None, ''):
            fragments.append(f"device-{int(device.get('id'))}")
        return '-'.join(fragment for fragment in fragments if fragment)

    @staticmethod
    def _extract_runtime_target(
        *,
        workflow_mode: str,
        device: Dict[str, Any],
        result: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        candidates: List[Any] = []
        if isinstance(result, dict):
            candidates.extend(
                [
                    result.get('device'),
                    (result.get('result') or {}).get('device') if isinstance(result.get('result'), dict) else None,
                ]
            )
        if workflow_mode == 'existing_devices':
            candidates.append(device)
        for candidate in candidates:
            if isinstance(candidate, dict) and candidate:
                try:
                    return normalize_device(candidate)
                except Exception:
                    return dict(candidate)
        return None

    @classmethod
    def _classify_failure(
        cls,
        *,
        error: str,
        stage: Optional[str] = None,
        timed_out: bool = False,
        no_feedback: bool = False,
    ) -> Dict[str, Any]:
        detail = str(error or '').strip() or '注册失败'
        normalized = detail.lower()
        stage_text = str(stage or '').strip() or None

        if no_feedback:
            reason = '流程长时间没有新的步骤反馈，系统已自动中断并准备重置小红书、重启云机后重试'
            return {
                'category': 'no_feedback',
                'retryable': True,
                'reason': reason,
                'detail': detail,
                'stage': stage_text or 'watchdog',
                'reset_app': True,
                'restart_cloud': True,
            }
        if timed_out:
            reason = '单设备流程执行时间过长，系统已自动中断并准备重置小红书、重启云机后重试'
            return {
                'category': 'timeout',
                'retryable': True,
                'reason': reason,
                'detail': detail,
                'stage': stage_text or 'watchdog',
                'reset_app': True,
                'restart_cloud': True,
            }

        if cls._is_registered_account_protection_error(detail):
            return {
                'category': 'protected_registered_account',
                'retryable': False,
                'reason': '该云机已标记为注册成功账号，系统不会再清理/重置小红书，请直接补跑后续链路或改用新云机',
                'detail': detail,
                'stage': stage_text or 'registration_guard',
                'reset_app': False,
                'restart_cloud': False,
            }

        configuration_rules = [
            ('验证码自动处理必须提供 jshook_command', '缺少 jshook 配置，当前批次无法继续'),
            ('未提供', '缺少接码平台 API Key 或关键配置，当前批次无法继续'),
            ('缺少 adb_port', '设备信息缺少 ADB 端口，当前批次无法继续'),
            ('注册脚本不存在', '注册脚本不存在，当前批次无法继续'),
        ]
        for needle, reason in configuration_rules:
            if needle in detail:
                return {
                    'category': 'configuration',
                    'retryable': False,
                    'reason': reason,
                    'detail': detail,
                    'stage': stage_text or 'configuration',
                    'reset_app': False,
                    'restart_cloud': False,
                }
        if 'api key' in normalized and ('未提供' in detail or '鉴权失败' in detail):
            return {
                'category': 'configuration',
                'retryable': False,
                'reason': '接码平台 API Key 无效或未配置，当前批次无法继续',
                'detail': detail,
                'stage': stage_text or 'configuration',
                'reset_app': False,
                'restart_cloud': False,
            }

        external_rules = [
            ('no_numbers_exhausted', '接码平台当前没有可用手机号，系统已停止自动重试，建议稍后补跑'),
            ('暂时无号', '接码平台当前没有可用手机号，系统已停止自动重试，建议稍后补跑'),
            ('接码请求被限流', '接码平台当前被限流，系统已停止自动重试，建议稍后补跑'),
            ('鉴权失败', '接码平台鉴权失败，系统已停止自动重试，请先修正配置'),
        ]
        for needle, reason in external_rules:
            if needle in detail:
                return {
                    'category': 'external_resource',
                    'retryable': False,
                    'reason': reason,
                    'detail': detail,
                    'stage': stage_text or 'external_resource',
                    'reset_app': False,
                    'restart_cloud': False,
                }

        if '订单代理租约占用' in detail or 'proxy order lease busy' in normalized:
            return {
                'category': 'order_lease_busy',
                'retryable': True,
                'reason': '当前代理订单正在被其他计划使用，系统会等待释放后自动重试',
                'detail': detail,
                'stage': stage_text or 'order_lease',
                'reset_app': False,
                'restart_cloud': False,
            }

        proxy_rules = [
            ('代理连续尝试失败', '代理连通性校验未通过，系统已停止自动恢复，避免重复换 IP 消耗配额'),
            ('代理测速全部失败', '当前代理测速校验未通过，系统已停止自动恢复，避免重复换 IP 消耗配额'),
        ]
        for needle, reason in proxy_rules:
            if needle in detail:
                return {
                    'category': 'proxy_validation',
                    'retryable': False,
                    'reason': reason,
                    'detail': detail,
                    'stage': stage_text or 'proxy_validation',
                    'reset_app': False,
                    'restart_cloud': False,
                }

        send_code_blocked_rules = (
            'device_risk_send_code_failed',
            'still_login_page',
            'left_login_page',
        )
        if any(needle in normalized for needle in send_code_blocked_rules):
            return {
                'category': 'send_code_blocked',
                'retryable': True,
                'reason': '获取验证码后仍未进入短信页，本轮按登录页/风控阻断处理，将直接重新准备注册环境后重试，不重启云机',
                'detail': detail,
                'stage': stage_text or 'send_code',
                'reset_app': False,
                'restart_cloud': False,
            }

        recoverable_needles = [
            'sms_not_received_after_send',
            '未进入手机号登录页',
            'device offline',
            '设备未就绪',
            '注册脚本被中断',
            'keyboardinterrupt',
            'traceback',
            'timeout',
            '超时',
            '断点续跑设备未就绪',
            '脚本结束后兜底采集账号失败',
            '网络',
            'proxy',
            'adb',
        ]
        if any(needle in normalized or needle in detail for needle in recoverable_needles):
            return {
                'category': 'environment',
                'retryable': True,
                'reason': '检测到环境/页面状态异常，系统将自动重置小红书并重启云机后重试',
                'detail': detail,
                'stage': stage_text or 'environment',
                'reset_app': True,
                'restart_cloud': True,
            }

        return {
            'category': 'unknown',
            'retryable': True,
            'reason': '检测到未分类异常，系统将先尝试重置小红书并重启云机后重试',
            'detail': detail,
            'stage': stage_text or 'unknown',
            'reset_app': True,
            'restart_cloud': True,
        }

    async def _cancel_pipeline_task(self, task: asyncio.Task) -> None:
        if task.done():
            return
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        except Exception:
            pass

    async def _run_pipeline_with_watchdog(
        self,
        *,
        batch_id: str,
        device_id: int,
        pipeline: XHSRegistrationPipeline,
        pipeline_config: Dict[str, Any],
        workflow_mode: str,
        device: Dict[str, Any],
        feedback_state: Dict[str, Any],
    ) -> Dict[str, Any]:
        attempt_timeout_seconds = self._coerce_int(
            pipeline_config.get('device_attempt_timeout_seconds'),
            35 * 60,
            minimum=10 * 60,
        )
        no_feedback_timeout_seconds = self._coerce_int(
            pipeline_config.get('device_no_feedback_timeout_seconds'),
            7 * 60,
            minimum=3 * 60,
        )
        poll_seconds = float(
            self._coerce_int(
                pipeline_config.get('device_watchdog_poll_seconds'),
                10,
                minimum=5,
            )
        )

        task = asyncio.create_task(
            pipeline.run(
                config=pipeline_config,
                device=None if workflow_mode == 'fresh_cloud' else device,
            )
        )
        started_at = time.monotonic()
        try:
            while True:
                if self._is_cancel_requested(batch_id):
                    await self._cancel_pipeline_task(task)
                    raise asyncio.CancelledError()
                try:
                    return await asyncio.wait_for(asyncio.shield(task), timeout=poll_seconds)
                except asyncio.TimeoutError:
                    now = time.monotonic()
                    last_feedback_at = float(feedback_state.get('last_feedback_at') or started_at)
                    idle_seconds = now - last_feedback_at
                    total_seconds = now - started_at
                    last_message = str(feedback_state.get('last_message') or '').strip()
                    if idle_seconds >= no_feedback_timeout_seconds:
                        await self._cancel_pipeline_task(task)
                        detail = (
                            f"流程已连续 {int(idle_seconds // 60) or 1} 分钟没有新的步骤更新"
                            + (f"（最后反馈：{last_message}）" if last_message else '')
                        )
                        raise RuntimeError(f"no_feedback_timeout::{detail}")
                    if total_seconds >= attempt_timeout_seconds:
                        await self._cancel_pipeline_task(task)
                        detail = (
                            f"单设备流程已运行 {int(total_seconds // 60) or 1} 分钟"
                            + (f"（最后反馈：{last_message}）" if last_message else '')
                        )
                        raise RuntimeError(f"attempt_timeout::{detail}")
        except asyncio.CancelledError:
            if not task.done():
                await self._cancel_pipeline_task(task)
            raise

    async def _perform_auto_recovery(
        self,
        *,
        batch_id: str,
        device_id: int,
        device_name: str,
        pipeline: XHSRegistrationPipeline,
        target: Optional[Dict[str, Any]],
        pipeline_config: Dict[str, Any],
        progress: int,
        attempt_index: int,
        max_attempts: int,
        classification: Dict[str, Any],
    ) -> Dict[str, Any]:
        stage = str(classification.get('stage') or 'auto_recovery').strip() or 'auto_recovery'
        reason = self._format_failure_message(
            str(classification.get('reason') or '准备自动恢复'),
            str(classification.get('detail') or ''),
        )
        recovery_message = f"第 {attempt_index} 次执行失败，正在自动恢复（{attempt_index}/{max_attempts}）：{reason}"
        recovery_progress = min(max(int(progress or 0), 5), 97)
        await self._append_task_step_log(
            batch_id,
            device_id,
            stage='auto_recovery',
            status='running',
            progress=recovery_progress,
            message=recovery_message,
            payload={
                'attempt_index': attempt_index,
                'max_attempts': max_attempts,
                'classification': classification,
                'target_name': str((target or {}).get('device_name') or ((target or {}).get('cloud') or {}).get('name') or device_name),
                'failed_stage': stage,
            },
        )
        await self._update_task_progress(
            batch_id,
            device_id,
            'running',
            recovery_progress,
            recovery_message,
            allow_progress_decrease=True,
        )
        await push_task_progress_update(batch_id, {
            'device_id': device_id,
            'device_name': device_name,
            'status': 'running',
            'progress': recovery_progress,
            'message': recovery_message,
            'stage': 'auto_recovery',
            'title': '自动恢复',
        })

        if not target:
            return {
                'success': True,
                'message': '本次失败前尚未拿到运行中的云机对象，将直接按同配置重新尝试',
                'actions': ['retry_without_target'],
            }

        recovery_actions: List[str] = []
        cloud_name = str((target.get('cloud') or {}).get('name') or target.get('device_name') or '').strip()
        registered_cloud_protected = bool(
            cloud_name
            and is_registered_cloud(
                cloud_name,
                host_api_url=getattr(pipeline.host_api, 'base_url', ''),
                host_ip=getattr(pipeline, '_active_host_ip', ''),
                runtime_ip=target.get('runtime_ip'),
            )
        )

        try:
            if classification.get('restart_cloud') and cloud_name:
                recovery_actions.append('restart_cloud')
                await pipeline._log(f'自动恢复：准备重启云机 {cloud_name}', level='warning')
                await pipeline.host_api.restart_android_cloud(cloud_name)
                await asyncio.sleep(8)

            ready_result = await pipeline._wait_for_device_ready(
                target,
                pipeline_config,
                allow_restart=not bool(classification.get('restart_cloud')),
                require_host_adb=True,
            )
            if not ready_result.get('success'):
                raise RuntimeError(ready_result.get('error') or '自动恢复后设备未 ready')

            if classification.get('reset_app'):
                if registered_cloud_protected:
                    recovery_actions.append('preserve_registered_account')
                    await pipeline._log(
                        f'自动恢复：检测到云机 {cloud_name} 已标记为注册成功账号，跳过小红书数据清理，保留当前账号数据',
                        level='warning',
                    )
                else:
                    recovery_actions.append('reset_xhs_app')
                    await pipeline._log('自动恢复：准备清理小红书数据并回到干净状态', level='warning')
                    await asyncio.to_thread(pipeline._preclear_xhs_data_sync, target)
                    await asyncio.sleep(2)

            await asyncio.to_thread(pipeline._reset_foreground_noise_sync, target)
            return {
                'success': True,
                'message': '自动恢复完成，准备重新执行',
                'actions': recovery_actions,
                'target_name': cloud_name or device_name,
            }
        except Exception as exc:
            return {
                'success': False,
                'message': str(exc),
                'actions': recovery_actions,
                'target_name': cloud_name or device_name,
            }

    @staticmethod
    def _workflow_mode(config: Dict[str, Any]) -> str:
        mode = str(config.get('workflow_mode') or 'fresh_cloud').strip().lower()
        return 'existing_devices' if mode == 'existing_devices' else 'fresh_cloud'

    @classmethod
    def request_cancel(cls, batch_id: str) -> bool:
        normalized = str(batch_id or '').strip()
        if not normalized:
            return False
        cls._CANCEL_REQUESTED_BATCHES.add(normalized)
        active_tasks = cls._ACTIVE_BATCH_TASKS.get(normalized) or []
        cancelled_any = False
        for task in active_tasks:
            if not task.done():
                task.cancel()
                cancelled_any = True
        runner = cls._ACTIVE_BATCH_RUNNERS.get(normalized)
        if runner is not None and not runner.done():
            runner.cancel()
            cancelled_any = True
        return cancelled_any

    @classmethod
    def _register_active_tasks(cls, batch_id: str, tasks: List[asyncio.Task]) -> None:
        cls._ACTIVE_BATCH_TASKS[str(batch_id)] = list(tasks)
        cls._CANCEL_REQUESTED_BATCHES.discard(str(batch_id))

    @classmethod
    def _unregister_active_tasks(cls, batch_id: str) -> None:
        cls._ACTIVE_BATCH_TASKS.pop(str(batch_id), None)

    @classmethod
    def _is_cancel_requested(cls, batch_id: str) -> bool:
        return str(batch_id) in cls._CANCEL_REQUESTED_BATCHES

    @classmethod
    def _clear_cancel_request(cls, batch_id: str) -> None:
        cls._CANCEL_REQUESTED_BATCHES.discard(str(batch_id))

    @classmethod
    def _has_active_worker(cls, batch_id: str) -> bool:
        normalized = str(batch_id)
        runner = cls._ACTIVE_BATCH_RUNNERS.get(normalized)
        if runner is not None and not runner.done():
            return True
        return any(not task.done() for task in cls._ACTIVE_BATCH_TASKS.get(normalized, []))

    @classmethod
    def schedule_batch_runner(cls, batch_id: str, device_ids: List[int], config: Optional[Dict[str, Any]] = None) -> bool:
        normalized = str(batch_id or '').strip()
        if not normalized:
            return False
        existing = cls._ACTIVE_BATCH_RUNNERS.get(normalized)
        if existing is not None and not existing.done():
            return False

        async def _runner() -> None:
            try:
                await run_batch_register_task(normalized, list(device_ids or []), dict(config or {}))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.exception('批量注册后台任务异常退出: batch_id={} error={}', normalized, exc)
            finally:
                current = cls._ACTIVE_BATCH_RUNNERS.get(normalized)
                if current is asyncio.current_task():
                    cls._ACTIVE_BATCH_RUNNERS.pop(normalized, None)

        try:
            task = asyncio.create_task(_runner())
        except RuntimeError:
            return False
        cls._ACTIVE_BATCH_RUNNERS[normalized] = task
        return True

    @staticmethod
    def _normalize_target_indexes(config: Dict[str, Any]) -> List[int]:
        fresh_cloud = dict(config.get('fresh_cloud') or {})
        raw_indexes = fresh_cloud.get('target_indexes')
        if not raw_indexes:
            raw_indexes = [item.get('target_index') for item in (config.get('accounts') or []) if isinstance(item, dict)]
        indexes: List[int] = []
        for item in raw_indexes or []:
            try:
                index_num = int(item)
            except (TypeError, ValueError):
                continue
            if 1 <= index_num <= 99 and index_num not in indexes:
                indexes.append(index_num)
        if not indexes and config.get('accounts'):
            indexes = list(range(1, min(len(config.get('accounts') or []), 99) + 1))
        return indexes

    @staticmethod
    def _normalize_host_slot_index_map(config: Dict[str, Any]) -> Dict[int, int]:
        raw_slots = dict((config.get('fresh_cloud') or {}).get('slot_index_map') or {})
        if not raw_slots:
            return {}

        normalized: Dict[int, int] = {}
        for target, local in raw_slots.items():
            try:
                target_index = int(target)
                local_index = int(local)
            except (TypeError, ValueError):
                continue
            if target_index >= 1 and local_index >= 1:
                normalized[target_index] = local_index
        return normalized

    @staticmethod
    def _normalize_slot_text_map(config: Dict[str, Any], key: str) -> Dict[int, str]:
        raw_map = dict((config.get('fresh_cloud') or {}).get(key) or {})
        normalized: Dict[int, str] = {}
        for target, value in raw_map.items():
            try:
                target_index = int(target)
            except (TypeError, ValueError):
                continue
            text = str(value or '').strip()
            if target_index >= 1 and text:
                normalized[target_index] = text
        return normalized

    @staticmethod
    def _normalize_slot_binding_map(config: Dict[str, Any]) -> Dict[int, Dict[str, Any]]:
        bindings: Dict[int, Dict[str, Any]] = {}
        for item in list((config.get('fresh_cloud') or {}).get('slot_bindings') or []):
            if not isinstance(item, dict):
                continue
            try:
                slot_index = int(item.get('slot') or item.get('target_index'))
            except (TypeError, ValueError):
                continue
            if slot_index >= 1:
                bindings[slot_index] = dict(item)
        return bindings

    @staticmethod
    def _extract_target_index(device: Any) -> Optional[int]:
        tags = getattr(device, 'tags', None) if not isinstance(device, dict) else device.get('tags')
        if isinstance(tags, dict):
            for key in ('target_index', 'virtual_target_index'):
                try:
                    value = int(tags.get(key))
                except (TypeError, ValueError):
                    value = None
                if value is not None:
                    return value

        remark = str((getattr(device, 'remark', None) if not isinstance(device, dict) else device.get('remark')) or '')
        match = re.search(r'(?:virtual_)?target_index=(\d+)', remark)
        if match:
            try:
                return int(match.group(1))
            except Exception:
                return None

        device_name = str((getattr(device, 'device_name', None) if not isinstance(device, dict) else device.get('device_name')) or '')
        name_patterns = [
            r'坑位\s*(\d+)',
            r'slot[_-]?(\d+)',
            r'xhs-reg-[^-]+-(\d+)$',
        ]
        for pattern in name_patterns:
            match = re.search(pattern, device_name, flags=re.I)
            if not match:
                continue
            try:
                return int(match.group(1))
            except Exception:
                continue
        return None

    @staticmethod
    def _extract_wave_index(device: Any) -> Optional[int]:
        tags = getattr(device, 'tags', None) if not isinstance(device, dict) else device.get('tags')
        if isinstance(tags, dict):
            try:
                value = int(tags.get('wave_index'))
            except (TypeError, ValueError):
                value = None
            if value is not None:
                return value

        remark = str((getattr(device, 'remark', None) if not isinstance(device, dict) else device.get('remark')) or '')
        match = re.search(r'wave_index=(\d+)', remark)
        if match:
            try:
                return int(match.group(1))
            except Exception:
                return None
        return None

    @staticmethod
    def _extract_account_index(device: Any) -> Optional[int]:
        tags = getattr(device, 'tags', None) if not isinstance(device, dict) else device.get('tags')
        if isinstance(tags, dict):
            try:
                value = int(tags.get('account_index'))
            except (TypeError, ValueError):
                value = None
            if value is not None:
                return value

        remark = str((getattr(device, 'remark', None) if not isinstance(device, dict) else device.get('remark')) or '')
        match = re.search(r'account_index=(\d+)', remark)
        if match:
            try:
                return int(match.group(1))
            except Exception:
                return None
        return None

    @staticmethod
    def _extract_plan_key(device: Any) -> Optional[str]:
        tags = getattr(device, 'tags', None) if not isinstance(device, dict) else device.get('tags')
        if isinstance(tags, dict):
            value = str(tags.get('plan_key') or '').strip()
            if value:
                return value

        remark = str((getattr(device, 'remark', None) if not isinstance(device, dict) else device.get('remark')) or '')
        match = re.search(r'plan_key=([^;]+)', remark)
        if match:
            value = str(match.group(1) or '').strip()
            if value:
                return value
        return None

    @classmethod
    def _normalize_fresh_cloud_account_entries(cls, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        target_indexes = cls._normalize_target_indexes(config)
        if not target_indexes:
            return []

        raw_plans = [deepcopy(item) for item in (config.get('accounts') or []) if isinstance(item, dict)]
        if not raw_plans:
            raw_plans = [{'target_index': target_index} for target_index in target_indexes]
        elif len(raw_plans) < len(target_indexes):
            raw_plans.extend({} for _ in range(len(target_indexes) - len(raw_plans)))

        normalized: List[Dict[str, Any]] = []
        slot_count = len(target_indexes)
        slot_index_map = cls._normalize_host_slot_index_map(config)
        for position, raw in enumerate(raw_plans, start=1):
            account_index_raw = raw.get('account_index')
            try:
                account_index = int(account_index_raw)
            except (TypeError, ValueError):
                account_index = position

            target_index_raw = raw.get('target_index')
            try:
                target_index = int(target_index_raw)
            except (TypeError, ValueError):
                target_index = None
            if target_index not in target_indexes:
                target_index = target_indexes[(max(account_index, 1) - 1) % slot_count]

            wave_index_raw = raw.get('wave_index')
            try:
                wave_index = int(wave_index_raw)
            except (TypeError, ValueError):
                wave_index = ((max(account_index, 1) - 1) // slot_count) + 1

            plan_key = str(raw.get('plan_key') or f'account-{account_index}').strip() or f'account-{account_index}'
            local_target_index = slot_index_map.get(int(target_index), int(target_index))
            slot_binding_map = cls._normalize_slot_binding_map(config)
            slot_host_map = cls._normalize_slot_text_map(config, 'slot_host_map')
            slot_host_api_url_map = cls._normalize_slot_text_map(config, 'slot_host_api_url_map')
            slot_binding = slot_binding_map.get(int(target_index), {})
            host_ip = str(raw.get('host_ip') or slot_binding.get('host_ip') or slot_binding.get('device_ip') or slot_host_map.get(int(target_index), '') or '').strip()
            host_api_url = str(raw.get('host_api_url') or slot_binding.get('host_api_url') or slot_host_api_url_map.get(int(target_index), '') or '').strip()
            device_name = str(raw.get('device_name') or f'导入坑位 {local_target_index} · 第 {wave_index} 波 · 账号 {account_index}').strip()

            raw['plan_key'] = plan_key
            raw['account_index'] = account_index
            raw['target_index'] = target_index
            raw['local_target_index'] = local_target_index
            if host_ip:
                raw['host_ip'] = host_ip
            if host_api_url:
                raw['host_api_url'] = host_api_url
            raw['wave_index'] = wave_index
            raw['device_name'] = device_name
            normalized.append(raw)

        normalized.sort(key=lambda item: (int(item.get('wave_index') or 0), int(item.get('target_index') or 0), int(item.get('account_index') or 0)))
        return normalized

    async def _get_or_create_virtual_target_device(
        self,
        batch_id: str,
        target_index: int,
        *,
        wave_index: int = 1,
        account_index: Optional[int] = None,
        device_name: Optional[str] = None,
        plan_key: Optional[str] = None,
        category_label: Optional[str] = None,
        category_tags: Optional[List[str]] = None,
    ) -> Device:
        if wave_index <= 1 and account_index in {None, 1}:
            virtual_device_id = f"fresh-target-slot-{target_index}"
        else:
            virtual_device_id = f"fresh-target-slot-{target_index}-wave-{wave_index}-account-{account_index or target_index}"
        normalized_name = str(device_name or f'导入坑位 {target_index} · 第 {wave_index} 波').strip()
        remark = (
            f'virtual_target_index={target_index}; workflow=fresh_cloud; batch_id={batch_id}; '
            f'wave_index={wave_index}; account_index={account_index or 0}; plan_key={plan_key or ""}; '
            f'category_label={str(category_label or "").strip()}'
        )
        tags = {
            'batch_register_virtual_target': True,
            'target_index': target_index,
            'batch_id': batch_id,
            'wave_index': wave_index,
            'account_index': account_index,
            'plan_key': plan_key,
            'category_label': str(category_label or '').strip() or None,
            'category_tags': self._normalize_category_tags(category_tags),
        }
        existing = await DeviceManager.get_device_by_device_id(self.db, virtual_device_id)
        if existing:
            await DeviceManager.update_device(
                self.db,
                existing.id,
                {
                    'device_name': normalized_name,
                    'status': DeviceStatus.ONLINE,
                    'group_name': '批量注册导入',
                    'remark': remark,
                    'tags': tags,
                },
            )
            refreshed = await DeviceManager.get_device(self.db, existing.id)
            if refreshed:
                return refreshed
            return existing

        return await DeviceManager.create_device(
            self.db,
            {
                'device_id': virtual_device_id,
                'device_name': normalized_name,
                'status': DeviceStatus.ONLINE,
                'ip_address': None,
                'port': None,
                'api_version': 'v3',
                'v3_bridged_mode': False,
                'group_name': '批量注册导入',
                'remark': remark,
                'tags': tags,
            },
        )

    def _build_device_payload(self, device: Device) -> Dict[str, Any]:
        payload = normalize_device(device)
        payload['id'] = getattr(device, 'id', None)
        payload['device_name'] = getattr(device, 'device_name', None)
        payload['target_index'] = self._extract_target_index(device)
        payload['wave_index'] = self._extract_wave_index(device)
        payload['account_index'] = self._extract_account_index(device)
        payload['plan_key'] = self._extract_plan_key(device)
        payload['tags'] = getattr(device, 'tags', None)
        payload['remark'] = getattr(device, 'remark', None)
        tags = getattr(device, 'tags', None)
        if isinstance(tags, dict):
            host_api_url = str(tags.get('host_api_url') or '').strip()
            host_ip = str(tags.get('host_ip') or '').strip()
            api_port = tags.get('api_port')
            adb_port = tags.get('adb_port')
            if host_api_url:
                payload['host_api_url'] = host_api_url
            if host_ip:
                payload['host_ip'] = host_ip
            if api_port not in (None, ''):
                payload['api_port'] = api_port
            if adb_port not in (None, ''):
                payload['adb_port'] = adb_port
        return payload

    @staticmethod
    def _merge_stage_plan(default_plan: Optional[Dict[str, Any]], override_plan: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        merged: Dict[str, Any] = {}
        if isinstance(default_plan, dict):
            merged.update(deepcopy(default_plan))
        if isinstance(override_plan, dict):
            for key, value in deepcopy(override_plan).items():
                merged[key] = value
        return merged or None

    @staticmethod
    def _plan_enabled(plan: Optional[Dict[str, Any]]) -> bool:
        if not isinstance(plan, dict) or not plan:
            return False
        if plan.get('enabled') is True:
            return True
        if plan.get('enabled') is False:
            return False
        meaningful_keys = {
            'nickname', 'avatar_path', 'keyword_text',
            'title', 'body', 'cover_image', 'images', 'topics',
            'keyword', 'target_user', 'target_users', 'search_tasks', 'note_title_keywords',
        }
        for key in meaningful_keys:
            value = plan.get(key)
            if isinstance(value, (list, tuple, set)):
                if any(str(item or '').strip() for item in value):
                    return True
            elif str(value or '').strip():
                return True
        return False

    def _build_account_plan_map(
        self,
        device_payloads: List[Dict[str, Any]],
        config: Dict[str, Any],
    ) -> Dict[int, Dict[str, Any]]:
        raw_plans = [dict(item) for item in (config.get('accounts') or []) if isinstance(item, dict)]
        if not raw_plans:
            return {}

        mapping: Dict[int, Dict[str, Any]] = {}
        device_by_id = {int(device.get('id')): device for device in device_payloads if device.get('id') is not None}
        device_by_plan_key = {
            str(device.get('plan_key') or '').strip(): device
            for device in device_payloads
            if str(device.get('plan_key') or '').strip()
        }
        device_by_account_index = {
            int(device.get('account_index')): device
            for device in device_payloads
            if device.get('account_index') is not None
        }
        device_by_target_index = {
            int(device.get('target_index')): device
            for device in device_payloads
            if device.get('target_index') is not None
        }
        device_name_to_id = {
            str(device.get('device_name') or '').strip(): int(device.get('id'))
            for device in device_payloads
            if device.get('id') is not None and str(device.get('device_name') or '').strip()
        }
        remaining: List[Dict[str, Any]] = []

        for plan in raw_plans:
            plan_device_id = plan.get('device_id')
            matched_device_id: Optional[int] = None
            if plan_device_id is not None:
                try:
                    candidate_id = int(plan_device_id)
                except (TypeError, ValueError):
                    candidate_id = None
                if candidate_id in device_by_id:
                    matched_device_id = candidate_id
            if matched_device_id is None:
                plan_key = str(plan.get('plan_key') or '').strip()
                if plan_key and plan_key in device_by_plan_key:
                    matched_device_id = int(device_by_plan_key[plan_key].get('id'))
            if matched_device_id is None and plan.get('account_index') is not None:
                try:
                    account_index = int(plan.get('account_index'))
                except (TypeError, ValueError):
                    account_index = None
                if account_index in device_by_account_index:
                    matched_device_id = int(device_by_account_index[account_index].get('id'))
            if matched_device_id is None and plan.get('target_index') is not None:
                try:
                    target_index = int(plan.get('target_index'))
                except (TypeError, ValueError):
                    target_index = None
                if target_index in device_by_target_index:
                    matched_device_id = int(device_by_target_index[target_index].get('id'))
            if matched_device_id is None:
                plan_device_name = str(plan.get('device_name') or '').strip()
                if plan_device_name:
                    matched_device_id = device_name_to_id.get(plan_device_name)
            if matched_device_id is None:
                remaining.append(plan)
                continue
            mapping[matched_device_id] = deepcopy(plan)

        unassigned_devices = [device for device in device_payloads if int(device.get('id')) not in mapping]
        for device, plan in zip(unassigned_devices, remaining):
            mapping[int(device.get('id'))] = deepcopy(plan)
        return mapping

    def _build_pipeline_config(
        self,
        *,
        batch_id: str,
        device: Dict[str, Any],
        base_config: Dict[str, Any],
        account_plan: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        pipeline_config = {
            key: deepcopy(value)
            for key, value in dict(base_config or {}).items()
            if key not in {'accounts', 'defaults', 'concurrent', 'fresh_cloud'}
        }
        pipeline_config['sms_provider'] = str(
            pipeline_config.get('sms_provider')
            or pipeline_config.get('sms_platform')
            or 'grizzly_sms'
        ).strip() or 'grizzly_sms'
        pipeline_config['sms_operator'] = str(pipeline_config.get('sms_operator') or 'any').strip() or 'any'
        pipeline_config['registration_script'] = 'optimized'
        workflow_mode = self._workflow_mode(base_config)
        resume_default = workflow_mode == 'fresh_cloud' or bool(base_config.get('website_backup_slot_register'))
        pipeline_config['resume_enabled'] = bool(base_config.get('resume_enabled', resume_default))
        target_index: Optional[int] = None
        if workflow_mode == 'fresh_cloud':
            fresh_cloud = dict(base_config.get('fresh_cloud') or {})
            pipeline_config.update(
                {
                    key: deepcopy(value)
                    for key, value in fresh_cloud.items()
                    if key not in {'target_indexes', 'slot_index_map'}
                }
            )
            pipeline_config['use_fresh_cloud'] = True
            target_index = (
                account_plan or {}
            ).get('target_index') or device.get('target_index')
            if target_index is None:
                raise RuntimeError('fresh cloud 任务缺少 target_index')
            local_target_index = (account_plan or {}).get('local_target_index')
            if local_target_index is None:
                local_target_index = self._normalize_host_slot_index_map(base_config).get(int(target_index), int(target_index))
            slot_binding = self._normalize_slot_binding_map(base_config).get(int(target_index), {})
            slot_host_map = self._normalize_slot_text_map(base_config, 'slot_host_map')
            slot_host_api_url_map = self._normalize_slot_text_map(base_config, 'slot_host_api_url_map')
            target_host_ip = str(
                (account_plan or {}).get('host_ip')
                or slot_binding.get('host_ip')
                or slot_binding.get('device_ip')
                or slot_host_map.get(int(target_index), '')
                or ''
            ).strip()
            target_host_api_url = str(
                (account_plan or {}).get('host_api_url')
                or slot_binding.get('host_api_url')
                or slot_host_api_url_map.get(int(target_index), '')
                or ''
            ).strip()
            pipeline_config['target_index'] = int(local_target_index)
            pipeline_config['virtual_target_index'] = int(target_index)
            if target_host_ip:
                pipeline_config['host_ip'] = target_host_ip
            if target_host_api_url:
                pipeline_config['host_api_url'] = target_host_api_url
            if bool(pipeline_config.get('assign_proxy_before_register')):
                pipeline_config.setdefault('allow_proxy_fallback_without_speedtest', False)
        else:
            pipeline_config['use_fresh_cloud'] = False
            raw_target_index = device.get('target_index')
            try:
                target_index = int(raw_target_index) if raw_target_index not in (None, '') else None
            except Exception:
                target_index = None
            plan_context = dict(account_plan or {})
            if target_index is None:
                try:
                    plan_target_index = plan_context.get('target_index')
                    target_index = int(plan_target_index) if plan_target_index not in (None, '') else None
                except Exception:
                    target_index = None
            target_host_ip = str(plan_context.get('host_ip') or device.get('host_ip') or '').strip()
            target_host_api_url = str(plan_context.get('host_api_url') or device.get('host_api_url') or '').strip()
            target_cloud_name = str(
                plan_context.get('cloud_name')
                or device.get('cloud_name')
                or device.get('device_name')
                or ''
            ).strip()
            if target_host_ip:
                pipeline_config['host_ip'] = target_host_ip
            if target_host_api_url:
                pipeline_config['host_api_url'] = target_host_api_url
            if target_cloud_name:
                pipeline_config['cloud_name'] = target_cloud_name
                pipeline_config['device_name'] = target_cloud_name

        pipeline_config['checkpoint_key'] = self._build_checkpoint_key(
            batch_id=batch_id,
            device=device,
            account_plan=account_plan,
            workflow_mode=workflow_mode,
            target_index=target_index,
        )

        if bool(pipeline_config.get('assign_proxy_before_register')):
            pipeline_config.setdefault('allow_proxy_fallback_without_speedtest', False)
            self._apply_proxy_region_strategy(pipeline_config)
            existing_excludes = [
                str(item).strip()
                for item in (pipeline_config.get('exclude_proxy_ips') or [])
                if str(item).strip()
            ]
            current_cloud_name = str(
                pipeline_config.get('cloud_name')
                or device.get('cloud_name')
                or ''
            ).strip() or None
            historical_proxy_ips = XHSProxyReuseGuard.build_excluded_ips_sync(
                current_device_id=device.get('id'),
                current_cloud_name=current_cloud_name,
                base_excludes=existing_excludes,
            )
            pipeline_config['proxy_exclude_historical_used_ips'] = True
            existing_excludes = historical_proxy_ips
            if existing_excludes:
                pipeline_config['exclude_proxy_ips'] = existing_excludes
            pipeline_config.setdefault('require_new_proxy_ip', True)
            provider_name = str(pipeline_config.get('proxy_provider') or 'benfuip').strip().lower()
            if provider_name == 'benfuip':
                fixed_ipid = self._configured_benfu_ipid_for_slot(target_index, config=base_config)
                if fixed_ipid:
                    pipeline_config['benfuip_ipids'] = [fixed_ipid]
                    pipeline_config.setdefault('benfuip_live_exchange', True)
            if provider_name == 'canghaiip':
                target_slot = target_index or pipeline_config.get('target_index') or device.get('target_index')
                if target_slot not in (None, ''):
                    pipeline_config['canghaiip_inventory_slot'] = int(target_slot)
                    pipeline_config.setdefault('include_host_inventory_for_bound_orders', True)
                configured_order_id = self._configured_canghai_order_id_for_slot(target_slot, config=base_config)
                if configured_order_id:
                    pipeline_config.setdefault('canghaiip_live_exchange', True)
                    pipeline_config.setdefault('canghaiip_live_exchange_fallback_to_cache', False)
                    pipeline_config.setdefault('canghaiip_order_ids', [configured_order_id])
                    pipeline_config.setdefault('canghaiip_exchange_mode', 'by_area')
                    target_regions = pipeline_config.get('proxy_target_region') or list(self._DEFAULT_PROXY_TARGET_REGIONS)
                    if isinstance(target_regions, (list, tuple)) and target_regions:
                        pipeline_config.setdefault('canghaiip_exchange_area_name', str(target_regions[0]))
                    pipeline_config.setdefault('canghaiip_exchange_attempts', 3)
                    pipeline_config.setdefault('allow_proxy_fallback_without_speedtest', False)

        defaults = dict(base_config.get('defaults') or {})
        account_plan = dict(account_plan or {})
        category_mode = str(account_plan.get('category_mode') or '').strip()
        category_label = str(account_plan.get('category_label') or '').strip()
        category_tags = self._normalize_category_tags(
            category_label,
            account_plan.get('custom_categories'),
            account_plan.get('category_tags'),
        )
        if category_mode:
            pipeline_config['category_mode'] = category_mode
        if category_label:
            pipeline_config['category_label'] = category_label
        if category_tags:
            pipeline_config['category_tags'] = category_tags
        merged_profile = self._merge_stage_plan(
            defaults.get('post_register_profile'),
            account_plan.get('profile'),
        )
        merged_backup = self._merge_stage_plan(
            defaults.get('post_register_backup'),
            account_plan.get('backup'),
        )
        merged_publish = self._merge_stage_plan(
            defaults.get('post_register_publish'),
            account_plan.get('publish'),
        )
        merged_nurture = self._merge_stage_plan(
            defaults.get('post_register_nurture'),
            account_plan.get('nurture'),
        )
        if merged_backup and self._plan_enabled(merged_backup):
            pipeline_config['post_register_backup'] = merged_backup
        if merged_profile and self._plan_enabled(merged_profile):
            pipeline_config['post_register_profile'] = merged_profile
        if merged_nurture and self._plan_enabled(merged_nurture):
            pipeline_config['post_register_nurture'] = merged_nurture
        if merged_publish and self._plan_enabled(merged_publish):
            pipeline_config['post_register_publish'] = merged_publish
        return pipeline_config

    def _build_success_message(self, result: Dict[str, Any]) -> str:
        registration = dict(result.get('registration') or {})
        profile = result.get('post_register_profile')
        nurture = result.get('post_register_nurture')
        publish = result.get('post_register_publish')

        parts = ['注册成功']
        nickname = str((profile or {}).get('nickname') or registration.get('nickname') or '').strip()
        xhs_user_id = str(registration.get('xhs_user_id') or '').strip()
        note_link = str(result.get('published_link') or (publish or {}).get('note_link') or '').strip()

        if nickname:
            parts.append(f"昵称 {nickname}")
        if xhs_user_id:
            parts.append(f"小红书号 {xhs_user_id}")

        if isinstance(profile, dict):
            parts.append('资料已更新' if profile.get('success') else f"资料失败：{profile.get('error') or '未知错误'}")
        if isinstance(nurture, dict):
            if nurture.get('success'):
                iterations = ((nurture.get('nurture') or {}).get('iterations_success')) or 0
                parts.append(f"养号完成 {iterations} 轮")
            else:
                parts.append(f"养号失败：{nurture.get('error') or '未知错误'}")
        if isinstance(publish, dict):
            if publish.get('success'):
                parts.append(f"已发笔记 {note_link or '--'}")
            else:
                parts.append(f"发笔记失败：{publish.get('error') or '未知错误'}")
        return ' · '.join(parts)

    def _summarize_post_actions(self, config: Dict[str, Any], device_payloads: List[Dict[str, Any]]) -> str:
        defaults = dict(config.get('defaults') or {})
        total_devices = len(device_payloads)
        if total_devices <= 0:
            return ''
        account_plan_map = self._build_account_plan_map(device_payloads, config)
        profile_count = 0
        nurture_count = 0
        publish_count = 0
        for device in device_payloads:
            plan = account_plan_map.get(int(device.get('id'))) or {}
            merged_profile = self._merge_stage_plan(defaults.get('post_register_profile'), plan.get('profile'))
            merged_nurture = self._merge_stage_plan(defaults.get('post_register_nurture'), plan.get('nurture'))
            merged_publish = self._merge_stage_plan(defaults.get('post_register_publish'), plan.get('publish'))
            if self._plan_enabled(merged_profile):
                profile_count += 1
            if self._plan_enabled(merged_nurture):
                nurture_count += 1
            if self._plan_enabled(merged_publish):
                publish_count += 1
        extras = []
        if profile_count:
            extras.append(f'资料联动 {profile_count}/{total_devices}')
        if nurture_count:
            extras.append(f'养号联动 {nurture_count}/{total_devices}')
        if publish_count:
            extras.append(f'自动发笔记 {publish_count}/{total_devices}')
        return ' · '.join(extras)

    def _summarize_workflow(self, config: Dict[str, Any], device_payloads: List[Dict[str, Any]]) -> str:
        if bool(config.get('website_backup_slot_register')):
            slots = []
            for item in device_payloads:
                value = item.get('target_index')
                if value is None:
                    continue
                text = str(value)
                if text not in slots:
                    slots.append(text)
            slot_text = ','.join(slots) if slots else '--'
            wave_total = max((int(item.get('wave_index') or 0) for item in device_payloads), default=1)
            return f'来源 备份坑位注册 · 坑位 {slot_text} · 波次 {wave_total} · 账号 {len(device_payloads)}'
        if self._workflow_mode(config) == 'fresh_cloud':
            slots = []
            for item in device_payloads:
                value = item.get('target_index')
                if value is None:
                    continue
                text = str(value)
                if text not in slots:
                    slots.append(text)
            slot_text = ','.join(slots) if slots else '--'
            fresh_mode = str((config.get('fresh_cloud') or {}).get('fresh_cloud_mode') or 'import')
            wave_total = max((int(item.get('wave_index') or 0) for item in device_payloads), default=1)
            return f'来源 fresh_cloud · 模式 {fresh_mode} · 坑位 {slot_text} · 波次 {wave_total} · 账号 {len(device_payloads)}'
        return '来源 existing_devices'

    async def create_batch_register_task(
        self,
        device_ids: List[int],
        config: Dict[str, Any]
    ) -> Dict[str, Any]:
        batch_id = f"register_{__import__('uuid').uuid4().hex[:12]}"

        devices = []
        if self._workflow_mode(config) == 'fresh_cloud':
            normalized_accounts = self._normalize_fresh_cloud_account_entries(config)
            if not normalized_accounts:
                raise ValueError("fresh cloud 模式至少需要一个目标坑位")
            config['accounts'] = normalized_accounts
            fresh_cloud_config = dict(config.get('fresh_cloud') or {})
            target_indexes = self._normalize_target_indexes(config)
            fresh_cloud_config['target_indexes'] = target_indexes
            fresh_cloud_config['total_account_count'] = len(normalized_accounts)
            fresh_cloud_config['total_waves'] = max((int(item.get('wave_index') or 0) for item in normalized_accounts), default=1)
            multi_slot_target_count = max(len(target_indexes), 1)
            safe_parallel = multi_slot_target_count

            try:
                configured_register_concurrent = int(config.get('concurrent') or 1)
            except (TypeError, ValueError):
                configured_register_concurrent = 1
            if multi_slot_target_count > 1 and configured_register_concurrent <= 1:
                config['concurrent'] = safe_parallel
                logger.info(
                    "fresh cloud 多坑位任务自动提升注册并发: batch_pending target_indexes=%s concurrent=%s",
                    target_indexes,
                    safe_parallel,
                )

            try:
                configured_prepare_concurrent = int(fresh_cloud_config.get('fresh_cloud_prepare_concurrency') or 1)
            except (TypeError, ValueError):
                configured_prepare_concurrent = 1
            if multi_slot_target_count > 1 and configured_prepare_concurrent <= 1:
                fresh_cloud_config['fresh_cloud_prepare_concurrency'] = safe_parallel
                logger.info(
                    "fresh cloud 多坑位任务自动提升准备并发: batch_pending target_indexes=%s prepare_concurrency=%s",
                    target_indexes,
                    safe_parallel,
                )

            try:
                configured_import_concurrent = int(fresh_cloud_config.get('fresh_cloud_import_concurrency') or 1)
            except (TypeError, ValueError):
                configured_import_concurrent = 1
            if multi_slot_target_count > 1 and configured_import_concurrent <= 1:
                fresh_cloud_config['fresh_cloud_import_concurrency'] = safe_parallel
            config['fresh_cloud'] = fresh_cloud_config
            for plan in normalized_accounts:
                devices.append(
                    await self._get_or_create_virtual_target_device(
                        batch_id,
                        int(plan.get('target_index')),
                        wave_index=max(int(plan.get('wave_index') or 1), 1),
                        account_index=int(plan.get('account_index') or 0) or None,
                        device_name=str(plan.get('device_name') or '').strip() or None,
                        plan_key=str(plan.get('plan_key') or '').strip() or None,
                        category_label=str(plan.get('category_label') or '').strip() or None,
                        category_tags=self._normalize_category_tags(
                            plan.get('category_tags'),
                            plan.get('custom_categories'),
                        ),
                    )
                )
        else:
            for device_id in device_ids:
                device = await DeviceManager.get_device(self.db, device_id)
                if not device:
                    logger.warning(f"设备不存在: device_id={device_id}")
                    continue
                if device.status != DeviceStatus.ONLINE:
                    logger.warning(f"设备不在线: device_id={device_id}, status={device.status}")
                    continue
                devices.append(device)

        if not devices:
            raise ValueError("没有可用的在线设备")

        device_payloads = [self._build_device_payload(device) for device in devices]
        self._ensure_website_backup_slot_parallel(config, device_payloads)
        slot_hints: List[int] = []
        for item in [*device_payloads, *(config.get('accounts') or [])]:
            if not isinstance(item, dict):
                continue
            slot_index = item.get('target_index')
            try:
                normalized_slot = int(slot_index) if slot_index not in (None, '') else None
            except Exception:
                normalized_slot = None
            if normalized_slot is None or normalized_slot in slot_hints:
                continue
            slot_hints.append(normalized_slot)
        slot_hints.sort()
        if (
            slot_hints
            and bool(config.get('assign_proxy_before_register'))
            and str(config.get('proxy_provider') or 'benfuip').strip().lower() == 'canghaiip'
        ):
            slot_order_bindings = await XHSSlotProxyBindingService.resolve_slot_order_bindings(
                slot_hints,
                config=config,
            )
            missing_slots = [slot_index for slot_index in slot_hints if slot_index not in slot_order_bindings]
            if missing_slots and bool((config.get('fresh_cloud') or {}).get('target_indexes')):
                raise RuntimeError(
                    'fresh cloud 注册缺少实时换 IP 订单绑定，已阻止批次创建：'
                    f'坑位 {",".join(str(slot) for slot in missing_slots)} '
                    '请在配置中补充 slot_order_bindings / canghaiip_order_ids，'
                    '避免回退复用历史 inventory 旧代理'
                )
            if slot_order_bindings:
                config['slot_order_bindings'] = [
                    {
                        'slot': int(slot_index),
                        'order_id': int(binding['order_id']),
                        'source': binding.get('source'),
                    }
                    for slot_index, binding in sorted(slot_order_bindings.items())
                    if binding.get('order_id') not in (None, '')
                ]
        self._validate_batch_preflight_config(config)
        workflow_summary = self._summarize_workflow(config, device_payloads)
        operator_summary = ''
        if str(config.get('sms_operator') or '').strip():
            operator_summary = f"运营商 {config.get('sms_operator')} · "
        summary = (
            f"{workflow_summary} · "
            f"脚本 {config.get('registration_script', 'optimized')} · "
            f"接码 {config.get('sms_platform', 'grizzly_sms')} · "
            f"国家 {config.get('sms_country') or config.get('country_code', '+61')} · "
            f"{operator_summary}"
            f"验证码 {config.get('captcha_solver', 'jshook')} · "
            f"并发 {config.get('concurrent', 1)}"
        )
        post_action_summary = self._summarize_post_actions(config, device_payloads)
        if post_action_summary:
            summary = f"{summary} · {post_action_summary}"

        await self.db.execute(
            text(
                """
                INSERT INTO batch_tasks (
                    batch_id, task_type, total_count, status, config, summary, created_by, created_at
                )
                VALUES (
                    :batch_id, 'register', :total_count, 'pending', :config, :summary, :created_by, CURRENT_TIMESTAMP
                )
                """
            ),
            {
                'batch_id': batch_id,
                'total_count': len(devices),
                'config': json.dumps(config, ensure_ascii=False),
                'summary': summary,
                'created_by': '系统',
            },
        )

        for device in devices:
            await self.db.execute(
                text(
                    """
                    INSERT INTO task_progress (task_id, device_id, status, progress, message, created_at)
                    VALUES (
                        (SELECT id FROM batch_tasks WHERE batch_id = :batch_id),
                        :device_id, 'pending', 0, '等待开始', CURRENT_TIMESTAMP
                    )
                    """
                ),
                {
                    'batch_id': batch_id,
                    'device_id': device.id,
                },
            )
        await self.db.commit()

        logger.info(f"创建批量注册任务: batch_id={batch_id}, 设备数={len(devices)}")
        return {
            'batch_id': batch_id,
            'total_count': len(devices),
            'status': 'pending',
            'progress_percentage': 0,
            'success_count': 0,
            'failed_count': 0,
            'running_count': 0,
            'devices': [{'id': d.id, 'device_name': d.device_name} for d in devices],
            'flow_steps': get_registration_flow_steps(),
        }

    async def execute_batch_register(
        self,
        batch_id: str,
        devices: List[Device],
        config: Dict[str, Any]
    ):
        logger.info(f"开始执行批量注册: batch_id={batch_id}, 设备数={len(devices)}")
        await self._update_batch_status(batch_id, 'running')

        device_payloads = [self._build_device_payload(device) for device in devices]
        account_plan_map = self._build_account_plan_map(device_payloads, config)
        normalized_results: List[Dict[str, Any]] = []
        if self._workflow_mode(config) == 'fresh_cloud':
            wave_groups = self._group_fresh_cloud_wave_devices(device_payloads)
            wave_indexes = list(wave_groups.keys())
            total_waves = len(wave_indexes)

            for wave_order, wave_index in enumerate(wave_indexes, start=1):
                if self._is_cancel_requested(batch_id):
                    break
                wave_devices = wave_groups.get(wave_index) or []
                await push_task_progress_update(batch_id, {
                    'status': 'running',
                    'message': f'开始第 {wave_order}/{total_waves} 波，坑位数 {len(wave_devices)}',
                    'stage': 'fresh_cloud_wave',
                    'wave_index': wave_index,
                    'wave_order': wave_order,
                    'wave_total': total_waves,
                })
                normalized_results.extend(
                    await self._run_device_payloads(batch_id, wave_devices, config, account_plan_map)
                )

            processed_ids = {int(item.get('device_id')) for item in normalized_results if item.get('device_id') is not None}
            if self._is_cancel_requested(batch_id):
                pending_devices = [
                    device for device in device_payloads
                    if int(device.get('id')) not in processed_ids
                ]
                normalized_results.extend(
                    [
                        await self._mark_device_cancelled(
                            batch_id,
                            device,
                            message='批次已暂停/停止，当前波次未开始执行',
                        )
                        for device in pending_devices
                    ]
                )
        else:
            normalized_results.extend(
                await self._run_device_payloads(batch_id, device_payloads, config, account_plan_map)
            )

        progress_counts = await self._load_batch_progress_counts(batch_id)
        cancelled_count = progress_counts['cancelled_count']
        success_count = progress_counts['success_count']
        failed_count = progress_counts['failed_count']
        final_status = 'cancelled' if self._is_cancel_requested(batch_id) else ('failed' if success_count == 0 and failed_count > 0 else 'completed')
        await self._update_batch_status(
            batch_id,
            final_status,
            success_count=success_count,
            failed_count=failed_count,
        )

        await push_task_progress_update(batch_id, {
            'status': final_status,
            'total_count': len(device_payloads),
            'success_count': success_count,
            'failed_count': failed_count,
            'running_count': 0,
            'progress_percentage': 100 if final_status in {'completed', 'failed'} else 0,
        })

        self._clear_cancel_request(batch_id)
        logger.info(f"批量注册完成: batch_id={batch_id}, 成功={success_count}, 失败={failed_count}, 取消={cancelled_count}")
        return {
            'batch_id': batch_id,
            'total': len(device_payloads),
            'success': success_count,
            'failed': failed_count,
            'cancelled': cancelled_count,
            'results': normalized_results,
            'flow_steps': get_registration_flow_steps(),
        }

    async def _load_batch_progress_counts(self, batch_id: str) -> Dict[str, int]:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    """
                    SELECT
                        COUNT(*) AS total_count,
                        SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS success_count,
                        SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_count,
                        SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_count,
                        SUM(CASE WHEN status IN ('pending', 'running') THEN 1 ELSE 0 END) AS unfinished_count
                    FROM task_progress
                    WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                    """
                ),
                {'batch_id': batch_id},
            )
            row = result.fetchone()
        return {
            'total_count': int((row[0] if row else 0) or 0),
            'success_count': int((row[1] if row else 0) or 0),
            'failed_count': int((row[2] if row else 0) or 0),
            'cancelled_count': int((row[3] if row else 0) or 0),
            'unfinished_count': int((row[4] if row else 0) or 0),
        }

    @staticmethod
    def _group_fresh_cloud_wave_devices(device_payloads: List[Dict[str, Any]]) -> Dict[int, List[Dict[str, Any]]]:
        groups: Dict[int, List[Dict[str, Any]]] = {}
        ordered_devices = sorted(
            device_payloads,
            key=lambda item: (
                int(item.get('wave_index') or 1),
                int(item.get('target_index') or 0),
                int(item.get('account_index') or 0),
            ),
        )
        for device in ordered_devices:
            wave_index = max(int(device.get('wave_index') or 1), 1)
            groups.setdefault(wave_index, []).append(device)
        return groups

    async def _mark_device_cancelled(
        self,
        batch_id: str,
        device: Dict[str, Any],
        *,
        message: str,
    ) -> Dict[str, Any]:
        device_id = int(device.get('id'))
        progress = self._device_progress_cache.get((batch_id, device_id), 0)
        await self._append_task_step_log(
            batch_id,
            device_id,
            stage='cancelled',
            status='cancelled',
            progress=progress,
            message=message,
            payload={'cancelled': True},
        )
        await self._update_task_progress(batch_id, device_id, 'cancelled', progress, message)
        await self._set_device_runtime_status(device_id, '批量注册', 'cancelled')
        await push_task_progress_update(batch_id, {
            'device_id': device_id,
            'device_name': device.get('device_name'),
            'status': 'cancelled',
            'progress': progress,
            'message': message,
            'failure_stage': 'cancelled',
            'failure_reason': message,
        })
        return {
            'success': False,
            'cancelled': True,
            'device_id': device_id,
            'device_name': device.get('device_name'),
            'error': message,
        }

    async def _run_device_payloads(
        self,
        batch_id: str,
        device_payloads: List[Dict[str, Any]],
        config: Dict[str, Any],
        account_plan_map: Dict[int, Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        if not device_payloads:
            return []

        concurrent = max(1, min(int(config.get('concurrent') or 1), len(device_payloads) or 1))
        semaphore = asyncio.Semaphore(concurrent)
        slot_locks: Dict[str, asyncio.Lock] = {}
        for device_payload in device_payloads:
            slot_locks.setdefault(self._device_slot_group_key(device_payload), asyncio.Lock())

        async def worker(device_payload: Dict[str, Any]) -> Dict[str, Any]:
            slot_group_key = self._device_slot_group_key(device_payload)
            async with slot_locks[slot_group_key]:
                async with semaphore:
                    return await self._register_single_device(
                        batch_id,
                        device_payload,
                        config,
                        account_plan=account_plan_map.get(int(device_payload.get('id'))),
                    )

        worker_tasks = [asyncio.create_task(worker(device)) for device in device_payloads]
        self._register_active_tasks(batch_id, worker_tasks)
        try:
            results = await asyncio.gather(*worker_tasks, return_exceptions=True)
        finally:
            self._unregister_active_tasks(batch_id)

        normalized_results: List[Dict[str, Any]] = []
        for index, result in enumerate(results):
            device = device_payloads[index]
            if isinstance(result, asyncio.CancelledError):
                normalized_results.append(
                    await self._mark_device_cancelled(
                        batch_id,
                        device,
                        message='批次已暂停/停止，当前设备未继续执行',
                    )
                )
            elif isinstance(result, Exception):
                normalized_results.append(
                    {
                        'success': False,
                        'device_id': device.get('id'),
                        'device_name': device.get('device_name'),
                        'error': str(result),
                    }
                )
            else:
                normalized_results.append(result)
        return normalized_results

    async def _register_single_device(
        self,
        batch_id: str,
        device: Dict[str, Any],
        config: Dict[str, Any],
        *,
        account_plan: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        device_id = int(device.get('id'))
        device_name = str(device.get('device_name') or device_id)
        workflow_mode = self._workflow_mode(config)
        logger.info(f"开始注册: device_id={device_id}, device_name={device_name}")

        await self._set_device_runtime_status(device_id, '批量注册', 'running')
        existing_progress = await self._load_current_device_progress(batch_id, device_id)
        if existing_progress > 0:
            self._device_progress_cache[(batch_id, device_id)] = max(
                self._device_progress_cache.get((batch_id, device_id), 0),
                existing_progress,
            )
        bootstrap_progress = self._coerce_int(config.get('_bootstrap_progress'), 3, minimum=3)
        bootstrap_message = str(config.get('_bootstrap_message') or '').strip()
        if not bootstrap_message:
            bootstrap_message = '准备导入并启动新云机' if workflow_mode == 'fresh_cloud' else '准备启动注册脚本'
        self._device_progress_cache[(batch_id, device_id)] = max(
            self._device_progress_cache.get((batch_id, device_id), 0),
            bootstrap_progress,
        )
        await self._update_task_progress(batch_id, device_id, 'running', bootstrap_progress, bootstrap_message)
        await self._append_task_step_log(
            batch_id,
            device_id,
            stage='bootstrap',
            status='running',
            progress=bootstrap_progress,
            message=bootstrap_message,
            payload={'device_name': device_name, 'workflow_mode': workflow_mode, 'target_index': device.get('target_index')},
        )

        feedback_state: Dict[str, Any] = {
            'last_feedback_at': time.monotonic(),
            'last_message': bootstrap_message,
            'last_stage': 'bootstrap',
            'last_failure_stage': None,
            'last_failure_reason': None,
        }

        async def handle_event(event: Dict[str, Any]) -> None:
            event_type = event.get('type')
            cached_progress = int(self._device_progress_cache.get((batch_id, device_id), 0) or 0)
            raw_progress = int(event.get('progress') or cached_progress)
            allow_progress_decrease = bool(config.get('_resume_after_restart') or recovery_history)
            progress = raw_progress if allow_progress_decrease else max(raw_progress, cached_progress)
            message = str(event.get('message') or event.get('title') or '').strip()
            stage = str(event.get('stage') or event.get('title') or event.get('message') or '').strip() or None
            if self._should_refresh_watchdog_from_event(event):
                feedback_state['last_feedback_at'] = time.monotonic()
            if message:
                feedback_state['last_message'] = message
            if stage:
                feedback_state['last_stage'] = stage

            if event_type == 'stage':
                self._device_progress_cache[(batch_id, device_id)] = progress
                event_status = str(event.get('status') or '').strip().lower()
                if event_status == 'failed':
                    mapped_status = 'failed'
                else:
                    mapped_status = 'running'
                if mapped_status == 'failed':
                    feedback_state['last_failure_stage'] = stage
                    feedback_state['last_failure_reason'] = message
                await self._append_task_step_log(
                    batch_id,
                    device_id,
                    stage=stage,
                    status=str(event.get('status') or mapped_status),
                    progress=progress,
                    message=message,
                    payload=event,
                )
                await self._update_task_progress(
                    batch_id,
                    device_id,
                    mapped_status,
                    progress,
                    message,
                    allow_progress_decrease=allow_progress_decrease,
                )
                await push_task_progress_update(batch_id, {
                    'device_id': device_id,
                    'device_name': device_name,
                    'status': mapped_status,
                    'progress': progress,
                    'message': message,
                    'stage': stage,
                    'title': event.get('title'),
                    'failure_stage': stage if mapped_status == 'failed' else None,
                    'failure_reason': message if mapped_status == 'failed' else None,
                })
            elif event_type == 'log' and message and (
                'ADB 端口' in message
                or '❌' in message
                or 'KeyboardInterrupt' in message
                or 'Traceback' in message
                or '脚本结束后兜底采集账号失败' in message
            ):
                log_status = 'failed' if ('❌' in message or 'KeyboardInterrupt' in message or 'Traceback' in message) else 'running'
                if log_status == 'failed':
                    feedback_state['last_failure_stage'] = 'log'
                    feedback_state['last_failure_reason'] = message
                await self._append_task_step_log(
                    batch_id,
                    device_id,
                    stage='log',
                    status=log_status,
                    progress=progress,
                    message=message,
                    payload=event,
                )
                await self._update_task_progress(
                    batch_id,
                    device_id,
                    'running',
                    progress,
                    message,
                    allow_progress_decrease=allow_progress_decrease,
                )

        max_attempts = 1 + self._coerce_int(config.get('retry_times'), 1, minimum=0)
        final_result: Optional[Dict[str, Any]] = None
        final_error = '注册失败'
        final_failure_stage = 'completed'
        final_error_category = 'unknown'
        recovery_history: List[Dict[str, Any]] = []
        executed_attempts = 0

        try:
            pipeline_config = self._build_pipeline_config(
                batch_id=batch_id,
                device=device,
                base_config=config,
                account_plan=account_plan,
            )

            for attempt_index in range(1, max_attempts + 1):
                executed_attempts = attempt_index
                feedback_state['last_feedback_at'] = time.monotonic()
                feedback_state['last_message'] = bootstrap_message if attempt_index == 1 else f'准备执行第 {attempt_index} 次尝试'
                feedback_state['last_stage'] = 'bootstrap'
                feedback_state['last_failure_stage'] = None
                feedback_state['last_failure_reason'] = None

                attempt_message = (
                    '准备启动注册脚本'
                    if attempt_index == 1
                    else f'自动恢复完成，开始第 {attempt_index}/{max_attempts} 次尝试'
                )
                attempt_progress = max(self._device_progress_cache.get((batch_id, device_id), bootstrap_progress), bootstrap_progress)
                if recovery_history:
                    attempt_progress = min(attempt_progress, 12)
                await self._append_task_step_log(
                    batch_id,
                    device_id,
                    stage='attempt',
                    status='running',
                    progress=attempt_progress,
                    message=attempt_message,
                    payload={'attempt_index': attempt_index, 'max_attempts': max_attempts},
                )
                await self._update_task_progress(
                    batch_id,
                    device_id,
                    'running',
                    attempt_progress,
                    attempt_message,
                    allow_progress_decrease=bool(recovery_history),
                )
                await push_task_progress_update(batch_id, {
                    'device_id': device_id,
                    'device_name': device_name,
                    'status': 'running',
                    'progress': attempt_progress,
                    'message': attempt_message,
                    'stage': 'attempt',
                    'title': '执行尝试',
                })

                await self._refresh_pipeline_proxy_excludes(
                    pipeline_config,
                    device=device,
                )
                pipeline = XHSRegistrationPipeline(db=self.db, event_callback=handle_event)
                attempt_timed_out = False
                attempt_no_feedback = False
                result: Optional[Dict[str, Any]] = None
                attempt_error_text: Optional[str] = None

                try:
                    result = await self._run_pipeline_with_watchdog(
                        batch_id=batch_id,
                        device_id=device_id,
                        pipeline=pipeline,
                        pipeline_config=pipeline_config,
                        workflow_mode=workflow_mode,
                        device=device,
                        feedback_state=feedback_state,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    attempt_error_text = str(exc)
                    attempt_no_feedback = attempt_error_text.startswith('no_feedback_timeout::')
                    attempt_timed_out = attempt_error_text.startswith('attempt_timeout::')
                    if '::' in attempt_error_text:
                        _, attempt_error_text = attempt_error_text.split('::', 1)

                if result and result.get('success'):
                    result = dict(result)
                    result['attempt_index'] = attempt_index
                    result['max_attempts'] = max_attempts
                    if recovery_history:
                        result['recovery_history'] = deepcopy(recovery_history)
                    device_name = await self._sync_registered_device_name(
                        device_id,
                        result=result,
                        fallback_name=device_name,
                    )
                    success_message = self._build_success_message(result)
                    if attempt_index > 1:
                        success_message = f'第 {attempt_index} 次尝试成功 · {success_message}'
                    await self._append_task_step_log(
                        batch_id,
                        device_id,
                        stage='completed',
                        status='success',
                        progress=100,
                        message=success_message,
                        payload=result,
                    )
                    await self._update_task_progress(batch_id, device_id, 'success', 100, success_message)
                    await self._set_device_runtime_status(device_id, '批量注册', 'success')
                    await push_task_progress_update(batch_id, {
                        'device_id': device_id,
                        'device_name': device_name,
                        'status': 'success',
                        'progress': 100,
                        'message': success_message,
                    })
                    return {
                        'success': True,
                        'device_id': device_id,
                        'device_name': device_name,
                        'attempts': attempt_index,
                        'result': result,
                    }

                if result:
                    attempt_error_text = self._derive_result_error(result)
                classification = self._classify_failure(
                    error=attempt_error_text or '注册失败',
                    stage=str(feedback_state.get('last_failure_stage') or feedback_state.get('last_stage') or 'completed'),
                    timed_out=attempt_timed_out,
                    no_feedback=attempt_no_feedback,
                )
                progress = max(self._device_progress_cache.get((batch_id, device_id), 0), 3)
                failure_message = self._format_failure_message(
                    str(classification.get('reason') or attempt_error_text or '注册失败'),
                    str(classification.get('detail') or attempt_error_text or ''),
                )
                final_result = result
                final_error = failure_message
                final_failure_stage = str(classification.get('stage') or 'completed')
                final_error_category = str(classification.get('category') or 'unknown')

                await self._append_task_step_log(
                    batch_id,
                    device_id,
                    stage=final_failure_stage,
                    status='failed',
                    progress=progress,
                    message=f"第 {attempt_index} 次执行失败：{failure_message}",
                    payload={
                        'attempt_index': attempt_index,
                        'max_attempts': max_attempts,
                        'classification': classification,
                        'result': result,
                    },
                )

                if attempt_index >= max_attempts or not classification.get('retryable'):
                    break

                target = self._extract_runtime_target(
                    workflow_mode=workflow_mode,
                    device=device,
                    result=result,
                )
                recovery_result = await self._perform_auto_recovery(
                    batch_id=batch_id,
                    device_id=device_id,
                    device_name=device_name,
                    pipeline=pipeline,
                    target=target,
                    pipeline_config=pipeline_config,
                    progress=progress,
                    attempt_index=attempt_index,
                    max_attempts=max_attempts,
                    classification=classification,
                )
                recovery_entry = {
                    'attempt_index': attempt_index,
                    'classification': classification,
                    'recovery': recovery_result,
                }
                recovery_history.append(recovery_entry)
                if not recovery_result.get('success'):
                    recovery_message = str(recovery_result.get('message') or failure_message)
                    if self._is_registered_account_protection_error(recovery_message):
                        final_error = self._format_failure_message(
                            '账号已注册成功，当前云机受保护，已停止自动恢复',
                            recovery_message,
                        )
                        final_error_category = 'protected_registered_account'
                    else:
                        final_error = self._format_failure_message(
                            '自动恢复失败，无法继续重试',
                            recovery_message,
                        )
                        final_error_category = 'recovery_failed'
                    final_failure_stage = 'auto_recovery'
                    break

            failure_progress = max(self._device_progress_cache.get((batch_id, device_id), 0), 1)
            final_payload = {
                'attempts': max(1, executed_attempts),
                'max_attempts': max_attempts,
                'error': final_error,
                'error_category': final_error_category,
                'failure_stage': final_failure_stage,
                'recovery_history': recovery_history,
                'result': final_result,
            }
            await self._append_task_step_log(
                batch_id,
                device_id,
                stage='completed',
                status='failed',
                progress=failure_progress,
                message=final_error,
                payload=final_payload,
            )
            await self._update_task_progress(batch_id, device_id, 'failed', failure_progress, final_error)
            await self._set_device_runtime_status(device_id, '批量注册', 'failed')
            await push_task_progress_update(batch_id, {
                'device_id': device_id,
                'device_name': device_name,
                'status': 'failed',
                'progress': failure_progress,
                'message': final_error,
                'failure_stage': final_failure_stage,
                'failure_reason': final_error,
                'error_category': final_error_category,
                'attempts': max(1, executed_attempts),
                'max_attempts': max_attempts,
            })
            return {
                'success': False,
                'device_id': device_id,
                'device_name': device_name,
                'attempts': max(1, executed_attempts),
                'error': final_error,
                'error_category': final_error_category,
                'result': final_result,
                'recovery_history': recovery_history,
            }
        except asyncio.CancelledError:
            message = '批次已暂停/停止，当前设备流程已中断'
            logger.warning(f"注册已取消: device_id={device_id}, device_name={device_name}")
            await self._append_task_step_log(
                batch_id,
                device_id,
                stage='cancelled',
                status='cancelled',
                progress=self._device_progress_cache.get((batch_id, device_id), 0),
                message=message,
                payload={'cancelled': True, 'device_name': device_name},
            )
            await self._update_task_progress(batch_id, device_id, 'cancelled', self._device_progress_cache.get((batch_id, device_id), 0), message)
            await self._set_device_runtime_status(device_id, '批量注册', 'cancelled')
            await push_task_progress_update(batch_id, {
                'device_id': device_id,
                'device_name': device_name,
                'status': 'cancelled',
                'progress': self._device_progress_cache.get((batch_id, device_id), 0),
                'message': message,
                'failure_stage': 'cancelled',
                'failure_reason': message,
            })
            return {
                'success': False,
                'cancelled': True,
                'device_id': device_id,
                'device_name': device_name,
                'error': message,
            }
        except Exception as exc:
            error = str(exc)
            logger.exception(f"注册异常: device_id={device_id}, error={error}")
            progress = max(self._device_progress_cache.get((batch_id, device_id), 0), 1)
            await self._append_task_step_log(
                batch_id,
                device_id,
                stage='runtime_exception',
                status='failed',
                progress=progress,
                message=error,
                payload={'error': error},
            )
            await self._update_task_progress(batch_id, device_id, 'failed', progress, error)
            await self._set_device_runtime_status(device_id, '批量注册', 'failed')
            await push_task_progress_update(batch_id, {
                'device_id': device_id,
                'device_name': device_name,
                'status': 'failed',
                'progress': progress,
                'message': error,
                'failure_stage': 'runtime_exception',
                'failure_reason': error,
            })
            return {
                'success': False,
                'device_id': device_id,
                'device_name': device_name,
                'error': error,
            }

    async def _set_device_runtime_status(self, device_id: int, task_name: str, task_status: str) -> None:
        async with AsyncSessionLocal() as db:
            await DeviceManager.update_device(
                db,
                device_id,
                {
                    'current_task_name': task_name,
                    'current_task_status': task_status,
                },
            )

    async def _sync_registered_device_name(
        self,
        device_id: int,
        *,
        result: Dict[str, Any],
        fallback_name: str,
    ) -> str:
        registration = dict(result.get('registration') or {})
        target = dict(result.get('device') or {})
        target_cloud_name = str(((target.get('cloud') or {}).get('name') or target.get('device_name') or '')).strip()
        fallback_name_clean = str(fallback_name or '').strip()
        preserved_name = ''
        if self._should_preserve_device_display_name(target_cloud_name):
            preserved_name = target_cloud_name
        elif self._should_preserve_device_display_name(fallback_name_clean):
            preserved_name = fallback_name_clean
        if preserved_name:
            if fallback_name_clean != preserved_name:
                async with AsyncSessionLocal() as db:
                    await DeviceManager.update_device(
                        db,
                        device_id,
                        {
                            'device_name': preserved_name,
                        },
                    )
            return preserved_name
        preferred_name = (
            str(registration.get('xhs_user_id') or '').strip()
            or target_cloud_name
            or fallback_name_clean
        )
        if not preferred_name:
            return fallback_name_clean

        async with AsyncSessionLocal() as db:
            await DeviceManager.update_device(
                db,
                device_id,
                {
                    'device_name': preferred_name,
                },
            )
        return preferred_name

    @staticmethod
    def _should_preserve_device_display_name(device_name: Any) -> bool:
        normalized = str(device_name or '').strip().lower()
        return (
            normalized.startswith('xhs-regbackup-slot')
            or bool(re.match(r'^xhs-reg(?:-[a-z0-9]+)*-slot\d+$', normalized))
        )

    async def _resolve_task_progress_id(self, session: AsyncSession, batch_id: str, device_id: int) -> Optional[int]:
        cache_key = (batch_id, device_id)
        if cache_key in self._task_progress_id_cache:
            return self._task_progress_id_cache[cache_key]

        result = await session.execute(
            text(
                """
                SELECT tp.id
                FROM task_progress tp
                WHERE tp.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND tp.device_id = :device_id
                """
            ),
            {'batch_id': batch_id, 'device_id': device_id},
        )
        row = result.fetchone()
        if not row:
            return None
        self._task_progress_id_cache[cache_key] = int(row[0])
        return int(row[0])

    async def _load_current_device_progress(self, batch_id: str, device_id: int) -> int:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    """
                    SELECT progress
                    FROM task_progress
                    WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                      AND device_id = :device_id
                    """
                ),
                {'batch_id': batch_id, 'device_id': device_id},
            )
            row = result.fetchone()
        return int((row[0] if row else 0) or 0)

    async def _append_task_step_log(
        self,
        batch_id: str,
        device_id: int,
        *,
        stage: Optional[str],
        status: str,
        progress: int,
        message: str,
        payload: Optional[Dict[str, Any]] = None,
    ) -> None:
        async with AsyncSessionLocal() as db:
            progress_id = await self._resolve_task_progress_id(db, batch_id, device_id)
            if progress_id is None:
                return
            await db.execute(
                text(
                    """
                    INSERT INTO task_progress_logs (
                        task_progress_id, task_id, device_id, stage, status, progress, message, payload, created_at, updated_at
                    )
                    VALUES (
                        :task_progress_id,
                        (SELECT id FROM batch_tasks WHERE batch_id = :batch_id),
                        :device_id,
                        :stage,
                        :status,
                        :progress,
                        :message,
                        :payload,
                        CURRENT_TIMESTAMP,
                        CURRENT_TIMESTAMP
                    )
                    """
                ),
                {
                    'task_progress_id': progress_id,
                    'batch_id': batch_id,
                    'device_id': device_id,
                    'stage': stage,
                    'status': status,
                    'progress': progress,
                    'message': message[:500],
                    'payload': self._dump_json(payload or {}),
                },
            )
            await db.commit()

    async def _update_batch_status(
        self,
        batch_id: str,
        status: str,
        success_count: int = 0,
        failed_count: int = 0,
    ):
        progress_percentage = 0
        if status in {'completed', 'failed', 'cancelled'}:
            total_count = max(success_count + failed_count, 1)
            progress_percentage = (success_count + failed_count) / total_count * 100

        async with AsyncSessionLocal() as db:
            set_clauses = [
                'status = :status',
                'success_count = :success_count',
                'failed_count = :failed_count',
                'progress_percentage = :progress_percentage',
                'updated_at = CURRENT_TIMESTAMP',
            ]
            params = {
                'batch_id': batch_id,
                'status': status,
                'success_count': success_count,
                'failed_count': failed_count,
                'progress_percentage': progress_percentage,
            }
            if status == 'running':
                set_clauses.append('started_at = COALESCE(started_at, CURRENT_TIMESTAMP)')
            if status in {'completed', 'failed', 'cancelled'}:
                set_clauses.append('completed_at = CURRENT_TIMESTAMP')
                set_clauses.append('running_count = 0')

            await db.execute(
                text(
                    f"""
                    UPDATE batch_tasks
                    SET {', '.join(set_clauses)}
                    WHERE batch_id = :batch_id
                    """
                ),
                params,
            )
            if status in {'completed', 'failed', 'cancelled'}:
                await db.execute(
                    text(
                        """
                        UPDATE task_progress
                        SET status = CASE
                                WHEN status IN ('pending', 'running') THEN :task_progress_status
                                ELSE status
                            END,
                            completed_at = CASE
                                WHEN status IN ('pending', 'running') THEN COALESCE(completed_at, CURRENT_TIMESTAMP)
                                ELSE completed_at
                            END,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                        """
                    ),
                    {
                        'batch_id': batch_id,
                        'task_progress_status': 'cancelled' if status == 'cancelled' else 'failed',
                    },
                )
                await db.execute(
                    text(
                        """
                        UPDATE devices
                        SET current_task_status = :task_status,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id IN (
                            SELECT device_id
                            FROM task_progress
                            WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                              AND device_id IS NOT NULL
                        )
                          AND COALESCE(current_task_status, '') IN ('pending', 'running')
                        """
                    ),
                    {
                        'batch_id': batch_id,
                        'task_status': 'cancelled' if status == 'cancelled' else 'failed',
                    },
                )
            await db.commit()
            await cache_service.delete(f'batch:progress:{batch_id}')

    async def _update_task_progress(
        self,
        batch_id: str,
        device_id: int,
        status: str,
        progress: int,
        message: str = '',
        *,
        allow_progress_decrease: bool = False,
    ):
        async with AsyncSessionLocal() as db:
            current_result = await db.execute(
                text(
                    """
                    SELECT tp.status, tp.progress, bt.status
                    FROM task_progress tp
                    JOIN batch_tasks bt ON bt.id = tp.task_id
                    WHERE bt.batch_id = :batch_id
                      AND tp.device_id = :device_id
                    """
                ),
                {'batch_id': batch_id, 'device_id': device_id},
            )
            current_row = current_result.fetchone()
            current_status = str((current_row[0] if current_row else '') or '').strip().lower()
            current_progress = int((current_row[1] if current_row else 0) or 0)
            batch_status = str((current_row[2] if current_row else '') or '').strip().lower()
            if batch_status in {'completed', 'failed', 'cancelled'}:
                return
            if current_status == 'success' and status != 'success':
                return
            if status == 'running' and not allow_progress_decrease:
                progress = max(int(progress or 0), current_progress)

            set_clauses = [
                'status = :status',
                'progress = :progress',
                'message = :message',
                'updated_at = CURRENT_TIMESTAMP',
            ]
            params = {
                'batch_id': batch_id,
                'device_id': device_id,
                'status': status,
                'progress': progress,
                'message': message[:500],
            }
            if status == 'running':
                set_clauses.append('started_at = COALESCE(started_at, CURRENT_TIMESTAMP)')
                set_clauses.append('completed_at = NULL')
            if status in {'success', 'failed', 'cancelled'}:
                set_clauses.append('completed_at = CURRENT_TIMESTAMP')

            await db.execute(
                text(
                    f"""
                    UPDATE task_progress
                    SET {', '.join(set_clauses)}
                    WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                      AND device_id = :device_id
                    """
                ),
                params,
            )
            await self._refresh_batch_counters(
                db,
                batch_id,
                allow_progress_decrease=allow_progress_decrease,
            )
            await db.commit()
            await cache_service.delete(f'batch:progress:{batch_id}')

    async def _refresh_batch_counters(
        self,
        db: AsyncSession,
        batch_id: str,
        *,
        allow_progress_decrease: bool = False,
    ):
        result = await db.execute(
            text(
                """
                SELECT
                    COUNT(*) AS total_count,
                    SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS success_count,
                    SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_count,
                    SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END) AS running_count,
                    AVG(CASE
                        WHEN status = 'success' THEN 100
                        WHEN status = 'failed' THEN 100
                        ELSE COALESCE(progress, 0)
                    END) AS progress_percentage
                FROM task_progress
                WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                """
            ),
            {'batch_id': batch_id},
        )
        row = result.fetchone()
        previous_result = await db.execute(
            text("SELECT progress_percentage FROM batch_tasks WHERE batch_id = :batch_id"),
            {'batch_id': batch_id},
        )
        previous_row = previous_result.fetchone()
        previous_progress = float(previous_row[0] or 0) if previous_row and previous_row[0] is not None else 0.0
        next_progress = float(row[4]) if row and row[4] is not None else 0.0
        progress_percentage = next_progress if allow_progress_decrease else max(previous_progress, next_progress)
        await db.execute(
            text(
                """
                UPDATE batch_tasks
                SET total_count = :total_count,
                    success_count = :success_count,
                    failed_count = :failed_count,
                    running_count = :running_count,
                    progress_percentage = :progress_percentage,
                    updated_at = CURRENT_TIMESTAMP
                WHERE batch_id = :batch_id
                """
            ),
            {
                'batch_id': batch_id,
                'total_count': row[0] or 0,
                'success_count': row[1] or 0,
                'failed_count': row[2] or 0,
                'running_count': row[3] or 0,
                'progress_percentage': progress_percentage,
            },
        )

    @classmethod
    def _extract_successful_registration_from_log_file(cls, log_file_path: Any) -> Dict[str, Any]:
        path_text = str(log_file_path or "").strip()
        if not path_text:
            return {}
        path = Path(path_text).expanduser()
        if not path.is_absolute():
            path = cls._PROJECT_ROOT / path
        if not path.exists() or not path.is_file():
            return {}
        try:
            lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        except Exception:
            return {}
        for line in reversed(lines):
            if "RESULT_JSON:" not in line:
                continue
            try:
                event = json.loads(line)
            except Exception:
                event = {}
            message = str((event or {}).get("message") or line)
            if "RESULT_JSON:" not in message:
                continue
            try:
                payload = json.loads(message.split("RESULT_JSON:", 1)[1].strip())
            except Exception:
                continue
            if isinstance(payload, dict) and bool(payload.get("success")):
                return payload
        return {}

    @classmethod
    def _registration_success_from_checkpoint(cls, checkpoint_path: Path) -> Dict[str, Any]:
        payload = cls._load_json_file(checkpoint_path)
        stages = payload.get("stages") if isinstance(payload.get("stages"), dict) else {}
        registration = stages.get("registration") if isinstance(stages, dict) else {}
        if not isinstance(registration, dict) or registration.get("status") != "success":
            return {}
        data = registration.get("data")
        return data if isinstance(data, dict) and bool(data.get("success", True)) else {}

    @classmethod
    def _checkpoint_has_final_result(cls, checkpoint_path: Path) -> bool:
        payload = cls._load_json_file(checkpoint_path)
        stages = payload.get("stages") if isinstance(payload.get("stages"), dict) else {}
        final_result = stages.get("final_result") if isinstance(stages, dict) else {}
        return isinstance(final_result, dict) and str(final_result.get("status") or "").strip() in {"success", "failed"}

    async def _find_recoverable_registration_result(
        self,
        *,
        db: AsyncSession,
        batch_id: str,
        config: Dict[str, Any],
        device: Dict[str, Any],
        account_plan: Optional[Dict[str, Any]] = None,
    ) -> tuple[Dict[str, Any], Optional[Path]]:
        pipeline_config = self._build_pipeline_config(
            batch_id=batch_id,
            device=device,
            base_config=config,
            account_plan=account_plan,
        )
        checkpoint_key = str(pipeline_config.get("checkpoint_key") or "").strip()
        checkpoint_path = self._checkpoint_path_for_key(checkpoint_key, pipeline_config) if checkpoint_key else None
        if checkpoint_path and checkpoint_path.exists():
            checkpoint_result = self._registration_success_from_checkpoint(checkpoint_path)
            if checkpoint_result:
                return checkpoint_result, checkpoint_path

        log_result = await db.execute(
            text(
                """
                SELECT payload
                FROM task_progress_logs
                WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND device_id = :device_id
                  AND stage = 'log'
                  AND payload LIKE '%RESULT_JSON:%'
                ORDER BY id DESC
                LIMIT 20
                """
            ),
            {'batch_id': batch_id, 'device_id': int(device.get('id'))},
        )
        for (payload_text,) in log_result.fetchall():
            payload = self._load_progress_payload(payload_text)
            result = self._registration_result_from_payload(payload)
            if result:
                return result, checkpoint_path

        log_file = self._resolve_latest_registration_log_file(device)
        file_result = self._extract_successful_registration_from_log_file(log_file)
        if file_result:
            return file_result, checkpoint_path

        account = await self._find_recent_account_for_recovery(db, device=device)
        if account:
            return account, checkpoint_path
        return {}, checkpoint_path

    async def _batch_has_recoverable_registration_progress(
        self,
        *,
        batch_id: str,
    ) -> bool:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    """
                    SELECT 1
                    FROM task_progress
                    WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                      AND status IN ('pending', 'running')
                      AND (
                        progress >= :min_progress
                        OR message LIKE '%注册成功%'
                        OR message LIKE '%更新昵称%'
                        OR message LIKE '%头像%'
                      )
                    LIMIT 1
                    """
                ),
                {
                    'batch_id': batch_id,
                    'min_progress': self._POST_REGISTER_RECOVERY_MIN_PROGRESS,
                },
            )
            return result.fetchone() is not None

    @staticmethod
    def _load_progress_payload(value: Any) -> Dict[str, Any]:
        if isinstance(value, dict):
            return value
        try:
            payload = json.loads(str(value or ""))
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    @staticmethod
    def _registration_result_from_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
        candidates: List[Any] = [payload]
        message = str(payload.get("message") or "").strip()
        if "RESULT_JSON:" in message:
            try:
                candidates.append(json.loads(message.split("RESULT_JSON:", 1)[1].strip()))
            except Exception:
                pass
        for key in ("result", "registration"):
            if isinstance(payload.get(key), dict):
                candidates.append(payload.get(key))
        for candidate in candidates:
            if isinstance(candidate, dict) and bool(candidate.get("success")) and (
                candidate.get("registration_phone") or candidate.get("sms_phone") or candidate.get("xhs_user_id")
            ):
                return dict(candidate)
        return {}

    @classmethod
    def _resolve_latest_registration_log_file(cls, device: Dict[str, Any]) -> Optional[Path]:
        log_dir = cls._PROJECT_ROOT / "run-logs" / "registrations"
        if not log_dir.exists():
            return None
        names = [
            str(device.get("device_name") or "").strip(),
            str(device.get("cloud_name") or "").strip(),
        ]
        candidates: List[Path] = []
        for name in names:
            if not name:
                continue
            safe = cls._safe_checkpoint_label(name)
            candidates.extend(log_dir.glob(f"*_{safe}.jsonl"))
        if not candidates:
            return None
        return max(candidates, key=lambda item: item.stat().st_mtime)

    async def _find_recent_account_for_recovery(
        self,
        db: AsyncSession,
        *,
        device: Dict[str, Any],
    ) -> Dict[str, Any]:
        device_ids = {int(device.get("id"))} if device.get("id") is not None else set()
        target_index = device.get("target_index")
        if target_index is not None:
            result = await db.execute(
                text(
                    """
                    SELECT id FROM devices
                    WHERE device_name LIKE :slot_name
                       OR remark LIKE :target_marker
                    """
                ),
                {
                    'slot_name': f'%slot{int(target_index)}%',
                    'target_marker': f'%target_index={int(target_index)}%',
                },
            )
            device_ids.update(int(row[0]) for row in result.fetchall() if row[0] is not None)
        if not device_ids:
            return {}
        placeholders = ",".join(f":device_id_{index}" for index, _ in enumerate(device_ids))
        params = {f"device_id_{index}": device_id for index, device_id in enumerate(device_ids)}
        result = await db.execute(
            text(
                f"""
                SELECT phone, sms_phone, nickname, xhs_user_id
                FROM accounts
                WHERE device_id IN ({placeholders})
                  AND COALESCE(xhs_user_id, '') != ''
                ORDER BY updated_at DESC, id DESC
                LIMIT 1
                """
            ),
            params,
        )
        row = result.fetchone()
        if not row:
            return {}
        phone = str(row[0] or row[1] or "").strip()
        return {
            "success": True,
            "registration_phone": phone,
            "sms_phone": str(row[1] or phone).strip(),
            "nickname": str(row[2] or "").strip(),
            "xhs_user_id": str(row[3] or "").strip(),
            "recovered_from_account_record": True,
        }

    async def _ensure_recovery_checkpoint_registration(
        self,
        *,
        checkpoint_path: Optional[Path],
        registration_result: Dict[str, Any],
        device: Dict[str, Any],
    ) -> None:
        if checkpoint_path is None:
            return
        checkpoint_path.parent.mkdir(parents=True, exist_ok=True)
        payload = self._load_json_file(checkpoint_path)
        payload.setdefault("version", 1)
        stages = payload.get("stages") if isinstance(payload.get("stages"), dict) else {}
        stages["registration"] = {
            "status": "success",
            "updated_at": datetime.now().isoformat(timespec="seconds"),
            "data": registration_result,
        }
        api_port = device.get("api_port") or device.get("port")
        adb_port = device.get("adb_port")
        if adb_port in (None, ""):
            try:
                normalized_api_port = int(api_port)
                if normalized_api_port % 100 == 1:
                    adb_port = normalized_api_port - 1
            except Exception:
                adb_port = None
        if not isinstance(payload.get("target"), dict):
            payload["target"] = {
                "device_name": device.get("device_name"),
                "host_ip": device.get("host_ip") or device.get("ip_address"),
                "runtime_ip": device.get("ip_address"),
                "api_port": api_port,
                "adb_port": adb_port,
                "api_version": device.get("api_version") or "v3",
                "v3_bridged_mode": bool(device.get("v3_bridged_mode")),
            }
        else:
            target = dict(payload.get("target") or {})
            target["host_ip"] = target.get("host_ip") or device.get("host_ip") or device.get("ip_address")
            target["runtime_ip"] = target.get("runtime_ip") or device.get("ip_address")
            target["api_port"] = target.get("api_port") or api_port
            target["adb_port"] = target.get("adb_port") or adb_port
            target["api_version"] = target.get("api_version") or device.get("api_version") or "v3"
            payload["target"] = target
        payload["stages"] = stages
        payload["updated_at"] = datetime.now().isoformat(timespec="seconds")
        temp_path = checkpoint_path.with_suffix(".tmp")
        temp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp_path.replace(checkpoint_path)

    async def _schedule_post_register_recovery(
        self,
        *,
        batch_id: str,
        device_id: int,
    ) -> bool:
        if batch_id in self._RECOVERY_BATCH_TASKS and not self._RECOVERY_BATCH_TASKS[batch_id].done():
            return True

        async def runner() -> None:
            try:
                await self._run_post_register_recovery(batch_id=batch_id, device_id=device_id)
            finally:
                self._RECOVERY_BATCH_TASKS.pop(batch_id, None)

        task = asyncio.create_task(runner())
        self._RECOVERY_BATCH_TASKS[batch_id] = task
        return True

    async def _run_post_register_recovery(self, *, batch_id: str, device_id: int) -> None:
        async with AsyncSessionLocal() as db:
            config_result = await db.execute(
                text("SELECT config FROM batch_tasks WHERE batch_id = :batch_id"),
                {'batch_id': batch_id},
            )
            config_row = config_result.fetchone()
            if not config_row:
                return
            config = self._load_progress_payload(config_row[0])
            device = await DeviceManager.get_device(db, device_id)
            if device is None:
                return
            service = BatchRegisterService(db)
            device_payload = service._build_device_payload(device)
            account_plan_map = service._build_account_plan_map([device_payload], config)
            account_plan = account_plan_map.get(int(device_id))
            registration_result, checkpoint_path = await service._find_recoverable_registration_result(
                db=db,
                batch_id=batch_id,
                config=config,
                device=device_payload,
                account_plan=account_plan,
            )
            if not registration_result:
                return
            await service._ensure_recovery_checkpoint_registration(
                checkpoint_path=checkpoint_path,
                registration_result=registration_result,
                device=device_payload,
            )
            await service._append_task_step_log(
                batch_id,
                device_id,
                stage='post_register_recovery',
                status='running',
                progress=80,
                message='检测到注册已成功，服务重启后自动恢复注册后资料/备份',
                payload={
                    'registration': registration_result,
                    'checkpoint_path': str(checkpoint_path) if checkpoint_path else None,
                },
            )
            await service._update_task_progress(batch_id, device_id, 'running', 80, '自动恢复注册后资料/备份')
            recovery_config = deepcopy(config)
            recovery_config['resume_enabled'] = True
            recovery_config['retry_times'] = 0
            recovery_config['assign_proxy_before_register'] = False
            recovery_config['reset_app_before_register'] = False
            recovery_config['one_click_new_device_before_register'] = False
            recovery_config['single_switch_model_on_existing_device'] = False
            recovery_config['preclear_existing_device_before_prepare'] = False
            recovery_config['skip_switch_model_on_existing_device'] = True
            recovery_config['device_restart_attempts'] = 0
            recovery_config['device_ready_timeout_seconds'] = min(
                self._coerce_int(recovery_config.get('device_ready_timeout_seconds'), 90, minimum=30),
                90,
            )
            recovery_config['host_api_url'] = (
                str(device_payload.get('host_api_url') or '').strip()
                or f"http://{str(device_payload.get('host_ip') or device_payload.get('ip_address') or '').strip()}:8000"
            )
            recovery_config['_bootstrap_progress'] = 80
            recovery_config['_bootstrap_message'] = '自动恢复注册后资料/备份'

            result = await service._register_single_device(
                batch_id,
                device_payload,
                recovery_config,
                account_plan=account_plan,
            )
            recovered_registered = bool(registration_result.get('success'))
            recovery_failed = not bool(result.get('success'))
            final_status = 'completed' if recovered_registered else 'failed'
            success_count = 1 if recovered_registered else 0
            failed_count = 0 if recovered_registered else 1
            if recovery_failed and recovered_registered:
                recovery_message = (
                    '注册已成功；注册后资料/备份补跑失败，原因：'
                    + str(result.get('error') or '设备暂时不可用')
                )
                await service._append_task_step_log(
                    batch_id,
                    device_id,
                    stage='post_register_recovery',
                    status='failed',
                    progress=80,
                    message=recovery_message,
                    payload={
                        'registration': registration_result,
                        'recovery_result': result,
                        'checkpoint_path': str(checkpoint_path) if checkpoint_path else None,
                    },
                )
                await service._update_task_progress(
                    batch_id,
                    device_id,
                    'success',
                    100,
                    recovery_message,
                )
            await service._update_batch_status(
                batch_id,
                final_status,
                success_count=success_count,
                failed_count=failed_count,
            )

    async def _mark_recovered_registration_success(
        self,
        db: AsyncSession,
        *,
        task_id: int,
        batch_id: str,
        device_id: int,
        progress: int,
        previous_message: str,
        registration_result: Dict[str, Any],
        checkpoint_path: Optional[Path],
        recovery_scheduled: bool,
    ) -> None:
        xhs_user_id = str(registration_result.get("xhs_user_id") or "").strip()
        phone = str(registration_result.get("registration_phone") or registration_result.get("sms_phone") or "").strip()
        message = (
            "注册已成功，服务重启打断了注册后资料/备份；"
            + ("已自动继续收尾" if recovery_scheduled else "已先完成注册结果收尾，注册后动作可补跑")
        )
        if xhs_user_id:
            message += f"（小红书号 {xhs_user_id}）"
        elif phone:
            message += f"（手机号 {phone}）"
        payload = {
            "reconciled": True,
            "reason": "registered_before_restart",
            "previous_message": previous_message,
            "registration": registration_result,
            "checkpoint_path": str(checkpoint_path) if checkpoint_path else None,
            "post_register_recovery_scheduled": recovery_scheduled,
        }
        await db.execute(
            text(
                """
                INSERT INTO task_progress_logs (
                    task_progress_id, task_id, device_id, stage, status, progress, message, payload, created_at, updated_at
                )
                VALUES (
                    (SELECT id FROM task_progress WHERE task_id = :task_id AND device_id = :device_id),
                    :task_id,
                    :device_id,
                    'registered_before_restart',
                    'success',
                    :progress,
                    :message,
                    :payload,
                    CURRENT_TIMESTAMP,
                    CURRENT_TIMESTAMP
                )
                """
            ),
            {
                'task_id': task_id,
                'device_id': int(device_id),
                'progress': max(int(progress or 0), self._POST_REGISTER_RECOVERY_MIN_PROGRESS),
                'message': message[:500],
                'payload': self._dump_json(payload),
            },
        )
        if not recovery_scheduled:
            await db.execute(
                text(
                    """
                    UPDATE task_progress
                    SET status = 'success',
                        progress = 100,
                        message = :message,
                        completed_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE task_id = :task_id AND device_id = :device_id
                    """
                ),
                {'task_id': task_id, 'device_id': int(device_id), 'message': message[:500]},
            )
            await db.execute(
                text(
                    """
                    UPDATE devices
                    SET current_task_status = 'success'
                    WHERE id = :device_id
                    """
                ),
                {'device_id': int(device_id)},
            )

    async def _reconcile_stale_batch_if_needed(
        self,
        *,
        batch_id: str,
        status: str,
        updated_at: Any,
    ) -> bool:
        normalized_status = str(status or '').strip().lower()
        if normalized_status not in {'pending', 'running'}:
            return False
        if self._has_active_worker(batch_id):
            return False

        updated_dt = self._parse_datetime(updated_at)
        if updated_dt is None:
            return False

        idle_seconds = (datetime.utcnow() - updated_dt).total_seconds()
        has_recoverable_registration_progress = await self._batch_has_recoverable_registration_progress(
            batch_id=batch_id,
        )
        if idle_seconds < self._STALE_BATCH_TASK_SECONDS and not has_recoverable_registration_progress:
            return False

        idle_minutes = max(1, int(idle_seconds // 60))
        reason = (
            f'任务已超过 {idle_minutes} 分钟没有新的步骤更新，推测服务重启或注册子进程中断，'
            '系统已自动标记失败；可在结果中心一键补跑失败账号'
        )

        async with AsyncSessionLocal() as db:
            task_id_result = await db.execute(
                text("SELECT id FROM batch_tasks WHERE batch_id = :batch_id"),
                {'batch_id': batch_id},
            )
            task_id_row = task_id_result.fetchone()
            if not task_id_row:
                return False
            task_id = int(task_id_row[0])

            task_config_result = await db.execute(
                text("SELECT config FROM batch_tasks WHERE id = :task_id"),
                {'task_id': task_id},
            )
            task_config_row = task_config_result.fetchone()
            task_config = self._load_progress_payload(task_config_row[0] if task_config_row else {})

            running_rows_result = await db.execute(
                text(
                    """
                    SELECT tp.device_id, tp.progress, tp.message,
                           d.device_name, d.ip_address, d.port, d.api_version,
                           d.v3_bridged_mode, d.remark, d.tags
                    FROM task_progress tp
                    LEFT JOIN devices d ON d.id = tp.device_id
                    WHERE tp.task_id = :task_id AND tp.status IN ('pending', 'running')
                    """
                ),
                {'task_id': task_id},
            )
            running_rows = running_rows_result.fetchall()
            if not running_rows:
                return False

            recovered_any = False
            recovery_scheduled_any = False
            failed_any = False
            for row in running_rows:
                device_id, progress, previous_message = row[0], row[1], row[2]
                device_payload = {
                    'id': int(device_id),
                    'device_name': row[3],
                    'ip_address': row[4],
                    'port': row[5],
                    'api_version': row[6],
                    'v3_bridged_mode': bool(row[7]),
                    'remark': row[8],
                    'tags': self._load_progress_payload(row[9]),
                }
                device_payload['target_index'] = self._extract_target_index(device_payload)
                device_payload['wave_index'] = self._extract_wave_index(device_payload)
                device_payload['account_index'] = self._extract_account_index(device_payload)
                device_payload['plan_key'] = self._extract_plan_key(device_payload)
                if isinstance(device_payload.get('tags'), dict):
                    tags = device_payload['tags']
                    for source, target_key in (
                        ('host_api_url', 'host_api_url'),
                        ('host_ip', 'host_ip'),
                        ('api_port', 'api_port'),
                        ('adb_port', 'adb_port'),
                    ):
                        if tags.get(source) not in (None, ''):
                            device_payload[target_key] = tags.get(source)

                account_plan_map = self._build_account_plan_map([device_payload], task_config)
                account_plan = account_plan_map.get(int(device_id))
                recovery_result: Dict[str, Any] = {}
                checkpoint_path: Optional[Path] = None
                if int(progress or 0) >= self._POST_REGISTER_RECOVERY_MIN_PROGRESS or '注册成功' in str(previous_message or ''):
                    recovery_result, checkpoint_path = await self._find_recoverable_registration_result(
                        db=db,
                        batch_id=batch_id,
                        config=task_config,
                        device=device_payload,
                        account_plan=account_plan,
                    )
                if recovery_result:
                    await self._ensure_recovery_checkpoint_registration(
                        checkpoint_path=checkpoint_path,
                        registration_result=recovery_result,
                        device=device_payload,
                    )
                    should_schedule_recovery = bool(
                        checkpoint_path
                        and not self._checkpoint_has_final_result(checkpoint_path)
                    )
                    recovery_scheduled = False
                    if should_schedule_recovery:
                        recovery_scheduled = await self._schedule_post_register_recovery(
                            batch_id=batch_id,
                            device_id=int(device_id),
                        )
                    await self._mark_recovered_registration_success(
                        db,
                        task_id=task_id,
                        batch_id=batch_id,
                        device_id=int(device_id),
                        progress=int(progress or 0),
                        previous_message=str(previous_message or '').strip(),
                        registration_result=recovery_result,
                        checkpoint_path=checkpoint_path,
                        recovery_scheduled=recovery_scheduled,
                    )
                    recovered_any = True
                    recovery_scheduled_any = recovery_scheduled_any or recovery_scheduled
                    continue

                failed_any = True
                await db.execute(
                    text(
                        """
                        INSERT INTO task_progress_logs (
                            task_progress_id, task_id, device_id, stage, status, progress, message, payload, created_at, updated_at
                        )
                        VALUES (
                            (SELECT id FROM task_progress WHERE task_id = :task_id AND device_id = :device_id),
                            :task_id,
                            :device_id,
                            'stale_task',
                            'failed',
                            :progress,
                            :message,
                            :payload,
                            CURRENT_TIMESTAMP,
                            CURRENT_TIMESTAMP
                        )
                        """
                    ),
                    {
                        'task_id': task_id,
                        'device_id': int(device_id),
                        'progress': int(progress or 0),
                        'message': reason[:500],
                        'payload': json.dumps(
                            {
                                'error': reason,
                                'previous_message': str(previous_message or '').strip(),
                                'reconciled': True,
                                'reason': 'stale_task',
                            },
                            ensure_ascii=False,
                        ),
                    },
                )
                await db.execute(
                    text(
                        """
                        UPDATE task_progress
                        SET status = 'failed',
                            message = :message,
                            completed_at = CURRENT_TIMESTAMP,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE task_id = :task_id AND device_id = :device_id
                        """
                    ),
                    {
                        'task_id': task_id,
                        'device_id': int(device_id),
                        'message': reason[:500],
                    },
                )
                await db.execute(
                    text(
                        """
                        UPDATE devices
                        SET current_task_status = 'failed'
                        WHERE id = :device_id
                        """
                    ),
                    {'device_id': int(device_id)},
                )

            if recovery_scheduled_any:
                await self._refresh_batch_counters(db, batch_id)
            else:
                success_count_result = await db.execute(
                    text("SELECT COUNT(*) FROM task_progress WHERE task_id = :task_id AND status = 'success'"),
                    {'task_id': task_id},
                )
                success_count = int((success_count_result.fetchone() or [0])[0] or 0)
                failed_count_result = await db.execute(
                    text("SELECT COUNT(*) FROM task_progress WHERE task_id = :task_id AND status = 'failed'"),
                    {'task_id': task_id},
                )
                failed_count = int((failed_count_result.fetchone() or [0])[0] or 0)
                final_status = 'completed' if recovered_any and success_count > 0 and not failed_any else 'failed'
                summary_marker = (
                    '注册已成功，重启后已自动完成收尾'
                    if final_status == 'completed'
                    else '任务长时间无更新，已自动失败，可补跑'
                )
                await db.execute(
                    text(
                        """
                        UPDATE batch_tasks
                        SET status = :status,
                            success_count = :success_count,
                            failed_count = :failed_count,
                            running_count = 0,
                            progress_percentage = 100,
                            summary = CASE
                                WHEN summary LIKE '%' || :summary_marker || '%' THEN summary
                                ELSE COALESCE(summary, '') || CASE WHEN summary IS NULL OR summary = '' THEN '' ELSE ' · ' END || :summary_marker
                            END,
                            completed_at = CURRENT_TIMESTAMP,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = :task_id
                        """
                    ),
                    {
                        'task_id': task_id,
                        'status': final_status,
                        'success_count': success_count,
                        'failed_count': failed_count,
                        'summary_marker': summary_marker,
                    },
                )
            await db.commit()

        await cache_service.delete(f'batch:progress:{batch_id}')
        if recovery_scheduled_any:
            logger.warning("检测到批量注册任务重启中断，已自动恢复注册后动作: batch_id=%s", batch_id)
        elif recovered_any:
            logger.warning("检测到批量注册任务重启中断，注册已成功并已自动收尾: batch_id=%s", batch_id)
        else:
            logger.warning("检测到批量注册任务长时间无更新，已自动标记失败: batch_id=%s", batch_id)
        return True

    async def _load_unfinished_device_ids_for_batch(self, batch_id: str) -> List[int]:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    """
                    SELECT DISTINCT tp.device_id
                    FROM task_progress tp
                    JOIN devices d ON d.id = tp.device_id
                    WHERE tp.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                      AND tp.status IN ('pending', 'running')
                      AND tp.device_id IS NOT NULL
                    ORDER BY tp.id ASC
                    """
                ),
                {'batch_id': batch_id},
            )
            return [int(row[0]) for row in result.fetchall() if row[0] is not None]

    async def _count_restart_resume_rounds(self, batch_id: str) -> int:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    """
                    SELECT COALESCE(MAX(resume_count), 0)
                    FROM (
                        SELECT COUNT(*) AS resume_count
                        FROM task_progress_logs
                        WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                          AND stage = 'restart_resume'
                          AND device_id IS NOT NULL
                        GROUP BY device_id
                    )
                    """
                ),
                {'batch_id': batch_id},
            )
            row = result.fetchone()
        return int((row[0] if row else 0) or 0)

    async def _mark_unfinished_devices_resume_limit(self, batch_id: str, resume_rounds: int) -> bool:
        reason = (
            f'服务已自动接回 {resume_rounds} 次，但剩余坑位仍未继续完成，'
            '系统已停止反复接回并标记失败；可在结果中心补跑失败坑位'
        )
        summary_marker = '自动接回次数达到上限，剩余坑位已标记失败可补跑'
        async with AsyncSessionLocal() as db:
            task_id_result = await db.execute(
                text("SELECT id FROM batch_tasks WHERE batch_id = :batch_id"),
                {'batch_id': batch_id},
            )
            task_id_row = task_id_result.fetchone()
            if not task_id_row:
                return False
            task_id = int(task_id_row[0])
            rows_result = await db.execute(
                text(
                    """
                    SELECT id, device_id, progress, message
                    FROM task_progress
                    WHERE task_id = :task_id
                      AND status IN ('pending', 'running')
                      AND device_id IS NOT NULL
                    """
                ),
                {'task_id': task_id},
            )
            rows = rows_result.fetchall()
            if not rows:
                return False
            for progress_id, device_id, progress, previous_message in rows:
                await db.execute(
                    text(
                        """
                        INSERT INTO task_progress_logs (
                            task_progress_id, task_id, device_id, stage, status, progress, message, payload, created_at, updated_at
                        )
                        VALUES (
                            :task_progress_id, :task_id, :device_id, 'restart_resume_limit', 'failed',
                            :progress, :message, :payload, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                        )
                        """
                    ),
                    {
                        'task_progress_id': int(progress_id),
                        'task_id': task_id,
                        'device_id': int(device_id),
                        'progress': int(progress or 0),
                        'message': reason[:500],
                        'payload': self._dump_json(
                            {
                                'reason': 'restart_resume_limit',
                                'resume_rounds': int(resume_rounds),
                                'previous_message': str(previous_message or '').strip(),
                            }
                        ),
                    },
                )
                await db.execute(
                    text(
                        """
                        UPDATE task_progress
                        SET status = 'failed',
                            message = :message,
                            completed_at = CURRENT_TIMESTAMP,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = :progress_id
                        """
                    ),
                    {'progress_id': int(progress_id), 'message': reason[:500]},
                )
                await db.execute(
                    text(
                        """
                        UPDATE devices
                        SET current_task_status = 'failed'
                        WHERE id = :device_id
                        """
                    ),
                    {'device_id': int(device_id)},
                )

            await self._refresh_batch_counters(db, batch_id)
            counts_result = await db.execute(
                text(
                    """
                    SELECT
                        SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS success_count,
                        SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_count
                    FROM task_progress
                    WHERE task_id = :task_id
                    """
                ),
                {'task_id': task_id},
            )
            counts = counts_result.fetchone()
            success_count = int((counts[0] if counts else 0) or 0)
            failed_count = int((counts[1] if counts else 0) or 0)
            final_status = 'completed' if success_count > 0 else 'failed'
            await db.execute(
                text(
                    """
                    UPDATE batch_tasks
                    SET status = :status,
                        success_count = :success_count,
                        failed_count = :failed_count,
                        running_count = 0,
                        progress_percentage = 100,
                        summary = CASE
                            WHEN summary LIKE '%' || :summary_marker || '%' THEN summary
                            ELSE COALESCE(summary, '') || CASE WHEN summary IS NULL OR summary = '' THEN '' ELSE ' · ' END || :summary_marker
                        END,
                        completed_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = :task_id
                    """
                ),
                {
                    'task_id': task_id,
                    'status': final_status,
                    'success_count': success_count,
                    'failed_count': failed_count,
                    'summary_marker': summary_marker,
                },
            )
            await db.commit()
        await cache_service.delete(f'batch:progress:{batch_id}')
        return True

    async def _mark_interrupted_batch_resume_scheduled(self, batch_id: str) -> None:
        message = '服务重启后已自动接回未完成注册任务'
        summary_marker = '服务重启后自动接回'
        async with AsyncSessionLocal() as db:
            task_id_result = await db.execute(
                text("SELECT id FROM batch_tasks WHERE batch_id = :batch_id"),
                {'batch_id': batch_id},
            )
            task_id_row = task_id_result.fetchone()
            if not task_id_row:
                return
            task_id = int(task_id_row[0])
            rows_result = await db.execute(
                text(
                    """
                    SELECT id, device_id, progress, message
                    FROM task_progress
                    WHERE task_id = :task_id
                      AND status IN ('pending', 'running')
                      AND device_id IS NOT NULL
                    """
                ),
                {'task_id': task_id},
            )
            rows = rows_result.fetchall()
            for progress_id, device_id, progress, previous_message in rows:
                await db.execute(
                    text(
                        """
                        INSERT INTO task_progress_logs (
                            task_progress_id, task_id, device_id, stage, status, progress, message, payload, created_at, updated_at
                        )
                        VALUES (
                            :task_progress_id, :task_id, :device_id, 'restart_resume', 'running',
                            :progress, :message, :payload, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                        )
                        """
                    ),
                    {
                        'task_progress_id': int(progress_id),
                        'task_id': task_id,
                        'device_id': int(device_id),
                        'progress': int(progress or 0),
                        'message': message,
                        'payload': self._dump_json(
                            {
                                'reason': 'service_restarted',
                                'previous_message': str(previous_message or '').strip(),
                            }
                        ),
                    },
                )
                await db.execute(
                    text(
                        """
                        UPDATE task_progress
                        SET status = 'running',
                            message = :message,
                            started_at = COALESCE(started_at, CURRENT_TIMESTAMP),
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = :progress_id
                        """
                    ),
                    {
                        'progress_id': int(progress_id),
                        'message': message,
                    },
                )
            await db.execute(
                text(
                    """
                    UPDATE batch_tasks
                    SET status = 'running',
                        running_count = (
                            SELECT COUNT(*)
                            FROM task_progress
                            WHERE task_id = :task_id AND status = 'running'
                        ),
                        summary = CASE
                            WHEN summary LIKE '%' || :summary_marker || '%' THEN summary
                            ELSE COALESCE(summary, '') || CASE WHEN summary IS NULL OR summary = '' THEN '' ELSE ' · ' END || :summary_marker
                        END,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = :task_id
                    """
                ),
                {
                    'task_id': task_id,
                    'summary_marker': summary_marker,
                },
            )
            await db.commit()
        await cache_service.delete(f'batch:progress:{batch_id}')

    @classmethod
    async def recover_interrupted_batches(cls, *, limit: int = 20) -> int:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    """
                    SELECT batch_id, config
                    FROM batch_tasks
                    WHERE task_type = 'register'
                      AND status IN ('pending', 'running')
                    ORDER BY updated_at ASC, created_at ASC
                    LIMIT :limit
                    """
                ),
                {'limit': int(limit)},
            )
            rows = result.fetchall()

        recovered = 0
        service = cls(db=None)  # type: ignore[arg-type]
        for batch_id, config_payload in rows:
            normalized_batch_id = str(batch_id or '').strip()
            if not normalized_batch_id or cls._has_active_worker(normalized_batch_id):
                continue
            config = deepcopy(service._load_progress_payload(config_payload))
            if not config:
                continue
            device_ids = await service._load_unfinished_device_ids_for_batch(normalized_batch_id)
            if not device_ids:
                continue
            resume_rounds = await service._count_restart_resume_rounds(normalized_batch_id)
            if resume_rounds >= cls._MAX_RESTART_RESUME_COUNT:
                if await service._mark_unfinished_devices_resume_limit(normalized_batch_id, resume_rounds):
                    logger.warning(
                        "批量注册自动接回达到上限，已收口剩余坑位: batch_id={} rounds={}",
                        normalized_batch_id,
                        resume_rounds,
                    )
                    recovered += 1
                continue
            config['resume_enabled'] = True
            config['_resume_after_restart'] = True
            config['_bootstrap_message'] = '服务重启后自动接回未完成注册任务'
            if cls.schedule_batch_runner(normalized_batch_id, device_ids, config):
                await service._mark_interrupted_batch_resume_scheduled(normalized_batch_id)
                recovered += 1
        return recovered

    @classmethod
    async def reconcile_stale_register_batches(cls, *, limit: int = 20) -> int:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    """
                    SELECT batch_id, status, updated_at
                    FROM batch_tasks
                    WHERE task_type = 'register'
                      AND status IN ('pending', 'running')
                      AND updated_at <= datetime('now', :stale_modifier)
                    ORDER BY updated_at ASC
                    LIMIT :limit
                    """
                ),
                {
                    'stale_modifier': f'-{int(cls._STALE_BATCH_TASK_SECONDS)} seconds',
                    'limit': int(limit),
                },
            )
            rows = result.fetchall()

        reconciled_count = 0
        service = cls(db=None)  # type: ignore[arg-type]
        for batch_id, status, updated_at in rows:
            try:
                reconciled = await service._reconcile_stale_batch_if_needed(
                    batch_id=str(batch_id),
                    status=str(status),
                    updated_at=updated_at,
                )
            except Exception as exc:
                logger.warning("启动恢复批量注册任务失败: batch_id=%s error=%s", batch_id, exc)
                continue
            if reconciled:
                reconciled_count += 1
        return reconciled_count

    async def get_batch_task_status(self, batch_id: str) -> Optional[Dict[str, Any]]:
        cached = await cache_service.get_batch_progress(batch_id)
        if cached:
            cached.setdefault('flow_steps', get_registration_flow_steps())
            cached_status = str(cached.get('status') or '').strip().lower()
            if cached_status not in {'pending', 'running'} or self._has_active_worker(batch_id) or self.db is None:
                return cached
            await cache_service.delete(f'batch:progress:{batch_id}')

        result = await self.db.execute(
            text(
                """
                SELECT batch_id, task_type, total_count, success_count, failed_count,
                       running_count, progress_percentage, status, summary, created_at, started_at, completed_at, updated_at
                FROM batch_tasks
                WHERE batch_id = :batch_id
                """
            ),
            {'batch_id': batch_id},
        )
        row = result.fetchone()
        if not row:
            return None

        reconciled = await self._reconcile_stale_batch_if_needed(
            batch_id=batch_id,
            status=row[7],
            updated_at=row[12],
        )
        if reconciled:
            result = await self.db.execute(
                text(
                    """
                    SELECT batch_id, task_type, total_count, success_count, failed_count,
                           running_count, progress_percentage, status, summary, created_at, started_at, completed_at, updated_at
                    FROM batch_tasks
                    WHERE batch_id = :batch_id
                    """
                ),
                {'batch_id': batch_id},
            )
            row = result.fetchone()
            if not row:
                return None

        task_status = {
            'batch_id': row[0],
            'task_type': row[1],
            'total_count': row[2],
            'success_count': row[3],
            'failed_count': row[4],
            'running_count': row[5],
            'progress_percentage': float(row[6]) if row[6] else 0,
            'status': row[7],
            'summary': row[8],
            'created_at': self._serialize_datetime(row[9]),
            'started_at': self._serialize_datetime(row[10]),
            'completed_at': self._serialize_datetime(row[11]),
            'updated_at': self._serialize_datetime(row[12]),
            'flow_steps': get_registration_flow_steps(),
        }
        await cache_service.cache_batch_progress(batch_id, task_status)
        return task_status


async def run_batch_register_task(batch_id: str, device_ids: List[int], config: Dict[str, Any]) -> None:
    """Run a batch-register task from the service layer so runners can be tracked."""
    async with AsyncSessionLocal() as session:
        batch_service = BatchRegisterService(session)
        devices = []
        for device_id in device_ids:
            device = await DeviceManager.get_device(session, int(device_id))
            if device:
                devices.append(device)

        if not devices:
            logger.warning("批量注册后台执行跳过，未找到设备: batch_id={}", batch_id)
            await batch_service._update_batch_status(batch_id, 'failed', success_count=0, failed_count=0)
            return

        await batch_service.execute_batch_register(batch_id, devices, config)


async def start_batch_register_reconcile_scheduler() -> None:
    settings = get_settings()
    if not bool(getattr(settings, "BATCH_REGISTER_STALE_RECONCILE_ENABLED", True)):
        while True:
            await asyncio.sleep(3600)

    startup_delay_seconds = max(
        int(getattr(settings, "BATCH_REGISTER_STALE_RECONCILE_STARTUP_DELAY_SECONDS", 20) or 20),
        0,
    )
    interval_seconds = max(
        int(getattr(settings, "BATCH_REGISTER_STALE_RECONCILE_INTERVAL_SECONDS", 60) or 60),
        15,
    )
    await asyncio.sleep(startup_delay_seconds)

    while True:
        try:
            recovered_running = await BatchRegisterService.recover_interrupted_batches()
            if recovered_running:
                logger.warning("批量注册中断任务已自动接回: {}", recovered_running)
            recovered = await BatchRegisterService.reconcile_stale_register_batches()
            if recovered:
                logger.warning("批量注册悬挂任务巡检已收口: {}", recovered)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            logger.warning("批量注册悬挂任务巡检失败: {}", exc)
        await asyncio.sleep(interval_seconds)
