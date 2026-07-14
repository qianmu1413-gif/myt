#!/usr/bin/env python3
"""
创建魔云腾 V3 云机。

这个脚本是根目录快捷入口，内部统一复用 `moyunteng_v3_cloud_manager.py`
的创建逻辑，避免继续走旧版 `:83` 超级 SDK。
"""

import asyncio
import json
import os

from moyunteng_v3_cloud_manager import (
    DEFAULT_DOBOX_DPI,
    DEFAULT_DOBOX_FPS,
    DEFAULT_DOBOX_HEIGHT,
    DEFAULT_DOBOX_WIDTH,
    create_cloud,
)


DEFAULT_HOST_API_URL = os.environ.get("MYT_HOST_API_URL", "http://192.168.2.125:8000")
DEFAULT_IMAGE_NAME = os.environ.get(
    "MYT_DEFAULT_IMAGE_NAME",
    "25f09985202cf3031e2e776e1bf7a60a_1_1-8_backup",
)


def pretty_json(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


async def create_cloud_machine_from_image(
    host_api_url: str,
    image_name: str,
    container_name: str,
    index_num: int = 0,
    local_model: str | None = None,
    auto_samsung: bool = True,
    sandbox_size: str = "16GB",
    adb_port: int = 5555,
    fps: str = DEFAULT_DOBOX_FPS,
    width: str | None = DEFAULT_DOBOX_WIDTH,
    height: str | None = DEFAULT_DOBOX_HEIGHT,
    dpi: str | None = DEFAULT_DOBOX_DPI,
    start: bool = True,
):
    return await create_cloud(
        host_api_url=host_api_url,
        name=container_name,
        image_url=image_name,
        index_num=index_num,
        local_model=local_model,
        auto_samsung=auto_samsung,
        sandbox_size=sandbox_size,
        adb_port=adb_port,
        dobox_fps=fps,
        dobox_width=width,
        dobox_height=height,
        dobox_dpi=dpi,
        start=start,
    )


async def main() -> None:
    print("=== 魔云腾 V3 云机创建工具（三星新机型优先） ===\n")

    host_api_url = DEFAULT_HOST_API_URL
    image_name = DEFAULT_IMAGE_NAME
    container_name = "xiaohongshu-test-001"
    index_num = 0

    print("注意事项:")
    print("1. 当前脚本只走官方 V3 主机接口 `http://主机IP:8000/android`")
    print("2. 创建前会先检查目标坑位是否已有 running 云机")
    print("3. 若未手动指定机型，会自动选择当前主机较新的三星本地机型")
    print(f"4. 固定分辨率默认锁定为 {DEFAULT_DOBOX_WIDTH}x{DEFAULT_DOBOX_HEIGHT} / {DEFAULT_DOBOX_DPI}dpi / {DEFAULT_DOBOX_FPS}fps")
    print()

    print("创建参数:")
    print(f"  主机 API: {host_api_url}")
    print(f"  镜像: {image_name}")
    print(f"  名称: {container_name}")
    print(f"  坑位: {index_num if index_num else '自动分配'}")
    print(f"  固定分辨率: {DEFAULT_DOBOX_WIDTH}x{DEFAULT_DOBOX_HEIGHT} / {DEFAULT_DOBOX_DPI}dpi / {DEFAULT_DOBOX_FPS}fps")
    print()

    result = await create_cloud_machine_from_image(
        host_api_url=host_api_url,
        image_name=image_name,
        container_name=container_name,
        index_num=index_num,
    )
    print(pretty_json(result))


if __name__ == "__main__":
    asyncio.run(main())
