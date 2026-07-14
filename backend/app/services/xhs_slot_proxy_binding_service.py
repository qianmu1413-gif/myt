from __future__ import annotations

import asyncio
import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Sequence

from loguru import logger

from app.services.moyunteng_endpoint_resolver import resolve_host_api_config
from app.services.moyunteng_host_api import MoyuntengHostAPI

PROJECT_ROOT = Path(__file__).resolve().parents[3]
CANGHAI_PROXY_CACHE_FILE = PROJECT_ROOT / 'canghaiip_proxies_2026-04-01.json'


class XHSSlotProxyBindingService:
    PROJECT_ROOT = PROJECT_ROOT
    CHECKPOINT_DIR = PROJECT_ROOT / 'run-logs' / 'checkpoints'
    CONFIG_DIR = PROJECT_ROOT / 'configs'
    SCHEDULER_DIR = PROJECT_ROOT / 'run-logs' / 'scheduler'
    RETIRED_BENFU_ORDER_IDS = {
        3172200,
        3174297,
        3174298,
        3174299,
        3174300,
        3174301,
        3174302,
        3271066,
        3283372,
        3285141,
        3285142,
        3285143,
        3352244,
    }

    @staticmethod
    def _normalize_slot(value: Any) -> Optional[int]:
        try:
            slot_value = int(value)
        except Exception:
            return None
        return slot_value if slot_value > 0 else None

    @staticmethod
    def _normalize_order_id(value: Any) -> Optional[int]:
        try:
            order_id = int(value)
        except Exception:
            return None
        return order_id if order_id > 0 else None

    @classmethod
    def is_retired_benfu_order_id(cls, value: Any) -> bool:
        order_id = cls._normalize_order_id(value)
        return bool(order_id and order_id in cls.RETIRED_BENFU_ORDER_IDS)

    @classmethod
    def _is_historical_local_config_path(cls, path: Path) -> bool:
        name = path.name
        lowered = name.lower()
        return (
            '.before_' in lowered
            or lowered.startswith('_tmp')
            or lowered.startswith('tmp_')
            or '_tmp_' in lowered
            or '_test' in lowered
            or 'actual_' in lowered
        )

    @staticmethod
    def _extract_slot_index(item: Dict[str, Any]) -> Optional[int]:
        return XHSSlotProxyBindingService._normalize_slot(
            item.get('slot')
            or item.get('indexNum')
            or item.get('index_num')
            or item.get('target_index')
        )

    @staticmethod
    def _parse_raw_proxy(raw: Any) -> tuple[str, Optional[int], str, str]:
        text = str(raw or '').strip()
        if not text:
            return '', None, '', ''
        parts = text.split(':')
        if len(parts) < 4:
            return '', None, '', ''
        try:
            port = int(parts[1])
        except Exception:
            port = None
        return str(parts[0]).strip(), port, str(parts[2]).strip(), str(parts[3]).strip()

    @classmethod
    def _extract_proxy_key_from_item(cls, item: Dict[str, Any]) -> Optional[tuple[str, int, str, str]]:
        ip = str(
            item.get('s5IP')
            or item.get('proxy_ip')
            or item.get('ip')
            or item.get('host')
            or ''
        ).strip()
        port = item.get('port') or item.get('s5Port') or item.get('proxy_port')
        username = str(
            item.get('username')
            or item.get('user')
            or item.get('s5User')
            or item.get('p_user')
            or ''
        ).strip()
        password = str(
            item.get('password')
            or item.get('pass')
            or item.get('s5Password')
            or item.get('p_pass')
            or ''
        ).strip()
        if not (ip and port and username and password):
            raw_ip, raw_port, raw_user, raw_password = cls._parse_raw_proxy(item.get('raw'))
            ip = ip or raw_ip
            port = port or raw_port
            username = username or raw_user
            password = password or raw_password
        try:
            port_int = int(port)
        except Exception:
            return None
        if not (ip and username and password):
            return None
        return (ip, port_int, username, password)

    @staticmethod
    def _normalize_cloud_name(value: Any) -> str:
        return str(value or '').strip()

    @classmethod
    def _extract_cloud_name(cls, item: Dict[str, Any]) -> str:
        return cls._normalize_cloud_name(
            item.get('cloud_name')
            or item.get('name')
            or item.get('device_name')
        )

    @classmethod
    def _proxy_usage_matches_current(
        cls,
        usage: Dict[str, Any],
        *,
        current_cloud_name: Optional[str] = None,
        current_slot_index: Any = None,
    ) -> bool:
        current_name = cls._normalize_cloud_name(current_cloud_name)
        usage_name = cls._normalize_cloud_name(usage.get('cloud_name'))
        if current_name and usage_name and usage_name == current_name:
            return True

        current_slot = cls._normalize_slot(current_slot_index)
        usage_slot = cls._normalize_slot(usage.get('slot'))
        if current_slot is not None and usage_slot == current_slot:
            return True
        return False

    @classmethod
    def _build_slot_order_map_from_config(cls, config: Optional[Dict[str, Any]]) -> Dict[int, int]:
        bindings = cls._extract_bindings_from_config(config)
        return {
            int(slot): int(binding['order_id'])
            for slot, binding in bindings.items()
            if binding.get('order_id') not in (None, '')
        }

    @classmethod
    def _running_proxy_usage_from_item(
        cls,
        item: Dict[str, Any],
        *,
        slot_order_map: Dict[int, int],
        cache_by_key: Dict[tuple[str, int, str, str], Dict[str, Any]],
        cache_by_ip: Dict[str, list[Dict[str, Any]]],
    ) -> Optional[Dict[str, Any]]:
        if str(item.get('status') or '').strip().lower() != 'running':
            return None

        proxy_ip = str(item.get('s5IP') or item.get('proxy_ip') or '').strip()
        if not proxy_ip:
            return None
        proxy_key = None
        try:
            proxy_port = int(item.get('s5Port') or item.get('proxy_port') or 0)
        except Exception:
            proxy_port = 0
        proxy_username = str(item.get('s5User') or item.get('proxy_username') or '').strip()
        proxy_password = str(item.get('s5Password') or item.get('proxy_password') or '').strip()
        if proxy_port > 0 and proxy_username and proxy_password:
            proxy_key = (proxy_ip, proxy_port, proxy_username, proxy_password)

        slot_index = cls._extract_slot_index(item)
        order_id = slot_order_map.get(slot_index) if slot_index is not None else None
        if order_id is None:
            order_id = cls._match_order_id_from_proxy_record(
                item,
                cache_by_key=cache_by_key,
                cache_by_ip=cache_by_ip,
            )

        port = proxy_key[1] if proxy_key is not None else item.get('s5Port') or item.get('proxy_port')
        username = proxy_key[2] if proxy_key is not None else item.get('s5User') or item.get('proxy_username')
        password = proxy_key[3] if proxy_key is not None else item.get('s5Password') or item.get('proxy_password')
        return {
            'cloud_name': cls._extract_cloud_name(item),
            'slot': slot_index,
            'order_id': order_id,
            'proxy_ip': proxy_ip,
            'proxy_port': port,
            'proxy_username': str(username or '').strip(),
            'proxy_password': str(password or '').strip(),
            'proxy_key': proxy_key,
            'status': str(item.get('status') or '').strip(),
            'raw': item,
        }

    @classmethod
    def load_running_proxy_usages_sync(
        cls,
        *,
        config: Optional[Dict[str, Any]] = None,
        host_api: Optional[MoyuntengHostAPI] = None,
    ) -> list[Dict[str, Any]]:
        close_host_api = False
        active_host_api = host_api
        if active_host_api is None:
            endpoint = resolve_host_api_config()
            active_host_api = MoyuntengHostAPI(
                endpoint.base_url,
                timeout=max(int(endpoint.timeout or 20), 20),
            )
            close_host_api = True
        try:
            payload = active_host_api._request_any_sync("GET", "/android")
            items = MoyuntengHostAPI.extract_items(payload)
            slot_order_map = cls._build_slot_order_map_from_config(config)
            cache_by_key, cache_by_ip = cls._load_proxy_cache_metadata()
            usages: list[Dict[str, Any]] = []
            for item in items:
                if not isinstance(item, dict):
                    continue
                usage = cls._running_proxy_usage_from_item(
                    item,
                    slot_order_map=slot_order_map,
                    cache_by_key=cache_by_key,
                    cache_by_ip=cache_by_ip,
                )
                if usage is not None:
                    usages.append(usage)
            return usages
        finally:
            if close_host_api and active_host_api is not None:
                active_host_api.session.close()

    @classmethod
    async def load_running_proxy_usages(
        cls,
        *,
        config: Optional[Dict[str, Any]] = None,
        host_api: Optional[MoyuntengHostAPI] = None,
    ) -> list[Dict[str, Any]]:
        if host_api is None:
            return await asyncio.to_thread(cls.load_running_proxy_usages_sync, config=config)
        payload = await host_api.list_android_clouds()
        items = MoyuntengHostAPI.extract_items(payload)
        slot_order_map = cls._build_slot_order_map_from_config(config)
        cache_by_key, cache_by_ip = cls._load_proxy_cache_metadata()
        usages: list[Dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            usage = cls._running_proxy_usage_from_item(
                item,
                slot_order_map=slot_order_map,
                cache_by_key=cache_by_key,
                cache_by_ip=cache_by_ip,
            )
            if usage is not None:
                usages.append(usage)
        return usages

    @classmethod
    def filter_foreign_running_proxy_usages(
        cls,
        proxy: Dict[str, Any],
        usages: Sequence[Dict[str, Any]],
        *,
        current_cloud_name: Optional[str] = None,
        current_slot_index: Any = None,
    ) -> list[Dict[str, Any]]:
        if not isinstance(proxy, dict):
            return []
        proxy_key = cls._extract_proxy_key_from_item(proxy)
        proxy_ip = str(proxy.get('ip') or proxy.get('s5IP') or proxy.get('proxy_ip') or '').strip()
        proxy_order_id = cls._normalize_order_id(proxy.get('order_id') or proxy.get('id'))
        conflicts: list[Dict[str, Any]] = []
        for usage in usages:
            if cls._proxy_usage_matches_current(
                usage,
                current_cloud_name=current_cloud_name,
                current_slot_index=current_slot_index,
            ):
                continue
            usage_key = usage.get('proxy_key')
            if proxy_key is not None and usage_key is not None and tuple(usage_key) == proxy_key:
                conflicts.append(dict(usage))
                continue
            usage_order_id = cls._normalize_order_id(usage.get('order_id'))
            if proxy_order_id is not None and usage_order_id == proxy_order_id:
                conflicts.append(dict(usage))
                continue
            if proxy_key is None and usage_key is None and proxy_ip and str(usage.get('proxy_ip') or '').strip() == proxy_ip:
                conflicts.append(dict(usage))
        return conflicts

    @classmethod
    def filter_foreign_running_proxy_ips(
        cls,
        usages: Sequence[Dict[str, Any]],
        *,
        current_cloud_name: Optional[str] = None,
        current_slot_index: Any = None,
    ) -> list[str]:
        result: list[str] = []
        for usage in usages:
            if cls._proxy_usage_matches_current(
                usage,
                current_cloud_name=current_cloud_name,
                current_slot_index=current_slot_index,
            ):
                continue
            ip = str(usage.get('proxy_ip') or '').strip()
            if ip and ip not in result:
                result.append(ip)
        return result

    @staticmethod
    def describe_running_proxy_usages(usages: Sequence[Dict[str, Any]]) -> str:
        parts: list[str] = []
        for usage in usages:
            cloud_name = str(usage.get('cloud_name') or '-').strip() or '-'
            slot = usage.get('slot')
            order_id = usage.get('order_id')
            proxy_ip = str(usage.get('proxy_ip') or '-').strip() or '-'
            parts.append(
                f"{cloud_name}(slot={slot or '-'}, order={order_id or '-'}, ip={proxy_ip})"
            )
        return ", ".join(parts)

    @classmethod
    def _load_proxy_cache_metadata(
        cls,
    ) -> tuple[Dict[tuple[str, int, str, str], Dict[str, Any]], Dict[str, list[Dict[str, Any]]]]:
        by_key: Dict[tuple[str, int, str, str], Dict[str, Any]] = {}
        by_ip: Dict[str, list[Dict[str, Any]]] = {}
        if not CANGHAI_PROXY_CACHE_FILE.exists():
            return by_key, by_ip
        try:
            payload = json.loads(CANGHAI_PROXY_CACHE_FILE.read_text(encoding='utf-8'))
        except Exception:
            return by_key, by_ip
        if not isinstance(payload, list):
            return by_key, by_ip
        for item in payload:
            if not isinstance(item, dict):
                continue
            order_id = cls._normalize_order_id(item.get('order_id'))
            if order_id is None:
                order_id = cls._normalize_order_id(item.get('id'))
            if order_id is None:
                continue
            key = cls._extract_proxy_key_from_item(item)
            ip = str(item.get('ip') or '').strip()
            meta = {
                'order_id': order_id,
                'ip': ip,
                'node_title': item.get('node_title'),
                'status': item.get('status'),
            }
            if key is not None and key not in by_key:
                by_key[key] = meta
            if ip:
                by_ip.setdefault(ip, []).append(meta)
        return by_key, by_ip

    @classmethod
    def _match_order_id_from_proxy_record(
        cls,
        record: Dict[str, Any],
        *,
        cache_by_key: Dict[tuple[str, int, str, str], Dict[str, Any]],
        cache_by_ip: Dict[str, list[Dict[str, Any]]],
    ) -> Optional[int]:
        direct = cls._normalize_order_id(record.get('order_id'))
        if direct is not None:
            return direct
        direct = cls._normalize_order_id(record.get('id'))
        if direct is not None:
            return direct
        key = cls._extract_proxy_key_from_item(record)
        if key is not None:
            meta = cache_by_key.get(key) or {}
            resolved = cls._normalize_order_id(meta.get('order_id'))
            if resolved is not None:
                return resolved
        ip = str(record.get('ip') or record.get('s5IP') or '').strip()
        if ip:
            candidates = [item for item in (cache_by_ip.get(ip) or []) if cls._normalize_order_id(item.get('order_id')) is not None]
            unique_ids = sorted({int(item['order_id']) for item in candidates if item.get('order_id') is not None})
            if len(unique_ids) == 1:
                return unique_ids[0]
        return None

    @classmethod
    def _collect_proxy_records_from_checkpoint(cls, payload: Dict[str, Any]) -> list[Dict[str, Any]]:
        records: list[Dict[str, Any]] = []
        stages = payload.get('stages') or {}
        if not isinstance(stages, dict):
            return records
        for stage_name in ('proxy_assignment', 'final_result', 'prepare_device'):
            stage = stages.get(stage_name) or {}
            if not isinstance(stage, dict):
                continue
            data = stage.get('data') or {}
            if isinstance(data, dict):
                if isinstance(data.get('proxy'), dict):
                    records.append(dict(data.get('proxy') or {}))
                records.append(data)
        return [item for item in records if isinstance(item, dict)]

    @classmethod
    def _load_slot_order_bindings_from_checkpoints(
        cls,
        slot_indexes: Iterable[Any],
        *,
        cache_by_key: Dict[tuple[str, int, str, str], Dict[str, Any]],
        cache_by_ip: Dict[str, list[Dict[str, Any]]],
    ) -> Dict[int, Dict[str, Any]]:
        result: Dict[int, Dict[str, Any]] = {}
        if not cls.CHECKPOINT_DIR.exists():
            return result
        for raw_slot in slot_indexes:
            slot_index = cls._normalize_slot(raw_slot)
            if slot_index is None or slot_index in result:
                continue
            files = sorted(
                cls.CHECKPOINT_DIR.glob(f'register_*slot-{slot_index}*.json'),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )
            for checkpoint_path in files[:12]:
                try:
                    payload = json.loads(checkpoint_path.read_text(encoding='utf-8'))
                except Exception:
                    continue
                for record in cls._collect_proxy_records_from_checkpoint(payload):
                    order_id = cls._match_order_id_from_proxy_record(
                        record,
                        cache_by_key=cache_by_key,
                        cache_by_ip=cache_by_ip,
                    )
                    if order_id is None:
                        continue
                    if cls.is_retired_benfu_order_id(order_id):
                        continue
                    result[slot_index] = {
                        'slot': slot_index,
                        'order_id': order_id,
                        'source': 'recent_checkpoint',
                        'checkpoint_path': str(checkpoint_path),
                        'proxy_ip': str(record.get('ip') or '').strip() or None,
                    }
                    break
                if slot_index in result:
                    break
        return result

    @classmethod
    def _extract_bindings_from_config(cls, config: Optional[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
        result: Dict[int, Dict[str, Any]] = {}
        if not isinstance(config, dict):
            return result
        containers: list[tuple[Any, str]] = [
            (config.get('slot_bindings'), 'config_snapshot'),
        ]
        fresh_cloud = config.get('fresh_cloud')
        if isinstance(fresh_cloud, dict):
            containers.extend(
                [
                    (fresh_cloud.get('slot_bindings'), 'config_snapshot'),
                ]
            )
        containers.extend(
            [
                (config.get('slot_order_bindings'), 'runtime_binding_snapshot'),
            ]
        )
        if isinstance(fresh_cloud, dict):
            containers.extend(
                [
                    (fresh_cloud.get('slot_order_bindings'), 'runtime_binding_snapshot'),
                ]
            )
        for container, source in containers:
            if isinstance(container, dict):
                for raw_slot, raw_order_id in container.items():
                    slot_index = cls._normalize_slot(raw_slot)
                    order_id = cls._normalize_order_id(raw_order_id)
                    if slot_index is None or order_id is None:
                        continue
                    if cls.is_retired_benfu_order_id(order_id):
                        continue
                    result[slot_index] = {
                        'slot': slot_index,
                        'order_id': order_id,
                        'source': source,
                    }
            elif isinstance(container, list):
                for item in container:
                    if not isinstance(item, dict):
                        continue
                    if item.get('enabled') is False or item.get('disabled') is True:
                        continue
                    slot_index = cls._normalize_slot(item.get('slot'))
                    order_id = cls._normalize_order_id(item.get('order_id'))
                    if slot_index is None or order_id is None:
                        continue
                    if cls.is_retired_benfu_order_id(order_id):
                        continue
                    result[slot_index] = {
                        'slot': slot_index,
                        'order_id': order_id,
                        'source': source,
                    }
        return result

    @classmethod
    def _load_slot_order_bindings_from_active_register_config(
        cls,
        slot_indexes: Iterable[Any],
    ) -> Dict[int, Dict[str, Any]]:
        normalized_slots = {
            slot_index
            for slot_index in (cls._normalize_slot(item) for item in slot_indexes)
            if slot_index is not None
        }
        if not normalized_slots:
            return {}
        try:
            from app.services.register_slot_binding_service import collect_register_slot_bindings
        except Exception:
            return {}

        result: Dict[int, Dict[str, Any]] = {}
        try:
            bindings = collect_register_slot_bindings()
        except Exception as exc:  # noqa: BLE001
            logger.warning('读取当前注册坑位订单绑定失败: {}', exc)
            return {}
        for binding in bindings:
            if not isinstance(binding, dict):
                continue
            slot_index = cls._normalize_slot(binding.get('slot'))
            order_id = cls._normalize_order_id(binding.get('order_id'))
            if slot_index is None or slot_index not in normalized_slots or order_id is None:
                continue
            row = dict(binding)
            row['slot'] = slot_index
            row['order_id'] = order_id
            row['source'] = 'active_register_slot_binding'
            result[slot_index] = row
        return result

    @classmethod
    def _load_slot_order_bindings_from_scheduler_summaries(
        cls,
        slot_indexes: Iterable[Any],
    ) -> Dict[int, Dict[str, Any]]:
        normalized_slots = sorted(
            {
                slot_index
                for slot_index in (cls._normalize_slot(item) for item in slot_indexes)
                if slot_index is not None
            }
        )
        if not normalized_slots or not cls.SCHEDULER_DIR.exists():
            return {}

        candidate_files: list[Path] = []
        latest_run_path = cls.SCHEDULER_DIR / 'latest_run.json'
        if latest_run_path.exists():
            candidate_files.append(latest_run_path)
        candidate_files.extend(
            sorted(
                cls.SCHEDULER_DIR.rglob('summary.json'),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )[:160]
        )

        ordered_files: list[Path] = []
        seen_paths: set[str] = set()
        for path in candidate_files:
            normalized_path = str(path.resolve())
            if normalized_path in seen_paths:
                continue
            seen_paths.add(normalized_path)
            ordered_files.append(path)

        result: Dict[int, Dict[str, Any]] = {}
        for summary_path in ordered_files:
            try:
                payload = json.loads(summary_path.read_text(encoding='utf-8'))
            except Exception:
                continue
            updated_at = str(payload.get('updated_at') or payload.get('started_at') or '').strip() or None

            for row in list(payload.get('slots') or []):
                if not isinstance(row, dict):
                    continue
            slot_index = cls._normalize_slot(row.get('slot'))
            if slot_index is None or slot_index not in normalized_slots or slot_index in result:
                continue
            order_id = (
                cls._normalize_order_id(row.get('configured_order_id'))
                or cls._normalize_order_id(row.get('leased_order_id'))
                or cls._normalize_order_id(row.get('order_id'))
            )
            if order_id is None:
                continue
            if cls.is_retired_benfu_order_id(order_id):
                continue
            result[slot_index] = {
                'slot': slot_index,
                'order_id': order_id,
                    'source': 'recent_scheduler_summary',
                    'summary_path': str(summary_path),
                    'scheduler_updated_at': updated_at,
                    'slot_name': str(row.get('name') or '').strip() or None,
                }

            for row in list(((payload.get('proxy_binding_status') or {}).get('bindings') or [])):
                if not isinstance(row, dict):
                    continue
                slot_index = cls._normalize_slot(row.get('slot'))
                if slot_index is None or slot_index not in normalized_slots or slot_index in result:
                    continue
                order_id = cls._normalize_order_id(row.get('order_id'))
                if order_id is None:
                    continue
                if cls.is_retired_benfu_order_id(order_id):
                    continue
                result[slot_index] = {
                    'slot': slot_index,
                    'order_id': order_id,
                    'source': 'recent_scheduler_summary',
                    'summary_path': str(summary_path),
                    'scheduler_updated_at': updated_at,
                }

            if len(result) >= len(normalized_slots):
                break
        return result

    @classmethod
    def _load_slot_order_bindings_from_scheduler_group_summary(
        cls,
        slot_indexes: Iterable[Any],
    ) -> Dict[int, Dict[str, Any]]:
        normalized_slots = sorted(
            {
                slot_index
                for slot_index in (cls._normalize_slot(item) for item in slot_indexes)
                if slot_index is not None
            }
        )
        if len(normalized_slots) < 2 or not cls.SCHEDULER_DIR.exists():
            return {}

        candidate_files: list[Path] = []
        latest_run_path = cls.SCHEDULER_DIR / 'latest_run.json'
        if latest_run_path.exists():
            candidate_files.append(latest_run_path)
        candidate_files.extend(
            sorted(
                cls.SCHEDULER_DIR.rglob('summary.json'),
                key=lambda path: path.stat().st_mtime,
                reverse=True,
            )[:200]
        )

        ordered_files: list[Path] = []
        seen_paths: set[str] = set()
        for path in candidate_files:
            normalized_path = str(path.resolve())
            if normalized_path in seen_paths:
                continue
            seen_paths.add(normalized_path)
            ordered_files.append(path)

        best_score: tuple[int, float] | None = None
        best_result: Dict[int, Dict[str, Any]] = {}
        for summary_path in ordered_files:
            try:
                payload = json.loads(summary_path.read_text(encoding='utf-8'))
            except Exception:
                continue
            updated_at = str(payload.get('updated_at') or payload.get('started_at') or '').strip() or None
            summary_result: Dict[int, Dict[str, Any]] = {}
            for row in list(((payload.get('proxy_binding_status') or {}).get('bindings') or [])):
                if not isinstance(row, dict):
                    continue
                slot_index = cls._normalize_slot(row.get('slot'))
                if slot_index is None or slot_index not in normalized_slots or slot_index in summary_result:
                    continue
                order_id = cls._normalize_order_id(row.get('order_id'))
                if order_id is None:
                    continue
                if cls.is_retired_benfu_order_id(order_id):
                    continue
                summary_result[slot_index] = {
                    'slot': slot_index,
                    'order_id': order_id,
                    'source': 'recent_scheduler_group_summary',
                    'summary_path': str(summary_path),
                    'scheduler_updated_at': updated_at,
                }
            coverage = len(summary_result)
            if coverage < 2:
                continue
            unique_order_ids = {
                int(binding['order_id'])
                for binding in summary_result.values()
                if binding.get('order_id') not in (None, '')
            }
            if len(unique_order_ids) != coverage:
                continue
            score = (coverage, float(summary_path.stat().st_mtime))
            if best_score is None or score > best_score:
                best_score = score
                best_result = summary_result
            if coverage >= len(normalized_slots):
                break
        return best_result

    @classmethod
    def _load_slot_order_bindings_from_local_configs(
        cls,
        slot_indexes: Iterable[Any],
        *,
        strict: bool = True,
    ) -> Dict[int, Dict[str, Any]]:
        normalized_slots = sorted(
            {
                slot_index
                for slot_index in (cls._normalize_slot(item) for item in slot_indexes)
                if slot_index is not None
            }
        )
        if not normalized_slots or not cls.CONFIG_DIR.exists():
            return {}

        counters: Dict[int, Counter[int]] = defaultdict(Counter)
        examples: Dict[tuple[int, int], list[str]] = defaultdict(list)

        for config_path in sorted(cls.CONFIG_DIR.glob('*.json')):
            if cls._is_historical_local_config_path(config_path):
                continue
            try:
                payload = json.loads(config_path.read_text(encoding='utf-8'))
            except Exception:
                continue
            if payload.get('disabled') is True or payload.get('enabled') is False:
                continue
            bindings = cls._extract_bindings_from_config(payload)
            for slot_index, binding in bindings.items():
                if slot_index not in normalized_slots:
                    continue
                order_id = cls._normalize_order_id(binding.get('order_id'))
                if order_id is None:
                    continue
                if cls.is_retired_benfu_order_id(order_id):
                    continue
                counters[slot_index][order_id] += 1
                example_key = (slot_index, order_id)
                if len(examples[example_key]) < 3:
                    examples[example_key].append(str(config_path))

        resolved: Dict[int, Dict[str, Any]] = {}
        for slot_index in normalized_slots:
            counter = counters.get(slot_index)
            if not counter:
                continue
            unique_order_ids = sorted(counter)
            if len(unique_order_ids) == 1:
                order_id = unique_order_ids[0]
                resolved[slot_index] = {
                    'slot': slot_index,
                    'order_id': order_id,
                    'source': 'local_config_unique',
                    'config_paths': examples.get((slot_index, order_id), []),
                }
            else:
                details = {order_id: counter[order_id] for order_id in unique_order_ids}
                message = f"slot {slot_index} has ambiguous local config order bindings: {details}"
                if strict:
                    raise RuntimeError(message)
                logger.warning(message)
        return resolved

    @classmethod
    def resolve_slot_order_id_from_local_artifacts(
        cls,
        slot_index: Any,
        *,
        config: Optional[Dict[str, Any]] = None,
        strict: bool = True,
    ) -> Optional[Dict[str, Any]]:
        normalized_slot = cls._normalize_slot(slot_index)
        if normalized_slot is None:
            return None
        explicit = cls._extract_bindings_from_config(config)
        if normalized_slot in explicit:
            return dict(explicit[normalized_slot])
        active_config = cls._load_slot_order_bindings_from_active_register_config([normalized_slot])
        if normalized_slot in active_config:
            return dict(active_config[normalized_slot])
        if strict:
            multi = cls._load_slot_order_bindings_from_scheduler_group_summary([normalized_slot])
            if normalized_slot in multi:
                return dict(multi[normalized_slot])
        cache_by_key, cache_by_ip = cls._load_proxy_cache_metadata()
        from_checkpoints = cls._load_slot_order_bindings_from_checkpoints(
            [normalized_slot],
            cache_by_key=cache_by_key,
            cache_by_ip=cache_by_ip,
        )
        if normalized_slot in from_checkpoints:
            return dict(from_checkpoints[normalized_slot])
        from_scheduler = cls._load_slot_order_bindings_from_scheduler_summaries([normalized_slot])
        if normalized_slot in from_scheduler:
            return dict(from_scheduler[normalized_slot])
        from_local_configs = cls._load_slot_order_bindings_from_local_configs([normalized_slot], strict=strict)
        if normalized_slot in from_local_configs:
            return dict(from_local_configs[normalized_slot])
        return None

    @classmethod
    async def _load_slot_order_bindings_from_host_inventory(
        cls,
        slot_indexes: Iterable[Any],
        *,
        cache_by_key: Dict[tuple[str, int, str, str], Dict[str, Any]],
        cache_by_ip: Dict[str, list[Dict[str, Any]]],
    ) -> Dict[int, Dict[str, Any]]:
        normalized_slots = sorted(
            {
                slot_index
                for slot_index in (cls._normalize_slot(item) for item in slot_indexes)
                if slot_index is not None
            }
        )
        if not normalized_slots:
            return {}

        result: Dict[int, Dict[str, Any]] = {}
        endpoint = resolve_host_api_config()
        host_api = MoyuntengHostAPI(
            endpoint.base_url,
            timeout=max(int(endpoint.timeout or 20), 20),
        )
        try:
            try:
                payload = await host_api.list_android_clouds()
            except Exception as exc:
                logger.warning(
                    'resolve_slot_order_bindings host inventory unavailable: pending_slots={} error={}',
                    normalized_slots,
                    exc,
                )
                return {}

            inventory_items = list(MoyuntengHostAPI.extract_items(payload))
            inventory_items.sort(
                key=lambda item: 0 if str(item.get('status') or '').strip().lower() == 'running' else 1
            )
            for item in inventory_items:
                if not isinstance(item, dict):
                    continue
                slot_index = cls._extract_slot_index(item)
                if slot_index is None or slot_index not in normalized_slots or slot_index in result:
                    continue
                order_id = cls._match_order_id_from_proxy_record(
                    item,
                    cache_by_key=cache_by_key,
                    cache_by_ip=cache_by_ip,
                )
                if order_id is None:
                    continue
                if cls.is_retired_benfu_order_id(order_id):
                    continue
                result[slot_index] = {
                    'slot': slot_index,
                    'order_id': order_id,
                    'source': 'host_inventory',
                    'cloud_name': str(item.get('name') or '').strip() or None,
                    'proxy_ip': str(item.get('s5IP') or '').strip() or None,
                    'inventory_status': str(item.get('status') or '').strip() or None,
                }
        finally:
            await host_api.close()
        return result

    @classmethod
    async def resolve_slot_order_bindings(
        cls,
        slot_indexes: Iterable[Any],
        *,
        config: Optional[Dict[str, Any]] = None,
    ) -> Dict[int, Dict[str, Any]]:
        normalized_slots = sorted(
            {
                slot_index
                for slot_index in (cls._normalize_slot(item) for item in slot_indexes)
                if slot_index is not None
            }
        )
        if not normalized_slots:
            return {}

        explicit = cls._extract_bindings_from_config(config)
        resolved = {
            slot_index: dict(binding)
            for slot_index, binding in explicit.items()
            if slot_index in normalized_slots
        }
        pending_slots = [slot for slot in normalized_slots if slot not in resolved]
        if pending_slots:
            resolved.update(cls._load_slot_order_bindings_from_active_register_config(pending_slots))
            pending_slots = [slot for slot in normalized_slots if slot not in resolved]
        cache_by_key, cache_by_ip = cls._load_proxy_cache_metadata()
        if pending_slots:
            resolved.update(cls._load_slot_order_bindings_from_scheduler_group_summary(pending_slots))
            pending_slots = [slot for slot in normalized_slots if slot not in resolved]
        if pending_slots:
            resolved.update(
                cls._load_slot_order_bindings_from_checkpoints(
                    pending_slots,
                    cache_by_key=cache_by_key,
                    cache_by_ip=cache_by_ip,
                )
            )
            pending_slots = [slot for slot in normalized_slots if slot not in resolved]
        if pending_slots:
            resolved.update(cls._load_slot_order_bindings_from_scheduler_summaries(pending_slots))
            pending_slots = [slot for slot in normalized_slots if slot not in resolved]

        if pending_slots:
            resolved.update(cls._load_slot_order_bindings_from_local_configs(pending_slots, strict=True))
            pending_slots = [slot for slot in normalized_slots if slot not in resolved]

        if pending_slots:
            resolved.update(
                await cls._load_slot_order_bindings_from_host_inventory(
                    pending_slots,
                    cache_by_key=cache_by_key,
                    cache_by_ip=cache_by_ip,
                )
            )
        return {
            slot_index: dict(binding)
            for slot_index, binding in resolved.items()
            if slot_index in normalized_slots
        }
