from __future__ import annotations

import asyncio
import base64
import binascii
import json
import mimetypes
import re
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
from app.services.account_overview_service import AccountOverviewService
from app.services.batch_nurture_service import BatchNurtureService, run_batch_nurture_task
from app.services.batch_publish_service import BatchPublishService, run_batch_publish_task
from app.services.xhs_slot_proxy_binding_service import XHSSlotProxyBindingService

router = APIRouter()
RUN_LOGS_DIR = (Path(__file__).resolve().parents[4] / 'run-logs').resolve()
ACCOUNT_OPS_ASSET_ROOT = RUN_LOGS_DIR / 'account-ops-assets'
ACCOUNT_OPS_ASSET_ROOT.mkdir(parents=True, exist_ok=True)
MAX_PUBLISH_ASSET_BYTES = 12 * 1024 * 1024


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
    remote_album_dir: Optional[str] = Field(default=None)
    album_name: Optional[str] = Field(default=None)
    timeout_seconds: int = Field(default=420, ge=30, le=900)
    fail_pipeline_on_error: bool = Field(default=True)


class AccountOpsNurtureSearchTask(BaseModel):
    keyword: Optional[str] = Field(default=None)
    target_users: List[str] = Field(default_factory=list)
    note_title_keywords: List[str] = Field(default_factory=list)


class AccountOpsNurtureDefaults(BaseModel):
    enabled: bool = Field(default=False)
    search_tasks: List[AccountOpsNurtureSearchTask] = Field(default_factory=list)
    search_task_text: Optional[str] = Field(default=None)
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
    browse_only: bool = Field(default=False)
    browse_entry_mode: str = Field(default='search')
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
    benfuip_change_cityid: Optional[int] = Field(default=None)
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
    remote_album_dir: Optional[str] = Field(default=None)
    album_name: Optional[str] = Field(default=None)
    timeout_seconds: int = Field(default=420, ge=30, le=900)


def _safe_filename(name: str) -> str:
    normalized = re.sub(r"[^0-9A-Za-z._-]+", "-", str(name or "").strip()).strip("-._")
    return normalized or 'asset'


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
    with requests.get(url, timeout=(5, 20), stream=True) as response:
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


def _materialize_publish_asset_sync(reference: Any, *, kind: str, fallback_name: str) -> Optional[str]:
    text_value = _trim_text(reference)
    if not text_value:
        return None

    if text_value.startswith('/message-assets/'):
        relative = text_value.split('/message-assets/', 1)[1].lstrip('/')
        candidate = RUN_LOGS_DIR / relative
        if candidate.exists():
            return str(candidate.resolve())

    candidate_path = Path(text_value).expanduser()
    if candidate_path.exists():
        return str(candidate_path.resolve())

    parsed = urlparse(text_value)
    if parsed.scheme in {'http', 'https'} and parsed.path.startswith('/message-assets/'):
        relative = parsed.path.split('/message-assets/', 1)[1].lstrip('/')
        candidate = RUN_LOGS_DIR / relative
        if candidate.exists():
            return str(candidate.resolve())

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


def _serialize_dispatch_row(row: Any) -> dict:
    payload = _parse_json_object(row.get('payload'))
    return {
        'client_note_id': row.get('client_note_id'),
        'source_project_id': row.get('source_project_id'),
        'source_project_name': row.get('source_project_name'),
        'account_id': row.get('account_id'),
        'account_name': row.get('account_name'),
        'title': row.get('title'),
        'batch_id': row.get('batch_id'),
        'status': row.get('status') or 'queued',
        'attempt_count': int(row.get('attempt_count') or 1),
        'note_link': row.get('note_link'),
        'error_message': row.get('error_message'),
        'payload': payload,
        'published_at': _serialize_datetime(row.get('published_at')),
        'created_at': _serialize_datetime(row.get('created_at')),
        'updated_at': _serialize_datetime(row.get('updated_at')),
    }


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
        where_parts.append('LOWER(status) = :status')
        params['status'] = normalized_status

    if account_id not in (None, ''):
        params['account_id'] = int(account_id)
        where_parts.append('account_id = :account_id')

    search_text = _trim_text(search)
    if search_text:
        params['search'] = f"%{search_text}%"
        where_parts.append(
            """
            (
                client_note_id LIKE :search
                OR COALESCE(source_project_name, '') LIKE :search
                OR COALESCE(account_name, '') LIKE :search
                OR COALESCE(title, '') LIKE :search
                OR COALESCE(note_link, '') LIKE :search
            )
            """
        )

    where_sql = ' AND '.join(where_parts)

    rows = (
        await db.execute(
            text(
                f"""
                SELECT client_note_id, source_project_id, source_project_name, account_id, account_name,
                       title, batch_id, status, attempt_count, note_link, error_message, payload,
                       published_at, created_at, updated_at
                FROM note_publish_dispatches
                WHERE {where_sql}
                ORDER BY updated_at DESC, created_at DESC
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
                text(f"SELECT COUNT(*) FROM note_publish_dispatches WHERE {where_sql}"),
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
                    SUM(CASE WHEN LOWER(status) = 'queued' THEN 1 ELSE 0 END) AS queued_count,
                    SUM(CASE WHEN LOWER(status) = 'publishing' THEN 1 ELSE 0 END) AS publishing_count,
                    SUM(CASE WHEN LOWER(status) = 'published' THEN 1 ELSE 0 END) AS published_count,
                    SUM(CASE WHEN LOWER(status) = 'failed' THEN 1 ELSE 0 END) AS failed_count
                FROM note_publish_dispatches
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
            SELECT client_note_id, source_project_id, source_project_name, account_id, account_name,
                   title, batch_id, status, attempt_count, note_link, error_message, payload,
                   published_at, created_at, updated_at
            FROM note_publish_dispatches
            WHERE client_note_id = :client_note_id
            LIMIT 1
            """
        ),
        {'client_note_id': _trim_text(client_note_id)},
    )
    row = result.mappings().first()
    return _serialize_dispatch_row(dict(row)) if row else None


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
    error_message = _trim_text((detail or {}).get('failure_reason') or ((detail or {}).get('message') if normalized_status == 'failed' else '') or record.get('error_message')) or None
    account_name = _trim_text((detail or {}).get('account_name') or record.get('account_name')) or None

    await db.execute(
        text(
            """
            UPDATE note_publish_dispatches
            SET account_name = COALESCE(:account_name, account_name),
                status = :status,
                note_link = :note_link,
                error_message = :error_message,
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
            'remote_album_dir': _trim_text(request.remote_album_dir) or None,
            'album_name': _trim_text(request.album_name) or None,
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
        'remote_album_dir': _trim_text(request.remote_album_dir) or None,
        'album_name': _trim_text(request.album_name) or None,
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
    db: AsyncSession = Depends(get_db),
):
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
        'pagination': {
            'limit': max(1, min(int(limit or 50), 200)),
            'offset': max(0, int(offset or 0)),
            'total': payload['total'],
        },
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
        task_info = await service.create_batch_task(request.account_ids, config, created_by='account_ops_workbench')
        background_tasks.add_task(run_batch_nurture_task, task_info['batch_id'], config)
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
            background_tasks.add_task(run_batch_nurture_task, task_info['batch_id'], config)
        finally:
            await service.close()

    return {'success': True, 'message': '失败账号补跑任务已创建', 'data': task_info}
