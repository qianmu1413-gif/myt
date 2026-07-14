from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.inbox import (
    InboxConversationReadResponse,
    InboxConversationMessagesResponse,
    InboxSeatDetailResponse,
    InboxWorkbenchResponse,
)
from app.services.inbox_workbench_service import InboxWorkbenchService

router = APIRouter()


@router.get("/workbench", response_model=InboxWorkbenchResponse)
async def get_inbox_workbench(
    include_offline: bool = True,
    include_notification_seats: bool = True,
    search: Optional[str] = Query(None, max_length=100),
    db: AsyncSession = Depends(get_db),
):
    return await InboxWorkbenchService.get_workbench(
        db,
        include_offline=include_offline,
        include_notification_seats=include_notification_seats,
        search=search,
    )


@router.get("/accounts/{account_id}", response_model=InboxSeatDetailResponse)
async def get_inbox_seat_detail(
    account_id: int,
    source_mode: str = Query("database", pattern="^(database|notification|all)$"),
    queue: str = Query("all", pattern="^(all|pending_reply|overdue|today|follow_up|archive)$"),
    include_offline: bool = True,
    db: AsyncSession = Depends(get_db),
):
    detail = await InboxWorkbenchService.get_seat_detail(
        db,
        account_id,
        source_mode=source_mode,
        queue=queue,
        include_offline=include_offline,
        include_notification_seats=True,
    )
    if not detail:
        raise HTTPException(status_code=404, detail=f"账号席位 {account_id} 不存在")
    return detail


@router.get("/conversations/{conversation_id}/messages", response_model=InboxConversationMessagesResponse)
async def get_inbox_conversation_messages(
    conversation_id: int,
    limit: int = Query(300, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
):
    payload = await InboxWorkbenchService.get_conversation_messages(db, conversation_id, limit=limit)
    if not payload:
        raise HTTPException(status_code=404, detail=f"会话 {conversation_id} 不存在")
    return payload


@router.post("/conversations/{conversation_id}/mark-read", response_model=InboxConversationReadResponse)
async def mark_inbox_conversation_read(
    conversation_id: int,
    db: AsyncSession = Depends(get_db),
):
    payload = await InboxWorkbenchService.mark_conversation_read(db, conversation_id)
    if not payload:
        raise HTTPException(status_code=404, detail=f"会话 {conversation_id} 不存在")
    return payload
