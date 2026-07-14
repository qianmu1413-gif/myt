#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import unicodedata
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent
DEFAULT_BASE_CONFIG = ROOT_DIR / "configs" / "xhs_register_backup_standard.json"
DEFAULT_MATERIAL_DIR = ROOT_DIR / "建发朗云"
RUN_ROOT = ROOT_DIR / "run-logs" / "register-publish-configs"
SCHEDULER_SCRIPT = ROOT_DIR / "xhs_batch_scheduler.py"
DEFAULT_REMOTE_ALBUM_DIR = "/sdcard/DCIM/Camera"
DEFAULT_ALBUM_NAME = "Camera"
IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}
DEFAULT_SCHEDULER_PROFILE = {
    # 注册前置失败（验证码/短信/网络）允许完整换环境重跑一次；
    # 调度器已有“发布提交风险不重试”的保护，避免同一篇笔记二发。
    "max_job_attempts": 2,
    "retry_backoff_seconds": [20],
    "slot_cooldown_failure_threshold": 2,
    "slot_cooldown_seconds": 300,
    "job_start_stagger_seconds": 4,
}


def is_xhs_note_link(link: str) -> bool:
    text = str(link or "").strip()
    return "xhslink.com" in text or "xiaohongshu.com/discovery/item/" in text


def material_root_key(path: str) -> str:
    resolved = Path(str(path or "")).expanduser()
    try:
        resolved = resolved.resolve()
    except Exception:
        pass
    return unicodedata.normalize("NFC", str(resolved))


def material_item_key(material_dir: str, material_id: str) -> str:
    return f"{material_root_key(material_dir)}#{str(material_id or '').strip()}"


def extract_material_key(value: Any) -> str:
    if not isinstance(value, dict):
        return ""
    material_id = str(value.get("material_id") or "").strip()
    material_dir = str(value.get("material_dir") or "").strip()
    if not material_id and material_dir:
        material_id = Path(material_dir).name
    if material_id and material_dir:
        return material_item_key(material_dir, material_id)

    image_values: list[Any] = [
        value.get("cover_image"),
        value.get("cover_image_path"),
        value.get("image"),
        value.get("image_path"),
        value.get("images"),
        value.get("image_paths"),
    ]
    for item in image_values:
        paths = item if isinstance(item, list) else [item]
        for path_value in paths:
            path_text = str(path_value or "").strip()
            if not path_text:
                continue
            parent = Path(path_text).expanduser().parent
            inferred_id = parent.name
            if inferred_id:
                return material_item_key(str(parent), inferred_id)
    return ""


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


def natural_key(path: Path) -> tuple[int, str]:
    try:
        return (int(path.name), path.name)
    except Exception:
        return (10_000, path.name)


def normalize_topics(values: list[str]) -> list[str]:
    topics: list[str] = []
    for value in values:
        text = str(value or "").strip()
        if not text:
            continue
        if "#" in text:
            parts = [item.strip().lstrip("#").strip() for item in text.split("#") if item.strip()]
        else:
            parts = [item.strip().lstrip("#").strip() for item in re.split(r"[\n,，]+", text) if item.strip()]
        for item in parts:
            if item and item not in topics:
                topics.append(item)
    return topics


def parse_material_id_filter(value: str) -> set[str]:
    return {part.strip() for part in str(value or "").split(",") if part.strip()}


def split_text(text: str) -> tuple[str, str, list[str]]:
    cleaned = str(text or "").replace("\r\n", "\n").strip()
    lines = [line.rstrip() for line in cleaned.split("\n")]
    while lines and not lines[-1].strip():
        lines.pop()
    topics: list[str] = []
    if lines and lines[-1].lstrip().startswith("#"):
        topic_line = lines.pop().strip()
        topics = normalize_topics([topic_line])
        while lines and not lines[-1].strip():
            lines.pop()
    title = lines[0].strip()[:18] if lines else "建发朗云日常"
    body_lines = lines[1:] if lines else []
    while body_lines and not body_lines[0].strip():
        body_lines.pop(0)
    body = "\n".join(body_lines).strip()
    return title, body, topics


def load_material_items(material_dir: Path) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for note_dir in sorted([p for p in material_dir.iterdir() if p.is_dir()], key=natural_key):
        txt_files = sorted(note_dir.glob("*.txt"), key=natural_key)
        if not txt_files:
            continue
        text = txt_files[0].read_text(encoding="utf-8", errors="replace").strip()
        if not text:
            continue
        title, body, topics = split_text(text)
        images = sorted([p.resolve() for p in note_dir.iterdir() if p.is_file() and p.suffix.lower() in IMAGE_SUFFIXES], key=natural_key)
        if not images:
            continue
        items.append(
            {
                "material_id": note_dir.name,
                "material_dir": str(note_dir.resolve()),
                "title": title,
                "body": body,
                "topics": topics,
                "cover_image": str(images[0]),
                "images": [str(p) for p in images[1:]],
                "image_count": len(images),
                "txt_file": str(txt_files[0].resolve()),
            }
        )
    return items


