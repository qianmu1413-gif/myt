from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import ipaddress
import json
import mimetypes
import re
import shutil
import socket
from datetime import datetime
from pathlib import Path
from typing import Any, List, Optional
from urllib.parse import urlparse
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import BaseModel, Field
import requests
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.account import Account
from app.models.account_runtime_binding import AccountRuntimeBinding
from app.models.cloud_instance import CloudInstance
from app.models.device import Device
from app.models.slot import Slot
from app.services.account_manager import AccountManager
from app.services.account_overview_service import AccountOverviewService
from app.services.batch_nurture_service import BatchNurtureService, run_batch_nurture_task
from app.services.batch_publish_service import BatchPublishService, run_batch_publish_task
from app.services.content_ai_service import ContentAIService
from app.services.content_reference_service import ContentReferenceService
from app.services.published_tracking_service import ensure_target_note_links_tracked
from app.services.xhs_hotspot_image_cache import materialize_note_image_fields
from app.services.xhs_slot_proxy_binding_service import XHSSlotProxyBindingService
from app.api.v1.nurturing import _ensure_ai_comments_confirmed, _ensure_target_links_have_keywords
from app.services.xhs_publish_defaults import (
    DEFAULT_PUBLISH_ALBUM_NAME,
    DEFAULT_PUBLISH_REMOTE_ALBUM_DIR,
)

router = APIRouter()
RUN_LOGS_DIR = (Path(__file__).resolve().parents[4] / 'run-logs').resolve()
ACCOUNT_OPS_ASSET_ROOT = RUN_LOGS_DIR / 'account-ops-assets'
ACCOUNT_OPS_ASSET_ROOT.mkdir(parents=True, exist_ok=True)
MAX_PUBLISH_ASSET_BYTES = 12 * 1024 * 1024
PUBLISH_ASSET_ALLOWED_PREFIXES = (
    ('account-ops-assets',),
    ('batch-register-assets',),
    ('content-studio-seeds',),
    ('cover-studio',),
)
HISTORY_IMPORT_MIN_INTERVAL_SECONDS = 60
MANUAL_TRACK_PREVIEW_FETCH_TIMEOUT_SECONDS = 30
MANUAL_TRACK_COMMENT_TIMEOUT_SECONDS = 20
_HISTORY_IMPORT_LOCK = asyncio.Lock()
_HISTORY_IMPORT_LAST_RUN_AT: Optional[datetime] = None
_HISTORY_IMPORT_LAST_RESULT: dict[str, int] = {}
_HISTORY_SCAN_LINK_MARKERS = ('xhslink.com/', 'xiaohongshu.com/discovery/item/', 'rednote.com/explore/')
_HISTORY_SCAN_EXTRA_PATHS: tuple[str, ...] = ()
_HISTORY_SCAN_PATHS_SIGNATURE: tuple[tuple[str, int, int], ...] = ()
_HISTORY_SCAN_SIGNATURE: tuple[tuple[str, int, int], ...] = ()
_HISTORY_SCAN_CACHE: list[dict[str, Any]] = []
_HISTORY_SCAN_CACHE_HIT = False


class AccountOpsPublishDefaults(BaseModel):
    enabled: bool = Field(default=True)
    mode: str = Field(default='publish')
    title: Optional[str] = Field(default=None)
    body: Optional[str] = Field(default=None)
    combined_text: Optional[str] = Field(default=None)
    topics: List[str] = Field(default_factory=list)
    topics_text: Optional[str] = Field(default=None)
    cover_image: Optional[str] = Field(default=None)
    cover_asset: Optional[dict] = Field(default=None)
    image_assets: List[dict] = Field(default_factory=list)
    images: List[str] = Field(default_factory=list)
    images_text: Optional[str] = Field(default=None)
    remote_album_dir: Optional[str] = Field(default=DEFAULT_PUBLISH_REMOTE_ALBUM_DIR)
    album_name: Optional[str] = Field(default=DEFAULT_PUBLISH_ALBUM_NAME)
    timeout_seconds: int = Field(default=420, ge=30, le=900)
    fail_pipeline_on_error: bool = Field(default=True)


class AccountOpsNurtureSearchTask(BaseModel):
    keyword: Optional[str] = Field(default=None)
    target_users: List[str] = Field(default_factory=list)
    note_title_keywords: List[str] = Field(default_factory=list)
    target_note_specs: List[dict[str, Any]] = Field(default_factory=list)


class AccountOpsNurtureDefaults(BaseModel):
    enabled: bool = Field(default=False)
    restore_slot_keys: List[str] = Field(default_factory=list)
    restore_slot_indexes: List[int] = Field(default_factory=list)
    target_note_urls: List[str] = Field(default_factory=list)
    target_note_specs: List[dict[str, Any]] = Field(default_factory=list)
    target_note_source: Optional[str] = Field(default=None)
    search_tasks: List[AccountOpsNurtureSearchTask] = Field(default_factory=list)
    search_task_text: Optional[str] = Field(default=None)
    preserve_search_tasks: bool = Field(default=False)
    merge_same_keyword_targets: bool = Field(default=True)
    random_search_keywords: List[str] = Field(default_factory=list)
    clear_inherited_fields: List[str] = Field(default_factory=list)
    duration_minutes: float = Field(default=18.0, ge=1.0, le=180.0)
    mixed_targeted_ratio_percent: Optional[int] = Field(default=None, ge=0, le=100)
    mixed_home_feed_ratio_percent: int = Field(default=62, ge=0, le=100)
    random_search_switch_probability_percent: int = Field(default=75, ge=0, le=100)
    target_notes_per_user: int = Field(default=1, ge=1, le=10)
    search_max_scrolls: int = Field(default=18, ge=3, le=60)
    min_dwell_seconds: float = Field(default=5.0, ge=1.0, le=60.0)
    max_dwell_seconds: float = Field(default=12.0, ge=2.0, le=120.0)
    min_note_swipes: int = Field(default=1, ge=0, le=10)
    max_note_swipes: int = Field(default=4, ge=0, le=20)
    max_iterations: int = Field(default=5, ge=1, le=9999)
    iteration_gap_seconds: float = Field(default=8.0, ge=1.0, le=120.0)
    max_consecutive_failures: int = Field(default=0, ge=0, le=20)
    like: bool = Field(default=True)
    collect: bool = Field(default=True)
    follow_author: bool = Field(default=True)
    fast_action_confirm: bool = Field(default=True)
    browse_only: bool = Field(default=False)
    browse_entry_mode: str = Field(default='search')
    comment_generation_mode: str = Field(default='ai_from_note')
    comment_preview_confirmed: bool = Field(default=False)
    comment_style: str = Field(default='natural')
    comment_pool: List[str] = Field(default_factory=list)
    max_comments: Optional[int] = Field(default=None, ge=0, le=20)
    stop_cloud_after_run: bool = Field(default=True)
    require_location_sync: bool = Field(default=True)
    proxy_provider: str = Field(default='benfuip')
    proxy_protocol: str = Field(default='socks5')
    proxy_type: int = Field(default=2)
    proxy_warmup_seconds: float = Field(default=3.0, ge=0.0, le=30.0)
    benfuip_api_base_url: Optional[str] = Field(default=None)
    benfuip_userid: Optional[str] = Field(default=None)
    benfuip_apikey: Optional[str] = Field(default=None)
    benfuip_proxy_type: str = Field(default='socks5')
    benfuip_ipids: List[str] = Field(default_factory=list)
    benfuip_live_exchange: bool = Field(default=False)
    benfuip_change_cityid: Optional[int] = Field(default=0)
    canghaiip_exchange_attempts: int = Field(default=1, ge=1, le=5)
    proxy_selection_attempts: int = Field(default=1, ge=1, le=5)
    proxy_speedtest_retry_limit: int = Field(default=1, ge=0, le=3)
    proxy_retry_only_on_speedtest: bool = Field(default=True)
    proxy_selection_retry_delay_seconds: float = Field(default=6.0, ge=1.0, le=30.0)
    proxy_speedtest_settle_seconds: float = Field(default=8.0, ge=0.0, le=30.0)
    proxy_same_ip_retest_attempts: int = Field(default=2, ge=0, le=5)
    proxy_same_ip_retest_delay_seconds: float = Field(default=5.0, ge=0.0, le=30.0)
    device_ready_timeout_seconds: int = Field(default=240, ge=60, le=600)
    device_ready_check_interval_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    device_ready_stable_checks: int = Field(default=1, ge=1, le=5)
    fingerprint_sync_attempts: int = Field(default=2, ge=1, le=4)
    fingerprint_sync_retry_delay_seconds: float = Field(default=2.5, ge=0.0, le=15.0)
    continue_on_fingerprint_sync_error: bool = Field(default=True)
    proxy_bandwidth_priority: List[int] = Field(default_factory=lambda: [300, 200, 100])
    fallback_target_region: List[str] = Field(default_factory=list)


class AccountOpsDefaults(BaseModel):
    publish: AccountOpsPublishDefaults = Field(default_factory=AccountOpsPublishDefaults)
    nurture: AccountOpsNurtureDefaults = Field(default_factory=AccountOpsNurtureDefaults)


class AccountOpsOverride(BaseModel):
    account_id: int = Field(..., ge=1)
    publish: Optional[AccountOpsPublishDefaults] = Field(default=None)
    nurture: Optional[AccountOpsNurtureDefaults] = Field(default=None)


class AccountOpsPublishBatchRequest(BaseModel):
    account_ids: List[int] = Field(default_factory=list)
    concurrent: int = Field(default=2, ge=1, le=10)
    stop_cloud_after_run: bool = Field(default=False)
    defaults: AccountOpsDefaults = Field(default_factory=AccountOpsDefaults)
    overrides: List[AccountOpsOverride] = Field(default_factory=list)


class AccountOpsNurtureBatchRequest(BaseModel):
    account_ids: List[int] = Field(default_factory=list)
    concurrent: int = Field(default=2, ge=1, le=10)
    defaults: AccountOpsDefaults = Field(default_factory=AccountOpsDefaults)
    overrides: List[AccountOpsOverride] = Field(default_factory=list)


class AccountOpsBatchListParams(BaseModel):
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)
    task_type: Optional[str] = Field(default=None)


class AccountOpsDirectPublishRequest(BaseModel):
    client_note_id: str = Field(..., min_length=1, max_length=191)
    source_project_id: Optional[str] = Field(default=None, max_length=191)
    source_project_name: Optional[str] = Field(default=None, max_length=255)
    note_title: str = Field(..., min_length=1, max_length=255)
    note_body: str = Field(default='')
    topics: List[str] = Field(default_factory=list)
    account_id: int = Field(..., ge=1)
    cover_image: Optional[str] = Field(default=None)
    image_urls: List[str] = Field(default_factory=list)
    remote_album_dir: Optional[str] = Field(default=DEFAULT_PUBLISH_REMOTE_ALBUM_DIR)
    album_name: Optional[str] = Field(default=DEFAULT_PUBLISH_ALBUM_NAME)
    timeout_seconds: int = Field(default=420, ge=30, le=900)


class AccountOpsManualTrackRequest(BaseModel):
    target_type: str = Field(default='note')
    target: str = Field(..., min_length=1, max_length=1000)
    category: Optional[str] = Field(default=None, max_length=64)
    note: Optional[str] = Field(default=None, max_length=1000)
    title: Optional[str] = Field(default=None, max_length=255)
    ai_comments: List[str] = Field(default_factory=list)
    note_snapshot: Optional[dict[str, Any]] = Field(default=None)
    generate_comments: bool = True


class AccountOpsManualTrackPreviewRequest(BaseModel):
    target_type: str = Field(default='note')
    target: str = Field(..., min_length=1, max_length=1000)
    category: Optional[str] = Field(default=None, max_length=64)
    note: Optional[str] = Field(default=None, max_length=1000)
    title: Optional[str] = Field(default=None, max_length=255)
    comment_style: str = Field(default='natural', max_length=32)
    max_comments: int = Field(default=3, ge=1, le=8)
    generate_comments: bool = True
    refresh_comments: bool = False


class AccountOpsManualTrackUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=255)
    note: Optional[str] = Field(default=None, max_length=1000)
    category: Optional[str] = Field(default=None, max_length=64)
    ai_comments: List[str] = Field(default_factory=list)


def _safe_filename(name: str) -> str:
    normalized = re.sub(r"[^0-9A-Za-z._-]+", "-", str(name or "").strip()).strip("-._")
    return normalized or 'asset'


def _normalize_published_note_link(value: Any) -> str:
    text_value = _trim_text(value)
    if not text_value:
        return ''
    text_value = text_value.strip().strip('"\'')
    text_value = text_value.rstrip('\\).]},;，。')
    text_value = text_value.replace('\\/', '/')
    embedded = re.search(
        r'(?:https?://)?(?:www\.)?(?:xhslink\.com|xhslink\.cn|xiaohongshu\.com|xiaohongshu\.cn|rednote\.com)/[^\s，。；;）)】\]]+',
        text_value,
        re.IGNORECASE,
    )
    if embedded:
        text_value = embedded.group(0).rstrip('\\).]},;，。')
        if not re.match(r'^https?://', text_value, re.IGNORECASE):
            text_value = f'https://{text_value}'
    return text_value


def _build_asset_public_url(path: Path) -> str:
    relative = path.resolve().relative_to(RUN_LOGS_DIR)
    return f"/message-assets/{relative.as_posix()}"


DIRECT_PUBLISH_STATUS_READY = {'queued', 'publishing', 'published'}


def _trim_text(value: Any) -> str:
    return str(value or '').strip()


def _normalize_direct_topics(values: Any) -> List[str]:
    items: List[str] = []
    raw_values = values if isinstance(values, (list, tuple, set)) else [values]
    for raw in raw_values:
        text_value = _trim_text(raw)
        if not text_value:
            continue
        for part in re.split(r'[\n,，]+', text_value.replace('#', ',')):
            topic = _trim_text(part).lstrip('#')
            if topic and topic not in items:
                items.append(topic)
    return items


def _split_text_list(value: Any) -> List[str]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        raw_items = [_trim_text(item) for item in value]
    else:
        raw_items = [_trim_text(item) for item in re.split(r'[\n,，]+', str(value or ''))]
    result: List[str] = []
    for item in raw_items:
        if item and item not in result:
            result.append(item)
    return result


def _normalize_direct_dispatch_status(batch_status: Any, detail_status: Any) -> str:
    detail_value = _trim_text(detail_status).lower()
    batch_value = _trim_text(batch_status).lower()
    if detail_value == 'success' or batch_value in {'completed', 'success'}:
        return 'published'
    if detail_value == 'failed' or batch_value in {'failed', 'cancelled'}:
        return 'failed'
    if detail_value == 'running' or batch_value == 'running':
        return 'publishing'
    return 'queued'


def _slugish(value: Any, *, fallback: str = 'manual') -> str:
    normalized = re.sub(r"[^0-9A-Za-z._-]+", "-", _trim_text(value)).strip("-._").lower()
    return normalized[:72] or fallback


def _suggest_tracking_category(*values: Any) -> str:
    text_value = ' '.join(_trim_text(value).lower() for value in values if _trim_text(value))
    rules = [
        ('旅游小团', ('旅游', '旅行', '云南', '新疆', '西藏', '纯玩', '小团', '跟团', '自由行', '攻略', '行程')),
        ('本地生活', ('探店', '餐厅', '美食', '咖啡', '民宿', '酒店', '周末', '团购')),
        ('种草带货', ('好物', '测评', '开箱', '同款', '买', '避雷', '推荐', '清单')),
        ('账号对标', ('博主', '达人', '主页', 'profile', 'user/profile', 'author')),
    ]
    for label, keywords in rules:
        if any(keyword in text_value for keyword in keywords):
            return label
    return '常规追踪'


def _manual_track_id(target_type: str, target: str) -> str:
    clean_type = _slugish(target_type, fallback='target')
    digest = hashlib.sha1(_trim_text(target).encode('utf-8', errors='ignore')).hexdigest()[:14]
    return f'manual-track-{clean_type}-{digest}'


