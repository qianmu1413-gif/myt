#!/usr/bin/env python3
"""
小红书账号统计与同步助手
========================

注册成功后自动提取昵称、小红书号、接码手机号、云机 IP 等信息，
同时写入本地报表，并尽量同步到后端 accounts 表。
"""

import asyncio
import csv
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from sqlalchemy import or_, select

ROOT_DIR = Path(__file__).resolve().parent
LOCAL_SQLITE_DB = ROOT_DIR / "backend" / "moyunteng.db"

if "DATABASE_URL" not in os.environ and LOCAL_SQLITE_DB.exists():
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{LOCAL_SQLITE_DB}"

sys.path.insert(0, str(ROOT_DIR / "backend"))

from app.database import AsyncSessionLocal  # noqa: E402
from app.models.account import Account, AccountStatus  # noqa: E402
from app.models.device import Device  # noqa: E402
from app.services.account_manager import AccountManager  # noqa: E402
from app.services.account_profile_observation_service import AccountProfileObservationService  # noqa: E402
from xiaohongshu_mobile_common import extract_profile_summary, log  # noqa: E402


REPORT_DIR = Path(os.environ.get("XHS_ACCOUNT_REPORT_DIR", ROOT_DIR / "reports"))
REPORT_JSONL = REPORT_DIR / "xiaohongshu_accounts.jsonl"
REPORT_CSV = REPORT_DIR / "xiaohongshu_accounts.csv"
REPORT_SUMMARY = REPORT_DIR / "xiaohongshu_accounts_summary.json"
DEFAULT_PASSWORD = os.environ.get("XHS_DEFAULT_ACCOUNT_PASSWORD", "xhs-sms-login")
INVALID_NICKNAME_VALUES = {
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
}

