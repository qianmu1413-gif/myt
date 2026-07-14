#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, Optional

ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR / "backend"))

try:
    from dotenv import load_dotenv  # type: ignore
except Exception:  # pragma: no cover
    load_dotenv = None

if load_dotenv is not None:
    load_dotenv(ROOT_DIR / "backend" / ".env", override=False)

from app.config import get_settings  # noqa: E402
from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402
from app.services.xhs_cloud_safety import assert_not_registered_xhs_cloud  # noqa: E402
from app.services.xhs_registration_pipeline import DEVICE_API_READY_PROBE_PATH, XHSRegistrationPipeline  # noqa: E402


def _extract_host_port(item: Dict[str, Any], container_port: str) -> Optional[int]:
    bindings = (item.get("portBindings") or {}).get(container_port) or []
    if not bindings:
        return None
    try:
        return int(bindings[0].get("HostPort"))
    except Exception:
        return None


def _summarize_cloud(item: Dict[str, Any], host_ip: str) -> Dict[str, Any]:
    return {
        "id": item.get("id"),
        "device_name": item.get("name"),
        "slot_index": int(item.get("indexNum") or 0),
        "host_ip": host_ip,
        "runtime_ip": item.get("ip"),
        "api_port": _extract_host_port(item, "9082/tcp") or _extract_host_port(item, "3001/tcp"),
        "adb_port": _extract_host_port(item, "5555/tcp"),
        "api_version": "v3",
        "v3_bridged_mode": False,
        "cloud": item,
    }


def _split_image_url(image_url: str) -> tuple[str, str]:
    raw = str(image_url or "").strip()
    if ":" in raw:
        repo, tag = raw.rsplit(":", 1)
    else:
        repo, tag = "", ""
    if not repo or not tag:
        raise ValueError("image_url 必须是 repo:tag 格式")
    return repo, tag


async def _ensure_running_cloud(api: MoyuntengHostAPI, name: str, timeout: int) -> Dict[str, Any]:
    payload = await api.list_android_clouds(name=name)
    items = api.extract_items(payload)
    target = next((item for item in items if str(item.get("name") or "").strip() == name), None)
    if target is None:
        raise RuntimeError(f"未找到云机 {name}")
    if str(target.get("status") or "").lower() != "running":
        result = await api.start_android_cloud(name)
        if not api.is_success(result):
            raise RuntimeError(result.get("message") or result.get("error") or f"启动云机 {name} 失败")
        target = await api.wait_for_cloud(name, desired_status="running", timeout=timeout)
        if not target:
            raise RuntimeError(f"云机 {name} 在 {timeout}s 内未进入 running")
    return target


async def main() -> None:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="从安全临时云机制作小红书基线镜像")
    parser.add_argument("--source-cloud", required=True, help="源临时云机名称，不能是已注册小红书号")
    parser.add_argument("--image-url", default=f"codex/xhs-clean:baseline-{time.strftime('%Y%m%d')}", help="输出镜像地址 repo:tag")
    parser.add_argument("--skip-clear-xhs-data", action="store_true", help="跳过提交前清理小红书数据")
    parser.add_argument("--probe-slot", type=int, default=None, help="可选：提交后用该槽位创建探针云机验证就绪")
    parser.add_argument("--probe-name", default=None, help="探针云机名称")
    parser.add_argument("--ready-timeout", type=int, default=120, help="启动/就绪检测超时时间")
    args = parser.parse_args()

    assert_not_registered_xhs_cloud(args.source_cloud, action="制作镜像母体")
    repo, tag = _split_image_url(args.image_url)

    api = MoyuntengHostAPI(settings.MYT_HOST_API_URL, timeout=max(settings.MYT_HOST_API_TIMEOUT, 180))
    pipeline = XHSRegistrationPipeline(db=None)
    pipeline.settings.MYT_XHS_TEMPLATE_IMAGE_URL = ""

    try:
        source_item = await _ensure_running_cloud(api, args.source_cloud, timeout=args.ready_timeout)
        source_target = _summarize_cloud(source_item, settings.MYT_HOST_IP)
        if not source_target.get("api_port") or not source_target.get("adb_port"):
            raise RuntimeError(f"源云机 {args.source_cloud} 缺少 API/ADB 端口，无法继续")

        init_result = None
        if not args.skip_clear_xhs_data:
            init_result = await asyncio.to_thread(
                pipeline._initialize_xhs_only_sync,  # noqa: SLF001
                source_target,
                True,
            )
            if not init_result.get("success"):
                raise RuntimeError(init_result.get("error") or "清理小红书数据失败")

        commit_result = await api.commit_android_cloud_to_image(
            cloud_name=args.source_cloud,
            repo=repo,
            tag=tag,
        )
        image_info = await api.find_android_image(args.image_url)
        if not image_info:
            raise RuntimeError(f"镜像 {args.image_url} 未在宿主机本地列表中出现")

        probe_summary = None
        if args.probe_slot:
            probe_name = args.probe_name or f"image-probe-{int(time.time())}-{args.probe_slot}"
            create_payload: Dict[str, Any] = {
                "name": probe_name,
                "imageUrl": args.image_url,
                "dns": "223.5.5.5",
                "indexNum": int(args.probe_slot),
                "sandboxSize": "16GB",
                "start": True,
                "adbPort": 5555,
                "doboxFps": str(settings.MYT_V3_DOBOX_FPS or "24"),
                "doboxWidth": str(settings.MYT_V3_DOBOX_WIDTH or "1080"),
                "doboxHeight": str(settings.MYT_V3_DOBOX_HEIGHT or "2340"),
                "doboxDpi": str(settings.MYT_V3_DOBOX_DPI or "450"),
                "randomFile": False,
                "enforce": True,
                "LocalModel": "SM-S9260_v9",
            }
            create_result = await api.create_android_cloud(create_payload)
            if not api.is_success(create_result):
                raise RuntimeError(create_result.get("message") or create_result.get("error") or "镜像探针建机失败")
            probe_item = await api.wait_for_cloud(probe_name, desired_status="running", timeout=args.ready_timeout)
            if not probe_item:
                raise RuntimeError(f"镜像探针云机 {probe_name} 未在 {args.ready_timeout}s 内进入 running")
            probe_target = _summarize_cloud(probe_item, settings.MYT_HOST_IP)
            ready_result = await pipeline._wait_for_device_ready(  # noqa: SLF001
                probe_target,
                {
                    "device_ready_timeout_seconds": args.ready_timeout,
                    "device_ready_check_interval_seconds": 4,
                },
                allow_restart=True,
                require_host_adb=False,
                api_probe_path=DEVICE_API_READY_PROBE_PATH,
            )
            probe_summary = {
                "create_payload": create_payload,
                "cloud": probe_target,
                "ready_result": ready_result,
            }
            if not ready_result.get("success"):
                raise RuntimeError(ready_result.get("error") or f"镜像探针云机 {probe_name} 未就绪")

        print(
            json.dumps(
                {
                    "success": True,
                    "source_cloud": args.source_cloud,
                    "image_url": args.image_url,
                    "image_info": image_info,
                    "init_result": init_result,
                    "commit_result": commit_result,
                    "probe": probe_summary,
                },
                ensure_ascii=False,
                indent=2,
            ),
            flush=True,
        )
    finally:
        await api.close()


if __name__ == "__main__":
    asyncio.run(main())
