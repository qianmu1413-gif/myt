from __future__ import annotations

import contextlib
import json
import re
import sqlite3
import threading
from pathlib import Path
from typing import Callable, Iterable

try:  # macOS/Linux
    import fcntl  # type: ignore
except Exception:  # pragma: no cover
    fcntl = None


PROJECT_ROOT = Path(__file__).resolve().parents[3]
HISTORY_ROOT = PROJECT_ROOT / "run-logs" / "profile-pools"
NICKNAME_HISTORY_PATH = HISTORY_ROOT / "used_nicknames.json"
AVATAR_HISTORY_PATH = HISTORY_ROOT / "used_avatars.json"
BACKUP_NICKNAME_ROOT = PROJECT_ROOT / "小红书专属备份汇总" / "local_packed_backups"
ACCOUNT_DB_PATH = PROJECT_ROOT / "backend" / "moyunteng.db"
CHECKPOINT_ROOT = PROJECT_ROOT / "run-logs" / "checkpoints"
SCHEDULER_ROOT = PROJECT_ROOT / "run-logs" / "scheduler"
NICKNAME_HISTORY_LIMIT = 200_000
AVATAR_HISTORY_LIMIT = 100_000
_HISTORY_LOCK = threading.RLock()


class XHSProfileHistory:
    _BACKUP_NICKNAME_CACHE: list[str] | None = None
    _BACKUP_NICKNAME_CACHE_SIGNATURE: tuple[int, int] | None = None
    _EXTERNAL_NICKNAME_CACHE: list[str] | None = None
    _EXTERNAL_NICKNAME_CACHE_SIGNATURE: tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]] | None = None

    @staticmethod
    def _ensure_root() -> None:
        HISTORY_ROOT.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _load_json(path: Path) -> list[str]:
        try:
            data = json.loads(path.read_text("utf-8"))
            if isinstance(data, list):
                return [str(item).strip() for item in data if str(item).strip()]
        except Exception:
            pass
        return []

    @staticmethod
    def _load_json_unlocked(path: Path) -> list[str]:
        return XHSProfileHistory._load_json(path)

    @staticmethod
    def _save_json(path: Path, items: Iterable[str], *, limit: int = NICKNAME_HISTORY_LIMIT) -> None:
        values = []
        seen = set()
        for item in items:
            text = str(item).strip()
            if not text or text in seen:
                continue
            seen.add(text)
            values.append(text)
        path.write_text(json.dumps(values[:limit], ensure_ascii=False, indent=2), encoding="utf-8")

    @staticmethod
    def _save_json_unlocked(path: Path, items: Iterable[str], *, limit: int = NICKNAME_HISTORY_LIMIT) -> None:
        XHSProfileHistory._save_json(path, items, limit=limit)

    @classmethod
    @contextlib.contextmanager
    def _locked_path(cls, path: Path):
        cls._ensure_root()
        lock_path = path.with_suffix(path.suffix + ".lock")
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with open(lock_path, "a+b") as lock_file:
            if fcntl is not None:
                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                if fcntl is not None:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)

    @staticmethod
    def _nickname_sig(value: str) -> str:
        return re.sub(r"[^a-zA-Z0-9\u4e00-\u9fff]+", "", str(value or "").lower())

    @staticmethod
    def _is_generated_xhs_nickname(value: str) -> bool:
        text = str(value or "").strip()
        return bool(text) and bool(re.fullmatch(r"(?:小红薯|红薯|用户|新用户)[0-9A-Za-z]{1,12}", text, flags=re.I))

    @staticmethod
    def _normalize_backup_nickname(value: str) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        if text.startswith("{") or text.startswith("["):
            return ""
        if re.search(r"[/\\]", text) or re.search(r"https?://", text, flags=re.I):
            return ""
        text = re.sub(r"\s*/\s*[A-Za-z0-9_-]+$", "", text)
        text = re.sub(r"-(?:\d{6,}|[a-z0-9]{12,})$", "", text, flags=re.I)
        text = re.sub(r"\s+", " ", text).strip()
        if not re.search(r"[A-Za-z\u4e00-\u9fff]", text):
            return ""
        if XHSProfileHistory._is_generated_xhs_nickname(text):
            return ""
        return text[:30]

    @classmethod
    def _remember_external_nickname(cls, values: list[str], seen: set[str], raw: object) -> None:
        if not isinstance(raw, (str, int, float)):
            return
        normalized = cls._normalize_backup_nickname(str(raw))
        if not normalized or normalized in seen:
            return
        seen.add(normalized)
        values.append(normalized)

    @staticmethod
    def _file_group_signature(paths: Iterable[Path]) -> tuple[int, int, int]:
        count = 0
        latest_mtime_ns = 0
        total_size = 0
        for path in paths:
            try:
                if not path.is_file():
                    continue
                stat = path.stat()
            except Exception:
                continue
            count += 1
            latest_mtime_ns = max(latest_mtime_ns, int(stat.st_mtime_ns))
            total_size += int(stat.st_size)
        return (count, latest_mtime_ns, total_size)

    @classmethod
    def _external_nickname_cache_signature(cls) -> tuple[tuple[int, int, int], tuple[int, int, int], tuple[int, int, int]]:
        db_paths = [ACCOUNT_DB_PATH]
        checkpoint_paths = CHECKPOINT_ROOT.glob("*.json") if CHECKPOINT_ROOT.exists() else []
        scheduler_paths = SCHEDULER_ROOT.rglob("scheduler_state.db") if SCHEDULER_ROOT.exists() else []
        return (
            cls._file_group_signature(db_paths),
            cls._file_group_signature(checkpoint_paths),
            cls._file_group_signature(scheduler_paths),
        )

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
        try:
            row = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=? LIMIT 1",
                (table_name,),
            ).fetchone()
        except Exception:
            return False
        return row is not None

    @classmethod
    def _read_sqlite_nickname_rows(cls, path: Path, seen: set[str]) -> list[str]:
        if not path.exists() or not path.is_file():
            return []
        values: list[str] = []
        try:
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=0.2)
            conn.row_factory = sqlite3.Row
        except Exception:
            return []
        try:
            if cls._table_exists(conn, "accounts"):
                for row in conn.execute("SELECT nickname, display_name FROM accounts"):
                    cls._remember_external_nickname(values, seen, row["nickname"])
                    cls._remember_external_nickname(values, seen, row["display_name"])
            if cls._table_exists(conn, "account_profile_observations"):
                for row in conn.execute(
                    """
                    SELECT observed_name, observed_display_name, observed_nickname
                    FROM account_profile_observations
                    """
                ):
                    cls._remember_external_nickname(values, seen, row["observed_name"])
                    cls._remember_external_nickname(values, seen, row["observed_display_name"])
                    cls._remember_external_nickname(values, seen, row["observed_nickname"])
        except Exception:
            return values
        finally:
            with contextlib.suppress(Exception):
                conn.close()
        return values

    @classmethod
    def _extract_nicknames_from_json(cls, payload: object, values: list[str], seen: set[str], parent_key: str = "") -> None:
        name_keys = {
            "owner_name",
            "account_display",
            "nickname",
            "display_name",
            "observed_name",
            "observed_display_name",
            "observed_nickname",
            "profile_nickname",
            "final_nickname",
            "nickname_target",
            "nickname_applied",
        }
        nickname_value_keys = {"target_value", "requested_value", "current_value"}
        if isinstance(payload, dict):
            for key, value in payload.items():
                key_text = str(key or "").strip()
                if key_text in name_keys:
                    cls._remember_external_nickname(values, seen, value)
                elif "nickname" in parent_key.lower() and key_text in nickname_value_keys:
                    cls._remember_external_nickname(values, seen, value)
                if isinstance(value, (dict, list)):
                    cls._extract_nicknames_from_json(value, values, seen, key_text)
        elif isinstance(payload, list):
            for item in payload:
                cls._extract_nicknames_from_json(item, values, seen, parent_key)

    @classmethod
    def _load_checkpoint_nicknames(cls, seen: set[str]) -> list[str]:
        values: list[str] = []
        if not CHECKPOINT_ROOT.exists():
            return values
        for path in CHECKPOINT_ROOT.glob("*.json"):
            if not path.is_file():
                continue
            try:
                payload = json.loads(path.read_text("utf-8"))
            except Exception:
                continue
            cls._extract_nicknames_from_json(payload, values, seen)
        return values

    @classmethod
    def _load_scheduler_state_nicknames(cls, seen: set[str]) -> list[str]:
        values: list[str] = []
        if not SCHEDULER_ROOT.exists():
            return values
        for path in SCHEDULER_ROOT.rglob("scheduler_state.db"):
            if not path.is_file():
                continue
            try:
                conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=0.2)
                conn.row_factory = sqlite3.Row
            except Exception:
                continue
            try:
                if not cls._table_exists(conn, "jobs"):
                    continue
                for row in conn.execute("SELECT nickname, result_json FROM jobs"):
                    cls._remember_external_nickname(values, seen, row["nickname"])
                    try:
                        payload = json.loads(row["result_json"] or "{}")
                    except Exception:
                        payload = {}
                    cls._extract_nicknames_from_json(payload, values, seen)
            except Exception:
                continue
            finally:
                with contextlib.suppress(Exception):
                    conn.close()
        return values

    @classmethod
    def _load_external_nicknames(cls) -> list[str]:
        signature = cls._external_nickname_cache_signature()
        if cls._EXTERNAL_NICKNAME_CACHE is not None and cls._EXTERNAL_NICKNAME_CACHE_SIGNATURE == signature:
            return list(cls._EXTERNAL_NICKNAME_CACHE)

        values: list[str] = []
        seen: set[str] = set()
        values.extend(cls._read_sqlite_nickname_rows(ACCOUNT_DB_PATH, seen))
        values.extend(cls._load_checkpoint_nicknames(seen))
        values.extend(cls._load_scheduler_state_nicknames(seen))

        cls._EXTERNAL_NICKNAME_CACHE = list(values)
        cls._EXTERNAL_NICKNAME_CACHE_SIGNATURE = signature
        return list(values)

    @classmethod
    def _backup_nickname_cache_signature(cls) -> tuple[int, int]:
        root = BACKUP_NICKNAME_ROOT
        if not root.exists():
            return (0, 0)
        count = 0
        latest_mtime_ns = 0
        for path in root.rglob("*.manifest.json"):
            if not path.is_file():
                continue
            count += 1
            try:
                latest_mtime_ns = max(latest_mtime_ns, path.stat().st_mtime_ns)
            except Exception:
                continue
        return (count, latest_mtime_ns)

    @classmethod
    def _load_backup_nicknames(cls) -> list[str]:
        signature = cls._backup_nickname_cache_signature()
        if cls._BACKUP_NICKNAME_CACHE is not None and cls._BACKUP_NICKNAME_CACHE_SIGNATURE == signature:
            return list(cls._BACKUP_NICKNAME_CACHE)

        values: list[str] = []
        seen = set()
        root = BACKUP_NICKNAME_ROOT
        if root.exists():
            for path in root.rglob("*.manifest.json"):
                if not path.is_file():
                    continue
                raw_values: list[str] = []
                stem = path.name.replace(".manifest.json", "")
                if "-xhs-app-" in stem:
                    raw_values.append(stem.split("-xhs-app-", 1)[0])
                try:
                    payload = json.loads(path.read_text("utf-8"))
                except Exception:
                    payload = {}
                if isinstance(payload, dict):
                    for key in ("owner_name", "account_display", "nickname", "display_name"):
                        raw_values.append(str(payload.get(key) or "").strip())
                    for bucket_key in ("xhs_account_summary", "account_summary", "profile", "owner_profile"):
                        bucket = payload.get(bucket_key)
                        if isinstance(bucket, dict):
                            for key in ("owner_name", "account_display", "nickname", "display_name"):
                                raw_values.append(str(bucket.get(key) or "").strip())
                for raw in raw_values:
                    normalized = cls._normalize_backup_nickname(raw)
                    if not normalized or normalized in seen:
                        continue
                    seen.add(normalized)
                    values.append(normalized)

        cls._BACKUP_NICKNAME_CACHE = list(values)
        cls._BACKUP_NICKNAME_CACHE_SIGNATURE = signature
        return list(values)

    @classmethod
    def _merge_with_backup_nicknames(cls, values: list[str]) -> list[str]:
        merged: list[str] = []
        seen = set()
        for item in list(values) + cls._load_backup_nicknames() + cls._load_external_nicknames():
            text = cls._normalize_backup_nickname(str(item or ""))
            if not text or text in seen:
                continue
            seen.add(text)
            merged.append(text)
        return merged

    @classmethod
    def get_used_nicknames(cls) -> list[str]:
        with _HISTORY_LOCK, cls._locked_path(NICKNAME_HISTORY_PATH):
            return cls._merge_with_backup_nicknames(cls._load_json_unlocked(NICKNAME_HISTORY_PATH))

    @classmethod
    def get_used_nicknames_unlocked(cls) -> list[str]:
        cls._ensure_root()
        return cls._merge_with_backup_nicknames(cls._load_json_unlocked(NICKNAME_HISTORY_PATH))

    @classmethod
    def remember_nicknames(cls, nicknames: Iterable[str]) -> None:
        with _HISTORY_LOCK, cls._locked_path(NICKNAME_HISTORY_PATH):
            current = cls._load_json_unlocked(NICKNAME_HISTORY_PATH)
            merged = list(current) + [
                normalized
                for item in nicknames
                if (normalized := cls._normalize_backup_nickname(str(item or "")))
            ]
            cls._save_json_unlocked(NICKNAME_HISTORY_PATH, merged)

    @classmethod
    def remember_nicknames_unlocked(cls, nicknames: Iterable[str]) -> None:
        cls._ensure_root()
        current = cls._load_json_unlocked(NICKNAME_HISTORY_PATH)
        merged = list(current) + [
            normalized
            for item in nicknames
            if (normalized := cls._normalize_backup_nickname(str(item or "")))
        ]
        cls._save_json_unlocked(NICKNAME_HISTORY_PATH, merged)

    @classmethod
    def reserve_nicknames_with_factory(cls, factory: Callable[[list[str]], list[str]]) -> list[str]:
        with _HISTORY_LOCK, cls._locked_path(NICKNAME_HISTORY_PATH):
            current_raw = cls._load_json_unlocked(NICKNAME_HISTORY_PATH)
            current = cls._merge_with_backup_nicknames(list(current_raw))
            generated = [
                normalized
                for item in factory(list(current))
                if (normalized := cls._normalize_backup_nickname(str(item or "")))
            ]
            merged = list(current_raw) + generated
            cls._save_json_unlocked(NICKNAME_HISTORY_PATH, merged)
            return generated

    @classmethod
    def get_used_avatar_keys(cls) -> list[str]:
        with _HISTORY_LOCK, cls._locked_path(AVATAR_HISTORY_PATH):
            return cls._load_json_unlocked(AVATAR_HISTORY_PATH)

    @classmethod
    def remember_avatar_keys(cls, avatar_keys: Iterable[str]) -> None:
        with _HISTORY_LOCK, cls._locked_path(AVATAR_HISTORY_PATH):
            current = cls._load_json_unlocked(AVATAR_HISTORY_PATH)
            merged = list(current) + [cls.normalize_avatar_key(item) for item in avatar_keys if cls.normalize_avatar_key(item)]
            cls._save_json_unlocked(AVATAR_HISTORY_PATH, merged, limit=AVATAR_HISTORY_LIMIT)

    @classmethod
    def get_avatar_history_unlocked(cls) -> list[str]:
        cls._ensure_root()
        return cls._load_json_unlocked(AVATAR_HISTORY_PATH)

    @classmethod
    def remember_avatar_keys_unlocked(cls, avatar_keys: Iterable[str]) -> None:
        cls._ensure_root()
        current = cls._load_json_unlocked(AVATAR_HISTORY_PATH)
        merged = list(current) + [cls.normalize_avatar_key(item) for item in avatar_keys if cls.normalize_avatar_key(item)]
        cls._save_json_unlocked(AVATAR_HISTORY_PATH, merged, limit=AVATAR_HISTORY_LIMIT)

    @staticmethod
    def normalize_avatar_key(value: str) -> str:
        text = str(value or "").strip()
        if not text:
            return ""
        return text.split(":", 1)[0].strip()

    @classmethod
    def nickname_seen(cls, candidate: str, *, include_similar: bool = True) -> bool:
        # 仅用于非锁内的外部检查；不要在 reserve_* 的 factory 里再调用这里。
        sig = cls._nickname_sig(candidate)
        for item in cls.get_used_nicknames():
            cur = cls._nickname_sig(item)
            if not cur:
                continue
            if sig == cur:
                return True
            if include_similar and (sig in cur or cur in sig):
                return True
        return False
