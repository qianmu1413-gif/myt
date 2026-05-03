"""
魔云腾API v2客户端 - MYTOS开发(旧)
基于官方文档: https://dev.moyunteng.com/docs/android/mytApi
"""
import requests
import json
import base64
from typing import Optional, Dict, Any, List
from urllib.parse import quote, urlencode
from tenacity import retry, stop_after_attempt, wait_exponential
from loguru import logger

from .moyunteng_base import MoyuntengBaseClient, MoyuntengVersion


class MoyuntengV2Client(MoyuntengBaseClient):
    """魔云腾API v2客户端"""

    def __init__(self, ip: str, port: int, timeout: int = 30):
        super().__init__(ip, port, timeout, MoyuntengVersion.V2)
        self.session = requests.Session()
        # 云机通常是内网地址，禁用环境代理避免被系统 HTTP_PROXY 干扰。
        self.session.trust_env = False

    def close(self):
        """关闭HTTP会话"""
        self.session.close()

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    def _request(self, method: str, url: str, **kwargs) -> Dict[str, Any]:
        """发送HTTP请求（带重试机制）"""
        try:
            response = self.session.request(method, url, timeout=self.timeout, **kwargs)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as e:
            logger.error(f"[v2] HTTP请求失败: {url}, 错误: {str(e)}")
            raise
        except json.JSONDecodeError as e:
            logger.error(f"[v2] JSON解析失败: {url}, 错误: {str(e)}")
            raise

    # ==================== 设备信息管理 ====================

    def backup_device_info(self) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=8"
        return self._request("GET", url)

    def restore_device_info(self, device_data: str) -> Dict[str, Any]:
        encoded_data = quote(device_data)
        url = f"{self.base_url}/modifydev?cmd=9&data={encoded_data}"
        return self._request("GET", url)

    def update_device_info(self, device_data: List[Dict]) -> Dict[str, Any]:
        params = {"data": json.dumps(device_data)}
        encoded_params = urlencode(params)
        url = f"{self.base_url}/modifydev?cmd=21&{encoded_params}"
        return self._request("GET", url)

    def random_device_info(self) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=1"
        return self._request("GET", url)

    def update_fingerprint(self, fingerprint_data: Dict[str, Any]) -> Dict[str, Any]:
        json_str = json.dumps(fingerprint_data)
        params = {"data": json_str}
        query_string = urlencode(params)
        url = f"{self.base_url}/modifydev?cmd=7&{query_string}"
        return self._request("GET", url)

    # ==================== 应用管理 ====================

    def set_app_root_permission(self, package: str, root: bool = True) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=10&pkg={package}&root={str(root).lower()}"
        return self._request("GET", url)

    def hide_apps(self, packages: List[str]) -> Dict[str, Any]:
        json_str = json.dumps(packages)
        encoded_text = base64.urlsafe_b64encode(json_str.encode("utf-8")).decode("utf-8")
        url = f"{self.base_url}/modifydev?cmd=3&data={encoded_text}"
        return self._request("GET", url)

    def set_app_permission(self, package: str) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=18&pkg={package}"
        return self._request("GET", url)

    def keep_app_alive(self, cmd: int, package: Optional[str] = None) -> Dict[str, Any]:
        url = f"{self.base_url}/background?cmd={cmd}"
        if package:
            url += f"&package={package}"
        return self._request("GET", url)

    # ==================== ADB命令 ====================

    def execute_adb_command(self, cmdline: str) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=6&cmdline={quote(cmdline)}"
        return self._request("GET", url)

    # ==================== 文件管理 ====================

    def list_files(self, path: str) -> Dict[str, Any]:
        url = f"{self.base_url}/files?list={quote(path)}"
        return self._request("GET", url)

    def download_file(self, file_path: str) -> bytes:
        url = f"{self.base_url}/files?download={quote(file_path)}"
        response = self.session.get(url, timeout=self.timeout)
        response.raise_for_status()
        return response.content

    # ==================== 代理设置 ====================

    def query_proxy_status(self) -> Dict[str, Any]:
        url = f"{self.base_url}/proxy?cmd=1"
        return self._request("GET", url)

    def set_proxy(self, ip: str, port: int, username: str, password: str, proxy_type: int = 2) -> Dict[str, Any]:
        url = (f"{self.base_url}/proxy?cmd=2&ip={ip}&port={port}"
               f"&usr={username}&pwd={password}&type={proxy_type}")
        return self._request("GET", url)

    def stop_proxy(self) -> Dict[str, Any]:
        url = f"{self.base_url}/proxy?cmd=3"
        return self._request("GET", url)

    # ==================== 摄像头和视频流 ====================

    def get_video_stream_url(self) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=5"
        return self._request("GET", url)

    def get_streaming_url(self) -> Dict[str, Any]:
        result = self.get_video_stream_url()
        stream_url = result.get("url") or result.get("path") or result.get("addr")
        if stream_url:
            result["url"] = stream_url
            result["path"] = stream_url
        return result

    def set_camera_stream(self, stream_type: str, path: str) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=4&type={stream_type}&path={quote(path)}"
        return self._request("GET", url)

    def get_screenshot(self, quality: int = 80) -> bytes:
        url = f"{self.base_url}/snapshot?quality={quality}"
        response = self.session.get(url, timeout=self.timeout)
        response.raise_for_status()
        return response.content

    # ==================== 其他功能 ====================

    def set_language(self, language: str) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=11&language={language}"
        return self._request("GET", url)

    def set_location(self, latitude: float, longitude: float) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=13&lat={latitude}&lon={longitude}"
        return self._request("GET", url)

    def get_clipboard(self) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=14"
        return self._request("GET", url)

    def set_clipboard(self, content: str) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=15&content={quote(content)}"
        return self._request("GET", url)

    def send_sms(self, address: str, body: str, scaddress: Optional[str] = None) -> Dict[str, Any]:
        url = f"{self.base_url}/sms?cmd=4"
        data = {"address": address, "body": body}
        if scaddress:
            data["scaddress"] = scaddress
        return self._request("POST", url, json=data, headers={"Content-Type": "application/json"})

    def add_contacts(self, contacts: List[Dict[str, str]]) -> Dict[str, Any]:
        params = {"data": json.dumps(contacts)}
        query_string = urlencode(params)
        url = f"{self.base_url}/modifydev?cmd=23&{query_string}"
        return self._request("GET", url)

    # ==================== v2特有的额外功能 ====================

    def async_random_device_info(self) -> Dict[str, Any]:
        """异步随机设备信息"""
        url = f"{self.base_url}/modifydev?cmd=2"
        return self._request("GET", url)

    def batch_install_apks(self, zip_file_path: str) -> Dict[str, Any]:
        """批量安装apks/xapk分包"""
        url = f"{self.base_url}/installapks"
        with open(zip_file_path, 'rb') as f:
            files = {'file': f}
            response = self.session.post(url, files=files, timeout=self.timeout)
            response.raise_for_status()
            return response.json() if response.headers.get('content-type', '').startswith('application/json') else {"code": 200, "message": response.text}

    def disable_key(self, enable: bool) -> Dict[str, Any]:
        """屏蔽按键"""
        value = "1" if enable else "0"
        url = f"{self.base_url}/disablekey?value={value}"
        return self._request("GET", url)
