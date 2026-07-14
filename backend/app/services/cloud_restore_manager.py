from __future__ import annotations

import asyncio
import json
import re
import tarfile
import uuid
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

from loguru import logger

from app.config import get_settings
from app.services.cloud_backup_manager import backup_manager
from app.services.moyunteng_host_api import MoyuntengHostAPI
from app.services.realtime_updates import push_restore_job_update, push_restore_snapshot
from app.services.xhs_backup_snapshot import (
    build_device_client,
    build_device_payload_from_cloud_item,
    capture_xhs_readonly_snapshot,
    compare_xhs_snapshots,
    sha256_file,
)

PROJECT_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_BACKUP_ROOT = PROJECT_ROOT / "run-logs" / "cloud-backups"
MANIFEST_FILE_NAME = "manifest.json"
ARCHIVES_DIR_NAME = "archives"
MAX_LOG_ENTRIES = 200
MIN_RESTORED_XHS_MMKV_FILES = 8
BACKUP_PROFILE_MEMBER_SUFFIXES = {
    "cfg": ("modelData/cfg.json", "cfg.json"),
    "device_info": ("modelData/device_info.json",),
    "telephone": ("modelData/telephone.json",),
    "myt": ("myt.json",),
}


class CloudRestoreManager:
    def __init__(self) -> None:
        settings = get_settings()
        configured_root = str(getattr(settings, "MYT_BACKUP_OUTPUT_ROOT", "") or "").strip()
        self.output_root = Path(configured_root).expanduser() if configured_root else DEFAULT_BACKUP_ROOT
        if not self.output_root.is_absolute():
            self.output_root = (PROJECT_ROOT / self.output_root).resolve()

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
        return normalized[:80] or "cloud-restore"

    def _manifest_path(self, job: Dict[str, Any]) -> Path:
        return Path(job["job_dir"]) / MANIFEST_FILE_NAME

    def _archives_dir(self, job: Dict[str, Any]) -> Path:
        return Path(job["job_dir"]) / ARCHIVES_DIR_NAME

    @staticmethod
    def _first_non_empty(*values: Any) -> str:
        for value in values:
            text = str(value or "").strip()
            if text:
                return text
        return ""

    @staticmethod
    def _clean_text(value: Any) -> str:
        return str(value or "").strip()

    @classmethod
    def _first_numeric_identity(cls, *values: Any) -> str:
        for value in values:
            text = cls._clean_text(value)
            if text and re.fullmatch(r"\d{8,20}", text):
                return text
        return ""

    @classmethod
    def _extract_snapshot_owner_red_id(cls, snapshot_payload: dict[str, Any]) -> str:
        owner_profile = dict(snapshot_payload.get("owner_profile") or {})
        return cls._first_numeric_identity(
            owner_profile.get("owner_red_id"),
            owner_profile.get("owner_user_id"),
        )

    @classmethod
    def _build_identity_guard(
        cls,
        *,
        source_xhs_snapshot: dict[str, Any],
        source_cloud_name: Any,
        target_name: Any,
        allow_identity_mismatch: bool,
        phase: str,
    ) -> dict[str, Any]:
        source_cloud_name_clean = cls._clean_text(source_cloud_name)
        target_name_clean = cls._clean_text(target_name)
        source_account_id = cls._extract_snapshot_owner_red_id(source_xhs_snapshot or {})
        source_registered_id = source_account_id or cls._first_numeric_identity(source_cloud_name_clean)
        target_registered_id = cls._first_numeric_identity(target_name_clean)
        blocked = bool(
            not allow_identity_mismatch
            and source_registered_id
            and target_registered_id
            and source_registered_id != target_registered_id
        )
        summary = (
            f"{phase}失败：来源账号 {source_registered_id} 与目标云机 {target_registered_id} 不一致，"
            "已拒绝跨账号恢复。"
            if blocked
            else ""
        )
        return {
            "phase": phase,
            "allow_identity_mismatch": bool(allow_identity_mismatch),
            "source_account_id": source_account_id or None,
            "source_cloud_name": source_cloud_name_clean or None,
            "source_registered_id": source_registered_id or None,
            "target_name": target_name_clean or None,
            "target_registered_id": target_registered_id or None,
            "blocked": blocked,
            "summary": summary,
        }

    @classmethod
    def _build_target_index_guard(
        cls,
        reuse_payload: dict[str, Any],
        *,
        target_index: int,
        host_api_url: str,
        allow_dirty_target_index: bool,
    ) -> dict[str, Any]:
        running_items = [
            item
            for item in (reuse_payload.get("running_items") or [])
            if str(item.get("status") or "").lower() == "running"
        ]
        non_running_items = [
            item
            for item in (reuse_payload.get("all_items") or [])
            if str(item.get("status") or "").lower() != "running"
        ]
        running_names = [str(item.get("name") or "").strip() for item in running_items]
        dirty_names = [str(item.get("name") or "").strip() for item in non_running_items]

        upstream_reusable = bool(reuse_payload.get("reusable"))
        blocked = (not upstream_reusable) or bool(running_items) or (bool(non_running_items) and not allow_dirty_target_index)
        if not upstream_reusable:
            summary = "目标坑位上游复用检查未通过，已拒绝整机恢复。"
        elif running_items:
            summary = (
                f"目标坑位 {target_index} 仍有运行中的云机："
                f"{', '.join(filter(None, running_names)) or '未知'}"
            )
        elif non_running_items and not allow_dirty_target_index:
            summary = (
                f"目标坑位 {target_index} 有历史云机残留："
                f"{', '.join(filter(None, dirty_names)) or '未知'}。"
                "整机恢复小红书黄金环境时必须使用干净坑位；请换干净坑位，"
                "或明确允许脏坑位后再导入。"
            )
        else:
            summary = "目标坑位干净，可用于整机恢复。" if not non_running_items else "已显式允许脏坑位恢复。"

        return {
            "blocked": blocked,
            "target_index": int(target_index),
            "allow_dirty_target_index": bool(allow_dirty_target_index),
            "reusable": upstream_reusable,
            "clean": not running_items and not non_running_items,
            "summary": summary,
            "running_items": [
                cls._summarize_cloud(item, host_api_url)
                for item in running_items
            ],
            "existing_exited_or_other_items": [
                cls._summarize_cloud(item, host_api_url)
                for item in non_running_items
            ],
        }

    @classmethod
    def _build_restored_xhs_snapshot_gate(
        cls,
        snapshot: dict[str, Any],
        *,
        min_mmkv_files: int = MIN_RESTORED_XHS_MMKV_FILES,
    ) -> dict[str, Any]:
        stats = dict((snapshot or {}).get("stats") or {})
        mmkv_stats = dict(stats.get("mmkv") or {})
        owner_profile = dict((snapshot or {}).get("owner_profile") or {})
        try:
            mmkv_selected = int(mmkv_stats.get("selected") or 0)
        except (TypeError, ValueError):
            mmkv_selected = 0
        has_owner_profile = bool((snapshot or {}).get("has_owner_profile"))
        owner_identity = cls._first_non_empty(
            owner_profile.get("owner_red_id"),
            owner_profile.get("owner_user_id"),
        )
        snapshot_status = str((snapshot or {}).get("status") or "").lower()
        problems: list[str] = []
        if snapshot_status in {"", "failed", "skipped"}:
            problems.append(f"快照状态异常({snapshot_status or 'empty'})")
        if mmkv_selected < min_mmkv_files:
            problems.append(f"MMKV 首帧只读到 {mmkv_selected}/{min_mmkv_files}")
        if not has_owner_profile or not owner_identity:
            problems.append("owner_profile 未承接")

        blocked = bool(problems)
        return {
            "blocked": blocked,
            "status": "failed" if blocked else "passed",
            "snapshot_status": snapshot_status or None,
            "min_mmkv_files": int(min_mmkv_files),
            "mmkv_selected": mmkv_selected,
            "has_owner_profile": has_owner_profile,
            "owner_identity": owner_identity or None,
            "problems": problems,
            "summary": (
                "恢复后小红书私有数据首帧不完整："
                + "；".join(problems)
                + "。不要继续用这个实例判断封控，直接换干净坑位重导。"
                if blocked
                else "恢复后小红书私有数据首帧完整。"
            ),
        }

    @staticmethod
    def _read_backup_json_member_from_archive(
        archive: tarfile.TarFile,
        members: List[tarfile.TarInfo],
        *suffixes: str,
    ) -> Dict[str, Any]:
        for suffix in suffixes:
            member = next((item for item in members if item.name.endswith(suffix)), None)
            if not member:
                continue
            handle = archive.extractfile(member)
            if handle is None:
                continue
            payload = json.load(handle)
            if isinstance(payload, dict):
                return payload
        return {}

    @classmethod
    def _extract_backup_profile(cls, backup_path: Path) -> Dict[str, Any]:
        try:
            with tarfile.open(backup_path, "r:gz") as archive:
                members = archive.getmembers()
                cfg = cls._read_backup_json_member_from_archive(archive, members, *BACKUP_PROFILE_MEMBER_SUFFIXES["cfg"])
                device_info = cls._read_backup_json_member_from_archive(archive, members, *BACKUP_PROFILE_MEMBER_SUFFIXES["device_info"])
                telephone = cls._read_backup_json_member_from_archive(archive, members, *BACKUP_PROFILE_MEMBER_SUFFIXES["telephone"])
                myt = cls._read_backup_json_member_from_archive(archive, members, *BACKUP_PROFILE_MEMBER_SUFFIXES["myt"])
        except Exception as exc:  # noqa: BLE001
            logger.warning(f"读取备份元数据失败: {backup_path} - {exc}")
            cfg = {}
            device_info = {}
            telephone = {}
            myt = {}

        build = ((device_info.get("prop") or {}).get("Build") or {}) if isinstance(device_info, dict) else {}
        base = (device_info.get("base") or {}) if isinstance(device_info, dict) else {}
        system_properties = ((device_info.get("system") or {}).get("systemProperties") or {}) if isinstance(device_info, dict) else {}
        overlay = (cfg.get("overlay") or {}) if isinstance(cfg, dict) else {}
        telephone_info = (telephone.get("telephone") or {}) if isinstance(telephone, dict) else {}
        myt_config = (myt.get("config") or {}) if isinstance(myt, dict) else {}
        myt_labels = (myt_config.get("Labels") or {}) if isinstance(myt_config, dict) else {}

        local_model = cls._first_non_empty(
            cfg.get("model"),
            base.get("deviceName"),
            build.get("Build.MODEL"),
        )
        manufacturer = cls._first_non_empty(
            build.get("Build.MANUFACTURER"),
            system_properties.get("ro.product.manufacturer"),
        )
        brand = cls._first_non_empty(
            build.get("Build.BRAND"),
            manufacturer,
        )
        android_release = cls._first_non_empty(
            build.get("VERSION.RELEASE"),
            system_properties.get("ro.build.version.release"),
        )
        summary_parts = [item for item in (brand, local_model, f"Android {android_release}" if android_release else "", myt.get("platform")) if item]

        return {
            "local_model": local_model,
            "manufacturer": manufacturer,
            "brand": brand,
            "device": cls._first_non_empty(build.get("Build.DEVICE")),
            "product": cls._first_non_empty(build.get("Build.PRODUCT")),
            "board": cls._first_non_empty(build.get("Build.BOARD")),
            "hardware": cls._first_non_empty(build.get("Build.HARDWARE")),
            "fingerprint": cls._first_non_empty(build.get("Build.FINGERPRINT")),
            "android_release": android_release,
            "sdk_int": build.get("VERSION.SDK_INT") or build.get("VERSION.SDK"),
            "platform": cls._first_non_empty(myt.get("platform")),
            "image": cls._first_non_empty(myt_config.get("Image")),
            "container_model": cls._first_non_empty(myt_labels.get("m")),
            "android_id": cls._first_non_empty(overlay.get("android_id")),
            "serial_number": cls._first_non_empty(overlay.get("serial_number"), overlay.get("SERIALNUMBER")),
            "imei": cls._first_non_empty(overlay.get("imei"), overlay.get("IMEI")),
            "user_agent": cls._first_non_empty(telephone_info.get("mmsUserAgent")),
            "summary": " / ".join(summary_parts),
        }

    def _load_jobs_from_disk(self) -> None:
        for manifest_path in sorted(self.jobs_root.glob(f"*/{MANIFEST_FILE_NAME}")):
            try:
                payload = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"加载恢复清单失败: {manifest_path} - {exc}")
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
                self._append_log_local(payload, "warning", "服务重启，原运行中的恢复任务已标记为 interrupted。")
                self._write_manifest(payload)

            self._jobs[job_id] = payload

    def _write_manifest(self, job: Dict[str, Any]) -> None:
        manifest_path = self._manifest_path(job)
        manifest_path.parent.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding="utf-8")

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
        payload["manifest_url"] = f"/api/v1/backups/restore-jobs/{job_id}/manifest"

        for key in ("restored_xhs_snapshot",):
            snapshot = payload.get(key)
            if isinstance(snapshot, dict):
                artifact_name = snapshot.get("artifact_name")
                if artifact_name:
                    snapshot["download_url"] = (
                        f"/api/v1/backups/restore-jobs/{job_id}/files/{quote(str(artifact_name), safe='')}"
                    )
        return payload

    async def _save_job(self, job_id: str, *, broadcast: bool = True) -> Dict[str, Any]:
        async with self._lock:
            job = self._jobs[job_id]
            self._write_manifest(job)
            snapshot = self._with_urls(job)

        if broadcast:
            await push_restore_job_update(snapshot)
        return snapshot

    async def _append_log(self, job_id: str, level: str, message: str, *, broadcast: bool = True) -> Dict[str, Any]:
        async with self._lock:
            job = self._jobs[job_id]
            self._append_log_local(job, level, message)
            self._write_manifest(job)
            snapshot = self._with_urls(job)

        if broadcast:
            await push_restore_job_update(snapshot)
        return snapshot

    async def _update_job(self, job_id: str, *, broadcast: bool = True, **updates: Any) -> Dict[str, Any]:
        async with self._lock:
            job = self._jobs[job_id]
            job.update(updates)
            self._write_manifest(job)
            snapshot = self._with_urls(job)

        if broadcast:
            await push_restore_job_update(snapshot)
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
        source_job_id: str,
        artifact_name: str,
        target_name: str,
        target_index: int,
        auto_start: bool = True,
        verify_checksum: bool = True,
        verify_xhs_snapshot: bool = True,
        allow_identity_mismatch: bool = False,
        allow_dirty_target_index: bool = False,
        wait_timeout: int = 240,
        host_api_url: Optional[str] = None,
    ) -> Dict[str, Any]:
        source_job_id = str(source_job_id or "").strip()
        artifact_name = str(artifact_name or "").strip()
        target_name = str(target_name or "").strip()
        if not source_job_id or not artifact_name:
            raise ValueError("恢复任务必须指定来源备份。")
        if not target_name:
            raise ValueError("恢复任务必须填写目标云机名称。")
        if int(target_index or 0) <= 0:
            raise ValueError("恢复任务必须填写有效的目标坑位。")

        source_item, backup_path, source_job = await backup_manager.resolve_backup_item(source_job_id, artifact_name)
        if source_job is None:
            raise ValueError("来源备份任务不存在。")
        if source_item is None or backup_path is None:
            raise ValueError("来源备份文件不存在。")
        backup_profile = await asyncio.to_thread(self._extract_backup_profile, backup_path)
        identity_guard = self._build_identity_guard(
            source_xhs_snapshot=deepcopy(source_item.get("xhs_snapshot") or {}),
            source_cloud_name=source_item.get("cloud_name") or "",
            target_name=target_name,
            allow_identity_mismatch=bool(allow_identity_mismatch),
            phase="恢复任务创建校验",
        )
        if identity_guard.get("blocked"):
            raise ValueError(identity_guard.get("summary") or "恢复任务创建校验失败")

        settings = get_settings()
        resolved_host_api_url = str(host_api_url or settings.MYT_HOST_API_URL).rstrip("/")
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        job_id = f"restore_{uuid.uuid4().hex[:10]}"
        job_label = f"restore-{self._sanitize_label(target_name)}-{timestamp}"
        job_dir = self.jobs_root / f"{timestamp}_{self._sanitize_label(target_name)}_{job_id}"
        archives_dir = job_dir / ARCHIVES_DIR_NAME
        archives_dir.mkdir(parents=True, exist_ok=True)

        job = {
            "job_id": job_id,
            "label": job_label,
            "status": "queued",
            "stage": "queued",
            "host_api_url": resolved_host_api_url,
            "source_job_id": source_job_id,
            "source_job_label": source_job.get("label"),
            "source_cloud_name": source_item.get("cloud_name") or "",
            "source_artifact_name": artifact_name,
            "source_local_path": str(backup_path),
            "source_backup_size_bytes": int(source_item.get("downloaded_size_bytes") or backup_path.stat().st_size),
            "source_backup_sha256": str(source_item.get("sha256") or ""),
            "source_xhs_snapshot": deepcopy(source_item.get("xhs_snapshot") or {}),
            "backup_profile": backup_profile,
            "target_name": target_name,
            "target_index": int(target_index),
            "auto_start": bool(auto_start),
            "verify_checksum": bool(verify_checksum),
            "verify_xhs_snapshot": bool(verify_xhs_snapshot),
            "allow_identity_mismatch": bool(allow_identity_mismatch),
            "allow_dirty_target_index": bool(allow_dirty_target_index),
            "wait_timeout": int(wait_timeout),
            "job_dir": str(job_dir),
            "archives_dir": str(archives_dir),
            "identity_guard": identity_guard,
            "progress_percentage": 0,
            "checksum": {},
            "import_result": {},
            "imported_cloud": {},
            "target_index_guard": {},
            "model_prepare": {},
            "device_probe": {},
            "restored_xhs_snapshot": {},
            "restored_xhs_snapshot_gate": {},
            "comparison": {},
            "created_at": self._now(),
            "started_at": None,
            "finished_at": None,
            "logs": [],
        }

        self._append_log_local(job, "info", "恢复任务已创建，等待执行。")
        if backup_profile.get("summary"):
            self._append_log_local(job, "info", f"已识别备份机型元数据：{backup_profile['summary']}。")

        async with self._lock:
            self._jobs[job_id] = job
            self._write_manifest(job)
            if self._job_queue is None:
                self._job_queue = asyncio.Queue()
            await self._job_queue.put(job_id)

        await push_restore_job_update(self._with_urls(job))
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
                logger.exception(f"恢复任务执行失败: {job_id} - {exc}")
                await self._append_log(job_id, "error", f"任务失败: {exc}")
                await self._update_job(
                    job_id,
                    status="failed",
                    stage="failed",
                    finished_at=self._now(),
                    progress_percentage=100,
                    broadcast=True,
                )
            finally:
                self._job_queue.task_done()

    @staticmethod
    def _summarize_cloud(item: Dict[str, Any], host_api_url: str) -> Dict[str, Any]:
        device_payload = build_device_payload_from_cloud_item(item, host_api_url, unique_suffix=str(item.get("name") or ""))
        return {
            "name": item.get("name"),
            "status": item.get("status"),
            "index_num": item.get("indexNum"),
            "runtime_ip": item.get("ip"),
            "android_type": item.get("androidType"),
            "api_port": (device_payload or {}).get("port"),
            "host_ip": (device_payload or {}).get("ip_address"),
        }

    @staticmethod
    def _probe_device_api_sync(device_payload: Optional[dict[str, Any]]) -> Dict[str, Any]:
        if not device_payload:
            return {"success": False, "message": "未识别到设备 API 端口"}

        client = None
        try:
            client = build_device_client(device_payload, timeout_seconds=5)
            result = client.get_clipboard()
            code = result.get("code") if isinstance(result, dict) else None
            if code in {0, 200}:
                return {"success": True, "code": code, "raw": result}
            return {"success": False, "code": code, "raw": result, "message": str(result)}
        except Exception as exc:  # noqa: BLE001
            return {"success": False, "message": str(exc)}
        finally:
            if client:
                try:
                    client.close()
                except Exception:
                    pass

    async def _run_job(self, job_id: str) -> None:
        job = await self.get_job(job_id)
        if not job:
            return

        await self._update_job(
            job_id,
            status="running",
            stage="preflight",
            started_at=self._now(),
            finished_at=None,
            progress_percentage=5,
        )
        await self._append_log(job_id, "info", f"开始恢复 {job['source_cloud_name']} -> {job['target_name']}@{job['target_index']}。")
        identity_guard = self._build_identity_guard(
            source_xhs_snapshot=deepcopy(job.get("source_xhs_snapshot") or {}),
            source_cloud_name=job.get("source_cloud_name") or "",
            target_name=job.get("target_name") or "",
            allow_identity_mismatch=bool(job.get("allow_identity_mismatch")),
            phase="恢复执行前校验",
        )
        await self._update_job(job_id, identity_guard=identity_guard, progress_percentage=8)
        if identity_guard.get("blocked"):
            raise RuntimeError(identity_guard.get("summary") or "恢复执行前校验失败")

        backup_path = Path(job["source_local_path"]).expanduser().resolve()
        if not backup_path.exists() or not backup_path.is_file():
            raise RuntimeError(f"来源备份文件不存在: {backup_path}")

        expected_sha256 = str(job.get("source_backup_sha256") or "").strip().lower()
        expected_size = int(job.get("source_backup_size_bytes") or 0)
        if job.get("verify_checksum"):
            await self._append_log(job_id, "info", "开始校验来源备份文件完整性。")
            actual_sha256 = await asyncio.to_thread(sha256_file, backup_path)
            actual_size = backup_path.stat().st_size
            checksum_payload = {
                "expected_sha256": expected_sha256,
                "actual_sha256": actual_sha256,
                "expected_size_bytes": expected_size,
                "actual_size_bytes": actual_size,
                "matched": (not expected_sha256 or expected_sha256 == actual_sha256) and (not expected_size or expected_size == actual_size),
            }
            await self._update_job(job_id, checksum=checksum_payload, progress_percentage=18)
            if expected_sha256 and expected_sha256 != actual_sha256:
                raise RuntimeError("来源备份文件 SHA256 校验失败，已拒绝继续导入。")
            if expected_size and expected_size != actual_size:
                raise RuntimeError("来源备份文件大小校验失败，已拒绝继续导入。")
            await self._append_log(job_id, "info", "来源备份文件完整性校验通过。")
        else:
            await self._update_job(job_id, progress_percentage=15)

        settings = get_settings()
        api = MoyuntengHostAPI(job["host_api_url"], timeout=max(int(settings.MYT_HOST_API_TIMEOUT or 20), 120))
        try:
            await self._update_job(job_id, stage="preflight_remote", progress_percentage=25)

            existing_payload = await api.list_android_clouds(name=job["target_name"])
            existing_items = [
                item
                for item in api.extract_items(existing_payload)
                if str(item.get("name") or "").strip() == str(job["target_name"])
            ]
            if existing_items:
                raise RuntimeError(f"目标云机名称已存在: {job['target_name']}，请更换名称后重试。")

            reuse_payload = await api.ensure_index_reusable(int(job["target_index"]))
            target_index_guard = self._build_target_index_guard(
                reuse_payload,
                target_index=int(job["target_index"]),
                host_api_url=job["host_api_url"],
                allow_dirty_target_index=bool(job.get("allow_dirty_target_index")),
            )
            await self._update_job(job_id, target_index_guard=target_index_guard)
            if target_index_guard.get("blocked"):
                raise RuntimeError(target_index_guard.get("summary") or "目标坑位不满足恢复条件")
            await self._append_log(job_id, "info", target_index_guard.get("summary") or f"目标坑位 {job['target_index']} 已确认可复用。")

            await self._update_job(job_id, stage="importing", progress_percentage=40)
            import_result = await api.import_android_cloud_auto(
                backup_path,
                name=job["target_name"],
                index_num=int(job["target_index"]),
                timeout=max(int(job.get("wait_timeout") or 240), 1800),
                explicit_server_backup_name=str(job.get("source_artifact_name") or "").strip() or None,
            )
            await self._update_job(job_id, import_result=import_result)
            if not api.is_success(import_result):
                raise RuntimeError(import_result.get("message") or import_result.get("error") or "导入云机失败")
            import_meta = dict(import_result.get("_import_meta") or {})
            import_mode = str(import_meta.get("mode") or "").strip()
            if import_mode == "server_local":
                server_backup_name = str(import_meta.get("server_backup_name") or "").strip() or str(job.get("source_artifact_name") or "")
                await self._append_log(job_id, "info", f"命中服务器本地备份池，直接本地导入: {server_backup_name}")
            elif import_mode == "upload":
                fallback_reason = str(import_meta.get("local_fallback_reason") or "").strip()
                await self._append_log(
                    job_id,
                    "warning",
                    f"未命中服务器本地备份池，已回退为上传整包导入。{fallback_reason or ''}".strip(),
                )
            await self._append_log(job_id, "info", "主机导入接口已返回成功，等待云机实例出现。")

            await self._update_job(job_id, stage="waiting_cloud", progress_percentage=58)
            imported = await api.wait_for_cloud(job["target_name"], desired_status=None, timeout=int(job["wait_timeout"]))
            if not imported:
                raise RuntimeError(f"导入后未在 {job['wait_timeout']}s 内找到目标云机 {job['target_name']}")

            imported_status = str(imported.get("status") or "").lower()
            should_start = bool(job.get("auto_start") or job.get("verify_xhs_snapshot"))
            if should_start and imported_status != "running":
                start_result = await api.start_android_cloud(job["target_name"])
                if not api.is_success(start_result):
                    raise RuntimeError(start_result.get("message") or start_result.get("error") or "导入后启动云机失败")
                imported = await api.wait_for_cloud(job["target_name"], desired_status="running", timeout=int(job["wait_timeout"]))
                if not imported:
                    raise RuntimeError(f"导入后云机 {job['target_name']} 未在 {job['wait_timeout']}s 内进入 running")
                await self._append_log(job_id, "info", "导入后的云机已启动完成。")

            imported_summary = self._summarize_cloud(imported, job["host_api_url"])
            await self._update_job(job_id, imported_cloud=imported_summary, stage="probing", progress_percentage=72)

            device_payload = build_device_payload_from_cloud_item(
                imported,
                job["host_api_url"],
                unique_suffix=f"restore:{job_id}:{job['target_name']}",
            )
            probe_result = await asyncio.to_thread(self._probe_device_api_sync, device_payload)
            await self._update_job(job_id, device_probe=probe_result, progress_percentage=78)
            if should_start and not probe_result.get("success"):
                raise RuntimeError(probe_result.get("message") or "导入后设备 API 探活失败")
            await self._append_log(job_id, "info", "导入后的设备 API 探活通过。")

            restored_xhs_snapshot: dict[str, Any] = {}
            comparison: dict[str, Any] = {}
            final_status = "completed"
            model_warning = False

            backup_profile = job.get("backup_profile") or {}
            model_hint = str(backup_profile.get("local_model") or "").strip()
            if model_hint:
                await self._update_job(job_id, stage="preparing_model", progress_percentage=82)
                await self._append_log(job_id, "info", f"检测到备份原始机型 {model_hint}，导入后优先按该机型预置。")
                try:
                    model_prepare_result = await api.switch_android_model(job["target_name"], local_model=model_hint)
                    applied = api.is_success(model_prepare_result)
                    await self._update_job(
                        job_id,
                        model_prepare={
                            "requested_local_model": model_hint,
                            "applied": applied,
                            "result": model_prepare_result,
                            "applied_at": self._now(),
                        },
                    )
                    if applied:
                        await self._append_log(job_id, "info", f"已按备份元数据预置机型：{model_hint}。")
                        if should_start:
                            imported = await api.wait_for_cloud(
                                job["target_name"],
                                desired_status="running",
                                timeout=int(job["wait_timeout"]),
                            )
                            if not imported:
                                raise RuntimeError(f"机型预置后云机 {job['target_name']} 未在 {job['wait_timeout']}s 内恢复为 running")
                    else:
                        model_warning = True
                        await self._append_log(
                            job_id,
                            "warning",
                            f"机型预置未成功，先继续执行后续校验：{model_prepare_result}",
                        )
                except Exception as exc:  # noqa: BLE001
                    model_warning = True
                    await self._update_job(
                        job_id,
                        model_prepare={
                            "requested_local_model": model_hint,
                            "applied": False,
                            "error": str(exc),
                            "applied_at": self._now(),
                        },
                    )
                    await self._append_log(job_id, "warning", f"机型预置失败，将继续沿用导入结果：{exc}")

            if job.get("verify_xhs_snapshot"):
                await self._update_job(job_id, stage="xhs_validation", progress_percentage=86)
                restored_xhs_snapshot = await asyncio.to_thread(
                    capture_xhs_readonly_snapshot,
                    device_payload,
                    artifact_dir=self._archives_dir(job),
                    artifact_basename=f"{self._sanitize_label(job['target_name'])}-restored-xhs-{datetime.now().strftime('%Y%m%d_%H%M%S')}",
                    include_databases=True,
                    scan_namespace="moyunteng_xhs_backup_restored",
                )
                restored_xhs_snapshot_gate = self._build_restored_xhs_snapshot_gate(restored_xhs_snapshot)
                comparison = compare_xhs_snapshots(job.get("source_xhs_snapshot") or {}, restored_xhs_snapshot)
                post_restore_identity_guard = self._build_identity_guard(
                    source_xhs_snapshot=restored_xhs_snapshot,
                    source_cloud_name=job.get("source_cloud_name") or "",
                    target_name=job.get("target_name") or "",
                    allow_identity_mismatch=bool(job.get("allow_identity_mismatch")),
                    phase="恢复后账号校验",
                )
                await self._update_job(
                    job_id,
                    restored_xhs_snapshot=restored_xhs_snapshot,
                    restored_xhs_snapshot_gate=restored_xhs_snapshot_gate,
                    comparison=comparison,
                    post_restore_identity_guard=post_restore_identity_guard,
                    progress_percentage=94,
                )
                if restored_xhs_snapshot_gate.get("blocked"):
                    raise RuntimeError(restored_xhs_snapshot_gate.get("summary") or "恢复后小红书私有数据首帧不完整")
                if post_restore_identity_guard.get("blocked"):
                    raise RuntimeError(post_restore_identity_guard.get("summary") or "恢复后账号校验失败")
                if comparison.get("status") == "failed":
                    raise RuntimeError(comparison.get("summary") or "导入后小红书快照校验失败")
                if comparison.get("status") in {"warning", "skipped"}:
                    final_status = "completed_with_warnings"
                    await self._append_log(
                        job_id,
                        "warning",
                        comparison.get("summary") or "导入已完成，但小红书快照比对存在告警。",
                    )
                else:
                    await self._append_log(job_id, "info", comparison.get("summary") or "小红书快照校验通过。")
            elif model_warning:
                final_status = "completed_with_warnings"

            await self._append_log(job_id, "info", "恢复任务执行完成。")
            await self._update_job(
                job_id,
                status=final_status,
                stage="finished",
                finished_at=self._now(),
                progress_percentage=100,
            )
        finally:
            try:
                await api.close()
            except Exception:
                pass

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


restore_manager = CloudRestoreManager()
