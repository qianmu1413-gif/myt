from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.slot_config_service import (
    create_device_slot_config,
    discover_unconfigured_device_slots,
    flatten_config_bindings,
    load_slot_configs,
    preview_new_device_config,
    update_slot_binding,
    validate_slot_bindings,
)

router = APIRouter()


class NewDeviceSlotConfigRequest(BaseModel):
    host_ip: str = ""
    host_api_url: Optional[str] = None
    start_slot: int = Field(default=0, ge=0)
    end_slot: int = Field(default=0, ge=0)
    local_indexes: list[int] = Field(default_factory=list)
    device_names: list[str] = Field(default_factory=list)
    order_ids: list[int] = Field(default_factory=list)
    slot_bindings: list[dict[str, Any]] = Field(default_factory=list)
    api_version: str = "v3"
    ensure_running: bool = True


class SlotBindingUpdateRequest(BaseModel):
    local_index: Optional[int] = None
    name: Optional[str] = None
    device_name: Optional[str] = None
    device_ip: Optional[str] = None
    host_ip: Optional[str] = None
    host_api_url: Optional[str] = None
    api_port: Optional[int] = None
    adb_port: Optional[int] = None
    order_id: Optional[int] = None
    api_version: Optional[str] = None
    ensure_running: Optional[bool] = None
    enabled: Optional[bool] = None
    disabled: Optional[bool] = None
    disabled_reason: Optional[str] = None


@router.get("")
@router.get("/")
async def list_slot_configs():
    slots = flatten_config_bindings()
    return {
        "success": True,
        "data": {
            "configs": load_slot_configs(),
            "slots": slots,
            "validation": validate_slot_bindings(slots),
        },
    }


@router.post("/validate")
async def validate_slot_config_payload(payload: Optional[Dict[str, Any]] = None):
    bindings = (payload or {}).get("slot_bindings")
    if bindings is None:
        bindings = flatten_config_bindings()
    if not isinstance(bindings, list):
        raise HTTPException(status_code=400, detail="slot_bindings 必须是数组")
    return {
        "success": True,
        "data": validate_slot_bindings(bindings),
    }


@router.get("/discover")
async def discover_slot_configs(hosts: Optional[str] = None):
    extra_hosts = [item.strip() for item in str(hosts or "").replace("，", ",").split(",") if item.strip()]
    return {
        "success": True,
        "data": discover_unconfigured_device_slots(extra_hosts=extra_hosts),
    }


@router.post("/device/preview")
async def preview_device_slot_config(payload: NewDeviceSlotConfigRequest):
    try:
        preview = preview_new_device_config(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "success": True,
        "data": preview,
    }


@router.post("/device")
async def create_device_slot_config_endpoint(payload: NewDeviceSlotConfigRequest):
    try:
        result = create_device_slot_config(payload.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "success": True,
        "data": result,
    }


@router.put("/slots/{slot}")
async def update_slot_config_endpoint(slot: int, payload: SlotBindingUpdateRequest):
    patch = payload.model_dump(exclude_unset=True)
    try:
        result = update_slot_binding(slot, patch)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {
        "success": True,
        "data": result,
    }
