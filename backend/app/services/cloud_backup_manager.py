from __future__ import annotations

import asyncio
import hashlib
import json
import re
import uuid
from collections import Counter
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx
from loguru import logger

from app.config import get_settings
from app.services.realtime_updates import push_backup_job_update
from app.services.xhs_backup_snapshot import (
    build_device_payload_from_cloud_item,
    capture_xhs_readonly_snapshot,
)


PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_BACKUP_ROOT = PROJECT_ROOT / "run-logs" / "cloud-backups"
MANIFEST_FILE_NAME = "manifest.json"
ARCHIVES_DIR_NAME = "archives"
CHUNK_SIZE = 2 * 1024 * 1024
PROGRESS_EMIT_BYTES = 64 * 1024 * 1024
MAX_LOG_ENTRIES = 200


class CloudBackupManager:
    def __init__(self) -> None:
        settings = get_settings()
        configured_root = str(getattr(settings, "MYT_BACKUP_OUTPUT_ROOT", "") or "").strip()
        self.output_root = (
            Path(configured_root).expanduser()
            if configured_root
            else DEFAULT_BACKUP_ROOT
        )
        if not self.output_root.is_absolute():
            self.output_root = (PROJECT_ROOT / self.output_root).resolve()

        self.jobs_root = self.output_root / "jobs"
        self.jobs_root.mkdir(parents=True, exist_ok=True)

        self._jobs: Dict[str, Dict[str, Any]] = {}
        self._job_queue: Optional[asyncio.Queue[str]] = None
        self._worker_task: Optional[asyncio.Task[None]] = None
        self._lock = asyncio.Lock()

        self._load_jobs_from_disk()

    @staticmethod
    def _now() -> str:
        return datetime.now().isoformat(timespec="seconds")

    @staticmethod
    def _sanitize_label(label: str) -> str:
        normalized = re.sub(r"[^\w\-.]+", "-", str(label or "").strip(), flags=re.UNICODE)
        normalized = normalized.strip("-._")
        return normalized[:80] or "cloud-backup"

    def _manifest_path(self, job: Dict[str, Any]) -> Path:
        return Path(job["job_dir"]) / MANIFEST_FILE_NAME

    def _archives_dir(self, job: Dict[str, Any]) -> Path:
        return Path(job["job_dir"]) / ARCHIVES_DIR_NAME

    def _load_jobs_from_disk(self) -> None:
        for manifest_path in sorted(self.jobs_root.glob(f"*/{MANIFEST_FILE_NAME}")):
            try:
                payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"加载备份清单失败: {manifest_path} - {exc}")
                continue

            if not isinstance(payload, dict):
                continue

            job_id = str(payload.get("job_id") or "")
            if not job_id:
                continue

            status = str(payload.get("status") or "").lower()
            if status in {"queued", "running"}:
                payload["status"] = "interrupted"
                payload["finished_at"] = payload.get("finished_at") or self._now()
                self._append_log_local(payload, "warning", "服务重启，原运行中的备份任务已标记为 interrupted。")
                self._write_manifest(payload)

            self._jobs[job_id] = payload

    def _write_manifest(self, job: Dict[str, Any]) -> None:
        manifest_path = self._manifest_path(job)
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps(job, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _append_log_local(self, job: Dict[str, Any], level: str, message: str) -> None:
        logs = job.setdefault("logs", [])
        logs.append(
            {
                "timestamp": self._now(),
                "level": level,
                "message": message,
            }
        )
        if len(logs) > MAX_LOG_ENTRIES:
            del logs[:-MAX_LOG_ENTRIES]

    def _with_urls(self, job: Dict[str, Any]) -> Dict[str, Any]:
        payload = deepcopy(job)
        job_id = payload["job_id"]
        payload["manifest_url"] = f"/api/v1/backups/jobs/{job_id}/manifest"

        for item in payload.get("items", []):
            artifact_name = item.get("artifact_name")
            if artifact_name:
                item["download_url"] = f"/api/v1/backups/jobs/{job_id}/files/{quote(str(artifact_name), safe='')}"
            xhs_snapshot = item.get("xhs_snapshot")
            if isinstance(xhs_snapshot, dict):
                xhs_artifact_name = xhs_snapshot.get("artifact_name")
                if xhs_artifact_name:
                    xhs_snapshot["download_url"] = (
                        f"/api/v1/backups/jobs/{job_id}/files/{quote(str(xhs_artifact_name), safe='')}"
                    )
        return payload

    async def _capture_xhs_snapshot(
        self,
        job: Dict[str, Any],
        cloud: Dict[str, Any],
        *,
        cloud_name: str,
    ) -> Dict[str, Any]:
        artifact_basename = (
            f"{self._sanitize_label(cloud_name)}-source-xhs-{datetime.now().strftime('%Y%m%d_%H%M%S')}"
        )
        device_payload = build_device_payload_from_cloud_item(
            cloud,
            str(job.get("host_api_url") or ""),
            unique_suffix=f"{job.get('job_id')}:{cloud_name}",
        )
        return await asyncio.to_thread(
            capture_xhs_readonly_snapshot,
            device_payload,
            artifact_dir=self._archives_dir(job),
            artifact_basename=artifact_basename,
            include_databases=True,
            scan_namespace="moyunteng_xhs_backup_source",
        )

    async def _save_job(self, job_id: str, *, broadcast: bool = True) -> Dict[str, Any]:
        async with self._lock:
            job = self._jobs[job_id]
            self._write_manifest(job)
            snapshot = self._with_urls(job)

        if broadcast:
            await push_backup_job_update(snapshot)
        return snapshot

    async def _append_log(self, job_id: str, level: str, message: str, *, broadcast: bool = True) -> Dict[str, Any]:
        async with self._lock:
            job = self._jobs[job_id]
            self._append_log_local(job, level, message)
            self._write_manifest(job)
            snapshot = self._with_urls(job)

        if broadcast:
            await push_backup_job_update(snapshot)
        return snapshot

    async def _update_job(self, job_id: str, *, broadcast: bool = True, **updates: Any) -> Dict[str, Any]:
        async with self._lock:
            job = self._jobs[job_id]
            job.update(updates)
            self._write_manifest(job)
            snapshot = self._with_urls(job)

        if broadcast:
            await push_backup_job_update(snapshot)
        return snapshot

    async def _upsert_item(
        self,
        job_id: str,
        cloud_name: str,
        updates: Dict[str, Any],
        *,
        broadcast: bool = True,
    ) -> Dict[str, Any]:
        async with self._lock:
            job = self._jobs[job_id]
            items = job.setdefault("items", [])
            item = next((entry for entry in items if entry.get("cloud_name") == cloud_name), None)
            if item is None:
                item = {"cloud_name": cloud_name}
                items.append(item)

            item.update(updates)

            success_count = sum(1 for entry in items if entry.get("status") == "success")
            failed_count = sum(1 for entry in items if entry.get("status") == "failed")
            total_count = int(job.get("total_count") or 0)
            processed = success_count + failed_count
            progress = round((processed / total_count) * 100, 2) if total_count else 0

            job["success_count"] = success_count
            job["failed_count"] = failed_count
            job["progress_percentage"] = progress

            self._write_manifest(job)
            snapshot = self._with_urls(job)

        if broadcast:
            await push_backup_job_update(snapshot)
        return snapshot

    async def list_jobs(self, limit: int = 30) -> List[Dict[str, Any]]:
        async with self._lock:
            jobs = [self._with_urls(job) for job in self._jobs.values()]

        jobs.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        return jobs[:limit]

    async def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        async with self._lock:
            job = self._jobs.get(job_id)
            return self._with_urls(job) if job else None

    async def start_job(
        self,
        *,
        mode: str,
        cloud_names: Optional[List[str]] = None,
        label: Optional[str] = None,
        export_timeout: int = 7200,
        host_api_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        selected_names = [str(name).strip() for name in (cloud_names or []) if str(name).strip()]
        normalized_mode = str(mode or "").lower()
        if normalized_mode not in {"single", "batch", "all"}:
            raise ValueError("不支持的备份模式。")

        if normalized_mode == "single" and len(selected_names) != 1:
            raise ValueError("单机备份必须且只能传入一个云机名称。")

        if normalized_mode == "batch" and not selected_names:
            raise ValueError("批量备份至少需要一个云机名称。")

        settings = get_settings()
        resolved_host_api_url = str(host_api_url or settings.MYT_HOST_API_URL).rstrip("/")
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        job_id = f"backup_{uuid.uuid4().hex[:10]}"
        job_label = label or f"{normalized_mode}-{timestamp}"
        job_dir = self.jobs_root / f"{timestamp}_{self._sanitize_label(job_label)}_{job_id}"
        archives_dir = job_dir / ARCHIVES_DIR_NAME
        archives_dir.mkdir(parents=True, exist_ok=True)

        job = {
            "job_id": job_id,
            "label": job_label,
            "mode": normalized_mode,
            "status": "queued",
            "host_api_url": resolved_host_api_url,
            "export_timeout": export_timeout,
            "requested_cloud_names": selected_names,
            "job_dir": str(job_dir),
            "archives_dir": str(archives_dir),
            "created_at": self._now(),
            "started_at": None,
            "finished_at": None,
            "current_cloud_name": None,
            "total_count": 0,
            "success_count": 0,
            "failed_count": 0,
            "progress_percentage": 0,
            "summary": {},
            "items": [],
            "logs": [],
        }

        self._append_log_local(job, "info", "备份任务已创建，等待执行。")

        async with self._lock:
            self._jobs[job_id] = job
            self._write_manifest(job)

            if self._job_queue is None:
                self._job_queue = asyncio.Queue()
            await self._job_queue.put(job_id)

        await push_backup_job_update(self._with_urls(job))
        self._ensure_worker()
        return await self.get_job(job_id) or self._with_urls(job)

    def _ensure_worker(self) -> None:
        if self._worker_task is None or self._worker_task.done():
            self._worker_task = asyncio.create_task(self._job_worker())

    async def _job_worker(self) -> None:
        if self._job_queue is None:
            return

        while not self._job_queue.empty():
            job_id = await self._job_queue.get()
            try:
                await self._run_job(job_id)
            except Exception as exc:  # noqa: BLE001
                logger.exception(f"备份任务执行失败: {job_id} - {exc}")
                await self._append_log(job_id, "error", f"任务失败: {exc}")
                await self._update_job(
                    job_id,
                    status="failed",
                    finished_at=self._now(),
                    current_cloud_name=None,
                    broadcast=True,
                )
            finally:
                self._job_queue.task_done()

    async def _run_job(self, job_id: str) -> None:
        job = await self.get_job(job_id)
        if not job:
            return

        await self._update_job(
            job_id,
            status="running",
            started_at=self._now(),
            finished_at=None,
            progress_percentage=0,
            success_count=0,
            failed_count=0,
        )
        await self._append_log(job_id, "info", f"开始执行备份任务，模式为 {job['mode']}。")

        async with httpx.AsyncClient(trust_env=False) as client:
            clouds = await self._list_clouds(client, job["host_api_url"])
            if job["mode"] == "all":
                requested_names = [str(item.get("name") or "") for item in clouds if item.get("name")]
            else:
                requested_names = job.get("requested_cloud_names", [])

            clouds_by_name = {
                str(item.get("name")): item
                for item in clouds
                if isinstance(item, dict) and item.get("name")
            }

            selected_clouds = [clouds_by_name[name] for name in requested_names if name in clouds_by_name]
            missing_names = [name for name in requested_names if name not in clouds_by_name]

            type_summary = Counter(str(item.get("androidType") or "UNKNOWN") for item in selected_clouds)
            status_summary = Counter(str(item.get("status") or "UNKNOWN") for item in selected_clouds)

            await self._update_job(
                job_id,
                total_count=len(selected_clouds) + len(missing_names),
                summary={
                    "types": dict(sorted(type_summary.items())),
                    "statuses": dict(sorted(status_summary.items())),
                },
            )

            await self._append_log(
                job_id,
                "info",
                f"已识别 {len(selected_clouds)} 台可备份云机，缺失 {len(missing_names)} 台。",
            )

            for missing_name in missing_names:
                await self._upsert_item(
                    job_id,
                    missing_name,
                    {
                        "cloud_name": missing_name,
                        "status": "failed",
                        "started_at": self._now(),
                        "finished_at": self._now(),
                        "error": "官方主机接口中未找到该云机。",
                    },
                )
                await self._append_log(job_id, "warning", f"{missing_name} 未出现在官方主机接口列表中，已跳过。")

            if not selected_clouds and not missing_names:
                await self._append_log(job_id, "warning", "当前没有可备份的云机。")
                await self._update_job(
                    job_id,
                    status="completed",
                    finished_at=self._now(),
                    current_cloud_name=None,
                    progress_percentage=100,
                )
                return

            for index, cloud in enumerate(selected_clouds, start=1):
                cloud_name = str(cloud.get("name"))
                android_type = str(cloud.get("androidType") or "UNKNOWN")
                current_status = str(cloud.get("status") or "UNKNOWN")

                await self._update_job(job_id, current_cloud_name=cloud_name)
                await self._upsert_item(
                    job_id,
                    cloud_name,
                    {
                        "cloud_name": cloud_name,
                        "android_type": android_type,
                        "source_status": current_status,
                        "index_num": cloud.get("indexNum"),
                        "source_runtime_ip": cloud.get("ip"),
                        "source_proxy_ip": cloud.get("s5IP"),
                        "source_proxy_port": cloud.get("s5Port"),
                        "source_proxy_type": cloud.get("s5Type"),
                        "status": "running",
                        "started_at": self._now(),
                        "downloaded_size_bytes": 0,
                        "expected_size_bytes": None,
                        "download_percentage": 0,
                        "error": None,
                    },
                )
                await self._append_log(
                    job_id,
                    "info",
                    f"[{index}/{len(selected_clouds)}] 开始导出 {cloud_name} ({android_type}, {current_status})。",
                )

                try:
                    xhs_snapshot = await self._capture_xhs_snapshot(job, cloud, cloud_name=cloud_name)
                    await self._upsert_item(
                        job_id,
                        cloud_name,
                        {
                            "xhs_snapshot": xhs_snapshot,
                        },
                    )
                    if xhs_snapshot.get("status") == "success":
                        owner_profile = xhs_snapshot.get("owner_profile") or {}
                        owner_uid = owner_profile.get("owner_user_id") or "未识别到小红书号"
                        await self._append_log(
                            job_id,
                            "info",
                            f"{cloud_name} 小红书只读快照已完成：{owner_uid}。",
                        )
                    elif xhs_snapshot.get("warnings"):
                        await self._append_log(
                            job_id,
                            "warning",
                            f"{cloud_name} 小红书快照存在告警：{'；'.join(xhs_snapshot.get('warnings') or [])}",
                        )

                    export_name = await self._export_cloud(
                        client,
                        job["host_api_url"],
                        cloud_name,
                        timeout=job["export_timeout"],
                    )
                    destination = self._archives_dir(job) / export_name

                    await self._upsert_item(
                        job_id,
                        cloud_name,
                        {
                            "export_name": export_name,
                            "artifact_name": export_name,
                            "local_path": str(destination),
                        },
                    )
                    await self._append_log(job_id, "info", f"{cloud_name} 导出成功，开始下载 {export_name}。")

                    download_result = await self._download_backup(
                        client,
                        job_id=job_id,
                        cloud_name=cloud_name,
                        host_api_url=job["host_api_url"],
                        export_name=export_name,
                        destination=destination,
                    )

                    await self._upsert_item(
                        job_id,
                        cloud_name,
                        {
                            "status": "success",
                            "finished_at": self._now(),
                            "downloaded_size_bytes": download_result["downloaded_size"],
                            "expected_size_bytes": download_result["expected_size"],
                            "download_percentage": 100,
                            "sha256": download_result["sha256"],
                            "local_path": str(destination),
                        },
                    )
                    size_gb = download_result["downloaded_size"] / 1024 / 1024 / 1024
                    await self._append_log(
                        job_id,
                        "info",
                        f"{cloud_name} 备份完成，文件大小 {size_gb:.2f} GB。",
                    )
                except Exception as exc:  # noqa: BLE001
                    await self._upsert_item(
                        job_id,
                        cloud_name,
                        {
                            "status": "failed",
                            "finished_at": self._now(),
                            "error": str(exc),
                        },
                    )
                    await self._append_log(job_id, "error", f"{cloud_name} 备份失败: {exc}")

        completed_job = await self.get_job(job_id)
        if not completed_job:
            return

        total_count = int(completed_job.get("total_count") or 0)
        success_count = int(completed_job.get("success_count") or 0)
        failed_count = int(completed_job.get("failed_count") or 0)

        if success_count == total_count:
            final_status = "completed"
        elif success_count > 0:
            final_status = "completed_with_errors"
        else:
            final_status = "failed"

        await self._append_log(
            job_id,
            "info",
            f"任务结束，成功 {success_count} 台，失败 {failed_count} 台。",
        )
        await self._update_job(
            job_id,
            status=final_status,
            finished_at=self._now(),
            current_cloud_name=None,
            progress_percentage=100 if total_count else 0,
        )

    async def _request_json(
        self,
        client: httpx.AsyncClient,
        method: str,
        url: str,
        *,
        timeout: float,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        response = await client.request(method, url, timeout=timeout, **kwargs)
        response.raise_for_status()
        payload = response.json()

        if not isinstance(payload, dict):
            raise RuntimeError(f"{method} {url} 返回了非 JSON 对象。")

        code = payload.get("code")
        if code in (0, 200, None):
            return payload

        message = payload.get("message") or payload.get("msg") or payload.get("error") or payload
        raise RuntimeError(f"{method} {url} 失败: {message}")

    async def _list_clouds(self, client: httpx.AsyncClient, host_api_url: str) -> List[Dict[str, Any]]:
        payload = await self._request_json(client, "GET", f"{host_api_url}/android", timeout=30)
        data = payload.get("data") or {}
        items = data.get("list") or []
        return [item for item in items if isinstance(item, dict)]

    async def _export_cloud(
        self,
        client: httpx.AsyncClient,
        host_api_url: str,
        cloud_name: str,
        *,
        timeout: int,
    ) -> str:
        payload = await self._request_json(
            client,
            "POST",
            f"{host_api_url}/android/export",
            timeout=float(timeout),
            json={"name": cloud_name},
        )
        data = payload.get("data") or {}
        export_name = data.get("exportName") or payload.get("exportName")
        if not export_name:
            raise RuntimeError(f"{cloud_name} 导出成功，但没有返回 exportName。")
        return str(export_name)

    async def _download_backup(
        self,
        client: httpx.AsyncClient,
        *,
        job_id: str,
        cloud_name: str,
        host_api_url: str,
        export_name: str,
        destination: Path,
    ) -> Dict[str, Any]:
        destination.parent.mkdir(parents=True, exist_ok=True)
        temp_path = destination.with_suffix(destination.suffix + ".partial")
        if temp_path.exists():
            temp_path.unlink()

        downloaded = 0
        expected_size: Optional[int] = None
        sha256 = hashlib.sha256()
        last_emitted = 0

        async with client.stream(
            "GET",
            f"{host_api_url}/backup/download",
            params={"name": export_name},
            timeout=httpx.Timeout(connect=30, write=30, read=None, pool=None),
        ) as response:
            response.raise_for_status()
            header = response.headers.get("content-length")
            expected_size = int(header) if header and header.isdigit() else None

            with open(temp_path, "wb") as file_obj:
                async for chunk in response.aiter_bytes(chunk_size=CHUNK_SIZE):
                    if not chunk:
                        continue
                    file_obj.write(chunk)
                    downloaded += len(chunk)
                    sha256.update(chunk)

                    should_emit = downloaded == expected_size if expected_size else False
                    if not should_emit and downloaded - last_emitted >= PROGRESS_EMIT_BYTES:
                        should_emit = True

                    if should_emit:
                        percentage = round((downloaded / expected_size) * 100, 2) if expected_size else None
                        await self._upsert_item(
                            job_id,
                            cloud_name,
                            {
                                "downloaded_size_bytes": downloaded,
                                "expected_size_bytes": expected_size,
                                "download_percentage": percentage,
                            },
                        )
                        last_emitted = downloaded

        temp_path.replace(destination)
        return {
            "expected_size": expected_size,
            "downloaded_size": downloaded,
            "sha256": sha256.hexdigest(),
        }

    async def get_manifest_path(self, job_id: str) -> Optional[Path]:
        async with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            path = self._manifest_path(job)
            return path if path.exists() else None

    async def get_artifact_path(self, job_id: str, artifact_name: str) -> Optional[Path]:
        async with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None
            archives_dir = self._archives_dir(job).resolve()

        candidate = (archives_dir / artifact_name).resolve()
        if candidate != archives_dir and archives_dir not in candidate.parents:
            return None
        return candidate if candidate.exists() and candidate.is_file() else None

    async def resolve_backup_item(
        self,
        job_id: str,
        artifact_name: str,
    ) -> tuple[Optional[Dict[str, Any]], Optional[Path], Optional[Dict[str, Any]]]:
        async with self._lock:
            job = self._jobs.get(job_id)
            if not job:
                return None, None, None
            item = next(
                (
                    deepcopy(entry)
                    for entry in job.get("items", [])
                    if str(entry.get("artifact_name") or "") == str(artifact_name or "")
                ),
                None,
            )
            archives_dir = self._archives_dir(job).resolve()
            snapshot = self._with_urls(job)

        if item is None:
            return None, None, snapshot

        candidate = (archives_dir / artifact_name).resolve()
        if candidate != archives_dir and archives_dir not in candidate.parents:
            return item, None, snapshot
        return item, candidate if candidate.exists() and candidate.is_file() else None, snapshot


backup_manager = CloudBackupManager()
