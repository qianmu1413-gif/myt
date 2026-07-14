from __future__ import annotations

import re
import shutil
import subprocess
import sys
import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional
from urllib.parse import quote, unquote, urlparse

from app.services.xhs_hotspot_runtime_config import XHSHotspotRuntimeConfig

PROJECT_ROOT = Path(__file__).resolve().parents[3]

try:
    from playwright.async_api import async_playwright
except ModuleNotFoundError:  # Optional browser-search dependency.
    async_playwright = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from playwright.async_api import BrowserContext, Page
else:
    BrowserContext = Any
    Page = Any


class XHSBrowserSearchServiceError(RuntimeError):
    pass


@dataclass(frozen=True)
class XHSBrowserSearchRuntime:
    profile_dir: Path
    executable_path: str
    base_url: str
    headless: bool
    proxy_url: str
    nav_timeout_ms: int
    result_limit: int
    detail_limit: int
    scroll_rounds: int
    slow_mo_ms: int


COOKIE_SEED_DOMAINS = (
    '.rednote.com',
    '.xiaohongshu.com',
)
COOKIE_SEED_URLS = (
    'https://www.rednote.com',
)


def _clean_text(value: Any, limit: int = 5000) -> str:
    text = str(value or '').replace('\r\n', '\n').replace('\r', '\n').strip()
    if not text:
        return ''
    lines = [' '.join(line.split()) for line in text.split('\n')]
    return '\n'.join(line for line in lines if line)[:limit]


def _normalize_asset_url(value: Any) -> str:
    url = str(value or '').strip()
    if not url:
        return ''
    if url.startswith('//'):
        return f'https:{url}'
    if url.startswith('http://'):
        return re.sub(r'^http://', 'https://', url, flags=re.IGNORECASE)
    return url


def _to_int(value: Any) -> int:
    if value in (None, ''):
        return 0
    try:
        return int(float(str(value).strip()))
    except Exception:
        return 0


def _parse_count_text(value: Any) -> int:
    text = _clean_text(value, 40).lower().replace(',', '').replace('赞', '').replace('点赞', '')
    if not text:
        return 0
    text = text.rstrip('+')
    if text.isdigit():
        return int(text)
    matched = re.match(r'^(\d+(?:\.\d+)?)(w|k|万|千)?$', text)
    if not matched:
        return _to_int(text)
    amount = float(matched.group(1))
    unit = matched.group(2) or ''
    if unit in {'w', '万'}:
        amount *= 10000
    elif unit in {'k', '千'}:
        amount *= 1000
    return int(amount)


def _parse_datetime(value: Any) -> str | None:
    if value in (None, ''):
        return None
    raw = str(value).strip()
    if not raw:
        return None
    if raw.isdigit():
        timestamp = float(raw)
        if timestamp > 10**12:
            timestamp = timestamp / 1000.0
        try:
            from datetime import datetime, timezone

            return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat()
        except Exception:
            return None
    try:
        from datetime import datetime, timezone

        parsed = datetime.fromisoformat(raw.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc).isoformat()
    except Exception:
        return None


def _parse_cookie_string(value: Any) -> list[tuple[str, str]]:
    ranked: dict[str, str] = {}
    for part in str(value or '').split(';'):
        item = str(part or '').strip()
        if not item or '=' not in item:
            continue
        name, cookie_value = item.split('=', 1)
        clean_name = _clean_text(name, 128)
        if not clean_name:
            continue
        ranked[clean_name] = cookie_value.strip()
    return [(name, cookie_value) for name, cookie_value in ranked.items() if cookie_value]


def _build_seed_cookies(value: Any) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for name, cookie_value in _parse_cookie_string(value):
        for domain in COOKIE_SEED_DOMAINS:
            entries.append(
                {
                    'name': name,
                    'value': cookie_value,
                    'domain': domain,
                    'path': '/',
                    'secure': True,
                }
            )
    return entries


