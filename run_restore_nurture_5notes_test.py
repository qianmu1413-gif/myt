#!/usr/bin/env python3
from __future__ import annotations

import json
import subprocess
import sys
import time
import traceback
import argparse
import asyncio
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Sequence
from urllib.parse import urlparse

from xhs_nurture_flow import (
    build_interaction_flow,
    build_own_identities,
    collect_profile_with_retry,
    prepare_interaction_session,
    restore_interaction_flow_task_state,
    run_probe_style_iteration,
)
from xiaohongshu_interact_note import _normalize_identity_text


PROJECT_ROOT = Path(__file__).resolve().parent
BACKEND_DIR = PROJECT_ROOT / "backend"
RUN_HISTORY_ROOT = PROJECT_ROOT / "run-logs" / "restore-nurture-test"
DEFAULT_SEARCH_KEYWORD = "建发璟园"
DEFAULT_CLOUD_IP = "192.168.2.125"
DEFAULT_ADB_PORT = 30100
DEFAULT_API_PORT = 30101
DEFAULT_CLOUD_NAME = "slot2"
DEFAULT_MIN_PROXY_DOWNLOAD_KBPS = 100.0
DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS = 15.0
DEFAULT_PROXY_TARGET_REGION = ""
DEFAULT_PROXY_TARGET_CITY = ""
DEFAULT_INTERACTION_TIME_BUDGET_SECONDS = 0.0
DEFAULT_PROXY_SPEEDTEST_PROBES = (
    "https://www.xiaohongshu.com/",
    "https://www.163.com/",
)
DEFAULT_RESTORE_LOCKED_PROXY_SPEED_GATE = "reachable"
DEFAULT_REAL_ESTATE_COMMENT_POOL = [
    "什么价格",
    "现在单价多少",
    "问价",
    "有没有户型图",
    "总价多少",
    "这个还有房源吗",
    "位置具体在哪里",
    "首付大概多少",
    "带装修吗",
    "什么时候交付",
]
REAL_ESTATE_COMMENT_VARIANTS = [
    "价格现在怎么说",
    "这套大概总价多少",
    "总价区间多少",
    "单价大概多少",
    "目前还有房吗",
    "还有哪些面积段",
    "面积段怎么分",
    "户型图能看下吗",
    "有样板间开放吗",
    "首付大概要多少",
    "车位怎么配的",
    "车位需要另买吗",
    "物业费怎么收",
    "交付时间什么时候",
    "装修标准怎么样",
    "是精装交付吗",
    "得房率具体多少",
    "会所现在开放了吗",
    "现在优惠大吗",
    "房源还多吗",
    "预算多少能看",
]
CITY_CENTER_REAL_ESTATE_TOKENS = ("市府", "姑苏", "环线", "主城", "姑苏芯")
UNNATURAL_COMMENT_TOKENS = (
    "咋",
    "啥",
    "什么设计",
    "怎么设计",
    "如何设计",
    "怎样设计",
)
FORBIDDEN_COMMENT_PATTERNS = (
    "滨水具体是哪边",
    "滨水具体",
    "主城具体哪个板块",
    "主城具体",
    "离市区远吗",
    "离市区",
)
CITY_CENTER_LOCATION_COMMENT_PATTERNS = (
    "位置具体在哪",
    "位置具体在哪里",
    "具体在哪个位置",
    "这个项目在哪",
    "项目在哪",
    "地址在哪",
    "具体哪个板块",
    "可以发下位置吗",
)
AREA_NUMBER_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:多)?\s*(?:㎡|平方米|平米|平(?!层|台|均|方))")


TARGET_NOTE_SPECS = [
    {
        "keyword": "建发璟园",
        "target_users": ["苏州豪宅"],
        "note_title_keywords": [
            "这应该是苏州在售独栋的天花板了",
            "看完想住",
        ],
    },
    {
        "keyword": "建发璟园",
        "target_users": ["苏州别墅专业户"],
        "note_title_keywords": [
            "今晚做梦素材",
            "姑苏1000多平独栋",
            "独栋别墅",
        ],
    },
    {
        "keyword": "建发璟园",
        "target_users": ["小叶带你看好房"],
        "note_title_keywords": [
            "姑苏1000多平的独栋豪宅",
            "很难想",
            "苏州老钱的生活",
        ],
    },
    {
        "keyword": "建发璟园",
        "target_users": ["苏州顶顶豪宅"],
        "note_title_keywords": [
            "姑苏惊现1000平独栋",
            "双会所",
        ],
    },
    {
        "keyword": "建发璟园",
        "target_users": ["苏州买房找老吴"],
        "note_title_keywords": [
            "45岁全款拿下姑苏1000平独栋",
        ],
    },
    {
        "keyword": "建发璟园",
        "target_users": ["苏州璟园｜蒋宜环"],
        "note_title_keywords": [
            "姑苏·市府旁｜得房率高达105%墅质洋房",
        ],
        "source_url": "https://www.xiaohongshu.com/discovery/item/6a07ef810000000008030524?source=webshare&xhsshare=pc_web&xsec_token=AB2crHC0zDQ5PfVpEH4XA5AJq0Xt_PkQh1l0Xn42-QMWM=&xsec_source=pc_share",
        "source_note_id": "6a07ef810000000008030524",
    },
    {
        "keyword": "建发璟园",
        "target_users": ["苏州璟园｜张志国"],
        "note_title_keywords": [
            "姑苏环线内，谁在定义洋房的天花板？",
        ],
        "source_url": "https://www.xiaohongshu.com/discovery/item/6a07e5850000000035024b9a?source=webshare&xhsshare=pc_web&xsec_token=AB2crHC0zDQ5PfVpEH4XA5ADcm-XD6YX5wUBdRc-13kMA=&xsec_source=pc_share",
        "source_note_id": "6a07e5850000000035024b9a",
    },
    {
        "keyword": "建发璟园",
        "target_users": ["苏州璟园｜吴月妍"],
        "note_title_keywords": [
            "姑苏芯‼️建发璟园，市府旁双会所滨水叠墅",
        ],
        "source_url": "https://www.xiaohongshu.com/discovery/item/6a07ef160000000008001337?source=webshare&xhsshare=pc_web&xsec_token=AB2crHC0zDQ5PfVpEH4XA5AL-LreEeSAAIyid41Yc4iTY=&xsec_source=pc_share",
        "source_note_id": "6a07ef160000000008001337",
    },
    {
        "keyword": "建发璟园",
        "target_users": ["苏州璟园｜宁檬檬"],
        "note_title_keywords": [
            "璟园|主城低密+宋韵园林，改善的双重顶配",
        ],
        "source_url": "https://www.xiaohongshu.com/discovery/item/6a07f0970000000035032996?source=webshare&xhsshare=pc_web&xsec_token=AB2crHC0zDQ5PfVpEH4XA5AMmo_-LN1C4gAsRXmAKVF5g=&xsec_source=pc_share",
        "source_note_id": "6a07f0970000000035032996",
    },
]


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def write_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def _safe_int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _clean_text(value: Any) -> str:
    return str(value or "").strip()


def _mask_proxy_addr(value: Any) -> str:
    text = _clean_text(value)
    if not text:
        return ""
    parsed_text = text if "://" in text else f"socks5://{text}"
    try:
        parsed = urlparse(parsed_text)
    except Exception:
        return text
    if not parsed.username or parsed.password is None:
        return text
    masked_netloc = f"{parsed.username}:***@{parsed.hostname or ''}"
    if parsed.port:
        masked_netloc = f"{masked_netloc}:{parsed.port}"
    return parsed._replace(netloc=masked_netloc).geturl()


def _safe_proxy_candidate(candidate: dict[str, Any] | None) -> dict[str, Any]:
    candidate = dict(candidate or {})
    safe = {key: value for key, value in candidate.items() if key != "password"}
    if safe.get("raw_addr"):
        safe["raw_addr"] = _mask_proxy_addr(safe.get("raw_addr"))
    return safe


def _dedupe_text(items: Any) -> list[str]:
    if items is None:
        iterable = []
    elif isinstance(items, str):
        iterable = [items]
    else:
        try:
            iterable = iter(items)
        except TypeError:
            iterable = [items]

    result: list[str] = []
    seen: set[str] = set()
    for item in iterable:
        text = _clean_text(item)
        if not text or text in seen:
            continue
        seen.add(text)
        result.append(text)
    return result


def _normalize_spec(raw_spec: dict[str, Any], default_keyword: str) -> dict[str, Any] | None:
    keyword = _clean_text(raw_spec.get("keyword")) or default_keyword
    users = _dedupe_text(raw_spec.get("target_users") or raw_spec.get("users") or [])
    titles = _dedupe_text(raw_spec.get("note_title_keywords") or raw_spec.get("titles") or [])
    if not keyword or (not users and not titles):
        return None
    normalized: dict[str, Any] = {
        "keyword": keyword,
        "target_users": users,
        "note_title_keywords": titles,
    }
    source_url = _clean_text(raw_spec.get("source_url") or raw_spec.get("url"))
    source_note_id = _clean_text(raw_spec.get("source_note_id") or raw_spec.get("note_id"))
    body_text = _clean_text(raw_spec.get("body_text") or raw_spec.get("content") or raw_spec.get("desc"))
    if source_url:
        normalized["source_url"] = source_url
    if source_note_id:
        normalized["source_note_id"] = source_note_id
    if body_text:
        normalized["body_text"] = body_text
    comment_pool = _dedupe_text(
        raw_spec.get("comment_pool")
        or raw_spec.get("comments")
        or raw_spec.get("comment_candidates")
        or []
    )
    if comment_pool:
        normalized["comment_pool"] = comment_pool
    return normalized


def _derive_title_from_body_text(body_text: Any, *, limit: int = 80) -> str:
    for line in str(body_text or "").splitlines():
        title = re.sub(r"\s+", " ", line).strip()
        if title:
            return title[:limit]
    return ""


def normalize_target_note_specs(raw_specs: Sequence[dict[str, Any]], default_keyword: str) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    seen: set[tuple[str, tuple[str, ...], tuple[str, ...], str]] = set()
    for raw in raw_specs:
        if not isinstance(raw, dict):
            continue
        spec = _normalize_spec(raw, default_keyword)
        if not spec:
            continue
        key = (
            spec["keyword"],
            tuple(spec["target_users"]),
            tuple(spec["note_title_keywords"]),
            _clean_text(spec.get("source_note_id") or spec.get("source_url")),
        )
        if key in seen:
            continue
        seen.add(key)
        specs.append(spec)
    return specs


def extract_spec_authors(specs: Sequence[dict[str, Any]]) -> list[str]:
    return _dedupe_text(
        user
        for spec in specs
        for user in (spec.get("target_users") or [])
    )


def extract_spec_titles(specs: Sequence[dict[str, Any]]) -> list[str]:
    return _dedupe_text(
        title
        for spec in specs
        for title in (spec.get("note_title_keywords") or [])
    )


def _spec_primary_text(spec: dict[str, Any]) -> str:
    pieces = [
        _clean_text(spec.get("keyword")),
        *[_clean_text(item) for item in (spec.get("target_users") or [])],
        *[_clean_text(item) for item in (spec.get("note_title_keywords") or [])],
        _clean_text(spec.get("body_text"))[:600],
    ]
    return " ".join(item for item in pieces if item)


