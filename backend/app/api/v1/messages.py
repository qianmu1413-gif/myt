from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.message_center import (
    MessageCenterOverviewResponse,
    MessageConversationListResponse,
    MessageListResponse,
    MessageSyncRequest,
    MessageSyncResponse,
)
from app.services.xhs_account_profile_sync import XHSAccountProfileSyncService
from app.services.xhs_message_center import XHSMessageCenterService

router = APIRouter()


@router.get("/overview", response_model=MessageCenterOverviewResponse)
async def get_message_center_overview(
    conversation_limit: int = Query(100, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    await XHSAccountProfileSyncService.schedule_auto_discovery()
    return await XHSMessageCenterService.get_overview(db, conversation_limit=conversation_limit)


@router.get("/conversations", response_model=MessageConversationListResponse)
async def list_message_conversations(
    device_id: Optional[int] = None,
    unread_only: bool = False,
    limit: int = Query(200, ge=1, le=500),
    db: AsyncSession = Depends(get_db),
):
    conversations = await XHSMessageCenterService.list_conversations(
        db,
        device_id=device_id,
        unread_only=unread_only,
        limit=limit,
    )
    return {"total": len(conversations), "conversations": conversations}


@router.get("/conversations/{conversation_id}/messages", response_model=MessageListResponse)
async def get_conversation_messages(
    conversation_id: int,
    limit: int = Query(200, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
):
    conversation, messages = await XHSMessageCenterService.get_conversation_messages(db, conversation_id, limit=limit)
    if conversation is None:
        raise HTTPException(status_code=404, detail=f"会话 {conversation_id} 不存在")
    return {
        "total": len(messages),
        "conversation": conversation,
        "messages": messages,
    }


@router.post("/sync", response_model=MessageSyncResponse)
async def trigger_message_sync(request: MessageSyncRequest):
    return await XHSMessageCenterService.run_sync(device_id=request.device_id, mode=request.mode)


@router.post("/sync/all", response_model=MessageSyncResponse)
async def trigger_full_message_sync(request: Optional[MessageSyncRequest] = None):
    return await XHSMessageCenterService.run_sync(
        device_id=request.device_id if request else None,
        mode="full",
    )


@router.post("/sync/notifications", response_model=MessageSyncResponse)
async def trigger_notification_message_sync(request: Optional[MessageSyncRequest] = None):
    return await XHSMessageCenterService.run_sync(
        device_id=request.device_id if request else None,
        mode="notifications",
    )
