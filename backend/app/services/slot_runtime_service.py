from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from typing import Any, Optional
import re
from urllib.parse import urlparse

from loguru import logger
from sqlalchemy.exc import IntegrityError
from sqlalchemy import or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models.account import Account
from app.models.account_runtime_binding import AccountRuntimeBinding
from app.models.cloud_instance import CloudInstance
from app.models.device import Device
from app.models.slot import Slot
from app.services.device_manager import DeviceManager
from app.services.moyunteng_endpoint_resolver import resolve_host_api_config
from app.services.moyunteng_host_api import MoyuntengHostAPI
from app.services.register_slot_binding_service import collect_register_slot_bindings


def _binding_global_slot(host_ip: Any, local_index: Any) -> Optional[int]:
    host = str(host_ip or "").strip()
    try:
        local = int(local_index)
    except Exception:
        return None
    if not host or local <= 0:
        return None
    for binding in collect_register_slot_bindings():
        if not isinstance(binding, dict):
            continue
        binding_host = str(binding.get("host_ip") or binding.get("device_ip") or "").strip()
        if binding_host != host:
            continue
        try:
            binding_local = int(binding.get("local_index") or binding.get("index_num") or 0)
        except Exception:
            binding_local = 0
        if binding_local == local:
            try:
                return int(binding.get("slot") or binding.get("target_index") or 0) or None
            except Exception:
                return None
    return None


