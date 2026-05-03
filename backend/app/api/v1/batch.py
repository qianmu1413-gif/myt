"""
批量操作 API 端点。
当前重点完善批量注册链路与注册步骤明细查询。
"""
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.database import AsyncSessionLocal, get_db
from app.models.device import DeviceStatus
from app.services.batch_register_service import BatchRegisterService
from app.services.device_manager import DeviceManager
from app.services.sms_provider import get_xhs_sms_catalog
from app.services.xhs_registration_observability import get_registration_flow_steps

router = APIRouter()
settings = get_settings()
RUN_LOGS_DIR = (Path(__file__).resolve().parents[4] / "run-logs").resolve()
BATCH_REGISTER_ASSET_ROOT = RUN_LOGS_DIR / "batch-register-assets"
BATCH_REGISTER_ASSET_ROOT.mkdir(parents=True, exist_ok=True)
CAPTCHA_AI_SETTINGS_FILE = RUN_LOGS_DIR / "settings" / "register_captcha_ai.json"
DEFAULT_LOCAL_CAPTCHA_AI_URL = "http://127.0.0.1:18081/solve"
DEFAULT_JSHOOK_COMMAND = str((Path(__file__).resolve().parents[4] / "jshook").resolve())
DEFAULT_PROXY_TARGET_REGIONS = ['江苏省', '浙江省', '上海市']


def _safe_filename(name: str) -> str:
    normalized = re.sub(r"[^0-9A-Za-z._-]+", "-", str(name or "").strip()).strip("-._")
    return normalized or "asset"


def _build_asset_public_url(path: Path) -> str:
    relative = path.resolve().relative_to(RUN_LOGS_DIR)
    return f"/message-assets/{relative.as_posix()}"


def _serialize_datetime(value) -> Optional[str]:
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
    if hasattr(value, "isoformat"):
        try:
            return value.isoformat()
        except Exception:
            return str(value)
    return str(value)


def _parse_progress_payload(value):
    if not value:
        return None
    if isinstance(value, (dict, list)):
        return value
    try:
        return json.loads(value)
    except Exception:
        return value


def _parse_json_object(value) -> dict:
    if isinstance(value, dict):
        return value
    if not value:
        return {}
    try:
        parsed = json.loads(value)
    except Exception:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _default_captcha_ai_settings() -> Dict[str, Any]:
    return {
        'captcha_solver': 'jshook',
        'jshook_command': settings.XHS_JSHOOK_COMMAND or DEFAULT_JSHOOK_COMMAND,
        'jshook_url': settings.XHS_JSHOOK_URL or '',
        'captcha_ai_url': settings.XHS_CAPTCHA_AI_URL or DEFAULT_LOCAL_CAPTCHA_AI_URL,
        'captcha_ai_api_key': settings.XHS_CAPTCHA_AI_API_KEY or '',
        'captcha_ai_timeout_seconds': float(getattr(settings, 'XHS_CAPTCHA_AI_TIMEOUT_SECONDS', 30.0) or 30.0),
        'captcha_ai_prefer': True,
        'captcha_upstream_base_url': settings.XHS_CAPTCHA_UPSTREAM_BASE_URL or '',
        'captcha_upstream_api_key': settings.XHS_CAPTCHA_UPSTREAM_API_KEY or '',
        'captcha_upstream_model': settings.XHS_CAPTCHA_AI_OPENAI_MODEL or 'gpt-5.4-mini',
        'captcha_upstream_model_candidates': settings.XHS_CAPTCHA_AI_OPENAI_MODEL_CANDIDATES or '',
        'captcha_upstream_attempts': int(getattr(settings, 'XHS_CAPTCHA_AI_OPENAI_ATTEMPTS', 2) or 2),
    }


