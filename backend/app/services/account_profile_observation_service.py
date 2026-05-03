from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.account_profile_observation import AccountProfileObservation
from app.models.cloud_instance import CloudInstance
from app.models.device import Device
from app.models.slot import Slot


class AccountProfileObservationService:
    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _clean_text(value: Any) -> Optional[str]:
        text = str(value or "").strip()
        return text or None

    @classmethod
    def _signature(cls, payload: dict[str, Any]) -> tuple[Any, ...]:
        return (
            cls._clean_text(payload.get("observed_name")),
            cls._clean_text(payload.get("observed_display_name")),
            cls._clean_text(payload.get("observed_nickname")),
            cls._clean_text(payload.get("observed_xhs_user_id")),
            cls._clean_text(payload.get("observed_ip")),
            cls._clean_text(payload.get("proxy_region")),
            cls._clean_text(payload.get("avatar_url")),
            cls._clean_text(payload.get("avatar_local_path")),
            payload.get("slot_id"),
            payload.get("cloud_instance_id"),
            payload.get("device_id"),
        )

    @classmethod
    def _build_context_payload(
        cls,
        *,
        account: Account,
        device: Optional[Device] = None,
        slot: Optional[Slot] = None,
        cloud: Optional[CloudInstance] = None,
        payload_json: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        payload = dict(payload_json or {})
        payload.setdefault("account_current_ip", cls._clean_text(getattr(account, "current_ip", None)))
        payload.setdefault("account_proxy_region", cls._clean_text(getattr(account, "proxy_region", None)))
        payload.setdefault("device_ip_address", cls._clean_text(getattr(device, "ip_address", None)))
        payload.setdefault("device_proxy_ip", cls._clean_text(getattr(device, "proxy_ip", None)))
        payload.setdefault("device_proxy_region", cls._clean_text(getattr(device, "proxy_region", None)))
        payload.setdefault("slot_id", int(slot.id) if slot and slot.id is not None else None)
        payload.setdefault("cloud_instance_id", int(cloud.id) if cloud and cloud.id is not None else None)
        payload.setdefault("cloud_runtime_ip", cls._clean_text(getattr(cloud, "runtime_ip", None)))
        payload.setdefault("cloud_host_ip", cls._clean_text(getattr(cloud, "host_ip", None)))
        return payload

    @classmethod
    async def record_observation(
        cls,
        db: AsyncSession,
        *,
        account: Account,
        source: str,
        owner_profile: Optional[dict[str, Any]] = None,
        device: Optional[Device] = None,
        slot: Optional[Slot] = None,
        cloud: Optional[CloudInstance] = None,
        payload_json: Optional[dict[str, Any]] = None,
        dedupe_window_seconds: int = 600,
    ) -> Optional[AccountProfileObservation]:
        owner_profile = dict(owner_profile or {})
        context_payload = cls._build_context_payload(
            account=account,
            device=device,
            slot=slot,
            cloud=cloud,
            payload_json=payload_json,
        )
        payload = {
            "account_id": int(account.id),
            "source": str(source or "profile_sync").strip() or "profile_sync",
            "observed_name": cls._clean_text(owner_profile.get("owner_name"))
            or cls._clean_text(getattr(account, "display_name", None))
            or cls._clean_text(getattr(account, "nickname", None)),
            "observed_display_name": cls._clean_text(getattr(account, "display_name", None)),
            "observed_nickname": cls._clean_text(getattr(account, "nickname", None)),
            "observed_xhs_user_id": cls._clean_text(owner_profile.get("owner_user_id"))
            or cls._clean_text(getattr(account, "xhs_user_id", None)),
            "observed_ip": cls._clean_text(getattr(device, "proxy_ip", None))
            or cls._clean_text(getattr(account, "current_ip", None)),
            "proxy_region": cls._clean_text(getattr(device, "proxy_region", None))
            or cls._clean_text(getattr(account, "proxy_region", None)),
            "avatar_url": cls._clean_text(owner_profile.get("owner_avatar_url"))
            or cls._clean_text(getattr(account, "avatar_url", None)),
            "avatar_local_path": cls._clean_text(owner_profile.get("owner_avatar_local_path"))
            or cls._clean_text(getattr(account, "avatar_local_path", None)),
            "slot_id": int(slot.id) if slot and slot.id is not None else getattr(account, "last_runtime_slot_id", None),
            "cloud_instance_id": int(cloud.id) if cloud and cloud.id is not None else getattr(account, "last_runtime_cloud_id", None),
            "device_id": int(device.id) if device and device.id is not None else getattr(account, "device_id", None),
            "payload_json": context_payload,
        }
        if not payload["observed_ip"] and str(payload.get("source") or "").strip().lower() != "readonly_sync":
            payload["observed_ip"] = cls._clean_text(getattr(device, "ip_address", None))

        has_identity = any(
            payload.get(key)
            for key in (
                "observed_name",
                "observed_display_name",
                "observed_nickname",
                "observed_xhs_user_id",
                "observed_ip",
            )
        )
        if not has_identity:
            return None

        result = await db.execute(
            select(AccountProfileObservation)
            .where(AccountProfileObservation.account_id == int(account.id))
            .order_by(AccountProfileObservation.observed_at.desc(), AccountProfileObservation.id.desc())
            .limit(1)
        )
        latest = result.scalars().first()
        if latest:
            latest_time = latest.observed_at or latest.created_at
            if latest_time and latest_time.tzinfo is None:
                latest_time = latest_time.replace(tzinfo=timezone.utc)
            if latest_time and latest_time >= cls._now() - timedelta(seconds=max(int(dedupe_window_seconds or 0), 0)):
                latest_signature = cls._signature(
                    {
                        "observed_name": latest.observed_name,
                        "observed_display_name": latest.observed_display_name,
                        "observed_nickname": latest.observed_nickname,
                        "observed_xhs_user_id": latest.observed_xhs_user_id,
                        "observed_ip": latest.observed_ip,
                        "proxy_region": latest.proxy_region,
                        "avatar_url": latest.avatar_url,
                        "avatar_local_path": latest.avatar_local_path,
                        "slot_id": latest.slot_id,
                        "cloud_instance_id": latest.cloud_instance_id,
                        "device_id": latest.device_id,
                    }
                )
                if latest_signature == cls._signature(payload):
                    return latest

        observation = AccountProfileObservation(**payload)
        db.add(observation)
        await db.flush()
        return observation
