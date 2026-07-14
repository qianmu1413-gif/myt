#!/usr/bin/env python3
"""
根据小红书发布页链接，直接生成 xhs scheme 并在指定坑位云机上拉起小红书。

用途：
1. 去掉“扫码”动作
2. 直接把二维码里的 H5 发布页，转换成可拉起小红书的 scheme
3. 可选：自动点一下小红书底部“发布”按钮

示例：
  python3 /Users/qian/Downloads/魔云腾/launch_rednote_publish.py \
    --slot 7 \
    --page-url "https://www.myaibot.vip/rednote/publish/d053c551-ea7e-4aad-8463-7dce19c35f89"
"""

from __future__ import annotations

import argparse
import base64
import json
import random
import sqlite3
import string
import time
import urllib.parse
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

import requests
from adb_shell.adb_device import AdbDeviceTcp


ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "backend" / "moyunteng.db"
DEFAULT_UA = (
    "Mozilla/5.0 (Linux; Android 14; SM-S9260 Build/UKQ1.231108.001; wv) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/123.0.0.0 "
    "Mobile Safari/537.36 Via/5.9.0"
)


@dataclass
class SlotEndpoint:
    slot_id: int
    slot_name: str
    host_ip: str
    adb_port: int
    cloud_instance_id: Optional[int]


def _random_session_id(length: int = 10) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(random.choice(alphabet) for _ in range(length))


def _extract_note_id(page_url: str) -> str:
    parsed = urllib.parse.urlparse(page_url)
    parts = [part for part in parsed.path.split("/") if part]
    if len(parts) >= 3 and parts[-2] == "publish":
        return parts[-1]
    raise ValueError(f"无法从链接中识别 note id: {page_url}")


def _base_url(page_url: str) -> str:
    parsed = urllib.parse.urlparse(page_url)
    return f"{parsed.scheme}://{parsed.netloc}"


def fetch_note_and_auth(page_url: str, *, user_agent: str = DEFAULT_UA) -> tuple[dict, dict]:
    note_id = _extract_note_id(page_url)
    base_url = _base_url(page_url)
    headers = {"User-Agent": user_agent}

    note_resp = requests.get(
        f"{base_url}/api/rednote/{note_id}",
        headers=headers,
        timeout=20,
        verify=False,
    )
    note_resp.raise_for_status()
    note_payload = note_resp.json()
    if not note_payload.get("success"):
        raise RuntimeError(note_payload.get("message") or "获取 note 数据失败")

    auth_resp = requests.post(
        f"{base_url}/api/rednote/auth",
        headers={**headers, "Content-Type": "application/json"},
        json={"noteId": note_id},
        timeout=20,
        verify=False,
    )
    auth_resp.raise_for_status()
    auth_payload = auth_resp.json()
    if not auth_payload.get("success"):
        raise RuntimeError(auth_payload.get("message") or "获取 auth 数据失败")

    return note_payload["data"], auth_payload["data"]


def build_xhs_scheme(page_url: str, note: dict, auth: dict, *, user_agent: str = DEFAULT_UA) -> str:
    share_info = {
        "type": note["type"],
        "title": note.get("title") or "",
        "content": note.get("content") or "",
    }
    if note["type"] == "normal":
        share_info["images"] = note.get("images") or []
    elif note["type"] == "video":
        share_info["video"] = note.get("video")
        if note.get("cover"):
            share_info["cover"] = note["cover"]

    session_id = _random_session_id(10)
    payload = {
        **share_info,
        "sessionId": session_id,
        "pageUrl": page_url,
        "appPlatform": "Android",
        "userAgent": user_agent,
        "appKey": auth["appKey"],
    }
    encoded = base64.b64encode(
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).decode("utf-8")

    token_resp = requests.post(
        "https://edith.xiaohongshu.com/api/sns/v1/ext/check/token",
        headers={"Content-Type": "application/json", "User-Agent": user_agent},
        json={
            "app_key": auth["appKey"],
            "nonce": auth["nonce"],
            "timestamp": auth["timestamp"],
            "signature": auth["signature"],
            "data": encoded,
        },
        timeout=20,
        verify=False,
    )
    token_resp.raise_for_status()
    token_payload = token_resp.json()
    if not token_payload.get("success"):
        raise RuntimeError(token_payload.get("msg") or "获取 data_code 失败")

    share_code = token_payload["data"]["data_code"]
    return "xhsdiscover://js_share_sdk?" + urllib.parse.urlencode(
        {
            "share_code": share_code,
            "app_key": auth["appKey"],
            "session_id": session_id,
        }
    )


