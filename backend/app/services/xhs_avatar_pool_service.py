from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger

from app.config import get_settings
from app.services.xhs_avatar_provider import XHSAvatarProvider
from app.services.xhs_profile_history import XHSProfileHistory


class XHSAvatarPoolService:
    ROOT_DIR = Path(__file__).resolve().parents[3]
    POOL_ROOT = ROOT_DIR / "run-logs" / "profile-pools"
    POOL_DIR = POOL_ROOT / "avatar-pool"
    INDEX_PATH = POOL_ROOT / "avatar_pool_index.json"
    MANUAL_SEED_DIR = ROOT_DIR / "assets" / "avatar-seeds"
    AGE_RANGE_ORDER = ("22-25", "25-28", "30-35")
    _LOCK: Optional[asyncio.Lock] = None

    @classmethod
    def _async_lock(cls) -> asyncio.Lock:
        if cls._LOCK is None:
            cls._LOCK = asyncio.Lock()
        return cls._LOCK

    @classmethod
    def _ensure_dirs(cls) -> None:
        cls.POOL_ROOT.mkdir(parents=True, exist_ok=True)
        cls.POOL_DIR.mkdir(parents=True, exist_ok=True)
        cls.MANUAL_SEED_DIR.mkdir(parents=True, exist_ok=True)

    @classmethod
    def _load_index_sync(cls) -> Dict[str, Any]:
        cls._ensure_dirs()
        if not cls.INDEX_PATH.exists():
            return {"version": 1, "items": []}
        try:
            payload = json.loads(cls.INDEX_PATH.read_text(encoding="utf-8"))
        except Exception:
            return {"version": 1, "items": []}
        if not isinstance(payload, dict):
            return {"version": 1, "items": []}
        items = payload.get("items")
        if not isinstance(items, list):
            payload["items"] = []
        return payload

    @classmethod
    def _save_index_sync(cls, payload: Dict[str, Any]) -> None:
        cls._ensure_dirs()
        cls.INDEX_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def _item_key(cls, item: Dict[str, Any]) -> str:
        return str(item.get("avatar_key") or "").strip()

    @classmethod
    def _normalize_index_items(cls, payload: Dict[str, Any]) -> Dict[str, Any]:
        items = []
        seen = set()
        for raw in list(payload.get("items") or []):
            if not isinstance(raw, dict):
                continue
            avatar_key = str(raw.get("avatar_key") or "").strip()
            path = str(raw.get("path") or "").strip()
            if not avatar_key or not path or avatar_key in seen:
                continue
            seen.add(avatar_key)
            items.append(
                {
                    "avatar_key": avatar_key,
                    "path": path,
                    "filename": str(raw.get("filename") or Path(path).name).strip(),
                    "source": str(raw.get("source") or "pool").strip(),
                    "gender": str(raw.get("gender") or "").strip(),
                    "age_range": str(raw.get("age_range") or "").strip(),
                    "tag": str(raw.get("tag") or "").strip(),
                }
            )
        payload["items"] = items
        return payload

    @classmethod
    def _existing_avatar_keys_from_index_sync(cls) -> set[str]:
        payload = cls._normalize_index_items(cls._load_index_sync())
        return {
            str(item.get("avatar_key") or "").strip()
            for item in payload.get("items") or []
            if str(item.get("avatar_key") or "").strip()
        }

    @classmethod
    def _ensure_manual_seed_dir(cls) -> None:
        cls.MANUAL_SEED_DIR.mkdir(parents=True, exist_ok=True)

    @classmethod
    def _add_avatar_candidate_sync(
        cls,
        *,
        avatar_key: str,
        image_bytes: bytes,
        filename: str,
        source: str,
        gender: str,
        age_range: str,
        tag: str,
    ) -> Optional[Dict[str, Any]]:
        avatar_key = str(avatar_key or "").strip()
        if not avatar_key:
            return None
        suffix = Path(filename or "").suffix or ".jpg"
        target_name = f"{avatar_key}{suffix}"
        target_path = cls.POOL_DIR / target_name
        if not target_path.exists():
            target_path.write_bytes(image_bytes)
        return {
            "avatar_key": avatar_key,
            "path": str(target_path),
            "filename": target_name,
            "source": source,
            "gender": gender,
            "age_range": age_range,
            "tag": tag,
        }

    @classmethod
    def _backfill_manual_seeds_sync(cls, existing_keys: set[str]) -> List[Dict[str, Any]]:
        cls._ensure_manual_seed_dir()
        results: List[Dict[str, Any]] = []
        for path in cls.MANUAL_SEED_DIR.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}:
                continue
            try:
                image_bytes = path.read_bytes()
                avatar_key = XHSAvatarProvider._image_fingerprint(image_bytes)
            except Exception:
                continue
            if not avatar_key or avatar_key in existing_keys:
                continue
            existing_keys.add(avatar_key)
            relative_parts = list(path.relative_to(cls.MANUAL_SEED_DIR).parts)
            gender = relative_parts[0] if len(relative_parts) > 1 else ""
            age_range = relative_parts[1] if len(relative_parts) > 2 else ""
            item = cls._add_avatar_candidate_sync(
                avatar_key=avatar_key,
                image_bytes=image_bytes,
                filename=path.name,
                source="manual_seed",
                gender=gender,
                age_range=age_range,
                tag="manual_seed",
            )
            if item:
                results.append(item)
        return results

    @classmethod
    def _backfill_avatar_cache_sync(cls, existing_keys: set[str]) -> List[Dict[str, Any]]:
        cache_root = XHSAvatarProvider.CACHE_ROOT
        if not cache_root.exists():
            return []

        blocked_index = XHSAvatarProvider._build_avatar_key_index([
            *existing_keys,
            *XHSProfileHistory.get_used_avatar_keys(),
        ])
        allowed_suffixes = {".jpg", ".jpeg", ".png", ".webp"}
        results: List[Dict[str, Any]] = []
        for path in cache_root.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in allowed_suffixes:
                continue
            try:
                image_bytes = path.read_bytes()
                avatar_key = XHSAvatarProvider._image_fingerprint(image_bytes)
            except Exception:
                continue
            if not avatar_key or avatar_key in existing_keys:
                continue
            if XHSAvatarProvider._avatar_key_conflicts(avatar_key, blocked_index):
                continue
            existing_keys.add(avatar_key)
            XHSAvatarProvider._remember_avatar_key(avatar_key, blocked_index)
            item = cls._add_avatar_candidate_sync(
                avatar_key=avatar_key,
                image_bytes=image_bytes,
                filename=path.name,
                source="avatar_cache_seed",
                gender="",
                age_range="",
                tag="cache_seed",
            )
            if item:
                results.append(item)
        return results

    @classmethod
    def _build_fill_plan(
        cls,
        batch_size: int,
        *,
        preferred_gender: Optional[str] = None,
        preferred_age_range: Optional[str] = None,
    ) -> List[tuple[str, str]]:
        plans: List[tuple[str, str]] = []
        seen: set[tuple[str, str]] = set()
        normalized_gender = str(preferred_gender or "").strip().lower()
        normalized_age_range = str(preferred_age_range or "").strip()

        def append_pair(gender: str, age_range: str) -> None:
            pair = (str(gender).strip().lower(), str(age_range).strip())
            if not pair[0] or not pair[1] or pair in seen:
                return
            seen.add(pair)
            plans.append(pair)

        if normalized_gender:
            age_order = list(cls.AGE_RANGE_ORDER)
            if normalized_age_range in age_order:
                age_order.remove(normalized_age_range)
                age_order.insert(0, normalized_age_range)
            for age_range in age_order:
                append_pair(normalized_gender, age_range)
            return plans[: max(1, batch_size)]

        if normalized_age_range:
            append_pair("female", normalized_age_range)
            append_pair("male", normalized_age_range)

        gender_age_pairs = [
            ("female", "25-28"),
            ("female", "22-25"),
            ("female", "30-35"),
            ("male", "25-28"),
            ("male", "22-25"),
            ("male", "30-35"),
        ]
        for gender, age_range in gender_age_pairs:
            append_pair(gender, age_range)
            if len(plans) >= batch_size:
                break
        return plans[: max(1, batch_size)]

    @classmethod
    def _age_range_distance(cls, target: str, candidate: str) -> int:
        if not target or not candidate:
            return 99
        try:
            return abs(cls.AGE_RANGE_ORDER.index(str(target).strip()) - cls.AGE_RANGE_ORDER.index(str(candidate).strip()))
        except ValueError:
            return 99

    @classmethod
    def _candidate_priority(
        cls,
        *,
        item_gender: str,
        item_age_range: str,
        requested_gender: str,
        requested_age_range: str,
    ) -> tuple[int, int]:
        normalized_item_gender = str(item_gender or "").strip().lower()
        normalized_item_age = str(item_age_range or "").strip()

        if requested_gender:
            if normalized_item_gender == requested_gender:
                gender_rank = 0
            elif not normalized_item_gender:
                gender_rank = 1
            else:
                gender_rank = 9
        else:
            gender_rank = 0 if normalized_item_gender else 1

        if requested_age_range:
            if normalized_item_age == requested_age_range:
                age_rank = 0
            elif not normalized_item_age:
                age_rank = 8
            else:
                age_rank = 1 + cls._age_range_distance(requested_age_range, normalized_item_age)
        else:
            age_rank = 0 if normalized_item_age else 1

        return gender_rank, age_rank

    @classmethod
    def _recent_style_history_for_selection(cls, count: int) -> object:
        return XHSAvatarProvider._build_style_history_index([], count=count)

    @classmethod
    def _candidate_style_key(cls, item: Dict[str, Any]) -> str:
        return XHSAvatarProvider._build_style_key(
            category=XHSAvatarProvider._infer_category_from_candidate(
                type("AvatarCandidateLite", (), item)()  # type: ignore[misc]
            ),
            tag=str(item.get("tag") or ""),
            avatar_key=str(item.get("avatar_key") or ""),
        )

    @classmethod
    def _select_candidates_from_items_sync(
        cls,
        *,
        items: List[Dict[str, Any]],
        count: int,
        gender: Optional[str],
        age_range: Optional[str],
        exclude_avatar_keys: Optional[List[str]] = None,
        remember_history: bool = True,
    ) -> List[Dict[str, Any]]:
        count = max(0, int(count or 0))
        if count <= 0:
            return []

        blocked_values = list(exclude_avatar_keys or [])
        blocked_values.extend(XHSProfileHistory.get_used_avatar_keys())
        blocked_index = XHSAvatarProvider._build_avatar_key_index(blocked_values)

        normalized_gender = str(gender or "").strip().lower()
        normalized_age = str(age_range or "").strip()
        buckets: Dict[tuple[int, int], List[Dict[str, Any]]] = {}

        for item in items:
            avatar_key = str(item.get("avatar_key") or "").strip()
            path = str(item.get("path") or "").strip()
            if not avatar_key or not path or not Path(path).exists():
                continue
            priority = cls._candidate_priority(
                item_gender=str(item.get("gender") or ""),
                item_age_range=str(item.get("age_range") or ""),
                requested_gender=normalized_gender,
                requested_age_range=normalized_age,
            )
            if priority[0] >= 9:
                continue
            if XHSAvatarProvider._avatar_key_conflicts(avatar_key, blocked_index):
                continue
            buckets.setdefault(priority, []).append(dict(item))

        import random

        selected: List[Dict[str, Any]] = []
        style_history = XHSAvatarProvider._build_style_history_index([], count=count)
        for priority in sorted(buckets):
            bucket = buckets[priority]
            random.Random().shuffle(bucket)
            deferred: List[Dict[str, Any]] = []
            while bucket and len(selected) < count:
                candidate = bucket.pop(0)
                avatar_key = str(candidate.get("avatar_key") or "").strip()
                if not avatar_key or XHSAvatarProvider._avatar_key_conflicts(avatar_key, blocked_index):
                    continue
                style_key = cls._candidate_style_key(candidate)
                if XHSAvatarProvider._style_key_recently_used(style_key, style_history):
                    deferred.append(candidate)
                    continue
                XHSAvatarProvider._remember_avatar_key(avatar_key, blocked_index)
                XHSAvatarProvider._remember_style_key(style_key, style_history, count=count)
                selected.append(candidate)
            if len(selected) >= count:
                break
            for candidate in deferred:
                if len(selected) >= count:
                    break
                avatar_key = str(candidate.get("avatar_key") or "").strip()
                if not avatar_key or XHSAvatarProvider._avatar_key_conflicts(avatar_key, blocked_index):
                    continue
                style_key = cls._candidate_style_key(candidate)
                XHSAvatarProvider._remember_avatar_key(avatar_key, blocked_index)
                XHSAvatarProvider._remember_style_key(style_key, style_history, count=count)
                selected.append(candidate)
            if len(selected) >= count:
                break

        if remember_history and selected:
            XHSProfileHistory.remember_avatar_keys([str(item.get("avatar_key") or "") for item in selected])
        return selected

    @classmethod
    def count_available_sync(
        cls,
        *,
        gender: Optional[str],
        age_range: Optional[str],
        exclude_avatar_keys: Optional[List[str]] = None,
    ) -> int:
        payload = cls._normalize_index_items(cls._load_index_sync())
        items = list(payload.get("items") or [])
        selected = cls._select_candidates_from_items_sync(
            items=items,
            count=len(items),
            gender=gender,
            age_range=age_range,
            exclude_avatar_keys=exclude_avatar_keys,
            remember_history=False,
        )
        return len(selected)

    @classmethod
    def _count_available_from_items_sync(
        cls,
        items: List[Dict[str, Any]],
        *,
        gender: Optional[str],
        age_range: Optional[str],
        exclude_avatar_keys: Optional[List[str]] = None,
    ) -> int:
        selected = cls._select_candidates_from_items_sync(
            items=items,
            count=len(items),
            gender=gender,
            age_range=age_range,
            exclude_avatar_keys=exclude_avatar_keys,
            remember_history=False,
        )
        return len(selected)

    @classmethod
    def _add_remote_avatars_sync(
        cls,
        *,
        items: List[Dict[str, Any]],
        existing_keys: set[str],
        exclude_avatar_keys: List[str],
        count: int,
        gender: str,
        age_range: str,
    ) -> int:
        count = max(0, int(count or 0))
        if count <= 0:
            return 0
        try:
            avatars = XHSAvatarProvider.fetch_batch(
                count=count,
                gender=gender,
                age_range=age_range,
                exclude_avatar_keys=exclude_avatar_keys,
                allow_history_reuse=False,
                remember_history=False,
            )
        except Exception as exc:
            logger.warning("头像池补货失败 gender={} age_range={} error={}", gender, age_range, exc)
            return 0

        added = 0
        for avatar in avatars:
            avatar_key = str(getattr(avatar, "avatar_key", "") or "").strip()
            if not avatar_key or avatar_key in existing_keys:
                continue
            existing_keys.add(avatar_key)
            exclude_avatar_keys.append(avatar_key)
            item = cls._add_avatar_candidate_sync(
                avatar_key=avatar_key,
                image_bytes=avatar.image_bytes,
                filename=avatar.filename,
                source=str(avatar.source or "remote").strip(),
                gender=str(avatar.gender or gender).strip(),
                age_range=str(age_range).strip(),
                tag=str(avatar.tag or "").strip(),
            )
            if item:
                items.append(item)
                added += 1
        return added

    @classmethod
    def _fill_pool_sync(
        cls,
        *,
        target_size: int,
        batch_size: int,
        preferred_gender: Optional[str] = None,
        preferred_age_range: Optional[str] = None,
    ) -> Dict[str, Any]:
        cls._ensure_dirs()
        payload = cls._normalize_index_items(cls._load_index_sync())
        items = list(payload.get("items") or [])
        existing_keys = {cls._item_key(item) for item in items if cls._item_key(item)}

        added_from_seed = cls._backfill_manual_seeds_sync(existing_keys)
        if added_from_seed:
            items.extend(added_from_seed)

        added_from_cache = cls._backfill_avatar_cache_sync(existing_keys)
        if added_from_cache:
            items.extend(added_from_cache)

        exclude_avatar_keys = list(existing_keys)
        plans = cls._build_fill_plan(
            max(1, int(batch_size)),
            preferred_gender=preferred_gender,
            preferred_age_range=preferred_age_range,
        )
        if not plans:
            plans = cls._build_fill_plan(max(1, int(batch_size)))

        remote_added = 0
        low_available: List[Dict[str, Any]] = []
        min_available_per_bucket = max(8, min(max(1, int(batch_size)), max(12, int(target_size) // 12)))
        if len(items) < target_size:
            for gender, age_range in plans:
                if len(items) >= target_size:
                    break
                need = min(max(1, batch_size // max(len(plans), 1)), target_size - len(items))
                remote_added += cls._add_remote_avatars_sync(
                    items=items,
                    existing_keys=existing_keys,
                    exclude_avatar_keys=exclude_avatar_keys,
                    count=need,
                    gender=gender,
                    age_range=age_range,
                )

        for gender, age_range in plans:
            available = cls._count_available_from_items_sync(
                items,
                gender=gender,
                age_range=age_range,
                exclude_avatar_keys=[],
            )
            if available >= min_available_per_bucket:
                continue
            need = min(max(1, min_available_per_bucket - available), max(1, int(batch_size)))
            low_available.append({"gender": gender, "age_range": age_range, "available": available, "need": need})
            remote_added += cls._add_remote_avatars_sync(
                items=items,
                existing_keys=existing_keys,
                exclude_avatar_keys=exclude_avatar_keys,
                count=need,
                gender=gender,
                age_range=age_range,
            )

        payload["items"] = items
        cls._save_index_sync(payload)
        return {
            "success": True,
            "pool_size": len(items),
            "target_size": target_size,
            "added_from_cache": len(added_from_cache),
            "remote_added": remote_added,
            "min_available_per_bucket": min_available_per_bucket,
            "low_available": low_available,
            "index_path": str(cls.INDEX_PATH),
            "pool_dir": str(cls.POOL_DIR),
        }

    @classmethod
    async def fill_pool(cls, *, target_size: Optional[int] = None, batch_size: Optional[int] = None) -> Dict[str, Any]:
        settings = get_settings()
        target_size = int(target_size or getattr(settings, "XHS_AVATAR_POOL_TARGET_SIZE", 400) or 400)
        batch_size = int(batch_size or getattr(settings, "XHS_AVATAR_POOL_BATCH_SIZE", 24) or 24)
        async with cls._async_lock():
            return await asyncio.to_thread(
                cls._fill_pool_sync,
                target_size=max(20, target_size),
                batch_size=max(6, batch_size),
            )

    @classmethod
    async def select_batch(
        cls,
        *,
        count: int,
        gender: Optional[str],
        age_range: Optional[str],
        exclude_avatar_keys: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        count = max(0, int(count or 0))
        if count <= 0:
            return []
        async with cls._async_lock():
            payload = await asyncio.to_thread(cls._normalize_index_items, cls._load_index_sync())
            items = list(payload.get("items") or [])
            return cls._select_candidates_from_items_sync(
                items=items,
                count=count,
                gender=gender,
                age_range=age_range,
                exclude_avatar_keys=exclude_avatar_keys,
                remember_history=True,
            )

    @classmethod
    def select_batch_sync(
        cls,
        *,
        count: int,
        gender: Optional[str],
        age_range: Optional[str],
        exclude_avatar_keys: Optional[List[str]] = None,
        remember_history: bool = True,
    ) -> List[Dict[str, Any]]:
        count = max(0, int(count or 0))
        if count <= 0:
            return []
        payload = cls._normalize_index_items(cls._load_index_sync())
        items = list(payload.get("items") or [])
        return cls._select_candidates_from_items_sync(
            items=items,
            count=count,
            gender=gender,
            age_range=age_range,
            exclude_avatar_keys=exclude_avatar_keys,
            remember_history=remember_history,
        )


async def start_xhs_avatar_pool_scheduler() -> None:
    settings = get_settings()
    if not getattr(settings, "XHS_AVATAR_POOL_AUTO_FILL_ENABLED", True):
        while True:
            await asyncio.sleep(3600)
    interval_seconds = max(int(getattr(settings, "XHS_AVATAR_POOL_AUTO_FILL_INTERVAL_SECONDS", 900) or 900), 120)
    startup_delay_seconds = max(int(getattr(settings, "XHS_AVATAR_POOL_AUTO_FILL_STARTUP_DELAY_SECONDS", 8) or 8), 0)
    await asyncio.sleep(startup_delay_seconds)
    while True:
        try:
            result = await XHSAvatarPoolService.fill_pool()
            logger.info("头像池自动补货完成: size={} target={}", result.get("pool_size"), result.get("target_size"))
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("头像池自动补货失败: {}", exc)
        await asyncio.sleep(interval_seconds)
