import json
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.content_studio import (
    ContentAggregateAnalysisRequest,
    ContentBriefGenerateRequest,
    ContentDraftCoverApplyRequest,
    ContentDraftCoverGenerateRequest,
    ContentDraftDuplicateRequest,
    ContentDraftImageApplyRequest,
    ContentDraftImageGenerateRequest,
    ContentDraftGenerateRequest,
    ContentDraftUpdateRequest,
    ContentReferenceHarvestRequest,
    ContentPersonaExtractRequest,
    ContentPlaybookSuggestRequest,
    ContentProjectReferenceImageAnalyzeRequest,
    ContentProjectCreate,
    ContentProjectUpdate,
    ContentReferenceImportRequest,
)
from app.services.ai_gateway_settings import (
    load_ai_gateway_settings,
    public_ai_gateway_settings,
    save_ai_gateway_settings,
    test_ai_gateway_settings,
)
from app.services.content_studio_service import ContentStudioService

router = APIRouter()


class AiGatewaySettingsRequest(BaseModel):
    enabled: bool = Field(default=True)
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    text_model: Optional[str] = None
    image_base_url: Optional[str] = None
    image_api_key: Optional[str] = None
    image_model: Optional[str] = None
    image_strict_model_match: bool = True
    timeout_seconds: Optional[float] = None
    apply_to_captcha: bool = True


@router.get('/ai-settings')
async def get_ai_gateway_settings():
    return {'success': True, 'data': public_ai_gateway_settings(load_ai_gateway_settings())}


@router.post('/ai-settings')
async def update_ai_gateway_settings(payload: AiGatewaySettingsRequest):
    try:
        saved = save_ai_gateway_settings(payload.model_dump(exclude_none=True))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f'保存 AI 接口配置失败: {exc}') from exc
    return {'success': True, 'message': 'AI 接口配置已保存', 'data': public_ai_gateway_settings(saved)}


@router.post('/ai-settings/test')
async def test_ai_gateway_settings_endpoint(payload: AiGatewaySettingsRequest):
    try:
        result = await test_ai_gateway_settings(payload.model_dump(exclude_none=True))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f'测试 AI 接口失败: {exc}') from exc
    return result


@router.get('/bootstrap')
async def get_content_studio_bootstrap(db: AsyncSession = Depends(get_db)):
    return {'success': True, 'data': await ContentStudioService.bootstrap(db)}


@router.get('/projects')
async def list_content_projects(db: AsyncSession = Depends(get_db)):
    return {'success': True, 'data': await ContentStudioService.list_projects(db)}


@router.post('/projects')
async def create_content_project(payload: ContentProjectCreate, db: AsyncSession = Depends(get_db)):
    return {'success': True, 'data': await ContentStudioService.create_project(db, payload)}


@router.get('/projects/{project_id}/workspace')
async def get_project_workspace(project_id: int, db: AsyncSession = Depends(get_db)):
    workspace = await ContentStudioService.project_workspace(db, project_id)
    if not workspace:
        raise HTTPException(status_code=404, detail=f'项目 {project_id} 不存在')
    return {'success': True, 'data': workspace}


@router.patch('/projects/{project_id}')
async def update_content_project(project_id: int, payload: ContentProjectUpdate, db: AsyncSession = Depends(get_db)):
    project = await ContentStudioService.update_project(db, project_id, payload)
    if not project:
        raise HTTPException(status_code=404, detail=f'项目 {project_id} 不存在')
    return {'success': True, 'data': project}


@router.post('/references/import')
async def import_content_references(payload: ContentReferenceImportRequest, db: AsyncSession = Depends(get_db)):
    project = await ContentStudioService.get_project(db, payload.project_id)
    if not project:
        raise HTTPException(status_code=404, detail=f'项目 {payload.project_id} 不存在')
    return {'success': True, 'data': await ContentStudioService.import_references(db, payload.project_id, payload.raw_text)}


