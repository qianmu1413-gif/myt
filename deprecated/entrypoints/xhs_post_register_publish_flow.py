#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import traceback
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

ROOT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = ROOT_DIR / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.xhs_persona_service import XHSPersonaService
from launch_rednote_publish import resolve_slot_endpoint
from xiaohongshu_mobile_common import connect_device, extract_profile_summary, log, start_xiaohongshu
from xiaohongshu_update_profile import run as update_profile_run


DEFAULT_TITLE = "这个小区路面都在卷，水景和名木表示不服"
DEFAULT_BODY = """今天散步发现小区路上多了好多花花贴纸，路边还摆了小花境。
问保安大叔，说是微更新，让春天更有仪式感。
我心想：约4万方山水园林已经够高配了，现在连路面都要抢风头？
好吧，我支持卷，请继续。"""
DEFAULT_TOPICS = [
    "建发朗云",
    "马年建骐骥",
    "建发房产",
    "苏州买房",
    "大平层",
    "朗云",
    "狮山买房",
    "豪宅",
    "马上好状态",
]
DEFAULT_IMAGE_PATHS = [
    Path("/Users/qian/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_1dn0oqsyqtc822_2e34/temp/RWTemp/2026-04/364b64cb-4dd4-4fde-bf03-fc9fadbac376/1.jpg"),
    Path("/Users/qian/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_1dn0oqsyqtc822_2e34/temp/RWTemp/2026-04/9d2dec06-0e55-4a86-89cb-dde81dd75552/2.jpg"),
    Path("/Users/qian/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_1dn0oqsyqtc822_2e34/temp/RWTemp/2026-04/91f2858b-5626-42e9-987a-914b201101c1/3.jpg"),
    Path("/Users/qian/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_1dn0oqsyqtc822_2e34/temp/RWTemp/2026-04/4b1853ec-5c7f-4414-b473-3797584113a7/4.jpg"),
    Path("/Users/qian/Library/Containers/com.tencent.xinWeChat/Data/Documents/xwechat_files/wxid_1dn0oqsyqtc822_2e34/temp/RWTemp/2026-04/f80bd4e8-559a-4a4b-bb91-a3a8401d7f68/5.jpg"),
]
RUN_ROOT = ROOT_DIR / "run-logs" / "post-register-publish"
SAVE_SCRIPT = ROOT_DIR / "save_rednote_draft_slot7.py"


@dataclass
class DeviceRuntime:
    host: str
    adb_port: int
    api_port: int
    slot: Optional[int] = None
    cloud_instance_id: Optional[int] = None
    slot_name: Optional[str] = None


def ensure_adb_path() -> None:
    current = os.environ.get("PATH", "")
    candidates = [
        "/opt/homebrew/bin",
        str(Path.home() / "Library/Android/sdk/platform-tools"),
        str(Path.home() / "Android/Sdk/platform-tools"),
        "/usr/local/bin",
    ]
    for candidate in candidates:
        if candidate and candidate not in current:
            current = f"{candidate}:{current}" if current else candidate
    os.environ["PATH"] = current


def normalize_topics(values: list[str]) -> list[str]:
    topics: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        if text.startswith("#"):
            text = text[1:].strip()
        if text and text not in topics:
            topics.append(text)
    return topics


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="注册成功后：25-28女号人设资料 + 发布小红书笔记 + 获取链接")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--slot", type=int, help="坑位编号，例如 7")
    target.add_argument("--device", help="设备地址，例如 192.168.2.125:30600")
    parser.add_argument("--device-ip", help="设备 IP，可与 --adb-port/--api-port 配合使用")
    parser.add_argument("--adb-port", type=int, help="ADB 端口，可与 --device-ip 配合使用")
    parser.add_argument("--api-port", type=int, help="安卓管理 API 端口，可与 --device-ip 配合使用")
    parser.add_argument("--gender", default="female")
    parser.add_argument("--age-range", default="25-28")
    parser.add_argument("--keyword-text", default="家居,园林,苏州,豪宅", help="昵称/头像风格辅助关键词")
    parser.add_argument("--title", default=DEFAULT_TITLE)
    parser.add_argument("--body", default=DEFAULT_BODY)
    parser.add_argument("--topic", action="append", help="单个话题，可重复传入；支持带 #")
    parser.add_argument("--image", action="append", help="图片路径，可重复传入；第一张为封面")
    return parser.parse_args()


def resolve_runtime(args: argparse.Namespace) -> DeviceRuntime:
    if args.device_ip and args.adb_port and args.api_port:
        return DeviceRuntime(host=str(args.device_ip), adb_port=int(args.adb_port), api_port=int(args.api_port))
    if args.device:
        if ":" not in args.device:
            raise ValueError("--device 必须是 ip:port 格式")
        host, adb_port = args.device.split(":", 1)
        adb_port_value = int(adb_port)
        return DeviceRuntime(host=host.strip(), adb_port=adb_port_value, api_port=adb_port_value + 1)
    if args.slot is not None:
        endpoint = resolve_slot_endpoint(int(args.slot))
        return DeviceRuntime(
            host=endpoint.host_ip,
            adb_port=int(endpoint.adb_port),
            api_port=int(endpoint.adb_port) + 1,
            slot=int(args.slot),
            cloud_instance_id=endpoint.cloud_instance_id,
            slot_name=endpoint.slot_name,
        )
    raise ValueError("请提供 --slot、--device，或 --device-ip + --adb-port + --api-port")


