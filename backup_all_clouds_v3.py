#!/usr/bin/env python3
"""
Use the Moyunteng V3 host API to export every cloud machine and download the
generated backup archives to a local directory.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests


DEFAULT_HOST_API_URL = os.environ.get("MYT_HOST_API_URL", "http://192.168.2.125:8000")
DEFAULT_OUTPUT_ROOT = Path(os.environ.get("MYT_BACKUP_OUTPUT_ROOT", r"D:\moyunteng_backups"))
CHUNK_SIZE = 8 * 1024 * 1024


def log(message: str) -> None:
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"[{timestamp}] {message}", flush=True)


def ensure_success(payload: Any, context: str) -> Dict[str, Any]:
    if not isinstance(payload, dict):
        raise RuntimeError(f"{context} returned a non-JSON response: {payload!r}")

    code = payload.get("code")
    if code in (0, 200, None):
        return payload

    message = payload.get("message") or payload.get("msg") or payload.get("error") or payload
    raise RuntimeError(f"{context} failed: {message}")


def request_json(
    session: requests.Session,
    method: str,
    url: str,
    *,
    timeout: int,
    **kwargs: Any,
) -> Dict[str, Any]:
    response = session.request(method, url, timeout=timeout, **kwargs)
    response.raise_for_status()
    return ensure_success(response.json(), f"{method} {url}")


def list_clouds(session: requests.Session, host_api_url: str) -> List[Dict[str, Any]]:
    payload = request_json(session, "GET", f"{host_api_url}/android", timeout=30)
    data = payload.get("data") or {}
    items = data.get("list") or []
    return [item for item in items if isinstance(item, dict)]


def export_cloud(
    session: requests.Session,
    host_api_url: str,
    cloud_name: str,
    *,
    timeout: int,
) -> str:
    payload = request_json(
        session,
        "POST",
        f"{host_api_url}/android/export",
        timeout=timeout,
        json={"name": cloud_name},
    )
    data = payload.get("data") or {}
    export_name = data.get("exportName") or payload.get("exportName")
    if not export_name:
        raise RuntimeError(f"POST /android/export returned no exportName for {cloud_name}")
    return str(export_name)


def download_backup(
    session: requests.Session,
    host_api_url: str,
    export_name: str,
    destination: Path,
) -> Dict[str, Optional[int]]:
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp_path = destination.with_suffix(destination.suffix + ".partial")
    if temp_path.exists():
        temp_path.unlink()

    with session.get(
        f"{host_api_url}/backup/download",
        params={"name": export_name},
        stream=True,
        timeout=(30, 3600),
    ) as response:
        response.raise_for_status()

        expected_size_header = response.headers.get("content-length")
        expected_size = int(expected_size_header) if expected_size_header and expected_size_header.isdigit() else None
        downloaded = 0

        with open(temp_path, "wb") as file_obj:
            for chunk in response.iter_content(chunk_size=CHUNK_SIZE):
                if not chunk:
                    continue
                file_obj.write(chunk)
                downloaded += len(chunk)

    temp_path.replace(destination)

    return {
        "expected_size": expected_size,
        "downloaded_size": downloaded,
    }


def summarize_types(clouds: List[Dict[str, Any]]) -> str:
    counter = Counter(str(item.get("androidType") or "UNKNOWN") for item in clouds)
    return ", ".join(f"{name}: {count}" for name, count in sorted(counter.items()))


def summarize_statuses(clouds: List[Dict[str, Any]]) -> str:
    counter = Counter(str(item.get("status") or "UNKNOWN") for item in clouds)
    return ", ".join(f"{name}: {count}" for name, count in sorted(counter.items()))


def write_manifest(path: Path, manifest: Dict[str, Any]) -> None:
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")


def create_output_dir(output_root: Path) -> Path:
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = output_root / f"all_clouds_{timestamp}"
    output_dir.mkdir(parents=True, exist_ok=False)
    return output_dir


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Backup all cloud machines via the Moyunteng V3 host API.")
    parser.add_argument("--host-api-url", default=DEFAULT_HOST_API_URL, help="V3 host API base URL")
    parser.add_argument(
        "--output-root",
        default=str(DEFAULT_OUTPUT_ROOT),
        help="Root directory used to store downloaded backup archives",
    )
    parser.add_argument(
        "--export-timeout",
        type=int,
        default=7200,
        help="Timeout in seconds for a single /android/export request",
    )
    parser.add_argument(
        "--names",
        nargs="*",
        help="Optional cloud names to back up. Defaults to every cloud returned by /android",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()

    session = requests.Session()
    session.trust_env = False

    output_root = Path(args.output_root)
    output_dir = create_output_dir(output_root)
    manifest_path = output_dir / "manifest.json"

    manifest: Dict[str, Any] = {
        "host_api_url": args.host_api_url,
        "started_at": datetime.now().isoformat(timespec="seconds"),
        "output_dir": str(output_dir),
        "clouds": [],
        "summary": {},
    }
    write_manifest(manifest_path, manifest)

    try:
        clouds = list_clouds(session, args.host_api_url)
        if args.names:
            wanted = set(args.names)
            clouds = [item for item in clouds if item.get("name") in wanted]

        if not clouds:
            log("No cloud machines matched the current selection.")
            manifest["finished_at"] = datetime.now().isoformat(timespec="seconds")
            manifest["summary"] = {"success": 0, "failed": 0}
            write_manifest(manifest_path, manifest)
            return 0

        log(f"Host API: {args.host_api_url}")
        log(f"Output directory: {output_dir}")
        log(f"Cloud count: {len(clouds)}")
        log(f"Types: {summarize_types(clouds)}")
        log(f"Statuses: {summarize_statuses(clouds)}")

        success_count = 0
        failed_count = 0

        for index, cloud in enumerate(clouds, start=1):
            cloud_name = str(cloud.get("name"))
            android_type = str(cloud.get("androidType") or "UNKNOWN")
            status = str(cloud.get("status") or "UNKNOWN")

            entry: Dict[str, Any] = {
                "name": cloud_name,
                "androidType": android_type,
                "status": status,
                "indexNum": cloud.get("indexNum"),
                "started_at": datetime.now().isoformat(timespec="seconds"),
            }
            manifest["clouds"].append(entry)
            write_manifest(manifest_path, manifest)

            try:
                log(f"[{index}/{len(clouds)}] Exporting {cloud_name} ({android_type}, {status})")
                export_started_at = time.time()
                export_name = export_cloud(
                    session,
                    args.host_api_url,
                    cloud_name,
                    timeout=args.export_timeout,
                )
                export_elapsed = round(time.time() - export_started_at, 2)
                entry["exportName"] = export_name
                entry["export_elapsed_seconds"] = export_elapsed
                log(f"[{index}/{len(clouds)}] Export ready: {export_name} ({export_elapsed}s)")

                destination = output_dir / export_name
                entry["localPath"] = str(destination)

                log(f"[{index}/{len(clouds)}] Downloading to {destination}")
                download_started_at = time.time()
                download_result = download_backup(session, args.host_api_url, export_name, destination)
                download_elapsed = round(time.time() - download_started_at, 2)
                actual_size = destination.stat().st_size

                entry["download_elapsed_seconds"] = download_elapsed
                entry["downloaded_size_bytes"] = actual_size
                entry["expected_size_bytes"] = download_result["expected_size"]
                entry["result"] = "success"
                entry["finished_at"] = datetime.now().isoformat(timespec="seconds")

                success_count += 1
                size_gb = actual_size / 1024 / 1024 / 1024
                log(
                    f"[{index}/{len(clouds)}] Completed {cloud_name}: "
                    f"{destination.name} ({size_gb:.2f} GB, {download_elapsed}s)"
                )
            except Exception as exc:  # noqa: BLE001
                failed_count += 1
                entry["result"] = "failed"
                entry["error"] = str(exc)
                entry["finished_at"] = datetime.now().isoformat(timespec="seconds")
                log(f"[{index}/{len(clouds)}] Failed {cloud_name}: {exc}")
            finally:
                write_manifest(manifest_path, manifest)

        manifest["finished_at"] = datetime.now().isoformat(timespec="seconds")
        manifest["summary"] = {
            "success": success_count,
            "failed": failed_count,
            "total": len(clouds),
        }
        write_manifest(manifest_path, manifest)

        log(
            f"Finished. Success: {success_count}, failed: {failed_count}, "
            f"manifest: {manifest_path}"
        )
        return 0 if failed_count == 0 else 1
    finally:
        session.close()


if __name__ == "__main__":
    sys.exit(main())
