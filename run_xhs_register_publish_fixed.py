#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent
SCHEDULER_SCRIPT = ROOT_DIR / "xhs_batch_scheduler.py"
DEFAULT_CONFIG = ROOT_DIR / "configs" / "xhs_register_backup_standard.json"
RUN_ROOT = ROOT_DIR / "run-logs" / "register-publish-configs"
DEFAULT_REMOTE_ALBUM_DIR = "/sdcard/DCIM/Camera"
DEFAULT_ALBUM_NAME = "Camera"
DEFAULT_SCHEDULER_PROFILE = {
    "max_job_attempts": 1,
    "retry_backoff_seconds": [20],
    "slot_cooldown_failure_threshold": 2,
    "slot_cooldown_seconds": 300,
    "job_start_stagger_seconds": 4,
}


def deep_merge_dict(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = dict(base or {})
    for key, value in (override or {}).items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = deep_merge_dict(dict(result[key]), dict(value))
        else:
            result[key] = value
    return result


def load_config(path: Path, seen: set[str] | None = None) -> dict[str, Any]:
    resolved = Path(path).expanduser().resolve()
    seen = set(seen or set())
    key = str(resolved)
    if key in seen:
        raise RuntimeError(f"配置文件存在循环 extends: {resolved}")
    seen.add(key)
    payload = json.loads(resolved.read_text(encoding="utf-8"))
    if not isinstance(payload, dict):
        raise RuntimeError("配置文件必须是 JSON object")
    extends = payload.pop("extends", None)
    if not extends:
        return payload
    parent: dict[str, Any] = {}
    for item in (extends if isinstance(extends, list) else [extends]):
        parent_path = Path(str(item)).expanduser()
        if not parent_path.is_absolute():
            parent_path = (resolved.parent / parent_path).resolve()
        parent = deep_merge_dict(parent, load_config(parent_path, seen))
    return deep_merge_dict(parent, payload)


def build_default_title(body: str) -> str:
    first_line = str(body or "").strip().splitlines()[0][:18].strip()
    return first_line or "日常记录"


def normalize_topics(values: list[str] | None) -> list[str]:
    topics: list[str] = []
    for value in values or []:
        text = str(value or "").strip()
        if not text:
            continue
        if "#" in text:
            parts = [item.strip().lstrip("#").strip() for item in text.split("#") if item.strip()]
        else:
            parts = [text.lstrip("#").strip()]
        for item in parts:
            if item and item not in topics:
                topics.append(item)
    return topics


def split_body_topic_suffix(body: str) -> tuple[str, list[str]]:
    text = str(body or "").replace("\r\n", "\n").strip()
    if not text:
        return "", []
    lines = text.split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    if lines and lines[-1].lstrip().startswith("#"):
        topic_line = lines.pop().strip()
        while lines and not lines[-1].strip():
            lines.pop()
        return "\n".join(lines).rstrip(), normalize_topics([topic_line])
    return text, []


def strip_repeated_title_from_body(body: str, title: str) -> str:
    text = str(body or "").replace("\r\n", "\n").strip()
    title_text = str(title or "").strip()
    if not text or not title_text:
        return text
    lines = text.split("\n")
    while lines and not lines[0].strip():
        lines.pop(0)
    if lines and lines[0].strip() == title_text:
        lines.pop(0)
        while lines and not lines[0].strip():
            lines.pop(0)
    return "\n".join(lines).strip()


def resolve_image_paths(values: list[str] | None) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    for value in values or []:
        path = str(Path(str(value)).expanduser().resolve())
        if path in seen:
            continue
        seen.add(path)
        ordered.append(path)
    return ordered


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="固定主链路：注册成功后自动发布笔记")
    parser.add_argument("--config", default=str(DEFAULT_CONFIG), help="基础配置，默认使用标准注册配置")
    parser.add_argument("--title", default="", help="发布标题；不传则从正文首行自动截取")
    parser.add_argument("--body", required=True, help="发布正文；可直接在末尾带上一行 #话题")
    parser.add_argument("--topic", action="append", default=[], help="单个话题，可重复传入；支持带 #")
    parser.add_argument("--image", action="append", default=[], help="图片路径，可重复传入")
    parser.add_argument("--cover-image", default="", help="封面图；不传则默认取第一张图片")
    parser.add_argument("--mode", choices=["publish", "draft"], default="publish")
    parser.add_argument("--publish-timeout-seconds", type=int, default=420)
    parser.add_argument("--wait-after-register-seconds", type=float, default=0.5)
    parser.add_argument("--remote-album-dir", default=DEFAULT_REMOTE_ALBUM_DIR)
    parser.add_argument("--album-name", default=DEFAULT_ALBUM_NAME)
    parser.add_argument("--sms-provider", default="", help="接码平台；默认沿用配置")
    parser.add_argument("--sms-country", default="", help="接码国家，例如 netherlands/england/australia/portugal；默认一直使用配置里的国家")
    parser.add_argument(
        "--grizzly-country-candidates",
        default="",
        help="可选：GrizzlySMS 备用国家，逗号分隔；默认固定使用 sms-country，只有显式传入才会兜底",
    )
    parser.add_argument("--total-jobs", type=int, default=1)
    parser.add_argument("--slots", default="", help="要运行的坑位，例如 1 或 1,2")
    parser.add_argument("--init-only", action="store_true", help="只生成并校验配置，不实际执行")
    return parser.parse_args()