def _guess_manual_note_id(target: str) -> str:
    clean_target = _trim_text(target)
    patterns = [
        r'/discovery/item/([A-Za-z0-9]+)',
        r'/explore/([A-Za-z0-9]+)',
        r'xhsdiscover://item/([A-Za-z0-9]+)',
    ]
    for pattern in patterns:
        match = re.search(pattern, clean_target, re.IGNORECASE)
        if match:
            return match.group(1)
    try:
        parsed = urlparse(clean_target)
        tail = parsed.path.split('/')[-1]
    except Exception:
        tail = clean_target.split('/')[-1]
    return re.sub(r'[^A-Za-z0-9]+', '', tail or '')[:32]


def _manual_track_placeholder_snapshot(
    *,
    target: str,
    category: str,
    note: str = '',
    fetch_error: str = '',
    status: str = 'placeholder',
) -> dict[str, Any]:
    note_id = _guess_manual_note_id(target)
    short_id = note_id[-8:] if note_id else '未知'
    return {
        'source_url': target,
        'source_note_id': note_id,
        'author_name': '',
        'author_id': '',
        'author_red_id': '',
        'author_avatar_url': '',
        'title': f'待补全对标笔记 {short_id}',
        'body_text': note or '已先保存链接，后台可继续补全正文、图片和互动数据。',
        'cover_image_url': '',
        'image_urls': [],
        'engagement': {},
        'comment_preview': [],
        'tags': [category] if category else [],
        'fetch_status': status,
        'fetch_error': fetch_error or None,
        'fetched_at': datetime.utcnow().isoformat(timespec='seconds'),
    }


def _build_manual_track_payload(
    *,
    target_type: str,
    target: str,
    category: str,
    note: str,
    snapshot: Optional[dict[str, Any]] = None,
    fetch_error: str = '',
    ai_comments: Optional[list[str]] = None,
    comment_source: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        'channel': 'manual_tracking',
        'tracking_type': target_type,
        'tracking_target': target,
        'tracking_category': category,
        'operator_note': note,
        'created_from': 'published_tracker',
        'tracked_at': datetime.utcnow().isoformat(timespec='seconds'),
    }
    if snapshot:
        payload['note_snapshot'] = snapshot
    if fetch_error:
        payload['note_snapshot_error'] = fetch_error
    comments = _unique_text_values(ai_comments or [])[:8]
    if comments:
        payload['ai_comments'] = comments
    if comment_source:
        payload['comment_source'] = comment_source
    return payload


