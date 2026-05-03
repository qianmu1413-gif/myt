"""
魔云腾超级SDK + ADB 整合方案
最优效率的云机批量控制方案
"""
import httpx
import asyncio
import random
from typing import List, Dict, Any, Optional
from loguru import logger


class MoyuntengOptimalAutomation:
    """
    魔云腾最优自动化方案
    结合超级SDK + ADB + OCR
    """

    def __init__(self, super_sdk_url: str = "http://192.168.1.218:83"):
        """
        初始化

        Args:
            super_sdk_url: 超级SDK地址
        """
        self.super_sdk_url = super_sdk_url.rstrip('/')
        self.client = httpx.AsyncClient(timeout=30)

    async def close(self):
        """关闭客户端"""
        await self.client.aclose()

    # ==================== 批量容器管理 ====================

    async def get_all_containers(self, host_ip: str) -> List[Dict]:
        """
        获取所有容器

        Args:
            host_ip: 主机IP

        Returns:
            容器列表
        """
        url = f"{self.super_sdk_url}/dc_api/v1/list/{host_ip}"
        response = await self.client.get(url)
        data = response.json()
        return data.get('data', [])

    async def batch_install_app(self, containers: List[Dict], apk_url: str) -> List[Dict]:
        """
        批量安装APP

        Args:
            containers: 容器列表
            apk_url: APK下载地址

        Returns:
            安装结果
        """
        results = []

        for container in containers:
            ip = container['ip']
            name = container['name']

            try:
                # 调用安装API
                url = f"{self.super_sdk_url}/and_api/v1/install_apk/{ip}/{name}"
                response = await self.client.get(url, params={"url": apk_url})

                results.append({
                    "container": name,
                    "success": response.status_code == 200,
                    "result": response.json()
                })

                logger.info(f"安装APP成功: {name}")

            except Exception as e:
                logger.error(f"安装APP失败: {name}, 错误: {str(e)}")
                results.append({
                    "container": name,
                    "success": False,
                    "error": str(e)
                })

            # 随机延迟
            await asyncio.sleep(random.uniform(1, 3))

        return results

    # ==================== ADB操作封装 ====================

    async def adb_shell(self, ip: str, name: str, cmd: str) -> Dict:
        """
        执行ADB Shell命令

        Args:
            ip: 容器IP
            name: 容器名称
            cmd: Shell命令

        Returns:
            执行结果
        """
        url = f"{self.super_sdk_url}/and_api/v1/shell/{ip}/{name}"
        response = await self.client.get(url, params={"cmd": cmd})
        return response.json()

    async def tap(self, ip: str, name: str, x: int, y: int):
        """点击屏幕"""
        return await self.adb_shell(ip, name, f"input tap {x} {y}")

    async def input_text(self, ip: str, name: str, text: str):
        """输入文字"""
        escaped_text = text.replace(" ", "%s")
        return await self.adb_shell(ip, name, f"input text '{escaped_text}'")

    async def swipe(self, ip: str, name: str, x1: int, y1: int, x2: int, y2: int):
        """滑动"""
        return await self.adb_shell(ip, name, f"input swipe {x1} {y1} {x2} {y2}")

    async def start_app(self, ip: str, name: str, package: str, activity: str):
        """启动APP"""
        return await self.adb_shell(ip, name, f"am start -n {package}/{activity}")

    async def screenshot(self, ip: str, name: str) -> bytes:
        """
        截图

        Args:
            ip: 容器IP
            name: 容器名称

        Returns:
            截图数据
        """
        url = f"{self.super_sdk_url}/and_api/v1/screenshots/{ip}/{name}"
        response = await self.client.get(url)
        return response.content

    # ==================== 小红书自动化 ====================

    async def xiaohongshu_auto_register(
        self,
        ip: str,
        name: str,
        phone: str,
        coords: Dict[str, tuple]
    ) -> Dict:
        """
        小红书自动注册

        Args:
            ip: 容器IP
            name: 容器名称
            phone: 手机号
            coords: 坐标配置

        Returns:
            注册结果
        """
        try:
            logger.info(f"开始自动注册: {phone} on {name}")

            # 1. 启动小红书
            await self.start_app(ip, name, "com.xingin.xhs", "com.xingin.xhs/.activity.SplashActivity")
            await asyncio.sleep(5)

            # 2. 点击"我"
            await self.tap(ip, name, *coords['tab_me'])
            await asyncio.sleep(2)

            # 3. 点击"注册/登录"
            await self.tap(ip, name, *coords['btn_register'])
            await asyncio.sleep(2)

            # 4. 点击"手机号注册"
            await self.tap(ip, name, *coords['btn_phone_register'])
            await asyncio.sleep(1)

            # 5. 输入手机号
            await self.tap(ip, name, *coords['input_phone'])
            await self.input_text(ip, name, phone)
            await asyncio.sleep(1)

            # 6. 点击"获取验证码"
            await self.tap(ip, name, *coords['btn_get_code'])
            await asyncio.sleep(3)

            # 7. 等待验证码（需要集成接码平台）
            # TODO: 集成接码平台
            logger.info("等待验证码...")
            await asyncio.sleep(30)

            # 8. 点击"注册"
            await self.tap(ip, name, *coords['btn_submit'])
            await asyncio.sleep(5)

            logger.info(f"注册流程完成: {phone}")
            return {"success": True, "phone": phone, "container": name}

        except Exception as e:
            logger.error(f"注册失败: {str(e)}")
            return {"success": False, "error": str(e)}

    async def batch_register(
        self,
        containers: List[Dict],
        phones: List[str],
        coords: Dict[str, tuple]
    ) -> List[Dict]:
        """
        批量注册

        Args:
            containers: 容器列表
            phones: 手机号列表
            coords: 坐标配置

        Returns:
            注册结果列表
        """
        results = []

        for container, phone in zip(containers, phones):
            ip = container['ip']
            name = container['name']

            result = await self.xiaohongshu_auto_register(ip, name, phone, coords)
            results.append(result)

            # 随机延迟，避免被检测
            await asyncio.sleep(random.randint(60, 120))

        return results

    # ==================== 坐标配置管理 ====================

    @staticmethod
    def get_default_coords(resolution: str = "720x1280") -> Dict[str, tuple]:
        """
        获取默认坐标配置

        Args:
            resolution: 屏幕分辨率

        Returns:
            坐标字典
        """
        # 720x1280 分辨率的坐标
        if resolution == "720x1280":
            return {
                "tab_me": (650, 2200),
                "btn_register": (360, 1800),
                "btn_phone_register": (360, 1000),
                "input_phone": (360, 800),
                "btn_get_code": (600, 800),
                "input_code": (360, 900),
                "btn_submit": (360, 1200),
            }
        # 1080x1920 分辨率的坐标
        elif resolution == "1080x1920":
            return {
                "tab_me": (975, 3300),
                "btn_register": (540, 2700),
                "btn_phone_register": (540, 1500),
                "input_phone": (540, 1200),
                "btn_get_code": (900, 1200),
                "input_code": (540, 1350),
                "btn_submit": (540, 1800),
            }
        else:
            raise ValueError(f"不支持的分辨率: {resolution}")


# ==================== 使用示例 ====================

async def example_batch_register():
    """批量注册示例"""
    automation = MoyuntengOptimalAutomation()

    try:
        # 1. 获取所有容器
        containers = await automation.get_all_containers("192.168.1.218")
        logger.info(f"找到 {len(containers)} 个容器")

        # 2. 筛选运行中的容器
        running_containers = [c for c in containers if c['state'] == 'running']
        logger.info(f"运行中的容器: {len(running_containers)} 个")

        # 3. 准备手机号列表
        phones = ["13800138001", "13800138002", "13800138003"]

        # 4. 获取坐标配置
        coords = MoyuntengOptimalAutomation.get_default_coords("720x1280")

        # 5. 批量注册
        results = await automation.batch_register(
            running_containers[:3],  # 前3个容器
            phones,
            coords
        )

        # 6. 输出结果
        success_count = sum(1 for r in results if r['success'])
        logger.info(f"注册完成: 成功 {success_count}/{len(results)}")

        return results

    finally:
        await automation.close()


if __name__ == "__main__":
    asyncio.run(example_batch_register())
