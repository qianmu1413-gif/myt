from sqlalchemy import Boolean, Column, Integer, String, DateTime, Enum as SQLEnum, ForeignKey, JSON
from sqlalchemy.sql import func
from app.database import Base
import enum


class DeviceStatus(str, enum.Enum):
    ONLINE = "online"
    OFFLINE = "offline"
    BUSY = "busy"
    ERROR = "error"


class Device(Base):
    __tablename__ = "devices"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(String(100), unique=True, nullable=False, index=True)
    device_name = Column(String(200), nullable=False)
    status = Column(SQLEnum(DeviceStatus), default=DeviceStatus.OFFLINE)
    ip_address = Column(String(50))
    port = Column(Integer)
    api_version = Column(String(10), default="v2")  # v2 或 v3
    v3_bridged_mode = Column(Boolean, default=False)  # v3桥接模式
    group_name = Column(String(100), index=True)
    current_account_id = Column(Integer, ForeignKey("accounts.id"), nullable=True)
    proxy_ip = Column(String(50))
    proxy_region = Column(String(100))
    sim_phone = Column(String(20))
    current_task_name = Column(String(200))
    current_task_status = Column(String(20))
    remark = Column(String(500))
    tags = Column(JSON)
    last_heartbeat = Column(DateTime(timezone=True), server_default=func.now())
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
