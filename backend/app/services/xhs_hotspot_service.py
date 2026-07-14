from __future__ import annotations

import hashlib
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import desc, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.content_studio import ContentHotspotJob, ContentHotspotNote, ContentPersona, ContentProject, ContentReferenceNote
from app.schemas.content_studio import (
    ContentBriefGenerateRequest,
    ContentDraftGenerateRequest,
    ContentHotspotHarvestRequest,
    ContentHotspotImportRequest,
    ContentHotspotPipelineRequest,
)
from app.services.content_studio_service import ContentStudioService
from app.services.spider_xhs_gateway import SpiderXHSGateway
from app.services.xhs_hotspot_image_cache import materialize_note_image_fields


class XHSHotspotService:
    @staticmethod
    def _to_dict(value: Any) -> dict[str, Any]:
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _to_list(value: Any) -> list[Any]:
        return value if isinstance(value, list) else []

    @staticmethod
    def _clean_lines(values: list[str]) -> list[str]:
        items: list[str] = []
        for raw in values or []:
            text = str(raw or '').strip()
            if text and text not in items:
                items.append(text)
        return items

    @staticmethod
    def _parse_datetime(value: Any) -> Optional[datetime]:
        if not value:
            return None
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        try:
            parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except Exception:
            return None

    @staticmethod
    def _parse_count(value: Any) -> int:
        if value in (None, ''):
            return 0
        try:
            return int(float(str(value).strip()))
        except Exception:
            return 0

    @classmethod
    async def _materialize_hotspot_images(cls, hotspots: list[ContentHotspotNote]) -> None:
        for hotspot in hotspots:
            payload = await materialize_note_image_fields({
                'cover_image_url': hotspot.cover_image_url,
                'image_urls': cls._to_list(hotspot.image_urls_json),
            })
            hotspot.cover_image_url = payload.get('cover_image_url') or None
            hotspot.image_urls_json = cls._to_list(payload.get('image_urls'))

    @staticmethod
    def _comment_preview_from_payload(
        raw_meta: dict[str, Any],
        raw_payload: dict[str, Any],
        *,
        fallback_id: Any,
        limit: int = 3,
    ) -> list[dict[str, Any]]:
        preview = raw_meta.get('comment_preview') or raw_payload.get('comment_preview') or []
        if not isinstance(preview, list):
            return []
        items: list[dict[str, Any]] = []
        for index, item in enumerate(preview[:limit]):
            if not isinstance(item, dict):
                continue
            items.append({
                'id': str(item.get('id') or f'{fallback_id}-comment-{index}'),
                'user_name': str(item.get('user_name') or item.get('nickname') or '热评用户').strip() or '热评用户',
                'user_avatar_url': str(item.get('user_avatar_url') or item.get('avatar_url') or '').strip(),
                'content': str(item.get('content') or '').strip(),
                'like_count': int(item.get('like_count') or 0),
                'time': str(item.get('time') or '').strip(),
                'sub_comment_count': int(item.get('sub_comment_count') or 0),
            })
        return items

    @classmethod
    def _comment_preview_from_hotspot(cls, note: ContentHotspotNote, limit: int = 3) -> list[dict[str, Any]]:
        raw_meta = note.source_meta_json if isinstance(note.source_meta_json, dict) else {}
        raw_payload = note.raw_payload_json if isinstance(note.raw_payload_json, dict) else {}
        return cls._comment_preview_from_payload(raw_meta, raw_payload, fallback_id=note.id, limit=limit)

    @classmethod
    def _compute_heat_score(cls, note: dict[str, Any]) -> int:
        engagement = cls._to_dict(note.get('engagement'))
        liked = cls._parse_count(engagement.get('liked_count') or engagement.get('likedCount'))
        collected = cls._parse_count(engagement.get('collected_count') or engagement.get('collectedCount'))
        comment = cls._parse_count(engagement.get('comment_count') or engagement.get('commentCount'))
        base_score = liked + (collected * 2) + (comment * 3)
        image_bonus = min(len(cls._to_list(note.get('image_urls'))) * 8, 40)
        content_bonus = 30 if str(note.get('body_text') or '').strip() else 0
        published_at = cls._parse_datetime(note.get('published_at'))
        freshness_bonus = 0
        if published_at:
            age_hours = max((datetime.now(timezone.utc) - published_at.astimezone(timezone.utc)).total_seconds() / 3600, 0.0)
            if age_hours <= 24:
                freshness_bonus = 100
            elif age_hours <= 72:
                freshness_bonus = 60
            elif age_hours <= 168:
                freshness_bonus = 30
        return int(base_score + image_bonus + content_bonus + freshness_bonus)

    @classmethod
    def _content_hash(cls, note: dict[str, Any]) -> str:
        raw = '||'.join(
            [
                str(note.get('source_note_id') or '').strip(),
                str(note.get('title') or '').strip(),
                str(note.get('body_text') or '').strip(),
                str(note.get('author_id') or '').strip(),
            ]
        )
        return hashlib.sha1(raw.encode('utf-8', errors='ignore')).hexdigest()

    @classmethod
    def project_auto_config(cls, project: ContentProject) -> dict[str, Any]:
        strategy_config = cls._to_dict(getattr(project, 'strategy_config_json', None))
        auto_config = cls._to_dict(strategy_config.get('auto_hotspot'))
        return {
            'enabled': bool(auto_config.get('enabled', False)),
            'daily_hour': max(0, min(int(auto_config.get('daily_hour', 9) or 9), 23)),
            'daily_minute': max(0, min(int(auto_config.get('daily_minute', 0) or 0), 59)),
            'top_hotspots': max(1, min(int(auto_config.get('top_hotspots', 3) or 3), 10)),
            'keywords': cls._clean_lines(cls._to_list(auto_config.get('keywords'))),
            'channels': cls._clean_lines(cls._to_list(auto_config.get('channels'))),
            'keyword_limit': max(1, min(int(auto_config.get('keyword_limit', 60) or 60), 100)),
            'channel_limit': max(1, min(int(auto_config.get('channel_limit', 60) or 60), 100)),
            'sort_type_choice': max(0, min(int(auto_config.get('sort_type_choice', 2) or 2), 4)),
            'note_time': max(0, min(int(auto_config.get('note_time', 0) or 0), 3)),
            'force_detail': bool(auto_config.get('force_detail', False)),
            'search_strategy': str(auto_config.get('search_strategy') or '').strip().lower() or None,
            'variant_count': max(1, min(int(auto_config.get('variant_count', 3) or 3), 5)),
            'word_limit': max(80, min(int(auto_config.get('word_limit', 300) or 300), 1200)),
            'strict_mode': bool(auto_config.get('strict_mode', True)),
            'goal': str(auto_config.get('goal') or '').strip() or None,
            'audience': str(auto_config.get('audience') or '').strip() or None,
            'content_type': str(auto_config.get('content_type') or '').strip() or None,
            'tone': str(auto_config.get('tone') or '').strip() or None,
            'innovation_strategy': str(auto_config.get('innovation_strategy') or '').strip() or None,
            'cta_style': str(auto_config.get('cta_style') or '').strip() or None,
            'evidence_style': str(auto_config.get('evidence_style') or '').strip() or None,
            'length_target': max(80, min(int(auto_config.get('length_target', auto_config.get('word_limit', 300)) or 300), 1200)),
            'last_run_at': str(auto_config.get('last_run_at') or '').strip() or None,
            'last_run_status': str(auto_config.get('last_run_status') or '').strip() or None,
            'last_run_summary': cls._to_dict(auto_config.get('last_run_summary')),
            'last_trigger': str(auto_config.get('last_trigger') or '').strip() or None,
        }

    @classmethod
    def serialize_job(cls, item: ContentHotspotJob) -> dict[str, Any]:
        return {
            'id': item.id,
            'project_id': item.project_id,
            'mode': item.mode,
            'status': item.status,
            'query': cls._to_dict(item.query_json),
            'result_summary': cls._to_dict(item.result_summary_json),
            'started_at': item.started_at,
            'completed_at': item.completed_at,
            'created_at': item.created_at,
            'updated_at': item.updated_at,
        }

    @classmethod
    def serialize_note(cls, item: ContentHotspotNote) -> dict[str, Any]:
        source_meta = cls._to_dict(item.source_meta_json)
        raw_payload = cls._to_dict(item.raw_payload_json)
        comments_preview = cls._to_list(source_meta.get('comment_preview') or raw_payload.get('comment_preview'))
        return {
            'id': item.id,
            'project_id': item.project_id,
            'job_id': item.job_id,
            'imported_reference_id': item.imported_reference_id,
            'source_kind': item.source_kind,
            'source_label': item.source_label,
            'source_note_id': item.source_note_id,
            'source_url': item.source_url,
            'author_name': item.author_name,
            'author_id': item.author_id,
            'title': item.title or '',
            'body_text': item.body_text or '',
            'cover_image_url': item.cover_image_url,
            'image_urls': cls._to_list(item.image_urls_json),
            'engagement': cls._to_dict(item.engagement_json),
            'tags': cls._to_list(item.tags_json),
            'source_meta': cls._to_dict(item.source_meta_json),
            'comment_preview': comments_preview,
            'heat_score': int(item.heat_score or 0),
            'status': item.status or 'harvested',
            'published_at': item.published_at,
            'created_at': item.created_at,
            'updated_at': item.updated_at,
        }

    @classmethod
    def serialize_reference_as_hotspot(cls, item: ContentReferenceNote) -> dict[str, Any]:
        raw_payload = cls._to_dict(item.raw_payload_json)
        source_meta = cls._to_dict(raw_payload.get('source_meta'))
        nested_payload = cls._to_dict(raw_payload.get('raw_payload'))
        engagement = cls._to_dict(item.engagement_json)
        source_label = str(source_meta.get('source_label') or source_meta.get('query') or '对标库').strip() or '对标库'
        comments_preview = cls._comment_preview_from_payload(
            source_meta,
            {**nested_payload, **raw_payload},
            fallback_id=f'reference-{item.id}',
        )
        return {
            'id': f'reference-{item.id}',
            'project_id': item.project_id,
            'job_id': None,
            'imported_reference_id': item.id,
            'reference_id': item.id,
            'source_kind': 'reference',
            'source_label': source_label,
            'source_note_id': item.source_note_id,
            'source_url': item.source_url,
            'author_name': item.author_name,
            'author_id': item.author_id,
            'author_avatar_url': str(source_meta.get('author_avatar_url') or '').strip() or None,
            'title': item.title or '',
            'body_text': item.body_text or '',
            'cover_image_url': item.cover_image_url,
            'image_urls': cls._to_list(item.image_urls_json),
            'engagement': engagement,
            'tags': cls._to_list(item.tags_json),
            'source_meta': source_meta,
            'comment_preview': comments_preview,
            'heat_score': cls._compute_heat_score(
                {
                    'image_urls': cls._to_list(item.image_urls_json),
                    'engagement': engagement,
                    'body_text': item.body_text or '',
                    'published_at': source_meta.get('publish_time') or source_meta.get('published_at'),
                }
            ),
            'status': item.fetch_status or 'fetched',
            'published_at': source_meta.get('publish_time') or source_meta.get('published_at'),
            'created_at': item.created_at,
            'updated_at': item.updated_at,
        }

    @classmethod
    def _infer_topic(cls, project: ContentProject, hotspots: list[ContentHotspotNote]) -> str:
        first_title = str(hotspots[0].title or '').strip() if hotspots else ''
        if first_title:
            return first_title[:120]
        label_counter = Counter()
        for hotspot in hotspots:
            for tag in cls._to_list(hotspot.tags_json):
                text = str(tag or '').strip()
                if text:
                    label_counter[text] += 1
            if hotspot.source_label:
                label_counter[str(hotspot.source_label).strip()] += 1
        if label_counter:
            return label_counter.most_common(1)[0][0][:120]
        return str(project.track or project.name).strip()[:120] or project.name

    @classmethod
    def _infer_must_include(cls, hotspots: list[ContentHotspotNote]) -> list[str]:
        picks: list[str] = []
        counter = Counter()
        for hotspot in hotspots:
            for tag in cls._to_list(hotspot.tags_json):
                text = str(tag or '').strip()
                if text:
                    counter[text] += 1
            text = str(hotspot.source_label or '').strip()
            if text:
                counter[text] += 1
        for item, _ in counter.most_common(5):
            if item not in picks:
                picks.append(item)
        if not picks:
            for hotspot in hotspots:
                title = str(hotspot.title or '').strip()
                if title:
                    picks.append(title[:20])
                if len(picks) >= 3:
                    break
        return picks[:5]

    @classmethod
    async def _pick_persona_id(cls, db: AsyncSession, project_id: int, reference_ids: list[int]) -> Optional[int]:
        persona = (
            await db.execute(
                select(ContentPersona)
                .where((ContentPersona.project_id == project_id) | (ContentPersona.is_shared.is_(True)))
                .order_by(desc(ContentPersona.updated_at), desc(ContentPersona.id))
                .limit(1)
            )
        ).scalar_one_or_none()
        if persona:
            return int(persona.id)
        extracted = await ContentStudioService.extract_persona(
            db,
            project_id,
            reference_ids,
            name='自动热点人设',
            is_shared=False,
        )
        return int(extracted.get('id')) if extracted and extracted.get('id') else None

    @classmethod
    async def _selected_hotspots(
        cls,
        db: AsyncSession,
        project_id: int,
        hotspot_ids: list[int],
        top_n: int,
    ) -> list[ContentHotspotNote]:
        if hotspot_ids:
            result = await db.execute(
                select(ContentHotspotNote).where(
                    ContentHotspotNote.project_id == project_id,
                    ContentHotspotNote.id.in_(hotspot_ids),
                )
            )
            items = result.scalars().all()
            by_id = {item.id: item for item in items}
            return [by_id[item_id] for item_id in hotspot_ids if item_id in by_id]
        result = await db.execute(
            select(ContentHotspotNote)
            .where(ContentHotspotNote.project_id == project_id)
            .order_by(desc(ContentHotspotNote.heat_score), desc(ContentHotspotNote.updated_at), desc(ContentHotspotNote.id))
            .limit(max(1, min(int(top_n or 3), 10)))
        )
        return result.scalars().all()

    @classmethod
    async def _record_auto_run(
        cls,
        db: AsyncSession,
        project: ContentProject,
        *,
        status: str,
        trigger: str,
        summary: dict[str, Any],
    ) -> None:
        strategy_config = dict(cls._to_dict(project.strategy_config_json))
        auto_config = dict(cls.project_auto_config(project))
        auto_config.update(
            {
                'last_run_at': datetime.now(timezone.utc).isoformat(),
                'last_run_status': status,
                'last_run_summary': summary,
                'last_trigger': trigger,
            }
        )
        strategy_config['auto_hotspot'] = auto_config
        project.strategy_config_json = strategy_config
        await db.commit()
        await db.refresh(project)

    @classmethod
    def _default_queries(cls, project: ContentProject, payload: ContentHotspotHarvestRequest) -> dict[str, list[str]]:
        keywords = cls._clean_lines(payload.keywords)
        channels = cls._clean_lines(payload.channels)
        if not keywords:
            for value in [project.track, project.target_audience, project.goal, project.name]:
                text = str(value or '').strip()
                if text and text not in keywords:
                    keywords.append(text)
                if len(keywords) >= 3:
                    break
        if not channels and not keywords:
            channels = ['homefeed_recommend']
        return {
            'keywords': keywords[:6],
            'channels': channels[:6],
        }

    @classmethod
    async def _load_existing_notes(
        cls,
        db: AsyncSession,
        project_id: int,
        note_ids: list[str],
        urls: list[str],
    ) -> tuple[dict[str, ContentHotspotNote], dict[str, ContentHotspotNote]]:
        by_note_id: dict[str, ContentHotspotNote] = {}
        by_url: dict[str, ContentHotspotNote] = {}
        filters = []
        if note_ids:
            filters.append(ContentHotspotNote.source_note_id.in_(note_ids))
        if urls:
            filters.append(ContentHotspotNote.source_url.in_(urls))
        if not filters:
            return by_note_id, by_url
        result = await db.execute(
            select(ContentHotspotNote).where(ContentHotspotNote.project_id == project_id, or_(*filters))
        )
        for item in result.scalars().all():
            if item.source_note_id:
                by_note_id[item.source_note_id] = item
            if item.source_url:
                by_url[item.source_url] = item
        return by_note_id, by_url

    @staticmethod
    def _normalize_asset_url(value: Any) -> str:
        url = str(value or '').strip()
        if not url:
            return ''
        if url.startswith('//'):
            return f'https:{url}'
        if url.startswith('http://'):
            return 'https://' + url[len('http://'):]
        return url

    @staticmethod
    def _prefer_source_url(current: Any, incoming: Any) -> str:
        current_url = str(current or '').strip()
        incoming_url = str(incoming or '').strip()
        if not incoming_url:
            return current_url
        if not current_url:
            return incoming_url
        if 'xsec_token=' in incoming_url and 'xsec_token=' not in current_url:
            return incoming_url
        return current_url

    @classmethod
    def _merge_source_meta(cls, current: dict[str, Any], incoming: dict[str, Any], source_label: Optional[str]) -> dict[str, Any]:
        labels = set(cls._to_list(current.get('labels')))
        labels.update(cls._to_list(incoming.get('labels')))
        if source_label:
            labels.add(source_label)
        merged = {**current, **incoming}
        merged['labels'] = sorted(item for item in labels if item)
        account_sources: list[dict[str, Any]] = []
        for item in [*cls._to_list(current.get('account_sources')), *cls._to_list(incoming.get('account_sources'))]:
            if not isinstance(item, dict):
                continue
            key = str(item.get('key') or '').strip()
            if key and not any(existing.get('key') == key for existing in account_sources):
                account_sources.append({
                    'key': key,
                    'name': str(item.get('name') or key).strip() or key,
                })
        if account_sources:
            merged['account_sources'] = account_sources
        return merged

    @classmethod
    def _note_has_full_detail(cls, note: ContentHotspotNote) -> bool:
        has_body = bool(str(note.body_text or '').strip())
        has_images = bool(cls._to_list(note.image_urls_json))
        if not (has_body and has_images):
            return False
        engagement = cls._to_dict(note.engagement_json)
        if cls._parse_count(engagement.get('comment_count') or engagement.get('commentCount')) <= 0:
            return True
        source_meta = cls._to_dict(note.source_meta_json)
        if cls._to_list(source_meta.get('comment_preview')):
            return True
        return False

    @classmethod
    def _apply_note_payload(
        cls,
        existing: ContentHotspotNote,
        raw: dict[str, Any],
        *,
        job_id: Optional[int] = None,
    ) -> None:
        source_note_id = str(raw.get('source_note_id') or '').strip() or None
        image_urls = [cls._normalize_asset_url(item) for item in cls._to_list(raw.get('image_urls')) if cls._normalize_asset_url(item)]

        if job_id is not None:
            existing.job_id = job_id
        if source_note_id:
            existing.source_note_id = source_note_id
        existing.source_url = cls._prefer_source_url(existing.source_url, raw.get('source_url'))
        existing.source_kind = str(raw.get('source_kind') or existing.source_kind or 'search').strip() or 'search'
        existing.source_label = str(raw.get('source_label') or existing.source_label or '').strip() or None
        existing.author_name = str(raw.get('author_name') or existing.author_name or '').strip() or None
        existing.author_id = str(raw.get('author_id') or existing.author_id or '').strip() or None
        existing.title = str(raw.get('title') or existing.title or '').strip()[:255]
        existing.body_text = str(raw.get('body_text') or existing.body_text or '').strip()
        existing.cover_image_url = cls._normalize_asset_url(raw.get('cover_image_url') or (image_urls[0] if image_urls else existing.cover_image_url or '')) or None
        existing.image_urls_json = image_urls or cls._to_list(existing.image_urls_json)
        engagement = cls._to_dict(existing.engagement_json)
        for key, value in cls._to_dict(raw.get('engagement')).items():
            if cls._parse_count(value) > 0 or cls._parse_count(engagement.get(key)) <= 0:
                engagement[key] = value
        existing.engagement_json = engagement
        existing.tags_json = [str(item).strip() for item in cls._to_list(raw.get('tags')) if str(item).strip()] or cls._to_list(existing.tags_json)
        existing.source_meta_json = cls._merge_source_meta(
            cls._to_dict(existing.source_meta_json),
            cls._to_dict(raw.get('source_meta')),
            existing.source_label,
        )
        if cls._to_list(raw.get('comment_preview')):
            source_meta = cls._to_dict(existing.source_meta_json)
            source_meta['comment_preview'] = cls._to_list(raw.get('comment_preview'))
            existing.source_meta_json = source_meta
        if raw.get('raw_payload'):
            existing.raw_payload_json = cls._to_dict(raw.get('raw_payload'))
        existing.heat_score = cls._compute_heat_score(
            {
                **cls.serialize_note(existing),
                'image_urls': image_urls or cls._to_list(existing.image_urls_json),
                'engagement': cls._to_dict(raw.get('engagement')) or cls._to_dict(existing.engagement_json),
                'body_text': str(raw.get('body_text') or existing.body_text or '').strip(),
                'published_at': raw.get('published_at') or existing.published_at,
            }
        )
        existing.content_hash = cls._content_hash(
            {
                'source_note_id': source_note_id or existing.source_note_id,
                'title': existing.title or '',
                'body_text': existing.body_text or '',
                'author_id': existing.author_id or '',
            }
        )
        published_at = cls._parse_datetime(raw.get('published_at'))
        if published_at:
            existing.published_at = published_at
        existing.status = 'imported' if existing.imported_reference_id else 'harvested'

    @classmethod
    def _apply_hotspot_to_reference(cls, reference: ContentReferenceNote, hotspot: ContentHotspotNote) -> None:
        source_meta = cls._to_dict(hotspot.source_meta_json)
        raw_payload = cls._to_dict(hotspot.raw_payload_json)
        comment_preview = cls._to_list(source_meta.get('comment_preview') or raw_payload.get('comment_preview'))
        hotspot_images = cls._to_list(hotspot.image_urls_json)
        hotspot_engagement = cls._to_dict(hotspot.engagement_json)
        hotspot_tags = cls._to_list(hotspot.tags_json)
        existing_raw = cls._to_dict(reference.raw_payload_json)
        existing_meta = cls._to_dict(existing_raw.get('source_meta'))
        existing_payload = cls._to_dict(existing_raw.get('raw_payload'))
        existing_comments = cls._to_list(existing_raw.get('comment_preview') or existing_meta.get('comment_preview') or existing_payload.get('comment_preview'))

        if str(hotspot.author_name or '').strip():
            reference.author_name = hotspot.author_name
        if str(hotspot.author_id or '').strip():
            reference.author_id = hotspot.author_id
        if str(hotspot.title or '').strip():
            reference.title = hotspot.title or ''
        if str(hotspot.body_text or '').strip():
            reference.body_text = hotspot.body_text or ''
        if str(hotspot.cover_image_url or '').strip():
            reference.cover_image_url = hotspot.cover_image_url
        if hotspot_images:
            reference.image_urls_json = hotspot_images
        engagement = cls._to_dict(reference.engagement_json)
        for key, value in hotspot_engagement.items():
            if cls._parse_count(value) > 0 or cls._parse_count(engagement.get(key)) <= 0:
                engagement[key] = value
        reference.engagement_json = engagement
        if hotspot_tags:
            reference.tags_json = hotspot_tags
        final_comments = comment_preview or existing_comments
        reference.raw_payload_json = {
            'hotspot_id': hotspot.id,
            'source_meta': {**existing_meta, **source_meta},
            'raw_payload': raw_payload or existing_payload,
        }
        if final_comments:
            reference.raw_payload_json['comment_preview'] = final_comments
        has_detail = bool(str(reference.body_text or '').strip() or cls._to_list(reference.image_urls_json) or str(reference.author_name or '').strip())
        reference.fetch_status = 'fetched' if has_detail else (reference.fetch_status or 'placeholder')
        if has_detail:
            reference.fetch_error = None

    @classmethod
    def _note_identity_key(cls, item: dict[str, Any]) -> str:
        source_note_id = str(item.get('source_note_id') or '').strip()
        if source_note_id:
            return f'note:{source_note_id}'
        source_url = str(item.get('source_url') or '').strip()
        if source_url:
            return f'url:{source_url}'
        return f'id:{item.get("id")}'

    @classmethod
    def _note_sort_key(cls, item: dict[str, Any]) -> tuple[int, int, datetime, str]:
        engagement = cls._to_dict(item.get('engagement'))
        comment_count = cls._parse_count(engagement.get('comment_count') or engagement.get('commentCount'))
        heat_score = cls._parse_count(item.get('heat_score'))
        updated_at = cls._parse_datetime(item.get('updated_at')) or cls._parse_datetime(item.get('created_at')) or datetime.min.replace(tzinfo=timezone.utc)
        return comment_count, heat_score, updated_at, str(item.get('id') or '')

    @classmethod
    async def list_project_hotspots(
        cls,
        db: AsyncSession,
        project_id: int,
        limit: int = 300,
        *,
        include_references: bool = True,
    ) -> Optional[dict[str, Any]]:
        project = await db.get(ContentProject, project_id)
        if not project:
            return None
        hotspot_limit = max(1, min(int(limit or 300), 1000))
        notes = (
            await db.execute(
                select(ContentHotspotNote)
                .where(ContentHotspotNote.project_id == project_id)
                .order_by(desc(ContentHotspotNote.heat_score), desc(ContentHotspotNote.updated_at), desc(ContentHotspotNote.id))
                .limit(hotspot_limit)
            )
        ).scalars().all()
        hotspot_items = [cls.serialize_note(item) for item in notes]
        reference_items: list[dict[str, Any]] = []
        if include_references:
            references = (
                await db.execute(
                    select(ContentReferenceNote)
                    .where(ContentReferenceNote.project_id == project_id)
                    .order_by(desc(ContentReferenceNote.updated_at), desc(ContentReferenceNote.created_at), desc(ContentReferenceNote.id))
                    .limit(hotspot_limit)
                )
            ).scalars().all()
            reference_items = [cls.serialize_reference_as_hotspot(item) for item in references]

        merged_by_key: dict[str, dict[str, Any]] = {}
        for item in hotspot_items:
            merged_by_key[cls._note_identity_key(item)] = item
        for item in reference_items:
            key = cls._note_identity_key(item)
            existing = merged_by_key.get(key)
            if existing is None:
                merged_by_key[key] = item
                continue
            if not existing.get('imported_reference_id') and item.get('imported_reference_id'):
                existing['imported_reference_id'] = item.get('imported_reference_id')
            for field in ('author_avatar_url',):
                if not existing.get(field) and item.get(field):
                    existing[field] = item.get(field)
            existing_meta = cls._to_dict(existing.get('source_meta'))
            incoming_meta = cls._to_dict(item.get('source_meta'))
            if incoming_meta:
                existing['source_meta'] = {**incoming_meta, **existing_meta}
            if not cls._to_list(existing.get('comment_preview')) and cls._to_list(item.get('comment_preview')):
                existing['comment_preview'] = cls._to_list(item.get('comment_preview'))

        items = sorted(merged_by_key.values(), key=cls._note_sort_key, reverse=True)[:hotspot_limit]
        jobs = (
            await db.execute(
                select(ContentHotspotJob)
                .where(ContentHotspotJob.project_id == project_id)
                .order_by(desc(ContentHotspotJob.created_at), desc(ContentHotspotJob.id))
                .limit(20)
            )
        ).scalars().all()
        latest_job = jobs[0] if jobs else None
        total_count = await db.scalar(select(func.count()).select_from(ContentHotspotNote).where(ContentHotspotNote.project_id == project_id))
        imported_count = await db.scalar(
            select(func.count()).select_from(ContentHotspotNote).where(
                ContentHotspotNote.project_id == project_id,
                ContentHotspotNote.imported_reference_id.is_not(None),
            )
        )
        reference_count = await db.scalar(select(func.count()).select_from(ContentReferenceNote).where(ContentReferenceNote.project_id == project_id))
        max_heat_score = await db.scalar(
            select(func.max(ContentHotspotNote.heat_score)).where(ContentHotspotNote.project_id == project_id)
        )
        return {
            'project_id': project_id,
            'items': items,
            'jobs': [cls.serialize_job(item) for item in jobs],
            'summary': {
                'total': int(total_count or 0),
                'imported': int(imported_count or 0),
                'references': int(reference_count or 0),
                'displayed': len(items),
                'merged_reference_count': len(reference_items),
                'max_heat_score': int(max_heat_score or 0),
            },
            'defaults': cls._default_queries(
                project,
                ContentHotspotHarvestRequest(project_id=project_id, keywords=[], channels=[]),
            ),
            'available_channels': cls._to_list(cls._to_dict(latest_job.result_summary_json).get('available_channels')) if latest_job else [],
            'last_auth': cls._to_dict(cls._to_dict(latest_job.result_summary_json).get('auth')) if latest_job else {},
            'harvest_accounts': SpiderXHSGateway.configured_accounts(),
        }

    @classmethod
    async def harvest_project_hotspots(cls, db: AsyncSession, payload: ContentHotspotHarvestRequest) -> dict[str, Any]:
        project = await db.get(ContentProject, payload.project_id)
        if not project:
            raise ValueError(f'项目 {payload.project_id} 不存在')

        queries = cls._default_queries(project, payload)
        job = ContentHotspotJob(
            project_id=payload.project_id,
            mode='mixed' if queries['keywords'] and queries['channels'] else ('search' if queries['keywords'] else 'recommend'),
            status='running',
            query_json={
                'keywords': queries['keywords'],
                'channels': queries['channels'],
                'keyword_limit': payload.keyword_limit,
                'channel_limit': payload.channel_limit,
                'sort_type_choice': payload.sort_type_choice,
                'note_time': payload.note_time,
                'force_detail': payload.force_detail,
                'search_strategy': payload.search_strategy,
                'account_keys': cls._clean_lines(payload.account_keys),
            },
        )
        db.add(job)
        await db.commit()
        await db.refresh(job)

        try:
            harvest = await SpiderXHSGateway.harvest_hotspots(
                channels=queries['channels'],
                keywords=queries['keywords'],
                channel_limit=payload.channel_limit,
                keyword_limit=payload.keyword_limit,
                sort_type_choice=payload.sort_type_choice,
                note_time=payload.note_time,
                force_detail=payload.force_detail,
                search_strategy=payload.search_strategy,
                account_keys=cls._clean_lines(payload.account_keys),
            )
            notes = cls._to_list(harvest.get('notes'))
            note_ids = [str(item.get('source_note_id') or '').strip() for item in notes if str(item.get('source_note_id') or '').strip()]
            urls = [str(item.get('source_url') or '').strip() for item in notes if str(item.get('source_url') or '').strip()]
            existing_by_note_id, existing_by_url = await cls._load_existing_notes(db, payload.project_id, note_ids, urls)

            created_count = 0
            updated_count = 0
            saved_items: list[ContentHotspotNote] = []
            for raw in notes:
                source_note_id = str(raw.get('source_note_id') or '').strip() or None
                source_url = str(raw.get('source_url') or '').strip()
                if not source_url:
                    continue
                existing = (existing_by_note_id.get(source_note_id) if source_note_id else None) or existing_by_url.get(source_url)
                if existing is None:
                    existing = ContentHotspotNote(
                        project_id=payload.project_id,
                        source_note_id=source_note_id,
                        source_url=source_url,
                    )
                    db.add(existing)
                    created_count += 1
                else:
                    updated_count += 1

                cls._apply_note_payload(existing, raw, job_id=job.id)
                saved_items.append(existing)
                if source_note_id:
                    existing_by_note_id[source_note_id] = existing
                existing_by_url[source_url] = existing

            await db.commit()
            for item in saved_items:
                await db.refresh(item)

            errors = [str(item).strip() for item in cls._to_list(harvest.get('errors')) if str(item).strip()]
            summary = {
                **cls._to_dict(harvest.get('summary')),
                'created_count': created_count,
                'updated_count': updated_count,
                'saved_count': len(saved_items),
                'errors': errors,
                'available_channels': cls._to_list(harvest.get('available_channels')),
                'auth': cls._to_dict(harvest.get('auth')),
            }
            job.status = 'partial' if errors else 'success'
            job.result_summary_json = summary
            job.completed_at = datetime.now(timezone.utc)
            await db.commit()
            await db.refresh(job)
            ordered_items = sorted(saved_items, key=lambda item: (int(item.heat_score or 0), item.updated_at or item.created_at), reverse=True)
            serialized_items = [cls.serialize_note(item) for item in ordered_items]
            return {
                'job': cls.serialize_job(job),
                'items': serialized_items,
                'summary': summary,
            }
        except Exception as exc:
            job.status = 'failed'
            job.result_summary_json = {'error': str(exc)}
            job.completed_at = datetime.now(timezone.utc)
            await db.commit()
            raise

    @classmethod
    async def hydrate_project_hotspots(cls, db: AsyncSession, project_id: int, hotspot_ids: list[int], *, limit: int = 12) -> dict[str, Any]:
        project = await db.get(ContentProject, project_id)
        if not project:
            raise ValueError(f'项目 {project_id} 不存在')

        if hotspot_ids:
            result = await db.execute(
                select(ContentHotspotNote).where(
                    ContentHotspotNote.project_id == project_id,
                    ContentHotspotNote.id.in_(hotspot_ids),
                )
            )
            hotspots = result.scalars().all()
        else:
            result = await db.execute(
                select(ContentHotspotNote)
                .where(ContentHotspotNote.project_id == project_id)
                .order_by(desc(ContentHotspotNote.updated_at), desc(ContentHotspotNote.id))
                .limit(max(1, min(int(limit or 12), 30)))
            )
            hotspots = result.scalars().all()
        if not hotspots:
            raise ValueError('当前项目还没有可补全的热点')

        payload_notes = [
            {
                'source_kind': item.source_kind,
                'source_label': item.source_label,
                'source_note_id': item.source_note_id,
                'source_url': item.source_url,
                'title': item.title,
                'body_text': item.body_text,
                'cover_image_url': item.cover_image_url,
                'image_urls': cls._to_list(item.image_urls_json),
                'engagement': cls._to_dict(item.engagement_json),
                'source_meta': cls._to_dict(item.source_meta_json),
            }
            for item in hotspots
        ]
        detail_result = await SpiderXHSGateway.hydrate_hotspot_details(notes=payload_notes)
        hydrated_notes = cls._to_list(detail_result.get('notes'))
        by_url = {str(item.get('source_url') or '').strip(): item for item in hydrated_notes if str(item.get('source_url') or '').strip()}
        by_note_id = {
            str(item.get('source_note_id') or '').strip(): item
            for item in hydrated_notes
            if str(item.get('source_note_id') or '').strip()
        }

        updated_items: list[ContentHotspotNote] = []
        for hotspot in hotspots:
            raw = by_url.get(str(hotspot.source_url or '').strip()) or by_note_id.get(str(hotspot.source_note_id or '').strip())
            if not raw:
                continue
            cls._apply_note_payload(hotspot, raw)
            updated_items.append(hotspot)

        synced_reference_count = 0
        imported_items = [item for item in updated_items if item.imported_reference_id]
        if imported_items:
            await cls._materialize_hotspot_images(imported_items)
        reference_ids = [int(item.imported_reference_id) for item in updated_items if item.imported_reference_id]
        if reference_ids:
            references = (
                await db.execute(
                    select(ContentReferenceNote).where(
                        ContentReferenceNote.project_id == project_id,
                        ContentReferenceNote.id.in_(reference_ids),
                    )
                )
            ).scalars().all()
            by_reference_id = {int(item.id): item for item in references}
            for hotspot in updated_items:
                reference = by_reference_id.get(int(hotspot.imported_reference_id or 0))
                if not reference:
                    continue
                cls._apply_hotspot_to_reference(reference, hotspot)
                synced_reference_count += 1

        await db.commit()
        for item in updated_items:
            await db.refresh(item)

        summary = {
            **cls._to_dict(detail_result.get('summary')),
            'updated_count': len(updated_items),
            'synced_reference_count': synced_reference_count,
            'errors': [str(item).strip() for item in cls._to_list(detail_result.get('errors')) if str(item).strip()],
            'auth': cls._to_dict(detail_result.get('auth')),
        }
        serialized_items = [cls.serialize_note(item) for item in updated_items]
        return {
            'items': serialized_items,
            'summary': summary,
        }

    @classmethod
    async def import_hotspots_as_references(cls, db: AsyncSession, payload: ContentHotspotImportRequest) -> dict[str, Any]:
        project = await db.get(ContentProject, payload.project_id)
        if not project:
            from app.services.content_studio_service import ContentStudioService

            project = await ContentStudioService._ensure_default_project(db)
            if not project:
                raise ValueError(f'项目 {payload.project_id} 不存在')
            payload = ContentHotspotImportRequest(project_id=int(project.id), hotspot_ids=payload.hotspot_ids)
        if not project:
            raise ValueError(f'项目 {payload.project_id} 不存在')
        hotspot_ids = [int(item) for item in payload.hotspot_ids if int(item) > 0]
        if not hotspot_ids:
            raise ValueError('请先选择至少一条热点')

        hotspots = (
            await db.execute(
                select(ContentHotspotNote).where(
                    ContentHotspotNote.project_id == payload.project_id,
                    ContentHotspotNote.id.in_(hotspot_ids),
                )
            )
        ).scalars().all()
        if not hotspots:
            raise ValueError('未找到可导入的热点记录')

        if payload.hydrate_missing:
            missing_ids = [int(item.id) for item in hotspots if not cls._note_has_full_detail(item)]
            if missing_ids:
                await cls.hydrate_project_hotspots(
                    db,
                    payload.project_id,
                    missing_ids,
                    limit=len(missing_ids),
                )
                hotspots = (
                    await db.execute(
                        select(ContentHotspotNote).where(
                            ContentHotspotNote.project_id == payload.project_id,
                            ContentHotspotNote.id.in_(hotspot_ids),
                        )
                    )
                ).scalars().all()

        await cls._materialize_hotspot_images(hotspots)

        note_ids = [item.source_note_id for item in hotspots if item.source_note_id]
        urls = [item.source_url for item in hotspots if item.source_url]
        existing_refs = (
            await db.execute(
                select(ContentReferenceNote).where(
                    ContentReferenceNote.project_id == payload.project_id,
                    or_(
                        ContentReferenceNote.source_note_id.in_(note_ids) if note_ids else ContentReferenceNote.id == -1,
                        ContentReferenceNote.source_url.in_(urls) if urls else ContentReferenceNote.id == -1,
                    ),
                )
            )
        ).scalars().all()
        by_note_id = {item.source_note_id: item for item in existing_refs if item.source_note_id}
        by_url = {item.source_url: item for item in existing_refs if item.source_url}

        imported_count = 0
        existing_count = 0
        references: list[ContentReferenceNote] = []
        for hotspot in hotspots:
            reference = (by_note_id.get(hotspot.source_note_id) if hotspot.source_note_id else None) or by_url.get(hotspot.source_url)
            if reference is None:
                reference = ContentReferenceNote(
                    project_id=payload.project_id,
                    source_url=hotspot.source_url,
                    source_note_id=hotspot.source_note_id,
                )
                db.add(reference)
                imported_count += 1
            else:
                existing_count += 1
            cls._apply_hotspot_to_reference(reference, hotspot)
            references.append(reference)

        await db.commit()
        for reference in references:
            await db.refresh(reference)

        reference_by_url = {item.source_url: item for item in references if item.source_url}
        reference_by_note_id = {item.source_note_id: item for item in references if item.source_note_id}
        for hotspot in hotspots:
            reference = (reference_by_note_id.get(hotspot.source_note_id) if hotspot.source_note_id else None) or reference_by_url.get(hotspot.source_url)
            if reference:
                hotspot.imported_reference_id = reference.id
                hotspot.status = 'imported'
        await db.commit()
        for hotspot in hotspots:
            await db.refresh(hotspot)

        return {
            'items': [cls.serialize_note(item) for item in hotspots],
            'summary': {
                'selected_count': len(hotspots),
                'imported_count': imported_count,
                'existing_count': existing_count,
            },
        }

    @classmethod
    async def create_drafts_from_hotspots(cls, db: AsyncSession, payload: ContentHotspotPipelineRequest) -> dict[str, Any]:
        project = await db.get(ContentProject, payload.project_id)
        if not project:
            raise ValueError(f'项目 {payload.project_id} 不存在')

        hotspots = await cls._selected_hotspots(db, payload.project_id, payload.hotspot_ids, payload.top_n)
        if not hotspots:
            raise ValueError('当前项目还没有可用热点，请先采集热点')

        import_result = await cls.import_hotspots_as_references(
            db,
            ContentHotspotImportRequest(
                project_id=payload.project_id,
                hotspot_ids=[int(item.id) for item in hotspots],
            ),
        )
        hotspots = await cls._selected_hotspots(db, payload.project_id, [int(item.id) for item in hotspots], payload.top_n)
        reference_ids = [int(item.imported_reference_id) for item in hotspots if item.imported_reference_id]
        if not reference_ids:
            raise ValueError('热点导入对标库失败，未拿到可用参考笔记')

        aggregate_analysis = await ContentStudioService.aggregate_analysis(db, payload.project_id, reference_ids)
        persona_id = await cls._pick_persona_id(db, payload.project_id, reference_ids)

        brief = await ContentStudioService.generate_brief(
            db,
            ContentBriefGenerateRequest(
                project_id=payload.project_id,
                reference_ids=reference_ids,
                persona_id=persona_id,
                topic=cls._infer_topic(project, hotspots),
                goal=payload.goal or project.goal or '涨粉',
                audience=payload.audience or project.target_audience or '对当前主题感兴趣、想快速拿到结果的人',
                content_type=payload.content_type or '清单',
                tone=payload.tone,
                innovation_strategy=payload.innovation_strategy or '借结构不借内容，借情绪不借案例',
                must_include=cls._infer_must_include(hotspots),
                must_avoid=['照搬原句', '直接复刻原图', '复用原案例和品牌信息'],
                cta_style=payload.cta_style or '收藏',
                evidence_style=payload.evidence_style or '经验',
                length_target=int(payload.length_target or payload.word_limit or 300),
            ),
        )

        draft_bundle = await ContentStudioService.generate_drafts(
            db,
            ContentDraftGenerateRequest(
                project_id=payload.project_id,
                creative_brief_id=int(brief['id']),
                persona_id=persona_id,
                variant_count=payload.variant_count,
                word_limit=payload.word_limit,
                strict_mode=payload.strict_mode,
            ),
        )
        for hotspot in hotspots:
            hotspot.status = 'generated'
        await db.commit()
        for hotspot in hotspots:
            await db.refresh(hotspot)

        persona_payload = None
        if persona_id:
            persona = await db.get(ContentPersona, persona_id)
            if persona:
                persona_payload = ContentStudioService.serialize_persona(persona)

        return {
            'hotspots': [cls.serialize_note(item) for item in hotspots],
            'import_summary': import_result['summary'],
            'analysis': aggregate_analysis,
            'persona': persona_payload,
            'brief': brief,
            'drafts': draft_bundle.get('drafts') or [],
            'provider_status': draft_bundle.get('provider_status'),
            'source': draft_bundle.get('source'),
            'summary': {
                'selected_hotspot_count': len(hotspots),
                'reference_count': len(reference_ids),
                'draft_count': len(draft_bundle.get('drafts') or []),
            },
        }

    @classmethod
    async def run_project_auto_pipeline(cls, db: AsyncSession, project_id: int, *, trigger: str = 'manual') -> dict[str, Any]:
        project = await db.get(ContentProject, project_id)
        if not project:
            raise ValueError(f'项目 {project_id} 不存在')
        auto_config = cls.project_auto_config(project)
        try:
            harvest = await cls.harvest_project_hotspots(
                db,
                ContentHotspotHarvestRequest(
                    project_id=project_id,
                    keywords=auto_config['keywords'],
                    channels=auto_config['channels'],
                    keyword_limit=auto_config['keyword_limit'],
                    channel_limit=auto_config['channel_limit'],
                    sort_type_choice=auto_config['sort_type_choice'],
                    note_time=auto_config['note_time'],
                    force_detail=auto_config['force_detail'],
                    search_strategy=auto_config.get('search_strategy'),
                ),
            )
            hotspot_items = harvest.get('items') or []
            hotspot_ids = [int(item.get('id')) for item in hotspot_items[: auto_config['top_hotspots']] if item.get('id')]
            if not hotspot_ids:
                summary = {'error': '本次自动采集没有拿到可用热点'}
                await cls._record_auto_run(db, project, status='empty', trigger=trigger, summary=summary)
                raise ValueError('本次自动采集没有拿到可用热点')

            pipeline = await cls.create_drafts_from_hotspots(
                db,
                ContentHotspotPipelineRequest(
                    project_id=project_id,
                    hotspot_ids=hotspot_ids,
                    top_n=auto_config['top_hotspots'],
                    variant_count=auto_config['variant_count'],
                    word_limit=auto_config['word_limit'],
                    strict_mode=auto_config['strict_mode'],
                    goal=auto_config['goal'] or project.goal,
                    audience=auto_config['audience'] or project.target_audience,
                    content_type=auto_config['content_type'] or '清单',
                    tone=auto_config['tone'],
                    innovation_strategy=auto_config['innovation_strategy'] or '借结构不借内容，借情绪不借案例',
                    cta_style=auto_config['cta_style'] or '收藏',
                    evidence_style=auto_config['evidence_style'] or '经验',
                    length_target=auto_config['length_target'] or auto_config['word_limit'],
                ),
            )
            run_summary = {
                'harvest': harvest.get('summary') or {},
                'pipeline': pipeline.get('summary') or {},
                'draft_count': len(pipeline.get('drafts') or []),
                'selected_hotspot_ids': hotspot_ids,
            }
            await cls._record_auto_run(db, project, status='success', trigger=trigger, summary=run_summary)
            return {
                'harvest': harvest,
                'pipeline': pipeline,
                'auto_config': auto_config,
                'summary': run_summary,
            }
        except Exception as exc:
            await cls._record_auto_run(db, project, status='failed', trigger=trigger, summary={'error': str(exc)})
            raise
