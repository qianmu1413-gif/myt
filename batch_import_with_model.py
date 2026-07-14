#!/usr/bin/env python3
"""
批量通过导出/导入克隆魔云腾 V3 云机。

每个目标坑位都会先检查是否有 running 云机；若只有 exited 历史资源，
允许继续复用该坑位。机型通过官方 `POST /android/switchModel` 在导入后切换。
"""

import asyncio
import json
import os

from moyunteng_v3_cloud_manager import (
    DEFAULT_TEMPLATE_CLOUD_NAME,
    format_resolution_profile,
    get_fixed_resolution_profile,
    import_clone_cloud,
)


DEFAULT_HOST_API_URL = os.environ.get("MYT_HOST_API_URL", "http://192.168.2.125:8000")


def pretty_json(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


async def main() -> None:
    print("=== 批量导入克隆魔云腾 V3 云机 ===\n")

    host_api_url = DEFAULT_HOST_API_URL
    source_name = DEFAULT_TEMPLATE_CLOUD_NAME

    containers = [
        {"name": "xiaohongshu-prod-002", "index": 2, "local_model": None},
        {"name": "xiaohongshu-prod-003", "index": 3, "local_model": None},
        {"name": "xiaohongshu-prod-004", "index": 4, "local_model": None},
    ]

    print(f"基础母机: {source_name}")
    print(f"计划导入克隆: {len(containers)} 台")
    print("默认策略: 未指定 local_model 时自动选择当前主机较新的三星本地机型")
    print(f"固定分辨率: {format_resolution_profile(get_fixed_resolution_profile())}\n")

    results = []
    for idx, config in enumerate(containers, start=1):
        print(f"[{idx}/{len(containers)}] 导入到坑位 {config['index']} -> {config['name']}")
        result = await import_clone_cloud(
            host_api_url=host_api_url,
            source_name=source_name,
            index_num=config["index"],
            count=1,
            target_name=config["name"],
            local_model=config.get("local_model"),
            auto_samsung=config.get("local_model") is None,
            start_after_import=True,
        )
        results.append(result)
        print(pretty_json(result))
        print()

    print("完成汇总:")
    print(pretty_json(results))


if __name__ == "__main__":
    asyncio.run(main())
