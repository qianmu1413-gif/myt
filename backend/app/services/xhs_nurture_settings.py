from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from loguru import logger


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_SETTINGS_PATH = PROJECT_ROOT / "run-logs" / "settings" / "xhs_nurture_runtime.json"
MAX_PRIORITY_BLOGGER_COUNT = 100
MAX_PRIORITY_BLOGGER_LENGTH = 64

_SETTINGS_LOCK = threading.Lock()


def _settings_path(path: str | Path | None = None) -> Path:
    return Path(path) if path is not None else DEFAULT_SETTINGS_PATH


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _clean_text(value: Any, *, limit: int = 1000) -> str:
    return re.sub(r"\s+", " ", str(value or "").strip())[:limit]


def _normalize_identity_text(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "").strip()).lstrip("@＠").casefold()


def _iter_blogger_values(value: Any) -> Iterable[str]:
    if value is None:
        return ()
    if isinstance(value, str):
        raw_values = [value]
    elif isinstance(value, (list, tuple, set)):
        raw_values = [str(item or "") for item in value]
    else:
        raise ValueError("博主白名单必须是文本列表")
    return (
        part
        for raw_value in raw_values
        for part in re.split(r"[\r\n,，;；]+", raw_value)
    )


def normalize_priority_blogger_whitelist(value: Any, *, strict: bool = True) -> list[str]:
    normalized: list[str] = []
    seen: set[str] = set()
    try:
        raw_items = _iter_blogger_values(value)
    except ValueError:
        if strict:
            raise
        logger.warning("养号博主白名单格式损坏，将使用空名单")
        return []
    for raw_item in raw_items:
        item = _clean_text(raw_item, limit=MAX_PRIORITY_BLOGGER_LENGTH + 1).lstrip("@＠").strip()
        if not item:
            continue
        if len(item) > MAX_PRIORITY_BLOGGER_LENGTH:
            if strict:
                raise ValueError(f"博主账号“{item[:12]}…”超过 {MAX_PRIORITY_BLOGGER_LENGTH} 个字符")
            continue
        dedupe_key = item.casefold()
        if dedupe_key in seen:
            continue
        if len(normalized) >= MAX_PRIORITY_BLOGGER_COUNT:
            if strict:
                raise ValueError(f"博主白名单最多支持 {MAX_PRIORITY_BLOGGER_COUNT} 个账号")
            break
        seen.add(dedupe_key)
        normalized.append(item)
    return normalized


def _split_whitelist_identity(value: Any) -> dict[str, str]:
    text = _clean_text(value, limit=MAX_PRIORITY_BLOGGER_LENGTH)
    parts = [_clean_text(part, limit=MAX_PRIORITY_BLOGGER_LENGTH) for part in re.split(r"[|｜]", text)]
    parts = [part for part in parts if part]
    if len(parts) == 2 and re.fullmatch(r"[A-Za-z0-9_-]{4,40}", parts[1]):
        return {"nickname": parts[0], "red_id": parts[1]}
    return {"nickname": text, "red_id": ""}


def _identity_key(profile: dict[str, Any]) -> str:
    user_id = _normalize_identity_text(profile.get("user_id"))
    red_id = _normalize_identity_text(profile.get("red_id"))
    nickname = _normalize_identity_text(profile.get("nickname"))
    if user_id:
        return f"user:{user_id}"
    if red_id:
        return f"red:{red_id}"
    if nickname:
        return f"name:{nickname}"
    return ""


def _normalize_source_note_ids(value: Any) -> list[str]:
    if isinstance(value, str):
        values = re.split(r"[\r\n,，]+", value)
    elif isinstance(value, (list, tuple, set)):
        values = list(value)
    else:
        values = []
    result: list[str] = []
    seen: set[str] = set()
    for raw_value in values:
        item = _clean_text(raw_value, limit=128)
        key = item.casefold()
        if item and key not in seen:
            seen.add(key)
            result.append(item)
    return result[:500]