def _pick_best_image(image: Any) -> dict[str, Any] | None:
    if not isinstance(image, dict):
        url = _normalize_asset_url(image)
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
    tags: list[str] = []
    for raw in [
        note_card.get('tag_list'),
        note_card.get('tagList'),
        note_card.get('topics'),
        item.get('tag_list'),
        item.get('tagList'),
        item.get('topics'),
    ]:
        if not isinstance(raw, list):
            continue
        for entry in raw:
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
    raw_list = note_card.get('image_list') or note_card.get('imageList') or item.get('image_list') or item.get('imageList') or item.get('images') or []
    if isinstance(raw_list, list):
        for raw in raw_list:
            image = _pick_best_image(raw)
            if image and image.get('url'):
                normalized = _normalize_asset_url(image['url'])
                if normalized and normalized not in picks:
                    picks.append(normalized)
    for raw in [
        note_card.get('cover'),
        note_card.get('cover_info'),
        note_card.get('coverInfo'),
        item.get('cover'),
        item.get('cover_info'),
        item.get('coverInfo'),
        note_card.get('image'),
    ]:
        image = _pick_best_image(raw)
        if image and image.get('url'):
            normalized = _normalize_asset_url(image['url'])
            if normalized and normalized not in picks:
                picks.insert(0, normalized)
    return picks[:12]


def _extract_xsec_token(item: dict[str, Any], note_card: dict[str, Any]) -> str:
    for value in [
        item.get('xsec_token'),
        item.get('xsecToken'),
        note_card.get('xsec_token'),
        note_card.get('xsecToken'),
        (item.get('note') or {}).get('xsec_token') if isinstance(item.get('note'), dict) else None,
        (item.get('note') or {}).get('xsecToken') if isinstance(item.get('note'), dict) else None,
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
        note_card.get('id'),
        (item.get('note') or {}).get('noteId') if isinstance(item.get('note'), dict) else None,
        (item.get('note') or {}).get('id') if isinstance(item.get('note'), dict) else None,
    ]:
        text = _clean_text(value, 64)
        if text:
            return text
    return ''


def _extract_note_id_from_url(note_url: str) -> str:
    path = str(note_url or '').split('?', 1)[0]
    if not path:
        return ''
    parts = [item for item in path.rstrip('/').split('/') if item]
    return parts[-1] if parts else ''


def _build_source_url(note_id: str, xsec_token: str) -> str:
    if not note_id:
        return ''
    if xsec_token:
        return f'https://www.rednote.com/explore/{note_id}?xsec_token={xsec_token}&xsec_source=pc_search'
    return f'https://www.rednote.com/explore/{note_id}'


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
    engagement.update({k: v for k, v in (detail_note.get('engagement') or {}).items() if v not in (None, '')})
    merged['engagement'] = engagement
    source_meta = dict(base_note.get('source_meta') or {})
    detail_meta = dict(detail_note.get('source_meta') or {})
    labels: list[str] = []
    for item in [*(source_meta.get('labels') or []), *(detail_meta.get('labels') or []), detail_note.get('source_label')]:
        text = _clean_text(item, 120)
        if text and text not in labels:
            labels.append(text)
    merged['source_meta'] = {**source_meta, **detail_meta, 'labels': labels}
    if detail_note.get('raw_payload'):
        merged['raw_payload'] = detail_note['raw_payload']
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
        seen[key] = _merge_note(existing, note)
    return list(seen.values())


def _looks_like_note_candidate(item: dict[str, Any]) -> bool:
    note_card = _extract_note_card(item)
    note_id = _extract_note_id(item, note_card)
    title = _clean_text(
        note_card.get('title')
        or note_card.get('display_title')
        or note_card.get('displayTitle')
        or item.get('display_title')
        or item.get('displayTitle')
        or item.get('title')
        or '',
        255,
    )
    has_user = isinstance(note_card.get('user'), dict) or isinstance(item.get('user'), dict)
    has_interact = isinstance(note_card.get('interact_info'), dict) or isinstance(note_card.get('interactInfo'), dict)
    return bool(note_id and (title or has_user or has_interact))


def _walk_note_candidates(value: Any) -> list[dict[str, Any]]:
    stack: list[Any] = [value]
    visited: set[int] = set()
    candidates: list[dict[str, Any]] = []
    while stack:
        current = stack.pop()
        identity = id(current)
        if identity in visited:
            continue
        visited.add(identity)
        if isinstance(current, dict):
            if _looks_like_note_candidate(current):
                candidates.append(current)
            for nested in current.values():
                if isinstance(nested, (dict, list)):
                    stack.append(nested)
        elif isinstance(current, list):
            for nested in current:
                if isinstance(nested, (dict, list)):
                    stack.append(nested)
    return candidates


