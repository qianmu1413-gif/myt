import asyncio
from urllib.parse import urlparse

import requests
from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.schemas.content_studio import (
    ContentHotspotHarvestRequest,
    ContentHotspotHydrateRequest,
    ContentHotspotImportRequest,
    ContentHotspotPipelineRequest,
)
from app.services.xhs_hotspot_service import XHSHotspotService

router = APIRouter()



_IMAGE_PROXY_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36',
    'Referer': 'https://www.xiaohongshu.com/',
    'Accept': 'image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8',
}
_ALLOWED_IMAGE_HOST_SUFFIXES = (
    '.xhscdn.com',
    '.xiaohongshu.com',
)
_MAX_IMAGE_PROXY_BYTES = 8 * 1024 * 1024


class ImageProxyTooLarge(RuntimeError):
    pass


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


def _is_allowed_image_url(url: str) -> bool:
    try:
        parsed = urlparse(str(url or '').strip())
    except Exception:
        return False
    if parsed.scheme not in {'http', 'https'} or not parsed.netloc:
        return False
    host = parsed.hostname or ''
    return host == 'xhscdn.com' or host == 'xiaohongshu.com' or any(host.endswith(suffix) for suffix in _ALLOWED_IMAGE_HOST_SUFFIXES)


def _fetch_image(url: str) -> tuple[bytes, str]:
    with requests.get(url, headers=_IMAGE_PROXY_HEADERS, timeout=(5, 15), stream=True) as response:
        response.raise_for_status()
        content_type = str(response.headers.get('content-type') or 'image/jpeg').split(';', 1)[0].strip()
        if not content_type.startswith('image/'):
            raise RuntimeError(f'远程资源不是图片: {content_type}')

        content_length = response.headers.get('content-length')
        if content_length:
            try:
                declared_size = int(content_length)
            except ValueError:
                declared_size = 0
            if declared_size > _MAX_IMAGE_PROXY_BYTES:
                raise ImageProxyTooLarge('图片超过代理大小限制')

        chunks: list[bytes] = []
        total_size = 0
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            total_size += len(chunk)
            if total_size > _MAX_IMAGE_PROXY_BYTES:
                raise ImageProxyTooLarge('图片超过代理大小限制')
            chunks.append(chunk)

    return b''.join(chunks), content_type


@router.get('/image-proxy')
async def proxy_hotspot_image(url: str = Query(..., min_length=8, max_length=2000)):
    clean_url = str(url or '').strip()
    if not _is_allowed_image_url(clean_url):
        raise HTTPException(status_code=400, detail='只允许代理小红书图片资源')
    try:
        content, content_type = await asyncio.to_thread(_fetch_image, clean_url)
    except ImageProxyTooLarge as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc
    except Exception as exc:
        return _placeholder_image_response()
    return Response(
        content=content,
        media_type=content_type,
        headers={
            'Cache-Control': 'public, max-age=86400',
            'Access-Control-Allow-Origin': '*',
        },
    )


@router.get('/projects/{project_id}')
async def get_project_hotspots(
    project_id: int,
    limit: int = Query(default=60, ge=1, le=120),
    db: AsyncSession = Depends(get_db),
):
    data = await XHSHotspotService.list_project_hotspots(db, project_id, limit=limit)
    if not data:
        raise HTTPException(status_code=404, detail=f'项目 {project_id} 不存在')
    return {'success': True, 'data': data}


@router.post('/harvest')
async def harvest_project_hotspots(payload: ContentHotspotHarvestRequest, db: AsyncSession = Depends(get_db)):
    try:
        data = await XHSHotspotService.harvest_project_hotspots(db, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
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
