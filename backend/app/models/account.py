from sqlalchemy import Boolean, Column, Integer, String, DateTime, Enum as SQLEnum, ForeignKey, JSON
from sqlalchemy.sql import func
from app.database import Base
import enum


class AccountStatus(str, enum.Enum):
    ACTIVE = "active"
    BANNED = "banned"
    PENDING = "pending"


class Account(Base):
    __tablename__ = "accounts"

    id = Column(Integer, primary_key=True, index=True)
    phone = Column(String(20), unique=True, nullable=False, index=True)
    password = Column(String(255), nullable=False)
    nickname = Column(String(100))
    display_name = Column(String(100))
    xhs_user_id = Column(String(100), index=True)
    avatar_url = Column(String(1000))
    avatar_local_path = Column(String(500))
    profile_synced_at = Column(DateTime(timezone=True))
    account_state = Column(String(32), default="active", index=True)
    is_auto_created = Column(Boolean, default=False)
    status = Column(SQLEnum(AccountStatus), default=AccountStatus.PENDING)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=True)
    register_date = Column(DateTime(timezone=True))
    last_login = Column(DateTime(timezone=True))
    last_active_at = Column(DateTime(timezone=True))
    last_message_at = Column(DateTime(timezone=True), index=True)
    unread_message_count = Column(Integer, default=0)
    last_runtime_slot_id = Column(Integer, ForeignKey("slots.id"), nullable=True, index=True)
    last_runtime_cloud_id = Column(Integer, ForeignKey("cloud_instances.id"), nullable=True, index=True)
    data_freshness = Column(String(16), default="offline", index=True)
    profile_source = Column(String(32))
    last_profile_source_at = Column(DateTime(timezone=True))
    followers_count = Column(Integer, default=0)
    notes_count = Column(Integer, default=0)
    sms_phone = Column(String(20))
    current_ip = Column(String(50))
    proxy_region = Column(String(100))
    risk_level = Column(String(20), default="low")
    remark = Column(String(500))
    tags = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
