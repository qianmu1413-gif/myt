import json
import asyncio
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import get_db
from app.models.device import DeviceStatus
from app.schemas.device import (
    DeviceCreate,
    DeviceListResponse,
    DeviceResponse,
    DeviceStatistics,
    DeviceUpdate,
)
from app.services.device_manager import DeviceManager
from app.services.kuaidaili_api import (
    KuaiDaiLiAPIError,
    KuaiDaiLiConfigError,
    build_kuaidaili_client_from_settings,
)
from app.services.xhs_nickname_generator import XHSNicknameGenerator
from app.services.xhs_persona_service import XHSPersonaService
from app.services.xhs_profile_manager import XHSProfileManager

router = APIRouter()
settings = get_settings()


class BatchCloudLifecycleRequest(BaseModel):
    device_ids: list[int] = Field(default_factory=list)


class DeviceProxyAssignRequest(BaseModel):
    auto_whitelist: bool = True
    protocol: str = Field("http", pattern="^(http|https|socks5|1|2|3)$")


def _parse_device_ids_text(raw: Optional[str]) -> list[int]:
    text = str(raw or "").strip()
    if not text:
        return []
    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [int(item) for item in parsed]
    except Exception:
        pass
    return [int(item.strip()) for item in text.split(",") if item.strip()]


@router.post("/{device_id}/xhs/profile")
async def update_xhs_profile(
    device_id: int,
    nickname: Optional[str] = Form(default=None),
    avatar: Optional[UploadFile] = File(default=None),
    db: AsyncSession = Depends(get_db),
):
    avatar_bytes: Optional[bytes] = None
    avatar_filename: Optional[str] = None
    if avatar is not None:
        avatar_bytes = await avatar.read()
        avatar_filename = avatar.filename or "avatar.jpg"
        if not avatar_bytes:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上传头像不能为空")

    try:
        result = await XHSProfileManager.update_device_profile(
            db,
            device_id=device_id,
            nickname=nickname,
            avatar_bytes=avatar_bytes,
            avatar_filename=avatar_filename,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"资料更新失败: {exc}") from exc

    return {
        "success": True,
        "message": "小红书资料更新成功",
        "data": result,
    }


@router.post("/xhs/profile/batch")
async def batch_update_xhs_profile(
    device_ids: str = Form(...),
    nickname_mode: str = Form(default="fragmented"),
    nickname_prefix: Optional[str] = Form(default=None),
    nickname_start: int = Form(default=1),
    nickname_width: int = Form(default=2),
    custom_nicknames: Optional[str] = Form(default=None),
    gender: Optional[str] = Form(default=None),
    age_range: Optional[str] = Form(default=None),
    keyword_text: Optional[str] = Form(default=None),
    avatar_mode: str = Form(default="auto"),
    avatar: Optional[UploadFile] = File(default=None),
    db: AsyncSession = Depends(get_db),
):
    try:
        parsed_ids = _parse_device_ids_text(device_ids)
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"device_ids 格式错误: {exc}") from exc

    if not parsed_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="请至少选择一台设备")

    avatar_bytes: Optional[bytes] = None
    avatar_filename: Optional[str] = None
    if avatar is not None:
        avatar_bytes = await avatar.read()
        avatar_filename = avatar.filename or "avatar.jpg"
        if not avatar_bytes:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上传头像不能为空")

    normalized_avatar_mode = str(avatar_mode or "auto").strip().lower()
    normalized_nickname_mode = str(nickname_mode or "fragmented").strip().lower()
    if normalized_avatar_mode not in {"upload", "auto"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的头像模式")
    if normalized_nickname_mode not in {"prefix", "custom_list", "style", "fragmented"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="不支持的昵称模式")
    if normalized_avatar_mode == "upload" and normalized_nickname_mode == "prefix" and not str(nickname_prefix or "").strip() and not avatar_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="批量修改时昵称和头像至少填写一个")

    should_generate_nickname = normalized_nickname_mode in {"custom_list", "style", "fragmented"} or bool(str(nickname_prefix or "").strip())
    persona_batch = []
    nicknames = [None] * len(parsed_ids)
    avatar_candidates = []

    if normalized_avatar_mode == "auto" and normalized_nickname_mode in {"style", "fragmented"}:
        try:
            persona_batch = XHSPersonaService.generate_batch(
                count=len(parsed_ids),
                gender=gender,
                age_range=age_range,
                keyword_text=keyword_text,
                remember_history=True,
            )
            nicknames = [str(item.get("nickname") or "").strip() or None for item in persona_batch]
            avatar_candidates = [item.get("avatar") for item in persona_batch]
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"自动生成人设失败: {exc}") from exc
    else:
        try:
                nicknames = XHSNicknameGenerator.generate_batch(
                    count=len(parsed_ids),
                    mode=normalized_nickname_mode,
                    nickname_prefix=nickname_prefix,
                    nickname_start=nickname_start,
                    nickname_width=nickname_width,
                    custom_nicknames=custom_nicknames,
                    gender=gender,
                    age_range=age_range,
                    keyword_text=keyword_text,
                    remember_history=True,
                ) if should_generate_nickname else [None] * len(parsed_ids)
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

        if normalized_avatar_mode == "auto":
            try:
                avatar_candidates = XHSPersonaService.generate_avatar_batch(
                    count=len(parsed_ids),
                    gender=gender,
                    age_range=age_range,
                )
            except ValueError as exc:
                raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
            except Exception as exc:
                raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"自动找头像失败: {exc}") from exc

    results = []
    success_count = 0
    for index, device_id in enumerate(parsed_ids, start=0):
        nickname = nicknames[index] if index < len(nicknames) else None
        current_avatar_bytes = avatar_bytes
        current_avatar_filename = avatar_filename
        if normalized_avatar_mode == "auto":
            candidate = avatar_candidates[index]
            current_avatar_bytes = candidate.image_bytes
            current_avatar_filename = candidate.filename
        try:
            result = await XHSProfileManager.update_device_profile(
                db,
                device_id=int(device_id),
                nickname=nickname,
                avatar_bytes=current_avatar_bytes,
                avatar_filename=current_avatar_filename,
            )
            results.append({"device_id": int(device_id), "success": True, "data": result})
            success_count += 1
        except Exception as exc:  # noqa: BLE001
            results.append({"device_id": int(device_id), "success": False, "message": str(exc)})

    return {
        "success": success_count > 0,
        "message": f"批量资料修改完成：成功 {success_count} 台，失败 {len(parsed_ids) - success_count} 台",
        "success_count": success_count,
        "failed_count": len(parsed_ids) - success_count,
        "results": results,
    }


