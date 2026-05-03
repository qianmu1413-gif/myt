from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field

from app.models.cover import (
    CoverAnalysisMode,
    CoverGenerationStatus,
    CoverPlatform,
    CoverProjectStatus,
    CoverTemplateCategory,
)


class CoverBrief(BaseModel):
    model_config = ConfigDict(extra="allow")

    topic: str = Field(..., description="选题主题")
    audience: Optional[str] = Field(None, description="目标人群")
    benefit: Optional[str] = Field(None, description="核心利益点")
    content_type: Optional[str] = Field(None, description="内容类型")
    track: Optional[str] = Field(None, description="行业赛道")
    mood: Optional[str] = Field(None, description="情绪方向")
    headline_style: Optional[str] = Field(None, description="标题偏好")
    visual_style: Optional[str] = Field(None, description="视觉偏好")
    whitespace_preference: Optional[str] = Field(None, description="留白偏好")


class BrandConfig(BaseModel):
    model_config = ConfigDict(extra="allow")

    brand_colors: list[str] = Field(default_factory=list, description="品牌色")
    logo_url: Optional[str] = Field(None, description="Logo 地址")
    fixed_badges: list[str] = Field(default_factory=list, description="固定角标")
    slogan: Optional[str] = Field(None, description="品牌口头禅")
    preferred_font: Optional[str] = Field(None, description="偏好字体")


class CoverProjectCreate(BaseModel):
    name: str = Field(..., description="项目名称")
    platform: CoverPlatform = Field(default=CoverPlatform.XIAOHONGSHU)
    brief: CoverBrief
    brand_config: BrandConfig = Field(default_factory=BrandConfig)
    status: CoverProjectStatus = Field(default=CoverProjectStatus.DRAFT)


class CoverProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    platform: CoverPlatform
    brief: dict[str, Any] = Field(default_factory=dict)
    brand_config: dict[str, Any] = Field(default_factory=dict)
    status: CoverProjectStatus
    created_at: datetime
    updated_at: datetime


class CoverProjectListResponse(BaseModel):
    total: int
    projects: list[CoverProjectResponse]


class CoverTemplateCreate(BaseModel):
    name: str = Field(..., description="模板名称")
    category: CoverTemplateCategory = Field(default=CoverTemplateCategory.LAYOUT)
    layout: dict[str, Any] = Field(default_factory=dict)
    style: dict[str, Any] = Field(default_factory=dict)
    brand_scope: str = Field(default="shared")


class CoverTemplateResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    category: CoverTemplateCategory
    layout: dict[str, Any] = Field(default_factory=dict)
    style: dict[str, Any] = Field(default_factory=dict)
    brand_scope: str
    created_at: datetime
    updated_at: datetime


class CoverTemplateListResponse(BaseModel):
    total: int
    templates: list[CoverTemplateResponse]


class TitleSuggestion(BaseModel):
    text: str
    title_type: str
    reason: str
    score: int = Field(..., ge=0, le=100)


