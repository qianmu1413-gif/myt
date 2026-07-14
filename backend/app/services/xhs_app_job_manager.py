from __future__ import annotations

import asyncio
import hashlib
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
    push_xhs_app_restore_job_update,
)
from app.services.xhs_app_backup_restore import (
    DEFAULT_BACKUP_PROFILE,
    DEFAULT_INCLUDE_EXTERNAL,
    DEFAULT_OUTPUT_ROOT,
    XHSAppBackupRestoreService,
)
from app.services.xhs_backup_snapshot import sha256_file

PROJECT_ROOT = Path(__file__).resolve().parents[3]
MANIFEST_FILE_NAME = "manifest.json"
MAX_LOG_ENTRIES = 200
LOCAL_XHS_PACKAGE_JOB_ID = "local_xhs_packages"
LOCAL_XHS_PACKAGE_JOB_LABEL = "本地小红书数据包"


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

    @staticmethod
    def _package_id_for_path(path: Path) -> str:
        digest = hashlib.sha1(str(path.expanduser().resolve()).encode("utf-8")).hexdigest()
        return f"local_{digest[:20]}"

    @staticmethod
    def _parse_local_package_name(path: Path) -> Dict[str, Any]:
        name = path.name
        stem = name[:-7] if name.endswith(".tar.gz") else path.stem
        marker = "-xhs-app-"
        if marker not in stem:
            return {
                "account_name": "",
                "account_red_id": "",
                "account_user_id": "",
                "backup_at": "",
            }
        prefix, timestamp_text = stem.rsplit(marker, 1)
        account_name = prefix
        account_red_id = ""
        if "-" in prefix:
            possible_name, possible_id = prefix.rsplit("-", 1)
            if re.fullmatch(r"[0-9A-Za-z]{6,32}", possible_id or ""):
                account_name = possible_name
                account_red_id = possible_id

        backup_at = ""
        try:
            backup_at = datetime.strptime(timestamp_text[:15], "%Y%m%d_%H%M%S").isoformat(timespec="seconds")
        except Exception:
            backup_at = ""

        return {
            "account_name": account_name.strip(),
            "account_red_id": account_red_id.strip(),
            "account_user_id": account_red_id.strip(),
            "backup_at": backup_at,
        }

    def _local_package_roots(self) -> List[Path]:
        roots = [
            self.output_root,
            PROJECT_ROOT / "小红书专属备份汇总" / "local_packed_backups",
        ]
        resolved: List[Path] = []
        seen: set[str] = set()
        for root in roots:
            candidate = Path(root).expanduser().resolve()
            key = str(candidate)
            if key in seen or not candidate.exists():
                continue
            seen.add(key)
            resolved.append(candidate)
        return resolved

    def _read_local_package_manifest_summary(self, manifest_path: Path) -> Dict[str, Any]:
        if not manifest_path.exists():
            return {}
        try:
            payload = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
        if not isinstance(payload, dict):
            return {}
        owner_profile = dict((payload.get("source_xhs_snapshot") or {}).get("owner_profile") or {})
        account_summary = dict(payload.get("xhs_account_summary") or {})
        live_proxy_profile = dict(payload.get("live_proxy_profile") or {})
        live_proxy = dict(live_proxy_profile.get("proxy") or {})
        return {
            "manifest_payload": payload,
            "account_name": account_summary.get("owner_name") or owner_profile.get("owner_name") or payload.get("owner_name") or "",
            "account_red_id": account_summary.get("owner_red_id") or owner_profile.get("owner_red_id") or payload.get("owner_red_id") or "",
            "account_user_id": account_summary.get("owner_user_id") or owner_profile.get("owner_user_id") or payload.get("owner_user_id") or "",
            "account_display": account_summary.get("display_name") or payload.get("account_display") or "",
            "source_proxy_ip": live_proxy.get("ip") or "",
            "source_proxy_port": live_proxy.get("port"),
            "source_proxy_ready": live_proxy_profile.get("ready"),
            "source_host_ip": payload.get("host_ip") or "",
            "source_api_port": payload.get("api_port"),
            "source_adb_port": payload.get("adb_port"),
            "source_xhs_snapshot": payload.get("source_xhs_snapshot") or {},
            "source_runtime_validation": payload.get("source_runtime_validation") or {},
            "archive_sha256": payload.get("archive_sha256") or "",
            "profile": payload.get("profile") or DEFAULT_BACKUP_PROFILE,
            "strict_clone_requested": bool(payload.get("strict_clone_requested")),
            "strict_clone_ready": bool((payload.get("strict_clone_readiness") or {}).get("ready")),
            "strict_clone_summary": (payload.get("strict_clone_readiness") or {}).get("summary") or "",
        }

    def _build_local_package_item(self, path: Path) -> Dict[str, Any]:
        resolved = Path(path).expanduser().resolve()
        package_id = self._package_id_for_path(resolved)
        filename_meta = self._parse_local_package_name(resolved)
        manifest_path = XHSAppBackupRestoreService._archive_manifest_path(resolved)
        manifest_summary = self._read_local_package_manifest_summary(manifest_path)
        stat = resolved.stat()
        backup_at = (
            str(manifest_summary.get("manifest_payload", {}).get("finished_at") or "")
            or filename_meta.get("backup_at")
            or datetime.fromtimestamp(stat.st_mtime).isoformat(timespec="seconds")
        )
        account_name = str(manifest_summary.get("account_name") or filename_meta.get("account_name") or "").strip()
        account_red_id = str(manifest_summary.get("account_red_id") or filename_meta.get("account_red_id") or "").strip()
        account_user_id = str(manifest_summary.get("account_user_id") or filename_meta.get("account_user_id") or account_red_id).strip()
        owner_profile = {
            "owner_name": account_name,
            "owner_red_id": account_red_id,
            "owner_user_id": account_user_id,
            "owner_avatar_url": "",
            "owner_avatar_local_path": "",
            "login_confirmed": bool(account_name or account_red_id or account_user_id),
        }
        source_xhs_snapshot = dict(manifest_summary.get("source_xhs_snapshot") or {})
        if not source_xhs_snapshot:
            source_xhs_snapshot = {
                "status": "legacy_package",
                "owner_profile": owner_profile,
                "warnings": ["该小红书数据包未找到同名 manifest，列表信息由文件名识别。"],
            }
        elif isinstance(source_xhs_snapshot.get("owner_profile"), dict):
            merged_owner = {**owner_profile, **dict(source_xhs_snapshot.get("owner_profile") or {})}
            source_xhs_snapshot["owner_profile"] = merged_owner
        else:
            source_xhs_snapshot["owner_profile"] = owner_profile

        return {
            "package_id": package_id,
            "cloud_name": str((manifest_summary.get("manifest_payload") or {}).get("cloud_name") or resolved.parent.name or LOCAL_XHS_PACKAGE_JOB_LABEL),
            "status": "success",
            "started_at": backup_at,
            "finished_at": backup_at,
            "artifact_name": package_id,
            "display_artifact_name": resolved.name,
            "artifact_local_path": str(resolved),
            "manifest_local_path": str(manifest_path) if manifest_path.exists() else "",
            "has_manifest": manifest_path.exists(),
            "source_root": str(next((root for root in self._local_package_roots() if resolved.is_relative_to(root)), resolved.parent)),
            "archive_size_bytes": int(stat.st_size),
            "archive_sha256": str(manifest_summary.get("archive_sha256") or ""),
            "error": "",
            "warnings": [] if manifest_path.exists() else ["老包兼容：未找到同名 manifest"],
            "profile": str(manifest_summary.get("profile") or DEFAULT_BACKUP_PROFILE),
            "duration_seconds": 0,
            "source_host_ip": str(manifest_summary.get("source_host_ip") or ""),
            "source_api_port": manifest_summary.get("source_api_port"),
            "source_adb_port": manifest_summary.get("source_adb_port"),
            "source_proxy_ip": str(manifest_summary.get("source_proxy_ip") or ""),
            "source_proxy_port": manifest_summary.get("source_proxy_port"),
            "source_proxy_ready": manifest_summary.get("source_proxy_ready"),
            "account_name": account_name,
            "account_red_id": account_red_id,
            "account_user_id": account_user_id,
            "account_display": str(manifest_summary.get("account_display") or " / ".join([value for value in [account_name, account_red_id] if value]) or account_name or account_red_id),
            "strict_clone_requested": bool(manifest_summary.get("strict_clone_requested")),
            "strict_clone_ready": bool(manifest_summary.get("strict_clone_ready")),
            "strict_clone_summary": str(manifest_summary.get("strict_clone_summary") or ""),
            "source_xhs_snapshot": source_xhs_snapshot,
            "source_runtime_validation": manifest_summary.get("source_runtime_validation") or {},
            "backup_source": "local_package",
            "backup_at": backup_at,
        }

    def _with_local_package_url(self, item: Dict[str, Any]) -> Dict[str, Any]:
        payload = deepcopy(item)
        package_id = payload.get("package_id")
        if package_id:
            payload["download_url"] = f"/api/v1/backups/xhs-app/packages/{quote(str(package_id), safe='')}/file"
        return payload

    async def list_local_packages(self, limit: int = 1000, search: Optional[str] = None) -> List[Dict[str, Any]]:
        keyword = str(search or "").strip().lower()
        packages: List[Dict[str, Any]] = []
        seen: set[str] = set()
        for root in self._local_package_roots():
            for path in root.rglob("*-xhs-app-*.tar.gz"):
                resolved = path.expanduser().resolve()
                key = str(resolved)
                if key in seen or not resolved.is_file():
                    continue
                seen.add(key)
                try:
                    item = self._build_local_package_item(resolved)
                except Exception as exc:  # noqa: BLE001
                    logger.warning(f"读取本地小红书数据包失败: {resolved} - {exc}")
                    continue
                search_text = " ".join(
                    str(item.get(field) or "")
                    for field in (
                        "package_id",
                        "display_artifact_name",
                        "artifact_local_path",
                        "account_name",
                        "account_red_id",
                        "account_user_id",
                        "account_display",
                        "source_proxy_ip",
                        "cloud_name",
                    )
                ).lower()
                if keyword and keyword not in search_text:
                    continue
                packages.append(self._with_local_package_url(item))
        packages.sort(key=lambda item: item.get("backup_at") or item.get("finished_at") or "", reverse=True)
        return packages[: max(int(limit or 0), 0)]

    async def get_local_package(self, package_id_or_name: str) -> Optional[Dict[str, Any]]:
        requested = str(package_id_or_name or "").strip()
        if not requested:
            return None
        packages = await self.list_local_packages(limit=10000)
        for item in packages:
            if requested in {
                str(item.get("package_id") or ""),
                str(item.get("artifact_name") or ""),
                str(item.get("display_artifact_name") or ""),
                Path(str(item.get("artifact_local_path") or "")).name,
            }:
                return item
        return None

    async def get_local_package_path(self, package_id_or_name: str) -> Optional[Path]:
        item = await self.get_local_package(package_id_or_name)
        if not item:
            return None
        path = Path(str(item.get("artifact_local_path") or "")).expanduser().resolve()
        return path if path.exists() and path.is_file() else None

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
                    restart_app=False,
                    strict_clone=bool(initial_snapshot.get("strict_clone")),
                )
                account_summary = dict(result.get("xhs_account_summary") or {})
                live_proxy_profile = dict(result.get("live_proxy_profile") or {})
                live_proxy = dict(live_proxy_profile.get("proxy") or {})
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
                        "source_host_ip": result.get("host_ip") or "",
                        "source_api_port": result.get("api_port"),
                        "source_adb_port": result.get("adb_port"),
                        "source_proxy_ip": live_proxy.get("ip") or "",
                        "source_proxy_port": live_proxy.get("port"),
                        "source_proxy_ready": live_proxy_profile.get("ready"),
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


