from __future__ import annotations

import asyncio
import contextlib
from typing import Any, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from loguru import logger
from pydantic import BaseModel, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import AsyncSessionLocal, get_db
from app.models.account import Account
from app.services.account_manager import AccountManager
from app.services.account_overview_service import AccountOverviewService
from app.services.batch_nurture_service import BatchNurtureService
from app.services.content_ai_service import ContentAIService
from app.services.content_reference_service import ContentReferenceService
from app.services.published_tracking_service import ensure_target_note_links_tracked
from app.services.spider_xhs_gateway import SpiderXHSGateway
from app.services.xhs_nurture_settings import (
    get_priority_blogger_whitelist,
    load_xhs_nurture_settings,
    merge_priority_blogger_profiles,
    save_xhs_nurture_settings,
)

router = APIRouter()
COMMENT_PREVIEW_AI_TIMEOUT_SECONDS = 20.0
FULL_MACHINE_DEDUPE_TIMEOUT_SECONDS = 2.0


def _load_full_machine_backup_overview(account_map: dict[int, dict[str, Any]]) -> dict[str, Any]:
    if not account_map:
        return {
            'full_machine_map': {},
            'full_machine_backup_total': 0,
            'full_machine_backup_matched_account_count': 0,
        }
    full_machine_map = BatchNurtureService.resolve_full_machine_backup_map(account_map)
    full_machine_total = BatchNurtureService.count_full_machine_backups()
    return {
        'full_machine_map': full_machine_map,
        'full_machine_backup_total': full_machine_total,
        'full_machine_backup_matched_account_count': len(full_machine_map),
    }


def _serialize_lightweight_account(account: Account) -> dict[str, Any]:
    item = AccountManager._serialize_account(account)
    account_id = int(item.get('id') or 0)
    item.update(
        {
            'current_name': item.get('display_name') or item.get('nickname') or item.get('xhs_user_id') or item.get('phone') or f'账号 {account_id}',
            'is_running': False,
            'name_history': [],
            'ip_history': [],
            'runtime_history_count': 0,
            'runtime_history_preview': [],
        }
    )
    return item


