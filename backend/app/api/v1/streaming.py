"""
投屏和远程控制 API
统一走设备版本分流后的客户端。
"""
import asyncio
import base64
import socket
import time
import zlib
from collections import deque
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Dict, Optional
from urllib.parse import urlencode

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import AsyncSessionLocal, get_db
from app.models.cloud_instance import CloudInstance
from app.models.device import Device, DeviceStatus
from app.security import websocket_has_console_token
from app.services.cache_service import cache_service
from app.services.device_manager import DeviceManager
from app.services.moyunteng_endpoint_resolver import get_configured_lan_host_ip, get_configured_public_host_ip
from app.services.redroid_direct_control import RedroidDirectControlService, RedroidDirectError
from app.services.xhs_note_publish_service import XHSNotePublishService

router = APIRouter()
REPO_ROOT = Path(__file__).resolve().parents[4]
WEBPLAYER_DIR_CANDIDATES = [
    REPO_ROOT / "mytxt-ui" / "dist" / "webplayer",
    REPO_ROOT / "mytxt-ui" / "public" / "webplayer",
    REPO_ROOT / "frontend" / "public" / "webplayer",
    Path("/app/mytxt-ui/dist/webplayer"),
]
settings = get_settings()
_PRIVATE_IP_PREFIXES = ("10.", "127.", "192.168.")
_PREFERRED_DEVICE_HOST_CACHE: dict[tuple[int, int], tuple[str, float]] = {}
_RUNTIME_CONTROL_PORT_CACHE: dict[tuple[str, int, bool], int] = {}
V3_RUNTIME_CONTROL_TIMEOUT_SECONDS = 1.2
V3_RUNTIME_WS_CONTROL_TIMEOUT_SECONDS = 0.65


class StartStreamingRequest(BaseModel):
    """启动单台设备投屏。"""

    stream_type: str = "rtmp"
    quality: str = "high"
    force_refresh: bool = False


class BatchStartStreamingRequest(BaseModel):
    """批量启动投屏。"""

    device_ids: list[int] = Field(default_factory=list)
    stream_type: str = "rtmp"
    quality: str = "high"


class TapRequest(BaseModel):
    x: int
    y: int


class SwipeRequest(BaseModel):
    x1: int
    y1: int
    x2: int
    y2: int
    duration: int = 300


class TouchActionRequest(BaseModel):
    action: str
    x: int
    y: int
    pointer_id: int = 1


class InputRequest(BaseModel):
    text: str


class KeyEventRequest(BaseModel):
    keycode: int


class RuntimeScreenshotRequest(BaseModel):
    host_ip: str = Field(..., min_length=1, max_length=64)
    api_port: int = Field(..., gt=0, le=65535)
    api_version: str = "v3"
    quality: str = "low"


class RuntimeStartStreamingRequest(RuntimeScreenshotRequest):
    stream_type: str = "webrtc"


class RuntimeTapRequest(BaseModel):
    host_ip: str = Field(..., min_length=1, max_length=64)
    api_port: int = Field(..., gt=0, le=65535)
    api_version: str = "v3"
    x: int
    y: int


class RuntimeSwipeRequest(BaseModel):
    host_ip: str = Field(..., min_length=1, max_length=64)
    api_port: int = Field(..., gt=0, le=65535)
    api_version: str = "v3"
    x1: int
    y1: int
    x2: int
    y2: int
    duration: int = 300


class RuntimeInputRequest(BaseModel):
    host_ip: str = Field(..., min_length=1, max_length=64)
    api_port: int = Field(..., gt=0, le=65535)
    api_version: str = "v3"
    text: str


class RuntimeKeyEventRequest(BaseModel):
    host_ip: str = Field(..., min_length=1, max_length=64)
    api_port: int = Field(..., gt=0, le=65535)
    api_version: str = "v3"
    keycode: int


class RuntimeTouchActionRequest(BaseModel):
    host_ip: str = Field(..., min_length=1, max_length=64)
    api_port: int = Field(..., gt=0, le=65535)
    api_version: str = "v3"
    action: str
    x: int
    y: int
    pointer_id: int = 1


class RedroidDirectTarget(BaseModel):
    container_name: str = Field(..., min_length=1, max_length=120)


class RedroidDirectScreenshotRequest(RedroidDirectTarget):
    quality: str = "low"


class RedroidDirectTapRequest(RedroidDirectTarget):
    x: int
    y: int


class RedroidDirectSwipeRequest(RedroidDirectTarget):
    x1: int
    y1: int
    x2: int
    y2: int
    duration: int = 300


class RedroidDirectInputRequest(RedroidDirectTarget):
    text: str


class RedroidDirectKeyEventRequest(RedroidDirectTarget):
    keycode: int


class XHSNoteActionRequest(BaseModel):
    timeout_seconds: int = Field(default=420, ge=30, le=1200)
    title: str = Field(default="", description="笔记标题")
    body: str = Field(default="", description="笔记正文")
    topics: list[str] = Field(default_factory=list, description="话题列表")
    image_paths: list[str] = Field(default_factory=list, description="正文图片路径")
    cover_image: Optional[str] = Field(default=None, description="封面图片路径")
    remote_album_dir: str = Field(default="", description="远端相册目录")
    album_name: str = Field(default="", description="相册名称")


def _normalize_quality(quality: str) -> str:
    value = str(quality or "").strip().lower()
    alias_mapping = {
        "best": "high",
        "standard": "medium",
        "smooth": "low",
    }
    return alias_mapping.get(value, value or "high")


def _extract_stream_url(stream_info: Dict[str, Any]) -> Optional[str]:
    if not stream_info:
        return None
    if stream_info.get("url"):
        return stream_info["url"]
    if stream_info.get("path"):
        return stream_info["path"]
    if stream_info.get("addr"):
        return stream_info["addr"]

    data = stream_info.get("data") or {}
    return data.get("url") or data.get("path") or data.get("addr")


