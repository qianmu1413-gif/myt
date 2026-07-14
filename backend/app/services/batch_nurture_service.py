from __future__ import annotations

import asyncio
import contextlib
from contextlib import AsyncExitStack, asynccontextmanager
import ipaddress
import json
import random
import re
import sys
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
from app.services.account_manager import AccountManager
from app.services.account_profile_observation_service import AccountProfileObservationService
from app.services.account_overview_service import AccountOverviewService
from app.services.benfuip_api import build_benfuip_client_from_settings, resolve_benfu_cityid
from app.services.cache_service import cache_service
from app.services.canghaiip_api import build_canghaiip_client_from_settings
from app.services.content_ai_service import ContentAIService
from app.services.content_reference_service import ContentReferenceService
from app.services.moyunteng_host_api import MoyuntengHostAPI
from app.services.moyunteng_endpoint_resolver import resolve_device_host, resolve_host_api_config
from app.services.moyunteng_v3_client import MoyuntengV3Client
from app.services.proxy_order_lease_service import ProxyOrderLeaseService
from app.services.register_slot_binding_service import collect_register_slot_bindings, sync_extra_runtime_slots
from app.services.slot_runtime_service import SlotRuntimeService
from app.services.xhs_app_backup_restore import XHSAppBackupRestoreService
from app.services.xhs_nurture_runner import (
    XHSNurtureOptions,
    XHSNurtureRuntime,
    XHSNurtureSearchTask,
    preflight_nurture_runtime,
    run_nurture,
)
from app.services.xhs_nurture_settings import normalize_priority_blogger_whitelist
from app.services.xhs_proxy_reuse_guard import XHSProxyReuseGuard
from app.services.xhs_registration_pipeline import XHSRegistrationPipeline
from app.services.xhs_slot_proxy_binding_service import XHSSlotProxyBindingService


NURTURE_FLOW_STEPS: list[dict[str, Any]] = [
    {'id': 'prepare_target', 'label': '恢复号档', 'progress': 8, 'description': '寻找没有任务的坑位，恢复账号号档，并启动目标云机。'},
    {'id': 'switch_proxy', 'label': '切换新 IP', 'progress': 24, 'description': '新号和恢复旧号都按当前坑位订单换新 IP；旧订单只用于参考历史省份和排除旧 IP。'},
    {'id': 'sync_fingerprint', 'label': '同步定位指纹', 'progress': 34, 'description': '把定位和基础指纹同步到代理所在地区，降低行为突兀感。'},
    {'id': 'launch_nurture', 'label': '启动养号脚本', 'progress': 48, 'description': '打开小红书，并按主页信息流或搜索流执行养号浏览。'},
    {'id': 'nurture_iterations', 'label': '执行养号浏览', 'progress': 78, 'description': '逐轮执行主页信息流浏览或搜索浏览，并记录每一轮结果。'},
    {'id': 'profile_audit', 'label': '校验资料', 'progress': 92, 'description': '采集当前主页昵称、小红书号和头像展示状态，并与账号资料做轻量核对。'},
    {'id': 'finalize', 'label': '完成收尾', 'progress': 100, 'description': '汇总 IP、互动结果、最终资料与日志路径。'},
]

PROJECT_ROOT = Path(__file__).resolve().parents[3]


