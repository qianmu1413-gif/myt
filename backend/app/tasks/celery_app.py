"""
Celery应用配置
"""
from celery import Celery
from app.config import get_settings

settings = get_settings()

# 创建Celery应用
celery_app = Celery(
    "moyunteng",
    broker=settings.CELERY_BROKER_URL,
    backend=settings.CELERY_RESULT_BACKEND,
    include=[
        "app.tasks.device_tasks",
        "app.tasks.xiaohongshu_tasks"
    ]
)

# Celery配置
celery_app.conf.update(
    # 任务结果过期时间（秒）
    result_expires=3600,

    # 任务序列化方式
    task_serializer="json",
    result_serializer="json",
    accept_content=["json"],

    # 时区设置
    timezone="Asia/Shanghai",
    enable_utc=True,

    # 任务路由（优化为多队列支持大规模并发）
    task_routes={
        "app.tasks.device_tasks.*": {"queue": "device_queue"},
        "app.tasks.xiaohongshu_tasks.register_*": {"queue": "register_queue", "priority": 9},  # 注册任务高优先级
        "app.tasks.xiaohongshu_tasks.nurturing_*": {"queue": "nurturing_queue", "priority": 5},  # 养号任务中优先级
        "app.tasks.xiaohongshu_tasks.*": {"queue": "xiaohongshu_queue"},
        "app.tasks.batch_tasks.*": {"queue": "batch_queue", "priority": 7},  # 批量任务
    },

    # 任务优先级
    task_default_priority=5,

    # Worker配置
    worker_prefetch_multiplier=4,
    worker_max_tasks_per_child=1000,

    # 任务失败重试
    task_acks_late=True,
    task_reject_on_worker_lost=True,

    # Beat调度器配置
    beat_schedule={
        # 每5分钟检查一次离线设备
        "check-offline-devices": {
            "task": "app.tasks.device_tasks.check_offline_devices",
            "schedule": 300.0,  # 5分钟
        },
        # 每小时更新设备统计
        "update-device-statistics": {
            "task": "app.tasks.device_tasks.update_device_statistics",
            "schedule": 3600.0,  # 1小时
        },
    },
)

# 任务注解
celery_app.conf.task_annotations = {
    "*": {
        "rate_limit": "100/m",  # 每分钟最多100个任务
        "time_limit": 300,  # 任务超时时间5分钟
        "soft_time_limit": 240,  # 软超时4分钟
    }
}
