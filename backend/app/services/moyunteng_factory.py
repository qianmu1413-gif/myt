"""
魔云腾 API 工厂类
根据设备配置选择 v2 或 v3 客户端。
"""
from .moyunteng_base import MoyuntengBaseClient, MoyuntengVersion
from .moyunteng_v2_client import MoyuntengV2Client
from .moyunteng_v3_client import MoyuntengV3Client


class MoyuntengClientFactory:
    """魔云腾API客户端工厂"""

    @staticmethod
    def create_client(
        ip: str,
        port: int,
        version: MoyuntengVersion = MoyuntengVersion.V2,
        timeout: int = 30,
        **kwargs
    ) -> MoyuntengBaseClient:
        """
        创建魔云腾API客户端

        Args:
            ip: 设备IP地址
            port: 设备 API 端口
            version: API版本 (v2或v3)
            timeout: 请求超时时间(秒)
            **kwargs: 额外参数
                - instance_index: v3实例索引（保留兼容）
                - device_model: v3设备型号（保留兼容）
                - bridged_mode: v3是否为桥接模式

        Returns:
            对应版本的API客户端实例
        """
        if version == MoyuntengVersion.V2:
            return MoyuntengV2Client(ip=ip, port=port, timeout=timeout)
        elif version == MoyuntengVersion.V3:
            return MoyuntengV3Client(
                ip=ip,
                port=port,
                timeout=timeout,
                instance_index=kwargs.get('instance_index', 1),
                device_model=kwargs.get('device_model', 'Q1'),
                bridged_mode=kwargs.get('bridged_mode', False)
            )
        else:
            raise ValueError(f"不支持的API版本: {version}")

    @staticmethod
    def create_v2_client(ip: str, port: int, timeout: int = 30) -> MoyuntengV2Client:
        """快捷方式：创建v2客户端"""
        return MoyuntengV2Client(ip=ip, port=port, timeout=timeout)

    @staticmethod
    def create_v3_client(
        ip: str,
        port: int,
        timeout: int = 30,
        instance_index: int = 1,
        device_model: str = "Q1",
        bridged_mode: bool = False
    ) -> MoyuntengV3Client:
        """快捷方式：创建v3客户端"""
        return MoyuntengV3Client(
            ip=ip,
            port=port,
            timeout=timeout,
            instance_index=instance_index,
            device_model=device_model,
            bridged_mode=bridged_mode
        )
