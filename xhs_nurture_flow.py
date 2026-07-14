#!/usr/bin/env python3
"""官方养号主流程入口。

这是当前仓库里最完整、效率优先的单号养号脚本：
- 支持多搜索词 / 多目标用户 / 标题扩量
- 支持视频 / 图文分流
- 支持注册后资料更新、会话恢复、轮转搜索
"""
from __future__ import annotations

import argparse
import json
import random
import re
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from xiaohongshu_interact_note import (
    InteractionFlowConfig,
    SearchKeywordPlan,
    SearchResultCard,
    TITLE_SEARCH_SUBMIT_TIMEOUT_SECONDS,
    XiaohongshuInteractionFlow,
    _browse_note,
    _build_card_signature,
    _build_search_query_pacing,
    _build_target_search_plans,
    _collect_home_feed_cards,
    _collect_note_cards,
    _clear_transient_overlays,
    _detect_detail_content_type,
    _extract_detail_author,
    _extract_search_results_header_keyword,
    _has_search_results_tab_markers_xml,
    _has_focused_top_search_edit_text,
    _human_vertical_scroll,
    _is_high_confidence_target_card,
    _is_live_room_context,
    _is_non_note_content_type,
    _is_home_feed_page,
    _is_any_profile_page,
    _is_note_detail_context,
    _is_search_input_page,
    _is_search_results_page,
    _match_priority_blogger,
    _count_remaining_search_targets,
    _normalize_target_note_specs,
    _reveal_top_clipped_target_card,
    _normalize_identity_text,
    _note_action_is_confirmed,
    _processed_note_event_name,
    _search_plan_state_key,
    _search_plan_matches_processed_target,
    _search_query_progress_transition,
    _search_results_match_keyword_after_submit,
    _search_results_match_keyword,
    _scope_config_targets_to_specs,
    _safe_edit_text_count,
    _tap_search_result_card_body,
    _visible_search_cards_signature,
    _wait_for_initial_search_cards_settled,
    _wait_for_search_result_destination,
)
from xiaohongshu_mobile_common import (
    connect_device,
    extract_profile_summary,
    extract_text_entries,
    handle_system_dialogs,
    log,
)
from xiaohongshu_update_profile import run as update_profile_run


RUN_ROOT = Path(__file__).resolve().parent / "run-logs" / "nurture-flow"


def _is_active_search_query_results_page(
    d: Any,
    *,
    search_keyword: str,
    search_query_mode: str,
    allow_collapsed_header: bool = False,
    allow_transient_blank: bool = False,
) -> bool:
    expected_key = _normalize_identity_text(search_keyword)

    def _snapshot() -> tuple[str, str, int]:
        current = d.app_current() or {}
        activity = str(current.get("activity") or "").strip()
        xml_text = d.dump_hierarchy()
        return activity, xml_text, _safe_edit_text_count(d)

    def _matches(activity: str, xml_text: str, edit_text_count: int) -> bool:
        return bool(
            _search_results_match_keyword(
                d,
                search_keyword,
                xml_text=xml_text,
                current_activity=activity,
                edit_text_count=edit_text_count,
            )
        )

    def _collapsed_matches(activity: str, xml_text: str) -> bool:
        if not allow_collapsed_header or "GlobalSearchActivity" not in activity:
            return False
        header = _extract_search_results_header_keyword(d, xml_text=xml_text)
        header_key = _normalize_identity_text(header)
        if header_key and header_key != expected_key:
            return False
        if header_key:
            return False
        if allow_transient_blank:
            return True
        results_shape = bool(
            _is_search_results_page(
                d,
                xml_text=xml_text,
                current_activity=activity,
                edit_text_count=0,
            )
        )
        if not results_shape:
            return False
        return bool(
            _has_search_results_tab_markers_xml(xml_text)
            or _has_visible_search_result_cards(d, xml_text=xml_text)
        )

    try:
        activity, xml_text, edit_text_count = _snapshot()
        if _has_focused_top_search_edit_text(d, xml_text) or any(
            marker in xml_text
            for marker in (
                "安全限制",
                "当前设备环境异常",
                "当前账号环境异常",
                "账号存在异常",
                "风险提示",
                "操作异常",
            )
        ):
            return False
        if _matches(activity, xml_text, edit_text_count):
            return True
        if edit_text_count > 0:
            return False
        if _collapsed_matches(activity, xml_text):
            return True
        time.sleep(0.06)
        activity, xml_text, edit_text_count = _snapshot()
        if _has_focused_top_search_edit_text(d, xml_text) or any(
            marker in xml_text
            for marker in (
                "安全限制",
                "当前设备环境异常",
                "当前账号环境异常",
                "账号存在异常",
                "风险提示",
                "操作异常",
            )
        ):
            return False
        if _matches(activity, xml_text, edit_text_count):
            return True
        if edit_text_count > 0:
            return False
        return _collapsed_matches(activity, xml_text)
    except (AttributeError, TypeError):
        return bool(_is_search_results_page(d))


def _has_visible_search_result_cards(d: Any, *, xml_text: str | None = None) -> bool:
    try:
        if xml_text is None:
            xml_text = d.dump_hierarchy()
        return bool(
            _collect_note_cards(
                d,
                xml_text=xml_text,
                entries=extract_text_entries(xml_text),
            )
        )
    except Exception:
        return False


def _search_plan_targets_remaining(
    flow: XiaohongshuInteractionFlow,
    search_plan: SearchKeywordPlan,
    *,
    remaining_titles: set[str],
    remaining_spec_keys: set[str],
) -> bool:
    exhausted_keys = getattr(flow, "exhausted_search_query_keys", set()) or set()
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


def _build_interaction_target_key(
    flow: Any,
    *,
    target_user: str | None,
    card_signature: str | None,
    iteration_index: int,
) -> str:
    return (
        str(getattr(flow, "current_matched_target_spec_key", "") or "").strip()
        or str(getattr(flow, "current_card_signature", "") or "").strip()
        or str(card_signature or "").strip()
        or str(getattr(flow, "current_target_user", "") or "").strip()
        or str(target_user or "").strip()
        or str(getattr(flow, "current_detail_author", "") or "").strip()
        or f"iteration-{iteration_index}"
    )


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def capture_flow_debug_snapshot(flow: XiaohongshuInteractionFlow, label: str) -> Dict[str, str] | None:
    try:
        artifact_dir = Path(flow.recorder.log_file_path).parent / "artifacts"
        artifact_dir.mkdir(parents=True, exist_ok=True)
        safe_label = "".join(ch if ch.isalnum() or ch in {"-", "_"} else "_" for ch in str(label or "snapshot"))
        png_path = artifact_dir / f"{safe_label}.png"
        xml_path = artifact_dir / f"{safe_label}.xml"
        flow.d.screenshot(str(png_path))
        xml_path.write_text(flow.d.dump_hierarchy(), encoding="utf-8")
        return {"screenshot_path": str(png_path), "hierarchy_path": str(xml_path)}
    except Exception:
        return None


def _random_pause(
    flow: XiaohongshuInteractionFlow,
    action: str,
    *,
    min_seconds: float,
    max_seconds: float,
    **data: Any,
) -> float:
    min_seconds = max(0.05, float(min_seconds))
    max_seconds = max(min_seconds, float(max_seconds))
    seconds = random.triangular(min_seconds, max_seconds, (min_seconds + max_seconds) / 2.0)
    roll = random.random()
    if roll < 0.18:
        seconds *= random.uniform(1.08, 1.28)
    elif roll > 0.88:
        seconds *= random.uniform(0.82, 0.96)
    seconds = round(max(min_seconds, min(max_seconds, seconds)), 3)
    flow.recorder.emit_action(action, pause_seconds=seconds, **data)
    time.sleep(seconds)
    return seconds


def _random_result_scroll(
    flow: XiaohongshuInteractionFlow,
    *,
    index: int,
    search_keyword: str,
) -> None:
    speed_factor = max(float(getattr(flow.config, "search_scroll_speed_factor", 1.0) or 1.0), 0.5)
    width, height = flow.d.window_size()
    start_x = int(width * random.uniform(0.46, 0.54))
    end_x = int(width * random.uniform(0.45, 0.55))
    start_y = int(height * random.uniform(0.78, 0.82))
    scroll_distance = int(height * random.uniform(0.205, 0.225))
    scroll_distance = max(int(height * 0.19), min(scroll_distance, int(height * 0.24)))
    end_y = max(int(height * 0.34), start_y - scroll_distance)
    duration = round(random.uniform(0.24, 0.32) / min(speed_factor, 2.2), 3)
    duration = max(0.045, duration)
    flow.d.swipe(start_x, start_y, end_x, end_y, duration)
    flow.recorder.emit_action(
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


def _random_browse_note(
    flow: XiaohongshuInteractionFlow,
    *,
    note_index: int,
    target_user: str,
    search_keyword: str,
    min_dwell_seconds: float,
    max_dwell_seconds: float,
    min_swipes: int,
    max_swipes: int,
) -> Dict[str, Any]:
    dwell_seconds = round(random.uniform(min_dwell_seconds, max_dwell_seconds), 3)
    browse_started_at = time.monotonic()
    is_non_note = _is_non_note_content_type(flow.current_content_type)
    planned_swipes = 0 if is_non_note else random.randint(min_swipes, max(max_swipes, min_swipes))
    end_at = time.time() + dwell_seconds
    width, height = flow.d.window_size()
    completed_swipes = 0

    flow.recorder.emit_action(
        "note_browse_plan",
        note_index=note_index,
        target_user=target_user,
        search_keyword=search_keyword,
        dwell_seconds=dwell_seconds,
        planned_swipes=planned_swipes,
    )

    while time.time() < end_at:
        remaining = end_at - time.time()
        if remaining <= 0.15:
            break

        if (not is_non_note) and completed_swipes < planned_swipes and remaining > 0.9 and random.random() < 0.75:
            _random_pause(
                flow,
                "note_browse_pause",
                min_seconds=0.18,
                max_seconds=min(0.85, max(0.30, remaining * 0.35)),
                note_index=note_index,
                target_user=target_user,
                stage="pre_swipe",
            )
            start_x = int(width * random.uniform(0.43, 0.57))
            end_x = int(width * random.uniform(0.44, 0.56))
            start_y = int(height * random.uniform(0.72, 0.84))
            end_y = int(height * random.uniform(0.38, 0.56))
            duration = round(random.uniform(0.06, 0.16), 3)
            flow.d.swipe(start_x, start_y, end_x, end_y, duration)
            completed_swipes += 1
            flow.recorder.emit_action(
                "browse_scroll",
                index=completed_swipes,
                note_index=note_index,
                target_user=target_user,
                search_keyword=search_keyword,
                start_x=start_x,
                start_y=start_y,
                end_x=end_x,
                end_y=end_y,
                duration=duration,
            )
            continue

        _random_pause(
            flow,
            "note_browse_pause",
            min_seconds=0.12,
            max_seconds=min(0.75, max(0.22, remaining * 0.6)),
            note_index=note_index,
            target_user=target_user,
            stage="idle",
        )

    remaining_dwell = dwell_seconds - (time.monotonic() - browse_started_at)
    if remaining_dwell > 0:
        time.sleep(remaining_dwell)

    return {
        "browse_seconds": dwell_seconds,
        "actual_browse_seconds": round(time.monotonic() - browse_started_at, 3),
        "scroll_count": completed_swipes,
        "planned_swipes": planned_swipes,
        "content_type": flow.current_content_type,
        "detail_author": flow.current_detail_author,
    }


def strip_leading_sequence_marker(value: str) -> str:
    return re.sub(
        r'^\s*(?:第\s*\d+\s*[条项个]?\s*[:：.\-、，)]*|\d+\s*[.\-—_、，,;；:：\)\]】）>]+\s*)',
        '',
        str(value or '').strip(),
    ).strip()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="官方养号主流程：资料更新 + 单号高效养号")
    parser.add_argument("cloud_ip", help="云机IP")
    parser.add_argument("adb_port", type=int, help="ADB端口")
    parser.add_argument("--cloud-name", default="", help="日志显示名称，默认自动采集")
    parser.add_argument("--nickname", default="mintmin", help="要修改的新昵称")
    parser.add_argument("--avatar", default="", help="本地头像路径；未跳过头像修改时必填")
    parser.add_argument("--skip-avatar", action="store_true", help="跳过头像修改")
    parser.add_argument("--skip-nickname", action="store_true", help="跳过昵称修改")
    parser.add_argument("--duration-minutes", type=float, default=20.0, help="养号总时长，默认20分钟")
    parser.add_argument("--keyword", default="中铁咏月台", help="搜索关键词")
    parser.add_argument("--target-user", default="", help="单个目标作者（兼容旧参数）")
    parser.add_argument("--target-users", default="", help="多个目标作者，英文逗号分隔")
    parser.add_argument("--target-notes-per-user", type=int, default=1, help="每轮命中的笔记数")
    parser.add_argument("--search-max-scrolls", type=int, default=18, help="每轮最大搜索滚动次数")
    parser.add_argument("--min-dwell-seconds", type=float, default=5.0, help="单笔记最小停留时长")
    parser.add_argument("--max-dwell-seconds", type=float, default=12.0, help="单笔记最大停留时长")
    parser.add_argument("--min-note-swipes", type=int, default=1, help="单笔记最少滑动次数")
    parser.add_argument("--max-note-swipes", type=int, default=4, help="单笔记最多滑动次数")
    parser.add_argument("--max-iterations", type=int, default=5, help="最多循环轮数")
    parser.add_argument("--iteration-gap-seconds", type=float, default=8.0, help="每轮间隔秒数")
    parser.add_argument("--max-consecutive-failures", type=int, default=0, help="连续失败上限，0 表示不因连续失败提前结束")
    parser.add_argument("--fast-action-confirm", action="store_true", help="缩短点赞/收藏/关注后的确认等待")
    parser.add_argument("--no-like", dest="like", action="store_false", help="禁用点赞")
    parser.add_argument("--no-collect", dest="collect", action="store_false", help="禁用收藏")
    parser.add_argument("--no-follow-author", dest="follow_author", action="store_false", help="命中目标笔记后不关注作者")
    parser.set_defaults(like=True, collect=True, follow_author=True)
    return parser.parse_args()


def parse_target_users(single_value: str, multi_value: str) -> List[str]:
    raw = str(multi_value or single_value or "").replace("\n", ",")
    users: List[str] = []
    for chunk in raw.split(","):
        value = strip_leading_sequence_marker(chunk)
        if value and value not in users:
            users.append(value)
    return users


