from __future__ import annotations

import contextlib
import json
import os
import re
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
_HISTORY_LOCK = threading.RLock()


class XHSProfileHistory:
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
    def _save_json(path: Path, items: Iterable[str], *, limit: int = 5000) -> None:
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
    def _save_json_unlocked(path: Path, items: Iterable[str], *, limit: int = 5000) -> None:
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

    @classmethod
    def get_used_nicknames(cls) -> list[str]:
        with _HISTORY_LOCK, cls._locked_path(NICKNAME_HISTORY_PATH):
            return cls._load_json_unlocked(NICKNAME_HISTORY_PATH)

    @classmethod
    def get_used_nicknames_unlocked(cls) -> list[str]:
        cls._ensure_root()
        return cls._load_json_unlocked(NICKNAME_HISTORY_PATH)

    @classmethod
    def remember_nicknames(cls, nicknames: Iterable[str]) -> None:
        with _HISTORY_LOCK, cls._locked_path(NICKNAME_HISTORY_PATH):
            current = cls._load_json_unlocked(NICKNAME_HISTORY_PATH)
            merged = list(current) + [str(item).strip() for item in nicknames if str(item).strip()]
            cls._save_json_unlocked(NICKNAME_HISTORY_PATH, merged)

    @classmethod
    def remember_nicknames_unlocked(cls, nicknames: Iterable[str]) -> None:
        cls._ensure_root()
        current = cls._load_json_unlocked(NICKNAME_HISTORY_PATH)
        merged = list(current) + [str(item).strip() for item in nicknames if str(item).strip()]
        cls._save_json_unlocked(NICKNAME_HISTORY_PATH, merged)

    @classmethod
    def reserve_nicknames_with_factory(cls, factory: Callable[[list[str]], list[str]]) -> list[str]:
        with _HISTORY_LOCK, cls._locked_path(NICKNAME_HISTORY_PATH):
            current = cls._load_json_unlocked(NICKNAME_HISTORY_PATH)
            generated = [str(item).strip() for item in factory(list(current)) if str(item).strip()]
            merged = list(current) + generated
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
            cls._save_json_unlocked(AVATAR_HISTORY_PATH, merged)

    @classmethod
    def get_avatar_history_unlocked(cls) -> list[str]:
        cls._ensure_root()
        return cls._load_json_unlocked(AVATAR_HISTORY_PATH)

    @classmethod
    def remember_avatar_keys_unlocked(cls, avatar_keys: Iterable[str]) -> None:
        cls._ensure_root()
        current = cls._load_json_unlocked(AVATAR_HISTORY_PATH)
        merged = list(current) + [cls.normalize_avatar_key(item) for item in avatar_keys if cls.normalize_avatar_key(item)]
        cls._save_json_unlocked(AVATAR_HISTORY_PATH, merged)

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
