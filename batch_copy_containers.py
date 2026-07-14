#!/usr/bin/env python3
"""
批量复制魔云腾 V3 云机。

这是不显式指定机型的批量复制入口；未指定时默认仍会在复制后切到
当前主机较新的三星本地机型。
"""

import asyncio
import json
import os

from moyunteng_v3_cloud_manager import (
    DEFAULT_TEMPLATE_CLOUD_NAME,
    copy_cloud,
    format_resolution_profile,
    get_fixed_resolution_profile,
)


DEFAULT_HOST_API_URL = os.environ.get("MYT_HOST_API_URL", "http://192.168.2.125:8000")


def pretty_json(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


async def main() -> None:
    print("=== 批量复制魔云腾 V3 云机 ===\n")

    host_api_url = DEFAULT_HOST_API_URL
    source_name = DEFAULT_TEMPLATE_CLOUD_NAME
    containers = [
        {"name": "xiaohongshu-batch-001", "index": 11},
        {"name": "xiaohongshu-batch-002", "index": 12},
        {"name": "xiaohongshu-batch-003", "index": 13},
    ]

    print(f"基础母机: {source_name}")
    print(f"计划复制: {len(containers)} 台")
    print("默认策略: 复制后自动切换为当前主机较新的三星本地机型")
    print(f"固定分辨率: {format_resolution_profile(get_fixed_resolution_profile())}\n")

    results = []
    for idx, config in enumerate(containers, start=1):
        print(f"[{idx}/{len(containers)}] 复制到坑位 {config['index']} -> {config['name']}")
        result = await copy_cloud(
            host_api_url=host_api_url,
            source_name=source_name,
            index_num=config["index"],
            count=1,
            target_name=config["name"],
            start_after_copy=True,
        )
        results.append(result)
        print(pretty_json(result))
        print()

    print("完成汇总:")
    print(pretty_json(results))


if __name__ == "__main__":
    asyncio.run(main())
