from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field


class BackupJobCreate(BaseModel):
    mode: Literal["single", "batch", "all"] = Field(
        ...,
        description="整机备份模式：single 单机，batch 批量，all 全量",
    )
    cloud_names: list[str] = Field(
        default_factory=list,
        description="要整机备份的云机名称列表；全量备份时可留空",
    )
    label: Optional[str] = Field(
        default=None,
        description="整机备份任务标签，默认自动生成",
    )
    export_timeout: int = Field(
        default=7200,
        ge=60,
        le=28800,
        description="单个云机导出超时时间，单位秒",
    )


class RestoreJobCreate(BaseModel):
    source_job_id: str = Field(..., description="来源整机备份任务 ID")
    artifact_name: str = Field(..., description="来源整机备份文件名")
    target_name: str = Field(..., min_length=1, description="导入后的目标云机名称")
    target_index: int = Field(..., ge=1, le=9999, description="目标坑位号")
    auto_start: bool = Field(default=True, description="导入后自动启动云机")
    verify_checksum: bool = Field(default=True, description="导入前校验备份文件大小和 SHA256")
    verify_xhs_snapshot: bool = Field(default=True, description="导入后执行小红书只读快照校验")
    allow_identity_mismatch: bool = Field(
        default=False,
        description="是否显式允许跨账号恢复；默认 false，禁止把 A 号数据导入 B 号云机",
    )
    allow_dirty_target_index: bool = Field(
        default=False,
        description="是否显式允许导入到有历史 exited/非 running 残留的坑位；默认要求整机恢复目标坑位干净",
    )
    wait_timeout: int = Field(
        default=240,
        ge=60,
        le=3600,
        description="等待导入实例出现/启动的超时时间，单位秒",
    )


class XHSAppBackupJobCreate(BaseModel):
    mode: Literal["single", "batch"] = Field(
        ...,
        description="小红书数据备份模式：single 单机，batch 批量",
    )
    cloud_names: list[str] = Field(
        default_factory=list,
        description="要备份小红书数据的云机名称列表",
    )
    label: Optional[str] = Field(
        default=None,
        description="小红书数据备份任务标签，默认自动生成",
    )
    strict_clone: bool = Field(
        default=True,
        description="是否按当前固定流程抓取严格同构所需字段",
    )


class XHSAppRestoreJobCreate(BaseModel):
    source_job_id: str = Field(..., description="来源小红书数据备份任务 ID")
    artifact_name: str = Field(..., description="来源小红书数据备份文件名")
    target_cloud_name: str = Field(..., min_length=1, description="目标云机名称")
    target_slot_index: Optional[int] = Field(default=None, ge=1, le=9999, description="目标坑位号")
    target_slot_id: Optional[int] = Field(default=None, ge=1, description="目标坑位数据库 ID")
    target_slot_key: Optional[str] = Field(default=None, description="前端选择的目标坑位唯一键")
    target_slot_label: Optional[str] = Field(default=None, description="目标坑位展示名称")
    label: Optional[str] = Field(
        default=None,
        description="恢复任务标签，默认自动生成",
    )
