#!/usr/bin/env python3
"""
使用官方 V3 主机接口从本地镜像创建云机。

规则：
- 统一走 `http://主机IP:8000/android`
- 创建前先判断目标坑位是否存在 running 云机
- 机型优先使用当前主机里较新的三星本地机型
"""

import asyncio
import json
import os
import sys
from typing import Any, Dict, Optional

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))

from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402


DEFAULT_HOST_API_URL = os.environ.get("MYT_HOST_API_URL", "http://192.168.2.125:8000")
DEFAULT_DNS = os.environ.get("MYT_HOST_DEFAULT_DNS", "223.5.5.5")
DEFAULT_DOBOX_FPS = os.environ.get("MYT_V3_DOBOX_FPS", "24")
DEFAULT_DOBOX_WIDTH = os.environ.get("MYT_V3_DOBOX_WIDTH", "1080")
DEFAULT_DOBOX_HEIGHT = os.environ.get("MYT_V3_DOBOX_HEIGHT", "2340")
DEFAULT_DOBOX_DPI = os.environ.get("MYT_V3_DOBOX_DPI", "480")


def pretty_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def extract_host_port(item: Dict[str, Any], container_port: str) -> Optional[int]:
    port_bindings = item.get("portBindings") or {}
    bindings = port_bindings.get(container_port) or []
    if not bindings:
        return None
    try:
        return int(bindings[0].get("HostPort"))
    except (TypeError, ValueError, AttributeError):
        return None


def summarize_cloud(item: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    if not item:
        return None

    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "status": item.get("status"),
        "indexNum": item.get("indexNum"),
        "image": item.get("image"),
        "modelPath": item.get("modelPath"),
        "runtimeIp": item.get("ip"),
        "apiPort": extract_host_port(item, "9082/tcp"),
        "rpaPort": extract_host_port(item, "9083/tcp"),
        "adbPort": extract_host_port(item, "5555/tcp"),
        "streamPort": extract_host_port(item, "10000/tcp"),
    }


async def create_cloud_machine(
    host_api_url: str,
    index: int,
    name: str,
    image_addr: str,
    dns: str = DEFAULT_DNS,
    sandbox_size: str = "16GB",
    adb_port: int = 5555,
    dobox_fps: str = DEFAULT_DOBOX_FPS,
    dobox_width: Optional[str] = None,
    dobox_height: Optional[str] = None,
    dobox_dpi: Optional[str] = None,
    start: bool = True,
    local_model: Optional[str] = None,
    auto_samsung: bool = True,
    country_code: Optional[str] = None,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    random_file: bool = True,
    enforce: bool = True,
) -> Dict[str, Any]:
    """基于官方 `POST /android` 创建云机。"""
    api = MoyuntengHostAPI(base_url=host_api_url)
    try:
        if index > 0:
            reusable = await api.ensure_index_reusable(index)
            if not reusable["reusable"]:
                running_names = [item.get("name") for item in reusable["running_items"]]
                raise RuntimeError(f"坑位 {index} 当前有在线云机: {', '.join(running_names)}")

        selected_model = local_model
        if not selected_model and auto_samsung:
            recommended = await api.get_recommended_local_model(brand="samsung")
            if recommended:
                selected_model = recommended.get("name")

        payload: Dict[str, Any] = {
            "name": name,
            "imageUrl": image_addr,
            "dns": dns,
            "indexNum": index,
            "sandboxSize": sandbox_size,
            "start": start,
            "adbPort": adb_port,
            "doboxFps": dobox_fps,
            "randomFile": random_file,
            "enforce": enforce,
        }
        payload["doboxWidth"] = dobox_width or DEFAULT_DOBOX_WIDTH
        payload["doboxHeight"] = dobox_height or DEFAULT_DOBOX_HEIGHT
        payload["doboxDpi"] = dobox_dpi or DEFAULT_DOBOX_DPI
        if selected_model:
            payload["LocalModel"] = selected_model
        if country_code:
            payload["countryCode"] = country_code
        if latitude is not None:
            payload["latitude"] = latitude
        if longitude is not None:
            payload["longitude"] = longitude

        result = await api.create_android_cloud(payload)
        if not api.is_success(result):
            raise RuntimeError(result.get("message") or result.get("error") or "创建失败")

        latest = await api.wait_for_cloud(
            name=name,
            desired_status="running" if start else None,
            timeout=120,
        )

        return {
            "request_payload": payload,
            "selected_model": selected_model,
            "create_result": result,
            "cloud": summarize_cloud(latest),
        }
    finally:
        await api.close()


async def list_containers(host_api_url: str, index: Optional[int] = None) -> Dict[str, Any]:
    """列出当前主机上的 V3 云机。"""
    api = MoyuntengHostAPI(base_url=host_api_url)
    try:
        payload = await api.list_android_clouds(index_num=index)
        items = api.extract_items(payload)
        return {"count": len(items), "items": [summarize_cloud(item) for item in items]}
    finally:
        await api.close()


async def main() -> None:
    print("=== 魔云腾 V3 云机创建工具 ===\n")

    host_api_url = DEFAULT_HOST_API_URL
    index = 9
    name = "xiaohongshu-test-002"
    image_addr = "25f09985202cf3031e2e776e1bf7a60a_1_1-8_backup"

    print("配置信息:")
    print(f"  主机 API: {host_api_url}")
    print(f"  容器名称: {name}")
    print(f"  镜像: {image_addr}")
    print(f"  目标坑位: {index}")
    print("  机型策略: 自动选择当前主机较新的三星本地机型")
    print(f"  固定分辨率: {DEFAULT_DOBOX_WIDTH}x{DEFAULT_DOBOX_HEIGHT} / {DEFAULT_DOBOX_DPI}dpi / {DEFAULT_DOBOX_FPS}fps")
    print()

    print("当前云机列表:")
    print("-" * 50)
    listed = await list_containers(host_api_url)
    print(pretty_json(listed))
    print()

    print("开始创建:")
    print("-" * 50)
    result = await create_cloud_machine(
        host_api_url=host_api_url,
        index=index,
        name=name,
        image_addr=image_addr,
    )
    print(pretty_json(result))

    cloud = result.get("cloud") or {}
    if cloud:
        print("\n连接信息:")
        if cloud.get("adbPort"):
            print(f"  adb connect 192.168.2.125:{cloud['adbPort']}")
        if cloud.get("apiPort"):
            print(f"  Android API: http://192.168.2.125:{cloud['apiPort']}")


if __name__ == "__main__":
    asyncio.run(main())