def collect_profile(cloud_ip: str, adb_port: int) -> Dict[str, Any]:
    d, _ = connect_device(cloud_ip, adb_port)
    return extract_profile_summary(d)


def collect_profile_with_retry(cloud_ip: str, adb_port: int, *, attempts: int = 6, delay_seconds: float = 8.0) -> Dict[str, Any]:
    last_error: Optional[str] = None
    for index in range(1, attempts + 1):
        try:
            result = collect_profile(cloud_ip, adb_port)
            nickname = str(result.get("nickname") or "").strip()
            xhs_user_id = str(result.get("xhs_user_id") or "").strip()
            if nickname and xhs_user_id:
                return result
            last_error = f"资料不完整 nickname={nickname!r} xhs_user_id={xhs_user_id!r}"
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
        if index < attempts:
            time.sleep(delay_seconds)
    raise RuntimeError(last_error or "资料采集失败")


def build_own_identities(profile: Dict[str, Any] | None) -> List[str]:
    profile = profile or {}
    identities: List[str] = []
    for raw in (
        profile.get("nickname"),
        profile.get("xhs_user_id"),
        profile.get("avatar_desc"),
    ):
        text = str(raw or "").strip()
        if text and text not in identities:
            identities.append(text)
    return identities


def is_home_page(d: Any) -> bool:
    current = d.app_current() or {}
    package = str(current.get("package") or "").strip()
    if package != "com.xingin.xhs":
        return False
    return _is_home_feed_page(d)


def is_profile_page(d: Any) -> bool:
    xml_text = d.dump_hierarchy()
    profile_markers = [
        "编辑资料",
        "编辑主页",
        "设置背景",
        "小红书号",
        "获赞与收藏",
        "点击这里，填写简介",
    ]
    return any(marker in xml_text for marker in profile_markers)


def return_to_home_without_restart(d: Any, *, max_steps: int = 4) -> bool:
    handle_system_dialogs(d, timeout=1)
    if is_home_page(d):
        return True

    def _wait_home(timeout: float = 1.1) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if is_home_page(d):
                return True
            time.sleep(0.05)
        return is_home_page(d)

    for _ in range(max_steps):
        if is_home_page(d):
            return True

        if d(text="首页").exists:
            d(text="首页").click()
            handle_system_dialogs(d, timeout=0.6)
            if _wait_home():
                return True
        if d(description="首页").exists:
            d(description="首页").click()
            handle_system_dialogs(d, timeout=0.6)
            if _wait_home():
                return True

        if is_profile_page(d):
            try:
                d.press("back")
            except Exception:
                pass
            handle_system_dialogs(d, timeout=0.6)
            if _wait_home(0.7):
                return True
            continue

        try:
            d.press("back")
        except Exception:
            pass
        handle_system_dialogs(d, timeout=0.6)
        if _wait_home(0.7):
            return True

    return is_home_page(d)


def build_interaction_flow(
    *,
    cloud_ip: str,
    adb_port: int,
    cloud_name: str,
    keyword: str,
    target_users: List[str],
    target_note_title_keywords: Optional[List[str]],
    target_notes_per_user: int,
    search_max_scrolls: int,
    search_scroll_speed_factor: float,
    min_dwell_seconds: float,
    max_dwell_seconds: float,
    min_note_swipes: int,
    max_note_swipes: int,
    like: bool,
    collect: bool,
    run_dir: Path,
    priority_blogger_whitelist: Optional[List[str]] = None,
    comment_pool: Optional[List[str]] = None,
    max_comments: Optional[int] = None,
    target_note_specs: Optional[List[Dict[str, Any]]] = None,
    browse_only: bool = False,
    follow_author: bool = False,
    own_identities: Optional[List[str]] = None,
    fast_action_confirm: bool = True,
    allow_title_search_fallback: bool = True,
) -> XiaohongshuInteractionFlow:
    browse_seconds = max(1, int(round((float(min_dwell_seconds) + float(max_dwell_seconds)) / 2.0)))
    image_swipes = max(int(min_note_swipes), int(max_note_swipes), 0)
    config = InteractionFlowConfig(
        cloud_ip=cloud_ip,
        adb_port=adb_port,
        keyword=keyword,
        comment=None,
        comment_pool=list(comment_pool or []) or None,
        image_swipes=image_swipes,
        browse_seconds=browse_seconds,
        result_index=0,
        target_users=target_users or None,
        priority_blogger_whitelist=priority_blogger_whitelist or None,
        target_note_title_keywords=target_note_title_keywords or None,
        target_note_specs=target_note_specs or None,
        allow_title_search_fallback=bool(allow_title_search_fallback),
        own_identities=list(own_identities or []) or None,
        target_notes_per_user=target_notes_per_user,
        follow_author=bool(follow_author) and not bool(browse_only),
        max_comments=max_comments,
        search_max_scrolls=search_max_scrolls,
        search_scroll_speed_factor=max(float(search_scroll_speed_factor or 1.0), 0.5),
        fast_action_confirm=bool(fast_action_confirm),
        browse_only=bool(browse_only),
        cloud_name=cloud_name,
        log_file_path=str(run_dir / "interaction.jsonl"),
        summary_file_path=str(run_dir / "interaction.summary.json"),
    )
    flow = XiaohongshuInteractionFlow(config)
    if (browse_only or not like) and not priority_blogger_whitelist:
        flow._like_note_step = lambda: {"action_state": "disabled"}  # type: ignore[method-assign]
    if (browse_only or not collect) and not priority_blogger_whitelist:
        flow._collect_note_step = lambda: {"action_state": "disabled"}  # type: ignore[method-assign]
    return flow


def configure_interaction_flow_task(
    flow: XiaohongshuInteractionFlow,
    *,
    keyword: str,
    target_users: List[str],
    target_note_title_keywords: Optional[List[str]] = None,
    target_note_specs: Optional[List[Dict[str, Any]]] = None,
) -> None:
    previous_counts = dict(flow.target_processed_counts or {})
    previous_title_counts = dict(getattr(flow, "target_title_processed_counts", {}) or {})
    flow.config.keyword = str(keyword or "").strip()
    flow.config.target_users = list(target_users or [])
    flow.config.target_note_title_keywords = list(target_note_title_keywords or []) or None
    flow.config.target_note_specs = list(target_note_specs or []) or None
    _scope_config_targets_to_specs(flow.config)
    task_comment_pool: List[str] = []
    for raw_spec in target_note_specs or []:
        if not isinstance(raw_spec, dict):
            continue
        for item in raw_spec.get("comment_pool") or raw_spec.get("comments") or raw_spec.get("comment_candidates") or []:
            comment = str(item or "").strip()
            if comment and comment not in task_comment_pool:
                task_comment_pool.append(comment)
    if task_comment_pool:
        flow.config.comment_pool = list(dict.fromkeys([*(flow.config.comment_pool or []), *task_comment_pool]))
        flow.comment_pool = list(flow.config.comment_pool or [])
    flow.current_target_user = ""
    flow.current_matched_title_keyword = ""
    if hasattr(flow, "current_matched_target_spec_key"):
        flow.current_matched_target_spec_key = ""
    flow.current_priority_blogger = ""
    flow.current_detail_author = ""
    flow.current_content_type = "unknown"
    flow.current_card_signature = ""
    flow.processed_card_signatures.clear()
    flow.target_card_open_failure_counts = {}
    flow.runtime_failed_target_spec_keys = set()
    flow.runtime_failed_target_titles = set()
    flow.partial_action_failed_target_spec_keys = set()
    flow.target_processed_counts = {
        user: previous_counts.get(user, 0) for user in (flow.config.target_users or [])
    }
    flow.target_title_processed_counts = {
        title: previous_title_counts.get(title, 0)
        for title in (flow.config.target_note_title_keywords or [])
    }
    if hasattr(flow, "target_note_specs"):
        flow.target_note_specs = _normalize_target_note_specs(flow.config.target_note_specs)
        flow.target_spec_processed_counts = {
            str(spec.get("key") or ""): int(getattr(flow, "target_spec_processed_counts", {}).get(str(spec.get("key") or ""), 0) or 0)
            for spec in flow.target_note_specs
            if str(spec.get("key") or "")
        }
    flow.target_search_plans = _build_target_search_plans(
        flow.config.keyword,
        flow.config.target_users,
        flow.config.target_note_title_keywords,
        getattr(flow, "target_note_specs", None),
        allow_title_search_fallback=flow.config.allow_title_search_fallback,
    )
    flow.target_search_keywords = [plan.query for plan in flow.target_search_plans]


def export_interaction_flow_task_state(flow: XiaohongshuInteractionFlow) -> Dict[str, Any]:
    return {
        "target_processed_counts": dict(flow.target_processed_counts or {}),
        "target_title_processed_counts": dict(getattr(flow, "target_title_processed_counts", {}) or {}),
        "target_spec_processed_counts": dict(getattr(flow, "target_spec_processed_counts", {}) or {}),
        "runtime_failed_target_spec_keys": sorted(
            str(item).strip()
            for item in (getattr(flow, "runtime_failed_target_spec_keys", set()) or set())
            if str(item).strip()
        ),
        "runtime_failed_target_titles": sorted(
            str(item).strip()
            for item in (getattr(flow, "runtime_failed_target_titles", set()) or set())
            if str(item).strip()
        ),
        "partial_action_failed_target_spec_keys": sorted(
            str(item).strip()
            for item in (getattr(flow, "partial_action_failed_target_spec_keys", set()) or set())
            if str(item).strip()
        ),
        "processed_card_signatures": sorted(
            {
                str(item).strip()
                for item in (flow.processed_card_signatures or set())
                if str(item).strip()
            }
        ),
        "rejected_card_signatures": sorted(
            {
                str(item).strip()
                for item in (flow.rejected_card_signatures or set())
                if str(item).strip()
            }
        ),
        "target_card_open_failure_counts": {
            str(key).strip(): int(value or 0)
            for key, value in (getattr(flow, "target_card_open_failure_counts", {}) or {}).items()
            if str(key).strip() and int(value or 0) > 0
        },
        "exhausted_search_query_keys": sorted(
            {
                str(item).strip()
                for item in (getattr(flow, "exhausted_search_query_keys", set()) or set())
                if str(item).strip()
            }
        ),
        "submitted_search_query_keys": sorted(
            {
                str(item).strip()
                for item in (getattr(flow, "submitted_search_query_keys", set()) or set())
                if str(item).strip()
            }
        ),
    }


def restore_interaction_flow_task_state(
    flow: XiaohongshuInteractionFlow,
    task_state: Optional[Dict[str, Any]] = None,
) -> None:
    state = task_state or {}
    processed_counts = state.get("target_processed_counts") or {}
    title_counts = state.get("target_title_processed_counts") or {}
    spec_counts = state.get("target_spec_processed_counts") or {}
    runtime_failed_spec_keys = state.get("runtime_failed_target_spec_keys") or []
    runtime_failed_titles = state.get("runtime_failed_target_titles") or []
    partial_action_failed_spec_keys = state.get("partial_action_failed_target_spec_keys") or []
    processed_signatures = state.get("processed_card_signatures") or []
    rejected_signatures = state.get("rejected_card_signatures") or []
    target_card_open_failure_counts = state.get("target_card_open_failure_counts") or {}
    exhausted_search_query_keys = state.get("exhausted_search_query_keys") or []
    submitted_search_query_keys = state.get("submitted_search_query_keys") or []
    used_comment_texts = state.get("used_comment_texts") or []
    comments_sent_count = state.get("comments_sent_count")

    flow.target_processed_counts = {
        user: int(processed_counts.get(user, 0) or 0)
        for user in (flow.config.target_users or [])
    }
    flow.target_title_processed_counts = {
        title: int(title_counts.get(title, 0) or 0)
        for title in (flow.config.target_note_title_keywords or [])
    }
    if hasattr(flow, "target_spec_processed_counts"):
        flow.target_spec_processed_counts = {
            str(spec.get("key") or ""): int(spec_counts.get(str(spec.get("key") or ""), 0) or 0)
            for spec in getattr(flow, "target_note_specs", []) or []
            if str(spec.get("key") or "")
        }
    flow.runtime_failed_target_spec_keys = {
        str(item).strip() for item in runtime_failed_spec_keys if str(item).strip()
    }
    flow.runtime_failed_target_titles = {
        str(item).strip() for item in runtime_failed_titles if str(item).strip()
    }
    flow.partial_action_failed_target_spec_keys = {
        str(item).strip() for item in partial_action_failed_spec_keys if str(item).strip()
    }
    flow.processed_card_signatures = {
        str(item).strip()
        for item in processed_signatures
        if str(item).strip()
    }
    flow.rejected_card_signatures = {
        str(item).strip()
        for item in rejected_signatures
        if str(item).strip()
    }
    flow.target_card_open_failure_counts = {
        str(key).strip(): int(value or 0)
        for key, value in target_card_open_failure_counts.items()
        if str(key).strip() and int(value or 0) > 0
    }
    flow.exhausted_search_query_keys = {
        str(item).strip()
        for item in exhausted_search_query_keys
        if str(item).strip()
    }
    restored_submitted_query_keys = {
        str(item).strip()
        for item in submitted_search_query_keys
        if str(item).strip()
    }
    flow.submitted_search_query_keys = {
        str(item).strip()
        for item in (getattr(flow, "submitted_search_query_keys", set()) or set())
        if str(item).strip()
    } | restored_submitted_query_keys
    if hasattr(flow, "used_comment_texts"):
        flow.used_comment_texts = {
            str(item).strip()
            for item in used_comment_texts
            if str(item).strip()
        }
    if comments_sent_count is not None and hasattr(flow, "comments_sent_count"):
        try:
            flow.comments_sent_count = int(comments_sent_count or 0)
        except (TypeError, ValueError):
            flow.comments_sent_count = len(getattr(flow, "used_comment_texts", set()) or set())


def _resubmit_search_step(
    flow: XiaohongshuInteractionFlow,
    keyword: str,
    *,
    allow_home_recovery: bool = True,
    allow_home_entry: bool | None = None,
    deadline_timestamp: float | None = None,
) -> Dict[str, Any] | bool:
    if allow_home_entry is None:
        allow_home_entry = allow_home_recovery
    try:
        return flow._resubmit_search_step(
            keyword,
            allow_home_recovery=allow_home_recovery,
            allow_home_entry=allow_home_entry,
            deadline_timestamp=deadline_timestamp,
        )
    except TypeError as exc:
        if not any(
            name in str(exc)
            for name in ("allow_home_recovery", "allow_home_entry", "deadline_timestamp")
        ):
            raise
        try:
            return flow._resubmit_search_step(
                keyword,
                allow_home_recovery=allow_home_recovery,
                allow_home_entry=allow_home_entry,
            )
        except TypeError as retry_exc:
            if "allow_home_recovery" not in str(retry_exc) and "allow_home_entry" not in str(retry_exc):
                raise
            return flow._resubmit_search_step(keyword)