class SlotRuntimeService:
    PRIVATE_IP_RE = re.compile(r"^172\.(1[6-9]|2\d|3[0-1])\.")

    @classmethod
    def resolve_global_slot_index(
        cls,
        host_ip: Any,
        local_index: Any,
        *,
        fallback: Optional[int] = None,
    ) -> Optional[int]:
        global_index = _binding_global_slot(host_ip, local_index)
        if global_index is not None:
            return global_index
        try:
            fallback_value = int(fallback) if fallback is not None else None
        except Exception:
            fallback_value = None
        return fallback_value if fallback_value and fallback_value > 0 else None

    @staticmethod
    def _has_inventory_proxy(raw_item: Optional[dict[str, Any]]) -> bool:
        if not isinstance(raw_item, dict):
            return False
        return bool(
            str(raw_item.get("s5IP") or "").strip()
            and str(raw_item.get("s5Port") or "").strip()
        )

    @staticmethod
    def _is_temporary_cloud_name(name: Any) -> bool:
        text = str(name or "").strip().lower()
        if not text:
            return False
        settings = get_settings()
        template_name = str(getattr(settings, "MYT_XHS_TEMPLATE_CLOUD_NAME", "") or "").strip().lower()
        return (
            text.startswith("xhs-reg-")
            or text.startswith("test_copy")
            or (template_name and text == template_name)
        )

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _parse_datetime(value: Any) -> Optional[datetime]:
        text = str(value or "").strip()
        if not text:
            return None
        for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(text, pattern).replace(tzinfo=timezone.utc)
            except Exception:
                continue
        return None

    @staticmethod
    def _sortable_datetime(value: Optional[datetime]) -> datetime:
        if value is None:
            return datetime.min.replace(tzinfo=timezone.utc)
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)

    @staticmethod
    def _is_running_status(value: Any) -> bool:
        status = str(value or "").strip().lower()
        return status in {"running", "online", "started", "booted", "up", "busy", "working"}

    @staticmethod
    def _slot_code(host_ip: str, index_num: int) -> str:
        return f"{host_ip}-slot-{index_num}"

    @staticmethod
    def _slot_name(index_num: int) -> str:
        return f"坑位{index_num}"

    @classmethod
    def _is_private_like_ip(cls, value: Optional[str]) -> bool:
        text = str(value or "").strip()
        if not text:
            return True
        return (
            text.startswith("10.")
            or text.startswith("127.")
            or text.startswith("192.168.")
            or bool(cls.PRIVATE_IP_RE.match(text))
        )

    @classmethod
    def _slot_rank(cls, slot: Slot) -> tuple[Any, ...]:
        return (
            1 if getattr(slot, "active_cloud_instance_id", None) else 0,
            0 if cls._is_private_like_ip(getattr(slot, "host_ip", None)) else 1,
            cls._sortable_datetime(getattr(slot, "last_runtime_seen_at", None)),
            cls._sortable_datetime(getattr(slot, "updated_at", None)),
            int(getattr(slot, "id", 0) or 0),
        )

    @classmethod
    def _select_preferred_slots(cls, slots: list[Slot]) -> list[Slot]:
        selected: dict[tuple[str, int], Slot] = {}
        for slot in slots:
            key = (
                str(getattr(slot, "host_ip", "") or "").strip(),
                int(getattr(slot, "index_num", 0) or 0),
            )
            current = selected.get(key)
            if current is None or cls._slot_rank(slot) > cls._slot_rank(current):
                selected[key] = slot
        return sorted(
            selected.values(),
            key=lambda item: (
                str(getattr(item, "host_ip", "") or ""),
                int(getattr(item, "index_num", 0) or 0),
                int(getattr(item, "id", 0) or 0),
            ),
        )

    @classmethod
    def _resolve_device_from_inventory(
        cls,
        instance: Optional[CloudInstance],
        *,
        device_by_id: dict[int, Device],
        devices: list[Device],
    ) -> Optional[Device]:
        if instance is None:
            return None

        if instance.local_device_id:
            current = device_by_id.get(int(instance.local_device_id))
            current_host_ip = str(getattr(current, "ip_address", "") or "").strip() if current else ""
            instance_host_ip = str(getattr(instance, "host_ip", "") or "").strip()
            if current and (not instance_host_ip or current_host_ip == instance_host_ip):
                return current

        provider_id = str(getattr(instance, "cloud_provider_id", "") or "").strip()
        api_port = int(getattr(instance, "api_port", 0) or 0)
        host_ip = str(getattr(instance, "host_ip", "") or "").strip()

        candidates: list[Device] = []
        for device in devices:
            device_provider_id = str(getattr(device, "device_id", "") or "").strip()
            device_port = int(getattr(device, "port", 0) or 0)
            device_host_ip = str(getattr(device, "ip_address", "") or "").strip()
            if provider_id and device_provider_id == provider_id:
                candidates.append(device)
                continue
            if api_port and device_port == api_port and (not host_ip or device_host_ip == host_ip):
                candidates.append(device)

        if not candidates:
            return None

        candidates.sort(
            key=lambda item: (
                1 if provider_id and str(getattr(item, "device_id", "") or "").strip() == provider_id else 0,
                1 if api_port and int(getattr(item, "port", 0) or 0) == api_port else 0,
                1 if host_ip and str(getattr(item, "ip_address", "") or "").strip() == host_ip else 0,
                DeviceManager._device_status_rank(getattr(item, "status", None)),
                getattr(item, "updated_at", None) or getattr(item, "created_at", None) or datetime.min.replace(tzinfo=timezone.utc),
                int(getattr(item, "id", 0) or 0),
            ),
            reverse=True,
        )
        return candidates[0]

    @staticmethod
    def _extract_host_port(item: dict[str, Any], container_port: str) -> Optional[int]:
        bindings = (item.get("portBindings") or {}).get(container_port) or []
        if not bindings:
            return None
        host_port = bindings[0].get("HostPort")
        try:
            return int(host_port) if host_port not in (None, "") else None
        except Exception:
            return None

    @classmethod
    async def _resolve_host_api(cls) -> tuple[str, str, int]:
        endpoint = resolve_host_api_config()
        return endpoint.base_url, endpoint.host_ip, endpoint.timeout

    @staticmethod
    def _host_ip_from_url(value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        try:
            return str(urlparse(text).hostname or "").strip()
        except Exception:
            return ""

    @classmethod
    async def _discover_host_api_targets(cls, db: AsyncSession) -> list[tuple[str, str, int]]:
        default_timeout = 20
        candidates: list[tuple[str, str, int]] = []

        def add(host_api_url: Any, host_ip: Any = "", timeout: Optional[int] = None) -> None:
            api_url = str(host_api_url or "").strip().rstrip("/")
            ip = str(host_ip or "").strip() or cls._host_ip_from_url(api_url)
            if not api_url and ip:
                api_url = f"http://{ip}:8000"
            if not api_url:
                return
            if not ip:
                ip = cls._host_ip_from_url(api_url)
            if not ip:
                return
            if not cls._is_private_like_ip(ip):
                return
            url_host = cls._host_ip_from_url(api_url)
            if url_host and not cls._is_private_like_ip(url_host):
                api_url = f"http://{ip}:8000"
            key = (api_url, ip)
            if any((existing_url, existing_ip) == key for existing_url, existing_ip, _ in candidates):
                return
            candidates.append((api_url, ip, max(3, min(int(timeout or default_timeout or 20), 5))))

        try:
            default_api_url, default_host_ip, default_timeout = await cls._resolve_host_api()
            add(default_api_url, default_host_ip, default_timeout)
        except RuntimeError as exc:
            logger.debug("默认运行拓扑宿主未配置，继续从坑位配置发现宿主: {}", exc)

        for binding in collect_register_slot_bindings():
            if not isinstance(binding, dict):
                continue
            add(
                binding.get("host_api_url"),
                binding.get("host_ip") or binding.get("device_ip"),
                default_timeout,
            )

        try:
            for model in (Slot, CloudInstance, Device):
                result = await db.execute(select(model))
                for item in result.scalars().all():
                    host_ip = str(
                        getattr(item, "host_ip", None)
                        or getattr(item, "ip_address", None)
                        or ""
                    ).strip()
                    if not host_ip or not cls._is_private_like_ip(host_ip):
                        continue
                    add(f"http://{host_ip}:8000", host_ip, default_timeout)
        except Exception as exc:
            logger.debug("从数据库补充运行拓扑宿主失败，继续使用配置宿主: {}", exc)

        return candidates

    @classmethod
    async def _get_or_create_slot(cls, db: AsyncSession, *, host_ip: str, index_num: int) -> tuple[Slot, bool]:
        result = await db.execute(
            select(Slot)
            .where(Slot.index_num == index_num)
            .order_by(Slot.updated_at.desc(), Slot.created_at.desc(), Slot.id.desc())
        )
        candidates = result.scalars().all()
        for slot in candidates:
            if str(getattr(slot, "host_ip", "") or "").strip() == host_ip:
                if not slot.slot_code:
                    slot.slot_code = cls._slot_code(host_ip, index_num)
                if not slot.slot_name:
                    slot.slot_name = cls._slot_name(index_num)
                return slot, False

        slot = Slot(
            slot_code=cls._slot_code(host_ip, index_num),
            slot_name=cls._slot_name(index_num),
            host_ip=host_ip,
            index_num=index_num,
            enabled=True,
            last_sync_status="discovered",
        )
        db.add(slot)
        await db.flush()
        return slot, True

    @classmethod
    async def _resolve_device_for_instance(
        cls,
        db: AsyncSession,
        *,
        provider_id: str,
        api_port: Optional[int],
        api_version: str,
        host_ip: str,
    ) -> Optional[Device]:
        if provider_id:
            existing = await DeviceManager.get_device_by_device_id(db, provider_id)
            if existing:
                return existing
        return await DeviceManager.get_official_device_by_endpoint(
            db,
            port=api_port,
            api_version=api_version,
            host_ip=host_ip,
        )

    @classmethod
    async def _upsert_cloud_instance(
        cls,
        db: AsyncSession,
        *,
        slot: Slot,
        raw_item: dict[str, Any],
        host_ip: str,
    ) -> CloudInstance:
        provider_id = str(raw_item.get("id") or raw_item.get("device_id") or raw_item.get("name") or "").strip()
        if not provider_id:
            raise ValueError("云机实例缺少 provider id")

        result = await db.execute(
            select(CloudInstance).where(CloudInstance.cloud_provider_id == provider_id)
        )
        instance = result.scalars().first()

        api_port = cls._extract_host_port(raw_item, "9082/tcp") or raw_item.get("apiPort") or raw_item.get("port")
        adb_port = cls._extract_host_port(raw_item, "5555/tcp") or raw_item.get("adbPort")
        try:
            api_port = int(api_port) if api_port not in (None, "") else None
        except Exception:
            api_port = None
        try:
            adb_port = int(adb_port) if adb_port not in (None, "") else None
        except Exception:
            adb_port = None

        api_version = "v3" if str(raw_item.get("androidType") or "").strip().upper() == "V3" else "v2"
        local_device = await cls._resolve_device_for_instance(
            db,
            provider_id=provider_id,
            api_port=api_port,
            api_version=api_version,
            host_ip=host_ip,
        )

        payload = {
            "slot_id": slot.id,
            "local_device_id": getattr(local_device, "id", None),
            "cloud_name": str(raw_item.get("name") or raw_item.get("device_name") or provider_id),
            "api_version": api_version,
            "api_port": api_port,
            "adb_port": adb_port,
            "runtime_ip": str(raw_item.get("ip") or "").strip() or None,
            "host_ip": host_ip,
            "status": str(raw_item.get("status") or raw_item.get("state") or "").strip().lower() or None,
            "is_running": cls._is_running_status(raw_item.get("status") or raw_item.get("state")),
            "model_name": str(raw_item.get("modelPath") or raw_item.get("model_name") or "").strip() or None,
            "image_name": str(raw_item.get("image") or "").strip() or None,
            "created_at_provider": cls._parse_datetime(raw_item.get("created")),
            "started_at_provider": cls._parse_datetime(raw_item.get("started")),
            "finished_at_provider": cls._parse_datetime(raw_item.get("finished")),
            "last_seen_at": cls._now(),
            "metadata_json": raw_item,
        }

        if instance is None:
            try:
                async with db.begin_nested():
                    new_instance = CloudInstance(
                        cloud_provider_id=provider_id,
                        **payload,
                    )
                    db.add(new_instance)
                    await db.flush()
                    instance = new_instance
            except IntegrityError:
                result = await db.execute(
                    select(CloudInstance).where(CloudInstance.cloud_provider_id == provider_id)
                )
                instance = result.scalars().first()
                if instance is None:
                    raise
            else:
                return instance

        for key, value in payload.items():
            setattr(instance, key, value)
        await db.flush()
        return instance

    @classmethod
    async def _running_instance_rank(
        cls,
        db: AsyncSession,
        *,
        instance: CloudInstance,
        raw_item: Optional[dict[str, Any]] = None,
    ) -> tuple[Any, ...]:
        device = None
        if getattr(instance, "local_device_id", None):
            device = await DeviceManager.get_device(db, int(instance.local_device_id))
            device_host_ip = str(getattr(device, "ip_address", "") or "").strip() if device else ""
            instance_host_ip = str(getattr(instance, "host_ip", "") or "").strip()
            if instance_host_ip and device_host_ip and device_host_ip != instance_host_ip:
                device = None
        has_bound_account = bool(getattr(device, "current_account_id", None))
        has_proxy = cls._has_inventory_proxy(raw_item) or bool(str(getattr(device, "proxy_ip", "") or "").strip())
        is_temporary = cls._is_temporary_cloud_name(getattr(instance, "cloud_name", None))
        started_at = cls._sortable_datetime(
            getattr(instance, "started_at_provider", None) or getattr(instance, "last_seen_at", None)
        )
        return (
            1 if has_bound_account else 0,
            1 if has_proxy else 0,
            0 if is_temporary else 1,
            started_at,
            int(getattr(instance, "id", 0) or 0),
        )

    @classmethod
    async def _classify_running_instance_state(
        cls,
        db: AsyncSession,
        *,
        instance: CloudInstance,
    ) -> str:
        device = None
        if getattr(instance, "local_device_id", None):
            device = await DeviceManager.get_device(db, int(instance.local_device_id))
            device_host_ip = str(getattr(device, "ip_address", "") or "").strip() if device else ""
            instance_host_ip = str(getattr(instance, "host_ip", "") or "").strip()
            if instance_host_ip and device_host_ip and device_host_ip != instance_host_ip:
                device = None
        metadata = getattr(instance, "metadata_json", None)
        if isinstance(metadata, str):
            try:
                import json
                metadata = json.loads(metadata)
            except Exception:
                metadata = {}
        if not isinstance(metadata, dict):
            metadata = {}

        has_bound_account = bool(getattr(device, "current_account_id", None))
        has_proxy = cls._has_inventory_proxy(metadata) or bool(str(getattr(device, "proxy_ip", "") or "").strip())
        is_temporary = cls._is_temporary_cloud_name(getattr(instance, "cloud_name", None))
        if has_bound_account or has_proxy:
            return "running"
        if is_temporary:
            return "temporary_no_proxy"
        return "proxy_missing"

    @classmethod
    async def _sync_binding_for_running_instance(
        cls,
        db: AsyncSession,
        *,
        slot: Slot,
        instance: CloudInstance,
    ) -> Optional[AccountRuntimeBinding]:
        now = cls._now()
        if not instance.local_device_id:
            await cls._close_current_bindings_for_slot(db, slot_id=int(slot.id), ended_at=now)
            return None

        device = await DeviceManager.get_device(db, int(instance.local_device_id))
        device_host_ip = str(getattr(device, "ip_address", "") or "").strip() if device else ""
        instance_host_ip = str(getattr(instance, "host_ip", "") or "").strip()
        if instance_host_ip and device_host_ip and device_host_ip != instance_host_ip:
            await cls._close_current_bindings_for_slot(db, slot_id=int(slot.id), ended_at=now)
            return None
        account_id = getattr(device, "current_account_id", None)
        if not account_id:
            await cls._close_current_bindings_for_slot(db, slot_id=int(slot.id), ended_at=now)
            return None

        account = await db.get(Account, int(account_id))
        if not account:
            await cls._close_current_bindings_for_slot(db, slot_id=int(slot.id), ended_at=now)
            return None

        existing_result = await db.execute(
            select(AccountRuntimeBinding).where(
                AccountRuntimeBinding.account_id == int(account_id),
                AccountRuntimeBinding.slot_id == int(slot.id),
                AccountRuntimeBinding.cloud_instance_id == int(instance.id),
                AccountRuntimeBinding.is_current.is_(True),
            )
        )
        binding = existing_result.scalars().first()

        conflicts_result = await db.execute(
            select(AccountRuntimeBinding).where(
                AccountRuntimeBinding.is_current.is_(True),
                (
                    (AccountRuntimeBinding.account_id == int(account_id))
                    | (AccountRuntimeBinding.slot_id == int(slot.id))
                ),
            )
        )
        for conflict in conflicts_result.scalars().all():
            if binding and conflict.id == binding.id:
                continue
            conflict.is_current = False
            conflict.ended_at = now

        if binding is None:
            binding = AccountRuntimeBinding(
                account_id=int(account_id),
                slot_id=int(slot.id),
                cloud_instance_id=int(instance.id),
                bind_reason="sync_detected",
                is_current=True,
                confidence=90,
                started_at=now,
                metadata_json={
                    "source": "running_cloud_sync",
                    "local_device_id": instance.local_device_id,
                    "device_ip": getattr(device, "ip_address", None),
                    "proxy_ip": getattr(device, "proxy_ip", None),
                    "proxy_region": getattr(device, "proxy_region", None),
                    "runtime_ip": getattr(instance, "runtime_ip", None),
                    "host_ip": getattr(instance, "host_ip", None),
                },
            )
            db.add(binding)
            await db.flush()
        else:
            binding.is_current = True
            binding.ended_at = None
            binding.confidence = max(int(binding.confidence or 0), 90)
            binding.metadata_json = {
                "source": "running_cloud_sync",
                "local_device_id": instance.local_device_id,
                "device_ip": getattr(device, "ip_address", None),
                "proxy_ip": getattr(device, "proxy_ip", None),
                "proxy_region": getattr(device, "proxy_region", None),
                "runtime_ip": getattr(instance, "runtime_ip", None),
                "host_ip": getattr(instance, "host_ip", None),
            }

        return binding

    @classmethod
    async def _close_current_bindings_for_slot(
        cls,
        db: AsyncSession,
        *,
        slot_id: int,
        ended_at: Optional[datetime] = None,
    ) -> int:
        now = ended_at or cls._now()
        result = await db.execute(
            select(AccountRuntimeBinding).where(
                AccountRuntimeBinding.slot_id == int(slot_id),
                AccountRuntimeBinding.is_current.is_(True),
            )
        )
        bindings = result.scalars().all()
        updated = 0
        for binding in bindings:
            binding.is_current = False
            binding.ended_at = now
            updated += 1
        return updated

    @classmethod
    async def _normalize_running_instances(
        cls,
        db: AsyncSession,
        *,
        active_instance_by_slot: dict[int, CloudInstance],
        synced_host_ips: Optional[set[str]] = None,
    ) -> int:
        result = await db.execute(select(CloudInstance))
        instances = result.scalars().all()
        updated = 0
        for instance in instances:
            if not instance.slot_id:
                continue
            if synced_host_ips is not None:
                host_ip = str(getattr(instance, "host_ip", "") or "").strip()
                if host_ip not in synced_host_ips:
                    continue
            active_instance = active_instance_by_slot.get(int(instance.slot_id))
            should_run = bool(active_instance and int(active_instance.id) == int(instance.id))
            if bool(instance.is_running) != should_run:
                instance.is_running = should_run
                if not should_run and str(instance.status or "").strip().lower() in {"running", "online", "started", "booted", "up", "busy", "working"}:
                    instance.status = "idle"
                updated += 1
        return updated

    @classmethod
    async def _mark_missing_instances_deleted(
        cls,
        db: AsyncSession,
        *,
        host_ip: str,
        seen_provider_ids: set[str],
    ) -> int:
        result = await db.execute(
            select(CloudInstance).where(CloudInstance.host_ip == host_ip)
        )
        instances = result.scalars().all()
        updated = 0
        for instance in instances:
            provider_id = str(instance.cloud_provider_id or "").strip()
            if provider_id and provider_id in seen_provider_ids:
                continue

            changed = False
            if bool(instance.is_running):
                instance.is_running = False
                changed = True
            if str(instance.status or "").strip().lower() != "deleted":
                instance.status = "deleted"
                changed = True
            if changed:
                updated += 1
        return updated

    @classmethod
    async def _merge_duplicate_slots(cls, db: AsyncSession) -> int:
        result = await db.execute(
            select(Slot).order_by(Slot.index_num.asc(), Slot.updated_at.desc(), Slot.created_at.desc(), Slot.id.desc())
        )
        slots = result.scalars().all()
        grouped: dict[tuple[str, int], list[Slot]] = {}
        for slot in slots:
            index_num = int(getattr(slot, "index_num", 0) or 0)
            host_ip = str(getattr(slot, "host_ip", "") or "").strip()
            grouped.setdefault((host_ip, index_num), []).append(slot)

        merged_count = 0
        for same_index_slots in grouped.values():
            if len(same_index_slots) <= 1:
                continue

            public_slots = [slot for slot in same_index_slots if not cls._is_private_like_ip(getattr(slot, "host_ip", None))]
            keep_slot = max(public_slots or same_index_slots, key=cls._slot_rank)

            if not keep_slot.slot_code:
                keep_slot.slot_code = cls._slot_code(str(keep_slot.host_ip or "").strip(), int(keep_slot.index_num or 0))
            if not keep_slot.slot_name:
                keep_slot.slot_name = cls._slot_name(int(keep_slot.index_num or 0))

            for duplicate in same_index_slots:
                if int(getattr(duplicate, "id", 0) or 0) == int(getattr(keep_slot, "id", 0) or 0):
                    continue

                await db.execute(
                    update(CloudInstance)
                    .where(CloudInstance.slot_id == duplicate.id)
                    .values(slot_id=keep_slot.id)
                )
                await db.execute(
                    update(AccountRuntimeBinding)
                    .where(AccountRuntimeBinding.slot_id == duplicate.id)
                    .values(slot_id=keep_slot.id)
                )

                duplicate_seen_at = getattr(duplicate, "last_runtime_seen_at", None)
                if duplicate_seen_at and (
                    keep_slot.last_runtime_seen_at is None
                    or cls._sortable_datetime(duplicate_seen_at) > cls._sortable_datetime(keep_slot.last_runtime_seen_at)
                ):
                    keep_slot.last_runtime_seen_at = duplicate_seen_at

                if not keep_slot.active_cloud_instance_id and duplicate.active_cloud_instance_id:
                    keep_slot.active_cloud_instance_id = duplicate.active_cloud_instance_id
                if (
                    str(getattr(keep_slot, "last_sync_status", "") or "").strip().lower() in {"", "idle"}
                    and str(getattr(duplicate, "last_sync_status", "") or "").strip().lower() not in {"", "idle"}
                ):
                    keep_slot.last_sync_status = duplicate.last_sync_status

                await db.delete(duplicate)
                merged_count += 1

        return merged_count

    @classmethod
    async def sync_runtime_topology(cls, db: AsyncSession) -> dict[str, Any]:
        now = cls._now()
        host_apis: list[MoyuntengHostAPI] = []
        try:
            host_targets = await cls._discover_host_api_targets(db)
            created_slots = 0
            created_instances = 0
            updated_instances = 0
            running_slots = 0
            synced_host_count = 0
            failed_host_count = 0
            host_errors: dict[str, str] = {}
            seen_provider_ids_by_host: dict[str, set[str]] = {}
            synced_host_ips: set[str] = set()

            slot_map: dict[int, Slot] = {}
            running_by_slot: dict[int, CloudInstance] = {}
            running_meta_by_slot: dict[int, dict[str, Any]] = {}

            for api_url, host_ip, timeout in host_targets:
                host_api = MoyuntengHostAPI(base_url=api_url, timeout=timeout)
                host_apis.append(host_api)
                try:
                    payload = await host_api.list_android_clouds()
                    items = MoyuntengHostAPI.extract_items(payload)
                    synced_host_count += 1
                    synced_host_ips.add(host_ip)
                    seen_provider_ids_by_host.setdefault(host_ip, set())
                except Exception as exc:
                    failed_host_count += 1
                    host_errors[host_ip] = str(exc)
                    logger.warning("同步云机主机失败: host_ip={} api_url={} error={}", host_ip, api_url, exc)
                    continue

                for raw_item in items:
                    index_value = raw_item.get("indexNum") or raw_item.get("index")
                    try:
                        index_num = int(index_value)
                    except Exception:
                        logger.debug("跳过没有 indexNum 的云机实例: {}", raw_item)
                        continue

                    provider_id = str(raw_item.get("id") or raw_item.get("device_id") or raw_item.get("name") or "").strip()
                    if provider_id:
                        seen_provider_ids_by_host.setdefault(host_ip, set()).add(provider_id)

                    slot, created_slot = await cls._get_or_create_slot(db, host_ip=host_ip, index_num=index_num)
                    if slot.id not in slot_map:
                        if created_slot:
                            created_slots += 1
                        slot_map[int(slot.id)] = slot

                    instance_before = await db.execute(
                        select(CloudInstance).where(
                            CloudInstance.cloud_provider_id == str(raw_item.get("id") or "").strip()
                        )
                    )
                    existed = instance_before.scalars().first() is not None
                    instance = await cls._upsert_cloud_instance(db, slot=slot, raw_item=raw_item, host_ip=host_ip)
                    if existed:
                        updated_instances += 1
                    else:
                        created_instances += 1

                    if instance.is_running:
                        previous = running_by_slot.get(int(slot.id))
                        if previous is None:
                            running_by_slot[int(slot.id)] = instance
                            running_meta_by_slot[int(slot.id)] = dict(raw_item)
                        else:
                            previous_raw = running_meta_by_slot.get(int(slot.id)) or {}
                            previous_rank = await cls._running_instance_rank(
                                db,
                                instance=previous,
                                raw_item=previous_raw,
                            )
                            new_rank = await cls._running_instance_rank(
                                db,
                                instance=instance,
                                raw_item=raw_item,
                            )
                            if new_rank >= previous_rank:
                                running_by_slot[int(slot.id)] = instance
                                running_meta_by_slot[int(slot.id)] = dict(raw_item)

            slot_result = await db.execute(select(Slot))
            all_slots = slot_result.scalars().all()
            for slot in all_slots:
                if str(getattr(slot, "host_ip", "") or "").strip() not in synced_host_ips:
                    continue
                active_instance = running_by_slot.get(int(slot.id))
                if active_instance:
                    slot.active_cloud_instance_id = int(active_instance.id)
                    slot.last_runtime_seen_at = now
                    slot.last_sync_status = await cls._classify_running_instance_state(
                        db,
                        instance=active_instance,
                    )
                    running_slots += 1
                    await cls._sync_binding_for_running_instance(db, slot=slot, instance=active_instance)
                else:
                    slot.active_cloud_instance_id = None
                    slot.last_sync_status = "idle"
                    await cls._close_current_bindings_for_slot(db, slot_id=int(slot.id), ended_at=now)

            merged_slots = await cls._merge_duplicate_slots(db)
            normalized_instances = await cls._normalize_running_instances(
                db,
                active_instance_by_slot=running_by_slot,
                synced_host_ips=synced_host_ips,
            )
            deleted_instances = 0
            for host_ip, seen_provider_ids in seen_provider_ids_by_host.items():
                deleted_instances += await cls._mark_missing_instances_deleted(
                    db,
                    host_ip=host_ip,
                    seen_provider_ids=seen_provider_ids,
                )

            await db.commit()
            from app.services.account_binding_service import AccountBindingService

            await AccountBindingService.sync_account_runtime_state(
                db,
                refresh_topology=False,
            )
            from app.services.inbox_workbench_service import InboxWorkbenchService

            await InboxWorkbenchService.invalidate_cache()
            preferred_slots = cls._select_preferred_slots(all_slots)
            known_running_slots = sum(1 for slot in preferred_slots if getattr(slot, "active_cloud_instance_id", None))
            message = f"已同步坑位拓扑：{len(preferred_slots)} 个坑位，{known_running_slots} 个运行中坑位"
            if synced_host_count > 1 or failed_host_count:
                message += f"，扫描 {synced_host_count} 台主机"
            if failed_host_count:
                message += f"，{failed_host_count} 台失败"
            if not synced_host_count:
                message = f"坑位拓扑同步失败：{failed_host_count} 台主机失败"
            return {
                "success": synced_host_count > 0,
                "message": message,
                "slot_count": len(preferred_slots),
                "running_slot_count": known_running_slots,
                "created_slot_count": created_slots,
                "created_cloud_instance_count": created_instances,
                "updated_cloud_instance_count": updated_instances,
                "normalized_cloud_instance_count": normalized_instances,
                "merged_slot_count": merged_slots,
                "deleted_cloud_instance_count": deleted_instances,
                "synced_host_count": synced_host_count,
                "failed_host_count": failed_host_count,
                "host_errors": host_errors,
            }
        except Exception as exc:
            await db.rollback()
            logger.exception("同步坑位/云机拓扑失败")
            return {
                "success": False,
                "message": f"同步坑位/云机拓扑失败: {exc}",
                "slot_count": 0,
                "running_slot_count": 0,
                "created_slot_count": 0,
                "created_cloud_instance_count": 0,
                "updated_cloud_instance_count": 0,
                "normalized_cloud_instance_count": 0,
                "merged_slot_count": 0,
                "deleted_cloud_instance_count": 0,
                "synced_host_count": 0,
                "failed_host_count": 0,
                "host_errors": {},
            }
        finally:
            for host_api in host_apis:
                await host_api.close()

    @classmethod
    async def list_slots(cls, db: AsyncSession, *, sync_before: bool = False) -> list[dict[str, Any]]:
        if sync_before:
            sync_result = await cls.sync_runtime_topology(db)
            if not bool(sync_result.get("success")):
                logger.warning("列表查询前同步坑位拓扑失败，继续返回已有数据: {}", sync_result.get("message"))

        all_slots = (await db.execute(select(Slot).order_by(Slot.index_num.asc(), Slot.updated_at.desc(), Slot.created_at.desc()))).scalars().all()
        slots = cls._select_preferred_slots(all_slots)
        cloud_instances = (await db.execute(select(CloudInstance))).scalars().all()
        bindings = (
            await db.execute(
                select(AccountRuntimeBinding).where(AccountRuntimeBinding.is_current.is_(True))
            )
        ).scalars().all()
        accounts = (await db.execute(select(Account))).scalars().all()
        devices = (await db.execute(select(Device))).scalars().all()

        cloud_by_id = {int(item.id): item for item in cloud_instances if item.id is not None}
        latest_cloud_by_slot: dict[int, CloudInstance] = {}
        for instance in sorted(
            cloud_instances,
            key=lambda item: (
                bool(getattr(item, "is_running", False)),
                getattr(item, "last_seen_at", None) or getattr(item, "updated_at", None) or getattr(item, "created_at", None),
            ),
        ):
            if instance.slot_id is None:
                continue
            latest_cloud_by_slot[int(instance.slot_id)] = instance
        binding_by_slot = {int(item.slot_id): item for item in bindings if item.slot_id is not None}
        account_by_id = {int(item.id): item for item in accounts if item.id is not None}
        device_by_id = {int(item.id): item for item in devices if item.id is not None}

        rows: list[dict[str, Any]] = []
        for slot in slots:
            local_index = int(getattr(slot, "index_num", 0) or 0)
            target_index = _binding_global_slot(getattr(slot, "host_ip", None), local_index)
            active_cloud = cloud_by_id.get(int(slot.active_cloud_instance_id)) if slot.active_cloud_instance_id else None
            known_cloud = active_cloud or latest_cloud_by_slot.get(int(slot.id))
            binding = binding_by_slot.get(int(slot.id))
            account = account_by_id.get(int(binding.account_id)) if binding and binding.account_id else None
            device = cls._resolve_device_from_inventory(known_cloud, device_by_id=device_by_id, devices=devices)
            resolved_local_device_id = int(device.id) if device and getattr(device, "id", None) is not None else getattr(known_cloud, "local_device_id", None)
            rows.append(
                {
                    "id": slot.id,
                    "slot_code": slot.slot_code,
                    "slot_name": slot.slot_name,
                    "host_ip": slot.host_ip,
                    "index_num": slot.index_num,
                    "local_index": local_index,
                    "target_index": target_index,
                    "enabled": bool(slot.enabled),
                    "last_runtime_seen_at": slot.last_runtime_seen_at,
                    "last_sync_status": slot.last_sync_status,
                    "active_cloud_instance_id": slot.active_cloud_instance_id,
                    "active_cloud": (
                        {
                            "id": known_cloud.id,
                            "cloud_name": known_cloud.cloud_name,
                            "api_port": known_cloud.api_port,
                            "adb_port": known_cloud.adb_port,
                            "runtime_ip": known_cloud.runtime_ip,
                            "status": known_cloud.status,
                            "is_running": bool(known_cloud.is_running),
                            "local_device_id": resolved_local_device_id,
                        }
                        if known_cloud
                        else None
                    ),
                    "current_account": (
                        {
                            "id": account.id,
                            "display_name": account.display_name or account.nickname,
                            "nickname": account.nickname,
                            "xhs_user_id": account.xhs_user_id,
                            "avatar_url": account.avatar_url,
                            "avatar_local_path": account.avatar_local_path,
                        }
                        if account
                        else None
                    ),
                    "active_device": (
                        {
                            "id": device.id,
                            "device_name": device.device_name,
                            "status": str(getattr(device.status, "value", device.status)).lower(),
                            "ip_address": device.ip_address,
                            "proxy_ip": device.proxy_ip,
                            "proxy_region": device.proxy_region,
                            "port": device.port,
                            "current_task_name": device.current_task_name,
                            "current_task_status": device.current_task_status,
                        }
                        if device
                        else None
                    ),
                }
            )
        return rows

    @classmethod
    async def get_slot_detail(cls, db: AsyncSession, slot_id: int, *, sync_before: bool = False) -> Optional[dict[str, Any]]:
        rows = await cls.list_slots(db, sync_before=sync_before)
        for item in rows:
            if int(item["id"]) == int(slot_id):
                instances = await cls.list_cloud_instances(db, slot_id=slot_id, sync_before=False)
                item["cloud_instances"] = instances
                return item
        all_slots = (await db.execute(select(Slot))).scalars().all()
        raw_slot = next((slot for slot in all_slots if int(slot.id) == int(slot_id)), None)
        if raw_slot is not None:
            preferred = next(
                (
                    slot
                    for slot in cls._select_preferred_slots(all_slots)
                    if int(getattr(slot, "index_num", 0) or 0) == int(getattr(raw_slot, "index_num", 0) or 0)
                ),
                None,
            )
            if preferred is not None and int(preferred.id) != int(slot_id):
                return await cls.get_slot_detail(db, int(preferred.id), sync_before=False)
        return None

    @classmethod
    async def perform_cloud_instance_lifecycle_action(
        cls,
        db: AsyncSession,
        cloud_instance_id: int,
        action: str,
    ) -> dict[str, Any]:
        normalized_action = str(action or "").strip().lower()
        if normalized_action not in {"start", "stop", "restart"}:
            raise ValueError(f"不支持的云机操作: {action}")

        instance = await db.get(CloudInstance, int(cloud_instance_id))
        if instance is None:
            raise ValueError(f"云机实例 {cloud_instance_id} 不存在")

        cloud_name = str(instance.cloud_name or "").strip()
        if not cloud_name:
            raise RuntimeError("当前云机实例缺少 cloud_name，无法执行生命周期操作")

        api_url, resolved_host_ip, timeout = DeviceManager._host_api_config_for_cloud_instance(instance)
        host_api = MoyuntengHostAPI(base_url=api_url, timeout=timeout)

        try:
            action_callable = {
                "start": host_api.start_android_cloud,
                "stop": host_api.stop_android_cloud,
                "restart": host_api.restart_android_cloud,
            }[normalized_action]

            host_response = await action_callable(cloud_name)
            latest_runtime = await DeviceManager._wait_for_cloud_lifecycle(
                host_api,
                cloud_name,
                normalized_action,
                resolved_host_ip,
                timeout=180 if normalized_action in {"start", "restart"} else 120,
            )
        finally:
            await host_api.close()

        await DeviceManager.sync_devices_from_official(
            db,
            host_api_url=api_url,
            host_ip=resolved_host_ip,
            timeout=timeout,
        )
        await cls.sync_runtime_topology(db)

        refreshed = await db.get(CloudInstance, int(cloud_instance_id))
        return {
            "success": True,
            "action": normalized_action,
            "cloud_instance_id": int(cloud_instance_id),
            "cloud_name": str((refreshed or instance).cloud_name or cloud_name),
            "status": str((refreshed or instance).status or (latest_runtime or {}).get("status") or "").lower() or None,
            "is_running": bool((refreshed or instance).is_running),
            "host_response": host_response,
            "latest_runtime": latest_runtime,
        }

    @classmethod
    async def list_cloud_instances(
        cls,
        db: AsyncSession,
        *,
        slot_id: Optional[int] = None,
        running_only: bool = False,
        sync_before: bool = False,
    ) -> list[dict[str, Any]]:
        if sync_before:
            sync_result = await cls.sync_runtime_topology(db)
            if not bool(sync_result.get("success")):
                logger.warning("列表查询前同步云机拓扑失败，继续返回已有数据: {}", sync_result.get("message"))

        query = select(CloudInstance).order_by(
            CloudInstance.is_running.desc(),
            CloudInstance.slot_id.asc(),
            CloudInstance.started_at_provider.desc(),
            CloudInstance.updated_at.desc(),
        )
        query = query.where(
            or_(
                CloudInstance.status.is_(None),
                CloudInstance.status != "deleted",
            )
        )
        if slot_id is not None:
            query = query.where(CloudInstance.slot_id == slot_id)
        if running_only:
            query = query.where(CloudInstance.is_running.is_(True))

        instances = (await db.execute(query)).scalars().all()
        accounts = (await db.execute(select(Account))).scalars().all()
        bindings = (
            await db.execute(
                select(AccountRuntimeBinding).where(AccountRuntimeBinding.is_current.is_(True))
            )
        ).scalars().all()
        devices = (await db.execute(select(Device))).scalars().all()
        slots = (await db.execute(select(Slot))).scalars().all()

        account_by_id = {int(item.id): item for item in accounts if item.id is not None}
        device_by_id = {int(item.id): item for item in devices if item.id is not None}
        slot_by_id = {int(item.id): item for item in slots if item.id is not None}
        binding_by_cloud = {
            int(item.cloud_instance_id): item
            for item in bindings
            if item.cloud_instance_id is not None
        }

        rows: list[dict[str, Any]] = []
        for instance in instances:
            binding = binding_by_cloud.get(int(instance.id))
            device = cls._resolve_device_from_inventory(instance, device_by_id=device_by_id, devices=devices)
            account = account_by_id.get(int(binding.account_id)) if binding and binding.account_id else None
            if account is None and device and getattr(device, "current_account_id", None):
                account = account_by_id.get(int(device.current_account_id))
            slot = slot_by_id.get(int(instance.slot_id)) if instance.slot_id else None
            rows.append(
                {
                    "id": instance.id,
                    "slot_id": instance.slot_id,
                    "slot_name": slot.slot_name if slot else None,
                    "cloud_provider_id": instance.cloud_provider_id,
                    "cloud_name": instance.cloud_name,
                    "api_version": instance.api_version,
                    "api_port": instance.api_port,
                    "adb_port": instance.adb_port,
                    "runtime_ip": instance.runtime_ip,
                    "host_ip": instance.host_ip,
                    "status": instance.status,
                    "is_running": bool(instance.is_running),
                    "model_name": instance.model_name,
                    "image_name": instance.image_name,
                    "created_at_provider": instance.created_at_provider,
                    "started_at_provider": instance.started_at_provider,
                    "finished_at_provider": instance.finished_at_provider,
                    "last_seen_at": instance.last_seen_at,
                    "local_device": (
                        {
                            "id": device.id,
                            "device_name": device.device_name,
                            "status": str(getattr(device.status, "value", device.status)).lower(),
                            "ip_address": device.ip_address,
                            "proxy_ip": device.proxy_ip,
                            "proxy_region": device.proxy_region,
                            "port": device.port,
                        }
                        if device
                        else None
                    ),
                    "current_account": (
                        {
                            "id": account.id,
                            "display_name": account.display_name or account.nickname,
                            "nickname": account.nickname,
                            "xhs_user_id": account.xhs_user_id,
                            "avatar_url": account.avatar_url,
                            "avatar_local_path": account.avatar_local_path,
                        }
                        if account
                        else None
                    ),
                    "xhs_profile_sync": (
                        dict((instance.metadata_json or {}).get("xhs_profile_sync") or {})
                        if isinstance(instance.metadata_json, dict)
                        else None
                    ),
                }
            )
        return rows


async def start_slot_runtime_sync_scheduler() -> None:
    settings = get_settings()
    if not bool(getattr(settings, "SLOT_RUNTIME_SYNC_ENABLED", True)):
        while True:
            await asyncio.sleep(3600)

    startup_delay_seconds = max(int(getattr(settings, "SLOT_RUNTIME_SYNC_STARTUP_DELAY_SECONDS", 3) or 3), 0)
    interval_seconds = max(int(getattr(settings, "SLOT_RUNTIME_SYNC_INTERVAL_SECONDS", 30) or 30), 10)
    await asyncio.sleep(startup_delay_seconds)

    while True:
        try:
            async with AsyncSessionLocal() as db:
                await SlotRuntimeService.sync_runtime_topology(db)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("坑位/云机拓扑自动同步失败: {}", exc)
        await asyncio.sleep(interval_seconds)
