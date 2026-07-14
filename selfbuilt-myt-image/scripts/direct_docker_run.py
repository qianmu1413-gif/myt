#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import requests


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DOCKER_API_URL = "http://192.168.2.156:8000/docker"
DEFAULT_IMAGE = "local/myt-dobox:selfbuilt-a16-official-v3-latest"
DEFAULT_DNS = ["223.5.5.5", "119.29.29.29"]


def request_json(method: str, url: str, **kwargs: Any) -> dict[str, Any]:
    response = requests.request(method, url, timeout=kwargs.pop("timeout", 30), **kwargs)
    if response.status_code == 204:
        return {}
    try:
        payload = response.json()
    except ValueError:
        payload = {"raw": response.text}
    if response.status_code >= 400:
        raise RuntimeError(json.dumps({"status": response.status_code, "payload": payload}, ensure_ascii=False))
    if isinstance(payload, dict):
        return payload
    return {"data": payload}


def docker_get(api_url: str, path: str, **kwargs: Any) -> dict[str, Any]:
    return request_json("GET", f"{api_url}{path}", **kwargs)


def docker_post(api_url: str, path: str, **kwargs: Any) -> dict[str, Any]:
    return request_json("POST", f"{api_url}{path}", **kwargs)


def docker_delete(api_url: str, path: str, **kwargs: Any) -> dict[str, Any]:
    return request_json("DELETE", f"{api_url}{path}", **kwargs)


def host_from_url(api_url: str) -> str:
    host = urlparse(api_url).hostname
    if not host:
        raise RuntimeError(f"无法从 Docker API 地址解析主机: {api_url}")
    return host


def container_by_name(api_url: str, name: str) -> dict[str, Any] | None:
    filters = quote(json.dumps({"name": [name]}))
    payload = requests.get(f"{api_url}/containers/json?all=1&filters={filters}", timeout=20)
    payload.raise_for_status()
    for item in payload.json():
        names = [value.lstrip("/") for value in item.get("Names") or []]
        if name in names:
            return item
    return None


def make_ports(base_port: int, profile: str) -> dict[str, list[dict[str, str]]]:
    if profile == "a14-dataonly":
        mapping = {
            "5555/tcp": base_port,
            "9082/tcp": base_port + 1,
        }
    else:
        mapping = {
        "5555/tcp": base_port,
        "9082/tcp": base_port + 1,
        "9083/tcp": base_port + 2,
        "10000/tcp": base_port + 3,
        "10001/udp": base_port + 4,
        "10006/tcp": base_port + 5,
        "10007/udp": base_port + 6,
        "10008/tcp": base_port + 7,
        "10008/udp": base_port + 8,
        }
    return {
        container_port: [{"HostIp": "0.0.0.0", "HostPort": str(host_port)}]
        for container_port, host_port in mapping.items()
    }


def make_devices(binder_start: int) -> list[dict[str, str]]:
    paths = [
        (f"/dev/binder{binder_start}", "/dev/binder"),
        (f"/dev/binder{binder_start + 1}", "/dev/hwbinder"),
        (f"/dev/binder{binder_start + 2}", "/dev/vndbinder"),
        ("/dev/dri", "/dev/dri"),
        ("/dev/mpp_service", "/dev/mpp_service"),
        ("/dev/fuse", "/dev/fuse"),
        ("/dev/dma_heap/cma", "/dev/dma_heap/cma"),
        ("/dev/dma_heap/cma-uncached", "/dev/dma_heap/cma-uncached"),
        ("/dev/dma_heap/system", "/dev/dma_heap/system"),
        ("/dev/dma_heap/system-dma32", "/dev/dma_heap/system-dma32"),
        ("/dev/dma_heap/system-uncached-dma32", "/dev/dma_heap/system-uncached-dma32"),
        ("/dev/dma_heap/system-uncached", "/dev/dma_heap/system-uncached"),
        ("/dev/ashmem", "/dev/ashmem"),
        ("/dev/mali0", "/dev/mali0"),
        ("/dev/tee0", "/dev/tee0"),
        ("/dev/teepriv0", "/dev/teepriv0"),
        ("/dev/input/event0", "/dev/input/event0"),
    ]
    return [
        {"PathOnHost": host, "PathInContainer": target, "CgroupPermissions": "rwm"}
        for host, target in paths
    ]


