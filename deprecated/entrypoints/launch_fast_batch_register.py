#!/usr/bin/env python3
"""
极速批量注册启动器。

策略：
1. 批量任务统一走「导入新云机 -> 切机型 -> 注册」。
2. 不复用现有已注册云机，不走复制。
3. 由后端流水线负责 fresh cloud 导入。

适用场景：
- 需要完整保留导入母体环境数据
- 批量任务必须从导入开始
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

import requests


ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_API_BASE = os.environ.get("CTF_WEB_API_BASE", "http://127.0.0.1:8011")
DEFAULT_TEMPLATE_ID = int(os.environ.get("CTF_FAST_TEMPLATE_ID", "3"))


def _run(cmd: list[str]) -> None:
    completed = subprocess.run(cmd, cwd=ROOT_DIR, text=True)
    if completed.returncode != 0:
        raise SystemExit(completed.returncode)


def main() -> None:
    parser = argparse.ArgumentParser(description="预热池 + 并发注册 的极速批量注册入口")
    parser.add_argument("--api-base", default=DEFAULT_API_BASE)
    parser.add_argument("--template-id", type=int, default=DEFAULT_TEMPLATE_ID)
    parser.add_argument("--slots", default="1,2,3,4,5,6,7")
    parser.add_argument("--target-model", default="SM-S9260_v9")
    parser.add_argument("--template-cloud-name", default="95812029296")
    parser.add_argument("--backup-file", default="", help="固定完整备份包路径")
    parser.add_argument("--fresh-cloud-mode", default="import", choices=["copy", "import"])
    parser.add_argument("--name", default="7坑极速批量注册")
    parser.add_argument("--proxy-region", default="上海市,江苏省,浙江省")
    parser.add_argument("--device-ready-timeout-seconds", type=int, default=120)
    parser.add_argument("--device-restart-attempts", type=int, default=1)
    args = parser.parse_args()

    slots = [int(part.strip()) for part in args.slots.split(",") if part.strip()]
    cloud_count = len(slots)

    payload = {
        "name": args.name,
        "cloud_count": cloud_count,
        "config_override": {
            "batch": {
                "cloud_count": cloud_count,
                "run_concurrency": cloud_count,
            },
            "cloud": {
                "use_fresh_cloud": True,
                "target_slots": slots,
                "target_model": args.target_model,
                "force_model_update": True,
                "fresh_cloud_mode": args.fresh_cloud_mode,
                "template_cloud_name": args.template_cloud_name,
                "template_backup_file": args.backup_file,
            },
            "proxy": {
                "enabled": True,
                "provider": "benfuip",
                "region": args.proxy_region,
                "country": "中国",
                "city": "",
                "protocol": "socks5",
            },
            "registration": {
                "enabled": True,
                "registration_script": "optimized",
                "assign_proxy_before_register": True,
                "rename_cloud_to_xhs_user_id": True,
                "stop_cloud_after_success": True,
                "warn_on_unexpected_exit": True,
                "force_new_device_after_ready": False,
                "mock_mode": False,
                "prepare_only": False,
                "extra": {
                    "proxy_validation_mode": "light",
                    "proxy_warmup_seconds": 3,
                    "device_restart_attempts": args.device_restart_attempts,
                    "device_ready_timeout_seconds": args.device_ready_timeout_seconds,
                    "device_ready_check_interval_seconds": 5,
                    "reset_app_before_register": True,
                    "clear_data": True,
                },
            },
        },
    }

    resp = requests.post(
        f"{args.api_base}/api/v1/ctf-scenarios/templates/{args.template_id}/launch",
        json=payload,
        timeout=120,
    )
    resp.raise_for_status()
    print(resp.text)


if __name__ == "__main__":
    main()
