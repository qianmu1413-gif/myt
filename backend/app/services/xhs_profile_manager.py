from __future__ import annotations

import asyncio
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import Account
from app.models.device import Device
from app.services.account_manager import AccountManager
from app.services.device_manager import DeviceManager
from app.services.xhs_registration_runner import detect_adb_port, normalize_device

PROJECT_ROOT = Path(__file__).resolve().parents[3]
RUN_LOGS_ROOT = (PROJECT_ROOT / "run-logs").resolve()
PROFILE_UPDATE_ROOT = RUN_LOGS_ROOT / "profile-updates"
PROFILE_AVATAR_ROOT = PROFILE_UPDATE_ROOT / "avatars"
PROFILE_SCREENSHOT_ROOT = PROFILE_UPDATE_ROOT / "screenshots"


class XHSProfileManager:
    @staticmethod
    def _ensure_root_import_path() -> None:
        root = str(PROJECT_ROOT)
        if root not in sys.path:
            sys.path.insert(0, root)

    @staticmethod
    def _ensure_adb_path() -> None:
        current = os.environ.get("PATH", "")
        candidates = [
            "/opt/homebrew/bin",
            str(Path.home() / "Library/Android/sdk/platform-tools"),
            str(Path.home() / "Android/Sdk/platform-tools"),
            "/usr/local/bin",
        ]
        for candidate in candidates:
            if candidate and candidate not in current:
                current = f"{candidate}:{current}"
        os.environ["PATH"] = current

    @staticmethod
    def _public_url_for(path: Optional[Path]) -> Optional[str]:
        if not path:
            return None
        try:
            resolved = path.resolve()
            relative = resolved.relative_to(RUN_LOGS_ROOT).as_posix()
            return f"/message-assets/{relative}"
        except Exception:
            return None

    @staticmethod
    async def _get_bound_account(db: AsyncSession, device: Device) -> Optional[Account]:
        account_id = getattr(device, "current_account_id", None)
        if account_id:
            return await db.get(Account, int(account_id))

        result = await db.execute(
            select(Account).where(Account.device_id == int(device.id)).order_by(Account.updated_at.desc(), Account.created_at.desc())
        )
        return result.scalars().first()

    @classmethod
    async def _resolve_adb_port(cls, device: Device) -> int:
        normalized = normalize_device(device)
        port = await detect_adb_port(normalized)
        if port is None:
            raise RuntimeError(f"未能解析设备 {device.device_name} 的 ADB 端口")
        return int(port)

    @classmethod
    def _save_avatar_asset(
        cls,
        *,
        device: Device,
        nickname: Optional[str],
        avatar_bytes: bytes,
        avatar_filename: Optional[str],
    ) -> Path:
        PROFILE_AVATAR_ROOT.mkdir(parents=True, exist_ok=True)
        suffix = Path(avatar_filename or "").suffix.lower() or ".jpg"
        safe_name = "".join(ch if ch.isalnum() else "-" for ch in str(nickname or device.device_name or "xhs"))[:32].strip("-") or "xhs"
        filename = f"{int(time.time())}-{device.id}-{safe_name}{suffix}"
        target = PROFILE_AVATAR_ROOT / filename
        target.write_bytes(avatar_bytes)
        return target

    @classmethod
    def _run_device_profile_update(
        cls,
        *,
        device_ip: str,
        adb_port: int,
        nickname: Optional[str],
        avatar_local_path: Optional[str],
        screenshot_path: Path,
        remote_album_dir: str = "/sdcard/DCIM/Camera",
    ) -> dict[str, Any]:
        cls._ensure_root_import_path()
        cls._ensure_adb_path()
        from xiaohongshu_update_profile import run as update_profile_run

        outcome = update_profile_run(
            cloud_ip=device_ip,
            adb_port=str(adb_port),
            nickname=str(nickname or ""),
            avatar_path=Path(avatar_local_path) if avatar_local_path else Path(""),
            remote_album_dir=remote_album_dir,
            skip_avatar=not bool(avatar_local_path),
            skip_nickname=not bool(str(nickname or "").strip()),
        )
        if not outcome.get("success"):
            raise RuntimeError(str(outcome.get("error") or "资料更新失败"))

        return {
            "remote_avatar_path": outcome.get("remote_avatar_path"),
            "screenshot_path": str(outcome.get("screenshot_path") or screenshot_path),
            "outcome": outcome,
        }

    @classmethod
    async def update_device_profile(
        cls,
        db: AsyncSession,
        *,
        device_id: int,
        nickname: Optional[str],
        avatar_bytes: Optional[bytes],
        avatar_filename: Optional[str],
    ) -> dict[str, Any]:
        device = await DeviceManager.get_device(db, device_id)
        if not device:
            raise ValueError(f"设备 {device_id} 不存在")

        normalized_nickname = str(nickname or "").strip() or None
        if normalized_nickname is None and not avatar_bytes:
            raise ValueError("昵称和头像至少要提供一个")

        if not device.ip_address:
            raise RuntimeError("设备缺少 IP 地址，无法执行资料更新")

        adb_port = await cls._resolve_adb_port(device)
        saved_avatar_path: Optional[Path] = None
        if avatar_bytes:
            saved_avatar_path = cls._save_avatar_asset(
                device=device,
                nickname=normalized_nickname,
                avatar_bytes=avatar_bytes,
                avatar_filename=avatar_filename,
            )

        PROFILE_SCREENSHOT_ROOT.mkdir(parents=True, exist_ok=True)
        screenshot_path = PROFILE_SCREENSHOT_ROOT / f"{int(time.time())}-{device.id}.png"

        result = await asyncio.to_thread(
            cls._run_device_profile_update,
            device_ip=str(device.ip_address),
            adb_port=int(adb_port),
            nickname=normalized_nickname,
            avatar_local_path=str(saved_avatar_path) if saved_avatar_path else None,
            screenshot_path=screenshot_path,
        )
        screenshot_local_path = str(result.get("screenshot_path") or screenshot_path)
        screenshot_public_url = cls._public_url_for(Path(screenshot_local_path)) if screenshot_local_path else None

        now = datetime.now(timezone.utc)
        account = await cls._get_bound_account(db, device)
        refreshed_account = None
        if account:
            if normalized_nickname:
                account.nickname = normalized_nickname
                account.display_name = normalized_nickname
            if saved_avatar_path:
                account.avatar_local_path = str(saved_avatar_path)
                account.avatar_url = cls._public_url_for(saved_avatar_path)
            account.profile_synced_at = now
            account.profile_source = "manual_profile_update"
            account.last_profile_source_at = now
            await db.commit()
            await db.refresh(account)
            refreshed_account = await AccountManager.enrich_account(db, account)

        refreshed_device = await DeviceManager.enrich_device(db, device)

        return {
            "device": refreshed_device,
            "account": refreshed_account,
            "nickname": normalized_nickname,
            "adb_port": adb_port,
            "avatar_local_path": str(saved_avatar_path) if saved_avatar_path else None,
            "avatar_url": cls._public_url_for(saved_avatar_path),
            "screenshot_local_path": screenshot_local_path,
            "screenshot_url": screenshot_public_url,
            "remote_avatar_path": result.get("remote_avatar_path"),
        }