def create_payload(args: argparse.Namespace) -> dict[str, Any]:
    ports = make_ports(args.base_port, args.profile)
    data_dir = args.data_dir or f"/mmc/data/{args.name}"
    if args.profile == "a14-dataonly":
        env = [
            "MYT_AGENT_ADDR=0.0.0.0:9082",
            f"MYT_AGENT_TOKEN={args.agent_token}",
        ]
    else:
        env = [
            "MYT_DATA_MODE=none",
            "MYT_MOUNT_USERDATA_IMG=0",
            "MYT_PREINIT_STATE_DIR=1",
            "MYT_PREINIT_AGENT=1",
            "MYT_PREINIT_STORAGE_KEEPER=1",
            "MYT_PREINIT_PREPARE_STORAGE=1",
            "MYT_AGENT_ADDR=0.0.0.0:9082",
            "MYT_AGENT_STATE_DIR=/data/local/tmp/myt-agent-state",
        ]
    return {
        "Image": args.image,
        "Hostname": args.hostname,
        "Labels": {
            "owner": "codex",
            "mode": "direct-docker-no-myt-android",
            "codex.test": f"direct-{args.profile}",
            "created": datetime.now().strftime("%Y%m%d%H%M%S"),
        },
        "Env": env,
        "ExposedPorts": {container_port: {} for container_port in ports},
        "HostConfig": {
            "Binds": [f"{data_dir}:/data:rslave", "/dev/net/tun:/dev/tun"],
            "PortBindings": ports,
            "NetworkMode": "bridge",
            "Privileged": True,
            "CgroupnsMode": "host",
            "SecurityOpt": ["seccomp=unconfined", "label=disable"],
            "Devices": make_devices(args.binder_start),
            "DeviceCgroupRules": ["c 10:* rmw", "b 253:* rmw", "b 7:* rmw"],
            "Dns": args.dns,
            "LogConfig": {"Type": "json-file", "Config": {"max-size": "5m", "max-file": "2"}},
            "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0},
        },
    }


def run_cmd(command: list[str], *, timeout: int = 30) -> subprocess.CompletedProcess[str]:
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=False)


def wait_for_adb(serial: str, timeout_seconds: int) -> dict[str, str]:
    deadline = time.time() + timeout_seconds
    last: dict[str, str] = {}
    while time.time() < deadline:
        run_cmd(["adb", "connect", serial], timeout=15)
        state = run_cmd(["adb", "-s", serial, "get-state"], timeout=15)
        boot = run_cmd(["adb", "-s", serial, "shell", "getprop sys.boot_completed"], timeout=15)
        release = run_cmd(["adb", "-s", serial, "shell", "getprop ro.build.version.release"], timeout=15)
        model = run_cmd(["adb", "-s", serial, "shell", "getprop ro.product.model"], timeout=15)
        last = {
            "state": state.stdout.strip() or state.stderr.strip(),
            "boot_completed": boot.stdout.strip(),
            "android": release.stdout.strip(),
            "model": model.stdout.strip(),
        }
        if last["state"] == "device" and last["boot_completed"] == "1":
            return last
        time.sleep(3)
    raise RuntimeError(f"ADB 未在超时时间内 ready: {last}")


