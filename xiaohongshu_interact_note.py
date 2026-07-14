#!/usr/bin/env python3
"""
小红书搜索并互动脚本
====================

功能：
1. 在指定云机上打开小红书
2. 搜索目标关键词（默认：中铁咏月台）
3. 进入搜索结果里的笔记
4. 浏览笔记、翻图
5. 点赞、收藏
6. 按需关注作者
7. 按需评论
8. 将每一步操作的开始时间、结束时间、耗时和结果写入日志

默认设备按 xhs-1 处理：
    主机 IP: 192.168.2.125
    ADB 端口: 30000

使用示例：
    python3 xiaohongshu_interact_note.py
    python3 xiaohongshu_interact_note.py --comment "项目位置不错，先收藏看看"
    python3 xiaohongshu_interact_note.py 192.168.2.125 30000 --keyword "中铁咏月台" --image-swipes 3
"""

from __future__ import annotations

import argparse
import contextlib
try:
    import fcntl
except Exception:  # pragma: no cover - non-Unix fallback
    fcntl = None
import json
import random
import re
import sys
import threading
import time
import traceback
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Iterable, List, Sequence, Tuple

from xiaohongshu_mobile_common import (
    bounds_center,
    click_first_existing_text,
    click_first_large_clickable,
    click_first_matching_node,
    connect_device,
    ensure_hierarchy_ready,
    extract_text_entries,
    handle_system_dialogs,
    iter_nodes,
    log,
    parse_bounds,
    resolve_adb_device_address,
    start_xiaohongshu,
    wait_until,
)


DEFAULT_CLOUD_IP = "192.168.2.125"
DEFAULT_ADB_PORT = 30000
DEFAULT_CLOUD_NAME = "xhs-1"
DEFAULT_KEYWORD = "中铁咏月台"
TITLE_SEARCH_SUBMIT_TIMEOUT_SECONDS = 18.0
TARGET_SEARCH_SINGLE_SUBMIT_WAIT_SECONDS = 10.0
RUN_LOG_ROOT = Path(__file__).resolve().parent / "run-logs" / "interactions"
MIN_COMMENT_INTERVAL_SECONDS = 30.0
COMMENT_GATE_STATE_PATH = Path(__file__).resolve().parent / "run-logs" / "comment-gate.json"
COMMENT_GATE_LOCK_PATH = Path(__file__).resolve().parent / "run-logs" / "comment-gate.lock"
_COMMENT_GATE_THREAD_LOCK = threading.Lock()


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat()


def _sanitize_label(value: str) -> str:
    cleaned = re.sub(r"[^0-9A-Za-z._-]+", "_", str(value or "").strip())
    cleaned = re.sub(r"_+", "_", cleaned).strip("._")
    return cleaned or "interaction"


def _normalize_identity_text(value: str) -> str:
    normalized = str(value or "").strip().lower()
    normalized = re.sub(r"[\s|｜丨·•:：\-_/（）()\[\]【】{}<>《》“”\"'‘’、,，。.!！？?]+", "", normalized)
    return normalized


def _match_priority_blogger(
    author: str | None,
    priority_blogger_whitelist: Sequence[str] | None,
) -> str | None:
    normalized_author = _normalize_identity_text(author or "")
    if not normalized_author:
        return None
    for blogger in priority_blogger_whitelist or ():
        blogger_text = str(blogger or "").strip()
        if _normalize_identity_text(blogger_text) == normalized_author:
            return blogger_text
        identity_parts = [
            str(part or "").strip()
            for part in re.split(r"[|｜丨/]", blogger_text)
            if str(part or "").strip()
        ]
        if (
            len(identity_parts) == 2
            and re.fullmatch(r"[A-Za-z0-9_-]{4,40}", identity_parts[1])
            and any(
                _normalize_identity_text(part) == normalized_author
                for part in identity_parts
            )
        ):
            return blogger_text
    return None


def _extract_search_input_user_text(value: str) -> str:
    cleaned = str(value or "").strip()
    if not cleaned:
        return ""
    match = re.match(r"^搜索\s*[,，:：]\s*(.*)$", cleaned)
    if match:
        return match.group(1).strip()
    if cleaned == "搜索":
        return ""
    return cleaned


def _parse_target_users(raw_value: str | None) -> List[str] | None:
    if not raw_value:
        return None

    users = []
    for item in str(raw_value).split(","):
        value = item.strip()
        if value:
            users.append(value)
    return users or None


def _parse_comment_pool(raw_value: str | None) -> List[str] | None:
    if not raw_value:
        return None

    comments = [
        item.strip()
        for item in re.split(r"\s*\|\|\s*|\n+", str(raw_value))
        if item.strip()
    ]
    return comments or None


@contextlib.contextmanager
def _comment_submission_gate(recorder, **data: Any):
    COMMENT_GATE_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _COMMENT_GATE_THREAD_LOCK:
        lock_handle = COMMENT_GATE_LOCK_PATH.open("a+", encoding="utf-8")
        try:
            if fcntl is not None:
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_EX)
            last_comment_at = 0.0
            try:
                state = json.loads(COMMENT_GATE_STATE_PATH.read_text(encoding="utf-8") or "{}")
                last_comment_at = float(state.get("last_comment_wall_time") or 0.0)
            except Exception:
                last_comment_at = 0.0
            wait_seconds = round(max(0.0, MIN_COMMENT_INTERVAL_SECONDS - max(0.0, time.time() - last_comment_at)), 3)
            if wait_seconds > 0:
                recorder.emit_action(
                    "comment_interval_wait",
                    wait_seconds=wait_seconds,
                    min_interval_seconds=MIN_COMMENT_INTERVAL_SECONDS,
                    **data,
                )
                time.sleep(wait_seconds)
            state = {"sent": False}
            yield state
            if state.get("sent"):
                COMMENT_GATE_STATE_PATH.write_text(
                    json.dumps({"last_comment_wall_time": time.time()}, ensure_ascii=False),
                    encoding="utf-8",
                )
        finally:
            if fcntl is not None:
                fcntl.flock(lock_handle.fileno(), fcntl.LOCK_UN)
            lock_handle.close()


@dataclass
class InteractionFlowConfig:
    cloud_ip: str = DEFAULT_CLOUD_IP
    adb_port: int = DEFAULT_ADB_PORT
    keyword: str = DEFAULT_KEYWORD
    comment: str | None = None
    image_swipes: int = 2
    browse_seconds: int = 8
    result_index: int = 0
    target_users: List[str] | None = None
    priority_blogger_whitelist: List[str] | None = None
    target_notes_per_user: int = 1
    follow_author: bool = False
    comment_pool: List[str] | None = None
    max_comments: int | None = None
    search_max_scrolls: int = 5
    search_scroll_speed_factor: float = 1.0
    browse_only: bool = False
    target_note_title_keywords: List[str] | None = None
    target_note_specs: List[Dict[str, Any]] | None = None
    allow_title_search_fallback: bool = True
    own_identities: List[str] | None = None
    fast_action_confirm: bool = True
    cloud_name: str = DEFAULT_CLOUD_NAME
    log_file_path: str | None = None
    summary_file_path: str | None = None

    @property
    def adb_device(self) -> str:
        return resolve_adb_device_address(self.cloud_ip, self.adb_port)

    def to_record(self) -> Dict[str, Any]:
        return {
            "cloud_ip": self.cloud_ip,
            "adb_port": self.adb_port,
            "adb_device": self.adb_device,
            "cloud_name": self.cloud_name,
            "keyword": self.keyword,
            "comment": self.comment,
            "image_swipes": self.image_swipes,
            "browse_seconds": self.browse_seconds,
            "result_index": self.result_index,
            "target_users": self.target_users,
            "priority_blogger_whitelist": self.priority_blogger_whitelist,
            "target_notes_per_user": self.target_notes_per_user,
            "follow_author": self.follow_author,
            "comment_pool": self.comment_pool,
            "max_comments": self.max_comments,
            "search_max_scrolls": self.search_max_scrolls,
            "search_scroll_speed_factor": self.search_scroll_speed_factor,
            "browse_only": self.browse_only,
            "target_note_title_keywords": self.target_note_title_keywords,
            "target_note_specs": self.target_note_specs,
            "allow_title_search_fallback": self.allow_title_search_fallback,
            "own_identities": self.own_identities,
            "fast_action_confirm": self.fast_action_confirm,
            "log_file_path": self.log_file_path,
            "summary_file_path": self.summary_file_path,
        }


@dataclass
class SearchResultCard:
    bounds: Tuple[int, int, int, int]
    title: str = ""
    author: str = ""
    title_bounds: Tuple[int, int, int, int] | None = None
    matched_target_user: str | None = None
    matched_title_keyword: str | None = None
    matched_target_spec_key: str | None = None
    matched_priority_blogger: str | None = None
    content_type_hint: str = ""


@dataclass(frozen=True)
class SearchKeywordPlan:
    query: str
    mode: str = "keyword"
    source_titles: Tuple[str, ...] = ()
    source_spec_keys: Tuple[str, ...] = ()


def _search_plan_state_key(search_plan: SearchKeywordPlan) -> str:
    return "|".join(
        [
            str(search_plan.mode or "").strip(),
            _normalize_search_query_text(search_plan.query),
        ]
    )


@dataclass(frozen=True)
class SearchQueryPacing:
    main_search_min_scrolls: int
    main_search_min_seconds: float
    main_search_max_scrolls: int
    main_search_no_progress_scans: int
    latest_switch_min_scrolls: int
    latest_switch_no_hit_seconds: float
    title_switch_no_hit_seconds: float
    title_search_min_scrolls: int
    title_search_no_progress_scans: int
    max_scroll_budget: int
    profile: str


def _count_remaining_search_targets(
    *,
    remaining_users: Sequence[str] | None = None,
    remaining_titles: Sequence[str] | None = None,
    remaining_spec_keys: Sequence[str] | None = None,
) -> int:
    spec_count = len({str(item or "").strip() for item in (remaining_spec_keys or []) if str(item or "").strip()})
    if spec_count:
        return spec_count

    user_count = len({_normalize_identity_text(item) for item in (remaining_users or []) if _normalize_identity_text(item)})
    title_count = len({_normalize_search_query_text(item) for item in (remaining_titles or []) if _normalize_search_query_text(item)})
    return max(user_count, title_count, 1)


def _search_plan_matches_processed_target(
    search_plan: SearchKeywordPlan,
    *,
    matched_title_keyword: str | None = None,
    matched_target_spec_key: str | None = None,
) -> bool:
    if str(getattr(search_plan, "mode", "") or "") not in {"title_short", "title_long"}:
        return False
    matched_spec_key = str(matched_target_spec_key or "").strip()
    source_spec_keys = {
        str(key or "").strip()
        for key in getattr(search_plan, "source_spec_keys", ()) or ()
        if str(key or "").strip()
    }
    if source_spec_keys:
        return bool(matched_spec_key and matched_spec_key in source_spec_keys)

    matched_title_key = _normalize_identity_text(str(matched_title_keyword or ""))
    source_title_keys = {
        _normalize_identity_text(str(title or ""))
        for title in getattr(search_plan, "source_titles", ()) or ()
        if _normalize_identity_text(str(title or ""))
    }
    if source_title_keys:
        return bool(matched_title_key and matched_title_key in source_title_keys)
    return bool(matched_spec_key or matched_title_key)


def _build_search_query_pacing(
    *,
    search_query_mode: str,
    search_max_scrolls: int,
    has_title_fallback: bool,
    remaining_target_count: int,
    minimum_scroll_budget: int = 0,
    target_search_mode: bool = True,
) -> SearchQueryPacing:
    base_scrolls = max(0, int(search_max_scrolls or 0))
    remaining_count = max(1, int(remaining_target_count or 1))
    mode = str(search_query_mode or "keyword").strip() or "keyword"

    if mode == "keyword" and not target_search_mode:
        max_budget = max(base_scrolls, minimum_scroll_budget)
        return SearchQueryPacing(
            main_search_min_scrolls=0,
            main_search_min_seconds=0.0,
            main_search_max_scrolls=max_budget,
            main_search_no_progress_scans=0,
            latest_switch_min_scrolls=0,
            latest_switch_no_hit_seconds=0.0,
            title_switch_no_hit_seconds=60.0,
            title_search_min_scrolls=0,
            title_search_no_progress_scans=0,
            max_scroll_budget=max_budget,
            profile="keyword_only",
        )

    if mode == "keyword" and has_title_fallback:
        # 多目标任务优先覆盖主搜索词：只要结果卡签名持续变化就继续
        # 扫描；达到最低覆盖量后，连续三次没有新卡才提前进入标题
        # 兜底。这样恢复成功基线的主词覆盖率，同时避免无意义耗时。
        if remaining_count <= 1:
            title_seconds = 18.0
            main_scrolls = max(6, min(10, int(max(base_scrolls, 24) * 0.25)))
            main_seconds = title_seconds
            max_budget = max(main_scrolls + 4, min(max(base_scrolls, 12), 16))
            profile = "single_target_quick_fallback"
        elif remaining_count <= 3:
            title_seconds = 28.0
            main_scrolls = max(10, min(18, int(max(base_scrolls, 30) * 0.34)))
            main_seconds = title_seconds
            max_budget = max(main_scrolls + 6, min(max(base_scrolls, 22), 28))
            profile = "few_targets_balanced_fallback"
        else:
            title_seconds = 42.0
            main_scrolls = max(14, min(24, int(max(base_scrolls, 38) * 0.42)))
            main_seconds = title_seconds
            max_budget = max(main_scrolls + 10, min(max(base_scrolls, 34), 42))
            profile = "multi_target_main_keyword_first"

        return SearchQueryPacing(
            main_search_min_scrolls=main_scrolls,
            main_search_min_seconds=main_seconds,
            main_search_max_scrolls=max_budget,
            main_search_no_progress_scans=3,
            latest_switch_min_scrolls=0,
            latest_switch_no_hit_seconds=0.0,
            title_switch_no_hit_seconds=title_seconds,
            title_search_min_scrolls=0,
            title_search_no_progress_scans=0,
            max_scroll_budget=max(max_budget, minimum_scroll_budget),
            profile=profile,
        )

    if mode in {"title_short", "title_long"}:
        if remaining_count <= 1:
            max_budget = max(5, min(max(base_scrolls, 5), 6))
            title_seconds = 10.0
            profile = "single_target_precise_title"
        else:
            max_budget = max(7, min(max(base_scrolls, 7), 10))
            title_seconds = 12.0
            profile = "title_fallback"
        return SearchQueryPacing(
            main_search_min_scrolls=0,
            main_search_min_seconds=0.0,
            main_search_max_scrolls=0,
            main_search_no_progress_scans=0,
            latest_switch_min_scrolls=0,
            latest_switch_no_hit_seconds=0.0,
            title_switch_no_hit_seconds=title_seconds,
            title_search_min_scrolls=min(3, max_budget),
            title_search_no_progress_scans=3,
            max_scroll_budget=max(max_budget, minimum_scroll_budget),
            profile=profile,
        )

    return SearchQueryPacing(
        main_search_min_scrolls=0,
        main_search_min_seconds=0.0,
        main_search_max_scrolls=max(base_scrolls, minimum_scroll_budget),
        main_search_no_progress_scans=0,
        latest_switch_min_scrolls=0,
        latest_switch_no_hit_seconds=0.0,
        title_switch_no_hit_seconds=60.0,
        title_search_min_scrolls=0,
        title_search_no_progress_scans=0,
        max_scroll_budget=max(base_scrolls, minimum_scroll_budget),
        profile="keyword_only",
    )


def _search_query_progress_transition(
    *,
    search_query_mode: str,
    search_scrolls: int,
    consecutive_no_progress_scans: int,
    pacing: SearchQueryPacing,
) -> str:
    """Return the next target-search transition from real scan progress only."""
    mode = str(search_query_mode or "keyword").strip() or "keyword"
    if mode in {"title_short", "title_long"}:
        if search_scrolls >= pacing.max_scroll_budget:
            return "advance"
        if (
            search_scrolls >= pacing.title_search_min_scrolls
            and consecutive_no_progress_scans >= max(1, pacing.title_search_no_progress_scans)
        ):
            return "advance"
        return ""
    if mode != "keyword":
        return ""
    if search_scrolls >= pacing.main_search_max_scrolls:
        return "advance"
    if (
        search_scrolls >= pacing.main_search_min_scrolls
        and consecutive_no_progress_scans >= max(1, pacing.main_search_no_progress_scans)
    ):
        return "advance"
    return ""


def _processed_note_event_name(*, matched_required_note: bool) -> str:
    return (
        "target_note_processed"
        if matched_required_note
        else "priority_blogger_note_processed"
    )


def _build_identity_aliases(
    candidate: str,
    search_keyword: str | None = None,
) -> tuple[List[str], List[str]]:
    raw_value = str(candidate or "").strip()
    normalized_candidate = _normalize_identity_text(raw_value)
    if not normalized_candidate:
        return [], []

    exact_aliases: List[str] = []
    fuzzy_aliases: List[str] = []

    def _append(bucket: List[str], alias: str) -> None:
        text_value = _normalize_identity_text(alias)
        if text_value and text_value not in bucket:
            bucket.append(text_value)

    _append(exact_aliases, raw_value)
    segments = [segment.strip() for segment in re.split(r"[|｜丨/]+", raw_value) if segment.strip()]
    if len(segments) <= 1:
        for segment in segments:
            _append(exact_aliases, segment)
    else:
        _append(exact_aliases, segments[-1])

    normalized_keyword = _normalize_identity_text(search_keyword or "")
    has_specific_suffix = False
    if normalized_keyword:
        for alias in list(exact_aliases):
            if alias.startswith(normalized_keyword) and alias != normalized_keyword:
                suffix = alias[len(normalized_keyword):]
                if suffix:
                    has_specific_suffix = True
                    _append(exact_aliases, suffix)
                    _append(fuzzy_aliases, suffix)

    if has_specific_suffix:
        exact_aliases = [alias for alias in exact_aliases if alias != normalized_keyword]

    return exact_aliases, fuzzy_aliases


def _match_target_user(author: str, target_users: Sequence[str] | None, search_keyword: str | None = None) -> str | None:
    return _match_identity(author, target_users, search_keyword=search_keyword)


def _match_identity(value: str, candidates: Sequence[str] | None, *, search_keyword: str | None = None) -> str | None:
    normalized_value = _normalize_identity_text(value)
    if not normalized_value or not candidates:
        return None

    best_match: str | None = None
    best_score = -1
    for candidate in candidates:
        exact_aliases, fuzzy_aliases = _build_identity_aliases(
            str(candidate or ""),
            search_keyword=search_keyword,
        )
        if not exact_aliases:
            continue
        score = -1
        normalized_candidate = exact_aliases[0]
        exact_match_aliases = exact_aliases[1:] or [normalized_candidate]

        if normalized_candidate == normalized_value:
            score = 6
        else:
            for alias in exact_match_aliases:
                if alias == normalized_value:
                    score = max(score, 5)
                    continue
                if len(alias) >= 4 and len(normalized_value) <= max(48, len(alias) + 18) and alias in normalized_value:
                    score = max(score, 4)
                    continue
            for alias in fuzzy_aliases:
                if len(alias) >= 2 and (
                    normalized_value.startswith(alias)
                    or normalized_value.endswith(alias)
                    or alias.startswith(normalized_value)
                    or alias.endswith(normalized_value)
                ):
                    score = max(score, 4)
                    continue
                if len(alias) >= 3 and alias in normalized_value:
                    score = max(score, 3)
        if score > best_score:
            best_score = score
            best_match = candidate
    return best_match if best_score >= 0 else None


def _is_own_identity(value: str, own_identities: Sequence[str] | None) -> bool:
    return bool(_match_identity(value, own_identities))


def _match_target_note_title(title: str, target_note_title_keywords: Sequence[str] | None) -> str | None:
    if not title or not target_note_title_keywords:
        return None

    normalized_title = _normalize_identity_text(title)
    if not normalized_title:
        return None

    for keyword in target_note_title_keywords:
        normalized_keyword = _normalize_identity_text(keyword)
        if not normalized_keyword:
            continue
        if normalized_keyword in normalized_title:
            return keyword
        if normalized_title in normalized_keyword and len(normalized_title) >= 12:
            return keyword
        short_keyword = _normalize_identity_text(_derive_short_title_search_query(keyword))
        if short_keyword and (
            short_keyword in normalized_title
            or (len(short_keyword) >= 12 and normalized_title in short_keyword)
        ):
            return keyword
    return None


def _longest_common_substring_length(first: str, second: str) -> int:
    if not first or not second:
        return 0
    if len(first) > len(second):
        first, second = second, first
    previous = [0] * (len(first) + 1)
    best = 0
    for char_b in second:
        current = [0] * (len(first) + 1)
        for index, char_a in enumerate(first, start=1):
            if char_a == char_b:
                value = previous[index - 1] + 1
                current[index] = value
                if value > best:
                    best = value
        previous = current
    return best


def _match_target_note_title_by_strong_overlap(
    title: str,
    target_note_title_keywords: Sequence[str] | None,
) -> str | None:
    normalized_title = _normalize_identity_text(title)
    if not normalized_title or not target_note_title_keywords:
        return None

    for keyword in target_note_title_keywords:
        normalized_keyword = _normalize_identity_text(keyword)
        if not normalized_keyword:
            continue
        candidates = [normalized_keyword]
        short_keyword = _normalize_identity_text(_derive_short_title_search_query(keyword))
        if short_keyword and short_keyword not in candidates:
            candidates.append(short_keyword)
        for candidate in candidates:
            if len(candidate) < 12:
                continue
            overlap = _longest_common_substring_length(normalized_title, candidate)
            required_overlap = max(12, int(len(candidate) * 0.68))
            if overlap >= required_overlap:
                return keyword
    return None


def _is_synthetic_target_search_title(
    value: str,
    *,
    note_id: str = "",
    fetch_status: str = "",
    from_display_label: bool = False,
) -> bool:
    normalized = _normalize_identity_text(value)
    if not normalized:
        return True
    normalized_note_id = _normalize_identity_text(note_id)
    if normalized_note_id and normalized in {normalized_note_id, normalized_note_id[-8:]}:
        return True
    if re.fullmatch(r"目标笔记\d*", normalized):
        return True
    if re.fullmatch(r"(?:全部)?任务包\d*笔记\d*", normalized):
        return True
    if re.fullmatch(r"待补全对标笔记[0-9a-z]*", normalized):
        return True
    if re.fullmatch(r"参考笔记(?:未命名|[0-9a-z]{6,32})?", normalized):
        return True
    unresolved = str(fetch_status or "").strip().lower() in {
        "failed",
        "pending",
        "placeholder",
        "timeout",
    }
    return bool(from_display_label and unresolved)


def _normalize_target_note_specs(raw_specs: Sequence[Dict[str, Any]] | None) -> List[Dict[str, Any]]:
    specs: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for raw in raw_specs or []:
        if not isinstance(raw, dict):
            continue
        keyword = str(raw.get("keyword") or "").strip()
        users = [
            str(item or "").strip()
            for item in (raw.get("target_users") or raw.get("users") or [])
            if str(item or "").strip()
        ]
        note_id = str(raw.get("note_id") or raw.get("source_note_id") or "").strip()
        fetch_status = str(raw.get("fetch_status") or "").strip().lower()
        titles = [
            str(item or "").strip()
            for item in (raw.get("note_title_keywords") or raw.get("titles") or [])
            if str(item or "").strip()
            and not _is_synthetic_target_search_title(
                str(item or "").strip(),
                note_id=note_id,
                fetch_status=fetch_status,
            )
        ]
        note_url = str(raw.get("note_url") or raw.get("source_url") or raw.get("url") or "").strip()
        note_key = _normalize_identity_text(note_id or note_url)
        if not keyword and not users and not titles and not note_key:
            continue
        key_parts = [
            _normalize_identity_text(keyword),
            ",".join(_normalize_identity_text(item) for item in users),
            ",".join(_normalize_identity_text(item) for item in titles),
        ]
        if note_key:
            key_parts.insert(0, note_key)
        key = "|".join(key_parts)
        if key in seen:
            continue
        seen.add(key)
        normalized_spec = {
            "key": key or f"spec-{len(specs) + 1}",
            "keyword": keyword,
            "target_users": users,
            "note_title_keywords": titles,
        }
        if note_id:
            normalized_spec["note_id"] = note_id
        if note_url:
            normalized_spec["note_url"] = note_url
        search_titles = [
            str(item or "").strip()
            for item in (
                raw.get("search_titles")
                or raw.get("search_title_keywords")
                or raw.get("full_title_keywords")
                or []
            )
            if str(item or "").strip()
            and not _is_synthetic_target_search_title(
                str(item or "").strip(),
                note_id=note_id,
                fetch_status=fetch_status,
            )
        ]
        for field in ("title", "display_label", "note_title"):
            value = str(raw.get(field) or "").strip()
            if value and not _is_synthetic_target_search_title(
                value,
                note_id=note_id,
                fetch_status=fetch_status,
                from_display_label=field == "display_label",
            ):
                search_titles.append(value)
        search_titles = list(dict.fromkeys(search_titles))
        if search_titles:
            normalized_spec["search_titles"] = search_titles
        comment_pool = [
            str(item or "").strip()
            for item in (
                raw.get("comment_pool")
                or raw.get("comments")
                or raw.get("comment_candidates")
                or []
            )
            if str(item or "").strip()
        ]
        if comment_pool:
            normalized_spec["comment_pool"] = list(dict.fromkeys(comment_pool))
        specs.append(normalized_spec)
    return specs


def _match_target_note_spec(
    *,
    author: str,
    title: str,
    specs: Sequence[Dict[str, Any]] | None,
    search_keyword: str | None = None,
    remaining_keys: set[str] | None = None,
) -> Dict[str, str] | None:
    normalized_specs = _normalize_target_note_specs(specs)
    if not normalized_specs:
        return None

    for spec in normalized_specs:
        spec_key = str(spec.get("key") or "").strip()
        if remaining_keys is not None and spec_key not in remaining_keys:
            continue
        spec_users = list(spec.get("target_users") or [])
        spec_titles = list(spec.get("note_title_keywords") or [])
        matched_user = (
            _match_target_user(author, spec_users, search_keyword=search_keyword)
            if spec_users
            else str(author or "").strip()
        )
        if spec_users and not matched_user:
            continue
        matched_title = _match_target_note_title(title, spec_titles) if spec_titles else ""
        if spec_titles and not matched_title and matched_user:
            matched_title = _match_target_note_title_by_strong_overlap(title, spec_titles) or ""
        if spec_titles and not matched_title:
            continue
        return {
            "key": spec_key,
            "target_user": matched_user or "",
            "title_keyword": matched_title or "",
        }
    return None


def _scope_config_targets_to_specs(config: InteractionFlowConfig) -> None:
    normalized_specs = _normalize_target_note_specs(config.target_note_specs)
    if not normalized_specs:
        return

    spec_users: List[str] = []
    spec_titles: List[str] = []
    for spec in normalized_specs:
        for user in spec.get("target_users") or []:
            user = str(user or "").strip()
            if user and user not in spec_users:
                spec_users.append(user)
        for title in [*(spec.get("note_title_keywords") or []), *(spec.get("search_titles") or [])]:
            title = str(title or "").strip()
            if title and title not in spec_titles:
                spec_titles.append(title)

    if spec_users:
        config.target_users = spec_users
    if spec_titles:
        config.target_note_title_keywords = spec_titles


def _build_card_signature(card: SearchResultCard) -> str:
    normalized_author = _normalize_identity_text(card.author)
    normalized_title = _normalize_identity_text(card.title)[:80]
    x1, y1, x2, y2 = card.bounds
    if normalized_author or normalized_title:
        return f"{normalized_author}|{normalized_title}"
    return f"bounds:{x1}:{y1}:{x2}:{y2}"


def _visible_search_cards_signature(d, *, limit: int = 4) -> str:
    try:
        xml_text, _ = _dump_search_hierarchy(d)
        entries = extract_text_entries(xml_text)
        cards = _collect_note_cards(d, xml_text=xml_text, entries=entries)
    except Exception:
        return ""
    return "|".join(
        signature
        for signature in (_build_card_signature(card) for card in cards[: max(1, int(limit or 1))])
        if signature
    )


def _search_cards_match_expected_texts(
    cards: Sequence[SearchResultCard],
    expected_texts: Sequence[str] | None,
) -> bool:
    expected_queries = []
    for text in expected_texts or []:
        normalized = _normalize_search_query_text(text)
        if normalized and len(normalized) >= 5:
            expected_queries.append(normalized)
        short_query = _normalize_search_query_text(_derive_short_title_search_query(text))
        if short_query and len(short_query) >= 5 and short_query not in expected_queries:
            expected_queries.append(short_query)
    if not expected_queries:
        return True

    for card in cards:
        normalized_title = _normalize_search_query_text(card.title)
        if not normalized_title:
            continue
        for expected in expected_queries:
            if expected in normalized_title:
                return True
            if len(expected) >= 12 and normalized_title in expected and len(normalized_title) >= 8:
                return True
            if len(expected) >= 12:
                overlap = _longest_common_substring_length(normalized_title, expected)
                if overlap >= max(12, int(len(expected) * 0.68)):
                    return True
    return False


