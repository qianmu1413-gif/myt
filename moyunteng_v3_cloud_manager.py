#!/usr/bin/env python3
"""
魔云腾 V3 云机管理工具
======================

基于官方 V3 主机 API:
- GET /android
- POST /android
- GET /android/copy
- POST /android/start
- POST /android/stop
- POST /android/rename
- POST /android/switchModel
- GET /phoneModel
"""

import argparse
import asyncio
import json
import os
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))

from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402


DEFAULT_HOST_API_URL = os.environ.get("MYT_HOST_API_URL", "http://192.168.2.125:8000")
DEFAULT_DNS = os.environ.get("MYT_HOST_DEFAULT_DNS", "223.5.5.5")
DEFAULT_TEMPLATE_CLOUD_NAME = os.environ.get("MYT_V3_TEMPLATE_CLOUD_NAME", "test_copy_1")
DEFAULT_DOBOX_FPS = os.environ.get("MYT_V3_DOBOX_FPS", "24")
DEFAULT_DOBOX_WIDTH = os.environ.get("MYT_V3_DOBOX_WIDTH", "1080")
DEFAULT_DOBOX_HEIGHT = os.environ.get("MYT_V3_DOBOX_HEIGHT", "2340")
DEFAULT_DOBOX_DPI = os.environ.get("MYT_V3_DOBOX_DPI", "480")
DEFAULT_ADB_SERVER_PORT = os.environ.get("MYT_ADB_SERVER_PORT", "5038")


def log(message: str) -> None:
    print(message, flush=True)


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


def summarize_cloud(item: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "status": item.get("status"),
        "androidType": item.get("androidType"),
        "indexNum": item.get("indexNum"),
        "modelPath": item.get("modelPath"),
        "image": item.get("image"),
        "runtimeIp": item.get("ip"),
        "doboxFps": item.get("doboxFps"),
        "doboxWidth": item.get("doboxWidth"),
        "doboxHeight": item.get("doboxHeight"),
        "doboxDpi": item.get("doboxDpi"),
        "apiPort": extract_host_port(item, "9082/tcp"),
        "rpaPort": extract_host_port(item, "9083/tcp"),
        "adbPort": extract_host_port(item, "5555/tcp"),
        "streamPort": extract_host_port(item, "10000/tcp"),
    }


def normalize_optional_str(value: Any) -> Optional[str]:
    text = str(value).strip() if value is not None else ""
    return text or None


def get_fixed_resolution_profile() -> Dict[str, Optional[str]]:
    return {
        "doboxFps": normalize_optional_str(DEFAULT_DOBOX_FPS),
        "doboxWidth": normalize_optional_str(DEFAULT_DOBOX_WIDTH),
        "doboxHeight": normalize_optional_str(DEFAULT_DOBOX_HEIGHT),
        "doboxDpi": normalize_optional_str(DEFAULT_DOBOX_DPI),
    }


def extract_resolution_profile(item: Optional[Dict[str, Any]]) -> Dict[str, Optional[str]]:
    item = item or {}
    return {
        "doboxFps": normalize_optional_str(item.get("doboxFps")),
        "doboxWidth": normalize_optional_str(item.get("doboxWidth")),
        "doboxHeight": normalize_optional_str(item.get("doboxHeight")),
        "doboxDpi": normalize_optional_str(item.get("doboxDpi")),
    }


def format_resolution_profile(profile: Dict[str, Optional[str]]) -> str:
    width = normalize_optional_str(profile.get("doboxWidth"))
    height = normalize_optional_str(profile.get("doboxHeight"))
    dpi = normalize_optional_str(profile.get("doboxDpi"))
    fps = normalize_optional_str(profile.get("doboxFps"))
    size = f"{width}x{height}" if width and height else "未设置"
    dpi_text = f"{dpi}dpi" if dpi else "DPI 未设置"
    fps_text = f"{fps}fps" if fps else "FPS 未设置"
    return f"{size} / {dpi_text} / {fps_text}"


