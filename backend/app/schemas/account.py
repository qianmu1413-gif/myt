from pydantic import BaseModel, ConfigDict, Field
from typing import Optional
from datetime import datetime
from app.models.account import AccountStatus


class AccountBase(BaseModel):
    phone: str = Field(..., description="手机号")
    password: str = Field(..., description="密码")
    nickname: Optional[str] = Field(None, description="昵称")
    display_name: Optional[str] = Field(None, description="展示昵称")
    xhs_user_id: Optional[str] = Field(None, description="小红书号或UID")
    sms_phone: Optional[str] = Field(None, description="接码手机号")
    current_ip: Optional[str] = Field(None, description="当前IP")
    proxy_region: Optional[str] = Field(None, description="代理地区")
    risk_level: Optional[str] = Field("low", description="风险等级")
    remark: Optional[str] = Field(None, description="备注")
    tags: list[str] = Field(default_factory=list, description="标签")


class AccountCreate(AccountBase):
    """创建账号"""
    device_id: Optional[int] = Field(None, description="绑定设备ID")


class AccountUpdate(BaseModel):
    """更新账号"""
    password: Optional[str] = None
    nickname: Optional[str] = None
    display_name: Optional[str] = None
    xhs_user_id: Optional[str] = None
    avatar_url: Optional[str] = None
    avatar_local_path: Optional[str] = None
    profile_synced_at: Optional[datetime] = None
    account_state: Optional[str] = None
    is_auto_created: Optional[bool] = None
    status: Optional[AccountStatus] = None
    device_id: Optional[int] = None
    last_message_at: Optional[datetime] = None
    unread_message_count: Optional[int] = None
    last_runtime_slot_id: Optional[int] = None
    last_runtime_cloud_id: Optional[int] = None
    data_freshness: Optional[str] = None
    profile_source: Optional[str] = None
    last_profile_source_at: Optional[datetime] = None
    followers_count: Optional[int] = None
    notes_count: Optional[int] = None
    sms_phone: Optional[str] = None
    current_ip: Optional[str] = None
    proxy_region: Optional[str] = None
    risk_level: Optional[str] = None
    remark: Optional[str] = None
    tags: Optional[list[str]] = None


class AccountResponse(BaseModel):
    """账号响应"""
    model_config = ConfigDict(from_attributes=True)

    id: int
    phone: str
    nickname: Optional[str]
    display_name: Optional[str]
    xhs_user_id: Optional[str]
    avatar_url: Optional[str]
    avatar_local_path: Optional[str]
    profile_synced_at: Optional[datetime]
    account_state: Optional[str] = None
    is_auto_created: bool = False
    status: AccountStatus
    device_id: Optional[int]
    register_date: Optional[datetime]
    last_login: Optional[datetime]
    last_active_at: Optional[datetime]
    last_message_at: Optional[datetime] = None
    unread_message_count: int = 0
    last_runtime_slot_id: Optional[int] = None
    last_runtime_cloud_id: Optional[int] = None
    data_freshness: Optional[str] = None
    profile_source: Optional[str] = None
    last_profile_source_at: Optional[datetime] = None
    followers_count: int
    notes_count: int
    sms_phone: Optional[str]
    current_ip: Optional[str]
    proxy_region: Optional[str]
    risk_level: Optional[str]
    remark: Optional[str]
    tags: list[str] = Field(default_factory=list)
    bound_device_name: Optional[str] = None
    current_slot_id: Optional[int] = None
    current_slot_name: Optional[str] = None
    current_slot_index: Optional[int] = None
    current_local_index: Optional[int] = None
    current_cloud_instance_id: Optional[int] = None
    current_cloud_name: Optional[str] = None
    current_runtime_device_id: Optional[int] = None
    runtime_binding_id: Optional[int] = None
    created_at: datetime

class AccountListResponse(BaseModel):
    """账号列表响应"""
    total: int
    accounts: list[AccountResponse]


class AccountLoginRequest(BaseModel):
    """账号登录请求"""
    phone: str
    verification_code: str


class PublishNoteRequest(BaseModel):
    """发布笔记请求"""
    title: str = Field(..., description="标题")
    content: str = Field(..., description="内容")
    images: list[str] = Field(..., description="图片路径列表")
    tags: Optional[list[str]] = Field(None, description="标签列表")


class InteractionRequest(BaseModel):
    """互动请求"""
    note_url: Optional[str] = Field(None, description="笔记URL")
    user_url: Optional[str] = Field(None, description="用户URL")
    comment: Optional[str] = Field(None, description="评论内容")