@router.post("/", response_model=DeviceResponse, status_code=status.HTTP_201_CREATED)
async def create_device(
    device: DeviceCreate,
    db: AsyncSession = Depends(get_db),
):
    existing_device = await DeviceManager.get_device_by_device_id(db, device.device_id)
    if existing_device:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Device ID {device.device_id} already exists",
        )

    new_device = await DeviceManager.create_device(db, device.model_dump())
    return await DeviceManager.enrich_device(db, new_device)


@router.get("/", response_model=DeviceListResponse)
async def list_devices(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=1000),
    status: Optional[DeviceStatus] = None,
    group_name: Optional[str] = None,
    managed_only: bool = True,
    sync_official: bool = False,
    db: AsyncSession = Depends(get_db),
):
    if sync_official:
        await DeviceManager.sync_devices_from_official(db)

    all_devices = await DeviceManager.list_devices(
        db,
        skip=0,
        limit=10000,
        status=status,
        group_name=group_name,
    )
    if managed_only:
        all_devices = [item for item in all_devices if DeviceManager.is_managed_device_record(item)]

    all_devices = sorted(
        all_devices,
        key=lambda item: item.updated_at or item.created_at or datetime.min,
        reverse=True,
    )
    all_devices = sorted(
        all_devices,
        key=lambda item: 0 if DeviceManager.is_managed_device_record(item) else 1,
    )

    devices = all_devices[skip: skip + limit]
    enriched_devices = await DeviceManager.enrich_devices(db, devices)

    return {
        "total": len(all_devices),
        "devices": enriched_devices,
    }


@router.post("/sync/official")
async def sync_devices_from_official(db: AsyncSession = Depends(get_db)):
    result = await DeviceManager.sync_devices_from_official(db)

    if not result.get("success"):
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=result.get("message"))

    return result


@router.post("/{device_id}/cloud/{action}")
async def operate_cloud_lifecycle(
    device_id: int,
    action: str,
    db: AsyncSession = Depends(get_db),
):
    try:
        result = await DeviceManager.perform_cloud_lifecycle_action(db, device_id, action)
    except ValueError as exc:
        detail = str(exc)
        status_code = status.HTTP_404_NOT_FOUND if "does not exist" in detail.lower() else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=status_code, detail=detail) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    return {
        "success": True,
        "message": f"Cloud {result['cloud_name']} {result['action']} completed",
        "data": result,
    }


@router.post("/cloud/{action}")
async def batch_operate_cloud_lifecycle(
    action: str,
    request: BatchCloudLifecycleRequest,
    db: AsyncSession = Depends(get_db),
):
    normalized_action = str(action or "").strip().lower()
    if normalized_action not in {"start", "stop", "restart"}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported cloud action: {action}",
        )

    if not request.device_ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Please select devices first")

    results = []
    success_count = 0

    for device_id in request.device_ids:
        try:
            data = await DeviceManager.perform_cloud_lifecycle_action(
                db,
                device_id,
                normalized_action,
                sync_after=False,
            )
            results.append({"device_id": device_id, "success": True, "data": data})
            success_count += 1
        except Exception as exc:  # noqa: BLE001
            results.append({"device_id": device_id, "success": False, "message": str(exc)})

    if success_count:
        try:
            await DeviceManager.sync_devices_from_official(db)
        except Exception:
            pass

    return {
        "success": success_count > 0,
        "message": (
            f"Batch cloud action finished: success {success_count}, "
            f"failed {len(results) - success_count}"
        ),
        "action": normalized_action,
        "success_count": success_count,
        "failed_count": len(results) - success_count,
        "results": results,
    }