def _normalize_profile(value: Any, *, now: str | None = None) -> dict[str, Any] | None:
    if isinstance(value, str):
        raw: dict[str, Any] = _split_whitelist_identity(value)
    elif isinstance(value, dict):
        raw = value
    else:
        return None
    nickname = _clean_text(raw.get("nickname") or raw.get("author_name"), limit=64).lstrip("@＠").strip()
    red_id = _clean_text(raw.get("red_id") or raw.get("author_red_id") or raw.get("xhs_user_id"), limit=64)
    user_id = _clean_text(raw.get("user_id") or raw.get("author_id"), limit=128)
    avatar_url = _clean_text(raw.get("avatar_url") or raw.get("author_avatar_url"), limit=2000)
    note_ids = _normalize_source_note_ids(
        raw.get("source_note_ids") or ([raw.get("source_note_id")] if raw.get("source_note_id") else [])
    )
    try:
        explicit_count = max(0, int(raw.get("source_note_count") or 0))
    except (TypeError, ValueError):
        explicit_count = 0
    profile: dict[str, Any] = {
        "identity_key": "",
        "nickname": nickname,
        "red_id": red_id,
        "user_id": user_id,
        "avatar_url": avatar_url,
        "source_note_count": max(explicit_count, len(note_ids)),
        "source_note_ids": note_ids,
        "added_at": _clean_text(raw.get("added_at"), limit=64) or now or _utc_now(),
        "updated_at": _clean_text(raw.get("updated_at"), limit=64) or now or _utc_now(),
    }
    profile["identity_key"] = _identity_key(profile)
    return profile if profile["identity_key"] else None


def _profiles_compatible(left: dict[str, Any], right: dict[str, Any]) -> bool:
    for key in ("user_id", "red_id"):
        left_value = _normalize_identity_text(left.get(key))
        right_value = _normalize_identity_text(right.get(key))
        if left_value and right_value and left_value != right_value:
            return False
    return True


def _find_profile_index(profiles: list[dict[str, Any]], candidate: dict[str, Any]) -> int | None:
    candidate_user_id = _normalize_identity_text(candidate.get("user_id"))
    if candidate_user_id:
        for index, profile in enumerate(profiles):
            if _normalize_identity_text(profile.get("user_id")) == candidate_user_id:
                return index
    candidate_red_id = _normalize_identity_text(candidate.get("red_id"))
    if candidate_red_id:
        for index, profile in enumerate(profiles):
            if (
                _normalize_identity_text(profile.get("red_id")) == candidate_red_id
                and _profiles_compatible(profile, candidate)
            ):
                return index
    candidate_name = _normalize_identity_text(candidate.get("nickname"))
    if not candidate_name:
        return None
    matches: list[int] = []
    candidate_user_id = _normalize_identity_text(candidate.get("user_id"))
    candidate_red_id = _normalize_identity_text(candidate.get("red_id"))
    candidate_has_stable_id = bool(candidate_user_id or candidate_red_id)
    for index, profile in enumerate(profiles):
        if _normalize_identity_text(profile.get("nickname")) != candidate_name:
            continue
        if not _profiles_compatible(profile, candidate):
            continue
        profile_user_id = _normalize_identity_text(profile.get("user_id"))
        profile_red_id = _normalize_identity_text(profile.get("red_id"))
        profile_has_stable_id = bool(profile_user_id or profile_red_id)
        shares_stable_id = bool(
            (candidate_user_id and candidate_user_id == profile_user_id)
            or (candidate_red_id and candidate_red_id == profile_red_id)
        )
        if candidate_has_stable_id and profile_has_stable_id and not shares_stable_id:
            continue
        matches.append(index)
    return matches[0] if len(matches) == 1 else None


def _profile_content(profile: dict[str, Any]) -> tuple[Any, ...]:
    return (
        profile.get("identity_key") or "",
        profile.get("nickname") or "",
        profile.get("red_id") or "",
        profile.get("user_id") or "",
        profile.get("avatar_url") or "",
        int(profile.get("source_note_count") or 0),
        tuple(profile.get("source_note_ids") or []),
    )