def merge_resolution_profile(
    preferred: Dict[str, Optional[str]],
    fallback: Dict[str, Optional[str]],
) -> Dict[str, Optional[str]]:
    return {
        "doboxFps": normalize_optional_str(preferred.get("doboxFps")) or normalize_optional_str(fallback.get("doboxFps")),
        "doboxWidth": normalize_optional_str(preferred.get("doboxWidth")) or normalize_optional_str(fallback.get("doboxWidth")),
        "doboxHeight": normalize_optional_str(preferred.get("doboxHeight")) or normalize_optional_str(fallback.get("doboxHeight")),
        "doboxDpi": normalize_optional_str(preferred.get("doboxDpi")) or normalize_optional_str(fallback.get("doboxDpi")),
    }


def parse_size_output(output: str) -> tuple[Optional[str], Optional[str]]:
    match = re.search(r"(\d+)\s*x\s*(\d+)", output)
    if not match:
        match = re.search(r"(\d+)x(\d+)", output)
    if not match:
        return None, None
    return match.group(1), match.group(2)


def parse_density_output(output: str) -> Optional[str]:
    match = re.search(r"(\d+)", output)
    return match.group(1) if match else None


def get_runtime_resolution_profile(host_api_url: str, item: Dict[str, Any]) -> Dict[str, Optional[str]]:
    adb_port = extract_host_port(item, "5555/tcp")
    host = urlparse(host_api_url).hostname
    if not host or not adb_port:
        return {}

    serial = f"{host}:{adb_port}"
    env = os.environ.copy()
    env["ADB_SERVER_PORT"] = DEFAULT_ADB_SERVER_PORT

    try:
        subprocess.run(
            ["adb", "connect", serial],
            check=False,
            capture_output=True,
            text=True,
            env=env,
            timeout=20,
        )

        size_result = subprocess.run(
            ["adb", "-s", serial, "shell", "wm", "size"],
            check=False,
            capture_output=True,
            text=True,
            env=env,
            timeout=20,
        )
        density_result = subprocess.run(
            ["adb", "-s", serial, "shell", "wm", "density"],
            check=False,
            capture_output=True,
            text=True,
            env=env,
            timeout=20,
        )
    except FileNotFoundError as exc:
        raise RuntimeError("本机未找到 adb，无法校验运行时分辨率") from exc
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"通过 ADB 获取云机 {item.get('name')} 分辨率超时") from exc

    width, height = parse_size_output(size_result.stdout or size_result.stderr)
    dpi = parse_density_output(density_result.stdout or density_result.stderr)
    return {
        "doboxFps": normalize_optional_str(item.get("doboxFps")) or normalize_optional_str(DEFAULT_DOBOX_FPS),
        "doboxWidth": width,
        "doboxHeight": height,
        "doboxDpi": dpi,
    }


def ensure_resolution_detected(profile: Dict[str, Optional[str]], context: str) -> None:
    missing = [
        label
        for key, label in (
            ("doboxWidth", "宽度"),
            ("doboxHeight", "高度"),
            ("doboxDpi", "DPI"),
        )
        if not normalize_optional_str(profile.get(key))
    ]
    if missing:
        raise RuntimeError(f"{context}分辨率信息不完整，缺少: {', '.join(missing)}")


def ensure_resolution_matches_fixed(profile: Dict[str, Optional[str]], context: str) -> None:
    fixed_profile = get_fixed_resolution_profile()
    ensure_resolution_detected(profile, context)

    mismatches = []
    for key, label in (
        ("doboxWidth", "宽度"),
        ("doboxHeight", "高度"),
        ("doboxDpi", "DPI"),
    ):
        expected = normalize_optional_str(fixed_profile.get(key))
        actual = normalize_optional_str(profile.get(key))
        if expected and actual and expected != actual:
            mismatches.append(f"{label} 期望 {expected}，实际 {actual}")

    if mismatches:
        raise RuntimeError(
            f"{context}未对齐固定分辨率策略 {format_resolution_profile(fixed_profile)}，"
            f"差异: {'; '.join(mismatches)}"
        )


async def get_cloud_by_name(api: MoyuntengHostAPI, name: str) -> Optional[Dict[str, Any]]:
    payload = await api.list_android_clouds(name=name)
    items = api.extract_items(payload)
    for item in items:
        if item.get("name") == name:
            return item
    return None


