"""兼容别名：旧的 XiaohongshuNurturing 已收口到当前 simple 引擎。"""

from app.services.xiaohongshu_simple import XiaohongshuSimpleAutomation


class XiaohongshuNurturing(XiaohongshuSimpleAutomation):
    """保留旧类名，内部直接复用当前实现。"""


XiaohongshuNurturingSimple = XiaohongshuSimpleAutomation
XiaohongshuNurturingAutomation = XiaohongshuSimpleAutomation

__all__ = [
    "XiaohongshuNurturing",
    "XiaohongshuNurturingSimple",
    "XiaohongshuNurturingAutomation",
]
