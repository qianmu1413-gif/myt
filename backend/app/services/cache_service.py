"""
Redis缓存服务
提供设备状态、任务进度、统计数据的缓存功能
"""
from typing import Optional, Dict, Any, List
import json
import time
from loguru import logger

try:
    from app.utils.redis_client import redis_client
except ImportError:
    redis_client = None
    logger.warning("Redis客户端未配置，缓存功能将被禁用")


class CacheService:
    """缓存服务 - 支持大规模并发访问"""

    def __init__(self):
        self.redis = redis_client
        self._redis_enabled = redis_client is not None
        self._redis_error_reported = False
        self._local_cache: dict[str, dict[str, Any]] = {}
        # 缓存TTL配置
        self.ttl_config = {
            "device_status": 30,  # 设备状态缓存30秒
            "task_progress": 300,  # 任务进度缓存5分钟
            "statistics": 300,  # 统计数据缓存5分钟
            "device_list": 60,  # 设备列表缓存1分钟
            "streaming_session": 3600,  # 投屏会话缓存1小时
            "streaming_preview": 20,  # 最近截图缓存20秒
        }

    def _mark_redis_unavailable(self, error: Exception):
        if self._redis_enabled and not self._redis_error_reported:
            logger.warning(f"Redis不可用，已自动切换到本地缓存: {error}")
            self._redis_error_reported = True
        self._redis_enabled = False

    def _set_local_cache(self, key: str, value: Any, ttl: Optional[int] = None):
        expires_at = time.time() + ttl if ttl else None
        self._local_cache[key] = {
            "value": json.dumps(value, ensure_ascii=False),
            "expires_at": expires_at,
        }

    def _get_local_cache(self, key: str) -> Optional[Any]:
        item = self._local_cache.get(key)
        if not item:
            return None

        expires_at = item.get("expires_at")
        if expires_at and expires_at <= time.time():
            self._local_cache.pop(key, None)
            return None

        return json.loads(item["value"])

    def _delete_local_cache(self, key: str):
        self._local_cache.pop(key, None)

    def _cleanup_local_prefix(self, prefix: str):
        for key in list(self._local_cache.keys()):
            if key.startswith(prefix):
                self._local_cache.pop(key, None)

    async def set(self, key: str, value: Any, ttl: Optional[int] = None):
        """
        设置缓存

        Args:
            key: 缓存键
            value: 缓存值
            ttl: 过期时间（秒），None表示不过期
        """
        serialized_value = json.dumps(value, ensure_ascii=False)

        if self._redis_enabled and self.redis:
            try:
                await self.redis.set(key, serialized_value, expire=ttl)
            except Exception as e:
                self._mark_redis_unavailable(e)

        self._set_local_cache(key, value, ttl)

    async def get(self, key: str) -> Optional[Any]:
        """
        获取缓存

        Args:
            key: 缓存键

        Returns:
            缓存值，不存在返回None
        """
        if self._redis_enabled and self.redis:
            try:
                value = await self.redis.get(key)
                if value:
                    return json.loads(value)
            except Exception as e:
                self._mark_redis_unavailable(e)

        return self._get_local_cache(key)

    async def delete(self, key: str):
        """
        删除缓存

        Args:
            key: 缓存键
        """
        if self._redis_enabled and self.redis:
            try:
                await self.redis.delete(key)
            except Exception as e:
                self._mark_redis_unavailable(e)

        self._delete_local_cache(key)

    async def exists(self, key: str) -> bool:
        """
        检查缓存是否存在

        Args:
            key: 缓存键

        Returns:
            是否存在
        """
        if self._redis_enabled and self.redis:
            try:
                return await self.redis.exists(key) > 0
            except Exception as e:
                self._mark_redis_unavailable(e)

        return self._get_local_cache(key) is not None

    # ==================== 设备状态缓存 ====================

    async def cache_device_status(self, device_id: int, status: dict):
        """
        缓存设备状态

        Args:
            device_id: 设备ID
            status: 设备状态数据
        """
        key = f"device:status:{device_id}"
        await self.set(key, status, self.ttl_config["device_status"])

    async def get_device_status(self, device_id: int) -> Optional[dict]:
        """
        获取设备状态缓存

        Args:
            device_id: 设备ID

        Returns:
            设备状态数据
        """
        key = f"device:status:{device_id}"
        return await self.get(key)

    async def cache_device_list(self, group_name: Optional[str], devices: List[dict]):
        """
        缓存设备列表

        Args:
            group_name: 分组名称（None表示全部）
            devices: 设备列表
        """
        key = f"device:list:{group_name or 'all'}"
        await self.set(key, devices, self.ttl_config["device_list"])

    async def get_device_list(self, group_name: Optional[str]) -> Optional[List[dict]]:
        """
        获取设备列表缓存

        Args:
            group_name: 分组名称（None表示全部）

        Returns:
            设备列表
        """
        key = f"device:list:{group_name or 'all'}"
        return await self.get(key)

    async def invalidate_device_cache(self, device_id: Optional[int] = None):
        """
        使设备缓存失效

        Args:
            device_id: 设备ID（None表示清除所有设备缓存）
        """
        if device_id:
            await self.delete(f"device:status:{device_id}")
        else:
            # 清除所有设备相关缓存
            if self._redis_enabled and self.redis:
                try:
                    keys = await self.redis.keys("device:*")
                    if keys:
                        await self.redis.delete(*keys)
                except Exception as e:
                    self._mark_redis_unavailable(e)

            self._cleanup_local_prefix("device:")

    # ==================== 任务进度缓存 ====================

    async def cache_task_progress(self, task_id: str, progress: dict):
        """
        缓存任务进度

        Args:
            task_id: 任务ID
            progress: 进度数据
        """
        key = f"task:progress:{task_id}"
        await self.set(key, progress, self.ttl_config["task_progress"])

    async def get_task_progress(self, task_id: str) -> Optional[dict]:
        """
        获取任务进度缓存

        Args:
            task_id: 任务ID

        Returns:
            进度数据
        """
        key = f"task:progress:{task_id}"
        return await self.get(key)

    async def cache_batch_progress(self, batch_id: str, progress: dict):
        """
        缓存批量任务进度

        Args:
            batch_id: 批量任务ID
            progress: 进度数据
        """
        key = f"batch:progress:{batch_id}"
        await self.set(key, progress, self.ttl_config["task_progress"])

    async def get_batch_progress(self, batch_id: str) -> Optional[dict]:
        """
        获取批量任务进度缓存

        Args:
            batch_id: 批量任务ID

        Returns:
            进度数据
        """
        key = f"batch:progress:{batch_id}"
        return await self.get(key)

    # ==================== 统计数据缓存 ====================

    async def cache_statistics(self, stat_type: str, data: dict):
        """
        缓存统计数据

        Args:
            stat_type: 统计类型（devices/accounts/tasks等）
            data: 统计数据
        """
        key = f"statistics:{stat_type}"
        await self.set(key, data, self.ttl_config["statistics"])

    async def get_statistics(self, stat_type: str) -> Optional[dict]:
        """
        获取统计数据缓存

        Args:
            stat_type: 统计类型

        Returns:
            统计数据
        """
        key = f"statistics:{stat_type}"
        return await self.get(key)

    # ==================== 投屏会话缓存 ====================

    async def cache_streaming_session(self, device_id: int, session: dict):
        """
        缓存投屏会话

        Args:
            device_id: 设备ID
            session: 会话数据
        """
        key = f"streaming:session:{device_id}"
        await self.set(key, session, self.ttl_config["streaming_session"])

    async def get_streaming_session(self, device_id: int) -> Optional[dict]:
        """
        获取投屏会话缓存

        Args:
            device_id: 设备ID

        Returns:
            会话数据
        """
        key = f"streaming:session:{device_id}"
        return await self.get(key)

    async def delete_streaming_session(self, device_id: int):
        """
        删除投屏会话缓存

        Args:
            device_id: 设备ID
        """
        key = f"streaming:session:{device_id}"
        await self.delete(key)

    async def cache_streaming_preview(self, device_id: int, preview: dict):
        """
        缓存最近一次成功截图

        Args:
            device_id: 设备ID
            preview: 截图数据
        """
        key = f"streaming:preview:{device_id}"
        await self.set(key, preview, self.ttl_config["streaming_preview"])

    async def get_streaming_preview(self, device_id: int) -> Optional[dict]:
        """
        获取最近一次成功截图

        Args:
            device_id: 设备ID

        Returns:
            截图数据
        """
        key = f"streaming:preview:{device_id}"
        return await self.get(key)

    async def delete_streaming_preview(self, device_id: int):
        """
        删除最近截图缓存

        Args:
            device_id: 设备ID
        """
        key = f"streaming:preview:{device_id}"
        await self.delete(key)

    # ==================== 批量操作 ====================

    async def mget(self, keys: List[str]) -> List[Optional[Any]]:
        """
        批量获取缓存

        Args:
            keys: 缓存键列表

        Returns:
            缓存值列表
        """
        if not keys:
            return []

        if self._redis_enabled and self.redis:
            try:
                values = await self.redis.mget(keys)
                return [json.loads(v) if v else None for v in values]
            except Exception as e:
                self._mark_redis_unavailable(e)

        return [self._get_local_cache(key) for key in keys]

    async def mset(self, data: Dict[str, Any], ttl: Optional[int] = None):
        """
        批量设置缓存

        Args:
            data: 键值对字典
            ttl: 过期时间（秒）
        """
        if not data:
            return

        if self._redis_enabled and self.redis:
            try:
                serialized_data = {k: json.dumps(v, ensure_ascii=False) for k, v in data.items()}
                await self.redis.mset(serialized_data)
                if ttl:
                    for key in data.keys():
                        await self.redis.expire(key, ttl)
            except Exception as e:
                self._mark_redis_unavailable(e)

        for key, value in data.items():
            self._set_local_cache(key, value, ttl)

    # ==================== 计数器操作 ====================

    async def incr(self, key: str, amount: int = 1) -> int:
        """
        增加计数器

        Args:
            key: 缓存键
            amount: 增加量

        Returns:
            增加后的值
        """
        if self._redis_enabled and self.redis:
            try:
                return await self.redis.incrby(key, amount)
            except Exception as e:
                self._mark_redis_unavailable(e)

        current = self._get_local_cache(key) or 0
        new_value = int(current) + amount
        self._set_local_cache(key, new_value)
        return new_value

    async def decr(self, key: str, amount: int = 1) -> int:
        """
        减少计数器

        Args:
            key: 缓存键
            amount: 减少量

        Returns:
            减少后的值
        """
        if self._redis_enabled and self.redis:
            try:
                return await self.redis.decrby(key, amount)
            except Exception as e:
                self._mark_redis_unavailable(e)

        current = self._get_local_cache(key) or 0
        new_value = int(current) - amount
        self._set_local_cache(key, new_value)
        return new_value


# 全局缓存服务实例
cache_service = CacheService()
