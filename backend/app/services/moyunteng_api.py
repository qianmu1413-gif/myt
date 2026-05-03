"""
魔云腾API客户端封装
基于官方文档: https://dev.moyunteng.com/docs/android/mytApi
"""
import requests
import json
import base64
from typing import Optional, Dict, Any, List
from urllib.parse import quote, urlencode
from tenacity import retry, stop_after_attempt, wait_exponential
from loguru import logger

from app.services.moyunteng_endpoint_resolver import resolve_device_host


class MoyuntengAPIClient:
    """魔云腾API客户端"""

    def __init__(self, ip: str, port: int, timeout: int = 30):
        """
        初始化API客户端

        Args:
            ip: 设备IP地址
            port: 设备端口
            timeout: 请求超时时间(秒)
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
        self.base_url = f"http://{self.ip}:{port}"
        self.timeout = timeout
        self.session = requests.Session()

    def close(self):
        """关闭HTTP会话"""
        self.session.close()

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=2, max=10))
    def _request(self, method: str, url: str, **kwargs) -> Dict[str, Any]:
        """
        发送HTTP请求（带重试机制）

        Args:
            method: HTTP方法
            url: 请求URL
            **kwargs: 其他请求参数

        Returns:
            响应JSON数据
        """
        try:
            response = self.session.request(method, url, timeout=self.timeout, **kwargs)
            response.raise_for_status()
            return response.json()
        except requests.RequestException as e:
            logger.error(f"HTTP请求失败: {url}, 错误: {str(e)}")
            raise
        except json.JSONDecodeError as e:
            logger.error(f"JSON解析失败: {url}, 错误: {str(e)}")
            raise

    # ==================== 设备信息管理 ====================

    def backup_device_info(self) -> Dict[str, Any]:
        """
        备份设备信息

        Returns:
            设备信息数据
        """
        url = f"{self.base_url}/modifydev?cmd=8"
        return self._request("GET", url)

    def restore_device_info(self, device_data: str) -> Dict[str, Any]:
        """
        还原设备信息

        Args:
            device_data: 设备信息字符串（需要URL编码）

        Returns:
            操作结果
        """
        encoded_data = quote(device_data)
        url = f"{self.base_url}/modifydev?cmd=9&data={encoded_data}"
        return self._request("GET", url)

    def update_device_info(self, device_data: List[Dict]) -> Dict[str, Any]:
        """
        更新设备信息

        Args:
            device_data: 设备信息列表
            例如: [{"id": 0, "name": "PropRw", "description": "sim.imsi", "value": "12344567"}]

        Returns:
            操作结果
        """
        params = {"data": json.dumps(device_data)}
        encoded_params = urlencode(params)
        url = f"{self.base_url}/modifydev?cmd=21&{encoded_params}"
        return self._request("GET", url)

    def random_device_info(self) -> Dict[str, Any]:
        """
        随机设备信息

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?cmd=2"
        return self._request("GET", url)

    def update_fingerprint(self, fingerprint_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        更新指纹信息

        Args:
            fingerprint_data: 指纹信息字典
            包含: lac, cid, lat, lon, mcc, mnc, phonenumber, country, language,
                 timezone, opercode, opername, iccid, imsi, imei, gaid

        Returns:
            操作结果
        """
        json_str = json.dumps(fingerprint_data)
        params = {"data": json_str}
        query_string = urlencode(params)
        url = f"{self.base_url}/modifydev?cmd=7&{query_string}"
        return self._request("GET", url)

    # ==================== 应用管理 ====================

    def set_app_root_permission(self, package: str, root: bool = True) -> Dict[str, Any]:
        """
        设置应用Root权限

        Args:
            package: 应用包名
            root: 是否启用root权限

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?cmd=10&pkg={package}&root={str(root).lower()}"
        return self._request("GET", url)

    def hide_apps(self, packages: List[str]) -> Dict[str, Any]:
        """
        隐藏应用信息

        Args:
            packages: 应用包名列表

        Returns:
            操作结果
        """
        json_str = json.dumps(packages)
        encoded_text = base64.urlsafe_b64encode(json_str.encode("utf-8")).decode("utf-8")
        url = f"{self.base_url}/modifydev?cmd=3&data={encoded_text}"
        return self._request("GET", url)

    def set_app_permission(self, package: str) -> Dict[str, Any]:
        """
        设置应用权限

        Args:
            package: 应用包名

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?cmd=18&pkg={package}"
        return self._request("GET", url)

    def disguise_app(self, app_info: List[Dict]) -> Dict[str, Any]:
        """
        伪装应用

        Args:
            app_info: 应用信息列表
            例如: [{"pkg": "com.test", "label": "测试", "versionCode": "13",
                   "versionName": "1.5.6", "flags": 0}]

        Returns:
            操作结果
        """
        params = {"data": json.dumps(app_info)}
        query_string = urlencode(params)
        url = f"{self.base_url}/modifydev?cmd=24&{query_string}"
        return self._request("GET", url)

    def export_app_info(self, backup_path: str) -> Dict[str, Any]:
        """
        导出app信息

        Args:
            backup_path: 备份路径

        Returns:
            操作结果
        """
        data = {"cmd": "backup", "backuppath": backup_path}
        url = f"{self.base_url}/backrestore"
        return self._request("POST", url, data=data)

    def import_app_info(self, backup_path: str) -> Dict[str, Any]:
        """
        导入app信息

        Args:
            backup_path: 备份文件路径

        Returns:
            操作结果
        """
        data = {"cmd": "recovery", "backuppath": backup_path}
        url = f"{self.base_url}/backrestore"
        return self._request("POST", url, data=data)

    def keep_app_alive(self, cmd: int, package: Optional[str] = None) -> Dict[str, Any]:
        """
        后台保活

        Args:
            cmd: 命令类型 (1=查询, 2=增加, 3=删除, 4=更新)
            package: 应用包名 (cmd=2或3时需要)

        Returns:
            操作结果
        """
        url = f"{self.base_url}/background?cmd={cmd}"
        if package:
            url += f"&package={package}"
        return self._request("GET", url)

    # ==================== ADB命令 ====================

    def execute_adb_command(self, cmdline: str) -> Dict[str, Any]:
        """
        执行ADB命令

        Args:
            cmdline: ADB命令行

        Returns:
            命令执行结果
        """
        url = f"{self.base_url}/modifydev?cmd=6&cmdline={quote(cmdline)}"
        return self._request("GET", url)

    # ==================== 文件管理 ====================

    def list_files(self, path: str) -> Dict[str, Any]:
        """
        获取文件列表

        Args:
            path: 目录路径

        Returns:
            文件列表
        """
        url = f"{self.base_url}/files?list={quote(path)}"
        return self._request("GET", url)

    def download_file(self, file_path: str) -> bytes:
        """
        下载文件

        Args:
            file_path: 文件路径

        Returns:
            文件内容
        """
        url = f"{self.base_url}/files?download={quote(file_path)}"
        response = self.session.get(url, timeout=self.timeout)
        response.raise_for_status()
        return response.content

    # ==================== 代理设置 ====================

    def query_proxy_status(self) -> Dict[str, Any]:
        """
        查询S5代理状态

        Returns:
            代理状态信息
        """
        url = f"{self.base_url}/proxy?cmd=1"
        return self._request("GET", url)

    def set_proxy(self, ip: str, port: int, username: str,
                       password: str, proxy_type: int = 2) -> Dict[str, Any]:
        """
        设置S5代理

        Args:
            ip: 代理服务器地址
            port: 代理服务器端口
            username: 用户名
            password: 密码
            proxy_type: 域名模式 (0=不启用, 1=启用, 2=默认)

        Returns:
            操作结果
        """
        url = (f"{self.base_url}/proxy?cmd=2&ip={ip}&port={port}"
               f"&usr={username}&pwd={password}&type={proxy_type}")
        return self._request("GET", url)

    def stop_proxy(self) -> Dict[str, Any]:
        """
        停止S5代理

        Returns:
            操作结果
        """
        url = f"{self.base_url}/proxy?cmd=3"
        return self._request("GET", url)

    def set_proxy_domain_filter(self, domains: List[str]) -> Dict[str, Any]:
        """
        设置S5域名过滤

        Args:
            domains: 域名列表

        Returns:
            操作结果
        """
        url = f"{self.base_url}/proxy?cmd=4"
        return self._request("POST", url, json=domains)

    # ==================== 摄像头和视频流 ====================

    def get_video_stream_url(self) -> Dict[str, Any]:
        """
        获取视频流地址

        Returns:
            视频流信息
        """
        url = f"{self.base_url}/modifydev?cmd=5"
        return self._request("GET", url)

    def set_camera_stream(self, stream_type: str, path: str) -> Dict[str, Any]:
        """
        设置摄像头视频流

        Args:
            stream_type: 视频流类型 (video/webrtc/image)
            path: 视频流地址

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?cmd=4&type={stream_type}&path={quote(path)}"
        return self._request("GET", url)

    def start_virtual_camera(self, path: Optional[str] = None) -> Dict[str, Any]:
        """
        虚拟摄像头热启动

        Args:
            path: rtmp地址或本地地址（首次使用需要传参）

        Returns:
            操作结果
        """
        url = f"{self.base_url}/camera?cmd=start"
        if path:
            url += f"&path={quote(path)}"
        return self._request("GET", url)

    def stop_virtual_camera(self) -> Dict[str, Any]:
        """
        停止虚拟摄像头

        Returns:
            操作结果
        """
        url = f"{self.base_url}/camera?cmd=stop"
        return self._request("GET", url)

    def rotate_camera(self, angle: int) -> Dict[str, Any]:
        """
        旋转摄像头

        Args:
            angle: 旋转角度

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?cmd=22&angle={angle}"
        return self._request("GET", url)

    # ==================== 其他功能 ====================

    def set_language(self, language: str) -> Dict[str, Any]:
        """
        设置语言

        Args:
            language: 语言代码 (如: zh, en)

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?cmd=11&language={language}"
        return self._request("GET", url)

    def set_language_and_country(self, language: str, country: str) -> Dict[str, Any]:
        """
        设置语言和国家

        Args:
            language: 语言代码
            country: 国家代码

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?cmd=12&language={language}&country={country}"
        return self._request("GET", url)

    def set_location(self, latitude: float, longitude: float) -> Dict[str, Any]:
        """
        设置经纬度

        Args:
            latitude: 纬度
            longitude: 经度

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?cmd=13&lat={latitude}&lon={longitude}"
        return self._request("GET", url)

    def get_clipboard(self) -> Dict[str, Any]:
        """
        获取剪贴板内容

        Returns:
            剪贴板内容
        """
        url = f"{self.base_url}/modifydev?cmd=14"
        return self._request("GET", url)

    def set_clipboard(self, content: str) -> Dict[str, Any]:
        """
        设置剪贴板内容

        Args:
            content: 剪贴板内容

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?cmd=15&content={quote(content)}"
        return self._request("GET", url)

    def send_sms(self, address: str, body: str,
                      scaddress: Optional[str] = None) -> Dict[str, Any]:
        """
        接收短信

        Args:
            address: 接收号码
            body: 短信内容
            scaddress: 短信中心号码

        Returns:
            操作结果
        """
        url = f"{self.base_url}/sms?cmd=4"
        data = {"address": address, "body": body}
        if scaddress:
            data["scaddress"] = scaddress
        return self._request("POST", url, json=data,
                                   headers={"Content-Type": "application/json"})

    def add_contacts(self, contacts: List[Dict[str, str]]) -> Dict[str, Any]:
        """
        添加联系人

        Args:
            contacts: 联系人列表
            例如: [{"user": "张三", "tel": "+8613800138000"}]

        Returns:
            操作结果
        """
        params = {"data": json.dumps(contacts)}
        query_string = urlencode(params)
        url = f"{self.base_url}/modifydev?cmd=23&{query_string}"
        return self._request("GET", url)

    # ==================== UIAutomator2 支持 ====================

    def install_uiautomator2(self) -> bool:
        """
        在云机上安装UIAutomator2 ATX Agent

        Returns:
            是否安装成功
        """
        try:
            # 方法1: 通过Python包安装
            import uiautomator2 as u2
            device_addr = f"{self.ip}:{self.port}"

            logger.info(f"开始安装UIAutomator2到设备: {device_addr}")

            # 连接并初始化设备
            d = u2.connect(device_addr)

            # 检查是否已安装
            if d.agent_alive:
                logger.info("UIAutomator2已安装并运行")
                return True

            # 安装ATX Agent
            logger.info("正在安装ATX Agent...")
            # u2会自动下载并安装
            d.healthcheck()

            logger.info("UIAutomator2安装成功")
            return True

        except Exception as e:
            logger.error(f"UIAutomator2安装失败: {str(e)}")

            # 方法2: 通过ADB命令安装（备用）
            try:
                logger.info("尝试通过ADB命令安装...")

                # 下载并安装ATX Agent
                commands = [
                    "shell mkdir -p /data/local/tmp",
                    "shell curl -L https://github.com/openatx/atx-agent/releases/latest/download/atx-agent_linux_armv7.tar.gz -o /data/local/tmp/atx-agent.tar.gz",
                    "shell tar -xzf /data/local/tmp/atx-agent.tar.gz -C /data/local/tmp",
                    "shell chmod 755 /data/local/tmp/atx-agent",
                    "shell /data/local/tmp/atx-agent server -d"
                ]

                for cmd in commands:
                    result = self.execute_adb_command(cmd)
                    if result.get("code") != 200:
                        logger.error(f"命令执行失败: {cmd}")
                        return False

                logger.info("UIAutomator2通过ADB安装成功")
                return True

            except Exception as e2:
                logger.error(f"ADB安装也失败: {str(e2)}")
                return False

    def get_uiautomator2_device(self):
        """
        获取UIAutomator2设备对象

        Returns:
            UIAutomator2设备对象
        """
        try:
            import uiautomator2 as u2
            device_addr = f"{self.ip}:{self.port}"
            d = u2.connect(device_addr)

            # 检查连接
            if not d.agent_alive:
                logger.warning("UIAutomator2 Agent未运行，尝试启动...")
                d.healthcheck()

            logger.info(f"UIAutomator2连接成功: {device_addr}")
            return d

        except Exception as e:
            logger.error(f"获取UIAutomator2设备失败: {str(e)}")
            raise

    def check_uiautomator2_status(self) -> Dict[str, Any]:
        """
        检查UIAutomator2状态

        Returns:
            状态信息
        """
        try:
            import uiautomator2 as u2
            device_addr = f"{self.ip}:{self.port}"
            d = u2.connect(device_addr)

            return {
                "installed": True,
                "agent_alive": d.agent_alive,
                "device_info": d.device_info,
                "address": device_addr
            }

        except Exception as e:
            return {
                "installed": False,
                "error": str(e),
                "address": f"{self.ip}:{self.port}"
            }

    def switch_input_method(self, ime: str) -> Dict[str, Any]:
        """
        切换默认输入法

        Args:
            ime: 输入法包名

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?cmd=20&ime={ime}"
        return self._request("GET", url)

    def set_shake_status(self, enable: bool) -> Dict[str, Any]:
        """
        设置摇一摇状态

        Args:
            enable: 是否启用

        Returns:
            操作结果
        """
        shake_value = "1" if enable else "0"
        url = f"{self.base_url}/modifydev?cmd=17&shake={shake_value}"
        return self._request("GET", url)

    def disable_key(self, enable: bool) -> Dict[str, Any]:
        """
        屏蔽按键

        Args:
            enable: 是否启用屏蔽 (True=开启, False=关闭)

        Returns:
            操作结果
        """
        value = "1" if enable else "0"
        url = f"{self.base_url}/disablekey?value={value}"
        return self._request("GET", url)

    def update_google_info(self) -> Dict[str, Any]:
        """
        单独更新谷歌信息

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?cmd=26"
        return self._request("GET", url)

    # ==================== 补充遗漏的接口 ====================

    def async_random_device_info(self) -> Dict[str, Any]:
        """
        异步随机设备信息

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?cmd=2&isasync=true"
        return self._request("GET", url)

    def set_audio_resource(self, audio_path: str) -> Dict[str, Any]:
        """
        设置音频资源

        Args:
            audio_path: 音频文件路径

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?cmd=16&path={quote(audio_path)}"
        return self._request("GET", url)

    def set_custom_device_info(self, custom_data: Dict[str, Any]) -> Dict[str, Any]:
        """
        设置自定义设备信息

        Args:
            custom_data: 自定义设备信息字典

        Returns:
            操作结果
        """
        json_str = json.dumps(custom_data)
        params = {"data": json_str}
        query_string = urlencode(params)
        url = f"{self.base_url}/modifydev?cmd=25&{query_string}"
        return self._request("GET", url)

    def set_resolution_filter(self, package: str, enable: bool) -> Dict[str, Any]:
        """
        设置分辨率感知白名单

        Args:
            package: 应用包名
            enable: 是否启用过滤

        Returns:
            操作结果
        """
        filter_value = "true" if enable else "false"
        url = f"{self.base_url}/modifydev?cmd=19&pkg={package}&filter={filter_value}"
        return self._request("GET", url)

    def set_global_dns_acceleration(self, host: str) -> Dict[str, Any]:
        """
        设置全球域名加速

        Args:
            host: 加速域名

        Returns:
            操作结果
        """
        url = f"{self.base_url}/modifydev?sethost={host}"
        return self._request("GET", url)

    def upload_google_certificate(self, file_path: str) -> Dict[str, Any]:
        """
        上传Google证书

        Args:
            file_path: 证书文件路径

        Returns:
            操作结果
        """
        url = f"{self.base_url}/uploadkeybox"
        with open(file_path, 'rb') as f:
            files = {'fileToUpload': f}
            response = self.session.post(url, files=files, timeout=self.timeout)
            response.raise_for_status()
            return {"code": 200, "message": response.text}

    def batch_install_apks(self, zip_file_path: str) -> Dict[str, Any]:
        """
        批量安装apks/xapk分包

        Args:
            zip_file_path: 包含多个APK文件的ZIP压缩包路径

        Returns:
            操作结果
        """
        url = f"{self.base_url}/installapks"
        with open(zip_file_path, 'rb') as f:
            files = {'file': f}
            response = self.session.post(url, files=files, timeout=self.timeout)
            response.raise_for_status()
            return response.json() if response.headers.get('content-type', '').startswith('application/json') else {"code": 200, "message": response.text}
