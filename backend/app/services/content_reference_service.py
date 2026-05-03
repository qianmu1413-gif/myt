import re
from typing import Any, Optional

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models.content_studio import ContentReferenceNote

settings = get_settings()


class ContentReferenceService:
    URL_RE = re.compile(
        r'(?:https?://)?(?:www\.)?(?:xiaohongshu\.com|xhslink\.com|xiaohongshu\.cn|xhslink\.cn)/[A-Za-z0-9/_\-.?=&%#]+',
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
    async def _fetch_from_remote(cls, source_url: str) -> dict[str, Any]:
        api_url = str(settings.CONTENT_STUDIO_XHS_API_URL or '').strip()
        api_key = str(settings.CONTENT_STUDIO_XHS_API_KEY or '').strip()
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
        note_id = cls._guess_note_id(source_url)
        short_id = note_id[-8:] if note_id else '未知'
        return {
            'source_url': source_url,
            'source_note_id': note_id,
            'author_name': '',
            'author_id': '',
            'title': f'待补全对标笔记 {short_id}',
            'body_text': '当前未配置小红书解析服务，已先保存链接。配置解析服务后可重新导入获取正文和图片。',
            'cover_image_url': '',
            'image_urls': [],
            'engagement': {},
            'tags': [],
            'raw_payload': {'source_url': source_url},
            'fetch_status': 'placeholder',
            'fetch_error': error or '未配置解析服务',
        }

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
        return {
            'source_url': source_url,
            'source_note_id': note_id,
            'author_name': str(user.get('nickname') or user.get('name') or '').strip(),
            'author_id': str(user.get('userId') or user.get('user_id') or '').strip(),
            'title': str(payload.get('title') or '').strip() or f'参考笔记 {note_id[-8:] if note_id else "未命名"}',
            'body_text': str(payload.get('desc') or payload.get('content') or '').strip(),
            'cover_image_url': first_image,
            'image_urls': image_urls,
            'engagement': payload.get('interactInfo') or payload.get('engagement') or {},
            'tags': payload.get('tags') or [],
            'raw_payload': payload,
            'fetch_status': 'fetched',
            'fetch_error': None,
        }

    @classmethod
    async def load_reference_payload(cls, source_url: str) -> dict[str, Any]:
        try:
            payload = await cls._fetch_from_remote(source_url)
            return cls._normalize_note_payload(source_url, payload)
        except Exception as exc:
            return cls._fallback_payload(source_url, str(exc))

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

        existing_result = await db.execute(
            select(ContentReferenceNote).where(
                ContentReferenceNote.project_id == project_id,
                ContentReferenceNote.source_url.in_(urls),
            )
        )
        existing_map = {str(item.source_url): item for item in existing_result.scalars().all()}

        imported: list[ContentReferenceNote] = []
        existing_items = list(existing_map.values())
        for url in urls:
            if url in existing_map:
                continue
            payload = await cls.load_reference_payload(url)
            note = ContentReferenceNote(
                project_id=project_id,
                source_url=payload['source_url'],
                source_note_id=payload.get('source_note_id') or None,
                author_name=payload.get('author_name') or None,
                author_id=payload.get('author_id') or None,
                title=payload.get('title') or '',
                body_text=payload.get('body_text') or '',
                cover_image_url=payload.get('cover_image_url') or None,
                image_urls_json=payload.get('image_urls') or [],
                engagement_json=payload.get('engagement') or {},
                tags_json=payload.get('tags') or [],
                raw_payload_json=payload.get('raw_payload') or {},
                fetch_status=payload.get('fetch_status') or 'fetched',
                fetch_error=payload.get('fetch_error') or None,
            )
            db.add(note)
            imported.append(note)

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
