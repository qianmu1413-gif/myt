from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

INITIAL_STATE_MARKER = 'window.__INITIAL_STATE__='
DEFAULT_HTML_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
}
NODE_VM_PARSE_SCRIPT = """
const fs = require('node:fs');
const vm = require('node:vm');

const body = fs.readFileSync(0, 'utf8').trim();
if (!body) {
  throw new Error('empty script body');
}
const value = vm.runInNewContext(`(${body})`, {}, { timeout: 1000 });
process.stdout.write(JSON.stringify(value));
""".strip()


def _clean_text(value: Any, limit: int = 5000) -> str:
    text = str(value or '').strip()
    if not text:
        return ''
    return ' '.join(text.split())[:limit]


def _to_int(value: Any) -> int:
    if value in (None, ''):
        return 0
    try:
        return int(float(str(value).strip()))
    except Exception:
        return 0


def _parse_datetime(value: Any) -> str | None:
    if value in (None, ''):
        return None
    if isinstance(value, (int, float)):
        ts = float(value)
    else:
        raw = str(value).strip()
        if raw.isdigit():
            ts = float(raw)
        else:
            try:
                parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return parsed.astimezone(timezone.utc).isoformat()
            except Exception:
                return None
    if ts > 10**12:
        ts = ts / 1000.0
    try:
        return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()
    except Exception:
        return None


def _pick_best_image(image: Any) -> dict[str, Any] | None:
    if not isinstance(image, dict):
        url = str(image or '').strip()
        return {'url': url} if url else None
    info_list = [item for item in (image.get('info_list') or image.get('infoList') or []) if isinstance(item, dict) and item.get('url')]
    ranked = sorted(
        info_list,
        key=lambda item: (_to_int(item.get('width')) * _to_int(item.get('height')), _to_int(item.get('file_size'))),
        reverse=True,
    )
    chosen = ranked[0] if ranked else image
    url = _normalize_asset_url(
        chosen.get('url')
        or image.get('url')
        or image.get('url_default')
        or image.get('url_pre')
        or image.get('urlDefault')
        or image.get('urlPre')
        or ''
    )
    if not url:
        return None
    return {
        'url': url,
        'width': _to_int(chosen.get('width') or image.get('width')),
        'height': _to_int(chosen.get('height') or image.get('height')),
    }


def _normalize_asset_url(value: Any) -> str:
    url = str(value or '').strip()
    if not url:
        return ''
    if url.startswith('//'):
        return f'https:{url}'
    if url.startswith('http://'):
        return re.sub(r'^http://', 'https://', url, flags=re.IGNORECASE)
    return url


def _extract_note_id_from_url(note_url: str) -> str:
    path = str(note_url or '').split('?', 1)[0]
    if not path:
        return ''
    parts = [item for item in path.rstrip('/').split('/') if item]
    return parts[-1] if parts else ''


def _extract_note_card(item: Any) -> dict[str, Any]:
    if not isinstance(item, dict):
        return {}
    note_card = item.get('note_card') or item.get('noteCard')
    if isinstance(note_card, dict):
        return note_card
    note = item.get('note')
    if isinstance(note, dict):
        nested = note.get('note_card') or note.get('noteCard')
        if isinstance(nested, dict):
            return nested
        return note
    return item


def _extract_tags(note_card: dict[str, Any], item: dict[str, Any]) -> list[str]:
    candidates = []
    for raw in [
        note_card.get('tag_list'),
        note_card.get('tagList'),
        note_card.get('topics'),
        item.get('tag_list'),
        item.get('topics'),
    ]:
        if isinstance(raw, list):
            candidates.extend(raw)
    tags: list[str] = []
    for entry in candidates:
        if isinstance(entry, dict):
            value = entry.get('name') or entry.get('tag') or entry.get('topic')
        else:
            value = entry
        text = _clean_text(value, 40)
        if text and text not in tags:
            tags.append(text)
    return tags[:10]


