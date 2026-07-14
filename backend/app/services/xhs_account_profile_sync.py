from __future__ import annotations

import asyncio
import html
import hashlib
import json
import re
import socket
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.parse import unquote_plus

from loguru import logger
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models.account import Account, AccountStatus
from app.models.account_profile_observation import AccountProfileObservation
from app.models.account_runtime_binding import AccountRuntimeBinding
from app.models.cloud_instance import CloudInstance
from app.models.device import Device
from app.services.account_manager import AccountManager
from app.services.account_profile_observation_service import AccountProfileObservationService
from app.services.device_manager import DeviceManager
from app.services.moyunteng_endpoint_resolver import resolve_device_host
from app.services.xhs_message_center import XHSMessageCenterService
from app.services.xhs_readonly_scan import XHSReadonlyScanService

DEVICE_API_PRECHECK_TIMEOUT_SECONDS = 2.5
STRICT_AVATAR_URL_RE = re.compile(r"^https?://[^\s\"'<>]+$", re.IGNORECASE)
AUTO_CREATED_REMARK = "系统自动同步创建（只读资料）"
AUTO_CREATED_TAGS = ["auto_synced", "readonly_profile"]
AUTO_SYNC_PLACEHOLDER_PASSWORD = "__readonly_profile_sync__"
PROJECT_ROOT = Path(__file__).resolve().parents[3]
BACKUP_MANIFEST_ROOTS = (
    PROJECT_ROOT / "run-logs" / "xhs-app-backups" / "auto",
    PROJECT_ROOT / "run-logs" / "xhs-app-backups" / "pre-restore",
)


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
        text = html.unescape(str(value or "").strip()).lower()
        if not text:
            return False
        if text.startswith("/message-assets/") or "/run-logs/" in text:
            return True
        if not STRICT_AVATAR_URL_RE.fullmatch(text):
            return False
        if not any(token in text for token in ("avatar", "head", "icon", "portrait", "qlogo", "sns-avatar")):
            return False
        return any(
            token in text
            for token in (
                "xhscdn.com",
                "rednotecdn.com",
                "xiaohongshu.com",
            )
        )

    @classmethod
    def _sanitize_avatar_reference(cls, value: Optional[str]) -> Optional[str]:
        text = str(value or "").strip()
        if not text:
            return None
        text = html.unescape(unquote_plus(text)).strip()
        if cls._is_xhs_avatar_reference(text):
            return text
        for candidate in re.findall(r"https?://[^\s\"'<>]+", text, flags=re.IGNORECASE):
            candidate = candidate.rstrip(".,;)")
            if cls._is_xhs_avatar_reference(candidate):
                return candidate
        return None

    @staticmethod
    def _is_avatar_candidate_path(value: Optional[str]) -> bool:
        text = str(value or "").strip().lower()
        return bool(text) and "/avatar-candidates/" in text

    @classmethod
    def _is_placeholder_owner_name(cls, value: Any) -> bool:
        text = str(value or "").strip()
        return bool(text) and (
            XHSReadonlyScanService.is_generated_owner_name(text)
            or XHSReadonlyScanService.is_masked_owner_name(text)
        )

    @classmethod
    def _account_needs_profile_refresh(cls, account: Optional[Account], *, stale_before: datetime) -> bool:
        if account is None:
            return True
        profile_synced_at = cls._as_utc(getattr(account, "profile_synced_at", None))
        display_name = cls._clean_text(getattr(account, "display_name", None))
        nickname = cls._clean_text(getattr(account, "nickname", None))
        xhs_user_id = cls._clean_text(getattr(account, "xhs_user_id", None))
        has_real_name = bool(
            (display_name and not cls._is_placeholder_owner_name(display_name))
            or (nickname and not cls._is_placeholder_owner_name(nickname))
        )
        has_avatar = bool(
            cls._is_xhs_avatar_reference(getattr(account, "avatar_url", None))
            or cls._is_xhs_avatar_reference(getattr(account, "avatar_local_path", None))
        )
        return (
            profile_synced_at is None
            or profile_synced_at < stale_before
            or not xhs_user_id
            or not has_real_name
            or not has_avatar
        )

    @classmethod
    async def _latest_observation_for_device(
        cls,
        db: AsyncSession,
        device_id: int,
    ) -> Optional[tuple[AccountProfileObservation, Account]]:
        result = await db.execute(
            select(AccountProfileObservation, Account)
            .join(Account, Account.id == AccountProfileObservation.account_id)
            .where(AccountProfileObservation.device_id == int(device_id))
            .order_by(AccountProfileObservation.observed_at.desc(), AccountProfileObservation.id.desc())
            .limit(1)
        )
        row = result.first()
        return (row[0], row[1]) if row else None

    @classmethod
    def _observation_needs_refresh(cls, observation: Optional[AccountProfileObservation], *, stale_before: datetime) -> bool:
        if observation is None:
            return True
        observed_at = cls._as_utc(getattr(observation, "observed_at", None))
        return observed_at is None or observed_at < stale_before

    @classmethod
    def _readonly_sync_dedupe_window_seconds(cls) -> int:
        settings = get_settings()
        online_max_age = max(int(getattr(settings, "INBOX_ONLINE_OBSERVATION_MAX_AGE_SECONDS", 300) or 300), 30)
        discovery_max_age = max(
            int(getattr(settings, "XHS_ACCOUNT_PROFILE_AUTO_DISCOVERY_MAX_AGE_SECONDS", 120) or 120),
            10,
        )
        return max(min(60, online_max_age // 2, discovery_max_age // 2), 10)

    @classmethod
    def _manifest_profile_candidates(cls, payload: Any) -> list[dict[str, Any]]:
        if not isinstance(payload, dict):
            return []

        candidates: list[dict[str, Any]] = []
        source_snapshot = payload.get("source_xhs_snapshot") if isinstance(payload.get("source_xhs_snapshot"), dict) else {}
        snapshot_profile = source_snapshot.get("owner_profile") if isinstance(source_snapshot.get("owner_profile"), dict) else {}
        visible_summary = payload.get("visible_profile_summary") if isinstance(payload.get("visible_profile_summary"), dict) else {}
        account_summary = payload.get("xhs_account_summary") if isinstance(payload.get("xhs_account_summary"), dict) else {}

        candidates.append(
            {
                "owner_name": visible_summary.get("nickname") or account_summary.get("visible_owner_name") or payload.get("owner_name"),
                "owner_user_id": payload.get("owner_user_id") or account_summary.get("owner_user_id") or snapshot_profile.get("owner_user_id"),
                "owner_red_id": payload.get("owner_red_id") or account_summary.get("owner_red_id") or snapshot_profile.get("owner_red_id"),
                "owner_internal_user_id": snapshot_profile.get("owner_internal_user_id"),
                "owner_avatar_url": snapshot_profile.get("owner_avatar_url"),
                "owner_avatar_local_path": snapshot_profile.get("owner_avatar_local_path"),
            }
        )
        candidates.append(
            {
                "owner_name": snapshot_profile.get("owner_name") or payload.get("owner_name"),
                "owner_user_id": snapshot_profile.get("owner_user_id") or payload.get("owner_user_id"),
                "owner_red_id": snapshot_profile.get("owner_red_id") or payload.get("owner_red_id"),
                "owner_internal_user_id": snapshot_profile.get("owner_internal_user_id"),
                "owner_avatar_url": snapshot_profile.get("owner_avatar_url"),
                "owner_avatar_local_path": snapshot_profile.get("owner_avatar_local_path"),
            }
        )
        return candidates

    @classmethod
    def _backup_profile_score(cls, owner_profile: dict[str, Any], *, target_uid: Optional[str]) -> tuple[int, int, int]:
        owner_profile = cls._normalize_owner_avatar_profile(owner_profile)
        owner_red_id = cls._observed_numeric_owner_uid(owner_profile)
        owner_name = cls._clean_text(owner_profile.get("owner_name"))
        has_avatar = bool(
            cls._is_xhs_avatar_reference(owner_profile.get("owner_avatar_url"))
            or cls._is_xhs_avatar_reference(owner_profile.get("owner_avatar_local_path"))
        )
        return (
            1 if target_uid and owner_red_id == target_uid else 0,
            1 if owner_name and not cls._is_placeholder_owner_name(owner_name) else 0,
            1 if has_avatar else 0,
        )

    @classmethod
    def _find_backup_owner_profile(cls, *, target_uid: Optional[str], device_name: Optional[str]) -> Optional[dict[str, Any]]:
        target_uid = cls._clean_text(target_uid)
        device_name = cls._clean_text(device_name)
        if not target_uid and not device_name:
            return None

        best_profile: Optional[dict[str, Any]] = None
        best_rank: tuple[int, int, int, float] = (0, 0, 0, 0.0)
        for root in BACKUP_MANIFEST_ROOTS:
            if not root.exists():
                continue
            for manifest_path in root.glob("*.manifest.json"):
                name = manifest_path.name
                if target_uid and target_uid not in name:
                    continue
                if device_name and target_uid is None and device_name not in name:
                    continue
                try:
                    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                for candidate in cls._manifest_profile_candidates(payload):
                    profile = cls._normalize_owner_avatar_profile(candidate)
                    score = cls._backup_profile_score(profile, target_uid=target_uid)
                    if target_uid and score[0] <= 0:
                        continue
                    if not cls._is_syncable_profile(profile):
                        continue
                    rank = (*score, manifest_path.stat().st_mtime)
                    if rank > best_rank:
                        best_rank = rank
                        best_profile = profile
        return best_profile

    @classmethod
    def _normalize_owner_avatar_profile(cls, owner_profile: dict[str, Any]) -> dict[str, Any]:
        normalized = dict(owner_profile or {})
        avatar_url = cls._sanitize_avatar_reference(normalized.get("owner_avatar_url"))
        avatar_local_path = str(normalized.get("owner_avatar_local_path") or "").strip() or None

        if cls._is_avatar_candidate_path(avatar_url):
            avatar_url = None
        if cls._is_avatar_candidate_path(avatar_local_path):
            avatar_local_path = None

        if avatar_url:
            cached_url, cached_local_path = XHSMessageCenterService._cache_remote_avatar(avatar_url)
            if AccountManager._is_quarantined_remote_avatar(cached_url) or AccountManager._is_quarantined_remote_avatar(cached_local_path):
                cached_url = None
                cached_local_path = None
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
        if AccountManager._is_quarantined_remote_avatar(avatar_url):
            avatar_url = None
        if AccountManager._is_quarantined_remote_avatar(avatar_local_path):
            avatar_local_path = None

        normalized["owner_avatar_url"] = avatar_url
        normalized["owner_avatar_local_path"] = avatar_local_path
        return normalized

    @classmethod
    async def _drop_overused_owner_avatar(
        cls,
        db: AsyncSession,
        owner_profile: dict[str, Any],
    ) -> dict[str, Any]:
        normalized = cls._normalize_owner_avatar_profile(owner_profile)
        avatar_url = normalized.get("owner_avatar_url")
        if not await AccountManager.remote_avatar_reached_share_limit(db, avatar_url):
            return normalized
        normalized["owner_avatar_url"] = None
        normalized["owner_avatar_local_path"] = None
        return normalized

    @staticmethod
    def _is_hex_owner_uid(value: Optional[str]) -> bool:
        text = str(value or "").strip().lower()
        return bool(text) and len(text) == 24 and all(ch in "0123456789abcdef" for ch in text)

    @staticmethod
    def _is_numeric_owner_uid(value: Optional[str]) -> bool:
        text = str(value or "").strip()
        return text.isdigit() and 8 <= len(text) <= 20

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
    def _owner_profile_from_observation(cls, observation: Any) -> dict[str, Any]:
        payload = getattr(observation, "payload_json", None)
        if not isinstance(payload, dict):
            payload = {}
        return {
            "owner_name": (
                cls._clean_text(getattr(observation, "observed_display_name", None))
                or cls._clean_text(getattr(observation, "observed_name", None))
                or cls._clean_text(getattr(observation, "observed_nickname", None))
            ),
            "owner_user_id": cls._clean_uid(getattr(observation, "observed_xhs_user_id", None)),
            "owner_red_id": cls._clean_uid(payload.get("owner_red_id")),
            "owner_internal_user_id": cls._clean_uid(payload.get("owner_internal_user_id")),
            "owner_avatar_url": cls._clean_text(getattr(observation, "avatar_url", None)),
            "owner_avatar_local_path": cls._clean_text(getattr(observation, "avatar_local_path", None)),
        }

    @classmethod
    def _owner_profile_from_account(cls, account: Optional[Account]) -> dict[str, Any]:
        if not account:
            return {}
        return {
            "owner_name": (
                cls._clean_text(getattr(account, "display_name", None))
                or cls._clean_text(getattr(account, "nickname", None))
            ),
            "owner_user_id": cls._clean_uid(getattr(account, "xhs_user_id", None)),
            "owner_red_id": (
                cls._clean_uid(getattr(account, "xhs_user_id", None))
                if cls._is_numeric_owner_uid(getattr(account, "xhs_user_id", None))
                else None
            ),
            "owner_internal_user_id": (
                cls._clean_uid(getattr(account, "xhs_user_id", None))
                if cls._is_hex_owner_uid(getattr(account, "xhs_user_id", None))
                else None
            ),
            "owner_avatar_url": cls._clean_text(getattr(account, "avatar_url", None)),
            "owner_avatar_local_path": cls._clean_text(getattr(account, "avatar_local_path", None)),
        }

    @classmethod
    def _observation_matches_account(cls, observation: Any, account: Optional[Account]) -> bool:
        if not observation or not account:
            return False

        account_uid = cls._clean_uid(getattr(account, "xhs_user_id", None))
        if not account_uid:
            return True

        owner_profile = cls._owner_profile_from_observation(observation)
        observed_numeric_uid = cls._observed_numeric_owner_uid(owner_profile)
        observed_internal_uid = cls._observed_internal_owner_uid(owner_profile)
        observed_uid = cls._clean_uid(owner_profile.get("owner_user_id"))

        if cls._is_numeric_owner_uid(account_uid) and observed_numeric_uid:
            return account_uid == observed_numeric_uid
        if cls._is_hex_owner_uid(account_uid) and observed_internal_uid:
            return account_uid == observed_internal_uid
        if observed_uid:
            if account_uid == observed_uid:
                return True
            if cls._is_numeric_owner_uid(account_uid) and cls._is_hex_owner_uid(observed_uid):
                return True
            if cls._is_hex_owner_uid(account_uid) and cls._is_numeric_owner_uid(observed_uid):
                return True
        return not any([observed_numeric_uid, observed_internal_uid, observed_uid])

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
    def _has_observed_account_identity(cls, owner_profile: dict[str, Any]) -> bool:
        owner_name = cls._clean_text(owner_profile.get("owner_name"))
        return bool(
            (owner_name and not cls._is_placeholder_owner_name(owner_name))
            or cls._observed_numeric_owner_uid(owner_profile)
            or cls._observed_internal_owner_uid(owner_profile)
            or cls._clean_uid(owner_profile.get("owner_user_id"))
        )

    @classmethod
    def _is_syncable_profile(cls, owner_profile: dict[str, Any]) -> bool:
        if not cls._has_observed_account_identity(owner_profile):
            return False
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
    async def _load_target_devices(
        cls,
        device_id: Optional[int] = None,
        device_ids: Optional[list[int]] = None,
    ) -> list[dict[str, Any]]:
        async with AsyncSessionLocal() as db:
            requested_device_ids = [
                int(item)
                for item in (device_ids or ([] if device_id is None else [device_id]))
                if item is not None
            ]
            if requested_device_ids:
                result = await db.execute(select(Device).where(Device.id.in_(requested_device_ids)))
                devices = result.scalars().all()
            else:
                devices = await DeviceManager.resolve_active_runtime_devices(db)
                if not devices:
                    devices = (
                        await db.execute(
                            select(Device)
                            .join(CloudInstance, CloudInstance.local_device_id == Device.id)
                            .where(CloudInstance.is_running.is_(True))
                            .order_by(Device.id.asc())
                        )
                    ).scalars().all()

            selected: list[dict[str, Any]] = []
            account_ids = [int(device.current_account_id) for device in devices if device.current_account_id]
            account_by_id: dict[int, Account] = {}
            if account_ids:
                accounts = (
                    await db.execute(select(Account).where(Account.id.in_(account_ids)))
                ).scalars().all()
                account_by_id = {int(account.id): account for account in accounts if account.id is not None}
            for device in devices:
                if not device.ip_address or not device.port:
                    continue
                current_account = account_by_id.get(int(device.current_account_id)) if device.current_account_id else None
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
                        "current_account_uid": getattr(current_account, "xhs_user_id", None) if current_account else None,
                        "current_account_name": (
                            getattr(current_account, "display_name", None)
                            or getattr(current_account, "nickname", None)
                        ) if current_account else None,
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
            if not cls._is_syncable_profile(owner_profile):
                backup_profile = cls._find_backup_owner_profile(
                    target_uid=device_payload.get("current_account_uid"),
                    device_name=device_payload.get("device_name"),
                )
                if backup_profile:
                    owner_profile = backup_profile
            has_profile = any(
                owner_profile.get(key)
                for key in ("owner_name", "owner_user_id", "owner_red_id", "owner_avatar_url", "owner_avatar_local_path")
            )
            warnings = list(readonly_result.warnings)
            if owner_profile and cls._is_syncable_profile(owner_profile):
                warnings.append("设备接口不可达，已使用本地备份资料回填")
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
    def _has_managed_identity_conflict(cls, account: Optional[Account], owner_profile: dict[str, Any]) -> bool:
        if not account or not cls._is_managed_account(account):
            return False
        observed_numeric_uid = cls._observed_numeric_owner_uid(owner_profile)
        account_uid = cls._clean_text(getattr(account, "xhs_user_id", None))
        return bool(
            observed_numeric_uid
            and cls._is_numeric_owner_uid(account_uid)
            and account_uid != observed_numeric_uid
        )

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
            matched_conflict_account = await cls._find_existing_account_by_observed_identity(db, device, owner_profile)
            if matched_conflict_account:
                return matched_conflict_account, "conflict_existing_identity"
            return None, "conflict_new_identity"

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
    async def _find_existing_account_by_observed_identity(
        cls,
        db: AsyncSession,
        device: Device,
        owner_profile: dict[str, Any],
    ) -> Optional[Account]:
        candidates: list[Account] = []
        scores: dict[int, int] = {}

        for uid in cls._owner_uid_candidates(owner_profile, include_internal=False):
            result = await db.execute(
                select(Account)
                .where(Account.xhs_user_id == uid)
                .order_by(Account.updated_at.desc(), Account.id.desc())
            )
            for account in result.scalars().all():
                if account.id is None:
                    continue
                candidates.append(account)
                scores[int(account.id)] = max(
                    scores.get(int(account.id), 0),
                    cls._profile_candidate_score(account, owner_profile),
                )

        owner_name = cls._clean_text(owner_profile.get("owner_name"))
        if owner_name and not cls._is_placeholder_owner_name(owner_name):
            result = await db.execute(
                select(Account)
                .where(or_(Account.display_name == owner_name, Account.nickname == owner_name))
                .order_by(Account.updated_at.desc(), Account.id.desc())
            )
            for account in result.scalars().all():
                if account.id is None:
                    continue
                score = cls._profile_candidate_score(account, owner_profile)
                if score < 95:
                    continue
                candidates.append(account)
                scores[int(account.id)] = max(scores.get(int(account.id), 0), score)

        return cls._pick_best_candidate(candidates, device, scores)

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
    async def _clear_previous_device_binding(
        cls,
        db: AsyncSession,
        *,
        device: Device,
        keep_account_id: int,
    ) -> None:
        previous_account_id = getattr(device, "current_account_id", None)
        if not previous_account_id or int(previous_account_id) == int(keep_account_id):
            return
        previous_account = await db.get(Account, int(previous_account_id))
        if previous_account and getattr(previous_account, "device_id", None) == device.id:
            previous_account.device_id = None

    @classmethod
    async def _sync_current_runtime_binding(
        cls,
        db: AsyncSession,
        *,
        device: Device,
        account: Account,
    ) -> None:
        if not device.id or not account.id:
            return
        running_cloud = (
            await db.execute(
                select(CloudInstance)
                .where(
                    CloudInstance.local_device_id == int(device.id),
                    CloudInstance.is_running.is_(True),
                )
                .order_by(CloudInstance.updated_at.desc(), CloudInstance.id.desc())
                .limit(1)
            )
        ).scalars().first()
        if not running_cloud or not getattr(running_cloud, "slot_id", None):
            return

        now = cls._now()
        current_bindings = (
            await db.execute(
                select(AccountRuntimeBinding).where(
                    AccountRuntimeBinding.is_current.is_(True),
                    (
                        (AccountRuntimeBinding.account_id == int(account.id))
                        | (AccountRuntimeBinding.slot_id == int(running_cloud.slot_id))
                    ),
                )
            )
        ).scalars().all()
        active_binding: Optional[AccountRuntimeBinding] = None
        for binding in current_bindings:
            if (
                int(binding.account_id) == int(account.id)
                and int(binding.slot_id) == int(running_cloud.slot_id)
                and int(binding.cloud_instance_id or 0) == int(running_cloud.id)
            ):
                active_binding = binding
                continue
            binding.is_current = False
            binding.ended_at = now

        metadata = {
            "source": "readonly_profile_sync",
            "local_device_id": int(device.id),
            "device_ip": getattr(device, "ip_address", None),
            "proxy_ip": getattr(device, "proxy_ip", None),
            "proxy_region": getattr(device, "proxy_region", None),
            "runtime_ip": getattr(running_cloud, "runtime_ip", None),
            "host_ip": getattr(running_cloud, "host_ip", None),
        }
        if active_binding is None:
            db.add(
                AccountRuntimeBinding(
                    account_id=int(account.id),
                    slot_id=int(running_cloud.slot_id),
                    cloud_instance_id=int(running_cloud.id),
                    bind_reason="readonly_profile_sync",
                    is_current=True,
                    confidence=95,
                    started_at=now,
                    metadata_json=metadata,
                )
            )
        else:
            active_binding.is_current = True
            active_binding.ended_at = None
            active_binding.confidence = max(int(active_binding.confidence or 0), 95)
            active_binding.metadata_json = metadata

        account.last_runtime_slot_id = int(running_cloud.slot_id)
        account.last_runtime_cloud_id = int(running_cloud.id)
        account.data_freshness = "realtime"

    @classmethod
    async def _upsert_account_profile(
        cls,
        db: AsyncSession,
        device: Device,
        owner_profile: dict[str, Any],
    ) -> tuple[Optional[Account], str]:
        owner_profile = await cls._drop_overused_owner_avatar(db, owner_profile)
        matched_account, match_reason = await cls._find_matching_account(db, device, owner_profile)
        if matched_account:
            previous_device_id = matched_account.device_id
            await cls._clear_previous_device_binding(db, device=device, keep_account_id=int(matched_account.id))
            payload = cls._build_account_payload(device=device, owner_profile=owner_profile, existing_account=matched_account)
            for key, value in payload.items():
                if hasattr(matched_account, key) and value is not None:
                    setattr(matched_account, key, value)
            if AccountManager._is_quarantined_remote_avatar(matched_account.avatar_url):
                matched_account.avatar_url = None
            if AccountManager._is_quarantined_remote_avatar(matched_account.avatar_local_path):
                matched_account.avatar_local_path = None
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
            await cls._sync_current_runtime_binding(db, device=device, account=matched_account)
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
        await cls._clear_previous_device_binding(db, device=device, keep_account_id=int(account.id))
        device.current_account_id = account.id
        await cls._release_conflicting_auto_accounts(db, device_id=device.id, keep_account_id=account.id)
        await cls._sync_current_runtime_binding(db, device=device, account=account)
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
        if not cls._has_observed_account_identity(owner_profile):
            return {
                "device_id": device.id,
                "device_name": device.device_name,
                "success": False,
                "warnings": snapshot.get("warnings") or ["未提取到当前小红书账号身份"],
                "owner_profile": owner_profile,
                "stats": snapshot.get("stats") or {},
            }

        current_account = await cls._get_current_account(db, device)
        if current_account and not cls._is_managed_account(current_account):
            current_profile = cls._owner_profile_from_account(current_account)
            if cls._is_syncable_profile(current_profile) and not cls._is_syncable_profile(owner_profile):
                owner_profile = cls._merge_owner_profile(current_profile, owner_profile)

        owner_profile = await cls._drop_overused_owner_avatar(db, owner_profile)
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
            dedupe_window_seconds=cls._readonly_sync_dedupe_window_seconds(),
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
    async def run_sync(
        cls,
        *,
        device_id: Optional[int] = None,
        device_ids: Optional[list[int]] = None,
    ) -> dict[str, Any]:
        async with cls._sync_lock:
            devices = await cls._load_target_devices(device_id=device_id, device_ids=device_ids)
            if not devices:
                return {
                    "success": False,
                    "message": "没有找到可同步的在线设备",
                    "results": [],
                }

            settings = get_settings()
            max_concurrency = max(
                min(
                    int(getattr(settings, "XHS_ACCOUNT_PROFILE_SYNC_MAX_CONCURRENCY", 4) or 4),
                    len(devices),
                    8,
                ),
                1,
            )
            semaphore = asyncio.Semaphore(max_concurrency)

            async def extract_one_device(device_payload: dict[str, Any]) -> dict[str, Any]:
                async with semaphore:
                    return await asyncio.to_thread(cls._extract_profile_snapshot, device_payload)

            if len(devices) == 1:
                device_payload = devices[0]
                snapshot = await asyncio.to_thread(cls._extract_profile_snapshot, device_payload)
                async with AsyncSessionLocal() as db:
                    results = [await cls._persist_snapshot(db, device_payload, snapshot)]
            else:
                snapshots = await asyncio.gather(*(extract_one_device(device_payload) for device_payload in devices))
                results = []
                for device_payload, snapshot in zip(devices, snapshots):
                    async with AsyncSessionLocal() as db:
                        results.append(await cls._persist_snapshot(db, device_payload, snapshot))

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
            if success_count > 0:
                try:
                    from app.api.v1.websocket import push_message_center_update

                    await push_message_center_update(
                        {
                            "mode": "profile_sync",
                            "trigger": "account_profile_sync",
                            "changed": True,
                            "device_ids": [item.get("device_id") for item in results if item.get("success")],
                            "account_ids": [item.get("account_id") for item in results if item.get("account_id")],
                            "summary": {
                                "synced_accounts": success_count,
                                "created_accounts": created_count,
                                "updated_accounts": updated_count,
                            },
                        },
                        device_ids=[item.get("device_id") for item in results if item.get("success")],
                    )
                except Exception as exc:
                    logger.warning("推送账号资料实时更新失败: {}", exc)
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

                latest_observation_row = await cls._latest_observation_for_device(db, int(device.id))
                if latest_observation_row is None:
                    selected.append(int(device.id))
                    continue

                latest_observation, observed_account = latest_observation_row
                if cls._observation_needs_refresh(latest_observation, stale_before=stale_before):
                    selected.append(int(device.id))
                    continue
                if not cls._observation_matches_account(latest_observation, observed_account):
                    selected.append(int(device.id))
                    continue

                current_account = observed_account or await cls._get_current_account(db, device)
                if cls._account_needs_profile_refresh(current_account, stale_before=stale_before):
                    selected.append(int(device.id))

            return selected

    @classmethod
    async def _run_auto_discovery_queue(cls) -> None:
        while True:
            async with cls._auto_discovery_lock:
                if not cls._auto_discovery_pending_device_ids:
                    cls._auto_discovery_task = None
                    return
                device_ids = sorted(cls._auto_discovery_pending_device_ids)
                cls._auto_discovery_pending_device_ids.clear()
                started_at = time.monotonic()
                for device_id in device_ids:
                    cls._auto_discovery_last_started_at[int(device_id)] = started_at

            try:
                await cls.run_sync(device_ids=device_ids)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("账号资料自动发现失败 device_ids={}: {}", device_ids, exc)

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
            await XHSAccountProfileSyncService.schedule_auto_discovery()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("账号资料自动同步失败: {}", exc)
        await asyncio.sleep(interval_seconds)
