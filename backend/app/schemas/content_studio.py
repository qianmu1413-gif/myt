from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict, Field


class ContentProjectCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    platform: str = Field(default='xiaohongshu')
    track: Optional[str] = Field(default=None, max_length=100)
    target_audience: Optional[str] = Field(default=None, max_length=255)
    goal: Optional[str] = Field(default=None, max_length=255)
    brand_config: dict[str, Any] = Field(default_factory=dict)
    strategy_config: dict[str, Any] = Field(default_factory=dict)


class ContentProjectUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    status: Optional[str] = Field(default=None, max_length=32)
    track: Optional[str] = Field(default=None, max_length=100)
    target_audience: Optional[str] = Field(default=None, max_length=255)
    goal: Optional[str] = Field(default=None, max_length=255)
    brand_config: Optional[dict[str, Any]] = None
    strategy_config: Optional[dict[str, Any]] = None


class ContentReferenceImportRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    raw_text: str = Field(..., min_length=1)


class ContentAggregateAnalysisRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    reference_ids: list[int] = Field(default_factory=list)


class ContentPersonaExtractRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    reference_ids: list[int] = Field(default_factory=list)
    name: Optional[str] = Field(default=None, max_length=120)
    is_shared: bool = Field(default=False)


class ContentBriefGenerateRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    reference_ids: list[int] = Field(default_factory=list)
    persona_id: Optional[int] = Field(default=None, ge=1)
    name: Optional[str] = Field(default=None, max_length=120)
    topic: Optional[str] = Field(default=None, max_length=120)
    goal: Optional[str] = Field(default=None, max_length=255)
    audience: Optional[str] = Field(default=None, max_length=255)
    content_type: Optional[str] = Field(default=None, max_length=64)
    tone: Optional[str] = Field(default=None, max_length=120)
    innovation_strategy: Optional[str] = Field(default=None, max_length=255)
    must_include: list[str] = Field(default_factory=list)
    must_avoid: list[str] = Field(default_factory=list)
    cta_style: Optional[str] = Field(default=None, max_length=64)
    evidence_style: Optional[str] = Field(default=None, max_length=64)
    length_target: int = Field(default=300, ge=80, le=1200)


class ContentDraftGenerateRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    creative_brief_id: int = Field(..., ge=1)
    persona_id: Optional[int] = Field(default=None, ge=1)
    variant_count: int = Field(default=3, ge=1, le=5)
    word_limit: int = Field(default=300, ge=80, le=1200)
    strict_mode: bool = Field(default=True)


class ContentDraftUpdateRequest(BaseModel):
    title: Optional[str] = Field(default=None, max_length=255)
    body_text: Optional[str] = None
    topics: Optional[list[str]] = None
    cover_image_url: Optional[str] = Field(default=None, max_length=1000)
    image_urls: Optional[list[str]] = None
    folder: Optional[str] = Field(default=None, max_length=120)
    status: Optional[str] = Field(default=None, max_length=32)


class ContentDraftDuplicateRequest(BaseModel):
    folder: Optional[str] = Field(default=None, max_length=120)


class ContentDraftCoverGenerateRequest(BaseModel):
    aspect_ratio: str = Field(default='3:4', pattern='^(1:1|3:4|4:5|9:16)$')
    image_count: int = Field(default=4, ge=1, le=8)
    style_strength: str = Field(default='medium', max_length=32)
    title_override: Optional[str] = Field(default=None, max_length=255)
    subtitle: Optional[str] = Field(default=None, max_length=255)
    preferred_headline_style: Optional[str] = Field(default=None, max_length=120)
    visual_preference: Optional[str] = Field(default=None, max_length=120)
    benefit: Optional[str] = Field(default=None, max_length=255)
    badges: list[str] = Field(default_factory=list)
    auto_apply_first: bool = Field(default=True)
    model: Optional[str] = Field(default=None, max_length=120)


class ContentDraftCoverApplyRequest(BaseModel):
    asset_id: Optional[int] = Field(default=None, ge=1)
    asset_url: Optional[str] = Field(default=None, max_length=1000)


class ContentDraftImageGenerateRequest(BaseModel):
    aspect_ratio: str = Field(default='3:4', pattern='^(1:1|3:4|4:5|9:16)$')
    image_count: int = Field(default=4, ge=1, le=8)
    style_strength: str = Field(default='medium', max_length=32)
    visual_preference: Optional[str] = Field(default=None, max_length=120)
    scene_hint: Optional[str] = Field(default=None, max_length=255)
    prompt_focus: Optional[str] = Field(default=None, max_length=255)
    auto_apply_count: int = Field(default=3, ge=0, le=8)
    apply_mode: str = Field(default='append', pattern='^(append|replace)$')
    model: Optional[str] = Field(default=None, max_length=120)


class ContentDraftImageApplyRequest(BaseModel):
    asset_id: Optional[int] = Field(default=None, ge=1)
    asset_url: Optional[str] = Field(default=None, max_length=1000)
    mode: str = Field(default='append', pattern='^(append|replace)$')


class ContentProjectReferenceImageAnalyzeRequest(BaseModel):
    mode: str = Field(default='inspired', pattern='^(recreate|inspired|commercial|transfer)$')
    focus: list[str] = Field(default_factory=list)
    notes: Optional[str] = Field(default=None, max_length=500)


class ContentPlaybookSuggestRequest(BaseModel):
    name: Optional[str] = Field(default=None, max_length=120)
    is_shared: bool = Field(default=False)


class ContentHotspotHarvestRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    keywords: list[str] = Field(default_factory=list)
    channels: list[str] = Field(default_factory=list)
    keyword_limit: int = Field(default=60, ge=1, le=100)
    channel_limit: int = Field(default=60, ge=1, le=100)
    sort_type_choice: int = Field(default=2, ge=0, le=4)
    note_time: int = Field(default=0, ge=0, le=3)
    force_detail: bool = Field(default=False)
    search_strategy: Optional[str] = Field(default=None, pattern='^(api|browser|hybrid)$')
    account_keys: list[str] = Field(default_factory=list, max_length=10)


class ContentReferenceHarvestRequest(ContentHotspotHarvestRequest):
    import_top_n: int = Field(default=50, ge=1, le=80)


class ContentHotspotImportRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    hotspot_ids: list[int] = Field(default_factory=list)
    hydrate_missing: bool = Field(default=True)


class ContentHotspotHydrateRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    hotspot_ids: list[int] = Field(default_factory=list)
    limit: int = Field(default=12, ge=1, le=30)


class ContentHotspotPipelineRequest(BaseModel):
    project_id: int = Field(..., ge=1)
    hotspot_ids: list[int] = Field(default_factory=list)
    top_n: int = Field(default=3, ge=1, le=10)
    variant_count: int = Field(default=3, ge=1, le=5)
    word_limit: int = Field(default=300, ge=80, le=1200)
    strict_mode: bool = Field(default=True)
    goal: Optional[str] = Field(default=None, max_length=255)
    audience: Optional[str] = Field(default=None, max_length=255)
    content_type: Optional[str] = Field(default=None, max_length=64)
    tone: Optional[str] = Field(default=None, max_length=120)
    innovation_strategy: Optional[str] = Field(default=None, max_length=255)
    cta_style: Optional[str] = Field(default=None, max_length=64)
    evidence_style: Optional[str] = Field(default=None, max_length=64)
    length_target: Optional[int] = Field(default=None, ge=80, le=1200)


class ContentProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    platform: str
    status: str
    track: Optional[str] = None
    target_audience: Optional[str] = None
    goal: Optional[str] = None
    brand_config: dict[str, Any] = Field(default_factory=dict)
    strategy_config: dict[str, Any] = Field(default_factory=dict)
    stats: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class ContentReferenceNoteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    source_url: str
    source_note_id: Optional[str] = None
    author_name: Optional[str] = None
    author_id: Optional[str] = None
    title: str = ''
    body_text: str = ''
    cover_image_url: Optional[str] = None
    image_urls: list[str] = Field(default_factory=list)
    engagement: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    fetch_status: str = 'fetched'
    fetch_error: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class ContentReferenceAnalysisResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    reference_note_id: Optional[int] = None
    analysis_type: str
    summary: Optional[str] = None
    analysis: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime


class ContentPersonaResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: Optional[int] = None
    name: str
    tone: str
    keywords: list[str] = Field(default_factory=list)
    emoji_density: Optional[str] = None
    structure: Optional[str] = None
    prompt_text: Optional[str] = None
    source_type: str
    source_reference_id: Optional[int] = None
    is_shared: bool = False
    created_at: datetime
    updated_at: datetime


class ContentCreativeBriefResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    name: str
    selected_reference_ids: list[int] = Field(default_factory=list)
    persona_id: Optional[int] = None
    brief: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime
    updated_at: datetime


class ContentDraftResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    creative_brief_id: Optional[int] = None
    persona_id: Optional[int] = None
    client_note_id: str
    title: str = ''
    body_text: str = ''
    topics: list[str] = Field(default_factory=list)
    cover_image_url: Optional[str] = None
    image_urls: list[str] = Field(default_factory=list)
    cover_generation_meta: dict[str, Any] = Field(default_factory=dict)
    image_generation_meta: dict[str, Any] = Field(default_factory=dict)
    status: str = 'draft'
    source_type: str = 'ai'
    version_no: int = 1
    folder: Optional[str] = None
    dispatch_status: Optional[str] = None
    dispatch_account_id: Optional[int] = None
    dispatch_account_name: Optional[str] = None
    dispatch_error: Optional[str] = None
    note_link: Optional[str] = None
    created_at: datetime
    updated_at: datetime


class ContentPlaybookResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: Optional[int] = None
    name: str
    source_type: str
    source_project_id: Optional[int] = None
    source_draft_id: Optional[int] = None
    persona_id: Optional[int] = None
    brief_template: dict[str, Any] = Field(default_factory=dict)
    cover_template: dict[str, Any] = Field(default_factory=dict)
    image_template: dict[str, Any] = Field(default_factory=dict)
    prompt_template: dict[str, Any] = Field(default_factory=dict)
    review_summary: dict[str, Any] = Field(default_factory=dict)
    is_shared: bool = False
    usage_count: int = 0
    created_at: datetime
    updated_at: datetime


class ContentHotspotJobResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    mode: str
    status: str
    query: dict[str, Any] = Field(default_factory=dict)
    result_summary: dict[str, Any] = Field(default_factory=dict)
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime


class ContentHotspotNoteResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    project_id: int
    job_id: Optional[int] = None
    imported_reference_id: Optional[int] = None
    source_kind: str
    source_label: Optional[str] = None
    source_note_id: Optional[str] = None
    source_url: str
    author_name: Optional[str] = None
    author_id: Optional[str] = None
    title: str = ''
    body_text: str = ''
    cover_image_url: Optional[str] = None
    image_urls: list[str] = Field(default_factory=list)
    engagement: dict[str, Any] = Field(default_factory=dict)
    tags: list[str] = Field(default_factory=list)
    source_meta: dict[str, Any] = Field(default_factory=dict)
    heat_score: int = 0
    status: str = 'harvested'
    published_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