def _extract_images(note_card: dict[str, Any], item: dict[str, Any]) -> list[str]:
    picks: list[str] = []
    raw_list = note_card.get('image_list') or note_card.get('imageList') or item.get('image_list') or item.get('images') or []
    if isinstance(raw_list, list):
        for raw in raw_list:
            image = _pick_best_image(raw)
            if image and image.get('url'):
                normalized_url = _normalize_asset_url(image['url'])
                if normalized_url and normalized_url not in picks:
                    picks.append(normalized_url)
    for raw in [
        note_card.get('cover'),
        note_card.get('cover_info'),
        item.get('cover'),
        item.get('cover_info'),
        note_card.get('image'),
    ]:
        image = _pick_best_image(raw)
        if image and image.get('url'):
            normalized_url = _normalize_asset_url(image['url'])
            if normalized_url and normalized_url not in picks:
                picks.insert(0, normalized_url)
    return picks[:12]


def _extract_xsec_token(item: dict[str, Any], note_card: dict[str, Any]) -> str:
    for value in [
        item.get('xsec_token'),
        item.get('xsecToken'),
        note_card.get('xsec_token'),
        note_card.get('xsecToken'),
        (item.get('note') or {}).get('xsec_token') if isinstance(item.get('note'), dict) else None,
    ]:
        text = _clean_text(value, 255)
        if text:
            return text
    return ''


def _extract_note_id(item: dict[str, Any], note_card: dict[str, Any]) -> str:
    for value in [
        item.get('id'),
        item.get('note_id'),
        item.get('noteId'),
        note_card.get('note_id'),
        note_card.get('noteId'),
        (item.get('note') or {}).get('noteId') if isinstance(item.get('note'), dict) else None,
    ]:
        text = _clean_text(value, 64)
        if text:
            return text
    return ''


def _build_source_url(note_id: str, xsec_token: str, source_kind: str) -> str:
    if not note_id:
        return ''
    if not xsec_token:
        return f'https://www.xiaohongshu.com/explore/{note_id}'
    xsec_source = 'pc_feed' if source_kind == 'recommend' else 'pc_search'
    return f'https://www.xiaohongshu.com/explore/{note_id}?xsec_token={xsec_token}&xsec_source={xsec_source}'


def _normalize_note(item: dict[str, Any], source_kind: str, source_label: str) -> dict[str, Any]:
    note_card = _extract_note_card(item)
    note_id = _extract_note_id(item, note_card)
    xsec_token = _extract_xsec_token(item, note_card)
    user = note_card.get('user') if isinstance(note_card.get('user'), dict) else {}
    interact = note_card.get('interact_info') if isinstance(note_card.get('interact_info'), dict) else {}
    title = _clean_text(
        note_card.get('title')
        or note_card.get('display_title')
        or item.get('display_title')
        or item.get('title')
        or '',
        255,
    ) or f'热点笔记 {note_id[-8:] if note_id else "未命名"}'
    body_text = _clean_text(
        note_card.get('desc')
        or note_card.get('display_desc')
        or item.get('desc')
        or item.get('content')
        or '',
        5000,
    )
    image_urls = _extract_images(note_card, item)
    published_at = _parse_datetime(
        note_card.get('time')
        or note_card.get('publish_time')
        or note_card.get('publishTime')
        or item.get('time')
        or item.get('publish_time')
        or item.get('publishTime')
    )
    return {
        'source_kind': source_kind,
        'source_label': source_label,
        'source_note_id': note_id,
        'xsec_token': xsec_token,
        'source_url': _build_source_url(note_id, xsec_token, source_kind),
        'author_name': _clean_text(user.get('nickname') or item.get('user_name'), 255),
        'author_id': _clean_text(user.get('user_id') or user.get('userid') or item.get('user_id'), 100),
        'title': title,
        'body_text': body_text,
        'cover_image_url': image_urls[0] if image_urls else '',
        'image_urls': image_urls,
        'engagement': {
            'liked_count': _to_int(interact.get('liked_count') or item.get('liked_count')),
            'collected_count': _to_int(interact.get('collected_count') or item.get('collected_count')),
            'comment_count': _to_int(interact.get('comment_count') or item.get('comment_count')),
        },
        'tags': _extract_tags(note_card, item),
        'published_at': published_at,
        'raw_payload': item,
    }