async def _load_lightweight_accounts(limit: int = 10000) -> dict[str, Any]:
    async with AsyncSessionLocal() as session:
        limit_value = max(1, min(int(limit or 10000), 10000))
        query = (
            select(Account)
            .order_by(
                Account.last_message_at.is_(None),
                Account.last_message_at.desc(),
                Account.last_login.is_(None),
                Account.last_login.desc(),
                Account.updated_at.desc(),
                Account.created_at.desc(),
            )
            .limit(limit_value)
        )
        accounts = (await session.execute(query)).scalars().all()
        items = [_serialize_lightweight_account(account) for account in accounts]
        item_by_id = {int(item.get('id') or 0): item for item in items if int(item.get('id') or 0) > 0}

        all_query = (
            select(Account)
            .order_by(
                Account.updated_at.desc(),
                Account.created_at.desc(),
            )
            .limit(10000)
        )
        all_accounts = (await session.execute(all_query)).scalars().all()
        all_item_by_id = dict(item_by_id)
        for account in all_accounts:
            account_id = int(getattr(account, 'id', 0) or 0)
            if account_id > 0 and account_id not in all_item_by_id:
                all_item_by_id[account_id] = _serialize_lightweight_account(account)

        full_machine_status = ''
        try:
            full_machine_overview = await asyncio.wait_for(
                asyncio.to_thread(_load_full_machine_backup_overview, all_item_by_id),
                timeout=FULL_MACHINE_DEDUPE_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            full_machine_overview = {
                'full_machine_map': {},
                'full_machine_backup_total': 0,
                'full_machine_backup_matched_account_count': 0,
            }
            full_machine_status = '整机备份去重仍在后台扫描，账号池已先显示'
            logger.warning('养号工作台整机备份去重扫描超时，已跳过首屏标记')
        full_machine_map = dict(full_machine_overview.get('full_machine_map') or {})
        for account_id, backup in full_machine_map.items():
            item = all_item_by_id.get(int(account_id))
            if not item:
                continue
            alias_names = [str(alias or '').strip() for alias in backup.get('alias_names') or [] if str(alias or '').strip()]
            item.update(
                {
                    'full_machine_backup_count': int(backup.get('backup_count') or 1),
                    'full_machine_backup_name': str(backup.get('archive_name') or '').strip(),
                    'full_machine_backup_aliases': alias_names,
                    'full_machine_backup_path': str(backup.get('archive_path') or '').strip(),
                    'full_machine_backup_at': str(backup.get('backup_datetime') or '').strip(),
                    'full_machine_backup_match_reason': str(backup.get('match_reason') or '').strip(),
                    'full_machine_backup_size_bytes': int(backup.get('size_bytes') or 0),
                    'nurture_backup_kind': 'full_machine',
                }
            )
            if int(account_id) not in item_by_id:
                item['nurture_hidden_reason'] = '只读同步账号，仅因命中整机备份显示'
                items.append(item)
                item_by_id[int(account_id)] = item

        return {
            'accounts': items,
            'full_machine_backup_total': int(full_machine_overview.get('full_machine_backup_total') or 0),
            'full_machine_backup_matched_account_count': int(full_machine_overview.get('full_machine_backup_matched_account_count') or 0),
            'full_machine_backup_status': full_machine_status,
        }


class NurtureSearchTaskRequest(BaseModel):
    keyword: Optional[str] = Field(default=None, description='搜索关键词')
    target_users: List[str] = Field(default_factory=list, description='目标用户列表')
    note_title_keywords: List[str] = Field(default_factory=list, description='标题关键词列表')
    target_note_specs: List[dict[str, Any]] = Field(default_factory=list, description='目标笔记规格')


class NurtureBatchRequest(BaseModel):
    account_ids: List[int] = Field(default_factory=list, description='要批量养号的账号 ID 列表')
    concurrent: int = Field(default=1, ge=1, le=15, description='执行账号数；养号工作台默认单账号排队')
    overrides: List[dict[str, Any]] = Field(default_factory=list, description='账号级养号配置覆盖')
    search_tasks: List[NurtureSearchTaskRequest] = Field(default_factory=list, description='搜索词任务')
    search_task_text: Optional[str] = Field(default=None, description='批量搜索任务文本，可按行粘贴“关键词|博主|标题关键词”')
    random_search_keywords: List[str] = Field(default_factory=list, description='随机搜索词池，仅用于随机搜索阶段')
    priority_blogger_whitelist: List[str] = Field(default_factory=list, description='本批追加的优先博主白名单，独立于目标用户')
    preserve_search_tasks: bool = Field(default=False, description='是否保留前端传入的搜索任务分组')
    merge_same_keyword_targets: bool = Field(default=True, description='同搜索词目标是否合并为一组')
    allow_reuse_target_material: bool = Field(default=False, description='明确重跑同一组目标素材；默认仍阻止账号重复执行')
    target_note_urls: List[str] = Field(default_factory=list, description='目标笔记链接列表')
    target_notes_text: Optional[str] = Field(default=None, description='目标笔记原始文本，可包含小红书分享文案')
    target_note_specs: List[dict[str, Any]] = Field(default_factory=list, description='目标笔记解析/匹配配置')
    target_note_source: str = Field(default='note_link', description='目标来源')
    restore_slot_keys: List[str] = Field(default_factory=list, description='手动指定运行位置 key；留空时自动分配空闲位置')
    restore_slot_indexes: List[int] = Field(default_factory=list, description='兼容：手动指定运行位置编号；留空时自动分配空闲位置')
    comment_generation_mode: str = Field(default='ai_from_note', description='评论生成模式：ai_from_note/manual_pool/off')
    comment_style: str = Field(default='natural', description='AI 评论风格')
    interaction_randomized: bool = Field(default=True, description='是否使用随机互动概率')
    like_probability_percent: Optional[int] = Field(default=None, ge=0, le=100, description='点赞概率')
    collect_probability_percent: Optional[int] = Field(default=None, ge=0, le=100, description='收藏概率')
    comment_probability_percent: Optional[int] = Field(default=None, ge=0, le=100, description='评论概率')
    follow_probability_percent: Optional[int] = Field(default=None, ge=0, le=100, description='关注概率')
    keyword: Optional[str] = Field(default=None, description='兼容单组搜索词')
    target_users: List[str] = Field(default_factory=list, description='兼容单组目标用户')
    note_title_keywords: List[str] = Field(default_factory=list, description='兼容单组标题关键词')
    execution_strategy: str = Field(default='single', description='single=目标任务完成导向，mixed_first_session=混合养号')
    duration_minutes: float = Field(default=20.0, ge=1.0, le=360.0, description='混合/只浏览模式可配置时长；目标养号未显式传入时由接口改为安全上限')
    mixed_targeted_ratio_percent: Optional[int] = Field(default=None, ge=0, le=100, description='混合模式下指定阶段占比，留空按系统自动')
    mixed_home_feed_ratio_percent: Optional[int] = Field(default=30, ge=0, le=100, description='随机时间里主页信息流占比')
    random_search_switch_probability_percent: int = Field(default=75, ge=0, le=100, description='随机搜索阶段切换关键词的概率')
    target_notes_per_user: int = Field(default=1, ge=1, le=10)
    search_max_scrolls: int = Field(default=18, ge=3, le=60)
    min_dwell_seconds: float = Field(default=5.0, ge=1.0, le=60.0)
    max_dwell_seconds: float = Field(default=12.0, ge=2.0, le=120.0)
    min_note_swipes: int = Field(default=1, ge=0, le=10)
    max_note_swipes: int = Field(default=4, ge=0, le=20)
    max_iterations: int = Field(default=5, ge=1, le=9999)
    iteration_gap_seconds: float = Field(default=8.0, ge=1.0, le=120.0)
    max_consecutive_failures: int = Field(default=0, ge=0, le=20)
    like: bool = Field(default=True)
    collect: bool = Field(default=True)
    follow_author: bool = Field(default=True, description='命中目标笔记后关注作者；随机/只浏览模式自动跳过')
    fast_action_confirm: bool = Field(default=True, description='使用已验证的快速赞藏确认，不缩短笔记浏览时间')
    browse_only: bool = Field(default=False, description='只浏览不点赞/收藏/评论，适合随机养号')
    browse_entry_mode: str = Field(default='search', description='随机养号入口：search=搜索流，home_feed=主页信息流')
    comment_pool: List[str] = Field(default_factory=list, description='评论文案池，仅对命中的目标作者笔记生效')
    comment_preview_confirmed: bool = Field(default=False, description='AI 评论已在养号页逐条确认')
    max_comments: Optional[int] = Field(default=None, ge=0, le=10)
    stop_cloud_after_run: bool = Field(default=True)
    require_location_sync: bool = Field(default=True)
    proxy_provider: str = Field(default='benfuip', description='代理提供方')
    proxy_protocol: str = Field(default='socks5')
    proxy_type: int = Field(default=2)
    proxy_warmup_seconds: float = Field(default=3.0, ge=0.0, le=30.0)
    allow_reuse_current_proxy: bool = Field(default=True, description='允许复用当前已生效代理；页面历史 IP 只作为原订单/省市参考')
    prefer_online_runtime: bool = Field(default=True, description='账号已有在线云机会话时原地复用；仅在线会话不可用时才恢复本地号档')
    preserve_online_proxy: bool = Field(default=True, description='原地复用在线会话时保留当前代理；无法确认当前 IP 时失败而不是自动换线')
    force_new_proxy_ip: bool = Field(default=False, description='强制换新 IP；页面历史 IP 只用于定位原订单和省市')
    prefer_reference_proxy_city_for_restore: bool = Field(default=False, description='恢复旧号换 IP 时优先按历史城市换线；地区校验仍按同省放行')
    benfuip_api_base_url: Optional[str] = Field(default=None, description='奔富代理 API base URL')
    benfuip_userid: Optional[str] = Field(default=None, description='奔富代理 userid')
    benfuip_apikey: Optional[str] = Field(default=None, description='奔富代理 apikey')
    benfuip_proxy_type: str = Field(default='socks5', description='奔富代理类型')
    benfuip_ipids: List[str] = Field(default_factory=list, description='奔富线路 ipid 列表；留空时自动读取当前全部线路')
    benfuip_live_exchange: bool = Field(default=False, description='是否先对奔富线路换线')
    benfuip_change_cityid: Optional[int] = Field(default=0, description='奔富换线目标 cityid，0 为随机')
    canghaiip_exchange_attempts: int = Field(default=1, ge=1, le=5)
    proxy_selection_attempts: int = Field(default=1, ge=1, le=5)
    proxy_speedtest_retry_limit: int = Field(default=1, ge=0, le=3)
    proxy_retry_only_on_speedtest: bool = Field(default=True)
    proxy_selection_retry_delay_seconds: float = Field(default=6.0, ge=1.0, le=30.0)
    proxy_speedtest_settle_seconds: float = Field(default=8.0, ge=0.0, le=30.0)
    proxy_same_ip_retest_attempts: int = Field(default=2, ge=0, le=5)
    proxy_same_ip_retest_delay_seconds: float = Field(default=5.0, ge=0.0, le=30.0)
    allow_proxy_fallback_without_speedtest: bool = Field(default=False, description='测速全部失败时是否允许继续；目标养号默认禁止')
    device_ready_timeout_seconds: int = Field(default=240, ge=60, le=600)
    device_ready_check_interval_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    device_ready_stable_checks: int = Field(default=1, ge=1, le=5)
    fingerprint_sync_attempts: int = Field(default=2, ge=1, le=4)
    fingerprint_sync_retry_delay_seconds: float = Field(default=2.5, ge=0.0, le=15.0)
    continue_on_fingerprint_sync_error: bool = Field(default=True)
    proxy_bandwidth_priority: List[int] = Field(default_factory=lambda: [300, 200, 100])
    fallback_target_region: List[str] = Field(default_factory=list, description='账号缺少历史省份时的兜底省份列表')


class NurtureCommentPreviewRequest(BaseModel):
    target_note_urls: List[str] = Field(default_factory=list, description='目标笔记链接列表')
    target_notes_text: Optional[str] = Field(default=None, description='包含目标链接的粘贴文本')
    target_note_specs: List[dict[str, Any]] = Field(default_factory=list, description='前端已识别的目标笔记标题/作者')
    comment_generation_mode: str = Field(default='ai_from_note', description='评论生成模式：ai_from_note/manual_pool/off')
    comment_style: str = Field(default='natural', description='AI 评论风格')
    comment_pool: List[str] = Field(default_factory=list, description='手动评论池')
    max_comments: int = Field(default=3, ge=1, le=10)


class NurtureSettingsRequest(BaseModel):
    priority_blogger_whitelist: List[str] = Field(default_factory=list, description='所有养号流程共用的博主白名单')
    priority_blogger_profiles: List[dict[str, Any]] = Field(default_factory=list, description='博主头像、昵称和小红书号资料')


class NurturePriorityBloggerMergeRequest(BaseModel):
    bloggers: List[dict[str, Any]] = Field(default_factory=list, description='要原子合并到默认白名单的博主')


class NurturePriorityBloggerResolveRequest(BaseModel):
    bloggers: List[dict[str, Any]] = Field(default_factory=list, description='需按唯一作者 ID 补全的博主')


def _unique_text_items(values: List[Any], *, limit: Optional[int] = None) -> List[str]:
    result: List[str] = []
    for item in values or []:
        value = str(item or '').strip()
        if value and value not in result:
            result.append(value)
        if limit is not None and len(result) >= limit:
            break
    return result


def _strip_url_query(value: Any) -> str:
    return str(value or '').strip().split('?', 1)[0].rstrip('/')


def _preview_spec_urls(spec: dict[str, Any]) -> List[str]:
    urls: List[str] = []
    for key in ('source_url', 'note_url', 'url'):
        value = str(spec.get(key) or '').strip()
        if value and value not in urls:
            urls.append(value)
    return urls


def _preview_spec_comments(spec: dict[str, Any], *, limit: int) -> List[str]:
    raw_comments = spec.get('comment_pool') or spec.get('comments') or spec.get('ai_comments') or []
    if isinstance(raw_comments, str):
        values = [item.strip() for item in raw_comments.splitlines()]
    elif isinstance(raw_comments, (list, tuple, set)):
        values = list(raw_comments)
    else:
        values = []
    return _unique_text_items(values, limit=limit)


def _comment_preview_error_payload(url: str, error: str) -> dict[str, Any]:
    note_id = ContentReferenceService._guess_note_id(url)
    return {
        'source_url': url,
        'source_note_id': note_id,
        'title': '',
        'body_text': '',
        'author_name': '',
        'author_id': '',
        'author_red_id': '',
        'tags': [],
        'comment_preview': [],
        'fetch_status': 'timeout',
        'fetch_error': error,
        'source_meta': {},
    }


def _preview_payload_from_spec(url: str, spec: dict[str, Any]) -> Optional[dict[str, Any]]:
    title = str(spec.get('title') or spec.get('display_label') or '').strip()
    body_text = str(spec.get('body_text') or spec.get('content') or spec.get('desc') or '').strip()
    if not title and not body_text:
        return None
    source_meta = spec.get('source_meta') if isinstance(spec.get('source_meta'), dict) else {}
    source_meta = dict(source_meta)
    title_source = str(spec.get('title_source') or '').strip()
    if title_source and not source_meta.get('title_source'):
        source_meta['title_source'] = title_source
    return {
        'source_url': str(spec.get('source_url') or spec.get('note_url') or spec.get('url') or url).strip(),
        'source_note_id': str(spec.get('note_id') or spec.get('source_note_id') or ContentReferenceService._guess_note_id(url) or '').strip(),
        'title': title,
        'body_text': body_text,
        'author_name': str(spec.get('author_name') or '').strip(),
        'author_id': str(spec.get('author_id') or '').strip(),
        'author_red_id': str(spec.get('author_red_id') or spec.get('red_id') or '').strip(),
        'author_avatar_url': str(spec.get('author_avatar_url') or spec.get('avatar_url') or '').strip(),
        'tags': spec.get('tags') or [],
        'comment_preview': spec.get('comment_preview') or [],
        'fetch_status': str(spec.get('fetch_status') or 'provided').strip(),
        'fetch_error': spec.get('fetch_error'),
        'source_meta': source_meta,
    }


def _note_context_for_comment_preview(payload: dict[str, Any]) -> tuple[str, str]:
    title = str(payload.get('title') or '').strip()
    body_text = str(payload.get('body_text') or '').strip()
    fetch_status = str(payload.get('fetch_status') or '').strip().lower()
    fetch_error = str(payload.get('fetch_error') or '').strip()
    body_is_placeholder = ContentAIService._is_placeholder_note_body(body_text)
    if (fetch_error or fetch_status in {'timeout', 'pending', 'placeholder'}) and (not body_text or body_is_placeholder):
        return '', ''
    if body_is_placeholder:
        body_text = ''
    return title, body_text


def _iter_payload_target_note_specs(payload: dict[str, Any]):
    for spec in payload.get('target_note_specs') or []:
        if isinstance(spec, dict):
            yield spec
    for task in payload.get('search_tasks') or []:
        if not isinstance(task, dict):
            continue
        for spec in task.get('target_note_specs') or []:
            if isinstance(spec, dict):
                yield spec


def _target_material_key_for_spec(spec: dict[str, Any]) -> str:
    keys = BatchNurtureService._target_material_keys_for_spec(spec)
    return keys[0] if keys else ''


def _payload_target_material_keys(payload: dict[str, Any], specs: list[dict[str, Any]]) -> set[str]:
    keys: set[str] = set()
    for url in [
        *(payload.get('target_note_urls') or []),
        *ContentReferenceService.extract_xhs_urls(payload.get('target_notes_text') or ''),
    ]:
        key = BatchNurtureService._target_material_key_from_url(url)
        if key:
            keys.add(key)
    for spec in specs:
        key = _target_material_key_for_spec(spec)
        if key:
            keys.add(key)
    return keys


def _ensure_ai_comments_confirmed(payload: dict[str, Any]) -> None:
    for item in payload.get('overrides') or []:
        if isinstance(item, dict) and isinstance(item.get('nurture'), dict):
            _ensure_ai_comments_confirmed(item['nurture'])
    if str(payload.get('comment_generation_mode') or '').strip().lower() != 'ai_from_note':
        return
    if bool(payload.get('browse_only')) and str(payload.get('browse_entry_mode') or '').strip() == 'home_feed':
        return
    max_comments = payload.get('max_comments')
    try:
        if max_comments not in (None, '') and int(max_comments or 0) <= 0:
            return
    except Exception:
        pass
    if not (payload.get('target_note_urls') or payload.get('target_note_specs') or payload.get('search_tasks')):
        return
    specs = list(_iter_payload_target_note_specs(payload))
    required_keys = _payload_target_material_keys(payload, specs)
    if not specs or not bool(payload.get('comment_preview_confirmed')):
        raise HTTPException(status_code=400, detail='请先在养号页生成并确认每条目标笔记评论')
    confirmed_keys: set[str] = set()
    missing_specs = []
    fallback_specs = []
    for spec in specs:
        comments = spec.get('comment_pool') or spec.get('comments') or spec.get('ai_comments') or []
        has_comments = any(str(item or '').strip() for item in comments)
        if not has_comments:
            missing_specs.append(spec)
            continue
        key = _target_material_key_for_spec(spec)
        if key:
            confirmed_keys.add(key)
        source_payload = spec.get('comment_source') or spec.get('comment_generation') or {}
        source_text = ' '.join(
            str(value or '')
            for value in (
                source_payload.get('source') if isinstance(source_payload, dict) else '',
                source_payload.get('provider_status') if isinstance(source_payload, dict) else '',
                spec.get('comment_source'),
                spec.get('comment_generation'),
            )
        ).lower()
        if (
            not source_text.strip()
            or any(marker in source_text for marker in ('fallback', 'gpt_missing_note_content', 'snapshot_unavailable', 'gpt_timeout', 'gpt_error'))
        ):
            fallback_specs.append(spec)
    missing_count = len(required_keys - confirmed_keys) if required_keys else len(missing_specs)
    if missing_count:
        raise HTTPException(status_code=400, detail=f'还有 {missing_count} 条目标笔记未生成评论，请先补齐并确认')
    if fallback_specs:
        raise HTTPException(status_code=400, detail=f'还有 {len(fallback_specs)} 条目标笔记评论来源异常，请重新生成 AI 评论并确认')


def _ensure_target_links_have_keywords(payload: dict[str, Any]) -> None:
    for item in payload.get('overrides') or []:
        if isinstance(item, dict) and isinstance(item.get('nurture'), dict):
            _ensure_target_links_have_keywords(item['nurture'])
    specs = list(_iter_payload_target_note_specs(payload))
    if not _payload_target_material_keys(payload, specs):
        return
    missing = [spec for spec in specs if not str(spec.get('keyword') or '').strip()]
    if not specs or missing:
        raise HTTPException(status_code=400, detail='目标笔记必须配置主搜索词，不能只靠标题或链接启动')


async def _generate_preview_comment_result(
    note: dict[str, Any],
    *,
    style: str,
    count: int,
) -> dict[str, Any]:
    if not str(note.get('title') or '').strip() and not str(note.get('body_text') or '').strip():
        return {
            'comments': [],
            'provider_status': 'gpt_missing_note_content',
            'source': 'note_content_missing',
        }
    result: dict[str, Any] = {}
    for attempt in range(2):
        try:
            result = await asyncio.wait_for(
                ContentAIService.generate_note_comments(
                    note,
                    style=style,
                    count=count,
                ),
                timeout=COMMENT_PREVIEW_AI_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError:
            if attempt == 0:
                await asyncio.sleep(0.25)
                continue
            return {
                'comments': [],
                'provider_status': f'gpt_timeout:{COMMENT_PREVIEW_AI_TIMEOUT_SECONDS:g}s',
                'source': 'gateway_timeout',
            }
        status = str(result.get('provider_status') or '')
        if result.get('comments') or not status.startswith('gpt_error:') or attempt > 0:
            return result
        await asyncio.sleep(0.25)
    return result


def _comment_preview_message(items: list[dict[str, Any]]) -> str:
    if any(item.get('comments') for item in items):
        return '评论预览已生成'
    statuses = [str(item.get('provider_status') or '') for item in items]
    first_status = next((status for status in statuses if status), '')
    if any(status.startswith('gpt_timeout:') for status in statuses):
        return f'AI 网关响应超时，暂未生成评论：{first_status}'
    if any(status.startswith('gpt_error:') for status in statuses):
        return f'AI 网关连接失败，暂未生成评论：{first_status}'
    if any(status == 'gpt_empty_or_duplicate' for status in statuses):
        return 'AI 返回为空或被去重过滤，暂未生成评论：gpt_empty_or_duplicate'
    if any(status in {'gpt_missing_note_content', 'snapshot_unavailable'} for status in statuses):
        return f'笔记内容未提取到，暂未生成评论：{first_status or "gpt_missing_note_content"}'
    if statuses and all(status == 'gpt_unconfigured' for status in statuses):
        return 'AI 网关未配置，暂未生成评论'
    return f'暂时没有可预览的评论{f"：{first_status}" if first_status else ""}'


async def _await_with_timeout(awaitable, *, timeout: float, fallback: Any):
    try:
        return await asyncio.wait_for(awaitable, timeout=timeout)
    except asyncio.TimeoutError:
        return fallback


def _append_status_message(messages: List[str], message: str) -> None:
    text = str(message or '').strip()
    if text and text not in messages:
        messages.append(text)


async def _run_bootstrap_service_section(label: str, loader, *, timeout: float, fallback: Any):
    async def _runner():
        async with AsyncSessionLocal() as session:
            section_service = BatchNurtureService(session)
            try:
                return await loader(section_service)
            finally:
                with contextlib.suppress(Exception):
                    await session.rollback()
                with contextlib.suppress(Exception):
                    await section_service.close()

    try:
        return await asyncio.wait_for(_runner(), timeout=timeout), ''
    except asyncio.TimeoutError:
        message = f'{label}响应偏慢，已先显示基础账号，可稍后刷新同步'
        logger.warning('养号工作台{}加载超时，已降级', label)
        return fallback, message
    except Exception as exc:  # noqa: BLE001
        message = f'{label}暂时不可用，已先显示基础账号，可稍后刷新'
        logger.warning('养号工作台{}加载失败，已降级: {}', label, exc)
        return fallback, message


@router.get('/bootstrap')
async def get_nurturing_bootstrap(
    db: AsyncSession = Depends(get_db),
    include_accounts: bool = Query(default=True, description='是否加载已有账号池'),
    include_restore_slots: bool = Query(default=True, description='是否加载运行位置'),
    include_account_targets: bool = Query(default=True, description='是否加载账号运行信息'),
    account_limit: int = Query(default=1000, ge=1, le=10000, description='账号池读取数量，已有号首屏建议读取完整可见账号池'),
):
    service = BatchNurtureService(db)
    try:
        status_messages: List[str] = []
        overview = (
            (await _load_lightweight_accounts(account_limit), '')
            if include_accounts
            else ({'accounts': []}, '')
        )
        overview, overview_status = overview
        _append_status_message(status_messages, overview_status)
        full_machine_backup_total = int(overview.get('full_machine_backup_total') or 0)
        full_machine_backup_matched_account_count = int(overview.get('full_machine_backup_matched_account_count') or 0)
        full_machine_backup_status = str(overview.get('full_machine_backup_status') or '').strip()
        recent, recent_status = await _run_bootstrap_service_section(
            '最近批次',
            lambda section_service: section_service.list_batch_tasks(limit=12, offset=0),
            timeout=4.0,
            fallback={'items': [], 'total': 0},
        )
        _append_status_message(status_messages, recent_status)
        if include_accounts and not (overview.get('accounts') or []):
            _append_status_message(status_messages, '账号池加载为空或响应偏慢，请稍后刷新账号池')
        flow_steps = service.get_flow_steps()
        region_suggestions: List[str] = []
        city_suggestions: List[str] = []
        overview_accounts = overview.get('accounts') or []
        target_pending = bool(include_accounts and overview_accounts and not include_account_targets)
        target_loader = (
            _run_bootstrap_service_section(
                '账号运行信息',
                lambda section_service: section_service.load_account_targets_preview(overview_accounts),
                timeout=12.0,
                fallback=None,
            )
            if include_accounts and include_account_targets and overview_accounts
            else asyncio.sleep(0, result=([], ''))
        )
        restore_loader = (
            _run_bootstrap_service_section(
                '可用运行位置',
                lambda section_service: section_service._load_restore_candidate_slots(),
                timeout=8.0,
                fallback=[],
            )
            if include_restore_slots
            else asyncio.sleep(0, result=([], ''))
        )
        (target_items_result, target_status), (restore_slots, restore_status) = await asyncio.gather(target_loader, restore_loader)
        _append_status_message(status_messages, target_status)
        _append_status_message(status_messages, restore_status)

        if target_items_result is None:
            target_pending = True
            target_items = []
        else:
            target_items = target_items_result
        target_map = {
            int(item.get('account_id')): item
            for item in target_items
            if isinstance(item, dict) and item.get('account_id') is not None
        }
        if target_pending:
            _append_status_message(status_messages, '账号基础列表已显示，运行信息正在后台同步')
        elif include_accounts and overview_accounts and not target_map:
            _append_status_message(status_messages, '账号运行信息仍在后台同步，当前先显示账号基础信息')
        available_accounts = []
        for item in overview_accounts:
            region = str(item.get('proxy_region') or '').strip()
            if region and region not in region_suggestions:
                region_suggestions.append(region)
            city = str(item.get('proxy_city') or '').strip()
            if city and city not in city_suggestions:
                city_suggestions.append(city)
            account_id = item.get('id')
            target = target_map.get(int(account_id)) if account_id is not None else None
            runtime_preview = list(item.get('runtime_history_preview') or [])
            primary_runtime = runtime_preview[0] if runtime_preview else {}
            slot_index = (
                target.get('slot_index')
                if target
                else (item.get('current_slot_index') or primary_runtime.get('slot_index'))
            )
            cloud_name = (
                target.get('cloud_name')
                if target
                else str(item.get('current_cloud_name') or primary_runtime.get('cloud_name') or '').strip()
            )
            restore_required = bool(target and target.get('restore_required'))
            blocked_reason = ''
            if target_pending:
                blocked_reason = '账号运行信息正在同步'
            elif not target:
                blocked_reason = '账号运行信息未就绪'
            normalized = dict(item)
            normalized.update(
                {
                    'current_slot_index': slot_index,
                    'current_cloud_name': cloud_name,
                    'current_device_id': (target.get('device_id') if target else None) or item.get('current_device_id') or primary_runtime.get('device_id'),
                    'current_device_name': (target.get('device_name') if target else None) or item.get('current_device_name') or item.get('bound_device_name') or primary_runtime.get('device_name'),
                    'current_device_port': (target.get('api_port') if target else None) or item.get('current_device_port') or primary_runtime.get('device_port'),
                    'current_runtime_ip': (target.get('runtime_ip') if target else None) or item.get('current_runtime_ip') or primary_runtime.get('runtime_ip'),
                    'current_host_ip': (target.get('host_ip') if target else None) or item.get('current_host_ip') or primary_runtime.get('host_ip'),
                    'current_ip': (target.get('current_ip') if target else None) or item.get('current_ip'),
                    'proxy_region': (target.get('proxy_region') if target else None) or item.get('proxy_region'),
                    'proxy_city': (target.get('proxy_city') if target else None) or item.get('proxy_city'),
                    'ip_history': (target.get('ip_history') if target else None) or item.get('ip_history') or [],
                    'canghai_order_id': (target.get('order_id') if target else None),
                    'reference_proxy_order_id': (target.get('reference_proxy_order_id') if target else None) or (target.get('order_id') if target else None),
                    'reference_proxy_ip': (target.get('reference_proxy_ip') if target else None),
                    'reference_proxy_region': (target.get('reference_proxy_region') if target else None),
                    'reference_proxy_city': (target.get('reference_proxy_city') if target else None),
                    'restore_required': restore_required,
                    'backup_archive_path': (target.get('backup_archive_path') if target else None),
                    'nurture_runnable': bool(target),
                    'nurture_blocked_reason': blocked_reason,
                    'nurture_target_pending': target_pending,
                    'nurture_restore_required': restore_required,
                    'nurture_restore_ready': bool(target and target.get('backup_archive_path')),
                    'restore_backup_name': (target.get('backup_archive_name') if target else None),
                    'restore_backup_at': (target.get('backup_created_at') if target else None),
                    'restore_backup_match_reason': (target.get('backup_match_reason') if target else None),
                }
            )
            region = str(normalized.get('proxy_region') or '').strip()
            if region and region not in region_suggestions:
                region_suggestions.append(region)
            city = str(normalized.get('proxy_city') or '').strip()
            if city and city not in city_suggestions:
                city_suggestions.append(city)
            available_accounts.append(normalized)
        defaults = {
            'concurrent': 1,
            'execution_strategy': 'single',
            'duration_minutes': 300.0,
            'mixed_targeted_ratio_percent': None,
            'mixed_home_feed_ratio_percent': 30,
            'random_search_switch_probability_percent': 75,
            'target_notes_per_user': 1,
            'search_max_scrolls': 18,
            'min_dwell_seconds': 5.0,
            'max_dwell_seconds': 12.0,
            'min_note_swipes': 1,
            'max_note_swipes': 4,
            'max_iterations': 5,
            'iteration_gap_seconds': 8.0,
            'max_consecutive_failures': 0,
            'like': True,
            'collect': True,
            'follow_author': True,
            'browse_only': False,
            'browse_entry_mode': 'search',
            'comment_pool': [],
            'max_comments': 10,
            'stop_cloud_after_run': True,
            'require_location_sync': True,
            'proxy_protocol': 'socks5',
            'proxy_type': 2,
            'proxy_warmup_seconds': 3.0,
            'canghaiip_exchange_attempts': 1,
            'proxy_selection_attempts': 1,
            'proxy_speedtest_retry_limit': 1,
            'proxy_retry_only_on_speedtest': True,
            'proxy_selection_retry_delay_seconds': 6.0,
            'proxy_speedtest_settle_seconds': 8.0,
            'proxy_same_ip_retest_attempts': 2,
            'proxy_same_ip_retest_delay_seconds': 5.0,
            'device_ready_timeout_seconds': 240,
            'device_ready_check_interval_seconds': 5.0,
            'device_ready_stable_checks': 1,
            'fingerprint_sync_attempts': 2,
            'fingerprint_sync_retry_delay_seconds': 2.5,
            'continue_on_fingerprint_sync_error': True,
            'proxy_bandwidth_priority': [300, 200, 100],
            'fallback_target_region': region_suggestions[:6] or ['江苏省'],
            'search_tasks': [],
            'random_search_keywords': [],
            'priority_blogger_whitelist': get_priority_blogger_whitelist(),
            'target_note_urls': [],
            'target_note_specs': [],
            'target_note_source': 'note_link',
            'restore_slot_keys': [],
            'restore_slot_indexes': [],
            'comment_generation_mode': 'ai_from_note',
            'comment_style': 'natural',
            'interaction_randomized': True,
            'like_probability_percent': None,
            'collect_probability_percent': None,
            'comment_probability_percent': None,
            'follow_probability_percent': None,
        }
        for item in available_accounts:
            if item.get('nurture_target_pending'):
                item['nurture_warning_reasons'] = ['账号运行信息正在后台同步']
                item['nurture_warning_count'] = 1
                continue
            warning_reasons = service._collect_target_warnings(item, defaults)
            blocker_reasons = service._collect_target_blockers(item, defaults)
            if blocker_reasons:
                item['nurture_runnable'] = False
                item['nurture_blocked_reason'] = '、'.join(blocker_reasons)
            item['nurture_warning_reasons'] = warning_reasons
            item['nurture_warning_count'] = len(warning_reasons)
        if include_restore_slots and not restore_slots and not available_accounts:
            _append_status_message(status_messages, '可用运行位置暂未完成探测，提交后后台会重新确认')
        slot_bindings = [
            {
                'key': service._restore_slot_key(slot),
                'slot': int(service._slot_global_index(slot) or slot.get('index_num') or 0),
                'local_index': int(service._slot_runtime_local_index(slot) or slot.get('index_num') or 0),
                'order_id': int(service._slot_binding_order_id(slot) or 0),
                'cloud_name': str(((slot.get('active_cloud') or {}).get('cloud_name')) or ((slot.get('binding') or {}).get('device_name')) or '').strip(),
                'host_ip': str(slot.get('host_ip') or ((slot.get('binding') or {}).get('host_ip')) or '').strip(),
                'host_api_url': str(((slot.get('binding') or {}).get('host_api_url')) or service._build_host_api_url(slot.get('host_ip') or ((slot.get('binding') or {}).get('host_ip'))) or '').rstrip('/'),
                'runtime_ip': str(((slot.get('active_cloud') or {}).get('runtime_ip')) or ((slot.get('active_cloud') or {}).get('ip')) or '').strip(),
                'status': str(((slot.get('active_cloud') or {}).get('status')) or '').strip(),
                'is_running': bool((slot.get('active_cloud') or {}).get('is_running')),
                'source': (slot.get('binding') or {}).get('source'),
            }
            for slot in restore_slots
            if service._slot_binding_order_id(slot)
        ]
        try:
            await db.rollback()
        except Exception:
            pass
        return {
            'success': True,
            'data': {
                'accounts': available_accounts,
                'recent_batches': recent['items'],
                'recent_total': recent['total'],
                'defaults': defaults,
                'flow_steps': flow_steps,
                'region_suggestions': region_suggestions,
                'city_suggestions': city_suggestions,
                'slot_bindings': slot_bindings,
                'restore_slot_count': len(slot_bindings),
                'full_machine_backup_total': full_machine_backup_total,
                'full_machine_backup_matched_account_count': full_machine_backup_matched_account_count,
                'full_machine_backup_status': full_machine_backup_status,
                'status_messages': status_messages,
            },
        }
    except Exception as exc:
        with contextlib.suppress(Exception):
            await db.rollback()
        logger.exception('养号工作台初始化失败: {}', exc)
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        await service.close()


@router.post('/comment-preview')
async def preview_nurturing_comments(request: NurtureCommentPreviewRequest):
    mode = str(request.comment_generation_mode or 'ai_from_note').strip().lower()
    max_comments = max(1, min(int(request.max_comments or 3), 10))
    manual_comments = _unique_text_items(request.comment_pool, limit=max_comments)
    urls = _unique_text_items(
        [
            *(request.target_note_urls or []),
            *ContentReferenceService.extract_xhs_urls(request.target_notes_text or ''),
        ],
        limit=50,
    )
    specs_by_url: dict[str, dict[str, Any]] = {}
    for spec in request.target_note_specs or []:
        if not isinstance(spec, dict):
            continue
        for spec_url in _preview_spec_urls(spec):
            specs_by_url.setdefault(spec_url, spec)
            stripped_url = _strip_url_query(spec_url)
            if stripped_url:
                specs_by_url.setdefault(stripped_url, spec)
    share_fallbacks_by_url = BatchNurtureService._target_note_share_fallbacks(
        {
            'target_notes_text': request.target_notes_text or '',
            'target_note_urls': request.target_note_urls or [],
        }
    )

    if mode == 'off':
        return {
            'success': True,
            'data': {
                'mode': 'off',
                'items': [],
                'comments': [],
                'message': '评论已关闭',
            },
        }

    if mode == 'manual_pool':
        return {
            'success': True,
            'data': {
                'mode': mode,
                'items': [
                    {
                        'display_label': '手动评论池',
                        'comments': manual_comments,
                        'source': 'manual_pool',
                    }
                ] if manual_comments else [],
                'comments': manual_comments,
                'message': '已读取手动评论池',
            },
        }

    if not urls:
        raise HTTPException(status_code=400, detail='请先粘贴目标笔记链接')

    entries: List[dict[str, Any]] = []
    for index, url in enumerate(urls, start=1):
        spec = specs_by_url.get(url) or specs_by_url.get(_strip_url_query(url)) or {}
        share_fallback = (
            share_fallbacks_by_url.get(url)
            or share_fallbacks_by_url.get(_strip_url_query(url))
            or {}
        )
        if share_fallback:
            spec = dict(spec)
            note_id = str(spec.get('note_id') or spec.get('source_note_id') or ContentReferenceService._guess_note_id(url) or '').strip()
            share_title = str(share_fallback.get('title') or '').strip()
            current_title = str(spec.get('title') or spec.get('display_label') or '').strip()
            if share_title and (
                not current_title
                or current_title == share_title
                or ContentAIService._is_placeholder_note_title(current_title, note_id)
            ):
                spec['title'] = current_title or share_title
                spec['title_source'] = 'pasted_share_text'
                source_meta = spec.get('source_meta') if isinstance(spec.get('source_meta'), dict) else {}
                spec['source_meta'] = {**source_meta, 'title_source': 'pasted_share_text'}
            if share_fallback.get('author_name') and not str(spec.get('author_name') or '').strip():
                spec['author_name'] = share_fallback.get('author_name')
        payload = _preview_payload_from_spec(url, spec)
        if payload is None:
            payload = await _await_with_timeout(
                ContentReferenceService.load_reference_payload(url),
                timeout=3.0,
                fallback=_comment_preview_error_payload(url, '预览抓取超时，未拿到笔记标题和正文'),
            )
        note_title, note_body_text = _note_context_for_comment_preview(payload)
        note = {
            'source_url': payload.get('source_url') or url,
            'source_note_id': payload.get('source_note_id') or '',
            'title': note_title,
            'body_text': note_body_text,
            'author_name': payload.get('author_name') or '',
            'author_id': payload.get('author_id') or '',
            'author_red_id': payload.get('author_red_id') or '',
            'tags': payload.get('tags') or [],
            'comment_preview': payload.get('comment_preview') or [],
            'source_meta': payload.get('source_meta') or {},
        }
        entries.append({
            'index': index,
            'url': url,
            'payload': payload,
            'note': note,
            'provided_comments': [] if mode == 'ai_from_note' else _preview_spec_comments(spec, limit=max_comments),
        })

    comment_candidate_count = min(max(max_comments + 4, 5), 8)
    comment_results = await asyncio.gather(
        *(
            asyncio.sleep(
                0,
                result={
                    'comments': entry['provided_comments'],
                    'provider_status': 'provided_comment_pool',
                    'source': 'provided_comment_pool',
                },
            )
            if entry.get('provided_comments')
            else _generate_preview_comment_result(
                entry['note'],
                style=request.comment_style,
                count=comment_candidate_count,
            )
            for entry in entries
        )
    )

    items: List[dict[str, Any]] = []
    all_comments: List[str] = []
    for entry, comment_result in zip(entries, comment_results):
        payload = entry['payload']
        comments: List[str] = []
        raw_comments = _unique_text_items(comment_result.get('comments') or [], limit=comment_candidate_count)
        for comment in raw_comments:
            is_provided_pool = comment_result.get('source') == 'provided_comment_pool'
            if is_provided_pool or comment not in all_comments:
                comments.append(comment)
                if comment not in all_comments:
                    all_comments.append(comment)
            if len(comments) >= max_comments:
                break
        if not comments and raw_comments:
            comments.append(raw_comments[0])
        index = int(entry['index'])
        url = str(entry['url'] or '')
        items.append(
            {
                'display_label': str(payload.get('title') or f'目标笔记 {index}').strip(),
                'note_url': payload.get('source_url') or url,
                'note_id': payload.get('source_note_id') or '',
                'title': payload.get('title') or '',
                'author_name': payload.get('author_name') or '',
                'author_id': payload.get('author_id') or '',
                'author_red_id': payload.get('author_red_id') or '',
                'author_avatar_url': payload.get('author_avatar_url') or '',
                'fetch_status': payload.get('fetch_status') or 'unknown',
                'fetch_error': payload.get('fetch_error'),
                'provider_status': comment_result.get('provider_status'),
                'source': comment_result.get('source'),
                'comments': comments,
            }
        )

    return {
        'success': True,
        'data': {
            'mode': mode,
            'items': items,
            'comments': _unique_text_items(all_comments, limit=max_comments * max(1, len(items))),
            'message': _comment_preview_message(items),
        },
    }


@router.get('/settings')
async def get_nurturing_settings():
    settings = load_xhs_nurture_settings()
    return {
        'success': True,
        'data': settings,
    }


@router.post('/settings')
async def update_nurturing_settings(request: NurtureSettingsRequest):
    try:
        settings = save_xhs_nurture_settings(request.model_dump())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        'success': True,
        'message': '养号博主白名单已保存',
        'data': settings,
    }


@router.post('/settings/priority-bloggers/merge')
async def merge_nurturing_priority_bloggers(request: NurturePriorityBloggerMergeRequest):
    try:
        result = merge_priority_blogger_profiles(request.bloggers)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        'success': True,
        'message': '博主已合并到默认养号白名单',
        'data': result,
    }