def _merge_profile(existing: dict[str, Any], incoming: dict[str, Any], *, now: str) -> tuple[dict[str, Any], bool]:
    merged = dict(existing)
    for key in ("nickname", "avatar_url"):
        if incoming.get(key):
            merged[key] = incoming[key]
    for key in ("user_id", "red_id"):
        if not merged.get(key) and incoming.get(key):
            merged[key] = incoming[key]
    source_note_ids = _normalize_source_note_ids(
        list(existing.get("source_note_ids") or []) + list(incoming.get("source_note_ids") or [])
    )
    merged["source_note_ids"] = source_note_ids
    merged["source_note_count"] = max(
        int(existing.get("source_note_count") or 0),
        int(incoming.get("source_note_count") or 0),
        len(source_note_ids),
    )
    merged["identity_key"] = _identity_key(merged)
    merged["added_at"] = existing.get("added_at") or incoming.get("added_at") or now
    changed = _profile_content(merged) != _profile_content(existing)
    merged["updated_at"] = now if changed else (existing.get("updated_at") or now)
    return merged, changed


def normalize_priority_blogger_profiles(value: Any, *, strict: bool = True) -> list[dict[str, Any]]:
    if value is None:
        values: list[Any] = []
    elif isinstance(value, (list, tuple)):
        values = list(value)
    else:
        if strict:
            raise ValueError("博主资料必须是列表")
        return []
    now = _utc_now()
    profiles: list[dict[str, Any]] = []
    for value_item in values:
        candidate = _normalize_profile(value_item, now=now)
        if candidate is None:
            if strict:
                raise ValueError("博主资料至少需要昵称、小红书号或作者 ID")
            continue
        match_index = _find_profile_index(profiles, candidate)
        if match_index is None:
            if len(profiles) >= MAX_PRIORITY_BLOGGER_COUNT:
                if strict:
                    raise ValueError(f"博主白名单最多支持 {MAX_PRIORITY_BLOGGER_COUNT} 个账号")
                break
            profiles.append(candidate)
        else:
            profiles[match_index], _ = _merge_profile(profiles[match_index], candidate, now=now)
    return profiles


def _profile_whitelist_value(profile: dict[str, Any]) -> str:
    nickname = _clean_text(profile.get("nickname"), limit=64)
    red_id = _clean_text(profile.get("red_id"), limit=64)
    user_id = _clean_text(profile.get("user_id"), limit=128)
    if nickname and red_id:
        return f"{nickname} | {red_id}"
    return nickname or red_id or user_id


def _build_profile_whitelist(profiles: list[dict[str, Any]]) -> list[str]:
    by_nickname: dict[str, list[dict[str, Any]]] = {}
    for profile in profiles:
        nickname_key = _normalize_identity_text(profile.get("nickname"))
        if nickname_key:
            by_nickname.setdefault(nickname_key, []).append(profile)
    for same_name_profiles in by_nickname.values():
        if len(same_name_profiles) <= 1:
            continue
        red_ids = [_normalize_identity_text(profile.get("red_id")) for profile in same_name_profiles]
        if any(not red_id for red_id in red_ids) or len(set(red_ids)) != len(red_ids):
            raise ValueError("同名博主需补齐小红书号")
    values = [_profile_whitelist_value(profile) for profile in profiles]
    for value in values:
        if len(value) > MAX_PRIORITY_BLOGGER_LENGTH:
            raise ValueError(
                f"博主昵称和小红书号组合后超过 {MAX_PRIORITY_BLOGGER_LENGTH} 个字符"
            )
    return normalize_priority_blogger_whitelist(values)