async def list_clouds(
    host_api_url: str,
    running: Optional[bool] = None,
    index_num: Optional[int] = None,
    name: Optional[str] = None,
) -> List[Dict[str, Any]]:
    api = MoyuntengHostAPI(base_url=host_api_url)
    try:
        payload = await api.list_android_clouds(name=name, running=running, index_num=index_num)
        return api.extract_items(payload)
    finally:
        await api.close()


async def list_local_models(host_api_url: str) -> List[Dict[str, Any]]:
    api = MoyuntengHostAPI(base_url=host_api_url)
    try:
        payload = await api.list_local_phone_models()
        return api.extract_items(payload)
    finally:
        await api.close()


async def get_recommended_samsung_model(host_api_url: str) -> Optional[Dict[str, Any]]:
    api = MoyuntengHostAPI(base_url=host_api_url)
    try:
        return await api.get_recommended_local_model(brand="samsung")
    finally:
        await api.close()


async def wait_for_new_clouds(
    api: MoyuntengHostAPI,
    before_ids: set[str],
    index_num: Optional[int],
    expected_count: int,
    timeout: int = 60,
) -> List[Dict[str, Any]]:
    deadline = time.time() + timeout
    while time.time() < deadline:
        payload = await api.list_android_clouds(index_num=index_num)
        items = api.extract_items(payload)
        new_items = [item for item in items if str(item.get("id")) not in before_ids]
        if len(new_items) >= expected_count:
            return new_items
        await asyncio.sleep(2)
    return []


async def resolve_local_model_name(
    api: MoyuntengHostAPI,
    requested_model: Optional[str],
    auto_samsung: bool,
) -> Optional[str]:
    if requested_model:
        return requested_model
    if auto_samsung:
        recommended = await api.get_recommended_local_model(brand="samsung")
        if recommended:
            return recommended.get("name")
    return None


async def copy_cloud(
    host_api_url: str,
    source_name: str,
    index_num: int,
    count: int = 1,
    target_name: Optional[str] = None,
    local_model: Optional[str] = None,
    auto_samsung: bool = True,
    start_after_copy: bool = False,
    inherit_resolution: bool = True,
    dobox_fps: Optional[str] = None,
    dobox_width: Optional[str] = None,
    dobox_height: Optional[str] = None,
    dobox_dpi: Optional[str] = None,
    country_code: Optional[str] = None,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    wait_timeout: int = 90,
) -> Dict[str, Any]:
    api = MoyuntengHostAPI(base_url=host_api_url)
    try:
        source_item = await get_cloud_by_name(api, source_name)
        if not source_item:
            raise RuntimeError(f"未找到源云机: {source_name}")
        reusable_result = await api.ensure_index_reusable(index_num)
        if not reusable_result["reusable"]:
            running_names = [item.get("name") for item in reusable_result["running_items"]]
            raise RuntimeError(f"坑位 {index_num} 当前有在线云机: {', '.join(running_names)}")

        before_items = api.extract_items(await api.list_android_clouds(index_num=index_num))
        before_ids = {str(item.get("id")) for item in before_items}

        copy_result = await api.copy_android_cloud(source_name, index_num=index_num, count=count)
        if not api.is_success(copy_result):
            raise RuntimeError(copy_result.get("message") or copy_result.get("error") or "复制失败")

        new_items = await wait_for_new_clouds(
            api=api,
            before_ids=before_ids,
            index_num=index_num,
            expected_count=count,
            timeout=wait_timeout,
        )

        selected_model = await resolve_local_model_name(api, local_model, auto_samsung)
        renamed_to = None
        fixed_resolution = get_fixed_resolution_profile()
        source_resolution = extract_resolution_profile(source_item) if inherit_resolution else {}
        source_runtime_resolution = {}
        if inherit_resolution:
            if source_item.get("status") == "running":
                source_runtime_resolution = get_runtime_resolution_profile(host_api_url, source_item)
            source_resolution = merge_resolution_profile(source_runtime_resolution, source_resolution)
            ensure_resolution_matches_fixed(source_resolution, f"基础母机 {source_name}")

        requested_resolution = {
            "doboxFps": normalize_optional_str(dobox_fps),
            "doboxWidth": normalize_optional_str(dobox_width),
            "doboxHeight": normalize_optional_str(dobox_height),
            "doboxDpi": normalize_optional_str(dobox_dpi),
        }
        resolved_resolution = {
            "doboxFps": requested_resolution["doboxFps"] or fixed_resolution.get("doboxFps") or source_resolution.get("doboxFps"),
            "doboxWidth": requested_resolution["doboxWidth"] or fixed_resolution.get("doboxWidth") or source_resolution.get("doboxWidth"),
            "doboxHeight": requested_resolution["doboxHeight"] or fixed_resolution.get("doboxHeight") or source_resolution.get("doboxHeight"),
            "doboxDpi": requested_resolution["doboxDpi"] or fixed_resolution.get("doboxDpi") or source_resolution.get("doboxDpi"),
        }
        ensure_resolution_matches_fixed(resolved_resolution, f"目标坑位 {index_num} 的复制参数")

        for item in new_items:
            cloud_name = item.get("name")
            if selected_model:
                await api.switch_android_model(
                    name=cloud_name,
                    local_model=selected_model,
                    country_code=country_code,
                    latitude=latitude,
                    longitude=longitude,
                )

        if target_name and len(new_items) == 1:
            current_name = new_items[0].get("name")
            if current_name and current_name != target_name:
                rename_result = await api.rename_android_cloud(current_name, target_name)
                if api.is_success(rename_result):
                    renamed_to = target_name
                    new_items[0]["name"] = target_name

        if start_after_copy:
            for item in new_items:
                await api.start_android_cloud(item["name"])
            refreshed = []
            for item in new_items:
                latest = await api.wait_for_cloud(item["name"], desired_status="running", timeout=wait_timeout)
                refreshed.append(latest or item)
            new_items = refreshed

        return {
            "copy_result": copy_result,
            "index_num": index_num,
            "selected_model": selected_model,
            "source_resolution": source_resolution,
            "source_runtime_resolution": source_runtime_resolution,
            "resolved_resolution": resolved_resolution,
            "resolution_policy": {
                "mode": "inherit_from_template",
                "fixed_resolution": fixed_resolution,
                "template_name": source_name,
                "note": "官方复制接口不支持单独设置宽高/DPI，复制结果必须与基础母机分辨率一致。",
            },
            "renamed_to": renamed_to,
            "new_clouds": [summarize_cloud(item) for item in new_items],
        }
    finally:
        await api.close()


