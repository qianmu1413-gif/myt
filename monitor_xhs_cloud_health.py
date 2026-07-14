#!/usr/bin/env python3
"""
监控 1-4 号坑位云机健康状态。

输出内容包含：
1. 主机 API 返回的云机状态
2. Docker 真实容器状态
3. 宿主映射端口 /proxy 可达性
4. 容器内部 127.0.0.1:9082 /proxy 可达性
"""

import argparse
import asyncio
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.request import Request, urlopen

import requests


ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR / "backend"))

from app.config import get_settings  # noqa: E402
from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402


def extract_host_port(item: Dict[str, Any], container_port: str) -> Optional[int]:
    bindings = (item.get("portBindings") or {}).get(container_port) or []
    if not bindings:
        return None
    try:
        return int(bindings[0].get("HostPort"))
    except (TypeError, ValueError, AttributeError):
        return None


def normalize_text(value: str) -> str:
    return "".join(ch for ch in value if ch in {"\n", "\r", "\t"} or ord(ch) >= 32)


def docker_request_json(base_url: str, path: str, *, method: str = "GET", payload: Optional[Dict[str, Any]] = None) -> Any:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(f"{base_url}{path}", data=data, headers=headers, method=method)
    with urlopen(request, timeout=10) as response:
        return json.loads(response.read().decode("utf-8"))


def docker_request_text(base_url: str, path: str, *, method: str = "GET", payload: Optional[Dict[str, Any]] = None) -> str:
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = Request(f"{base_url}{path}", data=data, headers=headers, method=method)
    with urlopen(request, timeout=10) as response:
        return normalize_text(response.read().decode("utf-8", "replace"))


def find_container(containers: List[Dict[str, Any]], name: str) -> Optional[Dict[str, Any]]:
    needle = f"/{name}"
    for item in containers:
        if needle in (item.get("Names") or []):
            return item
    return None


def probe_host_proxy(host_ip: str, api_port: Optional[int]) -> Dict[str, Any]:
    if not api_port:
        return {"ok": False, "status": "missing_port"}
    url = f"http://{host_ip}:{api_port}/proxy"
    started_at = time.perf_counter()
    try:
        response = requests.get(url, timeout=3)
        response.raise_for_status()
        latency = max(time.perf_counter() - started_at, 0.001)
        payload = response.json()
        return {
            "ok": True,
            "status": "ok",
            "latency_seconds": latency,
            "payload": payload,
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": "error",
            "error": str(exc),
        }


def probe_container_proxy(docker_base_url: str, container_id: str) -> Dict[str, Any]:
    try:
        exec_payload = docker_request_json(
            docker_base_url,
            f"/containers/{container_id}/exec",
            method="POST",
            payload={
                "AttachStdout": True,
                "AttachStderr": True,
                "Cmd": [
                    "sh",
                    "-c",
                    "toybox nc 127.0.0.1 9082 <<'EOF'\n"
                    "GET /proxy HTTP/1.0\r\n"
                    "Host: 127.0.0.1\r\n"
                    "\r\n"
                    "EOF",
                ],
            },
        )
        output = docker_request_text(
            docker_base_url,
            f"/exec/{exec_payload['Id']}/start",
            method="POST",
            payload={"Detach": False, "Tty": False},
        )
        http_index = output.find("HTTP/")
        if http_index >= 0:
            output = output[http_index:]
        header_sep = "\r\n\r\n" if "\r\n\r\n" in output else "\n\n"
        _, _, body = output.partition(header_sep)
        payload = json.loads(body.strip()) if body.strip().startswith("{") else None
        return {
            "ok": True,
            "status": "ok",
            "payload": payload,
        }
    except Exception as exc:
        return {
            "ok": False,
            "status": "error",
            "error": str(exc),
        }