async def _generate_track_comments(
    snapshot: Optional[dict[str, Any]],
    *,
    style: str = 'natural',
    count: int = 3,
) -> dict[str, Any]:
    if not isinstance(snapshot, dict):
        return {'comments': [], 'provider_status': 'unavailable', 'source': 'empty_snapshot'}
    note = {
        'title': snapshot.get('title') or '',
        'body_text': snapshot.get('body_text') or '',
        'author_name': snapshot.get('author_name') or '',
        'author_id': snapshot.get('author_id') or '',
        'tags': snapshot.get('tags') or [],
        'comment_preview': snapshot.get('comment_preview') or [],
    }
    result: dict[str, Any] = {}
    for attempt in range(2):
        try:
            result = await asyncio.wait_for(
                ContentAIService.generate_note_comments(
                    note,
                    style=style,
                    count=max(1, min(int(count or 3), 8)),
                ),
                timeout=MANUAL_TRACK_COMMENT_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            if attempt == 0:
                await asyncio.sleep(0.25)
                continue
            return {
                'comments': [],
                'provider_status': f'gpt_timeout:{MANUAL_TRACK_COMMENT_TIMEOUT_SECONDS:g}s',
                'source': 'gateway_timeout',
            }
        status = str(result.get('provider_status') or '')
        if result.get('comments') or not status.startswith('gpt_error:') or attempt > 0:
            break
        await asyncio.sleep(0.25)
    comments = _unique_text_values(result.get('comments') or [])[: max(1, min(int(count or 3), 8))]
    return {
        'comments': comments,
        'provider_status': result.get('provider_status'),
        'source': result.get('source'),
    }


async def _preview_manual_track_target(
    *,
    target_type: str,
    target: str,
    category: str,
    note: str = '',
    comment_style: str = 'natural',
    max_comments: int = 3,
    title_override: str = '',
    ai_comments: Optional[list[str]] = None,
    snapshot_override: Optional[dict[str, Any]] = None,
    generate_comments: bool = True,
) -> dict[str, Any]:
    looks_like_url = bool(re.search(r'https?://|xhslink\.|xiaohongshu\.|rednote\.', target, re.IGNORECASE))
    snapshot: dict[str, Any]
    fetch_error = ''
    comment_source: dict[str, Any] = {}
    generated_comments: list[str] = _unique_text_values(ai_comments or [])[:8]

    if target_type == 'note':
        if isinstance(snapshot_override, dict) and snapshot_override:
            snapshot = dict(snapshot_override)
            fetch_error = _trim_text(snapshot.get('fetch_error'))
        else:
            try:
                fetched = await asyncio.wait_for(
                    _fetch_note_snapshot_by_link(target),
                    timeout=MANUAL_TRACK_PREVIEW_FETCH_TIMEOUT_SECONDS,
                )
                snapshot = fetched if isinstance(fetched, dict) else {}
                fetch_error = _trim_text(snapshot.get('fetch_error'))
            except asyncio.TimeoutError:
                fetch_error = '笔记提取耗时较长，暂未生成 AI 评论，保存后后台继续补全快照'
                snapshot = _manual_track_placeholder_snapshot(
                    target=target,
                    category=category,
                    note=note,
                    fetch_error=fetch_error,
                    status='timeout',
                )
            except Exception as exc:
                fetch_error = f'笔记快照抓取失败：{exc}'
                snapshot = {}

        if not snapshot:
            snapshot = _manual_track_placeholder_snapshot(
                target=target,
                category=category,
                note=note,
                fetch_error=fetch_error,
                status='pending',
            )

        if title_override:
            snapshot['title'] = title_override
        if category and category not in _listish(snapshot.get('tags')):
            snapshot['tags'] = _unique_text_values(_listish(snapshot.get('tags')) + [category])
        if note and not _trim_text(snapshot.get('body_text')):
            snapshot['body_text'] = note
        if not generated_comments and generate_comments:
            has_comment_context = bool(_trim_text(snapshot.get('title')) or _trim_text(snapshot.get('body_text')))
            if str(snapshot.get('fetch_status') or '').strip().lower() in {'timeout', 'pending', 'placeholder'} and not has_comment_context:
                comment_result = {
                    'comments': [],
                    'provider_status': 'snapshot_unavailable',
                    'source': 'empty_snapshot',
                }
            else:
                comment_result = await _generate_track_comments(snapshot, style=comment_style, count=max_comments)
            generated_comments = _unique_text_values(comment_result.get('comments') or [])[:8]
            comment_source = {
                'mode': 'ai_from_note',
                'style': comment_style,
                'provider_status': comment_result.get('provider_status'),
                'source': comment_result.get('source'),
                'generated_at': datetime.utcnow().isoformat(timespec='seconds'),
            }
    else:
        snapshot = {
            'source_url': target if looks_like_url else '',
            'source_note_id': '',
            'author_name': target,
            'author_id': '',
            'author_red_id': '',
            'author_avatar_url': '',
            'title': title_override or f'博主追踪：{target}',
            'body_text': note or '已加入发布追踪，后续刷新时用于观察博主主页和新笔记表现。',
            'cover_image_url': '',
            'image_urls': [],
            'engagement': {},
            'comment_preview': [],
            'tags': [category],
            'fetch_status': 'manual',
            'fetch_error': None,
            'fetched_at': datetime.utcnow().isoformat(timespec='seconds'),
        }

    title = _trim_text(title_override) or _trim_text(snapshot.get('title')) or target
    account_name = _trim_text(snapshot.get('author_name')) or ('手动追踪' if target_type == 'note' else target)
    return {
        'target_type': target_type,
        'target': target,
        'category': category,
        'operator_note': note,
        'title': title,
        'account_name': account_name,
        'note_link': target if target_type == 'note' else '',
        'status': 'published' if target_type == 'note' else 'tracking',
        'snapshot': snapshot,
        'fetch_error': fetch_error,
        'ai_comments': generated_comments,
        'comment_source': comment_source,
    }


async def _refresh_manual_note_snapshot(client_note_id: str, note_link: str):
    clean_link = _trim_text(note_link)
    if not clean_link:
        return
    try:
        snapshot = await _fetch_note_snapshot_by_link(clean_link)
        error_message = _trim_text(snapshot.get('fetch_error')) if isinstance(snapshot, dict) else ''
    except Exception as exc:
        snapshot = None
        error_message = f'笔记快照抓取失败：{exc}'

    async for db in get_db():
        try:
            row = (
                await db.execute(
                    text(
                        """
                        SELECT payload
                        FROM note_publish_dispatches
                        WHERE client_note_id = :client_note_id
                        LIMIT 1
                        """
                    ),
                    {'client_note_id': client_note_id},
                )
            ).mappings().first()
            if not row:
                return
            payload = _parse_json_object(row.get('payload'))
            stored_snapshot = _store_note_snapshot_result(payload, snapshot, error_message)
            await db.execute(
                text(
                    """
                    UPDATE note_publish_dispatches
                    SET title = COALESCE(NULLIF(:title, ''), title),
                        account_name = COALESCE(NULLIF(:account_name, ''), account_name),
                        error_message = :error_message,
                        payload = :payload,
                        updated_at = CURRENT_TIMESTAMP
                    WHERE client_note_id = :client_note_id
                    """
                ),
                {
                    'client_note_id': client_note_id,
                    'title': _trim_text(stored_snapshot.get('title')),
                    'account_name': _trim_text(stored_snapshot.get('author_name')),
                    'error_message': None,
                    'payload': json.dumps(payload, ensure_ascii=False),
                },
            )
            await db.commit()
        finally:
            break


def _guess_asset_suffix(reference: str, content_type: str = '') -> str:
    parsed = urlparse(str(reference or '').strip())
    suffix = Path(parsed.path or '').suffix.lower()
    guessed = mimetypes.guess_extension(str(content_type or '').split(';')[0].strip()) if content_type else ''
    final_suffix = guessed or suffix or '.jpg'
    if final_suffix == '.jpe':
        final_suffix = '.jpg'
    if not final_suffix.startswith('.'):
        final_suffix = f'.{final_suffix}'
    return final_suffix


def _decode_data_url(reference: str) -> tuple[bytes, str]:
    header, encoded = str(reference).split(',', 1)
    mime_type = 'image/png'
    match = re.match(r'^data:([^;]+);base64$', header, flags=re.IGNORECASE)
    if match:
        mime_type = match.group(1)
    if not mime_type.startswith('image/'):
        raise RuntimeError(f'素材解析失败：data URL 不是图片资源')
    estimated_size = (len(encoded.strip()) * 3) // 4
    if estimated_size > MAX_PUBLISH_ASSET_BYTES:
        raise RuntimeError('素材解析失败：图片超过大小限制')
    try:
        payload = base64.b64decode(encoded, validate=True)
    except binascii.Error as exc:
        raise RuntimeError('素材解析失败：data URL 不是有效 base64') from exc
    if len(payload) > MAX_PUBLISH_ASSET_BYTES:
        raise RuntimeError('素材解析失败：图片超过大小限制')
    return payload, mime_type


def _download_image_asset(url: str) -> tuple[bytes, str]:
    _validate_remote_image_url(url)
    with requests.get(url, timeout=(5, 20), stream=True, allow_redirects=False) as response:
        if 300 <= response.status_code < 400:
            raise RuntimeError('素材下载失败：不允许重定向图片地址')
        response.raise_for_status()
        content_type = str(response.headers.get('content-type') or '').split(';', 1)[0].strip()
        if content_type and not content_type.startswith('image/'):
            raise RuntimeError(f'素材下载失败：{url} 不是图片资源')

        content_length = response.headers.get('content-length')
        if content_length:
            try:
                declared_size = int(content_length)
            except ValueError:
                declared_size = 0
            if declared_size > MAX_PUBLISH_ASSET_BYTES:
                raise RuntimeError('素材下载失败：图片超过大小限制')

        chunks: list[bytes] = []
        total_size = 0
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            total_size += len(chunk)
            if total_size > MAX_PUBLISH_ASSET_BYTES:
                raise RuntimeError('素材下载失败：图片超过大小限制')
            chunks.append(chunk)

    return b''.join(chunks), content_type or 'image/jpeg'


def _message_asset_path_from_reference(reference: str) -> Optional[Path]:
    text_value = _trim_text(reference)
    if not text_value:
        return None
    parsed = urlparse(text_value)
    if text_value.startswith('/message-assets/'):
        relative = text_value.split('/message-assets/', 1)[1].lstrip('/')
    elif parsed.scheme in {'http', 'https'} and parsed.path.startswith('/message-assets/'):
        relative = parsed.path.split('/message-assets/', 1)[1].lstrip('/')
    else:
        return None
    parts = tuple(part for part in Path(relative).parts if part not in {'', '.'})
    if not parts or any(part == '..' for part in parts):
        raise RuntimeError('素材路径无效')
    if not any(parts[: len(prefix)] == prefix for prefix in PUBLISH_ASSET_ALLOWED_PREFIXES):
        raise RuntimeError('素材路径不在允许的上传目录')
    run_logs_root = RUN_LOGS_DIR.resolve()
    candidate = (run_logs_root / Path(*parts)).resolve()
    if candidate != run_logs_root and run_logs_root not in candidate.parents:
        raise RuntimeError('素材路径越界')
    if not candidate.exists() or not candidate.is_file():
        raise RuntimeError('素材文件不存在')
    return candidate


def _host_is_private_or_local(hostname: str) -> bool:
    host = str(hostname or '').strip().strip('[]').lower()
    if not host or host in {'localhost', '0.0.0.0'} or host.endswith('.localhost') or host.endswith('.local'):
        return True
    try:
        return ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback or ipaddress.ip_address(host).is_link_local
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
    except Exception:
        return False
    for info in infos:
        address = info[4][0]
        try:
            parsed_ip = ipaddress.ip_address(address)
        except ValueError:
            continue
        if parsed_ip.is_private or parsed_ip.is_loopback or parsed_ip.is_link_local:
            return True
    return False


def _validate_remote_image_url(url: str) -> None:
    parsed = urlparse(str(url or '').strip())
    if parsed.scheme not in {'http', 'https'} or not parsed.hostname:
        raise RuntimeError('素材下载失败：图片地址无效')
    if _host_is_private_or_local(parsed.hostname):
        raise RuntimeError('素材下载失败：不允许下载本机或内网图片地址')


def _materialize_publish_asset_sync(reference: Any, *, kind: str, fallback_name: str) -> Optional[str]:
    text_value = _trim_text(reference)
    if not text_value:
        return None

    message_asset_path = _message_asset_path_from_reference(text_value)
    if message_asset_path:
        return str(message_asset_path)

    candidate_path = Path(text_value).expanduser()
    if candidate_path.exists():
        resolved = candidate_path.resolve()
        try:
            resolved.relative_to(RUN_LOGS_DIR)
        except ValueError as exc:
            raise RuntimeError('素材路径必须来自已上传素材目录') from exc
        if not resolved.is_file():
            raise RuntimeError('素材路径不是文件')
        return str(resolved)

    parsed = urlparse(text_value)
    if text_value.startswith('data:image/'):
        payload, mime_type = _decode_data_url(text_value)
        suffix = _guess_asset_suffix(fallback_name, mime_type)
        filename = f"{fallback_name}{suffix}"
        stored = _store_binary_asset(kind=kind, filename=filename, content=payload)
        return str(stored['absolute_path'])

    if parsed.scheme in {'http', 'https'}:
        content, content_type = _download_image_asset(text_value)
        suffix = _guess_asset_suffix(text_value, content_type)
        filename = f"{fallback_name}{suffix}"
        stored = _store_binary_asset(kind=kind, filename=filename, content=content)
        return str(stored['absolute_path'])

    return text_value


async def _materialize_publish_asset(reference: Any, *, kind: str, fallback_name: str) -> Optional[str]:
    return await asyncio.to_thread(
        _materialize_publish_asset_sync,
        reference,
        kind=kind,
        fallback_name=fallback_name,
    )


async def _materialize_publish_plan_assets(plan: dict, *, kind: str, fallback_prefix: str) -> dict:
    normalized = dict(plan or {})
    cover_reference = _trim_text(normalized.get('cover_image'))
    image_references = [
        _trim_text(item)
        for item in (
            list(normalized.get('images') or [])
            + _split_text_list(normalized.get('images_text'))
            + list(normalized.get('image_paths') or [])
        )
        if _trim_text(item)
    ]

    if not cover_reference and image_references:
        cover_reference = image_references[0]
        image_references = image_references[1:]
    elif cover_reference and image_references and image_references[0] == cover_reference:
        image_references = image_references[1:]

    cover_image = await _materialize_publish_asset(
        cover_reference,
        kind=kind,
        fallback_name=f"{fallback_prefix}-cover-{uuid4().hex[:8]}",
    )
    image_paths: List[str] = []
    for index, reference in enumerate(image_references, start=1):
        local_path = await _materialize_publish_asset(
            reference,
            kind=kind,
            fallback_name=f"{fallback_prefix}-image-{index}-{uuid4().hex[:8]}",
        )
        if local_path and local_path not in image_paths and local_path != cover_image:
            image_paths.append(local_path)

    if cover_image:
        normalized['cover_image'] = cover_image
    else:
        normalized.pop('cover_image', None)
    normalized['images'] = image_paths
    normalized['image_paths'] = image_paths
    normalized.pop('images_text', None)
    return normalized


async def _materialize_publish_batch_assets(config: dict) -> dict:
    normalized = dict(config or {})
    defaults = dict(normalized.get('defaults') or {})
    publish_defaults = dict(defaults.get('publish') or {})
    if publish_defaults:
        defaults['publish'] = await _materialize_publish_plan_assets(
            publish_defaults,
            kind='account-ops-batch-publish',
            fallback_prefix='default',
        )
        normalized['defaults'] = defaults

    overrides = []
    for item in normalized.get('overrides') or []:
        if not isinstance(item, dict):
            continue
        override = dict(item)
        publish_override = dict(override.get('publish') or {})
        if publish_override:
            account_id = int(override.get('account_id') or 0)
            override['publish'] = await _materialize_publish_plan_assets(
                publish_override,
                kind='account-ops-batch-publish',
                fallback_prefix=f"account-{account_id or 'unknown'}",
            )
        overrides.append(override)
    normalized['overrides'] = overrides

    root_publish_keys = {'cover_image', 'images', 'images_text', 'image_paths'}
    if any(key in normalized for key in root_publish_keys):
        materialized_root = await _materialize_publish_plan_assets(
            normalized,
            kind='account-ops-batch-publish',
            fallback_prefix='root',
        )
        for key in root_publish_keys:
            if key in materialized_root or key in normalized:
                if key in materialized_root:
                    normalized[key] = materialized_root[key]
                else:
                    normalized.pop(key, None)
    return normalized


def _asset_public_reference(value: Any) -> str:
    text_value = _trim_text(value)
    if not text_value:
        return ''
    if text_value.startswith('/message-assets/') or text_value.startswith('data:'):
        return text_value
    if re.match(r'^https?://', text_value, flags=re.IGNORECASE):
        return text_value
    try:
        candidate = Path(text_value).expanduser().resolve()
    except Exception:
        return text_value
    if not candidate.exists():
        return text_value
    try:
        candidate.relative_to(RUN_LOGS_DIR)
        return _build_asset_public_url(candidate)
    except ValueError:
        return _copy_history_asset_to_run_logs(candidate, note_key='legacy-local-assets')


def _copy_history_asset_to_run_logs(value: Any, *, note_key: str) -> str:
    text_value = _trim_text(value)
    if not text_value:
        return ''
    if text_value.startswith('/message-assets/') or text_value.startswith('data:'):
        return text_value
    if re.match(r'^https?://', text_value, flags=re.IGNORECASE):
        return text_value

    try:
        source = Path(text_value).expanduser().resolve()
    except Exception:
        return text_value
    if not source.is_file():
        return text_value

    try:
        source.relative_to(RUN_LOGS_DIR)
        return _build_asset_public_url(source)
    except ValueError:
        pass

    suffix = source.suffix or '.jpg'
    digest = hashlib.sha1(str(source).encode('utf-8')).hexdigest()[:12]
    bucket = RUN_LOGS_DIR / 'account-ops-assets' / 'history-published' / _safe_filename(note_key)
    bucket.mkdir(parents=True, exist_ok=True)
    target = bucket / f"{digest}-{_safe_filename(source.stem)}{suffix}"
    if not target.exists():
        shutil.copy2(source, target)
    return _build_asset_public_url(target)


def _unique_text_values(values: Any) -> list[str]:
    result: list[str] = []
    raw_values = values if isinstance(values, (list, tuple, set)) else [values]
    for raw in raw_values:
        text_value = _trim_text(raw)
        if text_value and text_value not in result:
            result.append(text_value)
    return result


def _listish(value: Any) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        return list(value)
    return [value]


def _note_snapshot_has_detail(note_snapshot: Any) -> bool:
    if not isinstance(note_snapshot, dict):
        return False
    if str(note_snapshot.get('fetch_status') or '').strip().lower() in {'placeholder', 'pending'}:
        return False
    if any(
        _trim_text(note_snapshot.get(key))
        for key in ('body_text', 'cover_image_url', 'author_name', 'author_id', 'author_red_id', 'author_avatar_url')
    ):
        return True
    if bool(_listish(note_snapshot.get('image_urls'))):
        return True
    if bool(_listish(note_snapshot.get('comment_preview'))):
        return True
    return False


def _should_replace_note_snapshot(current_snapshot: Any, incoming_snapshot: Any) -> bool:
    if not isinstance(incoming_snapshot, dict):
        return False
    if _note_snapshot_has_detail(incoming_snapshot):
        return True
    return not _note_snapshot_has_detail(current_snapshot)


def _store_note_snapshot_result(payload: dict[str, Any], snapshot: Any, error_message: str = '') -> dict[str, Any]:
    current_snapshot = payload.get('note_snapshot') if isinstance(payload.get('note_snapshot'), dict) else None
    if _should_replace_note_snapshot(current_snapshot, snapshot):
        payload['note_snapshot'] = snapshot
        current_snapshot = snapshot
    if error_message:
        payload['note_snapshot_error'] = error_message
    elif _note_snapshot_has_detail(current_snapshot):
        payload.pop('note_snapshot_error', None)
    return current_snapshot if isinstance(current_snapshot, dict) else {}


def _public_note_snapshot(value: Any) -> Optional[dict[str, Any]]:
    if not isinstance(value, dict):
        return None
    result = {
        key: value.get(key)
        for key in (
            'source_url',
            'source_note_id',
            'author_name',
            'author_id',
            'author_red_id',
            'author_avatar_url',
            'title',
            'body_text',
            'cover_image_url',
            'image_urls',
            'engagement',
            'comment_preview',
            'tags',
            'fetch_status',
            'fetch_error',
            'fetched_at',
        )
        if value.get(key) not in (None, '', [], {})
    }
    if str(result.get('fetch_status') or '').strip().lower() == 'fetched':
        if not _note_snapshot_has_detail(result):
            result['fetch_status'] = 'placeholder'
            result.setdefault('fetch_error', '笔记已保存，但详情暂未补全')
    return result


def _serialize_dispatch_row(row: Any) -> dict:
    payload = _parse_json_object(row.get('payload'))
    note_snapshot = _public_note_snapshot(payload.get('note_snapshot'))
    public_payload = {
        key: payload.get(key)
        for key in (
            'channel',
            'tracking_type',
            'tracking_target',
            'tracking_category',
            'operator_note',
            'ai_comments',
            'comment_source',
            'created_from',
            'tracked_at',
            'title',
            'note_body',
            'topics',
            'cover_image',
            'image_paths',
            'image_urls',
        )
        if payload.get(key) not in (None, '', [], {})
    }
    if public_payload.get('tracking_target'):
        normalized_tracking_target = _normalize_published_note_link(public_payload.get('tracking_target'))
        if normalized_tracking_target and normalized_tracking_target != public_payload.get('tracking_target'):
            public_payload['tracking_target'] = normalized_tracking_target
    fallback_cover = _asset_public_reference(payload.get('cover_image') or payload.get('stored_cover_image'))
    fallback_images = [
        _asset_public_reference(item)
        for item in _unique_text_values(
            _listish(payload.get('image_paths'))
            + _listish(payload.get('image_urls'))
            + _listish(payload.get('stored_image_paths'))
        )
    ]
    fallback_images = [item for item in fallback_images if item]
    account_avatar = _asset_public_reference(row.get('account_avatar_url') or row.get('account_avatar_local_path'))
    public_note_link = _normalize_published_note_link(row.get('note_link')) or row.get('note_link')
    return {
        'client_note_id': row.get('client_note_id'),
        'source_project_id': row.get('source_project_id'),
        'source_project_name': row.get('source_project_name'),
        'account_id': row.get('account_id'),
        'account_name': row.get('account_name'),
        'account_avatar_url': account_avatar,
        'title': row.get('title') or payload.get('title'),
        'batch_id': row.get('batch_id'),
        'status': row.get('status') or 'queued',
        'attempt_count': int(row.get('attempt_count') or 1),
        'note_link': public_note_link,
        'error_message': row.get('error_message'),
        'payload': public_payload,
        'note_snapshot': note_snapshot,
        'cover_image_url': (note_snapshot.get('cover_image_url') if isinstance(note_snapshot, dict) else None) or fallback_cover or (fallback_images[0] if fallback_images else None),
        'image_urls': (note_snapshot.get('image_urls') if isinstance(note_snapshot, dict) else None) or fallback_images,
        'body_text': (note_snapshot.get('body_text') if isinstance(note_snapshot, dict) else None) or payload.get('note_body'),
        'engagement': note_snapshot.get('engagement') if isinstance(note_snapshot, dict) else {},
        'published_at': _serialize_datetime(row.get('published_at')),
        'created_at': _serialize_datetime(row.get('created_at')),
        'updated_at': _serialize_datetime(row.get('updated_at')),
    }


def _note_snapshot_is_fresh(note_snapshot: Any, *, max_age_seconds: int = 600) -> bool:
    if not isinstance(note_snapshot, dict):
        return False
    if str(note_snapshot.get('fetch_status') or '').strip().lower() != 'fetched':
        return False
    if not _note_snapshot_has_detail(note_snapshot):
        return False
    fetched_at = _trim_text(note_snapshot.get('fetched_at'))
    if not fetched_at:
        return False
    try:
        fetched_dt = datetime.fromisoformat(fetched_at.replace('Z', '+00:00')).replace(tzinfo=None)
    except Exception:
        return False
    return (datetime.utcnow() - fetched_dt).total_seconds() < max(60, int(max_age_seconds or 600))


async def _fetch_note_snapshot_by_link(note_link: Optional[str]) -> Optional[dict]:
    clean_link = _trim_text(note_link)
    if not clean_link:
        return None
    payload = await ContentReferenceService.load_reference_payload(clean_link)
    if not isinstance(payload, dict):
        return None
    raw_payload = payload.get('raw_payload') if isinstance(payload.get('raw_payload'), dict) else {}
    source_meta = payload.get('source_meta') if isinstance(payload.get('source_meta'), dict) else {}
    comment_preview = payload.get('comment_preview') or source_meta.get('comment_preview') or raw_payload.get('comment_preview') or []
    snapshot = {
        'source_url': payload.get('source_url') or clean_link,
        'source_note_id': payload.get('source_note_id') or None,
        'author_name': payload.get('author_name') or '',
        'author_id': payload.get('author_id') or '',
        'author_red_id': payload.get('author_red_id') or ContentReferenceService._extract_author_red_id(payload, source_meta, raw_payload),
        'author_avatar_url': payload.get('author_avatar_url') or source_meta.get('author_avatar_url') or '',
        'title': payload.get('title') or '',
        'body_text': payload.get('body_text') or '',
        'cover_image_url': payload.get('cover_image_url') or '',
        'image_urls': payload.get('image_urls') or [],
        'engagement': payload.get('engagement') or {},
        'comment_preview': comment_preview if isinstance(comment_preview, list) else [],
        'tags': payload.get('tags') or [],
        'fetch_status': payload.get('fetch_status') or 'placeholder',
        'fetch_error': payload.get('fetch_error') or None,
        'fetched_at': datetime.utcnow().isoformat(timespec='seconds'),
    }
    try:
        materialized = await asyncio.wait_for(materialize_note_image_fields(snapshot), timeout=1.5)
    except Exception:
        materialized = {}
    if isinstance(materialized, dict) and (materialized.get('cover_image_url') or materialized.get('image_urls')):
        snapshot['cover_image_url'] = materialized.get('cover_image_url') or snapshot.get('cover_image_url') or ''
        snapshot['image_urls'] = materialized.get('image_urls') or snapshot.get('image_urls') or []
    return snapshot


async def _latest_publish_batch_ids(db: AsyncSession, limit: int = 12) -> list[str]:
    rows = (
        await db.execute(
            text(
                """
                SELECT batch_id
                FROM batch_tasks
                WHERE task_type = 'publish'
                ORDER BY updated_at DESC, created_at DESC, id DESC
                LIMIT :limit
                """
            ),
            {'limit': max(1, min(int(limit or 12), 50))},
        )
    ).mappings().all()
    return [_trim_text(row.get('batch_id')) for row in rows if _trim_text(row.get('batch_id'))]


async def _sync_publish_batch_dispatches(db: AsyncSession, batch_id: str) -> int:
    clean_batch_id = _trim_text(batch_id)
    if not clean_batch_id:
        return 0

    service = BatchPublishService(db)
    try:
        details = await service.get_batch_details(clean_batch_id)
    finally:
        await service.close()

    batch_row = (
        await db.execute(
            text(
                """
                SELECT batch_id, config, summary, created_by
                FROM batch_tasks
                WHERE batch_id = :batch_id AND task_type = 'publish'
                LIMIT 1
                """
            ),
            {'batch_id': clean_batch_id},
        )
    ).mappings().first()
    batch_config = _parse_json_object((batch_row or {}).get('config'))
    created_by = _trim_text((batch_row or {}).get('created_by'))
    if not bool(batch_config.get('track_dispatch_records', False)) and created_by == 'creator_direct_publish':
        return 0
    source_project_id = _trim_text((batch_config.get('creator_dispatch') or {}).get('source_project_id')) or None
    source_project_name = _trim_text((batch_config.get('creator_dispatch') or {}).get('source_project_name')) or None
    if not source_project_name:
        source_project_name = _trim_text((batch_row or {}).get('summary')) or '批量发布'

    synced_count = 0
    for detail in details or []:
        if not isinstance(detail, dict):
            continue
        note_link = _trim_text(detail.get('published_link'))
        account_id = int(detail.get('account_id') or 0)
        if not account_id or not note_link:
            continue
        plan = BatchPublishService._resolve_effective_publish_plan(batch_config, account_id)
        title = _trim_text(plan.get('title')) or _trim_text(detail.get('account_name')) or f'发布笔记 {account_id}'
        client_note_id = _trim_text((batch_config.get('creator_dispatch') or {}).get('client_note_id'))
        if not client_note_id:
            client_note_id = f'batch-publish-{clean_batch_id}-{account_id}'
        existing_row = (
            await db.execute(
                text(
                    """
                    SELECT payload
                    FROM note_publish_dispatches
                    WHERE client_note_id = :client_note_id
                    LIMIT 1
                    """
                ),
                {'client_note_id': client_note_id},
            )
        ).mappings().first()
        existing_payload = _parse_json_object((existing_row or {}).get('payload'))
        payload = {
            **existing_payload,
            'channel': 'batch_publish',
            'title': title,
            'note_body': _trim_text(plan.get('body')),
            'topics': list(plan.get('topics') or []),
            'batch_id': clean_batch_id,
            'account_id': account_id,
            'publish_detail': detail,
        }
        note_snapshot = existing_payload.get('note_snapshot') if isinstance(existing_payload.get('note_snapshot'), dict) else None
        if not _note_snapshot_is_fresh(note_snapshot):
            try:
                note_snapshot = await _fetch_note_snapshot_by_link(note_link)
                payload['note_snapshot_error'] = _trim_text(note_snapshot.get('fetch_error')) if isinstance(note_snapshot, dict) else ''
            except Exception as exc:
                payload['note_snapshot_error'] = str(exc)
        _store_note_snapshot_result(payload, note_snapshot, _trim_text(payload.get('note_snapshot_error')))

        await db.execute(
            text(
                """
                INSERT INTO note_publish_dispatches (
                    client_note_id, source_project_id, source_project_name, account_id, account_name,
                    title, batch_id, status, attempt_count, note_link, error_message, payload, published_at, updated_at
                ) VALUES (
                    :client_note_id, :source_project_id, :source_project_name, :account_id, :account_name,
                    :title, :batch_id, :status, 1, :note_link, :error_message, :payload,
                    CASE WHEN :status = 'published' THEN CURRENT_TIMESTAMP ELSE NULL END,
                    CURRENT_TIMESTAMP
                )
                ON CONFLICT(client_note_id) DO UPDATE SET
                    source_project_id = COALESCE(excluded.source_project_id, note_publish_dispatches.source_project_id),
                    source_project_name = COALESCE(excluded.source_project_name, note_publish_dispatches.source_project_name),
                    account_id = excluded.account_id,
                    account_name = COALESCE(excluded.account_name, note_publish_dispatches.account_name),
                    title = COALESCE(excluded.title, note_publish_dispatches.title),
                    batch_id = excluded.batch_id,
                    status = excluded.status,
                    note_link = COALESCE(excluded.note_link, note_publish_dispatches.note_link),
                    error_message = excluded.error_message,
                    payload = excluded.payload,
                    published_at = CASE
                        WHEN excluded.status = 'published' AND note_publish_dispatches.published_at IS NULL THEN CURRENT_TIMESTAMP
                        ELSE note_publish_dispatches.published_at
                    END,
                    updated_at = CURRENT_TIMESTAMP
                """
            ),
            {
                'client_note_id': client_note_id,
                'source_project_id': source_project_id,
                'source_project_name': source_project_name,
                'account_id': account_id,
                'account_name': _trim_text(detail.get('account_name')) or None,
                'title': title,
                'batch_id': clean_batch_id,
                'status': 'published' if _trim_text(detail.get('status')).lower() == 'success' else 'publishing',
                'note_link': note_link,
                'error_message': _trim_text(detail.get('failure_reason')) or None,
                'payload': json.dumps(payload, ensure_ascii=False),
            },
        )
        synced_count += 1
    if synced_count:
        await db.commit()
    return synced_count


async def _sync_recent_publish_dispatches(db: AsyncSession, limit: int = 12) -> int:
    synced_count = 0
    for batch_id in await _latest_publish_batch_ids(db, limit=limit):
        try:
            synced_count += await _sync_publish_batch_dispatches(db, batch_id)
        except Exception:
            continue
    return synced_count


async def _load_note_dispatch_records(
    db: AsyncSession,
    *,
    limit: int = 50,
    offset: int = 0,
    status: Optional[str] = None,
    account_id: Optional[int] = None,
    search: Optional[str] = None,
    sync_running: bool = False,
) -> dict:
    where_parts = ['1 = 1']
    params: dict[str, Any] = {
        'limit': max(1, min(int(limit or 50), 200)),
        'offset': max(0, int(offset or 0)),
    }

    normalized_status = _trim_text(status).lower()
    if normalized_status:
        where_parts.append('LOWER(npd.status) = :status')
        params['status'] = normalized_status

    if account_id not in (None, ''):
        params['account_id'] = int(account_id)
        where_parts.append('npd.account_id = :account_id')

    search_text = _trim_text(search)
    if search_text:
        params['search'] = f"%{search_text}%"
        where_parts.append(
            """
            (
                npd.client_note_id LIKE :search
                OR COALESCE(npd.source_project_name, '') LIKE :search
                OR COALESCE(npd.account_name, '') LIKE :search
                OR COALESCE(npd.title, '') LIKE :search
                OR COALESCE(npd.note_link, '') LIKE :search
                OR COALESCE(CAST(npd.payload AS TEXT), '') LIKE :search
            )
            """
        )

    where_sql = ' AND '.join(where_parts)

    rows = (
        await db.execute(
            text(
                f"""
                SELECT npd.client_note_id, npd.source_project_id, npd.source_project_name,
                       npd.account_id, npd.account_name,
                       accounts.avatar_url AS account_avatar_url,
                       accounts.avatar_local_path AS account_avatar_local_path,
                       npd.title, npd.batch_id, npd.status, npd.attempt_count,
                       npd.note_link, npd.error_message, npd.payload,
                       npd.published_at, npd.created_at, npd.updated_at
                FROM note_publish_dispatches npd
                LEFT JOIN accounts ON accounts.id = npd.account_id
                WHERE {where_sql}
                ORDER BY npd.updated_at DESC, npd.created_at DESC
                LIMIT :limit OFFSET :offset
                """
            ),
            params,
        )
    ).mappings().all()

    items = [_serialize_dispatch_row(dict(row)) for row in rows]
    if sync_running:
        synced_items: List[dict] = []
        for item in items:
            if _trim_text(item.get('status')).lower() in {'queued', 'publishing'}:
                synced_items.append(await _sync_note_dispatch_record(db, item))
            else:
                synced_items.append(item)
        items = synced_items

    total = int(
        (
            await db.execute(
                text(f"SELECT COUNT(*) FROM note_publish_dispatches npd WHERE {where_sql}"),
                {key: value for key, value in params.items() if key not in {'limit', 'offset'}},
            )
        ).scalar()
        or 0
    )

    summary_row = (
        await db.execute(
            text(
                f"""
                SELECT
                    COUNT(*) AS total_count,
                    SUM(CASE WHEN LOWER(npd.status) = 'queued' THEN 1 ELSE 0 END) AS queued_count,
                    SUM(CASE WHEN LOWER(npd.status) = 'publishing' THEN 1 ELSE 0 END) AS publishing_count,
                    SUM(CASE WHEN LOWER(npd.status) = 'published' THEN 1 ELSE 0 END) AS published_count,
                    SUM(CASE WHEN LOWER(npd.status) = 'failed' THEN 1 ELSE 0 END) AS failed_count
                FROM note_publish_dispatches npd
                WHERE {where_sql}
                """
            ),
            {key: value for key, value in params.items() if key not in {'limit', 'offset'}},
        )
    ).mappings().first()

    summary = {
        'total': int((summary_row or {}).get('total_count') or 0),
        'queued': int((summary_row or {}).get('queued_count') or 0),
        'publishing': int((summary_row or {}).get('publishing_count') or 0),
        'published': int((summary_row or {}).get('published_count') or 0),
        'failed': int((summary_row or {}).get('failed_count') or 0),
    }

    return {'items': items, 'total': total, 'summary': summary}


async def _get_note_dispatch_record(db: AsyncSession, client_note_id: str) -> Optional[dict]:
    result = await db.execute(
        text(
            """
            SELECT npd.client_note_id, npd.source_project_id, npd.source_project_name,
                   npd.account_id, npd.account_name,
                   accounts.avatar_url AS account_avatar_url,
                   accounts.avatar_local_path AS account_avatar_local_path,
                   npd.title, npd.batch_id, npd.status, npd.attempt_count,
                   npd.note_link, npd.error_message, npd.payload,
                   npd.published_at, npd.created_at, npd.updated_at
            FROM note_publish_dispatches npd
            LEFT JOIN accounts ON accounts.id = npd.account_id
            WHERE npd.client_note_id = :client_note_id
            LIMIT 1
            """
        ),
        {'client_note_id': _trim_text(client_note_id)},
    )
    row = result.mappings().first()
    return _serialize_dispatch_row(dict(row)) if row else None


async def _get_existing_manual_tracking_record(
    db: AsyncSession,
    *,
    target_type: str,
    target: str,
) -> Optional[dict]:
    client_note_id = _manual_track_id(target_type, target)
    existing = await _get_note_dispatch_record(db, client_note_id)
    if target_type != 'note' or (existing and _manual_tracking_record_is_reusable(existing)):
        return existing

    note_id = _guess_manual_note_id(target)
    if len(note_id) < 8:
        return existing

    result = await db.execute(
        text(
            """
            SELECT npd.client_note_id, npd.source_project_id, npd.source_project_name,
                   npd.account_id, npd.account_name,
                   accounts.avatar_url AS account_avatar_url,
                   accounts.avatar_local_path AS account_avatar_local_path,
                   npd.title, npd.batch_id, npd.status, npd.attempt_count,
                   npd.note_link, npd.error_message, npd.payload,
                   npd.published_at, npd.created_at, npd.updated_at
            FROM note_publish_dispatches npd
            LEFT JOIN accounts ON accounts.id = npd.account_id
            WHERE npd.note_link LIKE :needle OR COALESCE(CAST(npd.payload AS TEXT), '') LIKE :needle
            ORDER BY
                CASE WHEN COALESCE(CAST(npd.payload AS TEXT), '') LIKE '%"fetch_status": "fetched"%' THEN 0 ELSE 1 END,
                CASE WHEN npd.source_project_id = 'manual-track' THEN 0 ELSE 1 END,
                npd.updated_at DESC,
                npd.created_at DESC
            LIMIT 10
            """
        ),
        {'needle': f'%{note_id}%'},
    )
    records = [_serialize_dispatch_row(dict(row)) for row in result.mappings().all()]
    for record in records:
        if _manual_tracking_record_is_reusable(record):
            return record
    return existing or (records[0] if records else None)


def _manual_track_preview_from_record(
    record: dict,
    *,
    target_type: str,
    target: str,
    category: str,
    note: str = '',
    title_override: str = '',
) -> dict[str, Any]:
    payload = _parse_json_object(record.get('payload'))
    snapshot = dict(record.get('note_snapshot') or {}) if isinstance(record.get('note_snapshot'), dict) else {}
    note_link = _trim_text(record.get('note_link')) or _trim_text(payload.get('tracking_target')) or target
    effective_category = _trim_text(payload.get('tracking_category')) or category
    if not snapshot:
        snapshot = _manual_track_placeholder_snapshot(
            target=note_link,
            category=effective_category,
            note=_trim_text(record.get('body_text')) or note,
            fetch_error=_trim_text(record.get('error_message')),
            status='tracked',
        )

    cover_image_url = _trim_text(record.get('cover_image_url'))
    if cover_image_url and not _trim_text(snapshot.get('cover_image_url')):
        snapshot['cover_image_url'] = cover_image_url
    image_urls = _unique_text_values(record.get('image_urls') or [])
    if image_urls and not _listish(snapshot.get('image_urls')):
        snapshot['image_urls'] = image_urls
    body_text = _trim_text(record.get('body_text'))
    if body_text and not _trim_text(snapshot.get('body_text')):
        snapshot['body_text'] = body_text

    title = _trim_text(title_override) or _trim_text(record.get('title')) or _trim_text(snapshot.get('title')) or target
    if title:
        snapshot['title'] = title
    if effective_category and effective_category not in _listish(snapshot.get('tags')):
        snapshot['tags'] = _unique_text_values(_listish(snapshot.get('tags')) + [effective_category])

    comment_source = payload.get('comment_source') if isinstance(payload.get('comment_source'), dict) else {}
    comments = _unique_text_values(payload.get('ai_comments') or [])[:8]
    return {
        'target_type': _trim_text(payload.get('tracking_type')) or target_type,
        'target': note_link,
        'category': effective_category,
        'operator_note': _trim_text(payload.get('operator_note')) or note,
        'title': title,
        'account_name': _trim_text(record.get('account_name')) or _trim_text(snapshot.get('author_name')) or '手动追踪',
        'note_link': note_link,
        'status': _trim_text(record.get('status')) or ('published' if target_type == 'note' else 'tracking'),
        'snapshot': snapshot,
        'fetch_error': _trim_text(record.get('error_message')) or _trim_text(snapshot.get('fetch_error')),
        'ai_comments': comments,
        'comment_source': comment_source,
        'client_note_id': record.get('client_note_id'),
        'reused_existing': True,
        'preview_source': 'existing_tracking_record',
    }


def _manual_tracking_record_is_reusable(record: dict) -> bool:
    snapshot = record.get('note_snapshot') if isinstance(record.get('note_snapshot'), dict) else {}
    fetch_status = _trim_text(snapshot.get('fetch_status')).lower()
    if fetch_status in {'placeholder', 'pending', 'manual', 'provided', 'tracked', 'timeout'}:
        return False
    if fetch_status == 'fetched' and _note_snapshot_has_detail(snapshot):
        return True
    return bool(
        _trim_text(snapshot.get('cover_image_url'))
        or _listish(snapshot.get('image_urls'))
        or _listish(snapshot.get('comment_preview'))
    )


async def _update_existing_manual_tracking_record(
    db: AsyncSession,
    record: dict,
    *,
    target_type: str,
    target: str,
    category: str,
    note: str,
    title: str,
    ai_comments: Optional[list[str]] = None,
    snapshot_override: Optional[dict[str, Any]] = None,
    comment_source: Optional[dict[str, Any]] = None,
) -> dict:
    client_note_id = _trim_text(record.get('client_note_id'))
    row = (
        await db.execute(
            text(
                """
                SELECT source_project_id, payload
                FROM note_publish_dispatches
                WHERE client_note_id = :client_note_id
                LIMIT 1
                """
            ),
            {'client_note_id': client_note_id},
        )
    ).mappings().first()
    payload = _parse_json_object((row or {}).get('payload'))
    source_project_id = _trim_text((row or {}).get('source_project_id'))
    effective_target = _trim_text(record.get('note_link')) or _trim_text(payload.get('tracking_target')) or target
    effective_category = _trim_text(category) or _trim_text(payload.get('tracking_category')) or '常规追踪'
    effective_title = _trim_text(title) or _trim_text(record.get('title')) or _trim_text(payload.get('title'))

    payload['tracking_type'] = _trim_text(payload.get('tracking_type')) or target_type
    payload['tracking_target'] = effective_target
    payload['tracking_category'] = effective_category
    payload['operator_note'] = note if note else _trim_text(payload.get('operator_note'))
    payload['created_from'] = _trim_text(payload.get('created_from')) or 'published_tracker'
    payload['tracked_at'] = _trim_text(payload.get('tracked_at')) or datetime.utcnow().isoformat(timespec='seconds')
    if effective_title:
        payload['title'] = effective_title

    snapshot = payload.get('note_snapshot') if isinstance(payload.get('note_snapshot'), dict) else None
    if isinstance(snapshot_override, dict) and snapshot_override:
        snapshot = _store_note_snapshot_result(payload, snapshot_override, _trim_text(snapshot_override.get('fetch_error')))
    elif isinstance(record.get('note_snapshot'), dict) and not isinstance(snapshot, dict):
        payload['note_snapshot'] = dict(record.get('note_snapshot') or {})
        snapshot = payload.get('note_snapshot')
    if isinstance(snapshot, dict):
        if effective_title:
            snapshot['title'] = effective_title
        if effective_category and effective_category not in _listish(snapshot.get('tags')):
            snapshot['tags'] = _unique_text_values(_listish(snapshot.get('tags')) + [effective_category])

    comments = _unique_text_values(ai_comments or [])[:8]
    if comments:
        payload['ai_comments'] = comments
        payload['comment_source'] = {
            **(payload.get('comment_source') if isinstance(payload.get('comment_source'), dict) else {}),
            'mode': 'manual_tracking_existing_record',
            'edited': True,
            'edited_at': datetime.utcnow().isoformat(timespec='seconds'),
        }
    elif isinstance(comment_source, dict) and comment_source:
        payload['comment_source'] = comment_source

    await db.execute(
        text(
            """
            UPDATE note_publish_dispatches
            SET title = COALESCE(NULLIF(:title, ''), title),
                source_project_name = CASE
                    WHEN source_project_id = 'manual-track' AND :category <> ''
                    THEN '手动追踪 · ' || :category
                    ELSE source_project_name
                END,
                note_link = COALESCE(NULLIF(note_link, ''), :note_link),
                payload = :payload,
                updated_at = CURRENT_TIMESTAMP
            WHERE client_note_id = :client_note_id
            """
        ),
        {
            'client_note_id': client_note_id,
            'title': effective_title,
            'category': effective_category if source_project_id == 'manual-track' else '',
            'note_link': effective_target or None,
            'payload': json.dumps(payload, ensure_ascii=False),
        },
    )
    await db.commit()
    refreshed = await _get_note_dispatch_record(db, client_note_id)
    return refreshed or record


async def _sync_note_dispatch_record(db: AsyncSession, record: dict) -> dict:
    batch_id = _trim_text(record.get('batch_id'))
    if not batch_id:
        return record

    account_id = int(record.get('account_id') or 0)
    service = BatchPublishService(db)
    try:
        batch = await service.get_batch_task_status(batch_id)
        details = await service.get_batch_details(batch_id)
    finally:
        await service.close()

    detail = next((item for item in details if int(item.get('account_id') or 0) == account_id), None)
    normalized_status = _normalize_direct_dispatch_status(
        batch.get('status') if batch else record.get('status'),
        detail.get('status') if isinstance(detail, dict) else None,
    )
    note_link = _trim_text((detail or {}).get('published_link') or record.get('note_link')) or None
    publish_error = _trim_text((detail or {}).get('failure_reason') or ((detail or {}).get('message') if normalized_status == 'failed' else ''))
    error_message = publish_error or (_trim_text(record.get('error_message')) if normalized_status == 'failed' else None)
    account_name = _trim_text((detail or {}).get('account_name') or record.get('account_name')) or None
    payload = _parse_json_object(record.get('payload'))
    note_snapshot = payload.get('note_snapshot') if isinstance(payload.get('note_snapshot'), dict) else None
    if note_link and not _note_snapshot_is_fresh(note_snapshot):
        try:
            note_snapshot = await _fetch_note_snapshot_by_link(note_link)
            payload['note_snapshot_error'] = _trim_text(note_snapshot.get('fetch_error')) if isinstance(note_snapshot, dict) else ''
        except Exception as exc:
            payload['note_snapshot_error'] = f'笔记快照抓取失败：{exc}'
    _store_note_snapshot_result(payload, note_snapshot, _trim_text(payload.get('note_snapshot_error')))

    await db.execute(
        text(
            """
            UPDATE note_publish_dispatches
            SET account_name = COALESCE(:account_name, account_name),
                status = :status,
                note_link = :note_link,
                error_message = :error_message,
                payload = :payload,
                published_at = CASE WHEN :status = 'published' AND published_at IS NULL THEN CURRENT_TIMESTAMP ELSE published_at END,
                updated_at = CURRENT_TIMESTAMP
            WHERE client_note_id = :client_note_id
            """
        ),
        {
            'client_note_id': record['client_note_id'],
            'account_name': account_name,
            'status': normalized_status,
            'note_link': note_link,
            'error_message': error_message,
            'payload': json.dumps(payload, ensure_ascii=False),
        },
    )
    refreshed = await _get_note_dispatch_record(db, str(record['client_note_id']))
    if refreshed is None:
        refreshed = dict(record)
        refreshed.update({
            'account_name': account_name or record.get('account_name'),
            'status': normalized_status,
            'note_link': note_link,
            'error_message': error_message,
        })
    refreshed['batch'] = batch
    refreshed['detail'] = detail
    return refreshed


def _build_direct_publish_config(
    request: AccountOpsDirectPublishRequest,
    *,
    cover_image: Optional[str],
    image_paths: List[str],
) -> dict:
    defaults = _build_ops_defaults()
    defaults['publish'].update(
        {
            'enabled': True,
            'mode': 'publish',
            'title': _trim_text(request.note_title),
            'body': _trim_text(request.note_body),
            'topics': _normalize_direct_topics(request.topics),
            'cover_image': cover_image,
            'images': image_paths,
            'timeout_seconds': int(request.timeout_seconds),
            'remote_album_dir': _trim_text(request.remote_album_dir) or DEFAULT_PUBLISH_REMOTE_ALBUM_DIR,
            'album_name': _trim_text(request.album_name) or DEFAULT_PUBLISH_ALBUM_NAME,
            'fail_pipeline_on_error': True,
        }
    )
    return {
        'account_ids': [int(request.account_id)],
        'concurrent': 1,
        'stop_cloud_after_run': False,
        'defaults': defaults,
        'overrides': [],
        'creator_dispatch': {
            'client_note_id': _trim_text(request.client_note_id),
            'source_project_id': _trim_text(request.source_project_id) or None,
            'source_project_name': _trim_text(request.source_project_name) or None,
            'title': _trim_text(request.note_title),
        },
    }


def _store_binary_asset(*, kind: str, filename: str, content: bytes) -> dict:
    suffix = Path(filename).suffix or '.bin'
    safe_stem = _safe_filename(Path(filename).stem)
    bucket = ACCOUNT_OPS_ASSET_ROOT / kind / datetime.now().strftime('%Y%m%d')
    bucket.mkdir(parents=True, exist_ok=True)
    stored_path = bucket / f"{uuid4().hex[:10]}-{safe_stem}{suffix}"
    stored_path.write_bytes(content)
    return {
        'kind': kind,
        'filename': stored_path.name,
        'original_name': filename,
        'absolute_path': str(stored_path),
        'public_url': _build_asset_public_url(stored_path),
        'size_bytes': len(content),
    }


def _serialize_datetime(value: Any) -> Optional[str]:
    if value is None:
        return None
    if isinstance(value, str):
        text_value = value.strip()
        if not text_value:
            return None
        try:
            return datetime.fromisoformat(text_value.replace(' ', 'T')).isoformat()
        except Exception:
            return text_value
    if hasattr(value, 'isoformat'):
        try:
            return value.isoformat()
        except Exception:
            return str(value)
    return str(value)


def _parse_json_object(value: Any) -> dict:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _embedded_json_object_from_log_message(value: Any) -> dict[str, Any]:
    text_value = _trim_text(value)
    if not text_value or '{"' not in text_value:
        return {}
    decoder = json.JSONDecoder()
    starts = {
        index
        for marker in ('{"success"', '{"mode"', '{"note_link"', '{"publish_link"', '{"published_link"')
        for index in [text_value.rfind(marker)]
        if index >= 0
    }
    result_marker = text_value.rfind('RESULT_JSON:')
    if result_marker >= 0:
        brace_index = text_value.find('{', result_marker)
        if brace_index >= 0:
            starts.add(brace_index)

    for start in sorted(starts, reverse=True):
        try:
            parsed, _ = decoder.raw_decode(text_value[start:])
        except Exception:
            continue
        if isinstance(parsed, dict):
            return parsed
    return {}


def _iter_json_log_objects(path: Path, content: Optional[str] = None) -> list[dict[str, Any]]:
    try:
        raw_content = content if content is not None else path.read_text(encoding='utf-8', errors='ignore')
        if path.suffix == '.json':
            parsed = json.loads(raw_content)
            return [parsed] if isinstance(parsed, dict) else []
        if path.suffix == '.jsonl':
            items: list[dict[str, Any]] = []
            for line in raw_content.splitlines():
                if not line.strip():
                    continue
                try:
                    parsed = json.loads(line)
                except Exception:
                    continue
                if isinstance(parsed, dict):
                    items.append(parsed)
                    embedded = _embedded_json_object_from_log_message(parsed.get('message'))
                    if embedded:
                        if parsed.get('ts') and not embedded.get('updated_at'):
                            embedded['updated_at'] = parsed.get('ts')
                        items.append(embedded)
            return items
    except Exception:
        return []
    return []


def _read_json_log_text(path: Path) -> str:
    try:
        return path.read_text(encoding='utf-8', errors='ignore')
    except Exception:
        return ''


def _safe_relative_log_path(path: Path) -> str:
    try:
        return path.resolve().relative_to(RUN_LOGS_DIR).as_posix()
    except Exception:
        return str(path)


def _find_nested_dict(root: Any, key_path: tuple[str, ...]) -> dict[str, Any]:
    current = root
    for key in key_path:
        if not isinstance(current, dict):
            return {}
        current = current.get(key)
    return current if isinstance(current, dict) else {}


def _first_nested_value(root: Any, paths: list[tuple[str, ...]]) -> Any:
    for path in paths:
        current = root
        for key in path:
            if not isinstance(current, dict):
                current = None
                break
            current = current.get(key)
        if current not in (None, ''):
            return current
    return None


def _published_link_from_log_object(item: dict[str, Any]) -> str:
    return _normalize_published_note_link(
        _first_nested_value(
            item,
            [
                ('note_link',),
                ('publish_link',),
                ('published_link',),
                ('link',),
                ('data', 'note_link'),
                ('data', 'publish_link'),
                ('data', 'published_link'),
                ('result', 'note_link'),
                ('result', 'publish_link'),
                ('result', 'published_link'),
            ],
        )
    )


def _extract_publish_payload_from_object(item: dict[str, Any]) -> dict[str, Any]:
    candidates = [
        _find_nested_dict(item, ('requested_payload',)),
        _find_nested_dict(item, ('publish_spec',)),
        _find_nested_dict(item, ('published_payload',)),
        _find_nested_dict(item, ('data', 'requested_payload')),
        _find_nested_dict(item, ('data', 'publish_spec')),
        _find_nested_dict(item, ('data', 'published_payload')),
        _find_nested_dict(item, ('result', 'requested_payload')),
        _find_nested_dict(item, ('result', 'publish_spec')),
        _find_nested_dict(item, ('result', 'published_payload')),
        _find_nested_dict(item, ('stages', 'post_register_publish', 'data', 'requested_payload')),
        _find_nested_dict(item, ('stages', 'post_register_publish', 'data', 'publish_spec')),
        _find_nested_dict(item, ('stages', 'final_result', 'data', 'post_register_publish', 'requested_payload')),
        _find_nested_dict(item, ('stages', 'final_result', 'data', 'post_register_publish', 'publish_spec')),
    ]
    for candidate in candidates:
        if any(candidate.get(key) not in (None, '', []) for key in ('title', 'body', 'topics', 'cover_image', 'cover_image_path', 'images', 'image_paths')):
            return candidate
    return {}


def _split_body_topics(body: str) -> tuple[str, list[str]]:
    text_value = _trim_text(body)
    if not text_value:
        return '', []
    topic_matches = re.findall(r'#([^#\s][^#]*)', text_value)
    topics = []
    for match in topic_matches:
        cleaned = re.sub(r'\[话题\]$', '', match).strip()
        if cleaned:
            topics.append(cleaned)
    body_without_topics = re.sub(r'\s*#[^#]+', '', text_value).strip()
    return body_without_topics or text_value, _normalize_direct_topics(topics)


def _extract_history_note_candidate(item: dict[str, Any], path: Path) -> Optional[dict[str, Any]]:
    link = _published_link_from_log_object(item)
    if not link:
        return None

    publish_payload = _extract_publish_payload_from_object(item)
    profile = (
        _find_nested_dict(item, ('after_profile',))
        or _find_nested_dict(item, ('before_profile',))
        or _find_nested_dict(item, ('profile_before_publish',))
        or _find_nested_dict(item, ('data', 'profile_before_publish'))
        or _find_nested_dict(item, ('stages', 'post_register_publish', 'data', 'profile_before_publish'))
        or _find_nested_dict(item, ('stages', 'post_register_publish', 'data', 'before_profile'))
        or _find_nested_dict(item, ('stages', 'registration', 'data'))
    )
    post_publish = _find_nested_dict(item, ('stages', 'post_register_publish', 'data'))
    final_publish = _find_nested_dict(item, ('stages', 'final_result', 'data', 'post_register_publish'))
    profile_before_publish = _find_nested_dict(item, ('profile_before_publish',))
    before_profile = _find_nested_dict(item, ('before_profile',))
    after_profile = _find_nested_dict(item, ('after_profile',))
    post_publish_spec = post_publish.get('publish_spec') if isinstance(post_publish.get('publish_spec'), dict) else {}
    final_publish_spec = final_publish.get('publish_spec') if isinstance(final_publish.get('publish_spec'), dict) else {}
    title = _trim_text(
        publish_payload.get('title')
        or item.get('title')
        or post_publish_spec.get('title')
        or final_publish_spec.get('title')
    )
    if not title:
        title = _trim_text(link)
    body = _trim_text(publish_payload.get('body') or publish_payload.get('note_body'))
    body, body_topics = _split_body_topics(body)
    topics = _normalize_direct_topics((publish_payload.get('topics') or publish_payload.get('topics_text') or []) + body_topics)
    images = _unique_text_values(_listish(publish_payload.get('images')) + _listish(publish_payload.get('image_paths')))
    cover_image = _trim_text(publish_payload.get('cover_image') or publish_payload.get('cover_image_path') or (images[0] if images else ''))

    material_dir = _trim_text(publish_payload.get('material_dir') or item.get('material_dir'))
    material_id = _trim_text(publish_payload.get('material_id') or item.get('material_id') or item.get('note'))
    if (not body or not images) and material_dir:
        directory = Path(material_dir).expanduser()
        if directory.exists():
            txt_paths = [directory / f'{material_id}.txt'] if material_id else []
            txt_paths.extend(sorted(directory.glob('*.txt')))
            if not body:
                for txt_path in txt_paths:
                    if txt_path.exists():
                        body, material_topics = _split_body_topics(txt_path.read_text(encoding='utf-8', errors='ignore'))
                        topics = _normalize_direct_topics(topics + material_topics)
                        break
            if not images:
                image_candidates = [
                    str(child.resolve())
                    for child in sorted(directory.iterdir())
                    if child.suffix.lower() in {'.jpg', '.jpeg', '.png', '.webp'}
                ]
                images = image_candidates[:9]
                cover_image = cover_image or (images[0] if images else '')

    note_key = hashlib.sha1(link.encode('utf-8')).hexdigest()[:12]
    public_images = [_copy_history_asset_to_run_logs(image, note_key=note_key) for image in images]
    public_images = [image for image in public_images if image]
    public_cover = _copy_history_asset_to_run_logs(cover_image, note_key=note_key) if cover_image else (public_images[0] if public_images else '')

    logged_at = _trim_text(
        item.get('created_at')
        or item.get('updated_at')
        or item.get('finished_at')
        or post_publish.get('updated_at')
        or final_publish.get('updated_at')
    )
    account_name = _trim_text(
        item.get('nickname')
        or item.get('account_name')
        or profile.get('nickname')
        or profile.get('display_name')
        or profile_before_publish.get('nickname')
        or before_profile.get('nickname')
        or after_profile.get('nickname')
        or (
            post_publish.get('profile_before_publish', {}).get('nickname')
            if isinstance(post_publish.get('profile_before_publish'), dict)
            else ''
        )
    )
    if not account_name:
        account_name = _trim_text(final_publish.get('profile_before_publish', {}).get('nickname') if isinstance(final_publish.get('profile_before_publish'), dict) else '')
    xhs_user_id = _trim_text(
        item.get('xhs_user_id')
        or profile.get('xhs_user_id')
        or profile_before_publish.get('xhs_user_id')
        or before_profile.get('xhs_user_id')
        or after_profile.get('xhs_user_id')
        or post_publish.get('xhs_user_id')
        or final_publish.get('xhs_user_id')
    )

    return {
        'note_link': link,
        'title': title or link,
        'note_body': body,
        'topics': topics,
        'cover_image': public_cover,
        'image_paths': public_images,
        'account_name': account_name,
        'xhs_user_id': xhs_user_id,
        'slot_index': item.get('slot') or item.get('slot_index') or post_publish.get('slot') or final_publish.get('slot'),
        'logged_at': logged_at,
        'source_logs': [_safe_relative_log_path(path)],
        'source_meta': {
            'source_json_path': _safe_relative_log_path(path),
            'material_id': material_id,
            'material_dir': material_dir,
            'raw_cover_image': cover_image,
            'raw_image_paths': images,
        },
    }


def _extract_history_note_candidates_from_log(path: Path, content: Optional[str] = None) -> list[dict[str, Any]]:
    candidates: list[dict[str, Any]] = []
    for item in _iter_json_log_objects(path, content):
        if path.name == 'summary.json' and isinstance(item.get('jobs'), list):
            for job in item.get('jobs') or []:
                if not isinstance(job, dict):
                    continue
                enriched = {
                    **job,
                    'run_id': item.get('run_id'),
                    'run_dir': item.get('run_dir'),
                    'updated_at': job.get('finished_at') or item.get('updated_at'),
                }
                candidate = _extract_history_note_candidate(enriched, path)
                if candidate:
                    candidates.append(candidate)
        candidate = _extract_history_note_candidate(item, path)
        if candidate:
            candidates.append(candidate)
    return candidates


def _merge_history_candidate(existing: dict[str, Any], incoming: dict[str, Any]) -> dict[str, Any]:
    merged = dict(existing)
    for key in ('title', 'note_body', 'cover_image', 'account_name', 'xhs_user_id', 'slot_index', 'logged_at'):
        if not _trim_text(merged.get(key)) and _trim_text(incoming.get(key)):
            merged[key] = incoming.get(key)
    merged['topics'] = _normalize_direct_topics((merged.get('topics') or []) + (incoming.get('topics') or []))
    merged['image_paths'] = _unique_text_values((merged.get('image_paths') or []) + (incoming.get('image_paths') or []))
    merged['source_logs'] = _unique_text_values((merged.get('source_logs') or []) + (incoming.get('source_logs') or []))
    source_meta = merged.get('source_meta') if isinstance(merged.get('source_meta'), dict) else {}
    incoming_meta = incoming.get('source_meta') if isinstance(incoming.get('source_meta'), dict) else {}
    merged['source_meta'] = {**source_meta, **{k: v for k, v in incoming_meta.items() if v not in (None, '', [])}}
    return merged


def _iter_history_log_paths() -> list[Path]:
    if not RUN_LOGS_DIR.exists():
        return []

    paths: set[Path] = set()
    paths.update(path for path in RUN_LOGS_DIR.glob('*publish*.json') if path.is_file())
    paths.update(path for path in RUN_LOGS_DIR.glob('*published*.json') if path.is_file())

    for dirname in ('manual-published-notes', 'checkpoints'):
        directory = RUN_LOGS_DIR / dirname
        if directory.exists():
            paths.update(
                path
                for path in directory.glob('*.json*')
                if path.is_file() and path.suffix in {'.json', '.jsonl'}
            )

    scheduler_dir = RUN_LOGS_DIR / 'scheduler'
    if scheduler_dir.exists():
        paths.update(path for path in scheduler_dir.glob('*/summary.json') if path.is_file())
        for value in _HISTORY_SCAN_EXTRA_PATHS:
            path = Path(value)
            if path.is_file() and path.suffix in {'.json', '.jsonl'}:
                paths.add(path)

    return sorted(paths, key=lambda item: str(item))


def _history_scan_signature(paths: list[Path]) -> tuple[tuple[str, int, int], ...]:
    signature: list[tuple[str, int, int]] = []
    for path in paths:
        try:
            stat = path.stat()
        except OSError:
            continue
        signature.append((str(path), int(stat.st_mtime_ns), int(stat.st_size)))
    return tuple(signature)


def _history_extra_log_paths(candidates: list[dict[str, Any]]) -> tuple[str, ...]:
    paths: set[str] = set()
    for candidate in candidates:
        source_meta = candidate.get('source_meta') if isinstance(candidate.get('source_meta'), dict) else {}
        source_path = _trim_text(source_meta.get('source_json_path'))
        if source_path and source_path.endswith('/summary.json'):
            summary_path = RUN_LOGS_DIR / source_path
            try:
                parsed = json.loads(summary_path.read_text(encoding='utf-8', errors='ignore'))
            except Exception:
                continue
            jobs = parsed.get('jobs') if isinstance(parsed, dict) else []
            for job in jobs if isinstance(jobs, list) else []:
                if not isinstance(job, dict) or not _published_link_from_log_object(job):
                    continue
                log_file = _trim_text(job.get('log_file') or job.get('checkpoint_path'))
                if log_file:
                    paths.add(log_file)
    return tuple(sorted(paths))


def _scan_history_published_notes() -> list[dict[str, Any]]:
    global _HISTORY_SCAN_CACHE_HIT, _HISTORY_SCAN_EXTRA_PATHS, _HISTORY_SCAN_PATHS_SIGNATURE, _HISTORY_SCAN_SIGNATURE, _HISTORY_SCAN_CACHE
    if not RUN_LOGS_DIR.exists():
        _HISTORY_SCAN_CACHE_HIT = False
        return []

    paths = _iter_history_log_paths()
    paths_signature = _history_scan_signature(paths)
    if paths_signature == _HISTORY_SCAN_PATHS_SIGNATURE and _HISTORY_SCAN_CACHE:
        _HISTORY_SCAN_CACHE_HIT = True
        return [dict(item) for item in _HISTORY_SCAN_CACHE]

    log_texts: list[tuple[Path, str]] = []
    for path in paths:
        log_text = _read_json_log_text(path)
        if any(marker in log_text for marker in _HISTORY_SCAN_LINK_MARKERS):
            log_texts.append((path, log_text))

    signature = _history_scan_signature([path for path, _ in log_texts])
    if signature == _HISTORY_SCAN_SIGNATURE:
        _HISTORY_SCAN_CACHE_HIT = True
        return [dict(item) for item in _HISTORY_SCAN_CACHE]
    _HISTORY_SCAN_CACHE_HIT = False

    candidates_by_link: dict[str, dict[str, Any]] = {}
    for path, log_text in log_texts:
        for candidate in _extract_history_note_candidates_from_log(path, log_text):
            link = _normalize_published_note_link(candidate.get('note_link'))
            if not link:
                continue
            candidate['note_link'] = link
            if link in candidates_by_link:
                candidates_by_link[link] = _merge_history_candidate(candidates_by_link[link], candidate)
            else:
                candidates_by_link[link] = candidate

    candidates = list(candidates_by_link.values())
    extra_paths = _history_extra_log_paths(candidates)
    if extra_paths != _HISTORY_SCAN_EXTRA_PATHS:
        _HISTORY_SCAN_EXTRA_PATHS = extra_paths
        return _scan_history_published_notes()

    _HISTORY_SCAN_PATHS_SIGNATURE = paths_signature
    _HISTORY_SCAN_SIGNATURE = signature
    _HISTORY_SCAN_CACHE = [dict(item) for item in candidates]
    return candidates


async def _resolve_history_account_id(db: AsyncSession, candidate: dict[str, Any]) -> int:
    xhs_user_id = _trim_text(candidate.get('xhs_user_id'))
    account_name = _trim_text(candidate.get('account_name'))
    if xhs_user_id:
        row = (
            await db.execute(
                text(
                    """
                    SELECT id
                    FROM accounts
                    WHERE xhs_user_id = :xhs_user_id
                    ORDER BY id DESC
                    LIMIT 1
                    """
                ),
                {'xhs_user_id': xhs_user_id},
            )
        ).mappings().first()
        if row:
            return int(row.get('id') or 1)
    if account_name:
        row = (
            await db.execute(
                text(
                    """
                    SELECT id
                    FROM accounts
                    WHERE nickname = :account_name OR display_name = :account_name
                    ORDER BY id DESC
                    LIMIT 1
                    """
                ),
                {'account_name': account_name},
            )
        ).mappings().first()
        if row:
            return int(row.get('id') or 1)
    return 1


def _build_history_payload(candidate: dict[str, Any], existing_payload: dict[str, Any]) -> dict[str, Any]:
    payload = dict(existing_payload)
    payload['channel'] = payload.get('channel') or 'history_import'
    for key in ('title', 'note_body', 'cover_image'):
        current_value = _trim_text(payload.get(key))
        incoming_value = _trim_text(candidate.get(key))
        if incoming_value and (not current_value or (key == 'title' and current_value == _normalize_published_note_link(candidate.get('note_link')))):
            payload[key] = candidate.get(key)
    payload['topics'] = _normalize_direct_topics((payload.get('topics') or []) + (candidate.get('topics') or []))
    payload['image_paths'] = _unique_text_values((payload.get('image_paths') or []) + (candidate.get('image_paths') or []))
    payload['source_logs'] = _unique_text_values((payload.get('source_logs') or []) + (candidate.get('source_logs') or []))
    source_meta = payload.get('source_meta') if isinstance(payload.get('source_meta'), dict) else {}
    incoming_meta = candidate.get('source_meta') if isinstance(candidate.get('source_meta'), dict) else {}
    payload['source_meta'] = {**source_meta, **incoming_meta}
    payload['source_meta'].update(
        {
            'account_name': _trim_text(candidate.get('account_name')) or source_meta.get('account_name'),
            'xhs_user_id': _trim_text(candidate.get('xhs_user_id')) or source_meta.get('xhs_user_id'),
            'slot_index': candidate.get('slot_index') or source_meta.get('slot_index'),
            'logged_at': _trim_text(candidate.get('logged_at')) or source_meta.get('logged_at'),
        }
    )
    payload['imported_at'] = payload.get('imported_at') or datetime.utcnow().isoformat(timespec='seconds')
    payload['history_refreshed_at'] = datetime.utcnow().isoformat(timespec='seconds')
    return payload


async def _import_history_published_dispatches(db: AsyncSession, *, force: bool = False) -> dict[str, int]:
    global _HISTORY_IMPORT_LAST_RUN_AT, _HISTORY_IMPORT_LAST_RESULT
    async with _HISTORY_IMPORT_LOCK:
        now = datetime.utcnow()
        if (
            not force
            and _HISTORY_IMPORT_LAST_RUN_AT is not None
            and (now - _HISTORY_IMPORT_LAST_RUN_AT).total_seconds() < HISTORY_IMPORT_MIN_INTERVAL_SECONDS
        ):
            return dict(_HISTORY_IMPORT_LAST_RESULT)

        candidates = await asyncio.to_thread(_scan_history_published_notes)
        if not force and _HISTORY_SCAN_CACHE_HIT:
            _HISTORY_IMPORT_LAST_RUN_AT = now
            _HISTORY_IMPORT_LAST_RESULT = {'scanned': len(candidates), 'inserted': 0, 'updated': 0}
            return dict(_HISTORY_IMPORT_LAST_RESULT)

        inserted = 0
        updated = 0
        account_id_cache: dict[tuple[str, str], int] = {}
        for candidate in candidates:
            note_link = _normalize_published_note_link(candidate.get('note_link'))
            if not note_link:
                continue
            history_client_note_id = f"history-published-{hashlib.sha1(note_link.encode('utf-8')).hexdigest()[:12]}"
            existing_row = (
                await db.execute(
                    text(
                        """
                        SELECT client_note_id, payload, title, account_name
                        FROM note_publish_dispatches
                        WHERE note_link = :note_link
                           OR client_note_id = :client_note_id
                        LIMIT 1
                        """
                    ),
                    {
                        'note_link': note_link,
                        'client_note_id': history_client_note_id,
                    },
                )
            ).mappings().first()
            existing_payload = _parse_json_object((existing_row or {}).get('payload'))
            payload = _build_history_payload(candidate, existing_payload)
            client_note_id = _trim_text((existing_row or {}).get('client_note_id')) or history_client_note_id
            account_key = (_trim_text(candidate.get('xhs_user_id')), _trim_text(candidate.get('account_name')))
            if account_key not in account_id_cache:
                account_id_cache[account_key] = await _resolve_history_account_id(db, candidate)
            account_id = account_id_cache[account_key]
            await db.execute(
                text(
                    """
                    INSERT INTO note_publish_dispatches (
                        client_note_id, source_project_id, source_project_name, account_id, account_name,
                        title, batch_id, status, attempt_count, note_link, error_message, payload, published_at, updated_at
                    ) VALUES (
                        :client_note_id, 'history-import', '历史发布回灌', :account_id, :account_name,
                        :title, NULL, 'published', 1, :note_link, NULL, :payload, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                    )
                    ON CONFLICT(client_note_id) DO UPDATE SET
                        source_project_id = COALESCE(note_publish_dispatches.source_project_id, excluded.source_project_id),
                        source_project_name = COALESCE(note_publish_dispatches.source_project_name, excluded.source_project_name),
                        account_id = CASE WHEN note_publish_dispatches.account_id IS NULL OR note_publish_dispatches.account_id = 1 THEN excluded.account_id ELSE note_publish_dispatches.account_id END,
                        account_name = COALESCE(NULLIF(note_publish_dispatches.account_name, ''), excluded.account_name),
                        title = CASE
                            WHEN note_publish_dispatches.title IS NULL
                              OR note_publish_dispatches.title = ''
                              OR note_publish_dispatches.title = note_publish_dispatches.note_link
                            THEN excluded.title
                            ELSE note_publish_dispatches.title
                        END,
                        status = CASE WHEN note_publish_dispatches.status IN ('queued', 'publishing') THEN 'published' ELSE note_publish_dispatches.status END,
                        note_link = COALESCE(NULLIF(note_publish_dispatches.note_link, ''), excluded.note_link),
                        payload = excluded.payload,
                        published_at = COALESCE(note_publish_dispatches.published_at, CURRENT_TIMESTAMP),
                        updated_at = CURRENT_TIMESTAMP
                    """
                ),
                {
                    'client_note_id': client_note_id,
                    'account_id': account_id,
                    'account_name': _trim_text(candidate.get('account_name')) or None,
                    'title': _trim_text(candidate.get('title')) or note_link,
                    'note_link': note_link,
                    'payload': json.dumps(payload, ensure_ascii=False),
                },
            )
            if existing_row:
                updated += 1
            else:
                inserted += 1
        if inserted or updated:
            await db.commit()
        _HISTORY_IMPORT_LAST_RUN_AT = now
        _HISTORY_IMPORT_LAST_RESULT = {'scanned': len(candidates), 'inserted': inserted, 'updated': updated}
        return dict(_HISTORY_IMPORT_LAST_RESULT)


def _normalize_tags(value: Any) -> List[str]:
    if not value:
        return []
    if isinstance(value, str):
        items = [item.strip() for item in value.split(',')]
    else:
        items = [str(item or '').strip() for item in value]
    result: List[str] = []
    for item in items:
        if item and item not in result:
            result.append(item)
    return result


def _status_tag(status: Any) -> str:
    return str(status or '').strip().lower() or 'pending'


def _build_ops_defaults() -> dict:
    return {
        'publish': AccountOpsPublishDefaults().model_dump(),
        'nurture': AccountOpsNurtureDefaults().model_dump(),
        'settings': {
            'publish_concurrent': 2,
            'nurture_concurrent': 2,
            'max_image_uploads': 9,
            'default_preview_mode': 'note',
            'default_task_view': 'workbench',
            'publish_success_requires_link': True,
        },
    }


def _flatten_publish_config(request: AccountOpsPublishBatchRequest) -> dict:
    payload = request.model_dump()
    defaults = payload.get('defaults') or {}
    publish = defaults.get('publish') or {}
    flattened = {
        'account_ids': payload.get('account_ids') or [],
        'concurrent': int(payload.get('concurrent') or 2),
        'stop_cloud_after_run': bool(payload.get('stop_cloud_after_run', False)),
        'defaults': defaults,
        'overrides': payload.get('overrides') or [],
    }
    for key, value in publish.items():
        flattened[key] = value
    return flattened


def _flatten_nurture_config(request: AccountOpsNurtureBatchRequest) -> dict:
    payload = request.model_dump()
    defaults = payload.get('defaults') or {}
    nurture = defaults.get('nurture') or {}
    flattened = {
        'account_ids': payload.get('account_ids') or [],
        'concurrent': int(payload.get('concurrent') or 2),
        'defaults': defaults,
        'overrides': payload.get('overrides') or [],
    }
    for key, value in nurture.items():
        flattened[key] = value
    return flattened


async def _load_recent_batches(db: AsyncSession, *, limit: int = 12, offset: int = 0, task_type: Optional[str] = None) -> dict:
    where_sql = "task_type IN ('publish', 'nurture')"
    params: dict[str, Any] = {'limit': int(limit), 'offset': int(offset)}
    normalized_task_type = str(task_type or '').strip().lower()
    if normalized_task_type in {'publish', 'nurture'}:
        where_sql = 'task_type = :task_type'
        params['task_type'] = normalized_task_type

    total = int((await db.execute(text(f"SELECT COUNT(*) FROM batch_tasks WHERE {where_sql}"), params)).scalar() or 0)
    rows = (
        await db.execute(
            text(
                f"""
                SELECT bt.batch_id, bt.task_type, bt.total_count, bt.success_count, bt.failed_count, bt.running_count,
                       bt.progress_percentage, bt.status, bt.summary, bt.created_at, bt.started_at, bt.completed_at, bt.updated_at,
                       COALESCE(
                         (
                           SELECT tp.message
                           FROM task_progress tp
                           WHERE tp.task_id = bt.id AND tp.status = 'failed'
                           ORDER BY tp.updated_at DESC, tp.created_at DESC, tp.id DESC
                           LIMIT 1
                         ),
                         (
                           SELECT tp.message
                           FROM task_progress tp
                           WHERE tp.task_id = bt.id
                           ORDER BY tp.updated_at DESC, tp.created_at DESC, tp.id DESC
                           LIMIT 1
                         )
                       ) AS latest_message
                FROM batch_tasks bt
                WHERE {where_sql}
                ORDER BY bt.created_at DESC
                LIMIT :limit OFFSET :offset
                """
            ),
            params,
        )
    ).fetchall()
    items = []
    for row in rows:
        items.append(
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
                'latest_message': row[13],
            }
        )
    return {'items': items, 'total': total}


