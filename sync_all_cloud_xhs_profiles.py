#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

sys.path.insert(0, os.path.join(os.getcwd(), "backend"))

from sqlalchemy import or_, select

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models.account import Account
from app.models.account_profile_observation import AccountProfileObservation
from app.models.cloud_instance import CloudInstance
from app.models.device import Device
from app.models.slot import Slot
from app.services.account_binding_service import AccountBindingService
from app.services.account_profile_observation_service import AccountProfileObservationService
from app.services.device_manager import DeviceManager
from app.services.inbox_workbench_service import InboxWorkbenchService
from app.services.slot_runtime_service import SlotRuntimeService
from app.services.xhs_account_profile_sync import XHSAccountProfileSyncService
from app.services.xhs_readonly_scan import XHSReadonlyScanService


REPORT_DIR = Path("run-logs/xhs-app-validation")
V3_RUNNING_SCAN_TIMEOUT_SECONDS = 45
DEFAULT_RUNNING_SCAN_TIMEOUT_SECONDS = 18


def _clean_text(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    return text or None


def _is_numeric_owner_uid(value: Any) -> bool:
    text = str(value or "").strip()
    return text.isdigit() and 5 <= len(text) <= 20


def _normalize_owner_profile(owner_profile: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(owner_profile or {})
    owner_name = XHSReadonlyScanService.normalize_owner_name_candidate(normalized.get("owner_name"))
    if owner_name:
        normalized["owner_name"] = owner_name
    return XHSAccountProfileSyncService._normalize_owner_avatar_profile(normalized)


def _has_owner_identity(owner_profile: dict[str, Any]) -> bool:
    return any(
        str(owner_profile.get(key) or "").strip()
        for key in ("owner_name", "owner_red_id", "owner_user_id", "owner_avatar_url", "owner_avatar_local_path")
    )


def _is_no_xhs_account_result(*, warnings: list[str], owner_profile: dict[str, Any]) -> bool:
    if _has_owner_identity(owner_profile):
        return False
    joined = " ".join(str(item or "").strip() for item in (warnings or []) if str(item or "").strip())
    if not joined:
        return False
    return (
        "仅检测到内部 session userId" in joined
        or "未提取到可回填的账号资料" in joined
        or "建议先让小红书进入“我”页并加载个人资料，再重新同步" in joined
    )


def _owner_profile_from_account(account: Account) -> dict[str, Any]:
    owner_uid = _clean_text(getattr(account, "xhs_user_id", None))
    return _normalize_owner_profile(
        {
            "owner_name": _clean_text(getattr(account, "display_name", None))
            or _clean_text(getattr(account, "nickname", None)),
            "owner_user_id": owner_uid,
            "owner_red_id": owner_uid if _is_numeric_owner_uid(owner_uid) else None,
            "owner_internal_user_id": owner_uid if not _is_numeric_owner_uid(owner_uid) else None,
            "owner_avatar_url": _clean_text(getattr(account, "avatar_url", None)),
            "owner_avatar_local_path": _clean_text(getattr(account, "avatar_local_path", None)),
        }
    )


def _owner_profile_from_observation(observation: AccountProfileObservation) -> dict[str, Any]:
    observed_uid = _clean_text(getattr(observation, "observed_xhs_user_id", None))
    return _normalize_owner_profile(
        {
            "owner_name": _clean_text(getattr(observation, "observed_display_name", None))
            or _clean_text(getattr(observation, "observed_name", None))
            or _clean_text(getattr(observation, "observed_nickname", None)),
            "owner_user_id": observed_uid,
            "owner_red_id": observed_uid if _is_numeric_owner_uid(observed_uid) else None,
            "owner_internal_user_id": observed_uid if not _is_numeric_owner_uid(observed_uid) else None,
            "owner_avatar_url": _clean_text(getattr(observation, "avatar_url", None)),
            "owner_avatar_local_path": _clean_text(getattr(observation, "avatar_local_path", None)),
        }
    )


async def _load_targets(slot_index: Optional[int] = None, cloud_name: Optional[str] = None):
    async with AsyncSessionLocal() as db:
        stmt = (
            select(CloudInstance, Slot, Device)
            .join(Slot, Slot.id == CloudInstance.slot_id)
            .outerjoin(Device, Device.id == CloudInstance.local_device_id)
            .where(or_(CloudInstance.status.is_(None), CloudInstance.status != "deleted"))
            .order_by(Slot.index_num.asc(), CloudInstance.is_running.desc(), CloudInstance.id.asc())
        )
        if slot_index is not None:
            stmt = stmt.where(Slot.index_num == int(slot_index))
        if cloud_name:
            stmt = stmt.where(CloudInstance.cloud_name == cloud_name)
        rows = (await db.execute(stmt)).all()
    return rows


async def _refresh_runtime_inventory() -> dict[str, Any]:
    settings = get_settings()
    host_api_url = str(getattr(settings, "MYT_HOST_API_URL", "") or "").strip()
    host_ip = str(getattr(settings, "MYT_LAN_SUPER_SDK_HOST_IP", "") or "192.168.2.125").strip() or "192.168.2.125"
    timeout = int(getattr(settings, "MYT_HOST_API_TIMEOUT", 20) or 20)
    async with AsyncSessionLocal() as db:
        device_sync = await DeviceManager.sync_devices_from_official(
            db,
            host_api_url=host_api_url,
            host_ip=host_ip,
            timeout=timeout,
        )
        topology_sync = await SlotRuntimeService.sync_runtime_topology(db)
    return {
        "device_sync": device_sync,
        "topology_sync": topology_sync,
    }


def _build_live_payload(cloud: CloudInstance, slot: Slot, device: Optional[Device]) -> Optional[dict[str, Any]]:
    if not device or not getattr(device, "ip_address", None) or not getattr(device, "port", None):
        return None
    return {
        "id": int(device.id),
        "device_id": getattr(device, "device_id", None),
        "device_name": getattr(device, "device_name", None),
        "ip_address": getattr(device, "ip_address", None),
        "source_ip_address": getattr(device, "ip_address", None),
        "port": getattr(device, "port", None),
        "api_version": getattr(device, "api_version", None),
        "v3_bridged_mode": bool(getattr(device, "v3_bridged_mode", False)),
        "status": getattr(getattr(device, "status", None), "value", str(getattr(device, "status", "") or "")).lower(),
        "current_account_id": getattr(device, "current_account_id", None),
        "proxy_region": getattr(device, "proxy_region", None),
        "sim_phone": getattr(device, "sim_phone", None),
        "cloud_name": getattr(cloud, "cloud_name", None),
        "slot_index": getattr(slot, "index_num", None),
        "cloud_instance_id": getattr(cloud, "id", None),
        "cloud_status": getattr(cloud, "status", None),
        "cloud_is_running": bool(getattr(cloud, "is_running", False)),
    }


async def _pick_historical_owner_profile(
    db,
    *,
    cloud: CloudInstance,
    device: Optional[Device],
) -> tuple[Optional[Account], Optional[dict[str, Any]], str]:
    cloud_name = _clean_text(getattr(cloud, "cloud_name", None))
    exact_account = None
    if _is_numeric_owner_uid(cloud_name):
        exact_account = (
            await db.execute(
                select(Account)
                .where(Account.xhs_user_id == cloud_name)
                .order_by(Account.updated_at.desc(), Account.id.desc())
            )
        ).scalars().first()

    latest_observation = (
        await db.execute(
            select(AccountProfileObservation)
            .where(AccountProfileObservation.cloud_instance_id == int(cloud.id))
            .order_by(AccountProfileObservation.created_at.desc(), AccountProfileObservation.id.desc())
        )
    ).scalars().first()

    if latest_observation:
        observation_profile = _owner_profile_from_observation(latest_observation)
        observed_red_id = _clean_text(observation_profile.get("owner_red_id") or observation_profile.get("owner_user_id"))
        if exact_account and _is_numeric_owner_uid(cloud_name) and observed_red_id and observed_red_id != cloud_name:
            return exact_account, _owner_profile_from_account(exact_account), "account_exact_uid_overrides_mismatched_observation"
        return exact_account or None, observation_profile, "cloud_observation"

    if exact_account:
        return exact_account, _owner_profile_from_account(exact_account), "account_exact_uid"

    if (
        device
        and _clean_text(getattr(device, "device_name", None)) == cloud_name
        and getattr(device, "current_account_id", None)
    ):
        account = await db.get(Account, int(device.current_account_id))
        if account:
            account_uid = _clean_text(getattr(account, "xhs_user_id", None))
            if _is_numeric_owner_uid(cloud_name) and account_uid and account_uid != cloud_name:
                return None, None, "device_current_account_mismatch"
            return account, _owner_profile_from_account(account), "device_current_account"

    return None, None, "no_historical_profile"


async def _normalize_account_name_if_needed(db, account: Optional[Account]) -> None:
    if not account:
        return
    normalized_name = XHSReadonlyScanService.normalize_owner_name_candidate(
        _clean_text(getattr(account, "display_name", None)) or _clean_text(getattr(account, "nickname", None))
    )
    if not normalized_name:
        return
    changed = False
    if _clean_text(getattr(account, "display_name", None)) != normalized_name:
        account.display_name = normalized_name
        changed = True
    if _clean_text(getattr(account, "nickname", None)) != normalized_name:
        account.nickname = normalized_name
        changed = True
    if changed:
        await db.flush()


async def _update_cloud_profile_marker(
    db,
    *,
    cloud_id: Optional[int],
    status: str,
    reason: Optional[str] = None,
) -> None:
    if cloud_id is None:
        return
    cloud = await db.get(CloudInstance, int(cloud_id))
    if not cloud:
        return
    metadata = dict(getattr(cloud, "metadata_json", None) or {})
    profile_meta = dict(metadata.get("xhs_profile_sync") or {})
    profile_meta.update(
        {
            "status": status,
            "reason": str(reason or "").strip() or None,
            "updated_at": datetime.now().isoformat(timespec="seconds"),
        }
    )
    metadata["xhs_profile_sync"] = profile_meta
    cloud.metadata_json = metadata
    await db.flush()


async def _process_cloud(cloud: CloudInstance, slot: Slot, device: Optional[Device]) -> dict[str, Any]:
    result = {
        "slot_index": getattr(slot, "index_num", None),
        "cloud_instance_id": getattr(cloud, "id", None),
        "cloud_name": getattr(cloud, "cloud_name", None),
        "cloud_status": getattr(cloud, "status", None),
        "cloud_is_running": bool(getattr(cloud, "is_running", False)),
        "device_id": int(device.id) if device and device.id is not None else None,
        "device_name": getattr(device, "device_name", None) if device else None,
        "success": False,
        "source": None,
        "warnings": [],
        "owner_name": None,
        "owner_red_id": None,
        "owner_avatar_url": None,
        "owner_avatar_local_path": None,
        "account_id": None,
        "account_display": None,
    }

    if bool(getattr(cloud, "is_running", False)):
        payload = _build_live_payload(cloud, slot, device)
        if payload is None:
            result["warnings"] = ["运行云机缺少可用设备端点"]
            result["source"] = "running_missing_device"
            return result
        timeout_seconds = (
            V3_RUNNING_SCAN_TIMEOUT_SECONDS
            if str(payload.get("api_version") or "").strip().lower() == "v3"
            else DEFAULT_RUNNING_SCAN_TIMEOUT_SECONDS
        )
        try:
            snapshot = await asyncio.wait_for(
                asyncio.to_thread(XHSAccountProfileSyncService._extract_profile_snapshot, payload),
                timeout=timeout_seconds,
            )
        except asyncio.TimeoutError:
            result["warnings"] = [f"运行云机只读扫描超时（{timeout_seconds}秒）"]
            result["source"] = "running_timeout"
            return result
        except Exception as exc:
            result["warnings"] = [f"运行云机只读扫描异常: {type(exc).__name__}: {exc}"]
            result["source"] = "running_extract_error"
            return result

        async with AsyncSessionLocal() as db:
            persisted = await XHSAccountProfileSyncService._persist_snapshot(db, payload, snapshot)
            owner_profile = _normalize_owner_profile(persisted.get("owner_profile") or {})
            if bool(persisted.get("success")):
                await _update_cloud_profile_marker(
                    db,
                    cloud_id=getattr(cloud, "id", None),
                    status="has_account",
                    reason=None,
                )
            elif _is_no_xhs_account_result(
                warnings=persisted.get("warnings") or [],
                owner_profile=owner_profile,
            ):
                await _update_cloud_profile_marker(
                    db,
                    cloud_id=getattr(cloud, "id", None),
                    status="no_account",
                    reason="本地可读资料仅显示无效/内部 session，未检测到可用小红书账号身份",
                )
            else:
                await _update_cloud_profile_marker(
                    db,
                    cloud_id=getattr(cloud, "id", None),
                    status="scan_failed",
                    reason="运行云机扫描未拿到稳定账号资料",
                )
            await db.commit()
        owner_profile = _normalize_owner_profile(persisted.get("owner_profile") or {})
        account = (persisted.get("account") or {})
        source = "running_live_scan"
        account_display = (
            account.get("display_name")
            or account.get("nickname")
            or owner_profile.get("owner_name")
            or owner_profile.get("owner_red_id")
            or owner_profile.get("owner_user_id")
        )
        if not bool(persisted.get("success")) and _is_no_xhs_account_result(
            warnings=persisted.get("warnings") or [],
            owner_profile=owner_profile,
        ):
            source = "running_no_xhs_account"
            account_display = "无小红书账号"
        result.update(
            {
                "success": bool(persisted.get("success")),
                "source": source,
                "warnings": persisted.get("warnings") or [],
                "owner_name": owner_profile.get("owner_name"),
                "owner_red_id": owner_profile.get("owner_red_id") or owner_profile.get("owner_user_id"),
                "owner_avatar_url": owner_profile.get("owner_avatar_url"),
                "owner_avatar_local_path": owner_profile.get("owner_avatar_local_path"),
                "account_id": persisted.get("account_id"),
                "account_display": account_display,
            }
        )
        return result

    async with AsyncSessionLocal() as db:
        account, owner_profile, source = await _pick_historical_owner_profile(db, cloud=cloud, device=device)
        if not owner_profile:
            result["source"] = source
            if source == "no_historical_profile":
                result["warnings"] = ["历史云机缺少 observation / 精确账号 / 可用设备映射"]
            elif source == "device_current_account_mismatch":
                result["warnings"] = ["设备当前账号与云机名不一致，已拒绝用不安全映射回填"]
            return result

        owner_profile = _normalize_owner_profile(owner_profile)
        if account:
            await _normalize_account_name_if_needed(db, account)
            await AccountProfileObservationService.record_observation(
                db,
                account=account,
                source="cloud_history_fallback",
                owner_profile=owner_profile,
                device=device,
                slot=slot,
                cloud=cloud,
                payload_json={"fallback_source": source},
            )
            await db.commit()

        result.update(
            {
                "success": True,
                "source": source,
                "owner_name": owner_profile.get("owner_name"),
                "owner_red_id": owner_profile.get("owner_red_id") or owner_profile.get("owner_user_id"),
                "owner_avatar_url": owner_profile.get("owner_avatar_url"),
                "owner_avatar_local_path": owner_profile.get("owner_avatar_local_path"),
                "account_id": int(account.id) if account and account.id is not None else None,
                "account_display": (
                    _clean_text(getattr(account, "display_name", None))
                    or _clean_text(getattr(account, "nickname", None))
                    or owner_profile.get("owner_name")
                    or owner_profile.get("owner_red_id")
                    or owner_profile.get("owner_user_id")
                ),
            }
        )
    return result


async def _run(slot_index: Optional[int], cloud_name: Optional[str]) -> dict[str, Any]:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORT_DIR / f"all-cloud-account-safe-sync-{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    inventory_sync = await _refresh_runtime_inventory()
    rows = await _load_targets(slot_index=slot_index, cloud_name=cloud_name)
    results = []
    for cloud, slot, device in rows:
        item = await _process_cloud(cloud, slot, device)
        results.append(item)
        print(
            json.dumps(
                {
                    "slot": item.get("slot_index"),
                    "cloud_name": item.get("cloud_name"),
                    "source": item.get("source"),
                    "success": item.get("success"),
                    "owner_name": item.get("owner_name"),
                    "owner_red_id": item.get("owner_red_id"),
                },
                ensure_ascii=False,
            ),
            flush=True,
        )

    async with AsyncSessionLocal() as db:
        await AccountBindingService.sync_account_runtime_state(db, refresh_topology=False)
    await InboxWorkbenchService.invalidate_cache()

    summary = {
        "scanned_at": datetime.now().isoformat(timespec="seconds"),
        "filters": {"slot_index": slot_index, "cloud_name": cloud_name},
        "inventory_sync": inventory_sync,
        "total_clouds": len(results),
        "success_count": len([item for item in results if item.get("success")]),
        "failed_count": len([item for item in results if not item.get("success")]),
        "results": results,
    }
    report_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"REPORT={report_path}")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="安全同步所有云机的小红书昵称/头像/小红书号")
    parser.add_argument("--slot", type=int, default=None, help="仅同步指定坑位")
    parser.add_argument("--cloud-name", default=None, help="仅同步指定云机")
    args = parser.parse_args()
    summary = asyncio.run(_run(slot_index=args.slot, cloud_name=args.cloud_name))
    print(
        json.dumps(
            {
                "total_clouds": summary["total_clouds"],
                "success_count": summary["success_count"],
                "failed_count": summary["failed_count"],
            },
            ensure_ascii=False,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
