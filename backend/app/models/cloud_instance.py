from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, UniqueConstraint
from sqlalchemy.sql import func

from app.database import Base


class CloudInstance(Base):
    __tablename__ = "cloud_instances"
    __table_args__ = (
        UniqueConstraint("cloud_provider_id", name="uq_cloud_instances_provider_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    slot_id = Column(Integer, ForeignKey("slots.id"), nullable=False, index=True)
    local_device_id = Column(Integer, ForeignKey("devices.id"), nullable=True, index=True)
    cloud_provider_id = Column(String(128), nullable=False, index=True)
    cloud_name = Column(String(255), nullable=False, index=True)
    api_version = Column(String(16), default="v3", index=True)
    api_port = Column(Integer, nullable=True, index=True)
    adb_port = Column(Integer, nullable=True)
    runtime_ip = Column(String(64), nullable=True)
    host_ip = Column(String(64), nullable=False, index=True)
    status = Column(String(32), nullable=True, index=True)
    is_running = Column(Boolean, default=False, index=True)
    model_name = Column(String(128))
    image_name = Column(String(255))
    created_at_provider = Column(DateTime(timezone=True), nullable=True)
    started_at_provider = Column(DateTime(timezone=True), nullable=True)
    finished_at_provider = Column(DateTime(timezone=True), nullable=True)
    last_seen_at = Column(DateTime(timezone=True), nullable=True, index=True)
    metadata_json = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