async def _get_batch_task_type(db: AsyncSession, batch_id: str) -> Optional[str]:
    row = (
        await db.execute(
            text('SELECT task_type FROM batch_tasks WHERE batch_id = :batch_id LIMIT 1'),
            {'batch_id': batch_id},
        )
    ).fetchone()
    if not row:
        return None
    task_type = str(row[0] or '').strip().lower()
    return task_type or None


async def _load_failed_account_ids(db: AsyncSession, batch_id: str) -> List[int]:
    rows = (
        await db.execute(
            text(
                """
                SELECT account_id
                FROM task_progress
                WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND status = 'failed'
                ORDER BY updated_at DESC, created_at DESC
                """
            ),
            {'batch_id': batch_id},
        )
    ).fetchall()
    account_ids: List[int] = []
    for row in rows:
        try:
            account_id = int(row[0])
        except Exception:
            continue
        if account_id not in account_ids:
            account_ids.append(account_id)
    return account_ids


@router.get('/bootstrap')
async def get_account_ops_bootstrap(db: AsyncSession = Depends(get_db)):
    overview = await AccountOverviewService.get_overview(db, limit=2000)
    risk_rows = (
        await db.execute(select(Account.id, Account.risk_level, Account.tags, Account.status, Account.remark))
    ).all()
    account_meta = {
        int(row[0]): {
            'risk_level': row[1] or 'low',
            'tags': _normalize_tags(row[2]),
            'status': row[3] or 'pending',
            'remark': row[4] or '',
        }
        for row in risk_rows
        if row[0] is not None
    }
    slot_indexes = sorted(
        {
            int(slot_index)
            for slot_index in (
                item.get('current_slot_index')
                for item in (overview.get('accounts') or [])
            )
            if slot_index not in (None, '')
        }
    )
    slot_binding_map = await XHSSlotProxyBindingService.resolve_slot_order_bindings(slot_indexes)
    accounts = []
    for item in overview.get('accounts') or []:
        account_id = item.get('id')
        if account_id is None:
            continue
        meta = account_meta.get(int(account_id), {})
        slot_index = item.get('current_slot_index')
        can_publish = bool(slot_index not in (None, '') and str(item.get('current_cloud_name') or '').strip())
        slot_binding = slot_binding_map.get(int(slot_index)) if slot_index not in (None, '') else None
        order_id = None
        if slot_binding and slot_binding.get('order_id') not in (None, ''):
            order_id = int(slot_binding.get('order_id'))
        can_nurture = bool(can_publish and order_id)
        readiness = 'ready' if can_publish and item.get('is_running') else ('offline' if not item.get('is_running') else 'needs_attention')
        accounts.append(
            {
                **item,
                'risk_level': meta.get('risk_level', 'low'),
                'status': meta.get('status') or item.get('status') or 'pending',
                'tags': meta.get('tags', []),
                'remark': meta.get('remark', ''),
                'operation_flags': {
                    'can_publish': can_publish,
                    'can_nurture': can_nurture,
                    'canghai_order_id': order_id,
                    'is_running': bool(item.get('is_running')),
                    'readiness': readiness,
                },
            }
        )

    recent = await _load_recent_batches(db, limit=12, offset=0)
    return {
        'success': True,
        'data': {
            'summary': overview.get('summary') or {},
            'accounts': accounts,
            'recent_batches': recent['items'],
            'recent_total': recent['total'],
            'defaults': _build_ops_defaults(),
            'flow_steps': {
                'publish': BatchPublishService.get_flow_steps(),
                'nurture': BatchNurtureService.get_flow_steps(),
            },
        },
    }


