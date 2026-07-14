"""
WebSocket API端点
提供实时推送服务：设备状态、任务进度、日志流
"""
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends, Query
from fastapi.encoders import jsonable_encoder
from sqlalchemy.ext.asyncio import AsyncSession
from typing import Iterable, Optional
from loguru import logger
import asyncio
import json

from app.database import get_db
from app.models.device import Device
from app.security import websocket_has_console_token
from app.services.websocket_manager import ws_manager
from app.services.device_manager import DeviceManager

router = APIRouter()


def _normalize_device_ids(device_ids: Optional[Iterable[int]]) -> list[int]:
    normalized: list[int] = []
    for item in device_ids or []:
        try:
            value = int(item)
        except Exception:
            continue
        if value > 0 and value not in normalized:
            normalized.append(value)
    return normalized


@router.websocket("/devices")
async def websocket_devices(
    websocket: WebSocket,
    db: AsyncSession = Depends(get_db)
):
    """
    设备状态实时推送

    客户端连接后会实时接收所有设备状态变化
    """
    if not await websocket_has_console_token(websocket):
        return

    # 连接到设备状态房间
    if not await ws_manager.connect(websocket, room="devices"):
        return

    try:
        # 发送欢迎消息
        await websocket.send_json({
            "type": "connected",
            "message": "已连接到设备状态推送服务",
            "timestamp": asyncio.get_event_loop().time()
        })

        # 发送当前所有设备状态
        devices = await DeviceManager.list_devices(db, skip=0, limit=10000)
        await websocket.send_json({
            "type": "devices_snapshot",
            "data": [
                {
                    "id": d.id,
                    "device_id": d.device_id,
                    "device_name": d.device_name,
                    "status": d.status,
                    "ip_address": d.ip_address,
                    "port": d.port,
                    "group_name": d.group_name,
                    "last_heartbeat": d.last_heartbeat.isoformat() if d.last_heartbeat else None
                }
                for d in devices
            ]
        })

        # 保持连接，处理客户端消息
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)

            # 处理心跳
            if message.get("type") == "ping":
                ws_manager.update_heartbeat(websocket)
                await websocket.send_json({"type": "pong"})

            # 处理订阅特定设备
            elif message.get("type") == "subscribe_device":
                device_id = message.get("device_id")
                if device_id:
                    ws_manager.join_room(websocket, room=f"device_{device_id}")
                    await websocket.send_json({
                        "type": "subscribed",
                        "device_id": device_id
                    })

    except WebSocketDisconnect:
        logger.info("设备状态WebSocket客户端断开连接")
    except Exception as e:
        logger.error(f"设备状态WebSocket错误: {e}")
    finally:
        ws_manager.disconnect(websocket)


@router.websocket("/tasks/{task_id}")
async def websocket_task_progress(
    websocket: WebSocket,
    task_id: str
):
    """
    任务进度实时推送

    Args:
        task_id: 任务ID或批量任务ID
    """
    if not await websocket_has_console_token(websocket):
        return

    room = f"task_{task_id}"

    if not await ws_manager.connect(websocket, room=room):
        return

    try:
        # 发送欢迎消息
        await websocket.send_json({
            "type": "connected",
            "message": f"已连接到任务 {task_id} 进度推送服务",
            "task_id": task_id
        })

        # 保持连接，处理客户端消息
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)

            # 处理心跳
            if message.get("type") == "ping":
                ws_manager.update_heartbeat(websocket)
                await websocket.send_json({"type": "pong"})

    except WebSocketDisconnect:
        logger.info(f"任务进度WebSocket客户端断开连接: task_id={task_id}")
    except Exception as e:
        logger.error(f"任务进度WebSocket错误: {e}")
    finally:
        ws_manager.disconnect(websocket)


@router.websocket("/logs")
async def websocket_logs(
    websocket: WebSocket,
    device_id: Optional[int] = Query(None),
    task_id: Optional[str] = Query(None)
):
    """
    日志流实时推送

    Args:
        device_id: 设备ID（可选，用于过滤特定设备日志）
        task_id: 任务ID（可选，用于过滤特定任务日志）
    """
    if not await websocket_has_console_token(websocket):
        return

    # 确定房间名称
    if device_id:
        room = f"logs_device_{device_id}"
    elif task_id:
        room = f"logs_task_{task_id}"
    else:
        room = "logs_all"

    if not await ws_manager.connect(websocket, room=room):
        return

    try:
        # 发送欢迎消息
        await websocket.send_json({
            "type": "connected",
            "message": "已连接到日志流推送服务",
            "filter": {
                "device_id": device_id,
                "task_id": task_id
            }
        })

        # 保持连接，处理客户端消息
        while True:
            data = await websocket.receive_text()
            message = json.loads(data)

            # 处理心跳
            if message.get("type") == "ping":
                ws_manager.update_heartbeat(websocket)
                await websocket.send_json({"type": "pong"})

    except WebSocketDisconnect:
        logger.info(f"日志流WebSocket客户端断开连接")
    except Exception as e:
        logger.error(f"日志流WebSocket错误: {e}")
    finally:
        ws_manager.disconnect(websocket)


