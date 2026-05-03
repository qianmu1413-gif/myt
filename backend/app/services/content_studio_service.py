from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any, Optional
from uuid import uuid4

from sqlalchemy import desc, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.content_studio import (
    ContentCreativeBrief,
    ContentDraft,
    ContentHotspotNote,
    ContentPlaybook,
    ContentPersona,
    ContentProject,
    ContentReferenceAnalysis,
    ContentReferenceNote,
)
from app.schemas.content_studio import (
    ContentBriefGenerateRequest,
    ContentDraftCoverApplyRequest,
    ContentDraftCoverGenerateRequest,
    ContentDraftImageApplyRequest,
    ContentDraftImageGenerateRequest,
    ContentDraftGenerateRequest,
    ContentDraftUpdateRequest,
    ContentProjectReferenceImageAnalyzeRequest,
    ContentProjectCreate,
    ContentPlaybookSuggestRequest,
    ContentProjectUpdate,
)
from app.schemas.cover import BrandConfig, CoverBrief, CoverProjectCreate, GenerateImagesRequest, RenderRequest, StrategyGenerateRequest
from app.services.content_ai_service import ContentAIService
from app.services.cover_manager import CoverManager
from app.services.content_reference_service import ContentReferenceService
from app.models.cover import CoverAnalysisMode, CoverGeneration, CoverPlatform, CoverReferenceAnalysis as CoverReferenceImageAnalysis


