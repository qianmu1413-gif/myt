#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

from app.database import AsyncSessionLocal  # noqa: E402
from app.models.ctf_scenario import CTFScenarioTemplate  # noqa: E402
from app.services.ctf_scenario_service import CTFScenarioService  # noqa: E402
from sqlalchemy import select  # noqa: E402


def build_config(args: argparse.Namespace) -> dict:
    fixture_dirs = [str(Path(item).expanduser().resolve()) for item in (args.mock_fixture_dir or []) if str(item).strip()]
    return {
        "site_guard": {
            "verification_mode": "assume_local_redirect",
            "expected_ip": "192.168.2.1",
            "target_domains": ["www.xiaohongshu.com", "edith.xiaohongshu.com", "dev.moyunteng.com"],
            "jshook_command": args.jshook_command,
        },
        "batch": {
            "cloud_count": args.cloud_count,
            "run_concurrency": args.run_concurrency,
        },
        "cloud": {
            "use_fresh_cloud": True,
            "cloud_name_prefix": args.cloud_name_prefix,
            "target_model": args.target_model,
            "force_model_update": True,
            "target_slots": args.target_slots,
            "index_scan_start": 1,
            "index_scan_end": 7,
        },
        "sms": {
            "provider": "mock",
            "region": None,
            "country": None,
            "max_phone_attempts": 1,
            "attempts_per_phone": 1,
        },
        "proxy": {
            "enabled": False,
            "provider": "mock",
            "region": None,
            "country": None,
            "city": None,
            "protocol": "socks5",
        },
        "registration": {
            "enabled": True,
            "registration_script": "mock",
            "jshook_required": True,
            "assign_proxy_before_register": False,
            "rename_cloud_to_xhs_user_id": True,
            "stop_cloud_after_success": False,
            "warn_on_unexpected_exit": True,
            "force_new_device_after_ready": False,
            "mock_mode": True,
            "mock_profile": args.mock_profile,
            "mock_limit": args.mock_limit,
            "mock_fixture_dirs": fixture_dirs,
            "prepare_only": False,
            "extra": {},
        },
        "profile": {
            "rename_mode": "keep",
            "custom_name": None,
            "enable_avatar": False,
            "avatar_source": None,
        },
        "nurturing_mode": "disabled",
        "specified_nurture": {
            "enabled": False,
            "total_minutes": 1,
            "search_plans": [],
            "enable_like": False,
            "enable_collect": False,
            "enable_comment": False,
        },
        "random_nurture": {
            "enabled": False,
            "total_minutes": 1,
            "keyword_pool": [],
            "like_rate_min": 0,
            "like_rate_max": 0,
            "collect_rate_min": 0,
            "collect_rate_max": 0,
        },
        "randomization": {
            "min_dwell_seconds": 1.0,
            "max_dwell_seconds": 2.0,
            "min_note_swipes": 0,
            "max_note_swipes": 1,
            "max_consecutive_no_match_scrolls": 1,
        },
    }


async def main() -> int:
    parser = argparse.ArgumentParser(description="本地 192.168.2.1 mock 批量压测")
    parser.add_argument("--name", default="本地压测模板")
    parser.add_argument("--description", default="仅针对本地 192.168.2.1 靶场的 mock 注册链路做并发压测。")
    parser.add_argument("--cloud-count", type=int, default=3)
    parser.add_argument("--run-concurrency", type=int, default=3)
    parser.add_argument("--cloud-name-prefix", default="mock-load")
    parser.add_argument("--target-model", default="SM-S721B_v9")
    parser.add_argument("--target-slots", type=lambda s: [int(item) for item in str(s).split(",") if item.strip()], default=[1, 2, 3])
    parser.add_argument("--mock-profile", default="fixtures_only", choices=["success", "captcha_retry_then_success", "captcha_failure", "fixtures_only"])
    parser.add_argument("--mock-limit", type=int, default=12)
    parser.add_argument("--mock-fixture-dir", action="append", default=None)
    parser.add_argument("--jshook-command", default=str(ROOT / "xhs_captcha_jshook.py"))
    args = parser.parse_args()

    if args.jshook_command == str(ROOT / "xhs_captcha_jshook.py"):
        args.jshook_command = f"python3 {args.jshook_command}"

    config = build_config(args)

    async with AsyncSessionLocal() as db:
        existing_template = (
            await db.execute(select(CTFScenarioTemplate).where(CTFScenarioTemplate.name == args.name).limit(1))
        ).scalars().first()
        if existing_template is not None:
            template = await CTFScenarioService.update_template(
                db,
                int(existing_template.id),
                {
                    "name": args.name,
                    "description": args.description,
                    "status": "active",
                    "config": config,
                },
            )
        else:
            template = await CTFScenarioService.create_template(
                db,
                {
                    "name": args.name,
                    "description": args.description,
                    "status": "active",
                    "config": config,
                },
            )
        run = await CTFScenarioService.launch_template(
            db,
            int(template["id"]),
            name=f"{args.name} · CLI",
            cloud_count=args.cloud_count,
            config_override=config,
        )
        run_id = int(run["id"])

    while True:
        async with AsyncSessionLocal() as db:
            current = await CTFScenarioService.get_run(db, run_id)
        if not current:
            print(json.dumps({"success": False, "error": "run not found"}, ensure_ascii=False))
            return 1
        if current["status"] in {"completed", "completed_with_errors", "failed", "canceled"}:
            print(json.dumps(current, ensure_ascii=False, indent=2))
            return 0 if current["status"] in {"completed", "completed_with_errors"} else 1
        await asyncio.sleep(1.5)


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
