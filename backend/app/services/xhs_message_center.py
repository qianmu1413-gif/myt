from __future__ import annotations

import asyncio
import html
import hashlib
import json
import re
import shlex
import sqlite3
import socket
import time
import zipfile
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import unquote_plus

import requests
from loguru import logger
from sqlalchemy import delete, func, or_, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

try:
    from PIL import Image
except Exception:  # pragma: no cover - optional dependency fallback
    Image = None

try:
    from pysqlcipher3 import dbapi2 as sqlcipher_db
except Exception:  # pragma: no cover - optional dependency fallback
    sqlcipher_db = None

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models.account import Account
from app.models.device import Device, DeviceStatus
from app.models.message_center import XHSConversation, XHSMessage, XHSMessageSyncRun
from app.services.device_manager import DeviceManager
from app.services.moyunteng_endpoint_resolver import resolve_device_host
from app.services.xhs_readonly_scan import XHSReadonlyScanResult, XHSReadonlyScanService


PROJECT_ROOT = Path(__file__).resolve().parents[3]
MESSAGE_CENTER_LOG_ROOT = PROJECT_ROOT / "run-logs" / "message-center"
MESSAGE_CENTER_CACHE_ROOT = MESSAGE_CENTER_LOG_ROOT / "cache"
MESSAGE_CENTER_REMOTE_AVATAR_ROOT = MESSAGE_CENTER_LOG_ROOT / "remote-avatars"
XHS_PACKAGE = "com.xingin.xhs"
DEVICE_API_PRECHECK_TIMEOUT_SECONDS = 2.5
MAX_PREF_FILES_PER_SYNC = 6
MAX_DATABASE_FILES_PER_SYNC = 4
MAX_MMKV_FILES_PER_SYNC = 8
CACHE_MANIFEST_VERSION = 1
MAX_EXTERNAL_TEXT_FILES_PER_SYNC = 24
MAX_EXTERNAL_TEXT_BYTES = 5_000_000
MAX_ZIP_TEXT_ENTRY_BYTES = 2_000_000
MAX_STRINGS_SCAN_BYTES = 512_000
MAX_REMOTE_AVATAR_BYTES = 2_000_000
MAX_EXTERNAL_AVATAR_DISCOVERY_DEPTH = 4
MAX_EXTERNAL_AVATAR_SCAN_LINES = 120
XHS_MESSAGE_CENTER_URI = "xhsdiscover://message/center"

DATA_ROOT_CANDIDATES = [
    "/data/data/com.xingin.xhs",
    "/data/user/0/com.xingin.xhs",
]

EXTERNAL_DATA_ROOT_CANDIDATES = [
    "/sdcard/Android/data/com.xingin.xhs",
    "/storage/emulated/0/Android/data/com.xingin.xhs",
]

DATABASE_NAME_HINTS = (
    "msgdb",
    "message",
    "chat",
    "im",
    "relation",
    "session",
    "hedwig",
)

PREF_NAME_HINTS = (
    "user",
    "account",
    "profile",
    "login",
    "session",
    "passport",
    "main",
    "xhs",
)

MMKV_NAME_HINTS = (
    "com.xingin.xhs",
    "login_user_info_kv",
    "profile",
    "home_profile",
    "change_account",
    "im_kv",
    "im_hedwig",
    "imrecentchatsmanager",
    "login",
)

EXTERNAL_TEXT_SUFFIXES = (
    ".log",
    ".txt",
    ".json",
    ".xml",
    ".map",
    ".zip",
    ".js",
    ".cfg",
    ".ini",
)

EXTERNAL_TEXT_NAME_HINTS = (
    "user",
    "account",
    "profile",
    "login",
    "session",
    "passport",
    "xhs",
    "homefeed",
    "white_screen",
    "boot_task",
    "utr",
    "stream",
    "feed",
    "fc",
    "journal",
)

AVATAR_URL_RE = re.compile(r"https?://[^\s\"'<>]+", re.IGNORECASE)
STRICT_AVATAR_URL_RE = re.compile(r"^https?://[^\s\"'<>]+$", re.IGNORECASE)
HTML_TAG_RE = re.compile(r"<[^>]+>")
JSON_KV_RE = re.compile(r'"([^\"]{1,80})"\s*:\s*"([^\"]{1,2000})"')
XML_STRING_RE = re.compile(r'<(?:string|int|long|boolean)\s+name="([^"]+)"[^>]*>(.*?)</(?:string|int|long|boolean)>', re.DOTALL)
NOTIFICATION_BLOCK_RE = re.compile(r"(?ms)^\s+NotificationRecord\(.*?(?=^\s+NotificationRecord\(|\Z)")
NOTIFICATION_EXTRA_RE = re.compile(r"android\.(title|text|bigText|subText|summaryText)=(.+)")
NOTIFICATION_DIRECT_MESSAGE_RE = re.compile(
    r"(私信|聊天消息|未读消息|新消息|发来(?:一条)?消息|给你发(?:了)?(?:一条)?消息|回复了你的私信|direct message|messagingstyle)",
    re.IGNORECASE,
)
NOTIFICATION_STRICT_DIRECT_MESSAGE_RE = re.compile(
    r"(收到(?:一条|新的?)?私信|新的?私信|聊天消息|未读消息|发来(?:一条)?消息|给你发(?:了)?(?:一条)?消息|回复了你的私信|direct message|messagingstyle)",
    re.IGNORECASE,
)
NOTIFICATION_NON_MESSAGE_RE = re.compile(
    r"(热点|首单|补贴|市集|新人专区|券后|速抢|有可用升级|升级|更新|推荐|你可能感兴趣|直播|活动|优惠|红包|订单|物流|开市|停牌|上调|下调|封面|写真|ootd|最佳观赏期|vlog|笔记|话题|薯条|评论区)",
    re.IGNORECASE,
)
NOTIFICATION_GENERIC_TITLES = {"小红书", "小红书通知", "rednote", "xiaohongshu"}
DEFAULT_OWNER_NAME_RE = re.compile(r"^小红薯[0-9A-Z]+$", re.IGNORECASE)
HEX_OWNER_UID_RE = re.compile(r"\b[0-9a-f]{24}\b", re.IGNORECASE)


@dataclass
class LocalArtifact:
    remote_path: str
    local_path: Path
    reused: bool = False
    size: int = 0
    mtime: int = 0


@dataclass
class RemoteFileInfo:
    remote_path: str
    size: int = 0
    mtime: int = 0

    @property
    def name(self) -> str:
        return Path(self.remote_path).name


