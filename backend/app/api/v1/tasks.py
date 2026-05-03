from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.operations_center import OperationsCenterService

router = APIRouter()


@router.get("/")
async def list_tasks(
    status: Optional[str] = None,
    category: Optional[str] = None,
    limit: int = Query(default=200, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    """获取统一任务列表。"""
    data = await OperationsCenterService.list_tasks(
        db,
        status=status,
        category=category,
        limit=limit,
    )
    return {"success": True, "data": data}


@router.get("/{task_key}")
async def get_task_detail(
    task_key: str,
    db: AsyncSession = Depends(get_db),
):
    """获取任务详情。"""
    task = await OperationsCenterService.get_task_detail(db, task_key)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")

    return {"success": True, "data": task}
