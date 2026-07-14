"""
批量操作 API 端点。
当前重点完善批量注册链路与注册步骤明细查询。
"""
from __future__ import annotations

import asyncio
import json
import random
import re
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import AsyncSessionLocal, get_db
from app.models.device import DeviceStatus
from app.services.batch_register_service import BatchRegisterService, run_batch_register_task
from app.services.cache_service import cache_service
from app.services.device_manager import DeviceManager
from app.services.register_slot_binding_service import collect_register_slot_bindings
from app.services.slot_runtime_service import SlotRuntimeService
from app.services.sms_provider import (
    get_xhs_sms_catalog,
    normalize_xhs_sms_country,
    resolve_sms_provider,
)
from app.services.published_tracking_service import ensure_target_note_links_tracked
from app.services.xhs_publish_defaults import (
    DEFAULT_PUBLISH_ALBUM_NAME,
    DEFAULT_PUBLISH_REMOTE_ALBUM_DIR,
)
from app.services.xhs_registration_observability import get_registration_flow_steps
from app.api.v1.nurturing import _ensure_ai_comments_confirmed, _ensure_target_links_have_keywords

router = APIRouter()
settings = get_settings()
PROJECT_ROOT = Path(__file__).resolve().parents[4]
RUN_LOGS_DIR = (PROJECT_ROOT / "run-logs").resolve()
BATCH_REGISTER_ASSET_ROOT = RUN_LOGS_DIR / "batch-register-assets"
BATCH_REGISTER_ASSET_ROOT.mkdir(parents=True, exist_ok=True)
CAPTCHA_AI_SETTINGS_FILE = RUN_LOGS_DIR / "settings" / "register_captcha_ai.json"
DEFAULT_LOCAL_CAPTCHA_AI_URL = "http://127.0.0.1:18081/solve"
DEFAULT_JSHOOK_COMMAND = str((PROJECT_ROOT / "jshook").resolve())
REGISTER_STANDARD_CONFIG_FILE = PROJECT_ROOT / "configs" / "xhs_register_backup_standard.json"
STANDARD_PROFILE_KEYWORD_TEXT = "生活日常,家居,苏州,美食,通勤,周末"
LEGACY_PROFILE_KEYWORD_TEXT = "家居,园林,苏州,豪宅"
WEBSITE_REGISTER_STANDARD_PIPELINE_KEYS = (
    "proxy_max_latency_seconds",
    "proxy_min_download_kbps",
    "proxy_preferred_max_latency_seconds",
    "proxy_preferred_min_download_kbps",
    "proxy_test_timeout_seconds",
    "allow_proxy_fallback_without_speedtest",
    "proxy_selection_attempts",
    "proxy_selection_retry_delay_seconds",
    "proxy_speedtest_retry_limit",
    "proxy_same_ip_retest_attempts",
    "proxy_auto_exchange_on_speedtest_failure",
    "proxy_reuse_live_exchange_on_speedtest_failure",
    "verify_cloud_proxy_binding_after_apply",
    "exclude_aliyun_proxy_candidates",
    "proxy_xhs_failure_cooldown_seconds",
    "require_location_sync",
    "proxy_warmup_seconds",
    "benfuip_live_exchange",
    "benfuip_exchange_min_interval_seconds",
    "proxy_relax_after_speedtest_failures",
    "proxy_relaxed_max_latency_seconds",
    "proxy_relaxed_min_download_kbps",
    "exclude_proxy_ips",
    "post_proxy_device_ready_timeout_seconds",
    "post_proxy_device_ready_check_interval_seconds",
    "post_proxy_device_ready_stable_checks",
    "proxy_api_ready_timeout_seconds",
    "proxy_api_ready_stable_checks",
    "proxy_api_settle_seconds",
    "proxy_apply_attempts",
    "proxy_apply_retry_delay_seconds",
    "dynamic_single_switch_model_selection",
    "exclude_foldable_samsung_models",
    "enforce_same_resolution_samsung_models",
    "single_switch_alternate_local_models",
    "same_resolution_samsung_models",
    "prevent_same_model_switch",
    "probe_current_model_before_switch",
)
REGISTER_REQUEST_PROXY_QUALITY_OVERRIDE_KEYS = (
    "proxy_max_latency_seconds",
    "proxy_min_download_kbps",
    "proxy_preferred_max_latency_seconds",
    "proxy_preferred_min_download_kbps",
    "proxy_test_timeout_seconds",
    "proxy_selection_attempts",
    "proxy_selection_retry_delay_seconds",
    "proxy_speedtest_retry_limit",
    "proxy_same_ip_retest_attempts",
    "proxy_relax_after_speedtest_failures",
    "proxy_relaxed_max_latency_seconds",
    "proxy_relaxed_min_download_kbps",
)
DEFAULT_PROXY_TARGET_REGIONS: List[str] = []
BENFU_CITY_CATALOG_FILE = RUN_LOGS_DIR / "benfuip_city_catalog.json"
REGISTER_STANDARD_CONFIG_BACKUP_PREFIX = "xhs_register_backup_standard.before_sms_settings"
DEFAULT_PROXY_CITY_OPTIONS: Dict[str, List[str]] = {
    "江苏省": ["南京", "苏州", "张家港", "太仓", "虎丘", "相城"],
    "浙江省": ["杭州", "舟山"],
    "河北省": ["石家庄"],
    "安徽省": ["合肥", "芜湖"],
    "湖北省": ["武汉"],
    "广东省": ["佛山"],
    "广西壮族自治区": ["南宁"],
    "陕西省": ["西安"],
    "福建省": ["福州"],
    "河南省": ["郑州"],
    "辽宁省": ["辽阳"],
    "甘肃省": ["庆阳"],
    "宁夏回族自治区": ["中卫"],
    "内蒙古自治区": ["乌兰察布"],
}
CITY_TO_PROXY_REGION = {
    city: region
    for region, cities in DEFAULT_PROXY_CITY_OPTIONS.items()
    for city in cities
}


def _safe_filename(name: str) -> str:
    normalized = re.sub(r"[^0-9A-Za-z._-]+", "-", str(name or "").strip()).strip("-._")
    return normalized or "asset"


def _build_asset_public_url(path: Path) -> str:
    relative = path.resolve().relative_to(RUN_LOGS_DIR)
    return f"/message-assets/{relative.as_posix()}"


def _serialize_datetime(value) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return datetime.fromisoformat(text.replace(" ", "T")).isoformat()
        except Exception:
            return text
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            return str(value)
    return str(value)


def _parse_progress_payload(value):
    if not value:
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return value


def _parse_json_object(value) -> dict:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _ensure_post_register_nurture_ai_comments_confirmed(config: Dict[str, Any]) -> None:
    defaults = config.get("defaults") if isinstance(config.get("defaults"), dict) else {}
    default_nurture = defaults.get("post_register_nurture") if isinstance(defaults.get("post_register_nurture"), dict) else None
    if default_nurture and default_nurture.get("enabled") is not False:
        _ensure_target_links_have_keywords(default_nurture)
        _ensure_ai_comments_confirmed(default_nurture)
    for account in config.get("accounts") or []:
        if not isinstance(account, dict):
            continue
        nurture = account.get("nurture") if isinstance(account.get("nurture"), dict) else None
        if nurture and nurture.get("enabled") is not False:
            _ensure_target_links_have_keywords(nurture)
            _ensure_ai_comments_confirmed(nurture)


def _target_note_urls_from_specs(plan: Dict[str, Any]) -> List[str]:
    urls: List[str] = []

    def add_spec(raw: Any) -> None:
        if not isinstance(raw, dict):
            return
        for key in ("source_url", "note_url", "url"):
            value = str(raw.get(key) or "").strip()
            if value and value not in urls:
                urls.append(value)

    for spec in plan.get("target_note_specs") or []:
        add_spec(spec)
    for task in plan.get("search_tasks") or []:
        if not isinstance(task, dict):
            continue
        for spec in task.get("target_note_specs") or []:
            add_spec(spec)
    return urls


async def _hydrate_post_register_nurture_targets(config: Dict[str, Any]) -> Dict[str, Any]:
    from app.services.batch_nurture_service import BatchNurtureService

    normalized = deepcopy(config or {})

    async def hydrate_plan(plan: Any) -> Any:
        if not isinstance(plan, dict) or plan.get("enabled") is False:
            return plan
        payload = dict(plan)
        has_target_notes = bool(
            payload.get("target_note_urls")
            or payload.get("target_notes_text")
            or payload.get("target_note_specs")
            or any(
                isinstance(task, dict) and task.get("target_note_specs")
                for task in (payload.get("search_tasks") or [])
            )
        )
        if not has_target_notes:
            return payload
        if not payload.get("target_note_urls"):
            payload["target_note_urls"] = _target_note_urls_from_specs(payload)
        payload.setdefault("preserve_search_tasks", True)
        payload.setdefault("merge_same_keyword_targets", False)
        return await BatchNurtureService._hydrate_target_note_config(payload)

    defaults = normalized.get("defaults") if isinstance(normalized.get("defaults"), dict) else {}
    if isinstance(defaults.get("post_register_nurture"), dict):
        defaults["post_register_nurture"] = await hydrate_plan(defaults.get("post_register_nurture"))
        normalized["defaults"] = defaults
    for account in normalized.get("accounts") or []:
        if isinstance(account, dict) and isinstance(account.get("nurture"), dict):
            account["nurture"] = await hydrate_plan(account.get("nurture"))
    return normalized


def _load_register_standard_sms_defaults() -> Dict[str, str]:
    provider = "grizzly_sms"
    country = "netherlands"
    try:
        payload = json.loads(REGISTER_STANDARD_CONFIG_FILE.read_text(encoding="utf-8"))
        if isinstance(payload, dict):
            pipeline = payload.get("pipeline") if isinstance(payload.get("pipeline"), dict) else {}
            provider = str(
                pipeline.get("sms_provider")
                or pipeline.get("sms_platform")
                or payload.get("sms_provider")
                or payload.get("sms_platform")
                or provider
            ).strip() or provider
            country = str(
                pipeline.get("sms_country")
                or payload.get("sms_country")
                or country
            ).strip() or country
    except Exception as exc:
        logger.warning(f"读取标准注册配置接码国家失败，使用内置默认值: {exc}")

    normalized_provider = resolve_sms_provider(provider)
    return {
        "sms_platform": normalized_provider,
        "sms_provider": normalized_provider,
        "sms_country": normalize_xhs_sms_country(country, normalized_provider),
    }