def _resolve_webplayer_entry() -> Optional[Path]:
    webplayer_dir = next((path for path in WEBPLAYER_DIR_CANDIDATES if path.exists()), None)
    if not webplayer_dir:
        return None
    for candidate in ("play.html", "player.html"):
        entry = webplayer_dir / candidate
        if entry.exists():
            return entry
    return None


def _quality_to_param(quality: str) -> str:
    quality = _normalize_quality(quality)
    return "0" if quality == "low" else "1"


def _quality_to_snapshot_value(quality: str) -> int:
    quality = _normalize_quality(quality)
    mapping = {
        "high": 95,
        "medium": 80,
        "low": 60,
    }
    return mapping.get(quality, 95)


def _int_or_none(value: Any) -> Optional[int]:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _non_negative_int_or_none(value: Any) -> Optional[int]:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed >= 0 else None


def _build_runtime_device(host_ip: str, api_port: int, api_version: str = "v3"):
    normalized_version = str(api_version or "v3").strip().lower()
    return SimpleNamespace(
        id=f"runtime:{host_ip}:{api_port}",
        device_id=f"runtime:{host_ip}:{api_port}",
        device_name=f"{host_ip}:{api_port}",
        status=DeviceStatus.ONLINE,
        ip_address=str(host_ip or "").strip(),
        port=int(api_port),
        api_version="v3" if normalized_version != "v2" else "v2",
        v3_bridged_mode=False,
    )


def _runtime_cache_key(host_ip: str, api_port: int) -> int:
    return zlib.crc32(f"{host_ip}:{api_port}".encode("utf-8")) & 0x7FFFFFFF


def _get_runtime_device_from_request(request):
    host_ip = str(request.host_ip or "").strip()
    api_port = _int_or_none(request.api_port)
    if not host_ip or not api_port:
        raise HTTPException(status_code=400, detail="运行坑位缺少 host_ip/api_port")
    return _build_runtime_device(host_ip, api_port, request.api_version), host_ip, api_port


def _v3_control_port_candidates(api_port: int, bridged_mode: bool = False) -> list[int]:
    candidates: list[int] = []

    def _add(port: int) -> None:
        if port > 0 and port not in candidates:
            candidates.append(port)

    if bridged_mode:
        _add(10008)
        _add(10001)
        _add(api_port)
        return candidates

    _add(api_port)
    if api_port % 100 == 1:
        _add(api_port + 2)
        _add(api_port + 3)
        _add(api_port + 6)
        _add(api_port + 7)
    _add(10008)
    return candidates


