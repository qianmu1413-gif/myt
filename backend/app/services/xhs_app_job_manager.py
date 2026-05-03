from __future__ import annotations

import asyncio
import json
import re
import uuid
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from loguru import logger

from app.config import get_settings
from app.services.realtime_updates import (
    push_xhs_app_backup_job_update,
    push_xhs_app_backup_snapshot,
)
from app.services.xhs_app_backup_restore import (
    DEFAULT_BACKUP_PROFILE,
    DEFAULT_INCLUDE_EXTERNAL,
    DEFAULT_OUTPUT_ROOT,
    XHSAppBackupRestoreService,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
MANIFEST_FILE_NAME = "manifest.json"
MAX_LOG_ENTRIES = 200


class XHSAppBackupJobManager:
    def __init__(self) -> None:
        self.output_root = DEFAULT_OUTPUT_ROOT
        if not self.output_root.is_absolute():
            self.output_root = (PROJECT_ROOT / self.output_root).resolve()
        self.output_root.mkdir(parents=True, exist_ok=True)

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
        return normalized[:80] or "xhs-app-backup"

    def _manifest_path(self, job: Dict[str, Any]) -> Path:
        return Path(job["job_dir"]) / MANIFEST_FILE_NAME

    def _load_jobs_from_disk(self) -> None:
        for manifest_path in sorted(self.jobs_root.glob(f"*/{MANIFEST_FILE_NAME}")):
            try:
                payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"加载小红书备份任务失败: {manifest_path} - {exc}")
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
                self._append_log_local(payload, "warning", "服务重启，原运行中的小红书备份任务已标记为 interrupted。")
                self._write_manifest(payload)
            self._jobs[job_id] = payload

    def _write_manifest(self, job: Dict[str, Any]) -> None:
        manifest_path = self._manifest_path(job)
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")

    def _append_log_local(self, job: Dict[str, Any], level: str, message: str) -> None:
        logs = job.setdefault("logs", [])
        logs.append({"timestamp": self._now(), "level": level, "message": message})
        if len(logs) > MAX_LOG_ENTRIES:
            del logs[:-MAX_LOG_ENTRIES]

    def _with_urls(self, job: Dict[str, Any]) -> Dict[str, Any]:
        payload = deepcopy(job)
        job_id = payload["job_id"]
        payload["manifest_url"] = f"/api/v1/backups/xhs-app/jobs/{job_id}/manifest"
        for item in payload.get("items", []):
            artifact_name = item.get("artifact_name")
            if artifact_name:
                item["download_url"] = f"/api/v1/backups/xhs-app/jobs/{job_id}/files/{quote(str(artifact_name), safe='')}"
            source_snapshot = item.get("source_xhs_snapshot")
            if isinstance(source_snapshot, dict):
                snapshot_artifact = source_snapshot.get("artifact_name")
                if snapshot_artifact:
                    source_snapshot["download_url"] = f"/api/v1/backups/xhs-app/jobs/{job_id}/files/{quote(str(snapshot_artifact), safe='')}"
        return payload

    async def _save_job(self, job_id: str, *, broadcast: bool = True) -> Dict[str, Any]:
        async with self._lock:
            job = self._jobs[job_id]
            self._write_manifest(job)
            snapshot = self._with_urls(job)
        if broadcast:
            await push_xhs_app_backup_job_update(snapshot)
        return snapshot

    async def _append_log(self, job_id: str, level: str, message: str, *, broadcast: bool = True) -> Dict[str, Any]:
        async with self._lock:
            job = self._jobs[job_id]
            self._append_log_local(job, level, message)
            self._write_manifest(job)
            snapshot = self._with_urls(job)
        if broadcast:
            await push_xhs_app_backup_job_update(snapshot)
        return snapshot

    async def _update_job(self, job_id: str, *, broadcast: bool = True, **updates: Any) -> Dict[str, Any]:
        async with self._lock:
            job = self._jobs[job_id]
            job.update(updates)
            self._write_manifest(job)
            snapshot = self._with_urls(job)
        if broadcast:
            await push_xhs_app_backup_job_update(snapshot)
        return snapshot

    async def _upsert_item(self, job_id: str, cloud_name: str, updates: Dict[str, Any], *, broadcast: bool = True) -> Dict[str, Any]:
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
            await push_xhs_app_backup_job_update(snapshot)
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
            items = list(job.get("items") or [])
        requested = str(artifact_name or "").strip()
        for item in items:
            local_path = str(item.get("artifact_local_path") or "").strip()
            if local_path and Path(local_path).name == requested and Path(local_path).exists():
                return Path(local_path)
            snapshot = item.get("source_xhs_snapshot") or {}
            snapshot_path = str(snapshot.get("artifact_local_path") or "").strip()
            if snapshot_path and Path(snapshot_path).name == requested and Path(snapshot_path).exists():
                return Path(snapshot_path)
        return None

    async def start_job(
        self,
        *,
        mode: str,
        cloud_names: Optional[List[str]] = None,
        label: Optional[str] = None,
        strict_clone: bool = True,
        host_api_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        selected_names = [str(name).strip() for name in (cloud_names or []) if str(name).strip()]
        normalized_mode = str(mode or "").lower()
        if normalized_mode not in {"single", "batch"}:
            raise ValueError("小红书备份仅支持 single 或 batch。")
        if normalized_mode == "single" and len(selected_names) != 1:
            raise ValueError("单机小红书备份必须且只能传入一个云机名称。")
        if normalized_mode == "batch" and not selected_names:
            raise ValueError("批量小红书备份至少需要一个云机名称。")

        settings = get_settings()
        resolved_host_api_url = str(host_api_url or settings.MYT_HOST_API_URL).rstrip("/")
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        normalized_label = self._sanitize_label(label or f"xhs-{normalized_mode}-{timestamp}")
        job_id = f"xhs_app_backup_{uuid.uuid4().hex[:10]}"
        job_dir = self.jobs_root / f"{timestamp}_{normalized_label}_{job_id}"
        job_dir.mkdir(parents=True, exist_ok=True)

        job: Dict[str, Any] = {
            "job_id": job_id,
            "label": normalized_label,
            "mode": normalized_mode,
            "status": "queued",
            "profile": DEFAULT_BACKUP_PROFILE,
            "strict_clone": bool(strict_clone),
            "host_api_url": resolved_host_api_url,
            "job_dir": str(job_dir),
            "requested_cloud_names": selected_names,
            "current_cloud_name": None,
            "total_count": len(selected_names),
            "success_count": 0,
            "failed_count": 0,
            "progress_percentage": 0,
            "created_at": self._now(),
            "started_at": None,
            "finished_at": None,
            "items": [{"cloud_name": name, "status": "queued"} for name in selected_names],
            "logs": [],
        }
        self._append_log_local(job, "info", f"已创建小红书备份任务，共 {len(selected_names)} 台云机。")

        async with self._lock:
            self._jobs[job_id] = job
            self._write_manifest(job)
            if self._job_queue is None:
                self._job_queue = asyncio.Queue()
            await self._job_queue.put(job_id)
            if self._worker_task is None or self._worker_task.done():
                self._worker_task = asyncio.create_task(self._worker_loop())
            snapshot = self._with_urls(job)

        await push_xhs_app_backup_job_update(snapshot)
        return snapshot

    async def _worker_loop(self) -> None:
        if self._job_queue is None:
            return
        while True:
            try:
                job_id = await self._job_queue.get()
            except asyncio.CancelledError:
                raise
            try:
                await self._run_job(job_id)
            except Exception as exc:  # noqa: BLE001
                logger.exception("执行小红书备份任务失败: {}", exc)
                await self._append_log(job_id, "error", f"任务执行异常：{exc}")
                await self._update_job(job_id, status="failed", finished_at=self._now())
            finally:
                self._job_queue.task_done()

    async def _run_job(self, job_id: str) -> None:
        async with self._lock:
            job = self._jobs[job_id]
            job["status"] = "running"
            job["started_at"] = job.get("started_at") or self._now()
            job["finished_at"] = None
            self._write_manifest(job)
            initial_snapshot = self._with_urls(job)
        await push_xhs_app_backup_job_update(initial_snapshot)

        requested_cloud_names = list(initial_snapshot.get("requested_cloud_names") or [])
        for cloud_name in requested_cloud_names:
            await self._update_job(job_id, current_cloud_name=cloud_name, broadcast=False)
            await self._upsert_item(
                job_id,
                cloud_name,
                {"status": "running", "started_at": self._now(), "finished_at": None, "error": ""},
                broadcast=False,
            )
            await self._append_log(job_id, "info", f"开始备份小红书：{cloud_name}")
            try:
                runtime = XHSAppBackupRestoreService.resolve_cloud_runtime(initial_snapshot["host_api_url"], cloud_name)
                result = await asyncio.to_thread(
                    XHSAppBackupRestoreService.backup_xhs_app_data,
                    runtime,
                    output_dir=self.output_root,
                    profile=DEFAULT_BACKUP_PROFILE,
                    include_external=DEFAULT_INCLUDE_EXTERNAL,
                    stop_app=True,
                    restart_app=True,
                    strict_clone=bool(initial_snapshot.get("strict_clone")),
                )
                account_summary = dict(result.get("xhs_account_summary") or {})
                await self._upsert_item(
                    job_id,
                    cloud_name,
                    {
                        "status": "success",
                        "finished_at": self._now(),
                        "artifact_name": result.get("archive_name") or Path(str(result.get("archive_local_path") or "")).name,
                        "artifact_local_path": result.get("archive_local_path"),
                        "manifest_local_path": result.get("manifest_local_path"),
                        "archive_size_bytes": result.get("archive_size_bytes"),
                        "archive_sha256": result.get("archive_sha256"),
                        "duration_seconds": result.get("duration_seconds"),
                        "warnings": list(result.get("warnings") or []),
                        "profile": result.get("profile"),
                        "account_name": account_summary.get("owner_name") or result.get("owner_name") or "",
                        "account_red_id": account_summary.get("owner_red_id") or result.get("owner_red_id") or "",
                        "account_user_id": account_summary.get("owner_user_id") or result.get("owner_user_id") or "",
                        "account_display": account_summary.get("display_name") or result.get("account_display") or "",
                        "strict_clone_requested": bool(result.get("strict_clone_requested")),
                        "strict_clone_ready": bool((result.get("strict_clone_readiness") or {}).get("ready")),
                        "strict_clone_summary": (result.get("strict_clone_readiness") or {}).get("summary") or "",
                        "source_xhs_snapshot": result.get("source_xhs_snapshot") or {},
                        "source_runtime_validation": result.get("source_runtime_validation") or {},
                    },
                )
                display = account_summary.get("display_name") or result.get("account_display") or cloud_name
                await self._append_log(job_id, "success", f"{cloud_name} 备份完成：{display}")
            except Exception as exc:  # noqa: BLE001
                await self._upsert_item(
                    job_id,
                    cloud_name,
                    {"status": "failed", "finished_at": self._now(), "error": str(exc)},
                )
                await self._append_log(job_id, "error", f"{cloud_name} 备份失败：{exc}")

        final_job = await self.get_job(job_id)
        success_count = int((final_job or {}).get("success_count") or 0)
        failed_count = int((final_job or {}).get("failed_count") or 0)
        final_status = "completed"
        if success_count > 0 and failed_count > 0:
            final_status = "completed_with_errors"
        elif success_count == 0 and failed_count > 0:
            final_status = "failed"
        await self._update_job(
            job_id,
            status=final_status,
            finished_at=self._now(),
            current_cloud_name=None,
        )


xhs_app_backup_manager = XHSAppBackupJobManager()
