#!/usr/bin/env python3
"""
基于导出/导入克隆魔云腾 V3 云机。

官方流程：
1. `POST /android/export`
2. `GET /backup/download`
3. `POST /android/import`
4. 如需更换机型，再调用 `POST /android/switchModel`
5. 如需启动，再调用 `POST /android/start`

注意：
- 不删除历史云机资源
- 只按目标坑位是否存在 running 云机判断能否复用
"""

import asyncio
import json
import os

from moyunteng_v3_cloud_manager import (
    DEFAULT_TEMPLATE_CLOUD_NAME,
    format_resolution_profile,
    get_fixed_resolution_profile,
    import_clone_cloud,
    list_clouds,
)


DEFAULT_HOST_API_URL = os.environ.get("MYT_HOST_API_URL", "http://192.168.2.125:8000")


def pretty_json(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


async def main() -> None:
    print("=== 魔云腾 V3 云机导入式克隆工具 ===\n")

    host_api_url = DEFAULT_HOST_API_URL
    source_name = DEFAULT_TEMPLATE_CLOUD_NAME
    target_name = "xiaohongshu-import-001"
    index_num = 9

    print("导入式克隆参数:")
    print(f"  主机 API: {host_api_url}")
    print(f"  基础母机: {source_name}")
    print(f"  目标名称: {target_name}")
    print(f"  目标坑位: {index_num}")
    print("  设备信息策略: 导入后自动切换为当前主机较新的三星本地机型")
    print(f"  固定分辨率: {format_resolution_profile(get_fixed_resolution_profile())}")
    print()

    print("当前目标坑位云机:")
    print("-" * 50)
    items = await list_clouds(host_api_url=host_api_url, index_num=index_num)
    print(pretty_json(items))
    print()

    print("开始导入式克隆:")
    print("-" * 50)
    result = await import_clone_cloud(
        host_api_url=host_api_url,
        source_name=source_name,
        index_num=index_num,
        count=1,
        target_name=target_name,
        start_after_import=True,
    )
    print(pretty_json(result))


if __name__ == "__main__":
    asyncio.run(main())
