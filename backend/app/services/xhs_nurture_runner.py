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
from typing import Any, Sequence


REPO_ROOT = Path(__file__).resolve().parents[3]
RUN_ROOT = REPO_ROOT / "run-logs" / "post-register-nurture"


def _normalize_identity_text(value: str) -> str:
    normalized = str(value or "").strip().lower()
    normalized = re.sub(r"[\s|｜·•:：\-_/]+", "", normalized)
    return normalized


@dataclass(frozen=True)
class XHSNurtureSearchTask:
    keyword: str
    target_users: Sequence[str]
    note_title_keywords: Sequence[str] = ()


@dataclass(frozen=True)
class XHSNurtureRuntime:
    host: str
    adb_port: int
    cloud_name: str = ""


@dataclass(frozen=True)
class XHSNurtureOptions:
    keyword: str
    target_users: Sequence[str]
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
    search_scroll_speed_factor: float = 1.0
    min_dwell_seconds: float = 5.0
    max_dwell_seconds: float = 12.0
    min_note_swipes: int = 1
    max_note_swipes: int = 4
    max_iterations: int = 5
    iteration_gap_seconds: float = 8.0
    max_consecutive_failures: int = 0
    like: bool = True
    collect: bool = True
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
        if not keyword:
            continue
        tasks.append(
            XHSNurtureSearchTask(
                keyword=keyword,
                target_users=tuple(target_users),
                note_title_keywords=tuple(note_title_keywords),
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


def _build_random_search_tasks(
    options: XHSNurtureOptions,
    tasks: Sequence[XHSNurtureSearchTask],
) -> list[XHSNurtureSearchTask]:
    random_tasks: list[XHSNurtureSearchTask] = []
    seen_keywords: set[str] = set()
    targeted_keywords = {
        _normalize_identity_text(getattr(raw, "keyword", "") or "")
        for raw in tasks or ()
        if (getattr(raw, "target_users", ()) or getattr(raw, "note_title_keywords", ()))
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
) -> dict[str, Any]:
    if str(REPO_ROOT) not in sys.path:
        sys.path.insert(0, str(REPO_ROOT))
    from xhs_nurture_flow import (
        activate_interaction_search_task,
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

    started_at = datetime.now().timestamp()
    effective_cloud_name = str(runtime.cloud_name or f"{runtime.host}:{runtime.adb_port}").strip()
    cloud_slug = re.sub(r"[^0-9A-Za-z_-]+", "-", effective_cloud_name).strip("-")[:48] or f"adb{runtime.adb_port}"
    run_id = (
        datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        + f"_{cloud_slug}_{uuid.uuid4().hex[:6]}_post_register_nurture"
    )
    run_dir = RUN_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    summary_path = run_dir / "summary.json"

    execution_strategy = _normalize_execution_strategy(options.execution_strategy)
    search_tasks = _normalize_search_tasks(options)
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
            timeout_seconds=12.0,
        ) or {}
    except Exception:  # noqa: BLE001
        initial_profile = {}
    own_identities = build_own_identities(initial_profile)
    if own_identities:
        own_identity_set = {_normalize_identity_text(item) for item in own_identities if _normalize_identity_text(item)}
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
                )
            )
        search_tasks = filtered_tasks
    if execution_strategy == "single" and not search_tasks and not home_feed_mode:
        raise RuntimeError("养号目标与当前账号重复，过滤后已无有效目标用户")

    explicit_targeted_tasks = [
        task
        for task in search_tasks
        if task.target_users or task.note_title_keywords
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
    first_task_candidates = tracked_tasks or random_search_tasks or search_tasks
    first_task = first_task_candidates[0] if first_task_candidates else None

    flow = build_interaction_flow(
        cloud_ip=runtime.host,
        adb_port=int(runtime.adb_port),
        cloud_name=effective_cloud_name,
        keyword=first_task.keyword if first_task else "",
        target_users=list(first_task.target_users) if first_task else [],
        target_note_title_keywords=list(first_task.note_title_keywords) if first_task else None,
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
        browse_only=False if execution_strategy == "mixed_first_session" else bool(options.browse_only or home_feed_mode),
        run_dir=run_dir,
        own_identities=own_identities,
    )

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
            "task_count": len(item.search_tasks or ()),
        }
        for item in mixed_stage_slices
    ]
    consecutive_failures = 0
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
    task_completion: dict[tuple[str, tuple[str, ...], tuple[str, ...]], bool] = {}
    task_expansion_completion: dict[tuple[str, tuple[str, ...], tuple[str, ...]], bool] = {}
    task_states: dict[tuple[str, tuple[str, ...], tuple[str, ...]], dict[str, Any]] = {}

    def _task_key(item: XHSNurtureSearchTask) -> tuple[str, tuple[str, ...], tuple[str, ...]]:
        return (
            str(item.keyword or "").strip(),
            tuple(str(user or "").strip() for user in item.target_users if str(user or "").strip()),
            tuple(str(title or "").strip() for title in item.note_title_keywords if str(title or "").strip()),
        )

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
            "processed_card_signatures": [],
            "rejected_card_signatures": [],
        }

    def _sleep_between_iterations() -> None:
        if datetime.now().timestamp() >= deadline:
            return
        import time

        time.sleep(max(1.0, float(options.iteration_gap_seconds or 1.0)))

    def _ensure_session_mode(mode: str) -> None:
        nonlocal current_session_mode
        if current_session_mode == mode:
            return
        if mode == "home_feed":
            prepare_home_feed_session(flow)
        else:
            prepare_interaction_session(flow)
        current_session_mode = mode

    def _pick_next_task() -> tuple[XHSNurtureSearchTask, tuple[str, tuple[str, ...], tuple[str, ...]], str, int] | None:
        nonlocal task_cursor
        if not tracked_tasks:
            return None
        pending_requirement_keys = {
            _task_key(task)
            for task in tracked_tasks
            if not task_completion.get(_task_key(task), False)
        }
        if pending_requirement_keys:
            candidate_keys = pending_requirement_keys
            phase = "requirements"
        else:
            pending_expansion_keys = {
                _task_key(task)
                for task in tracked_tasks
                if not task_expansion_completion.get(_task_key(task), False)
            }
            if not pending_expansion_keys:
                return None
            candidate_keys = pending_expansion_keys
            phase = "expansion"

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
        nonlocal consecutive_failures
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
            consecutive_failures += 1
            recovery_mode = ""
            recovery_error = ""
            try:
                recovery_mode = recover_home_feed_session(flow, iteration_index)
            except Exception as recovery_exc:  # noqa: BLE001
                recovery_error = str(recovery_exc)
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
        task_key: tuple[str, tuple[str, ...], tuple[str, ...]] | None,
        iteration_phase: str,
        allocated_seconds: float,
        allow_like: bool,
        allow_collect: bool,
        allow_comment: bool,
        stage_key: str = "",
        stage_label: str = "",
    ) -> None:
        nonlocal consecutive_failures
        iter_started = datetime.now().timestamp()
        iteration_deadline = min(deadline, iter_started + max(30.0, float(allocated_seconds or 0.0)))
        try:
            _ensure_session_mode("search")
            previous_search_keyword = str(getattr(flow, "current_search_keyword", "") or "").strip()
            configure_interaction_flow_task(
                flow,
                keyword=task.keyword,
                target_users=list(task.target_users),
                target_note_title_keywords=list(task.note_title_keywords),
            )
            if task_key is not None:
                restore_interaction_flow_task_state(flow, task_states.get(task_key))
            activate_interaction_search_task(
                flow,
                keyword=task.keyword,
                iteration_index=iteration_index,
                is_first_task=(iteration_index == 1),
                previous_search_keyword=previous_search_keyword,
            )
            result = run_probe_style_iteration(
                flow,
                iteration_index=iteration_index,
                target_notes_per_user=max(
                    1,
                    int(options.target_notes_per_user or 1)
                    if (task.target_users or task.note_title_keywords)
                    else min(max(int(options.target_notes_per_user or 1), 1), 2),
                ),
                search_max_scrolls=max(int(options.search_max_scrolls or 0), 0),
                min_dwell_seconds=max(float(options.min_dwell_seconds or 1.0), 1.0),
                max_dwell_seconds=max(float(options.max_dwell_seconds or 1.0), max(float(options.min_dwell_seconds or 1.0), 1.0)),
                min_note_swipes=max(int(options.min_note_swipes or 0), 0),
                max_note_swipes=max(int(options.max_note_swipes or 0), max(int(options.min_note_swipes or 0), 0)),
                like=allow_like,
                collect=allow_collect,
                allow_comment=allow_comment,
                deadline_timestamp=iteration_deadline,
            )
            has_requirements = bool(task.target_users or task.note_title_keywords)
            iteration_completed_all_targets = bool(result.get("completed_all_targets")) if has_requirements else bool(result.get("processed_notes", 0))
            iteration_remaining_target_users = list(result.get("remaining_target_users") or [])
            iteration_remaining_target_titles = list(result.get("remaining_target_title_keywords") or [])
            if task_key is not None:
                task_states[task_key] = export_interaction_flow_task_state(flow)
                task_completion[task_key] = flow._all_search_requirements_completed() if has_requirements else bool(result.get("processed_notes", 0))
                task_expansion_completion[task_key] = flow._all_search_expansion_targets_completed() if has_requirements else bool(result.get("processed_notes", 0))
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
            if task_key is not None:
                task_states[task_key] = export_interaction_flow_task_state(flow)
                task_completion[task_key] = flow._all_search_requirements_completed() if (task.target_users or task.note_title_keywords) else False
                task_expansion_completion[task_key] = flow._all_search_expansion_targets_completed() if (task.target_users or task.note_title_keywords) else False
            consecutive_failures += 1
            recovery_mode = ""
            recovery_error = ""
            try:
                recovery_mode = recover_interaction_session(flow, iteration_index)
            except Exception as recovery_exc:  # noqa: BLE001
                recovery_error = str(recovery_exc)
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
                if options.max_consecutive_failures > 0 and consecutive_failures >= int(options.max_consecutive_failures):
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
                            allow_comment=bool(stage.allow_comment) and bool(task.target_users),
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
                if options.max_consecutive_failures > 0 and consecutive_failures >= int(options.max_consecutive_failures):
                    break
                if datetime.now().timestamp() >= stage_deadline or datetime.now().timestamp() >= deadline:
                    break
                _sleep_between_iterations()
            if options.max_consecutive_failures > 0 and consecutive_failures >= int(options.max_consecutive_failures):
                break

        while (
            tracked_tasks
            and datetime.now().timestamp() < deadline
            and iteration_index < planned_iterations + max(len(tracked_tasks), 1)
        ):
            next_task = _pick_next_task()
            if not next_task:
                break
            iteration_index += 1
            task, task_key, phase, pending_task_count = next_task
            remaining_time_seconds = max(deadline - datetime.now().timestamp(), 1.0)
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
                allow_comment=bool(task.target_users) and any(str(item or "").strip() for item in (options.comment_pool or ())),
                stage_key="targeted_search_followup",
                stage_label="指定搜索补足",
            )
            if options.max_consecutive_failures > 0 and consecutive_failures >= int(options.max_consecutive_failures):
                break
            _sleep_between_iterations()
    elif home_feed_mode:
        while datetime.now().timestamp() < deadline and iteration_index < planned_iterations:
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
            if options.max_consecutive_failures > 0 and consecutive_failures >= int(options.max_consecutive_failures):
                break
            _sleep_between_iterations()
    else:
        if not tracked_tasks and random_search_tasks:
            while datetime.now().timestamp() < deadline and iteration_index < planned_iterations:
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
                    stage_key="search_random",
                    stage_label="随机搜索浏览",
                )
                if options.max_consecutive_failures > 0 and consecutive_failures >= int(options.max_consecutive_failures):
                    break
                _sleep_between_iterations()
        else:
            while datetime.now().timestamp() < deadline and iteration_index < planned_iterations:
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
                if len(tracked_tasks) > 1 and pending_task_count > 1:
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
                        and bool(task.target_users)
                        and any(str(item or "").strip() for item in (options.comment_pool or ()))
                    ),
                    stage_key=iteration_phase,
                    stage_label=iteration_phase,
                )
                if options.max_consecutive_failures > 0 and consecutive_failures >= int(options.max_consecutive_failures):
                    break
                _sleep_between_iterations()

    try:
        final_profile = _run_with_timeout(
            collect_profile_with_retry,
            runtime.host,
            int(runtime.adb_port),
            attempts=2,
            delay_seconds=2.0,
            timeout_seconds=12.0,
        ) or {}
    except Exception as exc:  # noqa: BLE001
        final_profile = {"_collect_warning": str(exc)}

    successful_iterations = sum(1 for item in iterations if item.get("success"))
    if home_feed_mode:
        completed_all_targets = successful_iterations > 0
        completed_all_expansion_targets = completed_all_targets
        fallback_error = "" if completed_all_targets else "未完成任何一轮主页信息流浏览"
    else:
        completed_all_targets = all(task_completion.values()) if task_completion else successful_iterations > 0
        completed_all_expansion_targets = all(task_expansion_completion.values()) if task_expansion_completion else completed_all_targets
        for task in tracked_tasks:
            task_key = _task_key(task)
            state = task_states.get(task_key) or {}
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
                    "completed_all_targets": bool(task_completion.get(task_key, False)),
                    "completed_all_expansion_targets": bool(task_expansion_completion.get(task_key, False)),
                    "remaining_target_users": remaining_users,
                    "remaining_target_title_keywords": remaining_titles,
                    "processed_card_count": len(state.get("processed_card_signatures") or []),
                }
            )
        remaining_search_tasks = [
            {
                "keyword": task.keyword,
                "target_users": list(task.target_users),
                "note_title_keywords": list(task.note_title_keywords),
            }
            for task in tracked_tasks
            if not task_completion.get(_task_key(task), False)
        ]
        fallback_error = (
            ""
            if completed_all_targets
            else (
                f"仍有未完成搜索任务: {len(remaining_search_tasks)} 组"
                if remaining_search_tasks
                else "未完成任何一轮养号互动"
            )
        )

    interaction_summary = flow.recorder.finish_run(
        success=completed_all_targets,
        error=None if completed_all_targets else fallback_error,
        extra={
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
                }
                for item in search_tasks
            ],
            "random_search_keywords": [
                str(item or "").strip() for item in (options.random_search_keywords or ()) if str(item or "").strip()
            ],
            "completed_all_targets": completed_all_targets,
            "completed_all_expansion_targets": completed_all_expansion_targets,
            "remaining_search_tasks": remaining_search_tasks,
            "search_task_progress": search_task_progress,
            "stage_plan": stage_plan_records,
            "comments_sent_count": flow.comments_sent_count,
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
        },
    )
    run_error = "" if completed_all_targets else str(interaction_summary.get("error") or fallback_error)
    payload = {
        "success": completed_all_targets,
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
                }
                for item in search_tasks
            ],
            "random_search_keywords": [
                str(item or "").strip() for item in (options.random_search_keywords or ()) if str(item or "").strip()
            ],
            "target_notes_per_user": int(options.target_notes_per_user),
            "search_task_time_slice_seconds": float(options.search_task_time_slice_seconds),
            "search_scroll_speed_factor": float(options.search_scroll_speed_factor),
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
            "completed_all_targets": completed_all_targets,
            "completed_all_expansion_targets": completed_all_expansion_targets,
            "remaining_search_tasks": remaining_search_tasks,
            "iterations_total": len(iterations),
            "iterations_success": successful_iterations,
            "iterations_failed": len(iterations) - successful_iterations,
            "iterations": iterations,
            "stage_plan": stage_plan_records,
            "interaction_log_file": interaction_summary.get("log_file_path"),
            "interaction_summary_file": interaction_summary.get("summary_file_path"),
            "search_task_progress": search_task_progress,
            "error": run_error,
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
        start_xiaohongshu,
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
) -> dict[str, Any]:
    return await asyncio.to_thread(_run_nurture_sync, runtime, options=options)


async def preflight_nurture_runtime(runtime: XHSNurtureRuntime) -> dict[str, Any]:
    return await asyncio.to_thread(_preflight_nurture_runtime_sync, runtime)
