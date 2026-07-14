from __future__ import annotations

import hashlib
import json
import re
import socket
import zipfile
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from loguru import logger

from app.config import get_settings
from app.services.device_manager import DeviceManager
from app.services.moyunteng_endpoint_resolver import resolve_device_host
from app.services.xhs_readonly_scan import MESSAGE_CENTER_LOG_ROOT, XHSReadonlyScanService

DEVICE_API_PRECHECK_TIMEOUT_SECONDS = 2.5
DEFAULT_SCAN_TIMEOUT_SECONDS = 8
PORT_CANDIDATES = (
    "9082/tcp",
    "3001/tcp",
    "10000/tcp",
    "api/tcp",
)
SAFE_NAME_RE = re.compile(r"[^\w\-.]+", re.UNICODE)


def sanitize_label(value: Any, *, default: str = "xhs-snapshot", max_length: int = 96) -> str:
    text = SAFE_NAME_RE.sub("-", str(value or "").strip())
    text = text.strip("-._")
    return (text[:max_length] or default)


def stable_positive_int(*parts: Any) -> int:
    payload = "||".join(str(part or "") for part in parts)
    digest = hashlib.sha1(payload.encode("utf-8", errors="ignore")).hexdigest()[:8]
    value = int(digest, 16) % 2_147_483_647
    return value or 1


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(2 * 1024 * 1024), b""):
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def extract_host_port(item: dict[str, Any], container_port: str) -> Optional[int]:
    bindings = (item.get("portBindings") or {}).get(container_port) or []
    if not bindings:
        return None
    try:
        return int(bindings[0].get("HostPort"))
    except Exception:
        return None


def build_device_payload_from_cloud_item(
    cloud_item: dict[str, Any],
    host_api_url: str,
    *,
    unique_suffix: Optional[str] = None,
) -> Optional[dict[str, Any]]:
    name = str(cloud_item.get("name") or "").strip()
    if not name:
        return None

    parsed = urlparse(str(host_api_url or "").strip())
    source_host_ip = parsed.hostname or get_settings().MYT_HOST_IP
    api_port = None
    for candidate in PORT_CANDIDATES:
        api_port = extract_host_port(cloud_item, candidate)
        if api_port:
            break
    if not source_host_ip or not api_port:
        return None
    # Important for multi-box runs: when the caller explicitly passes a host API
    # URL (for example http://192.168.2.106:8000), the runtime must stay pinned
    # to that box.  The generic endpoint resolver may otherwise prefer the
    # globally configured LAN host (currently the old box, 192.168.2.125) when
    # the same ADB/API ports are reachable there, which makes backup validation
    # silently inspect the wrong cloud machine.
    host_ip = source_host_ip

    android_type = str(cloud_item.get("androidType") or "").strip().upper()
    api_version = "v3" if android_type == "V3" else "v2"
    seed = unique_suffix or name

    return {
        "id": stable_positive_int(source_host_ip or host_ip, name, api_port, seed),
        "device_id": str(cloud_item.get("id") or name),
        "device_name": name,
        "ip_address": host_ip,
        "source_ip_address": source_host_ip,
        "port": api_port,
        "api_version": api_version,
        "v3_bridged_mode": bool(api_port == 9082),
        "status": str(cloud_item.get("status") or "").lower(),
        "runtime_ip": cloud_item.get("ip"),
        "slot_index": cloud_item.get("indexNum"),
        "android_type": android_type or None,
        "cloud_name": name,
    }


def is_device_api_reachable(device_payload: dict[str, Any], timeout_seconds: float = DEVICE_API_PRECHECK_TIMEOUT_SECONDS) -> bool:
    host = str(device_payload.get("ip_address") or "").strip()
    port = device_payload.get("port")
    if not host or not port:
        return False
    try:
        host = resolve_device_host(host, int(port))
    except Exception:
        host = str(host or "").strip()
    try:
        with socket.create_connection((host, int(port)), timeout=timeout_seconds):
            return True
    except Exception:
        return False


def build_device_client(device_payload: dict[str, Any], timeout_seconds: int = DEFAULT_SCAN_TIMEOUT_SECONDS) -> Any:
    dummy = type("ReadonlyDevicePayload", (), device_payload)
    return DeviceManager.get_api_client(dummy, timeout=max(int(timeout_seconds or DEFAULT_SCAN_TIMEOUT_SECONDS), 3))


def _build_remote_export_dir(scan_namespace: str, scan_label: str) -> str:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return f"/sdcard/Download/{scan_namespace}/{sanitize_label(scan_label, default='cloud')}_{timestamp}"


def _zip_arcname(local_path: Path, *, index: int) -> str:
    try:
        cache_root = MESSAGE_CENTER_LOG_ROOT.resolve()
        resolved = local_path.resolve()
        if resolved == cache_root or cache_root in resolved.parents:
            relative = resolved.relative_to(cache_root).as_posix()
            return f"message-center/{relative}"
    except Exception:
        pass
    return f"files/{index:03d}_{sanitize_label(local_path.name, default='artifact', max_length=120)}"


