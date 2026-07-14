#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, Tuple

ROOT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = ROOT_DIR / 'backend'
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from app.database import AsyncSessionLocal  # noqa: E402
from app.services.batch_nurture_service import BatchNurtureService  # noqa: E402


RUN_ROOT = ROOT_DIR / 'run-logs' / 'batch-nurture-cli'


def _now_label() -> str:
    return datetime.now().strftime('%Y%m%d_%H%M%S')


def _load_json(path: Path) -> Dict[str, Any]:
    payload = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(payload, dict):
        raise ValueError(f'配置文件必须是 JSON 对象: {path}')
    return payload


def _extract_batch_nurture_payload(payload: Dict[str, Any]) -> Tuple[str, Dict[str, Any]]:
    root_payload = dict(payload or {})
    nested_payload = root_payload.get('batch_nurture') if isinstance(root_payload.get('batch_nurture'), dict) else None
    config = dict(nested_payload or root_payload)

    account_ids = config.get('account_ids')
    if account_ids is None:
        account_ids = root_payload.get('account_ids')
    if account_ids is None:
        raise ValueError('批量养号已统一为 account_ids + search_tasks 配置；旧 scheduler 规则配置已废弃。')

    config['account_ids'] = list(account_ids or [])
    name = str(config.get('name') or root_payload.get('name') or 'xhs-batch-nurture').strip() or 'xhs-batch-nurture'
    return name, config


def _build_run_dir(name: str) -> Path:
    safe_name = ''.join(ch if ch.isalnum() or ch in {'-', '_'} else '-' for ch in name).strip('-_') or 'xhs-batch-nurture'
    run_dir = RUN_ROOT / f'{_now_label()}_{safe_name}'
    run_dir.mkdir(parents=True, exist_ok=True)
    return run_dir


async def _run_batch_from_config(config_path: Path, *, prepare_only: bool = False) -> Dict[str, Any]:
    raw_payload = _load_json(config_path)
    name, config = _extract_batch_nurture_payload(raw_payload)
    run_dir = _build_run_dir(name)
    (run_dir / 'config.snapshot.json').write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding='utf-8')

    async with AsyncSessionLocal() as session:
        service = BatchNurtureService(session)
        try:
            task_info = await service.create_batch_task(list(config.get('account_ids') or []), config, created_by='cli_batch_nurture')
            batch_id = str(task_info['batch_id'])
            if not prepare_only:
                await service.execute_batch_nurture(batch_id, config)
            status = await service.get_batch_task_status(batch_id)
            details = await service.get_batch_details(batch_id)
        finally:
            await service.close()

    result = {
        'name': name,
        'config_path': str(config_path),
        'run_dir': str(run_dir),
        'prepared_only': bool(prepare_only),
        'task_info': task_info,
        'status': status,
        'details': details,
    }
    (run_dir / 'result.json').write_text(
        json.dumps(result, ensure_ascii=False, indent=2, default=BatchNurtureService._json_default),
        encoding='utf-8',
    )
    return result


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description='批量养号统一入口：只走 BatchNurtureService -> xhs_nurture_runner -> xhs_nurture_flow')
    parser.add_argument(
        '--config',
        default=str(ROOT_DIR / 'configs' / 'xhs_nurture_scheduler_100.json'),
        help='批量养号 JSON 配置文件，要求使用 account_ids + search_tasks 结构',
    )
    parser.add_argument('--prepare-only', action='store_true', help='只创建批次并写入任务，不实际执行')
    return parser.parse_args()


async def _async_main() -> int:
    args = _parse_args()
    config_path = Path(str(args.config)).expanduser().resolve()
    if not config_path.exists():
        raise SystemExit(f'配置文件不存在: {config_path}')

    result = await _run_batch_from_config(config_path, prepare_only=bool(args.prepare_only))
    print(json.dumps(
        {
            'batch_id': (result.get('task_info') or {}).get('batch_id'),
            'prepared_only': result.get('prepared_only'),
            'status': (result.get('status') or {}).get('status'),
            'summary': (result.get('status') or {}).get('summary'),
            'run_dir': result.get('run_dir'),
        },
        ensure_ascii=False,
        indent=2,
    ))
    return 0


def main() -> int:
    return asyncio.run(_async_main())


if __name__ == '__main__':
    raise SystemExit(main())
