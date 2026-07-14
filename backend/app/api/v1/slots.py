from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.runtime_topology import RuntimeTopologySyncResponse, SlotListResponse, SlotResponse
from app.services.register_slot_binding_service import collect_register_slot_bindings, sync_extra_runtime_slots
from app.services.slot_runtime_service import SlotRuntimeService

router = APIRouter()


@router.post("/sync", response_model=RuntimeTopologySyncResponse)
async def sync_slots_runtime_topology(db: AsyncSession = Depends(get_db)):
    return await SlotRuntimeService.sync_runtime_topology(db)


@router.get("", response_model=SlotListResponse)
@router.get("/", response_model=SlotListResponse)
async def list_slots(
    sync_before: bool = False,
    db: AsyncSession = Depends(get_db),
):
    slots = await SlotRuntimeService.list_slots(db, sync_before=sync_before)
    register_slot_bindings = collect_register_slot_bindings()
    existing_keys = {
        (
            str(slot.get("host_ip") or "").strip(),
            int(slot.get("local_index") or slot.get("index_num") or 0),
        )
        for slot in slots
        if isinstance(slot, dict)
    }
    for slot in sync_extra_runtime_slots(register_slot_bindings):
        key = (
            str(slot.get("host_ip") or "").strip(),
            int(slot.get("local_index") or slot.get("index_num") or 0),
        )
        if key in existing_keys:
            continue
        slots.append(slot)
        existing_keys.add(key)
    return {"total": len(slots), "slots": slots}


@router.get("/{slot_id}", response_model=SlotResponse)
async def get_slot_detail(
    slot_id: int,
    sync_before: bool = False,
    db: AsyncSession = Depends(get_db),
):
    slot = await SlotRuntimeService.get_slot_detail(db, slot_id, sync_before=sync_before)
    if slot is None:
        raise HTTPException(status_code=404, detail=f"坑位 {slot_id} 不存在")
    return slot
