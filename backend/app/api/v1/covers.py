import json
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.models.cover import CoverAnalysisMode, CoverPlatform, CoverTemplateCategory
from app.schemas.cover import (
    CoverAnalysisResponse,
    CoverGenerationResponse,
    CoverProjectCreate,
    CoverProjectListResponse,
    CoverProjectResponse,
    CoverTemplateCreate,
    CoverTemplateListResponse,
    CoverTemplateResponse,
    ExportRequest,
    ExportResponse,
    GenerateImagesRequest,
    HistoryListResponse,
    RenderRequest,
    RenderResponse,
    StrategyGenerateRequest,
    StrategyGenerateResponse,
    VariantCreateRequest,
)
from app.services.cover_manager import CoverManager

router = APIRouter()


def _parse_focus(raw: Optional[str]) -> list[str]:
    if not raw:
        return []

    text = str(raw).strip()
    if not text:
        return []

    try:
        parsed = json.loads(text)
        if isinstance(parsed, list):
            return [str(item).strip() for item in parsed if str(item).strip()]
    except Exception:
        pass

    return [item.strip() for item in text.split(",") if item.strip()]


@router.post("/projects", response_model=CoverProjectResponse, status_code=status.HTTP_201_CREATED)
async def create_project(
    payload: CoverProjectCreate,
    db: AsyncSession = Depends(get_db),
):
    return await CoverManager.create_project(db, payload)


@router.get("/projects", response_model=CoverProjectListResponse)
async def list_projects(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    return await CoverManager.list_projects(db, skip=skip, limit=limit)


@router.get("/projects/{project_id}", response_model=CoverProjectResponse)
async def get_project(
    project_id: int,
    db: AsyncSession = Depends(get_db),
):
    project = await CoverManager.get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"项目 {project_id} 不存在")
    return CoverManager.serialize_project(project)


@router.get("/templates", response_model=CoverTemplateListResponse)
async def list_templates(
    category: Optional[CoverTemplateCategory] = None,
    db: AsyncSession = Depends(get_db),
):
    return await CoverManager.list_templates(db, category=category)


@router.post("/save-template", response_model=CoverTemplateResponse, status_code=status.HTTP_201_CREATED)
async def save_template(
    payload: CoverTemplateCreate,
    db: AsyncSession = Depends(get_db),
):
    return await CoverManager.save_template(db, payload)


@router.post("/strategy/generate", response_model=StrategyGenerateResponse)
async def generate_strategy(
    payload: StrategyGenerateRequest,
    db: AsyncSession = Depends(get_db),
):
    return await CoverManager.build_strategy(db, payload)


@router.post("/analyze-image", response_model=CoverAnalysisResponse)
async def analyze_image(
    image: UploadFile = File(...),
    mode: CoverAnalysisMode = Form(default=CoverAnalysisMode.INSPIRED),
    focus: Optional[str] = Form(default=None),
    platform: CoverPlatform = Form(default=CoverPlatform.XIAOHONGSHU),
    notes: Optional[str] = Form(default=None),
    project_id: Optional[int] = Form(default=None),
    db: AsyncSession = Depends(get_db),
):
    try:
        content = await image.read()
        if not content:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="上传图片不能为空")

        return await CoverManager.analyze_reference_image(
            db,
            image_filename=image.filename or "reference-image",
            image_bytes=content,
            content_type=image.content_type,
            mode=mode,
            focus=_parse_focus(focus),
            platform=platform,
            user_notes=notes,
            project_id=project_id,
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/generate-images", response_model=CoverGenerationResponse)
async def generate_images(
    payload: GenerateImagesRequest,
    db: AsyncSession = Depends(get_db),
):
    try:
        return await CoverManager.generate_images(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/render", response_model=RenderResponse)
async def render_cover(
    payload: RenderRequest,
    db: AsyncSession = Depends(get_db),
):
    try:
        return await CoverManager.render_cover(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/export", response_model=ExportResponse)
async def export_cover(
    payload: ExportRequest,
    db: AsyncSession = Depends(get_db),
):
    try:
        return await CoverManager.export_cover(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.post("/variants", response_model=CoverGenerationResponse)
async def create_variant(
    payload: VariantCreateRequest,
    db: AsyncSession = Depends(get_db),
):
    try:
        return await CoverManager.create_variant(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc


@router.get("/history", response_model=HistoryListResponse)
async def get_history(
    project_id: Optional[int] = None,
    limit: int = Query(default=30, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
):
    return await CoverManager.list_history(db, project_id=project_id, limit=limit)
