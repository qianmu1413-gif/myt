from pydantic import BaseModel, ConfigDict, Field
from typing import Literal, Optional
from datetime import datetime
from app.models.device import DeviceStatus


class DeviceBase(BaseModel):
    device_id: str = Field(..., description="魔云腾设备ID")
    device_name: str = Field(..., description="设备名称")
    ip_address: Optional[str] = Field(None, description="IP地址")
    port: Optional[int] = Field(None, description="端口")
    api_version: Literal["v2", "v3"] = Field("v2", description="魔云腾API版本")
    v3_bridged_mode: bool = Field(False, description="v3是否为桥接模式")
    group_name: Optional[str] = Field(None, description="分组名称")
    proxy_ip: Optional[str] = Field(None, description="代理IP")
    proxy_region: Optional[str] = Field(None, description="代理地区")
    sim_phone: Optional[str] = Field(None, description="接码手机号")
    current_task_name: Optional[str] = Field(None, description="当前任务名称")
    current_task_status: Optional[str] = Field(None, description="当前任务状态")
    remark: Optional[str] = Field(None, description="备注")
    tags: list[str] = Field(default_factory=list, description="标签")


class DeviceCreate(DeviceBase):
    """创建设备"""
    ip_address: str = Field(..., description="IP地址")
    port: int = Field(..., description="端口")


class DeviceUpdate(BaseModel):
    """更新设备"""
    device_name: Optional[str] = None
    ip_address: Optional[str] = None
    port: Optional[int] = None
    api_version: Optional[Literal["v2", "v3"]] = None
    v3_bridged_mode: Optional[bool] = None
    group_name: Optional[str] = None
    status: Optional[DeviceStatus] = None
    proxy_ip: Optional[str] = None
    proxy_region: Optional[str] = None
    sim_phone: Optional[str] = None
    current_task_name: Optional[str] = None
    current_task_status: Optional[str] = None
    remark: Optional[str] = None
    tags: Optional[list[str]] = None
    current_account_id: Optional[int] = None


class DeviceResponse(DeviceBase):
    """设备响应"""
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: DeviceStatus
    current_account_id: Optional[int]
    current_account_name: Optional[str] = None
    current_account_uid: Optional[str] = None
    current_account_phone: Optional[str] = None
    last_heartbeat: datetime
    created_at: datetime
    updated_at: datetime

class DeviceListResponse(BaseModel):
    """设备列表响应"""
    total: int
    devices: list[DeviceResponse]


class DeviceStatistics(BaseModel):
    """设备统计"""
    total: int
    online: int
    offline: int
    busy: int
    error: int
    online_rate: float
