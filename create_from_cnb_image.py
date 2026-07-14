#!/usr/bin/env python3
"""
使用官方 V3 主机接口从 CNB 镜像创建云机。

和本地镜像创建一样，统一走 `POST /android`，区别只在 `imageUrl`
可以直接使用仓库地址。
"""

import asyncio
import json
import os
import sys
from typing import Any

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))

from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402
from create_from_image import (  # noqa: E402
    DEFAULT_DOBOX_DPI,
    DEFAULT_DOBOX_FPS,
    DEFAULT_DOBOX_HEIGHT,
    DEFAULT_DOBOX_WIDTH,
    create_cloud_machine,
)


DEFAULT_HOST_API_URL = os.environ.get("MYT_HOST_API_URL", "http://192.168.2.125:8000")


def pretty_json(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


async def validate_model_selection(host_api_url: str) -> str:
    api = MoyuntengHostAPI(base_url=host_api_url)
    try:
        recommended = await api.get_recommended_local_model(brand="samsung")
        return recommended.get("name") if recommended else "未找到三星本地机型"
    finally:
        await api.close()


async def main() -> None:
    print("=== 使用 CNB 镜像创建魔云腾 V3 云机 ===\n")

    host_api_url = DEFAULT_HOST_API_URL
    image_addr = "docker.cnb.cool/myt.vbb/xiaohongshu:v1.0"
    name = "test-cnb-image"
    index = 1

    recommended_model = await validate_model_selection(host_api_url)

    print("配置信息:")
    print(f"  主机 API: {host_api_url}")
    print(f"  镜像: {image_addr}")
    print(f"  名称: {name}")
    print(f"  目标坑位: {index}")
    print(f"  推荐三星机型: {recommended_model}")
    print(f"  固定分辨率: {DEFAULT_DOBOX_WIDTH}x{DEFAULT_DOBOX_HEIGHT} / {DEFAULT_DOBOX_DPI}dpi / {DEFAULT_DOBOX_FPS}fps")
    print()

    result = await create_cloud_machine(
        host_api_url=host_api_url,
        index=index,
        name=name,
        image_addr=image_addr,
    )
    print(pretty_json(result))


if __name__ == "__main__":
    asyncio.run(main())
