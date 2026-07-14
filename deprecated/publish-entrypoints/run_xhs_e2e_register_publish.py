#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
from datetime import datetime
import shlex
import subprocess
import sys
from pathlib import Path
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent
SCHEDULER_SCRIPT = ROOT_DIR / "xhs_batch_scheduler.py"
DEFAULT_CONFIG = ROOT_DIR / "configs" / "xhs_full_register_publish_slot1_one.json"
RUN_ROOT = ROOT_DIR / "run-logs" / "e2e-configs"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="用现有成功配置测试注册 + 发笔记整套流程")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="调度配置 JSON，默认使用现成成功的 e2e 配置")
    parser.add_argument("--title", default=None, help="发布标题")
    parser.add_argument("--body", default=None, help="发布正文")
    parser.add_argument("--topic", action="append", default=None, help="发布话题，可重复传入")
    parser.add_argument("--image", action="append", default=None, help="发布图片，可重复传入")
    parser.add_argument("--cover-image", default=None, help="封面图，默认使用第一张图片")
    parser.add_argument("--publish-timeout-seconds", type=int, default=None, help="发布超时时间")
    parser.add_argument("--wait-after-register-seconds", type=float, default=None, help="注册后等待再发布")
    parser.add_argument("--total-jobs", type=int, default=None, help="可选：覆盖本次任务数")
    parser.add_argument("--slots", default="", help="可选：覆盖本次坑位，逗号分隔")
    parser.add_argument("--init-only", action="store_true", help="只生成计划与快照，不真正执行")
    return parser


def _normalize_topics(values: list[str] | None) -> list[str]:
    topics: list[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if not text:
            continue
        if text.startswith("#"):
            text = text[1:].strip()
        if text and text not in topics:
            topics.append(text)
    return topics


def _resolve_image_paths(values: list[str] | None) -> list[Path]:
    ordered: list[Path] = []
    seen: set[str] = set()
    for value in values or []:
        path = Path(str(value)).expanduser().resolve()
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        ordered.append(path)
    return ordered


def _build_merged_config(config_path: Path, args: argparse.Namespace) -> Path:
    payload = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("配置文件必须是 JSON object")

    pipeline = dict(payload.get("pipeline") or {})
    publish = dict(pipeline.get("post_register_publish") or {})

    if args.title is not None:
        publish["title"] = str(args.title)
    if args.body is not None:
        publish["body"] = str(args.body)

    topics = _normalize_topics(args.topic)
    if topics:
        publish["topics"] = topics

    image_paths = _resolve_image_paths(args.image)
    cover_image = str(Path(args.cover_image).expanduser().resolve()) if args.cover_image else ""
    if image_paths:
        if not cover_image:
            cover_image = str(image_paths[0])
            image_paths = image_paths[1:]
        else:
            image_paths = [path for path in image_paths if str(path) != cover_image]
        publish["cover_image"] = cover_image
        publish["images"] = [str(path) for path in image_paths]
    elif cover_image:
        publish["cover_image"] = cover_image

    if args.publish_timeout_seconds is not None:
        publish["timeout_seconds"] = max(30, int(args.publish_timeout_seconds))
    if args.wait_after_register_seconds is not None:
        publish["wait_after_register_seconds"] = max(0.0, float(args.wait_after_register_seconds))

    if any(value is not None for value in (args.title, args.body, args.topic, args.image, args.cover_image)):
        publish["enabled"] = True

    pipeline["post_register_publish"] = publish
    payload["pipeline"] = pipeline

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    run_dir = RUN_ROOT / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    merged_path = run_dir / "merged_config.json"
    merged_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return merged_path


def main() -> int:
    parser = build_parser()
    args, passthrough = parser.parse_known_args()

    if not SCHEDULER_SCRIPT.exists():
        raise FileNotFoundError(f"找不到调度器脚本: {SCHEDULER_SCRIPT}")

    config_path = Path(args.config).expanduser().resolve()
    merged_config_path = _build_merged_config(config_path, args)

    command = [
        sys.executable,
        str(SCHEDULER_SCRIPT),
        "--config",
        str(merged_config_path),
    ]
    if args.total_jobs is not None:
        command.extend(["--total-jobs", str(max(1, int(args.total_jobs)))])
    if str(args.slots or "").strip():
        command.extend(["--slots", str(args.slots).strip()])
    if args.init_only:
        command.append("--init-only")
    if passthrough:
        command.extend(passthrough)

    print("执行:", " ".join(shlex.quote(part) for part in command), flush=True)
    return subprocess.call(command, cwd=str(ROOT_DIR))


if __name__ == "__main__":
    raise SystemExit(main())
