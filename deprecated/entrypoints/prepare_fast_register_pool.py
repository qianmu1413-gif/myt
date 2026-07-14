#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import time
from pathlib import Path
from typing import Any

from run_fast_batch_register_direct import HOST_API_URL, MoyuntengHostAPI, ROOT_DIR, _prepare_target

import sys

sys.path.insert(0, str(ROOT_DIR / 'backend'))
from app.services.xhs_registration_pipeline import XHSRegistrationPipeline  # noqa: E402


async def _prepare_slot(slot: int, args: argparse.Namespace, run_dir: Path, semaphore: asyncio.Semaphore) -> dict[str, Any]:
    async with semaphore:
        host_api = MoyuntengHostAPI(HOST_API_URL, timeout=max(args.ready_timeout, 180))
        try:
            target = await _prepare_target(host_api, slot, args.target_model, args.ready_timeout)
        finally:
            await host_api.close()

        log_file = run_dir / f'slot_{slot:02d}_prepare.jsonl'
        last_stage = {'message': ''}

        async def event_callback(event: dict[str, Any]) -> None:
            if event.get('type') == 'stage':
                message = str(event.get('message') or '').strip()
                if message and message != last_stage['message']:
                    last_stage['message'] = message
                    print(json.dumps({'slot': slot, 'stage': message, 'progress': event.get('progress'), 'ts': event.get('timestamp')}, ensure_ascii=False), flush=True)

        pipeline = XHSRegistrationPipeline(db=None, event_callback=event_callback)
        config = {
            'use_fresh_cloud': False,
            'local_model': args.target_model,
            'assign_proxy_before_register': True,
            'prepare_only': True,
            'stabilize_after_prepare': True,
            'reset_app_before_register': True,
            'reset_app_without_switch': True,
            'preclear_existing_device_before_prepare': True,
            'one_click_new_device_before_register': True,
            'single_switch_model_on_existing_device': True,
            'switch_model_before_one_click_on_existing_device': True,
            'switch_model_after_one_click_on_existing_device': True,
            'skip_switch_model_on_existing_device': False,
            'one_click_new_device_verify_timeout_seconds': 75,
            'one_click_new_device_verify_poll_seconds': 3,
            'proxy_provider': 'canghaiip',
            'proxy_target_country': ['中国'],
            'proxy_target_region': ['上海市', '江苏省', '浙江省'],
            'proxy_protocol': 'socks5',
            'proxy_validation_mode': 'light',
            'proxy_warmup_seconds': 3,
            'device_restart_attempts': 1,
            'device_ready_timeout_seconds': args.ready_timeout,
            'device_ready_check_interval_seconds': 5,
            'log_file_path': str(log_file),
            'canghaiip_order_ids': args.order_ids,
        }
        started_at = time.time()
        result = await pipeline.run(config=config, device=target)
        duration = round(time.time() - started_at, 3)
        summary = {
            'slot': slot,
            'success': bool(result.get('success')),
            'duration_seconds': duration,
            'device_name': (result.get('device') or {}).get('device_name') or target['device_name'],
            'selected_model': args.target_model,
            'proxy_public_ip': (result.get('proxy') or {}).get('public_ip') or (result.get('proxy') or {}).get('endpoint'),
            'proxy_location': (result.get('proxy') or {}).get('location'),
            'log_file': str(log_file),
            'error': result.get('error'),
        }
        return {'result': result, 'summary': summary, 'target': target}


async def main() -> None:
    parser = argparse.ArgumentParser(description='预热 1-7 槽位，单次切最终机型/清数据/命中指定地区代理')
    parser.add_argument('--slots', default='1,2,3,4,5,6,7')
    parser.add_argument('--target-model', default='SM-S721B_v9')
    parser.add_argument('--ready-timeout', type=int, default=180)
    parser.add_argument('--order-ids', default='1087598,1134191,1134192,1134193,1134194,1134195,1134196')
    parser.add_argument('--concurrency', type=int, default=2)
    args = parser.parse_args()
    args.order_ids = [int(part.strip()) for part in str(args.order_ids).split(',') if part.strip()]
    slots = [int(part.strip()) for part in str(args.slots).split(',') if part.strip()]

    run_key = time.strftime('ready_pool_%Y%m%d_%H%M%S')
    run_dir = ROOT_DIR / 'run-logs' / 'fast-batch' / run_key
    run_dir.mkdir(parents=True, exist_ok=True)
    semaphore = asyncio.Semaphore(max(1, int(args.concurrency)))

    tasks = [asyncio.create_task(_prepare_slot(slot, args, run_dir, semaphore)) for slot in slots]
    outputs = await asyncio.gather(*tasks)
    summaries = [item['summary'] for item in outputs]
    targets = [item['target'] for item in outputs if item['summary'].get('success')]
    (run_dir / 'summary.json').write_text(json.dumps(summaries, ensure_ascii=False, indent=2), encoding='utf-8')
    (run_dir / 'ready_targets.json').write_text(json.dumps(targets, ensure_ascii=False, indent=2), encoding='utf-8')
    latest = ROOT_DIR / 'run-logs' / 'fast-batch' / 'latest_ready_pool.json'
    latest.write_text(json.dumps({'run_dir': str(run_dir), 'summaries': summaries, 'targets': targets}, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'run_dir': str(run_dir), 'summaries': summaries}, ensure_ascii=False, indent=2), flush=True)


if __name__ == '__main__':
    asyncio.run(main())