def activate_interaction_search_task(
    flow: XiaohongshuInteractionFlow,
    *,
    keyword: str,
    iteration_index: int,
    search_query_mode: str = "keyword",
    is_first_task: bool = False,
    previous_search_keyword: str = "",
    allow_reuse_existing: bool = True,
    deadline_timestamp: float | None = None,
) -> str:
    keyword_text = str(keyword or "").strip()
    previous_keyword_text = str(previous_search_keyword or "").strip()
    query_mode = str(search_query_mode or "keyword").strip() or "keyword"
    is_title_fallback = query_mode in {"title_short", "title_long"}
    config_target_users = getattr(flow.config, "target_users", None) or []
    config_target_titles = getattr(flow.config, "target_note_title_keywords", None) or []
    has_target_note_requirements = bool(
        config_target_users
        or config_target_titles
        or (getattr(flow.config, "target_note_specs", None) or [])
        or (getattr(flow, "target_note_specs", None) or [])
    )
    allow_home_entry = bool(
        has_target_note_requirements
        and query_mode == "keyword"
        and is_first_task
        and not previous_keyword_text
    )
    allow_home_recovery = bool(not has_target_note_requirements and not is_title_fallback)
    if (
        (allow_reuse_existing or is_first_task)
        and
        previous_keyword_text
        and previous_keyword_text == keyword_text
        and _search_results_match_keyword(flow.d, keyword_text)
    ):
        if is_title_fallback:
            flow.current_search_keyword = keyword_text
            if hasattr(flow, "_mark_target_search_query_active"):
                flow._mark_target_search_query_active(keyword_text)
            return "reuse_search_results"
        ready_mode = ensure_search_results_ready(flow, iteration_index)
        flow.current_search_keyword = keyword_text
        if hasattr(flow, "_mark_target_search_query_active"):
            flow._mark_target_search_query_active(keyword_text)
        if ready_mode == "return_to_search_results":
            flow.recorder.emit_action(
                f"iteration_{iteration_index}_reuse_existing_search_results",
                keyword=keyword_text,
                previous_keyword=previous_keyword_text,
                reused=True,
                is_first_task=bool(is_first_task),
                iteration=iteration_index,
            )
            return "reuse_search_results"
        return ready_mode

    if (
        not is_title_fallback
        and previous_keyword_text
        and previous_keyword_text == keyword_text
        and not allow_reuse_existing
        and not is_first_task
    ):
        flow._run_step(
            f"iteration_{iteration_index}_return_to_home_before_same_keyword_resubmit",
            lambda: {"ready": True} if return_to_home_without_restart(flow.d) else False,
            raise_on_false=False,
            false_status="skipped",
            iteration=iteration_index,
            keyword=keyword_text,
        )

    if not is_title_fallback and not allow_home_entry:
        ensure_search_results_ready(flow, iteration_index)
    search_submit_deadline = (
        time.time() + TITLE_SEARCH_SUBMIT_TIMEOUT_SECONDS
        if is_title_fallback
        else deadline_timestamp
    )
    if is_title_fallback and deadline_timestamp is not None:
        search_submit_deadline = min(search_submit_deadline, float(deadline_timestamp))
    search_result = flow._run_step(
        f"iteration_{iteration_index}_activate_search_keyword",
        lambda: _resubmit_search_step(
            flow,
            keyword_text,
            allow_home_recovery=allow_home_recovery,
            allow_home_entry=allow_home_entry,
            deadline_timestamp=search_submit_deadline,
        ),
        raise_on_false=False,
        false_status="skipped",
        iteration=iteration_index,
        keyword=keyword_text,
        search_query_mode=query_mode,
    )
    if search_result:
        flow.current_search_keyword = keyword_text
        if hasattr(flow, "_mark_target_search_query_active"):
            flow._mark_target_search_query_active(keyword_text)
        return "resubmit_search"

    if previous_keyword_text and previous_keyword_text != keyword_text and not has_target_note_requirements:
        fallback_result = flow._run_step(
            f"iteration_{iteration_index}_return_to_home_before_keyword_resubmit_retry",
            lambda: {"ready": True} if return_to_home_without_restart(flow.d) else False,
            raise_on_false=False,
            false_status="skipped",
            iteration=iteration_index,
            keyword=keyword_text,
            previous_keyword=previous_keyword_text,
        )
        if fallback_result:
            retry_result = flow._run_step(
                f"iteration_{iteration_index}_activate_search_keyword_after_home_retry",
                lambda: _resubmit_search_step(flow, keyword_text, allow_home_recovery=True),
                raise_on_false=False,
                false_status="skipped",
                iteration=iteration_index,
                keyword=keyword_text,
                previous_keyword=previous_keyword_text,
            )
            if retry_result:
                flow.current_search_keyword = keyword_text
                if hasattr(flow, "_mark_target_search_query_active"):
                    flow._mark_target_search_query_active(keyword_text)
                return "resubmit_search_after_home_retry"
    elif previous_keyword_text and previous_keyword_text != keyword_text and has_target_note_requirements:
        flow.recorder.emit_action(
            f"iteration_{iteration_index}_skip_home_retry_for_target_search",
            keyword=keyword_text,
            previous_keyword=previous_keyword_text,
            reason="目标笔记搜索切换失败时不回首页重试，避免误点相机/相册",
            iteration=iteration_index,
        )

    if (
        not is_title_fallback
        and previous_keyword_text
        and previous_keyword_text == keyword_text
        and not allow_reuse_existing
        and not is_first_task
    ):
        fallback_result = flow._run_step(
            f"iteration_{iteration_index}_reuse_same_keyword_results_after_resubmit_failed",
            flow._return_to_search_results_step,
            raise_on_false=False,
            false_status="skipped",
            iteration=iteration_index,
            keyword=keyword_text,
        )
        if fallback_result and _search_results_match_keyword(flow.d, keyword_text):
            flow.current_search_keyword = keyword_text
            if hasattr(flow, "_mark_target_search_query_active"):
                flow._mark_target_search_query_active(keyword_text)
            flow.recorder.emit_action(
                f"iteration_{iteration_index}_reuse_existing_search_results_after_resubmit_failed",
                keyword=keyword_text,
                previous_keyword=previous_keyword_text,
                reused=True,
                is_first_task=bool(is_first_task),
                iteration=iteration_index,
            )
            return "reuse_search_results_after_resubmit_failed"

    allow_browse_only_restart = bool(
        getattr(flow.config, "browse_only", False)
        and not config_target_users
        and not config_target_titles
    )
    if allow_browse_only_restart:
        restart_result = flow._run_step(
            f"iteration_{iteration_index}_restart_xiaohongshu_before_resubmit_search",
            flow._start_app_step,
            raise_on_false=False,
            false_status="skipped",
            iteration=iteration_index,
            keyword=keyword_text,
        )
        if restart_result:
            return_to_home_without_restart(flow.d)
            restart_search_result = flow._run_step(
                f"iteration_{iteration_index}_resubmit_search_after_restart",
                lambda: _resubmit_search_step(flow, keyword_text),
                raise_on_false=False,
                false_status="skipped",
                iteration=iteration_index,
                keyword=keyword_text,
            )
            if restart_search_result:
                flow.current_search_keyword = keyword_text
                if hasattr(flow, "_mark_target_search_query_active"):
                    flow._mark_target_search_query_active(keyword_text)
                return "resubmit_search_after_restart"

    flow.recorder.emit_action(
        f"iteration_{iteration_index}_search_submit_failed_without_restart",
        keyword=keyword_text,
        previous_keyword=previous_keyword_text,
        reason=(
            "目标笔记搜索切换失败，跳过当前搜索计划"
            if has_target_note_requirements
            else "任务切换搜索词失败，按禁重启策略终止当前任务"
        ),
        package=(flow.d.app_current() or {}).get("package"),
        activity=(flow.d.app_current() or {}).get("activity"),
        iteration=iteration_index,
    )
    if has_target_note_requirements:
        return "search_submit_failed"
    raise RuntimeError(f"任务切换搜索词失败，已禁止重启小红书后重试: {keyword_text}")


def prepare_interaction_session(flow: XiaohongshuInteractionFlow) -> None:
    flow._run_step(
        "connect_device",
        flow._connect_device_step,
        adb_device=flow.config.adb_device,
        cloud_name=flow.config.cloud_name,
    )
    log("✓ 设备已连接")

    current_app = flow.d.app_current() or {}
    current_package = current_app.get("package")
    current_activity = current_app.get("activity")
    if current_package == "com.xingin.xhs":
        flow.recorder.skip_step(
            "start_xiaohongshu",
            "小红书已在前台，直接复用当前会话",
            package=current_package,
            activity=current_activity,
        )
        flow.recorder.emit_action(
            "reuse_xiaohongshu_session_before_search",
            package=current_package,
            activity=current_activity,
        )
        log("✓ 小红书已在前台，直接复用当前会话")
    else:
        flow._run_step("start_xiaohongshu", flow._start_app_step)
        flow.recorder.emit_action(
            "restart_xiaohongshu_before_search",
            package=(flow.d.app_current() or {}).get("package"),
            activity=(flow.d.app_current() or {}).get("activity"),
        )
        log("✓ 开始养号前已重进一次小红书")

    has_target_requirements = bool(
        (flow.config.target_users or [])
        or (flow.config.target_note_title_keywords or [])
        or (getattr(flow.config, "target_note_specs", None) or [])
        or (getattr(flow, "target_note_specs", None) or [])
    )
    if _is_search_results_page(flow.d) and _search_results_match_keyword(flow.d, flow.config.keyword):
        flow.recorder.skip_step(
            "return_to_home_before_search",
            "已在当前关键词搜索结果页，直接复用当前结果",
            package=(flow.d.app_current() or {}).get("package"),
            activity=(flow.d.app_current() or {}).get("activity"),
            has_target_requirements=has_target_requirements,
        )
        log("✓ 已在当前关键词搜索结果页，直接继续")
        if not has_target_requirements:
            flow._run_step(
                "switch_to_note_tab",
                flow._switch_note_tab_step,
                raise_on_false=False,
                false_status="skipped",
            )
        flow.current_search_keyword = flow.config.keyword
        if hasattr(flow, "_mark_target_search_query_active"):
            flow._mark_target_search_query_active(flow.config.keyword)
        search_result = True
    elif _is_search_results_page(flow.d):
        if has_target_requirements:
            flow._run_step(
                "restart_xiaohongshu_before_targeted_search_reset",
                flow._start_app_step,
                raise_on_false=False,
                false_status="skipped",
                keyword=flow.config.keyword,
            )
        flow.recorder.emit_action(
            "search_results_keyword_mismatch",
            expected_keyword=flow.config.keyword,
            header_keyword=_extract_search_results_header_keyword(flow.d) if _is_search_results_page(flow.d) else "",
            package=(flow.d.app_current() or {}).get("package"),
            activity=(flow.d.app_current() or {}).get("activity"),
        )
        if return_to_home_without_restart(flow.d):
            flow.recorder.emit_action(
                "return_to_home_before_search",
                package=(flow.d.app_current() or {}).get("package"),
                activity=(flow.d.app_current() or {}).get("activity"),
                reason="检测到旧搜索结果，回首页重新搜索",
            )
            log("✓ 检测到旧搜索结果，已回首页重搜")
        else:
            flow.recorder.skip_step(
                "return_to_home_before_search",
                "检测到旧搜索结果，但未能稳定回首页，继续直接重搜",
                package=(flow.d.app_current() or {}).get("package"),
                activity=(flow.d.app_current() or {}).get("activity"),
            )
        search_result = flow._run_step(
            "submit_search",
            flow._submit_search_step,
            raise_on_false=False,
            false_status="skipped",
            keyword=flow.config.keyword,
        )
    elif _is_search_input_page(flow.d):
        flow.recorder.skip_step(
            "return_to_home_before_search",
            "重进后已在搜索输入页，直接提交搜索",
            package=(flow.d.app_current() or {}).get("package"),
            activity=(flow.d.app_current() or {}).get("activity"),
        )
        search_result = flow._run_step(
            "submit_search",
            flow._submit_search_step,
            raise_on_false=False,
            false_status="skipped",
            keyword=flow.config.keyword,
        )
    elif return_to_home_without_restart(flow.d):
        flow.recorder.emit_action(
            "return_to_home_before_search",
            package=(flow.d.app_current() or {}).get("package"),
            activity=(flow.d.app_current() or {}).get("activity"),
        )
        log("✓ 已回到首页，再开始搜索")
        search_result = flow._run_step(
            "submit_search",
            flow._submit_search_step,
            raise_on_false=False,
            false_status="skipped",
            keyword=flow.config.keyword,
        )
    else:
        flow.recorder.skip_step(
            "return_to_home_before_search",
            "重进 App 后未能稳定回到首页，继续尝试直接搜索",
            package=(flow.d.app_current() or {}).get("package"),
            activity=(flow.d.app_current() or {}).get("activity"),
        )
        search_result = flow._run_step(
            "submit_search",
            flow._submit_search_step,
            raise_on_false=False,
            false_status="skipped",
            keyword=flow.config.keyword,
        )
    reused_current_results = search_result is True
    if not search_result:
        flow.recorder.emit_action(
            "submit_search_failed_without_restart",
            reason="重进小红书后搜索失败，按禁重启策略终止当前任务",
            header_keyword=_extract_search_results_header_keyword(flow.d) if _is_search_results_page(flow.d) else "",
            is_search_results_page=_is_search_results_page(flow.d),
            is_search_input_page=_is_search_input_page(flow.d),
            package=(flow.d.app_current() or {}).get("package"),
            activity=(flow.d.app_current() or {}).get("activity"),
        )
        log("⚠ 重进小红书后搜索失败，已禁止自动重启小红书，终止当前任务")
        raise RuntimeError(f"重进小红书后搜索失败，已禁止自动重启后重试: {flow.config.keyword}")
    if not reused_current_results:
        log("✓ 已提交搜索")

    if (not reused_current_results or not flow.current_search_keyword) and not has_target_requirements:
        flow._run_step(
            "switch_to_note_tab",
            flow._switch_note_tab_step,
            raise_on_false=False,
            false_status="skipped",
        )
    flow.current_search_keyword = flow.config.keyword


