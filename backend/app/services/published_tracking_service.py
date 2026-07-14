from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.services.content_reference_service import ContentReferenceService


def _trim_text(value: Any) -> str:
    return str(value or '').strip()


def _unique_text_values(values: Any, *, limit: int | None = None) -> list[str]:
    result: list[str] = []
    raw_values = values if isinstance(values, (list, tuple, set)) else [values]
    for raw in raw_values:
        text_value = _trim_text(raw)
        if not text_value:
            continue
        parts = text_value.splitlines() if '\n' in text_value else [text_value]
        for part in parts:
            item = _trim_text(part)
            if item and item not in result:
                result.append(item)
            if limit is not None and len(result) >= limit:
                return result
    return result


def _normalize_note_link(value: Any) -> str:
    text_value = _trim_text(value).strip('"\'')
    if not text_value:
        return ''
    text_value = text_value.replace('\\/', '/').rstrip('\\).]},;，。')
    embedded = re.search(
        r'(?:https?://)?(?:www\.)?(?:xhslink\.com|xhslink\.cn|xiaohongshu\.com|xiaohongshu\.cn|rednote\.com)/[^\s，。；;）)】\]]+',
        text_value,
        re.IGNORECASE,
    )
    if embedded:
        text_value = embedded.group(0).rstrip('\\).]},;，。')
    if text_value and not re.match(r'^https?://', text_value, re.IGNORECASE):
        text_value = f'https://{text_value}'
    return text_value


def _tracking_client_note_id(target_type: str, target: str) -> str:
    clean_type = re.sub(r"[^0-9A-Za-z._-]+", "-", _trim_text(target_type)).strip("-._").lower() or 'target'
    digest = hashlib.sha1(_trim_text(target).encode('utf-8', errors='ignore')).hexdigest()[:14]
    return f'manual-track-{clean_type[:72]}-{digest}'


def _candidate_key(url: str) -> str:
    return _normalize_note_link(url).lower()


def _target_spec_urls(spec: dict[str, Any]) -> list[str]:
    urls: list[str] = []
    for key in ('source_url', 'note_url', 'url'):
        url = _normalize_note_link(spec.get(key))
        if url and url not in urls:
            urls.append(url)
    return urls


def _comments_from_spec(spec: dict[str, Any]) -> list[str]:
    for key in ('comment_pool', 'comments', 'ai_comments'):
        comments = _unique_text_values(spec.get(key), limit=8)
        if comments:
            return comments
    return []


def _tags_from_spec(spec: dict[str, Any], category: str) -> list[str]:
    raw_tags = spec.get('tags')
    if isinstance(raw_tags, str):
        tag_values: Any = re.split(r'[\n,，#]+', raw_tags)
    elif isinstance(raw_tags, (list, tuple, set)):
        tag_values = raw_tags
    else:
        tag_values = []
    return _unique_text_values([category, *list(tag_values)])


def _snapshot_from_spec(url: str, spec: dict[str, Any], *, category: str) -> dict[str, Any]:
    note_id = _trim_text(spec.get('note_id') or spec.get('source_note_id') or ContentReferenceService._guess_note_id(url))
    image_urls = _unique_text_values(spec.get('image_urls') or spec.get('images'))
    cover_image_url = _trim_text(spec.get('cover_image_url') or spec.get('cover') or (image_urls[0] if image_urls else ''))
    title = _trim_text(spec.get('title') or spec.get('display_label'))
    body_text = _trim_text(spec.get('body_text') or spec.get('content') or spec.get('desc'))
    return {
        'source_url': url,
        'source_note_id': note_id,
        'author_name': _trim_text(spec.get('author_name')),
        'author_id': _trim_text(spec.get('author_id')),
        'author_red_id': _trim_text(spec.get('author_red_id') or spec.get('red_id')),
        'author_avatar_url': _trim_text(spec.get('author_avatar_url')),
        'title': title or f'待补全对标笔记 {note_id[-8:] if note_id else "未知"}',
        'body_text': body_text or '已先保存链接，后台可继续补全正文、图片和互动数据。',
        'cover_image_url': cover_image_url,
        'image_urls': image_urls,
        'engagement': spec.get('engagement') if isinstance(spec.get('engagement'), dict) else {},
        'comment_preview': spec.get('comment_preview') if isinstance(spec.get('comment_preview'), list) else [],
        'tags': _tags_from_spec(spec, category),
        'fetch_status': _trim_text(spec.get('fetch_status')) or ('provided' if title or body_text or cover_image_url else 'placeholder'),
        'fetch_error': spec.get('fetch_error'),
        'fetched_at': datetime.utcnow().isoformat(timespec='seconds'),
    }


