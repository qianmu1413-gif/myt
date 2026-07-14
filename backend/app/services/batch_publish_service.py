from __future__ import annotations

import asyncio
import json
import re
import uuid
from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, List, Optional

from loguru import logger
from sqlalchemy import text, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.websocket import push_task_progress_update
from app.database import AsyncSessionLocal
from app.models.account import Account
from app.services.account_overview_service import AccountOverviewService
from app.services.batch_nurture_service import BatchNurtureService
from app.services.cache_service import cache_service
from app.services.xhs_publish_defaults import (
    DEFAULT_PUBLISH_ALBUM_NAME,
    DEFAULT_PUBLISH_REMOTE_ALBUM_DIR,
)
from app.services.xhs_note_publish_runner import (
    XHSNotePublishOptions,
    XHSNotePublishRuntime,
    normalize_topics,
    run_note_publish,
)


def _trim_dispatch_text(value: Any) -> str:
    return str(value or '').strip()


PUBLISH_FLOW_STEPS: list[dict[str, Any]] = [
    {'id': 'prepare_target', 'label': '准备账号环境', 'progress': 10, 'description': '确认账号当前绑定的坑位、云机和运行端口可用，并拉起目标云机。'},
    {'id': 'resolve_material', 'label': '整理素材与文案', 'progress': 26, 'description': '合并默认模板与账号覆盖项，生成标题、正文、话题和图片顺序。'},
    {'id': 'launch_publish', 'label': '启动发布脚本', 'progress': 46, 'description': '打开小红书发布页并把封面、正文和话题同步到云机。'},
    {'id': 'publish_note', 'label': '发布并取回链接', 'progress': 82, 'description': '执行发布、回到我的页面确认结果，并复制本次笔记链接。'},
    {'id': 'finalize', 'label': '完成收尾', 'progress': 100, 'description': '保存发布链接、最近日志和失败原因，并回传到任务中心。'},
]


