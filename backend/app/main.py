import asyncio
import json
import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.database import AsyncSessionLocal, engine, ensure_database_schema
from app.services.slot_runtime_service import SlotRuntimeService, start_slot_runtime_sync_scheduler
from app.services.websocket_manager import start_heartbeat_checker
from app.services.xhs_account_profile_sync import start_xhs_account_profile_sync_scheduler
from app.services.xhs_hotspot_scheduler import start_xhs_hotspot_scheduler
from app.services.xhs_message_center import start_xhs_message_sync_scheduler

settings = get_settings()
logger = logging.getLogger(__name__)
FRONTEND_DIST_DIR = Path(__file__).resolve().parents[2] / "frontend" / "dist"
FRONTEND_DIST_ROOT = FRONTEND_DIST_DIR.resolve()
LEGACY_CREATOR_DIST_DIR = Path(__file__).resolve().parents[2] / "xiaohongshu-creator-main" / "dist"
RUN_LOGS_DIR = (Path(__file__).resolve().parents[2] / "run-logs").resolve()
RUN_LOGS_DIR.mkdir(parents=True, exist_ok=True)


def _frontend_response(path: str = ""):
    if not FRONTEND_DIST_DIR.exists():
        return {
            "message": "云阵 API",
            "version": settings.APP_VERSION,
            "status": "running",
        }

    requested = (FRONTEND_DIST_DIR / path).resolve() if path else FRONTEND_DIST_DIR / "index.html"

    # Keep frontend file serving inside the built dist directory.
    html_headers = {
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
    }

    if requested != FRONTEND_DIST_ROOT and FRONTEND_DIST_ROOT not in requested.parents:
        return FileResponse(FRONTEND_DIST_DIR / "index.html", headers=html_headers)

    if requested.is_file():
        headers = html_headers if requested.suffix == ".html" else None
        return FileResponse(requested, headers=headers)

    return FileResponse(FRONTEND_DIST_DIR / "index.html", headers=html_headers)


