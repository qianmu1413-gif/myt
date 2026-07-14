from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Dict, Iterable, Optional, Sequence, Union

from app.models.device import Device
from app.services.xhs_note_publish_runner import (
    XHSNotePublishOptions,
    XHSNotePublishRuntime,
    run_note_publish,
)


class XHSNotePublishService:
    _locks: dict[int, asyncio.Lock] = {}

    @classmethod
    def _get_lock(cls, device_id: int) -> asyncio.Lock:
        lock = cls._locks.get(int(device_id))
        if lock is None:
            lock = asyncio.Lock()
            cls._locks[int(device_id)] = lock
        return lock

    @classmethod
    def _resolve_runtime(cls, device: Device) -> dict[str, Any]:
        if str(device.api_version or "").lower() != "v3":
            raise ValueError("当前仅支持 V3 小红书云机发布")

        api_port = int(device.port or 0)
        if api_port <= 0:
            raise ValueError("当前云机缺少 API 端口，无法发布")

        if api_port % 100 != 1:
            raise ValueError(f"当前端口 {api_port} 不是标准 V3 安卓 API 端口，暂不支持自动发布")

        host = str(device.ip_address or "").strip()
        if not host:
            raise ValueError("当前云机缺少主机 IP，无法发布")

        return {
            "host": host,
            "api_port": api_port,
            "adb_port": api_port - 1,
        }

    @classmethod
    async def run(
        cls,
        device: Device,
        *,
        mode: str = "publish",
        title: str = "",
        body: str = "",
        topics: Optional[Iterable[str]] = None,
        image_paths: Optional[Sequence[Union[str, Path]]] = None,
        cover_image: Optional[Union[str, Path]] = None,
        remote_album_dir: str = "",
        album_name: str = "",
        timeout_seconds: int = 420,
    ) -> Dict[str, Any]:
        runtime = cls._resolve_runtime(device)
        lock = cls._get_lock(int(device.id))

        async with lock:
            result = await run_note_publish(
                XHSNotePublishRuntime(
                    host=str(runtime["host"]),
                    adb_port=int(runtime["adb_port"]),
                    api_port=int(runtime["api_port"]),
                ),
                options=XHSNotePublishOptions(
                    mode=str(mode or "publish"),
                    title=str(title or ""),
                    body=str(body or ""),
                    topics=tuple(topics or ()),
                    image_paths=tuple(image_paths or ()),
                    cover_image=cover_image,
                    remote_album_dir=str(remote_album_dir or ""),
                    album_name=str(album_name or ""),
                    timeout_seconds=max(int(timeout_seconds), 30),
                ),
            )
            result["publish_success"] = bool(result.get("success"))
            result["published_link"] = str(result.get("note_link") or "").strip() or None
            return result
