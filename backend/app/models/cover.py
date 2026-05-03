from sqlalchemy import Column, DateTime, Enum as SQLEnum, ForeignKey, Integer, JSON, String, Text
from sqlalchemy.sql import func
from app.database import Base
import enum


class CoverPlatform(str, enum.Enum):
    XIAOHONGSHU = "xiaohongshu"


class CoverProjectStatus(str, enum.Enum):
    DRAFT = "draft"
    ACTIVE = "active"
    ARCHIVED = "archived"


class CoverTemplateCategory(str, enum.Enum):
    LAYOUT = "layout"
    BRAND = "brand"
    HEADLINE = "headline"


class CoverGenerationStatus(str, enum.Enum):
    DRAFT = "draft"
    QUEUED = "queued"
    COMPLETED = "completed"
    FAILED = "failed"


class CoverAnalysisMode(str, enum.Enum):
    RECREATE = "recreate"
    INSPIRED = "inspired"
    COMMERCIAL = "commercial"
    TRANSFER = "transfer"


class CoverAssetType(str, enum.Enum):
    REFERENCE_IMAGE = "reference_image"
    BASE_IMAGE = "base_image"
    RENDERED_IMAGE = "rendered_image"
    EXPORT_FILE = "export_file"
    LOGO = "logo"


class CoverProject(Base):
    __tablename__ = "cover_projects"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False, index=True)
    platform = Column(SQLEnum(CoverPlatform), nullable=False, default=CoverPlatform.XIAOHONGSHU)
    brief_json = Column(JSON)
    brand_config_json = Column(JSON)
    status = Column(SQLEnum(CoverProjectStatus), nullable=False, default=CoverProjectStatus.DRAFT)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CoverTemplate(Base):
    __tablename__ = "cover_templates"

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False, index=True)
    category = Column(SQLEnum(CoverTemplateCategory), nullable=False, default=CoverTemplateCategory.LAYOUT)
    layout_json = Column(JSON)
    style_json = Column(JSON)
    brand_scope = Column(String(40), default="shared")
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CoverReferenceAnalysis(Base):
    __tablename__ = "cover_reference_analyses"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("cover_projects.id"), nullable=True, index=True)
    source_image_path = Column(String(500), nullable=False)
    source_image_url = Column(String(1000))
    mode = Column(SQLEnum(CoverAnalysisMode), nullable=False, default=CoverAnalysisMode.INSPIRED)
    analysis_json = Column(JSON)
    prompt_variants_json = Column(JSON)
    layout_blueprint_json = Column(JSON)
    risk_flags_json = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class CoverGeneration(Base):
    __tablename__ = "cover_generations"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("cover_projects.id"), nullable=False, index=True)
    provider = Column(String(40), default="mock")
    model_name = Column(String(120), default="gpt-image-2")
    prompt_text = Column(Text)
    negative_prompt_text = Column(Text)
    config_json = Column(JSON)
    result_json = Column(JSON)
    cost_json = Column(JSON)
    status = Column(SQLEnum(CoverGenerationStatus), nullable=False, default=CoverGenerationStatus.DRAFT)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class CoverAsset(Base):
    __tablename__ = "cover_assets"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("cover_projects.id"), nullable=True, index=True)
    generation_id = Column(Integer, ForeignKey("cover_generations.id"), nullable=True, index=True)
    analysis_id = Column(Integer, ForeignKey("cover_reference_analyses.id"), nullable=True, index=True)
    asset_type = Column(SQLEnum(CoverAssetType), nullable=False)
    file_path = Column(String(500), nullable=False)
    public_url = Column(String(1000))
    meta_json = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class CoverExport(Base):
    __tablename__ = "cover_exports"

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey("cover_projects.id"), nullable=False, index=True)
    generation_id = Column(Integer, ForeignKey("cover_generations.id"), nullable=True, index=True)
    export_path = Column(String(500), nullable=False)
    public_url = Column(String(1000))
    export_format = Column(String(20), default="png")
    width = Column(Integer)
    height = Column(Integer)
    meta_json = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