def _normalize_state_note(item: dict[str, Any], keyword: str, *, raw_source: str) -> dict[str, Any]:
    note_card = _extract_note_card(item)
    note_id = _extract_note_id(item, note_card)
    xsec_token = _extract_xsec_token(item, note_card)
    user = note_card.get('user') if isinstance(note_card.get('user'), dict) else {}
    interact = note_card.get('interact_info') if isinstance(note_card.get('interact_info'), dict) else (
        note_card.get('interactInfo') if isinstance(note_card.get('interactInfo'), dict) else {}
    )
    title = _clean_text(
        note_card.get('title')
        or note_card.get('display_title')
        or note_card.get('displayTitle')
        or item.get('display_title')
        or item.get('displayTitle')
        or item.get('title')
        or '',
        255,
    ) or f'热点笔记 {note_id[-8:] if note_id else "未命名"}'
    body_text = _clean_text(
        note_card.get('desc')
        or note_card.get('display_desc')
        or note_card.get('displayDesc')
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
        'source_kind': 'search',
        'source_label': keyword,
        'source_note_id': note_id,
        'source_url': _build_source_url(note_id, xsec_token),
        'author_name': _clean_text(user.get('nickname') or user.get('nickName') or item.get('user_name'), 255),
        'author_id': _clean_text(user.get('user_id') or user.get('userid') or user.get('userId') or item.get('user_id'), 100),
        'title': title,
        'body_text': body_text,
        'cover_image_url': image_urls[0] if image_urls else '',
        'image_urls': image_urls,
        'engagement': {
            'liked_count': _to_int(interact.get('liked_count') or interact.get('likedCount') or item.get('liked_count')),
            'collected_count': _to_int(interact.get('collected_count') or interact.get('collectedCount') or item.get('collected_count')),
            'comment_count': _to_int(interact.get('comment_count') or interact.get('commentCount') or item.get('comment_count')),
        },
        'tags': _extract_tags(note_card, item),
        'published_at': published_at,
        'source_meta': {
            'labels': [keyword],
            'query': keyword,
            'search_source': raw_source,
        },
        'raw_payload': item,
    }


def _normalize_dom_note(item: dict[str, Any], keyword: str) -> dict[str, Any]:
    note_url = _normalize_asset_url(item.get('href') or '')
    if note_url.startswith('/'):
        note_url = f'https://www.rednote.com{note_url}'
    note_id = _extract_note_id_from_url(note_url)
    title = _clean_text(item.get('title') or '', 255) or f'热点笔记 {note_id[-8:] if note_id else "未命名"}'
    author_name = _clean_text(item.get('author_name') or item.get('author') or '', 255)
    liked_count = _parse_count_text(item.get('liked_count_text') or item.get('liked_count'))
    return {
        'source_kind': 'search',
        'source_label': keyword,
        'source_note_id': note_id,
        'source_url': note_url,
        'author_name': author_name,
        'author_id': '',
        'title': title,
        'body_text': '',
        'cover_image_url': _normalize_asset_url(item.get('cover_image_url') or ''),
        'image_urls': [_normalize_asset_url(item.get('cover_image_url') or '')] if _normalize_asset_url(item.get('cover_image_url') or '') else [],
        'engagement': {
            'liked_count': liked_count,
            'collected_count': 0,
            'comment_count': 0,
        },
        'tags': [],
        'published_at': None,
        'source_meta': {
            'labels': [keyword],
            'query': keyword,
            'search_source': 'browser_dom',
            'rank': _to_int(item.get('rank')),
        },
        'raw_payload': item,
    }