def _merge_candidate(candidates: dict[str, dict[str, Any]], url: str, spec: dict[str, Any], *, category: str) -> None:
    normalized_url = _normalize_note_link(url)
    key = _candidate_key(normalized_url)
    if not key:
        return
    current = candidates.get(key) or {'url': normalized_url, 'spec': {}, 'category': category}
    current_spec = current.get('spec') if isinstance(current.get('spec'), dict) else {}
    merged_spec = {**current_spec, **{k: v for k, v in spec.items() if v not in (None, '', [], {})}}
    current['spec'] = merged_spec
    if category and not _trim_text(current.get('category')):
        current['category'] = category
    candidates[key] = current


def _collect_from_nurture_config(config: dict[str, Any], candidates: dict[str, dict[str, Any]], *, category: str) -> None:
    if not isinstance(config, dict):
        return
    local_category = _trim_text(config.get('category') or config.get('name') or category)
    for url in config.get('target_note_urls') or []:
        _merge_candidate(candidates, _trim_text(url), {}, category=local_category)
    for url in ContentReferenceService.extract_xhs_urls(_trim_text(config.get('target_notes_text'))):
        _merge_candidate(candidates, url, {}, category=local_category)
    for spec in config.get('target_note_specs') or []:
        if not isinstance(spec, dict):
            continue
        spec_category = _trim_text(spec.get('keyword') or spec.get('category') or local_category)
        for url in _target_spec_urls(spec):
            _merge_candidate(candidates, url, spec, category=spec_category)
    for task in config.get('search_tasks') or []:
        if isinstance(task, dict):
            _collect_from_nurture_config(task, candidates, category=_trim_text(task.get('keyword')) or local_category)


def collect_target_note_tracking_candidates(config: dict[str, Any]) -> list[dict[str, Any]]:
    candidates: dict[str, dict[str, Any]] = {}
    if not isinstance(config, dict):
        return []
    _collect_from_nurture_config(config, candidates, category='常规追踪')
    defaults = config.get('defaults') if isinstance(config.get('defaults'), dict) else {}
    post_register_nurture = defaults.get('post_register_nurture') if isinstance(defaults.get('post_register_nurture'), dict) else {}
    _collect_from_nurture_config(post_register_nurture, candidates, category='注册后养号')
    for account in config.get('accounts') or []:
        if not isinstance(account, dict):
            continue
        nurture = account.get('nurture') if isinstance(account.get('nurture'), dict) else {}
        _collect_from_nurture_config(nurture, candidates, category='注册后养号')
    return list(candidates.values())


