from __future__ import annotations

import asyncio
import contextlib
import json
import threading
from contextlib import asynccontextmanager, contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import IntegrityError

from app.config import get_settings
from app.database import AsyncSessionLocal, _ensure_proxy_order_lease_tables


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _format_ts(value: Optional[datetime]) -> Optional[str]:
    if value is None:
        return None
    return value.strftime("%Y-%m-%d %H:%M:%S.%f")


def _parse_ts(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    text_value = str(value or "").strip()
    if not text_value:
        return None
    for candidate in (text_value, text_value.replace("T", " ")):
        try:
            return datetime.fromisoformat(candidate)
        except Exception:
            continue
    return None


def _clean_text(value: Any) -> Optional[str]:
    text_value = str(value or "").strip()
    return text_value or None


def _normalize_order_ids(order_ids: Iterable[Any]) -> List[int]:
    result: List[int] = []
    for item in list(order_ids or []):
        try:
            order_id = int(item)
        except Exception:
            continue
        if order_id > 0 and order_id not in result:
            result.append(order_id)
    result.sort()
    return result


def _lease_summary(lease: Optional[Dict[str, Any]]) -> str:
    payload = dict(lease or {})
    if not payload:
        return "未知持有者"
    parts: List[str] = []
    holder_label = _clean_text(payload.get("holder_label"))
    if holder_label:
        parts.append(holder_label)
    else:
        owner_type = _clean_text(payload.get("owner_type"))
        owner_key = _clean_text(payload.get("owner_key"))
        if owner_type:
            parts.append(owner_type)
        if owner_key:
            parts.append(owner_key)
    cloud_name = _clean_text(payload.get("cloud_name"))
    if cloud_name:
        parts.append(f"cloud={cloud_name}")
    try:
        slot_index = int(payload.get("slot_index"))
    except Exception:
        slot_index = None
    if slot_index and slot_index > 0:
        parts.append(f"slot={slot_index}")
    lease_reason = _clean_text(payload.get("lease_reason"))
    if lease_reason:
        parts.append(f"reason={lease_reason}")
    expires_at = _clean_text(payload.get("expires_at"))
    if expires_at:
        parts.append(f"expires_at={expires_at}")
    return " / ".join(parts) or "未知持有者"


def _busy_message(order_id: int, lease: Optional[Dict[str, Any]]) -> str:
    return f"订单代理租约占用: order_id={int(order_id)} holder={_lease_summary(lease)}"


class ProxyOrderLeaseBusyError(RuntimeError):
    def __init__(self, order_id: int, lease: Optional[Dict[str, Any]] = None):
        self.order_id = int(order_id)
        self.lease = dict(lease or {})
        super().__init__(_busy_message(self.order_id, self.lease))


class ProxyOrderLeaseService:
    DEFAULT_TTL_SECONDS = 180.0
    HEARTBEAT_INTERVAL_SECONDS = 45.0

    _sync_engine_lock = threading.Lock()
    _sync_engine: Optional[Engine] = None
    _sync_engine_override: Optional[Engine] = None
    _async_session_factory = AsyncSessionLocal

    @classmethod
    def _build_sync_database_url(cls) -> str:
        settings = get_settings()
        url = make_url(settings.DATABASE_URL)
        driver_map = {
            "sqlite+aiosqlite": "sqlite",
            "mysql+aiomysql": "mysql+pymysql",
            "mysql+asyncmy": "mysql+pymysql",
            "postgresql+asyncpg": "postgresql+psycopg",
        }
        drivername = driver_map.get(url.drivername)
        if drivername is None:
            drivername = url.drivername.split("+", 1)[0] if "+" in url.drivername else url.drivername
        return str(url.set(drivername=drivername))

    @classmethod
    def _get_sync_engine(cls) -> Engine:
        if cls._sync_engine_override is not None:
            return cls._sync_engine_override
        with cls._sync_engine_lock:
            if cls._sync_engine is None:
                database_url = cls._build_sync_database_url()
                connect_args: Dict[str, Any] = {}
                if database_url.startswith("sqlite:"):
                    connect_args["timeout"] = 30
                cls._sync_engine = create_engine(
                    database_url,
                    future=True,
                    pool_pre_ping=not database_url.startswith("sqlite:"),
                    connect_args=connect_args,
                )
                with cls._sync_engine.begin() as connection:
                    _ensure_proxy_order_lease_tables(connection)
            return cls._sync_engine

    @classmethod
    def _normalize_meta(cls, value: Any) -> Optional[str]:
        if value in (None, "", {}):
            return None
        try:
            return json.dumps(value, ensure_ascii=False)
        except Exception:
            return json.dumps({"value": str(value)}, ensure_ascii=False)

    @classmethod
    def _lease_payload(
        cls,
        *,
        order_id: int,
        owner_type: str,
        owner_key: str,
        holder_label: Optional[str],
        cloud_name: Optional[str],
        slot_index: Optional[int],
        lease_reason: Optional[str],
        lease_meta: Any,
        last_proxy_ip: Optional[str],
        now: datetime,
        ttl_seconds: float,
    ) -> Dict[str, Any]:
        normalized_owner_type = _clean_text(owner_type)
        normalized_owner_key = _clean_text(owner_key)
        if not normalized_owner_type or not normalized_owner_key:
            raise ValueError("proxy order lease 需要 owner_type 和 owner_key")
        try:
            normalized_slot_index = int(slot_index) if slot_index not in (None, "") else None
        except Exception:
            normalized_slot_index = None
        expires_at = now + timedelta(seconds=max(30.0, float(ttl_seconds or cls.DEFAULT_TTL_SECONDS)))
        return {
            "order_id": int(order_id),
            "owner_type": normalized_owner_type,
            "owner_key": normalized_owner_key,
            "holder_label": _clean_text(holder_label),
            "cloud_name": _clean_text(cloud_name),
            "slot_index": normalized_slot_index,
            "lease_reason": _clean_text(lease_reason),
            "lease_meta": cls._normalize_meta(lease_meta),
            "last_proxy_ip": _clean_text(last_proxy_ip),
            "acquired_at": _format_ts(now),
            "updated_at": _format_ts(now),
            "expires_at": _format_ts(expires_at),
        }

    @classmethod
    def _decode_lease_row(cls, row: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not row:
            return None
        payload = dict(row)
        for key in ("order_id", "slot_index"):
            try:
                payload[key] = int(payload.get(key)) if payload.get(key) not in (None, "") else None
            except Exception:
                payload[key] = None
        meta_text = _clean_text(payload.get("lease_meta"))
        if meta_text:
            try:
                payload["lease_meta"] = json.loads(meta_text)
            except Exception:
                payload["lease_meta"] = meta_text
        else:
            payload["lease_meta"] = None
        expires_at = _parse_ts(payload.get("expires_at"))
        payload["is_active"] = bool(expires_at and expires_at > _utcnow())
        return payload

    @classmethod
    def describe_active_lease(cls, lease: Optional[Dict[str, Any]]) -> str:
        return _lease_summary(lease)

    @classmethod
    async def _fetch_lease_async(cls, order_id: int) -> Optional[Dict[str, Any]]:
        await asyncio.to_thread(cls._get_sync_engine)
        async with cls._async_session_factory() as session:
            result = await session.execute(
                text("SELECT * FROM proxy_order_leases WHERE order_id = :order_id"),
                {"order_id": int(order_id)},
            )
            return cls._decode_lease_row(result.mappings().first())

    @classmethod
    def _fetch_lease_sync_with_connection(cls, connection: Any, order_id: int) -> Optional[Dict[str, Any]]:
        result = connection.execute(
            text("SELECT * FROM proxy_order_leases WHERE order_id = :order_id"),
            {"order_id": int(order_id)},
        )
        return cls._decode_lease_row(result.mappings().first())

    @classmethod
    def get_active_lease_sync(cls, order_id: int) -> Optional[Dict[str, Any]]:
        engine = cls._get_sync_engine()
        with engine.connect() as connection:
            lease = cls._fetch_lease_sync_with_connection(connection, int(order_id))
        return lease if lease and lease.get("is_active") else None

    @classmethod
    def list_active_leases_sync(cls, order_ids: Optional[Sequence[Any]] = None) -> Dict[int, Dict[str, Any]]:
        normalized_order_ids = _normalize_order_ids(order_ids or [])
        result: Dict[int, Dict[str, Any]] = {}
        engine = cls._get_sync_engine()
        with engine.connect() as connection:
            if normalized_order_ids:
                for order_id in normalized_order_ids:
                    lease = cls._fetch_lease_sync_with_connection(connection, order_id)
                    if lease and lease.get("is_active"):
                        result[order_id] = lease
                return result

            rows = connection.execute(
                text(
                    """
                    SELECT *
                    FROM proxy_order_leases
                    WHERE expires_at > :now
                    ORDER BY order_id ASC
                    """
                ),
                {"now": _format_ts(_utcnow())},
            ).mappings()
            for row in rows:
                lease = cls._decode_lease_row(row)
                if lease and lease.get("is_active") and lease.get("order_id") is not None:
                    result[int(lease["order_id"])] = lease
        return result

    @classmethod
    async def acquire(
        cls,
        order_id: int,
        *,
        owner_type: str,
        owner_key: str,
        holder_label: Optional[str] = None,
        cloud_name: Optional[str] = None,
        slot_index: Optional[int] = None,
        lease_reason: Optional[str] = None,
        lease_meta: Any = None,
        last_proxy_ip: Optional[str] = None,
        ttl_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        await asyncio.to_thread(cls._get_sync_engine)
        now = _utcnow()
        payload = cls._lease_payload(
            order_id=int(order_id),
            owner_type=owner_type,
            owner_key=owner_key,
            holder_label=holder_label,
            cloud_name=cloud_name,
            slot_index=slot_index,
            lease_reason=lease_reason,
            lease_meta=lease_meta,
            last_proxy_ip=last_proxy_ip,
            now=now,
            ttl_seconds=ttl_seconds or cls.DEFAULT_TTL_SECONDS,
        )
        async with cls._async_session_factory() as session:
            try:
                update_result = await session.execute(
                    text(
                        """
                        UPDATE proxy_order_leases
                        SET owner_type = :owner_type,
                            owner_key = :owner_key,
                            holder_label = :holder_label,
                            cloud_name = :cloud_name,
                            slot_index = :slot_index,
                            lease_reason = :lease_reason,
                            lease_meta = :lease_meta,
                            last_proxy_ip = CASE
                                WHEN :last_proxy_ip IS NOT NULL THEN :last_proxy_ip
                                ELSE last_proxy_ip
                            END,
                            acquired_at = CASE
                                WHEN owner_type = :owner_type AND owner_key = :owner_key THEN acquired_at
                                ELSE :acquired_at
                            END,
                            updated_at = :updated_at,
                            expires_at = :expires_at
                        WHERE order_id = :order_id
                          AND (
                              (owner_type = :owner_type AND owner_key = :owner_key)
                              OR expires_at <= :updated_at
                          )
                        """
                    ),
                    payload,
                )
                if int(update_result.rowcount or 0) > 0:
                    await session.commit()
                    lease = await cls._fetch_lease_async(int(order_id))
                    if lease is not None:
                        return lease

                await session.execute(
                    text(
                        """
                        INSERT INTO proxy_order_leases (
                            order_id,
                            owner_type,
                            owner_key,
                            holder_label,
                            cloud_name,
                            slot_index,
                            lease_reason,
                            lease_meta,
                            last_proxy_ip,
                            acquired_at,
                            updated_at,
                            expires_at
                        ) VALUES (
                            :order_id,
                            :owner_type,
                            :owner_key,
                            :holder_label,
                            :cloud_name,
                            :slot_index,
                            :lease_reason,
                            :lease_meta,
                            :last_proxy_ip,
                            :acquired_at,
                            :updated_at,
                            :expires_at
                        )
                        """
                    ),
                    payload,
                )
                await session.commit()
                lease = await cls._fetch_lease_async(int(order_id))
                if lease is not None:
                    return lease
            except IntegrityError:
                await session.rollback()
            except Exception:
                await session.rollback()
                raise

        lease = await cls._fetch_lease_async(int(order_id))
        raise ProxyOrderLeaseBusyError(int(order_id), lease if lease and lease.get("is_active") else None)

    @classmethod
    def acquire_sync(
        cls,
        order_id: int,
        *,
        owner_type: str,
        owner_key: str,
        holder_label: Optional[str] = None,
        cloud_name: Optional[str] = None,
        slot_index: Optional[int] = None,
        lease_reason: Optional[str] = None,
        lease_meta: Any = None,
        last_proxy_ip: Optional[str] = None,
        ttl_seconds: Optional[float] = None,
    ) -> Dict[str, Any]:
        now = _utcnow()
        payload = cls._lease_payload(
            order_id=int(order_id),
            owner_type=owner_type,
            owner_key=owner_key,
            holder_label=holder_label,
            cloud_name=cloud_name,
            slot_index=slot_index,
            lease_reason=lease_reason,
            lease_meta=lease_meta,
            last_proxy_ip=last_proxy_ip,
            now=now,
            ttl_seconds=ttl_seconds or cls.DEFAULT_TTL_SECONDS,
        )
        engine = cls._get_sync_engine()
        try:
            with engine.begin() as connection:
                update_result = connection.execute(
                    text(
                        """
                        UPDATE proxy_order_leases
                        SET owner_type = :owner_type,
                            owner_key = :owner_key,
                            holder_label = :holder_label,
                            cloud_name = :cloud_name,
                            slot_index = :slot_index,
                            lease_reason = :lease_reason,
                            lease_meta = :lease_meta,
                            last_proxy_ip = CASE
                                WHEN :last_proxy_ip IS NOT NULL THEN :last_proxy_ip
                                ELSE last_proxy_ip
                            END,
                            acquired_at = CASE
                                WHEN owner_type = :owner_type AND owner_key = :owner_key THEN acquired_at
                                ELSE :acquired_at
                            END,
                            updated_at = :updated_at,
                            expires_at = :expires_at
                        WHERE order_id = :order_id
                          AND (
                              (owner_type = :owner_type AND owner_key = :owner_key)
                              OR expires_at <= :updated_at
                          )
                        """
                    ),
                    payload,
                )
                if int(update_result.rowcount or 0) > 0:
                    lease = cls._fetch_lease_sync_with_connection(connection, int(order_id))
                    if lease is not None:
                        return lease
                connection.execute(
                    text(
                        """
                        INSERT INTO proxy_order_leases (
                            order_id,
                            owner_type,
                            owner_key,
                            holder_label,
                            cloud_name,
                            slot_index,
                            lease_reason,
                            lease_meta,
                            last_proxy_ip,
                            acquired_at,
                            updated_at,
                            expires_at
                        ) VALUES (
                            :order_id,
                            :owner_type,
                            :owner_key,
                            :holder_label,
                            :cloud_name,
                            :slot_index,
                            :lease_reason,
                            :lease_meta,
                            :last_proxy_ip,
                            :acquired_at,
                            :updated_at,
                            :expires_at
                        )
                        """
                    ),
                    payload,
                )
                lease = cls._fetch_lease_sync_with_connection(connection, int(order_id))
                if lease is not None:
                    return lease
        except IntegrityError:
            pass

        lease = cls.get_active_lease_sync(int(order_id))
        raise ProxyOrderLeaseBusyError(int(order_id), lease)

    @classmethod
    async def renew(
        cls,
        order_id: int,
        *,
        owner_type: str,
        owner_key: str,
        ttl_seconds: Optional[float] = None,
        last_proxy_ip: Optional[str] = None,
    ) -> bool:
        await asyncio.to_thread(cls._get_sync_engine)
        now = _utcnow()
        params = {
            "order_id": int(order_id),
            "owner_type": _clean_text(owner_type),
            "owner_key": _clean_text(owner_key),
            "updated_at": _format_ts(now),
            "expires_at": _format_ts(now + timedelta(seconds=max(30.0, float(ttl_seconds or cls.DEFAULT_TTL_SECONDS)))),
            "last_proxy_ip": _clean_text(last_proxy_ip),
        }
        async with cls._async_session_factory() as session:
            try:
                result = await session.execute(
                    text(
                        """
                        UPDATE proxy_order_leases
                        SET updated_at = :updated_at,
                            expires_at = :expires_at,
                            last_proxy_ip = CASE
                                WHEN :last_proxy_ip IS NOT NULL THEN :last_proxy_ip
                                ELSE last_proxy_ip
                            END
                        WHERE order_id = :order_id
                          AND owner_type = :owner_type
                          AND owner_key = :owner_key
                        """
                    ),
                    params,
                )
                await session.commit()
                return int(result.rowcount or 0) > 0
            except Exception:
                await session.rollback()
                raise

    @classmethod
    async def release(
        cls,
        order_id: int,
        *,
        owner_type: str,
        owner_key: str,
    ) -> bool:
        await asyncio.to_thread(cls._get_sync_engine)
        async with cls._async_session_factory() as session:
            try:
                result = await session.execute(
                    text(
                        """
                        DELETE FROM proxy_order_leases
                        WHERE order_id = :order_id
                          AND owner_type = :owner_type
                          AND owner_key = :owner_key
                        """
                    ),
                    {
                        "order_id": int(order_id),
                        "owner_type": _clean_text(owner_type),
                        "owner_key": _clean_text(owner_key),
                    },
                )
                await session.commit()
                return int(result.rowcount or 0) > 0
            except Exception:
                await session.rollback()
                raise

    @classmethod
    def release_sync(
        cls,
        order_id: int,
        *,
        owner_type: str,
        owner_key: str,
    ) -> bool:
        engine = cls._get_sync_engine()
        with engine.begin() as connection:
            result = connection.execute(
                text(
                    """
                    DELETE FROM proxy_order_leases
                    WHERE order_id = :order_id
                      AND owner_type = :owner_type
                      AND owner_key = :owner_key
                    """
                ),
                {
                    "order_id": int(order_id),
                    "owner_type": _clean_text(owner_type),
                    "owner_key": _clean_text(owner_key),
                },
            )
            return int(result.rowcount or 0) > 0

    @classmethod
    async def _heartbeat_loop(
        cls,
        order_ids: Sequence[int],
        *,
        owner_type: str,
        owner_key: str,
        ttl_seconds: float,
        interval_seconds: float,
        stop_event: asyncio.Event,
        last_proxy_ip: Optional[str],
    ) -> None:
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=interval_seconds)
                break
            except asyncio.TimeoutError:
                pass
            for order_id in order_ids:
                try:
                    await cls.renew(
                        int(order_id),
                        owner_type=owner_type,
                        owner_key=owner_key,
                        ttl_seconds=ttl_seconds,
                        last_proxy_ip=last_proxy_ip,
                    )
                except Exception:
                    continue

    @classmethod
    @asynccontextmanager
    async def hold_orders(
        cls,
        order_ids: Sequence[Any],
        *,
        owner_type: str,
        owner_key: str,
        holder_label: Optional[str] = None,
        cloud_name: Optional[str] = None,
        slot_index: Optional[int] = None,
        lease_reason: Optional[str] = None,
        lease_meta: Any = None,
        last_proxy_ip: Optional[str] = None,
        ttl_seconds: Optional[float] = None,
        heartbeat_interval_seconds: Optional[float] = None,
    ):
        normalized_order_ids = _normalize_order_ids(order_ids)
        if not normalized_order_ids:
            yield []
            return

        acquired_order_ids: List[int] = []
        effective_ttl = max(30.0, float(ttl_seconds or cls.DEFAULT_TTL_SECONDS))
        heartbeat_interval = max(
            5.0,
            float(heartbeat_interval_seconds or min(cls.HEARTBEAT_INTERVAL_SECONDS, max(10.0, effective_ttl / 3.0))),
        )
        heartbeat_stop = asyncio.Event()
        heartbeat_task: Optional[asyncio.Task[Any]] = None
        try:
            for order_id in normalized_order_ids:
                await cls.acquire(
                    int(order_id),
                    owner_type=owner_type,
                    owner_key=owner_key,
                    holder_label=holder_label,
                    cloud_name=cloud_name,
                    slot_index=slot_index,
                    lease_reason=lease_reason,
                    lease_meta=lease_meta,
                    last_proxy_ip=last_proxy_ip,
                    ttl_seconds=effective_ttl,
                )
                acquired_order_ids.append(int(order_id))
            heartbeat_task = asyncio.create_task(
                cls._heartbeat_loop(
                    acquired_order_ids,
                    owner_type=owner_type,
                    owner_key=owner_key,
                    ttl_seconds=effective_ttl,
                    interval_seconds=heartbeat_interval,
                    stop_event=heartbeat_stop,
                    last_proxy_ip=last_proxy_ip,
                )
            )
            yield list(acquired_order_ids)
        finally:
            heartbeat_stop.set()
            if heartbeat_task is not None:
                heartbeat_task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await heartbeat_task
            for order_id in reversed(acquired_order_ids):
                with contextlib.suppress(Exception):
                    await cls.release(
                        int(order_id),
                        owner_type=owner_type,
                        owner_key=owner_key,
                    )

    @classmethod
    @contextmanager
    def hold_orders_sync(
        cls,
        order_ids: Sequence[Any],
        *,
        owner_type: str,
        owner_key: str,
        holder_label: Optional[str] = None,
        cloud_name: Optional[str] = None,
        slot_index: Optional[int] = None,
        lease_reason: Optional[str] = None,
        lease_meta: Any = None,
        last_proxy_ip: Optional[str] = None,
        ttl_seconds: Optional[float] = None,
    ):
        normalized_order_ids = _normalize_order_ids(order_ids)
        acquired_order_ids: List[int] = []
        try:
            for order_id in normalized_order_ids:
                cls.acquire_sync(
                    int(order_id),
                    owner_type=owner_type,
                    owner_key=owner_key,
                    holder_label=holder_label,
                    cloud_name=cloud_name,
                    slot_index=slot_index,
                    lease_reason=lease_reason,
                    lease_meta=lease_meta,
                    last_proxy_ip=last_proxy_ip,
                    ttl_seconds=ttl_seconds or cls.DEFAULT_TTL_SECONDS,
                )
                acquired_order_ids.append(int(order_id))
            yield list(acquired_order_ids)
        finally:
            for order_id in reversed(acquired_order_ids):
                with contextlib.suppress(Exception):
                    cls.release_sync(
                        int(order_id),
                        owner_type=owner_type,
                        owner_key=owner_key,
                    )
