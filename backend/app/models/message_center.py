from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from app.database import Base


class XHSConversation(Base):
    __tablename__ = "xhs_conversations"
    __table_args__ = (
        UniqueConstraint("device_id", "conversation_key", name="uq_xhs_conversations_device_key"),
    )

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=False, index=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=True, index=True)
    source = Column(String(32), default="database", index=True)
    conversation_key = Column(String(255), nullable=False)
    owner_user_id = Column(String(120), index=True)
    owner_name = Column(String(200))
    owner_avatar_url = Column(String(1000))
    owner_avatar_local_path = Column(String(1000))
    peer_user_id = Column(String(120), index=True)
    peer_name = Column(String(200), index=True)
    peer_avatar_url = Column(String(1000))
    peer_avatar_local_path = Column(String(1000))
    title = Column(String(255), index=True)
    unread_count = Column(Integer, default=0)
    last_message_text = Column(Text)
    last_message_at = Column(DateTime(timezone=True), index=True)
    last_synced_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    metadata_json = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class XHSMessage(Base):
    __tablename__ = "xhs_messages"
    __table_args__ = (
        UniqueConstraint(
            "device_id",
            "conversation_key",
            "message_key",
            name="uq_xhs_messages_device_conversation_message",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    conversation_id = Column(Integer, ForeignKey("xhs_conversations.id"), nullable=True, index=True)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=False, index=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=True, index=True)
    source = Column(String(32), default="database", index=True)
    conversation_key = Column(String(255), nullable=False, index=True)
    message_key = Column(String(255), nullable=False)
    sender_user_id = Column(String(120), index=True)
    sender_name = Column(String(200))
    sender_avatar_url = Column(String(1000))
    sender_avatar_local_path = Column(String(1000))
    is_incoming = Column(Boolean, default=True, index=True)
    message_type = Column(String(50), default="text")
    content_text = Column(Text)
    sent_at = Column(DateTime(timezone=True), index=True)
    metadata_json = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class XHSMessageSyncRun(Base):
    __tablename__ = "xhs_message_sync_runs"

    id = Column(Integer, primary_key=True, index=True)
    device_id = Column(Integer, ForeignKey("devices.id"), nullable=True, index=True)
    mode = Column(String(32), nullable=False, index=True)
    status = Column(String(20), default="running", index=True)
    summary = Column(String(500))
    stats_json = Column(JSON)
    started_at = Column(DateTime(timezone=True), server_default=func.now(), index=True)
    finished_at = Column(DateTime(timezone=True), nullable=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
