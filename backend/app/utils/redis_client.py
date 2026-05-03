"""
Redis客户端工具
"""
import redis.asyncio as aioredis
from typing import Optional, Any
import json
from app.config import get_settings

settings = get_settings()


class RedisClient:
    """Redis客户端封装"""

    def __init__(self):
        self.redis: Optional[aioredis.Redis] = None

    async def connect(self):
        """连接Redis"""
        if not self.redis:
            self.redis = await aioredis.from_url(
                settings.REDIS_URL,
                encoding="utf-8",
                decode_responses=True
            )

    async def close(self):
        """关闭连接"""
        if self.redis:
            await self.redis.close()

    async def get(self, key: str) -> Optional[str]:
        """获取值"""
        await self.connect()
        return await self.redis.get(key)

    async def set(self, key: str, value: Any, expire: int = None):
        """设置值"""
        await self.connect()
        if isinstance(value, (dict, list)):
            value = json.dumps(value)
        await self.redis.set(key, value, ex=expire)

    async def delete(self, *keys: str):
        """删除一个或多个键"""
        if not keys:
            return 0
        await self.connect()
        return await self.redis.delete(*keys)

    async def exists(self, key: str) -> bool:
        """检查键是否存在"""
        await self.connect()
        return await self.redis.exists(key)

    async def expire(self, key: str, seconds: int):
        """设置过期时间"""
        await self.connect()
        await self.redis.expire(key, seconds)

    async def incr(self, key: str) -> int:
        """自增"""
        await self.connect()
        return await self.redis.incr(key)

    async def incrby(self, key: str, amount: int) -> int:
        """按指定数值自增"""
        await self.connect()
        return await self.redis.incrby(key, amount)

    async def decr(self, key: str) -> int:
        """自减"""
        await self.connect()
        return await self.redis.decr(key)

    async def decrby(self, key: str, amount: int) -> int:
        """按指定数值自减"""
        await self.connect()
        return await self.redis.decrby(key, amount)

    async def hget(self, name: str, key: str) -> Optional[str]:
        """获取哈希表字段值"""
        await self.connect()
        return await self.redis.hget(name, key)

    async def hset(self, name: str, key: str, value: Any):
        """设置哈希表字段值"""
        await self.connect()
        if isinstance(value, (dict, list)):
            value = json.dumps(value)
        await self.redis.hset(name, key, value)

    async def hgetall(self, name: str) -> dict:
        """获取哈希表所有字段"""
        await self.connect()
        return await self.redis.hgetall(name)

    async def lpush(self, key: str, *values):
        """列表左侧推入"""
        await self.connect()
        return await self.redis.lpush(key, *values)

    async def rpush(self, key: str, *values):
        """列表右侧推入"""
        await self.connect()
        return await self.redis.rpush(key, *values)

    async def lpop(self, key: str) -> Optional[str]:
        """列表左侧弹出"""
        await self.connect()
        return await self.redis.lpop(key)

    async def rpop(self, key: str) -> Optional[str]:
        """列表右侧弹出"""
        await self.connect()
        return await self.redis.rpop(key)

    async def lrange(self, key: str, start: int, end: int) -> list:
        """获取列表范围"""
        await self.connect()
        return await self.redis.lrange(key, start, end)

    async def mget(self, keys: list[str]) -> list:
        """批量获取多个键"""
        await self.connect()
        return await self.redis.mget(keys)

    async def mset(self, mapping: dict[str, Any]):
        """批量设置多个键"""
        await self.connect()
        serialized_mapping = {}
        for key, value in mapping.items():
            if isinstance(value, (dict, list)):
                serialized_mapping[key] = json.dumps(value)
            else:
                serialized_mapping[key] = value
        return await self.redis.mset(serialized_mapping)

    async def keys(self, pattern: str) -> list[str]:
        """按模式查询键"""
        await self.connect()
        return await self.redis.keys(pattern)


# 全局Redis客户端实例
redis_client = RedisClient()
