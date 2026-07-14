#!/usr/bin/env python3
"""
批量通过导出/导入克隆魔云腾 V3 云机。

这是不显式指定机型的批量导入入口；未指定时默认仍会在导入后切到
当前主机较新的三星本地机型。
"""

import asyncio
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))

from app.services.moyunteng_host_api import MoyuntengHostAPI
from moyunteng_v3_cloud_manager import (
    DEFAULT_TEMPLATE_CLOUD_NAME,
    format_resolution_profile,
    get_fixed_resolution_profile,
    resolve_local_model_name,
    summarize_cloud,
)


DEFAULT_HOST_API_URL = os.environ.get("MYT_HOST_API_URL", "http://192.168.2.125:8000")


def pretty_json(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


async def main() -> None:
    print("=== 批量导入克隆魔云腾 V3 云机 ===\n")

    host_api_url = DEFAULT_HOST_API_URL
    source_name = DEFAULT_TEMPLATE_CLOUD_NAME
    containers = [
        {"name": "xiaohongshu-batch-001", "index": 11},
        {"name": "xiaohongshu-batch-002", "index": 12},
        {"name": "xiaohongshu-batch-003", "index": 13},
    ]

    print(f"基础母机: {source_name}")
    print(f"计划导入克隆: {len(containers)} 台")
    print("默认策略: 导入后自动切换为当前主机较新的三星本地机型")
    print(f"固定分辨率: {format_resolution_profile(get_fixed_resolution_profile())}\n")

    api = MoyuntengHostAPI(base_url=host_api_url, timeout=1800)
    try:
        source_items = (await api.list_android_clouds(name=source_name)).get("data", {}).get("list") or []
        source_was_running = any(str(item.get("status") or "").lower() == "running" for item in source_items if item.get("name") == source_name)
        export_result = await api.export_android_cloud(source_name)
        if not api.is_success(export_result):
            raise RuntimeError(export_result.get("message") or export_result.get("error") or "导出失败")

        if source_was_running:
            restart_result = await api.start_android_cloud(source_name)
            if not api.is_success(restart_result):
                raise RuntimeError(restart_result.get("message") or restart_result.get("error") or f"母机 {source_name} 导出后重启失败")
            await api.wait_for_cloud(source_name, desired_status="running", timeout=180)

        export_name = (api.extract_data(export_result) or {}).get("exportName") or export_result.get("exportName")
        if not export_name:
            raise RuntimeError("导出成功但未返回 exportName")

        results = []
        with tempfile.TemporaryDirectory(prefix="myt_batch_import_") as temp_dir:
            backup_path = Path(temp_dir) / str(export_name)
            download_result = await api.download_backup(export_name, backup_path, timeout=1800)
            print(f"导出备份包: {export_name}")
            print(pretty_json(download_result))
            print()

            for idx, config in enumerate(containers, start=1):
                target_index = int(config["index"])
                target_name = str(config["name"])
                print(f"[{idx}/{len(containers)}] 导入到坑位 {target_index} -> {target_name}")

                reusable = await api.ensure_index_reusable(target_index)
                if not reusable["reusable"]:
                    running_names = [item.get("name") for item in reusable["running_items"]]
                    raise RuntimeError(f"坑位 {target_index} 当前有在线云机: {', '.join(running_names)}")

                selected_model = await resolve_local_model_name(api, None, True)
                import_result = await api.import_android_cloud(
                    backup_path,
                    name=target_name,
                    index_num=target_index,
                    timeout=1800,
                )
                if not api.is_success(import_result):
                    raise RuntimeError(import_result.get("message") or import_result.get("error") or "导入失败")

                latest = await api.wait_for_cloud(target_name, timeout=180)
                if not latest:
                    raise RuntimeError(f"导入后未找到新云机: {target_name}")

                if selected_model:
                    await api.switch_android_model(name=target_name, local_model=selected_model)

                await api.start_android_cloud(target_name)
                running = await api.wait_for_cloud(target_name, desired_status="running", timeout=180)

                result = {
                    "backup_name": export_name,
                    "import_result": import_result,
                    "selected_model": selected_model,
                    "cloud": summarize_cloud(running or latest),
                }
                results.append(result)
                print(pretty_json(result))
                print()
    finally:
        await api.close()

    print("完成汇总:")
    print(pretty_json(results))


if __name__ == "__main__":
    asyncio.run(main())