def _merge_note(base_note: dict[str, Any], detail_note: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base_note)
    for key in ['author_name', 'author_id', 'title', 'body_text', 'cover_image_url', 'source_url', 'source_note_id', 'published_at']:
        if detail_note.get(key):
            merged[key] = detail_note[key]
    if detail_note.get('image_urls'):
        merged['image_urls'] = detail_note['image_urls']
        merged['cover_image_url'] = detail_note['image_urls'][0]
    if detail_note.get('tags'):
        merged['tags'] = detail_note['tags']
    engagement = dict(base_note.get('engagement') or {})
    engagement.update({k: v for k, v in (detail_note.get('engagement') or {}).items() if v is not None and v != ''})
    merged['engagement'] = engagement
    source_meta = dict(base_note.get('source_meta') or {})
    detail_meta = dict(detail_note.get('source_meta') or {})
    if source_meta or detail_meta:
        labels = []
        for item in [*(source_meta.get('labels') or []), *(detail_meta.get('labels') or []), detail_note.get('source_label')]:
            text = _clean_text(item, 120)
            if text and text not in labels:
                labels.append(text)
        merged['source_meta'] = {**source_meta, **detail_meta, 'labels': labels}
    merged['raw_payload'] = {
        'list_item': base_note.get('raw_payload') or {},
        'detail_item': detail_note.get('raw_payload') or {},
    }
    return merged


def _extract_initial_state(html: str) -> dict[str, Any]:
    start = str(html or '').find(INITIAL_STATE_MARKER)
    if start < 0:
        raise RuntimeError('页面里未找到 __INITIAL_STATE__')
    script_start = start + len(INITIAL_STATE_MARKER)
    script_end = str(html).find('</script>', script_start)
    if script_end < 0:
        raise RuntimeError('页面状态脚本不完整')
    script_body = str(html)[script_start:script_end].strip()
    if not script_body:
        raise RuntimeError('页面状态脚本为空')

    process = subprocess.run(
        ['node', '-e', NODE_VM_PARSE_SCRIPT],
        input=script_body,
        capture_output=True,
        text=True,
        timeout=15,
    )
    stdout = str(process.stdout or '').strip()
    stderr = str(process.stderr or '').strip()
    if process.returncode != 0 or not stdout:
        raise RuntimeError(stderr or 'Node 解析 __INITIAL_STATE__ 失败')
    parsed = json.loads(stdout)
    return parsed if isinstance(parsed, dict) else {}


