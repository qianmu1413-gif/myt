from __future__ import annotations

import hashlib
import json
import re
import shlex
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from typing import Any, Iterable, Optional
from urllib.parse import unquote_plus

import requests
from loguru import logger

try:
    from PIL import Image
except Exception:  # pragma: no cover - optional dependency fallback
    Image = None

PROJECT_ROOT = Path(__file__).resolve().parents[3]
MESSAGE_CENTER_LOG_ROOT = PROJECT_ROOT / "run-logs" / "message-center"
MESSAGE_CENTER_CACHE_ROOT = MESSAGE_CENTER_LOG_ROOT / "cache"
MESSAGE_CENTER_REMOTE_AVATAR_ROOT = MESSAGE_CENTER_LOG_ROOT / "remote-avatars"
MAX_PREF_FILES_PER_SYNC = 6
MAX_DATABASE_FILES_PER_SYNC = 4
MAX_MMKV_FILES_PER_SYNC = 8
CACHE_MANIFEST_VERSION = 1
DB_PASSWORDS_FILENAME = "database_passwords.json"
DEFAULT_DATABASE_COMPANION_SUFFIXES = ("-wal", "-shm")
MAX_EXTERNAL_TEXT_FILES_PER_SYNC = 24
MAX_EXTERNAL_TEXT_BYTES = 5_000_000
MAX_ZIP_TEXT_ENTRY_BYTES = 2_000_000
MAX_STRINGS_SCAN_BYTES = 512_000
MAX_EXTERNAL_AVATAR_DISCOVERY_DEPTH = 4
MAX_EXTERNAL_AVATAR_SCAN_LINES = 120
MAX_REMOTE_AVATAR_BYTES = 2_000_000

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
HTML_TAG_RE = re.compile(r"<[^>]+>")
JSON_KV_RE = re.compile(r'"([^\"]{1,80})"\s*:\s*"([^\"]{1,2000})"')
XML_STRING_RE = re.compile(r'<(?:string|int|long|boolean)\s+name="([^"]+)"[^>]*>(.*?)</(?:string|int|long|boolean)>', re.DOTALL)
DEFAULT_OWNER_NAME_RE = re.compile(r"^小红薯[0-9A-Z]+$", re.IGNORECASE)
DEFAULT_OWNER_NAME_SUFFIX_RE = re.compile(r"^[0-9A-F]{6,16}$", re.IGNORECASE)
MSG_DB_PASSWORD_RE = re.compile(r"(msg[0-9a-f-]{20,})", re.IGNORECASE)
RELATION_DB_PASSWORD_RE = re.compile(r"(relation[0-9a-f-]{20,})", re.IGNORECASE)


@dataclass
class RemoteFileInfo:
    remote_path: str
    size: int = 0
    mtime: int = 0

    @property
    def name(self) -> str:
        return Path(self.remote_path).name


@dataclass
class LocalArtifact:
    remote_path: str
    local_path: Path
    reused: bool = False
    size: int = 0
    mtime: int = 0


@dataclass
class XHSReadonlyScanResult:
    owner_profile: dict[str, Any]
    local_files: list[str]
    warnings: list[str]
    db_paths: list[Path]
    stats: dict[str, Any]
    database_passwords: dict[str, str]