def collect_profile_with_retry(host: str, adb_port: int, *, attempts: int = 5, delay_seconds: float = 5.0) -> dict[str, Any]:
    ensure_adb_path()
    last_error: Optional[str] = None
    for index in range(1, attempts + 1):
        try:
            d, _ = connect_device(host, adb_port)
            start_xiaohongshu(d)
            profile = extract_profile_summary(d)
            nickname = str(profile.get("nickname") or "").strip()
            xhs_user_id = str(profile.get("xhs_user_id") or "").strip()
            if nickname and xhs_user_id:
                return profile
            last_error = f"资料不完整 nickname={nickname!r} xhs_user_id={xhs_user_id!r}"
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
        if index < attempts:
            time.sleep(delay_seconds)
    raise RuntimeError(last_error or "账号资料采集失败")


def relaunch_xhs(host: str, adb_port: int) -> None:
    ensure_adb_path()
    d, _ = connect_device(host, adb_port)
    start_xiaohongshu(d)
    time.sleep(2.0)


def generate_persona_assets(run_dir: Path, *, gender: str, age_range: str, keyword_text: str) -> dict[str, Any]:
    log("生成 25-28 女号风格昵称/头像（复用现有生成器）")
    persona = XHSPersonaService.generate_one_asset(
        run_dir / "persona",
        gender=gender,
        age_range=age_range,
        keyword_text=keyword_text,
    )
    return {
        "nickname": persona["nickname"],
        "avatar_path": persona["avatar_path"],
        "avatar_candidate": dict(persona.get("avatar_candidate") or {}),
    }


def run_publish(runtime: DeviceRuntime, *, title: str, body: str, topics: list[str], image_paths: list[Path]) -> dict[str, Any]:
    if not SAVE_SCRIPT.exists():
        raise FileNotFoundError(f"发布脚本不存在: {SAVE_SCRIPT}")
    command = [
        sys.executable,
        str(SAVE_SCRIPT),
        "--mode",
        "publish",
        "--host",
        runtime.host,
        "--adb-port",
        str(runtime.adb_port),
        "--api-port",
        str(runtime.api_port),
        "--title",
        title,
        "--body",
        body,
    ]
    for topic in topics:
        command.extend(["--topic", f"#{topic}"])
    for image_path in image_paths:
        command.extend(["--image", str(image_path)])
    log("开始发布笔记并获取发布链接")
    completed = subprocess.run(
        command,
        cwd=str(ROOT_DIR),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=480,
        check=False,
    )
    stdout_text = completed.stdout or ""
    if completed.returncode != 0:
        raise RuntimeError(stdout_text.strip() or f"发布脚本异常退出: {completed.returncode}")
    for line in reversed(stdout_text.splitlines()):
        text = str(line or "").strip()
        if not (text.startswith("{") and text.endswith("}")):
            continue
        try:
            parsed = json.loads(text)
        except Exception:
            continue
        if isinstance(parsed, dict) and parsed.get("success") is not None:
            parsed["stdout_excerpt"] = "\n".join(stdout_text.splitlines()[-40:])
            return parsed
    raise RuntimeError("发布脚本执行完成，但未解析到结果 JSON")


def main() -> int:
    args = parse_args()
    runtime = resolve_runtime(args)
    topics = normalize_topics(args.topic or DEFAULT_TOPICS)
    image_paths = [Path(item).expanduser().resolve() for item in (args.image or DEFAULT_IMAGE_PATHS)]
    for image_path in image_paths:
        if not image_path.exists():
            raise FileNotFoundError(f"图片不存在: {image_path}")

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "_post_register_publish"
    run_dir = RUN_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    try:
        initial_profile = collect_profile_with_retry(runtime.host, runtime.adb_port)
        persona = generate_persona_assets(
            run_dir,
            gender=str(args.gender),
            age_range=str(args.age_range),
            keyword_text=str(args.keyword_text),
        )

        relaunch_xhs(runtime.host, runtime.adb_port)
        profile_result = update_profile_run(
            cloud_ip=runtime.host,
            adb_port=str(runtime.adb_port),
            nickname=str(persona["nickname"]),
            avatar_path=Path(persona["avatar_path"]),
            remote_album_dir="/sdcard/DCIM/Camera",
            skip_avatar=False,
            skip_nickname=False,
        )
        if not bool(profile_result.get("success")):
            raise RuntimeError(str(profile_result.get("error") or "资料更新失败"))

        updated_profile = collect_profile_with_retry(runtime.host, runtime.adb_port)
        relaunch_xhs(runtime.host, runtime.adb_port)
        publish_result = run_publish(
            runtime,
            title=str(args.title),
            body=str(args.body),
            topics=topics,
            image_paths=image_paths,
        )

        result = {
            "success": True,
            "run_id": run_id,
            "run_dir": str(run_dir),
            "runtime": asdict(runtime),
            "initial_profile": initial_profile,
            "persona": {
                "nickname": persona["nickname"],
                "avatar_path": str(persona["avatar_path"]),
                "avatar_candidate": persona["avatar_candidate"],
            },
            "updated_profile": updated_profile,
            "publish": publish_result,
            "published_link": publish_result.get("note_link"),
            "content": {
                "title": str(args.title),
                "body": str(args.body),
                "topics": topics,
                "image_paths": [str(path) for path in image_paths],
            },
        }
        (run_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except Exception as exc:  # noqa: BLE001
        failure = {
            "success": False,
            "run_id": run_id,
            "run_dir": str(run_dir),
            "runtime": asdict(runtime),
            "error": str(exc),
            "traceback": traceback.format_exc(),
        }
        (run_dir / "result.json").write_text(json.dumps(failure, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(failure, ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