def _build_autoclick_params(payload: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    action = str(payload.get("action") or "").strip().lower()
    pointer_id = int(payload.get("pointer_id") or payload.get("id") or 1)

    if action in {"touchdown", "touchmove", "touchup", "tap"}:
        x = _non_negative_int_or_none(payload.get("x"))
        y = _non_negative_int_or_none(payload.get("y"))
        if x is None or y is None:
            return None
        return {"action": action, "id": pointer_id, "x": x, "y": y}

    if action == "keypress":
        keycode_value = payload.get("keycode") if "keycode" in payload else payload.get("code")
        keycode = _non_negative_int_or_none(keycode_value)
        if keycode is None:
            return None
        return {"action": "keypress", "id": pointer_id, "code": keycode}

    return None


def _is_private_like_ip(value: Optional[str]) -> bool:
    text = str(value or "").strip()
    if not text:
        return True
    if text.startswith(_PRIVATE_IP_PREFIXES):
        return True
    if text.startswith("172."):
        parts = text.split(".")
        if len(parts) >= 2:
            try:
                second = int(parts[1])
            except ValueError:
                return False
            return 16 <= second <= 31
    return False


def _device_cache_key(device: Device) -> Optional[tuple[int, int]]:
    device_id = _int_or_none(getattr(device, "id", None))
    port = _int_or_none(getattr(device, "port", None))
    if not device_id or not port:
        return None
    return device_id, port


def _get_cached_device_host(device: Device) -> Optional[str]:
    cache_key = _device_cache_key(device)
    if cache_key is None:
        return None
    cached = _PREFERRED_DEVICE_HOST_CACHE.get(cache_key)
    if not cached:
        return None
    host, expires_at = cached
    if expires_at <= time.monotonic():
        _PREFERRED_DEVICE_HOST_CACHE.pop(cache_key, None)
        return None
    return host


def _cache_device_host(device: Device, host: str, *, ttl_seconds: float) -> str:
    cache_key = _device_cache_key(device)
    if cache_key is not None and host:
        _PREFERRED_DEVICE_HOST_CACHE[cache_key] = (host, time.monotonic() + ttl_seconds)
    return host


def _override_device_host(device: Device, host: str):
    current_host = str(getattr(device, "ip_address", "") or "").strip()
    if not host or host == current_host:
        return device
    return SimpleNamespace(
        id=getattr(device, "id", None),
        device_id=getattr(device, "device_id", None),
        device_name=getattr(device, "device_name", None),
        status=getattr(device, "status", None),
        ip_address=host,
        port=getattr(device, "port", None),
        api_version=getattr(device, "api_version", None),
        v3_bridged_mode=getattr(device, "v3_bridged_mode", False),
    )


def _is_tcp_endpoint_reachable(host: str, port: int, timeout: float = 0.35) -> bool:
    try:
        with socket.create_connection((host, int(port)), timeout=timeout):
            return True
    except OSError:
        return False


async def _resolve_preferred_device(device: Device):
    default_host = str(getattr(device, "ip_address", "") or "").strip()
    port = _int_or_none(getattr(device, "port", None))
    if not default_host or not port:
        return device

    cached_host = _get_cached_device_host(device)
    if cached_host:
        return _override_device_host(device, cached_host)

    probe_timeout = float(getattr(settings, "MYT_ENDPOINT_PROBE_TIMEOUT_SECONDS", 0.35) or 0.35)
    healthy_ttl = max(int(getattr(settings, "MYT_ENDPOINT_CACHE_TTL_SECONDS", 15) or 15), 1)
    fallback_ttl = max(min(healthy_ttl, 8), 3)

    candidate_hosts: list[str] = []
    seen_hosts: set[str] = set()

    def _add_candidate(host: Optional[str]) -> None:
        normalized = str(host or "").strip()
        if not normalized or normalized in seen_hosts:
            return
        seen_hosts.add(normalized)
        candidate_hosts.append(normalized)

    lan_host = get_configured_lan_host_ip()
    public_host = get_configured_public_host_ip()

    if _is_private_like_ip(default_host):
        _add_candidate(default_host)
    _add_candidate(lan_host)

    device_id = _int_or_none(getattr(device, "id", None))
    if device_id:
        async with AsyncSessionLocal() as session:
            result = await session.execute(
                select(CloudInstance.host_ip)
                .where(
                    or_(
                        CloudInstance.local_device_id == device_id,
                        CloudInstance.api_port == port,
                    )
                )
                .order_by(CloudInstance.updated_at.desc(), CloudInstance.id.desc())
            )
            for host in result.scalars().all():
                if _is_private_like_ip(host):
                    _add_candidate(host)

    if default_host and default_host != public_host:
        _add_candidate(default_host)
    _add_candidate(public_host)

    for host in candidate_hosts:
        if host == default_host:
            _cache_device_host(device, host, ttl_seconds=healthy_ttl)
            return device
        reachable = await run_in_threadpool(_is_tcp_endpoint_reachable, host, port, probe_timeout)
        if reachable:
            logger.debug(
                "投屏链路切换为优先地址: device_id={}, endpoint={}:{} -> {}:{}",
                getattr(device, "id", None),
                default_host,
                port,
                host,
                port,
            )
            _cache_device_host(device, host, ttl_seconds=healthy_ttl)
            return _override_device_host(device, host)

    _cache_device_host(device, default_host, ttl_seconds=fallback_ttl)
    return device


def _default_control_size(device: Device) -> Dict[str, int]:
    if device.api_version == "v3":
        width = _int_or_none(settings.MYT_V3_DOBOX_WIDTH) or 1080
        height = _int_or_none(settings.MYT_V3_DOBOX_HEIGHT) or 2340
        return {"width": width, "height": height}

    return {"width": 720, "height": 1280}


def _extract_image_size(image_bytes: bytes) -> Optional[Dict[str, int]]:
    if len(image_bytes) >= 24 and image_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        width = int.from_bytes(image_bytes[16:20], "big")
        height = int.from_bytes(image_bytes[20:24], "big")
        if width > 0 and height > 0:
            return {"width": width, "height": height}
    return None


def _build_screenshot_payload(device: Device, screenshot_bytes: bytes) -> Dict[str, Any]:
    image_size = _extract_image_size(screenshot_bytes) or _default_control_size(device)
    return {
        "image": base64.b64encode(screenshot_bytes).decode("utf-8"),
        "width": image_size["width"],
        "height": image_size["height"],
        "control_size": image_size,
        "captured_at": time.time(),
    }


def _build_redroid_screenshot_payload(screenshot_bytes: bytes) -> Dict[str, Any]:
    image_size = _extract_image_size(screenshot_bytes) or {"width": 1080, "height": 1920}
    return {
        "image": base64.b64encode(screenshot_bytes).decode("utf-8"),
        "mime_type": "image/png",
        "width": image_size["width"],
        "height": image_size["height"],
        "control_size": image_size,
        "captured_at": time.time(),
    }


async def _build_webrtc_session_data(device: Device, request: StartStreamingRequest) -> Dict[str, Any]:
    if device.api_version != "v3":
        raise HTTPException(status_code=400, detail="实时 WebRTC 投屏仅支持 V3 设备")

    resolved_device = await _resolve_preferred_device(device)

    def _resolve_config() -> Dict[str, Any]:
        client = DeviceManager.get_api_client(resolved_device)
        try:
            if hasattr(client, "get_webrtc_config"):
                return client.get_webrtc_config()
            stream_info = client.get_streaming_url()
            return (stream_info.get("data") or {}).get("webrtc") or {}
        finally:
            client.close()

    webrtc = await run_in_threadpool(_resolve_config)
    if not webrtc:
        raise HTTPException(status_code=500, detail="未能获取 WebRTC 端口配置")

    host = webrtc.get("host") or resolved_device.ip_address
    tcp_port = webrtc.get("tcp_port")
    udp_port = webrtc.get("udp_port")

    if not host or not tcp_port or not udp_port:
        raise HTTPException(status_code=500, detail="WebRTC 配置不完整")

    player_entry = _resolve_webplayer_entry()
    player_path = f"/webplayer/{player_entry.name}" if player_entry else None
    player_params = urlencode(
        {
            "shost": host,
            "sport": str(tcp_port),
            "q": _quality_to_param(request.quality),
            "v": "h264",
            "rtc_i": host,
            "rtc_j": host,
            "rtc_p": str(udp_port),
        }
    )
    player_url = f"{player_path}?{player_params}" if player_path else None

    return {
        "session_id": f"stream_{device.id}_{request.stream_type}",
        "device_id": device.id,
        "device_name": device.device_name,
        "stream_type": request.stream_type,
        "stream_url": f"http://{host}:{tcp_port}",
        "quality": request.quality,
        "status": "active",
        "api_version": device.api_version,
        "port": device.port,
        "control_size": _default_control_size(device),
        "webrtc": {
            **webrtc,
            "host": host,
            "tcp_port": tcp_port,
            "udp_port": udp_port,
            "player_ready": bool(player_entry),
            "player_path": player_path,
            "player_url": player_url,
        },
    }


async def _get_device_or_404(db: AsyncSession, device_id: int) -> Device:
    device = await DeviceManager.get_device(db, device_id)
    if not device:
        raise HTTPException(status_code=404, detail="设备不存在")
    return device


def _ensure_device_online(device: Device):
    if device.status != DeviceStatus.ONLINE:
        raise HTTPException(status_code=400, detail="设备不在线")
    if not device.ip_address or device.port in (None, 0):
        raise HTTPException(status_code=400, detail="当前设备未接入可控投屏端口")


def _build_shell_command(device: Device, command: str) -> str:
    normalized = command.strip()
    if device.api_version == "v3":
        if normalized.startswith("shell "):
            return normalized[6:]
        return normalized

    if normalized.startswith("shell "):
        return normalized
    return f"shell {normalized}"


async def _call_device_client(device: Device, method_name: str, *args, **kwargs):
    resolved_device = await _resolve_preferred_device(device)

    def _call():
        timeout = kwargs.pop("_client_timeout", 30)
        client = DeviceManager.get_api_client(resolved_device, timeout=timeout)
        try:
            method = getattr(client, method_name)
            return method(*args, **kwargs)
        finally:
            client.close()

    return await run_in_threadpool(_call)


def _build_session_data(device: Device, request: StartStreamingRequest, stream_url: Optional[str]) -> Dict[str, Any]:
    return {
        "session_id": f"stream_{device.id}_{request.stream_type}",
        "device_id": device.id,
        "device_name": device.device_name,
        "stream_type": request.stream_type,
        "stream_url": stream_url,
        "quality": request.quality,
        "status": "active",
        "api_version": device.api_version,
        "port": device.port,
        "control_size": _default_control_size(device),
    }


def _format_streaming_error(error: Exception, fallback: str) -> str:
    message = str(error)
    if "ConnectTimeout" in message or "ReadTimeout" in message or "timed out" in message:
        return fallback
    return message


def _is_timeout_error(error: Exception) -> bool:
    message = str(error)
    return "ConnectTimeout" in message or "ReadTimeout" in message or "timed out" in message


def _ensure_xhs_publish_supported(device: Device):
    _ensure_device_online(device)
    if str(device.api_version or "").lower() != "v3":
        raise HTTPException(status_code=400, detail="当前仅支持 V3 云机执行小红书自动发布")
    if not device.port:
        raise HTTPException(status_code=400, detail="当前云机缺少 API 端口，无法执行自动发布")
    if int(device.port) % 100 != 1:
        raise HTTPException(status_code=400, detail=f"当前端口 {device.port} 不是标准 V3 安卓 API 端口，暂不支持自动发布")


@router.post("/{device_id}/start")
async def start_streaming(
    device_id: int,
    request: StartStreamingRequest,
    db: AsyncSession = Depends(get_db),
):
    """启动设备投屏。"""
    try:
        device = await _get_device_or_404(db, device_id)
        _ensure_device_online(device)

        existing_session = await cache_service.get_streaming_session(device_id)
        if (
            existing_session
            and not request.force_refresh
            and existing_session.get("status") == "active"
            and existing_session.get("stream_type") == request.stream_type
            and existing_session.get("quality") == request.quality
        ):
            return {
                "success": True,
                "message": "投屏会话已存在",
                "data": existing_session,
            }

        stream_url = None
        if request.stream_type == "webrtc":
            session_data = await _build_webrtc_session_data(device, request)
        elif request.stream_type != "screenshot":
            stream_info = await _call_device_client(device, "get_streaming_url")
            stream_url = _extract_stream_url(stream_info)
            if not stream_url:
                raise HTTPException(status_code=500, detail="获取视频流失败")
            session_data = _build_session_data(device, request, stream_url)
        else:
            session_data = _build_session_data(device, request, stream_url)

        await cache_service.cache_streaming_session(device_id, session_data)

        return {
            "success": True,
            "message": "投屏已启动",
            "data": session_data,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"启动投屏失败: device_id={device_id}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{device_id}/stop")
async def stop_streaming(
    device_id: int,
    db: AsyncSession = Depends(get_db),
):
    """停止设备投屏。"""
    try:
        await _get_device_or_404(db, device_id)
        await cache_service.delete_streaming_session(device_id)
        await cache_service.delete_streaming_preview(device_id)
        return {
            "success": True,
            "message": "投屏已停止",
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"停止投屏失败: device_id={device_id}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/runtime/screenshot")
async def get_runtime_screenshot(request: RuntimeScreenshotRequest):
    """按运行坑位 host_ip + api_port 获取截图，缺代理或本地设备离线时仍可显示画面。"""
    device, host_ip, api_port = _get_runtime_device_from_request(request)
    quality = _normalize_quality(request.quality)
    snapshot_quality = _quality_to_snapshot_value(quality)
    cache_key = _runtime_cache_key(host_ip, api_port)
    cached_preview = await cache_service.get_streaming_preview(cache_key)

    try:
        try:
            screenshot_bytes = await _call_device_client(
                device,
                "get_screenshot",
                snapshot_quality,
                _client_timeout=5,
            )
        except Exception as screenshot_error:
            if _is_timeout_error(screenshot_error):
                if cached_preview:
                    return {
                        "success": True,
                        "message": "返回最近缓存截图",
                        "data": {
                            **cached_preview,
                            "stale": True,
                            "runtime": {"host_ip": host_ip, "api_port": api_port},
                        },
                    }
                raise screenshot_error

            temp_path = "/sdcard/moyunteng_streaming_screenshot.png"
            await _call_device_client(
                device,
                "execute_adb_command",
                _build_shell_command(device, f"screencap -p {temp_path}"),
                _client_timeout=4,
            )
            screenshot_bytes = await _call_device_client(
                device,
                "download_file",
                temp_path,
                _client_timeout=4,
            )

        payload = _build_screenshot_payload(device, screenshot_bytes)
        await cache_service.cache_streaming_preview(cache_key, payload)
        return {
            "success": True,
            "data": {
                **payload,
                "stale": False,
                "runtime": {"host_ip": host_ip, "api_port": api_port},
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        if cached_preview:
            logger.warning(f"运行坑位截图失败，回退缓存帧: host_ip={host_ip}, api_port={api_port}, error={e}")
            return {
                "success": True,
                "message": "截图异常，已回退到最近缓存画面",
                "data": {
                    **cached_preview,
                    "stale": True,
                    "runtime": {"host_ip": host_ip, "api_port": api_port},
                },
            }
        logger.error(f"运行坑位截图失败: host_ip={host_ip}, api_port={api_port}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/runtime/session/start")
async def start_runtime_streaming(request: RuntimeStartStreamingRequest):
    """按运行坑位直接启动 WebRTC，会绕过本地 Device 在线状态。"""
    device, host_ip, api_port = _get_runtime_device_from_request(request)
    stream_type = str(request.stream_type or "webrtc").strip().lower()
    if stream_type != "webrtc":
        raise HTTPException(status_code=400, detail="运行坑位实时投屏仅支持 WebRTC")
    try:
        session_data = await _build_webrtc_session_data(
            device,
            StartStreamingRequest(
                stream_type="webrtc",
                quality=request.quality,
                force_refresh=True,
            ),
        )
        session_data["session_id"] = f"runtime_{host_ip}_{api_port}_webrtc"
        session_data["runtime"] = {"host_ip": host_ip, "api_port": api_port}
        await cache_service.cache_streaming_session(_runtime_cache_key(host_ip, api_port), session_data)
        return {
            "success": True,
            "message": "运行坑位实时投屏已启动",
            "data": session_data,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"运行坑位实时投屏启动失败: host_ip={host_ip}, api_port={api_port}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/redroid/devices")
async def list_redroid_direct_devices():
    """列出可直接接入投屏墙的自建 redroid 容器。"""
    service = RedroidDirectControlService()
    try:
        devices = await run_in_threadpool(service.list_devices)
        return {
            "success": True,
            "data": {"items": devices},
        }
    except RedroidDirectError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    except Exception as exc:
        logger.error(f"redroid 设备列表失败: error={exc}")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/redroid/screenshot")
async def get_redroid_direct_screenshot(request: RedroidDirectScreenshotRequest):
    """通过服务器 docker exec 获取 redroid 截图，不依赖 ADB 授权。"""
    service = RedroidDirectControlService()
    cache_key = zlib.crc32(f"redroid:{request.container_name}".encode("utf-8")) & 0x7FFFFFFF
    cached_preview = await cache_service.get_streaming_preview(cache_key)
    try:
        screenshot_bytes = await run_in_threadpool(service.screenshot, request.container_name)
        payload = _build_redroid_screenshot_payload(screenshot_bytes)
        await cache_service.cache_streaming_preview(cache_key, payload)
        return {
            "success": True,
            "data": {
                **payload,
                "stale": False,
                "redroid": {"container_name": request.container_name},
            },
        }
    except Exception as exc:
        if cached_preview:
            logger.warning(f"redroid 截图失败，回退缓存帧: container={request.container_name}, error={exc}")
            return {
                "success": True,
                "message": "截图异常，已回退到最近缓存画面",
                "data": {
                    **cached_preview,
                    "stale": True,
                    "redroid": {"container_name": request.container_name},
                },
            }
        logger.error(f"redroid 截图失败: container={request.container_name}, error={exc}")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/redroid/control/tap")
async def control_redroid_direct_tap(request: RedroidDirectTapRequest):
    service = RedroidDirectControlService()
    try:
        await run_in_threadpool(service.tap, request.container_name, request.x, request.y)
        return {"success": True, "message": "点击成功"}
    except Exception as exc:
        logger.error(f"redroid 点击失败: container={request.container_name}, error={exc}")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/redroid/control/swipe")
async def control_redroid_direct_swipe(request: RedroidDirectSwipeRequest):
    service = RedroidDirectControlService()
    try:
        await run_in_threadpool(
            service.swipe,
            request.container_name,
            request.x1,
            request.y1,
            request.x2,
            request.y2,
            request.duration,
        )
        return {"success": True, "message": "滑动成功"}
    except Exception as exc:
        logger.error(f"redroid 滑动失败: container={request.container_name}, error={exc}")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/redroid/control/input")
async def control_redroid_direct_input(request: RedroidDirectInputRequest):
    service = RedroidDirectControlService()
    try:
        await run_in_threadpool(service.input_text, request.container_name, request.text)
        return {"success": True, "message": "输入成功"}
    except Exception as exc:
        logger.error(f"redroid 输入失败: container={request.container_name}, error={exc}")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/redroid/control/keyevent")
async def control_redroid_direct_keyevent(request: RedroidDirectKeyEventRequest):
    service = RedroidDirectControlService()
    try:
        await run_in_threadpool(service.keyevent, request.container_name, request.keycode)
        return {"success": True, "message": "按键成功"}
    except Exception as exc:
        logger.error(f"redroid 按键失败: container={request.container_name}, error={exc}")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/runtime/control/tap")
async def control_runtime_tap(request: RuntimeTapRequest):
    """运行坑位远程点击，不依赖代理状态和本地 Device 在线状态。"""
    device, host_ip, api_port = _get_runtime_device_from_request(request)
    try:
        if device.api_version == "v3":
            await _call_device_client(
                device,
                "control_tap",
                request.x,
                request.y,
                _client_timeout=V3_RUNTIME_CONTROL_TIMEOUT_SECONDS,
            )
        else:
            await _call_device_client(
                device,
                "execute_adb_command",
                _build_shell_command(device, f"input tap {request.x} {request.y}"),
                _client_timeout=8,
            )
        return {"success": True, "message": "点击成功"}
    except Exception as e:
        logger.error(f"运行坑位远程点击失败: host_ip={host_ip}, api_port={api_port}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/runtime/control/swipe")
async def control_runtime_swipe(request: RuntimeSwipeRequest):
    """运行坑位远程滑动，不依赖代理状态和本地 Device 在线状态。"""
    device, host_ip, api_port = _get_runtime_device_from_request(request)
    try:
        if device.api_version == "v3":
            await _call_device_client(
                device,
                "control_swipe",
                request.x1,
                request.y1,
                request.x2,
                request.y2,
                request.duration,
                _client_timeout=V3_RUNTIME_CONTROL_TIMEOUT_SECONDS,
            )
        else:
            await _call_device_client(
                device,
                "execute_adb_command",
                _build_shell_command(
                    device,
                    f"input swipe {request.x1} {request.y1} {request.x2} {request.y2} {request.duration}",
                ),
                _client_timeout=8,
            )
        return {"success": True, "message": "滑动成功"}
    except Exception as e:
        logger.error(f"运行坑位远程滑动失败: host_ip={host_ip}, api_port={api_port}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/runtime/control/input")
async def control_runtime_input(request: RuntimeInputRequest):
    """运行坑位远程输入文本。"""
    device, host_ip, api_port = _get_runtime_device_from_request(request)
    try:
        escaped_text = request.text.replace(" ", "%s").replace("&", "\\&")
        await _call_device_client(
            device,
            "execute_adb_command",
            _build_shell_command(device, f"input text {escaped_text}"),
            _client_timeout=8,
        )
        return {"success": True, "message": "输入成功"}
    except Exception as e:
        logger.error(f"运行坑位远程输入失败: host_ip={host_ip}, api_port={api_port}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/runtime/control/keyevent")
async def control_runtime_keyevent(request: RuntimeKeyEventRequest):
    """运行坑位远程按键。"""
    device, host_ip, api_port = _get_runtime_device_from_request(request)
    try:
        if device.api_version == "v3":
            await _call_device_client(
                device,
                "control_keypress",
                request.keycode,
                _client_timeout=V3_RUNTIME_CONTROL_TIMEOUT_SECONDS,
            )
        else:
            await _call_device_client(
                device,
                "execute_adb_command",
                _build_shell_command(device, f"input keyevent {request.keycode}"),
                _client_timeout=8,
            )
        return {"success": True, "message": "按键成功"}
    except Exception as e:
        logger.error(f"运行坑位远程按键失败: host_ip={host_ip}, api_port={api_port}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/runtime/control/touch")
async def control_runtime_touch(request: RuntimeTouchActionRequest):
    """运行坑位低延迟触摸控制。"""
    device, host_ip, api_port = _get_runtime_device_from_request(request)
    try:
        action = (request.action or "").strip().lower()
        if action not in {"touchdown", "touchmove", "touchup"}:
            raise HTTPException(status_code=400, detail="不支持的触摸动作")
        if device.api_version != "v3":
            raise HTTPException(status_code=400, detail="当前设备不支持低延迟触摸")
        await _call_device_client(
            device,
            "control_touch",
            action,
            request.x,
            request.y,
            request.pointer_id,
            _client_timeout=V3_RUNTIME_CONTROL_TIMEOUT_SECONDS,
        )
        return {"success": True, "message": "触摸成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"运行坑位低延迟触摸失败: host_ip={host_ip}, api_port={api_port}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.websocket("/runtime/control/ws")
async def runtime_control_ws(websocket: WebSocket):
    """常驻低延迟控制通道，避免每次触摸都重新建立 HTTP 请求。"""
    if not await websocket_has_console_token(websocket):
        return

    await websocket.accept()

    client: Optional[httpx.AsyncClient] = None
    sender_task: Optional[asyncio.Task] = None
    queue: deque[Dict[str, Any]] = deque()
    queue_event = asyncio.Event()
    stop_event = asyncio.Event()
    control_url = ""

    async def send_error(message: str) -> None:
        try:
            await websocket.send_json({"type": "error", "message": message})
        except Exception:
            pass

    async def send_control(params: Dict[str, Any]) -> None:
        if not client or not control_url:
            return
        response = await client.get(control_url, params=params)
        response.raise_for_status()
        try:
            result = response.json()
        except Exception:
            return
        code = result.get("code")
        if code not in {None, 0, 200}:
            raise RuntimeError(result.get("error") or result.get("reason") or result.get("msg") or "控制失败")

    def enqueue(params: Dict[str, Any]) -> None:
        action = str(params.get("action") or "")
        if action == "touchmove":
            for index in range(len(queue) - 1, -1, -1):
                if queue[index].get("action") == "touchmove":
                    queue[index] = params
                    break
            else:
                queue.append(params)
        else:
            queue.append(params)
        queue_event.set()

    async def sender() -> None:
        while not stop_event.is_set():
            await queue_event.wait()
            while queue:
                params = queue.popleft()
                if not queue:
                    queue_event.clear()
                try:
                    await send_control(params)
                except Exception as exc:
                    logger.warning(
                        "实时控制 WebSocket 发送失败: url={}, action={}, error={}",
                        control_url,
                        params.get("action"),
                        exc,
                    )
                    await send_error(str(exc))

    try:
        init_payload = await websocket.receive_json()
        host_ip = str(init_payload.get("host_ip") or "").strip()
        api_port = _int_or_none(init_payload.get("api_port"))
        api_version = str(init_payload.get("api_version") or "v3").strip().lower()
        if not host_ip or not api_port:
            await websocket.close(code=1008, reason="missing runtime target")
            return
        if api_version != "v3":
            await websocket.close(code=1008, reason="low latency control requires v3")
            return

        bridged_mode = bool(init_payload.get("bridged_mode"))
        timeout = httpx.Timeout(
            connect=0.3,
            read=V3_RUNTIME_WS_CONTROL_TIMEOUT_SECONDS,
            write=V3_RUNTIME_WS_CONTROL_TIMEOUT_SECONDS,
            pool=0.3,
        )
        client = httpx.AsyncClient(trust_env=False, timeout=timeout)
        control_cache_key = (host_ip, int(api_port), bridged_mode)

        async def probe_control_port(candidate_port: int) -> tuple[int, Optional[Exception]]:
            candidate_url = f"http://{host_ip}:{candidate_port}/autoclick"
            try:
                response = await client.get(candidate_url, params={"action": "keypress", "id": 1, "code": 0})
                response.raise_for_status()
            except Exception as exc:
                return candidate_port, exc
            return candidate_port, None

        last_error: Optional[Exception] = None
        cached_port = _RUNTIME_CONTROL_PORT_CACHE.get(control_cache_key)
        candidate_ports = _v3_control_port_candidates(api_port, bridged_mode)
        if cached_port in candidate_ports:
            candidate_ports = [cached_port] + [port for port in candidate_ports if port != cached_port]

        probe_results = await asyncio.gather(
            *(probe_control_port(port) for port in candidate_ports),
            return_exceptions=True,
        )
        for result in probe_results:
            if isinstance(result, Exception):
                last_error = result
                continue
            port, error = result
            if error is None:
                _RUNTIME_CONTROL_PORT_CACHE[control_cache_key] = port
                control_url = f"http://{host_ip}:{port}/autoclick"
                break
            last_error = error

        if not control_url:
            detail = str(last_error) if last_error else "未找到控制端口"
            await websocket.send_json({"type": "error", "message": detail})
            await websocket.close(code=1011, reason="control port unavailable")
            return

        sender_task = asyncio.create_task(sender())
        await websocket.send_json({"type": "ready", "control_url": control_url})

        while True:
            payload = await websocket.receive_json()
            if payload.get("type") == "ping":
                await websocket.send_json({"type": "pong"})
                continue
            params = _build_autoclick_params(payload)
            if params is None:
                await send_error("控制参数不完整")
                continue
            enqueue(params)
    except WebSocketDisconnect:
        pass
    except Exception as exc:
        logger.warning("实时控制 WebSocket 异常: error={}", exc)
        await send_error(str(exc))
    finally:
        stop_event.set()
        queue_event.set()
        if sender_task:
            sender_task.cancel()
            try:
                await sender_task
            except asyncio.CancelledError:
                pass
        if client:
            await client.aclose()


@router.post("/{device_id}/xhs/note/publish")
async def publish_xhs_note(
    device_id: int,
    request: XHSNoteActionRequest,
    db: AsyncSession = Depends(get_db),
):
    """执行小红书预设图文发布，并自动取回笔记链接。"""
    try:
        device = await _get_device_or_404(db, device_id)
        _ensure_xhs_publish_supported(device)
        result = await XHSNotePublishService.run(
            device,
            mode="publish",
            title=request.title,
            body=request.body,
            topics=request.topics,
            image_paths=request.image_paths,
            cover_image=request.cover_image,
            remote_album_dir=request.remote_album_dir,
            album_name=request.album_name,
            timeout_seconds=request.timeout_seconds,
        )
        return {
            "success": True,
            "message": "笔记发布成功",
            "data": result,
        }
    except HTTPException:
        raise
    except TimeoutError as exc:
        logger.error(f"发布小红书笔记超时: device_id={device_id}, error={exc}")
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error(f"发布小红书笔记失败: device_id={device_id}, error={exc}")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/{device_id}/xhs/note/link")
async def fetch_xhs_note_link(
    device_id: int,
    request: XHSNoteActionRequest,
    db: AsyncSession = Depends(get_db),
):
    """从当前小红书已发布笔记页复制链接并返回。"""
    try:
        device = await _get_device_or_404(db, device_id)
        _ensure_xhs_publish_supported(device)
        result = await XHSNotePublishService.run(
            device,
            mode="get-link",
            timeout_seconds=request.timeout_seconds,
        )
        return {
            "success": True,
            "message": "笔记链接已获取",
            "data": result,
        }
    except HTTPException:
        raise
    except TimeoutError as exc:
        logger.error(f"获取小红书笔记链接超时: device_id={device_id}, error={exc}")
        raise HTTPException(status_code=504, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.error(f"获取小红书笔记链接失败: device_id={device_id}, error={exc}")
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/{device_id}/status")
async def get_streaming_status(
    device_id: int,
    db: AsyncSession = Depends(get_db),
):
    """获取投屏状态。"""
    try:
        await _get_device_or_404(db, device_id)
        session = await cache_service.get_streaming_session(device_id)
        return {
            "success": True,
            "data": session,
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"获取投屏状态失败: device_id={device_id}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/batch/start")
async def batch_start_streaming(
    request: BatchStartStreamingRequest,
    db: AsyncSession = Depends(get_db),
):
    """批量启动投屏。"""
    try:
        results = []
        for device_id in request.device_ids:
            try:
                result = await start_streaming(
                    device_id,
                    StartStreamingRequest(
                        stream_type=request.stream_type,
                        quality=request.quality,
                    ),
                    db,
                )
                results.append(
                    {
                        "device_id": device_id,
                        "success": True,
                        "data": result["data"],
                    }
                )
            except HTTPException as exc:
                results.append(
                    {
                        "device_id": device_id,
                        "success": False,
                        "error": exc.detail,
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "device_id": device_id,
                        "success": False,
                        "error": str(exc),
                    }
                )

        success_count = sum(1 for item in results if item["success"])
        return {
            "success": True,
            "message": f"批量启动完成: 成功 {success_count}/{len(request.device_ids)}",
            "data": results,
        }
    except Exception as e:
        logger.error(f"批量启动投屏失败: error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{device_id}/control/tap")
async def control_tap(
    device_id: int,
    request: TapRequest,
    db: AsyncSession = Depends(get_db),
):
    """远程点击。"""
    try:
        device = await _get_device_or_404(db, device_id)
        _ensure_device_online(device)
        if device.api_version == "v3":
            await _call_device_client(
                device,
                "control_tap",
                request.x,
                request.y,
                _client_timeout=5,
            )
        else:
            await _call_device_client(
                device,
                "execute_adb_command",
                _build_shell_command(device, f"input tap {request.x} {request.y}"),
                _client_timeout=8,
            )
        return {"success": True, "message": "点击成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"远程点击失败: device_id={device_id}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{device_id}/control/swipe")
async def control_swipe(
    device_id: int,
    request: SwipeRequest,
    db: AsyncSession = Depends(get_db),
):
    """远程滑动。"""
    try:
        device = await _get_device_or_404(db, device_id)
        _ensure_device_online(device)
        if device.api_version == "v3":
            await _call_device_client(
                device,
                "control_swipe",
                request.x1,
                request.y1,
                request.x2,
                request.y2,
                request.duration,
                _client_timeout=5,
            )
        else:
            await _call_device_client(
                device,
                "execute_adb_command",
                _build_shell_command(
                    device,
                    f"input swipe {request.x1} {request.y1} {request.x2} {request.y2} {request.duration}",
                ),
                _client_timeout=8,
            )
        return {"success": True, "message": "滑动成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"远程滑动失败: device_id={device_id}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{device_id}/control/input")
async def control_input(
    device_id: int,
    request: InputRequest,
    db: AsyncSession = Depends(get_db),
):
    """远程输入文本。"""
    try:
        device = await _get_device_or_404(db, device_id)
        _ensure_device_online(device)
        escaped_text = request.text.replace(" ", "%s").replace("&", "\\&")
        await _call_device_client(
            device,
            "execute_adb_command",
            _build_shell_command(device, f"input text {escaped_text}"),
            _client_timeout=8,
        )
        return {"success": True, "message": "输入成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"远程输入失败: device_id={device_id}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{device_id}/control/keyevent")
async def control_keyevent(
    device_id: int,
    request: KeyEventRequest,
    db: AsyncSession = Depends(get_db),
):
    """远程按键。"""
    try:
        device = await _get_device_or_404(db, device_id)
        _ensure_device_online(device)
        if device.api_version == "v3":
            await _call_device_client(
                device,
                "control_keypress",
                request.keycode,
                _client_timeout=5,
            )
        else:
            await _call_device_client(
                device,
                "execute_adb_command",
                _build_shell_command(device, f"input keyevent {request.keycode}"),
                _client_timeout=8,
            )
        return {"success": True, "message": "按键成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"远程按键失败: device_id={device_id}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/{device_id}/control/touch")
async def control_touch(
    device_id: int,
    request: TouchActionRequest,
    db: AsyncSession = Depends(get_db),
):
    """低延迟触摸控制。V3 走 autoclick，V2 不支持连续触摸事件。"""
    try:
        action = (request.action or "").strip().lower()
        if action not in {"touchdown", "touchmove", "touchup"}:
            raise HTTPException(status_code=400, detail="不支持的触摸动作")

        device = await _get_device_or_404(db, device_id)
        _ensure_device_online(device)

        if device.api_version != "v3":
            raise HTTPException(status_code=400, detail="当前设备不支持低延迟触摸")

        await _call_device_client(
            device,
            "control_touch",
            action,
            request.x,
            request.y,
            request.pointer_id,
            _client_timeout=5,
        )
        return {"success": True, "message": "触摸成功"}
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"低延迟触摸失败: device_id={device_id}, error={e}")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/{device_id}/screenshot")
async def get_screenshot(
    device_id: int,
    quality: str = Query("high", pattern="^(high|medium|low|standard|best|smooth)$"),
    db: AsyncSession = Depends(get_db),
):
    """获取设备截图并返回 base64。"""
    try:
        device = await _get_device_or_404(db, device_id)
        _ensure_device_online(device)
        quality = _normalize_quality(quality)
        snapshot_quality = _quality_to_snapshot_value(quality)
        cached_preview = await cache_service.get_streaming_preview(device_id)

        try:
            screenshot_bytes = await _call_device_client(
                device,
                "get_screenshot",
                snapshot_quality,
                _client_timeout=5,
            )
        except Exception as screenshot_error:
            if _is_timeout_error(screenshot_error):
                if cached_preview:
                    return {
                        "success": True,
                        "message": "返回最近缓存截图",
                        "data": {
                            **cached_preview,
                            "stale": True,
                        },
                    }
                raise screenshot_error

            temp_path = "/sdcard/moyunteng_streaming_screenshot.png"
            await _call_device_client(
                device,
                "execute_adb_command",
                _build_shell_command(device, f"screencap -p {temp_path}"),
                _client_timeout=4,
            )
            screenshot_bytes = await _call_device_client(
                device,
                "download_file",
                temp_path,
                _client_timeout=4,
            )

        payload = _build_screenshot_payload(device, screenshot_bytes)
        await cache_service.cache_streaming_preview(device_id, payload)
        return {
            "success": True,
            "data": {
                **payload,
                "stale": False,
            },
        }
    except HTTPException:
        raise
    except Exception as e:
        cached_preview = await cache_service.get_streaming_preview(device_id)
        if cached_preview:
            logger.warning(f"截图失败，回退缓存帧: device_id={device_id}, error={e}")
            return {
                "success": True,
                "message": "截图异常，已回退到最近缓存画面",
                "data": {
                    **cached_preview,
                    "stale": True,
                },
            }
        logger.error(f"获取截图失败: device_id={device_id}, error={e}")
        raise HTTPException(
            status_code=500,
            detail=_format_streaming_error(e, "截图获取超时，请优先使用 WebRTC 实时投屏"),
        )
