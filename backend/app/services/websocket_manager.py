"""
WebSocket连接管理器
支持1000+并发连接，消息分组推送，心跳检测
"""
from typing import Dict, Set, Optional, Any
from fastapi import WebSocket
from loguru import logger
import asyncio
import json
from datetime import datetime


class WebSocketManager:
    """WebSocket连接管理器 - 支持大规模并发连接"""

    def __init__(self):
        # 按房间分组管理连接
        self.rooms: Dict[str, Set[WebSocket]] = {}
        # 连接到房间的映射
        self.connection_rooms: Dict[WebSocket, Set[str]] = {}
        # 连接心跳时间
        self.heartbeats: Dict[WebSocket, datetime] = {}
        # 最大连接数限制
        self.max_connections = 1000
        # 心跳超时时间（秒）
        self.heartbeat_timeout = 60

    async def connect(self, websocket: WebSocket, room: str = "default"):
        """
        连接WebSocket并加入房间

        Args:
            websocket: WebSocket连接
            room: 房间名称（用于消息分组）
        """
        is_new_connection = websocket not in self.connection_rooms
        total_connections = len(self.connection_rooms)
        if is_new_connection and total_connections >= self.max_connections:
            await websocket.accept()
            await websocket.send_json({
                "type": "error",
                "message": "服务器连接数已达上限"
            })
            await websocket.close()
            logger.warning("WebSocket连接数已达上限，拒绝新连接: room={}", room)
            return False

        await websocket.accept()
        return self.join_room(websocket, room)

    def join_room(self, websocket: WebSocket, room: str = "default") -> bool:
        """
        将已建立的WebSocket连接加入房间

        Args:
            websocket: WebSocket连接
            room: 房间名称
        """
        is_new_connection = websocket not in self.connection_rooms

        if room in self.connection_rooms.get(websocket, set()):
            self.heartbeats[websocket] = datetime.now()
            return True

        # 加入房间
        if room not in self.rooms:
            self.rooms[room] = set()
        self.rooms[room].add(websocket)

        # 记录连接所在房间
        if websocket not in self.connection_rooms:
            self.connection_rooms[websocket] = set()
        self.connection_rooms[websocket].add(room)

        # 记录心跳
        self.heartbeats[websocket] = datetime.now()

        logger.info(f"WebSocket连接成功: room={room}, 当前房间连接数={len(self.rooms[room])}")
        return True

    def disconnect(self, websocket: WebSocket):
        """
        断开WebSocket连接

        Args:
            websocket: WebSocket连接
        """
        # 从所有房间移除
        if websocket in self.connection_rooms:
            for room in self.connection_rooms[websocket]:
                if room in self.rooms:
                    self.rooms[room].discard(websocket)
                    # 如果房间为空，删除房间
                    if not self.rooms[room]:
                        del self.rooms[room]
            del self.connection_rooms[websocket]

        # 删除心跳记录
        if websocket in self.heartbeats:
            del self.heartbeats[websocket]

        logger.info(f"WebSocket连接断开")

    async def send_personal_message(self, message: dict, websocket: WebSocket):
        """
        发送个人消息

        Args:
            message: 消息内容
            websocket: WebSocket连接
        """
        try:
            await websocket.send_json(message)
        except Exception as e:
            logger.error(f"发送个人消息失败: {e}")
            self.disconnect(websocket)

    async def broadcast_to_room(self, room: str, message: dict, exclude: Optional[WebSocket] = None):
        """
        向房间广播消息

        Args:
            room: 房间名称
            message: 消息内容
            exclude: 排除的连接（可选）
        """
        if room not in self.rooms:
            return

        # 批量发送，避免阻塞
        disconnected = []
        tasks = []

        for connection in self.rooms[room]:
            if connection == exclude:
                continue
            tasks.append(self._send_with_error_handling(connection, message, disconnected))

        # 并发发送
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        # 清理断开的连接
        for connection in disconnected:
            self.disconnect(connection)

    async def _send_with_error_handling(self, websocket: WebSocket, message: dict, disconnected: list):
        """
        发送消息并处理错误

        Args:
            websocket: WebSocket连接
            message: 消息内容
            disconnected: 断开连接列表
        """
        try:
            await websocket.send_json(message)
        except Exception as e:
            logger.error(f"发送消息失败: {e}")
            disconnected.append(websocket)

    async def broadcast_to_all(self, message: dict):
        """
        向所有连接广播消息

        Args:
            message: 消息内容
        """
        for room in list(self.rooms.keys()):
            await self.broadcast_to_room(room, message)

    def update_heartbeat(self, websocket: WebSocket):
        """
        更新连接心跳时间

        Args:
            websocket: WebSocket连接
        """
        self.heartbeats[websocket] = datetime.now()

    async def check_heartbeats(self):
        """
        检查心跳超时的连接并断开
        """
        now = datetime.now()
        timeout_connections = []

        for websocket, last_heartbeat in self.heartbeats.items():
            if (now - last_heartbeat).total_seconds() > self.heartbeat_timeout:
                timeout_connections.append(websocket)

        # 断开超时连接
        for websocket in timeout_connections:
            logger.warning(f"WebSocket心跳超时，断开连接")
            try:
                await websocket.close()
            except:
                pass
            self.disconnect(websocket)

    def get_room_connections_count(self, room: str) -> int:
        """
        获取房间连接数

        Args:
            room: 房间名称

        Returns:
            连接数
        """
        return len(self.rooms.get(room, set()))

    def get_total_connections_count(self) -> int:
        """
        获取总连接数

        Returns:
            总连接数
        """
        return len(self.connection_rooms)

    def get_rooms_info(self) -> Dict[str, int]:
        """
        获取所有房间信息

        Returns:
            房间信息字典 {房间名: 连接数}
        """
        return {room: len(conns) for room, conns in self.rooms.items()}


# 全局WebSocket管理器实例
ws_manager = WebSocketManager()


async def start_heartbeat_checker():
    """
    启动心跳检查任务（后台任务）
    """
    while True:
        await asyncio.sleep(30)  # 每30秒检查一次
        await ws_manager.check_heartbeats()