def _find_note_state(value: Any, note_id: str) -> Optional[dict[str, Any]]:
    if isinstance(value, dict):
        note_map = value.get('note', {}).get('noteDetailMap') if isinstance(value.get('note'), dict) else None
        if isinstance(note_map, dict) and note_id and note_id in note_map:
            entry = note_map.get(note_id)
            if isinstance(entry, dict) and isinstance(entry.get('note'), dict):
                return entry.get('note')
    stack: list[Any] = [value]
    visited: set[int] = set()
    while stack:
        current = stack.pop()
        identity = id(current)
        if identity in visited:
            continue
        visited.add(identity)
        if isinstance(current, dict):
            current_note_id = _clean_text(current.get('noteId') or current.get('note_id') or current.get('id'), 64)
            if current_note_id and current_note_id == note_id and ('interactInfo' in current or 'imageList' in current or 'desc' in current):
                return current
            nested_note = current.get('note')
            if isinstance(nested_note, dict):
                nested_id = _clean_text(nested_note.get('noteId') or nested_note.get('id'), 64)
                if nested_id and nested_id == note_id:
                    return nested_note
            for nested in current.values():
                if isinstance(nested, (dict, list)):
                    stack.append(nested)
        elif isinstance(current, list):
            for nested in current:
                if isinstance(nested, (dict, list)):
                    stack.append(nested)
    return None


def _normalize_note_detail(note_url: str, note_state: dict[str, Any], keyword: str) -> dict[str, Any]:
    image_list = [item for item in (note_state.get('imageList') or note_state.get('image_list') or []) if isinstance(item, dict)]
    images: list[str] = []
    for image in image_list:
        info_list = [
            _normalize_asset_url(item.get('url'))
            for item in (image.get('infoList') or image.get('info_list') or [])
            if isinstance(item, dict) and _normalize_asset_url(item.get('url'))
        ]
        best_url = (
            _normalize_asset_url(image.get('url'))
            or _normalize_asset_url(image.get('urlDefault'))
            or _normalize_asset_url(image.get('urlPre'))
            or (info_list[0] if info_list else '')
        )
        if best_url and best_url not in images:
            images.append(best_url)
    user = note_state.get('user') if isinstance(note_state.get('user'), dict) else {}
    interact = note_state.get('interactInfo') if isinstance(note_state.get('interactInfo'), dict) else {}
    tags: list[str] = []
    for raw in note_state.get('tagList') or note_state.get('tag_list') or note_state.get('topics') or []:
        value = raw.get('name') if isinstance(raw, dict) else raw
        text = _clean_text(value, 40)
        if text and text not in tags:
            tags.append(text)
    note_id = _clean_text(note_state.get('noteId') or note_state.get('note_id') or _extract_note_id_from_url(note_url), 64)
    return {
        'source_kind': 'search',
        'source_label': keyword,
        'source_note_id': note_id,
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
        'published_at': _parse_datetime(note_state.get('time') or note_state.get('publishTime')),
        'source_meta': {
            'labels': [keyword],
            'query': keyword,
            'detail_source': 'browser_note_page',
            'author_avatar_url': _normalize_asset_url(user.get('avatar')),
            'note_type': _clean_text(note_state.get('type') or note_state.get('noteType'), 40),
            'image_count': len(images),
        },
        'raw_payload': {'note_state': note_state},
    }


