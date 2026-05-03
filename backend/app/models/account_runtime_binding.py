from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String
from sqlalchemy.sql import func

from app.database import Base


class AccountRuntimeBinding(Base):
    __tablename__ = "account_runtime_bindings"

    id = Column(Integer, primary_key=True, index=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False, index=True)
    slot_id = Column(Integer, ForeignKey("slots.id"), nullable=False, index=True)
    cloud_instance_id = Column(Integer, ForeignKey("cloud_instances.id"), nullable=True, index=True)
    bind_reason = Column(String(32), default="sync_detected", index=True)
    is_current = Column(Boolean, default=True, index=True)
    confidence = Column(Integer, default=80)
    started_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    ended_at = Column(DateTime(timezone=True), nullable=True, index=True)
    metadata_json = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
