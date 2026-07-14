from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession
from typing import List, Optional

from app.database import get_db
from app.schemas.account import (
    AccountCreate,
    AccountOverviewResponse,
    AccountRuntimeBindingListResponse,
    AccountPublishedNoteRecoveryResponse,
    AccountResponse,
    AccountListResponse,
    AccountLoginRequest,
    PublishNoteRequest,
    InteractionRequest,
    AccountUpdate,
)
from app.services.account_manager import AccountManager
from app.services.account_binding_service import AccountBindingService
from app.services.account_overview_service import AccountOverviewService
from app.services.xhs_account_profile_sync import XHSAccountProfileSyncService
from app.services.xhs_published_note_recovery import XHSPublishedNoteRecoveryService
from app.models.account import AccountStatus

router = APIRouter()


@router.post("/sync/profiles")
async def sync_account_profiles(
    device_id: Optional[int] = None,
):
    """手动触发账号资料自动同步"""
    return await XHSAccountProfileSyncService.run_sync(device_id=device_id)


@router.post("/sync/runtime-bindings")
async def sync_account_runtime_bindings(
    refresh_topology: bool = True,
    db: AsyncSession = Depends(get_db),
):
    return await AccountBindingService.sync_account_runtime_state(
        db,
        refresh_topology=refresh_topology,
    )


@router.post("/reconcile-inventory")
async def reconcile_account_inventory(
    device_id: Optional[int] = None,
    db: AsyncSession = Depends(get_db),
):
    """按当前云机实际资料纠正账号，并清理疑似幽灵账号。"""
    sync_result = await XHSAccountProfileSyncService.run_sync(device_id=device_id)
    cleanup_result = await AccountManager.cleanup_probable_ghost_accounts(db, device_id=device_id)
    binding_result = await AccountBindingService.sync_account_runtime_state(
        db,
        refresh_topology=True,
    )
    return {
        "success": bool(sync_result.get("success")) or bool(cleanup_result.get("deleted_count")),
        "message": (
            f"已纠正云机账号资料；删除 {cleanup_result.get('deleted_count', 0)} 个幽灵账号，"
            f"清空 {len(cleanup_result.get('cleared_device_ids', []))} 台设备错误绑定"
        ),
        "sync": sync_result,
        "cleanup": cleanup_result,
        "bindings": binding_result,
    }


@router.post("/", response_model=AccountResponse, status_code=status.HTTP_201_CREATED)
async def create_account(
    account: AccountCreate,
    db: AsyncSession = Depends(get_db)
):
    """创建账号"""
    # 检查手机号是否已存在
    existing_account = await AccountManager.get_account_by_phone(db, account.phone)
    if existing_account:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"手机号 {account.phone} 已存在"
        )

    account_data = account.model_dump()
    new_account = await AccountManager.create_account(db, account_data)
    return await AccountManager.enrich_account(db, new_account)


@router.get("/", response_model=AccountListResponse)
async def list_accounts(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=5000),
    status: Optional[AccountStatus] = None,
    device_id: Optional[int] = None,
    include_hidden_accounts: bool = False,
    db: AsyncSession = Depends(get_db)
):
    """获取账号列表"""
    await XHSAccountProfileSyncService.schedule_auto_discovery(device_id=device_id)
    accounts = await AccountManager.list_accounts(
        db,
        skip=skip,
        limit=limit,
        status=status,
        device_id=device_id,
        user_visible_only=not include_hidden_accounts,
    )
    enriched_accounts = await AccountManager.enrich_accounts(db, accounts)
    if not include_hidden_accounts:
        enriched_accounts = AccountManager.filter_user_visible_accounts(enriched_accounts)

    # 获取总数
    all_accounts = await AccountManager.list_accounts(
        db,
        skip=0,
        limit=10000,
        user_visible_only=not include_hidden_accounts,
    )
    all_enriched_accounts = await AccountManager.enrich_accounts(db, all_accounts)
    if not include_hidden_accounts:
        all_enriched_accounts = AccountManager.filter_user_visible_accounts(all_enriched_accounts)

    return {
        "total": len(all_enriched_accounts),
        "accounts": enriched_accounts
    }


@router.get("/overview", response_model=AccountOverviewResponse)
async def get_account_overview(
    search: Optional[str] = None,
    running_only: bool = False,
    limit: int = Query(default=2000, ge=1, le=5000),
    include_hidden_accounts: bool = False,
    db: AsyncSession = Depends(get_db),
):
    """获取账号总览，聚合当前状态、历史名称、历史IP与运行上下文。"""
    await XHSAccountProfileSyncService.schedule_auto_discovery()
    return await AccountOverviewService.get_overview(
        db,
        search=search,
        running_only=running_only,
        limit=limit,
        include_hidden_accounts=include_hidden_accounts,
    )


@router.get("/{account_id}", response_model=AccountResponse)
async def get_account(
    account_id: int,
    db: AsyncSession = Depends(get_db)
):
    """获取账号详情"""
    account = await AccountManager.get_account(db, account_id)
    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"账号 {account_id} 不存在"
        )
    return await AccountManager.enrich_account(db, account)


@router.get("/{account_id}/published-notes/recovery", response_model=AccountPublishedNoteRecoveryResponse)
async def get_account_published_note_recovery(
    account_id: int,
    db: AsyncSession = Depends(get_db),
):
    """离线优先恢复当前账号的已发布笔记线索。"""
    account = await AccountManager.get_account(db, account_id)
    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"账号 {account_id} 不存在"
        )

    try:
        return await XHSPublishedNoteRecoveryService.recover_account(db, account_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"离线恢复已发笔记失败: {exc}",
        ) from exc