@router.post("/{device_id}/proxy/assign")
async def assign_kuaidaili_proxy(
    device_id: int,
    request: DeviceProxyAssignRequest,
    db: AsyncSession = Depends(get_db),
):
    device = await DeviceManager.get_device(db, device_id)
    if not device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device {device_id} does not exist",
        )

    client = None
    try:
        client = build_kuaidaili_client_from_settings()
        whitelist_result = None
        if request.auto_whitelist:
            whitelist_result = await asyncio.to_thread(client.ensure_white_ip)

        proxy_result = await asyncio.to_thread(
            client.get_proxy,
            num=1,
            protocol=request.protocol,
        )
    except KuaiDaiLiConfigError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
    except KuaiDaiLiAPIError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"KuaiDaiLi request failed: {exc}",
        ) from exc
    finally:
        if client:
            client.close()

    proxy_list = proxy_result.get("proxy_list") or []
    if not proxy_list:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="KuaiDaiLi did not return a proxy IP",
        )

    updated_device = await DeviceManager.update_device(db, device_id, {"proxy_ip": proxy_list[0]})

    return {
        "success": True,
        "message": f"Assigned proxy {proxy_list[0]} to {device.device_name}",
        "data": {
            "device": await DeviceManager.enrich_device(db, updated_device),
            "proxy_ip": proxy_list[0],
            "order_left_count": proxy_result.get("order_left_count"),
            "dedup_count": proxy_result.get("dedup_count"),
            "whitelist": whitelist_result,
        },
    }


@router.get("/statistics", response_model=DeviceStatistics)
async def get_device_statistics(db: AsyncSession = Depends(get_db)):
    return await DeviceManager.get_device_statistics(db)


@router.get("/{device_id}", response_model=DeviceResponse)
async def get_device(
    device_id: int,
    db: AsyncSession = Depends(get_db),
):
    device = await DeviceManager.get_device(db, device_id)
    if not device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device {device_id} does not exist",
        )
    return await DeviceManager.enrich_device(db, device)


@router.put("/{device_id}", response_model=DeviceResponse)
async def update_device(
    device_id: int,
    device_update: DeviceUpdate,
    db: AsyncSession = Depends(get_db),
):
    updated_device = await DeviceManager.update_device(
        db,
        device_id,
        device_update.model_dump(exclude_unset=True),
    )
    if not updated_device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device {device_id} does not exist",
        )

    return await DeviceManager.enrich_device(db, updated_device)


@router.delete("/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_device(
    device_id: int,
    db: AsyncSession = Depends(get_db),
):
    success = await DeviceManager.delete_device(db, device_id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device {device_id} does not exist",
        )


@router.post("/{device_id}/heartbeat", response_model=DeviceResponse)
async def update_heartbeat(
    device_id: int,
    db: AsyncSession = Depends(get_db),
):
    device = await DeviceManager.update_heartbeat(db, device_id)
    if not device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device {device_id} does not exist",
        )
    return await DeviceManager.enrich_device(db, device)


@router.post("/{device_id}/test-connection")
async def test_device_connection(
    device_id: int,
    db: AsyncSession = Depends(get_db),
):
    device = await DeviceManager.get_device(db, device_id)
    if not device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Device {device_id} does not exist",
        )

    is_connected = await DeviceManager.test_device_connection(device)
    return {
        "device_id": device_id,
        "device_name": device.device_name,
        "connected": is_connected,
        "message": "Connection successful" if is_connected else "Connection failed",
    }


@router.post("/batch/update-status")
async def batch_update_status(
    device_ids: List[int],
    new_status: DeviceStatus,
    db: AsyncSession = Depends(get_db),
):
    count = await DeviceManager.batch_update_status(db, device_ids, new_status)
    return {
        "updated_count": count,
        "message": f"Updated {count} devices",
    }


@router.post("/check-offline")
async def check_offline_devices(
    timeout_minutes: int = 5,
    db: AsyncSession = Depends(get_db),
):
    offline_devices = await DeviceManager.check_offline_devices(db, timeout_minutes)
    return {
        "offline_count": len(offline_devices),
        "devices": [
            {
                "id": device.id,
                "device_name": device.device_name,
                "device_id": device.device_id,
                "last_heartbeat": device.last_heartbeat,
            }
            for device in offline_devices
        ],
    }