@router.get('/publish-accounts')
async def get_publish_accounts(limit: int = Query(default=1000, ge=1, le=2000), db: AsyncSession = Depends(get_db)):
    accounts = (
        await db.execute(
            select(Account)
            .where(AccountManager.user_visible_account_condition())
            .order_by(Account.updated_at.desc(), Account.created_at.desc(), Account.id.desc())
            .limit(int(limit))
        )
    ).scalars().all()
    if not accounts:
        return {'success': True, 'data': {'accounts': []}}

    account_ids = [int(account.id) for account in accounts if account.id is not None]
    runtime_rows = (
        await db.execute(
            select(AccountRuntimeBinding, Slot, CloudInstance, Device)
            .outerjoin(Slot, Slot.id == AccountRuntimeBinding.slot_id)
            .outerjoin(CloudInstance, CloudInstance.id == AccountRuntimeBinding.cloud_instance_id)
            .outerjoin(Device, Device.id == CloudInstance.local_device_id)
            .where(
                AccountRuntimeBinding.account_id.in_(account_ids),
                AccountRuntimeBinding.is_current.is_(True),
            )
            .order_by(
                AccountRuntimeBinding.account_id,
                CloudInstance.is_running.desc(),
                AccountRuntimeBinding.started_at.desc(),
                AccountRuntimeBinding.id.desc(),
            )
        )
    ).all()
    runtime_by_account_id: dict[int, tuple[Any, Any, Any, Any]] = {}
    for binding, slot, cloud, device in runtime_rows:
        account_id = getattr(binding, 'account_id', None)
        if account_id is None or int(account_id) in runtime_by_account_id:
            continue
        runtime_by_account_id[int(account_id)] = (binding, slot, cloud, device)

    items: list[dict[str, Any]] = []
    for account in accounts:
        account_id = int(account.id or 0)
        binding, slot, cloud, device = runtime_by_account_id.get(account_id, (None, None, None, None))
        slot_index = (
            AccountOverviewService._slot_global_index(slot, getattr(slot, 'index_num', None))
            if slot is not None
            else None
        )
        current_cloud_name = _trim_text(getattr(cloud, 'cloud_name', ''))
        is_running = bool(getattr(cloud, 'is_running', False))
        can_publish = bool(slot_index and current_cloud_name)
        readiness = 'ready' if can_publish and is_running else ('offline' if not is_running else 'needs_attention')
        display_name = AccountOverviewService._pick_first_present(
            getattr(account, 'display_name', None),
            getattr(account, 'nickname', None),
            getattr(account, 'xhs_user_id', None),
            getattr(account, 'phone', None),
        )
        items.append(
            {
                'id': account_id,
                'phone': getattr(account, 'phone', '') or '',
                'current_name': display_name or f'账号 {account_id}',
                'display_name': display_name or '',
                'nickname': getattr(account, 'nickname', '') or '',
                'xhs_user_id': getattr(account, 'xhs_user_id', '') or '',
                'avatar_url': getattr(account, 'avatar_url', '') or '',
                'avatar_local_path': AccountManager._local_asset_to_public_url(getattr(account, 'avatar_local_path', None)) or getattr(account, 'avatar_local_path', None) or '',
                'status': str(getattr(getattr(account, 'status', ''), 'value', getattr(account, 'status', '')) or 'pending'),
                'account_state': getattr(account, 'account_state', '') or '',
                'tags': getattr(account, 'tags', None) or [],
                'remark': getattr(account, 'remark', '') or '',
                'is_running': is_running,
                'register_date': getattr(account, 'register_date', None),
                'created_at': getattr(account, 'created_at', None),
                'current_ip': getattr(account, 'current_ip', None) or (getattr(device, 'proxy_ip', '') if device is not None else ''),
                'proxy_region': getattr(account, 'proxy_region', None) or (getattr(device, 'proxy_region', '') if device is not None else ''),
                'current_slot_id': getattr(slot, 'id', None),
                'current_slot_name': getattr(slot, 'slot_name', '') if slot is not None else '',
                'current_slot_index': slot_index,
                'current_cloud_instance_id': getattr(cloud, 'id', None),
                'current_cloud_name': current_cloud_name,
                'current_device_id': getattr(device, 'id', None),
                'current_device_name': getattr(device, 'device_name', '') if device is not None else '',
                'current_device_port': getattr(device, 'port', None),
                'current_runtime_ip': getattr(cloud, 'runtime_ip', '') if cloud is not None else '',
                'current_host_ip': AccountOverviewService._resolve_runtime_host_ip(getattr(cloud, 'host_ip', None), getattr(device, 'port', None)) if cloud is not None else '',
                'operation_flags': {
                    'can_publish': can_publish,
                    'can_nurture': False,
                    'canghai_order_id': None,
                    'is_running': is_running,
                    'readiness': readiness,
                },
            }
        )

    return {'success': True, 'data': {'accounts': items}}