@router.post('/settings/priority-bloggers/resolve')
async def resolve_nurturing_priority_bloggers(request: NurturePriorityBloggerResolveRequest):
    result = await SpiderXHSGateway.resolve_blogger_profiles(bloggers=request.bloggers)
    return {
        'success': True,
        'message': '博主资料补全完成',
        'data': result,
    }


@router.post('/batches')
async def create_nurturing_batch(
    request: NurtureBatchRequest,
    db: AsyncSession = Depends(get_db),
):
    service = BatchNurtureService(db)
    try:
        if not request.account_ids:
            raise HTTPException(status_code=400, detail='请至少选择一个账号')
        payload = request.model_dump()
        fields = getattr(request, 'model_fields_set', None)
        if fields is None:
            fields = getattr(request, '__fields_set__', set())
        execution_strategy = str(payload.get('execution_strategy') or 'single').strip()
        home_feed_mode = bool(payload.get('browse_only')) and str(payload.get('browse_entry_mode') or '').strip() == 'home_feed'
        if execution_strategy == 'single' and not home_feed_mode:
            if 'duration_minutes' not in fields:
                payload['duration_minutes'] = 300.0
            if 'max_iterations' not in fields:
                payload['max_iterations'] = 9999
        tracking_summary = await ensure_target_note_links_tracked(
            db,
            payload,
            source_label='养号目标笔记',
        )
        _ensure_target_links_have_keywords(payload)
        _ensure_ai_comments_confirmed(payload)
        task_info = await service.create_batch_task(request.account_ids, payload, created_by='nurturing_center')
        task_info['tracking_import'] = tracking_summary
        BatchNurtureService.schedule_batch_runner(task_info['batch_id'], task_info.get('run_config') or payload)
        return {
            'success': True,
            'message': '批量养号任务已创建并开始排队',
            'data': task_info,
        }
    except HTTPException:
        raise
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        await service.close()


