from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, JSON, String, Text, UniqueConstraint
from sqlalchemy.sql import func

from app.database import Base


class ContentProject(Base):
    __tablename__ = 'content_projects'

    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(120), nullable=False, index=True)
    platform = Column(String(32), nullable=False, default='xiaohongshu')
    status = Column(String(32), nullable=False, default='draft')
    track = Column(String(100))
    target_audience = Column(String(255))
    goal = Column(String(255))
    brand_config_json = Column(JSON)
    strategy_config_json = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ContentReferenceNote(Base):
    __tablename__ = 'content_reference_notes'
    __table_args__ = (
        UniqueConstraint('project_id', 'source_url', name='uq_content_reference_notes_project_url'),
    )

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey('content_projects.id'), nullable=False, index=True)
    source_url = Column(String(1000), nullable=False)
    source_note_id = Column(String(64), index=True)
    author_name = Column(String(255))
    author_id = Column(String(100))
    title = Column(String(255))
    body_text = Column(Text)
    cover_image_url = Column(String(1000))
    image_urls_json = Column(JSON)
    engagement_json = Column(JSON)
    tags_json = Column(JSON)
    raw_payload_json = Column(JSON)
    fetch_status = Column(String(32), nullable=False, default='fetched')
    fetch_error = Column(Text)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ContentReferenceAnalysis(Base):
    __tablename__ = 'content_reference_analyses'

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey('content_projects.id'), nullable=False, index=True)
    reference_note_id = Column(Integer, ForeignKey('content_reference_notes.id'), nullable=True, index=True)
    analysis_type = Column(String(32), nullable=False, default='single')
    summary = Column(String(255))
    analysis_json = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class ContentPersona(Base):
    __tablename__ = 'content_personas'

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey('content_projects.id'), nullable=True, index=True)
    name = Column(String(120), nullable=False, index=True)
    tone = Column(String(120), nullable=False, default='亲和经验型')
    keywords_json = Column(JSON)
    emoji_density = Column(String(120))
    structure = Column(String(255))
    prompt_text = Column(Text)
    source_type = Column(String(32), nullable=False, default='manual')
    source_reference_id = Column(Integer, ForeignKey('content_reference_notes.id'), nullable=True)
    is_shared = Column(Boolean, nullable=False, default=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ContentCreativeBrief(Base):
    __tablename__ = 'content_creative_briefs'

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey('content_projects.id'), nullable=False, index=True)
    name = Column(String(120), nullable=False, default='未命名简报')
    selected_reference_ids_json = Column(JSON)
    persona_id = Column(Integer, ForeignKey('content_personas.id'), nullable=True, index=True)
    brief_json = Column(JSON)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ContentDraft(Base):
    __tablename__ = 'content_drafts'

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey('content_projects.id'), nullable=False, index=True)
    creative_brief_id = Column(Integer, ForeignKey('content_creative_briefs.id'), nullable=True, index=True)
    persona_id = Column(Integer, ForeignKey('content_personas.id'), nullable=True, index=True)
    client_note_id = Column(String(191), nullable=False, unique=True, index=True)
    title = Column(String(255), nullable=False, default='')
    body_text = Column(Text)
    topics_json = Column(JSON)
    cover_image_url = Column(String(1000))
    image_urls_json = Column(JSON)
    cover_generation_meta_json = Column(JSON)
    image_generation_meta_json = Column(JSON)
    status = Column(String(32), nullable=False, default='draft')
    source_type = Column(String(32), nullable=False, default='ai')
    version_no = Column(Integer, nullable=False, default=1)
    folder = Column(String(120))
    dispatch_status = Column(String(32))
    dispatch_account_id = Column(Integer)
    dispatch_account_name = Column(String(255))
    dispatch_error = Column(String(1000))
    note_link = Column(String(1000))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ContentPlaybook(Base):
    __tablename__ = 'content_playbooks'

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey('content_projects.id'), nullable=True, index=True)
    name = Column(String(120), nullable=False, index=True)
    source_type = Column(String(32), nullable=False, default='review')
    source_project_id = Column(Integer, ForeignKey('content_projects.id'), nullable=True, index=True)
    source_draft_id = Column(Integer, ForeignKey('content_drafts.id'), nullable=True, index=True)
    persona_id = Column(Integer, ForeignKey('content_personas.id'), nullable=True, index=True)
    brief_template_json = Column(JSON)
    cover_template_json = Column(JSON)
    image_template_json = Column(JSON)
    prompt_template_json = Column(JSON)
    review_summary_json = Column(JSON)
    is_shared = Column(Boolean, nullable=False, default=False)
    usage_count = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ContentHotspotJob(Base):
    __tablename__ = 'content_hotspot_jobs'

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey('content_projects.id'), nullable=False, index=True)
    mode = Column(String(32), nullable=False, default='mixed')
    status = Column(String(32), nullable=False, default='running')
    query_json = Column(JSON)
    result_summary_json = Column(JSON)
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    completed_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class ContentHotspotNote(Base):
    __tablename__ = 'content_hotspot_notes'
    __table_args__ = (
        UniqueConstraint('project_id', 'source_note_id', name='uq_content_hotspot_notes_project_note'),
        UniqueConstraint('project_id', 'source_url', name='uq_content_hotspot_notes_project_url'),
    )

    id = Column(Integer, primary_key=True, index=True)
    project_id = Column(Integer, ForeignKey('content_projects.id'), nullable=False, index=True)
    job_id = Column(Integer, ForeignKey('content_hotspot_jobs.id'), nullable=True, index=True)
    imported_reference_id = Column(Integer, ForeignKey('content_reference_notes.id'), nullable=True, index=True)
    source_kind = Column(String(32), nullable=False, default='search')
    source_label = Column(String(120))
    source_note_id = Column(String(64), index=True)
    source_url = Column(String(1000), nullable=False)
    author_name = Column(String(255))
    author_id = Column(String(100))
    title = Column(String(255))
    body_text = Column(Text)
    cover_image_url = Column(String(1000))
    image_urls_json = Column(JSON)
    engagement_json = Column(JSON)
    tags_json = Column(JSON)
    source_meta_json = Column(JSON)
    raw_payload_json = Column(JSON)
    content_hash = Column(String(64), index=True)
    heat_score = Column(Integer, nullable=False, default=0, index=True)
    status = Column(String(32), nullable=False, default='harvested')
    published_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    updated_at = Column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
