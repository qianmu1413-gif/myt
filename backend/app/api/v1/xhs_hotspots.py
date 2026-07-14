from __future__ import annotations

import asyncio
import re
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.content_studio import (
    ContentHotspotHarvestRequest,
    ContentHotspotHydrateRequest,
    ContentHotspotImportRequest,
    ContentHotspotPipelineRequest,
)
from app.services.xhs_hotspot_service import XHSHotspotService
from app.services.xhs_hotspot_runtime_config import XHSHotspotRuntimeConfig
from app.services.spider_xhs_gateway import SpiderXHSGateway
from app.services.xhs_hotspot_image_cache import (
    ImageProxyTooLarge,
    fetch_image,
    is_allowed_image_url,
    warm_image_cache_batch,
)

router = APIRouter()


class ImageCacheWarmRequest(BaseModel):
    urls: list[str] = Field(default_factory=list, max_length=120)


class LoginBrowserRequest(BaseModel):
    account_index: Optional[int] = Field(default=None, ge=1, le=50)
    target_url: Optional[str] = Field(default=None, max_length=1000)


def _safe_detail_message(error: Exception) -> str:
    message = str(error or '').strip() or '未知错误'
    message = re.sub(r'(socks5h?|https?)://([^:\s/@]+):([^@\s]+)@', r'\1://\2:***@', message)
    message = re.sub(r'(Cookie|cookie)=([^;\s]+)', r'\1=***', message)
    return message[:1000]


def _placeholder_image_response() -> Response:
    svg = """<svg xmlns="http://www.w3.org/2000/svg" width="320" height="240" viewBox="0 0 320 240" role="img" aria-label="图片暂不可用">
  <rect width="320" height="240" rx="18" fill="#f3f4f1"/>
  <path d="M96 164h128l-38-48-28 34-18-22-44 36Z" fill="#dfe3dc"/>
  <circle cx="120" cy="92" r="18" fill="#dfe3dc"/>
  <text x="160" y="202" text-anchor="middle" font-family="Arial, sans-serif" font-size="16" fill="#8a9289">图片暂不可用</text>
</svg>"""
    return Response(
        content=svg,
        media_type='image/svg+xml',
        headers={
            'Cache-Control': 'public, max-age=300',
            'Access-Control-Allow-Origin': '*',
        },
    )


@router.get('/image-proxy')
async def proxy_hotspot_image(url: str = Query(..., min_length=8, max_length=2000)):
    clean_url = str(url or '').strip()
    if not is_allowed_image_url(clean_url):
        raise HTTPException(status_code=400, detail='只允许代理小红书图片资源')
    try:
        content, content_type = await asyncio.to_thread(fetch_image, clean_url)
    except ImageProxyTooLarge as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except Exception as exc:
        return _placeholder_image_response()
    return Response(
        content=content,
        media_type=content_type,
        headers={
            'Cache-Control': 'public, max-age=604800, immutable',
            'Access-Control-Allow-Origin': '*',
        },
    )


@router.post('/image-cache/warm')
async def warm_hotspot_image_cache(payload: ImageCacheWarmRequest):
    deduped: list[str] = []
    for url in payload.urls:
        clean_url = str(url or '').strip()
        if clean_url and clean_url not in deduped and is_allowed_image_url(clean_url):
            deduped.append(clean_url)
    if deduped:
        asyncio.create_task(warm_image_cache_batch(deduped))
    return {'success': True, 'queued': len(deduped)}


@router.get('/runtime-config')
async def get_runtime_config():
    return {'success': True, 'data': XHSHotspotRuntimeConfig.load(public=True)}


@router.post('/runtime-config')
async def save_runtime_config(payload: dict):
    try:
        data = XHSHotspotRuntimeConfig.save(payload if isinstance(payload, dict) else {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {'success': True, 'data': XHSHotspotRuntimeConfig._public(data)}


@router.post('/runtime-config/test')
async def test_runtime_config():
    data = await asyncio.to_thread(XHSHotspotRuntimeConfig.test_proxy)
    return {'success': bool(data.get('success')), 'data': data}


@router.post('/login-browser/open')
async def open_login_browser(payload: LoginBrowserRequest):
    try:
        data = await asyncio.to_thread(
            SpiderXHSGateway.open_login_browser,
            account_index=payload.account_index,
            target_url=payload.target_url,
        )
    except Exception as exc:
        raise HTTPException(status_code=400, detail=_safe_detail_message(exc)) from exc
    return {'success': True, 'data': data}


@router.get('/projects/{project_id}')
async def get_project_hotspots(
    project_id: int,
    limit: int = Query(default=300, ge=1, le=1000),
    include_references: bool = Query(default=True),
    db: AsyncSession = Depends(get_db),
):
    data = await XHSHotspotService.list_project_hotspots(
        db,
        project_id,
        limit=limit,
        include_references=include_references,
    )
    if not data:
        raise HTTPException(status_code=404, detail=f'项目 {project_id} 不存在')
    return {'success': True, 'data': data}


@router.post('/harvest')
async def harvest_project_hotspots(payload: ContentHotspotHarvestRequest, db: AsyncSession = Depends(get_db)):
    try:
        data = await XHSHotspotService.harvest_project_hotspots(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f'爆款采集失败：{_safe_detail_message(exc)}') from exc
    return {'success': True, 'data': data}


@router.post('/import')
async def import_project_hotspots(payload: ContentHotspotImportRequest, db: AsyncSession = Depends(get_db)):
    try:
        data = await XHSHotspotService.import_hotspots_as_references(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {'success': True, 'data': data}


@router.post('/hydrate')
async def hydrate_project_hotspots(payload: ContentHotspotHydrateRequest, db: AsyncSession = Depends(get_db)):
    try:
        data = await XHSHotspotService.hydrate_project_hotspots(
            db,
            payload.project_id,
            payload.hotspot_ids,
            limit=payload.limit,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f'热点详情补全失败：{_safe_detail_message(exc)}') from exc
    return {'success': True, 'data': data}


@router.post('/pipeline')
async def create_drafts_from_hotspots(payload: ContentHotspotPipelineRequest, db: AsyncSession = Depends(get_db)):
    try:
        data = await XHSHotspotService.create_drafts_from_hotspots(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {'success': True, 'data': data}


@router.post('/projects/{project_id}/auto-run')
async def run_project_auto_hotspot_pipeline(project_id: int, db: AsyncSession = Depends(get_db)):
    try:
        data = await XHSHotspotService.run_project_auto_pipeline(db, project_id, trigger='manual')
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {'success': True, 'data': data}
