from __future__ import annotations

import asyncio
import copy
from datetime import datetime, timezone
from time import monotonic
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.account import Account
from app.models.account_profile_observation import AccountProfileObservation
from app.models.account_runtime_binding import AccountRuntimeBinding
from app.models.cloud_instance import CloudInstance
from app.models.device import Device
from app.models.message_center import XHSConversation
from app.models.slot import Slot
from app.services.account_binding_service import AccountBindingService
from app.services.account_manager import AccountManager
from app.services.xhs_account_profile_sync import XHSAccountProfileSyncService
from app.services.xhs_message_center import XHSMessageCenterService


class InboxWorkbenchService:
    _registry_cache: dict[tuple[Any, ...], dict[str, Any]] = {}
    _registry_cache_lock: asyncio.Lock = asyncio.Lock()

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @classmethod
    def _cache_ttl_seconds(cls) -> int:
        settings = get_settings()
        return max(int(getattr(settings, "INBOX_WORKBENCH_CACHE_TTL_SECONDS", 3) or 0), 0)

    @classmethod
    def _online_observation_max_age_seconds(cls) -> int:
        settings = get_settings()
        return max(int(getattr(settings, "INBOX_ONLINE_OBSERVATION_MAX_AGE_SECONDS", 300) or 300), 30)

    @classmethod
    async def invalidate_cache(cls) -> None:
        async with cls._registry_cache_lock:
            cls._registry_cache.clear()

    @classmethod
    def _cache_key(
        cls,
        *,
        include_offline: bool,
        include_notification_seats: bool,
        search: Optional[str] = None,
    ) -> tuple[Any, ...]:
        return (bool(include_offline), bool(include_notification_seats))

    @classmethod
    def _seat_matches_search(cls, seat: dict[str, Any], search: Optional[str]) -> bool:
        needle = str(search or "").strip().lower()
        if not needle:
            return True
        runtime = seat.get("runtime") or {}
        searchable = " ".join(
            [
                str(seat.get("account_name") or ""),
                str(seat.get("xhs_user_id") or ""),
                str(runtime.get("slot_name") or ""),
                str(runtime.get("cloud_name") or ""),
                str(runtime.get("device_name") or ""),
                str(seat.get("latest_preview") or ""),
            ]
        ).lower()
        return needle in searchable

    @classmethod
    def _apply_registry_search(cls, registry: dict[str, Any], search: Optional[str]) -> dict[str, Any]:
        needle = str(search or "").strip()
        if not needle:
            return registry
        seats = [item for item in registry.get("seats", []) if cls._seat_matches_search(item, needle)]
        allowed_account_ids = {
            int(account_id)
            for seat in seats
            for account_id in (seat.get("linked_account_ids") or [seat.get("account_id")])
            if account_id is not None
        }
        summary = dict(registry.get("summary") or {})
        running_seats = [item for item in seats if item.get("seat_type") == "running"]
        offline_snapshot_seats = [item for item in seats if item.get("seat_type") == "offline_snapshot"]
        archived_only_seats = [item for item in seats if item.get("seat_type") == "notification_archive"]
        latest_activity_at = max(
            [
                cls._parse_datetime(item.get("latest_activity_at"))
                for item in seats
                if cls._parse_datetime(item.get("latest_activity_at"))
            ],
            default=None,
        )
        summary.update(
            {
                "total_seats": len(seats),
                "running_seats": len(running_seats),
                "offline_snapshot_seats": len(offline_snapshot_seats),
                "actionable_seats": len([item for item in seats if item.get("action_required")]),
                "archived_only_seats": len(archived_only_seats),
                "real_conversations": sum(int(item.get("real_conversation_count") or 0) for item in seats),
                "notification_archives": sum(int(item.get("notification_conversation_count") or 0) for item in seats),
                "total_unread_real": sum(int(item.get("unread_real_count") or 0) for item in seats),
                "total_unread_notifications": sum(int(item.get("unread_notification_count") or 0) for item in seats),
                "running_slots": len({item["runtime"].get("slot_id") for item in running_seats if item.get("runtime") and item["runtime"].get("slot_id")}),
                "running_clouds": len({item["runtime"].get("cloud_instance_id") for item in running_seats if item.get("runtime") and item["runtime"].get("cloud_instance_id")}),
                "active_devices": len({item["runtime"].get("device_id") for item in running_seats if item.get("runtime") and item["runtime"].get("device_id")}),
                "profile_ready_accounts": len([item for item in seats if item.get("xhs_user_id") and item.get("avatar_url")]),
                "latest_activity_at": latest_activity_at,
            }
        )
        return {
            **registry,
            "summary": summary,
            "seats": seats,
            "seat_by_account_id": {
                int(account_id): seat
                for seat in seats
                for account_id in (seat.get("linked_account_ids") or [seat.get("account_id")])
                if account_id is not None
            },
            "conversations": [
                item for item in registry.get("conversations", [])
                if item.get("account_id") in allowed_account_ids
            ],
        }

    @staticmethod
    def _clean_text(value: Any) -> Optional[str]:
        text = XHSMessageCenterService._clean_text(value, max_length=500)
        return text or None

    @staticmethod
    def _parse_datetime(value: Any) -> Optional[datetime]:
        return XHSMessageCenterService._parse_datetime(value)

    @staticmethod
    def _parse_int(value: Any, default: int = 0) -> int:
        return XHSMessageCenterService._parse_int(value, default)

    @staticmethod
    def _is_hex_xhs_uid(value: Any) -> bool:
        text = str(value or "").strip().lower()
        return len(text) == 24 and all(ch in "0123456789abcdef" for ch in text)

    @staticmethod
    def _is_likely_xhs_uid(value: Any) -> bool:
        text = str(value or "").strip()
        return InboxWorkbenchService._is_hex_xhs_uid(text) or (len(text) >= 16 and any(ch.isalpha() for ch in text))

    @staticmethod
    def _is_short_numeric_uid(value: Any) -> bool:
        text = str(value or "").strip()
        return text.isdigit() and len(text) < 8

    @staticmethod
    def _normalize_uid(value: Any) -> str:
        return str(value or "").strip().lower()

    @classmethod
    def _is_profile_ready(cls, account: dict[str, Any]) -> bool:
        return bool(
            cls._normalize_uid(account.get("xhs_user_id"))
            and (
                cls._clean_text(account.get("display_name"))
                or cls._clean_text(account.get("nickname"))
                or cls._clean_text(account.get("avatar_url"))
            )
        )

    @classmethod
    def _has_real_account_identity(cls, account: dict[str, Any]) -> bool:
        return bool(
            cls._normalize_uid(account.get("xhs_user_id"))
            or cls._clean_text(account.get("display_name"))
            or cls._clean_text(account.get("nickname"))
        )

    @classmethod
    def _trusted_account_key(cls, account: dict[str, Any]) -> str:
        current_cloud_instance_id = account.get("current_cloud_instance_id")
        if current_cloud_instance_id:
            return f"runtime:{int(current_cloud_instance_id)}"
        last_runtime_cloud_id = account.get("last_runtime_cloud_id")
        if last_runtime_cloud_id:
            return f"cloud:{int(last_runtime_cloud_id)}"
        uid = cls._normalize_uid(account.get("xhs_user_id"))
        if uid and cls._is_likely_xhs_uid(uid):
            return f"uid:{uid}"
        return f"account:{int(account['id'])}"

    @classmethod
    def _pick_name(cls, *values: Any) -> Optional[str]:
        for value in values:
            clean = cls._clean_text(value)
            if clean:
                return clean
        return None

    @classmethod
    def _observation_has_real_name(cls, observation: Any) -> bool:
        if not observation:
            return False
        observed_name = cls._pick_name(
            getattr(observation, "observed_display_name", None),
            getattr(observation, "observed_name", None),
            getattr(observation, "observed_nickname", None),
        )
        return bool(observed_name and not cls._is_short_numeric_uid(observed_name))

    @classmethod
    def _is_trustworthy_observation(
        cls,
        observation: Any,
        account: Optional[Account] = None,
    ) -> bool:
        if not observation:
            return False
        payload = getattr(observation, "payload_json", None)
        if not isinstance(payload, dict):
            payload = {}
        observed_uid = cls._pick_name(
            getattr(observation, "observed_xhs_user_id", None),
            payload.get("owner_red_id"),
            payload.get("owner_user_id"),
            payload.get("owner_internal_user_id"),
        )
        if cls._is_short_numeric_uid(observed_uid) and not cls._observation_has_real_name(observation):
            return False
        if account is not None:
            account_uid = getattr(account, "xhs_user_id", None)
            is_readonly_auto = bool(getattr(account, "is_auto_created", False)) and str(
                getattr(account, "profile_source", "") or ""
            ).strip().lower() == "readonly_sync"
            if is_readonly_auto and cls._is_short_numeric_uid(account_uid) and not cls._observation_has_real_name(observation):
                return False
        return True

    @classmethod
    def _fallback_name_from_uid(cls, uid: Any) -> Optional[str]:
        text = str(uid or "").strip()
        if not text:
            return None
        if len(text) >= 8:
            return f"小红书{text[-8:].upper()}"
        return text

    @classmethod
    def _resolve_seat_account_name(
        cls,
        *,
        canonical: dict[str, Any],
        latest_real: Optional[dict[str, Any]],
        latest_any: Optional[dict[str, Any]],
        runtime: dict[str, Any],
    ) -> str:
        live_owner_name = cls._pick_name(
            latest_real and latest_real.get("owner_name"),
            latest_any and latest_any.get("owner_name"),
        )
        if runtime.get("is_running") or canonical.get("data_freshness") == "realtime":
            ordered_candidates = (
                live_owner_name,
                canonical.get("display_name"),
                canonical.get("nickname"),
            )
        else:
            ordered_candidates = (
                canonical.get("display_name"),
                canonical.get("nickname"),
                live_owner_name,
            )
        return cls._pick_name(
            *ordered_candidates,
            cls._fallback_name_from_uid(canonical.get("xhs_user_id")),
            canonical.get("xhs_user_id"),
            runtime.get("cloud_name"),
        ) or "未命名账号"

    @classmethod
    def _pick_avatar(
        cls,
        accounts: list[dict[str, Any]],
        conversations: list[dict[str, Any]],
    ) -> tuple[Optional[str], Optional[str]]:
        for account in accounts:
            avatar_url, avatar_local_path = XHSMessageCenterService._normalize_public_avatar_ref(
                account.get("avatar_url"),
                account.get("avatar_local_path"),
            )
            if avatar_url or avatar_local_path:
                return avatar_url, avatar_local_path
        for conversation in conversations:
            avatar_url, avatar_local_path = XHSMessageCenterService._normalize_public_avatar_ref(
                conversation.get("owner_avatar_url"),
                conversation.get("owner_avatar_local_path"),
            )
            if avatar_url or avatar_local_path:
                return avatar_url, avatar_local_path
        return None, None

    @classmethod
    def _avatar_display_url(cls, avatar_url: Optional[str], avatar_local_path: Optional[str]) -> Optional[str]:
        avatar_url, avatar_local_path = XHSMessageCenterService._normalize_public_avatar_ref(avatar_url, avatar_local_path)
        return avatar_url or XHSMessageCenterService._local_asset_to_public_url(avatar_local_path)

    @classmethod
    def _conversation_timestamp(cls, conversation: dict[str, Any]) -> datetime:
        return (
            cls._parse_datetime(conversation.get("last_message_at"))
            or cls._parse_datetime(conversation.get("last_synced_at"))
            or datetime.fromtimestamp(0, tz=timezone.utc)
        )

    @classmethod
    def _queue_priority_for_conversations(cls, real_conversations: list[dict[str, Any]]) -> int:
        if not real_conversations:
            return 0
        latest = max((cls._conversation_timestamp(item) for item in real_conversations), default=datetime.fromtimestamp(0, tz=timezone.utc))
        unread_count = sum(max(cls._parse_int(item.get("unread_count"), 0), 0) for item in real_conversations)
        overdue = any(
            cls._parse_int(item.get("unread_count"), 0) > 0
            and (cls._now() - cls._conversation_timestamp(item)).total_seconds() >= 6 * 3600
            for item in real_conversations
        )
        score = unread_count * 100
        if overdue:
            score += 40
        score += int(latest.timestamp() // 60)
        return score

    @classmethod
    def _seat_sort_key(cls, seat: dict[str, Any]) -> tuple[int, int, int, float, int]:
        latest = cls._parse_datetime(seat.get("latest_real_message_at")) or cls._parse_datetime(seat.get("latest_activity_at"))
        latest_ts = latest.timestamp() if latest else 0.0
        return (
            1 if seat.get("is_online") else 0,
            1 if seat.get("action_required") else 0,
            int(seat.get("queue_priority") or 0),
            latest_ts,
            int(seat.get("account_id") or 0),
        )

    @classmethod
    async def _load_base_maps(cls, db: AsyncSession) -> dict[str, Any]:
        accounts = (await db.execute(select(Account))).scalars().all()
        enriched_accounts = await AccountManager.enrich_accounts(db, accounts)
        account_by_id = {int(item["id"]): item for item in enriched_accounts if item.get("id") is not None}
        slots = (await db.execute(select(Slot))).scalars().all()
        clouds = (await db.execute(select(CloudInstance))).scalars().all()
        devices = (await db.execute(select(Device))).scalars().all()
        current_bindings = (
            await db.execute(select(AccountRuntimeBinding).where(AccountRuntimeBinding.is_current.is_(True)))
        ).scalars().all()
        running_device_ids = [
            int(item.local_device_id)
            for item in clouds
            if getattr(item, "is_running", False) and getattr(item, "local_device_id", None)
        ]
        latest_observation_by_device_id: dict[int, AccountProfileObservation] = {}
        if running_device_ids:
            observation_rows = (
                await db.execute(
                    select(AccountProfileObservation, Account)
                    .join(Account, Account.id == AccountProfileObservation.account_id)
                    .where(AccountProfileObservation.device_id.in_(running_device_ids))
                    .order_by(
                        AccountProfileObservation.device_id.asc(),
                        AccountProfileObservation.observed_at.desc(),
                        AccountProfileObservation.id.desc(),
                    )
                )
            ).all()
            for observation, account in observation_rows:
                if observation.device_id is None:
                    continue
                if not cls._is_trustworthy_observation(observation, account):
                    continue
                device_id = int(observation.device_id)
                if device_id not in latest_observation_by_device_id:
                    latest_observation_by_device_id[device_id] = observation
        return {
            "accounts": enriched_accounts,
            "account_by_id": account_by_id,
            "slot_by_id": {int(item.id): item for item in slots if item.id is not None},
            "cloud_by_id": {int(item.id): item for item in clouds if item.id is not None},
            "device_by_id": {int(item.id): item for item in devices if item.id is not None},
            "latest_observation_by_device_id": latest_observation_by_device_id,
            "current_binding_by_account_id": {
                int(item.account_id): item
                for item in current_bindings
                if item.account_id is not None
            },
        }

    @classmethod
    async def _load_visible_conversations(cls, db: AsyncSession) -> list[dict[str, Any]]:
        rows = (
            await db.execute(
                select(XHSConversation, Device)
                .join(Device, Device.id == XHSConversation.device_id)
                .order_by(XHSConversation.last_message_at.desc(), XHSConversation.id.desc())
            )
        ).all()
        serialized = [
            XHSMessageCenterService.serialize_conversation(conversation, device=device)
            for conversation, device in rows
        ]
        return XHSMessageCenterService._filter_display_conversations(serialized)

    @classmethod
    def _dedupe_conversations(cls, conversations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        selected: dict[str, dict[str, Any]] = {}
        for conversation in conversations:
            source = str(conversation.get("source") or "").strip().lower()
            identity = cls._pick_name(
                conversation.get("peer_user_id"),
                conversation.get("title"),
                conversation.get("peer_name"),
                conversation.get("conversation_key"),
            ) or f"conversation:{conversation.get('id')}"
            key = f"{source}:{identity}"
            current = selected.get(key)
            if current is None or XHSMessageCenterService._conversation_sort_key(conversation) > XHSMessageCenterService._conversation_sort_key(current):
                selected[key] = conversation
        return sorted(selected.values(), key=XHSMessageCenterService._conversation_sort_key, reverse=True)

    @classmethod
    def _matches_queue_filter(cls, conversation: dict[str, Any], queue: str) -> bool:
        if queue == "all":
            return True
        source = str(conversation.get("source") or "").strip().lower()
        if source != "database":
            return queue == "archive"
        unread_count = cls._parse_int(conversation.get("unread_count"), 0)
        age_hours = (cls._now() - cls._conversation_timestamp(conversation)).total_seconds() / 3600
        if queue == "pending_reply":
            return unread_count > 0
        if queue == "overdue":
            return unread_count > 0 and age_hours >= 6
        if queue == "today":
            return age_hours <= 24
        if queue == "follow_up":
            return unread_count == 0 and 24 < age_hours <= 24 * 7
        if queue == "archive":
            return False
        return True

    @classmethod
    def _matches_source_mode(cls, conversation: dict[str, Any], source_mode: str) -> bool:
        source = str(conversation.get("source") or "").strip().lower()
        if source_mode == "database":
            return source == "database"
        if source_mode == "notification":
            return source == "notification"
        return source in {"database", "notification"}

    @classmethod
    def _build_runtime_summary(
        cls,
        account: dict[str, Any],
        *,
        slot: Optional[Slot],
        cloud: Optional[CloudInstance],
        device: Optional[Device],
    ) -> dict[str, Any]:
        if cloud and getattr(cloud, "is_running", False):
            scope = "running"
        elif cloud or slot or device:
            scope = "offline_snapshot"
        else:
            scope = "offline"
        return {
            "slot_id": slot.id if slot else account.get("last_runtime_slot_id"),
            "slot_name": slot.slot_name if slot else None,
            "cloud_instance_id": cloud.id if cloud else account.get("last_runtime_cloud_id"),
            "cloud_name": cloud.cloud_name if cloud else None,
            "device_id": device.id if device else account.get("current_runtime_device_id") or account.get("device_id"),
            "device_name": device.device_name if device else account.get("bound_device_name"),
            "device_ip": device.ip_address if device else account.get("current_ip"),
            "device_port": device.port if device else None,
            "is_running": bool(cloud.is_running) if cloud else False,
            "is_account_online": False,
            "runtime_scope": scope,
        }

    @classmethod
    def _observation_account_id(cls, observation: Any) -> Optional[int]:
        if not observation:
            return None
        try:
            value = getattr(observation, "account_id", None)
            return int(value) if value is not None else None
        except Exception:
            return None

    @classmethod
    def _is_recent_observation(cls, observation: Any) -> bool:
        observed_at = cls._parse_datetime(getattr(observation, "observed_at", None)) if observation else None
        if not observed_at:
            return False
        return (cls._now() - observed_at).total_seconds() <= cls._online_observation_max_age_seconds()

    @classmethod
    def _observation_matches_account(cls, observation: Any, account: Optional[dict[str, Any]]) -> bool:
        if not observation or not account:
            return False
        account_uid = cls._normalize_uid(account.get("xhs_user_id"))
        if not account_uid:
            return True
        payload = getattr(observation, "payload_json", None)
        if not isinstance(payload, dict):
            payload = {}
        normalized_candidates = [
            cls._normalize_uid(item)
            for item in [
                getattr(observation, "observed_xhs_user_id", None),
                payload.get("owner_red_id"),
                payload.get("owner_user_id"),
                payload.get("owner_internal_user_id"),
            ]
            if cls._normalize_uid(item)
        ]
        if account_uid.isdigit():
            numeric_candidates = [item for item in normalized_candidates if item.isdigit()]
            return not numeric_candidates or account_uid in numeric_candidates
        return not normalized_candidates or account_uid in normalized_candidates

    @classmethod
    def _apply_latest_observation_runtime(
        cls,
        *,
        accounts: list[dict[str, Any]],
        account_by_id: dict[int, dict[str, Any]],
        slot_by_id: dict[int, Slot],
        cloud_by_id: dict[int, CloudInstance],
        device_by_id: dict[int, Device],
        latest_observation_by_device_id: dict[int, AccountProfileObservation],
    ) -> None:
        running_cloud_by_device_id: dict[int, CloudInstance] = {}
        for cloud in cloud_by_id.values():
            if not getattr(cloud, "is_running", False) or not getattr(cloud, "local_device_id", None):
                continue
            running_cloud_by_device_id[int(cloud.local_device_id)] = cloud

        for device_id, cloud in running_cloud_by_device_id.items():
            observation = latest_observation_by_device_id.get(int(device_id))
            if observation and not cls._is_recent_observation(observation):
                continue
            observed_account_id = cls._observation_account_id(observation)
            observed_account = account_by_id.get(observed_account_id or 0)
            if not observation or not observed_account:
                continue
            if not cls._has_real_account_identity(observed_account):
                continue
            if not cls._observation_matches_account(observation, observed_account):
                continue

            cloud_id = int(cloud.id) if cloud.id is not None else None
            slot_id = int(cloud.slot_id) if getattr(cloud, "slot_id", None) is not None else None
            slot = slot_by_id.get(slot_id or 0)
            device = device_by_id.get(int(device_id))

            for account in accounts:
                if int(account.get("id") or 0) == int(observed_account_id):
                    continue
                if (
                    (cloud_id is not None and account.get("current_cloud_instance_id") == cloud_id)
                    or account.get("current_runtime_device_id") == int(device_id)
                ):
                    account["current_slot_id"] = None
                    account["current_slot_name"] = None
                    account["current_cloud_instance_id"] = None
                    account["current_cloud_name"] = None
                    account["current_runtime_device_id"] = None

            observed_account["device_id"] = int(device_id)
            observed_account["bound_device_name"] = device.device_name if device else observed_account.get("bound_device_name")
            observed_account["current_runtime_device_id"] = int(device_id)
            observed_account["current_slot_id"] = slot_id
            observed_account["current_slot_name"] = slot.slot_name if slot else observed_account.get("current_slot_name")
            observed_account["current_cloud_instance_id"] = cloud_id
            observed_account["current_cloud_name"] = cloud.cloud_name
            observed_account["last_runtime_slot_id"] = slot_id or observed_account.get("last_runtime_slot_id")
            observed_account["last_runtime_cloud_id"] = cloud_id or observed_account.get("last_runtime_cloud_id")
            observed_account["data_freshness"] = "realtime"
            observed_account["profile_source"] = getattr(observation, "source", None) or observed_account.get("profile_source")
            observed_account["last_profile_source_at"] = getattr(observation, "observed_at", None) or observed_account.get("last_profile_source_at")

            observed_name = cls._pick_name(
                getattr(observation, "observed_display_name", None),
                getattr(observation, "observed_name", None),
                getattr(observation, "observed_nickname", None),
            )
            if observed_name:
                observed_account["display_name"] = observed_name
            if not cls._clean_text(observed_account.get("nickname")):
                observed_account["nickname"] = cls._pick_name(
                    getattr(observation, "observed_nickname", None),
                    observed_name,
                )
            if not cls._clean_text(observed_account.get("xhs_user_id")):
                observed_account["xhs_user_id"] = cls._clean_text(getattr(observation, "observed_xhs_user_id", None))
            if not cls._clean_text(observed_account.get("avatar_url")):
                observed_account["avatar_url"] = cls._clean_text(getattr(observation, "avatar_url", None))
            if not cls._clean_text(observed_account.get("avatar_local_path")):
                observed_account["avatar_local_path"] = cls._clean_text(getattr(observation, "avatar_local_path", None))

    @classmethod
    def _resolve_online_state(
        cls,
        *,
        account: dict[str, Any],
        runtime: dict[str, Any],
        current_binding: Optional[AccountRuntimeBinding],
        device: Optional[Device],
        latest_observation: Optional[AccountProfileObservation] = None,
        device_api_reachable: Optional[bool] = None,
    ) -> tuple[bool, str]:
        if not runtime.get("is_running"):
            return False, "offline_runtime"
        if device_api_reachable is False:
            return False, "device_api_unreachable"
        if not cls._has_real_account_identity(account):
            return False, "missing_xhs_identity"
        observed_account_id = cls._observation_account_id(latest_observation)
        if observed_account_id is not None:
            observation_is_recent = cls._is_recent_observation(latest_observation)
            if observation_is_recent:
                if observed_account_id == account.get("id"):
                    if not cls._observation_matches_account(latest_observation, account):
                        return False, "latest_device_identity_mismatch"
                    return True, "latest_device_observation"
                return False, "latest_device_observation_mismatch"
            if observed_account_id == account.get("id") and not cls._observation_matches_account(latest_observation, account):
                return False, "stale_device_observation"
        if current_binding and bool(current_binding.is_current):
            return True, "current_runtime_binding"
        if device and getattr(device, "current_account_id", None) == account.get("id"):
            return True, "device_current_account"
        if observed_account_id is not None:
            if observed_account_id == account.get("id"):
                if not cls._observation_matches_account(latest_observation, account):
                    return False, "latest_device_identity_mismatch"
                return True, "stale_device_observation_with_runtime_binding"
            return False, "stale_device_observation"
        if account.get("data_freshness") == "realtime" and account.get("current_cloud_instance_id"):
            return True, "realtime_profile"
        return False, "runtime_unverified"

    @classmethod
    def _scope_label(cls, runtime: dict[str, Any]) -> str:
        slot_name = cls._pick_name(runtime.get("slot_name"), runtime.get("slot_id") and f"坑位{runtime.get('slot_id')}")
        cloud_name = cls._clean_text(runtime.get("cloud_name"))
        device_name = cls._clean_text(runtime.get("device_name"))
        if runtime.get("is_running"):
            return " · ".join([item for item in [slot_name, cloud_name or device_name or "运行中云机"] if item])
        if slot_name or cloud_name or device_name:
            return "离线快照 · " + " · ".join([item for item in [slot_name, cloud_name or device_name] if item])
        return "未绑定运行坑位"

    @classmethod
    def _has_running_cloud(
        cls,
        accounts: list[dict[str, Any]],
        cloud_by_id: dict[int, CloudInstance],
    ) -> bool:
        for account in accounts:
            cloud_id = account.get("current_cloud_instance_id")
            if not cloud_id:
                continue
            try:
                cloud = cloud_by_id.get(int(cloud_id))
            except Exception:
                cloud = None
            if cloud and bool(getattr(cloud, "is_running", False)):
                return True
        return False

    @classmethod
    def _is_relevant_account_group(
        cls,
        *,
        accounts: list[dict[str, Any]],
        cloud_by_id: dict[int, CloudInstance],
        real_conversations: list[dict[str, Any]],
        notification_conversations: list[dict[str, Any]],
        include_offline: bool,
        include_notification_seats: bool,
    ) -> bool:
        has_running = cls._has_running_cloud(accounts, cloud_by_id)
        has_profile = any(cls._is_profile_ready(item) for item in accounts)
        if has_running:
            return True
        if not include_offline:
            return False
        if real_conversations:
            return True
        if include_notification_seats and notification_conversations and has_profile:
            return True
        return False

    @classmethod
    async def _build_seat_registry(
        cls,
        db: AsyncSession,
        *,
        include_offline: bool = True,
        include_notification_seats: bool = False,
        search: Optional[str] = None,
    ) -> dict[str, Any]:
        base_maps = await cls._load_base_maps(db)
        conversations = await cls._load_visible_conversations(db)
        account_by_id: dict[int, dict[str, Any]] = base_maps["account_by_id"]
        slot_by_id: dict[int, Slot] = base_maps["slot_by_id"]
        cloud_by_id: dict[int, CloudInstance] = base_maps["cloud_by_id"]
        device_by_id: dict[int, Device] = base_maps["device_by_id"]
        latest_observation_by_device_id: dict[int, AccountProfileObservation] = base_maps["latest_observation_by_device_id"]
        current_binding_by_account_id: dict[int, AccountRuntimeBinding] = base_maps["current_binding_by_account_id"]
        running_device_ids = [
            int(device.id)
            for device in device_by_id.values()
            if getattr(device, "id", None) is not None
            and any(
                getattr(cloud, "is_running", False)
                and getattr(cloud, "local_device_id", None) == device.id
                for cloud in cloud_by_id.values()
            )
        ]
        device_api_reachable_by_id = await XHSMessageCenterService.are_device_apis_reachable(running_device_ids)
        cls._apply_latest_observation_runtime(
            accounts=base_maps["accounts"],
            account_by_id=account_by_id,
            slot_by_id=slot_by_id,
            cloud_by_id=cloud_by_id,
            device_by_id=device_by_id,
            latest_observation_by_device_id=latest_observation_by_device_id,
        )

        grouped_accounts: dict[str, list[dict[str, Any]]] = {}
        for account in base_maps["accounts"]:
            key = cls._trusted_account_key(account)
            grouped_accounts.setdefault(key, []).append(account)

        grouped_conversations: dict[str, list[dict[str, Any]]] = {key: [] for key in grouped_accounts}
        for conversation in conversations:
            account_id = conversation.get("account_id")
            if account_id is None:
                continue
            account = account_by_id.get(int(account_id))
            if not account:
                continue
            key = cls._trusted_account_key(account)
            grouped_conversations.setdefault(key, []).append(conversation)

        seats: list[dict[str, Any]] = []
        seat_by_account_id: dict[int, dict[str, Any]] = {}

        for key, accounts in grouped_accounts.items():
            account_ids = [int(item["id"]) for item in accounts if item.get("id") is not None]
            merged_conversations = grouped_conversations.get(key) or []
            real_conversations = cls._dedupe_conversations([
                item for item in merged_conversations
                if str(item.get("source") or "").strip().lower() == "database"
            ])
            notification_conversations = cls._dedupe_conversations([
                item for item in merged_conversations
                if str(item.get("source") or "").strip().lower() == "notification"
            ])

            if not cls._is_relevant_account_group(
                accounts=accounts,
                cloud_by_id=cloud_by_id,
                real_conversations=real_conversations,
                notification_conversations=notification_conversations,
                include_offline=include_offline,
                include_notification_seats=include_notification_seats,
            ):
                continue

            canonical = max(
                accounts,
                key=lambda item: (
                    1 if item.get("current_cloud_instance_id") else 0,
                    1 if item.get("data_freshness") == "realtime" else 0,
                    int(item.get("unread_message_count") or 0),
                    1 if cls._clean_text(item.get("avatar_url")) else 0,
                    1 if cls._pick_name(item.get("display_name"), item.get("nickname")) else 0,
                    cls._parse_datetime(item.get("last_profile_source_at")) or datetime.fromtimestamp(0, tz=timezone.utc),
                    cls._parse_datetime(item.get("last_message_at")) or datetime.fromtimestamp(0, tz=timezone.utc),
                    int(item.get("id") or 0),
                ),
            )

            runtime_account = next((item for item in accounts if item.get("current_cloud_instance_id")), canonical)
            slot = slot_by_id.get(int(runtime_account.get("current_slot_id"))) if runtime_account.get("current_slot_id") else slot_by_id.get(int(canonical.get("last_runtime_slot_id"))) if canonical.get("last_runtime_slot_id") else None
            cloud = cloud_by_id.get(int(runtime_account.get("current_cloud_instance_id"))) if runtime_account.get("current_cloud_instance_id") else cloud_by_id.get(int(canonical.get("last_runtime_cloud_id"))) if canonical.get("last_runtime_cloud_id") else None
            device = device_by_id.get(int(runtime_account.get("current_runtime_device_id"))) if runtime_account.get("current_runtime_device_id") else device_by_id.get(int(runtime_account.get("device_id"))) if runtime_account.get("device_id") else None

            avatar_url, avatar_local_path = cls._pick_avatar(accounts, merged_conversations)
            avatar_url = cls._avatar_display_url(avatar_url, avatar_local_path)
            latest_real = max(real_conversations, key=cls._conversation_timestamp) if real_conversations else None
            latest_any = max(real_conversations + notification_conversations, key=cls._conversation_timestamp) if (real_conversations or notification_conversations) else None
            if device is None and latest_any and latest_any.get("device_id") is not None:
                try:
                    device = device_by_id.get(int(latest_any.get("device_id")))
                except Exception:
                    device = None
            runtime = cls._build_runtime_summary(runtime_account, slot=slot, cloud=cloud, device=device)
            current_binding = current_binding_by_account_id.get(int(runtime_account["id"])) if runtime_account.get("id") is not None else None
            latest_observation = latest_observation_by_device_id.get(int(device.id)) if device and device.id is not None else None
            device_api_reachable = (
                device_api_reachable_by_id.get(int(device.id))
                if device and device.id is not None and int(device.id) in device_api_reachable_by_id
                else None
            )
            is_online, online_reason = cls._resolve_online_state(
                account=runtime_account,
                runtime=runtime,
                current_binding=current_binding,
                device=device,
                latest_observation=latest_observation,
                device_api_reachable=device_api_reachable,
            )
            runtime["is_account_online"] = is_online
            unread_real_count = sum(max(cls._parse_int(item.get("unread_count"), 0), 0) for item in real_conversations)
            unread_notification_count = sum(max(cls._parse_int(item.get("unread_count"), 0), 0) for item in notification_conversations)
            if is_online:
                seat_type = "running"
            elif runtime.get("is_running") or real_conversations:
                seat_type = "offline_snapshot"
            else:
                seat_type = "notification_archive"
            seat_scope_label = cls._scope_label(runtime)
            if not is_online and runtime.get("is_running"):
                slot_label = runtime.get("slot_name") or (f"坑位{runtime.get('slot_id')}" if runtime.get("slot_id") else None)
                seat_scope_label = "离线待确认 · " + " · ".join(
                    item
                    for item in [
                        slot_label,
                        runtime.get("cloud_name") or runtime.get("device_name") or "运行中云机",
                    ]
                    if item
                )
            if seat_type == "notification_archive":
                if seat_scope_label.startswith("离线快照"):
                    seat_scope_label = "离线归档" + seat_scope_label.removeprefix("离线快照")
                elif seat_scope_label.startswith("未绑定运行坑位"):
                    seat_scope_label = "离线归档"
                else:
                    seat_scope_label = f"离线归档 · {seat_scope_label}"
            action_required = unread_real_count > 0
            account_name = cls._resolve_seat_account_name(
                canonical=canonical,
                latest_real=latest_real,
                latest_any=latest_any,
                runtime=runtime,
            )

            seat = {
                "account_id": int(canonical["id"]),
                "linked_account_ids": sorted(set(account_ids)),
                "seat_key": key,
                "seat_type": seat_type,
                "seat_scope_label": seat_scope_label,
                "queue_priority": cls._queue_priority_for_conversations(real_conversations),
                "action_required": action_required,
                "account_name": account_name,
                "display_name": canonical.get("display_name"),
                "nickname": canonical.get("nickname"),
                "xhs_user_id": canonical.get("xhs_user_id"),
                "avatar_url": avatar_url,
                "avatar_local_path": avatar_local_path,
                "account_state": "pending_reply" if action_required else (canonical.get("account_state") or "active"),
                "data_freshness": canonical.get("data_freshness") or runtime.get("runtime_scope") or "offline",
                "is_online": is_online,
                "online_reason": online_reason,
                "profile_source": canonical.get("profile_source"),
                "last_profile_source_at": canonical.get("last_profile_source_at"),
                "latest_real_message_at": latest_real.get("last_message_at") if latest_real else None,
                "latest_activity_at": (latest_any or latest_real or {}).get("last_message_at") if (latest_any or latest_real) else canonical.get("last_message_at"),
                "latest_preview": cls._pick_name(latest_any and latest_any.get("last_message_text"), latest_any and latest_any.get("title")),
                "latest_real_preview": cls._pick_name(latest_real and latest_real.get("last_message_text"), latest_real and latest_real.get("title")),
                "real_conversation_count": len(real_conversations),
                "notification_conversation_count": len(notification_conversations),
                "unread_real_count": unread_real_count,
                "unread_notification_count": unread_notification_count,
                "running_badge": (
                    "在线"
                    if is_online
                    else "离线待确认"
                    if runtime.get("is_running")
                    else "离线归档"
                    if seat_type == "notification_archive"
                    else "离线"
                ),
                "runtime": runtime,
                "tags": list(canonical.get("tags") or []),
                "risk_level": canonical.get("risk_level"),
                "remark": canonical.get("remark"),
            }

            seats.append(seat)
            for account_id in seat["linked_account_ids"]:
                seat_by_account_id[int(account_id)] = seat

        seats.sort(key=cls._seat_sort_key, reverse=True)

        running_seats = [item for item in seats if item.get("seat_type") == "running"]
        offline_snapshot_seats = [item for item in seats if item.get("seat_type") == "offline_snapshot"]
        archived_only_seats = [item for item in seats if item.get("seat_type") == "notification_archive"]
        latest_activity_at = max(
            [
                cls._parse_datetime(item.get("latest_activity_at"))
                for item in seats
                if cls._parse_datetime(item.get("latest_activity_at"))
            ],
            default=None,
        )
        summary = {
            "total_seats": len(seats),
            "running_seats": len(running_seats),
            "offline_snapshot_seats": len(offline_snapshot_seats),
            "actionable_seats": len([item for item in seats if item.get("action_required")]),
            "archived_only_seats": len(archived_only_seats),
            "real_conversations": sum(int(item.get("real_conversation_count") or 0) for item in seats),
            "notification_archives": sum(int(item.get("notification_conversation_count") or 0) for item in seats),
            "total_unread_real": sum(int(item.get("unread_real_count") or 0) for item in seats),
            "total_unread_notifications": sum(int(item.get("unread_notification_count") or 0) for item in seats),
            "running_slots": len({item["runtime"].get("slot_id") for item in running_seats if item.get("runtime") and item["runtime"].get("slot_id")}),
            "running_clouds": len({item["runtime"].get("cloud_instance_id") for item in running_seats if item.get("runtime") and item["runtime"].get("cloud_instance_id")}),
            "active_devices": len({item["runtime"].get("device_id") for item in running_seats if item.get("runtime") and item["runtime"].get("device_id")}),
            "profile_ready_accounts": len([item for item in seats if item.get("xhs_user_id") and item.get("avatar_url")]),
            "latest_activity_at": latest_activity_at,
        }
        return {
            "summary": summary,
            "seats": seats,
            "seat_by_account_id": seat_by_account_id,
            "conversations": conversations,
        }

    @classmethod
    async def _get_seat_registry(
        cls,
        db: AsyncSession,
        *,
        include_offline: bool = True,
        include_notification_seats: bool = False,
        search: Optional[str] = None,
    ) -> dict[str, Any]:
        ttl_seconds = cls._cache_ttl_seconds()
        if ttl_seconds <= 0:
            payload = await cls._build_seat_registry(
                db,
                include_offline=include_offline,
                include_notification_seats=include_notification_seats,
            )
            return cls._apply_registry_search(payload, search)

        cache_key = cls._cache_key(
            include_offline=include_offline,
            include_notification_seats=include_notification_seats,
        )
        now = monotonic()
        async with cls._registry_cache_lock:
            cached = cls._registry_cache.get(cache_key)
            if cached and float(cached.get("expires_at") or 0) > now:
                return cls._apply_registry_search(copy.deepcopy(cached["payload"]), search)

        payload = await cls._build_seat_registry(
            db,
            include_offline=include_offline,
            include_notification_seats=include_notification_seats,
        )

        async with cls._registry_cache_lock:
            cls._registry_cache[cache_key] = {
                "expires_at": now + ttl_seconds,
                "payload": copy.deepcopy(payload),
            }
        return cls._apply_registry_search(payload, search)

    @classmethod
    async def get_workbench(
        cls,
        db: AsyncSession,
        *,
        include_offline: bool = True,
        include_notification_seats: bool = False,
        search: Optional[str] = None,
    ) -> dict[str, Any]:
        profile_sync_device_ids = await XHSAccountProfileSyncService.schedule_auto_discovery()
        message_sync_device_ids = await XHSMessageCenterService.schedule_realtime_sync()
        registry = await cls._get_seat_registry(
            db,
            include_offline=include_offline,
            include_notification_seats=include_notification_seats,
            search=search,
        )
        return {
            "summary": registry["summary"],
            "latest_sync": await XHSMessageCenterService.get_latest_sync_run(db),
            "auto_sync": {
                "profile_device_ids": profile_sync_device_ids,
                "message_device_ids": message_sync_device_ids,
            },
            "seats": registry["seats"],
        }

    @classmethod
    async def get_seat_detail(
        cls,
        db: AsyncSession,
        account_id: int,
        *,
        source_mode: str = "database",
        queue: str = "all",
        include_offline: bool = True,
        include_notification_seats: bool = True,
    ) -> Optional[dict[str, Any]]:
        registry = await cls._get_seat_registry(
            db,
            include_offline=include_offline,
            include_notification_seats=include_notification_seats,
        )
        seat = registry["seat_by_account_id"].get(int(account_id))
        if not seat:
            return None
        effective_source_mode = source_mode
        effective_queue = queue
        if seat.get("seat_type") == "notification_archive":
            if effective_source_mode == "database":
                effective_source_mode = "notification"
            if effective_queue not in {"all", "archive"}:
                effective_queue = "archive"
        linked_account_ids = [int(item) for item in seat.get("linked_account_ids") or [account_id]]
        conversations = [
            item for item in registry["conversations"]
            if item.get("account_id") in linked_account_ids
        ]
        conversations = cls._dedupe_conversations(conversations)
        queue_counts = {
            "all": len([item for item in conversations if cls._matches_source_mode(item, effective_source_mode)]),
            "pending_reply": len([item for item in conversations if cls._matches_source_mode(item, "database") and cls._matches_queue_filter(item, "pending_reply")]),
            "overdue": len([item for item in conversations if cls._matches_source_mode(item, "database") and cls._matches_queue_filter(item, "overdue")]),
            "today": len([item for item in conversations if cls._matches_source_mode(item, "database") and cls._matches_queue_filter(item, "today")]),
            "follow_up": len([item for item in conversations if cls._matches_source_mode(item, "database") and cls._matches_queue_filter(item, "follow_up")]),
            "archive": len([item for item in conversations if cls._matches_source_mode(item, "notification")]),
        }
        filtered = [
            item for item in conversations
            if cls._matches_source_mode(item, effective_source_mode) and cls._matches_queue_filter(item, effective_queue)
        ]
        return {
            "seat": seat,
            "queue_counts": queue_counts,
            "conversations": filtered,
        }

    @classmethod
    async def get_conversation_messages(
        cls,
        db: AsyncSession,
        conversation_id: int,
        *,
        limit: int = 300,
        include_offline: bool = True,
        include_notification_seats: bool = True,
    ) -> Optional[dict[str, Any]]:
        conversation, messages = await XHSMessageCenterService.get_conversation_messages(db, conversation_id, limit=limit)
        if not conversation:
            return None
        registry = await cls._get_seat_registry(
            db,
            include_offline=include_offline,
            include_notification_seats=include_notification_seats,
        )
        seat = None
        account_id = conversation.get("account_id")
        if account_id is not None:
            seat = registry["seat_by_account_id"].get(int(account_id))
        return {
            "seat": seat,
            "conversation": conversation,
            "messages": messages,
        }

    @classmethod
    async def mark_conversation_read(
        cls,
        db: AsyncSession,
        conversation_id: int,
    ) -> Optional[dict[str, Any]]:
        payload = await XHSMessageCenterService.mark_conversation_read(db, conversation_id)
        if not payload:
            return None
        await AccountBindingService.sync_account_runtime_state(db, refresh_topology=False)
        await cls.invalidate_cache()
        conversation = payload.get("conversation") or {}
        if payload.get("changed"):
            try:
                from app.api.v1.websocket import push_message_center_update

                device_id = conversation.get("device_id")
                await push_message_center_update(
                    {
                        "mode": "mark_read",
                        "trigger": "web_open_conversation",
                        "changed": True,
                        "device_ids": [device_id] if device_id else [],
                        "conversation_ids": [conversation_id],
                        "summary": {
                            "read_conversation_id": conversation_id,
                            "previous_unread_count": payload.get("previous_unread_count", 0),
                        },
                    },
                    device_ids=[device_id] if device_id else None,
                )
            except Exception:
                pass
        return payload
