from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse

from app.schemas.backup import BackupJobCreate, RestoreJobCreate, XHSAppBackupJobCreate, XHSAppRestoreJobCreate
from app.services.cloud_backup_manager import backup_manager
from app.services.cloud_restore_manager import restore_manager
from app.services.xhs_app_job_manager import xhs_app_backup_manager, xhs_app_restore_manager

router = APIRouter()


@router.post("/jobs")
async def create_backup_job(payload: BackupJobCreate):
    try:
        job = await backup_manager.start_job(
            mode=payload.mode,
            cloud_names=payload.cloud_names,
            label=payload.label,
            export_timeout=payload.export_timeout,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "success": True,
        "data": job,
    }


@router.get("/jobs")
async def list_backup_jobs(limit: int = Query(default=30, ge=1, le=200)):
    jobs = await backup_manager.list_jobs(limit=limit)
    return {
        "success": True,
        "data": {
            "total": len(jobs),
            "jobs": jobs,
        },
    }


@router.get("/jobs/{job_id}")
async def get_backup_job(job_id: str):
    job = await backup_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="整机备份任务不存在。")

    return {
        "success": True,
        "data": job,
    }


@router.get("/jobs/{job_id}/manifest")
async def download_backup_manifest(job_id: str):
    manifest_path = await backup_manager.get_manifest_path(job_id)
    if not manifest_path:
        raise HTTPException(status_code=404, detail="整机备份清单不存在。")

    return FileResponse(
        manifest_path,
        media_type="application/json",
        filename=f"{job_id}-manifest.json",
    )


@router.get("/jobs/{job_id}/files/{artifact_name:path}")
async def download_backup_artifact(job_id: str, artifact_name: str):
    artifact_path = await backup_manager.get_artifact_path(job_id, artifact_name)
    if not artifact_path:
        raise HTTPException(status_code=404, detail="整机备份文件不存在。")

    return FileResponse(
        artifact_path,
        media_type="application/octet-stream",
        filename=artifact_path.name,
    )


@router.post("/restore-jobs")
async def create_restore_job(payload: RestoreJobCreate):
    try:
        job = await restore_manager.start_job(
            source_job_id=payload.source_job_id,
            artifact_name=payload.artifact_name,
            target_name=payload.target_name,
            target_index=payload.target_index,
            auto_start=payload.auto_start,
            verify_checksum=payload.verify_checksum,
            verify_xhs_snapshot=payload.verify_xhs_snapshot,
            allow_identity_mismatch=payload.allow_identity_mismatch,
            allow_dirty_target_index=payload.allow_dirty_target_index,
            wait_timeout=payload.wait_timeout,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "success": True,
        "data": job,
    }


@router.get("/restore-jobs")
async def list_restore_jobs(limit: int = Query(default=30, ge=1, le=200)):
    jobs = await restore_manager.list_jobs(limit=limit)
    return {
        "success": True,
        "data": {
            "total": len(jobs),
            "jobs": jobs,
        },
    }


@router.get("/restore-jobs/{job_id}")
async def get_restore_job(job_id: str):
    job = await restore_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="整机恢复任务不存在。")

    return {
        "success": True,
        "data": job,
    }


@router.get("/restore-jobs/{job_id}/manifest")
async def download_restore_manifest(job_id: str):
    manifest_path = await restore_manager.get_manifest_path(job_id)
    if not manifest_path:
        raise HTTPException(status_code=404, detail="整机恢复清单不存在。")

    return FileResponse(
        manifest_path,
        media_type="application/json",
        filename=f"{job_id}-manifest.json",
    )


@router.get("/restore-jobs/{job_id}/files/{artifact_name:path}")
async def download_restore_artifact(job_id: str, artifact_name: str):
    artifact_path = await restore_manager.get_artifact_path(job_id, artifact_name)
    if not artifact_path:
        raise HTTPException(status_code=404, detail="整机恢复侧车文件不存在。")

    return FileResponse(
        artifact_path,
        media_type="application/octet-stream",
        filename=artifact_path.name,
    )


@router.post("/xhs-app/jobs")
async def create_xhs_app_backup_job(payload: XHSAppBackupJobCreate):
    try:
        job = await xhs_app_backup_manager.start_job(
            mode=payload.mode,
            cloud_names=payload.cloud_names,
            label=payload.label,
            strict_clone=payload.strict_clone,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "success": True,
        "data": job,
    }


