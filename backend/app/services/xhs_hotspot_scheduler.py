from __future__ import annotations

import asyncio
from datetime import datetime, time, timezone
from typing import Optional

from loguru import logger
from sqlalchemy import select
from zoneinfo import ZoneInfo

from app.config import get_settings
from app.database import AsyncSessionLocal
from app.models.content_studio import ContentProject
from app.services.xhs_hotspot_service import XHSHotspotService


class XHSHotspotScheduler:
    _run_lock = asyncio.Lock()

    @classmethod
    def _tzinfo(cls) -> ZoneInfo:
        settings = get_settings()
        name = str(getattr(settings, 'XHS_HOTSPOT_AUTO_TIMEZONE', 'Asia/Shanghai') or 'Asia/Shanghai').strip()
        try:
            return ZoneInfo(name)
        except Exception:
            return ZoneInfo('Asia/Shanghai')

    @classmethod
    def _parse_last_run_local(cls, value: Optional[str]) -> Optional[datetime]:
        if not value:
            return None
        try:
            parsed = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
        except Exception:
            return None
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(cls._tzinfo())

    @classmethod
    def _is_due(cls, project: ContentProject, now_local: datetime) -> bool:
        auto_config = XHSHotspotService.project_auto_config(project)
        if not auto_config.get('enabled'):
            return False
        scheduled = datetime.combine(
            now_local.date(),
            time(hour=int(auto_config['daily_hour']), minute=int(auto_config['daily_minute'])),
            tzinfo=now_local.tzinfo,
        )
        if now_local < scheduled:
            return False
        last_run_local = cls._parse_last_run_local(auto_config.get('last_run_at'))
        if last_run_local and last_run_local.date() >= now_local.date() and auto_config.get('last_run_status') in {'success', 'empty'}:
            return False
        return True

    @classmethod
    async def run_pending_once(cls) -> int:
        settings = get_settings()
        if not getattr(settings, 'XHS_HOTSPOT_AUTO_ENABLED', True):
            return 0
        async with cls._run_lock:
            now_local = datetime.now(cls._tzinfo())
            processed = 0
            async with AsyncSessionLocal() as db:
                projects = (await db.execute(select(ContentProject).order_by(ContentProject.id.asc()))).scalars().all()
                for project in projects:
                    if not cls._is_due(project, now_local):
                        continue
                    try:
                        await XHSHotspotService.run_project_auto_pipeline(db, int(project.id), trigger='scheduler')
                        processed += 1
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        logger.warning('热点自动编排失败 project_id={}: {}', project.id, exc)
            return processed


async def start_xhs_hotspot_scheduler() -> None:
    settings = get_settings()
    if not getattr(settings, 'XHS_HOTSPOT_AUTO_ENABLED', True):
        while True:
            await asyncio.sleep(3600)
    interval_seconds = max(int(getattr(settings, 'XHS_HOTSPOT_AUTO_INTERVAL_SECONDS', 600) or 600), 60)
    startup_delay_seconds = max(int(getattr(settings, 'XHS_HOTSPOT_AUTO_STARTUP_DELAY_SECONDS', 20) or 20), 0)
    await asyncio.sleep(startup_delay_seconds)
    while True:
        try:
            await XHSHotspotScheduler.run_pending_once()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning('热点自动调度失败: {}', exc)
        await asyncio.sleep(interval_seconds)