def _read_settings_payload(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        logger.warning("养号运行设置读取失败，将使用空默认值: {}", exc)
        return {}
    if not isinstance(payload, dict):
        logger.warning("养号运行设置格式不正确，将使用空默认值")
        return {}
    return payload


def _write_settings_payload(destination: Path, payload: dict[str, Any]) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=destination.parent,
            prefix=f".{destination.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
            temporary_path = Path(handle.name)
        os.replace(temporary_path, destination)
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def _load_normalized_payload(path: Path) -> dict[str, Any]:
    payload = _read_settings_payload(path)
    whitelist = normalize_priority_blogger_whitelist(payload.get("priority_blogger_whitelist"), strict=False)
    profiles = normalize_priority_blogger_profiles(payload.get("priority_blogger_profiles"), strict=False)
    now = _utc_now()
    for whitelist_item in whitelist:
        candidate = _normalize_profile(whitelist_item, now=now)
        if candidate is None:
            continue
        match_index = _find_profile_index(profiles, candidate)
        if match_index is None:
            profiles.append(candidate)
        else:
            profiles[match_index], _ = _merge_profile(profiles[match_index], candidate, now=now)
    return {
        "priority_blogger_whitelist": whitelist,
        "priority_blogger_profiles": profiles,
    }


def load_xhs_nurture_settings(path: str | Path | None = None) -> dict[str, Any]:
    return _load_normalized_payload(_settings_path(path))


def save_xhs_nurture_settings(
    settings: dict[str, Any],
    path: str | Path | None = None,
) -> dict[str, Any]:
    if not isinstance(settings, dict):
        raise ValueError("养号设置必须是对象")
    destination = _settings_path(path)
    normalized_whitelist = normalize_priority_blogger_whitelist(settings.get("priority_blogger_whitelist"))
    requested_profiles = normalize_priority_blogger_profiles(settings.get("priority_blogger_profiles"))
    if requested_profiles:
        _build_profile_whitelist(requested_profiles)
    with _SETTINGS_LOCK:
        payload = _read_settings_payload(destination)
        existing_profiles = normalize_priority_blogger_profiles(payload.get("priority_blogger_profiles"), strict=False)
        profile_pool = requested_profiles + existing_profiles
        saved_profiles: list[dict[str, Any]] = []
        now = _utc_now()
        for whitelist_item in normalized_whitelist:
            candidate = _normalize_profile(whitelist_item, now=now)
            if candidate is None:
                continue
            match_index = _find_profile_index(profile_pool, candidate)
            if match_index is not None:
                candidate, _ = _merge_profile(profile_pool[match_index], candidate, now=now)
            saved_index = _find_profile_index(saved_profiles, candidate)
            if saved_index is None:
                saved_profiles.append(candidate)
            else:
                saved_profiles[saved_index], _ = _merge_profile(saved_profiles[saved_index], candidate, now=now)
        if saved_profiles:
            _build_profile_whitelist(saved_profiles)
        payload["priority_blogger_whitelist"] = normalized_whitelist
        payload["priority_blogger_profiles"] = saved_profiles
        _write_settings_payload(destination, payload)
    return {
        "priority_blogger_whitelist": normalized_whitelist,
        "priority_blogger_profiles": saved_profiles,
    }


def merge_priority_blogger_profiles(
    values: Any,
    path: str | Path | None = None,
) -> dict[str, Any]:
    incoming_profiles = normalize_priority_blogger_profiles(values)
    destination = _settings_path(path)
    with _SETTINGS_LOCK:
        payload = _read_settings_payload(destination)
        normalized = _load_normalized_payload(destination)
        profiles = list(normalized["priority_blogger_profiles"])
        added = updated = unchanged = 0
        now = _utc_now()
        for incoming in incoming_profiles:
            match_index = _find_profile_index(profiles, incoming)
            if match_index is None:
                if len(profiles) >= MAX_PRIORITY_BLOGGER_COUNT:
                    raise ValueError(f"博主白名单最多支持 {MAX_PRIORITY_BLOGGER_COUNT} 个账号")
                profiles.append(incoming)
                added += 1
                continue
            merged, changed = _merge_profile(profiles[match_index], incoming, now=now)
            profiles[match_index] = merged
            if changed:
                updated += 1
            else:
                unchanged += 1
        whitelist = _build_profile_whitelist(profiles)
        payload["priority_blogger_whitelist"] = whitelist
        payload["priority_blogger_profiles"] = profiles
        _write_settings_payload(destination, payload)
    return {
        "added": added,
        "updated": updated,
        "unchanged": unchanged,
        "priority_blogger_whitelist": whitelist,
        "priority_blogger_profiles": profiles,
    }


def get_priority_blogger_whitelist(path: str | Path | None = None) -> list[str]:
    return list(load_xhs_nurture_settings(path)["priority_blogger_whitelist"])


def save_priority_blogger_whitelist(
    value: Any,
    path: str | Path | None = None,
) -> list[str]:
    return list(
        save_xhs_nurture_settings(
            {"priority_blogger_whitelist": value},
            path,
        )["priority_blogger_whitelist"]
    )
