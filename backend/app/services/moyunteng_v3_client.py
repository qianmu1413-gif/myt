"""
魔云腾 API v3 客户端
基于官方文档: https://dev.moyunteng.com/docs/NewMYTOS/MYT_ANDROID_API
"""
import base64
import json
import time
from typing import Any, Dict, List, Optional
from urllib.parse import quote, urlencode

import requests
from loguru import logger
from tenacity import retry, retry_if_not_exception_type, stop_after_attempt, wait_exponential

from .moyunteng_base import MoyuntengBaseClient, MoyuntengVersion


class MoyuntengUnsupportedOperationError(Exception):
    """V3 当前环境明确声明不支持的接口，不需要继续重试。"""


class MoyuntengV3Client(MoyuntengBaseClient):
    """魔云腾 API v3 客户端。"""

    def __init__(
        self,
        ip: str,
        port: int,
        timeout: int = 30,
        instance_index: int = 1,
        device_model: str = "Q1",
        bridged_mode: bool = False,
    ):
        super().__init__(ip, port, timeout, MoyuntengVersion.V3)
        self.session = requests.Session()
        # 云机通常是内网地址，禁用环境代理避免被系统 HTTP_PROXY 干扰。
        self.session.trust_env = False
        self.instance_index = instance_index
        self.device_model = device_model
        self.bridged_mode = bridged_mode or port == 9082

        # v3 文档中的 port 指向安卓 API 端口本身：
        # 桥接模式固定 9082，非桥接模式通常是 30001/30101/...
        self.api_port = port
        self.streaming_port = self._resolve_streaming_port(port)
        self.webrtc_udp_port = self._resolve_webrtc_udp_port(port)
        self.control_port_candidates = self._build_control_port_candidates(port)
        self.control_port = self._resolve_control_port(port)
        self.base_url = f"http://{ip}:{self.api_port}"

    def _resolve_streaming_port(self, api_port: int) -> int:
        if self.bridged_mode:
            return 10008
        if api_port % 100 == 1:
            return api_port + 6
        logger.warning(f"[v3] 未识别的非桥接 API 端口: {api_port}，投屏端口将沿用当前端口")
        return api_port

    def _resolve_webrtc_udp_port(self, api_port: int) -> int:
        if self.bridged_mode:
            return 10008
        if api_port % 100 == 1:
            return api_port + 7
        logger.warning(f"[v3] 未识别的非桥接 API 端口: {api_port}，WebRTC UDP 端口将沿用当前端口")
        return api_port

    def _build_control_port_candidates(self, api_port: int) -> List[int]:
        candidates: List[int] = []

        def _add(port: int) -> None:
            if port <= 0:
                return
            if port not in candidates:
                candidates.append(port)

        if self.bridged_mode:
            _add(10008)
            _add(api_port)
            return candidates

        # 真实环境里 autoclick 往往和 snapshot / clipboard 一样挂在 API 端口本身；
        # 老版本实现里使用 api_port + 7，但当前主机上该端口会直接 connection refused。
        _add(api_port)
        if api_port % 100 == 1:
            _add(api_port + 7)
            _add(api_port + 6)
        _add(10008)
        return candidates

    def _resolve_control_port(self, api_port: int) -> int:
        return self._build_control_port_candidates(api_port)[0]

    def close(self):
        """关闭 HTTP 会话。"""
        self.session.close()

    @retry(
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=2, max=10),
        retry=retry_if_not_exception_type(MoyuntengUnsupportedOperationError),
        reraise=True,
    )
    def _request(self, method: str, url: str, **kwargs) -> Dict[str, Any]:
        """发送 HTTP 请求并按 v3 约定处理状态码。"""
        try:
            response = self.session.request(method, url, timeout=self.timeout, **kwargs)
            response.raise_for_status()
            result = response.json()

            code = result.get("code")
            if code == 200:
                return result
            if code in {201, 202}:
                error_message = result.get("error") or result.get("reason") or result.get("msg") or "未知错误"
                logger.error(f"[v3] API 调用失败: {url}, 错误: {error_message}")
                if "not support" in str(error_message).lower():
                    raise MoyuntengUnsupportedOperationError(error_message)
                raise Exception(error_message)

            return result
        except requests.RequestException as e:
            logger.error(f"[v3] HTTP 请求失败: {url}, 错误: {str(e)}")
            raise
        except json.JSONDecodeError as e:
            logger.error(f"[v3] JSON 解析失败: {url}, 错误: {str(e)}")
            raise

    # ==================== 文件管理 ====================

    def list_files(self, path: str) -> Dict[str, Any]:
        # 官方公开 v3 文档未单列目录查询接口，暂时保留旧端点兼容已有业务。
        url = f"{self.base_url}/files?list={quote(path)}"
        return self._request("GET", url)

    def download_file(self, file_path: str) -> bytes:
        url = f"{self.base_url}/download?path={quote(file_path)}"
        response = self.session.get(url, timeout=self.timeout)
        response.raise_for_status()
        return response.content

    def upload_file(self, local_path: str, remote_path: str) -> Dict[str, Any]:
        url = f"{self.base_url}/upload"
        with open(local_path, "rb") as file_obj:
            files = {"file": file_obj}
            data = {"path": remote_path}
            response = self.session.post(url, files=files, data=data, timeout=self.timeout)
            response.raise_for_status()
            try:
                return response.json()
            except json.JSONDecodeError:
                text = str(response.text or "").strip()
                if any(marker in text for marker in ("上传完成", "文件上传完成", "success", "ok", "OK")):
                    return {
                        "code": 200,
                        "message": text or "文件上传成功",
                        "raw": text,
                    }
                logger.error(f"[v3] 上传接口返回非 JSON 且无法识别为成功: {url}, 响应: {text[:200]}")
                raise

    # ==================== 剪贴板 ====================

    def get_clipboard(self) -> Dict[str, Any]:
        url = f"{self.base_url}/clipboard"
        return self._request("GET", url)

    def set_clipboard(self, content: str) -> Dict[str, Any]:
        url = f"{self.base_url}/clipboard?cmd=2&text={quote(content)}"
        return self._request("GET", url)

    # ==================== 代理设置 ====================

    def query_proxy_status(self) -> Dict[str, Any]:
        url = f"{self.base_url}/proxy"
        return self._request("GET", url)

    def set_proxy(self, ip: str, port: int, username: str, password: str, proxy_type: int = 2) -> Dict[str, Any]:
        url = (
            f"{self.base_url}/proxy?cmd=2&ip={ip}&port={port}"
            f"&usr={username}&pwd={password}&type={proxy_type}"
        )
        return self._request("GET", url)

    def stop_proxy(self) -> Dict[str, Any]:
        url = f"{self.base_url}/proxy?cmd=3"
        return self._request("GET", url)

    def set_proxy_domain_filter(self, domains: List[str]) -> Dict[str, Any]:
        url = f"{self.base_url}/proxy?cmd=4"
        return self._request("POST", url, json=domains)

    # ==================== 短信和联系人 ====================

    def send_sms(self, address: str, body: str, scaddress: Optional[str] = None) -> Dict[str, Any]:
        url = f"{self.base_url}/sms?cmd=4"
        data = {"address": address, "body": body}
        if scaddress:
            data["scaddress"] = scaddress
        return self._request("POST", url, json=data, headers={"Content-Type": "application/json"})

    def add_contacts(self, contacts: List[Dict[str, str]]) -> Dict[str, Any]:
        params = {"data": json.dumps(contacts, ensure_ascii=False)}
        query_string = urlencode(params)
        url = f"{self.base_url}/addcontact?{query_string}"
        return self._request("GET", url)

    # ==================== 应用管理 ====================

    def set_app_root_permission(self, package: str, root: bool = True) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=10&pkg={package}&root={str(root).lower()}"
        return self._request("GET", url)

    def hide_apps(self, packages: List[str]) -> Dict[str, Any]:
        json_str = json.dumps(packages, ensure_ascii=False)
        encoded_text = base64.urlsafe_b64encode(json_str.encode("utf-8")).decode("utf-8")
        url = f"{self.base_url}/modifydev?cmd=3&data={encoded_text}"
        return self._request("GET", url)

    def set_app_permission(self, package: str) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=18&pkg={package}"
        return self._request("GET", url)

    def set_resolution_filter(self, package: str, enable: bool) -> Dict[str, Any]:
        filter_value = "true" if enable else "false"
        url = f"{self.base_url}/modifydev?cmd=19&pkg={package}&filter={filter_value}"
        return self._request("GET", url)

    def keep_app_alive(self, cmd: int, package: Optional[str] = None) -> Dict[str, Any]:
        url = f"{self.base_url}/background?cmd={cmd}"
        if package:
            url += f"&package={package}"
        return self._request("GET", url)

    # ==================== 设备信息管理 ====================

    def backup_device_info(self) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=8"
        return self._request("GET", url)

    def restore_device_info(self, device_data: str) -> Dict[str, Any]:
        encoded_data = quote(device_data)
        url = f"{self.base_url}/modifydev?cmd=9&data={encoded_data}"
        return self._request("GET", url)

    def update_device_info(self, device_data: List[Dict]) -> Dict[str, Any]:
        params = {"data": json.dumps(device_data, ensure_ascii=False)}
        query_string = urlencode(params)
        url = f"{self.base_url}/modifydev?cmd=21&{query_string}"
        return self._request("GET", url)

    def random_device_info(self) -> Dict[str, Any]:
        """同步随机设备信息（V3 官方接口）。"""
        url = f"{self.base_url}/modifydev?cmd=2"
        return self._request("GET", url)

    def async_random_device_info(self) -> Dict[str, Any]:
        """异步随机设备信息（V3 官方接口）。"""
        url = f"{self.base_url}/modifydev?cmd=2&isasync=true"
        return self._request("GET", url)

    def update_fingerprint(self, fingerprint_data: Dict[str, Any]) -> Dict[str, Any]:
        params = {"data": json.dumps(fingerprint_data, ensure_ascii=False)}
        query_string = urlencode(params)
        url = f"{self.base_url}/modifydev?cmd=7&{query_string}"
        return self._request("GET", url)

    def set_language_and_country(
        self,
        language: str,
        country: str,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
    ) -> Dict[str, Any]:
        params: Dict[str, Any] = {
            "cmd": "12",
            "language": language,
            "country": country,
        }
        if latitude is not None and longitude is not None:
            params["lat"] = latitude
            params["lng"] = longitude
        url = f"{self.base_url}/modifydev?{urlencode(params)}"
        return self._request("GET", url)

    # ==================== 位置 ====================

    def set_location(
        self,
        latitude: float,
        longitude: float,
        language: str = "zh",
        country: str = "CN",
    ) -> Dict[str, Any]:
        # 公开 v3 文档暂未提供直接经纬度写入的新接口，保留旧接口兼容现有流程。
        params = {
            "cmd": "13",
            "lat": latitude,
            "lon": longitude,
            "lng": longitude,
            "language": language,
            "country": country,
        }
        url = f"{self.base_url}/modifydev?{urlencode(params)}"
        return self._request("GET", url)

    # ==================== ADB 命令 ====================

    def execute_adb_command(self, cmdline: str) -> Dict[str, Any]:
        # 自动化流程仍依赖 modifydev?cmd=6 方式执行 shell。
        url = f"{self.base_url}/modifydev?cmd=6&cmdline={quote(cmdline)}"
        return self._request("GET", url)

    def _control_request(self, action: str, **params) -> Dict[str, Any]:
        query = {"action": action, **params}
        last_error: Optional[Exception] = None

        for candidate_port in self.control_port_candidates:
            url = f"http://{self.ip}:{candidate_port}/autoclick"
            try:
                response = self.session.get(url, params=query, timeout=min(self.timeout, 5))
                response.raise_for_status()

                try:
                    result = response.json()
                except json.JSONDecodeError:
                    self.control_port = candidate_port
                    return {"code": 200, "msg": "ok", "raw": response.text}

                code = result.get("code")
                if code in {None, 0, 200}:
                    self.control_port = candidate_port
                    return result

                error_message = result.get("error") or result.get("reason") or result.get("msg") or "未知错误"
                raise Exception(error_message)
            except requests.HTTPError as exc:
                status_code = exc.response.status_code if exc.response is not None else None
                last_error = exc
                if status_code == 404:
                    logger.warning(
                        "[v3] autoclick 端点不存在，尝试回退控制端口: ip={}, action={}, port={}",
                        self.ip,
                        action,
                        candidate_port,
                    )
                    continue
                raise
            except requests.ConnectionError as exc:
                last_error = exc
                logger.warning(
                    "[v3] autoclick 控制端口连接失败，尝试回退: ip={}, action={}, port={}",
                    self.ip,
                    action,
                    candidate_port,
                )
                continue

        if last_error:
            raise last_error
        raise Exception("未找到可用的 V3 控制端口")

    def control_touch(self, action: str, x: int, y: int, pointer_id: int = 1) -> Dict[str, Any]:
        return self._control_request(
            action,
            id=int(pointer_id),
            x=int(x),
            y=int(y),
        )

    def control_tap(self, x: int, y: int, pointer_id: int = 1) -> Dict[str, Any]:
        return self.control_touch("tap", x=x, y=y, pointer_id=pointer_id)

    def control_keypress(self, keycode: int, pointer_id: int = 1) -> Dict[str, Any]:
        return self._control_request("keypress", id=int(pointer_id), code=int(keycode))

    def control_swipe(
        self,
        x1: int,
        y1: int,
        x2: int,
        y2: int,
        duration: int = 300,
        pointer_id: int = 1,
        steps: int = 6,
    ) -> Dict[str, Any]:
        total_steps = max(int(steps), 2)
        interval = max(min(int(duration), 1500) / 1000 / total_steps, 0.016)

        self.control_touch("touchdown", x1, y1, pointer_id=pointer_id)
        for index in range(1, total_steps):
            progress = index / total_steps
            next_x = round(x1 + (x2 - x1) * progress)
            next_y = round(y1 + (y2 - y1) * progress)
            time.sleep(interval)
            self.control_touch("touchmove", next_x, next_y, pointer_id=pointer_id)

        time.sleep(interval)
        return self.control_touch("touchup", x2, y2, pointer_id=pointer_id)

    # ==================== 扩展能力 ====================

    def get_screenshot(self, quality: int = 80) -> bytes:
        url = f"{self.base_url}/snapshot?quality={quality}"
        response = self.session.get(url, timeout=self.timeout)
        response.raise_for_status()
        return response.content

    def get_streaming_url(self) -> Dict[str, Any]:
        stream_url = f"http://{self.ip}:{self.streaming_port}"
        return {
            "code": 200,
            "msg": "ok",
            "data": {
                "url": stream_url,
                "api_port": self.api_port,
                "streaming_port": self.streaming_port,
                "webrtc_udp_port": self.webrtc_udp_port,
                "control_port": self.control_port,
                "webrtc": self.get_webrtc_config(),
                "bridged_mode": self.bridged_mode,
            },
            "url": stream_url,
            "path": stream_url,
            "type": "video",
        }

    def get_webrtc_config(self) -> Dict[str, Any]:
        return {
            "host": self.ip,
            "tcp_port": self.streaming_port,
            "udp_port": self.webrtc_udp_port,
            "control_port": self.control_port,
            "api_port": self.api_port,
            "instance_index": self.instance_index,
            "bridged_mode": self.bridged_mode,
        }

    def get_video_stream_url(self) -> Dict[str, Any]:
        return self.get_streaming_url()

    def set_camera_stream(self, stream_type: str, path: str) -> Dict[str, Any]:
        url = f"{self.base_url}/modifydev?cmd=4&type={stream_type}&path={quote(path)}"
        return self._request("GET", url)

    def batch_install_apks(self, zip_file_path: str) -> Dict[str, Any]:
        url = f"{self.base_url}/installapks"
        with open(zip_file_path, "rb") as file_obj:
            files = {"file": file_obj}
            response = self.session.post(url, files=files, timeout=self.timeout)
            response.raise_for_status()
            if response.headers.get("content-type", "").startswith("application/json"):
                return response.json()
            return {"code": 200, "msg": response.text}

    def disable_key(self, enable: bool) -> Dict[str, Any]:
        value = "1" if enable else "0"
        url = f"{self.base_url}/disablekey?value={value}"
        return self._request("GET", url)
