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
from app.services.xhs_proxy_reuse_guard import XHSProxyReuseGuard
from app.services.xhs_registration_observability import get_registration_flow_steps
from app.services.xhs_registration_pipeline import XHSRegistrationPipeline
from app.services.xhs_registration_runner import normalize_device
from app.services.xhs_slot_proxy_binding_service import XHSSlotProxyBindingService


class BatchRegisterService:
    """批量注册服务。"""

    _ACTIVE_BATCH_TASKS: Dict[str, List[asyncio.Task]] = {}
    _CANCEL_REQUESTED_BATCHES: set[str] = set()
    _STALE_BATCH_TASK_SECONDS = 300
    _PROJECT_ROOT = Path(__file__).resolve().parents[3]
    _DEFAULT_PROXY_TARGET_REGIONS = ['江苏省', '浙江省', '上海市']
    _DEFAULT_PROXY_CITIES_BY_REGION = {
        '江苏省': ['南京市', '苏州市', '无锡市', '常州市', '南通市'],
        '浙江省': ['杭州市', '宁波市', '温州市', '嘉兴市', '绍兴市'],
        '上海市': ['上海市'],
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
        if not region_pool:
            region_pool = list(cls._DEFAULT_PROXY_TARGET_REGIONS)
        if not region_pool:
            return

        selected_region = random.choice(region_pool) if len(region_pool) > 1 else region_pool[0]
        pipeline_config['proxy_target_region'] = [selected_region]
        pipeline_config['selected_proxy_region'] = selected_region
        if not str(pipeline_config.get('canghaiip_exchange_area_name') or '').strip():
            pipeline_config['canghaiip_exchange_area_name'] = selected_region

        provided_city_pool = cls._normalize_text_list(
            pipeline_config.get('proxy_target_city') or pipeline_config.get('proxy_city')
        )
        region_city_pool = list(cls._DEFAULT_PROXY_CITIES_BY_REGION.get(selected_region) or [])
        if provided_city_pool:
            matched_region_cities = [city for city in provided_city_pool if not region_city_pool or city in region_city_pool]
            city_pool = matched_region_cities or provided_city_pool
        else:
            city_pool = region_city_pool

        if city_pool:
            selected_city = random.choice(city_pool) if len(city_pool) > 1 else city_pool[0]
            pipeline_config['proxy_target_city'] = [selected_city]
            pipeline_config['selected_proxy_city'] = selected_city
            pipeline_config['selected_proxy_city_is_explicit'] = bool(provided_city_pool)
            if not str(pipeline_config.get('canghaiip_exchange_prefer_keyword') or '').strip():
                pipeline_config['canghaiip_exchange_prefer_keyword'] = selected_city
            if 'proxy_city_fallback_to_region' not in pipeline_config:
                pipeline_config['proxy_city_fallback_to_region'] = not bool(provided_city_pool)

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
                if bool(config.get('benfuip_live_exchange')):
                    ipids = cls._normalize_text_list(config.get('benfuip_ipids'))
                    if not ipids:
                        raise ValueError('奔富实时换线必须提供至少一个 benfuip_ipid')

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
        if workflow_mode != 'fresh_cloud':
            return f"{batch_id}-device-{device.get('id') or device.get('device_name') or 'device'}"

        plan = dict(account_plan or {})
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
        await self._append_task_step_log(
            batch_id,
            device_id,
            stage='auto_recovery',
            status='running',
            progress=max(progress, 5),
            message=recovery_message,
            payload={
                'attempt_index': attempt_index,
                'max_attempts': max_attempts,
                'classification': classification,
                'target_name': str((target or {}).get('device_name') or ((target or {}).get('cloud') or {}).get('name') or device_name),
                'failed_stage': stage,
            },
        )
        await self._update_task_progress(batch_id, device_id, 'running', max(progress, 5), recovery_message)
        await push_task_progress_update(batch_id, {
            'device_id': device_id,
            'device_name': device_name,
            'status': 'running',
            'progress': max(progress, 5),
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
        registered_cloud_protected = bool(cloud_name and is_registered_cloud(cloud_name))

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
        for task in active_tasks:
            if not task.done():
                task.cancel()
        return bool(active_tasks)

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
        return any(not task.done() for task in cls._ACTIVE_BATCH_TASKS.get(str(batch_id), []))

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
            if 1 <= index_num <= 7 and index_num not in indexes:
                indexes.append(index_num)
        if not indexes and config.get('accounts'):
            indexes = list(range(1, min(len(config.get('accounts') or []), 7) + 1))
        return indexes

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
            device_name = str(raw.get('device_name') or f'导入坑位 {target_index} · 第 {wave_index} 波 · 账号 {account_index}').strip()

            raw['plan_key'] = plan_key
            raw['account_index'] = account_index
            raw['target_index'] = target_index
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
        reuse_existing_registered = bool(base_config.get('allow_reuse_registered_cloud'))
        resume_default = not (workflow_mode != 'fresh_cloud' and reuse_existing_registered)
        pipeline_config['resume_enabled'] = bool(base_config.get('resume_enabled', resume_default))
        target_index: Optional[int] = None
        if workflow_mode == 'fresh_cloud':
            fresh_cloud = dict(base_config.get('fresh_cloud') or {})
            pipeline_config.update(
                {
                    key: deepcopy(value)
                    for key, value in fresh_cloud.items()
                    if key != 'target_indexes'
                }
            )
            pipeline_config['use_fresh_cloud'] = True
            target_index = (
                account_plan or {}
            ).get('target_index') or device.get('target_index')
            if target_index is None:
                raise RuntimeError('fresh cloud 任务缺少 target_index')
            pipeline_config['target_index'] = int(target_index)
            if bool(pipeline_config.get('assign_proxy_before_register')):
                pipeline_config.setdefault('allow_proxy_fallback_without_speedtest', False)
        else:
            pipeline_config['use_fresh_cloud'] = False
            raw_target_index = device.get('target_index')
            try:
                target_index = int(raw_target_index) if raw_target_index not in (None, '') else None
            except Exception:
                target_index = None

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
            if str(pipeline_config.get('proxy_provider') or 'benfuip').strip().lower() == 'canghaiip':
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
        merged_publish = self._merge_stage_plan(
            defaults.get('post_register_publish'),
            account_plan.get('publish'),
        )
        merged_nurture = self._merge_stage_plan(
            defaults.get('post_register_nurture'),
            account_plan.get('nurture'),
        )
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
            safe_parallel = min(multi_slot_target_count, 2)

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

        cancelled_count = sum(1 for item in normalized_results if item.get('cancelled'))
        success_count = sum(1 for item in normalized_results if item.get('success'))
        failed_count = sum(1 for item in normalized_results if not item.get('success') and not item.get('cancelled'))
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
        bootstrap_message = '准备导入并启动新云机' if workflow_mode == 'fresh_cloud' else '准备启动注册脚本'
        await self._update_task_progress(batch_id, device_id, 'running', 3, bootstrap_message)
        await self._append_task_step_log(
            batch_id,
            device_id,
            stage='bootstrap',
            status='running',
            progress=3,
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
            progress = int(event.get('progress') or self._device_progress_cache.get((batch_id, device_id), 0))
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
                mapped_status = 'failed' if event.get('status') == 'failed' else ('success' if progress >= 100 else 'running')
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
                await self._update_task_progress(batch_id, device_id, mapped_status, progress, message)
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
                await self._update_task_progress(batch_id, device_id, 'running', progress, message)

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
                await self._append_task_step_log(
                    batch_id,
                    device_id,
                    stage='attempt',
                    status='running',
                    progress=max(self._device_progress_cache.get((batch_id, device_id), 3), 3),
                    message=attempt_message,
                    payload={'attempt_index': attempt_index, 'max_attempts': max_attempts},
                )
                await self._update_task_progress(
                    batch_id,
                    device_id,
                    'running',
                    max(self._device_progress_cache.get((batch_id, device_id), 3), 3),
                    attempt_message,
                )
                await push_task_progress_update(batch_id, {
                    'device_id': device_id,
                    'device_name': device_name,
                    'status': 'running',
                    'progress': max(self._device_progress_cache.get((batch_id, device_id), 3), 3),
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
        preferred_name = (
            str(registration.get('xhs_user_id') or '').strip()
            or str(((target.get('cloud') or {}).get('name') or target.get('device_name') or '')).strip()
            or str(fallback_name or '').strip()
        )
        if not preferred_name:
            return str(fallback_name or '').strip()

        async with AsyncSessionLocal() as db:
            await DeviceManager.update_device(
                db,
                device_id,
                {
                    'device_name': preferred_name,
                },
            )
        return preferred_name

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
            await db.commit()
            await cache_service.delete(f'batch:progress:{batch_id}')

    async def _update_task_progress(
        self,
        batch_id: str,
        device_id: int,
        status: str,
        progress: int,
        message: str = '',
    ):
        async with AsyncSessionLocal() as db:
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
            await self._refresh_batch_counters(db, batch_id)
            await db.commit()
            await cache_service.delete(f'batch:progress:{batch_id}')

    async def _refresh_batch_counters(self, db: AsyncSession, batch_id: str):
        result = await db.execute(
            text(
                """
                SELECT
                    COUNT(*) AS total_count,
                    SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS success_count,
                    SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_count,
                    SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END) AS running_count,
                    AVG(COALESCE(progress, 0)) AS progress_percentage
                FROM task_progress
                WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                """
            ),
            {'batch_id': batch_id},
        )
        row = result.fetchone()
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
                'progress_percentage': float(row[4]) if row and row[4] is not None else 0,
            },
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
        if idle_seconds < self._STALE_BATCH_TASK_SECONDS:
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

            running_rows_result = await db.execute(
                text(
                    """
                    SELECT device_id, progress, message
                    FROM task_progress
                    WHERE task_id = :task_id AND status IN ('pending', 'running')
                    """
                ),
                {'task_id': task_id},
            )
            running_rows = running_rows_result.fetchall()
            if not running_rows:
                return False

            for device_id, progress, previous_message in running_rows:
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

            await db.execute(
                text(
                    """
                    UPDATE batch_tasks
                    SET status = 'failed',
                        failed_count = (
                            SELECT COUNT(*) FROM task_progress
                            WHERE task_id = :task_id AND status = 'failed'
                        ),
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
                    'summary_marker': '任务长时间无更新，已自动失败，可补跑',
                },
            )
            await db.commit()

        await cache_service.delete(f'batch:progress:{batch_id}')
        logger.warning("检测到批量注册任务长时间无更新，已自动标记失败: batch_id=%s", batch_id)
        return True

    async def get_batch_task_status(self, batch_id: str) -> Optional[Dict[str, Any]]:
        cached = await cache_service.get_batch_progress(batch_id)
        if cached:
            cached.setdefault('flow_steps', get_registration_flow_steps())
            return cached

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
            'flow_steps': get_registration_flow_steps(),
        }
        await cache_service.cache_batch_progress(batch_id, task_status)
        return task_status
