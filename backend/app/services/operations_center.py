"""
运营中台聚合服务
统一为首页、任务中心和统计页提供聚合后的真实数据。
"""
import json
import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from types import SimpleNamespace
from typing import Any, Dict, List, Optional

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.cloud_instance import CloudInstance
from app.models.device import Device
from app.models.log import OperationLog
from app.models.slot import Slot
from app.models.task import Task
from app.services.account_manager import AccountManager
from app.services.device_manager import DeviceManager


TASK_LABELS = {
    "register": "批量注册",
    "device_check": "设备巡检",
    "profile_update": "资料补全",
    "content_review": "内容复核",
    "recovery_check": "恢复检查",
    "post": "内容发布",
    "like": "互动任务",
    "comment": "评论任务",
    "follow": "关注任务",
}

TASK_CATEGORIES = {
    "register": "account",
    "device_check": "device",
    "profile_update": "account",
    "content_review": "content",
    "recovery_check": "device",
    "post": "content",
    "like": "content",
    "comment": "content",
    "follow": "account",
}

STATUS_SUMMARIES = {
    "pending": "等待执行",
    "queued": "等待执行",
    "running": "任务执行中",
    "completed": "任务已完成",
    "failed": "任务执行失败",
    "cancelled": "任务已取消",
    "success": "执行成功",
}


