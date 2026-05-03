"""
小红书相关的Celery任务
"""
from celery import Task
from loguru import logger
from typing import List, Optional

from app.tasks.celery_app import celery_app
from app.database import AsyncSessionLocal
from app.services.account_manager import AccountManager
from app.services.device_manager import DeviceManager
from app.services.xiaohongshu import XiaohongshuAutomation
from app.models.account import AccountStatus


@celery_app.task(name="app.tasks.xiaohongshu_tasks.login_xiaohongshu_account", bind=True)
def login_xiaohongshu_account(self, account_id: int, phone: str, verification_code: str):
    """
    小红书账号登录

    Args:
        account_id: 账号ID
        phone: 手机号
        verification_code: 验证码
    """
    import asyncio

    async def _login():
        async with AsyncSessionLocal() as db:
            # 获取账号
            account = await AccountManager.get_account(db, account_id)
            if not account:
                return {"success": False, "message": "账号不存在"}

            # 获取绑定的设备
            if not account.device_id:
                return {"success": False, "message": "账号未绑定设备"}

            device = await DeviceManager.get_device(db, account.device_id)
            if not device:
                return {"success": False, "message": "设备不存在"}

            # 创建小红书自动化实例
            xhs = XiaohongshuAutomation(device.ip_address, device.api_port)

            try:
                # 初始化浏览器
                await xhs.init_browser(headless=True)

                # 登录
                success = await xhs.login_with_phone(phone, verification_code)

                if success:
                    # 更新账号状态
                    await AccountManager.update_account(db, account_id, {
                        "status": AccountStatus.ACTIVE
                    })
                    await AccountManager.update_login_time(db, account_id)

                    logger.info(f"账号登录成功: {phone}")
                    return {
                        "success": True,
                        "account_id": account_id,
                        "phone": phone
                    }
                else:
                    logger.warning(f"账号登录失败: {phone}")
                    return {
                        "success": False,
                        "account_id": account_id,
                        "phone": phone,
                        "message": "登录失败"
                    }

            except Exception as e:
                logger.error(f"登录异常: {phone}, 错误: {str(e)}")
                return {
                    "success": False,
                    "account_id": account_id,
                    "phone": phone,
                    "error": str(e)
                }
            finally:
                await xhs.close()

    loop = asyncio.get_event_loop()
    return loop.run_until_complete(_login())


@celery_app.task(name="app.tasks.xiaohongshu_tasks.publish_xiaohongshu_note", bind=True)
def publish_xiaohongshu_note(self, account_id: int, title: str, content: str,
                             images: List[str], tags: Optional[List[str]] = None):
    """
    发布小红书笔记

    Args:
        account_id: 账号ID
        title: 标题
        content: 内容
        images: 图片路径列表
        tags: 标签列表
    """
    import asyncio

    async def _publish():
        async with AsyncSessionLocal() as db:
            # 获取账号
            account = await AccountManager.get_account(db, account_id)
            if not account or not account.device_id:
                return {"success": False, "message": "账号不存在或未绑定设备"}

            device = await DeviceManager.get_device(db, account.device_id)
            if not device:
                return {"success": False, "message": "设备不存在"}

            # 创建小红书自动化实例
            xhs = XiaohongshuAutomation(device.ip_address, device.api_port)

            try:
                await xhs.init_browser(headless=True)

                # 发布笔记
                success = await xhs.publish_note(title, content, images, tags)

                if success:
                    # 更新笔记数
                    await AccountManager.update_account_stats(
                        db, account_id,
                        notes_count=account.notes_count + 1
                    )

                    logger.info(f"发布笔记成功: {title}")
                    return {
                        "success": True,
                        "account_id": account_id,
                        "title": title
                    }
                else:
                    return {
                        "success": False,
                        "account_id": account_id,
                        "message": "发布失败"
                    }

            except Exception as e:
                logger.error(f"发布笔记异常: {str(e)}")
                return {
                    "success": False,
                    "account_id": account_id,
                    "error": str(e)
                }
            finally:
                await xhs.close()

    loop = asyncio.get_event_loop()
    return loop.run_until_complete(_publish())


@celery_app.task(name="app.tasks.xiaohongshu_tasks.like_xiaohongshu_note", bind=True)
def like_xiaohongshu_note(self, account_id: int, note_url: str):
    """点赞小红书笔记"""
    import asyncio

    async def _like():
        async with AsyncSessionLocal() as db:
            account = await AccountManager.get_account(db, account_id)
            if not account or not account.device_id:
                return {"success": False, "message": "账号不存在或未绑定设备"}

            device = await DeviceManager.get_device(db, account.device_id)
            xhs = XiaohongshuAutomation(device.ip_address, device.api_port)

            try:
                await xhs.init_browser(headless=True)
                success = await xhs.like_note(note_url)

                return {
                    "success": success,
                    "account_id": account_id,
                    "note_url": note_url
                }
            finally:
                await xhs.close()

    loop = asyncio.get_event_loop()
    return loop.run_until_complete(_like())


@celery_app.task(name="app.tasks.xiaohongshu_tasks.comment_xiaohongshu_note", bind=True)
def comment_xiaohongshu_note(self, account_id: int, note_url: str, comment: str):
    """评论小红书笔记"""
    import asyncio

    async def _comment():
        async with AsyncSessionLocal() as db:
            account = await AccountManager.get_account(db, account_id)
            if not account or not account.device_id:
                return {"success": False, "message": "账号不存在或未绑定设备"}

            device = await DeviceManager.get_device(db, account.device_id)
            xhs = XiaohongshuAutomation(device.ip_address, device.api_port)

            try:
                await xhs.init_browser(headless=True)
                success = await xhs.comment_note(note_url, comment)

                return {
                    "success": success,
                    "account_id": account_id,
                    "note_url": note_url
                }
            finally:
                await xhs.close()

    loop = asyncio.get_event_loop()
    return loop.run_until_complete(_comment())


@celery_app.task(name="app.tasks.xiaohongshu_tasks.follow_xiaohongshu_user", bind=True)
def follow_xiaohongshu_user(self, account_id: int, user_url: str):
    """关注小红书用户"""
    import asyncio

    async def _follow():
        async with AsyncSessionLocal() as db:
            account = await AccountManager.get_account(db, account_id)
            if not account or not account.device_id:
                return {"success": False, "message": "账号不存在或未绑定设备"}

            device = await DeviceManager.get_device(db, account.device_id)
            xhs = XiaohongshuAutomation(device.ip_address, device.api_port)

            try:
                await xhs.init_browser(headless=True)
                success = await xhs.follow_user(user_url)

                return {
                    "success": success,
                    "account_id": account_id,
                    "user_url": user_url
                }
            finally:
                await xhs.close()

    loop = asyncio.get_event_loop()
    return loop.run_until_complete(_follow())


@celery_app.task(name="app.tasks.xiaohongshu_tasks.养号_task", bind=True)
def 养号_task(self, account_id: int, days: int = 7):
    """养号任务"""
    import asyncio

    async def _养号():
        async with AsyncSessionLocal() as db:
            account = await AccountManager.get_account(db, account_id)
            if not account or not account.device_id:
                return {"success": False, "message": "账号不存在或未绑定设备"}

            device = await DeviceManager.get_device(db, account.device_id)
            xhs = XiaohongshuAutomation(device.ip_address, device.api_port)

            try:
                await xhs.init_browser(headless=True)
                await xhs.养号(days=days)

                return {
                    "success": True,
                    "account_id": account_id,
                    "days": days
                }
            finally:
                await xhs.close()

    loop = asyncio.get_event_loop()
    return loop.run_until_complete(_养号())
