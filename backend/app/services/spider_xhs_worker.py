from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import requests

INITIAL_STATE_MARKER = 'window.__INITIAL_STATE__='
DEFAULT_HTML_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8',
}
DEFAULT_API_BASE_URL = 'https://edith.xiaohongshu.com'
REDNOTE_API_HOST_SUFFIX = 'rednote.com'
REDNOTE_CURL_FALLBACK_ERROR_MARKERS = (
    'curl: (35)',
    'curl(35)',
    'curl error 35',
    'tls connect',
    'ssl connect',
    'invalid library',
    'connection reset',
    'connection was reset',
    'connection aborted',
)
CURL_CFFI_IMPERSONATES = tuple(
    item.strip()
    for item in os.environ.get('XHS_CURL_CFFI_IMPERSONATES', 'chrome131,chrome124').split(',')
    if item.strip()
) or ('chrome131',)
CURL_CFFI_RETRY_ROUNDS = max(1, int(os.environ.get('XHS_CURL_CFFI_RETRY_ROUNDS', '4') or '4'))
REDNOTE_REQUEST_TIMEOUT_SECONDS = max(3.0, float(os.environ.get('XHS_REQUEST_TIMEOUT_SECONDS', '6') or '6'))
DETAIL_ENRICH_WORKERS = max(1, int(os.environ.get('XHS_DETAIL_ENRICH_WORKERS', '3') or '3'))
DETAIL_ENRICH_LIMIT = max(0, int(os.environ.get('XHS_DETAIL_ENRICH_LIMIT', '3') or '3'))
AUTHOR_PROFILE_WORKERS = max(1, min(int(os.environ.get('XHS_AUTHOR_PROFILE_WORKERS', '3') or '3'), 6))
HTML_FALLBACK_TIMEOUT_SECONDS = max(3.0, float(os.environ.get('XHS_HTML_FALLBACK_TIMEOUT_SECONDS', '8') or '8'))
SEARCH_PAGE_SIZE = 20
SEARCH_PAGE_RETRY_ROUNDS = max(1, int(os.environ.get('XHS_SEARCH_PAGE_RETRY_ROUNDS', '1') or '1'))
SEARCH_PAGE_RETRY_DELAY_SECONDS = max(0.0, float(os.environ.get('XHS_SEARCH_PAGE_RETRY_DELAY_SECONDS', '0.2') or '0.2'))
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
    text = str(value or '').replace('\r\n', '\n').replace('\r', '\n').strip()
    if not text:
        return ''
    lines = [' '.join(line.split()) for line in text.split('\n')]
    return '\n'.join(line for line in lines if line)[:limit]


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


def _normalize_api_base_url(value: Any) -> str:
    url = str(value or '').strip().rstrip('/')
    if not url:
        return DEFAULT_API_BASE_URL
    parsed = urlparse(url)
    if parsed.scheme not in {'http', 'https'} or not parsed.netloc:
        return DEFAULT_API_BASE_URL
    return url


def _build_proxies(proxy_url: Any) -> dict[str, str] | None:
    url = str(proxy_url or '').strip()
    if not url:
        return None
    parsed = urlparse(url)
    if parsed.scheme not in {'http', 'https', 'socks4', 'socks5', 'socks5h'} or not parsed.netloc:
        return None
    return {'http': url, 'https': url}


def _is_rednote_url(url: str) -> bool:
    try:
        host = str(urlparse(str(url or '')).hostname or '').lower()
    except Exception:
        return False
    return host == REDNOTE_API_HOST_SUFFIX or host.endswith(f'.{REDNOTE_API_HOST_SUFFIX}')


def _rednote_headers(url: str, headers: dict[str, Any] | None) -> dict[str, Any]:
    patched = dict(headers or {})
    try:
        host = str(urlparse(str(url or '')).netloc or '').lower()
    except Exception:
        host = ''
    if host:
        patched['authority'] = host
    patched['origin'] = 'https://www.rednote.com'
    patched['referer'] = 'https://www.rednote.com/explore'
    patched['sec-fetch-site'] = 'same-site'
    return patched


