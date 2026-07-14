from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Sequence

from app.services.xhs_avatar_provider import AvatarCandidate, XHSAvatarProvider
from app.services.xhs_avatar_pool_service import XHSAvatarPoolService
from app.services.xhs_nickname_generator import XHSNicknameGenerator
from app.services.xhs_profile_history import XHSProfileHistory


class XHSPersonaService:
    @staticmethod
    def build_avatar_meta(avatar: AvatarCandidate) -> dict[str, Any]:
        return {
            "image_url": avatar.image_url,
            "filename": avatar.filename,
            "source": avatar.source,
            "age": avatar.age,
            "gender": avatar.gender,
            "tag": avatar.tag,
            "avatar_key": avatar.avatar_key,
        }

    @classmethod
    def _avatar_from_pool_item(
        cls,
        item: dict[str, Any],
        *,
        gender: Optional[str],
        age_range: Optional[str],
    ) -> Optional[AvatarCandidate]:
        avatar_path = Path(str(item.get("path") or "")).expanduser()
        if not avatar_path.exists():
            return None
        try:
            image_bytes = avatar_path.read_bytes()
        except Exception:
            return None
        avatar_key = str(item.get("avatar_key") or "").strip()
        if not avatar_key:
            try:
                avatar_key = XHSAvatarProvider._image_fingerprint(image_bytes)
            except Exception:
                avatar_key = ""
        return AvatarCandidate(
            image_url=str(avatar_path),
            image_bytes=image_bytes,
            filename=str(item.get("filename") or avatar_path.name).strip() or avatar_path.name,
            source=str(item.get("source") or "avatar_pool").strip(),
            age=XHSAvatarProvider._age_midpoint(XHSAvatarProvider._normalize_age_range(age_range)),
            gender=str(item.get("gender") or XHSAvatarProvider._normalize_gender(gender)).strip(),
            tag=str(item.get("tag") or "").strip(),
            avatar_key=avatar_key,
        )

    @classmethod
    def _collect_local_cache_avatars(
        cls,
        *,
        count: int,
        gender: Optional[str],
        age_range: Optional[str],
        exclude_avatar_keys: Optional[Sequence[str]],
        remember_history: bool,
        allow_history_reuse: bool,
    ) -> list[AvatarCandidate]:
        count = max(0, int(count or 0))
        if count <= 0:
            return []

        allowed_suffixes = {".jpg", ".jpeg", ".png", ".webp"}
        cache_root = XHSAvatarProvider.CACHE_ROOT
        if not cache_root.exists():
            return []

        blocked_values = list(exclude_avatar_keys or [])
        if not allow_history_reuse:
            blocked_values.extend(XHSProfileHistory.get_used_avatar_keys())
        blocked_index = XHSAvatarProvider._build_avatar_key_index(blocked_values)

        import random

        candidates = [
            path.resolve()
            for path in cache_root.rglob("*")
            if path.is_file() and path.suffix.lower() in allowed_suffixes
        ]
        random.Random().shuffle(candidates)

        selected: list[AvatarCandidate] = []
        for path in candidates:
            if len(selected) >= count:
                break
            try:
                image_bytes = path.read_bytes()
                avatar_key = XHSAvatarProvider._image_fingerprint(image_bytes)
            except Exception:
                continue
            if not avatar_key or XHSAvatarProvider._avatar_key_conflicts(avatar_key, blocked_index):
                continue
            XHSAvatarProvider._remember_avatar_key(avatar_key, blocked_index)
            selected.append(
                AvatarCandidate(
                    image_url=str(path),
                    image_bytes=image_bytes,
                    filename=path.name,
                    source="avatar_cache_fallback",
                    age=XHSAvatarProvider._age_midpoint(XHSAvatarProvider._normalize_age_range(age_range)),
                    gender=XHSAvatarProvider._normalize_gender(gender),
                    tag="",
                    avatar_key=avatar_key,
                )
            )

        if remember_history and selected:
            XHSProfileHistory.remember_avatar_keys([item.avatar_key for item in selected])
        return selected

    @classmethod
    def _collect_any_pool_avatars(
        cls,
        *,
        count: int,
        gender: Optional[str],
        age_range: Optional[str],
        exclude_avatar_keys: Optional[Sequence[str]],
        remember_history: bool,
        allow_history_reuse: bool,
    ) -> list[AvatarCandidate]:
        count = max(0, int(count or 0))
        if count <= 0:
            return []

        blocked_values = list(exclude_avatar_keys or [])
        if not allow_history_reuse:
            blocked_values.extend(XHSProfileHistory.get_used_avatar_keys())
        blocked_index = XHSAvatarProvider._build_avatar_key_index(blocked_values)

        try:
            payload = XHSAvatarPoolService._normalize_index_items(XHSAvatarPoolService._load_index_sync())
        except Exception:
            return []
        items = list(payload.get("items") or [])

        import random

        random.Random().shuffle(items)
        requested_gender = XHSAvatarProvider._normalize_gender(gender)
        neutral_category_rank = {"scenery": 0, "pet": 1, "still": 2, "back": 3, "person": 9}
        items.sort(
            key=lambda item: (
                0 if str(item.get("gender") or "").strip().lower() == requested_gender else 1,
                neutral_category_rank.get(
                    XHSAvatarProvider._infer_category_from_candidate(type("AvatarCandidateLite", (), item)()),
                    9,
                ),
            )
        )
        selected: list[AvatarCandidate] = []
        for item in items:
            if len(selected) >= count:
                break
            avatar_key = str(item.get("avatar_key") or "").strip()
            if not avatar_key or XHSAvatarProvider._avatar_key_conflicts(avatar_key, blocked_index):
                continue
            avatar = cls._avatar_from_pool_item(item, gender=gender, age_range=age_range)
            if avatar is None:
                continue
            XHSAvatarProvider._remember_avatar_key(avatar.avatar_key, blocked_index)
            selected.append(avatar)

        if remember_history and selected:
            XHSProfileHistory.remember_avatar_keys([item.avatar_key for item in selected])
        return selected

    @classmethod
    def generate_avatar_batch(
        cls,
        *,
        count: int,
        gender: Optional[str],
        age_range: Optional[str],
        exclude_avatar_keys: Optional[Sequence[str]] = None,
        remember_history: bool = True,
        allow_history_reuse: bool = False,
        allow_remote_fetch: bool = True,
    ) -> list[AvatarCandidate]:
        count = max(0, int(count or 0))
        if count <= 0:
            return []

        exclude_values = list(exclude_avatar_keys or [])
        avatars: list[AvatarCandidate] = []

        # 先用本地头像池：快、稳定，并且会按历史头像做严格去重。
        if not allow_history_reuse:
            pool_items = XHSAvatarPoolService.select_batch_sync(
                count=count,
                gender=gender,
                age_range=age_range,
                exclude_avatar_keys=exclude_values,
                remember_history=False,
            )
            for item in pool_items:
                avatar = cls._avatar_from_pool_item(item, gender=gender, age_range=age_range)
                if avatar is None:
                    continue
                avatars.append(avatar)
                exclude_values.append(avatar.avatar_key)
                if len(avatars) >= count:
                    break

        # 指定性别/年龄段被用完时，先从头像池其它头像兜底；允许复用时也优先走本地池。
        if len(avatars) < count:
            any_pool_avatars = cls._collect_any_pool_avatars(
                count=count - len(avatars),
                gender=gender,
                age_range=age_range,
                exclude_avatar_keys=exclude_values,
                remember_history=False,
                allow_history_reuse=allow_history_reuse,
            )
            avatars.extend(any_pool_avatars)
            exclude_values.extend([item.avatar_key for item in any_pool_avatars])

        # 头像池仍不够时，从本地缓存里继续找头像，不再优先卡在网络补货上。
        if len(avatars) < count:
            cached_avatars = cls._collect_local_cache_avatars(
                count=count - len(avatars),
                gender=gender,
                age_range=age_range,
                exclude_avatar_keys=exclude_values,
                remember_history=False,
                allow_history_reuse=allow_history_reuse,
            )
            avatars.extend(cached_avatars)
            exclude_values.extend([item.avatar_key for item in cached_avatars])

        if len(avatars) < count and allow_remote_fetch:
            remote_avatars = XHSAvatarProvider.fetch_batch(
                count=count - len(avatars),
                gender=gender,
                age_range=age_range,
                exclude_avatar_keys=exclude_values,
                allow_history_reuse=allow_history_reuse,
                remember_history=False,
            )
            avatars.extend(remote_avatars)

        avatars = avatars[:count]
        if remember_history and avatars:
            XHSProfileHistory.remember_avatar_keys([item.avatar_key for item in avatars])
        return avatars

    @classmethod
    def generate_batch(
        cls,
        *,
        count: int,
        gender: Optional[str],
        age_range: Optional[str],
        keyword_text: Optional[str],
        exclude_avatar_keys: Optional[Sequence[str]] = None,
        exclude_nicknames: Optional[Sequence[str]] = None,
        remember_history: bool = True,
        allow_history_reuse: bool = False,
        allow_remote_fetch: bool = True,
    ) -> list[dict[str, Any]]:
        if count <= 0:
            return []

        nicknames = XHSNicknameGenerator.generate_batch(
            count=count,
            mode="fragmented",
            gender=gender,
            age_range=age_range,
            keyword_text=keyword_text,
            exclude_nicknames=exclude_nicknames,
            remember_history=remember_history,
        )
        avatars = cls.generate_avatar_batch(
            count=count,
            gender=gender,
            age_range=age_range,
            exclude_avatar_keys=exclude_avatar_keys,
            allow_history_reuse=allow_history_reuse,
            remember_history=remember_history,
            allow_remote_fetch=allow_remote_fetch,
        )

        items: list[dict[str, Any]] = []
        for nickname, avatar in zip(nicknames, avatars):
            items.append(
                {
                    "nickname": nickname,
                    "avatar": avatar,
                    "avatar_meta": cls.build_avatar_meta(avatar),
                }
            )
        return items

    @classmethod
    def generate_one(
        cls,
        *,
        gender: Optional[str],
        age_range: Optional[str],
        keyword_text: Optional[str],
        exclude_avatar_keys: Optional[Sequence[str]] = None,
        exclude_nicknames: Optional[Sequence[str]] = None,
        remember_history: bool = True,
        allow_history_reuse: bool = False,
        allow_remote_fetch: bool = True,
    ) -> dict[str, Any]:
        items = cls.generate_batch(
            count=1,
            gender=gender,
            age_range=age_range,
            keyword_text=keyword_text,
            exclude_avatar_keys=exclude_avatar_keys,
            exclude_nicknames=exclude_nicknames,
            remember_history=remember_history,
            allow_history_reuse=allow_history_reuse,
            allow_remote_fetch=allow_remote_fetch,
        )
        if not items:
            raise ValueError("人设生成失败：未返回任何结果")
        return items[0]

    @classmethod
    def generate_one_asset(
        cls,
        output_dir: Path,
        *,
        gender: Optional[str],
        age_range: Optional[str],
        keyword_text: Optional[str],
        exclude_avatar_keys: Optional[Sequence[str]] = None,
        exclude_nicknames: Optional[Sequence[str]] = None,
        remember_history: bool = True,
        allow_history_reuse: bool = False,
        allow_remote_fetch: bool = True,
    ) -> dict[str, Any]:
        persona = cls.generate_one(
            gender=gender,
            age_range=age_range,
            keyword_text=keyword_text,
            exclude_avatar_keys=exclude_avatar_keys,
            exclude_nicknames=exclude_nicknames,
            remember_history=remember_history,
            allow_history_reuse=allow_history_reuse,
            allow_remote_fetch=allow_remote_fetch,
        )
        avatar = persona["avatar"]
        output_dir.mkdir(parents=True, exist_ok=True)
        avatar_path = output_dir / avatar.filename
        avatar_path.write_bytes(avatar.image_bytes)
        return {
            "nickname": persona["nickname"],
            "avatar_path": avatar_path,
            "avatar_candidate": persona["avatar_meta"],
        }

    @classmethod
    def generate_avatar_asset(
        cls,
        output_dir: Path,
        *,
        gender: Optional[str],
        age_range: Optional[str],
        exclude_avatar_keys: Optional[Sequence[str]] = None,
        remember_history: bool = True,
        allow_history_reuse: bool = False,
        allow_remote_fetch: bool = True,
    ) -> dict[str, Any]:
        avatars = cls.generate_avatar_batch(
            count=1,
            gender=gender,
            age_range=age_range,
            exclude_avatar_keys=exclude_avatar_keys,
            allow_history_reuse=allow_history_reuse,
            remember_history=remember_history,
            allow_remote_fetch=allow_remote_fetch,
        )
        if not avatars:
            raise ValueError("头像生成失败：本地头像池没有可用头像")
        avatar = avatars[0]
        output_dir.mkdir(parents=True, exist_ok=True)
        avatar_path = output_dir / avatar.filename
        avatar_path.write_bytes(avatar.image_bytes)
        return {
            "avatar_path": avatar_path,
            "avatar_candidate": cls.build_avatar_meta(avatar),
        }