class AccountRuntimeBindingResponse(BaseModel):
    id: int
    account_id: int
    slot_id: int
    slot_name: Optional[str] = None
    cloud_instance_id: Optional[int] = None
    cloud_name: Optional[str] = None
    cloud_provider_id: Optional[str] = None
    local_device_id: Optional[int] = None
    device_name: Optional[str] = None
    device_port: Optional[int] = None
    bind_reason: Optional[str] = None
    is_current: bool = False
    confidence: int = 0
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None
    metadata_json: dict = Field(default_factory=dict)


class AccountRuntimeBindingListResponse(BaseModel):
    total: int
    bindings: list[AccountRuntimeBindingResponse]


class AccountOverviewRuntimePreview(BaseModel):
    slot_id: Optional[int] = None
    slot_name: Optional[str] = None
    slot_index: Optional[int] = None
    local_index: Optional[int] = None
    cloud_instance_id: Optional[int] = None
    cloud_name: Optional[str] = None
    device_id: Optional[int] = None
    device_name: Optional[str] = None
    device_port: Optional[int] = None
    runtime_ip: Optional[str] = None
    host_ip: Optional[str] = None
    proxy_ip: Optional[str] = None
    proxy_region: Optional[str] = None
    status: Optional[str] = None
    is_running: bool = False
    is_current: bool = False
    started_at: Optional[datetime] = None
    ended_at: Optional[datetime] = None


class AccountOverviewItem(BaseModel):
    id: int
    phone: str
    current_name: str
    nickname: Optional[str] = None
    display_name: Optional[str] = None
    xhs_user_id: Optional[str] = None
    avatar_url: Optional[str] = None
    avatar_local_path: Optional[str] = None
    status: AccountStatus
    account_state: Optional[str] = None
    data_freshness: Optional[str] = None
    tags: list[str] = Field(default_factory=list)
    remark: Optional[str] = None
    is_running: bool = False
    register_date: Optional[datetime] = None
    created_at: Optional[datetime] = None
    profile_synced_at: Optional[datetime] = None
    last_profile_source_at: Optional[datetime] = None
    last_login: Optional[datetime] = None
    last_active_at: Optional[datetime] = None
    last_message_at: Optional[datetime] = None
    unread_message_count: int = 0
    followers_count: int = 0
    notes_count: int = 0
    current_ip: Optional[str] = None
    proxy_region: Optional[str] = None
    bound_device_name: Optional[str] = None
    current_slot_id: Optional[int] = None
    current_slot_name: Optional[str] = None
    current_slot_index: Optional[int] = None
    current_local_index: Optional[int] = None
    current_cloud_instance_id: Optional[int] = None
    current_cloud_name: Optional[str] = None
    current_device_id: Optional[int] = None
    current_device_name: Optional[str] = None
    current_device_port: Optional[int] = None
    current_runtime_ip: Optional[str] = None
    current_host_ip: Optional[str] = None
    name_history: list[str] = Field(default_factory=list)
    ip_history: list[str] = Field(default_factory=list)
    runtime_history_count: int = 0
    runtime_history_preview: list[AccountOverviewRuntimePreview] = Field(default_factory=list)


class AccountOverviewSummary(BaseModel):
    total_accounts: int = 0
    running_accounts: int = 0
    offline_accounts: int = 0
    pending_accounts: int = 0
    active_accounts: int = 0
    banned_accounts: int = 0
    profile_ready_accounts: int = 0
    accounts_with_name_history: int = 0
    accounts_with_ip_history: int = 0


class AccountOverviewResponse(BaseModel):
    summary: AccountOverviewSummary
    accounts: list[AccountOverviewItem]


class AccountPublishedNoteRecoveryItem(BaseModel):
    note_id: str
    title: Optional[str] = None
    share_link: Optional[str] = None
    cover_url: Optional[str] = None
    last_seen_at: Optional[datetime] = None
    evidence_sources: list[str] = Field(default_factory=list)
    evidence_count: int = 0


class AccountPublishedNoteRecoverySummary(BaseModel):
    posted_count: int = 0
    public_count: int = 0
    private_count: int = 0
    collection_count: int = 0
    recovered_count: int = 0


class AccountPublishedNoteRecoveryResponse(BaseModel):
    account_id: int
    matched_device_id: Optional[int] = None
    matched_cache_device_id: Optional[int] = None
    source: str = 'offline_cache'
    status: str = 'cache_missing'
    is_complete: bool = False
    needs_online_fallback: bool = True
    profile_name: Optional[str] = None
    profile_user_id: Optional[str] = None
    profile_share_link: Optional[str] = None
    profile_avatar_url: Optional[str] = None
    profile_updated_at: Optional[datetime] = None
    summary: AccountPublishedNoteRecoverySummary = Field(default_factory=AccountPublishedNoteRecoverySummary)
    notes: list[AccountPublishedNoteRecoveryItem] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
