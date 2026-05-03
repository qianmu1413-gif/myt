"""
小红书最简单高效自动化引擎
策略：坐标点击（主要） + 本地OCR（验证码识别和状态校验）
无需UIAutomator2，最安全，不会被检测
"""
import asyncio
import random
import re
import xml.etree.ElementTree as ET
from typing import Optional, Dict, Any, Tuple, List
from urllib.parse import unquote_plus
from loguru import logger

from app.services.moyunteng_factory import MoyuntengClientFactory
from app.services.moyunteng_base import MoyuntengVersion
from app.services.ocr_service import get_ocr_service


class XiaohongshuSimpleAutomation:
    """小红书简单高效自动化操作类"""

    def __init__(
        self,
        device_ip: str,
        device_port: int,
        api_version: str = "v2",
        v3_bridged_mode: bool = False,
    ):
        """
        初始化自动化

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

        # 小红书APP信息
        self.package_name = "com.xingin.xhs"
        self.main_activity = "com.xingin.xhs/.index.v2.IndexActivityV2"
        self.screen_width = 1080
        self.screen_height = 2340

        # 坐标配置（720x1280分辨率）
        self.coords = {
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
        """随机延迟（模拟人类操作）"""
        delay = random.uniform(min_sec, max_sec)
        await asyncio.sleep(delay)

    # ==================== 基础操作 ====================

    async def tap(self, x: int, y: int, add_random: bool = True):
        """
        点击屏幕

        Args:
            x, y: 坐标
            add_random: 是否添加随机偏移（模拟人类）
        """
        if add_random:
            # 随机偏移±5像素
            x += random.randint(-5, 5)
            y += random.randint(-5, 5)

        self.client.execute_adb_command(f"input tap {x} {y}")
        await asyncio.sleep(0.3)

    async def input_text(self, text: str):
        """输入文字"""
        escaped_text = text.replace(" ", "%s").replace("&", "\\&")
        self.client.execute_adb_command(f"input text '{escaped_text}'")
        await asyncio.sleep(0.3)

    async def screenshot(self) -> bytes:
        """截图"""
        save_path = "/sdcard/screenshot.png"
        self.client.execute_adb_command(f"screencap -p {save_path}")
        return self.client.download_file(save_path)

    def _decode_adb_ret(self, response: Optional[Dict[str, Any]]) -> str:
        if not response:
            return ""
        raw_text = response.get("ret") or response.get("data") or ""
        if not isinstance(raw_text, str):
            return ""
        return unquote_plus(raw_text)

    async def dump_hierarchy(self) -> Optional[str]:
        """导出当前界面层级，供内容类型和按钮位置识别使用。"""
        remote_path = "/sdcard/xhs_ui_dump.xml"
        try:
            self.client.execute_adb_command(f"uiautomator dump --compressed {remote_path}")
            await asyncio.sleep(0.6)
            content = self.client.download_file(remote_path)
            xml_text = content.decode("utf-8", errors="ignore")
            if "<hierarchy" in xml_text:
                return xml_text
        except Exception as exc:
            logger.debug(f"导出界面层级失败: {exc}")
        try:
            cat_result = self.client.execute_adb_command(f"cat {remote_path}")
            xml_text = self._decode_adb_ret(cat_result)
            if "<hierarchy" in xml_text:
                return xml_text
        except Exception as exc:
            logger.debug(f"通过ADB读取界面层级失败: {exc}")
        return None

    def _iter_nodes(self, xml_text: str):
        root = ET.fromstring(xml_text)
        return root.iter("node")

    def _parse_bounds(self, raw_bounds: str) -> Tuple[int, int, int, int]:
        left_top, right_bottom = raw_bounds.split("][")
        x1, y1 = left_top.lstrip("[").split(",")
        x2, y2 = right_bottom.rstrip("]").split(",")
        return int(x1), int(y1), int(x2), int(y2)

    def _infer_screen_size(self, xml_text: str) -> Tuple[int, int]:
        max_x = 1080
        max_y = 2340
        try:
            for node in self._iter_nodes(xml_text):
                bounds_raw = node.attrib.get("bounds")
                if not bounds_raw:
                    continue
                _, _, x2, y2 = self._parse_bounds(bounds_raw)
                max_x = max(max_x, x2)
                max_y = max(max_y, y2)
        except Exception:
            pass
        return max_x, max_y

    async def detect_detail_content_type(self) -> Tuple[str, Optional[str]]:
        """识别详情页是视频还是图文。"""
        xml_text = await self.dump_hierarchy()
        if not xml_text:
            logger.warning("详情页层级导出失败，内容类型识别为 unknown")
            return "unknown", None

        video_markers = ["TextureView", "SurfaceView", "VideoView", "ijk", "ExoPlayer"]
        if any(marker in xml_text for marker in video_markers):
            return "video", xml_text
        return "note", xml_text

    async def detect_feed_primary_content_type(self) -> Tuple[str, Optional[str]]:
        xml_text = await self.dump_hierarchy()
        if not xml_text:
            return "unknown", None
        video_markers = ["TextureView", "SurfaceView", "VideoView", "ijk", "ExoPlayer"]
        if any(marker in xml_text for marker in video_markers):
            return "video", xml_text
        return "note", xml_text

    def _find_action_button_in_xml(
        self,
        xml_text: Optional[str],
        prefixes: List[str],
        *,
        min_y_ratio: float = 0.42,
        min_x_ratio: float = 0.30,
        max_y_ratio: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        if not xml_text:
            return None

        width, height = self._infer_screen_size(xml_text)
        candidates = []
        for node in self._iter_nodes(xml_text):
            label = (node.attrib.get("content-desc", "").strip() or node.attrib.get("text", "").strip())
            if not label or not any(label.startswith(prefix) for prefix in prefixes):
                continue
            bounds_raw = node.attrib.get("bounds")
            if not bounds_raw:
                continue
            x1, y1, x2, y2 = self._parse_bounds(bounds_raw)
            if y1 < int(height * min_y_ratio):
                continue
            if max_y_ratio is not None and y2 > int(height * max_y_ratio):
                continue
            if x1 < int(width * min_x_ratio):
                continue
            candidates.append((y1, x1, {"label": label, "bounds": (x1, y1, x2, y2)}))

        if not candidates:
            return None
        return sorted(candidates)[0][2]

    async def _find_action_button(
        self,
        prefixes: List[str],
        *,
        min_y_ratio: float = 0.42,
        min_x_ratio: float = 0.30,
        max_y_ratio: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        xml_text = await self.dump_hierarchy()
        return self._find_action_button_in_xml(
            xml_text,
            prefixes,
            min_y_ratio=min_y_ratio,
            min_x_ratio=min_x_ratio,
            max_y_ratio=max_y_ratio,
        )

    async def _tap_bounds(self, bounds: Tuple[int, int, int, int]) -> None:
        x1, y1, x2, y2 = bounds
        tap_x = x1 + int((x2 - x1) * random.uniform(0.40, 0.62))
        tap_y = y1 + int((y2 - y1) * random.uniform(0.38, 0.62))
        await self.tap(tap_x, tap_y, add_random=False)

    async def _ensure_action_active(
        self,
        inactive_prefixes: List[str],
        active_prefixes: List[str],
        *,
        min_y_ratio: float = 0.42,
        min_x_ratio: float = 0.30,
        max_y_ratio: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        active = await self._find_action_button(
            active_prefixes,
            min_y_ratio=min_y_ratio,
            min_x_ratio=min_x_ratio,
            max_y_ratio=max_y_ratio,
        )
        if active:
            return {"state": "already_active", "label": active["label"]}

        inactive = await self._find_action_button(
            inactive_prefixes,
            min_y_ratio=min_y_ratio,
            min_x_ratio=min_x_ratio,
            max_y_ratio=max_y_ratio,
        )
        if not inactive:
            return None

        await self._tap_bounds(inactive["bounds"])
        await self.random_delay(1.0, 1.8)

        active_after = await self._find_action_button(
            active_prefixes,
            min_y_ratio=min_y_ratio,
            min_x_ratio=min_x_ratio,
            max_y_ratio=max_y_ratio,
        )
        if active_after:
            return {"state": "activated", "label": active_after["label"]}
        return None

    def _snapshot_detail_actions(self, content_type: str, xml_text: Optional[str]) -> Dict[str, str]:
        if content_type == "video":
            action_specs = {
                "like": (["已点赞", "已赞", "点赞", "赞"], 0.22, 0.72, 0.88),
                "collect": (["已收藏", "收藏"], 0.22, 0.72, 0.88),
                "comment": (["评论", "说点什么", "留下你的评论"], 0.22, 0.60, 0.90),
            }
        else:
            action_specs = {
                "like": (["已点赞", "已赞", "点赞", "赞"], 0.70, 0.35, None),
                "collect": (["已收藏", "收藏"], 0.70, 0.35, None),
                "comment": (["评论", "说点什么", "留下你的评论"], 0.70, 0.18, None),
            }

        snapshot: Dict[str, str] = {}
        for name, (prefixes, min_y_ratio, min_x_ratio, max_y_ratio) in action_specs.items():
            button = self._find_action_button_in_xml(
                xml_text,
                prefixes,
                min_y_ratio=min_y_ratio,
                min_x_ratio=min_x_ratio,
                max_y_ratio=max_y_ratio,
            )
            if button:
                snapshot[name] = button["label"]
        return snapshot

    def _has_multi_images(self, xml_text: Optional[str]) -> bool:
        if not xml_text:
            return False
        if "图片,第" in xml_text and "共" in xml_text and "张" in xml_text:
            return True
        return bool(re.search(r'(?<!\d)\d+/\d+(?!\d)', xml_text))

    async def _gallery_swipe(self, xml_text: Optional[str]) -> None:
        width, height = self._infer_screen_size(xml_text or "")
        y = int(height * random.uniform(0.42, 0.50))
        x1 = int(width * random.uniform(0.80, 0.88))
        x2 = int(width * random.uniform(0.18, 0.28))
        await self.swipe(x1, y, x2, y, duration=random.randint(220, 380))

    async def press_back(self):
        self.client.execute_adb_command("input keyevent 4")
        await asyncio.sleep(0.5)

    async def engage_opened_detail(self) -> Dict[str, Any]:
        """
        进入详情后，先识别视频/图文，再按不同方式处理。
        图文：短停留 + 可翻图 + 底部点赞/收藏
        视频：多停留观看 + 仅尝试视频点赞，不做图文翻图
        """
        content_type, xml_text = await self.detect_detail_content_type()
        result = {
            "content_type": content_type,
            "detail_like_count": 0,
            "detail_collect_count": 0,
            "gallery_swipes": 0,
            "action_snapshot": self._snapshot_detail_actions(content_type, xml_text),
            "comment_entry_found": False,
        }
        result["comment_entry_found"] = "comment" in result["action_snapshot"]
        logger.info(f"详情页识别结果: {content_type}")
        if result["action_snapshot"]:
            logger.info(f"详情按钮识别: {result['action_snapshot']}")

        if content_type == "video":
            logger.info("视频详情仅做停留和按钮识别，不在视频页上下切换")
            await self.random_delay(5, 9)
            if random.random() < 0.16:
                like_result = await self._ensure_action_active(
                    ["点赞", "赞"],
                    ["已点赞", "已赞"],
                    min_y_ratio=0.22,
                    min_x_ratio=0.72,
                    max_y_ratio=0.88,
                )
                if like_result and like_result.get("state") == "activated":
                    result["detail_like_count"] = 1
            if random.random() < 0.05:
                collect_result = await self._ensure_action_active(
                    ["收藏"],
                    ["已收藏"],
                    min_y_ratio=0.22,
                    min_x_ratio=0.72,
                    max_y_ratio=0.88,
                )
                if collect_result and collect_result.get("state") == "activated":
                    result["detail_collect_count"] = 1
            await self.random_delay(1.0, 2.0)
        else:
            await self.random_delay(3, 6)
            if self._has_multi_images(xml_text):
                swipe_total = random.randint(1, 2)
                for _ in range(swipe_total):
                    await self._gallery_swipe(xml_text)
                    result["gallery_swipes"] += 1
                    await self.random_delay(0.8, 1.4)
            if random.random() < 0.22:
                like_result = await self._ensure_action_active(
                    ["点赞", "赞"],
                    ["已点赞", "已赞"],
                    min_y_ratio=0.70,
                    min_x_ratio=0.35,
                )
                if like_result and like_result.get("state") == "activated":
                    result["detail_like_count"] = 1
            if random.random() < 0.10:
                collect_result = await self._ensure_action_active(
                    ["收藏"],
                    ["已收藏"],
                    min_y_ratio=0.70,
                    min_x_ratio=0.35,
                )
                if collect_result and collect_result.get("state") == "activated":
                    result["detail_collect_count"] = 1
            await self.random_delay(1.0, 2.0)

        return result

    async def start_app(self):
        """启动小红书APP"""
        result = self.client.execute_adb_command(
            f"am start -n {self.main_activity}"
        )
        ret_text = self._decode_adb_ret(result)
        if "does not exist" in ret_text or "Error type" in ret_text:
            logger.warning(f"显式Activity启动失败，改用monkey兜底: {ret_text.strip()}")
            self.client.execute_adb_command(
                f"monkey -p {self.package_name} -c android.intent.category.LAUNCHER 1"
            )
        await self.random_delay(3, 5)

    async def stop_app(self):
        """停止小红书APP"""
        self.client.execute_adb_command(
            f"am force-stop {self.package_name}"
        )

    # ==================== 智能操作 ====================

    async def smart_tap(
        self,
        coord_key: str,
        verify_text: Optional[str] = None
    ) -> bool:
        """
        智能点击：坐标点击 + 可选的OCR验证

        Args:
            coord_key: 坐标键名
            verify_text: 验证文本（点击后应该出现的文字）

        Returns:
            是否成功
        """
        # 点击
        x, y = self.coords.get(coord_key, (0, 0))
        if x == 0:
            logger.error(f"坐标未配置: {coord_key}")
            return False

        await self.tap(x, y)

        # 可选验证
        if verify_text:
            await asyncio.sleep(1)
            screenshot = await self.screenshot()
            if await self.ocr_service.contains_text(screenshot, verify_text):
                logger.debug(f"验证成功: {verify_text}")
                return True
            else:
                logger.warning(f"验证失败: 未找到 {verify_text}")
                return False

        return True

    async def smart_input(
        self,
        text: str,
        coord_key: str
    ) -> bool:
        """
        智能输入：点击输入框 + 输入文字

        Args:
            text: 输入文本
            coord_key: 输入框坐标键名

        Returns:
            是否成功
        """
        # 点击输入框
        x, y = self.coords.get(coord_key, (0, 0))
        if x == 0:
            logger.error(f"坐标未配置: {coord_key}")
            return False

        await self.tap(x, y)
        await asyncio.sleep(0.5)

        # 输入文字
        await self.input_text(text)
        return True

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

    async def find_and_tap_by_ocr(self, text: str) -> bool:
        """
        通过OCR查找文本并点击（备用方案）

        Args:
            text: 要查找的文本

        Returns:
            是否成功
        """
        try:
            screenshot = await self.screenshot()
            pos = await self.ocr_service.find_text_position(screenshot, text)
            if pos:
                await self.tap(*pos, add_random=True)
                return True
            return False
        except Exception as e:
            logger.error(f"OCR查找点击失败: {str(e)}")
            return False

    # ==================== 小红书自动化流程 ====================

    async def auto_login_fast(
        self,
        phone: str,
        verification_code: str
    ) -> Dict[str, Any]:
        """
        快速登录

        Args:
            phone: 手机号
            verification_code: 验证码

        Returns:
            登录结果
        """
        try:
            logger.info(f"开始快速登录: {phone}")

            # 1. 启动APP
            await self.start_app()

            # 2. 点击"我"标签
            await self.smart_tap("tab_me")
            await self.random_delay(1.5, 2.5)

            # 3. 点击"登录"按钮
            await self.smart_tap("btn_login")
            await self.random_delay(1.5, 2.5)

            # 4. 输入手机号
            success = await self.smart_input(phone, "input_phone")
            if not success:
                return {"success": False, "message": "输入手机号失败"}

            await self.random_delay(0.8, 1.5)

            # 5. 点击"获取验证码"
            await self.smart_tap("btn_get_code")
            await self.random_delay(2, 3)

            # 6. 输入验证码
            success = await self.smart_input(verification_code, "input_code")
            if not success:
                return {"success": False, "message": "输入验证码失败"}

            await self.random_delay(0.8, 1.5)

            # 7. 点击"登录"提交
            await self.smart_tap("btn_submit")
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
        快速注册（发送验证码）

        Args:
            phone: 手机号

        Returns:
            注册结果
        """
        try:
            logger.info(f"开始快速注册: {phone}")

            # 1. 启动APP
            await self.start_app()

            # 2. 点击"我"标签
            await self.smart_tap("tab_me")
            await self.random_delay(1.5, 2.5)

            # 3. 点击"注册/登录"
            await self.smart_tap("btn_login")
            await self.random_delay(1.5, 2.5)

            # 4. 输入手机号
            success = await self.smart_input(phone, "input_phone")
            if not success:
                return {"success": False, "message": "输入手机号失败"}

            await self.random_delay(0.8, 1.5)

            # 5. 点击"获取验证码"
            await self.smart_tap("btn_get_code")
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
            success = await self.smart_input(verification_code, "input_code")
            if not success:
                return {"success": False, "message": "输入验证码失败"}

            await self.random_delay(0.8, 1.5)

            # 2. 点击"注册"
            await self.smart_tap("btn_submit")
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

    async def auto_register_with_ocr_captcha(self, phone: str) -> Dict[str, Any]:
        """
        自动注册（包含OCR验证码识别）

        Args:
            phone: 手机号

        Returns:
            注册结果
        """
        try:
            logger.info(f"开始自动注册（含OCR验证码识别）: {phone}")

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

    # ==================== 坐标配置管理 ====================

    def update_coords(self, new_coords: Dict[str, Tuple[int, int]]):
        """
        更新坐标配置

        Args:
            new_coords: 新坐标字典
        """
        self.coords.update(new_coords)
        logger.info(f"坐标已更新: {new_coords}")

    def get_coords_for_resolution(self, resolution: str) -> Dict[str, Tuple[int, int]]:
        """
        获取指定分辨率的坐标

        Args:
            resolution: 分辨率（如 "720x1280", "1080x1920"）

        Returns:
            坐标字典
        """
        if resolution == "720x1280":
            return {
                "tab_me": (650, 2200),
                "btn_login": (360, 1800),
                "input_phone": (360, 800),
                "btn_get_code": (600, 800),
                "input_code": (360, 900),
                "btn_submit": (360, 1200),
            }
        elif resolution == "1080x1920":
            return {
                "tab_me": (975, 3300),
                "btn_login": (540, 2700),
                "input_phone": (540, 1200),
                "btn_get_code": (900, 1200),
                "input_code": (540, 1350),
                "btn_submit": (540, 1800),
            }
        else:
            logger.warning(f"不支持的分辨率: {resolution}，使用默认720x1280")
            return self.coords

    # ==================== 养号功能 ====================

    async def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int = 300):
        """滑动屏幕"""
        x2 += random.randint(-10, 10)
        y2 += random.randint(-10, 10)
        duration += random.randint(-50, 50)

        self.client.execute_adb_command(
            f"input swipe {x1} {y1} {x2} {y2} {duration}"
        )
        await asyncio.sleep(0.5)

    async def swipe_up(self, distance: int = 500):
        """向上滑动（刷新内容）"""
        start_x = self.screen_width // 2
        start_y = self.screen_height - 260
        end_y = start_y - distance
        await self.swipe(start_x, start_y, start_x, end_y, duration=300)

    async def quick_like(self):
        """快速点赞（双击屏幕）"""
        x = self.screen_width // 2 + random.randint(-80, 80)
        y = int(self.screen_height * 0.45) + random.randint(-140, 140)

        await self.tap(x, y, add_random=False)
        await asyncio.sleep(0.1)
        await self.tap(x, y, add_random=False)

    async def browse_feed(self, duration_minutes: int = 5) -> Dict[str, Any]:
        """
        浏览首页信息流（养号核心）

        Args:
            duration_minutes: 浏览时长（分钟）

        Returns:
            浏览统计
        """
        from datetime import datetime

        logger.info(f"开始浏览首页，时长: {duration_minutes}分钟")

        start_time = datetime.now()
        end_time = start_time.timestamp() + duration_minutes * 60

        browse_count = 0
        like_count = 0
        note_detail_count = 0
        video_detail_count = 0
        detail_like_count = 0
        detail_collect_count = 0
        skipped_video_cards = 0

        while datetime.now().timestamp() < end_time:
            remaining_seconds = max(0, int(end_time - datetime.now().timestamp()))
            swipe_distance = random.randint(400, 600)
            logger.info(
                f"[首页养号] 第{browse_count + 1}刷开始 | 剩余约{remaining_seconds}s | 上滑距离={swipe_distance}"
            )
            await self.swipe_up(distance=swipe_distance)
            browse_count += 1

            read_delay = random.uniform(2, 5)
            await asyncio.sleep(read_delay)
            feed_type, _ = await self.detect_feed_primary_content_type()
            logger.info(f"[首页养号] 第{browse_count}刷当前卡片识别: {feed_type}")

            homepage_like = False
            if feed_type != "video" and random.random() < 0.3:
                await self.quick_like()
                like_count += 1
                homepage_like = True
                await self.random_delay(1, 2)

            detail_summary = "未进详情"
            enter_roll = random.random()
            should_enter_detail = False
            if feed_type == "video":
                if enter_roll < 0.03:
                    should_enter_detail = True
                    logger.info(f"[首页养号] 第{browse_count}刷当前卡片疑似视频，本次进入做视频按钮识别")
                elif enter_roll < 0.10:
                    skipped_video_cards += 1
                    detail_summary = "跳过视频卡片"
                    logger.info(f"[首页养号] 第{browse_count}刷当前卡片疑似视频，按图文优先策略跳过")
            elif enter_roll < 0.12:
                should_enter_detail = True
                logger.info(f"[首页养号] 第{browse_count}刷进入图文详情页")

            if should_enter_detail:
                await self.tap(self.screen_width // 2, int(self.screen_height * 0.45))
                await self.random_delay(1.8, 3.0)
                detail_result = await self.engage_opened_detail()
                content_type = detail_result.get("content_type", "unknown")
                if content_type == "video":
                    video_detail_count += 1
                elif content_type == "note":
                    note_detail_count += 1
                detail_like_count += detail_result.get("detail_like_count", 0)
                detail_collect_count += detail_result.get("detail_collect_count", 0)
                action_snapshot = detail_result.get("action_snapshot", {}) or {}
                action_summary = ",".join(f"{k}:{v}" for k, v in action_snapshot.items()) or "无按钮"
                detail_summary = (
                    f"进详情:{content_type}"
                    f"/翻图{detail_result.get('gallery_swipes', 0)}"
                    f"/详情点赞{detail_result.get('detail_like_count', 0)}"
                    f"/详情收藏{detail_result.get('detail_collect_count', 0)}"
                    f"/按钮{action_summary}"
                )
                await self.press_back()
                await self.random_delay(1, 2)

            cool_down = random.uniform(1, 3)
            await asyncio.sleep(cool_down)
            logger.info(
                f"[首页养号] 第{browse_count}刷完成 | 阅读{read_delay:.1f}s | 首页点赞={'是' if homepage_like else '否'}"
                f" | {detail_summary} | 冷却{cool_down:.1f}s"
                f" | 累计浏览{browse_count}/首页赞{like_count}/图文详情{note_detail_count}/视频详情{video_detail_count}"
                f"/详情赞{detail_like_count}/详情藏{detail_collect_count}/跳过视频{skipped_video_cards}"
            )

        logger.info(f"浏览完成: 浏览{browse_count}次, 点赞{like_count}次")
        return {
            "browse_count": browse_count,
            "like_count": like_count,
            "note_detail_count": note_detail_count,
            "video_detail_count": video_detail_count,
            "detail_like_count": detail_like_count,
            "detail_collect_count": detail_collect_count,
            "skipped_video_cards": skipped_video_cards,
            "duration": duration_minutes
        }

    async def daily_nurturing(self, level: str = "normal") -> Dict[str, Any]:
        """
        每日养号任务

        Args:
            level: 养号强度
                - light: 轻度（10-15分钟）
                - normal: 正常（20-30分钟）
                - heavy: 重度（40-60分钟）

        Returns:
            养号统计
        """
        logger.info(f"开始每日养号任务，强度: {level}")

        stats = {
            "browse_count": 0,
            "like_count": 0,
        }

        try:
            # 启动APP
            await self.start_app()

            # 根据强度设置浏览时长
            if level == "light":
                duration = random.randint(10, 15)
            elif level == "normal":
                duration = random.randint(20, 30)
            else:  # heavy
                duration = random.randint(40, 60)

            # 浏览首页
            result = await self.browse_feed(duration_minutes=duration)
            stats.update(result)

            # 关闭APP
            await self.stop_app()

            logger.info(f"每日养号完成: {stats}")
            return {
                "success": True,
                "level": level,
                "stats": stats
            }

        except Exception as e:
            logger.error(f"养号任务异常: {str(e)}")
            return {
                "success": False,
                "error": str(e),
                "stats": stats
            }


XiaohongshuSimple = XiaohongshuSimpleAutomation
