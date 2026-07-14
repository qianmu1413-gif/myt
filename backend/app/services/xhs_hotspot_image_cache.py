from __future__ import annotations

import asyncio
import hashlib
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from app.services.xhs_hotspot_runtime_config import XHSHotspotRuntimeConfig


PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUN_LOGS_ROOT = PROJECT_ROOT / 'run-logs'
IMAGE_PROXY_CACHE_ROOT = RUN_LOGS_ROOT / 'xhs-hotspot-assets' / 'proxy-cache'
IMAGE_ASSET_ROOT = RUN_LOGS_ROOT / 'xhs-hotspot-assets' / 'images'
IMAGE_ASSET_PUBLIC_PREFIX = '/message-assets/xhs-hotspot-assets/images'
MAX_IMAGE_PROXY_BYTES = 8 * 1024 * 1024
IMAGE_WARM_SEMAPHORE = asyncio.Semaphore(6)

IMAGE_PROXY_HEADERS = {
    'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/135.0.0.0 Safari/537.36',
    'Referer': 'https://www.rednote.com/',
    'Accept': 'image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8',
}
ALLOWED_IMAGE_HOST_SUFFIXES = (
    '.xhscdn.com',
    '.rednotecdn.com',
    '.xiaohongshu.com',
)


class ImageProxyTooLarge(RuntimeError):
    pass


def is_local_image_url(url: str) -> bool:
    return str(url or '').strip().startswith('/message-assets/')


def is_allowed_image_url(url: str) -> bool:
    try:
        parsed = urlparse(str(url or '').strip())
    except Exception:
        return False
    if parsed.scheme not in {'http', 'https'} or not parsed.netloc:
        return False
    host = parsed.hostname or ''
    return host in {'xhscdn.com', 'rednotecdn.com', 'xiaohongshu.com'} or any(host.endswith(suffix) for suffix in ALLOWED_IMAGE_HOST_SUFFIXES)


def _suffix_for_content_type(content_type: str) -> str:
    return {
        'image/webp': '.webp',
        'image/png': '.png',
        'image/gif': '.gif',
        'image/avif': '.avif',
    }.get(str(content_type or '').split(';', 1)[0].strip(), '.jpg')


def _headers_for_url(url: str) -> dict[str, str]:
    headers = dict(IMAGE_PROXY_HEADERS)
    host = (urlparse(url).hostname or '').lower()
    if host == 'xhscdn.com' or host == 'xiaohongshu.com' or host.endswith('.xhscdn.com') or host.endswith('.xiaohongshu.com'):
        headers['Referer'] = 'https://www.xiaohongshu.com/'
    return headers


def _image_proxies() -> dict[str, str] | None:
    return XHSHotspotRuntimeConfig.requests_proxies()


def _cache_match(cache_dir: Path, cache_key: str) -> tuple[bytes, str] | None:
    cached_matches = list(cache_dir.glob(f'{cache_key}.*')) if cache_dir.exists() else []
    for cached_path in cached_matches:
        if cached_path.exists() and cached_path.stat().st_size > 0:
            suffix = cached_path.suffix.lower().lstrip('.')
            content_type = {
                'webp': 'image/webp',
                'png': 'image/png',
                'gif': 'image/gif',
                'avif': 'image/avif',
            }.get(suffix, 'image/jpeg')
            return cached_path.read_bytes(), content_type
    return None


def _request_image(url: str, *, proxies: dict[str, str] | None) -> tuple[bytes, str]:
    with requests.get(url, headers=_headers_for_url(url), timeout=(5, 15), stream=True, proxies=proxies) as response:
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
            if declared_size > MAX_IMAGE_PROXY_BYTES:
                raise ImageProxyTooLarge('图片超过代理大小限制')

        chunks: list[bytes] = []
        total_size = 0
        for chunk in response.iter_content(chunk_size=64 * 1024):
            if not chunk:
                continue
            total_size += len(chunk)
            if total_size > MAX_IMAGE_PROXY_BYTES:
                raise ImageProxyTooLarge('图片超过代理大小限制')
            chunks.append(chunk)

    return b''.join(chunks), content_type


def fetch_image(url: str) -> tuple[bytes, str]:
    clean_url = str(url or '').strip()
    cache_key = hashlib.sha1(clean_url.encode('utf-8', errors='ignore')).hexdigest()
    cache_dir = IMAGE_PROXY_CACHE_ROOT / cache_key[:2]
    cached = _cache_match(cache_dir, cache_key)
    if cached:
        return cached

    proxies = _image_proxies()
    try:
        body, content_type = _request_image(clean_url, proxies=proxies)
    except ImageProxyTooLarge:
        raise
    except Exception:
        if not proxies:
            raise
        body, content_type = _request_image(clean_url, proxies=None)

    if body:
        suffix = _suffix_for_content_type(content_type)
        cache_dir.mkdir(parents=True, exist_ok=True)
        cache_path = cache_dir / f'{cache_key}{suffix}'
        if not cache_path.exists():
            cache_path.write_bytes(body)
    return body, content_type


def materialize_image_asset(url: str) -> str:
    clean_url = str(url or '').strip()
    if not clean_url:
        return ''
    if is_local_image_url(clean_url):
        return clean_url
    if not is_allowed_image_url(clean_url):
        return ''
    body, content_type = fetch_image(clean_url)
    if not body:
        return ''
    cache_key = hashlib.sha1(clean_url.encode('utf-8', errors='ignore')).hexdigest()
    suffix = _suffix_for_content_type(content_type)
    asset_dir = IMAGE_ASSET_ROOT / cache_key[:2]
    asset_dir.mkdir(parents=True, exist_ok=True)
    asset_path = asset_dir / f'{cache_key}{suffix}'
    if not asset_path.exists():
        asset_path.write_bytes(body)
    return f'{IMAGE_ASSET_PUBLIC_PREFIX}/{cache_key[:2]}/{cache_key}{suffix}'


async def materialize_note_image_fields(payload: dict[str, Any]) -> dict[str, Any]:
    result = dict(payload or {})
    candidates: list[str] = []
    for raw in [result.get('cover_image_url'), *list(result.get('image_urls') or [])]:
        url = str(raw or '').strip()
        if url and url not in candidates:
            candidates.append(url)

    local_urls: list[str] = []
    for url in candidates:
        try:
            async with IMAGE_WARM_SEMAPHORE:
                local_url = await asyncio.to_thread(materialize_image_asset, url)
        except Exception:
            local_url = ''
        if local_url and local_url not in local_urls:
            local_urls.append(local_url)

    if local_urls:
        result['image_urls'] = local_urls
        result['cover_image_url'] = local_urls[0]
    return result


async def warm_image_cache(url: str) -> bool:
    clean_url = str(url or '').strip()
    if not is_allowed_image_url(clean_url):
        return False
    try:
        async with IMAGE_WARM_SEMAPHORE:
            await asyncio.to_thread(fetch_image, clean_url)
        return True
    except Exception:
        return False


async def warm_image_cache_batch(urls: list[str]) -> None:
    deduped: list[str] = []
    for url in urls:
        clean_url = str(url or '').strip()
        if clean_url and clean_url not in deduped and is_allowed_image_url(clean_url):
            deduped.append(clean_url)
    if not deduped:
        return
    await asyncio.gather(*(warm_image_cache(url) for url in deduped), return_exceptions=True)
