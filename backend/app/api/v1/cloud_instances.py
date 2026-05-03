from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.runtime_topology import CloudInstanceListResponse
from app.services.slot_runtime_service import SlotRuntimeService

router = APIRouter()


@router.get("", response_model=CloudInstanceListResponse)
@router.get("/", response_model=CloudInstanceListResponse)
async def list_cloud_instances(
    slot_id: Optional[int] = None,
    running_only: bool = False,
    sync_before: bool = False,
    db: AsyncSession = Depends(get_db),
):
    items = await SlotRuntimeService.list_cloud_instances(
        db,
        slot_id=slot_id,
        running_only=running_only,
        sync_before=sync_before,
    )
    return {"total": len(items), "cloud_instances": items}


@router.post("/{cloud_instance_id}/lifecycle/{action}")
async def operate_cloud_instance_lifecycle(
    cloud_instance_id: int,
    action: str,
    db: AsyncSession = Depends(get_db),
):
    try:
        result = await SlotRuntimeService.perform_cloud_instance_lifecycle_action(
            db,
            cloud_instance_id=cloud_instance_id,
            action=action,
        )
    except ValueError as exc:
        detail = str(exc)
        status_code = status.HTTP_404_NOT_FOUND if "不存在" in detail else status.HTTP_400_BAD_REQUEST
        raise HTTPException(status_code=status_code, detail=detail) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc

    return {
        "success": True,
        "message": f"云机 {result['cloud_name']} {result['action']} 完成",
        "data": result,
    }