class BatchPublishService(BatchNurtureService):
    _ACTIVE_BATCH_TASKS: Dict[str, List[asyncio.Task]] = {}
    _CANCEL_REQUESTED_BATCHES: set[str] = set()
    _STALE_BATCH_TASK_SECONDS = 300

    @staticmethod
    def get_flow_steps() -> list[dict[str, Any]]:
        return deepcopy(PUBLISH_FLOW_STEPS)

    @staticmethod
    def _batch_dispatch_client_note_id(batch_id: str, account_id: int) -> str:
        return f'batch-publish-{_trim_dispatch_text(batch_id)}-{int(account_id)}'[:191]

    async def _upsert_publish_dispatch_record(
        self,
        batch_id: str,
        target: Dict[str, Any],
        plan: Dict[str, Any],
        *,
        status: str,
        note_link: str = '',
        error_message: str = '',
        publish_payload: Optional[dict[str, Any]] = None,
    ) -> None:
        config_payload: dict[str, Any] = {}
        try:
            config_payload = self._parse_payload((await self.db.execute(
                text("SELECT config FROM batch_tasks WHERE batch_id = :batch_id LIMIT 1"),
                {'batch_id': _trim_dispatch_text(batch_id)},
            )).scalar() or None)
        except Exception:
            config_payload = {}
        if not bool(config_payload.get('track_dispatch_records', False)):
            return
        if not bool((plan or {}).get('enabled', True)):
            return
        account_id = int(target.get('account_id') or 0)
        if not account_id:
            return
        creator_dispatch = config_payload.get('creator_dispatch') if isinstance(config_payload.get('creator_dispatch'), dict) else {}
        client_note_id = _trim_dispatch_text(creator_dispatch.get('client_note_id')) or self._batch_dispatch_client_note_id(batch_id, account_id)
        source_project_id = _trim_dispatch_text(creator_dispatch.get('source_project_id')) or None
        source_project_name = _trim_dispatch_text(creator_dispatch.get('source_project_name')) or None
        title = _trim_dispatch_text(plan.get('title')) or _trim_dispatch_text(target.get('account_name')) or f'发布笔记 {account_id}'
        payload = {
            'channel': 'batch_publish',
            'title': title,
            'note_body': _trim_dispatch_text(plan.get('body')),
            'topics': list(plan.get('topics') or []),
            'cover_image': plan.get('cover_image'),
            'image_paths': list(plan.get('image_paths') or []),
            'batch_id': _trim_dispatch_text(batch_id),
            'publish': publish_payload or {},
        }
        await self.db.execute(
            text(
                """
                INSERT INTO note_publish_dispatches (
                    client_note_id, source_project_id, source_project_name, account_id, account_name,
                    title, batch_id, status, attempt_count, note_link, error_message, payload, published_at, updated_at
                ) VALUES (
                    :client_note_id, :source_project_id, :source_project_name, :account_id, :account_name,
                    :title, :batch_id, :status, 1, :note_link, :error_message, :payload,
                    CASE WHEN :status = 'published' THEN CURRENT_TIMESTAMP ELSE NULL END,
                    CURRENT_TIMESTAMP
                )
                ON CONFLICT(client_note_id) DO UPDATE SET
                    source_project_id = COALESCE(excluded.source_project_id, note_publish_dispatches.source_project_id),
                    source_project_name = COALESCE(excluded.source_project_name, note_publish_dispatches.source_project_name),
                    account_id = excluded.account_id,
                    account_name = COALESCE(excluded.account_name, note_publish_dispatches.account_name),
                    title = COALESCE(excluded.title, note_publish_dispatches.title),
                    batch_id = excluded.batch_id,
                    status = excluded.status,
                    attempt_count = CASE
                        WHEN excluded.status = 'queued' THEN COALESCE(note_publish_dispatches.attempt_count, 0) + 1
                        ELSE note_publish_dispatches.attempt_count
                    END,
                    note_link = COALESCE(NULLIF(excluded.note_link, ''), note_publish_dispatches.note_link),
                    error_message = excluded.error_message,
                    payload = excluded.payload,
                    published_at = CASE
                        WHEN excluded.status = 'published' AND note_publish_dispatches.published_at IS NULL THEN CURRENT_TIMESTAMP
                        ELSE note_publish_dispatches.published_at
                    END,
                    updated_at = CURRENT_TIMESTAMP
                """
            ),
            {
                'client_note_id': client_note_id,
                'source_project_id': source_project_id,
                'source_project_name': source_project_name,
                'account_id': account_id,
                'account_name': _trim_dispatch_text(target.get('account_name')) or None,
                'title': title,
                'batch_id': _trim_dispatch_text(batch_id),
                'status': _trim_dispatch_text(status).lower() or 'queued',
                'note_link': _trim_dispatch_text(note_link) or None,
                'error_message': _trim_dispatch_text(error_message) or None,
                'payload': json.dumps(payload, ensure_ascii=False),
            },
        )

    @staticmethod
    def _split_text_list(value: Any) -> List[str]:
        if value is None:
            return []
        if isinstance(value, (list, tuple, set)):
            raw_items = [str(item or '').strip() for item in value]
        else:
            text_value = str(value or '')
            raw_items = [segment.strip() for segment in re.split(r'[\n,，]+', text_value)]
        items: List[str] = []
        for item in raw_items:
            if item and item not in items:
                items.append(item)
        return items

    @staticmethod
    def _clean_text(value: Any) -> str:
        return str(value or '').strip()

    @classmethod
    def _extract_inline_topics(cls, text: str) -> List[str]:
        topics: List[str] = []
        for match in re.finditer(r'(?:^|\s)#([^#\n]+?)(?=(?:\s#)|$)', str(text or '')):
            topic = cls._clean_text(match.group(1)).lstrip('#').strip()
            if topic and topic not in topics:
                topics.append(topic)
        return topics

    @classmethod
    def _parse_combined_text(cls, value: Any) -> Dict[str, Any]:
        text_value = str(value or '').replace('\r\n', '\n').strip()
        if not text_value:
            return {'title': '', 'body': '', 'topics': []}

        title = ''
        body_lines: List[str] = []
        topic_bucket: List[str] = []
        explicit_title = ''
        explicit_body_lines: List[str] = []

        for raw_line in text_value.split('\n'):
            line = str(raw_line or '').rstrip()
            stripped = line.strip()
            if not stripped:
                if body_lines:
                    body_lines.append('')
                continue
            if re.match(r'^(?:标题|title)\s*[:：]', stripped, flags=re.IGNORECASE):
                explicit_title = re.sub(r'^(?:标题|title)\s*[:：]\s*', '', stripped, flags=re.IGNORECASE).strip()
                continue
            if re.match(r'^(?:正文|内容|body|content)\s*[:：]', stripped, flags=re.IGNORECASE):
                explicit_body_lines.append(re.sub(r'^(?:正文|内容|body|content)\s*[:：]\s*', '', stripped, flags=re.IGNORECASE).rstrip())
                continue
            if re.match(r'^(?:话题|topics?)\s*[:：]', stripped, flags=re.IGNORECASE):
                for topic in normalize_topics([stripped]):
                    if topic not in topic_bucket:
                        topic_bucket.append(topic)
                continue
            if not title:
                title = stripped
                continue
            for topic in cls._extract_inline_topics(stripped):
                if topic not in topic_bucket:
                    topic_bucket.append(topic)
            cleaned = re.sub(r'(?:^|\s)#([^#\n]+?)(?=(?:\s#)|$)', '', stripped).strip()
            if cleaned:
                body_lines.append(cleaned)

        if explicit_title:
            title = explicit_title
        if explicit_body_lines:
            body_lines = [line for line in explicit_body_lines if line is not None]

        while title and body_lines and str(body_lines[0] or '').strip() == title:
            body_lines.pop(0)

        body = '\n'.join([line for line in body_lines]).strip()
        return {
            'title': title,
            'body': body,
            'topics': topic_bucket,
        }

    @classmethod
    def _strip_repeated_title_from_body(cls, body: Any, title: Any) -> str:
        text_value = str(body or '').replace('\r\n', '\n').strip()
        title_value = cls._clean_text(title)
        if not text_value or not title_value:
            return text_value
        lines = text_value.split('\n')
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and lines[0].strip() == title_value:
            lines.pop(0)
            while lines and not lines[0].strip():
                lines.pop(0)
        return '\n'.join(lines).strip()

    @classmethod
    def _collect_image_paths(cls, plan: Dict[str, Any]) -> tuple[Optional[str], List[str]]:
        cover_asset = plan.get('cover_asset') or {}
        cover_image = cls._clean_text(
            cover_asset.get('absolute_path')
            if isinstance(cover_asset, dict)
            else cover_asset
        ) or cls._clean_text(plan.get('cover_image'))

        image_paths: List[str] = []
        image_assets = plan.get('image_assets') or []
        for asset in image_assets:
            if isinstance(asset, dict):
                path = cls._clean_text(asset.get('absolute_path'))
            else:
                path = cls._clean_text(asset)
            if path and path not in image_paths:
                image_paths.append(path)
        for path in cls._split_text_list(plan.get('images_text') or plan.get('images') or plan.get('image_paths')):
            if path and path not in image_paths:
                image_paths.append(path)
        return cover_image or None, image_paths

    @classmethod
    def _resolve_effective_publish_plan(cls, config: Dict[str, Any], account_id: int) -> Dict[str, Any]:
        effective: Dict[str, Any] = {}
        defaults = config.get('defaults') or {}
        default_publish = defaults.get('publish') if isinstance(defaults, dict) else {}
        if isinstance(default_publish, dict):
            effective.update(deepcopy(default_publish))

        publish_keys = {
            'enabled', 'mode', 'title', 'body', 'combined_text', 'topics', 'topics_text', 'image_paths', 'images', 'images_text',
            'cover_image', 'cover_asset', 'image_assets', 'remote_album_dir', 'album_name', 'timeout_seconds', 'fail_pipeline_on_error'
        }
        for key in publish_keys:
            if key in config and config.get(key) not in (None, ''):
                effective[key] = deepcopy(config.get(key))

        for item in config.get('overrides') or []:
            if not isinstance(item, dict):
                continue
            try:
                override_account_id = int(item.get('account_id'))
            except Exception:
                continue
            if override_account_id != int(account_id):
                continue
            publish_override = item.get('publish') if isinstance(item.get('publish'), dict) else item
            for key, value in (publish_override or {}).items():
                if key == 'account_id':
                    continue
                effective[key] = deepcopy(value)
            break

        parsed = cls._parse_combined_text(effective.get('combined_text'))
        title = cls._clean_text(effective.get('title')) or parsed['title']
        body = cls._strip_repeated_title_from_body(cls._clean_text(effective.get('body')) or parsed['body'], title)
        topics = normalize_topics(
            list(effective.get('topics') or [])
            + cls._split_text_list(effective.get('topics_text'))
            + parsed['topics']
        )
        cover_image, image_paths = cls._collect_image_paths(effective)
        return {
            **effective,
            'enabled': bool(effective.get('enabled', True)),
            'mode': cls._clean_text(effective.get('mode')) or 'publish',
            'title': title,
            'body': body,
            'topics': topics,
            'cover_image': cover_image,
            'image_paths': image_paths,
            'timeout_seconds': cls._coerce_int(effective.get('timeout_seconds'), 420, minimum=30),
            'remote_album_dir': cls._clean_text(effective.get('remote_album_dir')) or DEFAULT_PUBLISH_REMOTE_ALBUM_DIR,
            'album_name': cls._clean_text(effective.get('album_name')) or DEFAULT_PUBLISH_ALBUM_NAME,
            'fail_pipeline_on_error': bool(effective.get('fail_pipeline_on_error', True)),
        }

    @classmethod
    def _plan_has_content(cls, plan: Dict[str, Any]) -> bool:
        return bool(
            cls._clean_text(plan.get('title'))
            or cls._clean_text(plan.get('body'))
            or list(plan.get('topics') or [])
            or cls._clean_text(plan.get('cover_image'))
            or list(plan.get('image_paths') or [])
        )

    @classmethod
    def _publish_plan_image_paths(cls, plan: Dict[str, Any]) -> List[str]:
        paths: List[str] = []
        cover_image = cls._clean_text(plan.get('cover_image'))
        if cover_image:
            paths.append(cover_image)
        for path in list(plan.get('image_paths') or []):
            text_value = cls._clean_text(path)
            if text_value and text_value not in paths:
                paths.append(text_value)
        return paths

    @classmethod
    def _validate_publish_plan_ready(cls, plan: Dict[str, Any]) -> str:
        if str(plan.get('mode') or 'publish').strip().lower() != 'publish':
            return ''
        image_paths = cls._publish_plan_image_paths(plan)
        if not image_paths:
            return '发布模式必须至少提供一张图片'
        missing_paths: List[str] = []
        for image_path in image_paths:
            try:
                candidate = Path(image_path).expanduser()
            except Exception:
                missing_paths.append(image_path)
                continue
            if not candidate.is_file():
                missing_paths.append(image_path)
        if missing_paths:
            preview = ', '.join(missing_paths[:3])
            if len(missing_paths) > 3:
                preview = f'{preview} 等 {len(missing_paths)} 个'
            return f'发布图片不存在或不可读取：{preview}'
        return ''

    async def _load_publish_targets(self, account_ids: List[int]) -> List[Dict[str, Any]]:
        overview = await AccountOverviewService.get_overview(self.db, limit=max(len(account_ids) * 5, 2000))
        account_map = {
            int(item['id']): item
            for item in (overview.get('accounts') or [])
            if item.get('id') is not None
        }
        risk_rows = (
            await self.db.execute(select(Account.id, Account.risk_level, Account.tags, Account.remark).where(Account.id.in_([int(item) for item in account_ids if item is not None])))
        ).all()
        account_meta = {int(row[0]): {'risk_level': row[1], 'tags': row[2], 'remark': row[3]} for row in risk_rows}
        targets: List[Dict[str, Any]] = []
        for raw_account_id in account_ids:
            try:
                account_id = int(raw_account_id)
            except Exception:
                continue
            account = account_map.get(account_id)
            if not account:
                continue
            runtime_preview = list(account.get('runtime_history_preview') or [])
            primary_runtime = runtime_preview[0] if runtime_preview else {}
            slot_index = account.get('current_slot_index') or primary_runtime.get('slot_index')
            cloud_name = self._clean_text(account.get('current_cloud_name') or primary_runtime.get('cloud_name'))
            if slot_index in (None, '') or not cloud_name:
                continue
            meta = account_meta.get(account_id) or {}
            raw_host_ip = self._clean_text(account.get('current_host_ip') or primary_runtime.get('host_ip') or self.settings.MYT_HOST_IP)
            api_port = account.get('current_device_port') or primary_runtime.get('device_port')
            targets.append(
                {
                    'account_id': account_id,
                    'account_name': self._display_account_name(account),
                    'nickname': self._clean_text(account.get('nickname')),
                    'xhs_user_id': self._clean_text(account.get('xhs_user_id')),
                    'phone': self._clean_text(account.get('phone')),
                    'device_id': account.get('current_device_id') or primary_runtime.get('device_id'),
                    'device_name': self._clean_text(account.get('current_device_name') or account.get('bound_device_name') or primary_runtime.get('device_name')),
                    'slot_index': int(slot_index),
                    'cloud_name': cloud_name,
                    'current_ip': self._clean_text(account.get('current_ip')),
                    'proxy_region': self._clean_text(account.get('proxy_region')),
                    'runtime_ip': self._clean_text(account.get('current_runtime_ip') or primary_runtime.get('runtime_ip')),
                    'host_ip': self._resolve_target_host_ip(
                        {
                            'host_ip': raw_host_ip,
                            'api_port': api_port,
                        },
                        preferred_port=api_port,
                    ),
                    'source_host_ip': raw_host_ip,
                    'api_port': api_port,
                    'runtime_history_preview': runtime_preview,
                    'risk_level': meta.get('risk_level') or 'low',
                    'tags': meta.get('tags') or [],
                    'remark': meta.get('remark') or '',
                }
            )
        return targets

    @staticmethod
    def _build_batch_summary(config: Dict[str, Any], jobs: List[Dict[str, Any]]) -> str:
        slot_values = sorted({int(job.get('slot_index') or 0) for job in jobs if job.get('slot_index') is not None})
        first_account = jobs[0] if jobs else {}
        sample_plan = BatchPublishService._resolve_effective_publish_plan(config, int(first_account.get('account_id') or 0)) if first_account else {}
        title = str(sample_plan.get('title') or '').strip()
        topic_count = len(sample_plan.get('topics') or [])
        image_count = len(sample_plan.get('image_paths') or []) + (1 if sample_plan.get('cover_image') else 0)
        return (
            f"发笔记 {len(jobs)} 个账号 · 槽位 {','.join(str(item) for item in slot_values) or '-'} · "
            f"标题 {title[:18] or '--'} · {image_count} 图 / {topic_count} 话题"
        )

    async def create_batch_task(self, account_ids: List[int], config: Dict[str, Any], *, created_by: str = 'account_ops') -> Dict[str, Any]:
        batch_id = f"publish_{uuid.uuid4().hex[:12]}"
        account_ids = self._coerce_account_ids(account_ids)
        selected_targets = await self._load_publish_targets(account_ids)
        if not selected_targets:
            raise RuntimeError('未找到可用于发文的账号：请先确保账号已绑定云机、坑位和当前运行上下文')

        ready_targets: List[Dict[str, Any]] = []
        skipped_accounts: List[Dict[str, Any]] = []
        normalized_config = deepcopy(config)
        normalized_config['account_ids'] = [item['account_id'] for item in selected_targets]

        for target in selected_targets:
            effective_plan = self._resolve_effective_publish_plan(normalized_config, int(target['account_id']))
            if not bool(effective_plan.get('enabled', True)):
                skipped_accounts.append({'account_id': target['account_id'], 'account_name': target['account_name'], 'reason': '发文开关未开启'})
                continue
            if not self._plan_has_content(effective_plan):
                skipped_accounts.append({'account_id': target['account_id'], 'account_name': target['account_name'], 'reason': '未填写标题/正文/话题/图片'})
                continue
            validation_error = self._validate_publish_plan_ready(effective_plan)
            if validation_error:
                skipped_accounts.append({'account_id': target['account_id'], 'account_name': target['account_name'], 'reason': validation_error})
                continue
            ready_targets.append(target)

        if not ready_targets:
            raise RuntimeError('当前选中的账号都没有可发布的内容，请先填写默认模板或账号覆盖项')

        summary = self._build_batch_summary(normalized_config, ready_targets)
        await self.db.execute(
            text(
                """
                INSERT INTO batch_tasks (
                    batch_id, task_type, total_count, status, config, summary, created_by, created_at
                ) VALUES (
                    :batch_id, 'publish', :total_count, 'pending', :config, :summary, :created_by, CURRENT_TIMESTAMP
                )
                """
            ),
            {
                'batch_id': batch_id,
                'total_count': len(ready_targets),
                'config': json.dumps(normalized_config, ensure_ascii=False),
                'summary': summary,
                'created_by': created_by,
            },
        )
        for target in ready_targets:
            plan = self._resolve_effective_publish_plan(normalized_config, int(target['account_id']))
            note_label = plan.get('title') or target['account_name']
            await self._upsert_publish_dispatch_record(batch_id, target, plan, status='queued')
            await self.db.execute(
                text(
                    """
                    INSERT INTO task_progress (
                        task_id, device_id, account_id, status, progress, message, created_at
                    ) VALUES (
                        (SELECT id FROM batch_tasks WHERE batch_id = :batch_id),
                        :device_id,
                        :account_id,
                        'pending',
                        0,
                        :message,
                        CURRENT_TIMESTAMP
                    )
                    """
                ),
                {
                    'batch_id': batch_id,
                    'device_id': target.get('device_id'),
                    'account_id': target['account_id'],
                    'message': f"等待发文 · 坑位 {target.get('slot_index')} · {note_label}",
                },
            )
        await self.db.commit()
        await cache_service.delete(f'batch:progress:{batch_id}')
        return {
            'batch_id': batch_id,
            'task_type': 'publish',
            'total_count': len(ready_targets),
            'summary': summary,
            'skipped_accounts': skipped_accounts,
            'selected_accounts': [
                {
                    'account_id': item['account_id'],
                    'account_name': item['account_name'],
                    'slot_index': item['slot_index'],
                    'cloud_name': item['cloud_name'],
                    'proxy_region': item['proxy_region'],
                    'current_ip': item['current_ip'],
                }
                for item in ready_targets
            ],
        }

    async def execute_batch_publish(self, batch_id: str, config: Dict[str, Any]) -> None:
        targets = await self._load_publish_targets(self._coerce_account_ids(config.get('account_ids')))
        if not targets:
            await self._update_batch_status(batch_id, 'failed', success_count=0, failed_count=0)
            return

        runnable_targets: List[Dict[str, Any]] = []
        for target in targets:
            plan = self._resolve_effective_publish_plan(config, int(target['account_id']))
            if (
                bool(plan.get('enabled', True))
                and self._plan_has_content(plan)
                and not self._validate_publish_plan_ready(plan)
            ):
                runnable_targets.append(target)
        if not runnable_targets:
            await self._update_batch_status(batch_id, 'failed', success_count=0, failed_count=0)
            return

        await self._update_batch_status(batch_id, 'running')
        await push_task_progress_update(batch_id, {
            'batch_id': batch_id,
            'status': 'running',
            'task_type': 'publish',
            'flow_steps': self.get_flow_steps(),
        })

        concurrency = max(1, self._coerce_int(config.get('concurrent'), 2, minimum=1))
        semaphore = asyncio.Semaphore(concurrency)
        slot_locks: Dict[int, asyncio.Lock] = {}

        async def _run_with_guards(target: Dict[str, Any]) -> None:
            try:
                if self._is_cancel_requested(batch_id):
                    await self._mark_account_cancelled(batch_id, target, '批次已暂停，未继续执行')
                    return
                slot_index = int(target['slot_index'])
                async with semaphore:
                    lock = slot_locks.setdefault(slot_index, asyncio.Lock())
                    async with lock:
                        if self._is_cancel_requested(batch_id):
                            await self._mark_account_cancelled(batch_id, target, '批次已暂停，未继续执行')
                            return
                        await self._execute_single_publish(batch_id, target, config)
            except asyncio.CancelledError:
                await self._mark_account_cancelled(batch_id, target, '批次暂停，当前发文已终止')
                raise
            except Exception as exc:  # noqa: BLE001
                account_id = int(target['account_id'])
                progress = max(self._account_progress_cache.get((batch_id, account_id), 0), 1)
                await self._append_task_log(
                    batch_id=batch_id,
                    account_id=account_id,
                    device_id=target.get('device_id'),
                    stage='finalize',
                    status='failed',
                    progress=progress,
                    message=str(exc),
                    payload={'error': str(exc), 'account_id': account_id, 'fallback': True},
                )
                await self._update_task_progress(batch_id, account_id, 'failed', progress, str(exc))

        tasks = [asyncio.create_task(_run_with_guards(target)) for target in runnable_targets]
        self._register_active_tasks(batch_id, tasks)
        try:
            results = await asyncio.gather(*tasks, return_exceptions=True)
            for result in results:
                if isinstance(result, Exception) and not isinstance(result, asyncio.CancelledError):
                    continue
        finally:
            self._unregister_active_tasks(batch_id)

        await self._finalize_orphan_tasks(batch_id, cancelled=self._is_cancel_requested(batch_id))
        success_count, failed_count, cancelled_count = await self._read_batch_counters(batch_id)
        if self._is_cancel_requested(batch_id):
            final_status = 'cancelled'
        elif failed_count > 0 and success_count == 0:
            final_status = 'failed'
        elif success_count == 0 and failed_count == 0 and cancelled_count == 0:
            final_status = 'failed'
        else:
            final_status = 'completed'
        await self._update_batch_status(batch_id, final_status, success_count=success_count, failed_count=failed_count)
        await push_task_progress_update(batch_id, {
            'batch_id': batch_id,
            'status': final_status,
            'task_type': 'publish',
            'success_count': success_count,
            'failed_count': failed_count,
            'cancelled_count': cancelled_count,
            'flow_steps': self.get_flow_steps(),
        })
        self._clear_cancel_request(batch_id)

    async def _execute_single_publish(self, batch_id: str, target: Dict[str, Any], config: Dict[str, Any]) -> None:
        account_id = int(target['account_id'])
        account_name = target['account_name']
        device_id = target.get('device_id')
        effective_plan = self._resolve_effective_publish_plan(config, account_id)
        note_title = effective_plan.get('title') or account_name
        try:
            validation_error = self._validate_publish_plan_ready(effective_plan)
            if validation_error:
                raise RuntimeError(validation_error)
            await self._update_task_progress(batch_id, account_id, 'running', 4, f'开始发文：{account_name}')
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='prepare_target',
                status='running',
                progress=4,
                message=f'准备发文环境：{account_name}',
                payload={'target': target},
            )

            runtime_target = await self._ensure_target_cloud_running(target)
            await self._update_task_progress(batch_id, account_id, 'running', 12, f"云机已就绪：{runtime_target.get('cloud_name')}")
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='prepare_target',
                status='success',
                progress=12,
                message=f"云机已就绪：{runtime_target.get('cloud_name')}（坑位 {target.get('slot_index')}）",
                payload=runtime_target,
            )
            if self._is_cancel_requested(batch_id):
                raise asyncio.CancelledError

            material_payload = {
                'title': effective_plan.get('title'),
                'body': effective_plan.get('body'),
                'topics': list(effective_plan.get('topics') or []),
                'cover_image': effective_plan.get('cover_image'),
                'image_paths': list(effective_plan.get('image_paths') or []),
                'album_name': effective_plan.get('album_name'),
                'remote_album_dir': effective_plan.get('remote_album_dir'),
            }
            image_count = len(material_payload['image_paths']) + (1 if material_payload['cover_image'] else 0)
            await self._update_task_progress(batch_id, account_id, 'running', 28, f"素材已整理：{note_title} · {image_count} 图")
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='resolve_material',
                status='success',
                progress=26,
                message=f"已生成发布参数：{note_title}",
                payload=material_payload,
            )
            if self._is_cancel_requested(batch_id):
                raise asyncio.CancelledError

            await self._update_task_progress(batch_id, account_id, 'running', 44, '启动发布脚本')
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='launch_publish',
                status='running',
                progress=46,
                message='启动小红书发笔记脚本',
                payload=material_payload,
            )

            progress_marks = {
                'preflight': 52,
                'stage_images': 60,
                'launch_post': 66,
                'select_images': 72,
                'fill_title_and_body': 76,
                'add_topics': 80,
                'publish_note': 86,
                'collect_published_link': 92,
            }
            last_progress = 52

            async def _line_callback(line: str) -> None:
                nonlocal last_progress
                text_value = str(line or '').strip()
                if not text_value:
                    return
                normalized = text_value.lower()
                for marker, progress in progress_marks.items():
                    if marker in normalized and progress > last_progress:
                        last_progress = progress
                await self._append_task_log(
                    batch_id=batch_id,
                    account_id=account_id,
                    device_id=device_id,
                    stage='publish_note',
                    status='running',
                    progress=last_progress,
                    message=f"[publish] {text_value}"[:500],
                    payload={'line': text_value},
                )
                await self._update_task_progress(batch_id, account_id, 'running', last_progress, f"[publish] {text_value}"[:500])

            result = await run_note_publish(
                XHSNotePublishRuntime(
                    host=str(runtime_target['host_ip']),
                    adb_port=int(runtime_target['adb_port']),
                    api_port=int(runtime_target['api_port']),
                ),
                options=XHSNotePublishOptions(
                    mode=str(effective_plan.get('mode') or 'publish'),
                    title=str(effective_plan.get('title') or ''),
                    body=str(effective_plan.get('body') or ''),
                    topics=tuple(effective_plan.get('topics') or []),
                    image_paths=tuple(effective_plan.get('image_paths') or []),
                    cover_image=effective_plan.get('cover_image') or None,
                    remote_album_dir=str(effective_plan.get('remote_album_dir') or ''),
                    album_name=str(effective_plan.get('album_name') or ''),
                    timeout_seconds=self._coerce_int(effective_plan.get('timeout_seconds'), 420, minimum=30),
                ),
                line_callback=_line_callback,
            )
            note_link = str(result.get('note_link') or '').strip()
            if str(effective_plan.get('mode') or 'publish').strip().lower() == 'publish' and not note_link:
                raise RuntimeError('发布脚本未返回笔记链接，按固定流程拒绝标记成功')
            summary_message = f"发布成功：{note_link or note_title or account_name}"
            final_payload = {
                'account': {
                    'account_id': account_id,
                    'account_name': account_name,
                    'xhs_user_id': target.get('xhs_user_id'),
                    'phone': target.get('phone'),
                },
                'target': runtime_target,
                'publish': result,
            }
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='publish_note',
                status='success',
                progress=96,
                message=f"已获取笔记链接：{note_link or '--'}",
                payload=result,
            )
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='finalize',
                status='success',
                progress=100,
                message='发文任务完成',
                payload=final_payload,
            )
            await self._update_task_progress(batch_id, account_id, 'success', 100, summary_message)
            try:
                await self._upsert_publish_dispatch_record(
                    batch_id,
                    target,
                    effective_plan,
                    status='published',
                    note_link=note_link,
                    publish_payload=result,
                )
                await self.db.commit()
            except Exception as dispatch_exc:  # noqa: BLE001
                await self.db.rollback()
                logger.warning('发布追踪记录写入失败: batch_id={} account_id={} error={}', batch_id, account_id, dispatch_exc)
            await self._touch_account_after_success(account_id)
            await push_task_progress_update(batch_id, {
                'batch_id': batch_id,
                'account_id': account_id,
                'device_id': device_id,
                'status': 'success',
                'progress': 100,
                'message': summary_message,
                'note_link': note_link,
            })
        except asyncio.CancelledError:
            await self._mark_account_cancelled(batch_id, target, '批次暂停，当前发文已终止')
            raise
        except Exception as exc:  # noqa: BLE001
            error_text = str(exc).strip() or '发文失败'
            current_progress = max(self._account_progress_cache.get((batch_id, account_id), 0), 1)
            await self._append_task_log(
                batch_id=batch_id,
                account_id=account_id,
                device_id=device_id,
                stage='finalize',
                status='failed',
                progress=current_progress,
                message=error_text,
                payload={'error': error_text, 'target': target, 'plan': effective_plan},
            )
            await self._update_task_progress(batch_id, account_id, 'failed', current_progress, error_text)
            try:
                await self._upsert_publish_dispatch_record(
                    batch_id,
                    target,
                    effective_plan,
                    status='failed',
                    error_message=error_text,
                )
                await self.db.commit()
            except Exception as dispatch_exc:  # noqa: BLE001
                await self.db.rollback()
                logger.warning('发布追踪失败记录写入失败: batch_id={} account_id={} error={}', batch_id, account_id, dispatch_exc)
            await push_task_progress_update(batch_id, {
                'batch_id': batch_id,
                'account_id': account_id,
                'device_id': device_id,
                'status': 'failed',
                'progress': current_progress,
                'message': error_text,
            })
        finally:
            if bool(config.get('stop_cloud_after_run', False)):
                try:
                    await self.host_api.stop_android_cloud(str(target['cloud_name']))
                except Exception:
                    pass

    async def get_batch_task_status(self, batch_id: str) -> Optional[Dict[str, Any]]:
        cached = await cache_service.get_batch_progress(batch_id)
        if cached:
            cached.setdefault('flow_steps', self.get_flow_steps())
            return cached
        result = await self.db.execute(
            text(
                """
                SELECT batch_id, task_type, total_count, success_count, failed_count,
                       running_count, progress_percentage, status, summary, created_at, started_at, completed_at, updated_at
                FROM batch_tasks
                WHERE batch_id = :batch_id AND task_type = 'publish'
                """
            ),
            {'batch_id': batch_id},
        )
        row = result.fetchone()
        if not row:
            return None
        reconciled = await self._reconcile_stale_batch_if_needed(batch_id=batch_id, status=row[7], updated_at=row[12])
        if reconciled:
            result = await self.db.execute(
                text(
                    """
                    SELECT batch_id, task_type, total_count, success_count, failed_count,
                           running_count, progress_percentage, status, summary, created_at, started_at, completed_at, updated_at
                    FROM batch_tasks
                    WHERE batch_id = :batch_id AND task_type = 'publish'
                    """
                ),
                {'batch_id': batch_id},
            )
            row = result.fetchone()
            if not row:
                return None
        task_status = {
            'batch_id': row[0],
            'task_type': row[1],
            'total_count': row[2],
            'success_count': row[3],
            'failed_count': row[4],
            'running_count': row[5],
            'progress_percentage': float(row[6]) if row[6] else 0,
            'status': row[7],
            'summary': row[8],
            'created_at': self._serialize_datetime(row[9]),
            'started_at': self._serialize_datetime(row[10]),
            'completed_at': self._serialize_datetime(row[11]),
            'updated_at': self._serialize_datetime(row[12]),
            'flow_steps': self.get_flow_steps(),
        }
        await cache_service.cache_batch_progress(batch_id, task_status)
        return task_status

    async def list_batch_tasks(self, *, limit: int = 10, offset: int = 0) -> Dict[str, Any]:
        count_row = await self.db.execute(text("SELECT COUNT(*) FROM batch_tasks WHERE task_type = 'publish'"))
        total = int(count_row.scalar() or 0)
        result = await self.db.execute(
            text(
                """
                SELECT bt.batch_id, bt.task_type, bt.total_count, bt.success_count, bt.failed_count, bt.running_count,
                       bt.progress_percentage, bt.status, bt.summary, bt.created_at, bt.started_at, bt.completed_at, bt.updated_at,
                       COALESCE(
                         (
                           SELECT tp.message
                           FROM task_progress tp
                           WHERE tp.task_id = bt.id AND tp.status = 'failed'
                           ORDER BY tp.updated_at DESC, tp.created_at DESC, tp.id DESC
                           LIMIT 1
                         ),
                         (
                           SELECT tp.message
                           FROM task_progress tp
                           WHERE tp.task_id = bt.id
                           ORDER BY tp.updated_at DESC, tp.created_at DESC, tp.id DESC
                           LIMIT 1
                         )
                       ) AS latest_message
                FROM batch_tasks bt
                WHERE task_type = 'publish'
                ORDER BY created_at DESC
                LIMIT :limit OFFSET :offset
                """
            ),
            {'limit': int(limit), 'offset': int(offset)},
        )
        items = []
        for row in result.fetchall():
            items.append(
                {
                    'batch_id': row[0],
                    'task_type': row[1],
                    'total_count': row[2],
                    'success_count': row[3],
                    'failed_count': row[4],
                    'running_count': row[5],
                    'progress_percentage': float(row[6]) if row[6] else 0,
                    'status': row[7],
                    'summary': row[8],
                    'created_at': self._serialize_datetime(row[9]),
                    'started_at': self._serialize_datetime(row[10]),
                    'completed_at': self._serialize_datetime(row[11]),
                    'updated_at': self._serialize_datetime(row[12]),
                    'latest_message': row[13],
                }
            )
        return {'items': items, 'total': total}

    async def get_batch_details(self, batch_id: str) -> List[Dict[str, Any]]:
        result = await self.db.execute(
            text(
                """
                SELECT tp.account_id, a.display_name, a.nickname, a.xhs_user_id, a.phone,
                       tp.device_id, COALESCE(d.device_name, '未绑定设备'),
                       tp.status, tp.progress, tp.message, tp.started_at, tp.completed_at, tp.updated_at,
                       a.current_ip, a.proxy_region
                FROM task_progress tp
                JOIN accounts a ON tp.account_id = a.id
                LEFT JOIN devices d ON tp.device_id = d.id
                WHERE tp.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                ORDER BY tp.updated_at DESC, tp.created_at DESC
                """
            ),
            {'batch_id': batch_id},
        )
        rows = result.fetchall()
        if not rows:
            return []
        log_rows = await self.db.execute(
            text(
                """
                SELECT tpl.task_progress_id, tp.account_id, tpl.stage, tpl.status, tpl.progress, tpl.message, tpl.payload, tpl.created_at, tpl.updated_at, tpl.id
                FROM task_progress_logs tpl
                JOIN task_progress tp ON tp.id = tpl.task_progress_id
                WHERE tpl.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                ORDER BY tpl.updated_at DESC, tpl.created_at DESC, tpl.id DESC
                """
            ),
            {'batch_id': batch_id},
        )
        latest_by_account: Dict[int, Any] = {}
        latest_failed_by_account: Dict[int, Any] = {}
        latest_publish_by_account: Dict[int, Dict[str, Any]] = {}
        step_counts: Dict[int, int] = {}
        for row in log_rows.fetchall():
            account_id = int(row[1])
            step_counts[account_id] = step_counts.get(account_id, 0) + 1
            if account_id not in latest_by_account:
                latest_by_account[account_id] = row
            if str(row[3] or '').lower() == 'failed' and account_id not in latest_failed_by_account:
                latest_failed_by_account[account_id] = row
            payload = self._parse_payload(row[6])
            if account_id not in latest_publish_by_account and isinstance(payload, dict):
                if payload.get('publish') or payload.get('note_link') or payload.get('device_runtime'):
                    latest_publish_by_account[account_id] = payload.get('publish') if isinstance(payload.get('publish'), dict) else payload
        details: List[Dict[str, Any]] = []
        for row in rows:
            account_id = int(row[0])
            latest = latest_by_account.get(account_id)
            failed = latest_failed_by_account.get(account_id)
            latest_payload = self._parse_payload(latest[6] if latest else None)
            failed_payload = self._parse_payload(failed[6] if failed else None)
            publish_payload = latest_publish_by_account.get(account_id) or latest_payload
            details.append(
                {
                    'account_id': account_id,
                    'account_name': str(row[1] or row[2] or row[3] or row[4] or f'账号 {account_id}'),
                    'nickname': row[2],
                    'xhs_user_id': row[3],
                    'phone': row[4],
                    'device_id': row[5],
                    'device_name': row[6],
                    'status': row[7],
                    'progress': row[8],
                    'message': row[9],
                    'started_at': self._serialize_datetime(row[10]),
                    'completed_at': self._serialize_datetime(row[11]),
                    'updated_at': self._serialize_datetime(row[12]),
                    'current_ip': row[13],
                    'proxy_region': row[14],
                    'current_stage': latest[2] if latest else None,
                    'current_stage_status': latest[3] if latest else None,
                    'step_count': step_counts.get(account_id, 0),
                    'failure_stage': failed[2] if failed else None,
                    'failure_reason': failed_payload.get('error') if isinstance(failed_payload, dict) else None,
                    'published_link': str(publish_payload.get('note_link') or '').strip() or None,
                    'publish_stdout_excerpt': publish_payload.get('stdout_excerpt'),
                }
            )
        return details

    async def get_account_steps(self, batch_id: str, account_id: int) -> Dict[str, Any]:
        result = await self.db.execute(
            text(
                """
                SELECT tpl.stage, tpl.status, tpl.progress, tpl.message, tpl.payload, tpl.created_at, tpl.updated_at, tpl.id
                FROM task_progress_logs tpl
                JOIN task_progress tp ON tp.id = tpl.task_progress_id
                WHERE tpl.task_id = (SELECT id FROM batch_tasks WHERE batch_id = :batch_id)
                  AND tp.account_id = :account_id
                ORDER BY tpl.created_at ASC, tpl.id ASC
                """
            ),
            {'batch_id': batch_id, 'account_id': int(account_id)},
        )
        rows = result.fetchall()
        items = []
        latest_failed = None
        for row in rows:
            payload = self._parse_payload(row[4])
            if latest_failed is None and str(row[1] or '').lower() == 'failed':
                latest_failed = row
            items.append(
                {
                    'stage': row[0],
                    'status': row[1],
                    'progress': row[2],
                    'message': row[3],
                    'payload': payload,
                    'error': payload.get('error') if isinstance(payload, dict) else None,
                    'created_at': self._serialize_datetime(row[5]),
                    'updated_at': self._serialize_datetime(row[6]),
                    'id': row[7],
                }
            )
        summary = None
        if latest_failed is not None:
            failure_payload = self._parse_payload(latest_failed[4])
            summary = {
                'stage': latest_failed[0],
                'message': latest_failed[3],
                'error': failure_payload.get('error') or latest_failed[3],
                'updated_at': self._serialize_datetime(latest_failed[6]),
            }
        return {
            'account_id': int(account_id),
            'steps': items,
            'summary': summary,
            'flow_steps': self.get_flow_steps(),
        }


async def run_batch_publish_task(batch_id: str, config: Dict[str, Any]) -> None:
    async with AsyncSessionLocal() as session:
        service = BatchPublishService(session)
        try:
            await service.execute_batch_publish(batch_id, config)
        finally:
            await service.close()
