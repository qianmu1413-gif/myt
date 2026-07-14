from __future__ import annotations

import asyncio
import math
import random
import threading
import re
import sys
import uuid
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Sequence


REPO_ROOT = Path(__file__).resolve().parents[3]
RUN_ROOT = REPO_ROOT / "run-logs" / "post-register-nurture"
TaskKey = tuple[str, tuple[str, ...], tuple[str, ...], tuple[str, ...]]


def _normalize_identity_text(value: str) -> str:
    normalized = str(value or "").strip().lower()
    normalized = re.sub(r"[\s|｜丨·•:：\-_/（）()\[\]【】{}<>《》“”\"'‘’、,，。.!！？?]+", "", normalized)
    return normalized


def _target_note_spec_key(raw_spec: dict[str, Any], *, default_keyword: str = "") -> str:
    keyword = str(raw_spec.get("keyword") or default_keyword or "").strip()
    users = [
        str(user or "").strip()
        for user in (raw_spec.get("target_users") or raw_spec.get("users") or [])
        if str(user or "").strip()
    ]
    titles = [
        str(title or "").strip()
        for title in (raw_spec.get("note_title_keywords") or raw_spec.get("titles") or [])
        if str(title or "").strip()
    ]
    note_key = _normalize_identity_text(
        str(
            raw_spec.get("note_id")
            or raw_spec.get("source_note_id")
            or raw_spec.get("note_url")
            or raw_spec.get("source_url")
            or raw_spec.get("url")
            or ""
        )
    )
    key_parts = [
        _normalize_identity_text(keyword),
        ",".join(_normalize_identity_text(user) for user in users),
        ",".join(_normalize_identity_text(title) for title in titles),
    ]
    if note_key:
        key_parts.insert(0, note_key)
    return "|".join(key_parts)


def _target_note_package_slice_seconds(
    task: "XHSNurtureSearchTask",
    *,
    configured_slice_seconds: float,
    remaining_time_seconds: float,
) -> float:
    # 目标笔记包的搜索流自身已有有限滚动/无进展退出条件。
    # 这里如果再用固定切片截断，搜索提交和页面加载时间会吞掉
    # 真实扫描时间。因此交给该目标剩余全局时间，正常退出仍由 flow 控制。
    _ = task, configured_slice_seconds
    return max(float(remaining_time_seconds or 1.0), 1.0)


def _configure_search_task_before_session(
    flow: Any,
    task: "XHSNurtureSearchTask",
    *,
    task_state: dict[str, Any] | None,
    should_restore_state: bool,
    configure_task: Callable[..., None],
    restore_task_state: Callable[[Any, dict[str, Any] | None], None],
    ensure_session_mode: Callable[[str], None],
) -> None:
    """Bind the selected package before any session preparation can submit a query."""
    configure_task(
        flow,
        keyword=task.keyword,
        target_users=list(task.target_users),
        target_note_title_keywords=list(task.note_title_keywords),
        target_note_specs=list(getattr(task, "target_note_specs", ()) or ()),
    )
    if should_restore_state:
        restore_task_state(flow, task_state)
    # prepare_interaction_session may submit flow.config.keyword immediately. It must
    # therefore run only after the current package and its one-submit state are bound.
    ensure_session_mode("search")


def _recover_iteration_after_error(
    *,
    stop_requested: Callable[[], bool],
    recover_session: Callable[[], str],
) -> tuple[str, str, bool]:
    """Recover only while the run is active; cancellation must not start more UI."""
    if stop_requested():
        return "stop_requested", "", True
    try:
        return str(recover_session() or ""), "", False
    except Exception as recovery_exc:  # noqa: BLE001
        return "", str(recovery_exc), False


@dataclass(frozen=True)
class XHSNurtureSearchTask:
    keyword: str
    target_users: Sequence[str]
    note_title_keywords: Sequence[str] = ()
    target_note_specs: Sequence[dict[str, Any]] = ()


@dataclass(frozen=True)
class XHSNurtureRuntime:
    host: str
    adb_port: int
    cloud_name: str = ""


@dataclass(frozen=True)
class XHSNurtureOptions:
    keyword: str
    target_users: Sequence[str]
    priority_blogger_whitelist: Sequence[str] = ()
    search_tasks: Sequence[XHSNurtureSearchTask] = ()
    random_search_keywords: Sequence[str] = ()
    execution_strategy: str = "single"
    targeted_task_limit: int | None = None
    browse_entry_mode: str = "search"
    duration_minutes: float = 20.0
    search_task_time_slice_seconds: float = 180.0
    mixed_targeted_ratio: float | None = None
    mixed_home_feed_ratio: float | None = None
    random_search_switch_probability: float = 0.75
    target_notes_per_user: int = 1
    search_max_scrolls: int = 18
    search_scroll_speed_factor: float = 1.55
    min_dwell_seconds: float = 5.0
    max_dwell_seconds: float = 12.0
    min_note_swipes: int = 1
    max_note_swipes: int = 4
    max_iterations: int = 5
    iteration_gap_seconds: float = 8.0
    max_consecutive_failures: int = 0
    like: bool = True
    collect: bool = True
    follow_author: bool = True
    fast_action_confirm: bool = True
    browse_only: bool = False
    comment_pool: Sequence[str] = ()
    max_comments: int | None = None


@dataclass(frozen=True)
class XHSNurtureStageSlice:
    stage_key: str
    stage_label: str
    entry_mode: str
    allocated_seconds: float
    browse_only: bool = True
    search_tasks: Sequence[XHSNurtureSearchTask] = ()
    like: bool = False
    collect: bool = False
    follow_author: bool = False
    allow_comment: bool = False


def _normalize_browse_entry_mode(value: str | None) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in {"home_feed", "homefeed", "home", "feed", "homepage", "首页", "信息流"}:
        return "home_feed"
    return "search"


def _normalize_execution_strategy(value: str | None) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in {
        "mixed_first_session",
        "mixed",
        "hybrid",
        "recommended",
        "first_session",
        "first_nurture",
        "首轮混合",
        "混合",
    }:
        return "mixed_first_session"
    return "single"


def _normalize_targeted_task_limit(value: int | None) -> int | None:
    if value in (None, ""):
        return None
    try:
        normalized = int(value)
    except Exception:
        return None
    return max(0, min(normalized, 10))


def _normalize_target_users(values: Sequence[str] | None) -> list[str]:
    users: list[str] = []
    for raw in values or ():
        value = str(raw or "").strip()
        if value and value not in users:
            users.append(value)
    return users


def _build_priority_blogger_summary(
    action_counts: dict[str, int],
    whitelist: Sequence[str],
) -> dict[str, Any]:
    return {
        "whitelist": list(whitelist),
        "hit_count": int(action_counts.get("priority_blogger_whitelist_hit") or 0),
        "note_processed_count": int(action_counts.get("priority_blogger_note_processed") or 0),
        "like_event_count": int(action_counts.get("priority_blogger_like") or 0),
        "like_satisfied_count": int(action_counts.get("priority_blogger_like_satisfied") or 0),
        "like_failed_count": int(action_counts.get("priority_blogger_like_failed") or 0),
        "like_skipped_count": int(action_counts.get("priority_blogger_like_skipped") or 0),
        "collect_event_count": int(action_counts.get("priority_blogger_collect") or 0),
        "collect_satisfied_count": int(action_counts.get("priority_blogger_collect_satisfied") or 0),
        "collect_failed_count": int(action_counts.get("priority_blogger_collect_failed") or 0),
        "collect_skipped_count": int(action_counts.get("priority_blogger_collect_skipped") or 0),
    }


def _normalize_note_title_keywords(values: Sequence[str] | None) -> list[str]:
    items: list[str] = []
    for raw in values or ():
        value = str(raw or "").strip()
        if value and value not in items:
            items.append(value)
    return items


def _normalize_random_search_keywords(values: Sequence[str] | None) -> list[str]:
    keywords: list[str] = []
    seen: set[str] = set()
    for raw in values or ():
        keyword = str(raw or "").strip()
        normalized_keyword = _normalize_identity_text(keyword)
        if not keyword or not normalized_keyword or normalized_keyword in seen:
            continue
        seen.add(normalized_keyword)
        keywords.append(keyword)
    return keywords


def _normalize_ratio(value: Any, *, minimum: float = 0.0, maximum: float = 1.0) -> float | None:
    if value in (None, ""):
        return None
    try:
        normalized = float(value)
    except Exception:
        return None
    if math.isnan(normalized) or math.isinf(normalized):
        return None
    return max(minimum, min(maximum, normalized))