def _top_clipped_target_author_visible(
    d,
    *,
    target_note_specs: Sequence[Dict[str, Any]] | None = None,
    source_spec_keys: Sequence[str] | None = None,
    search_keyword: str | None = None,
    xml_text: str | None = None,
    entries: Sequence[Dict[str, Any]] | None = None,
) -> bool:
    spec_keys = {
        str(key or "").strip()
        for key in (source_spec_keys or [])
        if str(key or "").strip()
    }
    if not spec_keys:
        return False
    specs = [
        spec for spec in _normalize_target_note_specs(target_note_specs)
        if str(spec.get("key") or "").strip() in spec_keys
    ]
    if not specs:
        return False
    if xml_text is None:
        xml_text, _ = _dump_search_hierarchy(d)
    if entries is None:
        entries = extract_text_entries(xml_text)
    _, height = d.window_size()
    top_limit = int(height * 0.18)
    min_y = int(height * 0.08)
    for entry in entries:
        value = str(entry.get("value") or "").strip()
        if not value:
            continue
        _, y1, _, y2 = entry.get("bounds") or (0, 0, 0, 0)
        if y2 <= min_y or y1 >= top_limit + 8:
            continue
        for spec in specs:
            if _match_target_user(value, spec.get("target_users") or [], search_keyword=search_keyword):
                return True
    return False


def _reveal_top_clipped_target_card(
    d,
    *,
    target_note_specs: Sequence[Dict[str, Any]] | None = None,
    source_spec_keys: Sequence[str] | None = None,
    search_keyword: str | None = None,
) -> bool:
    if not _top_clipped_target_author_visible(
        d,
        target_note_specs=target_note_specs,
        source_spec_keys=source_spec_keys,
        search_keyword=search_keyword,
    ):
        return False
    width, height = d.window_size()
    x = width // 2
    d.swipe(x, int(height * 0.26), x, int(height * 0.40), 0.12)
    time.sleep(0.35)
    return True


def _human_pause(base_seconds: float, jitter_seconds: float = 0.45) -> None:
    duration = max(0.25, base_seconds + random.uniform(-jitter_seconds, jitter_seconds))
    time.sleep(duration)


def _wait_for_stable_ui(predicate, *, timeout: float = 1.2, interval: float = 0.06, stable_hits: int = 1) -> bool:
    deadline = time.time() + max(0.1, float(timeout))
    hits = 0
    while time.time() < deadline:
        if predicate():
            hits += 1
            if hits >= max(1, int(stable_hits)):
                return True
        else:
            hits = 0
        time.sleep(max(0.03, float(interval)))
    return False


def _clamp(value: int, minimum: int, maximum: int) -> int:
    return max(minimum, min(maximum, int(value)))


def _human_tap_bounds(
    d,
    bounds: Tuple[int, int, int, int],
    *,
    x_ratio_range: Tuple[float, float] = (0.40, 0.66),
    y_ratio_range: Tuple[float, float] = (0.30, 0.58),
    settle_range: Tuple[float, float] = (0.35, 0.85),
) -> Tuple[int, int]:
    width, height = d.window_size()
    x1, y1, x2, y2 = bounds
    box_width = max(1, x2 - x1)
    box_height = max(1, y2 - y1)
    tap_x = x1 + int(box_width * random.uniform(*x_ratio_range)) + random.randint(-8, 8)
    tap_y = y1 + int(box_height * random.uniform(*y_ratio_range)) + random.randint(-10, 10)
    tap_x = _clamp(tap_x, 5, max(5, width - 5))
    tap_y = _clamp(tap_y, 5, max(5, height - 5))
    d.click(tap_x, tap_y)
    time.sleep(random.uniform(*settle_range))
    return tap_x, tap_y


def _visible_search_result_bounds(
    d,
    bounds: Tuple[int, int, int, int],
    *,
    min_height_ratio: float = 0.026,
) -> Tuple[int, int, int, int] | None:
    width, height = d.window_size()
    x1, y1, x2, y2 = bounds
    top_limit = int(height * 0.18) + 8
    bottom_limit = int(height * 0.92) - 8
    visible_y1 = max(y1, top_limit)
    visible_y2 = min(y2, bottom_limit)
    if visible_y2 - visible_y1 < max(36, int(height * min_height_ratio)):
        return None
    return (
        _clamp(x1, 5, max(5, width - 5)),
        visible_y1,
        _clamp(x2, 5, max(5, width - 5)),
        visible_y2,
    )


def _tap_search_result_card_body(
    d,
    card: SearchResultCard,
    *,
    settle_range: Tuple[float, float] = (0.45, 1.05),
) -> Tuple[int, int]:
    if card.title_bounds:
        safe_title_bounds = _visible_search_result_bounds(
            d,
            card.title_bounds,
            min_height_ratio=0.010,
        )
        if not safe_title_bounds:
            safe_card_bounds = _visible_search_result_bounds(d, card.bounds) or card.bounds
            return _human_tap_bounds(
                d,
                safe_card_bounds,
                x_ratio_range=(0.32, 0.72),
                y_ratio_range=(0.28, 0.56),
                settle_range=settle_range,
            )
        tx1, ty1, tx2, ty2 = safe_title_bounds
        title_width = max(1, tx2 - tx1)
        title_height = max(1, ty2 - ty1)
        tap_x = tx1 + int(title_width * random.uniform(0.20, 0.82)) + random.randint(-6, 6)
        tap_y = ty1 + int(title_height * random.uniform(0.35, 0.80)) + random.randint(-6, 6)
        width, height = d.window_size()
        if title_width < int(width * 0.16) or title_height < int(height * 0.022):
            return _human_tap_bounds(
                d,
                _visible_search_result_bounds(d, card.bounds) or card.bounds,
                x_ratio_range=(0.32, 0.72),
                y_ratio_range=(0.28, 0.56),
                settle_range=settle_range,
            )
        tap_x = _clamp(tap_x, 5, max(5, width - 5))
        tap_y = _clamp(tap_y, 5, max(5, height - 5))
        d.click(tap_x, tap_y)
        time.sleep(random.uniform(*settle_range))
        return tap_x, tap_y

    return _human_tap_bounds(
        d,
        _visible_search_result_bounds(d, card.bounds) or card.bounds,
        x_ratio_range=(0.30, 0.72),
        y_ratio_range=(0.28, 0.56),
        settle_range=settle_range,
    )


def _tap_search_result_card_visual_area(
    d,
    card: SearchResultCard,
    *,
    settle_range: Tuple[float, float] = (0.45, 1.05),
) -> Tuple[int, int]:
    width, height = d.window_size()
    x1, y1, x2, y2 = card.bounds
    safe_card_bounds = _visible_search_result_bounds(d, card.bounds)
    if safe_card_bounds:
        _, safe_y1, _, safe_y2 = safe_card_bounds
    else:
        safe_y1, safe_y2 = y1, y2
    box_width = max(1, x2 - x1)
    box_height = max(1, y2 - y1)
    visual_top = max(y1 + int(box_height * 0.12), safe_y1)
    visual_bottom = min(y1 + int(box_height * 0.46), safe_y2)
    if card.title_bounds:
        visual_bottom = min(visual_bottom, card.title_bounds[1] - 10)
    if visual_bottom - visual_top < max(36, int(height * 0.03)):
        return _human_tap_bounds(
            d,
            safe_card_bounds or card.bounds,
            x_ratio_range=(0.28, 0.72),
            y_ratio_range=(0.18, 0.42),
            settle_range=settle_range,
        )

    tap_x = x1 + int(box_width * random.uniform(0.24, 0.76)) + random.randint(-8, 8)
    tap_y = random.randint(visual_top, visual_bottom)
    tap_x = _clamp(tap_x, 5, max(5, width - 5))
    tap_y = _clamp(tap_y, 5, max(5, height - 5))
    d.click(tap_x, tap_y)
    time.sleep(random.uniform(*settle_range))
    return tap_x, tap_y


def _tap_search_result_card_title_text(
    d,
    card: SearchResultCard,
    *,
    settle_range: Tuple[float, float] = (0.45, 1.05),
) -> Tuple[int, int] | None:
    title_keyword = str(card.matched_title_keyword or "").strip()
    if not title_keyword or not card.title_bounds:
        return None
    safe_title_bounds = _visible_search_result_bounds(
        d,
        card.title_bounds,
        min_height_ratio=0.010,
    )
    if not safe_title_bounds:
        return None
    return _human_tap_bounds(
        d,
        safe_title_bounds,
        x_ratio_range=(0.30, 0.70),
        y_ratio_range=(0.42, 0.78),
        settle_range=settle_range,
    )


def _tap_search_result_card_open_attempt(
    d,
    card: SearchResultCard,
    *,
    attempt: int,
    settle_range: Tuple[float, float] = (0.45, 1.05),
) -> Tuple[int, int]:
    safe_retry_card = bool(
        _is_high_confidence_target_card(card) or card.matched_priority_blogger
    )
    if attempt <= 0:
        if safe_retry_card:
            return _tap_search_result_card_visual_area(d, card, settle_range=settle_range)
        return _tap_search_result_card_body(d, card, settle_range=settle_range)

    if attempt == 1:
        if safe_retry_card:
            title_tap = _tap_search_result_card_title_text(d, card, settle_range=settle_range)
            if title_tap:
                return title_tap
            return _tap_search_result_card_body(d, card, settle_range=settle_range)
        if card.title_bounds:
            return _human_tap_bounds(
                d,
                card.title_bounds,
                x_ratio_range=(0.24, 0.78),
                y_ratio_range=(0.42, 0.84),
                settle_range=settle_range,
            )
        return _human_tap_bounds(
            d,
            card.bounds,
            x_ratio_range=(0.34, 0.72),
            y_ratio_range=(0.34, 0.60),
            settle_range=settle_range,
        )

    if safe_retry_card:
        return _human_tap_bounds(
            d,
            _visible_search_result_bounds(d, card.bounds) or card.bounds,
            x_ratio_range=(0.34, 0.70),
            y_ratio_range=(0.24, 0.52),
            settle_range=settle_range,
        )

    return _human_tap_bounds(
        d,
        _visible_search_result_bounds(d, card.bounds) or card.bounds,
        x_ratio_range=(0.34, 0.70),
        y_ratio_range=(0.24, 0.52),
        settle_range=settle_range,
    )


def _is_high_confidence_target_card(card: SearchResultCard) -> bool:
    return bool(card.matched_target_spec_key or (card.matched_target_user and card.matched_title_keyword))


def _should_keep_high_confidence_card_retryable(card: SearchResultCard) -> bool:
    return _is_high_confidence_target_card(card)


def _match_target_note_spec_with_card_fallback(
    *,
    detail_author: str,
    card: SearchResultCard,
    specs: Sequence[Dict[str, Any]] | None,
    search_keyword: str | None = None,
) -> Dict[str, str] | None:
    remaining_keys = {card.matched_target_spec_key} if card.matched_target_spec_key else None
    matched = _match_target_note_spec(
        author=detail_author or card.author,
        title=card.title,
        specs=specs,
        search_keyword=search_keyword,
        remaining_keys=remaining_keys,
    )
    if matched or not _should_keep_high_confidence_card_retryable(card):
        return matched
    return _match_target_note_spec(
        author=card.author,
        title=card.title,
        specs=specs,
        search_keyword=search_keyword,
        remaining_keys=remaining_keys,
    )


def _human_swipe_path(
    d,
    start: Tuple[int, int],
    end: Tuple[int, int],
    *,
    curve_offset: int = 36,
    point_duration_range: Tuple[float, float] = (0.015, 0.045),
    post_pause_range: Tuple[float, float] = (1.0, 1.6),
) -> None:
    width, height = d.window_size()
    start_x, start_y = start
    end_x, end_y = end
    mid1 = (
        _clamp(int(start_x * 0.72 + end_x * 0.28) + random.randint(-curve_offset, curve_offset), 5, max(5, width - 5)),
        _clamp(int(start_y * 0.72 + end_y * 0.28) + random.randint(-22, 22), 5, max(5, height - 5)),
    )
    mid2 = (
        _clamp(int(start_x * 0.32 + end_x * 0.68) + random.randint(-curve_offset, curve_offset), 5, max(5, width - 5)),
        _clamp(int(start_y * 0.32 + end_y * 0.68) + random.randint(-22, 22), 5, max(5, height - 5)),
    )
    points = [
        (_clamp(start_x, 5, max(5, width - 5)), _clamp(start_y, 5, max(5, height - 5))),
        mid1,
        mid2,
        (_clamp(end_x, 5, max(5, width - 5)), _clamp(end_y, 5, max(5, height - 5))),
    ]
    if hasattr(d, "swipe_points"):
        d.swipe_points(points, duration=random.uniform(*point_duration_range))
    else:
        d.swipe(points[0][0], points[0][1], points[-1][0], points[-1][1], random.uniform(0.14, 0.24))
    time.sleep(random.uniform(*post_pause_range))


def _human_vertical_scroll(
    d,
    *,
    start_y_ratio_range: Tuple[float, float] = (0.78, 0.84),
    end_y_ratio_range: Tuple[float, float] = (0.30, 0.40),
    x_ratio_range: Tuple[float, float] = (0.44, 0.58),
    post_pause_range: Tuple[float, float] = (1.0, 1.6),
) -> None:
    width, height = d.window_size()
    start = (
        int(width * random.uniform(*x_ratio_range)),
        int(height * random.uniform(*start_y_ratio_range)),
    )
    end = (
        int(width * random.uniform(*x_ratio_range)),
        int(height * random.uniform(*end_y_ratio_range)),
    )
    _human_swipe_path(d, start, end, curve_offset=30, post_pause_range=post_pause_range)


def _short_search_result_scroll(
    d,
    *,
    index: int,
    search_keyword: str,
    recorder: Any | None = None,
    speed_factor: float = 2.2,
) -> None:
    width, height = d.window_size()
    start_x = int(width * random.uniform(0.46, 0.54))
    end_x = int(width * random.uniform(0.45, 0.55))
    start_y = int(height * random.uniform(0.78, 0.82))
    scroll_distance = int(height * random.uniform(0.205, 0.225))
    scroll_distance = max(int(height * 0.19), min(scroll_distance, int(height * 0.24)))
    end_y = max(int(height * 0.34), start_y - scroll_distance)
    duration = round(random.uniform(0.24, 0.32) / min(max(float(speed_factor or 1.0), 0.5), 2.2), 3)
    duration = max(0.045, duration)
    d.swipe(start_x, start_y, end_x, end_y, duration)
    if recorder:
        recorder.emit_action(
            "search_results_scroll",
            index=index,
            search_keyword=search_keyword,
            start_x=start_x,
            start_y=start_y,
            end_x=end_x,
            end_y=end_y,
            distance=start_y - end_y,
            duration=duration,
        )


def _human_horizontal_gallery_swipe(
    d,
    *,
    y_ratio_range: Tuple[float, float] = (0.41, 0.49),
    start_x_ratio_range: Tuple[float, float] = (0.78, 0.88),
    end_x_ratio_range: Tuple[float, float] = (0.16, 0.28),
    post_pause_range: Tuple[float, float] = (0.9, 1.4),
) -> None:
    width, height = d.window_size()
    common_y = int(height * random.uniform(*y_ratio_range))
    start = (
        int(width * random.uniform(*start_x_ratio_range)),
        common_y + random.randint(-18, 18),
    )
    end = (
        int(width * random.uniform(*end_x_ratio_range)),
        common_y + random.randint(-18, 18),
    )
    _human_swipe_path(d, start, end, curve_offset=44, post_pause_range=post_pause_range)


def _derive_target_alias(target_user: str, keyword: str) -> str:
    alias = str(target_user or "").strip()
    raw_keyword = str(keyword or "").strip()
    keyword_variants = [raw_keyword]
    compact_keyword = re.sub(r"\s+", "", raw_keyword)
    if compact_keyword and compact_keyword not in keyword_variants:
        keyword_variants.append(compact_keyword)
    short_keyword = compact_keyword.replace("中铁", "", 1).strip()
    if short_keyword and short_keyword not in keyword_variants:
        keyword_variants.append(short_keyword)

    for token in keyword_variants:
        if token:
            alias = alias.replace(token, "")

    alias = re.sub(r"[|｜·•\-_/]+", " ", alias)
    alias = re.sub(r"\s+", " ", alias).strip()
    return alias


def _build_target_search_keywords(keyword: str, target_users: Sequence[str] | None) -> List[str]:
    base_keyword = str(keyword or "").strip()
    if base_keyword:
        return [base_keyword]

    search_keywords: List[str] = []
    for target_user in target_users or []:
        target_user = str(target_user or "").strip()
        if target_user and target_user not in search_keywords:
            search_keywords.append(target_user)
    return search_keywords


def _normalize_search_query_text(value: str) -> str:
    raw_value = str(value or "").strip()
    if not raw_value:
        return ""

    area_placeholder = "__AREA_SQM__"
    raw_value = raw_value.replace("㎡", area_placeholder)
    raw_value = unicodedata.normalize("NFKC", raw_value)
    raw_value = raw_value.replace(area_placeholder, "㎡")
    if not raw_value:
        return ""

    cleaned_chars: List[str] = []
    for char in raw_value:
        if char == "㎡":
            cleaned_chars.append(char)
            continue
        if char.isalnum():
            cleaned_chars.append(char)

    cleaned = "".join(cleaned_chars)
    cleaned = re.sub(r"\s+", "", cleaned)
    return cleaned.strip()


def _derive_short_title_search_query(title: str) -> str:
    raw_title = str(title or "").strip()
    area_placeholder = "__AREA_SQM__"
    raw_title = raw_title.replace("㎡", area_placeholder)
    raw_title = unicodedata.normalize("NFKC", raw_title)
    raw_title = raw_title.replace(area_placeholder, "㎡")
    if not raw_title:
        return ""

    segments = [
        _normalize_search_query_text(segment)
        for segment in re.split(r"""[|｜丨·•:：;；,，。.!！？?、/（）()\[\]【】{}<>《》“”"'‘’\s]+""", raw_title)
    ]
    segments = [segment for segment in segments if segment]
    meaningful_segments = [segment for segment in segments if len(segment) >= 5]
    if meaningful_segments:
        best_segment = sorted(
            meaningful_segments,
            key=lambda item: (-_title_search_query_specificity_score(item), -len(item), item),
        )[0]
        return best_segment[:18].strip()

    normalized = _normalize_search_query_text(raw_title)
    if len(normalized) <= 18:
        return normalized
    return normalized[:18].strip()


_GENERIC_TITLE_SEARCH_FRAGMENTS = (
    "真正",
    "高阶",
    "改善",
    "地段",
    "产品",
    "在线",
    "双在线",
    "顶流",
    "红盘",
    "神盘",
    "必看",
    "热销",
    "去化",
    "抢藏",
    "热潮",
    "凭什么",
    "一战封神",
    "炸",
    "香",
)

_TITLE_SEARCH_ANCHOR_FRAGMENTS = (
    "建发",
    "璟园",
    "云湖",
    "朗云",
    "朗月",
    "沙洲湖",
    "姑苏",
    "苏州",
    "张家港",
    "港城",
    "园林",
    "洋房",
    "会所",
)


def _is_generic_title_search_query(query: str) -> bool:
    normalized = _normalize_search_query_text(query)
    if not normalized:
        return True
    if re.search(r"[A-Za-z0-9]|㎡", normalized):
        return False
    if any(fragment in normalized for fragment in _TITLE_SEARCH_ANCHOR_FRAGMENTS):
        return False

    residue = normalized
    for fragment in sorted(_GENERIC_TITLE_SEARCH_FRAGMENTS, key=len, reverse=True):
        residue = residue.replace(fragment, "")
    residue = re.sub(r"[的一了是和与又也都很真太双]+", "", residue)
    return len(residue) <= 1


def _title_search_query_specificity_score(query: str) -> int:
    normalized = _normalize_search_query_text(query)
    if not normalized:
        return -1000
    score = len(normalized)
    if _is_generic_title_search_query(normalized):
        score -= 100
    if any(fragment in normalized for fragment in _TITLE_SEARCH_ANCHOR_FRAGMENTS):
        score += 40
    if re.search(r"[A-Za-z0-9]|㎡", normalized):
        score += 12
    return score


def _is_specific_title_search_query(query: str) -> bool:
    normalized = _normalize_search_query_text(query)
    if _is_generic_title_search_query(normalized):
        return False
    if len(normalized) >= 5:
        return True
    if re.search(r"\d", normalized) and len(normalized) >= 4:
        return True
    return False


def _build_target_search_plans(
    keyword: str,
    target_users: Sequence[str] | None,
    target_note_title_keywords: Sequence[str] | None = None,
    target_note_specs: Sequence[Dict[str, Any]] | None = None,
    allow_title_search_fallback: bool = True,
) -> List[SearchKeywordPlan]:
    plans: List[SearchKeywordPlan] = []
    plan_by_query_key: Dict[str, SearchKeywordPlan] = {}

    def _append_plan(
        query: str,
        mode: str,
        source_titles: Sequence[str] | None = None,
        source_spec_keys: Sequence[str] | None = None,
    ) -> None:
        normalized_query = _normalize_search_query_text(query)
        if not normalized_query:
            return
        new_titles = tuple(str(item or "").strip() for item in (source_titles or []) if str(item or "").strip())
        new_spec_keys = tuple(str(item or "").strip() for item in (source_spec_keys or []) if str(item or "").strip())
        existing = plan_by_query_key.get(normalized_query)
        if existing:
            merged = SearchKeywordPlan(
                query=existing.query,
                mode=existing.mode,
                source_titles=tuple(dict.fromkeys([*existing.source_titles, *new_titles])),
                source_spec_keys=tuple(dict.fromkeys([*existing.source_spec_keys, *new_spec_keys])),
            )
            plan_by_query_key[normalized_query] = merged
            for index, plan in enumerate(plans):
                if _normalize_search_query_text(plan.query) == normalized_query:
                    plans[index] = merged
                    break
            return
        plan = SearchKeywordPlan(
            query=str(query or "").strip(),
            mode=mode,
            source_titles=new_titles,
            source_spec_keys=new_spec_keys,
        )
        plan_by_query_key[normalized_query] = plan
        plans.append(plan)

    normalized_specs = _normalize_target_note_specs(target_note_specs)
    combined_target_users: List[str] = []
    seen_user_keys: set[str] = set()
    for item in list(target_users or []) + [
        user
        for spec in normalized_specs
        for user in (spec.get("target_users") or [])
    ]:
        user = str(item or "").strip()
        user_key = _normalize_identity_text(user)
        if not user or not user_key or user_key in seen_user_keys:
            continue
        seen_user_keys.add(user_key)
        combined_target_users.append(user)

    title_keywords: List[Tuple[str, Tuple[str, ...]]] = []
    title_source_keys: Dict[str, set[str]] = {}
    title_display: Dict[str, str] = {}
    raw_title_items: List[Tuple[str, Tuple[str, ...]]] = []
    if not normalized_specs:
        raw_title_items.extend(
            (str(item or "").strip(), ())
            for item in (target_note_title_keywords or [])
        )
    for spec in normalized_specs:
        spec_key = str(spec.get("key") or "").strip()
        search_titles = list(spec.get("search_titles") or [])
        fallback_titles = [
            str(title or "").strip()
            for title in (search_titles or list(spec.get("note_title_keywords") or []))
            if str(title or "").strip()
        ]
        if fallback_titles:
            full_title = max(
                fallback_titles,
                key=lambda title: (
                    len(_normalize_search_query_text(title)),
                    _title_search_query_specificity_score(title),
                ),
            )
            raw_title_items.append((full_title, (spec_key,)))
    for item, source_spec_keys in raw_title_items:
        title = str(item or "").strip()
        title_key = _normalize_search_query_text(title)
        if not title or not title_key:
            continue
        title_display.setdefault(title_key, title)
        title_source_keys.setdefault(title_key, set()).update(key for key in source_spec_keys if key)

    for title_key, title in title_display.items():
        title_keywords.append((title, tuple(sorted(title_source_keys.get(title_key) or []))))

    base_keywords = _build_target_search_keywords(keyword, combined_target_users)
    base_query_keys = {
        _normalize_search_query_text(item)
        for item in base_keywords
        if _normalize_search_query_text(item)
    }
    for item in base_keywords:
        _append_plan(item, "keyword")

    if not allow_title_search_fallback:
        return plans

    for title, source_spec_keys in title_keywords:
        normalized_title = _normalize_search_query_text(title)
        short_title = _derive_short_title_search_query(title)
        normalized_short_title = _normalize_search_query_text(short_title)
        if (
            normalized_short_title
            and normalized_short_title != normalized_title
            and normalized_short_title not in base_query_keys
            and _is_specific_title_search_query(normalized_short_title)
        ):
            _append_plan(
                normalized_short_title,
                "title_short",
                [] if source_spec_keys else [title],
                source_spec_keys,
            )
    for title, source_spec_keys in title_keywords:
        normalized_title = _normalize_search_query_text(title)
        if (
            normalized_title
            and normalized_title not in base_query_keys
            and _is_specific_title_search_query(normalized_title)
        ):
            _append_plan(
                normalized_title,
                "title_long",
                [] if source_spec_keys else [title],
                source_spec_keys,
            )

    return plans


