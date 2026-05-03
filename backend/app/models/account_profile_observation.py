from sqlalchemy import Column, DateTime, ForeignKey, Integer, JSON, String
from sqlalchemy.sql import func

from app.database import Base


class AccountProfileObservation(Base):
    __tablename__ = "account_profile_observations"

    id = Column(Integer, primary_key=True, index=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False, index=True)
    source = Column(String(32), default="profile_sync", index=True)
    observed_name = Column(String(100))
    observed_display_name = Column(String(100))
    observed_nickname = Column(String(100))
    observed_xhs_user_id = Column(String(100), index=True)
    observed_ip = Column(String(50), index=True)
    proxy_region = Column(String(100))
    avatar_url = Column(String(1000))
    avatar_local_path = Column(String(500))
    slot_id = Column(Integer, ForeignKey("slots.id"), nullable=True, index=True)
    cloud_instance_id = Column(Integer, ForeignKey("cloud_instances.id"), nullable=True, index=True)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=True, index=True)
    observed_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    payload_json = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