def _is_rednote_curl_fallback_error(exc: Exception) -> bool:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        text = f'{type(current).__name__}: {current}'.lower()
        if any(marker in text for marker in REDNOTE_CURL_FALLBACK_ERROR_MARKERS):
            return True
        current = current.__cause__ or current.__context__
    return False


def _install_rednote_request_adapter(api_base_url: str) -> str:
    if not _is_rednote_url(api_base_url):
        return ''
    try:
        from curl_cffi import requests as chrome_requests  # type: ignore
    except Exception:
        return ''

    class RednoteRequests:
        @staticmethod
        def get(url: str, **kwargs: Any):
            return request_with_fingerprint('get', url, **kwargs)

        @staticmethod
        def post(url: str, **kwargs: Any):
            return request_with_fingerprint('post', url, **kwargs)

    def request_with_fingerprint(method: str, url: str, **kwargs: Any):
        if not _is_rednote_url(url):
            return getattr(requests, method)(url, **kwargs)
        last_error: Exception | None = None
        for round_index in range(CURL_CFFI_RETRY_ROUNDS):
            for impersonate in CURL_CFFI_IMPERSONATES:
                try:
                    request_kwargs = dict(kwargs)
                    request_kwargs['headers'] = _rednote_headers(url, request_kwargs.get('headers'))
                    request_kwargs.setdefault('timeout', REDNOTE_REQUEST_TIMEOUT_SECONDS)
                    request_kwargs.setdefault('impersonate', impersonate)
                    return getattr(chrome_requests, method)(url, **request_kwargs)
                except Exception as exc:
                    last_error = exc
            if round_index < CURL_CFFI_RETRY_ROUNDS - 1:
                time.sleep(0.4)
        if last_error is not None:
            if _is_rednote_curl_fallback_error(last_error):
                fallback_kwargs = dict(kwargs)
                fallback_kwargs['headers'] = _rednote_headers(url, fallback_kwargs.get('headers'))
                fallback_kwargs.setdefault('timeout', REDNOTE_REQUEST_TIMEOUT_SECONDS)
                return getattr(requests, method)(url, **fallback_kwargs)
            raise last_error
        raise RuntimeError('Rednote 请求适配器执行失败')

    try:
        import apis.xhs_pc_apis as xhs_module  # type: ignore

        xhs_module.requests = RednoteRequests()
    except Exception:
        return ''
    return 'curl_cffi_chrome'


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


def _is_note_result_item(item: Any) -> bool:
    if not isinstance(item, dict):
        return False
    model_type = _clean_text(item.get('model_type') or item.get('modelType'), 40)
    if model_type == 'hot_query' or isinstance(item.get('hot_query'), dict):
        return False
    note_card = _extract_note_card(item)
    note_id = _extract_note_id(item, note_card)
    has_note_shape = bool(note_card.get('note_id') or note_card.get('noteId') or note_card.get('display_title') or note_card.get('title'))
    return bool(note_id and has_note_shape)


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


def _extract_comment_preview(raw_comments: Any, limit: int = 3) -> list[dict[str, Any]]:
    previews: list[dict[str, Any]] = []
    if not isinstance(raw_comments, list):
        return previews
    for comment in raw_comments:
        if not isinstance(comment, dict):
            continue
        user_info = comment.get('user_info') if isinstance(comment.get('user_info'), dict) else {}
        content = _clean_text(comment.get('content') or comment.get('text') or '', 300)
        if not content:
            continue
        previews.append({
            'id': _clean_text(comment.get('id') or '', 64),
            'user_name': _clean_text(user_info.get('nickname') or user_info.get('user_nickname') or '', 80),
            'user_avatar_url': _normalize_asset_url(user_info.get('image') or user_info.get('avatar') or ''),
            'content': content,
            'like_count': _to_int(comment.get('like_count') or comment.get('liked_count')),
            'time': _clean_text(comment.get('create_time') or comment.get('time') or '', 80),
            'sub_comment_count': _to_int(comment.get('sub_comment_count') or len(comment.get('sub_comments') or [])),
        })
        if len(previews) >= limit:
            break
    return previews