def _normalize_note_from_html(note_url: str, note_state: dict[str, Any], source_kind: str, source_label: str) -> dict[str, Any]:
    image_list = [item for item in (note_state.get('imageList') or []) if isinstance(item, dict)]
    images: list[str] = []
    for image in image_list:
        info_list = [
            {
                'url': _normalize_asset_url(item.get('url')),
                'width': _to_int(item.get('width')),
                'height': _to_int(item.get('height')),
            }
            for item in (image.get('infoList') or [])
            if isinstance(item, dict) and _normalize_asset_url(item.get('url'))
        ]
        best_url = (
            _normalize_asset_url(image.get('url'))
            or _normalize_asset_url(image.get('urlDefault'))
            or _normalize_asset_url(image.get('urlPre'))
            or (info_list[0].get('url') if info_list else '')
        )
        if best_url and best_url not in images:
            images.append(best_url)

    user = note_state.get('user') if isinstance(note_state.get('user'), dict) else {}
    interact = note_state.get('interactInfo') if isinstance(note_state.get('interactInfo'), dict) else {}
    tag_list = note_state.get('tagList') if isinstance(note_state.get('tagList'), list) else []
    if not tag_list and isinstance(note_state.get('topics'), list):
        tag_list = note_state.get('topics')
    tags: list[str] = []
    for item in tag_list:
        value = item.get('name') if isinstance(item, dict) else item
        text = _clean_text(value, 40)
        if text and text not in tags:
            tags.append(text)

    note_id = _clean_text(note_state.get('noteId') or _extract_note_id_from_url(note_url), 64)
    published_at = _parse_datetime(note_state.get('time') or note_state.get('publishTime'))
    return {
        'source_kind': source_kind,
        'source_label': source_label,
        'source_note_id': note_id,
        'xsec_token': '',
        'source_url': note_url,
        'author_name': _clean_text(user.get('nickname') or user.get('nickName'), 255),
        'author_id': _clean_text(user.get('userId') or user.get('user_id'), 100),
        'title': _clean_text(note_state.get('title') or note_state.get('displayTitle'), 255),
        'body_text': _clean_text(note_state.get('desc') or note_state.get('displayDesc'), 5000),
        'cover_image_url': images[0] if images else '',
        'image_urls': images,
        'engagement': {
            'liked_count': _to_int(interact.get('likedCount')),
            'collected_count': _to_int(interact.get('collectedCount')),
            'comment_count': _to_int(interact.get('commentCount')),
            'share_count': _to_int(interact.get('shareCount')),
        },
        'tags': tags,
        'published_at': published_at,
        'source_meta': {
            'detail_source': 'html_fallback',
            'author_avatar_url': _normalize_asset_url(user.get('avatar')),
            'note_type': _clean_text(note_state.get('type') or note_state.get('noteType'), 40),
            'image_count': len(images),
        },
        'raw_payload': {'note_state': note_state},
    }


def _fetch_html_note_fallback(note_url: str, cookie: str, source_kind: str, source_label: str) -> dict[str, Any]:
    response = requests.get(
        note_url,
        headers={**DEFAULT_HTML_HEADERS, 'Cookie': cookie},
        timeout=25,
    )
    response.raise_for_status()
    html = str(response.text or '')
    if not html:
        raise RuntimeError('HTML 回退拿到空页面')

    initial_state = _extract_initial_state(html)
    note_detail_map = (
        initial_state.get('note', {}).get('noteDetailMap')
        if isinstance(initial_state.get('note'), dict)
        else None
    )
    if not isinstance(note_detail_map, dict) or not note_detail_map:
        raise RuntimeError('页面状态里没有 noteDetailMap')

    note_id = _extract_note_id_from_url(note_url)
    target_entry = note_detail_map.get(note_id) if note_id else None
    if not isinstance(target_entry, dict):
        target_entry = next(
            (item for item in note_detail_map.values() if isinstance(item, dict) and isinstance(item.get('note'), dict) and item.get('note', {}).get('noteId')),
            None,
        )
    note_state = target_entry.get('note') if isinstance(target_entry, dict) and isinstance(target_entry.get('note'), dict) else None
    if not isinstance(note_state, dict):
        raise RuntimeError('页面状态里没有可用的笔记详情')
    return _normalize_note_from_html(note_url, note_state, source_kind, source_label)


@contextmanager
def _spider_runtime(spider_root: Path):
    previous_cwd = Path.cwd()
    os.chdir(spider_root)
    sys.path.insert(0, str(spider_root))
    try:
        yield
    finally:
        os.chdir(previous_cwd)
        if sys.path and sys.path[0] == str(spider_root):
            sys.path.pop(0)


def _load_api(spider_root: Path):
    with _spider_runtime(spider_root):
        from apis.xhs_pc_apis import XHS_Apis  # type: ignore

        return XHS_Apis()


def _available_channels(api: Any, cookie: str) -> list[dict[str, Any]]:
    success, msg, payload = api.get_homefeed_all_channel(cookie)
    if not success:
        raise RuntimeError(str(msg or '获取频道失败'))
    data = payload.get('data') if isinstance(payload, dict) else {}
    raw_categories = []
    if isinstance(data, dict):
        raw_categories = data.get('categories') or data.get('category_list') or data.get('items') or []
    channels: list[dict[str, Any]] = []
    for item in raw_categories:
        if not isinstance(item, dict):
            continue
        channel_id = _clean_text(item.get('id') or item.get('category') or item.get('name'), 120)
        channel_name = _clean_text(item.get('name') or item.get('title') or item.get('desc') or channel_id, 120)
        if not channel_id:
            continue
        channels.append({'id': channel_id, 'name': channel_name})
    return channels