@router.get("/xhs-app/jobs")
async def list_xhs_app_backup_jobs(limit: int = Query(default=30, ge=1, le=200)):
    jobs = await xhs_app_backup_manager.list_jobs(limit=limit)
    return {
        "success": True,
        "data": {
            "total": len(jobs),
            "jobs": jobs,
        },
    }


@router.get("/xhs-app/jobs/{job_id}")
async def get_xhs_app_backup_job(job_id: str):
    job = await xhs_app_backup_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="小红书数据备份任务不存在。")
    return {
        "success": True,
        "data": job,
    }


@router.get("/xhs-app/jobs/{job_id}/manifest")
async def download_xhs_app_backup_manifest(job_id: str):
    manifest_path = await xhs_app_backup_manager.get_manifest_path(job_id)
    if not manifest_path:
        raise HTTPException(status_code=404, detail="小红书数据备份清单不存在。")
    return FileResponse(
        manifest_path,
        media_type="application/json",
        filename=f"{job_id}-manifest.json",
    )


@router.get("/xhs-app/jobs/{job_id}/files/{artifact_name:path}")
async def download_xhs_app_backup_artifact(job_id: str, artifact_name: str):
    artifact_path = await xhs_app_backup_manager.get_artifact_path(job_id, artifact_name)
    if not artifact_path:
        raise HTTPException(status_code=404, detail="小红书数据备份文件不存在。")
    return FileResponse(
        artifact_path,
        media_type="application/octet-stream",
        filename=artifact_path.name,
    )


@router.get("/xhs-app/packages")
async def list_xhs_app_local_packages(
    limit: int = Query(default=1000, ge=1, le=5000),
    search: Optional[str] = Query(default=None),
):
    packages = await xhs_app_backup_manager.list_local_packages(limit=limit, search=search)
    return {
        "success": True,
        "data": {
            "total": len(packages),
            "source_job_id": "local_xhs_packages",
            "packages": packages,
        },
    }


@router.get("/xhs-app/packages/{package_id}/file")
async def download_xhs_app_local_package(package_id: str):
    package_path = await xhs_app_backup_manager.get_local_package_path(package_id)
    if not package_path:
        raise HTTPException(status_code=404, detail="本地小红书数据包不存在。")
    return FileResponse(
        package_path,
        media_type="application/octet-stream",
        filename=package_path.name,
    )


@router.post("/xhs-app/restore-jobs")
async def create_xhs_app_restore_job(payload: XHSAppRestoreJobCreate):
    try:
        job = await xhs_app_restore_manager.start_job(
            source_job_id=payload.source_job_id,
            artifact_name=payload.artifact_name,
            target_cloud_name=payload.target_cloud_name,
            target_slot_index=payload.target_slot_index,
            target_slot_id=payload.target_slot_id,
            target_slot_key=payload.target_slot_key,
            target_slot_label=payload.target_slot_label,
            label=payload.label,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    return {
        "success": True,
        "data": job,
    }


@router.get("/xhs-app/restore-jobs")
async def list_xhs_app_restore_jobs(limit: int = Query(default=30, ge=1, le=5000)):
    jobs = await xhs_app_restore_manager.list_jobs(limit=limit)
    return {
        "success": True,
        "data": {
            "total": len(jobs),
            "jobs": jobs,
        },
    }


@router.get("/xhs-app/restore-jobs/{job_id}")
async def get_xhs_app_restore_job(job_id: str):
    job = await xhs_app_restore_manager.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="小红书数据恢复任务不存在。")
    return {
        "success": True,
        "data": job,
    }


@router.get("/xhs-app/restore-jobs/{job_id}/manifest")
async def download_xhs_app_restore_manifest(job_id: str):
    manifest_path = await xhs_app_restore_manager.get_manifest_path(job_id)
    if not manifest_path:
        raise HTTPException(status_code=404, detail="小红书数据恢复清单不存在。")
    return FileResponse(
        manifest_path,
        media_type="application/json",
        filename=f"{job_id}-manifest.json",
    )


@router.get("/xhs-app/restore-jobs/{job_id}/files/{artifact_name:path}")
async def download_xhs_app_restore_artifact(job_id: str, artifact_name: str):
    artifact_path = await xhs_app_restore_manager.get_artifact_path(job_id, artifact_name)
    if not artifact_path:
        raise HTTPException(status_code=404, detail="小红书数据恢复侧车文件不存在。")
    return FileResponse(
        artifact_path,
        media_type="application/octet-stream",
        filename=artifact_path.name,
    )
