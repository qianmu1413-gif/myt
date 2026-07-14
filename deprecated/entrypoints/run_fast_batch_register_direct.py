#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR / "backend"))

from app.config import get_settings  # noqa: E402
from app.services.moyunteng_endpoint_resolver import resolve_device_host  # noqa: E402
from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402
from app.services.xhs_registration_pipeline import XHSRegistrationPipeline  # noqa: E402

HOST_API_URL = os.environ.get("MYT_HOST_API_URL", get_settings().MYT_HOST_API_URL)


def _extract_host_port(item: dict, container_port: str) -> int | None:
    bindings = (item.get("portBindings") or {}).get(container_port) or []
    if not bindings:
        return None
    try:
        return int(bindings[0].get("HostPort"))
    except Exception:
        return None


def _summarize_cloud(item: dict) -> dict:
    return {
        "id": item.get("id"),
        "name": item.get("name"),
        "status": item.get("status"),
        "indexNum": item.get("indexNum"),
        "runtime_ip": item.get("ip"),
        "modelPath": item.get("modelPath"),
        "apiPort": _extract_host_port(item, "3001/tcp") or _extract_host_port(item, "9082/tcp"),
        "adbPort": _extract_host_port(item, "5555/tcp"),
    }


async def _prepare_target(
    host_api: MoyuntengHostAPI,
    slot: int,
    target_model: str,
    ready_timeout: int,
) -> dict:
    payload = await host_api.list_android_clouds(index_num=slot)
    items = host_api.extract_items(payload)
    if not items:
        raise RuntimeError(f"坑位 {slot} 没有任何云机")

    items.sort(
        key=lambda item: (
            1 if str(item.get("status") or "").lower() == "running" else 0,
            1 if str(item.get("name") or "").strip().startswith("xhs-regbackup-slot") else 0,
            str(item.get("name") or ""),
        ),
        reverse=True,
    )
    selected = items[0]
    summary = _summarize_cloud(selected)
    if str(summary.get("status") or "").lower() != "running":
        start_result = await host_api.start_android_cloud(str(summary.get("name") or ""))
        if not host_api.is_success(start_result):
            raise RuntimeError(start_result.get("message") or start_result.get("error") or f"坑位 {slot} 启动失败")
        selected = await host_api.wait_for_cloud(str(summary.get("name") or ""), desired_status="running", timeout=ready_timeout)
        if not selected:
            raise RuntimeError(f"坑位 {slot} 启动后未进入 running")
        summary = _summarize_cloud(selected)

    host_ip = resolve_device_host(get_settings().MYT_HOST_IP, summary.get("apiPort") or summary.get("adbPort"))
    return {
        "device_name": summary.get("name"),
        "host_ip": host_ip or get_settings().MYT_HOST_IP,
        "runtime_ip": summary.get("runtime_ip"),
        "api_port": summary.get("apiPort"),
        "adb_port": summary.get("adbPort"),
        "api_version": "v3",
        "v3_bridged_mode": False,
        "target_model": target_model,
        "cloud": summary,
    }


def build_parser() -> argparse.ArgumentParser:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="批量注册（导入新云机 -> 注册）")
    parser.add_argument("--slots", default="1,2,3,4")
    parser.add_argument("--target-model", default=settings.MYT_XHS_TARGET_MODEL)
    parser.add_argument("--template-cloud-name", default=settings.MYT_XHS_TEMPLATE_CLOUD_NAME)
    parser.add_argument("--template-backup-file", default=settings.MYT_XHS_TEMPLATE_BACKUP_FILE)
    parser.add_argument("--fresh-cloud-mode", default=settings.MYT_XHS_FRESH_CLOUD_MODE)
    parser.add_argument("--sms-provider", default=settings.XHS_SMS_PROVIDER)
    parser.add_argument("--sms-country", default=settings.GRIZZLYSMS_COUNTRY or "portugal")
    parser.add_argument("--sms-wait-retries", type=int, default=settings.XHS_SMS_WAIT_RETRIES)
    parser.add_argument(
        "--sms-wait-timeout-seconds",
        type=int,
        default=int(os.environ.get("XHS_SMS_WAIT_TIMEOUT_SECONDS", "65")),
    )
    parser.add_argument("--max-used-phones", type=int, default=settings.XHS_MAX_USED_PHONES)
    parser.add_argument("--max-acquired-phones", type=int, default=settings.XHS_MAX_ACQUIRED_PHONES)
    parser.add_argument("--device-ready-timeout", type=int, default=180)
    parser.add_argument("--device-restart-attempts", type=int, default=1)
    parser.add_argument("--interactive", action="store_true")
    return parser


