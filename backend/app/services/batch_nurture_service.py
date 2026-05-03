from __future__ import annotations

import asyncio
import contextlib
from contextlib import AsyncExitStack, asynccontextmanager
import ipaddress
import json
import re
import time
from urllib.parse import urlparse
import uuid
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from tenacity import RetryError

from app.api.v1.websocket import push_task_progress_update
from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models.account import Account
from app.models.cloud_instance import CloudInstance
from app.models.device import Device
from app.models.slot import Slot
from app.services.account_profile_observation_service import AccountProfileObservationService
from app.services.account_overview_service import AccountOverviewService
from app.services.benfuip_api import build_benfuip_client_from_settings
from app.services.cache_service import cache_service
from app.services.canghaiip_api import build_canghaiip_client_from_settings
from app.services.moyunteng_host_api import MoyuntengHostAPI
from app.services.moyunteng_endpoint_resolver import resolve_device_host, resolve_host_api_config
from app.services.moyunteng_v3_client import MoyuntengV3Client
from app.services.proxy_order_lease_service import ProxyOrderLeaseService
from app.services.xhs_nurture_runner import (
    XHSNurtureOptions,
    XHSNurtureRuntime,
    XHSNurtureSearchTask,
    preflight_nurture_runtime,
    run_nurture,
)
from app.services.xhs_proxy_reuse_guard import XHSProxyReuseGuard
from app.services.xhs_registration_pipeline import XHSRegistrationPipeline
from app.services.xhs_slot_proxy_binding_service import XHSSlotProxyBindingService


NURTURE_FLOW_STEPS: list[dict[str, Any]] = [
    {'id': 'prepare_target', 'label': '准备云机', 'progress': 8, 'description': '确认账号绑定的云机和坑位可用，并启动目标云机。'},
    {'id': 'switch_proxy', 'label': '切换新 IP', 'progress': 24, 'description': '优先复用当前有效旧 IP；若需换新，则按同市优先、同省兜底并结合带宽/测速选代理。'},
    {'id': 'sync_fingerprint', 'label': '同步定位指纹', 'progress': 34, 'description': '把定位和基础指纹同步到代理所在地区，降低行为突兀感。'},
    {'id': 'launch_nurture', 'label': '启动养号脚本', 'progress': 48, 'description': '打开小红书，并按主页信息流或搜索流执行养号浏览。'},
    {'id': 'nurture_iterations', 'label': '执行养号浏览', 'progress': 78, 'description': '逐轮执行主页信息流浏览或搜索浏览，并记录每一轮结果。'},
    {'id': 'profile_audit', 'label': '校验资料', 'progress': 92, 'description': '采集当前主页昵称、小红书号和头像展示状态，并与账号资料做轻量核对。'},
    {'id': 'finalize', 'label': '完成收尾', 'progress': 100, 'description': '汇总 IP、互动结果、最终资料与日志路径。'},
]


