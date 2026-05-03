"""
小红书养号模块 - 基于云机ADB
策略：坐标点击 + 随机行为 + 智能延迟
"""
import asyncio
import random
import re
import xml.etree.ElementTree as ET
from typing import Dict, Any, List, Optional, Tuple
from urllib.parse import unquote_plus
from loguru import logger
from datetime import datetime

from app.services.moyunteng_factory import MoyuntengClientFactory
from app.services.moyunteng_base import MoyuntengVersion


class XiaohongshuNurturing:
    """小红书养号操作类"""

    def __init__(
        self,
        device_ip: str,
        device_port: int,
        api_version: str = "v2",
        v3_bridged_mode: bool = False,
    ):
        """
        初始化养号模块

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

        # 小红书APP信息
        self.package_name = "com.xingin.xhs"
        self.main_activity = "com.xingin.xhs/.index.v2.IndexActivityV2"

        # 坑位3实测分辨率
        self.screen_width = 1080
        self.screen_height = 2340

        # 养号统计
        self.stats = {
            "browse_count": 0,
            "like_count": 0,
            "comment_count": 0,
            "follow_count": 0,
            "search_count": 0,
        }

    async def close(self):
        """关闭客户端"""
        self.client.close()

    async def random_delay(self, min_sec: float = 1.0, max_sec: float = 3.0):
        """随机延迟（模拟人类）"""
        delay = random.uniform(min_sec, max_sec)
        await asyncio.sleep(delay)

    # ==================== 基础操作 ====================

    async def tap(self, x: int, y: int, add_random: bool = True):
        """点击屏幕"""
        if add_random:
            x += random.randint(-5, 5)
            y += random.randint(-5, 5)
        self.client.execute_adb_command(f"input tap {x} {y}")
        await asyncio.sleep(0.3)

    async def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: int = 300):
        """滑动屏幕"""
        # 添加随机偏移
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
        start_y = self.screen_height - 200
        end_y = start_y - distance
        await self.swipe(start_x, start_y, start_x, end_y, duration=300)

    async def swipe_down(self, distance: int = 300):
        """向下滑动（返回顶部）"""
        start_x = self.screen_width // 2
        start_y = 200
        end_y = start_y + distance
        await self.swipe(start_x, start_y, start_x, end_y, duration=200)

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

    async def screenshot(self) -> bytes:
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

    async def engage_opened_detail(self) -> Dict[str, Any]:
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

    # ==================== 养号核心操作 ====================

    async def browse_feed(self, duration_minutes: int = 5) -> Dict[str, Any]:
        """
        浏览首页信息流（核心养号操作）

        Args:
            duration_minutes: 浏览时长（分钟）

        Returns:
            浏览统计
        """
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
                await self.tap(self.screen_width // 2, int(self.screen_height * 0.45))  # 点击内容区域中央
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
                await self.press_back()  # 返回
                await self.random_delay(1, 2)

            cool_down = random.uniform(1, 3)
            await asyncio.sleep(cool_down)
            logger.info(
                f"[首页养号] 第{browse_count}刷完成 | 阅读{read_delay:.1f}s | 首页点赞={'是' if homepage_like else '否'}"
                f" | {detail_summary} | 冷却{cool_down:.1f}s"
                f" | 累计浏览{browse_count}/首页赞{like_count}/图文详情{note_detail_count}/视频详情{video_detail_count}"
                f"/详情赞{detail_like_count}/详情藏{detail_collect_count}/跳过视频{skipped_video_cards}"
            )

        self.stats["browse_count"] += browse_count
        self.stats["like_count"] += like_count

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

    async def quick_like(self):
        """快速点赞（双击屏幕）"""
        # 双击屏幕中央区域
        x = self.screen_width // 2 + random.randint(-50, 50)
        y = self.screen_height // 2 + random.randint(-100, 100)

        await self.tap(x, y, add_random=False)
        await asyncio.sleep(0.1)
        await self.tap(x, y, add_random=False)

    async def search_and_browse(self, keyword: str, duration_minutes: int = 3) -> Dict[str, Any]:
        """
        搜索并浏览内容

        Args:
            keyword: 搜索关键词
            duration_minutes: 浏览时长

        Returns:
            操作统计
        """
        logger.info(f"搜索关键词: {keyword}")

        try:
            # 点击搜索框（顶部中央）
            await self.tap(self.screen_width // 2, int(self.screen_height * 0.09))
            await self.random_delay(1, 2)

            # 输入关键词
            self.client.execute_adb_command(
                f"input text '{keyword}'"
            )
            await self.random_delay(1, 2)

            # 点击搜索按钮（键盘上的搜索键）
            self.client.execute_adb_command("input keyevent 66")  # ENTER键
            await self.random_delay(2, 3)

            # 浏览搜索结果
            result = await self.browse_feed(duration_minutes)

            # 返回首页
            await self.press_back()
            await self.random_delay(1, 2)

            self.stats["search_count"] += 1

            return result

        except Exception as e:
            logger.error(f"搜索浏览失败: {str(e)}")
            return {"success": False, "error": str(e)}

    async def browse_profile(self, duration_seconds: int = 30):
        """
        浏览个人主页

        Args:
            duration_seconds: 浏览时长（秒）
        """
        logger.info("浏览个人主页")

        # 点击"我"标签
        await self.tap(int(self.screen_width * 0.91), int(self.screen_height * 0.95))
        await self.random_delay(2, 3)

        # 滚动浏览
        for _ in range(3):
            await self.swipe_up(distance=300)
            await self.random_delay(2, 4)

        # 返回首页
        await self.tap(int(self.screen_width * 0.09), int(self.screen_height * 0.95))  # 点击"首页"标签
        await self.random_delay(1, 2)

    async def press_back(self):
        """按返回键"""
        self.client.execute_adb_command("input keyevent 4")
        await asyncio.sleep(0.5)

    # ==================== 养号策略 ====================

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

        # 重置统计
        self.stats = {
            "browse_count": 0,
            "like_count": 0,
            "comment_count": 0,
            "follow_count": 0,
            "search_count": 0,
        }

        try:
            # 启动APP
            await self.start_app()

            # 根据强度设置任务
            if level == "light":
                tasks = [
                    ("浏览首页", self.browse_feed, {"duration_minutes": random.randint(8, 12)}),
                ]
            elif level == "normal":
                tasks = [
                    ("浏览首页", self.browse_feed, {"duration_minutes": random.randint(10, 15)}),
                    ("搜索浏览", self.search_and_browse, {
                        "keyword": random.choice(["美食", "旅游", "穿搭", "护肤", "健身"]),
                        "duration_minutes": random.randint(5, 8)
                    }),
                    ("浏览个人主页", self.browse_profile, {"duration_seconds": 30}),
                ]
            else:  # heavy
                tasks = [
                    ("浏览首页", self.browse_feed, {"duration_minutes": random.randint(15, 20)}),
                    ("搜索浏览1", self.search_and_browse, {
                        "keyword": random.choice(["美食", "旅游", "穿搭"]),
                        "duration_minutes": random.randint(8, 12)
                    }),
                    ("浏览首页", self.browse_feed, {"duration_minutes": random.randint(10, 15)}),
                    ("搜索浏览2", self.search_and_browse, {
                        "keyword": random.choice(["护肤", "健身", "摄影"]),
                        "duration_minutes": random.randint(5, 8)
                    }),
                    ("浏览个人主页", self.browse_profile, {"duration_seconds": 60}),
                ]

            # 执行任务
            for task_name, task_func, kwargs in tasks:
                try:
                    logger.info(f"执行任务: {task_name}")
                    await task_func(**kwargs)

                    # 任务间隔
                    await self.random_delay(30, 90)

                except Exception as e:
                    logger.error(f"任务失败: {task_name}, 错误: {str(e)}")

            # 关闭APP
            await self.stop_app()

            logger.info(f"每日养号完成: {self.stats}")
            return {
                "success": True,
                "level": level,
                "stats": self.stats
            }

        except Exception as e:
            logger.error(f"养号任务异常: {str(e)}")
            return {
                "success": False,
                "error": str(e),
                "stats": self.stats
            }

    async def multi_day_nurturing(
        self,
        days: int = 7,
        level: str = "normal",
        daily_interval_hours: int = 24
    ) -> List[Dict[str, Any]]:
        """
        多日养号计划

        Args:
            days: 养号天数
            level: 养号强度
            daily_interval_hours: 每日间隔（小时）

        Returns:
            每日养号结果列表
        """
        logger.info(f"开始{days}天养号计划，强度: {level}")

        results = []

        for day in range(days):
            logger.info(f"===== 第{day + 1}天养号 =====")

            # 执行每日养号
            result = await self.daily_nurturing(level)
            result["day"] = day + 1
            results.append(result)

            # 如果不是最后一天，等待到下一天
            if day < days - 1:
                # 随机化间隔时间（±2小时）
                interval = daily_interval_hours * 3600 + random.randint(-7200, 7200)
                logger.info(f"第{day + 1}天完成，等待{interval/3600:.1f}小时后继续...")
                await asyncio.sleep(interval)

        logger.info(f"养号计划完成，共{days}天")
        return results

    def get_stats(self) -> Dict[str, Any]:
        """获取养号统计"""
        return self.stats
