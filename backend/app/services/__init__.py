"""
服务层模块
提供各种自动化服务的工厂类
"""
from typing import Literal

# 延迟导入，避免循环依赖
AutomationMode = Literal["simple", "coordinate", "browser", "optimal"]


class XiaohongshuAutomationFactory:
    """小红书自动化工厂类"""

    @staticmethod
    def create(
        mode: AutomationMode = "simple",
        device_ip: str = None,
        device_port: int = None,
        api_version: str = "v2",
        v3_bridged_mode: bool = False,
    ):
        """
        创建小红书自动化实例

        Args:
            mode: 自动化模式
                - simple: 简单高效（坐标 + OCR）【推荐，最安全】
                - coordinate: 纯坐标点击（旧方案，兼容）
                - browser: Playwright浏览器自动化（不适合云机）
                - optimal: 超级SDK方案（批量操作）
            device_ip: 设备IP（simple/coordinate模式必需）
            device_port: 设备端口（simple/coordinate模式必需）

        Returns:
            自动化实例
        """
        if mode == "simple":
            from app.services.xiaohongshu_simple import XiaohongshuSimpleAutomation
            if not device_ip or not device_port:
                raise ValueError("simple模式需要提供device_ip和device_port")
            return XiaohongshuSimpleAutomation(
                device_ip,
                device_port,
                api_version=api_version,
                v3_bridged_mode=v3_bridged_mode,
            )

        elif mode == "coordinate":
            from app.services.xiaohongshu_cloud import XiaohongshuCloudAutomation
            if not device_ip or not device_port:
                raise ValueError("coordinate模式需要提供device_ip和device_port")
            return XiaohongshuCloudAutomation(
                device_ip,
                device_port,
                api_version=api_version,
                v3_bridged_mode=v3_bridged_mode,
            )

        elif mode == "browser":
            from app.services.xiaohongshu import XiaohongshuAutomation
            return XiaohongshuAutomation()

        elif mode == "optimal":
            from app.services.xiaohongshu_optimal import MoyuntengOptimalAutomation
            return MoyuntengOptimalAutomation()

        else:
            raise ValueError(f"不支持的自动化模式: {mode}")


__all__ = [
    "XiaohongshuAutomationFactory",
    "AutomationMode",
    "XHSAccountProfileSyncService",
    "XHSReadonlyScanService",
    "XHSReadonlyScanResult",
]

from app.services.xhs_account_profile_sync import XHSAccountProfileSyncService
from app.services.xhs_readonly_scan import XHSReadonlyScanResult, XHSReadonlyScanService
