import html
import mimetypes
import shutil
import struct
import textwrap
from pathlib import Path
from typing import Any, Optional, Union
from uuid import uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.cover import (
    CoverAnalysisMode,
    CoverAsset,
    CoverAssetType,
    CoverExport,
    CoverGeneration,
    CoverGenerationStatus,
    CoverPlatform,
    CoverProject,
    CoverProjectStatus,
    CoverReferenceAnalysis,
    CoverTemplate,
    CoverTemplateCategory,
)
from app.schemas.cover import (
    CoverProjectCreate,
    CoverTemplateCreate,
    ExportRequest,
    GenerateImagesRequest,
    RenderRequest,
    StrategyGenerateRequest,
    VariantCreateRequest,
)

from app.services.cover_ai_gateway import CoverAIGateway, CoverAIProviderError

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUN_LOGS_ROOT = (PROJECT_ROOT / "run-logs" / "cover-studio").resolve()
REFERENCE_IMAGE_DIR = RUN_LOGS_ROOT / "reference-images"
BASE_IMAGE_DIR = RUN_LOGS_ROOT / "base-images"
RENDER_IMAGE_DIR = RUN_LOGS_ROOT / "rendered-images"
EXPORT_DIR = RUN_LOGS_ROOT / "exports"

for folder in (RUN_LOGS_ROOT, REFERENCE_IMAGE_DIR, BASE_IMAGE_DIR, RENDER_IMAGE_DIR, EXPORT_DIR):
    folder.mkdir(parents=True, exist_ok=True)


AI_GATEWAY = CoverAIGateway()


DEFAULT_TEMPLATES: list[dict[str, Any]] = [
    {
        "name": "左文右人爆款封面",
        "category": CoverTemplateCategory.LAYOUT,
        "brand_scope": "shared",
        "layout": {
            "headline_box": [0.06, 0.08, 0.42, 0.28],
            "subheadline_box": [0.08, 0.34, 0.34, 0.1],
            "badge_box": [0.08, 0.47, 0.24, 0.1],
            "subject_zone": [0.48, 0.12, 0.46, 0.76],
        },
        "style": {
            "headline_font_size": 92,
            "headline_color": "#161616",
            "badge_fill": "#ff4d6d",
            "badge_text_color": "#ffffff",
            "surface": "soft_white",
        },
    },
    {
        "name": "居中数字冲击封面",
        "category": CoverTemplateCategory.LAYOUT,
        "brand_scope": "shared",
        "layout": {
            "headline_box": [0.12, 0.14, 0.76, 0.22],
            "subheadline_box": [0.18, 0.38, 0.64, 0.08],
            "badge_box": [0.32, 0.5, 0.36, 0.1],
            "subject_zone": [0.12, 0.56, 0.76, 0.3],
        },
        "style": {
            "headline_font_size": 108,
            "headline_color": "#ffffff",
            "badge_fill": "#121212",
            "badge_text_color": "#ffffff",
            "surface": "impact_red",
        },
    },
    {
        "name": "产品种草卡片封面",
        "category": CoverTemplateCategory.LAYOUT,
        "brand_scope": "shared",
        "layout": {
            "headline_box": [0.08, 0.08, 0.56, 0.2],
            "subheadline_box": [0.08, 0.3, 0.5, 0.08],
            "badge_box": [0.08, 0.42, 0.22, 0.08],
            "subject_zone": [0.56, 0.16, 0.32, 0.58],
        },
        "style": {
            "headline_font_size": 86,
            "headline_color": "#202020",
            "badge_fill": "#ffd166",
            "badge_text_color": "#202020",
            "surface": "cream",
        },
    },
]


