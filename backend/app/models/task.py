from sqlalchemy import Column, Integer, String, DateTime, Enum as SQLEnum, JSON, Text
from sqlalchemy.sql import func
from app.database import Base
import enum


class TaskType(str, enum.Enum):
    REGISTER = "register"
    POST = "post"
    LIKE = "like"
    COMMENT = "comment"
    FOLLOW = "follow"


class TaskStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


class Task(Base):
    __tablename__ = "tasks"

    id = Column(Integer, primary_key=True, index=True)
    task_type = Column(SQLEnum(TaskType), nullable=False, index=True)
    task_name = Column(String(200), nullable=False)
    status = Column(SQLEnum(TaskStatus), default=TaskStatus.PENDING, index=True)
    priority = Column(Integer, default=0)
    device_ids = Column(JSON)
    account_ids = Column(JSON)
    config = Column(JSON)
    schedule_time = Column(DateTime(timezone=True))
    start_time = Column(DateTime(timezone=True))
    end_time = Column(DateTime(timezone=True))
    result = Column(JSON)
    created_by = Column(String(100))
    created_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
