#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_HOST_API_URL = "http://192.168.2.125:8000"


def request_json(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    response = requests.request(method, url, timeout=kwargs.pop("timeout", 30), **kwargs)
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError:
        payload = {"raw": response.text}
    if isinstance(payload, dict):
        return payload
    return {"data": payload}


def is_success(payload: dict[str, Any]) -> bool:
    return payload.get("code") in {0, 200} or payload.get("success") is True


def extract_items(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if not isinstance(payload, dict):
        return []
    data = payload.get("data")
    if isinstance(data, dict):
        for key in ("list", "items", "results"):
            value = data.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
    for key in ("list", "items", "results", "msg"):
        value = payload.get(key)
        if isinstance(value, list):
            return [item for item in value if isinstance(item, dict)]
    return []


def extract_host_port(item: dict[str, Any], container_port: str) -> int | None:
    bindings = (item.get("portBindings") or {}).get(container_port) or []
    if not bindings:
        return None
    try:
        return int(bindings[0].get("HostPort"))
    except Exception:
        return None


def host_from_url(host_api_url: str) -> str:
    host = urlparse(host_api_url).hostname
    if not host:
        raise RuntimeError(f"无法从 host API 地址解析主机: {host_api_url}")
    return host


def wait_for_cloud(host_api_url: str, name: str, desired_status: str | None, timeout_seconds: int) -> dict[str, Any] | None:
    deadline = time.time() + timeout_seconds
    while time.time() < deadline:
        payload = request_json("GET", f"{host_api_url}/android", params={"name": name}, timeout=20)
        for item in extract_items(payload):
            if str(item.get("name") or "") != name:
                continue
            if desired_status is None or str(item.get("status") or "").lower() == desired_status:
                return item
        time.sleep(2)
    return None


def probe_device(host: str, port: int, timeout_seconds: int) -> dict[str, Any]:
    base = f"http://{host}:{port}"
    deadline = time.time() + timeout_seconds
    last_error = ""
    while time.time() < deadline:
        try:
            health: dict[str, Any] = {}
            try:
                health = request_json("GET", f"{base}/health", timeout=5)
            except requests.HTTPError as exc:
                response = exc.response
                if response is None or response.status_code != 404:
                    raise
            clipboard = request_json("GET", f"{base}/clipboard", timeout=5)
            proxy = request_json("GET", f"{base}/proxy", timeout=5)
            shell = request_json(
                "GET",
                f"{base}/modifydev",
                params={"cmd": "6", "cmdline": "echo ready"},
                timeout=8,
            )
            return {
                "success": True,
                "base_url": base,
                "health": health,
                "clipboard": clipboard,
                "proxy": proxy,
                "shell": shell,
            }
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
            time.sleep(3)
    return {"success": False, "base_url": base, "error": last_error}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="拉取自建镜像并创建一个魔云腾烟测云机")
    parser.add_argument("--host-api-url", default=DEFAULT_HOST_API_URL)
    parser.add_argument("--image-url", required=True, help="自建镜像完整地址")
    parser.add_argument("--name", required=True, help="烟测云机名称")
    parser.add_argument("--index", required=True, type=int, help="测试坑位，必须显式传入")
    parser.add_argument("--dns", default="223.5.5.5")
    parser.add_argument("--sandbox-size", default="16GB")
    parser.add_argument("--model", default="", help="可选本地机型名")
    parser.add_argument("--model-id", default="", help="可选线上机型 ID；新宿主缺少本地机型包时优先用它")
    parser.add_argument("--model-name", default="", help="可选线上机型名，通常与 --model-id 搭配")
    parser.add_argument("--width", default="1080")
    parser.add_argument("--height", default="2340")
    parser.add_argument("--dpi", default="450")
    parser.add_argument("--fps", default="24")
    parser.add_argument("--country-code", default="", help="可选国家代码，例如 CN")
    parser.add_argument("--latitude", type=float, default=None, help="可选纬度")
    parser.add_argument("--longitude", type=float, default=None, help="可选经度")
    parser.add_argument("--allow-outside-test-slots", action="store_true", help="允许使用 1-5 以外的坑位；默认按项目规则只允许自建测试坑位 1-5")
    parser.add_argument("--skip-pull", action="store_true", help="跳过 /android/pullImage")
    parser.add_argument("--no-start", action="store_true", help="创建后不启动")
    parser.add_argument("--wait-timeout", type=int, default=240)
    return parser


def validate_test_index(index: int, *, allow_outside_test_slots: bool) -> None:
    if index <= 0:
        raise SystemExit("测试坑位必须是正整数。")
    if not allow_outside_test_slots and not 1 <= index <= 5:
        raise SystemExit("自建魔云腾镜像测试默认只允许坑位 1-5；如确认需要越界，显式传 --allow-outside-test-slots。")


def main() -> None:
    args = build_parser().parse_args()
    host_api_url = str(args.host_api_url).rstrip("/")

    validate_test_index(args.index, allow_outside_test_slots=args.allow_outside_test_slots)

    if not args.skip_pull:
        pull = request_json(
            "POST",
            f"{host_api_url}/android/pullImage",
            json={"imageUrl": args.image_url},
            timeout=1800,
        )
        if not is_success(pull):
            raise SystemExit(json.dumps({"stage": "pullImage", "result": pull}, ensure_ascii=False, indent=2))

    reusable = request_json("GET", f"{host_api_url}/android", params={"indexNum": args.index}, timeout=20)
    running = [item for item in extract_items(reusable) if str(item.get("status") or "").lower() == "running"]
    if running:
        raise SystemExit(
            json.dumps(
                {
                    "stage": "preflight",
                    "error": f"坑位 {args.index} 当前有在线云机，请换测试坑位或先手动关机。",
                    "running": running,
                },
                ensure_ascii=False,
                indent=2,
            )
        )

    payload: dict[str, Any] = {
        "name": args.name,
        "imageUrl": args.image_url,
        "dns": args.dns,
        "indexNum": args.index,
        "sandboxSize": args.sandbox_size,
        "start": not args.no_start,
        "adbPort": 5555,
        "doboxFps": str(args.fps),
        "doboxWidth": str(args.width),
        "doboxHeight": str(args.height),
        "doboxDpi": str(args.dpi),
        "randomFile": True,
        "enforce": True,
    }
    if args.model:
        payload["LocalModel"] = args.model
    if args.model_id:
        payload["modelId"] = str(args.model_id)
    if args.model_name:
        payload["modelName"] = str(args.model_name)
    if args.country_code:
        payload["countryCode"] = str(args.country_code)
    if args.latitude is not None:
        payload["latitude"] = args.latitude
    if args.longitude is not None:
        payload["longitude"] = args.longitude

    created = request_json("POST", f"{host_api_url}/android", json=payload, timeout=1800)
    if not is_success(created):
        raise SystemExit(json.dumps({"stage": "create", "request": payload, "result": created}, ensure_ascii=False, indent=2))

    cloud = wait_for_cloud(host_api_url, args.name, "running" if not args.no_start else None, args.wait_timeout)
    if not cloud:
        raise SystemExit(json.dumps({"stage": "wait", "error": "云机未在超时时间内出现或进入 running"}, ensure_ascii=False, indent=2))

    api_port = extract_host_port(cloud, "9082/tcp") or extract_host_port(cloud, "3001/tcp")
    adb_port = extract_host_port(cloud, "5555/tcp")
    probe = {}
    if api_port and not args.no_start:
        probe = probe_device(host_from_url(host_api_url), api_port, args.wait_timeout)

    print(
        json.dumps(
            {
                "success": bool(probe.get("success", True if args.no_start else False)),
                "request": payload,
                "create_result": created,
                "cloud": cloud,
                "api_port": api_port,
                "adb_port": adb_port,
                "probe": probe,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    sys.path.insert(0, str(PROJECT_ROOT / "backend"))
    main()