def _fetch_comment_preview(api: Any, note_url: str, cookie: str, proxies: dict[str, str] | None = None, limit: int = 3) -> tuple[list[dict[str, Any]], str]:
    try:
        parsed = urlparse(note_url)
        note_id = parsed.path.rstrip('/').split('/')[-1]
        query = parse_qs(parsed.query)
        xsec_token = (query.get('xsec_token') or [''])[0]
        if not note_id or not xsec_token:
            return [], '缺少 note_id / xsec_token'
        success, msg, payload = api.get_note_out_comment(note_id, '', xsec_token, cookie, proxies)
        if not success:
            return [], str(msg or '热评抓取失败')
        data = payload.get('data') if isinstance(payload, dict) else {}
        comments = data.get('comments') if isinstance(data, dict) else []
        return _extract_comment_preview(comments, limit=limit), ''
    except Exception as exc:
        return [], str(exc)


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
    source_meta = {
        'author_avatar_url': _normalize_asset_url(
            user.get('avatar')
            or user.get('image')
            or user.get('user_avatar')
            or item.get('author_avatar_url')
            or ''
        ),
        'author_red_id': _clean_text(user.get('red_id') or user.get('redId') or item.get('author_red_id'), 64),
        'note_type': _clean_text(note_card.get('type') or item.get('type') or item.get('model_type'), 40),
        'image_count': len(image_urls),
    }
    return {
        'source_kind': source_kind,
        'source_label': source_label,
        'source_note_id': note_id,
        'xsec_token': xsec_token,
        'source_url': _build_source_url(note_id, xsec_token, source_kind),
        'author_name': _clean_text(user.get('nickname') or item.get('user_name'), 255),
        'author_id': _clean_text(user.get('user_id') or user.get('userid') or item.get('user_id'), 100),
        'author_red_id': _clean_text(user.get('red_id') or user.get('redId') or item.get('author_red_id'), 64),
        'title': title,
        'body_text': body_text,
        'cover_image_url': image_urls[0] if image_urls else '',
        'image_urls': image_urls,
        'engagement': {
            'liked_count': _to_int(interact.get('liked_count') or item.get('liked_count')),
            'collected_count': _to_int(interact.get('collected_count') or item.get('collected_count')),
            'comment_count': _to_int(interact.get('comment_count') or item.get('comment_count')),
            'share_count': _to_int(interact.get('shared_count') or interact.get('share_count') or item.get('share_count')),
        },
        'tags': _extract_tags(note_card, item),
        'published_at': published_at,
        'source_meta': source_meta,
        'raw_payload': item,
    }


def _merge_note(base_note: dict[str, Any], detail_note: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base_note)
    for key in ['author_name', 'author_id', 'author_red_id', 'title', 'body_text', 'cover_image_url', 'source_note_id', 'published_at']:
        if detail_note.get(key):
            merged[key] = detail_note[key]
    detail_url = str(detail_note.get('source_url') or '').strip()
    base_url = str(base_note.get('source_url') or '').strip()
    if detail_url and (not base_url or ('xsec_token=' in detail_url and 'xsec_token=' not in base_url)):
        merged['source_url'] = detail_url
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
        'author_red_id': _clean_text(user.get('redId') or user.get('red_id'), 64),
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
            'author_red_id': _clean_text(user.get('redId') or user.get('red_id'), 64),
            'note_type': _clean_text(note_state.get('type') or note_state.get('noteType'), 40),
            'image_count': len(images),
        },
        'raw_payload': {'note_state': note_state},
    }