CSV_FIELDS = [
    "collected_at",
    "script_name",
    "cloud_ip",
    "proxy_ip",
    "proxy_region",
    "proxy_city",
    "previous_proxy_ip",
    "proxy_order_id",
    "adb_port",
    "device_addr",
    "registration_phone",
    "sms_phone",
    "xhs_user_id",
    "nickname",
    "public_notes_count",
    "grizzly_order_id",
    "sms_code",
    "country",
    "service",
    "product",
    "backend_account_id",
    "backend_device_id",
    "backend_device_name",
    "backend_synced",
    "backend_error",
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _record_key(record: Dict[str, Any]) -> str:
    phone = str(record.get("registration_phone") or "").strip()
    if phone:
        return phone
    if record.get("xhs_user_id"):
        return f"xhs:{record['xhs_user_id']}"
    return f"{record.get('cloud_ip')}:{record.get('adb_port')}:{record.get('nickname') or 'unknown'}"


def _load_local_records() -> List[Dict[str, Any]]:
    if not REPORT_JSONL.exists():
        return []

    records: List[Dict[str, Any]] = []
    for line in REPORT_JSONL.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return records


def _build_summary(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    by_ip: Dict[str, int] = {}
    for record in records:
        ip = record.get("cloud_ip") or "unknown"
        by_ip[ip] = by_ip.get(ip, 0) + 1

    latest = None
    if records:
        latest = sorted(records, key=lambda item: item.get("collected_at", ""))[-1]

    return {
        "total_successful_accounts": len(records),
        "latest_collected_at": latest.get("collected_at") if latest else None,
        "latest_account": latest,
        "by_ip": by_ip,
    }


def _save_local_records(records: List[Dict[str, Any]]) -> None:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)

    ordered = sorted(records, key=lambda item: item.get("collected_at", ""))

    with REPORT_JSONL.open("w", encoding="utf-8") as handle:
        for record in ordered:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    with REPORT_CSV.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for record in ordered:
            row = {field: record.get(field) for field in CSV_FIELDS}
            writer.writerow(row)

    REPORT_SUMMARY.write_text(
        json.dumps(_build_summary(ordered), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _candidate_device_ports(adb_port: Any) -> List[int]:
    try:
        port = int(adb_port)
    except (TypeError, ValueError):
        return []

    candidates = [port, port + 1, port - 1]
    return [value for index, value in enumerate(candidates) if value > 0 and value not in candidates[:index]]


def _looks_like_real_phone(value: Any) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    return text.startswith("+") or text.isdigit()


def _is_valid_nickname(value: Any) -> bool:
    text = str(value or "").strip().strip("\"'").lstrip("@")
    if not text or text in INVALID_NICKNAME_VALUES:
        return False
    if len(text) > 24 or text.isdigit():
        return False
    if any(token in text for token in ("小红书号", "编辑资料", "点击这里", "关注", "粉丝", "获赞", "收藏")):
        return False
    return True


async def _resolve_device_for_record(db, record: Dict[str, Any]) -> Optional[Device]:
    xhs_user_id = str(record.get("xhs_user_id") or "").strip()
    if xhs_user_id:
        exact_name_result = await db.execute(
            select(Device).where(Device.device_name == xhs_user_id).order_by(Device.id.desc())
        )
        exact_name_device = exact_name_result.scalars().first()
        if exact_name_device:
            return exact_name_device

    if record.get("cloud_ip") and record.get("adb_port"):
        port_candidates = _candidate_device_ports(record["adb_port"])
        port_filters = [Device.port == port for port in port_candidates]
        device_result = await db.execute(
            select(Device).where(
                Device.ip_address == record["cloud_ip"],
                or_(*port_filters),
            )
        )
        matched_devices = device_result.scalars().all()
        if matched_devices:
            port_priority = {port: index for index, port in enumerate(port_candidates)}
            ranked_devices = sorted(
                matched_devices,
                key=lambda item: (
                    0 if xhs_user_id and str(item.device_name or "").strip() == xhs_user_id else 1,
                    port_priority.get(item.port, 999),
                    -(item.id or 0),
                ),
            )
            return ranked_devices[0]

    return None


async def _resolve_existing_account(db, registration_phone: str, xhs_user_id: str) -> Optional[Account]:
    if registration_phone:
        existing = await AccountManager.get_account_by_phone(db, registration_phone)
        if existing:
            return existing

    if xhs_user_id:
        result = await db.execute(
            select(Account).where(Account.xhs_user_id == xhs_user_id).order_by(Account.id.desc())
        )
        return result.scalars().first()

    return None


def _can_bind_device_to_account(
    device: Optional[Device],
    current_account: Optional[Account],
    target_account: Optional[Account],
    registration_phone: str,
    xhs_user_id: str,
) -> bool:
    if not device or not target_account:
        return False
    if not current_account:
        return True
    if current_account.id == target_account.id:
        return True

    current_phone = str(getattr(current_account, "phone", "") or "").strip()
    current_xhs_user_id = str(getattr(current_account, "xhs_user_id", "") or "").strip()
    if registration_phone and current_phone == registration_phone:
        return True
    if xhs_user_id and current_xhs_user_id == xhs_user_id:
        return True
    if not current_xhs_user_id and not _looks_like_real_phone(current_phone):
        return True
    return False


async def _sync_backend_account(record: Dict[str, Any]) -> Dict[str, Any]:
    async with AsyncSessionLocal() as db:
        device = await _resolve_device_for_record(db, record)

        registration_phone = str(record.get("registration_phone") or "").strip()
        if not registration_phone and device and device.sim_phone:
            registration_phone = str(device.sim_phone).strip()
            record["registration_phone"] = registration_phone
            record["sms_phone"] = record.get("sms_phone") or registration_phone

        xhs_user_id = str(record.get("xhs_user_id") or "").strip()
        avatar_url = str(record.get("avatar_url") or "").strip()
        avatar_local_path = str(record.get("avatar_local_path") or "").strip()
        profile_source = str(
            record.get("profile_source")
            or record.get("observation_source")
            or "register_success"
        ).strip() or "register_success"
        now = datetime.now(timezone.utc)
        if not registration_phone:
            return {
                "backend_account_id": None,
                "backend_device_id": device.id if device else None,
                "backend_device_name": device.device_name if device else None,
            }

        existing = await _resolve_existing_account(db, registration_phone, xhs_user_id)
        proxy_ip = str(record.get("proxy_ip") or "").strip()
        proxy_region = str(record.get("proxy_region") or "").strip()

        payload = {
            "nickname": record.get("nickname"),
            "display_name": record.get("nickname"),
            "xhs_user_id": xhs_user_id or None,
            "sms_phone": record.get("sms_phone") or registration_phone,
            "current_ip": proxy_ip or record.get("cloud_ip"),
            "proxy_region": proxy_region or None,
            "remark": f"自动采集于 {record.get('script_name')}，灰熊订单 {record.get('grizzly_order_id')}",
            "tags": [
                "auto_collected",
                "register_success",
                f"service:{record.get('service') or 'unknown'}",
                f"country:{record.get('country') or 'unknown'}",
            ],
            "notes_count": record.get("public_notes_count") or 0,
            "last_login": now,
            "last_active_at": now,
            "profile_synced_at": now,
            "last_profile_source_at": now,
            "profile_source": profile_source,
            "status": AccountStatus.ACTIVE,
        }
        if avatar_url:
            payload["avatar_url"] = avatar_url
        if avatar_local_path:
            payload["avatar_local_path"] = avatar_local_path
        if device:
            payload["device_id"] = device.id
        if existing and registration_phone and str(existing.phone or "").strip() != registration_phone:
            payload["phone"] = registration_phone

        if existing:
            account = await AccountManager.update_account(db, existing.id, payload)
        else:
            create_payload = {
                "phone": registration_phone,
                "password": DEFAULT_PASSWORD,
                "device_id": device.id if device else None,
                "register_date": datetime.now(timezone.utc),
                **payload,
            }
            account = await AccountManager.create_account(db, create_payload)

        backend_device_id = None
        backend_device_name = None
        if account and device:
            current_account = None
            if device.current_account_id:
                current_account = await AccountManager.get_account(db, device.current_account_id)

            if _can_bind_device_to_account(
                device=device,
                current_account=current_account,
                target_account=account,
                registration_phone=registration_phone,
                xhs_user_id=xhs_user_id,
            ):
                device.current_account_id = account.id
                device.sim_phone = registration_phone
                backend_device_id = device.id
                backend_device_name = device.device_name
            if proxy_ip:
                device.proxy_ip = proxy_ip
            if proxy_region:
                device.proxy_region = proxy_region

        if account:
            await AccountProfileObservationService.record_observation(
                db,
                account=account,
                source=str(record.get("observation_source") or profile_source or "register_success"),
                device=device,
                payload_json={
                    "script_name": record.get("script_name"),
                    "profile_source": profile_source,
                    "proxy_ip": proxy_ip or None,
                    "proxy_region": proxy_region or None,
                    "proxy_city": record.get("proxy_city"),
                    "previous_proxy_ip": record.get("previous_proxy_ip"),
                    "proxy_order_id": record.get("proxy_order_id"),
                    "cloud_ip": record.get("cloud_ip"),
                },
            )

        await db.commit()
        if device and backend_device_id:
            await db.refresh(device)

        return {
            "backend_account_id": account.id if account else None,
            "backend_device_id": backend_device_id,
            "backend_device_name": backend_device_name,
        }


def collect_account_record(
    d,
    cloud_ip: str,
    adb_port: str,
    registration_phone: Optional[str] = None,
    order_id: Optional[str] = None,
    sms_code: Optional[str] = None,
    country: Optional[str] = None,
    service: Optional[str] = None,
    product: Optional[str] = None,
    script_name: Optional[str] = None,
    proxy_ip: Optional[str] = None,
    proxy_region: Optional[str] = None,
    proxy_city: Optional[str] = None,
    previous_proxy_ip: Optional[str] = None,
    proxy_order_id: Optional[str] = None,
    profile_collect_attempts: int = 6,
    profile_collect_retry_delay_seconds: float = 10.0,
    expected_xhs_user_id: Optional[str] = None,
    allow_partial_profile: bool = False,
) -> Dict[str, Any]:
    attempts = max(1, int(profile_collect_attempts or 1))
    retry_delay = max(0.0, float(profile_collect_retry_delay_seconds or 0.0))
    last_error: Optional[Exception] = None
    best_profile: Dict[str, Any] = {}

    for attempt in range(1, attempts + 1):
        try:
            profile = extract_profile_summary(d)
            nickname = str(profile.get("nickname") or "").strip()
            if not _is_valid_nickname(nickname):
                nickname = ""
            xhs_user_id = str(profile.get("xhs_user_id") or "").strip()
            if nickname or xhs_user_id:
                best_profile.update(
                    {
                        "nickname": nickname or best_profile.get("nickname"),
                        "xhs_user_id": xhs_user_id or best_profile.get("xhs_user_id"),
                        "public_notes_count": profile.get("public_notes_count") or best_profile.get("public_notes_count") or 0,
                    }
                )
            if nickname and xhs_user_id:
                break
            missing_parts = []
            if not nickname:
                missing_parts.append("昵称")
            if not xhs_user_id:
                missing_parts.append("小红书号")
            log(
                f"账号信息第{attempt}次采集不完整，缺少{'/'.join(missing_parts)}"
            )
        except Exception as exc:
            last_error = exc
            log(f"账号信息第{attempt}次采集失败: {exc}")

        if attempt < attempts:
            time.sleep(retry_delay)

    expected_xhs_user_id = str(expected_xhs_user_id or "").strip()
    if expected_xhs_user_id and not best_profile.get("xhs_user_id"):
        best_profile["xhs_user_id"] = expected_xhs_user_id

    has_nickname = bool(str(best_profile.get("nickname") or "").strip())
    has_xhs_user_id = bool(str(best_profile.get("xhs_user_id") or "").strip())
    can_accept_partial_profile = bool(
        allow_partial_profile
        and has_nickname
        and (registration_phone or expected_xhs_user_id)
    )

    if not has_nickname or (not has_xhs_user_id and not can_accept_partial_profile):
        if last_error:
            raise last_error
        raise RuntimeError("采集到的账号信息不完整")
    if not has_xhs_user_id and can_accept_partial_profile:
        log("账号信息采集缺少小红书号，沿用已知手机号继续回写昵称")

    profile = best_profile
    return {
        "collected_at": _now_iso(),
        "script_name": script_name or "unknown",
        "cloud_ip": cloud_ip,
        "proxy_ip": proxy_ip,
        "proxy_region": proxy_region,
        "proxy_city": proxy_city,
        "previous_proxy_ip": previous_proxy_ip,
        "proxy_order_id": str(proxy_order_id) if proxy_order_id is not None else None,
        "adb_port": str(adb_port),
        "device_addr": f"{cloud_ip}:{adb_port}",
        "registration_phone": registration_phone,
        "sms_phone": registration_phone,
        "xhs_user_id": profile.get("xhs_user_id"),
        "nickname": profile.get("nickname"),
        "public_notes_count": profile.get("public_notes_count") or 0,
        "grizzly_order_id": str(order_id) if order_id is not None else None,
        "sms_code": sms_code,
        "country": country,
        "service": service,
        "product": product,
    }


def persist_account_record(record: Dict[str, Any], sync_backend: bool = True) -> Dict[str, Any]:
    records = _load_local_records()
    by_key = {_record_key(item): item for item in records}
    can_sync_backend = sync_backend and bool(str(record.get("registration_phone") or "").strip())

    result = {
        "backend_synced": False,
        "backend_error": None,
        "backend_account_id": None,
        "backend_device_id": None,
        "backend_device_name": None,
    }

    if can_sync_backend:
        try:
            backend_meta = asyncio.run(_sync_backend_account(record))
            result.update(backend_meta)
            result["backend_synced"] = True
        except Exception as exc:
            result["backend_error"] = str(exc)
    elif sync_backend:
        result["backend_error"] = "missing registration_phone, skipped backend sync"

    record.update(
        {
            "backend_synced": result["backend_synced"],
            "backend_account_id": result["backend_account_id"],
            "backend_device_id": result["backend_device_id"],
            "backend_device_name": result["backend_device_name"],
            "backend_error": result["backend_error"],
        }
    )
    by_key[_record_key(record)] = record
    _save_local_records(list(by_key.values()))

    result.update(
        {
            "record": record,
            "csv_path": str(REPORT_CSV),
            "jsonl_path": str(REPORT_JSONL),
            "summary_path": str(REPORT_SUMMARY),
        }
    )
    return result


def collect_and_store_account_record(
    d,
    cloud_ip: str,
    adb_port: str,
    registration_phone: Optional[str] = None,
    order_id: Optional[str] = None,
    sms_code: Optional[str] = None,
    country: Optional[str] = None,
    service: Optional[str] = None,
    product: Optional[str] = None,
    script_name: Optional[str] = None,
    sync_backend: bool = True,
    proxy_ip: Optional[str] = None,
    proxy_region: Optional[str] = None,
    proxy_city: Optional[str] = None,
    previous_proxy_ip: Optional[str] = None,
    proxy_order_id: Optional[str] = None,
    profile_collect_attempts: int = 6,
    profile_collect_retry_delay_seconds: float = 10.0,
    expected_xhs_user_id: Optional[str] = None,
    allow_partial_profile: bool = False,
) -> Dict[str, Any]:
    record = collect_account_record(
        d=d,
        cloud_ip=cloud_ip,
        adb_port=adb_port,
        registration_phone=registration_phone,
        order_id=order_id,
        sms_code=sms_code,
        country=country,
        service=service,
        product=product,
        script_name=script_name,
        proxy_ip=proxy_ip,
        proxy_region=proxy_region,
        proxy_city=proxy_city,
        previous_proxy_ip=previous_proxy_ip,
        proxy_order_id=proxy_order_id,
        profile_collect_attempts=profile_collect_attempts,
        profile_collect_retry_delay_seconds=profile_collect_retry_delay_seconds,
        expected_xhs_user_id=expected_xhs_user_id,
        allow_partial_profile=allow_partial_profile,
    )
    result = persist_account_record(record, sync_backend=sync_backend)
    log(
        f"账号统计已写入: 昵称={record.get('nickname') or '--'} "
        f"小红书号={record.get('xhs_user_id') or '--'} "
        f"手机号={record.get('registration_phone') or '--'}"
    )
    return result