async def _run_slot(slot: int, args: argparse.Namespace, run_dir: Path) -> dict:
    log_file = run_dir / f"slot_{slot:02d}_registration.jsonl"
    started_at = time.time()
    last_stage = {"message": ""}

    async def event_callback(event: dict) -> None:
        if event.get("type") == "stage":
            message = str(event.get("message") or "").strip()
            if message and message != last_stage["message"]:
                last_stage["message"] = message
                print(
                    json.dumps(
                        {
                            "slot": slot,
                            "stage": message,
                            "progress": event.get("progress"),
                            "ts": event.get("ts"),
                        },
                        ensure_ascii=False,
                    ),
                    flush=True,
                )

    pipeline = XHSRegistrationPipeline(db=None, event_callback=event_callback)
    config = {
        "use_fresh_cloud": True,
        "target_index": slot,
        "cloud_name": f"batch-slot{slot}-{int(started_at)}",
        "fresh_cloud_mode": args.fresh_cloud_mode,
        "template_cloud_name": args.template_cloud_name,
        "template_backup_file": args.template_backup_file,
        "local_model": args.target_model,
        "registration_script": "optimized",
        "sms_provider": args.sms_provider,
        "sms_country": args.sms_country,
        "sms_wait_retries": args.sms_wait_retries,
        "sms_wait_timeout_seconds": args.sms_wait_timeout_seconds,
        "max_used_phones": args.max_used_phones,
        "max_acquired_phones": args.max_acquired_phones,
        "device_ready_timeout_seconds": args.device_ready_timeout,
        "device_restart_attempts": args.device_restart_attempts,
        "non_interactive": not args.interactive,
        "log_file_path": str(log_file),
    }
    result = await pipeline.run(config=config, device=None)
    duration = round(time.time() - started_at, 3)
    registration = result.get("registration") or {}
    summary = {
        "slot": slot,
        "success": bool(result.get("success")),
        "duration_seconds": duration,
        "device_name": (result.get("device") or {}).get("device_name"),
        "xhs_user_id": registration.get("xhs_user_id"),
        "nickname": registration.get("nickname"),
        "registration_phone": registration.get("registration_phone"),
        "sms_provider": registration.get("sms_provider"),
        "sms_country": registration.get("sms_country"),
        "used_phone_count": registration.get("used_phone_count"),
        "purchased_phone_count": registration.get("purchased_phone_count"),
        "error": result.get("error") or registration.get("error"),
        "log_file": str(log_file),
    }
    return {"result": result, "summary": summary}


async def main() -> None:
    args = build_parser().parse_args()
    slots = [int(part.strip()) for part in str(args.slots).split(",") if part.strip()]
    run_key = time.strftime("fast_batch_%Y%m%d_%H%M%S")
    run_dir = ROOT_DIR / "run-logs" / "fast-batch" / run_key
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / "batch_config.json").write_text(
        json.dumps(
            {
                "slots": slots,
                "target_model": args.target_model,
                "fresh_cloud_mode": args.fresh_cloud_mode,
                "template_cloud_name": args.template_cloud_name,
                "template_backup_file": args.template_backup_file,
                "sms_provider": args.sms_provider,
                "sms_country": args.sms_country,
                "sms_wait_retries": args.sms_wait_retries,
                "sms_wait_timeout_seconds": args.sms_wait_timeout_seconds,
                "max_used_phones": args.max_used_phones,
                "max_acquired_phones": args.max_acquired_phones,
                "device_ready_timeout": args.device_ready_timeout,
                "device_restart_attempts": args.device_restart_attempts,
                "interactive": args.interactive,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )

    outputs = await asyncio.gather(*[asyncio.create_task(_run_slot(slot, args, run_dir)) for slot in slots])
    summaries = [item["summary"] for item in outputs]
    (run_dir / "summary.json").write_text(json.dumps(summaries, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"run_dir": str(run_dir), "summaries": summaries}, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    asyncio.run(main())
