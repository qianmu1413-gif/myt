#!/usr/bin/env python3
"""
使用本地备份包批量预制 1-7 槽位云机，供 CTF 场景直跑注册使用。

设计目标：
- 先停掉目标槽位里正在运行的云机（不删除历史实例）
- 再把同一个本地备份包导入到指定槽位
- 启动并等待 running
- 输出结构化结果，便于后续网站批次直接使用 `use_fresh_cloud=false`
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))

from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402


def _extract_host_port(item: Dict[str, Any], container_port: str) -> int | None:
    bindings = (item.get("portBindings") or {}).get(container_port) or []
    if not bindings:
        return None
    try:
        return int(bindings[0].get("HostPort"))
    except Exception:
        return None


def _summarize(item: Dict[str, Any] | None) -> Dict[str, Any] | None:
    if not item:
        return None
    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "status": item.get("status"),
        "slot_index": item.get("indexNum"),
        "modelPath": item.get("modelPath"),
        "runtimeIp": item.get("ip"),
        "adbPort": _extract_host_port(item, "5555/tcp"),
        "apiPort": _extract_host_port(item, "3001/tcp") or _extract_host_port(item, "9082/tcp"),
    }


async def _wait_until_slot_not_running(api: MoyuntengHostAPI, slot: int, *, timeout: int = 120) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        payload = await api.list_android_clouds(index_num=slot)
        items = api.extract_items(payload)
        running = [item for item in items if str(item.get("status") or "").lower() == "running"]
        if not running:
            return
        await asyncio.sleep(2)
    raise RuntimeError(f"槽位 {slot} 在 {timeout}s 内仍有 running 云机")


async def _prepare_slot(
    api: MoyuntengHostAPI,
    *,
    backup_file: Path,
    slot: int,
    name_prefix: str,
    wait_timeout: int,
) -> Dict[str, Any]:
    slot_payload = await api.list_android_clouds(index_num=slot)
    slot_items = api.extract_items(slot_payload)
    running_items = [item for item in slot_items if str(item.get("status") or "").lower() == "running"]

    stop_results: List[Dict[str, Any]] = []
    for item in running_items:
        cloud_name = str(item.get("name") or "").strip()
        if not cloud_name:
            continue
        stop_result = await api.stop_android_cloud(cloud_name)
        stop_results.append({"name": cloud_name, "result": stop_result})

    if running_items:
        await _wait_until_slot_not_running(api, slot, timeout=wait_timeout)

    target_name = f"{name_prefix}-slot{slot}-{int(time.time())}"
    import_result = await api.import_android_cloud(
        backup_file,
        name=target_name,
        index_num=slot,
        timeout=max(wait_timeout, 1800),
    )
    if not api.is_success(import_result):
        raise RuntimeError(import_result.get("message") or import_result.get("error") or f"槽位 {slot} 导入失败")

    imported = await api.wait_for_cloud(target_name, desired_status=None, timeout=wait_timeout)
    if not imported:
        raise RuntimeError(f"槽位 {slot} 未在 {wait_timeout}s 内出现导入实例 {target_name}")

    start_result = await api.start_android_cloud(target_name)
    if not api.is_success(start_result):
        raise RuntimeError(start_result.get("message") or start_result.get("error") or f"槽位 {slot} 启动失败")

    running = await api.wait_for_cloud(target_name, desired_status="running", timeout=wait_timeout)
    if not running:
        raise RuntimeError(f"槽位 {slot} 启动后未进入 running")

    return {
        "slot": slot,
        "target_name": target_name,
        "stop_results": stop_results,
        "import_result": import_result,
        "start_result": start_result,
        "cloud": _summarize(running),
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description="从本地备份包批量预制 CTF 槽位云机")
    parser.add_argument("--host-api-url", default=os.environ.get("MYT_HOST_API_URL", "http://192.168.2.125:8000"))
    parser.add_argument("--backup-file", required=True)
    parser.add_argument("--slots", default="1,2,3,4,5,6,7", help="逗号分隔槽位列表，仅支持 1-7")
    parser.add_argument("--name-prefix", default="ctf-prep")
    parser.add_argument("--wait-timeout", type=int, default=180)
    args = parser.parse_args()

    backup_file = Path(args.backup_file).expanduser().resolve()
    if not backup_file.exists():
        raise FileNotFoundError(f"备份文件不存在: {backup_file}")

    slots = []
    for raw in str(args.slots or "").split(","):
        raw = raw.strip()
        if not raw:
            continue
        value = int(raw)
        if not 1 <= value <= 7:
            raise ValueError(f"槽位 {value} 不在允许范围内（仅支持 1-7）")
        if value not in slots:
            slots.append(value)
    if not slots:
        raise ValueError("未提供有效槽位")

    api = MoyuntengHostAPI(args.host_api_url, timeout=max(args.wait_timeout, 120))
    results = []
    try:
        for slot in slots:
            print(f"[prep] 开始处理槽位 {slot} ...", flush=True)
            result = await _prepare_slot(
                api,
                backup_file=backup_file,
                slot=slot,
                name_prefix=args.name_prefix,
                wait_timeout=args.wait_timeout,
            )
            results.append(result)
            print(json.dumps(result["cloud"], ensure_ascii=False), flush=True)
    finally:
        await api.close()

    print(json.dumps({"success": True, "count": len(results), "results": results}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