def _fetch_html_note_fallback(note_url: str, cookie: str, source_kind: str, source_label: str, proxies: dict[str, str] | None = None) -> dict[str, Any]:
    response = requests.get(
        note_url,
        headers={**DEFAULT_HTML_HEADERS, 'Cookie': cookie},
        proxies=proxies,
        timeout=HTML_FALLBACK_TIMEOUT_SECONDS,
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


def _load_api(spider_root: Path, api_base_url: str = DEFAULT_API_BASE_URL):
    with _spider_runtime(spider_root):
        from apis.xhs_pc_apis import XHS_Apis  # type: ignore

        api = XHS_Apis()
        api.base_url = _normalize_api_base_url(api_base_url)
        api.request_adapter = _install_rednote_request_adapter(api.base_url)
        return api


def _available_channels(api: Any, cookie: str, proxies: dict[str, str] | None = None) -> list[dict[str, Any]]:
    success, msg, payload = api.get_homefeed_all_channel(cookie, proxies)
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


def _search_some_note_resilient(
    api: Any,
    query: str,
    require_num: int,
    cookie: str,
    *,
    sort_type_choice: int = 0,
    note_time: int = 0,
    proxies: dict[str, str] | None = None,
) -> tuple[bool, str, list[dict[str, Any]]]:
    page = 1
    notes: list[dict[str, Any]] = []
    max_pages = max(1, min((require_num + SEARCH_PAGE_SIZE - 1) // SEARCH_PAGE_SIZE, 10))

    while page <= max_pages and len(notes) < require_num:
        last_msg = ''
        res_json: dict[str, Any] | None = None
        success = False
        for attempt in range(1, SEARCH_PAGE_RETRY_ROUNDS + 1):
            success, msg, payload = api.search_note(
                query,
                cookie,
                page,
                sort_type_choice=sort_type_choice,
                note_time=note_time,
                proxies=proxies,
            )
            if success:
                res_json = payload if isinstance(payload, dict) else {}
                break
            last_msg = str(msg or f'第 {page} 页搜索失败').strip()
            if attempt < SEARCH_PAGE_RETRY_ROUNDS:
                time.sleep(SEARCH_PAGE_RETRY_DELAY_SECONDS * attempt)

        if not success:
            warning = f'第 {page} 页失败：{last_msg or "搜索接口无响应"}'
            return bool(notes), warning, notes[:require_num]

        data = res_json.get('data') if isinstance(res_json, dict) else {}
        if not isinstance(data, dict) or 'items' not in data:
            break
        page_notes = [item for item in (data.get('items') or []) if _is_note_result_item(item)]
        notes.extend(page_notes)
        if len(notes) >= require_num or not data.get('has_more'):
            break
        page += 1

    return True, '', notes[:require_num]


def _keyword_fallback_queries(query: str) -> list[str]:
    clean_query = _clean_text(query, 120)
    if not clean_query:
        return []
    compact_query = ''.join(clean_query.split())
    candidates: list[str] = []

    def add(value: str) -> None:
        text = _clean_text(value, 120)
        compact = ''.join(text.split())
        if text and compact and compact != compact_query and text not in candidates:
            candidates.append(text)

    base = clean_query.replace('小红书', '').strip()
    add(base)
    replacements = [
        ('旅游纯玩团', '旅游'),
        ('旅行纯玩团', '旅行'),
        ('纯玩小团', '小团'),
        ('纯玩团', '小团'),
        ('纯玩团', '旅游团'),
        ('纯玩团', ''),
        ('纯玩', ''),
        ('跟团游', '小团'),
        ('跟团', '小团'),
    ]
    for old, new in replacements:
        if old in base:
            add(base.replace(old, new).strip())
    if '旅游' in base:
        add(base.replace('旅游', '旅行').strip())
        add(base.replace('旅游', '').strip())
    if '旅行' in base:
        add(base.replace('旅行', '旅游').strip())
    return candidates[:5]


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


def _enrich_detail(api: Any, cookie: str, note: dict[str, Any], proxies: dict[str, str] | None = None) -> dict[str, Any]:
    source_url = str(note.get('source_url') or '').strip()
    source_kind = str(note.get('source_kind') or 'search')
    source_label = str(note.get('source_label') or '')

    merged = dict(note)
    if 'xsec_token=' in source_url:
        detail_url = source_url
        if getattr(api, 'request_adapter', '') == 'curl_cffi_chrome' and 'xsec_source=pc_search' in detail_url:
            detail_url = detail_url.replace('xsec_source=pc_search', 'xsec_source=pc_feed')
        try:
            success, msg, payload = api.get_note_info(detail_url, cookie, proxies)
            if success:
                data = payload.get('data') if isinstance(payload, dict) else {}
                items = data.get('items') if isinstance(data, dict) else []
                if isinstance(items, list) and items:
                    detail_note = _normalize_note(items[0], source_kind, source_label)
                    detail_note.setdefault('source_meta', {})['detail_source'] = 'spider_note_info'
                    merged = _merge_note(merged, detail_note)
        except Exception:
            pass
        engagement = merged.get('engagement') if isinstance(merged.get('engagement'), dict) else {}
        if _to_int(engagement.get('comment_count')) > 0:
            comment_preview, comment_error = _fetch_comment_preview(api, detail_url, cookie, proxies, limit=3)
            if comment_preview:
                source_meta = dict(merged.get('source_meta') or {})
                source_meta['comment_preview'] = comment_preview
                merged['source_meta'] = source_meta
            elif comment_error:
                source_meta = dict(merged.get('source_meta') or {})
                source_meta.setdefault('comment_preview_error', comment_error)
                merged['source_meta'] = source_meta

    if not str(merged.get('body_text') or '').strip() or not merged.get('image_urls'):
        try:
            html_note = _fetch_html_note_fallback(source_url, cookie, source_kind, source_label, proxies)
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


def _note_priority(note: dict[str, Any]) -> tuple[int, int, int, int]:
    engagement = note.get('engagement') if isinstance(note.get('engagement'), dict) else {}
    comments = _to_int(engagement.get('comment_count') or engagement.get('commentCount'))
    liked = _to_int(engagement.get('liked_count') or engagement.get('likedCount'))
    collected = _to_int(engagement.get('collected_count') or engagement.get('collectedCount'))
    images = len(note.get('image_urls') or [])
    return comments, liked + collected, images, len(str(note.get('body_text') or ''))


def _enrich_details_concurrently(
    api: Any,
    cookie: str,
    notes: list[dict[str, Any]],
    proxies: dict[str, str] | None = None,
    *,
    max_detail: int | None = None,
) -> list[dict[str, Any]]:
    if not notes:
        return []
    limit = DETAIL_ENRICH_LIMIT if max_detail is None else max(0, int(max_detail))
    if limit <= 0:
        return notes
    target_indexes = {
        index
        for index, _ in sorted(
            enumerate(notes),
            key=lambda pair: _note_priority(pair[1]),
            reverse=True,
        )[: min(limit, len(notes))]
    }
    if not target_indexes:
        return notes
    target_items = [(index, notes[index]) for index in sorted(target_indexes)]
    if len(target_items) <= 1:
        enriched = list(notes)
        index, item = target_items[0]
        enriched[index] = _enrich_detail(api, cookie, item, proxies)
        return enriched
    workers = max(1, min(DETAIL_ENRICH_WORKERS, len(target_items)))
    enriched = list(notes)
    with ThreadPoolExecutor(max_workers=workers) as executor:
        futures = [(index, note, executor.submit(_enrich_detail, api, cookie, note, proxies)) for index, note in target_items]
        for index, note, future in futures:
            try:
                enriched[index] = future.result()
            except Exception as exc:
                fallback = dict(note)
                source_meta = dict(fallback.get('source_meta') or {})
                source_meta.setdefault('detail_error', str(exc))
                fallback['source_meta'] = source_meta
                enriched[index] = fallback
    return enriched


def _run_harvest(payload: dict[str, Any]) -> dict[str, Any]:
    spider_root = Path(str(payload.get('spider_root') or '')).expanduser().resolve()
    cookie = str(payload.get('cookie') or '').strip()
    if not spider_root.exists():
        raise RuntimeError(f'Spider_XHS 目录不存在: {spider_root}')
    if not cookie:
        raise RuntimeError('缺少小红书 Cookie，无法抓取热点')

    api_base_url = _normalize_api_base_url(payload.get('api_base_url'))
    proxies = _build_proxies(payload.get('proxy_url'))
    api = _load_api(spider_root, api_base_url)
    requested_channels = [item for item in payload.get('channels') or [] if _clean_text(item, 120)]
    requested_keywords = [item for item in payload.get('keywords') or [] if _clean_text(item, 120)]
    channels: list[dict[str, Any]] = []
    channel_limit = max(1, min(int(payload.get('channel_limit') or 60), 100))
    keyword_limit = max(1, min(int(payload.get('keyword_limit') or 60), 100))
    sort_type_choice = max(0, min(int(payload.get('sort_type_choice') or 2), 4))
    note_time = max(0, min(int(payload.get('note_time') or 0), 3))
    force_detail = bool(payload.get('force_detail', True))
    max_detail = max(0, min(int(payload.get('detail_limit') or DETAIL_ENRICH_LIMIT), max(channel_limit, keyword_limit, 1)))

    notes: list[dict[str, Any]] = []
    errors: list[str] = []

    if requested_channels:
        try:
            channels = _available_channels(api, cookie, proxies)
        except Exception as exc:
            errors.append(f'频道列表: {exc}')

    if channels:
        for channel_query in requested_channels:
            try:
                channel_id, channel_name = _resolve_channel_id(channels, channel_query)
                success, msg, raw_notes = api.get_homefeed_recommend_by_num(channel_id, channel_limit, cookie, proxies)
                if not success:
                    raise RuntimeError(str(msg or f'频道 {channel_query} 抓取失败'))
                channel_notes: list[dict[str, Any]] = []
                for item in raw_notes or []:
                    normalized = _normalize_note(item if isinstance(item, dict) else {}, 'recommend', channel_name)
                    normalized['source_meta'] = {
                        **(normalized.get('source_meta') or {}),
                        'labels': [channel_name],
                        'query': channel_query,
                    }
                    channel_notes.append(normalized)
                notes.extend(_enrich_details_concurrently(api, cookie, channel_notes, proxies, max_detail=max_detail) if force_detail else channel_notes)
            except Exception as exc:
                errors.append(f'频道 {channel_query}: {exc}')

    for keyword in requested_keywords:
        try:
            raw_notes: list[dict[str, Any]] = []
            used_query = keyword
            attempt_errors: list[str] = []
            for search_query in [keyword, *_keyword_fallback_queries(keyword)]:
                success, msg, candidate_notes = _search_some_note_resilient(
                    api,
                    search_query,
                    keyword_limit,
                    cookie,
                    sort_type_choice=sort_type_choice,
                    note_time=note_time,
                    proxies=proxies,
                )
                if success and candidate_notes:
                    raw_notes = candidate_notes
                    used_query = search_query
                    if msg:
                        errors.append(f'关键词 {keyword}: {msg}')
                    break
                attempt_errors.append(f'{search_query}: {msg or "未返回笔记"}')
            if not raw_notes:
                raise RuntimeError('；'.join(attempt_errors[:3]) or f'关键词 {keyword} 抓取失败')
            keyword_notes: list[dict[str, Any]] = []
            for item in raw_notes or []:
                normalized = _normalize_note(item if isinstance(item, dict) else {}, 'search', keyword)
                labels = [keyword]
                if used_query != keyword:
                    labels.append(used_query)
                normalized['source_meta'] = {
                    **(normalized.get('source_meta') or {}),
                    'labels': labels,
                    'query': keyword,
                    'fallback_query': used_query if used_query != keyword else '',
                }
                keyword_notes.append(normalized)
            notes.extend(_enrich_details_concurrently(api, cookie, keyword_notes, proxies, max_detail=max_detail) if force_detail else keyword_notes)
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
            'api_base_url': api.base_url,
            'proxy_configured': bool(proxies),
            'request_adapter': getattr(api, 'request_adapter', '') or 'requests',
            'detail_enrich_limit': max_detail if force_detail else 0,
        },
    }


def _run_hydrate(payload: dict[str, Any]) -> dict[str, Any]:
    spider_root = Path(str(payload.get('spider_root') or '')).expanduser().resolve()
    cookie = str(payload.get('cookie') or '').strip()
    if not spider_root.exists():
        raise RuntimeError(f'Spider_XHS 目录不存在: {spider_root}')
    if not cookie:
        raise RuntimeError('缺少小红书 Cookie，无法补全热点详情')

    api_base_url = _normalize_api_base_url(payload.get('api_base_url'))
    proxies = _build_proxies(payload.get('proxy_url'))
    api = _load_api(spider_root, api_base_url)
    raw_notes = [item for item in (payload.get('notes') or []) if isinstance(item, dict)]
    prepared_notes: list[dict[str, Any]] = []
    errors: list[str] = []
    for raw in raw_notes:
        note = {
            'source_kind': _clean_text(raw.get('source_kind') or 'recommend', 32) or 'recommend',
            'source_label': _clean_text(raw.get('source_label') or '', 120),
            'source_note_id': _clean_text(raw.get('source_note_id') or '', 64),
            'source_url': _clean_text(raw.get('source_url') or '', 1000),
            'author_name': _clean_text(raw.get('author_name') or '', 255),
            'author_id': _clean_text(raw.get('author_id') or '', 128),
            'author_red_id': _clean_text(raw.get('author_red_id') or raw.get('red_id') or '', 64),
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
        prepared_notes.append(note)

    hydrated: list[dict[str, Any]] = []
    if len(prepared_notes) <= 1:
        for note in prepared_notes:
            source_url = str(note.get('source_url') or '').strip()
            try:
                hydrated.append(_enrich_detail(api, cookie, note, proxies))
            except Exception as exc:
                errors.append(f'{source_url}: {exc}')
                hydrated.append(note)
    else:
        workers = max(1, min(DETAIL_ENRICH_WORKERS, len(prepared_notes)))
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(_enrich_detail, api, cookie, item, proxies) for item in prepared_notes]
            for note, future in zip(prepared_notes, futures):
                source_url = str(note.get('source_url') or '').strip()
                try:
                    hydrated.append(future.result())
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
            'api_base_url': api.base_url,
            'proxy_configured': bool(proxies),
            'request_adapter': getattr(api, 'request_adapter', '') or 'requests',
        },
    }


