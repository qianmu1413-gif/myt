#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path

DEFAULT_PATH = Path('/Users/qian/Downloads/魔云腾/run-logs/scheduler/latest_run.json')
FINAL_STATES = {'success', 'failed_final'}


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding='utf-8'))


def fmt_time(value: str) -> str:
    if not value:
        return '-'
    try:
        dt = datetime.fromisoformat(value)
        return dt.strftime('%m-%d %H:%M:%S')
    except Exception:
        return value


def read_last_event(log_path: str) -> str:
    path = Path(str(log_path or '').strip())
    if not path.exists() or not path.is_file():
        return ''
    try:
        lines = path.read_text(encoding='utf-8').splitlines()
    except Exception:
        return ''
    for raw in reversed(lines):
        raw = raw.strip()
        if not raw:
            continue
        try:
            payload = json.loads(raw)
        except Exception:
            continue
        message = str(payload.get('message') or '').strip()
        progress = payload.get('progress')
        event_type = str(payload.get('type') or '').strip()
        if message:
            if progress not in (None, ''):
                return f'{event_type or "event"} {progress}% {message}'
            return f'{event_type or "event"} {message}'
    return ''


def render(summary: dict) -> str:
    counts = summary.get('counts') or {}
    jobs = list(summary.get('jobs') or [])
    slots = list(summary.get('slots') or [])
    lines: list[str] = []
    lines.append(f"run_id: {summary.get('run_id') or '-'}")
    lines.append(f"run_dir: {summary.get('run_dir') or '-'}")
    lines.append(f"updated_at: {summary.get('updated_at') or '-'}")
    lines.append(
        "counts: "
        + " ".join(
            f"{key}={counts.get(key, 0)}"
            for key in ['pending', 'preparing', 'running', 'captcha_jshook', 'waiting_sms', 'retry_wait', 'success', 'failed_final']
        )
    )
    lines.append(
        f"active_slots={summary.get('active_slots', 0)} eta_seconds={summary.get('eta_seconds')} "
        f"profile_success={((summary.get('profile_counts') or {}).get('success', 0))} "
        f"profile_failed={((summary.get('profile_counts') or {}).get('failed', 0))}"
    )
    lines.append('')
    lines.append('slots:')
    for slot in slots:
        lines.append(
            f"  slot={slot.get('slot')} state={slot.get('state')} configured_order={slot.get('configured_order_id')} "
            f"leased_order={slot.get('leased_order_id')} running_job={slot.get('running_job_id') or '-'} "
            f"ok={slot.get('success_count', 0)} fail={slot.get('failure_count', 0)}"
        )
    lines.append('')
    lines.append('jobs:')
    for job in jobs:
        last_event = read_last_event(job.get('log_file') or '')
        lines.append(
            f"  job={job.get('job_id')} seq={job.get('seq')} state={job.get('state')} slot={job.get('slot')} "
            f"attempt={job.get('attempt')} phone={job.get('registration_phone') or '-'} "
            f"uid={job.get('xhs_user_id') or '-'} nick={job.get('nickname') or job.get('profile_nickname') or '-'} "
            f"ip={job.get('proxy_public_ip') or '-'} start={fmt_time(job.get('started_at') or '')} end={fmt_time(job.get('finished_at') or '')}"
        )
        if last_event:
            lines.append(f"    live={last_event}")
        if job.get('error'):
            lines.append(f"    error={job.get('error')}")
    return '\n'.join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description='Watch XHS batch scheduler summary in real time')
    parser.add_argument('--path', default=str(DEFAULT_PATH), help='summary.json or latest_run.json path')
    parser.add_argument('--interval', type=float, default=2.0, help='refresh interval seconds')
    parser.add_argument('--once', action='store_true', help='print once and exit')
    args = parser.parse_args()

    path = Path(args.path).expanduser().resolve()
    last_mtime = None
    while True:
        if not path.exists():
            print(f'[waiting] summary not found: {path}', flush=True)
        else:
            try:
                mtime = path.stat().st_mtime
                if args.once or mtime != last_mtime:
                    summary = load_json(path)
                    if not args.once:
                        os.system('clear')
                    print(render(summary), flush=True)
                    last_mtime = mtime
            except Exception as exc:
                print(f'[error] {exc}', file=sys.stderr, flush=True)
        if args.once:
            return 0
        time.sleep(max(args.interval, 0.5))


if __name__ == '__main__':
    raise SystemExit(main())