@router.websocket("/backups")
async def websocket_backups(websocket: WebSocket):
    """
    备份任务实时推送
    """
    if not await websocket_has_console_token(websocket):
        return

    if not await ws_manager.connect(websocket, room="backups"):
        return

    try:
        from app.services.cloud_backup_manager import backup_manager
        from app.services.cloud_restore_manager import restore_manager
        from app.services.xhs_app_job_manager import xhs_app_backup_manager, xhs_app_restore_manager

        await websocket.send_json({
            "type": "connected",
            "message": "已连接到云机备份监督通道",
        })

        jobs = await backup_manager.list_jobs(limit=50)
        await websocket.send_json({
            "type": "backup_snapshot",
            "data": jobs,
        })

        restore_jobs = await restore_manager.list_jobs(limit=50)
        await websocket.send_json({
            "type": "restore_snapshot",
            "data": restore_jobs,
        })

        xhs_app_backup_jobs = await xhs_app_backup_manager.list_jobs(limit=50)
        await websocket.send_json({
            "type": "xhs_app_backup_snapshot",
            "data": xhs_app_backup_jobs,
        })

        xhs_app_restore_jobs = await xhs_app_restore_manager.list_jobs(limit=50)
        await websocket.send_json({
            "type": "xhs_app_restore_snapshot",
            "data": xhs_app_restore_jobs,
        })

        while True:
            data = await websocket.receive_text()
            message = json.loads(data)

            if message.get("type") == "ping":
                ws_manager.update_heartbeat(websocket)
                await websocket.send_json({"type": "pong"})

    except WebSocketDisconnect:
        logger.info("备份监督 WebSocket 客户端断开连接")
    except Exception as e:
        logger.error(f"备份监督 WebSocket 错误: {e}")
    finally:
        ws_manager.disconnect(websocket)


@router.websocket("/messages")
async def websocket_messages(
    websocket: WebSocket,
    device_id: Optional[int] = Query(None),
):
    """
    私信工作台实时推送

    Args:
        device_id: 可选，额外订阅特定设备房间
    """
    if not await websocket_has_console_token(websocket):
        return

    if not await ws_manager.connect(websocket, room="messages"):
        return

    if device_id:
        ws_manager.join_room(websocket, room=f"messages_device_{int(device_id)}")

    try:
        await websocket.send_json({
            "type": "connected",
            "message": "已连接到私信实时监听通道",
            "scope": {
                "device_id": int(device_id) if device_id else None,
            },
        })

        while True:
            data = await websocket.receive_text()
            message = json.loads(data)

            if message.get("type") == "ping":
                ws_manager.update_heartbeat(websocket)
                await websocket.send_json({"type": "pong"})
                continue

            if message.get("type") == "subscribe_device":
                subscribe_device_id = message.get("device_id")
                if subscribe_device_id:
                    ws_manager.join_room(websocket, room=f"messages_device_{int(subscribe_device_id)}")
                    await websocket.send_json({
                        "type": "subscribed",
                        "device_id": int(subscribe_device_id),
                    })
                continue

    except WebSocketDisconnect:
        logger.info("私信实时监听 WebSocket 客户端断开连接")
    except Exception as e:
        logger.error(f"私信实时监听 WebSocket 错误: {e}")
    finally:
        ws_manager.disconnect(websocket)


@router.get("/stats")
async def get_websocket_stats():
    """
    获取WebSocket连接统计信息

    Returns:
        连接统计信息
    """
    return {
        "total_connections": ws_manager.get_total_connections_count(),
        "rooms": ws_manager.get_rooms_info()
    }


# 辅助函数：用于其他模块推送消息

async def push_device_status_update(device_data: dict):
    """
    推送设备状态更新

    Args:
        device_data: 设备数据
    """
    await ws_manager.broadcast_to_room("devices", {
        "type": "device_update",
        "data": device_data
    })


async def push_task_progress_update(task_id: str, progress_data: dict):
    """
    推送任务进度更新

    Args:
        task_id: 任务ID
        progress_data: 进度数据
    """
    await ws_manager.broadcast_to_room(f"task_{task_id}", {
        "type": "progress_update",
        "task_id": task_id,
        "data": progress_data
    })


async def push_log_message(log_data: dict, device_id: Optional[int] = None, task_id: Optional[str] = None):
    """
    推送日志消息

    Args:
        log_data: 日志数据
        device_id: 设备ID（可选）
        task_id: 任务ID（可选）
    """
    # 推送到全局日志房间
    await ws_manager.broadcast_to_room("logs_all", {
        "type": "log",
        "data": log_data
    })

    # 推送到特定设备日志房间
    if device_id:
        await ws_manager.broadcast_to_room(f"logs_device_{device_id}", {
            "type": "log",
            "data": log_data
        })

    # 推送到特定任务日志房间
    if task_id:
        await ws_manager.broadcast_to_room(f"logs_task_{task_id}", {
            "type": "log",
            "data": log_data
        })


async def push_message_center_update(payload: dict, *, device_ids: Optional[Iterable[int]] = None):
    """
    推送私信工作台更新

    Args:
        payload: 推送数据
        device_ids: 关联设备ID列表
    """
    message = jsonable_encoder({
        "type": "messages_update",
        "data": payload,
    })
    await ws_manager.broadcast_to_room("messages", message)

    for device_id in _normalize_device_ids(device_ids):
        await ws_manager.broadcast_to_room(f"messages_device_{device_id}", message)