def _detect_comment_industry(spec: dict[str, Any]) -> str:
    text = _spec_primary_text(spec)
    if any(token in text for token in ["买房", "房", "豪宅", "别墅", "独栋", "叠墅", "洋房", "户型", "得房率", "会所", "交付", "建发", "璟园"]):
        return "real_estate"
    if any(token in text for token in ["装修", "软装", "收纳", "家装", "客厅", "厨房", "卫生间", "全屋", "设计"]):
        return "home_improvement"
    if any(token in text for token in ["酒店", "旅行", "旅游", "攻略", "景点", "民宿", "露营", "周末", "亲子游"]):
        return "travel"
    if any(token in text for token in ["美食", "餐厅", "咖啡", "火锅", "烧烤", "甜品", "探店", "好吃"]):
        return "food"
    if any(token in text for token in ["学校", "课程", "培训", "考研", "留学", "英语", "学习", "考试"]):
        return "education"
    if any(token in text for token in ["护肤", "穿搭", "美甲", "口红", "香水", "发型", "妆", "变美"]):
        return "beauty_fashion"
    return "general"


def _is_city_center_real_estate_spec(spec: dict[str, Any]) -> bool:
    return any(token in _spec_primary_text(spec) for token in CITY_CENTER_REAL_ESTATE_TOKENS)


def _contains_forbidden_comment_pattern(text: str) -> bool:
    if any(pattern in text for pattern in FORBIDDEN_COMMENT_PATTERNS):
        return True
    if any(token in text for token in UNNATURAL_COMMENT_TOKENS):
        return True
    if any(token in text for token in ("园林", "宋韵")) and any(
        token in text for token in ("怎么", "如何", "怎样", "设计")
    ):
        return True
    return False


def _contains_city_center_location_comment(text: str) -> bool:
    return any(pattern in text for pattern in CITY_CENTER_LOCATION_COMMENT_PATTERNS)


def _normalize_area_number(value: Any) -> str:
    text = str(value or "").strip()
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return text


def _extract_area_numbers(text: Any) -> set[str]:
    return {
        normalized
        for normalized in (
            _normalize_area_number(match.group(1))
            for match in AREA_NUMBER_RE.finditer(str(text or ""))
        )
        if normalized
    }


def _comment_matches_note_content(spec: dict[str, Any], comment: Any) -> bool:
    comment_areas = _extract_area_numbers(comment)
    if not comment_areas:
        return True
    source_text = "\n".join(
        str(spec.get(key) or "")
        for key in ("title", "display_label", "body_text", "content", "desc")
    )
    source_text = "\n".join([source_text, *[str(item or "") for item in (spec.get("note_title_keywords") or [])]])
    source_areas = _extract_area_numbers(source_text)
    return comment_areas.issubset(source_areas)


def _fallback_comments_for_spec(spec: dict[str, Any], limit: int = 4) -> list[str]:
    text = _spec_primary_text(spec)
    industry = _detect_comment_industry(spec)
    if industry == "real_estate":
        comments: list[str] = []
        if any(token in text for token in ["独栋", "别墅", "叠墅"]):
            comments.extend(["这套总价多少", "别墅多大面积", "院子有多大", "有户型图吗"])
        if "洋房" in text:
            comments.extend(["现在单价多少", "洋房多大面积", "得房率怎么算", "有没有户型图"])
        elif "得房率" in text:
            comments.extend(["现在单价多少", "得房率怎么算", "有没有户型图", "这套大概总价多少"])
        if any(token in text for token in ["大平层", "平层", "横厅", "四房", "套房", "户型", "面积段", "180㎡", "143㎡", "125㎡"]):
            comments.extend(["现在单价多少", "有哪些面积段", "有户型图吗", "首付大概多少"])
        if any(token in text for token in ["市府", "姑苏", "环线", "主城"]):
            comments.extend(["周边配套怎么样", "现在还有房源吗", "首付大概多少", "带装修交付吗"])
        comments.extend(REAL_ESTATE_COMMENT_VARIANTS)
        comments.extend(DEFAULT_REAL_ESTATE_COMMENT_POOL)
    elif industry == "home_improvement":
        comments = ["预算大概多少", "这个尺寸多少", "有清单吗", "材料哪里买", "适合小户型吗"]
    elif industry == "travel":
        comments = ["人均大概多少", "需要预约吗", "交通方便吗", "适合带娃吗", "周末人多吗"]
    elif industry == "food":
        comments = ["人均大概多少", "需要排队吗", "具体地址在哪", "有什么推荐菜", "周末要预约吗"]
    elif industry == "education":
        comments = ["适合新手吗", "费用大概多少", "怎么报名", "有试听吗", "周期多久"]
    elif industry == "beauty_fashion":
        comments = ["哪里买的", "适合什么肤质", "哪里入手", "显白吗", "日常好搭吗"]
    else:
        comments = ["具体怎么了解", "大概多少钱", "有详细介绍吗", "可以发下位置吗", "这个怎么预约"]
    if industry == "real_estate" and _is_city_center_real_estate_spec(spec):
        comments = [
            comment
            for comment in comments
            if not _contains_forbidden_comment_pattern(comment)
            and not _contains_city_center_location_comment(comment)
        ]
    return _dedupe_text(comments)[:max(1, int(limit))]


def _collect_recent_comment_texts(
    *,
    history_root: Path = RUN_HISTORY_ROOT,
    current_run_dir: Path | None = None,
    max_runs: int = 12,
) -> list[str]:
    comment_records: list[tuple[float, str]] = []
    current_resolved = current_run_dir.resolve() if current_run_dir else None
    for log_path in history_root.glob("*/interaction.jsonl"):
        if current_resolved and log_path.parent.resolve() == current_resolved:
            continue
        try:
            mtime = log_path.stat().st_mtime
        except OSError:
            continue
        comment_records.append((mtime, str(log_path)))

    comments: list[str] = []
    for _, log_name in sorted(comment_records, reverse=True)[: max(0, int(max_runs))]:
        try:
            lines = Path(log_name).read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        for line in lines:
            if '"step": "comment_note"' not in line and '"step":"comment_note"' not in line:
                continue
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            if event.get("type") != "step" or event.get("step") != "comment_note" or event.get("status") != "success":
                continue
            comment = _sanitize_generated_comment((event.get("data") or {}).get("comment"))
            if comment:
                comments.append(comment)
    return _dedupe_text(comments)


def _expand_comments_avoiding_history(
    spec: dict[str, Any],
    comments: Sequence[str],
    used_recent_comments: set[str],
    *,
    limit: int = 4,
) -> list[str]:
    selected = [
        comment
        for comment in _dedupe_text(_sanitize_generated_comment(item) for item in comments)
        if comment and comment not in used_recent_comments and _comment_matches_note_content(spec, comment)
    ]
    if len(selected) >= limit:
        return selected[:limit]
    for comment in _fallback_comments_for_spec(spec, limit=24):
        clean = _sanitize_generated_comment(comment)
        if clean and clean not in used_recent_comments and clean not in selected and _comment_matches_note_content(spec, clean):
            selected.append(clean)
        if len(selected) >= limit:
            break
    if len(selected) >= limit:
        return selected[:limit]
    for comment in _dedupe_text(_sanitize_generated_comment(item) for item in comments):
        if comment and comment not in selected and _comment_matches_note_content(spec, comment):
            selected.append(comment)
        if len(selected) >= limit:
            break
    return selected[:limit]


def _sanitize_generated_comment(value: Any) -> str:
    text = _clean_text(value)
    text = re.sub(r"[@#＃].*$", "", text).strip()
    text = re.sub(r"\s+", "", text)
    text = text.strip("，,。.!！?？、；;：:")
    if not text:
        return ""
    if len(text) > 18:
        return ""
    if _contains_forbidden_comment_pattern(text):
        return ""
    if re.search(r"(私信|加我|微信|电话|VX|vx|v信|链接|主页)", text):
        return ""
    return text


async def _generate_ai_comment_plan_async(specs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    from app.services.cover_ai_gateway import CoverAIGateway, CoverAIProviderError

    gateway = CoverAIGateway()
    if not gateway.is_text_configured():
        raise CoverAIProviderError("内容评论 AI 文本模型未配置")

    request_items = []
    for index, spec in enumerate(specs, start=1):
        request_items.append(
            {
                "index": index,
                "keyword": _clean_text(spec.get("keyword")),
                "authors": [_clean_text(item) for item in (spec.get("target_users") or []) if _clean_text(item)],
                "titles": [_clean_text(item) for item in (spec.get("note_title_keywords") or []) if _clean_text(item)],
                "body_text": _clean_text(spec.get("body_text"))[:800],
            }
        )
    system_prompt = (
        "你是小红书真实用户评论助手。请根据每篇笔记标题、作者和搜索词判断行业，"
        "生成像真实用户在评论区咨询的短评论。严格输出 JSON，不要 Markdown。"
        "评论要自然、口语、短，优先是提问；不要营销口吻，不要夸张，不要引流，"
        "不要出现私信、微信、电话、链接、主页等词。每条中文 3 到 18 个字。"
        "不要用“咋”“啥”，不要问园林或宋韵怎么设计，避免像随口调侃的表达。"
        "如果房产笔记已包含市府、姑苏、环线、主城、姑苏芯等中心城区信息，"
        "不要问离市区远不远、主城属于哪个板块、滨水具体是哪边、项目在哪或位置在哪，"
        "应优先问价格、面积、户型图、首付、总价、房源、交付、装修、车位、会所等。"
    )
    payload = {
        "task": "generate_contextual_xhs_comments",
        "notes": request_items,
        "requirements": {
            "comments_per_note": 4,
            "style_examples": DEFAULT_REAL_ESTATE_COMMENT_POOL,
            "output_language": "zh-CN",
            "prefer_question_like_comments": True,
            "forbidden_comments": list(FORBIDDEN_COMMENT_PATTERNS),
            "forbidden_style_tokens": list(UNNATURAL_COMMENT_TOKENS),
            "city_center_real_estate_guidance": (
                "标题或正文出现市府、姑苏、环线、主城、姑苏芯时，不要问位置不确定类问题，"
                "改问价格、面积、户型、交付、装修、房源、车位、会所。"
            ),
        },
        "output_schema": {
            "items": [
                {
                    "index": 1,
                    "industry": "real_estate/home_improvement/travel/food/education/beauty_fashion/general",
                    "comments": ["什么价格", "现在单价多少", "有没有户型图"],
                }
            ]
        },
    }
    response = await gateway._post_json(
        "/chat/completions",
        {
            "model": gateway.text_model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
            ],
            "temperature": 0.55,
            "max_tokens": 2200,
            "response_format": {"type": "json_object"},
        },
        base_url=gateway.text_base_url,
        api_key=gateway.text_api_key,
    )
    raw_text = gateway._extract_chat_text(response)
    result = gateway._parse_json_text(raw_text)
    return {
        "provider_status": "gpt_live",
        "source": f"gateway:{gateway.text_model}",
        "raw": result,
    }


def _fallback_comment_plan(specs: Sequence[dict[str, Any]], reason: str = "") -> dict[str, Any]:
    items = []
    for index, spec in enumerate(specs, start=1):
        comments = _fallback_comments_for_spec(spec, limit=4)
        items.append(
            {
                "index": index,
                "industry": _detect_comment_industry(spec),
                "comments": comments,
                "source": "fallback:rule_based",
            }
        )
    return {
        "provider_status": f"fallback:rule_based{':' + reason[:120] if reason else ''}",
        "source": "fallback:rule_based",
        "items": items,
    }


def generate_contextual_comment_plan(specs: Sequence[dict[str, Any]]) -> dict[str, Any]:
    try:
        ai_payload = asyncio.run(_generate_ai_comment_plan_async(specs))
        raw_items = (ai_payload.get("raw") or {}).get("items") or []
        fallback = _fallback_comment_plan(specs)
        fallback_by_index = {int(item.get("index") or 0): item for item in fallback.get("items") or []}
        items = []
        for index, spec in enumerate(specs, start=1):
            raw_item = next(
                (item for item in raw_items if int((item or {}).get("index") or 0) == index),
                {},
            )
            comments = _dedupe_text(
                _sanitize_generated_comment(item)
                for item in (raw_item.get("comments") or [])
            )
            used_ai_comments = len(comments) >= 2
            if len(comments) < 2:
                comments = list(fallback_by_index.get(index, {}).get("comments") or comments)
            items.append(
                {
                    "index": index,
                    "industry": _clean_text(raw_item.get("industry")) or _detect_comment_industry(spec),
                    "comments": comments[:4],
                    "source": "gpt_live" if used_ai_comments else "fallback:rule_based",
                }
            )
        return {
            "provider_status": ai_payload.get("provider_status"),
            "source": ai_payload.get("source"),
            "items": items,
        }
    except Exception as exc:  # noqa: BLE001
        return _fallback_comment_plan(specs, reason=str(exc))