def resolve_slot_endpoint(slot_index: int, *, db_path: Path = DB_PATH) -> SlotEndpoint:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        row = conn.execute(
            """
            SELECT
              s.id AS slot_db_id,
              s.slot_name,
              s.host_ip,
              s.active_cloud_instance_id,
              ci.adb_port
            FROM slots s
            LEFT JOIN cloud_instances ci ON ci.id = s.active_cloud_instance_id
            WHERE s.index_num = ?
            """,
            (slot_index,),
        ).fetchone()
        if row is None:
            raise RuntimeError(f"坑位 {slot_index} 不存在")
        adb_port = row["adb_port"]
        if not adb_port:
            raise RuntimeError(f"坑位 {slot_index} 当前没有可用 adb 端口")
        return SlotEndpoint(
            slot_id=int(row["slot_db_id"]),
            slot_name=str(row["slot_name"] or f"坑位{slot_index}"),
            host_ip=str(row["host_ip"]),
            adb_port=int(adb_port),
            cloud_instance_id=int(row["active_cloud_instance_id"]) if row["active_cloud_instance_id"] else None,
        )
    finally:
        conn.close()


def _connect_device(host: str, port: int) -> AdbDeviceTcp:
    device = AdbDeviceTcp(host, port, default_transport_timeout_s=10.0)
    device.connect(rsa_keys=None, auth_timeout_s=0.1)
    return device


def _current_focus(device: AdbDeviceTcp) -> str:
    return device.shell('dumpsys window | grep -E "mCurrentFocus|mFocusedApp"')


def _tap_publish_button(device: AdbDeviceTcp) -> bool:
    xml = device.shell("uiautomator dump /sdcard/launch_rednote.xml >/dev/null 2>&1; cat /sdcard/launch_rednote.xml")
    marker = 'content-desc="发布"'
    idx = xml.find(marker)
    if idx == -1:
        return False
    bounds_start = xml.rfind('bounds="', 0, idx)
    if bounds_start == -1:
        return False
    bounds_end = xml.find('"', bounds_start + len('bounds="'))
    bounds = xml[bounds_start + len('bounds="'):bounds_end]
    left_top, right_bottom = bounds.split("][")
    x1, y1 = [int(v) for v in left_top.lstrip("[").split(",")]
    x2, y2 = [int(v) for v in right_bottom.rstrip("]").split(",")]
    cx = (x1 + x2) // 2
    cy = (y1 + y2) // 2
    device.shell(f"input tap {cx} {cy}")
    return True


def launch_scheme_to_slot(
    slot: SlotEndpoint,
    scheme: str,
    *,
    tap_publish: bool = False,
    force_stop_xhs: bool = True,
    wait_seconds: float = 2.5,
) -> dict:
    device = _connect_device(slot.host_ip, slot.adb_port)
    if force_stop_xhs:
        device.shell("am force-stop com.xingin.xhs")
        time.sleep(0.8)
    start_result = device.shell(
        f'am start -a android.intent.action.VIEW -d "{scheme}"'
    )
    time.sleep(wait_seconds)
    focus_after_launch = _current_focus(device)

    tapped = False
    if tap_publish:
        tapped = _tap_publish_button(device)
        time.sleep(1.5)

    focus_after_tap = _current_focus(device)
    return {
        "start_result": start_result.strip(),
        "focus_after_launch": focus_after_launch.strip(),
        "tapped_publish": tapped,
        "focus_after_tap": focus_after_tap.strip(),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="直接拉起小红书发布流程")
    parser.add_argument("--slot", type=int, required=True, help="坑位编号，例如 7")
    parser.add_argument("--page-url", required=True, help="二维码对应的小红书发布页链接")
    parser.add_argument("--tap-publish", action="store_true", help="拉起后自动点一次底部“发布”")
    parser.add_argument("--no-force-stop", action="store_true", help="启动前不强制关闭小红书")
    parser.add_argument("--user-agent", default=DEFAULT_UA, help="生成 share_code 时使用的 UA")
    args = parser.parse_args()

    note, auth = fetch_note_and_auth(args.page_url, user_agent=args.user_agent)
    scheme = build_xhs_scheme(args.page_url, note, auth, user_agent=args.user_agent)
    slot = resolve_slot_endpoint(args.slot)
    result = launch_scheme_to_slot(
        slot,
        scheme,
        tap_publish=args.tap_publish,
        force_stop_xhs=not args.no_force_stop,
    )

    output = {
        "success": True,
        "slot": {
            "index_num": args.slot,
            "slot_db_id": slot.slot_id,
            "slot_name": slot.slot_name,
            "host_ip": slot.host_ip,
            "adb_port": slot.adb_port,
            "cloud_instance_id": slot.cloud_instance_id,
        },
        "page_url": args.page_url,
        "note_id": _extract_note_id(args.page_url),
        "note_title": note.get("title"),
        "scheme": scheme,
        "launch": result,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
