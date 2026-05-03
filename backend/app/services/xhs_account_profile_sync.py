from __future__ import annotations

import asyncio
import hashlib
import re
import socket
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from loguru import logger
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models.account import Account, AccountStatus
from app.models.device import Device
from app.services.account_manager import AccountManager
from app.services.account_profile_observation_service import AccountProfileObservationService
from app.services.device_manager import DeviceManager
from app.services.moyunteng_endpoint_resolver import resolve_device_host
from app.services.xhs_message_center import XHSMessageCenterService
from app.services.xhs_readonly_scan import XHSReadonlyScanService

DEVICE_API_PRECHECK_TIMEOUT_SECONDS = 2.5
AUTO_CREATED_REMARK = "系统自动同步创建（只读资料）"
AUTO_CREATED_TAGS = ["auto_synced", "readonly_profile"]
AUTO_SYNC_PLACEHOLDER_PASSWORD = "__readonly_profile_sync__"


class XHSAccountProfileSyncService:
    _sync_lock = asyncio.Lock()
    _auto_discovery_lock = asyncio.Lock()
    _auto_discovery_pending_device_ids: set[int] = set()
    _auto_discovery_task: Optional[asyncio.Task] = None
    _auto_discovery_last_started_at: dict[int, float] = {}

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _as_utc(value: Optional[datetime]) -> Optional[datetime]:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @staticmethod
    def _is_placeholder_phone(value: Any) -> bool:
        text = str(value or "").strip()
        return bool(text) and text.startswith("xa") and len(text) <= 20

    @classmethod
    def _match_priority(cls, account: Account, device: Device) -> tuple[int, int, int, float, int]:
        updated_at = cls._as_utc(getattr(account, "updated_at", None))
        return (
            1 if getattr(account, "device_id", None) == device.id else 0,
            1 if not bool(getattr(account, "is_auto_created", False)) else 0,
            1 if getattr(account, "phone", None) and not cls._is_placeholder_phone(account.phone) else 0,
            updated_at.timestamp() if updated_at else 0.0,
            int(getattr(account, "id", 0) or 0),
        )

    @classmethod
    def _build_client(cls, device_payload: dict[str, Any]) -> Any:
        dummy = type("DevicePayload", (), device_payload)
        settings = get_settings()
        timeout = int(getattr(settings, "XHS_MESSAGE_DEVICE_REQUEST_TIMEOUT_SECONDS", 8) or 8)
        return DeviceManager.get_api_client(dummy, timeout=max(timeout, 3))

    @classmethod
    def _is_device_api_reachable(cls, device_payload: dict[str, Any]) -> bool:
        host = str(device_payload.get("ip_address") or "").strip()
        port = device_payload.get("port")
        if not host or not port:
            return False
        try:
            host = resolve_device_host(host, int(port))
        except Exception:
            host = str(host or "").strip()
        try:
            with socket.create_connection((host, int(port)), timeout=DEVICE_API_PRECHECK_TIMEOUT_SECONDS):
                return True
        except Exception:
            return False

    @classmethod
    def _extract_internal_session_user_id_hint(cls, local_files: list[str]) -> Optional[str]:
        candidate_names = {
            "login_user_info_kv",
            "com.xingin.xhs",
        }
        for raw_path in local_files or []:
            try:
                path = str(raw_path or "").strip()
            except Exception:
                path = ""
            if not path:
                continue
            name = path.rsplit("/", 1)[-1]
            if name not in candidate_names:
                continue
            try:
                texts = XHSReadonlyScanService.read_text_candidates_from_local_file(Path(path))
            except Exception:
                texts = []
            for text in texts:
                for pattern in (
                    r'"userId"\s*:\s*"([0-9a-f]{24})"',
                    r'"userid"\s*:\s*"([0-9a-f]{24})"',
                    r"login_user_id_key[^\n\r]{0,64}([0-9a-f]{24})",
                ):
                    match = re.search(pattern, text, flags=re.IGNORECASE)
                    if not match:
                        continue
                    user_id = str(match.group(1) or "").strip().lower()
                    if XHSReadonlyScanService.is_hex_owner_uid(user_id):
                        return user_id
        return None

    @classmethod
    def _append_missing_profile_warning(
        cls,
        *,
        warnings: list[str],
        local_files: list[str],
        owner_profile: dict[str, Any],
    ) -> list[str]:
        merged = list(warnings or [])
        internal_user_id = cls._extract_internal_session_user_id_hint(local_files)
        if internal_user_id:
            merged.append(
                f"仅检测到内部 session userId（{internal_user_id}），未写入昵称/小红书号/头像"
            )
            merged.append("建议先让小红书进入“我”页并加载个人资料，再重新同步")
            return list(dict.fromkeys(item for item in merged if item))
        merged.append("未提取到可回填的账号资料")
        return list(dict.fromkeys(item for item in merged if item))

    @staticmethod
    def _normalize_tags(value: Any) -> list[str]:
        if isinstance(value, dict):
            bucket = [
                value.get("category_label"),
                *(value.get("custom_categories") or []),
                *(value.get("category_tags") or []),
            ]
            return AccountManager._normalize_tags([item for item in bucket if item not in (None, "")])
        return AccountManager._normalize_tags(value)

    @classmethod
    def _merge_tags(cls, *groups: Any) -> list[str]:
        merged: list[str] = []
        for group in groups:
            for item in cls._normalize_tags(group):
                if item not in merged:
                    merged.append(item)
        return merged

    @staticmethod
    def _is_xhs_avatar_reference(value: Optional[str]) -> bool:
        text = str(value or "").strip().lower()
        if not text:
            return False
        return any(
            token in text
            for token in (
                "xhscdn.com/avatar/",
                "rednotecdn.com/avatar/",
                "/message-assets/message-center/remote-avatars/",
                "/run-logs/message-center/remote-avatars/",
            )
        )

    @staticmethod
    def _is_avatar_candidate_path(value: Optional[str]) -> bool:
        text = str(value or "").strip().lower()
        return bool(text) and "/avatar-candidates/" in text

    @classmethod
    def _normalize_owner_avatar_profile(cls, owner_profile: dict[str, Any]) -> dict[str, Any]:
        normalized = dict(owner_profile or {})
        avatar_url = str(normalized.get("owner_avatar_url") or "").strip() or None
        avatar_local_path = str(normalized.get("owner_avatar_local_path") or "").strip() or None

        if cls._is_avatar_candidate_path(avatar_url):
            avatar_url = None
        if cls._is_avatar_candidate_path(avatar_local_path):
            avatar_local_path = None

        if avatar_url:
            cached_url, cached_local_path = XHSMessageCenterService._cache_remote_avatar(avatar_url)
            if cached_url or cached_local_path:
                avatar_url = cached_url or avatar_url
                avatar_local_path = cached_local_path or avatar_local_path

        if avatar_url and not cls._is_xhs_avatar_reference(avatar_url):
            avatar_local_public = XHSMessageCenterService._local_asset_to_public_url(avatar_local_path)
            if avatar_local_public and cls._is_xhs_avatar_reference(avatar_local_public):
                avatar_url = avatar_local_public
            elif avatar_local_path and cls._is_xhs_avatar_reference(avatar_local_path):
                avatar_url = XHSMessageCenterService._local_asset_to_public_url(avatar_local_path) or avatar_url
            else:
                avatar_url = None

        if avatar_local_path and not cls._is_xhs_avatar_reference(avatar_local_path):
            avatar_local_path = None

        normalized["owner_avatar_url"] = avatar_url
        normalized["owner_avatar_local_path"] = avatar_local_path
        return normalized

    @staticmethod
    def _is_hex_owner_uid(value: Optional[str]) -> bool:
        text = str(value or "").strip().lower()
        return bool(text) and len(text) == 24 and all(ch in "0123456789abcdef" for ch in text)

    @staticmethod
    def _is_numeric_owner_uid(value: Optional[str]) -> bool:
        text = str(value or "").strip()
        return text.isdigit() and 5 <= len(text) <= 20

    @classmethod
    def _clean_uid(cls, value: Any) -> Optional[str]:
        text = str(value or "").strip()
        return text or None

    @classmethod
    def _observed_numeric_owner_uid(cls, owner_profile: dict[str, Any]) -> Optional[str]:
        owner_red_id = cls._clean_uid(owner_profile.get("owner_red_id"))
        if cls._is_numeric_owner_uid(owner_red_id):
            return owner_red_id
        owner_user_id = cls._clean_uid(owner_profile.get("owner_user_id"))
        if cls._is_numeric_owner_uid(owner_user_id):
            return owner_user_id
        return None

    @classmethod
    def _observed_internal_owner_uid(cls, owner_profile: dict[str, Any]) -> Optional[str]:
        owner_internal_user_id = cls._clean_uid(owner_profile.get("owner_internal_user_id"))
        if cls._is_hex_owner_uid(owner_internal_user_id):
            return owner_internal_user_id
        owner_user_id = cls._clean_uid(owner_profile.get("owner_user_id"))
        if cls._is_hex_owner_uid(owner_user_id):
            return owner_user_id
        return None

    @classmethod
    def _owner_uid_candidates(cls, owner_profile: dict[str, Any], *, include_internal: bool = True) -> list[str]:
        candidates: list[str] = []
        for value in (
            cls._observed_numeric_owner_uid(owner_profile),
            cls._clean_uid(owner_profile.get("owner_user_id")),
            cls._observed_internal_owner_uid(owner_profile) if include_internal else None,
        ):
            if value and value not in candidates:
                candidates.append(value)
        return candidates

    @classmethod
    def _profile_confidence_score(cls, owner_profile: dict[str, Any]) -> int:
        score = 0
        owner_user_id = owner_profile.get("owner_user_id")
        owner_red_id = owner_profile.get("owner_red_id")
        owner_name = str(owner_profile.get("owner_name") or "").strip()
        owner_avatar_url = owner_profile.get("owner_avatar_url")
        owner_avatar_local_path = owner_profile.get("owner_avatar_local_path")

        if cls._is_numeric_owner_uid(owner_red_id):
            score += 2
        if cls._is_hex_owner_uid(owner_user_id):
            score += 2
        elif cls._is_numeric_owner_uid(owner_user_id):
            score += 1

        if owner_name:
            score += 1

        if cls._is_xhs_avatar_reference(owner_avatar_url):
            score += 2
        elif cls._is_xhs_avatar_reference(owner_avatar_local_path):
            score += 2
        elif owner_avatar_url or owner_avatar_local_path:
            score += 1

        return score

    @classmethod
    def _is_syncable_profile(cls, owner_profile: dict[str, Any]) -> bool:
        score = cls._profile_confidence_score(owner_profile)
        if score < 2:
            return False
        owner_name = str(owner_profile.get("owner_name") or "").strip()
        has_avatar = cls._is_xhs_avatar_reference(owner_profile.get("owner_avatar_url")) or cls._is_xhs_avatar_reference(
            owner_profile.get("owner_avatar_local_path")
        )
        owner_red_id = cls._observed_numeric_owner_uid(owner_profile)
        if owner_red_id and has_avatar:
            return True
        if cls._is_hex_owner_uid(owner_profile.get("owner_user_id")):
            if owner_name or has_avatar:
                return True
            return bool(owner_profile.get("login_confirmed"))
        if has_avatar:
            return True
        return bool(owner_name and cls._is_numeric_owner_uid(owner_profile.get("owner_user_id")))

    @classmethod
    async def _load_target_devices(cls, device_id: Optional[int] = None) -> list[dict[str, Any]]:
        async with AsyncSessionLocal() as db:
            if device_id is not None:
                result = await db.execute(select(Device).where(Device.id == device_id))
                devices = result.scalars().all()
            else:
                devices = await DeviceManager.resolve_active_runtime_devices(db)
                if not devices:
                    result = await db.execute(select(Device))
                    devices = result.scalars().all()

            selected: list[dict[str, Any]] = []
            for device in devices:
                if not device.ip_address or not device.port:
                    continue
                selected.append(
                    {
                        "id": device.id,
                        "device_id": device.device_id,
                        "device_name": device.device_name,
                        "ip_address": device.ip_address,
                        "port": device.port,
                        "api_version": device.api_version,
                        "v3_bridged_mode": bool(getattr(device, "v3_bridged_mode", False)),
                        "status": getattr(device.status, "value", str(device.status)).lower(),
                        "current_account_id": device.current_account_id,
                        "proxy_region": device.proxy_region,
                        "sim_phone": device.sim_phone,
                    }
                )
            return selected

    @classmethod
    def _extract_profile_snapshot(cls, device_payload: dict[str, Any]) -> dict[str, Any]:
        remote_export_dir = f"/sdcard/Download/moyunteng_account_profile/{device_payload['id']}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        owner_profile = {
            "owner_name": None,
            "owner_user_id": None,
            "owner_red_id": None,
            "owner_internal_user_id": None,
            "owner_avatar_url": None,
            "owner_avatar_local_path": None,
        }
        if not cls._is_device_api_reachable(device_payload):
            readonly_result = XHSReadonlyScanService.collect_cached_device_artifacts(
                device_id=int(device_payload["id"]),
                initial_owner_profile=owner_profile,
                include_databases=True,
            )
            owner_profile = readonly_result.owner_profile
            if readonly_result.db_paths:
                try:
                    snapshot = XHSMessageCenterService._build_snapshot_from_readonly_result(
                        device_id=int(device_payload["id"]),
                        mode="full",
                        owner_profile=owner_profile,
                        readonly_result=readonly_result,
                        client=None,
                    )
                    owner_profile = snapshot.get("owner_profile") or owner_profile
                except Exception:
                    pass
            owner_profile = cls._normalize_owner_avatar_profile(owner_profile)
            has_profile = any(
                owner_profile.get(key)
                for key in ("owner_name", "owner_user_id", "owner_red_id", "owner_avatar_url", "owner_avatar_local_path")
            )
            warnings = list(readonly_result.warnings)
            if not has_profile:
                warnings = cls._append_missing_profile_warning(
                    warnings=warnings,
                    local_files=readonly_result.local_files,
                    owner_profile=owner_profile,
                )
            elif not cls._is_syncable_profile(owner_profile):
                warnings.append("提取到的资料可信度不足，已跳过账号回填")
                has_profile = False
            return {
                "success": has_profile,
                "device_id": device_payload["id"],
                "device_name": device_payload.get("device_name"),
                "owner_profile": owner_profile,
                "warnings": warnings,
                "stats": readonly_result.stats,
                "local_files": readonly_result.local_files,
            }

        client = None
        try:
            client = cls._build_client(device_payload)
            readonly_result = XHSReadonlyScanService.collect_device_artifacts(
                client,
                device_id=int(device_payload["id"]),
                remote_export_dir=remote_export_dir,
                initial_owner_profile=owner_profile,
                include_databases=False,
            )
            owner_profile = cls._normalize_owner_avatar_profile(readonly_result.owner_profile)
            live_snapshot = {
                "owner_profile": owner_profile,
                "conversations": [],
                "messages": [],
            }
            if (not owner_profile.get("owner_name")) or (not cls._is_syncable_profile(owner_profile)):
                cached_result = XHSReadonlyScanService.collect_cached_device_artifacts(
                    device_id=int(device_payload["id"]),
                    initial_owner_profile=owner_profile,
                    include_databases=True,
                )
                cached_snapshot = XHSMessageCenterService._build_snapshot_from_readonly_result(
                    device_id=int(device_payload["id"]),
                    mode="full",
                    owner_profile=owner_profile,
                    readonly_result=cached_result,
                    client=None,
                )
                if XHSMessageCenterService._snapshot_score(cached_snapshot) > XHSMessageCenterService._snapshot_score(live_snapshot):
                    owner_profile = cls._normalize_owner_avatar_profile(cached_snapshot.get("owner_profile") or owner_profile)
                    readonly_result = cached_result
                    warnings = list(dict.fromkeys([*(cached_result.warnings or []), "实时读取到的资料不足，已回退使用本地缓存"]))
                else:
                    warnings = list(readonly_result.warnings)
            else:
                warnings = list(readonly_result.warnings)
            owner_profile = cls._normalize_owner_avatar_profile(owner_profile)
            has_profile = any(
                owner_profile.get(key)
                for key in ("owner_name", "owner_user_id", "owner_red_id", "owner_avatar_url", "owner_avatar_local_path")
            )
            if not has_profile:
                warnings = cls._append_missing_profile_warning(
                    warnings=warnings,
                    local_files=readonly_result.local_files,
                    owner_profile=owner_profile,
                )
            elif not cls._is_syncable_profile(owner_profile):
                warnings.append("提取到的资料可信度不足，已跳过账号回填")
                has_profile = False
            return {
                "success": has_profile,
                "device_id": device_payload["id"],
                "device_name": device_payload.get("device_name"),
                "owner_profile": owner_profile,
                "warnings": warnings,
                "stats": readonly_result.stats,
                "local_files": readonly_result.local_files,
            }
        except Exception as exc:
            return {
                "success": False,
                "device_id": device_payload["id"],
                "device_name": device_payload.get("device_name"),
                "owner_profile": owner_profile,
                "warnings": [str(exc)],
                "stats": {},
                "local_files": [],
            }
        finally:
            if client:
                try:
                    client.close()
                except Exception:
                    pass

    @classmethod
    async def _get_current_account(cls, db: AsyncSession, device: Device) -> Optional[Account]:
        if not device.current_account_id:
            return None
        result = await db.execute(select(Account).where(Account.id == device.current_account_id))
        return result.scalars().first()

    @classmethod
    def _account_matches_device(cls, account: Optional[Account], device: Device) -> bool:
        if not account:
            return False
        account_device_id = getattr(account, "device_id", None)
        return account_device_id in (None, device.id)

    @staticmethod
    def _clean_text(value: Any) -> Optional[str]:
        text = str(value or "").strip()
        return text or None

    @classmethod
    def _normalize_identity_value(cls, value: Any) -> str:
        text = cls._clean_text(value)
        if not text:
            return ""
        text = text.upper().replace("小红薯", "")
        return re.sub(r"[^A-Z0-9一-鿿]+", "", text)

    @classmethod
    def _identity_tokens(cls, *values: Any) -> set[str]:
        tokens: set[str] = set()
        for value in values:
            normalized = cls._normalize_identity_value(value)
            if not normalized:
                continue
            if len(normalized) >= 2:
                tokens.add(normalized)
            tokens.update(token for token in re.findall(r"[A-Z0-9]{6,}", normalized) if token)
        return tokens

    @classmethod
    def _preferred_observed_name(cls, existing_account: Optional[Account], observed_name: Any) -> Optional[str]:
        candidate_name = cls._clean_text(observed_name)
        if not candidate_name:
            return None
        normalized_candidate_name = XHSReadonlyScanService.normalize_owner_name_candidate(candidate_name)
        if normalized_candidate_name is None:
            if not existing_account:
                return None
            for existing_name in (
                getattr(existing_account, "display_name", None),
                getattr(existing_account, "nickname", None),
            ):
                existing_name = cls._clean_text(existing_name)
                if existing_name:
                    return existing_name
            return None
        candidate_name = normalized_candidate_name
        candidate_is_placeholder = XHSReadonlyScanService.is_generated_owner_name(candidate_name)
        if not existing_account:
            if XHSReadonlyScanService.is_masked_owner_name(candidate_name):
                return None
            return candidate_name
        if candidate_is_placeholder:
            for existing_name in (
                getattr(existing_account, "display_name", None),
                getattr(existing_account, "nickname", None),
            ):
                existing_name = cls._clean_text(existing_name)
                if existing_name and not XHSReadonlyScanService.is_generated_owner_name(existing_name):
                    return existing_name
            if XHSReadonlyScanService.is_masked_owner_name(candidate_name):
                return None
        if re.fullmatch(r"[A-Z0-9]{6,}", candidate_name):
            for existing_name in (
                getattr(existing_account, "display_name", None),
                getattr(existing_account, "nickname", None),
            ):
                existing_name = cls._clean_text(existing_name)
                if existing_name:
                    return existing_name
        for existing_name in (
            getattr(existing_account, "display_name", None),
            getattr(existing_account, "nickname", None),
        ):
            existing_name = cls._clean_text(existing_name)
            if not existing_name:
                continue
            if cls._normalize_identity_value(existing_name) == cls._normalize_identity_value(candidate_name):
                return existing_name if len(existing_name) >= len(candidate_name) else candidate_name
        return candidate_name

    @classmethod
    def _is_managed_account(cls, account: Optional[Account]) -> bool:
        if not account:
            return False
        phone = cls._clean_text(getattr(account, "phone", None))
        has_real_phone = bool(phone) and not cls._is_placeholder_phone(phone)
        return has_real_phone or not bool(getattr(account, "is_auto_created", False))

    @classmethod
    def _expected_numeric_owner_uids(
        cls,
        device: Device,
        current_account: Optional[Account],
        same_device_accounts: list[Account],
    ) -> set[str]:
        expected: set[str] = set()
        device_name = cls._clean_text(getattr(device, "device_name", None))
        if cls._is_numeric_owner_uid(device_name):
            expected.add(device_name)

        for account in [current_account, *same_device_accounts]:
            account_uid = cls._clean_text(getattr(account, "xhs_user_id", None)) if account else None
            if cls._is_numeric_owner_uid(account_uid):
                expected.add(account_uid)
        return expected

    @classmethod
    def _has_conflicting_numeric_identity(
        cls,
        *,
        device: Device,
        current_account: Optional[Account],
        same_device_accounts: list[Account],
        owner_profile: dict[str, Any],
    ) -> bool:
        observed_numeric_uid = cls._observed_numeric_owner_uid(owner_profile)
        if not observed_numeric_uid:
            return False
        expected_numeric_uids = cls._expected_numeric_owner_uids(device, current_account, same_device_accounts)
        if not expected_numeric_uids:
            return False
        return observed_numeric_uid not in expected_numeric_uids

    @classmethod
    def _profile_candidate_score(
        cls,
        account: Optional[Account],
        owner_profile: dict[str, Any],
    ) -> int:
        if not account:
            return 0

        observed_numeric_uid = cls._observed_numeric_owner_uid(owner_profile)
        observed_internal_uid = cls._observed_internal_owner_uid(owner_profile)
        observed_uid = cls._clean_text(owner_profile.get("owner_user_id"))
        observed_name = cls._clean_text(owner_profile.get("owner_name"))
        account_uid = cls._clean_text(getattr(account, "xhs_user_id", None))

        if observed_numeric_uid and account_uid and observed_numeric_uid == account_uid:
            return 130
        if observed_internal_uid and account_uid and observed_internal_uid == account_uid:
            return 120
        if observed_uid and account_uid and observed_uid == account_uid:
            return 115

        account_norms = {
            cls._normalize_identity_value(getattr(account, "display_name", None)),
            cls._normalize_identity_value(getattr(account, "nickname", None)),
            cls._normalize_identity_value(account_uid),
        }
        observed_norms = {
            cls._normalize_identity_value(observed_name),
            cls._normalize_identity_value(observed_uid),
            cls._normalize_identity_value(observed_numeric_uid),
            cls._normalize_identity_value(observed_internal_uid),
        }
        account_norms.discard("")
        observed_norms.discard("")
        if account_norms & observed_norms:
            return 100

        account_tokens = cls._identity_tokens(
            getattr(account, "display_name", None),
            getattr(account, "nickname", None),
            account_uid,
        )
        observed_tokens = cls._identity_tokens(observed_name, observed_uid, observed_numeric_uid, observed_internal_uid)
        if account_tokens & observed_tokens:
            return 95

        return 0

    @classmethod
    def _uids_compatible(cls, account_uid: Optional[str], owner_uid_candidates: list[str]) -> bool:
        current_uid = cls._clean_text(account_uid)
        observed_values = [cls._clean_text(item) for item in owner_uid_candidates if cls._clean_text(item)]
        if not current_uid or not observed_values:
            return True
        for observed_uid in observed_values:
            if current_uid == observed_uid:
                return True
            if (
                cls._is_numeric_owner_uid(current_uid)
                and cls._is_hex_owner_uid(observed_uid)
            ) or (
                cls._is_hex_owner_uid(current_uid)
                and cls._is_numeric_owner_uid(observed_uid)
            ):
                return True
        return False

    @classmethod
    def _pick_best_candidate(
        cls,
        candidates: list[Account],
        device: Device,
        candidate_scores: Optional[dict[int, int]] = None,
    ) -> Optional[Account]:
        if not candidates:
            return None
        unique_candidates: dict[int, Account] = {}
        for account in candidates:
            if account.id is None:
                continue
            unique_candidates[int(account.id)] = account
        pool = list(unique_candidates.values()) or candidates
        score_map = candidate_scores or {}
        pool.sort(
            key=lambda account: (
                1 if score_map.get(int(getattr(account, "id", 0) or 0), 0) >= 95 else 0,
                1 if cls._is_managed_account(account) else 0,
                score_map.get(int(getattr(account, "id", 0) or 0), 0),
                *cls._match_priority(account, device),
            ),
            reverse=True,
        )
        return pool[0]

    @classmethod
    async def _find_matching_account(
        cls,
        db: AsyncSession,
        device: Device,
        owner_profile: dict[str, Any],
    ) -> tuple[Optional[Account], str]:
        owner_user_id = cls._clean_text(owner_profile.get("owner_user_id"))
        owner_uid_candidates = cls._owner_uid_candidates(owner_profile)

        current_account = await cls._get_current_account(db, device)
        same_device_accounts = (
            await db.execute(
                select(Account)
                .where(Account.device_id == device.id)
                .order_by(Account.updated_at.desc(), Account.id.desc())
            )
        ).scalars().all()
        if current_account and cls._account_matches_device(current_account, device):
            same_device_accounts.append(current_account)

        has_conflicting_numeric_identity = cls._has_conflicting_numeric_identity(
            device=device,
            current_account=current_account,
            same_device_accounts=same_device_accounts,
            owner_profile=owner_profile,
        )
        if has_conflicting_numeric_identity:
            if current_account and cls._is_managed_account(current_account):
                return current_account, "conflict_current_account"
            managed_same_device_accounts = [account for account in same_device_accounts if cls._is_managed_account(account)]
            matched_managed_same_device = cls._pick_best_candidate(managed_same_device_accounts, device)
            if matched_managed_same_device:
                return matched_managed_same_device, "conflict_device_account"
            return None, "conflict"

        observed_numeric_uid = cls._observed_numeric_owner_uid(owner_profile)
        if observed_numeric_uid:
            result = await db.execute(
                select(Account)
                .where(Account.xhs_user_id == observed_numeric_uid)
                .order_by(Account.updated_at.desc(), Account.id.desc())
            )
            exact_uid_candidates = result.scalars().all()
            exact_uid_scores = {
                int(account.id): cls._profile_candidate_score(account, owner_profile)
                for account in exact_uid_candidates
                if account.id is not None
            }
            matched_exact_uid_account = cls._pick_best_candidate(exact_uid_candidates, device, exact_uid_scores)
            if matched_exact_uid_account:
                return matched_exact_uid_account, "numeric_xhs_user_id"

        same_device_scores = {
            int(account.id): cls._profile_candidate_score(account, owner_profile)
            for account in same_device_accounts
            if account.id is not None
        }
        compatible_same_device_accounts = [
            account
            for account in same_device_accounts
            if cls._uids_compatible(getattr(account, "xhs_user_id", None), owner_uid_candidates)
            and same_device_scores.get(int(account.id or 0), 0) > 0
        ]
        matched_same_device_account = cls._pick_best_candidate(
            compatible_same_device_accounts,
            device,
            same_device_scores,
        )
        if matched_same_device_account:
            if current_account and matched_same_device_account.id == current_account.id:
                return matched_same_device_account, "current_account"
            return matched_same_device_account, "device"

        if device.sim_phone:
            phone_candidates = (
                await db.execute(
                    select(Account)
                    .where(or_(Account.phone == device.sim_phone, Account.sms_phone == device.sim_phone))
                    .order_by(Account.updated_at.desc(), Account.id.desc())
                )
            ).scalars().all()
            phone_scores = {
                int(account.id): cls._profile_candidate_score(account, owner_profile)
                for account in phone_candidates
                if account.id is not None
            }
            compatible_phone_accounts = [
                account
                for account in phone_candidates
                if cls._account_matches_device(account, device)
                and cls._uids_compatible(getattr(account, "xhs_user_id", None), owner_uid_candidates)
                and phone_scores.get(int(account.id or 0), 0) > 0
            ]
            matched_phone_account = cls._pick_best_candidate(
                compatible_phone_accounts,
                device,
                phone_scores,
            )
            if matched_phone_account:
                return matched_phone_account, "phone"

        if owner_user_id:
            result = await db.execute(
                select(Account)
                .where(Account.xhs_user_id == owner_user_id)
                .order_by(Account.updated_at.desc(), Account.id.desc())
            )
            candidates = result.scalars().all()
            uid_scores = {
                int(account.id): cls._profile_candidate_score(account, owner_profile)
                for account in candidates
                if account.id is not None
            }
            matched_uid_account = cls._pick_best_candidate(candidates, device, uid_scores)
            if matched_uid_account:
                return matched_uid_account, "xhs_user_id"

        return None, "none"

    @classmethod
    def _resolve_canonical_xhs_user_id(
        cls,
        existing_account: Optional[Account],
        observed_owner_user_id: Optional[str],
    ) -> Optional[str]:
        observed_uid = cls._clean_text(observed_owner_user_id)
        if not existing_account:
            return observed_uid

        existing_uid = cls._clean_text(getattr(existing_account, "xhs_user_id", None))
        if not observed_uid:
            return existing_uid
        if not existing_uid or existing_uid == observed_uid:
            return observed_uid
        if cls._is_numeric_owner_uid(observed_uid) and not cls._is_numeric_owner_uid(existing_uid):
            return observed_uid
        if cls._is_numeric_owner_uid(existing_uid) and cls._is_hex_owner_uid(observed_uid):
            return existing_uid
        if cls._is_managed_account(existing_account):
            return existing_uid
        return observed_uid

    @classmethod
    async def _build_unique_placeholder_phone(
        cls,
        db: AsyncSession,
        device: Device,
        owner_profile: dict[str, Any],
    ) -> str:
        preferred = str(device.sim_phone or "").strip()
        if preferred and len(preferred) <= 20:
            result = await db.execute(select(Account).where(Account.phone == preferred))
            if result.scalars().first() is None:
                return preferred

        seed = "|".join(
            [
                str(device.id or ""),
                str(device.device_id or ""),
                str(owner_profile.get("owner_user_id") or owner_profile.get("owner_name") or "profile"),
            ]
        )
        base = f"xa{device.id}{hashlib.sha1(seed.encode('utf-8', errors='ignore')).hexdigest()[:10]}"[:20]
        candidate = base
        index = 0
        while True:
            result = await db.execute(select(Account).where(Account.phone == candidate))
            if result.scalars().first() is None:
                return candidate
            index += 1
            suffix = hashlib.sha1(f"{seed}|{index}".encode("utf-8", errors="ignore")).hexdigest()[:4]
            candidate = f"{base[: max(0, 20 - len(suffix))]}{suffix}"[:20]

    @classmethod
    def _build_account_payload(
        cls,
        *,
        device: Device,
        owner_profile: dict[str, Any],
        existing_account: Optional[Account] = None,
        auto_created: bool = False,
    ) -> dict[str, Any]:
        owner_profile = cls._normalize_owner_avatar_profile(owner_profile)
        now = cls._now()
        owner_avatar_url = owner_profile.get("owner_avatar_url")
        owner_avatar_local_path = owner_profile.get("owner_avatar_local_path")
        owner_numeric_uid = cls._observed_numeric_owner_uid(owner_profile)
        owner_user_id = str(owner_profile.get("owner_user_id") or "").strip()
        owner_canonical_uid = owner_numeric_uid or owner_user_id
        profile_score = cls._profile_candidate_score(existing_account, owner_profile) if existing_account else 0
        existing_uid = cls._clean_text(getattr(existing_account, "xhs_user_id", None)) if existing_account else None
        device_name_uid = cls._clean_text(getattr(device, "device_name", None))
        has_identity_conflict = bool(
            owner_numeric_uid
            and existing_account
            and cls._is_managed_account(existing_account)
            and (
                (cls._is_numeric_owner_uid(existing_uid) and existing_uid != owner_numeric_uid)
                or (cls._is_numeric_owner_uid(device_name_uid) and device_name_uid != owner_numeric_uid)
            )
        )
        should_merge_identity = (
            not has_identity_conflict
            and (
                existing_account is None
            or auto_created
            or not cls._is_managed_account(existing_account)
            or profile_score >= 95
            )
        )
        payload: dict[str, Any] = {
            "device_id": device.id,
            "current_ip": device.proxy_ip or (existing_account.current_ip if existing_account else None),
            "proxy_region": device.proxy_region or (existing_account.proxy_region if existing_account else None),
            "sms_phone": device.sim_phone or (existing_account.sms_phone if existing_account else None),
            "avatar_url": (
                owner_avatar_url
                if (should_merge_identity and owner_avatar_url is not None)
                else (existing_account.avatar_url if existing_account else None)
            ),
            "avatar_local_path": (
                owner_avatar_local_path
                if (should_merge_identity and (owner_avatar_url is not None or owner_avatar_local_path is not None))
                else (existing_account.avatar_local_path if existing_account else None)
            ),
            "profile_synced_at": now,
            "last_profile_source_at": now,
            "profile_source": "readonly_sync",
            "last_active_at": now,
            "data_freshness": "realtime",
            "account_state": "active",
            "is_auto_created": bool(auto_created or (existing_account.is_auto_created if existing_account else False)),
            "tags": cls._merge_tags(
                existing_account.tags if existing_account else None,
                getattr(device, "tags", None),
                AUTO_CREATED_TAGS,
            ),
        }

        owner_name = cls._preferred_observed_name(existing_account, owner_profile.get("owner_name")) or ""
        if owner_name and should_merge_identity:
            payload["nickname"] = owner_name
            payload["display_name"] = owner_name
        canonical_xhs_user_id = (
            cls._resolve_canonical_xhs_user_id(existing_account, owner_canonical_uid)
            if should_merge_identity
            else cls._clean_text(getattr(existing_account, "xhs_user_id", None)) if existing_account else None
        )
        if canonical_xhs_user_id:
            payload["xhs_user_id"] = canonical_xhs_user_id
        if existing_account:
            if existing_account.status == AccountStatus.PENDING and (owner_name or owner_canonical_uid):
                payload["status"] = AccountStatus.ACTIVE
            elif existing_account.status:
                payload["status"] = existing_account.status
        else:
            payload["status"] = AccountStatus.ACTIVE if (owner_name or owner_canonical_uid) else AccountStatus.PENDING
            payload["remark"] = AUTO_CREATED_REMARK
        return payload

    @classmethod
    async def _release_conflicting_auto_accounts(cls, db: AsyncSession, *, device_id: int, keep_account_id: int) -> None:
        result = await db.execute(
            select(Account).where(
                Account.device_id == device_id,
                Account.id != keep_account_id,
                Account.is_auto_created == True,
            )
        )
        for account in result.scalars().all():
            account.device_id = None

    @classmethod
    async def _upsert_account_profile(
        cls,
        db: AsyncSession,
        device: Device,
        owner_profile: dict[str, Any],
    ) -> tuple[Optional[Account], str]:
        matched_account, match_reason = await cls._find_matching_account(db, device, owner_profile)
        if matched_account:
            payload = cls._build_account_payload(device=device, owner_profile=owner_profile, existing_account=matched_account)
            for key, value in payload.items():
                if hasattr(matched_account, key) and value is not None:
                    setattr(matched_account, key, value)
            if (
                not owner_profile.get("owner_avatar_url")
                and not owner_profile.get("owner_avatar_local_path")
                and matched_account.is_auto_created
                and (
                    cls._is_avatar_candidate_path(matched_account.avatar_url)
                    or cls._is_avatar_candidate_path(matched_account.avatar_local_path)
                )
            ):
                matched_account.avatar_url = None
                matched_account.avatar_local_path = None
            previous_device_id = matched_account.device_id
            device.current_account_id = matched_account.id
            if matched_account.device_id != device.id:
                matched_account.device_id = device.id
                if previous_device_id and previous_device_id != device.id:
                    previous_device = (
                        await db.execute(select(Device).where(Device.id == previous_device_id))
                    ).scalars().first()
                    if previous_device and previous_device.current_account_id == matched_account.id:
                        previous_device.current_account_id = None
            await cls._release_conflicting_auto_accounts(db, device_id=device.id, keep_account_id=matched_account.id)
            await db.commit()
            await db.refresh(matched_account)
            await db.refresh(device)
            return matched_account, f"updated:{match_reason}"

        phone = await cls._build_unique_placeholder_phone(db, device, owner_profile)
        create_payload = cls._build_account_payload(device=device, owner_profile=owner_profile, auto_created=True)
        create_payload.update(
            {
                "phone": phone,
                "password": AUTO_SYNC_PLACEHOLDER_PASSWORD,
            }
        )
        account = Account(**create_payload)
        db.add(account)
        await db.commit()
        await db.refresh(account)
        logger.info("自动同步创建账号成功: {} -> {}", phone, owner_profile.get("owner_user_id") or device.device_name)
        device.current_account_id = account.id
        await cls._release_conflicting_auto_accounts(db, device_id=device.id, keep_account_id=account.id)
        await db.commit()
        await db.refresh(device)
        await db.refresh(account)
        return account, "created"

    @classmethod
    async def _persist_snapshot(cls, db: AsyncSession, device_payload: dict[str, Any], snapshot: dict[str, Any]) -> dict[str, Any]:
        result = await db.execute(select(Device).where(Device.id == int(device_payload["id"])))
        device = result.scalars().first()
        if not device:
            return {
                "device_id": device_payload["id"],
                "device_name": device_payload.get("device_name"),
                "success": False,
                "warnings": ["设备不存在，无法回填账号资料"],
                "owner_profile": snapshot.get("owner_profile") or {},
                "stats": snapshot.get("stats") or {},
            }

        owner_profile = snapshot.get("owner_profile") or {}
        if not snapshot.get("success"):
            return {
                "device_id": device.id,
                "device_name": device.device_name,
                "success": False,
                "warnings": snapshot.get("warnings") or ["未提取到可回填的账号资料"],
                "owner_profile": owner_profile,
                "stats": snapshot.get("stats") or {},
            }
        if not any(owner_profile.get(key) for key in ("owner_name", "owner_user_id", "owner_red_id", "owner_avatar_url", "owner_avatar_local_path")):
            return {
                "device_id": device.id,
                "device_name": device.device_name,
                "success": False,
                "warnings": snapshot.get("warnings") or ["未提取到可回填的账号资料"],
                "owner_profile": owner_profile,
                "stats": snapshot.get("stats") or {},
            }

        account, action = await cls._upsert_account_profile(db, device, owner_profile)
        await AccountProfileObservationService.record_observation(
            db,
            account=account,
            source="readonly_sync",
            owner_profile=owner_profile,
            device=device,
            payload_json={
                "stats": snapshot.get("stats") or {},
                "warnings": snapshot.get("warnings") or [],
                "owner_red_id": owner_profile.get("owner_red_id"),
                "owner_internal_user_id": owner_profile.get("owner_internal_user_id"),
            },
        )
        await db.commit()
        await db.refresh(account)
        enriched = await AccountManager.enrich_account(db, account)
        return {
            "device_id": device.id,
            "device_name": device.device_name,
            "success": True,
            "action": action,
            "account_id": account.id if account else None,
            "account": enriched,
            "warnings": snapshot.get("warnings") or [],
            "owner_profile": owner_profile,
            "stats": snapshot.get("stats") or {},
        }

    @classmethod
    async def run_sync(cls, *, device_id: Optional[int] = None) -> dict[str, Any]:
        async with cls._sync_lock:
            devices = await cls._load_target_devices(device_id=device_id)
            if not devices:
                return {
                    "success": False,
                    "message": "没有找到可同步的在线设备",
                    "results": [],
                }

            results: list[dict[str, Any]] = []
            for device_payload in devices:
                snapshot = await asyncio.to_thread(cls._extract_profile_snapshot, device_payload)
                async with AsyncSessionLocal() as db:
                    persisted = await cls._persist_snapshot(db, device_payload, snapshot)
                results.append(persisted)

            async with AsyncSessionLocal() as db:
                from app.services.account_binding_service import AccountBindingService

                await AccountBindingService.sync_account_runtime_state(
                    db,
                    refresh_topology=False,
                )
            from app.services.inbox_workbench_service import InboxWorkbenchService

            await InboxWorkbenchService.invalidate_cache()

            success_count = len([item for item in results if item.get("success")])
            created_count = len([item for item in results if str(item.get("action") or "") == "created"])
            updated_count = len([item for item in results if str(item.get("action") or "").startswith("updated:")])
            return {
                "success": success_count > 0,
                "message": f"已同步 {success_count}/{len(results)} 台设备，新增 {created_count} 个账号，更新 {updated_count} 个账号",
                "results": results,
            }

    @classmethod
    async def _select_auto_discovery_device_ids(
        cls,
        *,
        device_id: Optional[int] = None,
        max_age_seconds: Optional[int] = None,
    ) -> list[int]:
        settings = get_settings()
        if not getattr(settings, "XHS_ACCOUNT_PROFILE_AUTO_DISCOVERY_ENABLED", True):
            return []

        refresh_age_seconds = max(
            int(
                max_age_seconds
                or getattr(settings, "XHS_ACCOUNT_PROFILE_AUTO_DISCOVERY_MAX_AGE_SECONDS", 60)
                or 60
            ),
            10,
        )
        refresh_cooldown_seconds = max(
            int(getattr(settings, "XHS_ACCOUNT_PROFILE_AUTO_DISCOVERY_COOLDOWN_SECONDS", 20) or 20),
            5,
        )
        stale_before = cls._now() - timedelta(seconds=refresh_age_seconds)
        now_monotonic = time.monotonic()

        async with AsyncSessionLocal() as db:
            if device_id is not None:
                result = await db.execute(select(Device).where(Device.id == device_id))
                devices = result.scalars().all()
            else:
                devices = await DeviceManager.resolve_active_runtime_devices(db)
                if not devices:
                    result = await db.execute(select(Device))
                    devices = result.scalars().all()

            selected: list[int] = []
            for device in devices:
                if device_id is not None and device.id != device_id:
                    continue
                if not device.ip_address or not device.port:
                    continue

                last_started_at = cls._auto_discovery_last_started_at.get(int(device.id))
                if last_started_at and (now_monotonic - last_started_at) < refresh_cooldown_seconds:
                    continue

                current_account = await cls._get_current_account(db, device)
                profile_synced_at = cls._as_utc(getattr(current_account, "profile_synced_at", None))
                has_identity = bool(
                    current_account
                    and (
                        str(getattr(current_account, "xhs_user_id", "") or "").strip()
                        or str(getattr(current_account, "display_name", "") or "").strip()
                        or str(getattr(current_account, "nickname", "") or "").strip()
                    )
                )
                has_avatar = bool(
                    current_account
                    and (
                        str(getattr(current_account, "avatar_url", "") or "").strip()
                        or str(getattr(current_account, "avatar_local_path", "") or "").strip()
                    )
                )
                needs_refresh = (
                    current_account is None
                    or profile_synced_at is None
                    or profile_synced_at < stale_before
                    or not has_identity
                    or not has_avatar
                )
                if needs_refresh:
                    selected.append(int(device.id))

            return selected

    @classmethod
    async def _run_auto_discovery_queue(cls) -> None:
        while True:
            async with cls._auto_discovery_lock:
                if not cls._auto_discovery_pending_device_ids:
                    cls._auto_discovery_task = None
                    return
                next_device_id = cls._auto_discovery_pending_device_ids.pop()
                cls._auto_discovery_last_started_at[int(next_device_id)] = time.monotonic()

            try:
                await cls.run_sync(device_id=int(next_device_id))
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("账号资料自动发现失败 device_id={}: {}", next_device_id, exc)

    @classmethod
    async def schedule_auto_discovery(
        cls,
        *,
        device_id: Optional[int] = None,
        max_age_seconds: Optional[int] = None,
    ) -> list[int]:
        settings = get_settings()
        if not getattr(settings, "XHS_ACCOUNT_PROFILE_SYNC_ENABLED", True):
            return []
        if not getattr(settings, "XHS_ACCOUNT_PROFILE_AUTO_DISCOVERY_ENABLED", True):
            return []
        candidate_device_ids = await cls._select_auto_discovery_device_ids(
            device_id=device_id,
            max_age_seconds=max_age_seconds,
        )
        if not candidate_device_ids:
            return []

        async with cls._auto_discovery_lock:
            cls._auto_discovery_pending_device_ids.update(int(item) for item in candidate_device_ids)
            if cls._auto_discovery_task is None or cls._auto_discovery_task.done():
                cls._auto_discovery_task = asyncio.create_task(cls._run_auto_discovery_queue())

        return candidate_device_ids


async def start_xhs_account_profile_sync_scheduler() -> None:
    settings = get_settings()
    if not getattr(settings, "XHS_ACCOUNT_PROFILE_SYNC_ENABLED", True):
        while True:
            await asyncio.sleep(3600)
    interval_seconds = max(int(getattr(settings, "XHS_ACCOUNT_PROFILE_SYNC_INTERVAL_SECONDS", 60) or 60), 30)
    startup_delay_seconds = max(int(getattr(settings, "XHS_ACCOUNT_PROFILE_SYNC_STARTUP_DELAY_SECONDS", 5) or 5), 0)
    await asyncio.sleep(startup_delay_seconds)
    while True:
        try:
            await XHSAccountProfileSyncService.run_sync()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("账号资料自动同步失败: {}", exc)
        await asyncio.sleep(interval_seconds)