def apply_comment_plan_to_specs(
    specs: Sequence[dict[str, Any]],
    plan: dict[str, Any],
    *,
    avoid_comments: Sequence[str] | None = None,
) -> list[dict[str, Any]]:
    items_by_index = {int(item.get("index") or 0): item for item in (plan.get("items") or []) if isinstance(item, dict)}
    used_recent_comments = set(_dedupe_text(_sanitize_generated_comment(item) for item in (avoid_comments or [])))
    enriched: list[dict[str, Any]] = []
    for index, spec in enumerate(specs, start=1):
        next_spec = dict(spec)
        comments = _expand_comments_avoiding_history(
            spec,
            [
                *_dedupe_text(
                    _sanitize_generated_comment(item)
                    for item in ((items_by_index.get(index) or {}).get("comments") or [])
                ),
                *_fallback_comments_for_spec(spec, limit=24),
            ],
            used_recent_comments,
            limit=4,
        )
        if not comments:
            comments = _dedupe_text(
            _sanitize_generated_comment(item)
            for item in ((items_by_index.get(index) or {}).get("comments") or [])
        )
        if not comments:
            comments = _fallback_comments_for_spec(spec, limit=4)
        next_spec["comment_pool"] = comments
        used_recent_comments.update(comments)
        enriched.append(next_spec)
    return enriched


def flatten_spec_comment_pool(specs: Sequence[dict[str, Any]]) -> list[str]:
    return _dedupe_text(
        comment
        for spec in specs
        for comment in (spec.get("comment_pool") or [])
    )


