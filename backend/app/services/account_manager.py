"""
账号管理服务
"""
import json
import re
from pathlib import Path
from typing import List, Optional, Dict, Any
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import and_, case, delete, not_, or_, select
from datetime import datetime, timezone
from loguru import logger

from app.models.account import Account, AccountStatus
from app.models.account_profile_observation import AccountProfileObservation
from app.models.account_runtime_binding import AccountRuntimeBinding
from app.models.cloud_instance import CloudInstance
from app.models.device import Device
from app.models.message_center import XHSConversation, XHSMessage
from app.models.slot import Slot
from app.services.account_profile_observation_service import AccountProfileObservationService
from app.utils.security import hash_password

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUN_LOGS_ROOT = (PROJECT_ROOT / "run-logs").resolve()


class AccountManager:
    """账号管理服务"""

    @staticmethod
    def _clean_text(value: Any) -> Optional[str]:
        text = str(value or "").strip()
        return text or None

    @staticmethod
    def _normalize_tags(value: Any) -> list[str]:
        if value in (None, ""):
            return []

        if isinstance(value, list):
            return value

        if isinstance(value, str):
            try:
                parsed = json.loads(value)
                if isinstance(parsed, list):
                    return parsed
            except Exception:
                pass

            return [item.strip() for item in value.split(",") if item.strip()]

        return []

    @staticmethod
    def _prepare_account_payload(account_data: Dict[str, Any]) -> Dict[str, Any]:
        payload = dict(account_data)
        if "tags" in payload:
            payload["tags"] = AccountManager._normalize_tags(payload.get("tags"))

        if payload.get("nickname") and not payload.get("display_name"):
            payload["display_name"] = payload["nickname"]

        return payload

    @staticmethod
    def _is_invalid_avatar_reference(value: Any) -> bool:
        text = str(value or "").strip().lower()
        if not text:
            return False
        return (
            "/avatar-candidates/" in text
            or "www.xiaohongshu.com/fe/" in text
            or "ci.xiaohongshu.com/homefeed/category/" in text
        )

    @staticmethod
    def _is_placeholder_phone(value: Any) -> bool:
        text = str(value or "").strip()
        return bool(text) and text.startswith("xa") and len(text) <= 20

    @classmethod
    def _has_non_placeholder_phone(cls, value: Any) -> bool:
        text = cls._clean_text(value)
        return bool(text) and not cls._is_placeholder_phone(text)

    @staticmethod
    def _local_asset_to_public_url(local_path: Optional[str]) -> Optional[str]:
        if not local_path:
            return None
        try:
            resolved = Path(local_path).resolve()
            if resolved == RUN_LOGS_ROOT or RUN_LOGS_ROOT in resolved.parents:
                relative = resolved.relative_to(RUN_LOGS_ROOT).as_posix()
                return f"/message-assets/{relative}"
        except Exception:
            return None
        return None

    @classmethod
    def _normalize_avatar_fields(
        cls,
        avatar_url: Optional[str],
        avatar_local_path: Optional[str],
    ) -> tuple[Optional[str], Optional[str]]:
        clean_url = str(avatar_url or "").strip() or None
        clean_local_path = str(avatar_local_path or "").strip() or None

        if cls._is_invalid_avatar_reference(clean_url):
            clean_url = None
        if cls._is_invalid_avatar_reference(clean_local_path):
            clean_local_path = None

        if clean_local_path:
            public_local_url = cls._local_asset_to_public_url(clean_local_path)
            if public_local_url:
                clean_url = public_local_url

        return clean_url, clean_local_path

    @staticmethod
    def _serialize_account(
        account: Account,
        device: Optional[Device] = None,
        *,
        slot: Optional[Slot] = None,
        cloud_instance: Optional[CloudInstance] = None,
        runtime_binding: Optional[AccountRuntimeBinding] = None,
    ) -> Dict[str, Any]:
        avatar_url, avatar_local_path = AccountManager._normalize_avatar_fields(
            getattr(account, "avatar_url", None),
            getattr(account, "avatar_local_path", None),
        )
        visible_phone = "" if AccountManager._is_placeholder_phone(getattr(account, "phone", None)) else account.phone
        return {
            "id": account.id,
            "phone": visible_phone,
            "nickname": account.nickname,
            "display_name": account.display_name or account.nickname,
            "xhs_user_id": account.xhs_user_id,
            "avatar_url": avatar_url,
            "avatar_local_path": avatar_local_path,
            "profile_synced_at": getattr(account, "profile_synced_at", None),
            "account_state": getattr(account, "account_state", None) or "active",
            "is_auto_created": bool(getattr(account, "is_auto_created", False)),
            "status": account.status,
            "device_id": account.device_id or (device.id if device else None),
            "register_date": account.register_date,
            "last_login": account.last_login,
            "last_active_at": account.last_active_at,
            "last_message_at": getattr(account, "last_message_at", None),
            "unread_message_count": int(getattr(account, "unread_message_count", 0) or 0),
            "last_runtime_slot_id": getattr(account, "last_runtime_slot_id", None),
            "last_runtime_cloud_id": getattr(account, "last_runtime_cloud_id", None),
            "data_freshness": getattr(account, "data_freshness", None) or "offline",
            "profile_source": getattr(account, "profile_source", None),
            "last_profile_source_at": getattr(account, "last_profile_source_at", None),
            "followers_count": account.followers_count,
            "notes_count": account.notes_count,
            "sms_phone": account.sms_phone or (device.sim_phone if device else None),
            "current_ip": account.current_ip or (device.proxy_ip if device else None),
            "proxy_region": account.proxy_region or (device.proxy_region if device else None),
            "risk_level": account.risk_level or "low",
            "remark": account.remark,
            "tags": AccountManager._normalize_tags(account.tags),
            "bound_device_name": device.device_name if device else None,
            "current_slot_id": slot.id if slot else None,
            "current_slot_name": slot.slot_name if slot else None,
            "current_cloud_instance_id": cloud_instance.id if cloud_instance else None,
            "current_cloud_name": cloud_instance.cloud_name if cloud_instance else None,
            "current_runtime_device_id": device.id if device else None,
            "runtime_binding_id": runtime_binding.id if runtime_binding else None,
            "created_at": account.created_at,
        }

    @classmethod
    def is_probable_ghost_account(cls, account_like: Any) -> bool:
        getter = account_like.get if isinstance(account_like, dict) else lambda key, default=None: getattr(account_like, key, default)

        is_auto_created = bool(getter("is_auto_created", False))
        profile_source = str(getter("profile_source", "") or "").strip().lower()
        has_name = bool(
            cls._clean_text(getter("display_name"))
            or cls._clean_text(getter("nickname"))
        )
        has_avatar = bool(
            cls._clean_text(getter("avatar_url"))
            or cls._clean_text(getter("avatar_local_path"))
        )
        has_real_phone = cls._has_non_placeholder_phone(getter("phone"))
        has_activity = any(
            (
                int(getter("followers_count", 0) or 0) > 0,
                int(getter("notes_count", 0) or 0) > 0,
                int(getter("unread_message_count", 0) or 0) > 0,
                getter("last_message_at") is not None,
                getter("last_login") is not None,
            )
        )
        has_uid = bool(cls._clean_text(getter("xhs_user_id")))

        return bool(
            is_auto_created
            and profile_source == "readonly_sync"
            and has_uid
            and not has_name
            and not has_avatar
            and not has_real_phone
            and not has_activity
        )

    @classmethod
    def filter_probable_ghost_accounts(cls, items: List[Any]) -> List[Any]:
        return [item for item in items if not cls.is_probable_ghost_account(item)]

    @classmethod
    def is_readonly_shadow_account(cls, account_like: Any) -> bool:
        getter = account_like.get if isinstance(account_like, dict) else lambda key, default=None: getattr(account_like, key, default)

        return bool(
            getter("is_auto_created", False)
            and str(getter("profile_source", "") or "").strip().lower() == "readonly_sync"
            and not cls._has_non_placeholder_phone(getter("phone"))
        )

    @classmethod
    def is_user_visible_account(cls, account_like: Any) -> bool:
        return not cls.is_probable_ghost_account(account_like) and not cls.is_readonly_shadow_account(account_like)

    @classmethod
    def filter_user_visible_accounts(cls, items: List[Any]) -> List[Any]:
        return [item for item in items if cls.is_user_visible_account(item)]

    @staticmethod
    def user_visible_account_condition():
        hidden_shadow_condition = and_(
            Account.is_auto_created.is_(True),
            Account.profile_source == "readonly_sync",
            or_(
                Account.phone.is_(None),
                Account.phone == "",
                Account.phone.like("xa%"),
            ),
        )
        return not_(hidden_shadow_condition)

    @staticmethod
    def _normalize_name_identity(value: Any) -> str:
        text = str(value or "").strip().upper()
        if not text:
            return ""
        text = text.replace("小红薯", "")
        return re.sub(r"[^A-Z0-9一-鿿]+", "", text)

    @classmethod
    def _name_identity_tokens(cls, *values: Any) -> set[str]:
        tokens: set[str] = set()
        for value in values:
            normalized = cls._normalize_name_identity(value)
            if not normalized:
                continue
            if len(normalized) >= 6:
                tokens.add(normalized)
            tokens.update(token for token in re.findall(r"[A-Z0-9]{6,}", normalized) if token)
        return tokens

    @classmethod
    def _shadow_profile_match_score(
        cls,
        canonical_account: Account,
        shadow_account: Account,
        *,
        device_current_account_id: Optional[int] = None,
        visible_accounts_on_device: int = 1,
    ) -> int:
        canonical_names = [
            getattr(canonical_account, "display_name", None),
            getattr(canonical_account, "nickname", None),
            getattr(canonical_account, "xhs_user_id", None),
        ]
        shadow_names = [
            getattr(shadow_account, "display_name", None),
            getattr(shadow_account, "nickname", None),
            getattr(shadow_account, "xhs_user_id", None),
        ]
        canonical_norms = {cls._normalize_name_identity(value) for value in canonical_names if cls._normalize_name_identity(value)}
        shadow_norms = {cls._normalize_name_identity(value) for value in shadow_names if cls._normalize_name_identity(value)}
        canonical_tokens = cls._name_identity_tokens(*canonical_names)
        shadow_tokens = cls._name_identity_tokens(*shadow_names)

        score = 0
        if canonical_norms & shadow_norms:
            score = 100
        elif canonical_tokens & shadow_tokens:
            score = 95

        if (
            score > 0
            and device_current_account_id
            and int(device_current_account_id) == int(getattr(shadow_account, "id", 0) or 0)
        ):
            score += 10
        return score

    @classmethod
    async def rollback_low_confidence_shadow_reconciles(
        cls,
        db: AsyncSession,
        *,
        min_safe_score: int = 95,
    ) -> dict[str, int]:
        observations = (
            await db.execute(
                select(AccountProfileObservation)
                .where(AccountProfileObservation.source == "shadow_profile_reconciled")
                .order_by(AccountProfileObservation.observed_at.desc(), AccountProfileObservation.id.desc())
            )
        ).scalars().all()
        if not observations:
            return {"rolled_back_accounts": 0, "rolled_back_devices": 0}

        rolled_back_accounts = 0
        rolled_back_devices = 0
        touched = False
        handled_account_ids: set[int] = set()

        for observation in observations:
            payload_json = observation.payload_json if isinstance(observation.payload_json, dict) else {}
            match_score = int(payload_json.get("match_score") or 0)
            if match_score >= int(min_safe_score):
                continue

            canonical_account_id = int(payload_json.get("canonical_account_id") or observation.account_id or 0)
            shadow_account_id = int(payload_json.get("shadow_account_id") or 0)
            if not canonical_account_id or canonical_account_id in handled_account_ids:
                continue

            canonical_account = (
                await db.execute(select(Account).where(Account.id == canonical_account_id))
            ).scalars().first()
            if canonical_account is None:
                handled_account_ids.add(canonical_account_id)
                continue

            observation_avatar_url = cls._clean_text(observation.avatar_url)
            observation_avatar_local_path = cls._clean_text(observation.avatar_local_path)
            current_avatar_url = cls._clean_text(getattr(canonical_account, "avatar_url", None))
            current_avatar_local_path = cls._clean_text(getattr(canonical_account, "avatar_local_path", None))

            if (
                (observation_avatar_url and observation_avatar_url == current_avatar_url)
                or (observation_avatar_local_path and observation_avatar_local_path == current_avatar_local_path)
            ):
                canonical_account.avatar_url = None
                canonical_account.avatar_local_path = None
                rolled_back_accounts += 1
                touched = True

            if getattr(canonical_account, "device_id", None) and shadow_account_id:
                device = (
                    await db.execute(select(Device).where(Device.id == int(canonical_account.device_id)))
                ).scalars().first()
                shadow_account = (
                    await db.execute(select(Account).where(Account.id == shadow_account_id))
                ).scalars().first()
                if (
                    device is not None
                    and shadow_account is not None
                    and getattr(device, "current_account_id", None) == canonical_account_id
                    and getattr(shadow_account, "device_id", None) == getattr(canonical_account, "device_id", None)
                ):
                    device.current_account_id = shadow_account_id
                    rolled_back_devices += 1
                    touched = True

            handled_account_ids.add(canonical_account_id)

        if touched:
            await db.commit()
        return {
            "rolled_back_accounts": rolled_back_accounts,
            "rolled_back_devices": rolled_back_devices,
        }

    @classmethod
    async def reconcile_visible_account_avatars(
        cls,
        db: AsyncSession,
        accounts: Optional[List[Account]] = None,
    ) -> dict[str, int]:
        rollback_result = await cls.rollback_low_confidence_shadow_reconciles(db)
        if accounts is None:
            accounts = (
                await db.execute(
                    select(Account)
                    .where(cls.user_visible_account_condition())
                    .order_by(Account.updated_at.desc(), Account.id.desc())
                )
            ).scalars().all()
        if not accounts:
            return {"updated_accounts": 0, "rebound_devices": 0}

        visible_accounts = [account for account in accounts if cls.is_user_visible_account(account)]
        missing_avatar_accounts = [
            account
            for account in visible_accounts
            if account.id is not None
            and account.device_id is not None
            and not cls._clean_text(getattr(account, "avatar_url", None))
            and not cls._clean_text(getattr(account, "avatar_local_path", None))
        ]
        if not missing_avatar_accounts:
            return {"updated_accounts": 0, "rebound_devices": 0}

        device_ids = sorted({int(account.device_id) for account in missing_avatar_accounts if account.device_id is not None})
        if not device_ids:
            return {"updated_accounts": 0, "rebound_devices": 0}

        shadow_accounts = (
            await db.execute(
                select(Account)
                .where(
                    Account.device_id.in_(device_ids),
                    Account.is_auto_created.is_(True),
                    Account.profile_source == "readonly_sync",
                    or_(
                        Account.avatar_url.is_not(None),
                        Account.avatar_local_path.is_not(None),
                    ),
                )
                .order_by(Account.updated_at.desc(), Account.id.desc())
            )
        ).scalars().all()
        if not shadow_accounts:
            return {"updated_accounts": 0, "rebound_devices": 0}

        devices = (
            await db.execute(select(Device).where(Device.id.in_(device_ids)))
        ).scalars().all()
        device_by_id = {int(device.id): device for device in devices if device.id is not None}
        visible_counts_by_device: dict[int, int] = {}
        for account in visible_accounts:
            if account.device_id is None:
                continue
            visible_counts_by_device[int(account.device_id)] = visible_counts_by_device.get(int(account.device_id), 0) + 1
        shadows_by_device: dict[int, list[Account]] = {}
        for shadow in shadow_accounts:
            if shadow.device_id is None:
                continue
            shadows_by_device.setdefault(int(shadow.device_id), []).append(shadow)

        updated_accounts = 0
        touched = False
        for canonical_account in missing_avatar_accounts:
            device_id = int(canonical_account.device_id)
            device = device_by_id.get(device_id)
            candidates = shadows_by_device.get(device_id, [])
            if not candidates:
                continue
            scored_candidates = []
            for shadow in candidates:
                score = cls._shadow_profile_match_score(
                    canonical_account,
                    shadow,
                    device_current_account_id=getattr(device, "current_account_id", None) if device else None,
                    visible_accounts_on_device=visible_counts_by_device.get(device_id, 1),
                )
                if score >= 95:
                    scored_candidates.append((score, shadow))
            if not scored_candidates:
                continue
            scored_candidates.sort(
                key=lambda item: (
                    item[0],
                    1 if getattr(device, "current_account_id", None) == getattr(item[1], "id", None) else 0,
                    getattr(item[1], "updated_at", None) or getattr(item[1], "created_at", None),
                    int(getattr(item[1], "id", 0) or 0),
                ),
                reverse=True,
            )
            best_score, shadow = scored_candidates[0]
            avatar_url, avatar_local_path = cls._normalize_avatar_fields(
                getattr(shadow, "avatar_url", None),
                getattr(shadow, "avatar_local_path", None),
            )
            if not avatar_url and not avatar_local_path:
                continue

            canonical_account.avatar_url = avatar_url
            canonical_account.avatar_local_path = avatar_local_path
            touched = True
            updated_accounts += 1

            try:
                await AccountProfileObservationService.record_observation(
                    db,
                    account=canonical_account,
                    source="shadow_profile_reconciled",
                    owner_profile={
                        "owner_name": getattr(shadow, "display_name", None) or getattr(shadow, "nickname", None),
                        "owner_user_id": getattr(shadow, "xhs_user_id", None),
                        "owner_avatar_url": avatar_url,
                        "owner_avatar_local_path": avatar_local_path,
                    },
                    device=device,
                    payload_json={
                        "shadow_account_id": getattr(shadow, "id", None),
                        "match_score": best_score,
                        "canonical_account_id": getattr(canonical_account, "id", None),
                    },
                )
            except Exception:
                pass

        if touched:
            await db.commit()
        return {
            "updated_accounts": updated_accounts,
            "rebound_devices": 0,
            "rolled_back_accounts": int(rollback_result.get("rolled_back_accounts", 0) or 0),
            "rolled_back_devices": int(rollback_result.get("rolled_back_devices", 0) or 0),
        }

    @classmethod
    async def cleanup_probable_ghost_accounts(
        cls,
        db: AsyncSession,
        *,
        device_id: Optional[int] = None,
        account_ids: Optional[list[int]] = None,
    ) -> dict[str, Any]:
        query = select(Account)
        if device_id is not None:
            query = query.where(
                or_(
                    Account.device_id == int(device_id),
                    Account.id.in_(
                        select(Device.current_account_id).where(
                            Device.id == int(device_id),
                            Device.current_account_id.is_not(None),
                        )
                    ),
                )
            )
        if account_ids:
            query = query.where(Account.id.in_([int(item) for item in account_ids if item is not None]))

        accounts = (await db.execute(query)).scalars().all()
        ghost_accounts = [account for account in accounts if cls.is_probable_ghost_account(account)]
        ghost_ids = [int(account.id) for account in ghost_accounts if account.id is not None]
        if not ghost_ids:
            return {
                "success": True,
                "deleted_count": 0,
                "deleted_account_ids": [],
                "cleared_device_ids": [],
            }

        now = datetime.now(timezone.utc)
        devices = (
            await db.execute(select(Device).where(Device.current_account_id.in_(ghost_ids)))
        ).scalars().all()
        cleared_device_ids: list[int] = []
        for device in devices:
            if device.current_account_id in ghost_ids:
                device.current_account_id = None
                cleared_device_ids.append(int(device.id))

        bindings = (
            await db.execute(select(AccountRuntimeBinding).where(AccountRuntimeBinding.account_id.in_(ghost_ids)))
        ).scalars().all()
        for binding in bindings:
            binding.is_current = False
            binding.ended_at = binding.ended_at or now

        await db.execute(delete(XHSMessage).where(XHSMessage.account_id.in_(ghost_ids)))
        await db.execute(delete(XHSConversation).where(XHSConversation.account_id.in_(ghost_ids)))
        await db.execute(delete(AccountProfileObservation).where(AccountProfileObservation.account_id.in_(ghost_ids)))
        await db.execute(delete(AccountRuntimeBinding).where(AccountRuntimeBinding.account_id.in_(ghost_ids)))

        for account in ghost_accounts:
            await db.delete(account)

        await db.commit()
        logger.info("清理疑似幽灵账号成功: deleted={} cleared_devices={}", ghost_ids, cleared_device_ids)
        return {
            "success": True,
            "deleted_count": len(ghost_ids),
            "deleted_account_ids": ghost_ids,
            "cleared_device_ids": cleared_device_ids,
        }

    @staticmethod
    async def enrich_accounts(db: AsyncSession, accounts: List[Account]) -> List[Dict[str, Any]]:
        if not accounts:
            return []

        device_ids = [account.device_id for account in accounts if account.device_id]
        account_ids = [account.id for account in accounts if account.id]
        conditions = []

        if device_ids:
            conditions.append(Device.id.in_(device_ids))

        if account_ids:
            conditions.append(Device.current_account_id.in_(account_ids))

        devices: list[Device] = []
        if conditions:
            result = await db.execute(select(Device).where(or_(*conditions)))
            devices = result.scalars().all()

        device_by_id = {device.id: device for device in devices}
        device_by_current_account_id = {
            device.current_account_id: device
            for device in devices
            if device.current_account_id
        }

        runtime_bindings = (
            await db.execute(
                select(AccountRuntimeBinding).where(
                    AccountRuntimeBinding.account_id.in_(account_ids),
                    AccountRuntimeBinding.is_current.is_(True),
                )
            )
        ).scalars().all() if account_ids else []
        slot_ids = [item.slot_id for item in runtime_bindings if item.slot_id]
        cloud_ids = [item.cloud_instance_id for item in runtime_bindings if item.cloud_instance_id]
        slots = (await db.execute(select(Slot).where(Slot.id.in_(slot_ids)))).scalars().all() if slot_ids else []
        cloud_instances = (
            await db.execute(select(CloudInstance).where(CloudInstance.id.in_(cloud_ids)))
        ).scalars().all() if cloud_ids else []

        runtime_binding_by_account_id = {
            item.account_id: item
            for item in runtime_bindings
            if item.account_id is not None
        }
        slot_by_id = {item.id: item for item in slots if item.id is not None}
        cloud_by_id = {item.id: item for item in cloud_instances if item.id is not None}

        return [
            AccountManager._serialize_account(
                account,
                device_by_current_account_id.get(account.id) or device_by_id.get(account.device_id),
                slot=slot_by_id.get(runtime_binding_by_account_id.get(account.id).slot_id) if runtime_binding_by_account_id.get(account.id) else None,
                cloud_instance=cloud_by_id.get(runtime_binding_by_account_id.get(account.id).cloud_instance_id) if runtime_binding_by_account_id.get(account.id) else None,
                runtime_binding=runtime_binding_by_account_id.get(account.id),
            )
            for account in accounts
        ]

    @staticmethod
    async def enrich_account(db: AsyncSession, account: Optional[Account]) -> Optional[Dict[str, Any]]:
        if not account:
            return None

        enriched_accounts = await AccountManager.enrich_accounts(db, [account])
        return enriched_accounts[0] if enriched_accounts else None

    @staticmethod
    async def create_account(db: AsyncSession, account_data: Dict[str, Any]) -> Account:
        """
        创建账号

        Args:
            db: 数据库会话
            account_data: 账号数据

        Returns:
            创建的账号对象
        """
        account_data = AccountManager._prepare_account_payload(account_data)

        # 加密密码
        if 'password' in account_data:
            account_data['password'] = hash_password(account_data['password'])

        account = Account(**account_data)
        db.add(account)
        await db.commit()
        await db.refresh(account)
        logger.info(f"创建账号成功: {account.phone}")
        return account

    @staticmethod
    async def get_account(db: AsyncSession, account_id: int) -> Optional[Account]:
        """获取账号"""
        result = await db.execute(select(Account).where(Account.id == account_id))
        return result.scalar_one_or_none()

    @staticmethod
    async def get_account_by_phone(db: AsyncSession, phone: str) -> Optional[Account]:
        """根据手机号获取账号"""
        result = await db.execute(select(Account).where(Account.phone == phone))
        return result.scalar_one_or_none()

    @staticmethod
    async def list_accounts(
        db: AsyncSession,
        skip: int = 0,
        limit: int = 20,
        status: Optional[AccountStatus] = None,
        device_id: Optional[int] = None,
        user_visible_only: bool = False,
    ) -> List[Account]:
        """获取账号列表"""
        query = select(Account)

        if status:
            query = query.where(Account.status == status)

        if device_id:
            query = query.where(Account.device_id == device_id)

        if user_visible_only:
            query = query.where(AccountManager.user_visible_account_condition())

        freshness_rank = case(
            (Account.data_freshness == "realtime", 2),
            (Account.data_freshness == "cached", 1),
            else_=0,
        )
        query = query.order_by(
            freshness_rank.desc(),
            Account.unread_message_count.desc(),
            Account.last_message_at.is_(None),
            Account.last_message_at.desc(),
            Account.updated_at.desc(),
            Account.created_at.desc(),
        ).offset(skip).limit(limit)

        result = await db.execute(query)
        return result.scalars().all()

    @staticmethod
    async def update_account(
        db: AsyncSession,
        account_id: int,
        account_data: Dict[str, Any]
    ) -> Optional[Account]:
        """更新账号"""
        account = await AccountManager.get_account(db, account_id)
        if not account:
            return None

        account_data = AccountManager._prepare_account_payload(account_data)

        # 如果更新密码，需要加密
        if 'password' in account_data:
            account_data['password'] = hash_password(account_data['password'])

        for key, value in account_data.items():
            if hasattr(account, key):
                setattr(account, key, value)

        await AccountProfileObservationService.record_observation(
            db,
            account=account,
            source="manual_update",
            payload_json={"updated_fields": sorted(account_data.keys())},
        )
        await db.commit()
        await db.refresh(account)
        logger.info(f"更新账号成功: {account.phone}")
        return account

    @staticmethod
    async def delete_account(db: AsyncSession, account_id: int) -> bool:
        """删除账号"""
        account = await AccountManager.get_account(db, account_id)
        if not account:
            return False

        await db.delete(account)
        await db.commit()
        logger.info(f"删除账号成功: {account.phone}")
        return True

    @staticmethod
    async def update_login_time(db: AsyncSession, account_id: int) -> Optional[Account]:
        """更新最后登录时间"""
        account = await AccountManager.get_account(db, account_id)
        if not account:
            return None

        account.last_login = datetime.utcnow()
        await db.commit()
        await db.refresh(account)
        return account

    @staticmethod
    async def update_account_stats(
        db: AsyncSession,
        account_id: int,
        followers_count: Optional[int] = None,
        notes_count: Optional[int] = None
    ) -> Optional[Account]:
        """更新账号统计信息"""
        account = await AccountManager.get_account(db, account_id)
        if not account:
            return None

        if followers_count is not None:
            account.followers_count = followers_count

        if notes_count is not None:
            account.notes_count = notes_count

        await db.commit()
        await db.refresh(account)
        return account
