import asyncio
import re
from typing import Any, Optional
from urllib.parse import urlparse

import httpx
import requests
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.content_studio import ContentReferenceNote
from app.services.spider_xhs_gateway import SpiderXHSGateway
from app.services.xhs_hotspot_runtime_config import XHSHotspotRuntimeConfig


class ContentReferenceService:
    URL_RE = re.compile(
        r'(?:https?://)?(?:www\.)?(?:xiaohongshu\.com|rednote\.com|xhslink\.com|xiaohongshu\.cn|xhslink\.cn)/[A-Za-z0-9/_\-.?=&%#]+',
        re.IGNORECASE,
    )

    @classmethod
    def extract_xhs_urls(cls, raw_text: str) -> list[str]:
        if not raw_text:
            return []
        matches = cls.URL_RE.findall(str(raw_text))
        urls: list[str] = []
        for raw in matches:
            value = cls._normalize_url(raw)
            if value and value not in urls:
                urls.append(value)
        return urls

    @staticmethod
    def _normalize_url(raw: str) -> str:
        value = str(raw or '').strip().rstrip('。,.，；;!?！？')
        if not value:
            return ''
        if not value.startswith('http'):
            value = f'https://{value}'
        return value

    @classmethod
    def _resolve_short_link(cls, source_url: str) -> str:
        clean_url = cls._normalize_url(source_url)
        if not clean_url:
            return ''
        try:
            parsed = urlparse(clean_url)
            if not any(domain in (parsed.netloc or '').lower() for domain in ('xhslink.com', 'xhslink.cn')):
                return clean_url
            response = requests.get(
                clean_url,
                allow_redirects=True,
                timeout=15,
                headers={'User-Agent': 'Mozilla/5.0'},
                proxies=XHSHotspotRuntimeConfig.requests_proxies(),
            )
            response.raise_for_status()
            return str(response.url or clean_url).strip() or clean_url
        except Exception:
            return clean_url

    @staticmethod
    def _guess_note_id(source_url: str) -> str:
        patterns = [
            r'/discovery/item/([A-Za-z0-9]+)',
            r'/explore/([A-Za-z0-9]+)',
            r'xhsdiscover://item/([A-Za-z0-9]+)',
        ]
        for pattern in patterns:
            match = re.search(pattern, source_url or '', re.IGNORECASE)
            if match:
                return match.group(1)
        tail = re.sub(r'[^A-Za-z0-9]+', '', (source_url or '').split('/')[-1])
        return tail[:32]

    @classmethod
    def _extract_author_red_id(cls, *values: Any) -> str:
        queue: list[tuple[Any, int]] = [(value, 0) for value in values]
        seen: set[int] = set()
        while queue:
            value, depth = queue.pop(0)
            if not isinstance(value, dict) or id(value) in seen or depth > 4:
                continue
            seen.add(id(value))
            for key in ('author_red_id', 'red_id', 'redId', 'xhs_user_id'):
                candidate = str(value.get(key) or '').strip()
                if candidate:
                    return candidate
            for key in (
                'user', 'basic_info', 'basicInfo', 'source_meta', 'raw_payload',
                'note_state', 'list_item', 'detail_item',
            ):
                nested = value.get(key)
                if isinstance(nested, dict):
                    queue.append((nested, depth + 1))
        return ''

    @classmethod
    async def _fetch_from_remote(cls, source_url: str) -> dict[str, Any]:
        runtime_settings = XHSHotspotRuntimeConfig.effective_settings()
        api_url = str(runtime_settings.CONTENT_STUDIO_XHS_API_URL or '').strip()
        api_key = str(runtime_settings.CONTENT_STUDIO_XHS_API_KEY or '').strip()
        if not api_url or not api_key:
            raise RuntimeError('未配置内容工坊小红书解析服务')

        headers = {
            'Content-Type': 'application/json',
            'Authorization': f'Bearer {api_key}',
        }
        async with httpx.AsyncClient(timeout=20.0) as client:
            response = await client.post(api_url, headers=headers, json={'url': source_url})
        if response.status_code >= 400:
            raise RuntimeError(f'解析服务请求失败 {response.status_code}: {response.text[:120]}')
        payload = response.json()
        code = payload.get('code')
        if code not in (None, 0, 200):
            raise RuntimeError(str(payload.get('msg') or payload.get('message') or '解析服务返回异常'))
        return payload.get('data') or payload

    @classmethod
    def _fallback_payload(cls, source_url: str, error: Optional[str] = None) -> dict[str, Any]:
        resolved_url = cls._resolve_short_link(source_url)
        note_id = cls._guess_note_id(resolved_url or source_url)
        short_id = note_id[-8:] if note_id else '未知'
        return {
            'source_url': resolved_url or source_url,
            'source_note_id': note_id,
            'author_name': '',
            'author_id': '',
            'author_red_id': '',
            'author_avatar_url': '',
            'title': f'待补全对标笔记 {short_id}',
            'body_text': '当前未配置小红书解析服务，已先保存链接。配置解析服务后可重新导入获取正文和图片。',
            'cover_image_url': '',
            'image_urls': [],
            'engagement': {},
            'comment_preview': [],
            'tags': [],
            'raw_payload': {'source_url': source_url},
            'fetch_status': 'placeholder',
            'fetch_error': error or '未配置解析服务',
            'source_meta': {},
        }

    @classmethod
    def _has_meaningful_detail(cls, payload: dict[str, Any]) -> bool:
        if not isinstance(payload, dict):
            return False
        if str(payload.get('body_text') or '').strip():
            return True
        if str(payload.get('cover_image_url') or '').strip() or any(str(item or '').strip() for item in payload.get('image_urls') or []):
            return True
        if str(payload.get('author_name') or payload.get('author_id') or '').strip():
            return True
        engagement = payload.get('engagement') if isinstance(payload.get('engagement'), dict) else {}
        if any(str(value or '').strip() not in {'', '0'} for value in engagement.values()):
            return True
        if payload.get('comment_preview') or payload.get('tags'):
            return True
        return False

    @staticmethod
    def _derive_title_from_body(body_text: Any) -> str:
        for line in str(body_text or '').splitlines():
            title = re.sub(r'\s+', ' ', line).strip()
            if title:
                return title[:80]
        return ''

    @staticmethod
    def _reference_raw_payload(payload: dict[str, Any]) -> dict[str, Any]:
        raw_payload = payload.get('raw_payload') if isinstance(payload.get('raw_payload'), dict) else {}
        raw_payload = dict(raw_payload)
        source_meta = payload.get('source_meta') if isinstance(payload.get('source_meta'), dict) else {}
        if source_meta:
            existing_meta = raw_payload.get('source_meta') if isinstance(raw_payload.get('source_meta'), dict) else {}
            raw_payload['source_meta'] = {**existing_meta, **source_meta}
        comment_preview = payload.get('comment_preview')
        if isinstance(comment_preview, list) and comment_preview:
            raw_payload['comment_preview'] = comment_preview
        return raw_payload

    @classmethod
    def _normalize_note_payload(cls, source_url: str, payload: dict[str, Any]) -> dict[str, Any]:
        user = payload.get('user') or {}
        images = payload.get('images') or []
        first_image = ''
        image_urls: list[str] = []
        for item in images:
            if isinstance(item, dict):
                url = str(item.get('url') or item.get('image_url') or '').strip()
            else:
                url = str(item or '').strip()
            if not url:
                continue
            if not first_image:
                first_image = url
            image_urls.append(url)
        note_id = str(payload.get('noteId') or payload.get('note_id') or cls._guess_note_id(source_url) or '').strip()
        comments = payload.get('comment_preview') or payload.get('comments') or payload.get('commentList') or []
        if not isinstance(comments, list):
            comments = []
        source_meta = payload.get('source_meta') if isinstance(payload.get('source_meta'), dict) else {}
        body_text = str(payload.get('desc') or payload.get('content') or '').strip()
        title = str(payload.get('title') or '').strip() or cls._derive_title_from_body(body_text)
        return {
            'source_url': source_url,
            'source_note_id': note_id,
            'author_name': str(user.get('nickname') or user.get('name') or '').strip(),
            'author_id': str(user.get('userId') or user.get('user_id') or '').strip(),
            'author_red_id': cls._extract_author_red_id(user, source_meta, payload),
            'author_avatar_url': str(user.get('avatar') or user.get('avatar_url') or user.get('image') or '').strip(),
            'title': title or f'参考笔记 {note_id[-8:] if note_id else "未命名"}',
            'body_text': body_text,
            'cover_image_url': first_image,
            'image_urls': image_urls,
            'engagement': payload.get('interactInfo') or payload.get('engagement') or {},
            'comment_preview': comments,
            'tags': payload.get('tags') or [],
            'raw_payload': payload,
            'fetch_status': 'fetched',
            'fetch_error': None,
            'source_meta': source_meta,
        }

    @classmethod
    async def _fetch_from_internal_spider(cls, source_url: str) -> dict[str, Any]:
        resolved_url = cls._resolve_short_link(source_url)
        if not resolved_url:
            raise RuntimeError('链接为空')
        result = await SpiderXHSGateway.hydrate_hotspot_details(
            notes=[
                {
                    'source_kind': 'published',
                    'source_label': 'published_link',
                    'source_note_id': cls._guess_note_id(resolved_url),
                    'source_url': resolved_url,
                    'title': '',
                    'body_text': '',
                    'cover_image_url': '',
                    'image_urls': [],
                    'engagement': {},
                    'source_meta': {'labels': ['published_link'], 'resolved_from_short_link': source_url != resolved_url},
                }
            ]
        )
        notes = result.get('notes') or []
        if not notes:
            raise RuntimeError('项目内抓取未返回笔记详情')
        note = notes[0] if isinstance(notes[0], dict) else {}
        source_meta = note.get('source_meta') if isinstance(note.get('source_meta'), dict) else {}
        raw_payload = note.get('raw_payload') if isinstance(note.get('raw_payload'), dict) else note
        body_text = str(note.get('body_text') or '').strip()
        title = str(note.get('title') or '').strip() or cls._derive_title_from_body(body_text)
        normalized = {
            'source_url': str(note.get('source_url') or resolved_url).strip(),
            'source_note_id': str(note.get('source_note_id') or cls._guess_note_id(resolved_url)).strip(),
            'author_name': str(note.get('author_name') or '').strip(),
            'author_id': str(note.get('author_id') or '').strip(),
            'author_red_id': cls._extract_author_red_id(note, source_meta, raw_payload),
            'author_avatar_url': str(note.get('author_avatar_url') or source_meta.get('author_avatar_url') or '').strip(),
            'title': title,
            'body_text': body_text,
            'cover_image_url': str(note.get('cover_image_url') or '').strip(),
            'image_urls': note.get('image_urls') or [],
            'engagement': note.get('engagement') or {},
            'comment_preview': note.get('comment_preview') or source_meta.get('comment_preview') or [],
            'tags': note.get('tags') or [],
            'raw_payload': raw_payload,
            'fetch_status': 'fetched',
            'fetch_error': None,
            'source_meta': source_meta,
        }
        if not cls._has_meaningful_detail(normalized):
            detail_error = str(source_meta.get('detail_fallback_error') or source_meta.get('detail_error') or '').strip()
            suffix = f'：{detail_error}' if detail_error else ''
            raise RuntimeError(f'项目内抓取未拿到正文、图片或作者信息{suffix}')
        return normalized

    @classmethod
    async def _fetch_from_html_page(cls, source_url: str) -> dict[str, Any]:
        resolved_url = cls._resolve_short_link(source_url)
        if not resolved_url:
            raise RuntimeError('链接为空')
        from app.services.spider_xhs_worker import _fetch_html_note_fallback

        note = await asyncio.to_thread(
            _fetch_html_note_fallback,
            resolved_url,
            '',
            'published',
            'published_link',
            XHSHotspotRuntimeConfig.requests_proxies(),
        )
        source_meta = note.get('source_meta') if isinstance(note.get('source_meta'), dict) else {}
        raw_payload = note.get('raw_payload') if isinstance(note.get('raw_payload'), dict) else note
        normalized = {
            'source_url': str(note.get('source_url') or resolved_url).strip(),
            'source_note_id': str(note.get('source_note_id') or cls._guess_note_id(resolved_url)).strip(),
            'author_name': str(note.get('author_name') or '').strip(),
            'author_id': str(note.get('author_id') or '').strip(),
            'author_red_id': cls._extract_author_red_id(note, source_meta, raw_payload),
            'author_avatar_url': str(note.get('author_avatar_url') or source_meta.get('author_avatar_url') or '').strip(),
            'title': str(note.get('title') or '').strip() or cls._derive_title_from_body(note.get('body_text')),
            'body_text': str(note.get('body_text') or '').strip(),
            'cover_image_url': str(note.get('cover_image_url') or '').strip(),
            'image_urls': note.get('image_urls') or [],
            'engagement': note.get('engagement') or {},
            'comment_preview': note.get('comment_preview') or source_meta.get('comment_preview') or [],
            'tags': note.get('tags') or [],
            'raw_payload': raw_payload,
            'fetch_status': 'fetched',
            'fetch_error': None,
            'source_meta': source_meta,
        }
        if not cls._has_meaningful_detail(normalized):
            raise RuntimeError('页面初始数据未返回正文、图片、作者或互动数据')
        return normalized

    @classmethod
    async def load_reference_payload(cls, source_url: str) -> dict[str, Any]:
        try:
            payload = await cls._fetch_from_html_page(source_url)
            return payload
        except Exception as html_exc:
            try:
                payload = await cls._fetch_from_internal_spider(source_url)
                return payload
            except Exception as internal_exc:
                try:
                    payload = await cls._fetch_from_remote(source_url)
                    normalized = cls._normalize_note_payload(cls._resolve_short_link(source_url) or source_url, payload)
                    if not cls._has_meaningful_detail(normalized):
                        raise RuntimeError('外部解析未返回正文、图片或作者信息')
                    return normalized
                except Exception as remote_exc:
                    return cls._fallback_payload(source_url, f'页面抓取失败：{html_exc}; 内部抓取失败：{internal_exc}; 外部解析失败：{remote_exc}')

    @classmethod
    async def import_references(cls, db: AsyncSession, project_id: int, raw_text: str) -> dict[str, Any]:
        urls = cls.extract_xhs_urls(raw_text)
        if not urls:
            return {
                'items': [],
                'summary': {
                    'total_input_urls': 0,
                    'imported_count': 0,
                    'existing_count': 0,
                },
            }

        resolved_urls = [cls._resolve_short_link(url) or url for url in urls]
        existing_result = await db.execute(
            select(ContentReferenceNote).where(
                ContentReferenceNote.project_id == project_id,
                or_(
                    ContentReferenceNote.source_url.in_(urls),
                    ContentReferenceNote.source_url.in_(resolved_urls),
                ),
            )
        )
        existing_map: dict[str, ContentReferenceNote] = {}
        existing_by_note_id: dict[str, ContentReferenceNote] = {}
        for item in existing_result.scalars().all():
            if item.source_url:
                existing_map[str(item.source_url)] = item
            if item.source_note_id:
                existing_by_note_id[str(item.source_note_id)] = item

        imported: list[ContentReferenceNote] = []
        existing_items = list(existing_map.values())
        for url in urls:
            resolved_url = cls._resolve_short_link(url) or url
            if url in existing_map or resolved_url in existing_map:
                existing = existing_map.get(url) or existing_map.get(resolved_url)
                if existing is not None and existing not in existing_items:
                    existing_items.append(existing)
                continue
            payload = await cls.load_reference_payload(url)
            # ponytail: image proxy caches on demand; bulk import should not download every note image.
            payload_url = str(payload.get('source_url') or url).strip()
            payload_note_id = str(payload.get('source_note_id') or '').strip()
            existing = existing_map.get(payload_url) or existing_by_note_id.get(payload_note_id)
            if existing is None:
                filters = [ContentReferenceNote.source_url == payload_url]
                if payload_note_id:
                    filters.append(ContentReferenceNote.source_note_id == payload_note_id)
                existing = (
                    await db.execute(
                        select(ContentReferenceNote)
                        .where(ContentReferenceNote.project_id == project_id, or_(*filters))
                        .limit(1)
                    )
                ).scalar_one_or_none()
            if existing is not None:
                if existing not in imported and existing not in existing_items:
                    existing_items.append(existing)
                existing_map[url] = existing
                existing_map[resolved_url] = existing
                existing_map[payload_url] = existing
                if payload_note_id:
                    existing_by_note_id[payload_note_id] = existing
                continue
            note = ContentReferenceNote(
                project_id=project_id,
                source_url=payload_url,
                source_note_id=payload.get('source_note_id') or None,
                author_name=payload.get('author_name') or None,
                author_id=payload.get('author_id') or None,
                title=payload.get('title') or '',
                body_text=payload.get('body_text') or '',
                cover_image_url=payload.get('cover_image_url') or None,
                image_urls_json=payload.get('image_urls') or [],
                engagement_json=payload.get('engagement') or {},
                tags_json=payload.get('tags') or [],
                raw_payload_json=cls._reference_raw_payload(payload),
                fetch_status=payload.get('fetch_status') or 'fetched',
                fetch_error=payload.get('fetch_error') or None,
            )
            db.add(note)
            imported.append(note)
            existing_map[url] = note
            existing_map[resolved_url] = note
            existing_map[payload_url] = note
            if payload_note_id:
                existing_by_note_id[payload_note_id] = note

        await db.commit()
        for item in imported:
            await db.refresh(item)

        return {
            'items': imported + existing_items,
            'summary': {
                'total_input_urls': len(urls),
                'imported_count': len(imported),
                'existing_count': len(existing_items),
            },
        }