class XHSReadonlyScanService:
    """只读、无 root 的小红书本地资料扫描器。

    可被消息中心、账号中心等场景复用：
    - 读取 shared_prefs / mmkv / 外置文本
    - 读取外置图片缓存头像
    - 返回 owner_profile / db_paths / 缓存统计
    """

    @staticmethod
    def clean_text(value: Any, *, max_length: int = 3000) -> Optional[str]:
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
        return text[:max_length]

    @staticmethod
    def is_generated_owner_name(value: Any) -> bool:
        text = str(value or "").strip()
        return bool(text) and (
            bool(DEFAULT_OWNER_NAME_RE.fullmatch(text))
            or XHSReadonlyScanService.is_masked_owner_name(text)
        )

    @staticmethod
    def is_default_owner_name_suffix(value: Any) -> bool:
        text = str(value or "").strip()
        return bool(text) and bool(DEFAULT_OWNER_NAME_SUFFIX_RE.fullmatch(text))

    @staticmethod
    def is_masked_owner_name(value: Any) -> bool:
        text = str(value or "").strip()
        if not text or "#" not in text or len(text) > 40:
            return False
        compact = text.replace("#", "")
        if len(compact) < 5:
            return False
        return bool(re.fullmatch(r"[A-Za-z0-9一-鿿]+", compact))

    @staticmethod
    def is_hex_owner_uid(value: Any) -> bool:
        text = str(value or "").strip().lower()
        return bool(text) and len(text) == 24 and all(ch in "0123456789abcdef" for ch in text)

    @staticmethod
    def is_numeric_owner_uid(value: Any) -> bool:
        text = str(value or "").strip()
        return text.isdigit() and 8 <= len(text) <= 20

    @staticmethod
    def is_xhs_avatar_reference(value: Any) -> bool:
        text = str(value or "").strip().lower()
        if not text:
            return False
        return any(
            token in text
            for token in (
                "xhscdn.com/avatar/",
                "rednotecdn.com/avatar/",
                "/message-assets/message-center/remote-avatars/",
                "/run-logs/message-center/remote-avatars/",
            )
        )

    @classmethod
    def is_avatar_like_url(cls, value: Any) -> bool:
        text = cls.clean_text(value, max_length=1200)
        if not text or not text.lower().startswith(("http://", "https://", "/message-assets/")):
            return False
        lowered = text.lower()
        if cls.is_xhs_avatar_reference(lowered):
            return True
        if "/avatar-candidates/" in lowered:
            return False
        if any(token in lowered for token in ("www.xiaohongshu.com/fe/", "ci.xiaohongshu.com/homefeed/category/")):
            return False
        return any(token in lowered for token in ("/avatar", "avatar/", "head", "icon", "portrait", "qlogo"))

    @staticmethod
    def parse_int(value: Any, default: int = 0) -> int:
        if value in (None, ""):
            return default
        try:
            return int(float(str(value).strip()))
        except Exception:
            return default

    @staticmethod
    def parse_bool(value: Any) -> Optional[bool]:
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
    def stable_hash(*parts: Any) -> str:
        payload = "||".join(str(part or "") for part in parts)
        return hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()

    @staticmethod
    def pick_first(mapping: dict[str, Any], keys: Iterable[str]) -> Any:
        lowered = {str(key).lower(): key for key in mapping.keys()}
        for key in keys:
            if key in mapping and mapping[key] not in (None, ""):
                return mapping[key]
            matched_key = lowered.get(str(key).lower())
            if matched_key and mapping[matched_key] not in (None, ""):
                return mapping[matched_key]
        return None

    @classmethod
    def extract_avatar_url(cls, mapping: dict[str, Any]) -> Optional[str]:
        direct = cls.pick_first(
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
        direct_text = cls.clean_text(direct, max_length=1200)
        if direct_text and cls.is_avatar_like_url(direct_text):
            return direct_text
        for value in mapping.values():
            text = cls.clean_text(value, max_length=4000)
            if not text:
                continue
            for candidate in AVATAR_URL_RE.findall(text):
                if cls.is_avatar_like_url(candidate):
                    return candidate
        return None

    @classmethod
    def normalize_owner_name_candidate(cls, value: Any) -> Optional[str]:
        text = cls.clean_text(value, max_length=120)
        if not text:
            return None
        text = text.strip().strip("\"'").lstrip("@")
        if text.lower() in {"true", "false"}:
            return None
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
        if cls.is_default_owner_name_suffix(text):
            return f"小红薯{text.upper()}"
        if cls.is_masked_owner_name(text):
            return None
        if len(text) > 40 or text.startswith("http") or re.fullmatch(r"\d+", text):
            return None
        return text

    @classmethod
    def extract_json_values_from_text(cls, text: str, *, limit: int = 12) -> list[Any]:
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
            fingerprint = cls.stable_hash(raw_fragment[:1000], start)
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            values.append(value)
            if len(values) >= limit:
                break
        return values

    @classmethod
    def extract_owner_profile_from_mapping(cls, mapping: dict[str, Any]) -> dict[str, Any]:
        owner_internal_user_id = cls.clean_text(
            cls.pick_first(mapping, ["userid", "userId", "user_id", "uid", "xhs_user_id"]),
            max_length=120,
        )
        if owner_internal_user_id and not (
            cls.is_hex_owner_uid(owner_internal_user_id) or cls.is_numeric_owner_uid(owner_internal_user_id)
        ):
            owner_internal_user_id = None
        owner_red_id = cls.clean_text(
            cls.pick_first(mapping, ["red_id", "redId", "xhsid"]),
            max_length=120,
        )
        if owner_red_id and not cls.is_numeric_owner_uid(owner_red_id):
            owner_red_id = None
        owner_user_id = owner_internal_user_id or owner_red_id
        owner_name = cls.normalize_owner_name_candidate(
            cls.pick_first(mapping, ["nickname", "nick", "display_name", "screen_name", "username", "user_name", "remark_name"])
        )
        if owner_name is None:
            for nested_key in ("share_info", "share_info_v2", "lastLoginUser"):
                nested = mapping.get(nested_key)
                if isinstance(nested, dict):
                    owner_name = cls.normalize_owner_name_candidate(
                        cls.pick_first(nested, ["nickname", "nick", "title", "name"])
                    )
                    if owner_name:
                        break
        owner_avatar_url = cls.extract_avatar_url(mapping)
        if owner_avatar_url is None:
            for nested_key in ("share_info", "lastLoginUser"):
                nested = mapping.get(nested_key)
                if isinstance(nested, dict):
                    owner_avatar_url = cls.extract_avatar_url(nested)
                    if owner_avatar_url:
                        break

        is_real_login = cls.parse_bool(cls.pick_first(mapping, ["isRealLogin", "is_real_login"]))
        user_exists = cls.parse_bool(cls.pick_first(mapping, ["user_exists", "userExists"]))
        bind_phone = cls.parse_bool(cls.pick_first(mapping, ["bind_phone", "bindPhone"]))
        phone_value = cls.clean_text(
            cls.pick_first(mapping, ["phone", "mobile", "mobile_phone", "bind_phone_number"]),
            max_length=40,
        )
        login_confirmed = any(
            (
                is_real_login is True,
                user_exists is True,
                bind_phone is True,
                bool(phone_value),
                bool(owner_name),
                cls.is_xhs_avatar_reference(owner_avatar_url),
            )
        )
        login_explicitly_invalid = is_real_login is False or user_exists is False

        # 冷启动 / 预登录缓存里常会留下一个 24 位十六进制 userId，但并不代表真有可用账号。
        # 当明确出现未真实登录 / 用户不存在信号，且没有昵称/头像等资料时，忽略这个 uid。
        if (
            owner_user_id
            and not login_confirmed
            and not owner_name
            and not owner_avatar_url
            and login_explicitly_invalid
        ):
            owner_user_id = None
            owner_internal_user_id = None
            owner_red_id = None

        return {
            "owner_name": owner_name,
            "owner_user_id": owner_user_id,
            "owner_red_id": owner_red_id,
            "owner_internal_user_id": owner_internal_user_id,
            "owner_avatar_url": owner_avatar_url,
            "login_confirmed": login_confirmed,
            "login_explicitly_invalid": login_explicitly_invalid,
        }

    @staticmethod
    def score_owner_profile_candidate(profile: dict[str, Any]) -> tuple[int, int, int, int, int, int]:
        owner_name = str(profile.get("owner_name") or "").strip()
        owner_user_id = profile.get("owner_user_id")
        owner_red_id = profile.get("owner_red_id")
        owner_avatar_url = profile.get("owner_avatar_url")
        owner_name_has_cjk = bool(re.search(r"[一-鿿]", owner_name)) if owner_name else False
        owner_name_rank = 0
        owner_name_length = min(len(owner_name), 40) if owner_name else 0
        if owner_name:
            if XHSReadonlyScanService.is_generated_owner_name(owner_name):
                owner_name_rank = 1
            elif owner_name_has_cjk:
                owner_name_rank = 3
            else:
                owner_name_rank = 2
        return (
            2 if XHSReadonlyScanService.is_numeric_owner_uid(owner_red_id) else 0,
            2 if XHSReadonlyScanService.is_hex_owner_uid(owner_user_id) else (1 if XHSReadonlyScanService.is_numeric_owner_uid(owner_user_id) else 0),
            owner_name_rank,
            owner_name_length,
            2 if XHSReadonlyScanService.is_xhs_avatar_reference(owner_avatar_url) else (1 if owner_avatar_url else 0),
            1 if profile.get("login_confirmed") else 0,
        )

    @classmethod
    def extract_owner_profile_from_texts(cls, texts: Iterable[str]) -> dict[str, Any]:
        owner_name = None
        owner_user_id = None
        owner_red_id = None
        owner_internal_user_id = None
        owner_avatar_url = None

        candidate_pairs: list[tuple[str, str]] = []
        parsed_profiles: list[tuple[int, dict[str, Any]]] = []
        fallback_avatar_urls: list[str] = []
        keyed_avatar_urls: list[str] = []
        login_confirmed = False
        login_explicitly_invalid = False
        profile_index = 0
        for text in texts:
            if not text:
                continue
            candidate_pairs.extend(XML_STRING_RE.findall(text))
            candidate_pairs.extend(JSON_KV_RE.findall(text))
            fallback_avatar_urls.extend(AVATAR_URL_RE.findall(text))
            for parsed in cls.extract_json_values_from_text(text):
                if isinstance(parsed, dict):
                    parsed_profiles.append((profile_index, cls.extract_owner_profile_from_mapping(parsed)))
                    profile_index += 1
                elif isinstance(parsed, list):
                    for item in parsed:
                        if isinstance(item, dict):
                            parsed_profiles.append((profile_index, cls.extract_owner_profile_from_mapping(item)))
                            profile_index += 1

        parsed_profiles.sort(key=lambda item: (cls.score_owner_profile_candidate(item[1]), item[0]), reverse=True)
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
        preferred_internal_id_keys = ("xhs_user_id", "userid", "user_id", "uid")
        preferred_red_id_keys = ("red_id", "redid", "xhsid")
        preferred_avatar_keys = ("avatar", "head", "image", "icon", "portrait")

        for raw_key, raw_value in candidate_pairs:
            key = str(raw_key).strip().lower()
            value = cls.clean_text(raw_value, max_length=1200)
            if not value:
                continue
            if owner_name is None and any(hint in key for hint in preferred_name_keys):
                owner_name = cls.normalize_owner_name_candidate(value)
            if owner_internal_user_id is None and any(hint in key for hint in preferred_internal_id_keys):
                if len(value) <= 120 and (cls.is_hex_owner_uid(value) or cls.is_numeric_owner_uid(value)):
                    owner_internal_user_id = value
                    if owner_user_id is None:
                        owner_user_id = value
            if owner_red_id is None and any(hint in key for hint in preferred_red_id_keys):
                if len(value) <= 120 and cls.is_numeric_owner_uid(value):
                    owner_red_id = value
            if any(hint in key for hint in preferred_avatar_keys) and cls.is_avatar_like_url(value):
                keyed_avatar_urls.append(value)

            if value.startswith("{") or value.startswith("["):
                try:
                    parsed = json.loads(value)
                except Exception:
                    parsed = None
                if isinstance(parsed, dict):
                    profile = cls.extract_owner_profile_from_mapping(parsed)
                    if owner_name is None:
                        owner_name = profile.get("owner_name")
                    if owner_user_id is None:
                        owner_user_id = profile.get("owner_user_id")
                    if owner_red_id is None:
                        owner_red_id = profile.get("owner_red_id")
                    if owner_internal_user_id is None:
                        owner_internal_user_id = profile.get("owner_internal_user_id")
                    if owner_avatar_url is None:
                        owner_avatar_url = profile.get("owner_avatar_url")

        preferred_avatar_urls = [*keyed_avatar_urls, *fallback_avatar_urls]
        selected_avatar_url = cls.prefer_avatar_url_candidate(
            preferred_avatar_urls,
            current=owner_avatar_url,
        )
        if selected_avatar_url:
            owner_avatar_url = selected_avatar_url

        if owner_user_id and not owner_name and not owner_avatar_url and not login_confirmed and login_explicitly_invalid:
            owner_user_id = None
            owner_red_id = None
            owner_internal_user_id = None

        if owner_user_id is None:
            owner_user_id = owner_internal_user_id or owner_red_id

        return {
            "owner_name": owner_name,
            "owner_user_id": owner_user_id,
            "owner_red_id": owner_red_id,
            "owner_internal_user_id": owner_internal_user_id,
            "owner_avatar_url": owner_avatar_url,
            "login_confirmed": login_confirmed,
            "login_explicitly_invalid": login_explicitly_invalid,
        }

    @classmethod
    def quote(cls, value: str) -> str:
        return shlex.quote(str(value))

    @classmethod
    def run_adb_shell(cls, client: Any, command: str) -> str:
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
    def path_exists(cls, client: Any, path: str) -> bool:
        try:
            output = cls.run_adb_shell(client, f"ls -d {cls.quote(path)} 2>/dev/null || true")
        except Exception:
            return False
        cleaned = output.strip()
        return bool(cleaned and "No such file" not in cleaned and "not found" not in cleaned.lower())

    @classmethod
    def resolve_data_root(cls, client: Any) -> Optional[str]:
        for candidate in DATA_ROOT_CANDIDATES:
            if cls.path_exists(client, candidate):
                return candidate
        return None

    @classmethod
    def resolve_external_data_root(cls, client: Any) -> Optional[str]:
        for candidate in EXTERNAL_DATA_ROOT_CANDIDATES:
            if cls.path_exists(client, candidate):
                return candidate
        return None

    @classmethod
    def device_cache_dir(cls, device_id: int, bucket: str) -> Path:
        cache_dir = MESSAGE_CENTER_CACHE_ROOT / str(device_id) / bucket
        cache_dir.mkdir(parents=True, exist_ok=True)
        return cache_dir

    @classmethod
    def cache_manifest_path(cls, device_id: int) -> Path:
        manifest_path = MESSAGE_CENTER_CACHE_ROOT / str(device_id) / "manifest.json"
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        return manifest_path

    @classmethod
    def database_passwords_path(cls, device_id: int) -> Path:
        path = MESSAGE_CENTER_CACHE_ROOT / str(device_id) / DB_PASSWORDS_FILENAME
        path.parent.mkdir(parents=True, exist_ok=True)
        return path

    @classmethod
    def default_cache_manifest(cls) -> dict[str, Any]:
        return {"version": CACHE_MANIFEST_VERSION, "updated_at": None, "artifacts": {}}

    @classmethod
    def load_cache_manifest(cls, device_id: int) -> dict[str, Any]:
        manifest_path = cls.cache_manifest_path(device_id)
        if not manifest_path.exists():
            return cls.default_cache_manifest()
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                return cls.default_cache_manifest()
            payload.setdefault("version", CACHE_MANIFEST_VERSION)
            payload.setdefault("updated_at", None)
            payload.setdefault("artifacts", {})
            if not isinstance(payload.get("artifacts"), dict):
                payload["artifacts"] = {}
            return payload
        except Exception:
            return cls.default_cache_manifest()

    @classmethod
    def save_cache_manifest(cls, device_id: int, manifest: dict[str, Any]) -> None:
        payload = dict(manifest or {})
        payload["version"] = CACHE_MANIFEST_VERSION
        payload["updated_at"] = datetime.now(timezone.utc).isoformat()
        payload.setdefault("artifacts", {})
        cls.cache_manifest_path(device_id).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load_cached_database_passwords(cls, device_id: int) -> dict[str, str]:
        path = cls.database_passwords_path(device_id)
        if not path.exists():
            return {}
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        if not isinstance(payload, dict):
            return {}
        passwords: dict[str, str] = {}
        for key in ("msg", "relation"):
            value = cls.clean_text(payload.get(key), max_length=200)
            if value:
                passwords[key] = value
        return passwords

    @classmethod
    def save_cached_database_passwords(cls, device_id: int, passwords: dict[str, str]) -> None:
        sanitized: dict[str, str] = {}
        for key in ("msg", "relation"):
            value = cls.clean_text(passwords.get(key), max_length=200) if isinstance(passwords, dict) else None
            if value:
                sanitized[key] = value
        if not sanitized:
            return
        existing = cls.load_cached_database_passwords(device_id)
        existing.update(sanitized)
        cls.database_passwords_path(device_id).write_text(
            json.dumps(existing, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    @classmethod
    def list_remote_files_with_stats(cls, client: Any, directory: str) -> list[RemoteFileInfo]:
        if not cls.path_exists(client, directory):
            return []
        command = (
            f"for f in $(find {cls.quote(directory)} -maxdepth 1 -type f 2>/dev/null || true); do "
            "stat -c '%n|%s|%Y' \"$f\" 2>/dev/null || true; "
            "done"
        )
        try:
            output = cls.run_adb_shell(client, command)
        except Exception:
            return []
        files: list[RemoteFileInfo] = []
        for line in output.splitlines():
            cleaned = line.strip()
            if not cleaned or "|" not in cleaned:
                continue
            try:
                remote_path, size, mtime = cleaned.split("|", 2)
                files.append(RemoteFileInfo(remote_path=remote_path.strip(), size=cls.parse_int(size, 0), mtime=cls.parse_int(mtime, 0)))
            except Exception:
                continue
        return files

    @classmethod
    def normalize_database_name_filter(cls, database_name_filter: Optional[Iterable[str]] = None) -> tuple[str, ...]:
        if not database_name_filter:
            return ()
        names: list[str] = []
        seen: set[str] = set()
        for item in database_name_filter:
            name = Path(str(item or "").strip()).name
            if not name or name.lower() in seen:
                continue
            seen.add(name.lower())
            names.append(name)
        return tuple(names)

    @classmethod
    def normalize_database_companion_suffixes(cls, companion_suffixes: Optional[Iterable[str]] = None) -> tuple[str, ...]:
        if companion_suffixes is None:
            return DEFAULT_DATABASE_COMPANION_SUFFIXES
        suffixes: list[str] = []
        seen: set[str] = set()
        for item in companion_suffixes:
            suffix = str(item or "").strip().lower()
            if not suffix:
                continue
            if not suffix.startswith("-"):
                suffix = f"-{suffix}"
            if suffix in seen:
                continue
            seen.add(suffix)
            suffixes.append(suffix)
        return tuple(suffixes)

    @classmethod
    def list_named_database_files_with_stats(
        cls,
        client: Any,
        data_root: str,
        database_names: Iterable[str],
        companion_suffixes: Optional[Iterable[str]] = None,
    ) -> list[RemoteFileInfo]:
        names = cls.normalize_database_name_filter(database_names)
        if not names:
            return []
        normalized_suffixes = cls.normalize_database_companion_suffixes(companion_suffixes)
        databases_dir = f"{data_root}/databases"
        remote_paths: list[str] = []
        for name in names:
            remote_paths.append(f"{databases_dir}/{name}")
            remote_paths.extend(f"{databases_dir}/{name}{suffix}" for suffix in normalized_suffixes)
        command = (
            "for f in "
            + " ".join(cls.quote(path) for path in remote_paths)
            + "; do [ -f \"$f\" ] && stat -c '%n|%s|%Y' \"$f\" 2>/dev/null || true; done"
        )
        try:
            output = cls.run_adb_shell(client, command)
        except Exception:
            return []
        files: list[RemoteFileInfo] = []
        for line in output.splitlines():
            cleaned = line.strip()
            if not cleaned or "|" not in cleaned:
                continue
            try:
                remote_path, size, mtime = cleaned.split("|", 2)
                files.append(RemoteFileInfo(remote_path=remote_path.strip(), size=cls.parse_int(size, 0), mtime=cls.parse_int(mtime, 0)))
            except Exception:
                continue
        return files

    @classmethod
    def score_remote_file(cls, file_info: RemoteFileInfo, hints: tuple[str, ...]) -> tuple[int, int, int, str]:
        name = file_info.name.lower()
        score = 0
        for index, hint in enumerate(hints):
            if hint in name:
                score += max(16 - index, 4)
        if name.endswith((".db", ".sqlite", ".sqlite3")):
            score += 4
        if name.endswith(".xml"):
            score += 2
        if name.endswith(".xml.bak"):
            score -= 3
        elif name.endswith(".bak"):
            score -= 5
        if name.endswith(("-wal", "-shm")):
            score -= 20
        return (score, file_info.mtime, file_info.size, name)

    @classmethod
    def select_remote_files(
        cls,
        files: list[RemoteFileInfo],
        *,
        hints: tuple[str, ...],
        limit: int,
        require_suffix: Optional[str | tuple[str, ...] | list[str]] = None,
    ) -> list[RemoteFileInfo]:
        selected = []
        suffixes: tuple[str, ...] = ()
        if isinstance(require_suffix, (tuple, list)):
            suffixes = tuple(str(item).lower() for item in require_suffix if str(item).strip())
        elif isinstance(require_suffix, str) and require_suffix.strip():
            suffixes = (require_suffix.lower(),)
        for file_info in files:
            if suffixes and not any(file_info.name.lower().endswith(suffix) for suffix in suffixes):
                continue
            if file_info.name.lower().endswith(("-wal", "-shm")):
                continue
            selected.append(file_info)
        selected.sort(key=lambda item: cls.score_remote_file(item, hints), reverse=True)
        hinted = [item for item in selected if any(hint in item.name.lower() for hint in hints)]
        if hinted:
            selected = hinted + [item for item in selected if item not in hinted]
        return selected[:limit]

    @classmethod
    def discover_shared_pref_files(cls, client: Any, data_root: str) -> list[RemoteFileInfo]:
        return cls.select_remote_files(
            cls.list_remote_files_with_stats(client, f"{data_root}/shared_prefs"),
            hints=PREF_NAME_HINTS,
            limit=MAX_PREF_FILES_PER_SYNC,
            require_suffix=(".xml", ".xml.bak", ".bak"),
        )

    @classmethod
    def discover_mmkv_files(cls, client: Any, data_root: str) -> list[RemoteFileInfo]:
        mmkv_dir = f"{data_root}/files/mmkv"
        all_files = [item for item in cls.list_remote_files_with_stats(client, mmkv_dir) if not item.name.lower().endswith(".crc")]
        return cls.select_remote_files(all_files, hints=MMKV_NAME_HINTS, limit=MAX_MMKV_FILES_PER_SYNC)

    @classmethod
    def discover_database_files(
        cls,
        client: Any,
        data_root: str,
        database_name_filter: Optional[Iterable[str]] = None,
        database_companion_suffixes: Optional[Iterable[str]] = None,
    ) -> tuple[list[RemoteFileInfo], dict[str, RemoteFileInfo]]:
        databases_dir = f"{data_root}/databases"
        filtered_names = cls.normalize_database_name_filter(database_name_filter)
        companion_suffixes = cls.normalize_database_companion_suffixes(database_companion_suffixes)
        all_files = (
            cls.list_named_database_files_with_stats(client, data_root, filtered_names, companion_suffixes=companion_suffixes)
            if filtered_names
            else cls.list_remote_files_with_stats(client, databases_dir)
        )
        main_files = cls.select_remote_files(all_files, hints=DATABASE_NAME_HINTS, limit=MAX_DATABASE_FILES_PER_SYNC)
        if filtered_names:
            allowed_names = {name.lower() for name in filtered_names}
            main_files = [item for item in main_files if item.name.lower() in allowed_names]
        companions = {item.remote_path: item for item in all_files if companion_suffixes and item.name.lower().endswith(companion_suffixes)}
        return main_files, companions

    @classmethod
    def score_external_text_file(cls, file_info: RemoteFileInfo) -> tuple[int, int, int, str]:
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
    def discover_external_text_files(cls, client: Any, external_root: str) -> list[RemoteFileInfo]:
        candidate_dirs = [
            f"{external_root}/files/infra",
            f"{external_root}/files/data",
            f"{external_root}/files/tencent/mobileqq/opensdk/logs",
            f"{external_root}/cache/preload",
        ]
        collected: list[RemoteFileInfo] = []
        for directory in candidate_dirs:
            if not cls.path_exists(client, directory):
                continue
            command = (
                f"find {cls.quote(directory)} -maxdepth 4 -type f 2>/dev/null | "
                "while read f; do stat -c '%n|%s|%Y' \"$f\" 2>/dev/null || true; done"
            )
            try:
                output = cls.run_adb_shell(client, command)
            except Exception:
                output = ""
            for line in output.splitlines():
                cleaned = line.strip()
                if not cleaned or "|" not in cleaned:
                    continue
                try:
                    remote_path, size, mtime = cleaned.split("|", 2)
                    collected.append(RemoteFileInfo(remote_path=remote_path.strip(), size=cls.parse_int(size, 0), mtime=cls.parse_int(mtime, 0)))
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
        filtered.sort(key=cls.score_external_text_file, reverse=True)
        return filtered[:MAX_EXTERNAL_TEXT_FILES_PER_SYNC]

    @staticmethod
    def extract_strings_from_bytes(content: bytes, *, min_length: int = 4) -> list[str]:
        if not content:
            return []
        sample = content[:MAX_STRINGS_SCAN_BYTES]
        try:
            unicode_strings = [item for item in re.findall(rb"(?:[\x20-\x7e]\x00){%d,}" % min_length, sample)]
        except Exception:
            unicode_strings = []
        decoded_unicode = [item.decode("utf-16-le", errors="ignore").strip() for item in unicode_strings if item]
        ascii_strings = [item.decode("utf-8", errors="ignore").strip() for item in re.findall(rb"[\x09\x20-\x7e]{%d,}" % min_length, sample)]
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
    def extract_text_candidates_from_bytes(cls, content: bytes, *, suffix: str = "") -> list[str]:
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
                        texts.extend(cls.extract_text_candidates_from_bytes(member_bytes, suffix=Path(member.filename).suffix))
            except Exception:
                pass
        hints = cls.extract_strings_from_bytes(content)
        if hints:
            texts.append("\n".join(hints))
        merged: list[str] = []
        seen: set[str] = set()
        for item in texts:
            cleaned = cls.clean_text(item, max_length=20_000)
            if not cleaned or cleaned in seen:
                continue
            seen.add(cleaned)
            merged.append(cleaned)
        return merged

    @classmethod
    def read_text_candidates_from_local_file(cls, path: Path) -> list[str]:
        try:
            content = path.read_bytes()
        except Exception:
            return []
        return cls.extract_text_candidates_from_bytes(content, suffix=path.suffix)

    @classmethod
    def build_external_avatar_discovery_command(cls, directory: str) -> str:
        return (
            f"find {cls.quote(directory)} -maxdepth {MAX_EXTERNAL_AVATAR_DISCOVERY_DEPTH} -type f 2>/dev/null | "
            "while read f; do stat -c '%n|%s|%Y' \"$f\" 2>/dev/null || true; done | "
            f"head -n {MAX_EXTERNAL_AVATAR_SCAN_LINES}"
        )

    @classmethod
    def discover_external_avatar_files(cls, client: Any, external_root: str) -> list[RemoteFileInfo]:
        candidate_dirs = [
            f"{external_root}/cache/image_manager_disk_cache",
            f"{external_root}/cache/image_manager_disk_cache_static",
        ]
        collected: list[RemoteFileInfo] = []
        for directory in candidate_dirs:
            if not cls.path_exists(client, directory):
                continue
            command = cls.build_external_avatar_discovery_command(directory)
            try:
                output = cls.run_adb_shell(client, command)
            except Exception:
                output = ""
            for line in output.splitlines():
                cleaned = line.strip()
                if not cleaned or "|" not in cleaned:
                    continue
                try:
                    remote_path, size, mtime = cleaned.split("|", 2)
                    collected.append(RemoteFileInfo(remote_path=remote_path.strip(), size=cls.parse_int(size, 0), mtime=cls.parse_int(mtime, 0)))
                except Exception:
                    continue
        collected.sort(key=lambda item: (item.mtime, -item.size, item.name), reverse=True)
        return collected[:30]

    @classmethod
    def copy_remote_file(cls, client: Any, src: str, dst: str) -> None:
        dst_dir = str(Path(dst).parent).replace("\\", "/")
        cls.run_adb_shell(client, f"mkdir -p {cls.quote(dst_dir)}")
        cls.run_adb_shell(client, f"cp {cls.quote(src)} {cls.quote(dst)} 2>/dev/null || cat {cls.quote(src)} > {cls.quote(dst)}")
        cls.run_adb_shell(client, f"chmod 644 {cls.quote(dst)} 2>/dev/null || true")

    @classmethod
    def download_or_reuse_remote_file(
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
        if cached.get("size") == file_info.size and cached.get("mtime") == file_info.mtime and local_path.exists():
            return LocalArtifact(remote_path=file_info.remote_path, local_path=local_path, reused=True, size=file_info.size, mtime=file_info.mtime)
        exported_remote = f"{remote_export_dir.rstrip('/')}/{basename}"
        try:
            cls.copy_remote_file(client, file_info.remote_path, exported_remote)
            content = client.download_file(exported_remote)
            local_path.write_bytes(content)
            manifest_artifacts[file_info.remote_path] = {
                "bucket": local_dir.name,
                "local_path": str(local_path),
                "size": file_info.size,
                "mtime": file_info.mtime,
                "cached_at": datetime.now(timezone.utc).isoformat(),
            }
            cls.save_cache_manifest(device_id, manifest)
            return LocalArtifact(remote_path=file_info.remote_path, local_path=local_path, reused=False, size=file_info.size, mtime=file_info.mtime)
        except Exception as exc:
            logger.warning("下载云机文件失败: {} -> {} ({})", file_info.remote_path, exported_remote, exc)
            return None

    @classmethod
    def download_shared_prefs(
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
        local_dir = cls.device_cache_dir(device_id, "prefs")
        for file_info in cls.discover_shared_pref_files(client, data_root):
            stats["selected"] += 1
            artifact = cls.download_or_reuse_remote_file(client, device_id=device_id, file_info=file_info, local_dir=local_dir, remote_export_dir=remote_export_dir, manifest=manifest)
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
    def download_mmkv_artifacts(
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
        local_dir = cls.device_cache_dir(device_id, "mmkv")
        for file_info in cls.discover_mmkv_files(client, data_root):
            stats["selected"] += 1
            artifact = cls.download_or_reuse_remote_file(client, device_id=device_id, file_info=file_info, local_dir=local_dir, remote_export_dir=remote_export_dir, manifest=manifest)
            if not artifact:
                continue
            local_files.append(str(artifact.local_path))
            stats["reused" if artifact.reused else "downloaded"] += 1
            texts.extend(cls.read_text_candidates_from_local_file(artifact.local_path))
        return texts, local_files, stats

    @classmethod
    def download_database_artifacts(
        cls,
        client: Any,
        *,
        device_id: int,
        data_root: str,
        remote_export_dir: str,
        manifest: dict[str, Any],
        database_name_filter: Optional[Iterable[str]] = None,
        database_companion_suffixes: Optional[Iterable[str]] = None,
    ) -> tuple[list[Path], dict[str, int]]:
        local_paths: list[Path] = []
        stats = {"selected": 0, "downloaded": 0, "reused": 0}
        local_dir = cls.device_cache_dir(device_id, "databases")
        companion_suffixes = cls.normalize_database_companion_suffixes(database_companion_suffixes)
        main_files, companions = cls.discover_database_files(
            client,
            data_root,
            database_name_filter=database_name_filter,
            database_companion_suffixes=companion_suffixes,
        )
        for file_info in main_files:
            stats["selected"] += 1
            main_artifact = cls.download_or_reuse_remote_file(client, device_id=device_id, file_info=file_info, local_dir=local_dir, remote_export_dir=remote_export_dir, manifest=manifest)
            if not main_artifact:
                continue
            local_paths.append(main_artifact.local_path)
            stats["reused" if main_artifact.reused else "downloaded"] += 1
            for stale_suffix in set(DEFAULT_DATABASE_COMPANION_SUFFIXES) - set(companion_suffixes):
                stale_local = local_dir / f"{file_info.name}{stale_suffix}"
                if stale_local.exists():
                    try:
                        stale_local.unlink()
                    except Exception:
                        pass
            for suffix in companion_suffixes:
                companion_info = companions.get(f"{file_info.remote_path}{suffix}")
                if not companion_info:
                    stale_local = local_dir / f"{file_info.name}{suffix}"
                    if stale_local.exists():
                        try:
                            stale_local.unlink()
                        except Exception:
                            pass
                    continue
                companion_artifact = cls.download_or_reuse_remote_file(client, device_id=device_id, file_info=companion_info, local_dir=local_dir, remote_export_dir=remote_export_dir, manifest=manifest)
                if companion_artifact:
                    local_paths.append(companion_artifact.local_path)
                    stats["reused" if companion_artifact.reused else "downloaded"] += 1
        return local_paths, stats

    @classmethod
    def download_external_text_artifacts(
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
        local_dir = cls.device_cache_dir(device_id, "external-text")
        for file_info in cls.discover_external_text_files(client, external_root):
            stats["selected"] += 1
            artifact = cls.download_or_reuse_remote_file(client, device_id=device_id, file_info=file_info, local_dir=local_dir, remote_export_dir=remote_export_dir, manifest=manifest)
            if not artifact:
                continue
            local_files.append(str(artifact.local_path))
            stats["reused" if artifact.reused else "downloaded"] += 1
            texts.extend(cls.read_text_candidates_from_local_file(artifact.local_path))
        return texts, local_files, stats

    @classmethod
    def avatar_candidate_priority(cls, *, width: int, height: int, bytes_size: int, mtime: int) -> tuple[int, int, int, int]:
        square_score = 1 if width and height and abs(width - height) <= 8 else 0
        size_score = 1 if 48 <= min(width, height) <= 400 else 0
        byte_score = 1 if 500 <= bytes_size <= 120_000 else 0
        return (square_score + size_score + byte_score, min(width, height), bytes_size, mtime)

    @classmethod
    def prefer_avatar_url_candidate(
        cls,
        candidates: Iterable[str],
        *,
        current: Optional[str] = None,
    ) -> Optional[str]:
        ranked: list[tuple[tuple[int, int, int, int], str]] = []
        current_text = cls.clean_text(current, max_length=1200)
        for index, candidate in enumerate(candidates):
            text = cls.clean_text(candidate, max_length=1200)
            if not text or not cls.is_avatar_like_url(text):
                continue
            lowered = text.lower()
            width_match = re.search(r"/w/(\d+)", lowered)
            width = cls.parse_int(width_match.group(1), 0) if width_match else 0
            ranked.append(
                (
                    (
                        2 if cls.is_xhs_avatar_reference(text) else 1,
                        1 if width >= 360 else 0,
                        width,
                        index,
                    ),
                    text,
                )
            )
        if not ranked:
            return current_text
        ranked.sort(key=lambda item: item[0], reverse=True)
        selected = ranked[0][1]
        if current_text and current_text == selected:
            return current_text
        return selected

    @classmethod
    def download_external_avatar_candidates(
        cls,
        client: Any,
        *,
        device_id: int,
        external_root: str,
        remote_export_dir: str,
        manifest: dict[str, Any],
    ) -> tuple[Optional[str], list[str], dict[str, int]]:
        local_dir = cls.device_cache_dir(device_id, "avatar-candidates")
        stats = {"selected": 0, "downloaded": 0, "reused": 0}
        candidates: list[tuple[tuple[int, int, int], str]] = []
        exported_paths: list[str] = []
        for file_info in cls.discover_external_avatar_files(client, external_root):
            stats["selected"] += 1
            artifact = cls.download_or_reuse_remote_file(client, device_id=device_id, file_info=file_info, local_dir=local_dir, remote_export_dir=remote_export_dir, manifest=manifest)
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
            if width <= 0 or height <= 0 or abs(width - height) > 8:
                continue
            if min(width, height) < 48 or max(width, height) > 400:
                continue
            suffix = ".jpg" if fmt in {"jpeg", "jpg"} else f".{fmt}"
            public_local_path = artifact.local_path
            if artifact.local_path.suffix.lower() != suffix:
                public_local_path = artifact.local_path.with_suffix(suffix)
                if not public_local_path.exists():
                    public_local_path.write_bytes(artifact.local_path.read_bytes())
            candidates.append((cls.avatar_candidate_priority(width=width, height=height, bytes_size=artifact.local_path.stat().st_size, mtime=file_info.mtime), str(public_local_path)))
        if not candidates:
            return None, exported_paths, stats
        candidates.sort(reverse=True)
        return candidates[0][1], exported_paths, stats

    @classmethod
    def local_asset_to_public_url(cls, local_path: Optional[str]) -> Optional[str]:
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
    def remote_avatar_extension(cls, url: str, content_type: Optional[str] = None) -> str:
        normalized = str(url or "").lower()
        content_type = str(content_type or "").lower()
        if "png" in content_type or normalized.endswith(".png"):
            return ".png"
        if "webp" in content_type or normalized.endswith(".webp"):
            return ".webp"
        return ".jpg"

    @classmethod
    def cache_remote_avatar(cls, url: Optional[str]) -> tuple[Optional[str], Optional[str]]:
        clean_url = cls.clean_text(url, max_length=2000)
        if not clean_url or not str(clean_url).lower().startswith(("http://", "https://")):
            return None, None
        if not cls.is_xhs_avatar_reference(clean_url):
            return None, None
        try:
            cache_key = hashlib.sha1(clean_url.encode("utf-8", errors="ignore")).hexdigest()
            MESSAGE_CENTER_REMOTE_AVATAR_ROOT.mkdir(parents=True, exist_ok=True)
            for suffix in (".jpg", ".png", ".webp"):
                existing = MESSAGE_CENTER_REMOTE_AVATAR_ROOT / f"{cache_key}{suffix}"
                if existing.exists() and existing.stat().st_size > 0:
                    return cls.local_asset_to_public_url(str(existing)), str(existing)
            response = requests.get(clean_url, timeout=8)
            response.raise_for_status()
            content_type = response.headers.get("content-type", "")
            if "image" not in content_type.lower():
                return None, None
            body = response.content
            if not body or len(body) > MAX_REMOTE_AVATAR_BYTES:
                return None, None
            suffix = cls.remote_avatar_extension(clean_url, content_type)
            local_path = MESSAGE_CENTER_REMOTE_AVATAR_ROOT / f"{cache_key}{suffix}"
            local_path.write_bytes(body)
            return cls.local_asset_to_public_url(str(local_path)), str(local_path)
        except Exception:
            return None, None

    @classmethod
    def promote_avatar_candidate(
        cls,
        *,
        device_id: int,
        candidate_path: Optional[str],
    ) -> tuple[Optional[str], Optional[str]]:
        if not candidate_path:
            return None, None

        try:
            source = Path(candidate_path).resolve()
        except Exception:
            return None, None

        if not source.exists() or not source.is_file():
            return None, None

        try:
            stat = source.stat()
        except Exception:
            return None, None

        suffix = source.suffix.lower() or ".jpg"
        safe_suffix = suffix if suffix in {".jpg", ".jpeg", ".png", ".webp"} else ".jpg"
        target_name = f"{device_id}-{cls.stable_hash(device_id, source.name, stat.st_size, int(stat.st_mtime))[:24]}{safe_suffix}"
        target_path = MESSAGE_CENTER_REMOTE_AVATAR_ROOT / target_name
        target_path.parent.mkdir(parents=True, exist_ok=True)

        try:
            if (not target_path.exists()) or target_path.stat().st_size != stat.st_size:
                target_path.write_bytes(source.read_bytes())
        except Exception:
            return None, None

        return cls.local_asset_to_public_url(str(target_path)), str(target_path)

    @classmethod
    def apply_avatar_candidate_fallback(
        cls,
        owner_profile: dict[str, Any],
        *,
        device_id: int,
        best_avatar_path: Optional[str],
        prefer_local_avatar: bool = False,
    ) -> dict[str, Any]:
        normalized = dict(owner_profile or {})
        has_avatar_url = bool(normalized.get("owner_avatar_url"))
        has_local_avatar = bool(normalized.get("owner_avatar_local_path"))
        if prefer_local_avatar and has_avatar_url and not has_local_avatar:
            public_url, local_path = cls.cache_remote_avatar(normalized.get("owner_avatar_url"))
            if local_path:
                normalized["owner_avatar_local_path"] = local_path
                if public_url:
                    normalized["owner_avatar_url"] = public_url
                return normalized
        if has_avatar_url and (has_local_avatar or not prefer_local_avatar):
            return normalized
        if has_local_avatar:
            return normalized

        owner_name = cls.clean_text(normalized.get("owner_name"), max_length=120)
        owner_user_id = cls.clean_text(normalized.get("owner_user_id"), max_length=120)
        if not owner_name and not owner_user_id:
            return normalized

        public_url, local_path = cls.promote_avatar_candidate(device_id=device_id, candidate_path=best_avatar_path)
        if public_url or local_path:
            if public_url and not has_avatar_url:
                normalized["owner_avatar_url"] = public_url
            if local_path:
                normalized["owner_avatar_local_path"] = local_path
        return normalized

    @staticmethod
    def owner_profile_has_avatar(owner_profile: Optional[dict[str, Any]]) -> bool:
        profile = dict(owner_profile or {})
        return bool(profile.get("owner_avatar_url") or profile.get("owner_avatar_local_path"))

    @classmethod
    def merge_owner_profile(cls, base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
        merged = dict(base)
        for key, value in override.items():
            if value in (None, ""):
                continue
            current = merged.get(key)
            if current in (None, ""):
                merged[key] = value
                continue
            if key == "owner_name":
                if cls.is_generated_owner_name(current) and not cls.is_generated_owner_name(value):
                    merged[key] = value
            elif key == "owner_red_id":
                if not cls.is_numeric_owner_uid(current) and cls.is_numeric_owner_uid(value):
                    merged[key] = value
            elif key == "owner_internal_user_id":
                if not cls.is_hex_owner_uid(current) and cls.is_hex_owner_uid(value):
                    merged[key] = value
            elif key == "owner_user_id":
                if not cls.is_hex_owner_uid(current) and cls.is_hex_owner_uid(value):
                    merged[key] = value
            elif key in {"owner_avatar_url", "owner_avatar_local_path"}:
                if cls.is_xhs_avatar_reference(value) and not cls.is_xhs_avatar_reference(current):
                    merged[key] = value
        return merged

    @classmethod
    def extract_database_passwords_from_texts(cls, texts: Iterable[str]) -> dict[str, str]:
        passwords: dict[str, str] = {}
        for text in texts:
            if not text:
                continue
            if "msg" not in passwords:
                match = MSG_DB_PASSWORD_RE.search(text)
                if match:
                    passwords["msg"] = match.group(1)
            if "relation" not in passwords:
                match = RELATION_DB_PASSWORD_RE.search(text)
                if match:
                    passwords["relation"] = match.group(1)
            if "msg" in passwords and "relation" in passwords:
                break
        return passwords

    @classmethod
    def collect_device_artifacts(
        cls,
        client: Any,
        *,
        device_id: int,
        remote_export_dir: str,
        initial_owner_profile: Optional[dict[str, Any]] = None,
        include_external_text: bool = True,
        include_prefs: bool = True,
        include_mmkv: bool = True,
        include_databases: bool = True,
        include_avatars: bool = True,
        prefer_local_avatar: bool = False,
        database_name_filter: Optional[Iterable[str]] = None,
        database_companion_suffixes: Optional[Iterable[str]] = None,
    ) -> XHSReadonlyScanResult:
        owner_profile = dict(initial_owner_profile or {})
        owner_profile.setdefault("owner_name", None)
        owner_profile.setdefault("owner_user_id", None)
        owner_profile.setdefault("owner_red_id", None)
        owner_profile.setdefault("owner_internal_user_id", None)
        owner_profile.setdefault("owner_avatar_url", None)
        owner_profile.setdefault("owner_avatar_local_path", None)
        best_avatar_path: Optional[str] = None
        warnings: list[str] = []
        local_files: list[str] = []
        db_paths: list[Path] = []
        database_passwords: dict[str, str] = cls.load_cached_database_passwords(device_id)
        manifest = cls.load_cache_manifest(device_id)
        stats: dict[str, Any] = {
            "cache_enabled": True,
            "pref": {"selected": 0, "downloaded": 0, "reused": 0},
            "mmkv": {"selected": 0, "downloaded": 0, "reused": 0},
            "database": {"selected": 0, "downloaded": 0, "reused": 0},
            "external_text": {"selected": 0, "downloaded": 0, "reused": 0},
            "avatar_candidates": {"selected": 0, "downloaded": 0, "reused": 0},
        }

        external_root: Optional[str] = None
        if include_external_text or include_avatars:
            external_root = cls.resolve_external_data_root(client)
            if not external_root:
                warnings.append("未找到小红书外置数据目录")
            else:
                if include_external_text:
                    external_texts, external_files, external_stats = cls.download_external_text_artifacts(
                        client,
                        device_id=device_id,
                        external_root=external_root,
                        remote_export_dir=remote_export_dir,
                        manifest=manifest,
                    )
                    stats["external_text"] = external_stats
                    local_files.extend(external_files)
                    owner_profile = cls.merge_owner_profile(owner_profile, cls.extract_owner_profile_from_texts(external_texts))

        if include_prefs or include_mmkv or include_databases:
            data_root = cls.resolve_data_root(client)
            if not data_root:
                warnings.append("未找到可直接读取的小红书应用私有目录，已仅使用外置/系统文件")
            else:
                if include_prefs:
                    pref_texts, pref_files, pref_stats = cls.download_shared_prefs(
                        client,
                        device_id=device_id,
                        data_root=data_root,
                        remote_export_dir=remote_export_dir,
                        manifest=manifest,
                    )
                    stats["pref"] = pref_stats
                    local_files.extend(pref_files)
                    owner_profile = cls.merge_owner_profile(owner_profile, cls.extract_owner_profile_from_texts(pref_texts))
                    database_passwords.update(cls.extract_database_passwords_from_texts(pref_texts))
                if include_mmkv:
                    mmkv_texts, mmkv_files, mmkv_stats = cls.download_mmkv_artifacts(
                        client,
                        device_id=device_id,
                        data_root=data_root,
                        remote_export_dir=remote_export_dir,
                        manifest=manifest,
                    )
                    stats["mmkv"] = mmkv_stats
                    local_files.extend(path for path in mmkv_files if path not in local_files)
                    owner_profile = cls.merge_owner_profile(owner_profile, cls.extract_owner_profile_from_texts(mmkv_texts))
                    database_passwords.update(cls.extract_database_passwords_from_texts(mmkv_texts))
                if include_databases:
                    db_paths, database_stats = cls.download_database_artifacts(
                        client,
                        device_id=device_id,
                        data_root=data_root,
                        remote_export_dir=remote_export_dir,
                        manifest=manifest,
                        database_name_filter=database_name_filter,
                        database_companion_suffixes=database_companion_suffixes,
                    )
                    stats["database"] = database_stats
                    local_files.extend(str(path) for path in db_paths)
                    if database_stats.get("reused") and not database_stats.get("downloaded"):
                        warnings.append("本次复用了缓存库文件，未重复拉取小红书数据库")

        if database_passwords:
            cls.save_cached_database_passwords(device_id, database_passwords)

        should_scan_avatar_candidates = bool(
            include_avatars
            and external_root
            and not cls.owner_profile_has_avatar(owner_profile)
        )
        if should_scan_avatar_candidates:
            best_avatar_path, avatar_files, avatar_stats = cls.download_external_avatar_candidates(
                client,
                device_id=device_id,
                external_root=external_root,
                remote_export_dir=remote_export_dir,
                manifest=manifest,
            )
            stats["avatar_candidates"] = avatar_stats
            local_files.extend(path for path in avatar_files if path not in local_files)

        owner_profile = cls.apply_avatar_candidate_fallback(
            owner_profile,
            device_id=device_id,
            best_avatar_path=best_avatar_path,
            prefer_local_avatar=prefer_local_avatar,
        )

        return XHSReadonlyScanResult(
            owner_profile=owner_profile,
            local_files=local_files,
            warnings=warnings,
            db_paths=db_paths,
            stats=stats,
            database_passwords=database_passwords,
        )

    @classmethod
    def collect_cached_device_artifacts(
        cls,
        *,
        device_id: int,
        initial_owner_profile: Optional[dict[str, Any]] = None,
        include_external_text: bool = True,
        include_prefs: bool = True,
        include_mmkv: bool = True,
        include_databases: bool = True,
        include_avatars: bool = True,
        prefer_local_avatar: bool = False,
        database_name_filter: Optional[Iterable[str]] = None,
        database_companion_suffixes: Optional[Iterable[str]] = None,
    ) -> XHSReadonlyScanResult:
        owner_profile = dict(initial_owner_profile or {})
        owner_profile.setdefault("owner_name", None)
        owner_profile.setdefault("owner_user_id", None)
        owner_profile.setdefault("owner_red_id", None)
        owner_profile.setdefault("owner_internal_user_id", None)
        owner_profile.setdefault("owner_avatar_url", None)
        owner_profile.setdefault("owner_avatar_local_path", None)
        best_avatar_path: Optional[str] = None
        warnings: list[str] = []
        local_files: list[str] = []
        db_paths: list[Path] = []
        database_passwords: dict[str, str] = cls.load_cached_database_passwords(device_id)
        stats: dict[str, Any] = {
            "cache_enabled": True,
            "pref": {"selected": 0, "downloaded": 0, "reused": 0},
            "mmkv": {"selected": 0, "downloaded": 0, "reused": 0},
            "database": {"selected": 0, "downloaded": 0, "reused": 0},
            "external_text": {"selected": 0, "downloaded": 0, "reused": 0},
            "avatar_candidates": {"selected": 0, "downloaded": 0, "reused": 0},
        }

        cache_root = MESSAGE_CENTER_CACHE_ROOT / str(device_id)
        if not cache_root.exists():
            warnings.append("设备接口不可达，且本地缓存不存在")
            return XHSReadonlyScanResult(
                owner_profile=owner_profile,
                local_files=local_files,
                warnings=warnings,
                db_paths=db_paths,
                stats=stats,
                database_passwords=database_passwords,
            )

        warnings.append("设备接口不可达，已回退使用本地缓存")

        def existing_files(bucket: str) -> list[Path]:
            bucket_dir = cache_root / bucket
            if not bucket_dir.exists():
                return []
            return sorted([path for path in bucket_dir.rglob("*") if path.is_file()])

        if include_external_text:
            external_files = existing_files("external-text")
            stats["external_text"]["selected"] = len(external_files)
            stats["external_text"]["reused"] = len(external_files)
            external_texts: list[str] = []
            for path in external_files:
                local_files.append(str(path))
                external_texts.extend(cls.read_text_candidates_from_local_file(path))
            owner_profile = cls.merge_owner_profile(owner_profile, cls.extract_owner_profile_from_texts(external_texts))

        if include_prefs:
            pref_files = existing_files("prefs")
            stats["pref"]["selected"] = len(pref_files)
            stats["pref"]["reused"] = len(pref_files)
            pref_texts: list[str] = []
            for path in pref_files:
                local_files.append(str(path))
                try:
                    pref_texts.append(path.read_text(encoding="utf-8", errors="ignore"))
                except Exception:
                    continue
            owner_profile = cls.merge_owner_profile(owner_profile, cls.extract_owner_profile_from_texts(pref_texts))
            database_passwords.update(cls.extract_database_passwords_from_texts(pref_texts))

        if include_mmkv:
            mmkv_files = existing_files("mmkv")
            stats["mmkv"]["selected"] = len(mmkv_files)
            stats["mmkv"]["reused"] = len(mmkv_files)
            mmkv_texts: list[str] = []
            for path in mmkv_files:
                local_files.append(str(path))
                mmkv_texts.extend(cls.read_text_candidates_from_local_file(path))
            owner_profile = cls.merge_owner_profile(owner_profile, cls.extract_owner_profile_from_texts(mmkv_texts))
            database_passwords.update(cls.extract_database_passwords_from_texts(mmkv_texts))

        if include_databases:
            allowed_names = {name.lower() for name in cls.normalize_database_name_filter(database_name_filter)}
            allowed_suffixes = cls.normalize_database_companion_suffixes(database_companion_suffixes)
            db_files = [
                path
                for path in existing_files("databases")
                if not allowed_names or path.name.lower() in allowed_names or any(path.name.lower() == f"{name}{suffix}" for name in allowed_names for suffix in allowed_suffixes)
            ]
            stats["database"]["selected"] = len(db_files)
            stats["database"]["reused"] = len(db_files)
            db_paths.extend(path for path in db_files if path.exists())
            local_files.extend(str(path) for path in db_paths if str(path) not in local_files)

        if database_passwords:
            cls.save_cached_database_passwords(device_id, database_passwords)

        should_scan_avatar_candidates = bool(
            include_avatars and not cls.owner_profile_has_avatar(owner_profile)
        )
        if should_scan_avatar_candidates:
            avatar_files = existing_files("avatar-candidates")
            stats["avatar_candidates"]["selected"] = len(avatar_files)
            stats["avatar_candidates"]["reused"] = len(avatar_files)
            candidates: list[tuple[tuple[int, int, int], str]] = []
            for path in avatar_files:
                local_files.append(str(path))
                if Image is None:
                    continue
                try:
                    with Image.open(path) as image_obj:
                        width, height = image_obj.size
                        fmt = str(image_obj.format or "").lower()
                except Exception:
                    continue
                if fmt not in {"jpeg", "jpg", "png", "webp"}:
                    continue
                if width <= 0 or height <= 0 or abs(width - height) > 8:
                    continue
                if min(width, height) < 48 or max(width, height) > 400:
                    continue
                suffix = ".jpg" if fmt in {"jpeg", "jpg"} else f".{fmt}"
                public_local_path = path
                if path.suffix.lower() != suffix:
                    public_local_path = path.with_suffix(suffix)
                    if not public_local_path.exists():
                        public_local_path.write_bytes(path.read_bytes())
                mtime = int(path.stat().st_mtime)
                candidates.append((cls.avatar_candidate_priority(width=width, height=height, bytes_size=path.stat().st_size, mtime=mtime), str(public_local_path)))
            if candidates:
                candidates.sort(reverse=True)
                best_avatar_path = candidates[0][1]

        owner_profile = cls.apply_avatar_candidate_fallback(
            owner_profile,
            device_id=device_id,
            best_avatar_path=best_avatar_path,
            prefer_local_avatar=prefer_local_avatar,
        )

        return XHSReadonlyScanResult(
            owner_profile=owner_profile,
            local_files=local_files,
            warnings=warnings,
            db_paths=db_paths,
            stats=stats,
            database_passwords=database_passwords,
        )
