from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.services.account_overview_service import AccountOverviewService
from app.services.batch_nurture_service import BatchNurtureService, run_batch_nurture_task
from app.services.xhs_slot_proxy_binding_service import XHSSlotProxyBindingService

router = APIRouter()


class NurtureSearchTaskRequest(BaseModel):
    keyword: Optional[str] = Field(default=None, description='搜索关键词')
    target_users: List[str] = Field(default_factory=list, description='目标用户列表')
    note_title_keywords: List[str] = Field(default_factory=list, description='标题关键词列表')


class NurtureBatchRequest(BaseModel):
    account_ids: List[int] = Field(default_factory=list, description='要批量养号的账号 ID 列表')
    concurrent: int = Field(default=2, ge=1, le=7, description='并发数（同槽位仍会串行）')
    search_tasks: List[NurtureSearchTaskRequest] = Field(default_factory=list, description='搜索词任务')
    search_task_text: Optional[str] = Field(default=None, description='批量搜索任务文本，可按行粘贴“关键词|博主|标题关键词”')
    random_search_keywords: List[str] = Field(default_factory=list, description='随机搜索词池，仅用于随机搜索阶段')
    keyword: Optional[str] = Field(default=None, description='兼容单组搜索词')
    target_users: List[str] = Field(default_factory=list, description='兼容单组目标用户')
    note_title_keywords: List[str] = Field(default_factory=list, description='兼容单组标题关键词')
    duration_minutes: float = Field(default=18.0, ge=1.0, le=180.0)
    mixed_targeted_ratio_percent: Optional[int] = Field(default=None, ge=0, le=100, description='混合模式下指定阶段占比，留空按系统自动')
    mixed_home_feed_ratio_percent: Optional[int] = Field(default=62, ge=0, le=100, description='随机时间里主页信息流占比')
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
    browse_only: bool = Field(default=False, description='只浏览不点赞/收藏/评论，适合随机养号')
    browse_entry_mode: str = Field(default='search', description='随机养号入口：search=搜索流，home_feed=主页信息流')
    comment_pool: List[str] = Field(default_factory=list, description='评论文案池，仅对命中的目标作者笔记生效')
    max_comments: Optional[int] = Field(default=None, ge=0, le=20)
    stop_cloud_after_run: bool = Field(default=True)
    require_location_sync: bool = Field(default=True)
    proxy_provider: str = Field(default='benfuip', description='代理提供方')
    proxy_protocol: str = Field(default='socks5')
    proxy_type: int = Field(default=2)
    proxy_warmup_seconds: float = Field(default=3.0, ge=0.0, le=30.0)
    benfuip_api_base_url: Optional[str] = Field(default=None, description='奔富代理 API base URL')
    benfuip_userid: Optional[str] = Field(default=None, description='奔富代理 userid')
    benfuip_apikey: Optional[str] = Field(default=None, description='奔富代理 apikey')
    benfuip_proxy_type: str = Field(default='socks5', description='奔富代理类型')
    benfuip_ipids: List[str] = Field(default_factory=list, description='奔富线路 ipid 列表；留空时自动读取当前全部线路')
    benfuip_live_exchange: bool = Field(default=False, description='是否先对奔富线路换线')
    benfuip_change_cityid: Optional[int] = Field(default=None, description='奔富换线目标 cityid')
    canghaiip_exchange_attempts: int = Field(default=1, ge=1, le=5)
    proxy_selection_attempts: int = Field(default=1, ge=1, le=5)
    proxy_speedtest_retry_limit: int = Field(default=1, ge=0, le=3)
    proxy_retry_only_on_speedtest: bool = Field(default=True)
    proxy_selection_retry_delay_seconds: float = Field(default=6.0, ge=1.0, le=30.0)
    proxy_speedtest_settle_seconds: float = Field(default=8.0, ge=0.0, le=30.0)
    proxy_same_ip_retest_attempts: int = Field(default=2, ge=0, le=5)
    proxy_same_ip_retest_delay_seconds: float = Field(default=5.0, ge=0.0, le=30.0)
    device_ready_timeout_seconds: int = Field(default=240, ge=60, le=600)
    device_ready_check_interval_seconds: float = Field(default=5.0, ge=1.0, le=30.0)
    device_ready_stable_checks: int = Field(default=1, ge=1, le=5)
    fingerprint_sync_attempts: int = Field(default=2, ge=1, le=4)
    fingerprint_sync_retry_delay_seconds: float = Field(default=2.5, ge=0.0, le=15.0)
    continue_on_fingerprint_sync_error: bool = Field(default=True)
    proxy_bandwidth_priority: List[int] = Field(default_factory=lambda: [300, 200, 100])
    fallback_target_region: List[str] = Field(default_factory=list, description='账号缺少历史省份时的兜底省份列表')


