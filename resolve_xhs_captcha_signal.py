#!/usr/bin/env python3
"""
写入人工验证码处理信号文件，供批量/非交互注册流程恢复执行。

示例：
    python3 resolve_xhs_captcha_signal.py /path/to/manual_signal.json --status done
    python3 resolve_xhs_captcha_signal.py /path/to/manual_signal.json --status failed --note "无法通过验证"
"""

from __future__ import annotations

import argparse
import json
from datetime import datetime, timezone
from pathlib import Path


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="写入小红书验证码人工处理信号文件")
    parser.add_argument("signal_file", help="脚本日志中输出的 manual signal JSON 路径")
    parser.add_argument("--status", default="done", choices=["done", "failed", "cancelled"], help="人工处理结果")
    parser.add_argument("--note", default=None, help="可选备注")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    signal_path = Path(args.signal_file).expanduser().resolve()
    signal_path.parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "status": args.status,
        "updated_at": _now_iso(),
        "note": args.note,
    }
    signal_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"success": True, "signal_file": str(signal_path), "payload": payload}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