async def create_cloud(
    host_api_url: str,
    name: str,
    image_url: str,
    index_num: int = 0,
    local_model: Optional[str] = None,
    auto_samsung: bool = True,
    dns: str = DEFAULT_DNS,
    sandbox_size: str = "16GB",
    start: bool = True,
    adb_port: int = 5555,
    dobox_fps: str = DEFAULT_DOBOX_FPS,
    dobox_width: Optional[str] = None,
    dobox_height: Optional[str] = None,
    dobox_dpi: Optional[str] = None,
    random_file: bool = True,
    enforce: bool = True,
    country_code: Optional[str] = None,
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
    offset: Optional[str] = None,
) -> Dict[str, Any]:
    api = MoyuntengHostAPI(base_url=host_api_url)
    try:
        if index_num > 0:
            reusable_result = await api.ensure_index_reusable(index_num)
            if not reusable_result["reusable"]:
                running_names = [item.get("name") for item in reusable_result["running_items"]]
                raise RuntimeError(f"坑位 {index_num} 当前有在线云机: {', '.join(running_names)}")

        selected_model = await resolve_local_model_name(api, local_model, auto_samsung)

        resolved_resolution = {
            "doboxFps": normalize_optional_str(dobox_fps) or normalize_optional_str(DEFAULT_DOBOX_FPS),
            "doboxWidth": normalize_optional_str(dobox_width) or normalize_optional_str(DEFAULT_DOBOX_WIDTH),
            "doboxHeight": normalize_optional_str(dobox_height) or normalize_optional_str(DEFAULT_DOBOX_HEIGHT),
            "doboxDpi": normalize_optional_str(dobox_dpi) or normalize_optional_str(DEFAULT_DOBOX_DPI),
        }
        ensure_resolution_matches_fixed(resolved_resolution, f"新建云机 {name}")

        payload: Dict[str, Any] = {
            "name": name,
            "imageUrl": image_url,
            "dns": dns,
            "indexNum": index_num,
            "sandboxSize": sandbox_size,
            "start": start,
            "adbPort": adb_port,
            "doboxFps": resolved_resolution["doboxFps"],
            "randomFile": random_file,
            "enforce": enforce,
        }
        payload["doboxWidth"] = resolved_resolution["doboxWidth"]
        payload["doboxHeight"] = resolved_resolution["doboxHeight"]
        payload["doboxDpi"] = resolved_resolution["doboxDpi"]
        if selected_model:
            payload["LocalModel"] = selected_model
        if country_code:
            payload["countryCode"] = country_code
        if latitude is not None:
            payload["latitude"] = latitude
        if longitude is not None:
            payload["longitude"] = longitude
        if normalize_optional_str(offset) is not None:
            payload["offset"] = normalize_optional_str(offset)

        create_result = await api.create_android_cloud(payload)
        if not api.is_success(create_result):
            raise RuntimeError(create_result.get("message") or create_result.get("error") or "创建失败")

        latest = await api.wait_for_cloud(
            name=name,
            desired_status="running" if start else None,
            timeout=120,
        )

        return {
            "create_result": create_result,
            "selected_model": selected_model,
            "resolved_resolution": resolved_resolution,
            "cloud": summarize_cloud(latest) if latest else None,
            "request_payload": payload,
        }
    finally:
        await api.close()


