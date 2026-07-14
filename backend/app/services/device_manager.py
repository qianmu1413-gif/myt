"""
设备管理服务
"""
import asyncio
import json
import re
from typing import List, Optional, Dict, Any
from urllib.parse import urlparse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import or_, select, update
from datetime import datetime, timedelta
from loguru import logger

from app.models.account import Account
from app.models.device import Device, DeviceStatus
from app.services.moyunteng_factory import MoyuntengClientFactory
from app.services.moyunteng_base import MoyuntengVersion
from app.services.moyunteng_endpoint_resolver import resolve_device_host, resolve_host_api_config
from app.services.moyunteng_host_api import MoyuntengHostAPI


class DeviceManager:
    """设备管理服务"""
    OFFICIAL_SYNC_DEVICE_ID_RE = re.compile(r"^[0-9a-f]{64}$")
    PRIVATE_IP_RE = re.compile(r"^172\.(1[6-9]|2\d|3[0-1])\.")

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

    @staticmethod
    def _host_ip_from_url(value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        try:
            return str(urlparse(text).hostname or "").strip()
        except Exception:
            return ""

    @staticmethod
    def _build_host_api_url(host_ip: Any) -> str:
        text = str(host_ip or "").strip()
        if not text:
            return ""
        if text.startswith(("http://", "https://")):
            return text.rstrip("/")
        return f"http://{text}:8000"

    @staticmethod
    def _map_official_status(value: Any) -> DeviceStatus:
        status = str(value or "").strip().lower()
        if status in {"running", "online", "started", "booted", "up"}:
            return DeviceStatus.ONLINE
        if status in {"busy", "working"}:
            return DeviceStatus.BUSY
        if status in {"error", "failed", "异常"}:
            return DeviceStatus.ERROR
        return DeviceStatus.OFFLINE

    @staticmethod
    def _extract_host_port(item: Dict[str, Any], index: Optional[int]) -> Optional[int]:
        port_bindings = item.get("portBindings")
        if isinstance(port_bindings, dict):
            for key in ("9082/tcp", "10000/tcp", "api/tcp"):
                value = port_bindings.get(key)
                if isinstance(value, list) and value:
                    host_port = value[0].get("HostPort")
                    if host_port not in (None, ""):
                        try:
                            return int(host_port)
                        except Exception:
                            return None

        if index not in (None, ""):
            try:
                index_value = int(index)
                return 30000 + (index_value - 1) * 100 + 1
            except Exception:
                return None

        return None

    @staticmethod
    def _normalize_official_device(
        item: Dict[str, Any],
        host_ip: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        name = (
            item.get("name")
            or item.get("Names")
            or item.get("device_name")
            or item.get("container_name")
        )
        device_id = (
            item.get("device_id")
            or item.get("container_id")
            or item.get("id")
            or name
        )
        if not name or not device_id:
            return None

        internal_ip = (
            item.get("ip")
            or item.get("IP")
            or item.get("container_ip")
            or item.get("android_ip")
            or item.get("host")
        )
        index = item.get("indexNum") or item.get("index")
        port = (
            item.get("api_port")
            or item.get("port")
            or item.get("apiPort")
            or DeviceManager._extract_host_port(item, index)
        )

        try:
            port = int(port) if port is not None else None
        except Exception:
            port = None

        api_version = "v3" if str(item.get("androidType") or "").strip().upper() == "V3" else "v2"
        status_value = item.get("status") or item.get("state") or item.get("State")
        remark_parts = []
        if internal_ip:
            remark_parts.append(f"internal_ip={internal_ip}")
        if item.get("modelPath"):
            remark_parts.append(f"model={item['modelPath']}")
        if item.get("androidType"):
            remark_parts.append(f"android_type={item['androidType']}")

        return {
            "device_id": str(device_id),
            "device_name": str(name),
            "ip_address": host_ip or internal_ip,
            "port": port,
            "api_version": api_version,
            "v3_bridged_mode": bool(port == 9082),
            "status": DeviceManager._map_official_status(status_value),
            "group_name": item.get("group_name") or item.get("group"),
            "remark": item.get("remark") or "; ".join(remark_parts) or None,
            "raw": item,
        }

    @staticmethod
    def _parse_official_time(value: Any) -> datetime:
        text = str(value or "").strip()
        if not text or text == "-":
            return datetime.min

        for pattern in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S"):
            try:
                return datetime.strptime(text, pattern)
            except Exception:
                continue
        return datetime.min

    @staticmethod
    def _official_instance_key(item: Dict[str, Any]) -> str:
        port = item.get("port")
        api_version = item.get("api_version") or "v2"
        if port is not None:
            return f"{api_version}:{port}"
        return f"{api_version}:{item.get('device_id')}"

    @staticmethod
    def _official_item_rank(item: Dict[str, Any]) -> tuple:
        raw = item.get("raw") or {}
        return (
            DeviceManager._device_status_rank(item.get("status")),
            1 if raw.get("ip") else 0,
            DeviceManager._parse_official_time(raw.get("started")),
            DeviceManager._parse_official_time(raw.get("created")),
        )

    @staticmethod
    def _consolidate_official_items(
        items: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        """同一实例端口只保留最可信的一条，优先运行中的记录。"""
        grouped: Dict[str, Dict[str, Any]] = {}
        for item in items:
            key = DeviceManager._official_instance_key(item)
            current = grouped.get(key)
            if not current or DeviceManager._official_item_rank(item) > DeviceManager._official_item_rank(current):
                grouped[key] = item

        return list(grouped.values())

    @staticmethod
    def is_managed_device_record(device: Any) -> bool:
        if isinstance(device, dict):
            device_id = str(device.get("device_id") or "")
            group_name = device.get("group_name")
            remark = str(device.get("remark") or "")
            current_account_id = device.get("current_account_id")
        else:
            device_id = str(getattr(device, "device_id", "") or "")
            group_name = getattr(device, "group_name", None)
            remark = str(getattr(device, "remark", "") or "")
            current_account_id = getattr(device, "current_account_id", None)

        if group_name or current_account_id:
            return True

        if not DeviceManager.OFFICIAL_SYNC_DEVICE_ID_RE.fullmatch(device_id.lower()):
            return True

        return not ("android_type=" in remark or "internal_ip=" in remark)

    @staticmethod
    def _normalize_tags(value: Any) -> list[str]:
        if value in (None, ""):
            return []

        if isinstance(value, list):
            return value

        if isinstance(value, str):
            try:
                parsed = json.loads(value)
                if isinstance(parsed, list):
                    return parsed
            except Exception:
                pass

            return [item.strip() for item in value.split(",") if item.strip()]

        return []

    @staticmethod
    def _prepare_device_payload(device_data: Dict[str, Any]) -> Dict[str, Any]:
        payload = dict(device_data)
        if "tags" in payload:
            payload["tags"] = DeviceManager._normalize_tags(payload.get("tags"))
        return payload

    @staticmethod
    def _serialize_device(device: Device, current_account: Optional[Account] = None) -> Dict[str, Any]:
        account_name = None
        account_uid = None
        account_phone = None

        if current_account:
            account_name = current_account.display_name or current_account.nickname
            account_uid = current_account.xhs_user_id
            account_phone = current_account.sms_phone or current_account.phone

        return {
            "id": device.id,
            "device_id": device.device_id,
            "device_name": device.device_name,
            "ip_address": device.ip_address,
            "port": device.port,
            "api_version": device.api_version,
            "v3_bridged_mode": device.v3_bridged_mode,
            "group_name": device.group_name,
            "proxy_ip": device.proxy_ip,
            "proxy_region": device.proxy_region,
            "sim_phone": device.sim_phone,
            "current_account_id": device.current_account_id or (current_account.id if current_account else None),
            "current_account_name": account_name,
            "current_account_uid": account_uid,
            "current_account_phone": account_phone,
            "current_task_name": device.current_task_name,
            "current_task_status": device.current_task_status,
            "remark": device.remark,
            "tags": DeviceManager._normalize_tags(device.tags),
            "status": device.status,
            "last_heartbeat": device.last_heartbeat,
            "created_at": device.created_at,
            "updated_at": device.updated_at,
        }
 
    @staticmethod
    async def enrich_devices(db: AsyncSession, devices: List[Device]) -> List[Dict[str, Any]]:
        if not devices:
            return []

        device_ids = [device.id for device in devices if device.id is not None]
        current_account_ids = [device.current_account_id for device in devices if device.current_account_id]
        conditions = []

        if device_ids:
            conditions.append(Account.device_id.in_(device_ids))

        if current_account_ids:
            conditions.append(Account.id.in_(current_account_ids))

        accounts: list[Account] = []
        if conditions:
            result = await db.execute(select(Account).where(or_(*conditions)))
            accounts = result.scalars().all()

        account_by_id = {account.id: account for account in accounts}
        account_by_device_id: Dict[int, Account] = {}
        for account in accounts:
            if account.device_id and account.device_id not in account_by_device_id:
                account_by_device_id[account.device_id] = account

        return [
            DeviceManager._serialize_device(
                device,
                account_by_id.get(device.current_account_id) or account_by_device_id.get(device.id),
            )
            for device in devices
        ]

    @staticmethod
    async def enrich_device(db: AsyncSession, device: Optional[Device]) -> Optional[Dict[str, Any]]:
        if not device:
            return None

        enriched_devices = await DeviceManager.enrich_devices(db, [device])
        return enriched_devices[0] if enriched_devices else None

    @staticmethod
    async def create_device(db: AsyncSession, device_data: Dict[str, Any]) -> Device:
        """
        创建设备

        Args:
            db: 数据库会话
            device_data: 设备数据

        Returns:
            创建的设备对象
        """
        device = Device(**DeviceManager._prepare_device_payload(device_data))
        db.add(device)
        await db.commit()
        await db.refresh(device)
        logger.info(f"创建设备成功: {device.device_name} ({device.device_id})")
        return device

    @staticmethod
    async def get_device(db: AsyncSession, device_id: int) -> Optional[Device]:
        """
        获取设备

        Args:
            db: 数据库会话
            device_id: 设备ID

        Returns:
            设备对象
        """
        result = await db.execute(select(Device).where(Device.id == device_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def get_device_by_device_id(db: AsyncSession, device_id: str) -> Optional[Device]:
        """
        根据设备ID获取设备

        Args:
            db: 数据库会话
            device_id: 魔云腾设备ID

        Returns:
            设备对象
        """
        result = await db.execute(select(Device).where(Device.device_id == device_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def get_official_device_by_endpoint(
        db: AsyncSession,
        port: Optional[int],
        api_version: Optional[str],
        host_ip: Optional[str] = None,
    ) -> Optional[Device]:
        """按实例端口复用官方同步记录，避免同一实例反复生成新行。"""
        if port is None:
            return None

        query = select(Device).where(Device.port == port)

        if api_version:
            query = query.where(Device.api_version == api_version)

        if host_ip:
            query = query.where(Device.ip_address == host_ip)

        result = await db.execute(query.order_by(Device.updated_at.desc(), Device.created_at.desc()))
        candidates = result.scalars().all()

        for device in candidates:
            if not DeviceManager.is_managed_device_record(device):
                return device

        return None

    @staticmethod
    def _device_status_rank(status: Any) -> int:
        status_value = str(getattr(status, "value", status) or "").lower()
        return {
            "busy": 4,
            "online": 3,
            "error": 2,
            "offline": 1,
        }.get(status_value, 0)

    @staticmethod
    async def cleanup_official_v3_duplicates(db: AsyncSession):
        """清理历史遗留的官方 V3 重复记录，按端口保留最可信的一条。"""
        result = await db.execute(select(Device).where(Device.api_version == "v3"))
        candidates = [device for device in result.scalars().all() if not DeviceManager.is_managed_device_record(device)]

        grouped: Dict[tuple[int, str], List[Device]] = {}
        for device in candidates:
            if device.port is None:
                continue
            grouped.setdefault((device.port, device.api_version or "v3"), []).append(device)

        removed_count = 0
        for _, devices in grouped.items():
            if len(devices) <= 1:
                continue

            devices.sort(
                key=lambda item: (
                    DeviceManager._device_status_rank(item.status),
                    item.updated_at or item.created_at or datetime.min,
                ),
                reverse=True,
            )
            keep_device = devices[0]
            for device in devices[1:]:
                if device.id == keep_device.id:
                    continue
                await db.delete(device)
                removed_count += 1

        if removed_count:
            await db.commit()
            logger.info(f"已清理 {removed_count} 条官方 V3 重复设备记录")
        return removed_count

    @staticmethod
    async def reconcile_official_endpoint_records(
        db: AsyncSession,
        normalized_items: List[Dict[str, Any]],
    ) -> int:
        """同一端口只保留当前官方实例状态，历史记录统一回写为离线。"""
        endpoint_map: Dict[tuple[int, str], str] = {}
        for item in normalized_items:
            port = item.get("port")
            api_version = str(item.get("api_version") or "v2")
            device_id = str(item.get("device_id") or "").strip()
            if port is None or not device_id:
                continue
            endpoint_map[(int(port), api_version)] = device_id

        if not endpoint_map:
            return 0

        ports = sorted({port for port, _ in endpoint_map})
        api_versions = sorted({api_version for _, api_version in endpoint_map})
        result = await db.execute(
            select(Device).where(
                Device.port.in_(ports),
                Device.api_version.in_(api_versions),
            )
        )
        candidates = result.scalars().all()

        now = datetime.utcnow()
        updated_count = 0
        for device in candidates:
            if device.port is None:
                continue

            key = (int(device.port), str(device.api_version or "v2"))
            current_device_id = endpoint_map.get(key)
            if not current_device_id:
                continue

            if str(device.device_id or "").strip() == current_device_id:
                continue

            if device.status != DeviceStatus.OFFLINE:
                device.status = DeviceStatus.OFFLINE
                device.updated_at = now
                updated_count += 1

        if updated_count:
            await db.commit()
            logger.info(f"已将 {updated_count} 条同端口历史设备标记为离线")

        return updated_count

    @staticmethod
    async def list_devices(
        db: AsyncSession,
        skip: int = 0,
        limit: int = 20,
        status: Optional[DeviceStatus] = None,
        group_name: Optional[str] = None,
        device_ids: Optional[List[str]] = None,
    ) -> List[Device]:
        """
        获取设备列表

        Args:
            db: 数据库会话
            skip: 跳过数量
            limit: 限制数量
            status: 设备状态过滤
            group_name: 分组名称过滤

        Returns:
            设备列表
        """
        query = select(Device)

        if status:
            query = query.where(Device.status == status)

        if group_name:
            query = query.where(Device.group_name == group_name)

        if device_ids:
            query = query.where(Device.device_id.in_(device_ids))

        query = query.offset(skip).limit(limit).order_by(Device.created_at.desc())

        result = await db.execute(query)
        return result.scalars().all()

    @staticmethod
    def _resolve_host_api_config(
        host_api_url: Optional[str] = None,
        host_ip: Optional[str] = None,
        timeout: Optional[int] = None,
    ) -> tuple[str, str, int]:
        endpoint = resolve_host_api_config(
            host_api_url=host_api_url,
            host_ip=host_ip,
            timeout=timeout,
        )
        return endpoint.base_url, endpoint.host_ip, endpoint.timeout

    @classmethod
    async def _discover_official_sync_targets(cls, db: AsyncSession) -> list[tuple[str, str, int]]:
        default_timeout = 20
        targets: list[tuple[str, str, int]] = []

        def add(host_api_url: Any = "", host_ip: Any = "", timeout: Optional[int] = None) -> None:
            api_url = str(host_api_url or "").strip().rstrip("/")
            ip = str(host_ip or "").strip()
            if not ip and api_url:
                ip = cls._host_ip_from_url(api_url)
            if not api_url and ip:
                api_url = cls._build_host_api_url(ip)
            if not api_url:
                return
            if not ip:
                ip = cls._host_ip_from_url(api_url)
            if not ip or not cls._is_private_like_ip(ip):
                return
            key = (api_url, ip)
            if any((existing_url, existing_ip) == key for existing_url, existing_ip, _ in targets):
                return
            targets.append((api_url, ip, int(timeout or default_timeout or 20)))

        try:
            default_url, default_host_ip, default_timeout = cls._resolve_host_api_config()
            add(default_url, default_host_ip, default_timeout)
        except RuntimeError as exc:
            logger.debug("默认官方同步宿主未配置，继续从坑位配置发现宿主: {}", exc)

        from app.models.cloud_instance import CloudInstance
        from app.models.slot import Slot
        from app.services.register_slot_binding_service import collect_register_slot_bindings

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
                    if host_ip and cls._is_private_like_ip(host_ip):
                        add(cls._build_host_api_url(host_ip), host_ip, default_timeout)
        except Exception as exc:
            logger.debug("从数据库补充官方同步宿主失败，继续使用配置宿主: {}", exc)

        return targets

    @classmethod
    def _host_api_config_for_device(
        cls,
        device: Device,
        *,
        fallback_host_api_url: Optional[str] = None,
        fallback_host_ip: Optional[str] = None,
        timeout: Optional[int] = None,
    ) -> tuple[str, str, int]:
        device_host_ip = str(getattr(device, "ip_address", "") or "").strip()
        if device_host_ip and cls._is_private_like_ip(device_host_ip):
            return cls._resolve_host_api_config(
                host_api_url=cls._build_host_api_url(device_host_ip),
                host_ip=device_host_ip,
                timeout=timeout,
            )
        return cls._resolve_host_api_config(
            host_api_url=fallback_host_api_url,
            host_ip=fallback_host_ip,
            timeout=timeout,
        )

    @classmethod
    def _host_api_config_for_cloud_instance(
        cls,
        instance: Any,
        *,
        fallback_host_api_url: Optional[str] = None,
        fallback_host_ip: Optional[str] = None,
        timeout: Optional[int] = None,
    ) -> tuple[str, str, int]:
        instance_host_ip = str(getattr(instance, "host_ip", "") or "").strip()
        if instance_host_ip and cls._is_private_like_ip(instance_host_ip):
            return cls._resolve_host_api_config(
                host_api_url=cls._build_host_api_url(instance_host_ip),
                host_ip=instance_host_ip,
                timeout=timeout,
            )
        return cls._resolve_host_api_config(
            host_api_url=fallback_host_api_url,
            host_ip=fallback_host_ip,
            timeout=timeout,
        )

    @staticmethod
    async def _get_related_instance_records(
        db: AsyncSession,
        device: Device,
    ) -> List[Device]:
        if device.port is None:
            return [device]

        query = select(Device).where(Device.port == device.port)
        if device.api_version:
            query = query.where(Device.api_version == device.api_version)
        host_ip = str(getattr(device, "ip_address", "") or "").strip()
        if host_ip:
            query = query.where(Device.ip_address == host_ip)

        result = await db.execute(query.order_by(Device.updated_at.desc(), Device.created_at.desc()))
        records = result.scalars().all()

        if device.id and all(item.id != device.id for item in records if item.id is not None):
            records.insert(0, device)

        return records or [device]

    @classmethod
    def _resolve_cloud_name_from_records(cls, records: List[Device]) -> Optional[str]:
        for record in records:
            if cls.is_managed_device_record(record):
                continue
            candidate = str(record.device_name or "").strip()
            if candidate and not cls.OFFICIAL_SYNC_DEVICE_ID_RE.fullmatch(candidate.lower()):
                return candidate

        for record in records:
            for candidate in (record.device_name, record.device_id):
                text = str(candidate or "").strip()
                if text and not cls.OFFICIAL_SYNC_DEVICE_ID_RE.fullmatch(text.lower()):
                    return text

        return None

    @staticmethod
    def _match_runtime_item(
        device: Device,
        related_records: List[Device],
        normalized_items: List[Dict[str, Any]],
    ) -> Optional[Dict[str, Any]]:
        if device.port is not None:
            for item in normalized_items:
                if item.get("port") != device.port:
                    continue
                if device.api_version and item.get("api_version") != device.api_version:
                    continue
                return item

        candidate_names = {
            str(getattr(record, "device_name", "") or "").strip()
            for record in [device, *related_records]
        }
        candidate_ids = {
            str(getattr(record, "device_id", "") or "").strip()
            for record in [device, *related_records]
        }
        candidate_names.discard("")
        candidate_ids.discard("")

        for item in normalized_items:
            if item.get("device_name") in candidate_names or item.get("device_id") in candidate_ids:
                return item

        return None

    @classmethod
    async def _wait_for_cloud_lifecycle(
        cls,
        host_api: MoyuntengHostAPI,
        cloud_name: str,
        action: str,
        host_ip: str,
        timeout: int,
    ) -> Optional[Dict[str, Any]]:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        desired_status = DeviceStatus.ONLINE if action in {"start", "restart"} else DeviceStatus.OFFLINE
        latest_item: Optional[Dict[str, Any]] = None

        while loop.time() < deadline:
            payload = await host_api.list_android_clouds(name=cloud_name)
            items = MoyuntengHostAPI.extract_items(payload)
            raw_item = next(
                (
                    item
                    for item in items
                    if str(item.get("name") or item.get("device_name") or "").strip() == cloud_name
                ),
                None,
            )

            if raw_item is None:
                if desired_status == DeviceStatus.OFFLINE:
                    return None
            else:
                latest_item = cls._normalize_official_device(raw_item, host_ip=host_ip)
                if latest_item and latest_item.get("status") == desired_status:
                    return latest_item

            await asyncio.sleep(2)

        return latest_item

    @classmethod
    async def _update_related_instance_status(
        cls,
        db: AsyncSession,
        device: Device,
        status: DeviceStatus,
        runtime_name: Optional[str] = None,
        host_ip: Optional[str] = None,
    ) -> List[Device]:
        related_records = await cls._get_related_instance_records(db, device)
        now = datetime.utcnow()

        for record in related_records:
            record.status = status
            record.last_heartbeat = now
            record.updated_at = now
            if host_ip and not record.ip_address:
                record.ip_address = host_ip
            if runtime_name and not cls.is_managed_device_record(record):
                record.device_name = runtime_name

        await db.commit()
        return related_records

    @classmethod
    async def perform_cloud_lifecycle_action(
        cls,
        db: AsyncSession,
        device_id: int,
        action: str,
        *,
        sync_after: bool = True,
        host_api_url: Optional[str] = None,
        host_ip: Optional[str] = None,
        timeout: Optional[int] = None,
    ) -> Dict[str, Any]:
        normalized_action = str(action or "").strip().lower()
        if normalized_action not in {"start", "stop", "restart"}:
            raise ValueError(f"不支持的云机操作: {action}")

        device = await cls.get_device(db, device_id)
        if not device:
            raise ValueError(f"设备 {device_id} 不存在")

        api_url, api_host_ip, api_timeout = cls._host_api_config_for_device(
            device,
            fallback_host_api_url=host_api_url,
            fallback_host_ip=host_ip,
            timeout=timeout,
        )

        related_records = await cls._get_related_instance_records(db, device)
        host_api = MoyuntengHostAPI(base_url=api_url, timeout=api_timeout)

        try:
            inventory_payload = await host_api.list_android_clouds()
            normalized_items = [
                item
                for raw in MoyuntengHostAPI.extract_items(inventory_payload)
                if (item := cls._normalize_official_device(raw, host_ip=api_host_ip))
            ]

            matched_item = cls._match_runtime_item(device, related_records, normalized_items)
            cloud_name = (matched_item or {}).get("device_name") or cls._resolve_cloud_name_from_records(related_records)
            if not cloud_name:
                raise RuntimeError("未能解析对应的云机实例，请先同步官方云机列表")

            action_callable = {
                "start": host_api.start_android_cloud,
                "stop": host_api.stop_android_cloud,
                "restart": host_api.restart_android_cloud,
            }[normalized_action]

            host_response = await action_callable(cloud_name)
            latest_runtime = await cls._wait_for_cloud_lifecycle(
                host_api,
                cloud_name,
                normalized_action,
                api_host_ip,
                timeout=180 if normalized_action in {"start", "restart"} else 120,
            )

            resolved_status = (
                latest_runtime.get("status")
                if latest_runtime
                else (DeviceStatus.ONLINE if normalized_action in {"start", "restart"} else DeviceStatus.OFFLINE)
            )
            resolved_name = latest_runtime.get("device_name") if latest_runtime else cloud_name

            if sync_after:
                await cls.sync_devices_from_official(
                    db,
                    host_api_url=api_url,
                    host_ip=api_host_ip,
                    timeout=api_timeout,
                )

            await cls._update_related_instance_status(
                db,
                device,
                resolved_status,
                runtime_name=resolved_name,
                host_ip=api_host_ip,
            )

            refreshed_device = await cls.get_device(db, device_id)
            return {
                "success": True,
                "action": normalized_action,
                "cloud_name": resolved_name,
                "device_id": device_id,
                "status": getattr(resolved_status, "value", str(resolved_status)),
                "device": await cls.enrich_device(db, refreshed_device),
                "host_response": host_response,
            }
        finally:
            await host_api.close()

    @staticmethod
    async def sync_devices_from_official(
        db: AsyncSession,
        host_api_url: Optional[str] = None,
        host_ip: Optional[str] = None,
        timeout: Optional[int] = None,
        sync_all_hosts: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """
        从官方 V3 主机 SDK API 同步云机到本地 devices 表。
        官方文档对应接口: GET /android（获取安卓云机列表）。
        """
        if sync_all_hosts is None:
            sync_all_hosts = not (host_api_url or host_ip)

        if sync_all_hosts:
            try:
                targets = await DeviceManager._discover_official_sync_targets(db)
            except RuntimeError:
                targets = []
            if not targets:
                return {
                    "success": False,
                    "message": "未配置 MYT V3 主机 API 地址或主机 IP",
                    "synced_count": 0,
                    "created_count": 0,
                    "updated_count": 0,
                    "host_count": 0,
                    "failed_host_count": 0,
                    "host_errors": {},
                }

            totals = {
                "synced_count": 0,
                "created_count": 0,
                "updated_count": 0,
                "reconciled_count": 0,
                "deduped_count": 0,
                "running_count": 0,
            }
            host_results: list[Dict[str, Any]] = []
            host_errors: Dict[str, str] = {}
            device_ids: list[str] = []
            success_count = 0
            for target_url, target_host_ip, target_timeout in targets:
                result = await DeviceManager.sync_devices_from_official(
                    db,
                    host_api_url=target_url,
                    host_ip=target_host_ip,
                    timeout=target_timeout,
                    sync_all_hosts=False,
                )
                host_results.append(
                    {
                        "host_ip": target_host_ip,
                        "host_api_url": target_url,
                        "success": bool(result.get("success")),
                        "message": result.get("message"),
                        "synced_count": int(result.get("synced_count") or 0),
                        "running_count": int(result.get("running_count") or 0),
                    }
                )
                if result.get("success"):
                    success_count += 1
                    for key in totals:
                        totals[key] += int(result.get(key) or 0)
                    device_ids.extend(str(item) for item in result.get("device_ids") or [])
                else:
                    host_errors[target_host_ip] = str(result.get("message") or "同步失败")

            failed_host_count = len(targets) - success_count
            return {
                "success": success_count > 0,
                "message": (
                    f"已同步 {success_count}/{len(targets)} 台宿主，"
                    f"{totals['synced_count']} 个实例，运行中 {totals['running_count']} 台"
                ),
                **totals,
                "host_count": len(targets),
                "synced_host_count": success_count,
                "failed_host_count": failed_host_count,
                "host_errors": host_errors,
                "host_results": host_results,
                "device_ids": sorted(set(device_ids)),
            }

        try:
            endpoint = resolve_host_api_config(
                host_api_url=host_api_url,
                host_ip=host_ip,
                timeout=timeout,
            )
        except RuntimeError:
            return {
                "success": False,
                "message": "未配置 MYT V3 主机 API 地址或主机 IP",
                "synced_count": 0,
                "created_count": 0,
                "updated_count": 0,
            }

        api_url = endpoint.base_url
        api_host_ip = endpoint.host_ip
        api_timeout = endpoint.timeout

        host_api = MoyuntengHostAPI(base_url=api_url, timeout=api_timeout)
        try:
            payload = await host_api.list_android_clouds()
            items = MoyuntengHostAPI.extract_items(payload)
            if not items:
                code = payload.get("code") if isinstance(payload, dict) else None
                total = 0
                if isinstance(payload, dict):
                    data = payload.get("data")
                    if isinstance(data, dict):
                        total = int(data.get("count") or 0)
                if code in {0, 200} and total == 0:
                    return {
                        "success": True,
                        "message": "官方接口返回 0 台云机",
                        "synced_count": 0,
                        "created_count": 0,
                        "updated_count": 0,
                        "device_ids": [],
                    }
                raise RuntimeError("官方 /android 接口未返回任何云机数据")

            normalized_items = []
            for item in items:
                normalized = DeviceManager._normalize_official_device(item, host_ip=api_host_ip)
                if normalized:
                    normalized_items.append(normalized)

            normalized_items = DeviceManager._consolidate_official_items(normalized_items)

            running_count = sum(1 for item in normalized_items if item.get("status") == DeviceStatus.ONLINE)
            logger.info(
                f"官方云机同步使用接口: /android, 原始总数={len(items)}, 归并后实例={len(normalized_items)}, 运行中={running_count}"
            )

            created_count = 0
            updated_count = 0
            synced = []

            for normalized in normalized_items:
                existing = await DeviceManager.get_device_by_device_id(db, normalized["device_id"])
                if not existing and normalized["api_version"] == "v3":
                    existing = await DeviceManager.get_official_device_by_endpoint(
                        db,
                        port=normalized["port"],
                        api_version=normalized["api_version"],
                        host_ip=normalized["ip_address"],
                    )
                if existing:
                    update_data = {
                        "device_id": normalized["device_id"],
                        "device_name": normalized["device_name"],
                        "status": normalized["status"],
                        "api_version": normalized["api_version"],
                        "v3_bridged_mode": normalized["v3_bridged_mode"],
                        "remark": normalized["remark"] or existing.remark,
                    }
                    if normalized["ip_address"]:
                        update_data["ip_address"] = normalized["ip_address"]
                    if normalized["port"] is not None:
                        update_data["port"] = normalized["port"]
                    if normalized["group_name"]:
                        update_data["group_name"] = normalized["group_name"]

                    await DeviceManager.update_device(db, existing.id, update_data)
                    updated_count += 1
                else:
                    create_data = {
                        "device_id": normalized["device_id"],
                        "device_name": normalized["device_name"],
                        "ip_address": normalized["ip_address"] or api_host_ip,
                        "port": normalized["port"] or 10002,
                        "api_version": normalized["api_version"],
                        "v3_bridged_mode": normalized["v3_bridged_mode"],
                        "status": normalized["status"],
                        "group_name": normalized["group_name"],
                        "remark": normalized["remark"],
                    }
                    await DeviceManager.create_device(db, create_data)
                    created_count += 1

                synced.append(normalized["device_id"])

            reconciled_count = await DeviceManager.reconcile_official_endpoint_records(db, normalized_items)
            removed_count = await DeviceManager.cleanup_official_v3_duplicates(db)

            return {
                "success": True,
                "message": f"已从官方 /android 同步 {len(synced)} 个实例，运行中 {running_count} 台",
                "synced_count": len(synced),
                "created_count": created_count,
                "updated_count": updated_count,
                "reconciled_count": reconciled_count,
                "deduped_count": removed_count,
                "running_count": running_count,
                "device_ids": synced,
            }
        except Exception as e:
            logger.error(f"从官方接口同步云机失败: {e}")
            return {
                "success": False,
                "message": f"从官方 V3 主机接口同步失败: {e}",
                "synced_count": 0,
                "created_count": 0,
                "updated_count": 0,
            }
        finally:
            await host_api.close()

    @classmethod
    async def list_running_official_instances(
        cls,
        *,
        host_api_url: Optional[str] = None,
        host_ip: Optional[str] = None,
        timeout: Optional[int] = None,
        db: Optional[AsyncSession] = None,
    ) -> List[Dict[str, Any]]:
        """获取主机接口当前正在运行的云机实例。"""
        if db is not None and not (host_api_url or host_ip):
            running_items: List[Dict[str, Any]] = []
            targets = await cls._discover_official_sync_targets(db)
            for target_url, target_host_ip, target_timeout in targets:
                running_items.extend(
                    await cls.list_running_official_instances(
                        host_api_url=target_url,
                        host_ip=target_host_ip,
                        timeout=target_timeout,
                        db=None,
                    )
                )
            deduped: Dict[str, Dict[str, Any]] = {}
            for item in running_items:
                deduped[cls._official_instance_key(item)] = item
            return list(deduped.values())

        try:
            api_url, api_host_ip, api_timeout = cls._resolve_host_api_config(
                host_api_url=host_api_url,
                host_ip=host_ip,
                timeout=timeout,
            )
        except Exception:
            return []

        host_api = MoyuntengHostAPI(base_url=api_url, timeout=api_timeout)
        try:
            payload = await host_api.list_android_clouds(running=True)
            items = MoyuntengHostAPI.extract_items(payload)
            normalized_items = []
            for item in items:
                normalized = cls._normalize_official_device(item, host_ip=api_host_ip)
                if normalized:
                    normalized_items.append(normalized)

            normalized_items = cls._consolidate_official_items(normalized_items)
            return [
                item
                for item in normalized_items
                if item.get("status") in {DeviceStatus.ONLINE, DeviceStatus.BUSY}
            ]
        except Exception as exc:
            logger.warning("获取运行中云机失败: {}", exc)
            return []
        finally:
            await host_api.close()

    @classmethod
    async def _resolve_running_official_item_to_device(
        cls,
        db: AsyncSession,
        item: Dict[str, Any],
    ) -> Optional[Device]:
        device_id = str(item.get("device_id") or "").strip()
        if device_id:
            existing = await cls.get_device_by_device_id(db, device_id)
            if existing:
                return existing

        return await cls.get_official_device_by_endpoint(
            db,
            port=item.get("port"),
            api_version=item.get("api_version"),
            host_ip=item.get("ip_address"),
        )

    @classmethod
    async def _load_running_topology_devices(cls, db: AsyncSession) -> List[Device]:
        """补充本地运行拓扑里的设备，避免官方设备行状态滞后时漏扫。"""
        from app.models.cloud_instance import CloudInstance

        result = await db.execute(
            select(Device)
            .join(CloudInstance, CloudInstance.local_device_id == Device.id)
            .where(CloudInstance.is_running.is_(True))
            .order_by(
                CloudInstance.slot_id.asc(),
                CloudInstance.updated_at.desc(),
                Device.id.asc(),
            )
        )
        devices: List[Device] = []
        seen: set[int] = set()
        for device in result.scalars().all():
            if device.id is None or int(device.id) in seen:
                continue
            seen.add(int(device.id))
            devices.append(device)
        return devices

    @classmethod
    async def resolve_active_runtime_devices(
        cls,
        db: AsyncSession,
        *,
        host_api_url: Optional[str] = None,
        host_ip: Optional[str] = None,
        timeout: Optional[int] = None,
        sync_missing: bool = True,
    ) -> List[Device]:
        """
        解析“当前正在运行”的云机所对应的本地设备记录。

        一个坑位可以有多台历史云机，但同一时刻只会运行一台。
        这里以主机接口的 running 云机为准，再反查本地 devices 表。
        """
        topology_devices = await cls._load_running_topology_devices(db)
        topology_device_ids = {
            int(device.id)
            for device in topology_devices
            if getattr(device, "id", None) is not None
        }
        topology_endpoint_keys = {
            cls._official_instance_key(
                {
                    "port": getattr(device, "port", None),
                    "api_version": getattr(device, "api_version", None) or "v2",
                    "device_id": getattr(device, "device_id", None),
                }
            )
            for device in topology_devices
        }
        running_items = await cls.list_running_official_instances(
            host_api_url=host_api_url,
            host_ip=host_ip,
            timeout=timeout,
            db=db if not (host_api_url or host_ip) else None,
        )
        if not running_items:
            return topology_devices

        resolved_by_key: Dict[str, Device] = {}
        unresolved_items: List[Dict[str, Any]] = []
        for item in running_items:
            key = cls._official_instance_key(item)
            if key in topology_endpoint_keys:
                continue
            resolved = await cls._resolve_running_official_item_to_device(db, item)
            if resolved:
                resolved_by_key[key] = resolved
            else:
                unresolved_items.append(item)

        if unresolved_items and sync_missing:
            await cls.sync_devices_from_official(
                db,
                host_api_url=host_api_url,
                host_ip=host_ip,
                timeout=timeout,
            )
            for item in unresolved_items:
                resolved = await cls._resolve_running_official_item_to_device(db, item)
                if resolved:
                    resolved_by_key[cls._official_instance_key(item)] = resolved

        resolved_device_ids = {
            int(device.id)
            for device in resolved_by_key.values()
            if getattr(device, "id", None) is not None
        }
        for device in topology_devices:
            if device.id is None or int(device.id) in resolved_device_ids:
                continue
            resolved_by_key[f"topology:{int(device.id)}"] = device
            resolved_device_ids.add(int(device.id))

        resolved_devices = list(resolved_by_key.values())
        resolved_devices.sort(
            key=lambda device: (
                1 if getattr(device, "id", None) is not None and int(device.id) in topology_device_ids else 0,
                cls._device_status_rank(getattr(device, "status", None)),
                getattr(device, "updated_at", None) or getattr(device, "created_at", None) or datetime.min,
            ),
            reverse=True,
        )
        return resolved_devices

    @classmethod
    async def resolve_active_runtime_device_ids(
        cls,
        db: AsyncSession,
        *,
        host_api_url: Optional[str] = None,
        host_ip: Optional[str] = None,
        timeout: Optional[int] = None,
        sync_missing: bool = True,
    ) -> List[int]:
        devices = await cls.resolve_active_runtime_devices(
            db,
            host_api_url=host_api_url,
            host_ip=host_ip,
            timeout=timeout,
            sync_missing=sync_missing,
        )
        return [
            int(device.id)
            for device in devices
            if getattr(device, "id", None) is not None
        ]

    @staticmethod
    async def update_device(
        db: AsyncSession,
        device_id: int,
        device_data: Dict[str, Any]
    ) -> Optional[Device]:
        """
        更新设备

        Args:
            db: 数据库会话
            device_id: 设备ID
            device_data: 更新数据

        Returns:
            更新后的设备对象
        """
        device = await DeviceManager.get_device(db, device_id)
        if not device:
            return None

        device_data = DeviceManager._prepare_device_payload(device_data)
        for key, value in device_data.items():
            if hasattr(device, key):
                setattr(device, key, value)

        device.updated_at = datetime.utcnow()
        await db.commit()
        await db.refresh(device)
        logger.info(f"更新设备成功: {device.device_name}")
        return device

    @staticmethod
    async def delete_device(db: AsyncSession, device_id: int) -> bool:
        """
        删除设备

        Args:
            db: 数据库会话
            device_id: 设备ID

        Returns:
            是否删除成功
        """
        device = await DeviceManager.get_device(db, device_id)
        if not device:
            return False

        await db.delete(device)
        await db.commit()
        logger.info(f"删除设备成功: {device.device_name}")
        return True

    @staticmethod
    async def update_device_status(
        db: AsyncSession,
        device_id: int,
        status: DeviceStatus
    ) -> Optional[Device]:
        """
        更新设备状态

        Args:
            db: 数据库会话
            device_id: 设备ID
            status: 新状态

        Returns:
            更新后的设备对象
        """
        device = await DeviceManager.get_device(db, device_id)
        if not device:
            return None

        device.status = status
        device.last_heartbeat = datetime.utcnow()
        await db.commit()
        await db.refresh(device)
        return device

    @staticmethod
    async def update_heartbeat(db: AsyncSession, device_id: int) -> Optional[Device]:
        """
        更新设备心跳

        Args:
            db: 数据库会话
            device_id: 设备ID

        Returns:
            更新后的设备对象
        """
        device = await DeviceManager.get_device(db, device_id)
        if not device:
            return None

        device.last_heartbeat = datetime.utcnow()
        await db.commit()
        await db.refresh(device)
        return device

    @staticmethod
    async def check_offline_devices(db: AsyncSession, timeout_minutes: int = 5) -> List[Device]:
        """
        检查离线设备

        Args:
            db: 数据库会话
            timeout_minutes: 超时分钟数

        Returns:
            离线设备列表
        """
        timeout_time = datetime.utcnow() - timedelta(minutes=timeout_minutes)

        query = select(Device).where(
            Device.status == DeviceStatus.ONLINE,
            Device.last_heartbeat < timeout_time
        )

        result = await db.execute(query)
        offline_devices = result.scalars().all()

        # 更新状态为离线
        for device in offline_devices:
            device.status = DeviceStatus.OFFLINE
            logger.warning(f"设备离线: {device.device_name} ({device.device_id})")

        if offline_devices:
            await db.commit()

        return offline_devices

    @staticmethod
    async def get_device_statistics(db: AsyncSession) -> Dict[str, Any]:
        """
        获取设备统计信息

        Args:
            db: 数据库会话

        Returns:
            统计信息
        """
        # 总设备数
        total_result = await db.execute(select(Device))
        total_count = len(total_result.scalars().all())

        # 在线设备数
        online_result = await db.execute(
            select(Device).where(Device.status == DeviceStatus.ONLINE)
        )
        online_count = len(online_result.scalars().all())

        # 离线设备数
        offline_result = await db.execute(
            select(Device).where(Device.status == DeviceStatus.OFFLINE)
        )
        offline_count = len(offline_result.scalars().all())

        # 忙碌设备数
        busy_result = await db.execute(
            select(Device).where(Device.status == DeviceStatus.BUSY)
        )
        busy_count = len(busy_result.scalars().all())

        # 错误设备数
        error_result = await db.execute(
            select(Device).where(Device.status == DeviceStatus.ERROR)
        )
        error_count = len(error_result.scalars().all())

        return {
            "total": total_count,
            "online": online_count,
            "offline": offline_count,
            "busy": busy_count,
            "error": error_count,
            "online_rate": round(online_count / total_count * 100, 2) if total_count > 0 else 0
        }

    @staticmethod
    async def batch_update_status(
        db: AsyncSession,
        device_ids: List[int],
        status: DeviceStatus
    ) -> int:
        """
        批量更新设备状态

        Args:
            db: 数据库会话
            device_ids: 设备ID列表
            status: 新状态

        Returns:
            更新的设备数量
        """
        stmt = (
            update(Device)
            .where(Device.id.in_(device_ids))
            .values(status=status, last_heartbeat=datetime.utcnow())
        )
        result = await db.execute(stmt)
        await db.commit()
        logger.info(f"批量更新设备状态: {len(device_ids)}台设备 -> {status}")
        return result.rowcount

    @staticmethod
    def get_api_client(device: Device, timeout: int = 30):
        """
        获取设备的API客户端（支持v2和v3）

        Args:
            device: 设备对象
            timeout: 请求超时时间（秒）

        Returns:
            API客户端（v2或v3）
        """
        version = MoyuntengVersion.V2 if device.api_version == "v2" else MoyuntengVersion.V3
        resolved_ip = resolve_device_host(getattr(device, "ip_address", None), getattr(device, "port", None))
        return MoyuntengClientFactory.create_client(
            ip=resolved_ip,
            port=device.port,
            version=version,
            timeout=timeout,
            bridged_mode=getattr(device, "v3_bridged_mode", False),
        )

    @staticmethod
    async def test_device_connection(device: Device) -> bool:
        """
        测试设备连接

        Args:
            device: 设备对象

        Returns:
            是否连接成功
        """
        def _run_test() -> bool:
            client = None
            try:
                client = DeviceManager.get_api_client(device, timeout=3)
                # 尝试获取剪贴板内容作为连接测试
                result = client.get_clipboard()
                return result.get("code") == 200
            except Exception as e:
                logger.error(f"设备连接测试失败: {device.device_name}, 错误: {str(e)}")
                return False
            finally:
                if client:
                    client.close()

        try:
            return await asyncio.to_thread(_run_test)
        except Exception as e:
            logger.error(f"设备连接测试失败: {device.device_name}, 错误: {str(e)}")
            return False