def _run_with_timeout(fn, *args, timeout_seconds: float = 12.0, **kwargs):
    result_box: dict[str, Any] = {}
    error_box: dict[str, BaseException] = {}

    def _worker() -> None:
        try:
            result_box["value"] = fn(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001
            error_box["error"] = exc

    thread = threading.Thread(target=_worker, daemon=True)
    thread.start()
    thread.join(timeout_seconds)
    if thread.is_alive():
        raise TimeoutError(f"调用超时: {getattr(fn, '__name__', 'callable')} > {timeout_seconds:.1f}s")
    if "error" in error_box:
        raise error_box["error"]
    return result_box.get("value")


def _normalize_search_tasks(options: XHSNurtureOptions) -> list[XHSNurtureSearchTask]:
    if _normalize_browse_entry_mode(options.browse_entry_mode) == "home_feed":
        return []
    tasks: list[XHSNurtureSearchTask] = []
    for raw in options.search_tasks or ():
        keyword = str(getattr(raw, "keyword", "") or "").strip()
        target_users = _normalize_target_users(getattr(raw, "target_users", None))
        note_title_keywords = _normalize_note_title_keywords(getattr(raw, "note_title_keywords", None))
        target_note_specs = tuple(
            spec
            for spec in (getattr(raw, "target_note_specs", ()) or ())
            if isinstance(spec, dict)
            and (
                _normalize_target_users(spec.get("target_users") or spec.get("users"))
                or _normalize_note_title_keywords(spec.get("note_title_keywords") or spec.get("titles"))
                or str(spec.get("note_id") or spec.get("source_note_id") or "").strip()
                or str(spec.get("note_url") or spec.get("source_url") or "").strip()
            )
        )
        if not keyword:
            continue
        tasks.append(
            XHSNurtureSearchTask(
                keyword=keyword,
                target_users=tuple(target_users),
                note_title_keywords=tuple(note_title_keywords),
                target_note_specs=target_note_specs,
            )
        )
    if tasks:
        return tasks

    keyword = str(options.keyword or "").strip()
    target_users = _normalize_target_users(options.target_users)
    if keyword:
        tasks.append(
            XHSNurtureSearchTask(
                keyword=keyword,
                target_users=tuple(target_users),
                note_title_keywords=(),
            )
        )
    return tasks


def _task_has_target_requirements(task: XHSNurtureSearchTask) -> bool:
    return bool(
        getattr(task, "target_users", ())
        or getattr(task, "note_title_keywords", ())
        or getattr(task, "target_note_specs", ())
    )


def _task_has_link_target_note_specs(task: XHSNurtureSearchTask) -> bool:
    for spec in getattr(task, "target_note_specs", ()) or ():
        if not isinstance(spec, dict):
            continue
        if str(
            spec.get("note_id")
            or spec.get("source_note_id")
            or spec.get("note_url")
            or spec.get("source_url")
            or spec.get("url")
            or ""
        ).strip():
            return True
    return False


def _collapse_same_keyword_target_tasks(tasks: Sequence[XHSNurtureSearchTask]) -> list[XHSNurtureSearchTask]:
    collapsed: list[XHSNurtureSearchTask] = []
    grouped: dict[str, dict[str, Any]] = {}

    for task in tasks or ():
        keyword = str(getattr(task, "keyword", "") or "").strip()
        if not keyword:
            continue
        if not _task_has_target_requirements(task):
            collapsed.append(task)
            continue
        normalized_keyword = _normalize_identity_text(keyword)
        group = grouped.setdefault(
            normalized_keyword,
            {
                "keyword": keyword,
                "target_users": [],
                "note_title_keywords": [],
                "target_note_specs": [],
            },
        )
        users = [
            str(user or "").strip()
            for user in (getattr(task, "target_users", ()) or ())
            if str(user or "").strip()
        ]
        titles = [
            str(title or "").strip()
            for title in (getattr(task, "note_title_keywords", ()) or ())
            if str(title or "").strip()
        ]
        for raw_spec in getattr(task, "target_note_specs", ()) or ():
            if not isinstance(raw_spec, dict):
                continue
            spec_users = [
                str(user or "").strip()
                for user in (raw_spec.get("target_users") or raw_spec.get("users") or [])
                if str(user or "").strip()
            ]
            spec_titles = [
                str(title or "").strip()
                for title in (raw_spec.get("note_title_keywords") or raw_spec.get("titles") or [])
                if str(title or "").strip()
            ]
            spec_note_id = str(raw_spec.get("note_id") or raw_spec.get("source_note_id") or "").strip()
            spec_url = str(raw_spec.get("note_url") or raw_spec.get("source_url") or "").strip()
            if not spec_users and not spec_titles and not spec_note_id and not spec_url:
                continue
            spec_keyword = str(raw_spec.get("keyword") or keyword).strip()
            for user in spec_users:
                if user not in group["target_users"]:
                    group["target_users"].append(user)
            for title in spec_titles:
                if title not in group["note_title_keywords"]:
                    group["note_title_keywords"].append(title)
            spec_payload = dict(raw_spec)
            spec_payload.update(
                {
                    "keyword": spec_keyword,
                    "target_users": spec_users,
                    "note_title_keywords": spec_titles,
                }
            )
            if spec_note_id:
                spec_payload["note_id"] = spec_note_id
            if spec_url:
                spec_payload["note_url"] = spec_url
            group["target_note_specs"].append(spec_payload)
        for user in users:
            if user not in group["target_users"]:
                group["target_users"].append(user)
        for title in titles:
            if title not in group["note_title_keywords"]:
                group["note_title_keywords"].append(title)
        if not getattr(task, "target_note_specs", ()):
            group["target_note_specs"].append(
                {
                    "keyword": keyword,
                    "target_users": users,
                    "note_title_keywords": titles,
                }
            )

    for group in grouped.values():
        collapsed.append(
            XHSNurtureSearchTask(
                keyword=group["keyword"],
                target_users=tuple(group["target_users"]),
                note_title_keywords=tuple(group["note_title_keywords"]),
                target_note_specs=tuple(group["target_note_specs"]),
            )
        )

    return collapsed


def _build_random_search_tasks(
    options: XHSNurtureOptions,
    tasks: Sequence[XHSNurtureSearchTask],
) -> list[XHSNurtureSearchTask]:
    random_tasks: list[XHSNurtureSearchTask] = []
    seen_keywords: set[str] = set()
    targeted_keywords = {
        _normalize_identity_text(getattr(raw, "keyword", "") or "")
        for raw in tasks or ()
        if _task_has_target_requirements(raw)
        and _normalize_identity_text(getattr(raw, "keyword", "") or "")
    }
    for keyword in _normalize_random_search_keywords(options.random_search_keywords):
        normalized_keyword = _normalize_identity_text(keyword)
        if normalized_keyword in seen_keywords or normalized_keyword in targeted_keywords:
            continue
        seen_keywords.add(normalized_keyword)
        random_tasks.append(
            XHSNurtureSearchTask(
                keyword=keyword,
                target_users=(),
                note_title_keywords=(),
            )
        )
    for raw in tasks or ():
        if _task_has_target_requirements(raw):
            continue
        keyword = str(getattr(raw, "keyword", "") or "").strip()
        target_users = tuple(getattr(raw, "target_users", ()) or ())
        note_title_keywords = tuple(getattr(raw, "note_title_keywords", ()) or ())
        normalized_keyword = _normalize_identity_text(keyword)
        if not keyword or normalized_keyword in seen_keywords or target_users or note_title_keywords:
            continue
        seen_keywords.add(normalized_keyword)
        random_tasks.append(
            XHSNurtureSearchTask(
                keyword=keyword,
                target_users=(),
                note_title_keywords=(),
            )
        )
    return random_tasks


def _split_stage_budget(total_seconds: float, desired_count: int, *, minimum_seconds: float) -> list[float]:
    total = max(float(total_seconds or 0.0), 0.0)
    if total <= 0.0:
        return []
    desired = max(int(desired_count or 0), 1)
    minimum = max(float(minimum_seconds or 1.0), 1.0)
    if total <= minimum:
        return [round(total, 3)]
    max_count = max(1, int(total // minimum))
    count = max(1, min(desired, max_count))
    base = total / float(count)
    slices = [round(base, 3) for _ in range(count)]
    slices[-1] = round(max(total - sum(slices[:-1]), 1.0), 3)
    return slices


def _build_mixed_stage_slices(
    *,
    options: XHSNurtureOptions,
    targeted_tasks: Sequence[XHSNurtureSearchTask],
    random_search_tasks: Sequence[XHSNurtureSearchTask],
) -> list[XHSNurtureStageSlice]:
    total_seconds = max(float(options.duration_minutes or 0.0), 0.1) * 60.0
    has_targeted = bool(targeted_tasks)
    has_search_random = bool(random_search_tasks)

    targeted_ratio = _normalize_ratio(options.mixed_targeted_ratio)
    if has_targeted:
        if targeted_ratio is None:
            targeted_ratio = min(0.45, 0.30 + (0.05 * max(int(options.target_notes_per_user or 1) - 1, 0)))
            if not has_search_random:
                targeted_ratio = min(0.55, max(targeted_ratio, 0.38))
    else:
        targeted_ratio = 0.0
    targeted_seconds = round(total_seconds * targeted_ratio, 3) if has_targeted else 0.0
    random_seconds = max(total_seconds - targeted_seconds, 0.0)

    home_feed_ratio = _normalize_ratio(options.mixed_home_feed_ratio)
    if home_feed_ratio is None:
        home_feed_ratio = 0.62
    if has_search_random:
        home_feed_seconds = round(random_seconds * home_feed_ratio, 3)
        search_random_seconds = round(max(random_seconds - home_feed_seconds, 0.0), 3)
    else:
        home_feed_seconds = round(random_seconds, 3)
        search_random_seconds = 0.0

    targeted_slices = _split_stage_budget(
        targeted_seconds,
        desired_count=max(1, min(max(int(options.target_notes_per_user or 1), 1), 4)),
        minimum_seconds=60.0,
    ) if has_targeted else []
    home_feed_slices = _split_stage_budget(
        home_feed_seconds,
        desired_count=2 if home_feed_seconds >= 180.0 else 1,
        minimum_seconds=60.0,
    ) if home_feed_seconds > 0 else []
    search_random_slices = _split_stage_budget(
        search_random_seconds,
        desired_count=2 if search_random_seconds >= 150.0 else 1,
        minimum_seconds=45.0,
    ) if search_random_seconds > 0 else []

    home_queue = [
        XHSNurtureStageSlice(
            stage_key=f"home_feed_random_{index + 1}",
            stage_label=f"主页随机浏览 {index + 1}",
            entry_mode="home_feed",
            allocated_seconds=seconds,
            browse_only=True,
        )
        for index, seconds in enumerate(home_feed_slices)
    ]
    search_random_queue = [
        XHSNurtureStageSlice(
            stage_key=f"search_random_{index + 1}",
            stage_label=f"搜索随机浏览 {index + 1}",
            entry_mode="search",
            allocated_seconds=seconds,
            browse_only=True,
            search_tasks=tuple(random_search_tasks),
        )
        for index, seconds in enumerate(search_random_slices)
    ]
    targeted_queue = [
        XHSNurtureStageSlice(
            stage_key=f"targeted_search_{index + 1}",
            stage_label=f"指定搜索 {index + 1}",
            entry_mode="search",
            allocated_seconds=seconds,
            browse_only=False,
            search_tasks=tuple(targeted_tasks),
            like=bool(options.like),
            collect=bool(options.collect),
            follow_author=bool(options.follow_author),
            allow_comment=bool(options.comment_pool),
        )
        for index, seconds in enumerate(targeted_slices)
    ]

    stages: list[XHSNurtureStageSlice] = []
    if home_queue:
        stages.append(home_queue.pop(0))

    while targeted_queue or search_random_queue or home_queue:
        if targeted_queue:
            stages.append(targeted_queue.pop(0))

        if search_random_queue:
            stages.append(search_random_queue.pop(0))
        elif home_queue:
            stages.append(home_queue.pop(0))

        if targeted_queue:
            stages.append(targeted_queue.pop(0))

        if home_queue:
            stages.append(home_queue.pop(0))
        elif search_random_queue:
            stages.append(search_random_queue.pop(0))

    return stages


def _estimate_mixed_stage_iteration_limit(stage: XHSNurtureStageSlice) -> int:
    allocated_seconds = max(float(stage.allocated_seconds or 0.0), 30.0)
    if stage.entry_mode == "home_feed":
        base_seconds = 55.0
    elif stage.browse_only:
        base_seconds = 45.0
    else:
        base_seconds = 40.0
    return max(1, min(6, int(math.ceil(allocated_seconds / base_seconds))))


def _run_nurture_sync(
    runtime: XHSNurtureRuntime,
    *,
    options: XHSNurtureOptions,
    stop_event: threading.Event | None = None,
    stop_requested: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from xhs_nurture_flow import (
        build_interaction_flow,
        build_own_identities,
        collect_profile_with_retry,
        configure_interaction_flow_task,
        export_interaction_flow_task_state,
        prepare_home_feed_session,
        prepare_interaction_session,
        recover_home_feed_session,
        recover_interaction_session,
        run_home_feed_browse_iteration,
        restore_interaction_flow_task_state,
        run_probe_style_iteration,
        write_json,
    )
    from xiaohongshu_interact_note import _match_priority_blogger

    started_at = datetime.now().timestamp()
    cooperative_stop_event = stop_event or threading.Event()

    def _stop_requested() -> bool:
        if cooperative_stop_event.is_set():
            return True
        if stop_requested is None:
            return False
        try:
            return bool(stop_requested())
        except Exception:  # noqa: BLE001
            # 停止检查本身不应让设备线程异常退出；下一个安全边界会继续检查。
            return False
    effective_cloud_name = str(runtime.cloud_name or f"{runtime.host}:{runtime.adb_port}").strip()
    cloud_slug = re.sub(r"[^0-9A-Za-z_-]+", "-", effective_cloud_name).strip("-")[:48] or f"adb{runtime.adb_port}"
    run_id = (
        datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        + f"_{cloud_slug}_{uuid.uuid4().hex[:6]}_post_register_nurture"
    )
    run_dir = RUN_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    summary_path = run_dir / "summary.json"

    def _cancelled_before_flow_payload(profile: dict[str, Any] | None = None) -> dict[str, Any]:
        payload = {
            "success": False,
            "cancelled": True,
            "stop_requested": True,
            "error": "养号已安全停止",
            "run_id": run_id,
            "run_dir": str(run_dir),
            "device": {
                "cloud_ip": runtime.host,
                "adb_port": int(runtime.adb_port),
                "cloud_name": effective_cloud_name,
            },
            "final_profile": dict(profile or {}),
            "nurture": {
                "cancelled": True,
                "stop_requested": True,
                "iterations_total": 0,
                "iterations_success": 0,
                "iterations_failed": 0,
                "iterations": [],
                "comments_sent_count": 0,
                "target_note_processed": 0,
                "search_task_progress": [],
                "error": "养号已安全停止",
            },
            "started_at": datetime.fromtimestamp(started_at).astimezone().isoformat(timespec="seconds"),
            "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            "duration_seconds": round(datetime.now().timestamp() - started_at, 3),
        }
        write_json(summary_path, payload)
        payload["summary_file"] = str(summary_path)
        return payload

    if _stop_requested():
        return _cancelled_before_flow_payload()

    execution_strategy = _normalize_execution_strategy(options.execution_strategy)
    search_tasks = _normalize_search_tasks(options)
    search_tasks = _collapse_same_keyword_target_tasks(search_tasks)
    browse_entry_mode = _normalize_browse_entry_mode(options.browse_entry_mode)
    home_feed_mode = execution_strategy == "single" and browse_entry_mode == "home_feed"
    if not search_tasks and options.random_search_keywords and not home_feed_mode:
        search_tasks = [
            XHSNurtureSearchTask(
                keyword=keyword,
                target_users=(),
                note_title_keywords=(),
            )
            for keyword in _normalize_random_search_keywords(options.random_search_keywords)
        ]
    if execution_strategy == "single" and not search_tasks and not home_feed_mode:
        raise RuntimeError("至少需要一组有效的搜索词")

    try:
        initial_profile = _run_with_timeout(
            collect_profile_with_retry,
            runtime.host,
            int(runtime.adb_port),
            attempts=2,
            delay_seconds=1.5,
            timeout_seconds=24.0,
        ) or {}
    except Exception:  # noqa: BLE001
        initial_profile = {}
    if _stop_requested():
        return _cancelled_before_flow_payload(initial_profile)
    own_identities = build_own_identities(initial_profile)
    global_priority_blogger_whitelist: list[str] = []
    try:
        from app.services.xhs_nurture_settings import get_priority_blogger_whitelist

        global_priority_blogger_whitelist = _normalize_target_users(
            get_priority_blogger_whitelist()
        )
    except (ImportError, AttributeError, OSError, TypeError, ValueError):
        global_priority_blogger_whitelist = []
    priority_blogger_whitelist = _normalize_target_users(
        [
            *global_priority_blogger_whitelist,
            *(options.priority_blogger_whitelist or ()),
        ]
    )
    if own_identities:
        own_identity_set = {_normalize_identity_text(item) for item in own_identities if _normalize_identity_text(item)}
        priority_blogger_whitelist = [
            blogger
            for blogger in priority_blogger_whitelist
            if not any(
                _match_priority_blogger(identity, [blogger])
                for identity in own_identities
            )
        ]
        filtered_tasks: list[XHSNurtureSearchTask] = []
        for task in search_tasks:
            filtered_users = [
                user
                for user in task.target_users
                if _normalize_identity_text(user) not in own_identity_set
            ]
            if task.target_users and not filtered_users and not task.note_title_keywords:
                continue
            filtered_tasks.append(
                XHSNurtureSearchTask(
                    keyword=task.keyword,
                    target_users=tuple(filtered_users),
                    note_title_keywords=tuple(task.note_title_keywords),
                    target_note_specs=tuple(getattr(task, "target_note_specs", ()) or ()),
                )
            )
            if getattr(task, "target_note_specs", None):
                filtered_specs = []
                for raw_spec in getattr(task, "target_note_specs", ()) or ():
                    spec_users = [
                        user
                        for user in (raw_spec.get("target_users") or [])
                        if _normalize_identity_text(user) not in own_identity_set
                    ]
                    if (raw_spec.get("target_users") or []) and not spec_users:
                        continue
                    filtered_specs.append({**raw_spec, "target_users": spec_users})
                object.__setattr__(filtered_tasks[-1], "target_note_specs", tuple(filtered_specs))
        search_tasks = filtered_tasks
    if execution_strategy == "single" and not search_tasks and not home_feed_mode:
        raise RuntimeError("养号目标与当前账号重复，过滤后已无有效目标用户")

    explicit_targeted_tasks = [
        task
        for task in search_tasks
        if _task_has_target_requirements(task)
    ]
    targeted_tasks = (
        explicit_targeted_tasks
        if execution_strategy == "mixed_first_session"
        else (explicit_targeted_tasks or list(search_tasks))
    )
    targeted_task_limit = _normalize_targeted_task_limit(options.targeted_task_limit)
    if targeted_task_limit is not None:
        targeted_tasks = targeted_tasks[:targeted_task_limit] if targeted_task_limit > 0 else []
    random_search_tasks = _build_random_search_tasks(options, search_tasks)
    mixed_stage_slices = (
        _build_mixed_stage_slices(
            options=options,
            targeted_tasks=targeted_tasks,
            random_search_tasks=random_search_tasks,
        )
        if execution_strategy == "mixed_first_session"
        else []
    )
    if execution_strategy == "mixed_first_session" and not mixed_stage_slices:
        raise RuntimeError("首轮混合养号缺少可执行阶段")

    tracked_tasks = list(
        explicit_targeted_tasks
        if execution_strategy == "single"
        else targeted_tasks
    )
    target_note_package_mode = bool(tracked_tasks) and all(
        _task_has_link_target_note_specs(task) for task in tracked_tasks
    )
    first_task_candidates = tracked_tasks or random_search_tasks or search_tasks
    first_task = first_task_candidates[0] if first_task_candidates else None

    try:
        flow = build_interaction_flow(
            cloud_ip=runtime.host,
            adb_port=int(runtime.adb_port),
            cloud_name=effective_cloud_name,
            keyword=first_task.keyword if first_task else "",
            target_users=list(first_task.target_users) if first_task else [],
            priority_blogger_whitelist=priority_blogger_whitelist,
            target_note_title_keywords=list(first_task.note_title_keywords) if first_task else None,
            target_note_specs=list(getattr(first_task, "target_note_specs", ()) or ()) if first_task else None,
            target_notes_per_user=max(int(options.target_notes_per_user or 1), 1),
            search_max_scrolls=max(int(options.search_max_scrolls or 0), 0),
            search_scroll_speed_factor=max(float(options.search_scroll_speed_factor or 1.0), 0.5),
            min_dwell_seconds=max(float(options.min_dwell_seconds or 1.0), 1.0),
            max_dwell_seconds=max(float(options.max_dwell_seconds or 1.0), max(float(options.min_dwell_seconds or 1.0), 1.0)),
            min_note_swipes=max(int(options.min_note_swipes or 0), 0),
            max_note_swipes=max(int(options.max_note_swipes or 0), max(int(options.min_note_swipes or 0), 0)),
            like=bool(options.like) if execution_strategy == "mixed_first_session" else (not home_feed_mode) and bool(options.like),
            collect=bool(options.collect) if execution_strategy == "mixed_first_session" else (not home_feed_mode) and bool(options.collect),
            comment_pool=[str(item or "").strip() for item in (options.comment_pool or ()) if str(item or "").strip()],
            max_comments=(
                max(0, int(options.max_comments))
                if options.max_comments is not None
                else None
            ),
            follow_author=(
                bool(options.follow_author)
                and not home_feed_mode
                and not bool(options.browse_only)
            ) if execution_strategy != "mixed_first_session" else bool(options.follow_author),
            browse_only=False if execution_strategy == "mixed_first_session" else bool(options.browse_only or home_feed_mode),
            fast_action_confirm=bool(options.fast_action_confirm),
            run_dir=run_dir,
            own_identities=own_identities,
        )
    except Exception:  # noqa: BLE001
        if _stop_requested():
            return _cancelled_before_flow_payload(initial_profile)
        raise
    if _stop_requested():
        # build 成功和任何 prepare/ensure UI 之间再设一道取消边界。
        return _cancelled_before_flow_payload(initial_profile)

    total_duration_seconds = max(float(options.duration_minutes or 0.0), 0.1) * 60.0
    deadline = datetime.now().timestamp() + total_duration_seconds
    iterations: list[dict[str, Any]] = []
    stage_plan_records = [
        {
            "stage_key": item.stage_key,
            "stage_label": item.stage_label,
            "entry_mode": item.entry_mode,
            "allocated_seconds": round(float(item.allocated_seconds), 3),
            "browse_only": bool(item.browse_only),
            "follow_author": bool(item.follow_author),
            "task_count": len(item.search_tasks or ()),
        }
        for item in mixed_stage_slices
    ]
    consecutive_failures = 0
    fatal_stop_error = ""
    iteration_index = 0
    planned_iterations = max(int(options.max_iterations or 1), 1)
    if execution_strategy == "mixed_first_session" and mixed_stage_slices:
        planned_iterations = max(planned_iterations, len(mixed_stage_slices))
    search_task_progress: list[dict[str, Any]] = []
    remaining_search_tasks: list[dict[str, Any]] = []
    current_session_mode = ""
    last_random_search_keyword = ""
    random_picker = random.Random()
    task_cursor = 0
    task_completion: dict[TaskKey, bool] = {}
    task_expansion_completion: dict[TaskKey, bool] = {}
    task_states: dict[TaskKey, dict[str, Any]] = {}
    task_exhausted_keys: set[TaskKey] = set()
    task_exhausted_reasons: dict[TaskKey, str] = {}
    task_runtime_failed_keys: set[TaskKey] = set()

    def _fatal_error_mode(error: Any) -> str:
        message = str(error or "")
        if "检测到小红书安全限制页面" in message:
            return "fatal_account_safety_restriction"
        if "主搜索词提交失败，已停止当前任务包" in message:
            return "fatal_main_search_submit"
        if "搜索上下文恢复失败，已停止当前任务包" in message:
            return "fatal_search_context_restore"
        if "恢复失败" in message and "禁止重启" in message:
            return "fatal_recovery_forbidden"
        if "任务切换搜索词失败" in message:
            return "fatal_search_task_switch"
        return ""

    def _is_fatal_search_submit_error(exc: Exception) -> bool:
        return bool(_fatal_error_mode(exc))

    def _is_target_note_not_found_error(exc: Exception) -> bool:
        message = str(exc)
        return any(
            marker in message
            for marker in (
                "未在搜索结果笔记流中命中目标作者笔记",
                "未在搜索结果笔记流中命中符合标题关键词的笔记",
                "未在搜索结果笔记流中命中目标笔记",
                "未在搜索结果笔记流中命中可互动笔记",
            )
        )

    def _should_stop_iterations() -> bool:
        return _stop_requested() or bool(fatal_stop_error) or (
            options.max_consecutive_failures > 0
            and consecutive_failures >= int(options.max_consecutive_failures)
        )

    def _task_key(item: XHSNurtureSearchTask) -> TaskKey:
        return (
            str(item.keyword or "").strip(),
            tuple(str(user or "").strip() for user in item.target_users if str(user or "").strip()),
            tuple(str(title or "").strip() for title in item.note_title_keywords if str(title or "").strip()),
            tuple(
                _target_note_spec_key(spec, default_keyword=item.keyword)
                for spec in (getattr(item, "target_note_specs", ()) or ())
                if isinstance(spec, dict) and _target_note_spec_key(spec, default_keyword=item.keyword)
            ),
        )

    def _spec_counts_advanced(before: dict[str, Any], after: dict[str, Any]) -> bool:
        for key, value in after.items():
            if int(value or 0) > int(before.get(key, 0) or 0):
                return True
        return False

    def _partial_action_failed_spec_keys(task_key: TaskKey | None) -> set[str]:
        if task_key is None:
            return set()
        state = task_states.get(task_key) or {}
        return {
            str(item or "").strip()
            for item in (state.get("partial_action_failed_target_spec_keys") or [])
            if str(item or "").strip()
        }

    def _mark_task_exhausted(task_key: TaskKey, *, reason: str = "当前搜索词无新增命中", runtime_failed: bool = False) -> None:
        nonlocal task_cursor
        task_exhausted_keys.add(task_key)
        task_exhausted_reasons[task_key] = str(reason or "").strip() or "当前搜索词无新增命中"
        if runtime_failed:
            task_runtime_failed_keys.add(task_key)
        for index, item in enumerate(tracked_tasks):
            if _task_key(item) == task_key:
                task_cursor = (index + 1) % max(len(tracked_tasks), 1)
                break

    for task in tracked_tasks:
        task_key = _task_key(task)
        task_completion[task_key] = False
        task_expansion_completion[task_key] = False
        task_states[task_key] = {
            "target_processed_counts": {
                str(user or "").strip(): 0
                for user in task.target_users
                if str(user or "").strip()
            },
            "target_title_processed_counts": {
                str(title or "").strip(): 0
                for title in task.note_title_keywords
                if str(title or "").strip()
            },
            "target_spec_processed_counts": {
                _target_note_spec_key(spec, default_keyword=task.keyword): 0
                for spec in (getattr(task, "target_note_specs", ()) or ())
                if isinstance(spec, dict) and _target_note_spec_key(spec, default_keyword=task.keyword)
            },
            "processed_card_signatures": [],
            "rejected_card_signatures": [],
        }

    def _sleep_between_iterations() -> None:
        if datetime.now().timestamp() >= deadline or _stop_requested():
            return
        sleep_deadline = min(
            deadline,
            datetime.now().timestamp() + max(1.0, float(options.iteration_gap_seconds or 1.0)),
        )
        while datetime.now().timestamp() < sleep_deadline and not _stop_requested():
            cooperative_stop_event.wait(
                min(0.25, max(sleep_deadline - datetime.now().timestamp(), 0.0))
            )

    def _ensure_session_mode(mode: str) -> None:
        nonlocal current_session_mode
        if current_session_mode == mode:
            return
        if mode == "home_feed":
            prepare_home_feed_session(flow)
        else:
            prepare_interaction_session(flow)
        current_session_mode = mode

    def _pick_next_task() -> tuple[XHSNurtureSearchTask, TaskKey, str, int] | None:
        nonlocal task_cursor
        if not tracked_tasks:
            return None
        pending_requirement_keys = {
            _task_key(task)
            for task in tracked_tasks
            if not task_completion.get(_task_key(task), False)
            and _task_key(task) not in task_exhausted_keys
        }
        if pending_requirement_keys:
            candidate_keys = pending_requirement_keys
            phase = "requirements"
        else:
            pending_expansion_keys = {
                _task_key(task)
                for task in tracked_tasks
                if not task_expansion_completion.get(_task_key(task), False)
                and _task_key(task) not in task_exhausted_keys
            }
            if not pending_expansion_keys:
                return None
            candidate_keys = pending_expansion_keys
            phase = "expansion"

        if target_note_package_mode:
            total_tasks = len(tracked_tasks)
            for offset in range(total_tasks):
                index = (task_cursor + offset) % total_tasks
                task = tracked_tasks[index]
                task_key = _task_key(task)
                if task_key not in candidate_keys:
                    continue
                task_cursor = index
                return task, task_key, phase, len(candidate_keys)

        total_tasks = len(tracked_tasks)
        for offset in range(total_tasks):
            index = (task_cursor + offset) % total_tasks
            task = tracked_tasks[index]
            task_key = _task_key(task)
            if task_key not in candidate_keys:
                continue
            task_cursor = (index + 1) % max(total_tasks, 1)
            return task, task_key, phase, len(candidate_keys)
        return None

    def _pick_random_search_task() -> XHSNurtureSearchTask | None:
        nonlocal last_random_search_keyword
        if not random_search_tasks:
            return None
        switch_probability = _normalize_ratio(options.random_search_switch_probability)
        if switch_probability is None:
            switch_probability = 0.75
        if len(random_search_tasks) == 1:
            task = random_search_tasks[0]
        else:
            should_switch = not last_random_search_keyword or random_picker.random() < switch_probability
            if should_switch:
                candidate_pool = [
                    item for item in random_search_tasks
                    if _normalize_identity_text(item.keyword) != _normalize_identity_text(last_random_search_keyword)
                ] or list(random_search_tasks)
                task = random_picker.choice(candidate_pool)
            else:
                retained = next(
                    (
                        item
                        for item in random_search_tasks
                        if _normalize_identity_text(item.keyword) == _normalize_identity_text(last_random_search_keyword)
                    ),
                    None,
                )
                task = retained or random_picker.choice(list(random_search_tasks))
        last_random_search_keyword = task.keyword
        return task

    def _run_home_iteration(
        *,
        iteration_phase: str,
        allocated_seconds: float,
        stage_key: str = "",
        stage_label: str = "",
    ) -> None:
        nonlocal consecutive_failures, fatal_stop_error
        iter_started = datetime.now().timestamp()
        iteration_deadline = min(deadline, iter_started + max(30.0, float(allocated_seconds or 0.0)))
        try:
            _ensure_session_mode("home_feed")
            result = run_home_feed_browse_iteration(
                flow,
                iteration_index=iteration_index,
                max_feed_swipes=max(int(options.search_max_scrolls or 0), 3),
                min_dwell_seconds=max(float(options.min_dwell_seconds or 1.0), 1.0),
                max_dwell_seconds=max(float(options.max_dwell_seconds or 1.0), max(float(options.min_dwell_seconds or 1.0), 1.0)),
                min_note_swipes=max(int(options.min_note_swipes or 0), 0),
                max_note_swipes=max(int(options.max_note_swipes or 0), max(int(options.min_note_swipes or 0), 0)),
                deadline_timestamp=iteration_deadline,
                stop_requested=_stop_requested,
            )
            consecutive_failures = 0
            iterations.append(
                {
                    "iteration": iteration_index,
                    "phase": iteration_phase,
                    "stage_key": stage_key or iteration_phase,
                    "stage_label": stage_label or iteration_phase,
                    "entry_mode": "home_feed",
                    "allocated_seconds": round(max(30.0, float(allocated_seconds or 0.0)), 3),
                    "started_at": datetime.fromtimestamp(iter_started).astimezone().isoformat(timespec="seconds"),
                    "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "duration_seconds": round(datetime.now().timestamp() - iter_started, 3),
                    "success": bool(result.get("processed_notes", 0)),
                    "feed_swipes": int(result.get("feed_swipes") or 0),
                    "opened_notes": int(result.get("opened_notes") or 0),
                    "detail_scrolls_total": int(result.get("detail_scrolls_total") or 0),
                    "browse_seconds_total": float(result.get("browse_seconds_total") or 0.0),
                    "skipped_profile_entries": int(result.get("skipped_profile_entries") or 0),
                    "skipped_open_failures": int(result.get("skipped_open_failures") or 0),
                    "interaction_log_file": str(flow.recorder.log_file_path),
                    "interaction_summary_file": str(flow.recorder.summary_file_path),
                }
            )
        except Exception as exc:  # noqa: BLE001
            fatal_mode = _fatal_error_mode(exc)
            fatal_error = bool(fatal_mode)
            if fatal_error:
                recovery_mode = fatal_mode
                recovery_error = ""
                stopped_during_error = False
                fatal_stop_error = str(exc)
            else:
                recovery_mode, recovery_error, stopped_during_error = _recover_iteration_after_error(
                    stop_requested=_stop_requested,
                    recover_session=lambda: recover_home_feed_session(flow, iteration_index),
                )
            if not stopped_during_error and not fatal_error:
                consecutive_failures += 1
            iterations.append(
                {
                    "iteration": iteration_index,
                    "phase": iteration_phase,
                    "stage_key": stage_key or iteration_phase,
                    "stage_label": stage_label or iteration_phase,
                    "entry_mode": "home_feed",
                    "allocated_seconds": round(max(30.0, float(allocated_seconds or 0.0)), 3),
                    "started_at": datetime.fromtimestamp(iter_started).astimezone().isoformat(timespec="seconds"),
                    "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "duration_seconds": round(datetime.now().timestamp() - iter_started, 3),
                    "success": False,
                    "error": str(exc),
                    "recovery_mode": recovery_mode,
                    "recovery_error": recovery_error,
                }
            )

    def _run_search_iteration(
        *,
        task: XHSNurtureSearchTask,
        task_key: TaskKey | None,
        iteration_phase: str,
        allocated_seconds: float,
        allow_like: bool,
        allow_collect: bool,
        allow_comment: bool,
        allow_follow_author: bool,
        stage_key: str = "",
        stage_label: str = "",
    ) -> None:
        nonlocal consecutive_failures, fatal_stop_error, task_cursor
        iter_started = datetime.now().timestamp()
        iteration_deadline = min(deadline, iter_started + max(30.0, float(allocated_seconds or 0.0)))
        before_spec_counts: dict[str, Any] = {}
        effective_follow_author = bool(
            allow_follow_author
            and options.follow_author
            and not bool(options.browse_only)
            and _task_has_target_requirements(task)
        )
        try:
            _configure_search_task_before_session(
                flow,
                task,
                task_state=task_states.get(task_key) if task_key is not None else None,
                should_restore_state=task_key is not None,
                configure_task=configure_interaction_flow_task,
                restore_task_state=restore_interaction_flow_task_state,
                ensure_session_mode=_ensure_session_mode,
            )
            before_spec_counts = dict(
                ((task_states.get(task_key) or {}).get("target_spec_processed_counts") or {})
            ) if task_key is not None else {}
            flow.config.follow_author = effective_follow_author
            minimum_target_dwell = 4.0 if target_note_package_mode else 1.0
            effective_min_dwell = max(
                float(options.min_dwell_seconds or minimum_target_dwell),
                minimum_target_dwell,
            )
            result = run_probe_style_iteration(
                flow,
                iteration_index=iteration_index,
                target_notes_per_user=max(
                    1,
                    int(options.target_notes_per_user or 1)
                    if _task_has_target_requirements(task)
                    else min(max(int(options.target_notes_per_user or 1), 1), 2),
                ),
                search_max_scrolls=max(int(options.search_max_scrolls or 0), 0),
                min_dwell_seconds=effective_min_dwell,
                max_dwell_seconds=max(
                    float(options.max_dwell_seconds or effective_min_dwell),
                    effective_min_dwell,
                ),
                min_note_swipes=max(int(options.min_note_swipes or 0), 0),
                max_note_swipes=max(int(options.max_note_swipes or 0), max(int(options.min_note_swipes or 0), 0)),
                like=allow_like,
                collect=allow_collect,
                allow_comment=allow_comment,
                allow_follow_author=effective_follow_author,
                deadline_timestamp=iteration_deadline,
                stop_requested=_stop_requested,
            )
            has_requirements = _task_has_target_requirements(task)
            iteration_completed_all_targets = bool(result.get("completed_all_targets")) if has_requirements else bool(result.get("processed_notes", 0))
            iteration_remaining_target_users = list(result.get("remaining_target_users") or [])
            iteration_remaining_target_titles = list(result.get("remaining_target_title_keywords") or [])
            if task_key is not None:
                task_states[task_key] = export_interaction_flow_task_state(flow)
                after_spec_counts = dict(task_states[task_key].get("target_spec_processed_counts") or {})
                task_completion[task_key] = flow._all_search_requirements_completed() if has_requirements else bool(result.get("processed_notes", 0))
                task_expansion_completion[task_key] = flow._all_search_expansion_targets_completed() if has_requirements else bool(result.get("processed_notes", 0))
                if (
                    target_note_package_mode
                    and not task_completion.get(task_key, False)
                    and not bool(result.get("deadline_reached"))
                    and not bool(result.get("stop_requested"))
                    and not _stop_requested()
                ):
                    # 笔记已命中但赞藏未确认，不能伪装成“未找到”。
                    # 保留任务为可重试，下一轮继续未提交的标题兜底路径。
                    if not _partial_action_failed_spec_keys(task_key):
                        _mark_task_exhausted(
                            task_key,
                            reason=(
                                "not_found_after_all_searches"
                                if _spec_counts_advanced(before_spec_counts, after_spec_counts)
                                else "当前搜索词无新增命中"
                            ),
                        )
            consecutive_failures = 0
            iterations.append(
                {
                    "iteration": iteration_index,
                    "phase": iteration_phase,
                    "stage_key": stage_key or iteration_phase,
                    "stage_label": stage_label or iteration_phase,
                    "entry_mode": "search",
                    "keyword": task.keyword,
                    "target_users": list(task.target_users),
                    "note_title_keywords": list(task.note_title_keywords),
                    "follow_author": effective_follow_author,
                    "allocated_seconds": round(max(30.0, float(allocated_seconds or 0.0)), 3),
                    "started_at": datetime.fromtimestamp(iter_started).astimezone().isoformat(timespec="seconds"),
                    "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "duration_seconds": round(datetime.now().timestamp() - iter_started, 3),
                    "success": iteration_completed_all_targets,
                    "processed_target_counts": result.get("processed_target_counts"),
                    "processed_target_title_counts": result.get("processed_target_title_counts"),
                    "completed_all_targets": result.get("completed_all_targets"),
                    "completed_all_expansion_targets": (
                        task_expansion_completion.get(task_key, False)
                        if task_key is not None
                        else iteration_completed_all_targets
                    ),
                    "remaining_target_users": iteration_remaining_target_users,
                    "remaining_target_title_keywords": iteration_remaining_target_titles,
                    "interaction_log_file": str(flow.recorder.log_file_path),
                    "interaction_summary_file": str(flow.recorder.summary_file_path),
                    **(
                        {
                            "error": "；".join(
                                part
                                for part in [
                                    (
                                        f"仍有未完成目标用户: {', '.join(iteration_remaining_target_users)}"
                                        if iteration_remaining_target_users
                                        else ""
                                    ),
                                    (
                                        f"仍有未完成标题关键词: {', '.join(iteration_remaining_target_titles)}"
                                        if iteration_remaining_target_titles
                                        else ""
                                    ),
                                ]
                                if part
                            )
                        }
                        if (
                            has_requirements
                            and not iteration_completed_all_targets
                            and (iteration_remaining_target_users or iteration_remaining_target_titles)
                        )
                        else {}
                    ),
                }
            )
        except Exception as exc:  # noqa: BLE001
            after_spec_counts: dict[str, Any] = {}
            if task_key is not None:
                task_states[task_key] = export_interaction_flow_task_state(flow)
                after_spec_counts = dict(task_states[task_key].get("target_spec_processed_counts") or {})
                task_completion[task_key] = flow._all_search_requirements_completed() if _task_has_target_requirements(task) else False
                task_expansion_completion[task_key] = flow._all_search_expansion_targets_completed() if _task_has_target_requirements(task) else False
            target_note_not_found = (
                target_note_package_mode
                and task_key is not None
                and not task_completion.get(task_key, False)
                and not _spec_counts_advanced(before_spec_counts, after_spec_counts)
                and not _partial_action_failed_spec_keys(task_key)
                and _is_target_note_not_found_error(exc)
            )
            partial_action_pending = bool(_partial_action_failed_spec_keys(task_key))
            fatal_mode = _fatal_error_mode(exc)
            fatal_error = bool(fatal_mode)
            fatal_message = str(exc)
            stopped_during_error = _stop_requested()
            if stopped_during_error:
                recovery_mode = "stop_requested"
                recovery_error = ""
            elif fatal_error:
                recovery_mode = fatal_mode
                recovery_error = ""
            elif partial_action_pending:
                recovery_mode = "partial_action_failed"
                recovery_error = ""
            elif target_note_not_found:
                recovery_mode = "not_found_after_all_searches"
                recovery_error = ""
            else:
                recovery_mode, recovery_error, stopped_during_error = _recover_iteration_after_error(
                    stop_requested=_stop_requested,
                    recover_session=lambda: recover_interaction_session(flow, iteration_index),
                )
                recovery_fatal_mode = _fatal_error_mode(recovery_error)
                if recovery_fatal_mode:
                    fatal_error = True
                    fatal_mode = recovery_fatal_mode
                    fatal_message = str(recovery_error)
                    recovery_mode = recovery_fatal_mode
                if not stopped_during_error:
                    consecutive_failures += 1
            iterations.append(
                {
                    "iteration": iteration_index,
                    "phase": iteration_phase,
                    "stage_key": stage_key or iteration_phase,
                    "stage_label": stage_label or iteration_phase,
                    "entry_mode": "search",
                    "keyword": task.keyword,
                    "target_users": list(task.target_users),
                    "note_title_keywords": list(task.note_title_keywords),
                    "follow_author": effective_follow_author,
                    "allocated_seconds": round(max(30.0, float(allocated_seconds or 0.0)), 3),
                    "started_at": datetime.fromtimestamp(iter_started).astimezone().isoformat(timespec="seconds"),
                    "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "duration_seconds": round(datetime.now().timestamp() - iter_started, 3),
                    "success": False,
                    "error": fatal_message if fatal_error else str(exc),
                    "recovery_mode": recovery_mode,
                    "recovery_error": recovery_error,
                }
            )
            if stopped_during_error:
                return
            if fatal_error:
                if target_note_package_mode and task_key is not None:
                    _mark_task_exhausted(
                        task_key,
                        reason=fatal_message or "目标笔记搜索运行异常",
                        runtime_failed=True,
                    )
                fatal_stop_error = fatal_message
            elif partial_action_pending:
                pass
            elif target_note_not_found:
                _mark_task_exhausted(task_key, reason=str(exc) or "not_found_after_all_searches")
            elif (
                target_note_package_mode
                and task_key is not None
                and not task_completion.get(task_key, False)
                and not _spec_counts_advanced(before_spec_counts, after_spec_counts)
            ):
                _mark_task_exhausted(task_key, reason=str(exc) or "目标笔记搜索运行异常", runtime_failed=True)

    if execution_strategy == "mixed_first_session":
        for stage in mixed_stage_slices:
            if datetime.now().timestamp() >= deadline:
                break
            stage_deadline = min(
                deadline,
                datetime.now().timestamp()
                + min(
                    max(30.0, float(stage.allocated_seconds or 0.0)),
                    max(deadline - datetime.now().timestamp(), 1.0),
                ),
            )
            stage_iteration_limit = _estimate_mixed_stage_iteration_limit(stage)
            stage_iteration_count = 0
            while datetime.now().timestamp() < stage_deadline and stage_iteration_count < stage_iteration_limit:
                if _should_stop_iterations():
                    break
                remaining_stage_seconds = max(stage_deadline - datetime.now().timestamp(), 1.0)
                remaining_stage_iterations = max(stage_iteration_limit - stage_iteration_count, 1)
                allocated_seconds = min(
                    remaining_stage_seconds,
                    max(30.0, remaining_stage_seconds / float(remaining_stage_iterations)),
                )
                iteration_index += 1
                stage_iteration_count += 1
                if stage.entry_mode == "home_feed":
                    _run_home_iteration(
                        iteration_phase="home_feed_random",
                        allocated_seconds=allocated_seconds,
                        stage_key=stage.stage_key,
                        stage_label=stage.stage_label,
                    )
                elif stage.browse_only:
                    random_task = _pick_random_search_task()
                    if random_task:
                        _run_search_iteration(
                            task=random_task,
                            task_key=None,
                            iteration_phase="search_random",
                            allocated_seconds=allocated_seconds,
                            allow_like=False,
                            allow_collect=False,
                            allow_comment=False,
                            allow_follow_author=False,
                            stage_key=stage.stage_key,
                            stage_label=stage.stage_label,
                        )
                    else:
                        _run_home_iteration(
                            iteration_phase="home_feed_random",
                            allocated_seconds=allocated_seconds,
                            stage_key=stage.stage_key,
                            stage_label=f"{stage.stage_label}（回退首页）",
                        )
                else:
                    next_task = _pick_next_task()
                    if next_task:
                        task, task_key, phase, _ = next_task
                        _run_search_iteration(
                            task=task,
                            task_key=task_key,
                            iteration_phase=phase,
                            allocated_seconds=allocated_seconds,
                            allow_like=bool(stage.like),
                            allow_collect=bool(stage.collect),
                            allow_comment=bool(stage.allow_comment) and _task_has_target_requirements(task),
                            allow_follow_author=bool(stage.follow_author),
                            stage_key=stage.stage_key,
                            stage_label=stage.stage_label,
                        )
                    else:
                        _run_home_iteration(
                            iteration_phase="home_feed_random",
                            allocated_seconds=allocated_seconds,
                            stage_key=stage.stage_key,
                            stage_label=f"{stage.stage_label}（目标已完成）",
                        )
                if _should_stop_iterations():
                    break
                if datetime.now().timestamp() >= stage_deadline or datetime.now().timestamp() >= deadline:
                    break
                _sleep_between_iterations()
            if _should_stop_iterations():
                break

        while (
            tracked_tasks
            and datetime.now().timestamp() < deadline
            and iteration_index < planned_iterations + max(len(tracked_tasks), 1)
            and not _should_stop_iterations()
        ):
            next_task = _pick_next_task()
            if not next_task:
                break
            iteration_index += 1
            task, task_key, phase, pending_task_count = next_task
            remaining_time_seconds = max(deadline - datetime.now().timestamp(), 1.0)
            if target_note_package_mode:
                allocated_seconds = _target_note_package_slice_seconds(
                    task,
                    configured_slice_seconds=float(options.search_task_time_slice_seconds or 180.0),
                    remaining_time_seconds=remaining_time_seconds,
                )
            else:
                allocated_seconds = min(
                    max(45.0, remaining_time_seconds / float(max(1, pending_task_count))),
                    max(float(options.search_task_time_slice_seconds or 0.0), 60.0),
                )
            _run_search_iteration(
                task=task,
                task_key=task_key,
                iteration_phase=phase,
                allocated_seconds=allocated_seconds,
                allow_like=bool(options.like),
                allow_collect=bool(options.collect),
                allow_comment=_task_has_target_requirements(task) and any(str(item or "").strip() for item in (options.comment_pool or ())),
                allow_follow_author=True,
                stage_key="targeted_search_followup",
                stage_label="指定搜索补足",
            )
            if _should_stop_iterations():
                break
            _sleep_between_iterations()
    elif home_feed_mode:
        while datetime.now().timestamp() < deadline and iteration_index < planned_iterations and not _should_stop_iterations():
            iteration_index += 1
            iter_started = datetime.now().timestamp()
            remaining_time_seconds = max(deadline - iter_started, 1.0)
            remaining_iterations = max(planned_iterations - iteration_index + 1, 1)
            max_slice_seconds = max(float(options.search_task_time_slice_seconds or 0.0), 45.0)
            allocated_seconds = min(
                max(45.0, remaining_time_seconds / float(remaining_iterations)),
                max_slice_seconds,
            )
            _run_home_iteration(
                iteration_phase="home_feed",
                allocated_seconds=allocated_seconds,
                stage_key="home_feed",
                stage_label="主页随机浏览",
            )
            if _should_stop_iterations():
                break
            _sleep_between_iterations()
    else:
        if not tracked_tasks and random_search_tasks:
            while datetime.now().timestamp() < deadline and iteration_index < planned_iterations and not _should_stop_iterations():
                random_task = _pick_random_search_task()
                if not random_task:
                    break
                iteration_index += 1
                iter_started = datetime.now().timestamp()
                remaining_time_seconds = max(deadline - iter_started, 1.0)
                remaining_iterations = max(planned_iterations - iteration_index + 1, 1)
                max_task_slice_seconds = max(float(options.search_task_time_slice_seconds or 0.0), 60.0)
                allocated_seconds = min(
                    max(45.0, remaining_time_seconds / float(remaining_iterations)),
                    max_task_slice_seconds,
                )
                _run_search_iteration(
                    task=random_task,
                    task_key=None,
                    iteration_phase="search_random",
                    allocated_seconds=allocated_seconds,
                    allow_like=(not bool(options.browse_only)) and bool(options.like),
                    allow_collect=(not bool(options.browse_only)) and bool(options.collect),
                    allow_comment=False,
                    allow_follow_author=False,
                    stage_key="search_random",
                    stage_label="随机搜索浏览",
                )
                if _should_stop_iterations():
                    break
                _sleep_between_iterations()
        else:
            while datetime.now().timestamp() < deadline and iteration_index < planned_iterations and not _should_stop_iterations():
                next_task = _pick_next_task()
                if not next_task:
                    break
                iteration_index += 1
                iter_started = datetime.now().timestamp()
                task, task_key, iteration_phase, pending_task_count = next_task
                remaining_time_seconds = max(deadline - iter_started, 1.0)
                allocated_seconds = max(
                    60.0,
                    remaining_time_seconds / float(max(1, pending_task_count)),
                )
                max_task_slice_seconds = max(float(options.search_task_time_slice_seconds or 0.0), 60.0)
                if target_note_package_mode:
                    allocated_seconds = _target_note_package_slice_seconds(
                        task,
                        configured_slice_seconds=max_task_slice_seconds,
                        remaining_time_seconds=remaining_time_seconds,
                    )
                elif len(tracked_tasks) > 1 and pending_task_count > 1:
                    allocated_seconds = min(allocated_seconds, max_task_slice_seconds)
                if iteration_phase == "expansion":
                    expansion_cap_seconds = min(max_task_slice_seconds, 60.0)
                    allocated_seconds = min(allocated_seconds, max(30.0, expansion_cap_seconds))
                _run_search_iteration(
                    task=task,
                    task_key=task_key,
                    iteration_phase=iteration_phase,
                    allocated_seconds=allocated_seconds,
                    allow_like=(not bool(options.browse_only)) and bool(options.like),
                    allow_collect=(not bool(options.browse_only)) and bool(options.collect),
                    allow_comment=(
                        (not bool(options.browse_only))
                        and _task_has_target_requirements(task)
                        and any(str(item or "").strip() for item in (options.comment_pool or ()))
                    ),
                    allow_follow_author=True,
                    stage_key=iteration_phase,
                    stage_label=iteration_phase,
                )
                if _should_stop_iterations():
                    break
                _sleep_between_iterations()

    cancelled = _stop_requested()
    if cancelled:
        # 用户已要求停止，不再启动一次最终资料采集，避免线程退出被额外 UI 步骤拖延。
        final_profile = dict(initial_profile or {})
    else:
        try:
            final_profile = _run_with_timeout(
                collect_profile_with_retry,
                runtime.host,
                int(runtime.adb_port),
                attempts=2,
                delay_seconds=2.0,
                timeout_seconds=30.0,
            ) or {}
        except Exception as exc:  # noqa: BLE001
            final_profile = {"_collect_warning": str(exc)}

    successful_iterations = sum(1 for item in iterations if item.get("success"))
    run_success = False
    completed_all_required_targets = False
    all_search_tasks_attempted = False
    completed_with_unfound = False
    completed_with_runtime_failed = False
    completed_with_partial_action_failed = False
    unfound_search_tasks: list[dict[str, Any]] = []
    runtime_failed_search_tasks: list[dict[str, Any]] = []
    partial_action_failed_search_tasks: list[dict[str, Any]] = []
    target_note_package_summary: dict[str, Any] = {}
    target_note_processed = 0
    action_counts = dict(getattr(flow.recorder, "action_counts", {}) or {})
    priority_blogger_summary = _build_priority_blogger_summary(
        action_counts,
        priority_blogger_whitelist,
    )
    if home_feed_mode:
        completed_all_targets = successful_iterations > 0
        completed_all_expansion_targets = completed_all_targets
        completed_all_required_targets = completed_all_targets
        all_search_tasks_attempted = completed_all_targets
        run_success = completed_all_targets
        fallback_error = (
            ""
            if run_success
            else fatal_stop_error or "未完成任何一轮主页信息流浏览"
        )
    else:
        completed_all_targets = all(task_completion.values()) if task_completion else successful_iterations > 0
        completed_all_expansion_targets = all(task_expansion_completion.values()) if task_expansion_completion else completed_all_targets
        completed_all_required_targets = completed_all_targets
        for task in tracked_tasks:
            task_key = _task_key(task)
            state = task_states.get(task_key) or {}
            task_completed = bool(task_completion.get(task_key, False))
            task_attempted = task_completed or task_key in task_exhausted_keys
            task_runtime_failed = task_key in task_runtime_failed_keys
            exhausted_reason = task_exhausted_reasons.get(task_key, "")
            partial_action_failed_spec_keys = {
                str(item or "").strip()
                for item in (state.get("partial_action_failed_target_spec_keys") or [])
                if str(item or "").strip()
            }
            runtime_failed_spec_keys = {
                str(item or "").strip()
                for item in (state.get("runtime_failed_target_spec_keys") or [])
                if str(item or "").strip()
            }
            task_has_partial_action_failure = bool(partial_action_failed_spec_keys)
            task_attempted = bool(task_attempted or task_has_partial_action_failure)
            target_counts = {
                str(user or "").strip(): int((state.get("target_processed_counts") or {}).get(str(user or "").strip(), 0) or 0)
                for user in task.target_users
                if str(user or "").strip()
            }
            title_counts = {
                str(title or "").strip(): int((state.get("target_title_processed_counts") or {}).get(str(title or "").strip(), 0) or 0)
                for title in task.note_title_keywords
                if str(title or "").strip()
            }
            spec_counts = dict(state.get("target_spec_processed_counts") or {})
            spec_progress = []
            for raw_spec in getattr(task, "target_note_specs", ()) or ():
                users = [str(user or "").strip() for user in (raw_spec.get("target_users") or []) if str(user or "").strip()]
                titles = [str(title or "").strip() for title in (raw_spec.get("note_title_keywords") or []) if str(title or "").strip()]
                spec_key = _target_note_spec_key(raw_spec, default_keyword=task.keyword)
                processed_count = int(spec_counts.get(spec_key, 0) or 0)
                completed = processed_count >= max(int(options.target_notes_per_user or 1), 1)
                if processed_count > 0:
                    status = "completed" if completed else "partial"
                    target_note_processed += 1
                elif spec_key in partial_action_failed_spec_keys:
                    status = "partial_action_failed"
                elif spec_key in runtime_failed_spec_keys or task_runtime_failed:
                    status = "runtime_failed"
                elif task_attempted:
                    status = "not_found_after_all_searches"
                else:
                    status = "pending"
                spec_exhausted_reason = (
                    "标题兜底搜索切换失败"
                    if status == "runtime_failed" and spec_key in runtime_failed_spec_keys
                    else exhausted_reason
                )
                spec_progress.append(
                    {
                        "keyword": raw_spec.get("keyword") or task.keyword,
                        "note_id": str(raw_spec.get("note_id") or raw_spec.get("source_note_id") or "").strip(),
                        "note_url": str(raw_spec.get("note_url") or raw_spec.get("source_url") or raw_spec.get("url") or "").strip(),
                        "target_users": users,
                        "note_title_keywords": titles,
                        "processed_count": processed_count,
                        "completed": completed,
                        "status": status,
                        **(
                            {"exhausted_reason": spec_exhausted_reason}
                            if status in {"not_found_after_all_searches", "runtime_failed"} and spec_exhausted_reason
                            else {}
                        ),
                    }
                )
            remaining_users = [
                user
                for user in task.target_users
                if int(target_counts.get(str(user or "").strip(), 0) or 0) < max(int(options.target_notes_per_user or 1), 1)
            ]
            remaining_titles = [
                title
                for title in task.note_title_keywords
                if int(title_counts.get(str(title or "").strip(), 0) or 0) <= 0
            ]
            search_task_progress.append(
                {
                    "keyword": task.keyword,
                    "target_users": list(task.target_users),
                    "note_title_keywords": list(task.note_title_keywords),
                    "processed_target_counts": target_counts,
                    "processed_target_title_counts": title_counts,
                    "target_note_specs": spec_progress,
                    "processed_target_spec_counts": spec_counts,
                    "completed_all_targets": task_completed,
                    "completed_all_expansion_targets": bool(task_expansion_completion.get(task_key, False)),
                    "remaining_target_users": remaining_users,
                    "remaining_target_title_keywords": remaining_titles,
                    "attempted": task_attempted,
                    "exhausted": task_key in task_exhausted_keys,
                    "runtime_failed": task_runtime_failed,
                    "partial_action_failed": task_has_partial_action_failure,
                    "partial_action_failed_target_spec_keys": sorted(partial_action_failed_spec_keys),
                    **({"exhausted_reason": exhausted_reason} if exhausted_reason else {}),
                    "processed_card_count": len(state.get("processed_card_signatures") or []),
                }
            )
        for task in tracked_tasks:
            task_key = _task_key(task)
            task_completed = bool(task_completion.get(task_key, False))
            task_attempted = task_completed or task_key in task_exhausted_keys
            task_runtime_failed = task_key in task_runtime_failed_keys
            task_partial_action_failed = bool(_partial_action_failed_spec_keys(task_key))
            task_record = {
                "keyword": task.keyword,
                "target_users": list(task.target_users),
                "note_title_keywords": list(task.note_title_keywords),
                "target_note_specs": list(getattr(task, "target_note_specs", ()) or ()),
                "attempted": task_attempted,
                "exhausted": task_key in task_exhausted_keys,
                "runtime_failed": task_runtime_failed,
                "partial_action_failed": task_partial_action_failed,
                **({"exhausted_reason": task_exhausted_reasons.get(task_key, "")} if task_exhausted_reasons.get(task_key, "") else {}),
            }
            if task_completed:
                continue
            if target_note_package_mode and task_partial_action_failed:
                partial_action_failed_search_tasks.append(task_record)
            elif target_note_package_mode and task_attempted:
                if task_runtime_failed:
                    runtime_failed_search_tasks.append(task_record)
                else:
                    unfound_search_tasks.append(task_record)
            else:
                remaining_search_tasks.append(task_record)
        all_search_tasks_attempted = (
            all(
                task_completion.get(_task_key(task), False) or _task_key(task) in task_exhausted_keys
                for task in tracked_tasks
            )
            if tracked_tasks
            else completed_all_targets
        )
        if target_note_package_mode:
            found_specs = []
            unfound_specs = []
            runtime_failed_specs = []
            partial_action_failed_specs = []
            for item in search_task_progress:
                for spec in item.get("target_note_specs") or []:
                    if int(spec.get("processed_count") or 0) > 0:
                        found_specs.append(spec)
                    elif spec.get("status") == "runtime_failed":
                        runtime_failed_specs.append(spec)
                    elif spec.get("status") == "partial_action_failed":
                        partial_action_failed_specs.append(spec)
                    elif spec.get("status") == "not_found_after_all_searches":
                        unfound_specs.append(spec)
            completed_with_runtime_failed = bool(runtime_failed_specs or runtime_failed_search_tasks)
            completed_with_partial_action_failed = bool(
                partial_action_failed_specs or partial_action_failed_search_tasks
            )
            completed_with_unfound = all_search_tasks_attempted and bool(unfound_specs)
            target_note_package_summary = {
                "target_note_package_mode": True,
                "search_task_count": len(tracked_tasks),
                "attempted_search_task_count": sum(
                    1
                    for task in tracked_tasks
                    if task_completion.get(_task_key(task), False) or _task_key(task) in task_exhausted_keys
                ),
                "completed_search_task_count": sum(1 for value in task_completion.values() if value),
                "unfound_search_task_count": len(unfound_search_tasks),
                "runtime_failed_search_task_count": len(runtime_failed_search_tasks),
                "partial_action_failed_search_task_count": len(partial_action_failed_search_tasks),
                "target_note_total": sum(len(item.get("target_note_specs") or []) for item in search_task_progress),
                "target_note_found": len(found_specs),
                "target_note_unfound": len(unfound_specs),
                "target_note_runtime_failed": len(runtime_failed_specs),
                "target_note_partial_action_failed": len(partial_action_failed_specs),
                "completed_with_unfound": completed_with_unfound,
                "completed_with_runtime_failed": completed_with_runtime_failed,
                "completed_with_partial_action_failed": completed_with_partial_action_failed,
                "unfound_target_note_specs": unfound_specs,
                "runtime_failed_target_note_specs": runtime_failed_specs,
                "partial_action_failed_target_note_specs": partial_action_failed_specs,
                "action_counts": action_counts,
            }
            run_success = (
                bool(found_specs)
                and all_search_tasks_attempted
                and not completed_with_runtime_failed
                and not completed_with_partial_action_failed
            )
        else:
            run_success = completed_all_targets
        fallback_error = (
            ""
            if run_success
            else fatal_stop_error or (
                (
                    f"目标笔记包有 {len(partial_action_failed_search_tasks)} 组已命中，但赞藏动作未确认"
                    if partial_action_failed_search_tasks
                    else ""
                )
                or (
                    f"目标笔记包有 {len(runtime_failed_search_tasks)} 组搜索运行失败"
                    if runtime_failed_search_tasks
                    else ""
                )
                or (
                    "目标笔记已按任务包尝试完成，但没有处理到任何目标笔记"
                    if target_note_package_mode and all_search_tasks_attempted and target_note_processed <= 0
                    else ""
                )
                or (
                    f"目标笔记已按任务包尝试完成，仍有 {len(unfound_search_tasks)} 组未找到"
                    if target_note_package_mode and all_search_tasks_attempted and unfound_search_tasks
                    else ""
                )
                or
                (
                    f"仍有未完成搜索任务: {len(remaining_search_tasks)} 组"
                    if remaining_search_tasks
                    else "未完成任何一轮养号互动"
                )
            )
        )

    if cancelled:
        run_success = False
        fallback_error = "养号已安全停止"

    interaction_summary = flow.recorder.finish_run(
        success=run_success,
        error=None if run_success else fallback_error,
        extra={
            "follow_author_count": int((getattr(flow.recorder, "action_counts", {}) or {}).get("follow_author") or 0),
            "adb_device": flow.config.adb_device,
            "cloud_name": flow.config.cloud_name,
            "keyword": flow.config.keyword,
            "execution_strategy": execution_strategy,
            "targeted_task_limit": targeted_task_limit,
            "search_tasks": [
                {
                    "keyword": item.keyword,
                    "target_users": list(item.target_users),
                    "note_title_keywords": list(item.note_title_keywords),
                    "target_note_specs": list(getattr(item, "target_note_specs", ()) or ()),
                }
                for item in search_tasks
            ],
            "random_search_keywords": [
                str(item or "").strip() for item in (options.random_search_keywords or ()) if str(item or "").strip()
            ],
            "completed_all_targets": completed_all_targets,
            "completed_all_required_targets": completed_all_required_targets,
            "completed_all_expansion_targets": completed_all_expansion_targets,
            "all_search_tasks_attempted": all_search_tasks_attempted,
            "completed_with_unfound": completed_with_unfound,
            "completed_with_runtime_failed": completed_with_runtime_failed,
            "remaining_search_tasks": remaining_search_tasks,
            "unfound_search_tasks": unfound_search_tasks,
            "runtime_failed_search_tasks": runtime_failed_search_tasks,
            "target_note_package_summary": target_note_package_summary,
            "search_task_progress": search_task_progress,
            "stage_plan": stage_plan_records,
            "comments_sent_count": flow.comments_sent_count,
            "target_note_processed": target_note_processed,
            "priority_blogger_summary": priority_blogger_summary,
            "follow_author": bool(options.follow_author) and not home_feed_mode and not bool(options.browse_only),
            "browse_only": bool(options.browse_only),
            "browse_entry_mode": browse_entry_mode,
            "mixed_targeted_ratio_percent": (
                round(float(options.mixed_targeted_ratio) * 100.0, 2)
                if options.mixed_targeted_ratio is not None
                else None
            ),
            "mixed_home_feed_ratio_percent": (
                round(float(options.mixed_home_feed_ratio) * 100.0, 2)
                if options.mixed_home_feed_ratio is not None
                else None
            ),
            "random_search_switch_probability_percent": round(
                float(options.random_search_switch_probability) * 100.0,
                2,
            ),
            "comment_pool_size": len([item for item in (options.comment_pool or ()) if str(item or "").strip()]),
            "max_comments": (
                max(0, int(options.max_comments))
                if options.max_comments is not None
                else None
            ),
            "iteration_count": len(iterations),
            "successful_iterations": successful_iterations,
            "cancelled": cancelled,
            "stop_requested": cancelled,
        },
    )
    run_error = "" if run_success else str(interaction_summary.get("error") or fallback_error)
    payload = {
        "success": run_success,
        "cancelled": cancelled,
        "stop_requested": cancelled,
        "error": run_error,
        "run_id": run_id,
        "run_dir": str(run_dir),
        "device": {
            "cloud_ip": runtime.host,
            "adb_port": int(runtime.adb_port),
            "cloud_name": effective_cloud_name,
        },
        "final_profile": final_profile,
        "nurture": {
            "duration_minutes": float(options.duration_minutes),
            "execution_strategy": execution_strategy,
            "targeted_task_limit": targeted_task_limit,
            "keyword": first_task.keyword if first_task and len(search_tasks) == 1 else "",
            "target_user": first_task.target_users[0] if first_task and len(search_tasks) == 1 and len(first_task.target_users) == 1 else "",
            "target_users": list(first_task.target_users) if first_task and len(search_tasks) == 1 else [],
            "search_tasks": [
                {
                    "keyword": item.keyword,
                    "target_users": list(item.target_users),
                    "note_title_keywords": list(item.note_title_keywords),
                    "target_note_specs": list(getattr(item, "target_note_specs", ()) or ()),
                }
                for item in search_tasks
            ],
            "random_search_keywords": [
                str(item or "").strip() for item in (options.random_search_keywords or ()) if str(item or "").strip()
            ],
            "target_notes_per_user": int(options.target_notes_per_user),
            "search_task_time_slice_seconds": float(options.search_task_time_slice_seconds),
            "search_scroll_speed_factor": float(options.search_scroll_speed_factor),
            "fast_action_confirm": bool(options.fast_action_confirm),
            "browse_only": bool(options.browse_only),
            "browse_entry_mode": browse_entry_mode,
            "mixed_targeted_ratio_percent": (
                round(float(options.mixed_targeted_ratio) * 100.0, 2)
                if options.mixed_targeted_ratio is not None
                else None
            ),
            "mixed_home_feed_ratio_percent": (
                round(float(options.mixed_home_feed_ratio) * 100.0, 2)
                if options.mixed_home_feed_ratio is not None
                else None
            ),
            "random_search_switch_probability_percent": round(
                float(options.random_search_switch_probability) * 100.0,
                2,
            ),
            "comment_pool": [str(item or "").strip() for item in (options.comment_pool or ()) if str(item or "").strip()],
            "max_comments": (
                max(0, int(options.max_comments))
                if options.max_comments is not None
                else None
            ),
            "comments_sent_count": flow.comments_sent_count,
            "target_note_processed": target_note_processed,
            "priority_blogger_whitelist": list(priority_blogger_whitelist),
            "priority_blogger_summary": priority_blogger_summary,
            "follow_author": bool(options.follow_author) and not home_feed_mode and not bool(options.browse_only),
            "follow_author_count": int((getattr(flow.recorder, "action_counts", {}) or {}).get("follow_author") or 0),
            "action_counts": action_counts,
            "completed_all_targets": completed_all_targets,
            "completed_all_required_targets": completed_all_required_targets,
            "completed_all_expansion_targets": completed_all_expansion_targets,
            "all_search_tasks_attempted": all_search_tasks_attempted,
            "completed_with_unfound": completed_with_unfound,
            "completed_with_runtime_failed": completed_with_runtime_failed,
            "remaining_search_tasks": remaining_search_tasks,
            "unfound_search_tasks": unfound_search_tasks,
            "runtime_failed_search_tasks": runtime_failed_search_tasks,
            "target_note_package_summary": target_note_package_summary,
            "iterations_total": len(iterations),
            "iterations_success": successful_iterations,
            "iterations_failed": len(iterations) - successful_iterations,
            "iterations": iterations,
            "stage_plan": stage_plan_records,
            "interaction_log_file": interaction_summary.get("log_file_path"),
            "interaction_summary_file": interaction_summary.get("summary_file_path"),
            "search_task_progress": search_task_progress,
            "error": run_error,
            "cancelled": cancelled,
            "stop_requested": cancelled,
        },
        "started_at": datetime.fromtimestamp(started_at).astimezone().isoformat(timespec="seconds"),
        "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "duration_seconds": round(datetime.now().timestamp() - started_at, 3),
    }
    write_json(summary_path, payload)
    payload["summary_file"] = str(summary_path)
    return payload


def _preflight_nurture_runtime_sync(runtime: XHSNurtureRuntime) -> dict[str, Any]:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from xiaohongshu_mobile_common import (
        connect_device,
        ensure_hierarchy_ready,
        go_to_home,
        hierarchy_health_snapshot,
        repair_uiautomator_runtime_for_device,
        start_xiaohongshu,
        wake_and_unlock_device,
    )
    from xhs_nurture_flow import is_home_page, is_profile_page

    d, adb_device = _run_with_timeout(
        connect_device,
        runtime.host,
        int(runtime.adb_port),
        timeout_seconds=45.0,
    )
    start_xiaohongshu(d, force_restart=False)
    xml_text = ensure_hierarchy_ready(d, expected_package="com.xingin.xhs", retries=2, settle_seconds=1.0)
    snapshot = hierarchy_health_snapshot(d, expected_package="com.xingin.xhs", xml_text=xml_text)
    snapshot.update(
        {
            "adb_device": adb_device,
            "cloud_name": str(runtime.cloud_name or f"{runtime.host}:{runtime.adb_port}"),
        }
    )
    if not snapshot.get("xml_matches"):
        current_package = str(snapshot.get("current_package") or "").strip().lower()
        if current_package in {"com.android.launcher3", "com.android.systemui"} or snapshot.get("contains_systemui"):
            wake_and_unlock_device(d, retries=2)
            repair_uiautomator_runtime_for_device(d)
            start_xiaohongshu(d, force_restart=True)
            xml_text = ensure_hierarchy_ready(d, expected_package="com.xingin.xhs", retries=3, settle_seconds=1.2)
            snapshot = hierarchy_health_snapshot(d, expected_package="com.xingin.xhs", xml_text=xml_text)
            snapshot.update(
                {
                    "adb_device": adb_device,
                    "cloud_name": str(runtime.cloud_name or f"{runtime.host}:{runtime.adb_port}"),
                    "recovered_by_force_restart": bool(snapshot.get("xml_matches")),
                    "preflight_retry_reason": "launcher_or_systemui_mismatch",
                }
            )
    if not snapshot.get("xml_matches"):
        raise RuntimeError(
            "小红书前台与层级不一致"
            f" package={snapshot.get('current_package') or '-'}"
            f" xml_contains_expected={snapshot.get('contains_expected_package')}"
            f" xml_contains_systemui={snapshot.get('contains_systemui')}"
        )
    home_ready = bool(go_to_home(d))
    current_after = d.app_current() or {}
    snapshot.update(
        {
            "home_ready": home_ready,
            "current_package_after_home_attempt": str(current_after.get("package") or "").strip(),
            "current_activity_after_home_attempt": str(current_after.get("activity") or "").strip(),
            "is_home_page": bool(is_home_page(d)),
            "is_profile_page": bool(is_profile_page(d)),
        }
    )
    return snapshot


async def run_nurture(
    runtime: XHSNurtureRuntime,
    *,
    options: XHSNurtureOptions,
    stop_requested: Callable[[], bool] | None = None,
    return_cancelled_result: bool = False,
) -> dict[str, Any]:
    stop_event = threading.Event()
    sync_kwargs: dict[str, Any] = {
        "options": options,
        "stop_event": stop_event,
    }
    if stop_requested is not None:
        sync_kwargs["stop_requested"] = stop_requested
    thread_task = asyncio.create_task(
        asyncio.to_thread(_run_nurture_sync, runtime, **sync_kwargs)
    )
    try:
        return await asyncio.shield(thread_task)
    except asyncio.CancelledError as cancelled_exc:
        # asyncio.to_thread 不会因外层 Task.cancel() 而停止。先通知同步线程，
        # 并等它在笔记安全边界收尾后退出，才向上层传递取消。
        stop_event.set()
        while True:
            try:
                result = await asyncio.shield(thread_task)
                break
            except asyncio.CancelledError:
                stop_event.set()
                continue
        if return_cancelled_result:
            payload = dict(result or {})
            nurture_payload = dict(payload.get("nurture") or {})
            nurture_payload.update({"cancelled": True, "stop_requested": True})
            payload.update(
                {
                    "success": False,
                    "cancelled": True,
                    "stop_requested": True,
                    "nurture": nurture_payload,
                }
            )
            return payload
        raise cancelled_exc


async def preflight_nurture_runtime(runtime: XHSNurtureRuntime) -> dict[str, Any]:
    return await asyncio.to_thread(_preflight_nurture_runtime_sync, runtime)