def build_publish_payload(args: argparse.Namespace) -> dict:
    body_main, inferred_topics = split_body_topic_suffix(str(args.body or ""))
    image_paths = resolve_image_paths(args.image)
    cover_image = str(Path(str(args.cover_image)).expanduser().resolve()) if str(args.cover_image or "").strip() else ""
    if not cover_image and image_paths:
        cover_image = image_paths[0]
        image_paths = image_paths[1:]
    else:
        image_paths = [item for item in image_paths if item != cover_image]

    title = str(args.title or "").strip() or build_default_title(body_main)
    body_main = strip_repeated_title_from_body(body_main, title)
    topics = normalize_topics(list(args.topic or []))
    for item in inferred_topics:
        if item not in topics:
            topics.append(item)
    return {
        "enabled": True,
        "mode": str(args.mode or "publish"),
        "title": title,
        "body": body_main,
        "topics": topics,
        "images": image_paths,
        "cover_image": cover_image,
        "remote_album_dir": str(args.remote_album_dir or DEFAULT_REMOTE_ALBUM_DIR).strip(),
        "album_name": str(args.album_name or DEFAULT_ALBUM_NAME).strip(),
        "timeout_seconds": max(30, int(args.publish_timeout_seconds or 420)),
        "fail_pipeline_on_error": True,
        "wait_after_register_seconds": max(0.0, float(args.wait_after_register_seconds or 0.5)),
    }


def build_merged_config(args: argparse.Namespace) -> Path:
    config_path = Path(str(args.config)).expanduser().resolve()
    payload = load_config(config_path)
    if not isinstance(payload, dict):
        raise ValueError("配置文件必须是 JSON object")

    pipeline = dict(payload.get("pipeline") or {})
    if args.sms_provider:
        pipeline["sms_provider"] = args.sms_provider
    if args.sms_country:
        pipeline["sms_country"] = args.sms_country
    if args.grizzly_country_candidates:
        candidates = [item.strip() for item in args.grizzly_country_candidates.split(",") if item.strip()]
        pipeline["grizzly_sms_country_candidates"] = candidates
    pipeline["post_register_publish"] = build_publish_payload(args)
    profile_payload = dict(pipeline.get("post_register_profile") or {})
    profile_payload.setdefault("enabled", True)
    profile_payload["remote_album_dir"] = "/sdcard/DCIM/CodexProfile"
    pipeline["post_register_profile"] = profile_payload
    payload["pipeline"] = pipeline
    scheduler = dict(payload.get("scheduler") or {})
    for key, value in DEFAULT_SCHEDULER_PROFILE.items():
        scheduler[key] = value
    payload["scheduler"] = scheduler

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    slot_label = str(args.slots or "all").replace(",", "-")
    run_dir = RUN_ROOT / f"{run_id}_slots{slot_label}"
    run_dir.mkdir(parents=True, exist_ok=True)
    merged_path = run_dir / "merged_config.json"
    merged_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return merged_path


def main() -> int:
    args = parse_args()
    if not SCHEDULER_SCRIPT.exists():
        raise FileNotFoundError(f"找不到调度器脚本: {SCHEDULER_SCRIPT}")

    merged_config_path = build_merged_config(args)
    command = [
        sys.executable,
        str(SCHEDULER_SCRIPT),
        "--config",
        str(merged_config_path),
        "--total-jobs",
        str(max(1, int(args.total_jobs or 1))),
    ]
    if str(args.slots or "").strip():
        command.extend(["--slots", str(args.slots).strip()])
    if args.init_only:
        command.append("--init-only")

    print("执行:", " ".join(shlex.quote(part) for part in command), flush=True)
    return subprocess.call(command, cwd=str(ROOT_DIR))


if __name__ == "__main__":
    raise SystemExit(main())