def _load_register_standard_pipeline_defaults() -> Dict[str, Any]:
    try:
        payload = json.loads(REGISTER_STANDARD_CONFIG_FILE.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning(f"读取标准注册配置失败，网站注册使用内置固定默认值: {exc}")
        return {}
    if not isinstance(payload, dict):
        return {}
    pipeline = payload.get("pipeline")
    return dict(pipeline) if isinstance(pipeline, dict) else {}


def _save_register_standard_sms_defaults(provider: Optional[str], country: Optional[str]) -> Dict[str, str]:
    normalized_provider = resolve_sms_provider(provider)
    normalized_country = normalize_xhs_sms_country(country, normalized_provider)
    try:
        payload = json.loads(REGISTER_STANDARD_CONFIG_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        payload = {}
    except Exception as exc:
        raise RuntimeError(f"读取标准注册配置失败: {exc}") from exc
    if not isinstance(payload, dict):
        payload = {}
    pipeline = payload.get("pipeline")
    if not isinstance(pipeline, dict):
        pipeline = {}
        payload["pipeline"] = pipeline

    changed = (
        str(pipeline.get("sms_provider") or pipeline.get("sms_platform") or "").strip() != normalized_provider
        or str(pipeline.get("sms_country") or "").strip() != normalized_country
    )
    pipeline["sms_provider"] = normalized_provider
    pipeline["sms_country"] = normalized_country
    pipeline.pop("sms_platform", None)

    REGISTER_STANDARD_CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    if changed and REGISTER_STANDARD_CONFIG_FILE.exists():
        backup_path = REGISTER_STANDARD_CONFIG_FILE.with_name(
            f"{REGISTER_STANDARD_CONFIG_BACKUP_PREFIX}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
        )
        backup_path.write_text(REGISTER_STANDARD_CONFIG_FILE.read_text(encoding="utf-8"), encoding="utf-8")
    REGISTER_STANDARD_CONFIG_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return {
        "sms_platform": normalized_provider,
        "sms_provider": normalized_provider,
        "sms_country": normalized_country,
    }


def _request_field_names(request: BaseModel) -> set[str]:
    fields = getattr(request, "model_fields_set", None)
    if fields is None:
        fields = getattr(request, "__fields_set__", set())
    return set(fields or set())


def _resolve_register_request_sms(request: "BatchRegisterRequest") -> Dict[str, str]:
    defaults = _load_register_standard_sms_defaults()
    fields = _request_field_names(request)
    provider = (
        request.sms_platform
        if "sms_platform" in fields
        else defaults["sms_platform"]
    )
    normalized_provider = resolve_sms_provider(provider)
    country = (
        request.sms_country
        if "sms_country" in fields
        else defaults["sms_country"]
    )
    return {
        "sms_platform": normalized_provider,
        "sms_provider": normalized_provider,
        "sms_country": normalize_xhs_sms_country(country, normalized_provider),
    }


def _clean_proxy_city_label(value: Any) -> str:
    text_value = str(value or '').strip()
    if not text_value:
        return ''
    for city in CITY_TO_PROXY_REGION:
        if city and city in text_value:
            return city
    return text_value


def _build_proxy_region_options() -> Dict[str, Any]:
    region_map: Dict[str, Dict[str, Dict[str, Any]]] = {
        region: {
            city: {
                'value': city,
                'label': city,
                'cityid': None,
            }
            for city in cities
        }
        for region, cities in DEFAULT_PROXY_CITY_OPTIONS.items()
    }

    try:
        payload = json.loads(BENFU_CITY_CATALOG_FILE.read_text(encoding='utf-8'))
        items = payload.get('items') if isinstance(payload, dict) else payload
    except Exception:
        items = []

    for item in items or []:
        if not isinstance(item, dict):
            continue
        raw_city = item.get('provider_city_label') or item.get('cityname') or item.get('provider_city')
        city_label = _clean_proxy_city_label(raw_city)
        if not city_label:
            continue
        region = str(item.get('provider_region') or '').strip() or CITY_TO_PROXY_REGION.get(city_label, '')
        if not region:
            continue
        cityid = item.get('cityid')
        try:
            normalized_cityid = int(cityid) if cityid not in (None, '') else None
        except Exception:
            normalized_cityid = None
        region_map.setdefault(region, {})
        region_map[region][city_label] = {
            'value': city_label,
            'label': city_label,
            'cityid': normalized_cityid,
            'provider_city': str(item.get('provider_city') or item.get('cityname') or '').strip(),
        }

    province_options = [
        {'value': region, 'label': region}
        for region in sorted(region_map.keys())
    ]
    city_options_by_region = {
        region: sorted(cities.values(), key=lambda row: str(row.get('label') or ''))
        for region, cities in region_map.items()
    }
    return {
        'province_options': province_options,
        'city_options_by_region': city_options_by_region,
    }


def _default_captcha_ai_settings() -> Dict[str, Any]:
    return {
        'captcha_solver': 'jshook',
        'jshook_command': settings.XHS_JSHOOK_COMMAND or DEFAULT_JSHOOK_COMMAND,
        'jshook_url': settings.XHS_JSHOOK_URL or '',
        'captcha_ai_url': settings.XHS_CAPTCHA_AI_URL or DEFAULT_LOCAL_CAPTCHA_AI_URL,
        'captcha_ai_api_key': settings.XHS_CAPTCHA_AI_API_KEY or '',
        'captcha_ai_timeout_seconds': float(getattr(settings, 'XHS_CAPTCHA_AI_TIMEOUT_SECONDS', 30.0) or 30.0),
        'captcha_ai_prefer': True,
        'captcha_upstream_base_url': settings.XHS_CAPTCHA_UPSTREAM_BASE_URL or '',
        'captcha_upstream_api_key': settings.XHS_CAPTCHA_UPSTREAM_API_KEY or '',
        'captcha_upstream_model': settings.XHS_CAPTCHA_AI_OPENAI_MODEL or 'gpt-5.4-mini',
        'captcha_upstream_model_candidates': settings.XHS_CAPTCHA_AI_OPENAI_MODEL_CANDIDATES or '',
        'captcha_upstream_attempts': int(getattr(settings, 'XHS_CAPTCHA_AI_OPENAI_ATTEMPTS', 2) or 2),
    }


def _sanitize_captcha_ai_settings(payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    defaults = _default_captcha_ai_settings()
    data = {**defaults, **dict(payload or {})}
    data['captcha_solver'] = 'jshook'
    data['jshook_command'] = str(data.get('jshook_command') or defaults['jshook_command'] or DEFAULT_JSHOOK_COMMAND).strip()
    data['jshook_url'] = str(data.get('jshook_url') or '').strip()
    data['captcha_ai_url'] = str(data.get('captcha_ai_url') or defaults['captcha_ai_url'] or DEFAULT_LOCAL_CAPTCHA_AI_URL).strip()
    data['captcha_ai_api_key'] = str(data.get('captcha_ai_api_key') or '').strip()
    try:
        data['captcha_ai_timeout_seconds'] = float(data.get('captcha_ai_timeout_seconds') or defaults['captcha_ai_timeout_seconds'] or 30.0)
    except Exception:
        data['captcha_ai_timeout_seconds'] = float(defaults['captcha_ai_timeout_seconds'] or 30.0)
    data['captcha_ai_prefer'] = True if data.get('captcha_ai_prefer') is not False else False
    data['captcha_upstream_base_url'] = str(data.get('captcha_upstream_base_url') or defaults['captcha_upstream_base_url'] or '').strip()
    data['captcha_upstream_api_key'] = str(data.get('captcha_upstream_api_key') or '').strip()
    data['captcha_upstream_model'] = str(data.get('captcha_upstream_model') or defaults['captcha_upstream_model'] or 'gpt-5.4-mini').strip()
    data['captcha_upstream_model_candidates'] = str(
        data.get('captcha_upstream_model_candidates')
        or defaults['captcha_upstream_model_candidates']
        or data['captcha_upstream_model']
    ).strip()
    try:
        data['captcha_upstream_attempts'] = max(1, int(data.get('captcha_upstream_attempts') or defaults['captcha_upstream_attempts'] or 2))
    except Exception:
        data['captcha_upstream_attempts'] = int(defaults['captcha_upstream_attempts'] or 2)
    return data


def _load_captcha_ai_settings() -> Dict[str, Any]:
    defaults = _default_captcha_ai_settings()
    if not CAPTCHA_AI_SETTINGS_FILE.exists():
        return defaults
    try:
        payload = json.loads(CAPTCHA_AI_SETTINGS_FILE.read_text(encoding='utf-8'))
    except Exception:
        return defaults
    if not isinstance(payload, dict):
        return defaults
    return _sanitize_captcha_ai_settings(payload)


def _save_captcha_ai_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    merged_payload = dict(payload or {})
    current = _load_captcha_ai_settings()
    for key in ('captcha_ai_api_key', 'captcha_upstream_api_key'):
        if key in merged_payload and not str(merged_payload.get(key) or '').strip():
            merged_payload[key] = current.get(key) or ''
    normalized = _sanitize_captcha_ai_settings(merged_payload)
    CAPTCHA_AI_SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    CAPTCHA_AI_SETTINGS_FILE.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding='utf-8')
    return normalized


def _mask_secret_preview(value: Any) -> str:
    text = str(value or '').strip()
    if not text:
        return ''
    if len(text) <= 8:
        return '***'
    return f"{text[:3]}***{text[-2:]}"


def _public_captcha_ai_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    public = dict(payload or {})
    for key in ('captcha_ai_api_key', 'captcha_upstream_api_key'):
        value = str(public.get(key) or '').strip()
        public[f'{key}_set'] = bool(value)
        public[f'{key}_preview'] = _mask_secret_preview(value)
        public[key] = ''
    return public


def _positive_int_list(values: Any) -> List[int]:
    if not isinstance(values, (list, tuple, set)):
        values = [values] if values not in (None, '') else []
    result: List[int] = []
    for value in values:
        try:
            number = int(value)
        except Exception:
            continue
        if number > 0 and number not in result:
            result.append(number)
    return result


def _register_binding_by_slot(bindings: List[Dict[str, Any]]) -> Dict[int, Dict[str, Any]]:
    by_slot: Dict[int, Dict[str, Any]] = {}
    for item in bindings:
        if not isinstance(item, dict):
            continue
        try:
            slot = int(item.get('slot') or item.get('target_index') or 0)
        except Exception:
            slot = 0
        if slot <= 0 or slot in by_slot:
            continue
        by_slot[slot] = dict(item)
    return by_slot


def _request_slot_bindings(config: Dict[str, Any]) -> List[Dict[str, Any]]:
    fresh_cloud = dict(config.get('fresh_cloud') or {})
    rows = fresh_cloud.get('slot_bindings')
    if not isinstance(rows, list):
        return []
    normalized: List[Dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        try:
            slot = int(item.get('slot') or item.get('target_index') or 0)
        except Exception:
            slot = 0
        if slot <= 0:
            continue
        binding = dict(item)
        binding['slot'] = slot
        normalized.append(binding)
    return normalized


def _binding_host(binding: Dict[str, Any]) -> str:
    return str(binding.get('host_ip') or binding.get('device_ip') or '').strip()


def _slot_local_index(binding: Dict[str, Any], slot: int) -> int:
    try:
        value = int(binding.get('local_index') or binding.get('index_num') or 0)
    except Exception:
        value = 0
    if value > 0:
        return value
    try:
        api_port = int(binding.get('api_port') or 0)
    except Exception:
        api_port = 0
    if api_port >= 30001:
        return ((api_port - 30001) // 100) + 1
    return ((slot - 1) % 7) + 1


def _expected_runtime_ports(local_index: int) -> tuple[int, int]:
    base = 30000 + ((max(int(local_index), 1) - 1) * 100)
    return base, base + 1


def _binding_requires_proxy_order(binding: Dict[str, Any]) -> bool:
    if bool(binding.get('needs_order_id')):
        return True
    order_id = str(binding.get('order_id') or '').strip()
    return not order_id or order_id == '0'


def _binding_order_conflict_message(binding: Dict[str, Any]) -> str:
    conflict = binding.get('order_conflict') if isinstance(binding, dict) else None
    if not isinstance(conflict, dict):
        return ''
    message = str(conflict.get('message') or '').strip()
    if message:
        return message
    order_id = str(conflict.get('order_id') or binding.get('order_id') or '').strip()
    conflict_slots = _positive_int_list(conflict.get('conflict_slots'))
    if order_id and conflict_slots:
        return f"IP订单 {order_id} 同时绑定坑位 {','.join(str(slot) for slot in conflict_slots)}，已禁止用于注册以避免互相换 IP"
    if order_id:
        return f"IP订单 {order_id} 存在重复绑定，已禁止用于注册以避免互相换 IP"
    return 'IP订单存在重复绑定，已禁止用于注册以避免互相换 IP'


def _binding_is_register_available(binding: Dict[str, Any]) -> bool:
    return (
        _binding_has_register_endpoint(binding)
        and not _binding_requires_proxy_order(binding)
        and not _binding_order_conflict_message(binding)
    )


def _binding_has_register_endpoint(binding: Dict[str, Any]) -> bool:
    if not _binding_host(binding):
        return False
    try:
        adb_port = int(binding.get('adb_port') or 0)
    except Exception:
        adb_port = 0
    try:
        api_port = int(binding.get('api_port') or 0)
    except Exception:
        api_port = 0
    return adb_port > 0 and api_port > 0


def _binding_is_register_selectable(binding: Dict[str, Any]) -> bool:
    return _binding_has_register_endpoint(binding) and not _binding_order_conflict_message(binding)


def _find_binding_slot_by_host_local(
    *,
    host_ip: str,
    local_index: Any,
    binding_by_slot: Dict[int, Dict[str, Any]],
) -> Optional[int]:
    host_ip = str(host_ip or '').strip()
    try:
        local_index_int = int(local_index or 0)
    except Exception:
        local_index_int = 0
    if not host_ip or local_index_int <= 0:
        return None
    for slot, binding in binding_by_slot.items():
        if _binding_host(binding) != host_ip:
            continue
        if _slot_local_index(binding, slot) == local_index_int:
            return slot
    return None


def _merge_register_slot_binding(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if value in (None, ''):
            continue
        if key == 'order_id' and str(value or '').strip() in {'', '0'}:
            continue
        merged[key] = value
    merged['needs_order_id'] = _binding_requires_proxy_order(merged)
    merged['register_available'] = _binding_is_register_available(merged)
    return merged


async def _runtime_register_bindings_by_slot(
    db: AsyncSession,
    *,
    configured_bindings: Optional[List[Dict[str, Any]]] = None,
    sync_before: bool = True,
) -> Dict[int, Dict[str, Any]]:
    configured_rows = configured_bindings if configured_bindings is not None else collect_register_slot_bindings()
    configured_by_slot = _register_binding_by_slot(configured_rows)
    configured_by_host_local: Dict[tuple[str, int], Dict[str, Any]] = {}
    used_slots = set(configured_by_slot)
    for slot, binding in configured_by_slot.items():
        host_ip = _binding_host(binding)
        local_index = _slot_local_index(binding, slot)
        if host_ip and local_index > 0:
            configured_by_host_local[(host_ip, local_index)] = binding

    try:
        rows = await SlotRuntimeService.list_slots(db, sync_before=sync_before)
    except Exception as exc:
        logger.warning("网站备份注册同步运行坑位失败，继续使用静态配置: {}", exc)
        return dict(configured_by_slot)

    bindings_by_slot: Dict[int, Dict[str, Any]] = dict(configured_by_slot)
    next_slot = max(used_slots or {0}) + 1
    sorted_rows = sorted(
        [row for row in rows if isinstance(row, dict)],
        key=lambda row: (
            str(row.get('host_ip') or ''),
            int(row.get('local_index') or row.get('index_num') or 0),
        ),
    )
    for row in sorted_rows:
        host_ip = str(row.get('host_ip') or '').strip()
        try:
            local_index = int(row.get('local_index') or row.get('index_num') or 0)
        except Exception:
            local_index = 0
        if not host_ip or local_index <= 0:
            continue

        configured = configured_by_host_local.get((host_ip, local_index))
        if configured:
            try:
                slot = int(configured.get('slot') or configured.get('target_index') or 0)
            except Exception:
                slot = 0
        else:
            try:
                slot = int(row.get('target_index') or 0)
            except Exception:
                slot = 0
            if slot <= 0 or slot in used_slots:
                while next_slot in used_slots:
                    next_slot += 1
                slot = next_slot
                used_slots.add(slot)
                next_slot += 1
            else:
                used_slots.add(slot)

        active_cloud = row.get('active_cloud') if isinstance(row.get('active_cloud'), dict) else {}
        expected_adb_port, expected_api_port = _expected_runtime_ports(local_index)
        cloud_name = str(
            active_cloud.get('cloud_name')
            or (configured or {}).get('device_name')
            or f'xhs-regbackup-slot{local_index}'
        ).strip()
        runtime_binding = {
            'slot': slot,
            'target_index': slot,
            'local_index': local_index,
            'name': str((configured or {}).get('name') or f'{host_ip}-slot-{local_index}').strip(),
            'device_name': cloud_name,
            'device_ip': host_ip,
            'host_ip': host_ip,
            'host_api_url': str((configured or {}).get('host_api_url') or f'http://{host_ip}:8000').strip(),
            'api_port': active_cloud.get('api_port') or (configured or {}).get('api_port') or expected_api_port,
            'adb_port': active_cloud.get('adb_port') or (configured or {}).get('adb_port') or expected_adb_port,
            'api_version': str((configured or {}).get('api_version') or 'v3').strip() or 'v3',
            'ensure_running': bool((configured or {}).get('ensure_running', True)),
            'source': str((configured or {}).get('source') or 'runtime_scan').strip(),
            'runtime_status': str(active_cloud.get('status') or row.get('last_sync_status') or '').strip(),
            'last_sync_status': str(row.get('last_sync_status') or '').strip(),
        }
        if configured and configured.get('order_id') not in (None, '', 0):
            runtime_binding['order_id'] = configured.get('order_id')
        else:
            runtime_binding['order_id'] = 0
        bindings_by_slot[slot] = _merge_register_slot_binding(configured or {}, runtime_binding)

    return {slot: bindings_by_slot[slot] for slot in sorted(bindings_by_slot)}


async def _runtime_binding_overrides_by_slot(db: AsyncSession) -> Dict[int, Dict[str, Any]]:
    try:
        bindings = await _runtime_register_bindings_by_slot(db, sync_before=True)
    except Exception as exc:
        logger.warning("网站备份注册同步运行坑位失败，继续使用静态配置: {}", exc)
        return {}
    return bindings


def _target_indexes_from_register_config(config: Dict[str, Any]) -> List[int]:
    fresh_cloud = dict(config.get('fresh_cloud') or {})
    indexes = _positive_int_list(fresh_cloud.get('target_indexes'))
    for account in config.get('accounts') or []:
        if not isinstance(account, dict):
            continue
        indexes.extend(
            slot
            for slot in _positive_int_list(account.get('target_index'))
            if slot not in indexes
        )
    return indexes


async def _load_busy_register_target_indexes(
    db: AsyncSession,
    allowed_slots: set[int],
    *,
    binding_by_slot: Optional[Dict[int, Dict[str, Any]]] = None,
) -> set[int]:
    if not allowed_slots:
        return set()
    host_local_to_slot: Dict[tuple[str, int], int] = {}
    for slot, binding in (binding_by_slot or {}).items():
        host_ip = _binding_host(binding)
        local_index = _slot_local_index(binding, slot)
        if host_ip and local_index > 0:
            host_local_to_slot[(host_ip, local_index)] = int(slot)

    result = await db.execute(
        text(
            """
            SELECT config
            FROM batch_tasks
            WHERE task_type = 'register'
              AND status IN ('pending', 'running')
            """
        )
    )
    busy_slots: set[int] = set()
    for row in result.fetchall():
        config = _parse_json_object(row[0])
        if str(config.get('workflow_mode') or '').strip().lower() not in {'fresh_cloud', 'existing_devices'}:
            continue
        for slot in _target_indexes_from_register_config(config):
            if slot in allowed_slots:
                busy_slots.add(slot)

    runtime_result = await db.execute(
        text(
            """
            SELECT d.remark, d.tags
            FROM task_progress tp
            JOIN batch_tasks bt ON bt.id = tp.task_id
            JOIN devices d ON d.id = tp.device_id
            WHERE bt.status IN ('pending', 'running')
              AND tp.status IN ('pending', 'running')
              AND tp.device_id IS NOT NULL
        """
        )
    )
    for remark, tags in runtime_result.fetchall():
        for slot in _target_indexes_from_device_runtime(
            remark=remark,
            tags=tags,
            host_local_to_slot=host_local_to_slot,
        ):
            if slot in allowed_slots:
                busy_slots.add(slot)

    return busy_slots


def _target_indexes_from_device_runtime(
    *,
    remark: Optional[str] = None,
    tags: Any = None,
    host_local_to_slot: Optional[Dict[tuple[str, int], int]] = None,
) -> List[int]:
    tag_data = _parse_json_object(tags)
    indexes: List[int] = []

    def add(value: Any) -> None:
        for slot in _positive_int_list(value):
            if slot not in indexes:
                indexes.append(slot)

    for key in ('target_index', 'virtual_target_index'):
        add(tag_data.get(key))

    remark_text = str(remark or '')
    for pattern in (r'(?:virtual_)?target_index=(\d+)', r'坑位\s*(\d+)'):
        for match in re.finditer(pattern, remark_text, flags=re.IGNORECASE):
            add(match.group(1))

    host_ip = str(
        tag_data.get('host_ip')
        or tag_data.get('device_ip')
        or tag_data.get('runtime_host_ip')
        or ''
    ).strip()
    if not host_ip:
        match = re.search(r'host_api_url=https?://([^:/;\s]+)', remark_text)
        if match:
            host_ip = str(match.group(1) or '').strip()
    local_indexes: List[int] = []
    for key in ('local_target_index', 'local_index', 'index_num', 'slot_index', 'current_slot_index'):
        for local_index in _positive_int_list(tag_data.get(key)):
            if local_index not in local_indexes:
                local_indexes.append(local_index)
    for pattern in (r'local_target_index=(\d+)', r'slot[_ -]?index=(\d+)'):
        for match in re.finditer(pattern, remark_text, flags=re.IGNORECASE):
            for local_index in _positive_int_list(match.group(1)):
                if local_index not in local_indexes:
                    local_indexes.append(local_index)

    if host_ip and local_indexes and host_local_to_slot:
        for local_index in local_indexes:
            mapped_slot = host_local_to_slot.get((host_ip, local_index))
            if mapped_slot and mapped_slot not in indexes:
                indexes.append(mapped_slot)

    return indexes


async def _target_indexes_from_running_account_tasks(
    db: AsyncSession,
    *,
    allowed_slots: set[int],
    binding_by_slot: Optional[Dict[int, Dict[str, Any]]] = None,
) -> set[int]:
    if not allowed_slots:
        return set()
    host_local_to_slot: Dict[tuple[str, int], int] = {}
    for slot, binding in (binding_by_slot or {}).items():
        host_ip = _binding_host(binding)
        local_index = _slot_local_index(binding, slot)
        if host_ip and local_index > 0:
            host_local_to_slot[(host_ip, local_index)] = int(slot)
    if not host_local_to_slot:
        return set()

    result = await db.execute(
        text(
            """
            SELECT s.host_ip, s.index_num
            FROM task_progress tp
            JOIN batch_tasks bt ON bt.id = tp.task_id
            JOIN accounts a ON a.id = tp.account_id
            LEFT JOIN slots s ON s.id = a.last_runtime_slot_id
            WHERE bt.status IN ('pending', 'running')
              AND bt.task_type IN ('publish', 'nurture')
              AND tp.status IN ('pending', 'running')
              AND tp.account_id IS NOT NULL
            """
        )
    )
    busy_slots: set[int] = set()
    for host_ip, local_index in result.fetchall():
        host = str(host_ip or '').strip()
        try:
            local = int(local_index or 0)
        except Exception:
            local = 0
        mapped_slot = host_local_to_slot.get((host, local))
        if mapped_slot in allowed_slots:
            busy_slots.add(mapped_slot)
    return busy_slots


def _assign_register_accounts_to_slots(
    accounts: List[Dict[str, Any]],
    *,
    target_indexes: List[int],
    binding_by_slot: Dict[int, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    if not accounts or not target_indexes:
        return accounts
    assigned: List[Dict[str, Any]] = []
    slot_count = len(target_indexes)
    for position, raw_account in enumerate(accounts, start=1):
        account = dict(raw_account)
        try:
            account_index = int(account.get('account_index') or position)
        except Exception:
            account_index = position
        slot = target_indexes[(max(account_index, 1) - 1) % slot_count]
        wave_index = ((max(account_index, 1) - 1) // slot_count) + 1
        binding = binding_by_slot.get(slot, {})
        local_index = _slot_local_index(binding, slot)
        host_ip = str(binding.get('host_ip') or binding.get('device_ip') or '').strip()
        host_api_url = str(binding.get('host_api_url') or '').strip()

        account['account_index'] = account_index
        account['wave_index'] = wave_index
        account['target_index'] = slot
        account['local_target_index'] = local_index
        if host_ip:
            account['host_ip'] = host_ip
        else:
            account.pop('host_ip', None)
        if host_api_url:
            account['host_api_url'] = host_api_url
        else:
            account.pop('host_api_url', None)
        account['plan_label'] = f"备份坑位 {slot} · 第 {wave_index} 波 · 账号 {account_index}"
        assigned.append(account)
    return assigned


def _ensure_website_backup_register_accounts(
    accounts: List[Dict[str, Any]],
    *,
    target_indexes: List[int],
    desired_count: Optional[int] = None,
) -> List[Dict[str, Any]]:
    normalized = [dict(item) for item in accounts if isinstance(item, dict)]
    if not target_indexes:
        return normalized

    target_count = max(len(target_indexes), int(desired_count or 0), len(normalized))
    while len(normalized) < target_count:
        account_index = len(normalized) + 1
        slot = target_indexes[(account_index - 1) % len(target_indexes)]
        wave_index = ((account_index - 1) // len(target_indexes)) + 1
        normalized.append(
            {
                'plan_key': f'account-{account_index}',
                'account_index': account_index,
                'wave_index': wave_index,
                'target_index': slot,
                'device_name': f'备份坑位 {slot} · 第 {wave_index} 波 · 账号 {account_index}',
            }
        )
    return normalized


def _apply_website_backup_register_defaults(config: Dict[str, Any]) -> None:
    """Keep website registration on the last known-good backup-slot flow."""
    quality_overrides = dict(config.pop('_request_proxy_quality_overrides', {}) or {})
    standard_pipeline = _load_register_standard_pipeline_defaults()
    for key in WEBSITE_REGISTER_STANDARD_PIPELINE_KEYS:
        if key in standard_pipeline:
            config[key] = deepcopy(standard_pipeline[key])
    config.update(quality_overrides)
    if "proxy_min_download_kbps" in quality_overrides and "proxy_relaxed_min_download_kbps" not in quality_overrides:
        config["proxy_relaxed_min_download_kbps"] = quality_overrides["proxy_min_download_kbps"]
    if "proxy_max_latency_seconds" in quality_overrides and "proxy_relaxed_max_latency_seconds" not in quality_overrides:
        config["proxy_relaxed_max_latency_seconds"] = quality_overrides["proxy_max_latency_seconds"]

    config['website_backup_slot_register'] = True
    config['workflow_mode'] = 'existing_devices'
    config['device_no_feedback_timeout_seconds'] = max(
        int(config.get('device_no_feedback_timeout_seconds') or 0),
        900,
    )
    config['allow_reuse_registered_cloud'] = True
    config['use_fresh_cloud'] = False
    config['skip_switch_model_on_existing_device'] = False
    config['one_click_new_device_before_register'] = True
    config['single_switch_model_on_existing_device'] = True
    config['switch_model_before_one_click_on_existing_device'] = True
    config['switch_model_after_one_click_on_existing_device'] = False
    config['ensure_final_model_after_new_device'] = True
    config['final_local_model_after_new_device'] = '25019PNF3C_16_v24'
    config['preclear_existing_device_before_prepare'] = False
    config['reset_app_before_register'] = True
    config['reset_app_without_switch'] = True
    config['dynamic_single_switch_model_selection'] = True
    config['exclude_foldable_samsung_models'] = True
    config['enforce_same_resolution_samsung_models'] = True
    config['allow_online_model_fallback'] = True
    config['online_model_fallback_mode'] = 'always'
    config['online_model_android_version'] = '14'
    config['allow_online_model_alternate'] = True
    config['prevent_same_model_switch'] = True
    config['probe_current_model_before_switch'] = True
    config['fail_if_single_switch_identity_unchanged'] = True
    config['one_click_new_device_verify_timeout_seconds'] = 35
    config['one_click_new_device_verify_poll_seconds'] = 1.5
    config['require_xhs_user_id_for_success'] = True
    config['account_collect_attempts'] = 2
    config['account_collect_retry_delay_seconds'] = 10
    config['profile_collect_attempts'] = 6
    config['profile_collect_retry_delay_seconds'] = 10
    config['post_login_account_collect_attempts'] = 2
    config['post_login_profile_collect_attempts'] = 6
    config['post_login_profile_collect_retry_delay_seconds'] = 10
    config['pre_sms_flow_retries'] = 3
    config['captcha_render_timeout_seconds'] = 55
    config['captcha_solve_attempts'] = 3
    config['sms_page_check_loops'] = 5
    config['jshook_timeout_seconds'] = 95
    config['sms_wait_retries'] = 2
    config['sms_wait_timeout_seconds'] = 65
    config['sms_final_wait_timeout_seconds'] = 65
    config['device_ready_timeout_seconds'] = 240
    config['device_ready_check_interval_seconds'] = 3
    config['switch_model_ready_timeout_seconds'] = 90
    config['switch_model_extra_wait_before_restart_seconds'] = 5
    config['switch_model_restart_attempts'] = 1
    config['switch_model_ready_stable_checks'] = 1
    config['slot_deep_ready_check'] = True
    config['captcha_blank_recovery_polls'] = 12
    config.setdefault('post_proxy_device_ready_timeout_seconds', 20)
    config.setdefault('post_proxy_device_ready_check_interval_seconds', 1.0)
    config.setdefault('post_proxy_device_ready_stable_checks', 1)
    config.setdefault('proxy_api_ready_timeout_seconds', 60)
    config.setdefault('proxy_api_ready_stable_checks', 2)
    config.setdefault('proxy_api_settle_seconds', 1.5)
    config.setdefault('proxy_apply_attempts', 3)
    config.setdefault('proxy_apply_retry_delay_seconds', 5)
    config.setdefault('proxy_max_latency_seconds', 6.0)
    config.setdefault('proxy_min_download_kbps', 90.0)
    config.setdefault('proxy_preferred_max_latency_seconds', 3.0)
    config.setdefault('proxy_preferred_min_download_kbps', 500.0)
    config.setdefault('proxy_test_timeout_seconds', 8.0)
    config.setdefault('allow_proxy_fallback_without_speedtest', False)
    config.setdefault('proxy_selection_attempts', 8)
    config.setdefault('proxy_selection_retry_delay_seconds', 8)
    config.setdefault('proxy_speedtest_retry_limit', 6)
    config.setdefault('proxy_same_ip_retest_attempts', 0)
    config.setdefault('proxy_auto_exchange_on_speedtest_failure', True)
    config.setdefault('proxy_reuse_live_exchange_on_speedtest_failure', False)
    config.setdefault('verify_cloud_proxy_binding_after_apply', True)
    config.setdefault('exclude_aliyun_proxy_candidates', True)
    config.setdefault('proxy_xhs_failure_cooldown_seconds', 21600)
    config.setdefault('require_location_sync', False)
    config.setdefault('proxy_warmup_seconds', 1.0)
    config.setdefault('benfuip_live_exchange', True)
    config.setdefault('benfuip_exchange_min_interval_seconds', 21.0)
    config.setdefault('proxy_relax_after_speedtest_failures', 1)
    config.setdefault('proxy_relaxed_max_latency_seconds', 6.0)
    config.setdefault('proxy_relaxed_min_download_kbps', 90.0)
    config.setdefault('single_switch_alternate_local_models', [
        'SM-S711B_v19',
        'SM-S9010_v19',
        'SM-S721B_v9',
        'SM-S711B_v10',
        'SM-A556E_v9',
        'SM-S9010_v9',
        'SM-G990E_v9',
        'SM-A155M_v18',
    ])
    config.setdefault('same_resolution_samsung_models', [
        'SM-S711B_v19',
        'SM-S9010_v19',
        'SM-S9210_v9',
        'SM-S721B_v9',
        'SM-S711B_v10',
        'SM-A556E_v9',
        'SM-S9010_v9',
        'SM-G990E_v9',
        'SM-A155M_v18',
    ])

    config['post_register_backup'] = {
        'enabled': True,
        'output_dir': 'run-logs/xhs-app-backups/auto',
        'profile': 'default',
        'include_external': False,
        'strict_clone': True,
        'stop_app': True,
        'no_restart_app': True,
        'fail_pipeline_on_error': True,
    }

    defaults = dict(config.get('defaults') or {})
    profile = dict(defaults.get('post_register_profile') or {})
    if profile.get('enabled') is not False:
        profile.setdefault('enabled', True)
        profile.setdefault('auto_nickname', True)
        profile.setdefault('auto_avatar', True)
        profile.setdefault('gender', 'female')
        profile.setdefault('age_range', '25-28')
        if str(profile.get('keyword_text') or '').strip() in {'', LEGACY_PROFILE_KEYWORD_TEXT}:
            profile['keyword_text'] = STANDARD_PROFILE_KEYWORD_TEXT
        profile.setdefault('remote_album_dir', '/sdcard/DCIM/CodexProfile')
        profile.setdefault('skip_avatar', False)
        profile.setdefault('skip_nickname', False)
        profile['fail_pipeline_on_error'] = True
        profile.setdefault('wait_after_register_seconds', 0.5)
        try:
            profile['timeout_seconds'] = min(200, max(200, int(float(profile.get('timeout_seconds') or 200))))
        except Exception:
            profile['timeout_seconds'] = 200
        profile.setdefault('avatar_retry_attempts', 2)
        try:
            profile['avatar_retry_attempts'] = max(2, int(profile.get('avatar_retry_attempts') or 2))
        except Exception:
            profile['avatar_retry_attempts'] = 2
        profile['full_retry_attempts'] = 1
        defaults['post_register_profile'] = profile
    defaults['post_register_backup'] = dict(config['post_register_backup'])
    config['defaults'] = defaults


async def _normalize_website_backup_register_targets(config: Dict[str, Any], db: AsyncSession) -> Dict[str, Any]:
    requested_bindings = _request_slot_bindings(config)
    configured_bindings = collect_register_slot_bindings()
    request_binding_by_slot = _register_binding_by_slot(requested_bindings)
    binding_by_slot = await _runtime_register_bindings_by_slot(db, configured_bindings=configured_bindings)
    if not binding_by_slot:
        binding_by_slot = dict(request_binding_by_slot)
    configured_slots = set(binding_by_slot)
    requested_targets = _target_indexes_from_register_config(config)
    corrected_target_by_raw: Dict[int, int] = {}
    for raw_target in list(requested_targets):
        if raw_target in configured_slots:
            continue
        raw_binding = request_binding_by_slot.get(raw_target, {})
        host_ip = _binding_host(raw_binding)
        local_index = raw_binding.get('local_index') or raw_binding.get('index_num')
        corrected_slot = _find_binding_slot_by_host_local(
            host_ip=host_ip,
            local_index=local_index,
            binding_by_slot=binding_by_slot,
        )
        if corrected_slot:
            corrected_target_by_raw[raw_target] = corrected_slot
    if corrected_target_by_raw:
        requested_targets = _positive_int_list([
            corrected_target_by_raw.get(slot, slot)
            for slot in requested_targets
        ])
        fresh_cloud_for_correction = dict(config.get('fresh_cloud') or {})
        fresh_cloud_for_correction['target_indexes'] = _positive_int_list([
            corrected_target_by_raw.get(slot, slot)
            for slot in _positive_int_list(fresh_cloud_for_correction.get('target_indexes'))
        ])
        config['fresh_cloud'] = fresh_cloud_for_correction
        for account in config.get('accounts') or []:
            if not isinstance(account, dict):
                continue
            try:
                raw_target = int(account.get('target_index') or 0)
            except Exception:
                raw_target = 0
            if raw_target in corrected_target_by_raw:
                account['target_index'] = corrected_target_by_raw[raw_target]

    account_payloads = [item for item in (config.get('accounts') or []) if isinstance(item, dict)]
    desired_target_count = max(1, len(account_payloads), len(requested_targets))

    if requested_targets:
        allowed_slots = [slot for slot in requested_targets if slot in binding_by_slot]
    else:
        allowed_slots = sorted(binding_by_slot)
    if not allowed_slots:
        requested_hosts = sorted({
            _binding_host(binding)
            for binding in requested_bindings
            if _binding_host(binding)
        })
        detail = '选择的 IP/坑位没有匹配到备份注册配置，请刷新坑位后重新选择'
        if requested_hosts:
            detail = f"{detail}: {', '.join(requested_hosts)}"
        raise HTTPException(status_code=400, detail=detail)

    fresh_cloud_config = dict(config.get('fresh_cloud') or {})
    busy_slots = await _load_busy_register_target_indexes(
        db,
        set(allowed_slots),
        binding_by_slot=binding_by_slot,
    )
    busy_slots.update(
        await _target_indexes_from_running_account_tasks(
            db,
            allowed_slots=set(allowed_slots),
            binding_by_slot=binding_by_slot,
        )
    )
    idle_slots = [slot for slot in allowed_slots if slot not in busy_slots]
    valid_requested = _positive_int_list([slot for slot in requested_targets if slot in allowed_slots])

    if requested_targets:
        if not valid_requested:
            raise HTTPException(status_code=400, detail='选择的备份坑位无效，请刷新坑位后重新选择')
        missing_endpoint_requested = [
            slot
            for slot in valid_requested
            if not _binding_has_register_endpoint(binding_by_slot.get(slot, {}))
        ]
        if missing_endpoint_requested:
            raise HTTPException(
                status_code=409,
                detail=f'坑位 {",".join(str(slot) for slot in missing_endpoint_requested)} 缺少宿主或端口信息，请刷新坑位后重试',
            )
        conflict_requested = [
            slot
            for slot in valid_requested
            if _binding_order_conflict_message(binding_by_slot.get(slot, {}))
        ]
        if conflict_requested:
            conflict_messages: List[str] = []
            for slot in conflict_requested:
                message = _binding_order_conflict_message(binding_by_slot.get(slot, {}))
                if message and message not in conflict_messages:
                    conflict_messages.append(message)
            raise HTTPException(
                status_code=409,
                detail='；'.join(conflict_messages) or f'坑位 {",".join(str(slot) for slot in conflict_requested)} 存在 IP 订单重复绑定，暂不能用于注册',
            )
        busy_requested = [slot for slot in valid_requested if slot in busy_slots]
        if busy_requested:
            raise HTTPException(
                status_code=409,
                detail=f'坑位 {",".join(str(slot) for slot in busy_requested)} 正在执行注册任务，请等任务结束或换空闲坑位',
            )
        target_indexes = valid_requested
    elif idle_slots:
        auto_slots = [
            slot
            for slot in idle_slots
            if _binding_is_register_available(binding_by_slot.get(slot, {}))
        ]
        if not auto_slots:
            raise HTTPException(status_code=400, detail='没有可自动分配的空闲绑定坑位，请先绑定独立 IP 订单或处理重复订单后重试')
        pick_count = min(desired_target_count, len(auto_slots))
        target_indexes = sorted(random.sample(auto_slots, pick_count))
    else:
        raise HTTPException(status_code=400, detail='选择的备份坑位无效，请刷新坑位后重新选择')

    effective_slots = sorted(set(allowed_slots) | set(target_indexes))
    account_payloads = _ensure_website_backup_register_accounts(
        account_payloads,
        target_indexes=target_indexes,
        desired_count=desired_target_count,
    )
    target_parallel = max(1, min(len(target_indexes), len(account_payloads) or len(target_indexes)))
    fresh_cloud_config['target_indexes'] = target_indexes
    fresh_cloud_config['fresh_cloud_prepare_concurrency'] = target_parallel
    fresh_cloud_config['fresh_cloud_import_concurrency'] = target_parallel
    fresh_cloud_config['slot_bindings'] = [binding_by_slot[slot] for slot in effective_slots if slot in binding_by_slot]
    fresh_cloud_config['slot_index_map'] = {
        str(slot): _slot_local_index(binding_by_slot[slot], slot)
        for slot in effective_slots
        if slot in binding_by_slot
    }
    fresh_cloud_config['slot_host_map'] = {
        str(slot): str(binding_by_slot[slot].get('host_ip') or binding_by_slot[slot].get('device_ip') or '').strip()
        for slot in effective_slots
        if slot in binding_by_slot
    }
    fresh_cloud_config['slot_host_api_url_map'] = {
        str(slot): str(binding_by_slot[slot].get('host_api_url') or '').strip()
        for slot in effective_slots
        if slot in binding_by_slot
    }
    first_binding = binding_by_slot.get(target_indexes[0], {})
    fresh_cloud_config['host_ip'] = str(first_binding.get('host_ip') or first_binding.get('device_ip') or '').strip()
    fresh_cloud_config['host_api_url'] = str(first_binding.get('host_api_url') or '').strip()
    fresh_cloud_config['fresh_cloud_mode'] = 'existing_backup_slot'
    fresh_cloud_config['template_cloud_name'] = (
        str(fresh_cloud_config.get('template_cloud_name') or settings.MYT_XHS_TEMPLATE_CLOUD_NAME or '').strip()
    )
    fresh_cloud_config['template_backup_file'] = (
        str(fresh_cloud_config.get('template_backup_file') or settings.MYT_XHS_TEMPLATE_BACKUP_FILE or '').strip()
    )
    config['fresh_cloud'] = fresh_cloud_config
    config['website_backup_slot_register'] = True
    config['concurrent'] = target_parallel

    config['accounts'] = _assign_register_accounts_to_slots(
        account_payloads,
        target_indexes=target_indexes,
        binding_by_slot=binding_by_slot,
    )
    return {
        'target_indexes': target_indexes,
        'binding_by_slot': binding_by_slot,
        'allowed_slots': effective_slots,
    }


async def _upsert_website_backup_register_device(
    db: AsyncSession,
    *,
    batch_id: str,
    account: Dict[str, Any],
    binding_by_slot: Dict[int, Dict[str, Any]],
) -> Optional[int]:
    try:
        slot = int(account.get('target_index') or 0)
    except Exception:
        slot = 0
    binding = binding_by_slot.get(slot, {})
    if slot <= 0 or not binding:
        return None

    local_index = _slot_local_index(binding, slot)
    account_index = int(account.get('account_index') or 0)
    wave_index = int(account.get('wave_index') or 1)
    host_ip = str(binding.get('host_ip') or binding.get('device_ip') or account.get('host_ip') or '').strip()
    host_api_url = str(binding.get('host_api_url') or account.get('host_api_url') or '').strip()
    api_port = binding.get('api_port')
    try:
        api_port = int(api_port) if api_port not in (None, '') else None
    except Exception:
        api_port = None

    if not host_ip or not api_port:
        raise HTTPException(status_code=400, detail=f'备份坑位 {slot} 缺少 host_ip/api_port，无法走固定坑位注册')

    device_id = f"website-backup-slot-{slot}-wave-{wave_index}-account-{account_index or slot}"
    device_name = str(
        binding.get('device_name')
        or binding.get('name')
        or account.get('device_name')
        or f'xhs-regbackup-slot{slot}'
    ).strip()
    plan_label = str(
        account.get('plan_label')
        or f'备份坑位 {slot} · 第 {wave_index} 波 · 账号 {account_index or 0}'
    ).strip()
    remark = (
        f'workflow=website_backup_slot_register; batch_id={batch_id}; target_index={slot}; '
        f'local_target_index={local_index}; wave_index={wave_index}; account_index={account_index}; '
        f'plan_key={str(account.get("plan_key") or "").strip()}; plan_label={plan_label}; '
        f'cloud_name={device_name}; host_api_url={host_api_url}'
    )
    tags = {
        'website_backup_slot_register': True,
        'target_index': slot,
        'local_target_index': local_index,
        'batch_id': batch_id,
        'wave_index': wave_index,
        'account_index': account_index,
        'plan_key': str(account.get('plan_key') or '').strip() or None,
        'plan_label': plan_label,
        'cloud_name': device_name,
        'host_api_url': host_api_url or None,
        'host_ip': host_ip,
        'api_port': api_port,
        'adb_port': binding.get('adb_port'),
    }

    existing = await DeviceManager.get_device_by_device_id(db, device_id)
    payload = {
        'device_name': device_name,
        'status': DeviceStatus.ONLINE,
        'ip_address': host_ip,
        'port': api_port,
        'api_version': str(binding.get('api_version') or 'v3').strip() or 'v3',
        'v3_bridged_mode': False,
        'group_name': '网页备份注册',
        'remark': remark,
        'tags': tags,
    }
    if existing:
        refreshed = await DeviceManager.update_device(db, existing.id, payload)
        return int((refreshed or existing).id)

    created = await DeviceManager.create_device(db, {'device_id': device_id, **payload})
    return int(created.id)


def _extract_device_plan_meta(*, remark: Optional[str] = None, tags=None) -> dict:
    tag_data = _parse_json_object(tags)
    remark_text = str(remark or '')

    def pick_number(key: str) -> Optional[int]:
        raw_value = tag_data.get(key)
        if raw_value not in (None, ''):
            try:
                return int(raw_value)
            except Exception:
                pass
        match = re.search(rf'{re.escape(key)}=(\d+)', remark_text)
        if match:
            try:
                return int(match.group(1))
            except Exception:
                return None
        return None

    def pick_text(key: str) -> Optional[str]:
        raw_value = tag_data.get(key)
        if raw_value not in (None, ''):
            return str(raw_value).strip() or None
        match = re.search(rf'{re.escape(key)}=([^;]+)', remark_text)
        if match:
            return str(match.group(1) or '').strip() or None
        return None

    plan_key = str(tag_data.get('plan_key') or '').strip()
    if not plan_key:
        match = re.search(r'plan_key=([^;]+)', remark_text)
        if match:
            plan_key = str(match.group(1) or '').strip()

    return {
        'target_index': pick_number('target_index'),
        'local_target_index': pick_number('local_target_index'),
        'wave_index': pick_number('wave_index'),
        'account_index': pick_number('account_index'),
        'plan_key': plan_key or None,
        'plan_label': pick_text('plan_label'),
        'cloud_name': pick_text('cloud_name'),
        'host_ip': pick_text('host_ip'),
        'host_api_url': pick_text('host_api_url'),
        'api_port': pick_number('api_port'),
        'adb_port': pick_number('adb_port'),
    }


async def _refresh_website_backup_register_devices(
    db: AsyncSession,
    *,
    config: Dict[str, Any],
) -> List[int]:
    """Refresh website backup-slot virtual devices so retries use real cloud names."""
    if not bool(config.get('website_backup_slot_register')):
        return []

    binding_by_slot = _register_binding_by_slot(_request_slot_bindings(config))
    binding_by_slot.update(_register_binding_by_slot(collect_register_slot_bindings()))
    runtime_overrides = await _runtime_binding_overrides_by_slot(db)
    for slot, override in runtime_overrides.items():
        if slot not in binding_by_slot:
            continue
        merged_binding = dict(binding_by_slot[slot])
        for key, value in override.items():
            if value not in (None, ''):
                merged_binding[key] = value
        binding_by_slot[slot] = merged_binding
    refreshed_ids: List[int] = []
    refreshed_by_device_key: Dict[str, int] = {}
    accounts: List[Dict[str, Any]] = []
    for position, raw_account in enumerate(config.get('accounts') or [], start=1):
        if not isinstance(raw_account, dict):
            continue
        account = dict(raw_account)
        try:
            account_index = int(account.get('account_index') or position)
        except Exception:
            account_index = position
        try:
            slot = int(account.get('target_index') or 0)
        except Exception:
            slot = 0
        if slot <= 0:
            continue
        account['account_index'] = account_index
        account.setdefault('wave_index', 1)
        account.setdefault('plan_label', f"备份坑位 {slot} · 第 {account.get('wave_index') or 1} 波 · 账号 {account_index}")
        device_key = f"website-backup-slot-{slot}-wave-{int(account.get('wave_index') or 1)}-account-{account_index or slot}"
        if device_key in refreshed_by_device_key:
            device_id = refreshed_by_device_key[device_key]
        else:
            device_id = await _upsert_website_backup_register_device(
                db,
                batch_id='website',
                account=account,
                binding_by_slot=binding_by_slot,
            )
            if device_id is None:
                continue
            refreshed_by_device_key[device_key] = int(device_id)
        account['device_id'] = int(device_id)
        refreshed_ids.append(int(device_id))
        accounts.append(account)

    if accounts:
        config['accounts'] = accounts
    return refreshed_ids


def _extract_result_snapshot(payload) -> dict:
    data = _parse_progress_payload(payload)
    if not isinstance(data, dict):
        return {}

    result = data
    if isinstance(data.get('result'), dict):
        result = data['result']

    checkpoint_path = str(
        result.get('checkpoint_path')
        or data.get('checkpoint_path')
        or ''
    ).strip()

    checkpoint_snapshot = {}
    if checkpoint_path:
        try:
            checkpoint_data = json.loads(Path(checkpoint_path).read_text(encoding='utf-8'))
        except Exception:
            checkpoint_data = {}
        if isinstance(checkpoint_data, dict):
            stages = checkpoint_data.get('stages') if isinstance(checkpoint_data.get('stages'), dict) else {}

            def stage_entry(name: str) -> dict:
                stage = stages.get(name)
                return stage if isinstance(stage, dict) else {}

            checkpoint_snapshot = {
                'registration': dict(stage_entry('registration').get('data') or {}),
                'post_register_profile': dict(stage_entry('post_register_profile').get('data') or {}),
                'post_register_nurture': dict(stage_entry('post_register_nurture').get('data') or {}),
                'post_register_publish': dict(stage_entry('post_register_publish').get('data') or {}),
                'registration_status': str(stage_entry('registration').get('status') or '').strip() or None,
                'profile_status': str(stage_entry('post_register_profile').get('status') or '').strip() or None,
                'nurture_status': str(stage_entry('post_register_nurture').get('status') or '').strip() or None,
                'publish_status': str(stage_entry('post_register_publish').get('status') or '').strip() or None,
                'final_result': dict(stage_entry('final_result').get('data') or {}),
                'checkpoint_path': checkpoint_path,
            }

    registration = {
        **dict(checkpoint_snapshot.get('registration') or {}),
        **dict(result.get('registration') or {}),
    }
    profile = {
        **dict(checkpoint_snapshot.get('post_register_profile') or {}),
        **dict(result.get('post_register_profile') or {}),
    }
    nurture = {
        **dict(checkpoint_snapshot.get('post_register_nurture') or {}),
        **dict(result.get('post_register_nurture') or {}),
    }
    publish = {
        **dict(checkpoint_snapshot.get('post_register_publish') or {}),
        **dict(result.get('post_register_publish') or {}),
    }

    profile_success = profile.get('success')
    if profile_success is None and checkpoint_snapshot.get('profile_status'):
        profile_success = checkpoint_snapshot.get('profile_status') == 'success'
    nurture_success = nurture.get('success')
    if nurture_success is None and checkpoint_snapshot.get('nurture_status'):
        nurture_success = checkpoint_snapshot.get('nurture_status') == 'success'
    publish_success = publish.get('success')
    if publish_success is None and checkpoint_snapshot.get('publish_status'):
        publish_success = checkpoint_snapshot.get('publish_status') == 'success'
    final_error_text = str(
        data.get('error')
        or result.get('error')
        or (checkpoint_snapshot.get('final_result') or {}).get('error')
        or ''
    ).strip() or None
    profile_error = str(profile.get('error') or '').strip() or None
    nurture_error = str(nurture.get('error') or '').strip() or None
    publish_error = str(publish.get('error') or '').strip() or None
    if not profile_error and final_error_text and '资料更新失败' in final_error_text:
        profile_error = final_error_text
        if profile_success is None:
            profile_success = False
    if not nurture_error and final_error_text and '养号失败' in final_error_text:
        nurture_error = final_error_text
        if nurture_success is None:
            nurture_success = False
    if not publish_error and final_error_text and '发笔记失败' in final_error_text:
        publish_error = final_error_text
        if publish_success is None:
            publish_success = False

    return {
        'registration_phone': str(
            registration.get('registration_phone')
            or registration.get('sms_phone')
            or ''
        ).strip() or None,
        'nickname': str(
            profile.get('nickname')
            or registration.get('nickname')
            or ''
        ).strip() or None,
        'xhs_user_id': str(registration.get('xhs_user_id') or '').strip() or None,
        'published_link': str(
            result.get('published_link')
            or publish.get('note_link')
            or ''
        ).strip() or None,
        'checkpoint_path': checkpoint_path or checkpoint_snapshot.get('checkpoint_path'),
        'log_file': str(
            result.get('log_file')
            or (checkpoint_snapshot.get('final_result') or {}).get('log_file')
            or ''
        ).strip() or None,
        'profile_success': profile_success,
        'nurture_success': nurture_success,
        'publish_success': publish_success,
        'profile_error': profile_error,
        'nurture_error': nurture_error,
        'publish_error': publish_error,
        'attempts': data.get('attempts') or result.get('attempt_index') or result.get('attempts'),
        'max_attempts': data.get('max_attempts') or result.get('max_attempts'),
        'error_category': data.get('error_category') or result.get('error_category'),
        'failure_stage': data.get('failure_stage') or result.get('failure_stage'),
    }


def _extract_error_category(payload) -> Optional[str]:
    data = _parse_progress_payload(payload)
    if not isinstance(data, dict):
        return None

    candidates = [
        data.get('error_category'),
        (data.get('classification') or {}).get('category') if isinstance(data.get('classification'), dict) else None,
    ]
    result = data.get('result')
    if isinstance(result, dict):
        candidates.extend([
            result.get('error_category'),
            (result.get('classification') or {}).get('category') if isinstance(result.get('classification'), dict) else None,
        ])

    for candidate in candidates:
        text = str(candidate or '').strip()
        if text:
            return text
    return None


async def _load_batch_task_config(db: AsyncSession, batch_id: str) -> dict:
    result = await db.execute(
        text(
            """
            SELECT config
            FROM batch_tasks
            WHERE batch_id = :batch_id
            """
        ),
        {'batch_id': batch_id},
    )
    row = result.fetchone()
    if not row:
        return {}
    return _parse_json_object(row[0])


def _plan_matches_device(plan: dict, device_meta: dict) -> bool:
    if not isinstance(plan, dict):
        return False

    plan_key = str(plan.get('plan_key') or '').strip()
    if plan_key and plan_key == str(device_meta.get('plan_key') or '').strip():
        return True

    plan_device_id = plan.get('device_id')
    device_id = device_meta.get('device_id')
    if plan_device_id is not None and device_id is not None:
        try:
            if int(plan_device_id) == int(device_id):
                return True
        except Exception:
            pass

    plan_device_name = str(plan.get('device_name') or '').strip()
    if plan_device_name and plan_device_name == str(device_meta.get('device_name') or '').strip():
        return True

    for key in ('account_index', 'wave_index', 'target_index'):
        plan_value = plan.get(key)
        device_value = device_meta.get(key)
        if plan_value is None or device_value is None:
            continue
        try:
            if int(plan_value) != int(device_value):
                return False
        except Exception:
            return False
    shared_keys = [key for key in ('account_index', 'wave_index', 'target_index') if plan.get(key) is not None and device_meta.get(key) is not None]
    if shared_keys:
        return True
    return False


def _source_checkpoint_key(source_batch_id: str, device_id: Any) -> str:
    return f"{str(source_batch_id).strip()}-device-{device_id}"


def _harden_retry_config_for_checkpoint_resume(
    retry_config: Dict[str, Any],
    *,
    source_batch_id: str,
    selected_devices: List[dict],
) -> None:
    """Make website retry batches resume post-register work from the source checkpoint."""
    selected_device_ids = []
    for item in selected_devices:
        try:
            selected_device_ids.append(int(item.get('device_id')))
        except Exception:
            continue

    for plan in retry_config.get('accounts') or []:
        if not isinstance(plan, dict):
            continue
        matched_device = next(
            (device_meta for device_meta in selected_devices if _plan_matches_device(plan, device_meta)),
            None,
        )
        if matched_device is None and len(selected_device_ids) == 1:
            matched_device = {'device_id': selected_device_ids[0]}
        if matched_device is None:
            continue
        source_device_id = matched_device.get('device_id')
        if source_device_id in (None, ''):
            continue
        plan['checkpoint_key'] = _source_checkpoint_key(source_batch_id, source_device_id)

    retry_config['resume_enabled'] = True
    retry_config['retry_times'] = 0
    retry_config['assign_proxy_before_register'] = False
    retry_config['reset_app_before_register'] = False
    retry_config['one_click_new_device_before_register'] = False
    retry_config['single_switch_model_on_existing_device'] = False
    retry_config['switch_model_before_one_click_on_existing_device'] = False
    retry_config['preclear_existing_device_before_prepare'] = False
    retry_config['skip_switch_model_on_existing_device'] = True


def _extract_error_text(payload, fallback: Optional[str] = None) -> Optional[str]:
    seen = set()

    def walk(value, depth: int = 0) -> Optional[str]:
        if value is None or depth > 5:
            return None
        marker = id(value)
        if marker in seen:
            return None
        seen.add(marker)

        if isinstance(value, str):
            text = value.strip()
            return text or None
        if isinstance(value, dict):
            registration = value.get('registration')
            if isinstance(registration, dict) and registration.get('success') is False:
                nested_error = walk({
                    'error': registration.get('error'),
                    'detail': registration.get('detail'),
                    'reason': registration.get('reason'),
                    'message': registration.get('message'),
                }, depth + 1)
                if nested_error:
                    return nested_error
                returncode = registration.get('returncode')
                if returncode not in (None, ''):
                    try:
                        normalized_returncode = int(returncode)
                    except Exception:
                        normalized_returncode = returncode
                    if normalized_returncode == -2:
                        return '注册脚本被中断（returncode -2，通常表示服务重启、任务取消或子进程被终止）'
                    return f'注册脚本异常退出（returncode {normalized_returncode})'
            for key in ('error', 'detail', 'reason', 'message'):
                nested = value.get(key)
                if isinstance(nested, str) and nested.strip():
                    return nested.strip()
            for key in (
                'registration',
                'post_register_profile',
                'post_register_nurture',
                'post_register_publish',
                'result',
                'payload',
            ):
                nested = walk(value.get(key), depth + 1)
                if nested:
                    return nested
            return None
        if isinstance(value, list):
            for item in value:
                nested = walk(item, depth + 1)
                if nested:
                    return nested
        return None

    return walk(payload) or (str(fallback).strip() if str(fallback or '').strip() else None)


def _build_failure_snapshot(log_row) -> Optional[dict]:
    if not log_row:
        return None

    def _row_value(index: int, default=None):
        try:
            return log_row[index]
        except Exception:
            return default

    has_device_id_prefix = len(log_row) >= 9
    stage_index = 1 if has_device_id_prefix else 0
    status_index = stage_index + 1
    progress_index = stage_index + 2
    message_index = stage_index + 3
    payload_index = stage_index + 4
    created_at_index = stage_index + 5
    updated_at_index = stage_index + 6
    id_index = stage_index + 7

    payload = _parse_progress_payload(_row_value(payload_index))
    message = str(_row_value(message_index) or '').strip()
    return {
        'stage': _row_value(stage_index),
        'status': _row_value(status_index),
        'progress': _row_value(progress_index),
        'message': message,
        'error': _extract_error_text(payload, message),
        'error_category': _extract_error_category(payload),
        'payload': payload,
        'created_at': _serialize_datetime(_row_value(created_at_index)),
        'updated_at': _serialize_datetime(_row_value(updated_at_index)),
        'id': _row_value(id_index),
    }


def _store_binary_asset(*, kind: str, filename: str, content: bytes) -> dict:
    suffix = Path(filename).suffix or ".bin"
    safe_stem = _safe_filename(Path(filename).stem)
    bucket = BATCH_REGISTER_ASSET_ROOT / kind / datetime.now().strftime("%Y%m%d")
    bucket.mkdir(parents=True, exist_ok=True)
    stored_path = bucket / f"{uuid4().hex[:10]}-{safe_stem}{suffix}"
    stored_path.write_bytes(content)
    return {
        "kind": kind,
        "filename": stored_path.name,
        "original_name": filename,
        "absolute_path": str(stored_path),
        "public_url": _build_asset_public_url(stored_path),
        "size_bytes": len(content),
    }


async def _run_batch_register_task(batch_id: str, device_ids: List[int], config: dict):
    """兼容旧入口；实际执行由服务层登记并跟踪。"""
    await run_batch_register_task(batch_id, device_ids, config)


class BatchProfilePlan(BaseModel):
    enabled: bool = Field(default=False, description='是否启用注册后资料更新')
    nickname: Optional[str] = Field(default=None, description='昵称')
    avatar_path: Optional[str] = Field(default=None, description='头像路径')
    avatar_key: Optional[str] = Field(default=None, description='头像指纹 key，用于避免正式执行时重复')
    gender: Optional[str] = Field(default=None, description='自动生成昵称/头像时使用的性别')
    age_range: Optional[str] = Field(default=None, description='自动生成人设时的年龄段')
    keyword_text: Optional[str] = Field(default=None, description='自动生成人设关键词')
    remote_album_dir: Optional[str] = Field(default=None, description='头像上传到设备相册目录')
    skip_avatar: bool = Field(default=False, description='只改昵称，不改头像')
    skip_nickname: bool = Field(default=False, description='只改头像，不改昵称')
    fail_pipeline_on_error: bool = Field(default=True, description='资料更新失败是否让任务失败')
    timeout_seconds: Optional[int] = Field(default=None, description='资料更新超时秒数')
    avatar_retry_attempts: Optional[int] = Field(default=None, description='头像更新重试次数')
    full_retry_attempts: Optional[int] = Field(default=None, description='资料完整流程重试次数')


class BatchPublishPlan(BaseModel):
    enabled: bool = Field(default=False, description='是否启用注册后自动发布')
    title: Optional[str] = Field(default=None, description='标题')
    body: Optional[str] = Field(default=None, description='正文')
    topics: List[str] = Field(default_factory=list, description='话题列表')
    images: List[str] = Field(default_factory=list, description='配图路径列表')
    cover_image: Optional[str] = Field(default=None, description='封面路径')
    timeout_seconds: Optional[int] = Field(default=None, description='自动发布时间上限')
    remote_album_dir: Optional[str] = Field(default=DEFAULT_PUBLISH_REMOTE_ALBUM_DIR, description='图片上传到设备相册目录')
    album_name: Optional[str] = Field(default=DEFAULT_PUBLISH_ALBUM_NAME, description='相册名')
    fail_pipeline_on_error: bool = Field(default=True, description='发布失败是否让任务失败')


class BatchNurtureSearchTask(BaseModel):
    keyword: Optional[str] = Field(default=None, description='搜索关键词')
    target_user: Optional[str] = Field(default=None, description='单个目标用户（兼容字段）')
    target_users: List[str] = Field(default_factory=list, description='目标用户列表')
    note_title_keywords: List[str] = Field(default_factory=list, description='笔记标题关键词列表')
    target_note_specs: List[Dict[str, Any]] = Field(default_factory=list, description='目标笔记解析/匹配配置')


class BatchNurturePlan(BaseModel):
    enabled: bool = Field(default=False, description='是否启用注册后自动养号')
    keyword: Optional[str] = Field(default=None, description='搜索关键词')
    target_user: Optional[str] = Field(default=None, description='单个目标用户（兼容字段）')
    target_users: List[str] = Field(default_factory=list, description='目标用户列表')
    search_tasks: List[BatchNurtureSearchTask] = Field(default_factory=list, description='多组搜索词/目标用户/标题关键词')
    random_search_keywords: List[str] = Field(default_factory=list, description='随机搜索词池')
    note_title_keywords: List[str] = Field(default_factory=list, description='笔记标题关键词列表（兼容单组配置）')
    target_note_urls: List[str] = Field(default_factory=list, description='目标笔记链接列表')
    target_notes_text: Optional[str] = Field(default=None, description='目标笔记原始文本')
    target_note_specs: List[Dict[str, Any]] = Field(default_factory=list, description='目标笔记解析/匹配配置')
    target_note_source: str = Field(default='note_link', description='目标来源')
    execution_strategy: str = Field(default='single', description='执行方式：single=单段养号，mixed_first_session=注册后首轮混合方案')
    targeted_task_limit: Optional[int] = Field(default=None, description='首轮混合方案里最多执行多少组指定笔记任务')
    duration_minutes: Optional[float] = Field(default=None, description='养号总时长（分钟）')
    mixed_targeted_ratio_percent: Optional[int] = Field(default=None, description='混合模式下指定阶段占比，留空按系统自动')
    mixed_home_feed_ratio_percent: Optional[int] = Field(default=62, description='随机时间里主页信息流占比')
    random_search_switch_probability_percent: Optional[int] = Field(default=75, description='随机搜索阶段切换关键词的概率')
    target_notes_per_user: Optional[int] = Field(default=None, description='每轮每个目标用户处理笔记数')
    search_max_scrolls: Optional[int] = Field(default=None, description='搜索结果最大滚动次数')
    min_dwell_seconds: Optional[float] = Field(default=None, description='单笔记最短停留时长')
    max_dwell_seconds: Optional[float] = Field(default=None, description='单笔记最长停留时长')
    min_note_swipes: Optional[int] = Field(default=None, description='单笔记最少滑动次数')
    max_note_swipes: Optional[int] = Field(default=None, description='单笔记最多滑动次数')
    max_iterations: Optional[int] = Field(default=None, description='最多循环轮次')
    iteration_gap_seconds: Optional[float] = Field(default=None, description='轮次间隔秒数')
    max_consecutive_failures: Optional[int] = Field(default=None, description='连续失败上限')
    like: bool = Field(default=True, description='是否点赞')
    collect: bool = Field(default=True, description='是否收藏')
    follow_author: bool = Field(default=True, description='命中目标笔记后关注作者')
    fast_action_confirm: bool = Field(default=True, description='使用已验证的快速赞藏确认，不缩短笔记浏览时间')
    browse_only: bool = Field(default=False, description='只浏览不互动，适合随机养号')
    browse_entry_mode: str = Field(default='search', description='随机养号入口：search=搜索流，home_feed=主页信息流')
    comment_pool: List[str] = Field(default_factory=list, description='评论文案池')
    max_comments: Optional[int] = Field(default=None, ge=0, le=10, description='最多发送评论数；同一账号当天最多 10 条')
    comment_generation_mode: str = Field(default='ai_from_note', description='评论生成模式')
    comment_preview_confirmed: bool = Field(default=False, description='AI 评论已在养号页逐条确认')
    comment_style: str = Field(default='natural', description='AI 评论风格')
    interaction_randomized: bool = Field(default=False, description='是否使用随机互动概率')
    like_probability_percent: Optional[int] = Field(default=None, ge=0, le=100, description='点赞概率')
    collect_probability_percent: Optional[int] = Field(default=None, ge=0, le=100, description='收藏概率')
    comment_probability_percent: Optional[int] = Field(default=None, ge=0, le=100, description='评论概率')
    follow_probability_percent: Optional[int] = Field(default=None, ge=0, le=100, description='关注概率')
    fail_pipeline_on_error: bool = Field(default=False, description='养号失败是否让任务失败')


class BatchRegisterDefaults(BaseModel):
    post_register_profile: Optional[BatchProfilePlan] = Field(default=None, description='默认资料配置')
    post_register_nurture: Optional[BatchNurturePlan] = Field(default=None, description='默认养号配置')
    post_register_publish: Optional[BatchPublishPlan] = Field(default=None, description='默认发布配置')


class BatchRegisterAccountPlan(BaseModel):
    plan_key: Optional[str] = Field(default=None, description='前端账号计划 key')
    account_index: Optional[int] = Field(default=None, description='批量账号序号')
    wave_index: Optional[int] = Field(default=None, description='第几波')
    target_index: Optional[int] = Field(default=None, description='fresh cloud 目标坑位')
    local_target_index: Optional[int] = Field(default=None, description='宿主本地坑位')
    host_ip: Optional[str] = Field(default=None, description='目标宿主 IP')
    host_api_url: Optional[str] = Field(default=None, description='目标宿主 API 地址')
    device_id: Optional[int] = Field(default=None, description='绑定设备 ID')
    device_name: Optional[str] = Field(default=None, description='绑定设备名称')
    category_mode: Optional[str] = Field(default=None, description='分类方式：slot/custom')
    category_label: Optional[str] = Field(default=None, description='当前账号计划的主分类标签')
    custom_categories: List[str] = Field(default_factory=list, description='自定义分类列表')
    category_tags: List[str] = Field(default_factory=list, description='最终要落到账号上的分类标签')
    profile: Optional[BatchProfilePlan] = Field(default=None, description='该账号资料配置')
    nurture: Optional[BatchNurturePlan] = Field(default=None, description='该账号养号配置')
    publish: Optional[BatchPublishPlan] = Field(default=None, description='该账号发布配置')


class BatchFreshCloudPlan(BaseModel):
    model_config = {'extra': 'allow'}

    target_indexes: List[int] = Field(default_factory=list, description='备份注册目标坑位列表')
    fresh_cloud_mode: str = Field(default='existing_backup_slot', description='注册模式：existing_backup_slot/create/import/copy')
    host_ip: Optional[str] = Field(default=None, description='目标宿主设备 IP')
    host_api_url: Optional[str] = Field(default=None, description='目标宿主 API 地址')
    slot_index_map: Dict[str, int] = Field(default_factory=dict, description='前端全局坑位到宿主本地坑位的映射')
    slot_host_map: Dict[str, str] = Field(default_factory=dict, description='前端全局坑位到目标宿主 IP 的映射')
    slot_host_api_url_map: Dict[str, str] = Field(default_factory=dict, description='前端全局坑位到宿主 API 地址的映射')
    slot_bindings: List[Dict[str, Any]] = Field(default_factory=list, description='目标坑位绑定信息')
    template_cloud_name: Optional[str] = Field(default=None, description='母体云机名')
    template_backup_file: Optional[str] = Field(default=None, description='完整备份文件路径')
    fresh_create_image: Optional[str] = Field(default=None, description='新建云机镜像名')
    fresh_create_dns: Optional[str] = Field(default=None, description='新建云机 DNS')
    local_model: Optional[str] = Field(default=None, description='导入后切换机型')
    cloud_name_prefix: Optional[str] = Field(default=None, description='导入云机名前缀')
    fresh_cloud_prepare_concurrency: Optional[int] = Field(default=None, description='导入+起机并发')
    fresh_cloud_import_concurrency: Optional[int] = Field(default=None, description='纯导入并发')
    fresh_cloud_import_attempts: Optional[int] = Field(default=None, description='导入重试次数')
    fresh_cloud_import_retry_delay_seconds: Optional[float] = Field(default=None, description='导入失败重试间隔')
    cleanup_stale_unregistered_clouds_before_import: bool = Field(default=True, description='导入前清理未注册旧云机')
    delete_failed_fresh_cloud: bool = Field(default=True, description='流程失败时删除新导入云机')
    switch_model_after_prepare: bool = Field(default=True, description='导入后是否切换机型')
    reset_app_on_fresh_cloud_initial: bool = Field(default=True, description='新云机首次就绪后是否清理 app 数据')


class BatchPersonaPreviewRequest(BaseModel):
    count: int = Field(default=1, ge=1, le=50, description='要预览的人设数量')
    gender: Optional[str] = Field(default='female', description='人设性别')
    age_range: Optional[str] = Field(default='25-28', description='年龄段')
    keyword_text: Optional[str] = Field(default=STANDARD_PROFILE_KEYWORD_TEXT, description='人设关键词')
    exclude_avatar_keys: List[str] = Field(default_factory=list, description='本次需要排除的头像key')
    exclude_nicknames: List[str] = Field(default_factory=list, description='本次需要排除的昵称')


class BatchRegisterRequest(BaseModel):
    """批量注册请求。"""
    workflow_mode: str = Field(default='fresh_cloud', description='任务来源：fresh_cloud/existing_devices')
    device_ids: List[int] = Field(default_factory=list, description='已有设备模式下的设备ID列表')
    sms_country: str = Field(default='netherlands', description='接码国家，如 netherlands/australia/england/portugal')
    sms_operator: Optional[str] = Field(default=None, description='接码运营商，如 virtual51/any')
    country_code: Optional[str] = Field(default=None, description='旧参数兼容：国家区号')
    sms_platform: str = Field(default='grizzly_sms', description='接码平台：grizzly_sms/fivesim')
    captcha_solver: str = Field(default='jshook', description='验证码方案：jshook/openai/manual')
    registration_script: str = Field(default='optimized', description='已固定使用项目内的 xiaohongshu_register_optimized.py，传入值仅兼容保留')
    jshook_command: Optional[str] = Field(default=None, description='jshook 命令')
    jshook_url: Optional[str] = Field(default=None, description='jshook 接口地址')
    captcha_ai_url: Optional[str] = Field(default=None, description='验证码 AI 识别服务 URL')
    captcha_ai_api_key: Optional[str] = Field(default=None, description='验证码 AI 识别服务 API Key')
    captcha_ai_timeout_seconds: Optional[float] = Field(default=None, description='验证码 AI 识别服务超时秒数')
    captcha_ai_prefer: bool = Field(default=True, description='是否优先走 AI 识别，失败再回退本地模板')
    captcha_upstream_base_url: Optional[str] = Field(default=None, description='上游 AI 兼容接口 URL')
    captcha_upstream_api_key: Optional[str] = Field(default=None, description='上游 AI 兼容接口 Key')
    captcha_upstream_model: Optional[str] = Field(default=None, description='上游 AI 模型')
    captcha_upstream_model_candidates: Optional[str] = Field(default=None, description='上游 AI 备用模型列表，逗号分隔')
    captcha_upstream_attempts: Optional[int] = Field(default=None, description='单模型尝试次数')
    non_interactive: bool = Field(default=True, description='后台任务默认非交互')
    concurrent: int = Field(default=1, description='并发数', ge=1, le=20)
    retry_times: int = Field(default=1, description='重试次数', ge=0, le=5)
    device_attempt_timeout_seconds: int = Field(default=2100, description='单设备总超时秒数', ge=600, le=7200)
    device_no_feedback_timeout_seconds: int = Field(default=420, description='无反馈超时秒数', ge=180, le=3600)
    device_watchdog_poll_seconds: int = Field(default=10, description='watchdog 轮询秒数', ge=5, le=60)
    resume_enabled: bool = Field(default=True, description='是否启用断点续跑')
    assign_proxy_before_register: bool = Field(default=True, description='注册前是否自动设置代理')
    proxy_provider: str = Field(default='benfuip', description='代理提供方')
    proxy_target_region: List[str] = Field(default_factory=list, description='代理目标省份/地域')
    proxy_target_city: List[str] = Field(default_factory=list, description='代理目标城市，可多选')
    proxy_region_match_source: Optional[str] = Field(default=None, description='地区匹配来源：provider_preferred/geo_only/provider_only/geo_preferred')
    proxy_prefer_city_match: Optional[bool] = Field(default=None, description='优先按城市匹配')
    proxy_city_fallback_to_region: Optional[bool] = Field(default=None, description='城市不命中时是否回退省份')
    require_proxy_region_match: Optional[bool] = Field(default=None, description='是否强制地区匹配')
    proxy_exclude_historical_used_ips: bool = Field(default=True, description='注册时排除历史已用 IP')
    canghaiip_bandwidth_priority: List[int] = Field(default_factory=lambda: [300, 200, 100], description='沧海代理带宽优先级')
    canghaiip_require_current_region_match: Optional[bool] = Field(default=None, description='沧海是否按真实出口地区严格校验')
    canghaiip_max_speedtest_candidates: Optional[int] = Field(default=None, description='沧海单轮最多测速候选数')
    benfuip_api_base_url: Optional[str] = Field(default=None, description='奔富代理 API base URL')
    benfuip_userid: Optional[str] = Field(default=None, description='奔富代理 userid')
    benfuip_apikey: Optional[str] = Field(default=None, description='奔富代理 apikey')
    benfuip_proxy_type: str = Field(default='socks5', description='奔富代理类型')
    benfuip_ipids: List[str] = Field(default_factory=list, description='奔富线路 ipid 列表')
    benfuip_live_exchange: bool = Field(default=True, description='是否先对奔富线路换线')
    benfuip_change_cityid: Optional[int] = Field(default=None, description='奔富换线目标 cityid；不传则按地区自动解析，0 为随机')
    benfuip_exchange_verify_attempts: Optional[int] = Field(default=None, description='奔富换线后检查新 IP 的次数')
    benfuip_exchange_verify_delay_seconds: Optional[float] = Field(default=None, description='奔富换线后检查新 IP 的间隔秒数')
    proxy_selection_attempts: int = Field(default=2, description='代理选择尝试次数', ge=1, le=12)
    proxy_speedtest_retry_limit: int = Field(default=1, description='代理测速失败后的重试次数', ge=0, le=8)
    proxy_selection_retry_delay_seconds: Optional[float] = Field(default=None, description='代理选择重试间隔秒数')
    proxy_max_latency_seconds: Optional[float] = Field(default=None, description='代理测速首包上限秒数')
    proxy_min_download_kbps: Optional[float] = Field(default=None, description='代理测速最低下载速度 KB/s')
    proxy_preferred_max_latency_seconds: Optional[float] = Field(default=None, description='优选代理首包上限秒数')
    proxy_preferred_min_download_kbps: Optional[float] = Field(default=None, description='优选代理最低下载速度 KB/s')
    proxy_test_timeout_seconds: Optional[float] = Field(default=None, description='代理测速超时秒数')
    proxy_same_ip_retest_attempts: Optional[int] = Field(default=None, description='同一代理测速失败后的复测次数')
    proxy_relax_after_speedtest_failures: Optional[int] = Field(default=None, description='测速失败多少次后放宽阈值')
    proxy_relaxed_max_latency_seconds: Optional[float] = Field(default=None, description='放宽后的代理首包上限秒数')
    proxy_relaxed_min_download_kbps: Optional[float] = Field(default=None, description='放宽后的代理最低下载速度 KB/s')
    fresh_cloud: Optional[BatchFreshCloudPlan] = Field(default=None, description='备份坑位注册配置')
    defaults: Optional[BatchRegisterDefaults] = Field(default=None, description='本批次默认资料/发布配置')
    accounts: List[BatchRegisterAccountPlan] = Field(default_factory=list, description='按设备配置的账号计划')


class BatchSetAvatarRequest(BaseModel):
    account_ids: List[int] = Field(..., description='账号ID列表', min_length=1)
    avatar_strategy: str = Field(..., description='头像策略: random/assign/upload')
    avatar_ids: Optional[List[int]] = Field(None, description='头像ID列表（assign策略时使用）')
    concurrent: int = Field(default=20, description='并发数', ge=1, le=50)


class BatchSetNicknameRequest(BaseModel):
    account_ids: List[int] = Field(..., description='账号ID列表', min_length=1)
    nickname_strategy: str = Field(..., description='昵称策略: random/import')
    nicknames: Optional[List[str]] = Field(None, description='昵称列表（import策略时使用）')
    concurrent: int = Field(default=20, description='并发数', ge=1, le=50)


class CaptchaAISettingsRequest(BaseModel):
    captcha_ai_url: Optional[str] = Field(default=None, description='本地 AI 服务 URL')
    captcha_ai_api_key: Optional[str] = Field(default=None, description='本地 AI 服务 Key')
    captcha_ai_timeout_seconds: Optional[float] = Field(default=None, description='本地 AI 服务超时')
    captcha_ai_prefer: bool = Field(default=True, description='是否优先走 AI')
    captcha_upstream_base_url: Optional[str] = Field(default=None, description='上游 AI 兼容接口 URL')
    captcha_upstream_api_key: Optional[str] = Field(default=None, description='上游 AI 兼容接口 Key')
    captcha_upstream_model: Optional[str] = Field(default=None, description='上游 AI 模型')
    captcha_upstream_model_candidates: Optional[str] = Field(default=None, description='上游 AI 备用模型列表')
    captcha_upstream_attempts: Optional[int] = Field(default=None, description='单模型尝试次数')


class RegisterSmsSettingsRequest(BaseModel):
    sms_country: str = Field(default='netherlands', description='默认接码国家')
    sms_platform: str = Field(default='grizzly_sms', description='默认接码平台')


async def _create_retry_batch_task(
    *,
    db: AsyncSession,
    background_tasks: BackgroundTasks,
    source_batch_id: str,
    original_config: dict,
    selected_devices: List[dict],
):
    if not selected_devices:
        raise HTTPException(status_code=400, detail='没有可用于补跑的账号')

    workflow_mode = str(original_config.get('workflow_mode') or 'fresh_cloud').strip().lower()
    retry_config = json.loads(json.dumps(original_config, ensure_ascii=False))
    raw_accounts = [dict(item) for item in (retry_config.get('accounts') or []) if isinstance(item, dict)]

    if workflow_mode == 'fresh_cloud':
        matched_accounts = []
        for plan in raw_accounts:
            if any(_plan_matches_device(plan, device_meta) for device_meta in selected_devices):
                matched_accounts.append(plan)
        if not matched_accounts:
            raise HTTPException(status_code=400, detail='未能从原批次配置里匹配到目标账号计划')
        retry_config['accounts'] = matched_accounts
        fresh_cloud = dict(retry_config.get('fresh_cloud') or {})
        target_indexes = []
        for plan in matched_accounts:
            try:
                target_index = int(plan.get('target_index'))
            except Exception:
                target_index = None
            if target_index and target_index not in target_indexes:
                target_indexes.append(target_index)
        if target_indexes:
            fresh_cloud['target_indexes'] = target_indexes
        retry_config['fresh_cloud'] = fresh_cloud
        if bool(retry_config.get('website_backup_slot_register')):
            _harden_retry_config_for_checkpoint_resume(
                retry_config,
                source_batch_id=source_batch_id,
                selected_devices=selected_devices,
            )
        task_info = await BatchRegisterService(db).create_batch_register_task(
            device_ids=[],
            config=retry_config,
        )
    else:
        selected_device_ids: List[int] = []
        filtered_accounts = []
        for item in selected_devices:
            try:
                selected_device_ids.append(int(item['device_id']))
            except Exception:
                continue
        for plan in raw_accounts:
            if any(_plan_matches_device(plan, device_meta) for device_meta in selected_devices):
                filtered_accounts.append(plan)
        if filtered_accounts:
            retry_config['accounts'] = filtered_accounts
        if bool(retry_config.get('website_backup_slot_register')):
            refreshed_device_ids = await _refresh_website_backup_register_devices(
                db,
                config=retry_config,
            )
            if refreshed_device_ids:
                selected_device_ids = refreshed_device_ids
            _harden_retry_config_for_checkpoint_resume(
                retry_config,
                source_batch_id=source_batch_id,
                selected_devices=selected_devices,
            )
        task_info = await BatchRegisterService(db).create_batch_register_task(
            device_ids=selected_device_ids,
            config=retry_config,
        )

    task_device_ids = [int(item['id']) for item in task_info.get('devices', []) if item.get('id') is not None]
    if not BatchRegisterService.schedule_batch_runner(task_info['batch_id'], task_device_ids, retry_config):
        background_tasks.add_task(
            _run_batch_register_task,
            task_info['batch_id'],
            task_device_ids,
            retry_config,
        )
    return task_info


@router.post('/register')
async def batch_register(
    request: BatchRegisterRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """创建批量注册任务。"""
    try:
        batch_service = BatchRegisterService(db)
        workflow_mode = str(request.workflow_mode or 'fresh_cloud').strip().lower()
        requested_workflow_mode = workflow_mode

        valid_devices = []
        if workflow_mode == 'existing_devices':
            for device_id in request.device_ids:
                device = await DeviceManager.get_device(db, device_id)
                if not device:
                    logger.warning(f"设备不存在: device_id={device_id}")
                    continue
                if device.status != DeviceStatus.ONLINE:
                    logger.warning(f"设备不在线: device_id={device_id}")
                    continue
                valid_devices.append(device)

            if not valid_devices:
                raise HTTPException(status_code=400, detail='已有设备模式下没有可用的在线设备')

        requested_captcha_solver = str(request.captcha_solver or 'jshook').strip().lower()
        # 网站注册恢复原来稳定的 jshook 主链路；旧页面/旧 payload 传 openai 时也不再让 AI 优先接管。
        captcha_solver = 'manual' if requested_captcha_solver == 'manual' else 'jshook'
        saved_captcha_settings = _load_captcha_ai_settings()

        sms_config = _resolve_register_request_sms(request)
        config = {
            'workflow_mode': workflow_mode,
            'sms_country': sms_config['sms_country'],
            'sms_operator': request.sms_operator,
            'country_code': request.country_code,
            'sms_platform': sms_config['sms_platform'],
            'sms_provider': sms_config['sms_provider'],
            'captcha_solver': captcha_solver,
            'registration_script': 'optimized',
            'jshook_command': request.jshook_command or saved_captcha_settings.get('jshook_command') or DEFAULT_JSHOOK_COMMAND,
            'jshook_url': request.jshook_url or saved_captcha_settings.get('jshook_url'),
            'captcha_ai_url': request.captcha_ai_url or saved_captcha_settings.get('captcha_ai_url'),
            'captcha_ai_api_key': request.captcha_ai_api_key or saved_captcha_settings.get('captcha_ai_api_key'),
            'captcha_ai_timeout_seconds': request.captcha_ai_timeout_seconds or saved_captcha_settings.get('captcha_ai_timeout_seconds'),
            'captcha_ai_prefer': True if request.captcha_ai_prefer is not False else False,
            'captcha_upstream_base_url': request.captcha_upstream_base_url or saved_captcha_settings.get('captcha_upstream_base_url'),
            'captcha_upstream_api_key': request.captcha_upstream_api_key or saved_captcha_settings.get('captcha_upstream_api_key'),
            'captcha_upstream_model': request.captcha_upstream_model or saved_captcha_settings.get('captcha_upstream_model'),
            'captcha_upstream_model_candidates': request.captcha_upstream_model_candidates or saved_captcha_settings.get('captcha_upstream_model_candidates'),
            'captcha_upstream_attempts': request.captcha_upstream_attempts or saved_captcha_settings.get('captcha_upstream_attempts'),
            'non_interactive': request.non_interactive,
            'concurrent': request.concurrent,
            'retry_times': request.retry_times,
            'device_attempt_timeout_seconds': request.device_attempt_timeout_seconds,
            'device_no_feedback_timeout_seconds': request.device_no_feedback_timeout_seconds,
            'device_watchdog_poll_seconds': request.device_watchdog_poll_seconds,
            'resume_enabled': request.resume_enabled,
            'assign_proxy_before_register': request.assign_proxy_before_register,
            'proxy_provider': request.proxy_provider,
            'proxy_target_region': request.proxy_target_region,
            'proxy_target_city': request.proxy_target_city,
            'proxy_region_match_source': request.proxy_region_match_source,
            'proxy_prefer_city_match': request.proxy_prefer_city_match,
            'proxy_city_fallback_to_region': request.proxy_city_fallback_to_region,
            'require_proxy_region_match': request.require_proxy_region_match,
            'proxy_exclude_historical_used_ips': request.proxy_exclude_historical_used_ips,
            'canghaiip_bandwidth_priority': request.canghaiip_bandwidth_priority,
            'canghaiip_require_current_region_match': request.canghaiip_require_current_region_match,
            'canghaiip_max_speedtest_candidates': request.canghaiip_max_speedtest_candidates,
            'benfuip_api_base_url': request.benfuip_api_base_url,
            'benfuip_userid': request.benfuip_userid,
            'benfuip_apikey': request.benfuip_apikey,
            'benfuip_proxy_type': request.benfuip_proxy_type,
            'benfuip_ipids': request.benfuip_ipids,
            'benfuip_live_exchange': request.benfuip_live_exchange,
            'benfuip_change_cityid': request.benfuip_change_cityid,
            'benfuip_exchange_verify_attempts': request.benfuip_exchange_verify_attempts,
            'benfuip_exchange_verify_delay_seconds': request.benfuip_exchange_verify_delay_seconds,
            'proxy_selection_attempts': request.proxy_selection_attempts,
            'proxy_speedtest_retry_limit': request.proxy_speedtest_retry_limit,
            'proxy_selection_retry_delay_seconds': request.proxy_selection_retry_delay_seconds,
            'proxy_max_latency_seconds': request.proxy_max_latency_seconds,
            'proxy_min_download_kbps': request.proxy_min_download_kbps,
            'proxy_preferred_max_latency_seconds': request.proxy_preferred_max_latency_seconds,
            'proxy_preferred_min_download_kbps': request.proxy_preferred_min_download_kbps,
            'proxy_test_timeout_seconds': request.proxy_test_timeout_seconds,
            'proxy_same_ip_retest_attempts': request.proxy_same_ip_retest_attempts,
            'proxy_relax_after_speedtest_failures': request.proxy_relax_after_speedtest_failures,
            'proxy_relaxed_max_latency_seconds': request.proxy_relaxed_max_latency_seconds,
            'proxy_relaxed_min_download_kbps': request.proxy_relaxed_min_download_kbps,
        }
        if config.get('captcha_ai_prefer') and not config.get('captcha_ai_url'):
            config['captcha_ai_url'] = DEFAULT_LOCAL_CAPTCHA_AI_URL
        if getattr(request, 'fresh_cloud', None):
            fresh_cloud_payload = request.fresh_cloud.model_dump(exclude_none=True)
            if fresh_cloud_payload:
                config['fresh_cloud'] = fresh_cloud_payload
        if getattr(request, 'defaults', None):
            defaults_payload = request.defaults.model_dump(exclude_none=True)
            if defaults_payload:
                config['defaults'] = defaults_payload
        if getattr(request, 'accounts', None):
            account_payloads = [
                item.model_dump(exclude_none=True)
                for item in request.accounts
                if item.model_dump(exclude_none=True)
            ]
            if account_payloads:
                config['accounts'] = account_payloads
        request_fields = _request_field_names(request)
        proxy_quality_overrides = {
            key: getattr(request, key)
            for key in REGISTER_REQUEST_PROXY_QUALITY_OVERRIDE_KEYS
            if key in request_fields and getattr(request, key) not in (None, '')
        }
        if proxy_quality_overrides:
            config['_request_proxy_quality_overrides'] = proxy_quality_overrides
        if requested_workflow_mode == 'fresh_cloud':
            target_meta = await _normalize_website_backup_register_targets(config, db)
            workflow_mode = 'existing_devices'
            _apply_website_backup_register_defaults(config)
            accounts = [item for item in (config.get('accounts') or []) if isinstance(item, dict)]
            device_ids = []
            for account in accounts:
                device_id = await _upsert_website_backup_register_device(
                    db,
                    batch_id='website',
                    account=account,
                    binding_by_slot=target_meta['binding_by_slot'],
                )
                if device_id is not None:
                    account['device_id'] = device_id
                    device_ids.append(device_id)
            config['accounts'] = accounts
            valid_devices = []
            for device_id in device_ids:
                device = await DeviceManager.get_device(db, device_id)
                if device:
                    valid_devices.append(device)
            if not valid_devices:
                raise HTTPException(status_code=400, detail='没有可用的备份注册坑位设备')

        config = await _hydrate_post_register_nurture_targets(config)
        _ensure_post_register_nurture_ai_comments_confirmed(config)
        tracking_summary = await ensure_target_note_links_tracked(
            db,
            config,
            source_label='注册后养号目标笔记',
        )

        task_info = await batch_service.create_batch_register_task(
            device_ids=[device.id for device in valid_devices],
            config=config,
        )
        task_info['tracking_import'] = tracking_summary

        task_device_ids = [int(item['id']) for item in task_info.get('devices', []) if item.get('id') is not None]
        if not BatchRegisterService.schedule_batch_runner(task_info['batch_id'], task_device_ids, config):
            background_tasks.add_task(
                _run_batch_register_task,
                task_info['batch_id'],
                task_device_ids,
                config,
            )

        return {
            'success': True,
            'message': '批量注册任务已创建',
            'data': task_info,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"创建批量注册任务失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get('/register/flow')
async def get_register_flow_definition():
    return {
        'success': True,
        'data': get_registration_flow_steps(),
    }


@router.get('/register/bootstrap')
async def get_register_bootstrap(db: AsyncSession = Depends(get_db)):
    sms_defaults = _load_register_standard_sms_defaults()
    sms_catalog = await asyncio.to_thread(get_xhs_sms_catalog, sms_defaults['sms_provider'])
    captcha_settings = _public_captcha_ai_settings(_load_captcha_ai_settings())
    default_proxy_provider = 'benfuip'
    slot_binding_map = await _runtime_register_bindings_by_slot(db, sync_before=True)
    slot_bindings = list(slot_binding_map.values())
    selectable_slot_bindings = [
        item
        for item in slot_bindings
        if item.get('slot') and _binding_is_register_selectable(item)
    ]
    target_slot_options = [int(item['slot']) for item in selectable_slot_bindings]
    default_target_indexes = [
        int(item['slot'])
        for item in selectable_slot_bindings
        if _binding_is_register_available(item)
    ]
    fresh_cloud_mode = 'existing_backup_slot'
    return {
        'success': True,
            'data': {
                'workflow_mode': 'fresh_cloud',
                'fresh_cloud': {
                'fresh_cloud_mode': fresh_cloud_mode,
                'template_cloud_name': settings.MYT_XHS_TEMPLATE_CLOUD_NAME or '',
                'template_backup_file': settings.MYT_XHS_TEMPLATE_BACKUP_FILE or '',
                'fresh_create_image': settings.MYT_XHS_CREATE_IMAGE_NAME or '',
                'fresh_create_dns': settings.MYT_XHS_CREATE_DNS or '',
                'local_model': settings.MYT_XHS_TARGET_MODEL or '',
                'target_slot_options': target_slot_options,
                'slot_bindings': slot_bindings,
                'preferred_target_index': default_target_indexes[0] if default_target_indexes else (target_slot_options[0] if target_slot_options else 7),
                'default_target_indexes': [],
                'auto_target_indexes': default_target_indexes,
                'fresh_cloud_prepare_concurrency': 1,
                'fresh_cloud_import_concurrency': 1,
            },
                'captcha': {
                'captcha_solver': 'jshook',
                'jshook_command': captcha_settings.get('jshook_command') or DEFAULT_JSHOOK_COMMAND,
                'jshook_url': captcha_settings.get('jshook_url') or '',
                'captcha_ai_url': captcha_settings.get('captcha_ai_url') or DEFAULT_LOCAL_CAPTCHA_AI_URL,
                'captcha_ai_api_key': captcha_settings.get('captcha_ai_api_key') or '',
                'captcha_ai_timeout_seconds': captcha_settings.get('captcha_ai_timeout_seconds') or 30.0,
                'captcha_ai_prefer': True if captcha_settings.get('captcha_ai_prefer') is not False else False,
                    'captcha_upstream_base_url': captcha_settings.get('captcha_upstream_base_url') or '',
                    'captcha_upstream_api_key': captcha_settings.get('captcha_upstream_api_key') or '',
                    'captcha_upstream_model': captcha_settings.get('captcha_upstream_model') or 'gpt-5.4-mini',
                    'captcha_upstream_model_candidates': captcha_settings.get('captcha_upstream_model_candidates') or '',
                    'captcha_upstream_attempts': captcha_settings.get('captcha_upstream_attempts') or 2,
                },
                'proxy': {
                    'assign_proxy_before_register': True,
                    'proxy_provider': 'benfuip',
                    'proxy_target_region': [],
                    'proxy_target_city': [],
                    **_build_proxy_region_options(),
                    'proxy_region_match_source': 'provider_preferred',
                    'proxy_prefer_city_match': False,
                    'proxy_city_fallback_to_region': True,
                    'require_proxy_region_match': True,
                    'proxy_exclude_historical_used_ips': True,
                    'canghaiip_bandwidth_priority': [300, 200, 100],
                    'canghaiip_require_current_region_match': True,
                    'canghaiip_max_speedtest_candidates': 4,
                    'benfuip_api_base_url': settings.BENFUIP_API_BASE_URL or 'https://api.benfuip.com',
                    'benfuip_userid': settings.BENFUIP_USERID or '',
                    'benfuip_apikey': '',
                    'benfuip_proxy_type': settings.BENFUIP_PROXY_TYPE or 'socks5',
                    'benfuip_ipids': [],
                    'benfuip_live_exchange': True,
                    'benfuip_change_cityid': 0,
                    'benfuip_exchange_verify_attempts': 2,
                    'benfuip_exchange_verify_delay_seconds': 1.0,
                    'proxy_selection_attempts': 2,
                    'proxy_speedtest_retry_limit': 1,
                },
                'recovery': {
                    'concurrent': 1,
                    'retry_times': 1,
                    'device_attempt_timeout_seconds': 2100,
                    'device_no_feedback_timeout_seconds': 900,
                    'device_watchdog_poll_seconds': 10,
                },
                'sms_catalog': sms_catalog,
                'sms_platform': sms_defaults['sms_platform'],
                'sms_provider': sms_defaults['sms_provider'],
                'sms_country': sms_defaults['sms_country'],
            },
        }


@router.post('/register/captcha-ai/settings')
async def save_register_captcha_ai_settings(request: CaptchaAISettingsRequest):
    try:
        payload = request.model_dump(exclude_none=True)
        saved = await asyncio.to_thread(_save_captcha_ai_settings, payload)
        return {
            'success': True,
            'message': 'AI 识别配置已保存',
            'data': _public_captcha_ai_settings(saved),
        }
    except Exception as exc:
        logger.exception(f"保存验证码 AI 配置失败: {exc}")
        raise HTTPException(status_code=500, detail=f'保存验证码 AI 配置失败: {exc}')


@router.post('/register/sms-settings')
async def save_register_sms_settings(request: RegisterSmsSettingsRequest):
    try:
        saved = await asyncio.to_thread(
            _save_register_standard_sms_defaults,
            request.sms_platform,
            request.sms_country,
        )
        return {
            'success': True,
            'message': '接码设置已保存',
            'data': saved,
        }
    except Exception as exc:
        logger.exception(f"保存接码设置失败: {exc}")
        raise HTTPException(status_code=500, detail=f'保存接码设置失败: {exc}')


@router.post('/register/captcha-ai/test')
async def test_register_captcha_ai_settings(request: CaptchaAISettingsRequest):
    try:
        current = _load_captcha_ai_settings()
        request_payload = request.model_dump(exclude_none=True)
        for key in ('captcha_ai_api_key', 'captcha_upstream_api_key'):
            if key in request_payload and not str(request_payload.get(key) or '').strip():
                request_payload[key] = current.get(key) or ''
        payload = _sanitize_captcha_ai_settings({
            **current,
            **request_payload,
        })
        from xhs_captcha_ai_service import OpenAICompatibleCaptchaSolver

        upstream_result = await asyncio.to_thread(
            OpenAICompatibleCaptchaSolver(
                {
                    'upstream_base_url': payload.get('captcha_upstream_base_url'),
                    'upstream_api_key': payload.get('captcha_upstream_api_key'),
                    'upstream_model': payload.get('captcha_upstream_model'),
                    'upstream_model_candidates': payload.get('captcha_upstream_model_candidates'),
                    'upstream_attempts': payload.get('captcha_upstream_attempts'),
                    'captcha_ai_timeout_seconds': payload.get('captcha_ai_timeout_seconds'),
                }
            ).test_connection
        )

        local_health = None
        captcha_ai_url = str(payload.get('captcha_ai_url') or '').strip()
        if captcha_ai_url:
            from urllib.parse import urlparse
            import requests

            parsed = urlparse(captcha_ai_url)
            health_url = f"{parsed.scheme or 'http'}://{parsed.hostname or '127.0.0.1'}:{parsed.port or 18081}/health"
            try:
                response = await asyncio.to_thread(requests.get, health_url, timeout=5)
                if response.ok:
                    local_health = response.json()
            except Exception:
                local_health = None

        return {
            'success': bool(upstream_result.get('success')),
            'message': 'AI 配置可用' if upstream_result.get('success') else 'AI 配置不可用',
            'data': {
                'upstream': upstream_result,
                'local_service_health': local_health,
            },
        }
    except Exception as exc:
        logger.exception(f"测试验证码 AI 配置失败: {exc}")
        raise HTTPException(status_code=500, detail=f'测试验证码 AI 配置失败: {exc}')


@router.get('/register/sms-catalog')
async def get_register_sms_catalog(
    provider: str = 'grizzly_sms',
    refresh: bool = False,
):
    try:
        catalog = await asyncio.to_thread(get_xhs_sms_catalog, provider, force_refresh=refresh)
        return {
            'success': True,
            'data': catalog,
        }
    except Exception as exc:
        logger.exception(f"获取接码国家目录失败: {exc}")
        raise HTTPException(status_code=500, detail=f'获取接码国家目录失败: {exc}')


@router.post('/register/persona-preview')
async def preview_register_personas(request: BatchPersonaPreviewRequest):
    try:
        from app.services.xhs_persona_service import XHSPersonaService

        count = int(request.count or 1)
        gender = str(request.gender or 'female').strip()
        age_range = str(request.age_range or '25-28').strip()
        keyword_text = str(request.keyword_text or STANDARD_PROFILE_KEYWORD_TEXT).strip()

        personas = await asyncio.to_thread(
            XHSPersonaService.generate_batch,
            count=count,
            gender=gender,
            age_range=age_range,
            keyword_text=keyword_text,
            exclude_avatar_keys=request.exclude_avatar_keys,
            exclude_nicknames=request.exclude_nicknames,
            remember_history=False,
        )

        items = []
        for persona in personas:
            avatar = persona['avatar']
            stored_asset = _store_binary_asset(
                kind='persona-preview',
                filename=avatar.filename,
                content=avatar.image_bytes,
            )
            items.append({
                'nickname': persona['nickname'],
                'avatar_path': stored_asset['absolute_path'],
                'avatar_url': stored_asset['public_url'],
                'gender': gender,
                'age_range': age_range,
                'keyword_text': keyword_text,
                'avatar_asset': stored_asset,
                'avatar_meta': dict(persona.get('avatar_meta') or {}),
            })

        return {
            'success': True,
            'data': {
                'count': len(items),
                'items': items,
            },
        }
    except Exception as exc:
        logger.exception(f"批量注册人设预览生成失败: {exc}")
        raise HTTPException(status_code=500, detail=f'生成人设预览失败: {exc}')


@router.post('/register/assets/upload')
async def upload_register_asset(
    kind: str = Form(default='note-image'),
    file: UploadFile = File(...),
):
    try:
        content = await file.read()
        if not content:
            raise HTTPException(status_code=400, detail='上传文件不能为空')
        if not str(file.content_type or '').startswith('image/'):
            raise HTTPException(status_code=400, detail='当前仅支持上传图片文件')

        asset = _store_binary_asset(
            kind=_safe_filename(kind or 'note-image'),
            filename=file.filename or 'asset.jpg',
            content=content,
        )
        return {
            'success': True,
            'data': asset,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"批量注册素材上传失败: {exc}")
        raise HTTPException(status_code=500, detail=f'上传素材失败: {exc}')


@router.get('/register/{batch_id}')
async def get_batch_register_status(
    batch_id: str,
    db: AsyncSession = Depends(get_db),
):
    try:
        batch_service = BatchRegisterService(db)
        status = await batch_service.get_batch_task_status(batch_id)
        if not status:
            raise HTTPException(status_code=404, detail='批量任务不存在')
        return {
            'success': True,
            'data': status,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"获取批量注册状态失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get('/register/{batch_id}/details')
async def get_batch_register_details(
    batch_id: str,
    db: AsyncSession = Depends(get_db),
):
    """获取每个设备的当前进度与步骤汇总。"""
    try:
        result = await db.execute(
            text(
                """
                SELECT tp.device_id, d.device_name, d.ip_address, d.port, d.api_version,
                       tp.status, tp.progress,
                       tp.message, tp.started_at, tp.completed_at, tp.updated_at,
                       d.remark, d.tags
                FROM task_progress tp
                JOIN devices d ON tp.device_id = d.id
                WHERE tp.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                ORDER BY tp.updated_at DESC, tp.created_at DESC
                """
            ),
            {'batch_id': batch_id},
        )
        rows = result.fetchall()
        if not rows:
            return {'success': True, 'data': []}

        log_rows = await db.execute(
            text(
                """
                SELECT device_id, stage, status, progress, message, payload, created_at, updated_at, id
                FROM task_progress_logs
                WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                ORDER BY updated_at DESC, created_at DESC, id DESC
                """
            ),
            {'batch_id': batch_id},
        )

        latest_by_device = {}
        latest_failed_by_device = {}
        step_counts = {}
        for row in log_rows.fetchall():
            device_id = row[0]
            step_counts[device_id] = step_counts.get(device_id, 0) + 1
            if device_id not in latest_by_device:
                latest_by_device[device_id] = row
            if str(row[2] or '').lower() == 'failed' and device_id not in latest_failed_by_device:
                latest_failed_by_device[device_id] = row

        details = []
        for row in rows:
            latest = latest_by_device.get(row[0])
            failed = latest_failed_by_device.get(row[0])
            row_status = str(row[5] or '').strip().lower()
            latest_is_failed = latest is not None and failed is not None and latest[8] == failed[8]
            failure_snapshot = (
                _build_failure_snapshot(failed)
                if row_status == 'failed' or latest_is_failed
                else None
            )
            device_plan_meta = _extract_device_plan_meta(remark=row[11], tags=row[12])
            result_snapshot = _extract_result_snapshot(latest[5] if latest else None)
            stage_failure_snapshot = None
            if result_snapshot.get('profile_success') is False:
                stage_failure_snapshot = {
                    'stage': 'post_register_profile',
                    'message': result_snapshot.get('profile_error'),
                    'error': result_snapshot.get('profile_error'),
                    'updated_at': _serialize_datetime(row[10]),
                }
            elif result_snapshot.get('nurture_success') is False:
                stage_failure_snapshot = {
                    'stage': 'post_register_nurture',
                    'message': result_snapshot.get('nurture_error'),
                    'error': result_snapshot.get('nurture_error'),
                    'updated_at': _serialize_datetime(row[10]),
                }
            elif result_snapshot.get('publish_success') is False:
                stage_failure_snapshot = {
                    'stage': 'post_register_publish',
                    'message': result_snapshot.get('publish_error'),
                    'error': result_snapshot.get('publish_error'),
                    'updated_at': _serialize_datetime(row[10]),
                }
            if failure_snapshot is None:
                failure_snapshot = stage_failure_snapshot
            elif stage_failure_snapshot and str(failure_snapshot.get('stage') or '').strip().lower() == 'completed':
                failure_snapshot.update(stage_failure_snapshot)
            if failure_snapshot is None and row_status == 'failed':
                failure_snapshot = {
                    'stage': latest[1] if latest else None,
                    'message': str(row[7] or '').strip(),
                    'error': str(row[7] or '').strip(),
                    'error_category': result_snapshot.get('error_category'),
                    'updated_at': _serialize_datetime(row[10]),
                }
            host_ip = device_plan_meta.get('host_ip') or row[2]
            api_port = device_plan_meta.get('api_port') or row[3]
            details.append(
                {
                    'device_id': row[0],
                    'device_name': row[1],
                    'ip_address': row[2],
                    'host_ip': host_ip,
                    'port': row[3],
                    'api_port': api_port,
                    'api_version': row[4],
                    'status': row[5],
                    'progress': row[6],
                    'message': row[7],
                    'started_at': _serialize_datetime(row[8]),
                    'completed_at': _serialize_datetime(row[9]),
                    'updated_at': _serialize_datetime(row[10]),
                    'current_stage': latest[1] if latest else None,
                    'current_stage_status': latest[2] if latest else None,
                    'current_stage_progress': latest[3] if latest else row[6],
                    'target_index': device_plan_meta.get('target_index'),
                    'local_target_index': device_plan_meta.get('local_target_index'),
                    'wave_index': device_plan_meta.get('wave_index'),
                    'account_index': device_plan_meta.get('account_index'),
                    'plan_key': device_plan_meta.get('plan_key'),
                    'plan_label': device_plan_meta.get('plan_label'),
                    'cloud_name': device_plan_meta.get('cloud_name'),
                    'host_api_url': device_plan_meta.get('host_api_url'),
                    'adb_port': device_plan_meta.get('adb_port'),
                    'step_count': step_counts.get(row[0], 0),
                    'failure_stage': failure_snapshot.get('stage') if failure_snapshot else None,
                    'failure_reason': failure_snapshot.get('error') if failure_snapshot else None,
                    'failure_message': failure_snapshot.get('message') if failure_snapshot else None,
                    'failure_updated_at': failure_snapshot.get('updated_at') if failure_snapshot else None,
                    'registration_phone': result_snapshot.get('registration_phone'),
                    'nickname': result_snapshot.get('nickname'),
                    'xhs_user_id': result_snapshot.get('xhs_user_id'),
                    'published_link': result_snapshot.get('published_link'),
                    'checkpoint_path': result_snapshot.get('checkpoint_path'),
                    'log_file': result_snapshot.get('log_file'),
                    'profile_success': result_snapshot.get('profile_success'),
                    'nurture_success': result_snapshot.get('nurture_success'),
                    'publish_success': result_snapshot.get('publish_success'),
                    'attempts': result_snapshot.get('attempts'),
                    'max_attempts': result_snapshot.get('max_attempts'),
                    'error_category': result_snapshot.get('error_category'),
                }
            )

        return {
            'success': True,
            'data': details,
        }
    except Exception as exc:
        logger.exception(f"获取批量注册详情失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get('/register/{batch_id}/details/{device_id}/steps')
async def get_batch_register_device_steps(
    batch_id: str,
    device_id: int,
    db: AsyncSession = Depends(get_db),
):
    """返回单台设备的完整注册步骤时间线。"""
    try:
        result = await db.execute(
            text(
                """
                SELECT stage, status, progress, message, payload, created_at, updated_at, id
                FROM task_progress_logs
                WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND device_id = :device_id
                ORDER BY created_at ASC, id ASC
                """
            ),
            {'batch_id': batch_id, 'device_id': device_id},
        )

        rows = result.fetchall()
        items = []
        latest_failed_row = None
        for row in rows:
            payload = _parse_progress_payload(row[4])
            if str(row[1] or '').lower() == 'failed':
                latest_failed_row = row
            items.append(
                {
                    'stage': row[0],
                    'status': row[1],
                    'progress': row[2],
                    'message': row[3],
                    'error': _extract_error_text(payload, row[3]),
                    'payload': payload,
                    'created_at': _serialize_datetime(row[5]),
                    'updated_at': _serialize_datetime(row[6]),
                    'id': row[7],
                }
            )

        summary = _build_failure_snapshot(latest_failed_row)

        return {
            'success': True,
            'data': {
                'device_id': device_id,
                'steps': items,
                'summary': summary,
                'flow_steps': get_registration_flow_steps(),
            },
        }
    except Exception as exc:
        logger.exception(f"获取设备注册步骤失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post('/register/{batch_id}/retry-failed')
async def retry_failed_batch_register(
    batch_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """基于原批次配置，仅补跑失败账号。"""
    try:
        original_config = await _load_batch_task_config(db, batch_id)
        if not original_config:
            raise HTTPException(status_code=404, detail='原批次配置不存在')

        failed_result = await db.execute(
            text(
                """
                SELECT tp.device_id, d.device_name, d.remark, d.tags
                FROM task_progress tp
                JOIN devices d ON tp.device_id = d.id
                WHERE tp.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND tp.status = 'failed'
                ORDER BY tp.updated_at DESC, tp.created_at DESC
                """
            ),
            {'batch_id': batch_id},
        )
        failed_rows = failed_result.fetchall()
        if not failed_rows:
            raise HTTPException(status_code=400, detail='当前批次没有失败账号，无需补跑')

        failed_devices = []
        for row in failed_rows:
            device_meta = _extract_device_plan_meta(remark=row[2], tags=row[3])
            device_meta.update({
                'device_id': row[0],
                'device_name': row[1],
            })
            failed_devices.append(device_meta)
        task_info = await _create_retry_batch_task(
            db=db,
            background_tasks=background_tasks,
            source_batch_id=batch_id,
            original_config=original_config,
            selected_devices=failed_devices,
        )

        return {
            'success': True,
            'message': '失败账号补跑批次已创建',
            'data': {
                **task_info,
                'source_batch_id': batch_id,
                'retry_failed_count': len(failed_rows),
            },
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"创建失败补跑批次失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post('/register/{batch_id}/retry-device/{device_id}')
async def retry_single_batch_register_device(
    batch_id: str,
    device_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """基于原批次配置，仅补跑单个账号。"""
    try:
        original_config = await _load_batch_task_config(db, batch_id)
        if not original_config:
            raise HTTPException(status_code=404, detail='原批次配置不存在')

        device_result = await db.execute(
            text(
                """
                SELECT tp.device_id, d.device_name, d.remark, d.tags
                FROM task_progress tp
                JOIN devices d ON tp.device_id = d.id
                WHERE tp.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND tp.device_id = :device_id
                LIMIT 1
                """
            ),
            {'batch_id': batch_id, 'device_id': device_id},
        )
        row = device_result.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='未找到该账号对应的批次记录')

        device_meta = _extract_device_plan_meta(remark=row[2], tags=row[3])
        device_meta.update({
            'device_id': row[0],
            'device_name': row[1],
        })

        task_info = await _create_retry_batch_task(
            db=db,
            background_tasks=background_tasks,
            source_batch_id=batch_id,
            original_config=original_config,
            selected_devices=[device_meta],
        )

        return {
            'success': True,
            'message': '单账号补跑批次已创建',
            'data': {
                **task_info,
                'source_batch_id': batch_id,
                'retry_device_id': device_id,
            },
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"创建单账号补跑批次失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post('/set-avatar')
async def batch_set_avatar(
    request: BatchSetAvatarRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    return {
        'success': True,
        'message': '批量设置头像功能开发中',
        'data': {
            'batch_id': 'avatar_placeholder',
            'total_count': len(request.account_ids),
        },
    }


@router.post('/set-nickname')
async def batch_set_nickname(
    request: BatchSetNicknameRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    return {
        'success': True,
        'message': '批量设置昵称功能开发中',
        'data': {
            'batch_id': 'nickname_placeholder',
            'total_count': len(request.account_ids),
        },
    }


@router.get('/tasks')
async def list_batch_tasks(
    task_type: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    try:
        where_clauses = ['1=1']
        params = {}
        if task_type:
            where_clauses.append('task_type = :task_type')
            params['task_type'] = task_type
        if status:
            where_clauses.append('status = :status')
            params['status'] = status

        where_sql = ' AND '.join(where_clauses)
        count_result = await db.execute(text(f'SELECT COUNT(*) FROM batch_tasks WHERE {where_sql}'), params)
        total = count_result.scalar() or 0

        params['limit'] = limit
        params['offset'] = offset
        result = await db.execute(
            text(
                f"""
                SELECT batch_id, task_type, total_count, success_count, failed_count,
                       running_count, progress_percentage, status, summary, created_at,
                       started_at, completed_at, updated_at
                FROM batch_tasks
                WHERE {where_sql}
                ORDER BY created_at DESC
                LIMIT :limit OFFSET :offset
                """
            ),
            params,
        )
        rows = result.fetchall()

        tasks = [
            {
                'batch_id': row[0],
                'task_type': row[1],
                'total_count': row[2],
                'success_count': row[3],
                'failed_count': row[4],
                'running_count': row[5],
                'progress_percentage': float(row[6]) if row[6] else 0,
                'status': row[7],
                'summary': row[8],
                'created_at': _serialize_datetime(row[9]),
                'started_at': _serialize_datetime(row[10]),
                'completed_at': _serialize_datetime(row[11]),
                'updated_at': _serialize_datetime(row[12]),
            }
            for row in rows
        ]

        return {
            'success': True,
            'data': tasks,
            'pagination': {
                'limit': limit,
                'offset': offset,
                'total': total,
            },
        }
    except Exception as exc:
        logger.exception(f"获取批量任务列表失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.delete('/tasks/{batch_id}')
async def cancel_batch_task(
    batch_id: str,
    db: AsyncSession = Depends(get_db),
):
    try:
        stop_requested = BatchRegisterService.request_cancel(batch_id)
        await db.execute(
            text(
                """
                UPDATE batch_tasks
                SET status = 'cancelled',
                    running_count = 0,
                    updated_at = CURRENT_TIMESTAMP
                WHERE batch_id = :batch_id AND status IN ('pending', 'running')
                """
            ),
            {'batch_id': batch_id},
        )
        await db.execute(
            text(
                """
                UPDATE task_progress
                SET status = 'cancelled',
                    completed_at = COALESCE(completed_at, CURRENT_TIMESTAMP),
                    updated_at = CURRENT_TIMESTAMP
                WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND status IN ('pending', 'running')
                """
            ),
            {'batch_id': batch_id},
        )
        await db.execute(
            text(
                """
                UPDATE devices
                SET current_task_status = 'cancelled',
                    updated_at = CURRENT_TIMESTAMP
                WHERE id IN (
                    SELECT device_id
                    FROM task_progress
                    WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                      AND device_id IS NOT NULL
                )
                  AND COALESCE(current_task_status, '') IN ('pending', 'running')
                """
            ),
            {'batch_id': batch_id},
        )
        await db.commit()
        await cache_service.delete(f'batch:progress:{batch_id}')
        return {
            'success': True,
            'message': '批量任务已暂停/停止',
            'data': {
                'batch_id': batch_id,
                'stop_requested': stop_requested,
            },
        }
    except Exception as exc:
        logger.exception(f"取消批量任务失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post('/register/{batch_id}/pause')
async def pause_batch_register_task(
    batch_id: str,
    db: AsyncSession = Depends(get_db),
):
    return await cancel_batch_task(batch_id=batch_id, db=db)
