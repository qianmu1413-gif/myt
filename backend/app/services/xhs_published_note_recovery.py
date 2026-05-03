from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.services.account_binding_service import AccountBindingService
from app.services.xhs_readonly_scan import MESSAGE_CENTER_CACHE_ROOT, XHSReadonlyScanService

NOTE_ID_RE = re.compile(r"^[0-9a-f]{24}$", re.IGNORECASE)
PROFILE_SNAPSHOT_KEYS = {
    "note_num_stat",
    "note_tab_info",
    "share_link",
    "userid",
    "user_id",
    "userId",
    "red_id",
    "nickname",
}
NOTE_RECORD_KEY_RE = re.compile(r"note_records_key", re.IGNORECASE)


class XHSPublishedNoteRecoveryService:
    """离线优先的已发布笔记恢复服务。

    目标不是在纯离线条件下 100% 还原所有已发布笔记，
    而是：
    1. 优先从本地缓存恢复账号主页统计（已发/公开/私密数）
    2. 尝试从偏作品相关的缓存记录里恢复 note_id 列表
    3. 对账后给出“是否需要在线补全”的判断
    """

    @staticmethod
    def _clean_text(value: Any, *, max_length: int = 2000) -> Optional[str]:
        return XHSReadonlyScanService.clean_text(value, max_length=max_length)

    @staticmethod
    def _parse_int(value: Any, default: int = 0) -> int:
        return XHSReadonlyScanService.parse_int(value, default)

    @staticmethod
    def _parse_bool(value: Any) -> Optional[bool]:
        return XHSReadonlyScanService.parse_bool(value)

    @staticmethod
    def _now() -> datetime:
        return datetime.now(timezone.utc)

    @classmethod
    def _as_datetime(cls, value: Any) -> Optional[datetime]:
        if value in (None, ""):
            return None
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        if isinstance(value, (int, float)):
            timestamp = float(value)
            if timestamp > 10_000_000_000:
                timestamp = timestamp / 1000.0
            try:
                return datetime.fromtimestamp(timestamp, tz=timezone.utc)
            except Exception:
                return None
        text = str(value).strip()
        if not text:
            return None
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except Exception:
            return None

    @classmethod
    def _mtime_to_datetime(cls, path: Path) -> Optional[datetime]:
        try:
            return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
        except Exception:
            return None

    @classmethod
    def _walk_mappings(cls, value: Any):
        if isinstance(value, dict):
            yield value
            for nested in value.values():
                yield from cls._walk_mappings(nested)
        elif isinstance(value, list):
            for item in value:
                yield from cls._walk_mappings(item)

    @classmethod
    def _normalize_profile_summary(cls, mapping: dict[str, Any], *, source_path: Path) -> Optional[dict[str, Any]]:
        if not isinstance(mapping, dict):
            return None
        keys = {str(key) for key in mapping.keys()}
        if not (keys & PROFILE_SNAPSHOT_KEYS):
            return None

        note_num_stat = mapping.get("note_num_stat") if isinstance(mapping.get("note_num_stat"), dict) else {}
        note_tab_info = mapping.get("note_tab_info") if isinstance(mapping.get("note_tab_info"), dict) else {}
        sub_tabs = note_tab_info.get("sub_tab") if isinstance(note_tab_info.get("sub_tab"), list) else []
        tab_counts: dict[str, int] = {}
        for item in sub_tabs:
            if not isinstance(item, dict):
                continue
            tab_type = str(item.get("type") or "").strip().upper()
            if not tab_type:
                continue
            tab_counts[tab_type] = cls._parse_int(item.get("num"), 0)

        userid = cls._clean_text(
            XHSReadonlyScanService.pick_first(mapping, ["userid", "userId", "user_id", "uid"]),
            max_length=120,
        )
        red_id = cls._clean_text(mapping.get("red_id"), max_length=120)
        nickname = cls._clean_text(mapping.get("nickname"), max_length=120)
        share_link = cls._clean_text(mapping.get("share_link"), max_length=1200)
        avatar_url = cls._clean_text(
            XHSReadonlyScanService.pick_first(mapping, ["images", "imageb", "avatar", "avatar_url"]),
            max_length=1200,
        )

        posted_count = cls._parse_int(note_num_stat.get("posted"), 0)
        public_count = cls._parse_int(tab_counts.get("PUBLIC"), 0)
        private_count = cls._parse_int(tab_counts.get("PRIVATE"), 0)
        collection_count = cls._parse_int(tab_counts.get("COLLECTION"), 0)

        # 某些快照没有 posted，但有拆分 tab，可回退推断
        if posted_count <= 0 and (public_count or private_count):
            posted_count = public_count + private_count

        if not any((userid, red_id, nickname, share_link, posted_count, public_count, private_count, collection_count)):
            return None

        return {
            "profile_user_id": userid,
            "profile_red_id": red_id,
            "profile_name": nickname,
            "profile_share_link": share_link,
            "profile_avatar_url": avatar_url,
            "posted_count": posted_count,
            "public_count": public_count,
            "private_count": private_count,
            "collection_count": collection_count,
            "source_path": str(source_path),
            "source_mtime": cls._mtime_to_datetime(source_path),
        }

    @classmethod
    def _extract_profile_summaries_from_file(cls, path: Path) -> list[dict[str, Any]]:
        summaries: list[dict[str, Any]] = []
        seen: set[str] = set()
        for text in XHSReadonlyScanService.read_text_candidates_from_local_file(path):
            for parsed in XHSReadonlyScanService.extract_json_values_from_text(text, limit=40):
                for mapping in cls._walk_mappings(parsed):
                    summary = cls._normalize_profile_summary(mapping, source_path=path)
                    if not summary:
                        continue
                    fingerprint = XHSReadonlyScanService.stable_hash(
                        summary.get("profile_user_id"),
                        summary.get("profile_red_id"),
                        summary.get("profile_name"),
                        summary.get("posted_count"),
                        summary.get("public_count"),
                        summary.get("private_count"),
                        summary.get("profile_share_link"),
                        summary.get("source_path"),
                    )
                    if fingerprint in seen:
                        continue
                    seen.add(fingerprint)
                    summaries.append(summary)
        return summaries

    @classmethod
    def _collect_profile_summaries_for_cache_root(cls, cache_root: Path) -> list[dict[str, Any]]:
        candidate_files = [
            cache_root / "mmkv" / "com.xingin.xhs",
            cache_root / "mmkv" / "com.xingin.xhs_preferences",
            cache_root / "prefs" / "com.xingin.xhs_preferences.xml",
        ]
        summaries: list[dict[str, Any]] = []
        for path in candidate_files:
            if not path.exists() or not path.is_file():
                continue
            summaries.extend(cls._extract_profile_summaries_from_file(path))
        return summaries

    @classmethod
    def _matches_account_identity(cls, summary: dict[str, Any], account: Account) -> tuple[int, str]:
        account_uid = cls._clean_text(getattr(account, "xhs_user_id", None), max_length=120)
        account_name_candidates = {
            cls._clean_text(getattr(account, "display_name", None), max_length=120),
            cls._clean_text(getattr(account, "nickname", None), max_length=120),
        }
        account_name_candidates = {item.casefold() for item in account_name_candidates if item}

        summary_uid = cls._clean_text(summary.get("profile_user_id"), max_length=120)
        summary_red_id = cls._clean_text(summary.get("profile_red_id"), max_length=120)
        summary_name = cls._clean_text(summary.get("profile_name"), max_length=120)

        if account_uid and summary_uid and account_uid == summary_uid:
            return 100, "xhs_user_id 精确匹配缓存 owner_user_id"
        if account_uid and summary_red_id and account_uid == summary_red_id:
            return 95, "xhs_user_id 精确匹配缓存 red_id"
        if account_uid and summary_uid and account_uid.casefold() == summary_uid.casefold():
            return 90, "xhs_user_id 忽略大小写匹配缓存 owner_user_id"
        if summary_name and summary_name.casefold() in account_name_candidates:
            return 70, "昵称匹配缓存资料"
        if summary_uid or summary_red_id or summary_name:
            return 10, "缓存中存在可识别资料，但未精确匹配"
        return 0, "缓存中未识别到账号资料"

    @classmethod
    async def _preferred_device_ids(cls, db: AsyncSession, account: Account) -> list[int]:
        preferred: list[int] = []
        current_runtime = await AccountBindingService.get_current_account_runtime(db, int(account.id))
        runtime_device_id = current_runtime.get("local_device_id") if isinstance(current_runtime, dict) else None
        for value in [runtime_device_id, getattr(account, "device_id", None)]:
            try:
                normalized = int(value)
            except Exception:
                continue
            if normalized > 0 and normalized not in preferred:
                preferred.append(normalized)
        return preferred

    @classmethod
    async def _resolve_cache_match(cls, db: AsyncSession, account: Account) -> tuple[Optional[Path], Optional[dict[str, Any]], Optional[str], list[int]]:
        preferred_device_ids = await cls._preferred_device_ids(db, account)
        cache_roots = [path for path in MESSAGE_CENTER_CACHE_ROOT.iterdir() if path.is_dir()] if MESSAGE_CENTER_CACHE_ROOT.exists() else []

        ranked: list[tuple[tuple[int, int, float], Path, dict[str, Any], str]] = []
        for cache_root in cache_roots:
            summaries = cls._collect_profile_summaries_for_cache_root(cache_root)
            if not summaries:
                continue
            for summary in summaries:
                identity_score, match_reason = cls._matches_account_identity(summary, account)
                if identity_score <= 0:
                    continue
                try:
                    cache_device_id = int(cache_root.name)
                except Exception:
                    cache_device_id = 0
                device_score = 1 if cache_device_id in preferred_device_ids else 0
                mtime_score = (summary.get("source_mtime") or cls._mtime_to_datetime(cache_root) or cls._now()).timestamp()
                ranked.append(((identity_score, device_score, mtime_score), cache_root, summary, match_reason))

        if ranked:
            ranked.sort(key=lambda item: item[0], reverse=True)
            _, cache_root, summary, match_reason = ranked[0]
            return cache_root, summary, match_reason, preferred_device_ids

        # 没有命中时，允许回退到“当前设备缓存”
        for device_id in preferred_device_ids:
            cache_root = MESSAGE_CENTER_CACHE_ROOT / str(device_id)
            if not cache_root.exists():
                continue
            summaries = cls._collect_profile_summaries_for_cache_root(cache_root)
            if summaries:
                summaries.sort(key=lambda item: (item.get("source_mtime") or cls._now()), reverse=True)
                return cache_root, summaries[0], "回退使用当前设备缓存", preferred_device_ids
            return cache_root, None, "回退使用当前设备缓存，但未识别到资料快照", preferred_device_ids

        return None, None, None, preferred_device_ids

    @classmethod
    def _decode_json_object_from_marker(cls, text: str, marker_match: re.Match[str]) -> Optional[dict[str, Any]]:
        start = text.find("{", marker_match.end())
        if start < 0:
            return None
        decoder = json.JSONDecoder()
        try:
            value, _ = decoder.raw_decode(text[start:])
        except Exception:
            return None
        return value if isinstance(value, dict) else None

    @classmethod
    def _extract_note_record_containers(cls, text: str) -> list[dict[str, Any]]:
        containers: list[dict[str, Any]] = []
        seen: set[str] = set()
        for match in NOTE_RECORD_KEY_RE.finditer(text or ""):
            parsed = cls._decode_json_object_from_marker(text, match)
            if not parsed:
                continue
            fingerprint = XHSReadonlyScanService.stable_hash(str(parsed)[:2000])
            if fingerprint in seen:
                continue
            seen.add(fingerprint)
            containers.append(parsed)
        return containers

    @classmethod
    def _extract_note_id(cls, value: Any) -> Optional[str]:
        text = cls._clean_text(value, max_length=120)
        if not text:
            return None
        if NOTE_ID_RE.fullmatch(text):
            return text.lower()
        return None

    @classmethod
    def _normalize_note_title(cls, value: Any) -> Optional[str]:
        text = cls._clean_text(value, max_length=160)
        if not text:
            return None
        lowered = text.casefold()
        if lowered in {
            "笔记",
            "点击这里，填写简介",
            "设置背景",
            "浏览记录",
            "看过的笔记",
        }:
            return None
        return text

    @classmethod
    def _append_note_signal(
        cls,
        notes: dict[str, dict[str, Any]],
        *,
        note_id: Optional[str],
        source: str,
        seen_at: Any = None,
        title: Any = None,
        share_link: Any = None,
        cover_url: Any = None,
    ) -> None:
        normalized_note_id = cls._extract_note_id(note_id)
        if not normalized_note_id:
            return
        item = notes.setdefault(
            normalized_note_id,
            {
                "note_id": normalized_note_id,
                "title": None,
                "share_link": None,
                "cover_url": None,
                "last_seen_at": None,
                "evidence_sources": [],
                "evidence_count": 0,
            },
        )
        normalized_title = cls._normalize_note_title(title)
        if normalized_title and not item.get("title"):
            item["title"] = normalized_title
        normalized_share_link = cls._clean_text(share_link, max_length=1200)
        if normalized_share_link and not item.get("share_link"):
            item["share_link"] = normalized_share_link
        normalized_cover_url = cls._clean_text(cover_url, max_length=1200)
        if normalized_cover_url and not item.get("cover_url"):
            item["cover_url"] = normalized_cover_url
        normalized_seen_at = cls._as_datetime(seen_at)
        existing_seen_at = item.get("last_seen_at")
        if normalized_seen_at and (existing_seen_at is None or normalized_seen_at > existing_seen_at):
            item["last_seen_at"] = normalized_seen_at
        if source and source not in item["evidence_sources"]:
            item["evidence_sources"].append(source)
        item["evidence_count"] = int(item.get("evidence_count") or 0) + 1

    @classmethod
    def _extract_note_signals_from_record_payload(
        cls,
        payload: dict[str, Any],
        notes: dict[str, dict[str, Any]],
    ) -> None:
        if not isinstance(payload, dict):
            return

        record_specs = [
            ("enterNoteRecords", "进入笔记记录"),
            ("shareGuideShowRecords", "发布后分享引导"),
            ("shareGuideReportCloudRecords", "分享引导上报"),
            ("shareNoteRecords", "分享笔记记录"),
        ]
        for field_name, source_name in record_specs:
            values = payload.get(field_name)
            if not isinstance(values, list):
                continue
            for item in values:
                if not isinstance(item, dict):
                    continue
                cls._append_note_signal(
                    notes,
                    note_id=item.get("noteId") or item.get("note_id") or item.get("a") or item.get("note_id_str"),
                    source=source_name,
                    seen_at=item.get("time") or item.get("updated_at") or item.get("created_at"),
                    title=item.get("title") or item.get("noteTitle") or item.get("display_title"),
                    share_link=item.get("share_link") or item.get("link"),
                    cover_url=item.get("cover_url") or item.get("image") or item.get("cover"),
                )

    @classmethod
    def _extract_note_signals_from_note_records_text(
        cls,
        text: str,
        *,
        owner_user_id: Optional[str],
        notes: dict[str, dict[str, Any]],
    ) -> None:
        for container in cls._extract_note_record_containers(text):
            if owner_user_id and owner_user_id in container and isinstance(container.get(owner_user_id), dict):
                cls._extract_note_signals_from_record_payload(container.get(owner_user_id) or {}, notes)
                continue
            for payload in container.values():
                if isinstance(payload, dict):
                    cls._extract_note_signals_from_record_payload(payload, notes)

    @classmethod
    def _read_full_text_candidates(cls, path: Path) -> list[str]:
        texts: list[str] = []
        try:
            content = path.read_bytes()
        except Exception:
            content = b""
        if content:
            try:
                decoded = content.decode("utf-8", errors="ignore")
            except Exception:
                decoded = ""
            if decoded.strip():
                texts.append(decoded)
        texts.extend(XHSReadonlyScanService.read_text_candidates_from_local_file(path))

        merged: list[str] = []
        seen: set[str] = set()
        for item in texts:
            normalized = str(item or "")
            fingerprint = XHSReadonlyScanService.stable_hash(normalized[:5000], len(normalized))
            if not normalized or fingerprint in seen:
                continue
            seen.add(fingerprint)
            merged.append(normalized)
        return merged

    @classmethod
    def _extract_generic_note_cards_from_text(
        cls,
        text: str,
        *,
        owner_user_id: Optional[str],
        notes: dict[str, dict[str, Any]],
    ) -> None:
        for parsed in XHSReadonlyScanService.extract_json_values_from_text(text, limit=50):
            for mapping in cls._walk_mappings(parsed):
                note_id = cls._extract_note_id(
                    mapping.get("noteId")
                    or mapping.get("note_id")
                    or mapping.get("noteid")
                )
                if not note_id:
                    continue

                owner_candidate = cls._clean_text(
                    XHSReadonlyScanService.pick_first(mapping, ["user_id", "userId", "userid", "uid"]),
                    max_length=120,
                )
                if owner_user_id and owner_candidate and owner_candidate != owner_user_id:
                    continue

                title = mapping.get("display_title") or mapping.get("note_title") or mapping.get("title")
                share_link = mapping.get("share_link") or mapping.get("shareLink") or mapping.get("link")
                cover_url = mapping.get("cover_url") or mapping.get("image") or mapping.get("image_url")
                if not cover_url:
                    cover = mapping.get("cover")
                    if isinstance(cover, dict):
                        cover_url = cover.get("url") or cover.get("image") or cover.get("default")
                if not any((title, share_link, cover_url, owner_candidate)):
                    continue

                cls._append_note_signal(
                    notes,
                    note_id=note_id,
                    source="缓存笔记卡片",
                    seen_at=mapping.get("time") or mapping.get("updated_at") or mapping.get("publish_time"),
                    title=title,
                    share_link=share_link,
                    cover_url=cover_url,
                )

    @classmethod
    def _recover_notes_from_cache_root(
        cls,
        cache_root: Path,
        *,
        owner_user_id: Optional[str],
    ) -> tuple[list[dict[str, Any]], Optional[datetime]]:
        notes: dict[str, dict[str, Any]] = {}
        latest_cache_at: Optional[datetime] = None
        candidate_dirs = [cache_root / "mmkv", cache_root / "prefs", cache_root / "external-text"]
        for directory in candidate_dirs:
            if not directory.exists():
                continue
            for path in directory.rglob("*"):
                if not path.is_file():
                    continue
                path_mtime = cls._mtime_to_datetime(path)
                if path_mtime and (latest_cache_at is None or path_mtime > latest_cache_at):
                    latest_cache_at = path_mtime
                texts = cls._read_full_text_candidates(path)
                for text in texts:
                    cls._extract_note_signals_from_note_records_text(text, owner_user_id=owner_user_id, notes=notes)
                    cls._extract_generic_note_cards_from_text(text, owner_user_id=owner_user_id, notes=notes)
        results = list(notes.values())
        results.sort(
            key=lambda item: (
                item.get("last_seen_at") or datetime.fromtimestamp(0, tz=timezone.utc),
                item.get("evidence_count") or 0,
                item.get("note_id") or "",
            ),
            reverse=True,
        )
        return results, latest_cache_at

    @classmethod
    def _build_status(
        cls,
        *,
        posted_count: int,
        public_count: int,
        private_count: int,
        recovered_count: int,
        cache_found: bool,
    ) -> tuple[str, bool, bool, list[str]]:
        warnings: list[str] = []
        if not cache_found:
            warnings.append("未找到可用离线缓存")
            return "cache_missing", False, True, warnings

        if posted_count <= 0 and public_count <= 0 and private_count <= 0:
            return "empty", True, False, warnings

        if recovered_count <= 0:
            warnings.append("离线缓存只恢复到了数量，尚未恢复出具体笔记")
            return "summary_only", False, True, warnings

        expected_public = public_count if public_count > 0 else max(posted_count - private_count, 0)
        if expected_public > 0 and recovered_count >= expected_public and private_count <= 0:
            return "complete", True, False, warnings

        warnings.append("离线缓存只恢复出部分笔记，建议保留在线补全兜底")
        return "partial", False, True, warnings

    @classmethod
    async def recover_account(cls, db: AsyncSession, account_id: int) -> dict[str, Any]:
        account = (
            await db.execute(select(Account).where(Account.id == account_id))
        ).scalars().first()
        if not account:
            raise ValueError(f"账号 {account_id} 不存在")

        cache_root, matched_summary, match_reason, preferred_device_ids = await cls._resolve_cache_match(db, account)
        matched_cache_device_id: Optional[int] = None
        if cache_root is not None:
            try:
                matched_cache_device_id = int(cache_root.name)
            except Exception:
                matched_cache_device_id = None

        warnings: list[str] = []
        profile_user_id = cls._clean_text(getattr(account, "xhs_user_id", None), max_length=120)
        profile_name = cls._clean_text(getattr(account, "display_name", None), max_length=120) or cls._clean_text(
            getattr(account, "nickname", None),
            max_length=120,
        )
        profile_share_link = None
        profile_avatar_url = cls._clean_text(getattr(account, "avatar_url", None), max_length=1200)
        posted_count = cls._parse_int(getattr(account, "notes_count", None), 0)
        public_count = 0
        private_count = 0
        collection_count = 0
        source_updated_at: Optional[datetime] = None

        if matched_summary:
            profile_user_id = matched_summary.get("profile_user_id") or profile_user_id
            profile_name = matched_summary.get("profile_name") or profile_name
            profile_share_link = matched_summary.get("profile_share_link") or profile_share_link
            profile_avatar_url = matched_summary.get("profile_avatar_url") or profile_avatar_url
            posted_count = max(posted_count, cls._parse_int(matched_summary.get("posted_count"), 0))
            public_count = cls._parse_int(matched_summary.get("public_count"), 0)
            private_count = cls._parse_int(matched_summary.get("private_count"), 0)
            collection_count = cls._parse_int(matched_summary.get("collection_count"), 0)
            source_updated_at = matched_summary.get("source_mtime")

        notes: list[dict[str, Any]] = []
        latest_cache_at = source_updated_at
        if cache_root is not None:
            recovered_notes, recovered_latest_cache_at = cls._recover_notes_from_cache_root(
                cache_root,
                owner_user_id=profile_user_id,
            )
            notes = recovered_notes
            if recovered_latest_cache_at and (latest_cache_at is None or recovered_latest_cache_at > latest_cache_at):
                latest_cache_at = recovered_latest_cache_at
        else:
            warnings.append("未在 run-logs/message-center/cache 下找到匹配的设备缓存")

        status, is_complete, needs_online_fallback, status_warnings = cls._build_status(
            posted_count=posted_count,
            public_count=public_count,
            private_count=private_count,
            recovered_count=len(notes),
            cache_found=cache_root is not None,
        )
        warnings.extend(status_warnings)
        if match_reason:
            warnings.insert(0, f"缓存匹配：{match_reason}")

        return {
            "account_id": int(account.id),
            "matched_device_id": preferred_device_ids[0] if preferred_device_ids else getattr(account, "device_id", None),
            "matched_cache_device_id": matched_cache_device_id,
            "source": "offline_cache",
            "status": status,
            "is_complete": is_complete,
            "needs_online_fallback": needs_online_fallback,
            "profile_name": profile_name,
            "profile_user_id": profile_user_id,
            "profile_share_link": profile_share_link,
            "profile_avatar_url": profile_avatar_url,
            "profile_updated_at": latest_cache_at,
            "summary": {
                "posted_count": posted_count,
                "public_count": public_count,
                "private_count": private_count,
                "collection_count": collection_count,
                "recovered_count": len(notes),
            },
            "notes": notes,
            "warnings": warnings,
        }
