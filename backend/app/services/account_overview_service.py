from __future__ import annotations

from collections import defaultdict
import ipaddress
import json
import re
from typing import Any, Optional

from sqlalchemy import case, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.account_profile_observation import AccountProfileObservation
from app.models.account_runtime_binding import AccountRuntimeBinding
from app.models.cloud_instance import CloudInstance
from app.models.device import Device
from app.models.message_center import XHSConversation
from app.models.slot import Slot
from app.services.account_manager import AccountManager
from app.services.moyunteng_endpoint_resolver import resolve_device_host
from app.services.slot_runtime_service import SlotRuntimeService


class AccountOverviewService:
    @staticmethod
    def _clean_text(value: Any) -> Optional[str]:
        text = str(value or "").strip()
        return text or None

    @staticmethod
    def _pick_first_present(*values: Any) -> Any:
        for value in values:
            if value is None:
                continue
            if isinstance(value, str):
                text = value.strip()
                if text:
                    return text
                continue
            return value
        return None

    @staticmethod
    def _resolve_runtime_host_ip(host_ip: Any, port: Any) -> Optional[str]:
        text = str(host_ip or "").strip()
        if not text:
            return None
        try:
            resolved = resolve_device_host(text, int(port))
        except Exception:
            resolved = text
        resolved_text = str(resolved or text).strip()
        return resolved_text or None

    @staticmethod
    def _infer_slot_index_from_device_port(port: Any) -> Optional[int]:
        try:
            value = int(port or 0)
        except (TypeError, ValueError):
            return None
        if value < 30001 or value % 100 != 1:
            return None
        slot_index = ((value - 30001) // 100) + 1
        return slot_index if slot_index > 0 else None

    @staticmethod
    def _positive_int(value: Any) -> Optional[int]:
        try:
            normalized = int(value)
        except (TypeError, ValueError):
            return None
        return normalized if normalized > 0 else None

    @classmethod
    def _slot_global_index(cls, slot: Optional[Slot], local_index: Any = None) -> Optional[int]:
        if slot is None:
            return cls._positive_int(local_index)
        local_value = cls._positive_int(local_index) or cls._positive_int(getattr(slot, "index_num", None))
        return SlotRuntimeService.resolve_global_slot_index(
            getattr(slot, "host_ip", None),
            local_value,
            fallback=local_value,
        )

    @classmethod
    def _build_bound_device_fallback_context(
        cls,
        device: Optional[Device],
        cloud: Optional[CloudInstance],
        slot: Optional[Slot],
    ) -> dict[str, Any]:
        device_port = getattr(device, "port", None)
        local_index = cls._positive_int(getattr(slot, "index_num", None)) or cls._infer_slot_index_from_device_port(device_port)
        slot_index = cls._slot_global_index(slot, local_index)
        return {
            "slot_id": getattr(slot, "id", None),
            "slot_name": getattr(slot, "slot_name", None) or (f"坑位{slot_index}" if slot_index else None),
            "slot_index": slot_index,
            "local_index": local_index,
            "cloud_instance_id": getattr(cloud, "id", None),
            "cloud_name": getattr(cloud, "cloud_name", None),
            "device_id": getattr(device, "id", None),
            "device_name": getattr(device, "device_name", None),
            "device_port": device_port,
            "runtime_ip": getattr(cloud, "runtime_ip", None),
            "host_ip": cls._resolve_runtime_host_ip(getattr(cloud, "host_ip", None), device_port),
            "proxy_ip": getattr(device, "proxy_ip", None),
            "proxy_region": getattr(device, "proxy_region", None),
            "status": getattr(cloud, "status", None),
            "is_running": bool(getattr(cloud, "is_running", False)),
        }

    @classmethod
    def _unique_texts(cls, values: list[Any]) -> list[str]:
        seen: set[str] = set()
        result: list[str] = []
        for value in values:
            text = cls._clean_text(value)
            if not text:
                continue
            key = text.casefold()
            if key in seen:
                continue
            seen.add(key)
            result.append(text)
        return result

    @classmethod
    def _is_generated_xhs_name(cls, value: Any) -> bool:
        text = cls._clean_text(value)
        if not text:
            return False
        if text in {
            "点击这里，填写简介",
            "完善你的位置信息",
            "浏览记录",
            "创作灵感",
            "钱包",
            "设置背景",
            "我的订单",
            "友好市集",
            "查看详情",
            "看过的笔记",
            "笔记",
            "收藏",
            "赞过",
            "获赞与收藏",
            "编辑资料",
            "编辑主页",
        }:
            return True
        if re.fullmatch(r"小红薯[0-9A-Z]+", text, flags=re.IGNORECASE):
            return True
        if "#" not in text or len(text) > 40:
            return False
        compact = text.replace("#", "")
        return len(compact) >= 5 and bool(re.fullmatch(r"[A-Za-z0-9一-鿿]+", compact))

    @classmethod
    def _pick_current_name(
        cls,
        *,
        account: dict[str, Any],
        observation_names: list[str],
        conversation_names: list[str],
    ) -> str:
        primary = (
            cls._clean_text(account.get("display_name"))
            or cls._clean_text(account.get("nickname"))
            or cls._clean_text(account.get("xhs_user_id"))
            or cls._clean_text(account.get("phone"))
        )
        fresher_names = cls._unique_texts([*observation_names, *conversation_names])
        if primary and not cls._is_generated_xhs_name(primary):
            return primary
        for item in fresher_names:
            if primary and item.casefold() == primary.casefold():
                continue
            if not cls._is_generated_xhs_name(item):
                return item
        if primary:
            return primary
        if fresher_names:
            return fresher_names[0]
        return f"账号 {int(account.get('id') or 0)}"

    @staticmethod
    def _is_private_like_ip(value: Any) -> bool:
        text = str(value or "").strip()
        if not text:
            return True
        try:
            parsed = ipaddress.ip_address(text)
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
    def _pick_first_public_ip(cls, *values: Any) -> Optional[str]:
        for value in values:
            text = cls._clean_text(value)
            if not text or cls._is_private_like_ip(text):
                continue
            return text
        return None

    @classmethod
    def _public_ip_candidates(cls, values: list[Any]) -> list[str]:
        return [
            item
            for item in cls._unique_texts(values)
            if item and not cls._is_private_like_ip(item)
        ]

    @classmethod
    def _runtime_proxy_ip(cls, item: Any) -> Optional[str]:
        if not isinstance(item, dict):
            return None
        return cls._clean_text(item.get("proxy_ip"))

    @staticmethod
    def _normalize_status(value: Any) -> str:
        if value is None:
            return ""
        return str(getattr(value, "value", value) or "").strip().lower()

    @staticmethod
    def _time_sort_value(value: Any) -> float:
        if value is None:
            return 0.0
        if hasattr(value, "timestamp"):
            try:
                return float(value.timestamp())
            except Exception:
                return 0.0
        try:
            return float(value)
        except Exception:
            return 0.0

    @staticmethod
    def _is_placeholder_phone(value: Any) -> bool:
        text = str(value or "").strip()
        return bool(text) and text.startswith("xa") and len(text) <= 20

    @classmethod
    def _logical_account_key(cls, item: dict[str, Any]) -> str:
        uid = cls._clean_text(item.get("xhs_user_id"))
        if uid:
            return f"uid:{uid.casefold()}"

        phone = cls._clean_text(item.get("phone"))
        if phone and not cls._is_placeholder_phone(phone):
            return f"phone:{phone}"

        fallback = item.get("id") or cls._clean_text(
            item.get("current_name") or item.get("display_name") or item.get("nickname")
        )
        return f"account:{fallback or 'unknown'}"

    @classmethod
    def _status_priority(cls, value: Any) -> int:
        return {
            "active": 3,
            "pending": 2,
            "banned": 1,
        }.get(cls._normalize_status(value), 0)

    @classmethod
    def _pick_primary_item(cls, items: list[dict[str, Any]]) -> dict[str, Any]:
        def priority(item: dict[str, Any]) -> tuple[Any, ...]:
            return (
                1 if item.get("is_running") else 0,
                1 if cls._pick_first_present(
                    item.get("current_cloud_name"),
                    item.get("current_device_name"),
                    item.get("current_slot_id"),
                    item.get("current_slot_name"),
                ) else 0,
                1 if not bool(item.get("is_auto_created")) else 0,
                cls._status_priority(item.get("status")),
                1 if cls._clean_text(item.get("phone")) and not cls._is_placeholder_phone(item.get("phone")) else 0,
                1 if cls._pick_first_present(item.get("current_name"), item.get("display_name"), item.get("nickname")) else 0,
                1 if cls._pick_first_present(item.get("avatar_url"), item.get("avatar_local_path")) else 0,
                int(item.get("unread_message_count") or 0),
                int(item.get("followers_count") or 0),
                cls._time_sort_value(
                    item.get("last_message_at")
                    or item.get("last_active_at")
                    or item.get("last_login")
                    or item.get("profile_synced_at")
                    or item.get("last_profile_source_at")
                ),
                int(item.get("id") or 0),
            )

        return max(items, key=priority) if items else {}

    @classmethod
    def _summarize_status(cls, items: list[dict[str, Any]]) -> str:
        for candidate in ("active", "pending", "banned"):
            if any(cls._normalize_status(item.get("status")) == candidate for item in items):
                return candidate
        return cls._normalize_status(items[0].get("status")) if items else "pending"

    @classmethod
    def _unique_runtime_preview(cls, values: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen: set[tuple[Any, ...]] = set()
        result: list[dict[str, Any]] = []
        for item in values:
            if not isinstance(item, dict):
                continue
            key = (
                item.get("slot_id"),
                item.get("slot_index"),
                item.get("cloud_instance_id"),
                item.get("cloud_name"),
                item.get("device_id"),
                item.get("device_name"),
                item.get("started_at"),
                bool(item.get("is_current")),
            )
            if key in seen:
                continue
            seen.add(key)
            result.append(item)

        result.sort(
            key=lambda item: (
                1 if item.get("is_current") else 0,
                1 if item.get("is_running") else 0,
                cls._time_sort_value(item.get("started_at") or item.get("ended_at")),
            ),
            reverse=True,
        )
        return result

    @classmethod
    def _dedupe_overview_items(cls, items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for item in items:
            groups[cls._logical_account_key(item)].append(item)

        deduped: list[dict[str, Any]] = []
        for group in groups.values():
            primary = cls._pick_primary_item(group)
            running_group = [item for item in group if item.get("is_running")]
            running_primary = cls._pick_primary_item(running_group) if running_group else primary

            current_name = (
                cls._pick_first_present(
                    running_primary.get("current_name"),
                    primary.get("current_name"),
                    primary.get("display_name"),
                    primary.get("nickname"),
                    *(item.get("current_name") for item in group),
                    *(item.get("display_name") for item in group),
                    *(item.get("nickname") for item in group),
                    primary.get("xhs_user_id"),
                    primary.get("phone"),
                )
                or f"账号 {primary.get('id')}"
            )

            real_phone = next(
                (
                    phone
                    for phone in (cls._clean_text(item.get("phone")) for item in group)
                    if phone and not cls._is_placeholder_phone(phone)
                ),
                None,
            )

            runtime_proxy_values = [
                cls._runtime_proxy_ip(runtime)
                for item in group
                for runtime in (item.get("runtime_history_preview") or [])
            ]
            current_ip = cls._pick_first_public_ip(
                *runtime_proxy_values,
                running_primary.get("current_ip"),
                primary.get("current_ip"),
                *(item.get("current_ip") for item in group),
            )

            runtime_history_preview = cls._unique_runtime_preview(
                [
                    runtime
                    for item in group
                    for runtime in (item.get("runtime_history_preview") or [])
                    if isinstance(runtime, dict)
                ]
            )

            name_history = cls._unique_texts(
                [
                    *(item.get("current_name") for item in group),
                    *(item.get("display_name") for item in group),
                    *(item.get("nickname") for item in group),
                    *(value for item in group for value in (item.get("name_history") or [])),
                ]
            )
            name_history = [
                item
                for item in name_history
                if item.casefold() != str(current_name).casefold()
            ]

            ip_history = cls._public_ip_candidates(
                [
                    *runtime_proxy_values,
                    *(item.get("current_ip") for item in group),
                    *(value for item in group for value in (item.get("ip_history") or [])),
                ]
            )
            current_ip_key = str(current_ip).casefold() if current_ip else None
            ip_history = [
                item
                for item in ip_history
                if not current_ip_key or item.casefold() != current_ip_key
            ]

            deduped.append(
                {
                    **primary,
                    "phone": real_phone or cls._clean_text(primary.get("phone")) or "",
                    "current_name": str(current_name),
                    "nickname": cls._pick_first_present(primary.get("nickname"), *(item.get("nickname") for item in group)),
                    "display_name": cls._pick_first_present(primary.get("display_name"), *(item.get("display_name") for item in group)),
                    "xhs_user_id": cls._pick_first_present(primary.get("xhs_user_id"), *(item.get("xhs_user_id") for item in group)),
                    "status": cls._summarize_status(group),
                    "is_running": any(item.get("is_running") for item in group),
                    "unread_message_count": max(int(item.get("unread_message_count") or 0) for item in group),
                    "followers_count": max(int(item.get("followers_count") or 0) for item in group),
                    "notes_count": max(int(item.get("notes_count") or 0) for item in group),
                    "current_ip": current_ip,
                    "proxy_region": cls._pick_first_present(primary.get("proxy_region"), *(item.get("proxy_region") for item in group)),
                    "bound_device_name": cls._pick_first_present(primary.get("bound_device_name"), *(item.get("bound_device_name") for item in group)),
                    "current_slot_id": cls._pick_first_present(running_primary.get("current_slot_id"), primary.get("current_slot_id")),
                    "current_slot_name": cls._pick_first_present(running_primary.get("current_slot_name"), primary.get("current_slot_name")),
                    "current_slot_index": cls._pick_first_present(running_primary.get("current_slot_index"), primary.get("current_slot_index")),
                    "current_local_index": cls._pick_first_present(running_primary.get("current_local_index"), primary.get("current_local_index")),
                    "current_cloud_instance_id": cls._pick_first_present(
                        running_primary.get("current_cloud_instance_id"),
                        primary.get("current_cloud_instance_id"),
                    ),
                    "current_cloud_name": cls._pick_first_present(running_primary.get("current_cloud_name"), primary.get("current_cloud_name")),
                    "current_device_id": cls._pick_first_present(running_primary.get("current_device_id"), primary.get("current_device_id")),
                    "current_device_name": cls._pick_first_present(running_primary.get("current_device_name"), primary.get("current_device_name")),
                    "current_device_port": cls._pick_first_present(running_primary.get("current_device_port"), primary.get("current_device_port")),
                    "current_runtime_ip": cls._pick_first_present(running_primary.get("current_runtime_ip"), primary.get("current_runtime_ip")),
                    "current_host_ip": cls._pick_first_present(running_primary.get("current_host_ip"), primary.get("current_host_ip")),
                    "name_history": name_history,
                    "ip_history": ip_history,
                    "runtime_history_count": max(
                        len(runtime_history_preview),
                        max(int(item.get("runtime_history_count") or 0) for item in group),
                    ),
                    "runtime_history_preview": runtime_history_preview[:3],
                }
            )

        return deduped

    @classmethod
    def _build_summary(cls, items: list[dict[str, Any]]) -> dict[str, int]:
        return {
            "total_accounts": len(items),
            "running_accounts": sum(1 for item in items if item["is_running"]),
            "offline_accounts": sum(1 for item in items if not item["is_running"]),
            "pending_accounts": sum(1 for item in items if cls._normalize_status(item.get("status")) == "pending"),
            "active_accounts": sum(1 for item in items if cls._normalize_status(item.get("status")) == "active"),
            "banned_accounts": sum(1 for item in items if cls._normalize_status(item.get("status")) == "banned"),
            "profile_ready_accounts": sum(
                1
                for item in items
                if cls._clean_text(item.get("xhs_user_id")) and cls._clean_text(item.get("current_name"))
            ),
            "accounts_with_name_history": sum(1 for item in items if item["name_history"]),
            "accounts_with_ip_history": sum(1 for item in items if item["ip_history"]),
        }

    @classmethod
    def _build_runtime_preview(
        cls,
        binding: AccountRuntimeBinding,
        slot: Optional[Slot],
        cloud: Optional[CloudInstance],
        device: Optional[Device],
    ) -> dict[str, Any]:
        metadata = binding.metadata_json if isinstance(binding.metadata_json, dict) else {}
        is_current = bool(getattr(binding, "is_current", False))
        device_port = getattr(device, "port", None)
        local_index = cls._positive_int(getattr(slot, "index_num", None))
        slot_index = cls._slot_global_index(slot, local_index)
        return {
            "slot_id": binding.slot_id,
            "slot_name": getattr(slot, "slot_name", None),
            "slot_index": slot_index,
            "local_index": local_index,
            "cloud_instance_id": binding.cloud_instance_id,
            "cloud_name": getattr(cloud, "cloud_name", None),
            "device_id": getattr(device, "id", None),
            "device_name": getattr(device, "device_name", None),
            "device_port": device_port,
            "runtime_ip": getattr(cloud, "runtime_ip", None),
            "host_ip": cls._resolve_runtime_host_ip(getattr(cloud, "host_ip", None), device_port),
            "proxy_ip": metadata.get("proxy_ip") or (getattr(device, "proxy_ip", None) if is_current else None),
            "proxy_region": metadata.get("proxy_region") or (getattr(device, "proxy_region", None) if is_current else None),
            "status": getattr(cloud, "status", None),
            "is_running": bool(getattr(cloud, "is_running", False)),
            "is_current": is_current,
            "started_at": getattr(binding, "started_at", None),
            "ended_at": getattr(binding, "ended_at", None),
        }

    @classmethod
    async def get_overview(
        cls,
        db: AsyncSession,
        *,
        search: Optional[str] = None,
        running_only: bool = False,
        limit: int = 2000,
        include_hidden_accounts: bool = False,
    ) -> dict[str, Any]:
        query = select(Account)
        if not include_hidden_accounts:
            query = query.where(AccountManager.user_visible_account_condition())
        search_text = cls._clean_text(search)
        if search_text:
            keyword = f"%{search_text}%"
            query = query.where(
                or_(
                    Account.phone.ilike(keyword),
                    Account.nickname.ilike(keyword),
                    Account.display_name.ilike(keyword),
                    Account.xhs_user_id.ilike(keyword),
                    Account.current_ip.ilike(keyword),
                    Account.proxy_region.ilike(keyword),
                )
            )

        freshness_rank = case(
            (Account.data_freshness == "realtime", 2),
            (Account.data_freshness == "cached", 1),
            else_=0,
        )
        query = query.order_by(
            freshness_rank.desc(),
            Account.unread_message_count.desc(),
            Account.last_message_at.is_(None),
            Account.last_message_at.desc(),
            Account.last_login.is_(None),
            Account.last_login.desc(),
            Account.updated_at.desc(),
            Account.created_at.desc(),
        )
        if limit and int(limit) > 0:
            query = query.limit(int(limit))

        accounts = (await db.execute(query)).scalars().all()
        if not accounts:
            return {
                "summary": {
                    "total_accounts": 0,
                    "running_accounts": 0,
                    "offline_accounts": 0,
                    "pending_accounts": 0,
                    "active_accounts": 0,
                    "banned_accounts": 0,
                    "profile_ready_accounts": 0,
                    "accounts_with_name_history": 0,
                    "accounts_with_ip_history": 0,
                },
                "accounts": [],
            }

        enriched_accounts = await AccountManager.enrich_accounts(db, accounts)
        account_ids = [int(item["id"]) for item in enriched_accounts if item.get("id") is not None]
        bound_device_ids = sorted(
            {
                int(device_id)
                for item in enriched_accounts
                for device_id in (item.get("device_id"), item.get("current_runtime_device_id"))
                if device_id not in (None, "")
            }
        )

        bound_device_context_by_id: dict[int, dict[str, Any]] = {}
        if bound_device_ids:
            bound_device_rows = (
                await db.execute(
                    select(Device, CloudInstance, Slot)
                    .outerjoin(CloudInstance, CloudInstance.local_device_id == Device.id)
                    .outerjoin(Slot, Slot.id == CloudInstance.slot_id)
                    .where(Device.id.in_(bound_device_ids))
                    .order_by(
                        Device.id,
                        CloudInstance.is_running.desc(),
                        CloudInstance.updated_at.desc(),
                        CloudInstance.id.desc(),
                    )
                )
            ).all()
            for device, cloud, slot in bound_device_rows:
                if device is None or device.id is None or int(device.id) in bound_device_context_by_id:
                    continue
                bound_device_context_by_id[int(device.id)] = cls._build_bound_device_fallback_context(device, cloud, slot)

        observation_rows: list[AccountProfileObservation] = []
        try:
            observation_rows = (
                await db.execute(
                    select(AccountProfileObservation)
                    .where(AccountProfileObservation.account_id.in_(account_ids))
                    .order_by(
                        AccountProfileObservation.account_id,
                        AccountProfileObservation.observed_at.desc(),
                        AccountProfileObservation.id.desc(),
                    )
                )
            ).scalars().all()
        except Exception:
            observation_rows = []

        observation_names_by_account: dict[int, list[str]] = defaultdict(list)
        observation_ips_by_account: dict[int, list[str]] = defaultdict(list)
        observation_avatar_by_account: dict[int, str] = {}
        account_uid_by_id = {
            int(item["id"]): cls._clean_text(item.get("xhs_user_id"))
            for item in enriched_accounts
            if item.get("id") is not None
        }
        for row in observation_rows:
            if row.account_id is None:
                continue
            account_id = int(row.account_id)
            payload = row.payload_json if isinstance(row.payload_json, dict) else {}
            if not isinstance(payload, dict):
                try:
                    payload = json.loads(payload or "{}")
                except Exception:
                    payload = {}
            if str(getattr(row, "source", "") or "").strip().lower() == "shadow_profile_reconciled":
                if int(payload.get("match_score") or 0) < 95:
                    continue
            if str(getattr(row, "source", "") or "").strip().lower() == "readonly_sync":
                observed_red_id = cls._clean_text(payload.get("owner_red_id"))
                account_uid = account_uid_by_id.get(account_id)
                if (
                    observed_red_id
                    and account_uid
                    and observed_red_id != account_uid
                    and cls._clean_text(row.observed_xhs_user_id) != account_uid
                ):
                    continue
            observation_names_by_account[account_id].extend(
                value
                for value in (
                    row.observed_name,
                    row.observed_display_name,
                    row.observed_nickname,
                )
                if cls._clean_text(value)
            )
            if cls._clean_text(row.observed_ip):
                observation_ips_by_account[account_id].append(str(row.observed_ip).strip())
            if not observation_avatar_by_account.get(account_id):
                avatar_value = cls._clean_text(row.avatar_url) or AccountManager._local_asset_to_public_url(row.avatar_local_path)
                if avatar_value:
                    observation_avatar_by_account[account_id] = avatar_value

        conversation_name_rows = (
            await db.execute(
                select(XHSConversation.account_id, XHSConversation.owner_name)
                .where(
                    XHSConversation.account_id.in_(account_ids),
                    XHSConversation.owner_name.is_not(None),
                )
                .order_by(
                    XHSConversation.account_id,
                    XHSConversation.last_synced_at.desc(),
                    XHSConversation.id.desc(),
                )
            )
        ).all()
        conversation_names_by_account: dict[int, list[str]] = defaultdict(list)
        for account_id, owner_name in conversation_name_rows:
            if account_id is None:
                continue
            name = cls._clean_text(owner_name)
            if name:
                conversation_names_by_account[int(account_id)].append(name)

        runtime_rows = (
            await db.execute(
                select(AccountRuntimeBinding, Slot, CloudInstance, Device)
                .join(Slot, Slot.id == AccountRuntimeBinding.slot_id)
                .outerjoin(CloudInstance, CloudInstance.id == AccountRuntimeBinding.cloud_instance_id)
                .outerjoin(Device, Device.id == CloudInstance.local_device_id)
                .where(AccountRuntimeBinding.account_id.in_(account_ids))
                .order_by(
                    AccountRuntimeBinding.account_id,
                    AccountRuntimeBinding.is_current.desc(),
                    AccountRuntimeBinding.started_at.desc(),
                    AccountRuntimeBinding.id.desc(),
                )
            )
        ).all()

        runtime_history_by_account: dict[int, list[dict[str, Any]]] = defaultdict(list)
        for binding, slot, cloud, device in runtime_rows:
            if binding.account_id is None:
                continue
            account_id = int(binding.account_id)
            runtime_history_by_account[account_id].append(
                cls._build_runtime_preview(binding, slot, cloud, device)
            )

        items: list[dict[str, Any]] = []
        for account in enriched_accounts:
            account_id = int(account["id"])
            fallback_device_context = {}
            fallback_device_id = cls._pick_first_present(
                account.get("device_id"),
                account.get("current_runtime_device_id"),
            )
            if fallback_device_id not in (None, ""):
                with_context = bound_device_context_by_id.get(int(fallback_device_id))
                if with_context:
                    fallback_device_context = with_context
            current_name = cls._pick_current_name(
                account=account,
                observation_names=observation_names_by_account.get(account_id, []),
                conversation_names=conversation_names_by_account.get(account_id, []),
            )
            runtime_history = runtime_history_by_account.get(account_id, [])
            current_runtime = next(
                (item for item in runtime_history if item.get("is_current")),
                None,
            )
            primary_runtime = runtime_history[0] if runtime_history else None
            current_ip = cls._pick_first_public_ip(
                cls._runtime_proxy_ip(current_runtime),
                account.get("current_ip"),
                *(cls._runtime_proxy_ip(item) for item in runtime_history),
                *observation_ips_by_account.get(account_id, []),
            )
            is_running = bool(current_runtime and current_runtime.get("is_current") and current_runtime.get("is_running"))
            current_slot_name = (
                account.get("current_slot_name")
                or (current_runtime or {}).get("slot_name")
                or (primary_runtime or {}).get("slot_name")
                or fallback_device_context.get("slot_name")
            )
            current_cloud_name = (
                account.get("current_cloud_name")
                or (current_runtime or {}).get("cloud_name")
                or (primary_runtime or {}).get("cloud_name")
                or fallback_device_context.get("cloud_name")
            )
            current_device_name = (
                account.get("bound_device_name")
                or (current_runtime or {}).get("device_name")
                or (primary_runtime or {}).get("device_name")
                or fallback_device_context.get("device_name")
            )

            name_candidates = cls._unique_texts(
                [
                    account.get("display_name"),
                    account.get("nickname"),
                    *observation_names_by_account.get(account_id, []),
                    *conversation_names_by_account.get(account_id, []),
                ]
            )
            name_history = [item for item in name_candidates if item.casefold() != current_name.casefold()]

            ip_candidates = cls._public_ip_candidates(
                [
                    *(cls._runtime_proxy_ip(item) for item in runtime_history),
                    account.get("current_ip"),
                    *observation_ips_by_account.get(account_id, []),
                ]
            )
            ip_history = []
            current_ip_key = current_ip.casefold() if current_ip else None
            for item in ip_candidates:
                if current_ip_key and item.casefold() == current_ip_key:
                    continue
                ip_history.append(item)

            avatar_url = account.get("avatar_url") or observation_avatar_by_account.get(account_id)
            avatar_local_path = account.get("avatar_local_path")
            if avatar_local_path and not avatar_url:
                avatar_url = AccountManager._local_asset_to_public_url(avatar_local_path)

            item = {
                "id": account_id,
                "phone": account.get("phone") or "",
                "current_name": current_name,
                "nickname": account.get("nickname"),
                "display_name": account.get("display_name"),
                "xhs_user_id": account.get("xhs_user_id"),
                "avatar_url": avatar_url,
                "avatar_local_path": avatar_local_path,
                "status": account.get("status"),
                "is_auto_created": bool(account.get("is_auto_created")),
                "account_state": account.get("account_state"),
                "data_freshness": account.get("data_freshness"),
                "tags": account.get("tags") or [],
                "remark": account.get("remark") or "",
                "is_running": is_running,
                "register_date": account.get("register_date"),
                "created_at": account.get("created_at"),
                "profile_synced_at": account.get("profile_synced_at"),
                "last_profile_source_at": account.get("last_profile_source_at"),
                "last_login": account.get("last_login"),
                "last_active_at": account.get("last_active_at"),
                "last_message_at": account.get("last_message_at"),
                "unread_message_count": int(account.get("unread_message_count") or 0),
                "followers_count": int(account.get("followers_count") or 0),
                "notes_count": int(account.get("notes_count") or 0),
                "current_ip": current_ip,
                "proxy_region": account.get("proxy_region"),
                "bound_device_name": account.get("bound_device_name"),
                "current_slot_id": (
                    account.get("current_slot_id")
                    or (current_runtime or {}).get("slot_id")
                    or (primary_runtime or {}).get("slot_id")
                    or fallback_device_context.get("slot_id")
                ),
                "current_slot_name": current_slot_name,
                "current_slot_index": (
                    account.get("current_slot_index")
                    or (current_runtime or {}).get("slot_index")
                    or (primary_runtime or {}).get("slot_index")
                    or fallback_device_context.get("slot_index")
                ),
                "current_local_index": (
                    account.get("current_local_index")
                    or (current_runtime or {}).get("local_index")
                    or (primary_runtime or {}).get("local_index")
                    or fallback_device_context.get("local_index")
                ),
                "current_cloud_instance_id": (
                    account.get("current_cloud_instance_id")
                    or (current_runtime or {}).get("cloud_instance_id")
                    or (primary_runtime or {}).get("cloud_instance_id")
                    or fallback_device_context.get("cloud_instance_id")
                ),
                "current_cloud_name": current_cloud_name,
                "current_device_id": (
                    account.get("current_runtime_device_id")
                    or account.get("device_id")
                    or (current_runtime or {}).get("device_id")
                    or (primary_runtime or {}).get("device_id")
                    or fallback_device_context.get("device_id")
                ),
                "current_device_name": current_device_name,
                "current_device_port": (
                    (current_runtime or {}).get("device_port")
                    or (primary_runtime or {}).get("device_port")
                    or fallback_device_context.get("device_port")
                ),
                "current_runtime_ip": (
                    (current_runtime or {}).get("runtime_ip")
                    or (primary_runtime or {}).get("runtime_ip")
                    or fallback_device_context.get("runtime_ip")
                ),
                "current_host_ip": (
                    (current_runtime or {}).get("host_ip")
                    or (primary_runtime or {}).get("host_ip")
                    or fallback_device_context.get("host_ip")
                ),
                "name_history": name_history,
                "ip_history": ip_history,
                "runtime_history_count": len(runtime_history),
                "runtime_history_preview": runtime_history[:3],
            }
            items.append(item)

        items = cls._dedupe_overview_items(items)
        if not include_hidden_accounts:
            items = AccountManager.filter_user_visible_accounts(items)
        if running_only:
            items = [item for item in items if item["is_running"]]

        items.sort(
            key=lambda item: (
                0 if item["is_running"] else 1,
                0 if cls._normalize_status(item.get("status")) == "active" else 1,
                -int(item.get("unread_message_count") or 0),
                -cls._time_sort_value(
                    item.get("last_message_at") or item.get("last_login") or item.get("profile_synced_at")
                ),
                str(item.get("current_name") or "").casefold(),
            )
        )

        summary = cls._build_summary(items)

        return {"summary": summary, "accounts": items}

    @classmethod
    async def get_basic_overview(
        cls,
        db: AsyncSession,
        *,
        search: Optional[str] = None,
        running_only: bool = False,
        limit: int = 300,
        include_hidden_accounts: bool = False,
    ) -> dict[str, Any]:
        query = select(Account)
        if not include_hidden_accounts:
            query = query.where(AccountManager.user_visible_account_condition())
        search_text = cls._clean_text(search)
        if search_text:
            keyword = f"%{search_text}%"
            query = query.where(
                or_(
                    Account.phone.ilike(keyword),
                    Account.nickname.ilike(keyword),
                    Account.display_name.ilike(keyword),
                    Account.xhs_user_id.ilike(keyword),
                    Account.current_ip.ilike(keyword),
                    Account.proxy_region.ilike(keyword),
                )
            )

        freshness_rank = case(
            (Account.data_freshness == "realtime", 2),
            (Account.data_freshness == "cached", 1),
            else_=0,
        )
        query = query.order_by(
            freshness_rank.desc(),
            Account.unread_message_count.desc(),
            Account.last_message_at.is_(None),
            Account.last_message_at.desc(),
            Account.last_login.is_(None),
            Account.last_login.desc(),
            Account.updated_at.desc(),
            Account.created_at.desc(),
        )
        if limit and int(limit) > 0:
            query = query.limit(int(limit))

        accounts = (await db.execute(query)).scalars().all()
        account_ids = [int(account.id) for account in accounts if account.id is not None]
        observation_avatars = await cls._load_observation_avatar_fallbacks(db, account_ids)
        items: list[dict[str, Any]] = []
        for account in accounts:
            item = AccountManager._serialize_account(account)
            account_id = int(item.get("id") or 0)
            if not item.get("avatar_url") and not item.get("avatar_local_path"):
                fallback_avatar = observation_avatars.get(account_id)
                if fallback_avatar:
                    item["avatar_url"], item["avatar_local_path"] = fallback_avatar
            current_name = (
                cls._clean_text(item.get("display_name"))
                or cls._clean_text(item.get("nickname"))
                or cls._clean_text(item.get("xhs_user_id"))
                or cls._clean_text(item.get("phone"))
                or f"账号 {account_id}"
            )
            item.update(
                {
                    "current_name": current_name,
                    "is_running": False,
                    "name_history": [],
                    "ip_history": [],
                    "runtime_history_count": 0,
                    "runtime_history_preview": [],
                }
            )
            items.append(item)

        if not include_hidden_accounts:
            items = AccountManager.filter_user_visible_accounts(items)
        if running_only:
            items = [item for item in items if item["is_running"]]

        return {"summary": cls._build_summary(items), "accounts": items}

    @classmethod
    async def _load_observation_avatar_fallbacks(
        cls,
        db: AsyncSession,
        account_ids: list[int],
    ) -> dict[int, tuple[Optional[str], Optional[str]]]:
        if not account_ids:
            return {}

        rows = (
            await db.execute(
                select(AccountProfileObservation)
                .where(
                    AccountProfileObservation.account_id.in_(account_ids),
                    or_(
                        AccountProfileObservation.avatar_url.is_not(None),
                        AccountProfileObservation.avatar_local_path.is_not(None),
                    ),
                )
                .order_by(
                    AccountProfileObservation.account_id,
                    AccountProfileObservation.observed_at.desc(),
                    AccountProfileObservation.id.desc(),
                )
            )
        ).scalars().all()

        avatars: dict[int, tuple[Optional[str], Optional[str]]] = {}
        for row in rows:
            if row.account_id is None or int(row.account_id) in avatars:
                continue
            avatar_url, avatar_local_path = AccountManager._normalize_avatar_fields(
                row.avatar_url,
                row.avatar_local_path,
            )
            if avatar_url or avatar_local_path:
                avatars[int(row.account_id)] = (avatar_url, avatar_local_path)
        return avatars
