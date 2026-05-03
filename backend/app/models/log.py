from sqlalchemy import Column, Integer, String, DateTime, Enum as SQLEnum, ForeignKey, Text
from sqlalchemy.sql import func
from app.database import Base
import enum


class OperationStatus(str, enum.Enum):
    SUCCESS = "success"
    FAILED = "failed"


class OperationLog(Base):
    __tablename__ = "operation_logs"

    id = Column(Integer, primary_key=True, index=True)
    task_id = Column(Integer, ForeignKey("tasks.id"), index=True)
    device_id = Column(Integer, ForeignKey("devices.id"), index=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), index=True)
    operation_type = Column(String(50), nullable=False, index=True)
    status = Column(SQLEnum(OperationStatus), nullable=False, index=True)
    message = Column(String(500))
    error_detail = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
