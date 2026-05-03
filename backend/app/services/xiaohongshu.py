"""
小红书自动化服务
基于Playwright实现浏览器自动化操作
"""
from typing import Optional, Dict, Any, List
from playwright.async_api import async_playwright, Browser, Page, BrowserContext
from loguru import logger
import asyncio
import random
from datetime import datetime


class XiaohongshuAutomation:
    """小红书自动化操作类"""

    def __init__(self, device_ip: str, device_port: int):
        """
        初始化小红书自动化

        Args:
            device_ip: 设备IP
            device_port: 设备端口
        """
        self.device_ip = device_ip
        self.device_port = device_port
        self.browser: Optional[Browser] = None
        self.context: Optional[BrowserContext] = None
        self.page: Optional[Page] = None
        self.playwright = None

    async def init_browser(self, headless: bool = False):
        """
        初始化浏览器

        Args:
            headless: 是否无头模式
        """
        self.playwright = await async_playwright().start()

        # 启动Chromium浏览器
        self.browser = await self.playwright.chromium.launch(
            headless=headless,
            args=[
                '--disable-blink-features=AutomationControlled',  # 隐藏自动化特征
                '--disable-dev-shm-usage',
                '--no-sandbox',
            ]
        )

        # 创建浏览器上下文（模拟真实用户）
        self.context = await self.browser.new_context(
            viewport={'width': 375, 'height': 812},  # 手机屏幕尺寸
            user_agent='Mozilla/5.0 (iPhone; CPU iPhone OS 16_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Mobile/15E148 MicroMessenger/8.0.38(0x18002633) NetType/WIFI Language/zh_CN',
            locale='zh-CN',
            timezone_id='Asia/Shanghai',
        )

        # 注入反检测脚本
        await self.context.add_init_script("""
            Object.defineProperty(navigator, 'webdriver', {
                get: () => undefined
            });
        """)

        # 创建页面
        self.page = await self.context.new_page()

        logger.info(f"浏览器初始化完成: {self.device_ip}:{self.device_port}")

    async def close(self):
        """关闭浏览器"""
        if self.page:
            await self.page.close()
        if self.context:
            await self.context.close()
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()
        logger.info("浏览器已关闭")

    async def random_delay(self, min_seconds: float = 1.0, max_seconds: float = 3.0):
        """
        随机延迟（模拟人类操作）

        Args:
            min_seconds: 最小延迟秒数
            max_seconds: 最大延迟秒数
        """
        delay = random.uniform(min_seconds, max_seconds)
        await asyncio.sleep(delay)

    async def human_like_type(self, selector: str, text: str):
        """
        模拟人类输入

        Args:
            selector: 元素选择器
            text: 输入文本
        """
        element = await self.page.wait_for_selector(selector)

        # 逐字输入，随机延迟
        for char in text:
            await element.type(char)
            await asyncio.sleep(random.uniform(0.1, 0.3))

    async def human_like_click(self, selector: str):
        """
        模拟人类点击

        Args:
            selector: 元素选择器
        """
        # 随机延迟
        await self.random_delay(0.5, 1.5)

        # 点击
        await self.page.click(selector)

        # 点击后延迟
        await self.random_delay(0.5, 1.0)

    async def scroll_page(self, distance: int = 300):
        """
        滚动页面

        Args:
            distance: 滚动距离（像素）
        """
        await self.page.evaluate(f"window.scrollBy(0, {distance})")
        await self.random_delay(0.5, 1.5)

    # ==================== 账号操作 ====================

    async def open_xiaohongshu(self):
        """打开小红书"""
        logger.info("打开小红书...")
        await self.page.goto('https://www.xiaohongshu.com', wait_until='networkidle')
        await self.random_delay(2, 4)
        logger.info("小红书页面加载完成")

    async def login_with_phone(self, phone: str, verification_code: str) -> bool:
        """
        使用手机号登录

        Args:
            phone: 手机号
            verification_code: 验证码

        Returns:
            是否登录成功
        """
        try:
            logger.info(f"开始登录: {phone}")

            # 打开小红书
            await self.open_xiaohongshu()

            # 点击登录按钮
            await self.human_like_click('text=登录')
            await self.random_delay(1, 2)

            # 输入手机号
            await self.human_like_type('input[placeholder*="手机号"]', phone)
            await self.random_delay(1, 2)

            # 点击获取验证码
            await self.human_like_click('text=获取验证码')
            await self.random_delay(2, 3)

            # 输入验证码
            await self.human_like_type('input[placeholder*="验证码"]', verification_code)
            await self.random_delay(1, 2)

            # 点击登录
            await self.human_like_click('button:has-text("登录")')
            await self.random_delay(3, 5)

            # 检查是否登录成功
            is_logged_in = await self.check_login_status()

            if is_logged_in:
                logger.info(f"登录成功: {phone}")
            else:
                logger.warning(f"登录失败: {phone}")

            return is_logged_in

        except Exception as e:
            logger.error(f"登录异常: {phone}, 错误: {str(e)}")
            return False

    async def check_login_status(self) -> bool:
        """
        检查登录状态

        Returns:
            是否已登录
        """
        try:
            # 检查是否有用户头像或昵称
            avatar = await self.page.query_selector('.avatar, .user-avatar')
            return avatar is not None
        except Exception:
            return False

    # ==================== 发布笔记 ====================

    async def publish_note(self, title: str, content: str,
                          images: List[str], tags: List[str] = None) -> bool:
        """
        发布笔记

        Args:
            title: 标题
            content: 内容
            images: 图片路径列表
            tags: 标签列表

        Returns:
            是否发布成功
        """
        try:
            logger.info(f"开始发布笔记: {title}")

            # 点击发布按钮
            await self.human_like_click('text=发布笔记')
            await self.random_delay(2, 3)

            # 上传图片
            for image_path in images:
                await self.page.set_input_files('input[type="file"]', image_path)
                await self.random_delay(1, 2)

            # 输入标题
            await self.human_like_type('input[placeholder*="标题"]', title)
            await self.random_delay(1, 2)

            # 输入内容
            await self.human_like_type('textarea[placeholder*="内容"]', content)
            await self.random_delay(1, 2)

            # 添加标签
            if tags:
                for tag in tags:
                    await self.human_like_type('input[placeholder*="标签"]', f"#{tag}")
                    await self.random_delay(0.5, 1)

            # 点击发布
            await self.human_like_click('button:has-text("发布")')
            await self.random_delay(3, 5)

            logger.info(f"笔记发布成功: {title}")
            return True

        except Exception as e:
            logger.error(f"发布笔记失败: {title}, 错误: {str(e)}")
            return False

    # ==================== 互动操作 ====================

    async def like_note(self, note_url: str) -> bool:
        """
        点赞笔记

        Args:
            note_url: 笔记URL

        Returns:
            是否点赞成功
        """
        try:
            logger.info(f"点赞笔记: {note_url}")

            # 打开笔记
            await self.page.goto(note_url, wait_until='networkidle')
            await self.random_delay(2, 4)

            # 点击点赞按钮
            await self.human_like_click('.like-button, button:has-text("赞")')
            await self.random_delay(1, 2)

            logger.info("点赞成功")
            return True

        except Exception as e:
            logger.error(f"点赞失败: {str(e)}")
            return False

    async def comment_note(self, note_url: str, comment: str) -> bool:
        """
        评论笔记

        Args:
            note_url: 笔记URL
            comment: 评论内容

        Returns:
            是否评论成功
        """
        try:
            logger.info(f"评论笔记: {note_url}")

            # 打开笔记
            await self.page.goto(note_url, wait_until='networkidle')
            await self.random_delay(2, 4)

            # 输入评论
            await self.human_like_type('textarea[placeholder*="评论"]', comment)
            await self.random_delay(1, 2)

            # 点击发送
            await self.human_like_click('button:has-text("发送")')
            await self.random_delay(2, 3)

            logger.info("评论成功")
            return True

        except Exception as e:
            logger.error(f"评论失败: {str(e)}")
            return False

    async def follow_user(self, user_url: str) -> bool:
        """
        关注用户

        Args:
            user_url: 用户主页URL

        Returns:
            是否关注成功
        """
        try:
            logger.info(f"关注用户: {user_url}")

            # 打开用户主页
            await self.page.goto(user_url, wait_until='networkidle')
            await self.random_delay(2, 4)

            # 点击关注按钮
            await self.human_like_click('button:has-text("关注")')
            await self.random_delay(1, 2)

            logger.info("关注成功")
            return True

        except Exception as e:
            logger.error(f"关注失败: {str(e)}")
            return False

    # ==================== 养号策略 ====================

    async def browse_feed(self, duration_minutes: int = 5):
        """
        浏览首页（养号）

        Args:
            duration_minutes: 浏览时长（分钟）
        """
        logger.info(f"开始浏览首页，时长: {duration_minutes}分钟")

        start_time = datetime.now()
        end_time = start_time.timestamp() + duration_minutes * 60

        while datetime.now().timestamp() < end_time:
            # 滚动页面
            await self.scroll_page(random.randint(200, 500))

            # 随机点击笔记
            if random.random() < 0.3:  # 30%概率点击
                try:
                    notes = await self.page.query_selector_all('.note-item, .feed-card')
                    if notes:
                        note = random.choice(notes)
                        await note.click()
                        await self.random_delay(5, 15)  # 停留5-15秒
                        await self.page.go_back()
                        await self.random_delay(2, 4)
                except Exception:
                    pass

            # 随机延迟
            await self.random_delay(3, 8)

        logger.info("浏览完成")

    async def 养号(self, days: int = 7):
        """
        养号策略（模拟真实用户行为）

        Args:
            days: 养号天数
        """
        logger.info(f"开始养号，计划{days}天")

        # 每天的操作
        daily_actions = [
            ("浏览首页", self.browse_feed, {"duration_minutes": random.randint(10, 30)}),
            # 可以添加更多操作
        ]

        for day in range(days):
            logger.info(f"养号第{day + 1}天")

            for action_name, action_func, kwargs in daily_actions:
                try:
                    logger.info(f"执行: {action_name}")
                    await action_func(**kwargs)
                    await self.random_delay(60, 180)  # 操作间隔1-3分钟
                except Exception as e:
                    logger.error(f"{action_name}失败: {str(e)}")

            # 每天结束后休息
            logger.info(f"第{day + 1}天完成，休息...")
            await asyncio.sleep(random.randint(3600, 7200))  # 休息1-2小时