class OperationsCenterService:
    """首页、任务和统计聚合服务。"""

    PRIVATE_IP_RE = re.compile(r"^172\.(1[6-9]|2\d|3[0-1])\.")

    @staticmethod
    def _cloud_metadata(active_cloud: Optional[CloudInstance]) -> dict[str, Any]:
        if active_cloud is None:
            return {}
        return OperationsCenterService._parse_json(getattr(active_cloud, "metadata_json", None), {}) or {}

    @staticmethod
    def _cloud_has_proxy(active_cloud: Optional[CloudInstance], device: Optional[Device]) -> bool:
        if device is not None and str(getattr(device, "proxy_ip", "") or "").strip():
            return True
        metadata = OperationsCenterService._cloud_metadata(active_cloud)
        return bool(
            str(metadata.get("s5IP") or "").strip()
            and str(metadata.get("s5Port") or "").strip()
        )

    @staticmethod
    def _is_temporary_cloud_name(name: Any) -> bool:
        text = str(name or "").strip().lower()
        if not text:
            return False
        return text.startswith("xhs-reg-") or text.startswith("test_copy") or text.startswith("xhsbeifen")

    @staticmethod
    def _enum_value(value: Any, default: str = "") -> str:
        if value is None:
            return default
        if hasattr(value, "value"):
            return str(value.value).lower()
        return str(value).lower()

    @staticmethod
    def _parse_json(value: Any, default: Any):
        if value in (None, ""):
            return default
        if isinstance(value, (dict, list)):
            return value
        if isinstance(value, str):
            try:
                return json.loads(value)
            except Exception:
                return default
        return default

    @staticmethod
    def _to_iso(value: Optional[datetime]) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, str):
            text = value.strip()
            if not text:
                return None
            try:
                return datetime.fromisoformat(text.replace(" ", "T")).isoformat()
            except Exception:
                return text
        return value.isoformat() if hasattr(value, "isoformat") else str(value)

    @staticmethod
    def _to_datetime(value: Optional[str]) -> datetime:
        if not value:
            return datetime.min
        try:
            return datetime.fromisoformat(value.replace("Z", "+00:00"))
        except Exception:
            return datetime.min

    @staticmethod
    def _short_time(value: Optional[str]) -> str:
        dt = OperationsCenterService._to_datetime(value)
        return dt.strftime("%m-%d %H:%M") if dt != datetime.min else "--"

    @staticmethod
    def _priority_label(value: Any) -> str:
        if isinstance(value, str) and value.strip():
            return value
        if isinstance(value, (int, float)):
            if value >= 7:
                return "高"
            if value >= 4:
                return "中"
        return "低"

    @staticmethod
    def _priority_rank(label: str) -> int:
        return {"高": 3, "中": 2, "低": 1}.get(label, 1)

    @staticmethod
    def _task_label(task_type: str) -> str:
        return TASK_LABELS.get(task_type, task_type.replace("_", " ").strip() or "任务")

    @staticmethod
    def _task_category(task_type: str) -> str:
        return TASK_CATEGORIES.get(task_type, "device")

    @staticmethod
    def _task_types_for_category(category: Optional[str]) -> Optional[list[str]]:
        if not category or category == "all":
            return None
        return [task_type for task_type, item_category in TASK_CATEGORIES.items() if item_category == category]

    @staticmethod
    def _normalize_task_limit(limit: Optional[int], default: int = 200) -> int:
        try:
            value = int(limit or default)
        except Exception:
            value = default
        return max(1, min(value, 500))

    @staticmethod
    def _build_batch_logs(progress_rows: List[Dict[str, Any]]) -> List[str]:
        if not progress_rows:
            return ["任务已创建，等待设备回传进度"]

        logs = []
        for row in progress_rows[:3]:
            device_name = row.get("device_name") or f"设备 {row.get('device_id')}"
            message = row.get("message") or STATUS_SUMMARIES.get(row.get("status"), "状态已更新")
            logs.append(f"{device_name} · {message}")
        return logs

    @staticmethod
    def _build_batch_summary(task_type: str, task: Dict[str, Any], progress_rows: List[Dict[str, Any]]) -> str:
        if task.get("summary"):
            return task["summary"]
        if progress_rows:
            latest = progress_rows[0]
            message = latest.get("message") or STATUS_SUMMARIES.get(latest.get("status"), "等待执行")
            return f"{OperationsCenterService._task_label(task_type)}，最近进度：{message}"
        return f"{OperationsCenterService._task_label(task_type)}任务已创建"

    @staticmethod
    async def _fetch_batch_tasks(
        db: AsyncSession,
        *,
        status: Optional[str] = None,
        category: Optional[str] = None,
        limit: Optional[int] = None,
        task_key: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        where_parts = ["1 = 1"]
        params: Dict[str, Any] = {}
        if task_key:
            where_parts.append("batch_id = :batch_id")
            params["batch_id"] = task_key
        if status:
            where_parts.append("LOWER(status) = :status")
            params["status"] = status.lower()
        task_types = OperationsCenterService._task_types_for_category(category)
        if task_types is not None:
            if not task_types:
                return []
            task_type_params = {f"task_type_{index}": item for index, item in enumerate(task_types)}
            params.update(task_type_params)
            placeholders = ", ".join(f":task_type_{index}" for index in range(len(task_types)))
            where_parts.append(f"LOWER(task_type) IN ({placeholders})")
        if limit:
            params["limit"] = OperationsCenterService._normalize_task_limit(limit)
        limit_clause = "LIMIT :limit" if limit else ""
        result = await db.execute(
            text(
                f"""
                SELECT
                    id, batch_id, task_type, total_count, success_count, failed_count,
                    running_count, progress_percentage, status, config, summary,
                    created_by, created_at, started_at, completed_at
                FROM batch_tasks
                WHERE {" AND ".join(where_parts)}
                ORDER BY created_at DESC
                {limit_clause}
                """
            ),
            params,
        )
        rows = result.fetchall()
        if not rows:
            return []

        task_ids = [row[0] for row in rows]
        task_params = {f"task_id_{index}": task_id for index, task_id in enumerate(task_ids)}
        placeholders = ", ".join(f":task_id_{index}" for index, _ in enumerate(task_ids))

        progress_result = await db.execute(
            text(
                f"""
                SELECT
                    tp.task_id, tp.device_id, d.device_name, d.group_name, tp.status,
                    tp.progress, tp.message, tp.started_at, tp.completed_at, tp.updated_at
                FROM task_progress tp
                LEFT JOIN devices d ON d.id = tp.device_id
                WHERE tp.task_id IN ({placeholders})
                ORDER BY tp.updated_at DESC, tp.created_at DESC
                """
            ),
            task_params,
        )
        progress_rows = progress_result.fetchall()
        progress_map: Dict[int, List[Dict[str, Any]]] = defaultdict(list)

        for row in progress_rows:
            progress_map[row[0]].append(
                {
                    "device_id": row[1],
                    "device_name": row[2],
                    "group_name": row[3],
                    "status": OperationsCenterService._enum_value(row[4]),
                    "progress": row[5] or 0,
                    "message": row[6],
                    "started_at": OperationsCenterService._to_iso(row[7]),
                    "completed_at": OperationsCenterService._to_iso(row[8]),
                    "updated_at": OperationsCenterService._to_iso(row[9]),
                }
            )

        tasks = []
        for row in rows:
            task_type = OperationsCenterService._enum_value(row[2])
            status = OperationsCenterService._enum_value(row[8], "pending")
            current_rows = progress_map.get(row[0], [])
            group_names = [item["group_name"] for item in current_rows if item.get("group_name")]
            target_group = Counter(group_names).most_common(1)[0][0] if group_names else "未分组"
            priority = "高" if task_type == "register" else "中"
            summary = OperationsCenterService._build_batch_summary(
                task_type,
                {"summary": row[10]},
                current_rows,
            )

            tasks.append(
                {
                    "id": row[1],
                    "task_key": row[1],
                    "source": "batch",
                    "batch_id": row[1],
                    "task_name": f"{OperationsCenterService._task_label(task_type)}任务",
                    "task_type": task_type,
                    "category": OperationsCenterService._task_category(task_type),
                    "status": status,
                    "priority": priority,
                    "priority_rank": OperationsCenterService._priority_rank(priority),
                    "progress": round(float(row[7] or 0)),
                    "target_count": row[3] or len(current_rows),
                    "success_count": row[4] or 0,
                    "failed_count": row[5] or 0,
                    "running_count": row[6] or 0,
                    "creator": row[11] or "系统",
                    "target_group": target_group,
                    "summary": summary,
                    "logs": OperationsCenterService._build_batch_logs(current_rows),
                    "detail_rows": current_rows,
                    "created_at": OperationsCenterService._to_iso(row[12]),
                    "started_at": OperationsCenterService._to_iso(row[13]),
                    "completed_at": OperationsCenterService._to_iso(row[14]),
                }
            )

        return tasks

    @staticmethod
    async def _fetch_manual_tasks(
        db: AsyncSession,
        *,
        status: Optional[str] = None,
        category: Optional[str] = None,
        limit: Optional[int] = None,
        task_key: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        query = select(Task).order_by(Task.created_at.desc())
        if task_key:
            try:
                task_id = int(str(task_key).removeprefix("task_"))
            except Exception:
                return []
            query = query.where(Task.id == task_id)
        if status:
            query = query.where(func.lower(Task.status) == status.lower())
        task_types = OperationsCenterService._task_types_for_category(category)
        if task_types is not None:
            if not task_types:
                return []
            query = query.where(func.lower(Task.task_type).in_(task_types))
        if limit:
            query = query.limit(OperationsCenterService._normalize_task_limit(limit))

        result = await db.execute(query)
        rows = result.scalars().all()
        if not rows:
            return []

        task_ids = [row.id for row in rows]
        log_result = await db.execute(
            select(OperationLog)
            .where(OperationLog.task_id.in_(task_ids))
            .order_by(OperationLog.created_at.desc())
        )
        logs = log_result.scalars().all()
        log_map: Dict[int, List[OperationLog]] = defaultdict(list)
        for log in logs:
            log_map[log.task_id].append(log)

        tasks = []
        for row in rows:
            task_type = OperationsCenterService._enum_value(row.task_type)
            status = OperationsCenterService._enum_value(row.status, "pending")
            result_data = OperationsCenterService._parse_json(row.result, {})
            config = OperationsCenterService._parse_json(row.config, {})
            device_ids = OperationsCenterService._parse_json(row.device_ids, [])
            account_ids = OperationsCenterService._parse_json(row.account_ids, [])
            target_count = result_data.get("target_count") or max(len(device_ids), len(account_ids), 0)
            success_count = result_data.get("success_count")
            failed_count = result_data.get("failed_count")
            progress = result_data.get("progress_percentage")

            if success_count is None:
                success_count = target_count if status == "completed" else 0
            if failed_count is None:
                failed_count = target_count if status == "failed" else 0
            if progress is None:
                progress = 100 if status == "completed" else 60 if status == "running" else 0

            priority = OperationsCenterService._priority_label(row.priority)
            related_logs = log_map.get(row.id, [])
            serialized_logs = [
                log.message or log.error_detail or f"{log.operation_type} 状态更新"
                for log in related_logs[:3]
            ] or [STATUS_SUMMARIES.get(status, "任务已创建")]

            tasks.append(
                {
                    "id": f"task_{row.id}",
                    "task_key": f"task_{row.id}",
                    "source": "task",
                    "task_id": row.id,
                    "task_name": row.task_name,
                    "task_type": task_type,
                    "category": OperationsCenterService._task_category(task_type),
                    "status": status,
                    "priority": priority,
                    "priority_rank": OperationsCenterService._priority_rank(priority),
                    "progress": round(float(progress or 0)),
                    "target_count": target_count,
                    "success_count": success_count or 0,
                    "failed_count": failed_count or 0,
                    "running_count": result_data.get("running_count", 0),
                    "creator": row.created_by or "系统",
                    "target_group": config.get("group_name") or config.get("target_group") or "未指定",
                    "summary": result_data.get("summary") or config.get("summary") or f"{OperationsCenterService._task_label(task_type)}任务",
                    "logs": serialized_logs,
                    "detail_rows": [],
                    "created_at": OperationsCenterService._to_iso(row.created_at),
                    "started_at": OperationsCenterService._to_iso(row.start_time),
                    "completed_at": OperationsCenterService._to_iso(row.end_time),
                }
            )

        return tasks

    @staticmethod
    async def collect_tasks(
        db: AsyncSession,
        *,
        status: Optional[str] = None,
        category: Optional[str] = None,
        limit: Optional[int] = None,
    ) -> List[Dict[str, Any]]:
        source_limit = OperationsCenterService._normalize_task_limit(limit) if limit else None
        tasks = await OperationsCenterService._fetch_batch_tasks(
            db,
            status=status,
            category=category,
            limit=source_limit,
        )
        tasks.extend(
            await OperationsCenterService._fetch_manual_tasks(
                db,
                status=status,
                category=category,
                limit=source_limit,
            )
        )
        tasks.sort(key=lambda item: OperationsCenterService._to_datetime(item["created_at"]), reverse=True)
        return tasks

    @staticmethod
    def _task_metrics(tasks: List[Dict[str, Any]]) -> Dict[str, int]:
        return {
            "total": len(tasks),
            "running": sum(1 for item in tasks if item["status"] == "running"),
            "queued": sum(1 for item in tasks if item["status"] in {"pending", "queued"}),
            "failed": sum(1 for item in tasks if item["status"] == "failed"),
            "completed": sum(1 for item in tasks if item["status"] == "completed"),
        }

    @staticmethod
    async def list_tasks(
        db: AsyncSession,
        status: Optional[str] = None,
        category: Optional[str] = None,
        limit: int = 200,
    ) -> Dict[str, Any]:
        normalized_limit = OperationsCenterService._normalize_task_limit(limit)
        tasks = await OperationsCenterService.collect_tasks(
            db,
            status=status,
            category=category,
            limit=normalized_limit,
        )

        return {
            "tasks": tasks[:normalized_limit],
            "metrics": OperationsCenterService._task_metrics(tasks),
            "total": len(tasks),
        }

    @staticmethod
    async def get_task_detail(db: AsyncSession, task_key: str) -> Optional[Dict[str, Any]]:
        key = str(task_key or "").strip()
        if not key:
            return None
        tasks = await OperationsCenterService._fetch_batch_tasks(db, task_key=key, limit=1)
        if not tasks and key.startswith("task_"):
            tasks = await OperationsCenterService._fetch_manual_tasks(db, task_key=key, limit=1)
        return tasks[0] if tasks else None

    @staticmethod
    def _build_group_summary(devices: List[Device]) -> List[Dict[str, Any]]:
        groups: Dict[str, Dict[str, Any]] = {}
        for device in devices:
            group_name = device.group_name or "未分组"
            if group_name not in groups:
                groups[group_name] = {"group_name": group_name, "total": 0, "online": 0}

            groups[group_name]["total"] += 1
            if OperationsCenterService._enum_value(device.status) in {"online", "busy"}:
                groups[group_name]["online"] += 1

        return [
            {
                **group,
                "usage_rate": round((group["online"] / group["total"]) * 100) if group["total"] else 0,
            }
            for group in groups.values()
        ]

    @staticmethod
    def _build_region_share(devices: List[Device]) -> List[Dict[str, Any]]:
        region_map: Dict[str, int] = defaultdict(int)
        for device in devices:
            region_map[device.proxy_region or "未标记区域"] += 1

        return [
            {"name": name, "value": value}
            for name, value in sorted(region_map.items(), key=lambda item: item[1], reverse=True)
        ]

    @staticmethod
    def _build_risk_rows(accounts: List[Account]) -> List[Dict[str, Any]]:
        total = len(accounts) or 1
        rows = []
        for label, key in [("低风险", "low"), ("中风险", "medium"), ("高风险", "high")]:
            value = sum(1 for account in accounts if (account.risk_level or "low").lower() == key)
            rows.append(
                {
                    "label": label,
                    "value": value,
                    "percentage": round((value / total) * 100),
                }
            )
        return rows

    @staticmethod
    def _build_alerts(devices: List[Device], accounts: List[Account], tasks: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        alerts = []

        abnormal_devices = [
            device for device in devices
            if OperationsCenterService._enum_value(device.status) in {"offline", "error"}
        ]
        if abnormal_devices:
            alerts.append(
                {
                    "id": "alert_devices",
                    "level": "critical",
                    "title": f"{len(abnormal_devices)} 台设备状态异常",
                    "description": "优先检查离线与报错设备，避免影响当前任务链路。",
                    "time": datetime.now().strftime("%H:%M"),
                }
            )

        high_risk_accounts = [
            account for account in accounts
            if (account.risk_level or "low").lower() == "high"
        ]
        if high_risk_accounts:
            alerts.append(
                {
                    "id": "alert_accounts",
                    "level": "warning",
                    "title": f"{len(high_risk_accounts)} 个账号处于高风险",
                    "description": "建议先从设备、IP 和最近登录情况开始排查。",
                    "time": datetime.now().strftime("%H:%M"),
                }
            )

        failed_tasks = [task for task in tasks if task["status"] == "failed"]
        if failed_tasks:
            alerts.append(
                {
                    "id": "alert_tasks",
                    "level": "warning",
                    "title": f"{len(failed_tasks)} 个任务执行失败",
                    "description": "任务中心已保留失败日志，可直接查看每个任务的最近进度。",
                    "time": datetime.now().strftime("%H:%M"),
                }
            )

        if not alerts:
            alerts.append(
                {
                    "id": "alert_stable",
                    "level": "info",
                    "title": "当前资源池运行平稳",
                    "description": "设备、账号和任务暂未发现需要立即处理的异常项。",
                    "time": datetime.now().strftime("%H:%M"),
                }
            )

        return alerts[:4]

    @staticmethod
    def _build_activity_feed(
        devices: List[Device],
        accounts: List[Account],
        tasks: List[Dict[str, Any]],
    ) -> List[Dict[str, Any]]:
        entries = []

        for task in tasks[:4]:
            entries.append(
                {
                    "id": f"activity_{task['id']}",
                    "title": task["task_name"],
                    "meta": f"{task['target_group']} · {OperationsCenterService._short_time(task['created_at'])}",
                    "type": {
                        "completed": "success",
                        "failed": "danger",
                        "running": "running",
                    }.get(task["status"], "info"),
                    "_ts": OperationsCenterService._to_datetime(task["created_at"]),
                }
            )

        for device in sorted(devices, key=lambda item: item.last_heartbeat or datetime.min, reverse=True)[:3]:
            status = OperationsCenterService._enum_value(device.status)
            entries.append(
                {
                    "id": f"activity_device_{device.id}",
                    "title": (
                        f"{device.device_name} 心跳正常"
                        if status in {"online", "busy"}
                        else f"{device.device_name} 需要排查"
                    ),
                    "meta": f"{device.group_name or '未分组'} · {OperationsCenterService._short_time(OperationsCenterService._to_iso(device.last_heartbeat))}",
                    "type": "success" if status in {"online", "busy"} else "danger",
                    "_ts": device.last_heartbeat or datetime.min,
                }
            )

        for account in sorted(
            accounts,
            key=lambda item: item.last_active_at or item.last_login or item.created_at or datetime.min,
            reverse=True,
        )[:2]:
            latest_time = account.last_active_at or account.last_login or account.created_at
            entries.append(
                {
                    "id": f"activity_account_{account.id}",
                    "title": f"{account.display_name or account.nickname or account.phone} 最近活跃",
                    "meta": f"账号池 · {OperationsCenterService._short_time(OperationsCenterService._to_iso(latest_time))}",
                    "type": "success",
                    "_ts": latest_time or datetime.min,
                }
            )

        entries.sort(key=lambda item: item["_ts"], reverse=True)
        return [{key: value for key, value in item.items() if key != "_ts"} for item in entries[:6]]

    @staticmethod
    def _build_task_trend(tasks: List[Dict[str, Any]]) -> Dict[str, List[int]]:
        days = [
            (datetime.now() - timedelta(days=offset)).strftime("%m-%d")
            for offset in range(6, -1, -1)
        ]
        success_map = {day: 0 for day in days}
        failed_map = {day: 0 for day in days}

        for task in tasks:
            task_dt = OperationsCenterService._to_datetime(task.get("completed_at") or task.get("created_at"))
            if task_dt == datetime.min:
                continue

            day_key = task_dt.strftime("%m-%d")
            if day_key not in success_map:
                continue

            success_map[day_key] += task.get("success_count", 0)
            failed_map[day_key] += task.get("failed_count", 0)

            if task.get("status") == "completed" and task.get("success_count", 0) == 0:
                success_map[day_key] += 1
            if task.get("status") == "failed" and task.get("failed_count", 0) == 0:
                failed_map[day_key] += 1

        return {
            "days": days,
            "success": [success_map[day] for day in days],
            "failed": [failed_map[day] for day in days],
        }

    @staticmethod
    def _build_online_trend(device_total: int, online_count: int) -> Dict[str, Any]:
        days = [
            (datetime.now() - timedelta(days=offset)).strftime("%m-%d")
            for offset in range(6, -1, -1)
        ]
        rate = round((online_count / device_total) * 100) if device_total else 0
        return {
            "days": days,
            "values": [rate for _ in days],
            "mode": "current_snapshot_estimate",
        }

    @staticmethod
    def _is_private_like_ip(value: Optional[str]) -> bool:
        text = str(value or "").strip()
        if not text:
            return True
        return (
            text.startswith("10.")
            or text.startswith("127.")
            or text.startswith("192.168.")
            or bool(OperationsCenterService.PRIVATE_IP_RE.match(text))
        )

    @staticmethod
    def _slot_runtime_rank(slot: Slot) -> tuple[Any, ...]:
        return (
            1 if getattr(slot, "active_cloud_instance_id", None) else 0,
            0 if OperationsCenterService._is_private_like_ip(getattr(slot, "host_ip", None)) else 1,
            getattr(slot, "updated_at", None) or datetime.min,
            getattr(slot, "last_runtime_seen_at", None) or datetime.min,
            int(getattr(slot, "id", 0) or 0),
        )

    @staticmethod
    def _build_runtime_overview_devices(
        slots: List[Slot],
        clouds: List[CloudInstance],
        devices: List[Device],
    ) -> List[Any]:
        if not slots:
            return []

        cloud_by_id = {
            int(item.id): item
            for item in clouds
            if item.id is not None
        }
        device_by_id = {
            int(item.id): item
            for item in devices
            if item.id is not None
        }

        preferred_slots: Dict[Any, Slot] = {}
        for slot in slots:
            key = int(slot.index_num) if getattr(slot, "index_num", None) is not None else (slot.slot_name or slot.id)
            current = preferred_slots.get(key)
            if current is None or OperationsCenterService._slot_runtime_rank(slot) > OperationsCenterService._slot_runtime_rank(current):
                preferred_slots[key] = slot

        rows: List[Any] = []
        for slot in sorted(
            preferred_slots.values(),
            key=lambda item: (
                int(getattr(item, "index_num", 0) or 0),
                str(getattr(item, "slot_name", "") or ""),
                int(getattr(item, "id", 0) or 0),
            ),
        ):
            active_cloud = (
                cloud_by_id.get(int(slot.active_cloud_instance_id))
                if getattr(slot, "active_cloud_instance_id", None)
                else None
            )
            device = (
                device_by_id.get(int(active_cloud.local_device_id))
                if active_cloud and getattr(active_cloud, "local_device_id", None)
                else None
            )
            if device is not None:
                has_proxy = OperationsCenterService._cloud_has_proxy(active_cloud, device)
                is_temporary = OperationsCenterService._is_temporary_cloud_name(getattr(active_cloud, "cloud_name", None))
                has_bound_account = bool(getattr(device, "current_account_id", None))
                if bool(getattr(active_cloud, "is_running", False)) and (not has_proxy or (is_temporary and not has_bound_account)):
                    rows.append(
                        SimpleNamespace(
                            id=f"slot-{slot.id}",
                            device_name=(
                                getattr(active_cloud, "cloud_name", None)
                                or getattr(device, "device_name", None)
                                or getattr(slot, "slot_name", None)
                                or f"坑位{getattr(slot, 'index_num', '--')}"
                            ),
                            status="online" if has_proxy else "error",
                            group_name=(
                                "运行坑位（临时云机未挂代理）"
                                if is_temporary and not has_proxy
                                else (
                                    "运行坑位（未挂代理）"
                                    if not has_proxy
                                    else "运行坑位（临时云机）"
                                )
                            ),
                            proxy_region=getattr(device, "proxy_region", None),
                            last_heartbeat=(
                                getattr(active_cloud, "last_seen_at", None)
                                or getattr(device, "updated_at", None)
                                or getattr(slot, "last_runtime_seen_at", None)
                            ),
                        )
                    )
                    continue
                rows.append(device)
                continue

            rows.append(
                SimpleNamespace(
                    id=f"slot-{slot.id}",
                    device_name=(
                        (getattr(active_cloud, "cloud_name", None) if active_cloud else None)
                        or getattr(slot, "slot_name", None)
                        or f"坑位{getattr(slot, 'index_num', '--')}"
                    ),
                    status=(
                        "online"
                        if bool(getattr(active_cloud, "is_running", False))
                        and OperationsCenterService._cloud_has_proxy(active_cloud, None)
                        else (
                            "error"
                            if bool(getattr(active_cloud, "is_running", False))
                            else "offline"
                        )
                    ),
                    group_name=(
                        "运行坑位（临时云机未挂代理）"
                        if bool(getattr(active_cloud, "is_running", False))
                        and OperationsCenterService._is_temporary_cloud_name(getattr(active_cloud, "cloud_name", None))
                        and not OperationsCenterService._cloud_has_proxy(active_cloud, None)
                        else (
                            "运行坑位（未挂代理）"
                            if bool(getattr(active_cloud, "is_running", False))
                            and not OperationsCenterService._cloud_has_proxy(active_cloud, None)
                            else (
                                "运行坑位（临时云机）"
                                if bool(getattr(active_cloud, "is_running", False))
                                and OperationsCenterService._is_temporary_cloud_name(getattr(active_cloud, "cloud_name", None))
                                else "运行坑位"
                            )
                        )
                    ),
                    proxy_region=None,
                    last_heartbeat=(
                        getattr(active_cloud, "last_seen_at", None)
                        if active_cloud
                        else getattr(slot, "last_runtime_seen_at", None)
                    ),
                )
            )

        return rows

    @staticmethod
    async def build_overview(db: AsyncSession) -> Dict[str, Any]:
        device_result = await db.execute(select(Device).order_by(Device.created_at.desc()))
        account_result = await db.execute(select(Account).order_by(Account.created_at.desc()))
        devices = [
            device for device in device_result.scalars().all()
            if DeviceManager.is_managed_device_record(device)
        ]
        slot_result = await db.execute(select(Slot).order_by(Slot.updated_at.desc(), Slot.created_at.desc()))
        cloud_result = await db.execute(select(CloudInstance).order_by(CloudInstance.updated_at.desc(), CloudInstance.created_at.desc()))
        overview_devices = OperationsCenterService._build_runtime_overview_devices(
            slot_result.scalars().all(),
            cloud_result.scalars().all(),
            devices,
        ) or devices
        accounts = [
            account
            for account in account_result.scalars().all()
            if AccountManager.is_user_visible_account(account)
        ]
        tasks = await OperationsCenterService.collect_tasks(db)
        task_metrics = OperationsCenterService._task_metrics(tasks)

        device_total = len(overview_devices)
        online_devices = sum(
            1 for device in overview_devices if OperationsCenterService._enum_value(device.status) == "online"
        )
        busy_devices = sum(
            1 for device in overview_devices if OperationsCenterService._enum_value(device.status) == "busy"
        )
        abnormal_devices = sum(
            1 for device in overview_devices if OperationsCenterService._enum_value(device.status) in {"offline", "error"}
        )
        active_accounts = sum(
            1 for account in accounts if OperationsCenterService._enum_value(account.status) == "active"
        )
        pending_accounts = sum(
            1 for account in accounts if OperationsCenterService._enum_value(account.status) == "pending"
        )
        high_risk_accounts = sum(
            1 for account in accounts if (account.risk_level or "low").lower() == "high"
        )

        trend_tasks = tasks[:200]

        return {
            "metrics": {
                "total_devices": device_total,
                "online_devices": online_devices,
                "busy_devices": busy_devices,
                "abnormal_devices": abnormal_devices,
                "online_rate": round((online_devices / device_total) * 100) if device_total else 0,
                "total_accounts": len(accounts),
                "active_accounts": active_accounts,
                "pending_accounts": pending_accounts,
                "high_risk_accounts": high_risk_accounts,
                "active_rate": round((active_accounts / len(accounts)) * 100) if accounts else 0,
                "high_risk_rate": round((high_risk_accounts / len(accounts)) * 100) if accounts else 0,
                "task_total": task_metrics["total"],
                "task_running": task_metrics["running"],
                "task_queued": task_metrics["queued"],
                "task_failed": task_metrics["failed"],
                "task_completed": task_metrics["completed"],
                "task_success_total": sum(task.get("success_count", 0) for task in trend_tasks),
            },
            "trends": {
                "online": OperationsCenterService._build_online_trend(device_total, online_devices),
                "tasks": OperationsCenterService._build_task_trend(trend_tasks),
            },
            "region_share": OperationsCenterService._build_region_share(overview_devices),
            "risk_rows": OperationsCenterService._build_risk_rows(accounts),
            "group_summary": OperationsCenterService._build_group_summary(overview_devices),
            "alerts": OperationsCenterService._build_alerts(overview_devices, accounts, tasks),
            "activity_feed": OperationsCenterService._build_activity_feed(devices, accounts, tasks),
            "recent_tasks": tasks[:4],
        }
