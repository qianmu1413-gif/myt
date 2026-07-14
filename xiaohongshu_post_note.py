#!/usr/bin/env python3
"""
小红书发布图文笔记脚本（统一走已验证成功的发布链路）
================================================

该入口不再直接调用旧的 `xiaohongshu_mobile_common.publish_note`，
统一转调 `save_rednote_draft_slot7.py` / `xhs_note_publish_runner`。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
BACKEND_DIR = PROJECT_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services.xhs_note_publish_runner import (  # noqa: E402
    XHSNotePublishOptions,
    XHSNotePublishRuntime,
    run_note_publish,
)


def build_default_title(body: str) -> str:
    title = str(body or "").strip().splitlines()[0][:18].strip()
    return title or "日常记录"


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="小红书发布图文笔记（统一成功链路）")
    parser.add_argument("cloud_ip")
    parser.add_argument("adb_port", type=int)
    parser.add_argument("title_or_body")
    parser.add_argument("body", nargs="?")
    parser.add_argument("--mode", choices=["publish", "draft", "get-link"], default="publish")
    parser.add_argument("--topic", action="append", default=[])
    parser.add_argument("--image", action="append", default=[])
    parser.add_argument("--cover-image", default="")
    parser.add_argument(
        "--skip-environment-gate",
        action="store_true",
        help="外部环境预检已经通过时跳过发布前运行态修复",
    )
    return parser.parse_args()


async def _main() -> int:
    args = parse_args()
    if args.body is None:
        body = str(args.title_or_body)
        title = build_default_title(body)
    else:
        title = str(args.title_or_body)
        body = str(args.body)

    runtime = XHSNotePublishRuntime(
        host=str(args.cloud_ip),
        adb_port=int(args.adb_port),
        api_port=int(args.adb_port) + 1,
    )
    result = await run_note_publish(
        runtime,
        options=XHSNotePublishOptions(
            mode=str(args.mode),
            title=title,
            body=body,
            topics=tuple(args.topic or []),
            cover_image=str(args.cover_image or "") or None,
            image_paths=tuple(args.image or []),
            environment_gate=not bool(args.skip_environment_gate),
        ),
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("success") else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
