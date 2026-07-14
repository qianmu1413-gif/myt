#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import ipaddress
import subprocess
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

ROOT_DIR = str(Path(__file__).resolve().parents[2])
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))

from app.config import get_settings  # noqa: E402
from app.services.cloud_backup_manager import backup_manager  # noqa: E402
from app.services.cloud_restore_manager import CloudRestoreManager  # noqa: E402
from app.services.moyunteng_endpoint_resolver import resolve_host_api_config  # noqa: E402
from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402
from app.services.xhs_backup_snapshot import (  # noqa: E402
    build_device_payload_from_cloud_item,
    capture_xhs_readonly_snapshot,
    compare_xhs_snapshots,
)

REPORT_ROOT = Path(ROOT_DIR) / "run-logs" / "cloud-backups" / "manual-imports"


def pretty(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def build_parser() -> argparse.ArgumentParser:
    settings = get_settings()
    resolved_host_api_url = resolve_host_api_config().base_url
    parser = argparse.ArgumentParser(description="使用你的整机好备份导入全新云机（不会走空镜像 + app-only 恢复）")
    parser.add_argument(
        "--host-api-url",
        default=str(resolved_host_api_url).rstrip("/"),
        help="魔云腾主机 API 地址，默认自动解析优先 LAN、否则回退公网",
    )

    source_group = parser.add_mutually_exclusive_group(required=False)
    source_group.add_argument("--backup-file", help="本地整机备份文件路径(.tar.gz)")
    source_group.add_argument("--source-job-id", help="已登记的整机备份任务 ID")
    parser.add_argument("--artifact-name", help="当使用 --source-job-id 时，指定来源备份文件名")

    parser.add_argument("--target-cloud-name", required=True, help="新云机名称；默认拒绝覆盖/复用已有云机")
    parser.add_argument("--target-index", required=True, type=int, help="目标坑位")
    parser.add_argument(
        "--allow-high-index",
        action="store_true",
        help="显式允许导入到 8+ 的高位坑位；默认只建议使用 1~7 号业务坑位",
    )
    parser.add_argument("--wait-timeout", type=int, default=240, help="等待导入/启动/探活的秒数，默认 240")
    parser.add_argument("--preflight-only", action="store_true", help="只检查来源备份和目标坑位，不执行导入")
    parser.add_argument(
        "--allow-slow-public-upload",
        action="store_true",
        help="显式允许通过公网 host API 上传超大整机备份；默认会拦截此类低效导入",
    )
    parser.add_argument("--no-auto-start", action="store_true", help="导入后不自动启动云机")
    parser.add_argument("--no-verify-xhs-snapshot", action="store_true", help="导入后不做小红书只读快照校验")
    parser.add_argument(
        "--pull-image-url",
        help="导入前先让目标宿主拉取该镜像；整机备份 myt.json 的 config.Image 必须与此值一致。",
    )
    parser.add_argument(
        "--allow-identity-mismatch",
        action="store_true",
        help="显式允许来源账号与目标云机名称不一致；默认会做来源快照身份守卫（仅当来源备份任务带侧车时生效）",
    )
    parser.add_argument(
        "--allow-dirty-target-index",
        action="store_true",
        help="显式允许导入到有历史 exited/非 running 残留的坑位；默认要求整机恢复目标坑位完全干净",
    )
    return parser


def _is_private_host(hostname: str) -> bool:
    text = str(hostname or "").strip()
    if not text:
        return False
    try:
        return ipaddress.ip_address(text).is_private
    except ValueError:
        lowered = text.lower()
        if lowered in {"localhost"}:
            return True
        return lowered.endswith(".local")


def _build_public_upload_guard(*, backup_path: Path, host_api_url: str, allow_slow_public_upload: bool) -> dict[str, Any]:
    size_bytes = int(backup_path.stat().st_size)
    host = str(urlparse(str(host_api_url)).hostname or "").strip()
    is_public = bool(host) and not _is_private_host(host)
    blocked = bool(
        is_public
        and size_bytes >= 1024 * 1024 * 1024
        and not allow_slow_public_upload
    )
    size_gb = round(size_bytes / 1024 / 1024 / 1024, 2)
    summary = (
        f"当前目标是公网主机 API {host_api_url}，备份包约 {size_gb} GB。"
        "V3 走 /android/import 时会重新上传整包；这类超大包经公网导入通常很慢，容易超时。"
        "最优做法是在魔云腾服务器/内网环境运行本脚本，或让后端服务在服务器本机发起导入。"
        "如确需继续公网慢传，请显式加 --allow-slow-public-upload。"
        if blocked
        else ""
    )
    return {
        "blocked": blocked,
        "host": host or None,
        "is_public": is_public,
        "size_bytes": size_bytes,
        "size_gb": size_gb,
        "summary": summary,
    }


async def _build_server_backup_match(api: MoyuntengHostAPI, backup_path: Path, artifact_name: str | None) -> dict[str, Any]:
    candidate_names = api.derive_backup_name_candidates(backup_path, explicit_name=artifact_name)
    try:
        try:
            payload = await api._request_any("GET", "/backup", timeout=30)
        except Exception:
            payload = await api.list_import_backup_files(timeout=30)
        available_names = api.extract_backup_names(payload)
    except Exception as exc:  # noqa: BLE001
        return {
            "available": False,
            "matched_name": None,
            "candidate_names": candidate_names,
            "available_names": [],
            "error": str(exc),
            "summary": f"查询目标服务器本地备份池失败：{exc}",
        }

    available_by_key: dict[str, str] = {}
    for available in available_names:
        for key in {available.lower(), api._strip_backup_suffix(available).lower()}:
            if key:
                available_by_key.setdefault(key, available)

    matched_name = None
    for candidate in candidate_names:
        for key in {candidate.lower(), api._strip_backup_suffix(candidate).lower()}:
            if key in available_by_key:
                matched_name = available_by_key[key]
                break
        if matched_name:
            break

    return {
        "available": bool(matched_name),
        "matched_name": matched_name,
        "candidate_names": candidate_names,
        "available_names": available_names,
        "summary": (
            f"目标服务器已存在同名整机包 {matched_name}，可走服务器本地导入。"
            if matched_name
            else "目标服务器本地备份池没有匹配整机包；导入将走本地文件上传。"
        ),
    }


def _wait_for_device_probe(
    device_payload: dict[str, Any],
    *,
    timeout_seconds: int,
    interval_seconds: float = 2.0,
) -> dict[str, Any]:
    deadline = datetime.now().timestamp() + max(int(timeout_seconds), 1)
    last_probe: dict[str, Any] = {}
    while datetime.now().timestamp() < deadline:
        last_probe = CloudRestoreManager._probe_device_api_sync(device_payload)
        if last_probe.get("success"):
            return last_probe
        time.sleep(interval_seconds)
    return last_probe


def _capture_snapshot_with_retry(
    device_payload: dict[str, Any],
    *,
    artifact_dir: Path,
    artifact_basename: str,
    include_databases: bool,
    scan_namespace: str,
    attempts: int = 3,
    interval_seconds: float = 5.0,
) -> dict[str, Any]:
    last_snapshot: dict[str, Any] = {}
    for attempt in range(1, max(int(attempts), 1) + 1):
        last_snapshot = capture_xhs_readonly_snapshot(
            device_payload,
            artifact_dir=artifact_dir,
            artifact_basename=artifact_basename,
            include_databases=include_databases,
            scan_namespace=scan_namespace,
        )
        if str(last_snapshot.get("status") or "").lower() != "failed":
            return last_snapshot
        warnings = " | ".join(str(item) for item in (last_snapshot.get("warnings") or []))
        lowered = warnings.lower()
        if attempt >= attempts or not any(keyword in lowered for keyword in ("connection refused", "max retries exceeded", "/clipboard")):
            return last_snapshot
        time.sleep(interval_seconds)
    return last_snapshot


def _extract_adb_endpoint(cloud_item: dict[str, Any], host_api_url: str) -> tuple[str, int] | tuple[None, None]:
    bindings = dict(cloud_item.get("portBindings") or {})
    adb_binding = list(bindings.get("5555/tcp") or [])
    if not adb_binding:
        return None, None
    host_port = str((adb_binding[0] or {}).get("HostPort") or "").strip()
    if not host_port:
        return None, None
    host = str(urlparse(str(host_api_url)).hostname or "").strip()
    if not host:
        return None, None
    return host, int(host_port)


def _run_cmd(cmd: list[str], timeout: int = 30) -> dict[str, Any]:
    completed = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    return {
        "returncode": int(completed.returncode),
        "stdout": (completed.stdout or "").strip(),
        "stderr": (completed.stderr or "").strip(),
        "cmd": cmd,
    }


def _verify_xhs_via_adb(cloud_item: dict[str, Any], host_api_url: str) -> dict[str, Any]:
    host, port = _extract_adb_endpoint(cloud_item, host_api_url)
    if not host or not port:
        return {"success": False, "message": "未识别到 ADB 端口"}

    serial = f"{host}:{port}"
    connect_result = _run_cmd(["adb", "connect", serial], timeout=20)
    pm_result = _run_cmd(["adb", "-s", serial, "shell", "pm", "path", "com.xingin.xhs"], timeout=20)
    external_result = _run_cmd(["adb", "-s", serial, "shell", "ls", "/sdcard/Android/data/com.xingin.xhs"], timeout=20)

    success = (
        pm_result.get("returncode") == 0
        and "package:" in str(pm_result.get("stdout") or "")
    )
    return {
        "success": success,
        "serial": serial,
        "connect_result": connect_result,
        "pm_result": pm_result,
        "external_dir_result": external_result,
        "message": "" if success else (pm_result.get("stderr") or pm_result.get("stdout") or "ADB 验证失败"),
    }


async def _resolve_backup_source(args: argparse.Namespace) -> tuple[Path, dict[str, Any], dict[str, Any], dict[str, Any]]:
    settings = get_settings()

    if args.backup_file:
        backup_path = Path(str(args.backup_file)).expanduser().resolve()
        if not backup_path.exists() or not backup_path.is_file():
            raise FileNotFoundError(f"整机备份文件不存在: {backup_path}")
        return backup_path, {}, {}, {
            "mode": "local_file",
            "backup_file": str(backup_path),
            "artifact_name": backup_path.name,
            "source_job_id": None,
        }

    if args.source_job_id:
        artifact_name = str(args.artifact_name or "").strip()
        if not artifact_name:
            raise ValueError("使用 --source-job-id 时，必须同时传 --artifact-name")

        source_item, backup_path, source_job = await backup_manager.resolve_backup_item(str(args.source_job_id), artifact_name)
        if source_job is None:
            raise ValueError("来源备份任务不存在。")
        if source_item is None or backup_path is None:
            raise ValueError("来源备份文件不存在。")
        return backup_path, dict(source_item or {}), dict(source_job or {}), {
            "mode": "backup_job",
            "backup_file": str(backup_path),
            "artifact_name": artifact_name,
            "source_job_id": str(args.source_job_id),
        }

    template_backup = Path(str(settings.MYT_XHS_TEMPLATE_BACKUP_FILE or "").strip()).expanduser()
    if not str(template_backup):
        raise ValueError("未配置默认注册整机备份，请传 --backup-file 或 --source-job-id")
    template_backup = template_backup.resolve()
    if not template_backup.exists() or not template_backup.is_file():
        raise FileNotFoundError(f"默认注册整机备份不存在: {template_backup}")
    return template_backup, {}, {}, {
        "mode": "template_default",
        "backup_file": str(template_backup),
        "artifact_name": template_backup.name,
        "source_job_id": None,
    }


async def _run_import(args: argparse.Namespace) -> dict[str, Any]:
    started_at = datetime.now()
    backup_path, source_item, source_job, source_meta = await _resolve_backup_source(args)
    source_snapshot = dict(source_item.get("xhs_snapshot") or {})
    source_cloud_name = str(source_item.get("cloud_name") or "").strip()
    backup_profile = await asyncio.to_thread(CloudRestoreManager._extract_backup_profile, backup_path)

    identity_guard = CloudRestoreManager._build_identity_guard(
        source_xhs_snapshot=source_snapshot,
        source_cloud_name=source_cloud_name,
        target_name=args.target_cloud_name,
        allow_identity_mismatch=bool(args.allow_identity_mismatch),
        phase="CLI 导入前校验",
    )
    if identity_guard.get("blocked"):
        raise RuntimeError(identity_guard.get("summary") or "CLI 导入前校验失败")

    public_upload_guard = _build_public_upload_guard(
        backup_path=backup_path,
        host_api_url=str(args.host_api_url).rstrip("/"),
        allow_slow_public_upload=bool(args.allow_slow_public_upload),
    )
    if public_upload_guard.get("blocked"):
        raise RuntimeError(public_upload_guard.get("summary") or "公网超大整机备份导入已被拦截")
    if int(args.target_index) > 7 and not bool(args.allow_high_index):
        raise RuntimeError(
            f"目标坑位 {args.target_index} 超出常用业务坑位范围。"
            "实测 8+ 号高位坑位即使导入成功，也常出现 ADB/设备 API 端口未真正开放。"
            "为保证成功率，默认只允许 1~7 号坑位；如你明确要继续，请显式加 --allow-high-index。"
        )

    timestamp = started_at.strftime("%Y%m%d_%H%M%S")
    safe_label = CloudRestoreManager._sanitize_label(args.target_cloud_name)
    report_dir = REPORT_ROOT / f"{timestamp}_{safe_label}"
    report_dir.mkdir(parents=True, exist_ok=True)
    report_path = report_dir / "report.json"
    artifacts_dir = report_dir / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    target_index_guard: dict[str, Any] = {}
    pull_image_result: dict[str, Any] = {}
    server_backup_match: dict[str, Any] = {}
    import_result: dict[str, Any] = {}
    start_result: dict[str, Any] = {}
    imported_cloud: dict[str, Any] = {}
    device_probe: dict[str, Any] = {}
    restored_xhs_snapshot: dict[str, Any] = {}
    restored_xhs_snapshot_gate: dict[str, Any] = {}
    comparison: dict[str, Any] = {}
    adb_verification: dict[str, Any] = {}

    api = MoyuntengHostAPI(args.host_api_url, timeout=max(int(args.wait_timeout or 0), 120))
    try:
        preflight_started = datetime.now()
        existing_payload = await api.list_android_clouds(name=args.target_cloud_name)
        existing_items = [
            item
            for item in api.extract_items(existing_payload)
            if str(item.get("name") or "").strip() == str(args.target_cloud_name).strip()
        ]
        if existing_items:
            raise RuntimeError(
                f"目标云机名称已存在: {args.target_cloud_name}；为避免误动已有小红书云机，已中止。"
            )

        reuse_payload = await api.ensure_index_reusable(int(args.target_index))
        target_index_guard = CloudRestoreManager._build_target_index_guard(
            reuse_payload,
            target_index=int(args.target_index),
            host_api_url=args.host_api_url,
            allow_dirty_target_index=bool(args.allow_dirty_target_index),
        )
        if target_index_guard.get("blocked"):
            raise RuntimeError(target_index_guard.get("summary") or "目标坑位不满足恢复条件")

        pull_image_url = str(args.pull_image_url or "").strip()
        if pull_image_url:
            backup_image = str((backup_profile or {}).get("image") or "").strip()
            if backup_image and backup_image != pull_image_url:
                raise RuntimeError(
                    "导入前拉取镜像与备份包 myt.json 里的 Image 不一致："
                    f"pull={pull_image_url} backup={backup_image}"
                )
            pull_image_result = await api.pull_android_image(
                pull_image_url,
                timeout=max(int(args.wait_timeout or 0), 1800),
            )
        preflight_finished = datetime.now()

        server_backup_match = await _build_server_backup_match(
            api,
            backup_path,
            str(source_meta.get("artifact_name") or "").strip() or None,
        )
        if args.preflight_only:
            finished_at = datetime.now()
            result = {
                "status": "preflight_ok",
                "started_at": started_at.isoformat(timespec="seconds"),
                "finished_at": finished_at.isoformat(timespec="seconds"),
                "duration_seconds": round((finished_at - started_at).total_seconds(), 3),
                "source": {
                    **source_meta,
                    "source_cloud_name": source_cloud_name or None,
                    "source_job_label": source_job.get("label") or None,
                    "source_backup_size_bytes": backup_path.stat().st_size,
                    "source_xhs_snapshot": source_snapshot,
                },
                "backup_profile": backup_profile,
                "identity_guard": identity_guard,
                "public_upload_guard": public_upload_guard,
                "pull_image_result": pull_image_result,
                "server_backup_match": server_backup_match,
                "slot_reuse_check": target_index_guard,
            }
            report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            result["report_path"] = str(report_path)
            return result

        import_started = datetime.now()
        import_result = await api.import_android_cloud_auto(
            backup_path,
            name=args.target_cloud_name,
            index_num=int(args.target_index),
            timeout=max(int(args.wait_timeout or 0), 1800),
            explicit_server_backup_name=str(source_meta.get("artifact_name") or "").strip() or None,
        )
        if not api.is_success(import_result):
            raise RuntimeError(import_result.get("message") or import_result.get("error") or "主机导入失败")

        imported = await api.wait_for_cloud(args.target_cloud_name, desired_status=None, timeout=int(args.wait_timeout))
        if not imported:
            raise RuntimeError(f"导入后未在 {args.wait_timeout}s 内找到目标云机 {args.target_cloud_name}")
        imported_cloud = CloudRestoreManager._summarize_cloud(imported, args.host_api_url)
        import_finished = datetime.now()

        start_started = datetime.now()
        imported_status = str(imported.get("status") or "").lower()
        should_start = not args.no_auto_start or not args.no_verify_xhs_snapshot
        if should_start and imported_status != "running":
            start_result = await api.start_android_cloud(args.target_cloud_name)
            if not api.is_success(start_result):
                raise RuntimeError(start_result.get("message") or start_result.get("error") or "导入后启动云机失败")
            imported = await api.wait_for_cloud(args.target_cloud_name, desired_status="running", timeout=int(args.wait_timeout))
            if not imported:
                raise RuntimeError(f"导入后云机 {args.target_cloud_name} 未在 {args.wait_timeout}s 内进入 running")
            imported_cloud = CloudRestoreManager._summarize_cloud(imported, args.host_api_url)
        start_finished = datetime.now()

        device_payload = build_device_payload_from_cloud_item(
            imported,
            args.host_api_url,
            unique_suffix=f"manual-import:{args.target_cloud_name}",
        )
        probe_started = datetime.now()
        device_probe = await asyncio.to_thread(
            _wait_for_device_probe,
            device_payload,
            timeout_seconds=min(max(int(args.wait_timeout or 0), 30), 120),
        )
        probe_finished = datetime.now()

        snapshot_started = datetime.now()
        if not args.no_verify_xhs_snapshot:
            if not device_probe.get("success"):
                raise RuntimeError(device_probe.get("message") or "导入后设备 API 探活失败，无法执行小红书首帧快照门禁")
            else:
                restored_xhs_snapshot = await asyncio.to_thread(
                    _capture_snapshot_with_retry,
                    device_payload,
                    artifact_dir=artifacts_dir,
                    artifact_basename=f"{safe_label}-restored-{timestamp}",
                    include_databases=True,
                    scan_namespace="moyunteng_manual_import",
                )
                restored_xhs_snapshot_gate = CloudRestoreManager._build_restored_xhs_snapshot_gate(restored_xhs_snapshot)
                if restored_xhs_snapshot_gate.get("blocked"):
                    raise RuntimeError(restored_xhs_snapshot_gate.get("summary") or "恢复后小红书私有数据首帧不完整")
                if source_snapshot:
                    comparison = compare_xhs_snapshots(source_snapshot, restored_xhs_snapshot)
                    if str(comparison.get("status") or "").lower() == "failed":
                        raise RuntimeError(comparison.get("summary") or "导入后小红书快照校验失败")
                elif str(restored_xhs_snapshot.get("status") or "").lower() == "failed":
                    adb_verification = await asyncio.to_thread(_verify_xhs_via_adb, imported, args.host_api_url)
                    if not adb_verification.get("success"):
                        raise RuntimeError("导入后未能提取有效的小红书快照，且 ADB 校验也失败")
        else:
            restored_xhs_snapshot_gate = {
                "blocked": True,
                "status": "skipped",
                "snapshot_status": "skipped",
                "problems": ["已显式跳过恢复后小红书私有数据首帧门禁"],
                "summary": (
                    "已跳过恢复后小红书私有数据首帧门禁；"
                    "该导入结果只能说明整机包导入/启动，不能作为小红书环境正常证明。"
                ),
            }
        snapshot_finished = datetime.now()

        finished_at = datetime.now()
        result = {
            "status": "success",
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "duration_seconds": round((finished_at - started_at).total_seconds(), 3),
            "public_upload_guard": public_upload_guard,
            "phase_timings": {
                "preflight_seconds": round((preflight_finished - preflight_started).total_seconds(), 3),
                "import_seconds": round((import_finished - import_started).total_seconds(), 3),
                "start_seconds": round((start_finished - start_started).total_seconds(), 3),
                "probe_seconds": round((probe_finished - probe_started).total_seconds(), 3),
                "xhs_snapshot_seconds": round((snapshot_finished - snapshot_started).total_seconds(), 3),
            },
            "source": {
                **source_meta,
                "source_cloud_name": source_cloud_name or None,
                "source_job_label": source_job.get("label") or None,
                "source_backup_size_bytes": backup_path.stat().st_size,
                "source_xhs_snapshot": source_snapshot,
            },
            "backup_profile": backup_profile,
            "identity_guard": identity_guard,
            "slot_reuse_check": target_index_guard,
            "import_result": import_result,
            "pull_image_result": pull_image_result,
            "import_meta": dict(import_result.get("_import_meta") or {}),
            "start_result": start_result,
            "imported_cloud": imported_cloud,
            "device_probe": device_probe,
            "restored_xhs_snapshot": restored_xhs_snapshot,
            "restored_xhs_snapshot_gate": restored_xhs_snapshot_gate,
            "comparison": comparison,
            "adb_verification": adb_verification,
            "report_path": str(report_path),
        }
        report_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
        return result
    except Exception as exc:
        finished_at = datetime.now()
        failed_result = {
            "status": "failed",
            "started_at": started_at.isoformat(timespec="seconds"),
            "finished_at": finished_at.isoformat(timespec="seconds"),
            "duration_seconds": round((finished_at - started_at).total_seconds(), 3),
            "error": str(exc),
            "public_upload_guard": public_upload_guard,
            "source": {
                **source_meta,
                "source_cloud_name": source_cloud_name or None,
                "source_job_label": source_job.get("label") or None,
                "source_backup_size_bytes": backup_path.stat().st_size,
                "source_xhs_snapshot": source_snapshot,
            },
            "backup_profile": backup_profile,
            "identity_guard": identity_guard,
            "slot_reuse_check": target_index_guard,
            "server_backup_match": server_backup_match,
            "import_result": import_result,
            "pull_image_result": pull_image_result,
            "import_meta": dict(import_result.get("_import_meta") or {}) if isinstance(import_result, dict) else {},
            "start_result": start_result,
            "imported_cloud": imported_cloud,
            "device_probe": device_probe,
            "restored_xhs_snapshot": restored_xhs_snapshot,
            "restored_xhs_snapshot_gate": restored_xhs_snapshot_gate,
            "comparison": comparison,
            "adb_verification": adb_verification,
            "report_path": str(report_path),
        }
        report_path.write_text(json.dumps(failed_result, ensure_ascii=False, indent=2), encoding="utf-8")
        raise
    finally:
        await api.close()


async def async_main() -> int:
    args = build_parser().parse_args()
    try:
        result = await _run_import(args)
        print(pretty(result))
        return 0
    except Exception as exc:  # noqa: BLE001
        print(pretty({"status": "failed", "error": str(exc)}))
        return 1


def main() -> int:
    return asyncio.run(async_main())


if __name__ == "__main__":
    raise SystemExit(main())