def collect_existing_success_material_keys() -> set[str]:
    keys: set[str] = set()

    # 手动补发/单独验证发布不会经过 scheduler checkpoint。额外读一个轻量
    # 发布历史目录，避免后续批量入口把已经手动成功的同一篇再次发布。
    for history_dir in (
        ROOT_DIR / "run-logs" / "manual-published-notes",
        ROOT_DIR / "run-logs" / "published-notes",
    ):
        if not history_dir.exists():
            continue
        for path in history_dir.glob("*.json"):
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            link = str(
                payload.get("note_link")
                or payload.get("publish_link")
                or payload.get("published_link")
                or ""
            ).strip()
            if not is_xhs_note_link(link):
                continue
            requested = payload.get("requested_payload") if isinstance(payload.get("requested_payload"), dict) else {}
            key = extract_material_key(payload) or extract_material_key(requested)
            if key:
                keys.add(key)

    checkpoint_dir = ROOT_DIR / "run-logs" / "checkpoints"
    if not checkpoint_dir.exists():
        return keys
    for path in checkpoint_dir.glob("*.json"):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue

        # 只把“发布阶段明确成功 + 已拿到 xhslink 链接”的 checkpoint
        # 计入已发布。旧逻辑会在注册/资料/备份成功但发布超时的失败单里
        # 递归扫到 requested_payload.title，导致真正未发布的素材被误跳过。
        publish_stage = (payload.get("stages") or {}).get("post_register_publish") or {}
        publish_data = publish_stage.get("data") if isinstance(publish_stage.get("data"), dict) else {}
        link = str(
            publish_data.get("note_link")
            or publish_data.get("publish_link")
            or publish_data.get("published_link")
            or ""
        ).strip()
        if publish_stage.get("status") != "success" or publish_data.get("success") is not True:
            continue
        if not is_xhs_note_link(link):
            continue
        requested = publish_data.get("requested_payload") if isinstance(publish_data.get("requested_payload"), dict) else {}
        key = extract_material_key(publish_data) or extract_material_key(requested)
        if key:
            keys.add(key)
            continue

        def walk(value: Any):
            if isinstance(value, dict):
                yield value
                for nested in value.values():
                    yield from walk(nested)
            elif isinstance(value, list):
                for nested in value:
                    yield from walk(nested)

        for obj in walk(payload):
            key = extract_material_key(obj)
            if key:
                keys.add(key)
            requested = obj.get("requested_payload") if isinstance(obj, dict) else None
            key = extract_material_key(requested)
            if key:
                keys.add(key)
    return keys