class ContentStudioService:
    @staticmethod
    def _build_client_note_id(project_id: int, draft_id: Optional[int] = None) -> str:
        suffix = draft_id if draft_id is not None else uuid4().hex[:10]
        return f'content-{project_id}-{suffix}-{uuid4().hex[:6]}'[:180]

    @staticmethod
    def _to_dict(value: Any) -> dict[str, Any]:
        return value if isinstance(value, dict) else {}

    @staticmethod
    def _to_list(value: Any) -> list[Any]:
        return value if isinstance(value, list) else []

    @staticmethod
    def _parse_json_object(value: Any) -> dict[str, Any]:
        if isinstance(value, dict):
            return value
        if not value:
            return {}
        if isinstance(value, str):
            try:
                parsed = json.loads(value)
                return parsed if isinstance(parsed, dict) else {}
            except Exception:
                return {}
        return {}

    @classmethod
    def _content_source_project_id(cls, project_id: int) -> str:
        return f'content-project-{project_id}'

    @classmethod
    def _json_safe(cls, value: Any) -> Any:
        if isinstance(value, dict):
            return {str(key): cls._json_safe(item) for key, item in value.items()}
        if isinstance(value, list):
            return [cls._json_safe(item) for item in value]
        if isinstance(value, tuple):
            return [cls._json_safe(item) for item in value]
        if isinstance(value, (datetime, date)):
            return value.isoformat()
        if hasattr(value, 'value'):
            try:
                return value.value
            except Exception:
                return str(value)
        return value

    @classmethod
    def serialize_project(cls, item: ContentProject, stats: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        return {
            'id': item.id,
            'name': item.name,
            'platform': item.platform,
            'status': item.status,
            'track': item.track,
            'target_audience': item.target_audience,
            'goal': item.goal,
            'brand_config': cls._to_dict(item.brand_config_json),
            'strategy_config': cls._to_dict(item.strategy_config_json),
            'stats': stats or {},
            'created_at': item.created_at,
            'updated_at': item.updated_at,
        }

    @classmethod
    def serialize_reference(cls, item: ContentReferenceNote) -> dict[str, Any]:
        return {
            'id': item.id,
            'project_id': item.project_id,
            'source_url': item.source_url,
            'source_note_id': item.source_note_id,
            'author_name': item.author_name,
            'author_id': item.author_id,
            'title': item.title or '',
            'body_text': item.body_text or '',
            'cover_image_url': item.cover_image_url,
            'image_urls': cls._to_list(item.image_urls_json),
            'engagement': cls._to_dict(item.engagement_json),
            'tags': cls._to_list(item.tags_json),
            'fetch_status': item.fetch_status or 'fetched',
            'fetch_error': item.fetch_error,
            'created_at': item.created_at,
            'updated_at': item.updated_at,
        }

    @classmethod
    def serialize_analysis(cls, item: ContentReferenceAnalysis) -> dict[str, Any]:
        return {
            'id': item.id,
            'project_id': item.project_id,
            'reference_note_id': item.reference_note_id,
            'analysis_type': item.analysis_type,
            'summary': item.summary,
            'analysis': cls._to_dict(item.analysis_json),
            'created_at': item.created_at,
        }

    @classmethod
    def serialize_persona(cls, item: ContentPersona) -> dict[str, Any]:
        return {
            'id': item.id,
            'project_id': item.project_id,
            'name': item.name,
            'tone': item.tone,
            'keywords': cls._to_list(item.keywords_json),
            'emoji_density': item.emoji_density,
            'structure': item.structure,
            'prompt_text': item.prompt_text,
            'source_type': item.source_type,
            'source_reference_id': item.source_reference_id,
            'is_shared': bool(item.is_shared),
            'created_at': item.created_at,
            'updated_at': item.updated_at,
        }

    @classmethod
    def serialize_brief(cls, item: ContentCreativeBrief) -> dict[str, Any]:
        return {
            'id': item.id,
            'project_id': item.project_id,
            'name': item.name,
            'selected_reference_ids': cls._to_list(item.selected_reference_ids_json),
            'persona_id': item.persona_id,
            'brief': cls._to_dict(item.brief_json),
            'created_at': item.created_at,
            'updated_at': item.updated_at,
        }

    @classmethod
    def serialize_draft(cls, item: ContentDraft) -> dict[str, Any]:
        return {
            'id': item.id,
            'project_id': item.project_id,
            'creative_brief_id': item.creative_brief_id,
            'persona_id': item.persona_id,
            'client_note_id': item.client_note_id,
            'title': item.title or '',
            'body_text': item.body_text or '',
            'topics': cls._to_list(item.topics_json),
            'cover_image_url': item.cover_image_url,
            'image_urls': cls._to_list(item.image_urls_json),
            'cover_generation_meta': cls._to_dict(item.cover_generation_meta_json),
            'image_generation_meta': cls._to_dict(item.image_generation_meta_json),
            'status': item.status or 'draft',
            'source_type': item.source_type or 'ai',
            'version_no': int(item.version_no or 1),
            'folder': item.folder,
            'dispatch_status': item.dispatch_status,
            'dispatch_account_id': item.dispatch_account_id,
            'dispatch_account_name': item.dispatch_account_name,
            'dispatch_error': item.dispatch_error,
            'note_link': item.note_link,
            'created_at': item.created_at,
            'updated_at': item.updated_at,
        }

    @classmethod
    def serialize_playbook(cls, item: ContentPlaybook) -> dict[str, Any]:
        return {
            'id': item.id,
            'project_id': item.project_id,
            'name': item.name,
            'source_type': item.source_type,
            'source_project_id': item.source_project_id,
            'source_draft_id': item.source_draft_id,
            'persona_id': item.persona_id,
            'brief_template': cls._to_dict(item.brief_template_json),
            'cover_template': cls._to_dict(item.cover_template_json),
            'image_template': cls._to_dict(item.image_template_json),
            'prompt_template': cls._to_dict(item.prompt_template_json),
            'review_summary': cls._to_dict(item.review_summary_json),
            'is_shared': bool(item.is_shared),
            'usage_count': int(item.usage_count or 0),
            'created_at': item.created_at,
            'updated_at': item.updated_at,
        }

    @classmethod
    def serialize_cover_analysis(cls, item: CoverReferenceImageAnalysis) -> dict[str, Any]:
        return CoverManager.serialize_analysis(item)

    @classmethod
    async def _resolve_cover_project_id(cls, db: AsyncSession, project: ContentProject) -> Optional[int]:
        strategy_config = cls._to_dict(project.strategy_config_json)
        cover_project_id = strategy_config.get('cover_project_id')
        if cover_project_id in (None, ''):
            return None
        try:
            cover_project = await CoverManager.get_project(db, int(cover_project_id))
            return int(cover_project['id']) if isinstance(cover_project, dict) else int(cover_project_id) if cover_project else None
        except Exception:
            return None

    @classmethod
    async def _cover_workspace_snapshot(cls, db: AsyncSession, project: ContentProject) -> dict[str, Any]:
        cover_project_id = await cls._resolve_cover_project_id(db, project)
        if not cover_project_id:
            return {'cover_project_id': None, 'cover_analyses': [], 'cover_generations': []}

        analyses = (await db.execute(
            select(CoverReferenceImageAnalysis)
            .where(CoverReferenceImageAnalysis.project_id == cover_project_id)
            .order_by(desc(CoverReferenceImageAnalysis.created_at), desc(CoverReferenceImageAnalysis.id))
            .limit(20)
        )).scalars().all()
        generations = (await db.execute(
            select(CoverGeneration)
            .where(CoverGeneration.project_id == cover_project_id)
            .order_by(desc(CoverGeneration.created_at), desc(CoverGeneration.id))
            .limit(20)
        )).scalars().all()
        return {
            'cover_project_id': cover_project_id,
            'cover_analyses': [cls.serialize_cover_analysis(item) for item in analyses],
            'cover_generations': [await CoverManager.serialize_generation(db, item) for item in generations],
        }

    @classmethod
    async def _project_stats(cls, db: AsyncSession, project_id: int) -> dict[str, Any]:
        refs = await db.scalar(select(func.count()).select_from(ContentReferenceNote).where(ContentReferenceNote.project_id == project_id))
        drafts = await db.scalar(select(func.count()).select_from(ContentDraft).where(ContentDraft.project_id == project_id))
        hotspots = await db.scalar(select(func.count()).select_from(ContentHotspotNote).where(ContentHotspotNote.project_id == project_id))
        published = await db.scalar(
            select(func.count()).select_from(ContentDraft).where(
                ContentDraft.project_id == project_id,
                ContentDraft.dispatch_status == 'published',
            )
        )
        return {
            'hotspot_count': int(hotspots or 0),
            'reference_count': int(refs or 0),
            'draft_count': int(drafts or 0),
            'published_count': int(published or 0),
        }

    @classmethod
    def _serialize_dispatch_row(cls, row: dict[str, Any]) -> dict[str, Any]:
        return {
            'client_note_id': row.get('client_note_id'),
            'source_project_id': row.get('source_project_id'),
            'source_project_name': row.get('source_project_name'),
            'account_id': row.get('account_id'),
            'account_name': row.get('account_name'),
            'title': row.get('title'),
            'batch_id': row.get('batch_id'),
            'status': str(row.get('status') or 'queued').lower(),
            'attempt_count': int(row.get('attempt_count') or 1),
            'note_link': row.get('note_link'),
            'error_message': row.get('error_message'),
            'payload': cls._parse_json_object(row.get('payload')),
            'published_at': row.get('published_at'),
            'created_at': row.get('created_at'),
            'updated_at': row.get('updated_at'),
        }

    @classmethod
    async def _project_dispatch_snapshot(cls, db: AsyncSession, project_id: int, limit: int = 30) -> dict[str, Any]:
        source_project_id = cls._content_source_project_id(project_id)
        rows = (
            await db.execute(
                text(
                    """
                    SELECT client_note_id, source_project_id, source_project_name, account_id, account_name,
                           title, batch_id, status, attempt_count, note_link, error_message, payload,
                           published_at, created_at, updated_at
                    FROM note_publish_dispatches
                    WHERE source_project_id = :source_project_id
                    ORDER BY updated_at DESC, created_at DESC
                    LIMIT :limit
                    """
                ),
                {
                    'source_project_id': source_project_id,
                    'limit': max(1, min(int(limit or 30), 100)),
                },
            )
        ).mappings().all()
        items = [cls._serialize_dispatch_row(dict(row)) for row in rows]
        summary_row = (
            await db.execute(
                text(
                    """
                    SELECT
                        COUNT(*) AS total_count,
                        SUM(CASE WHEN LOWER(status) = 'queued' THEN 1 ELSE 0 END) AS queued_count,
                        SUM(CASE WHEN LOWER(status) = 'publishing' THEN 1 ELSE 0 END) AS publishing_count,
                        SUM(CASE WHEN LOWER(status) = 'published' THEN 1 ELSE 0 END) AS published_count,
                        SUM(CASE WHEN LOWER(status) = 'failed' THEN 1 ELSE 0 END) AS failed_count
                    FROM note_publish_dispatches
                    WHERE source_project_id = :source_project_id
                    """
                ),
                {'source_project_id': source_project_id},
            )
        ).mappings().first()
        return {
            'items': items,
            'summary': {
                'total': int((summary_row or {}).get('total_count') or 0),
                'queued': int((summary_row or {}).get('queued_count') or 0),
                'publishing': int((summary_row or {}).get('publishing_count') or 0),
                'published': int((summary_row or {}).get('published_count') or 0),
                'failed': int((summary_row or {}).get('failed_count') or 0),
            },
        }

    @classmethod
    async def bootstrap(cls, db: AsyncSession) -> dict[str, Any]:
        projects = (await db.execute(select(ContentProject).order_by(desc(ContentProject.updated_at), desc(ContentProject.id)).limit(50))).scalars().all()
        project_cards = []
        for item in projects:
            project_cards.append(cls.serialize_project(item, await cls._project_stats(db, item.id)))
        personas = (await db.execute(
            select(ContentPersona).where(ContentPersona.is_shared.is_(True)).order_by(desc(ContentPersona.updated_at), desc(ContentPersona.id)).limit(20)
        )).scalars().all()
        playbooks = (await db.execute(
            select(ContentPlaybook).where(ContentPlaybook.is_shared.is_(True)).order_by(desc(ContentPlaybook.updated_at), desc(ContentPlaybook.id)).limit(20)
        )).scalars().all()
        drafts = (await db.execute(select(ContentDraft).order_by(desc(ContentDraft.updated_at), desc(ContentDraft.id)).limit(20))).scalars().all()
        return {
            'projects': project_cards,
            'shared_personas': [cls.serialize_persona(item) for item in personas],
            'shared_playbooks': [cls.serialize_playbook(item) for item in playbooks],
            'recent_drafts': [cls.serialize_draft(item) for item in drafts],
            'defaults': {
                'variant_count': 3,
                'word_limit': 300,
                'strict_mode': True,
            },
        }

    @classmethod
    async def create_project(cls, db: AsyncSession, payload: ContentProjectCreate) -> dict[str, Any]:
        item = ContentProject(
            name=payload.name.strip(),
            platform=payload.platform.strip() or 'xiaohongshu',
            track=payload.track,
            target_audience=payload.target_audience,
            goal=payload.goal,
            brand_config_json=payload.brand_config,
            strategy_config_json=payload.strategy_config,
        )
        db.add(item)
        await db.commit()
        await db.refresh(item)
        return cls.serialize_project(item, {'reference_count': 0, 'draft_count': 0, 'published_count': 0})

    @classmethod
    async def list_projects(cls, db: AsyncSession) -> list[dict[str, Any]]:
        projects = (await db.execute(select(ContentProject).order_by(desc(ContentProject.updated_at), desc(ContentProject.id)))).scalars().all()
        items = []
        for project in projects:
            items.append(cls.serialize_project(project, await cls._project_stats(db, project.id)))
        return items

    @classmethod
    async def get_project(cls, db: AsyncSession, project_id: int) -> Optional[ContentProject]:
        return await db.get(ContentProject, project_id)

    @classmethod
    async def update_project(cls, db: AsyncSession, project_id: int, payload: ContentProjectUpdate) -> Optional[dict[str, Any]]:
        project = await cls.get_project(db, project_id)
        if not project:
            return None
        for field in ['name', 'status', 'track', 'target_audience', 'goal']:
            value = getattr(payload, field)
            if value is not None:
                setattr(project, field, value)
        if payload.brand_config is not None:
            project.brand_config_json = payload.brand_config
        if payload.strategy_config is not None:
            project.strategy_config_json = payload.strategy_config
        await db.commit()
        await db.refresh(project)
        return cls.serialize_project(project, await cls._project_stats(db, project.id))

    @classmethod
    async def project_workspace(cls, db: AsyncSession, project_id: int) -> Optional[dict[str, Any]]:
        project = await cls.get_project(db, project_id)
        if not project:
            return None
        references = (await db.execute(
            select(ContentReferenceNote).where(ContentReferenceNote.project_id == project_id).order_by(desc(ContentReferenceNote.created_at), desc(ContentReferenceNote.id))
        )).scalars().all()
        analyses = (await db.execute(
            select(ContentReferenceAnalysis).where(ContentReferenceAnalysis.project_id == project_id).order_by(desc(ContentReferenceAnalysis.created_at), desc(ContentReferenceAnalysis.id)).limit(50)
        )).scalars().all()
        personas = (await db.execute(
            select(ContentPersona).where((ContentPersona.project_id == project_id) | (ContentPersona.is_shared.is_(True))).order_by(desc(ContentPersona.updated_at), desc(ContentPersona.id))
        )).scalars().all()
        briefs = (await db.execute(
            select(ContentCreativeBrief).where(ContentCreativeBrief.project_id == project_id).order_by(desc(ContentCreativeBrief.updated_at), desc(ContentCreativeBrief.id)).limit(20)
        )).scalars().all()
        drafts = (await db.execute(
            select(ContentDraft).where(ContentDraft.project_id == project_id).order_by(desc(ContentDraft.updated_at), desc(ContentDraft.id)).limit(100)
        )).scalars().all()
        playbooks = (await db.execute(
            select(ContentPlaybook)
            .where((ContentPlaybook.project_id == project_id) | (ContentPlaybook.is_shared.is_(True)))
            .order_by(desc(ContentPlaybook.updated_at), desc(ContentPlaybook.id))
            .limit(50)
        )).scalars().all()
        dispatch_snapshot = await cls._project_dispatch_snapshot(db, project_id)
        cover_snapshot = await cls._cover_workspace_snapshot(db, project)
        return {
            'project': cls.serialize_project(project, await cls._project_stats(db, project_id)),
            'references': [cls.serialize_reference(item) for item in references],
            'analyses': [cls.serialize_analysis(item) for item in analyses],
            'personas': [cls.serialize_persona(item) for item in personas],
            'briefs': [cls.serialize_brief(item) for item in briefs],
            'drafts': [cls.serialize_draft(item) for item in drafts],
            'playbooks': [cls.serialize_playbook(item) for item in playbooks],
            'dispatches': dispatch_snapshot['items'],
            'dispatch_summary': dispatch_snapshot['summary'],
            'cover_project_id': cover_snapshot['cover_project_id'],
            'cover_analyses': cover_snapshot['cover_analyses'],
            'cover_generations': cover_snapshot['cover_generations'],
        }

    @classmethod
    async def import_references(cls, db: AsyncSession, project_id: int, raw_text: str) -> dict[str, Any]:
        result = await ContentReferenceService.import_references(db, project_id, raw_text)
        return {
            'items': [cls.serialize_reference(item) for item in result['items']],
            'summary': result['summary'],
        }

    @classmethod
    async def analyze_reference(cls, db: AsyncSession, reference_id: int) -> Optional[dict[str, Any]]:
        note = await db.get(ContentReferenceNote, reference_id)
        if not note:
            return None
        result = await ContentAIService.analyze_reference(note)
        analysis = ContentReferenceAnalysis(
            project_id=note.project_id,
            reference_note_id=note.id,
            analysis_type='single',
            summary=result['summary'],
            analysis_json={
                **(result['analysis'] or {}),
                'provider_status': result['provider_status'],
                'source': result['source'],
            },
        )
        db.add(analysis)
        await db.commit()
        await db.refresh(analysis)
        return cls.serialize_analysis(analysis)

    @classmethod
    async def aggregate_analysis(cls, db: AsyncSession, project_id: int, reference_ids: list[int]) -> dict[str, Any]:
        if not reference_ids:
            return {'analysis': None, 'summary': '未选择对标'}
        references = (await db.execute(
            select(ContentReferenceNote).where(
                ContentReferenceNote.project_id == project_id,
                ContentReferenceNote.id.in_(reference_ids),
            )
        )).scalars().all()
        result = await ContentAIService.aggregate_reference_analyses(references)
        analysis = ContentReferenceAnalysis(
            project_id=project_id,
            reference_note_id=None,
            analysis_type='aggregate',
            summary=result['summary'],
            analysis_json={
                **(result['analysis'] or {}),
                'provider_status': result['provider_status'],
                'source': result['source'],
                'selected_reference_ids': reference_ids,
            },
        )
        db.add(analysis)
        await db.commit()
        await db.refresh(analysis)
        return cls.serialize_analysis(analysis)

    @classmethod
    async def extract_persona(cls, db: AsyncSession, project_id: int, reference_ids: list[int], name: Optional[str], is_shared: bool) -> dict[str, Any]:
        references = (await db.execute(
            select(ContentReferenceNote).where(
                ContentReferenceNote.project_id == project_id,
                ContentReferenceNote.id.in_(reference_ids),
            )
        )).scalars().all()
        result = await ContentAIService.extract_persona(references, name=name)
        persona_payload = result['persona'] or {}
        persona = ContentPersona(
            project_id=None if is_shared else project_id,
            name=str(persona_payload.get('name') or name or 'AI提取人设').strip(),
            tone=str(persona_payload.get('tone') or '亲和经验型').strip(),
            keywords_json=persona_payload.get('keywords') or [],
            emoji_density=persona_payload.get('emoji_density') or None,
            structure=persona_payload.get('structure') or None,
            prompt_text=persona_payload.get('prompt_text') or None,
            source_type='extracted',
            source_reference_id=reference_ids[0] if reference_ids else None,
            is_shared=is_shared,
        )
        db.add(persona)
        await db.commit()
        await db.refresh(persona)
        serialized = cls.serialize_persona(persona)
        serialized['provider_status'] = result['provider_status']
        serialized['source'] = result['source']
        return serialized

    @classmethod
    async def generate_brief(cls, db: AsyncSession, payload: ContentBriefGenerateRequest) -> dict[str, Any]:
        references = (await db.execute(
            select(ContentReferenceNote).where(
                ContentReferenceNote.project_id == payload.project_id,
                ContentReferenceNote.id.in_(payload.reference_ids),
            )
        )).scalars().all()
        persona = await db.get(ContentPersona, payload.persona_id) if payload.persona_id else None
        result = await ContentAIService.build_creative_brief(references, persona, payload.model_dump())
        brief_payload = result['brief'] or {}
        brief = ContentCreativeBrief(
            project_id=payload.project_id,
            name=(payload.name or str(brief_payload.get('topic') or '未命名简报')).strip()[:120] or '未命名简报',
            selected_reference_ids_json=payload.reference_ids,
            persona_id=payload.persona_id,
            brief_json={
                **brief_payload,
                'provider_status': result['provider_status'],
                'source': result['source'],
            },
        )
        db.add(brief)
        await db.commit()
        await db.refresh(brief)
        return cls.serialize_brief(brief)

    @classmethod
    async def generate_drafts(cls, db: AsyncSession, payload: ContentDraftGenerateRequest) -> dict[str, Any]:
        brief = await db.get(ContentCreativeBrief, payload.creative_brief_id)
        if not brief:
            raise ValueError(f'简报 {payload.creative_brief_id} 不存在')
        persona_id = payload.persona_id or brief.persona_id
        persona = await db.get(ContentPersona, persona_id) if persona_id else None
        reference_ids = cls._to_list(brief.selected_reference_ids_json)
        references = []
        if reference_ids:
            references = (await db.execute(
                select(ContentReferenceNote).where(
                    ContentReferenceNote.project_id == payload.project_id,
                    ContentReferenceNote.id.in_(reference_ids),
                )
            )).scalars().all()
        result = await ContentAIService.generate_drafts(
            cls._to_dict(brief.brief_json),
            persona,
            references,
            payload.variant_count,
            payload.word_limit,
            payload.strict_mode,
        )
        draft_items: list[ContentDraft] = []
        for item in result['drafts']:
            draft = ContentDraft(
                project_id=payload.project_id,
                creative_brief_id=brief.id,
                persona_id=persona_id,
                client_note_id=cls._build_client_note_id(payload.project_id),
                title=str(item.get('title') or '').strip()[:255],
                body_text=str(item.get('body') or '').strip(),
                topics_json=item.get('topics') or [],
                image_urls_json=[],
                status='draft',
                source_type='ai',
                version_no=1,
            )
            db.add(draft)
            draft_items.append(draft)
        await db.commit()
        for item in draft_items:
            await db.refresh(item)
        return {
            'drafts': [cls.serialize_draft(item) for item in draft_items],
            'provider_status': result['provider_status'],
            'source': result['source'],
        }

    @classmethod
    async def update_draft(cls, db: AsyncSession, draft_id: int, payload: ContentDraftUpdateRequest) -> Optional[dict[str, Any]]:
        draft = await db.get(ContentDraft, draft_id)
        if not draft:
            return None
        if payload.title is not None:
            draft.title = payload.title
        if payload.body_text is not None:
            draft.body_text = payload.body_text
        if payload.topics is not None:
            draft.topics_json = payload.topics
        if payload.cover_image_url is not None:
            draft.cover_image_url = payload.cover_image_url
        if payload.image_urls is not None:
            draft.image_urls_json = payload.image_urls
        if payload.folder is not None:
            draft.folder = payload.folder
        if payload.status is not None:
            draft.status = payload.status
        draft.version_no = int(draft.version_no or 1) + 1
        await db.commit()
        await db.refresh(draft)
        return cls.serialize_draft(draft)

    @classmethod
    async def duplicate_draft(cls, db: AsyncSession, draft_id: int, folder: Optional[str] = None) -> Optional[dict[str, Any]]:
        draft = await db.get(ContentDraft, draft_id)
        if not draft:
            return None
        duplicated = ContentDraft(
            project_id=draft.project_id,
            creative_brief_id=draft.creative_brief_id,
            persona_id=draft.persona_id,
            client_note_id=cls._build_client_note_id(draft.project_id),
            title=draft.title,
            body_text=draft.body_text,
            topics_json=cls._to_list(draft.topics_json),
            cover_image_url=draft.cover_image_url,
            image_urls_json=cls._to_list(draft.image_urls_json),
            cover_generation_meta_json=cls._to_dict(draft.cover_generation_meta_json),
            image_generation_meta_json=cls._to_dict(draft.image_generation_meta_json),
            status='draft',
            source_type='duplicate',
            version_no=1,
            folder=folder if folder is not None else draft.folder,
        )
        db.add(duplicated)
        await db.commit()
        await db.refresh(duplicated)
        return cls.serialize_draft(duplicated)

    @classmethod
    async def sync_draft_dispatch_status(cls, db: AsyncSession, draft_id: int) -> Optional[dict[str, Any]]:
        draft = await db.get(ContentDraft, draft_id)
        if not draft:
            return None
        row = (
            await db.execute(
                text(
                    """
                    SELECT client_note_id, account_id, account_name, status, note_link, error_message, updated_at
                    FROM note_publish_dispatches
                    WHERE client_note_id = :client_note_id
                    """
                ),
                {'client_note_id': draft.client_note_id},
            )
        ).mappings().first()
        if row:
            draft.dispatch_status = str(row.get('status') or '').lower() or None
            draft.dispatch_account_id = row.get('account_id')
            draft.dispatch_account_name = row.get('account_name')
            draft.dispatch_error = row.get('error_message')
            draft.note_link = row.get('note_link')
            if draft.dispatch_status == 'published':
                draft.status = 'published'
            elif draft.dispatch_status in {'queued', 'publishing'}:
                draft.status = 'dispatched'
            elif draft.dispatch_status == 'failed':
                draft.status = 'failed'
            await db.commit()
            await db.refresh(draft)
        return cls.serialize_draft(draft)

    @classmethod
    async def _ensure_cover_project(
        cls,
        db: AsyncSession,
        project: ContentProject,
        brief: Optional[ContentCreativeBrief] = None,
    ) -> dict[str, Any]:
        strategy_config = cls._to_dict(project.strategy_config_json)
        cover_project_id = strategy_config.get('cover_project_id')
        existing_cover_project = None
        if cover_project_id not in (None, ''):
            try:
                existing_cover_project = await CoverManager.get_project(db, int(cover_project_id))
            except Exception:
                existing_cover_project = None
        if existing_cover_project:
            return CoverManager.serialize_project(existing_cover_project)

        brief_payload = cls._to_dict(brief.brief_json) if brief else {}
        brand_config = cls._to_dict(project.brand_config_json)
        cover_project = await CoverManager.create_project(
            db,
            CoverProjectCreate(
                name=f'{project.name} 封面工坊',
                platform='xiaohongshu',
                brief=CoverBrief(
                    topic=str(brief_payload.get('topic') or project.track or project.name).strip()[:120] or project.name,
                    audience=brief_payload.get('audience') or project.target_audience,
                    benefit=brief_payload.get('goal') or project.goal,
                    content_type=brief_payload.get('content_type') or '图文',
                    track=project.track,
                    mood=brief_payload.get('tone') or '高点击',
                    headline_style='爆款混合型',
                    visual_style='干净高点击社媒封面',
                    whitespace_preference='left_top',
                ),
                brand_config=BrandConfig(
                    brand_colors=cls._to_list(brand_config.get('brand_colors')),
                    logo_url=brand_config.get('logo_url'),
                    fixed_badges=cls._to_list(brand_config.get('fixed_badges')),
                    slogan=brand_config.get('slogan'),
                    preferred_font=brand_config.get('preferred_font'),
                ),
                status='active',
            ),
        )
        strategy_config = dict(strategy_config)
        strategy_config['cover_project_id'] = cover_project['id']
        project.strategy_config_json = strategy_config
        await db.commit()
        await db.refresh(project)
        return cover_project

    @classmethod
    async def analyze_project_reference_image(
        cls,
        db: AsyncSession,
        project_id: int,
        *,
        image_filename: str,
        image_bytes: bytes,
        content_type: Optional[str],
        payload: ContentProjectReferenceImageAnalyzeRequest,
    ) -> Optional[dict[str, Any]]:
        project = await cls.get_project(db, project_id)
        if not project:
            return None
        cover_project = await cls._ensure_cover_project(db, project)
        analysis = await CoverManager.analyze_reference_image(
            db,
            image_filename=image_filename,
            image_bytes=image_bytes,
            content_type=content_type,
            mode=CoverAnalysisMode(str(payload.mode or 'inspired')),
            focus=payload.focus or [],
            platform=CoverPlatform.XIAOHONGSHU,
            user_notes=payload.notes,
            project_id=int(cover_project['id']),
        )
        return {
            'cover_project': cover_project,
            'analysis': cls._json_safe(analysis),
        }

    @classmethod
    def _title_pattern_key(cls, title: str) -> str:
        text = str(title or '').strip()
        if not text:
            return 'unknown'
        if any(mark in text for mark in ['？', '?', '吗', '为什么']):
            return 'question'
        if any(mark in text.lower() for mark in ['vs', '对比', '区别', '差在哪']):
            return 'comparison'
        if any(mark in text for mark in ['避坑', '千万', '不要', '别再']):
            return 'warning'
        if any(ch.isdigit() for ch in text):
            return 'number'
        if any(mark in text for mark in ['清单', '合集', '步骤', '方法', '模板']):
            return 'list'
        return 'benefit'

    @classmethod
    async def suggest_project_playbook(
        cls,
        db: AsyncSession,
        project_id: int,
        payload: ContentPlaybookSuggestRequest,
    ) -> Optional[dict[str, Any]]:
        project = await cls.get_project(db, project_id)
        if not project:
            return None

        review = await cls.project_review(db, project_id)
        if review is None:
            return None

        latest_brief = (
            await db.execute(
                select(ContentCreativeBrief)
                .where(ContentCreativeBrief.project_id == project_id)
                .order_by(desc(ContentCreativeBrief.updated_at), desc(ContentCreativeBrief.id))
                .limit(1)
            )
        ).scalar_one_or_none()
        latest_draft = (
            await db.execute(
                select(ContentDraft)
                .where(ContentDraft.project_id == project_id)
                .order_by(desc(ContentDraft.updated_at), desc(ContentDraft.id))
                .limit(1)
            )
        ).scalar_one_or_none()

        brief_payload = cls._to_dict(latest_brief.brief_json) if latest_brief else {}
        draft_payload = cls.serialize_draft(latest_draft) if latest_draft else {}
        title_pattern_breakdown = cls._to_dict(review.get('title_pattern_breakdown'))
        dominant_title_pattern = next(iter(sorted(title_pattern_breakdown.items(), key=lambda item: (-item[1], item[0]))), ['benefit', 0])[0]
        top_topics = [str(item.get('topic') or '').strip() for item in cls._to_list(review.get('top_topics')) if str(item.get('topic') or '').strip()][:5]

        playbook_name = str(payload.name or f"{project.name} 模板").strip()[:120] or f"{project.name} 模板"
        playbook = ContentPlaybook(
            project_id=None if payload.is_shared else project_id,
            name=playbook_name,
            source_type='review',
            source_project_id=project_id,
            source_draft_id=latest_draft.id if latest_draft else None,
            persona_id=latest_brief.persona_id if latest_brief else (latest_draft.persona_id if latest_draft else None),
            brief_template_json={
                'topic': brief_payload.get('topic') or project.track or project.name,
                'goal': brief_payload.get('goal') or project.goal,
                'audience': brief_payload.get('audience') or project.target_audience,
                'content_type': brief_payload.get('content_type') or '清单',
                'tone': brief_payload.get('tone') or '可信、有点击欲',
                'innovation_strategy': brief_payload.get('innovation_strategy') or '借结构不借内容，借情绪不借案例',
                'cta_style': brief_payload.get('cta_style') or '收藏',
                'evidence_style': brief_payload.get('evidence_style') or '经验',
                'must_include': cls._to_list(brief_payload.get('must_include')) or top_topics,
                'must_avoid': cls._to_list(brief_payload.get('must_avoid')),
                'length_target': int(brief_payload.get('length_target') or 300),
            },
            cover_template_json={
                'title_pattern': dominant_title_pattern,
                'title_override': draft_payload.get('title') or '',
                'visual_preference': cls._to_dict(draft_payload.get('cover_generation_meta')).get('strategy', {}).get('visual_strategy', {}).get('visual_style') or '高点击社媒封面',
                'preferred_headline_style': dominant_title_pattern,
                'benefit': brief_payload.get('goal') or project.goal or '提升点击与收藏',
                'badges': [project.track or '', brief_payload.get('content_type') or '图文', brief_payload.get('cta_style') or '收藏'],
                'aspect_ratio': '3:4',
                'style_strength': 'medium',
            },
            image_template_json={
                'visual_preference': '真实清爽、步骤感强',
                'scene_hint': '生活方式场景 / 桌面场景 / 产品说明场景',
                'prompt_focus': '步骤感、重点信息、收藏导向',
                'aspect_ratio': '3:4',
                'style_strength': 'medium',
                'apply_mode': 'append',
                'auto_apply_count': 3,
            },
            prompt_template_json={
                'title_pattern': dominant_title_pattern,
                'top_topics': top_topics,
                'recommended_topic_direction': brief_payload.get('topic') or project.track or project.name,
                'writing_focus': '先钩子、再利益点、再步骤、最后互动引导',
                'cover_focus': '程序化叠加标题，不依赖模型写字',
                'image_focus': '正文图优先表达步骤和场景，不堆砌元素',
            },
            review_summary_json={
                'summary': cls._to_dict(review.get('summary')),
                'title_pattern_breakdown': title_pattern_breakdown,
                'top_topics': cls._to_list(review.get('top_topics')),
                'account_performance': cls._to_list(review.get('account_performance')),
            },
            is_shared=payload.is_shared,
            usage_count=0,
        )
        db.add(playbook)
        await db.commit()
        await db.refresh(playbook)
        return cls.serialize_playbook(playbook)

    @classmethod
    def _build_cover_prompt(
        cls,
        *,
        topic: str,
        audience: str,
        benefit: str,
        content_type: str,
        track: str,
        title_text: str,
        visual_strategy: dict[str, Any],
    ) -> str:
        hooks = ', '.join(str(item).strip() for item in cls._to_list(visual_strategy.get('hooks')) if str(item).strip())
        colors = ', '.join(str(item).strip() for item in cls._to_list(visual_strategy.get('colors')) if str(item).strip())
        parts = [
            f'为小红书图文笔记生成原创封面底图，主题：{topic}。',
            f'目标人群：{audience}；核心利益点：{benefit}；内容类型：{content_type}；赛道：{track or "通用"}。',
            f'标题方向：{title_text}。',
            f'视觉风格：{visual_strategy.get("visual_style") or "高点击社媒封面"}；情绪：{visual_strategy.get("mood") or "可信、有冲击力"}。',
            f'构图：{visual_strategy.get("composition") or "右侧主体，左侧留白"}；场景：{visual_strategy.get("scene") or "干净桌面 / 商业化背景"}。',
        ]
        if hooks:
            parts.append(f'强化元素：{hooks}。')
        if colors:
            parts.append(f'颜色建议：{colors}。')
        parts.append('要求：主体明确、留白充足、适合后续程序化叠加中文标题，不直接在图中生成复杂文字。')
        return ' '.join(part for part in parts if part)

    @classmethod
    def _build_body_image_prompt(
        cls,
        *,
        title: str,
        body_text: str,
        topics: list[str],
        audience: str,
        track: str,
        visual_preference: str,
        scene_hint: str,
        prompt_focus: str,
    ) -> str:
        summary_text = str(body_text or '').replace('\n', ' ').strip()
        if len(summary_text) > 180:
            summary_text = f'{summary_text[:180]}...'
        topics_text = '、'.join(str(item).strip() for item in topics if str(item).strip())
        parts = [
            '为小红书图文正文生成原创配图。',
            f'主题标题：{title or "未命名主题"}。',
            f'目标人群：{audience or "泛用户"}；赛道：{track or "通用"}。',
            f'视觉偏好：{visual_preference or "干净、真实、适合图文正文"}。',
            f'场景提示：{scene_hint or "生活方式场景 / 桌面场景 / 产品展示"}。',
        ]
        if summary_text:
            parts.append(f'正文摘要：{summary_text}')
        if topics_text:
            parts.append(f'相关话题：{topics_text}。')
        if prompt_focus:
            parts.append(f'重点表现：{prompt_focus}。')
        parts.append('要求：不要生成复杂文字，不要出现水印，构图适合放入小红书正文图片序列，画面真实、易懂、利于收藏。')
        return ' '.join(part for part in parts if part)

    @classmethod
    def _merge_image_urls(cls, current_urls: list[str], new_urls: list[str], mode: str) -> list[str]:
        normalized_mode = str(mode or 'append').lower()
        if normalized_mode == 'replace':
            return [str(item).strip() for item in new_urls if str(item).strip()]
        merged = [str(item).strip() for item in current_urls if str(item).strip()]
        for item in new_urls:
            url = str(item).strip()
            if url and url not in merged:
                merged.append(url)
        return merged

    @classmethod
    async def generate_draft_cover_bundle(
        cls,
        db: AsyncSession,
        draft_id: int,
        payload: ContentDraftCoverGenerateRequest,
    ) -> Optional[dict[str, Any]]:
        draft = await db.get(ContentDraft, draft_id)
        if not draft:
            return None
        project = await cls.get_project(db, draft.project_id)
        if not project:
            raise ValueError(f'项目 {draft.project_id} 不存在')
        brief = await db.get(ContentCreativeBrief, draft.creative_brief_id) if draft.creative_brief_id else None
        persona = await db.get(ContentPersona, draft.persona_id) if draft.persona_id else None
        brief_payload = cls._to_dict(brief.brief_json) if brief else {}
        cover_project = await cls._ensure_cover_project(db, project, brief=brief)

        topic = str(payload.title_override or draft.title or brief_payload.get('topic') or project.track or project.name).strip()[:120] or project.name
        audience = str(brief_payload.get('audience') or project.target_audience or '小红书用户').strip()
        benefit = str(payload.benefit or brief_payload.get('goal') or project.goal or '提升点击与收藏').strip()
        content_type = str(brief_payload.get('content_type') or '图文').strip()
        tone = str(brief_payload.get('tone') or (persona.tone if persona else '') or '可信、有点击欲').strip()
        track = str(project.track or '').strip()

        strategy = await CoverManager.build_strategy(
            db,
            StrategyGenerateRequest(
                project_id=cover_project['id'],
                brief=CoverBrief(
                    topic=topic,
                    audience=audience,
                    benefit=benefit,
                    content_type=content_type,
                    track=track or None,
                    mood=tone or None,
                    headline_style=payload.preferred_headline_style or None,
                    visual_style=payload.visual_preference or None,
                    whitespace_preference='left_top',
                ),
                preferred_headline_style=payload.preferred_headline_style,
                visual_preference=payload.visual_preference,
                model_preference=payload.model,
            ),
        )
        title_suggestions = cls._to_list(strategy.get('title_suggestions'))
        title_text = str(payload.title_override or draft.title or (title_suggestions[0] or {}).get('text') or topic).strip()[:255] or topic
        visual_strategy = cls._to_dict(strategy.get('visual_strategy'))
        subtitle = str(
            payload.subtitle
            or visual_strategy.get('brief_summary')
            or f'{audience} · {benefit}'
        ).strip()[:255]
        badges = [
            str(item).strip()
            for item in (payload.badges or [project.track or '', content_type, brief_payload.get('cta_style') or '收藏'])
            if str(item).strip()
        ][:3]

        prompt = cls._build_cover_prompt(
            topic=topic,
            audience=audience,
            benefit=benefit,
            content_type=content_type,
            track=track,
            title_text=title_text,
            visual_strategy=visual_strategy,
        )
        negative_prompt = ', '.join(str(item).strip() for item in cls._to_list(visual_strategy.get('negative_prompt')) if str(item).strip()) or None
        generation = await CoverManager.generate_images(
            db,
            GenerateImagesRequest(
                project_id=int(cover_project['id']),
                prompt=prompt,
                negative_prompt=negative_prompt,
                model=str(payload.model or strategy.get('model_suggestion') or 'gpt-image-2').strip(),
                aspect_ratio=payload.aspect_ratio,
                image_count=payload.image_count,
                style_strength=payload.style_strength,
                config={
                    'content_project_id': project.id,
                    'content_draft_id': draft.id,
                    'content_client_note_id': draft.client_note_id,
                },
            ),
        )
        rendered_previews: list[dict[str, Any]] = []
        for image in cls._to_list(generation.get('images')):
            asset_id = image.get('asset_id')
            if asset_id in (None, ''):
                continue
            rendered_previews.append(
                await CoverManager.render_cover(
                    db,
                    RenderRequest(
                        project_id=int(cover_project['id']),
                        generation_id=generation['id'],
                        base_asset_id=int(asset_id),
                        aspect_ratio=payload.aspect_ratio,
                        title=title_text,
                        subtitle=subtitle or None,
                        badges=badges,
                    ),
                )
            )

        applied_cover_url = None
        if payload.auto_apply_first:
            first_preview_asset = cls._to_dict((rendered_previews[0] or {}).get('preview_asset')) if rendered_previews else {}
            applied_cover_url = str(first_preview_asset.get('public_url') or first_preview_asset.get('file_path') or '').strip() or None
            if applied_cover_url:
                draft.cover_image_url = applied_cover_url

        draft.cover_generation_meta_json = {
            'cover_project_id': cover_project['id'],
            'strategy': cls._json_safe(strategy),
            'generation': cls._json_safe(generation),
            'rendered_previews': cls._json_safe(rendered_previews),
            'selected_cover_url': applied_cover_url or draft.cover_image_url,
        }
        draft.version_no = int(draft.version_no or 1) + 1
        await db.commit()
        await db.refresh(draft)
        return {
            'draft': cls.serialize_draft(draft),
            'cover_project': cover_project,
            'strategy': strategy,
            'generation': generation,
            'rendered_previews': rendered_previews,
            'applied_cover_url': applied_cover_url,
        }

    @classmethod
    async def apply_draft_cover_asset(
        cls,
        db: AsyncSession,
        draft_id: int,
        payload: ContentDraftCoverApplyRequest,
    ) -> Optional[dict[str, Any]]:
        draft = await db.get(ContentDraft, draft_id)
        if not draft:
            return None
        asset_url = str(payload.asset_url or '').strip() or None
        selected_asset_id = payload.asset_id
        if selected_asset_id:
            asset = await CoverManager.get_asset(db, int(selected_asset_id))
            if not asset:
                raise ValueError(f'封面资产 {selected_asset_id} 不存在')
            asset_url = asset.public_url or asset.file_path
        if not asset_url:
            raise ValueError('请提供要应用的封面资产')

        meta = cls._to_dict(draft.cover_generation_meta_json)
        meta['selected_asset_id'] = selected_asset_id
        meta['selected_cover_url'] = asset_url
        draft.cover_generation_meta_json = meta
        draft.cover_image_url = asset_url
        draft.version_no = int(draft.version_no or 1) + 1
        await db.commit()
        await db.refresh(draft)
        return cls.serialize_draft(draft)

    @classmethod
    async def generate_draft_body_images(
        cls,
        db: AsyncSession,
        draft_id: int,
        payload: ContentDraftImageGenerateRequest,
    ) -> Optional[dict[str, Any]]:
        draft = await db.get(ContentDraft, draft_id)
        if not draft:
            return None
        project = await cls.get_project(db, draft.project_id)
        if not project:
            raise ValueError(f'项目 {draft.project_id} 不存在')
        brief = await db.get(ContentCreativeBrief, draft.creative_brief_id) if draft.creative_brief_id else None
        brief_payload = cls._to_dict(brief.brief_json) if brief else {}

        cover_project = await cls._ensure_cover_project(db, project, brief=brief)
        title_text = str(draft.title or brief_payload.get('topic') or project.name).strip()[:255] or project.name
        audience = str(brief_payload.get('audience') or project.target_audience or '小红书用户').strip()
        track = str(project.track or '').strip()
        prompt = cls._build_body_image_prompt(
            title=title_text,
            body_text=str(draft.body_text or ''),
            topics=cls._to_list(draft.topics_json),
            audience=audience,
            track=track,
            visual_preference=str(payload.visual_preference or '真实清爽、适合正文说明图').strip(),
            scene_hint=str(payload.scene_hint or '').strip(),
            prompt_focus=str(payload.prompt_focus or '').strip(),
        )
        generation = await CoverManager.generate_images(
            db,
            GenerateImagesRequest(
                project_id=int(cover_project['id']),
                prompt=prompt,
                negative_prompt='复杂文字, 水印, 过度杂乱背景, 低清晰度',
                model=str(payload.model or 'gpt-image-2').strip(),
                aspect_ratio=payload.aspect_ratio,
                image_count=payload.image_count,
                style_strength=payload.style_strength,
                config={
                    'content_project_id': project.id,
                    'content_draft_id': draft.id,
                    'content_client_note_id': draft.client_note_id,
                    'content_asset_kind': 'body_images',
                },
            ),
        )
        generated_urls = [
            str(item.get('url') or '').strip()
            for item in cls._to_list(generation.get('images'))
            if str(item.get('url') or '').strip()
        ]
        auto_apply_count = max(0, min(int(payload.auto_apply_count or 0), len(generated_urls)))
        applied_urls = generated_urls[:auto_apply_count]
        if applied_urls:
            draft.image_urls_json = cls._merge_image_urls(cls._to_list(draft.image_urls_json), applied_urls, payload.apply_mode)

        draft.image_generation_meta_json = {
            'cover_project_id': cover_project['id'],
            'generation': cls._json_safe(generation),
            'generated_urls': generated_urls,
            'selected_image_urls': cls._to_list(draft.image_urls_json),
            'last_apply_mode': payload.apply_mode,
        }
        draft.version_no = int(draft.version_no or 1) + 1
        await db.commit()
        await db.refresh(draft)
        return {
            'draft': cls.serialize_draft(draft),
            'cover_project': cover_project,
            'generation': generation,
            'applied_urls': applied_urls,
        }

    @classmethod
    async def apply_draft_body_image(
        cls,
        db: AsyncSession,
        draft_id: int,
        payload: ContentDraftImageApplyRequest,
    ) -> Optional[dict[str, Any]]:
        draft = await db.get(ContentDraft, draft_id)
        if not draft:
            return None
        asset_url = str(payload.asset_url or '').strip() or None
        if payload.asset_id:
            asset = await CoverManager.get_asset(db, int(payload.asset_id))
            if not asset:
                raise ValueError(f'正文图片资产 {payload.asset_id} 不存在')
            asset_url = asset.public_url or asset.file_path
        if not asset_url:
            raise ValueError('请提供要应用的正文图片')

        merged_urls = cls._merge_image_urls(cls._to_list(draft.image_urls_json), [asset_url], payload.mode)
        draft.image_urls_json = merged_urls
        meta = cls._to_dict(draft.image_generation_meta_json)
        meta['selected_image_urls'] = merged_urls
        meta['last_apply_mode'] = payload.mode
        draft.image_generation_meta_json = cls._json_safe(meta)
        draft.version_no = int(draft.version_no or 1) + 1
        await db.commit()
        await db.refresh(draft)
        return cls.serialize_draft(draft)

    @classmethod
    async def project_review(cls, db: AsyncSession, project_id: int) -> Optional[dict[str, Any]]:
        project = await cls.get_project(db, project_id)
        if not project:
            return None

        references = (await db.execute(select(ContentReferenceNote).where(ContentReferenceNote.project_id == project_id))).scalars().all()
        analyses = (await db.execute(select(ContentReferenceAnalysis).where(ContentReferenceAnalysis.project_id == project_id))).scalars().all()
        briefs = (await db.execute(select(ContentCreativeBrief).where(ContentCreativeBrief.project_id == project_id))).scalars().all()
        drafts = (await db.execute(select(ContentDraft).where(ContentDraft.project_id == project_id))).scalars().all()
        dispatch_snapshot = await cls._project_dispatch_snapshot(db, project_id, limit=100)
        dispatches = dispatch_snapshot['items']

        def _status_count(items: list[Any], attr: str = 'status') -> dict[str, int]:
            result: dict[str, int] = {}
            for item in items:
                key = str((item.get(attr) if isinstance(item, dict) else getattr(item, attr, None)) or 'unknown').lower()
                result[key] = result.get(key, 0) + 1
            return result

        topic_counts: dict[str, int] = {}
        for note in references:
            for tag in cls._to_list(note.tags_json):
                value = str(tag).strip()
                if value:
                    topic_counts[value] = topic_counts.get(value, 0) + 1
        for draft in drafts:
            for topic in cls._to_list(draft.topics_json):
                value = str(topic).strip()
                if value:
                    topic_counts[value] = topic_counts.get(value, 0) + 1

        title_pattern_counts: dict[str, int] = {}
        for draft in drafts:
            key = cls._title_pattern_key(draft.title or '')
            title_pattern_counts[key] = title_pattern_counts.get(key, 0) + 1

        account_summary: dict[str, dict[str, Any]] = {}
        for row in dispatches:
            account_name = str(row.get('account_name') or f"账号 {row.get('account_id') or '--'}").strip()
            slot = account_summary.setdefault(account_name, {'account_name': account_name, 'published': 0, 'failed': 0, 'queued': 0, 'publishing': 0, 'total': 0})
            status = str(row.get('status') or 'queued').lower()
            slot['total'] += 1
            if status in slot:
                slot[status] += 1

        published_records = [row for row in dispatches if str(row.get('status') or '').lower() == 'published']
        failed_records = [row for row in dispatches if str(row.get('status') or '').lower() == 'failed']
        draft_status_counts = _status_count(drafts)
        analyzed_reference_ids = {
            int(item.reference_note_id)
            for item in analyses
            if getattr(item, 'reference_note_id', None) not in (None, '')
        }

        draft_total = len(drafts)
        drafts_with_cover = sum(1 for item in drafts if str(item.cover_image_url or '').strip())
        drafts_with_images = sum(1 for item in drafts if cls._to_list(item.image_urls_json))
        avg_title_length = round(sum(len(str(item.title or '').strip()) for item in drafts) / draft_total, 1) if draft_total else 0
        avg_body_length = round(sum(len(str(item.body_text or '').strip()) for item in drafts) / draft_total, 1) if draft_total else 0

        return {
            'project': cls.serialize_project(project, await cls._project_stats(db, project_id)),
            'summary': {
                'reference_total': len(references),
                'reference_analyzed': len(analyzed_reference_ids),
                'brief_total': len(briefs),
                'draft_total': draft_total,
                'published_total': len(published_records),
                'failed_total': len(failed_records),
                'dispatch_total': len(dispatches),
                'publish_success_rate': round((len(published_records) / len(dispatches)) * 100, 1) if dispatches else 0,
                'cover_completion_rate': round((drafts_with_cover / draft_total) * 100, 1) if draft_total else 0,
                'image_completion_rate': round((drafts_with_images / draft_total) * 100, 1) if draft_total else 0,
                'avg_title_length': avg_title_length,
                'avg_body_length': avg_body_length,
            },
            'draft_status_breakdown': draft_status_counts,
            'title_pattern_breakdown': title_pattern_counts,
            'top_topics': [
                {'topic': key, 'count': count}
                for key, count in sorted(topic_counts.items(), key=lambda item: (-item[1], item[0]))[:10]
            ],
            'account_performance': sorted(account_summary.values(), key=lambda item: (-item['published'], -item['total'], item['account_name']))[:10],
            'recent_published': published_records[:5],
            'recent_failed': failed_records[:5],
        }