class BatchNurtureService:
    DAILY_ACCOUNT_COMMENT_LIMIT = 10
    _ACTIVE_BATCH_TASKS: Dict[str, List[asyncio.Task]] = {}
    _ACTIVE_BATCH_RUNNERS: Dict[str, asyncio.Task] = {}
    _CANCEL_REQUESTED_BATCHES: set[str] = set()
    _STALE_BATCH_TASK_SECONDS = 300
    _RESOURCE_LOCKS: Dict[str, asyncio.Lock] = {}
    _ACTIVE_PROXY_IP_RESERVATIONS: Dict[str, str] = {}
    _ACTIVE_RESTORE_SLOT_RESERVATIONS: Dict[str, str] = {}
    _PROXY_OLD_IP_COOLDOWN_SECONDS = 900
    _BACKUP_INDEX_CACHE: Optional[tuple[float, int, List[Dict[str, Any]]]] = None
    _FULL_MACHINE_BACKUP_INDEX_CACHE: Optional[tuple[float, int, List[Dict[str, Any]]]] = None
    _CHECKPOINT_PROXY_REFERENCE_CACHE: Dict[str, Dict[str, Any]] = {}
    _BACKUP_INDEX_TTL_SECONDS = 600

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
    def _active_slot_order_id(slot_index: Any) -> int:
        try:
            slot_value = int(slot_index)
        except Exception:
            return 0
        if slot_value <= 0:
            return 0
        try:
            from app.services.register_slot_binding_service import collect_register_slot_bindings

            for binding in collect_register_slot_bindings():
                try:
                    if int(binding.get('slot') or 0) == slot_value:
                        return int(binding.get('order_id') or 0)
                except Exception:
                    continue
        except Exception:
            return 0
        return 0

    @staticmethod
    def _find_local_xhs_app_backups(cloud_name: Any, *, limit: int = 3) -> List[str]:
        normalized = str(cloud_name or '').strip()
        if not normalized:
            return []
        matches = BatchNurtureService._find_local_xhs_app_backup_candidates(
            {
                'current_cloud_name': normalized,
                'xhs_user_id': normalized,
            },
            limit=limit,
        )
        return [str(item['archive_path']) for item in matches]

    @staticmethod
    def _backup_root() -> Path:
        return Path(__file__).resolve().parents[3] / 'run-logs' / 'xhs-app-backups'

    @classmethod
    def _backup_roots(cls) -> List[Path]:
        project_root = Path(__file__).resolve().parents[3]
        roots = [
            cls._backup_root(),
            project_root / '小红书专属备份汇总' / 'local_packed_backups',
            project_root / 'backups' / 'stable_backup_slot_register_verified_20260521_222359' / 'artifacts',
        ]
        return [root for root in roots if root.exists()]

    @staticmethod
    def _full_machine_backup_root() -> Path:
        return Path(__file__).resolve().parents[3] / 'run-logs' / 'cloud-backups'

    @classmethod
    def _load_full_machine_manifest_safe(cls, archive_path: Path) -> Dict[str, Any]:
        manifest_path = archive_path.with_name('manifest.json')
        if not manifest_path.exists():
            return {}
        try:
            payload = json.loads(manifest_path.read_text(encoding='utf-8'))
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    @classmethod
    def _full_machine_identity_values(cls, archive_path: Path, manifest: Dict[str, Any]) -> List[str]:
        values: List[str] = []
        for path_part in archive_path.parts[-4:]:
            text_value = str(path_part or '').strip()
            if text_value and text_value not in values:
                values.append(text_value)
        for cloud in manifest.get('clouds') or []:
            if not isinstance(cloud, dict):
                continue
            for value in (
                cloud.get('name'),
                cloud.get('exportName'),
                cloud.get('localPath'),
            ):
                text_value = str(value or '').strip()
                if text_value and text_value not in values:
                    values.append(text_value)
        return values

    @classmethod
    def _parse_full_machine_backup_datetime(cls, archive_path: Path, manifest: Dict[str, Any]) -> Optional[datetime]:
        for key in ('finished_at', 'started_at', 'created_at'):
            value = str(manifest.get(key) or '').strip()
            if not value:
                continue
            try:
                return datetime.fromisoformat(value.replace('Z', '+00:00'))
            except ValueError:
                continue
        match = re.search(r'(\d{8})[_-]?(\d{4,6})?', archive_path.name)
        if not match:
            return None
        date_text = match.group(1)
        time_text = (match.group(2) or '000000').ljust(6, '0')[:6]
        try:
            return datetime.strptime(f'{date_text}{time_text}', '%Y%m%d%H%M%S')
        except ValueError:
            return None

    @classmethod
    def _load_full_machine_backup_index(cls) -> List[Dict[str, Any]]:
        backup_root = cls._full_machine_backup_root()
        if not backup_root.exists():
            return []
        now = time.time()
        cached = cls._FULL_MACHINE_BACKUP_INDEX_CACHE
        if cached is not None:
            cached_at, cached_count, cached_items = cached
            if now - cached_at <= cls._BACKUP_INDEX_TTL_SECONDS:
                return [dict(item) for item in cached_items]

        entries: List[Dict[str, Any]] = []
        archive_count = 0
        seen_files: set[tuple[int, int, int]] = set()
        aliases_by_file: Dict[tuple[int, int, int], List[str]] = {}
        for archive_path in backup_root.rglob('*'):
            if not archive_path.is_file() or not archive_path.name.endswith(('.tar.gz', '.tgz', '.tar')):
                continue
            archive_count += 1
            try:
                stat = archive_path.stat()
            except OSError:
                continue
            file_key = (int(stat.st_dev), int(stat.st_ino), int(stat.st_size))
            aliases_by_file.setdefault(file_key, []).append(archive_path.name)
            if file_key in seen_files:
                continue
            seen_files.add(file_key)
            manifest = cls._load_full_machine_manifest_safe(archive_path)
            backup_datetime = cls._parse_full_machine_backup_datetime(archive_path, manifest)
            entries.append(
                {
                    'archive_path': archive_path,
                    'archive_name': archive_path.name,
                    'alias_names': aliases_by_file[file_key],
                    'manifest': manifest,
                    'identity_values': cls._full_machine_identity_values(archive_path, manifest),
                    'backup_datetime': backup_datetime,
                    'modified_at': float(stat.st_mtime),
                    'size_bytes': int(stat.st_size),
                }
            )
        for entry in entries:
            try:
                stat = Path(entry.get('archive_path')).stat()
            except OSError:
                continue
            file_key = (int(stat.st_dev), int(stat.st_ino), int(stat.st_size))
            entry['alias_names'] = aliases_by_file.get(file_key, [entry.get('archive_name')])
            entry['identity_values'] = cls._full_machine_identity_values(Path(entry.get('archive_path')), dict(entry.get('manifest') or {}))
            for alias_name in entry.get('alias_names') or []:
                if alias_name and alias_name not in entry['identity_values']:
                    entry['identity_values'].append(alias_name)
        cls._FULL_MACHINE_BACKUP_INDEX_CACHE = (now, archive_count, entries)
        return [dict(item) for item in entries]

    @classmethod
    def resolve_full_machine_backup_map(
        cls,
        account_map: Dict[int, Dict[str, Any]],
    ) -> Dict[int, Dict[str, Any]]:
        if not account_map:
            return {}
        backup_entries = cls._load_full_machine_backup_index()
        if not backup_entries:
            return {}
        best_by_account: Dict[int, Dict[str, Any]] = {}
        match_count_by_account: Dict[int, int] = {}
        for backup_entry in backup_entries:
            for account_id, account in account_map.items():
                score, reason = cls._backup_match_score_from_index(account, backup_entry)
                if score <= 0:
                    continue
                match_count_by_account[int(account_id)] = match_count_by_account.get(int(account_id), 0) + 1
                archive_path = Path(backup_entry.get('archive_path'))
                backup_datetime = backup_entry.get('backup_datetime')
                candidate = {
                    'archive_path': str(archive_path.resolve()),
                    'archive_name': str(backup_entry.get('archive_name') or archive_path.name),
                    'alias_names': list(backup_entry.get('alias_names') or []),
                    'match_score': int(score),
                    'match_reason': reason,
                    'backup_datetime': backup_datetime.isoformat(timespec='seconds') if isinstance(backup_datetime, datetime) else '',
                    'modified_at': float(backup_entry.get('modified_at') or 0),
                    'size_bytes': int(backup_entry.get('size_bytes') or 0),
                }
                current = best_by_account.get(int(account_id))
                if current is None or (
                    int(candidate.get('match_score') or 0),
                    float(candidate.get('modified_at') or 0),
                ) > (
                    int(current.get('match_score') or 0),
                    float(current.get('modified_at') or 0),
                ):
                    best_by_account[int(account_id)] = candidate
        for account_id, candidate in best_by_account.items():
            candidate['backup_count'] = match_count_by_account.get(int(account_id), 1)
        return best_by_account

    @classmethod
    def count_full_machine_backups(cls) -> int:
        return len(cls._load_full_machine_backup_index())

    @staticmethod
    def _archive_manifest_path(archive_path: Path) -> Path:
        name = archive_path.name
        if name.endswith('.tar.gz'):
            stem = name[:-7]
        elif name.endswith('.tgz'):
            stem = name[:-4]
        elif name.endswith('.tar'):
            stem = name[:-4]
        else:
            stem = archive_path.stem
        return archive_path.with_name(f'{stem}.manifest.json')

    @classmethod
    def _load_backup_manifest_safe(cls, archive_path: Path) -> Dict[str, Any]:
        manifest_path = cls._archive_manifest_path(archive_path)
        if not manifest_path.exists():
            return {}
        try:
            payload = json.loads(manifest_path.read_text(encoding='utf-8'))
        except Exception:
            return {}
        return payload if isinstance(payload, dict) else {}

    @classmethod
    def _backup_identity_values(cls, manifest: Dict[str, Any]) -> List[str]:
        owner = dict(((manifest.get('source_xhs_snapshot') or {}).get('owner_profile') or {}))
        myt_profile = dict(manifest.get('myt_device_profile') or {})
        values: List[str] = []
        for value in (
            owner.get('owner_red_id'),
            owner.get('owner_user_id'),
            owner.get('owner_internal_user_id'),
            owner.get('owner_name'),
            myt_profile.get('cloud_name'),
            manifest.get('cloud_name'),
        ):
            text_value = str(value or '').strip()
            if text_value and text_value not in values:
                values.append(text_value)
        return values

    @classmethod
    def _backup_match_score(cls, account: Dict[str, Any], archive_path: Path, manifest: Dict[str, Any]) -> tuple[int, str]:
        account_identity = str(account.get('xhs_user_id') or '').strip()
        account_name = str(
            account.get('nickname')
            or account.get('display_name')
            or account.get('current_name')
            or ''
        ).strip()
        account_phone = str(account.get('phone') or '').strip()
        archive_name = archive_path.name
        identity_values = cls._backup_identity_values(manifest)
        identity_text = ' '.join([archive_name, *identity_values])
        if account_identity and account_identity in identity_text:
            return 100, f'匹配小红书号 {account_identity}'
        if account_phone and account_phone in identity_text:
            return 80, f'匹配手机号 {account_phone}'
        if account_name and account_name in identity_text:
            return 60, f'匹配昵称 {account_name}'
        return 0, ''

    @classmethod
    def _parse_backup_datetime(cls, archive_path: Path, manifest: Dict[str, Any]) -> Optional[datetime]:
        for key in ('created_at', 'finished_at', 'started_at', 'estimated_at', 'backup_at', 'captured_at'):
            value = str(manifest.get(key) or '').strip()
            if not value:
                continue
            try:
                return datetime.fromisoformat(value.replace('Z', '+00:00'))
            except ValueError:
                continue
        match = re.search(r'-xhs-app-(\d{8})_(\d{6})', archive_path.name)
        if not match:
            return None
        try:
            return datetime.strptime(''.join(match.groups()), '%Y%m%d%H%M%S')
        except ValueError:
            return None

    @classmethod
    def _find_local_xhs_app_backup_candidates(cls, account: Dict[str, Any], *, limit: int = 3) -> List[Dict[str, Any]]:
        backup_roots = cls._backup_roots()
        if not backup_roots:
            return []
        candidates: List[Dict[str, Any]] = []
        for archive_path in cls._iter_backup_archives(backup_roots):
            manifest = cls._load_backup_manifest_safe(archive_path)
            score, reason = cls._backup_match_score(account, archive_path, manifest)
            if score <= 0:
                continue
            candidates.append(
                cls._build_backup_candidate_payload(
                    archive_path,
                    manifest,
                    score=score,
                    reason=reason,
                )
            )
        candidates.sort(key=lambda item: (int(item.get('match_score') or 0), float(item.get('modified_at') or 0)), reverse=True)
        return candidates[: max(1, int(limit))]

    @classmethod
    def _resolve_account_backup_candidate(cls, account: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        candidates = cls._find_local_xhs_app_backup_candidates(account, limit=1)
        return candidates[0] if candidates else None

    @classmethod
    def _build_backup_candidate_payload(
        cls,
        archive_path: Path,
        manifest: Dict[str, Any],
        *,
        score: int,
        reason: str,
    ) -> Dict[str, Any]:
        backup_datetime = cls._parse_backup_datetime(archive_path, manifest)
        try:
            modified_at = archive_path.stat().st_mtime
        except OSError:
            modified_at = 0.0
        return {
            'archive_path': str(archive_path.resolve()),
            'archive_name': archive_path.name,
            'manifest_path': str(cls._archive_manifest_path(archive_path).resolve()),
            'match_score': int(score),
            'match_reason': reason,
            'backup_datetime': backup_datetime.isoformat(timespec='seconds') if backup_datetime else '',
            'modified_at': modified_at,
            'source_cloud_name': str(manifest.get('cloud_name') or ((manifest.get('myt_device_profile') or {}).get('cloud_name')) or '').strip(),
            'source_host_ip': str(manifest.get('host_ip') or '').strip(),
            'source_api_port': manifest.get('api_port'),
            'source_adb_port': manifest.get('adb_port'),
            'source_owner': dict(((manifest.get('source_xhs_snapshot') or {}).get('owner_profile') or {})),
        }

    @classmethod
    def _iter_backup_archives(cls, backup_roots: List[Path]):
        seen_files: set[tuple[int, int, int]] = set()
        for backup_root in backup_roots:
            for archive_path in backup_root.rglob('*'):
                if not archive_path.is_file() or not archive_path.name.endswith(('.tar.gz', '.tgz', '.tar')):
                    continue
                try:
                    stat = archive_path.stat()
                except OSError:
                    continue
                file_key = (int(stat.st_dev), int(stat.st_ino), int(stat.st_size))
                if file_key in seen_files:
                    continue
                seen_files.add(file_key)
                yield archive_path

    @classmethod
    def _load_backup_index(cls) -> List[Dict[str, Any]]:
        backup_roots = cls._backup_roots()
        if not backup_roots:
            return []
        now = time.time()
        cached = cls._BACKUP_INDEX_CACHE
        if cached is not None:
            cached_at, cached_count, cached_items = cached
            if now - cached_at <= cls._BACKUP_INDEX_TTL_SECONDS:
                return [dict(item) for item in cached_items]

        entries: List[Dict[str, Any]] = []
        archive_count = 0
        for archive_path in cls._iter_backup_archives(backup_roots):
            archive_count += 1
            manifest = cls._load_backup_manifest_safe(archive_path)
            try:
                modified_at = archive_path.stat().st_mtime
            except OSError:
                modified_at = 0.0
            entries.append(
                {
                    'archive_path': archive_path,
                    'archive_name': archive_path.name,
                    'manifest': manifest,
                    'identity_values': cls._backup_identity_values(manifest),
                    'backup_datetime': cls._parse_backup_datetime(archive_path, manifest),
                    'modified_at': modified_at,
                    'source_cloud_name': str(manifest.get('cloud_name') or ((manifest.get('myt_device_profile') or {}).get('cloud_name')) or '').strip(),
                    'source_host_ip': str(manifest.get('host_ip') or '').strip(),
                    'source_api_port': manifest.get('api_port'),
                    'source_adb_port': manifest.get('adb_port'),
                    'source_owner': dict(((manifest.get('source_xhs_snapshot') or {}).get('owner_profile') or {})),
                }
            )
        cls._BACKUP_INDEX_CACHE = (now, archive_count, entries)
        return [dict(item) for item in entries]

    @classmethod
    def _backup_match_score_from_index(cls, account: Dict[str, Any], backup_entry: Dict[str, Any]) -> tuple[int, str]:
        account_identity = str(account.get('xhs_user_id') or '').strip()
        account_name = str(
            account.get('nickname')
            or account.get('display_name')
            or account.get('current_name')
            or ''
        ).strip()
        account_phone = str(account.get('phone') or '').strip()
        archive_name = str(backup_entry.get('archive_name') or '').strip()
        identity_values = [str(item or '').strip() for item in backup_entry.get('identity_values') or []]
        identity_text = ' '.join([archive_name, *identity_values])
        if account_identity and account_identity in identity_text:
            return 100, f'匹配小红书号 {account_identity}'
        if account_phone and account_phone in identity_text:
            return 80, f'匹配手机号 {account_phone}'
        if account_name and account_name in identity_text:
            return 60, f'匹配昵称 {account_name}'
        return 0, ''

    @classmethod
    def _build_backup_candidate_payload_from_index(
        cls,
        backup_entry: Dict[str, Any],
        *,
        score: int,
        reason: str,
    ) -> Dict[str, Any]:
        archive_path = Path(backup_entry.get('archive_path'))
        backup_datetime = backup_entry.get('backup_datetime')
        return {
            'archive_path': str(archive_path.resolve()),
            'archive_name': str(backup_entry.get('archive_name') or archive_path.name),
            'manifest_path': str(cls._archive_manifest_path(archive_path).resolve()),
            'match_score': int(score),
            'match_reason': reason,
            'backup_datetime': backup_datetime.isoformat(timespec='seconds') if isinstance(backup_datetime, datetime) else '',
            'modified_at': float(backup_entry.get('modified_at') or 0),
            'source_cloud_name': str(backup_entry.get('source_cloud_name') or '').strip(),
            'source_host_ip': str(backup_entry.get('source_host_ip') or '').strip(),
            'source_api_port': backup_entry.get('source_api_port'),
            'source_adb_port': backup_entry.get('source_adb_port'),
            'source_owner': dict(backup_entry.get('source_owner') or {}),
            'manifest': dict(backup_entry.get('manifest') or {}),
        }

    @classmethod
    def _is_public_ip_literal(cls, value: Any) -> bool:
        text_value = str(value or '').strip()
        if not text_value:
            return False
        try:
            ipaddress.ip_address(text_value)
        except ValueError:
            return False
        return not cls._is_private_like_ip(text_value)

    @classmethod
    def _coerce_proxy_order_id(cls, value: Any) -> Optional[int]:
        order_id = cls._coerce_int(value, 0, minimum=0)
        return order_id or None

    @classmethod
    def _resolve_checkpoint_proxy_reference_for_backup(cls, archive_path: Any) -> Dict[str, Any]:
        archive = Path(str(archive_path or '').strip()).expanduser()
        if not archive.name:
            return {}
        match = re.search(r'-(\d{8})_(\d{6})', archive.name)
        backup_timestamp = ''.join(match.groups()) if match else ''
        identity_match = re.search(r'-(\d{6,})-xhs-app-', archive.name)
        identity = identity_match.group(1) if identity_match else ''
        checkpoints_root = Path(__file__).resolve().parents[3] / 'run-logs' / 'checkpoints'
        if not identity or not checkpoints_root.exists():
            return {}
        cached = cls._CHECKPOINT_PROXY_REFERENCE_CACHE.get(identity)
        if cached is not None:
            return dict(cached)

        best: Optional[tuple[int, float, Path, Dict[str, Any]]] = None
        for checkpoint_path in checkpoints_root.glob('*.json'):
            try:
                payload = json.loads(checkpoint_path.read_text(encoding='utf-8'))
            except Exception:
                continue
            payload_text = json.dumps(payload, ensure_ascii=False, default=str)
            if identity not in payload_text:
                continue
            proxy_records = XHSAppBackupRestoreService._collect_checkpoint_proxy_records(payload)
            if not proxy_records:
                continue
            record = dict(proxy_records[0])
            if not cls._coerce_proxy_order_id(record.get('order_id') or record.get('username') or record.get('ipid')):
                continue
            checkpoint_time = ''.join(re.findall(r'\d', checkpoint_path.stem)[:14])
            distance = abs(int(backup_timestamp[:14] or 0) - int(checkpoint_time[:14] or 0)) if backup_timestamp and checkpoint_time else 0
            try:
                modified_at = checkpoint_path.stat().st_mtime
            except OSError:
                modified_at = 0.0
            score = -distance
            current_key = (score, modified_at)
            if best is None or current_key > (best[0], best[1]):
                best = (score, modified_at, checkpoint_path, record)
        if best is None:
            cls._CHECKPOINT_PROXY_REFERENCE_CACHE[identity] = {}
            return {}

        _, _, checkpoint_path, record = best
        labels = XHSAppBackupRestoreService._resolve_proxy_location_labels(record)
        order_id = cls._coerce_proxy_order_id(record.get('order_id') or record.get('username') or record.get('ipid'))
        reference_ip = ''
        for candidate in (
            record.get('public_ip'),
            record.get('remote_ip'),
            record.get('query'),
            record.get('ip'),
            record.get('outip'),
            record.get('previous_proxy_ip'),
        ):
            if cls._is_public_ip_literal(candidate):
                reference_ip = str(candidate or '').strip()
                break
        endpoint_host = str(record.get('endpoint_host') or record.get('host') or record.get('ip') or '').strip()
        region = str(labels.get('display_region_raw') or labels.get('display_region') or record.get('regionName') or record.get('provider_region') or '').strip()
        city = cls._normalize_proxy_city(labels.get('display_city_raw') or labels.get('display_city') or record.get('city') or record.get('provider_city_label') or '')
        resolved = {
            'reference_proxy_ip': reference_ip,
            'reference_proxy_endpoint': endpoint_host,
            'reference_proxy_order_id': order_id,
            'reference_proxy_region': region,
            'reference_proxy_city': city,
            'reference_proxy_source': 'checkpoint_proxy_assignment',
            'reference_proxy_order_source': 'checkpoint_proxy_assignment',
            'reference_proxy_location_source': 'checkpoint_proxy_assignment',
            'checkpoint_path': str(checkpoint_path),
        }
        cls._CHECKPOINT_PROXY_REFERENCE_CACHE[identity] = dict(resolved)
        return resolved

    @classmethod
    def _resolve_backup_proxy_reference(
        cls,
        archive_path: Any,
        manifest: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        archive_text = str(archive_path or '').strip()
        if not archive_text:
            return {}
        source_manifest = dict(manifest or cls._load_backup_manifest_safe(Path(archive_text).expanduser()))
        if not source_manifest:
            return cls._resolve_checkpoint_proxy_reference_for_backup(archive_text)

        host_profile = dict(source_manifest.get('myt_device_profile') or {})
        proxy_candidates: List[tuple[str, Dict[str, Any]]] = [
            ('live_proxy_profile', dict((source_manifest.get('live_proxy_profile') or {}).get('proxy') or {})),
            ('myt_device_profile', dict(host_profile.get('proxy') or {})),
            ('strict_clone_readiness', dict((source_manifest.get('strict_clone_readiness') or {}).get('source_proxy') or {})),
        ]
        source_name = ''
        source_proxy: Dict[str, Any] = {}
        for candidate_source, proxy in proxy_candidates:
            if not isinstance(proxy, dict):
                continue
            if any(str(proxy.get(key) or '').strip() for key in ('ip', 'endpoint_host', 'username', 'order_id', 'id')):
                source_name = candidate_source
                source_proxy = proxy
                break

        slot_index = cls._coerce_int(host_profile.get('index_num'), 0, minimum=0)
        binding: Dict[str, Any] = {}
        if slot_index > 0:
            with contextlib.suppress(Exception):
                binding = dict(
                    XHSSlotProxyBindingService.resolve_slot_order_id_from_local_artifacts(
                        slot_index,
                        strict=False,
                    )
                    or {}
                )

        order_id = (
            cls._coerce_proxy_order_id(source_proxy.get('order_id'))
            or cls._coerce_proxy_order_id(source_proxy.get('id'))
            or cls._coerce_proxy_order_id(source_proxy.get('username'))
            or cls._coerce_proxy_order_id(source_proxy.get('user'))
            or cls._coerce_proxy_order_id(source_proxy.get('s5User'))
            or cls._coerce_proxy_order_id(binding.get('order_id'))
        )
        order_source = (
            f'{source_name}_proxy'
            if order_id and any(cls._coerce_proxy_order_id(source_proxy.get(key)) == order_id for key in ('order_id', 'id', 'username', 'user', 's5User'))
            else str(binding.get('source') or '').strip()
        )

        checkpoint_record: Dict[str, Any] = {}
        checkpoint_path = ''
        if source_proxy:
            with contextlib.suppress(Exception):
                checkpoint = XHSAppBackupRestoreService._find_checkpoint_proxy_record_for_proxy(
                    source_proxy,
                    slot_index=slot_index or None,
                )
                checkpoint_record = dict(checkpoint.get('record') or {})
                checkpoint_path = str(checkpoint.get('checkpoint_path') or '').strip()

        region = ''
        city = ''
        location_source = ''
        for candidate_source, item in (
            ('checkpoint_provider_metadata', checkpoint_record),
            (source_name, source_proxy),
            ('myt_device_profile_proxy', dict(host_profile.get('proxy') or {})),
        ):
            if not item:
                continue
            labels = XHSAppBackupRestoreService._resolve_proxy_location_labels(item)
            next_region = str(labels.get('display_region_raw') or labels.get('display_region') or '').strip()
            next_city = str(labels.get('display_city_raw') or labels.get('display_city') or '').strip()
            if next_region and not region:
                region = next_region
                location_source = candidate_source
            if next_city and not city:
                city = cls._normalize_proxy_city(next_city)
                location_source = location_source or candidate_source
            if region and city:
                break

        reference_ip = ''
        for candidate in (
            source_proxy.get('public_ip'),
            source_proxy.get('remote_ip'),
            source_proxy.get('query'),
            checkpoint_record.get('public_ip'),
            checkpoint_record.get('remote_ip'),
            checkpoint_record.get('query'),
            checkpoint_record.get('ip'),
            source_proxy.get('ip'),
        ):
            if cls._is_public_ip_literal(candidate):
                reference_ip = str(candidate or '').strip()
                break

        endpoint_host = str(
            source_proxy.get('endpoint_host')
            or source_proxy.get('host')
            or source_proxy.get('ip')
            or ''
        ).strip()

        if not any((reference_ip, endpoint_host, order_id, region, city)):
            return {}
        return {
            'reference_proxy_ip': reference_ip,
            'reference_proxy_endpoint': endpoint_host,
            'reference_proxy_order_id': order_id,
            'reference_proxy_region': region,
            'reference_proxy_city': city,
            'reference_proxy_source': f'backup_manifest:{source_name or "unknown"}',
            'reference_proxy_order_source': order_source,
            'reference_proxy_location_source': location_source,
            'source_slot_index': slot_index or None,
            'binding': binding or None,
            'checkpoint_path': checkpoint_path,
        }

    @classmethod
    def _resolve_account_backup_map(
        cls,
        account_map: Dict[int, Dict[str, Any]],
        account_ids: set[int],
    ) -> Dict[int, Dict[str, Any]]:
        accounts = [
            account_map[int(account_id)]
            for account_id in sorted(account_ids)
            if int(account_id) in account_map
        ]
        if not accounts:
            return {}
        backup_entries = cls._load_backup_index()
        if not backup_entries:
            return {}
        best_by_account: Dict[int, Dict[str, Any]] = {}
        for backup_entry in backup_entries:
            for account in accounts:
                account_id = int(account.get('id') or 0)
                if account_id <= 0:
                    continue
                score, reason = cls._backup_match_score_from_index(account, backup_entry)
                if score <= 0:
                    continue
                candidate = cls._build_backup_candidate_payload_from_index(
                    backup_entry,
                    score=score,
                    reason=reason,
                )
                current = best_by_account.get(account_id)
                if current is None or (
                    int(candidate.get('match_score') or 0),
                    float(candidate.get('modified_at') or 0),
                ) > (
                    int(current.get('match_score') or 0),
                    float(current.get('modified_at') or 0),
                ):
                    best_by_account[account_id] = candidate
        return best_by_account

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
        pause_message = f'代理额度已用尽，批次正在安全暂停：{str(error_text or "").strip()}'
        # 与手动停止使用同一协作式收尾语义。其他账号可能正在
        # asyncio.to_thread 内操作设备，此处只能先发布停止标志，
        # 不能在线程真正退出前把数据库提前写成 cancelled。
        self.request_cancel(batch_id, exclude_current=True)
        async with AsyncSessionLocal() as db:
            await db.execute(
                text(
                    """
                    UPDATE batch_tasks
                    SET summary = :summary,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE batch_id = :batch_id
                      AND task_type = 'nurture'
                      AND status IN ('pending', 'running')
                    """
                ),
                {
                    'batch_id': batch_id,
                    'summary': pause_message[:500],
                },
            )
            await db.commit()
        await cache_service.delete(f'batch:progress:{batch_id}')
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
            'status': 'cancelling',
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
    def _build_host_api_url(host_ip: Any) -> str:
        text_value = str(host_ip or '').strip()
        if not text_value:
            return ''
        if text_value.startswith(('http://', 'https://')):
            return text_value.rstrip('/')
        return f'http://{text_value}:8000'

    @classmethod
    def _runtime_summary_from_restore_slot(cls, slot: Dict[str, Any], cloud_item: Dict[str, Any]) -> Dict[str, Any]:
        active_cloud = dict(slot.get('active_cloud') or {})
        binding = dict(slot.get('binding') or {})
        host_ip = str(slot.get('host_ip') or binding.get('host_ip') or binding.get('device_ip') or '').strip()
        local_index = cls._slot_runtime_local_index(slot)
        slot_index = cls._slot_global_index(slot)
        binding_cloud_name = str(binding.get('device_name') or binding.get('name') or '').strip()
        api_port = (
            cls._coerce_int(cls._extract_host_port(cloud_item, '9082/tcp'), 0, minimum=0)
            or cls._coerce_int(cls._extract_host_port(cloud_item, '3001/tcp'), 0, minimum=0)
            or cls._coerce_int(active_cloud.get('api_port'), 0, minimum=0)
            or cls._coerce_int(binding.get('api_port'), 0, minimum=0)
        )
        adb_port = (
            cls._coerce_int(cls._extract_host_port(cloud_item, '5555/tcp'), 0, minimum=0)
            or cls._coerce_int(binding.get('adb_port'), 0, minimum=0)
        )
        return {
            'cloud_name': str(binding_cloud_name or cloud_item.get('name') or active_cloud.get('cloud_name') or '').strip(),
            'slot': slot_index or slot.get('index_num') or binding.get('slot') or cloud_item.get('indexNum') or cloud_item.get('index_num'),
            'local_index': local_index or cloud_item.get('indexNum') or cloud_item.get('index_num'),
            'host_ip': host_ip,
            'source_host_ip': host_ip,
            'runtime_ip': str(cloud_item.get('ip') or active_cloud.get('runtime_ip') or '').strip(),
            'api_port': int(api_port) if api_port else None,
            'adb_port': int(adb_port) if adb_port else None,
            'host_api_url': str(binding.get('host_api_url') or cls._build_host_api_url(host_ip)).rstrip('/'),
            'api_version': str(binding.get('api_version') or 'v3').strip() or 'v3',
        }

    @staticmethod
    def _slot_has_running_task(slot: Dict[str, Any]) -> bool:
        device = dict(slot.get('active_device') or {})
        task_name = str(device.get('current_task_name') or '').strip()
        task_status = str(device.get('current_task_status') or '').strip().lower()
        if not task_name:
            return False
        return task_status not in {'', 'idle', 'success', 'completed', 'failed', 'cancelled', 'stopped'}

    @staticmethod
    def _extract_nurture_batch_id_from_task_name(task_name: Any) -> str:
        match = re.search(r'\bnurture_[0-9A-Za-z]{8,32}\b', str(task_name or ''))
        return match.group(0) if match else ''

    @staticmethod
    def _is_terminal_batch_status(status: Any) -> bool:
        return str(status or '').strip().lower() in {
            'success',
            'completed',
            'completed_with_failures',
            'failed',
            'cancelled',
            'stopped',
        }

    async def _reconcile_restore_slot_task_flags(self, slots: List[Dict[str, Any]]) -> int:
        stale_items: List[Dict[str, Any]] = []
        for slot in slots:
            if not isinstance(slot, dict) or not self._slot_has_running_task(slot):
                continue
            device = dict(slot.get('active_device') or {})
            batch_id = self._extract_nurture_batch_id_from_task_name(device.get('current_task_name'))
            device_id = self._coerce_int(device.get('id'), 0, minimum=0)
            if not batch_id or device_id <= 0:
                continue
            stale_items.append(
                {
                    'slot': slot,
                    'device_id': device_id,
                    'batch_id': batch_id,
                    'task_name': str(device.get('current_task_name') or '').strip(),
                }
            )
        if not stale_items:
            return 0

        cleared = 0
        async with AsyncSessionLocal() as db:
            for item in stale_items:
                result = await db.execute(
                    text(
                        """
                        SELECT status
                        FROM batch_tasks
                        WHERE batch_id = :batch_id
                          AND task_type = 'nurture'
                        LIMIT 1
                        """
                    ),
                    {'batch_id': item['batch_id']},
                )
                row = result.fetchone()
                if not row or not self._is_terminal_batch_status(row[0]):
                    continue
                await db.execute(
                    text(
                        """
                        UPDATE devices
                        SET current_task_name = NULL,
                            current_task_status = NULL,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = :device_id
                          AND current_task_name = :task_name
                        """
                    ),
                    {
                        'device_id': int(item['device_id']),
                        'task_name': item['task_name'],
                    },
                )
                active_device = dict(item['slot'].get('active_device') or {})
                active_device['current_task_name'] = None
                active_device['current_task_status'] = None
                item['slot']['active_device'] = active_device
                cleared += 1
            if cleared:
                await db.commit()
        if cleared:
            logger.info('已清理恢复坑位旧养号占用标记: count={}', cleared)
        return cleared

    @classmethod
    def _slot_binding_order_id(cls, slot: Dict[str, Any]) -> Optional[int]:
        binding = dict(slot.get('binding') or {})
        order_id = cls._coerce_int(binding.get('order_id'), 0, minimum=0)
        return order_id or None

    @staticmethod
    def _slot_binding_has_order_conflict(slot: Dict[str, Any]) -> bool:
        binding = dict(slot.get('binding') or {})
        conflict = binding.get('order_conflict')
        return isinstance(conflict, dict) and bool(conflict)

    @classmethod
    def _slot_sort_key(cls, slot: Dict[str, Any]) -> tuple[int, int]:
        is_running = 1 if bool((slot.get('active_cloud') or {}).get('is_running')) else 0
        return (is_running, cls._slot_sort_value(cls._slot_global_index(slot)))

    @classmethod
    def _slot_runtime_local_index(cls, slot: Dict[str, Any]) -> Optional[int]:
        binding = dict(slot.get('binding') or {})
        local_index = cls._coerce_int(
            slot.get('local_index') or binding.get('local_index') or slot.get('index_num') or binding.get('slot'),
            0,
            minimum=0,
        )
        return local_index or None

    @classmethod
    def _slot_global_index(cls, slot: Dict[str, Any]) -> Optional[int]:
        binding = dict(slot.get('binding') or {})
        explicit_global = cls._coerce_int(slot.get('target_index') or binding.get('slot') or binding.get('target_index'), 0, minimum=0)
        host_ip = str(slot.get('host_ip') or binding.get('host_ip') or binding.get('device_ip') or '').strip()
        local_index = cls._slot_runtime_local_index(slot)
        return SlotRuntimeService.resolve_global_slot_index(
            host_ip,
            local_index,
            fallback=explicit_global or local_index,
        )

    @classmethod
    def _restore_slot_inventory_key(cls, slot: Dict[str, Any]) -> tuple[str, int]:
        binding = dict(slot.get('binding') or {})
        host_ip = str(slot.get('host_ip') or binding.get('host_ip') or binding.get('device_ip') or '').strip()
        local_index = cls._slot_runtime_local_index(slot) or 0
        return host_ip, int(local_index)

    async def _merge_restore_slot_inventory(self, slots: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        if not slots:
            return []
        try:
            runtime_slots = await SlotRuntimeService.list_slots(self.db, sync_before=False)
        except Exception as exc:  # noqa: BLE001
            logger.warning('恢复坑位状态合并失败，继续使用主机实时状态: {}', exc)
            return slots

        runtime_by_key: Dict[tuple[str, int], Dict[str, Any]] = {}
        for item in runtime_slots:
            if not isinstance(item, dict):
                continue
            key = self._restore_slot_inventory_key(item)
            if key[0] and key[1] > 0:
                runtime_by_key[key] = item

        merged: List[Dict[str, Any]] = []
        for slot in slots:
            key = self._restore_slot_inventory_key(slot)
            inventory = runtime_by_key.get(key)
            if not inventory:
                merged.append(slot)
                continue
            next_slot = dict(slot)
            active_cloud = dict(next_slot.get('active_cloud') or {})
            inventory_cloud = dict(inventory.get('active_cloud') or {})
            for field in ('cloud_name', 'local_device_id', 'api_port', 'adb_port', 'runtime_ip', 'status', 'is_running'):
                if inventory_cloud.get(field) not in (None, ''):
                    active_cloud[field] = inventory_cloud.get(field)
            binding_cloud_name = str((slot.get('binding') or {}).get('device_name') or '').strip()
            if binding_cloud_name:
                active_cloud['cloud_name'] = binding_cloud_name
            if active_cloud:
                next_slot['active_cloud'] = active_cloud
            if inventory.get('active_device') is not None:
                next_slot['active_device'] = inventory.get('active_device')
            merged.append(next_slot)
        return merged

    @classmethod
    def _restore_slot_key(cls, slot: Dict[str, Any]) -> str:
        binding = dict(slot.get('binding') or {})
        host_ip = str(slot.get('host_ip') or binding.get('host_ip') or binding.get('device_ip') or '').strip()
        slot_index = cls._coerce_int(cls._slot_global_index(slot), 0, minimum=0)
        cloud_name = str(binding.get('device_name') or (slot.get('active_cloud') or {}).get('cloud_name') or '').strip()
        return f'{host_ip}:{slot_index}:{cloud_name}'

    @classmethod
    def _reserve_restore_slot(cls, *, owner: str, slot: Dict[str, Any]) -> str:
        key = cls._restore_slot_key(slot)
        if not key or key == ':0:':
            raise RuntimeError('空闲坑位信息不完整，无法锁定恢复目标')
        current_owner = cls._ACTIVE_RESTORE_SLOT_RESERVATIONS.get(key)
        if current_owner and current_owner != owner:
            raise RuntimeError(f'坑位已被其他养号任务占用：{key}')
        cls._ACTIVE_RESTORE_SLOT_RESERVATIONS[key] = owner
        return key

    @classmethod
    def _release_restore_slot(cls, *, owner: str, slot_key: str) -> None:
        key = str(slot_key or '').strip()
        if key and cls._ACTIVE_RESTORE_SLOT_RESERVATIONS.get(key) == owner:
            cls._ACTIVE_RESTORE_SLOT_RESERVATIONS.pop(key, None)

    @staticmethod
    def _host_api_from_url(host_api_url: str, *, timeout: int = 30) -> MoyuntengHostAPI:
        return MoyuntengHostAPI(str(host_api_url or '').rstrip('/'), timeout=timeout)

    async def _is_restore_slot_reachable(self, slot: Dict[str, Any]) -> bool:
        binding = dict(slot.get('binding') or {})
        host_api_url = str(binding.get('host_api_url') or self._build_host_api_url(slot.get('host_ip') or binding.get('host_ip'))).rstrip('/')
        if not host_api_url:
            return False
        host_api = self._host_api_from_url(host_api_url, timeout=3)
        try:
            await host_api.list_android_clouds()
        except Exception as exc:  # noqa: BLE001
            logger.warning('恢复坑位主机不可达，已跳过: slot={} host_api_url={} error={}', slot.get('index_num'), host_api_url, exc)
            return False
        finally:
            await host_api.close()

        active_cloud = dict(slot.get('active_cloud') or {})
        is_running = bool(active_cloud.get('is_running')) or str(active_cloud.get('status') or '').strip().lower() == 'running'
        if is_running:
            runtime = self._runtime_summary_from_restore_slot(slot, active_cloud)
            for port_key in ('api_port', 'adb_port'):
                port = self._coerce_int(runtime.get(port_key), 0, minimum=0)
                host_ip = str(runtime.get('host_ip') or '').strip()
                if not host_ip or port <= 0:
                    continue
                try:
                    reader, writer = await asyncio.wait_for(asyncio.open_connection(host_ip, port), timeout=2.0)
                    writer.close()
                    with contextlib.suppress(Exception):
                        await writer.wait_closed()
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        '恢复坑位端口不可达，已跳过: slot={} host={} port={} error={}',
                        slot.get('index_num'),
                        host_ip,
                        port,
                        exc,
                    )
                    return False
        return True

    async def _load_restore_candidate_slots(self) -> List[Dict[str, Any]]:
        restore_config_slots = sync_extra_runtime_slots(collect_register_slot_bindings(), include_unreachable=False)
        merged_slots: List[Dict[str, Any]] = []
        existing_keys: set[str] = set()
        for slot in restore_config_slots:
            key = self._restore_slot_key(slot)
            if key in existing_keys:
                continue
            merged_slots.append(slot)
            existing_keys.add(key)
        merged_slots = await self._merge_restore_slot_inventory(merged_slots)
        await self._reconcile_restore_slot_task_flags(merged_slots)

        candidates = [
            slot for slot in merged_slots
            if isinstance(slot, dict)
            and bool(slot.get('enabled', True))
            and self._slot_binding_order_id(slot) is not None
            and not self._slot_binding_has_order_conflict(slot)
            and not self._slot_has_running_task(slot)
            and bool(slot.get('runtime_reachable', True))
            and str(((slot.get('active_cloud') or {}).get('cloud_name')) or ((slot.get('binding') or {}).get('device_name')) or '').strip()
        ]
        candidates.sort(key=self._slot_sort_key)
        reachable_candidates: List[Dict[str, Any]] = []
        for slot in candidates:
            if await self._is_restore_slot_reachable(slot):
                reachable_candidates.append(slot)
        return reachable_candidates

    @classmethod
    def _normalize_restore_slot_keys(cls, config: Optional[Dict[str, Any]]) -> List[str]:
        values: List[Any] = []
        for key in ('restore_slot_keys', 'selected_restore_slot_keys', 'restore_slots'):
            raw_value = (config or {}).get(key)
            if raw_value in (None, ''):
                continue
            values.extend(raw_value if isinstance(raw_value, list) else [raw_value])

        normalized: List[str] = []
        for item in values:
            if isinstance(item, dict):
                item = item.get('key') or item.get('slot_key') or item.get('restore_slot_key')
            text_value = str(item or '').strip()
            if text_value and ':' in text_value and text_value not in normalized:
                normalized.append(text_value)
        return normalized

    @classmethod
    def _normalize_restore_slot_indexes(cls, config: Optional[Dict[str, Any]]) -> List[int]:
        values: List[Any] = []
        for key in ('restore_slot_indexes', 'selected_restore_slot_indexes', 'restore_slots'):
            raw_value = (config or {}).get(key)
            if raw_value in (None, ''):
                continue
            values.extend(raw_value if isinstance(raw_value, list) else [raw_value])

        normalized: List[int] = []
        for item in values:
            if isinstance(item, dict):
                item = item.get('slot') or item.get('slot_index') or item.get('index_num')
            value = cls._coerce_int(item, 0, minimum=0)
            if value > 0 and value not in normalized:
                normalized.append(value)
        return normalized

    @classmethod
    def _has_restore_slot_selection(cls, config: Optional[Dict[str, Any]]) -> bool:
        return bool(cls._normalize_restore_slot_keys(config) or cls._normalize_restore_slot_indexes(config))

    @classmethod
    def _restore_slot_selection_matches(
        cls,
        slot: Dict[str, Any],
        *,
        selected_keys: List[str],
        selected_indexes: List[int],
    ) -> bool:
        slot_key = cls._restore_slot_key(slot)
        if selected_keys:
            return slot_key in selected_keys
        if not selected_indexes:
            return False
        global_index = cls._coerce_int(cls._slot_global_index(slot), 0, minimum=0)
        return global_index > 0 and global_index in selected_indexes

    @classmethod
    def _filter_restore_candidates_for_selection(
        cls,
        candidates: List[Dict[str, Any]],
        config: Optional[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        selected_keys = cls._normalize_restore_slot_keys(config)
        selected_indexes = cls._normalize_restore_slot_indexes(config)
        if not selected_keys and not selected_indexes:
            return list(candidates)
        selected_key_order = {key: index for index, key in enumerate(selected_keys)}
        selected_index_order = {value: index for index, value in enumerate(selected_indexes)}

        def sort_key(slot: Dict[str, Any]) -> tuple[int, int, tuple[int, int]]:
            slot_key = cls._restore_slot_key(slot)
            slot_index = cls._coerce_int(cls._slot_global_index(slot), 0, minimum=0)
            if slot_key in selected_key_order:
                return (0, selected_key_order[slot_key], cls._slot_sort_key(slot))
            return (1, selected_index_order.get(slot_index, 999999), cls._slot_sort_key(slot))

        return sorted(
            [
                slot for slot in candidates
                if cls._restore_slot_selection_matches(slot, selected_keys=selected_keys, selected_indexes=selected_indexes)
            ],
            key=sort_key,
        )

    @classmethod
    def _restore_slot_selection_payload(cls, slots: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        payload: List[Dict[str, Any]] = []
        for slot in slots:
            binding = dict(slot.get('binding') or {})
            active_cloud = dict(slot.get('active_cloud') or {})
            slot_index = cls._coerce_int(cls._slot_global_index(slot), 0, minimum=0)
            payload.append(
                {
                    'key': cls._restore_slot_key(slot),
                    'slot': slot_index or None,
                    'local_index': cls._slot_runtime_local_index(slot),
                    'cloud_name': str(binding.get('device_name') or active_cloud.get('cloud_name') or '').strip(),
                    'host_ip': str(slot.get('host_ip') or binding.get('host_ip') or binding.get('device_ip') or '').strip(),
                    'order_id': cls._slot_binding_order_id(slot),
                    'is_running': bool(active_cloud.get('is_running')) or str(active_cloud.get('status') or '').strip().lower() == 'running',
                }
            )
        return payload

    @classmethod
    def _restore_slot_selection_text(cls, config: Optional[Dict[str, Any]]) -> str:
        keys = cls._normalize_restore_slot_keys(config)
        indexes = cls._normalize_restore_slot_indexes(config)
        if keys:
            return '、'.join(keys[:5])
        if indexes:
            return '、'.join(f'坑位 {value}' for value in indexes[:5])
        return '自动分配空闲坑位'

    async def _find_cloud_item_for_restore_slot(self, slot: Dict[str, Any]) -> tuple[MoyuntengHostAPI, Dict[str, Any]]:
        binding = dict(slot.get('binding') or {})
        active_cloud = dict(slot.get('active_cloud') or {})
        cloud_name = str(binding.get('device_name') or binding.get('name') or active_cloud.get('cloud_name') or '').strip()
        host_api_url = str(binding.get('host_api_url') or self._build_host_api_url(slot.get('host_ip') or binding.get('host_ip'))).rstrip('/')
        if not cloud_name or not host_api_url:
            raise RuntimeError('空闲坑位缺少云机名或主机地址')
        host_api = self._host_api_from_url(host_api_url, timeout=max(int(self.settings.MYT_HOST_API_TIMEOUT or 20), 30))
        try:
            payload = await host_api.list_android_clouds(name=cloud_name)
            items = host_api.extract_items(payload)
            target_item = next((item for item in items if str(item.get('name') or '').strip() == cloud_name), None)
            if target_item is None:
                local_index = self._slot_runtime_local_index(slot)
                payload = await host_api.list_android_clouds(index_num=local_index if local_index and local_index > 0 else None)
                items = host_api.extract_items(payload)
                target_item = next((item for item in items if str(item.get('name') or '').strip() == cloud_name), None)
            if target_item is None:
                raise RuntimeError(f'空闲坑位云机不存在：{cloud_name}')
            return host_api, target_item
        except Exception:
            await host_api.close()
            raise

    async def _allocate_restore_slot(self, *, owner: str, config: Optional[Dict[str, Any]] = None) -> tuple[Dict[str, Any], MoyuntengHostAPI, Dict[str, Any], str]:
        all_candidates = await self._load_restore_candidate_slots()
        if not all_candidates:
            raise RuntimeError('没有可用空闲坑位：请确认注册备份坑位没有正在执行的任务')
        manual_selection = self._has_restore_slot_selection(config)
        candidates = self._filter_restore_candidates_for_selection(all_candidates, config)
        if manual_selection and not candidates:
            raise RuntimeError(f'指定恢复坑位当前不可用或已有任务占用：{self._restore_slot_selection_text(config)}')
        last_error = ''
        for slot in candidates:
            slot_key = self._restore_slot_key(slot)
            if self._ACTIVE_RESTORE_SLOT_RESERVATIONS.get(slot_key):
                last_error = f'坑位正在被其他养号任务占用：{slot_key}'
                continue
            try:
                self._reserve_restore_slot(owner=owner, slot=slot)
                host_api, cloud_item = await self._find_cloud_item_for_restore_slot(slot)
                return slot, host_api, cloud_item, slot_key
            except Exception as exc:  # noqa: BLE001
                last_error = self._describe_exception(exc)
                self._release_restore_slot(owner=owner, slot_key=slot_key)
                continue
        prefix = '指定恢复坑位不可用' if manual_selection else '没有可用空闲坑位'
        raise RuntimeError(f'{prefix}：{last_error or "候选坑位均不可用"}')

    async def _ensure_restore_slot_cloud_running(
        self,
        *,
        slot: Dict[str, Any],
        host_api: MoyuntengHostAPI,
        cloud_item: Dict[str, Any],
    ) -> tuple[Dict[str, Any], Dict[str, Any]]:
        cloud_name = str(cloud_item.get('name') or '').strip()
        if not cloud_name:
            raise RuntimeError('空闲坑位云机名为空')
        slot_index = self._coerce_int(self._slot_global_index(slot), 0, minimum=0)
        local_index = self._slot_runtime_local_index(slot)
        if local_index and local_index > 0:
            payload = await host_api.list_android_clouds(index_num=local_index)
            for item in host_api.extract_items(payload):
                name = str(item.get('name') or '').strip()
                if not name or name == cloud_name:
                    continue
                if str(item.get('status') or '').strip().lower() == 'running':
                    await host_api.stop_android_cloud(name)
            await asyncio.sleep(1)
        started_by_task = False
        if str(cloud_item.get('status') or '').strip().lower() != 'running':
            result = await host_api.start_android_cloud(cloud_name)
            if not host_api.is_success(result):
                raise RuntimeError(str(result.get('message') or result.get('error') or f'启动云机失败：{cloud_name}').strip())
            refreshed = await host_api.wait_for_cloud(cloud_name, desired_status='running', timeout=240)
            if not refreshed:
                raise RuntimeError(f'云机未在规定时间进入 running：{cloud_name}')
            cloud_item = refreshed
            started_by_task = True
        runtime_target = self._runtime_summary_from_restore_slot(slot, cloud_item)
        runtime_target['started_by_task'] = started_by_task
        runtime_target['was_running_before'] = not started_by_task
        runtime_target['slot'] = slot_index or runtime_target.get('slot')
        runtime_target['local_index'] = local_index
        return runtime_target, cloud_item

    async def _prepare_restored_account_runtime(
        self,
        batch_id: str,
        target: Dict[str, Any],
        config: Dict[str, Any],
    ) -> Dict[str, Any]:
        account_id = int(target['account_id'])
        owner = f'restore:{batch_id}:{account_id}'
        slot: Optional[Dict[str, Any]] = None
        host_api: Optional[MoyuntengHostAPI] = None
        slot_key = ''
        try:
            slot, host_api, cloud_item, slot_key = await self._allocate_restore_slot(owner=owner, config=config)
            runtime_target, cloud_item = await self._ensure_restore_slot_cloud_running(slot=slot, host_api=host_api, cloud_item=cloud_item)
            restore_slot_order_id = self._slot_binding_order_id(slot)
            reference_order_id = self._coerce_int(
                target.get('reference_proxy_order_id') or target.get('order_id'),
                0,
                minimum=0,
            )
            target.update(
                {
                    'slot_index': runtime_target.get('slot') or slot.get('index_num'),
                    'local_index': runtime_target.get('local_index'),
                    'cloud_name': runtime_target.get('cloud_name'),
                    'host_ip': runtime_target.get('host_ip'),
                    'source_host_ip': runtime_target.get('source_host_ip'),
                    'api_port': runtime_target.get('api_port'),
                    'adb_port': runtime_target.get('adb_port'),
                    'runtime_ip': runtime_target.get('runtime_ip'),
                    'order_id': restore_slot_order_id or None,
                    'current_proxy_order_id': restore_slot_order_id or None,
                    'reference_proxy_order_id': target.get('reference_proxy_order_id') or (reference_order_id or None),
                    'restore_slot_order_id': restore_slot_order_id,
                    'device_name': runtime_target.get('cloud_name'),
                    'allocated_restore_slot_key': slot_key,
                }
            )
            await self._update_task_progress(
                batch_id,
                account_id,
                'running',
                8,
                f"已分配空闲坑位 {target.get('slot_index')}，正在恢复号档",
            )
            await self._update_task_runtime_binding(
                batch_id=batch_id,
                account_id=account_id,
                runtime_target=runtime_target,
            )
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=target.get('device_id'),
                stage='prepare_target',
                status='running',
                progress=8,
                message=f"恢复号档到 {runtime_target.get('cloud_name')}（坑位 {target.get('slot_index')}）",
                payload={
                    'target': target,
                    'runtime_target': runtime_target,
                    'slot': slot,
                },
            )
            host_api_url = str(runtime_target.get('host_api_url') or self._build_host_api_url(runtime_target.get('source_host_ip') or runtime_target.get('host_ip'))).rstrip('/')
            restore_runtime = await asyncio.to_thread(
                XHSAppBackupRestoreService.resolve_cloud_runtime,
                host_api_url,
                str(runtime_target['cloud_name']),
            )
            restore_proxy_plan = await self._prepare_restore_reference_proxy(
                batch_id=batch_id,
                account_id=account_id,
                target=target,
                runtime_target=runtime_target,
                restore_runtime=restore_runtime,
                config=config,
            )
            restore_proxy_override = dict(restore_proxy_plan.get('selected_proxy') or {})
            proxy_target_regions = [
                str(restore_proxy_plan.get('target_region') or '').strip()
            ] if str(restore_proxy_plan.get('target_region') or '').strip() else []
            restore_result = await asyncio.to_thread(
                XHSAppBackupRestoreService.restore_xhs_app_data,
                restore_runtime,
                Path(str(target.get('backup_archive_path') or '')).expanduser(),
                stop_app=True,
                restart_app=True,
                clear_existing=True,
                apply_host_model=True,
                allow_identity_mismatch=False,
                proxy_override=restore_proxy_override or None,
                proxy_target_regions=proxy_target_regions,
                proxy_target_cities=[restore_proxy_plan.get('target_city')] if str(restore_proxy_plan.get('target_city') or '').strip() else [],
                trust_proxy_override=bool(restore_proxy_override),
                strict_clone=True,
                restore_mode=str(config.get('restore_mode') or 'fast-safe'),
            )
            runtime_target.update(
                {
                    'host_ip': restore_result.get('host_ip') or runtime_target.get('host_ip'),
                    'api_port': restore_result.get('api_port') or runtime_target.get('api_port'),
                    'adb_port': restore_result.get('adb_port') or runtime_target.get('adb_port'),
                    'runtime_ip': restore_result.get('runtime_ip') or runtime_target.get('runtime_ip'),
                    'restore_result': restore_result,
                }
            )
            target.update(
                {
                    'host_ip': runtime_target.get('host_ip'),
                    'api_port': runtime_target.get('api_port'),
                    'adb_port': runtime_target.get('adb_port'),
                    'runtime_ip': runtime_target.get('runtime_ip'),
                }
            )
            await self._update_task_progress(
                batch_id,
                account_id,
                'running',
                10,
                f"号档已恢复：{runtime_target.get('cloud_name')}",
            )
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=target.get('device_id'),
                stage='restore_profile',
                status='success',
                progress=10,
                message=f"号档恢复完成：{target.get('backup_archive_name')}",
                payload=restore_result,
            )
            return self._normalize_runtime_target_host(runtime_target, preferred_port=runtime_target.get('adb_port'))
        finally:
            if host_api is not None:
                await host_api.close()

    async def _prepare_restore_reference_proxy(
        self,
        *,
        batch_id: str,
        account_id: int,
        target: Dict[str, Any],
        runtime_target: Dict[str, Any],
        restore_runtime: Any,
        config: Dict[str, Any],
    ) -> Dict[str, Any]:
        fallback_regions = self._normalize_text_list(config.get('fallback_target_region'))
        target_region = str(
            target.get('reference_proxy_region')
            or target.get('proxy_region')
            or (fallback_regions[0] if fallback_regions else '')
            or ''
        ).strip()
        if not target_region:
            raise RuntimeError('恢复号档前无法换同省/同市 IP：账号缺少历史省份')
        target_city = self._normalize_proxy_city(
            target.get('reference_proxy_city') or target.get('proxy_city') or ''
        )
        reference_city = target_city
        proxy_provider = self._normalize_proxy_provider(config.get('proxy_provider'))
        if target_city:
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=target.get('device_id'),
                stage='switch_proxy',
                status='running',
                progress=9,
                message=f'恢复前按省份 {target_region} 换新 IP，历史城市 {target_city} 仅记录不拦截',
                payload={
                    'target_region': target_region,
                    'reference_city': target_city,
                    'proxy_provider': proxy_provider,
                },
            )
        if not bool(config.get('prefer_reference_proxy_city_for_restore', False)):
            target_city = ''
        reference_order_id = self._coerce_int(
            target.get('reference_proxy_order_id') or target.get('historical_proxy_order_id'),
            0,
            minimum=0,
        )
        current_order_id = self._coerce_int(
            target.get('current_proxy_order_id') or target.get('order_id'),
            0,
            minimum=0,
        )
        restore_slot_order_id = self._coerce_int(target.get('restore_slot_order_id'), 0, minimum=0)
        effective_order_id = int(current_order_id)
        order_source = 'current_slot_proxy_order'
        if proxy_provider == 'benfuip' and restore_slot_order_id > 0:
            effective_order_id = int(restore_slot_order_id)
            order_source = 'restore_slot_proxy_order'
            if restore_slot_order_id != reference_order_id:
                await self._append_task_log(
                    batch_id=batch_id,
                    account_id=account_id,
                    device_id=target.get('device_id'),
                    stage='switch_proxy',
                    status='running',
                    progress=9,
                    message=f'恢复旧号按当前恢复坑位订单 {restore_slot_order_id} 换新 IP，历史订单 {reference_order_id or "-"} 仅作参考',
                    payload={
                        'reference_order_id': reference_order_id,
                        'restore_slot_order_id': restore_slot_order_id,
                    },
                )
        if effective_order_id <= 0:
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=target.get('device_id'),
                stage='switch_proxy',
                status='failed',
                progress=9,
                message='恢复前换新 IP 失败：缺少当前可用代理订单',
                payload={
                    'reason': 'missing_reference_proxy_order',
                    'target_region': target_region,
                    'target_city': target_city,
                    'restore_slot_order_id': target.get('restore_slot_order_id'),
                    'reference_city': reference_city,
                },
            )
            raise RuntimeError('恢复旧号缺少当前可用代理订单，无法换同省/同市新 IP')
        reference_proxy_ip = str(
            target.get('reference_proxy_ip') or target.get('current_ip') or ''
        ).strip()
        reference_proxy_endpoint = str(
            target.get('reference_proxy_endpoint')
            or (target.get('backup_proxy_reference') or {}).get('reference_proxy_endpoint')
            or ''
        ).strip()
        exchange_reference = reference_proxy_ip or reference_proxy_endpoint
        unavailable_proxy = (
            {'ip': exchange_reference}
            if exchange_reference and not self._is_private_like_ip(exchange_reference)
            else None
        )
        binding = {
            'order_id': int(effective_order_id),
            'slot': target.get('slot_index') or runtime_target.get('slot'),
            'device_name': runtime_target.get('cloud_name'),
            'cloud_name': runtime_target.get('cloud_name'),
            'source': order_source,
            'runtime_proxy': {'ip': exchange_reference} if exchange_reference else {},
        }
        await self._append_task_log(
            batch_id=batch_id,
            account_id=account_id,
            device_id=target.get('device_id'),
            stage='switch_proxy',
            status='running',
            progress=9,
            message=(
                f'恢复前按代理订单 {effective_order_id} 换新 IP：'
                f'{target_region}{(" " + target_city) if target_city else ""}'
            ),
            payload={
                'binding': binding,
                'reference_proxy_ip': reference_proxy_ip,
                'reference_proxy_endpoint': reference_proxy_endpoint,
                'target_region': target_region,
                'target_city': target_city,
                'reference_city': reference_city,
            },
        )
        result = await asyncio.to_thread(
            XHSAppBackupRestoreService._assign_restore_proxy_with_registration_flow,
            restore_runtime,
            binding,
            target_regions=[target_region],
            target_cities=[target_city] if target_city else [],
            unavailable_proxy=unavailable_proxy,
        )
        if result.get('status') != 'success' or not isinstance(result.get('selected_proxy'), dict):
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=target.get('device_id'),
                stage='switch_proxy',
                status='failed',
                progress=9,
                message='恢复前换新 IP 失败',
                payload=result,
            )
            raise RuntimeError('恢复前换新 IP 失败：' + self._dump_json(result)[:800])
        selected_proxy = dict(result.get('selected_proxy') or {})
        selected_public_ip = str(
            selected_proxy.get('public_ip')
            or selected_proxy.get('ip')
            or selected_proxy.get('endpoint_host')
            or ''
        ).strip()
        selected_proxy.setdefault('previous_proxy_ip', exchange_reference)
        selected_proxy.setdefault('area_name', target_region)
        selected_proxy.setdefault('regionName', target_region)
        selected_proxy.setdefault('city', target_city)
        selected_proxy.setdefault('match_scope', 'city' if target_city else 'region')
        selected_proxy.setdefault('source', 'pre_restore_reference_order_exchange')
        selected_proxy.setdefault('proxy_provider', proxy_provider)
        selected_proxy.setdefault('order_id', int(effective_order_id))
        target['pre_restore_proxy_prepared'] = True
        target['pre_restore_proxy'] = selected_proxy
        target['pre_restore_proxy_assignment'] = result
        target['current_ip'] = selected_public_ip or target.get('current_ip')
        target['proxy_region'] = target_region
        target['proxy_city'] = target_city
        target['reference_proxy_city'] = reference_city
        target['order_id'] = int(effective_order_id)
        target['current_proxy_order_id'] = int(effective_order_id)
        target['force_new_proxy_ip'] = False
        await self._sync_selected_proxy_to_device(
            target=target,
            runtime_target=runtime_target,
            selected_proxy=selected_proxy,
        )
        await self._append_task_log(
            batch_id=batch_id,
            account_id=account_id,
            device_id=target.get('device_id'),
            stage='switch_proxy',
            status='success',
            progress=10,
            message=f'恢复前新 IP 已准备：{exchange_reference or "-"} → {selected_public_ip or "-"}',
            payload={
                'assignment': result,
                'selected_proxy': selected_proxy,
                'target_region': target_region,
                'target_city': target_city,
                'reference_city': reference_city,
            },
        )
        return {
            'status': 'success',
            'target_region': target_region,
            'target_city': target_city,
            'reference_city': reference_city,
            'selected_proxy': selected_proxy,
            'assignment': result,
        }

    async def _sync_selected_proxy_to_device(
        self,
        *,
        target: Dict[str, Any],
        runtime_target: Dict[str, Any],
        selected_proxy: Dict[str, Any],
    ) -> None:
        proxy_ip = str(
            selected_proxy.get('public_ip')
            or selected_proxy.get('ip')
            or ''
        ).strip()
        if not proxy_ip:
            return
        proxy_region = str(
            selected_proxy.get('area_name')
            or selected_proxy.get('regionName')
            or target.get('proxy_region')
            or ''
        ).strip()
        device_id = self._coerce_int(
            target.get('device_id') or runtime_target.get('device_id'),
            0,
            minimum=0,
        )
        cloud_name = str(runtime_target.get('cloud_name') or target.get('device_name') or '').strip()
        host_ip = str(runtime_target.get('host_ip') or runtime_target.get('source_host_ip') or target.get('host_ip') or '').strip()
        api_port = self._coerce_int(runtime_target.get('api_port') or target.get('api_port'), 0, minimum=0)
        if not device_id and not (cloud_name and (host_ip or api_port)):
            return

        async with AsyncSessionLocal() as db:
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
                        'proxy_ip': proxy_ip,
                        'proxy_region': proxy_region or None,
                    },
                )
            else:
                await db.execute(
                    text(
                        """
                        UPDATE devices
                        SET proxy_ip = :proxy_ip,
                            proxy_region = :proxy_region,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE device_name = :cloud_name
                          AND (:host_ip = '' OR ip_address = :host_ip)
                          AND (:api_port = 0 OR port = :api_port)
                        """
                    ),
                    {
                        'cloud_name': cloud_name,
                        'host_ip': host_ip,
                        'api_port': int(api_port or 0),
                        'proxy_ip': proxy_ip,
                        'proxy_region': proxy_region or None,
                    },
                )
            await db.commit()

    async def _update_task_runtime_binding(
        self,
        *,
        batch_id: str,
        account_id: int,
        runtime_target: Dict[str, Any],
    ) -> None:
        cloud_name = str(runtime_target.get('cloud_name') or '').strip()
        device_id = None
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    """
                    SELECT d.id
                    FROM devices d
                    WHERE d.device_name = :cloud_name
                    ORDER BY
                        CASE
                            WHEN d.ip_address = :host_ip AND d.port = :api_port THEN 0
                            WHEN d.ip_address = :host_ip THEN 1
                            WHEN d.port = :api_port THEN 2
                            ELSE 3
                        END,
                        d.updated_at DESC,
                        d.created_at DESC,
                        d.id DESC
                    LIMIT 1
                    """
                ),
                {
                    'cloud_name': cloud_name,
                    'host_ip': str(runtime_target.get('host_ip') or runtime_target.get('source_host_ip') or '').strip(),
                    'api_port': self._coerce_int(runtime_target.get('api_port'), 0, minimum=0) or None,
                },
            )
            row = result.fetchone()
            if row and row[0] is not None:
                device_id = int(row[0])
            await db.execute(
                text(
                    """
                    UPDATE task_progress
                    SET device_id = COALESCE(:device_id, device_id),
                        updated_at = CURRENT_TIMESTAMP
                    WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                      AND account_id = :account_id
                    """
                ),
                {
                    'batch_id': batch_id,
                    'account_id': int(account_id),
                    'device_id': device_id,
                },
            )
            await db.execute(
                text(
                    """
                    UPDATE accounts
                    SET device_id = COALESCE(:device_id, device_id),
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = :account_id
                    """
                ),
                {
                    'account_id': int(account_id),
                    'device_id': device_id,
                },
            )
            if device_id:
                await db.execute(
                    text(
                        """
                        UPDATE devices
                        SET current_task_name = :task_name,
                            current_task_status = 'running',
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = :device_id
                        """
                    ),
                    {
                        'device_id': int(device_id),
                        'task_name': f'养号 {batch_id}',
                    },
                )
            await db.commit()
        if device_id:
            runtime_target['device_id'] = device_id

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
    def _extract_comments_sent_count(cls, payload: Any) -> int:
        if not isinstance(payload, dict):
            return 0
        candidates = [
            payload.get('comments_sent_count'),
            (payload.get('nurture') or {}).get('comments_sent_count') if isinstance(payload.get('nurture'), dict) else None,
            (payload.get('nurturing') or {}).get('comments_sent_count') if isinstance(payload.get('nurturing'), dict) else None,
            ((payload.get('nurturing') or {}).get('nurture') or {}).get('comments_sent_count')
            if isinstance(payload.get('nurturing'), dict) and isinstance((payload.get('nurturing') or {}).get('nurture'), dict)
            else None,
        ]
        counts: List[int] = []
        for value in candidates:
            if value in (None, ''):
                continue
            try:
                counts.append(max(0, int(value or 0)))
            except Exception:
                continue
        return max(counts, default=0)

    @classmethod
    def _apply_daily_comment_limit_to_config(cls, config: Dict[str, Any], comments_sent_today: int) -> tuple[Dict[str, Any], Dict[str, Any]]:
        effective = deepcopy(config or {})
        remaining = max(0, cls.DAILY_ACCOUNT_COMMENT_LIMIT - max(0, int(comments_sent_today or 0)))
        home_feed_mode = cls._uses_home_feed_browse_mode(effective)
        comment_pool = cls._normalize_comment_pool(effective)
        comments_enabled = (
            not home_feed_mode
            and str(effective.get('comment_generation_mode') or 'ai_from_note').strip().lower() != 'off'
            and (
                bool(comment_pool)
                or str(effective.get('comment_generation_mode') or 'ai_from_note').strip().lower() == 'ai_from_note'
            )
        )
        requested_raw = effective.get('max_comments')
        requested = (
            cls._coerce_int(requested_raw, 0, minimum=0)
            if requested_raw not in (None, '')
            else remaining
        )
        allowed = min(requested, remaining)
        if not comments_enabled or allowed <= 0:
            allowed = 0
            effective['comment_pool'] = []
            effective['comment_pool_text'] = ''
            effective['comments'] = []
            if comments_enabled:
                effective['comment_generation_mode'] = 'off'
        effective['max_comments'] = allowed
        effective['daily_comment_limit'] = cls.DAILY_ACCOUNT_COMMENT_LIMIT
        effective['comments_sent_today_before_run'] = max(0, int(comments_sent_today or 0))
        effective['comments_remaining_today_before_run'] = remaining
        return effective, {
            'daily_limit': cls.DAILY_ACCOUNT_COMMENT_LIMIT,
            'sent_today_before_run': max(0, int(comments_sent_today or 0)),
            'remaining_before_run': remaining,
            'requested_max_comments': requested,
            'effective_max_comments': allowed,
            'limited': comments_enabled and allowed < requested,
            'commenting_disabled_for_today': comments_enabled and remaining <= 0,
        }

    @classmethod
    def _target_note_assignment_key(cls, spec: Dict[str, Any]) -> str:
        if not isinstance(spec, dict):
            return ''
        candidates = [
            spec.get('note_id'),
            spec.get('source_note_id'),
            spec.get('source_url'),
            spec.get('note_url'),
            spec.get('url'),
            '|'.join(
                str(item or '').strip()
                for item in (
                    spec.get('keyword'),
                    spec.get('author_name') or ','.join(cls._normalize_target_users(spec.get('target_users'))),
                    spec.get('title') or ','.join(cls._normalize_note_title_keywords(spec.get('note_title_keywords'))),
                )
                if str(item or '').strip()
            ),
        ]
        return next((str(item or '').strip() for item in candidates if str(item or '').strip()), '')

    @classmethod
    def _append_target_note_assignment_overrides(
        cls,
        config: Dict[str, Any],
        *,
        account_ids: List[int],
        search_tasks: List[Dict[str, Any]],
        account_comment_capacity: Optional[Dict[int, int]] = None,
    ) -> tuple[Dict[str, Any], List[Dict[str, Any]]]:
        if bool(config.get('disable_target_note_assignment')):
            return config, []
        if str(config.get('comment_generation_mode') or '').strip().lower() == 'off':
            return config, []
        if config.get('max_comments') not in (None, '') and cls._coerce_int(config.get('max_comments'), 0, minimum=0) <= 0:
            return config, []
        if not account_ids or not search_tasks or cls._uses_home_feed_browse_mode(config):
            return config, []

        targets: List[Dict[str, Any]] = []
        seen_keys: set[str] = set()
        for task in search_tasks:
            if not isinstance(task, dict):
                continue
            keyword = cls._strip_leading_sequence_marker(task.get('keyword'))
            for raw_spec in task.get('target_note_specs') or []:
                if not isinstance(raw_spec, dict):
                    continue
                spec = cls._sanitize_target_note_spec(raw_spec, keyword=keyword)
                key = cls._target_note_assignment_key(spec)
                if not key or key in seen_keys:
                    continue
                seen_keys.add(key)
                targets.append({'key': key, 'keyword': keyword or str(spec.get('keyword') or '').strip(), 'spec': spec})
        if not targets:
            return config, []

        capacity_by_account = {
            int(account_id): max(
                0,
                int((account_comment_capacity or {}).get(int(account_id), cls.DAILY_ACCOUNT_COMMENT_LIMIT) or 0),
            )
            for account_id in account_ids
            if int(account_id) > 0
        }
        assignments: Dict[int, List[Dict[str, Any]]] = {account_id: [] for account_id in capacity_by_account}
        account_cycle = [account_id for account_id in account_ids if int(account_id) in capacity_by_account and capacity_by_account[int(account_id)] > 0]
        if not account_cycle:
            raise RuntimeError(f"目标笔记需要 {len(targets)} 条评论，但所选账号今日已无剩余评论额度")
        if sum(capacity_by_account.values()) < len(targets):
            raise RuntimeError(
                f"目标笔记需要 {len(targets)} 条评论，但所选账号今日剩余评论额度只有 {sum(capacity_by_account.values())} 条"
            )
        cursor = 0
        for target in targets:
            for _ in range(len(account_cycle)):
                account_id = int(account_cycle[cursor % len(account_cycle)])
                cursor += 1
                if capacity_by_account.get(account_id, 0) <= 0:
                    continue
                assignments[account_id].append(target)
                capacity_by_account[account_id] -= 1
                break

        existing_overrides = [dict(item) for item in (config.get('overrides') or []) if isinstance(item, dict)]
        override_by_account: Dict[int, Dict[str, Any]] = {}
        for item in existing_overrides:
            try:
                override_by_account[int(item.get('account_id'))] = item
            except Exception:
                continue

        all_targets_by_keyword: Dict[str, List[Dict[str, Any]]] = {}
        for target in targets:
            spec = dict(target['spec'])
            keyword = cls._strip_leading_sequence_marker(target.get('keyword') or spec.get('keyword'))
            if keyword:
                all_targets_by_keyword.setdefault(keyword, []).append(target)

        assignment_plan: List[Dict[str, Any]] = []
        for account_id, assigned_targets in assignments.items():
            tasks_by_keyword: Dict[str, Dict[str, Any]] = {}
            assigned_keys = {str(target['key']) for target in assigned_targets}
            for keyword, keyword_targets in all_targets_by_keyword.items():
                task = tasks_by_keyword.setdefault(
                    keyword,
                    {'keyword': keyword, 'target_users': [], 'note_title_keywords': [], 'target_note_specs': []},
                )
                for target in keyword_targets:
                    spec = dict(target['spec'])
                    target_key = str(target['key'])
                    comments = (
                        cls._filter_comments_for_note_content(spec, spec.get('comment_pool') or config.get('comment_pool'))
                        if target_key in assigned_keys
                        else []
                    )
                    if comments:
                        spec['comment_pool'] = comments
                    else:
                        spec.pop('comment_pool', None)
                    for user in cls._normalize_target_users(spec.get('target_users')):
                        if user not in task['target_users']:
                            task['target_users'].append(user)
                    for title in cls._normalize_note_title_keywords(spec.get('note_title_keywords')):
                        if title not in task['note_title_keywords']:
                            task['note_title_keywords'].append(title)
                    task['target_note_specs'].append(spec)

            for target in assigned_targets:
                spec = dict(target['spec'])
                keyword = cls._strip_leading_sequence_marker(target.get('keyword') or spec.get('keyword'))
                if not keyword:
                    continue
                for user in cls._normalize_target_users(spec.get('target_users')):
                    if user not in tasks_by_keyword[keyword]['target_users']:
                        tasks_by_keyword[keyword]['target_users'].append(user)
                for title in cls._normalize_note_title_keywords(spec.get('note_title_keywords')):
                    if title not in tasks_by_keyword[keyword]['note_title_keywords']:
                        tasks_by_keyword[keyword]['note_title_keywords'].append(title)

            assigned_tasks = list(tasks_by_keyword.values())
            if not assigned_tasks:
                continue
            override = override_by_account.get(account_id) or {'account_id': account_id}
            nurture = dict(override.get('nurture') if isinstance(override.get('nurture'), dict) else override)
            clear_fields = {
                str(item).strip()
                for item in nurture.get('clear_inherited_fields') or []
                if str(item).strip()
            }
            clear_fields.update(
                {
                    'search_tasks',
                    'search_task_text',
                    'search_tasks_text',
                    'search_plan_text',
                    'target_note_specs',
                    'keyword',
                    'target_users',
                    'target_user',
                    'note_title_keywords',
                    'random_search_keywords',
                    'random_search_keyword_text',
                    'comment_pool',
                    'comment_pool_text',
                }
            )
            nurture.update(
                {
                    'clear_inherited_fields': sorted(clear_fields),
                    'search_tasks': assigned_tasks,
                    'preserve_search_tasks': True,
                    'merge_same_keyword_targets': False,
                    'target_note_specs': [],
                    'keyword': '',
                    'target_users': [],
                    'target_user': '',
                    'note_title_keywords': [],
                    'random_search_keywords': [],
                    'comment_pool': [],
                    'comment_pool_text': '',
                    'max_comments': len(assigned_targets),
                    'comment_generation_mode': str(config.get('comment_generation_mode') or 'manual').strip() or 'manual',
                }
            )
            override['account_id'] = account_id
            override['nurture'] = nurture
            override_by_account[account_id] = override
            assignment_plan.append(
                {
                    'account_id': account_id,
                    'target_count': len(assigned_targets),
                    'target_keys': [str(item['key']) for item in assigned_targets],
                }
            )

        if not assignment_plan:
            return config, []
        updated = deepcopy(config)
        passthrough_overrides: List[Dict[str, Any]] = []
        for item in existing_overrides:
            try:
                existing_account_id = int(item.get('account_id') or 0)
            except Exception:
                passthrough_overrides.append(item)
                continue
            if existing_account_id not in override_by_account:
                passthrough_overrides.append(item)
        updated['overrides'] = [*passthrough_overrides, *override_by_account.values()]
        updated['target_note_assignment'] = {
            'strategy': 'round_robin_per_account',
            'target_count': len(targets),
            'account_count': len(account_cycle),
            'assignments': assignment_plan,
        }
        return updated, assignment_plan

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

    @staticmethod
    def _normalize_ip_history_list(value: Any) -> List[str]:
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
            if item and item not in result:
                result.append(item)
        return result

    @staticmethod
    def _compact_identity_text(value: Any) -> str:
        return re.sub(r'[\s_\-]+', '', str(value or '').strip()).lower()

    @classmethod
    def _is_note_id_text(cls, value: Any, note_id: Any = None) -> bool:
        compact = cls._compact_identity_text(value)
        if not compact:
            return False
        note_compact = cls._compact_identity_text(note_id)
        if note_compact and compact in {note_compact, note_compact[-8:]}:
            return True
        return bool(re.fullmatch(r'[0-9a-f]{8,32}', compact))

    @classmethod
    def _is_placeholder_target_title(cls, value: Any, note_id: Any = None) -> bool:
        text_value = str(value or '').strip()
        if not text_value:
            return False
        compact = cls._compact_identity_text(text_value)
        if re.fullmatch(r'目标笔记\d*', compact):
            return True
        if re.fullmatch(r'任务包\d*[·•:：/|]?笔记\d*', compact):
            return True
        if re.fullmatch(r'待补全对标笔记[0-9a-z]*', compact):
            return True
        if re.fullmatch(r'参考笔记(?:未命名|[0-9a-z]{6,32})?', compact):
            return True
        return cls._is_note_id_text(text_value, note_id)

    @classmethod
    def _is_placeholder_target_user(cls, value: Any, note_id: Any = None) -> bool:
        text_value = str(value or '').strip()
        if not text_value:
            return False
        compact = cls._compact_identity_text(text_value)
        if re.fullmatch(r'目标笔记\d*', compact):
            return True
        if re.fullmatch(r'待补全对标笔记[0-9a-z]*', compact):
            return True
        note_compact = cls._compact_identity_text(note_id)
        return bool(note_compact and compact in {note_compact, note_compact[-8:]})

    @classmethod
    def _is_placeholder_note_body(cls, value: Any) -> bool:
        text_value = str(value or '').strip()
        if not text_value:
            return False
        placeholder_markers = [
            '当前未配置小红书解析服务',
            '已先保存链接',
            '配置解析服务后可重新导入',
            '等正文补全',
            '等解析好',
        ]
        return any(marker in text_value for marker in placeholder_markers)

    @classmethod
    def _is_placeholder_comment_text(cls, value: Any) -> bool:
        text_value = str(value or '').strip()
        if not text_value:
            return False
        placeholder_markers = [
            '正文补全',
            '先占位',
            '等解析',
            '解析好再补',
            '先存着',
        ]
        return any(marker in text_value for marker in placeholder_markers)

    _AREA_NUMBER_RE = re.compile(r'(?<![\d.])(\d+(?:\.\d+)?)\s*(?:多)?\s*(?:㎡|平方米|平米|平(?!层|台|均|方))')

    @classmethod
    def _normalize_area_number(cls, value: Any) -> str:
        text_value = str(value or '').strip()
        if not text_value:
            return ''
        if '.' in text_value:
            text_value = text_value.rstrip('0').rstrip('.')
        return text_value

    @classmethod
    def _extract_area_numbers(cls, value: Any) -> set[str]:
        return {
            normalized
            for normalized in (
                cls._normalize_area_number(match.group(1))
                for match in cls._AREA_NUMBER_RE.finditer(str(value or ''))
            )
            if normalized
        }

    @classmethod
    def _comment_matches_note_content(cls, spec: Dict[str, Any], comment: Any) -> bool:
        note = {
            'title': '\n'.join(
                [
                    str(spec.get('keyword') or ''),
                    str(spec.get('package_name') or ''),
                    str(spec.get('title') or ''),
                    str(spec.get('display_label') or ''),
                    *[str(item or '') for item in (spec.get('note_title_keywords') or [])],
                ]
            ),
            'body_text': '\n'.join(str(spec.get(key) or '') for key in ('body_text', 'content', 'desc')),
            'author_name': str(spec.get('author_name') or ''),
            'tags': [
                *[str(item or '') for item in (spec.get('tags') or [])],
                *[str(item or '') for item in (spec.get('target_users') or [])],
            ],
        }
        if not ContentAIService._comment_matches_note_source(note, str(comment or '')):
            return False
        comment_areas = cls._extract_area_numbers(comment)
        if not comment_areas:
            return True
        source_text = '\n'.join(
            str(spec.get(key) or '')
            for key in ('title', 'display_label', 'body_text', 'content', 'desc')
        )
        source_text = '\n'.join([
            source_text,
            *[str(item or '') for item in (spec.get('note_title_keywords') or [])],
        ])
        source_areas = cls._extract_area_numbers(source_text)
        return comment_areas.issubset(source_areas)

    @classmethod
    def _filter_comments_for_note_content(cls, spec: Dict[str, Any], comments: Any) -> List[str]:
        result: List[str] = []
        for item in cls._normalize_text_list(comments):
            if cls._is_placeholder_comment_text(item):
                continue
            if not cls._comment_matches_note_content(spec, item):
                continue
            if item not in result:
                result.append(item)
        return result

    @classmethod
    def _normalize_note_title_keywords(cls, value: Any, *, note_id: Any = None) -> List[str]:
        result: List[str] = []
        for item in cls._normalize_text_list(value):
            if cls._is_placeholder_target_title(item, note_id):
                continue
            if item not in result:
                result.append(item)
        return result

    @classmethod
    def _normalize_target_users(cls, value: Any, *, note_id: Any = None) -> List[str]:
        result: List[str] = []
        for item in cls._normalize_text_list(value):
            if cls._is_placeholder_target_user(item, note_id):
                continue
            if item not in result:
                result.append(item)
        return result

    @classmethod
    def _normalize_comment_pool(cls, config: Dict[str, Any]) -> List[str]:
        spec_comments = [
            comment
            for spec in (config.get('target_note_specs') or [])
            if isinstance(spec, dict)
            for comment in (spec.get('comment_pool') or [])
        ]
        search_task_spec_comments = [
            comment
            for task in (config.get('search_tasks') or [])
            if isinstance(task, dict)
            for spec in (task.get('target_note_specs') or [])
            if isinstance(spec, dict)
            for comment in (spec.get('comment_pool') or [])
        ]
        raw_comments = cls._normalize_text_list(
            config.get('comment_pool')
            or config.get('comment_pool_text')
            or config.get('comments')
            or spec_comments
            or search_task_spec_comments
        )
        return [item for item in raw_comments if not cls._is_placeholder_comment_text(item)]

    @classmethod
    def _normalize_random_search_keywords(cls, config: Dict[str, Any]) -> List[str]:
        return cls._normalize_text_list(
            config.get('random_search_keywords')
            or config.get('random_search_keyword_text')
            or config.get('random_keywords')
        )

    @classmethod
    def _normalize_target_note_urls(cls, config: Dict[str, Any]) -> List[str]:
        urls = []
        for value in ContentReferenceService.extract_xhs_urls('\n'.join(cls._normalize_text_list(config.get('target_note_urls')))):
            if value and value not in urls:
                urls.append(value)
        if urls:
            return urls
        return ContentReferenceService.extract_xhs_urls(
            '\n'.join(
                [
                    str(config.get('target_note_text') or ''),
                    str(config.get('target_notes_text') or ''),
                    str(config.get('search_task_text') or ''),
                ]
            )
        )

    @staticmethod
    def _strip_url_query(value: Any) -> str:
        text_value = str(value or '').strip()
        if not text_value:
            return ''
        return text_value.split('?', 1)[0].rstrip('/')

    @classmethod
    def _extract_share_note_metadata(cls, raw_text: Any) -> List[Dict[str, str]]:
        text_value = str(raw_text or '').strip()
        if not text_value:
            return []
        records: List[Dict[str, str]] = []
        for match in re.finditer(
            r'【(?P<title>[^【】]{2,160}?)\s+-\s+(?P<author>[^【】]{1,100}?)\s*\|\s*小红书',
            text_value,
            flags=re.IGNORECASE,
        ):
            title = re.sub(r'\s+', ' ', str(match.group('title') or '').strip())
            author = re.sub(r'\s+', ' ', str(match.group('author') or '').strip())
            if title or author:
                records.append({'title': title, 'author_name': author})
        if records:
            return records

        url_match = ContentReferenceService.URL_RE.search(text_value)
        if not url_match:
            return []
        prefix = text_value[: url_match.start()].strip()
        if not prefix:
            return []
        prefix = re.split(r'这篇笔记在【?小红书】?等你发现', prefix, maxsplit=1)[0].strip()
        prefix = prefix.splitlines()[-1].strip() if prefix.splitlines() else prefix
        prefix = cls._strip_leading_sequence_marker(prefix)
        prefix = re.sub(r'\s+', ' ', prefix).strip(' -—_|｜')
        prefix = re.split(r'\s+[✅#]', prefix, maxsplit=1)[0].strip()
        prefix = prefix.rstrip('「“"\'….,，。；;')
        if len(prefix) >= 4:
            records.append({'title': prefix[:80], 'author_name': ''})
        return records

    @classmethod
    def _target_note_share_fallbacks(cls, config: Dict[str, Any]) -> Dict[str, Dict[str, str]]:
        sources: List[str] = []
        for value in (
            config.get('target_notes_text'),
            config.get('target_note_text'),
            config.get('target_note_urls_text'),
        ):
            if str(value or '').strip():
                sources.append(str(value))
        for item in cls._normalize_text_list(config.get('target_note_urls')):
            if item:
                sources.append(item)

        fallbacks: Dict[str, Dict[str, str]] = {}
        for source in sources:
            urls = ContentReferenceService.extract_xhs_urls(source)
            if not urls:
                continue
            metadata_items = cls._extract_share_note_metadata(source)
            metadata = metadata_items[0] if metadata_items else {}
            if not metadata:
                continue
            for url in urls:
                for key in (url, cls._strip_url_query(url)):
                    if key:
                        fallbacks.setdefault(key, metadata)
        return fallbacks

    @staticmethod
    def _target_spec_urls(spec: Dict[str, Any]) -> List[str]:
        urls: List[str] = []
        for key in ('source_url', 'note_url', 'url'):
            value = str(spec.get(key) or '').strip()
            if value and value not in urls:
                urls.append(value)
        return urls

    @classmethod
    def _collect_incoming_target_specs(cls, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        specs: List[Dict[str, Any]] = []
        seen_keys: set[tuple[str, str, str, str]] = set()

        def add_spec(raw: Any) -> None:
            if not isinstance(raw, dict):
                return
            spec = dict(raw)
            urls = cls._target_spec_urls(spec)
            key = (
                urls[0] if urls else '',
                str(spec.get('note_id') or spec.get('source_note_id') or '').strip(),
                str(spec.get('author_name') or '').strip(),
                str(spec.get('title') or spec.get('display_label') or '').strip(),
            )
            if key in seen_keys:
                return
            seen_keys.add(key)
            specs.append(spec)

        for item in config.get('target_note_specs') or []:
            add_spec(item)
        for task in config.get('search_tasks') or []:
            if not isinstance(task, dict):
                continue
            for item in task.get('target_note_specs') or []:
                add_spec(item)
        return specs

    @classmethod
    def _target_material_key_from_url(cls, value: Any) -> str:
        stripped = cls._strip_url_query(value).split('#', 1)[0]
        if not stripped:
            return ''
        match = re.search(r'/item/([^/?#]+)', stripped, flags=re.IGNORECASE)
        if match:
            return f"note:{match.group(1).strip()}"
        return f"url:{stripped}"

    @classmethod
    def _target_material_keys_for_spec(cls, raw: Any) -> List[str]:
        if not isinstance(raw, dict):
            return []
        note_id = str(raw.get('note_id') or raw.get('source_note_id') or '').strip()
        if note_id:
            return [f"note:{note_id}"]
        for url in cls._target_spec_urls(raw):
            url_key = cls._target_material_key_from_url(url)
            if url_key:
                return [url_key]
        title = str(raw.get('title') or raw.get('display_label') or '').strip()
        author = str(raw.get('author_name') or '').strip()
        if not author:
            users = cls._normalize_target_users(raw.get('target_users') or raw.get('author_id'))
            author = users[0] if users else ''
        if not title:
            titles = cls._normalize_note_title_keywords(raw.get('note_title_keywords'))
            title = titles[0] if titles else ''
        fallback = '|'.join(item for item in (author, title) if item)
        return [f"hint:{fallback}"] if fallback else []

    @classmethod
    def _target_material_keys(cls, config: Dict[str, Any]) -> List[str]:
        keys: List[str] = []

        def add_key(value: str) -> None:
            if value and value not in keys:
                keys.append(value)

        def add_spec(raw: Any) -> None:
            for key in cls._target_material_keys_for_spec(raw):
                add_key(key)

        for spec in cls._collect_incoming_target_specs(config):
            add_spec(spec)
        for note in config.get('target_notes') or []:
            add_spec(note)
        for url in cls._normalize_target_note_urls(config):
            add_key(cls._target_material_key_from_url(url))
        return sorted(keys)

    @classmethod
    def _target_material_signature(cls, config: Dict[str, Any]) -> str:
        keys = cls._target_material_keys(config)
        return json.dumps(keys, ensure_ascii=False, separators=(',', ':')) if keys else ''

    @classmethod
    def _completed_target_material_keys_from_progress(cls, payload: Any) -> set[str]:
        """提取真实已完成或正常未找到的素材。

        动作未确认、运行失败和未尝试的笔记必须保留给同一账号续跑。
        """
        completed_keys: set[str] = set()
        retryable_statuses = {
            'partial',
            'partial_action_failed',
            'action_failed',
            'runtime_failed',
            'pending',
            'not_attempted',
            'skipped',
        }
        normal_not_found_statuses = {
            'not_found',
            'unfound',
            'normal_not_found',
            'not_found_after_all_searches',
        }
        completed_statuses = {'completed', 'processed', 'success', 'succeeded'}

        def add_spec(
            raw_spec: Any,
            *,
            parent_exhausted: bool = False,
            parent_runtime_failed: bool = False,
        ) -> None:
            if not isinstance(raw_spec, dict):
                return
            status = str(raw_spec.get('status') or '').strip().lower()
            if status in retryable_statuses:
                return
            try:
                processed_count = int(raw_spec.get('processed_count') or 0)
            except Exception:
                processed_count = 0
            is_completed = (
                processed_count > 0
                or raw_spec.get('completed') is True
                or status in completed_statuses
            )
            is_normal_not_found = status in normal_not_found_statuses or (
                not status
                and processed_count <= 0
                and parent_exhausted
                and not parent_runtime_failed
            )
            if is_completed or is_normal_not_found:
                completed_keys.update(cls._target_material_keys_for_spec(raw_spec))

        def walk(node: Any) -> None:
            if isinstance(node, list):
                for item in node:
                    walk(item)
                return
            if not isinstance(node, dict):
                return
            progress = node.get('search_task_progress')
            if isinstance(progress, list):
                for task in progress:
                    if not isinstance(task, dict):
                        continue
                    for spec in task.get('target_note_specs') or []:
                        add_spec(
                            spec,
                            parent_exhausted=bool(task.get('exhausted')),
                            parent_runtime_failed=bool(task.get('runtime_failed')),
                        )
            package_summary = node.get('target_note_package_summary')
            if isinstance(package_summary, dict):
                for field in ('found_target_note_specs', 'completed_target_note_specs'):
                    for spec in package_summary.get(field) or []:
                        if isinstance(spec, dict):
                            add_spec({**spec, 'status': 'completed'})
                for spec in package_summary.get('unfound_target_note_specs') or []:
                    if isinstance(spec, dict):
                        add_spec({**spec, 'status': 'not_found_after_all_searches'})
            for value in node.values():
                if isinstance(value, (dict, list)):
                    walk(value)

        walk(cls._parse_payload(payload))
        return completed_keys

    async def _load_completed_target_material_keys_from_progress(
        self,
        *,
        batch_id: str,
        account_id: int,
    ) -> set[str]:
        result = await self.db.execute(
            text(
                """
                SELECT tpl.payload
                FROM task_progress tp
                JOIN task_progress_logs tpl ON tpl.task_progress_id = tp.id
                WHERE tp.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND tp.account_id = :account_id
                  AND tpl.payload IS NOT NULL
                ORDER BY tpl.created_at DESC, tpl.id DESC
                """
            ),
            {'batch_id': str(batch_id), 'account_id': int(account_id)},
        )
        keys: set[str] = set()
        for row in result.fetchall():
            mapping = getattr(row, '_mapping', None)
            payload = mapping.get('payload') if mapping is not None else (row[-1] if row else None)
            keys.update(self._completed_target_material_keys_from_progress(payload))
        return keys

    async def _find_repeated_target_material_runs(
        self,
        account_ids: List[int],
        config: Dict[str, Any],
    ) -> Dict[int, Dict[str, Any]]:
        wanted: Dict[int, set[str]] = {}
        for account_id in self._coerce_account_ids(account_ids):
            keys = set(
                self._target_material_keys(
                    self._resolve_account_specific_config(config, account_id)
                )
            )
            if keys:
                wanted[account_id] = keys
        if not wanted:
            return {}

        result = await self.db.execute(
            text(
                """
                SELECT batch_id, status, created_at, config
                FROM batch_tasks
                WHERE task_type = 'nurture'
                  AND config IS NOT NULL
                ORDER BY id DESC
                """
            )
        )
        repeated: Dict[int, Dict[str, Any]] = {}
        progress_key_cache: Dict[tuple[str, int], set[str]] = {}

        async def progress_keys_for(raw_batch_id: Any, account_id: int) -> set[str]:
            cache_key = (str(raw_batch_id or ''), int(account_id))
            if cache_key not in progress_key_cache:
                progress_key_cache[cache_key] = (
                    await self._load_completed_target_material_keys_from_progress(
                        batch_id=cache_key[0],
                        account_id=cache_key[1],
                    )
                )
            return progress_key_cache[cache_key]

        for row in result.fetchall():
            mapping = getattr(row, '_mapping', None)
            batch_id = mapping.get('batch_id') if mapping is not None else row[0]
            status = mapping.get('status') if mapping is not None else row[1]
            created_at = mapping.get('created_at') if mapping is not None else row[2]
            raw_config = mapping.get('config') if mapping is not None else row[3]
            normalized_status = str(status or '').strip().lower()
            stored_config = self._parse_payload(raw_config)
            stored_account_ids = set(self._coerce_account_ids(stored_config.get('account_ids')))
            if not stored_account_ids:
                continue
            for account_id, wanted_keys in wanted.items():
                if account_id not in stored_account_ids:
                    continue
                stored_keys = set(
                    self._target_material_keys(
                        self._resolve_account_specific_config(stored_config, account_id)
                    )
                )
                overlap = stored_keys.intersection(wanted_keys)
                if not overlap:
                    continue

                if normalized_status == 'completed':
                    excluded_keys = overlap
                elif normalized_status in {'completed_with_failures', 'failed', 'cancelled', 'stopped'}:
                    excluded_keys = overlap.intersection(
                        await progress_keys_for(batch_id, account_id)
                    )
                elif normalized_status in {'pending', 'running', 'processing', 'paused'}:
                    excluded_keys = overlap
                else:
                    excluded_keys = set()
                if not excluded_keys:
                    continue
                entry = repeated.setdefault(
                    account_id,
                    {
                        'account_id': account_id,
                        'batch_id': str(batch_id or ''),
                        'status': str(status or ''),
                        'created_at': self._serialize_datetime(created_at),
                        'material_keys': [],
                    },
                )
                entry['material_keys'] = sorted(
                    set(entry.get('material_keys') or []).union(excluded_keys)
                )
                entry['material_key_count'] = len(entry['material_keys'])
            if repeated and all(
                wanted_keys.issubset(
                    set((repeated.get(account_id) or {}).get('material_keys') or [])
                )
                for account_id, wanted_keys in wanted.items()
            ):
                break
        return repeated

    async def _filter_repeated_target_material_accounts(
        self,
        selected_targets: List[Dict[str, Any]],
        config: Dict[str, Any],
    ) -> tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        repeated = await self._find_repeated_target_material_runs(
            [int(item.get('account_id') or 0) for item in selected_targets],
            config,
        )
        if not repeated:
            return selected_targets, []

        kept: List[Dict[str, Any]] = []
        skipped: List[Dict[str, Any]] = []
        for target in selected_targets:
            account_id = int(target.get('account_id') or 0)
            previous = repeated.get(account_id)
            if not previous:
                kept.append(target)
                continue
            excluded_keys = sorted(set(previous.get('material_keys') or []))
            wanted_keys = set(
                self._target_material_keys(
                    self._resolve_account_specific_config(config, account_id)
                )
            )
            if wanted_keys and wanted_keys.issubset(excluded_keys):
                skipped.append(
                    {
                        **previous,
                        'account_name': target.get('account_name'),
                        'slot_index': target.get('slot_index'),
                    }
                )
                continue
            kept.append({**target, '_repeated_target_material_keys': excluded_keys})
        if not kept:
            skipped_text = '；'.join(
                f"{item.get('account_name') or item.get('account_id')}(上次批次 {item.get('batch_id') or '-'})"
                for item in skipped[:6]
            )
            raise RuntimeError(f'所选账号都已跑过同一组目标素材：{skipped_text}；请换未跑过这些素材的账号')
        return kept, skipped

    @classmethod
    def _target_spec_duplicates_hydrated(
        cls,
        raw_spec: Dict[str, Any],
        hydrated_specs: List[Dict[str, Any]],
    ) -> bool:
        if not isinstance(raw_spec, dict) or not hydrated_specs:
            return False
        raw_urls = {str(item).strip() for item in cls._target_spec_urls(raw_spec) if str(item).strip()}
        raw_note_id = str(raw_spec.get('note_id') or raw_spec.get('source_note_id') or '').strip()
        raw_users = set(cls._normalize_target_users(raw_spec.get('target_users') or raw_spec.get('author_name') or raw_spec.get('author_id'), note_id=raw_note_id))
        raw_titles = set(cls._normalize_note_title_keywords(raw_spec.get('note_title_keywords') or raw_spec.get('title'), note_id=raw_note_id))
        for spec in hydrated_specs:
            spec_urls = {str(item).strip() for item in cls._target_spec_urls(spec) if str(item).strip()}
            spec_note_id = str(spec.get('note_id') or spec.get('source_note_id') or '').strip()
            if raw_urls and spec_urls and raw_urls.intersection(spec_urls):
                return True
            if raw_note_id and spec_note_id and raw_note_id == spec_note_id:
                return True
            spec_users = set(cls._normalize_target_users(spec.get('target_users'), note_id=spec_note_id))
            spec_titles = set(cls._normalize_note_title_keywords(spec.get('note_title_keywords'), note_id=spec_note_id))
            if raw_users and spec_users and raw_users.issubset(spec_users):
                if not raw_titles or raw_titles.issubset(spec_titles) or raw_titles.intersection(spec_titles):
                    return True
        return False

    @classmethod
    def _sanitize_target_note_spec(cls, raw_spec: Dict[str, Any], *, keyword: Any = None) -> Dict[str, Any]:
        spec = dict(raw_spec or {})
        spec_note_id = str(spec.get('note_id') or spec.get('source_note_id') or '').strip()
        spec_users = cls._normalize_target_users(spec.get('target_users') or spec.get('users'), note_id=spec_note_id)
        spec_titles = cls._normalize_note_title_keywords(
            spec.get('note_title_keywords') or spec.get('titles'),
            note_id=spec_note_id,
        )
        # `display_label` is presentation-only (for example "任务包 1 · 笔记 1").
        # Only an extracted/provided title may become a search fallback.
        spec_title = str(spec.get('title') or '').strip()
        if not spec_users and not spec_titles and spec_title:
            title_hint = cls._title_search_hint(spec_title)
            if title_hint and not cls._is_placeholder_target_title(title_hint, spec_note_id):
                spec_titles = [title_hint]
        spec['keyword'] = str(spec.get('keyword') or keyword or '').strip()
        spec['target_users'] = spec_users
        spec['note_title_keywords'] = spec_titles
        cover_image_url = str(spec.get('cover_image_url') or '').strip()
        image_urls = [
            str(item or '').strip()
            for item in (spec.get('image_urls') or [])
            if str(item or '').strip()
        ]
        if cover_image_url:
            spec['cover_image_url'] = cover_image_url
        if image_urls:
            spec['image_urls'] = list(dict.fromkeys(image_urls))
        if spec.get('comment_pool') is not None:
            comments = cls._filter_comments_for_note_content(spec, spec.get('comment_pool'))
            if comments:
                spec['comment_pool'] = comments
            else:
                spec.pop('comment_pool', None)
        return spec

    @classmethod
    def _incoming_spec_has_note_detail(cls, spec: Dict[str, Any]) -> bool:
        if not isinstance(spec, dict):
            return False
        note_id = str(spec.get('note_id') or spec.get('source_note_id') or '').strip()
        title = str(spec.get('title') or '').strip()
        if cls._is_placeholder_target_title(title, note_id):
            title = ''
        body_text = str(spec.get('body_text') or spec.get('content') or spec.get('desc') or '').strip()
        if cls._is_placeholder_note_body(body_text):
            body_text = ''
        author_name = str(spec.get('author_name') or '').strip()
        author_id = str(spec.get('author_id') or '').strip()
        cover_image_url = str(spec.get('cover_image_url') or '').strip()
        image_urls = [str(item or '').strip() for item in (spec.get('image_urls') or []) if str(item or '').strip()]
        return bool(note_id and title and (author_name or author_id or body_text or cover_image_url or image_urls))

    @classmethod
    def _payload_from_incoming_target_spec(cls, url: str, spec: Dict[str, Any]) -> Dict[str, Any]:
        note_id = str(spec.get('note_id') or spec.get('source_note_id') or ContentReferenceService._guess_note_id(url) or '').strip()
        source_url = str(spec.get('source_url') or spec.get('note_url') or spec.get('url') or url).strip()
        title = str(spec.get('title') or '').strip()
        if cls._is_placeholder_target_title(title, note_id):
            title = ''
        body_text = str(spec.get('body_text') or spec.get('content') or spec.get('desc') or '').strip()
        if cls._is_placeholder_note_body(body_text):
            body_text = ''
        return {
            'source_url': source_url or url,
            'source_note_id': note_id,
            'author_name': str(spec.get('author_name') or '').strip(),
            'author_id': str(spec.get('author_id') or '').strip(),
            'title': title,
            'body_text': body_text,
            'cover_image_url': str(spec.get('cover_image_url') or '').strip(),
            'image_urls': [
                str(item or '').strip()
                for item in (spec.get('image_urls') or [])
                if str(item or '').strip()
            ],
            'tags': spec.get('tags') or [],
            'source_meta': spec.get('source_meta') or {'source': 'provided_target_note_spec'},
            'fetch_status': str(spec.get('fetch_status') or 'provided').strip() or 'provided',
            'fetch_error': spec.get('fetch_error'),
        }

    @staticmethod
    def _title_search_hint(value: Any) -> str:
        title = re.sub(r'\s+', ' ', str(value or '').strip())
        if not title:
            return ''
        pieces = [
            item.strip()
            for item in re.split(r'[|｜丨·•:：;；,，。.!！？?⁉❗❓✅、/（）()\[\]【】{}<>《》“”"\'‘’\s]+', title)
            if item and item.strip()
        ]
        meaningful = [item for item in pieces if len(item) >= 5]
        if meaningful:
            return meaningful[0][:18]
        return title[:18]

    @classmethod
    async def _hydrate_target_note_config(cls, config: Dict[str, Any]) -> Dict[str, Any]:
        target_urls = cls._normalize_target_note_urls(config)
        if not target_urls:
            return config

        normalized = deepcopy(config)
        normalized['target_note_urls'] = target_urls
        explicit_search_keywords: List[str] = []
        for task in normalized.get('search_tasks') or []:
            if not isinstance(task, dict):
                continue
            keyword = cls._strip_leading_sequence_marker(task.get('keyword'))
            if keyword and keyword not in explicit_search_keywords:
                explicit_search_keywords.append(keyword)
        for parsed in cls._parse_search_task_text(
            normalized.get('search_task_text') or normalized.get('search_tasks_text') or normalized.get('search_plan_text')
        ):
            keyword = cls._strip_leading_sequence_marker(parsed.get('keyword'))
            if keyword and keyword not in explicit_search_keywords:
                explicit_search_keywords.append(keyword)
        root_keyword = cls._strip_leading_sequence_marker(normalized.get('keyword'))
        if root_keyword and root_keyword not in explicit_search_keywords:
            explicit_search_keywords.append(root_keyword)
        primary_search_keyword = explicit_search_keywords[0] if explicit_search_keywords else ''
        hydrated_notes: List[Dict[str, Any]] = []
        incoming_specs = cls._collect_incoming_target_specs(normalized)
        incoming_specs_by_url: Dict[str, Dict[str, Any]] = {}
        incoming_specs_by_note_id: Dict[str, Dict[str, Any]] = {}
        for item in incoming_specs:
            for spec_url in cls._target_spec_urls(item):
                incoming_specs_by_url.setdefault(spec_url, item)
                stripped_url = cls._strip_url_query(spec_url)
                if stripped_url:
                    incoming_specs_by_url.setdefault(stripped_url, item)
            spec_note_id = str(item.get('note_id') or item.get('source_note_id') or '').strip()
            if spec_note_id:
                incoming_specs_by_note_id.setdefault(spec_note_id, item)
        target_specs: List[Dict[str, Any]] = []
        share_fallbacks_by_url = cls._target_note_share_fallbacks(normalized)
        comment_mode = str(normalized.get('comment_generation_mode') or 'ai_from_note').strip().lower()
        comment_style = str(normalized.get('comment_style') or 'natural').strip() or 'natural'
        generated_comment_pool: List[str] = []

        for index, url in enumerate(target_urls, start=1):
            incoming_seed_spec = (
                incoming_specs_by_url.get(url)
                or incoming_specs_by_url.get(cls._strip_url_query(url))
                or {}
            )
            if cls._incoming_spec_has_note_detail(incoming_seed_spec):
                payload = cls._payload_from_incoming_target_spec(url, incoming_seed_spec)
            else:
                payload = await ContentReferenceService.load_reference_payload(url)
            fetch_status = str(payload.get('fetch_status') or '').strip().lower()
            note_id = str(payload.get('source_note_id') or ContentReferenceService._guess_note_id(url) or '').strip()
            payload_url = str(payload.get('source_url') or '').strip()
            incoming_spec = (
                incoming_specs_by_url.get(url)
                or incoming_specs_by_url.get(cls._strip_url_query(url))
                or (incoming_specs_by_url.get(payload_url) if payload_url else None)
                or (incoming_specs_by_url.get(cls._strip_url_query(payload_url)) if payload_url else None)
                or (incoming_specs_by_note_id.get(note_id) if note_id else None)
                or {}
            )
            share_fallback = (
                share_fallbacks_by_url.get(url)
                or share_fallbacks_by_url.get(cls._strip_url_query(url))
                or (share_fallbacks_by_url.get(payload_url) if payload_url else None)
                or (share_fallbacks_by_url.get(cls._strip_url_query(payload_url)) if payload_url else None)
                or {}
            )
            payload_title = str(payload.get('title') or '').strip()
            if cls._is_placeholder_target_title(payload_title, note_id):
                payload_title = ''
            incoming_title = str(incoming_spec.get('title') or '').strip()
            if cls._is_placeholder_target_title(incoming_title, note_id):
                incoming_title = ''
            share_title = str(share_fallback.get('title') or '').strip()
            if cls._is_placeholder_target_title(share_title, note_id):
                share_title = ''
            title = str(payload_title or incoming_title or share_title).strip()
            author_name = str(
                payload.get('author_name')
                or incoming_spec.get('author_name')
                or share_fallback.get('author_name')
                or ''
            ).strip()
            author_id = str(payload.get('author_id') or incoming_spec.get('author_id') or '').strip()
            payload_body_text = str(payload.get('body_text') or '').strip()
            if cls._is_placeholder_note_body(payload_body_text):
                payload_body_text = ''
            incoming_body_text = str(incoming_spec.get('body_text') or incoming_spec.get('content') or incoming_spec.get('desc') or '').strip()
            if cls._is_placeholder_note_body(incoming_body_text):
                incoming_body_text = ''
            body_text = str(payload_body_text or incoming_body_text).strip()
            payload_image_urls = [
                str(item or '').strip()
                for item in (payload.get('image_urls') or [])
                if str(item or '').strip()
            ]
            incoming_image_urls = [
                str(item or '').strip()
                for item in (incoming_spec.get('image_urls') or [])
                if str(item or '').strip()
            ]
            cover_image_url = str(payload.get('cover_image_url') or incoming_spec.get('cover_image_url') or '').strip()
            image_urls = list(dict.fromkeys([item for item in [cover_image_url, *payload_image_urls, *incoming_image_urls] if item]))
            if not cover_image_url and image_urls:
                cover_image_url = image_urls[0]
            comment_payload = {
                'source_url': payload_url or url,
                'source_note_id': note_id,
                'title': title,
                'author_name': author_name,
                'author_id': author_id,
                'body_text': body_text,
                'tags': payload.get('tags') or incoming_spec.get('tags') or [],
                'source_meta': payload.get('source_meta') or incoming_spec.get('source_meta') or {},
                'avoid_comments': generated_comment_pool,
            }
            title_hint = cls._title_search_hint(title)
            if cls._is_placeholder_target_title(title_hint or title, note_id):
                title_hint = ''
            incoming_titles = cls._normalize_note_title_keywords(incoming_spec.get('note_title_keywords'), note_id=note_id)
            incoming_users = cls._normalize_target_users(incoming_spec.get('target_users'), note_id=note_id)
            if fetch_status == 'placeholder' and incoming_titles:
                title_hint = incoming_titles[0]
            if cls._is_placeholder_target_title(title_hint, note_id):
                title_hint = ''
            search_keyword_candidates = [
                cls._strip_leading_sequence_marker(incoming_spec.get('keyword')),
                primary_search_keyword,
            ]
            search_keyword = next((item for item in search_keyword_candidates if item), '')
            spec = {
                'keyword': search_keyword,
                'source_url': payload.get('source_url') or url,
                'note_url': payload.get('source_url') or url,
                'note_id': note_id,
                'title': title,
                'body_text': body_text,
                'author_name': author_name,
                'author_id': author_id,
                'target_users': incoming_users or cls._normalize_target_users([author_name, author_id], note_id=note_id),
                'note_title_keywords': [item for item in [title_hint] if item],
                'display_label': title or f'目标笔记 {index}',
                'fetch_status': payload.get('fetch_status') or 'unknown',
                'fetch_error': payload.get('fetch_error'),
                'cover_image_url': cover_image_url,
                'image_urls': image_urls,
            }
            incoming_comments = cls._filter_comments_for_note_content(
                spec,
                incoming_spec.get('comment_pool') or incoming_spec.get('comments') or incoming_spec.get('ai_comments') or [],
            )
            if incoming_comments:
                spec['comment_pool'] = incoming_comments
                generated_comment_pool.extend([item for item in incoming_comments if item not in generated_comment_pool])
            can_generate_comment = bool(title or body_text) and not (
                cls._is_placeholder_target_title(title, note_id)
                or cls._is_placeholder_note_body(body_text)
            )
            if comment_mode == 'ai_from_note' and can_generate_comment and not spec.get('comment_pool'):
                comment_result = await ContentAIService.generate_note_comments(
                    comment_payload,
                    style=comment_style,
                    count=5,
                )
                comments = [
                    str(item or '').strip()
                    for item in (comment_result.get('comments') or [])
                    if str(item or '').strip() and not cls._is_placeholder_comment_text(item)
                ]
                comments = cls._filter_comments_for_note_content(spec, comments)
                if comments:
                    spec['comment_pool'] = comments
                    generated_comment_pool.extend(comments)
                    spec['comment_generation'] = {
                        'mode': comment_mode,
                        'style': comment_style,
                        'provider_status': comment_result.get('provider_status'),
                        'source': comment_result.get('source'),
                    }
            target_specs.append(spec)
            hydrated_notes.append(
                {
                    'url': payload.get('source_url') or url,
                    'note_id': note_id,
                    'title': title,
                    'body_text': body_text,
                    'author_name': author_name,
                    'author_id': author_id,
                    'fetch_status': payload.get('fetch_status') or 'unknown',
                    'fetch_error': payload.get('fetch_error'),
                    'cover_image_url': cover_image_url,
                    'image_urls': image_urls,
                    'comment_pool_size': len(spec.get('comment_pool') or []),
                }
            )

        normalized['target_note_specs'] = target_specs
        normalized['target_notes'] = hydrated_notes
        if generated_comment_pool and comment_mode == 'ai_from_note':
            existing_comments = cls._normalize_comment_pool(normalized)
            normalized['comment_pool'] = list(dict.fromkeys([*existing_comments, *generated_comment_pool]))
            if normalized.get('max_comments') in (None, '', 0):
                normalized['max_comments'] = min(max(len(generated_comment_pool), 1), 20)

        raw_search_tasks = [
            item
            for item in (normalized.get('search_tasks') or [])
            if isinstance(item, dict) and str(item.get('keyword') or '').strip()
        ]
        preserve_individual_tasks = bool(normalized.get('preserve_search_tasks')) and not bool(
            normalized.get('merge_same_keyword_targets', True)
        )
        if preserve_individual_tasks and any(item.get('target_note_specs') for item in raw_search_tasks):
            hydrated_by_url: Dict[str, List[Dict[str, Any]]] = {}
            hydrated_by_note_id: Dict[str, List[Dict[str, Any]]] = {}
            for spec in target_specs:
                spec_note_id = str(spec.get('note_id') or spec.get('source_note_id') or '').strip()
                if spec_note_id:
                    hydrated_by_note_id.setdefault(spec_note_id, []).append(spec)
                for spec_url in cls._target_spec_urls(spec):
                    if spec_url:
                        hydrated_by_url.setdefault(spec_url, []).append(spec)
                    stripped_url = cls._strip_url_query(spec_url)
                    if stripped_url:
                        hydrated_by_url.setdefault(stripped_url, []).append(spec)

            used_hydrated_ids: set[int] = set()

            def find_hydrated_spec(raw_spec: Dict[str, Any]) -> Optional[Dict[str, Any]]:
                candidates: List[Dict[str, Any]] = []
                raw_note_id = str(raw_spec.get('note_id') or raw_spec.get('source_note_id') or '').strip()
                if raw_note_id:
                    candidates.extend(hydrated_by_note_id.get(raw_note_id) or [])
                for raw_url in cls._target_spec_urls(raw_spec):
                    candidates.extend(hydrated_by_url.get(raw_url) or [])
                    stripped_raw_url = cls._strip_url_query(raw_url)
                    if stripped_raw_url:
                        candidates.extend(hydrated_by_url.get(stripped_raw_url) or [])
                for candidate in candidates:
                    if id(candidate) not in used_hydrated_ids:
                        return candidate
                for candidate in target_specs:
                    if id(candidate) in used_hydrated_ids:
                        continue
                    if cls._target_spec_duplicates_hydrated(raw_spec, [candidate]):
                        return candidate
                return None

            preserved_tasks: List[Dict[str, Any]] = []
            for item in raw_search_tasks:
                task = dict(item)
                keyword = cls._strip_leading_sequence_marker(task.get('keyword'))
                task_specs: List[Dict[str, Any]] = []
                for raw_spec in task.get('target_note_specs') or []:
                    if not isinstance(raw_spec, dict):
                        continue
                    hydrated_spec = find_hydrated_spec(raw_spec)
                    if hydrated_spec is not None:
                        used_hydrated_ids.add(id(hydrated_spec))
                        spec = dict(hydrated_spec)
                    else:
                        spec = dict(raw_spec)
                    if keyword:
                        spec['keyword'] = keyword
                    task_specs.append(cls._sanitize_target_note_spec(spec, keyword=keyword))
                task['target_note_specs'] = task_specs
                preserved_tasks.append(task)

            task_by_keyword = {
                cls._strip_leading_sequence_marker(item.get('keyword')): item
                for item in preserved_tasks
                if cls._strip_leading_sequence_marker(item.get('keyword'))
            }
            for spec in target_specs:
                if id(spec) in used_hydrated_ids:
                    continue
                keyword = cls._strip_leading_sequence_marker(spec.get('keyword'))
                if keyword and keyword in task_by_keyword:
                    spec_copy = dict(spec)
                    spec_copy['keyword'] = keyword
                    task_by_keyword[keyword].setdefault('target_note_specs', []).append(
                        cls._sanitize_target_note_spec(spec_copy, keyword=keyword)
                    )
                    continue
                if keyword:
                    preserved_tasks.append(
                        {
                            'keyword': keyword,
                            'target_users': spec.get('target_users') or [],
                            'note_title_keywords': spec.get('note_title_keywords') or [],
                            'target_note_specs': [spec],
                        }
                    )
            normalized['search_tasks'] = preserved_tasks
        else:
            existing_tasks: List[Dict[str, Any]] = []
            for item in raw_search_tasks:
                task = dict(item)
                task['target_note_specs'] = [
                    cls._sanitize_target_note_spec(raw_spec, keyword=task.get('keyword'))
                    for raw_spec in (task.get('target_note_specs') or [])
                    if isinstance(raw_spec, dict)
                    and not cls._target_spec_duplicates_hydrated(raw_spec, target_specs)
                ]
                existing_tasks.append(task)
            for spec in target_specs:
                keyword = str(spec.get('keyword') or '').strip()
                if not keyword:
                    continue
                existing_tasks.append(
                    {
                        'keyword': keyword,
                        'target_users': spec.get('target_users') or [],
                        'note_title_keywords': spec.get('note_title_keywords') or [],
                        'target_note_specs': [spec],
                    }
                )
            normalized['search_tasks'] = existing_tasks
        if not str(normalized.get('search_task_text') or '').strip():
            normalized['search_task_text'] = ''
        return normalized

    @classmethod
    async def _hydrate_config_with_overrides(cls, config: Dict[str, Any]) -> Dict[str, Any]:
        normalized = await cls._hydrate_target_note_config(config)
        overrides: List[Dict[str, Any]] = []
        for item in normalized.get('overrides') or []:
            if not isinstance(item, dict):
                continue
            override_payload = dict(item)
            nurture_payload = override_payload.get('nurture')
            if isinstance(nurture_payload, dict):
                override_payload['nurture'] = await cls._hydrate_target_note_config(dict(nurture_payload))
            else:
                override_payload = await cls._hydrate_target_note_config(override_payload)
            overrides.append(override_payload)
        if overrides:
            normalized['overrides'] = overrides
        return normalized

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
        target_note_specs: Any = None,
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
                'target_note_specs': [],
            },
        )
        for user in cls._normalize_target_users(target_users):
            if user not in task['target_users']:
                task['target_users'].append(user)
        for item in cls._normalize_note_title_keywords(note_title_keywords):
            if item not in task['note_title_keywords']:
                task['note_title_keywords'].append(item)
        for raw_spec in target_note_specs or []:
            if not isinstance(raw_spec, dict):
                continue
            spec_payload = cls._sanitize_target_note_spec(raw_spec, keyword=keyword_text)
            spec_note_id = str(spec_payload.get('note_id') or spec_payload.get('source_note_id') or '').strip()
            spec_users = list(spec_payload.get('target_users') or [])
            spec_titles = list(spec_payload.get('note_title_keywords') or [])
            spec_url = str(raw_spec.get('source_url') or raw_spec.get('note_url') or raw_spec.get('url') or '').strip()
            for user in spec_users:
                if user not in task['target_users']:
                    task['target_users'].append(user)
            for title in spec_titles:
                if title not in task['note_title_keywords']:
                    task['note_title_keywords'].append(title)
            spec_key = (
                keyword_text,
                tuple(spec_users),
                tuple(spec_titles),
                spec_url,
                spec_note_id,
            )
            existing_keys = {
                (
                    item.get('keyword') or keyword_text,
                    tuple(item.get('target_users') or []),
                    tuple(item.get('note_title_keywords') or []),
                    str(item.get('source_url') or item.get('note_url') or '').strip(),
                    str(item.get('note_id') or item.get('source_note_id') or '').strip(),
                )
                for item in task['target_note_specs']
            }
            if spec_key not in existing_keys:
                spec_payload.update(
                    {
                        'keyword': str(raw_spec.get('keyword') or keyword_text).strip() or keyword_text,
                        'target_users': spec_users,
                        'note_title_keywords': spec_titles,
                    }
                )
                task['target_note_specs'].append(spec_payload)

    @staticmethod
    def _split_author_title_pair(value: str) -> tuple[str, str] | None:
        line = str(value or '').strip()
        if not line:
            return None
        match = re.match(r'^([^:：]{1,40})[:：](.{2,})$', line)
        if not match:
            return None
        author = BatchNurtureService._strip_leading_sequence_marker(match.group(1))
        title = str(match.group(2) or '').strip()
        if not author or not title:
            return None
        return author, title

    @staticmethod
    def _extract_inline_search_keyword(value: str) -> tuple[str, str] | None:
        line = str(value or '').strip()
        if not line:
            return None
        match = re.search(
            r'(?:搜索词|关键词|关键字)\s*(?:是|为|=|:|：)\s*([^\s,，;；。|｜丨:：]+)',
            line,
            flags=re.IGNORECASE,
        )
        if not match:
            return None
        keyword = BatchNurtureService._strip_leading_sequence_marker(match.group(1))
        if not keyword:
            return None
        remainder = line[match.end():].strip()
        marker = re.search(r'(?:以下是笔记|笔记如下|目标笔记|笔记列表)\s*', remainder)
        if marker:
            remainder = remainder[marker.end():].strip()
        else:
            remainder = re.sub(r'^[\s,，。;；、:：-]+', '', remainder)
        return keyword, remainder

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

            inline_keyword = cls._extract_inline_search_keyword(line)
            if inline_keyword:
                current_keyword, inline_remainder = inline_keyword
                cls._merge_search_task_bucket(bucket, keyword=current_keyword)
                author_title_pair = cls._split_author_title_pair(inline_remainder)
                if author_title_pair:
                    author, title = author_title_pair
                    cls._merge_search_task_bucket(
                        bucket,
                        keyword=current_keyword,
                        target_users=author,
                        note_title_keywords=title,
                        target_note_specs=[
                            {
                                'target_users': [author],
                                'note_title_keywords': [title],
                            }
                        ],
                    )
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
                author_title_pair = cls._split_author_title_pair(line)
                if author_title_pair:
                    author, title = author_title_pair
                    cls._merge_search_task_bucket(
                        bucket,
                        keyword=current_keyword,
                        target_users=author,
                        note_title_keywords=title,
                        target_note_specs=[
                            {
                                'target_users': [author],
                                'note_title_keywords': [title],
                            }
                        ],
                    )
                else:
                    cls._merge_search_task_bucket(bucket, keyword=current_keyword, target_users=line)
                continue

            segments = [segment.strip() for segment in re.split(r'[|｜丨]+', line) if segment and str(segment).strip()]
            if len(segments) >= 2:
                current_keyword = segments[0]
                author_title_pair = cls._split_author_title_pair(segments[1])
                target_users = author_title_pair[0] if author_title_pair else segments[1]
                note_titles = author_title_pair[1] if author_title_pair else ('，'.join(segments[2:]) if len(segments) > 2 else None)
                target_specs = (
                    [
                        {
                            'target_users': [author_title_pair[0]],
                            'note_title_keywords': [author_title_pair[1]],
                        }
                    ]
                    if author_title_pair
                    else None
                )
                cls._merge_search_task_bucket(
                    bucket,
                    keyword=current_keyword,
                    target_users=target_users,
                    note_title_keywords=note_titles,
                    target_note_specs=target_specs,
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
    def _is_default_xhs_nickname(cls, value: Any) -> bool:
        text = cls._clean_profile_field(value)
        if not text:
            return False
        return bool(re.fullmatch(r'小红薯[0-9A-Za-z]{6,}', text) or re.fullmatch(r'小红书用户[0-9A-Za-z]{4,}', text))

    @classmethod
    def _profile_repair_allowed(cls, *, expected_xhs_user_id: Any, observed_xhs_user_id: Any) -> bool:
        expected = cls._clean_profile_field(expected_xhs_user_id)
        observed = cls._clean_profile_field(observed_xhs_user_id)
        if not expected:
            return bool(observed)
        return bool(observed and observed == expected)

    async def _repair_default_profile_after_nurture(
        self,
        *,
        batch_id: str,
        account_id: int,
        device_id: Any,
        target: Dict[str, Any],
        runtime_target: Dict[str, Any],
        nurture_result: Dict[str, Any],
    ) -> Dict[str, Any]:
        final_profile = dict(nurture_result.get('final_profile') or {})
        observed_nickname = self._clean_profile_field(final_profile.get('nickname'))
        if not self._is_default_xhs_nickname(observed_nickname):
            return {}
        if not self._profile_repair_allowed(
            expected_xhs_user_id=target.get('xhs_user_id'),
            observed_xhs_user_id=final_profile.get('xhs_user_id'),
        ):
            return {
                'skipped': True,
                'reason': 'xhs_user_id_mismatch_or_missing',
                'observed_xhs_user_id': self._clean_profile_field(final_profile.get('xhs_user_id')),
                'expected_xhs_user_id': self._clean_profile_field(target.get('xhs_user_id')),
            }

        host_ip = self._clean_profile_field(runtime_target.get('host_ip'))
        adb_port = self._coerce_int(runtime_target.get('adb_port'), 0, minimum=0)
        if not host_ip or adb_port <= 0:
            return {'skipped': True, 'reason': 'missing_runtime'}

        await self._append_task_log(
            batch_id=batch_id,
            account_id=account_id,
            device_id=device_id,
            stage='profile_audit',
            status='running',
            progress=88,
            message=f'检测到默认昵称 {observed_nickname or "-"}，准备自动改名和头像',
            payload={'final_profile': final_profile},
        )

        artifact_dir = PROJECT_ROOT / 'run-logs' / 'post-register-nurture' / 'profile-repair' / f'{batch_id}_{account_id}'
        try:
            from app.services.xhs_persona_service import XHSPersonaService

            try:
                persona = await asyncio.to_thread(
                    XHSPersonaService.generate_one_asset,
                    artifact_dir,
                    gender='female',
                    age_range='25-28',
                    keyword_text='生活日常,家居,苏州,美食,通勤,周末',
                    allow_remote_fetch=False,
                )
            except Exception:
                persona = await asyncio.to_thread(
                    XHSPersonaService.generate_one_asset,
                    artifact_dir,
                    gender='female',
                    age_range='25-28',
                    keyword_text='生活日常,家居,苏州,美食,通勤,周末',
                    allow_history_reuse=True,
                    allow_remote_fetch=False,
                )
            nickname = self._clean_profile_field(persona.get('nickname'))
            avatar_path = Path(str(persona.get('avatar_path') or '')).expanduser().resolve()
            if not nickname or not avatar_path.exists():
                raise RuntimeError('人设资料生成不完整')

            if str(PROJECT_ROOT) not in sys.path:
                sys.path.insert(0, str(PROJECT_ROOT))
            from xiaohongshu_update_profile import run as update_profile_run

            update_result = await asyncio.to_thread(
                update_profile_run,
                cloud_ip=host_ip,
                adb_port=str(adb_port),
                nickname=nickname,
                avatar_path=avatar_path,
                remote_album_dir='/sdcard/DCIM/CodexProfile',
                skip_avatar=False,
                skip_nickname=False,
                avatar_retry_attempts=2,
                full_retry_attempts=1,
                avatar_artifact_path=str(avatar_path),
            )
            if not bool(update_result.get('success')):
                raise RuntimeError(str(update_result.get('error') or '默认资料修复失败'))

            repaired_profile = (
                dict(update_result.get('persisted_profile') or {})
                or dict(update_result.get('final_profile') or {})
                or dict(update_result.get('updated_profile') or {})
            )
            if repaired_profile:
                nurture_result['final_profile'] = repaired_profile

            avatar_url = AccountManager._local_asset_to_public_url(str(avatar_path))
            async with AsyncSessionLocal() as db:
                account = await db.get(Account, account_id)
                if account is not None:
                    account.nickname = nickname
                    account.display_name = nickname
                    account.avatar_local_path = str(avatar_path)
                    account.avatar_url = avatar_url
                    account.profile_synced_at = datetime.utcnow()
                    account.profile_source = 'nurture_profile_repair'
                    account.last_profile_source_at = datetime.utcnow()
                    await db.commit()

            repair_payload = {
                'success': True,
                'old_nickname': observed_nickname,
                'new_nickname': nickname,
                'avatar_path': str(avatar_path),
                'avatar_url': avatar_url,
                'update_profile_run': update_result,
            }
            nurture_result['profile_repair'] = repair_payload
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='profile_audit',
                status='success',
                progress=90,
                message=f'默认昵称已改为 {nickname}',
                payload=repair_payload,
            )
            return repair_payload
        except Exception as exc:  # noqa: BLE001
            repair_payload = {
                'success': False,
                'old_nickname': observed_nickname,
                'error': self._describe_exception(exc),
            }
            nurture_result['profile_repair'] = repair_payload
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='profile_audit',
                status='warning',
                progress=90,
                message=f"默认昵称自动修复失败：{repair_payload['error']}",
                payload=repair_payload,
            )
            return repair_payload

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
        profile_collect_failed = bool(collect_warning) and not any(
            (observed_nickname, observed_xhs_user_id, avatar_desc)
        )
        has_avatar_reference = bool(
            cls._clean_profile_field(account_snapshot.get('avatar_url'))
            or cls._clean_profile_field(account_snapshot.get('avatar_local_path'))
        )

        issues: List[str] = []
        warnings: List[str] = []

        if nickname_candidates:
            if not observed_nickname:
                nickname_status = 'not_collected' if profile_collect_failed else 'missing'
                if not profile_collect_failed:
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
                nickname_status = 'not_collected' if profile_collect_failed else 'missing'
                if not profile_collect_failed:
                    warnings.append('账号未配置昵称基准，且本次未采集到昵称')

        if expected_xhs_user_id:
            if not observed_xhs_user_id:
                xhs_user_id_status = 'not_collected' if profile_collect_failed else 'missing'
                if not profile_collect_failed:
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
            avatar_status = 'not_collected' if profile_collect_failed else 'not_detected'
            if not profile_collect_failed:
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
    def _passes_probability(cls, value: Any, *, default_percent: int = 100) -> bool:
        percent = cls._coerce_int(value, default_percent, minimum=0)
        percent = max(0, min(100, percent))
        if percent >= 100:
            return True
        if percent <= 0:
            return False
        return random.random() < (float(percent) / 100.0)

    @classmethod
    def _apply_interaction_randomization(cls, config: Dict[str, Any]) -> Dict[str, Any]:
        effective = deepcopy(config or {})
        if not bool(effective.get('interaction_randomized', False)):
            return effective
        has_target_note_specs = bool(cls._collect_incoming_target_specs(effective))
        defaults = {
            'like_probability_percent': 82,
            'collect_probability_percent': 36,
            'follow_probability_percent': 18,
            'comment_probability_percent': 45,
        }
        like_probability = effective.get('like_probability_percent')
        collect_probability = effective.get('collect_probability_percent')
        follow_probability = effective.get('follow_probability_percent')
        comment_probability = effective.get('comment_probability_percent')
        if not has_target_note_specs:
            effective['like'] = bool(effective.get('like', True)) and cls._passes_probability(
                like_probability,
                default_percent=defaults['like_probability_percent'],
            )
            effective['collect'] = bool(effective.get('collect', True)) and cls._passes_probability(
                collect_probability,
                default_percent=defaults['collect_probability_percent'],
            )
        effective['follow_author'] = bool(effective.get('follow_author', True)) and cls._passes_probability(
            follow_probability,
            default_percent=defaults['follow_probability_percent'],
        )
        if not has_target_note_specs and not cls._passes_probability(
            comment_probability,
            default_percent=defaults['comment_probability_percent'],
        ):
            effective['comment_pool'] = []
            effective['max_comments'] = 0
        effective.setdefault('interaction_probability_defaults', defaults)
        return effective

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

        if not (target.get('device_id') or target.get('current_device_id')):
            warnings.append('未识别本地设备绑定，运行时将依赖云机快照')

        return warnings

    def _collect_target_blockers(self, target: Dict[str, Any], config: Optional[Dict[str, Any]] = None) -> List[str]:
        blockers: List[str] = []
        fallback_regions = self._normalize_text_list((config or {}).get('fallback_target_region'))
        if not str(target.get('proxy_region') or '').strip() and not fallback_regions:
            blockers.append('缺少历史省份且未配置兜底省份')
        if bool(target.get('restore_required')) and not str(target.get('backup_archive_path') or '').strip():
            blockers.append('未找到可恢复号档')
        if (
            bool(target.get('restore_required'))
            and self._coerce_int(target.get('reference_proxy_order_id') or target.get('order_id'), 0, minimum=0) <= 0
        ):
            blockers.append('缺少原代理订单，无法按原订单换新 IP')
        if bool(target.get('restore_required')):
            return blockers
        cloud_name = str(target.get('cloud_name') or target.get('current_cloud_name') or '').strip()
        order_id = target.get('order_id') or target.get('canghai_order_id')
        if not cloud_name:
            blockers.append('未找到可恢复号档')
        elif order_id in (None, ''):
            blockers.append('当前云机未绑定可用代理订单')
        return blockers

    async def _load_published_account_map(self, account_ids: set[int]) -> Dict[int, Dict[str, Any]]:
        normalized_ids = sorted({int(item) for item in account_ids if int(item or 0) > 0})
        if not normalized_ids:
            return {}
        params = {f'account_id_{index}': account_id for index, account_id in enumerate(normalized_ids)}
        placeholders = ', '.join(f':account_id_{index}' for index in range(len(normalized_ids)))
        result = await self.db.execute(
            text(
                f"""
                SELECT account_id,
                       COUNT(*) AS publish_count,
                       MAX(published_at) AS latest_published_at,
                       MAX(note_link) AS latest_note_link
                FROM note_publish_dispatches
                WHERE account_id IN ({placeholders})
                  AND (
                    LOWER(COALESCE(status, '')) IN ('published', 'success', 'completed')
                    OR published_at IS NOT NULL
                    OR COALESCE(note_link, '') <> ''
                  )
                GROUP BY account_id
                """
            ),
            params,
        )
        return {
            int(row[0]): {
                'publish_count': int(row[1] or 0),
                'latest_published_at': str(row[2] or '').strip(),
                'latest_note_link': str(row[3] or '').strip(),
            }
            for row in result.fetchall()
            if int(row[0] or 0) > 0
        }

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

    @staticmethod
    def _empty_account_proxy_history() -> Dict[str, Any]:
        return {
            'current_ip': '',
            'proxy_region': '',
            'proxy_city': '',
            'ip_history': [],
            'entries': [],
            'order_id': None,
        }

    async def _load_account_proxy_history(self, account_id: int, device_id: Optional[int]) -> Dict[str, Any]:
        history_map = await self._load_account_proxy_history_map({int(account_id): device_id})
        return history_map.get(int(account_id)) or self._empty_account_proxy_history()

    async def _load_account_proxy_history_map(self, account_device_map: Dict[int, Optional[int]]) -> Dict[int, Dict[str, Any]]:
        normalized_devices: Dict[int, Optional[int]] = {}
        for raw_account_id, raw_device_id in (account_device_map or {}).items():
            try:
                account_id = int(raw_account_id)
            except Exception:
                continue
            if account_id <= 0:
                continue
            try:
                device_id = int(raw_device_id) if raw_device_id not in (None, '') else None
            except Exception:
                device_id = None
            normalized_devices[account_id] = device_id
        if not normalized_devices:
            return {}

        history_by_account = {
            account_id: self._empty_account_proxy_history()
            for account_id in normalized_devices
        }

        def add_history_entry(
            history: Dict[str, Any],
            ip_history: List[str],
            *,
            ip: str,
            region: str = '',
            city: str = '',
            order_id: Optional[int] = None,
            source: str = '',
        ) -> None:
            ip_value = str(ip or '').strip()
            if not ip_value or self._is_private_like_ip(ip_value):
                return
            history_entries = history.setdefault('entries', [])
            for entry in history_entries:
                if str(entry.get('ip') or '').strip() == ip_value:
                    if region and not entry.get('proxy_region'):
                        entry['proxy_region'] = region
                    if city and not entry.get('proxy_city'):
                        entry['proxy_city'] = city
                    if order_id and not entry.get('order_id'):
                        entry['order_id'] = order_id
                    return
            history_entries.append(
                {
                    'ip': ip_value,
                    'proxy_region': str(region or '').strip(),
                    'proxy_city': self._normalize_proxy_city(city or ''),
                    'order_id': order_id,
                    'source': str(source or '').strip(),
                }
            )
            if ip_value not in ip_history:
                ip_history.append(ip_value)

        params = {f'account_id_{index}': account_id for index, account_id in enumerate(sorted(normalized_devices))}
        placeholders = ', '.join(f':account_id_{index}' for index in range(len(params)))
        observation_result = await self.db.execute(
            text(
                f"""
                SELECT account_id, source, observed_ip, proxy_region, payload_json
                FROM account_profile_observations AS observations
                WHERE observations.account_id IN ({placeholders})
                  AND observations.id IN (
                      SELECT recent.id
                      FROM account_profile_observations AS recent
                      WHERE recent.account_id = observations.account_id
                      ORDER BY recent.observed_at DESC, recent.id DESC
                      LIMIT 24
                  )
                ORDER BY observations.account_id, observations.observed_at DESC, observations.id DESC
                """
            ),
            params,
        )
        for account_id, source, observed_ip, proxy_region, payload_json in observation_result.fetchall():
            try:
                account_id = int(account_id)
            except Exception:
                continue
            history = history_by_account.setdefault(account_id, self._empty_account_proxy_history())
            ip_history = history.setdefault('ip_history', [])
            source_value = str(source or '').strip().lower()
            ip_value = str(observed_ip or '').strip()
            region_value = str(proxy_region or '').strip()
            payload = self._parse_payload(payload_json)
            proxy_payload = payload.get('selected_proxy') or payload.get('proxy') or {}
            if not isinstance(proxy_payload, dict):
                proxy_payload = {}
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
            if not history.get('proxy_region') and candidate_region:
                history['proxy_region'] = candidate_region
            if not history.get('proxy_city') and candidate_city and payload_match_scope != 'region':
                history['proxy_city'] = candidate_city
            candidate_order_id = None
            try:
                raw_order_id = proxy_payload.get('order_id') or payload.get('order_id')
                candidate_order_id = int(raw_order_id) if raw_order_id not in (None, '') else None
            except Exception:
                candidate_order_id = None
            for candidate_ip in public_ip_candidates:
                if not history.get('current_ip'):
                    history['current_ip'] = candidate_ip
                add_history_entry(
                    history,
                    ip_history,
                    ip=candidate_ip,
                    region=candidate_region,
                    city=candidate_city if payload_match_scope != 'region' else '',
                    order_id=candidate_order_id if candidate_order_id and candidate_order_id > 0 else None,
                    source=source_value,
                )
            if history.get('order_id') is None and candidate_order_id and candidate_order_id > 0:
                history['order_id'] = candidate_order_id

        fallback_device_ids = sorted(
            {
                int(device_id)
                for account_id, device_id in normalized_devices.items()
                if device_id and not str((history_by_account.get(account_id) or {}).get('proxy_region') or '').strip()
            }
        )
        if fallback_device_ids:
            device_params = {f'device_id_{index}': device_id for index, device_id in enumerate(fallback_device_ids)}
            device_placeholders = ', '.join(f':device_id_{index}' for index in range(len(device_params)))
            device_result = await self.db.execute(
                text(
                    f"""
                    SELECT id, proxy_region, proxy_ip
                    FROM devices
                    WHERE id IN ({device_placeholders})
                    """
                ),
                device_params,
            )
            device_rows = {
                int(row[0]): {
                    'proxy_region': str(row[1] or '').strip(),
                    'proxy_ip': str(row[2] or '').strip(),
                }
                for row in device_result.fetchall()
                if row[0] is not None
            }
            for account_id, device_id in normalized_devices.items():
                if not device_id:
                    continue
                history = history_by_account.setdefault(account_id, self._empty_account_proxy_history())
                if history.get('proxy_region'):
                    continue
                row = device_rows.get(int(device_id))
                if not row:
                    continue
                latest_region = str(row.get('proxy_region') or '').strip()
                if latest_region:
                    history['proxy_region'] = latest_region
                device_proxy_ip = str(row.get('proxy_ip') or '').strip()
                if device_proxy_ip and not self._is_private_like_ip(device_proxy_ip):
                    ip_history = history.setdefault('ip_history', [])
                    if not history.get('current_ip'):
                        history['current_ip'] = device_proxy_ip
                    add_history_entry(
                        history,
                        ip_history,
                        ip=device_proxy_ip,
                        region=latest_region,
                        city='',
                        order_id=history.get('order_id'),
                        source='device_proxy',
                    )
        return history_by_account

    @staticmethod
    def _build_batch_summary(config: Dict[str, Any], jobs: List[Dict[str, Any]]) -> str:
        slot_values = sorted({int(job.get('slot_index') or 0) for job in jobs if job.get('slot_index') is not None})
        restore_count = sum(1 for job in jobs if bool(job.get('restore_required')))
        region_values = []
        for job in jobs:
            region_text = str(job.get('scheduled_region') or job.get('proxy_region') or '').strip()
            if region_text and region_text not in region_values:
                region_values.append(region_text)
        provider_label = BatchNurtureService._proxy_provider_label(config.get('proxy_provider'))
        target_note_count = len(BatchNurtureService._normalize_target_note_urls(config))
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
            follow_text = '关注' if bool(config.get('follow_author', True)) else '不关注'
            comment_mode = str(config.get('comment_generation_mode') or '').strip().lower()
            raw_max_comments = config.get('max_comments')
            try:
                max_comments = int(raw_max_comments) if raw_max_comments is not None else None
            except (TypeError, ValueError):
                max_comments = None
            if comment_mode == 'off' or (max_comments is not None and max_comments <= 0):
                comment_text = '不评论'
            elif comment_mode == 'ai_from_note':
                comment_text = 'AI评论'
            else:
                comment_text = '评论' if BatchNurtureService._normalize_comment_pool(config) else '不评论'
            interaction_text = f'{like_text}/{collect_text}/{follow_text}/{comment_text}'
        task_summary_text = (
            '主页信息流'
            if home_feed_mode
            else (f'目标笔记 {target_note_count} 条' if target_note_count else f'搜索任务 {task_count} 组 / 指定博主 {target_user_count or "-"} 个')
        )
        slot_text = ','.join(str(item) for item in slot_values) if slot_values else '启动时分配空闲坑位'
        restore_text = f' · 恢复号档 {restore_count} 个' if restore_count else ''
        return (
            f"养号 {len(jobs)} 个账号{restore_text} · 槽位 {slot_text} · "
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
            'local_xhs_app_backup': 180,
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
        requested_concurrency = max(1, cls._coerce_int(config.get('concurrent'), 1, minimum=1))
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
                1 if bool(item.get('restore_required')) else 0,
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
                'restore_required': bool(target.get('restore_required')),
                'backup_archive_path': str(target.get('backup_archive_path') or '').strip(),
                'backup_archive_name': str(target.get('backup_archive_name') or '').strip(),
                'current_ip': str(target.get('current_ip') or '').strip(),
                'reference_proxy_ip': str(target.get('reference_proxy_ip') or '').strip(),
                'reference_proxy_source': str(target.get('reference_proxy_source') or '').strip(),
                'reference_proxy_region': str(target.get('reference_proxy_region') or '').strip(),
                'reference_proxy_city': str(target.get('reference_proxy_city') or '').strip(),
                'reference_proxy_order_id': target.get('reference_proxy_order_id'),
                'force_new_proxy_ip': bool(target.get('force_new_proxy_ip')),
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
                'restore_account_count': sum(1 for item in (wave.get('items') or []) if bool(item.get('restore_required'))),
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
                    'reference_proxy_ip': planned.get('reference_proxy_ip') or target.get('reference_proxy_ip'),
                    'reference_proxy_source': planned.get('reference_proxy_source') or target.get('reference_proxy_source'),
                    'reference_proxy_region': planned.get('reference_proxy_region') or target.get('reference_proxy_region'),
                    'reference_proxy_city': planned.get('reference_proxy_city') or target.get('reference_proxy_city'),
                    'reference_proxy_order_id': planned.get('reference_proxy_order_id') or target.get('reference_proxy_order_id'),
                    'force_new_proxy_ip': bool(planned.get('force_new_proxy_ip') or target.get('force_new_proxy_ip')),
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
                            BatchNurtureService._normalize_target_users(raw.get('target_users') or raw.get('target_user'))
                        ),
                        note_title_keywords=tuple(
                            BatchNurtureService._normalize_note_title_keywords(raw.get('note_title_keywords'))
                        ),
                        target_note_specs=tuple(
                            BatchNurtureService._sanitize_target_note_spec(item, keyword=keyword)
                            for item in (raw.get('target_note_specs') or ())
                            if isinstance(item, dict)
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
                target_note_specs=raw.get('target_note_specs'),
            )
        for raw_spec in config.get('target_note_specs') or []:
            if not isinstance(raw_spec, dict):
                continue
            spec_note_id = raw_spec.get('note_id') or raw_spec.get('source_note_id')
            explicit_keyword = (
                raw_spec.get('keyword')
                or config.get('keyword')
            )
            keyword = BatchNurtureService._strip_leading_sequence_marker(explicit_keyword)
            if not keyword:
                continue
            BatchNurtureService._merge_search_task_bucket(
                merged_bucket,
                keyword=keyword,
                target_users=BatchNurtureService._normalize_target_users(
                    raw_spec.get('target_users') or raw_spec.get('author_name') or raw_spec.get('author_id'),
                    note_id=spec_note_id,
                ),
                note_title_keywords=BatchNurtureService._normalize_note_title_keywords(
                    raw_spec.get('note_title_keywords') or raw_spec.get('title'),
                    note_id=spec_note_id,
                ),
                target_note_specs=[raw_spec],
            )
        for parsed in BatchNurtureService._parse_search_task_text(
            config.get('search_task_text') or config.get('search_tasks_text') or config.get('search_plan_text')
        ):
            BatchNurtureService._merge_search_task_bucket(
                merged_bucket,
                keyword=parsed.get('keyword'),
                target_users=parsed.get('target_users'),
                note_title_keywords=parsed.get('note_title_keywords'),
                target_note_specs=parsed.get('target_note_specs'),
            )
        tasks: List[XHSNurtureSearchTask] = [
            XHSNurtureSearchTask(
                keyword=task.get('keyword') or '',
                target_users=tuple(task.get('target_users') or []),
                note_title_keywords=tuple(task.get('note_title_keywords') or []),
                target_note_specs=tuple(task.get('target_note_specs') or ()),
            )
            for task in merged_bucket.values()
            if task.get('keyword')
        ]
        if tasks:
            return tasks

        keyword = BatchNurtureService._strip_leading_sequence_marker(config.get('keyword'))
        target_users = BatchNurtureService._normalize_target_users(config.get('target_users') or config.get('target_user'))
        note_title_keywords = BatchNurtureService._normalize_note_title_keywords(config.get('note_title_keywords'))
        if keyword:
            tasks.append(
                XHSNurtureSearchTask(
                    keyword=keyword,
                    target_users=tuple(target_users),
                    note_title_keywords=tuple(note_title_keywords),
                    target_note_specs=tuple(
                        {
                            'keyword': keyword,
                            'target_users': [user],
                            'note_title_keywords': list(note_title_keywords),
                        }
                        for user in target_users
                    ) if target_users and note_title_keywords else (),
                )
            )
        return tasks

    @classmethod
    def _build_nurture_options(cls, config: Dict[str, Any]) -> XHSNurtureOptions:
        config = cls._apply_interaction_randomization(config)
        search_tasks = cls._merge_search_tasks(config)
        browse_entry_mode = cls._normalize_browse_entry_mode(config.get('browse_entry_mode'))
        home_feed_mode = bool(config.get('browse_only', False)) and browse_entry_mode == 'home_feed'
        has_target_note_specs = bool(cls._collect_incoming_target_specs(config))
        force_target_note_interactions = has_target_note_specs and not home_feed_mode and not bool(config.get('browse_only', False))
        random_search_keywords = cls._normalize_random_search_keywords(config)
        if not search_tasks and random_search_keywords and not home_feed_mode and not has_target_note_specs:
            search_tasks = [
                XHSNurtureSearchTask(
                    keyword=keyword,
                    target_users=(),
                    note_title_keywords=(),
                )
                for keyword in random_search_keywords
            ]
        if not search_tasks and has_target_note_specs and not home_feed_mode:
            raise RuntimeError('目标笔记必须配置主搜索词，不能从普通随机搜索词兜底')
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
        execution_strategy = str(config.get('execution_strategy') or 'single')
        target_completion_mode = execution_strategy == 'single' and not home_feed_mode
        duration_fallback = 180.0 if target_completion_mode else 18.0
        max_iterations_fallback = 9999 if target_completion_mode else 5
        min_dwell_seconds = cls._coerce_float(
            config.get('min_dwell_seconds'),
            5.0,
            minimum=4.0 if has_target_note_specs else 1.0,
        )
        max_dwell_seconds = max(
            min_dwell_seconds,
            cls._coerce_float(config.get('max_dwell_seconds'), 12.0, minimum=2.0),
        )
        return XHSNurtureOptions(
            keyword=first_task.keyword if first_task else '',
            target_users=tuple(first_task.target_users) if first_task else (),
            priority_blogger_whitelist=tuple(
                normalize_priority_blogger_whitelist(config.get('priority_blogger_whitelist'))
            ),
            search_tasks=tuple(search_tasks),
            random_search_keywords=tuple(random_search_keywords),
            execution_strategy=execution_strategy,
            targeted_task_limit=(
                cls._coerce_int(config.get('targeted_task_limit'), 0, minimum=0)
                if config.get('targeted_task_limit') not in (None, '')
                else None
            ),
            browse_entry_mode=browse_entry_mode,
            duration_minutes=cls._coerce_float(config.get('duration_minutes'), duration_fallback, minimum=1.0),
            search_task_time_slice_seconds=cls._coerce_float(config.get('search_task_time_slice_seconds'), 180.0, minimum=60.0),
            mixed_targeted_ratio=cls._coerce_ratio_from_percent(config.get('mixed_targeted_ratio_percent')),
            mixed_home_feed_ratio=cls._coerce_ratio_from_percent(config.get('mixed_home_feed_ratio_percent')),
            random_search_switch_probability=(
                cls._coerce_ratio_from_percent(
                    config.get('random_search_switch_probability_percent'),
                    default_percent=75.0,
                ) or 0.75
            ),
            target_notes_per_user=1 if has_target_note_specs else cls._coerce_int(config.get('target_notes_per_user'), 1, minimum=1),
            search_max_scrolls=cls._coerce_int(config.get('search_max_scrolls'), 18, minimum=3),
            search_scroll_speed_factor=cls._coerce_float(config.get('search_scroll_speed_factor'), 1.55, minimum=0.5),
            min_dwell_seconds=min_dwell_seconds,
            max_dwell_seconds=max_dwell_seconds,
            min_note_swipes=cls._coerce_int(config.get('min_note_swipes'), 1, minimum=0),
            max_note_swipes=cls._coerce_int(config.get('max_note_swipes'), 4, minimum=0),
            max_iterations=cls._coerce_int(config.get('max_iterations'), max_iterations_fallback, minimum=1),
            iteration_gap_seconds=cls._coerce_float(config.get('iteration_gap_seconds'), 8.0, minimum=1.0),
            max_consecutive_failures=cls._coerce_int(config.get('max_consecutive_failures'), 0, minimum=0),
            like=False if home_feed_mode else (True if force_target_note_interactions else bool(config.get('like', True))),
            collect=False if home_feed_mode else (True if force_target_note_interactions else bool(config.get('collect', True))),
            follow_author=False if home_feed_mode or bool(config.get('browse_only', False)) else bool(config.get('follow_author', True)),
            fast_action_confirm=bool(config.get('fast_action_confirm', True)),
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
            'target_note_specs': [],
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
            'follow_author': True,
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
                'follow_author',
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

        excluded_by_account = effective.get('account_excluded_target_material_keys')
        if isinstance(excluded_by_account, dict):
            raw_excluded_keys = (
                excluded_by_account.get(str(int(account_id)))
                or excluded_by_account.get(int(account_id))
                or []
            )
            excluded_keys = {
                str(item or '').strip()
                for item in raw_excluded_keys
                if str(item or '').strip()
            }
            if excluded_keys:
                effective = cls._exclude_target_material_keys(effective, excluded_keys)
        return effective

    @classmethod
    def _exclude_target_material_keys(
        cls,
        config: Dict[str, Any],
        excluded_keys: set[str],
    ) -> Dict[str, Any]:
        updated = deepcopy(config or {})

        def keep_spec(raw: Any) -> bool:
            return not set(cls._target_material_keys_for_spec(raw)).intersection(excluded_keys)

        if isinstance(updated.get('target_note_specs'), list):
            updated['target_note_specs'] = [
                spec for spec in updated['target_note_specs'] if keep_spec(spec)
            ]
        if isinstance(updated.get('target_notes'), list):
            updated['target_notes'] = [
                spec for spec in updated['target_notes'] if keep_spec(spec)
            ]
        if isinstance(updated.get('target_note_urls'), list):
            updated['target_note_urls'] = [
                url
                for url in updated['target_note_urls']
                if cls._target_material_key_from_url(url) not in excluded_keys
            ]
        if isinstance(updated.get('search_tasks'), list):
            filtered_tasks: List[Dict[str, Any]] = []
            for raw_task in updated['search_tasks']:
                if not isinstance(raw_task, dict):
                    filtered_tasks.append(raw_task)
                    continue
                task = deepcopy(raw_task)
                original_specs = task.get('target_note_specs')
                if isinstance(original_specs, list):
                    task['target_note_specs'] = [
                        spec for spec in original_specs if keep_spec(spec)
                    ]
                    if original_specs and not task['target_note_specs']:
                        continue
                filtered_tasks.append(task)
            updated['search_tasks'] = filtered_tasks
        return updated

    @classmethod
    def _reference_proxy_ip_for_account(cls, config: Dict[str, Any], account_id: int) -> str:
        for item in config.get('overrides') or []:
            if not isinstance(item, dict):
                continue
            try:
                override_account_id = int(item.get('account_id'))
            except Exception:
                continue
            if override_account_id != int(account_id):
                continue
            nurture_override = item.get('nurture') if isinstance(item.get('nurture'), dict) else {}
            reference_ip = str(
                item.get('reference_proxy_ip')
                or item.get('selected_proxy_ip')
                or item.get('preferred_proxy_ip')
                or nurture_override.get('reference_proxy_ip')
                or nurture_override.get('selected_proxy_ip')
                or nurture_override.get('preferred_proxy_ip')
                or ''
            ).strip()
            return reference_ip
        return str(
            config.get('reference_proxy_ip')
            or config.get('selected_proxy_ip')
            or config.get('preferred_proxy_ip')
            or ''
        ).strip()

    @classmethod
    def _reference_proxy_entry_for_selected_ip(
        cls,
        target: Dict[str, Any],
        selected_ip: str,
    ) -> Dict[str, Any]:
        selected = str(selected_ip or '').strip()
        if not selected:
            return {}
        for entry in target.get('ip_history_entries') or []:
            if not isinstance(entry, dict):
                continue
            if str(entry.get('ip') or '').strip() == selected:
                return dict(entry)
        current_ip = str(target.get('current_ip') or '').strip()
        if current_ip == selected:
            return {
                'ip': selected,
                'proxy_region': str(target.get('proxy_region') or '').strip(),
                'proxy_city': cls._normalize_proxy_city(target.get('proxy_city') or ''),
                'order_id': target.get('order_id'),
                'source': 'current_ip',
            }
        return {}

    @classmethod
    def _apply_account_proxy_overrides(
        cls,
        targets: List[Dict[str, Any]],
        config: Dict[str, Any],
    ) -> List[Dict[str, Any]]:
        if not targets or not isinstance(config, dict):
            return list(targets or [])
        updated_targets: List[Dict[str, Any]] = []
        for target in targets:
            updated = dict(target)
            reference_ip = cls._reference_proxy_ip_for_account(config, int(updated.get('account_id') or 0))
            override_payload: Dict[str, Any] = {}
            for item in config.get('overrides') or []:
                if not isinstance(item, dict):
                    continue
                try:
                    override_account_id = int(item.get('account_id'))
                except Exception:
                    continue
                if override_account_id == int(updated.get('account_id') or 0):
                    nurture_override = item.get('nurture') if isinstance(item.get('nurture'), dict) else {}
                    override_payload = {**nurture_override, **item}
                    break
            if reference_ip and not cls._is_private_like_ip(reference_ip):
                current_ip = str(updated.get('current_ip') or '').strip()
                history = cls._normalize_ip_history_list(updated.get('ip_history'))
                if reference_ip not in history and reference_ip != current_ip:
                    history.insert(0, reference_ip)
                updated['ip_history'] = [
                    item
                    for item in history
                    if item and not cls._is_private_like_ip(item)
                ]
                reference_entry = cls._reference_proxy_entry_for_selected_ip(updated, reference_ip)
                selected_region = str(reference_entry.get('proxy_region') or '').strip()
                selected_city = cls._normalize_proxy_city(reference_entry.get('proxy_city') or '')
                selected_order_id = cls._coerce_int(reference_entry.get('order_id'), 0, minimum=0)
                updated['reference_proxy_ip'] = reference_ip
                updated['reference_proxy_source'] = str(
                    reference_entry.get('source')
                    or updated.get('reference_proxy_source')
                    or 'ui_reference_registration_ip'
                ).strip()
                if bool(updated.get('restore_required')):
                    updated['force_new_proxy_ip'] = True
                elif reference_ip == current_ip:
                    # 页面默认回传当前 IP 只是为了确认账号线路，不代表请求换线。
                    # 在线原地养号必须保留当前会话和当前代理，除非请求明确强制换新。
                    updated['force_new_proxy_ip'] = bool(config.get('force_new_proxy_ip', False))
                else:
                    updated['force_new_proxy_ip'] = True
                if selected_region:
                    updated['proxy_region'] = selected_region
                    updated['reference_proxy_region'] = selected_region
                if selected_city:
                    updated['proxy_city'] = selected_city
                    updated['reference_proxy_city'] = selected_city
                if selected_order_id > 0:
                    if (
                        not bool(updated.get('restore_required'))
                        and not XHSSlotProxyBindingService.is_retired_benfu_order_id(selected_order_id)
                    ):
                        updated['order_id'] = selected_order_id
                    updated['reference_proxy_order_id'] = selected_order_id
            override_region = str(override_payload.get('reference_proxy_region') or '').strip()
            override_city = cls._normalize_proxy_city(override_payload.get('reference_proxy_city') or '')
            if override_region:
                updated['proxy_region'] = override_region
                updated['reference_proxy_region'] = override_region
            if override_city:
                updated['proxy_city'] = override_city
                updated['reference_proxy_city'] = override_city
            override_order_id = cls._coerce_int(
                override_payload.get('reference_proxy_order_id')
                or override_payload.get('proxy_order_id')
                or override_payload.get('order_id')
                or override_payload.get('benfuip_ipid'),
                0,
                minimum=0,
            )
            if override_order_id > 0:
                if (
                    not bool(updated.get('restore_required'))
                    and not XHSSlotProxyBindingService.is_retired_benfu_order_id(override_order_id)
                ):
                    updated['order_id'] = override_order_id
                updated['reference_proxy_order_id'] = override_order_id
                updated['reference_proxy_source'] = str(
                    override_payload.get('reference_proxy_source')
                    or updated.get('reference_proxy_source')
                    or 'account_proxy_override'
                ).strip()
                if override_payload.get('force_new_proxy_ip') is not False:
                    updated['force_new_proxy_ip'] = True
            updated_targets.append(updated)
        return updated_targets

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
        # 运行中的账号 worker 可能正在 asyncio.to_thread 里操作设备。
        # Task.cancel() 只会取消等待者，不会停止底层线程，反而会让数据库
        # 过早落 cancelled。这里只设置协作式停止标记，由每个 worker
        # 在搜索/笔记安全边界退出。exclude_current 保留仅为兼容旧调用。
        _ = exclude_current
        return any(not task.done() for task in active_tasks)

    @classmethod
    def _register_active_tasks(cls, batch_id: str, tasks: List[asyncio.Task]) -> None:
        cls._ACTIVE_BATCH_TASKS[str(batch_id)] = list(tasks)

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
    def schedule_batch_runner(cls, batch_id: str, config: Optional[Dict[str, Any]] = None) -> bool:
        normalized = str(batch_id or '').strip()
        if not normalized:
            return False
        existing = cls._ACTIVE_BATCH_RUNNERS.get(normalized)
        if existing is not None and not existing.done():
            return False
        # batch_id 是新批次唯一值。在 runner 发布前清理历史标记，但不能
        # 在账号 tasks 注册时再清理，否则会丢掉“runner 已启动、worker 未注册”
        # 窗口期内收到的取消请求。
        cls._CANCEL_REQUESTED_BATCHES.discard(normalized)

        async def _runner() -> None:
            try:
                await run_batch_nurture_task(normalized, dict(config or {}))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.exception('养号批次后台任务异常退出: batch_id={} error={}', normalized, exc)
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

    @classmethod
    def _is_usable_online_runtime(cls, runtime: Dict[str, Any]) -> bool:
        if not isinstance(runtime, dict) or not runtime:
            return False
        status = str(runtime.get('status') or '').strip().lower()
        is_running = bool(runtime.get('is_running')) or status in {'running', 'online'}
        is_current = bool(runtime.get('is_current'))
        has_identity = bool(runtime.get('cloud_name') and runtime.get('device_id'))
        has_connection = bool(
            runtime.get('host_ip')
            and (runtime.get('adb_port') or runtime.get('api_port') or runtime.get('device_port'))
        )
        return bool(is_current and is_running and has_identity and has_connection)

    async def _load_account_targets(
        self,
        account_ids: List[int],
        *,
        prefer_online_runtime: bool = False,
    ) -> List[Dict[str, Any]]:
        account_id_set = {int(item) for item in account_ids if item is not None}
        overview = await AccountOverviewService.get_overview(
            self.db,
            limit=max(len(account_id_set) * 5, 2000),
        )
        all_accounts = overview.get('accounts') or []
        account_map = {int(item['id']): item for item in all_accounts if item.get('id') is not None}
        missing_account_ids = account_id_set.difference(account_map)
        if missing_account_ids:
            hidden_overview = await AccountOverviewService.get_overview(
                self.db,
                limit=max(len(account_id_set) * 5, 2000),
                include_hidden_accounts=True,
            )
            for item in hidden_overview.get('accounts') or []:
                item_id = int(item.get('id') or 0)
                if item_id in missing_account_ids:
                    account_map[item_id] = item
        published_account_map = await self._load_published_account_map(account_id_set)
        backup_map = self._resolve_account_backup_map(account_map, account_id_set)
        online_runtime_map = (
            await self._load_account_runtime_preview_map(account_id_set)
            if prefer_online_runtime
            else {}
        )
        inventory_by_name = await self._load_host_cloud_inventory()
        offline_fallbacks = await self._load_offline_cloud_fallbacks(account_id_set, account_map)
        slot_indexes = sorted(
            {
                int(slot_index)
                for slot_index in (
                    (
                        (account_map.get(int(account_id)) or {}).get('current_slot_index')
                        or ((online_runtime_map.get(int(account_id)) or {}).get('slot_index'))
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
            notes_count = self._coerce_int(account.get('notes_count'), 0, minimum=0)
            published_info = published_account_map.get(int(account_id), {})
            backup_candidate = backup_map.get(int(account_id)) or {}
            fallback_runtime = offline_fallbacks.get(int(account_id)) or {}
            runtime_preview = list(account.get('runtime_history_preview') or [])
            online_runtime = online_runtime_map.get(int(account_id)) or {}
            use_online_runtime = self._is_usable_online_runtime(online_runtime)
            hidden_readonly_account = bool(account.get('is_auto_created')) and str(
                account.get('profile_source') or ''
            ).strip().lower() == 'readonly_sync'
            if hidden_readonly_account and not backup_candidate and not use_online_runtime:
                continue
            if use_online_runtime:
                runtime_preview = [online_runtime] + [
                    item
                    for item in runtime_preview
                    if str(item.get('cloud_name') or '').strip() != str(online_runtime.get('cloud_name') or '').strip()
                ]
            if not runtime_preview and fallback_runtime:
                runtime_preview = [
                    {
                        'slot_id': fallback_runtime.get('slot_id'),
                        'slot_index': fallback_runtime.get('slot_index'),
                        'local_index': fallback_runtime.get('local_index'),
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
                primary_runtime.get('slot_index')
                or account.get('current_slot_index')
                or fallback_runtime.get('slot_index')
            )
            local_index = (
                primary_runtime.get('local_index')
                or account.get('current_local_index')
                or fallback_runtime.get('local_index')
            )
            cloud_name = str(
                primary_runtime.get('cloud_name')
                or account.get('current_cloud_name')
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
                            'local_index': fallback_runtime.get('local_index'),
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
            if backup_candidate and not use_online_runtime:
                target = await self._build_restore_account_target(account, backup_candidate)
                if target:
                    targets.append(target)
                    continue
            if slot_index in (None, '') or not cloud_name:
                continue
            if inventory_by_name and not inventory_item:
                continue
            inventory_local_index = None
            if inventory_item:
                inventory_local_index = inventory_item.get('indexNum') or inventory_item.get('index_num')
            if inventory_local_index not in (None, ''):
                local_index = int(inventory_local_index)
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
            proxy_history_order_id = proxy_history.get('order_id')
            if XHSSlotProxyBindingService.is_retired_benfu_order_id(proxy_history_order_id):
                proxy_history_order_id = None
            order_id = (
                (int(slot_binding.get('order_id')) if slot_binding and slot_binding.get('order_id') not in (None, '') else None)
                or proxy_history_order_id
            )
            if order_id is None:
                continue
            current_ip = str(proxy_history.get('current_ip') or account.get('current_ip') or '').strip()
            if not current_ip:
                current_ip = str(fallback_runtime.get('device_proxy_ip') or '').strip()
            ip_history = [item for item in proxy_history.get('ip_history') or [] if item and item != current_ip]
            if not ip_history:
                ip_history = [
                    item for item in self._normalize_ip_history_list(account.get('ip_history'))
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
            fixed_slot_host_ip = str(
                (slot_binding or {}).get('host_ip')
                or (slot_binding or {}).get('device_ip')
                or ''
            ).strip()
            raw_host_ip = str(
                fixed_slot_host_ip
                or primary_runtime.get('host_ip')
                or account.get('current_host_ip')
                or fallback_runtime.get('host_ip')
                or self.settings.MYT_HOST_IP
                or ''
            ).strip()
            api_port = (
                primary_runtime.get('api_port')
                or primary_runtime.get('device_port')
                or account.get('current_device_port')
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
                    'local_index': int(local_index) if local_index not in (None, '') else int(slot_index),
                    'cloud_name': cloud_name,
                    'cloud_instance_id': primary_runtime.get('cloud_instance_id') or fallback_runtime.get('cloud_instance_id'),
                    'restore_required': False,
                    'backup_archive_path': '',
                    'backup_archive_name': '',
                    'backup_match_reason': '',
                    'backup_created_at': '',
                    'current_ip': current_ip,
                    'ip_history': ip_history,
                    'proxy_region': proxy_region,
                    'proxy_city': proxy_city,
                    'notes_count': notes_count,
                    'has_published_note': bool(published_info) or notes_count > 0,
                    'published_note_count': notes_count or int(published_info.get('publish_count') or 0),
                    'latest_published_at': published_info.get('latest_published_at') or '',
                    'latest_published_note_link': published_info.get('latest_note_link') or '',
                    'runtime_ip': str(
                        (inventory_item.get('ip') if inventory_item else None)
                        or account.get('current_runtime_ip')
                        or primary_runtime.get('runtime_ip')
                        or fallback_runtime.get('runtime_ip')
                        or ''
                    ).strip(),
                    'host_ip': fixed_slot_host_ip or self._resolve_target_host_ip(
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

    async def load_account_targets_preview(
        self,
        accounts: List[Dict[str, Any]],
        *,
        prefer_online_runtime: bool = True,
    ) -> List[Dict[str, Any]]:
        ordered_account_ids: List[int] = []
        account_map: Dict[int, Dict[str, Any]] = {}
        for item in accounts or []:
            if not isinstance(item, dict) or item.get('id') is None:
                continue
            try:
                account_id = int(item.get('id'))
            except Exception:
                continue
            if account_id <= 0 or account_id in account_map:
                continue
            account_map[account_id] = dict(item)
            ordered_account_ids.append(account_id)
        account_id_set = set(ordered_account_ids)
        if not account_id_set:
            return []

        published_account_map = await self._load_published_account_map(account_id_set)
        backup_map = await asyncio.to_thread(
            self._resolve_account_backup_map,
            account_map,
            account_id_set,
        )
        runtime_map = await self._load_account_runtime_preview_map(account_id_set)
        slot_indexes = sorted(
            {
                int(slot_index)
                for slot_index in (
                    (
                        (account_map.get(account_id) or {}).get('current_slot_index')
                        or ((runtime_map.get(account_id) or {}).get('slot_index'))
                    )
                    for account_id in ordered_account_ids
                )
                if slot_index not in (None, '')
            }
        )
        slot_binding_map = await XHSSlotProxyBindingService.resolve_slot_order_bindings(slot_indexes)
        proxy_device_map: Dict[int, Optional[int]] = {}
        for account_id in ordered_account_ids:
            account = account_map.get(account_id)
            if not account:
                continue
            runtime = runtime_map.get(account_id) or {}
            if backup_map.get(account_id) and not (
                prefer_online_runtime and self._is_usable_online_runtime(runtime)
            ):
                continue
            runtime_preview = list(account.get('runtime_history_preview') or [])
            if prefer_online_runtime and self._is_usable_online_runtime(runtime):
                runtime_preview = [runtime] + [
                    item
                    for item in runtime_preview
                    if str(item.get('cloud_name') or '').strip() != str(runtime.get('cloud_name') or '').strip()
                ]
            elif not runtime_preview and runtime:
                runtime_preview = [runtime]
            primary_runtime = runtime_preview[0] if runtime_preview else runtime
            proxy_device_map[account_id] = (
                account.get('current_device_id')
                or primary_runtime.get('device_id')
                or runtime.get('device_id')
                or account.get('device_id')
            )
        proxy_history_map = await self._load_account_proxy_history_map(proxy_device_map)

        targets: List[Dict[str, Any]] = []
        for account_id in ordered_account_ids:
            account = account_map.get(account_id)
            if not account:
                continue
            notes_count = self._coerce_int(account.get('notes_count'), 0, minimum=0)
            published_info = published_account_map.get(account_id, {})

            runtime = runtime_map.get(account_id) or {}
            backup_candidate = backup_map.get(account_id) or {}
            if backup_candidate and not (
                prefer_online_runtime and self._is_usable_online_runtime(runtime)
            ):
                target = self._build_restore_account_target_preview(account, backup_candidate, slot_binding_map)
                if target:
                    targets.append(target)
                    continue

            runtime_preview = list(account.get('runtime_history_preview') or [])
            if prefer_online_runtime and self._is_usable_online_runtime(runtime):
                runtime_preview = [runtime] + [
                    item
                    for item in runtime_preview
                    if str(item.get('cloud_name') or '').strip() != str(runtime.get('cloud_name') or '').strip()
                ]
            elif not runtime_preview and runtime:
                runtime_preview = [runtime]
            primary_runtime = runtime_preview[0] if runtime_preview else runtime
            slot_index = (
                primary_runtime.get('slot_index')
                or account.get('current_slot_index')
                or runtime.get('slot_index')
            )
            local_index = (
                primary_runtime.get('local_index')
                or account.get('current_local_index')
                or runtime.get('local_index')
                or slot_index
            )
            cloud_name = str(
                primary_runtime.get('cloud_name')
                or account.get('current_cloud_name')
                or runtime.get('cloud_name')
                or ''
            ).strip()
            fallback_device_id = (
                primary_runtime.get('device_id')
                or account.get('current_device_id')
                or runtime.get('device_id')
                or account.get('device_id')
            )
            proxy_history = proxy_history_map.get(account_id) or self._empty_account_proxy_history()
            slot_binding = slot_binding_map.get(int(slot_index)) if slot_index not in (None, '') else None
            proxy_history_order_id = proxy_history.get('order_id')
            if XHSSlotProxyBindingService.is_retired_benfu_order_id(proxy_history_order_id):
                proxy_history_order_id = None
            order_id = (
                (int(slot_binding.get('order_id')) if slot_binding and slot_binding.get('order_id') not in (None, '') else None)
                or proxy_history_order_id
            )
            current_ip = str(proxy_history.get('current_ip') or account.get('current_ip') or primary_runtime.get('proxy_ip') or '').strip()
            ip_history = [item for item in proxy_history.get('ip_history') or [] if item and item != current_ip]
            if not ip_history:
                ip_history = [
                    item for item in self._normalize_ip_history_list(account.get('ip_history'))
                    if item and item != current_ip and not self._is_private_like_ip(item)
                ]
            proxy_region = str(proxy_history.get('proxy_region') or account.get('proxy_region') or primary_runtime.get('proxy_region') or '').strip()
            proxy_city = self._normalize_proxy_city(proxy_history.get('proxy_city') or account.get('proxy_city') or '')
            fixed_slot_host_ip = str(
                (slot_binding or {}).get('host_ip')
                or (slot_binding or {}).get('device_ip')
                or ''
            ).strip()
            raw_host_ip = str(
                fixed_slot_host_ip
                or primary_runtime.get('host_ip')
                or account.get('current_host_ip')
                or runtime.get('host_ip')
                or self.settings.MYT_HOST_IP
                or ''
            ).strip()
            api_port = (
                primary_runtime.get('api_port')
                or primary_runtime.get('device_port')
                or account.get('current_device_port')
                or runtime.get('device_port')
                or runtime.get('api_port')
            )
            adb_port = primary_runtime.get('adb_port') or runtime.get('adb_port')
            targets.append(
                {
                    'account_id': account_id,
                    'account_name': self._display_account_name(account),
                    'nickname': str(account.get('nickname') or '').strip(),
                    'xhs_user_id': str(account.get('xhs_user_id') or '').strip(),
                    'phone': str(account.get('phone') or '').strip(),
                    'device_id': fallback_device_id,
                    'device_name': str(
                        account.get('current_device_name')
                        or account.get('bound_device_name')
                        or primary_runtime.get('device_name')
                        or runtime.get('device_name')
                        or ''
                    ).strip(),
                    'slot_index': int(slot_index) if slot_index not in (None, '') else None,
                    'local_index': int(local_index) if local_index not in (None, '') else None,
                    'cloud_name': cloud_name,
                    'cloud_instance_id': primary_runtime.get('cloud_instance_id') or runtime.get('cloud_instance_id') or account.get('current_cloud_instance_id'),
                    'restore_required': False,
                    'backup_archive_path': '',
                    'backup_archive_name': '',
                    'backup_match_reason': '',
                    'backup_created_at': '',
                    'current_ip': current_ip,
                    'ip_history': ip_history,
                    'proxy_region': proxy_region,
                    'proxy_city': proxy_city,
                    'notes_count': notes_count,
                    'has_published_note': bool(published_info) or notes_count > 0,
                    'published_note_count': notes_count or int(published_info.get('publish_count') or 0),
                    'latest_published_at': published_info.get('latest_published_at') or '',
                    'latest_published_note_link': published_info.get('latest_note_link') or '',
                    'runtime_ip': str(primary_runtime.get('runtime_ip') or runtime.get('runtime_ip') or '').strip(),
                    'host_ip': fixed_slot_host_ip or self._resolve_target_host_ip(
                        {
                            'host_ip': raw_host_ip,
                            'api_port': api_port,
                            'adb_port': adb_port,
                        },
                        preferred_port=api_port,
                    ),
                    'source_host_ip': raw_host_ip,
                    'api_port': api_port,
                    'adb_port': adb_port,
                    'order_id': int(order_id) if order_id not in (None, '') else None,
                    'runtime_history_preview': runtime_preview,
                    'target_source': primary_runtime.get('source') or runtime.get('source') or 'bootstrap_runtime_snapshot',
                }
            )
        return targets

    def _build_restore_account_target_preview(
        self,
        account: Dict[str, Any],
        backup_candidate: Dict[str, Any],
        slot_binding_map: Optional[Dict[int, Dict[str, Any]]] = None,
    ) -> Optional[Dict[str, Any]]:
        archive_path = str(backup_candidate.get('archive_path') or '').strip()
        if not archive_path:
            return None
        account_id = int(account['id'])
        current_ip = str(account.get('current_ip') or '').strip()
        ip_history = [
            item for item in self._normalize_ip_history_list(account.get('ip_history'))
            if item and item != current_ip and not self._is_private_like_ip(item)
        ]
        manifest = dict(backup_candidate.get('manifest') or {})
        host_profile = dict(manifest.get('myt_device_profile') or {})
        live_proxy = dict((manifest.get('live_proxy_profile') or {}).get('proxy') or {})
        profile_proxy = dict(host_profile.get('proxy') or {})
        source_proxy = live_proxy or profile_proxy
        reference_ip = ''
        for candidate in (
            source_proxy.get('public_ip'),
            source_proxy.get('remote_ip'),
            source_proxy.get('query'),
            source_proxy.get('ip'),
        ):
            if self._is_public_ip_literal(candidate):
                reference_ip = str(candidate or '').strip()
                break
        if reference_ip:
            if not current_ip:
                current_ip = reference_ip
            if reference_ip not in ip_history:
                ip_history.insert(0, reference_ip)
        proxy_region = str(account.get('proxy_region') or '').strip()
        proxy_city = ''
        if source_proxy and (not proxy_region or not proxy_city):
            with contextlib.suppress(Exception):
                labels = XHSAppBackupRestoreService._resolve_proxy_location_labels(source_proxy)
                proxy_region = proxy_region or str(labels.get('display_region_raw') or labels.get('display_region') or '').strip()
                proxy_city = self._normalize_proxy_city(labels.get('display_city_raw') or labels.get('display_city') or '')
        backup_reference: Dict[str, Any] = {}
        slot_index = self._coerce_int(host_profile.get('index_num'), 0, minimum=0)
        binding: Dict[str, Any] = dict((slot_binding_map or {}).get(slot_index) or {}) if slot_index > 0 else {}
        order_id = (
            self._coerce_proxy_order_id(source_proxy.get('order_id'))
            or self._coerce_proxy_order_id(source_proxy.get('id'))
            or self._coerce_proxy_order_id(source_proxy.get('username'))
            or self._coerce_proxy_order_id(source_proxy.get('user'))
            or self._coerce_proxy_order_id(source_proxy.get('s5User'))
            or self._coerce_proxy_order_id(binding.get('order_id'))
        )
        if not order_id:
            backup_reference = self._resolve_backup_proxy_reference(archive_path, manifest)
            order_id = self._coerce_proxy_order_id(backup_reference.get('reference_proxy_order_id'))
        if not reference_ip and backup_reference.get('reference_proxy_ip'):
            reference_ip = str(backup_reference.get('reference_proxy_ip') or '').strip()
            if not current_ip:
                current_ip = reference_ip
            if reference_ip not in ip_history:
                ip_history.insert(0, reference_ip)
        if not proxy_region and backup_reference.get('reference_proxy_region'):
            proxy_region = str(backup_reference.get('reference_proxy_region') or '').strip()
        if not proxy_city and backup_reference.get('reference_proxy_city'):
            proxy_city = self._normalize_proxy_city(backup_reference.get('reference_proxy_city') or '')
        return {
            'account_id': account_id,
            'account_name': self._display_account_name(account),
            'nickname': str(account.get('nickname') or '').strip(),
            'xhs_user_id': str(account.get('xhs_user_id') or '').strip(),
            'phone': str(account.get('phone') or '').strip(),
            'device_id': None,
            'device_name': '启动时恢复到空闲坑位',
            'slot_index': None,
            'cloud_name': '',
            'cloud_instance_id': None,
            'restore_required': True,
            'backup_archive_path': archive_path,
            'backup_archive_name': str(backup_candidate.get('archive_name') or Path(archive_path).name).strip(),
            'backup_match_reason': str(backup_candidate.get('match_reason') or '').strip(),
            'backup_created_at': str(backup_candidate.get('backup_datetime') or '').strip(),
            'backup_source_cloud_name': str(backup_candidate.get('source_cloud_name') or '').strip(),
            'backup_source_host_ip': str(backup_candidate.get('source_host_ip') or '').strip(),
            'backup_source_owner': dict(backup_candidate.get('source_owner') or {}),
            'current_ip': current_ip,
            'ip_history': ip_history,
            'ip_history_entries': [
                {
                    'ip': item,
                    'proxy_region': proxy_region,
                    'proxy_city': proxy_city,
                    'order_id': order_id,
                    'source': 'backup_manifest_preview',
                }
                for item in ip_history[:3]
            ],
            'proxy_region': proxy_region,
            'proxy_city': proxy_city,
            'notes_count': self._coerce_int(account.get('notes_count'), 0, minimum=0),
            'has_published_note': False,
            'published_note_count': 0,
            'latest_published_at': '',
            'latest_published_note_link': '',
            'runtime_ip': '',
            'host_ip': '',
            'source_host_ip': '',
            'api_port': None,
            'adb_port': None,
            'order_id': None,
            'historical_proxy_order_id': order_id,
            'reference_proxy_ip': reference_ip or current_ip,
            'reference_proxy_endpoint': str(
                backup_reference.get('reference_proxy_endpoint')
                or source_proxy.get('endpoint_host')
                or source_proxy.get('host')
                or source_proxy.get('ip')
                or ''
            ).strip(),
            'reference_proxy_source': str(backup_reference.get('reference_proxy_source') or ('backup_manifest_preview' if source_proxy else '')).strip(),
            'reference_proxy_region': proxy_region,
            'reference_proxy_city': proxy_city,
            'reference_proxy_order_id': order_id,
            'force_new_proxy_ip': True,
            'runtime_history_preview': list(account.get('runtime_history_preview') or []),
            'target_source': 'local_xhs_app_backup',
        }

    async def _load_account_runtime_preview_map(self, account_ids: set[int]) -> Dict[int, Dict[str, Any]]:
        normalized_ids = sorted({int(item) for item in account_ids if int(item or 0) > 0})
        if not normalized_ids:
            return {}
        params = {f'account_id_{index}': account_id for index, account_id in enumerate(normalized_ids)}
        placeholders = ', '.join(f':account_id_{index}' for index in range(len(normalized_ids)))
        result = await self.db.execute(
            text(
                f"""
                SELECT a.id AS account_id,
                       a.device_id AS account_device_id,
                       arb.id AS runtime_binding_id,
                       arb.slot_id AS binding_slot_id,
                       arb.cloud_instance_id AS binding_cloud_instance_id,
                       arb.metadata_json AS metadata_json,
                       arb.started_at AS started_at,
                       arb.ended_at AS ended_at,
                       s.id AS slot_id,
                       s.slot_name AS slot_name,
                       s.host_ip AS slot_host_ip,
                       s.index_num AS slot_local_index,
                       ci.id AS cloud_instance_id,
                       ci.cloud_name AS cloud_name,
                       ci.api_port AS api_port,
                       ci.adb_port AS adb_port,
                       ci.runtime_ip AS runtime_ip,
                       ci.host_ip AS cloud_host_ip,
                       ci.status AS cloud_status,
                       ci.is_running AS cloud_is_running,
                       d.id AS device_id,
                       d.device_name AS device_name,
                       d.port AS device_port,
                       d.proxy_ip AS device_proxy_ip,
                       d.proxy_region AS device_proxy_region
                FROM accounts a
                LEFT JOIN account_runtime_bindings arb
                  ON arb.account_id = a.id
                 AND COALESCE(arb.is_current, 0) = 1
                LEFT JOIN slots s
                  ON s.id = COALESCE(arb.slot_id, a.last_runtime_slot_id)
                LEFT JOIN cloud_instances ci
                  ON ci.id = COALESCE(arb.cloud_instance_id, a.last_runtime_cloud_id)
                LEFT JOIN devices d
                  ON d.id = COALESCE(ci.local_device_id, a.device_id)
                WHERE a.id IN ({placeholders})
                ORDER BY a.id,
                         COALESCE(arb.is_current, 0) DESC,
                         arb.started_at DESC,
                         arb.id DESC
                """
            ),
            params,
        )
        runtime_by_account: Dict[int, Dict[str, Any]] = {}
        for row in result.mappings().all():
            account_id = int(row.get('account_id') or 0)
            if account_id <= 0 or account_id in runtime_by_account:
                continue
            metadata = self._parse_payload(row.get('metadata_json'))
            local_index = self._coerce_int(row.get('slot_local_index'), 0, minimum=0) or None
            slot_index = SlotRuntimeService.resolve_global_slot_index(
                row.get('slot_host_ip'),
                local_index,
                fallback=local_index,
            )
            api_port = row.get('api_port') or row.get('device_port')
            host_ip = self._resolve_target_host_ip(
                {
                    'host_ip': row.get('cloud_host_ip') or row.get('slot_host_ip'),
                    'api_port': api_port,
                    'adb_port': row.get('adb_port'),
                },
                preferred_port=api_port,
            )
            runtime_by_account[account_id] = {
                'slot_id': row.get('slot_id') or row.get('binding_slot_id'),
                'slot_name': row.get('slot_name'),
                'slot_index': slot_index,
                'local_index': local_index,
                'cloud_instance_id': row.get('cloud_instance_id') or row.get('binding_cloud_instance_id'),
                'cloud_name': row.get('cloud_name'),
                'device_id': row.get('device_id') or row.get('account_device_id'),
                'device_name': row.get('device_name'),
                'device_port': api_port,
                'api_port': api_port,
                'adb_port': row.get('adb_port'),
                'runtime_ip': row.get('runtime_ip'),
                'host_ip': host_ip,
                'source_host_ip': row.get('cloud_host_ip') or row.get('slot_host_ip'),
                'proxy_ip': metadata.get('proxy_ip') or row.get('device_proxy_ip'),
                'proxy_region': metadata.get('proxy_region') or row.get('device_proxy_region'),
                'status': row.get('cloud_status'),
                'is_running': bool(row.get('cloud_is_running')),
                'is_current': bool(row.get('runtime_binding_id')),
                'started_at': self._serialize_datetime(row.get('started_at')),
                'ended_at': self._serialize_datetime(row.get('ended_at')),
                'source': 'runtime_binding_snapshot' if row.get('runtime_binding_id') else 'account_last_runtime_snapshot',
            }
        return runtime_by_account

    async def _build_restore_account_target(
        self,
        account: Dict[str, Any],
        backup_candidate: Dict[str, Any],
    ) -> Optional[Dict[str, Any]]:
        archive_path = str(backup_candidate.get('archive_path') or '').strip()
        if not archive_path:
            return None
        account_id = int(account['id'])
        proxy_history = await self._load_account_proxy_history(
            account_id,
            account.get('current_device_id'),
        )
        current_ip = str(proxy_history.get('current_ip') or account.get('current_ip') or '').strip()
        ip_history = [item for item in proxy_history.get('ip_history') or [] if item and item != current_ip]
        if not ip_history:
            ip_history = [
                item for item in self._normalize_ip_history_list(account.get('ip_history'))
                if item and item != current_ip and not self._is_private_like_ip(item)
            ]
        ip_history_entries = list(proxy_history.get('entries') or [])
        proxy_region = str(proxy_history.get('proxy_region') or account.get('proxy_region') or '').strip()
        proxy_city = self._normalize_proxy_city(proxy_history.get('proxy_city') or '')
        backup_reference = self._resolve_backup_proxy_reference(
            archive_path,
            backup_candidate.get('manifest') if isinstance(backup_candidate.get('manifest'), dict) else None,
        )
        backup_reference_ip = str(backup_reference.get('reference_proxy_ip') or '').strip()
        backup_reference_region = str(backup_reference.get('reference_proxy_region') or '').strip()
        backup_reference_city = self._normalize_proxy_city(backup_reference.get('reference_proxy_city') or '')
        backup_reference_order_id = self._coerce_int(
            backup_reference.get('reference_proxy_order_id'),
            0,
            minimum=0,
        )
        if backup_reference_ip:
            if not current_ip:
                current_ip = backup_reference_ip
            if backup_reference_ip not in ip_history:
                ip_history.insert(0, backup_reference_ip)
            if not any(str(entry.get('ip') or '').strip() == backup_reference_ip for entry in ip_history_entries if isinstance(entry, dict)):
                ip_history_entries.insert(
                    0,
                    {
                        'ip': backup_reference_ip,
                        'proxy_region': backup_reference_region,
                        'proxy_city': backup_reference_city,
                        'order_id': backup_reference_order_id or None,
                        'source': str(backup_reference.get('reference_proxy_source') or 'backup_manifest_proxy_reference').strip(),
                    },
                )
        if not proxy_region and backup_reference_region:
            proxy_region = backup_reference_region
        if not proxy_city and backup_reference_city:
            proxy_city = backup_reference_city
        proxy_order_id = proxy_history.get('order_id') or (backup_reference_order_id if backup_reference_order_id > 0 else None)
        reference_proxy_source = str(backup_reference.get('reference_proxy_source') or '').strip()
        if proxy_order_id and not reference_proxy_source:
            reference_proxy_source = 'account_proxy_history'
        return {
            'account_id': account_id,
            'account_name': self._display_account_name(account),
            'nickname': str(account.get('nickname') or '').strip(),
            'xhs_user_id': str(account.get('xhs_user_id') or '').strip(),
            'phone': str(account.get('phone') or '').strip(),
            'device_id': None,
            'device_name': '启动时恢复到空闲坑位',
            'slot_index': None,
            'cloud_name': '',
            'cloud_instance_id': None,
            'restore_required': True,
            'backup_archive_path': archive_path,
            'backup_archive_name': str(backup_candidate.get('archive_name') or Path(archive_path).name).strip(),
            'backup_match_reason': str(backup_candidate.get('match_reason') or '').strip(),
            'backup_created_at': str(backup_candidate.get('backup_datetime') or '').strip(),
            'backup_source_cloud_name': str(backup_candidate.get('source_cloud_name') or '').strip(),
            'backup_source_host_ip': str(backup_candidate.get('source_host_ip') or '').strip(),
            'backup_source_owner': dict(backup_candidate.get('source_owner') or {}),
            'current_ip': current_ip,
            'ip_history': ip_history,
            'ip_history_entries': ip_history_entries,
            'proxy_region': proxy_region,
            'proxy_city': proxy_city,
            'notes_count': self._coerce_int(account.get('notes_count'), 0, minimum=0),
            'has_published_note': False,
            'published_note_count': 0,
            'latest_published_at': '',
            'latest_published_note_link': '',
            'runtime_ip': '',
            'host_ip': '',
            'source_host_ip': '',
            'api_port': None,
            'adb_port': None,
            'order_id': None,
            'historical_proxy_order_id': proxy_order_id,
            'reference_proxy_ip': backup_reference_ip or current_ip,
            'reference_proxy_endpoint': str(backup_reference.get('reference_proxy_endpoint') or '').strip(),
            'reference_proxy_source': reference_proxy_source,
            'reference_proxy_region': backup_reference_region or proxy_region,
            'reference_proxy_city': backup_reference_city or proxy_city,
            'reference_proxy_order_id': proxy_order_id,
            'reference_proxy_order_source': str(backup_reference.get('reference_proxy_order_source') or '').strip(),
            'reference_proxy_location_source': str(backup_reference.get('reference_proxy_location_source') or '').strip(),
            'backup_proxy_reference': backup_reference,
            'force_new_proxy_ip': True,
            'runtime_history_preview': list(account.get('runtime_history_preview') or []),
            'target_source': 'local_xhs_app_backup',
        }

    async def create_batch_task(self, account_ids: List[int], config: Dict[str, Any], *, created_by: str = 'web_ui') -> Dict[str, Any]:
        batch_id = f"nurture_{uuid.uuid4().hex[:12]}"
        config = await self._hydrate_config_with_overrides(deepcopy(config or {}))
        config['priority_blogger_whitelist'] = normalize_priority_blogger_whitelist(
            config.get('priority_blogger_whitelist')
        )
        selected_targets = await self._load_account_targets(
            account_ids,
            prefer_online_runtime=bool(config.get('prefer_online_runtime', True)),
        )
        selected_targets = self._apply_account_proxy_overrides(selected_targets, config)
        selected_targets = self._merge_planned_target_data(selected_targets, self._restore_plan_config(config))
        if not selected_targets:
            raise RuntimeError('未找到可用于养号的账号：请先确认账号已有本地小红书号档备份')
        selected_targets, repeated_material_skipped_accounts = await self._filter_repeated_target_material_accounts(
            selected_targets,
            config,
        )
        repeated_material_keys_by_account = {
            str(int(target.get('account_id') or 0)): sorted(
                {
                    str(item or '').strip()
                    for item in (target.get('_repeated_target_material_keys') or [])
                    if str(item or '').strip()
                }
            )
            for target in selected_targets
            if target.get('_repeated_target_material_keys')
        }
        if repeated_material_keys_by_account:
            existing_exclusions = config.get('account_excluded_target_material_keys')
            merged_exclusions = (
                deepcopy(existing_exclusions)
                if isinstance(existing_exclusions, dict)
                else {}
            )
            merged_exclusions.update(repeated_material_keys_by_account)
            config['account_excluded_target_material_keys'] = merged_exclusions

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
                'target_note_specs': list(getattr(item, 'target_note_specs', ()) or ()),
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
        if repeated_material_skipped_accounts:
            normalized_config['repeated_target_material_skipped_accounts'] = repeated_material_skipped_accounts
        restore_target_count = sum(1 for item in selected_targets if bool(item.get('restore_required')))
        if restore_target_count:
            restore_slots = await self._load_restore_candidate_slots()
            requested_restore_slots = self._filter_restore_candidates_for_selection(restore_slots, normalized_config)
            manual_restore_slot_selection = self._has_restore_slot_selection(normalized_config)
            restore_slot_count = len(requested_restore_slots) if manual_restore_slot_selection else len(restore_slots)
            if restore_slot_count <= 0:
                if manual_restore_slot_selection:
                    raise RuntimeError(f'指定恢复坑位当前不可用或已有任务占用：{self._restore_slot_selection_text(normalized_config)}')
                raise RuntimeError('没有可用空闲恢复坑位：请确认恢复专用云机在线且没有任务占用')
            requested_concurrent = max(1, self._coerce_int(normalized_config.get('concurrent'), 1, minimum=1))
            normalized_config['concurrent'] = min(requested_concurrent, restore_slot_count)
            normalized_config['restore_slot_count'] = restore_slot_count
            normalized_config['manual_restore_slot_selection'] = manual_restore_slot_selection
            normalized_config['restore_slot_candidates'] = self._restore_slot_selection_payload(requested_restore_slots if manual_restore_slot_selection else restore_slots)
        planner = self._build_execution_plan(normalized_config, selected_targets)
        planned_targets = self._apply_execution_plan(selected_targets, planner)
        normalized_config, target_note_assignment = self._append_target_note_assignment_overrides(
            normalized_config,
            account_ids=[int(item['account_id']) for item in planned_targets],
            search_tasks=search_tasks,
            account_comment_capacity={
                int(item['account_id']): max(
                    0,
                    self.DAILY_ACCOUNT_COMMENT_LIMIT - await self._read_account_comments_sent_today(int(item['account_id'])),
                )
                for item in planned_targets
            },
        )
        normalized_config['account_ids'] = [item['account_id'] for item in planned_targets]
        normalized_config['search_tasks'] = search_tasks
        normalized_config['random_search_keywords'] = random_search_keywords
        normalized_config['browse_entry_mode'] = self._normalize_browse_entry_mode(normalized_config.get('browse_entry_mode'))
        normalized_config['planner'] = planner
        normalized_config['concurrent'] = int(planner.get('effective_concurrency') or normalized_config.get('concurrent') or 1)
        normalized_config['planned_targets'] = [
            {
                'account_id': item['account_id'],
                'account_name': item['account_name'],
                'slot_index': item.get('slot_index'),
                'cloud_name': item.get('cloud_name'),
                'device_id': item.get('device_id'),
                'order_id': (
                    (item.get('current_proxy_order_id') or item.get('restore_slot_order_id'))
                    if bool(item.get('restore_required'))
                    else item.get('order_id')
                ),
                'current_proxy_order_id': item.get('current_proxy_order_id'),
                'historical_proxy_order_id': item.get('historical_proxy_order_id'),
                'restore_required': bool(item.get('restore_required')),
                'backup_archive_path': item.get('backup_archive_path'),
                'backup_archive_name': item.get('backup_archive_name'),
                'backup_match_reason': item.get('backup_match_reason'),
                'backup_created_at': item.get('backup_created_at'),
                'backup_source_cloud_name': item.get('backup_source_cloud_name'),
                'backup_source_host_ip': item.get('backup_source_host_ip'),
                'backup_source_owner': item.get('backup_source_owner'),
                'proxy_region': item.get('proxy_region'),
                'proxy_city': item.get('proxy_city'),
                'current_ip': item.get('current_ip'),
                'ip_history': item.get('ip_history') or [],
                'ip_history_entries': item.get('ip_history_entries') or [],
                'reference_proxy_ip': item.get('reference_proxy_ip'),
                'reference_proxy_source': item.get('reference_proxy_source'),
                'reference_proxy_region': item.get('reference_proxy_region'),
                'reference_proxy_city': item.get('reference_proxy_city'),
                'reference_proxy_order_id': item.get('reference_proxy_order_id'),
                'force_new_proxy_ip': item.get('force_new_proxy_ip'),
                'runtime_history_preview': item.get('runtime_history_preview') or [],
                'target_source': item.get('target_source'),
            }
            for item in planned_targets
        ]
        warning_rows: List[Dict[str, Any]] = []
        blocking_rows: List[Dict[str, Any]] = []
        for target in planned_targets:
            slot_label = target.get('slot_index') or '待分配'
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
                'config': self._dump_json(normalized_config),
                'summary': summary,
                'created_by': created_by,
            },
        )
        for target in planned_targets:
            slot_label = target.get('slot_index') or '待分配'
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
                            f"{'等待恢复号档并养号' if target.get('restore_required') else '等待原地养号'} · "
                            f"第 {target.get('wave_index') or '-'} 波 · "
                            f"坑位 {slot_label} · {target.get('scheduled_region') or target.get('proxy_region') or '跟随历史'}"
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
                    'slot_index': item.get('slot_index'),
                    'local_index': item.get('local_index'),
                    'cloud_name': item['cloud_name'],
                    'restore_required': bool(item.get('restore_required')),
                    'backup_archive_name': item.get('backup_archive_name'),
                    'backup_created_at': item.get('backup_created_at'),
                    'proxy_region': item['proxy_region'],
                    'current_ip': item['current_ip'],
                    'reference_proxy_ip': item.get('reference_proxy_ip'),
                    'reference_proxy_source': item.get('reference_proxy_source'),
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
            'target_notes': normalized_config.get('target_notes') or [],
            'target_note_assignment': target_note_assignment,
            'repeated_target_material_skipped_accounts': repeated_material_skipped_accounts,
            'run_config': normalized_config,
        }

    @classmethod
    def _restore_plan_config(cls, config: Dict[str, Any]) -> List[Dict[str, Any]]:
        planned_targets = config.get('planned_targets') if isinstance(config.get('planned_targets'), list) else []
        return [dict(item) for item in planned_targets if isinstance(item, dict)]

    @classmethod
    def _resolve_effective_run_config(
        cls,
        stored_config: Optional[Dict[str, Any]],
        runtime_config: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        stored = deepcopy(stored_config or {})
        runtime = deepcopy(runtime_config or {})
        if runtime.get('_resume_after_restart'):
            merged = stored
            merged.update(runtime)
            return merged
        return stored or runtime

    @classmethod
    def _merge_planned_target_data(
        cls,
        targets: List[Dict[str, Any]],
        planned_targets: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        planned_by_account = {
            int(item.get('account_id') or 0): dict(item)
            for item in planned_targets
            if item.get('account_id') not in (None, '')
        }
        merged: List[Dict[str, Any]] = []
        for target in targets:
            account_id = int(target.get('account_id') or 0)
            planned = planned_by_account.get(account_id)
            if not planned:
                merged.append(target)
                continue
            combined = dict(target)
            for key in (
                'slot_index',
                'cloud_name',
                'device_id',
                'order_id',
                'current_proxy_order_id',
                'historical_proxy_order_id',
                'restore_required',
                'backup_archive_path',
                'backup_archive_name',
                'backup_match_reason',
                'backup_created_at',
                'backup_source_cloud_name',
                'backup_source_host_ip',
                'backup_source_owner',
                'local_index',
                'host_ip',
                'source_host_ip',
                'api_port',
                'adb_port',
                'runtime_ip',
                'current_ip',
                'ip_history',
                'ip_history_entries',
                'proxy_region',
                'proxy_city',
                'reference_proxy_ip',
                'reference_proxy_source',
                'reference_proxy_region',
                'reference_proxy_city',
                'reference_proxy_order_id',
                'force_new_proxy_ip',
                'restore_slot_order_id',
            ):
                if planned.get(key) not in (None, ''):
                    combined[key] = planned.get(key)
            merged.append(combined)
        existing_account_ids = {int(item.get('account_id') or 0) for item in merged}
        for planned in planned_targets:
            account_id = int(planned.get('account_id') or 0)
            if account_id > 0 and account_id not in existing_account_ids:
                merged.append(dict(planned))
                existing_account_ids.add(account_id)
        return merged

    @classmethod
    def _latest_runtime_target_from_logs(cls, logs: List[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
        runtime_by_account: Dict[int, Dict[str, Any]] = {}
        safe_resume_stages = {
            'restore_profile',
            'switch_proxy',
            'sync_fingerprint',
            'launch_nurture',
            'nurture_iterations',
            'nurture_iteration',
            'profile_audit',
            'finalize',
        }
        safe_resume_accounts: set[int] = set()
        for row in logs:
            try:
                account_id = int(row.get('account_id') or 0)
            except Exception:
                continue
            if account_id <= 0:
                continue
            stage = str(row.get('stage') or '').strip()
            status = str(row.get('status') or '').strip().lower()
            if stage == 'restore_profile' and status != 'success':
                continue
            if stage in safe_resume_stages:
                safe_resume_accounts.add(account_id)
        for row in logs:
            try:
                account_id = int(row.get('account_id') or 0)
            except Exception:
                continue
            if account_id <= 0 or account_id in runtime_by_account or account_id not in safe_resume_accounts:
                continue
            payload = row.get('payload') if isinstance(row.get('payload'), dict) else {}
            target_payload = payload.get('target') if isinstance(payload.get('target'), dict) else {}
            runtime_payload = payload.get('runtime_target') if isinstance(payload.get('runtime_target'), dict) else {}
            slot_payload = payload.get('slot') if isinstance(payload.get('slot'), dict) else {}
            active_cloud = slot_payload.get('active_cloud') if isinstance(slot_payload.get('active_cloud'), dict) else {}
            active_device = slot_payload.get('active_device') if isinstance(slot_payload.get('active_device'), dict) else {}

            cloud_name = str(
                runtime_payload.get('cloud_name')
                or target_payload.get('cloud_name')
                or active_cloud.get('cloud_name')
                or active_device.get('device_name')
                or ''
            ).strip()
            host_ip = str(
                runtime_payload.get('host_ip')
                or runtime_payload.get('source_host_ip')
                or target_payload.get('host_ip')
                or target_payload.get('source_host_ip')
                or slot_payload.get('host_ip')
                or ''
            ).strip()
            slot_index = cls._coerce_int(
                runtime_payload.get('slot'),
                cls._coerce_int(
                    target_payload.get('slot_index'),
                    cls._coerce_int(slot_payload.get('index_num'), 0, minimum=0),
                    minimum=0,
                ),
                minimum=0,
            )
            if not cloud_name or not host_ip or slot_index <= 0:
                continue

            local_index = cls._coerce_int(
                runtime_payload.get('local_index'),
                cls._coerce_int(target_payload.get('local_index'), cls._coerce_int(slot_payload.get('local_index'), slot_index, minimum=1), minimum=1),
                minimum=1,
            )
            api_port = runtime_payload.get('api_port') or target_payload.get('api_port') or active_cloud.get('api_port')
            adb_port = runtime_payload.get('adb_port') or target_payload.get('adb_port') or active_cloud.get('adb_port')
            device_id = runtime_payload.get('device_id') or target_payload.get('device_id') or active_cloud.get('local_device_id') or active_device.get('id')
            binding_payload = slot_payload.get('binding') if isinstance(slot_payload.get('binding'), dict) else {}
            runtime_by_account[account_id] = {
                'account_id': account_id,
                'slot_index': slot_index,
                'local_index': local_index,
                'cloud_name': cloud_name,
                'device_id': cls._coerce_int(device_id, 0, minimum=0) or None,
                'order_id': target_payload.get('order_id') or slot_payload.get('order_id') or binding_payload.get('order_id'),
                'host_ip': host_ip,
                'source_host_ip': runtime_payload.get('source_host_ip') or target_payload.get('source_host_ip') or host_ip,
                'api_port': api_port,
                'adb_port': adb_port,
                'runtime_ip': runtime_payload.get('runtime_ip') or target_payload.get('runtime_ip') or active_cloud.get('runtime_ip'),
                'restore_required': False,
                'recovered_from_runtime_log': True,
            }
        return runtime_by_account

    @classmethod
    async def _prepare_recovered_nurture_config(cls, batch_id: str, config: Dict[str, Any]) -> Dict[str, Any]:
        normalized_batch_id = str(batch_id or '').strip()
        if not normalized_batch_id:
            return dict(config or {})
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    """
                    SELECT tp.account_id, tpl.stage, tpl.status, tpl.progress, tpl.payload, tpl.created_at, tpl.updated_at, tpl.id
                    FROM task_progress_logs tpl
                    JOIN task_progress tp ON tp.id = tpl.task_progress_id
                    WHERE tpl.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                    ORDER BY tpl.created_at DESC, tpl.id DESC
                    """
                ),
                {'batch_id': normalized_batch_id},
            )
            logs = [
                {
                    'account_id': row[0],
                    'stage': row[1],
                    'status': row[2],
                    'progress': row[3],
                    'payload': cls._parse_payload(row[4]),
                    'created_at': row[5],
                    'updated_at': row[6],
                    'id': row[7],
                }
                for row in result.fetchall()
            ]

        recovered_runtimes = cls._latest_runtime_target_from_logs(logs)
        if not recovered_runtimes:
            return dict(config or {})

        prepared = deepcopy(config or {})
        planned_targets = prepared.get('planned_targets') if isinstance(prepared.get('planned_targets'), list) else []
        planned_by_account = {
            int(item.get('account_id') or 0): dict(item)
            for item in planned_targets
            if isinstance(item, dict) and item.get('account_id') not in (None, '')
        }
        for account_id, runtime_payload in recovered_runtimes.items():
            planned = planned_by_account.get(account_id, {'account_id': account_id})
            planned.update({key: value for key, value in runtime_payload.items() if value not in (None, '')})
            planned_by_account[account_id] = planned
        if planned_targets:
            merged_targets: List[Dict[str, Any]] = []
            seen_accounts: set[int] = set()
            for item in planned_targets:
                if not isinstance(item, dict):
                    continue
                account_id = int(item.get('account_id') or 0)
                if account_id in planned_by_account:
                    merged_targets.append(planned_by_account[account_id])
                    seen_accounts.add(account_id)
                else:
                    merged_targets.append(dict(item))
            for account_id, item in planned_by_account.items():
                if account_id not in seen_accounts:
                    merged_targets.append(item)
            prepared['planned_targets'] = merged_targets
        else:
            prepared['planned_targets'] = list(planned_by_account.values())
        prepared['_resume_after_restart'] = True
        return prepared

    async def execute_batch_nurture(self, batch_id: str, config: Dict[str, Any]) -> None:
        stored_config_result = await self.db.execute(
            text("SELECT config FROM batch_tasks WHERE batch_id = :batch_id AND task_type = 'nurture' LIMIT 1"),
            {'batch_id': batch_id},
        )
        stored_config_row = stored_config_result.fetchone()
        effective_config = self._resolve_effective_run_config(
            self._parse_payload(stored_config_row[0] if stored_config_row else None),
            config,
        )
        targets = await self._load_account_targets(
            self._coerce_account_ids(effective_config.get('account_ids')),
            prefer_online_runtime=bool(effective_config.get('prefer_online_runtime', True)),
        )
        targets = self._merge_planned_target_data(targets, self._restore_plan_config(effective_config))
        targets = self._apply_account_proxy_overrides(targets, effective_config)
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

        concurrency = max(1, self._coerce_int(planner.get('effective_concurrency'), effective_config.get('concurrent') or 1, minimum=1))
        semaphore = asyncio.Semaphore(concurrency)

        async def _run_with_guards(target: Dict[str, Any]) -> None:
            try:
                if self._is_cancel_requested(batch_id):
                    await self._mark_account_cancelled(batch_id, target, '批次已暂停，未继续执行')
                    return
                blocker_reasons = self._collect_target_blockers(target, effective_config)
                if blocker_reasons:
                    account_id = int(target['account_id'])
                    message = '、'.join(blocker_reasons)
                    await self._append_task_log(
                        batch_id=batch_id,
                        account_id=account_id,
                        device_id=target.get('device_id'),
                        stage='prepare_target',
                        status='failed',
                        progress=1,
                        message=message,
                        payload={
                            'account_id': account_id,
                            'blocked': True,
                            'blocking_reasons': blocker_reasons,
                            'notes_count': target.get('notes_count'),
                            'has_published_note': target.get('has_published_note'),
                            'published_note_count': target.get('published_note_count'),
                            'latest_published_at': target.get('latest_published_at'),
                            'latest_published_note_link': target.get('latest_published_note_link'),
                        },
                    )
                    await self._update_task_progress(batch_id, account_id, 'failed', 1, message)
                    return
                resource_keys = self._build_target_resource_keys(target)
                async with self._acquire_resource_locks(resource_keys):
                    async with semaphore:
                        if self._is_cancel_requested(batch_id):
                            await self._mark_account_cancelled(batch_id, target, '批次已暂停，未继续执行')
                            return
                        blocker_reasons = self._collect_target_blockers(target, effective_config)
                        if blocker_reasons:
                            account_id = int(target['account_id'])
                            message = '、'.join(blocker_reasons)
                            await self._append_task_log(
                                batch_id=batch_id,
                                account_id=account_id,
                                device_id=target.get('device_id'),
                                stage='prepare_target',
                                status='failed',
                                progress=1,
                                message=message,
                                payload={
                                    'account_id': account_id,
                                    'blocked': True,
                                    'blocking_reasons': blocker_reasons,
                                    'notes_count': target.get('notes_count'),
                                    'has_published_note': target.get('has_published_note'),
                                    'published_note_count': target.get('published_note_count'),
                                    'latest_published_at': target.get('latest_published_at'),
                                    'latest_published_note_link': target.get('latest_published_note_link'),
                                },
                            )
                            await self._update_task_progress(batch_id, account_id, 'failed', 1, message)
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
                       s.index_num AS local_index,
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
            inventory_local_index = inventory_item.get('indexNum') or inventory_item.get('index_num')
            local_index = inventory_local_index if inventory_local_index not in (None, '') else row[5]
            if local_index in (None, ''):
                continue
            host_ip = str(row[11] or '').strip() or str(self.settings.MYT_HOST_IP or '').strip()
            slot_index = SlotRuntimeService.resolve_global_slot_index(host_ip, local_index, fallback=row[5])
            api_port = self._extract_host_port(inventory_item, '9082/tcp') or row[12]
            adb_port = self._extract_host_port(inventory_item, '5555/tcp') or row[13]
            fallback_map[account_id] = {
                'account_id': account_id,
                'xhs_user_id': str(row[1] or '').strip(),
                'cloud_instance_id': row[2],
                'cloud_name': cloud_name,
                'slot_id': row[4],
                'slot_index': int(slot_index or local_index),
                'local_index': int(local_index),
                'device_id': row[6],
                'device_name': str(row[7] or '').strip(),
                'device_proxy_ip': str(row[8] or '').strip(),
                'device_proxy_region': str(row[9] or '').strip(),
                'runtime_ip': str(inventory_item.get('ip') or row[10] or '').strip(),
                'host_ip': host_ip,
                'api_port': api_port,
                'adb_port': adb_port,
                'status': str(inventory_item.get('status') or row[14] or '').strip(),
                'is_running': str(inventory_item.get('status') or '').strip().lower() == 'running' or bool(row[15]),
                'source': 'host_slot_inventory',
            }
        return fallback_map

    async def _load_host_cloud_inventory(self) -> Dict[str, Dict[str, Any]]:
        inventory: Dict[str, Dict[str, Any]] = {}
        host_api_urls = []
        for binding in collect_register_slot_bindings():
            host_api_url = str(binding.get('host_api_url') or '').strip().rstrip('/')
            if host_api_url and host_api_url not in host_api_urls:
                host_api_urls.append(host_api_url)
        if not host_api_urls:
            host_api = getattr(self, 'host_api', None)
            if host_api is not None:
                host_api_urls.append(str(host_api.base_url).rstrip('/'))
        for host_api_url in host_api_urls:
            host_api = self._host_api_from_url(host_api_url, timeout=3)
            try:
                payload = await host_api.list_android_clouds()
            except Exception as exc:  # noqa: BLE001
                logger.warning('养号云机库存读取失败，已跳过: host_api_url={} error={}', host_api_url, exc)
                continue
            finally:
                await host_api.close()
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

    async def _read_account_comments_sent_today(self, account_id: int) -> int:
        today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    """
                    SELECT tpl.task_progress_id, tpl.payload
                    FROM task_progress_logs tpl
                    JOIN task_progress tp ON tp.id = tpl.task_progress_id
                    JOIN batch_tasks bt ON bt.id = tpl.task_id
                    WHERE tp.account_id = :account_id
                      AND bt.task_type = 'nurture'
                      AND tpl.stage IN ('nurture_iterations', 'finalize')
                      AND tpl.created_at >= :today_start
                    ORDER BY tpl.created_at ASC, tpl.id ASC
                    """
                ),
                {'account_id': int(account_id), 'today_start': today_start},
            )
            max_count_by_progress: Dict[int, int] = {}
            for row in result.fetchall():
                count = self._extract_comments_sent_count(self._parse_payload(row[1]))
                if count <= 0:
                    continue
                progress_id = int(row[0] or 0)
                max_count_by_progress[progress_id] = max(max_count_by_progress.get(progress_id, 0), count)
        return max(0, sum(max_count_by_progress.values()))

    async def _execute_single_account(self, batch_id: str, target: Dict[str, Any], config: Dict[str, Any]) -> None:
        account_id = int(target['account_id'])
        account_name = target['account_name']
        device_id = target.get('device_id')
        effective_config = self._resolve_account_specific_config(config, account_id)
        comments_sent_today = await self._read_account_comments_sent_today(account_id)
        effective_config, daily_comment_quota = self._apply_daily_comment_limit_to_config(effective_config, comments_sent_today)
        runtime_target: Optional[Dict[str, Any]] = None
        selected_proxy_ip = ''
        proxy_reservation_owner = self._proxy_reservation_owner(batch_id, account_id)
        restore_slot_owner = f'restore:{batch_id}:{account_id}'
        restore_slot_key = ''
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
                payload={
                    'target': target,
                    'reference_proxy_ip': target.get('reference_proxy_ip'),
                    'reference_proxy_source': target.get('reference_proxy_source'),
                },
            )

            if bool(target.get('restore_required')):
                runtime_target = await self._prepare_restored_account_runtime(batch_id, target, effective_config)
                restore_slot_key = str(target.get('allocated_restore_slot_key') or '').strip()
                runtime_device_id = runtime_target.get('device_id') if isinstance(runtime_target, dict) else None
                if runtime_device_id not in (None, ''):
                    target['device_id'] = runtime_device_id
                device_id = target.get('device_id')
            else:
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
                lease_owner_key = f'nurture:{batch_id}:{account_id}'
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
                            'target_note_specs': list(getattr(item, 'target_note_specs', ()) or ()),
                        }
                        for item in options.search_tasks
                    ],
                    'duration_minutes': options.duration_minutes,
                    'effective_config': {
                        'like': False if self._uses_home_feed_browse_mode(effective_config) or bool(effective_config.get('browse_only', False)) else effective_config.get('like', True),
                        'collect': False if self._uses_home_feed_browse_mode(effective_config) or bool(effective_config.get('browse_only', False)) else effective_config.get('collect', True),
                        'follow_author': False if self._uses_home_feed_browse_mode(effective_config) or bool(effective_config.get('browse_only', False)) else effective_config.get('follow_author', True),
                        'browse_only': bool(effective_config.get('browse_only', False)),
                        'browse_entry_mode': self._normalize_browse_entry_mode(effective_config.get('browse_entry_mode')),
                        'comment_pool_size': 0 if self._uses_home_feed_browse_mode(effective_config) else len(self._normalize_comment_pool(effective_config)),
                        'max_comments': None if self._uses_home_feed_browse_mode(effective_config) else effective_config.get('max_comments'),
                        'daily_comment_quota': daily_comment_quota,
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
                stop_requested=lambda: self._is_cancel_requested(batch_id),
                return_cancelled_result=True,
            )
            nurture_payload = dict(nurture_result.get('nurture') or {})
            if (
                bool(nurture_result.get('cancelled'))
                or bool(nurture_payload.get('cancelled'))
                or self._is_cancel_requested(batch_id)
            ):
                # run_nurture 只有在底层线程完成当前笔记的原子动作并安全
                # 返回搜索页后才会返回。因此从这一行开始才允许落账号 cancelled。
                await self._append_task_log(
                    batch_id=batch_id,
                    account_id=account_id,
                    device_id=device_id,
                    stage='nurture_iterations',
                    status='cancelled',
                    progress=max(self._account_progress_cache.get((batch_id, account_id), 48), 48),
                    message='取消请求已在安全边界生效，底层养号线程已退出',
                    payload=nurture_result,
                )
                await self._mark_account_cancelled(batch_id, target, '批次暂停，当前养号已安全停止')
                return
            comments_sent_this_run = self._extract_comments_sent_count(nurture_result)
            daily_comment_quota['sent_this_run'] = comments_sent_this_run
            daily_comment_quota['sent_today_after_run'] = min(
                self.DAILY_ACCOUNT_COMMENT_LIMIT,
                int(daily_comment_quota.get('sent_today_before_run') or 0) + comments_sent_this_run,
            )
            daily_comment_quota['remaining_after_run'] = max(
                0,
                self.DAILY_ACCOUNT_COMMENT_LIMIT - int(daily_comment_quota.get('sent_today_after_run') or 0),
            )
            nurture_payload['daily_comment_quota'] = daily_comment_quota
            nurture_result['nurture'] = nurture_payload
            iterations = list(nurture_payload.get('iterations') or [])
            package_summary = nurture_payload.get('target_note_package_summary')
            package_summary = package_summary if isinstance(package_summary, dict) else {}
            try:
                target_note_processed = int(nurture_payload.get('target_note_processed') or 0)
            except Exception:
                target_note_processed = 0
            try:
                target_note_found = int(package_summary.get('target_note_found') or 0)
            except Exception:
                target_note_found = 0
            try:
                target_note_unfound = int(package_summary.get('target_note_unfound') or 0)
            except Exception:
                target_note_unfound = len(nurture_payload.get('unfound_search_tasks') or [])
            completed_with_unfound = (
                bool(nurture_payload.get('completed_with_unfound'))
                and max(target_note_processed, target_note_found) > 0
                and not bool(nurture_payload.get('completed_with_runtime_failed'))
                and not bool(nurture_payload.get('runtime_failed_search_tasks'))
            )
            effective_nurture_success = bool(nurture_result.get('success')) or completed_with_unfound
            summary_prefix = "养号完成" if effective_nurture_success else "养号未完成"
            summary_message = (
                f"{summary_prefix}：成功 {nurture_payload.get('iterations_success', 0)} 轮 / "
                f"总计 {nurture_payload.get('iterations_total', len(iterations))} 轮"
            )
            if completed_with_unfound:
                summary_message = f"{summary_message}，有未找到 {target_note_unfound} 条"
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='nurture_iterations',
                status='success' if nurture_result.get('success') else ('warning' if completed_with_unfound else 'failed'),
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

            if not effective_nurture_success:
                raise RuntimeError(str(nurture_result.get('error') or '养号未完成任何有效轮次'))

            await self._repair_default_profile_after_nurture(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                target=target,
                runtime_target=runtime_target,
                nurture_result=nurture_result,
            )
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
            await self._touch_account_after_success(account_id, device_id=device_id)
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
            cleanup_device_id = device_id or target.get('device_id')
            if cleanup_device_id:
                with contextlib.suppress(Exception):
                    await self._clear_device_task_status(cleanup_device_id, batch_id=batch_id)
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
                    host_api_url = str(runtime_target.get('host_api_url') or '').strip()
                    cloud_name = str(runtime_target.get('cloud_name') or target.get('cloud_name') or '').strip()
                    if host_api_url and host_api_url.rstrip('/') != str(self.host_api.base_url).rstrip('/'):
                        temp_host_api = self._host_api_from_url(host_api_url, timeout=max(int(self.settings.MYT_HOST_API_TIMEOUT or 20), 30))
                        try:
                            await temp_host_api.stop_android_cloud(cloud_name)
                        finally:
                            await temp_host_api.close()
                    elif cloud_name:
                        await self.host_api.stop_android_cloud(cloud_name)
                except Exception:
                    pass
            self._release_restore_slot(
                owner=restore_slot_owner,
                slot_key=restore_slot_key or str(target.get('allocated_restore_slot_key') or '').strip(),
            )

    @staticmethod
    def _device_task_marker_matches_batch(task_name: Any, batch_id: str) -> bool:
        return str(task_name or '').strip() == f'养号 {str(batch_id or "").strip()}'

    async def _clear_device_task_status(
        self,
        device_id: int,
        *,
        batch_id: str | None = None,
        attempts: int = 3,
    ) -> bool:
        expected_task_name = f'养号 {str(batch_id or "").strip()}' if batch_id else None
        max_attempts = max(1, int(attempts or 1))
        for attempt in range(1, max_attempts + 1):
            try:
                async with AsyncSessionLocal() as db:
                    result = await db.execute(
                        text(
                            """
                            UPDATE devices
                            SET current_task_name = NULL,
                                current_task_status = NULL,
                                updated_at = CURRENT_TIMESTAMP
                            WHERE id = :device_id
                              AND (:expected_task_name IS NULL OR current_task_name = :expected_task_name)
                            """
                        ),
                        {
                            'device_id': int(device_id),
                            'expected_task_name': expected_task_name,
                        },
                    )
                    await db.commit()
                    return bool(getattr(result, 'rowcount', 0))
            except Exception as exc:  # noqa: BLE001
                message = str(exc or '').lower()
                transient = any(
                    marker in message
                    for marker in ('database is locked', 'database is busy', 'locked', 'busy', 'timeout')
                )
                if not transient or attempt >= max_attempts:
                    raise
                await asyncio.sleep(min(0.1 * attempt, 0.3))
        return False

    async def _touch_account_after_success(self, account_id: int, *, device_id: Optional[int] = None) -> None:
        async with AsyncSessionLocal() as db:
            await db.execute(
                text(
                    """
                    UPDATE accounts
                    SET last_active_at = CURRENT_TIMESTAMP,
                        last_login = CURRENT_TIMESTAMP,
                        device_id = COALESCE(:device_id, device_id),
                        updated_at = CURRENT_TIMESTAMP
                    WHERE id = :account_id
                    """
                ),
                {'account_id': int(account_id), 'device_id': int(device_id) if device_id else None},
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
        slot_id = primary_runtime.get('slot_id')
        cloud_instance_id = primary_runtime.get('cloud_instance_id')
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
                runtime_result = await db.execute(
                    text(
                        """
                        SELECT ci.id, ci.slot_id
                        FROM cloud_instances ci
                        WHERE ci.cloud_name = :cloud_name
                        ORDER BY ci.updated_at DESC, ci.created_at DESC, ci.id DESC
                        LIMIT 1
                        """
                    ),
                    {'cloud_name': str(target.get('cloud_name') or '').strip()},
                )
                runtime_row = runtime_result.fetchone()
                if runtime_row:
                    cloud_instance_id = runtime_row[0] or cloud_instance_id
                    slot_id = runtime_row[1] or slot_id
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
                    'slot_id': slot_id,
                    'cloud_instance_id': cloud_instance_id,
                    'device_id': int(device_id) if device_id else None,
                    'payload_json': json.dumps(payload, ensure_ascii=False),
                },
            )
            await db.commit()

    async def _ensure_target_cloud_running(self, target: Dict[str, Any]) -> Dict[str, Any]:
        slot_index = int(target['slot_index'])
        local_index = self._coerce_int(target.get('local_index'), slot_index, minimum=1)
        cloud_name = str(target['cloud_name'])
        host_api_url = str(target.get('host_api_url') or self._build_host_api_url(target.get('source_host_ip') or target.get('host_ip'))).strip().rstrip('/')
        use_scoped_host_api = bool(host_api_url and host_api_url != str(self.host_api.base_url).rstrip('/'))
        host_api = self._host_api_from_url(host_api_url, timeout=max(int(self.settings.MYT_HOST_API_TIMEOUT or 20), 30)) if use_scoped_host_api else self.host_api
        try:
            payload = await host_api.list_android_clouds(index_num=local_index)
            items = host_api.extract_items(payload)
            return await self._ensure_target_cloud_running_with_api(
                target,
                host_api,
                items,
                slot_index=slot_index,
                local_index=local_index,
            )
        finally:
            if use_scoped_host_api:
                await host_api.close()

    async def _ensure_target_cloud_running_with_api(
        self,
        target: Dict[str, Any],
        host_api: MoyuntengHostAPI,
        items: List[Dict[str, Any]],
        *,
        slot_index: int,
        local_index: int,
    ) -> Dict[str, Any]:
        cloud_name = str(target['cloud_name'])
        target_item = None
        running_others: List[str] = []
        for item in items:
            name = str(item.get('name') or '').strip()
            if name == cloud_name:
                target_item = item
            if str(item.get('status') or '').strip().lower() == 'running' and name and name != cloud_name:
                running_others.append(name)
        for other in running_others:
            await host_api.stop_android_cloud(other)
        if running_others:
            await asyncio.sleep(3)

        if target_item is None:
            payload = await host_api.list_android_clouds(name=cloud_name)
            for item in host_api.extract_items(payload):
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
                f'账号云机实体已不在当前宿主机：{cloud_name}（坑位 {slot_index}，本机坑位 {local_index}）'
                f'；当前坑位可见云机：{available_text}{backup_hint}'
            )

        started_by_task = False
        if str(target_item.get('status') or '').strip().lower() != 'running':
            result = await host_api.start_android_cloud(cloud_name)
            if not host_api.is_success(result):
                error_text = str(result.get('message') or result.get('error') or f'启动云机失败：{cloud_name}').strip()
                if 'port is already allocated' in error_text.lower():
                    with contextlib.suppress(Exception):
                        await host_api.stop_android_cloud(cloud_name)
                    await asyncio.sleep(4)
                    result = await host_api.start_android_cloud(cloud_name)
                    if not host_api.is_success(result):
                        raise RuntimeError(result.get('message') or result.get('error') or error_text)
                else:
                    raise RuntimeError(error_text)
            target_item = await host_api.wait_for_cloud(cloud_name, desired_status='running', timeout=240)
            if not target_item:
                raise RuntimeError(f'云机未在规定时间进入 running：{cloud_name}')
            started_by_task = True
        summary = self._summarize_cloud(target_item, target=target)
        summary['started_by_task'] = started_by_task
        summary['was_running_before'] = not started_by_task
        return summary

    async def _restart_cloud_runtime(self, runtime_target: Dict[str, Any], *, reason: str = '') -> Dict[str, Any]:
        cloud_name = str(runtime_target.get('cloud_name') or '').strip()
        if not cloud_name:
            raise RuntimeError('缺少 cloud_name，无法重启云机')
        host_api_url = str(runtime_target.get('host_api_url') or '').strip().rstrip('/')
        use_scoped_host_api = bool(host_api_url and host_api_url != str(self.host_api.base_url).rstrip('/'))
        host_api = self._host_api_from_url(host_api_url, timeout=max(int(self.settings.MYT_HOST_API_TIMEOUT or 20), 30)) if use_scoped_host_api else self.host_api
        try:
            try:
                result = await host_api.restart_android_cloud(cloud_name)
            except Exception:
                with contextlib.suppress(Exception):
                    await host_api.stop_android_cloud(cloud_name)
                await asyncio.sleep(4)
                result = await host_api.start_android_cloud(cloud_name)
            if not host_api.is_success(result):
                raise RuntimeError(result.get('message') or result.get('error') or f'重启云机失败：{cloud_name}')
            target_item = await host_api.wait_for_cloud(cloud_name, desired_status='running', timeout=240)
            if not target_item:
                raise RuntimeError(f'云机未在规定时间重启恢复：{cloud_name}')
            summary = self._summarize_cloud(target_item, target=runtime_target)
            summary['started_by_task'] = bool(runtime_target.get('started_by_task'))
            summary['was_running_before'] = bool(runtime_target.get('was_running_before', not summary['started_by_task']))
            summary['restarted_by_task'] = True
            if reason:
                summary['restart_reason'] = reason
            return summary
        finally:
            if use_scoped_host_api:
                await host_api.close()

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
                    'pin_host_ip': True,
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

    def _summarize_cloud(self, item: Dict[str, Any], target: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        target = target or {}
        api_port = self._extract_host_port(item, '9082/tcp') or self._extract_host_port(item, '3001/tcp')
        adb_port = self._extract_host_port(item, '5555/tcp')
        if not api_port or not adb_port:
            raise RuntimeError(f"云机缺少 api_port/adb_port：{item.get('name')}")
        source_host_ip = str(target.get('source_host_ip') or target.get('host_ip') or self.settings.MYT_HOST_IP or '').strip()
        resolved_host_ip = self._resolve_target_host_ip(
            {
                'host_ip': source_host_ip,
                'api_port': api_port,
                'adb_port': adb_port,
            },
            preferred_port=adb_port,
        )
        slot_index = target.get('slot_index') or item.get('indexNum') or item.get('index_num')
        local_index = target.get('local_index') or item.get('indexNum') or item.get('index_num')
        return {
            'cloud_name': item.get('name'),
            'slot': slot_index,
            'local_index': local_index,
            'host_ip': resolved_host_ip,
            'source_host_ip': source_host_ip,
            'runtime_ip': item.get('ip'),
            'api_port': int(api_port),
            'adb_port': int(adb_port),
            'host_api_url': str(target.get('host_api_url') or self._build_host_api_url(source_host_ip)).rstrip('/'),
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
                reference_proxy_ip = str(
                    target.get('reference_proxy_ip')
                    or config.get('reference_proxy_ip')
                    or target.get('selected_proxy_ip')
                    or config.get('selected_proxy_ip')
                    or ''
                ).strip()
                proxy_provider = self._normalize_proxy_provider(config.get('proxy_provider'))
                use_canghai_provider = proxy_provider == 'canghaiip'
                allow_reuse_current_proxy = bool(config.get('allow_reuse_current_proxy', True))
                force_new_proxy_ip = bool(target.get('force_new_proxy_ip', config.get('force_new_proxy_ip', False)))
                if (
                    reference_proxy_ip
                    and not self._is_private_like_ip(reference_proxy_ip)
                    and reference_proxy_ip != current_ip
                    and not target.get('pre_restore_proxy_prepared')
                ):
                    force_new_proxy_ip = True
                current_order_proxy_ip = ''
                current_order_proxy: Dict[str, Any] = {}
                runtime_active_proxy: Dict[str, Any] = {}
                try:
                    runtime_active_proxy = await self._query_runtime_active_proxy(runtime_target)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        '养号代理预检读取运行代理失败: batch_id={} account_id={} provider={} error={}',
                        batch_id,
                        account_id,
                        proxy_provider,
                        self._describe_exception(exc),
                    )
                runtime_active_proxy_ip = str(runtime_active_proxy.get('ip') or '').strip()
                order_id_value = self._coerce_int(target.get('order_id'), 0, minimum=0)
                preserve_online_proxy = bool(
                    config.get(
                        'preserve_online_proxy',
                        config.get('prefer_online_runtime', False),
                    )
                )
                preserved_online_proxy_health_failed = False
                if (
                    preserve_online_proxy
                    and not bool(target.get('restore_required'))
                    and allow_reuse_current_proxy
                    and not force_new_proxy_ip
                ):
                    if not current_ip_public:
                        raise RuntimeError('在线原地模式无法确认当前公网 IP，已禁止自动换线')
                    validate_preserved_proxy = bool(
                        config.get('validate_preserved_online_proxy', True)
                    )
                    preserved_proxy_probeable = bool(
                        runtime_active_proxy.get('port')
                        and runtime_active_proxy.get('username')
                        and runtime_active_proxy.get('password')
                        and runtime_active_proxy_ip
                    )
                    preserved_speedtest: Dict[str, Any] = {}
                    if validate_preserved_proxy and preserved_proxy_probeable:
                        preserved_speedtest = await asyncio.to_thread(
                            proxy_helper._speedtest_proxy_sync,
                            {
                                'protocol': str(config.get('proxy_protocol') or 'socks5'),
                                'ip': runtime_active_proxy_ip,
                                'endpoint_host': runtime_active_proxy.get('ip') or runtime_active_proxy_ip,
                                'port': runtime_active_proxy.get('port'),
                                'username': runtime_active_proxy.get('username') or '',
                                'password': runtime_active_proxy.get('password') or '',
                            },
                            min(
                                8.0,
                                self._coerce_float(
                                    config.get('preserved_proxy_test_timeout_seconds'),
                                    5.0,
                                    minimum=1.0,
                                ),
                            ),
                        )
                        preserved_online_proxy_health_failed = not bool(
                            preserved_speedtest.get('speedtest_ok')
                        )
                        if preserved_online_proxy_health_failed:
                            await self._append_task_log(
                                batch_id=batch_id,
                                account_id=account_id,
                                device_id=target.get('device_id'),
                                stage='switch_proxy',
                                status='warning',
                                progress=23,
                                message=(
                                    '在线原地代理已断开，将使用同坑位订单修复代理后继续：'
                                    + str(
                                        preserved_speedtest.get('speedtest_error')
                                        or '代理测速失败'
                                    ).strip()
                                ),
                                payload={
                                    'runtime_proxy_host': runtime_active_proxy_ip,
                                    'runtime_proxy_port': runtime_active_proxy.get('port'),
                                    'speedtest_ok': False,
                                    'speedtest_error': preserved_speedtest.get('speedtest_error'),
                                    'runtime_target': runtime_target,
                                },
                            )
                    if not preserved_online_proxy_health_failed:
                        self._reserve_proxy_ip(owner=owner, proxy_ip=current_ip)
                        return {
                            'ip': current_ip,
                            'previous_proxy_ip': current_ip,
                            'area_name': str(target.get('proxy_region') or '').strip(),
                            'regionName': str(target.get('proxy_region') or '').strip(),
                            'city': self._normalize_proxy_city(target.get('proxy_city') or ''),
                            'match_scope': 'preserved_online_runtime',
                            'source': 'preserved_online_runtime_proxy',
                            'proxy_provider': proxy_provider,
                            'reused_target_current_ip': True,
                            'preserved_online_proxy': True,
                            'speedtest_ok': preserved_speedtest.get('speedtest_ok'),
                            'best_latency_seconds': preserved_speedtest.get('best_latency_seconds'),
                            'best_download_kbps': preserved_speedtest.get('best_download_kbps'),
                            '_fingerprint_sync_ok': True,
                            '_fingerprint_sync_message': '保留在线会话当前代理与现有定位指纹',
                        }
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
                if (
                    runtime_active_proxy_ip
                    and runtime_active_proxy_ip in exclude_proxy_ips
                    and allow_reuse_current_proxy
                    and not force_new_proxy_ip
                    and not preserved_online_proxy_health_failed
                ):
                    exclude_proxy_ips = [item for item in exclude_proxy_ips if item != runtime_active_proxy_ip]
                if preserved_online_proxy_health_failed:
                    for failed_proxy_value in (current_ip, runtime_active_proxy_ip):
                        if failed_proxy_value and failed_proxy_value not in exclude_proxy_ips:
                            exclude_proxy_ips.append(failed_proxy_value)
                fallback_regions = self._normalize_text_list(config.get('fallback_target_region'))
                target_region = str(target.get('proxy_region') or '').strip() or (fallback_regions[0] if fallback_regions else '')
                if not target_region:
                    raise RuntimeError('当前账号缺少历史省份，且未配置 fallback_target_region')
                preferred_city = self._normalize_proxy_city(target.get('proxy_city') or '')
                proxy_target_city = preferred_city
                if proxy_provider == 'benfuip' and preferred_city:
                    benfu_cityid = await asyncio.to_thread(
                        resolve_benfu_cityid,
                        target_cities=[preferred_city],
                        target_regions=[target_region],
                    )
                    if not benfu_cityid:
                        await self._append_task_log(
                            batch_id=batch_id,
                            account_id=account_id,
                            device_id=target.get('device_id'),
                            stage='switch_proxy',
                            status='warning',
                            progress=23,
                            message=f'奔富未支持城市 {preferred_city}，本次按省份 {target_region} 兜底换 IP',
                            payload={
                                'target_region': target_region,
                                'preferred_city': preferred_city,
                                'proxy_provider': proxy_provider,
                            },
                        )
                        proxy_target_city = ''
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
                runtime_proxy_reuse_supported = bool(
                    use_canghai_provider
                    or proxy_provider == 'benfuip'
                    or target.get('restore_required')
                    or runtime_active_proxy.get('port')
                )
                can_reuse_current_order_proxy = bool(
                    use_canghai_provider
                    and allow_reuse_current_proxy
                    and not force_new_proxy_ip
                    and current_ip_public
                    and current_order_proxy_ip
                    and current_ip == current_order_proxy_ip
                )
                can_reuse_runtime_active_proxy = bool(
                    runtime_proxy_reuse_supported
                    and allow_reuse_current_proxy
                    and not force_new_proxy_ip
                    and not preserved_online_proxy_health_failed
                    and runtime_active_proxy_ip
                    and not self._is_private_like_ip(runtime_active_proxy_ip)
                    and runtime_active_proxy_ip not in exclude_proxy_ips
                    and runtime_active_proxy.get('port')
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
                    (use_canghai_provider or bool(target.get('restore_required')))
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
                            'city': proxy_target_city or preferred_city,
                            'match_scope': 'city' if proxy_target_city else 'region',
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
                            'city': proxy_target_city or preferred_city,
                            'match_scope': 'city' if proxy_target_city else 'region',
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
                    'proxy_target_city': [proxy_target_city] if proxy_target_city else [],
                    'proxy_prefer_city_match': bool(proxy_target_city),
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
                    active_slot_order_id = self._active_slot_order_id(
                        runtime_target.get('slot')
                        or runtime_target.get('slot_index')
                        or target.get('slot_index')
                        or target.get('target_index')
                    )
                    proxy_config.update(
                        {
                            'benfuip_proxy_type': str(
                                config.get('benfuip_proxy_type')
                                or config.get('proxy_protocol')
                                or self.settings.BENFUIP_PROXY_TYPE
                                or 'socks5'
                            ).strip().lower(),
                            'benfuip_ipids': [str(active_slot_order_id)] if active_slot_order_id > 0 else await self._resolve_benfuip_ipids(config),
                            'benfuip_live_exchange': bool(
                                config.get('benfuip_live_exchange', False)
                                or preserved_online_proxy_health_failed
                            ),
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
                            'city': proxy_target_city or preferred_city,
                            'match_scope': 'city' if proxy_target_city else 'region',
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
                await asyncio.to_thread(
                    client.set_location,
                    float(lat),
                    float(lon),
                    language,
                    country,
                )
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
        terminal_statuses = {'completed', 'completed_with_failures', 'failed', 'cancelled'}
        progress_percentage = 0
        if status in terminal_statuses:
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
            if status in terminal_statuses:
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

    @classmethod
    async def recover_interrupted_batches(cls, *, limit: int = 10) -> int:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                text(
                    """
                    SELECT batch_id, config
                    FROM batch_tasks
                    WHERE task_type = 'nurture'
                      AND status IN ('pending', 'running')
                    ORDER BY updated_at ASC, created_at ASC
                    LIMIT :limit
                    """
                ),
                {'limit': int(limit)},
            )
            rows = result.fetchall()

        recovered = 0
        for batch_id, config_payload in rows:
            normalized_batch_id = str(batch_id or '').strip()
            if not normalized_batch_id:
                continue
            config = cls._parse_payload(config_payload)
            config = await cls._prepare_recovered_nurture_config(normalized_batch_id, config)
            if cls.schedule_batch_runner(normalized_batch_id, config):
                recovered += 1
        return recovered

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
