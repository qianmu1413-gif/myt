"""
魔云腾超级SDK客户端封装
用于管理云机集群、容器、应用等高级操作
基于官方文档: https://dev.moyunteng.com/docs/MYTOS/supersdk
"""
import httpx
import json
from typing import Optional, Dict, Any, List
from loguru import logger


class MoyuntengSuperSDK:
    """魔云腾超级SDK客户端 - 用于管理云机集群"""

    def __init__(self, base_url: str, api_key: Optional[str] = None, timeout: int = 60):
        """
        初始化超级SDK客户端

        Args:
            base_url: 超级SDK服务器地址 (如: http://192.168.1.100:8080)
            api_key: API密钥（如果需要）
            timeout: 请求超时时间(秒)
        """
        self.base_url = base_url.rstrip('/')
        self.api_key = api_key
        self.timeout = timeout
        self.client = httpx.AsyncClient(timeout=timeout)

    async def close(self):
        """关闭HTTP客户端"""
        await self.client.aclose()

    @staticmethod
    def _extract_items(payload: Any) -> List[Dict[str, Any]]:
        """从不同响应结构里提取列表项。"""
        if isinstance(payload, list):
            return [item for item in payload if isinstance(item, dict)]

        if not isinstance(payload, dict):
            return []

        for key in ("data", "items", "containers", "list", "results", "msg"):
            value = payload.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]

        return []

    async def _request(self, method: str, endpoint: str, **kwargs) -> Dict[str, Any]:
        """
        发送HTTP请求

        Args:
            method: HTTP方法
            endpoint: API端点
            **kwargs: 其他请求参数

        Returns:
            响应JSON数据
        """
        url = f"{self.base_url}{endpoint}"

        # 添加API密钥到请求头（如果有）
        headers = kwargs.get('headers', {})
        if self.api_key:
            headers['Authorization'] = f"Bearer {self.api_key}"
        kwargs['headers'] = headers

        try:
            response = await self.client.request(method, url, **kwargs)
            response.raise_for_status()
            return response.json()
        except httpx.HTTPError as e:
            logger.error(f"超级SDK请求失败: {url}, 错误: {str(e)}")
            raise
        except json.JSONDecodeError as e:
            logger.error(f"JSON解析失败: {url}, 错误: {str(e)}")
            raise

    async def _request_any(self, method: str, endpoint: str, **kwargs) -> Any:
        """允许返回 JSON 或文本，兼容官方主机侧接口。"""
        url = f"{self.base_url}{endpoint}"
        headers = kwargs.get('headers', {})
        if self.api_key:
            headers['Authorization'] = f"Bearer {self.api_key}"
        kwargs['headers'] = headers

        response = await self.client.request(method, url, **kwargs)
        response.raise_for_status()

        content_type = response.headers.get("content-type", "")
        if "application/json" in content_type:
            return response.json()

        text = response.text.strip()
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            return {"raw": text}

    # ==================== 1. 安卓容器操作API ====================

    async def create_container(self, container_config: Dict[str, Any]) -> Dict[str, Any]:
        """
        创建安卓容器

        Args:
            container_config: 容器配置
                {
                    "name": "容器名称",
                    "image": "镜像名称",
                    "cpu": 2,
                    "memory": 4096,
                    "disk": 20,
                    "port": 10001,
                    "vnc_port": 5901,
                    ...
                }

        Returns:
            创建结果
        """
        return await self._request("POST", "/api/v1/containers", json=container_config)

    async def delete_container(self, container_id: str) -> Dict[str, Any]:
        """
        删除安卓容器

        Args:
            container_id: 容器ID

        Returns:
            删除结果
        """
        return await self._request("DELETE", f"/api/v1/containers/{container_id}")

    async def start_container(self, container_id: str) -> Dict[str, Any]:
        """
        启动安卓容器

        Args:
            container_id: 容器ID

        Returns:
            启动结果
        """
        return await self._request("POST", f"/api/v1/containers/{container_id}/start")

    async def stop_container(self, container_id: str) -> Dict[str, Any]:
        """
        停止安卓容器

        Args:
            container_id: 容器ID

        Returns:
            停止结果
        """
        return await self._request("POST", f"/api/v1/containers/{container_id}/stop")

    async def restart_container(self, container_id: str) -> Dict[str, Any]:
        """
        重启安卓容器

        Args:
            container_id: 容器ID

        Returns:
            重启结果
        """
        return await self._request("POST", f"/api/v1/containers/{container_id}/restart")

    async def get_container(self, container_id: str) -> Dict[str, Any]:
        """
        查询安卓容器信息

        Args:
            container_id: 容器ID

        Returns:
            容器信息
        """
        return await self._request("GET", f"/api/v1/containers/{container_id}")

    async def list_containers(self, page: int = 1, page_size: int = 20,
                             status: Optional[str] = None) -> Dict[str, Any]:
        """
        获取容器列表

        Args:
            page: 页码
            page_size: 每页数量
            status: 状态过滤 (running/stopped/error)

        Returns:
            容器列表
        """
        params = {"page": page, "page_size": page_size}
        if status:
            params["status"] = status
        return await self._request("GET", "/api/v1/containers", params=params)

    async def list_containers_legacy(self, host_ip: str) -> Dict[str, Any]:
        """
        使用官方主机侧旧版 SUPER SDK 路径获取安卓容器列表。
        官方文档对应能力: 获取安卓容器列表。
        """
        return await self._request_any("GET", f"/dc_api/v1/list/{host_ip}")

    async def list_android_instances_legacy(
        self,
        host_ip: str,
        index: int = 0,
        name: str = "",
    ) -> Dict[str, Any]:
        """
        使用官方文档中的旧接口获取安卓容器列表。
        文档路径: /get/{ip}
        """
        params = {}
        if index:
            params["index"] = index
        if name:
            params["name"] = name
        return await self._request_any("GET", f"/get/{host_ip}", params=params)

    async def get_android_detail_legacy(self, host_ip: str, name: str) -> Dict[str, Any]:
        """获取单个安卓容器详情。"""
        return await self._request_any("GET", f"/dc_api/v1/get_android_detail/{host_ip}/{name}")

    async def update_container(self, container_id: str,
                              update_config: Dict[str, Any]) -> Dict[str, Any]:
        """
        更新容器配置

        Args:
            container_id: 容器ID
            update_config: 更新配置

        Returns:
            更新结果
        """
        return await self._request("PUT", f"/api/v1/containers/{container_id}",
                                   json=update_config)

    # ==================== 2. 安卓内应用API ====================

    async def install_app(self, container_id: str, apk_url: str) -> Dict[str, Any]:
        """
        安装应用

        Args:
            container_id: 容器ID
            apk_url: APK下载地址

        Returns:
            安装结果
        """
        data = {"apk_url": apk_url}
        return await self._request("POST",
                                   f"/api/v1/containers/{container_id}/apps/install",
                                   json=data)

    async def uninstall_app(self, container_id: str, package_name: str) -> Dict[str, Any]:
        """
        卸载应用

        Args:
            container_id: 容器ID
            package_name: 应用包名

        Returns:
            卸载结果
        """
        data = {"package": package_name}
        return await self._request("POST",
                                   f"/api/v1/containers/{container_id}/apps/uninstall",
                                   json=data)

    async def start_app(self, container_id: str, package_name: str) -> Dict[str, Any]:
        """
        启动应用

        Args:
            container_id: 容器ID
            package_name: 应用包名

        Returns:
            启动结果
        """
        data = {"package": package_name}
        return await self._request("POST",
                                   f"/api/v1/containers/{container_id}/apps/start",
                                   json=data)

    async def stop_app(self, container_id: str, package_name: str) -> Dict[str, Any]:
        """
        停止应用

        Args:
            container_id: 容器ID
            package_name: 应用包名

        Returns:
            停止结果
        """
        data = {"package": package_name}
        return await self._request("POST",
                                   f"/api/v1/containers/{container_id}/apps/stop",
                                   json=data)

    async def clear_app_data(self, container_id: str, package_name: str) -> Dict[str, Any]:
        """
        清除应用数据

        Args:
            container_id: 容器ID
            package_name: 应用包名

        Returns:
            清除结果
        """
        data = {"package": package_name}
        return await self._request("POST",
                                   f"/api/v1/containers/{container_id}/apps/clear",
                                   json=data)

    async def list_apps(self, container_id: str) -> Dict[str, Any]:
        """
        获取应用列表

        Args:
            container_id: 容器ID

        Returns:
            应用列表
        """
        return await self._request("GET", f"/api/v1/containers/{container_id}/apps")

    # ==================== 3. 主机API ====================

    async def list_hosts(self) -> Dict[str, Any]:
        """
        获取主机列表

        Returns:
            主机列表
        """
        return await self._request("GET", "/api/v1/hosts")

    async def get_host(self, host_id: str) -> Dict[str, Any]:
        """
        获取主机信息

        Args:
            host_id: 主机ID

        Returns:
            主机信息
        """
        return await self._request("GET", f"/api/v1/hosts/{host_id}")

    async def get_host_resources(self, host_id: str) -> Dict[str, Any]:
        """
        获取主机资源使用情况

        Args:
            host_id: 主机ID

        Returns:
            资源使用情况 (CPU、内存、磁盘等)
        """
        return await self._request("GET", f"/api/v1/hosts/{host_id}/resources")

    async def get_host_containers(self, host_id: str) -> Dict[str, Any]:
        """
        获取主机上的容器列表

        Args:
            host_id: 主机ID

        Returns:
            容器列表
        """
        return await self._request("GET", f"/api/v1/hosts/{host_id}/containers")

    # ==================== 4. 摄像头推流API ====================

    async def start_camera_stream(self, container_id: str,
                                  stream_config: Dict[str, Any]) -> Dict[str, Any]:
        """
        启动摄像头推流

        Args:
            container_id: 容器ID
            stream_config: 推流配置
                {
                    "type": "rtmp/webrtc",
                    "url": "推流地址",
                    "quality": "high/medium/low"
                }

        Returns:
            推流结果
        """
        return await self._request("POST",
                                   f"/api/v1/containers/{container_id}/camera/start",
                                   json=stream_config)

    async def stop_camera_stream(self, container_id: str) -> Dict[str, Any]:
        """
        停止摄像头推流

        Args:
            container_id: 容器ID

        Returns:
            停止结果
        """
        return await self._request("POST",
                                   f"/api/v1/containers/{container_id}/camera/stop")

    async def get_camera_stream_status(self, container_id: str) -> Dict[str, Any]:
        """
        获取摄像头推流状态

        Args:
            container_id: 容器ID

        Returns:
            推流状态
        """
        return await self._request("GET",
                                   f"/api/v1/containers/{container_id}/camera/status")

    # ==================== 批量操作 ====================

    async def batch_create_containers(self, configs: List[Dict[str, Any]]) -> Dict[str, Any]:
        """
        批量创建容器

        Args:
            configs: 容器配置列表

        Returns:
            批量创建结果
        """
        return await self._request("POST", "/api/v1/containers/batch", json=configs)

    async def batch_start_containers(self, container_ids: List[str]) -> Dict[str, Any]:
        """
        批量启动容器

        Args:
            container_ids: 容器ID列表

        Returns:
            批量启动结果
        """
        data = {"container_ids": container_ids}
        return await self._request("POST", "/api/v1/containers/batch/start", json=data)

    async def batch_stop_containers(self, container_ids: List[str]) -> Dict[str, Any]:
        """
        批量停止容器

        Args:
            container_ids: 容器ID列表

        Returns:
            批量停止结果
        """
        data = {"container_ids": container_ids}
        return await self._request("POST", "/api/v1/containers/batch/stop", json=data)

    async def batch_delete_containers(self, container_ids: List[str]) -> Dict[str, Any]:
        """
        批量删除容器

        Args:
            container_ids: 容器ID列表

        Returns:
            批量删除结果
        """
        data = {"container_ids": container_ids}
        return await self._request("POST", "/api/v1/containers/batch/delete", json=data)

    # ==================== 统计和监控 ====================

    async def get_cluster_statistics(self) -> Dict[str, Any]:
        """
        获取集群统计信息

        Returns:
            集群统计 (总容器数、运行中、停止、资源使用等)
        """
        return await self._request("GET", "/api/v1/statistics/cluster")

    async def get_container_logs(self, container_id: str,
                                 lines: int = 100) -> Dict[str, Any]:
        """
        获取容器日志

        Args:
            container_id: 容器ID
            lines: 日志行数

        Returns:
            容器日志
        """
        params = {"lines": lines}
        return await self._request("GET",
                                   f"/api/v1/containers/{container_id}/logs",
                                   params=params)