async def start_cloud(host_api_url: str, name: str) -> Dict[str, Any]:
    api = MoyuntengHostAPI(base_url=host_api_url)
    try:
        result = await api.start_android_cloud(name)
        if not api.is_success(result):
            raise RuntimeError(result.get("message") or result.get("error") or "启动失败")
        latest = await api.wait_for_cloud(name, desired_status="running", timeout=120)
        return {"result": result, "cloud": summarize_cloud(latest) if latest else None}
    finally:
        await api.close()


async def stop_cloud(host_api_url: str, name: str) -> Dict[str, Any]:
    api = MoyuntengHostAPI(base_url=host_api_url)
    try:
        result = await api.stop_android_cloud(name)
        if not api.is_success(result):
            raise RuntimeError(result.get("message") or result.get("error") or "关闭失败")
        latest = await api.wait_for_cloud(name, desired_status="exited", timeout=120)
        return {"result": result, "cloud": summarize_cloud(latest) if latest else None}
    finally:
        await api.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="魔云腾 V3 云机管理工具")
    parser.add_argument("--host-api-url", default=DEFAULT_HOST_API_URL, help="V3 主机 API 地址")

    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser("list", help="列出云机")
    list_parser.add_argument("--running", action="store_true", help="只看运行中")
    list_parser.add_argument("--index", type=int, default=None, help="按坑位过滤")
    list_parser.add_argument("--name", default=None, help="按名称过滤")

    models_parser = subparsers.add_parser("models", help="列出本地机型")
    models_parser.add_argument("--brand", default="samsung", help="品牌过滤，默认 samsung")

    subparsers.add_parser("recommend-model", help="推荐当前主机上的三星新机型")

    copy_parser = subparsers.add_parser("copy", help="复制云机")
    copy_parser.add_argument("source_name", help="源云机名称")
    copy_parser.add_argument("index", type=int, help="目标坑位")
    copy_parser.add_argument("--count", type=int, default=1, help="复制数量，默认 1")
    copy_parser.add_argument("--target-name", default=None, help="复制后改名，仅 count=1 时生效")
    copy_parser.add_argument("--local-model", default=None, help="指定本地机型名")
    copy_parser.add_argument("--no-auto-samsung", action="store_true", help="不自动挑选三星新机型")
    copy_parser.add_argument("--start", action="store_true", help="复制后自动启动")
    copy_parser.add_argument("--no-inherit-resolution", action="store_true", help="复制后不继承母机分辨率配置")
    copy_parser.add_argument("--fps", default=None, help="显式指定 FPS")
    copy_parser.add_argument("--width", default=None, help="显式指定分辨率宽")
    copy_parser.add_argument("--height", default=None, help="显式指定分辨率高")
    copy_parser.add_argument("--dpi", default=None, help="显式指定 DPI")
    copy_parser.add_argument("--country-code", default=None, help="切机型时附带国家代码")
    copy_parser.add_argument("--latitude", type=float, default=None, help="切机型时附带纬度")
    copy_parser.add_argument("--longitude", type=float, default=None, help="切机型时附带经度")

    create_parser = subparsers.add_parser("create", help="创建云机")
    create_parser.add_argument("name", help="云机名称")
    create_parser.add_argument("image_url", help="镜像地址")
    create_parser.add_argument("--index", type=int, default=0, help="目标坑位，0 表示自动分配")
    create_parser.add_argument("--local-model", default=None, help="指定本地机型名")
    create_parser.add_argument("--no-auto-samsung", action="store_true", help="不自动挑选三星新机型")
    create_parser.add_argument("--dns", default=DEFAULT_DNS, help="云机 DNS")
    create_parser.add_argument("--sandbox-size", default="16GB", help="沙盒大小，默认 16GB")
    create_parser.add_argument("--adb-port", type=int, default=5555, help="ADB 端口，默认 5555")
    create_parser.add_argument("--fps", default=DEFAULT_DOBOX_FPS, help=f"FPS，默认 {DEFAULT_DOBOX_FPS}")
    create_parser.add_argument("--width", default=None, help="显式指定分辨率宽")
    create_parser.add_argument("--height", default=None, help="显式指定分辨率高")
    create_parser.add_argument("--dpi", default=None, help="显式指定 DPI")
    create_parser.add_argument("--no-start", action="store_true", help="创建后不自动开机")
    create_parser.add_argument("--country-code", default=None, help="国家代码，例如 CN")
    create_parser.add_argument("--latitude", type=float, default=None, help="纬度")
    create_parser.add_argument("--longitude", type=float, default=None, help="经度")
    create_parser.add_argument(
        "--offset",
        default=None,
        help="官方 V3 开机时间 offset；仅在受控候选验证时显式传入，不默认复用旧 modelData 值",
    )

    start_parser = subparsers.add_parser("start", help="启动云机")
    start_parser.add_argument("name", help="云机名称")

    stop_parser = subparsers.add_parser("stop", help="关闭云机")
    stop_parser.add_argument("name", help="云机名称")

    return parser