def build_config(args: argparse.Namespace) -> tuple[Path, dict[str, Any], list[dict[str, Any]]]:
    base_path = Path(args.config).expanduser().resolve()
    material_dir = Path(args.material_dir).expanduser().resolve()
    base = load_config(base_path)
    items = load_material_items(material_dir)
    if not items:
        raise RuntimeError(f"未读取到可发布素材: {material_dir}")

    include_ids = parse_material_id_filter(args.material_ids)
    exclude_ids = parse_material_id_filter(args.exclude_material_ids)
    if include_ids:
        items = [item for item in items if str(item.get("material_id")) in include_ids]
    if exclude_ids:
        items = [item for item in items if str(item.get("material_id")) not in exclude_ids]

    if args.skip_existing:
        existing_material_keys = collect_existing_success_material_keys()
        items = [
            item
            for item in items
            if material_item_key(item["material_dir"], item["material_id"]) not in existing_material_keys
        ]
    if args.limit:
        items = items[: max(1, int(args.limit))]
    if not items:
        raise RuntimeError("建发朗云素材均已命中历史发布记录，本轮没有需要发布的新内容")

    pipeline = dict(base.get("pipeline") or {})
    if args.sms_provider:
        pipeline["sms_provider"] = args.sms_provider
    if args.sms_country:
        pipeline["sms_country"] = args.sms_country
    if args.grizzly_country_candidates:
        candidates = [item.strip() for item in args.grizzly_country_candidates.split(",") if item.strip()]
        pipeline["grizzly_sms_country_candidates"] = candidates
    pipeline.update(
        {
            "proxy_provider": "benfuip",
            "proxy_target_country": ["中国"],
            "proxy_target_region": ["江苏省"],
            "proxy_target_city": [],
            "require_proxy_region_match": True,
            "proxy_prefer_city_match": False,
            "benfuip_live_exchange": True,
            "require_new_proxy_ip": True,
            "exclude_aliyun_proxy_candidates": True,
            "post_register_publish": {"enabled": False},
        }
    )
    profile_payload = dict(pipeline.get("post_register_profile") or {})
    profile_payload.setdefault("enabled", True)
    profile_payload["remote_album_dir"] = "/sdcard/DCIM/CodexProfile"
    pipeline["post_register_profile"] = profile_payload
    base["pipeline"] = pipeline
    scheduler = dict(base.get("scheduler") or {})
    for key, value in DEFAULT_SCHEDULER_PROFILE.items():
        scheduler[key] = value
    base["scheduler"] = scheduler
    base["name"] = args.name or "jianfa-langyun-jiangsu-one-account-one-note"
    base["total_jobs"] = len(items)
    base["job_payloads"] = []
    for seq, item in enumerate(items, start=1):
        publish = {
            "enabled": True,
            "mode": "publish",
            "title": item["title"],
            "body": item["body"],
            "topics": item["topics"],
            "cover_image": item["cover_image"],
            "images": item["images"],
            "remote_album_dir": args.remote_album_dir,
            "album_name": args.album_name,
            "timeout_seconds": int(args.publish_timeout_seconds),
            "fail_pipeline_on_error": True,
            "wait_after_register_seconds": float(args.wait_after_register_seconds),
            "material_id": item["material_id"],
            "material_dir": item["material_dir"],
        }
        base["job_payloads"].append(
            {
                "seq": seq,
                "post_register_publish": publish,
                "_material_summary": {
                    "material_id": item["material_id"],
                    "title": item["title"],
                    "image_count": item["image_count"],
                    "txt_file": item["txt_file"],
                },
            }
        )

    selected_slots = {int(part.strip()) for part in str(args.slots).split(",") if part.strip()}
    if selected_slots:
        base["slot_bindings"] = [
            item for item in (base.get("slot_bindings") or [])
            if int(item.get("slot")) in selected_slots
        ]
    if not base.get("slot_bindings"):
        raise RuntimeError(f"没有可用坑位: {args.slots}")
    reserved_slots = {3, 7}
    selected_reserved = sorted(
        int(item.get("slot"))
        for item in (base.get("slot_bindings") or [])
        if int(item.get("slot")) in reserved_slots
    )
    if selected_reserved and not args.allow_reserved_slots:
        raise RuntimeError(f"本入口默认不允许使用保留坑位 {selected_reserved}，请换 --slots")

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    slot_label = str(args.slots).replace(",", "-")
    run_dir = RUN_ROOT / f"{stamp}_jianfa_langyun_jiangsu_{len(items)}_slots{slot_label}"
    run_dir.mkdir(parents=True, exist_ok=True)
    config_path = run_dir / "merged_config.json"
    config_path.write_text(json.dumps(base, ensure_ascii=False, indent=2), encoding="utf-8")
    plan_path = run_dir / "material_plan.json"
    plan_path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    return config_path, base, items


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="建发朗云：注册新号后逐篇发布，默认江苏 IP，默认不碰坑位3/7")
    parser.add_argument("--config", default=str(DEFAULT_BASE_CONFIG))
    parser.add_argument("--material-dir", default=str(DEFAULT_MATERIAL_DIR))
    parser.add_argument("--material-ids", default="", help="只发布指定素材编号，逗号分隔，例如 13,14")
    parser.add_argument("--exclude-material-ids", default="", help="排除指定素材编号，逗号分隔")
    parser.add_argument("--slots", default="1,2,4,5,6")
    parser.add_argument("--limit", type=int, default=0, help="只发布前 N 篇，用于测试")
    parser.add_argument("--name", default="")
    parser.add_argument("--skip-existing", action="store_true", default=True)
    parser.add_argument("--no-skip-existing", dest="skip_existing", action="store_false")
    parser.add_argument("--remote-album-dir", default=DEFAULT_REMOTE_ALBUM_DIR)
    parser.add_argument("--album-name", default=DEFAULT_ALBUM_NAME)
    parser.add_argument("--publish-timeout-seconds", type=int, default=420)
    parser.add_argument("--wait-after-register-seconds", type=float, default=0.5)
    parser.add_argument("--sms-provider", default="", help="接码平台；默认沿用配置")
    parser.add_argument("--sms-country", default="", help="接码国家，例如 netherlands/england/australia/portugal；默认一直使用配置里的国家")
    parser.add_argument(
        "--grizzly-country-candidates",
        default="",
        help="可选：GrizzlySMS 备用国家，逗号分隔；默认固定使用 sms-country，只有显式传入才会兜底",
    )
    parser.add_argument(
        "--allow-reserved-slots",
        action="store_true",
        help="显式允许使用保留坑位 3/7，并透传给底层固定调度器",
    )
    parser.add_argument("--init-only", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    config_path, _, items = build_config(args)
    print(f"配置已生成: {config_path}", flush=True)
    reserved_note = "允许保留坑位3/7" if args.allow_reserved_slots else "跳过坑位3/7"
    print(f"本轮素材: {len(items)} 篇 / 坑位: {args.slots} / IP: 江苏 / {reserved_note}", flush=True)
    for item in items:
        print(f"- {item['material_id']}: {item['title']} ({item['image_count']}图)", flush=True)

    command = [
        sys.executable,
        str(SCHEDULER_SCRIPT),
        "--config",
        str(config_path),
        "--total-jobs",
        str(len(items)),
        "--slots",
        str(args.slots),
    ]
    if args.init_only:
        command.append("--init-only")
    if args.allow_reserved_slots:
        command.append("--allow-reserved-slots")
    return subprocess.call(command, cwd=str(ROOT_DIR))


if __name__ == "__main__":
    raise SystemExit(main())