def reset_iteration_state(flow: XiaohongshuInteractionFlow) -> None:
    flow.current_detail_author = ""
    flow.current_content_type = "unknown"
    flow.current_card_signature = ""
    flow.current_note_index = 0
    flow.current_target_user = ""
    flow.current_matched_title_keyword = ""
    if hasattr(flow, "current_matched_target_spec_key"):
        flow.current_matched_target_spec_key = ""
    flow.current_priority_blogger = ""


def recover_interaction_session(flow: XiaohongshuInteractionFlow, iteration_index: int) -> str:
    return_result = flow._run_step(
        f"iteration_{iteration_index}_return_to_search_results",
        flow._return_to_search_results_step,
        raise_on_false=False,
        false_status="skipped",
        iteration=iteration_index,
    )
    if return_result:
        return "return_to_search_results"

    search_result = flow._run_step(
        f"iteration_{iteration_index}_resubmit_search",
        flow._submit_search_step,
        raise_on_false=False,
        false_status="skipped",
        iteration=iteration_index,
        keyword=flow.config.keyword,
    )
    if search_result:
        flow._run_step(
            f"iteration_{iteration_index}_switch_to_note_tab",
            flow._switch_note_tab_step,
            raise_on_false=False,
            false_status="skipped",
            iteration=iteration_index,
        )
        return "resubmit_search"

    allow_browse_only_restart = bool(
        flow.config.browse_only
        and not (flow.config.target_users or [])
        and not (flow.config.target_note_title_keywords or [])
    )
    if allow_browse_only_restart:
        restart_result = flow._run_step(
            f"iteration_{iteration_index}_restart_xiaohongshu_before_search_recovery",
            flow._start_app_step,
            raise_on_false=False,
            false_status="skipped",
            iteration=iteration_index,
            keyword=flow.config.keyword,
        )
        if restart_result:
            return_to_home_without_restart(flow.d)
            restart_search_result = flow._run_step(
                f"iteration_{iteration_index}_resubmit_search_after_search_recovery_restart",
                flow._submit_search_step,
                raise_on_false=False,
                false_status="skipped",
                iteration=iteration_index,
                keyword=flow.config.keyword,
            )
            if restart_search_result:
                flow._run_step(
                    f"iteration_{iteration_index}_switch_to_note_tab_after_restart",
                    flow._switch_note_tab_step,
                    raise_on_false=False,
                    false_status="skipped",
                    iteration=iteration_index,
                )
                return "resubmit_search_after_restart"

    flow.recorder.emit_action(
        f"iteration_{iteration_index}_recover_search_failed_without_restart",
        reason="返回搜索结果与重提搜索均失败，按禁重启策略终止当前轮次",
        keyword=flow.config.keyword,
        package=(flow.d.app_current() or {}).get("package"),
        activity=(flow.d.app_current() or {}).get("activity"),
        iteration=iteration_index,
    )
    raise RuntimeError(f"搜索结果恢复失败，已禁止重启小红书后重试: {flow.config.keyword}")


def prepare_home_feed_session(flow: XiaohongshuInteractionFlow) -> None:
    flow._run_step(
        "connect_device",
        flow._connect_device_step,
        adb_device=flow.config.adb_device,
        cloud_name=flow.config.cloud_name,
    )
    log("✓ 设备已连接")

    current_app = flow.d.app_current() or {}
    current_package = current_app.get("package")
    current_activity = current_app.get("activity")
    if current_package == "com.xingin.xhs":
        flow.recorder.skip_step(
            "start_xiaohongshu",
            "小红书已在前台，直接复用当前会话",
            package=current_package,
            activity=current_activity,
        )
        flow.recorder.emit_action(
            "reuse_xiaohongshu_session_before_home_feed",
            package=current_package,
            activity=current_activity,
        )
    else:
        flow._run_step("start_xiaohongshu", flow._start_app_step)
        flow.recorder.emit_action(
            "restart_xiaohongshu_before_home_feed",
            package=(flow.d.app_current() or {}).get("package"),
            activity=(flow.d.app_current() or {}).get("activity"),
        )

    home_ready = flow._run_step(
        "return_to_home_feed",
        lambda: {"ready": True} if return_to_home_without_restart(flow.d) else False,
        raise_on_false=False,
        false_status="skipped",
        mode="home_feed",
    )
    if not home_ready or not is_home_page(flow.d):
        raise RuntimeError("无法回到首页信息流，不能开始主页随机养号")
    flow.current_search_keyword = ""
    log("✓ 已回到首页信息流")


def recover_home_feed_session(flow: XiaohongshuInteractionFlow, iteration_index: int) -> str:
    return_home_result = flow._run_step(
        f"iteration_{iteration_index}_return_to_home_feed",
        lambda: {"ready": True} if return_to_home_without_restart(flow.d) else False,
        raise_on_false=False,
        false_status="skipped",
        iteration=iteration_index,
        mode="home_feed",
    )
    if return_home_result and is_home_page(flow.d):
        return "return_to_home_feed"

    start_result = flow._run_step(
        f"iteration_{iteration_index}_restart_xiaohongshu_to_home_feed",
        flow._start_app_step,
        raise_on_false=False,
        false_status="skipped",
        iteration=iteration_index,
        mode="home_feed",
    )
    if start_result and return_to_home_without_restart(flow.d):
        return "restart_xiaohongshu_to_home_feed"

    flow.recorder.emit_action(
        f"iteration_{iteration_index}_recover_home_feed_failed",
        reason="返回首页与重进小红书均失败，终止当前轮次",
        package=(flow.d.app_current() or {}).get("package"),
        activity=(flow.d.app_current() or {}).get("activity"),
        iteration=iteration_index,
    )
    raise RuntimeError("首页信息流恢复失败，已禁止继续重试")


def _random_home_feed_scroll(
    flow: XiaohongshuInteractionFlow,
    *,
    index: int,
    iteration_index: int,
) -> None:
    width, height = flow.d.window_size()
    start_x = int(width * random.uniform(0.44, 0.58))
    end_x = int(width * random.uniform(0.42, 0.60))
    start_y = int(height * random.uniform(0.76, 0.88))
    end_y = int(height * random.uniform(0.18, 0.42))
    duration = round(random.uniform(0.12, 0.26), 3)
    flow.d.swipe(start_x, start_y, end_x, end_y, duration)
    flow.recorder.emit_action(
        "home_feed_scroll",
        index=index,
        iteration=iteration_index,
        start_x=start_x,
        start_y=start_y,
        end_x=end_x,
        end_y=end_y,
        duration=duration,
    )


def _should_open_home_feed_detail(
    *,
    visible_priority_blogger: str | None,
    has_normal_open_budget: bool,
    normal_open_selected: bool,
) -> bool:
    return bool(visible_priority_blogger) or bool(
        has_normal_open_budget and normal_open_selected
    )


def _resolve_note_action_flags(
    *,
    like: bool,
    collect: bool,
    priority_blogger: str | None,
) -> tuple[bool, bool]:
    force_priority_actions = bool(str(priority_blogger or "").strip())
    return bool(like or force_priority_actions), bool(collect or force_priority_actions)


def _required_note_actions_confirmed(
    *,
    should_like: bool,
    should_collect: bool,
    action_supported_content: bool,
    like_result: Any,
    collect_result: Any,
) -> bool:
    like_required = bool(should_like and action_supported_content)
    collect_required = bool(should_collect and action_supported_content)
    return bool(
        (not like_required or _note_action_is_confirmed(like_result))
        and (not collect_required or _note_action_is_confirmed(collect_result))
    )


def _open_home_feed_note(
    flow: XiaohongshuInteractionFlow,
    *,
    iteration_index: int,
    card_index: int,
    candidates: Optional[List[SearchResultCard]] = None,
) -> Dict[str, Any] | bool:
    _clear_transient_overlays(flow.d)
    candidates = list(candidates) if candidates is not None else _collect_home_feed_cards(flow.d)
    if not candidates:
        flow.recorder.emit_action(
            "home_feed_no_safe_note_card",
            iteration=iteration_index,
            card_index=card_index,
        )
        return False

    priority_cards = [
        card
        for card in candidates
        if _match_priority_blogger(card.author, flow.config.priority_blogger_whitelist)
        and _build_card_signature(card) not in flow.priority_blogger_processed_card_signatures
    ]
    random_candidates = [
        card
        for card in candidates[: min(3, len(candidates))]
        if not (
            _match_priority_blogger(card.author, flow.config.priority_blogger_whitelist)
            and _build_card_signature(card) in flow.priority_blogger_processed_card_signatures
        )
    ]
    chosen_card = priority_cards[0] if priority_cards else random.choice(random_candidates or candidates[: min(3, len(candidates))])
    card_priority_blogger = _match_priority_blogger(
        chosen_card.author,
        flow.config.priority_blogger_whitelist,
    )
    card_signature = _build_card_signature(chosen_card)
    _tap_search_result_card_body(flow.d, chosen_card, settle_range=(0.45, 1.05))
    if not _wait_for_search_result_destination(flow.d, timeout=8):
        return False
    if _is_live_room_context(flow.d):
        flow.recorder.emit_action(
            "home_feed_opened_live_room",
            iteration=iteration_index,
            card_index=card_index,
        )
        flow.d.press("back")
        time.sleep(1.0)
        return False
    if _is_any_profile_page(flow.d):
        flow.recorder.emit_action(
            "home_feed_opened_profile_page",
            iteration=iteration_index,
            card_index=card_index,
        )
        flow.d.press("back")
        time.sleep(1.0)
        return False
    if not _is_note_detail_context(flow.d):
        return False
    detail_author = _extract_detail_author(flow.d)
    content_type = _detect_detail_content_type(flow.d)
    detail_priority_blogger = (
        _match_priority_blogger(detail_author, flow.config.priority_blogger_whitelist)
        if detail_author
        else None
    )
    if card_priority_blogger and not detail_priority_blogger:
        flow.recorder.emit_action(
            "priority_blogger_detail_author_mismatch",
            source="home_feed",
            iteration=iteration_index,
            card_index=card_index,
            card_author=chosen_card.author,
            detail_author=detail_author,
            expected_priority_blogger=card_priority_blogger,
            card_signature=card_signature,
        )
        flow.d.press("back")
        time.sleep(1.0)
        return False
    if _is_non_note_content_type(content_type):
        flow.recorder.emit_action(
            "home_feed_opened_non_note_detail",
            iteration=iteration_index,
            card_index=card_index,
            content_type=content_type,
            detail_author=detail_author,
        )
        flow.d.press("back")
        time.sleep(1.0)
        return False
    flow.current_detail_author = detail_author or ""
    flow.current_content_type = content_type or "unknown"
    flow.current_card_signature = card_signature or f"home_feed:{iteration_index}:{card_index}:{time.time_ns()}"
    flow.current_priority_blogger = detail_priority_blogger or ""
    if flow.current_priority_blogger:
        flow.recorder.emit_action(
            "priority_blogger_whitelist_hit",
            source="home_feed",
            priority_blogger=flow.current_priority_blogger,
            card_author=chosen_card.author,
            detail_author=detail_author,
            card_signature=flow.current_card_signature,
            iteration=iteration_index,
        )
    return {
        "detail_author": flow.current_detail_author,
        "content_type": flow.current_content_type,
        "card_signature": flow.current_card_signature,
        "priority_blogger": flow.current_priority_blogger,
    }


