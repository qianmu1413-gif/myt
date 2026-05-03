from __future__ import annotations

from pathlib import Path
from typing import Any, Optional, Sequence

from app.services.xhs_avatar_provider import AvatarCandidate, XHSAvatarProvider
from app.services.xhs_nickname_generator import XHSNicknameGenerator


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
        avatars = XHSAvatarProvider.fetch_batch(
            count=count,
            gender=gender,
            age_range=age_range,
            exclude_avatar_keys=exclude_avatar_keys,
            allow_history_reuse=allow_history_reuse,
            remember_history=remember_history,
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
    ) -> dict[str, Any]:
        persona = cls.generate_one(
            gender=gender,
            age_range=age_range,
            keyword_text=keyword_text,
            exclude_avatar_keys=exclude_avatar_keys,
            exclude_nicknames=exclude_nicknames,
            remember_history=remember_history,
            allow_history_reuse=allow_history_reuse,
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
    ) -> dict[str, Any]:
        avatar = XHSAvatarProvider.fetch_batch(
            count=1,
            gender=gender,
            age_range=age_range,
            exclude_avatar_keys=exclude_avatar_keys,
            allow_history_reuse=allow_history_reuse,
            remember_history=remember_history,
        )[0]
        output_dir.mkdir(parents=True, exist_ok=True)
        avatar_path = output_dir / avatar.filename
        avatar_path.write_bytes(avatar.image_bytes)
        return {
            "avatar_path": avatar_path,
            "avatar_candidate": cls.build_avatar_meta(avatar),
        }
