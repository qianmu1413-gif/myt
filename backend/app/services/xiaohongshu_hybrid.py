"""
小红书混合自动化引擎
策略：UIAutomator2（主要） + 坐标点击（备用） + 本地OCR（兜底）
"""
import asyncio
import random
from typing import Optional, Dict, Any, Tuple
from loguru import logger

from app.services.moyunteng_factory import MoyuntengClientFactory
from app.services.moyunteng_base import MoyuntengVersion
from app.services.ocr_service import get_ocr_service

_U2_MODULE = None
_U2_IMPORT_ERROR = None


def _require_uiautomator2():
    global _U2_MODULE, _U2_IMPORT_ERROR
    if _U2_MODULE is not None:
        return _U2_MODULE
    if _U2_IMPORT_ERROR is None:
        try:
            import uiautomator2 as u2  # type: ignore
            _U2_MODULE = u2
        except Exception as exc:  # pragma: no cover - optional runtime dependency
            _U2_IMPORT_ERROR = exc
    if _U2_MODULE is None:
        raise RuntimeError(f"uiautomator2 未安装或不可用: {_U2_IMPORT_ERROR}")
    return _U2_MODULE


class XiaohongshuHybridAutomation:
    """小红书混合自动化操作类"""

    def __init__(
        self,
        device_ip: str,
        device_port: int,
        api_version: str = "v2",
        v3_bridged_mode: bool = False,
    ):
        """
        初始化混合自动化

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
        self.ocr_service = get_ocr_service()

        # UIAutomator2设备对象（延迟初始化）
        self._u2_device = None

        # 小红书APP信息
        self.package_name = "com.xingin.xhs"
        self.main_activity = "com.xingin.xhs/.activity.SplashActivity"

        # 备用坐标配置（720x1280分辨率）
        self.fallback_coords = {
            "tab_me": (650, 2200),
            "btn_login": (360, 1800),
            "input_phone": (360, 800),
            "btn_get_code": (600, 800),
            "input_code": (360, 900),
            "btn_submit": (360, 1200),
        }

    async def close(self):
        """关闭客户端"""
        self.client.close()

    async def random_delay(self, min_sec: float = 1.0, max_sec: float = 3.0):
        """随机延迟"""
        await asyncio.sleep(random.uniform(min_sec, max_sec))

    @property
    def d(self):
        """获取UIAutomator2设备对象"""
        if self._u2_device is None:
            try:
                self._u2_device = _require_uiautomator2().connect(f"{self.device_ip}:{self.device_port}")
                logger.info(f"UIAutomator2连接成功: {self.device_ip}:{self.device_port}")
            except Exception as e:
                logger.error(f"UIAutomator2连接失败: {str(e)}")
                raise
        return self._u2_device

    # ==================== 基础操作 ====================

    async def tap(self, x: int, y: int):
        """ADB坐标点击"""
        self.client.execute_adb_command(f"shell input tap {x} {y}")
        await asyncio.sleep(0.3)

    async def input_text(self, text: str):
        """ADB输入文字"""
        escaped_text = text.replace(" ", "%s").replace("&", "\\&")
        self.client.execute_adb_command(f"shell input text '{escaped_text}'")
        await asyncio.sleep(0.3)

    async def screenshot(self) -> bytes:
        """截图"""
        save_path = "/sdcard/screenshot.png"
        self.client.execute_adb_command(f"shell screencap -p {save_path}")
        return self.client.download_file(save_path)

    async def start_app(self, package: str, activity: str = None):
        """启动APP"""
        if activity:
            cmd = f"shell am start -n {package}/{activity}"
        else:
            cmd = f"shell monkey -p {package} -c android.intent.category.LAUNCHER 1"
        self.client.execute_adb_command(cmd)
        await self.random_delay(3, 5)

    async def stop_app(self, package: str):
        """停止APP"""
        self.client.execute_adb_command(f"shell am force-stop {package}")

    # ==================== 智能操作（三层降级）====================

    async def smart_click(
        self,
        resource_id: Optional[str] = None,
        text: Optional[str] = None,
        fallback_coords: Optional[Tuple[int, int]] = None
    ) -> bool:
        """
        智能点击：UIAutomator2 → 坐标 → OCR

        Args:
            resource_id: 控件资源ID
            text: 控件文本
            fallback_coords: 备用坐标

        Returns:
            是否成功
        """
        # 第一层：UIAutomator2
        try:
            if resource_id:
                element = self.d(resourceId=resource_id)
                if element.exists(timeout=2):
                    element.click()
                    logger.debug(f"UIAutomator2点击成功: {resource_id}")
                    await asyncio.sleep(0.5)
                    return True

            if text:
                element = self.d(text=text)
                if element.exists(timeout=2):
                    element.click()
                    logger.debug(f"UIAutomator2点击成功: {text}")
                    await asyncio.sleep(0.5)
                    return True

                # 尝试模糊匹配
                element = self.d(textContains=text)
                if element.exists(timeout=2):
                    element.click()
                    logger.debug(f"UIAutomator2模糊点击成功: {text}")
                    await asyncio.sleep(0.5)
                    return True

        except Exception as e:
            logger.warning(f"UIAutomator2点击失败: {str(e)}")

        # 第二层：坐标降级
        if fallback_coords:
            try:
                logger.info(f"降级到坐标点击: {fallback_coords}")
                await self.tap(*fallback_coords)
                return True
            except Exception as e:
                logger.warning(f"坐标点击失败: {str(e)}")

        # 第三层：OCR兜底
        if text:
            try:
                logger.info(f"降级到OCR识别: {text}")
                screenshot = await self.screenshot()
                pos = await self.ocr_service.find_text_position(screenshot, text)
                if pos:
                    await self.tap(*pos)
                    return True
            except Exception as e:
                logger.error(f"OCR识别失败: {str(e)}")

        logger.error(f"所有点击方式都失败")
        return False

    async def smart_input(
        self,
        text: str,
        resource_id: Optional[str] = None,
        fallback_coords: Optional[Tuple[int, int]] = None
    ) -> bool:
        """
        智能输入：UIAutomator2 → 坐标+ADB输入

        Args:
            text: 输入文本
            resource_id: 输入框资源ID
            fallback_coords: 备用坐标

        Returns:
            是否成功
        """
        # 第一层：UIAutomator2
        try:
            if resource_id:
                element = self.d(resourceId=resource_id)
                if element.exists(timeout=2):
                    element.set_text(text)
                    logger.debug(f"UIAutomator2输入成功: {resource_id}")
                    await asyncio.sleep(0.5)
                    return True
        except Exception as e:
            logger.warning(f"UIAutomator2输入失败: {str(e)}")

        # 第二层：坐标点击 + ADB输入
        if fallback_coords:
            try:
                logger.info(f"降级到坐标输入: {fallback_coords}")
                await self.tap(*fallback_coords)
                await asyncio.sleep(0.5)
                await self.input_text(text)
                return True
            except Exception as e:
                logger.error(f"坐标输入失败: {str(e)}")

        return False

    async def verify_screen_state(self, expected_text: str) -> bool:
        """
        验证屏幕状态（通过OCR）

        Args:
            expected_text: 期望出现的文本

        Returns:
            是否包含期望文本
        """
        try:
            screenshot = await self.screenshot()
            return await self.ocr_service.contains_text(screenshot, expected_text)
        except Exception as e:
            logger.error(f"屏幕状态验证失败: {str(e)}")
            return False

    # ==================== 小红书自动化流程 ====================

    async def start_xiaohongshu(self) -> bool:
        """启动小红书APP"""
        try:
            logger.info("启动小红书APP")
            await self.start_app(self.package_name, self.main_activity)
            return True
        except Exception as e:
            logger.error(f"启动APP失败: {str(e)}")
            return False

    async def stop_xiaohongshu(self) -> bool:
        """停止小红书APP"""
        try:
            await self.stop_app(self.package_name)
            return True
        except Exception as e:
            logger.error(f"停止APP失败: {str(e)}")
            return False

    async def auto_login_fast(
        self,
        phone: str,
        verification_code: str
    ) -> Dict[str, Any]:
        """
        快速登录（混合策略）

        Args:
            phone: 手机号
            verification_code: 验证码

        Returns:
            登录结果
        """
        try:
            logger.info(f"开始快速登录: {phone}")

            # 1. 启动APP
            if not await self.start_xiaohongshu():
                return {"success": False, "message": "启动APP失败"}

            # 2. 点击"我"标签
            await self.smart_click(
                text="我",
                fallback_coords=self.fallback_coords["tab_me"]
            )
            await self.random_delay(1.5, 2.5)

            # 3. 点击"登录"按钮
            await self.smart_click(
                text="登录",
                fallback_coords=self.fallback_coords["btn_login"]
            )
            await self.random_delay(1.5, 2.5)

            # 4. 输入手机号
            success = await self.smart_input(
                phone,
                resource_id=f"{self.package_name}:id/phone_input",
                fallback_coords=self.fallback_coords["input_phone"]
            )
            if not success:
                return {"success": False, "message": "输入手机号失败"}

            await self.random_delay(0.8, 1.5)

            # 5. 点击"获取验证码"
            await self.smart_click(
                text="获取验证码",
                fallback_coords=self.fallback_coords["btn_get_code"]
            )
            await self.random_delay(2, 3)

            # 6. 输入验证码
            success = await self.smart_input(
                verification_code,
                resource_id=f"{self.package_name}:id/code_input",
                fallback_coords=self.fallback_coords["input_code"]
            )
            if not success:
                return {"success": False, "message": "输入验证码失败"}

            await self.random_delay(0.8, 1.5)

            # 7. 点击"登录"提交
            await self.smart_click(
                text="登录",
                fallback_coords=self.fallback_coords["btn_submit"]
            )
            await self.random_delay(3, 5)

            # 8. 验证登录成功
            is_success = await self.verify_screen_state("我的")

            if is_success:
                logger.info(f"登录成功: {phone}")
                return {"success": True, "phone": phone}
            else:
                logger.warning(f"登录状态未确认: {phone}")
                return {"success": False, "message": "登录状态未确认"}

        except Exception as e:
            logger.error(f"登录异常: {str(e)}")
            return {"success": False, "error": str(e)}

    async def auto_register_fast(self, phone: str) -> Dict[str, Any]:
        """
        快速注册（混合策略）

        Args:
            phone: 手机号

        Returns:
            注册结果
        """
        try:
            logger.info(f"开始快速注册: {phone}")

            # 1. 启动APP
            if not await self.start_xiaohongshu():
                return {"success": False, "message": "启动APP失败"}

            # 2. 点击"我"标签
            await self.smart_click(
                text="我",
                fallback_coords=self.fallback_coords["tab_me"]
            )
            await self.random_delay(1.5, 2.5)

            # 3. 点击"注册/登录"
            await self.smart_click(
                text="注册",
                fallback_coords=self.fallback_coords["btn_login"]
            )
            await self.random_delay(1.5, 2.5)

            # 4. 输入手机号
            success = await self.smart_input(
                phone,
                resource_id=f"{self.package_name}:id/phone_input",
                fallback_coords=self.fallback_coords["input_phone"]
            )
            if not success:
                return {"success": False, "message": "输入手机号失败"}

            await self.random_delay(0.8, 1.5)

            # 5. 点击"获取验证码"
            await self.smart_click(
                text="获取验证码",
                fallback_coords=self.fallback_coords["btn_get_code"]
            )
            await self.random_delay(2, 3)

            logger.info(f"注册流程已启动，等待验证码: {phone}")
            return {
                "success": True,
                "phone": phone,
                "message": "已发送验证码，请调用 complete_register 完成注册"
            }

        except Exception as e:
            logger.error(f"注册异常: {str(e)}")
            return {"success": False, "error": str(e)}

    async def complete_register(self, verification_code: str) -> Dict[str, Any]:
        """
        完成注册（输入验证码后调用）

        Args:
            verification_code: 验证码

        Returns:
            注册结果
        """
        try:
            # 1. 输入验证码
            success = await self.smart_input(
                verification_code,
                resource_id=f"{self.package_name}:id/code_input",
                fallback_coords=self.fallback_coords["input_code"]
            )
            if not success:
                return {"success": False, "message": "输入验证码失败"}

            await self.random_delay(0.8, 1.5)

            # 2. 点击"注册"
            await self.smart_click(
                text="注册",
                fallback_coords=self.fallback_coords["btn_submit"]
            )
            await self.random_delay(3, 5)

            # 3. 验证注册成功
            is_success = await self.verify_screen_state("我的")

            if is_success:
                logger.info("注册成功")
                return {"success": True}
            else:
                return {"success": False, "message": "注册状态未确认"}

        except Exception as e:
            logger.error(f"完成注册异常: {str(e)}")
            return {"success": False, "error": str(e)}

    async def auto_register_with_captcha(self, phone: str) -> Dict[str, Any]:
        """
        自动注册（包含验证码识别）

        Args:
            phone: 手机号

        Returns:
            注册结果
        """
        try:
            logger.info(f"开始自动注册（含验证码识别）: {phone}")

            # 1. 启动注册流程
            result = await self.auto_register_fast(phone)
            if not result.get("success"):
                return result

            # 2. 等待验证码界面加载
            await self.random_delay(2, 3)

            # 3. 截图识别验证码
            screenshot = await self.screenshot()
            code = await self.ocr_service.recognize_captcha(screenshot)

            if not code:
                logger.error("验证码识别失败")
                return {"success": False, "message": "验证码识别失败"}

            logger.info(f"识别到验证码: {code}")

            # 4. 完成注册
            return await self.complete_register(code)

        except Exception as e:
            logger.error(f"自动注册异常: {str(e)}")
            return {"success": False, "error": str(e)}