class XHSBrowserSearchService:
    @staticmethod
    def _mask_proxy(value: str) -> str:
        text = str(value or '').strip()
        if not text:
            return ''
        if len(text) <= 24:
            return f'{text[:6]}...{text[-4:]}'
        return f'{text[:14]} ... {text[-8:]}'

    @classmethod
    async def _seed_context_from_cookie(cls, context: BrowserContext, cookie: str) -> bool:
        seed_cookies = _build_seed_cookies(cookie)
        if not seed_cookies:
            return False
        try:
            await context.add_cookies(seed_cookies)
            page = context.pages[0] if context.pages else await context.new_page()
            for url in COOKIE_SEED_URLS:
                try:
                    await page.goto(url, wait_until='domcontentloaded')
                    await page.wait_for_timeout(500)
                except Exception:
                    continue
            return True
        except Exception:
            return False

    @classmethod
    def _runtime(cls) -> XHSBrowserSearchRuntime:
        settings = XHSHotspotRuntimeConfig.effective_settings()
        if not getattr(settings, 'XHS_BROWSER_SEARCH_ENABLED', False):
            raise XHSBrowserSearchServiceError('浏览器搜索未启用，请先把 XHS_BROWSER_SEARCH_ENABLED 配成 true')
        if async_playwright is None:
            raise XHSBrowserSearchServiceError('浏览器搜索依赖未安装，请先安装后端 requirements 里的 playwright')
        executable_path = cls._resolve_browser_executable()
        raw_profile_dir = str(getattr(settings, 'XHS_BROWSER_PROFILE_DIR', '') or '').strip()
        if not raw_profile_dir:
            raise XHSBrowserSearchServiceError('未配置 XHS_BROWSER_PROFILE_DIR，无法复用服务器上的持久化登录态')
        profile_dir = Path(raw_profile_dir).expanduser()
        profile_dir.mkdir(parents=True, exist_ok=True)
        return XHSBrowserSearchRuntime(
            profile_dir=profile_dir.resolve(),
            executable_path=executable_path,
            base_url=str(getattr(settings, 'XHS_BROWSER_BASE_URL', 'https://www.rednote.com') or 'https://www.rednote.com').strip().rstrip('/'),
            headless=bool(getattr(settings, 'XHS_BROWSER_HEADLESS', False)),
            proxy_url=str(getattr(settings, 'XHS_BROWSER_PROXY_URL', '') or '').strip(),
            nav_timeout_ms=max(int(getattr(settings, 'XHS_BROWSER_NAV_TIMEOUT_MS', 45000) or 45000), 10000),
            result_limit=max(1, min(int(getattr(settings, 'XHS_BROWSER_RESULT_LIMIT', 24) or 24), 60)),
            detail_limit=max(0, min(int(getattr(settings, 'XHS_BROWSER_DETAIL_LIMIT', 8) or 8), 20)),
            scroll_rounds=max(0, min(int(getattr(settings, 'XHS_BROWSER_SCROLL_ROUNDS', 2) or 2), 8)),
            slow_mo_ms=max(int(getattr(settings, 'XHS_BROWSER_SLOW_MO_MS', 0) or 0), 0),
        )

    @classmethod
    def _resolve_browser_executable(cls) -> str:
        candidates: list[str] = []
        if sys.platform == 'darwin':
            candidates.extend(
                [
                    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
                    str(Path.home() / 'Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
                ]
            )
        candidates.extend(
            [
                shutil.which('google-chrome') or '',
                shutil.which('google-chrome-stable') or '',
                shutil.which('chromium') or '',
                shutil.which('chromium-browser') or '',
            ]
        )
        for candidate in candidates:
            text = str(candidate or '').strip()
            if text and Path(text).exists():
                return text
        raise XHSBrowserSearchServiceError('未找到可用浏览器，请先安装 Google Chrome 或 Chromium')

    @classmethod
    def _proxy_config(cls, proxy_url: str) -> Optional[dict[str, str]]:
        text = str(proxy_url or '').strip()
        if not text:
            return None
        normalized = text if '://' in text else f'http://{text}'
        parsed = urlparse(normalized)
        if not parsed.scheme or not parsed.hostname:
            raise XHSBrowserSearchServiceError('XHS_BROWSER_PROXY_URL 格式无效，示例: http://user:pass@host:port')
        if parsed.scheme in {'socks5', 'socks5h'} and (parsed.username or parsed.password):
            bridge = cls._ensure_proxy_bridge(normalized)
            return {'server': bridge['local_proxy_url']}
        scheme = 'socks5' if parsed.scheme == 'socks5h' else parsed.scheme
        server = f'{scheme}://{parsed.hostname}'
        if parsed.port:
            server = f'{server}:{parsed.port}'
        payload = {'server': server}
        if parsed.username:
            payload['username'] = unquote(parsed.username)
        if parsed.password:
            payload['password'] = unquote(parsed.password)
        return payload

    @classmethod
    def _ensure_proxy_bridge(cls, upstream_proxy_url: str, *, local_port: int = 17890) -> dict[str, str]:
        script = PROJECT_ROOT / 'start-rednote-proxy-bridge.sh'
        if not script.exists():
            raise XHSBrowserSearchServiceError(f'未找到浏览器代理桥脚本: {script}')
        env = {
            **os.environ,
            'LOCAL_PORT': str(local_port),
            'XHS_BROWSER_UPSTREAM_PROXY': upstream_proxy_url,
            'UPSTREAM_CONNECT_CONCURRENCY': '8',
        }
        process = subprocess.run(
            [str(script)],
            capture_output=True,
            text=True,
            timeout=20,
            cwd=str(PROJECT_ROOT),
            env=env,
        )
        if process.returncode != 0:
            raise XHSBrowserSearchServiceError((process.stderr or process.stdout or '浏览器代理桥启动失败').strip())
        return {
            'local_proxy_url': f'http://127.0.0.1:{local_port}',
        }

    @classmethod
    def _build_search_url(cls, runtime: XHSBrowserSearchRuntime, keyword: str) -> str:
        return f'{runtime.base_url}/search_result?keyword={quote(keyword)}&source=web_explore_feed&type=51'

    @classmethod
    async def _extract_state(cls, page: Page) -> dict[str, Any]:
        try:
            value = await page.evaluate('window.__INITIAL_STATE__ || {}')
        except Exception:
            return {}
        return value if isinstance(value, dict) else {}

    @classmethod
    async def _page_block_reason(cls, page: Page) -> str:
        content = str(await page.content() or '')
        lowered = content.lower()
        if '300012' in content or 'ip存在风险' in content or '风险验证' in content:
            return 'risk_control'
        if '扫码登录' in content or '请先登录' in content or '登录后查看更多' in content or '立即登录' in content:
            return 'login_required'
        if '访问受限' in content or '访问异常' in content or '稍后再试' in lowered:
            return 'access_limited'
        return ''

    @classmethod
    async def _extract_dom_cards(cls, page: Page) -> list[dict[str, Any]]:
        script = """
() => {
  const anchors = Array.from(document.querySelectorAll('a[href*="/explore/"], a[href*="/discovery/item/"]'));
  const seen = new Set();
  const cards = [];
  for (const anchor of anchors) {
    const href = (anchor.getAttribute('href') || '').trim();
    if (!href || seen.has(href)) continue;
    seen.add(href);
    const card = anchor.closest('section, article, div') || anchor;
    const titleNode = card.querySelector('img[alt]') ? null : Array.from(card.querySelectorAll('div, span')).find((node) => {
      const text = (node.innerText || '').trim();
      if (!text) return false;
      if (text.length < 4 || text.length > 80) return false;
      if (/赞|收藏|评论|分享/.test(text)) return false;
      return true;
    });
    const texts = Array.from(card.querySelectorAll('div, span'))
      .map((node) => (node.innerText || '').trim())
      .filter(Boolean);
    const author = texts.find((text) => text.length >= 2 && text.length <= 24 && !/赞|收藏|评论|分享/.test(text)) || '';
    const liked = texts.find((text) => /^\\d+(?:\\.\\d+)?(?:w|k|万|千)?\\+?$/.test(text.replace(/,/g, '').toLowerCase())) || '';
    const cover = card.querySelector('img');
    cards.push({
      href,
      title: titleNode ? (titleNode.innerText || '').trim() : '',
      author_name: author,
      liked_count_text: liked,
      cover_image_url: cover ? (cover.getAttribute('src') || '').trim() : '',
      rank: cards.length + 1,
    });
  }
  return cards;
}
""".strip()
        payload = await page.evaluate(script)
        return payload if isinstance(payload, list) else []

    @classmethod
    async def _extract_related_queries(cls, page: Page, keyword: str) -> list[str]:
        script = """
(keyword) => {
  const items = [];
  for (const node of Array.from(document.querySelectorAll('button, a, span, div'))) {
    const text = (node.innerText || '').replace(/\\s+/g, ' ').trim();
    if (!text || text === keyword) continue;
    if (text.length < 2 || text.length > 24) continue;
    if (/登录|扫码|更多|评论|收藏|分享|关注|发布/.test(text)) continue;
    if (!items.includes(text)) items.push(text);
    if (items.length >= 12) break;
  }
  return items;
}
""".strip()
        payload = await page.evaluate(script, keyword)
        return [str(item).strip() for item in payload or [] if str(item).strip()]

    @classmethod
    async def _extract_search_notes(cls, page: Page, keyword: str, limit: int) -> list[dict[str, Any]]:
        notes: list[dict[str, Any]] = []
        state = await cls._extract_state(page)
        if state:
            for item in _walk_note_candidates(state):
                normalized = _normalize_state_note(item, keyword, raw_source='browser_state')
                if normalized.get('source_url') or normalized.get('source_note_id'):
                    notes.append(normalized)
        try:
            for raw in await cls._extract_dom_cards(page):
                notes.append(_normalize_dom_note(raw if isinstance(raw, dict) else {}, keyword))
        except Exception:
            pass
        deduped = _dedupe_notes(notes)
        return deduped[:limit]

    @classmethod
    async def _hydrate_notes(
        cls,
        context: BrowserContext,
        notes: list[dict[str, Any]],
        *,
        keyword: str,
        nav_timeout_ms: int,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        if not notes:
            return [], []
        detail_page = await context.new_page()
        detail_page.set_default_timeout(nav_timeout_ms)
        hydrated: list[dict[str, Any]] = []
        errors: list[str] = []
        try:
            for note in notes:
                source_url = _clean_text(note.get('source_url') or '', 1000)
                if not source_url:
                    hydrated.append(note)
                    continue
                try:
                    await detail_page.goto(source_url, wait_until='domcontentloaded')
                    await detail_page.wait_for_timeout(1400)
                    state = await cls._extract_state(detail_page)
                    note_id = _clean_text(note.get('source_note_id') or _extract_note_id_from_url(source_url), 64)
                    note_state = _find_note_state(state, note_id) if state else None
                    if not isinstance(note_state, dict):
                        raise XHSBrowserSearchServiceError('笔记详情页没有拿到可解析状态')
                    hydrated.append(_merge_note(note, _normalize_note_detail(source_url, note_state, keyword)))
                except Exception as exc:
                    errors.append(f'{source_url}: {exc}')
                    hydrated.append(note)
        finally:
            await detail_page.close()
        return hydrated, errors

    @classmethod
    async def harvest_keywords(
        cls,
        *,
        keywords: list[str],
        keyword_limit: int,
        sort_type_choice: int,
        note_time: int,
        force_detail: bool,
        seed_cookie: str = '',
    ) -> dict[str, Any]:
        runtime = cls._runtime()
        cleaned_keywords: list[str] = []
        for raw in keywords or []:
            text = _clean_text(raw, 120)
            if text and text not in cleaned_keywords:
                cleaned_keywords.append(text)
        if not cleaned_keywords:
            return {
                'success': True,
                'notes': [],
                'errors': [],
                'related_queries': {},
                'summary': {
                    'keyword_query_count': 0,
                    'raw_note_count': 0,
                    'deduped_note_count': 0,
                    'detail_hydrated_count': 0,
                    'unsupported_filters': [],
                },
                'auth': {
                    'strategy': 'browser',
                    'profile_dir': str(runtime.profile_dir),
                    'headless': runtime.headless,
                    'proxy_configured': bool(runtime.proxy_url),
                    'proxy_preview': cls._mask_proxy(runtime.proxy_url),
                },
            }

        limit = max(1, min(int(keyword_limit or runtime.result_limit), runtime.result_limit))
        detail_limit = min(runtime.detail_limit, limit) if force_detail else 0
        unsupported_filters: list[str] = []
        if int(sort_type_choice or 0) not in {0, 1, 2}:
            unsupported_filters.append('sort_type_choice')
        if int(note_time or 0) != 0:
            unsupported_filters.append('note_time')

        playwright = await async_playwright().start()
        context: Optional[BrowserContext] = None
        all_notes: list[dict[str, Any]] = []
        all_errors: list[str] = []
        related_queries: dict[str, list[str]] = {}
        detail_hydrated_count = 0

        try:
            context = await playwright.chromium.launch_persistent_context(
                user_data_dir=str(runtime.profile_dir),
                executable_path=runtime.executable_path,
                headless=runtime.headless,
                proxy=cls._proxy_config(runtime.proxy_url),
                locale='zh-CN',
                timezone_id='Asia/Shanghai',
                viewport={'width': 1440, 'height': 960},
                slow_mo=runtime.slow_mo_ms,
                args=[
                    '--disable-blink-features=AutomationControlled',
                    '--disable-dev-shm-usage',
                    '--no-sandbox',
                ],
            )
            await context.add_init_script(
                """
Object.defineProperty(navigator, 'webdriver', {
  get: () => undefined
});
""".strip()
            )
            seeded = await cls._seed_context_from_cookie(context, seed_cookie)
            page = context.pages[0] if context.pages else await context.new_page()
            page.set_default_timeout(runtime.nav_timeout_ms)

            for keyword in cleaned_keywords:
                keyword_notes: list[dict[str, Any]] = []
                search_url = cls._build_search_url(runtime, keyword)
                try:
                    await page.goto(search_url, wait_until='domcontentloaded')
                    await page.wait_for_timeout(1500)
                    block_reason = await cls._page_block_reason(page)
                    if block_reason and block_reason != 'access_limited':
                        raise XHSBrowserSearchServiceError(
                            '浏览器搜索页未处于可用登录态'
                            if block_reason == 'login_required'
                            else '浏览器搜索页触发了风控或访问限制'
                        )

                    related_queries[keyword] = await cls._extract_related_queries(page, keyword)
                    keyword_notes = await cls._extract_search_notes(page, keyword, limit)
                    for _ in range(runtime.scroll_rounds):
                        if len(keyword_notes) >= limit:
                            break
                        await page.mouse.wheel(0, 1800)
                        await page.wait_for_timeout(1200)
                        keyword_notes = _dedupe_notes([*keyword_notes, *(await cls._extract_search_notes(page, keyword, limit))])[:limit]

                    if not keyword_notes:
                        block_reason = await cls._page_block_reason(page)
                        if block_reason == 'login_required':
                            raise XHSBrowserSearchServiceError('浏览器登录态不可用，请先在服务器浏览器里重新登录小红书')
                        if block_reason == 'risk_control':
                            raise XHSBrowserSearchServiceError('浏览器搜索页触发风控，请暂停任务并更换更干净的固定网络出口')
                        raise XHSBrowserSearchServiceError('浏览器搜索页没有拿到可解析结果')

                    if detail_limit > 0:
                        hydrated, hydrate_errors = await cls._hydrate_notes(
                            context,
                            keyword_notes[:detail_limit],
                            keyword=keyword,
                            nav_timeout_ms=runtime.nav_timeout_ms,
                        )
                        detail_hydrated_count += len(hydrated)
                        if hydrate_errors:
                            all_errors.extend([f'关键词 {keyword}: {item}' for item in hydrate_errors])
                        by_key = {
                            str(item.get('source_note_id') or item.get('source_url') or ''): item
                            for item in hydrated
                            if str(item.get('source_note_id') or item.get('source_url') or '')
                        }
                        merged_notes: list[dict[str, Any]] = []
                        for note in keyword_notes:
                            key = str(note.get('source_note_id') or note.get('source_url') or '')
                            merged_notes.append(by_key.get(key, note))
                        keyword_notes = merged_notes

                    all_notes.extend(keyword_notes)
                except Exception as exc:
                    all_errors.append(f'关键词 {keyword}: {exc}')

            deduped = _dedupe_notes(all_notes)
            if not deduped and all_errors:
                raise XHSBrowserSearchServiceError('；'.join(all_errors[:2]))

            return {
                'success': True,
                'notes': deduped,
                'errors': all_errors,
                'related_queries': related_queries,
                'summary': {
                    'keyword_query_count': len(cleaned_keywords),
                    'raw_note_count': len(all_notes),
                    'deduped_note_count': len(deduped),
                    'detail_hydrated_count': detail_hydrated_count,
                    'unsupported_filters': unsupported_filters,
                },
                'auth': {
                    'strategy': 'browser',
                    'profile_dir': str(runtime.profile_dir),
                    'headless': runtime.headless,
                    'seeded_from_cookie': seeded,
                    'proxy_configured': bool(runtime.proxy_url),
                    'proxy_preview': cls._mask_proxy(runtime.proxy_url),
                },
            }
        finally:
            if context is not None:
                await context.close()
            await playwright.stop()