async def ensure_target_note_links_tracked(
    db: AsyncSession,
    config: dict[str, Any],
    *,
    source_label: str = '养号目标笔记',
) -> dict[str, int]:
    candidates = collect_target_note_tracking_candidates(config)
    imported_count = 0
    existing_count = 0
    for candidate in candidates:
        url = _normalize_note_link(candidate.get('url'))
        if not url:
            continue
        spec = candidate.get('spec') if isinstance(candidate.get('spec'), dict) else {}
        category = _trim_text(candidate.get('category')) or '常规追踪'
        note_id = _trim_text(spec.get('note_id') or spec.get('source_note_id') or ContentReferenceService._guess_note_id(url))
        existing = None
        if note_id:
            existing = (
                await db.execute(
                    text(
                        """
                        SELECT client_note_id
                        FROM note_publish_dispatches
                        WHERE note_link LIKE :note_id OR payload LIKE :note_id
                        ORDER BY updated_at DESC
                        LIMIT 1
                        """
                    ),
                    {'note_id': f'%{note_id}%'},
                )
            ).mappings().first()
        client_note_id = _trim_text(existing.get('client_note_id')) if existing else _tracking_client_note_id('note', url)
        existed = bool(existing) or bool(
            (
                await db.execute(
                    text(
                        """
                        SELECT 1
                        FROM note_publish_dispatches
                        WHERE client_note_id = :client_note_id
                        LIMIT 1
                        """
                    ),
                    {'client_note_id': client_note_id},
                )
            ).first()
        )
        snapshot = _snapshot_from_spec(url, spec, category=category)
        comments = _comments_from_spec(spec)
        payload = {
            'channel': 'manual_tracking',
            'tracking_type': 'note',
            'tracking_target': url,
            'tracking_category': category,
            'operator_note': '',
            'created_from': 'nurture_target_note',
            'tracked_at': datetime.utcnow().isoformat(timespec='seconds'),
            'note_snapshot': snapshot,
        }
        if comments:
            payload['ai_comments'] = comments
        title = _trim_text(spec.get('title') or spec.get('display_label') or snapshot.get('title')) or url
        account_name = _trim_text(spec.get('author_name')) or '手动追踪'
        await db.execute(
            text(
                """
                INSERT INTO note_publish_dispatches (
                    client_note_id, source_project_id, source_project_name, account_id, account_name,
                    title, batch_id, status, attempt_count, note_link, error_message, payload, published_at, updated_at
                ) VALUES (
                    :client_note_id, 'manual-track', :source_project_name, 1, :account_name,
                    :title, NULL, 'published', 1, :note_link, NULL, :payload, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP
                )
                ON CONFLICT(client_note_id) DO UPDATE SET
                    source_project_id = COALESCE(note_publish_dispatches.source_project_id, 'manual-track'),
                    source_project_name = COALESCE(NULLIF(note_publish_dispatches.source_project_name, ''), excluded.source_project_name),
                    account_name = COALESCE(NULLIF(excluded.account_name, ''), note_publish_dispatches.account_name),
                    title = COALESCE(NULLIF(excluded.title, ''), note_publish_dispatches.title),
                    status = CASE WHEN note_publish_dispatches.status IN ('queued', 'publishing') THEN 'published' ELSE note_publish_dispatches.status END,
                    note_link = COALESCE(NULLIF(note_publish_dispatches.note_link, ''), excluded.note_link),
                    payload = CASE
                        WHEN note_publish_dispatches.payload IS NULL
                          OR lower(CAST(note_publish_dispatches.payload AS TEXT)) LIKE '%"fetch_status": "placeholder"%'
                          OR lower(CAST(note_publish_dispatches.payload AS TEXT)) LIKE '%"fetch_status":"placeholder"%'
                          OR lower(CAST(note_publish_dispatches.payload AS TEXT)) LIKE '%"fetch_status": "pending"%'
                          OR lower(CAST(note_publish_dispatches.payload AS TEXT)) LIKE '%"fetch_status":"pending"%'
                          OR lower(CAST(note_publish_dispatches.payload AS TEXT)) LIKE '%"fetch_status": "timeout"%'
                          OR lower(CAST(note_publish_dispatches.payload AS TEXT)) LIKE '%"fetch_status":"timeout"%'
                          OR lower(CAST(note_publish_dispatches.payload AS TEXT)) LIKE '%"fetch_status": "provided"%'
                          OR lower(CAST(note_publish_dispatches.payload AS TEXT)) LIKE '%"fetch_status":"provided"%'
                          OR lower(CAST(note_publish_dispatches.payload AS TEXT)) LIKE '%"fetch_status": "tracked"%'
                          OR lower(CAST(note_publish_dispatches.payload AS TEXT)) LIKE '%"fetch_status":"tracked"%'
                        THEN excluded.payload
                        ELSE note_publish_dispatches.payload
                    END,
                    published_at = COALESCE(note_publish_dispatches.published_at, CURRENT_TIMESTAMP),
                    updated_at = CURRENT_TIMESTAMP
                """
            ),
            {
                'client_note_id': client_note_id,
                'source_project_name': f'{source_label} · {category}',
                'account_name': account_name,
                'title': title,
                'note_link': url,
                'payload': json.dumps(payload, ensure_ascii=False),
            },
        )
        if existed:
            existing_count += 1
        else:
            imported_count += 1
    return {
        'total_input_urls': len(candidates),
        'imported_count': imported_count,
        'existing_count': existing_count,
    }
