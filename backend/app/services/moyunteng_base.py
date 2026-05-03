"""
魔云腾API基类 - 支持v2和v3版本
"""
from abc import ABC, abstractmethod
from typing import Optional, Dict, Any, List
from enum import Enum

from app.services.moyunteng_endpoint_resolver import resolve_device_host


class MoyuntengVersion(str, Enum):
    """魔云腾API版本"""
    V2 = "v2"  # MYTOS开发(旧)
    V3 = "v3"  # MYTOS-V3开发文档（新）


class MoyuntengBaseClient(ABC):
    """魔云腾API客户端基类"""

    def __init__(self, ip: str, port: int, timeout: int = 30, version: MoyuntengVersion = MoyuntengVersion.V2):
        """
        初始化API客户端

        Args:
            ip: 设备IP地址
            port: 设备端口
            timeout: 请求超时时间(秒)
            version: API版本
        """
        source_ip = str(ip or "").strip()
        resolved_ip = source_ip
        try:
            resolved_ip = resolve_device_host(source_ip, int(port))
        except Exception:
            resolved_ip = source_ip
        self.source_ip = source_ip
        self.ip = resolved_ip or source_ip
        self.port = port
        self.timeout = timeout
        self.version = version
        self.base_url = f"http://{self.ip}:{port}"

    @abstractmethod
    def close(self):
        """关闭HTTP会话"""
        pass

    # ==================== 设备信息管理 ====================

    @abstractmethod
    def backup_device_info(self) -> Dict[str, Any]:
        """备份设备信息"""
        pass

    @abstractmethod
    def restore_device_info(self, device_data: str) -> Dict[str, Any]:
        """还原设备信息"""
        pass

    @abstractmethod
    def update_device_info(self, device_data: List[Dict]) -> Dict[str, Any]:
        """更新设备信息"""
        pass

    @abstractmethod
    def random_device_info(self) -> Dict[str, Any]:
        """随机设备信息"""
        pass

    @abstractmethod
    def update_fingerprint(self, fingerprint_data: Dict[str, Any]) -> Dict[str, Any]:
        """更新指纹信息"""
        pass

    # ==================== 应用管理 ====================

    @abstractmethod
    def set_app_root_permission(self, package: str, root: bool = True) -> Dict[str, Any]:
        """设置应用Root权限"""
        pass

    @abstractmethod
    def hide_apps(self, packages: List[str]) -> Dict[str, Any]:
        """隐藏应用信息"""
        pass

    @abstractmethod
    def keep_app_alive(self, cmd: int, package: Optional[str] = None) -> Dict[str, Any]:
        """后台保活"""
        pass

    # ==================== 文件管理 ====================

    @abstractmethod
    def list_files(self, path: str) -> Dict[str, Any]:
        """获取文件列表"""
        pass

    @abstractmethod
    def download_file(self, file_path: str) -> bytes:
        """下载文件"""
        pass

    # ==================== 代理设置 ====================

    @abstractmethod
    def query_proxy_status(self) -> Dict[str, Any]:
        """查询代理状态"""
        pass

    @abstractmethod
    def set_proxy(self, ip: str, port: int, username: str, password: str, proxy_type: int = 2) -> Dict[str, Any]:
        """设置代理"""
        pass

    @abstractmethod
    def stop_proxy(self) -> Dict[str, Any]:
        """停止代理"""
        pass

    # ==================== 剪贴板 ====================

    @abstractmethod
    def get_clipboard(self) -> Dict[str, Any]:
        """获取剪贴板内容"""
        pass

    @abstractmethod
    def set_clipboard(self, content: str) -> Dict[str, Any]:
        """设置剪贴板内容"""
        pass

    # ==================== 短信和联系人 ====================

    @abstractmethod
    def send_sms(self, address: str, body: str, scaddress: Optional[str] = None) -> Dict[str, Any]:
        """接收短信"""
        pass

    @abstractmethod
    def add_contacts(self, contacts: List[Dict[str, str]]) -> Dict[str, Any]:
        """添加联系人"""
        pass

    # ==================== 位置 ====================

    @abstractmethod
    def set_location(self, latitude: float, longitude: float) -> Dict[str, Any]:
        """设置经纬度"""
        pass

    # ==================== ADB命令 ====================

    @abstractmethod
    def execute_adb_command(self, cmdline: str) -> Dict[str, Any]:
        """执行ADB命令"""
        pass