def _snapshot_has_profile(owner_profile: dict[str, Any]) -> bool:
    return any(
        owner_profile.get(key)
        for key in ("owner_name", "owner_user_id", "owner_avatar_url", "owner_avatar_local_path")
    )


def _normalize_stat_bucket(stats: dict[str, Any], key: str) -> dict[str, int]:
    bucket = stats.get(key) or {}
    return {
        "selected": int(bucket.get("selected") or 0),
        "downloaded": int(bucket.get("downloaded") or 0),
        "reused": int(bucket.get("reused") or 0),
    }


def _pack_sidecar_artifact(
    *,
    artifact_dir: Path,
    artifact_basename: str,
    device_payload: dict[str, Any],
    owner_profile: dict[str, Any],
    warnings: list[str],
    stats: dict[str, Any],
    db_paths: list[Path],
    local_files: list[str],
) -> tuple[Path, list[dict[str, Any]]]:
    artifact_dir.mkdir(parents=True, exist_ok=True)
    artifact_path = artifact_dir / f"{sanitize_label(artifact_basename, default='xhs')}-xhs-sidecar.zip"

    unique_existing_paths: list[Path] = []
    seen: set[str] = set()
    for raw_path in local_files:
        path = Path(raw_path)
        if not path.exists() or not path.is_file():
            continue
        resolved = str(path.resolve())
        if resolved in seen:
            continue
        seen.add(resolved)
        unique_existing_paths.append(path)

    file_entries: list[dict[str, Any]] = []
    metadata = {
        "version": 1,
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "device": {
            "device_name": device_payload.get("device_name"),
            "cloud_name": device_payload.get("cloud_name"),
            "slot_index": device_payload.get("slot_index"),
            "host_ip": device_payload.get("ip_address"),
            "api_port": device_payload.get("port"),
            "api_version": device_payload.get("api_version"),
            "runtime_ip": device_payload.get("runtime_ip"),
        },
        "owner_profile": owner_profile,
        "warnings": warnings,
        "stats": stats,
        "db_basenames": [Path(path).name for path in db_paths],
        "files": file_entries,
    }

    with zipfile.ZipFile(artifact_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for index, path in enumerate(unique_existing_paths, start=1):
            arcname = _zip_arcname(path, index=index)
            file_entries.append(
                {
                    "arcname": arcname,
                    "source_path": str(path),
                    "size_bytes": path.stat().st_size,
                    "sha256": sha256_file(path),
                }
            )
            archive.write(path, arcname=arcname)
        archive.writestr("metadata.json", json.dumps(metadata, ensure_ascii=False, indent=2))

    return artifact_path, file_entries


def capture_xhs_readonly_snapshot(
    device_payload: Optional[dict[str, Any]],
    *,
    artifact_dir: Path,
    artifact_basename: str,
    include_databases: bool = True,
    include_external_text: bool = True,
    include_avatars: bool = False,
    prefer_local_avatar: bool = False,
    scan_namespace: str = "moyunteng_xhs_backup",
) -> dict[str, Any]:
    snapshot: dict[str, Any] = {
        "status": "skipped",
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "owner_profile": {
            "owner_name": None,
            "owner_user_id": None,
            "owner_avatar_url": None,
            "owner_avatar_local_path": None,
        },
        "warnings": [],
        "stats": {},
        "db_basenames": [],
        "local_file_count": 0,
        "has_owner_profile": False,
        "has_private_data": False,
        "has_external_data": False,
        "artifact_name": "",
        "artifact_local_path": "",
        "artifact_sha256": "",
        "artifact_size_bytes": 0,
        "file_manifest": [],
    }

    if not device_payload:
        snapshot["warnings"] = ["未识别到可读取的小红书设备端口，已跳过快照校验。"]
        return snapshot

    if not is_device_api_reachable(device_payload):
        snapshot["warnings"] = ["设备接口不可达，已跳过小红书只读快照。"]
        return snapshot

    client = None
    try:
        client = build_device_client(device_payload)
        remote_export_dir = _build_remote_export_dir(scan_namespace, artifact_basename)
        readonly_result = XHSReadonlyScanService.collect_device_artifacts(
            client,
            device_id=stable_positive_int(device_payload.get("cloud_name"), artifact_basename, device_payload.get("port")),
            remote_export_dir=remote_export_dir,
            initial_owner_profile=snapshot["owner_profile"],
            include_external_text=include_external_text,
            include_avatars=include_avatars,
            prefer_local_avatar=prefer_local_avatar,
            include_databases=include_databases,
        )

        owner_profile = dict(readonly_result.owner_profile or {})
        warnings = list(readonly_result.warnings or [])
        stats = dict(readonly_result.stats or {})
        db_basenames = [Path(path).name for path in readonly_result.db_paths or []]
        local_files = [str(path) for path in readonly_result.local_files or []]

        pref_stats = _normalize_stat_bucket(stats, "pref")
        mmkv_stats = _normalize_stat_bucket(stats, "mmkv")
        database_stats = _normalize_stat_bucket(stats, "database")
        external_text_stats = _normalize_stat_bucket(stats, "external_text")
        avatar_stats = _normalize_stat_bucket(stats, "avatar_candidates")

        has_owner_profile = _snapshot_has_profile(owner_profile)
        has_private_data = any(bucket.get("selected") for bucket in (pref_stats, mmkv_stats, database_stats))
        has_external_data = any(bucket.get("selected") for bucket in (external_text_stats, avatar_stats))

        artifact_path, file_manifest = _pack_sidecar_artifact(
            artifact_dir=artifact_dir,
            artifact_basename=artifact_basename,
            device_payload=device_payload,
            owner_profile=owner_profile,
            warnings=warnings,
            stats=stats,
            db_paths=list(readonly_result.db_paths or []),
            local_files=local_files,
        )

        status = "success"
        if not has_owner_profile and not has_private_data and not has_external_data:
            status = "warning"
            warnings = [*warnings, "未识别到明显的小红书资料特征，请人工确认备份母体是否已登录。"]

        snapshot.update(
            {
                "status": status,
                "owner_profile": owner_profile,
                "warnings": warnings,
                "stats": stats,
                "db_basenames": db_basenames,
                "local_file_count": len(file_manifest),
                "has_owner_profile": has_owner_profile,
                "has_private_data": has_private_data,
                "has_external_data": has_external_data,
                "artifact_name": artifact_path.name,
                "artifact_local_path": str(artifact_path),
                "artifact_sha256": sha256_file(artifact_path),
                "artifact_size_bytes": artifact_path.stat().st_size,
                "file_manifest": file_manifest,
            }
        )
        return snapshot
    except Exception as exc:  # noqa: BLE001
        logger.warning(f"采集小红书只读快照失败: {device_payload.get('device_name')} - {exc}")
        snapshot.update(
            {
                "status": "failed",
                "warnings": [str(exc)],
            }
        )
        return snapshot
    finally:
        if client:
            try:
                client.close()
            except Exception:
                pass


def compare_xhs_snapshots(
    expected_snapshot: Optional[dict[str, Any]],
    actual_snapshot: Optional[dict[str, Any]],
) -> dict[str, Any]:
    expected = dict(expected_snapshot or {})
    actual = dict(actual_snapshot or {})
    matched_fields: list[str] = []
    warnings: list[str] = []

    expected_status = str(expected.get("status") or "").lower()
    actual_status = str(actual.get("status") or "").lower()
    expected_owner = dict(expected.get("owner_profile") or {})
    actual_owner = dict(actual.get("owner_profile") or {})

    if expected_status in {"", "skipped"}:
        return {
            "status": "skipped",
            "matched_fields": [],
            "warnings": ["原备份未生成可用的小红书快照，已跳过导入后比对。"],
            "summary": "原备份缺少小红书快照",
        }

    if actual_status in {"failed", "skipped", ""}:
        reason = "; ".join(actual.get("warnings") or []) or "恢复后未能提取小红书快照"
        return {
            "status": "failed",
            "matched_fields": [],
            "warnings": [reason],
            "summary": "恢复后快照提取失败",
        }

    expected_uid = str(expected_owner.get("owner_user_id") or "").strip()
    actual_uid = str(actual_owner.get("owner_user_id") or "").strip()
    if expected_uid:
        if actual_uid == expected_uid:
            matched_fields.append("owner_user_id")
        else:
            warnings.append(f"小红书号不一致：期望 {expected_uid}，实际 {actual_uid or '未识别'}。")

    expected_name = str(expected_owner.get("owner_name") or "").strip()
    actual_name = str(actual_owner.get("owner_name") or "").strip()
    if expected_name:
        if actual_name == expected_name:
            matched_fields.append("owner_name")
        else:
            warnings.append(f"昵称不一致：期望 {expected_name}，实际 {actual_name or '未识别'}。")

    expected_db_count = len(expected.get("db_basenames") or [])
    actual_db_count = len(actual.get("db_basenames") or [])
    if expected_db_count > 0:
        if actual_db_count > 0:
            matched_fields.append("database_presence")
        else:
            warnings.append("原备份存在小红书数据库，但恢复后未读到数据库文件。")

    if expected.get("has_private_data"):
        if actual.get("has_private_data"):
            matched_fields.append("private_data_presence")
        else:
            warnings.append("原备份包含小红书私有目录痕迹，但恢复后未识别到。")

    if expected.get("has_external_data"):
        if actual.get("has_external_data"):
            matched_fields.append("external_data_presence")
        else:
            warnings.append("原备份包含小红书外置目录痕迹，但恢复后未识别到。")

    if not warnings:
        summary = "小红书快照校验通过"
        status = "success"
    elif any("不一致" in item or "未读到数据库" in item or "未识别到" in item for item in warnings):
        summary = "小红书快照校验失败"
        status = "failed"
    else:
        summary = "小红书快照校验存在告警"
        status = "warning"

    return {
        "status": status,
        "matched_fields": matched_fields,
        "warnings": warnings,
        "summary": summary,
    }
