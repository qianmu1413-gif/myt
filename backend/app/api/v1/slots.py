from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.runtime_topology import RuntimeTopologySyncResponse, SlotListResponse, SlotResponse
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