@router.post('/assets')
async def upload_account_ops_asset(
    kind: str = Form(default='note-image'),
    file: UploadFile = File(...),
):
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail='上传文件不能为空')
    if not str(file.content_type or '').startswith('image/'):
        raise HTTPException(status_code=400, detail='当前仅支持上传图片文件')
    asset = _store_binary_asset(kind=_safe_filename(kind or 'note-image'), filename=file.filename or 'asset.jpg', content=content)
    return {'success': True, 'data': asset}


@router.post('/publish-batches')
async def create_publish_batch(
    request: AccountOpsPublishBatchRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    if not request.account_ids:
        raise HTTPException(status_code=400, detail='请至少选择一个账号')
    service = BatchPublishService(db)
    try:
        config = _flatten_publish_config(request)
        config = await _materialize_publish_batch_assets(config)
        config['track_dispatch_records'] = True
        task_info = await service.create_batch_task(request.account_ids, config, created_by='account_ops_workbench')
        background_tasks.add_task(run_batch_publish_task, task_info['batch_id'], config)
        return {'success': True, 'message': '批量发文任务已创建', 'data': task_info}
    except HTTPException:
        raise
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        await service.close()


@router.post('/publish-direct')
async def create_direct_publish(
    request: AccountOpsDirectPublishRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    client_note_id = _trim_text(request.client_note_id)
    if not client_note_id:
        raise HTTPException(status_code=400, detail='client_note_id 不能为空')

    existing = await _get_note_dispatch_record(db, client_note_id)
    if existing:
        existing = await _sync_note_dispatch_record(db, existing)
        existing_account_id = int(existing.get('account_id') or 0)
        if existing_account_id != int(request.account_id):
            raise HTTPException(
                status_code=409,
                detail=f"该笔记已绑定账号 {existing.get('account_name') or existing_account_id}，不能改派到其他账号",
            )
        if str(existing.get('status') or '').lower() in DIRECT_PUBLISH_STATUS_READY:
            return {
                'success': True,
                'message': '该笔记已存在发布指派，返回当前状态',
                'data': existing,
            }

    cover_reference = _trim_text(request.cover_image)
    image_references = [item for item in request.image_urls if _trim_text(item)]
    if not cover_reference and image_references:
        cover_reference = _trim_text(image_references[0])
        image_references = image_references[1:]
    elif cover_reference and image_references and _trim_text(image_references[0]) == cover_reference:
        image_references = image_references[1:]

    try:
        cover_image = await _materialize_publish_asset(
            cover_reference,
            kind='creator-direct-publish',
            fallback_name=f"cover-{uuid4().hex[:8]}",
        )
        image_paths: List[str] = []
        for index, reference in enumerate(image_references, start=1):
            local_path = await _materialize_publish_asset(
                reference,
                kind='creator-direct-publish',
                fallback_name=f"image-{index}-{uuid4().hex[:8]}",
            )
            if local_path and local_path not in image_paths:
                image_paths.append(local_path)
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f'发布素材准备失败：{exc}') from exc

    config = _build_direct_publish_config(request, cover_image=cover_image, image_paths=image_paths)
    service = BatchPublishService(db)
    try:
        targets = await service._load_publish_targets([int(request.account_id)])
        if not targets:
            raise RuntimeError('目标账号当前没有可发布的云机上下文，请先确保账号已绑定坑位并处于可发布状态')
        target = targets[0]
        task_info = await service.create_batch_task([int(request.account_id)], config, created_by='creator_direct_publish')
        background_tasks.add_task(run_batch_publish_task, task_info['batch_id'], config)
    except HTTPException:
        raise
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    finally:
        await service.close()

    payload = {
        'channel': 'ai_publish_center',
        'title': _trim_text(request.note_title),
        'note_body': _trim_text(request.note_body),
        'topics': _normalize_direct_topics(request.topics),
        'cover_image': cover_reference or cover_image,
        'image_urls': [item for item in ([cover_reference] if cover_reference else []) + image_references if _trim_text(item)],
        'stored_cover_image': cover_image,
        'stored_image_paths': image_paths,
        'image_count': len(image_paths) + (1 if cover_image else 0),
        'remote_album_dir': _trim_text(request.remote_album_dir) or DEFAULT_PUBLISH_REMOTE_ALBUM_DIR,
        'album_name': _trim_text(request.album_name) or DEFAULT_PUBLISH_ALBUM_NAME,
        'timeout_seconds': int(request.timeout_seconds),
    }
    params = {
        'client_note_id': client_note_id,
        'source_project_id': _trim_text(request.source_project_id) or None,
        'source_project_name': _trim_text(request.source_project_name) or None,
        'account_id': int(request.account_id),
        'account_name': _trim_text(target.get('account_name')) or _trim_text(target.get('nickname')) or f"账号 {request.account_id}",
        'title': _trim_text(request.note_title),
        'batch_id': task_info['batch_id'],
        'status': 'queued',
        'note_link': None,
        'error_message': None,
        'payload': json.dumps(payload, ensure_ascii=False),
    }

    if existing:
        await db.execute(
            text(
                """
                UPDATE note_publish_dispatches
                SET source_project_id = :source_project_id,
                    source_project_name = :source_project_name,
                    account_id = :account_id,
                    account_name = :account_name,
                    title = :title,
                    batch_id = :batch_id,
                    status = :status,
                    attempt_count = COALESCE(attempt_count, 0) + 1,
                    note_link = :note_link,
                    error_message = :error_message,
                    payload = :payload,
                    published_at = NULL,
                    updated_at = CURRENT_TIMESTAMP
                WHERE client_note_id = :client_note_id
                """
            ),
            params,
        )
    else:
        await db.execute(
            text(
                """
                INSERT INTO note_publish_dispatches (
                    client_note_id, source_project_id, source_project_name, account_id, account_name,
                    title, batch_id, status, attempt_count, note_link, error_message, payload
                ) VALUES (
                    :client_note_id, :source_project_id, :source_project_name, :account_id, :account_name,
                    :title, :batch_id, :status, 1, :note_link, :error_message, :payload
                )
                """
            ),
            params,
        )

    record = await _get_note_dispatch_record(db, client_note_id)
    if record is None:
        raise HTTPException(status_code=500, detail='发布指派创建成功，但读取状态失败')
    record['batch'] = {
        'batch_id': task_info['batch_id'],
        'status': 'pending',
        'task_type': 'publish',
    }
    return {
        'success': True,
        'message': '已创建单笔记单账号发布任务',
        'data': record,
    }


@router.get('/publish-direct/status')
async def get_direct_publish_status(
    client_note_id: str,
    db: AsyncSession = Depends(get_db),
):
    record = await _get_note_dispatch_record(db, client_note_id)
    if record is None:
        raise HTTPException(status_code=404, detail='未找到该笔记的发布指派记录')
    record = await _sync_note_dispatch_record(db, record)
    return {
        'success': True,
        'data': record,
    }


@router.get('/publish-direct/records')
async def list_direct_publish_records(
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    status: Optional[str] = None,
    account_id: Optional[int] = None,
    search: Optional[str] = None,
    sync_running: bool = False,
    sync_batches: bool = True,
    db: AsyncSession = Depends(get_db),
):
    synced_batch_records = 0
    history_import = await _import_history_published_dispatches(db)
    if sync_batches:
        synced_batch_records = await _sync_recent_publish_dispatches(db)
    payload = await _load_note_dispatch_records(
        db,
        limit=limit,
        offset=offset,
        status=status,
        account_id=account_id,
        search=search,
        sync_running=sync_running,
    )
    return {
        'success': True,
        'data': payload['items'],
        'summary': payload['summary'],
        'synced_batch_records': synced_batch_records,
        'history_import': history_import,
        'pagination': {
            'limit': max(1, min(int(limit or 50), 200)),
            'offset': max(0, int(offset or 0)),
            'total': payload['total'],
        },
    }


@router.post('/publish-direct/manual-track/preview')
async def preview_manual_tracking_record(
    request: AccountOpsManualTrackPreviewRequest,
    db: AsyncSession = Depends(get_db),
):
    target = _normalize_published_note_link(request.target)
    if not target:
        raise HTTPException(status_code=400, detail='请填写要提取的笔记链接或博主名称')

    raw_type = _trim_text(request.target_type).lower()
    looks_like_url = bool(re.search(r'https?://|xhslink\.|xiaohongshu\.|rednote\.', target, re.IGNORECASE))
    target_type = 'note' if looks_like_url else raw_type
    if target_type not in {'note', 'author'}:
        target_type = 'note' if looks_like_url else 'author'

    category = _trim_text(request.category) or _suggest_tracking_category(target_type, target, request.note)
    existing = await _get_existing_manual_tracking_record(db, target_type=target_type, target=target)
    if existing and _manual_tracking_record_is_reusable(existing):
        preview = _manual_track_preview_from_record(
            existing,
            target_type=target_type,
            target=target,
            category=category,
            note=_trim_text(request.note),
            title_override=_trim_text(request.title),
        )
        if target_type == 'note' and bool(request.generate_comments) and (bool(request.refresh_comments) or not _listish(preview.get('ai_comments'))):
            comment_result = await _generate_track_comments(
                preview.get('snapshot') if isinstance(preview.get('snapshot'), dict) else {},
                style=_trim_text(request.comment_style) or 'natural',
                count=max(1, min(int(request.max_comments or 3), 8)),
            )
            preview['ai_comments'] = _unique_text_values(comment_result.get('comments') or [])[:8]
            preview['comment_source'] = {
                'mode': 'ai_from_note',
                'style': _trim_text(request.comment_style) or 'natural',
                'provider_status': comment_result.get('provider_status'),
                'source': comment_result.get('source'),
                'generated_at': datetime.utcnow().isoformat(timespec='seconds'),
            }
        return {
            'success': True,
            'message': '笔记已在发布追踪中，直接复用已有记录',
            'data': preview,
        }

    preview = await _preview_manual_track_target(
        target_type=target_type,
        target=target,
        category=category,
        note=_trim_text(request.note),
        title_override=_trim_text(request.title),
        comment_style=_trim_text(request.comment_style) or 'natural',
        max_comments=max(1, min(int(request.max_comments or 3), 8)),
        generate_comments=bool(request.generate_comments),
    )
    return {
        'success': True,
        'message': '笔记已提取' if target_type == 'note' else '追踪对象已识别',
        'data': preview,
    }


@router.post('/publish-direct/manual-track')
async def create_manual_tracking_record(
    request: AccountOpsManualTrackRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    target = _normalize_published_note_link(request.target)
    if not target:
        raise HTTPException(status_code=400, detail='请填写要追踪的链接或博主名称')

    raw_type = _trim_text(request.target_type).lower()
    looks_like_url = bool(re.search(r'https?://|xhslink\.|xiaohongshu\.|rednote\.', target, re.IGNORECASE))
    target_type = 'note' if looks_like_url else raw_type
    if target_type not in {'note', 'author'}:
        target_type = 'author'

    category = _trim_text(request.category) or _suggest_tracking_category(target_type, target, request.note)
    operator_note = _trim_text(request.note)
    client_note_id = _manual_track_id(target_type, target)
    existing = await _get_existing_manual_tracking_record(db, target_type=target_type, target=target)
    if existing and _manual_tracking_record_is_reusable(existing):
        record = await _update_existing_manual_tracking_record(
            db,
            existing,
            target_type=target_type,
            target=target,
            category=category,
            note=operator_note,
            title=_trim_text(request.title),
            ai_comments=request.ai_comments,
            snapshot_override=request.note_snapshot,
        )
        return {
            'success': True,
            'message': '已在发布追踪中，未重复提取',
            'data': record,
        }

    preview = await _preview_manual_track_target(
        target_type=target_type,
        target=target,
        category=category,
        note=operator_note,
        title_override=_trim_text(request.title),
        ai_comments=request.ai_comments,
        snapshot_override=request.note_snapshot,
        generate_comments=bool(request.generate_comments),
    )
    snapshot = preview.get('snapshot') if isinstance(preview.get('snapshot'), dict) else None
    fetch_error = _trim_text(preview.get('fetch_error'))
    note_link = _trim_text(preview.get('note_link'))
    title = _trim_text(preview.get('title')) or target
    account_name = _trim_text(preview.get('account_name')) or '手动追踪'
    status = _trim_text(preview.get('status')) or ('published' if target_type == 'note' else 'tracking')

    if existing:
        record = await _update_existing_manual_tracking_record(
            db,
            existing,
            target_type=target_type,
            target=target,
            category=category,
            note=operator_note,
            title=title,
            ai_comments=preview.get('ai_comments') or request.ai_comments,
            snapshot_override=snapshot,
            comment_source=preview.get('comment_source') if isinstance(preview.get('comment_source'), dict) else None,
        )
        return {
            'success': True,
            'message': '已补全发布追踪里的笔记快照',
            'data': record,
        }

    payload = _build_manual_track_payload(
        target_type=target_type,
        target=target,
        category=category,
        note=operator_note,
        snapshot=snapshot,
        fetch_error=fetch_error,
        ai_comments=preview.get('ai_comments') or request.ai_comments,
        comment_source=preview.get('comment_source') if isinstance(preview.get('comment_source'), dict) else None,
    )
    await db.execute(
        text(
            """
            INSERT INTO note_publish_dispatches (
                client_note_id, source_project_id, source_project_name, account_id, account_name,
                title, batch_id, status, attempt_count, note_link, error_message, payload, published_at, updated_at
            ) VALUES (
                :client_note_id, 'manual-track', :source_project_name, 1, :account_name,
                :title, NULL, :status, 1, :note_link, :error_message, :payload, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
            )
            ON CONFLICT(client_note_id) DO UPDATE SET
                source_project_id = 'manual-track',
                source_project_name = excluded.source_project_name,
                account_name = excluded.account_name,
                title = excluded.title,
                status = excluded.status,
                note_link = COALESCE(NULLIF(excluded.note_link, ''), note_publish_dispatches.note_link),
                error_message = excluded.error_message,
                payload = excluded.payload,
                updated_at = CURRENT_TIMESTAMP
            """
        ),
        {
            'client_note_id': client_note_id,
            'source_project_name': '手动追踪 · ' + category,
            'account_name': account_name,
            'title': title,
            'status': status,
            'note_link': note_link or None,
            'error_message': fetch_error or None,
            'payload': json.dumps(payload, ensure_ascii=False),
        },
    )
    await db.commit()
    record = await _get_note_dispatch_record(db, client_note_id)
    if target_type == 'note' and not _note_snapshot_has_detail(snapshot):
        background_tasks.add_task(_refresh_manual_note_snapshot, client_note_id, target)
    return {
        'success': True,
        'message': '已加入发布追踪',
        'data': record,
    }


@router.patch('/publish-direct/manual-track/{client_note_id}')
async def update_manual_tracking_record(
    client_note_id: str,
    request: AccountOpsManualTrackUpdateRequest,
    db: AsyncSession = Depends(get_db),
):
    row = (
        await db.execute(
            text(
                """
                SELECT client_note_id, source_project_id, title, payload
                FROM note_publish_dispatches
                WHERE client_note_id = :client_note_id
                LIMIT 1
                """
            ),
            {'client_note_id': _trim_text(client_note_id)},
        )
    ).mappings().first()
    if not row:
        raise HTTPException(status_code=404, detail='未找到该追踪记录')
    if _trim_text(row.get('source_project_id')) != 'manual-track':
        raise HTTPException(status_code=400, detail='只能修改手动加入的追踪记录')

    payload = _parse_json_object(row.get('payload'))
    title = _trim_text(request.title) or _trim_text(row.get('title')) or _trim_text(payload.get('title'))
    category = _trim_text(request.category) or _trim_text(payload.get('tracking_category'))
    operator_note = _trim_text(request.note) if request.note is not None else _trim_text(payload.get('operator_note'))
    comments = _unique_text_values(request.ai_comments)[:8]
    if title:
        payload['title'] = title
        snapshot = payload.get('note_snapshot') if isinstance(payload.get('note_snapshot'), dict) else None
        if snapshot is not None:
            snapshot['title'] = title
    if category:
        payload['tracking_category'] = category
        snapshot = payload.get('note_snapshot') if isinstance(payload.get('note_snapshot'), dict) else None
        if snapshot is not None:
            snapshot['tags'] = _unique_text_values(_listish(snapshot.get('tags')) + [category])
    payload['operator_note'] = operator_note
    if comments:
        payload['ai_comments'] = comments
        payload['comment_source'] = {
            **(_parse_json_object(payload.get('comment_source')) if not isinstance(payload.get('comment_source'), dict) else payload.get('comment_source')),
            'edited': True,
            'edited_at': datetime.utcnow().isoformat(timespec='seconds'),
        }
    else:
        payload.pop('ai_comments', None)

    await db.execute(
        text(
            """
            UPDATE note_publish_dispatches
            SET title = COALESCE(NULLIF(:title, ''), title),
                source_project_name = CASE
                    WHEN :category <> '' THEN '手动追踪 · ' || :category
                    ELSE source_project_name
                END,
                payload = :payload,
                updated_at = CURRENT_TIMESTAMP
            WHERE client_note_id = :client_note_id
            """
        ),
        {
            'client_note_id': _trim_text(client_note_id),
            'title': title,
            'category': category,
            'payload': json.dumps(payload, ensure_ascii=False),
        },
    )
    await db.commit()
    return {
        'success': True,
        'message': '追踪内容已保存',
        'data': await _get_note_dispatch_record(db, client_note_id),
    }


@router.post('/nurture-batches')
async def create_nurture_batch(
    request: AccountOpsNurtureBatchRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    if not request.account_ids:
        raise HTTPException(status_code=400, detail='请至少选择一个账号')
    service = BatchNurtureService(db)
    try:
        config = _flatten_nurture_config(request)
        tracking_summary = await ensure_target_note_links_tracked(
            db,
            config,
            source_label='养号目标笔记',
        )
        _ensure_target_links_have_keywords(config)
        _ensure_ai_comments_confirmed(config)
        task_info = await service.create_batch_task(request.account_ids, config, created_by='account_ops_workbench')
        task_info['tracking_import'] = tracking_summary
        background_tasks.add_task(run_batch_nurture_task, task_info['batch_id'], task_info.get('run_config') or config)
        return {'success': True, 'message': '批量养号任务已创建', 'data': task_info}
    except HTTPException:
        raise
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        await service.close()


@router.get('/batches')
async def list_account_ops_batches(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    task_type: Optional[str] = None,
    db: AsyncSession = Depends(get_db),
):
    payload = await _load_recent_batches(db, limit=limit, offset=offset, task_type=task_type)
    return {
        'success': True,
        'data': payload['items'],
        'pagination': {'limit': limit, 'offset': offset, 'total': payload['total']},
    }


@router.get('/batches/{batch_id}')
async def get_account_ops_batch(batch_id: str, db: AsyncSession = Depends(get_db)):
    task_type = await _get_batch_task_type(db, batch_id)
    if task_type == 'publish':
        service = BatchPublishService(db)
    elif task_type == 'nurture':
        service = BatchNurtureService(db)
    else:
        raise HTTPException(status_code=404, detail='批次不存在')
    try:
        payload = await service.get_batch_task_status(batch_id)
        if not payload:
            raise HTTPException(status_code=404, detail='批次不存在')
        return {'success': True, 'data': payload}
    finally:
        await service.close()


@router.get('/batches/{batch_id}/details')
async def get_account_ops_batch_details(batch_id: str, db: AsyncSession = Depends(get_db)):
    task_type = await _get_batch_task_type(db, batch_id)
    if task_type == 'publish':
        service = BatchPublishService(db)
    elif task_type == 'nurture':
        service = BatchNurtureService(db)
    else:
        raise HTTPException(status_code=404, detail='批次不存在')
    try:
        payload = await service.get_batch_details(batch_id)
        return {'success': True, 'data': payload}
    finally:
        await service.close()


@router.get('/batches/{batch_id}/details/{account_id}/steps')
async def get_account_ops_batch_steps(batch_id: str, account_id: int, db: AsyncSession = Depends(get_db)):
    task_type = await _get_batch_task_type(db, batch_id)
    if task_type == 'publish':
        service = BatchPublishService(db)
    elif task_type == 'nurture':
        service = BatchNurtureService(db)
    else:
        raise HTTPException(status_code=404, detail='批次不存在')
    try:
        payload = await service.get_account_steps(batch_id, account_id)
        return {'success': True, 'data': payload}
    finally:
        await service.close()


@router.post('/batches/{batch_id}/pause')
async def pause_account_ops_batch(batch_id: str, db: AsyncSession = Depends(get_db)):
    task_type = await _get_batch_task_type(db, batch_id)
    if task_type == 'publish':
        stop_requested = BatchPublishService.request_cancel(batch_id)
    elif task_type == 'nurture':
        stop_requested = BatchNurtureService.request_cancel(batch_id)
    else:
        raise HTTPException(status_code=404, detail='批次不存在')

    await db.execute(
        text(
            """
            UPDATE batch_tasks
            SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP
            WHERE batch_id = :batch_id AND task_type = :task_type AND status IN ('pending', 'running')
            """
        ),
        {'batch_id': batch_id, 'task_type': task_type},
    )
    await db.commit()
    return {
        'success': True,
        'message': '已请求暂停批次',
        'data': {'batch_id': batch_id, 'task_type': task_type, 'stop_requested': bool(stop_requested)},
    }


@router.post('/batches/{batch_id}/retry-failed')
async def retry_failed_accounts(
    batch_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    task_type = await _get_batch_task_type(db, batch_id)
    if task_type not in {'publish', 'nurture'}:
        raise HTTPException(status_code=404, detail='批次不存在')

    failed_account_ids = await _load_failed_account_ids(db, batch_id)
    if not failed_account_ids:
        raise HTTPException(status_code=400, detail='当前批次没有失败账号可重试')

    config_row = (
        await db.execute(text('SELECT config FROM batch_tasks WHERE batch_id = :batch_id LIMIT 1'), {'batch_id': batch_id})
    ).fetchone()
    config = _parse_json_object(config_row[0] if config_row else None)
    if not config:
        raise HTTPException(status_code=400, detail='未找到原始批次配置，无法重试')
    config['account_ids'] = failed_account_ids
    overrides = []
    for item in config.get('overrides') or []:
        if not isinstance(item, dict):
            continue
        try:
            override_account_id = int(item.get('account_id'))
        except Exception:
            continue
        if override_account_id in failed_account_ids:
            overrides.append(item)
    config['overrides'] = overrides

    if task_type == 'publish':
        config['track_dispatch_records'] = True
        service = BatchPublishService(db)
        try:
            task_info = await service.create_batch_task(failed_account_ids, config, created_by='account_ops_retry')
            background_tasks.add_task(run_batch_publish_task, task_info['batch_id'], config)
        finally:
            await service.close()
    else:
        service = BatchNurtureService(db)
        try:
            task_info = await service.create_batch_task(failed_account_ids, config, created_by='account_ops_retry')
            background_tasks.add_task(run_batch_nurture_task, task_info['batch_id'], task_info.get('run_config') or config)
        finally:
            await service.close()

    return {'success': True, 'message': '失败账号补跑任务已创建', 'data': task_info}