@router.post('/references/harvest')
async def harvest_content_references(payload: ContentReferenceHarvestRequest, db: AsyncSession = Depends(get_db)):
    project = await ContentStudioService.get_project(db, payload.project_id)
    if not project:
        raise HTTPException(status_code=404, detail=f'项目 {payload.project_id} 不存在')
    try:
        data = await ContentStudioService.harvest_references_from_xhs(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {'success': True, 'data': data}


@router.post('/projects/{project_id}/reference-images/analyze')
async def analyze_content_project_reference_image(
    project_id: int,
    image: UploadFile = File(...),
    mode: str = Form(default='inspired'),
    focus: str = Form(default=''),
    notes: str = Form(default=''),
    db: AsyncSession = Depends(get_db),
):
    project = await ContentStudioService.get_project(db, project_id)
    if not project:
        raise HTTPException(status_code=404, detail=f'项目 {project_id} 不存在')
    content = await image.read()
    if not content:
        raise HTTPException(status_code=400, detail='上传图片不能为空')
    focus_items: list[str] = []
    if str(focus or '').strip():
        try:
            parsed = json.loads(str(focus))
            if isinstance(parsed, list):
                focus_items = [str(item).strip() for item in parsed if str(item).strip()]
        except Exception:
            focus_items = [item.strip() for item in str(focus).replace('，', ',').split(',') if item.strip()]
    payload = ContentProjectReferenceImageAnalyzeRequest(
        mode=mode,
        focus=focus_items,
        notes=notes or None,
    )
    try:
        data = await ContentStudioService.analyze_project_reference_image(
            db,
            project_id,
            image_filename=image.filename or 'reference-image',
            image_bytes=content,
            content_type=image.content_type,
            payload=payload,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not data:
        raise HTTPException(status_code=404, detail=f'项目 {project_id} 不存在')
    return {'success': True, 'data': data}


@router.post('/references/{reference_id}/analyze')
async def analyze_content_reference(reference_id: int, db: AsyncSession = Depends(get_db)):
    result = await ContentStudioService.analyze_reference(db, reference_id)
    if not result:
        raise HTTPException(status_code=404, detail=f'对标笔记 {reference_id} 不存在')
    return {'success': True, 'data': result}


@router.post('/analyses/aggregate')
async def aggregate_content_reference_analysis(payload: ContentAggregateAnalysisRequest, db: AsyncSession = Depends(get_db)):
    project = await ContentStudioService.get_project(db, payload.project_id)
    if not project:
        raise HTTPException(status_code=404, detail=f'项目 {payload.project_id} 不存在')
    return {'success': True, 'data': await ContentStudioService.aggregate_analysis(db, payload.project_id, payload.reference_ids)}


@router.post('/personas/extract')
async def extract_content_persona(payload: ContentPersonaExtractRequest, db: AsyncSession = Depends(get_db)):
    project = await ContentStudioService.get_project(db, payload.project_id)
    if not project:
        raise HTTPException(status_code=404, detail=f'项目 {payload.project_id} 不存在')
    return {
        'success': True,
        'data': await ContentStudioService.extract_persona(db, payload.project_id, payload.reference_ids, payload.name, payload.is_shared),
    }


@router.post('/briefs/generate')
async def generate_content_brief(payload: ContentBriefGenerateRequest, db: AsyncSession = Depends(get_db)):
    project = await ContentStudioService.get_project(db, payload.project_id)
    if not project:
        raise HTTPException(status_code=404, detail=f'项目 {payload.project_id} 不存在')
    return {'success': True, 'data': await ContentStudioService.generate_brief(db, payload)}


@router.post('/drafts/generate')
async def generate_content_drafts(payload: ContentDraftGenerateRequest, db: AsyncSession = Depends(get_db)):
    project = await ContentStudioService.get_project(db, payload.project_id)
    if not project:
        raise HTTPException(status_code=404, detail=f'项目 {payload.project_id} 不存在')
    try:
        data = await ContentStudioService.generate_drafts(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {'success': True, 'data': data}


@router.patch('/drafts/{draft_id}')
async def update_content_draft(draft_id: int, payload: ContentDraftUpdateRequest, db: AsyncSession = Depends(get_db)):
    draft = await ContentStudioService.update_draft(db, draft_id, payload)
    if not draft:
        raise HTTPException(status_code=404, detail=f'草稿 {draft_id} 不存在')
    return {'success': True, 'data': draft}


@router.post('/drafts/{draft_id}/duplicate')
async def duplicate_content_draft(draft_id: int, payload: ContentDraftDuplicateRequest, db: AsyncSession = Depends(get_db)):
    draft = await ContentStudioService.duplicate_draft(db, draft_id, payload.folder)
    if not draft:
        raise HTTPException(status_code=404, detail=f'草稿 {draft_id} 不存在')
    return {'success': True, 'data': draft}


@router.post('/drafts/{draft_id}/cover/generate')
async def generate_content_draft_cover(
    draft_id: int,
    payload: ContentDraftCoverGenerateRequest,
    db: AsyncSession = Depends(get_db),
):
    try:
        data = await ContentStudioService.generate_draft_cover_bundle(db, draft_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not data:
        raise HTTPException(status_code=404, detail=f'草稿 {draft_id} 不存在')
    return {'success': True, 'data': data}


@router.post('/drafts/{draft_id}/cover/apply')
async def apply_content_draft_cover(
    draft_id: int,
    payload: ContentDraftCoverApplyRequest,
    db: AsyncSession = Depends(get_db),
):
    try:
        data = await ContentStudioService.apply_draft_cover_asset(db, draft_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not data:
        raise HTTPException(status_code=404, detail=f'草稿 {draft_id} 不存在')
    return {'success': True, 'data': data}


@router.post('/drafts/{draft_id}/images/generate')
async def generate_content_draft_images(
    draft_id: int,
    payload: ContentDraftImageGenerateRequest,
    db: AsyncSession = Depends(get_db),
):
    try:
        data = await ContentStudioService.generate_draft_body_images(db, draft_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not data:
        raise HTTPException(status_code=404, detail=f'草稿 {draft_id} 不存在')
    return {'success': True, 'data': data}


@router.post('/drafts/{draft_id}/images/apply')
async def apply_content_draft_image(
    draft_id: int,
    payload: ContentDraftImageApplyRequest,
    db: AsyncSession = Depends(get_db),
):
    try:
        data = await ContentStudioService.apply_draft_body_image(db, draft_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not data:
        raise HTTPException(status_code=404, detail=f'草稿 {draft_id} 不存在')
    return {'success': True, 'data': data}


@router.get('/drafts/{draft_id}/dispatch-status')
async def get_content_draft_dispatch_status(draft_id: int, db: AsyncSession = Depends(get_db)):
    draft = await ContentStudioService.sync_draft_dispatch_status(db, draft_id)
    if not draft:
        raise HTTPException(status_code=404, detail=f'草稿 {draft_id} 不存在')
    return {'success': True, 'data': draft}


@router.get('/projects/{project_id}/review')
async def get_content_project_review(project_id: int, db: AsyncSession = Depends(get_db)):
    review = await ContentStudioService.project_review(db, project_id)
    if not review:
        raise HTTPException(status_code=404, detail=f'项目 {project_id} 不存在')
    return {'success': True, 'data': review}


@router.post('/projects/{project_id}/playbooks/suggest')
async def suggest_content_project_playbook(
    project_id: int,
    payload: ContentPlaybookSuggestRequest,
    db: AsyncSession = Depends(get_db),
):
    try:
        playbook = await ContentStudioService.suggest_project_playbook(db, project_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not playbook:
        raise HTTPException(status_code=404, detail=f'项目 {project_id} 不存在')
    return {'success': True, 'data': playbook}