@router.get('/batches')
async def list_nurturing_batches(
    limit: int = Query(default=20, ge=1, le=100),
    offset: int = Query(default=0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    service = BatchNurtureService(db)
    try:
        payload = await service.list_batch_tasks(limit=limit, offset=offset)
        return {
            'success': True,
            'data': payload['items'],
            'pagination': {
                'limit': limit,
                'offset': offset,
                'total': payload['total'],
            },
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        await service.close()


@router.get('/batches/{batch_id}')
async def get_nurturing_batch_status(batch_id: str, db: AsyncSession = Depends(get_db)):
    service = BatchNurtureService(db)
    try:
        payload = await service.get_batch_task_status(batch_id)
        if not payload:
            raise HTTPException(status_code=404, detail='养号批次不存在')
        return {'success': True, 'data': payload}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        await service.close()


@router.get('/batches/{batch_id}/details')
async def get_nurturing_batch_details(batch_id: str, db: AsyncSession = Depends(get_db)):
    service = BatchNurtureService(db)
    try:
        payload = await service.get_batch_details(batch_id)
        return {'success': True, 'data': payload}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        await service.close()


@router.get('/batches/{batch_id}/details/{account_id}/steps')
async def get_nurturing_account_steps(batch_id: str, account_id: int, db: AsyncSession = Depends(get_db)):
    service = BatchNurtureService(db)
    try:
        payload = await service.get_account_steps(batch_id, account_id)
        return {'success': True, 'data': payload}
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        await service.close()


@router.delete('/batches/{batch_id}')
async def cancel_nurturing_batch(batch_id: str, db: AsyncSession = Depends(get_db)):
    try:
        stop_requested = BatchNurtureService.request_cancel(batch_id)
        active_worker = BatchNurtureService._has_active_worker(batch_id)
        if active_worker:
            # 运行中的 to_thread 只能协作停止。线程退出前不得写入终态
            # cancelled，否则坑位对账会过早清除设备任务标记。
            await db.execute(
                text(
                    """
                    UPDATE batch_tasks
                    SET summary = :summary, updated_at = CURRENT_TIMESTAMP
                    WHERE batch_id = :batch_id
                      AND task_type = 'nurture'
                      AND status IN ('pending', 'running')
                    """
                ),
                {
                    'batch_id': batch_id,
                    'summary': '取消请求已发送，等待当前设备步骤安全结束',
                },
            )
            response_status = 'cancelling'
        else:
            # 没有活动 runner/账号 worker 时可直接落终态。
            await db.execute(
                text(
                    """
                    UPDATE batch_tasks
                    SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP
                    WHERE batch_id = :batch_id
                      AND task_type = 'nurture'
                      AND status IN ('pending', 'running')
                    """
                ),
                {'batch_id': batch_id},
            )
            response_status = 'cancelled'
        await db.commit()
        return {
            'success': True,
            'message': (
                '取消请求已发送，等待当前步骤安全结束'
                if active_worker
                else '养号批次已取消'
            ),
            'data': {
                'batch_id': batch_id,
                'stop_requested': bool(stop_requested or active_worker),
                'status': response_status,
            },
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
