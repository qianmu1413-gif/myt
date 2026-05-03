from sqlalchemy import Boolean, Column, DateTime, Integer, JSON, String, UniqueConstraint
from sqlalchemy.sql import func

from app.database import Base


class Slot(Base):
    __tablename__ = "slots"
    __table_args__ = (
        UniqueConstraint("host_ip", "index_num", name="uq_slots_host_index"),
    )

    id = Column(Integer, primary_key=True, index=True)
    slot_code = Column(String(64), unique=True, nullable=False, index=True)
    slot_name = Column(String(100), nullable=False)
    host_ip = Column(String(64), nullable=False, index=True)
    index_num = Column(Integer, nullable=False, index=True)
    enabled = Column(Boolean, default=True)
    active_cloud_instance_id = Column(Integer, nullable=True, index=True)
    last_runtime_seen_at = Column(DateTime(timezone=True), nullable=True, index=True)
    last_sync_status = Column(String(32), nullable=True, index=True)
    metadata_json = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
