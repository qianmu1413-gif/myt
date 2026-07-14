#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from datetime import datetime

import requests

ROOT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT_DIR, "backend"))

from app.config import get_settings  # noqa: E402
from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402
from app.services.xhs_app_backup_restore import (  # noqa: E402
    DEFAULT_BACKUP_PROFILE,
    DEFAULT_INCLUDE_EXTERNAL,
    DEFAULT_OUTPUT_ROOT,
    XHSAppBackupRestoreService,
)
from moyunteng_v3_cloud_manager import create_cloud  # noqa: E402


def pretty(data):
    return json.dumps(data, ensure_ascii=False, indent=2)


def _resolve_include_external(args) -> bool:
    if getattr(args, "with_external", False):
        return True
    if getattr(args, "no_external", False):
        return False
    return bool(DEFAULT_INCLUDE_EXTERNAL)


def _host_list_items(host_api_url: str) -> list[dict]:
    response = requests.get(f"{str(host_api_url).rstrip('/')}/android", timeout=30)
    response.raise_for_status()
    payload = response.json()
    data = payload.get("data") if isinstance(payload, dict) else {}
    if isinstance(data, dict):
        items = data.get("list") or []
    else:
        items = []
    return items if isinstance(items, list) else []


def _host_find_item(host_api_url: str, cloud_name: str) -> dict | None:
    cloud_name = str(cloud_name or "").strip()
    for item in _host_list_items(host_api_url):
        if str(item.get("name") or "").strip() == cloud_name:
            return item
    return None


def _host_post_action(host_api_url: str, action: str, cloud_name: str) -> dict:
    response = requests.post(
        f"{str(host_api_url).rstrip('/')}/android/{action}",
        json={"name": str(cloud_name or "").strip()},
        timeout=60,
    )
    response.raise_for_status()
    payload = response.json()
    if not isinstance(payload, dict) or payload.get("code") not in (0, 200, None):
        raise RuntimeError(f"/android/{action} 失败: {payload}")
    return payload


def _resolve_matching_local_model(host_api_url: str, requested_model: str | None) -> str | None:
    requested = str(requested_model or "").strip()
    if not requested:
        return None
    response = requests.get(f"{str(host_api_url).rstrip('/')}/phoneModel", timeout=30)
    response.raise_for_status()
    payload = response.json()
    items = MoyuntengHostAPI.extract_items(payload)
    normalized = requested.upper()
    matched = [
        item for item in items
        if str(item.get("name") or "").strip().upper() == normalized
        or str(item.get("name") or "").strip().upper().startswith(f"{normalized}_")
    ]
    if not matched:
        return requested
    matched = sorted(matched, key=lambda item: int(item.get("mtimestamp") or 0), reverse=True)
    return str(matched[0].get("name") or requested).strip() or requested


def _load_archive_manifest_for_archive(archive_path: Path) -> dict:
    manifest_path = archive_path.with_suffix("").with_suffix(".manifest.json")
    if manifest_path.exists():
        return json.loads(manifest_path.read_text(encoding="utf-8"))
    return {}