def _resolve_channel_id(channels: list[dict[str, Any]], query: str) -> tuple[str, str]:
    clean_query = _clean_text(query, 120)
    if not clean_query:
        return 'homefeed_recommend', '推荐'
    lowered = clean_query.lower()
    for item in channels:
        if lowered in {str(item.get('id', '')).lower(), str(item.get('name', '')).lower()}:
            return str(item.get('id')), str(item.get('name') or item.get('id'))
    for item in channels:
        name = str(item.get('name') or '')
        if lowered in name.lower():
            return str(item.get('id')), name
    return clean_query, clean_query


def _enrich_detail(api: Any, cookie: str, note: dict[str, Any]) -> dict[str, Any]:
    source_url = str(note.get('source_url') or '').strip()
    source_kind = str(note.get('source_kind') or 'search')
    source_label = str(note.get('source_label') or '')

    merged = dict(note)
    if 'xsec_token=' in source_url:
        try:
            success, msg, payload = api.get_note_info(source_url, cookie)
            if success:
                data = payload.get('data') if isinstance(payload, dict) else {}
                items = data.get('items') if isinstance(data, dict) else []
                if isinstance(items, list) and items:
                    detail_note = _normalize_note(items[0], source_kind, source_label)
                    detail_note.setdefault('source_meta', {})['detail_source'] = 'spider_note_info'
                    merged = _merge_note(merged, detail_note)
        except Exception:
            pass

    try:
        html_note = _fetch_html_note_fallback(source_url, cookie, source_kind, source_label)
        merged = _merge_note(merged, html_note)
    except Exception as exc:
        source_meta = dict(merged.get('source_meta') or {})
        source_meta.setdefault('detail_fallback_error', str(exc))
        merged['source_meta'] = source_meta
    return merged