def _legacy_creator_response():
    if not LEGACY_CREATOR_DIST_DIR.exists():
        return JSONResponse(
            status_code=404,
            content={"detail": "Legacy creator UI not built"},
        )

    index_file = LEGACY_CREATOR_DIST_DIR / "index.html"
    if not index_file.exists():
        return JSONResponse(
            status_code=404,
            content={"detail": "Legacy creator entry missing"},
        )

    html = index_file.read_text(encoding="utf-8")
    html = html.replace('href="/favicon.svg"', 'href="/legacy-creator-static/favicon.svg"')
    html = html.replace('src="/assets/', 'src="/legacy-creator-static/assets/')
    html = html.replace('href="/assets/', 'href="/legacy-creator-static/assets/')

    bootstrap_user = {
        "id": "legacy-creator-standalone-user",
        "username": "内容工坊",
        "role": "USER",
        "inviteCode": "legacy-ui",
        "totalQuota": 999999,
        "quotaRemaining": 999999,
        "expiryDate": "2099-12-31",
        "createdAt": 1713888000000,
        "isSuspended": False,
        "isDeleted": False,
    }
    bootstrap_script = f"""
    <script>
      (function () {{
        var key = 'rednote_user_session';
        var payload = {json.dumps(bootstrap_user, ensure_ascii=False)};
        try {{
          var raw = window.localStorage.getItem(key);
          if (!raw) {{
            window.localStorage.setItem(key, JSON.stringify(payload));
          }}
        }} catch (error) {{
          console.warn('legacy creator bootstrap failed', error);
        }}
      }})();
    </script>
    """
    html = html.replace('<script type="module"', bootstrap_script + '\n    <script type="module"', 1)

    return Response(
        content=html,
        media_type="text/html",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    await ensure_database_schema()
    try:
        async with AsyncSessionLocal() as db:
            await SlotRuntimeService.sync_runtime_topology(db)
    except Exception as exc:
        logger.warning("Initial slot runtime sync failed: %s", exc)
    background_tasks = [
        asyncio.create_task(start_heartbeat_checker()),
        asyncio.create_task(start_slot_runtime_sync_scheduler()),
        asyncio.create_task(start_xhs_message_sync_scheduler()),
        asyncio.create_task(start_xhs_account_profile_sync_scheduler()),
        asyncio.create_task(start_xhs_hotspot_scheduler()),
    ]

    try:
        yield
    finally:
        for task in background_tasks:
            task.cancel()

        await asyncio.gather(*background_tasks, return_exceptions=True)
        await engine.dispose()


app = FastAPI(
    title=settings.APP_NAME,
    version=settings.APP_VERSION,
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.mount("/message-assets", StaticFiles(directory=RUN_LOGS_DIR), name="message-assets")
if LEGACY_CREATOR_DIST_DIR.exists():
    app.mount("/legacy-creator-static", StaticFiles(directory=LEGACY_CREATOR_DIST_DIR), name="legacy-creator-static")


@app.get("/")
async def root():
    return _frontend_response()


@app.get("/health")
async def health_check():
    return {"status": "healthy"}


@app.get("/legacy-creator", include_in_schema=False)
async def legacy_creator_root():
    return _legacy_creator_response()


@app.get("/legacy-creator/{full_path:path}", include_in_schema=False)
async def legacy_creator_app(full_path: str):
    return _legacy_creator_response()


@app.get("/service-worker.js", include_in_schema=False)
@app.get("/sw.js", include_in_schema=False)
async def noop_service_worker():
    return Response(
        content=(
            "self.addEventListener('install', () => self.skipWaiting());\n"
            "self.addEventListener('activate', (event) => {\n"
            "  event.waitUntil((async () => {\n"
            "    const regs = await self.registration.unregister();\n"
            "    const keys = await caches.keys();\n"
            "    await Promise.all(keys.map((key) => caches.delete(key)));\n"
            "    return regs;\n"
            "  })());\n"
            "});\n"
            "self.addEventListener('fetch', () => {});\n"
        ),
        media_type="application/javascript",
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "Expires": "0",
        },
    )


from app.api.v1 import (
    account_ops,
    accounts,
    backups,
    batch,
    benfuip,
    canghaiip,
    cloud_instances,
    content_studio,
    covers,
    devices,
    inbox,
    messages,
    nurturing,
    slots,
    statistics,
    streaming,
    tasks,
    websocket,
    xhs_hotspots,
)

app.include_router(devices.router, prefix="/api/v1/devices", tags=["Device Management"])
app.include_router(slots.router, prefix="/api/v1/slots", tags=["Slot Management"])
app.include_router(cloud_instances.router, prefix="/api/v1/cloud-instances", tags=["Cloud Instance Management"])
app.include_router(accounts.router, prefix="/api/v1/accounts", tags=["Account Management"])
app.include_router(account_ops.router, prefix="/api/v1/account-ops", tags=["Account Operations"])
app.include_router(websocket.router, prefix="/api/v1/ws", tags=["WebSocket"])
app.include_router(batch.router, prefix="/api/v1/batch", tags=["Batch Operations"])
app.include_router(benfuip.router, prefix="/api/v1/benfuip", tags=["BenFuIP"])
app.include_router(canghaiip.router, prefix="/api/v1/canghaiip", tags=["CanghaiIP"])
app.include_router(backups.router, prefix="/api/v1/backups", tags=["Cloud Backups"])
app.include_router(streaming.router, prefix="/api/v1/streaming", tags=["Streaming"])
app.include_router(content_studio.router, prefix="/api/v1/content-studio", tags=["Content Studio"])
app.include_router(covers.router, prefix="/api/v1/covers", tags=["AI Covers"])
app.include_router(messages.router, prefix="/api/v1/messages", tags=["Message Center"])
app.include_router(inbox.router, prefix="/api/v1/inbox", tags=["Inbox Workbench"])
app.include_router(nurturing.router, prefix="/api/v1/nurturing", tags=["Nurturing Workbench"])
app.include_router(tasks.router, prefix="/api/v1/tasks", tags=["Task Management"])
app.include_router(statistics.router, prefix="/api/v1/statistics", tags=["Statistics"])
app.include_router(xhs_hotspots.router, prefix="/api/v1/xhs-hotspots", tags=["XHS Hotspots"])


@app.get("/{full_path:path}", include_in_schema=False)
async def frontend_app(full_path: str):
    if full_path == "api" or full_path.startswith("api/"):
        return JSONResponse(
            status_code=404,
            content={"detail": "API endpoint not found"},
        )
    return _frontend_response(full_path)