def run_home_feed_browse_iteration(
    flow: XiaohongshuInteractionFlow,
    *,
    iteration_index: int,
    max_feed_swipes: int,
    min_dwell_seconds: float,
    max_dwell_seconds: float,
    min_note_swipes: int,
    max_note_swipes: int,
    deadline_timestamp: Optional[float] = None,
    stop_requested: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    reset_iteration_state(flow)
    if not isinstance(getattr(flow, "target_card_open_failure_counts", None), dict):
        flow.target_card_open_failure_counts = {}
    if not isinstance(getattr(flow, "runtime_failed_target_spec_keys", None), set):
        flow.runtime_failed_target_spec_keys = set()
    if not isinstance(getattr(flow, "runtime_failed_target_titles", None), set):
        flow.runtime_failed_target_titles = set()
    if not isinstance(getattr(flow, "partial_action_failed_target_spec_keys", None), set):
        flow.partial_action_failed_target_spec_keys = set()

    def _should_stop() -> bool:
        if not callable(stop_requested):
            return False
        try:
            return bool(stop_requested())
        except Exception:
            return False

    stopped_by_request = _should_stop()
    if stopped_by_request:
        flow.recorder.emit_action(
            "nurture_stop_requested",
            iteration=iteration_index,
            note_open=False,
            mode="home_feed",
        )
        return {
            "processed_notes": 0,
            "feed_swipes": 0,
            "opened_notes": 0,
            "completed_all_targets": False,
            "stop_requested": True,
        }
    if not is_home_page(flow.d) and not return_to_home_without_restart(flow.d):
        raise RuntimeError("当前不在首页信息流，无法执行主页随机养号")

    feed_swipes = 0
    opened_notes = 0
    skipped_profile_entries = 0
    skipped_open_failures = 0
    total_browse_seconds = 0.0
    total_detail_scrolls = 0
    max_swipes = max(1, int(max_feed_swipes or 1))

    while feed_swipes < max_swipes:
        if _should_stop():
            stopped_by_request = True
            break
        if deadline_timestamp and time.time() >= deadline_timestamp:
            break

        _random_pause(
            flow,
            "home_feed_card_pause",
            min_seconds=max(1.2, float(min_dwell_seconds) * 0.35),
            max_seconds=max(2.6, min(float(max_dwell_seconds) * 0.55, 7.5)),
            iteration=iteration_index,
            card_index=feed_swipes + 1,
        )
        if _should_stop():
            stopped_by_request = True
            break

        visible_candidates = (
            _collect_home_feed_cards(flow.d)
            if flow.config.priority_blogger_whitelist
            else None
        )
        visible_priority_blogger = next(
            (
                _match_priority_blogger(card.author, flow.config.priority_blogger_whitelist)
                for card in (visible_candidates or [])
                if _match_priority_blogger(card.author, flow.config.priority_blogger_whitelist)
                and _build_card_signature(card) not in flow.priority_blogger_processed_card_signatures
            ),
            None,
        )
        remaining_seconds = None if deadline_timestamp is None else max(0.0, deadline_timestamp - time.time())
        has_normal_open_budget = bool(
            remaining_seconds is None
            or remaining_seconds >= max(6.0, float(min_dwell_seconds) + 2.0)
        )
        normal_open_selected = bool(
            not visible_priority_blogger
            and has_normal_open_budget
            and random.random() < 0.26
        )
        should_open_detail = _should_open_home_feed_detail(
            visible_priority_blogger=visible_priority_blogger,
            has_normal_open_budget=has_normal_open_budget,
            normal_open_selected=normal_open_selected,
        )
        if should_open_detail:
            open_result = flow._run_step(
                f"iteration_{iteration_index}_open_home_feed_note",
                lambda visible_candidates=visible_candidates: _open_home_feed_note(
                    flow,
                    iteration_index=iteration_index,
                    card_index=feed_swipes + 1,
                    candidates=visible_candidates,
                ),
                raise_on_false=False,
                false_status="skipped",
                iteration=iteration_index,
                mode="home_feed",
                card_index=feed_swipes + 1,
                visible_priority_blogger=visible_priority_blogger,
            )
            if open_result:
                opened_notes += 1
                browse_result = _random_browse_note(
                    flow,
                    note_index=opened_notes,
                    target_user="",
                    search_keyword="home_feed",
                    min_dwell_seconds=min_dwell_seconds,
                    max_dwell_seconds=max_dwell_seconds,
                    min_swipes=min_note_swipes,
                    max_swipes=max_note_swipes,
                )
                total_browse_seconds += float(browse_result.get("browse_seconds") or 0.0)
                total_detail_scrolls += int(browse_result.get("scroll_count") or 0)
                like_result: Dict[str, Any] | bool = {"action_state": "skipped"}
                collect_result: Dict[str, Any] | bool = {"action_state": "skipped"}
                if flow.current_priority_blogger:
                    like_result = flow._run_step(
                        "priority_blogger_like_note",
                        flow._like_note_step,
                        raise_on_false=False,
                        false_status="warning",
                        source="home_feed",
                        priority_blogger=flow.current_priority_blogger,
                        iteration=iteration_index,
                    )
                    flow.recorder.emit_priority_blogger_action(
                        "like",
                        source="home_feed",
                        priority_blogger=flow.current_priority_blogger,
                        action_state=(like_result or {}).get("action_state") if isinstance(like_result, dict) else "failed",
                        iteration=iteration_index,
                    )
                    collect_result = flow._run_step(
                        "priority_blogger_collect_note",
                        flow._collect_note_step,
                        raise_on_false=False,
                        false_status="warning",
                        source="home_feed",
                        priority_blogger=flow.current_priority_blogger,
                        iteration=iteration_index,
                    )
                    flow.recorder.emit_priority_blogger_action(
                        "collect",
                        source="home_feed",
                        priority_blogger=flow.current_priority_blogger,
                        action_state=(collect_result or {}).get("action_state") if isinstance(collect_result, dict) else "failed",
                        iteration=iteration_index,
                    )
                priority_actions_confirmed = bool(
                    not flow.current_priority_blogger
                    or (
                        _note_action_is_confirmed(like_result)
                        and _note_action_is_confirmed(collect_result)
                    )
                )
                if flow.current_card_signature and priority_actions_confirmed:
                    flow.processed_card_signatures.add(flow.current_card_signature)
                    if flow.current_priority_blogger:
                        flow.priority_blogger_processed_card_signatures.add(
                            flow.current_card_signature
                        )
                elif flow.current_card_signature:
                    flow.rejected_card_signatures.add(flow.current_card_signature)
                return_result = flow._run_step(
                    f"iteration_{iteration_index}_return_to_home_feed_after_detail",
                    lambda: {"ready": True} if return_to_home_without_restart(flow.d) else False,
                    raise_on_false=False,
                    false_status="skipped",
                    iteration=iteration_index,
                    mode="home_feed",
                    card_index=feed_swipes + 1,
                )
                if not return_result:
                    raise RuntimeError("浏览详情后未能回到首页信息流")
                if flow.current_priority_blogger:
                    if priority_actions_confirmed:
                        flow.recorder.emit_action(
                            "priority_blogger_note_processed",
                            note_index=opened_notes,
                            priority_blogger=flow.current_priority_blogger,
                            source="home_feed",
                            iteration=iteration_index,
                        )
                    else:
                        flow.recorder.emit_action(
                            "priority_blogger_note_partial_action_failed",
                            completion_status="partial_action_failed",
                            note_index=opened_notes,
                            priority_blogger=flow.current_priority_blogger,
                            source="home_feed",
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
                            iteration=iteration_index,
                        )
                if _should_stop():
                    stopped_by_request = True
                    break
            else:
                if _is_any_profile_page(flow.d):
                    skipped_profile_entries += 1
                else:
                    skipped_open_failures += 1
                if not is_home_page(flow.d):
                    return_to_home_without_restart(flow.d)

        if deadline_timestamp and time.time() >= deadline_timestamp:
            break
        if _should_stop():
            stopped_by_request = True
            break

        _random_pause(
            flow,
            "home_feed_scroll_pause",
            min_seconds=0.20,
            max_seconds=0.75,
            iteration=iteration_index,
            card_index=feed_swipes + 1,
        )
        _random_home_feed_scroll(flow, index=feed_swipes + 1, iteration_index=iteration_index)
        feed_swipes += 1

    if stopped_by_request:
        flow.recorder.emit_action(
            "nurture_stop_requested",
            iteration=iteration_index,
            note_open=False,
            mode="home_feed",
        )
    return {
        "processed_notes": max(feed_swipes, opened_notes),
        "feed_swipes": feed_swipes,
        "opened_notes": opened_notes,
        "skipped_profile_entries": skipped_profile_entries,
        "skipped_open_failures": skipped_open_failures,
        "browse_seconds_total": round(total_browse_seconds, 3),
        "detail_scrolls_total": total_detail_scrolls,
        "completed_all_targets": opened_notes > 0 or feed_swipes > 0,
        "remaining_target_users": [],
        "remaining_target_title_keywords": [],
        "processed_target_counts": {},
        "processed_target_title_counts": {},
        "stop_requested": stopped_by_request,
    }


def ensure_search_results_ready(flow: XiaohongshuInteractionFlow, iteration_index: int) -> str:
    return_result = flow._run_step(
        f"iteration_{iteration_index}_ensure_search_results",
        flow._return_to_search_results_step,
        raise_on_false=False,
        false_status="skipped",
        iteration=iteration_index,
    )
    if return_result:
        return "return_to_search_results"

    search_result = flow._run_step(
        f"iteration_{iteration_index}_resubmit_search",
        lambda: flow._resubmit_search_step(flow.config.keyword),
        raise_on_false=False,
        false_status="skipped",
        iteration=iteration_index,
        keyword=flow.config.keyword,
    )
    if search_result:
        return "resubmit_search"

    flow.recorder.emit_action(
        f"iteration_{iteration_index}_ensure_search_results_failed_without_restart",
        reason="无法回到搜索结果页且重提搜索失败，按禁重启策略终止当前轮次",
        keyword=flow.config.keyword,
        package=(flow.d.app_current() or {}).get("package"),
        activity=(flow.d.app_current() or {}).get("activity"),
        iteration=iteration_index,
    )
    raise RuntimeError(f"搜索结果页恢复失败，已禁止重启小红书后重试: {flow.config.keyword}")


def run_probe_style_iteration(
    flow: XiaohongshuInteractionFlow,
    *,
    iteration_index: int,
    target_notes_per_user: int,
    search_max_scrolls: int,
    min_dwell_seconds: float,
    max_dwell_seconds: float,
    min_note_swipes: int,
    max_note_swipes: int,
    like: bool,
    collect: bool,
    allow_comment: bool = True,
    allow_follow_author: bool = True,
    deadline_timestamp: Optional[float] = None,
    stop_requested: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    reset_iteration_state(flow)
    if not isinstance(getattr(flow, "target_card_open_failure_counts", None), dict):
        flow.target_card_open_failure_counts = {}
    if not isinstance(getattr(flow, "runtime_failed_target_spec_keys", None), set):
        flow.runtime_failed_target_spec_keys = set()
    if not isinstance(getattr(flow, "runtime_failed_target_titles", None), set):
        flow.runtime_failed_target_titles = set()
    if not isinstance(getattr(flow, "partial_action_failed_target_spec_keys", None), set):
        flow.partial_action_failed_target_spec_keys = set()
    total_processed = 0
    total_interactions = 0
    search_activity_count = 0
    target_users = list(flow.config.target_users or [])
    last_browse_result: Dict[str, Any] | None = None
    redundant_like_counts: Dict[str, int] = {}
    redundant_collect_counts: Dict[str, int] = {}
    skip_like_targets: set[str] = set()
    skip_collect_targets: set[str] = set()
    target_search_plans = list(
        getattr(flow, "target_search_plans", None)
        or _build_target_search_plans(
            flow.config.keyword,
            flow.config.target_users,
            flow.config.target_note_title_keywords,
            getattr(flow, "target_note_specs", None),
            allow_title_search_fallback=flow.config.allow_title_search_fallback,
        )
        or [SearchKeywordPlan(query=flow.config.keyword, mode="keyword")]
    )

    def _should_stop() -> bool:
        if not callable(stop_requested):
            return False
        try:
            return bool(stop_requested())
        except Exception:
            return False

    def _completed_iteration_result(
        *,
        deadline_reached: bool = False,
        stopped_by_request: bool = False,
    ) -> Dict[str, Any]:
        browse_only_search_scan = bool(
            getattr(flow.config, "browse_only", False)
            and not target_users
            and not getattr(flow.config, "target_note_title_keywords", None)
            and not getattr(flow, "target_note_specs", None)
            and search_activity_count > 0
        )
        completed_all_targets = bool(
            browse_only_search_scan or flow._all_search_expansion_targets_completed()
        )
        return {
            "processed_notes": max(1, search_activity_count) if browse_only_search_scan else total_processed,
            "processed_target_counts": flow.target_processed_counts,
            "processed_target_title_counts": flow.target_title_processed_counts,
            "processed_target_spec_counts": getattr(flow, "target_spec_processed_counts", {}),
            "runtime_failed_target_spec_keys": sorted(
                getattr(flow, "runtime_failed_target_spec_keys", set()) or set()
            ),
            "partial_action_failed_target_spec_keys": sorted(
                getattr(flow, "partial_action_failed_target_spec_keys", set()) or set()
            ),
            "comments_sent_count": flow.comments_sent_count,
            "completed_all_targets": completed_all_targets,
            "browse_only_search_scan": browse_only_search_scan,
            "remaining_target_users": flow._remaining_target_users() if target_users else [],
            "remaining_target_title_keywords": flow._remaining_target_titles(),
            "remaining_target_spec_keys": (
                flow._remaining_target_spec_keys()
                if hasattr(flow, "_remaining_target_spec_keys")
                else []
            ),
            "target_users": target_users,
            "browse_result": last_browse_result or {},
            "deadline_reached": deadline_reached,
            "stop_requested": stopped_by_request,
        }

    def _finish_for_stop(*, note_open: bool = False) -> Dict[str, Any]:
        if note_open:
            flow._run_step(
                "return_to_search_results_after_stop_request",
                flow._return_to_search_results_step,
                raise_on_false=False,
                false_status="warning",
                iteration=iteration_index,
            )
        flow.recorder.emit_action(
            "nurture_stop_requested",
            iteration=iteration_index,
            note_open=note_open,
        )
        return _completed_iteration_result(stopped_by_request=True)

    for search_plan_index, search_plan in enumerate(target_search_plans):
        if _should_stop():
            return _finish_for_stop()
        if deadline_timestamp and time.time() >= deadline_timestamp:
            break
        if flow._all_search_expansion_targets_completed():
            break

        search_keyword = str(search_plan.query or "").strip()
        if not search_keyword:
            continue

        source_titles = [title for title in search_plan.source_titles if title]
        if hasattr(flow, "current_search_plan_source_titles"):
            flow.current_search_plan_source_titles = tuple(source_titles)
        if hasattr(flow, "current_search_plan_source_spec_keys"):
            flow.current_search_plan_source_spec_keys = tuple(
                str(key or "").strip()
                for key in (getattr(search_plan, "source_spec_keys", ()) or ())
                if str(key or "").strip()
            )
        remaining_titles = set(flow._remaining_target_titles())
        remaining_users = set(flow._remaining_target_users())
        remaining_spec_keys = set(flow._remaining_target_spec_keys()) if hasattr(flow, "_remaining_target_spec_keys") else set()
        has_followup_search_plan = any(
            (
                str(plan.query or "").strip()
                and _search_plan_targets_remaining(
                    flow,
                    plan,
                    remaining_titles=remaining_titles,
                    remaining_spec_keys=remaining_spec_keys,
                )
            )
            for plan in target_search_plans[search_plan_index + 1:]
        )
        if not _search_plan_targets_remaining(
            flow,
            search_plan,
            remaining_titles=remaining_titles,
            remaining_spec_keys=remaining_spec_keys,
        ):
            flow.recorder.emit_action(
                "skip_completed_title_search_query",
                iteration=iteration_index,
                search_keyword=search_keyword,
                search_query_mode=search_plan.mode,
                source_titles=source_titles,
                source_spec_keys=list(getattr(search_plan, "source_spec_keys", ()) or []),
                remaining_target_title_keywords=list(remaining_titles),
                remaining_target_spec_keys=list(remaining_spec_keys),
            )
            continue

        previous_search_keyword = str(getattr(flow, "current_search_keyword", "") or "").strip()
        query_submit_deadline = deadline_timestamp
        if search_plan.mode in {"title_short", "title_long"}:
            title_deadline = time.time() + TITLE_SEARCH_SUBMIT_TIMEOUT_SECONDS
            query_submit_deadline = (
                min(float(deadline_timestamp), title_deadline)
                if deadline_timestamp is not None
                else title_deadline
            )
        activation_result = activate_interaction_search_task(
            flow,
            keyword=search_keyword,
            iteration_index=iteration_index,
            search_query_mode=search_plan.mode,
            is_first_task=(search_plan_index == 0),
            previous_search_keyword=previous_search_keyword,
            deadline_timestamp=query_submit_deadline,
        )
        if activation_result == "search_submit_failed":
            if deadline_timestamp and time.time() >= deadline_timestamp:
                flow.recorder.emit_action(
                    "search_submit_deadline_reached",
                    iteration=iteration_index,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                )
                return _completed_iteration_result(deadline_reached=True)
            exhausted_keys = getattr(flow, "exhausted_search_query_keys", set())
            exhausted_keys.add(_search_plan_state_key(search_plan))
            flow.exhausted_search_query_keys = exhausted_keys
            flow.recorder.emit_action(
                "search_query_exhausted",
                iteration=iteration_index,
                search_keyword=search_keyword,
                search_query_mode=search_plan.mode,
                reason="search_submit_failed",
            )
            if search_plan.mode == "keyword":
                raise RuntimeError(f"主搜索词提交失败，已停止当前任务包: {search_keyword}")
            flow.runtime_failed_target_spec_keys.update(
                str(key or "").strip()
                for key in (getattr(search_plan, "source_spec_keys", ()) or ())
                if str(key or "").strip()
            )
            flow.runtime_failed_target_titles.update(source_titles)
            flow.recorder.emit_action(
                "target_search_plan_runtime_failed",
                iteration=iteration_index,
                search_keyword=search_keyword,
                search_query_mode=search_plan.mode,
                source_spec_keys=list(getattr(search_plan, "source_spec_keys", ()) or ()),
                source_titles=source_titles,
                reason="title_search_submit_failed",
            )
            continue

        search_scrolls = 0
        search_started_at = time.monotonic()
        last_hit_at = search_started_at
        latest_mode_enabled = False
        latest_sort_enabled = False
        empty_recovery_attempted = False
        consecutive_empty_scans = 0
        consecutive_no_progress_scans = 0
        last_visible_signature = ""
        target_search_mode = bool(
            target_users
            or flow.config.target_note_title_keywords
            or getattr(flow, "target_note_specs", None)
        )
        has_title_fallback = has_followup_search_plan and bool(
            flow.config.target_note_title_keywords or getattr(flow, "target_note_specs", None)
        )
        remaining_target_count = _count_remaining_search_targets(
            remaining_users=remaining_users,
            remaining_titles=remaining_titles,
            remaining_spec_keys=remaining_spec_keys,
        )
        query_pacing = _build_search_query_pacing(
            search_query_mode=search_plan.mode,
            search_max_scrolls=search_max_scrolls,
            has_title_fallback=has_title_fallback,
            remaining_target_count=remaining_target_count,
            target_search_mode=target_search_mode,
        )
        main_search_min_scrolls = query_pacing.main_search_min_scrolls
        latest_switch_min_scrolls = query_pacing.latest_switch_min_scrolls
        latest_switch_no_hit_seconds = query_pacing.latest_switch_no_hit_seconds
        title_switch_no_hit_seconds = query_pacing.title_switch_no_hit_seconds
        max_scroll_budget = query_pacing.max_scroll_budget
        flow.recorder.emit_action(
            "search_query_pacing",
            iteration=iteration_index,
            search_keyword=search_keyword,
            search_query_mode=search_plan.mode,
            profile=query_pacing.profile,
            remaining_target_count=remaining_target_count,
            has_title_fallback=has_title_fallback,
            main_search_min_scrolls=main_search_min_scrolls,
            latest_switch_min_scrolls=latest_switch_min_scrolls,
            latest_switch_no_hit_seconds=round(latest_switch_no_hit_seconds, 3),
            title_switch_no_hit_seconds=round(title_switch_no_hit_seconds, 3),
            max_scroll_budget=max_scroll_budget,
            latest_sort_enabled=latest_sort_enabled,
        )
        active_query_verified = bool(
            _normalize_identity_text(search_keyword)
            in {
                _normalize_identity_text(item)
                for item in (
                    getattr(flow, "submitted_search_query_keys", set()) or set()
                )
                if _normalize_identity_text(item)
            }
        )

        while search_scrolls <= max_scroll_budget:
            if _should_stop():
                return _finish_for_stop()
            if deadline_timestamp and time.time() >= deadline_timestamp:
                break
            if flow._all_search_expansion_targets_completed():
                break
            has_explicit_targets = bool(
                flow.config.target_note_title_keywords
                or getattr(flow, "target_note_specs", None)
            )
            if (not target_users) and (not has_explicit_targets) and total_processed >= max(1, int(target_notes_per_user or 1)):
                break

            if not (
                _is_search_results_page(flow.d)
                if not target_search_mode
                else _is_active_search_query_results_page(
                    flow.d,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    allow_collapsed_header=active_query_verified,
                )
            ):
                drift_package = (flow.d.app_current() or {}).get("package")
                drift_activity = (flow.d.app_current() or {}).get("activity")
                drift_is_profile = _is_any_profile_page(flow.d)
                drift_is_note_detail = _is_note_detail_context(flow.d)
                drift_is_input = _is_search_input_page(flow.d)
                drift_is_results = _is_search_results_page(flow.d)
                drift_header_keyword = (
                    _extract_search_results_header_keyword(flow.d)
                    if drift_is_results
                    else ""
                )
                drift_snapshot = (
                    capture_flow_debug_snapshot(flow, f"iteration_{iteration_index}_context_drift_profile")
                    if drift_is_profile
                    else None
                )
                context_drift_result = flow._run_step(
                    f"iteration_{iteration_index}_return_to_search_results_on_context_drift",
                    flow._return_to_search_results_step,
                    raise_on_false=False,
                    false_status="skipped",
                    iteration=iteration_index,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    package=drift_package,
                    activity=drift_activity,
                    is_profile_page=drift_is_profile,
                    is_note_detail_context=drift_is_note_detail,
                    is_search_input_page=drift_is_input,
                    is_search_results_page=drift_is_results,
                    header_keyword=drift_header_keyword,
                    screenshot_path=(drift_snapshot or {}).get("screenshot_path"),
                    hierarchy_path=(drift_snapshot or {}).get("hierarchy_path"),
                )
                if context_drift_result and target_search_mode:
                    context_drift_result = _is_active_search_query_results_page(
                        flow.d,
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        allow_collapsed_header=active_query_verified,
                    )
                if not context_drift_result and target_search_mode:
                    flow.recorder.emit_action(
                        "search_context_drift_unrecovered",
                        iteration=iteration_index,
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        reason="search_context_lost_without_resubmit",
                        search_scrolls=search_scrolls,
                    )
                    raise RuntimeError(
                        f"搜索上下文恢复失败，已停止当前任务包: {search_keyword}"
                    )
                if not context_drift_result:
                    context_drift_result = flow._run_step(
                        f"iteration_{iteration_index}_recover_search_context_drift",
                        lambda: flow._recover_empty_search_results_step(
                            search_keyword,
                            latest_mode_enabled=latest_mode_enabled,
                            consecutive_empty_scans=consecutive_empty_scans,
                            elapsed_seconds=time.monotonic() - last_hit_at,
                        ),
                        raise_on_false=False,
                        false_status="skipped",
                        iteration=iteration_index,
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        package=(flow.d.app_current() or {}).get("package"),
                        activity=(flow.d.app_current() or {}).get("activity"),
                        is_profile_page=_is_any_profile_page(flow.d),
                        is_note_detail_context=_is_note_detail_context(flow.d),
                    )
                if context_drift_result:
                    if target_search_mode:
                        continue
                    latest_mode_enabled = bool(context_drift_result.get("latest_mode_enabled")) or latest_mode_enabled
                    search_scrolls = 0
                    consecutive_empty_scans = 0
                    search_started_at = time.monotonic()
                    last_hit_at = time.monotonic()
                    continue

            search_activity_count += 1
            initial_results_not_current_query = False
            card = flow._find_next_target_card(search_scrolls)
            if not card and search_scrolls == 0 and consecutive_empty_scans == 0:
                settled_card: SearchResultCard | None = None

                def _probe_initial_target_card() -> bool:
                    nonlocal settled_card
                    settled_card = flow._find_next_target_card(search_scrolls)
                    return bool(settled_card)

                previous_visible_signature = str(
                    getattr(flow, "previous_search_results_signature", "") or ""
                ).strip()
                require_current_query_results = search_plan.mode in {"title_short", "title_long"}
                expected_initial_texts = (
                    [search_keyword, *source_titles]
                    if require_current_query_results
                    else []
                )
                visible_cards_after_settle = _wait_for_initial_search_cards_settled(
                    flow.d,
                    timeout=3.2 if previous_visible_signature else 1.1,
                    target_probe=_probe_initial_target_card,
                    previous_signature=previous_visible_signature,
                    require_new_signature=bool(previous_visible_signature),
                    expected_texts=expected_initial_texts,
                    # The submit step already verified the header. A title target not
                    # appearing on the first screen must be scanned, not resubmitted.
                    require_expected_match=False,
                )
                initial_results_not_current_query = False
                flow.previous_search_results_signature = ""
                flow.recorder.emit_action(
                    "search_initial_cards_settled",
                    iteration=iteration_index,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    visible_cards=visible_cards_after_settle,
                    target_probe_hit=bool(settled_card),
                    waited_for_fresh_results=bool(previous_visible_signature),
                    waited_for_current_query=require_current_query_results,
                    current_query_results_ready=not initial_results_not_current_query,
                )
                card = settled_card or flow._find_next_target_card(search_scrolls)
            if not card:
                should_probe_top_clipped = (
                    search_scrolls == 0
                    and search_plan.mode in {"title_short", "title_long"}
                    and bool(getattr(flow, "current_search_plan_source_spec_keys", ()) or ())
                )
                if initial_results_not_current_query or should_probe_top_clipped:
                    revealed_top_card = _reveal_top_clipped_target_card(
                        flow.d,
                        target_note_specs=getattr(flow, "target_note_specs", ()) or (),
                        source_spec_keys=getattr(flow, "current_search_plan_source_spec_keys", ()) or (),
                        search_keyword=flow.config.keyword,
                    )
                    if revealed_top_card:
                        flow.recorder.emit_action(
                            "search_top_clipped_target_revealed",
                            iteration=iteration_index,
                            search_keyword=search_keyword,
                            search_query_mode=search_plan.mode,
                            reason=(
                                "initial_results_not_current_query"
                                if initial_results_not_current_query
                                else "title_first_screen_no_card"
                            ),
                        )
                        card = flow._find_next_target_card(search_scrolls)
                    if card:
                        initial_results_not_current_query = False
                if card:
                    consecutive_empty_scans = 0
                    last_hit_at = time.monotonic()
                    continue
                consecutive_empty_scans += 1
                no_hit_elapsed = time.monotonic() - last_hit_at
                if target_search_mode:
                    visible_signature = _visible_search_cards_signature(flow.d)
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
                        exhausted_keys = getattr(flow, "exhausted_search_query_keys", set())
                        exhausted_keys.add(_search_plan_state_key(search_plan))
                        flow.exhausted_search_query_keys = exhausted_keys
                        flow.recorder.emit_action(
                            "search_query_exhausted",
                            iteration=iteration_index,
                            search_keyword=search_keyword,
                            search_query_mode=search_plan.mode,
                            reason="finite_scan_progress_exhausted",
                            no_hit_elapsed_seconds=round(no_hit_elapsed, 3),
                            search_scrolls=search_scrolls,
                            consecutive_no_progress_scans=consecutive_no_progress_scans,
                        )
                        break
                    search_scrolls += 1
                    flow.recorder.emit_action(
                        "search_results_pause_skipped",
                        reason="scroll_helper_already_paces",
                        index=search_scrolls,
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        iteration=iteration_index,
                    )
                    _random_result_scroll(flow, index=search_scrolls, search_keyword=search_keyword)
                    continue
                if (
                    latest_sort_enabled
                    and
                    search_plan.mode == "keyword"
                    and not latest_mode_enabled
                    and no_hit_elapsed >= latest_switch_no_hit_seconds
                    and search_scrolls >= latest_switch_min_scrolls
                ):
                    latest_result = flow._run_step(
                        f"iteration_{iteration_index}_switch_search_results_to_all_latest",
                        lambda: flow._switch_search_results_to_all_latest_step(search_keyword),
                        raise_on_false=False,
                        false_status="skipped",
                        iteration=iteration_index,
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        consecutive_empty_scans=consecutive_empty_scans,
                        no_hit_elapsed_seconds=round(no_hit_elapsed, 3),
                    )
                    latest_mode_enabled = bool(latest_result)
                    if latest_result:
                        search_scrolls = 0
                        consecutive_empty_scans = 0
                        last_hit_at = time.monotonic()
                        search_started_at = time.monotonic()
                        continue

                should_switch_to_next_query = (
                    no_hit_elapsed >= title_switch_no_hit_seconds
                    and (
                        (search_plan.mode == "keyword" and has_followup_search_plan)
                        or search_plan.mode in {"title_short", "title_long"}
                    )
                )
                if should_switch_to_next_query:
                    exhausted_keys = getattr(flow, "exhausted_search_query_keys", set())
                    exhausted_keys.add(_search_plan_state_key(search_plan))
                    flow.exhausted_search_query_keys = exhausted_keys
                    flow.recorder.emit_action(
                        "search_query_exhausted",
                        iteration=iteration_index,
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        no_hit_elapsed_seconds=round(no_hit_elapsed, 3),
                        search_scrolls=search_scrolls,
                        latest_mode_enabled=latest_mode_enabled,
                    )
                    break

                should_attempt_empty_recovery = (
                    not empty_recovery_attempted
                    and latest_mode_enabled
                    and search_scrolls >= max(0, search_max_scrolls)
                    and consecutive_empty_scans >= 3
                )
                if should_attempt_empty_recovery:
                    recovery_result = flow._run_step(
                        f"iteration_{iteration_index}_recover_empty_search_results",
                        lambda: flow._recover_empty_search_results_step(
                            search_keyword,
                            latest_mode_enabled=latest_mode_enabled,
                            consecutive_empty_scans=consecutive_empty_scans,
                            elapsed_seconds=no_hit_elapsed,
                        ),
                        raise_on_false=False,
                        false_status="skipped",
                        iteration=iteration_index,
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        consecutive_empty_scans=consecutive_empty_scans,
                        elapsed_seconds=round(no_hit_elapsed, 3),
                    )
                    empty_recovery_attempted = True
                    if recovery_result:
                        latest_mode_enabled = bool(recovery_result.get("latest_mode_enabled")) or latest_mode_enabled
                        search_scrolls = 0
                        consecutive_empty_scans = 0
                        last_hit_at = time.monotonic()
                        search_started_at = time.monotonic()
                        continue

                search_scrolls += 1
                flow.recorder.emit_action(
                    "search_results_pause_skipped",
                    reason="scroll_helper_already_paces",
                    index=search_scrolls,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    iteration=iteration_index,
                )
                _random_result_scroll(flow, index=search_scrolls, search_keyword=search_keyword)
                continue

            consecutive_empty_scans = 0
            if _should_stop():
                return _finish_for_stop()
            if deadline_timestamp and time.time() >= deadline_timestamp:
                break
            note_index = total_interactions + 1
            last_hit_at = time.monotonic()
            target_user = card.matched_target_user or card.author
            card_signature = _build_card_signature(card)

            open_result = flow._run_step(
                "open_search_result_note",
                lambda card=card, candidate_index=note_index - 1: flow._open_specific_target_card_step(card, candidate_index),
                raise_on_false=False,
                false_status="skipped",
                note_index=note_index,
                target_user=target_user,
                search_keyword=search_keyword,
                search_query_mode=search_plan.mode,
                search_card_author=card.author,
                search_card_title=card.title,
                card_signature=card_signature,
                iteration=iteration_index,
            )
            if not open_result:
                open_failure_counts = getattr(flow, "target_card_open_failure_counts", None)
                if not isinstance(open_failure_counts, dict):
                    open_failure_counts = {}
                    flow.target_card_open_failure_counts = open_failure_counts
                open_failure_key = str(card.matched_target_spec_key or card_signature or "").strip()
                open_failure_count = int(
                    open_failure_counts.get(open_failure_key, 0) or 0
                ) + 1
                if open_failure_key:
                    open_failure_counts[open_failure_key] = open_failure_count
                retryable_target_card = bool(
                    _is_high_confidence_target_card(card)
                    and card_signature not in flow.rejected_card_signatures
                    and open_failure_count < 2
                )
                if card_signature and not retryable_target_card:
                    flow.rejected_card_signatures.add(card_signature)
                flow.recorder.emit_action(
                    "target_card_open_failed",
                    note_index=note_index,
                    target_user=target_user,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    search_card_author=card.author,
                    search_card_title=card.title[:80],
                    card_signature=card_signature,
                    retryable_target_card=retryable_target_card,
                    open_failure_count=open_failure_count,
                    iteration=iteration_index,
                )
                if retryable_target_card:
                    consecutive_empty_scans = 0
                    last_hit_at = time.monotonic()
                continue

            open_failure_counts = getattr(flow, "target_card_open_failure_counts", None)
            if isinstance(open_failure_counts, dict):
                open_failure_counts.pop(
                    str(card.matched_target_spec_key or card_signature or "").strip(),
                    None,
                )
            total_interactions = note_index
            matched_required_note = bool(
                flow.current_target_user
                or flow.current_matched_title_keyword
                or getattr(flow, "current_matched_target_spec_key", "")
                or card.matched_target_user
                or card.matched_title_keyword
                or card.matched_target_spec_key
            )
            if matched_required_note:
                total_processed += 1
            follow_author_enabled = bool(
                allow_follow_author
                and getattr(flow.config, "follow_author", False)
                and not getattr(flow.config, "browse_only", False)
            )
            if follow_author_enabled and matched_required_note:
                _random_pause(
                    flow,
                    "follow_author_pause",
                    min_seconds=0.10,
                    max_seconds=0.30,
                    note_index=total_processed,
                    target_user=flow.current_target_user or target_user,
                    matched_title_keyword=flow.current_matched_title_keyword,
                    iteration=iteration_index,
                )
                flow._run_step(
                    "follow_author",
                    flow._follow_author_step,
                    raise_on_false=False,
                    false_status="warning",
                    note_index=total_processed,
                    target_user=flow.current_target_user or target_user,
                    matched_title_keyword=flow.current_matched_title_keyword,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    content_type=flow.current_content_type,
                    iteration=iteration_index,
                )
            elif follow_author_enabled:
                skip_reason = "未命中目标作者或标题关键词，跳过关注"
                flow.recorder.skip_step(
                    "follow_author",
                    skip_reason,
                    note_index=total_processed,
                    target_user=flow.current_target_user or target_user,
                    matched_title_keyword=flow.current_matched_title_keyword,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    content_type=flow.current_content_type,
                    iteration=iteration_index,
                )

            if deadline_timestamp and time.time() >= deadline_timestamp:
                flow.recorder.emit_action(
                    "deadline_reached_after_target_open_continue_actions",
                    note_index=total_processed,
                    target_user=flow.current_target_user or target_user,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    iteration=iteration_index,
                )
            browse_result = flow._run_step(
                "browse_note",
                lambda: _random_browse_note(
                    flow,
                    note_index=total_processed,
                    target_user=flow.current_target_user or target_user,
                    search_keyword=search_keyword,
                    min_dwell_seconds=min_dwell_seconds,
                    max_dwell_seconds=max_dwell_seconds,
                    min_swipes=max(0, min_note_swipes),
                    max_swipes=max(min_note_swipes, max_note_swipes),
                ),
                note_index=total_processed,
                target_user=flow.current_target_user or target_user,
                search_keyword=search_keyword,
                search_query_mode=search_plan.mode,
                browse_seconds=max_dwell_seconds,
                iteration=iteration_index,
            )
            last_browse_result = browse_result

            requested_image_swipes = max(0, int(getattr(flow.config, "image_swipes", 0) or 0))
            # 白名单笔记与目标笔记使用同一套已验证浏览规则：
            # 保留停留和纵向浏览，不另外叠加横向翻图。
            should_skip_flip_images = bool(
                matched_required_note
                or str(getattr(flow, "current_priority_blogger", "") or "").strip()
            )
            if requested_image_swipes > 0 and not should_skip_flip_images and not _is_non_note_content_type(flow.current_content_type):
                flow._run_step(
                    "flip_images",
                    flow._flip_images_step,
                    note_index=total_processed,
                    target_user=flow.current_target_user or target_user,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    requested_image_swipes=requested_image_swipes,
                    content_type=flow.current_content_type,
                    iteration=iteration_index,
                )

            interaction_target_key = _build_interaction_target_key(
                flow,
                target_user=target_user,
                card_signature=card_signature,
                iteration_index=iteration_index,
            )
            priority_blogger = str(getattr(flow, "current_priority_blogger", "") or "").strip()
            force_priority_actions = bool(priority_blogger)
            should_like, should_collect = _resolve_note_action_flags(
                like=like,
                collect=collect,
                priority_blogger=priority_blogger,
            )
            action_supported_content = not _is_non_note_content_type(flow.current_content_type)
            like_result: Dict[str, Any] | bool = {"action_state": "skipped"}
            collect_result: Dict[str, Any] | bool = {"action_state": "skipped"}

            if should_like and action_supported_content:
                if interaction_target_key in skip_like_targets:
                    like_result = {"action_state": "already_active", "reason": "redundant_confirmed"}
                    flow.recorder.emit_action(
                        "skip_redundant_like",
                        note_index=total_processed,
                        target_user=flow.current_target_user or target_user,
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        content_type=flow.current_content_type,
                        iteration=iteration_index,
                    )
                    if force_priority_actions:
                        flow.recorder.emit_priority_blogger_action(
                            "like",
                            source="search_results",
                            priority_blogger=priority_blogger,
                            action_state="skipped_redundant",
                            iteration=iteration_index,
                        )
                else:
                    _random_pause(
                        flow,
                        "like_pause",
                        min_seconds=0.08,
                        max_seconds=0.24,
                        note_index=total_processed,
                        target_user=flow.current_target_user or target_user,
                        iteration=iteration_index,
                    )
                    like_result = flow._run_step(
                        "like_note",
                        flow._like_note_step,
                        raise_on_false=False,
                        false_status="warning",
                        note_index=total_processed,
                        target_user=flow.current_target_user or target_user,
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        iteration=iteration_index,
                    )
                    if force_priority_actions:
                        flow.recorder.emit_priority_blogger_action(
                            "like",
                            source="search_results",
                            priority_blogger=priority_blogger,
                            action_state=(like_result or {}).get("action_state") if isinstance(like_result, dict) else "failed",
                            iteration=iteration_index,
                        )
                    if like_result and like_result.get("action_state") == "already_active":
                        redundant_like_counts[interaction_target_key] = redundant_like_counts.get(interaction_target_key, 0) + 1
                        if redundant_like_counts[interaction_target_key] >= 2:
                            skip_like_targets.add(interaction_target_key)
                    else:
                        redundant_like_counts.pop(interaction_target_key, None)

            if should_collect and action_supported_content:
                if interaction_target_key in skip_collect_targets:
                    collect_result = {"action_state": "already_active", "reason": "redundant_confirmed"}
                    flow.recorder.emit_action(
                        "skip_redundant_collect",
                        note_index=total_processed,
                        target_user=flow.current_target_user or target_user,
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        content_type=flow.current_content_type,
                        iteration=iteration_index,
                    )
                    if force_priority_actions:
                        flow.recorder.emit_priority_blogger_action(
                            "collect",
                            source="search_results",
                            priority_blogger=priority_blogger,
                            action_state="skipped_redundant",
                            iteration=iteration_index,
                        )
                else:
                    _random_pause(
                        flow,
                        "collect_pause",
                        min_seconds=0.10,
                        max_seconds=0.28,
                        note_index=total_processed,
                        target_user=flow.current_target_user or target_user,
                        iteration=iteration_index,
                    )
                    collect_result = flow._run_step(
                        "collect_note",
                        flow._collect_note_step,
                        raise_on_false=False,
                        false_status="warning",
                        note_index=total_processed,
                        target_user=flow.current_target_user or target_user,
                        search_keyword=search_keyword,
                        search_query_mode=search_plan.mode,
                        iteration=iteration_index,
                    )
                    if force_priority_actions:
                        flow.recorder.emit_priority_blogger_action(
                            "collect",
                            source="search_results",
                            priority_blogger=priority_blogger,
                            action_state=(collect_result or {}).get("action_state") if isinstance(collect_result, dict) else "failed",
                            iteration=iteration_index,
                        )
                    if collect_result and collect_result.get("action_state") == "already_active":
                        redundant_collect_counts[interaction_target_key] = redundant_collect_counts.get(interaction_target_key, 0) + 1
                        if redundant_collect_counts[interaction_target_key] >= 2:
                            skip_collect_targets.add(interaction_target_key)
                    else:
                        redundant_collect_counts.pop(interaction_target_key, None)

            if should_like and _is_non_note_content_type(flow.current_content_type):
                skip_action = "skip_video_like" if str(flow.current_content_type or "").lower() == "video" else "skip_live_like"
                flow.recorder.emit_action(
                    skip_action,
                    note_index=total_processed,
                    target_user=flow.current_target_user or target_user,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    content_type=flow.current_content_type,
                    iteration=iteration_index,
                )

            if should_collect and _is_non_note_content_type(flow.current_content_type):
                skip_action = "skip_video_collect" if str(flow.current_content_type or "").lower() == "video" else "skip_live_collect"
                flow.recorder.emit_action(
                    skip_action,
                    note_index=total_processed,
                    target_user=flow.current_target_user or target_user,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    content_type=flow.current_content_type,
                    iteration=iteration_index,
                )

            comment_text = (
                flow._pick_next_comment_text()
                if allow_comment and (not force_priority_actions or matched_required_note)
                else None
            )
            flow.current_comment_text = comment_text or ""
            if flow.current_comment_text and not _is_non_note_content_type(flow.current_content_type):
                _random_pause(
                    flow,
                    "comment_pause",
                    min_seconds=0.10,
                    max_seconds=0.30,
                    note_index=total_processed,
                    target_user=flow.current_target_user or target_user,
                    iteration=iteration_index,
                )
                comment_result = flow._run_step(
                    "comment_note",
                    flow._comment_note_step,
                    raise_on_false=False,
                    false_status="warning",
                    note_index=total_processed,
                    target_user=flow.current_target_user or target_user,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    comment=flow.current_comment_text,
                    comment_length=len(flow.current_comment_text),
                    iteration=iteration_index,
                )
            elif flow.current_comment_text and _is_non_note_content_type(flow.current_content_type):
                skip_action = "skip_video_comment" if str(flow.current_content_type or "").lower() == "video" else "skip_live_comment"
                flow.recorder.emit_action(
                    skip_action,
                    note_index=total_processed,
                    target_user=flow.current_target_user or target_user,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    content_type=flow.current_content_type,
                    iteration=iteration_index,
                )

            _random_pause(
                flow,
                "exit_note_pause",
                min_seconds=0.08,
                max_seconds=0.22,
                note_index=total_processed,
                target_user=flow.current_target_user or target_user,
                iteration=iteration_index,
            )
            flow._run_step(
                "return_to_search_results",
                flow._return_to_search_results_step,
                note_index=total_processed,
                target_user=flow.current_target_user or target_user,
                search_keyword=search_keyword,
                search_query_mode=search_plan.mode,
                iteration=iteration_index,
            )

            required_actions_confirmed = _required_note_actions_confirmed(
                should_like=should_like,
                should_collect=should_collect,
                action_supported_content=action_supported_content,
                like_result=like_result,
                collect_result=collect_result,
            )
            completed_after_note = False
            signature = flow.current_card_signature or card_signature or ""
            if not required_actions_confirmed:
                if matched_required_note:
                    total_processed = max(0, total_processed - 1)
                partial_spec_key = str(
                    getattr(flow, "current_matched_target_spec_key", "") or ""
                ).strip()
                if partial_spec_key:
                    flow.partial_action_failed_target_spec_keys.add(partial_spec_key)
                if signature:
                    flow.rejected_card_signatures.add(signature)
                flow.recorder.emit_action(
                    (
                        "target_note_partial_action_failed"
                        if matched_required_note
                        else "priority_blogger_note_partial_action_failed"
                    ),
                    completion_status="partial_action_failed",
                    note_index=note_index,
                    target_user=flow.current_target_user or target_user,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    detail_author=flow.current_detail_author,
                    content_type=flow.current_content_type,
                    matched_title_keyword=flow.current_matched_title_keyword,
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
                    iteration=iteration_index,
                )
            else:
                if signature:
                    flow.processed_card_signatures.add(signature)
                if priority_blogger and signature:
                    flow.priority_blogger_processed_card_signatures.add(signature)
                if flow.current_target_user:
                    flow.target_processed_counts[flow.current_target_user] = (
                        flow.target_processed_counts.get(flow.current_target_user, 0) + 1
                    )
                if flow.current_matched_title_keyword:
                    flow.target_title_processed_counts[flow.current_matched_title_keyword] = (
                        flow.target_title_processed_counts.get(flow.current_matched_title_keyword, 0) + 1
                    )
                current_spec_key = str(
                    getattr(flow, "current_matched_target_spec_key", "") or ""
                ).strip()
                if current_spec_key:
                    flow.target_spec_processed_counts[current_spec_key] = (
                        flow.target_spec_processed_counts.get(current_spec_key, 0) + 1
                    )
                    flow.runtime_failed_target_spec_keys.discard(current_spec_key)
                    flow.partial_action_failed_target_spec_keys.discard(current_spec_key)
                flow.runtime_failed_target_titles.difference_update(
                    {flow.current_matched_title_keyword, *source_titles}
                )
                completed_after_note = flow._all_search_expansion_targets_completed()
                flow.recorder.emit_action(
                    _processed_note_event_name(
                        matched_required_note=matched_required_note,
                    ),
                    completion_status="completed",
                    note_index=note_index,
                    target_processed_count=total_processed,
                    target_user=flow.current_target_user or target_user,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    detail_author=flow.current_detail_author,
                    content_type=flow.current_content_type,
                    matched_title_keyword=flow.current_matched_title_keyword,
                    matched_target_spec_key=current_spec_key,
                    priority_blogger=priority_blogger,
                    completed_all_targets=completed_after_note,
                    iteration=iteration_index,
                )
            if _should_stop():
                return _finish_for_stop()
            last_hit_at = time.monotonic()
            search_started_at = last_hit_at
            if not required_actions_confirmed:
                break
            if completed_after_note:
                flow.recorder.emit_action(
                    "all_targets_completed_after_note",
                    note_index=total_processed,
                    target_user=flow.current_target_user or target_user,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    iteration=iteration_index,
                    returned_to_search_results=True,
                    processed_target_counts=flow.target_processed_counts,
                    processed_target_title_counts=flow.target_title_processed_counts,
                    processed_target_spec_counts=getattr(flow, "target_spec_processed_counts", {}),
                )
                return _completed_iteration_result()
            if (
                _search_plan_matches_processed_target(
                    search_plan,
                    matched_title_keyword=flow.current_matched_title_keyword,
                    matched_target_spec_key=getattr(flow, "current_matched_target_spec_key", ""),
                )
            ):
                flow.recorder.emit_action(
                    "advance_to_next_search_query_after_title_hit",
                    note_index=total_processed,
                    target_user=flow.current_target_user or target_user,
                    search_keyword=search_keyword,
                    search_query_mode=search_plan.mode,
                    matched_title_keyword=flow.current_matched_title_keyword,
                    iteration=iteration_index,
                )
                break
            has_explicit_targets = bool(
                flow.config.target_note_title_keywords
                or getattr(flow, "target_note_specs", None)
            )
            if (not target_users) and (not has_explicit_targets) and total_processed >= max(1, int(target_notes_per_user or 1)):
                break
            if deadline_timestamp and time.time() >= deadline_timestamp:
                break

    if total_processed > 0:
        return _completed_iteration_result(
            deadline_reached=bool(deadline_timestamp and time.time() >= deadline_timestamp),
        )

    if deadline_timestamp and time.time() >= deadline_timestamp:
        return _completed_iteration_result(deadline_reached=True)

    if getattr(flow, "partial_action_failed_target_spec_keys", set()):
        return _completed_iteration_result()

    if (
        flow.config.browse_only
        and not target_users
        and not flow.config.target_note_title_keywords
        and search_activity_count > 0
    ):
        return {
            "processed_notes": max(1, search_activity_count),
            "processed_target_counts": flow.target_processed_counts,
            "processed_target_title_counts": flow.target_title_processed_counts,
            "comments_sent_count": flow.comments_sent_count,
            "completed_all_targets": True,
            "remaining_target_users": [],
            "remaining_target_title_keywords": [],
            "target_users": target_users,
            "browse_result": last_browse_result or {},
            "deadline_reached": bool(deadline_timestamp and time.time() >= deadline_timestamp),
            "browse_only_search_scan": True,
        }

    if target_users:
        raise RuntimeError("未在搜索结果笔记流中命中目标作者笔记")
    if flow.config.target_note_title_keywords:
        raise RuntimeError("未在搜索结果笔记流中命中符合标题关键词的笔记")
    raise RuntimeError("未在搜索结果笔记流中命中可互动笔记")


def write_json(path: Path, payload: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    args = parse_args()
    avatar_path = Path(args.avatar).expanduser().resolve() if str(args.avatar or "").strip() else None
    if not args.skip_avatar and avatar_path is None:
        raise SystemExit("未跳过头像修改时必须提供 --avatar")
    if avatar_path is not None and not avatar_path.exists():
        raise SystemExit(f"头像文件不存在: {avatar_path}")

    started_at = time.time()
    run_id = f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_post_register_single"
    run_dir = RUN_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    summary_path = run_dir / "summary.json"

    try:
        before_profile = collect_profile_with_retry(args.cloud_ip, args.adb_port, attempts=3, delay_seconds=3.0)
    except Exception as exc:  # noqa: BLE001
        log(f"⚠ 初始资料采集失败，使用兜底云机名继续: {exc}")
        before_profile = {
            "nickname": "",
            "xhs_user_id": "",
            "_collect_warning": str(exc),
        }
    effective_cloud_name = args.cloud_name or before_profile.get("xhs_user_id") or f"{args.cloud_ip}:{args.adb_port}"

    log("=== 注册后单号测试开始 ===")
    log(f"设备: {args.cloud_ip}:{args.adb_port}")
    log(f"昵称目标: {args.nickname}")
    log(f"头像路径: {avatar_path if avatar_path is not None else '已跳过'}")
    log(f"关键词: {args.keyword}")
    log(f"目标作者: {args.target_user}")
    log(f"总时长: {args.duration_minutes} 分钟")

    if args.skip_avatar and args.skip_nickname:
        log("✓ 已按配置跳过头像/昵称修改，直接进入养号")
        after_profile = before_profile
    else:
        profile_result = update_profile_run(
            cloud_ip=args.cloud_ip,
            adb_port=str(args.adb_port),
            nickname=args.nickname,
            avatar_path=avatar_path or Path(""),
            remote_album_dir="/sdcard/DCIM/Camera",
            skip_avatar=args.skip_avatar,
            skip_nickname=args.skip_nickname,
        )
        if not bool(profile_result.get("success")):
            raise RuntimeError(str(profile_result.get("error") or "资料更新失败"))

        time.sleep(5)
        try:
            after_profile = collect_profile_with_retry(args.cloud_ip, args.adb_port, attempts=6, delay_seconds=8.0)
        except Exception as exc:  # noqa: BLE001
            log(f"⚠ 注册后资料二次采集失败，继续进入养号: {exc}")
            after_profile = {
                **before_profile,
                "nickname": before_profile.get("nickname") or args.nickname,
                "xhs_user_id": before_profile.get("xhs_user_id") or effective_cloud_name,
                "_collect_warning": str(exc),
            }
    target_users = parse_target_users(args.target_user, args.target_users)
    if not target_users:
        raise SystemExit("至少需要一个目标作者")
    own_identities = build_own_identities(after_profile or before_profile)
    target_users = [user for user in target_users if user not in own_identities]
    if not target_users:
        raise SystemExit("目标作者与当前账号重复，已全部过滤，请重新配置养号目标")

    flow = build_interaction_flow(
        cloud_ip=args.cloud_ip,
        adb_port=args.adb_port,
        cloud_name=effective_cloud_name,
        keyword=args.keyword,
        target_users=target_users,
        target_note_title_keywords=None,
        target_notes_per_user=args.target_notes_per_user,
        search_max_scrolls=args.search_max_scrolls,
        search_scroll_speed_factor=getattr(args, "search_scroll_speed_factor", 1.0),
        min_dwell_seconds=args.min_dwell_seconds,
        max_dwell_seconds=args.max_dwell_seconds,
        min_note_swipes=args.min_note_swipes,
        max_note_swipes=args.max_note_swipes,
        like=args.like,
        collect=args.collect,
        run_dir=run_dir,
        follow_author=args.follow_author,
        own_identities=own_identities,
        fast_action_confirm=getattr(args, "fast_action_confirm", True),
    )
    prepare_interaction_session(flow)

    deadline = time.time() + (args.duration_minutes * 60.0)
    iterations: List[Dict[str, Any]] = []
    consecutive_failures = 0
    iteration_index = 0

    while time.time() < deadline and iteration_index < args.max_iterations:
        iteration_index += 1
        iter_started = time.time()
        log(f"=== 第 {iteration_index} 轮养号开始 ===")
        try:
            if iteration_index > 1:
                ensure_search_results_ready(flow, iteration_index)
            result = run_probe_style_iteration(
                flow,
                iteration_index=iteration_index,
                target_notes_per_user=args.target_notes_per_user,
                search_max_scrolls=args.search_max_scrolls,
                min_dwell_seconds=args.min_dwell_seconds,
                max_dwell_seconds=args.max_dwell_seconds,
                min_note_swipes=args.min_note_swipes,
                max_note_swipes=args.max_note_swipes,
                like=args.like,
                collect=args.collect,
                allow_follow_author=args.follow_author,
            )
            has_requirements = bool(target_users or flow.config.target_note_title_keywords)
            iteration_completed_all_targets = bool(result.get("completed_all_targets")) if has_requirements else bool(result.get("processed_notes", 0))
            iteration_remaining_target_users = list(result.get("remaining_target_users") or [])
            iteration_remaining_target_titles = list(result.get("remaining_target_title_keywords") or [])
            success = iteration_completed_all_targets
            consecutive_failures = 0
            iterations.append(
                {
                    "iteration": iteration_index,
                    "started_at": datetime.fromtimestamp(iter_started).astimezone().isoformat(timespec="seconds"),
                    "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "duration_seconds": round(time.time() - iter_started, 3),
                    "success": success,
                    "processed_target_counts": result.get("processed_target_counts"),
                    "processed_target_title_counts": result.get("processed_target_title_counts"),
                    "completed_all_targets": result.get("completed_all_targets"),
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
                        if (has_requirements and not success and (iteration_remaining_target_users or iteration_remaining_target_titles))
                        else {}
                    ),
                }
            )
            if args.max_consecutive_failures > 0 and consecutive_failures >= args.max_consecutive_failures:
                log(f"连续失败达到 {consecutive_failures} 次，提前结束")
                break
        except Exception as exc:  # noqa: BLE001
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
                    "started_at": datetime.fromtimestamp(iter_started).astimezone().isoformat(timespec="seconds"),
                    "finished_at": datetime.now().astimezone().isoformat(timespec="seconds"),
                    "duration_seconds": round(time.time() - iter_started, 3),
                    "success": False,
                    "error": str(exc),
                    "recovery_mode": recovery_mode,
                    "recovery_error": recovery_error,
                }
            )
            if args.max_consecutive_failures > 0 and consecutive_failures >= args.max_consecutive_failures:
                log(f"连续异常达到 {consecutive_failures} 次，提前结束")
                break

        if time.time() < deadline:
            time.sleep(max(1.0, float(args.iteration_gap_seconds)))

    try:
        final_profile = collect_profile_with_retry(args.cloud_ip, args.adb_port, attempts=3, delay_seconds=5.0)
    except Exception as exc:  # noqa: BLE001
        log(f"⚠ 最终资料采集失败，保留前一次资料作为结果: {exc}")
        final_profile = {
            **(after_profile or before_profile or {}),
            "_collect_warning": str(exc),
        }
    successful_iterations = sum(1 for item in iterations if item.get("success"))
    has_requirements = bool(target_users or flow.config.target_note_title_keywords)
    completed_all_targets = flow._all_search_expansion_targets_completed() if has_requirements else successful_iterations > 0
    remaining_target_users = flow._remaining_target_users() if target_users else []
    remaining_target_titles = flow._remaining_target_titles()
    interaction_summary = flow.recorder.finish_run(
        success=completed_all_targets,
        error=(
            None
            if completed_all_targets
            else (
                "；".join(
                    part
                    for part in [
                        (
                            f"仍有未完成目标用户: {', '.join(remaining_target_users)}"
                            if remaining_target_users
                            else ""
                        ),
                        (
                            f"仍有未完成标题关键词: {', '.join(remaining_target_titles)}"
                            if remaining_target_titles
                            else ""
                        ),
                    ]
                    if part
                )
                or "未完成任何一轮养号互动"
            )
        ),
        extra={
            "adb_device": flow.config.adb_device,
            "cloud_name": flow.config.cloud_name,
            "keyword": flow.config.keyword,
            "processed_target_counts": flow.target_processed_counts,
            "processed_target_title_counts": flow.target_title_processed_counts,
            "completed_all_targets": completed_all_targets,
            "remaining_target_users": remaining_target_users,
            "remaining_target_title_keywords": remaining_target_titles,
            "comments_sent_count": flow.comments_sent_count,
            "iteration_count": len(iterations),
            "successful_iterations": successful_iterations,
        },
    )
    payload = {
        "run_id": run_id,
        "run_dir": str(run_dir),
        "device": {
            "cloud_ip": args.cloud_ip,
            "adb_port": args.adb_port,
            "cloud_name": effective_cloud_name,
        },
        "profile_update": {
            "nickname_target": args.nickname,
            "avatar_path": str(avatar_path) if avatar_path is not None else "",
            "before": before_profile,
            "after": after_profile,
            "final": final_profile,
        },
        "nurture": {
            "duration_minutes": args.duration_minutes,
            "keyword": args.keyword,
            "target_user": target_users[0] if len(target_users) == 1 else "",
            "target_users": target_users,
            "target_notes_per_user": args.target_notes_per_user,
            "completed_all_targets": completed_all_targets,
            "remaining_target_users": remaining_target_users,
            "remaining_target_title_keywords": remaining_target_titles,
            "iterations_total": len(iterations),
            "iterations_success": successful_iterations,
            "iterations_failed": len(iterations) - successful_iterations,
            "iterations": iterations,
            "interaction_log_file": interaction_summary.get("log_file_path"),
            "interaction_summary_file": interaction_summary.get("summary_file_path"),
            "processed_target_counts": flow.target_processed_counts,
            "processed_target_title_counts": flow.target_title_processed_counts,
        },
        "started_at": datetime.fromtimestamp(started_at).astimezone().isoformat(timespec="seconds"),
        "finished_at": now_iso(),
        "duration_seconds": round(time.time() - started_at, 3),
    }
    write_json(summary_path, payload)
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