def save_screenshot(serial: str, output_dir: Path) -> str | None:
    output_dir.mkdir(parents=True, exist_ok=True)
    path = output_dir / "screen.png"
    with path.open("wb") as file:
        result = subprocess.run(["adb", "-s", serial, "exec-out", "screencap", "-p"], stdout=file, stderr=subprocess.PIPE, timeout=30, check=False)
    if result.returncode != 0 or path.stat().st_size == 0:
        return None
    return str(path)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="不经过魔云腾 /android，直接在 RK3588 Docker 上启动自建 Android 16 V3 派生镜像。")
    parser.add_argument("--docker-api-url", default=DEFAULT_DOCKER_API_URL)
    parser.add_argument("--image", default=DEFAULT_IMAGE)
    parser.add_argument("--name", default=f"codex-direct-myt-dobox-a16-v3-{datetime.now().strftime('%Y%m%d-%H%M%S')}")
    parser.add_argument("--hostname", default="codex-direct-myt-dobox-a16-v3")
    parser.add_argument("--base-port", type=int, default=31580, help="ADB 使用 base-port，agent 使用 base-port+1")
    parser.add_argument("--binder-start", type=int, default=31)
    parser.add_argument("--data-dir", default="", help="宿主机 /data 挂载目录，默认 /mmc/data/<name>")
    parser.add_argument("--dns", nargs="+", default=DEFAULT_DNS)
    parser.add_argument("--profile", choices=["legacy", "a14-dataonly"], default="legacy")
    parser.add_argument("--agent-token-file", default="", help="a14-dataonly 必填；不存在时创建 0600 随机 token 文件")
    parser.add_argument("--replace", action="store_true", help="同名容器存在时停止并删除它")
    parser.add_argument(
        "--replace-dedicated-probe",
        action="store_true",
        help="a14-dataonly 替换专用 probe 时必须额外确认；会先校验名称和安全标签",
    )
    parser.add_argument("--allow-redroid-no-ril", action="store_true", help="显式允许启动 Redroid/no-RIL 实验底座；验证码/发布测试不要使用")
    parser.add_argument("--no-wait", action="store_true", help="只创建并启动，不等待 ADB boot")
    parser.add_argument("--wait-timeout", type=int, default=180)
    parser.add_argument("--out", default="", help="保存 inspect/screenshot 的目录")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    args.agent_token = ""
    if args.profile == "a14-dataonly":
        if not args.agent_token_file:
            raise SystemExit("a14-dataonly 必须提供 --agent-token-file，agent 不允许无鉴权运行。")
        token_path = Path(args.agent_token_file).expanduser().resolve()
        token_path.parent.mkdir(parents=True, exist_ok=True)
        if token_path.exists():
            args.agent_token = token_path.read_text(encoding="utf-8").strip()
        else:
            args.agent_token = secrets.token_urlsafe(48)
            token_path.write_text(args.agent_token + "\n", encoding="utf-8")
            os.chmod(token_path, 0o600)
        if len(args.agent_token) < 32:
            raise SystemExit("agent token 至少需要 32 个字符。")
    image_name = (args.image or "").lower()
    if "redroid" in image_name and not args.allow_redroid_no_ril:
        raise SystemExit(
            "拒绝启动 Redroid/no-RIL 镜像：这类底座缺 Telephony/RIL/Mobile 网络，"
            "验证码测试会复现 ETHERNET/no subscription 失败。"
            "请改用官方 V3 派生镜像，例如 local/myt-dobox:selfbuilt-a16-official-v3-latest。"
        )
    api_url = args.docker_api_url.rstrip("/")
    existing = container_by_name(api_url, args.name)
    if existing and not args.replace:
        raise SystemExit(f"容器已存在: {args.name}。如需重建，请显式加 --replace。")
    if existing and args.replace:
        if args.profile == "a14-dataonly":
            labels = existing.get("Labels") or {}
            if not args.replace_dedicated_probe:
                raise SystemExit("a14-dataonly 替换必须额外提供 --replace-dedicated-probe。")
            if not args.name.startswith("codex-") or "T000" in args.name:
                raise SystemExit(f"拒绝替换非专用 probe 名称: {args.name}")
            if labels.get("mode") != "direct-docker-no-myt-android":
                raise SystemExit("拒绝替换：现有容器缺少 direct-docker-no-myt-android 标签。")
            if labels.get("com.moyunteng.build-class") != "compatibility-probe":
                raise SystemExit("拒绝替换：现有容器不是 compatibility-probe。")
        cid = existing["Id"]
        docker_post(api_url, f"/containers/{cid}/stop?t=5", timeout=20)
        docker_delete(api_url, f"/containers/{cid}?v=1&force=1", timeout=30)

    created = docker_post(
        api_url,
        f"/containers/create?name={args.name}",
        json=create_payload(args),
        timeout=30,
    )
    cid = created["Id"]
    docker_post(api_url, f"/containers/{cid}/start", timeout=30)
    inspect = docker_get(api_url, f"/containers/{cid}/json", timeout=20)

    host = host_from_url(api_url)
    serial = f"{host}:{args.base_port}"
    output_dir = Path(args.out) if args.out else PROJECT_ROOT / "run-logs" / "selfbuilt-myt-image" / args.name
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "inspect.json").write_text(json.dumps(inspect, ensure_ascii=False, indent=2), encoding="utf-8")

    adb_state: dict[str, str] | None = None
    screenshot: str | None = None
    if not args.no_wait:
        adb_state = wait_for_adb(serial, args.wait_timeout)
        screenshot = save_screenshot(serial, output_dir)

    result = {
        "success": True,
        "name": args.name,
        "container_id": cid,
        "image": args.image,
        "serial": serial,
        "agent_url": f"http://{host}:{args.base_port + 1}",
        "agent_token_file": str(Path(args.agent_token_file).expanduser().resolve()) if args.agent_token_file else None,
        "state": inspect.get("State"),
        "adb": adb_state,
        "screenshot": screenshot,
        "output_dir": str(output_dir),
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