class CoverManager:
    PROVIDER_STATUS = "mock_contract_ready"
    SOURCE = "rule_based_mock"

    @staticmethod
    def _to_dict(value: Any) -> dict[str, Any]:
        if value is None:
            return {}
        if isinstance(value, dict):
            return value
        if hasattr(value, "model_dump"):
            return value.model_dump(exclude_none=True)
        return dict(value)

    @staticmethod
    def _to_list(value: Any) -> list[Any]:
        if value is None:
            return []
        if isinstance(value, list):
            return value
        return [value]

    @staticmethod
    def _sanitize_filename(name: str, fallback: str) -> str:
        safe = "".join(ch if ch.isalnum() or ch in {"-", "_", "."} else "-" for ch in (name or "").strip())
        safe = safe.strip(".-")
        return safe or fallback

    @staticmethod
    def _relative_public_url(file_path: Union[str, Path]) -> Optional[str]:
        try:
            resolved = Path(file_path).resolve()
            relative = resolved.relative_to((PROJECT_ROOT / "run-logs").resolve()).as_posix()
            return f"/message-assets/{relative}"
        except Exception:
            return None

    @staticmethod
    def _dimensions_for_aspect_ratio(aspect_ratio: str) -> tuple[int, int]:
        mapping = {
            "1:1": (1024, 1024),
            "3:4": (1080, 1440),
            "4:5": (1080, 1350),
            "9:16": (1080, 1920),
        }
        return mapping.get(str(aspect_ratio or "3:4"), (1080, 1440))

    @staticmethod
    def _wrap_text(text: str, max_chars: int) -> list[str]:
        raw = (text or "").strip()
        if not raw:
            return []
        wrapped = textwrap.wrap(raw, width=max_chars, break_long_words=True, replace_whitespace=False)
        return wrapped[:4]

    @staticmethod
    def _guess_image_size(file_bytes: bytes) -> tuple[Optional[int], Optional[int]]:
        try:
            if file_bytes.startswith(b"\x89PNG\r\n\x1a\n") and len(file_bytes) >= 24:
                width, height = struct.unpack(">II", file_bytes[16:24])
                return int(width), int(height)

            if file_bytes[:6] in (b"GIF87a", b"GIF89a") and len(file_bytes) >= 10:
                width, height = struct.unpack("<HH", file_bytes[6:10])
                return int(width), int(height)

            if file_bytes.startswith(b"\xff\xd8"):
                index = 2
                size = len(file_bytes)
                while index < size:
                    while index < size and file_bytes[index] == 0xFF:
                        index += 1
                    if index >= size:
                        break
                    marker = file_bytes[index]
                    index += 1
                    if marker in {0xD8, 0xD9}:
                        continue
                    if index + 2 > size:
                        break
                    segment_length = struct.unpack(">H", file_bytes[index:index + 2])[0]
                    if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
                        if index + 7 <= size:
                            height, width = struct.unpack(">HH", file_bytes[index + 3:index + 7])
                            return int(width), int(height)
                        break
                    index += max(segment_length - 2, 0)
        except Exception:
            return None, None

        return None, None

    @classmethod
    def _write_svg_placeholder(
        cls,
        path: Path,
        width: int,
        height: int,
        title: str,
        subtitle: str = "",
        accent: str = "#ff4d6d",
        image_href: Optional[str] = None,
        badges: Optional[list[str]] = None,
    ) -> None:
        badges = badges or []
        title_lines = cls._wrap_text(title, 14)
        subtitle_lines = cls._wrap_text(subtitle, 22)
        escaped_href = html.escape(image_href or "", quote=True)

        if image_href:
            background_layer = (
                f'<image href="{escaped_href}" x="0" y="0" width="{width}" height="{height}" preserveAspectRatio="xMidYMid slice" />'
                f'<rect x="0" y="0" width="{width}" height="{height}" fill="rgba(8,11,18,0.18)" />'
            )
        else:
            background_layer = (
                f'<rect x="0" y="0" width="{width}" height="{height}" fill="#F8F4EE" />'
                f'<circle cx="{width * 0.82:.0f}" cy="{height * 0.2:.0f}" r="{min(width, height) * 0.14:.0f}" fill="{accent}" opacity="0.16" />'
                f'<circle cx="{width * 0.2:.0f}" cy="{height * 0.82:.0f}" r="{min(width, height) * 0.18:.0f}" fill="#111827" opacity="0.08" />'
                f'<rect x="{width * 0.52:.0f}" y="{height * 0.12:.0f}" width="{width * 0.34:.0f}" height="{height * 0.62:.0f}" rx="36" fill="#FFFFFF" opacity="0.78" />'
            )

        title_svg = []
        line_height = max(int(height * 0.065), 64)
        start_y = int(height * 0.15)
        for idx, line in enumerate(title_lines):
            title_svg.append(
                f'<text x="{width * 0.08:.0f}" y="{start_y + idx * line_height}" font-size="{max(int(height * 0.07), 68)}" font-weight="800" fill="#171717">{html.escape(line)}</text>'
            )

        subtitle_svg = []
        subtitle_start_y = start_y + len(title_lines) * line_height + int(height * 0.04)
        for idx, line in enumerate(subtitle_lines[:2]):
            subtitle_svg.append(
                f'<text x="{width * 0.08:.0f}" y="{subtitle_start_y + idx * int(line_height * 0.55)}" font-size="{max(int(height * 0.028), 28)}" font-weight="500" fill="#4B5563">{html.escape(line)}</text>'
            )

        badge_svg = []
        badge_x = int(width * 0.08)
        badge_y = int(height * 0.56)
        for badge in badges[:3]:
            badge_width = max(180, min(width // 3, 80 + len(badge) * 26))
            badge_svg.append(
                f'<rect x="{badge_x}" y="{badge_y}" width="{badge_width}" height="72" rx="24" fill="{accent}" />'
                f'<text x="{badge_x + 26}" y="{badge_y + 46}" font-size="28" font-weight="700" fill="#ffffff">{html.escape(badge)}</text>'
            )
            badge_y += 92

        svg = f'''<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">
  <defs>
    <linearGradient id="surface" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#FFFFFF" stop-opacity="0.96" />
      <stop offset="100%" stop-color="#F2F5F9" stop-opacity="0.72" />
    </linearGradient>
  </defs>
  {background_layer}
  <rect x="{width * 0.05:.0f}" y="{height * 0.05:.0f}" width="{width * 0.46:.0f}" height="{height * 0.72:.0f}" rx="40" fill="url(#surface)" />
  <rect x="{width * 0.05:.0f}" y="{height * 0.8:.0f}" width="{width * 0.4:.0f}" height="{height * 0.08:.0f}" rx="24" fill="#FFFFFF" opacity="0.9" />
  {''.join(title_svg)}
  {''.join(subtitle_svg)}
  {''.join(badge_svg)}
  <text x="{width * 0.08:.0f}" y="{height * 0.848:.0f}" font-size="26" font-weight="600" fill="#111827">AI Cover Studio · Mock Preview</text>
</svg>'''
        path.write_text(svg, encoding="utf-8")

    @classmethod
    async def ensure_default_templates(cls, db: AsyncSession) -> list[CoverTemplate]:
        count = await db.scalar(select(func.count()).select_from(CoverTemplate))
        if count and count > 0:
            result = await db.execute(select(CoverTemplate).order_by(CoverTemplate.id.asc()))
            return result.scalars().all()

        for item in DEFAULT_TEMPLATES:
            db.add(
                CoverTemplate(
                    name=item["name"],
                    category=item["category"],
                    layout_json=item["layout"],
                    style_json=item["style"],
                    brand_scope=item["brand_scope"],
                )
            )
        await db.commit()
        result = await db.execute(select(CoverTemplate).order_by(CoverTemplate.id.asc()))
        return result.scalars().all()

    @classmethod
    def serialize_project(cls, project: CoverProject) -> dict[str, Any]:
        return {
            "id": project.id,
            "name": project.name,
            "platform": project.platform,
            "brief": cls._to_dict(project.brief_json),
            "brand_config": cls._to_dict(project.brand_config_json),
            "status": project.status,
            "created_at": project.created_at,
            "updated_at": project.updated_at,
        }

    @classmethod
    def serialize_template(cls, template: CoverTemplate) -> dict[str, Any]:
        return {
            "id": template.id,
            "name": template.name,
            "category": template.category,
            "layout": cls._to_dict(template.layout_json),
            "style": cls._to_dict(template.style_json),
            "brand_scope": template.brand_scope,
            "created_at": template.created_at,
            "updated_at": template.updated_at,
        }

    @classmethod
    def serialize_asset(cls, asset: CoverAsset) -> dict[str, Any]:
        asset_type = asset.asset_type.value if hasattr(asset.asset_type, "value") else str(asset.asset_type)
        return {
            "id": asset.id,
            "asset_type": asset_type,
            "file_path": asset.file_path,
            "public_url": asset.public_url,
            "meta": cls._to_dict(asset.meta_json),
            "created_at": asset.created_at,
        }

    @classmethod
    def serialize_analysis(cls, analysis: CoverReferenceAnalysis) -> dict[str, Any]:
        prompt_variants = cls._to_dict(analysis.prompt_variants_json)
        analysis_payload = cls._to_dict(analysis.analysis_json)
        provider_status = str(analysis_payload.pop("provider_status", cls.PROVIDER_STATUS))
        source = str(analysis_payload.pop("source", cls.SOURCE))
        negative_prompt = cls._to_list(analysis_payload.pop("negative_prompt", []))
        return {
            "id": analysis.id,
            "project_id": analysis.project_id,
            "mode": analysis.mode,
            "source_image_url": analysis.source_image_url,
            "analysis": analysis_payload,
            "prompt_variants": {
                "recreate": prompt_variants.get("recreate", ""),
                "inspired": prompt_variants.get("inspired", ""),
                "transfer": prompt_variants.get("transfer", ""),
            },
            "negative_prompt": negative_prompt,
            "layout_blueprint": cls._to_dict(analysis.layout_blueprint_json),
            "risk_flags": cls._to_list(analysis.risk_flags_json),
            "provider_status": provider_status,
            "source": source,
            "created_at": analysis.created_at,
        }

    @classmethod
    async def serialize_generation(cls, db: AsyncSession, generation: CoverGeneration) -> dict[str, Any]:
        result = await db.execute(
            select(CoverAsset)
            .where(CoverAsset.generation_id == generation.id, CoverAsset.asset_type == CoverAssetType.BASE_IMAGE)
            .order_by(CoverAsset.id.asc())
        )
        assets = result.scalars().all()
        images = []
        for asset in assets:
            meta = cls._to_dict(asset.meta_json)
            images.append(
                {
                    "asset_id": asset.id,
                    "url": asset.public_url,
                    "width": meta.get("width"),
                    "height": meta.get("height"),
                    "prompt_excerpt": meta.get("prompt_excerpt"),
                    "is_mock": bool(meta.get("is_mock", True)),
                }
            )

        result_payload = cls._to_dict(generation.result_json)
        provider_status = str(result_payload.get("provider_status") or cls.PROVIDER_STATUS)
        provider_error = result_payload.get("provider_error")
        source = str(result_payload.get("source") or cls.SOURCE)
        return {
            "id": generation.id,
            "project_id": generation.project_id,
            "provider": generation.provider,
            "provider_status": provider_status,
            "provider_error": str(provider_error) if provider_error else None,
            "model_name": generation.model_name,
            "prompt_text": generation.prompt_text,
            "negative_prompt_text": generation.negative_prompt_text,
            "config": cls._to_dict(generation.config_json),
            "result": result_payload,
            "cost": cls._to_dict(generation.cost_json),
            "status": generation.status,
            "images": images,
            "source": source,
            "created_at": generation.created_at,
            "updated_at": generation.updated_at,
        }

    @classmethod
    def serialize_export(cls, export: CoverExport) -> dict[str, Any]:
        meta = cls._to_dict(export.meta_json)
        return {
            "export_id": export.id,
            "project_id": export.project_id,
            "generation_id": export.generation_id,
            "export_path": export.export_path,
            "public_url": export.public_url,
            "requested_format": meta.get("requested_format", export.export_format),
            "actual_format": meta.get("actual_format", "svg"),
            "width": export.width,
            "height": export.height,
            "status": meta.get("status", "ready"),
            "notes": meta.get("notes", ""),
            "created_at": export.created_at,
        }

    @staticmethod
    async def get_project(db: AsyncSession, project_id: int) -> Optional[CoverProject]:
        result = await db.execute(select(CoverProject).where(CoverProject.id == project_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def get_generation(db: AsyncSession, generation_id: int) -> Optional[CoverGeneration]:
        result = await db.execute(select(CoverGeneration).where(CoverGeneration.id == generation_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def get_asset(db: AsyncSession, asset_id: int) -> Optional[CoverAsset]:
        result = await db.execute(select(CoverAsset).where(CoverAsset.id == asset_id))
        return result.scalar_one_or_none()

    @classmethod
    async def create_project(cls, db: AsyncSession, payload: CoverProjectCreate) -> dict[str, Any]:
        project = CoverProject(
            name=payload.name,
            platform=payload.platform,
            brief_json=payload.brief.model_dump(exclude_none=True),
            brand_config_json=payload.brand_config.model_dump(exclude_none=True),
            status=payload.status,
        )
        db.add(project)
        await db.commit()
        await db.refresh(project)
        return cls.serialize_project(project)

    @classmethod
    async def list_projects(cls, db: AsyncSession, skip: int = 0, limit: int = 20) -> dict[str, Any]:
        total = await db.scalar(select(func.count()).select_from(CoverProject)) or 0
        result = await db.execute(
            select(CoverProject)
            .order_by(CoverProject.created_at.desc(), CoverProject.id.desc())
            .offset(skip)
            .limit(limit)
        )
        projects = result.scalars().all()
        return {"total": total, "projects": [cls.serialize_project(project) for project in projects]}

    @classmethod
    async def list_templates(
        cls,
        db: AsyncSession,
        category: Optional[CoverTemplateCategory] = None,
    ) -> dict[str, Any]:
        await cls.ensure_default_templates(db)
        query = select(CoverTemplate)
        if category:
            query = query.where(CoverTemplate.category == category)
        query = query.order_by(CoverTemplate.created_at.desc(), CoverTemplate.id.desc())
        result = await db.execute(query)
        templates = result.scalars().all()
        return {"total": len(templates), "templates": [cls.serialize_template(item) for item in templates]}

    @classmethod
    async def save_template(cls, db: AsyncSession, payload: CoverTemplateCreate) -> dict[str, Any]:
        template = CoverTemplate(
            name=payload.name,
            category=payload.category,
            layout_json=payload.layout,
            style_json=payload.style,
            brand_scope=payload.brand_scope,
        )
        db.add(template)
        await db.commit()
        await db.refresh(template)
        return cls.serialize_template(template)

    @classmethod
    def _normalize_title_suggestions(cls, value: Any, fallback: list[dict[str, Any]]) -> list[dict[str, Any]]:
        items = []
        for raw in cls._to_list(value):
            if not isinstance(raw, dict):
                continue
            text = str(raw.get("text") or "").strip()
            if not text:
                continue
            try:
                score = int(round(float(raw.get("score", 80))))
            except Exception:
                score = 80
            items.append(
                {
                    "text": text,
                    "title_type": str(raw.get("title_type") or "混合型").strip() or "混合型",
                    "reason": str(raw.get("reason") or "适合当前主题").strip() or "适合当前主题",
                    "score": max(0, min(100, score)),
                }
            )
        return items or fallback

    @classmethod
    def _build_strategy_fallback(
        cls,
        brief: dict[str, Any],
        template_ids: list[int],
        *,
        provider_status: Optional[str] = None,
        source: Optional[str] = None,
    ) -> dict[str, Any]:
        topic = brief.get("topic", "这个主题")
        audience = brief.get("audience") or "新手"
        benefit = brief.get("benefit") or f"快速掌握{topic}"
        headline_style = brief.get("headline_style") or "爆款混合型"
        visual_style = brief.get("visual_style") or "高点击社媒封面"
        mood = brief.get("mood") or "可信又有冲击力"

        title_suggestions = [
            {"text": f"{audience}做{topic}先看这篇", "title_type": "避坑型", "reason": "适合拉高点击率，强调先看和避免走弯路。", "score": 88},
            {"text": f"3步做出高点击{topic}封面", "title_type": "数字型", "reason": "数字标题适合教程类内容，转化清晰。", "score": 91},
            {"text": f"{topic}这样做，效率直接翻倍", "title_type": "收益型", "reason": f"把核心利益点“{benefit}”转成结果导向表达。", "score": 86},
            {"text": f"普通{topic} vs 爆款{topic}，差在哪？", "title_type": "对比型", "reason": "适合做前后差异和对照型封面。", "score": 89},
            {"text": f"被问爆的{topic}模板，直接抄", "title_type": "清单型", "reason": "“直接抄”适合收藏感和拿来即用场景。", "score": 87},
            {"text": f"做{topic}，90%的人标题都写错了", "title_type": "情绪型", "reason": "带轻微警示，适合强化点开动机。", "score": 90},
        ]
        visual_strategy = {
            "headline_style": headline_style,
            "visual_style": visual_style,
            "subject": "年轻内容创作者 / 产品主体 / 账号视觉符号",
            "scene": "桌面工作台 + 干净背景 + 可留白区域",
            "composition": "右侧主体，左侧大标题留白",
            "hooks": ["大数字", "高对比色贴纸", "收藏导向标签"],
            "whitespace": brief.get("whitespace_preference") or "left_top",
            "colors": brief.get("brand_colors") or ["#F8F4EE", "#FF4D6D", "#171717"],
            "mood": mood,
            "negative_prompt": ["复杂难读的文字", "过多人物", "杂乱背景", "不完整手部"],
            "recommended_template_names": [item["name"] for item in DEFAULT_TEMPLATES[:2]],
            "brief_summary": f"围绕“{topic}”为{audience}做一个强调{benefit}的封面方案。",
        }
        return {
            "title_suggestions": title_suggestions,
            "visual_strategy": visual_strategy,
            "recommended_template_ids": template_ids,
            "recommended_aspect_ratio": "3:4",
            "model_suggestion": AI_GATEWAY.image_model or "gpt-image-2",
            "provider_status": provider_status or cls.PROVIDER_STATUS,
            "source": source or cls.SOURCE,
        }

    @classmethod
    async def build_strategy(cls, db: AsyncSession, payload: StrategyGenerateRequest) -> dict[str, Any]:
        await cls.ensure_default_templates(db)
        brief = payload.brief.model_dump(exclude_none=True)
        if payload.preferred_headline_style:
            brief["headline_style"] = payload.preferred_headline_style
        if payload.visual_preference:
            brief["visual_style"] = payload.visual_preference

        result = await db.execute(select(CoverTemplate.id).order_by(CoverTemplate.id.asc()).limit(2))
        template_ids = [item[0] for item in result.all()]
        fallback = cls._build_strategy_fallback(brief, template_ids)

        if AI_GATEWAY.is_text_configured():
            try:
                ai_result = await AI_GATEWAY.generate_strategy(brief)
                merged = dict(fallback)
                merged["title_suggestions"] = cls._normalize_title_suggestions(
                    ai_result.get("title_suggestions"),
                    fallback["title_suggestions"],
                )
                visual_strategy = dict(fallback["visual_strategy"])
                visual_strategy.update(
                    {
                        key: value
                        for key, value in cls._to_dict(ai_result.get("visual_strategy")).items()
                        if value not in (None, "", [], {})
                    }
                )
                merged["visual_strategy"] = visual_strategy
                merged["recommended_template_ids"] = template_ids
                aspect_ratio = str(ai_result.get("recommended_aspect_ratio") or fallback["recommended_aspect_ratio"]).strip()
                merged["recommended_aspect_ratio"] = aspect_ratio if aspect_ratio in {"1:1", "3:4", "4:5", "9:16"} else fallback["recommended_aspect_ratio"]
                merged["model_suggestion"] = str(ai_result.get("model_suggestion") or AI_GATEWAY.image_model or fallback["model_suggestion"]).strip()
                merged["provider_status"] = "gpt_live"
                merged["source"] = f"gateway:{AI_GATEWAY.text_model}"
                return merged
            except CoverAIProviderError as exc:
                fallback["provider_status"] = f"gpt_fallback:{str(exc)[:180]}"
                fallback["source"] = "fallback:rule_based"
            except Exception as exc:
                fallback["provider_status"] = f"gpt_fallback:{str(exc)[:180]}"
                fallback["source"] = "fallback:rule_based"

        return fallback

    @classmethod
    def _derive_subject_type(cls, notes: str) -> str:
        text = (notes or "").lower()
        if any(keyword in text for keyword in ["产品", "商品", "护肤", "化妆品", "product"]):
            return "product"
        if any(keyword in text for keyword in ["场景", "桌面", "room", "desk"]):
            return "scene"
        return "person"

    @classmethod
    def _build_prompt_variants(
        cls,
        topic_hint: str,
        subject_type: str,
        mode: CoverAnalysisMode,
        aspect_ratio: str,
    ) -> dict[str, str]:
        base_subject = {
            "person": "single creator portrait, half-body, confident expression",
            "product": "hero product shot, clean placement, strong commercial lighting",
            "scene": "clean desk setup, layered objects, visual depth",
        }.get(subject_type, "single creator portrait, half-body")

        common_suffix = (
            f"portrait social media cover style, aspect ratio {aspect_ratio}, clear whitespace for headline, "
            "do not render complex unreadable text, preserve strong visual hierarchy"
        )
        return {
            "recreate": f"Create a Xiaohongshu-style cover base image for {topic_hint}, {base_subject}, keep composition rhythm close to the reference, {common_suffix}",
            "inspired": f"Create an original social cover inspired by the reference style for {topic_hint}, {base_subject}, brighter commercial feel, {common_suffix}",
            "transfer": f"Transfer the reference layout language into a new {topic_hint} concept, {base_subject}, reuse whitespace strategy and hook elements, {common_suffix}",
        }

    @classmethod
    def _build_analysis_fallback_bundle(
        cls,
        *,
        image_filename: str,
        content_type: Optional[str],
        mode: CoverAnalysisMode,
        focus: list[str],
        platform: CoverPlatform,
        user_notes: Optional[str],
        width: Optional[int],
        height: Optional[int],
        aspect_ratio: str,
        normalized_aspect: str,
    ) -> dict[str, Any]:
        subject_type = cls._derive_subject_type(user_notes or image_filename)
        topic_hint = (user_notes or "同类主题封面").strip()[:40] or "同类主题封面"
        prompt_variants = cls._build_prompt_variants(topic_hint, subject_type, mode, normalized_aspect)
        negative_prompt = ["messy background", "extra hands", "tiny unreadable text", "extra people"]
        analysis_payload = {
            "summary": f"这是一张适合提炼为{platform.value}封面模板的参考图，当前以{mode.value}模式输出可复用结构。",
            "subject": {
                "type": subject_type,
                "count": 1,
                "pose": "half-body facing camera" if subject_type == "person" else "hero placement",
                "expression": "confident and energetic" if subject_type == "person" else "clean commercial focus",
            },
            "composition": {
                "layout": "right_subject_left_text" if normalized_aspect in {"3:4", "4:5", "9:16"} else "center_focus",
                "camera_angle": "eye_level",
                "shot_size": "medium_close_up",
                "white_space": {"position": "left_top", "coverage_ratio": 0.34},
            },
            "style": {
                "genre": "xiaohongshu_cover",
                "visual_mood": ["bright", "clean", "high contrast"],
                "render_style": ["photographic", "social-media-commercial", "template-friendly"],
                "texture": "clean",
            },
            "colors": {"dominant": ["#F8F4EE", "#FF4D6D", "#171717"], "temperature": "warm"},
            "text_layers": {
                "headline_zone": "left_top",
                "headline_density": "medium",
                "sticker_elements": ["rounded badge", "arrow", "number burst"],
                "cta_style": "收藏导向标签",
            },
            "hooks": ["large number", "clean whitespace", "bold headline block"],
            "reusability": {
                "recommended_reuse": ["构图节奏", "留白区域", "标签层级"],
                "avoid_copying": ["原图文案", "具体人物脸部", "品牌商标"],
                "focus": focus,
            },
            "source_meta": {
                "filename": image_filename,
                "content_type": content_type,
                "width": width,
                "height": height,
                "detected_aspect_ratio": aspect_ratio,
                "normalized_aspect_ratio": normalized_aspect,
            },
        }
        layout_blueprint = {
            "headline_box": [0.06, 0.08, 0.44, 0.28],
            "subheadline_box": [0.08, 0.32, 0.34, 0.12],
            "badge_box": [0.08, 0.48, 0.24, 0.1],
            "subject_zone": [0.5, 0.12, 0.38, 0.7],
        }
        risk_flags = [
            "建议复用视觉结构，不建议直接复刻原图人物与文案。",
            "当前分析为回退版，接入真实多模态后可提升准确率。",
            "图中文字建议在渲染阶段程序化叠加，不直接依赖生图模型输出。",
        ]
        return {
            "analysis": analysis_payload,
            "prompt_variants": prompt_variants,
            "negative_prompt": negative_prompt,
            "layout_blueprint": layout_blueprint,
            "risk_flags": risk_flags,
        }

    @classmethod
    def _normalize_analysis_bundle(cls, ai_data: dict[str, Any], fallback: dict[str, Any]) -> dict[str, Any]:
        normalized = dict(fallback)
        analysis = dict(fallback["analysis"])
        for key, value in cls._to_dict(ai_data).items():
            if key in {"prompt_variants", "negative_prompt", "layout_blueprint", "risk_flags"}:
                continue
            if value not in (None, "", [], {}):
                analysis[key] = value
        normalized["analysis"] = analysis

        prompt_variants = dict(fallback["prompt_variants"])
        prompt_variants.update({k: v for k, v in cls._to_dict(ai_data.get("prompt_variants")).items() if v})
        normalized["prompt_variants"] = prompt_variants

        negative_prompt = [str(item).strip() for item in cls._to_list(ai_data.get("negative_prompt")) if str(item).strip()]
        normalized["negative_prompt"] = negative_prompt or fallback["negative_prompt"]

        layout_blueprint = dict(fallback["layout_blueprint"])
        layout_blueprint.update({k: v for k, v in cls._to_dict(ai_data.get("layout_blueprint")).items() if v not in (None, "", [], {})})
        normalized["layout_blueprint"] = layout_blueprint

        risk_flags = [str(item).strip() for item in cls._to_list(ai_data.get("risk_flags")) if str(item).strip()]
        normalized["risk_flags"] = risk_flags or fallback["risk_flags"]
        return normalized

    @classmethod
    async def analyze_reference_image(
        cls,
        db: AsyncSession,
        *,
        image_filename: str,
        image_bytes: bytes,
        content_type: Optional[str],
        mode: CoverAnalysisMode,
        focus: list[str],
        platform: CoverPlatform,
        user_notes: Optional[str],
        project_id: Optional[int],
    ) -> dict[str, Any]:
        if project_id:
            project = await cls.get_project(db, project_id)
            if not project:
                raise ValueError(f"项目 {project_id} 不存在")

        ext = Path(image_filename or "upload").suffix or ".png"
        safe_name = cls._sanitize_filename(Path(image_filename or "reference").stem, f"reference-{uuid4().hex[:8]}")
        file_path = REFERENCE_IMAGE_DIR / f"{safe_name}-{uuid4().hex[:8]}{ext}"
        file_path.write_bytes(image_bytes)

        width, height = cls._guess_image_size(image_bytes)
        if width and height:
            aspect_ratio = f"{width}:{height}"
            normalized_aspect = "9:16" if height / max(width, 1) > 1.6 else "4:5" if height / max(width, 1) > 1.18 else "3:4" if height > width else "1:1"
        else:
            aspect_ratio = "unknown"
            normalized_aspect = "3:4"

        bundle = cls._build_analysis_fallback_bundle(
            image_filename=image_filename,
            content_type=content_type,
            mode=mode,
            focus=focus,
            platform=platform,
            user_notes=user_notes,
            width=width,
            height=height,
            aspect_ratio=aspect_ratio,
            normalized_aspect=normalized_aspect,
        )
        provider_status = cls.PROVIDER_STATUS
        source = cls.SOURCE
        if AI_GATEWAY.is_text_configured():
            try:
                ai_data = await AI_GATEWAY.analyze_reference_image(
                    image_bytes,
                    content_type,
                    mode=mode,
                    focus=focus,
                    platform=platform,
                    user_notes=user_notes,
                )
                bundle = cls._normalize_analysis_bundle(ai_data, bundle)
                provider_status = "gpt_live"
                source = f"gateway:{AI_GATEWAY.text_model}"
            except CoverAIProviderError as exc:
                provider_status = f"gpt_fallback:{str(exc)[:180]}"
                source = "fallback:rule_based"
            except Exception as exc:
                provider_status = f"gpt_fallback:{str(exc)[:180]}"
                source = "fallback:rule_based"

        analysis_payload = dict(bundle["analysis"])
        analysis_payload["negative_prompt"] = bundle["negative_prompt"]
        analysis_payload["provider_status"] = provider_status
        analysis_payload["source"] = source

        analysis = CoverReferenceAnalysis(
            project_id=project_id,
            source_image_path=str(file_path),
            source_image_url=cls._relative_public_url(file_path),
            mode=mode,
            analysis_json=analysis_payload,
            prompt_variants_json=bundle["prompt_variants"],
            layout_blueprint_json=bundle["layout_blueprint"],
            risk_flags_json=bundle["risk_flags"],
        )
        db.add(analysis)
        await db.flush()

        asset = CoverAsset(
            project_id=project_id,
            analysis_id=analysis.id,
            asset_type=CoverAssetType.REFERENCE_IMAGE,
            file_path=str(file_path),
            public_url=cls._relative_public_url(file_path),
            meta_json={
                "filename": image_filename,
                "content_type": content_type,
                "width": width,
                "height": height,
                "is_mock": False,
            },
        )
        db.add(asset)
        await db.commit()
        await db.refresh(analysis)
        return cls.serialize_analysis(analysis)

    @classmethod
    def _extension_for_mime(cls, mime_type: Optional[str], default: str = ".png") -> str:
        content_type = str(mime_type or "").strip().lower()
        mapping = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}
        if content_type in mapping:
            return mapping[content_type]
        guessed = mimetypes.guess_extension(content_type) if content_type else None
        return guessed or default

    @classmethod
    def _persist_generated_binary_asset(
        cls,
        db: AsyncSession,
        *,
        generation: CoverGeneration,
        project_id: int,
        index: int,
        image_item: dict[str, Any],
        aspect_ratio: str,
        prompt_excerpt: str,
        is_mock: bool,
    ) -> None:
        image_bytes = image_item.get("bytes") or b""
        mime_type = image_item.get("mime_type") or "image/png"
        ext = cls._extension_for_mime(mime_type)
        file_path = BASE_IMAGE_DIR / f"generation-{generation.id}-{index}{ext}"
        file_path.write_bytes(image_bytes)
        width, height = cls._guess_image_size(image_bytes)
        db.add(
            CoverAsset(
                project_id=project_id,
                generation_id=generation.id,
                asset_type=CoverAssetType.BASE_IMAGE,
                file_path=str(file_path),
                public_url=cls._relative_public_url(file_path),
                meta_json={
                    "width": width,
                    "height": height,
                    "index": index,
                    "aspect_ratio": aspect_ratio,
                    "prompt_excerpt": prompt_excerpt,
                    "is_mock": is_mock,
                    "mime_type": mime_type,
                    "revised_prompt": image_item.get("revised_prompt"),
                    "source_url": image_item.get("source_url"),
                },
            )
        )

    @classmethod
    def _generate_mock_assets(cls, db: AsyncSession, generation: CoverGeneration, payload: GenerateImagesRequest) -> None:
        width, height = cls._dimensions_for_aspect_ratio(payload.aspect_ratio)
        palette = ["#FF4D6D", "#6C5CE7", "#00B894", "#FF9F43", "#0984E3", "#E84393", "#2D3436", "#FD79A8"]
        prompt_excerpt = (payload.prompt or "")[:96]
        for index in range(payload.image_count):
            file_path = BASE_IMAGE_DIR / f"generation-{generation.id}-{index + 1}.svg"
            accent = palette[index % len(palette)]
            cls._write_svg_placeholder(
                file_path,
                width,
                height,
                title=f"底图方案 {index + 1}",
                subtitle=prompt_excerpt,
                accent=accent,
                badges=[payload.aspect_ratio, payload.style_strength, f"Mock {index + 1}"],
            )
            db.add(
                CoverAsset(
                    project_id=payload.project_id,
                    generation_id=generation.id,
                    asset_type=CoverAssetType.BASE_IMAGE,
                    file_path=str(file_path),
                    public_url=cls._relative_public_url(file_path),
                    meta_json={
                        "width": width,
                        "height": height,
                        "index": index + 1,
                        "aspect_ratio": payload.aspect_ratio,
                        "prompt_excerpt": prompt_excerpt,
                        "is_mock": True,
                    },
                )
            )

    @classmethod
    async def generate_images(cls, db: AsyncSession, payload: GenerateImagesRequest) -> dict[str, Any]:
        project = await cls.get_project(db, payload.project_id)
        if not project:
            raise ValueError(f"项目 {payload.project_id} 不存在")

        generation = CoverGeneration(
            project_id=payload.project_id,
            provider="mock",
            model_name=payload.model,
            prompt_text=payload.prompt,
            negative_prompt_text=payload.negative_prompt,
            config_json={
                **payload.config,
                "aspect_ratio": payload.aspect_ratio,
                "image_count": payload.image_count,
                "style_strength": payload.style_strength,
                "reference_analysis_id": payload.reference_analysis_id,
                "reference_image_id": payload.reference_image_id,
            },
            result_json={},
            cost_json={"currency": "USD", "estimated_cost": None},
            status=CoverGenerationStatus.COMPLETED,
        )
        db.add(generation)
        await db.flush()

        prompt_excerpt = (payload.prompt or "")[:96]
        live_error = None
        live_used = False
        if AI_GATEWAY.is_image_configured():
            try:
                live_result = await AI_GATEWAY.generate_images(
                    prompt=payload.prompt,
                    negative_prompt=payload.negative_prompt,
                    aspect_ratio=payload.aspect_ratio,
                    image_count=payload.image_count,
                    style_strength=payload.style_strength,
                    model=payload.model,
                )
                for index, image_item in enumerate(live_result.get("images", [])[: payload.image_count], start=1):
                    cls._persist_generated_binary_asset(
                        db,
                        generation=generation,
                        project_id=payload.project_id,
                        index=index,
                        image_item=image_item,
                        aspect_ratio=payload.aspect_ratio,
                        prompt_excerpt=prompt_excerpt,
                        is_mock=False,
                    )
                if live_result.get("images"):
                    generation.provider = str(live_result.get("provider") or "gateway_gpt_image")
                    generation.result_json = {
                        "provider_status": str(live_result.get("provider_status") or "live"),
                        "message": "已通过 GPT 生图网关生成真实底图。",
                        "source": str(live_result.get("source") or "gateway"),
                        "requested_model": live_result.get("requested_model") or payload.model,
                        "transport_model": live_result.get("transport_model"),
                        "model_match_guaranteed": bool(live_result.get("model_match_guaranteed")),
                    }
                    generation.cost_json = {
                        "currency": "USD",
                        "estimated_cost": None,
                        "note": "当前网关未返回可解析计费字段。",
                    }
                    live_used = True
            except CoverAIProviderError as exc:
                live_error = str(exc)
            except Exception as exc:
                live_error = str(exc)

        if live_error and AI_GATEWAY.requires_direct_model_match(payload.model):
            raise ValueError(live_error)

        if not live_used:
            generation.provider = "mock"
            generation.result_json = {
                "provider_status": "gpt_image_error_mock_fallback" if live_error else cls.PROVIDER_STATUS,
                "message": "GPT 生图不可用，已自动回退为 mock 底图资产。" if live_error else "当前为后端接口占位版本，已生成可用于前端联调的 Mock 图片资产。",
                "provider_error": live_error,
            }
            generation.cost_json = {
                "currency": "USD",
                "estimated_cost": None,
                "note": "当前未真实计费。" if not live_error else "真实网关调用失败，未使用真实计费结果。",
            }
            cls._generate_mock_assets(db, generation, payload)

        await db.commit()
        await db.refresh(generation)
        return await cls.serialize_generation(db, generation)

    @classmethod
    async def render_cover(cls, db: AsyncSession, payload: RenderRequest) -> dict[str, Any]:
        project = await cls.get_project(db, payload.project_id)
        if not project:
            raise ValueError(f"项目 {payload.project_id} 不存在")

        base_asset = None
        if payload.base_asset_id:
            base_asset = await cls.get_asset(db, payload.base_asset_id)
        elif payload.generation_id:
            result = await db.execute(
                select(CoverAsset)
                .where(CoverAsset.generation_id == payload.generation_id, CoverAsset.asset_type == CoverAssetType.BASE_IMAGE)
                .order_by(CoverAsset.id.asc())
                .limit(1)
            )
            base_asset = result.scalar_one_or_none()

        width, height = cls._dimensions_for_aspect_ratio(payload.aspect_ratio)
        render_path = RENDER_IMAGE_DIR / f"render-{payload.project_id}-{uuid4().hex[:8]}.svg"
        subtitle = payload.subtitle or "程序化排版预览"
        image_href = base_asset.public_url if base_asset else None
        auto_badges = payload.badges or ["程序排版", payload.aspect_ratio, "Mock Render"]
        cls._write_svg_placeholder(
            render_path,
            width,
            height,
            title=payload.title,
            subtitle=subtitle,
            accent="#FF4D6D",
            image_href=image_href,
            badges=auto_badges,
        )

        asset = CoverAsset(
            project_id=payload.project_id,
            generation_id=payload.generation_id,
            asset_type=CoverAssetType.RENDERED_IMAGE,
            file_path=str(render_path),
            public_url=cls._relative_public_url(render_path),
            meta_json={
                "width": width,
                "height": height,
                "aspect_ratio": payload.aspect_ratio,
                "title": payload.title,
                "subtitle": subtitle,
                "base_asset_id": payload.base_asset_id or (base_asset.id if base_asset else None),
                "is_mock": True,
            },
        )
        db.add(asset)
        await db.commit()
        await db.refresh(asset)

        return {
            "preview_asset": cls.serialize_asset(asset),
            "render_plan": {
                "project_id": payload.project_id,
                "generation_id": payload.generation_id,
                "template_id": payload.template_id,
                "layers": [layer.model_dump(exclude_none=True) for layer in payload.layers],
                "badges": payload.badges,
                "base_asset_id": payload.base_asset_id or (base_asset.id if base_asset else None),
            },
            "provider_status": cls.PROVIDER_STATUS,
            "source": cls.SOURCE,
        }

    @classmethod
    async def export_cover(cls, db: AsyncSession, payload: ExportRequest) -> dict[str, Any]:
        project = await cls.get_project(db, payload.project_id)
        if not project:
            raise ValueError(f"项目 {payload.project_id} 不存在")

        source_asset = None
        if payload.asset_id:
            source_asset = await cls.get_asset(db, payload.asset_id)
        elif payload.generation_id:
            result = await db.execute(
                select(CoverAsset)
                .where(CoverAsset.generation_id == payload.generation_id)
                .order_by(CoverAsset.id.desc())
                .limit(1)
            )
            source_asset = result.scalar_one_or_none()

        filename = cls._sanitize_filename(payload.filename or f"cover-export-{uuid4().hex[:8]}", "cover-export")
        export_path = EXPORT_DIR / f"{filename}.svg"

        if source_asset and Path(source_asset.file_path).exists():
            shutil.copyfile(source_asset.file_path, export_path)
        else:
            cls._write_svg_placeholder(
                export_path,
                payload.width,
                payload.height,
                title="封面导出占位稿",
                subtitle="当前导出仍为 SVG mock 文件，待接入真实渲染器后输出 PNG/JPG。",
                accent="#FF4D6D",
                badges=[payload.export_format.upper(), f"{payload.width}x{payload.height}", "Mock Export"],
            )

        export = CoverExport(
            project_id=payload.project_id,
            generation_id=payload.generation_id,
            export_path=str(export_path),
            public_url=cls._relative_public_url(export_path),
            export_format=payload.export_format.lower(),
            width=payload.width,
            height=payload.height,
            meta_json={
                "requested_format": payload.export_format.lower(),
                "actual_format": "svg",
                "status": "mock_svg_fallback",
                "notes": "当前后端已完成导出接口与记录落库，真实 PNG/JPG 输出待后续接入渲染链路。",
            },
        )
        db.add(export)
        db.add(
            CoverAsset(
                project_id=payload.project_id,
                generation_id=payload.generation_id,
                asset_type=CoverAssetType.EXPORT_FILE,
                file_path=str(export_path),
                public_url=cls._relative_public_url(export_path),
                meta_json={
                    "requested_format": payload.export_format.lower(),
                    "actual_format": "svg",
                    "is_mock": True,
                },
            )
        )
        await db.commit()
        await db.refresh(export)
        return cls.serialize_export(export)

    @classmethod
    async def create_variant(cls, db: AsyncSession, payload: VariantCreateRequest) -> dict[str, Any]:
        source_generation = await cls.get_generation(db, payload.source_generation_id)
        if not source_generation:
            raise ValueError(f"生成记录 {payload.source_generation_id} 不存在")

        prompt = (source_generation.prompt_text or "")
        if payload.title_override:
            prompt = f"{prompt}\nheadline_hint: {payload.title_override}".strip()
        if payload.prompt_adjustment:
            prompt = f"{prompt}\nvariant_adjustment: {payload.prompt_adjustment}".strip()
        if payload.color_mode:
            prompt = f"{prompt}\ncolor_mode: {payload.color_mode}".strip()

        request = GenerateImagesRequest(
            project_id=payload.project_id or source_generation.project_id,
            prompt=prompt,
            negative_prompt=source_generation.negative_prompt_text,
            model=payload.model or source_generation.model_name,
            aspect_ratio=cls._to_dict(source_generation.config_json).get("aspect_ratio", "3:4"),
            image_count=payload.count,
            style_strength=cls._to_dict(source_generation.config_json).get("style_strength", "medium"),
            config={
                "variant_of": source_generation.id,
                "color_mode": payload.color_mode,
                "title_override": payload.title_override,
            },
        )
        return await cls.generate_images(db, request)

    @classmethod
    async def list_history(
        cls,
        db: AsyncSession,
        *,
        project_id: Optional[int] = None,
        limit: int = 30,
    ) -> dict[str, Any]:
        items: list[dict[str, Any]] = []

        project_query = select(CoverProject)
        if project_id:
            project_query = project_query.where(CoverProject.id == project_id)
        project_query = project_query.order_by(CoverProject.created_at.desc(), CoverProject.id.desc()).limit(limit)
        project_rows = (await db.execute(project_query)).scalars().all()
        for row in project_rows:
            brief = cls._to_dict(row.brief_json)
            items.append(
                {
                    "item_type": "project",
                    "id": row.id,
                    "project_id": row.id,
                    "title": row.name,
                    "subtitle": brief.get("topic"),
                    "status": row.status.value if hasattr(row.status, "value") else str(row.status),
                    "created_at": row.created_at,
                    "meta": {"platform": row.platform.value if hasattr(row.platform, "value") else str(row.platform)},
                }
            )

        analysis_query = select(CoverReferenceAnalysis)
        if project_id:
            analysis_query = analysis_query.where(CoverReferenceAnalysis.project_id == project_id)
        analysis_query = analysis_query.order_by(CoverReferenceAnalysis.created_at.desc(), CoverReferenceAnalysis.id.desc()).limit(limit)
        analysis_rows = (await db.execute(analysis_query)).scalars().all()
        for row in analysis_rows:
            analysis_meta = cls._to_dict(row.analysis_json)
            items.append(
                {
                    "item_type": "analysis",
                    "id": row.id,
                    "project_id": row.project_id,
                    "title": "参考图拆词",
                    "subtitle": analysis_meta.get("summary"),
                    "status": row.mode.value if hasattr(row.mode, "value") else str(row.mode),
                    "created_at": row.created_at,
                    "meta": {"source_image_url": row.source_image_url},
                }
            )

        generation_query = select(CoverGeneration)
        if project_id:
            generation_query = generation_query.where(CoverGeneration.project_id == project_id)
        generation_query = generation_query.order_by(CoverGeneration.created_at.desc(), CoverGeneration.id.desc()).limit(limit)
        generation_rows = (await db.execute(generation_query)).scalars().all()
        for row in generation_rows:
            items.append(
                {
                    "item_type": "generation",
                    "id": row.id,
                    "project_id": row.project_id,
                    "title": row.model_name,
                    "subtitle": (row.prompt_text or "")[:80],
                    "status": row.status.value if hasattr(row.status, "value") else str(row.status),
                    "created_at": row.created_at,
                    "meta": cls._to_dict(row.config_json),
                }
            )

        export_query = select(CoverExport)
        if project_id:
            export_query = export_query.where(CoverExport.project_id == project_id)
        export_query = export_query.order_by(CoverExport.created_at.desc(), CoverExport.id.desc()).limit(limit)
        export_rows = (await db.execute(export_query)).scalars().all()
        for row in export_rows:
            meta = cls._to_dict(row.meta_json)
            items.append(
                {
                    "item_type": "export",
                    "id": row.id,
                    "project_id": row.project_id,
                    "title": f"导出 {meta.get('requested_format', row.export_format).upper()}",
                    "subtitle": row.public_url,
                    "status": meta.get("status", "ready"),
                    "created_at": row.created_at,
                    "meta": {"actual_format": meta.get("actual_format", "svg")},
                }
            )

        items.sort(key=lambda item: (item["created_at"] is not None, item["created_at"]), reverse=True)
        items = items[:limit]
        return {"total": len(items), "items": items}
