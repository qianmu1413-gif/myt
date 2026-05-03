from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.account_runtime_binding import AccountRuntimeBinding
from app.models.cloud_instance import CloudInstance
from app.models.device import Device
from app.models.message_center import XHSConversation
from app.models.slot import Slot
from app.services.slot_runtime_service import SlotRuntimeService


class AccountBindingService:
    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _clean_text(value: Any) -> Optional[str]:
        text = str(value or "").strip()
        return text or None

    @staticmethod
    def _is_placeholder_phone(value: Any) -> bool:
        text = str(value or "").strip()
        return bool(text) and text.startswith("xa") and len(text) <= 20

    @classmethod
    async def sync_account_runtime_state(
        cls,
        db: AsyncSession,
        *,
        refresh_topology: bool = False,
    ) -> dict[str, Any]:
        if refresh_topology:
            await SlotRuntimeService.sync_runtime_topology(db)

        accounts = (await db.execute(select(Account))).scalars().all()
        current_bindings = (
            await db.execute(
                select(AccountRuntimeBinding).where(AccountRuntimeBinding.is_current.is_(True))
            )
        ).scalars().all()
        slots = (await db.execute(select(Slot))).scalars().all()
        clouds = (await db.execute(select(CloudInstance))).scalars().all()
        devices = (await db.execute(select(Device))).scalars().all()

        slot_by_id = {int(item.id): item for item in slots if item.id is not None}
        cloud_by_id = {int(item.id): item for item in clouds if item.id is not None}
        device_by_id = {int(item.id): item for item in devices if item.id is not None}
        binding_by_account_id = {
            int(item.account_id): item
            for item in current_bindings
            if item.account_id is not None
        }

        unread_rows = await db.execute(
            select(
                XHSConversation.account_id,
                func.sum(
                    case(
                        (XHSConversation.source == "database", XHSConversation.unread_count),
                        else_=0,
                    )
                ),
                func.max(
                    case(
                        (XHSConversation.source == "database", XHSConversation.last_message_at),
                    )
                ),
                func.max(XHSConversation.last_message_at),
            )
            .where(XHSConversation.account_id.is_not(None))
            .group_by(XHSConversation.account_id)
        )
        unread_map = {
            int(account_id): {
                "unread_message_count": int(unread_count or 0),
                "last_message_at": real_last_message_at or any_last_message_at,
            }
            for account_id, unread_count, real_last_message_at, any_last_message_at in unread_rows.all()
            if account_id is not None
        }

        updated_count = 0
        for account in accounts:
            binding = binding_by_account_id.get(int(account.id))
            current_slot: Optional[Slot] = None
            current_cloud: Optional[CloudInstance] = None
            current_device: Optional[Device] = None
            if binding:
                current_slot = slot_by_id.get(int(binding.slot_id)) if binding.slot_id else None
                current_cloud = cloud_by_id.get(int(binding.cloud_instance_id)) if binding.cloud_instance_id else None
                current_device = device_by_id.get(int(current_cloud.local_device_id)) if current_cloud and current_cloud.local_device_id else None

            unread_info = unread_map.get(int(account.id), {})
            unread_count = int(unread_info.get("unread_message_count") or 0)
            last_message_at = unread_info.get("last_message_at")

            new_account_state = "pending_reply" if unread_count > 0 else "active"
            new_freshness = "realtime" if current_cloud and current_cloud.is_running else "offline"
            current_proxy_ip = cls._clean_text(getattr(current_device, "proxy_ip", None)) if current_device else None
            current_proxy_region = cls._clean_text(getattr(current_device, "proxy_region", None)) if current_device else None

            changed = False
            field_values = {
                "device_id": current_device.id if current_device else account.device_id,
                "last_runtime_slot_id": current_slot.id if current_slot else account.last_runtime_slot_id,
                "last_runtime_cloud_id": current_cloud.id if current_cloud else account.last_runtime_cloud_id,
                "data_freshness": new_freshness,
                "account_state": new_account_state,
                "unread_message_count": unread_count,
                "last_message_at": last_message_at or account.last_message_at,
            }
            if current_proxy_ip:
                field_values["current_ip"] = current_proxy_ip
            if current_proxy_region:
                field_values["proxy_region"] = current_proxy_region

            if getattr(account, "profile_synced_at", None) and not getattr(account, "last_profile_source_at", None):
                field_values["last_profile_source_at"] = getattr(account, "profile_synced_at", None)
            if getattr(account, "xhs_user_id", None) and not getattr(account, "profile_source", None):
                field_values["profile_source"] = "readonly_sync"

            for key, value in field_values.items():
                if getattr(account, key) != value:
                    setattr(account, key, value)
                    changed = True

            if changed:
                updated_count += 1

        await db.commit()
        return {
            "success": True,
            "account_count": len(accounts),
            "updated_count": updated_count,
            "current_binding_count": len(current_bindings),
        }

    @classmethod
    async def get_account_runtime_history(
        cls,
        db: AsyncSession,
        account_id: int,
    ) -> list[dict[str, Any]]:
        account = (
            await db.execute(
                select(Account).where(Account.id == account_id)
            )
        ).scalars().first()
        if not account:
            return []

        account_ids: set[int] = {int(account_id)}
        owner_user_id = str(getattr(account, "xhs_user_id", None) or "").strip()
        if owner_user_id:
            related_ids = (
                await db.execute(
                    select(Account.id).where(Account.xhs_user_id == owner_user_id)
                )
            ).scalars().all()
            account_ids.update(int(item) for item in related_ids if item is not None)
        else:
            phone = str(getattr(account, "phone", None) or "").strip()
            if phone and not cls._is_placeholder_phone(phone):
                related_ids = (
                    await db.execute(
                        select(Account.id).where(Account.phone == phone)
                    )
                ).scalars().all()
                account_ids.update(int(item) for item in related_ids if item is not None)

        query = (
            select(AccountRuntimeBinding, Slot, CloudInstance, Device)
            .join(Slot, Slot.id == AccountRuntimeBinding.slot_id)
            .outerjoin(CloudInstance, CloudInstance.id == AccountRuntimeBinding.cloud_instance_id)
            .outerjoin(Device, Device.id == CloudInstance.local_device_id)
            .where(AccountRuntimeBinding.account_id.in_(account_ids))
            .order_by(
                AccountRuntimeBinding.is_current.desc(),
                AccountRuntimeBinding.started_at.desc(),
                AccountRuntimeBinding.id.desc(),
            )
        )
        rows = (await db.execute(query)).all()
        results: list[dict[str, Any]] = []
        for binding, slot, cloud, device in rows:
            metadata = dict(binding.metadata_json or {})
            if bool(binding.is_current):
                metadata.setdefault("device_ip", cls._clean_text(getattr(device, "ip_address", None)))
                metadata.setdefault("proxy_ip", cls._clean_text(getattr(device, "proxy_ip", None)))
                metadata.setdefault("proxy_region", cls._clean_text(getattr(device, "proxy_region", None)))
                metadata.setdefault("runtime_ip", cls._clean_text(getattr(cloud, "runtime_ip", None)))
                metadata.setdefault("host_ip", cls._clean_text(getattr(cloud, "host_ip", None)))
            results.append(
                {
                    "id": binding.id,
                    "account_id": binding.account_id,
                    "slot_id": binding.slot_id,
                    "slot_name": slot.slot_name if slot else None,
                    "cloud_instance_id": binding.cloud_instance_id,
                    "cloud_name": cloud.cloud_name if cloud else None,
                    "cloud_provider_id": cloud.cloud_provider_id if cloud else None,
                    "local_device_id": cloud.local_device_id if cloud else None,
                    "device_name": device.device_name if device else None,
                    "device_port": device.port if device else None,
                    "bind_reason": binding.bind_reason,
                    "is_current": bool(binding.is_current),
                    "confidence": binding.confidence,
                    "started_at": binding.started_at,
                    "ended_at": binding.ended_at,
                    "metadata_json": metadata,
                }
            )
        return results

    @classmethod
    async def get_current_account_runtime(
        cls,
        db: AsyncSession,
        account_id: int,
    ) -> Optional[dict[str, Any]]:
        history = await cls.get_account_runtime_history(db, account_id)
        return history[0] if history else None