def read_container_top(docker_base_url: str, container_id: str) -> Dict[str, Any]:
    try:
        top_payload = docker_request_json(docker_base_url, f"/containers/{container_id}/top")
        titles = top_payload.get("Titles") or []
        processes = top_payload.get("Processes") or []
        formatted = []
        for row in processes[:8]:
            if len(row) == len(titles):
                formatted.append(dict(zip(titles, row)))
        return {
            "ok": True,
            "processes": formatted,
        }
    except Exception as exc:
        return {
            "ok": False,
            "error": str(exc),
        }


async def collect_snapshot(indexes: List[int]) -> Dict[str, Any]:
    settings = get_settings()
    docker_base_url = f"{settings.MYT_HOST_API_URL.rstrip('/')}/docker"
    host_api = MoyuntengHostAPI(settings.MYT_HOST_API_URL)
    try:
        containers = docker_request_json(docker_base_url, "/containers/json?all=1")
        snapshot = {
            "timestamp": datetime.now().isoformat(),
            "indexes": [],
        }
        for index in indexes:
            payload = await host_api.list_android_clouds(index_num=index)
            items = host_api.extract_items(payload)
            index_row = {"index": index, "items": []}
            for item in items:
                name = str(item.get("name") or "")
                api_port = extract_host_port(item, "9082/tcp")
                adb_port = extract_host_port(item, "5555/tcp")
                container = find_container(containers, name)
                container_probe = None
                container_top = None
                if container and container.get("State") == "running":
                    container_probe = probe_container_proxy(docker_base_url, container["Id"])
                    container_top = read_container_top(docker_base_url, container["Id"])

                index_row["items"].append(
                    {
                        "name": name,
                        "host_status": item.get("status"),
                        "model": item.get("modelPath"),
                        "runtime_ip": item.get("ip"),
                        "api_port": api_port,
                        "adb_port": adb_port,
                        "host_proxy_probe": probe_host_proxy(settings.MYT_HOST_IP, api_port),
                        "docker_state": (container or {}).get("State"),
                        "docker_status": (container or {}).get("Status"),
                        "container_proxy_probe": container_probe,
                        "container_top": container_top,
                    }
                )
            snapshot["indexes"].append(index_row)
        return snapshot
    finally:
        await host_api.close()


def print_snapshot(snapshot: Dict[str, Any]) -> None:
    print(f"[{snapshot['timestamp']}] 1-4 号坑位云机健康概览", flush=True)
    for index_row in snapshot["indexes"]:
        print(f"坑位 {index_row['index']}:", flush=True)
        if not index_row["items"]:
            print("  - 空", flush=True)
            continue
        for item in index_row["items"]:
            print(
                "  - "
                f"{item['name']} | host={item['host_status']} | docker={item['docker_state'] or 'missing'} | "
                f"api={item['api_port']} | adb={item['adb_port']} | "
                f"host_proxy={item['host_proxy_probe']['status']} | "
                f"container_proxy={(item['container_proxy_probe'] or {}).get('status', 'skip')}",
                flush=True,
            )


async def main() -> int:
    parser = argparse.ArgumentParser(description="监控 1-4 号坑位小红书云机健康状态")
    parser.add_argument("--indexes", default="1,2,3,4", help="坑位列表，逗号分隔")
    parser.add_argument("--interval-seconds", type=int, default=30, help="轮询间隔")
    parser.add_argument("--iterations", type=int, default=1, help="轮询次数，0 表示持续运行")
    parser.add_argument("--log-file", default=None, help="JSONL 输出文件")
    args = parser.parse_args()

    indexes = [int(part.strip()) for part in args.indexes.split(",") if part.strip()]
    output_path = Path(args.log_file).expanduser().resolve() if args.log_file else None
    iteration = 0

    while True:
        iteration += 1
        snapshot = await collect_snapshot(indexes)
        print_snapshot(snapshot)
        if output_path:
            output_path.parent.mkdir(parents=True, exist_ok=True)
            with output_path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(snapshot, ensure_ascii=False) + "\n")

        if args.iterations and iteration >= args.iterations:
            return 0
        await asyncio.sleep(max(1, args.interval_seconds))


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