def _sanitize_captcha_ai_settings(payload: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    defaults = _default_captcha_ai_settings()
    data = {**defaults, **dict(payload or {})}
    data['captcha_solver'] = 'jshook'
    data['jshook_command'] = str(data.get('jshook_command') or defaults['jshook_command'] or DEFAULT_JSHOOK_COMMAND).strip()
    data['jshook_url'] = str(data.get('jshook_url') or '').strip()
    data['captcha_ai_url'] = str(data.get('captcha_ai_url') or defaults['captcha_ai_url'] or DEFAULT_LOCAL_CAPTCHA_AI_URL).strip()
    data['captcha_ai_api_key'] = str(data.get('captcha_ai_api_key') or '').strip()
    try:
        data['captcha_ai_timeout_seconds'] = float(data.get('captcha_ai_timeout_seconds') or defaults['captcha_ai_timeout_seconds'] or 30.0)
    except Exception:
        data['captcha_ai_timeout_seconds'] = float(defaults['captcha_ai_timeout_seconds'] or 30.0)
    data['captcha_ai_prefer'] = True if data.get('captcha_ai_prefer') is not False else False
    data['captcha_upstream_base_url'] = str(data.get('captcha_upstream_base_url') or defaults['captcha_upstream_base_url'] or '').strip()
    data['captcha_upstream_api_key'] = str(data.get('captcha_upstream_api_key') or '').strip()
    data['captcha_upstream_model'] = str(data.get('captcha_upstream_model') or defaults['captcha_upstream_model'] or 'gpt-5.4-mini').strip()
    data['captcha_upstream_model_candidates'] = str(
        data.get('captcha_upstream_model_candidates')
        or defaults['captcha_upstream_model_candidates']
        or data['captcha_upstream_model']
    ).strip()
    try:
        data['captcha_upstream_attempts'] = max(1, int(data.get('captcha_upstream_attempts') or defaults['captcha_upstream_attempts'] or 2))
    except Exception:
        data['captcha_upstream_attempts'] = int(defaults['captcha_upstream_attempts'] or 2)
    return data


def _load_captcha_ai_settings() -> Dict[str, Any]:
    defaults = _default_captcha_ai_settings()
    if not CAPTCHA_AI_SETTINGS_FILE.exists():
        return defaults
    try:
        payload = json.loads(CAPTCHA_AI_SETTINGS_FILE.read_text(encoding='utf-8'))
    except Exception:
        return defaults
    if not isinstance(payload, dict):
        return defaults
    return _sanitize_captcha_ai_settings(payload)


def _save_captcha_ai_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    normalized = _sanitize_captcha_ai_settings(payload)
    CAPTCHA_AI_SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    CAPTCHA_AI_SETTINGS_FILE.write_text(json.dumps(normalized, ensure_ascii=False, indent=2), encoding='utf-8')
    return normalized


def _extract_device_plan_meta(*, remark: Optional[str] = None, tags=None) -> dict:
    tag_data = _parse_json_object(tags)

    def pick_number(key: str) -> Optional[int]:
        raw_value = tag_data.get(key)
        if raw_value not in (None, ''):
            try:
                return int(raw_value)
            except Exception:
                pass
        match = re.search(rf'{re.escape(key)}=(\d+)', str(remark or ''))
        if match:
            try:
                return int(match.group(1))
            except Exception:
                return None
        return None

    plan_key = str(tag_data.get('plan_key') or '').strip()
    if not plan_key:
        match = re.search(r'plan_key=([^;]+)', str(remark or ''))
        if match:
            plan_key = str(match.group(1) or '').strip()

    return {
        'target_index': pick_number('target_index'),
        'wave_index': pick_number('wave_index'),
        'account_index': pick_number('account_index'),
        'plan_key': plan_key or None,
    }


def _extract_result_snapshot(payload) -> dict:
    data = _parse_progress_payload(payload)
    if not isinstance(data, dict):
        return {}

    result = data
    if isinstance(data.get('result'), dict):
        result = data['result']

    checkpoint_path = str(
        result.get('checkpoint_path')
        or data.get('checkpoint_path')
        or ''
    ).strip()

    checkpoint_snapshot = {}
    if checkpoint_path:
        try:
            checkpoint_data = json.loads(Path(checkpoint_path).read_text(encoding='utf-8'))
        except Exception:
            checkpoint_data = {}
        if isinstance(checkpoint_data, dict):
            stages = checkpoint_data.get('stages') if isinstance(checkpoint_data.get('stages'), dict) else {}

            def stage_entry(name: str) -> dict:
                stage = stages.get(name)
                return stage if isinstance(stage, dict) else {}

            checkpoint_snapshot = {
                'registration': dict(stage_entry('registration').get('data') or {}),
                'post_register_profile': dict(stage_entry('post_register_profile').get('data') or {}),
                'post_register_nurture': dict(stage_entry('post_register_nurture').get('data') or {}),
                'post_register_publish': dict(stage_entry('post_register_publish').get('data') or {}),
                'registration_status': str(stage_entry('registration').get('status') or '').strip() or None,
                'profile_status': str(stage_entry('post_register_profile').get('status') or '').strip() or None,
                'nurture_status': str(stage_entry('post_register_nurture').get('status') or '').strip() or None,
                'publish_status': str(stage_entry('post_register_publish').get('status') or '').strip() or None,
                'final_result': dict(stage_entry('final_result').get('data') or {}),
                'checkpoint_path': checkpoint_path,
            }

    registration = {
        **dict(checkpoint_snapshot.get('registration') or {}),
        **dict(result.get('registration') or {}),
    }
    profile = {
        **dict(checkpoint_snapshot.get('post_register_profile') or {}),
        **dict(result.get('post_register_profile') or {}),
    }
    nurture = {
        **dict(checkpoint_snapshot.get('post_register_nurture') or {}),
        **dict(result.get('post_register_nurture') or {}),
    }
    publish = {
        **dict(checkpoint_snapshot.get('post_register_publish') or {}),
        **dict(result.get('post_register_publish') or {}),
    }

    profile_success = profile.get('success')
    if profile_success is None and checkpoint_snapshot.get('profile_status'):
        profile_success = checkpoint_snapshot.get('profile_status') == 'success'
    nurture_success = nurture.get('success')
    if nurture_success is None and checkpoint_snapshot.get('nurture_status'):
        nurture_success = checkpoint_snapshot.get('nurture_status') == 'success'
    publish_success = publish.get('success')
    if publish_success is None and checkpoint_snapshot.get('publish_status'):
        publish_success = checkpoint_snapshot.get('publish_status') == 'success'
    final_error_text = str(
        data.get('error')
        or result.get('error')
        or (checkpoint_snapshot.get('final_result') or {}).get('error')
        or ''
    ).strip() or None
    profile_error = str(profile.get('error') or '').strip() or None
    nurture_error = str(nurture.get('error') or '').strip() or None
    publish_error = str(publish.get('error') or '').strip() or None
    if not profile_error and final_error_text and '资料更新失败' in final_error_text:
        profile_error = final_error_text
        if profile_success is None:
            profile_success = False
    if not nurture_error and final_error_text and '养号失败' in final_error_text:
        nurture_error = final_error_text
        if nurture_success is None:
            nurture_success = False
    if not publish_error and final_error_text and '发笔记失败' in final_error_text:
        publish_error = final_error_text
        if publish_success is None:
            publish_success = False

    return {
        'registration_phone': str(
            registration.get('registration_phone')
            or registration.get('sms_phone')
            or ''
        ).strip() or None,
        'nickname': str(
            profile.get('nickname')
            or registration.get('nickname')
            or ''
        ).strip() or None,
        'xhs_user_id': str(registration.get('xhs_user_id') or '').strip() or None,
        'published_link': str(
            result.get('published_link')
            or publish.get('note_link')
            or ''
        ).strip() or None,
        'checkpoint_path': checkpoint_path or checkpoint_snapshot.get('checkpoint_path'),
        'log_file': str(
            result.get('log_file')
            or (checkpoint_snapshot.get('final_result') or {}).get('log_file')
            or ''
        ).strip() or None,
        'profile_success': profile_success,
        'nurture_success': nurture_success,
        'publish_success': publish_success,
        'profile_error': profile_error,
        'nurture_error': nurture_error,
        'publish_error': publish_error,
        'attempts': data.get('attempts') or result.get('attempt_index') or result.get('attempts'),
        'max_attempts': data.get('max_attempts') or result.get('max_attempts'),
        'error_category': data.get('error_category') or result.get('error_category'),
        'failure_stage': data.get('failure_stage') or result.get('failure_stage'),
    }


def _extract_error_category(payload) -> Optional[str]:
    data = _parse_progress_payload(payload)
    if not isinstance(data, dict):
        return None

    candidates = [
        data.get('error_category'),
        (data.get('classification') or {}).get('category') if isinstance(data.get('classification'), dict) else None,
    ]
    result = data.get('result')
    if isinstance(result, dict):
        candidates.extend([
            result.get('error_category'),
            (result.get('classification') or {}).get('category') if isinstance(result.get('classification'), dict) else None,
        ])

    for candidate in candidates:
        text = str(candidate or '').strip()
        if text:
            return text
    return None


async def _load_batch_task_config(db: AsyncSession, batch_id: str) -> dict:
    result = await db.execute(
        text(
            """
            SELECT config
            FROM batch_tasks
            WHERE batch_id = :batch_id
            """
        ),
        {'batch_id': batch_id},
    )
    row = result.fetchone()
    if not row:
        return {}
    return _parse_json_object(row[0])


def _plan_matches_device(plan: dict, device_meta: dict) -> bool:
    if not isinstance(plan, dict):
        return False

    plan_key = str(plan.get('plan_key') or '').strip()
    if plan_key and plan_key == str(device_meta.get('plan_key') or '').strip():
        return True

    plan_device_id = plan.get('device_id')
    device_id = device_meta.get('device_id')
    if plan_device_id is not None and device_id is not None:
        try:
            if int(plan_device_id) == int(device_id):
                return True
        except Exception:
            pass

    plan_device_name = str(plan.get('device_name') or '').strip()
    if plan_device_name and plan_device_name == str(device_meta.get('device_name') or '').strip():
        return True

    for key in ('account_index', 'wave_index', 'target_index'):
        plan_value = plan.get(key)
        device_value = device_meta.get(key)
        if plan_value is None or device_value is None:
            continue
        try:
            if int(plan_value) != int(device_value):
                return False
        except Exception:
            return False
    shared_keys = [key for key in ('account_index', 'wave_index', 'target_index') if plan.get(key) is not None and device_meta.get(key) is not None]
    if shared_keys:
        return True
    return False


def _extract_error_text(payload, fallback: Optional[str] = None) -> Optional[str]:
    seen = set()

    def walk(value, depth: int = 0) -> Optional[str]:
        if value is None or depth > 5:
            return None
        marker = id(value)
        if marker in seen:
            return None
        seen.add(marker)

        if isinstance(value, str):
            text = value.strip()
            return text or None
        if isinstance(value, dict):
            registration = value.get('registration')
            if isinstance(registration, dict) and registration.get('success') is False:
                nested_error = walk({
                    'error': registration.get('error'),
                    'detail': registration.get('detail'),
                    'reason': registration.get('reason'),
                    'message': registration.get('message'),
                }, depth + 1)
                if nested_error:
                    return nested_error
                returncode = registration.get('returncode')
                if returncode not in (None, ''):
                    try:
                        normalized_returncode = int(returncode)
                    except Exception:
                        normalized_returncode = returncode
                    if normalized_returncode == -2:
                        return '注册脚本被中断（returncode -2，通常表示服务重启、任务取消或子进程被终止）'
                    return f'注册脚本异常退出（returncode {normalized_returncode})'
            for key in ('error', 'detail', 'reason', 'message'):
                nested = value.get(key)
                if isinstance(nested, str) and nested.strip():
                    return nested.strip()
            for key in (
                'registration',
                'post_register_profile',
                'post_register_nurture',
                'post_register_publish',
                'result',
                'payload',
            ):
                nested = walk(value.get(key), depth + 1)
                if nested:
                    return nested
            return None
        if isinstance(value, list):
            for item in value:
                nested = walk(item, depth + 1)
                if nested:
                    return nested
        return None

    return walk(payload) or (str(fallback).strip() if str(fallback or '').strip() else None)


def _build_failure_snapshot(log_row) -> Optional[dict]:
    if not log_row:
        return None

    def _row_value(index: int, default=None):
        try:
            return log_row[index]
        except Exception:
            return default

    has_device_id_prefix = len(log_row) >= 9
    stage_index = 1 if has_device_id_prefix else 0
    status_index = stage_index + 1
    progress_index = stage_index + 2
    message_index = stage_index + 3
    payload_index = stage_index + 4
    created_at_index = stage_index + 5
    updated_at_index = stage_index + 6
    id_index = stage_index + 7

    payload = _parse_progress_payload(_row_value(payload_index))
    message = str(_row_value(message_index) or '').strip()
    return {
        'stage': _row_value(stage_index),
        'status': _row_value(status_index),
        'progress': _row_value(progress_index),
        'message': message,
        'error': _extract_error_text(payload, message),
        'error_category': _extract_error_category(payload),
        'payload': payload,
        'created_at': _serialize_datetime(_row_value(created_at_index)),
        'updated_at': _serialize_datetime(_row_value(updated_at_index)),
        'id': _row_value(id_index),
    }


def _store_binary_asset(*, kind: str, filename: str, content: bytes) -> dict:
    suffix = Path(filename).suffix or ".bin"
    safe_stem = _safe_filename(Path(filename).stem)
    bucket = BATCH_REGISTER_ASSET_ROOT / kind / datetime.now().strftime("%Y%m%d")
    bucket.mkdir(parents=True, exist_ok=True)
    stored_path = bucket / f"{uuid4().hex[:10]}-{safe_stem}{suffix}"
    stored_path.write_bytes(content)
    return {
        "kind": kind,
        "filename": stored_path.name,
        "original_name": filename,
        "absolute_path": str(stored_path),
        "public_url": _build_asset_public_url(stored_path),
        "size_bytes": len(content),
    }


async def _run_batch_register_task(batch_id: str, device_ids: List[int], config: dict):
    """后台执行批量注册，使用独立数据库会话。"""
    async with AsyncSessionLocal() as session:
        batch_service = BatchRegisterService(session)
        devices = []
        for device_id in device_ids:
            device = await DeviceManager.get_device(session, device_id)
            if device:
                devices.append(device)

        if not devices:
            logger.warning(f"批量注册后台执行跳过，未找到设备: batch_id={batch_id}")
            await batch_service._update_batch_status(batch_id, 'failed', success_count=0, failed_count=0)
            return

        await batch_service.execute_batch_register(batch_id, devices, config)


class BatchProfilePlan(BaseModel):
    enabled: bool = Field(default=False, description='是否启用注册后资料更新')
    nickname: Optional[str] = Field(default=None, description='昵称')
    avatar_path: Optional[str] = Field(default=None, description='头像路径')
    gender: Optional[str] = Field(default=None, description='自动生成昵称/头像时使用的性别')
    age_range: Optional[str] = Field(default=None, description='自动生成人设时的年龄段')
    keyword_text: Optional[str] = Field(default=None, description='自动生成人设关键词')
    remote_album_dir: Optional[str] = Field(default=None, description='头像上传到设备相册目录')
    skip_avatar: bool = Field(default=False, description='只改昵称，不改头像')
    skip_nickname: bool = Field(default=False, description='只改头像，不改昵称')
    fail_pipeline_on_error: bool = Field(default=True, description='资料更新失败是否让任务失败')


class BatchPublishPlan(BaseModel):
    enabled: bool = Field(default=False, description='是否启用注册后自动发布')
    title: Optional[str] = Field(default=None, description='标题')
    body: Optional[str] = Field(default=None, description='正文')
    topics: List[str] = Field(default_factory=list, description='话题列表')
    images: List[str] = Field(default_factory=list, description='配图路径列表')
    cover_image: Optional[str] = Field(default=None, description='封面路径')
    timeout_seconds: Optional[int] = Field(default=None, description='自动发布时间上限')
    remote_album_dir: Optional[str] = Field(default=None, description='图片上传到设备相册目录')
    album_name: Optional[str] = Field(default=None, description='相册名')
    fail_pipeline_on_error: bool = Field(default=True, description='发布失败是否让任务失败')


class BatchNurtureSearchTask(BaseModel):
    keyword: Optional[str] = Field(default=None, description='搜索关键词')
    target_user: Optional[str] = Field(default=None, description='单个目标用户（兼容字段）')
    target_users: List[str] = Field(default_factory=list, description='目标用户列表')
    note_title_keywords: List[str] = Field(default_factory=list, description='笔记标题关键词列表')


class BatchNurturePlan(BaseModel):
    enabled: bool = Field(default=False, description='是否启用注册后自动养号')
    keyword: Optional[str] = Field(default=None, description='搜索关键词')
    target_user: Optional[str] = Field(default=None, description='单个目标用户（兼容字段）')
    target_users: List[str] = Field(default_factory=list, description='目标用户列表')
    search_tasks: List[BatchNurtureSearchTask] = Field(default_factory=list, description='多组搜索词/目标用户/标题关键词')
    random_search_keywords: List[str] = Field(default_factory=list, description='随机搜索词池')
    note_title_keywords: List[str] = Field(default_factory=list, description='笔记标题关键词列表（兼容单组配置）')
    execution_strategy: str = Field(default='single', description='执行方式：single=单段养号，mixed_first_session=注册后首轮混合方案')
    targeted_task_limit: Optional[int] = Field(default=None, description='首轮混合方案里最多执行多少组指定笔记任务')
    duration_minutes: Optional[float] = Field(default=None, description='养号总时长（分钟）')
    mixed_targeted_ratio_percent: Optional[int] = Field(default=None, description='混合模式下指定阶段占比，留空按系统自动')
    mixed_home_feed_ratio_percent: Optional[int] = Field(default=62, description='随机时间里主页信息流占比')
    random_search_switch_probability_percent: Optional[int] = Field(default=75, description='随机搜索阶段切换关键词的概率')
    target_notes_per_user: Optional[int] = Field(default=None, description='每轮每个目标用户处理笔记数')
    search_max_scrolls: Optional[int] = Field(default=None, description='搜索结果最大滚动次数')
    min_dwell_seconds: Optional[float] = Field(default=None, description='单笔记最短停留时长')
    max_dwell_seconds: Optional[float] = Field(default=None, description='单笔记最长停留时长')
    min_note_swipes: Optional[int] = Field(default=None, description='单笔记最少滑动次数')
    max_note_swipes: Optional[int] = Field(default=None, description='单笔记最多滑动次数')
    max_iterations: Optional[int] = Field(default=None, description='最多循环轮次')
    iteration_gap_seconds: Optional[float] = Field(default=None, description='轮次间隔秒数')
    max_consecutive_failures: Optional[int] = Field(default=None, description='连续失败上限')
    like: bool = Field(default=True, description='是否点赞')
    collect: bool = Field(default=True, description='是否收藏')
    browse_only: bool = Field(default=False, description='只浏览不互动，适合随机养号')
    browse_entry_mode: str = Field(default='search', description='随机养号入口：search=搜索流，home_feed=主页信息流')
    comment_pool: List[str] = Field(default_factory=list, description='评论文案池')
    max_comments: Optional[int] = Field(default=None, description='最多发送评论数')
    fail_pipeline_on_error: bool = Field(default=False, description='养号失败是否让任务失败')


class BatchRegisterDefaults(BaseModel):
    post_register_profile: Optional[BatchProfilePlan] = Field(default=None, description='默认资料配置')
    post_register_nurture: Optional[BatchNurturePlan] = Field(default=None, description='默认养号配置')
    post_register_publish: Optional[BatchPublishPlan] = Field(default=None, description='默认发布配置')


class BatchRegisterAccountPlan(BaseModel):
    plan_key: Optional[str] = Field(default=None, description='前端账号计划 key')
    account_index: Optional[int] = Field(default=None, description='批量账号序号')
    wave_index: Optional[int] = Field(default=None, description='第几波')
    target_index: Optional[int] = Field(default=None, description='fresh cloud 目标坑位')
    device_id: Optional[int] = Field(default=None, description='绑定设备 ID')
    device_name: Optional[str] = Field(default=None, description='绑定设备名称')
    category_mode: Optional[str] = Field(default=None, description='分类方式：slot/custom')
    category_label: Optional[str] = Field(default=None, description='当前账号计划的主分类标签')
    custom_categories: List[str] = Field(default_factory=list, description='自定义分类列表')
    category_tags: List[str] = Field(default_factory=list, description='最终要落到账号上的分类标签')
    profile: Optional[BatchProfilePlan] = Field(default=None, description='该账号资料配置')
    nurture: Optional[BatchNurturePlan] = Field(default=None, description='该账号养号配置')
    publish: Optional[BatchPublishPlan] = Field(default=None, description='该账号发布配置')


class BatchFreshCloudPlan(BaseModel):
    target_indexes: List[int] = Field(default_factory=list, description='要导入的目标坑位列表')
    fresh_cloud_mode: str = Field(default='create', description='新云机模式：create/import/copy')
    template_cloud_name: Optional[str] = Field(default=None, description='母体云机名')
    template_backup_file: Optional[str] = Field(default=None, description='完整备份文件路径')
    fresh_create_image: Optional[str] = Field(default=None, description='新建云机镜像名')
    fresh_create_dns: Optional[str] = Field(default=None, description='新建云机 DNS')
    local_model: Optional[str] = Field(default=None, description='导入后切换机型')
    cloud_name_prefix: Optional[str] = Field(default=None, description='导入云机名前缀')
    fresh_cloud_prepare_concurrency: Optional[int] = Field(default=None, description='导入+起机并发')
    fresh_cloud_import_concurrency: Optional[int] = Field(default=None, description='纯导入并发')
    fresh_cloud_import_attempts: Optional[int] = Field(default=None, description='导入重试次数')
    fresh_cloud_import_retry_delay_seconds: Optional[float] = Field(default=None, description='导入失败重试间隔')
    cleanup_stale_unregistered_clouds_before_import: bool = Field(default=True, description='导入前清理未注册旧云机')
    delete_failed_fresh_cloud: bool = Field(default=True, description='流程失败时删除新导入云机')
    switch_model_after_prepare: bool = Field(default=True, description='导入后是否切换机型')
    reset_app_on_fresh_cloud_initial: bool = Field(default=True, description='新云机首次就绪后是否清理 app 数据')


class BatchPersonaPreviewRequest(BaseModel):
    count: int = Field(default=1, ge=1, le=50, description='要预览的人设数量')
    gender: Optional[str] = Field(default='female', description='人设性别')
    age_range: Optional[str] = Field(default='25-28', description='年龄段')
    keyword_text: Optional[str] = Field(default='家居,园林,苏州,豪宅', description='人设关键词')
    exclude_avatar_keys: List[str] = Field(default_factory=list, description='本次需要排除的头像key')
    exclude_nicknames: List[str] = Field(default_factory=list, description='本次需要排除的昵称')


class BatchRegisterRequest(BaseModel):
    """批量注册请求。"""
    workflow_mode: str = Field(default='fresh_cloud', description='任务来源：fresh_cloud/existing_devices')
    device_ids: List[int] = Field(default_factory=list, description='已有设备模式下的设备ID列表')
    sms_country: str = Field(default='portugal', description='接码国家，如 australia/england/portugal')
    sms_operator: Optional[str] = Field(default=None, description='接码运营商，如 virtual51/any')
    country_code: Optional[str] = Field(default=None, description='旧参数兼容：国家区号')
    sms_platform: str = Field(default='grizzly_sms', description='接码平台：grizzly_sms/fivesim')
    captcha_solver: str = Field(default='jshook', description='验证码方案：jshook/openai/manual')
    registration_script: str = Field(default='optimized', description='已固定使用项目内的 xiaohongshu_register_optimized.py，传入值仅兼容保留')
    jshook_command: Optional[str] = Field(default=None, description='jshook 命令')
    jshook_url: Optional[str] = Field(default=None, description='jshook 接口地址')
    captcha_ai_url: Optional[str] = Field(default=None, description='验证码 AI 识别服务 URL')
    captcha_ai_api_key: Optional[str] = Field(default=None, description='验证码 AI 识别服务 API Key')
    captcha_ai_timeout_seconds: Optional[float] = Field(default=None, description='验证码 AI 识别服务超时秒数')
    captcha_ai_prefer: bool = Field(default=True, description='是否优先走 AI 识别，失败再回退本地模板')
    captcha_upstream_base_url: Optional[str] = Field(default=None, description='上游 AI 兼容接口 URL')
    captcha_upstream_api_key: Optional[str] = Field(default=None, description='上游 AI 兼容接口 Key')
    captcha_upstream_model: Optional[str] = Field(default=None, description='上游 AI 模型')
    captcha_upstream_model_candidates: Optional[str] = Field(default=None, description='上游 AI 备用模型列表，逗号分隔')
    captcha_upstream_attempts: Optional[int] = Field(default=None, description='单模型尝试次数')
    non_interactive: bool = Field(default=True, description='后台任务默认非交互')
    concurrent: int = Field(default=2, description='并发数', ge=1, le=20)
    retry_times: int = Field(default=1, description='重试次数', ge=0, le=5)
    device_attempt_timeout_seconds: int = Field(default=2100, description='单设备总超时秒数', ge=600, le=7200)
    device_no_feedback_timeout_seconds: int = Field(default=420, description='无反馈超时秒数', ge=180, le=3600)
    device_watchdog_poll_seconds: int = Field(default=10, description='watchdog 轮询秒数', ge=5, le=60)
    resume_enabled: bool = Field(default=True, description='是否启用断点续跑')
    assign_proxy_before_register: bool = Field(default=True, description='注册前是否自动设置代理')
    proxy_provider: str = Field(default='benfuip', description='代理提供方')
    proxy_target_region: List[str] = Field(default_factory=lambda: list(DEFAULT_PROXY_TARGET_REGIONS), description='代理目标省份/地域')
    proxy_target_city: List[str] = Field(default_factory=list, description='代理目标城市，可多选')
    proxy_exclude_historical_used_ips: bool = Field(default=True, description='注册时排除历史已用 IP')
    canghaiip_bandwidth_priority: List[int] = Field(default_factory=lambda: [300, 200, 100], description='沧海代理带宽优先级')
    benfuip_api_base_url: Optional[str] = Field(default=None, description='奔富代理 API base URL')
    benfuip_userid: Optional[str] = Field(default=None, description='奔富代理 userid')
    benfuip_apikey: Optional[str] = Field(default=None, description='奔富代理 apikey')
    benfuip_proxy_type: str = Field(default='socks5', description='奔富代理类型')
    benfuip_ipids: List[str] = Field(default_factory=list, description='奔富线路 ipid 列表')
    benfuip_live_exchange: bool = Field(default=False, description='是否先对奔富线路换线')
    benfuip_change_cityid: Optional[int] = Field(default=None, description='奔富换线目标 cityid')
    proxy_selection_attempts: int = Field(default=2, description='代理选择尝试次数', ge=1, le=5)
    proxy_speedtest_retry_limit: int = Field(default=1, description='代理测速失败后的重试次数', ge=0, le=3)
    fresh_cloud: Optional[BatchFreshCloudPlan] = Field(default=None, description='导入新云机配置')
    defaults: Optional[BatchRegisterDefaults] = Field(default=None, description='本批次默认资料/发布配置')
    accounts: List[BatchRegisterAccountPlan] = Field(default_factory=list, description='按设备配置的账号计划')


class BatchSetAvatarRequest(BaseModel):
    account_ids: List[int] = Field(..., description='账号ID列表', min_length=1)
    avatar_strategy: str = Field(..., description='头像策略: random/assign/upload')
    avatar_ids: Optional[List[int]] = Field(None, description='头像ID列表（assign策略时使用）')
    concurrent: int = Field(default=20, description='并发数', ge=1, le=50)


class BatchSetNicknameRequest(BaseModel):
    account_ids: List[int] = Field(..., description='账号ID列表', min_length=1)
    nickname_strategy: str = Field(..., description='昵称策略: random/import')
    nicknames: Optional[List[str]] = Field(None, description='昵称列表（import策略时使用）')
    concurrent: int = Field(default=20, description='并发数', ge=1, le=50)


class CaptchaAISettingsRequest(BaseModel):
    captcha_ai_url: Optional[str] = Field(default=None, description='本地 AI 服务 URL')
    captcha_ai_api_key: Optional[str] = Field(default=None, description='本地 AI 服务 Key')
    captcha_ai_timeout_seconds: Optional[float] = Field(default=None, description='本地 AI 服务超时')
    captcha_ai_prefer: bool = Field(default=True, description='是否优先走 AI')
    captcha_upstream_base_url: Optional[str] = Field(default=None, description='上游 AI 兼容接口 URL')
    captcha_upstream_api_key: Optional[str] = Field(default=None, description='上游 AI 兼容接口 Key')
    captcha_upstream_model: Optional[str] = Field(default=None, description='上游 AI 模型')
    captcha_upstream_model_candidates: Optional[str] = Field(default=None, description='上游 AI 备用模型列表')
    captcha_upstream_attempts: Optional[int] = Field(default=None, description='单模型尝试次数')


async def _create_retry_batch_task(
    *,
    db: AsyncSession,
    background_tasks: BackgroundTasks,
    source_batch_id: str,
    original_config: dict,
    selected_devices: List[dict],
):
    if not selected_devices:
        raise HTTPException(status_code=400, detail='没有可用于补跑的账号')

    workflow_mode = str(original_config.get('workflow_mode') or 'fresh_cloud').strip().lower()
    retry_config = json.loads(json.dumps(original_config, ensure_ascii=False))
    raw_accounts = [dict(item) for item in (retry_config.get('accounts') or []) if isinstance(item, dict)]

    if workflow_mode == 'fresh_cloud':
        matched_accounts = []
        for plan in raw_accounts:
            if any(_plan_matches_device(plan, device_meta) for device_meta in selected_devices):
                matched_accounts.append(plan)
        if not matched_accounts:
            raise HTTPException(status_code=400, detail='未能从原批次配置里匹配到目标账号计划')
        retry_config['accounts'] = matched_accounts
        fresh_cloud = dict(retry_config.get('fresh_cloud') or {})
        target_indexes = []
        for plan in matched_accounts:
            try:
                target_index = int(plan.get('target_index'))
            except Exception:
                target_index = None
            if target_index and target_index not in target_indexes:
                target_indexes.append(target_index)
        if target_indexes:
            fresh_cloud['target_indexes'] = target_indexes
        retry_config['fresh_cloud'] = fresh_cloud
        task_info = await BatchRegisterService(db).create_batch_register_task(
            device_ids=[],
            config=retry_config,
        )
    else:
        selected_device_ids: List[int] = []
        filtered_accounts = []
        for item in selected_devices:
            try:
                selected_device_ids.append(int(item['device_id']))
            except Exception:
                continue
        for plan in raw_accounts:
            if any(_plan_matches_device(plan, device_meta) for device_meta in selected_devices):
                filtered_accounts.append(plan)
        if filtered_accounts:
            retry_config['accounts'] = filtered_accounts
        task_info = await BatchRegisterService(db).create_batch_register_task(
            device_ids=selected_device_ids,
            config=retry_config,
        )

    background_tasks.add_task(
        _run_batch_register_task,
        task_info['batch_id'],
        [int(item['id']) for item in task_info.get('devices', []) if item.get('id') is not None],
        retry_config,
    )
    return task_info


@router.post('/register')
async def batch_register(
    request: BatchRegisterRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """创建批量注册任务。"""
    try:
        batch_service = BatchRegisterService(db)
        workflow_mode = str(request.workflow_mode or 'fresh_cloud').strip().lower()

        valid_devices = []
        if workflow_mode == 'existing_devices':
            for device_id in request.device_ids:
                device = await DeviceManager.get_device(db, device_id)
                if not device:
                    logger.warning(f"设备不存在: device_id={device_id}")
                    continue
                if device.status != DeviceStatus.ONLINE:
                    logger.warning(f"设备不在线: device_id={device_id}")
                    continue
                valid_devices.append(device)

            if not valid_devices:
                raise HTTPException(status_code=400, detail='已有设备模式下没有可用的在线设备')

        requested_captcha_solver = str(request.captcha_solver or 'jshook').strip().lower()
        # 网站注册恢复原来稳定的 jshook 主链路；旧页面/旧 payload 传 openai 时也不再让 AI 优先接管。
        captcha_solver = 'manual' if requested_captcha_solver == 'manual' else 'jshook'
        saved_captcha_settings = _load_captcha_ai_settings()

        config = {
            'workflow_mode': workflow_mode,
            'sms_country': request.sms_country,
            'sms_operator': request.sms_operator,
            'country_code': request.country_code,
            'sms_platform': request.sms_platform,
            'sms_provider': request.sms_platform,
            'captcha_solver': captcha_solver,
            'registration_script': 'optimized',
            'jshook_command': request.jshook_command or saved_captcha_settings.get('jshook_command') or DEFAULT_JSHOOK_COMMAND,
            'jshook_url': request.jshook_url or saved_captcha_settings.get('jshook_url'),
            'captcha_ai_url': request.captcha_ai_url or saved_captcha_settings.get('captcha_ai_url'),
            'captcha_ai_api_key': request.captcha_ai_api_key or saved_captcha_settings.get('captcha_ai_api_key'),
            'captcha_ai_timeout_seconds': request.captcha_ai_timeout_seconds or saved_captcha_settings.get('captcha_ai_timeout_seconds'),
            'captcha_ai_prefer': True if request.captcha_ai_prefer is not False else False,
            'captcha_upstream_base_url': request.captcha_upstream_base_url or saved_captcha_settings.get('captcha_upstream_base_url'),
            'captcha_upstream_api_key': request.captcha_upstream_api_key or saved_captcha_settings.get('captcha_upstream_api_key'),
            'captcha_upstream_model': request.captcha_upstream_model or saved_captcha_settings.get('captcha_upstream_model'),
            'captcha_upstream_model_candidates': request.captcha_upstream_model_candidates or saved_captcha_settings.get('captcha_upstream_model_candidates'),
            'captcha_upstream_attempts': request.captcha_upstream_attempts or saved_captcha_settings.get('captcha_upstream_attempts'),
            'non_interactive': request.non_interactive,
            'concurrent': request.concurrent,
            'retry_times': request.retry_times,
            'device_attempt_timeout_seconds': request.device_attempt_timeout_seconds,
            'device_no_feedback_timeout_seconds': request.device_no_feedback_timeout_seconds,
            'device_watchdog_poll_seconds': request.device_watchdog_poll_seconds,
            'resume_enabled': request.resume_enabled,
            'assign_proxy_before_register': request.assign_proxy_before_register,
            'proxy_provider': request.proxy_provider,
            'proxy_target_region': request.proxy_target_region,
            'proxy_target_city': request.proxy_target_city,
            'proxy_exclude_historical_used_ips': request.proxy_exclude_historical_used_ips,
            'canghaiip_bandwidth_priority': request.canghaiip_bandwidth_priority,
            'benfuip_api_base_url': request.benfuip_api_base_url,
            'benfuip_userid': request.benfuip_userid,
            'benfuip_apikey': request.benfuip_apikey,
            'benfuip_proxy_type': request.benfuip_proxy_type,
            'benfuip_ipids': request.benfuip_ipids,
            'benfuip_live_exchange': request.benfuip_live_exchange,
            'benfuip_change_cityid': request.benfuip_change_cityid,
            'proxy_selection_attempts': request.proxy_selection_attempts,
            'proxy_speedtest_retry_limit': request.proxy_speedtest_retry_limit,
        }
        if config.get('captcha_ai_prefer') and not config.get('captcha_ai_url'):
            config['captcha_ai_url'] = DEFAULT_LOCAL_CAPTCHA_AI_URL
        if getattr(request, 'fresh_cloud', None):
            fresh_cloud_payload = request.fresh_cloud.model_dump(exclude_none=True)
            if fresh_cloud_payload:
                config['fresh_cloud'] = fresh_cloud_payload
        if getattr(request, 'defaults', None):
            defaults_payload = request.defaults.model_dump(exclude_none=True)
            if defaults_payload:
                config['defaults'] = defaults_payload
        if getattr(request, 'accounts', None):
            account_payloads = [
                item.model_dump(exclude_none=True)
                for item in request.accounts
                if item.model_dump(exclude_none=True)
            ]
            if account_payloads:
                config['accounts'] = account_payloads

        task_info = await batch_service.create_batch_register_task(
            device_ids=[device.id for device in valid_devices],
            config=config,
        )

        background_tasks.add_task(
            _run_batch_register_task,
            task_info['batch_id'],
            [int(item['id']) for item in task_info.get('devices', []) if item.get('id') is not None],
            config,
        )

        return {
            'success': True,
            'message': '批量注册任务已创建',
            'data': task_info,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"创建批量注册任务失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get('/register/flow')
async def get_register_flow_definition():
    return {
        'success': True,
        'data': get_registration_flow_steps(),
    }


@router.get('/register/bootstrap')
async def get_register_bootstrap():
    sms_catalog = await asyncio.to_thread(get_xhs_sms_catalog, 'grizzly_sms')
    captcha_settings = _load_captcha_ai_settings()
    default_proxy_provider = (
        'benfuip'
        if str(settings.BENFUIP_USERID or '').strip() and str(settings.BENFUIP_API_KEY or '').strip()
        else 'canghaiip'
    )
    return {
        'success': True,
            'data': {
                'workflow_mode': 'fresh_cloud',
                'fresh_cloud': {
                'fresh_cloud_mode': settings.MYT_XHS_FRESH_CLOUD_MODE or 'create',
                'template_cloud_name': settings.MYT_XHS_TEMPLATE_CLOUD_NAME or '',
                'template_backup_file': settings.MYT_XHS_TEMPLATE_BACKUP_FILE or '',
                'fresh_create_image': settings.MYT_XHS_CREATE_IMAGE_NAME or '',
                'fresh_create_dns': settings.MYT_XHS_CREATE_DNS or '',
                'local_model': settings.MYT_XHS_TARGET_MODEL or '',
                'target_slot_options': list(range(1, 8)),
                'preferred_target_index': 7,
                'default_target_indexes': [7],
                'fresh_cloud_prepare_concurrency': 2,
                'fresh_cloud_import_concurrency': 2,
            },
                'captcha': {
                'captcha_solver': 'jshook',
                'jshook_command': captcha_settings.get('jshook_command') or DEFAULT_JSHOOK_COMMAND,
                'jshook_url': captcha_settings.get('jshook_url') or '',
                'captcha_ai_url': captcha_settings.get('captcha_ai_url') or DEFAULT_LOCAL_CAPTCHA_AI_URL,
                'captcha_ai_api_key': captcha_settings.get('captcha_ai_api_key') or '',
                'captcha_ai_timeout_seconds': captcha_settings.get('captcha_ai_timeout_seconds') or 30.0,
                'captcha_ai_prefer': True if captcha_settings.get('captcha_ai_prefer') is not False else False,
                    'captcha_upstream_base_url': captcha_settings.get('captcha_upstream_base_url') or '',
                    'captcha_upstream_api_key': captcha_settings.get('captcha_upstream_api_key') or '',
                    'captcha_upstream_model': captcha_settings.get('captcha_upstream_model') or 'gpt-5.4-mini',
                    'captcha_upstream_model_candidates': captcha_settings.get('captcha_upstream_model_candidates') or '',
                    'captcha_upstream_attempts': captcha_settings.get('captcha_upstream_attempts') or 2,
                },
                'proxy': {
                    'assign_proxy_before_register': True,
                    'proxy_provider': default_proxy_provider,
                    'proxy_target_region': list(DEFAULT_PROXY_TARGET_REGIONS),
                    'proxy_target_city': [],
                    'proxy_exclude_historical_used_ips': True,
                    'canghaiip_bandwidth_priority': [300, 200, 100],
                    'benfuip_api_base_url': settings.BENFUIP_API_BASE_URL or 'https://api.benfuip.com',
                    'benfuip_userid': settings.BENFUIP_USERID or '',
                    'benfuip_apikey': '',
                    'benfuip_proxy_type': settings.BENFUIP_PROXY_TYPE or 'socks5',
                    'benfuip_ipids': [],
                    'benfuip_live_exchange': False,
                    'benfuip_change_cityid': None,
                    'proxy_selection_attempts': 2,
                    'proxy_speedtest_retry_limit': 1,
                },
                'recovery': {
                    'concurrent': 2,
                    'retry_times': 1,
                    'device_attempt_timeout_seconds': 2100,
                    'device_no_feedback_timeout_seconds': 420,
                    'device_watchdog_poll_seconds': 10,
                },
                'sms_catalog': sms_catalog,
            },
        }


@router.post('/register/captcha-ai/settings')
async def save_register_captcha_ai_settings(request: CaptchaAISettingsRequest):
    try:
        payload = request.model_dump(exclude_none=True)
        saved = await asyncio.to_thread(_save_captcha_ai_settings, payload)
        return {
            'success': True,
            'message': 'AI 识别配置已保存',
            'data': saved,
        }
    except Exception as exc:
        logger.exception(f"保存验证码 AI 配置失败: {exc}")
        raise HTTPException(status_code=500, detail=f'保存验证码 AI 配置失败: {exc}')


@router.post('/register/captcha-ai/test')
async def test_register_captcha_ai_settings(request: CaptchaAISettingsRequest):
    try:
        payload = _sanitize_captcha_ai_settings({
            **_load_captcha_ai_settings(),
            **request.model_dump(exclude_none=True),
        })
        from xhs_captcha_ai_service import OpenAICompatibleCaptchaSolver

        upstream_result = await asyncio.to_thread(
            OpenAICompatibleCaptchaSolver(
                {
                    'upstream_base_url': payload.get('captcha_upstream_base_url'),
                    'upstream_api_key': payload.get('captcha_upstream_api_key'),
                    'upstream_model': payload.get('captcha_upstream_model'),
                    'upstream_model_candidates': payload.get('captcha_upstream_model_candidates'),
                    'upstream_attempts': payload.get('captcha_upstream_attempts'),
                    'captcha_ai_timeout_seconds': payload.get('captcha_ai_timeout_seconds'),
                }
            ).test_connection
        )

        local_health = None
        captcha_ai_url = str(payload.get('captcha_ai_url') or '').strip()
        if captcha_ai_url:
            from urllib.parse import urlparse
            import requests

            parsed = urlparse(captcha_ai_url)
            health_url = f"{parsed.scheme or 'http'}://{parsed.hostname or '127.0.0.1'}:{parsed.port or 18081}/health"
            try:
                response = await asyncio.to_thread(requests.get, health_url, timeout=5)
                if response.ok:
                    local_health = response.json()
            except Exception:
                local_health = None

        return {
            'success': bool(upstream_result.get('success')),
            'message': 'AI 配置可用' if upstream_result.get('success') else 'AI 配置不可用',
            'data': {
                'upstream': upstream_result,
                'local_service_health': local_health,
            },
        }
    except Exception as exc:
        logger.exception(f"测试验证码 AI 配置失败: {exc}")
        raise HTTPException(status_code=500, detail=f'测试验证码 AI 配置失败: {exc}')


@router.get('/register/sms-catalog')
async def get_register_sms_catalog(
    provider: str = 'grizzly_sms',
    refresh: bool = False,
):
    try:
        catalog = await asyncio.to_thread(get_xhs_sms_catalog, provider, force_refresh=refresh)
        return {
            'success': True,
            'data': catalog,
        }
    except Exception as exc:
        logger.exception(f"获取接码国家目录失败: {exc}")
        raise HTTPException(status_code=500, detail=f'获取接码国家目录失败: {exc}')


@router.post('/register/persona-preview')
async def preview_register_personas(request: BatchPersonaPreviewRequest):
    try:
        from app.services.xhs_persona_service import XHSPersonaService

        count = int(request.count or 1)
        gender = str(request.gender or 'female').strip()
        age_range = str(request.age_range or '25-28').strip()
        keyword_text = str(request.keyword_text or '家居,园林,苏州,豪宅').strip()

        personas = await asyncio.to_thread(
            XHSPersonaService.generate_batch,
            count=count,
            gender=gender,
            age_range=age_range,
            keyword_text=keyword_text,
            exclude_avatar_keys=request.exclude_avatar_keys,
            exclude_nicknames=request.exclude_nicknames,
            remember_history=False,
        )

        items = []
        for persona in personas:
            avatar = persona['avatar']
            stored_asset = _store_binary_asset(
                kind='persona-preview',
                filename=avatar.filename,
                content=avatar.image_bytes,
            )
            items.append({
                'nickname': persona['nickname'],
                'avatar_path': stored_asset['absolute_path'],
                'avatar_url': stored_asset['public_url'],
                'gender': gender,
                'age_range': age_range,
                'keyword_text': keyword_text,
                'avatar_asset': stored_asset,
                'avatar_meta': dict(persona.get('avatar_meta') or {}),
            })

        return {
            'success': True,
            'data': {
                'count': len(items),
                'items': items,
            },
        }
    except Exception as exc:
        logger.exception(f"批量注册人设预览生成失败: {exc}")
        raise HTTPException(status_code=500, detail=f'生成人设预览失败: {exc}')


@router.post('/register/assets/upload')
async def upload_register_asset(
    kind: str = Form(default='note-image'),
    file: UploadFile = File(...),
):
    try:
        content = await file.read()
        if not content:
            raise HTTPException(status_code=400, detail='上传文件不能为空')
        if not str(file.content_type or '').startswith('image/'):
            raise HTTPException(status_code=400, detail='当前仅支持上传图片文件')

        asset = _store_binary_asset(
            kind=_safe_filename(kind or 'note-image'),
            filename=file.filename or 'asset.jpg',
            content=content,
        )
        return {
            'success': True,
            'data': asset,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"批量注册素材上传失败: {exc}")
        raise HTTPException(status_code=500, detail=f'上传素材失败: {exc}')


@router.get('/register/{batch_id}')
async def get_batch_register_status(
    batch_id: str,
    db: AsyncSession = Depends(get_db),
):
    try:
        batch_service = BatchRegisterService(db)
        status = await batch_service.get_batch_task_status(batch_id)
        if not status:
            raise HTTPException(status_code=404, detail='批量任务不存在')
        return {
            'success': True,
            'data': status,
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"获取批量注册状态失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get('/register/{batch_id}/details')
async def get_batch_register_details(
    batch_id: str,
    db: AsyncSession = Depends(get_db),
):
    """获取每个设备的当前进度与步骤汇总。"""
    try:
        result = await db.execute(
            text(
                """
                SELECT tp.device_id, d.device_name, tp.status, tp.progress,
                       tp.message, tp.started_at, tp.completed_at, tp.updated_at,
                       d.remark, d.tags
                FROM task_progress tp
                JOIN devices d ON tp.device_id = d.id
                WHERE tp.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                ORDER BY tp.updated_at DESC, tp.created_at DESC
                """
            ),
            {'batch_id': batch_id},
        )
        rows = result.fetchall()
        if not rows:
            return {'success': True, 'data': []}

        log_rows = await db.execute(
            text(
                """
                SELECT device_id, stage, status, progress, message, payload, created_at, updated_at, id
                FROM task_progress_logs
                WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                ORDER BY updated_at DESC, created_at DESC, id DESC
                """
            ),
            {'batch_id': batch_id},
        )

        latest_by_device = {}
        latest_failed_by_device = {}
        step_counts = {}
        for row in log_rows.fetchall():
            device_id = row[0]
            step_counts[device_id] = step_counts.get(device_id, 0) + 1
            if device_id not in latest_by_device:
                latest_by_device[device_id] = row
            if str(row[2] or '').lower() == 'failed' and device_id not in latest_failed_by_device:
                latest_failed_by_device[device_id] = row

        details = []
        for row in rows:
            latest = latest_by_device.get(row[0])
            failed = latest_failed_by_device.get(row[0])
            failure_snapshot = _build_failure_snapshot(failed)
            device_plan_meta = _extract_device_plan_meta(remark=row[8], tags=row[9])
            result_snapshot = _extract_result_snapshot(latest[5] if latest else None)
            stage_failure_snapshot = None
            if result_snapshot.get('profile_success') is False:
                stage_failure_snapshot = {
                    'stage': 'post_register_profile',
                    'message': result_snapshot.get('profile_error'),
                    'error': result_snapshot.get('profile_error'),
                    'updated_at': _serialize_datetime(row[7]),
                }
            elif result_snapshot.get('nurture_success') is False:
                stage_failure_snapshot = {
                    'stage': 'post_register_nurture',
                    'message': result_snapshot.get('nurture_error'),
                    'error': result_snapshot.get('nurture_error'),
                    'updated_at': _serialize_datetime(row[7]),
                }
            elif result_snapshot.get('publish_success') is False:
                stage_failure_snapshot = {
                    'stage': 'post_register_publish',
                    'message': result_snapshot.get('publish_error'),
                    'error': result_snapshot.get('publish_error'),
                    'updated_at': _serialize_datetime(row[7]),
                }
            if failure_snapshot is None:
                failure_snapshot = stage_failure_snapshot
            elif stage_failure_snapshot and str(failure_snapshot.get('stage') or '').strip().lower() == 'completed':
                failure_snapshot.update(stage_failure_snapshot)
            if failure_snapshot is None and str(row[2] or '').lower() == 'failed':
                failure_snapshot = {
                    'stage': latest[1] if latest else None,
                    'message': str(row[4] or '').strip(),
                    'error': str(row[4] or '').strip(),
                    'error_category': result_snapshot.get('error_category'),
                    'updated_at': _serialize_datetime(row[7]),
                }
            details.append(
                {
                    'device_id': row[0],
                    'device_name': row[1],
                    'status': row[2],
                    'progress': row[3],
                    'message': row[4],
                    'started_at': _serialize_datetime(row[5]),
                    'completed_at': _serialize_datetime(row[6]),
                    'updated_at': _serialize_datetime(row[7]),
                    'current_stage': latest[1] if latest else None,
                    'current_stage_status': latest[2] if latest else None,
                    'current_stage_progress': latest[3] if latest else row[3],
                    'target_index': device_plan_meta.get('target_index'),
                    'wave_index': device_plan_meta.get('wave_index'),
                    'account_index': device_plan_meta.get('account_index'),
                    'plan_key': device_plan_meta.get('plan_key'),
                    'step_count': step_counts.get(row[0], 0),
                    'failure_stage': failure_snapshot.get('stage') if failure_snapshot else None,
                    'failure_reason': failure_snapshot.get('error') if failure_snapshot else None,
                    'failure_message': failure_snapshot.get('message') if failure_snapshot else None,
                    'failure_updated_at': failure_snapshot.get('updated_at') if failure_snapshot else None,
                    'registration_phone': result_snapshot.get('registration_phone'),
                    'nickname': result_snapshot.get('nickname'),
                    'xhs_user_id': result_snapshot.get('xhs_user_id'),
                    'published_link': result_snapshot.get('published_link'),
                    'checkpoint_path': result_snapshot.get('checkpoint_path'),
                    'log_file': result_snapshot.get('log_file'),
                    'profile_success': result_snapshot.get('profile_success'),
                    'nurture_success': result_snapshot.get('nurture_success'),
                    'publish_success': result_snapshot.get('publish_success'),
                    'attempts': result_snapshot.get('attempts'),
                    'max_attempts': result_snapshot.get('max_attempts'),
                    'error_category': result_snapshot.get('error_category'),
                }
            )

        return {
            'success': True,
            'data': details,
        }
    except Exception as exc:
        logger.exception(f"获取批量注册详情失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.get('/register/{batch_id}/details/{device_id}/steps')
async def get_batch_register_device_steps(
    batch_id: str,
    device_id: int,
    db: AsyncSession = Depends(get_db),
):
    """返回单台设备的完整注册步骤时间线。"""
    try:
        result = await db.execute(
            text(
                """
                SELECT stage, status, progress, message, payload, created_at, updated_at, id
                FROM task_progress_logs
                WHERE task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND device_id = :device_id
                ORDER BY created_at ASC, id ASC
                """
            ),
            {'batch_id': batch_id, 'device_id': device_id},
        )

        rows = result.fetchall()
        items = []
        latest_failed_row = None
        for row in rows:
            payload = _parse_progress_payload(row[4])
            if str(row[1] or '').lower() == 'failed':
                latest_failed_row = row
            items.append(
                {
                    'stage': row[0],
                    'status': row[1],
                    'progress': row[2],
                    'message': row[3],
                    'error': _extract_error_text(payload, row[3]),
                    'payload': payload,
                    'created_at': _serialize_datetime(row[5]),
                    'updated_at': _serialize_datetime(row[6]),
                    'id': row[7],
                }
            )

        summary = _build_failure_snapshot(latest_failed_row)

        return {
            'success': True,
            'data': {
                'device_id': device_id,
                'steps': items,
                'summary': summary,
                'flow_steps': get_registration_flow_steps(),
            },
        }
    except Exception as exc:
        logger.exception(f"获取设备注册步骤失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post('/register/{batch_id}/retry-failed')
async def retry_failed_batch_register(
    batch_id: str,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """基于原批次配置，仅补跑失败账号。"""
    try:
        original_config = await _load_batch_task_config(db, batch_id)
        if not original_config:
            raise HTTPException(status_code=404, detail='原批次配置不存在')

        failed_result = await db.execute(
            text(
                """
                SELECT tp.device_id, d.device_name, d.remark, d.tags
                FROM task_progress tp
                JOIN devices d ON tp.device_id = d.id
                WHERE tp.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND tp.status = 'failed'
                ORDER BY tp.updated_at DESC, tp.created_at DESC
                """
            ),
            {'batch_id': batch_id},
        )
        failed_rows = failed_result.fetchall()
        if not failed_rows:
            raise HTTPException(status_code=400, detail='当前批次没有失败账号，无需补跑')

        failed_devices = []
        for row in failed_rows:
            device_meta = _extract_device_plan_meta(remark=row[2], tags=row[3])
            device_meta.update({
                'device_id': row[0],
                'device_name': row[1],
            })
            failed_devices.append(device_meta)
        task_info = await _create_retry_batch_task(
            db=db,
            background_tasks=background_tasks,
            source_batch_id=batch_id,
            original_config=original_config,
            selected_devices=failed_devices,
        )

        return {
            'success': True,
            'message': '失败账号补跑批次已创建',
            'data': {
                **task_info,
                'source_batch_id': batch_id,
                'retry_failed_count': len(failed_rows),
            },
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"创建失败补跑批次失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post('/register/{batch_id}/retry-device/{device_id}')
async def retry_single_batch_register_device(
    batch_id: str,
    device_id: int,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    """基于原批次配置，仅补跑单个账号。"""
    try:
        original_config = await _load_batch_task_config(db, batch_id)
        if not original_config:
            raise HTTPException(status_code=404, detail='原批次配置不存在')

        device_result = await db.execute(
            text(
                """
                SELECT tp.device_id, d.device_name, d.remark, d.tags
                FROM task_progress tp
                JOIN devices d ON tp.device_id = d.id
                WHERE tp.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND tp.device_id = :device_id
                LIMIT 1
                """
            ),
            {'batch_id': batch_id, 'device_id': device_id},
        )
        row = device_result.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail='未找到该账号对应的批次记录')

        device_meta = _extract_device_plan_meta(remark=row[2], tags=row[3])
        device_meta.update({
            'device_id': row[0],
            'device_name': row[1],
        })

        task_info = await _create_retry_batch_task(
            db=db,
            background_tasks=background_tasks,
            source_batch_id=batch_id,
            original_config=original_config,
            selected_devices=[device_meta],
        )

        return {
            'success': True,
            'message': '单账号补跑批次已创建',
            'data': {
                **task_info,
                'source_batch_id': batch_id,
                'retry_device_id': device_id,
            },
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception(f"创建单账号补跑批次失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post('/set-avatar')
async def batch_set_avatar(
    request: BatchSetAvatarRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    return {
        'success': True,
        'message': '批量设置头像功能开发中',
        'data': {
            'batch_id': 'avatar_placeholder',
            'total_count': len(request.account_ids),
        },
    }


@router.post('/set-nickname')
async def batch_set_nickname(
    request: BatchSetNicknameRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    return {
        'success': True,
        'message': '批量设置昵称功能开发中',
        'data': {
            'batch_id': 'nickname_placeholder',
            'total_count': len(request.account_ids),
        },
    }


@router.get('/tasks')
async def list_batch_tasks(
    task_type: Optional[str] = None,
    status: Optional[str] = None,
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    try:
        query = 'SELECT * FROM batch_tasks WHERE 1=1'
        params = {}
        if task_type:
            query += ' AND task_type = :task_type'
            params['task_type'] = task_type
        if status:
            query += ' AND status = :status'
            params['status'] = status

        count_result = await db.execute(text(query.replace('SELECT *', 'SELECT COUNT(*)')), params)
        total = count_result.scalar() or 0

        query += ' ORDER BY created_at DESC LIMIT :limit OFFSET :offset'
        params['limit'] = limit
        params['offset'] = offset
        result = await db.execute(text(query), params)
        rows = result.fetchall()

        tasks = [
            {
                'batch_id': row[1],
                'task_type': row[2],
                'total_count': row[3],
                'success_count': row[4],
                'failed_count': row[5],
                'running_count': row[6],
                'progress_percentage': float(row[7]) if row[7] else 0,
                'status': row[8],
                'summary': row[10],
                'created_at': _serialize_datetime(row[12]),
            }
            for row in rows
        ]

        return {
            'success': True,
            'data': tasks,
            'pagination': {
                'limit': limit,
                'offset': offset,
                'total': total,
            },
        }
    except Exception as exc:
        logger.exception(f"获取批量任务列表失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.delete('/tasks/{batch_id}')
async def cancel_batch_task(
    batch_id: str,
    db: AsyncSession = Depends(get_db),
):
    try:
        stop_requested = BatchRegisterService.request_cancel(batch_id)
        await db.execute(
            text(
                """
                UPDATE batch_tasks
                SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP
                WHERE batch_id = :batch_id AND status IN ('pending', 'running')
                """
            ),
            {'batch_id': batch_id},
        )
        await db.commit()
        return {
            'success': True,
            'message': '批量任务已暂停/停止',
            'data': {
                'batch_id': batch_id,
                'stop_requested': stop_requested,
            },
        }
    except Exception as exc:
        logger.exception(f"取消批量任务失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@router.post('/register/{batch_id}/pause')
async def pause_batch_register_task(
    batch_id: str,
    db: AsyncSession = Depends(get_db),
):
    return await cancel_batch_task(batch_id=batch_id, db=db)