def _normalize_user_profile(requested: dict[str, Any], payload: Any) -> dict[str, Any]:
    response = payload if isinstance(payload, dict) else {}
    data = response.get('data') if isinstance(response.get('data'), dict) else {}
    basic_info = data.get('basic_info') if isinstance(data.get('basic_info'), dict) else {}
    if not basic_info and isinstance(data.get('basicInfo'), dict):
        basic_info = data.get('basicInfo') or {}
    user_id = _clean_text(requested.get('user_id') or requested.get('author_id'), 128)
    nickname = _clean_text(
        basic_info.get('nickname') or requested.get('nickname') or requested.get('author_name'),
        64,
    )
    red_id = _clean_text(
        basic_info.get('red_id') or basic_info.get('redId') or requested.get('red_id') or requested.get('author_red_id'),
        64,
    )
    avatar_url = _normalize_asset_url(
        basic_info.get('imageb')
        or basic_info.get('images')
        or basic_info.get('image')
        or requested.get('avatar_url')
        or requested.get('author_avatar_url')
    )
    source_note_ids = requested.get('source_note_ids') or []
    if not isinstance(source_note_ids, list):
        source_note_ids = []
    return {
        'user_id': user_id,
        'nickname': nickname,
        'red_id': red_id,
        'avatar_url': avatar_url,
        'source_note_ids': [
            _clean_text(item, 128) for item in source_note_ids if _clean_text(item, 128)
        ],
        'source_note_count': max(
            _to_int(requested.get('source_note_count')),
            len(source_note_ids),
        ),
    }