class StrategyGenerateRequest(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    project_id: Optional[int] = None
    brief: CoverBrief
    preferred_headline_style: Optional[str] = None
    visual_preference: Optional[str] = None
    model_preference: Optional[str] = None


class StrategyGenerateResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    title_suggestions: list[TitleSuggestion]
    visual_strategy: dict[str, Any]
    recommended_template_ids: list[int] = Field(default_factory=list)
    recommended_aspect_ratio: str
    model_suggestion: str
    provider_status: str
    source: str


class PromptVariants(BaseModel):
    recreate: str
    inspired: str
    transfer: str


class CoverAnalysisResponse(BaseModel):
    id: int
    project_id: Optional[int] = None
    mode: CoverAnalysisMode
    source_image_url: Optional[str] = None
    analysis: dict[str, Any]
    prompt_variants: PromptVariants
    negative_prompt: list[str] = Field(default_factory=list)
    layout_blueprint: dict[str, Any]
    risk_flags: list[str]
    provider_status: str
    source: str
    created_at: datetime


class CoverAssetResponse(BaseModel):
    id: int
    asset_type: str
    file_path: str
    public_url: Optional[str] = None
    meta: dict[str, Any] = Field(default_factory=dict)
    created_at: Optional[datetime] = None


class GenerateImagesRequest(BaseModel):
    project_id: int
    prompt: str
    negative_prompt: Optional[str] = None
    model: str = Field(default="gpt-image-2")
    aspect_ratio: str = Field(default="3:4")
    image_count: int = Field(default=4, ge=1, le=8)
    style_strength: str = Field(default="medium")
    reference_analysis_id: Optional[int] = None
    reference_image_id: Optional[int] = None
    config: dict[str, Any] = Field(default_factory=dict)


class GenerationImageItem(BaseModel):
    asset_id: int
    url: Optional[str] = None
    width: Optional[int] = None
    height: Optional[int] = None
    prompt_excerpt: Optional[str] = None
    is_mock: bool = True


class CoverGenerationResponse(BaseModel):
    model_config = ConfigDict(protected_namespaces=())

    id: int
    project_id: int
    provider: str
    provider_status: str
    provider_error: Optional[str] = None
    model_name: str
    prompt_text: Optional[str] = None
    negative_prompt_text: Optional[str] = None
    config: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    cost: dict[str, Any] = Field(default_factory=dict)
    status: CoverGenerationStatus
    images: list[GenerationImageItem] = Field(default_factory=list)
    source: str
    created_at: datetime
    updated_at: datetime


class RenderLayer(BaseModel):
    text: str
    x: float = Field(..., ge=0, le=1)
    y: float = Field(..., ge=0, le=1)
    w: Optional[float] = Field(None, ge=0, le=1)
    h: Optional[float] = Field(None, ge=0, le=1)
    font_size: Optional[int] = None
    font_weight: Optional[int] = None
    color: Optional[str] = None
    background: Optional[str] = None
    layer_type: str = Field(default="headline")


class RenderRequest(BaseModel):
    project_id: int
    generation_id: Optional[int] = None
    base_asset_id: Optional[int] = None
    aspect_ratio: str = Field(default="3:4")
    title: str = Field(..., description="主标题")
    subtitle: Optional[str] = None
    badges: list[str] = Field(default_factory=list)
    template_id: Optional[int] = None
    layers: list[RenderLayer] = Field(default_factory=list)


class RenderResponse(BaseModel):
    preview_asset: CoverAssetResponse
    render_plan: dict[str, Any]
    provider_status: str
    source: str


class ExportRequest(BaseModel):
    project_id: int
    generation_id: Optional[int] = None
    asset_id: Optional[int] = None
    export_format: str = Field(default="png")
    width: int = Field(default=1080, ge=256, le=4096)
    height: int = Field(default=1440, ge=256, le=4096)
    filename: Optional[str] = None


class ExportResponse(BaseModel):
    export_id: int
    project_id: int
    generation_id: Optional[int] = None
    export_path: str
    public_url: Optional[str] = None
    requested_format: str
    actual_format: str
    width: int
    height: int
    status: str
    notes: str
    created_at: datetime


class VariantCreateRequest(BaseModel):
    source_generation_id: int
    project_id: Optional[int] = None
    title_override: Optional[str] = None
    prompt_adjustment: Optional[str] = None
    color_mode: Optional[str] = None
    count: int = Field(default=4, ge=1, le=8)
    model: Optional[str] = None


class HistoryItemResponse(BaseModel):
    item_type: str
    id: int
    project_id: Optional[int] = None
    title: str
    subtitle: Optional[str] = None
    status: Optional[str] = None
    created_at: datetime
    meta: dict[str, Any] = Field(default_factory=dict)


class HistoryListResponse(BaseModel):
    total: int
    items: list[HistoryItemResponse]
