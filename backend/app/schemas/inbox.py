from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.schemas.message_center import MessageConversationResponse, MessageItemResponse, MessageSyncRunResponse


class InboxRuntimeSummary(BaseModel):
    slot_id: Optional[int] = None
    slot_name: Optional[str] = None
    cloud_instance_id: Optional[int] = None
    cloud_name: Optional[str] = None
    device_id: Optional[int] = None
    device_name: Optional[str] = None
    device_ip: Optional[str] = None
    device_port: Optional[int] = None
    is_running: bool = False
    is_account_online: bool = False
    runtime_scope: str = "offline"


class InboxSeatResponse(BaseModel):
    account_id: int
    linked_account_ids: list[int] = Field(default_factory=list)
    seat_key: str
    seat_type: str = "offline_snapshot"
    seat_scope_label: str
    queue_priority: int = 0
    action_required: bool = False
    account_name: str
    display_name: Optional[str] = None
    nickname: Optional[str] = None
    xhs_user_id: Optional[str] = None
    avatar_url: Optional[str] = None
    avatar_local_path: Optional[str] = None
    account_state: str = "active"
    data_freshness: str = "offline"
    is_online: bool = False
    online_reason: Optional[str] = None
    profile_source: Optional[str] = None
    last_profile_source_at: Optional[datetime] = None
    latest_real_message_at: Optional[datetime] = None
    latest_activity_at: Optional[datetime] = None
    latest_preview: Optional[str] = None
    latest_real_preview: Optional[str] = None
    real_conversation_count: int = 0
    notification_conversation_count: int = 0
    unread_real_count: int = 0
    unread_notification_count: int = 0
    running_badge: Optional[str] = None
    runtime: InboxRuntimeSummary
    tags: list[str] = Field(default_factory=list)
    risk_level: Optional[str] = None
    remark: Optional[str] = None


class InboxSummary(BaseModel):
    total_seats: int = 0
    running_seats: int = 0
    offline_snapshot_seats: int = 0
    actionable_seats: int = 0
    archived_only_seats: int = 0
    real_conversations: int = 0
    notification_archives: int = 0
    total_unread_real: int = 0
    total_unread_notifications: int = 0
    running_slots: int = 0
    running_clouds: int = 0
    active_devices: int = 0
    profile_ready_accounts: int = 0
    latest_activity_at: Optional[datetime] = None


class InboxWorkbenchResponse(BaseModel):
    summary: InboxSummary
    latest_sync: Optional[MessageSyncRunResponse] = None
    auto_sync: dict[str, list[int]] = Field(default_factory=dict)
    seats: list[InboxSeatResponse] = Field(default_factory=list)


class InboxSeatDetailResponse(BaseModel):
    seat: InboxSeatResponse
    queue_counts: dict[str, int] = Field(default_factory=dict)
    conversations: list[MessageConversationResponse] = Field(default_factory=list)


class InboxConversationMessagesResponse(BaseModel):
    seat: Optional[InboxSeatResponse] = None
    conversation: Optional[MessageConversationResponse] = None
    messages: list[MessageItemResponse] = Field(default_factory=list)


class InboxConversationReadResponse(BaseModel):
    success: bool = True
    changed: bool = False
    previous_unread_count: int = 0
    seat: Optional[InboxSeatResponse] = None
    conversation: Optional[MessageConversationResponse] = None