def _install_apk_on_runtime(runtime, apk_path: Path) -> dict:
    apk_path = Path(apk_path).expanduser().resolve()
    if not apk_path.exists():
        raise FileNotFoundError(f"安装包不存在: {apk_path}")
    if not runtime.host_ip or not runtime.adb_port:
        raise RuntimeError("目标云机缺少 ADB 端口，无法安装 APK")
    serial = f"{runtime.host_ip}:{runtime.adb_port}"
    env = os.environ.copy()
    env.setdefault("ADB_SERVER_PORT", "5038")
    import subprocess

    connect_proc = subprocess.run(
        ["adb", "connect", serial],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    install_proc = subprocess.run(
        ["adb", "-s", serial, "install", "-r", str(apk_path)],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    return {
        "serial": serial,
        "apk_path": str(apk_path),
        "connect_returncode": connect_proc.returncode,
        "connect_output": (connect_proc.stdout + connect_proc.stderr).strip(),
        "install_returncode": install_proc.returncode,
        "install_output": (install_proc.stdout + install_proc.stderr).strip(),
        "installed": install_proc.returncode == 0 and "Success" in (install_proc.stdout + install_proc.stderr),
    }


def _wait_cloud_status(host_api_url: str, cloud_name: str, expected_status: str, *, timeout_seconds: int = 120) -> dict:
    deadline = time.time() + max(int(timeout_seconds or 0), 1)
    last_item = None
    while time.time() < deadline:
        last_item = _host_find_item(host_api_url, cloud_name)
        if last_item and str(last_item.get("status") or "").strip().lower() == str(expected_status or "").strip().lower():
            return last_item
        time.sleep(2)
    raise RuntimeError(
        f"等待云机状态超时: cloud={cloud_name} expected={expected_status} last={last_item.get('status') if isinstance(last_item, dict) else None}"
    )


def _wait_runtime_ready(
    host_api_url: str,
    cloud_name: str,
    *,
    timeout_seconds: int = 180,
    stable_successes_required: int = 3,
):
    deadline = time.time() + max(int(timeout_seconds or 0), 1)
    last_error = None
    stable_successes = 0
    while time.time() < deadline:
        try:
            runtime = XHSAppBackupRestoreService.resolve_cloud_runtime(host_api_url, cloud_name)
            client = XHSAppBackupRestoreService._client(runtime, timeout_seconds=20)
            try:
                output = XHSAppBackupRestoreService._shell(client, "echo ready")
                if str(output or "").strip():
                    stable_successes += 1
                    if stable_successes >= max(int(stable_successes_required or 1), 1):
                        return runtime
                    time.sleep(2)
                    continue
            finally:
                client.close()
        except Exception as exc:  # noqa: BLE001
            last_error = str(exc)
        stable_successes = 0
        time.sleep(3)
    raise RuntimeError(f"等待云机 API/ADB 就绪超时: cloud={cloud_name} error={last_error or 'unknown'}")


def build_parser() -> argparse.ArgumentParser:
    settings = get_settings()
    parser = argparse.ArgumentParser(description="备份/恢复小红书应用数据（com.xingin.xhs）")
    parser.add_argument(
        "--host-api-url",
        default=str(settings.MYT_HOST_API_URL).rstrip("/"),
        help="魔云腾主机 API 地址，默认读取 MYT_HOST_API_URL",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    size = subparsers.add_parser("size", help="预估某台云机的小红书备份压缩包大小")
    size.add_argument("--cloud-name", required=True, help="云机名称")
    size_external = size.add_mutually_exclusive_group()
    size_external.add_argument("--with-external", action="store_true", help="连外置目录一起统计")
    size_external.add_argument("--no-external", action="store_true", help="只统计私有目录，不含 /sdcard/Android/data")
    size.add_argument("--no-stop-app", action="store_true", help="估算前不强制关闭小红书")
    size.add_argument("--no-restart-app", action="store_true", help="如果估算前小红书在运行，完成后也不重新拉起")

    backup = subparsers.add_parser("backup", help="备份某台云机的小红书应用数据")
    backup.add_argument("--cloud-name", required=True, help="云机名称")
    backup.add_argument(
        "--output-dir",
        default=str(DEFAULT_OUTPUT_ROOT),
        help="本地输出目录，默认 run-logs/xhs-app-backups",
    )
    backup_external = backup.add_mutually_exclusive_group()
    backup_external.add_argument("--with-external", action="store_true", help="连外置目录一起备份")
    backup_external.add_argument("--no-external", action="store_true", help="只备份私有目录，不含 /sdcard/Android/data")
    backup.add_argument("--no-stop-app", action="store_true", help="备份前不强制关闭小红书")
    backup.add_argument("--no-restart-app", action="store_true", help="如果备份前小红书在运行，完成后也不重新拉起")
    backup_strict = backup.add_mutually_exclusive_group()
    backup_strict.add_argument(
        "--strict-clone",
        dest="strict_clone",
        action="store_true",
        default=True,
        help="按更稳的默认流程，额外抓取并校验严格同构恢复所需设备层字段（默认开启）",
    )
    backup_strict.add_argument(
        "--no-strict-clone",
        dest="strict_clone",
        action="store_false",
        help="关闭严格同构备份字段采集（仅在兼容旧流程时使用）",
    )

    restore = subparsers.add_parser("restore", help="把归档恢复到某台云机")
    restore.add_argument("--cloud-name", required=True, help="目标云机名称")
    restore.add_argument("--archive", required=True, help="本地归档文件路径(.tar.gz)")
    restore.add_argument("--no-stop-app", action="store_true", help="恢复前不强制关闭小红书")
    restore.add_argument("--no-restart-app", action="store_true", help="恢复完成后不重新拉起小红书")
    restore.add_argument(
        "--restore-mode",
        choices=["auto", "standard", "minimal", "fast-safe"],
        default="fast-safe",
        help="恢复模式：fast-safe（默认，更快且保留代理/运行态校验）/ standard（更稳）/ minimal / auto",
    )
    restore.add_argument(
        "--apply-host-model",
        action="store_true",
        help="恢复时按 manifest 切换 MYT 主机机型（较激进，可能重置运行环境）",
    )
    restore.add_argument(
        "--allow-identity-mismatch",
        action="store_true",
        help="显式允许跨账号恢复（危险；默认拒绝把 A 号数据恢复到 B 号云机）",
    )
    restore.add_argument("--proxy-ip", default=None, help="恢复时显式指定目标出口 IP")
    restore.add_argument("--proxy-port", type=int, default=None, help="恢复时显式指定目标出口端口")
    restore.add_argument("--proxy-username", default="", help="恢复时显式指定目标出口用户名")
    restore.add_argument("--proxy-password", default="", help="恢复时显式指定目标出口密码")
    restore.add_argument("--proxy-type", type=int, default=2, help="恢复时显式指定目标出口类型，默认 socks5")
    restore.add_argument("--proxy-target-region", action="append", default=[], help="恢复时奔富换线目标省份/地区，可重复传")
    restore.add_argument("--proxy-target-city", action="append", default=[], help="恢复时奔富换线目标城市，可重复传")
    restore_strict = restore.add_mutually_exclusive_group()
    restore_strict.add_argument(
        "--strict-clone",
        dest="strict_clone",
        action="store_true",
        default=True,
        help="按严格同构模式恢复：强制回放机型/设备层/权限/代理并做严格比对（默认开启）",
    )
    restore_strict.add_argument(
        "--no-strict-clone",
        dest="strict_clone",
        action="store_false",
        help="关闭严格同构恢复（仅在兼容旧包或排障时使用）",
    )
    restore_clear = restore.add_mutually_exclusive_group()
    restore_clear.add_argument("--clear-existing", action="store_true", help="恢复前先清理目标里的对应数据")
    restore_clear.add_argument("--no-clear-existing", action="store_true", help="恢复时只覆盖归档里的文件，不主动清理旧数据")

    verify = subparsers.add_parser("verify", help="校验某台云机上的小红书恢复状态")
    verify.add_argument("--cloud-name", required=True, help="目标云机名称")
    verify.add_argument("--archive", help="可选：传入备份归档，按 manifest 校验恢复文件/源快照")
    verify.add_argument(
        "--verify-mode",
        choices=["quick", "full", "strict"],
        default="quick",
        help="quick（默认）只做轻量校验；full 会补做更多运行态校验；strict 会进一步做严格同构比对",
    )
    verify.add_argument("--launch-app", action="store_true", help="校验时如未运行则尝试拉起小红书")

    migrate = subparsers.add_parser("migrate", help="执行一键 cutover：备份源机、停源机、启动目标机、恢复并验收")
    migrate.add_argument("--source-cloud-name", required=True, help="源云机名称")
    migrate.add_argument("--target-cloud-name", required=True, help="目标云机名称")
    migrate.add_argument("--target-index", type=int, default=None, help="当目标云机不存在时，在该坑位创建全新云机")
    migrate.add_argument(
        "--output-dir",
        default=str(DEFAULT_OUTPUT_ROOT),
        help="本地输出目录，默认 run-logs/xhs-app-backups",
    )
    migrate_external = migrate.add_mutually_exclusive_group()
    migrate_external.add_argument("--with-external", action="store_true", help="连外置目录一起迁移")
    migrate_external.add_argument("--no-external", action="store_true", help="只迁移私有目录，不含 /sdcard/Android/data")
    migrate.add_argument("--no-stop-app", action="store_true", help="备份/恢复前不强制关闭小红书")
    migrate.add_argument("--no-restart-app", action="store_true", help="恢复完成后不重新拉起小红书")
    migrate.add_argument(
        "--restore-mode",
        choices=["auto", "standard", "minimal", "fast-safe"],
        default="fast-safe",
        help="恢复阶段使用的模式：fast-safe（默认，更快且保留代理/运行态校验）/ standard / minimal / auto",
    )
    migrate.add_argument(
        "--apply-host-model",
        action="store_true",
        help="恢复时按 manifest 切换 MYT 主机机型（较激进）",
    )
    migrate_strict = migrate.add_mutually_exclusive_group()
    migrate_strict.add_argument(
        "--strict-clone",
        dest="strict_clone",
        action="store_true",
        default=True,
        help="启用严格同构迁移：要求备份字段完整，并在恢复后做严格比对（默认开启）",
    )
    migrate_strict.add_argument(
        "--no-strict-clone",
        dest="strict_clone",
        action="store_false",
        help="关闭严格同构迁移（仅在兼容旧包或排障时使用）",
    )
    migrate.add_argument(
        "--allow-identity-mismatch",
        action="store_true",
        help="显式允许源/目标云机名称不同导致的账号校验不一致",
    )
    migrate.add_argument(
        "--keep-source-running",
        action="store_true",
        help="迁移后不自动停源机（不推荐，会增加双端在线风险）",
    )
    migrate.add_argument(
        "--no-clear-existing",
        action="store_true",
        help="恢复时只覆盖归档里的文件，不主动清理旧数据",
    )
    migrate.add_argument(
        "--allow-existing-target-cloud",
        action="store_true",
        help="显式允许复用已存在的目标云机；默认拒绝，避免误动已有小红书云机",
    )
    migrate.add_argument(
        "--install-apk-path",
        default=None,
        help="当新云机未安装小红书时，先用该 APK 安装；默认尝试 tmp/apk_inspect/xhs_base.apk",
    )
    migrate.add_argument(
        "--allow-create-from-image",
        action="store_true",
        help="显式允许在目标不存在时按镜像创建空白新云机；默认禁止，避免误绕过你的整机好备份导入链路",
    )

    return parser


def main() -> int:
    args = build_parser().parse_args()
    runtime = None
    if args.command in {"size", "backup", "restore", "verify"}:
        runtime = XHSAppBackupRestoreService.resolve_cloud_runtime(args.host_api_url, args.cloud_name)

    if args.command == "size":
        profile = DEFAULT_BACKUP_PROFILE
        result = XHSAppBackupRestoreService.estimate_xhs_app_backup_size(
            runtime,
            profile=profile,
            include_external=_resolve_include_external(args),
            stop_app=not args.no_stop_app,
            restart_app=not args.no_restart_app,
        )
        print(pretty(result))
        return 0

    if args.command == "backup":
        profile = DEFAULT_BACKUP_PROFILE
        result = XHSAppBackupRestoreService.backup_xhs_app_data(
            runtime,
            output_dir=Path(args.output_dir),
            profile=profile,
            include_external=_resolve_include_external(args),
            stop_app=not args.no_stop_app,
            restart_app=not args.no_restart_app,
            strict_clone=bool(args.strict_clone),
        )
        print(pretty(result))
        return 0

    if args.command == "restore":
        clear_existing = True if args.clear_existing else (False if args.no_clear_existing else None)
        proxy_override = None
        if args.proxy_ip and args.proxy_port:
            proxy_override = {
                "ip": str(args.proxy_ip).strip(),
                "port": int(args.proxy_port),
                "username": str(args.proxy_username or "").strip(),
                "password": str(args.proxy_password or "").strip(),
                "type": int(args.proxy_type or 2),
                "scheme": "socks5" if int(args.proxy_type or 2) == 2 else "",
            }
        result = XHSAppBackupRestoreService.restore_xhs_app_data(
            runtime,
            Path(args.archive),
            stop_app=not args.no_stop_app,
            restart_app=not args.no_restart_app,
            clear_existing=clear_existing,
            apply_host_model=bool(args.apply_host_model),
            allow_identity_mismatch=bool(args.allow_identity_mismatch),
            proxy_override=proxy_override,
            proxy_target_regions=args.proxy_target_region,
            proxy_target_cities=args.proxy_target_city,
            strict_clone=bool(args.strict_clone),
            restore_mode=str(args.restore_mode or "auto"),
        )
        print(pretty(result))
        return 0

    if args.command == "verify":
        archive_path = Path(args.archive) if args.archive else None
        result = XHSAppBackupRestoreService.verify_xhs_app_restore(
            runtime,
            archive_path=archive_path,
            verify_mode=str(args.verify_mode or "quick"),
            launch_app=bool(args.launch_app),
        )
        print(pretty(result))
        return 0

    if args.command == "migrate":
        migrate_started_at = datetime.now()
        profile = DEFAULT_BACKUP_PROFILE
        target_item = _host_find_item(args.host_api_url, args.target_cloud_name)
        if target_item and not args.allow_existing_target_cloud:
            raise RuntimeError(
                f"目标云机 {args.target_cloud_name} 已存在；为避免误动已有小红书云机，已中止。"
                " 如确实要复用旧目标，请显式传 --allow-existing-target-cloud。"
            )
        if target_item is None and not args.allow_create_from_image:
            raise RuntimeError(
                "目标云机不存在；为避免误用空镜像新建云机，已中止。"
                "请改用 /Users/qian/Downloads/魔云腾/import_cloud_from_backup.py，"
                "或显式传 --allow-create-from-image。"
            )
        if target_item is None and not args.target_index:
            raise RuntimeError("目标云机不存在时，必须传 --target-index 创建全新云机")

        source_runtime = XHSAppBackupRestoreService.resolve_cloud_runtime(args.host_api_url, args.source_cloud_name)
        backup_started = datetime.now()
        backup_result = XHSAppBackupRestoreService.backup_xhs_app_data(
            source_runtime,
            output_dir=Path(args.output_dir),
            profile=profile,
            include_external=_resolve_include_external(args),
            stop_app=not args.no_stop_app,
            restart_app=False,
            strict_clone=bool(args.strict_clone),
        )
        backup_finished = datetime.now()

        source_stop_result = None
        source_stop_duration_seconds = None
        if not args.keep_source_running:
            source_stop_started = datetime.now()
            source_stop_result = _host_post_action(args.host_api_url, "stop", args.source_cloud_name)
            _wait_cloud_status(args.host_api_url, args.source_cloud_name, "exited", timeout_seconds=120)
            source_stop_duration_seconds = round((datetime.now() - source_stop_started).total_seconds(), 3)

        target_ready_started = datetime.now()
        created_target = None
        if target_item is None:
            resolved_local_model = _resolve_matching_local_model(
                args.host_api_url,
                str((source_runtime.cloud_item or {}).get("modelPath") or ""),
            )
            created_target = create_cloud(
                args.host_api_url,
                args.target_cloud_name,
                image_url=str((source_runtime.cloud_item or {}).get("image") or ""),
                index_num=int(args.target_index),
                local_model=resolved_local_model,
                auto_samsung=False,
                dns=str((source_runtime.cloud_item or {}).get("dns") or "223.5.5.5"),
                start=True,
            )
            import asyncio

            created_target = asyncio.run(created_target)
        else:
            _host_post_action(args.host_api_url, "start", args.target_cloud_name)
            _wait_cloud_status(args.host_api_url, args.target_cloud_name, "running", timeout_seconds=120)
        target_runtime = _wait_runtime_ready(args.host_api_url, args.target_cloud_name, timeout_seconds=180)
        install_apk_result = None
        target_client = XHSAppBackupRestoreService._client(target_runtime, timeout_seconds=60)
        try:
            package_preflight = XHSAppBackupRestoreService._package_preflight(target_client)
        finally:
            target_client.close()
        if not package_preflight.get("installed"):
            apk_candidate = Path(args.install_apk_path).expanduser() if args.install_apk_path else None
            if apk_candidate is None:
                default_apk = Path(ROOT_DIR) / "tmp" / "apk_inspect" / "xhs_base.apk"
                if default_apk.exists():
                    apk_candidate = default_apk
            if apk_candidate is None or not Path(apk_candidate).exists():
                raise RuntimeError(
                    "新云机未安装小红书，且未找到可安装 APK。请传 --install-apk-path，"
                    "或先准备 /Users/qian/Downloads/魔云腾/tmp/apk_inspect/xhs_base.apk"
                )
            install_apk_result = _install_apk_on_runtime(target_runtime, Path(apk_candidate))
            if not install_apk_result.get("installed"):
                raise RuntimeError(f"新云机安装小红书失败: {json.dumps(install_apk_result, ensure_ascii=False)}")
            target_runtime = _wait_runtime_ready(args.host_api_url, args.target_cloud_name, timeout_seconds=180)
        target_ready_finished = datetime.now()

        restore_started = datetime.now()
        restore_result = XHSAppBackupRestoreService.restore_xhs_app_data(
            target_runtime,
            Path(str(backup_result.get("archive_local_path") or "")),
            stop_app=not args.no_stop_app,
            restart_app=not args.no_restart_app,
            clear_existing=not args.no_clear_existing,
            apply_host_model=bool(args.apply_host_model),
            allow_identity_mismatch=bool(args.allow_identity_mismatch),
            strict_clone=bool(args.strict_clone),
            restore_mode=str(args.restore_mode or "auto"),
        )
        restore_finished = datetime.now()

        post_check = {}
        post_check_started = datetime.now()
        post_check = XHSAppBackupRestoreService.verify_xhs_app_restore(
            target_runtime,
            archive_path=Path(str(backup_result.get("archive_local_path") or "")),
            verify_mode="strict" if args.strict_clone else "quick",
            launch_app=False,
        )
        post_check_finished = datetime.now()
        migrate_finished_at = datetime.now()

        result = {
            "status": "success",
            "source_cloud_name": args.source_cloud_name,
            "target_cloud_name": args.target_cloud_name,
            "profile": profile,
            "started_at": migrate_started_at.isoformat(timespec="seconds"),
            "finished_at": migrate_finished_at.isoformat(timespec="seconds"),
            "duration_seconds": round((migrate_finished_at - migrate_started_at).total_seconds(), 3),
            "phase_timings": {
                "backup_seconds": round((backup_finished - backup_started).total_seconds(), 3),
                "source_stop_seconds": source_stop_duration_seconds,
                "target_ready_seconds": round((target_ready_finished - target_ready_started).total_seconds(), 3),
                "restore_seconds": round((restore_finished - restore_started).total_seconds(), 3),
                "post_check_seconds": round((post_check_finished - post_check_started).total_seconds(), 3),
            },
            "created_target": created_target,
            "install_apk_result": install_apk_result,
            "backup": backup_result,
            "source_stop_result": source_stop_result,
            "restore": restore_result,
            "post_check": post_check,
        }
        print(pretty(result))
        return 0

    raise RuntimeError(f"未知命令: {args.command}")


if __name__ == "__main__":
    raise SystemExit(main())