class BatchNurtureService:
    _ACTIVE_BATCH_TASKS: Dict[str, List[asyncio.Task]] = {}
    _CANCEL_REQUESTED_BATCHES: set[str] = set()
    _STALE_BATCH_TASK_SECONDS = 300
    _RESOURCE_LOCKS: Dict[str, asyncio.Lock] = {}
    _ACTIVE_PROXY_IP_RESERVATIONS: Dict[str, str] = {}
    _PROXY_OLD_IP_COOLDOWN_SECONDS = 900

    def __init__(self, db: AsyncSession):
        self.db = db
        self.settings = get_settings()
        host_api_config = resolve_host_api_config(
            timeout=max(int(self.settings.MYT_HOST_API_TIMEOUT or 20), 20),
            prefer_lan=True,
        )
        self.host_api = MoyuntengHostAPI(
            host_api_config.base_url,
            timeout=int(host_api_config.timeout),
        )
        self._task_progress_id_cache: Dict[tuple[str, int], int] = {}
        self._account_progress_cache: Dict[tuple[str, int], int] = {}

    async def close(self) -> None:
        await self.host_api.close()

    @staticmethod
    def get_flow_steps() -> list[dict[str, Any]]:
        return deepcopy(NURTURE_FLOW_STEPS)

    @staticmethod
    def _serialize_datetime(value: Any) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            try:
                return datetime.fromisoformat(text.replace(' ', 'T')).isoformat()
            except Exception:
                return text
        if hasattr(value, 'isoformat'):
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
        if isinstance(value, datetime) or hasattr(value, 'isoformat'):
            serialized = cls._serialize_datetime(value)
            return serialized if serialized is not None else str(value)
        if hasattr(value, 'model_dump'):
            try:
                return value.model_dump()
            except Exception:
                return str(value)
        if hasattr(value, '_asdict'):
            try:
                return value._asdict()
            except Exception:
                return str(value)
        if hasattr(value, '__dict__'):
            try:
                return {
                    key: item
                    for key, item in vars(value).items()
                    if not key.startswith('_')
                }
            except Exception:
                return str(value)
        return str(value)

    @classmethod
    def _proxy_old_ip_cooldown_key(cls, order_id: int) -> str:
        return f"nurture:proxy-old-ip-cooldown:{int(order_id)}"

    @staticmethod
    def _is_old_ip_exchange_error(error_text: Any) -> bool:
        lowered = str(error_text or '').strip().lower()
        return any(
            marker in lowered
            for marker in (
                '调换后仍返回旧 ip',
                '同地区调换后仍返回旧 ip',
                '都不是新 ip',
            )
        )

    @staticmethod
    def _is_running_cloud_order_occupied_error(error_text: Any) -> bool:
        lowered = str(error_text or '').strip().lower()
        return any(
            marker in lowered
            for marker in (
                '当前沧海 order 的代理仍被运行中的云机占用',
                'order 的代理仍被运行中的云机占用',
                'running='
            )
        )

    @staticmethod
    def _find_local_xhs_app_backups(cloud_name: Any, *, limit: int = 3) -> List[str]:
        normalized = str(cloud_name or '').strip()
        if not normalized:
            return []
        backup_root = Path(__file__).resolve().parents[3] / 'run-logs' / 'xhs-app-backups'
        if not backup_root.exists():
            return []
        matches: List[Path] = []
        for pattern in (f'{normalized}-xhs-app-*.tar.gz', f'{normalized}-xhs-app-*.tgz'):
            matches.extend(backup_root.glob(pattern))
        if not matches:
            return []
        matches = sorted(matches, key=lambda path: path.stat().st_mtime, reverse=True)
        return [str(path.resolve()) for path in matches[: max(1, int(limit))]]

    async def _get_proxy_old_ip_cooldown(self, order_id: int) -> Optional[Dict[str, Any]]:
        if int(order_id or 0) <= 0:
            return None
        payload = await cache_service.get(self._proxy_old_ip_cooldown_key(int(order_id)))
        return payload if isinstance(payload, dict) else None

    async def _set_proxy_old_ip_cooldown(
        self,
        order_id: int,
        *,
        batch_id: str,
        account_id: int,
        previous_proxy_ip: str = '',
        current_ip: str = '',
        reason: str = '',
        ttl_seconds: Optional[int] = None,
    ) -> None:
        normalized_order_id = int(order_id or 0)
        if normalized_order_id <= 0:
            return
        payload = {
            'order_id': normalized_order_id,
            'batch_id': str(batch_id or '').strip(),
            'account_id': int(account_id or 0),
            'previous_proxy_ip': str(previous_proxy_ip or '').strip(),
            'current_ip': str(current_ip or '').strip(),
            'reason': str(reason or '').strip(),
            'created_at': datetime.now().isoformat(timespec='seconds'),
        }
        await cache_service.set(
            self._proxy_old_ip_cooldown_key(normalized_order_id),
            payload,
            ttl=int(ttl_seconds or self._PROXY_OLD_IP_COOLDOWN_SECONDS),
        )

    async def _clear_proxy_old_ip_cooldown(self, order_id: int) -> None:
        normalized_order_id = int(order_id or 0)
        if normalized_order_id <= 0:
            return
        await cache_service.delete(self._proxy_old_ip_cooldown_key(normalized_order_id))

    @staticmethod
    def _parse_runtime_proxy_addr(addr: Any) -> Dict[str, Any]:
        text_value = str(addr or '').strip()
        if not text_value:
            return {}
        candidate = text_value if '://' in text_value else f'socks5://{text_value}'
        parsed = urlparse(candidate)
        host = str(parsed.hostname or '').strip()
        if not host:
            return {}
        try:
            port = int(parsed.port or 0)
        except Exception:
            port = 0
        return {
            'scheme': str(parsed.scheme or '').strip().lower() or 'socks5',
            'ip': host,
            'port': port or None,
            'username': parsed.username or '',
            'password': parsed.password or '',
            'addr': text_value,
        }

    async def _query_runtime_active_proxy(self, runtime_target: Dict[str, Any]) -> Dict[str, Any]:
        runtime_target = self._normalize_runtime_target_host(runtime_target, preferred_port=runtime_target.get('api_port'))
        host_ip = str(runtime_target.get('host_ip') or '').strip()
        api_port = runtime_target.get('api_port')
        if not host_ip or not api_port:
            return {}
        client = MoyuntengV3Client(host_ip, int(api_port), timeout=10)
        try:
            payload = await asyncio.to_thread(client.query_proxy_status)
        finally:
            client.close()
        try:
            state = int(((payload.get('data') or {}).get('status') or payload.get('status') or 0))
        except Exception:
            state = 0
        if state not in {1, 2}:
            return {}
        active = self._parse_runtime_proxy_addr((payload.get('data') or {}).get('addr') or payload.get('addr'))
        if not active:
            return {}
        active['status_result'] = payload
        return active

    async def _resolve_benfuip_ipids(self, config: Dict[str, Any]) -> List[str]:
        configured = self._normalize_text_list(config.get('benfuip_ipids'))
        if configured:
            return configured
        proxy_type = str(
            config.get('benfuip_proxy_type')
            or config.get('proxy_protocol')
            or self.settings.BENFUIP_PROXY_TYPE
            or 'socks5'
        ).strip().lower()
        client = build_benfuip_client_from_settings(self.settings, config)
        try:
            lines = await asyncio.to_thread(client.list_lines, pt=proxy_type)
        finally:
            client.close()
        discovered: List[str] = []
        for item in lines or []:
            ipid = str((item or {}).get('ipid') or '').strip()
            if ipid and ipid not in discovered:
                discovered.append(ipid)
        if not discovered:
            raise RuntimeError('未找到可用的奔富线路')
        return discovered

    @staticmethod
    def _is_proxy_quota_exhausted_error(error_text: Any) -> bool:
        lowered = str(error_text or '').strip().lower()
        return any(
            marker in lowered
            for marker in (
                '月卡调换额度已用完',
                '次月重置',
                '额度已用尽',
                'quota',
            )
        )

    async def _pause_batch_for_proxy_quota(
        self,
        *,
        batch_id: str,
        account_id: int,
        device_id: Optional[int],
        error_text: str,
    ) -> None:
        pause_message = f'代理额度已用尽，批次已暂停：{str(error_text or "").strip()}'
        async with AsyncSessionLocal() as db:
            await db.execute(
                text(
                    """
                    UPDATE batch_tasks
                    SET status = 'cancelled',
                        summary = :summary,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE batch_id = :batch_id
                    """
                ),
                {
                    'batch_id': batch_id,
                    'summary': pause_message[:500],
                },
            )
            await db.commit()
        await cache_service.delete(f'batch:progress:{batch_id}')
        self.request_cancel(batch_id, exclude_current=True)
        await self._append_task_log(
            batch_id=batch_id,
            account_id=account_id,
            device_id=device_id,
            stage='switch_proxy',
            status='warning',
            progress=max(self._account_progress_cache.get((batch_id, int(account_id)), 0), 1),
            message=pause_message,
            payload={
                'pause_reason': 'proxy_quota_exhausted',
                'error': str(error_text or '').strip(),
            },
        )
        await push_task_progress_update(batch_id, {
            'batch_id': batch_id,
            'status': 'cancelled',
            'task_type': 'nurture',
            'message': pause_message,
            'pause_reason': 'proxy_quota_exhausted',
            'account_id': int(account_id),
            'device_id': int(device_id) if device_id else None,
            'flow_steps': self.get_flow_steps(),
        })

    def _resolve_target_host_ip(self, target: Dict[str, Any], preferred_port: Any = None) -> str:
        raw_host_ip = str(target.get('host_ip') or self.settings.MYT_HOST_IP or '').strip()
        port = preferred_port
        if port in (None, ''):
            port = target.get('api_port') or target.get('adb_port')
        try:
            resolved = resolve_device_host(raw_host_ip, int(port) if port not in (None, '') else None)
        except Exception:
            resolved = raw_host_ip
        return str(resolved or raw_host_ip or '').strip()

    def _normalize_runtime_target_host(self, target: Dict[str, Any], preferred_port: Any = None) -> Dict[str, Any]:
        normalized = dict(target or {})
        source_host_ip = str(normalized.get('host_ip') or '').strip()
        original_source_host_ip = str(normalized.get('source_host_ip') or '').strip()
        resolved_host_ip = self._resolve_target_host_ip(normalized, preferred_port=preferred_port)
        # Once a nurture runtime has been resolved onto the LAN, keep using it
        # during restart/retry preflight instead of bouncing back to the legacy
        # public host while the ADB port is still warming up.
        preferred_private_host = ''
        for candidate in (source_host_ip, original_source_host_ip):
            if candidate and self._is_private_like_ip(candidate):
                preferred_private_host = candidate
                break
        if (
            preferred_private_host
            and resolved_host_ip
            and not self._is_private_like_ip(resolved_host_ip)
        ):
            resolved_host_ip = preferred_private_host
        if resolved_host_ip:
            normalized['host_ip'] = resolved_host_ip
        if source_host_ip and source_host_ip != resolved_host_ip:
            normalized['source_host_ip'] = source_host_ip
        return normalized

    @staticmethod
    def _normalize_proxy_provider(value: Any) -> str:
        provider = str(value or '').strip().lower() or 'benfuip'
        return provider if provider in {'benfuip', 'canghaiip'} else 'benfuip'

    @classmethod
    def _proxy_provider_label(cls, value: Any) -> str:
        provider = cls._normalize_proxy_provider(value)
        return '奔富' if provider == 'benfuip' else '沧海'

    @classmethod
    def _make_json_safe(cls, value: Any) -> Any:
        if value is None:
            return None
        if isinstance(value, (str, int, float, bool)):
            return value
        if isinstance(value, Path):
            return str(value)
        if isinstance(value, dict):
            return {str(key): cls._make_json_safe(item) for key, item in value.items()}
        if isinstance(value, (list, tuple, set)):
            return [cls._make_json_safe(item) for item in value]
        if isinstance(value, datetime) or hasattr(value, 'isoformat'):
            serialized = cls._serialize_datetime(value)
            return serialized if serialized is not None else str(value)
        if hasattr(value, 'model_dump'):
            try:
                return cls._make_json_safe(value.model_dump())
            except Exception:
                return str(value)
        if hasattr(value, '_asdict'):
            try:
                return cls._make_json_safe(value._asdict())
            except Exception:
                return str(value)
        if hasattr(value, '__dict__'):
            try:
                return cls._make_json_safe(
                    {
                        key: item
                        for key, item in vars(value).items()
                        if not key.startswith('_')
                    }
                )
            except Exception:
                return str(value)
        return str(value)

    @classmethod
    def _dump_json(cls, value: Any) -> str:
        return json.dumps(cls._make_json_safe(value), ensure_ascii=False, default=cls._json_default)

    @classmethod
    def _parse_datetime(cls, value: Any) -> Optional[datetime]:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value
        text_value = str(value).strip()
        if not text_value:
            return None
        for candidate in (text_value, text_value.replace(' ', 'T')):
            try:
                return datetime.fromisoformat(candidate)
            except Exception:
                continue
        return None

    @staticmethod
    def _strip_leading_sequence_marker(value: Any) -> str:
        text_value = str(value or '').strip()
        if not text_value:
            return ''
        return re.sub(r'^\s*(?:第\s*\d+\s*[条项个]?\s*[:：.\-、，)]*|\d+\s*[.\-—_、，,;；:：\)\]】）>]+\s*)', '', text_value).strip()

    @staticmethod
    def _normalize_text_list(value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, str):
            parts = [item.strip() for item in value.replace('\n', ',').split(',')]
        elif isinstance(value, (list, tuple, set)):
            parts = [str(item).strip() for item in value]
        else:
            parts = [str(value).strip()]
        result: List[str] = []
        for item in parts:
            item = BatchNurtureService._strip_leading_sequence_marker(item)
            if item and item not in result:
                result.append(item)
        return result

    @classmethod
    def _normalize_comment_pool(cls, config: Dict[str, Any]) -> List[str]:
        return cls._normalize_text_list(
            config.get('comment_pool')
            or config.get('comment_pool_text')
            or config.get('comments')
        )

    @classmethod
    def _normalize_random_search_keywords(cls, config: Dict[str, Any]) -> List[str]:
        return cls._normalize_text_list(
            config.get('random_search_keywords')
            or config.get('random_search_keyword_text')
            or config.get('random_keywords')
        )

    @staticmethod
    def _normalize_browse_entry_mode(value: Any) -> str:
        normalized = str(value or '').strip().lower()
        if normalized in {'home_feed', 'homefeed', 'home', 'feed', 'homepage', '首页', '信息流'}:
            return 'home_feed'
        return 'search'

    @classmethod
    def _uses_home_feed_browse_mode(cls, config: Dict[str, Any]) -> bool:
        return (
            bool(config.get('browse_only', False))
            and cls._normalize_browse_entry_mode(config.get('browse_entry_mode')) == 'home_feed'
        )

    @classmethod
    def _merge_search_task_bucket(
        cls,
        bucket: Dict[str, Dict[str, Any]],
        *,
        keyword: Any,
        target_users: Any = None,
        note_title_keywords: Any = None,
    ) -> None:
        keyword_text = cls._strip_leading_sequence_marker(keyword)
        if not keyword_text:
            return
        task = bucket.setdefault(
            keyword_text,
            {
                'keyword': keyword_text,
                'target_users': [],
                'note_title_keywords': [],
            },
        )
        for user in cls._normalize_text_list(target_users):
            if user not in task['target_users']:
                task['target_users'].append(user)
        for item in cls._normalize_text_list(note_title_keywords):
            if item not in task['note_title_keywords']:
                task['note_title_keywords'].append(item)

    @classmethod
    def _parse_search_task_text(cls, value: Any) -> List[Dict[str, Any]]:
        text_value = str(value or '').strip()
        if not text_value:
            return []

        bucket: Dict[str, Dict[str, Any]] = {}
        current_keyword = ''
        for raw_line in re.split(r'[\r\n]+', text_value):
            line = re.sub(r'^[\s\d\.\-—_、，,;；:：\)\]】）>]+', '', str(raw_line or '').strip())
            if not line:
                continue

            keyword_header = re.match(r'^(?:搜索词|关键词|关键字)\s*[:：]\s*(.+)$', line, flags=re.IGNORECASE)
            if keyword_header:
                current_keyword = str(keyword_header.group(1) or '').strip()
                cls._merge_search_task_bucket(bucket, keyword=current_keyword)
                continue

            title_header = re.match(
                r'^(?:标题关键词|笔记标题关键词|笔记标题|标题)\s*[:：]\s*(.+)$',
                line,
                flags=re.IGNORECASE,
            )
            if title_header and current_keyword:
                cls._merge_search_task_bucket(
                    bucket,
                    keyword=current_keyword,
                    note_title_keywords=title_header.group(1),
                )
                continue

            if current_keyword:
                cls._merge_search_task_bucket(bucket, keyword=current_keyword, target_users=line)
                continue

            segments = [segment.strip() for segment in re.split(r'[|｜丨]+', line) if segment and str(segment).strip()]
            if len(segments) >= 2:
                current_keyword = segments[0]
                cls._merge_search_task_bucket(
                    bucket,
                    keyword=current_keyword,
                    target_users=segments[1],
                    note_title_keywords='，'.join(segments[2:]) if len(segments) > 2 else None,
                )
                continue

            if not current_keyword:
                current_keyword = line
                cls._merge_search_task_bucket(bucket, keyword=current_keyword)

        return [
            task for task in bucket.values()
            if task.get('keyword')
        ]

    @staticmethod
    def _coerce_int(value: Any, default: int, *, minimum: int = 0) -> int:
        try:
            normalized = int(value)
        except (TypeError, ValueError):
            normalized = default
        return max(minimum, normalized)

    @staticmethod
    def _coerce_float(value: Any, default: float, *, minimum: float = 0.0) -> float:
        try:
            normalized = float(value)
        except (TypeError, ValueError):
            normalized = default
        return max(minimum, normalized)

    @staticmethod
    def _clean_profile_field(value: Any) -> str:
        return str(value or '').strip()

    @classmethod
    def _build_profile_audit_payload(
        cls,
        *,
        account_snapshot: Dict[str, Any],
        target: Dict[str, Any],
        final_profile: Dict[str, Any],
    ) -> Dict[str, Any]:
        nickname_candidates: List[str] = []
        for raw in (
            account_snapshot.get('display_name'),
            account_snapshot.get('nickname'),
            target.get('nickname'),
            target.get('account_name'),
        ):
            text_value = cls._clean_profile_field(raw)
            if text_value and text_value not in nickname_candidates:
                nickname_candidates.append(text_value)

        expected_xhs_user_id = cls._clean_profile_field(
            account_snapshot.get('xhs_user_id') or target.get('xhs_user_id')
        )
        observed_nickname = cls._clean_profile_field(final_profile.get('nickname'))
        observed_xhs_user_id = cls._clean_profile_field(final_profile.get('xhs_user_id'))
        avatar_desc = cls._clean_profile_field(final_profile.get('avatar_desc'))
        collect_warning = cls._clean_profile_field(final_profile.get('_collect_warning'))
        has_avatar_reference = bool(
            cls._clean_profile_field(account_snapshot.get('avatar_url'))
            or cls._clean_profile_field(account_snapshot.get('avatar_local_path'))
        )

        issues: List[str] = []
        warnings: List[str] = []

        if nickname_candidates:
            if not observed_nickname:
                nickname_status = 'missing'
                issues.append('未采集到昵称')
            elif observed_nickname in nickname_candidates:
                nickname_status = 'match'
            else:
                nickname_status = 'mismatch'
                issues.append(
                    f"昵称不一致（期望 {' / '.join(nickname_candidates[:2])}，实际 {observed_nickname}）"
                )
        else:
            if observed_nickname:
                nickname_status = 'observed_only'
            else:
                nickname_status = 'missing'
                warnings.append('账号未配置昵称基准，且本次未采集到昵称')

        if expected_xhs_user_id:
            if not observed_xhs_user_id:
                xhs_user_id_status = 'missing'
                issues.append('未采集到小红书号')
            elif observed_xhs_user_id == expected_xhs_user_id:
                xhs_user_id_status = 'match'
            else:
                xhs_user_id_status = 'mismatch'
                issues.append(
                    f"小红书号不一致（期望 {expected_xhs_user_id}，实际 {observed_xhs_user_id}）"
                )
        else:
            xhs_user_id_status = 'not_configured'

        if avatar_desc:
            avatar_status = 'visible' if has_avatar_reference else 'visible_no_reference'
            if not has_avatar_reference:
                warnings.append('头像已展示，但账号缺少本地头像参考')
        else:
            avatar_status = 'not_detected'
            warnings.append('未识别到头像展示，建议人工复核')

        if collect_warning:
            warnings.append(f'资料采集告警：{collect_warning}')

        if issues:
            overall_status = 'failed'
            summary = f"资料异常：{issues[0]}"
        elif warnings:
            overall_status = 'warning'
            summary = f"资料提醒：{warnings[0]}"
        else:
            ok_parts: List[str] = []
            if nickname_status in {'match', 'observed_only'}:
                ok_parts.append('昵称正常')
            if xhs_user_id_status == 'match':
                ok_parts.append('小红书号一致')
            elif xhs_user_id_status == 'not_configured':
                ok_parts.append('小红书号未配置基准')
            if avatar_status == 'visible':
                ok_parts.append('头像已展示')
            elif avatar_status == 'visible_no_reference':
                ok_parts.append('头像已展示（无参考图）')
            summary = f"资料正常：{'，'.join(ok_parts) or '已完成基础校验'}"
            overall_status = 'ok'

        return {
            'overall_status': overall_status,
            'summary': summary,
            'stage_status': 'success' if overall_status == 'ok' else 'warning',
            'issues': issues,
            'warnings': warnings,
            'nickname_status': nickname_status,
            'expected_nickname_candidates': nickname_candidates,
            'observed_nickname': observed_nickname,
            'xhs_user_id_status': xhs_user_id_status,
            'expected_xhs_user_id': expected_xhs_user_id,
            'observed_xhs_user_id': observed_xhs_user_id,
            'avatar_status': avatar_status,
            'avatar_desc': avatar_desc,
            'has_avatar_reference': has_avatar_reference,
            'collect_warning': collect_warning,
            'audit_mode': 'presence_check',
        }

    @classmethod
    def _coerce_ratio_from_percent(
        cls,
        value: Any,
        *,
        minimum_percent: float = 0.0,
        maximum_percent: float = 100.0,
        default_percent: Optional[float] = None,
    ) -> Optional[float]:
        if value in (None, ''):
            if default_percent is None:
                return None
            value = default_percent
        normalized = cls._coerce_float(value, float(default_percent or 0.0), minimum=minimum_percent)
        normalized = min(normalized, maximum_percent)
        return normalized / 100.0

    @classmethod
    def _describe_exception(cls, exc: BaseException) -> str:
        messages: List[str] = []
        visited: set[int] = set()

        def _collect(current: Optional[BaseException]) -> None:
            if current is None:
                return
            identity = id(current)
            if identity in visited:
                return
            visited.add(identity)

            text_value = str(current).strip() or current.__class__.__name__
            if text_value and text_value not in messages:
                messages.append(text_value)

            if isinstance(current, RetryError):
                last_attempt = getattr(current, 'last_attempt', None)
                nested_exception: Optional[BaseException] = None
                if last_attempt is not None:
                    try:
                        nested_exception = last_attempt.exception()
                    except Exception:
                        nested_exception = None
                if nested_exception is not None and nested_exception is not current:
                    _collect(nested_exception)

            cause = getattr(current, '__cause__', None)
            if isinstance(cause, BaseException) and cause is not current:
                _collect(cause)
            context = getattr(current, '__context__', None)
            if isinstance(context, BaseException) and context is not current:
                _collect(context)

        _collect(exc)
        if not messages:
            return exc.__class__.__name__
        if messages[0].startswith('RetryError[') and len(messages) > 1:
            return f"{messages[1]}（重试后仍失败）"
        return " <- ".join(messages[:3])

    @staticmethod
    def _should_restart_cloud_for_ui_error(error_text: str) -> bool:
        normalized = str(error_text or '').strip().lower()
        if not normalized:
            return False
        markers = [
            'systemui',
            'uiautomator',
            'uiautomation',
            'device not online',
            'wait-for-device',
            '连接云机失败',
            '调用超时',
            '层级',
            'hierarchy',
            '前台与层级不一致',
            '搜索结果恢复失败',
            '搜索结果页恢复失败',
            '重进小红书后搜索失败',
            '任务切换搜索词失败',
            'submit_search_failed_without_restart',
            'shell output invalid',
            "couldn't get focused app",
            'timed out',
        ]
        return any(marker in normalized for marker in markers)

    @staticmethod
    def _should_retry_ui_preflight_locally(error_text: str) -> bool:
        normalized = str(error_text or '').strip().lower()
        if not normalized:
            return False
        markers = [
            'shell output invalid',
            "couldn't get focused app",
            'connect_device',
            '调用超时',
            'timed out',
            'uiautomator',
            '前台与层级不一致',
            'launcher3',
            'systemui',
            '层级',
        ]
        return any(marker in normalized for marker in markers)

    @staticmethod
    def _display_account_name(account: Dict[str, Any]) -> str:
        for key in ('current_name', 'display_name', 'nickname', 'xhs_user_id', 'phone'):
            text_value = str(account.get(key) or '').strip()
            if text_value:
                return text_value
        return f"账号 {account.get('id')}"

    def _collect_target_warnings(self, target: Dict[str, Any], config: Optional[Dict[str, Any]] = None) -> List[str]:
        warnings: List[str] = []
        fallback_regions = self._normalize_text_list((config or {}).get('fallback_target_region'))
        current_ip = str(target.get('current_ip') or '').strip()
        ip_history = [
            str(item).strip()
            for item in (target.get('ip_history') or [])
            if str(item).strip() and not self._is_private_like_ip(str(item).strip())
        ]
        proxy_region = str(target.get('proxy_region') or '').strip()

        current_ip_public = bool(current_ip) and not self._is_private_like_ip(current_ip)
        if not current_ip_public and not ip_history:
            warnings.append('缺少公网 IP 历史，换新 IP 时无法显式排除旧 IP')
        elif not current_ip_public and ip_history:
            warnings.append('当前公网 IP 未识别，将仅按历史 IP 避免复用')

        if not proxy_region:
            if fallback_regions:
                warnings.append(f"缺少历史省份，将使用兜底省份：{fallback_regions[0]}")
            else:
                warnings.append('缺少历史省份，若不配置兜底省份则任务会失败')

        if not target.get('device_id'):
            warnings.append('未识别本地设备绑定，运行时将依赖云机快照')

        return warnings

    def _collect_target_blockers(self, target: Dict[str, Any], config: Optional[Dict[str, Any]] = None) -> List[str]:
        blockers: List[str] = []
        fallback_regions = self._normalize_text_list((config or {}).get('fallback_target_region'))
        if not str(target.get('proxy_region') or '').strip() and not fallback_regions:
            blockers.append('缺少历史省份且未配置兜底省份')
        if target.get('order_id') in (None, ''):
            blockers.append('未绑定可用代理 order')
        if not str(target.get('cloud_name') or '').strip():
            blockers.append('未识别可用云机')
        return blockers

    @staticmethod
    def _is_private_like_ip(value: Any) -> bool:
        text_value = str(value or '').strip()
        if not text_value:
            return True
        try:
            parsed = ipaddress.ip_address(text_value)
        except ValueError:
            return False
        return bool(
            parsed.is_private
            or parsed.is_loopback
            or parsed.is_link_local
            or parsed.is_reserved
            or parsed.is_multicast
            or parsed.is_unspecified
        )

    @classmethod
    def _normalize_proxy_city(cls, value: Any) -> str:
        text_value = str(value or '').strip()
        for suffix in ("省", "市", "自治区", "特别行政区"):
            if text_value.endswith(suffix):
                text_value = text_value[: -len(suffix)]
        return text_value.strip()

    @classmethod
    def _normalize_geo_label(cls, value: Any) -> str:
        text_value = str(value or '').strip()
        for suffix in ("省", "市", "自治区", "特别行政区", "壮族", "回族", "维吾尔"):
            text_value = text_value.replace(suffix, "")
        return re.sub(r"\s+", "", text_value)

    @classmethod
    def _regions_are_compatible(cls, left: Any, right: Any) -> bool:
        left_value = cls._normalize_geo_label(left)
        right_value = cls._normalize_geo_label(right)
        if not left_value or not right_value:
            return True
        return left_value in right_value or right_value in left_value

    @classmethod
    def _resource_key(cls, prefix: str, value: Any) -> Optional[str]:
        text_value = str(value or '').strip()
        if not text_value:
            return None
        return f'{prefix}:{text_value}'

    @classmethod
    def _build_target_resource_keys(cls, target: Dict[str, Any]) -> List[str]:
        keys = [
            cls._resource_key('account', target.get('account_id')),
            cls._resource_key('device', target.get('device_id')),
            cls._resource_key('slot', target.get('slot_index')),
            cls._resource_key('cloud', target.get('cloud_name')),
            cls._resource_key('order', target.get('order_id')),
        ]
        return [item for item in keys if item]

    @classmethod
    def _get_resource_lock(cls, key: str) -> asyncio.Lock:
        lock = cls._RESOURCE_LOCKS.get(key)
        if lock is None:
            lock = asyncio.Lock()
            cls._RESOURCE_LOCKS[key] = lock
        return lock

    @classmethod
    @asynccontextmanager
    async def _acquire_resource_locks(cls, keys: List[str]):
        normalized_keys = sorted({str(item).strip() for item in keys if str(item).strip()})
        acquired: List[asyncio.Lock] = []
        try:
            for key in normalized_keys:
                lock = cls._get_resource_lock(key)
                await lock.acquire()
                acquired.append(lock)
            yield
        finally:
            for lock in reversed(acquired):
                if lock.locked():
                    lock.release()

    @classmethod
    def _proxy_reservation_owner(cls, batch_id: str, account_id: int) -> str:
        return f'{str(batch_id).strip()}:{int(account_id)}'

    @classmethod
    def _reserve_proxy_ip(cls, *, owner: str, proxy_ip: str) -> None:
        text_value = str(proxy_ip or '').strip()
        if not text_value:
            return
        cls._ACTIVE_PROXY_IP_RESERVATIONS[text_value] = owner

    @classmethod
    def _release_proxy_ip(cls, *, owner: str, proxy_ip: Optional[str]) -> None:
        text_value = str(proxy_ip or '').strip()
        if not text_value:
            return
        if cls._ACTIVE_PROXY_IP_RESERVATIONS.get(text_value) == owner:
            cls._ACTIVE_PROXY_IP_RESERVATIONS.pop(text_value, None)

    @classmethod
    def _reserved_proxy_ips(cls, *, exclude_owner: Optional[str] = None) -> List[str]:
        items = list(cls._ACTIVE_PROXY_IP_RESERVATIONS.items())
        return [
            proxy_ip
            for proxy_ip, owner in items
            if proxy_ip and owner and owner != exclude_owner
        ]

    async def _load_account_proxy_history(self, account_id: int, device_id: Optional[int]) -> Dict[str, Any]:
        latest_ip = ''
        latest_region = ''
        latest_city = ''
        latest_order_id: Optional[int] = None
        ip_history: List[str] = []
        observation_result = await self.db.execute(
            text(
                """
                SELECT source, observed_ip, proxy_region, payload_json
                FROM account_profile_observations
                WHERE account_id = :account_id
                ORDER BY observed_at DESC, id DESC
                LIMIT 24
                """
            ),
            {'account_id': int(account_id)},
        )
        for source, observed_ip, proxy_region, payload_json in observation_result.fetchall():
            source_value = str(source or '').strip().lower()
            ip_value = str(observed_ip or '').strip()
            region_value = str(proxy_region or '').strip()
            payload = self._parse_payload(payload_json)
            proxy_payload = payload.get('selected_proxy') or payload.get('proxy') or {}
            payload_ip = str(proxy_payload.get('ip') or '').strip()
            payload_region_name = str(proxy_payload.get('regionName') or '').strip()
            payload_match_scope = str(payload.get('match_scope') or proxy_payload.get('match_scope') or '').strip().lower()
            candidate_region = region_value or str(
                proxy_payload.get('area_name') or proxy_payload.get('regionName') or ''
            ).strip()
            raw_candidate_city = self._normalize_proxy_city(
                proxy_payload.get('city') or proxy_payload.get('provider_city') or ''
            )
            candidate_city = (
                raw_candidate_city
                if raw_candidate_city and self._regions_are_compatible(candidate_region, payload_region_name)
                else ''
            )
            public_ip_candidates = [
                item
                for item in (ip_value, payload_ip)
                if item and not self._is_private_like_ip(item)
            ]
            if source_value == 'readonly_sync' and not public_ip_candidates and not candidate_region:
                continue
            if not latest_region and candidate_region:
                latest_region = candidate_region
            if not latest_city and candidate_city and payload_match_scope != 'region':
                latest_city = candidate_city
            for candidate_ip in public_ip_candidates:
                if candidate_ip not in ip_history:
                    ip_history.append(candidate_ip)
                if not latest_ip:
                    latest_ip = candidate_ip
            if latest_order_id is None:
                try:
                    candidate_order_id = int(proxy_payload.get('order_id') or payload.get('order_id'))
                except Exception:
                    candidate_order_id = None
                if candidate_order_id and candidate_order_id > 0:
                    latest_order_id = candidate_order_id
        if not latest_region and device_id:
            device_result = await self.db.execute(
                text("SELECT proxy_region, proxy_ip FROM devices WHERE id = :device_id LIMIT 1"),
                {'device_id': int(device_id)},
            )
            row = device_result.fetchone()
            if row:
                latest_region = str(row[0] or '').strip() or latest_region
                device_proxy_ip = str(row[1] or '').strip()
                if device_proxy_ip and not self._is_private_like_ip(device_proxy_ip):
                    if not latest_ip:
                        latest_ip = device_proxy_ip
                    if device_proxy_ip not in ip_history:
                        ip_history.append(device_proxy_ip)
        return {
            'current_ip': latest_ip,
            'proxy_region': latest_region,
            'proxy_city': latest_city,
            'ip_history': ip_history,
            'order_id': latest_order_id,
        }

    @staticmethod
    def _build_batch_summary(config: Dict[str, Any], jobs: List[Dict[str, Any]]) -> str:
        slot_values = sorted({int(job.get('slot_index') or 0) for job in jobs if job.get('slot_index') is not None})
        region_values = []
        for job in jobs:
            region_text = str(job.get('scheduled_region') or job.get('proxy_region') or '').strip()
            if region_text and region_text not in region_values:
                region_values.append(region_text)
        provider_label = BatchNurtureService._proxy_provider_label(config.get('proxy_provider'))
        search_tasks = BatchNurtureService._merge_search_tasks(config)
        home_feed_mode = BatchNurtureService._uses_home_feed_browse_mode(config)
        task_count = len(search_tasks) or 1
        target_user_count = len(
            {
                str(user).strip()
                for task in search_tasks
                for user in (task.target_users or [])
                if str(user).strip()
            }
        )
        if bool(config.get('browse_only', False)):
            mode_text = '主页信息流' if home_feed_mode else '搜索流'
            interaction_text = f'{mode_text} · 只浏览不互动'
        else:
            like_text = '点赞' if bool(config.get('like', True)) else '不点赞'
            collect_text = '收藏' if bool(config.get('collect', True)) else '不收藏'
            comment_text = '评论' if BatchNurtureService._normalize_comment_pool(config) else '不评论'
            interaction_text = f'{like_text}/{collect_text}/{comment_text}'
        task_summary_text = '主页信息流' if home_feed_mode else f'搜索任务 {task_count} 组 / 指定博主 {target_user_count or "-"} 个'
        return (
            f"养号 {len(jobs)} 个账号 · 槽位 {','.join(str(item) for item in slot_values) or '-'} · "
            f"{task_summary_text} · "
            f"省份 {','.join(region_values[:3]) or '跟随历史'} · {provider_label}代理 · {interaction_text}"
        )

    @staticmethod
    def _slot_sort_value(value: Any) -> int:
        try:
            normalized = int(value)
        except (TypeError, ValueError):
            return 999999
        return normalized if normalized > 0 else 999999

    @staticmethod
    def _target_conflict_preference(target: Dict[str, Any]) -> tuple[int, int, int]:
        source = str(target.get('target_source') or '').strip()
        source_score = {
            'runtime_binding': 400,
            'host_slot_inventory': 300,
            'offline_runtime': 200,
        }.get(source, 100)
        runtime_score = 50 if (target.get('runtime_history_preview') or []) else 0
        device_score = 20 if target.get('device_id') not in (None, '') else 0
        ip_score = 10 if str(target.get('current_ip') or '').strip() else 0
        account_id = int(target.get('account_id') or 0)
        return (source_score + runtime_score + device_score + ip_score, account_id, -account_id)

    @staticmethod
    def _should_prefer_runtime_device_binding(
        account: Dict[str, Any],
        primary_runtime: Dict[str, Any],
        fallback_runtime: Dict[str, Any],
    ) -> bool:
        current_cloud_name = str(account.get('current_cloud_name') or '').strip()
        current_device_name = str(account.get('current_device_name') or account.get('bound_device_name') or '').strip()
        expected_identity = str(account.get('xhs_user_id') or '').strip()
        runtime_cloud_name = str(primary_runtime.get('cloud_name') or fallback_runtime.get('cloud_name') or '').strip()
        runtime_device_name = str(primary_runtime.get('device_name') or fallback_runtime.get('device_name') or '').strip()

        if not current_cloud_name and runtime_cloud_name:
            return True
        if not expected_identity:
            return False
        if current_device_name and current_device_name == expected_identity:
            return False
        return bool(
            runtime_device_name == expected_identity
            or runtime_cloud_name == expected_identity
        )

    @staticmethod
    def _should_allow_current_ip_reuse_for_target(
        target: Dict[str, Any],
        runtime_target: Dict[str, Any],
        current_ip: str,
    ) -> bool:
        if not current_ip:
            return False
        runtime_cloud_name = str(runtime_target.get('cloud_name') or '').strip()
        runtime_device_id = BatchNurtureService._coerce_int(runtime_target.get('device_id'), 0, minimum=0)
        runtime_history = list(target.get('runtime_history_preview') or [])
        for item in runtime_history:
            if not isinstance(item, dict):
                continue
            proxy_ip = str(item.get('proxy_ip') or '').strip()
            if proxy_ip != current_ip:
                continue
            history_cloud_name = str(item.get('cloud_name') or '').strip()
            history_device_id = BatchNurtureService._coerce_int(item.get('device_id'), 0, minimum=0)
            if runtime_cloud_name and history_cloud_name and history_cloud_name == runtime_cloud_name:
                return True
            if runtime_device_id > 0 and history_device_id > 0 and history_device_id == runtime_device_id:
                return True
        return False

    @classmethod
    def _dedupe_conflicting_targets(cls, targets: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        deduped: List[Dict[str, Any]] = []
        occupied_by_slot_cloud: Dict[tuple[int, str], Dict[str, Any]] = {}
        occupied_order: List[tuple[int, str]] = []

        for target in targets:
            slot_index = cls._coerce_int(target.get('slot_index'), 0, minimum=0)
            cloud_name = str(target.get('cloud_name') or '').strip()
            if slot_index <= 0 or not cloud_name:
                deduped.append(target)
                continue

            conflict_key = (slot_index, cloud_name)
            existing = occupied_by_slot_cloud.get(conflict_key)
            if existing is None:
                occupied_by_slot_cloud[conflict_key] = target
                occupied_order.append(conflict_key)
                continue

            if cls._target_conflict_preference(target) > cls._target_conflict_preference(existing):
                occupied_by_slot_cloud[conflict_key] = target

        for key in occupied_order:
            resolved = occupied_by_slot_cloud.get(key)
            if resolved is not None:
                deduped.append(resolved)
        return deduped

    @classmethod
    def _resolve_target_region_strategy(cls, target: Dict[str, Any], config: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        fallback_regions = cls._normalize_text_list((config or {}).get('fallback_target_region'))
        history_region = str(target.get('proxy_region') or '').strip()
        target_region = history_region or (fallback_regions[0] if fallback_regions else '')
        region_source = 'history' if history_region else ('fallback' if target_region else 'missing')
        preferred_city = cls._normalize_proxy_city(target.get('proxy_city') or '')
        return {
            'target_region': target_region,
            'region_source': region_source,
            'preferred_city': preferred_city,
            'uses_fallback_region': region_source == 'fallback',
            'same_region_required': True,
        }

    @classmethod
    def _build_execution_plan(cls, config: Dict[str, Any], targets: List[Dict[str, Any]]) -> Dict[str, Any]:
        requested_concurrency = max(1, cls._coerce_int(config.get('concurrent'), 2, minimum=1))
        normalized_targets: List[Dict[str, Any]] = []
        for target in targets:
            plan_meta = cls._resolve_target_region_strategy(target, config)
            normalized_targets.append(
                {
                    **dict(target),
                    'scheduled_region': plan_meta['target_region'],
                    'scheduled_region_source': plan_meta['region_source'],
                    'scheduled_preferred_city': plan_meta['preferred_city'],
                    'scheduled_uses_fallback_region': plan_meta['uses_fallback_region'],
                    'scheduled_same_region_required': plan_meta['same_region_required'],
                }
            )

        ordered_targets = sorted(
            normalized_targets,
            key=lambda item: (
                0 if str(item.get('scheduled_region_source') or '').strip() == 'history' else 1,
                str(item.get('scheduled_region') or '未分配地区'),
                cls._slot_sort_value(item.get('slot_index')),
                str(item.get('account_name') or ''),
                int(item.get('account_id') or 0),
            ),
        )

        unique_slots = {
            cls._slot_sort_value(item.get('slot_index'))
            for item in ordered_targets
            if cls._slot_sort_value(item.get('slot_index')) != 999999
        }
        effective_concurrency = max(
            1,
            min(
                requested_concurrency,
                len(ordered_targets) or 1,
                len(unique_slots) or requested_concurrency,
            ),
        )

        region_groups: List[Dict[str, Any]] = []
        region_group_lookup: Dict[str, Dict[str, Any]] = {}
        plan_items: List[Dict[str, Any]] = []
        waves: List[Dict[str, Any]] = []

        for queue_index, target in enumerate(ordered_targets, start=1):
            region_key = str(target.get('scheduled_region') or '未分配地区')
            region_group = region_group_lookup.get(region_key)
            if region_group is None:
                region_group = {
                    'region': region_key,
                    'region_source': target.get('scheduled_region_source') or 'missing',
                    'account_count': 0,
                    'slot_count': 0,
                    'slot_indexes': [],
                    'account_ids': [],
                    'preferred_cities': [],
                    'fallback_account_count': 0,
                }
                region_group_lookup[region_key] = region_group
                region_groups.append(region_group)

            slot_index = cls._slot_sort_value(target.get('slot_index'))
            if slot_index != 999999 and slot_index not in region_group['slot_indexes']:
                region_group['slot_indexes'].append(slot_index)
                region_group['slot_count'] += 1
            preferred_city = str(target.get('scheduled_preferred_city') or '').strip()
            if preferred_city and preferred_city not in region_group['preferred_cities']:
                region_group['preferred_cities'].append(preferred_city)
            region_group['account_count'] += 1
            region_group['account_ids'].append(int(target.get('account_id') or 0))
            if bool(target.get('scheduled_uses_fallback_region')):
                region_group['fallback_account_count'] += 1

            assigned_wave: Optional[Dict[str, Any]] = None
            for wave in waves:
                wave_slots = set(wave.get('slot_indexes') or [])
                if len(wave.get('items') or []) >= effective_concurrency:
                    continue
                if slot_index != 999999 and slot_index in wave_slots:
                    continue
                assigned_wave = wave
                break
            if assigned_wave is None:
                assigned_wave = {
                    'wave_index': len(waves) + 1,
                    'account_ids': [],
                    'slot_indexes': [],
                    'regions': [],
                    'items': [],
                }
                waves.append(assigned_wave)

            if slot_index != 999999 and slot_index not in assigned_wave['slot_indexes']:
                assigned_wave['slot_indexes'].append(slot_index)
            if region_key not in assigned_wave['regions']:
                assigned_wave['regions'].append(region_key)
            assigned_wave['account_ids'].append(int(target.get('account_id') or 0))

            plan_item = {
                'account_id': int(target.get('account_id') or 0),
                'account_name': str(target.get('account_name') or '').strip(),
                'slot_index': int(target.get('slot_index') or 0) if target.get('slot_index') not in (None, '') else None,
                'cloud_name': str(target.get('cloud_name') or '').strip(),
                'device_id': target.get('device_id'),
                'order_id': target.get('order_id'),
                'current_ip': str(target.get('current_ip') or '').strip(),
                'target_region': region_key,
                'region_source': target.get('scheduled_region_source') or 'missing',
                'preferred_city': preferred_city,
                'uses_fallback_region': bool(target.get('scheduled_uses_fallback_region')),
                'same_region_required': bool(target.get('scheduled_same_region_required')),
                'queue_index': queue_index,
                'wave_index': int(assigned_wave['wave_index']),
            }
            assigned_wave['items'].append(plan_item)
            plan_items.append(plan_item)

        wave_summaries = [
            {
                'wave_index': int(wave['wave_index']),
                'account_count': len(wave.get('items') or []),
                'account_ids': list(wave.get('account_ids') or []),
                'slot_indexes': list(wave.get('slot_indexes') or []),
                'regions': list(wave.get('regions') or []),
            }
            for wave in waves
        ]

        return {
            'strategy': 'region-first-slot-safe',
            'policy_text': '按历史地区优先分组，同坑位串行，同地区 IP 调度，缺地区才用兜底省份',
            'requested_concurrency': requested_concurrency,
            'effective_concurrency': effective_concurrency,
            'ordered_account_ids': [item['account_id'] for item in plan_items],
            'ordered_slot_indexes': [
                item['slot_index']
                for item in plan_items
                if item.get('slot_index') not in (None, 0)
            ],
            'region_groups': region_groups,
            'waves': wave_summaries,
            'items': plan_items,
        }

    @classmethod
    def _apply_execution_plan(cls, targets: List[Dict[str, Any]], planner: Dict[str, Any]) -> List[Dict[str, Any]]:
        if not planner:
            return list(targets)
        target_map = {int(item.get('account_id') or 0): dict(item) for item in targets if item.get('account_id') is not None}
        ordered_targets: List[Dict[str, Any]] = []
        for planned in planner.get('items') or []:
            account_id = int(planned.get('account_id') or 0)
            target = target_map.pop(account_id, None)
            if not target:
                continue
            target.update(
                {
                    'scheduled_region': planned.get('target_region'),
                    'scheduled_region_source': planned.get('region_source'),
                    'scheduled_preferred_city': planned.get('preferred_city'),
                    'scheduled_uses_fallback_region': bool(planned.get('uses_fallback_region')),
                    'scheduled_same_region_required': bool(planned.get('same_region_required')),
                    'queue_index': planned.get('queue_index'),
                    'wave_index': planned.get('wave_index'),
                }
            )
            ordered_targets.append(target)
        ordered_targets.extend(target_map.values())
        return ordered_targets

    @staticmethod
    def _merge_search_tasks(config: Dict[str, Any]) -> List[XHSNurtureSearchTask]:
        raw_tasks = config.get('search_tasks') or []
        preserve_search_tasks = bool(config.get('preserve_search_tasks'))
        merge_same_keyword_targets = bool(config.get('merge_same_keyword_targets', True))
        if preserve_search_tasks and raw_tasks and not merge_same_keyword_targets:
            tasks: List[XHSNurtureSearchTask] = []
            for raw in raw_tasks:
                if not isinstance(raw, dict):
                    continue
                keyword = BatchNurtureService._strip_leading_sequence_marker(raw.get('keyword'))
                if not keyword:
                    continue
                tasks.append(
                    XHSNurtureSearchTask(
                        keyword=keyword,
                        target_users=tuple(
                            BatchNurtureService._normalize_text_list(raw.get('target_users') or raw.get('target_user'))
                        ),
                        note_title_keywords=tuple(
                            BatchNurtureService._normalize_text_list(raw.get('note_title_keywords'))
                        ),
                    )
                )
            if tasks:
                return tasks

        merged_bucket: Dict[str, Dict[str, Any]] = {}
        for raw in raw_tasks:
            if not isinstance(raw, dict):
                continue
            BatchNurtureService._merge_search_task_bucket(
                merged_bucket,
                keyword=raw.get('keyword'),
                target_users=raw.get('target_users') or raw.get('target_user'),
                note_title_keywords=raw.get('note_title_keywords'),
            )
        for parsed in BatchNurtureService._parse_search_task_text(
            config.get('search_task_text') or config.get('search_tasks_text') or config.get('search_plan_text')
        ):
            BatchNurtureService._merge_search_task_bucket(
                merged_bucket,
                keyword=parsed.get('keyword'),
                target_users=parsed.get('target_users'),
                note_title_keywords=parsed.get('note_title_keywords'),
            )
        tasks: List[XHSNurtureSearchTask] = [
            XHSNurtureSearchTask(
                keyword=task.get('keyword') or '',
                target_users=tuple(task.get('target_users') or []),
                note_title_keywords=tuple(task.get('note_title_keywords') or []),
            )
            for task in merged_bucket.values()
            if task.get('keyword')
        ]
        if tasks:
            return tasks

        keyword = BatchNurtureService._strip_leading_sequence_marker(config.get('keyword'))
        target_users = BatchNurtureService._normalize_text_list(config.get('target_users') or config.get('target_user'))
        note_title_keywords = BatchNurtureService._normalize_text_list(config.get('note_title_keywords'))
        if keyword:
            tasks.append(
                XHSNurtureSearchTask(
                    keyword=keyword,
                    target_users=tuple(target_users),
                    note_title_keywords=tuple(note_title_keywords),
                )
            )
        return tasks

    @classmethod
    def _build_nurture_options(cls, config: Dict[str, Any]) -> XHSNurtureOptions:
        search_tasks = cls._merge_search_tasks(config)
        browse_entry_mode = cls._normalize_browse_entry_mode(config.get('browse_entry_mode'))
        home_feed_mode = bool(config.get('browse_only', False)) and browse_entry_mode == 'home_feed'
        random_search_keywords = cls._normalize_random_search_keywords(config)
        if not search_tasks and random_search_keywords and not home_feed_mode:
            search_tasks = [
                XHSNurtureSearchTask(
                    keyword=keyword,
                    target_users=(),
                    note_title_keywords=(),
                )
                for keyword in random_search_keywords
            ]
        if not search_tasks and not home_feed_mode:
            raise RuntimeError('至少需要一组有效的搜索词')
        first_task = search_tasks[0] if search_tasks else None
        comment_pool = cls._normalize_comment_pool(config)
        max_comments_raw = config.get('max_comments')
        max_comments = (
            cls._coerce_int(max_comments_raw, 0, minimum=0)
            if max_comments_raw not in (None, '')
            else None
        )
        return XHSNurtureOptions(
            keyword=first_task.keyword if first_task else '',
            target_users=tuple(first_task.target_users) if first_task else (),
            search_tasks=tuple(search_tasks),
            random_search_keywords=tuple(random_search_keywords),
            execution_strategy=str(config.get('execution_strategy') or 'single'),
            targeted_task_limit=(
                cls._coerce_int(config.get('targeted_task_limit'), 0, minimum=0)
                if config.get('targeted_task_limit') not in (None, '')
                else None
            ),
            browse_entry_mode=browse_entry_mode,
            duration_minutes=cls._coerce_float(config.get('duration_minutes'), 18.0, minimum=1.0),
            search_task_time_slice_seconds=cls._coerce_float(config.get('search_task_time_slice_seconds'), 180.0, minimum=60.0),
            mixed_targeted_ratio=cls._coerce_ratio_from_percent(config.get('mixed_targeted_ratio_percent')),
            mixed_home_feed_ratio=cls._coerce_ratio_from_percent(config.get('mixed_home_feed_ratio_percent')),
            random_search_switch_probability=(
                cls._coerce_ratio_from_percent(
                    config.get('random_search_switch_probability_percent'),
                    default_percent=75.0,
                ) or 0.75
            ),
            target_notes_per_user=cls._coerce_int(config.get('target_notes_per_user'), 1, minimum=1),
            search_max_scrolls=cls._coerce_int(config.get('search_max_scrolls'), 18, minimum=3),
            search_scroll_speed_factor=cls._coerce_float(config.get('search_scroll_speed_factor'), 1.0, minimum=0.5),
            min_dwell_seconds=cls._coerce_float(config.get('min_dwell_seconds'), 5.0, minimum=1.0),
            max_dwell_seconds=cls._coerce_float(config.get('max_dwell_seconds'), 12.0, minimum=2.0),
            min_note_swipes=cls._coerce_int(config.get('min_note_swipes'), 1, minimum=0),
            max_note_swipes=cls._coerce_int(config.get('max_note_swipes'), 4, minimum=0),
            max_iterations=cls._coerce_int(config.get('max_iterations'), 5, minimum=1),
            iteration_gap_seconds=cls._coerce_float(config.get('iteration_gap_seconds'), 8.0, minimum=1.0),
            max_consecutive_failures=cls._coerce_int(config.get('max_consecutive_failures'), 0, minimum=0),
            like=False if home_feed_mode else bool(config.get('like', True)),
            collect=False if home_feed_mode else bool(config.get('collect', True)),
            browse_only=bool(config.get('browse_only', False) or home_feed_mode),
            comment_pool=tuple([] if home_feed_mode else comment_pool),
            max_comments=None if home_feed_mode else max_comments,
        )

    @classmethod
    def _resolve_account_specific_config(cls, config: Dict[str, Any], account_id: int) -> Dict[str, Any]:
        effective = deepcopy(config or {})
        clearable_defaults = {
            'search_tasks': [],
            'search_task_text': '',
            'search_tasks_text': '',
            'search_plan_text': '',
            'keyword': '',
            'target_users': [],
            'target_user': '',
            'note_title_keywords': [],
            'random_search_keywords': [],
            'random_search_keyword_text': '',
            'mixed_targeted_ratio_percent': None,
            'comment_pool': [],
            'comment_pool_text': '',
            'max_comments': None,
        }
        for item in config.get('overrides') or []:
            if not isinstance(item, dict):
                continue
            try:
                override_account_id = int(item.get('account_id'))
            except Exception:
                continue
            if override_account_id != int(account_id):
                continue
            nurture_override = item.get('nurture') if isinstance(item.get('nurture'), dict) else item
            if isinstance(nurture_override, dict) and nurture_override.get('enabled') is False:
                continue
            clear_fields = {
                str(field).strip()
                for field in (nurture_override or {}).get('clear_inherited_fields') or []
                if str(field).strip()
            }
            if 'comment_pool' in clear_fields:
                clear_fields.add('max_comments')
            for field_name in clear_fields:
                if field_name in clearable_defaults:
                    effective[field_name] = deepcopy(clearable_defaults[field_name])
            search_fields = {
                'search_tasks',
                'search_task_text',
                'search_tasks_text',
                'search_plan_text',
                'keyword',
                'target_users',
                'target_user',
                'note_title_keywords',
                'random_search_keywords',
                'random_search_keyword_text',
                'mixed_targeted_ratio_percent',
                'mixed_home_feed_ratio_percent',
                'random_search_switch_probability_percent',
                'comment_pool',
                'comment_pool_text',
                'max_comments',
                'browse_only',
                'browse_entry_mode',
            }
            for key, value in (nurture_override or {}).items():
                if key in {'account_id', 'enabled', 'clear_inherited_fields'}:
                    continue
                if key in search_fields and value in (None, '', []):
                    continue
                effective[key] = deepcopy(value)
            break
        return effective

    @staticmethod
    def _determine_final_batch_status(
        success_count: int,
        failed_count: int,
        cancelled_count: int,
        *,
        cancel_requested: bool,
    ) -> str:
        if cancel_requested:
            return 'cancelled'
        if failed_count > 0 and success_count == 0:
            return 'failed'
        if success_count == 0 and failed_count == 0 and cancelled_count == 0:
            return 'failed'
        if failed_count > 0:
            return 'completed_with_failures'
        return 'completed'

    @classmethod
    def request_cancel(cls, batch_id: str, *, exclude_current: bool = False) -> bool:
        normalized = str(batch_id or '').strip()
        if not normalized:
            return False
        cls._CANCEL_REQUESTED_BATCHES.add(normalized)
        active_tasks = cls._ACTIVE_BATCH_TASKS.get(normalized) or []
        current_task = asyncio.current_task() if exclude_current else None
        for task in active_tasks:
            if current_task is not None and task is current_task:
                continue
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

    async def _load_account_targets(self, account_ids: List[int]) -> List[Dict[str, Any]]:
        account_id_set = {int(item) for item in account_ids if item is not None}
        overview = await AccountOverviewService.get_overview(
            self.db,
            limit=max(len(account_id_set) * 5, 2000),
        )
        all_accounts = overview.get('accounts') or []
        account_map = {int(item['id']): item for item in all_accounts if item.get('id') is not None}
        inventory_by_name = await self._load_host_cloud_inventory()
        offline_fallbacks = await self._load_offline_cloud_fallbacks(account_id_set, account_map)
        slot_indexes = sorted(
            {
                int(slot_index)
                for slot_index in (
                    (
                        (account_map.get(int(account_id)) or {}).get('current_slot_index')
                        or (((account_map.get(int(account_id)) or {}).get('runtime_history_preview') or [{}])[0] or {}).get('slot_index')
                        or ((offline_fallbacks.get(int(account_id)) or {}).get('slot_index'))
                    )
                    for account_id in account_ids
                    if int(account_id) in account_map
                )
                if slot_index not in (None, '')
            }
        )
        slot_binding_map = await XHSSlotProxyBindingService.resolve_slot_order_bindings(slot_indexes)
        targets: List[Dict[str, Any]] = []
        for account_id in account_ids:
            account = account_map.get(int(account_id))
            if not account:
                continue
            fallback_runtime = offline_fallbacks.get(int(account_id)) or {}
            runtime_preview = list(account.get('runtime_history_preview') or [])
            if not runtime_preview and fallback_runtime:
                runtime_preview = [
                    {
                        'slot_id': fallback_runtime.get('slot_id'),
                        'slot_index': fallback_runtime.get('slot_index'),
                        'cloud_name': fallback_runtime.get('cloud_name'),
                        'cloud_instance_id': fallback_runtime.get('cloud_instance_id'),
                        'device_id': fallback_runtime.get('device_id'),
                        'device_name': fallback_runtime.get('device_name'),
                        'runtime_ip': fallback_runtime.get('runtime_ip'),
                        'host_ip': fallback_runtime.get('host_ip'),
                        'device_port': fallback_runtime.get('api_port'),
                        'metadata_json': {
                            'resolved_from': fallback_runtime.get('source'),
                            'cloud_status': fallback_runtime.get('status'),
                        },
                    }
                ]
            primary_runtime = runtime_preview[0] if runtime_preview else {}
            slot_index = (
                account.get('current_slot_index')
                or primary_runtime.get('slot_index')
                or fallback_runtime.get('slot_index')
            )
            cloud_name = str(
                account.get('current_cloud_name')
                or primary_runtime.get('cloud_name')
                or fallback_runtime.get('cloud_name')
                or ''
            ).strip()
            inventory_item = inventory_by_name.get(cloud_name) if cloud_name else None
            if not inventory_item and fallback_runtime:
                fallback_cloud_name = str(fallback_runtime.get('cloud_name') or '').strip()
                fallback_inventory_item = inventory_by_name.get(fallback_cloud_name) if fallback_cloud_name else None
                if fallback_inventory_item:
                    cloud_name = fallback_cloud_name
                    inventory_item = fallback_inventory_item
                    slot_index = fallback_runtime.get('slot_index') or slot_index
                    runtime_preview = [
                        {
                            'slot_id': fallback_runtime.get('slot_id'),
                            'slot_index': fallback_runtime.get('slot_index'),
                            'cloud_name': fallback_runtime.get('cloud_name'),
                            'cloud_instance_id': fallback_runtime.get('cloud_instance_id'),
                            'device_id': fallback_runtime.get('device_id'),
                            'device_name': fallback_runtime.get('device_name'),
                            'runtime_ip': fallback_runtime.get('runtime_ip'),
                            'host_ip': fallback_runtime.get('host_ip'),
                            'device_port': fallback_runtime.get('api_port'),
                            'metadata_json': {
                                'resolved_from': fallback_runtime.get('source'),
                                'cloud_status': fallback_runtime.get('status'),
                            },
                        }
                    ]
                    primary_runtime = runtime_preview[0]
            if slot_index in (None, '') or not cloud_name:
                continue
            if inventory_by_name and not inventory_item:
                continue
            inventory_slot_index = None
            if inventory_item:
                inventory_slot_index = inventory_item.get('indexNum') or inventory_item.get('index_num')
            if inventory_slot_index not in (None, ''):
                slot_index = int(inventory_slot_index)
            slot_binding = slot_binding_map.get(int(slot_index)) if slot_index not in (None, '') else None
            prefer_runtime_binding = self._should_prefer_runtime_device_binding(account, primary_runtime, fallback_runtime)
            fallback_device_id = (
                (
                    primary_runtime.get('device_id')
                    or fallback_runtime.get('device_id')
                    or account.get('current_device_id')
                )
                if prefer_runtime_binding
                else (
                    account.get('current_device_id')
                    or primary_runtime.get('device_id')
                    or fallback_runtime.get('device_id')
                )
            )
            proxy_history = await self._load_account_proxy_history(
                int(account['id']),
                fallback_device_id,
            )
            order_id = (
                (int(slot_binding.get('order_id')) if slot_binding and slot_binding.get('order_id') not in (None, '') else None)
                or proxy_history.get('order_id')
            )
            if order_id is None:
                continue
            current_ip = str(proxy_history.get('current_ip') or account.get('current_ip') or '').strip()
            if not current_ip:
                current_ip = str(fallback_runtime.get('device_proxy_ip') or '').strip()
            ip_history = [item for item in proxy_history.get('ip_history') or [] if item and item != current_ip]
            if not ip_history:
                ip_history = [
                    item for item in self._normalize_text_list(account.get('ip_history'))
                    if item and item != current_ip and not self._is_private_like_ip(item)
                ]
            proxy_region = str(proxy_history.get('proxy_region') or account.get('proxy_region') or '').strip()
            if not proxy_region:
                proxy_region = str(fallback_runtime.get('device_proxy_region') or '').strip()
            proxy_city = self._normalize_proxy_city(proxy_history.get('proxy_city') or '')
            if not proxy_region:
                runtime_preview = account.get('runtime_history_preview') or []
                for preview in runtime_preview:
                    metadata = preview.get('metadata_json') or {}
                    region_text = str(metadata.get('proxy_region') or '').strip()
                    if region_text:
                        proxy_region = region_text
                        break
            raw_host_ip = str(
                account.get('current_host_ip')
                or primary_runtime.get('host_ip')
                or fallback_runtime.get('host_ip')
                or self.settings.MYT_HOST_IP
                or ''
            ).strip()
            api_port = (
                account.get('current_device_port')
                or primary_runtime.get('device_port')
                or fallback_runtime.get('api_port')
                or (self._extract_host_port(inventory_item, '9082/tcp') if inventory_item else None)
                or (self._extract_host_port(inventory_item, '3001/tcp') if inventory_item else None)
            )
            adb_port = (
                fallback_runtime.get('adb_port')
                or primary_runtime.get('adb_port')
                or (self._extract_host_port(inventory_item, '5555/tcp') if inventory_item else None)
            )
            targets.append(
                {
                    'account_id': int(account['id']),
                    'account_name': self._display_account_name(account),
                    'nickname': str(account.get('nickname') or '').strip(),
                    'xhs_user_id': str(account.get('xhs_user_id') or '').strip(),
                    'phone': str(account.get('phone') or '').strip(),
                    'device_id': fallback_device_id,
                    'device_name': str(
                        (
                            primary_runtime.get('device_name')
                            or fallback_runtime.get('device_name')
                            or account.get('current_device_name')
                            or account.get('bound_device_name')
                        )
                        if prefer_runtime_binding
                        else (
                            account.get('current_device_name')
                            or account.get('bound_device_name')
                            or primary_runtime.get('device_name')
                            or fallback_runtime.get('device_name')
                        )
                        or ''
                    ).strip(),
                    'slot_index': int(slot_index),
                    'cloud_name': cloud_name,
                    'cloud_instance_id': primary_runtime.get('cloud_instance_id') or fallback_runtime.get('cloud_instance_id'),
                    'current_ip': current_ip,
                    'ip_history': ip_history,
                    'proxy_region': proxy_region,
                    'proxy_city': proxy_city,
                    'runtime_ip': str(
                        (inventory_item.get('ip') if inventory_item else None)
                        or account.get('current_runtime_ip')
                        or primary_runtime.get('runtime_ip')
                        or fallback_runtime.get('runtime_ip')
                        or ''
                    ).strip(),
                    'host_ip': self._resolve_target_host_ip(
                        {
                            'host_ip': raw_host_ip,
                            'api_port': api_port,
                            'adb_port': adb_port,
                        },
                        preferred_port=api_port,
                    ),
                    'source_host_ip': raw_host_ip,
                    'api_port': api_port,
                    'order_id': int(order_id),
                    'runtime_history_preview': runtime_preview,
                    'target_source': fallback_runtime.get('source') or 'runtime_binding',
                }
            )
        return self._dedupe_conflicting_targets(targets)

    async def create_batch_task(self, account_ids: List[int], config: Dict[str, Any], *, created_by: str = 'web_ui') -> Dict[str, Any]:
        batch_id = f"nurture_{uuid.uuid4().hex[:12]}"
        selected_targets = await self._load_account_targets(account_ids)
        if not selected_targets:
            raise RuntimeError('未找到可用于养号的账号：请先确保账号已绑定云机、坑位和可用代理资源')

        root_search_tasks = self._merge_search_tasks(config)
        root_random_search_keywords = self._normalize_random_search_keywords(config)
        home_feed_mode = self._uses_home_feed_browse_mode(config)
        combined_search_tasks: List[XHSNurtureSearchTask] = []
        combined_search_task_keys: set[tuple[str, tuple[str, ...], tuple[str, ...]]] = set()
        missing_search_task_targets: List[Dict[str, Any]] = []
        for target in selected_targets:
            effective_target_config = self._resolve_account_specific_config(config, int(target['account_id']))
            target_search_tasks = self._merge_search_tasks(effective_target_config)
            target_random_search_keywords = self._normalize_random_search_keywords(effective_target_config)
            if (
                not target_search_tasks
                and not target_random_search_keywords
                and not self._uses_home_feed_browse_mode(effective_target_config)
            ):
                missing_search_task_targets.append(target)
                continue
            for task in target_search_tasks:
                task_key = (
                    str(task.keyword or '').strip(),
                    tuple(str(user or '').strip() for user in task.target_users if str(user or '').strip()),
                    tuple(str(title or '').strip() for title in task.note_title_keywords if str(title or '').strip()),
                )
                if task_key in combined_search_task_keys:
                    continue
                combined_search_task_keys.add(task_key)
                combined_search_tasks.append(task)
        if missing_search_task_targets:
            missing_text = '；'.join(
                f"{item['account_name']}(坑位{item.get('slot_index') or '-'})"
                for item in missing_search_task_targets[:5]
            )
            raise RuntimeError(f'以下账号缺少有效养号搜索词：{missing_text}')

        search_task_objects = root_search_tasks or combined_search_tasks
        search_tasks = [
            {
                'keyword': item.keyword,
                'target_users': list(item.target_users),
                'note_title_keywords': list(item.note_title_keywords),
            }
            for item in search_task_objects
        ]
        random_search_keywords = root_random_search_keywords
        if not search_tasks and random_search_keywords and not home_feed_mode:
            search_tasks = [
                {
                    'keyword': keyword,
                    'target_users': [],
                    'note_title_keywords': [],
                }
                for keyword in random_search_keywords
            ]
        if not search_tasks and not home_feed_mode:
            raise RuntimeError('养号任务至少需要一组搜索词')

        normalized_config = deepcopy(config)
        planner = self._build_execution_plan(normalized_config, selected_targets)
        planned_targets = self._apply_execution_plan(selected_targets, planner)
        normalized_config['account_ids'] = [item['account_id'] for item in planned_targets]
        normalized_config['search_tasks'] = search_tasks
        normalized_config['random_search_keywords'] = random_search_keywords
        normalized_config['browse_entry_mode'] = self._normalize_browse_entry_mode(normalized_config.get('browse_entry_mode'))
        normalized_config['planner'] = planner
        normalized_config['concurrent'] = int(planner.get('effective_concurrency') or normalized_config.get('concurrent') or 1)
        warning_rows: List[Dict[str, Any]] = []
        blocking_rows: List[Dict[str, Any]] = []
        for target in planned_targets:
            warning_reasons = self._collect_target_warnings(target, normalized_config)
            if warning_reasons:
                warning_rows.append(
                    {
                        'account_id': target['account_id'],
                        'account_name': target['account_name'],
                        'slot_index': target.get('slot_index'),
                        'warning_reasons': warning_reasons,
                    }
                )
            blocker_reasons = self._collect_target_blockers(target, normalized_config)
            if blocker_reasons:
                blocking_rows.append(
                    {
                        'account_id': target['account_id'],
                        'account_name': target['account_name'],
                        'slot_index': target.get('slot_index'),
                        'blocking_reasons': blocker_reasons,
                    }
                )
        if blocking_rows:
            blocker_text = '；'.join(
                f"{item['account_name']}(坑位{item.get('slot_index') or '-'})：{'/'.join(item['blocking_reasons'])}"
                for item in blocking_rows[:5]
            )
            raise RuntimeError(f'以下账号当前不适合直接批量养号：{blocker_text}')
        normalized_config['preflight'] = {
            'warning_account_count': len(warning_rows),
            'warnings': warning_rows,
        }
        summary = self._build_batch_summary(normalized_config, planned_targets)

        await self.db.execute(
            text(
                """
                INSERT INTO batch_tasks (
                    batch_id, task_type, total_count, status, config, summary, created_by, created_at
                ) VALUES (
                    :batch_id, 'nurture', :total_count, 'pending', :config, :summary, :created_by, CURRENT_TIMESTAMP
                )
                """
            ),
            {
                'batch_id': batch_id,
                'total_count': len(planned_targets),
                'config': json.dumps(normalized_config, ensure_ascii=False),
                'summary': summary,
                'created_by': created_by,
            },
        )
        for target in planned_targets:
            await self.db.execute(
                text(
                    """
                    INSERT INTO task_progress (
                        task_id, device_id, account_id, status, progress, message, created_at
                    ) VALUES (
                        (SELECT id FROM batch_tasks WHERE batch_id = :batch_id),
                        :device_id,
                        :account_id,
                        'pending',
                        0,
                        :message,
                        CURRENT_TIMESTAMP
                    )
                    """
                ),
                {
                    'batch_id': batch_id,
                    'device_id': target.get('device_id'),
                    'account_id': target['account_id'],
                    'message': (
                        f"等待养号 · 第 {target.get('wave_index') or '-'} 波 · "
                        f"坑位 {target.get('slot_index')} · {target.get('scheduled_region') or target.get('proxy_region') or '跟随历史'}"
                    ),
                },
            )
        await self.db.commit()
        await cache_service.delete(f'batch:progress:{batch_id}')
        return {
            'batch_id': batch_id,
            'task_type': 'nurture',
            'total_count': len(planned_targets),
            'summary': summary,
            'planner': planner,
            'selected_accounts': [
                {
                    'account_id': item['account_id'],
                    'account_name': item['account_name'],
                    'slot_index': item['slot_index'],
                    'cloud_name': item['cloud_name'],
                    'proxy_region': item['proxy_region'],
                    'current_ip': item['current_ip'],
                    'scheduled_region': item.get('scheduled_region'),
                    'scheduled_region_source': item.get('scheduled_region_source'),
                    'scheduled_preferred_city': item.get('scheduled_preferred_city'),
                    'queue_index': item.get('queue_index'),
                    'wave_index': item.get('wave_index'),
                    'warning_reasons': self._collect_target_warnings(item, normalized_config),
                }
                for item in planned_targets
            ],
            'preflight': normalized_config['preflight'],
        }

    async def execute_batch_nurture(self, batch_id: str, config: Dict[str, Any]) -> None:
        stored_config_result = await self.db.execute(
            text("SELECT config FROM batch_tasks WHERE batch_id = :batch_id AND task_type = 'nurture' LIMIT 1"),
            {'batch_id': batch_id},
        )
        stored_config_row = stored_config_result.fetchone()
        effective_config = self._parse_payload(stored_config_row[0] if stored_config_row else None) or deepcopy(config or {})
        targets = await self._load_account_targets(self._coerce_account_ids(effective_config.get('account_ids')))
        if not targets:
            await self._update_batch_status(batch_id, 'failed', success_count=0, failed_count=0)
            return
        planner = effective_config.get('planner') if isinstance(effective_config.get('planner'), dict) else self._build_execution_plan(effective_config, targets)
        ordered_targets = self._apply_execution_plan(targets, planner)
        await self._update_batch_status(batch_id, 'running')
        await push_task_progress_update(batch_id, {
            'batch_id': batch_id,
            'status': 'running',
            'task_type': 'nurture',
            'flow_steps': self.get_flow_steps(),
            'planner': {
                'strategy': planner.get('strategy'),
                'policy_text': planner.get('policy_text'),
                'requested_concurrency': planner.get('requested_concurrency'),
                'effective_concurrency': planner.get('effective_concurrency'),
                'waves': planner.get('waves'),
                'region_groups': planner.get('region_groups'),
            },
        })

        concurrency = max(1, self._coerce_int(planner.get('effective_concurrency'), effective_config.get('concurrent') or 2, minimum=1))
        semaphore = asyncio.Semaphore(concurrency)

        async def _run_with_guards(target: Dict[str, Any]) -> None:
            try:
                if self._is_cancel_requested(batch_id):
                    await self._mark_account_cancelled(batch_id, target, '批次已暂停，未继续执行')
                    return
                resource_keys = self._build_target_resource_keys(target)
                async with self._acquire_resource_locks(resource_keys):
                    async with semaphore:
                        if self._is_cancel_requested(batch_id):
                            await self._mark_account_cancelled(batch_id, target, '批次已暂停，未继续执行')
                            return
                        await self._execute_single_account(batch_id, target, effective_config)
            except asyncio.CancelledError:
                await self._mark_account_cancelled(batch_id, target, '批次暂停，当前任务已终止')
                raise
            except Exception as exc:  # noqa: BLE001
                logger.exception('批量养号 worker 未捕获异常: batch_id={} account_id={}', batch_id, target.get('account_id'))
                account_id = int(target['account_id'])
                progress = max(self._account_progress_cache.get((batch_id, account_id), 0), 1)
                error_text = self._describe_exception(exc)
                await self._append_task_log(
                    batch_id=batch_id,
                    account_id=account_id,
                    device_id=target.get('device_id'),
                    stage='finalize',
                    status='failed',
                    progress=progress,
                    message=error_text,
                    payload={'error': error_text, 'account_id': account_id, 'fallback': True},
                )
                await self._update_task_progress(batch_id, account_id, 'failed', progress, error_text)

        tasks = [asyncio.create_task(_run_with_guards(target)) for target in ordered_targets]
        self._register_active_tasks(batch_id, tasks)
        try:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for result in results:
                if isinstance(result, Exception) and not isinstance(result, asyncio.CancelledError):
                    logger.exception('批量养号 gather 捕获异常: {}', result)
        finally:
            self._unregister_active_tasks(batch_id)

        await self._finalize_orphan_tasks(batch_id, cancelled=self._is_cancel_requested(batch_id))
        success_count, failed_count, cancelled_count = await self._read_batch_counters(batch_id)
        final_status = self._determine_final_batch_status(
            success_count,
            failed_count,
            cancelled_count,
            cancel_requested=self._is_cancel_requested(batch_id),
        )
        await self._update_batch_status(
            batch_id,
            final_status,
            success_count=success_count,
            failed_count=failed_count,
            cancelled_count=cancelled_count,
        )
        await push_task_progress_update(batch_id, {
            'batch_id': batch_id,
            'status': final_status,
            'task_type': 'nurture',
            'success_count': success_count,
            'failed_count': failed_count,
            'cancelled_count': cancelled_count,
            'flow_steps': self.get_flow_steps(),
        })
        self._clear_cancel_request(batch_id)

    @staticmethod
    def _coerce_account_ids(values: Any) -> List[int]:
        result: List[int] = []
        for item in values or []:
            try:
                value = int(item)
            except Exception:
                continue
            if value > 0 and value not in result:
                result.append(value)
        return result

    async def _load_offline_cloud_fallbacks(
        self,
        account_ids: set[int],
        account_map: Dict[int, Dict[str, Any]],
    ) -> Dict[int, Dict[str, Any]]:
        fallback_ids = [
            int(account_id)
            for account_id in sorted(account_ids)
            if int(account_id) in account_map
            and not (
                (account_map.get(int(account_id)) or {}).get('current_slot_index')
                or ((((account_map.get(int(account_id)) or {}).get('runtime_history_preview') or [{}])[0] or {}).get('slot_index'))
            )
            and str((account_map.get(int(account_id)) or {}).get('xhs_user_id') or '').strip()
        ]
        if not fallback_ids:
            return {}
        inventory_by_name = await self._load_host_cloud_inventory()
        if not inventory_by_name:
            return {}

        params = {f'account_id_{index}': int(account_id) for index, account_id in enumerate(fallback_ids)}
        placeholders = ', '.join(f':account_id_{index}' for index in range(len(fallback_ids)))
        result = await self.db.execute(
            text(
                f"""
                SELECT a.id AS account_id,
                       a.xhs_user_id,
                       ci.id AS cloud_instance_id,
                       ci.cloud_name,
                       ci.slot_id,
                       s.index_num AS slot_index,
                       ci.local_device_id AS device_id,
                       d.device_name,
                       d.proxy_ip AS device_proxy_ip,
                       d.proxy_region AS device_proxy_region,
                       ci.runtime_ip,
                       ci.host_ip,
                       ci.api_port,
                       ci.adb_port,
                       ci.status,
                       ci.is_running
                FROM accounts a
                JOIN cloud_instances ci ON ci.cloud_name = a.xhs_user_id
                LEFT JOIN slots s ON s.id = ci.slot_id
                LEFT JOIN devices d ON d.id = ci.local_device_id
                WHERE a.id IN ({placeholders})
                ORDER BY a.id
                """
            ),
            params,
        )
        fallback_map: Dict[int, Dict[str, Any]] = {}
        for row in result.fetchall():
            account_id = int(row[0])
            cloud_name = str(row[3] or '').strip()
            inventory_item = inventory_by_name.get(cloud_name)
            if not cloud_name or not inventory_item:
                continue
            inventory_slot_index = inventory_item.get('indexNum') or inventory_item.get('index_num')
            if inventory_slot_index in (None, ''):
                continue
            api_port = self._extract_host_port(inventory_item, '9082/tcp') or row[12]
            adb_port = self._extract_host_port(inventory_item, '5555/tcp') or row[13]
            fallback_map[account_id] = {
                'account_id': account_id,
                'xhs_user_id': str(row[1] or '').strip(),
                'cloud_instance_id': row[2],
                'cloud_name': cloud_name,
                'slot_id': row[4],
                'slot_index': int(inventory_slot_index),
                'device_id': row[6],
                'device_name': str(row[7] or '').strip(),
                'device_proxy_ip': str(row[8] or '').strip(),
                'device_proxy_region': str(row[9] or '').strip(),
                'runtime_ip': str(inventory_item.get('ip') or row[10] or '').strip(),
                'host_ip': str(row[11] or '').strip() or str(self.settings.MYT_HOST_IP or '').strip(),
                'api_port': api_port,
                'adb_port': adb_port,
                'status': str(inventory_item.get('status') or row[14] or '').strip(),
                'is_running': str(inventory_item.get('status') or '').strip().lower() == 'running' or bool(row[15]),
                'source': 'host_slot_inventory',
            }
        return fallback_map

    async def _load_host_cloud_inventory(self) -> Dict[str, Dict[str, Any]]:
        host_api = getattr(self, 'host_api', None)
        if host_api is None:
            return {}
        try:
            payload = await host_api.list_android_clouds()
        except Exception:
            return {}
        inventory: Dict[str, Dict[str, Any]] = {}
        for item in host_api.extract_items(payload):
            name = str(item.get('name') or '').strip()
            if not name:
                continue
            inventory[name] = dict(item)
        return inventory

    async def _mark_account_cancelled(self, batch_id: str, target: Dict[str, Any], message: str) -> None:
        account_id = int(target['account_id'])
        progress = self._account_progress_cache.get((batch_id, account_id), 0)
        await self._update_task_progress(batch_id, account_id, 'cancelled', progress, message)
        await self._append_task_log(
            batch_id=batch_id,
            account_id=account_id,
            device_id=target.get('device_id'),
            stage='cancelled',
            status='cancelled',
            progress=progress,
            message=message,
            payload={'account_id': account_id, 'cancelled': True},
        )

    async def _execute_single_account(self, batch_id: str, target: Dict[str, Any], config: Dict[str, Any]) -> None:
        account_id = int(target['account_id'])
        account_name = target['account_name']
        device_id = target.get('device_id')
        effective_config = self._resolve_account_specific_config(config, account_id)
        runtime_target: Optional[Dict[str, Any]] = None
        selected_proxy_ip = ''
        proxy_reservation_owner = self._proxy_reservation_owner(batch_id, account_id)
        order_lease_exit_stack = AsyncExitStack()
        try:
            await self._update_task_progress(batch_id, account_id, 'running', 3, f'开始养号：{account_name}')
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='prepare_target',
                status='running',
                progress=3,
                message=f'准备账号运行环境：{account_name}',
                payload={'target': target},
            )

            runtime_target = self._normalize_runtime_target_host(await self._ensure_target_cloud_running(target))
            await self._update_task_progress(batch_id, account_id, 'running', 10, f"云机已就绪：{runtime_target.get('cloud_name')}")
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='prepare_target',
                status='success',
                progress=10,
                message=f"云机已就绪：{runtime_target.get('cloud_name')}（坑位 {target.get('slot_index')}）",
                payload=runtime_target,
            )
            await self._wait_for_runtime_device_ready(runtime_target, effective_config)
            await self._update_task_progress(batch_id, account_id, 'running', 11, '设备接口已就绪')
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='prepare_target',
                status='success',
                progress=11,
                message='设备接口已就绪，准备进入 UI 预检',
                payload={
                    'cloud_name': runtime_target.get('cloud_name'),
                    'host_ip': runtime_target.get('host_ip'),
                    'api_port': runtime_target.get('api_port'),
                    'adb_port': runtime_target.get('adb_port'),
                },
            )
            runtime_target = await self._ensure_runtime_ui_ready(
                batch_id,
                account_id,
                device_id,
                runtime_target,
                allow_cloud_restart=True,
            )
            order_id_value = self._coerce_int(target.get('order_id'), 0, minimum=0)
            if order_id_value > 0:
                with contextlib.suppress(Exception):
                    await self._release_inactive_proxy_order_lease(order_id_value)
                lease_cloud_name = str(runtime_target.get('cloud_name') or target.get('cloud_name') or '').strip() or None
                try:
                    lease_slot_index = int(target.get('slot_index'))
                except Exception:
                    lease_slot_index = None
                if lease_slot_index is not None and lease_slot_index <= 0:
                    lease_slot_index = None
                lease_owner_key = f'nurture:{batch_id}:{account_id}:{uuid.uuid4().hex[:8]}'
                await order_lease_exit_stack.enter_async_context(
                    ProxyOrderLeaseService.hold_orders(
                        [order_id_value],
                        owner_type='batch_nurture',
                        owner_key=lease_owner_key,
                        holder_label=f'养号任务:{batch_id}/{account_id}',
                        cloud_name=lease_cloud_name,
                        slot_index=lease_slot_index,
                        lease_reason='batch_nurture_run',
                        lease_meta={
                            'batch_id': batch_id,
                            'account_id': account_id,
                            'device_id': device_id,
                        },
                    )
                )
                await self._append_task_log(
                    batch_id=batch_id,
                    account_id=account_id,
                    device_id=device_id,
                    stage='prepare_target',
                    status='running',
                    progress=12,
                    message=f'已锁定代理 order：{order_id_value}，避免与其他计划互相换 IP',
                    payload={
                        'order_id': order_id_value,
                        'cloud_name': lease_cloud_name,
                        'slot_index': lease_slot_index,
                    },
                )
            if self._is_cancel_requested(batch_id):
                raise asyncio.CancelledError

            selected_proxy = await self._prepare_proxy_and_location(
                target,
                runtime_target,
                effective_config,
                batch_id=batch_id,
                account_id=account_id,
            )
            selected_proxy_ip = str(selected_proxy.get('ip') or '').strip()
            await self._persist_proxy_observation(target, selected_proxy)
            old_ip = str(selected_proxy.get('previous_proxy_ip') or target.get('current_ip') or '').strip()
            new_ip = str(selected_proxy.get('ip') or '').strip()
            region_text = str(selected_proxy.get('area_name') or selected_proxy.get('regionName') or target.get('proxy_region') or '').strip()
            city_text = str(selected_proxy.get('city') or '').strip()
            match_scope = str(selected_proxy.get('match_scope') or '').strip().lower()
            if match_scope != 'city':
                city_text = ''
            match_suffix = ''
            if match_scope == 'city':
                match_suffix = ' · 同市优先'
            elif match_scope == 'region':
                match_suffix = ' · 同省兜底'
            provider_label = self._proxy_provider_label(
                selected_proxy.get('proxy_provider') or effective_config.get('proxy_provider')
            )
            if old_ip and new_ip and old_ip == new_ip:
                proxy_message = f"复用当前 IP：{new_ip} · {region_text or '未识别地区'} {city_text}{match_suffix}".strip()
            else:
                proxy_message = f"{provider_label}换线 IP：{old_ip or '-'} → {new_ip or '-'} · {region_text or '未识别地区'} {city_text}{match_suffix}".strip()
            await self._update_task_progress(batch_id, account_id, 'running', 34, proxy_message)
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='switch_proxy',
                status='success',
                progress=24,
                message=proxy_message,
                payload=selected_proxy,
            )
            fingerprint_sync_ok = bool(selected_proxy.get('_fingerprint_sync_ok', True))
            fingerprint_sync_message = str(
                selected_proxy.get('_fingerprint_sync_message')
                or ('定位与指纹同步完成' if fingerprint_sync_ok else '定位/指纹同步异常，已继续养号')
            ).strip()
            fingerprint_payload = {
                'lat': selected_proxy.get('lat'),
                'lon': selected_proxy.get('lon'),
                'timezone': selected_proxy.get('timezone'),
                'country': selected_proxy.get('countryCode') or selected_proxy.get('country'),
                'attempts_used': selected_proxy.get('_fingerprint_sync_attempts_used'),
                'error': selected_proxy.get('_fingerprint_sync_error'),
                'continued': not fingerprint_sync_ok,
            }
            if not fingerprint_sync_ok:
                await self._update_task_progress(batch_id, account_id, 'running', 34, fingerprint_sync_message)
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='sync_fingerprint',
                status='success' if fingerprint_sync_ok else 'warning',
                progress=34,
                message=fingerprint_sync_message,
                payload=fingerprint_payload,
            )
            if self._is_cancel_requested(batch_id):
                raise asyncio.CancelledError

            options = self._build_nurture_options(effective_config)
            mode_text = '主页信息流' if options.browse_entry_mode == 'home_feed' else f'{len(options.search_tasks)} 组搜索任务'
            await self._update_task_progress(batch_id, account_id, 'running', 46, f'开始执行养号：{mode_text}')
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='launch_nurture',
                status='running',
                progress=48,
                message='启动小红书养号脚本',
                payload={
                    'search_tasks': [
                        {
                            'keyword': item.keyword,
                            'target_users': list(item.target_users),
                            'note_title_keywords': list(item.note_title_keywords),
                        }
                        for item in options.search_tasks
                    ],
                    'duration_minutes': options.duration_minutes,
                    'effective_config': {
                        'like': False if self._uses_home_feed_browse_mode(effective_config) or bool(effective_config.get('browse_only', False)) else effective_config.get('like', True),
                        'collect': False if self._uses_home_feed_browse_mode(effective_config) or bool(effective_config.get('browse_only', False)) else effective_config.get('collect', True),
                        'browse_only': bool(effective_config.get('browse_only', False)),
                        'browse_entry_mode': self._normalize_browse_entry_mode(effective_config.get('browse_entry_mode')),
                        'comment_pool_size': 0 if self._uses_home_feed_browse_mode(effective_config) else len(self._normalize_comment_pool(effective_config)),
                        'max_comments': None if self._uses_home_feed_browse_mode(effective_config) else effective_config.get('max_comments'),
                        'target_notes_per_user': effective_config.get('target_notes_per_user'),
                        'max_iterations': effective_config.get('max_iterations'),
                    },
                },
            )
            runtime_target = self._normalize_runtime_target_host(runtime_target, preferred_port=runtime_target.get('adb_port'))
            nurture_result = await run_nurture(
                XHSNurtureRuntime(
                    host=str(runtime_target['host_ip']),
                    adb_port=int(runtime_target['adb_port']),
                    cloud_name=str(runtime_target['cloud_name']),
                ),
                options=options,
            )
            nurture_payload = dict(nurture_result.get('nurture') or {})
            iterations = list(nurture_payload.get('iterations') or [])
            summary_prefix = "养号完成" if nurture_result.get('success') else "养号未完成"
            summary_message = (
                f"{summary_prefix}：成功 {nurture_payload.get('iterations_success', 0)} 轮 / "
                f"总计 {nurture_payload.get('iterations_total', len(iterations))} 轮"
            )
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='nurture_iterations',
                status='success' if nurture_result.get('success') else 'failed',
                progress=82,
                message=summary_message,
                payload=nurture_result,
            )
            for iteration in iterations:
                await self._append_task_log(
                    batch_id=batch_id,
                    account_id=account_id,
                    device_id=device_id,
                    stage='nurture_iteration',
                    status='success' if iteration.get('success') else 'failed',
                    progress=80,
                    message=(
                        f"第 {iteration.get('iteration')} 轮 · "
                        f"{'主页信息流' if str(iteration.get('entry_mode') or '') == 'home_feed' else (iteration.get('keyword') or '搜索流')} · "
                        f"{'成功' if iteration.get('success') else '失败'}"
                    ),
                    payload=iteration,
                )

            if not nurture_result.get('success'):
                raise RuntimeError(str(nurture_result.get('error') or '养号未完成任何有效轮次'))

            profile_audit = await self._record_nurture_profile_audit(
                target=target,
                runtime_target=runtime_target,
                selected_proxy=selected_proxy,
                nurture_result=nurture_result,
            )
            profile_audit_summary = str(profile_audit.get('summary') or '').strip()
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='profile_audit',
                status=str(profile_audit.get('stage_status') or 'warning'),
                progress=92,
                message=profile_audit_summary or '资料核对已完成',
                payload={'profile_audit': profile_audit},
            )

            final_payload = {
                'account': {
                    'account_id': account_id,
                    'account_name': account_name,
                    'xhs_user_id': target.get('xhs_user_id'),
                    'phone': target.get('phone'),
                },
                'proxy': selected_proxy,
                'target': runtime_target,
                'nurturing': nurture_result,
                'profile_audit': profile_audit,
            }
            final_message = summary_message
            if profile_audit_summary:
                final_message = f"{summary_message} · {profile_audit_summary}"
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='finalize',
                status='success',
                progress=100,
                message=final_message,
                payload=final_payload,
            )
            await self._update_task_progress(batch_id, account_id, 'success', 100, final_message)
            await self._touch_account_after_success(account_id)
            await push_task_progress_update(batch_id, {
                'batch_id': batch_id,
                'account_id': account_id,
                'device_id': device_id,
                'status': 'success',
                'progress': 100,
                'message': final_message,
            })
        except asyncio.CancelledError:
            await self._mark_account_cancelled(batch_id, target, '批次暂停，当前养号已终止')
            raise
        except Exception as exc:  # noqa: BLE001
            error_text = self._describe_exception(exc) or '养号失败'
            current_progress = max(self._account_progress_cache.get((batch_id, account_id), 0), 1)
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='finalize',
                status='failed',
                progress=current_progress,
                message=error_text,
                payload={'error': error_text, 'target': target},
            )
            await self._update_task_progress(batch_id, account_id, 'failed', current_progress, error_text)
            await push_task_progress_update(batch_id, {
                'batch_id': batch_id,
                'account_id': account_id,
                'device_id': device_id,
                'status': 'failed',
                'progress': current_progress,
                'message': error_text,
            })
            if self._is_proxy_quota_exhausted_error(error_text):
                await self._pause_batch_for_proxy_quota(
                    batch_id=batch_id,
                    account_id=account_id,
                    device_id=device_id,
                    error_text=error_text,
                )
        finally:
            await order_lease_exit_stack.aclose()
            self._release_proxy_ip(owner=proxy_reservation_owner, proxy_ip=selected_proxy_ip)
            if self._is_cancel_requested(batch_id):
                await self._force_stop_xhs_app(runtime_target)
            should_stop_cloud = (
                bool(effective_config.get('stop_cloud_after_run', True))
                and runtime_target is not None
                and bool(runtime_target.get('started_by_task'))
            )
            if should_stop_cloud:
                try:
                    await self.host_api.stop_android_cloud(str(target['cloud_name']))
                except Exception:
                    pass

    async def _touch_account_after_success(self, account_id: int) -> None:
        async with AsyncSessionLocal() as db:
            await db.execute(
                text(
                    """
                    UPDATE accounts
                    SET last_active_at = CURRENT_TIMESTAMP,
                        last_login = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = :account_id
                    """
                ),
                {'account_id': int(account_id)},
            )
            await db.commit()

    async def _record_nurture_profile_audit(
        self,
        *,
        target: Dict[str, Any],
        runtime_target: Dict[str, Any],
        selected_proxy: Dict[str, Any],
        nurture_result: Dict[str, Any],
    ) -> Dict[str, Any]:
        account_id = int(target['account_id'])
        device_id = target.get('device_id')
        runtime_preview = list(target.get('runtime_history_preview') or [])
        primary_runtime = runtime_preview[0] if runtime_preview else {}
        final_profile = dict(nurture_result.get('final_profile') or {})
        account_snapshot = {
            'display_name': target.get('account_name'),
            'nickname': target.get('nickname'),
            'xhs_user_id': target.get('xhs_user_id'),
            'avatar_url': '',
            'avatar_local_path': '',
        }

        async with AsyncSessionLocal() as db:
            account = await db.get(Account, account_id)
            if account is not None:
                account_snapshot.update(
                    {
                        'display_name': getattr(account, 'display_name', None),
                        'nickname': getattr(account, 'nickname', None),
                        'xhs_user_id': getattr(account, 'xhs_user_id', None),
                        'avatar_url': getattr(account, 'avatar_url', None),
                        'avatar_local_path': getattr(account, 'avatar_local_path', None),
                    }
                )

            audit_payload = self._build_profile_audit_payload(
                account_snapshot=account_snapshot,
                target=target,
                final_profile=final_profile,
            )
            audit_payload['account_id'] = account_id
            audit_payload['account_name'] = self._clean_profile_field(target.get('account_name'))
            audit_payload['observed_ip'] = self._clean_profile_field(
                selected_proxy.get('ip') or target.get('current_ip')
            )
            audit_payload['proxy_region'] = self._clean_profile_field(
                selected_proxy.get('area_name')
                or selected_proxy.get('regionName')
                or target.get('proxy_region')
            )

            if account is None:
                return audit_payload

            slot = None
            cloud = None
            device = None

            slot_id = primary_runtime.get('slot_id') or getattr(account, 'last_runtime_slot_id', None)
            cloud_instance_id = (
                primary_runtime.get('cloud_instance_id')
                or target.get('cloud_instance_id')
                or getattr(account, 'last_runtime_cloud_id', None)
            )
            if slot_id not in (None, ''):
                try:
                    slot = await db.get(Slot, int(slot_id))
                except Exception:
                    slot = None
            if cloud_instance_id not in (None, ''):
                try:
                    cloud = await db.get(CloudInstance, int(cloud_instance_id))
                except Exception:
                    cloud = None
            if device_id not in (None, ''):
                try:
                    device = await db.get(Device, int(device_id))
                except Exception:
                    device = None

            await AccountProfileObservationService.record_observation(
                db,
                account=account,
                source='nurture_profile_audit',
                owner_profile={
                    'owner_name': audit_payload.get('observed_nickname'),
                    'owner_user_id': audit_payload.get('observed_xhs_user_id'),
                },
                device=device,
                slot=slot,
                cloud=cloud,
                payload_json={
                    'profile_audit': audit_payload,
                    'final_profile': final_profile,
                    'selected_proxy': {
                        'ip': selected_proxy.get('ip'),
                        'area_name': selected_proxy.get('area_name') or selected_proxy.get('regionName'),
                        'city': selected_proxy.get('city'),
                    },
                    'runtime_target': {
                        'cloud_name': runtime_target.get('cloud_name'),
                        'host_ip': runtime_target.get('host_ip'),
                        'adb_port': runtime_target.get('adb_port'),
                    },
                },
                dedupe_window_seconds=300,
            )
            await db.commit()
            return audit_payload

    async def _persist_proxy_observation(self, target: Dict[str, Any], selected_proxy: Dict[str, Any]) -> None:
        account_id = int(target['account_id'])
        device_id = target.get('device_id')
        runtime_preview = list(target.get('runtime_history_preview') or [])
        primary_runtime = runtime_preview[0] if runtime_preview else {}
        proxy_ip = str(selected_proxy.get('ip') or '').strip()
        proxy_region = str(selected_proxy.get('area_name') or selected_proxy.get('regionName') or '').strip()
        payload = self._make_json_safe(
            {
                'target': target,
                'selected_proxy': selected_proxy,
                'source': 'batch_nurture_service',
            }
        )
        async with AsyncSessionLocal() as db:
            await db.execute(
                text(
                    """
                    UPDATE accounts
                    SET current_ip = :current_ip,
                        proxy_region = :proxy_region,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = :account_id
                    """
                ),
                {
                    'account_id': account_id,
                    'current_ip': proxy_ip or None,
                    'proxy_region': proxy_region or None,
                },
            )
            if device_id:
                await db.execute(
                    text(
                        """
                        UPDATE devices
                        SET proxy_ip = :proxy_ip,
                            proxy_region = :proxy_region,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = :device_id
                        """
                    ),
                    {
                        'device_id': int(device_id),
                        'proxy_ip': proxy_ip or None,
                        'proxy_region': proxy_region or None,
                    },
                )
            await db.execute(
                text(
                    """
                    INSERT INTO account_profile_observations (
                        account_id, source, observed_name, observed_display_name, observed_nickname,
                        observed_xhs_user_id, observed_ip, proxy_region, slot_id, cloud_instance_id, device_id,
                        payload_json, observed_at, created_at
                    ) VALUES (
                        :account_id, :source, :observed_name, :observed_display_name, :observed_nickname,
                        :observed_xhs_user_id, :observed_ip, :proxy_region, :slot_id, :cloud_instance_id, :device_id,
                        :payload_json, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                    )
                    """
                ),
                {
                    'account_id': account_id,
                    'source': 'nurture_proxy_switch',
                    'observed_name': target.get('account_name') or target.get('nickname') or target.get('xhs_user_id'),
                    'observed_display_name': target.get('account_name') or target.get('nickname'),
                    'observed_nickname': target.get('nickname') or target.get('account_name'),
                    'observed_xhs_user_id': target.get('xhs_user_id') or None,
                    'observed_ip': proxy_ip or None,
                    'proxy_region': proxy_region or None,
                    'slot_id': primary_runtime.get('slot_id'),
                    'cloud_instance_id': primary_runtime.get('cloud_instance_id'),
                    'device_id': int(device_id) if device_id else None,
                    'payload_json': json.dumps(payload, ensure_ascii=False),
                },
            )
            await db.commit()

    async def _ensure_target_cloud_running(self, target: Dict[str, Any]) -> Dict[str, Any]:
        slot_index = int(target['slot_index'])
        cloud_name = str(target['cloud_name'])
        payload = await self.host_api.list_android_clouds(index_num=slot_index)
        items = self.host_api.extract_items(payload)
        target_item = None
        running_others: List[str] = []
        for item in items:
            name = str(item.get('name') or '').strip()
            if name == cloud_name:
                target_item = item
            if str(item.get('status') or '').strip().lower() == 'running' and name and name != cloud_name:
                running_others.append(name)
        for other in running_others:
            await self.host_api.stop_android_cloud(other)
        if running_others:
            await asyncio.sleep(3)

        if target_item is None:
            payload = await self.host_api.list_android_clouds(name=cloud_name)
            for item in self.host_api.extract_items(payload):
                if str(item.get('name') or '').strip() == cloud_name:
                    target_item = item
                    break
        if target_item is None:
            available_clouds = [
                str(item.get('name') or '').strip()
                for item in items
                if str(item.get('name') or '').strip()
            ]
            available_text = '、'.join(available_clouds[:8]) if available_clouds else '无'
            backup_candidates = self._find_local_xhs_app_backups(cloud_name)
            if backup_candidates:
                backup_hint = (
                    f'；已发现 {len(backup_candidates)} 份应用备份，可先复制模板云机到坑位 {slot_index}'
                    f' 再恢复最近备份：{backup_candidates[0]}'
                )
            else:
                backup_hint = '；未发现可直接恢复的应用备份，需要先重绑现存云机或重新注册/导回'
            raise RuntimeError(
                f'账号云机实体已不在当前宿主机：{cloud_name}（坑位 {slot_index}）'
                f'；当前坑位可见云机：{available_text}{backup_hint}'
            )

        started_by_task = False
        if str(target_item.get('status') or '').strip().lower() != 'running':
            result = await self.host_api.start_android_cloud(cloud_name)
            if not self.host_api.is_success(result):
                error_text = str(result.get('message') or result.get('error') or f'启动云机失败：{cloud_name}').strip()
                if 'port is already allocated' in error_text.lower():
                    with contextlib.suppress(Exception):
                        await self.host_api.stop_android_cloud(cloud_name)
                    await asyncio.sleep(4)
                    result = await self.host_api.start_android_cloud(cloud_name)
                    if not self.host_api.is_success(result):
                        raise RuntimeError(result.get('message') or result.get('error') or error_text)
                else:
                    raise RuntimeError(error_text)
            target_item = await self.host_api.wait_for_cloud(cloud_name, desired_status='running', timeout=240)
            if not target_item:
                raise RuntimeError(f'云机未在规定时间进入 running：{cloud_name}')
            started_by_task = True
        summary = self._summarize_cloud(target_item)
        summary['started_by_task'] = started_by_task
        summary['was_running_before'] = not started_by_task
        return summary

    async def _restart_cloud_runtime(self, runtime_target: Dict[str, Any], *, reason: str = '') -> Dict[str, Any]:
        cloud_name = str(runtime_target.get('cloud_name') or '').strip()
        if not cloud_name:
            raise RuntimeError('缺少 cloud_name，无法重启云机')
        try:
            result = await self.host_api.restart_android_cloud(cloud_name)
        except Exception:
            with contextlib.suppress(Exception):
                await self.host_api.stop_android_cloud(cloud_name)
            await asyncio.sleep(4)
            result = await self.host_api.start_android_cloud(cloud_name)
        if not self.host_api.is_success(result):
            raise RuntimeError(result.get('message') or result.get('error') or f'重启云机失败：{cloud_name}')
        target_item = await self.host_api.wait_for_cloud(cloud_name, desired_status='running', timeout=240)
        if not target_item:
            raise RuntimeError(f'云机未在规定时间重启恢复：{cloud_name}')
        summary = self._summarize_cloud(target_item)
        summary['started_by_task'] = bool(runtime_target.get('started_by_task'))
        summary['was_running_before'] = bool(runtime_target.get('was_running_before', not summary['started_by_task']))
        summary['restarted_by_task'] = True
        if reason:
            summary['restart_reason'] = reason
        return summary

    async def _wait_for_runtime_device_ready(self, runtime_target: Dict[str, Any], config: Dict[str, Any]) -> None:
        helper = XHSRegistrationPipeline(db=None, event_callback=None)
        try:
            ready_result = await helper._wait_for_device_ready(
                {
                    'cloud': {'name': runtime_target.get('cloud_name')},
                    'device_name': runtime_target.get('cloud_name'),
                    'host_ip': runtime_target.get('host_ip'),
                    'api_port': runtime_target.get('api_port'),
                    'adb_port': runtime_target.get('adb_port'),
                },
                {
                    'device_ready_timeout_seconds': config.get('device_ready_timeout_seconds', 120),
                    'device_ready_check_interval_seconds': config.get('device_ready_check_interval_seconds', 5),
                    'device_ready_stable_checks': config.get('device_ready_stable_checks', 2),
                    'device_restart_attempts': 0,
                },
                allow_restart=False,
                require_host_adb=True,
            )
        finally:
            await helper.host_api.close()
        if not ready_result.get('success'):
            raise RuntimeError(str(ready_result.get('error') or '设备接口未就绪'))

    async def _release_inactive_proxy_order_lease(self, order_id: int) -> bool:
        if int(order_id or 0) <= 0:
            return False
        lease = await ProxyOrderLeaseService._fetch_lease_async(int(order_id))
        if not lease or not lease.get('is_active'):
            return False
        owner_type = str(lease.get('owner_type') or '').strip()
        owner_key = str(lease.get('owner_key') or '').strip()
        if owner_type != 'batch_nurture' or not owner_key:
            return False
        batch_id = ''
        parts = owner_key.split(':')
        if len(parts) >= 2:
            batch_id = parts[1].strip()
        if not batch_id:
            return False
        result = await self.db.execute(
            text("SELECT status FROM batch_tasks WHERE batch_id = :batch_id AND task_type = 'nurture' LIMIT 1"),
            {'batch_id': batch_id},
        )
        row = result.fetchone()
        batch_status = str((row[0] if row else '') or '').strip().lower()
        if batch_status in {'running', 'pending'} and self._has_active_worker(batch_id):
            return False
        return await ProxyOrderLeaseService.release(
            int(order_id),
            owner_type=owner_type,
            owner_key=owner_key,
        )

    async def _ensure_runtime_ui_ready(
        self,
        batch_id: str,
        account_id: int,
        device_id: Optional[int],
        runtime_target: Dict[str, Any],
        *,
        allow_cloud_restart: bool = True,
    ) -> Dict[str, Any]:
        async def _run_preflight(active_target: Dict[str, Any]) -> Dict[str, Any]:
            normalized_target = self._normalize_runtime_target_host(active_target, preferred_port=active_target.get('adb_port'))
            return await preflight_nurture_runtime(
                XHSNurtureRuntime(
                    host=str(normalized_target['host_ip']),
                    adb_port=int(normalized_target['adb_port']),
                    cloud_name=str(normalized_target['cloud_name']),
                )
            )

        try:
            runtime_target = self._normalize_runtime_target_host(runtime_target, preferred_port=runtime_target.get('adb_port'))
            snapshot = await _run_preflight(runtime_target)
            home_ready = bool(snapshot.get('home_ready', True))
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='prepare_target',
                status='success' if home_ready else 'warning',
                progress=12,
                message='云机 UI 预检通过' if home_ready else '云机 UI 预检通过，但未强制回首页，交由搜索流程自行纠偏',
                payload={'runtime_target': runtime_target, 'ui_snapshot': snapshot, 'home_ready': home_ready},
            )
            return runtime_target
        except Exception as exc:  # noqa: BLE001
            error_text = self._describe_exception(exc) or '云机 UI 预检失败'
            if self._should_retry_ui_preflight_locally(error_text):
                await self._append_task_log(
                    batch_id=batch_id,
                    account_id=account_id,
                    device_id=device_id,
                    stage='prepare_target',
                    status='warning',
                    progress=12,
                    message=f'云机 UI 预检异常，先尝试本地恢复：{error_text}',
                    payload={'runtime_target': runtime_target, 'error': error_text, 'local_retry': True},
                )
                with contextlib.suppress(Exception):
                    await self._force_stop_xhs_app(runtime_target)
                await asyncio.sleep(2)
                with contextlib.suppress(Exception):
                    await self._wait_for_runtime_device_ready(runtime_target, {
                        'device_ready_timeout_seconds': 45,
                        'device_ready_check_interval_seconds': 5,
                        'device_ready_stable_checks': 1,
                    })
                try:
                    snapshot = await _run_preflight(runtime_target)
                    await self._append_task_log(
                        batch_id=batch_id,
                        account_id=account_id,
                        device_id=device_id,
                        stage='prepare_target',
                        status='success',
                        progress=12,
                        message='本地恢复后 UI 预检通过',
                        payload={'runtime_target': runtime_target, 'ui_snapshot': snapshot, 'local_retry': True},
                    )
                    return runtime_target
                except Exception as retry_exc:  # noqa: BLE001
                    error_text = self._describe_exception(retry_exc) or error_text
            should_restart = allow_cloud_restart and self._should_restart_cloud_for_ui_error(error_text)
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='prepare_target',
                status='warning' if should_restart else 'failed',
                progress=12,
                message=f'云机 UI 异常：{error_text}',
                payload={'runtime_target': runtime_target, 'error': error_text, 'allow_cloud_restart': allow_cloud_restart, 'should_restart': should_restart},
            )
            if not should_restart:
                raise RuntimeError(f'云机 UI 异常：{error_text}')

            await self._update_task_progress(batch_id, account_id, 'running', 12, '检测到 UI 异常，正在重启云机后重试')
            restarted_target = self._normalize_runtime_target_host(
                await self._restart_cloud_runtime(runtime_target, reason=error_text),
                preferred_port=runtime_target.get('adb_port'),
            )
            await self._wait_for_runtime_device_ready(
                restarted_target,
                {
                    'device_ready_timeout_seconds': 180,
                    'device_ready_check_interval_seconds': 5,
                    'device_ready_stable_checks': 1,
                },
            )
            snapshot = await _run_preflight(restarted_target)
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='prepare_target',
                status='success',
                progress=12,
                message='云机重启后 UI 预检通过',
                payload={'runtime_target': restarted_target, 'ui_snapshot': snapshot, 'restarted': True},
            )
            return restarted_target

    def _summarize_cloud(self, item: Dict[str, Any]) -> Dict[str, Any]:
        api_port = self._extract_host_port(item, '9082/tcp') or self._extract_host_port(item, '3001/tcp')
        adb_port = self._extract_host_port(item, '5555/tcp')
        if not api_port or not adb_port:
            raise RuntimeError(f"云机缺少 api_port/adb_port：{item.get('name')}")
        resolved_host_ip = self._resolve_target_host_ip(
            {
                'host_ip': self.settings.MYT_HOST_IP,
                'api_port': api_port,
                'adb_port': adb_port,
            },
            preferred_port=adb_port,
        )
        return {
            'cloud_name': item.get('name'),
            'slot': item.get('indexNum') or item.get('index_num'),
            'host_ip': resolved_host_ip,
            'source_host_ip': str(self.settings.MYT_HOST_IP or '').strip(),
            'runtime_ip': item.get('ip'),
            'api_port': int(api_port),
            'adb_port': int(adb_port),
        }

    @staticmethod
    def _extract_host_port(item: Dict[str, Any], container_port: str) -> Optional[int]:
        bindings = (item.get('portBindings') or {}).get(container_port) or []
        if not bindings:
            return None
        try:
            return int(bindings[0].get('HostPort'))
        except Exception:
            return None

    async def _load_running_public_proxy_ips(
        self,
        *,
        exclude_account_id: Optional[int] = None,
        exclude_cloud_name: Optional[str] = None,
    ) -> List[str]:
        result = await self.db.execute(
            text(
                """
                SELECT DISTINCT COALESCE(NULLIF(d.proxy_ip, ''), NULLIF(a.current_ip, '')) AS public_proxy_ip
                FROM account_runtime_bindings arb
                JOIN cloud_instances ci ON ci.id = arb.cloud_instance_id
                LEFT JOIN devices d ON d.id = ci.local_device_id
                LEFT JOIN accounts a ON a.id = arb.account_id
                WHERE arb.is_current = 1
                  AND arb.ended_at IS NULL
                  AND COALESCE(ci.is_running, 0) = 1
                  AND (:exclude_account_id IS NULL OR arb.account_id != :exclude_account_id)
                  AND (:exclude_cloud_name = '' OR ci.cloud_name != :exclude_cloud_name)
                """
            ),
            {
                'exclude_account_id': int(exclude_account_id) if exclude_account_id else None,
                'exclude_cloud_name': str(exclude_cloud_name or '').strip(),
            },
        )
        items: List[str] = []
        for row in result.fetchall():
            ip_value = str((row[0] if row else '') or '').strip()
            if not ip_value or self._is_private_like_ip(ip_value) or ip_value in items:
                continue
            items.append(ip_value)
        return items

    async def _prepare_proxy_and_location(
        self,
        target: Dict[str, Any],
        runtime_target: Dict[str, Any],
        config: Dict[str, Any],
        *,
        batch_id: str,
        account_id: int,
    ) -> Dict[str, Any]:
        proxy_helper = XHSRegistrationPipeline(db=None, event_callback=None)
        owner = self._proxy_reservation_owner(batch_id, account_id)
        selected: Optional[Dict[str, Any]] = None
        try:
            async with self._acquire_resource_locks(['proxy-selection']):
                exclude_proxy_ips: List[str] = []
                current_ip = str(target.get('current_ip') or '').strip()
                current_ip_public = bool(current_ip) and not self._is_private_like_ip(current_ip)
                proxy_provider = self._normalize_proxy_provider(config.get('proxy_provider'))
                use_canghai_provider = proxy_provider == 'canghaiip'
                allow_reuse_current_proxy = bool(config.get('allow_reuse_current_proxy', True))
                force_new_proxy_ip = bool(config.get('force_new_proxy_ip', False))
                current_order_proxy_ip = ''
                runtime_active_proxy: Dict[str, Any] = {}
                if use_canghai_provider:
                    with contextlib.suppress(Exception):
                        runtime_active_proxy = await self._query_runtime_active_proxy(runtime_target)
                runtime_active_proxy_ip = str(runtime_active_proxy.get('ip') or '').strip()
                order_id_value = self._coerce_int(target.get('order_id'), 0, minimum=0)
                if use_canghai_provider and order_id_value > 0 and allow_reuse_current_proxy and not force_new_proxy_ip:
                    try:
                        canghai_client = build_canghaiip_client_from_settings(self.settings, config)
                        current_order_proxy = await asyncio.to_thread(
                            canghai_client.get_current_child_proxy,
                            int(order_id_value),
                            cid=int(config.get('canghaiip_exchange_cid') or self.settings.CANGHAIIP_DEFAULT_CID or 30),
                        )
                        current_order_proxy_ip = str((current_order_proxy or {}).get('ip') or '').strip()
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            '养号代理预检读取当前子代理失败: batch_id={} account_id={} order_id={} error={}',
                            batch_id,
                            account_id,
                            order_id_value,
                            self._describe_exception(exc),
                        )
                if current_ip_public and (not allow_reuse_current_proxy or force_new_proxy_ip):
                    exclude_proxy_ips.append(current_ip)
                for item in target.get('ip_history') or []:
                    ip_value = str(item or '').strip()
                    if (
                        allow_reuse_current_proxy
                        and not force_new_proxy_ip
                        and current_order_proxy_ip
                        and ip_value == current_order_proxy_ip
                    ):
                        continue
                    if ip_value and ip_value not in exclude_proxy_ips:
                        exclude_proxy_ips.append(ip_value)
                for ip_value in self._reserved_proxy_ips(exclude_owner=owner):
                    if ip_value not in exclude_proxy_ips:
                        exclude_proxy_ips.append(ip_value)
                for ip_value in await self._load_running_public_proxy_ips(
                    exclude_account_id=account_id,
                    exclude_cloud_name=runtime_target.get('cloud_name'),
                ):
                    if ip_value not in exclude_proxy_ips:
                        exclude_proxy_ips.append(ip_value)
                exclude_proxy_ips = await XHSProxyReuseGuard.build_excluded_ips(
                    db=self.db,
                    current_device_id=target.get('device_id'),
                    current_cloud_instance_id=target.get('cloud_instance_id'),
                    current_cloud_name=runtime_target.get('cloud_name'),
                    base_excludes=exclude_proxy_ips,
                )
                if runtime_active_proxy_ip and runtime_active_proxy_ip in exclude_proxy_ips:
                    exclude_proxy_ips = [item for item in exclude_proxy_ips if item != runtime_active_proxy_ip]
                fallback_regions = self._normalize_text_list(config.get('fallback_target_region'))
                target_region = str(target.get('proxy_region') or '').strip() or (fallback_regions[0] if fallback_regions else '')
                if not target_region:
                    raise RuntimeError('当前账号缺少历史省份，且未配置 fallback_target_region')
                preferred_city = self._normalize_proxy_city(target.get('proxy_city') or '')
                proxy_test_timeout_seconds = self._coerce_float(
                    config.get('proxy_test_timeout_seconds'),
                    12.0,
                    minimum=1.0,
                )
                bandwidth_priority = config.get('proxy_bandwidth_priority') or config.get('canghaiip_bandwidth_priority') or [300, 200, 100]
                reuse_current_proxy_ignore_bandwidth = bool(
                    config.get('reuse_current_proxy_ignore_bandwidth', allow_reuse_current_proxy and not force_new_proxy_ip)
                )
                recent_old_ip_cooldown = await self._get_proxy_old_ip_cooldown(order_id_value) if use_canghai_provider else None
                can_reuse_current_order_proxy = bool(
                    use_canghai_provider
                    and
                    allow_reuse_current_proxy
                    and not force_new_proxy_ip
                    and current_ip_public
                    and current_order_proxy_ip
                    and current_ip == current_order_proxy_ip
                )
                can_reuse_runtime_active_proxy = bool(
                    use_canghai_provider
                    and allow_reuse_current_proxy
                    and not force_new_proxy_ip
                    and runtime_active_proxy_ip
                    and not self._is_private_like_ip(runtime_active_proxy_ip)
                    and runtime_active_proxy_ip not in exclude_proxy_ips
                )
                target_current_probe: Dict[str, Any] = {}
                if current_ip_public and current_ip not in exclude_proxy_ips:
                    if (
                        runtime_active_proxy_ip
                        and runtime_active_proxy_ip == current_ip
                        and runtime_active_proxy.get('port')
                    ):
                        target_current_probe = {
                            'protocol': str(config.get('proxy_protocol') or 'socks5'),
                            'ip': current_ip,
                            'endpoint_host': runtime_active_proxy.get('ip') or current_ip,
                            'port': runtime_active_proxy.get('port'),
                            'username': runtime_active_proxy.get('username') or '',
                            'password': runtime_active_proxy.get('password') or '',
                            'addr': runtime_active_proxy.get('addr') or '',
                            'source': 'runtime_active_proxy',
                        }
                    elif (
                        current_order_proxy_ip
                        and current_order_proxy_ip == current_ip
                        and (current_order_proxy or {}).get('port')
                    ):
                        target_current_probe = {
                            'protocol': str(config.get('proxy_protocol') or 'socks5'),
                            'ip': current_ip,
                            'endpoint_host': (current_order_proxy or {}).get('ip') or current_ip,
                            'port': (current_order_proxy or {}).get('port'),
                            'username': (current_order_proxy or {}).get('username') or '',
                            'password': (current_order_proxy or {}).get('password') or '',
                            'source': 'current_order_proxy',
                        }
                can_reuse_target_current_ip = bool(
                    use_canghai_provider
                    and allow_reuse_current_proxy
                    and not force_new_proxy_ip
                    and current_ip_public
                    and current_ip not in exclude_proxy_ips
                    and target_current_probe
                )
                if (
                    recent_old_ip_cooldown
                    and not can_reuse_current_order_proxy
                    and not can_reuse_runtime_active_proxy
                    and not can_reuse_target_current_ip
                ):
                    previous_proxy_ip = str(
                        recent_old_ip_cooldown.get('previous_proxy_ip')
                        or recent_old_ip_cooldown.get('current_ip')
                        or current_order_proxy_ip
                        or current_ip
                    ).strip()
                    recent_reason = str(recent_old_ip_cooldown.get('reason') or '').strip()
                    error_text = (
                        f'order {order_id_value} 最近调换仍返回旧 IP，已进入冷却，暂不重复申请'
                        + (f'（旧 IP: {previous_proxy_ip}）' if previous_proxy_ip else '')
                        + (f'：{recent_reason}' if recent_reason else '')
                    )
                    await self._append_task_log(
                        batch_id=batch_id,
                        account_id=account_id,
                        device_id=target.get('device_id'),
                        stage='switch_proxy',
                        status='failed',
                        progress=24,
                        message=f'换新 IP 失败：{error_text}',
                        payload={
                            'error': error_text,
                            'cooldown': recent_old_ip_cooldown,
                            'target': target,
                            'runtime_target': runtime_target,
                        },
                    )
                    raise RuntimeError(
                        error_text
                    )
                if can_reuse_runtime_active_proxy:
                    runtime_active_speedtest = await asyncio.to_thread(
                        proxy_helper._speedtest_proxy_sync,
                        {
                            'protocol': str(config.get('proxy_protocol') or 'socks5'),
                            'ip': runtime_active_proxy_ip,
                            'endpoint_host': runtime_active_proxy.get('ip') or runtime_active_proxy_ip,
                            'port': runtime_active_proxy.get('port'),
                            'username': runtime_active_proxy.get('username') or '',
                            'password': runtime_active_proxy.get('password') or '',
                        },
                        proxy_test_timeout_seconds,
                    )
                    if not bool((runtime_active_speedtest or {}).get('speedtest_ok')):
                        await self._append_task_log(
                            batch_id=batch_id,
                            account_id=account_id,
                            device_id=target.get('device_id'),
                            stage='switch_proxy',
                            status='warning',
                            progress=24,
                            message=(
                                '当前运行代理测速失败，放弃直接复用：'
                                + str((runtime_active_speedtest or {}).get('speedtest_error') or '测速失败').strip()
                            ),
                            payload={
                                'runtime_active_proxy': runtime_active_proxy,
                                'speedtest': runtime_active_speedtest,
                                'runtime_target': runtime_target,
                            },
                        )
                    else:
                        selected = {
                            'ip': runtime_active_proxy_ip,
                            'port': runtime_active_proxy.get('port'),
                            'username': runtime_active_proxy.get('username') or '',
                            'password': runtime_active_proxy.get('password') or '',
                            'previous_proxy_ip': runtime_active_proxy_ip,
                            'area_name': target_region,
                            'regionName': target_region,
                            'city': preferred_city or self._normalize_proxy_city(target.get('proxy_city') or ''),
                            'match_scope': 'city' if preferred_city else 'region',
                            'source': 'runtime_active_proxy_fast_path',
                            'proxy_provider': proxy_provider,
                            'status_result': runtime_active_proxy.get('status_result'),
                            'reused_runtime_active_proxy': True,
                            'speedtest_ok': True,
                            'best_latency_seconds': runtime_active_speedtest.get('best_latency_seconds'),
                            'best_download_kbps': runtime_active_speedtest.get('best_download_kbps'),
                        }
                        if runtime_active_proxy.get('addr'):
                            selected['addr'] = runtime_active_proxy.get('addr')
                        if runtime_active_proxy_ip:
                            self._reserve_proxy_ip(owner=owner, proxy_ip=runtime_active_proxy_ip)
                            await self._clear_proxy_old_ip_cooldown(order_id_value)
                        sync_result = await self._sync_fingerprint_with_retries(
                            runtime_target,
                            selected,
                            require_location_sync=bool(config.get('require_location_sync', True)),
                            attempts=self._coerce_int(config.get('fingerprint_sync_attempts'), 2, minimum=1),
                            retry_delay_seconds=self._coerce_float(config.get('fingerprint_sync_retry_delay_seconds'), 2.5, minimum=0.0),
                        )
                        if sync_result.get('success'):
                            selected['_fingerprint_sync_ok'] = True
                            selected['_fingerprint_sync_message'] = '定位与指纹同步完成'
                        else:
                            selected['_fingerprint_sync_ok'] = False
                            selected['_fingerprint_sync_error'] = sync_result.get('error')
                            selected['_fingerprint_sync_attempts_used'] = sync_result.get('attempts_used')
                            selected['_fingerprint_sync_message'] = str(sync_result.get('message') or '定位/指纹同步异常，已继续养号').strip()
                        return selected
                if can_reuse_target_current_ip and not can_reuse_runtime_active_proxy:
                    target_current_speedtest = await asyncio.to_thread(
                        proxy_helper._speedtest_proxy_sync,
                        {
                            'protocol': str(target_current_probe.get('protocol') or config.get('proxy_protocol') or 'socks5'),
                            'ip': current_ip,
                            'endpoint_host': target_current_probe.get('endpoint_host') or current_ip,
                            'port': target_current_probe.get('port'),
                            'username': target_current_probe.get('username') or '',
                            'password': target_current_probe.get('password') or '',
                        },
                        proxy_test_timeout_seconds,
                    )
                    if not bool((target_current_speedtest or {}).get('speedtest_ok')):
                        await self._append_task_log(
                            batch_id=batch_id,
                            account_id=account_id,
                            device_id=target.get('device_id'),
                            stage='switch_proxy',
                            status='warning',
                            progress=24,
                            message=(
                                '当前代理测速失败，放弃直接复用：'
                                + str((target_current_speedtest or {}).get('speedtest_error') or '测速失败').strip()
                            ),
                            payload={
                                'target_current_probe': target_current_probe,
                                'speedtest': target_current_speedtest,
                                'runtime_target': runtime_target,
                            },
                        )
                    else:
                        selected = {
                            'ip': current_ip,
                            'port': target_current_probe.get('port'),
                            'username': target_current_probe.get('username') or '',
                            'password': target_current_probe.get('password') or '',
                            'previous_proxy_ip': current_ip,
                            'area_name': target_region,
                            'regionName': target_region,
                            'city': preferred_city or self._normalize_proxy_city(target.get('proxy_city') or ''),
                            'match_scope': 'city' if preferred_city else 'region',
                            'source': 'target_current_ip_fast_path',
                            'proxy_provider': proxy_provider,
                            'reused_target_current_ip': True,
                            'speedtest_ok': True,
                            'best_latency_seconds': target_current_speedtest.get('best_latency_seconds'),
                            'best_download_kbps': target_current_speedtest.get('best_download_kbps'),
                        }
                        if target_current_probe.get('addr'):
                            selected['addr'] = target_current_probe.get('addr')
                        self._reserve_proxy_ip(owner=owner, proxy_ip=current_ip)
                        await self._clear_proxy_old_ip_cooldown(order_id_value)
                        sync_result = await self._sync_fingerprint_with_retries(
                            runtime_target,
                            selected,
                            require_location_sync=bool(config.get('require_location_sync', True)),
                            attempts=self._coerce_int(config.get('fingerprint_sync_attempts'), 2, minimum=1),
                            retry_delay_seconds=self._coerce_float(config.get('fingerprint_sync_retry_delay_seconds'), 2.5, minimum=0.0),
                        )
                        if sync_result.get('success'):
                            selected['_fingerprint_sync_ok'] = True
                            selected['_fingerprint_sync_message'] = '定位与指纹同步完成'
                        else:
                            selected['_fingerprint_sync_ok'] = False
                            selected['_fingerprint_sync_error'] = sync_result.get('error')
                            selected['_fingerprint_sync_attempts_used'] = sync_result.get('attempts_used')
                            selected['_fingerprint_sync_message'] = str(sync_result.get('message') or '定位/指纹同步异常，已继续养号').strip()
                        return selected
                proxy_config = {
                    'assign_proxy_before_register': True,
                    'proxy_provider': proxy_provider,
                    'proxy_protocol': str(config.get('proxy_protocol') or 'socks5'),
                    'proxy_type': int(config.get('proxy_type') or 2),
                    'proxy_warmup_seconds': float(config.get('proxy_warmup_seconds') or 3),
                    'proxy_target_region': [target_region],
                    'proxy_target_city': [preferred_city] if preferred_city else [],
                    'proxy_prefer_city_match': bool(preferred_city),
                    'proxy_city_fallback_to_region': True,
                    'require_proxy_region_match': True,
                    'require_new_proxy_ip': bool(force_new_proxy_ip),
                    'exclude_proxy_ips': exclude_proxy_ips,
                    'proxy_selection_attempts': self._coerce_int(config.get('proxy_selection_attempts'), 1, minimum=1),
                    'proxy_speedtest_retry_limit': self._coerce_int(config.get('proxy_speedtest_retry_limit'), 1, minimum=0),
                    'proxy_retry_only_on_speedtest': bool(config.get('proxy_retry_only_on_speedtest', True)),
                    'proxy_selection_retry_delay_seconds': self._coerce_float(config.get('proxy_selection_retry_delay_seconds'), 6.0, minimum=1.0),
                    'proxy_speedtest_settle_seconds': self._coerce_float(
                        config.get('proxy_speedtest_settle_seconds'),
                        8.0,
                        minimum=0.0,
                    ),
                    'proxy_same_ip_retest_attempts': self._coerce_int(
                        config.get('proxy_same_ip_retest_attempts'),
                        2,
                        minimum=0,
                    ),
                    'proxy_same_ip_retest_delay_seconds': self._coerce_float(
                        config.get('proxy_same_ip_retest_delay_seconds'),
                        5.0,
                        minimum=0.0,
                    ),
                    'proxy_api_ready_timeout_seconds': self._coerce_float(
                        config.get('proxy_api_ready_timeout_seconds'),
                        75.0,
                        minimum=10.0,
                    ),
                    'proxy_api_ready_check_interval_seconds': self._coerce_float(
                        config.get('proxy_api_ready_check_interval_seconds'),
                        2.5,
                        minimum=0.5,
                    ),
                    'proxy_api_ready_stable_checks': self._coerce_int(
                        config.get('proxy_api_ready_stable_checks'),
                        1,
                        minimum=1,
                    ),
                    'proxy_api_settle_seconds': self._coerce_float(
                        config.get('proxy_api_settle_seconds'),
                        2.0,
                        minimum=0.0,
                    ),
                    'allow_proxy_fallback_without_speedtest': bool(
                        config.get('allow_proxy_fallback_without_speedtest', True)
                    ),
                    'require_location_sync': bool(config.get('require_location_sync', True)),
                }
                if proxy_provider == 'benfuip':
                    proxy_config.update(
                        {
                            'benfuip_proxy_type': str(
                                config.get('benfuip_proxy_type')
                                or config.get('proxy_protocol')
                                or self.settings.BENFUIP_PROXY_TYPE
                                or 'socks5'
                            ).strip().lower(),
                            'benfuip_ipids': await self._resolve_benfuip_ipids(config),
                            'benfuip_live_exchange': bool(config.get('benfuip_live_exchange', False)),
                        }
                    )
                    if config.get('benfuip_change_cityid') not in (None, ''):
                        proxy_config['benfuip_change_cityid'] = int(config.get('benfuip_change_cityid'))
                    for key in ('benfuip_api_base_url', 'benfuip_userid', 'benfuip_apikey'):
                        value = config.get(key)
                        if value not in (None, ''):
                            proxy_config[key] = value
                else:
                    proxy_config.update(
                        {
                            'canghaiip_live_exchange': True,
                            'canghaiip_live_exchange_fallback_to_cache': False,
                            'canghaiip_exchange_mode': 'by_area',
                            'canghaiip_exchange_attempts': self._coerce_int(
                                config.get('canghaiip_exchange_attempts'),
                                1,
                                minimum=1,
                            ),
                            'canghaiip_exchange_area_name': target_region,
                            'canghaiip_exchange_prefer_keyword': preferred_city,
                            'canghaiip_order_ids': [int(target['order_id'])],
                            'canghaiip_bandwidth_priority': bandwidth_priority,
                            'reuse_current_proxy_ignore_bandwidth': reuse_current_proxy_ignore_bandwidth,
                            'include_host_inventory_for_bound_orders': False,
                        }
                    )
                try:
                    selected = await proxy_helper._assign_proxy_if_needed(runtime_target, proxy_config)
                    if selected is not None:
                        selected['proxy_provider'] = proxy_provider
                except Exception as exc:  # noqa: BLE001
                    error_text = self._describe_exception(exc)
                    can_fallback_to_target_current_ip = bool(
                        use_canghai_provider
                        and allow_reuse_current_proxy
                        and not force_new_proxy_ip
                        and current_ip_public
                        and current_ip
                        and self._is_running_cloud_order_occupied_error(error_text)
                    )
                    if can_fallback_to_target_current_ip:
                        selected = {
                            'ip': current_ip,
                            'previous_proxy_ip': current_ip,
                            'area_name': target_region,
                            'regionName': target_region,
                            'city': preferred_city or self._normalize_proxy_city(target.get('proxy_city') or ''),
                            'match_scope': 'city' if preferred_city else 'region',
                            'source': 'target_current_ip_order_occupied_fallback',
                            'proxy_provider': proxy_provider,
                            'reused_target_current_ip': True,
                            'fallback_due_to_running_cloud_order_occupied': True,
                        }
                        self._reserve_proxy_ip(owner=owner, proxy_ip=current_ip)
                        await self._clear_proxy_old_ip_cooldown(order_id_value)
                        await self._append_task_log(
                            batch_id=batch_id,
                            account_id=account_id,
                            device_id=target.get('device_id'),
                            stage='switch_proxy',
                            status='warning',
                            progress=24,
                            message=(
                                f'检测到 order {order_id_value} 被其他运行云机占用，'
                                f'已改为复用当前云机 IP：{current_ip}'
                            ),
                            payload={
                                'error': error_text,
                                'current_ip': current_ip,
                                'target': target,
                                'runtime_target': runtime_target,
                            },
                        )
                    else:
                        if use_canghai_provider and self._is_old_ip_exchange_error(error_text):
                            await self._set_proxy_old_ip_cooldown(
                                order_id_value,
                                batch_id=batch_id,
                                account_id=account_id,
                                previous_proxy_ip=current_order_proxy_ip,
                                current_ip=current_ip,
                                reason=error_text,
                            )
                        await self._append_task_log(
                            batch_id=batch_id,
                            account_id=account_id,
                            device_id=target.get('device_id'),
                            stage='switch_proxy',
                            status='failed',
                            progress=24,
                            message=f'换新 IP 失败：{error_text}',
                            payload={
                                'error': error_text,
                                'target': target,
                                'runtime_target': runtime_target,
                                'proxy_config': {
                                    'provider': proxy_config.get('proxy_provider'),
                                    'target_region': proxy_config.get('proxy_target_region'),
                                    'target_city': proxy_config.get('proxy_target_city'),
                                    'order_ids': proxy_config.get('canghaiip_order_ids'),
                                    'ipids': proxy_config.get('benfuip_ipids'),
                                },
                            },
                        )
                        raise RuntimeError(f'换新 IP 失败: {error_text}') from exc
                selected_proxy_ip = str((selected or {}).get('ip') or '').strip()
                if selected_proxy_ip:
                    self._reserve_proxy_ip(owner=owner, proxy_ip=selected_proxy_ip)
                    await self._clear_proxy_old_ip_cooldown(order_id_value)
            if not selected:
                raise RuntimeError('未选出可用的代理线路')
            sync_result = await self._sync_fingerprint_with_retries(
                runtime_target,
                selected,
                require_location_sync=bool(config.get('require_location_sync', True)),
                attempts=self._coerce_int(config.get('fingerprint_sync_attempts'), 2, minimum=1),
                retry_delay_seconds=self._coerce_float(config.get('fingerprint_sync_retry_delay_seconds'), 2.5, minimum=0.0),
            )
            if sync_result.get('success'):
                selected['_fingerprint_sync_ok'] = True
                selected['_fingerprint_sync_message'] = '定位与指纹同步完成'
                selected['_fingerprint_sync_attempts_used'] = sync_result.get('attempts_used')
                selected['_fingerprint_sync_error'] = None
                return selected

            error_text = str(sync_result.get('error') or '定位/指纹同步失败').strip()
            attempts_used = int(sync_result.get('attempts_used') or 0)
            continue_on_error = bool(config.get('continue_on_fingerprint_sync_error', True))
            if continue_on_error:
                selected['_fingerprint_sync_ok'] = False
                selected['_fingerprint_sync_message'] = (
                    f"定位/指纹同步失败，已重试 {attempts_used} 次后继续养号：{error_text}"
                )
                selected['_fingerprint_sync_attempts_used'] = attempts_used
                selected['_fingerprint_sync_error'] = error_text
                return selected

            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=target.get('device_id'),
                stage='sync_fingerprint',
                status='failed',
                progress=34,
                message=f'定位/指纹同步失败：{error_text}',
                payload={
                    'error': error_text,
                    'attempts_used': attempts_used,
                    'selected_proxy': selected,
                    'runtime_target': runtime_target,
                },
            )
            raise RuntimeError(f'定位/指纹同步失败: {error_text}')
        finally:
            try:
                await proxy_helper.host_api.close()
            except Exception:
                pass

    async def _sync_fingerprint_with_retries(
        self,
        runtime_target: Dict[str, Any],
        selected_proxy: Dict[str, Any],
        *,
        require_location_sync: bool,
        attempts: int,
        retry_delay_seconds: float,
    ) -> Dict[str, Any]:
        total_attempts = max(1, int(attempts))
        last_error = ''
        for attempt_index in range(1, total_attempts + 1):
            try:
                await self._sync_fingerprint(
                    runtime_target,
                    selected_proxy,
                    require_location_sync=require_location_sync,
                )
                return {
                    'success': True,
                    'attempts_used': attempt_index,
                    'error': None,
                }
            except Exception as exc:  # noqa: BLE001
                last_error = self._describe_exception(exc)
                if attempt_index >= total_attempts:
                    break
                if retry_delay_seconds > 0:
                    await asyncio.sleep(retry_delay_seconds)
        return {
            'success': False,
            'attempts_used': total_attempts,
            'error': last_error or '定位/指纹同步失败',
        }

    async def _sync_fingerprint(self, runtime_target: Dict[str, Any], selected_proxy: Dict[str, Any], *, require_location_sync: bool) -> None:
        lat = selected_proxy.get('lat')
        lon = selected_proxy.get('lon')
        if require_location_sync and (lat is None or lon is None):
            raise RuntimeError(f"代理缺少经纬度，无法同步定位：{selected_proxy.get('ip')}")
        runtime_target = self._normalize_runtime_target_host(runtime_target, preferred_port=runtime_target.get('api_port'))
        client = MoyuntengV3Client(str(runtime_target['host_ip']), int(runtime_target['api_port']), timeout=20)
        try:
            country = str(selected_proxy.get('countryCode') or selected_proxy.get('country') or 'CN')
            language = 'zh'
            fingerprint = {
                'lat': str(lat) if lat is not None else '',
                'lon': str(lon) if lon is not None else '',
                'country': country,
                'timezone': str(selected_proxy.get('timezone') or 'Asia/Shanghai'),
                'language': language,
            }
            await asyncio.to_thread(client.update_fingerprint, fingerprint)
            if require_location_sync and lat is not None and lon is not None:
                await asyncio.to_thread(client.set_location, float(lat), float(lon))
        finally:
            client.close()

    async def _force_stop_xhs_app(self, runtime_target: Optional[Dict[str, Any]]) -> None:
        if not runtime_target:
            return
        runtime_target = self._normalize_runtime_target_host(runtime_target, preferred_port=runtime_target.get('api_port'))
        host_ip = str(runtime_target.get('host_ip') or '').strip()
        api_port = runtime_target.get('api_port')
        if not host_ip or not api_port:
            return
        client = MoyuntengV3Client(host_ip, int(api_port), timeout=12)
        try:
            await asyncio.to_thread(client.execute_adb_command, 'am force-stop com.xingin.xhs')
        except Exception:
            pass
        finally:
            client.close()

    async def _resolve_task_progress_id(self, session: AsyncSession, batch_id: str, account_id: int) -> Optional[int]:
        cache_key = (batch_id, account_id)
        if cache_key in self._task_progress_id_cache:
            return self._task_progress_id_cache[cache_key]
        result = await session.execute(
            text(
                """
                SELECT tp.id
                FROM task_progress tp
                WHERE tp.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND tp.account_id = :account_id
                LIMIT 1
                """
            ),
            {'batch_id': batch_id, 'account_id': int(account_id)},
        )
        row = result.fetchone()
        if not row:
            return None
        progress_id = int(row[0])
        self._task_progress_id_cache[cache_key] = progress_id
        return progress_id

    async def _append_task_log(
        self,
        *,
        batch_id: str,
        account_id: int,
        device_id: Optional[int],
        stage: Optional[str],
        status: str,
        progress: int,
        message: str,
        payload: Optional[Dict[str, Any]] = None,
    ) -> None:
        async with AsyncSessionLocal() as db:
            progress_id = await self._resolve_task_progress_id(db, batch_id, account_id)
            if progress_id is None:
                return
            await db.execute(
                text(
                    """
                    INSERT INTO task_progress_logs (
                        task_progress_id, task_id, device_id, stage, status, progress, message, payload, created_at, updated_at
                    ) VALUES (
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
                    'device_id': int(device_id) if device_id else None,
                    'stage': stage,
                    'status': status,
                    'progress': int(progress),
                    'message': str(message or '')[:500],
                    'payload': self._dump_json(payload or {}),
                },
            )
            await db.commit()

    async def _update_batch_status(
        self,
        batch_id: str,
        status: str,
        *,
        success_count: int = 0,
        failed_count: int = 0,
        cancelled_count: int = 0,
    ) -> None:
        progress_percentage = 0
        if status in {'completed', 'failed', 'cancelled'}:
            finished_count = success_count + failed_count + cancelled_count
            total_count = max(finished_count, 1)
            progress_percentage = finished_count / total_count * 100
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
        account_id: int,
        status: str,
        progress: int,
        message: str,
    ) -> None:
        self._account_progress_cache[(batch_id, int(account_id))] = int(progress)
        async with AsyncSessionLocal() as db:
            set_clauses = [
                'status = :status',
                'progress = :progress',
                'message = :message',
                'updated_at = CURRENT_TIMESTAMP',
            ]
            params = {
                'batch_id': batch_id,
                'account_id': int(account_id),
                'status': status,
                'progress': int(progress),
                'message': str(message or '')[:500],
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
                      AND account_id = :account_id
                    """
                ),
                params,
            )
            await self._refresh_batch_counters(db, batch_id)
            await db.commit()
        await cache_service.delete(f'batch:progress:{batch_id}')

    async def _refresh_batch_counters(self, db: AsyncSession, batch_id: str) -> None:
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

    async def _read_batch_counters(self, batch_id: str) -> tuple[int, int, int]:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    """
                    SELECT
                        SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS success_count,
                        SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed_count,
                        SUM(CASE WHEN status = 'cancelled' THEN 1 ELSE 0 END) AS cancelled_count
                    FROM task_progress
                    WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                    """
                ),
                {'batch_id': batch_id},
            )
            row = result.fetchone()
            return int(row[0] or 0), int(row[1] or 0), int(row[2] or 0)

    async def _finalize_orphan_tasks(self, batch_id: str, *, cancelled: bool) -> None:
        normalized_status = 'cancelled' if cancelled else 'failed'
        normalized_message = '批次已暂停，未继续执行' if cancelled else '任务异常结束，已自动标记失败'
        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    text(
                        """
                        SELECT id, account_id, device_id, progress
                        FROM task_progress
                        WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                          AND status IN ('pending', 'running')
                        """
                    ),
                    {'batch_id': batch_id},
                )
            ).fetchall()
            if not rows:
                return
            for progress_id, account_id, device_id, progress in rows:
                await db.execute(
                    text(
                        """
                        UPDATE task_progress
                        SET status = :status,
                            progress = :progress,
                            message = :message,
                            completed_at = CURRENT_TIMESTAMP,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = :progress_id
                        """
                    ),
                    {
                        'status': normalized_status,
                        'progress': int(progress or 0),
                        'message': normalized_message,
                        'progress_id': int(progress_id),
                    },
                )
                await db.execute(
                    text(
                        """
                        INSERT INTO task_progress_logs (
                            task_progress_id, task_id, device_id, stage, status, progress, message, payload, created_at, updated_at
                        ) VALUES (
                            :task_progress_id,
                            (SELECT id FROM batch_tasks WHERE batch_id = :batch_id),
                            :device_id,
                            'finalize',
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
                        'task_progress_id': int(progress_id),
                        'batch_id': batch_id,
                        'device_id': int(device_id) if device_id else None,
                        'status': normalized_status,
                        'progress': int(progress or 0),
                        'message': normalized_message,
                        'payload': json.dumps({'account_id': account_id, 'orphaned': True, 'error': normalized_message}, ensure_ascii=False),
                    },
                )
            await self._refresh_batch_counters(db, batch_id)
            await db.commit()
        await cache_service.delete(f'batch:progress:{batch_id}')

    async def _reconcile_stale_batch_if_needed(self, *, batch_id: str, status: str, updated_at: Any) -> bool:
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
        reason = '养号任务长时间无更新，系统已自动标记失败；可重新发起养号批次'
        async with AsyncSessionLocal() as db:
            task_id_result = await db.execute(text('SELECT id FROM batch_tasks WHERE batch_id = :batch_id'), {'batch_id': batch_id})
            task_id_row = task_id_result.fetchone()
            if not task_id_row:
                return False
            task_id = int(task_id_row[0])
            rows = (await db.execute(
                text(
                    """
                    SELECT id, account_id, device_id, progress, message
                    FROM task_progress
                    WHERE task_id = :task_id AND status IN ('pending', 'running')
                    """
                ),
                {'task_id': task_id},
            )).fetchall()
            if not rows:
                return False
            for progress_id, account_id, device_id, progress, previous_message in rows:
                await db.execute(
                    text(
                        """
                        INSERT INTO task_progress_logs (
                            task_progress_id, task_id, device_id, stage, status, progress, message, payload, created_at, updated_at
                        ) VALUES (
                            :task_progress_id, :task_id, :device_id, 'stale_task', 'failed', :progress, :message, :payload, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                        )
                        """
                    ),
                    {
                        'task_progress_id': int(progress_id),
                        'task_id': task_id,
                        'device_id': int(device_id) if device_id else None,
                        'progress': int(progress or 0),
                        'message': reason,
                        'payload': json.dumps({'error': reason, 'previous_message': str(previous_message or '').strip(), 'account_id': account_id}, ensure_ascii=False),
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
                    {'progress_id': int(progress_id), 'message': reason},
                )
            await db.execute(
                text(
                    """
                    UPDATE batch_tasks
                    SET status = 'failed',
                        failed_count = (SELECT COUNT(*) FROM task_progress WHERE task_id = :task_id AND status = 'failed'),
                        running_count = 0,
                        progress_percentage = 100,
                        completed_at = CURRENT_TIMESTAMP,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = :task_id
                    """
                ),
                {'task_id': task_id},
            )
            await db.commit()
        await cache_service.delete(f'batch:progress:{batch_id}')
        return True

    async def get_batch_task_status(self, batch_id: str) -> Optional[Dict[str, Any]]:
        cached = await cache_service.get_batch_progress(batch_id)
        if cached:
            cached.setdefault('flow_steps', self.get_flow_steps())
            return cached
        result = await self.db.execute(
            text(
                """
                SELECT batch_id, task_type, total_count, success_count, failed_count,
                       running_count, progress_percentage, status, summary, created_at, started_at, completed_at, updated_at
                FROM batch_tasks
                WHERE batch_id = :batch_id AND task_type = 'nurture'
                """
            ),
            {'batch_id': batch_id},
        )
        row = result.fetchone()
        if not row:
            return None
        reconciled = await self._reconcile_stale_batch_if_needed(batch_id=batch_id, status=row[7], updated_at=row[12])
        if reconciled:
            result = await self.db.execute(
                text(
                    """
                    SELECT batch_id, task_type, total_count, success_count, failed_count,
                           running_count, progress_percentage, status, summary, created_at, started_at, completed_at, updated_at
                    FROM batch_tasks
                    WHERE batch_id = :batch_id AND task_type = 'nurture'
                    """
                ),
                {'batch_id': batch_id},
            )
            row = result.fetchone()
            if not row:
                return None
        config_result = await self.db.execute(
            text("SELECT config FROM batch_tasks WHERE batch_id = :batch_id AND task_type = 'nurture' LIMIT 1"),
            {'batch_id': batch_id},
        )
        config_row = config_result.fetchone()
        config_payload = self._parse_payload(config_row[0] if config_row else None)
        planner_payload = config_payload.get('planner') if isinstance(config_payload.get('planner'), dict) else {}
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
            'flow_steps': self.get_flow_steps(),
            'planner': {
                'strategy': planner_payload.get('strategy'),
                'policy_text': planner_payload.get('policy_text'),
                'requested_concurrency': planner_payload.get('requested_concurrency'),
                'effective_concurrency': planner_payload.get('effective_concurrency'),
                'region_groups': planner_payload.get('region_groups') or [],
                'waves': planner_payload.get('waves') or [],
            },
        }
        await cache_service.cache_batch_progress(batch_id, task_status)
        return task_status

    async def list_batch_tasks(self, *, limit: int = 10, offset: int = 0) -> Dict[str, Any]:
        count_row = await self.db.execute(text("SELECT COUNT(*) FROM batch_tasks WHERE task_type = 'nurture'"))
        total = int(count_row.scalar() or 0)
        result = await self.db.execute(
            text(
                """
                SELECT bt.batch_id, bt.task_type, bt.total_count, bt.success_count, bt.failed_count, bt.running_count,
                       bt.progress_percentage, bt.status, bt.summary, bt.created_at, bt.started_at, bt.completed_at, bt.updated_at,
                       COALESCE(
                         (
                           SELECT tp.message
                           FROM task_progress tp
                           WHERE tp.task_id = bt.id AND tp.status = 'failed'
                           ORDER BY tp.updated_at DESC, tp.created_at DESC, tp.id DESC
                           LIMIT 1
                         ),
                         (
                           SELECT tp.message
                           FROM task_progress tp
                           WHERE tp.task_id = bt.id
                           ORDER BY tp.updated_at DESC, tp.created_at DESC, tp.id DESC
                           LIMIT 1
                         )
                       ) AS latest_message
                FROM batch_tasks bt
                WHERE task_type = 'nurture'
                ORDER BY created_at DESC
                LIMIT :limit OFFSET :offset
                """
            ),
            {'limit': int(limit), 'offset': int(offset)},
        )
        items = []
        for row in result.fetchall():
            items.append(
                {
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
                    'latest_message': row[13],
                }
            )
        return {'items': items, 'total': total}

    async def get_batch_details(self, batch_id: str) -> List[Dict[str, Any]]:
        config_result = await self.db.execute(
            text("SELECT config FROM batch_tasks WHERE batch_id = :batch_id AND task_type = 'nurture' LIMIT 1"),
            {'batch_id': batch_id},
        )
        config_row = config_result.fetchone()
        config_payload = self._parse_payload(config_row[0] if config_row else None)
        planner_items = (config_payload.get('planner') or {}).get('items') if isinstance(config_payload.get('planner'), dict) else []
        planner_by_account = {
            int(item.get('account_id') or 0): item
            for item in planner_items
            if item.get('account_id') not in (None, '')
        }
        result = await self.db.execute(
            text(
                """
                SELECT tp.account_id, a.display_name, a.nickname, a.xhs_user_id, a.phone,
                       tp.device_id, COALESCE(d.device_name, '未绑定设备'),
                       tp.status, tp.progress, tp.message, tp.started_at, tp.completed_at, tp.updated_at,
                       a.current_ip, a.proxy_region
                FROM task_progress tp
                JOIN accounts a ON tp.account_id = a.id
                LEFT JOIN devices d ON tp.device_id = d.id
                WHERE tp.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                ORDER BY tp.updated_at DESC, tp.created_at DESC
                """
            ),
            {'batch_id': batch_id},
        )
        rows = result.fetchall()
        if not rows:
            return []
        log_rows = await self.db.execute(
            text(
                """
                SELECT tpl.task_progress_id, tp.account_id, tpl.stage, tpl.status, tpl.progress, tpl.message, tpl.payload, tpl.created_at, tpl.updated_at, tpl.id
                FROM task_progress_logs tpl
                JOIN task_progress tp ON tp.id = tpl.task_progress_id
                WHERE tpl.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                ORDER BY tpl.updated_at DESC, tpl.created_at DESC, tpl.id DESC
                """
            ),
            {'batch_id': batch_id},
        )
        latest_by_account: Dict[int, Any] = {}
        latest_failed_by_account: Dict[int, Any] = {}
        latest_proxy_by_account: Dict[int, Dict[str, Any]] = {}
        latest_nurture_by_account: Dict[int, Dict[str, Any]] = {}
        step_counts: Dict[int, int] = {}
        for row in log_rows.fetchall():
            account_id = int(row[1])
            step_counts[account_id] = step_counts.get(account_id, 0) + 1
            if account_id not in latest_by_account:
                latest_by_account[account_id] = row
            if str(row[3] or '').lower() == 'failed' and account_id not in latest_failed_by_account:
                latest_failed_by_account[account_id] = row
            payload = self._parse_payload(row[6])
            if account_id not in latest_proxy_by_account and isinstance(payload, dict):
                if row[2] == 'switch_proxy' or payload.get('ip') or payload.get('previous_proxy_ip'):
                    latest_proxy_by_account[account_id] = payload
            if account_id not in latest_nurture_by_account and isinstance(payload, dict):
                if payload.get('nurturing') or payload.get('run_dir') or payload.get('summary_file'):
                    latest_nurture_by_account[account_id] = payload
        details: List[Dict[str, Any]] = []
        for row in rows:
            account_id = int(row[0])
            account_status = str(row[7] or '')
            latest = latest_by_account.get(account_id)
            failed = None if account_status == 'success' else latest_failed_by_account.get(account_id)
            latest_payload = self._parse_payload(latest[6] if latest else None)
            failed_payload = self._parse_payload(failed[6] if failed else None)
            proxy_source_payload = latest_proxy_by_account.get(account_id) or latest_payload
            proxy_snapshot = {}
            if isinstance(proxy_source_payload, dict):
                proxy_snapshot = proxy_source_payload.get('proxy') or proxy_source_payload
            nurture_source_payload = latest_nurture_by_account.get(account_id) or latest_payload
            nurturing_snapshot = {}
            if isinstance(nurture_source_payload, dict):
                nurturing_snapshot = nurture_source_payload.get('nurturing') or nurture_source_payload
            profile_audit_snapshot = {}
            if isinstance(nurture_source_payload, dict):
                profile_audit_snapshot = nurture_source_payload.get('profile_audit') or {}
            if not profile_audit_snapshot and isinstance(latest_payload, dict):
                profile_audit_snapshot = latest_payload.get('profile_audit') or {}
            planner_item = planner_by_account.get(account_id) or {}
            details.append(
                {
                    'account_id': account_id,
                    'account_name': str(row[1] or row[2] or row[3] or row[4] or f'账号 {account_id}'),
                    'nickname': row[2],
                    'xhs_user_id': row[3],
                    'phone': row[4],
                    'device_id': row[5],
                    'device_name': row[6],
                    'status': account_status,
                    'progress': row[8],
                    'message': row[9],
                    'started_at': self._serialize_datetime(row[10]),
                    'completed_at': self._serialize_datetime(row[11]),
                    'updated_at': self._serialize_datetime(row[12]),
                    'current_ip': row[13],
                    'proxy_region': row[14],
                    'current_stage': latest[2] if latest else None,
                    'current_stage_status': latest[3] if latest else None,
                    'step_count': step_counts.get(account_id, 0),
                    'failure_stage': failed[2] if failed else None,
                    'failure_reason': failed_payload.get('error') if failed_payload else None,
                    'selected_proxy_ip': proxy_snapshot.get('ip'),
                    'previous_proxy_ip': proxy_snapshot.get('previous_proxy_ip'),
                    'selected_proxy_region': proxy_snapshot.get('area_name') or proxy_snapshot.get('regionName'),
                    'selected_proxy_city': proxy_snapshot.get('city'),
                    'scheduled_proxy_region': planner_item.get('target_region'),
                    'scheduled_proxy_city': planner_item.get('preferred_city'),
                    'scheduled_region_source': planner_item.get('region_source'),
                    'planner_queue_index': planner_item.get('queue_index'),
                    'planner_wave_index': planner_item.get('wave_index'),
                    'nurture_run_dir': nurturing_snapshot.get('run_dir') or latest_payload.get('run_dir'),
                    'nurture_summary_file': nurturing_snapshot.get('summary_file'),
                    'iterations_total': nurturing_snapshot.get('iterations_total'),
                    'profile_audit_status': profile_audit_snapshot.get('overall_status'),
                    'profile_audit_summary': profile_audit_snapshot.get('summary'),
                    'profile_audit_issues': profile_audit_snapshot.get('issues') or [],
                    'profile_audit_warnings': profile_audit_snapshot.get('warnings') or [],
                    'profile_audit_nickname_status': profile_audit_snapshot.get('nickname_status'),
                    'profile_audit_observed_nickname': profile_audit_snapshot.get('observed_nickname'),
                    'profile_audit_xhs_user_id_status': profile_audit_snapshot.get('xhs_user_id_status'),
                    'profile_audit_observed_xhs_user_id': profile_audit_snapshot.get('observed_xhs_user_id'),
                    'profile_audit_avatar_status': profile_audit_snapshot.get('avatar_status'),
                }
            )
        return details

    @staticmethod
    def _parse_payload(raw_payload: Any) -> Dict[str, Any]:
        if raw_payload in (None, '', b''):
            return {}
        if isinstance(raw_payload, dict):
            return raw_payload
        try:
            return json.loads(raw_payload)
        except Exception:
            return {}

    async def get_account_steps(self, batch_id: str, account_id: int) -> Dict[str, Any]:
        result = await self.db.execute(
            text(
                """
                SELECT tpl.stage, tpl.status, tpl.progress, tpl.message, tpl.payload, tpl.created_at, tpl.updated_at, tpl.id
                FROM task_progress_logs tpl
                JOIN task_progress tp ON tp.id = tpl.task_progress_id
                WHERE tpl.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND tp.account_id = :account_id
                ORDER BY tpl.created_at ASC, tpl.id ASC
                """
            ),
            {'batch_id': batch_id, 'account_id': int(account_id)},
        )
        rows = result.fetchall()
        items = []
        latest_failed = None
        for row in rows:
            payload = self._parse_payload(row[4])
            if latest_failed is None and str(row[1] or '').lower() == 'failed':
                latest_failed = row
            items.append(
                {
                    'stage': row[0],
                    'status': row[1],
                    'progress': row[2],
                    'message': row[3],
                    'payload': payload,
                    'error': payload.get('error') if isinstance(payload, dict) else None,
                    'created_at': self._serialize_datetime(row[5]),
                    'updated_at': self._serialize_datetime(row[6]),
                    'id': row[7],
                }
            )
        summary = None
        if latest_failed is not None:
            failure_payload = self._parse_payload(latest_failed[4])
            summary = {
                'stage': latest_failed[0],
                'message': latest_failed[3],
                'error': failure_payload.get('error') or latest_failed[3],
                'updated_at': self._serialize_datetime(latest_failed[6]),
            }
        return {
            'account_id': int(account_id),
            'steps': items,
            'summary': summary,
            'flow_steps': self.get_flow_steps(),
        }


async def run_batch_nurture_task(batch_id: str, config: Dict[str, Any]) -> None:
    async with AsyncSessionLocal() as session:
        service = BatchNurtureService(session)
        try:
            await service.execute_batch_nurture(batch_id, config)
        finally:
            await service.close()