def _run_resolve_bloggers(payload: dict[str, Any]) -> dict[str, Any]:
    spider_root = Path(str(payload.get('spider_root') or '')).expanduser().resolve()
    cookie = str(payload.get('cookie') or '').strip()
    if not spider_root.exists():
        raise RuntimeError(f'Spider_XHS 目录不存在: {spider_root}')
    if not cookie:
        raise RuntimeError('缺少小红书 Cookie，无法补全博主资料')

    api_base_url = _normalize_api_base_url(payload.get('api_base_url'))
    proxies = _build_proxies(payload.get('proxy_url'))
    api = _load_api(spider_root, api_base_url)
    unique: list[dict[str, Any]] = []
    seen_user_ids: set[str] = set()
    for raw in payload.get('bloggers') or []:
        if not isinstance(raw, dict):
            continue
        user_id = _clean_text(raw.get('user_id') or raw.get('author_id'), 128)
        key = user_id.casefold()
        if not user_id or key in seen_user_ids:
            continue
        seen_user_ids.add(key)
        unique.append(dict(raw))

    def resolve_one(requested: dict[str, Any]) -> dict[str, Any]:
        user_id = _clean_text(requested.get('user_id') or requested.get('author_id'), 128)
        base = _normalize_user_profile(requested, {})
        try:
            success, message, response = api.get_user_info(user_id, cookie, proxies)
            if not success:
                return {
                    **base,
                    'resolve_status': 'failed',
                    'resolve_error': _clean_text(message or '博主资料接口返回失败', 300),
                }
            return {
                **_normalize_user_profile(requested, response),
                'resolve_status': 'resolved',
                'resolve_error': '',
            }
        except Exception as exc:
            return {
                **base,
                'resolve_status': 'failed',
                'resolve_error': _clean_text(exc, 300),
            }

    profiles: list[dict[str, Any]] = []
    workers = max(1, min(AUTHOR_PROFILE_WORKERS, len(unique) or 1))
    if len(unique) <= 1:
        profiles = [resolve_one(item) for item in unique]
    else:
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = [executor.submit(resolve_one, item) for item in unique]
            profiles = [future.result() for future in futures]
    return {
        'success': True,
        'profiles': profiles,
        'summary': {
            'requested_count': len(payload.get('bloggers') or []),
            'unique_user_count': len(unique),
            'resolved_count': sum(1 for item in profiles if item.get('resolve_status') == 'resolved'),
            'failed_count': sum(1 for item in profiles if item.get('resolve_status') == 'failed'),
            'api_base_url': api.base_url,
            'proxy_configured': bool(proxies),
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
    elif action == 'resolve_bloggers':
        result = _run_resolve_bloggers(payload)
    else:
        raise RuntimeError(f'不支持的 Spider_XHS worker 动作: {action}')
    sys.stdout.write(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        sys.stdout.write(json.dumps({'success': False, 'message': str(exc)}, ensure_ascii=False))
        raise
