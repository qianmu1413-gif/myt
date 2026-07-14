from __future__ import annotations

from typing import Any, Dict, Optional

from app.services.websocket_manager import ws_manager


async def push_backup_job_update(job_data: Dict[str, Any]) -> None:
    payload = {
        "type": "backup_job_update",
        "data": job_data,
    }
    await ws_manager.broadcast_to_room("backups", payload)


async def push_backup_snapshot(jobs: list[Dict[str, Any]]) -> None:
    payload = {
        "type": "backup_snapshot",
        "data": jobs,
    }
    await ws_manager.broadcast_to_room("backups", payload)


async def push_restore_job_update(job_data: Dict[str, Any]) -> None:
    payload = {
        "type": "restore_job_update",
        "data": job_data,
    }
    await ws_manager.broadcast_to_room("backups", payload)


async def push_restore_snapshot(jobs: list[Dict[str, Any]]) -> None:
    payload = {
        "type": "restore_snapshot",
        "data": jobs,
    }
    await ws_manager.broadcast_to_room("backups", payload)


async def push_xhs_app_backup_job_update(job_data: Dict[str, Any]) -> None:
    payload = {
        "type": "xhs_app_backup_job_update",
        "data": job_data,
    }
    await ws_manager.broadcast_to_room("backups", payload)


async def push_xhs_app_backup_snapshot(jobs: list[Dict[str, Any]]) -> None:
    payload = {
        "type": "xhs_app_backup_snapshot",
        "data": jobs,
    }
    await ws_manager.broadcast_to_room("backups", payload)


async def push_xhs_app_restore_job_update(job_data: Dict[str, Any]) -> None:
    payload = {
        "type": "xhs_app_restore_job_update",
        "data": job_data,
    }
    await ws_manager.broadcast_to_room("backups", payload)


async def push_xhs_app_restore_snapshot(jobs: list[Dict[str, Any]]) -> None:
    payload = {
        "type": "xhs_app_restore_snapshot",
        "data": jobs,
    }
    await ws_manager.broadcast_to_room("backups", payload)


async def push_log_message(
    log_data: Dict[str, Any],
    device_id: Optional[int] = None,
    task_id: Optional[str] = None,
) -> None:
    await ws_manager.broadcast_to_room(
        "logs_all",
        {
            "type": "log",
            "data": log_data,
        },
    )

    if device_id:
        await ws_manager.broadcast_to_room(
            f"logs_device_{device_id}",
            {
                "type": "log",
                "data": log_data,
            },
        )

    if task_id:
        await ws_manager.broadcast_to_room(
            f"logs_task_{task_id}",
            {
                "type": "log",
                "data": log_data,
            },
        )
