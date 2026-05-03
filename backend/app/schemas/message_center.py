from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, Field


class MessageSyncRunResponse(BaseModel):
    id: int
    device_id: Optional[int] = None
    mode: str
    status: str
    summary: Optional[str] = None
    stats_json: dict[str, Any] = Field(default_factory=dict)
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None


class MessageConversationResponse(BaseModel):
    id: int
    device_id: int
    account_id: Optional[int] = None
    source: str
    conversation_key: str
    owner_user_id: Optional[str] = None
    owner_name: Optional[str] = None
    owner_avatar_url: Optional[str] = None
    owner_avatar_local_path: Optional[str] = None
    peer_user_id: Optional[str] = None
    peer_name: Optional[str] = None
    peer_avatar_url: Optional[str] = None
    peer_avatar_local_path: Optional[str] = None
    title: Optional[str] = None
    unread_count: int = 0
    last_message_text: Optional[str] = None
    last_message_at: Optional[datetime] = None
    last_synced_at: Optional[datetime] = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    device_name: Optional[str] = None
    device_status: Optional[str] = None
    device_ip_address: Optional[str] = None


class MessageItemResponse(BaseModel):
    id: int
    conversation_id: Optional[int] = None
    device_id: int
    account_id: Optional[int] = None
    source: str
    conversation_key: str
    message_key: str
    sender_user_id: Optional[str] = None
    sender_name: Optional[str] = None
    sender_avatar_url: Optional[str] = None
    sender_avatar_local_path: Optional[str] = None
    is_incoming: bool = True
    message_type: str = "text"
    content_text: Optional[str] = None
    sent_at: Optional[datetime] = None
    metadata_json: dict[str, Any] = Field(default_factory=dict)


class MessageDeviceSummary(BaseModel):
    id: int
    device_name: str
    status: str
    ip_address: Optional[str] = None
    port: Optional[int] = None
    api_version: Optional[str] = None
    current_account_id: Optional[int] = None
    current_account_name: Optional[str] = None
    current_account_uid: Optional[str] = None
    current_account_avatar_url: Optional[str] = None
    current_account_avatar_local_path: Optional[str] = None
    profile_name: Optional[str] = None
    profile_user_id: Optional[str] = None
    profile_avatar_url: Optional[str] = None
    profile_avatar_local_path: Optional[str] = None


class MessageCenterSummary(BaseModel):
    total_conversations: int = 0
    total_messages: int = 0
    unread_conversations: int = 0
    unread_messages: int = 0
    real_conversations: int = 0
    real_messages: int = 0
    notification_conversations: int = 0
    notification_messages: int = 0
    hidden_conversations: int = 0
    synced_devices: int = 0
    online_devices: int = 0
    latest_message_at: Optional[datetime] = None


class MessageCenterOverviewResponse(BaseModel):
    summary: MessageCenterSummary
    latest_sync: Optional[MessageSyncRunResponse] = None
    conversations: list[MessageConversationResponse] = Field(default_factory=list)
    devices: list[MessageDeviceSummary] = Field(default_factory=list)


class MessageConversationListResponse(BaseModel):
    total: int
    conversations: list[MessageConversationResponse] = Field(default_factory=list)


class MessageListResponse(BaseModel):
    total: int
    conversation: Optional[MessageConversationResponse] = None
    messages: list[MessageItemResponse] = Field(default_factory=list)


class MessageSyncRequest(BaseModel):
    device_id: Optional[int] = None
    mode: str = Field("full", pattern="^(full|notifications)$")


class MessageSyncResponse(BaseModel):
    success: bool
    message: str
    run: Optional[MessageSyncRunResponse] = None
    results: list[dict[str, Any]] = Field(default_factory=list)
