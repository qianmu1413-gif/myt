from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.operations_center import OperationsCenterService

router = APIRouter()


@router.get("/overview")
async def get_overview(db: AsyncSession = Depends(get_db)):
    """获取首页和统计页概览数据。"""
    data = await OperationsCenterService.build_overview(db)
    return {"success": True, "data": data}