def _dedupe_notes(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for note in notes:
        key = str(note.get('source_note_id') or note.get('source_url') or '').strip()
        if not key:
            continue
        existing = seen.get(key)
        if existing is None:
            seen[key] = note
            continue
        merged = _merge_note(existing, note)
        labels = sorted({*existing.get('source_meta', {}).get('labels', []), *note.get('source_meta', {}).get('labels', []), note.get('source_label')})
        merged['source_meta'] = {'labels': [item for item in labels if item]}
        seen[key] = merged
    return list(seen.values())


def _run_harvest(payload: dict[str, Any]) -> dict[str, Any]:
    spider_root = Path(str(payload.get('spider_root') or '')).expanduser().resolve()
    cookie = str(payload.get('cookie') or '').strip()
    if not spider_root.exists():
        raise RuntimeError(f'Spider_XHS 目录不存在: {spider_root}')
    if not cookie:
        raise RuntimeError('缺少小红书 Cookie，无法抓取热点')

    api = _load_api(spider_root)
    channels = _available_channels(api, cookie)
    requested_channels = [item for item in payload.get('channels') or [] if _clean_text(item, 120)]
    requested_keywords = [item for item in payload.get('keywords') or [] if _clean_text(item, 120)]
    channel_limit = max(1, min(int(payload.get('channel_limit') or 6), 20))
    keyword_limit = max(1, min(int(payload.get('keyword_limit') or 6), 20))
    sort_type_choice = max(0, min(int(payload.get('sort_type_choice') or 2), 4))
    note_time = max(0, min(int(payload.get('note_time') or 0), 3))
    force_detail = bool(payload.get('force_detail', True))

    notes: list[dict[str, Any]] = []
    errors: list[str] = []

    for channel_query in requested_channels:
        try:
            channel_id, channel_name = _resolve_channel_id(channels, channel_query)
            success, msg, raw_notes = api.get_homefeed_recommend_by_num(channel_id, channel_limit, cookie)
            if not success:
                raise RuntimeError(str(msg or f'频道 {channel_query} 抓取失败'))
            for item in raw_notes or []:
                normalized = _normalize_note(item if isinstance(item, dict) else {}, 'recommend', channel_name)
                normalized['source_meta'] = {'labels': [channel_name], 'query': channel_query}
                if force_detail:
                    normalized = _enrich_detail(api, cookie, normalized)
                notes.append(normalized)
        except Exception as exc:
            errors.append(f'频道 {channel_query}: {exc}')

    for keyword in requested_keywords:
        try:
            success, msg, raw_notes = api.search_some_note(keyword, keyword_limit, cookie, sort_type_choice=sort_type_choice, note_time=note_time)
            if not success:
                raise RuntimeError(str(msg or f'关键词 {keyword} 抓取失败'))
            for item in raw_notes or []:
                normalized = _normalize_note(item if isinstance(item, dict) else {}, 'search', keyword)
                normalized['source_meta'] = {'labels': [keyword], 'query': keyword}
                if force_detail:
                    normalized = _enrich_detail(api, cookie, normalized)
                notes.append(normalized)
        except Exception as exc:
            errors.append(f'关键词 {keyword}: {exc}')

    deduped = _dedupe_notes(notes)
    return {
        'success': True,
        'notes': deduped,
        'available_channels': channels,
        'errors': errors,
        'summary': {
            'channel_query_count': len(requested_channels),
            'keyword_query_count': len(requested_keywords),
            'raw_note_count': len(notes),
            'deduped_note_count': len(deduped),
        },
    }


def _run_hydrate(payload: dict[str, Any]) -> dict[str, Any]:
    spider_root = Path(str(payload.get('spider_root') or '')).expanduser().resolve()
    cookie = str(payload.get('cookie') or '').strip()
    if not spider_root.exists():
        raise RuntimeError(f'Spider_XHS 目录不存在: {spider_root}')
    if not cookie:
        raise RuntimeError('缺少小红书 Cookie，无法补全热点详情')

    api = _load_api(spider_root)
    raw_notes = [item for item in (payload.get('notes') or []) if isinstance(item, dict)]
    hydrated: list[dict[str, Any]] = []
    errors: list[str] = []
    for raw in raw_notes:
        note = {
            'source_kind': _clean_text(raw.get('source_kind') or 'recommend', 32) or 'recommend',
            'source_label': _clean_text(raw.get('source_label') or '', 120),
            'source_note_id': _clean_text(raw.get('source_note_id') or '', 64),
            'source_url': _clean_text(raw.get('source_url') or '', 1000),
            'title': _clean_text(raw.get('title') or '', 255),
            'body_text': _clean_text(raw.get('body_text') or '', 5000),
            'cover_image_url': _clean_text(raw.get('cover_image_url') or '', 1000),
            'image_urls': [str(item).strip() for item in (raw.get('image_urls') or []) if str(item).strip()],
            'engagement': raw.get('engagement') if isinstance(raw.get('engagement'), dict) else {},
            'source_meta': raw.get('source_meta') if isinstance(raw.get('source_meta'), dict) else {},
        }
        source_url = str(note.get('source_url') or '').strip()
        if not source_url:
            continue
        try:
            hydrated.append(_enrich_detail(api, cookie, note))
        except Exception as exc:
            errors.append(f'{source_url}: {exc}')
            hydrated.append(note)

    return {
        'success': True,
        'notes': hydrated,
        'errors': errors,
        'summary': {
            'requested_count': len(raw_notes),
            'hydrated_count': len(hydrated),
        },
    }


def main() -> None:
    raw = sys.stdin.read().strip() or '{}'
    payload = json.loads(raw)
    action = str(payload.get('action') or 'harvest').strip()
    if action == 'harvest':
        result = _run_harvest(payload)
    elif action == 'hydrate':
        result = _run_hydrate(payload)
    else:
        raise RuntimeError(f'不支持的 Spider_XHS worker 动作: {action}')
    sys.stdout.write(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        sys.stdout.write(json.dumps({'success': False, 'message': str(exc)}, ensure_ascii=False))
        raise
