import os
from collections.abc import AsyncIterator

import httpx
from fastapi import Request
from fastapi.responses import JSONResponse, Response, StreamingResponse


HOP_BY_HOP_HEADERS = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailers",
    "transfer-encoding",
    "upgrade",
    "date",
    "server",
}


def growth_canvas_base_url() -> str:
    value = str(os.environ.get("GROWTH_CANVAS_URL", "") or "").strip()
    return (value or "http://127.0.0.1:8899").rstrip("/")


def build_growth_canvas_url(full_path: str, query: str = "") -> str:
    path = f"/{str(full_path or '').lstrip('/')}"
    target = f"{growth_canvas_base_url()}{path}"
    return f"{target}?{query}" if query else target


async def proxy_growth_canvas(request: Request, full_path: str):
    client = httpx.AsyncClient(
        timeout=httpx.Timeout(connect=5.0, read=None, write=360.0, pool=5.0),
        follow_redirects=False,
    )
    headers = {
        name: value
        for name, value in request.headers.items()
        if name.lower() not in HOP_BY_HOP_HEADERS | {"host", "content-length"}
    }

    try:
        upstream_request = client.build_request(
            request.method,
            build_growth_canvas_url(full_path, request.url.query),
            headers=headers,
            content=await request.body(),
        )
        upstream = await client.send(upstream_request, stream=True)
    except httpx.HTTPError as exc:
        await client.aclose()
        return JSONResponse(
            status_code=503,
            content={"detail": f"创作画布服务未就绪: {exc.__class__.__name__}"},
        )

    response_headers = {
        name: value
        for name, value in upstream.headers.items()
        if name.lower() not in HOP_BY_HOP_HEADERS
    }

    if request.method == "HEAD":
        await upstream.aclose()
        await client.aclose()
        return Response(status_code=upstream.status_code, headers=response_headers)

    async def stream_body() -> AsyncIterator[bytes]:
        try:
            async for chunk in upstream.aiter_raw():
                yield chunk
        finally:
            await upstream.aclose()
            await client.aclose()

    return StreamingResponse(
        stream_body(),
        status_code=upstream.status_code,
        headers=response_headers,
    )