def read_json_file(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def load_specs_from_json(path: Path, default_keyword: str) -> list[dict[str, Any]]:
    payload = read_json_file(path)
    if isinstance(payload, dict):
        raw_specs = payload.get("target_note_specs") or payload.get("specs") or payload.get("items") or []
    else:
        raw_specs = payload
    if not isinstance(raw_specs, list):
        raise ValueError(f"目标 specs JSON 格式不支持: {path}")
    return normalize_target_note_specs(raw_specs, default_keyword)


def extract_xhs_urls_from_text(raw_text: str) -> list[str]:
    text = str(raw_text or "")
    if not text.strip():
        return []
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    from app.services.content_reference_service import ContentReferenceService

    urls = ContentReferenceService.extract_xhs_urls(text)
    for match in re.findall(
        r"(?:https?://)?(?:www\.)?rednote\.com/[A-Za-z0-9/_\-.?=&%#]+",
        text,
        flags=re.IGNORECASE,
    ):
        value = match.strip().rstrip("。,.，；;!?！？")
        if value and not value.startswith("http"):
            value = f"https://{value}"
        if value and value not in urls:
            urls.append(value)
    return urls


def extract_share_note_metadata(raw_text: str) -> dict[str, str]:
    text = str(raw_text or "").strip()
    if not text:
        return {}
    match = re.search(
        r"【(?P<title>.*?)\s+-\s+(?P<author>.*?)\s*\|\s*小红书",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if not match:
        return {}
    title = _clean_text(match.group("title"))
    author = _clean_text(match.group("author"))
    return {
        "share_title": title,
        "share_author": author,
    } if title or author else {}


def collect_note_link_inputs(args: argparse.Namespace) -> list[dict[str, str]]:
    raw_values: list[str] = []
    for item in args.note_link or []:
        raw_values.append(_clean_text(item))
    if args.note_links_file:
        links_path = Path(args.note_links_file).expanduser().resolve()
        raw_values.extend(links_path.read_text(encoding="utf-8").splitlines())

    records: list[dict[str, str]] = []
    by_url: dict[str, dict[str, str]] = {}

    def _add_record(url: str, source_text: str) -> None:
        clean_url = _clean_text(url)
        if not clean_url:
            return
        metadata = extract_share_note_metadata(source_text)
        record = by_url.setdefault(
            clean_url,
            {
                "url": clean_url,
                "input_text": _clean_text(source_text) or clean_url,
            },
        )
        for key, value in metadata.items():
            if value and not record.get(key):
                record[key] = value
        if record not in records:
            records.append(record)

    for raw in raw_values:
        if not _clean_text(raw):
            continue
        urls = extract_xhs_urls_from_text(raw)
        if urls:
            for url in urls:
                _add_record(url, raw)
        else:
            _add_record(raw, raw)

    raw_text = "\n".join(item for item in raw_values if _clean_text(item))
    for url in extract_xhs_urls_from_text(raw_text):
        _add_record(url, raw_text)

    return records


async def _resolve_note_links_async(note_inputs: Sequence[Any], default_keyword: str) -> dict[str, Any]:
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    from app.services.content_reference_service import ContentReferenceService

    records: list[dict[str, str]] = []
    for item in note_inputs:
        if isinstance(item, dict):
            url = _clean_text(item.get("url") or item.get("source_url"))
            if url:
                records.append({key: _clean_text(value) for key, value in item.items() if _clean_text(value)})
            continue
        url = _clean_text(item)
        if url:
            records.append({"url": url, "input_text": url})

    resolved: list[dict[str, Any]] = []
    specs: list[dict[str, Any]] = []
    for record in records:
        clean_url = _clean_text(record.get("url"))
        if not clean_url:
            continue
        share_author = _clean_text(record.get("share_author"))
        share_title = _clean_text(record.get("share_title"))
        started = time.perf_counter()
        try:
            payload = await ContentReferenceService.load_reference_payload(clean_url)
            elapsed = round(time.perf_counter() - started, 3)
            author = _clean_text(payload.get("author_name"))
            body_text = _clean_text(payload.get("body_text") or payload.get("desc") or payload.get("content"))
            title = _clean_text(payload.get("title")) or _derive_title_from_body_text(body_text)
            source_url = _clean_text(payload.get("source_url")) or clean_url
            source_note_id = _clean_text(payload.get("source_note_id"))
            fetch_status = _clean_text(payload.get("fetch_status")) or "unknown"
            fetch_error = _clean_text(payload.get("fetch_error"))
            used_share_fallback = False
            if not author and share_author:
                author = share_author
                used_share_fallback = True
            if (not title or fetch_status == "placeholder" or title.startswith("待补全对标笔记")) and share_title:
                title = share_title
                used_share_fallback = True
            usable = bool(author and title)
            item = {
                "input_url": clean_url,
                "input_text": _clean_text(record.get("input_text")),
                "share_author": share_author,
                "share_title": share_title,
                "source_url": source_url,
                "source_note_id": source_note_id,
                "author_name": author,
                "title": title,
                "fetch_status": fetch_status,
                "fetch_error": fetch_error,
                "used_share_fallback": used_share_fallback,
                "duration_seconds": elapsed,
                "usable_for_target_spec": usable,
            }
            if usable:
                spec = {
                    "keyword": default_keyword,
                    "target_users": [author],
                    "note_title_keywords": [title],
                    "source_url": source_url,
                    "source_note_id": source_note_id,
                }
                if body_text:
                    spec["body_text"] = body_text
                specs.append(spec)
                item["target_spec"] = spec
            resolved.append(item)
        except Exception as exc:  # noqa: BLE001
            usable = bool(share_author and share_title)
            spec = {
                "keyword": default_keyword,
                "target_users": [share_author],
                "note_title_keywords": [share_title],
                "source_url": clean_url,
            } if usable else None
            if spec:
                specs.append(spec)
            resolved.append(
                {
                    "input_url": clean_url,
                    "input_text": _clean_text(record.get("input_text")),
                    "share_author": share_author,
                    "share_title": share_title,
                    "fetch_status": "error",
                    "fetch_error": str(exc),
                    "used_share_fallback": usable,
                    "duration_seconds": round(time.perf_counter() - started, 3),
                    "usable_for_target_spec": usable,
                    **({"target_spec": spec} if spec else {}),
                }
            )
    return {
        "items": resolved,
        "target_note_specs": specs,
        "summary": {
            "input_count": len([item for item in records if _clean_text(item.get("url"))]),
            "resolved_count": len(resolved),
            "usable_count": len(specs),
        },
    }


def resolve_note_links(note_inputs: Sequence[Any], default_keyword: str) -> dict[str, Any]:
    return asyncio.run(_resolve_note_links_async(note_inputs, default_keyword))


def query_slot_proxy_status(cloud_ip: str = DEFAULT_CLOUD_IP, api_port: int = DEFAULT_API_PORT) -> dict[str, Any]:
    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    from app.services.moyunteng_v3_client import MoyuntengV3Client

    client = MoyuntengV3Client(cloud_ip, api_port, timeout=15)
    try:
        return client.query_proxy_status()
    finally:
        client.close()


def parse_proxy_candidate_from_status(proxy_status: dict[str, Any]) -> dict[str, Any]:
    data = proxy_status.get("data") if isinstance(proxy_status.get("data"), dict) else {}
    addr = _clean_text(data.get("addr") or proxy_status.get("addr"))
    if not addr:
        raise RuntimeError(f"当前云机没有可测速的代理 addr: {proxy_status}")
    parsed_addr = addr if "://" in addr else f"socks5://{addr}"
    parsed = urlparse(parsed_addr)
    if not parsed.hostname or not parsed.port:
        raise RuntimeError(f"代理 addr 格式异常: {addr}")
    scheme = (parsed.scheme or "socks5").replace("socks5h", "socks5").lower()
    return {
        "ip": parsed.hostname,
        "endpoint_host": parsed.hostname,
        "port": int(parsed.port),
        "username": parsed.username or "",
        "password": parsed.password or "",
        "protocol": scheme or "socks5",
        "raw_addr": addr,
    }


def speedtest_proxy_candidate(
    candidate: dict[str, Any],
    *,
    min_download_kbps: float = DEFAULT_MIN_PROXY_DOWNLOAD_KBPS,
    timeout_seconds: float = DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS,
    probes: Sequence[str] = DEFAULT_PROXY_SPEEDTEST_PROBES,
) -> dict[str, Any]:
    endpoint_host = _clean_text(candidate.get("endpoint_host") or candidate.get("ip"))
    protocol = _clean_text(candidate.get("protocol")) or "socks5"
    proxy_scheme = f"{protocol}h" if protocol.startswith("socks") else protocol
    endpoint = (
        f"{proxy_scheme}://{candidate.get('username') or ''}:{candidate.get('password') or ''}"
        f"@{endpoint_host}:{int(candidate.get('port') or 0)}"
    )
    latencies: list[float] = []
    downloads: list[float] = []
    results: list[dict[str, Any]] = []
    started = time.perf_counter()
    timeout_int = max(3, int(timeout_seconds or DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS))
    for url in probes:
        cmd = [
            "curl",
            "-sS",
            "-o",
            "/dev/null",
            "-w",
            "%{http_code} %{time_starttransfer} %{speed_download} %{remote_ip}",
            "--max-time",
            str(timeout_int),
            "-x",
            endpoint,
            str(url),
        ]
        probe_started = time.perf_counter()
        completed = subprocess.run(
            cmd,
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout_int + 3,
        )
        stdout = (completed.stdout or "").strip()
        stderr = (completed.stderr or "").strip()
        parts = stdout.split()
        record: dict[str, Any] = {
            "url": str(url),
            "returncode": completed.returncode,
            "elapsed_seconds": round(time.perf_counter() - probe_started, 3),
            "stdout": stdout,
            "stderr": stderr,
        }
        if len(parts) >= 3 and completed.returncode in {0, 28}:
            try:
                http_code = int(parts[0])
                latency = float(parts[1])
                download_kbps = float(parts[2]) / 1024.0
                record.update(
                    {
                        "http_code": http_code,
                        "time_starttransfer_seconds": round(latency, 3),
                        "download_kbps": round(download_kbps, 3),
                        "remote_ip": parts[3] if len(parts) >= 4 else None,
                    }
                )
                if http_code > 0:
                    latencies.append(latency)
                    downloads.append(download_kbps)
            except Exception as exc:  # noqa: BLE001
                record["parse_error"] = str(exc)
        results.append(record)

    best_download = max(downloads) if downloads else None
    return {
        "speedtest_ok": bool(latencies),
        "best_latency_seconds": round(min(latencies), 3) if latencies else None,
        "best_download_kbps": round(best_download, 3) if best_download is not None else None,
        "threshold_download_kbps": float(min_download_kbps),
        "passes_threshold": bool(best_download is not None and best_download >= float(min_download_kbps)),
        "duration_seconds": round(time.perf_counter() - started, 3),
        "proxy": _safe_proxy_candidate(candidate),
        "results": results,
    }


def speedtest_runtime_proxy_status(
    proxy_status: dict[str, Any],
    *,
    min_download_kbps: float = DEFAULT_MIN_PROXY_DOWNLOAD_KBPS,
    timeout_seconds: float = DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS,
    probes: Sequence[str] = DEFAULT_PROXY_SPEEDTEST_PROBES,
) -> dict[str, Any]:
    try:
        candidate = parse_proxy_candidate_from_status(proxy_status)
        return speedtest_proxy_candidate(
            candidate,
            min_download_kbps=min_download_kbps,
            timeout_seconds=timeout_seconds,
            probes=probes,
        )
    except Exception as exc:  # noqa: BLE001
        return {
            "speedtest_ok": False,
            "passes_threshold": False,
            "threshold_download_kbps": float(min_download_kbps),
            "speedtest_error": str(exc),
            "proxy_status": proxy_status,
        }


def proxy_status_matches_order(proxy_status: dict[str, Any], order_id: str) -> bool:
    order_text = _clean_text(order_id)
    if not order_text:
        return True
    try:
        candidate = parse_proxy_candidate_from_status(proxy_status)
    except Exception:
        return False
    return _clean_text(candidate.get("username")) == order_text


def locked_proxy_speed_gate_passed(
    speedtest: dict[str, Any],
    *,
    mode: str = DEFAULT_RESTORE_LOCKED_PROXY_SPEED_GATE,
) -> bool:
    gate_mode = _clean_text(mode).lower() or DEFAULT_RESTORE_LOCKED_PROXY_SPEED_GATE
    if gate_mode == "threshold":
        return bool(speedtest.get("passes_threshold"))
    if gate_mode in {"off", "none", "skip"}:
        return True
    if not speedtest.get("speedtest_ok"):
        return False
    for result in speedtest.get("results") or []:
        if not isinstance(result, dict):
            continue
        url = _clean_text(result.get("url"))
        http_code = _safe_int(result.get("http_code"))
        returncode = _safe_int(result.get("returncode"))
        if "xiaohongshu.com" in url and returncode == 0 and 200 <= http_code < 400:
            return True
    return bool(speedtest.get("passes_threshold"))


def build_runtime_target_from_args(args: argparse.Namespace) -> dict[str, Any]:
    cloud_ip = _clean_text(getattr(args, "cloud_ip", "")) or DEFAULT_CLOUD_IP
    api_port = int(getattr(args, "api_port", 0) or DEFAULT_API_PORT)
    adb_port = int(getattr(args, "adb_port", 0) or DEFAULT_ADB_PORT)
    cloud_name = _clean_text(getattr(args, "cloud_name", "")) or DEFAULT_CLOUD_NAME
    slot = _safe_int(getattr(args, "slot", 0))
    target: dict[str, Any] = {
        "device_name": cloud_name,
        "cloud_name": cloud_name,
        "host_ip": cloud_ip,
        "api_port": api_port,
        "adb_port": adb_port,
        "api_version": "v3",
        "cloud": {"name": cloud_name},
    }
    if slot > 0:
        target["slot"] = slot
        target["slot_index"] = slot
        target["target_index"] = slot
        target["cloud"]["indexNum"] = slot
    host_api_url = _clean_text(getattr(args, "host_api_url", ""))
    if host_api_url:
        target["host_api_url"] = host_api_url
    return target


def _load_registration_pipeline_config(path: Path | None = None) -> dict[str, Any]:
    config_path = Path(path or (PROJECT_ROOT / "configs" / "xhs_register_backup_standard.json")).expanduser().resolve()
    payload = read_json_file(config_path)
    return dict(payload.get("pipeline") or {})


def build_registration_proxy_config(args: argparse.Namespace) -> dict[str, Any]:
    config = _load_registration_pipeline_config()
    proxy_min_download_kbps = float(getattr(args, "proxy_min_download_kbps", 0) or DEFAULT_MIN_PROXY_DOWNLOAD_KBPS)
    proxy_selection_attempts = getattr(args, "proxy_selection_attempts", None)
    proxy_speedtest_retry_limit = getattr(args, "proxy_speedtest_retry_limit", None)
    proxy_selection_retry_delay_seconds = getattr(args, "proxy_selection_retry_delay_seconds", None)
    order_id = _clean_text(getattr(args, "proxy_order_id", ""))
    target_region = _clean_text(getattr(args, "proxy_target_region", "")) or DEFAULT_PROXY_TARGET_REGION
    target_city = _clean_text(getattr(args, "proxy_target_city", "")) or DEFAULT_PROXY_TARGET_CITY
    host_api_url = _clean_text(getattr(args, "host_api_url", ""))
    cloud_name = _clean_text(getattr(args, "cloud_name", "")) or DEFAULT_CLOUD_NAME
    slot = _safe_int(getattr(args, "slot", 0))

    config.update(
        {
            "assign_proxy_before_register": True,
            "proxy_provider": "benfuip",
            "benfuip_proxy_type": str(config.get("benfuip_proxy_type") or "socks5").strip().lower(),
            "proxy_target_country": ["中国"],
            "proxy_target_region": [target_region] if target_region else [],
            "proxy_target_city": [target_city] if target_city else [],
            "proxy_min_download_kbps": proxy_min_download_kbps,
            "proxy_relaxed_min_download_kbps": proxy_min_download_kbps,
            "allow_proxy_fallback_without_speedtest": False,
            "proxy_auto_exchange_on_speedtest_failure": True,
            "proxy_reuse_live_exchange_on_speedtest_failure": False,
            "benfuip_live_exchange": True,
            "require_proxy_region_match": True,
            "proxy_prefer_city_match": bool(target_city),
            "proxy_city_fallback_to_region": False,
            "require_location_sync": False,
            "verify_cloud_proxy_binding_after_apply": True,
            "cloud_name": cloud_name,
            "_current_cloud_name": cloud_name,
        }
    )
    if order_id:
        config["benfuip_ipids"] = [order_id]
    if proxy_selection_attempts is not None:
        config["proxy_selection_attempts"] = max(1, int(proxy_selection_attempts))
    if proxy_speedtest_retry_limit is not None:
        config["proxy_speedtest_retry_limit"] = max(0, int(proxy_speedtest_retry_limit))
    if proxy_selection_retry_delay_seconds is not None:
        config["proxy_selection_retry_delay_seconds"] = max(0.0, float(proxy_selection_retry_delay_seconds))
    if host_api_url:
        config["host_api_url"] = host_api_url
    if slot > 0:
        config["target_index"] = slot
        config["_current_slot_index"] = slot
    return config


def resolve_benfuip_order_id(args: argparse.Namespace, proxy_status: dict[str, Any] | None = None) -> str:
    explicit_order_id = _clean_text(getattr(args, "proxy_order_id", ""))
    if explicit_order_id:
        return explicit_order_id
    if not proxy_status:
        return ""
    try:
        candidate = parse_proxy_candidate_from_status(proxy_status)
    except Exception:
        return ""
    username = _clean_text(candidate.get("username"))
    return username if username.isdigit() else ""


async def _assign_proxy_with_registration_flow_async(
    target: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    started = time.perf_counter()
    logs: list[dict[str, Any]] = []

    async def event_callback(event: dict[str, Any]) -> None:
        safe_event = {
            key: value
            for key, value in dict(event or {}).items()
            if key in {"type", "level", "message", "progress"}
        }
        if safe_event:
            logs.append(safe_event)

    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))
    from app.services.moyunteng_host_api import MoyuntengHostAPI
    from app.services.xhs_registration_pipeline import XHSRegistrationPipeline

    pipeline = XHSRegistrationPipeline(db=None, event_callback=event_callback)
    host_api_url = _clean_text(config.get("host_api_url") or target.get("host_api_url"))
    try:
        if host_api_url and host_api_url.rstrip("/") != str(pipeline.host_api.base_url).rstrip("/"):
            await pipeline.host_api.close()
            pipeline.host_api = MoyuntengHostAPI(
                host_api_url,
                timeout=int(pipeline.host_api_config.timeout),
            )
        selected = await pipeline._assign_proxy_if_needed(target, config)
        return {
            "requested": True,
            "success": True,
            "selected_proxy": {key: value for key, value in dict(selected or {}).items() if key != "password"},
            "logs": logs[-80:],
            "duration_seconds": round(time.perf_counter() - started, 3),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "requested": True,
            "success": False,
            "error": str(exc),
            "logs": logs[-80:],
            "duration_seconds": round(time.perf_counter() - started, 3),
        }
    finally:
        await pipeline.host_api.close()


def assign_runtime_proxy_with_registration_flow(
    target: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    return asyncio.run(_assign_proxy_with_registration_flow_async(target, config))


def refresh_proxy_with_registration_flow(
    runtime_target: dict[str, Any],
    args: argparse.Namespace,
    *,
    proxy_status: dict[str, Any] | None = None,
) -> dict[str, Any]:
    started = time.perf_counter()
    order_id = resolve_benfuip_order_id(args, proxy_status)
    if not order_id:
        return {
            "requested": True,
            "success": False,
            "flow": "xhs_registration_pipeline._assign_proxy_if_needed",
            "error": "缺少奔富订单/ipid，无法按固定注册流程切换目标地区 IP",
            "duration_seconds": round(time.perf_counter() - started, 3),
        }
    proxy_args = argparse.Namespace(**vars(args))
    proxy_args.proxy_order_id = order_id
    config = build_registration_proxy_config(proxy_args)
    result: dict[str, Any] = {
        "requested": True,
        "success": False,
        "flow": "xhs_registration_pipeline._assign_proxy_if_needed",
        "target": {
            "cloud_name": runtime_target.get("cloud_name"),
            "host_ip": runtime_target.get("host_ip"),
            "api_port": runtime_target.get("api_port"),
            "adb_port": runtime_target.get("adb_port"),
            "slot": runtime_target.get("slot"),
        },
        "proxy_config": {
            "proxy_provider": config.get("proxy_provider"),
            "benfuip_ipids": config.get("benfuip_ipids"),
            "proxy_target_region": config.get("proxy_target_region"),
            "proxy_target_city": config.get("proxy_target_city"),
            "proxy_min_download_kbps": config.get("proxy_min_download_kbps"),
            "proxy_preferred_min_download_kbps": config.get("proxy_preferred_min_download_kbps"),
            "proxy_selection_attempts": config.get("proxy_selection_attempts"),
            "proxy_speedtest_retry_limit": config.get("proxy_speedtest_retry_limit"),
            "benfuip_live_exchange": config.get("benfuip_live_exchange"),
        },
    }
    assign_result = assign_runtime_proxy_with_registration_flow(runtime_target, config)
    result.update(assign_result)
    result["duration_seconds"] = round(time.perf_counter() - started, 3)
    return result


def _profile_identity_keys(profile: dict[str, Any] | None) -> set[str]:
    profile = profile or {}
    keys: set[str] = set()
    for raw in (
        profile.get("xhs_user_id"),
        profile.get("nickname"),
    ):
        text = _clean_text(raw)
        if text:
            keys.add(_normalize_identity_text(text))
    return {key for key in keys if key}


def _summary_has_real_interaction(summary: dict[str, Any]) -> bool:
    if _safe_int(summary.get("comments_sent_count")) > 0:
        return True
    for key in ("processed_target_counts", "processed_target_title_counts", "processed_target_spec_counts"):
        counts = summary.get(key)
        if isinstance(counts, dict) and any(_safe_int(value) > 0 for value in counts.values()):
            return True
    result = summary.get("interaction_result")
    if isinstance(result, dict):
        if _safe_int(result.get("processed_notes")) > 0 or _safe_int(result.get("comments_sent_count")) > 0:
            return True
        for key in ("processed_target_counts", "processed_target_title_counts", "processed_target_spec_counts"):
            counts = result.get(key)
            if isinstance(counts, dict) and any(_safe_int(value) > 0 for value in counts.values()):
                return True
    return False


def resume_state_has_real_interaction(resume_state: dict[str, Any] | None) -> bool:
    state = resume_state or {}
    if _safe_int(state.get("comments_sent_count")) > 0:
        return True
    for key in ("target_processed_counts", "target_title_processed_counts", "target_spec_processed_counts"):
        counts = state.get(key)
        if isinstance(counts, dict) and any(_safe_int(value) > 0 for value in counts.values()):
            return True
    if state.get("processed_card_signatures"):
        return True
    return False


def summarize_resume_progress(
    resume_state: dict[str, Any] | None,
    target_note_specs: Sequence[dict[str, Any]],
    target_authors: Sequence[str],
    target_note_title_keywords: Sequence[str],
) -> dict[str, Any]:
    state = resume_state or {}
    processed_counts = state.get("target_processed_counts") or {}
    title_counts = state.get("target_title_processed_counts") or {}
    spec_counts = state.get("target_spec_processed_counts") or {}

    remaining_authors = [
        author
        for author in target_authors
        if _safe_int(processed_counts.get(author)) < 1
    ]
    remaining_titles: list[str] = []
    remaining_spec_keys: list[str] = []
    for spec in target_note_specs:
        spec_key = _build_target_spec_key_for_summary(spec)
        if spec_key and _safe_int(spec_counts.get(spec_key)) >= 1:
            continue
        if spec_key:
            remaining_spec_keys.append(spec_key)
        for title in spec.get("note_title_keywords") or []:
            title_text = _clean_text(title)
            if title_text and title_text not in remaining_titles:
                remaining_titles.append(title_text)

    if not remaining_titles:
        remaining_titles = [
            title
            for title in target_note_title_keywords
            if _safe_int(title_counts.get(title)) < 1
        ]

    return {
        "comments_sent_count": _safe_int(state.get("comments_sent_count")),
        "used_comment_texts": list(state.get("used_comment_texts") or []),
        "processed_card_signatures": list(state.get("processed_card_signatures") or []),
        "processed_target_counts": dict(processed_counts),
        "processed_target_title_counts": dict(title_counts),
        "processed_target_spec_counts": dict(spec_counts),
        "remaining_target_users": remaining_authors,
        "remaining_target_title_keywords": remaining_titles,
        "remaining_target_spec_keys": remaining_spec_keys,
    }


def _build_target_spec_key_for_summary(spec: dict[str, Any]) -> str:
    return "|".join(
        [
            _normalize_identity_text(_clean_text(spec.get("keyword"))),
            ",".join(_normalize_identity_text(item) for item in (spec.get("target_users") or [])),
            ",".join(_normalize_identity_text(item) for item in (spec.get("note_title_keywords") or [])),
        ]
    )


def _proxy_public_ips_from_speedtest(speedtest: dict[str, Any] | None) -> list[str]:
    public_ips: list[str] = []
    for result in (speedtest or {}).get("results") or []:
        if not isinstance(result, dict):
            continue
        remote_ip = _clean_text(result.get("remote_ip"))
        if remote_ip and remote_ip not in public_ips:
            public_ips.append(remote_ip)
    return public_ips


def _extract_proxy_lock_from_summary(summary: dict[str, Any] | None) -> dict[str, Any]:
    summary = summary or {}
    proxy_status = summary.get("proxy_status") if isinstance(summary.get("proxy_status"), dict) else {}
    speedtest = summary.get("proxy_speedtest") if isinstance(summary.get("proxy_speedtest"), dict) else {}
    assignment = summary.get("proxy_assignment") if isinstance(summary.get("proxy_assignment"), dict) else {}
    selected_proxy = assignment.get("selected_proxy") if isinstance(assignment.get("selected_proxy"), dict) else {}
    candidate = speedtest.get("proxy") if isinstance(speedtest.get("proxy"), dict) else {}
    if not candidate and proxy_status:
        try:
            candidate = _safe_proxy_candidate(parse_proxy_candidate_from_status(proxy_status))
        except Exception:
            candidate = {}

    public_ips: list[str] = []
    for raw in (
        selected_proxy.get("ip"),
        selected_proxy.get("public_ip"),
        selected_proxy.get("query"),
    ):
        public_ip = _clean_text(raw)
        if public_ip and public_ip not in public_ips and not public_ip.endswith(".ips5.vip"):
            public_ips.append(public_ip)
    for public_ip in _proxy_public_ips_from_speedtest(speedtest):
        if public_ip not in public_ips:
            public_ips.append(public_ip)

    if not candidate and not public_ips:
        return {}
    return {
        "proxy": _safe_proxy_candidate(candidate),
        "public_ips": public_ips,
        "source_status": summary.get("status"),
        "source_started_at": summary.get("started_at"),
        "source_finished_at": summary.get("finished_at"),
    }


def load_resume_proxy_lock_from_log(path: Path | None) -> dict[str, Any]:
    if not path:
        return {}
    candidates = [
        path.parent / "five_notes_test.summary.json",
        path.parent / "interaction.summary.json",
    ]
    for summary_path in candidates:
        if not summary_path.exists():
            continue
        try:
            summary = read_json_file(summary_path)
        except Exception:
            continue
        if not isinstance(summary, dict):
            continue
        lock = _extract_proxy_lock_from_summary(summary)
        if lock:
            lock["source_summary_file"] = str(summary_path)
            return lock
    return {}


def current_proxy_matches_lock(
    proxy_status: dict[str, Any],
    proxy_speedtest: dict[str, Any],
    proxy_lock: dict[str, Any] | None,
) -> dict[str, Any]:
    lock = proxy_lock or {}
    if not lock:
        return {"locked": False, "matches": True}
    try:
        current_proxy = _safe_proxy_candidate(parse_proxy_candidate_from_status(proxy_status))
    except Exception:
        current_proxy = {}
    locked_proxy = dict(lock.get("proxy") or {})
    endpoint_fields = ("endpoint_host", "port", "username")
    endpoint_mismatches = {
        field: {
            "locked": locked_proxy.get(field),
            "current": current_proxy.get(field),
        }
        for field in endpoint_fields
        if _clean_text(locked_proxy.get(field)) and _clean_text(current_proxy.get(field)) and _clean_text(locked_proxy.get(field)) != _clean_text(current_proxy.get(field))
    }
    locked_public_ips = [
        _clean_text(item)
        for item in lock.get("public_ips") or []
        if _clean_text(item)
    ]
    current_public_ips = _proxy_public_ips_from_speedtest(proxy_speedtest)
    public_ip_mismatch = bool(
        locked_public_ips
        and current_public_ips
        and not (set(locked_public_ips) & set(current_public_ips))
    )
    return {
        "locked": True,
        "matches": not endpoint_mismatches and not public_ip_mismatch,
        "endpoint_mismatches": endpoint_mismatches,
        "public_ip_mismatch": public_ip_mismatch,
        "locked_public_ips": locked_public_ips,
        "current_public_ips": current_public_ips,
        "locked_proxy": _safe_proxy_candidate(locked_proxy),
        "current_proxy": current_proxy,
        "source_summary_file": lock.get("source_summary_file"),
    }


def find_previous_restore_nurture_runs(
    profile: dict[str, Any],
    *,
    current_run_dir: Path,
    history_root: Path | None = None,
) -> list[dict[str, Any]]:
    identity_keys = _profile_identity_keys(profile)
    history_root = history_root or RUN_HISTORY_ROOT
    if not identity_keys or not history_root.exists():
        return []

    current_run_dir = current_run_dir.resolve()
    matches: list[dict[str, Any]] = []
    for summary_path in sorted(history_root.glob("*/five_notes_test.summary.json")):
        run_dir = summary_path.parent.resolve()
        if run_dir == current_run_dir:
            continue
        try:
            summary = read_json_file(summary_path)
        except Exception:
            continue
        if not isinstance(summary, dict) or not _summary_has_real_interaction(summary):
            continue
        previous_profile = summary.get("execution_profile")
        if not isinstance(previous_profile, dict):
            continue
        matched_keys = sorted(identity_keys & _profile_identity_keys(previous_profile))
        if not matched_keys:
            continue
        matches.append(
            {
                "run_dir": str(run_dir),
                "summary_file": str(summary_path),
                "started_at": summary.get("started_at"),
                "finished_at": summary.get("finished_at"),
                "status": summary.get("status"),
                "success": summary.get("success"),
                "execution_profile": previous_profile,
                "matched_identity_keys": matched_keys,
                "target_count": summary.get("target_count"),
                "comments_sent_count": summary.get("comments_sent_count"),
                "processed_target_counts": summary.get("processed_target_counts"),
            }
        )
    matches.sort(key=lambda item: str(item.get("finished_at") or item.get("started_at") or ""), reverse=True)
    return matches


def build_target_configuration(args: argparse.Namespace, run_dir: Path) -> dict[str, Any]:
    default_keyword = _clean_text(args.keyword) or DEFAULT_SEARCH_KEYWORD
    base_specs = normalize_target_note_specs(TARGET_NOTE_SPECS, default_keyword)
    json_specs: list[dict[str, Any]] = []
    for item in args.target_specs_json or []:
        json_specs.extend(load_specs_from_json(Path(item).expanduser().resolve(), default_keyword))

    note_link_records = collect_note_link_inputs(args)
    note_links = [item["url"] for item in note_link_records]
    resolved_payload: dict[str, Any] = {
        "items": [],
        "target_note_specs": [],
        "summary": {"input_count": 0, "resolved_count": 0, "usable_count": 0},
    }
    if note_link_records:
        resolved_payload = resolve_note_links(note_link_records, default_keyword)

    linked_specs = (
        [spec for spec in (resolved_payload.get("target_note_specs") or []) if isinstance(spec, dict)]
        if args.replace_targets
        else normalize_target_note_specs(resolved_payload.get("target_note_specs") or [], default_keyword)
    )
    if args.replace_targets:
        final_specs = normalize_target_note_specs([*json_specs, *linked_specs], default_keyword)
    else:
        final_specs = normalize_target_note_specs([*base_specs, *json_specs, *linked_specs], default_keyword)
    if not final_specs:
        raise RuntimeError("没有可执行的目标笔记；请检查链接解析结果或 target specs JSON")
    recent_comment_texts = _collect_recent_comment_texts(current_run_dir=run_dir)
    if args.comment:
        comment_generation = generate_contextual_comment_plan(final_specs)
        final_specs = apply_comment_plan_to_specs(
            final_specs,
            comment_generation,
            avoid_comments=recent_comment_texts,
        )
        comment_generation["avoided_recent_comment_count"] = len(recent_comment_texts)
        comment_generation["avoided_recent_comments"] = recent_comment_texts[:80]
    else:
        final_specs = [{key: value for key, value in spec.items() if key != "comment_pool"} for spec in final_specs]
        comment_generation = {
            "provider_status": "disabled",
            "source": "disabled_by_no_comment",
            "items": [],
            "avoided_recent_comment_count": len(recent_comment_texts),
            "avoided_recent_comments": recent_comment_texts[:80],
        }

    primary_keyword = _clean_text(args.keyword) or _clean_text(final_specs[0].get("keyword")) or DEFAULT_SEARCH_KEYWORD
    resolved_path = run_dir / "resolved_target_note_specs.json"
    payload = {
        "keyword": primary_keyword,
        "default_targets_included": not args.replace_targets,
        "target_count": len(final_specs),
        "target_authors": extract_spec_authors(final_specs),
        "target_note_title_keywords": extract_spec_titles(final_specs),
        "target_note_specs": final_specs,
        "input_note_links": note_links,
        "input_note_link_records": note_link_records,
        "resolved_note_links": resolved_payload,
        "comment_generation": comment_generation,
    }
    write_json(resolved_path, payload)
    payload["resolved_specs_file"] = str(resolved_path)
    return payload


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="恢复后固定流程测试目标笔记")
    parser.add_argument("run_dir", help="本轮输出目录")
    parser.add_argument("--keyword", default=DEFAULT_SEARCH_KEYWORD, help="主搜索词，默认建发璟园")
    parser.add_argument(
        "--note-link",
        action="append",
        default=[],
        help="小红书笔记链接，可重复传入；会用现有解析服务爬作者名称和标题",
    )
    parser.add_argument(
        "--note-links-file",
        default="",
        help="包含小红书笔记链接的文本文件，每行一个或直接粘贴分享文案",
    )
    parser.add_argument(
        "--target-specs-json",
        action="append",
        default=[],
        help="外部目标笔记 JSON，支持 {target_note_specs:[...]} 或 specs/items/list",
    )
    parser.add_argument(
        "--replace-targets",
        action="store_true",
        help="只使用链接/JSON 解析出的目标；默认是在原固定 5 篇后追加",
    )
    parser.add_argument(
        "--resolve-only",
        action="store_true",
        help="只解析链接并生成 resolved_target_note_specs.json，不启动恢复后的互动测试",
    )
    parser.add_argument(
        "--preflight-only",
        action="store_true",
        help="只做目标配置、当前账号和代理状态检查，不启动真实互动测试",
    )
    parser.add_argument(
        "--resume-from-log",
        default="",
        help="从上一轮 interaction.jsonl 重建已完成目标，避免断线续跑时重复操作",
    )
    parser.add_argument(
        "--allow-rerun-account",
        action="store_true",
        help="允许当前账号已有真实互动历史时继续执行；默认会拦截，避免误用已跑账号",
    )
    parser.add_argument("--cloud-ip", default=DEFAULT_CLOUD_IP, help="云机宿主 IP，默认旧 slot2 宿主")
    parser.add_argument("--adb-port", type=int, default=DEFAULT_ADB_PORT, help="云机 ADB 端口，默认 30100")
    parser.add_argument("--api-port", type=int, default=DEFAULT_API_PORT, help="云机 API 端口，默认 30101")
    parser.add_argument("--cloud-name", default=DEFAULT_CLOUD_NAME, help="云机名称，用于宿主代理绑定校验")
    parser.add_argument("--host-api-url", default="", help="云机所在宿主 API，例如 http://192.168.2.106:8000")
    parser.add_argument("--slot", type=int, default=0, help="云机坑位编号，用于代理绑定上下文")
    parser.add_argument("--proxy-order-id", default="", help="奔富订单/ipid；传入后按注册流程用这个订单换目标城市 IP")
    parser.add_argument(
        "--proxy-min-download-kbps",
        type=float,
        default=DEFAULT_MIN_PROXY_DOWNLOAD_KBPS,
        help="恢复前/换线选择代理时的最低下载速度 KB/s，默认 100",
    )
    parser.add_argument(
        "--proxy-target-region",
        default=DEFAULT_PROXY_TARGET_REGION,
        help="代理测速不达标时奔富换线目标省份/地区；固定流程会从备份账号原地区传入",
    )
    parser.add_argument(
        "--proxy-target-city",
        default=DEFAULT_PROXY_TARGET_CITY,
        help="代理测速不达标时奔富换线目标城市；固定流程会从备份账号原地区传入",
    )
    parser.add_argument(
        "--proxy-speedtest-timeout-seconds",
        type=float,
        default=DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS,
        help="单次代理测速超时时间，默认 15 秒",
    )
    parser.add_argument(
        "--restore-locked-proxy-speed-gate",
        choices=("reachable", "threshold", "off"),
        default=DEFAULT_RESTORE_LOCKED_PROXY_SPEED_GATE,
        help="恢复后已锁定同一订单代理时的放行口径：reachable=小红书可达即可，threshold=仍按下载阈值，off=跳过速度门禁",
    )
    parser.add_argument(
        "--proxy-selection-attempts",
        type=int,
        default=None,
        help="奔富换线选择最大尝试次数；默认使用注册流程配置",
    )
    parser.add_argument(
        "--proxy-speedtest-retry-limit",
        type=int,
        default=None,
        help="奔富换线测速失败后的额外重试次数；默认使用注册流程配置",
    )
    parser.add_argument(
        "--proxy-selection-retry-delay-seconds",
        type=float,
        default=None,
        help="奔富换线失败后的重试等待秒数；默认使用注册流程配置",
    )
    parser.add_argument(
        "--reuse-current-proxy-if-fast",
        action="store_true",
        default=True,
        help="恢复后锁定当前代理，只做订单和测速校验；不在同一账号中途换线",
    )
    parser.add_argument(
        "--no-reuse-current-proxy-if-fast",
        dest="reuse_current_proxy_if_fast",
        action="store_false",
        help="排障用：允许按旧逻辑在互动入口重新换线",
    )
    parser.add_argument(
        "--time-budget-seconds",
        type=float,
        default=DEFAULT_INTERACTION_TIME_BUDGET_SECONDS,
        help="本次预检+互动的总预算秒数，0 表示不限制",
    )
    parser.add_argument("--search-max-scrolls", type=int, default=150, help="搜索结果最多滚动次数，默认 150")
    parser.add_argument("--search-scroll-speed-factor", type=float, default=1.25, help="搜索结果滚动速度系数")
    parser.add_argument(
        "--allow-title-search-fallback",
        action="store_true",
        default=False,
        help="固定流程默认只使用主搜索词；排障时可开启标题短词/长词兜底搜索",
    )
    parser.add_argument("--min-dwell-seconds", type=float, default=2.0, help="命中笔记后最短浏览停留秒数")
    parser.add_argument("--max-dwell-seconds", type=float, default=4.0, help="命中笔记后最长浏览停留秒数")
    parser.add_argument("--min-note-swipes", type=int, default=0, help="命中笔记后最少详情页滑动次数")
    parser.add_argument("--max-note-swipes", type=int, default=1, help="命中笔记后最多详情页滑动次数")
    parser.add_argument("--fast-action-confirm", action="store_true", default=True, help="缩短点赞/收藏/关注后的确认等待")
    parser.add_argument("--no-fast-action-confirm", dest="fast_action_confirm", action="store_false", help="使用完整动作确认等待")
    parser.add_argument("--no-like", dest="like", action="store_false", help="禁用点赞动作")
    parser.add_argument("--no-collect", dest="collect", action="store_false", help="禁用收藏动作")
    parser.add_argument("--no-follow-author", dest="follow_author", action="store_false", help="禁用关注作者动作")
    parser.add_argument("--no-comment", dest="comment", action="store_false", help="禁用评论动作")
    parser.add_argument("--comment", dest="comment", action="store_true", help="启用评论动作")
    parser.set_defaults(like=True, collect=True, follow_author=True, comment=True)
    return parser.parse_args(argv)


def _bump_count(mapping: dict[str, int], key: str) -> None:
    key = str(key or "").strip()
    if key:
        mapping[key] = max(1, int(mapping.get(key, 0) or 0))


def load_resume_state_from_log(path: Path) -> dict[str, Any]:
    state: dict[str, Any] = {
        "target_processed_counts": {},
        "target_title_processed_counts": {},
        "target_spec_processed_counts": {},
        "processed_card_signatures": [],
        "rejected_card_signatures": [],
        "used_comment_texts": [],
        "comments_sent_count": 0,
    }
    processed_signatures: set[str] = set()
    rejected_signatures: set[str] = set()
    used_comment_texts: list[str] = []
    opened_by_note_index: dict[int, dict[str, Any]] = {}
    marked_note_indexes: set[int] = set()

    def _mark_completed(record: dict[str, Any]) -> None:
        note_index = int(record.get("note_index") or 0)
        if note_index > 0 and note_index in marked_note_indexes:
            return
        if note_index > 0:
            marked_note_indexes.add(note_index)
        _bump_count(state["target_processed_counts"], record.get("matched_target_user") or record.get("target_user"))
        _bump_count(state["target_title_processed_counts"], record.get("matched_title_keyword"))
        _bump_count(state["target_spec_processed_counts"], record.get("matched_target_spec_key"))
        signature = str(record.get("card_signature") or "").strip()
        if signature:
            processed_signatures.add(signature)

    if not path.exists():
        raise FileNotFoundError(f"续跑日志不存在: {path}")

    for line in path.read_text(encoding="utf-8").split("\n"):
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        data = event.get("data") or {}
        event_type = event.get("type")
        status = event.get("status")
        step = event.get("step")
        action = event.get("action")

        if event_type == "step" and step == "open_search_result_note" and status == "success":
            note_index = int(data.get("note_index") or 0)
            if note_index > 0:
                opened_by_note_index[note_index] = dict(data)
            continue

        if event_type == "action" and action == "target_card_open_failed":
            signature = str(data.get("card_signature") or "").strip()
            if signature:
                rejected_signatures.add(signature)
            continue

        if event_type == "action" and action == "target_note_processed":
            note_index = int(data.get("note_index") or 0)
            record = dict(opened_by_note_index.get(note_index) or {})
            record.update(data)
            _mark_completed(record)
            continue

        if event_type == "step" and step == "comment_note" and status == "success":
            note_index = int(data.get("note_index") or 0)
            comment = _sanitize_generated_comment(data.get("comment"))
            if comment and comment not in used_comment_texts:
                used_comment_texts.append(comment)
            record = dict(opened_by_note_index.get(note_index) or {})
            if record:
                record.update({key: value for key, value in data.items() if value})
                _mark_completed(record)

    state["processed_card_signatures"] = sorted(processed_signatures)
    state["rejected_card_signatures"] = sorted(rejected_signatures)
    state["used_comment_texts"] = used_comment_texts
    state["comments_sent_count"] = len(used_comment_texts)
    return state


def main() -> int:
    args = parse_args()
    run_dir = Path(args.run_dir).expanduser().resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    summary_path = run_dir / "five_notes_test.summary.json"
    target_config = build_target_configuration(args, run_dir)
    target_note_specs = target_config["target_note_specs"]
    target_authors = target_config["target_authors"]
    target_note_title_keywords = target_config["target_note_title_keywords"]
    keyword = target_config["keyword"]
    comment_pool = (flatten_spec_comment_pool(target_note_specs) or DEFAULT_REAL_ESTATE_COMMENT_POOL) if args.comment else []

    if args.resolve_only:
        payload = {
            "status": "resolved",
            "success": True,
            "run_dir": str(run_dir),
            "started_at": now_iso(),
            "finished_at": now_iso(),
            **target_config,
        }
        write_json(summary_path, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    resume_log_path = (
        Path(args.resume_from_log).expanduser().resolve()
        if str(args.resume_from_log or "").strip()
        else None
    )
    resume_state = load_resume_state_from_log(resume_log_path) if resume_log_path else {}
    proxy_locked_after_interaction = resume_state_has_real_interaction(resume_state)
    resume_proxy_lock = load_resume_proxy_lock_from_log(resume_log_path) if proxy_locked_after_interaction else {}
    resume_progress = summarize_resume_progress(
        resume_state,
        target_note_specs,
        target_authors,
        target_note_title_keywords,
    ) if resume_state else {}

    started_perf = time.perf_counter()
    budget_seconds = max(0.0, float(args.time_budget_seconds or 0.0))
    deadline_timestamp = time.time() + budget_seconds if budget_seconds > 0 else None
    timings: dict[str, Any] = {}
    payload: dict[str, Any] = {
        "status": "running",
        "run_dir": str(run_dir),
        "started_at": now_iso(),
        "target_count": len(target_note_specs),
        "target_note_specs": target_note_specs,
        "resolved_specs_file": target_config.get("resolved_specs_file"),
        "resolved_note_links": target_config.get("resolved_note_links"),
        "comment_generation": target_config.get("comment_generation"),
        "comment_pool": comment_pool,
        "resume_state": resume_state,
        "resume_progress": resume_progress,
        "resume_proxy_lock": resume_proxy_lock,
        "time_budget_seconds": budget_seconds,
        "optimization_profile": {
            "fast_action_confirm": bool(args.fast_action_confirm),
            "reuse_current_proxy_if_fast": bool(args.reuse_current_proxy_if_fast),
            "completion_first": budget_seconds <= 0,
            "time_budget_enforced": budget_seconds > 0,
            "proxy_locked_after_interaction": proxy_locked_after_interaction,
            "one_account_one_ip_after_interaction": True,
            "lock_current_proxy_after_restore": bool(args.reuse_current_proxy_if_fast),
            "proxy_speedtest_timeout_seconds": float(args.proxy_speedtest_timeout_seconds or DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS),
            "restore_locked_proxy_speed_gate": args.restore_locked_proxy_speed_gate,
            "search_max_scrolls": int(args.search_max_scrolls or 0),
            "search_scroll_speed_factor": max(float(args.search_scroll_speed_factor or 1.0), 0.5),
            "min_dwell_seconds": max(0.5, float(args.min_dwell_seconds or 2.0)),
            "max_dwell_seconds": max(float(args.min_dwell_seconds or 2.0), float(args.max_dwell_seconds or args.min_dwell_seconds or 2.0)),
            "min_note_swipes": max(0, int(args.min_note_swipes or 0)),
            "max_note_swipes": max(max(0, int(args.min_note_swipes or 0)), int(args.max_note_swipes or args.min_note_swipes or 0)),
            "like": bool(args.like),
            "collect": bool(args.collect),
            "follow_author": bool(args.follow_author),
        },
    }
    runtime_target = build_runtime_target_from_args(args)
    device_context = {
        "cloud_ip": runtime_target["host_ip"],
        "adb_port": runtime_target["adb_port"],
        "api_port": runtime_target["api_port"],
        "cloud_name": runtime_target["cloud_name"],
        "host_api_url": runtime_target.get("host_api_url"),
        "slot": runtime_target.get("slot"),
        "proxy_order_id": _clean_text(args.proxy_order_id),
        "proxy_target_region": _clean_text(args.proxy_target_region) or DEFAULT_PROXY_TARGET_REGION,
        "proxy_target_city": _clean_text(args.proxy_target_city) or DEFAULT_PROXY_TARGET_CITY,
        "proxy_min_download_kbps": float(args.proxy_min_download_kbps or DEFAULT_MIN_PROXY_DOWNLOAD_KBPS),
    }
    payload["device_context"] = device_context
    write_json(summary_path, payload)

    try:
        profile_started = time.perf_counter()
        profile = collect_profile_with_retry(
            str(runtime_target["host_ip"]),
            int(runtime_target["adb_port"]),
            attempts=6,
            delay_seconds=5.0,
        )
        timings["profile_confirm_seconds"] = round(time.perf_counter() - profile_started, 3)
        nickname = str(profile.get("nickname") or "").strip()
        xhs_user_id = str(profile.get("xhs_user_id") or "").strip()
        target_author_set = set(target_authors)
        if nickname in target_author_set or xhs_user_id in target_author_set:
            raise RuntimeError(f"当前账号是目标作者，禁止执行: {profile}")
        previous_runs = find_previous_restore_nurture_runs(profile, current_run_dir=run_dir)
        if previous_runs and not args.allow_rerun_account:
            payload.update(
                {
                    "status": "blocked_used_account",
                    "success": False,
                    "execution_profile": profile,
                    "previous_restore_nurture_runs": previous_runs,
                    "error": "当前账号已有恢复养号真实互动历史，禁止作为新账号重复测试",
                    "timings": timings,
                    "duration_seconds": round(time.perf_counter() - started_perf, 3),
                    "finished_at": now_iso(),
                }
            )
            write_json(summary_path, payload)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 3

        own_identities = build_own_identities(profile)
        proxy_status: dict[str, Any] = {}
        proxy_started = time.perf_counter()
        try:
            proxy_status = query_slot_proxy_status(
                str(runtime_target["host_ip"]),
                int(runtime_target["api_port"]),
            )
        except Exception as exc:  # noqa: BLE001
            proxy_status = {"success": False, "error": str(exc)}
        timings["proxy_confirm_seconds"] = round(time.perf_counter() - proxy_started, 3)

        proxy_assignment: dict[str, Any] | None = None
        proxy_speedtest: dict[str, Any] = {}
        resolved_order_id = resolve_benfuip_order_id(args, proxy_status)
        should_assign_proxy = bool(resolved_order_id) and not bool(args.reuse_current_proxy_if_fast)
        current_order_matches = proxy_status_matches_order(proxy_status, resolved_order_id)
        locked_proxy_gate_passed = False
        if args.reuse_current_proxy_if_fast:
            proxy_speedtest_started = time.perf_counter()
            speedtest_probes = (
                ("https://www.xiaohongshu.com/",)
                if args.restore_locked_proxy_speed_gate == "reachable"
                else DEFAULT_PROXY_SPEEDTEST_PROBES
            )
            proxy_speedtest = speedtest_runtime_proxy_status(
                proxy_status,
                min_download_kbps=float(args.proxy_min_download_kbps or DEFAULT_MIN_PROXY_DOWNLOAD_KBPS),
                timeout_seconds=float(args.proxy_speedtest_timeout_seconds or DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS),
                probes=speedtest_probes,
            )
            timings["proxy_speedtest_seconds"] = round(time.perf_counter() - proxy_speedtest_started, 3)
            current_order_matches = proxy_status_matches_order(proxy_status, resolved_order_id)
            locked_proxy_gate_passed = locked_proxy_speed_gate_passed(
                proxy_speedtest,
                mode=args.restore_locked_proxy_speed_gate,
            )
            should_assign_proxy = False
            try:
                current_proxy = _safe_proxy_candidate(parse_proxy_candidate_from_status(proxy_status))
            except Exception:
                current_proxy = {}
            proxy_assignment = {
                "requested": False,
                "success": bool(locked_proxy_gate_passed and current_order_matches),
                "reason": "current_proxy_locked_after_restore",
                "order_id": resolved_order_id,
                "current_order_matched": current_order_matches,
                "speed_gate": args.restore_locked_proxy_speed_gate,
                "speed_gate_passed": locked_proxy_gate_passed,
                "proxy": proxy_speedtest.get("proxy") or current_proxy,
            }
        if proxy_locked_after_interaction:
            should_assign_proxy = False
            if proxy_assignment is None:
                try:
                    current_proxy = _safe_proxy_candidate(parse_proxy_candidate_from_status(proxy_status))
                except Exception:
                    current_proxy = {}
                proxy_assignment = {
                    "requested": False,
                    "success": bool(proxy_speedtest.get("passes_threshold")),
                    "reason": "proxy_locked_after_prior_interaction",
                    "order_id": resolved_order_id,
                    "current_order_matched": current_order_matches,
                    "speed_gate": "threshold",
                    "proxy": proxy_speedtest.get("proxy") or current_proxy,
                }

        if should_assign_proxy:
            assign_started = time.perf_counter()
            proxy_assignment = refresh_proxy_with_registration_flow(
                runtime_target,
                args,
                proxy_status=proxy_status,
            )
            timings["proxy_registration_assign_seconds"] = round(time.perf_counter() - assign_started, 3)
            if proxy_assignment.get("success"):
                proxy_recheck_started = time.perf_counter()
                try:
                    proxy_status = query_slot_proxy_status(
                        str(runtime_target["host_ip"]),
                        int(runtime_target["api_port"]),
                    )
                except Exception as exc:  # noqa: BLE001
                    proxy_status = {"success": False, "error": str(exc)}
                timings["proxy_reconfirm_after_assign_seconds"] = round(time.perf_counter() - proxy_recheck_started, 3)
            proxy_speedtest = {}

        if not proxy_speedtest:
            proxy_speedtest_started = time.perf_counter()
            proxy_speedtest = speedtest_runtime_proxy_status(
                proxy_status,
                min_download_kbps=float(args.proxy_min_download_kbps or DEFAULT_MIN_PROXY_DOWNLOAD_KBPS),
                timeout_seconds=float(args.proxy_speedtest_timeout_seconds or DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS),
            )
            timings["proxy_speedtest_seconds"] = round(time.perf_counter() - proxy_speedtest_started, 3)
            if proxy_locked_after_interaction and proxy_assignment:
                proxy_assignment["success"] = bool(proxy_speedtest.get("passes_threshold"))
                proxy_assignment["proxy"] = proxy_speedtest.get("proxy") or proxy_assignment.get("proxy")
            if args.reuse_current_proxy_if_fast and not proxy_locked_after_interaction:
                locked_proxy_gate_passed = locked_proxy_speed_gate_passed(
                    proxy_speedtest,
                    mode=args.restore_locked_proxy_speed_gate,
                )
                if proxy_assignment:
                    proxy_assignment["success"] = bool(locked_proxy_gate_passed and current_order_matches)
                    proxy_assignment["speed_gate"] = args.restore_locked_proxy_speed_gate
                    proxy_assignment["speed_gate_passed"] = locked_proxy_gate_passed
        proxy_lock_check = current_proxy_matches_lock(proxy_status, proxy_speedtest, resume_proxy_lock)
        if proxy_locked_after_interaction and not proxy_lock_check.get("matches", True):
            payload.update(
                {
                    "status": "paused_existing_ip_changed",
                    "success": False,
                    "execution_profile": profile,
                    "own_identities": own_identities,
                    "device_context": device_context,
                    "proxy_status": proxy_status,
                    "proxy_speedtest": proxy_speedtest,
                    "proxy_assignment": proxy_assignment,
                    "proxy_lock_check": proxy_lock_check,
                    "error": "当前账号已有真实互动记录，但当前代理出口与原互动 IP 不一致；按一账号一 IP 规则暂停，禁止继续同一账号",
                    **resume_progress,
                    "timings": timings,
                    "duration_seconds": round(time.perf_counter() - started_perf, 3),
                    "finished_at": now_iso(),
                }
            )
            write_json(summary_path, payload)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 4
        if args.reuse_current_proxy_if_fast and resolved_order_id and not current_order_matches:
            payload.update(
                {
                    "status": "blocked_proxy_order_mismatch",
                    "success": False,
                    "execution_profile": profile,
                    "own_identities": own_identities,
                    "device_context": device_context,
                    "proxy_status": proxy_status,
                    "proxy_speedtest": proxy_speedtest,
                    "proxy_assignment": proxy_assignment,
                    "error": "恢复后当前代理不是目标订单代理；按一账号一 IP 规则暂停，不在同一账号中途换 IP 后继续",
                    **resume_progress,
                    "timings": timings,
                    "duration_seconds": round(time.perf_counter() - started_perf, 3),
                    "finished_at": now_iso(),
                }
            )
            write_json(summary_path, payload)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 4
        if (
            not proxy_speedtest.get("passes_threshold")
            and not proxy_locked_after_interaction
            and not args.reuse_current_proxy_if_fast
        ):
            exchange_started = time.perf_counter()
            proxy_assignment = refresh_proxy_with_registration_flow(
                runtime_target,
                args,
                proxy_status=proxy_status,
            )
            timings["proxy_registration_assign_seconds"] = round(time.perf_counter() - exchange_started, 3)
            if proxy_assignment.get("success"):
                proxy_recheck_started = time.perf_counter()
                try:
                    proxy_status = query_slot_proxy_status(
                        str(runtime_target["host_ip"]),
                        int(runtime_target["api_port"]),
                    )
                except Exception as exc:  # noqa: BLE001
                    proxy_status = {"success": False, "error": str(exc)}
                timings["proxy_reconfirm_after_assign_seconds"] = round(time.perf_counter() - proxy_recheck_started, 3)
                proxy_respeedtest_started = time.perf_counter()
                proxy_speedtest = speedtest_runtime_proxy_status(
                    proxy_status,
                    min_download_kbps=float(args.proxy_min_download_kbps or DEFAULT_MIN_PROXY_DOWNLOAD_KBPS),
                    timeout_seconds=float(args.proxy_speedtest_timeout_seconds or DEFAULT_PROXY_SPEEDTEST_TIMEOUT_SECONDS),
                )
                timings["proxy_respeedtest_after_assign_seconds"] = round(time.perf_counter() - proxy_respeedtest_started, 3)

        should_block_for_slow_proxy = (
            (not proxy_speedtest.get("passes_threshold"))
            if proxy_locked_after_interaction or not args.reuse_current_proxy_if_fast
            else not locked_proxy_gate_passed
        )
        if should_block_for_slow_proxy:
            blocked_status = "paused_existing_ip_slow" if proxy_locked_after_interaction else "blocked_slow_proxy"
            if proxy_locked_after_interaction:
                blocked_error = (
                    "当前账号此前已用该 IP 发生真实互动，已按一账号一 IP 规则暂停；"
                    f"当前代理测速未达标，最低要求 {float(args.proxy_min_download_kbps or DEFAULT_MIN_PROXY_DOWNLOAD_KBPS):.1f} KB/s，"
                    "禁止中途换 IP 后继续同一账号"
                )
            elif args.reuse_current_proxy_if_fast:
                blocked_error = (
                    "恢复后锁定代理不可达，禁止进入搜索互动；"
                    "已按一账号一 IP 规则保留当前代理，不在同一账号中途换 IP"
                )
            else:
                blocked_error = (
                    "当前代理测速未达标，禁止进入搜索互动；"
                    f"最低要求 {float(args.proxy_min_download_kbps or DEFAULT_MIN_PROXY_DOWNLOAD_KBPS):.1f} KB/s"
                )
            payload.update(
                {
                    "status": blocked_status,
                    "success": False,
                    "execution_profile": profile,
                    "own_identities": own_identities,
                    "device_context": device_context,
                    "proxy_status": proxy_status,
                    "proxy_speedtest": proxy_speedtest,
                    "proxy_assignment": proxy_assignment,
                    "error": blocked_error,
                    **resume_progress,
                    "timings": timings,
                    "duration_seconds": round(time.perf_counter() - started_perf, 3),
                    "finished_at": now_iso(),
                }
            )
            write_json(summary_path, payload)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 4

        if args.preflight_only:
            elapsed_seconds = round(time.perf_counter() - started_perf, 3)
            payload.update(
                {
                    "status": "preflight_success",
                    "success": True,
                    "execution_profile": profile,
                    "own_identities": own_identities,
                    "device_context": device_context,
                    "proxy_status": proxy_status,
                    "proxy_speedtest": proxy_speedtest,
                    "proxy_assignment": proxy_assignment,
                    "target_count": len(target_note_specs),
                    "target_note_specs": target_note_specs,
                    "resolved_specs_file": target_config.get("resolved_specs_file"),
                    "resolved_note_links": target_config.get("resolved_note_links"),
                    "comment_generation": target_config.get("comment_generation"),
                    "comment_pool": comment_pool,
                    "timings": timings,
                    "duration_seconds": elapsed_seconds,
                    "time_budget": {
                        "seconds": budget_seconds,
                        "within_budget": True if budget_seconds <= 0 else elapsed_seconds <= budget_seconds,
                        "remaining_seconds": None if budget_seconds <= 0 else round(max(0.0, budget_seconds - elapsed_seconds), 3),
                    },
                    "finished_at": now_iso(),
                }
            )
            write_json(summary_path, payload)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 0

        if deadline_timestamp and time.time() >= deadline_timestamp:
            elapsed_seconds = round(time.perf_counter() - started_perf, 3)
            payload.update(
                {
                    "status": "budget_exhausted_before_interaction",
                    "success": False,
                    "execution_profile": profile,
                    "own_identities": own_identities,
                    "device_context": device_context,
                    "proxy_status": proxy_status,
                    "proxy_speedtest": proxy_speedtest,
                    "proxy_assignment": proxy_assignment,
                    "error": "预检阶段已耗尽本次时间预算，未进入搜索互动",
                    "timings": timings,
                    "duration_seconds": elapsed_seconds,
                    "time_budget": {
                        "seconds": budget_seconds,
                        "within_budget": False,
                        "remaining_seconds": 0.0,
                    },
                    "finished_at": now_iso(),
                }
            )
            write_json(summary_path, payload)
            print(json.dumps(payload, ensure_ascii=False, indent=2))
            return 5

        search_max_scrolls = max(1, int(args.search_max_scrolls or 150))
        min_dwell_seconds = max(0.5, float(args.min_dwell_seconds or 2.0))
        max_dwell_seconds = max(min_dwell_seconds, float(args.max_dwell_seconds or min_dwell_seconds))
        min_note_swipes = max(0, int(args.min_note_swipes or 0))
        max_note_swipes = max(min_note_swipes, int(args.max_note_swipes or min_note_swipes))
        flow = build_interaction_flow(
            cloud_ip=str(runtime_target["host_ip"]),
            adb_port=int(runtime_target["adb_port"]),
            cloud_name=f"{runtime_target['cloud_name']}-{nickname or xhs_user_id or 'non-target'}",
            keyword=keyword,
            target_users=target_authors,
            target_note_title_keywords=target_note_title_keywords,
            target_note_specs=target_note_specs,
            target_notes_per_user=1,
            search_max_scrolls=search_max_scrolls,
            search_scroll_speed_factor=max(float(args.search_scroll_speed_factor or 1.0), 0.5),
            min_dwell_seconds=min_dwell_seconds,
            max_dwell_seconds=max_dwell_seconds,
            min_note_swipes=min_note_swipes,
            max_note_swipes=max_note_swipes,
            like=bool(args.like),
            collect=bool(args.collect),
            comment_pool=comment_pool,
            max_comments=len(target_note_specs) if args.comment else 0,
            run_dir=run_dir,
            follow_author=bool(args.follow_author),
            own_identities=own_identities,
            fast_action_confirm=bool(args.fast_action_confirm),
            allow_title_search_fallback=bool(args.allow_title_search_fallback),
        )
        if resume_state:
            restore_interaction_flow_task_state(flow, resume_state)

        prepare_started = time.perf_counter()
        prepare_interaction_session(flow)
        timings["prepare_search_session_seconds"] = round(time.perf_counter() - prepare_started, 3)

        interaction_started = time.perf_counter()
        result = run_probe_style_iteration(
            flow,
            iteration_index=1,
            target_notes_per_user=1,
            search_max_scrolls=search_max_scrolls,
            min_dwell_seconds=min_dwell_seconds,
            max_dwell_seconds=max_dwell_seconds,
            min_note_swipes=min_note_swipes,
            max_note_swipes=max_note_swipes,
            like=bool(args.like),
            collect=bool(args.collect),
            allow_comment=bool(args.comment),
            allow_follow_author=bool(args.follow_author),
            deadline_timestamp=deadline_timestamp or (time.time() + 35 * 60),
        )
        timings["interaction_iteration_seconds"] = round(time.perf_counter() - interaction_started, 3)

        completed_all_targets = flow._all_search_requirements_completed()
        remaining_spec_keys = flow._remaining_target_spec_keys()
        remaining_titles = flow._remaining_target_titles()
        interaction_summary = flow.recorder.finish_run(
            success=completed_all_targets,
            error=None if completed_all_targets else f"仍有未完成目标: {remaining_titles}",
            extra={
                "adb_device": flow.config.adb_device,
                "cloud_name": flow.config.cloud_name,
                "keyword": flow.config.keyword,
                "execution_profile": profile,
                "device_context": device_context,
                "proxy_status": proxy_status,
                "proxy_assignment": proxy_assignment,
                "processed_target_counts": flow.target_processed_counts,
                "processed_target_title_counts": flow.target_title_processed_counts,
                "processed_target_spec_counts": flow.target_spec_processed_counts,
                "completed_all_targets": completed_all_targets,
                "remaining_target_users": flow._remaining_target_users(),
                "remaining_target_title_keywords": remaining_titles,
                "remaining_target_spec_keys": remaining_spec_keys,
                "comments_sent_count": flow.comments_sent_count,
                "iteration_result": result,
            },
        )

        elapsed_seconds = round(time.perf_counter() - started_perf, 3)
        within_budget = True if budget_seconds <= 0 else elapsed_seconds <= budget_seconds
        payload.update(
            {
                "status": "success" if completed_all_targets else "incomplete",
                "success": completed_all_targets,
                "execution_profile": profile,
                "own_identities": own_identities,
                "device_context": device_context,
                "proxy_status": proxy_status,
                "proxy_speedtest": proxy_speedtest,
                "proxy_assignment": proxy_assignment,
                "target_count": len(target_note_specs),
                "target_note_specs": target_note_specs,
                "resolved_specs_file": target_config.get("resolved_specs_file"),
                "resolved_note_links": target_config.get("resolved_note_links"),
                "comment_generation": target_config.get("comment_generation"),
                "comment_pool": comment_pool,
                "timings": timings,
                "duration_seconds": elapsed_seconds,
                "time_budget": {
                    "seconds": budget_seconds,
                    "within_budget": within_budget,
                    "remaining_seconds": None if budget_seconds <= 0 else round(max(0.0, budget_seconds - elapsed_seconds), 3),
                    "deadline_reached": bool(result.get("deadline_reached")),
                },
                "finished_at": now_iso(),
                "interaction_result": result,
                "interaction_summary_file": interaction_summary.get("summary_file_path"),
                "interaction_log_file": interaction_summary.get("log_file_path"),
                "processed_target_counts": flow.target_processed_counts,
                "processed_target_title_counts": flow.target_title_processed_counts,
                "processed_target_spec_counts": flow.target_spec_processed_counts,
                "remaining_target_users": flow._remaining_target_users(),
                "remaining_target_title_keywords": remaining_titles,
                "remaining_target_spec_keys": remaining_spec_keys,
                "comments_sent_count": flow.comments_sent_count,
            }
        )
        write_json(summary_path, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if completed_all_targets else 2
    except Exception as exc:  # noqa: BLE001
        payload.update(
            {
                "status": "error",
                "success": False,
                "error": str(exc),
                "traceback": traceback.format_exc(),
                "timings": timings,
                "duration_seconds": round(time.perf_counter() - started_perf, 3),
                "finished_at": now_iso(),
            }
        )
        write_json(summary_path, payload)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