async def run_command(args: argparse.Namespace) -> Any:
    if args.command == "list":
        items = await list_clouds(
            host_api_url=args.host_api_url,
            running=True if args.running else None,
            index_num=args.index,
            name=args.name,
        )
        return [summarize_cloud(item) for item in items]

    if args.command == "models":
        items = await list_local_models(args.host_api_url)
        if args.brand.lower() == "samsung":
            items = [item for item in items if str(item.get("name") or "").upper().startswith("SM-")]
        return items

    if args.command == "recommend-model":
        return await get_recommended_samsung_model(args.host_api_url)

    if args.command == "copy":
        return await copy_cloud(
            host_api_url=args.host_api_url,
            source_name=args.source_name,
            index_num=args.index,
            count=args.count,
            target_name=args.target_name,
            local_model=args.local_model,
            auto_samsung=not args.no_auto_samsung,
            start_after_copy=args.start,
            inherit_resolution=not args.no_inherit_resolution,
            dobox_fps=args.fps,
            dobox_width=args.width,
            dobox_height=args.height,
            dobox_dpi=args.dpi,
            country_code=args.country_code,
            latitude=args.latitude,
            longitude=args.longitude,
        )

    if args.command == "create":
        return await create_cloud(
            host_api_url=args.host_api_url,
            name=args.name,
            image_url=args.image_url,
            index_num=args.index,
            local_model=args.local_model,
            auto_samsung=not args.no_auto_samsung,
            dns=args.dns,
            sandbox_size=args.sandbox_size,
            start=not args.no_start,
            adb_port=args.adb_port,
            dobox_fps=args.fps,
            dobox_width=args.width,
            dobox_height=args.height,
            dobox_dpi=args.dpi,
            country_code=args.country_code,
            latitude=args.latitude,
            longitude=args.longitude,
            offset=args.offset,
        )

    if args.command == "start":
        return await start_cloud(args.host_api_url, args.name)

    if args.command == "stop":
        return await stop_cloud(args.host_api_url, args.name)

    raise RuntimeError(f"不支持的命令: {args.command}")


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    result = asyncio.run(run_command(args))
    log(pretty_json(result))


if __name__ == "__main__":
    main()