class InteractionRunRecorder:
    """将互动流程的关键步骤和动作落盘，便于复盘与复用。"""

    def __init__(self, config: InteractionFlowConfig):
        self.config = config
        self.run_started_at = _now_iso()
        self._run_started_perf = time.perf_counter()
        self.run_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{_sanitize_label(config.cloud_name)}"
        self.log_file_path = self._resolve_log_file_path()
        self.summary_file_path = self._resolve_summary_file_path()
        self.log_file_path.parent.mkdir(parents=True, exist_ok=True)
        self.summary_file_path.parent.mkdir(parents=True, exist_ok=True)
        self.steps: List[Dict[str, Any]] = []
        self.action_counts: Dict[str, int] = {}
        self._finished = False

        self.emit(
            {
                "type": "run_started",
                "run_id": self.run_id,
                "config": self.config.to_record(),
                "started_at": self.run_started_at,
            }
        )

    def _resolve_log_file_path(self) -> Path:
        if self.config.log_file_path:
            return Path(self.config.log_file_path)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        return RUN_LOG_ROOT / f"{timestamp}_{_sanitize_label(self.config.cloud_name)}.jsonl"

    def _resolve_summary_file_path(self) -> Path:
        if self.config.summary_file_path:
            return Path(self.config.summary_file_path)
        return self.log_file_path.with_suffix(".summary.json")

    def emit(self, event: Dict[str, Any]) -> None:
        payload = dict(event)
        payload.setdefault("timestamp", _now_iso())
        with self.log_file_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, ensure_ascii=False) + "\n")

    def start_step(self, step: str, **data: Any) -> Dict[str, Any]:
        token = {
            "step": step,
            "started_at": _now_iso(),
            "started_perf": time.perf_counter(),
            "data": {key: value for key, value in data.items() if value is not None},
        }
        self.emit(
            {
                "type": "step",
                "status": "started",
                "step": step,
                "started_at": token["started_at"],
                "data": token["data"],
            }
        )
        return token

    def finish_step(
        self,
        token: Dict[str, Any],
        *,
        status: str,
        error: str | None = None,
        **data: Any,
    ) -> Dict[str, Any]:
        finished_at = _now_iso()
        duration_seconds = round(time.perf_counter() - token["started_perf"], 3)
        merged_data = dict(token["data"])
        merged_data.update({key: value for key, value in data.items() if value is not None})

        record = {
            "step": token["step"],
            "status": status,
            "started_at": token["started_at"],
            "finished_at": finished_at,
            "duration_seconds": duration_seconds,
            "data": merged_data,
        }
        if error:
            record["error"] = error

        self.steps.append(record)
        self.emit({"type": "step", **record})
        return record

    def skip_step(self, step: str, reason: str, **data: Any) -> Dict[str, Any]:
        token = self.start_step(step, **data)
        return self.finish_step(token, status="skipped", reason=reason)

    def emit_action(self, action: str, **data: Any) -> None:
        self.action_counts[action] = self.action_counts.get(action, 0) + 1
        self.emit(
            {
                "type": "action",
                "action": action,
                "run_id": self.run_id,
                "data": {key: value for key, value in data.items() if value is not None},
            }
        )

    def emit_priority_blogger_action(
        self,
        action: str,
        *,
        action_state: str,
        **data: Any,
    ) -> None:
        action_key = str(action or "").strip().lower()
        if action_key not in {"like", "collect"}:
            raise ValueError(f"不支持的白名单互动动作: {action}")
        state = str(action_state or "failed").strip() or "failed"
        self.emit_action(
            f"priority_blogger_{action_key}",
            action_state=state,
            **data,
        )
        if state in {"activated", "already_active"}:
            outcome = "satisfied"
        elif state.startswith("skipped"):
            outcome = "skipped"
        else:
            outcome = "failed"
        self.emit_action(
            f"priority_blogger_{action_key}_{outcome}",
            action_state=state,
            **data,
        )

    def finish_run(
        self,
        *,
        success: bool,
        error: str | None = None,
        traceback_text: str | None = None,
        extra: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        if self._finished:
            with self.summary_file_path.open("r", encoding="utf-8") as handle:
                return json.load(handle)

        finished_at = _now_iso()
        duration_seconds = round(time.perf_counter() - self._run_started_perf, 3)
        status_counts: Dict[str, int] = {}
        for step in self.steps:
            step_status = step["status"]
            status_counts[step_status] = status_counts.get(step_status, 0) + 1

        summary = {
            "run_id": self.run_id,
            "success": success,
            "error": error,
            "traceback": traceback_text,
            "started_at": self.run_started_at,
            "finished_at": finished_at,
            "duration_seconds": duration_seconds,
            "config": self.config.to_record(),
            "log_file_path": str(self.log_file_path),
            "summary_file_path": str(self.summary_file_path),
            "steps": self.steps,
            "step_status_counts": status_counts,
            "action_counts": self.action_counts,
        }
        if extra:
            summary.update(extra)

        with self.summary_file_path.open("w", encoding="utf-8") as handle:
            json.dump(summary, handle, ensure_ascii=False, indent=2)

        self.emit(
            {
                "type": "run_finished",
                "run_id": self.run_id,
                "success": success,
                "error": error,
                "finished_at": finished_at,
                "duration_seconds": duration_seconds,
                "step_status_counts": status_counts,
                "action_counts": self.action_counts,
                "summary_file_path": str(self.summary_file_path),
            }
        )
        self._finished = True
        return summary


def _clear_transient_overlays(d, *, passes: int = 2, pause_seconds: float = 0.4):
    """
    收起顶部通知横幅等瞬时遮挡，避免挡住搜索/互动按钮。
    """
    width, height = d.window_size()

    for _ in range(max(1, int(passes or 1))):
        try:
            d.shell("cmd statusbar collapse")
        except Exception:
            pass
        time.sleep(max(0.05, float(pause_seconds)))
        d.swipe(width // 2, int(height * 0.18), width // 2, int(height * 0.04), 0.08)
        time.sleep(max(0.05, float(pause_seconds)))


def _node_text(node) -> str:
    return f"{node.attrib.get('text', '')} {node.attrib.get('content-desc', '')}".strip()


def _find_clickable_bounds(
    d,
    keywords: Sequence[str],
    *,
    clickable_only: bool = False,
    min_y: int = 0,
    max_y: int | None = None,
) -> List[Tuple[int, int, int, int]]:
    """按页面位置筛选包含关键词的节点，返回排序后的 bounds 列表。"""
    xml_text = d.dump_hierarchy()
    matches: List[Tuple[int, int, Tuple[int, int, int, int]]] = []

    for node in iter_nodes(xml_text):
        if clickable_only and node.attrib.get("clickable") != "true":
            continue

        haystack = _node_text(node)
        if not haystack:
            continue
        if not any(keyword in haystack for keyword in keywords):
            continue

        bounds_raw = node.attrib.get("bounds")
        if not bounds_raw:
            continue
        bounds = parse_bounds(bounds_raw)
        x1, y1, x2, y2 = bounds
        if y1 < min_y:
            continue
        if max_y is not None and y2 > max_y:
            continue

        matches.append((y1, x1, bounds))

    return [bounds for _, _, bounds in sorted(matches)]


def _click_keywords(
    d,
    keywords: Sequence[str],
    *,
    clickable_only: bool = False,
    min_y: int = 0,
    max_y: int | None = None,
) -> bool:
    bounds_list = _find_clickable_bounds(
        d,
        keywords,
        clickable_only=clickable_only,
        min_y=min_y,
        max_y=max_y,
    )
    if not bounds_list:
        return False

    x1, y1, x2, y2 = bounds_list[0]
    d.click((x1 + x2) // 2, (y1 + y2) // 2)
    return True


def _click_top_right_keyword(d, keyword: str, *, max_y_ratio: float = 0.14) -> bool:
    _, height = d.window_size()
    xml_text = d.dump_hierarchy()
    candidates: List[Tuple[int, int, int, int, int]] = []

    for node in iter_nodes(xml_text):
        haystack = _node_text(node)
        if keyword not in haystack:
            continue

        bounds_raw = node.attrib.get("bounds")
        if not bounds_raw:
            continue
        bounds = parse_bounds(bounds_raw)
        x1, y1, x2, y2 = bounds
        if y2 > int(height * max_y_ratio):
            continue
        if keyword == "搜索" and haystack.strip() not in {"搜索", "搜索按钮"}:
            continue
        candidates.append((-(x1 + x2), y1, x1, x2, y2))

    if not candidates:
        return False

    _, y1, x1, x2, y2 = sorted(candidates)[0]
    d.click((x1 + x2) // 2, (y1 + y2) // 2)
    return True


def _tap_exact_keyword_candidate(d, keyword: str, *, min_y: int = 0, max_y: int | None = None) -> bool:
    """
    优先点搜索历史/猜你想搜里和关键词完全一致的条目。
    """
    xml_text = d.dump_hierarchy()
    matches: List[Tuple[int, int, Tuple[int, int, int, int]]] = []

    for node in iter_nodes(xml_text):
        if node.attrib.get("clickable") != "true":
            continue

        values = [
            node.attrib.get("text", "").strip(),
            node.attrib.get("content-desc", "").strip(),
        ]
        if keyword not in values:
            continue

        bounds_raw = node.attrib.get("bounds")
        if not bounds_raw:
            continue
        bounds = parse_bounds(bounds_raw)
        x1, y1, x2, y2 = bounds
        if y1 < min_y:
            continue
        if max_y is not None and y2 > max_y:
            continue
        matches.append((y1, x1, bounds))

    if not matches:
        return False

    _, _, bounds = sorted(matches)[0]
    x1, y1, x2, y2 = bounds
    d.click((x1 + x2) // 2, (y1 + y2) // 2)
    return True


def _set_first_edit_text(d, text: str) -> bool:
    expected_text = str(text or "").strip()
    expected_normalized = _normalize_search_query_text(expected_text)
    if not expected_normalized:
        return False

    def _read_current_value() -> str:
        try:
            inputs = d(className="android.widget.EditText")
            if len(inputs) <= 0:
                return ""
            info = getattr(inputs[0], "info", {}) or {}
            for key in ("text", "contentDescription", "content-desc"):
                value = str(info.get(key) or "").strip()
                if value:
                    return _extract_search_input_user_text(value)
        except Exception:
            pass

        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            return ""
        for node in iter_nodes(xml_text):
            if node.attrib.get("class") != "android.widget.EditText":
                continue
            for key in ("text", "content-desc"):
                value = str(node.attrib.get(key) or "").strip()
                if value:
                    return _extract_search_input_user_text(value)
            return ""
        return ""

    try:
        for _ in range(3):
            inputs = d(className="android.widget.EditText")
            if len(inputs) <= 0:
                return False
            target = inputs[0]
            target.click()
            time.sleep(0.12)
            try:
                target.clear_text()
            except Exception:
                pass
            try:
                target.set_text(expected_text)
            except Exception:
                try:
                    d.send_keys(expected_text, clear=True)
                except Exception:
                    return False
            time.sleep(0.12)
            current_normalized = _normalize_search_query_text(_read_current_value())
            if current_normalized == expected_normalized:
                return True
            try:
                target.clear_text()
            except Exception:
                pass
        return False
    except Exception:
        return False


def _wait_for_any_text(d, texts: Iterable[str], timeout: float = 6) -> bool:
    texts = list(texts)
    return wait_until(lambda: any(token in d.dump_hierarchy() for token in texts), timeout=timeout)


def _detail_video_signal_score(xml_text: str, *, width: int | None = None, height: int | None = None) -> int:
    lowered_xml = str(xml_text or "").lower()
    direct_video_markers = [
        "textureview",
        "surfaceview",
        "videoview",
        "ijk",
        "exoplayer",
        "videoplayer",
        "player_view",
        "playercontroller",
        "note_video",
        "feed_video",
        "video_like",
        "video_comment",
        "video_share",
        "video_play",
        "video_progress",
        "video_seek",
    ]
    if any(marker in lowered_xml for marker in direct_video_markers):
        return 6

    score = 0
    side_action_hits = 0
    duration_pattern = re.compile(r"(?:^|\\D)(?:\\d{1,2}:)?\\d{1,2}:\\d{2}(?:\\D|$)")
    for node in iter_nodes(xml_text):
        attrs = " ".join(
            [
                str(node.attrib.get("class", "") or ""),
                str(node.attrib.get("resource-id", "") or ""),
                str(node.attrib.get("content-desc", "") or ""),
                str(node.attrib.get("text", "") or ""),
            ]
        ).lower()
        class_name = str(node.attrib.get("class", "") or "").lower()
        resource_id = str(node.attrib.get("resource-id", "") or "").lower()
        label = (
            str(node.attrib.get("content-desc", "") or "").strip()
            or str(node.attrib.get("text", "") or "").strip()
        )
        if "seekbar" in class_name or "seekbar" in resource_id:
            score += 3
        if "progressbar" in class_name and any(token in attrs for token in ["播放", "暂停", "视频", "重播", "进度", "倍速"]):
            score += 2
        if any(token in attrs for token in ["播放", "暂停", "重播", "倍速", "全屏", "静音", "弹幕", "进度", "拖动"]):
            score += 1
        if any(token in attrs for token in ["video", "player", "playback"]):
            score += 1
        if label and duration_pattern.search(label):
            score += 1

        bounds_raw = node.attrib.get("bounds")
        if label and bounds_raw and width and height:
            x1, y1, x2, y2 = parse_bounds(bounds_raw)
            if (
                x1 >= int(width * 0.72)
                and y1 >= int(height * 0.18)
                and y2 <= int(height * 0.92)
                and any(label.startswith(prefix) for prefix in ["点赞", "已点赞", "赞", "评论", "分享", "转发"])
            ):
                side_action_hits += 1

        if score >= 4:
            return score

    if side_action_hits >= 2:
        score += 2
    return score


def _has_note_detail_markers(xml_text: str) -> bool:
    detail_markers = (
        "说点什么",
        "留下你的评论",
        "评论",
        "点赞",
        "收藏",
        "相关推荐",
    )
    return any(marker in str(xml_text or "") for marker in detail_markers)


def _is_live_room_context(
    d,
    *,
    xml_text: str | None = None,
    current_activity: str | None = None,
) -> bool:
    if current_activity is None:
        current = d.app_current() or {}
        current_activity = str(current.get("activity") or "").strip()
    lowered_activity = str(current_activity or "").strip().lower()
    if lowered_activity and "globalsearchactivity" not in lowered_activity:
        live_activity_tokens = (
            "live",
            "room",
            "player",
            "stream",
        )
        if any(token in lowered_activity for token in live_activity_tokens):
            return True

    if xml_text is None:
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            return False

    if _is_home_feed_page(d, xml_text=xml_text):
        return False

    strong_markers = (
        "进入直播间",
        "点击进入直播",
        "直播回放",
        "预约直播",
        "主播正在直播",
        "直播购物袋",
        "直播商品",
        "直播礼物",
        "直播福袋",
        "本场直播",
    )
    if any(marker in xml_text for marker in strong_markers):
        return True

    live_hits = 0
    for entry in extract_text_entries(xml_text):
        value = str(entry.get("value") or "").strip()
        if _contains_live_card_marker(value):
            live_hits += 1
            if live_hits >= 2:
                return True
    return False


def _search_result_destination_matches_snapshot(d) -> bool:
    try:
        current = d.app_current() or {}
        current_activity = str(current.get("activity") or "").strip()
        xml_text = d.dump_hierarchy()
    except Exception:
        return False
    return bool(
        _is_note_detail_context(
            d,
            xml_text=xml_text,
            current_activity=current_activity,
        )
        or _is_any_profile_page(
            d,
            xml_text=xml_text,
            current_activity=current_activity,
        )
        or _is_author_homepage(
            d,
            xml_text=xml_text,
            current_activity=current_activity,
        )
        or _is_live_room_context(
            d,
            xml_text=xml_text,
            current_activity=current_activity,
        )
    )


def _wait_for_search_result_destination(d, timeout: float = 8.0) -> bool:
    deadline = time.time() + max(0.2, float(timeout))
    while time.time() < deadline:
        if _search_result_destination_matches_snapshot(d):
            return True
        time.sleep(0.12)
    return _search_result_destination_matches_snapshot(d)


def _is_noise_text(value: str) -> bool:
    text = str(value or "").strip()
    if not text:
        return True

    if re.fullmatch(r"\d{2}-\d{2}", text):
        return True
    if re.fullmatch(r"\d+(?:\.\d+)?(?:万|w|W)?", text):
        return True
    if text in {"全部", "综合", "用户", "商品", "笔记", "视频", "关注", "搜索", "评论", "点赞", "收藏"}:
        return True
    return False


VIDEO_CARD_DURATION_PATTERN = re.compile(r"^(?:\d{1,2}:)?\d{1,2}:\d{2}$")


def _is_non_note_content_type(content_type: str | None) -> bool:
    return str(content_type or "").strip().lower() in {"video", "live"}


def _content_type_skip_reason(content_type: str | None, action: str) -> str:
    kind = str(content_type or "").strip().lower()
    label_map = {
        "video": "视频内容",
        "live": "直播内容",
    }
    action_map = {
        "flip_images": "翻图",
        "like_note": "点赞",
        "collect_note": "收藏",
        "comment_note": "评论",
    }
    label = label_map.get(kind, "非图文内容")
    action_label = action_map.get(action, action)
    return f"{label}跳过{action_label}"


def _contains_video_card_marker(value: str) -> bool:
    text = str(value or "").strip()
    if not text:
        return False
    compact = re.sub(r"\s+", "", text)
    return compact == "视频" or bool(VIDEO_CARD_DURATION_PATTERN.fullmatch(compact))


def _contains_live_card_marker(value: str) -> bool:
    text = str(value or "").strip()
    if not text:
        return False

    compact = re.sub(r"\s+", "", text)
    if compact in {"直播", "直播间", "直播中"}:
        return True

    strong_markers = (
        "进入直播间",
        "点击进入直播",
        "看直播",
        "看ta直播",
        "直播回放",
        "预约直播",
        "本场直播",
        "主播正在直播",
        "直播购物袋",
        "直播商品",
        "直播礼物",
        "直播福袋",
    )
    compact_lower = compact.lower()
    return any(marker in compact_lower for marker in strong_markers)


def _infer_card_content_type_hint(
    values: Sequence[str],
    *,
    node_hint_text: str = "",
) -> str:
    live_hits = 0
    video_hits = 0
    for value in list(values) + ([node_hint_text] if node_hint_text else []):
        if _contains_live_card_marker(value):
            live_hits += 1
            continue
        if _contains_video_card_marker(value):
            video_hits += 1
            continue

        compact = re.sub(r"\s+", "", str(value or "").strip())
        if compact.startswith("视频,") or compact.startswith("视频，") or compact.startswith("视频:"):
            video_hits += 1

    if live_hits > 0:
        return "live"
    if video_hits > 0:
        return "video"
    return ""


def _entry_inside_bounds(entry_bounds: Tuple[int, int, int, int], card_bounds: Tuple[int, int, int, int]) -> bool:
    center_x, center_y = bounds_center(entry_bounds)
    x1, y1, x2, y2 = card_bounds
    return x1 <= center_x <= x2 and y1 <= center_y <= y2


def _extract_search_card_metadata(
    entries: Sequence[Dict[str, Any]],
    card_bounds: Tuple[int, int, int, int],
    *,
    node_hint_text: str = "",
) -> SearchResultCard:
    x1, y1, x2, y2 = card_bounds
    card_height = y2 - y1
    contained_entries = [
        entry for entry in entries
        if _entry_inside_bounds(entry["bounds"], card_bounds)
    ]

    author_candidates: List[Tuple[int, int, int, str]] = []
    title_candidates: List[Tuple[int, int, int, str, Tuple[int, int, int, int]]] = []
    content_type_hint = _infer_card_content_type_hint(
        [str(entry.get("value") or "").strip() for entry in contained_entries],
        node_hint_text=node_hint_text,
    )

    for entry in contained_entries:
        value = entry["value"].strip()
        if not value:
            continue

        ex1, ey1, ex2, ey2 = entry["bounds"]
        if (
            content_type_hint not in {"video", "live"}
            and ey2 <= y1 + int(card_height * 0.58)
            and _contains_video_card_marker(value)
        ):
            content_type_hint = "video"
        if _is_noise_text(value):
            continue

        if ey1 >= y1 + int(card_height * 0.70) and ey2 <= y2 - int(card_height * 0.02) and len(value) <= 24:
            clickable_rank = 0 if entry.get("clickable") else 1
            author_candidates.append((clickable_rank, ey1, ex1, value))

        if ey1 >= y1 + int(card_height * 0.30) and ey2 <= y2 - int(card_height * 0.08) and len(value) >= 8:
            title_candidates.append((-len(value), ey1, ex1, value[:120], (ex1, ey1, ex2, ey2)))

    author = sorted(author_candidates)[0][3] if author_candidates else ""
    best_title = sorted(title_candidates)[0] if title_candidates else None
    title = best_title[3] if best_title else ""
    title_bounds = best_title[4] if best_title else None

    return SearchResultCard(
        bounds=card_bounds,
        title=title,
        author=author,
        title_bounds=title_bounds,
        content_type_hint=content_type_hint,
    )


def _is_profile_like_search_card(
    entries: Sequence[Dict[str, Any]],
    card_bounds: Tuple[int, int, int, int],
    *,
    search_keyword: str | None = None,
) -> bool:
    contained_values = [
        str(entry.get("value") or "").strip()
        for entry in entries
        if _entry_inside_bounds(entry["bounds"], card_bounds)
    ]
    contained_values = [value for value in contained_values if value]
    if not contained_values:
        return False

    joined_text = " ".join(contained_values)
    normalized_joined = _normalize_identity_text(joined_text)
    normalized_keyword = _normalize_identity_text(search_keyword or "")

    profile_score = 0
    profile_markers = (
        "粉丝",
        "关注",
        "小红书号",
        "房地产开发商",
        "编辑资料",
        "编辑主页",
        "设置背景",
        "浏览记录",
        "创作灵感",
        "获赞与收藏",
    )
    for marker in profile_markers:
        if marker in joined_text:
            profile_score += 1

    if re.search(r"笔记[·•]\\s*\\d+", joined_text):
        profile_score += 1
    if re.search(r"粉丝[·•]\\s*\\d+", joined_text):
        profile_score += 1

    if normalized_keyword and normalized_keyword in normalized_joined and any(
        marker in joined_text for marker in ("粉丝", "关注", "小红书号", "房地产开发商")
    ):
        profile_score += 1

    return profile_score >= 2


def _open_search_input_from_results(
    d,
    *,
    allow_back_recovery: bool = True,
    deadline_timestamp: float | None = None,
) -> bool:
    if _deadline_expired(deadline_timestamp):
        return False
    width, height = d.window_size()
    entries = extract_text_entries(d.dump_hierarchy())
    candidates: List[Tuple[int, int, int, int, int]] = []

    for entry in entries:
        value = entry["value"].strip()
        x1, y1, x2, y2 = entry["bounds"]
        if not value or not entry.get("clickable"):
            continue
        if value in {"返回", "搜索", "全部删除"}:
            continue
        if y2 > int(height * 0.16):
            continue
        if x1 < int(width * 0.08) or x2 > int(width * 0.88):
            continue
        if (x2 - x1) < int(width * 0.24):
            continue
        candidates.append((y1, x1, x1, y1, x2 - x1))

    for _, _, x1, y1, node_width in sorted(candidates)[:3]:
        if _deadline_expired(deadline_timestamp):
            return False
        click_x = x1 + node_width // 2
        click_y = y1 + int(height * 0.025)
        d.click(click_x, click_y)
        def _reached_search_input_or_recoverable_context() -> bool:
            if _is_search_input_page(d):
                return True
            if not allow_back_recovery:
                return False
            return (
                _is_any_profile_page(d)
                or _is_author_homepage(d)
                or _is_note_detail_context(d)
            )

        if wait_until(
            _reached_search_input_or_recoverable_context,
            timeout=_remaining_deadline_timeout(deadline_timestamp, 2.2),
        ):
            if _is_search_input_page(d):
                return True
            if not allow_back_recovery:
                return False
            try:
                d.press("back")
            except Exception:
                pass
            time.sleep(0.8)
            handle_system_dialogs(d, timeout=0.8)
            _clear_transient_overlays(d)

    for click_x, click_y in (
        (int(width * 0.45), int(height * 0.042)),
        (int(width * 0.36), int(height * 0.050)),
    ):
        if _deadline_expired(deadline_timestamp):
            return False
        d.click(click_x, click_y)
        if wait_until(
            lambda: _is_search_input_page(d),
            timeout=_remaining_deadline_timeout(deadline_timestamp, 1.2),
        ):
            return True
    return False


def _is_profile_context_xml(xml_text: str) -> bool:
    profile_markers = [
        "编辑资料",
        "编辑主页",
        "设置背景",
        "获赞与收藏",
        "全部笔记",
        "本地草稿",
        "点击这里，填写简介",
        "小红书号",
        "浏览记录",
        "创作灵感",
    ]
    return any(marker in xml_text for marker in profile_markers)


def _has_main_tab_bar(xml_text: str) -> bool:
    return all(marker in xml_text for marker in ["首页", "市集", "消息", "我"])


def _is_home_feed_xml(xml_text: str) -> bool:
    if _is_profile_context_xml(xml_text):
        return False

    top_tab_hits = sum(marker in xml_text for marker in ["关注", "发现", "同城"])
    channel_hits = sum(
        marker in xml_text
        for marker in ["推荐", "视频", "直播", "穿搭", "美甲", "美食", "旅行", "娱乐", "职场"]
    )
    return top_tab_hits >= 2 and channel_hits >= 1

def _is_home_feed_page(d, xml_text: str | None = None) -> bool:
    if xml_text is None:
        xml_text = d.dump_hierarchy()
    return _is_home_feed_xml(xml_text)


def _return_to_home_for_search_recovery(
    d,
    *,
    max_steps: int = 6,
    deadline_timestamp: float | None = None,
) -> bool:
    if _deadline_expired(deadline_timestamp):
        return False
    handle_system_dialogs(
        d,
        timeout=_remaining_deadline_timeout(deadline_timestamp, 3.0),
    )
    if _is_home_feed_page(d):
        return True

    for _ in range(max_steps):
        if _deadline_expired(deadline_timestamp):
            return False
        if _is_home_feed_page(d):
            return True

        if d(text="首页").exists:
            d(text="首页").click()
            time.sleep(1.0)
            handle_system_dialogs(d, timeout=2)
            if _is_home_feed_page(d):
                return True

        if d(description="首页").exists:
            d(description="首页").click()
            time.sleep(1.0)
            handle_system_dialogs(d, timeout=2)
            if _is_home_feed_page(d):
                return True

        try:
            d.press("back")
        except Exception:
            pass
        time.sleep(1.0)
        handle_system_dialogs(d, timeout=2)

    return _is_home_feed_page(d)


def _restore_xhs_from_external_context(
    d,
    keyword: str = "",
    *,
    allow_home_recovery: bool = True,
    deadline_timestamp: float | None = None,
) -> Dict[str, Any] | bool:
    if _deadline_expired(deadline_timestamp):
        return False
    current = d.app_current() or {}
    current_package = str(current.get("package") or "").strip()
    if not current_package or current_package == "com.xingin.xhs":
        return False

    start_xiaohongshu(d, force_restart=False)
    ensure_hierarchy_ready(d, expected_package="com.xingin.xhs")
    handle_system_dialogs(d, timeout=3)
    _clear_transient_overlays(d)

    if _is_search_results_page(d):
        _switch_to_note_tab(d)
        return {
            "recovery_method": "restore_xhs_from_external_results",
            "from_package": current_package,
        }

    if _is_global_search_activity_context(d):
        _switch_to_note_tab(d)
        return {
            "recovery_method": "restore_xhs_from_external_search_activity",
            "from_package": current_package,
        }

    keyword_text = str(keyword or "").strip()
    if keyword_text and _submit_search(
        d,
        keyword_text,
        allow_home_recovery=allow_home_recovery,
        deadline_timestamp=deadline_timestamp,
    ):
        _switch_to_note_tab(d)
        return {
            "recovery_method": "restore_xhs_from_external_resubmit",
            "from_package": current_package,
        }

    return False


def _is_search_camera_or_album_context(d) -> bool:
    current = d.app_current() or {}
    package = str(current.get("package") or "").strip().lower()
    activity = str(current.get("activity") or "").strip().lower()
    external_media_tokens = ("camera", "gallery", "photos", "documentsui", "mediastore")
    xhs_media_tokens = ("camera", "album", "gallery", "photo", "image", "picker", "capture")

    if package and package != "com.xingin.xhs":
        return any(token in package or token in activity for token in external_media_tokens)
    if any(token in activity for token in xhs_media_tokens):
        return True

    try:
        xml_text = d.dump_hierarchy()
    except Exception:
        return False
    if _is_search_input_page(d, xml_text=xml_text):
        return False
    media_markers = ("相册", "最近项目", "选择照片", "拍摄", "拍照")
    return sum(marker in xml_text for marker in media_markers) >= 2


def _back_out_of_search_camera_or_album(d) -> bool:
    if not _is_search_camera_or_album_context(d):
        return False
    try:
        d.press("back")
    except Exception:
        pass
    time.sleep(0.8)
    handle_system_dialogs(d, timeout=0.8)
    _clear_transient_overlays(d)
    return True


def _safe_edit_text_count(d) -> int:
    try:
        return len(d(className="android.widget.EditText"))
    except Exception:
        return 0


def _is_profile_search_input_page(
    d,
    xml_text: str | None = None,
    edit_text_count: int | None = None,
) -> bool:
    try:
        if xml_text is None:
            xml_text = d.dump_hierarchy()
    except Exception:
        return False
    if edit_text_count is None:
        edit_text_count = _safe_edit_text_count(d)
    has_search_input = edit_text_count > 0 and "取消" in xml_text
    if not has_search_input:
        return False
    if _is_profile_context_xml(xml_text):
        return True
    return _has_main_tab_bar(xml_text) and not _is_home_feed_page(d, xml_text=xml_text)


def _has_search_results_tab_markers_xml(xml_text: str) -> bool:
    text = str(xml_text or "")
    input_page_markers = (
        "历史记录",
        "猜你想搜",
        "暂无搜索词",
        "拍照搜索",
        "搜索发现",
        "大家都在搜",
    )
    if any(marker in text for marker in input_page_markers):
        return False
    return (
        ("笔记" in text and any(marker in text for marker in ("综合", "全部", "用户", "最新", "视频")))
        or ("全部" in text and "用户" in text)
        or ("最新" in text and "筛选" in text)
    )


def _has_focused_top_search_edit_text(d, xml_text: str) -> bool:
    try:
        _, height = d.window_size()
        nodes = iter_nodes(xml_text)
    except Exception:
        return False
    for node in nodes:
        if node.attrib.get("class") != "android.widget.EditText":
            continue
        if node.attrib.get("focused") != "true" or node.attrib.get("visible-to-user") == "false":
            continue
        bounds_raw = node.attrib.get("bounds")
        if not bounds_raw:
            return True
        try:
            _, y1, _, y2 = parse_bounds(bounds_raw)
        except Exception:
            return True
        if y1 <= int(height * 0.18) and y2 <= int(height * 0.24):
            return True
    return False

def _is_search_input_page(
    d,
    xml_text: str | None = None,
    edit_text_count: int | None = None,
    current_activity: str | None = None,
) -> bool:
    try:
        if xml_text is None:
            xml_text = d.dump_hierarchy()
    except Exception:
        return False
    if edit_text_count is None:
        edit_text_count = _safe_edit_text_count(d)
    if _is_profile_search_input_page(d, xml_text=xml_text, edit_text_count=edit_text_count):
        return False

    if edit_text_count > 0 and "取消" in xml_text and not _has_main_tab_bar(xml_text):
        return True

    if current_activity is None:
        current = d.app_current() or {}
        current_activity = str(current.get("activity") or "").strip()
    if "GlobalSearchActivity" in current_activity and edit_text_count > 0:
        if _has_focused_top_search_edit_text(d, xml_text):
            return True
        suggestion_markers = (
            "全部删除",
            "历史记录",
            "猜你想搜",
            "暂无搜索词",
            "拍照搜索",
            "搜索发现",
            "大家都在搜",
            "清除",
        )
        if any(marker in xml_text for marker in suggestion_markers):
            return True
        if _has_search_results_tab_markers_xml(xml_text):
            return False
        if "返回" in xml_text and "搜索" in xml_text and not _has_main_tab_bar(xml_text):
            return True

    return "拍照搜索" in xml_text and "返回" in xml_text and "搜索" in xml_text


def _is_global_search_activity_context(
    d,
    xml_text: str | None = None,
    current_activity: str | None = None,
) -> bool:
    if current_activity is None:
        current = d.app_current() or {}
        current_activity = str(current.get("activity") or "").strip()
    if "GlobalSearchActivity" not in current_activity:
        return False

    if xml_text is None:
        xml_text = d.dump_hierarchy()

    if _is_network_error_page_xml(xml_text):
        return False

    edit_text_count = _safe_edit_text_count(d)
    if _is_search_input_page(d, xml_text=xml_text, edit_text_count=edit_text_count):
        return False
    if _is_profile_search_input_page(d, xml_text=xml_text, edit_text_count=edit_text_count):
        return False

    detail_only_markers = (
        "说点什么",
        "留下你的评论",
        "相关推荐",
    )
    if any(marker in xml_text for marker in detail_only_markers):
        return False

    return True


def _is_network_error_page_xml(xml_text: str) -> bool:
    network_markers = (
        "网络好像断了",
        "请检查手机是否联网",
        "当前网络不可用",
        "网络异常",
        "网络不给力",
    )
    reload_markers = ("重新加载", "点击重试", "重试")
    return any(marker in xml_text for marker in network_markers) and any(
        marker in xml_text for marker in reload_markers
    )


def _recover_network_error_page(d) -> bool:
    try:
        xml_text = d.dump_hierarchy()
    except Exception:
        return False
    if not _is_network_error_page_xml(xml_text):
        return False
    if d(text="重新加载").exists:
        d(text="重新加载").click()
    elif click_first_existing_text(d, ["重新加载", "点击重试", "重试"], timeout=1):
        pass
    else:
        return False
    time.sleep(2.0)
    handle_system_dialogs(d, timeout=0.8)
    try:
        return not _is_network_error_page_xml(d.dump_hierarchy())
    except Exception:
        return False


def _is_search_results_page(
    d,
    xml_text: str | None = None,
    current_activity: str | None = None,
    edit_text_count: int | None = None,
) -> bool:
    if current_activity is None:
        current = d.app_current() or {}
        current_activity = str(current.get("activity") or "").strip()
    if xml_text is None:
        xml_text = d.dump_hierarchy()
    if _is_network_error_page_xml(xml_text):
        return False
    if edit_text_count is None:
        edit_text_count = _safe_edit_text_count(d)
    if _is_search_input_page(d, xml_text=xml_text, edit_text_count=edit_text_count):
        return False
    if _is_profile_search_input_page(d, xml_text=xml_text, edit_text_count=edit_text_count):
        return False
    if _is_global_search_activity_context(d, xml_text, current_activity=current_activity):
        return True
    if "历史记录" in xml_text:
        return False
    note_detail_markers = [
        "说点什么",
        "留下你的评论",
        "评论",
        "点赞",
        "收藏",
        "相关推荐",
    ]
    if any(marker in xml_text for marker in note_detail_markers):
        return False

    profile_markers = [
        "编辑资料",
        "编辑主页",
        "获赞与收藏",
        "全部笔记",
        "本地草稿",
        "点击这里，填写简介",
        "小红书号",
        "设置",
    ]
    if any(marker in xml_text for marker in profile_markers):
        return False

    if "GlobalSearchActivity" in current_activity and not _is_search_input_page(
        d,
        xml_text=xml_text,
        edit_text_count=edit_text_count,
    ):
        return True

    result_markers = [
        ("全部" in xml_text and "用户" in xml_text),
        ("综合" in xml_text and "用户" in xml_text),
        ("搜索" in xml_text and "笔记" in xml_text and "用户" in xml_text),
        ("全部" in xml_text and "笔记" in xml_text),
        ("全部" in xml_text and "最新" in xml_text),
        ("笔记" in xml_text and "最新" in xml_text),
        ("GlobalSearchActivity" in current_activity and "笔记" in xml_text),
    ]
    return any(result_markers)


def _is_security_restriction_page(d) -> bool:
    try:
        xml_text = d.dump_hierarchy()
    except Exception:
        return False
    primary_markers = [
        "安全限制",
        "当前设备环境异常",
        "当前账号环境异常",
        "账号存在异常",
        "环境异常",
        "操作异常",
        "风险提示",
    ]
    if any(marker in xml_text for marker in primary_markers):
        return True
    return False


def _extract_search_results_header_keyword(d, xml_text: str | None = None) -> str:
    try:
        if xml_text is None:
            xml_text = d.dump_hierarchy()
        width, height = d.window_size()
    except Exception:
        return ""

    top_limit = int(height * 0.14)
    status_bar_bottom = max(72, int(height * 0.035))
    left_limit = int(width * 0.06)
    right_limit = int(width * 0.90)
    excluded_values = {
        "返回",
        "搜索",
        "取消",
        "清除",
        "全部删除",
        "全部",
        "用户",
        "商品",
        "图片",
        "笔记",
        "综合",
        "最新",
        "筛选",
        "问一问",
    }
    for node in iter_nodes(xml_text):
        if node.attrib.get("class") != "android.widget.EditText":
            continue
        value = _node_text(node).strip()
        bounds_raw = node.attrib.get("bounds")
        if not value or not bounds_raw:
            continue
        try:
            x1, y1, x2, y2 = parse_bounds(bounds_raw)
        except Exception:
            continue
        if (
            y1 <= top_limit
            and y2 <= int(height * 0.17)
            and x1 >= left_limit
            and x2 <= right_limit
        ):
            return value
    candidates: List[Tuple[int, int, int, int, str]] = []
    for entry in extract_text_entries(xml_text):
        value = str(entry.get("value") or "").strip()
        if not value or value in excluded_values:
            continue
        if (
            re.fullmatch(r"\d{1,2}:\d{2}", value)
            or "手机信号" in value
            or "电池电量" in value
            or value.endswith("通知：")
        ):
            continue
        x1, y1, x2, y2 = entry.get("bounds") or (0, 0, 0, 0)
        if y2 <= status_bar_bottom:
            continue
        if y1 > top_limit or y2 > int(height * 0.17):
            continue
        if x1 < left_limit or x2 > right_limit:
            continue
        entry_height = max(0, y2 - y1)
        if entry_height < max(18, int(height * 0.012)):
            continue
        entry_class = str(entry.get("class") or entry.get("className") or "")
        class_rank = 0 if entry_class == "android.widget.EditText" else 1
        candidates.append((class_rank, y1, x1, -(x2 - x1), value))

    if not candidates:
        return ""
    return sorted(candidates)[0][4]


def _search_results_match_keyword(
    d,
    keyword: str,
    *,
    xml_text: str | None = None,
    current_activity: str | None = None,
    edit_text_count: int | None = None,
) -> bool:
    normalized_keyword = _normalize_search_query_text(keyword)
    if not normalized_keyword or not _is_search_results_page(
        d,
        xml_text=xml_text,
        current_activity=current_activity,
        edit_text_count=edit_text_count,
    ):
        return False

    if xml_text is None:
        xml_text = d.dump_hierarchy()
    header_keyword = _extract_search_results_header_keyword(d, xml_text=xml_text)
    normalized_header = _normalize_search_query_text(_extract_search_input_user_text(header_keyword) or header_keyword)
    return bool(normalized_header and normalized_header == normalized_keyword)


def _search_results_match_keyword_after_submit(
    d,
    keyword: str,
    *,
    xml_text: str | None = None,
    current_activity: str | None = None,
) -> bool:
    """Accept only focused post-submit pages with exact header and result tabs."""
    normalized_keyword = _normalize_search_query_text(keyword)
    if not normalized_keyword:
        return False
    if current_activity is None:
        try:
            current = d.app_current() or {}
        except Exception:
            return False
        current_activity = str(current.get("activity") or "").strip()
    if "GlobalSearchActivity" not in str(current_activity or ""):
        return False
    if xml_text is None:
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            return False
    if _is_network_error_page_xml(xml_text):
        return False
    if not _has_search_results_tab_markers_xml(xml_text):
        return False
    if not _has_focused_top_search_edit_text(d, xml_text):
        return False
    header_keyword = _extract_search_results_header_keyword(d, xml_text=xml_text)
    normalized_header = _normalize_search_query_text(
        _extract_search_input_user_text(header_keyword) or header_keyword
    )
    return bool(normalized_header and normalized_header == normalized_keyword)

def _detect_detail_content_type(d) -> str:
    current = d.app_current() or {}
    current_activity = str(current.get("activity") or "").strip()
    xml_text = d.dump_hierarchy()
    if _is_live_room_context(d, xml_text=xml_text, current_activity=current_activity):
        return "live"
    width, height = d.window_size()
    if _detail_video_signal_score(xml_text, width=width, height=height) >= 3:
        return "video"
    return "note"


def _extract_detail_author(d) -> str:
    xml_text = d.dump_hierarchy()
    entries = extract_text_entries(xml_text)
    width, _ = d.window_size()
    candidates: List[Tuple[int, int, int, str]] = []

    for entry in entries:
        value = entry["value"].strip()
        x1, y1, x2, y2 = entry["bounds"]
        if _is_noise_text(value):
            continue
        if not (60 <= y1 <= 260):
            continue
        if x1 > int(width * 0.72):
            continue
        if len(value) > 24:
            continue
        if any(token in value for token in ["返回", "关注", "说点什么", "评论", "收藏", "点赞", "分享"]):
            continue

        clickable_rank = 0 if entry.get("clickable") else 1
        candidates.append((clickable_rank, y1, x1, value))

    if not candidates:
        return ""

    return sorted(candidates)[0][3]


def _open_search_page(
    d,
    *,
    allow_home_recovery: bool = True,
    deadline_timestamp: float | None = None,
) -> bool:
    if _deadline_expired(deadline_timestamp):
        return False
    _, height = d.window_size()
    if not allow_home_recovery:
        current = d.app_current() or {}
        current_package = str(current.get("package") or "").strip()
        current_activity = str(current.get("activity") or "").strip()
        if current_package != "com.xingin.xhs" or "GlobalSearchActivity" not in current_activity:
            return False
        if _is_search_input_page(d):
            return True
        if _is_search_results_page(d):
            return _open_search_input_from_results(
                d,
                allow_back_recovery=False,
                deadline_timestamp=deadline_timestamp,
            )
        return False

    _restore_xhs_from_external_context(d, deadline_timestamp=deadline_timestamp)
    _back_out_of_search_camera_or_album(d)

    if _is_profile_search_input_page(d):
        if d(text="取消").exists:
            d(text="取消").click()
            time.sleep(0.8)
        else:
            try:
                d.press("back")
            except Exception:
                pass
            time.sleep(0.8)
        _clear_transient_overlays(d)

    if _is_search_input_page(d):
        return True

    if _is_search_results_page(d) and _open_search_input_from_results(
        d,
        deadline_timestamp=deadline_timestamp,
    ):
        if wait_until(
            lambda: _is_search_input_page(d),
            timeout=_remaining_deadline_timeout(deadline_timestamp, 1.6),
        ):
            return True

    _clear_transient_overlays(d)

    if _is_search_input_page(d):
        return True

    if _is_search_results_page(d) and _open_search_input_from_results(
        d,
        deadline_timestamp=deadline_timestamp,
    ):
        if wait_until(
            lambda: _is_search_input_page(d),
            timeout=_remaining_deadline_timeout(deadline_timestamp, 1.2),
        ):
            return True

    if not _is_home_feed_page(d):
        if d(text="首页").exists:
            d(text="首页").click()
            time.sleep(1.0)
        elif d(description="首页").exists:
            d(description="首页").click()
            time.sleep(1.0)
        else:
            try:
                d.press("back")
            except Exception:
                pass
            time.sleep(1.0)
        _clear_transient_overlays(d)

    if _is_home_feed_page(d):
        opened = False
        if d(description="搜索").exists:
            d(description="搜索").click()
            opened = True
        elif d(text="搜索").exists:
            d(text="搜索").click()
            opened = True
        elif click_first_matching_node(d, ["搜索"], clickable_only=True, max_y=int(height * 0.16)):
            opened = True
        elif _click_keywords(d, ["搜索"], min_y=0, max_y=int(height * 0.16)):
            opened = True
        if opened and wait_until(
            lambda: (
                _is_search_input_page(d)
                or _is_search_results_page(d)
                or _is_search_camera_or_album_context(d)
            ),
            timeout=_remaining_deadline_timeout(deadline_timestamp, 2.2),
        ):
            if _back_out_of_search_camera_or_album(d):
                return False
            if _is_search_input_page(d):
                return True
            if _is_search_results_page(d):
                return _open_search_input_from_results(
                    d,
                    allow_back_recovery=False,
                    deadline_timestamp=deadline_timestamp,
                )
        _clear_transient_overlays(d)

    if d(description="搜索").exists:
        d(description="搜索").click()
    elif d(text="搜索").exists:
        d(text="搜索").click()
    elif click_first_matching_node(d, ["搜索"], clickable_only=True, max_y=int(height * 0.22)):
        pass
    elif _click_keywords(d, ["搜索"], min_y=0, max_y=int(height * 0.22)):
        pass
    else:
        return False

    if wait_until(
        lambda: (
            _is_search_input_page(d)
            or _is_search_results_page(d)
            or _is_search_camera_or_album_context(d)
        ),
        timeout=_remaining_deadline_timeout(deadline_timestamp, 2.6),
    ):
        if _back_out_of_search_camera_or_album(d):
            return False
        if _is_search_input_page(d):
            return True
        if _is_search_results_page(d):
            return _open_search_input_from_results(
                d,
                allow_back_recovery=False,
                deadline_timestamp=deadline_timestamp,
            )

    _clear_transient_overlays(d)
    return False


def _deadline_expired(deadline_timestamp: float | None) -> bool:
    return deadline_timestamp is not None and time.time() >= float(deadline_timestamp)


def _remaining_deadline_timeout(
    deadline_timestamp: float | None,
    requested_timeout: float,
) -> float:
    timeout = max(0.0, float(requested_timeout or 0.0))
    if deadline_timestamp is None:
        return timeout
    return max(0.0, min(timeout, float(deadline_timestamp) - time.time()))

def _submit_search(
    d,
    keyword: str,
    *,
    allow_home_recovery: bool = True,
    allow_home_entry: bool | None = None,
    deadline_timestamp: float | None = None,
) -> bool:
    if allow_home_entry is None:
        allow_home_entry = allow_home_recovery
    last_submit_snapshot: Dict[str, Any] = {}

    def _current_submit_outcome() -> str:
        nonlocal last_submit_snapshot
        current = d.app_current() or {}
        current_activity = str(current.get("activity") or "").strip()
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            xml_text = ""
        edit_text_count = _safe_edit_text_count(d)
        if xml_text and _is_network_error_page_xml(xml_text):
            outcome = "network_error"
        elif _is_search_input_page(
            d,
            xml_text=xml_text,
            edit_text_count=edit_text_count,
            current_activity=current_activity,
        ) or _is_profile_search_input_page(
            d,
            xml_text=xml_text,
            edit_text_count=edit_text_count,
        ):
            outcome = "input"
        elif _is_any_profile_page(
            d,
            xml_text=xml_text,
            current_activity=current_activity,
        ):
            outcome = "profile"
        elif _is_search_results_page(
            d,
            xml_text=xml_text,
            current_activity=current_activity,
            edit_text_count=edit_text_count,
        ):
            outcome = "results"
        else:
            outcome = "other"
        last_submit_snapshot = {
            "current_activity": current_activity,
            "xml_text": xml_text,
            "edit_text_count": edit_text_count,
            "outcome": outcome,
        }
        return outcome

    def _wait_for_results(*, timeout: float = 0.9) -> str:
        handle_system_dialogs(
            d,
            timeout=_remaining_deadline_timeout(deadline_timestamp, 0.25),
        )
        deadline = time.time() + _remaining_deadline_timeout(deadline_timestamp, timeout)
        while time.time() < deadline:
            outcome = _current_submit_outcome()
            if outcome in {"results", "profile", "network_error"}:
                return outcome
            time.sleep(0.05)
        return _current_submit_outcome()

    def _current_results_match_keyword() -> bool:
        if last_submit_snapshot.get("xml_text"):
            return _search_results_match_keyword(
                d,
                keyword,
                xml_text=str(last_submit_snapshot.get("xml_text") or ""),
                current_activity=str(last_submit_snapshot.get("current_activity") or ""),
                edit_text_count=int(last_submit_snapshot.get("edit_text_count") or 0),
            )
        return _search_results_match_keyword(d, keyword)

    def _submit_once() -> bool:
        if _deadline_expired(deadline_timestamp):
            return False
        if not _open_search_page(
            d,
            allow_home_recovery=bool(allow_home_entry),
            deadline_timestamp=deadline_timestamp,
        ):
            return False

        if not _set_first_edit_text(d, keyword):
            return False

        # 固定成功路径：写入后先收起键盘，再提交。
        try:
            d.press("back")
        except Exception:
            pass
        time.sleep(0.06)
        for attempt in range(3):
            if _deadline_expired(deadline_timestamp):
                return False
            _click_top_right_keyword(d, "搜索")
            time.sleep(0.08)
            outcome = _wait_for_results(timeout=1.2 if attempt == 0 else 0.9)
            if outcome == "network_error":
                if _recover_network_error_page(d):
                    outcome = _wait_for_results(timeout=1.5)
                    if outcome != "results":
                        continue
                    if not _current_results_match_keyword():
                        if _open_search_input_from_results(d) and _set_first_edit_text(d, keyword):
                            continue
                        return False
                    return True
                continue
            if outcome == "results":
                if not _current_results_match_keyword():
                    if _open_search_input_from_results(d) and _set_first_edit_text(d, keyword):
                        continue
                    return False
                return True
            if outcome == "profile":
                # 目标主词只允许首次从首页进入；标题兜底更不允许回首页。
                # 提交后若误落个人页，直接把本次提交判失败，由上层诊断，
                # 不能绕过 no-repeat 规则重新打开首页搜索入口。
                if not allow_home_recovery:
                    return False
                try:
                    d.press("back")
                except Exception:
                    pass
                time.sleep(0.18)
                handle_system_dialogs(d, timeout=0.6)
                _clear_transient_overlays(d)
                if not _is_search_input_page(d):
                    if not _open_search_page(
                        d,
                        allow_home_recovery=True,
                        deadline_timestamp=deadline_timestamp,
                    ):
                        return False
                    if not _set_first_edit_text(d, keyword):
                        return False
                continue
            if outcome == "input":
                if _search_results_match_keyword_after_submit(
                    d,
                    keyword,
                    xml_text=str(last_submit_snapshot.get("xml_text") or ""),
                    current_activity=str(last_submit_snapshot.get("current_activity") or ""),
                ):
                    return True
                try:
                    d.press("enter")
                except Exception:
                    try:
                        d.shell("input keyevent KEYCODE_ENTER")
                    except Exception:
                        pass
                outcome = _wait_for_results(timeout=1.2)
                if outcome == "results" and _current_results_match_keyword():
                    return True
                try:
                    d.shell("input keyevent KEYCODE_SEARCH")
                except Exception:
                    pass
                outcome = _wait_for_results(timeout=1.2)
                if outcome == "results" and _current_results_match_keyword():
                    return True
        return False

    if _submit_once():
        return True

    if _recover_network_error_page(d) and _search_results_match_keyword(d, keyword):
        return True

    if allow_home_recovery and not _deadline_expired(deadline_timestamp) and _return_to_home_for_search_recovery(
        d,
        deadline_timestamp=deadline_timestamp,
    ):
        _clear_transient_overlays(d)
        return _submit_once()
    return False


def _is_global_note_search_results_context(d) -> bool:
    if _is_any_profile_page(d) or _is_author_homepage(d):
        return False
    return _is_search_results_page(d) or _is_global_search_activity_context(d)


def _switch_to_note_tab(d) -> bool:
    if not _is_global_note_search_results_context(d):
        return False

    if d(text="笔记").exists:
        d(text="笔记").click()
        time.sleep(0.22)
        return _is_global_note_search_results_context(d)

    height = d.window_size()[1]
    if click_first_matching_node(d, ["笔记"], clickable_only=True, max_y=int(height * 0.28)):
        time.sleep(0.22)
        return _is_global_note_search_results_context(d)

    if _click_keywords(d, ["笔记"], min_y=0, max_y=int(height * 0.28)):
        time.sleep(0.22)
        return _is_global_note_search_results_context(d)

    return False


def _ensure_search_results_note_tab_ready(
    d,
    keyword: str,
    *,
    allow_home_recovery: bool = True,
    allow_submit_recovery: bool = True,
    switch_note_tab: bool = True,
    deadline_timestamp: float | None = None,
) -> bool:
    if _deadline_expired(deadline_timestamp):
        return False
    def _submit_keyword() -> bool:
        kwargs: Dict[str, Any] = {}
        if not allow_home_recovery:
            kwargs["allow_home_recovery"] = False
        if deadline_timestamp is not None:
            kwargs["deadline_timestamp"] = deadline_timestamp
        return _submit_search(d, keyword_text, **kwargs)

    keyword_text = str(keyword or "").strip()
    max_attempts = 2 if keyword_text and allow_submit_recovery else 1

    for attempt in range(max_attempts):
        if _deadline_expired(deadline_timestamp):
            return False
        handle_system_dialogs(d, timeout=0.8)
        _clear_transient_overlays(d)

        # 成功版允许小红书在提交后继续保留顶部 EditText 焦点；
        # 只要页头与真实结果 Tab 都精确匹配，就直接复用，不能重复搜索。
        if keyword_text and _search_results_match_keyword_after_submit(d, keyword_text):
            return True

        if _is_global_note_search_results_context(d):
            if keyword_text and not _search_results_match_keyword(d, keyword_text):
                if attempt == 0 and allow_submit_recovery:
                    if not _submit_keyword():
                        return False
                    continue
                return False
            if switch_note_tab and _is_global_search_activity_context(d):
                _switch_to_note_tab(d)
            if _is_search_results_page(d) and not (_is_any_profile_page(d) or _is_author_homepage(d)):
                return True

        if not keyword_text:
            break

        if _is_any_profile_page(d) or _is_author_homepage(d) or _is_note_detail_context(d) or _is_live_room_context(d):
            return_kwargs: Dict[str, Any] = {"deadline_timestamp": deadline_timestamp}
            if not allow_home_recovery:
                return_kwargs["allow_home_recovery"] = False
            if not _return_to_search_results(d, keyword_text, **return_kwargs):
                return False
            continue

        if attempt == 0 and allow_submit_recovery:
            if not _submit_keyword():
                return False
            continue

    if keyword_text and _search_results_match_keyword_after_submit(d, keyword_text):
        return True
    return _is_search_results_page(d) and not (_is_any_profile_page(d) or _is_author_homepage(d))


def _switch_search_results_scope_to_all(d) -> bool:
    if not _is_search_results_page(d):
        return False

    _, height = d.window_size()
    top_limit = int(height * 0.22)
    if d(text="全部").exists:
        d(text="全部").click()
        time.sleep(0.32)
        return True
    if click_first_matching_node(d, ["全部"], clickable_only=True, max_y=top_limit):
        time.sleep(0.32)
        return True
    if _click_keywords(d, ["全部"], clickable_only=False, min_y=0, max_y=top_limit):
        time.sleep(0.32)
        return True
    if click_first_existing_text(d, ["全部"], timeout=1):
        time.sleep(0.32)
        return True
    return False


def _switch_search_results_sort_to_latest(d) -> bool:
    if not _is_search_results_page(d):
        return False

    _, height = d.window_size()
    top_limit = int(height * 0.30)
    latest_keywords = ["最新", "最新发布"]
    for keyword in latest_keywords:
        if d(text=keyword).exists:
            d(text=keyword).click()
            time.sleep(0.32)
            return True
    if click_first_matching_node(d, latest_keywords, clickable_only=True, max_y=top_limit):
        time.sleep(0.32)
        return True
    if _click_keywords(d, latest_keywords, clickable_only=False, min_y=0, max_y=top_limit):
        time.sleep(0.32)
        return True
    if click_first_existing_text(d, latest_keywords, timeout=1):
        time.sleep(0.32)
        return True
    return False


def _switch_search_results_to_all_latest(d, search_keyword: str) -> Dict[str, Any] | bool:
    keyword = str(search_keyword or "").strip()
    if keyword and not _is_search_results_page(d):
        if not _submit_search(d, keyword):
            return False
    _switch_to_note_tab(d)
    scope_clicked = _switch_search_results_scope_to_all(d)
    latest_clicked = _switch_search_results_sort_to_latest(d)
    if not scope_clicked and not latest_clicked:
        return False
    return {
        "search_keyword": keyword,
        "scope": "全部",
        "sort": "最新" if latest_clicked else "",
        "scope_clicked": scope_clicked,
        "latest_clicked": latest_clicked,
    }


def _dump_search_hierarchy(d) -> Tuple[str, bool]:
    return d.dump_hierarchy(), False


def _collect_note_cards(
    d,
    target_users: Sequence[str] | None = None,
    own_identities: Sequence[str] | None = None,
    search_keyword: str | None = None,
    target_note_title_keywords: Sequence[str] | None = None,
    target_note_specs: Sequence[Dict[str, Any]] | None = None,
    xml_text: str | None = None,
    entries: Sequence[Dict[str, Any]] | None = None,
) -> List[SearchResultCard]:
    if xml_text is None:
        xml_text, _ = _dump_search_hierarchy(d)
    if entries is None:
        entries = extract_text_entries(xml_text)
    width, height = d.window_size()
    top_limit = int(height * 0.18)
    bottom_limit = int(height * 0.92)
    cards: List[SearchResultCard] = []
    seen = set()
    skip_tokens = {
        "综合",
        "笔记",
        "视频",
        "用户",
        "筛选",
        "搜索",
        "取消",
        "关注",
        "店铺",
        "直播",
    }

    for node in iter_nodes(xml_text):
        if node.attrib.get("clickable") != "true":
            continue

        bounds_raw = node.attrib.get("bounds")
        if not bounds_raw:
            continue
        bounds = parse_bounds(bounds_raw)
        x1, y1, x2, y2 = bounds
        node_width = x2 - x1
        node_height = y2 - y1

        visible_height = min(y2, bottom_limit) - max(y1, top_limit)
        if y2 <= top_limit or y1 >= bottom_limit or visible_height < max(48, int(height * 0.035)):
            continue
        if node_width < int(width * 0.25) or node_height < int(height * 0.10):
            continue
        if node_width > int(width * 0.96) and node_height > int(height * 0.55):
            continue

        haystack = _node_text(node)
        if haystack and haystack.strip() in skip_tokens:
            continue

        dedupe_key = (x1 // 20, y1 // 20, x2 // 20, y2 // 20)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)
        card = _extract_search_card_metadata(entries, bounds, node_hint_text=haystack)
        if _is_profile_like_search_card(entries, bounds, search_keyword=search_keyword):
            continue
        if target_users:
            card.matched_target_user = _match_target_user(card.author, target_users, search_keyword=search_keyword)
        if _is_non_note_content_type(card.content_type_hint):
            matched_target_title = _match_target_note_title(card.title, target_note_title_keywords)
            matched_target_spec = _match_target_note_spec(
                author=card.author,
                title=card.title,
                specs=target_note_specs,
                search_keyword=search_keyword,
            )
            if not (matched_target_title or matched_target_spec):
                continue
        if card.author and _is_own_identity(card.author, own_identities):
            continue
        cards.append(card)

    cards.sort(key=lambda item: (item.bounds[1], item.bounds[0]))
    return cards


def _wait_for_initial_search_cards_settled(
    d,
    *,
    timeout: float = 1.8,
    interval: float = 0.18,
    target_probe=None,
    previous_signature: str | None = None,
    require_new_signature: bool = False,
    expected_texts: Sequence[str] | None = None,
    require_expected_match: bool = False,
) -> int:
    deadline = time.monotonic() + max(0.2, float(timeout or 0.0))
    best_visible_count = 0
    best_expected_count = 0
    last_visible_signature = ""
    stable_visible_hits = 0
    previous_signature = str(previous_signature or "").strip()
    while time.monotonic() < deadline:
        cards = _collect_note_cards(d)
        best_visible_count = max(best_visible_count, len(cards))
        expected_match = _search_cards_match_expected_texts(cards, expected_texts)
        if expected_match:
            best_expected_count = max(best_expected_count, len(cards))
        if target_probe:
            try:
                if target_probe():
                    return len(cards)
            except Exception:
                pass
        if len(cards) >= 2:
            visible_signature = "|".join(_build_card_signature(card) for card in cards[:4])
            if visible_signature and visible_signature == last_visible_signature:
                stable_visible_hits += 1
            else:
                last_visible_signature = visible_signature
                stable_visible_hits = 1
            is_new_signature = bool(
                visible_signature
                and (not previous_signature or visible_signature != previous_signature)
            )
            if require_new_signature and not is_new_signature:
                time.sleep(max(0.05, float(interval or 0.0)))
                continue
            if require_expected_match and not expected_match:
                time.sleep(max(0.05, float(interval or 0.0)))
                continue
            if not target_probe:
                return len(cards)
            if require_expected_match and expected_match and stable_visible_hits >= 1:
                return len(cards)
        time.sleep(max(0.05, float(interval or 0.0)))
    return best_expected_count if require_expected_match else best_visible_count


def _entry_center(bounds: Tuple[int, int, int, int]) -> Tuple[int, int]:
    x1, y1, x2, y2 = bounds
    return (x1 + x2) // 2, (y1 + y2) // 2


def _entries_same_result_region(
    first_bounds: Tuple[int, int, int, int],
    second_bounds: Tuple[int, int, int, int],
    *,
    width: int,
    height: int,
) -> bool:
    first_x, first_y = _entry_center(first_bounds)
    second_x, second_y = _entry_center(second_bounds)
    first_column = 0 if first_x < width // 2 else 1
    second_column = 0 if second_x < width // 2 else 1
    if first_column != second_column and abs(first_x - second_x) > int(width * 0.28):
        return False
    return abs(first_y - second_y) <= max(320, int(height * 0.22))


def _build_hint_card_from_entries(
    *,
    author: str,
    title: str,
    author_bounds: Tuple[int, int, int, int],
    title_bounds: Tuple[int, int, int, int],
    matched_target_user: str | None,
    matched_title_keyword: str | None,
    matched_target_spec_key: str | None,
    width: int,
    height: int,
) -> SearchResultCard:
    x1 = max(0, min(author_bounds[0], title_bounds[0]) - 36)
    y1 = max(int(height * 0.15), min(author_bounds[1], title_bounds[1]) - 180)
    x2 = min(width, max(author_bounds[2], title_bounds[2]) + 36)
    y2 = min(int(height * 0.94), max(author_bounds[3], title_bounds[3]) + 180)
    if x2 - x1 < int(width * 0.28):
        center_x = (x1 + x2) // 2
        x1 = max(0, center_x - int(width * 0.22))
        x2 = min(width, center_x + int(width * 0.22))
    return SearchResultCard(
        bounds=(x1, y1, x2, y2),
        title=title,
        author=author,
        title_bounds=title_bounds,
        matched_target_user=matched_target_user,
        matched_title_keyword=matched_title_keyword,
        matched_target_spec_key=matched_target_spec_key,
    )


def _collect_target_hint_cards(
    d,
    *,
    target_users: Sequence[str] | None = None,
    target_note_title_keywords: Sequence[str] | None = None,
    target_note_specs: Sequence[Dict[str, Any]] | None = None,
    own_identities: Sequence[str] | None = None,
    search_keyword: str | None = None,
    existing_cards: Sequence[SearchResultCard] | None = None,
    xml_text: str | None = None,
    entries: Sequence[Dict[str, Any]] | None = None,
) -> List[SearchResultCard]:
    if d is None:
        return []
    if xml_text is None:
        xml_text, _ = _dump_search_hierarchy(d)
    if entries is None:
        entries = extract_text_entries(xml_text)
    width, height = d.window_size()
    top_limit = int(height * 0.18)
    bottom_limit = int(height * 0.93)
    usable_entries = []
    for entry in entries:
        value = str(entry.get("value") or "").strip()
        bounds = entry.get("bounds") or (0, 0, 0, 0)
        x1, y1, x2, y2 = bounds
        if not value or _is_noise_text(value):
            continue
        if y2 <= top_limit or y1 >= bottom_limit:
            continue
        usable_entries.append(entry)

    cards: List[SearchResultCard] = []
    seen_signatures = {
        _build_card_signature(card)
        for card in (existing_cards or [])
        if _build_card_signature(card)
    }

    specs = _normalize_target_note_specs(target_note_specs)
    if specs:
        for spec in specs:
            spec_key = str(spec.get("key") or "").strip()
            spec_users = list(spec.get("target_users") or [])
            spec_titles = list(spec.get("note_title_keywords") or [])
            author_matches: List[Tuple[Dict[str, Any], str]] = []
            title_matches: List[Tuple[Dict[str, Any], str]] = []
            for entry in usable_entries:
                value = str(entry.get("value") or "").strip()
                matched_user = _match_target_user(value, spec_users, search_keyword=search_keyword) if spec_users else ""
                if matched_user and not _is_own_identity(matched_user, own_identities):
                    author_matches.append((entry, matched_user))
                matched_title = _match_target_note_title(value, spec_titles) if spec_titles else ""
                if matched_title:
                    title_matches.append((entry, matched_title))

            for title_entry, matched_title in title_matches:
                for author_entry, matched_user in author_matches:
                    if not _entries_same_result_region(
                        title_entry["bounds"],
                        author_entry["bounds"],
                        width=width,
                        height=height,
                    ):
                        continue
                    card = _build_hint_card_from_entries(
                        author=matched_user,
                        title=str(title_entry.get("value") or "").strip(),
                        author_bounds=author_entry["bounds"],
                        title_bounds=title_entry["bounds"],
                        matched_target_user=matched_user,
                        matched_title_keyword=matched_title,
                        matched_target_spec_key=spec_key,
                        width=width,
                        height=height,
                    )
                    signature = _build_card_signature(card)
                    if signature in seen_signatures:
                        continue
                    seen_signatures.add(signature)
                    cards.append(card)
                    break
        cards.sort(key=lambda item: (item.bounds[1], item.bounds[0]))
        return cards

    title_keywords = list(target_note_title_keywords or [])
    if not target_users or not title_keywords:
        return []

    author_matches = []
    title_matches = []
    for entry in usable_entries:
        value = str(entry.get("value") or "").strip()
        matched_user = _match_target_user(value, target_users, search_keyword=search_keyword)
        if matched_user and not _is_own_identity(matched_user, own_identities):
            author_matches.append((entry, matched_user))
        matched_title = _match_target_note_title(value, title_keywords)
        if matched_title:
            title_matches.append((entry, matched_title))

    for title_entry, matched_title in title_matches:
        for author_entry, matched_user in author_matches:
            if not _entries_same_result_region(
                title_entry["bounds"],
                author_entry["bounds"],
                width=width,
                height=height,
            ):
                continue
            card = _build_hint_card_from_entries(
                author=matched_user,
                title=str(title_entry.get("value") or "").strip(),
                author_bounds=author_entry["bounds"],
                title_bounds=title_entry["bounds"],
                matched_target_user=matched_user,
                matched_title_keyword=matched_title,
                matched_target_spec_key=None,
                width=width,
                height=height,
            )
            signature = _build_card_signature(card)
            if signature in seen_signatures:
                continue
            seen_signatures.add(signature)
            cards.append(card)
            break

    cards.sort(key=lambda item: (item.bounds[1], item.bounds[0]))
    return cards


def _collect_home_feed_cards(d) -> List[SearchResultCard]:
    xml_text = d.dump_hierarchy()
    entries = extract_text_entries(xml_text)
    width, height = d.window_size()
    top_limit = int(height * 0.18)
    bottom_limit = int(height * 0.88)
    cards: List[SearchResultCard] = []
    seen = set()
    skip_tokens = {
        "推荐",
        "发现",
        "同城",
        "首页",
        "消息",
        "我",
        "直播",
        "视频",
    }

    for node in iter_nodes(xml_text):
        if node.attrib.get("clickable") != "true":
            continue

        bounds_raw = node.attrib.get("bounds")
        if not bounds_raw:
            continue
        bounds = parse_bounds(bounds_raw)
        x1, y1, x2, y2 = bounds
        node_width = x2 - x1
        node_height = y2 - y1

        if y1 < top_limit or y2 > bottom_limit:
            continue
        if node_width < int(width * 0.52) or node_height < int(height * 0.12):
            continue
        if node_width > int(width * 0.98) and node_height > int(height * 0.70):
            continue

        haystack = _node_text(node)
        if haystack and haystack.strip() in skip_tokens:
            continue

        dedupe_key = (x1 // 24, y1 // 24, x2 // 24, y2 // 24)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)

        card = _extract_search_card_metadata(entries, bounds, node_hint_text=haystack)
        if _is_non_note_content_type(card.content_type_hint):
            continue
        if _is_profile_like_search_card(entries, bounds):
            continue
        cards.append(card)

    cards.sort(key=lambda item: (item.bounds[1], item.bounds[0]))
    return cards


def _open_search_result_note(
    d,
    result_index: int = 0,
    target_users: Sequence[str] | None = None,
    own_identities: Sequence[str] | None = None,
    search_keyword: str | None = None,
    target_note_title_keywords: Sequence[str] | None = None,
    max_scrolls: int = 3,
    recorder: InteractionRunRecorder | None = None,
    rejected_card_signatures: set[str] | None = None,
) -> Dict[str, Any] | bool:
    for attempt in range(max_scrolls + 1):
        cards = _collect_note_cards(
            d,
            target_users=target_users,
            own_identities=own_identities,
            search_keyword=search_keyword,
            target_note_title_keywords=target_note_title_keywords,
        )
        candidate_cards = cards
        if target_users:
            candidate_cards = [card for card in cards if card.matched_target_user]
            if recorder:
                recorder.emit_action(
                    "search_result_filter_scan",
                    attempt=attempt,
                    visible_cards=len(cards),
                    matched_cards=len(candidate_cards),
                    target_users=list(target_users),
                )

        if candidate_cards and result_index < len(candidate_cards):
            selected_card = candidate_cards[result_index]
            card_signature = _build_card_signature(selected_card)
            _tap_search_result_card_body(d, selected_card, settle_range=(0.45, 1.05))
            if _wait_for_search_result_destination(d, timeout=8):
                if _is_live_room_context(d):
                    if recorder:
                        recorder.emit_action(
                            "search_result_opened_live_room",
                            attempt=attempt,
                            card_author=selected_card.author,
                            target_users=list(target_users or []),
                        )
                    if rejected_card_signatures is not None and card_signature:
                        rejected_card_signatures.add(card_signature)
                    d.press("back")
                    time.sleep(1.5)
                    continue
                if _is_any_profile_page(d) or _is_author_homepage(d):
                    if recorder:
                        recorder.emit_action(
                            "search_result_opened_profile_page",
                            attempt=attempt,
                            card_author=selected_card.author,
                            target_users=list(target_users or []),
                        )
                    if rejected_card_signatures is not None and card_signature:
                        rejected_card_signatures.add(card_signature)
                    d.press("back")
                    time.sleep(1.5)
                    continue
                detail_author = _extract_detail_author(d)
                if _is_own_identity(detail_author or selected_card.author, own_identities):
                    if recorder:
                        recorder.emit_action(
                            "search_result_opened_own_profile_or_note",
                            attempt=attempt,
                            card_author=selected_card.author,
                            detail_author=detail_author,
                        )
                    if rejected_card_signatures is not None and card_signature:
                        rejected_card_signatures.add(card_signature)
                    d.press("back")
                    time.sleep(1.5)
                    continue
                matched_target_user = _match_target_user(
                    detail_author or selected_card.author,
                    target_users,
                    search_keyword=search_keyword,
                )
                matched_title_keyword = _match_target_note_title(
                    selected_card.title,
                    target_note_title_keywords,
                )
                if target_users and not matched_target_user:
                    if recorder:
                        recorder.emit_action(
                            "search_result_detail_author_mismatch",
                            attempt=attempt,
                            card_author=selected_card.author,
                            detail_author=detail_author,
                            target_users=list(target_users),
                        )
                    if rejected_card_signatures is not None and card_signature:
                        rejected_card_signatures.add(card_signature)
                    d.press("back")
                    time.sleep(1.5)
                else:
                    content_type = _detect_detail_content_type(d)
                    if content_type == "note" and _is_non_note_content_type(selected_card.content_type_hint):
                        content_type = selected_card.content_type_hint
                    if _is_non_note_content_type(content_type):
                        if recorder:
                            recorder.emit_action(
                                "search_result_opened_non_note_detail",
                                attempt=attempt,
                                card_author=selected_card.author,
                                detail_author=detail_author,
                                content_type=content_type,
                                target_users=list(target_users or []),
                            )
                        if rejected_card_signatures is not None and card_signature:
                            rejected_card_signatures.add(card_signature)
                        d.press("back")
                        time.sleep(1.5)
                        continue
                    return {
                        "result_index": result_index,
                        "search_card_title": selected_card.title,
                        "search_card_author": selected_card.author,
                        "card_signature": card_signature,
                        "detail_author": detail_author or selected_card.author,
                        "matched_target_user": matched_target_user,
                        "matched_title_keyword": matched_title_keyword,
                        "content_type": content_type,
                    }
            elif _is_any_profile_page(d):
                if recorder:
                    recorder.emit_action(
                        "search_result_opened_profile_page",
                        attempt=attempt,
                        card_author=selected_card.author,
                        target_users=list(target_users or []),
                    )
                if rejected_card_signatures is not None and card_signature:
                    rejected_card_signatures.add(card_signature)
                d.press("back")
                time.sleep(1.2)

        if attempt < max_scrolls:
            _human_vertical_scroll(
                d,
                start_y_ratio_range=(0.79, 0.86),
                end_y_ratio_range=(0.31, 0.42),
                x_ratio_range=(0.45, 0.57),
                post_pause_range=(1.1, 1.8),
            )

    return False


def _click_search_result_card(d, card: SearchResultCard) -> None:
    _tap_search_result_card_body(d, card, settle_range=(0.45, 1.05))


def _open_specific_search_result_card(
    d,
    card: SearchResultCard,
    *,
    target_users: Sequence[str] | None = None,
    priority_blogger_whitelist: Sequence[str] | None = None,
    own_identities: Sequence[str] | None = None,
    search_keyword: str | None = None,
    target_note_specs: Sequence[Dict[str, Any]] | None = None,
    recorder: InteractionRunRecorder | None = None,
    candidate_index: int | None = None,
    rejected_card_signatures: set[str] | None = None,
) -> Dict[str, Any] | bool:
    card_signature = _build_card_signature(card)
    keep_retryable_on_detail_mismatch = _should_keep_high_confidence_card_retryable(card)
    card_priority_blogger = (
        card.matched_priority_blogger
        or _match_priority_blogger(card.author, priority_blogger_whitelist)
    )
    retryable_open_card = bool(
        keep_retryable_on_detail_mismatch or card_priority_blogger
    )
    max_open_attempts = 3 if (
        card_priority_blogger
        or card.matched_target_user
        or card.matched_title_keyword
        or card.matched_target_spec_key
    ) else 1
    for open_attempt in range(max_open_attempts):
        tap_x, tap_y = _tap_search_result_card_open_attempt(
            d,
            card,
            attempt=open_attempt,
            settle_range=(0.45, 1.05),
        )
        if _wait_for_search_result_destination(d, timeout=8):
            if _is_any_profile_page(d) or _is_author_homepage(d):
                if recorder:
                    recorder.emit_action(
                        "search_result_opened_profile_page",
                        candidate_index=candidate_index,
                        card_author=card.author,
                        target_users=list(target_users or []),
                        open_attempt=open_attempt + 1,
                        max_open_attempts=max_open_attempts,
                    )
                d.press("back")
                _human_pause(0.45, 0.12)
                if retryable_open_card and open_attempt + 1 < max_open_attempts:
                    continue
                if rejected_card_signatures is not None and card_signature:
                    rejected_card_signatures.add(card_signature)
                return False
            break
        if recorder:
            recorder.emit_action(
                "search_result_open_retry",
                candidate_index=candidate_index,
                card_author=card.author,
                card_title=card.title[:80],
                card_signature=card_signature,
                open_attempt=open_attempt + 1,
                max_open_attempts=max_open_attempts,
                tap_x=tap_x,
                tap_y=tap_y,
            )
        if _is_any_profile_page(d) or _is_author_homepage(d):
            d.press("back")
            _human_pause(0.45, 0.12)
            if retryable_open_card and open_attempt + 1 < max_open_attempts:
                continue
            if rejected_card_signatures is not None and card_signature:
                rejected_card_signatures.add(card_signature)
            return False
        if open_attempt + 1 < max_open_attempts:
            time.sleep(0.35)
            continue
        return False
    else:
        return False

    if _is_live_room_context(d):
        if recorder:
            recorder.emit_action(
                "search_result_opened_live_room",
                candidate_index=candidate_index,
                card_author=card.author,
                target_users=list(target_users or []),
            )
        if rejected_card_signatures is not None and card_signature:
            rejected_card_signatures.add(card_signature)
        d.press("back")
        _human_pause(1.3, 0.25)
        return False

    if _is_any_profile_page(d) or _is_author_homepage(d):
        if recorder:
            recorder.emit_action(
                "search_result_opened_profile_page",
                candidate_index=candidate_index,
                card_author=card.author,
                target_users=list(target_users or []),
            )
        if rejected_card_signatures is not None and card_signature:
            rejected_card_signatures.add(card_signature)
        d.press("back")
        _human_pause(1.3, 0.25)
        return False

    if _is_author_homepage(d):
        if recorder:
            recorder.emit_action(
                "search_result_opened_author_homepage",
                candidate_index=candidate_index,
                card_author=card.author,
                target_users=list(target_users or []),
            )
        if rejected_card_signatures is not None and card_signature and not keep_retryable_on_detail_mismatch:
            rejected_card_signatures.add(card_signature)
        d.press("back")
        _human_pause(1.3, 0.25)
        return False

    detail_author = _extract_detail_author(d)
    if _is_own_identity(detail_author or card.author, own_identities):
        if recorder:
            recorder.emit_action(
                "search_result_opened_own_profile_or_note",
                candidate_index=candidate_index,
                card_author=card.author,
                detail_author=detail_author,
                own_identities=list(own_identities or []),
            )
        if rejected_card_signatures is not None and card_signature:
            rejected_card_signatures.add(card_signature)
        d.press("back")
        _human_pause(1.3, 0.25)
        return False
    detail_priority_blogger = (
        _match_priority_blogger(detail_author, priority_blogger_whitelist)
        if detail_author
        else None
    )
    if card_priority_blogger and not detail_priority_blogger:
        if recorder:
            recorder.emit_action(
                "priority_blogger_detail_author_mismatch",
                candidate_index=candidate_index,
                card_author=card.author,
                detail_author=detail_author,
                expected_priority_blogger=card_priority_blogger,
                card_signature=card_signature,
            )
        if rejected_card_signatures is not None and card_signature:
            rejected_card_signatures.add(card_signature)
        d.press("back")
        _human_pause(0.45, 0.12)
        return False
    verified_priority_blogger = detail_priority_blogger or None
    matched_target_user = _match_target_user(
        detail_author or card.author,
        target_users,
        search_keyword=search_keyword,
    )
    detail_spec_match = _match_target_note_spec(
        author=detail_author or card.author,
        title=card.title,
        specs=target_note_specs,
        search_keyword=search_keyword,
        remaining_keys={card.matched_target_spec_key} if card.matched_target_spec_key else None,
    )
    matched_target_spec = detail_spec_match or (
        _match_target_note_spec_with_card_fallback(
            detail_author=detail_author,
            card=card,
            specs=target_note_specs,
            search_keyword=search_keyword,
        )
        if target_note_specs
        else None
    )
    if target_note_specs and matched_target_spec and not detail_spec_match and recorder:
        recorder.emit_action(
            "search_result_detail_spec_accepted_by_card_metadata",
            candidate_index=candidate_index,
            card_author=card.author,
            card_title=card.title[:80],
            detail_author=detail_author,
            matched_target_spec_key=matched_target_spec.get("key") or card.matched_target_spec_key,
        )
    if target_note_specs and not matched_target_spec and not verified_priority_blogger:
        if recorder:
            recorder.emit_action(
                "search_result_detail_spec_mismatch",
                candidate_index=candidate_index,
                card_author=card.author,
                card_title=card.title[:80],
                detail_author=detail_author,
                high_confidence_target=keep_retryable_on_detail_mismatch,
            )
        if rejected_card_signatures is not None and card_signature and not keep_retryable_on_detail_mismatch:
            rejected_card_signatures.add(card_signature)
        d.press("back")
        _human_pause(0.45, 0.12)
        return False
    if (
        target_users
        and not matched_target_user
        and not verified_priority_blogger
        and keep_retryable_on_detail_mismatch
        and card.matched_target_user
    ):
        matched_target_user = card.matched_target_user
        if recorder:
            recorder.emit_action(
                "search_result_detail_author_accepted_by_card_metadata",
                candidate_index=candidate_index,
                card_author=card.author,
                card_title=card.title[:80],
                detail_author=detail_author,
                matched_target_user=matched_target_user,
            )
    if target_users and not matched_target_user and not verified_priority_blogger:
        if recorder:
            recorder.emit_action(
                "search_result_detail_author_mismatch",
                candidate_index=candidate_index,
                card_author=card.author,
                detail_author=detail_author,
                target_users=list(target_users),
                high_confidence_target=keep_retryable_on_detail_mismatch,
            )
        if rejected_card_signatures is not None and card_signature and not keep_retryable_on_detail_mismatch:
            rejected_card_signatures.add(card_signature)
        d.press("back")
        _human_pause(0.45, 0.12)
        return False

    content_type = _detect_detail_content_type(d)
    if content_type == "note" and _is_non_note_content_type(card.content_type_hint):
        content_type = card.content_type_hint
    if _is_non_note_content_type(content_type) and not (
        card.matched_target_user
        or card.matched_title_keyword
        or matched_target_spec
    ):
        if recorder:
            recorder.emit_action(
                "search_result_opened_non_note_detail",
                candidate_index=candidate_index,
                card_author=card.author,
                detail_author=detail_author,
                target_users=list(target_users or []),
                content_type=content_type,
            )
        if rejected_card_signatures is not None and card_signature:
            rejected_card_signatures.add(card_signature)
        d.press("back")
        _human_pause(1.3, 0.25)
        return False

    if verified_priority_blogger and recorder:
        recorder.emit_action(
            "priority_blogger_whitelist_hit",
            source="search_results",
            priority_blogger=verified_priority_blogger,
            card_author=card.author,
            detail_author=detail_author,
            card_signature=card_signature,
        )

    return {
        "result_index": candidate_index if candidate_index is not None else 0,
        "search_card_title": card.title,
        "search_card_author": card.author,
        "detail_author": detail_author or card.author,
        "matched_target_user": (matched_target_spec or {}).get("target_user") or matched_target_user,
        "matched_title_keyword": (matched_target_spec or {}).get("title_keyword") or card.matched_title_keyword,
        "matched_target_spec_key": (
            (matched_target_spec or {}).get("key")
            or (None if verified_priority_blogger else card.matched_target_spec_key)
        ),
        "priority_blogger": verified_priority_blogger,
        "content_type": content_type,
        "card_signature": card_signature,
    }


def _return_to_search_results(
    d,
    keyword: str,
    *,
    max_back_attempts: int = 2,
    allow_home_recovery: bool = True,
    allow_submit_recovery: bool = True,
    deadline_timestamp: float | None = None,
) -> Dict[str, Any] | bool:
    if _deadline_expired(deadline_timestamp):
        return False

    def _wait_back_destination(timeout: float = 1.1) -> bool:
        return _wait_for_stable_ui(
            lambda: _is_search_results_page(d) or _is_global_search_activity_context(d) or _is_home_feed_page(d),
            timeout=timeout,
            interval=0.05,
        )

    def _matches_expected_results() -> bool:
        keyword_text = str(keyword or "").strip()
        if keyword_text:
            # 精确匹配函数本身会使用同一份 hierarchy 校验结果页与页头；
            # 不在外层重复 dump，避免返回过程出现两个瞬态窗口。
            return _search_results_match_keyword(d, keyword_text)
        return _is_search_results_page(d)

    def _wait_expected_results(timeout: float = 1.2) -> bool:
        return _wait_for_stable_ui(
            _matches_expected_results,
            timeout=timeout,
            interval=0.06,
        )

    def _is_profile_activity_now() -> bool:
        try:
            current = d.app_current() or {}
        except Exception:
            return False
        return _is_profile_activity(str(current.get("activity") or "").strip())

    if _matches_expected_results():
        return {"recovery_method": "already_in_results"}

    if _is_global_search_activity_context(d):
        _clear_transient_overlays(d)
        _switch_to_note_tab(d)
        _human_pause(0.18, 0.06)
        if _wait_expected_results():
            return {"recovery_method": "align_search_results_tab"}
        # 目标笔记流程只允许对齐当前结果页，不允许在这里再次提交
        # 同一个搜索词；对齐后仍不精确才交给上层切换搜索计划。
        if not allow_submit_recovery:
            return False

    if _is_note_detail_context(d):
        for attempt in range(1, max_back_attempts + 1):
            d.press("back")
            _human_pause(0.08, 0.02)
            # 某些详情页的返回栈会先落到作者主页。这里不读取完整
            # hierarchy、不等待主页稳定，下一次循环立即再返回搜索页。
            if _is_profile_activity_now():
                continue
            _wait_back_destination(timeout=1.1)
            if _matches_expected_results():
                return {
                    "recovery_method": "fast_back",
                    "back_attempts": attempt,
                }
            if _is_global_search_activity_context(d):
                _switch_to_note_tab(d)
                _human_pause(0.14, 0.05)
                if _wait_expected_results():
                    return {
                        "recovery_method": "fast_back_to_search_activity",
                        "back_attempts": attempt,
                    }
                # 已回到正确的搜索 Activity 时，页头持续不匹配属于当前
                # 结果状态异常。原地失败交给上层推进，绝不能再按一次返回。
                return False
            handle_system_dialogs(d, timeout=0.25)
            _clear_transient_overlays(d)
            if _matches_expected_results():
                return {
                    "recovery_method": "fast_back",
                    "back_attempts": attempt,
                }
            if _is_home_feed_page(d):
                break

    if allow_submit_recovery:
        external_restore_result = _restore_xhs_from_external_context(
            d,
            keyword,
            allow_home_recovery=allow_home_recovery,
            deadline_timestamp=deadline_timestamp,
        )
        if external_restore_result and _matches_expected_results():
            return external_restore_result

    for attempt in range(1, max_back_attempts + 1):
        d.press("back")
        _human_pause(0.08, 0.02)
        if _is_profile_activity_now():
            continue
        _wait_back_destination(timeout=1.1)
        if _matches_expected_results():
            return {
                "recovery_method": "back",
                "back_attempts": attempt,
            }
        if _is_global_search_activity_context(d):
            _switch_to_note_tab(d)
            _human_pause(0.18, 0.06)
            if _wait_expected_results():
                return {
                    "recovery_method": "back_to_search_activity",
                    "back_attempts": attempt,
                }
            return False
        handle_system_dialogs(d, timeout=0.35)
        _clear_transient_overlays(d)
        if allow_submit_recovery:
            external_restore_result = _restore_xhs_from_external_context(
                d,
                keyword,
                allow_home_recovery=allow_home_recovery,
                deadline_timestamp=deadline_timestamp,
            )
            if external_restore_result and _matches_expected_results():
                external_restore_result["back_attempts"] = attempt
                return external_restore_result
        if _is_home_feed_page(d):
            break

    if not _is_home_feed_page(d):
        return False

    if not allow_home_recovery or not allow_submit_recovery:
        return False

    if not _submit_search(
        d,
        keyword,
        deadline_timestamp=deadline_timestamp,
    ):
        return False

    _switch_to_note_tab(d)
    return {
        "recovery_method": "reopen_search_from_home",
        "back_attempts": max_back_attempts,
    }


def _is_profile_activity(current_activity: str) -> bool:
    lowered = str(current_activity or "").strip().lower()
    if not lowered or "globalsearchactivity" in lowered:
        return False
    profile_tokens = (
        "profile.newpage",
        "newotheruseractivity",
        "profileactivity",
        "userprofile",
        "personalhomepage",
    )
    return any(token in lowered for token in profile_tokens)


def _is_note_detail_context(
    d,
    xml_text: str | None = None,
    current_activity: str | None = None,
) -> bool:
    if current_activity is None:
        current = d.app_current() or {}
        current_activity = str(current.get("activity") or "").strip()
    if _is_profile_activity(current_activity):
        return False
    if xml_text is None:
        try:
            xml_text = d.dump_hierarchy()
        except Exception:
            return False
    if _is_live_room_context(d, xml_text=xml_text, current_activity=current_activity):
        return False
    if "GlobalSearchActivity" in current_activity:
        search_tab_markers = (
            ("全部" in xml_text and "用户" in xml_text),
            ("全部" in xml_text and "笔记" in xml_text),
            ("全部" in xml_text and "最新" in xml_text),
            ("笔记" in xml_text and "最新" in xml_text),
        )
        if any(search_tab_markers):
            return False
    profile_markers = (
        "编辑资料",
        "编辑主页",
        "获赞与收藏",
        "全部笔记",
        "TA的笔记",
        "小红书号",
        "浏览记录",
    )
    if any(marker in xml_text for marker in profile_markers):
        return False
    return _has_note_detail_markers(xml_text) or _detail_video_signal_score(xml_text) >= 3


def _is_author_homepage(
    d,
    xml_text: str | None = None,
    current_activity: str | None = None,
) -> bool:
    if current_activity is None:
        current = d.app_current() or {}
        current_activity = str(current.get("activity") or "").strip()
    if _is_profile_activity(current_activity):
        return True
    if xml_text is None:
        xml_text = d.dump_hierarchy()
    if _has_note_detail_markers(xml_text) or _detail_video_signal_score(xml_text) >= 3:
        return False

    profile_markers = {
        "获赞与收藏",
        "全部笔记",
        "粉丝",
        "关注",
        "发消息",
        "私信",
        "TA的笔记",
    }
    text_hits = 0
    for entry in extract_text_entries(xml_text):
        value = str(entry.get("value") or "").strip()
        if not value:
            continue
        if any(marker in value for marker in profile_markers):
            text_hits += 1
            if text_hits >= 2:
                return True
    return False


def _is_any_profile_page(
    d,
    xml_text: str | None = None,
    current_activity: str | None = None,
) -> bool:
    if current_activity is None:
        current = d.app_current() or {}
        current_activity = str(current.get("activity") or "").strip()
    if _is_profile_activity(current_activity):
        return True
    if "GlobalSearchActivity" in current_activity:
        return False
    if xml_text is None:
        xml_text = d.dump_hierarchy()
    if _has_note_detail_markers(xml_text) or _detail_video_signal_score(xml_text) >= 3:
        return False
    profile_markers = (
        "编辑资料",
        "编辑主页",
        "获赞与收藏",
        "全部笔记",
        "TA的笔记",
        "关注",
        "粉丝",
        "小红书号",
        "点击这里，填写简介",
        "本地草稿",
    )
    return any(marker in xml_text for marker in profile_markers)


def _browse_note(d, seconds: int, recorder: InteractionRunRecorder | None = None) -> Dict[str, Any]:
    log(f"浏览笔记 {seconds} 秒")
    deadline = time.time() + seconds
    scroll_count = 0

    while time.time() < deadline:
        _human_pause(random.uniform(1.2, 2.4), 0.45)
        _human_vertical_scroll(
            d,
            start_y_ratio_range=(0.74, 0.82),
            end_y_ratio_range=(0.68, 0.75),
            x_ratio_range=(0.45, 0.58),
            post_pause_range=(0.55, 1.05),
        )
        scroll_count += 1
        if recorder:
            recorder.emit_action("browse_scroll", index=scroll_count, step="browse_note")

    return {
        "browse_seconds": seconds,
        "scroll_count": scroll_count,
    }


def _flip_images(d, count: int, recorder: InteractionRunRecorder | None = None) -> Dict[str, Any]:
    if count <= 0:
        return {
            "requested_image_swipes": count,
            "completed_image_swipes": 0,
        }

    width, height = d.window_size()
    completed = 0
    for index in range(count):
        log(f"翻图 {index + 1}/{count}")
        _human_horizontal_gallery_swipe(
            d,
            y_ratio_range=(0.40, 0.50),
            start_x_ratio_range=(0.79, 0.89),
            end_x_ratio_range=(0.15, 0.27),
            post_pause_range=(0.9, 1.45),
        )
        completed += 1
        if recorder:
            recorder.emit_action("image_swipe", index=completed, total=count, step="flip_images")
        _human_pause(0.9, 0.3)

    return {
        "requested_image_swipes": count,
        "completed_image_swipes": completed,
    }


def _tap_note_action(d, keywords: Sequence[str], fallback_ratio: Tuple[float, float]) -> bool:
    width, height = d.window_size()
    min_y = int(height * 0.72)

    for keyword in keywords:
        if d(descriptionContains=keyword).exists:
            d(descriptionContains=keyword).click()
            time.sleep(1)
            return True
        if d(textContains=keyword).exists:
            d(textContains=keyword).click()
            time.sleep(1)
            return True

    if click_first_matching_node(d, list(keywords), clickable_only=True, min_y=min_y):
        time.sleep(1)
        return True
    if _click_keywords(d, list(keywords), min_y=min_y):
        time.sleep(1)
        return True

    d.click(int(width * fallback_ratio[0]), int(height * fallback_ratio[1]))
    time.sleep(1)
    return True


def _find_exact_text_entry(
    d,
    labels: Sequence[str],
    *,
    min_y: int = 0,
    max_y: int | None = None,
) -> Dict[str, Any] | None:
    label_set = {str(label or "").strip() for label in labels if str(label or "").strip()}
    if not label_set:
        return None

    candidates: List[Tuple[int, int, Dict[str, Any]]] = []
    for entry in extract_text_entries(d.dump_hierarchy()):
        value = entry["value"].strip()
        if value not in label_set:
            continue
        x1, y1, x2, y2 = entry["bounds"]
        if y1 < min_y:
            continue
        if max_y is not None and y2 > max_y:
            continue
        candidates.append((y1, x1, entry))

    if not candidates:
        return None

    return min(candidates, key=lambda item: (item[0], item[1]))[2]


def _normalize_action_label(value: str) -> str:
    return re.sub(r"\s+", "", str(value or "").strip())


def _action_label_matches_prefix(label: str, prefixes: Sequence[str]) -> bool:
    normalized_label = _normalize_action_label(label)
    if not normalized_label:
        return False
    for prefix in prefixes:
        normalized_prefix = _normalize_action_label(prefix)
        if normalized_prefix and normalized_label.startswith(normalized_prefix):
            return True
    return False


def _find_note_bottom_action_button(
    d,
    prefixes: Sequence[str],
    *,
    min_y_ratio: float = 0.72,
    xml_text: str | None = None,
) -> Dict[str, Any] | None:
    width, height = d.window_size()
    min_y = int(height * min_y_ratio)
    candidates: List[Tuple[int, int, Dict[str, Any]]] = []

    if xml_text is None:
        xml_text = d.dump_hierarchy()
    for node in iter_nodes(xml_text):
        label = (
            node.attrib.get("content-desc", "").strip()
            or node.attrib.get("text", "").strip()
        )
        if not label:
            continue
        if not _action_label_matches_prefix(label, prefixes):
            continue

        bounds_raw = node.attrib.get("bounds")
        if not bounds_raw:
            continue
        bounds = parse_bounds(bounds_raw)
        x1, y1, x2, y2 = bounds
        if y1 < min_y:
            continue
        if x1 < int(width * 0.35):
            continue

        candidates.append(
            (
                y1,
                x1,
                {
                    "label": label,
                    "bounds": bounds,
                    "class": node.attrib.get("class", ""),
                },
            )
        )

    if not candidates:
        return None

    return sorted(candidates)[0][2]


def _find_note_bottom_action_fallback_button(
    d,
    action_name: str,
    *,
    xml_text: str | None = None,
) -> Dict[str, Any] | None:
    if xml_text is None:
        xml_text = d.dump_hierarchy()
    if not _is_note_detail_context(d, xml_text=xml_text):
        return None

    width, height = d.window_size()
    y = int(height * 0.945)
    if action_name == "like_note":
        collect_button = _find_note_bottom_action_button(
            d,
            ["收藏", "已收藏"],
            min_y_ratio=0.70,
            xml_text=xml_text,
        )
        if collect_button:
            collect_x, collect_y = bounds_center(collect_button["bounds"])
            x = collect_x - max(78, int(width * 0.115))
            y = collect_y
        else:
            x = int(width * 0.64)
    elif action_name == "collect_note":
        like_button = _find_note_bottom_action_button(
            d,
            ["点赞", "赞", "喜欢", "已点赞", "已赞", "取消点赞", "赞过", "已喜欢", "取消喜欢"],
            min_y_ratio=0.70,
            xml_text=xml_text,
        )
        if like_button:
            like_x, like_y = bounds_center(like_button["bounds"])
            x = like_x + max(78, int(width * 0.115))
            y = like_y
        else:
            x = int(width * 0.76)
    else:
        return None

    x = _clamp(x, int(width * 0.46), int(width * 0.88))
    y = _clamp(y, int(height * 0.82), int(height * 0.985))
    return {
        "label": f"fallback:{action_name}",
        "bounds": (x - 28, y - 28, x + 28, y + 28),
        "class": "coordinate_fallback",
        "fallback": True,
    }


def _find_video_side_action_button(
    d,
    prefixes: Sequence[str],
    *,
    min_y_ratio: float = 0.28,
    max_y_ratio: float = 0.88,
    min_x_ratio: float = 0.72,
    xml_text: str | None = None,
) -> Dict[str, Any] | None:
    width, height = d.window_size()
    min_y = int(height * min_y_ratio)
    max_y = int(height * max_y_ratio)
    min_x = int(width * min_x_ratio)
    candidates: List[Tuple[int, int, int, Dict[str, Any]]] = []

    if xml_text is None:
        xml_text = d.dump_hierarchy()
    for node in iter_nodes(xml_text):
        label = (
            node.attrib.get("content-desc", "").strip()
            or node.attrib.get("text", "").strip()
        )
        if not label:
            continue
        if not _action_label_matches_prefix(label, prefixes):
            continue

        bounds_raw = node.attrib.get("bounds")
        if not bounds_raw:
            continue
        bounds = parse_bounds(bounds_raw)
        x1, y1, x2, y2 = bounds
        if y1 < min_y or y2 > max_y:
            continue
        if x1 < min_x:
            continue

        center_x, _ = bounds_center(bounds)
        candidates.append(
            (
                abs(center_x - int(width * 0.88)),
                y1,
                x1,
                {
                    "label": label,
                    "bounds": bounds,
                    "class": node.attrib.get("class", ""),
                },
            )
        )

    if not candidates:
        return None

    return sorted(candidates)[0][3]


def _find_detail_action_button(
    d,
    prefixes: Sequence[str],
    *,
    content_type: str = "note",
    xml_text: str | None = None,
) -> Dict[str, Any] | None:
    if str(content_type or "").lower() == "video":
        return _find_video_side_action_button(d, prefixes, xml_text=xml_text)
    return _find_note_bottom_action_button(d, prefixes, xml_text=xml_text)


def _ensure_note_action_active(
    d,
    *,
    action_name: str,
    inactive_prefixes: Sequence[str],
    active_prefixes: Sequence[str],
    content_type: str = "note",
    fast_confirm: bool = False,
) -> Dict[str, Any] | bool:
    if fast_confirm:
        _clear_transient_overlays(d, passes=1, pause_seconds=0.12)
    else:
        _clear_transient_overlays(d)
    width, height = d.window_size()
    is_video = str(content_type or "").lower() == "video"
    dialog_timeout = 0.18 if fast_confirm else 0.45
    confirm_timeout = 0.45 if fast_confirm else 0.9
    fallback_confirm_timeout = 0.65 if fast_confirm else 1.25
    recovery_iterations = 1 if fast_confirm or is_video else 2

    def _scan_once() -> Dict[str, Any] | bool:
        # 点赞/收藏的当前状态必须来自同一帧页面结构。分别读取会把
        # “点击前”和“点击后”的瞬态 UI 混在一起，既慢，也可能把已赞
        # 误判为未赞后再次点击。
        xml_text = d.dump_hierarchy()
        active_button = _find_detail_action_button(
            d,
            active_prefixes,
            content_type=content_type,
            xml_text=xml_text,
        )
        if active_button:
            return {
                "action": action_name,
                "action_state": "already_active",
                "label_before": active_button["label"],
                "label_after": active_button["label"],
                "content_type": content_type,
            }

        inactive_button = _find_detail_action_button(
            d,
            inactive_prefixes,
            content_type=content_type,
            xml_text=xml_text,
        )
        used_fallback = False
        if not inactive_button and not is_video:
            inactive_button = _find_note_bottom_action_fallback_button(
                d,
                action_name,
                xml_text=xml_text,
            )
            used_fallback = bool(inactive_button)
        if not inactive_button:
            return False

        d.click(*bounds_center(inactive_button["bounds"]))
        handle_system_dialogs(d, timeout=dialog_timeout)
        if fast_confirm:
            _clear_transient_overlays(d, passes=1, pause_seconds=0.08)
        else:
            _clear_transient_overlays(d)

        active_after: Dict[str, Any] | None = None
        _wait_for_stable_ui(
            lambda: bool(_find_detail_action_button(d, active_prefixes, content_type=content_type)),
            timeout=fallback_confirm_timeout if used_fallback else confirm_timeout,
            interval=0.05 if fast_confirm else 0.06,
        )
        active_after = _find_detail_action_button(d, active_prefixes, content_type=content_type)
        if active_after:
            return {
                "action": action_name,
                "action_state": "activated",
                "label_before": inactive_button["label"],
                "label_after": active_after["label"],
                "content_type": content_type,
                "used_fallback": used_fallback,
                "fast_confirm": fast_confirm,
            }
        if used_fallback:
            inactive_after = _find_detail_action_button(d, inactive_prefixes, content_type=content_type)
            if not inactive_after:
                return {
                    "action": action_name,
                    "action_state": "clicked_unverified",
                    "label_before": inactive_button["label"],
                    "label_after": "",
                    "content_type": content_type,
                    "used_fallback": True,
                    "fast_confirm": fast_confirm,
                }
        return False

    for recovery_index in range(recovery_iterations):
        result = _scan_once()
        if result:
            return result

        if is_video:
            continue

        if recovery_index == 0:
            d.click(int(width * random.uniform(0.46, 0.54)), int(height * random.uniform(0.52, 0.62)))
            time.sleep(random.uniform(0.08, 0.18))
        elif recovery_index == 1:
            _human_swipe_path(
                d,
                (int(width * random.uniform(0.46, 0.54)), int(height * random.uniform(0.58, 0.66))),
                (int(width * random.uniform(0.46, 0.54)), int(height * random.uniform(0.70, 0.78))),
                curve_offset=18,
                post_pause_range=(0.08, 0.16),
            )
            d.click(int(width * random.uniform(0.46, 0.54)), int(height * random.uniform(0.52, 0.62)))
            time.sleep(random.uniform(0.08, 0.16))

    return False


def _note_action_is_confirmed(result: Any) -> bool:
    """Only confirmed or intentionally skipped actions satisfy note completion."""
    if not isinstance(result, dict):
        return False
    return str(result.get("action_state") or "").strip() in {
        "activated",
        "already_active",
        "disabled",
        "skipped",
    }


def _follow_author_from_note_detail(d) -> Dict[str, Any] | bool:
    _clear_transient_overlays(d)
    _, height = d.window_size()
    top_max_y = max(220, int(height * 0.22))
    already_followed_labels = ["已关注", "互相关注", "相互关注", "发消息"]

    current_entry = _find_exact_text_entry(
        d,
        already_followed_labels + ["关注"],
        max_y=top_max_y,
    )
    current_label = current_entry["value"].strip() if current_entry else ""
    if current_label in already_followed_labels:
        return {
            "action": "follow_author",
            "follow_state": "already_followed",
            "label_before": current_label,
            "label_after": current_label,
        }

    for attempt in range(1, 3):
        follow_entry = _find_exact_text_entry(d, ["关注"], max_y=top_max_y)
        if not follow_entry:
            break

        d.click(*bounds_center(follow_entry["bounds"]))
        handle_system_dialogs(d, timeout=0.35)

        _wait_for_stable_ui(
            lambda: bool(
                (
                    entry := _find_exact_text_entry(
                        d,
                        already_followed_labels + ["关注"],
                        max_y=top_max_y,
                    )
                )
                and entry["value"].strip() in already_followed_labels
            ),
            timeout=1.4,
            interval=0.08,
        )
        updated_entry = _find_exact_text_entry(
            d,
            already_followed_labels + ["关注"],
            max_y=top_max_y,
        )
        updated_label = updated_entry["value"].strip() if updated_entry else ""
        if updated_label in already_followed_labels:
            return {
                "action": "follow_author",
                "follow_state": "followed",
                "label_before": current_label or "关注",
                "label_after": updated_label,
                "attempts": attempt,
            }
        _human_pause(0.8, 0.2)

    return False


def _fast_follow_author_from_note_detail(d) -> Dict[str, Any] | bool:
    _clear_transient_overlays(d, passes=1, pause_seconds=0.12)
    _, height = d.window_size()
    top_max_y = max(220, int(height * 0.22))
    already_followed_labels = ["已关注", "互相关注", "相互关注", "发消息"]

    current_entry = _find_exact_text_entry(
        d,
        already_followed_labels + ["关注"],
        max_y=top_max_y,
    )
    current_label = current_entry["value"].strip() if current_entry else ""
    if current_label in already_followed_labels:
        return {
            "action": "follow_author",
            "follow_state": "already_followed",
            "label_before": current_label,
            "label_after": current_label,
            "fast_confirm": True,
        }
    if not current_entry or current_label != "关注":
        return False

    d.click(*bounds_center(current_entry["bounds"]))
    handle_system_dialogs(d, timeout=0.18)
    _wait_for_stable_ui(
        lambda: bool(
            (
                entry := _find_exact_text_entry(
                    d,
                    already_followed_labels + ["关注"],
                    max_y=top_max_y,
                )
            )
            and entry["value"].strip() in already_followed_labels
        ),
        timeout=0.65,
        interval=0.06,
    )
    updated_entry = _find_exact_text_entry(
        d,
        already_followed_labels + ["关注"],
        max_y=top_max_y,
    )
    updated_label = updated_entry["value"].strip() if updated_entry else ""
    if updated_label in already_followed_labels:
        return {
            "action": "follow_author",
            "follow_state": "followed",
            "label_before": current_label,
            "label_after": updated_label,
            "attempts": 1,
            "fast_confirm": True,
        }
    return False


def _comment_on_note(d, comment: str) -> bool:
    width, height = d.window_size()

    _tap_note_action(d, ["说点什么", "留下你的评论", "评论"], (0.22, 0.95))
    if not wait_until(lambda: len(d(className="android.widget.EditText")) > 0, timeout=6):
        log("未打开评论输入框")
        return False

    inputs = d(className="android.widget.EditText")
    target = inputs[-1]
    target.click()
    time.sleep(0.25)
    try:
        target.clear_text()
    except Exception:
        pass
    try:
        target.set_text(comment)
    except Exception:
        try:
            d.send_keys(comment, clear=True)
        except Exception:
            log("评论文本输入失败")
            return False

    _wait_for_stable_ui(
        lambda: bool(d(text="发送").exists or d(descriptionContains="发送").exists),
        timeout=0.9,
        interval=0.08,
    )

    if d(text="发送").exists:
        d(text="发送").click()
    elif d(descriptionContains="发送").exists:
        d(descriptionContains="发送").click()
    elif click_first_existing_text(d, ["发送", "发布"], timeout=0.6):
        pass
    elif click_first_matching_node(d, ["发送", "发布"], clickable_only=True, min_y=int(height * 0.75)):
        pass
    else:
        d.click(int(width * 0.93), int(height * 0.95))

    _wait_for_stable_ui(
        lambda: len(d(className="android.widget.EditText")) == 0
        or not (d(text="发送").exists or d(descriptionContains="发送").exists),
        timeout=1.2,
        interval=0.08,
    )
    return True


class XiaohongshuInteractionFlow:
    """可复用的小红书互动流程。"""

    def __init__(self, config: InteractionFlowConfig):
        _scope_config_targets_to_specs(config)
        self.config = config
        self.recorder = InteractionRunRecorder(config)
        self.d = None
        self.current_detail_author = ""
        self.current_content_type = "unknown"
        self.current_card_signature = ""
        self.current_note_index = 0
        self.current_target_user = ""
        self.current_matched_title_keyword = ""
        self.current_matched_target_spec_key = ""
        self.current_priority_blogger = ""
        self.current_search_keyword = ""
        self.current_search_plan_source_titles: Tuple[str, ...] = ()
        self.current_search_plan_source_spec_keys: Tuple[str, ...] = ()
        self.previous_search_results_signature = ""
        self.submitted_search_query_keys: set[str] = set()
        self.target_note_specs = _normalize_target_note_specs(self.config.target_note_specs)
        self.target_spec_processed_counts: Dict[str, int] = {
            str(spec.get("key") or ""): 0
            for spec in self.target_note_specs
            if str(spec.get("key") or "")
        }
        self.processed_card_signatures: set[str] = set()
        self.priority_blogger_processed_card_signatures: set[str] = set()
        self.target_card_open_failure_counts: Dict[str, int] = {}
        self.runtime_failed_target_spec_keys: set[str] = set()
        self.runtime_failed_target_titles: set[str] = set()
        self.partial_action_failed_target_spec_keys: set[str] = set()
        self.rejected_card_signatures: set[str] = set()
        self.target_processed_counts: Dict[str, int] = {
            user: 0 for user in (self.config.target_users or [])
        }
        self.target_title_processed_counts: Dict[str, int] = {
            title: 0 for title in (self.config.target_note_title_keywords or [])
        }
        self.target_search_plans = _build_target_search_plans(
            self.config.keyword,
            self.config.target_users,
            self.config.target_note_title_keywords,
            self.target_note_specs,
            allow_title_search_fallback=self.config.allow_title_search_fallback,
        )
        self.target_search_keywords = [plan.query for plan in self.target_search_plans]
        self.comment_pool = list(self.config.comment_pool or ([self.config.comment] if self.config.comment else []))
        self.comment_pool_by_target_spec_key: Dict[str, List[str]] = {}
        for spec in self.target_note_specs:
            spec_key = str(spec.get("key") or "").strip()
            spec_comments = [
                str(item or "").strip()
                for item in (spec.get("comment_pool") or [])
                if str(item or "").strip()
            ]
            if spec_key and spec_comments:
                self.comment_pool_by_target_spec_key[spec_key] = list(dict.fromkeys(spec_comments))
        self.comment_pool_cursors_by_target_spec_key: Dict[str, int] = {}
        self.used_comment_texts: set[str] = set()
        configured_max_comments = self.config.max_comments
        if configured_max_comments is not None:
            self.max_comments = max(0, int(configured_max_comments))
        else:
            default_max_comments = len(self.comment_pool)
            if self.comment_pool:
                if self.target_note_specs:
                    default_max_comments = max(default_max_comments, len(self.target_note_specs))
                elif self.config.target_users:
                    required_hits = max(1, int(self.config.target_notes_per_user or 1))
                    default_max_comments = max(default_max_comments, len(self.config.target_users) * required_hits)
                elif self.config.target_note_title_keywords:
                    default_max_comments = max(default_max_comments, len(self.config.target_note_title_keywords))
            self.max_comments = default_max_comments
        self.comments_sent_count = 0
        self.comment_cursor = 0
        self.current_comment_text = ""

    def _step_result_data(self, result: Any) -> Dict[str, Any]:
        if isinstance(result, dict):
            return result
        return {}

    @staticmethod
    def _is_transient_device_error(error: BaseException | str) -> bool:
        normalized = str(error or "").strip().lower()
        if not normalized:
            return False
        markers = [
            "adberror",
            "closed",
            "device offline",
            "remote end closed connection without response",
            "connection aborted",
            "connection reset",
            "broken pipe",
            "uiautomator quit unexpectedly",
            "jsonrpc",
            "httpconnectionpool",
            "max retries exceeded",
        ]
        return any(marker in normalized for marker in markers)

    @staticmethod
    def _step_supports_device_retry(step: str) -> bool:
        retryable_markers = [
            "connect_device",
            "start_xiaohongshu",
            "submit_search",
            "activate_search_keyword",
            "ensure_search_results",
            "resubmit_search",
            "switch_search_results",
            "recover_empty_search_results",
            "recover_search_context_drift",
            "open_search_result_note",
            "browse_note",
            "like_note",
            "collect_note",
            "return_to_search_results",
        ]
        return any(marker in str(step or "") for marker in retryable_markers)

    def _recover_device_session(self, *, step: str, error: str) -> bool:
        self.recorder.emit_action(
            "device_session_recovering",
            step=step,
            error=error,
            adb_device=self.config.adb_device,
            current_search_keyword=self.current_search_keyword or self.config.keyword,
        )
        try:
            self.d, _ = connect_device(self.config.cloud_ip, self.config.adb_port)
            current = self.d.app_current() or {}
            current_package = str(current.get("package") or "").strip()
            if current_package != "com.xingin.xhs":
                start_xiaohongshu(self.d, force_restart=False)
            ensure_hierarchy_ready(self.d, expected_package="com.xingin.xhs")
            handle_system_dialogs(self.d, timeout=3)
            _clear_transient_overlays(self.d)
            current = self.d.app_current() or {}
            self.recorder.emit_action(
                "device_session_recovered",
                step=step,
                adb_device=self.config.adb_device,
                package=current.get("package"),
                activity=current.get("activity"),
            )
            return True
        except Exception as recovery_exc:
            self.recorder.emit_action(
                "device_session_recovery_failed",
                step=step,
                adb_device=self.config.adb_device,
                error=str(recovery_exc),
            )
            return False

    def _raise_if_security_restricted(self, *, step: str) -> None:
        if not self.d:
            return
        current = self.d.app_current() or {}
        current_package = str(current.get("package") or "").strip()
        if current_package != "com.xingin.xhs":
            return
        if not _is_security_restriction_page(self.d):
            return
        self.recorder.emit_action(
            "security_restriction_detected",
            step=step,
            adb_device=self.config.adb_device,
            package=current_package,
            activity=current.get("activity"),
            current_search_keyword=self.current_search_keyword or self.config.keyword,
            current_target_user=self.current_target_user,
            current_matched_title_keyword=self.current_matched_title_keyword,
            proxy_ip=self.config.cloud_ip,
        )
        raise RuntimeError("检测到小红书安全限制页面，需立即停止当前账号并更换IP")

    def _remaining_target_spec_keys(self) -> list[str]:
        return [
            str(spec.get("key") or "")
            for spec in self.target_note_specs
            if str(spec.get("key") or "")
            and self.target_spec_processed_counts.get(str(spec.get("key") or ""), 0) < 1
        ]

    def _all_target_specs_completed(self) -> bool:
        if not self.target_note_specs:
            return True
        return not self._remaining_target_spec_keys()

    def _run_step(
        self,
        step: str,
        action,
        *,
        raise_on_false: bool = True,
        false_status: str = "failed",
        **context: Any,
    ) -> Any:
        token = self.recorder.start_step(step, **context)
        try:
            self._raise_if_security_restricted(step=step)
            result = action()
            self._raise_if_security_restricted(step=step)
            if result is False:
                self.recorder.finish_step(token, status=false_status)
                if raise_on_false:
                    raise RuntimeError(f"{step} 执行失败")
                return False

            self.recorder.finish_step(token, status="success", **self._step_result_data(result))
            return result
        except Exception as exc:
            if self._step_supports_device_retry(step) and self._is_transient_device_error(exc):
                recovered = self._recover_device_session(step=step, error=str(exc))
                if recovered:
                    try:
                        # 设备重连后必须先重查账号安全限制，
                        # 不能在风控页上重放搜索或互动。
                        self._raise_if_security_restricted(step=step)
                        result = action()
                        self._raise_if_security_restricted(step=step)
                        if result is False:
                            self.recorder.finish_step(
                                token,
                                status=false_status,
                                recovered_after_error=str(exc),
                            )
                            if raise_on_false:
                                raise RuntimeError(f"{step} 执行失败")
                            return False
                        self.recorder.finish_step(
                            token,
                            status="success",
                            recovered_after_error=str(exc),
                            retried_after_device_recovery=True,
                            **self._step_result_data(result),
                        )
                        return result
                    except Exception as retry_exc:
                        self.recorder.finish_step(
                            token,
                            status="error",
                            error=str(retry_exc),
                            recovered_after_error=str(exc),
                        )
                        raise
            self.recorder.finish_step(token, status="error", error=str(exc))
            raise

    def _all_target_users_completed(self) -> bool:
        if not self.config.target_users:
            return True
        required_hits = max(1, int(self.config.target_notes_per_user or 1))
        return all(
            self.target_processed_counts.get(user, 0) >= required_hits
            for user in self.config.target_users
        )

    def _remaining_target_users(self) -> list[str]:
        if not self.config.target_users:
            return []
        required_hits = max(1, int(self.config.target_notes_per_user or 1))
        return [
            user
            for user in self.config.target_users
            if self.target_processed_counts.get(user, 0) < required_hits
        ]

    def _all_target_titles_completed(self) -> bool:
        if not self.config.target_note_title_keywords:
            return True
        return all(
            self.target_title_processed_counts.get(title, 0) > 0
            for title in self.config.target_note_title_keywords
        )

    def _remaining_target_titles(self) -> list[str]:
        if self.target_note_specs:
            remaining_spec_keys = set(self._remaining_target_spec_keys())
            titles: list[str] = []
            seen_title_keys: set[str] = set()
            for spec in self.target_note_specs:
                if str(spec.get("key") or "") not in remaining_spec_keys:
                    continue
                for title in spec.get("note_title_keywords") or []:
                    title = str(title or "").strip()
                    title_key = _normalize_search_query_text(title)
                    if not title or not title_key or title_key in seen_title_keys:
                        continue
                    seen_title_keys.add(title_key)
                    titles.append(title)
            return titles
        if not self.config.target_note_title_keywords:
            return []
        return [
            title
            for title in self.config.target_note_title_keywords
            if self.target_title_processed_counts.get(title, 0) <= 0
        ]

    def _search_plan_targets_remaining(
        self,
        search_plan: SearchKeywordPlan,
        *,
        remaining_titles: set[str],
        remaining_spec_keys: set[str],
    ) -> bool:
        exhausted_keys = getattr(self, "exhausted_search_query_keys", set()) or set()
        if _search_plan_state_key(search_plan) in exhausted_keys:
            return False
        if search_plan.mode == "keyword":
            return True
        source_spec_keys = {
            str(key or "").strip()
            for key in getattr(search_plan, "source_spec_keys", ()) or ()
            if str(key or "").strip()
        }
        if source_spec_keys:
            return bool(source_spec_keys & remaining_spec_keys)
        source_titles = [
            str(title or "").strip()
            for title in getattr(search_plan, "source_titles", ()) or ()
            if str(title or "").strip()
        ]
        if not source_titles:
            return True
        remaining_title_keys = {_normalize_identity_text(title) for title in remaining_titles}
        return any(_normalize_identity_text(title) in remaining_title_keys for title in source_titles)

    def _all_search_requirements_completed(self) -> bool:
        if self.target_note_specs:
            return self._all_target_specs_completed()
        has_target_users = bool(self.config.target_users)
        has_target_titles = bool(self.config.target_note_title_keywords)
        if has_target_users:
            return self._all_target_users_completed()
        if has_target_titles:
            return self._all_target_titles_completed()
        return False

    def _all_search_expansion_targets_completed(self) -> bool:
        if self.target_note_specs:
            return self._all_target_specs_completed()
        has_target_users = bool(self.config.target_users)
        has_target_titles = bool(self.config.target_note_title_keywords)
        if has_target_users and has_target_titles:
            return self._all_target_users_completed() and self._all_target_titles_completed()
        return self._all_search_requirements_completed()

    def _pick_next_comment_text(self) -> str | None:
        if self.comments_sent_count >= self.max_comments:
            return None

        def _remember(comment: str) -> str:
            if comment:
                self.used_comment_texts.add(comment)
            return comment

        spec_key = str(getattr(self, "current_matched_target_spec_key", "") or "").strip()
        spec_comment_pool = [
            str(item or "").strip()
            for item in self.comment_pool_by_target_spec_key.get(spec_key, [])
            if str(item or "").strip()
        ] if spec_key else []
        if spec_comment_pool:
            cursor = self.comment_pool_cursors_by_target_spec_key.get(spec_key, 0)
            for offset in range(len(spec_comment_pool)):
                index = (cursor + offset) % len(spec_comment_pool)
                comment = spec_comment_pool[index]
                if comment not in self.used_comment_texts:
                    self.comment_pool_cursors_by_target_spec_key[spec_key] = (index + 1) % len(spec_comment_pool)
                    return _remember(comment)
            comment = spec_comment_pool[cursor % len(spec_comment_pool)]
            self.comment_pool_cursors_by_target_spec_key[spec_key] = (cursor + 1) % len(spec_comment_pool)
            return _remember(comment)

        if self.target_note_specs:
            return None

        comment_pool = [str(item or "").strip() for item in (self.comment_pool or []) if str(item or "").strip()]
        if not comment_pool:
            return None

        for offset in range(len(comment_pool)):
            index = (self.comment_cursor + offset) % len(comment_pool)
            comment = comment_pool[index]
            if comment not in self.used_comment_texts:
                self.comment_cursor = (index + 1) % len(comment_pool)
                return _remember(comment)

        comment = comment_pool[self.comment_cursor % len(comment_pool)]
        self.comment_cursor = (self.comment_cursor + 1) % len(comment_pool)
        return _remember(comment)

    def _mark_comment_sent(self) -> None:
        self.comments_sent_count += 1

    def _find_next_target_card(self, search_attempt: int) -> SearchResultCard | None:
        xml_text, used_compressed_hierarchy = _dump_search_hierarchy(self.d)
        entries = extract_text_entries(xml_text)
        cards = _collect_note_cards(
            self.d,
            target_users=self.config.target_users,
            own_identities=self.config.own_identities,
            search_keyword=self.config.keyword,
            target_note_title_keywords=self.config.target_note_title_keywords,
            target_note_specs=self.target_note_specs,
            xml_text=xml_text,
            entries=entries,
        )
        hint_cards = _collect_target_hint_cards(
            self.d,
            target_users=self.config.target_users,
            target_note_title_keywords=self.config.target_note_title_keywords,
            target_note_specs=self.target_note_specs,
            own_identities=self.config.own_identities,
            search_keyword=self.config.keyword,
            existing_cards=cards,
            xml_text=xml_text,
            entries=entries,
        )
        if used_compressed_hierarchy and not cards and not hint_cards:
            xml_text = self.d.dump_hierarchy()
            used_compressed_hierarchy = False
            entries = extract_text_entries(xml_text)
            cards = _collect_note_cards(
                self.d,
                target_users=self.config.target_users,
                own_identities=self.config.own_identities,
                search_keyword=self.config.keyword,
                target_note_title_keywords=self.config.target_note_title_keywords,
                target_note_specs=self.target_note_specs,
                xml_text=xml_text,
                entries=entries,
            )
            hint_cards = _collect_target_hint_cards(
                self.d,
                target_users=self.config.target_users,
                target_note_title_keywords=self.config.target_note_title_keywords,
                target_note_specs=self.target_note_specs,
                own_identities=self.config.own_identities,
                search_keyword=self.config.keyword,
                existing_cards=cards,
                xml_text=xml_text,
                entries=entries,
            )
        if hint_cards:
            cards = sorted([*hint_cards, *cards], key=lambda item: (item.bounds[1], item.bounds[0]))
        remaining_user_cards: List[SearchResultCard] = []
        remaining_user_title_cards: List[SearchResultCard] = []
        expansion_title_cards: List[SearchResultCard] = []
        repeat_cards: List[SearchResultCard] = []
        duplicate_repeat_cards: List[SearchResultCard] = []
        title_keywords = list(self.config.target_note_title_keywords or [])
        has_target_users = bool(self.config.target_users)
        remaining_users = set(self._remaining_target_users())
        remaining_titles = set(self._remaining_target_titles())
        target_specs = list(getattr(self, "target_note_specs", []) or [])
        remaining_spec_keys = set(self._remaining_target_spec_keys()) if target_specs else set()
        active_source_spec_keys = {
            str(key or "").strip()
            for key in (getattr(self, "current_search_plan_source_spec_keys", ()) or ())
            if str(key or "").strip()
        }
        if active_source_spec_keys and remaining_spec_keys:
            remaining_spec_keys &= active_source_spec_keys
        remaining_spec_cards: List[SearchResultCard] = []
        priority_blogger_cards: List[SearchResultCard] = []
        visible_target_user_cards = 0
        visible_target_title_cards = 0
        visible_target_spec_cards = 0
        skipped_duplicate_target_cards = 0
        skipped_rejected_target_cards = 0

        active_source_title_keys = {
            _normalize_identity_text(title)
            for title in (getattr(self, "current_search_plan_source_titles", ()) or ())
            if _normalize_identity_text(title)
        }

        def _card_priority(card: SearchResultCard) -> tuple[int, int, int, int, int, int]:
            target_user = card.matched_target_user or card.author
            processed_count = self.target_processed_counts.get(target_user, 0)
            required_hits = max(1, int(self.config.target_notes_per_user or 1))
            remaining_user_rank = 0 if target_user and processed_count < required_hits else 1
            matched_title_key = _normalize_identity_text(card.matched_title_keyword or "")
            source_title_rank = (
                0
                if active_source_title_keys and matched_title_key in active_source_title_keys
                else 1 if active_source_title_keys else 0
            )
            normalized_keyword = _normalize_identity_text(self.config.keyword or "")
            normalized_target = _normalize_identity_text(target_user or "")
            generic_project_rank = 1 if normalized_keyword and normalized_target == normalized_keyword and len(self.config.target_users or []) > 1 else 0
            return (
                source_title_rank,
                remaining_user_rank,
                generic_project_rank,
                processed_count,
                card.bounds[1],
                card.bounds[0],
            )

        for card in cards:
            card.matched_priority_blogger = _match_priority_blogger(
                card.author,
                self.config.priority_blogger_whitelist,
            )
            matched_title_keyword = None
            if title_keywords:
                matched_title_keyword = _match_target_note_title(card.title, title_keywords)
                if matched_title_keyword:
                    card.matched_title_keyword = matched_title_keyword

            if card.matched_priority_blogger:
                target_user = card.matched_target_user or card.author
            elif has_target_users:
                if not card.matched_target_user:
                    continue
                target_user = card.matched_target_user
            else:
                if title_keywords and not matched_title_keyword:
                    continue
                target_user = card.author

            if card.matched_target_user:
                visible_target_user_cards += 1
            if matched_title_keyword:
                visible_target_title_cards += 1

            matched_spec = _match_target_note_spec(
                author=card.author,
                title=card.title,
                specs=target_specs,
                search_keyword=self.config.keyword,
                remaining_keys=remaining_spec_keys,
            ) if target_specs else None
            if matched_spec:
                card.matched_target_user = matched_spec.get("target_user") or card.matched_target_user
                card.matched_title_keyword = matched_spec.get("title_keyword") or card.matched_title_keyword
                card.matched_target_spec_key = matched_spec.get("key") or ""
                visible_target_spec_cards += 1

            card_signature = _build_card_signature(card)
            if (
                card.matched_priority_blogger
                and card_signature in self.priority_blogger_processed_card_signatures
            ):
                continue
            if card_signature in self.processed_card_signatures:
                if card.matched_target_user or matched_title_keyword or matched_spec:
                    skipped_duplicate_target_cards += 1
                    duplicate_repeat_cards.append(card)
                continue
            if card_signature in self.rejected_card_signatures:
                if card.matched_target_user or matched_title_keyword or matched_spec:
                    skipped_rejected_target_cards += 1
                continue

            if card.matched_priority_blogger:
                priority_blogger_cards.append(card)
                continue

            if target_specs:
                if matched_spec:
                    remaining_spec_cards.append(card)
                continue

            if has_target_users:
                if target_user in remaining_users:
                    if matched_title_keyword and self.target_title_processed_counts.get(matched_title_keyword, 0) <= 0:
                        remaining_user_title_cards.append(card)
                        continue
                    remaining_user_cards.append(card)
                    continue
                if matched_title_keyword and self.target_title_processed_counts.get(matched_title_keyword, 0) <= 0:
                    expansion_title_cards.append(card)
                    continue
                repeat_cards.append(card)
                continue

            if matched_title_keyword and self.target_title_processed_counts.get(matched_title_keyword, 0) <= 0:
                expansion_title_cards.append(card)
                continue
            if matched_title_keyword and matched_title_keyword in remaining_titles:
                remaining_user_cards.append(card)
                continue
            repeat_cards.append(card)

        self.recorder.emit_action(
            "search_result_target_scan",
            attempt=search_attempt,
            compressed_hierarchy=used_compressed_hierarchy,
            visible_cards=len(cards),
            matched_cards=len(remaining_spec_cards) + len(remaining_user_title_cards) + len(remaining_user_cards) + len(expansion_title_cards) + len(repeat_cards),
            visible_card_samples=[
                {
                    "author": card.author,
                    "title": card.title[:60],
                    "matched_target_user": card.matched_target_user,
                    "matched_title_keyword": card.matched_title_keyword,
                    "matched_target_spec_key": card.matched_target_spec_key,
                }
                for card in cards[:3]
            ],
            target_users=list(self.config.target_users or []),
            target_note_title_keywords=title_keywords,
            random_mode=(not has_target_users and not title_keywords),
            title_only_mode=(not has_target_users and bool(title_keywords)),
            processed_target_counts=self.target_processed_counts,
            processed_target_title_counts=self.target_title_processed_counts,
            visible_target_user_cards=visible_target_user_cards,
            visible_target_title_cards=visible_target_title_cards,
            visible_target_spec_cards=visible_target_spec_cards,
            hint_cards=len(hint_cards),
            skipped_duplicate_target_cards=skipped_duplicate_target_cards,
            skipped_rejected_target_cards=skipped_rejected_target_cards,
            duplicate_repeat_target_cards=len(duplicate_repeat_cards),
            target_users_seen=[
                user for user in (self.config.target_users or [])
                if self.target_processed_counts.get(user, 0) > 0
            ],
            remaining_target_users=self._remaining_target_users(),
            matched_title_cards=len(remaining_user_title_cards) + len(expansion_title_cards),
            remaining_target_title_keywords=[
                title for title in title_keywords
                if self.target_title_processed_counts.get(title, 0) <= 0
            ],
            remaining_target_spec_keys=list(remaining_spec_keys),
            active_source_titles=list(getattr(self, "current_search_plan_source_titles", ()) or []),
            active_source_spec_keys=list(active_source_spec_keys),
            priority_blogger_whitelist=list(self.config.priority_blogger_whitelist or []),
            visible_priority_blogger_cards=len(priority_blogger_cards),
            current_source_title_cards=len([
                card for card in remaining_spec_cards + remaining_user_title_cards + expansion_title_cards
                if _normalize_identity_text(card.matched_title_keyword or "") in active_source_title_keys
            ]),
        )

        if priority_blogger_cards:
            return sorted(priority_blogger_cards, key=lambda item: (item.bounds[1], item.bounds[0]))[0]
        if self._all_search_requirements_completed():
            return None
        if remaining_spec_cards:
            return sorted(remaining_spec_cards, key=_card_priority)[0]
        if remaining_user_title_cards:
            return sorted(remaining_user_title_cards, key=_card_priority)[0]
        if remaining_user_cards:
            return sorted(remaining_user_cards, key=_card_priority)[0]
        if expansion_title_cards:
            return sorted(expansion_title_cards, key=_card_priority)[0]
        if repeat_cards and not target_specs and not has_target_users:
            return sorted(repeat_cards, key=_card_priority)[0]
        if duplicate_repeat_cards and search_attempt >= 1 and not target_specs and not has_target_users:
            return sorted(duplicate_repeat_cards, key=_card_priority)[0]

        return None

    def _open_specific_target_card_step(self, card: SearchResultCard, candidate_index: int) -> Dict[str, Any] | bool:
        result = _open_specific_search_result_card(
            self.d,
            card,
            target_users=self.config.target_users,
            priority_blogger_whitelist=self.config.priority_blogger_whitelist,
            own_identities=self.config.own_identities,
            search_keyword=self.config.keyword,
            target_note_specs=self.target_note_specs,
            recorder=self.recorder,
            candidate_index=candidate_index,
            rejected_card_signatures=self.rejected_card_signatures,
        )
        if not result:
            return False

        self.current_detail_author = result.get("detail_author", "") or ""
        self.current_content_type = result.get("content_type", "unknown") or "unknown"
        self.current_card_signature = result.get("card_signature", "") or _build_card_signature(card)
        self.current_target_user = result.get("matched_target_user", "") or card.matched_target_user or ""
        self.current_matched_title_keyword = result.get("matched_title_keyword", "") or card.matched_title_keyword or ""
        self.current_matched_target_spec_key = result.get("matched_target_spec_key", "") or card.matched_target_spec_key or ""
        self.current_priority_blogger = result.get("priority_blogger", "") or ""
        return result

    def _return_to_search_results_step(
        self,
        *,
        deadline_timestamp: float | None = None,
    ) -> Dict[str, Any] | bool:
        expected_keyword = (
            str(self.current_search_keyword or "").strip()
            or str(self.config.keyword or "").strip()
        )
        result = _return_to_search_results(
            self.d,
            expected_keyword,
            allow_home_recovery=not self._has_target_note_requirements(),
            allow_submit_recovery=not self._has_target_note_requirements(),
            deadline_timestamp=deadline_timestamp,
        )
        if not result:
            return False
        _human_pause(0.08, 0.03)
        return result

    def _has_target_note_requirements(self) -> bool:
        return bool(
            (self.config.target_users or [])
            or (self.config.target_note_title_keywords or [])
            or (self.target_note_specs or [])
        )

    def _claim_target_search_submission(self, search_keyword: str) -> bool:
        """Block only queries that already reached a verified results page."""
        if not self._has_target_note_requirements():
            return True
        query_key = _normalize_search_query_text(search_keyword)
        if not query_key:
            return False
        submitted_keys = getattr(self, "submitted_search_query_keys", set()) or set()
        if query_key in submitted_keys:
            self.recorder.emit_action(
                "search_query_duplicate_submit_blocked",
                search_keyword=search_keyword,
                reason="该搜索词已成功进入过结果页，本轮不重复搜索",
            )
            return False
        return True

    def _mark_target_search_query_active(self, search_keyword: str) -> None:
        if not self._has_target_note_requirements():
            return
        query_key = _normalize_search_query_text(search_keyword)
        if query_key:
            self.submitted_search_query_keys.add(query_key)

    def _target_search_results_match(self, search_keyword: str) -> bool:
        if not self._has_target_note_requirements():
            return False
        try:
            return bool(_search_results_match_keyword(self.d, search_keyword))
        except Exception:
            return False

    def _resubmit_search_step(
        self,
        search_keyword: str,
        *,
        allow_home_recovery: bool | None = None,
        allow_home_entry: bool | None = None,
        deadline_timestamp: float | None = None,
    ) -> Dict[str, Any] | bool:
        if self._target_search_results_match(search_keyword):
            self.current_search_keyword = search_keyword
            self._mark_target_search_query_active(search_keyword)
            self.recorder.emit_action(
                "search_query_results_reused_without_submit",
                search_keyword=search_keyword,
            )
            return {
                "search_keyword": search_keyword,
                "reused": True,
            }

        if not self._claim_target_search_submission(search_keyword):
            return False
        if allow_home_recovery is None:
            allow_home_recovery = not self._has_target_note_requirements()
        if allow_home_entry is None:
            allow_home_entry = allow_home_recovery
        if deadline_timestamp is None:
            deadline_timestamp = time.time() + 65.0

        previous_search_keyword = str(getattr(self, "current_search_keyword", "") or "").strip()
        previous_signature = ""
        if (
            previous_search_keyword
            and previous_search_keyword != str(search_keyword or "").strip()
            and _is_search_results_page(self.d)
        ):
            previous_signature = _visible_search_cards_signature(self.d)

        used_restore = False
        late_confirmed = False
        submit_succeeded = _submit_search(
            self.d,
            search_keyword,
            allow_home_recovery=allow_home_recovery,
            allow_home_entry=allow_home_entry,
            deadline_timestamp=deadline_timestamp,
        )
        if (
            not submit_succeeded
            and self._has_target_note_requirements()
            and _search_results_match_keyword_after_submit(self.d, search_keyword)
        ):
            submit_succeeded = True
            late_confirmed = True
            self.recorder.emit_action(
                "search_keyword_submit_late_confirmed",
                search_keyword=search_keyword,
            )

        if not submit_succeeded:
            if self._has_target_note_requirements():
                try:
                    current = self.d.app_current() or {}
                except Exception:
                    current = {}
                try:
                    is_results_page = bool(_is_search_results_page(self.d))
                    is_input_page = bool(_is_search_input_page(self.d))
                    header_keyword = (
                        _extract_search_results_header_keyword(self.d)
                        if is_results_page
                        else ""
                    )
                except Exception:
                    is_results_page = False
                    is_input_page = False
                    header_keyword = ""
                self.recorder.emit_action(
                    "target_search_submit_failed_diagnostics",
                    search_keyword=search_keyword,
                    package=current.get("package"),
                    activity=current.get("activity"),
                    is_search_results_page=is_results_page,
                    is_search_input_page=is_input_page,
                    header_keyword=header_keyword,
                    security_restriction=bool(_is_security_restriction_page(self.d)),
                )
                return False

            used_restore = True
            _restore_xhs_from_external_context(
                self.d,
                search_keyword,
                allow_home_recovery=allow_home_recovery,
                deadline_timestamp=deadline_timestamp,
            )
            handle_system_dialogs(self.d, timeout=2)
            _clear_transient_overlays(self.d)
            if not _submit_search(
                self.d,
                search_keyword,
                allow_home_recovery=allow_home_recovery,
                allow_home_entry=allow_home_recovery,
                deadline_timestamp=deadline_timestamp,
            ):
                return False

        if not _ensure_search_results_note_tab_ready(
            self.d,
            search_keyword,
            allow_home_recovery=allow_home_recovery,
            allow_submit_recovery=not self._has_target_note_requirements(),
            switch_note_tab=not self._has_target_note_requirements(),
            deadline_timestamp=deadline_timestamp,
        ):
            return False

        self.current_search_keyword = search_keyword
        self._mark_target_search_query_active(search_keyword)
        self.previous_search_results_signature = previous_signature
        self.rejected_card_signatures.clear()
        self.recorder.emit_action(
            "search_keyword_resubmitted",
            search_keyword=search_keyword,
            used_restore=used_restore,
            late_confirmed=late_confirmed,
            previous_visible_signature=bool(previous_signature),
        )
        _human_pause(0.08, 0.03)
        return {
            "search_keyword": search_keyword,
            "used_restore": used_restore,
            "late_confirmed": late_confirmed,
        }

    def _switch_search_results_to_all_latest_step(self, search_keyword: str) -> Dict[str, Any] | bool:
        # 固定养号规则：主搜索词始终扫描默认结果，不切换「最新」。
        # 保留方法是为了兼容旧调用点，但它不再产生页面操作。
        self.recorder.emit_action(
            "search_results_latest_mode_skipped",
            search_keyword=search_keyword,
            reason="固定养号规则禁止切换最新",
        )
        return False

    def _recover_empty_search_results_step(
        self,
        search_keyword: str,
        *,
        latest_mode_enabled: bool = False,
        consecutive_empty_scans: int = 0,
        elapsed_seconds: float = 0.0,
    ) -> Dict[str, Any] | bool:
        latest_applied = False
        mode = "resubmit_search"
        is_profile_page = _is_any_profile_page(self.d)
        is_profile_search_input = _is_profile_search_input_page(self.d)
        recovery_context = {
            "search_keyword": search_keyword,
            "consecutive_empty_scans": consecutive_empty_scans,
            "elapsed_seconds": round(elapsed_seconds, 3),
            "package": (self.d.app_current() or {}).get("package"),
            "activity": (self.d.app_current() or {}).get("activity"),
            "is_search_results_page": _is_search_results_page(self.d),
            "is_search_input_page": _is_search_input_page(self.d),
            "is_home_feed_page": _is_home_feed_page(self.d),
            "is_profile_page": is_profile_page,
            "is_profile_search_input_page": is_profile_search_input,
        }
        if (is_profile_page or is_profile_search_input) and not recovery_context["is_search_results_page"]:
            profile_return_result = _return_to_search_results(
                self.d,
                search_keyword,
                allow_home_recovery=not self._has_target_note_requirements(),
            )
            if profile_return_result:
                mode = str(profile_return_result.get("recovery_method") or "back_to_search")
                latest_followup = (
                    self._switch_search_results_to_all_latest_step(search_keyword)
                    if (not latest_mode_enabled) and _is_search_results_page(self.d)
                    else False
                )
                latest_applied = bool(latest_followup)
                self.recorder.emit_action(
                    "search_results_empty_recovery",
                    mode=mode,
                    latest_mode_enabled=latest_applied,
                    **recovery_context,
                )
                return {
                    "search_keyword": search_keyword,
                    "mode": mode,
                    "latest_mode_enabled": latest_applied,
                }

        if not latest_mode_enabled:
            latest_result = self._switch_search_results_to_all_latest_step(search_keyword)
            if latest_result:
                latest_applied = True
                mode = "all_latest"
                self.recorder.emit_action(
                    "search_results_empty_recovery",
                    mode=mode,
                    latest_mode_enabled=True,
                    **recovery_context,
                )
                return {
                    "search_keyword": search_keyword,
                    "mode": mode,
                    "latest_mode_enabled": True,
                }

        if self._resubmit_search_step(search_keyword):
            latest_followup = (
                self._switch_search_results_to_all_latest_step(search_keyword)
                if not latest_mode_enabled
                else False
            )
            latest_applied = bool(latest_followup)
            self.recorder.emit_action(
                "search_results_empty_recovery",
                mode=mode,
                latest_mode_enabled=latest_applied,
                **recovery_context,
            )
            return {
                "search_keyword": search_keyword,
                "mode": mode,
                "latest_mode_enabled": latest_applied,
            }

        if (not self._has_target_note_requirements()) and _return_to_home_for_search_recovery(self.d):
            if self._resubmit_search_step(search_keyword):
                mode = "return_home_resubmit"
                latest_followup = (
                    self._switch_search_results_to_all_latest_step(search_keyword)
                    if not latest_mode_enabled
                    else False
                )
                latest_applied = bool(latest_followup)
                self.recorder.emit_action(
                    "search_results_empty_recovery",
                    mode=mode,
                    latest_mode_enabled=latest_applied,
                    after_return_home=True,
                    **recovery_context,
                )
                return {
                    "search_keyword": search_keyword,
                    "mode": mode,
                    "latest_mode_enabled": latest_applied,
                }

        self.recorder.emit_action(
            "search_results_empty_recovery_failed",
            latest_mode_enabled=latest_applied,
            **recovery_context,
        )
        return False

    def _process_targeted_search_notes(self) -> Dict[str, Any] | bool:
        if not (self.config.target_users or self.config.target_note_title_keywords or self.target_note_specs):
            return False

        total_processed = 0
        total_interactions = 0
        if self._all_search_requirements_completed():
            self.recorder.emit_action(
                "skip_targeted_search_all_targets_already_completed",
                processed_target_counts=self.target_processed_counts,
                processed_target_title_counts=self.target_title_processed_counts,
                processed_target_spec_counts=self.target_spec_processed_counts,
            )
            return {
                "processed_notes": total_processed,
                "processed_target_counts": self.target_processed_counts,
                "processed_target_title_counts": self.target_title_processed_counts,
                "processed_target_spec_counts": self.target_spec_processed_counts,
                "comments_sent_count": self.comments_sent_count,
                "completed_all_targets": True,
            }

        for search_keyword_index, search_plan in enumerate(self.target_search_plans):
            if self._all_search_requirements_completed():
                self.recorder.emit_action(
                    "skip_remaining_search_queries_all_targets_completed",
                    search_keyword_index=search_keyword_index,
                    processed_target_counts=self.target_processed_counts,
                    processed_target_title_counts=self.target_title_processed_counts,
                    processed_target_spec_counts=self.target_spec_processed_counts,
                )
                break
            search_keyword = str(search_plan.query or "").strip()
            if not search_keyword:
                continue
            source_titles = [title for title in search_plan.source_titles if title]
            self.current_search_plan_source_titles = tuple(source_titles)
            self.current_search_plan_source_spec_keys = tuple(
                str(key or "").strip()
                for key in (getattr(search_plan, "source_spec_keys", ()) or ())
                if str(key or "").strip()
            )
            remaining_titles = set(self._remaining_target_titles())
            remaining_users = set(self._remaining_target_users())
            remaining_spec_keys = set(self._remaining_target_spec_keys())
            has_followup_search_plan = any(
                (
                    str(plan.query or "").strip()
                    and self._search_plan_targets_remaining(
                        plan,
                        remaining_titles=remaining_titles,
                        remaining_spec_keys=remaining_spec_keys,
                    )
                )
                for plan in self.target_search_plans[search_keyword_index + 1:]
            )
            if not self._search_plan_targets_remaining(
                search_plan,
                remaining_titles=remaining_titles,
                remaining_spec_keys=remaining_spec_keys,
            ):
                self.recorder.emit_action(
                    "skip_completed_title_search_query",
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    source_titles=source_titles,
                    source_spec_keys=list(getattr(search_plan, "source_spec_keys", ()) or []),
                    remaining_target_title_keywords=list(remaining_titles),
                    remaining_target_spec_keys=list(remaining_spec_keys),
                )
                continue
            if (
                search_keyword != self.current_search_keyword
                or not self._target_search_results_match(search_keyword)
            ):
                submit_deadline = (
                    time.time() + TITLE_SEARCH_SUBMIT_TIMEOUT_SECONDS
                    if search_plan.mode in {"title_short", "title_long"}
                    else None
                )
                allow_home_recovery = False
                allow_home_entry = bool(
                    search_plan.mode == "keyword"
                    and search_keyword_index == 0
                    and not self.current_search_keyword
                )
                search_result = self._run_step(
                    "submit_search_fallback",
                    lambda search_keyword=search_keyword, allow_home_recovery=allow_home_recovery, allow_home_entry=allow_home_entry, submit_deadline=submit_deadline: self._resubmit_search_step(
                        search_keyword,
                        allow_home_recovery=allow_home_recovery,
                        allow_home_entry=allow_home_entry,
                        deadline_timestamp=submit_deadline,
                    ),
                    raise_on_false=False,
                    false_status="skipped",
                    search_keyword=search_keyword,
                    search_keyword_index=search_keyword_index,
                    allow_home_recovery=allow_home_recovery,
                    allow_home_entry=allow_home_entry,
                )
                if not search_result:
                    if search_plan.mode == "keyword":
                        self.recorder.emit_action(
                            "main_search_submit_failed",
                            search_keyword=search_keyword,
                            reason="fatal_main_search_submit_failed",
                        )
                        return False
                    continue

            search_scrolls = 0
            search_started_at = time.monotonic()
            last_hit_at = search_started_at
            consecutive_empty_scans = 0
            consecutive_no_progress_scans = 0
            last_visible_signature = ""
            has_title_fallback = has_followup_search_plan and bool(
                self.config.target_note_title_keywords or self.target_note_specs
            )
            remaining_target_count = _count_remaining_search_targets(
                remaining_users=remaining_users,
                remaining_titles=remaining_titles,
                remaining_spec_keys=remaining_spec_keys,
            )
            query_pacing = _build_search_query_pacing(
                search_query_mode=search_plan.mode,
                search_max_scrolls=self.config.search_max_scrolls,
                has_title_fallback=has_title_fallback,
                remaining_target_count=remaining_target_count,
            )
            main_search_min_scrolls = query_pacing.main_search_min_scrolls
            max_scroll_budget = query_pacing.max_scroll_budget
            self.recorder.emit_action(
                "search_query_pacing",
                search_keyword=search_keyword,
                search_query_mode=search_plan.mode,
                profile=query_pacing.profile,
                remaining_target_count=remaining_target_count,
                has_title_fallback=has_title_fallback,
                main_search_min_scrolls=main_search_min_scrolls,
                main_search_max_scrolls=query_pacing.main_search_max_scrolls,
                main_search_no_progress_scans=query_pacing.main_search_no_progress_scans,
                title_search_min_scrolls=query_pacing.title_search_min_scrolls,
                title_search_no_progress_scans=query_pacing.title_search_no_progress_scans,
                max_scroll_budget=max_scroll_budget,
            )
            while search_scrolls <= max_scroll_budget:
                if self._all_search_requirements_completed():
                    break
                initial_results_not_current_query = False
                card = self._find_next_target_card(search_scrolls)
                if not card and search_scrolls == 0 and consecutive_empty_scans == 0:
                    settled_card: SearchResultCard | None = None

                    def _probe_initial_target_card() -> bool:
                        nonlocal settled_card
                        settled_card = self._find_next_target_card(search_scrolls)
                        return bool(settled_card)

                    previous_visible_signature = str(
                        getattr(self, "previous_search_results_signature", "") or ""
                    ).strip()
                    require_current_query_results = search_plan.mode in {"title_short", "title_long"}
                    expected_initial_texts = (
                        [search_keyword, *source_titles]
                        if require_current_query_results
                        else []
                    )
                    visible_cards_after_settle = _wait_for_initial_search_cards_settled(
                        self.d,
                        timeout=3.2 if previous_visible_signature else 1.1,
                        target_probe=_probe_initial_target_card,
                        previous_signature=previous_visible_signature,
                        require_new_signature=bool(previous_visible_signature),
                        expected_texts=expected_initial_texts,
                        # The submit step already verified the header. No target card on
                        # the first screen means scan forward, never resubmit this query.
                        require_expected_match=False,
                    )
                    initial_results_not_current_query = False
                    self.previous_search_results_signature = ""
                    self.recorder.emit_action(
                        "search_initial_cards_settled",
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        visible_cards=visible_cards_after_settle,
                        target_probe_hit=bool(settled_card),
                        waited_for_fresh_results=bool(previous_visible_signature),
                        waited_for_current_query=require_current_query_results,
                        current_query_results_ready=not initial_results_not_current_query,
                    )
                    card = settled_card or self._find_next_target_card(search_scrolls)
                if not card:
                    should_probe_top_clipped = (
                        search_scrolls == 0
                        and search_plan.mode in {"title_short", "title_long"}
                        and bool(getattr(self, "current_search_plan_source_spec_keys", ()) or ())
                    )
                    if initial_results_not_current_query or should_probe_top_clipped:
                        revealed_top_card = _reveal_top_clipped_target_card(
                            self.d,
                            target_note_specs=self.target_note_specs,
                            source_spec_keys=getattr(self, "current_search_plan_source_spec_keys", ()) or (),
                            search_keyword=self.config.keyword,
                        )
                        if revealed_top_card:
                            self.recorder.emit_action(
                                "search_top_clipped_target_revealed",
                                search_keyword=search_keyword,
                                search_query_mode=search_plan.mode,
                                reason=(
                                    "initial_results_not_current_query"
                                    if initial_results_not_current_query
                                    else "title_first_screen_no_card"
                                ),
                            )
                            card = self._find_next_target_card(search_scrolls)
                        if card:
                            initial_results_not_current_query = False
                    if card:
                        consecutive_empty_scans = 0
                        last_hit_at = time.monotonic()
                        continue
                    consecutive_empty_scans += 1
                    no_hit_elapsed = time.monotonic() - last_hit_at
                    visible_signature = _visible_search_cards_signature(self.d)
                    if visible_signature and visible_signature != last_visible_signature:
                        last_visible_signature = visible_signature
                        consecutive_no_progress_scans = 0
                    else:
                        consecutive_no_progress_scans += 1
                    transition = _search_query_progress_transition(
                        search_query_mode=search_plan.mode,
                        search_scrolls=search_scrolls,
                        consecutive_no_progress_scans=consecutive_no_progress_scans,
                        pacing=query_pacing,
                    )
                    if transition == "advance":
                        exhausted_keys = getattr(self, "exhausted_search_query_keys", set())
                        exhausted_keys.add(_search_plan_state_key(search_plan))
                        self.exhausted_search_query_keys = exhausted_keys
                        self.recorder.emit_action(
                            "search_query_exhausted",
                            search_keyword=search_keyword,
                            search_query_mode=search_plan.mode,
                            reason="finite_scan_progress_exhausted",
                            no_hit_elapsed_seconds=round(no_hit_elapsed, 3),
                            search_scrolls=search_scrolls,
                            consecutive_no_progress_scans=consecutive_no_progress_scans,
                        )
                        break
                    search_scrolls += 1
                    _short_search_result_scroll(
                        self.d,
                        index=search_scrolls,
                        search_keyword=search_keyword,
                        recorder=self.recorder,
                        speed_factor=getattr(self.config, "search_scroll_speed_factor", 2.2),
                    )
                    continue

                consecutive_empty_scans = 0
                last_hit_at = time.monotonic()
                note_index = total_interactions + 1
                self.current_note_index = note_index
                card_signature = _build_card_signature(card)
                target_user = card.matched_target_user or card.author

                open_result = self._run_step(
                    "open_search_result_note",
                    lambda card=card, candidate_index=note_index - 1: self._open_specific_target_card_step(card, candidate_index),
                    raise_on_false=False,
                    false_status="skipped",
                    note_index=note_index,
                    target_user=target_user,
                    search_keyword=search_keyword,
                    search_card_author=card.author,
                    search_card_title=card.title,
                    card_signature=card_signature,
                )
                if not open_result:
                    retryable_target_card = _is_high_confidence_target_card(card)
                    if card_signature and not retryable_target_card:
                        self.rejected_card_signatures.add(card_signature)
                    self.recorder.emit_action(
                        "target_card_open_failed",
                        note_index=note_index,
                        target_user=target_user,
                        search_keyword=search_keyword,
                        search_card_author=card.author,
                        search_card_title=card.title[:80],
                        card_signature=card_signature,
                        retryable_target_card=retryable_target_card,
                    )
                    if retryable_target_card:
                        consecutive_empty_scans = 0
                        last_hit_at = time.monotonic()
                    continue

                total_interactions = note_index
                priority_blogger = str(self.current_priority_blogger or "").strip()
                matched_required_note = bool(
                    self.current_target_user
                    or self.current_matched_title_keyword
                    or self.current_matched_target_spec_key
                )
                if matched_required_note:
                    total_processed += 1
                if self.config.follow_author and (not priority_blogger or matched_required_note):
                    self._run_step(
                        "follow_author",
                        self._follow_author_step,
                        note_index=note_index,
                        target_user=self.current_target_user,
                        search_keyword=search_keyword,
                    )
                else:
                    self.recorder.skip_step(
                        "follow_author",
                        "未启用关注作者",
                        note_index=note_index,
                        target_user=self.current_target_user,
                        search_keyword=search_keyword,
                    )

                self._run_step(
                    "browse_note",
                    self._browse_note_step,
                    note_index=note_index,
                    target_user=self.current_target_user,
                    search_keyword=search_keyword,
                    browse_seconds=self.config.browse_seconds,
                )

                should_skip_flip_images = bool(matched_required_note or priority_blogger)
                if (
                    self.config.image_swipes > 0
                    and not should_skip_flip_images
                    and not _is_non_note_content_type(self.current_content_type)
                ):
                    self._run_step(
                        "flip_images",
                        self._flip_images_step,
                        note_index=note_index,
                        target_user=self.current_target_user,
                        search_keyword=search_keyword,
                        requested_image_swipes=self.config.image_swipes,
                        content_type=self.current_content_type,
                    )

                like_result: Dict[str, Any] | bool = {"action_state": "skipped"}
                collect_result: Dict[str, Any] | bool = {"action_state": "skipped"}
                if not _is_non_note_content_type(self.current_content_type):
                    like_result = self._run_step(
                        "like_note",
                        self._like_note_step,
                        raise_on_false=False,
                        false_status="warning",
                        note_index=note_index,
                        target_user=self.current_target_user,
                        search_keyword=search_keyword,
                    )
                    collect_result = self._run_step(
                        "collect_note",
                        self._collect_note_step,
                        raise_on_false=False,
                        false_status="warning",
                        note_index=note_index,
                        target_user=self.current_target_user,
                        search_keyword=search_keyword,
                    )
                    if priority_blogger:
                        self.recorder.emit_priority_blogger_action(
                            "like",
                            source="search_results",
                            priority_blogger=priority_blogger,
                            action_state=(like_result or {}).get("action_state") if isinstance(like_result, dict) else "failed",
                        )
                        self.recorder.emit_priority_blogger_action(
                            "collect",
                            source="search_results",
                            priority_blogger=priority_blogger,
                            action_state=(collect_result or {}).get("action_state") if isinstance(collect_result, dict) else "failed",
                        )

                self.current_comment_text = (
                    self._pick_next_comment_text()
                    if not priority_blogger or matched_required_note
                    else ""
                ) or ""
                if self.current_comment_text and not _is_non_note_content_type(self.current_content_type):
                    self._run_step(
                        "comment_note",
                        self._comment_note_step,
                        note_index=note_index,
                        target_user=self.current_target_user,
                        search_keyword=search_keyword,
                        comment=self.current_comment_text,
                        comment_length=len(self.current_comment_text),
                    )

                return_result = self._run_step(
                    "return_to_search_results",
                    self._return_to_search_results_step,
                    note_index=note_index,
                    target_user=self.current_target_user,
                    search_keyword=search_keyword,
                )
                if not return_result:
                    return False

                required_actions_confirmed = bool(
                    _note_action_is_confirmed(like_result)
                    and _note_action_is_confirmed(collect_result)
                )
                if not required_actions_confirmed:
                    incomplete_signature = self.current_card_signature or card_signature
                    if incomplete_signature:
                        self.rejected_card_signatures.add(incomplete_signature)
                    partial_spec_key = str(self.current_matched_target_spec_key or "").strip()
                    if partial_spec_key:
                        self.partial_action_failed_target_spec_keys.add(partial_spec_key)
                    self.recorder.emit_action(
                        (
                            "target_note_partial_action_failed"
                            if matched_required_note
                            else "priority_blogger_note_partial_action_failed"
                        ),
                        completion_status="partial_action_failed",
                        note_index=note_index,
                        target_user=self.current_target_user,
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        detail_author=self.current_detail_author,
                        content_type=self.current_content_type,
                        matched_title_keyword=self.current_matched_title_keyword,
                        matched_target_spec_key=partial_spec_key,
                        priority_blogger=priority_blogger,
                        like_action_state=(
                            (like_result or {}).get("action_state")
                            if isinstance(like_result, dict)
                            else "failed"
                        ),
                        collect_action_state=(
                            (collect_result or {}).get("action_state")
                            if isinstance(collect_result, dict)
                            else "failed"
                        ),
                    )
                    if matched_required_note:
                        total_processed = max(0, total_processed - 1)
                    continue

                self.processed_card_signatures.add(self.current_card_signature or card_signature)
                if priority_blogger:
                    self.priority_blogger_processed_card_signatures.add(
                        self.current_card_signature or card_signature
                    )
                if self.current_target_user:
                    self.target_processed_counts[self.current_target_user] = self.target_processed_counts.get(self.current_target_user, 0) + 1

                self.recorder.emit_action(
                    _processed_note_event_name(
                        matched_required_note=matched_required_note,
                    ),
                    note_index=note_index,
                    target_processed_count=total_processed,
                    target_user=self.current_target_user,
                    search_keyword=search_keyword,
                    detail_author=self.current_detail_author,
                    content_type=self.current_content_type,
                    matched_title_keyword=self.current_matched_title_keyword,
                    matched_target_spec_key=self.current_matched_target_spec_key,
                    priority_blogger=priority_blogger,
                    comments_sent_count=self.comments_sent_count,
                )
                last_hit_at = time.monotonic()
                search_started_at = last_hit_at
                if self.current_matched_title_keyword:
                    self.target_title_processed_counts[self.current_matched_title_keyword] = (
                        self.target_title_processed_counts.get(self.current_matched_title_keyword, 0) + 1
                    )
                if self.current_matched_target_spec_key:
                    self.target_spec_processed_counts[self.current_matched_target_spec_key] = (
                        self.target_spec_processed_counts.get(self.current_matched_target_spec_key, 0) + 1
                    )
                if self._all_search_requirements_completed():
                    self.recorder.emit_action(
                        "all_targets_completed_after_note",
                        note_index=note_index,
                        target_user=self.current_target_user,
                        search_keyword=search_keyword,
                        processed_target_counts=self.target_processed_counts,
                        processed_target_title_counts=self.target_title_processed_counts,
                        processed_target_spec_counts=self.target_spec_processed_counts,
                    )
                    return {
                        "processed_notes": total_processed,
                        "processed_target_counts": self.target_processed_counts,
                        "processed_target_title_counts": self.target_title_processed_counts,
                        "processed_target_spec_counts": self.target_spec_processed_counts,
                        "comments_sent_count": self.comments_sent_count,
                        "completed_all_targets": True,
                    }
                if (
                    _search_plan_matches_processed_target(
                        search_plan,
                        matched_title_keyword=self.current_matched_title_keyword,
                        matched_target_spec_key=self.current_matched_target_spec_key,
                    )
                ):
                    self.recorder.emit_action(
                        "advance_to_next_search_query_after_title_hit",
                        note_index=note_index,
                        target_user=self.current_target_user,
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        matched_title_keyword=self.current_matched_title_keyword,
                    )
                    break
                _human_pause(1.5, 0.35)

        if total_processed <= 0:
            return False

        return {
            "processed_notes": total_processed,
            "processed_target_counts": self.target_processed_counts,
            "processed_target_title_counts": self.target_title_processed_counts,
            "processed_target_spec_counts": self.target_spec_processed_counts,
            "comments_sent_count": self.comments_sent_count,
            "completed_all_targets": self._all_search_requirements_completed(),
        }

    def _connect_device_step(self) -> Dict[str, Any]:
        self.d, _ = connect_device(self.config.cloud_ip, self.config.adb_port)
        info = getattr(self.d, "info", {}) or {}
        return {
            "adb_device": self.config.adb_device,
            "product_name": info.get("productName"),
            "display_width": info.get("displayWidth"),
            "display_height": info.get("displayHeight"),
        }

    def _start_app_step(self) -> Dict[str, Any]:
        started = start_xiaohongshu(self.d)
        current = self.d.app_current() or {}
        if not started or current.get("package") != "com.xingin.xhs":
            self.recorder.emit_action(
                "start_xiaohongshu_unstable",
                package=current.get("package"),
                activity=current.get("activity"),
                started=bool(started),
                reason="小红书启动后未稳定在前台",
            )
            return False
        ensure_hierarchy_ready(self.d, expected_package="com.xingin.xhs")
        _clear_transient_overlays(self.d)
        handle_system_dialogs(self.d, timeout=4)
        current = self.d.app_current() or {}
        if current.get("package") != "com.xingin.xhs":
            self.recorder.emit_action(
                "start_xiaohongshu_unstable",
                package=current.get("package"),
                activity=current.get("activity"),
                started=bool(started),
                reason="小红书 UI 修复后离开前台",
            )
            return False
        return {
            "package": current.get("package"),
            "activity": current.get("activity"),
            "started": bool(started),
        }

    def _submit_search_step(self) -> Dict[str, Any] | bool:
        deadline_timestamp = time.time() + 65.0
        has_target_note_requirements = self._has_target_note_requirements()
        allow_home_recovery = not has_target_note_requirements
        # 直接入口的首次主词允许从首页进入，但目标模式提交失败后
        # 仍禁止第二次回首页重搜。
        allow_home_entry = has_target_note_requirements or allow_home_recovery
        if self._target_search_results_match(self.config.keyword):
            self.current_search_keyword = self.config.keyword
            self._mark_target_search_query_active(self.config.keyword)
            return {"keyword": self.config.keyword, "reused": True}
        if not self._claim_target_search_submission(self.config.keyword):
            return False

        submit_succeeded = _submit_search(
            self.d,
            self.config.keyword,
            allow_home_recovery=allow_home_recovery,
            allow_home_entry=allow_home_entry,
            deadline_timestamp=deadline_timestamp,
        )
        if (
            not submit_succeeded
            and self._has_target_note_requirements()
            and _search_results_match_keyword_after_submit(self.d, self.config.keyword)
        ):
            submit_succeeded = True
            self.recorder.emit_action(
                "search_keyword_submit_late_confirmed",
                search_keyword=self.config.keyword,
            )

        if not submit_succeeded:
            if self._has_target_note_requirements():
                current = self.d.app_current() or {}
                try:
                    is_results_page = bool(_is_search_results_page(self.d))
                    is_input_page = bool(_is_search_input_page(self.d))
                    header_keyword = (
                        _extract_search_results_header_keyword(self.d)
                        if is_results_page
                        else ""
                    )
                except Exception:
                    is_results_page = False
                    is_input_page = False
                    header_keyword = ""
                self.recorder.emit_action(
                    "target_search_submit_failed_diagnostics",
                    search_keyword=self.config.keyword,
                    package=current.get("package"),
                    activity=current.get("activity"),
                    is_search_results_page=is_results_page,
                    is_search_input_page=is_input_page,
                    header_keyword=header_keyword,
                    security_restriction=bool(_is_security_restriction_page(self.d)),
                )
                return False

            _restore_xhs_from_external_context(
                self.d,
                self.config.keyword,
                allow_home_recovery=allow_home_recovery,
                deadline_timestamp=deadline_timestamp,
            )
            handle_system_dialogs(self.d, timeout=2)
            _clear_transient_overlays(self.d)
            if not _submit_search(
                self.d,
                self.config.keyword,
                allow_home_recovery=allow_home_recovery,
                allow_home_entry=allow_home_recovery,
                deadline_timestamp=deadline_timestamp,
            ):
                return False

        self.current_search_keyword = self.config.keyword
        self._mark_target_search_query_active(self.config.keyword)
        self.rejected_card_signatures.clear()
        return {"keyword": self.config.keyword}

    def _switch_note_tab_step(self) -> Dict[str, Any] | bool:
        switched = _switch_to_note_tab(self.d)
        if not switched:
            return False
        return {"tab": "笔记"}

    def _open_note_step(self) -> Dict[str, Any] | bool:
        priority_card = self._find_next_target_card(0) if self.config.priority_blogger_whitelist else None
        if priority_card and priority_card.matched_priority_blogger:
            result = self._open_specific_target_card_step(
                priority_card,
                self.config.result_index,
            )
        else:
            result = _open_search_result_note(
                self.d,
                result_index=self.config.result_index,
                target_users=self.config.target_users,
                own_identities=self.config.own_identities,
                search_keyword=self.config.keyword,
                target_note_title_keywords=self.config.target_note_title_keywords,
                recorder=self.recorder,
                rejected_card_signatures=self.rejected_card_signatures,
            )
        if not result:
            return False
        self.current_detail_author = result.get("detail_author", "") or ""
        self.current_content_type = result.get("content_type", "unknown") or "unknown"
        self.current_priority_blogger = result.get("priority_blogger", "") or ""
        return result

    def _browse_note_step(self) -> Dict[str, Any]:
        _clear_transient_overlays(self.d)
        result = _browse_note(self.d, self.config.browse_seconds, recorder=self.recorder)
        result.update(
            {
                "content_type": self.current_content_type,
                "detail_author": self.current_detail_author,
            }
        )
        return result

    def _flip_images_step(self) -> Dict[str, Any]:
        if _is_non_note_content_type(self.current_content_type):
            return {
                "requested_image_swipes": self.config.image_swipes,
                "completed_image_swipes": 0,
                "content_type": self.current_content_type,
                "reason": _content_type_skip_reason(self.current_content_type, "flip_images"),
            }
        return _flip_images(self.d, self.config.image_swipes, recorder=self.recorder)

    def _like_note_step(self) -> Dict[str, Any] | bool:
        if _is_non_note_content_type(self.current_content_type):
            return {
                "action_state": "skipped",
                "content_type": self.current_content_type,
                "detail_author": self.current_detail_author,
                "reason": _content_type_skip_reason(self.current_content_type, "like_note"),
            }
        result = _ensure_note_action_active(
            self.d,
            action_name="like_note",
            inactive_prefixes=["点赞", "赞", "喜欢"],
            active_prefixes=[
                "已点赞",
                "已赞",
                "取消点赞",
                "赞过",
                "已喜欢",
                "取消喜欢",
            ],
            content_type=self.current_content_type,
            fast_confirm=bool(self.config.fast_action_confirm),
        )
        if not result:
            return False
        self.recorder.emit_action(
            "like_note",
            action_state=result.get("action_state"),
            content_type=self.current_content_type,
            detail_author=self.current_detail_author,
        )
        if result.get("action_state") == "already_active":
            log("ℹ 当前笔记已是点赞状态")
        else:
            log("✓ 已执行点赞")
        return {
            **result,
            "content_type": self.current_content_type,
            "detail_author": self.current_detail_author,
        }

    def _collect_note_step(self) -> Dict[str, Any] | bool:
        if _is_non_note_content_type(self.current_content_type):
            return {
                "action_state": "skipped",
                "content_type": self.current_content_type,
                "detail_author": self.current_detail_author,
                "reason": _content_type_skip_reason(self.current_content_type, "collect_note"),
            }
        result = _ensure_note_action_active(
            self.d,
            action_name="collect_note",
            inactive_prefixes=["收藏"],
            active_prefixes=["已收藏", "取消收藏", "收藏过"],
            content_type=self.current_content_type,
            fast_confirm=bool(self.config.fast_action_confirm),
        )
        if not result:
            return False
        self.recorder.emit_action(
            "collect_note",
            action_state=result.get("action_state"),
            content_type=self.current_content_type,
            detail_author=self.current_detail_author,
        )
        if result.get("action_state") == "already_active":
            log("ℹ 当前笔记已是收藏状态")
        else:
            log("✓ 已执行收藏")
        return {
            **result,
            "content_type": self.current_content_type,
            "detail_author": self.current_detail_author,
        }

    def _follow_author_step(self) -> Dict[str, Any] | bool:
        if self.config.fast_action_confirm:
            result = _fast_follow_author_from_note_detail(self.d)
            if not result:
                result = _follow_author_from_note_detail(self.d)
        else:
            result = _follow_author_from_note_detail(self.d)
        if not result:
            return False

        follow_state = result.get("follow_state", "followed")
        self.recorder.emit_action(
            "follow_author",
            follow_state=follow_state,
            content_type=self.current_content_type,
            detail_author=self.current_detail_author,
        )
        if follow_state == "already_followed":
            log("ℹ 作者已是关注状态")
        else:
            log("✓ 已执行关注")
        return {
            **result,
            "content_type": self.current_content_type,
            "detail_author": self.current_detail_author,
        }

    def _comment_note_step(self) -> Dict[str, Any] | bool:
        comment = self.current_comment_text or self.config.comment or ""
        if _is_non_note_content_type(self.current_content_type):
            return {
                "action_state": "skipped",
                "comment": comment,
                "comment_length": len(comment),
                "content_type": self.current_content_type,
                "detail_author": self.current_detail_author,
                "reason": _content_type_skip_reason(self.current_content_type, "comment_note"),
            }
        with _comment_submission_gate(
            self.recorder,
            comments_sent_count=self.comments_sent_count,
            target_user=self.current_target_user,
            search_keyword=self.current_search_keyword or self.config.keyword,
            matched_target_spec_key=self.current_matched_target_spec_key,
        ) as comment_gate:
            if not _comment_on_note(self.d, comment):
                return False
            self._mark_comment_sent()
            comment_gate["sent"] = True
        self.recorder.emit_action(
            "comment_note",
            comment=comment,
            comment_length=len(comment),
            content_type=self.current_content_type,
            detail_author=self.current_detail_author,
            comments_sent_count=self.comments_sent_count,
        )
        log("✓ 已执行评论")
        return {
            "comment": comment,
            "comment_length": len(comment),
            "content_type": self.current_content_type,
            "detail_author": self.current_detail_author,
        }

    def run(self) -> Dict[str, Any]:
        log("=== 小红书搜索并互动 ===")
        log(f"云机: {self.config.adb_device}")
        log(f"云机名: {self.config.cloud_name}")
        log(f"关键词: {self.config.keyword}")

        success = False
        error = None
        traceback_text = None

        try:
            self._run_step(
                "connect_device",
                self._connect_device_step,
                adb_device=self.config.adb_device,
                cloud_name=self.config.cloud_name,
            )
            log("✓ 设备已连接")

            self._run_step("start_xiaohongshu", self._start_app_step)
            self._run_step("submit_search", self._submit_search_step, keyword=self.config.keyword)
            log("✓ 已提交搜索")

            self._run_step(
                "switch_to_note_tab",
                self._switch_note_tab_step,
                raise_on_false=False,
                false_status="skipped",
            )

            if self.config.target_users or self.config.target_note_title_keywords or self.target_note_specs:
                plan_result = self._run_step(
                    "process_targeted_search_notes",
                    self._process_targeted_search_notes,
                    target_users=self.config.target_users,
                    target_notes_per_user=self.config.target_notes_per_user,
                    max_comments=self.max_comments,
                )
                if not plan_result:
                    raise RuntimeError("未在搜索结果中完成目标作者笔记处理")
                log("✓ 已完成目标作者笔记互动")
            else:
                self._run_step(
                    "open_search_result_note",
                    self._open_note_step,
                    result_index=self.config.result_index,
                )
                log("✓ 已进入笔记详情")

                if self.config.follow_author and not self.current_priority_blogger:
                    self._run_step("follow_author", self._follow_author_step)
                else:
                    self.recorder.skip_step("follow_author", "未启用关注作者")

                self._run_step(
                    "browse_note",
                    self._browse_note_step,
                    browse_seconds=self.config.browse_seconds,
                )

                if self.config.image_swipes > 0:
                    if _is_non_note_content_type(self.current_content_type):
                        self.recorder.skip_step(
                            "flip_images",
                            _content_type_skip_reason(self.current_content_type, "flip_images"),
                            requested_image_swipes=self.config.image_swipes,
                            content_type=self.current_content_type,
                        )
                    else:
                        self._run_step(
                            "flip_images",
                            self._flip_images_step,
                            requested_image_swipes=self.config.image_swipes,
                            content_type=self.current_content_type,
                        )
                else:
                    self.recorder.skip_step("flip_images", "配置为 0 次翻图", requested_image_swipes=0)

                like_result: Dict[str, Any] | bool = {"action_state": "skipped"}
                collect_result: Dict[str, Any] | bool = {"action_state": "skipped"}
                if _is_non_note_content_type(self.current_content_type):
                    self.recorder.skip_step(
                        "like_note",
                        _content_type_skip_reason(self.current_content_type, "like_note"),
                        content_type=self.current_content_type,
                    )
                    self.recorder.skip_step(
                        "collect_note",
                        _content_type_skip_reason(self.current_content_type, "collect_note"),
                        content_type=self.current_content_type,
                    )
                else:
                    like_result = self._run_step("like_note", self._like_note_step)
                    collect_result = self._run_step("collect_note", self._collect_note_step)
                    if self.current_priority_blogger:
                        self.recorder.emit_priority_blogger_action(
                            "like",
                            source="search_results",
                            priority_blogger=self.current_priority_blogger,
                            action_state=(like_result or {}).get("action_state") if isinstance(like_result, dict) else "failed",
                        )
                        self.recorder.emit_priority_blogger_action(
                            "collect",
                            source="search_results",
                            priority_blogger=self.current_priority_blogger,
                            action_state=(collect_result or {}).get("action_state") if isinstance(collect_result, dict) else "failed",
                        )

                if self.config.comment and not self.current_priority_blogger:
                    self.current_comment_text = self.config.comment
                    self._run_step(
                        "comment_note",
                        self._comment_note_step,
                        comment=self.config.comment,
                        comment_length=len(self.config.comment),
                    )
                else:
                    log("ℹ 未提供评论文案，已跳过评论发送")
                    self.recorder.skip_step("comment_note", "未提供评论文案")

                if self.current_priority_blogger:
                    if _note_action_is_confirmed(like_result) and _note_action_is_confirmed(collect_result):
                        self.recorder.emit_action(
                            "priority_blogger_note_processed",
                            note_index=1,
                            priority_blogger=self.current_priority_blogger,
                            source="search_results",
                            detail_author=self.current_detail_author,
                            content_type=self.current_content_type,
                        )
                    else:
                        self.recorder.emit_action(
                            "priority_blogger_note_partial_action_failed",
                            completion_status="partial_action_failed",
                            note_index=1,
                            priority_blogger=self.current_priority_blogger,
                            source="search_results",
                            detail_author=self.current_detail_author,
                            content_type=self.current_content_type,
                            like_action_state=(
                                (like_result or {}).get("action_state")
                                if isinstance(like_result, dict)
                                else "failed"
                            ),
                            collect_action_state=(
                                (collect_result or {}).get("action_state")
                                if isinstance(collect_result, dict)
                                else "failed"
                            ),
                        )

            success = True
        except Exception as exc:
            error = str(exc)
            traceback_text = traceback.format_exc()
            log(f"❌ 错误: {exc}")

        summary = self.recorder.finish_run(
            success=success,
            error=error,
            traceback_text=traceback_text,
            extra={
                "adb_device": self.config.adb_device,
                "cloud_name": self.config.cloud_name,
                "keyword": self.config.keyword,
                "processed_target_counts": self.target_processed_counts,
                "comments_sent_count": self.comments_sent_count,
            },
        )
        log(f"运行日志: {summary['log_file_path']}")
        log(f"运行摘要: {summary['summary_file_path']}")
        return summary


def run_interaction_flow(config: InteractionFlowConfig) -> Dict[str, Any]:
    return XiaohongshuInteractionFlow(config).run()


def run(
    cloud_ip: str,
    adb_port: int,
    keyword: str,
    comment: str | None,
    comment_pool: List[str] | None,
    image_swipes: int,
    browse_seconds: int,
    result_index: int,
    *,
    target_users: List[str] | None = None,
    priority_blogger_whitelist: List[str] | None = None,
    target_notes_per_user: int = 1,
    follow_author: bool = False,
    max_comments: int | None = None,
    search_max_scrolls: int = 5,
    cloud_name: str = DEFAULT_CLOUD_NAME,
    log_file_path: str | None = None,
    summary_file_path: str | None = None,
) -> Dict[str, Any]:
    config = InteractionFlowConfig(
        cloud_ip=cloud_ip,
        adb_port=adb_port,
        keyword=keyword,
        comment=comment,
        comment_pool=comment_pool,
        image_swipes=image_swipes,
        browse_seconds=browse_seconds,
        result_index=result_index,
        target_users=target_users,
        priority_blogger_whitelist=priority_blogger_whitelist,
        target_notes_per_user=target_notes_per_user,
        follow_author=follow_author,
        max_comments=max_comments,
        search_max_scrolls=search_max_scrolls,
        cloud_name=cloud_name,
        log_file_path=log_file_path,
        summary_file_path=summary_file_path,
    )
    return run_interaction_flow(config)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="搜索小红书笔记并执行浏览/翻图/点赞/收藏/关注/评论")
    parser.add_argument("cloud_ip", nargs="?", default=DEFAULT_CLOUD_IP, help=f"云机宿主 IP，默认 {DEFAULT_CLOUD_IP}")
    parser.add_argument("adb_port", nargs="?", type=int, default=DEFAULT_ADB_PORT, help=f"云机 ADB 端口，默认 {DEFAULT_ADB_PORT}（xhs-1）")
    parser.add_argument("--cloud-name", default=DEFAULT_CLOUD_NAME, help=f"云机名称，默认 {DEFAULT_CLOUD_NAME}")
    parser.add_argument("--keyword", default=DEFAULT_KEYWORD, help=f"搜索关键词，默认 {DEFAULT_KEYWORD}")
    parser.add_argument("--target-users", default=None, help="指定只处理这些用户的笔记，多个用户名用英文逗号分隔")
    parser.add_argument("--comment", default=None, help="评论文案；不传则只做浏览/翻图/点赞/收藏")
    parser.add_argument("--follow-author", action="store_true", help="进入目标笔记后尝试关注作者")
    parser.add_argument("--comment-pool", default=None, help="评论候选池，多个评论用 || 分隔；按顺序发送，适合多条目标笔记")
    parser.add_argument("--image-swipes", type=int, default=2, help="进入笔记后的翻图次数，默认 2")
    parser.add_argument("--browse-seconds", type=int, default=8, help="进入笔记后的停留浏览时长，默认 8 秒")
    parser.add_argument("--result-index", type=int, default=0, help="搜索结果里要打开的笔记索引，从 0 开始，默认 0")
    parser.add_argument("--target-notes-per-user", type=int, default=1, help="每个目标作者最多处理几条笔记，默认 1")
    parser.add_argument("--max-comments", type=int, default=None, help="本次运行最多发送几条评论；默认按评论池长度")
    parser.add_argument("--search-max-scrolls", type=int, default=5, help="搜索结果页最多下滑多少次去找目标作者，默认 5")
    parser.add_argument("--log-file-path", default=None, help="自定义 JSONL 运行日志路径")
    parser.add_argument("--summary-file-path", default=None, help="自定义 JSON 摘要路径")
    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()

    summary = run(
        cloud_ip=args.cloud_ip,
        adb_port=args.adb_port,
        keyword=args.keyword,
        comment=args.comment,
        comment_pool=_parse_comment_pool(args.comment_pool),
        image_swipes=max(0, args.image_swipes),
        browse_seconds=max(2, args.browse_seconds),
        result_index=max(0, args.result_index),
        target_users=_parse_target_users(args.target_users),
        target_notes_per_user=max(1, args.target_notes_per_user),
        follow_author=bool(args.follow_author),
        max_comments=max(0, args.max_comments) if args.max_comments is not None else None,
        search_max_scrolls=max(0, args.search_max_scrolls),
        cloud_name=args.cloud_name,
        log_file_path=args.log_file_path,
        summary_file_path=args.summary_file_path,
    )

    if not summary.get("success"):
        if summary.get("traceback"):
            print(summary["traceback"], file=sys.stderr, end="")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