class XHSMessageCenterService:
    _sync_lock = asyncio.Lock()
    _device_api_reachability_cache: dict[int, tuple[float, bool]] = {}
    _device_api_reachability_lock = asyncio.Lock()
    _realtime_device_skip_until: dict[int, float] = {}
    _realtime_device_unreachable_counts: dict[int, int] = {}
    _full_sync_lock = asyncio.Lock()
    _full_sync_pending_device_ids: set[int] = set()
    _full_sync_task: Optional[asyncio.Task] = None
    _full_sync_last_started_at: dict[int, float] = {}
    _message_center_wakeup_last_at: dict[int, float] = {}
    _on_demand_realtime_task: Optional[asyncio.Task] = None
    _on_demand_realtime_last_started_at: float = 0.0

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @staticmethod
    def _clean_text(value: Any, *, max_length: int = 3000) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, bytes):
            value = value.decode("utf-8", errors="ignore")
        text = str(value).strip()
        if not text:
            return None
        text = HTML_TAG_RE.sub(" ", text)
        text = re.sub(r"\s+", " ", text).strip()
        if not text:
            return None
        if text.lower() in {"null", "none", "nil", "undefined", "<null>"}:
            return None
        wrapped_match = re.fullmatch(r"(?:String|CharSequence|Boolean|Integer|Long)\s*\((.*)\)", text)
        if wrapped_match:
            text = wrapped_match.group(1).strip()
            if not text or text.lower() in {"null", "none", "nil", "undefined", "<null>"}:
                return None
        return text[:max_length]

    @classmethod
    def _has_display_text(cls, value: Any) -> bool:
        return bool(cls._clean_text(value))

    @classmethod
    def _conversation_quality_score(cls, conversation: dict[str, Any]) -> int:
        score = 0
        source = str(conversation.get("source") or "").strip().lower()
        if source == "database":
            score += 100
        if cls._has_display_text(conversation.get("peer_name")):
            score += 30
        if cls._has_display_text(conversation.get("title")):
            score += 18
        if cls._has_display_text(conversation.get("peer_user_id")):
            score += 12
        if cls._has_display_text(conversation.get("last_message_text")):
            score += 24
        if conversation.get("peer_avatar_url") or conversation.get("peer_avatar_local_path"):
            score += 8
        if cls._has_display_text(conversation.get("owner_name")):
            score += 6
        if cls._has_display_text(conversation.get("owner_user_id")):
            score += 4
        score += min(max(cls._parse_int(conversation.get("unread_count"), 0), 0), 9)
        if cls._parse_datetime(conversation.get("last_message_at")):
            score += 2
        if cls._parse_datetime(conversation.get("last_synced_at")):
            score += 1
        if source == "notification" and not cls._has_display_text(conversation.get("last_message_text")):
            score -= 18
        if source == "notification" and not any(
            cls._has_display_text(conversation.get(field))
            for field in ("peer_name", "title", "peer_user_id")
        ):
            score -= 26
        return score

    @classmethod
    def _is_placeholder_notification_conversation(cls, conversation: dict[str, Any]) -> bool:
        source = str(conversation.get("source") or "").strip().lower()
        if source != "notification":
            return False
        has_peer_identity = any(
            cls._has_display_text(conversation.get(field))
            for field in ("peer_name", "title", "peer_user_id")
        )
        has_body = cls._has_display_text(conversation.get("last_message_text"))
        has_peer_avatar = bool(conversation.get("peer_avatar_url") or conversation.get("peer_avatar_local_path"))
        return not (has_peer_identity or has_body or has_peer_avatar)

    @classmethod
    def _is_non_private_notification_conversation(cls, conversation: dict[str, Any]) -> bool:
        source = str(conversation.get("source") or "").strip().lower()
        if source != "notification":
            return False
        title = cls._clean_text(conversation.get("title") or conversation.get("peer_name"), max_length=200) or ""
        body = cls._clean_text(conversation.get("last_message_text"), max_length=1000) or ""
        combined = " ".join(item for item in (title, body) if item)
        if not combined:
            return True
        normalized_title = title.strip().lower()
        if normalized_title in NOTIFICATION_GENERIC_TITLES and not NOTIFICATION_STRICT_DIRECT_MESSAGE_RE.search(body):
            return True
        return bool(NOTIFICATION_NON_MESSAGE_RE.search(combined) and not NOTIFICATION_STRICT_DIRECT_MESSAGE_RE.search(body))

    @classmethod
    def _is_non_private_database_conversation(cls, conversation: dict[str, Any]) -> bool:
        source = str(conversation.get("source") or "").strip().lower()
        if source != "database":
            return False
        conversation_key = str(conversation.get("conversation_key") or "").strip().lower()
        metadata = conversation.get("metadata_json") or {}
        table_name = str(metadata.get("table") or "").strip().lower() if isinstance(metadata, dict) else ""
        database_name = str(metadata.get("database") or "").strip().lower() if isinstance(metadata, dict) else ""
        return (
            conversation_key.startswith("eventnotification@")
            or conversation_key.startswith("stranger@")
            or conversation_key.startswith("strangers@")
            or table_name == "prdownloader"
            or database_name == "prdownloader.db"
        )

    @classmethod
    def _conversation_sort_key(cls, conversation: dict[str, Any]) -> tuple[datetime, int, int]:
        return (
            cls._parse_datetime(conversation.get("last_message_at"))
            or cls._parse_datetime(conversation.get("last_synced_at"))
            or datetime.fromtimestamp(0, tz=timezone.utc),
            cls._conversation_quality_score(conversation),
            cls._parse_int(conversation.get("id"), 0),
        )

    @classmethod
    def _filter_display_conversations(cls, conversations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        filtered = [
            item
            for item in conversations
            if not cls._is_placeholder_notification_conversation(item)
            and not cls._is_non_private_notification_conversation(item)
            and not cls._is_non_private_database_conversation(item)
        ]
        return sorted(filtered, key=cls._conversation_sort_key, reverse=True)

    @classmethod
    def _best_device_profile_conversation(cls, conversations: Iterable[dict[str, Any]]) -> dict[int, dict[str, Any]]:
        chosen: dict[int, dict[str, Any]] = {}
        for item in conversations:
            device_id = item.get("device_id")
            if device_id is None:
                continue
            current = chosen.get(int(device_id))
            if current is None or cls._conversation_sort_key(item) > cls._conversation_sort_key(current):
                chosen[int(device_id)] = item
        return chosen

    @classmethod
    def _snapshot_score(cls, snapshot: dict[str, Any]) -> int:
        conversations = list(snapshot.get("conversations") or [])
        messages = list(snapshot.get("messages") or [])
        owner_profile = snapshot.get("owner_profile") or {}
        score = len(conversations) * 40 + len(messages) * 10
        if any(str(item.get("source") or "").strip().lower() == "database" for item in conversations + messages):
            score += 120
        if cls._has_display_text(owner_profile.get("owner_name")):
            score += 10
        if cls._has_display_text(owner_profile.get("owner_user_id")):
            score += 20
        if owner_profile.get("owner_avatar_url") or owner_profile.get("owner_avatar_local_path"):
            score += 8
        return score

    @staticmethod
    def _is_generated_owner_name(value: Any) -> bool:
        text = str(value or "").strip()
        return bool(text) and (
            bool(DEFAULT_OWNER_NAME_RE.fullmatch(text))
            or XHSMessageCenterService._is_masked_owner_name(text)
        )

    @staticmethod
    def _is_masked_owner_name(value: Any) -> bool:
        text = str(value or "").strip()
        if not text or "#" not in text or len(text) > 40:
            return False
        compact = text.replace("#", "")
        if len(compact) < 5:
            return False
        return bool(re.fullmatch(r"[A-Za-z0-9一-鿿]+", compact))

    @staticmethod
    def _is_hex_owner_uid(value: Any) -> bool:
        text = str(value or "").strip().lower()
        return bool(text) and len(text) == 24 and all(ch in "0123456789abcdef" for ch in text)

    @staticmethod
    def _is_numeric_owner_uid(value: Any) -> bool:
        text = str(value or "").strip()
        return text.isdigit() and 5 <= len(text) <= 20

    @classmethod
    def _owner_identity_candidates(cls, owner_profile: dict[str, Any]) -> list[str]:
        candidates: list[str] = []
        for value in (
            owner_profile.get("owner_red_id"),
            owner_profile.get("owner_user_id"),
            owner_profile.get("owner_internal_user_id"),
        ):
            text = str(value or "").strip()
            if not text:
                continue
            normalized = text.lower() if cls._is_hex_owner_uid(text) else text
            if normalized not in candidates:
                candidates.append(normalized)
        return candidates

    @classmethod
    def _normalize_identity_value(cls, value: Any) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        return text.lower() if cls._is_hex_owner_uid(text) else text

    @classmethod
    def _resolve_outgoing_sender_name(
        cls,
        current_name: Any,
        owner_profile: dict[str, Any],
        *,
        fallback_name: Any = None,
    ) -> str:
        current = cls._clean_text(current_name, max_length=200)
        owner_name = cls._clean_text(owner_profile.get("owner_name"), max_length=200)
        fallback = cls._clean_text(fallback_name, max_length=200)
        if current and not cls._is_likely_identity_value(current):
            return current
        for candidate in (owner_name, fallback):
            if candidate and not cls._is_likely_identity_value(candidate):
                return candidate
        return owner_name or fallback or current or ""

    @classmethod
    def _identity_name_quality(cls, value: Any) -> tuple[int, int, int]:
        text = cls._clean_text(value, max_length=200) or ""
        if not text:
            return (0, 0, 0)
        return (
            1 if not cls._is_generated_owner_name(text) else 0,
            1 if re.search(r"[一-鿿]", text) else 0,
            min(len(text), 40),
        )

    @classmethod
    def _remember_identity_display_name(
        cls,
        identity_names: dict[str, str],
        identity_value: Any,
        display_name: Any,
    ) -> None:
        identity = cls._normalize_identity_value(identity_value)
        name = cls._clean_text(display_name, max_length=200)
        if not identity or not name:
            return
        current = cls._clean_text(identity_names.get(identity), max_length=200)
        if current:
            return
        if not cls._is_likely_identity_value(name):
            identity_names[identity] = name

    @classmethod
    def _resolve_identity_display_name(
        cls,
        identity_value: Any,
        current_name: Any,
        identity_names: dict[str, str],
        *,
        fallback_name: Any = None,
    ) -> str:
        current = cls._clean_text(current_name, max_length=200)
        fallback = cls._clean_text(fallback_name, max_length=200)
        mapped = identity_names.get(cls._normalize_identity_value(identity_value))
        if current and not cls._is_likely_identity_value(current):
            return current
        for candidate in (mapped, fallback):
            if candidate and not cls._is_likely_identity_value(candidate):
                return candidate
        return current or mapped or fallback or ""

    @classmethod
    def _is_conversation_summary_table(cls, table_name: str, columns: list[str]) -> bool:
        lowered_table = str(table_name or "").strip().lower()
        lowered = {str(column or "").strip().lower() for column in columns}
        if not lowered:
            return False
        has_summary_name = any(token in lowered_table for token in ("chat", "conversation", "session")) and not any(
            token in lowered_table for token in ("message", "msg", "history", "record")
        )
        has_summary_columns = any(
            token in lowered
            for token in (
                "last_message_content",
                "last_message",
                "last_msg",
                "unread_count",
                "unread_num",
                "nickname",
                "last_activated_at",
            )
        )
        has_explicit_message_columns = any(
            token in lowered
            for token in (
                "message_id",
                "msg_id",
                "sender",
                "sender_id",
                "receiver",
                "receiver_id",
                "content_type",
                "search_text",
            )
        )
        return has_summary_name and has_summary_columns and not has_explicit_message_columns

    @classmethod
    def _is_skippable_database_table(cls, db_name: str, table_name: str, columns: list[str]) -> bool:
        lowered_db = str(db_name or "").strip().lower()
        lowered_table = str(table_name or "").strip().lower()
        lowered_columns = {str(column or "").strip().lower() for column in columns}
        if lowered_db == "prdownloader.db" or lowered_table == "prdownloader":
            return True
        if lowered_table.startswith("message_fts"):
            return True
        if lowered_table in {"android_metadata", "sqlite_sequence"}:
            return True
        if not lowered_columns:
            return True
        return False

    @classmethod
    def _is_likely_identity_value(cls, value: Any) -> bool:
        text = str(value or "").strip()
        return cls._is_hex_owner_uid(text) or cls._is_numeric_owner_uid(text)

    @classmethod
    async def _load_identity_display_names(
        cls,
        db: AsyncSession,
        *,
        owner_profile: dict[str, Any],
        conversation_items: list[dict[str, Any]],
        message_items: list[dict[str, Any]],
        account: Optional[Account] = None,
    ) -> dict[str, str]:
        identity_names: dict[str, str] = {}

        def remember(identity_value: Any, display_name: Any) -> None:
            cls._remember_identity_display_name(identity_names, identity_value, display_name)

        remember(owner_profile.get("owner_user_id"), owner_profile.get("owner_name"))
        remember(owner_profile.get("owner_red_id"), owner_profile.get("owner_name"))
        if account is not None:
            remember(account.xhs_user_id, account.display_name or account.nickname)

        for item in conversation_items:
            remember(item.get("owner_user_id"), item.get("owner_name"))
            remember(item.get("peer_user_id"), item.get("peer_name"))

        for item in message_items:
            remember(item.get("sender_user_id"), item.get("sender_name"))

        identities: set[str] = set()
        for value in (owner_profile.get("owner_user_id"), owner_profile.get("owner_red_id")):
            text = str(value or "").strip()
            if text:
                identities.add(text)
        for item in conversation_items:
            for value in (item.get("owner_user_id"), item.get("peer_user_id")):
                text = str(value or "").strip()
                if text:
                    identities.add(text)
        for item in message_items:
            text = str(item.get("sender_user_id") or "").strip()
            if text:
                identities.add(text)
        if not identities:
            return identity_names

        conversation_rows = (
            await db.execute(
                select(
                    XHSConversation.owner_user_id,
                    XHSConversation.owner_name,
                    XHSConversation.peer_user_id,
                    XHSConversation.peer_name,
                ).where(
                    or_(
                        XHSConversation.owner_user_id.in_(identities),
                        XHSConversation.peer_user_id.in_(identities),
                    )
                )
            )
        ).all()
        for owner_user_id, owner_name, peer_user_id, peer_name in conversation_rows:
            remember(owner_user_id, owner_name)
            remember(peer_user_id, peer_name)

        message_rows = (
            await db.execute(
                select(XHSMessage.sender_user_id, XHSMessage.sender_name).where(XHSMessage.sender_user_id.in_(identities))
            )
        ).all()
        for sender_user_id, sender_name in message_rows:
            remember(sender_user_id, sender_name)

        account_rows = (
            await db.execute(
                select(Account.xhs_user_id, Account.display_name, Account.nickname).where(Account.xhs_user_id.in_(identities))
            )
        ).all()
        for account_user_id, display_name, nickname in account_rows:
            remember(account_user_id, display_name or nickname)

        return identity_names

    @classmethod
    def _account_matches_owner_profile(cls, account: Account, owner_profile: dict[str, Any]) -> bool:
        candidates = cls._owner_identity_candidates(owner_profile)
        if not candidates:
            return True
        account_owner_user_id = str(account.xhs_user_id or "").strip()
        if not account_owner_user_id:
            return False
        normalized_account_uid = (
            account_owner_user_id.lower()
            if cls._is_hex_owner_uid(account_owner_user_id)
            else account_owner_user_id
        )
        return normalized_account_uid in candidates

    @staticmethod
    def _is_xhs_avatar_reference(value: Any) -> bool:
        text = html.unescape(str(value or "").strip()).lower()
        if not text:
            return False
        if text.startswith("/message-assets/") or "/run-logs/" in text:
            return True
        if not STRICT_AVATAR_URL_RE.fullmatch(text):
            return False
        if not any(token in text for token in ("avatar", "head", "icon", "portrait", "qlogo", "sns-avatar")):
            return False
        return any(
            token in text
            for token in (
                "xhscdn.com",
                "rednotecdn.com",
                "xiaohongshu.com",
            )
        )

    @classmethod
    def _sanitize_avatar_url(cls, value: Any) -> Optional[str]:
        text = cls._clean_text(value, max_length=1200)
        if not text:
            return None
        text = html.unescape(unquote_plus(text)).strip()
        if not text.startswith("http"):
            return None
        if cls._is_xhs_avatar_reference(text):
            return text
        for candidate in AVATAR_URL_RE.findall(text):
            candidate = candidate.rstrip(".,;)")
            if cls._is_xhs_avatar_reference(candidate):
                return candidate
        return None

    @staticmethod
    def _stable_hash(*parts: Any) -> str:
        payload = "||".join(str(part or "") for part in parts)
        return hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()

    @staticmethod
    def _monotonic() -> float:
        return asyncio.get_running_loop().time()

    @classmethod
    def _parse_datetime(cls, value: Any) -> Optional[datetime]:
        if value in (None, "", 0, "0"):
            return None
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        if isinstance(value, (int, float)):
            number = float(value)
            if number > 1e15:
                number = number / 1_000_000
            elif number > 1e12:
                number = number / 1_000
            if number > 1e9:
                try:
                    return datetime.fromtimestamp(number, tz=timezone.utc)
                except Exception:
                    return None
            return None
        text = str(value).strip()
        if not text:
            return None
        if re.fullmatch(r"\d{10,16}", text):
            return cls._parse_datetime(int(text))
        for fmt in (
            "%Y-%m-%d %H:%M:%S",
            "%Y-%m-%dT%H:%M:%S",
            "%Y-%m-%dT%H:%M:%S.%f",
            "%Y-%m-%d %H:%M:%S.%f",
        ):
            try:
                return datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
            except Exception:
                continue
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except Exception:
            return None

    @classmethod
    def _web_read_covers_snapshot_unread(
        cls,
        metadata: Any,
        *,
        last_message_at: Any,
        last_message_text: Any,
    ) -> bool:
        if not isinstance(metadata, dict):
            return False
        read_last_at = cls._parse_datetime(metadata.get("web_read_last_message_at"))
        read_last_text = cls._clean_text(metadata.get("web_read_last_message_text"), max_length=1000) or ""
        snapshot_last_at = cls._parse_datetime(last_message_at)
        snapshot_last_text = cls._clean_text(last_message_text, max_length=1000) or ""
        if read_last_at and snapshot_last_at:
            read_last_at = read_last_at.astimezone(timezone.utc)
            snapshot_last_at = snapshot_last_at.astimezone(timezone.utc)
            if snapshot_last_at < read_last_at:
                return True
            if snapshot_last_at == read_last_at:
                return not read_last_text or not snapshot_last_text or snapshot_last_text == read_last_text
            return False
        return bool(read_last_text and snapshot_last_text and read_last_text == snapshot_last_text)

    @staticmethod
    def _merge_web_read_metadata(incoming_metadata: Any, existing_metadata: Any) -> dict[str, Any]:
        metadata = dict(incoming_metadata) if isinstance(incoming_metadata, dict) else {}
        if isinstance(existing_metadata, dict):
            for key in ("web_read_at", "web_read_last_message_at", "web_read_last_message_text"):
                if existing_metadata.get(key):
                    metadata[key] = existing_metadata[key]
        return metadata

    @staticmethod
    def _parse_int(value: Any, default: int = 0) -> int:
        if value in (None, ""):
            return default
        try:
            return int(float(str(value).strip()))
        except Exception:
            return default

    @staticmethod
    def _parse_bool(value: Any) -> Optional[bool]:
        if value in (None, ""):
            return None
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        text = str(value).strip().lower()
        if text in {"1", "true", "yes", "y", "on"}:
            return True
        if text in {"0", "false", "no", "n", "off"}:
            return False
        return None

    @staticmethod
    def _pick_first(mapping: dict[str, Any], keys: Iterable[str]) -> Any:
        lowered = {str(key).lower(): key for key in mapping.keys()}
        for key in keys:
            if key in mapping and mapping[key] not in (None, ""):
                return mapping[key]
            matched_key = lowered.get(str(key).lower())
            if matched_key and mapping[matched_key] not in (None, ""):
                return mapping[matched_key]
        return None

    @classmethod
    def _extract_avatar_url(cls, mapping: dict[str, Any]) -> Optional[str]:
        direct = cls._pick_first(
            mapping,
            [
                "avatar",
                "avatar_url",
                "avatarurl",
                "head_url",
                "headurl",
                "icon_url",
                "image_url",
                "imageurl",
                "portrait",
                "headimage",
            ],
        )
        direct_text = cls._sanitize_avatar_url(direct)
        if direct_text:
            return direct_text
        for value in mapping.values():
            text = cls._clean_text(value, max_length=4000)
            if not text:
                continue
            for candidate in AVATAR_URL_RE.findall(text):
                candidate = candidate.rstrip(".,;)")
                if any(token in candidate.lower() for token in ("avatar", "head", "image", "icon")) and cls._is_xhs_avatar_reference(candidate):
                    return candidate
        return None

    @classmethod
    def _normalize_owner_name_candidate(cls, value: Any) -> Optional[str]:
        text = cls._clean_text(value, max_length=120)
        if not text:
            return None
        text = text.strip().strip("\"'").lstrip("@")
        match = re.search(r"(.+?)的个人主页$", text)
        if match:
            text = match.group(1).strip()
        if not text:
            return None
        invalid_names = {
            "点击这里，填写简介",
            "完善你的位置信息",
            "浏览记录",
            "创作灵感",
            "钱包",
            "设置背景",
            "我的订单",
            "友好市集",
            "查看详情",
            "看过的笔记",
            "笔记",
            "收藏",
            "赞过",
        }
        if text in invalid_names:
            return None
        if cls._is_masked_owner_name(text):
            return None
        if len(text) > 40 or text.startswith("http") or re.fullmatch(r"\d+", text):
            return None
        return text

    @classmethod
    def _extract_json_values_from_text(cls, text: str, *, limit: int = 12) -> list[Any]:
        if not text:
            return []
        decoder = json.JSONDecoder()
        values: list[Any] = []
        seen: set[str] = set()
        for match in re.finditer(r"[\{\[]", text):
            start = match.start()
            try:
                value, end = decoder.raw_decode(text[start:])
            except Exception:
                continue
            if end <= 0:
                continue
            raw_fragment = text[start : start + end]
            fingerprint = cls._stable_hash(raw_fragment[:1000], start)
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            values.append(value)
            if len(values) >= limit:
                break
        return values

    @classmethod
    def _extract_owner_profile_from_mapping(cls, mapping: dict[str, Any]) -> dict[str, Any]:
        owner_user_id = cls._clean_text(
            cls._pick_first(mapping, ["userid", "userId", "user_id", "uid", "xhs_user_id", "red_id"]),
            max_length=120,
        )
        owner_name = cls._normalize_owner_name_candidate(
            cls._pick_first(mapping, ["nickname", "nick", "display_name", "screen_name", "username", "user_name", "remark_name"])
        )
        if owner_name is None:
            for nested_key in ("share_info", "share_info_v2", "lastLoginUser"):
                nested = mapping.get(nested_key)
                if isinstance(nested, dict):
                    owner_name = cls._normalize_owner_name_candidate(
                        cls._pick_first(nested, ["nickname", "nick", "title", "name"])
                    )
                    if owner_name:
                        break
        owner_avatar_url = cls._extract_avatar_url(mapping)
        if owner_avatar_url is None:
            for nested_key in ("share_info", "lastLoginUser"):
                nested = mapping.get(nested_key)
                if isinstance(nested, dict):
                    owner_avatar_url = cls._extract_avatar_url(nested)
                    if owner_avatar_url:
                        break
        is_real_login = cls._parse_bool(cls._pick_first(mapping, ["isRealLogin", "is_real_login"]))
        user_exists = cls._parse_bool(cls._pick_first(mapping, ["user_exists", "userExists"]))
        bind_phone = cls._parse_bool(cls._pick_first(mapping, ["bind_phone", "bindPhone"]))
        phone_value = cls._clean_text(
            cls._pick_first(mapping, ["phone", "mobile", "mobile_phone", "bind_phone_number"]),
            max_length=40,
        )
        login_confirmed = any(
            (
                is_real_login is True,
                user_exists is True,
                bind_phone is True,
                bool(phone_value),
                bool(owner_name),
                cls._is_xhs_avatar_reference(owner_avatar_url),
            )
        )
        login_explicitly_invalid = is_real_login is False or user_exists is False

        if (
            owner_user_id
            and not login_confirmed
            and not owner_name
            and not owner_avatar_url
            and login_explicitly_invalid
        ):
            owner_user_id = None
        return {
            "owner_name": owner_name,
            "owner_user_id": owner_user_id,
            "owner_avatar_url": owner_avatar_url,
            "login_confirmed": login_confirmed,
            "login_explicitly_invalid": login_explicitly_invalid,
        }

    @staticmethod
    def _score_owner_profile_candidate(profile: dict[str, Any]) -> tuple[int, int, int, int]:
        owner_name = str(profile.get("owner_name") or "").strip()
        owner_user_id = profile.get("owner_user_id")
        owner_avatar_url = profile.get("owner_avatar_url")
        return (
            2 if XHSMessageCenterService._is_hex_owner_uid(owner_user_id) else (1 if XHSMessageCenterService._is_numeric_owner_uid(owner_user_id) else 0),
            2 if owner_name and not XHSMessageCenterService._is_generated_owner_name(owner_name) else (1 if owner_name else 0),
            2 if XHSMessageCenterService._is_xhs_avatar_reference(owner_avatar_url) else (1 if owner_avatar_url else 0),
            1 if profile.get("login_confirmed") else 0,
        )

    @classmethod
    def _search_nested(cls, value: Any, key_hints: tuple[str, ...]) -> list[Any]:
        results: list[Any] = []

        def walk(node: Any) -> None:
            if isinstance(node, dict):
                for key, child in node.items():
                    lowered = str(key).lower()
                    if any(hint in lowered for hint in key_hints):
                        results.append(child)
                    walk(child)
            elif isinstance(node, list):
                for child in node:
                    walk(child)
            elif isinstance(node, str):
                stripped = node.strip()
                if stripped.startswith("{") or stripped.startswith("["):
                    try:
                        walk(json.loads(stripped))
                    except Exception:
                        pass

        walk(value)
        return results

    @classmethod
    def _extract_owner_profile_from_texts(cls, texts: Iterable[str]) -> dict[str, Any]:
        owner_name = None
        owner_user_id = None
        owner_avatar_url = None

        candidate_pairs: list[tuple[str, str]] = []
        parsed_profiles: list[tuple[int, dict[str, Any]]] = []
        fallback_avatar_urls: list[str] = []
        login_confirmed = False
        login_explicitly_invalid = False
        profile_index = 0
        for text in texts:
            if not text:
                continue
            candidate_pairs.extend(XML_STRING_RE.findall(text))
            candidate_pairs.extend(JSON_KV_RE.findall(text))
            fallback_avatar_urls.extend(AVATAR_URL_RE.findall(text))
            for parsed in cls._extract_json_values_from_text(text):
                if isinstance(parsed, dict):
                    parsed_profiles.append((profile_index, cls._extract_owner_profile_from_mapping(parsed)))
                    profile_index += 1
                elif isinstance(parsed, list):
                    for item in parsed:
                        if isinstance(item, dict):
                            parsed_profiles.append((profile_index, cls._extract_owner_profile_from_mapping(item)))
                            profile_index += 1

        parsed_profiles.sort(key=lambda item: (cls._score_owner_profile_candidate(item[1]), item[0]), reverse=True)
        for _, profile in parsed_profiles:
            login_confirmed = login_confirmed or bool(profile.get("login_confirmed"))
            login_explicitly_invalid = login_explicitly_invalid or bool(profile.get("login_explicitly_invalid"))
            if owner_name is None:
                owner_name = profile.get("owner_name")
            if owner_user_id is None:
                owner_user_id = profile.get("owner_user_id")
            if owner_avatar_url is None:
                owner_avatar_url = profile.get("owner_avatar_url")

        preferred_name_keys = ("nickname", "nick", "display_name", "screen_name", "username", "user_name", "remark_name")
        preferred_id_keys = ("xhs_user_id", "xhsid", "userid", "user_id", "uid", "red_id")
        preferred_avatar_keys = ("avatar", "head", "image", "icon", "portrait")

        for raw_key, raw_value in candidate_pairs:
            key = str(raw_key).strip().lower()
            value = cls._clean_text(raw_value, max_length=1200)
            if not value:
                continue
            if owner_name is None and any(hint in key for hint in preferred_name_keys):
                owner_name = cls._normalize_owner_name_candidate(value)
            if owner_user_id is None and any(hint in key for hint in preferred_id_keys):
                if len(value) <= 120:
                    owner_user_id = value
            if owner_avatar_url is None and any(hint in key for hint in preferred_avatar_keys) and value.startswith("http"):
                owner_avatar_url = value

            if value.startswith("{") or value.startswith("["):
                try:
                    parsed = json.loads(value)
                except Exception:
                    parsed = None
                if parsed is not None:
                    profile = cls._extract_owner_profile_from_mapping(parsed) if isinstance(parsed, dict) else {}
                    if owner_name is None:
                        owner_name = profile.get("owner_name")
                    if owner_user_id is None:
                        owner_user_id = profile.get("owner_user_id")
                    if owner_avatar_url is None:
                        owner_avatar_url = profile.get("owner_avatar_url")

        if owner_avatar_url is None:
            preferred_urls = [
                url
                for url in fallback_avatar_urls
                if "xhscdn.com/avatar/" in url.lower() or "rednotecdn.com/avatar/" in url.lower()
            ]
            owner_avatar_url = next(iter(preferred_urls), None)
        if owner_avatar_url is None:
            for url in fallback_avatar_urls:
                if any(token in url.lower() for token in ("avatar", "head", "image", "icon")):
                    owner_avatar_url = url
                    break

        if owner_user_id and not owner_name and not owner_avatar_url and not login_confirmed and login_explicitly_invalid:
            owner_user_id = None

        return {
            "owner_name": owner_name,
            "owner_user_id": owner_user_id,
            "owner_avatar_url": owner_avatar_url,
            "login_confirmed": login_confirmed,
            "login_explicitly_invalid": login_explicitly_invalid,
        }

    @classmethod
    def _merge_owner_profile(cls, base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
        merged = dict(base)
        for key, value in override.items():
            if value in (None, ""):
                continue
            current = merged.get(key)
            if current in (None, ""):
                merged[key] = value
                continue
            if key == "owner_name":
                if cls._is_generated_owner_name(current) and not cls._is_generated_owner_name(value):
                    merged[key] = value
            elif key == "owner_user_id":
                if not cls._is_hex_owner_uid(current) and cls._is_hex_owner_uid(value):
                    merged[key] = value
            elif key in {"owner_avatar_url", "owner_avatar_local_path"}:
                if cls._is_xhs_avatar_reference(value) and not cls._is_xhs_avatar_reference(current):
                    merged[key] = value
        return merged

    @classmethod
    def _extract_hex_owner_uids(cls, value: Any) -> list[str]:
        text = cls._clean_text(value, max_length=1000)
        if not text:
            return []
        seen: set[str] = set()
        candidates: list[str] = []
        for match in HEX_OWNER_UID_RE.findall(text):
            lowered = str(match).lower()
            if lowered in seen:
                continue
            seen.add(lowered)
            candidates.append(lowered)
        return candidates

    @classmethod
    def _infer_owner_profile_from_database_items(
        cls,
        conversations: list[dict[str, Any]],
        messages: list[dict[str, Any]],
        owner_profile: dict[str, Any],
    ) -> dict[str, Any]:
        current_owner_user_id = cls._clean_text(owner_profile.get("owner_user_id"), max_length=120)
        current_lower = str(current_owner_user_id or "").lower()
        peer_uids = {
            uid
            for uid in (
                str(item.get("peer_user_id") or "").strip().lower()
                for item in conversations
            )
            if cls._is_hex_owner_uid(uid)
        }
        candidate_scores: Counter[str] = Counter()
        current_mentions = 0

        for item in messages:
            conversation_key = str(item.get("conversation_key") or "").strip().lower()
            sender_user_id = str(item.get("sender_user_id") or "").strip().lower()
            for uid in cls._extract_hex_owner_uids(item.get("message_key")):
                if uid == current_lower:
                    current_mentions += 1
                if uid in peer_uids or uid == conversation_key or uid == sender_user_id:
                    continue
                candidate_scores[uid] += 4

        if not candidate_scores:
            return {}

        inferred_owner_user_id, score = candidate_scores.most_common(1)[0]
        if score <= 0:
            return {}
        if not current_lower or current_lower == inferred_owner_user_id or current_mentions == 0:
            return {"owner_user_id": inferred_owner_user_id}
        return {}

    @classmethod
    def _normalize_row_mapping(cls, row: sqlite3.Row) -> dict[str, Any]:
        return {str(key): row[key] for key in row.keys()}

    @classmethod
    def _row_search_value(cls, row: dict[str, Any], key_hints: tuple[str, ...], *, allow_url: bool = True) -> Optional[str]:
        direct = cls._pick_first(row, key_hints)
        text = cls._clean_text(direct, max_length=4000)
        if text and (allow_url or not text.startswith("http")):
            return text
        for value in row.values():
            cleaned = cls._clean_text(value, max_length=4000)
            if not cleaned:
                continue
            if cleaned.startswith("{") or cleaned.startswith("["):
                try:
                    parsed = json.loads(cleaned)
                except Exception:
                    parsed = None
                if parsed is not None:
                    nested = cls._search_nested(parsed, key_hints)
                    for item in nested:
                        candidate = cls._clean_text(item, max_length=4000)
                        if candidate and (allow_url or not candidate.startswith("http")):
                            return candidate
        return None

    @classmethod
    def _extract_message_text_from_row(cls, row: dict[str, Any]) -> Optional[str]:
        candidates = [
            cls._row_search_value(
                row,
                (
                    "content_text",
                    "search_text",
                    "content",
                    "text",
                    "body",
                    "message",
                    "desc",
                    "digest",
                    "summary",
                    "last_message_content",
                    "update_content",
                    "msg",
                ),
                allow_url=False,
            ),
        ]
        for candidate in candidates:
            if candidate and candidate.startswith(("{", "[")):
                try:
                    parsed_candidate = json.loads(candidate)
                except Exception:
                    parsed_candidate = None
                if parsed_candidate is not None:
                    nested = cls._search_nested(parsed_candidate, ("content", "text", "body", "message", "desc", "summary", "front_chain"))
                    for item in nested:
                        cleaned_item = cls._clean_text(item, max_length=3000)
                        if cleaned_item and not cleaned_item.startswith("http"):
                            return cleaned_item
            if candidate and len(candidate) <= 3000:
                return candidate
        for value in row.values():
            cleaned = cls._clean_text(value, max_length=4000)
            if not cleaned:
                continue
            if cleaned.startswith("{") or cleaned.startswith("["):
                try:
                    parsed = json.loads(cleaned)
                except Exception:
                    parsed = None
                if parsed is not None:
                    nested = cls._search_nested(parsed, ("text", "content", "body", "message", "desc", "summary"))
                    for item in nested:
                        candidate = cls._clean_text(item, max_length=3000)
                        if candidate and not candidate.startswith("http"):
                            return candidate
        return None

    @classmethod
    def _extract_message_direction(
        cls,
        row: dict[str, Any],
        owner_profile: dict[str, Any],
        *,
        conversation_key: Optional[str] = None,
        sender_user_id: Optional[str] = None,
    ) -> bool:
        incoming_markers = ("incoming", "recv", "receive")
        outgoing_markers = ("outgoing", "send", "sender", "self")
        for key, value in row.items():
            lowered = str(key).lower()
            if value in (None, ""):
                continue
            if lowered in {"is_sender", "issender", "is_self", "isself", "from_self", "is_send", "issend", "outgoing"}:
                return not bool(cls._parse_int(value, default=int(bool(value))))
            if lowered in {"is_incoming", "incoming"}:
                return bool(cls._parse_int(value, default=int(bool(value))))
            if lowered == "direction":
                text = str(value).strip().lower()
                if any(marker in text for marker in incoming_markers):
                    return True
                if any(marker in text for marker in outgoing_markers):
                    return False
        owner_candidates = set(cls._owner_identity_candidates(owner_profile))
        sender_user_id = sender_user_id or cls._row_search_value(
            row,
            ("sender_user_id", "senderid", "sender_id", "from_user_id", "fromuserid", "sender_uid", "uid"),
            allow_url=False,
        )
        normalized_sender = cls._normalize_identity_value(sender_user_id)
        if normalized_sender and normalized_sender in owner_candidates:
            return False
        receiver_user_id = cls._row_search_value(row, ("receiver_id", "to_user_id", "touserid"), allow_url=False)
        normalized_receiver = cls._normalize_identity_value(receiver_user_id)
        if normalized_receiver and normalized_receiver in owner_candidates:
            return True
        normalized_conversation_key = cls._normalize_identity_value(conversation_key)
        if (
            normalized_sender
            and normalized_conversation_key
            and normalized_sender != normalized_conversation_key
            and cls._is_likely_identity_value(sender_user_id)
            and cls._is_likely_identity_value(conversation_key)
        ):
            return False
        if normalized_sender and normalized_sender == normalized_conversation_key:
            return True
        return True

    @classmethod
    def _extract_notification_items(cls, raw_text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        conversations: list[dict[str, Any]] = []
        messages: list[dict[str, Any]] = []
        if not raw_text:
            return conversations, messages
        notification_list_text = raw_text
        if "Notification List:" in raw_text:
            notification_list_text = raw_text.split("Notification List:", 1)[1]
            for marker in ("\n  mUseAttentionLight=", "\n  Snoozed notifications:", "\n  Ranking Config:"):
                if marker in notification_list_text:
                    notification_list_text = notification_list_text.split(marker, 1)[0]
                    break

        for block in NOTIFICATION_BLOCK_RE.findall(notification_list_text):
            first_line = next((line.strip() for line in block.splitlines() if line.strip()), "")
            if f"pkg={XHS_PACKAGE}" not in first_line:
                continue
            fields: dict[str, str] = {}
            for key, value in NOTIFICATION_EXTRA_RE.findall(block):
                cleaned = cls._clean_text(value, max_length=2000)
                if cleaned:
                    fields[key] = cleaned
            title = fields.get("title") or fields.get("summaryText") or "小红书通知"
            text = fields.get("text") or fields.get("bigText") or fields.get("subText")
            if not text:
                continue
            if not cls._is_private_message_notification(fields, block):
                continue
            when_match = re.search(r"(?:postTime|when)=(\d{10,16})", block)
            sent_at = cls._parse_datetime(when_match.group(1)) if when_match else None
            conversation_key = f"notification:{cls._stable_hash(title)}"
            message_key = f"notification:{cls._stable_hash(title, text, sent_at or '')}"
            conversations.append(
                {
                    "source": "notification",
                    "conversation_key": conversation_key,
                    "peer_name": title,
                    "title": title,
                    "unread_count": 1,
                    "last_message_text": text,
                    "last_message_at": sent_at,
                    "metadata_json": {"notification": True, "notification_kind": "direct_message"},
                }
            )
            messages.append(
                {
                    "source": "notification",
                    "conversation_key": conversation_key,
                    "message_key": message_key,
                    "sender_name": title,
                    "is_incoming": True,
                    "message_type": "notification",
                    "content_text": text,
                    "sent_at": sent_at,
                    "metadata_json": {"notification": True, "notification_kind": "direct_message"},
                }
            )
        return conversations, messages

    @classmethod
    def _is_private_message_notification(cls, fields: dict[str, str], block: str = "") -> bool:
        title = cls._clean_text(fields.get("title") or fields.get("summaryText"), max_length=200) or ""
        text = cls._clean_text(fields.get("text") or fields.get("bigText") or fields.get("subText"), max_length=1000) or ""
        combined = " ".join(item for item in (title, text) if item)
        if not combined:
            return False

        lowered_block = str(block or "").lower()
        has_message_style = any(
            token in lowered_block
            for token in (
                "category=msg",
                "android.app.notification$messagingstyle",
                "android.messages",
                "android.messaging",
                "android.conversationtitle",
                "isconversation=true",
            )
        )
        has_direct_signal = bool(NOTIFICATION_DIRECT_MESSAGE_RE.search(combined)) or has_message_style
        if not has_direct_signal:
            return False

        if NOTIFICATION_NON_MESSAGE_RE.search(combined) and not has_message_style:
            return False

        normalized_title = title.strip().lower()
        if normalized_title in NOTIFICATION_GENERIC_TITLES and not has_message_style and not NOTIFICATION_STRICT_DIRECT_MESSAGE_RE.search(text):
            return False
        if normalized_title in {"微博"} and not has_message_style and not NOTIFICATION_DIRECT_MESSAGE_RE.search(text):
            return False
        return True

    @classmethod
    def _score_conversation_table(cls, columns: list[str]) -> int:
        lowered = {column.lower() for column in columns}
        score = 0
        if any(token in lowered for token in {"conversation_id", "session_id", "chat_id", "talker_id", "dialog_id"}):
            score += 3
        if any(any(hint in column for hint in ("name", "nickname", "title", "talker")) for column in lowered):
            score += 2
        if any(any(hint in column for hint in ("avatar", "head", "icon", "image")) for column in lowered):
            score += 2
        if any(any(hint in column for hint in ("unread", "last", "digest", "summary", "preview")) for column in lowered):
            score += 2
        if any(any(hint in column for hint in ("time", "timestamp", "update", "create")) for column in lowered):
            score += 1
        return score

    @classmethod
    def _score_message_table(cls, columns: list[str]) -> int:
        lowered = {column.lower() for column in columns}
        score = 0
        if any(token in lowered for token in {"message_id", "msg_id", "content", "text", "body", "message"}):
            score += 3
        if any(token in lowered for token in {"conversation_id", "session_id", "chat_id", "talker_id", "dialog_id"}):
            score += 2
        if any(any(hint in column for hint in ("sender", "from_", "from", "uid", "user_id")) for column in lowered):
            score += 1
        if any(any(hint in column for hint in ("time", "timestamp", "create", "send")) for column in lowered):
            score += 2
        if any(any(hint in column for hint in ("content", "text", "body", "message", "msg")) for column in lowered):
            score += 2
        return score

    @classmethod
    def _normalize_conversation_row(
        cls,
        row: dict[str, Any],
        *,
        table_name: str,
        db_name: str,
        owner_profile: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        conversation_key = cls._row_search_value(
            row,
            (
                "conversation_key",
                "conversation_id",
                "session_id",
                "chat_id",
                "local_chat_user_id",
                "local_chatset_id",
                "local_group_chat_id",
                "dialog_id",
                "talker_id",
                "peer_id",
                "target_id",
                "id",
            ),
            allow_url=False,
        )
        peer_name = cls._row_search_value(
            row,
            ("peer_name", "conversation_name", "name", "nickname", "title", "talker_name", "display_name"),
            allow_url=False,
        )
        peer_user_id = cls._row_search_value(
            row,
            ("peer_user_id", "peer_id", "talker_id", "target_id", "user_id", "uid", "chat_id", "group_id"),
            allow_url=False,
        )
        last_message_text = cls._pick_first(row, ("last_msg", "last_message", "last_message_content", "digest", "summary", "preview", "update_content", "search_text"))
        last_message_text = cls._clean_text(last_message_text, max_length=2000) or cls._extract_message_text_from_row(row)
        unread_count = cls._parse_int(
            cls._pick_first(row, ("unread_count", "unread", "unread_num", "new_count")),
            default=0,
        )
        last_message_at = cls._parse_datetime(
            cls._pick_first(
                row,
                (
                    "last_message_at",
                    "last_time",
                    "last_msg_time",
                    "timestamp",
                    "update_time",
                    "updated_at",
                    "create_time",
                    "last_updated_time_at",
                    "last_activated_at",
                ),
            )
        )
        peer_avatar_url = cls._extract_avatar_url(row)
        if not conversation_key:
            fallback = peer_user_id or peer_name or last_message_text
            if not fallback:
                return None
            conversation_key = f"derived:{cls._stable_hash(table_name, fallback)}"
        title = peer_name or cls._clean_text(cls._pick_first(row, ("title", "conversation_title", "chat_title")), max_length=120)
        return {
            "source": "database",
            "conversation_key": str(conversation_key),
            "owner_user_id": owner_profile.get("owner_user_id"),
            "owner_name": owner_profile.get("owner_name"),
            "owner_avatar_url": owner_profile.get("owner_avatar_url"),
            "peer_user_id": peer_user_id,
            "peer_name": peer_name,
            "peer_avatar_url": peer_avatar_url,
            "title": title or peer_name or peer_user_id or str(conversation_key),
            "unread_count": max(unread_count, 0),
            "last_message_text": last_message_text,
            "last_message_at": last_message_at,
            "metadata_json": {"table": table_name, "database": db_name},
        }

    @classmethod
    def _normalize_message_row(
        cls,
        row: dict[str, Any],
        *,
        table_name: str,
        db_name: str,
        owner_profile: dict[str, Any],
    ) -> Optional[dict[str, Any]]:
        content_text = cls._extract_message_text_from_row(row)
        sender_name = cls._row_search_value(row, ("sender_name", "nickname", "name", "from_name", "display_name"), allow_url=False)
        sender_user_id = cls._row_search_value(row, ("sender_user_id", "senderid", "sender_id", "from_user_id", "fromuserid", "uid", "user_id"), allow_url=False)
        conversation_key = cls._row_search_value(
            row,
            ("conversation_key", "conversation_id", "session_id", "chat_id", "local_chat_user_id", "local_group_chat_id", "dialog_id", "talker_id", "peer_id", "target_id"),
            allow_url=False,
        )
        sent_at = cls._parse_datetime(
            cls._pick_first(
                row,
                (
                    "sent_at",
                    "send_time",
                    "create_time",
                    "timestamp",
                    "msg_time",
                    "message_time",
                    "updated_at",
                    "last_activated_at",
                ),
            )
        )
        message_key = cls._row_search_value(row, ("message_key", "message_id", "msg_id", "id", "uuid"), allow_url=False)
        if not conversation_key:
            conversation_key = sender_user_id or sender_name
        if not conversation_key or not content_text:
            return None
        if not message_key:
            message_key = cls._stable_hash(conversation_key, sender_user_id or sender_name or "", content_text, sent_at or "")
        sender_avatar_url = cls._extract_avatar_url(row)
        is_incoming = cls._extract_message_direction(
            row,
            owner_profile,
            conversation_key=conversation_key,
            sender_user_id=sender_user_id,
        )
        message_type = cls._row_search_value(row, ("message_type", "msg_type", "type", "content_type"), allow_url=False) or "text"
        return {
            "source": "database",
            "conversation_key": str(conversation_key),
            "message_key": str(message_key),
            "sender_user_id": sender_user_id,
            "sender_name": sender_name,
            "sender_avatar_url": sender_avatar_url,
            "is_incoming": is_incoming,
            "message_type": message_type,
            "content_text": content_text,
            "sent_at": sent_at,
            "metadata_json": {"table": table_name, "database": db_name},
        }

    @classmethod
    def _fetch_table_rows(cls, conn: Any, table_name: str, columns: list[str], limit: int = 200) -> list[dict[str, Any]]:
        order_candidates = [
            "last_message_at",
            "last_time",
            "last_msg_time",
            "last_updated_time_at",
            "last_activated_at",
            "timestamp",
            "msg_time",
            "message_time",
            "send_time",
            "update_time",
            "updated_at",
            "create_time",
            "created_at",
            "id",
        ]
        order_by = next((column for column in order_candidates if column in columns), None)
        query = f'SELECT * FROM "{table_name}"'
        if order_by:
            query += f' ORDER BY "{order_by}" DESC'
        query += f" LIMIT {int(limit)}"
        try:
            cursor = conn.execute(query)
            rows = cursor.fetchall()
        except Exception:
            return []
        description = getattr(cursor, "description", None) or []
        column_names = [str(item[0]) for item in description]
        if not column_names:
            return []
        normalized: list[dict[str, Any]] = []
        for row in rows:
            if isinstance(row, sqlite3.Row):
                normalized.append(cls._normalize_row_mapping(row))
            else:
                normalized.append({column_names[index]: row[index] for index in range(min(len(column_names), len(row)))})
        return normalized

    @classmethod
    def _list_database_tables(cls, conn: Any) -> list[str]:
        cursor = conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        return [str(row[0]) for row in cursor.fetchall()]

    @classmethod
    def _get_table_columns(cls, conn: Any, table: str) -> list[str]:
        cursor = conn.execute(f'PRAGMA table_info("{table}")')
        return [str(item[1]) for item in cursor.fetchall()]

    @classmethod
    def _database_key_candidates(cls, db_path: Path, database_passwords: Optional[dict[str, str]]) -> list[str]:
        if not database_passwords:
            return []
        name = db_path.name.lower()
        candidates: list[str] = []
        for key_name in (
            "msg" if "msg" in name or "hedwig" in name else None,
            "relation" if "relation" in name else None,
        ):
            if not key_name:
                continue
            value = str(database_passwords.get(key_name) or "").strip()
            if not value:
                continue
            variants = [value]
            if key_name == "msg" and value.startswith("msg"):
                variants.append(value[3:])
            if key_name == "relation" and value.startswith("relation"):
                variants.append(value[8:])
            for item in variants:
                if item and item not in candidates:
                    candidates.append(item)
        return candidates

    @classmethod
    def _open_database_connection(cls, db_path: Path, database_passwords: Optional[dict[str, str]]) -> Optional[Any]:
        try:
            with db_path.open("rb") as handle:
                header = handle.read(16)
        except Exception:
            return None

        if header == b"SQLite format 3\x00":
            return sqlite3.connect(str(db_path))

        if sqlcipher_db is None:
            return None

        for key in cls._database_key_candidates(db_path, database_passwords):
            escaped = str(key).replace("'", "''")
            for compatibility in (3, 4, 2, 1):
                conn = None
                try:
                    conn = sqlcipher_db.connect(str(db_path))
                    cursor = conn.cursor()
                    cursor.execute(f"PRAGMA key='{escaped}';")
                    cursor.execute(f"PRAGMA cipher_compatibility = {compatibility};")
                    cursor.execute("SELECT count(*) FROM sqlite_master;")
                    cursor.fetchone()
                    return conn
                except Exception:
                    if conn is not None:
                        try:
                            conn.close()
                        except Exception:
                            pass
        return None

    @classmethod
    def _parse_sqlite_database(
        cls,
        db_path: Path,
        owner_profile: dict[str, Any],
        database_passwords: Optional[dict[str, str]] = None,
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, Any]]:
        conversations: list[dict[str, Any]] = []
        messages: list[dict[str, Any]] = []
        inferred_profile: dict[str, Any] = {}
        conn = cls._open_database_connection(db_path, database_passwords)
        if conn is None:
            return conversations, messages, inferred_profile
        try:
            tables = cls._list_database_tables(conn)
            table_columns: dict[str, list[str]] = {}
            for table in tables:
                try:
                    table_columns[table] = cls._get_table_columns(conn, table)
                except Exception:
                    table_columns[table] = []
            table_columns = {
                table: columns
                for table, columns in table_columns.items()
                if not cls._is_skippable_database_table(db_path.name, table, columns)
            }

            ranked_conversations = sorted(
                ((table, cls._score_conversation_table(columns)) for table, columns in table_columns.items()),
                key=lambda item: item[1],
                reverse=True,
            )
            ranked_messages = sorted(
                ((table, cls._score_message_table(columns)) for table, columns in table_columns.items()),
                key=lambda item: item[1],
                reverse=True,
            )

            for table, score in ranked_conversations[:4]:
                if score < 4:
                    continue
                for row in cls._fetch_table_rows(conn, table, table_columns.get(table, []), limit=120):
                    item = cls._normalize_conversation_row(row, table_name=table, db_name=db_path.name, owner_profile=owner_profile)
                    if item:
                        conversations.append(item)

            for table, score in ranked_messages[:6]:
                if score < 5:
                    continue
                if cls._is_conversation_summary_table(table, table_columns.get(table, [])):
                    continue
                for row in cls._fetch_table_rows(conn, table, table_columns.get(table, []), limit=250):
                    item = cls._normalize_message_row(row, table_name=table, db_name=db_path.name, owner_profile=owner_profile)
                    if item:
                        messages.append(item)
        finally:
            conn.close()

        inferred_profile = cls._merge_owner_profile(
            inferred_profile,
            cls._infer_owner_profile_from_database_items(conversations, messages, owner_profile),
        )

        return conversations, messages, inferred_profile

    @classmethod
    def _dedupe_conversations(cls, conversations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        merged: dict[str, dict[str, Any]] = {}
        for item in conversations:
            key = str(item.get("conversation_key") or "").strip()
            if not key:
                continue
            existing = merged.get(key)
            if not existing:
                merged[key] = dict(item)
                continue
            chosen = dict(existing)
            if cls._parse_datetime(item.get("last_message_at")) and (
                not cls._parse_datetime(chosen.get("last_message_at"))
                or cls._parse_datetime(item.get("last_message_at")) > cls._parse_datetime(chosen.get("last_message_at"))
            ):
                chosen["last_message_at"] = item.get("last_message_at")
                if item.get("last_message_text"):
                    chosen["last_message_text"] = item.get("last_message_text")
            chosen["unread_count"] = max(cls._parse_int(chosen.get("unread_count")), cls._parse_int(item.get("unread_count")))
            for field in (
                "owner_user_id",
                "owner_name",
                "owner_avatar_url",
                "peer_user_id",
                "peer_name",
                "peer_avatar_url",
                "title",
            ):
                if item.get(field) and not chosen.get(field):
                    chosen[field] = item.get(field)
            metadata = dict(chosen.get("metadata_json") or {})
            metadata.update(item.get("metadata_json") or {})
            chosen["metadata_json"] = metadata
            if chosen.get("source") == "notification" and item.get("source") == "database":
                chosen["source"] = "database"
            merged[key] = chosen
        return sorted(
            merged.values(),
            key=lambda item: cls._parse_datetime(item.get("last_message_at")) or datetime.fromtimestamp(0, tz=timezone.utc),
            reverse=True,
        )

    @classmethod
    def _dedupe_messages(cls, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        merged: dict[tuple[str, str], dict[str, Any]] = {}
        for item in messages:
            conversation_key = str(item.get("conversation_key") or "").strip()
            message_key = str(item.get("message_key") or "").strip()
            if not conversation_key:
                continue
            if not message_key:
                message_key = cls._stable_hash(conversation_key, item.get("sender_name"), item.get("content_text"), item.get("sent_at"))
                item["message_key"] = message_key
            key = (conversation_key, message_key)
            existing = merged.get(key)
            if not existing:
                merged[key] = dict(item)
                continue
            chosen = dict(existing)
            for field in ("sender_user_id", "sender_name", "sender_avatar_url", "content_text", "message_type"):
                if item.get(field) and not chosen.get(field):
                    chosen[field] = item.get(field)
            if cls._parse_datetime(item.get("sent_at")) and (
                not cls._parse_datetime(chosen.get("sent_at"))
                or cls._parse_datetime(item.get("sent_at")) > cls._parse_datetime(chosen.get("sent_at"))
            ):
                chosen["sent_at"] = item.get("sent_at")
            merged[key] = chosen
        semantic_merged: dict[tuple[str, bool, str, str], dict[str, Any]] = {}
        for item in sorted(
            merged.values(),
            key=lambda payload: cls._parse_datetime(payload.get("sent_at")) or datetime.fromtimestamp(0, tz=timezone.utc),
        ):
            sender_user_id = cls._clean_text(item.get("sender_user_id"))
            sender_name = cls._clean_text(item.get("sender_name"))
            semantic_key = (
                str(item.get("conversation_key") or "").strip(),
                bool(item.get("is_incoming", True)),
                str(sender_user_id or sender_name or "").strip(),
                str(cls._clean_text(item.get("content_text")) or ""),
            )
            existing = semantic_merged.get(semantic_key)
            if not existing and sender_user_id and sender_name:
                existing = semantic_merged.get((semantic_key[0], semantic_key[1], sender_name, semantic_key[3]))
            if not existing:
                semantic_merged[semantic_key] = dict(item)
                continue
            existing_time = cls._parse_datetime(existing.get("sent_at"))
            item_time = cls._parse_datetime(item.get("sent_at"))
            if existing_time and item_time and abs((item_time - existing_time).total_seconds()) > 2:
                semantic_merged[(semantic_key[0], semantic_key[1], semantic_key[2], f"{semantic_key[3]}::{item.get('message_key')}")] = dict(item)
                continue
            chosen = dict(existing)
            for field in ("sender_user_id", "sender_name", "sender_avatar_url", "sender_avatar_local_path", "message_type", "content_text"):
                if item.get(field) and not chosen.get(field):
                    chosen[field] = item.get(field)
            metadata = dict(chosen.get("metadata_json") or {})
            metadata.update(item.get("metadata_json") or {})
            chosen["metadata_json"] = metadata
            if item_time and (not existing_time or item_time > existing_time):
                chosen["sent_at"] = item.get("sent_at")
                chosen["message_key"] = item.get("message_key") or chosen.get("message_key")
            semantic_merged[semantic_key] = chosen
        return sorted(
            semantic_merged.values(),
            key=lambda item: cls._parse_datetime(item.get("sent_at")) or datetime.fromtimestamp(0, tz=timezone.utc),
        )

    @classmethod
    def _derive_conversations_from_messages(
        cls,
        messages: list[dict[str, Any]],
        owner_profile: dict[str, Any],
    ) -> list[dict[str, Any]]:
        latest_by_conversation: dict[str, dict[str, Any]] = {}
        for item in messages:
            conversation_key = str(item.get("conversation_key") or "").strip()
            if not conversation_key:
                continue
            existing = latest_by_conversation.get(conversation_key)
            item_sent_at = cls._parse_datetime(item.get("sent_at"))
            existing_sent_at = cls._parse_datetime(existing.get("last_message_at")) if existing else None
            if not existing or (item_sent_at and (not existing_sent_at or item_sent_at > existing_sent_at)):
                source = str(item.get("source") or "database").strip().lower() or "database"
                latest_by_conversation[conversation_key] = {
                    "source": source,
                    "conversation_key": conversation_key,
                    "owner_user_id": owner_profile.get("owner_user_id"),
                    "owner_name": owner_profile.get("owner_name"),
                    "owner_avatar_url": owner_profile.get("owner_avatar_url"),
                    "owner_avatar_local_path": owner_profile.get("owner_avatar_local_path"),
                    "peer_user_id": item.get("sender_user_id") if item.get("is_incoming", True) else None,
                    "peer_name": item.get("sender_name") if item.get("is_incoming", True) else None,
                    "peer_avatar_url": item.get("sender_avatar_url") if item.get("is_incoming", True) else None,
                    "title": item.get("sender_name") or conversation_key,
                    "unread_count": 1 if source == "notification" and item.get("is_incoming", True) else 0,
                    "last_message_text": item.get("content_text"),
                    "last_message_at": item.get("sent_at"),
                    "metadata_json": {"derived_from_messages": True},
                }
        return list(latest_by_conversation.values())

    @classmethod
    def _quote(cls, value: str) -> str:
        return shlex.quote(str(value))

    @classmethod
    def _run_adb_shell(cls, client: Any, command: str) -> str:
        attempts = [command]
        if not str(command).startswith("shell "):
            attempts.append(f"shell {command}")
        errors: list[str] = []
        for attempt in attempts:
            try:
                result = client.execute_adb_command(attempt)
                if isinstance(result, dict):
                    output = result.get("ret") or result.get("msg") or result.get("message") or ""
                    if result.get("code") == 200:
                        text = str(output or "")
                        if any(token in text for token in ("%0A", "%2F", "%3A", "%3D", "%20", "+")):
                            decoded = unquote_plus(text)
                            if decoded:
                                text = decoded
                        return text
                    errors.append(str(output or result))
                else:
                    text = str(result or "")
                    if any(token in text for token in ("%0A", "%2F", "%3A", "%3D", "%20", "+")):
                        decoded = unquote_plus(text)
                        if decoded:
                            text = decoded
                    return text
            except Exception as exc:
                errors.append(str(exc))
        raise RuntimeError("ADB 命令执行失败: " + " | ".join(error for error in errors if error))

    @classmethod
    def _path_exists(cls, client: Any, path: str) -> bool:
        try:
            output = cls._run_adb_shell(client, f"ls -d {cls._quote(path)} 2>/dev/null || true")
        except Exception:
            return False
        cleaned = output.strip()
        return bool(cleaned and "No such file" not in cleaned and "not found" not in cleaned.lower())

    @classmethod
    def _resolve_data_root(cls, client: Any) -> Optional[str]:
        for candidate in DATA_ROOT_CANDIDATES:
            if cls._path_exists(client, candidate):
                return candidate
        return None

    @classmethod
    def _resolve_external_data_root(cls, client: Any) -> Optional[str]:
        for candidate in EXTERNAL_DATA_ROOT_CANDIDATES:
            if cls._path_exists(client, candidate):
                return candidate
        return None

    @classmethod
    def _device_cache_dir(cls, device_id: int, bucket: str) -> Path:
        cache_dir = MESSAGE_CENTER_CACHE_ROOT / str(device_id) / bucket
        cache_dir.mkdir(parents=True, exist_ok=True)
        return cache_dir

    @classmethod
    def _cache_manifest_path(cls, device_id: int) -> Path:
        manifest_path = MESSAGE_CENTER_CACHE_ROOT / str(device_id) / "manifest.json"
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        return manifest_path

    @classmethod
    def _default_cache_manifest(cls) -> dict[str, Any]:
        return {
            "version": CACHE_MANIFEST_VERSION,
            "updated_at": None,
            "artifacts": {},
        }

    @classmethod
    def _load_cache_manifest(cls, device_id: int) -> dict[str, Any]:
        manifest_path = cls._cache_manifest_path(device_id)
        if not manifest_path.exists():
            return cls._default_cache_manifest()
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return cls._default_cache_manifest()
            payload.setdefault("version", CACHE_MANIFEST_VERSION)
            payload.setdefault("updated_at", None)
            payload.setdefault("artifacts", {})
            if not isinstance(payload.get("artifacts"), dict):
                payload["artifacts"] = {}
            return payload
        except Exception:
            return cls._default_cache_manifest()

    @classmethod
    def _save_cache_manifest(cls, device_id: int, manifest: dict[str, Any]) -> None:
        manifest = dict(manifest or {})
        manifest["version"] = CACHE_MANIFEST_VERSION
        manifest["updated_at"] = datetime.now(timezone.utc).isoformat()
        manifest.setdefault("artifacts", {})
        cls._cache_manifest_path(device_id).write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def _list_remote_files_with_stats(cls, client: Any, directory: str) -> list[RemoteFileInfo]:
        if not cls._path_exists(client, directory):
            return []
        command = (
            f"for f in $(find {cls._quote(directory)} -maxdepth 1 -type f 2>/dev/null || true); do "
            "stat -c '%n|%s|%Y' \"$f\" 2>/dev/null || true; "
            "done"
        )
        try:
            output = cls._run_adb_shell(client, command)
        except Exception:
            return []
        files: list[RemoteFileInfo] = []
        for line in output.splitlines():
            cleaned = line.strip()
            if not cleaned or "|" not in cleaned:
                continue
            try:
                remote_path, size, mtime = cleaned.split("|", 2)
                files.append(
                    RemoteFileInfo(
                        remote_path=remote_path.strip(),
                        size=cls._parse_int(size, 0),
                        mtime=cls._parse_int(mtime, 0),
                    )
                )
            except Exception:
                continue
        return files

    @classmethod
    def _score_remote_file(cls, file_info: RemoteFileInfo, hints: tuple[str, ...]) -> tuple[int, int, int, str]:
        name = file_info.name.lower()
        score = 0
        for index, hint in enumerate(hints):
            if hint in name:
                score += max(16 - index, 4)
        if name.endswith((".db", ".sqlite", ".sqlite3")):
            score += 4
        if name.endswith(".xml"):
            score += 2
        if name.endswith(("-wal", "-shm")):
            score -= 20
        return (score, file_info.mtime, file_info.size, name)

    @classmethod
    def _select_remote_files(
        cls,
        files: list[RemoteFileInfo],
        *,
        hints: tuple[str, ...],
        limit: int,
        require_suffix: Optional[str] = None,
    ) -> list[RemoteFileInfo]:
        selected = []
        for file_info in files:
            if require_suffix and not file_info.name.lower().endswith(require_suffix):
                continue
            if file_info.name.lower().endswith(("-wal", "-shm")):
                continue
            selected.append(file_info)
        selected.sort(key=lambda item: cls._score_remote_file(item, hints), reverse=True)
        hinted = [item for item in selected if any(hint in item.name.lower() for hint in hints)]
        if hinted:
            selected = hinted + [item for item in selected if item not in hinted]
        return selected[:limit]

    @classmethod
    def _discover_database_files(
        cls,
        client: Any,
        data_root: str,
    ) -> tuple[list[RemoteFileInfo], dict[str, RemoteFileInfo]]:
        databases_dir = f"{data_root}/databases"
        all_files = cls._list_remote_files_with_stats(client, databases_dir)
        main_files = cls._select_remote_files(
            all_files,
            hints=DATABASE_NAME_HINTS,
            limit=MAX_DATABASE_FILES_PER_SYNC,
        )
        companions = {
            file_info.remote_path: file_info
            for file_info in all_files
            if file_info.name.lower().endswith(("-wal", "-shm"))
        }
        return main_files, companions

    @classmethod
    def _discover_shared_pref_files(cls, client: Any, data_root: str) -> list[RemoteFileInfo]:
        prefs_dir = f"{data_root}/shared_prefs"
        all_files = cls._list_remote_files_with_stats(client, prefs_dir)
        return cls._select_remote_files(
            all_files,
            hints=PREF_NAME_HINTS,
            limit=MAX_PREF_FILES_PER_SYNC,
            require_suffix=".xml",
        )

    @classmethod
    def _discover_mmkv_files(cls, client: Any, data_root: str) -> list[RemoteFileInfo]:
        mmkv_dir = f"{data_root}/files/mmkv"
        all_files = [
            file_info
            for file_info in cls._list_remote_files_with_stats(client, mmkv_dir)
            if not file_info.name.lower().endswith(".crc")
        ]
        return cls._select_remote_files(
            all_files,
            hints=MMKV_NAME_HINTS,
            limit=MAX_MMKV_FILES_PER_SYNC,
        )

    @classmethod
    def _score_external_text_file(cls, file_info: RemoteFileInfo) -> tuple[int, int, int, str]:
        name = file_info.name.lower()
        remote = file_info.remote_path.lower()
        score = 0
        for index, hint in enumerate(EXTERNAL_TEXT_NAME_HINTS):
            if hint in name or hint in remote:
                score += max(18 - index, 4)
        if name.endswith(EXTERNAL_TEXT_SUFFIXES):
            score += 6
        if name.endswith(".zip"):
            score += 4
        if "/infra/" in remote:
            score += 6
        if "/data/" in remote:
            score += 4
        if "/preload/" in remote:
            score += 2
        if file_info.size > MAX_EXTERNAL_TEXT_BYTES:
            score -= 40
        return (score, file_info.mtime, -file_info.size, name)

    @classmethod
    def _discover_external_text_files(cls, client: Any, external_root: str) -> list[RemoteFileInfo]:
        candidate_dirs = [
            f"{external_root}/files/infra",
            f"{external_root}/files/data",
            f"{external_root}/files/tencent/mobileqq/opensdk/logs",
            f"{external_root}/cache/preload",
        ]
        collected: list[RemoteFileInfo] = []
        for directory in candidate_dirs:
            if not cls._path_exists(client, directory):
                continue
            command = (
                f"find {cls._quote(directory)} -maxdepth 4 -type f 2>/dev/null | "
                "while read f; do stat -c '%n|%s|%Y' \"$f\" 2>/dev/null || true; done"
            )
            try:
                output = cls._run_adb_shell(client, command)
            except Exception:
                output = ""
            for line in output.splitlines():
                cleaned = line.strip()
                if not cleaned or "|" not in cleaned:
                    continue
                try:
                    remote_path, size, mtime = cleaned.split("|", 2)
                    collected.append(
                        RemoteFileInfo(
                            remote_path=remote_path.strip(),
                            size=cls._parse_int(size, 0),
                            mtime=cls._parse_int(mtime, 0),
                        )
                    )
                except Exception:
                    continue
        filtered: list[RemoteFileInfo] = []
        for file_info in collected:
            if file_info.size <= 0 or file_info.size > MAX_EXTERNAL_TEXT_BYTES:
                continue
            name = file_info.name.lower()
            remote = file_info.remote_path.lower()
            has_supported_suffix = name.endswith(EXTERNAL_TEXT_SUFFIXES)
            has_hint = any(hint in name or hint in remote for hint in EXTERNAL_TEXT_NAME_HINTS)
            no_suffix = "." not in name
            if has_supported_suffix or has_hint or no_suffix:
                filtered.append(file_info)
        filtered.sort(key=cls._score_external_text_file, reverse=True)
        return filtered[:MAX_EXTERNAL_TEXT_FILES_PER_SYNC]

    @staticmethod
    def _extract_strings_from_bytes(content: bytes, *, min_length: int = 4) -> list[str]:
        if not content:
            return []
        sample = content[:MAX_STRINGS_SCAN_BYTES]
        try:
            unicode_strings = [item for item in re.findall(rb"(?:[\x20-\x7e]\x00){%d,}" % min_length, sample)]
        except Exception:
            unicode_strings = []
        decoded_unicode = [
            item.decode("utf-16-le", errors="ignore").strip()
            for item in unicode_strings
            if item
        ]
        ascii_strings = [
            item.decode("utf-8", errors="ignore").strip()
            for item in re.findall(rb"[\x09\x20-\x7e]{%d,}" % min_length, sample)
        ]
        seen: set[str] = set()
        results: list[str] = []
        for item in decoded_unicode + ascii_strings:
            cleaned = re.sub(r"\s+", " ", item).strip()
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            results.append(cleaned)
        return results

    @classmethod
    def _extract_text_candidates_from_bytes(
        cls,
        content: bytes,
        *,
        suffix: str = "",
    ) -> list[str]:
        if not content:
            return []

        texts: list[str] = []
        lowered_suffix = str(suffix or "").lower()
        try:
            decoded = content.decode("utf-8", errors="ignore")
            if decoded.strip():
                texts.append(decoded)
        except Exception:
            pass

        if lowered_suffix == ".zip":
            try:
                with zipfile.ZipFile(BytesIO(content)) as archive:
                    for member in archive.infolist()[:20]:
                        if member.is_dir() or member.file_size <= 0 or member.file_size > MAX_ZIP_TEXT_ENTRY_BYTES:
                            continue
                        try:
                            member_bytes = archive.read(member.filename)
                        except Exception:
                            continue
                        texts.extend(
                            cls._extract_text_candidates_from_bytes(
                                member_bytes,
                                suffix=Path(member.filename).suffix,
                            )
                        )
            except Exception:
                pass

        hints = cls._extract_strings_from_bytes(content)
        if hints:
            texts.append("\n".join(hints))

        merged: list[str] = []
        seen: set[str] = set()
        for item in texts:
            cleaned = cls._clean_text(item, max_length=20_000)
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            merged.append(cleaned)
        return merged

    @classmethod
    def _read_text_candidates_from_local_file(cls, path: Path) -> list[str]:
        try:
            content = path.read_bytes()
        except Exception:
            return []
        return cls._extract_text_candidates_from_bytes(content, suffix=path.suffix)

    @classmethod
    def _build_external_avatar_discovery_command(cls, directory: str) -> str:
        return (
            f"find {cls._quote(directory)} -maxdepth {MAX_EXTERNAL_AVATAR_DISCOVERY_DEPTH} -type f 2>/dev/null | "
            "while read f; do stat -c '%n|%s|%Y' \"$f\" 2>/dev/null || true; done | "
            f"head -n {MAX_EXTERNAL_AVATAR_SCAN_LINES}"
        )

    @classmethod
    def _discover_external_avatar_files(cls, client: Any, external_root: str) -> list[RemoteFileInfo]:
        candidate_dirs = [
            f"{external_root}/cache/image_manager_disk_cache",
            f"{external_root}/cache/image_manager_disk_cache_static",
        ]
        collected: list[RemoteFileInfo] = []
        for directory in candidate_dirs:
            if not cls._path_exists(client, directory):
                continue
            command = cls._build_external_avatar_discovery_command(directory)
            try:
                output = cls._run_adb_shell(client, command)
            except Exception:
                output = ""
            for line in output.splitlines():
                cleaned = line.strip()
                if not cleaned or "|" not in cleaned:
                    continue
                try:
                    remote_path, size, mtime = cleaned.split("|", 2)
                    collected.append(
                        RemoteFileInfo(
                            remote_path=remote_path.strip(),
                            size=cls._parse_int(size, 0),
                            mtime=cls._parse_int(mtime, 0),
                        )
                    )
                except Exception:
                    continue
        collected.sort(key=lambda item: (item.mtime, -item.size, item.name), reverse=True)
        return collected[:30]

    @classmethod
    def _copy_remote_file(cls, client: Any, src: str, dst: str) -> None:
        dst_dir = str(Path(dst).parent).replace("\\", "/")
        cls._run_adb_shell(client, f"mkdir -p {cls._quote(dst_dir)}")
        cls._run_adb_shell(
            client,
            f"cp {cls._quote(src)} {cls._quote(dst)} 2>/dev/null || cat {cls._quote(src)} > {cls._quote(dst)}",
        )
        cls._run_adb_shell(client, f"chmod 644 {cls._quote(dst)} 2>/dev/null || true")

    @classmethod
    def _download_or_reuse_remote_file(
        cls,
        client: Any,
        *,
        device_id: int,
        file_info: RemoteFileInfo,
        local_dir: Path,
        remote_export_dir: str,
        manifest: dict[str, Any],
    ) -> Optional[LocalArtifact]:
        local_dir.mkdir(parents=True, exist_ok=True)
        basename = file_info.name
        local_path = local_dir / basename
        manifest_artifacts = manifest.setdefault("artifacts", {})
        cached = manifest_artifacts.get(file_info.remote_path) or {}
        if (
            cached.get("size") == file_info.size
            and cached.get("mtime") == file_info.mtime
            and local_path.exists()
        ):
            return LocalArtifact(
                remote_path=file_info.remote_path,
                local_path=local_path,
                reused=True,
                size=file_info.size,
                mtime=file_info.mtime,
            )

        exported_remote = f"{remote_export_dir.rstrip('/')}/{basename}"
        try:
            cls._copy_remote_file(client, file_info.remote_path, exported_remote)
            content = client.download_file(exported_remote)
            local_path.write_bytes(content)
            manifest_artifacts[file_info.remote_path] = {
                "bucket": local_dir.name,
                "local_path": str(local_path),
                "size": file_info.size,
                "mtime": file_info.mtime,
                "cached_at": datetime.now(timezone.utc).isoformat(),
            }
            cls._save_cache_manifest(device_id, manifest)
            return LocalArtifact(
                remote_path=file_info.remote_path,
                local_path=local_path,
                reused=False,
                size=file_info.size,
                mtime=file_info.mtime,
            )
        except Exception as exc:
            logger.warning("下载云机文件失败: {} -> {} ({})", file_info.remote_path, exported_remote, exc)
            return None

    @classmethod
    def _download_shared_prefs(
        cls,
        client: Any,
        *,
        device_id: int,
        data_root: str,
        remote_export_dir: str,
        manifest: dict[str, Any],
    ) -> tuple[list[str], list[str], dict[str, int]]:
        texts: list[str] = []
        local_files: list[str] = []
        stats = {"selected": 0, "downloaded": 0, "reused": 0}
        local_dir = cls._device_cache_dir(device_id, "prefs")
        for file_info in cls._discover_shared_pref_files(client, data_root):
            stats["selected"] += 1
            artifact = cls._download_or_reuse_remote_file(
                client,
                device_id=device_id,
                file_info=file_info,
                local_dir=local_dir,
                remote_export_dir=remote_export_dir,
                manifest=manifest,
            )
            if not artifact:
                continue
            local_files.append(str(artifact.local_path))
            stats["reused" if artifact.reused else "downloaded"] += 1
            try:
                texts.append(artifact.local_path.read_text(encoding="utf-8", errors="ignore"))
            except Exception:
                continue
        return texts, local_files, stats

    @classmethod
    def _download_database_artifacts(
        cls,
        client: Any,
        *,
        device_id: int,
        data_root: str,
        remote_export_dir: str,
        manifest: dict[str, Any],
    ) -> tuple[list[Path], dict[str, int]]:
        local_paths: list[Path] = []
        stats = {"selected": 0, "downloaded": 0, "reused": 0}
        local_dir = cls._device_cache_dir(device_id, "databases")
        main_files, companions = cls._discover_database_files(client, data_root)
        for file_info in main_files:
            stats["selected"] += 1
            main_artifact = cls._download_or_reuse_remote_file(
                client,
                device_id=device_id,
                file_info=file_info,
                local_dir=local_dir,
                remote_export_dir=remote_export_dir,
                manifest=manifest,
            )
            if not main_artifact:
                continue
            local_paths.append(main_artifact.local_path)
            stats["reused" if main_artifact.reused else "downloaded"] += 1
            for suffix in ("-wal", "-shm"):
                companion_info = companions.get(f"{file_info.remote_path}{suffix}")
                if not companion_info:
                    stale_local = local_dir / f"{file_info.name}{suffix}"
                    if stale_local.exists():
                        try:
                            stale_local.unlink()
                        except Exception:
                            pass
                    continue
                companion_artifact = cls._download_or_reuse_remote_file(
                    client,
                    device_id=device_id,
                    file_info=companion_info,
                    local_dir=local_dir,
                    remote_export_dir=remote_export_dir,
                    manifest=manifest,
                )
                if companion_artifact:
                    local_paths.append(companion_artifact.local_path)
                    stats["reused" if companion_artifact.reused else "downloaded"] += 1
        return local_paths, stats

    @classmethod
    def _download_mmkv_artifacts(
        cls,
        client: Any,
        *,
        device_id: int,
        data_root: str,
        remote_export_dir: str,
        manifest: dict[str, Any],
    ) -> tuple[list[str], list[str], dict[str, int]]:
        texts: list[str] = []
        local_files: list[str] = []
        stats = {"selected": 0, "downloaded": 0, "reused": 0}
        local_dir = cls._device_cache_dir(device_id, "mmkv")
        for file_info in cls._discover_mmkv_files(client, data_root):
            stats["selected"] += 1
            artifact = cls._download_or_reuse_remote_file(
                client,
                device_id=device_id,
                file_info=file_info,
                local_dir=local_dir,
                remote_export_dir=remote_export_dir,
                manifest=manifest,
            )
            if not artifact:
                continue
            local_files.append(str(artifact.local_path))
            stats["reused" if artifact.reused else "downloaded"] += 1
            texts.extend(cls._read_text_candidates_from_local_file(artifact.local_path))
        return texts, local_files, stats

    @classmethod
    def _download_external_text_artifacts(
        cls,
        client: Any,
        *,
        device_id: int,
        external_root: str,
        remote_export_dir: str,
        manifest: dict[str, Any],
    ) -> tuple[list[str], list[str], dict[str, int]]:
        texts: list[str] = []
        local_files: list[str] = []
        stats = {"selected": 0, "downloaded": 0, "reused": 0}
        local_dir = cls._device_cache_dir(device_id, "external-text")
        for file_info in cls._discover_external_text_files(client, external_root):
            stats["selected"] += 1
            artifact = cls._download_or_reuse_remote_file(
                client,
                device_id=device_id,
                file_info=file_info,
                local_dir=local_dir,
                remote_export_dir=remote_export_dir,
                manifest=manifest,
            )
            if not artifact:
                continue
            local_files.append(str(artifact.local_path))
            stats["reused" if artifact.reused else "downloaded"] += 1
            texts.extend(cls._read_text_candidates_from_local_file(artifact.local_path))
        return texts, local_files, stats

    @classmethod
    def _avatar_candidate_priority(
        cls,
        *,
        width: int,
        height: int,
        bytes_size: int,
        mtime: int,
    ) -> tuple[int, int, int]:
        square_score = 1 if width and height and abs(width - height) <= 8 else 0
        size_score = 1 if 48 <= min(width, height) <= 400 else 0
        byte_score = 1 if 500 <= bytes_size <= 120_000 else 0
        return (square_score + size_score + byte_score, mtime, -abs(bytes_size - 8_000))

    @classmethod
    def _download_external_avatar_candidates(
        cls,
        client: Any,
        *,
        device_id: int,
        external_root: str,
        remote_export_dir: str,
        manifest: dict[str, Any],
    ) -> tuple[Optional[str], list[str], dict[str, int]]:
        local_dir = cls._device_cache_dir(device_id, "avatar-candidates")
        stats = {"selected": 0, "downloaded": 0, "reused": 0}
        candidates: list[tuple[tuple[int, int, int], str]] = []
        exported_paths: list[str] = []
        for file_info in cls._discover_external_avatar_files(client, external_root):
            stats["selected"] += 1
            artifact = cls._download_or_reuse_remote_file(
                client,
                device_id=device_id,
                file_info=file_info,
                local_dir=local_dir,
                remote_export_dir=remote_export_dir,
                manifest=manifest,
            )
            if not artifact:
                continue
            exported_paths.append(str(artifact.local_path))
            stats["reused" if artifact.reused else "downloaded"] += 1
            if Image is None:
                continue
            try:
                with Image.open(artifact.local_path) as image_obj:
                    width, height = image_obj.size
                    fmt = str(image_obj.format or "").lower()
            except Exception:
                continue
            if fmt not in {"jpeg", "jpg", "png", "webp"}:
                continue
            if width <= 0 or height <= 0:
                continue
            if abs(width - height) > 8:
                continue
            if min(width, height) < 48 or max(width, height) > 400:
                continue
            suffix = ".jpg" if fmt in {"jpeg", "jpg"} else f".{fmt}"
            public_local_path = artifact.local_path
            if artifact.local_path.suffix.lower() != suffix:
                public_local_path = artifact.local_path.with_suffix(suffix)
                if not public_local_path.exists():
                    public_local_path.write_bytes(artifact.local_path.read_bytes())
            candidates.append(
                (
                    cls._avatar_candidate_priority(
                        width=width,
                        height=height,
                        bytes_size=artifact.local_path.stat().st_size,
                        mtime=file_info.mtime,
                    ),
                    str(public_local_path),
                )
            )
        if not candidates:
            return None, exported_paths, stats
        candidates.sort(reverse=True)
        return candidates[0][1], exported_paths, stats

    @classmethod
    def _capture_notifications(cls, client: Any) -> str:
        try:
            return cls._run_adb_shell(client, "dumpsys notification --noredact")
        except Exception:
            return ""

    @classmethod
    def _build_client(cls, device_payload: dict[str, Any], *, mode: str = "full") -> Any:
        dummy = type("DevicePayload", (), device_payload)
        settings = get_settings()
        if mode == "notifications":
            timeout = int(
                getattr(settings, "XHS_MESSAGE_REALTIME_DEVICE_REQUEST_TIMEOUT_SECONDS", 4)
                or getattr(settings, "XHS_MESSAGE_DEVICE_REQUEST_TIMEOUT_SECONDS", 8)
                or 4
            )
        else:
            timeout = int(getattr(settings, "XHS_MESSAGE_DEVICE_REQUEST_TIMEOUT_SECONDS", 8) or 8)
        return DeviceManager.get_api_client(dummy, timeout=max(timeout, 3))

    @classmethod
    def _is_device_api_reachable(
        cls,
        device_payload: dict[str, Any],
        *,
        timeout_seconds: float = DEVICE_API_PRECHECK_TIMEOUT_SECONDS,
    ) -> bool:
        host = str(device_payload.get("ip_address") or "").strip()
        port = device_payload.get("port")
        if not host or not port:
            return False
        try:
            host = resolve_device_host(host, int(port))
        except Exception:
            host = str(host or "").strip()
        try:
            with socket.create_connection((host, int(port)), timeout=timeout_seconds):
                return True
        except Exception:
            return False

    @classmethod
    async def are_device_apis_reachable(
        cls,
        device_ids: Iterable[int],
        *,
        timeout_seconds: float = 0.45,
        cache_ttl_seconds: float = 5.0,
    ) -> dict[int, bool]:
        normalized_device_ids = sorted(
            {
                int(item)
                for item in (device_ids or [])
                if str(item or "").strip().isdigit() and int(item) > 0
            }
        )
        if not normalized_device_ids:
            return {}
        now = cls._monotonic()
        reachability: dict[int, bool] = {}
        pending_device_ids = list(normalized_device_ids)
        if cache_ttl_seconds > 0:
            async with cls._device_api_reachability_lock:
                pending_device_ids = []
                for device_id in normalized_device_ids:
                    cached = cls._device_api_reachability_cache.get(device_id)
                    if cached and cached[0] > now:
                        reachability[device_id] = bool(cached[1])
                    else:
                        pending_device_ids.append(device_id)
        if not pending_device_ids:
            return reachability
        device_payloads = await cls._load_target_devices(device_ids=pending_device_ids)
        payloads_with_id = [item for item in device_payloads if item.get("id") is not None]
        checks = await asyncio.gather(
            *(
                asyncio.to_thread(
                    cls._is_device_api_reachable,
                    device_payload,
                    timeout_seconds=timeout_seconds,
                )
                for device_payload in payloads_with_id
            ),
            return_exceptions=True,
        )
        fresh_results: dict[int, bool] = {}
        for device_payload, result in zip(payloads_with_id, checks):
            fresh_results[int(device_payload["id"])] = bool(result) if not isinstance(result, Exception) else False
        if cache_ttl_seconds > 0 and fresh_results:
            expires_at = now + cache_ttl_seconds
            async with cls._device_api_reachability_lock:
                for device_id, reachable in fresh_results.items():
                    cls._device_api_reachability_cache[device_id] = (expires_at, reachable)
        reachability.update(fresh_results)
        return reachability

    @classmethod
    def _local_asset_to_public_url(cls, local_path: Optional[str]) -> Optional[str]:
        if not local_path:
            return None
        try:
            resolved = Path(local_path).resolve()
            run_logs_root = (PROJECT_ROOT / "run-logs").resolve()
            if resolved == run_logs_root or run_logs_root in resolved.parents:
                relative = resolved.relative_to(run_logs_root).as_posix()
                return f"/message-assets/{relative}"
        except Exception:
            return None
        return None

    @classmethod
    def _normalize_public_avatar_ref(
        cls,
        avatar_url: Optional[str],
        avatar_local_path: Optional[str] = None,
    ) -> tuple[Optional[str], Optional[str]]:
        clean_url = str(avatar_url or "").strip() or None
        clean_local_path = str(avatar_local_path or "").strip() or None

        if cls._is_local_avatar_candidate_path(clean_url):
            clean_url = None
        if cls._is_local_avatar_candidate_path(clean_local_path):
            clean_local_path = None

        if clean_url and not cls._is_xhs_avatar_reference(clean_url):
            clean_url = None

        if clean_local_path:
            local_public_url = cls._local_asset_to_public_url(clean_local_path)
            if local_public_url and cls._is_xhs_avatar_reference(local_public_url):
                clean_url = local_public_url
            else:
                clean_local_path = None

        return clean_url, clean_local_path

    @classmethod
    def _remote_avatar_extension(cls, url: str, content_type: Optional[str] = None) -> str:
        normalized = str(url or "").lower()
        content_type = str(content_type or "").lower()
        if "png" in content_type or normalized.endswith(".png"):
            return ".png"
        if "webp" in content_type or normalized.endswith(".webp"):
            return ".webp"
        return ".jpg"

    @classmethod
    def _cache_remote_avatar(cls, url: Optional[str]) -> tuple[Optional[str], Optional[str]]:
        clean_url = cls._clean_text(url, max_length=2000)
        if not clean_url or not str(clean_url).lower().startswith(("http://", "https://")):
            return None, None
        lowered = str(clean_url).lower()
        if not any(token in lowered for token in ("xhscdn.com/avatar/", "rednotecdn.com/avatar/", "/avatar", "avatar/", "head", "icon", "portrait", "qlogo")):
            return None, None
        try:
            cache_key = hashlib.sha1(clean_url.encode("utf-8", errors="ignore")).hexdigest()
            cache_dir = MESSAGE_CENTER_REMOTE_AVATAR_ROOT
            cache_dir.mkdir(parents=True, exist_ok=True)
            for suffix in (".jpg", ".png", ".webp"):
                existing = cache_dir / f"{cache_key}{suffix}"
                if existing.exists() and existing.stat().st_size > 0:
                    return cls._local_asset_to_public_url(str(existing)), str(existing)
            response = requests.get(clean_url, timeout=8)
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            if "image" not in content_type.lower():
                return None, None
            body = response.content
            if not body or len(body) > MAX_REMOTE_AVATAR_BYTES:
                return None, None
            suffix = cls._remote_avatar_extension(clean_url, content_type)
            local_path = cache_dir / f"{cache_key}{suffix}"
            local_path.write_bytes(body)
            return cls._local_asset_to_public_url(str(local_path)), str(local_path)
        except Exception:
            return None, None

    @staticmethod
    def _is_local_avatar_candidate_path(value: Optional[str]) -> bool:
        text = str(value or "").strip().lower()
        return bool(text) and "/avatar-candidates/" in text

    @classmethod
    def _build_snapshot_from_readonly_result(
        cls,
        *,
        device_id: int,
        mode: str,
        owner_profile: dict[str, Any],
        readonly_result: XHSReadonlyScanResult,
        client: Optional[Any] = None,
    ) -> dict[str, Any]:
        merged_owner_profile = cls._merge_owner_profile(owner_profile, readonly_result.owner_profile)
        conversations: list[dict[str, Any]] = []
        messages: list[dict[str, Any]] = []

        main_db_paths = [path for path in readonly_result.db_paths if not str(path).endswith(("-wal", "-shm"))]
        for db_path in main_db_paths:
            parsed_conversations, parsed_messages, inferred_profile = cls._parse_sqlite_database(
                db_path,
                merged_owner_profile,
                database_passwords=readonly_result.database_passwords,
            )
            merged_owner_profile = cls._merge_owner_profile(merged_owner_profile, inferred_profile)
            conversations.extend(parsed_conversations)
            messages.extend(parsed_messages)

        database_owner_profile = cls._infer_owner_profile_from_database_items(conversations, messages, merged_owner_profile)
        inferred_owner_user_id = database_owner_profile.get("owner_user_id")
        if inferred_owner_user_id:
            merged_owner_profile["owner_user_id"] = inferred_owner_user_id

        has_database_items = any(item.get("source") == "database" for item in conversations) or any(item.get("source") == "database" for item in messages)
        if client is not None and not has_database_items:
            notification_text = cls._capture_notifications(client)
            notification_conversations, notification_messages = cls._extract_notification_items(notification_text)
            conversations.extend(notification_conversations)
            messages.extend(notification_messages)

        conversations.extend(cls._derive_conversations_from_messages(messages, merged_owner_profile))
        conversations = cls._dedupe_conversations(conversations)
        preliminary_conversation_map = {str(item.get("conversation_key") or ""): item for item in conversations}
        for item in messages:
            conversation = preliminary_conversation_map.get(str(item.get("conversation_key") or ""))
            if item.get("is_incoming", True):
                if not item.get("sender_user_id"):
                    item["sender_user_id"] = (conversation or {}).get("peer_user_id")
                if not item.get("sender_name"):
                    item["sender_name"] = item.get("sender_user_id") or (conversation or {}).get("peer_name") or (conversation or {}).get("title")
                if not item.get("sender_avatar_url"):
                    item["sender_avatar_url"] = (conversation or {}).get("peer_avatar_url")
                if not item.get("sender_avatar_local_path"):
                    item["sender_avatar_local_path"] = (conversation or {}).get("peer_avatar_local_path")
            else:
                if merged_owner_profile.get("owner_user_id"):
                    item["sender_user_id"] = item.get("sender_user_id") or merged_owner_profile.get("owner_user_id")
                item["sender_name"] = cls._resolve_outgoing_sender_name(
                    item.get("sender_name") or item.get("sender_user_id"),
                    merged_owner_profile,
                )
                if not item.get("sender_avatar_url"):
                    item["sender_avatar_url"] = merged_owner_profile.get("owner_avatar_url")
                if not item.get("sender_avatar_local_path"):
                    item["sender_avatar_local_path"] = merged_owner_profile.get("owner_avatar_local_path")
        messages = cls._dedupe_messages(messages)
        conversation_map = {str(item.get("conversation_key") or ""): item for item in conversations}

        for item in conversations:
            if merged_owner_profile.get("owner_user_id"):
                item["owner_user_id"] = merged_owner_profile.get("owner_user_id")
            item.setdefault("owner_name", merged_owner_profile.get("owner_name"))
            item.setdefault("owner_avatar_url", merged_owner_profile.get("owner_avatar_url"))
            item.setdefault("owner_avatar_local_path", merged_owner_profile.get("owner_avatar_local_path"))
            item["title"] = item.get("title") or item.get("peer_name") or item.get("peer_user_id") or item.get("conversation_key")
        for item in messages:
            conversation = conversation_map.get(str(item.get("conversation_key") or ""))
            if item.get("is_incoming", True):
                item.setdefault("sender_name", item.get("sender_user_id") or (conversation or {}).get("peer_name") or (conversation or {}).get("title"))
                item.setdefault("sender_user_id", (conversation or {}).get("peer_user_id"))
                item.setdefault("sender_avatar_url", (conversation or {}).get("peer_avatar_url"))
                item.setdefault("sender_avatar_local_path", (conversation or {}).get("peer_avatar_local_path"))
            else:
                item["sender_name"] = cls._resolve_outgoing_sender_name(
                    item.get("sender_name") or item.get("sender_user_id"),
                    merged_owner_profile,
                )
                if merged_owner_profile.get("owner_user_id"):
                    item["sender_user_id"] = merged_owner_profile.get("owner_user_id")
                item.setdefault("sender_avatar_url", merged_owner_profile.get("owner_avatar_url"))
                item.setdefault("sender_avatar_local_path", merged_owner_profile.get("owner_avatar_local_path"))

        has_any_payload = bool(conversations or messages or any(merged_owner_profile.get(key) for key in ("owner_name", "owner_user_id", "owner_avatar_url", "owner_avatar_local_path")))
        return {
            "success": has_any_payload,
            "device_id": device_id,
            "mode": mode,
            "owner_profile": merged_owner_profile,
            "conversations": conversations,
            "messages": messages,
            "warnings": list(readonly_result.warnings),
            "local_files": list(readonly_result.local_files),
            "stats": readonly_result.stats,
        }

    @classmethod
    def _build_quick_database_snapshot(
        cls,
        *,
        client: Any,
        device_id: int,
        remote_export_dir: str,
        owner_profile: dict[str, Any],
        mode: str,
    ) -> dict[str, Any]:
        readonly_result = XHSReadonlyScanService.collect_device_artifacts(
            client,
            device_id=device_id,
            remote_export_dir=remote_export_dir,
            initial_owner_profile=owner_profile,
            include_external_text=False,
            include_prefs=False,
            include_mmkv=False,
            include_databases=True,
            include_avatars=False,
            database_name_filter=("msgDB",),
            database_companion_suffixes=("-wal",),
        )
        snapshot = cls._build_snapshot_from_readonly_result(
            device_id=device_id,
            mode=mode,
            owner_profile=owner_profile,
            readonly_result=readonly_result,
            client=None,
        )
        warnings = list(snapshot.get("warnings") or [])
        if (snapshot.get("conversations") or snapshot.get("messages")) and "系统通知未读到私信，已回退快速数据库扫描" not in warnings:
            warnings.append("系统通知未读到私信，已回退快速数据库扫描")
        snapshot["warnings"] = warnings
        return snapshot

    @classmethod
    def _has_readable_message_payload(cls, snapshot: dict[str, Any]) -> bool:
        conversations = [
            item
            for item in (snapshot.get("conversations") or [])
            if not cls._is_non_private_database_conversation(item)
        ]
        messages = list(snapshot.get("messages") or [])
        return bool(conversations or messages)

    @classmethod
    def _should_wakeup_message_center(cls, device_id: int, *, mode: str) -> bool:
        settings = get_settings()
        if not bool(getattr(settings, "XHS_MESSAGE_WAKEUP_ON_EMPTY_ENABLED", True)):
            return False
        if mode not in {"full", "notifications"}:
            return False
        cooldown_seconds = max(
            int(getattr(settings, "XHS_MESSAGE_WAKEUP_ON_EMPTY_COOLDOWN_SECONDS", 45) or 45),
            15,
        )
        now = time.monotonic()
        last_at = float(cls._message_center_wakeup_last_at.get(int(device_id), 0.0) or 0.0)
        if last_at and now - last_at < cooldown_seconds:
            return False
        cls._message_center_wakeup_last_at[int(device_id)] = now
        return True

    @classmethod
    def _wakeup_message_center(cls, client: Any, *, device_id: int) -> bool:
        try:
            cls._run_adb_shell(
                client,
                (
                    "am start -a android.intent.action.VIEW "
                    f"-d {cls._quote(XHS_MESSAGE_CENTER_URI)} {XHS_PACKAGE}"
                ),
            )
            wait_seconds = max(
                int(getattr(get_settings(), "XHS_MESSAGE_WAKEUP_ON_EMPTY_WAIT_SECONDS", 4) or 4),
                1,
            )
            time.sleep(wait_seconds)
            return True
        except Exception as exc:
            logger.debug("唤醒小红书消息页失败 device_id={}: {}", device_id, exc)
            return False

    @classmethod
    def _build_wakeup_database_snapshot(
        cls,
        *,
        client: Any,
        device_id: int,
        remote_export_dir: str,
        owner_profile: dict[str, Any],
        mode: str,
    ) -> Optional[dict[str, Any]]:
        if not cls._should_wakeup_message_center(device_id, mode=mode):
            return None
        if not cls._wakeup_message_center(client, device_id=device_id):
            return None
        snapshot = cls._build_quick_database_snapshot(
            client=client,
            device_id=device_id,
            remote_export_dir=remote_export_dir,
            owner_profile=owner_profile,
            mode=mode,
        )
        warnings = list(snapshot.get("warnings") or [])
        if "已自动打开小红书消息页刷新私信" not in warnings:
            warnings.append("已自动打开小红书消息页刷新私信")
        snapshot["warnings"] = warnings
        return snapshot

    @classmethod
    def _extract_device_snapshot(cls, device_payload: dict[str, Any], *, mode: str) -> dict[str, Any]:
        client = None
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        remote_export_dir = f"/sdcard/Download/moyunteng_message_center/{device_payload['id']}_{timestamp}"
        owner_profile = {
            "owner_name": None,
            "owner_user_id": device_payload.get("current_account_uid"),
            "owner_avatar_url": None,
            "owner_avatar_local_path": None,
        }
        conversations: list[dict[str, Any]] = []
        messages: list[dict[str, Any]] = []
        warnings: list[str] = []
        local_files: list[str] = []
        sync_stats: dict[str, Any] = {
            "cache_enabled": True,
            "pref": {"selected": 0, "downloaded": 0, "reused": 0},
            "mmkv": {"selected": 0, "downloaded": 0, "reused": 0},
            "database": {"selected": 0, "downloaded": 0, "reused": 0},
            "external_text": {"selected": 0, "downloaded": 0, "reused": 0},
            "avatar_candidates": {"selected": 0, "downloaded": 0, "reused": 0},
        }
        try:
            if not cls._is_device_api_reachable(device_payload):
                if mode == "full":
                    cached_result = XHSReadonlyScanService.collect_cached_device_artifacts(
                        device_id=int(device_payload["id"]),
                        initial_owner_profile=owner_profile,
                    )
                    snapshot = cls._build_snapshot_from_readonly_result(
                        device_id=int(device_payload["id"]),
                        mode=mode,
                        owner_profile=owner_profile,
                        readonly_result=cached_result,
                    )
                    if snapshot.get("success"):
                        return snapshot
                    warnings.extend(snapshot.get("warnings") or [])
                    owner_profile = snapshot.get("owner_profile") or owner_profile
                    local_files.extend(snapshot.get("local_files") or [])
                    sync_stats = snapshot.get("stats") or sync_stats
                warnings.append("设备接口不可达，已跳过后台扫描")
                return {
                    "success": False,
                    "device_id": device_payload["id"],
                    "mode": mode,
                    "owner_profile": owner_profile,
                    "conversations": conversations,
                    "messages": messages,
                    "warnings": warnings,
                    "local_files": local_files,
                    "stats": sync_stats,
                    "error": "device api unreachable",
                }

            client = cls._build_client(device_payload, mode=mode)
            if mode == "full":
                readonly_result = XHSReadonlyScanService.collect_device_artifacts(
                    client,
                    device_id=int(device_payload["id"]),
                    remote_export_dir=remote_export_dir,
                    initial_owner_profile=owner_profile,
                )
                snapshot = cls._build_snapshot_from_readonly_result(
                    device_id=int(device_payload["id"]),
                    mode=mode,
                    owner_profile=owner_profile,
                    readonly_result=readonly_result,
                    client=client,
                )
                live_has_database_payload = any(
                    str(item.get("source") or "").strip().lower() == "database"
                    for item in (snapshot.get("conversations") or []) + (snapshot.get("messages") or [])
                )
                if not live_has_database_payload or not (snapshot.get("conversations") or snapshot.get("messages")):
                    cached_result = XHSReadonlyScanService.collect_cached_device_artifacts(
                        device_id=int(device_payload["id"]),
                        initial_owner_profile=owner_profile,
                    )
                    cached_snapshot = cls._build_snapshot_from_readonly_result(
                        device_id=int(device_payload["id"]),
                        mode=mode,
                        owner_profile=owner_profile,
                        readonly_result=cached_result,
                    )
                    if cls._snapshot_score(cached_snapshot) > cls._snapshot_score(snapshot):
                        merged_warnings = list(snapshot.get("warnings") or [])
                        if "实时读取未拿到有效私信，已回退使用本地缓存" not in merged_warnings:
                            merged_warnings.append("实时读取未拿到有效私信，已回退使用本地缓存")
                        cached_snapshot["warnings"] = list(dict.fromkeys([*(cached_snapshot.get("warnings") or []), *merged_warnings]))
                        return cached_snapshot
                if not cls._has_readable_message_payload(snapshot):
                    wakeup_snapshot = cls._build_wakeup_database_snapshot(
                        client=client,
                        device_id=int(device_payload["id"]),
                        remote_export_dir=remote_export_dir,
                        owner_profile=snapshot.get("owner_profile") or owner_profile,
                        mode=mode,
                    )
                    if wakeup_snapshot and cls._snapshot_score(wakeup_snapshot) > cls._snapshot_score(snapshot):
                        return wakeup_snapshot
                return snapshot

            quick_snapshot = cls._build_quick_database_snapshot(
                client=client,
                device_id=int(device_payload["id"]),
                remote_export_dir=remote_export_dir,
                owner_profile=owner_profile,
                mode=mode,
            )
            if cls._has_readable_message_payload(quick_snapshot):
                return quick_snapshot

            owner_profile = quick_snapshot.get("owner_profile") or owner_profile
            warnings.extend(quick_snapshot.get("warnings") or [])
            local_files.extend(quick_snapshot.get("local_files") or [])
            sync_stats = quick_snapshot.get("stats") or sync_stats

            notification_text = cls._capture_notifications(client)
            notification_conversations, notification_messages = cls._extract_notification_items(notification_text)
            if notification_conversations or notification_messages:
                wakeup_snapshot = cls._build_wakeup_database_snapshot(
                    client=client,
                    device_id=int(device_payload["id"]),
                    remote_export_dir=remote_export_dir,
                    owner_profile=owner_profile,
                    mode=mode,
                )
                if wakeup_snapshot and cls._has_readable_message_payload(wakeup_snapshot):
                    return wakeup_snapshot
                if wakeup_snapshot:
                    owner_profile = wakeup_snapshot.get("owner_profile") or owner_profile
                    warnings.extend(wakeup_snapshot.get("warnings") or [])
                    local_files.extend(wakeup_snapshot.get("local_files") or [])
                    sync_stats = wakeup_snapshot.get("stats") or sync_stats
            conversations.extend(notification_conversations)
            messages.extend(notification_messages)
            conversations.extend(cls._derive_conversations_from_messages(messages, owner_profile))
            conversations = cls._dedupe_conversations(conversations)
            messages = cls._dedupe_messages(messages)
            return {
                "success": bool(conversations or messages),
                "device_id": device_payload["id"],
                "mode": mode,
                "owner_profile": owner_profile,
                "conversations": conversations,
                "messages": messages,
                "warnings": warnings,
                "local_files": local_files,
                "stats": sync_stats,
            }
        except Exception as exc:
            return {
                "success": False,
                "device_id": device_payload["id"],
                "mode": mode,
                "owner_profile": owner_profile,
                "conversations": conversations,
                "messages": messages,
                "warnings": warnings + [str(exc)],
                "local_files": local_files,
                "stats": sync_stats,
                "error": str(exc),
            }
        finally:
            if client:
                try:
                    client.close()
                except Exception:
                    pass

    @classmethod
    async def _find_related_account(
        cls,
        db: AsyncSession,
        device_id: int,
        owner_profile: dict[str, Any],
        *,
        preferred_account_id: Optional[int] = None,
    ) -> Optional[Account]:
        preferred_account = None
        if preferred_account_id:
            preferred_account = await db.get(Account, int(preferred_account_id))
            if preferred_account and cls._account_matches_owner_profile(preferred_account, owner_profile):
                return preferred_account

        stmt = select(Account).where(Account.device_id == device_id).order_by(Account.updated_at.desc(), Account.id.desc())
        result = await db.execute(stmt)
        accounts = result.scalars().all()
        for account in accounts:
            if cls._account_matches_owner_profile(account, owner_profile):
                return account
        if preferred_account:
            return preferred_account
        if accounts:
            return accounts[0]
        return None

    @classmethod
    async def _persist_device_snapshot(
        cls,
        db: AsyncSession,
        device_payload: dict[str, Any],
        snapshot: dict[str, Any],
    ) -> dict[str, Any]:
        device_id = int(device_payload["id"])
        owner_profile = snapshot.get("owner_profile") or {}
        account = await cls._find_related_account(
            db,
            device_id,
            owner_profile,
            preferred_account_id=cls._parse_int(device_payload.get("current_account_id"), 0) or None,
        )
        account_id = account.id if account else None
        account_display_name = (account.display_name or account.nickname) if account else None
        account_owner_user_id = account.xhs_user_id if account else None
        account_avatar_url = account.avatar_url if account else None
        account_avatar_local_path = account.avatar_local_path if account else None

        conversation_items = list(snapshot.get("conversations") or [])
        message_items = list(snapshot.get("messages") or [])
        identity_display_names = await cls._load_identity_display_names(
            db,
            owner_profile=owner_profile,
            conversation_items=conversation_items,
            message_items=message_items,
            account=account,
        )
        resolved_owner_name = cls._resolve_identity_display_name(
            owner_profile.get("owner_user_id") or owner_profile.get("owner_red_id"),
            owner_profile.get("owner_name"),
            identity_display_names,
            fallback_name=account_display_name,
        )
        if resolved_owner_name:
            owner_profile["owner_name"] = resolved_owner_name
            owner_identities = cls._owner_identity_candidates(owner_profile)
            if owner_identities:
                await db.execute(
                    update(XHSConversation)
                    .where(
                        XHSConversation.device_id == device_id,
                        XHSConversation.owner_user_id.in_(owner_identities),
                    )
                    .values(owner_name=resolved_owner_name)
                )
                await db.execute(
                    update(XHSConversation)
                    .where(XHSConversation.peer_user_id.in_(owner_identities))
                    .values(peer_name=resolved_owner_name, title=resolved_owner_name)
                )
                await db.execute(
                    update(XHSMessage)
                    .where(XHSMessage.sender_user_id.in_(owner_identities))
                    .values(sender_name=resolved_owner_name)
                )

        for item in conversation_items:
            resolved_conversation_owner_name = cls._resolve_identity_display_name(
                item.get("owner_user_id") or owner_profile.get("owner_user_id"),
                item.get("owner_name"),
                identity_display_names,
                fallback_name=owner_profile.get("owner_name") or account_display_name,
            )
            if resolved_conversation_owner_name:
                item["owner_name"] = resolved_conversation_owner_name
            resolved_peer_name = cls._resolve_identity_display_name(
                item.get("peer_user_id"),
                item.get("peer_name"),
                identity_display_names,
                fallback_name=item.get("title"),
            )
            if resolved_peer_name:
                item["peer_name"] = resolved_peer_name
            item["title"] = (
                item.get("peer_name")
                or cls._clean_text(item.get("title"), max_length=255)
                or item.get("peer_user_id")
                or item.get("conversation_key")
            )

        visible_conversation_keys: set[str] = set()
        filtered_conversations: list[dict[str, Any]] = []
        for item in conversation_items:
            if cls._is_placeholder_notification_conversation(item) or cls._is_non_private_database_conversation(item):
                continue
            filtered_conversations.append(item)
            conversation_key = str(item.get("conversation_key") or "").strip()
            if conversation_key:
                visible_conversation_keys.add(conversation_key)
        conversation_items = filtered_conversations
        if visible_conversation_keys:
            message_items = [
                item
                for item in message_items
                if (
                    str(item.get("source") or "").strip().lower() != "notification"
                    or str(item.get("conversation_key") or "").strip() in visible_conversation_keys
                    or cls._has_display_text(item.get("content_text"))
                )
            ]
        else:
            message_items = [
                item
                for item in message_items
                if str(item.get("source") or "").strip().lower() != "notification"
            ]
        conversation_name_map = {
            str(item.get("conversation_key") or "").strip(): item
            for item in conversation_items
            if item.get("conversation_key")
        }
        for item in message_items:
            conversation = conversation_name_map.get(str(item.get("conversation_key") or "").strip())
            if item.get("is_incoming", True):
                resolved_sender_name = cls._resolve_identity_display_name(
                    item.get("sender_user_id"),
                    item.get("sender_name"),
                    identity_display_names,
                    fallback_name=(conversation or {}).get("peer_name") or (conversation or {}).get("title"),
                )
                if resolved_sender_name:
                    item["sender_name"] = resolved_sender_name
            else:
                item["sender_name"] = cls._resolve_outgoing_sender_name(
                    item.get("sender_name") or item.get("sender_user_id"),
                    owner_profile,
                    fallback_name=account_display_name,
                )
        conversation_keys = [str(item.get("conversation_key") or "").strip() for item in conversation_items if item.get("conversation_key")]
        has_database_snapshot = any(str(item.get("source") or "") == "database" for item in conversation_items) or any(
            str(item.get("source") or "") == "database" for item in message_items
        )

        if has_database_snapshot:
            await db.execute(
                text(
                    """
                    DELETE FROM xhs_messages
                    WHERE device_id = :device_id
                      AND (
                        lower(conversation_key) LIKE 'eventnotification@%'
                        OR lower(conversation_key) LIKE 'stranger@%'
                        OR lower(conversation_key) LIKE 'strangers@%'
                        OR json_extract(metadata_json, '$.table') = 'prdownloader'
                        OR json_extract(metadata_json, '$.database') = 'prdownloader.db'
                      )
                    """
                ),
                {"device_id": device_id},
            )
            await db.execute(
                text(
                    """
                    DELETE FROM xhs_conversations
                    WHERE device_id = :device_id
                      AND (
                        lower(conversation_key) LIKE 'eventnotification@%'
                        OR lower(conversation_key) LIKE 'stranger@%'
                        OR lower(conversation_key) LIKE 'strangers@%'
                        OR json_extract(metadata_json, '$.table') = 'prdownloader'
                        OR json_extract(metadata_json, '$.database') = 'prdownloader.db'
                      )
                    """
                ),
                {"device_id": device_id},
            )

        if snapshot.get("mode") == "full" and has_database_snapshot and conversation_keys:
            await db.execute(
                delete(XHSMessage).where(
                    XHSMessage.device_id == device_id,
                    XHSMessage.source == "notification",
                    ~XHSMessage.conversation_key.in_(conversation_keys),
                )
            )
            await db.execute(
                delete(XHSConversation).where(
                    XHSConversation.device_id == device_id,
                    XHSConversation.source == "notification",
                    ~XHSConversation.conversation_key.in_(conversation_keys),
                )
            )

        existing_conversations: dict[str, XHSConversation] = {}
        if conversation_keys:
            result = await db.execute(
                select(XHSConversation).where(
                    XHSConversation.device_id == device_id,
                    XHSConversation.conversation_key.in_(conversation_keys),
                )
            )
            existing_conversations = {row.conversation_key: row for row in result.scalars().all()}

        for item in conversation_items:
            conversation_key = str(item.get("conversation_key") or "").strip()
            if not conversation_key:
                continue
            record = existing_conversations.get(conversation_key)
            if not record:
                record = XHSConversation(device_id=device_id, conversation_key=conversation_key)
                db.add(record)
                existing_conversations[conversation_key] = record
            record.account_id = account_id
            record.source = str(item.get("source") or record.source or "database")
            record.owner_user_id = item.get("owner_user_id") or owner_profile.get("owner_user_id") or account_owner_user_id
            record.owner_name = item.get("owner_name") or owner_profile.get("owner_name") or account_display_name
            owner_avatar_url = item.get("owner_avatar_url") or owner_profile.get("owner_avatar_url") or account_avatar_url
            owner_avatar_local_path = item.get("owner_avatar_local_path") or owner_profile.get("owner_avatar_local_path") or account_avatar_local_path
            cached_owner_avatar_url, cached_owner_avatar_local_path = cls._cache_remote_avatar(owner_avatar_url)
            final_owner_avatar_url = cached_owner_avatar_url or owner_avatar_url
            final_owner_avatar_local_path = cached_owner_avatar_local_path or owner_avatar_local_path
            if final_owner_avatar_url or final_owner_avatar_local_path:
                record.owner_avatar_url = final_owner_avatar_url or record.owner_avatar_url
                record.owner_avatar_local_path = final_owner_avatar_local_path or record.owner_avatar_local_path
            elif cls._is_local_avatar_candidate_path(record.owner_avatar_url) or cls._is_local_avatar_candidate_path(record.owner_avatar_local_path):
                record.owner_avatar_url = None
                record.owner_avatar_local_path = None
            record.peer_user_id = item.get("peer_user_id")
            record.peer_name = item.get("peer_name")
            peer_avatar_url = item.get("peer_avatar_url")
            peer_avatar_local_path = item.get("peer_avatar_local_path")
            cached_peer_avatar_url, cached_peer_avatar_local_path = cls._cache_remote_avatar(peer_avatar_url)
            record.peer_avatar_url = cached_peer_avatar_url or peer_avatar_url or record.peer_avatar_url
            record.peer_avatar_local_path = cached_peer_avatar_local_path or peer_avatar_local_path or record.peer_avatar_local_path
            record.title = item.get("title") or item.get("peer_name") or item.get("peer_user_id") or conversation_key
            incoming_unread_count = max(cls._parse_int(item.get("unread_count"), 0), 0)
            if incoming_unread_count > 0 and cls._web_read_covers_snapshot_unread(
                record.metadata_json,
                last_message_at=item.get("last_message_at"),
                last_message_text=item.get("last_message_text"),
            ):
                incoming_unread_count = 0
            record.unread_count = incoming_unread_count
            record.last_message_text = item.get("last_message_text")
            record.last_message_at = cls._parse_datetime(item.get("last_message_at"))
            record.last_synced_at = cls._now()
            record.metadata_json = cls._merge_web_read_metadata(item.get("metadata_json"), record.metadata_json)

        await db.flush()

        existing_messages: dict[tuple[str, str], XHSMessage] = {}
        if message_items:
            message_keys = [
                (str(item.get("conversation_key") or "").strip(), str(item.get("message_key") or "").strip())
                for item in message_items
                if item.get("conversation_key") and item.get("message_key")
            ]
            if message_keys:
                conversation_key_set = sorted({key for key, _ in message_keys if key})
                message_key_set = {(key, message_key) for key, message_key in message_keys if key and message_key}
                result = await db.execute(
                    select(XHSMessage).where(
                        XHSMessage.device_id == device_id,
                        XHSMessage.conversation_key.in_(conversation_key_set),
                    )
                )
                existing_message_rows = result.scalars().all()
                if snapshot.get("mode") == "full" and has_database_snapshot:
                    for row in existing_message_rows:
                        if (
                            str(row.source or "").strip().lower() == "database"
                            and (row.conversation_key, row.message_key) not in message_key_set
                        ):
                            await db.delete(row)
                            continue
                        existing_messages[(row.conversation_key, row.message_key)] = row
                    await db.flush()
                else:
                    for row in existing_message_rows:
                        existing_messages[(row.conversation_key, row.message_key)] = row

        inserted_messages = 0
        for item in message_items:
            conversation_key = str(item.get("conversation_key") or "").strip()
            if not conversation_key:
                continue
            message_key = str(item.get("message_key") or "").strip()
            if not message_key:
                message_key = cls._stable_hash(conversation_key, item.get("sender_name"), item.get("content_text"), item.get("sent_at"))
            record = existing_messages.get((conversation_key, message_key))
            if not record:
                record = XHSMessage(device_id=device_id, conversation_key=conversation_key, message_key=message_key)
                db.add(record)
                existing_messages[(conversation_key, message_key)] = record
                inserted_messages += 1
            record.conversation_id = existing_conversations.get(conversation_key).id if existing_conversations.get(conversation_key) else None
            record.account_id = account_id
            record.source = str(item.get("source") or record.source or "database")
            record.is_incoming = bool(item.get("is_incoming", True))
            record.sender_user_id = item.get("sender_user_id") or (account_owner_user_id if not record.is_incoming else None)
            if record.is_incoming:
                record.sender_name = item.get("sender_name")
            else:
                record.sender_name = cls._resolve_outgoing_sender_name(
                    item.get("sender_name") or record.sender_user_id,
                    owner_profile,
                    fallback_name=account_display_name,
                )
            sender_avatar_url = item.get("sender_avatar_url") or (account_avatar_url if not record.is_incoming else None)
            sender_avatar_local_path = item.get("sender_avatar_local_path") or (account_avatar_local_path if not record.is_incoming else None)
            cached_sender_avatar_url, cached_sender_avatar_local_path = cls._cache_remote_avatar(sender_avatar_url)
            record.sender_avatar_url = cached_sender_avatar_url or sender_avatar_url or record.sender_avatar_url
            record.sender_avatar_local_path = cached_sender_avatar_local_path or sender_avatar_local_path or record.sender_avatar_local_path
            record.message_type = str(item.get("message_type") or "text")
            record.content_text = item.get("content_text")
            record.sent_at = cls._parse_datetime(item.get("sent_at"))
            record.metadata_json = item.get("metadata_json") or {}

        await db.commit()
        return {
            "device_id": device_id,
            "device_name": device_payload.get("device_name"),
            "account_id": account_id,
            "conversation_count": len(conversation_items),
            "conversation_ids": sorted(
                {
                    int(record.id)
                    for record in existing_conversations.values()
                    if getattr(record, "id", None) is not None
                }
            ),
            "message_count": len(message_items),
            "inserted_messages": inserted_messages,
            "warnings": snapshot.get("warnings") or [],
            "stats": snapshot.get("stats") or {},
            "local_files": snapshot.get("local_files") or [],
            "owner_profile": owner_profile,
            "success": not bool(snapshot.get("error")),
            "error": snapshot.get("error"),
        }

    @classmethod
    async def _load_target_devices(
        cls,
        device_id: Optional[int] = None,
        *,
        device_ids: Optional[Iterable[int]] = None,
    ) -> list[dict[str, Any]]:
        async with AsyncSessionLocal() as db:
            normalized_device_ids = sorted(
                {
                    int(item)
                    for item in (device_ids or [])
                    if str(item or "").strip().isdigit() and int(item) > 0
                }
            )
            if normalized_device_ids:
                result = await db.execute(select(Device).where(Device.id.in_(normalized_device_ids)))
                devices = result.scalars().all()
            elif device_id is not None:
                result = await db.execute(select(Device).where(Device.id == device_id))
                devices = result.scalars().all()
            else:
                devices = await DeviceManager.resolve_active_runtime_devices(db)
                if not devices:
                    result = await db.execute(select(Device))
                    devices = result.scalars().all()

            account_lookup: dict[int, Account] = {}
            account_result = await db.execute(select(Account))
            for account in account_result.scalars().all():
                if account.id is not None:
                    account_lookup[account.id] = account

            runtime_device_ids = (
                {int(device.id) for device in devices if getattr(device, "id", None) is not None}
                if device_id is None and not normalized_device_ids
                else set()
            )
            selected: list[dict[str, Any]] = []
            for device in devices:
                if device_id is None and not normalized_device_ids and not DeviceManager.is_managed_device_record(device):
                    continue
                runtime_confirmed = bool(device.id is not None and int(device.id) in runtime_device_ids)
                if (
                    device_id is None
                    and not normalized_device_ids
                    and not runtime_confirmed
                    and device.status not in {DeviceStatus.ONLINE, DeviceStatus.BUSY}
                ):
                    continue
                current_account = account_lookup.get(device.current_account_id) if device.current_account_id else None
                selected.append(
                    {
                        "id": device.id,
                        "device_id": device.device_id,
                        "device_name": device.device_name,
                        "ip_address": device.ip_address,
                        "port": device.port,
                        "api_version": device.api_version,
                        "v3_bridged_mode": bool(getattr(device, "v3_bridged_mode", False)),
                        "status": "online" if runtime_confirmed else getattr(device.status, "value", str(device.status)).lower(),
                        "current_account_id": device.current_account_id,
                        "current_account_name": (current_account.display_name or current_account.nickname) if current_account else None,
                        "current_account_uid": current_account.xhs_user_id if current_account else None,
                    }
                )
            return selected

    @classmethod
    def serialize_sync_run(cls, run: Optional[XHSMessageSyncRun]) -> Optional[dict[str, Any]]:
        if not run:
            return None
        return {
            "id": run.id,
            "device_id": run.device_id,
            "mode": run.mode,
            "status": run.status,
            "summary": run.summary,
            "stats_json": run.stats_json or {},
            "started_at": run.started_at,
            "finished_at": run.finished_at,
        }

    @classmethod
    def serialize_conversation(cls, conversation: XHSConversation, *, device: Optional[Device] = None) -> dict[str, Any]:
        owner_avatar_url, owner_avatar_local_path = cls._normalize_public_avatar_ref(
            conversation.owner_avatar_url,
            conversation.owner_avatar_local_path,
        )
        peer_avatar_url, peer_avatar_local_path = cls._normalize_public_avatar_ref(
            conversation.peer_avatar_url,
            conversation.peer_avatar_local_path,
        )
        return {
            "id": conversation.id,
            "device_id": conversation.device_id,
            "account_id": conversation.account_id,
            "source": conversation.source,
            "conversation_key": conversation.conversation_key,
            "owner_user_id": conversation.owner_user_id,
            "owner_name": conversation.owner_name,
            "owner_avatar_url": owner_avatar_url,
            "owner_avatar_local_path": owner_avatar_local_path,
            "peer_user_id": conversation.peer_user_id,
            "peer_name": conversation.peer_name,
            "peer_avatar_url": peer_avatar_url,
            "peer_avatar_local_path": peer_avatar_local_path,
            "title": conversation.title,
            "unread_count": conversation.unread_count or 0,
            "last_message_text": conversation.last_message_text,
            "last_message_at": conversation.last_message_at,
            "last_synced_at": conversation.last_synced_at,
            "metadata_json": conversation.metadata_json or {},
            "device_name": device.device_name if device else None,
            "device_status": getattr(device.status, "value", str(device.status)).lower() if device else None,
            "device_ip_address": device.ip_address if device else None,
        }

    @classmethod
    def serialize_message(cls, message: XHSMessage) -> dict[str, Any]:
        sender_avatar_url, sender_avatar_local_path = cls._normalize_public_avatar_ref(
            message.sender_avatar_url,
            message.sender_avatar_local_path,
        )
        return {
            "id": message.id,
            "conversation_id": message.conversation_id,
            "device_id": message.device_id,
            "account_id": message.account_id,
            "source": message.source,
            "conversation_key": message.conversation_key,
            "message_key": message.message_key,
            "sender_user_id": message.sender_user_id,
            "sender_name": message.sender_name,
            "sender_avatar_url": sender_avatar_url,
            "sender_avatar_local_path": sender_avatar_local_path,
            "is_incoming": bool(message.is_incoming),
            "message_type": message.message_type or "text",
            "content_text": message.content_text,
            "sent_at": message.sent_at,
            "metadata_json": message.metadata_json or {},
        }

    @classmethod
    async def get_latest_sync_run(cls, db: AsyncSession) -> Optional[dict[str, Any]]:
        result = await db.execute(select(XHSMessageSyncRun).order_by(XHSMessageSyncRun.started_at.desc()).limit(1))
        return cls.serialize_sync_run(result.scalars().first())

    @classmethod
    async def list_conversations(
        cls,
        db: AsyncSession,
        *,
        device_id: Optional[int] = None,
        unread_only: bool = False,
        limit: Optional[int] = 200,
    ) -> list[dict[str, Any]]:
        query = select(XHSConversation, Device).join(Device, Device.id == XHSConversation.device_id)
        if device_id is not None:
            query = query.where(XHSConversation.device_id == device_id)
        else:
            active_device_ids = await DeviceManager.resolve_active_runtime_device_ids(db)
            if active_device_ids:
                query = query.where(XHSConversation.device_id.in_(active_device_ids))
        if unread_only:
            query = query.where(XHSConversation.unread_count > 0)
        query = query.order_by(
            XHSConversation.last_message_at.is_(None),
            XHSConversation.last_message_at.desc(),
            XHSConversation.updated_at.desc(),
        )
        result = await db.execute(query)
        rows = result.all()
        conversations = cls._filter_display_conversations(
            [cls.serialize_conversation(conversation, device=device) for conversation, device in rows]
        )
        if limit is not None:
            return conversations[:limit]
        return conversations

    @classmethod
    async def get_conversation_messages(
        cls,
        db: AsyncSession,
        conversation_id: int,
        *,
        limit: int = 200,
    ) -> tuple[Optional[dict[str, Any]], list[dict[str, Any]]]:
        result = await db.execute(
            select(XHSConversation, Device)
            .join(Device, Device.id == XHSConversation.device_id)
            .where(XHSConversation.id == conversation_id)
        )
        row = result.first()
        if not row:
            return None, []
        conversation, device = row
        message_result = await db.execute(
            select(XHSMessage)
            .where(XHSMessage.conversation_id == conversation_id)
            .order_by(XHSMessage.sent_at.desc(), XHSMessage.id.desc())
            .limit(limit)
        )
        messages = list(reversed([cls.serialize_message(item) for item in message_result.scalars().all()]))
        return cls.serialize_conversation(conversation, device=device), messages

    @classmethod
    async def mark_conversation_read(
        cls,
        db: AsyncSession,
        conversation_id: int,
    ) -> Optional[dict[str, Any]]:
        result = await db.execute(
            select(XHSConversation, Device)
            .join(Device, Device.id == XHSConversation.device_id)
            .where(XHSConversation.id == conversation_id)
        )
        row = result.first()
        if not row:
            return None
        conversation, device = row
        previous_unread_count = max(cls._parse_int(conversation.unread_count, 0), 0)
        changed = previous_unread_count > 0
        metadata = dict(conversation.metadata_json or {})
        metadata.update(
            {
                "web_read_at": cls._now().isoformat(),
                "web_read_last_message_at": conversation.last_message_at.isoformat() if conversation.last_message_at else None,
                "web_read_last_message_text": cls._clean_text(conversation.last_message_text, max_length=1000) or "",
            }
        )
        conversation.metadata_json = metadata
        conversation.unread_count = 0
        conversation.updated_at = cls._now()
        await db.flush()
        return {
            "success": True,
            "changed": changed,
            "previous_unread_count": previous_unread_count,
            "conversation": cls.serialize_conversation(conversation, device=device),
        }

    @classmethod
    async def get_overview(cls, db: AsyncSession, *, conversation_limit: int = 100) -> dict[str, Any]:
        active_device_ids = await DeviceManager.resolve_active_runtime_device_ids(db)
        conversation_result = await db.execute(select(XHSConversation, Device).join(Device, Device.id == XHSConversation.device_id))
        all_conversation_rows = conversation_result.all()
        serialized_conversations = [
            cls.serialize_conversation(conversation, device=device)
            for conversation, device in all_conversation_rows
        ]
        if active_device_ids:
            serialized_conversations = [
                item for item in serialized_conversations
                if cls._parse_int(item.get("device_id"), 0) in active_device_ids
            ]
        visible_conversations = cls._filter_display_conversations(serialized_conversations)
        visible_conversation_ids = [int(item["id"]) for item in visible_conversations if item.get("id") is not None]
        total_conversations = len(visible_conversations)
        unread_conversations = len([item for item in visible_conversations if cls._parse_int(item.get("unread_count"), 0) > 0])
        unread_messages = sum(max(cls._parse_int(item.get("unread_count"), 0), 0) for item in visible_conversations)
        real_conversations = len([item for item in visible_conversations if str(item.get("source") or "").strip().lower() == "database"])
        notification_conversations = len(
            [item for item in visible_conversations if str(item.get("source") or "").strip().lower() == "notification"]
        )
        hidden_conversations = max(len(serialized_conversations) - len(visible_conversations), 0)
        synced_device_ids = {
            int(item["device_id"])
            for item in visible_conversations
            if item.get("device_id") is not None
        }
        synced_devices = len(synced_device_ids)
        latest_message_at = None
        for item in visible_conversations:
            candidate = cls._parse_datetime(item.get("last_message_at"))
            if candidate and (latest_message_at is None or candidate > latest_message_at):
                latest_message_at = candidate

        if visible_conversation_ids:
            total_messages = cls._parse_int(
                (
                    await db.execute(
                        select(func.count()).select_from(XHSMessage).where(XHSMessage.conversation_id.in_(visible_conversation_ids))
                    )
                ).scalar()
                or 0
            )
        else:
            total_messages = 0

        if visible_conversation_ids:
            message_source_result = await db.execute(
                select(XHSMessage.source, func.count())
                .where(XHSMessage.conversation_id.in_(visible_conversation_ids))
                .group_by(XHSMessage.source)
            )
            message_source_counts = {
                str(source or "").strip().lower(): int(count or 0)
                for source, count in message_source_result.all()
            }
        else:
            message_source_counts = {}
        real_messages = message_source_counts.get("database", 0)
        notification_messages = message_source_counts.get("notification", 0)

        device_result = await db.execute(select(Device))
        devices = [
            device
            for device in device_result.scalars().all()
            if (
                active_device_ids
                and device.id in active_device_ids
            ) or (
                not active_device_ids
                and (
                    DeviceManager.is_managed_device_record(device)
                    or (device.id in synced_device_ids)
                    or (getattr(device, "ip_address", None) and getattr(device, "port", None))
                )
            )
        ]
        online_devices = len([device for device in devices if device.status in {DeviceStatus.ONLINE, DeviceStatus.BUSY}])

        account_lookup: dict[int, Account] = {}
        account_result = await db.execute(select(Account))
        for account in account_result.scalars().all():
            if account.id is not None:
                account_lookup[account.id] = account

        profile_lookup: dict[int, dict[str, Any]] = {}
        best_conversation_by_device = cls._best_device_profile_conversation(visible_conversations)
        for device_id, conversation in best_conversation_by_device.items():
            profile_name = conversation.get("owner_name")
            profile_user_id = conversation.get("owner_user_id")
            profile_avatar_url, profile_avatar_local_path = cls._normalize_public_avatar_ref(
                conversation.get("owner_avatar_url"),
                conversation.get("owner_avatar_local_path"),
            )
            if profile_name or profile_user_id or profile_avatar_url or profile_avatar_local_path:
                profile_lookup[device_id] = {
                    "profile_name": profile_name,
                    "profile_user_id": profile_user_id,
                    "profile_avatar_url": profile_avatar_url,
                    "profile_avatar_local_path": profile_avatar_local_path,
                }

        overview_devices = []
        for device in devices:
            current_account = account_lookup.get(device.current_account_id) if device.current_account_id else None
            profile = dict(profile_lookup.get(device.id) or {})
            current_account_uid = current_account.xhs_user_id if current_account else None
            profile_user_id = profile.get("profile_user_id")
            if current_account_uid and profile_user_id and str(profile_user_id).strip() != str(current_account_uid).strip():
                profile = {}
            current_account_avatar_url, current_account_avatar_local_path = cls._normalize_public_avatar_ref(
                getattr(current_account, "avatar_url", None) if current_account else None,
                getattr(current_account, "avatar_local_path", None) if current_account else None,
            )
            overview_devices.append(
                {
                    "id": device.id,
                    "device_name": device.device_name,
                    "status": getattr(device.status, "value", str(device.status)).lower(),
                    "ip_address": device.ip_address,
                    "port": device.port,
                    "api_version": device.api_version,
                    "current_account_id": device.current_account_id,
                    "current_account_name": (current_account.display_name or current_account.nickname) if current_account else profile.get("profile_name"),
                    "current_account_uid": current_account.xhs_user_id if current_account else profile.get("profile_user_id"),
                    "current_account_avatar_url": current_account_avatar_url,
                    "current_account_avatar_local_path": current_account_avatar_local_path,
                    "profile_name": profile.get("profile_name"),
                    "profile_user_id": profile.get("profile_user_id"),
                    "profile_avatar_url": profile.get("profile_avatar_url"),
                    "profile_avatar_local_path": profile.get("profile_avatar_local_path"),
                }
            )

        return {
            "summary": {
                "total_conversations": total_conversations,
                "total_messages": total_messages,
                "unread_conversations": unread_conversations,
                "unread_messages": unread_messages,
                "real_conversations": real_conversations,
                "real_messages": real_messages,
                "notification_conversations": notification_conversations,
                "notification_messages": notification_messages,
                "hidden_conversations": hidden_conversations,
                "synced_devices": synced_devices,
                "online_devices": online_devices,
                "latest_message_at": latest_message_at,
            },
            "latest_sync": await cls.get_latest_sync_run(db),
            "conversations": visible_conversations[:conversation_limit],
            "devices": overview_devices,
        }

    @classmethod
    async def _collect_snapshots(
        cls,
        devices: list[dict[str, Any]],
        *,
        mode: str,
    ) -> list[dict[str, Any]]:
        if not devices:
            return []

        settings = get_settings()
        if mode == "full":
            concurrency = 1
        else:
            concurrency = max(
                1,
                min(
                    len(devices),
                    int(getattr(settings, "XHS_MESSAGE_REALTIME_MAX_CONCURRENCY", 6) or 6),
                ),
            )

        if concurrency <= 1:
            snapshots: list[dict[str, Any]] = []
            for device_payload in devices:
                snapshot = await asyncio.to_thread(cls._extract_device_snapshot, device_payload, mode=mode)
                snapshots.append(snapshot)
            return snapshots

        semaphore = asyncio.Semaphore(concurrency)
        snapshots: list[Optional[dict[str, Any]]] = [None] * len(devices)

        async def worker(index: int, device_payload: dict[str, Any]) -> None:
            async with semaphore:
                snapshots[index] = await asyncio.to_thread(cls._extract_device_snapshot, device_payload, mode=mode)

        await asyncio.gather(*(worker(index, device_payload) for index, device_payload in enumerate(devices)))
        return [snapshot or {} for snapshot in snapshots]

    @classmethod
    async def _build_realtime_state(
        cls,
        db: AsyncSession,
        *,
        device_ids: Optional[Iterable[int]] = None,
    ) -> dict[str, Any]:
        normalized_device_ids = sorted(
            {
                int(item)
                for item in (device_ids or [])
                if str(item or "").strip().isdigit() and int(item) > 0
            }
        )

        conversation_query = select(XHSConversation)
        if normalized_device_ids:
            conversation_query = conversation_query.where(XHSConversation.device_id.in_(normalized_device_ids))
        conversation_query = conversation_query.order_by(
            XHSConversation.device_id.asc(),
            XHSConversation.id.asc(),
        )
        conversation_rows = (await db.execute(conversation_query)).scalars().all()

        serialized_conversations: list[dict[str, Any]] = []
        unread_messages = 0
        latest_message_at: Optional[datetime] = None
        for conversation in conversation_rows:
            last_message_at = cls._parse_datetime(conversation.last_message_at)
            serialized_conversations.append(
                {
                    "id": int(conversation.id),
                    "device_id": int(conversation.device_id),
                    "account_id": int(conversation.account_id) if conversation.account_id is not None else None,
                    "source": str(conversation.source or ""),
                    "conversation_key": str(conversation.conversation_key or ""),
                    "owner_user_id": str(conversation.owner_user_id or ""),
                    "peer_user_id": str(conversation.peer_user_id or ""),
                    "unread_count": max(cls._parse_int(conversation.unread_count, 0), 0),
                    "last_message_at": last_message_at.isoformat() if last_message_at else None,
                    "last_message_text": cls._clean_text(conversation.last_message_text, max_length=300) or "",
                }
            )
            unread_messages += max(cls._parse_int(conversation.unread_count, 0), 0)
            if last_message_at and (latest_message_at is None or last_message_at > latest_message_at):
                latest_message_at = last_message_at

        device_query = select(Device)
        if normalized_device_ids:
            device_query = device_query.where(Device.id.in_(normalized_device_ids))
        device_query = device_query.order_by(Device.id.asc())
        device_rows = (await db.execute(device_query)).scalars().all()
        serialized_devices = [
            {
                "id": int(device.id),
                "current_account_id": int(device.current_account_id) if device.current_account_id is not None else None,
                "device_name": str(device.device_name or ""),
                "status": str(getattr(device.status, "value", device.status) or ""),
            }
            for device in device_rows
        ]

        fingerprint_payload = {
            "devices": serialized_devices,
            "conversations": serialized_conversations,
        }
        fingerprint = hashlib.sha256(
            json.dumps(fingerprint_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()

        return {
            "fingerprint": fingerprint,
            "device_ids": [int(device["id"]) for device in serialized_devices],
            "conversation_ids": [int(item["id"]) for item in serialized_conversations],
            "conversation_count": len(serialized_conversations),
            "unread_messages": unread_messages,
            "latest_message_at": latest_message_at.isoformat() if latest_message_at else None,
        }

    @classmethod
    async def _last_full_sync_by_device_id(
        cls,
        db: AsyncSession,
        device_ids: Iterable[int],
    ) -> dict[int, datetime]:
        normalized_device_ids = sorted(
            {
                int(item)
                for item in device_ids
                if str(item or "").strip().isdigit() and int(item) > 0
            }
        )
        if not normalized_device_ids:
            return {}

        result = await db.execute(
            select(XHSMessageSyncRun)
            .where(
                or_(
                    XHSMessageSyncRun.device_id.in_(normalized_device_ids),
                    XHSMessageSyncRun.device_id.is_(None),
                ),
                XHSMessageSyncRun.mode == "full",
                XHSMessageSyncRun.status.in_(["success", "partial"]),
            )
            .order_by(XHSMessageSyncRun.finished_at.desc(), XHSMessageSyncRun.id.desc())
        )
        latest_by_device_id: dict[int, datetime] = {}
        for run in result.scalars().all():
            finished_at = cls._parse_datetime(run.finished_at) or cls._parse_datetime(run.started_at)
            if not finished_at:
                continue

            if run.device_id is not None:
                current_device_id = int(run.device_id)
                if current_device_id in normalized_device_ids and current_device_id not in latest_by_device_id:
                    latest_by_device_id[current_device_id] = finished_at
                continue

            stats = run.stats_json or {}
            run_device_ids: set[int] = set()
            for item in stats.get("devices") or []:
                current_device_id = cls._parse_int(item.get("device_id"), 0)
                if current_device_id > 0 and not str(item.get("error") or "").strip():
                    run_device_ids.add(current_device_id)
            if not run_device_ids:
                for item in stats.get("requested_device_ids") or []:
                    current_device_id = cls._parse_int(item, 0)
                    if current_device_id > 0:
                        run_device_ids.add(current_device_id)

            for current_device_id in sorted(run_device_ids):
                if current_device_id in normalized_device_ids and current_device_id not in latest_by_device_id:
                    latest_by_device_id[current_device_id] = finished_at
        return latest_by_device_id

    @classmethod
    async def _select_due_full_sync_device_ids(
        cls,
        *,
        device_id: Optional[int] = None,
        device_ids: Optional[Iterable[int]] = None,
        max_age_seconds: Optional[int] = None,
        force: bool = False,
    ) -> list[int]:
        settings = get_settings()
        if not getattr(settings, "XHS_MESSAGE_FULL_SYNC_ENABLED", True):
            return []

        max_age = max(
            int(
                max_age_seconds
                or getattr(settings, "XHS_MESSAGE_FULL_SYNC_MAX_AGE_SECONDS", 300)
                or 300
            ),
            60,
        )
        cooldown_seconds = max(
            int(getattr(settings, "XHS_MESSAGE_FULL_SYNC_COOLDOWN_SECONDS", 120) or 120),
            30,
        )
        urgent_cooldown_seconds = max(
            int(getattr(settings, "XHS_MESSAGE_FULL_SYNC_URGENT_COOLDOWN_SECONDS", 15) or 15),
            5,
        )
        effective_cooldown_seconds = urgent_cooldown_seconds if force else cooldown_seconds
        max_devices = max(
            int(getattr(settings, "XHS_MESSAGE_FULL_SYNC_MAX_DEVICES_PER_RUN", 2) or 2),
            1,
        )
        stale_before = cls._now() - timedelta(seconds=max_age)
        now_monotonic = cls._monotonic()
        normalized_device_ids = sorted(
            {
                int(item)
                for item in (device_ids or [])
                if str(item or "").strip().isdigit() and int(item) > 0
            }
        )

        async with AsyncSessionLocal() as db:
            if normalized_device_ids:
                devices = (await db.execute(select(Device).where(Device.id.in_(normalized_device_ids)))).scalars().all()
            elif device_id is not None:
                devices = (await db.execute(select(Device).where(Device.id == int(device_id)))).scalars().all()
            else:
                devices = await DeviceManager.resolve_active_runtime_devices(db)
            device_ids = [
                int(device.id)
                for device in devices
                if getattr(device, "id", None) is not None
                and getattr(device, "ip_address", None)
                and getattr(device, "port", None)
            ]
            latest_full_sync = await cls._last_full_sync_by_device_id(db, device_ids)

        due: list[int] = []
        for current_device_id in device_ids:
            last_started_at = cls._full_sync_last_started_at.get(int(current_device_id))
            if last_started_at and (now_monotonic - last_started_at) < effective_cooldown_seconds:
                continue
            last_synced_at = latest_full_sync.get(int(current_device_id))
            if force or last_synced_at is None or last_synced_at < stale_before:
                due.append(int(current_device_id))

        return due[:max_devices]

    @classmethod
    async def _run_full_sync_queue(cls) -> None:
        while True:
            async with cls._full_sync_lock:
                if not cls._full_sync_pending_device_ids:
                    cls._full_sync_task = None
                    return
                settings = get_settings()
                max_devices = max(
                    int(getattr(settings, "XHS_MESSAGE_FULL_SYNC_MAX_DEVICES_PER_RUN", 2) or 2),
                    1,
                )
                device_ids = sorted(cls._full_sync_pending_device_ids)[:max_devices]
                cls._full_sync_pending_device_ids.difference_update(device_ids)
                now = cls._monotonic()
                for device_id in device_ids:
                    cls._full_sync_last_started_at[int(device_id)] = now

            try:
                await cls.run_sync(device_ids=device_ids, mode="full", trigger="auto_full")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("私信完整自动同步失败 device_ids={}: {}", device_ids, exc)

    @classmethod
    async def schedule_full_sync(
        cls,
        *,
        device_id: Optional[int] = None,
        device_ids: Optional[Iterable[int]] = None,
        max_age_seconds: Optional[int] = None,
        force: bool = False,
    ) -> list[int]:
        due_device_ids = await cls._select_due_full_sync_device_ids(
            device_id=device_id,
            device_ids=device_ids,
            max_age_seconds=max_age_seconds,
            force=force,
        )
        if not due_device_ids:
            return []

        async with cls._full_sync_lock:
            cls._full_sync_pending_device_ids.update(int(item) for item in due_device_ids)
            if cls._full_sync_task is None or cls._full_sync_task.done():
                cls._full_sync_task = asyncio.create_task(cls._run_full_sync_queue())

        return due_device_ids

    @classmethod
    def _device_ids_with_message_signal(cls, results: list[dict[str, Any]]) -> list[int]:
        device_ids: list[int] = []
        seen: set[int] = set()
        for item in results:
            device_id = cls._parse_int(item.get("device_id"), 0)
            if device_id <= 0 or device_id in seen:
                continue
            if str(item.get("error") or "").strip():
                continue
            has_signal = (
                max(cls._parse_int(item.get("conversation_count"), 0), 0) > 0
                or max(cls._parse_int(item.get("message_count"), 0), 0) > 0
                or max(cls._parse_int(item.get("inserted_messages"), 0), 0) > 0
            )
            if has_signal:
                seen.add(device_id)
                device_ids.append(device_id)
        return device_ids

    @classmethod
    def _select_due_realtime_device_ids(
        cls,
        devices: list[dict[str, Any]],
    ) -> list[int]:
        now = cls._monotonic()
        due_device_ids: list[int] = []

        for device in devices:
            device_id = cls._parse_int(device.get("id"), 0)
            if device_id <= 0:
                continue

            skip_until = float(cls._realtime_device_skip_until.get(device_id, 0.0) or 0.0)
            if skip_until and now < skip_until:
                continue
            due_device_ids.append(device_id)

        return due_device_ids

    @classmethod
    def _apply_realtime_backoff(
        cls,
        results: list[dict[str, Any]],
    ) -> None:
        settings = get_settings()
        now = cls._monotonic()
        empty_cooldown = max(
            int(getattr(settings, "XHS_MESSAGE_REALTIME_EMPTY_COOLDOWN_SECONDS", 6) or 6),
            3,
        )
        unreachable_base_cooldown = max(
            int(getattr(settings, "XHS_MESSAGE_REALTIME_UNREACHABLE_COOLDOWN_SECONDS", 30) or 30),
            10,
        )
        unreachable_max_cooldown = max(
            int(getattr(settings, "XHS_MESSAGE_REALTIME_UNREACHABLE_MAX_COOLDOWN_SECONDS", 180) or 180),
            unreachable_base_cooldown,
        )

        for item in results:
            device_id = cls._parse_int(item.get("device_id"), 0)
            if device_id <= 0:
                continue

            error_text = str(item.get("error") or "").strip().lower()
            success = bool(item.get("success"))
            conversation_count = max(cls._parse_int(item.get("conversation_count"), 0), 0)
            message_count = max(cls._parse_int(item.get("message_count"), 0), 0)
            inserted_messages = max(cls._parse_int(item.get("inserted_messages"), 0), 0)

            if "device api unreachable" in error_text:
                failure_count = cls._realtime_device_unreachable_counts.get(device_id, 0) + 1
                cls._realtime_device_unreachable_counts[device_id] = failure_count
                cooldown = min(unreachable_base_cooldown * (2 ** (failure_count - 1)), unreachable_max_cooldown)
                cls._realtime_device_skip_until[device_id] = now + float(cooldown)
                continue

            cls._realtime_device_unreachable_counts.pop(device_id, None)

            if conversation_count > 0 or message_count > 0 or inserted_messages > 0:
                cls._realtime_device_skip_until.pop(device_id, None)
                continue

            cls._realtime_device_skip_until[device_id] = now + float(empty_cooldown)

    @classmethod
    async def _run_on_demand_realtime_sync(cls) -> None:
        try:
            devices = await cls._load_target_devices()
            due_device_ids = cls._select_due_realtime_device_ids(devices)
            if not due_device_ids:
                return
            await cls.run_sync(
                device_ids=due_device_ids,
                mode="notifications",
                trigger="inbox_open",
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("私信页面打开触发快扫失败: {}", exc)

    @classmethod
    async def schedule_realtime_sync(
        cls,
        *,
        min_interval_seconds: Optional[int] = None,
    ) -> list[int]:
        settings = get_settings()
        if not bool(getattr(settings, "XHS_MESSAGE_REALTIME_ENABLED", True)):
            return []
        interval = max(
            int(
                min_interval_seconds
                or getattr(settings, "XHS_MESSAGE_ON_DEMAND_SYNC_COOLDOWN_SECONDS", 5)
                or 5
            ),
            2,
        )
        now = cls._monotonic()
        if cls._on_demand_realtime_last_started_at and now - cls._on_demand_realtime_last_started_at < interval:
            return []
        devices = await cls._load_target_devices()
        due_device_ids = cls._select_due_realtime_device_ids(devices)
        if not due_device_ids:
            return []
        cls._on_demand_realtime_last_started_at = now
        if cls._on_demand_realtime_task is None or cls._on_demand_realtime_task.done():
            cls._on_demand_realtime_task = asyncio.create_task(cls._run_on_demand_realtime_sync())
        return due_device_ids

    @classmethod
    def _should_persist_sync_run(
        cls,
        *,
        mode: str,
        trigger: str,
        success: bool,
        results: list[dict[str, Any]],
        before_state: Optional[dict[str, Any]],
        after_state: Optional[dict[str, Any]],
    ) -> bool:
        if trigger == "manual":
            return True

        if any(str(item.get("error") or "").strip() for item in results):
            return False

        if mode == "full" and success:
            return True

        if any(
            max(cls._parse_int(item.get("conversation_count"), 0), 0) > 0
            or max(cls._parse_int(item.get("message_count"), 0), 0) > 0
            or max(cls._parse_int(item.get("inserted_messages"), 0), 0) > 0
            for item in results
        ):
            return True

        if success and cls._should_emit_realtime_update(
            before_state=before_state,
            after_state=after_state,
            results=results,
        ):
            return True

        return False

    @classmethod
    async def _store_sync_run(
        cls,
        db: AsyncSession,
        *,
        device_id: Optional[int],
        mode: str,
        status: str,
        summary: str,
        stats: dict[str, Any],
    ) -> XHSMessageSyncRun:
        run = XHSMessageSyncRun(
            device_id=device_id,
            mode=mode,
            status=status,
            summary=summary,
            stats_json=stats,
            finished_at=cls._now(),
        )
        db.add(run)
        await db.flush()
        await cls._prune_sync_runs(db)
        await db.commit()
        await db.refresh(run)
        return run

    @classmethod
    async def _prune_sync_runs(cls, db: AsyncSession) -> None:
        settings = get_settings()
        retention = max(int(getattr(settings, "XHS_MESSAGE_SYNC_RUN_RETENTION", 400) or 400), 50)
        cutoff_result = await db.execute(
            select(XHSMessageSyncRun.id)
            .order_by(XHSMessageSyncRun.id.desc())
            .offset(retention)
            .limit(1)
        )
        cutoff_id = cutoff_result.scalar()
        if cutoff_id is None:
            return
        await db.execute(delete(XHSMessageSyncRun).where(XHSMessageSyncRun.id <= cutoff_id))

    @classmethod
    def _should_emit_realtime_update(
        cls,
        *,
        before_state: Optional[dict[str, Any]],
        after_state: Optional[dict[str, Any]],
        results: list[dict[str, Any]],
    ) -> bool:
        inserted_messages = sum(max(cls._parse_int(item.get("inserted_messages"), 0), 0) for item in results)
        if inserted_messages > 0:
            return True
        if before_state is None and after_state is not None:
            return bool(after_state.get("conversation_ids"))
        if before_state is None or after_state is None:
            return False
        return str(before_state.get("fingerprint") or "") != str(after_state.get("fingerprint") or "")

    @classmethod
    async def _emit_realtime_update(
        cls,
        *,
        mode: str,
        trigger: str,
        finished_run: Optional[dict[str, Any]],
        before_state: Optional[dict[str, Any]],
        after_state: Optional[dict[str, Any]],
        results: list[dict[str, Any]],
    ) -> None:
        from app.api.v1.websocket import push_message_center_update

        result_items = [
            {
                "device_id": item.get("device_id"),
                "device_name": item.get("device_name"),
                "account_id": item.get("account_id"),
                "conversation_count": item.get("conversation_count"),
                "conversation_ids": item.get("conversation_ids") or [],
                "message_count": item.get("message_count"),
                "inserted_messages": item.get("inserted_messages"),
                "success": bool(item.get("success")),
            }
            for item in results
        ]
        all_conversation_ids = sorted(
            {
                int(conversation_id)
                for item in result_items
                for conversation_id in (item.get("conversation_ids") or [])
                if str(conversation_id or "").strip().isdigit()
            }
        )
        payload = {
            "mode": mode,
            "trigger": trigger,
            "changed": cls._should_emit_realtime_update(
                before_state=before_state,
                after_state=after_state,
                results=results,
            ),
            "device_ids": (after_state or {}).get("device_ids") or [item.get("device_id") for item in result_items if item.get("device_id")],
            "conversation_ids": all_conversation_ids or ((after_state or {}).get("conversation_ids") or []),
            "summary": {
                "inserted_messages": sum(max(cls._parse_int(item.get("inserted_messages"), 0), 0) for item in results),
                "conversation_count": (after_state or {}).get("conversation_count", 0),
                "unread_messages": (after_state or {}).get("unread_messages", 0),
                "latest_message_at": (after_state or {}).get("latest_message_at"),
            },
            "run": finished_run,
            "results": result_items,
        }
        await push_message_center_update(payload, device_ids=payload["device_ids"])

    @classmethod
    async def run_sync(
        cls,
        *,
        device_id: Optional[int] = None,
        device_ids: Optional[Iterable[int]] = None,
        mode: str = "full",
        trigger: str = "manual",
    ) -> dict[str, Any]:
        async with cls._sync_lock:
            devices = await cls._load_target_devices(device_id=device_id, device_ids=device_ids)
            target_device_ids = [int(item["id"]) for item in devices if item.get("id") is not None]
            before_state: Optional[dict[str, Any]] = None
            if target_device_ids:
                async with AsyncSessionLocal() as db:
                    before_state = await cls._build_realtime_state(db, device_ids=target_device_ids)

            results: list[dict[str, Any]] = []
            success = True
            summary = "同步完成"
            stats: dict[str, Any] = {
                "mode": mode,
                "requested_device_id": device_id,
                "requested_device_ids": target_device_ids,
                "devices": [],
            }
            try:
                if not devices:
                    success = False
                    summary = "没有找到可同步的在线设备"
                else:
                    snapshots = await cls._collect_snapshots(devices, mode=mode)
                    for device_payload, snapshot in zip(devices, snapshots):
                        async with AsyncSessionLocal() as db:
                            persisted = await cls._persist_device_snapshot(db, device_payload, snapshot)
                        results.append(persisted)
                    stats["devices"] = results
                    conversation_total = sum(item.get("conversation_count", 0) for item in results)
                    message_total = sum(item.get("message_count", 0) for item in results)
                    success_count = len([item for item in results if item.get("success")])
                    success = success_count == len(results)
                    summary = f"已同步 {success_count}/{len(results)} 台设备，会话 {conversation_total} 条，消息 {message_total} 条"
            except Exception as exc:
                success = False
                summary = f"同步失败: {exc}"
                logger.exception("小红书私信同步失败")
                stats.setdefault("error", str(exc))

            cls._apply_realtime_backoff(results)
            after_state: Optional[dict[str, Any]] = None
            if target_device_ids:
                async with AsyncSessionLocal() as db:
                    after_state = await cls._build_realtime_state(db, device_ids=target_device_ids)

            should_persist_run = cls._should_persist_sync_run(
                mode=mode,
                trigger=trigger,
                success=success,
                results=results,
                before_state=before_state,
                after_state=after_state,
            )
            realtime_changed = cls._should_emit_realtime_update(
                before_state=before_state,
                after_state=after_state,
                results=results,
            )

            finished_run: Optional[XHSMessageSyncRun] = None
            if should_persist_run:
                async with AsyncSessionLocal() as db:
                    finished_run = await cls._store_sync_run(
                        db,
                        device_id=device_id,
                        mode=mode,
                        status="success" if success else "partial" if results else "failed",
                        summary=summary,
                        stats={**stats, "device_count": len(devices)},
                    )

            async with AsyncSessionLocal() as db:
                from app.services.account_binding_service import AccountBindingService

                await AccountBindingService.sync_account_runtime_state(
                    db,
                    refresh_topology=False,
                )
            from app.services.inbox_workbench_service import InboxWorkbenchService

            await InboxWorkbenchService.invalidate_cache()

            if realtime_changed:
                try:
                    await cls._emit_realtime_update(
                        mode=mode,
                        trigger=trigger,
                        finished_run=cls.serialize_sync_run(finished_run) if finished_run else None,
                        before_state=before_state,
                        after_state=after_state,
                        results=results,
                    )
                except Exception as exc:
                    logger.warning("推送私信实时更新失败: {}", exc)

            return {
                "success": success,
                "message": summary,
                "changed": realtime_changed,
                "run": cls.serialize_sync_run(finished_run) if finished_run else None,
                "results": results,
            }


async def start_xhs_message_sync_scheduler() -> None:
    settings = get_settings()
    realtime_enabled = bool(getattr(settings, "XHS_MESSAGE_REALTIME_ENABLED", True))
    auto_enabled = bool(getattr(settings, "XHS_MESSAGE_AUTO_SYNC_ENABLED", True))
    if not (realtime_enabled or auto_enabled):
        while True:
            await asyncio.sleep(3600)

    if realtime_enabled:
        interval_seconds = max(int(getattr(settings, "XHS_MESSAGE_REALTIME_INTERVAL_SECONDS", 3) or 3), 2)
        startup_delay_seconds = max(int(getattr(settings, "XHS_MESSAGE_REALTIME_STARTUP_DELAY_SECONDS", 5) or 5), 0)
        trigger = "realtime"
    else:
        interval_seconds = max(int(getattr(settings, "XHS_MESSAGE_AUTO_SYNC_INTERVAL_SECONDS", 120) or 120), 30)
        startup_delay_seconds = 15
        trigger = "scheduler"

    await asyncio.sleep(startup_delay_seconds)
    last_full_sync_check_at = 0.0
    while True:
        try:
            sync_result: Optional[dict[str, Any]] = None
            if trigger == "realtime":
                devices = await XHSMessageCenterService._load_target_devices()
                due_device_ids = XHSMessageCenterService._select_due_realtime_device_ids(devices)
                if due_device_ids:
                    sync_result = await XHSMessageCenterService.run_sync(
                        device_ids=due_device_ids,
                        mode="notifications",
                        trigger=trigger,
                    )
            else:
                sync_result = await XHSMessageCenterService.run_sync(mode="notifications", trigger=trigger)

            if bool(getattr(settings, "XHS_MESSAGE_FULL_SYNC_ENABLED", True)):
                if bool((sync_result or {}).get("changed")):
                    message_signal_device_ids = XHSMessageCenterService._device_ids_with_message_signal(
                        (sync_result or {}).get("results") or []
                    )
                    if message_signal_device_ids:
                        await XHSMessageCenterService.schedule_full_sync(
                            device_ids=message_signal_device_ids,
                            force=True,
                        )
                full_check_interval = max(
                    int(getattr(settings, "XHS_MESSAGE_FULL_SYNC_CHECK_INTERVAL_SECONDS", 30) or 30),
                    10,
                )
                now = XHSMessageCenterService._monotonic()
                if now - last_full_sync_check_at >= full_check_interval:
                    last_full_sync_check_at = now
                    await XHSMessageCenterService.schedule_full_sync()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("私信后台自动扫描失败: {}", exc)
        await asyncio.sleep(interval_seconds)
