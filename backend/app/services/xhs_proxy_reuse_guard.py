from __future__ import annotations

import ipaddress
import json
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


class XHSProxyReuseGuard:
    """跨云机代理 IP 复用守卫。"""

    _CHECKPOINT_DIR = Path(__file__).resolve().parents[3] / 'run-logs' / 'checkpoints'
    _checkpoint_cache_signature: Optional[tuple[int, int]] = None
    _checkpoint_cache_owner_map: Dict[str, Set[str]] = {}
    _observation_cache_expires_at: float = 0.0
    _observation_cache_owner_map: Dict[str, Set[str]] = {}
    _OBSERVATION_CACHE_TTL_SECONDS = 20.0

    @staticmethod
    def _clean_text(value: Any) -> str:
        return str(value or '').strip()

    @classmethod
    def _is_proxy_ip(cls, value: Any) -> bool:
        text_value = cls._clean_text(value)
        if not text_value:
            return False
        try:
            parsed = ipaddress.ip_address(text_value)
        except ValueError:
            return False
        return not (parsed.is_loopback or parsed.is_multicast or parsed.is_unspecified)

    @classmethod
    def _parse_payload_json(cls, value: Any) -> Dict[str, Any]:
        if isinstance(value, dict):
            return value
        text_value = cls._clean_text(value)
        if not text_value:
            return {}
        try:
            parsed = json.loads(text_value)
        except Exception:
            return {}
        return parsed if isinstance(parsed, dict) else {}

    @classmethod
    def _append_proxy_ip(cls, bucket: List[str], value: Any) -> None:
        ip_value = cls._clean_text(value)
        if cls._is_proxy_ip(ip_value) and ip_value not in bucket:
            bucket.append(ip_value)

    @classmethod
    def _extract_proxy_ips_from_payload(cls, payload: Dict[str, Any]) -> List[str]:
        proxy_ips: List[str] = []
        for key in ('proxy_ip', 'previous_proxy_ip', 'account_current_ip', 'device_proxy_ip'):
            cls._append_proxy_ip(proxy_ips, payload.get(key))
        for nested_key in ('selected_proxy', 'proxy'):
            nested = payload.get(nested_key)
            if not isinstance(nested, dict):
                continue
            cls._append_proxy_ip(proxy_ips, nested.get('ip'))
            cls._append_proxy_ip(proxy_ips, nested.get('previous_proxy_ip'))
        return proxy_ips

    @classmethod
    def _build_owner_tokens(
        cls,
        *,
        device_id: Optional[int] = None,
        cloud_instance_id: Optional[int] = None,
        cloud_name: Optional[str] = None,
    ) -> Set[str]:
        tokens: Set[str] = set()
        if device_id not in (None, ''):
            try:
                tokens.add(f'device:{int(device_id)}')
            except Exception:
                pass
        if cloud_instance_id not in (None, ''):
            try:
                tokens.add(f'cloud_instance:{int(cloud_instance_id)}')
            except Exception:
                pass
        cloud_name_text = cls._clean_text(cloud_name)
        if cloud_name_text:
            tokens.add(f'cloud_name:{cloud_name_text}')
        return tokens

    @classmethod
    def _matches_current_owner(
        cls,
        owners: Set[str],
        *,
        current_device_id: Optional[int] = None,
        current_cloud_instance_id: Optional[int] = None,
        current_cloud_name: Optional[str] = None,
    ) -> bool:
        if not owners:
            return False
        owner_buckets: Dict[str, Set[str]] = {
            'device': set(),
            'cloud_instance': set(),
            'cloud_name': set(),
        }
        for item in owners:
            prefix, _, value = str(item).partition(':')
            if prefix in owner_buckets and value:
                owner_buckets[prefix].add(value)

        matched = False
        if current_cloud_instance_id not in (None, ''):
            current_value = str(int(current_cloud_instance_id))
            bucket = owner_buckets['cloud_instance']
            if bucket and bucket != {current_value}:
                return False
            if current_value in bucket:
                matched = True
        if cls._clean_text(current_cloud_name):
            current_value = cls._clean_text(current_cloud_name)
            bucket = owner_buckets['cloud_name']
            if bucket and bucket != {current_value}:
                return False
            if current_value in bucket:
                matched = True
        if current_device_id not in (None, ''):
            current_value = str(int(current_device_id))
            bucket = owner_buckets['device']
            if bucket and bucket != {current_value}:
                return False
            if current_value in bucket:
                matched = True
        return matched

    @classmethod
    def _checkpoint_signature(cls) -> tuple[int, int]:
        if not cls._CHECKPOINT_DIR.exists():
            return (0, 0)
        items = list(cls._CHECKPOINT_DIR.glob('register_*.json'))
        if not items:
            return (0, 0)
        return (
            len(items),
            max(int(item.stat().st_mtime_ns) for item in items),
        )

    @classmethod
    def _checkpoint_owner_map(cls) -> Dict[str, Set[str]]:
        signature = cls._checkpoint_signature()
        if signature == cls._checkpoint_cache_signature:
            return {
                ip: set(owners)
                for ip, owners in cls._checkpoint_cache_owner_map.items()
            }

        owner_map: Dict[str, Set[str]] = {}
        if cls._CHECKPOINT_DIR.exists():
            for path in cls._CHECKPOINT_DIR.glob('register_*.json'):
                try:
                    payload = json.loads(path.read_text(encoding='utf-8'))
                except Exception:
                    continue
                stages = payload.get('stages') or {}
                proxy = (
                    (((stages.get('final_result') or {}).get('data')) or {}).get('proxy')
                    or (((stages.get('proxy_assignment') or {}).get('data')) or {})
                )
                proxy_ips: List[str] = []
                cls._append_proxy_ip(proxy_ips, (proxy or {}).get('ip'))
                cls._append_proxy_ip(proxy_ips, (proxy or {}).get('previous_proxy_ip'))
                if not proxy_ips:
                    continue
                target = payload.get('target') or {}
                cloud = target.get('cloud') or {}
                owners = cls._build_owner_tokens(
                    cloud_name=cloud.get('name'),
                )
                filename_match = re.search(r'-device-(\d+)', path.name)
                if filename_match:
                    owners.update(cls._build_owner_tokens(device_id=int(filename_match.group(1))))
                for ip_value in proxy_ips:
                    owner_map.setdefault(ip_value, set()).update(owners)

        cls._checkpoint_cache_signature = signature
        cls._checkpoint_cache_owner_map = {
            ip: set(owners)
            for ip, owners in owner_map.items()
        }
        return {
            ip: set(owners)
            for ip, owners in owner_map.items()
        }

    @classmethod
    async def _observation_owner_map(cls, db: Optional[AsyncSession]) -> Dict[str, Set[str]]:
        if db is None:
            return {}
        now = time.monotonic()
        if now < cls._observation_cache_expires_at:
            return {
                ip: set(owners)
                for ip, owners in cls._observation_cache_owner_map.items()
            }
        result = await db.execute(
            text(
                """
                SELECT source, observed_ip, device_id, cloud_instance_id, payload_json
                FROM account_profile_observations
                WHERE (
                    observed_ip IS NOT NULL AND observed_ip != ''
                ) OR payload_json IS NOT NULL
                """
            )
        )
        owner_map: Dict[str, Set[str]] = {}
        for source, observed_ip, device_id, cloud_instance_id, payload_json in result.fetchall():
            source_text = cls._clean_text(source).lower()
            payload = cls._parse_payload_json(payload_json)
            proxy_ips = cls._extract_proxy_ips_from_payload(payload)
            if not proxy_ips and 'proxy' in source_text:
                cls._append_proxy_ip(proxy_ips, observed_ip)
            if not proxy_ips:
                continue
            owners = cls._build_owner_tokens(
                device_id=device_id,
                cloud_instance_id=cloud_instance_id,
            )
            for ip_value in proxy_ips:
                owner_map.setdefault(ip_value, set()).update(owners)
        cls._observation_cache_owner_map = {
            ip: set(owners)
            for ip, owners in owner_map.items()
        }
        cls._observation_cache_expires_at = now + cls._OBSERVATION_CACHE_TTL_SECONDS
        return {
            ip: set(owners)
            for ip, owners in owner_map.items()
        }

    @classmethod
    async def build_excluded_ips(
        cls,
        *,
        db: Optional[AsyncSession] = None,
        current_device_id: Optional[int] = None,
        current_cloud_instance_id: Optional[int] = None,
        current_cloud_name: Optional[str] = None,
        base_excludes: Optional[List[str]] = None,
    ) -> List[str]:
        excluded: List[str] = []
        merged_owner_map: Dict[str, Set[str]] = {}
        for source in (cls._checkpoint_owner_map(), await cls._observation_owner_map(db)):
            for ip_value, owners in source.items():
                merged_owner_map.setdefault(ip_value, set()).update(owners)

        for ip_value, owners in merged_owner_map.items():
            if cls._matches_current_owner(
                owners,
                current_device_id=current_device_id,
                current_cloud_instance_id=current_cloud_instance_id,
                current_cloud_name=current_cloud_name,
            ):
                continue
            if ip_value not in excluded:
                excluded.append(ip_value)

        for item in base_excludes or []:
            ip_value = cls._clean_text(item)
            if cls._is_proxy_ip(ip_value) and ip_value not in excluded:
                excluded.append(ip_value)
        return excluded

    @classmethod
    def build_excluded_ips_sync(
        cls,
        *,
        current_device_id: Optional[int] = None,
        current_cloud_instance_id: Optional[int] = None,
        current_cloud_name: Optional[str] = None,
        base_excludes: Optional[List[str]] = None,
    ) -> List[str]:
        excluded: List[str] = []
        for ip_value, owners in cls._checkpoint_owner_map().items():
            if cls._matches_current_owner(
                owners,
                current_device_id=current_device_id,
                current_cloud_instance_id=current_cloud_instance_id,
                current_cloud_name=current_cloud_name,
            ):
                continue
            if ip_value not in excluded:
                excluded.append(ip_value)
        for item in base_excludes or []:
            ip_value = cls._clean_text(item)
            if cls._is_proxy_ip(ip_value) and ip_value not in excluded:
                excluded.append(ip_value)
        return excluded
