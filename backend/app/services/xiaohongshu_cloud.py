"""
小红书自动化服务 - 基于云机ADB控制
通过魔云腾API直接控制云机上的小红书APP
"""
from typing import Optional, Dict, Any, List
from loguru import logger
import asyncio
import random
import json

from app.services.moyunteng_factory import MoyuntengClientFactory
from app.services.moyunteng_base import MoyuntengVersion


class XiaohongshuCloudAutomation:
    """小红书云机自动化操作类（基于ADB）"""

    def __init__(
        self,
        device_ip: str,
        device_port: int,
        api_version: str = "v2",
        v3_bridged_mode: bool = False,
    ):
        """
        初始化小红书自动化

        Args:
            device_ip: 云机IP
            device_port: 云机端口
            api_version: API版本 (v2 或 v3)
            v3_bridged_mode: v3是否为桥接模式
        """
        self.device_ip = device_ip
        self.device_port = device_port
        version = MoyuntengVersion.V2 if api_version == "v2" else MoyuntengVersion.V3
        self.client = MoyuntengClientFactory.create_client(
            device_ip,
            device_port,
            version=version,
            bridged_mode=v3_bridged_mode,
        )

        # 小红书APP包名
        self.package_name = "com.xingin.xhs"
        self.main_activity = "com.xingin.xhs/.activity.SplashActivity"

    async def close(self):
        """关闭客户端"""
        self.client.close()

    async def random_delay(self, min_seconds: float = 1.0, max_seconds: float = 3.0):
        """随机延迟"""
        delay = random.uniform(min_seconds, max_seconds)
        await asyncio.sleep(delay)

    # ==================== APP管理 ====================

    async def install_xiaohongshu(self, apk_path: str) -> bool:
        """
        安装小红书APP

        Args:
            apk_path: APK文件路径（云机上的路径）

        Returns:
            是否安装成功
        """
        try:
            logger.info(f"安装小红书APP: {apk_path}")

            # 使用ADB安装APK
            result = self.client.execute_adb_command(f"install {apk_path}")

            if result.get("code") == 200:
                logger.info("小红书APP安装成功")
                return True
            else:
                logger.error(f"安装失败: {result}")
                return False

        except Exception as e:
            logger.error(f"安装异常: {str(e)}")
            return False

    async def start_xiaohongshu(self) -> bool:
        """
        启动小红书APP

        Returns:
            是否启动成功
        """
        try:
            logger.info("启动小红书APP")

            # 启动APP
            result = self.client.execute_adb_command(
                f"shell am start -n {self.main_activity}"
            )

            if result.get("code") == 200:
                logger.info("小红书APP启动成功")
                await self.random_delay(3, 5)  # 等待APP启动
                return True
            else:
                logger.error(f"启动失败: {result}")
                return False

        except Exception as e:
            logger.error(f"启动异常: {str(e)}")
            return False

    async def stop_xiaohongshu(self) -> bool:
        """停止小红书APP"""
        try:
            result = self.client.execute_adb_command(
                f"shell am force-stop {self.package_name}"
            )
            return result.get("code") == 200
        except Exception as e:
            logger.error(f"停止APP异常: {str(e)}")
            return False

    # ==================== 基础操作 ====================

    async def tap(self, x: int, y: int):
        """
        点击屏幕

        Args:
            x: X坐标
            y: Y坐标
        """
        self.client.execute_adb_command(f"shell input tap {x} {y}")
        await self.random_delay(0.5, 1.5)

    async def input_text(self, text: str):
        """
        输入文字

        Args:
            text: 文本内容
        """
        # 需要对特殊字符进行转义
        escaped_text = text.replace(" ", "%s").replace("&", "\\&")
        self.client.execute_adb_command(f"shell input text '{escaped_text}'")
        await self.random_delay(0.5, 1.0)

    async def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int = 300):
        """
        滑动屏幕

        Args:
            x1, y1: 起始坐标
            x2, y2: 结束坐标
            duration: 持续时间（毫秒）
        """
        self.client.execute_adb_command(
            f"shell input swipe {x1} {y1} {x2} {y2} {duration}"
        )
        await self.random_delay(0.5, 1.0)

    async def press_back(self):
        """按返回键"""
        self.client.execute_adb_command("shell input keyevent 4")
        await self.random_delay(0.5, 1.0)

    async def press_home(self):
        """按Home键"""
        self.client.execute_adb_command("shell input keyevent 3")
        await self.random_delay(0.5, 1.0)

    async def take_screenshot(self, save_path: str = "/sdcard/screenshot.png") -> bytes:
        """
        截图

        Args:
            save_path: 保存路径

        Returns:
            截图数据
        """
        # 截图
        self.client.execute_adb_command(f"shell screencap -p {save_path}")

        # 下载截图
        screenshot_data = self.client.download_file(save_path)

        return screenshot_data

    # ==================== 小红书自动化操作 ====================

    async def auto_register(self, phone: str) -> Dict[str, Any]:
        """
        自动注册小红书账号

        Args:
            phone: 手机号

        Returns:
            注册结果
        """
        try:
            logger.info(f"开始自动注册: {phone}")

            # 1. 启动小红书
            if not await self.start_xiaohongshu():
                return {"success": False, "message": "启动APP失败"}

            # 2. 等待APP加载
            await self.random_delay(3, 5)

            # 3. 点击"我"（右下角）- 坐标需要根据实际屏幕调整
            await self.tap(650, 2200)  # 示例坐标
            await self.random_delay(2, 3)

            # 4. 点击"注册/登录"
            await self.tap(360, 1800)  # 示例坐标
            await self.random_delay(2, 3)

            # 5. 点击"手机号注册"
            await self.tap(360, 1000)  # 示例坐标
            await self.random_delay(1, 2)

            # 6. 输入手机号
            await self.tap(360, 800)  # 点击输入框
            await self.input_text(phone)
            await self.random_delay(1, 2)

            # 7. 点击"获取验证码"
            await self.tap(600, 800)  # 示例坐标
            await self.random_delay(2, 3)

            # 8. 等待用户手动输入验证码或使用短信接码平台
            # TODO: 集成短信接码平台API
            logger.info("等待验证码输入...")
            await asyncio.sleep(30)  # 等待30秒

            # 9. 点击"注册"
            await self.tap(360, 1200)  # 示例坐标
            await self.random_delay(3, 5)

            # 10. 检查是否注册成功（通过截图识别）
            screenshot = await self.take_screenshot()
            # TODO: 使用OCR识别是否注册成功

            logger.info(f"注册流程完成: {phone}")
            return {
                "success": True,
                "phone": phone,
                "message": "注册流程已执行，请检查结果"
            }

        except Exception as e:
            logger.error(f"注册异常: {str(e)}")
            return {
                "success": False,
                "phone": phone,
                "error": str(e)
            }

    async def auto_login(self, phone: str, verification_code: str) -> Dict[str, Any]:
        """
        自动登录

        Args:
            phone: 手机号
            verification_code: 验证码

        Returns:
            登录结果
        """
        try:
            logger.info(f"开始自动登录: {phone}")

            # 启动APP
            if not await self.start_xiaohongshu():
                return {"success": False, "message": "启动APP失败"}

            await self.random_delay(3, 5)

            # 点击"我"
            await self.tap(650, 2200)
            await self.random_delay(2, 3)

            # 点击"登录"
            await self.tap(360, 1800)
            await self.random_delay(2, 3)

            # 输入手机号
            await self.tap(360, 800)
            await self.input_text(phone)
            await self.random_delay(1, 2)

            # 点击"获取验证码"
            await self.tap(600, 800)
            await self.random_delay(2, 3)

            # 输入验证码
            await self.tap(360, 900)
            await self.input_text(verification_code)
            await self.random_delay(1, 2)

            # 点击"登录"
            await self.tap(360, 1200)
            await self.random_delay(3, 5)

            logger.info(f"登录流程完成: {phone}")
            return {"success": True, "phone": phone}

        except Exception as e:
            logger.error(f"登录异常: {str(e)}")
            return {"success": False, "error": str(e)}

    # ==================== 坐标配置 ====================

    # 注意：以下坐标需要根据实际设备屏幕分辨率调整
    # 可以通过截图+坐标工具来获取准确坐标

    COORDS = {
        "tab_me": (650, 2200),  # "我"标签
        "btn_login": (360, 1800),  # 登录按钮
        "input_phone": (360, 800),  # 手机号输入框
        "btn_get_code": (600, 800),  # 获取验证码按钮
        "input_code": (360, 900),  # 验证码输入框
        "btn_submit": (360, 1200),  # 提交按钮
    }
