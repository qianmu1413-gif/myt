from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class RuntimeAccountSummary(BaseModel):
    id: int
    display_name: Optional[str] = None
    nickname: Optional[str] = None
    xhs_user_id: Optional[str] = None
    avatar_url: Optional[str] = None
    avatar_local_path: Optional[str] = None


class RuntimeDeviceSummary(BaseModel):
    id: int
    device_name: str
    status: Optional[str] = None
    ip_address: Optional[str] = None
    proxy_ip: Optional[str] = None
    proxy_region: Optional[str] = None
    port: Optional[int] = None
    current_task_name: Optional[str] = None
    current_task_status: Optional[str] = None


class ActiveCloudSummary(BaseModel):
    id: int
    cloud_name: str
    api_port: Optional[int] = None
    adb_port: Optional[int] = None
    runtime_ip: Optional[str] = None
    status: Optional[str] = None
    is_running: bool = False
    local_device_id: Optional[int] = None


class SlotResponse(BaseModel):
    id: int
    slot_code: str
    slot_name: str
    host_ip: str
    index_num: int
    local_index: Optional[int] = None
    target_index: Optional[int] = None
    enabled: bool = True
    last_runtime_seen_at: Optional[datetime] = None
    last_sync_status: Optional[str] = None
    active_cloud_instance_id: Optional[int] = None
    active_cloud: Optional[ActiveCloudSummary] = None
    current_account: Optional[RuntimeAccountSummary] = None
    active_device: Optional[RuntimeDeviceSummary] = None
    binding: Optional[dict[str, Any]] = None
    runtime_reachable: Optional[bool] = None
    host_api_error: Optional[str] = None
    cloud_instances: Optional[list[dict[str, Any]]] = None


class SlotListResponse(BaseModel):
    total: int
    slots: list[SlotResponse]


class CloudInstanceResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    id: int
    slot_id: int
    slot_name: Optional[str] = None
    cloud_provider_id: str
    cloud_name: str
    api_version: Optional[str] = None
    api_port: Optional[int] = None
    adb_port: Optional[int] = None
    runtime_ip: Optional[str] = None
    host_ip: Optional[str] = None
    status: Optional[str] = None
    is_running: bool = False
    model_name: Optional[str] = None
    image_name: Optional[str] = None
    created_at_provider: Optional[datetime] = None
    started_at_provider: Optional[datetime] = None
    finished_at_provider: Optional[datetime] = None
    last_seen_at: Optional[datetime] = None
    local_device: Optional[RuntimeDeviceSummary] = None
    current_account: Optional[RuntimeAccountSummary] = None
    xhs_profile_sync: Optional[dict[str, Any]] = None


class CloudInstanceListResponse(BaseModel):
    total: int
    cloud_instances: list[CloudInstanceResponse]


class RuntimeTopologySyncResponse(BaseModel):
    success: bool
    message: str
    slot_count: int = Field(default=0)
    running_slot_count: int = Field(default=0)
    created_slot_count: int = Field(default=0)
    created_cloud_instance_count: int = Field(default=0)
    updated_cloud_instance_count: int = Field(default=0)
    normalized_cloud_instance_count: int = Field(default=0)
    merged_slot_count: int = Field(default=0)
    deleted_cloud_instance_count: int = Field(default=0)
    synced_host_count: int = Field(default=0)
    failed_host_count: int = Field(default=0)
    host_errors: dict[str, str] = Field(default_factory=dict)