class XHSAppRestoreJobManager:
    def __init__(self, backup_manager: XHSAppBackupJobManager) -> None:
        self.backup_manager = backup_manager
        self.output_root = backup_manager.output_root
        self.jobs_root = self.output_root / "restore-jobs"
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
        return normalized[:80] or "xhs-app-restore"

    def _manifest_path(self, job: Dict[str, Any]) -> Path:
        return Path(job["job_dir"]) / MANIFEST_FILE_NAME

    def _load_jobs_from_disk(self) -> None:
        for manifest_path in sorted(self.jobs_root.glob(f"*/{MANIFEST_FILE_NAME}")):
            try:
                payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"加载小红书恢复任务失败: {manifest_path} - {exc}")
                continue
            if not isinstance(payload, dict):
                continue
            job_id = str(payload.get("job_id") or "")
            if not job_id:
                continue
            status = str(payload.get("status") or "").lower()
            if status in {"queued", "running"}:
                payload["status"] = "interrupted"
                payload["stage"] = "interrupted"
                payload["finished_at"] = payload.get("finished_at") or self._now()
                self._append_log_local(payload, "warning", "服务重启，原运行中的小红书恢复任务已标记为 interrupted。")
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
        payload["manifest_url"] = f"/api/v1/backups/xhs-app/restore-jobs/{job_id}/manifest"
        restored_snapshot = payload.get("restored_xhs_snapshot")
        if isinstance(restored_snapshot, dict):
            snapshot_artifact = restored_snapshot.get("artifact_name")
            if snapshot_artifact:
                restored_snapshot["download_url"] = (
                    f"/api/v1/backups/xhs-app/restore-jobs/{job_id}/files/{quote(str(snapshot_artifact), safe='')}"
                )
        return payload

    async def _save_job(self, job_id: str, *, broadcast: bool = True) -> Dict[str, Any]:
        async with self._lock:
            job = self._jobs[job_id]
            self._write_manifest(job)
            snapshot = self._with_urls(job)
        if broadcast:
            await push_xhs_app_restore_job_update(snapshot)
        return snapshot

    async def _append_log(self, job_id: str, level: str, message: str, *, broadcast: bool = True) -> Dict[str, Any]:
        async with self._lock:
            job = self._jobs[job_id]
            self._append_log_local(job, level, message)
            self._write_manifest(job)
            snapshot = self._with_urls(job)
        if broadcast:
            await push_xhs_app_restore_job_update(snapshot)
        return snapshot

    async def _update_job(self, job_id: str, *, broadcast: bool = True, **updates: Any) -> Dict[str, Any]:
        async with self._lock:
            job = self._jobs[job_id]
            job.update(updates)
            self._write_manifest(job)
            snapshot = self._with_urls(job)
        if broadcast:
            await push_xhs_app_restore_job_update(snapshot)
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
            snapshots = [dict(job.get("restored_xhs_snapshot") or {})]
        requested = str(artifact_name or "").strip()
        for snapshot in snapshots:
            local_path = str(snapshot.get("artifact_local_path") or "").strip()
            if local_path and Path(local_path).name == requested and Path(local_path).exists():
                return Path(local_path)
        return None

    async def _resolve_source_item(
        self,
        source_job_id: str,
        artifact_name: str,
    ) -> tuple[Dict[str, Any], Path, Dict[str, Any]]:
        source_job = await self.backup_manager.get_job(source_job_id)
        if not source_job:
            if source_job_id == LOCAL_XHS_PACKAGE_JOB_ID or source_job_id.startswith("local_"):
                local_lookup = artifact_name if source_job_id == LOCAL_XHS_PACKAGE_JOB_ID else source_job_id
                local_item = await self.backup_manager.get_local_package(local_lookup)
                if not local_item:
                    raise ValueError("来源小红书数据包不存在。")
                local_path = Path(str(local_item.get("artifact_local_path") or "")).expanduser().resolve()
                if not local_path.exists() or not local_path.is_file():
                    raise ValueError("来源小红书数据包本地文件不存在。")
                return local_item, local_path, {
                    "job_id": LOCAL_XHS_PACKAGE_JOB_ID,
                    "label": LOCAL_XHS_PACKAGE_JOB_LABEL,
                    "mode": "local_packages",
                    "status": "completed",
                    "items": [local_item],
                }
            raise ValueError("来源小红书备份任务不存在。")
        source_item = next(
            (
                dict(item)
                for item in source_job.get("items", [])
                if str(item.get("artifact_name") or "") == str(artifact_name or "")
            ),
            None,
        )
        if not source_item:
            raise ValueError("来源小红书备份文件不存在。")
        archive_path = Path(str(source_item.get("artifact_local_path") or "")).expanduser().resolve()
        if not archive_path.exists() or not archive_path.is_file():
            raise ValueError("来源小红书备份包本地文件不存在。")
        return source_item, archive_path, source_job

    async def start_job(
        self,
        *,
        source_job_id: str,
        artifact_name: str,
        target_cloud_name: str,
        target_slot_index: Optional[int] = None,
        target_slot_id: Optional[int] = None,
        target_slot_key: Optional[str] = None,
        target_slot_label: Optional[str] = None,
        label: Optional[str] = None,
        host_api_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        source_job_id = str(source_job_id or "").strip()
        artifact_name = str(artifact_name or "").strip()
        target_cloud_name = str(target_cloud_name or "").strip()
        target_slot_index_value = int(target_slot_index) if target_slot_index else None
        target_slot_id_value = int(target_slot_id) if target_slot_id else None
        target_slot_key_value = str(target_slot_key or "").strip()
        target_slot_label_value = str(target_slot_label or "").strip()
        if not source_job_id or not artifact_name:
            raise ValueError("恢复任务必须指定来源小红书备份。")
        if not target_cloud_name:
            raise ValueError("恢复任务必须指定目标云机。")

        source_item, archive_path, source_job = await self._resolve_source_item(source_job_id, artifact_name)

        settings = get_settings()
        resolved_host_api_url = str(host_api_url or settings.MYT_HOST_API_URL).rstrip("/")
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        normalized_label = self._sanitize_label(label or f"xhs-restore-{target_cloud_name}-{timestamp}")
        job_id = f"xhs_app_restore_{uuid.uuid4().hex[:10]}"
        job_dir = self.jobs_root / f"{timestamp}_{normalized_label}_{job_id}"
        job_dir.mkdir(parents=True, exist_ok=True)

        job: Dict[str, Any] = {
            "job_id": job_id,
            "label": normalized_label,
            "status": "queued",
            "stage": "queued",
            "fixed_flow": True,
            "host_api_url": resolved_host_api_url,
            "source_job_id": source_job_id,
            "source_job_label": source_job.get("label") or "",
            "source_cloud_name": source_item.get("cloud_name") or "",
            "source_artifact_name": artifact_name,
            "source_archive_path": str(archive_path),
            "source_archive_size_bytes": int(source_item.get("archive_size_bytes") or archive_path.stat().st_size),
            "source_archive_sha256": str(source_item.get("archive_sha256") or ""),
            "source_account_display": source_item.get("account_display") or "",
            "source_account_name": source_item.get("account_name") or "",
            "source_account_red_id": source_item.get("account_red_id") or "",
            "source_account_user_id": source_item.get("account_user_id") or "",
            "source_xhs_snapshot": deepcopy(source_item.get("source_xhs_snapshot") or {}),
            "target_cloud_name": target_cloud_name,
            "target_slot_index": target_slot_index_value,
            "target_slot_id": target_slot_id_value,
            "target_slot_key": target_slot_key_value,
            "target_slot_label": target_slot_label_value,
            "strict_clone": True,
            "restore_mode": "standard",
            "clear_existing": True,
            "stop_app": True,
            "restart_app": True,
            "allow_identity_mismatch": False,
            "progress_percentage": 0,
            "job_dir": str(job_dir),
            "result": {},
            "restore_verification": {},
            "quick_verify": {},
            "restored_xhs_snapshot": {},
            "snapshot_comparison": {},
            "strict_clone_compare": {},
            "proxy_runtime_status": {},
            "duration_seconds": 0,
            "warnings": [],
            "created_at": self._now(),
            "started_at": None,
            "finished_at": None,
            "logs": [],
        }
        self._append_log_local(job, "info", "小红书恢复任务已创建，固定流程已锁定。")

        async with self._lock:
            self._jobs[job_id] = job
            self._write_manifest(job)
            if self._job_queue is None:
                self._job_queue = asyncio.Queue()
            await self._job_queue.put(job_id)
            if self._worker_task is None or self._worker_task.done():
                self._worker_task = asyncio.create_task(self._worker_loop())
            snapshot = self._with_urls(job)

        await push_xhs_app_restore_job_update(snapshot)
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
                logger.exception("执行小红书恢复任务失败: {}", exc)
                await self._append_log(job_id, "error", f"恢复失败：{exc}")
                await self._update_job(
                    job_id,
                    status="failed",
                    stage="failed",
                    finished_at=self._now(),
                    progress_percentage=100,
                )
            finally:
                self._job_queue.task_done()

    async def _run_job(self, job_id: str) -> None:
        async with self._lock:
            job = self._jobs[job_id]
            job["status"] = "running"
            job["stage"] = "preflight"
            job["started_at"] = job.get("started_at") or self._now()
            job["finished_at"] = None
            job["progress_percentage"] = 8
            self._write_manifest(job)
            initial_snapshot = self._with_urls(job)
        await push_xhs_app_restore_job_update(initial_snapshot)

        archive_path = Path(str(initial_snapshot.get("source_archive_path") or "")).expanduser().resolve()
        if not archive_path.exists() or not archive_path.is_file():
            raise RuntimeError("来源小红书备份包本地文件不存在。")

        expected_sha256 = str(initial_snapshot.get("source_archive_sha256") or "").strip().lower()
        if expected_sha256:
            await self._append_log(job_id, "info", "开始校验小红书备份包完整性。")
            actual_sha256 = await asyncio.to_thread(sha256_file, archive_path)
            await self._update_job(
                job_id,
                checksum={
                    "expected_sha256": expected_sha256,
                    "actual_sha256": actual_sha256,
                    "matched": expected_sha256 == actual_sha256,
                },
                progress_percentage=16,
            )
            if expected_sha256 != actual_sha256:
                raise RuntimeError("小红书备份包 SHA256 校验失败，已拒绝恢复。")

        await self._update_job(job_id, stage="restoring", progress_percentage=28)
        await self._append_log(
            job_id,
            "info",
            f"开始按固定流程恢复到 {initial_snapshot['target_cloud_name']}。",
        )
        runtime = XHSAppBackupRestoreService.resolve_cloud_runtime(
            initial_snapshot["host_api_url"],
            initial_snapshot["target_cloud_name"],
        )
        result = await asyncio.to_thread(
            XHSAppBackupRestoreService.restore_xhs_app_data,
            runtime,
            archive_path,
            stop_app=True,
            restart_app=True,
            clear_existing=True,
            apply_host_model=True,
            allow_identity_mismatch=False,
            strict_clone=True,
            restore_mode="standard",
        )

        warnings = list(result.get("warnings") or [])
        final_status = "completed_with_warnings" if warnings else "completed"
        await self._update_job(
            job_id,
            status=final_status,
            stage="finished",
            result=result,
            restore_mode_resolved=result.get("restore_mode_resolved") or "",
            restore_verification=result.get("restore_verification") or {},
            quick_verify=result.get("quick_verify") or {},
            restored_xhs_snapshot=result.get("restored_xhs_snapshot") or {},
            snapshot_comparison=result.get("snapshot_comparison") or {},
            strict_clone_compare=result.get("strict_clone_compare") or {},
            proxy_runtime_status=result.get("proxy_runtime_status") or {},
            duration_seconds=float(result.get("duration_seconds") or 0),
            warnings=warnings,
            finished_at=self._now(),
            progress_percentage=100,
        )
        duration = result.get("duration_seconds")
        duration_text = f"{duration}s" if duration else "已完成"
        await self._append_log(job_id, "success", f"小红书恢复完成：{duration_text}")


xhs_app_restore_manager = XHSAppRestoreJobManager(xhs_app_backup_manager)