@router.get("/{account_id}/runtime-history", response_model=AccountRuntimeBindingListResponse)
async def get_account_runtime_history(
    account_id: int,
    db: AsyncSession = Depends(get_db),
):
    account = await AccountManager.get_account(db, account_id)
    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"账号 {account_id} 不存在"
        )

    bindings = await AccountBindingService.get_account_runtime_history(db, account_id)
    return {
        "total": len(bindings),
        "bindings": bindings,
    }


@router.put("/{account_id}", response_model=AccountResponse)
async def update_account(
    account_id: int,
    account_update: AccountUpdate,
    db: AsyncSession = Depends(get_db)
):
    """更新账号"""
    account_data = account_update.model_dump(exclude_unset=True)
    updated_account = await AccountManager.update_account(db, account_id, account_data)

    if not updated_account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"账号 {account_id} 不存在"
        )

    return await AccountManager.enrich_account(db, updated_account)


@router.delete("/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_account(
    account_id: int,
    db: AsyncSession = Depends(get_db)
):
    """删除账号"""
    success = await AccountManager.delete_account(db, account_id)
    if not success:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"账号 {account_id} 不存在"
        )


@router.post("/{account_id}/login")
async def login_account(
    account_id: int,
    login_request: AccountLoginRequest,
    db: AsyncSession = Depends(get_db)
):
    """账号登录"""
    account = await AccountManager.get_account(db, account_id)
    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"账号 {account_id} 不存在"
        )

    # 提交登录任务到Celery
    from app.tasks.xiaohongshu_tasks import login_xiaohongshu_account
    task = login_xiaohongshu_account.delay(
        account_id=account_id,
        phone=login_request.phone,
        verification_code=login_request.verification_code
    )

    return {
        "task_id": task.id,
        "message": "登录任务已提交",
        "account_id": account_id
    }


@router.post("/{account_id}/publish-note")
async def publish_note(
    account_id: int,
    note_request: PublishNoteRequest,
    db: AsyncSession = Depends(get_db)
):
    """发布笔记"""
    account = await AccountManager.get_account(db, account_id)
    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"账号 {account_id} 不存在"
        )

    # 提交发布任务到Celery
    from app.tasks.xiaohongshu_tasks import publish_xiaohongshu_note
    task = publish_xiaohongshu_note.delay(
        account_id=account_id,
        title=note_request.title,
        content=note_request.content,
        images=note_request.images,
        tags=note_request.tags
    )

    return {
        "task_id": task.id,
        "message": "发布任务已提交",
        "account_id": account_id
    }


@router.post("/{account_id}/like")
async def like_note(
    account_id: int,
    interaction: InteractionRequest,
    db: AsyncSession = Depends(get_db)
):
    """点赞笔记"""
    account = await AccountManager.get_account(db, account_id)
    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"账号 {account_id} 不存在"
        )

    if not interaction.note_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="note_url 不能为空"
        )

    # 提交点赞任务到Celery
    from app.tasks.xiaohongshu_tasks import like_xiaohongshu_note
    task = like_xiaohongshu_note.delay(
        account_id=account_id,
        note_url=interaction.note_url
    )

    return {
        "task_id": task.id,
        "message": "点赞任务已提交",
        "account_id": account_id
    }


@router.post("/{account_id}/comment")
async def comment_note(
    account_id: int,
    interaction: InteractionRequest,
    db: AsyncSession = Depends(get_db)
):
    """评论笔记"""
    account = await AccountManager.get_account(db, account_id)
    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"账号 {account_id} 不存在"
        )

    if not interaction.note_url or not interaction.comment:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="note_url 和 comment 不能为空"
        )

    # 提交评论任务到Celery
    from app.tasks.xiaohongshu_tasks import comment_xiaohongshu_note
    task = comment_xiaohongshu_note.delay(
        account_id=account_id,
        note_url=interaction.note_url,
        comment=interaction.comment
    )

    return {
        "task_id": task.id,
        "message": "评论任务已提交",
        "account_id": account_id
    }


@router.post("/{account_id}/follow")
async def follow_user(
    account_id: int,
    interaction: InteractionRequest,
    db: AsyncSession = Depends(get_db)
):
    """关注用户"""
    account = await AccountManager.get_account(db, account_id)
    if not account:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"账号 {account_id} 不存在"
        )

    if not interaction.user_url:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="user_url 不能为空"
        )

    # 提交关注任务到Celery
    from app.tasks.xiaohongshu_tasks import follow_xiaohongshu_user
    task = follow_xiaohongshu_user.delay(
        account_id=account_id,
        user_url=interaction.user_url
    )

    return {
        "task_id": task.id,
        "message": "关注任务已提交",
        "account_id": account_id
    }


@router.post("/batch/import")
async def batch_import_accounts(
    accounts: List[AccountCreate],
    db: AsyncSession = Depends(get_db)
):
    """批量导入账号"""
    results = []
    for account_data in accounts:
        try:
            # 检查是否已存在
            existing = await AccountManager.get_account_by_phone(db, account_data.phone)
            if existing:
                results.append({
                    "phone": account_data.phone,
                    "success": False,
                    "message": "账号已存在"
                })
                continue

            # 创建账号
            new_account = await AccountManager.create_account(db, account_data.model_dump())
            results.append({
                "phone": account_data.phone,
                "success": True,
                "account_id": new_account.id
            })
        except Exception as e:
            results.append({
                "phone": account_data.phone,
                "success": False,
                "message": str(e)
            })

    success_count = sum(1 for r in results if r["success"])
    return {
        "total": len(accounts),
        "success": success_count,
        "failed": len(accounts) - success_count,
        "results": results
    }