@router.get('/bootstrap')
async def get_nurturing_bootstrap(db: AsyncSession = Depends(get_db)):
    service = BatchNurtureService(db)
    try:
        overview = await AccountOverviewService.get_overview(db, limit=10000)
        recent = await service.list_batch_tasks(limit=12, offset=0)
        flow_steps = service.get_flow_steps()
        region_suggestions: List[str] = []
        city_suggestions: List[str] = []
        overview_accounts = overview.get('accounts') or []
        target_map = {
            int(item['account_id']): item
            for item in await service._load_account_targets([entry.get('id') for entry in overview_accounts if entry.get('id') is not None])
        }
        slot_indexes = sorted(
            {
                int(slot_index)
                for slot_index in (
                    (
                        item.get('current_slot_index')
                        or (((item.get('runtime_history_preview') or [{}])[0] or {}).get('slot_index'))
                    )
                    for item in overview_accounts
                )
                if slot_index not in (None, '')
            }
        )
        slot_binding_map = await XHSSlotProxyBindingService.resolve_slot_order_bindings(slot_indexes)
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
            slot_binding = (
                slot_binding_map.get(int(slot_index))
                if slot_index not in (None, '')
                else None
            )
            cloud_name = (
                target.get('cloud_name')
                if target
                else str(item.get('current_cloud_name') or primary_runtime.get('cloud_name') or '').strip()
            )
            blocked_reason = ''
            if not target:
                if slot_index in (None, ''):
                    blocked_reason = '未绑定坑位'
                elif not cloud_name:
                    blocked_reason = '坑位下没有可用云机'
                elif not slot_binding or slot_binding.get('order_id') in (None, ''):
                    blocked_reason = '坑位未绑定可用代理'
                else:
                    blocked_reason = '当前缺少可执行环境'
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
                    'canghai_order_id': (target.get('order_id') if target else None) or (slot_binding.get('order_id') if slot_binding else None),
                    'nurture_runnable': bool(target),
                    'nurture_blocked_reason': blocked_reason,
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
            'concurrent': 2,
            'duration_minutes': 18.0,
            'mixed_targeted_ratio_percent': None,
            'mixed_home_feed_ratio_percent': 62,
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
            'browse_only': False,
            'browse_entry_mode': 'search',
            'comment_pool': [],
            'max_comments': None,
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
        }
        for item in available_accounts:
            warning_reasons = service._collect_target_warnings(item, defaults)
            item['nurture_warning_reasons'] = warning_reasons
            item['nurture_warning_count'] = len(warning_reasons)
        slot_bindings = [
            {
                'slot': int(slot_index),
                'order_id': int(binding['order_id']),
                'source': binding.get('source'),
            }
            for slot_index, binding in sorted(slot_binding_map.items())
            if binding.get('order_id') not in (None, '')
        ]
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
            },
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
    finally:
        await service.close()


@router.post('/batches')
async def create_nurturing_batch(
    request: NurtureBatchRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
):
    service = BatchNurtureService(db)
    try:
        if not request.account_ids:
            raise HTTPException(status_code=400, detail='请至少选择一个账号')
        task_info = await service.create_batch_task(request.account_ids, request.model_dump(), created_by='nurturing_center')
        background_tasks.add_task(run_batch_nurture_task, task_info['batch_id'], request.model_dump())
        return {
            'success': True,
            'message': '批量养号任务已创建',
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
        await db.execute(
            text(
                """
                UPDATE batch_tasks
                SET status = 'cancelled', updated_at = CURRENT_TIMESTAMP
                WHERE batch_id = :batch_id AND task_type = 'nurture' AND status IN ('pending', 'running')
                """
            ),
            {'batch_id': batch_id},
        )
        await db.commit()
        return {
            'success': True,
            'message': '养号批次已暂停/停止',
            'data': {
                'batch_id': batch_id,
                'stop_requested': stop_requested,
            },
        }
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))
