"""
设备相关的Celery任务
"""
from celery import Task
from loguru import logger
from typing import List

from app.tasks.celery_app import celery_app
from app.database import AsyncSessionLocal
from app.services.device_manager import DeviceManager
from app.models.device import DeviceStatus


class DatabaseTask(Task):
    """带数据库会话的任务基类"""
    _db = None

    @property
    def db(self):
        if self._db is None:
            self._db = AsyncSessionLocal()
        return self._db


@celery_app.task(name="app.tasks.device_tasks.check_offline_devices", bind=True)
def check_offline_devices(self, timeout_minutes: int = 5):
    """
    检查离线设备（定时任务）

    Args:
        timeout_minutes: 超时分钟数
    """
    import asyncio

    async def _check():
        async with AsyncSessionLocal() as db:
            offline_devices = await DeviceManager.check_offline_devices(db, timeout_minutes)
            logger.info(f"检查离线设备完成，发现 {len(offline_devices)} 台离线设备")
            return len(offline_devices)

    loop = asyncio.get_event_loop()
    return loop.run_until_complete(_check())


@celery_app.task(name="app.tasks.device_tasks.update_device_statistics")
def update_device_statistics():
    """更新设备统计信息（定时任务）"""
    import asyncio

    async def _update():
        async with AsyncSessionLocal() as db:
            stats = await DeviceManager.get_device_statistics(db)
            logger.info(f"设备统计: 总数={stats['total']}, 在线={stats['online']}, "
                       f"离线={stats['offline']}, 在线率={stats['online_rate']}%")
            return stats

    loop = asyncio.get_event_loop()
    return loop.run_until_complete(_update())


@celery_app.task(name="app.tasks.device_tasks.test_device_connection", bind=True)
def test_device_connection(self, device_id: int):
    """
    测试设备连接

    Args:
        device_id: 设备ID

    Returns:
        连接测试结果
    """
    import asyncio

    async def _test():
        async with AsyncSessionLocal() as db:
            device = await DeviceManager.get_device(db, device_id)
            if not device:
                return {"success": False, "message": "设备不存在"}

            is_connected = await DeviceManager.test_device_connection(device)

            # 更新设备状态
            if is_connected:
                await DeviceManager.update_device_status(db, device_id, DeviceStatus.ONLINE)
            else:
                await DeviceManager.update_device_status(db, device_id, DeviceStatus.OFFLINE)

            return {
                "success": is_connected,
                "device_id": device_id,
                "device_name": device.device_name,
                "message": "连接成功" if is_connected else "连接失败"
            }

    loop = asyncio.get_event_loop()
    return loop.run_until_complete(_test())


@celery_app.task(name="app.tasks.device_tasks.batch_test_connections", bind=True)
def batch_test_connections(self, device_ids: List[int]):
    """
    批量测试设备连接

    Args:
        device_ids: 设备ID列表

    Returns:
        测试结果列表
    """
    results = []
    for device_id in device_ids:
        result = test_device_connection.delay(device_id)
        results.append(result)

    return {
        "total": len(device_ids),
        "message": f"已提交 {len(device_ids)} 个连接测试任务"
    }


@celery_app.task(name="app.tasks.device_tasks.execute_device_command", bind=True)
def execute_device_command(self, device_id: int, command: str, params: dict = None):
    """
    在设备上执行命令

    Args:
        device_id: 设备ID
        command: 命令名称
        params: 命令参数

    Returns:
        执行结果
    """
    import asyncio

    async def _execute():
        async with AsyncSessionLocal() as db:
            device = await DeviceManager.get_device(db, device_id)
            if not device:
                return {"success": False, "message": "设备不存在"}

            client = DeviceManager.get_api_client(device)

            try:
                # 根据命令类型调用不同的API
                if command == "backup_info":
                    result = client.backup_device_info()
                elif command == "random_info":
                    result = client.random_device_info()
                elif command == "get_clipboard":
                    result = client.get_clipboard()
                elif command == "set_clipboard":
                    content = params.get("content", "")
                    result = client.set_clipboard(content)
                elif command == "adb":
                    cmdline = params.get("cmdline", "")
                    result = client.execute_adb_command(cmdline)
                else:
                    result = {"code": 400, "error": f"未知命令: {command}"}

                client.close()

                return {
                    "success": result.get("code") == 200,
                    "device_id": device_id,
                    "command": command,
                    "result": result
                }

            except Exception as e:
                logger.error(f"执行设备命令失败: {device.device_name}, 命令: {command}, 错误: {str(e)}")
                client.close()
                return {
                    "success": False,
                    "device_id": device_id,
                    "command": command,
                    "error": str(e)
                }

    loop = asyncio.get_event_loop()
    return loop.run_until_complete(_execute())


@celery_app.task(name="app.tasks.device_tasks.batch_execute_command", bind=True)
def batch_execute_command(self, device_ids: List[int], command: str, params: dict = None):
    """
    批量在设备上执行命令

    Args:
        device_ids: 设备ID列表
        command: 命令名称
        params: 命令参数

    Returns:
        任务提交结果
    """
    results = []
    for device_id in device_ids:
        result = execute_device_command.delay(device_id, command, params)
        results.append(result)

    return {
        "total": len(device_ids),
        "command": command,
        "message": f"已提交 {len(device_ids)} 个命令执行任务"
    }
