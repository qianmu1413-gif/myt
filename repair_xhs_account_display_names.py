#!/usr/bin/env python3
"""
一次性修复小红书账号昵称脏数据：
1. 用注册日志里的“资料更新成功，昵称: ...”回填账号昵称
2. 用更可靠的观察记录兜底
3. 同步修正本地账号报表
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import select

ROOT_DIR = Path(__file__).resolve().parent
LOCAL_SQLITE_DB = ROOT_DIR / "backend" / "moyunteng.db"

if "DATABASE_URL" not in os.environ and LOCAL_SQLITE_DB.exists():
    os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{LOCAL_SQLITE_DB}"

sys.path.insert(0, str(ROOT_DIR / "backend"))

from app.database import AsyncSessionLocal  # noqa: E402
from app.models.account import Account  # noqa: E402
from app.models.account_profile_observation import AccountProfileObservation  # noqa: E402
from xiaohongshu_account_tracker import _load_local_records, _save_local_records  # noqa: E402


PLACEHOLDER_XHS_NAME_RE = re.compile(r"^小红薯[0-9A-Z]+$", re.IGNORECASE)
PROFILE_UPDATE_RE = re.compile(r"资料更新成功，昵称[:：]\s*(.+)$")
OBSERVED_UID_RE = re.compile(r"小红书号[=:：\s]+([0-9]{5,20})")
INVALID_GENERIC_NAMES = {
    "点击这里，填写简介",
    "完善你的位置信息",
    "浏览记录",
    "创作灵感",
    "钱包",
    "设置背景",
    "我的订单",
    "友好市集",
    "查看详情",
    "看过的笔记",
    "笔记",
    "收藏",
    "赞过",
    "获赞与收藏",
    "编辑资料",
    "编辑主页",
}


def clean_text(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    return text or None


def is_masked_name(value: Any) -> bool:
    text = clean_text(value)
    if not text or "#" not in text or len(text) > 40:
        return False
    compact = text.replace("#", "")
    return len(compact) >= 5 and bool(re.fullmatch(r"[A-Za-z0-9一-鿿]+", compact))


def is_placeholder_name(value: Any) -> bool:
    text = clean_text(value)
    return bool(text) and (
        text in INVALID_GENERIC_NAMES
        or bool(PLACEHOLDER_XHS_NAME_RE.fullmatch(text))
        or is_masked_name(text)
    )


def _parse_ts(value: Any) -> datetime:
    text = str(value or "").strip()
    if not text:
        return datetime.min.replace(tzinfo=timezone.utc)
    try:
        normalized = text.replace("Z", "+00:00")
        parsed = datetime.fromisoformat(normalized)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception:
        return datetime.min.replace(tzinfo=timezone.utc)


def load_registration_log_name_candidates() -> dict[str, dict[str, Any]]:
    candidates: dict[str, dict[str, Any]] = {}
    log_dir = ROOT_DIR / "run-logs" / "registrations"
    if not log_dir.exists():
        return candidates

    for path in sorted(log_dir.glob("*.jsonl")):
        current_uid: Optional[str] = None
        for raw_line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            raw_line = raw_line.strip()
            if not raw_line:
                continue
            try:
                payload = json.loads(raw_line)
            except Exception:
                continue
            message = str(payload.get("message") or "").strip()
            ts = _parse_ts(payload.get("ts"))
            if not message:
                continue

            result_payload: Optional[dict[str, Any]] = None
            if "RESULT_JSON:" in message:
                try:
                    result_payload = json.loads(message.split("RESULT_JSON:", 1)[1].strip())
                except Exception:
                    result_payload = None
            if isinstance(result_payload, dict):
                current_uid = clean_text(result_payload.get("xhs_user_id")) or current_uid

            uid_match = OBSERVED_UID_RE.search(message)
            if uid_match:
                current_uid = uid_match.group(1)

            name_match = PROFILE_UPDATE_RE.search(message)
            if not name_match or not current_uid:
                continue
            nickname = clean_text(name_match.group(1))
            if not nickname or is_placeholder_name(nickname):
                continue
            previous = candidates.get(current_uid)
            if previous is None or ts >= previous["ts"]:
                candidates[current_uid] = {
                    "name": nickname,
                    "ts": ts,
                    "source": f"registration_log:{path.name}",
                }
    return candidates


def observation_is_conflicting(account_uid: Optional[str], row: AccountProfileObservation) -> bool:
    if str(getattr(row, "source", "") or "").strip().lower() != "readonly_sync":
        return False
    payload = getattr(row, "payload_json", None)
    if not isinstance(payload, dict):
        try:
            payload = json.loads(payload or "{}")
        except Exception:
            payload = {}
    observed_red_id = clean_text((payload or {}).get("owner_red_id"))
    observed_xhs_user_id = clean_text(getattr(row, "observed_xhs_user_id", None))
    return bool(
        observed_red_id
        and account_uid
        and observed_red_id != account_uid
        and observed_xhs_user_id != account_uid
    )


async def repair_accounts(target_uids: Optional[set[str]] = None, dry_run: bool = False) -> dict[str, Any]:
    log_candidates = load_registration_log_name_candidates()
    now = datetime.now(timezone.utc)
    account_name_map: dict[str, str] = {}
    updated_accounts: list[dict[str, Any]] = []

    async with AsyncSessionLocal() as db:
        query = select(Account).order_by(Account.id.asc())
        if target_uids:
            query = query.where(Account.xhs_user_id.in_(sorted(target_uids)))
        accounts = (await db.execute(query)).scalars().all()

        for account in accounts:
            account_uid = clean_text(getattr(account, "xhs_user_id", None))
            if not account_uid:
                continue

            best_name = None
            best_source = None

            log_candidate = log_candidates.get(account_uid)
            if log_candidate:
                best_name = log_candidate["name"]
                best_source = log_candidate["source"]

            if not best_name:
                observation_rows = (
                    await db.execute(
                        select(AccountProfileObservation)
                        .where(AccountProfileObservation.account_id == account.id)
                        .order_by(
                            AccountProfileObservation.observed_at.desc(),
                            AccountProfileObservation.id.desc(),
                        )
                    )
                ).scalars().all()
                for row in observation_rows:
                    if observation_is_conflicting(account_uid, row):
                        continue
                    for value in (
                        getattr(row, "observed_name", None),
                        getattr(row, "observed_display_name", None),
                        getattr(row, "observed_nickname", None),
                    ):
                        candidate = clean_text(value)
                        if candidate and not is_placeholder_name(candidate):
                            best_name = candidate
                            best_source = f"observation:{getattr(row, 'source', 'unknown')}"
                            break
                    if best_name:
                        break

            current_name = clean_text(getattr(account, "display_name", None)) or clean_text(getattr(account, "nickname", None))
            final_name = best_name or current_name
            if final_name:
                account_name_map[account_uid] = final_name

            should_update = bool(
                best_name
                and best_name != current_name
                and (
                    not current_name
                    or is_placeholder_name(current_name)
                    or best_source.startswith("registration_log:")
                )
            )
            if should_update:
                updated_accounts.append(
                    {
                        "account_id": int(account.id),
                        "xhs_user_id": account_uid,
                        "old_name": current_name,
                        "new_name": best_name,
                        "source": best_source,
                    }
                )
                if not dry_run:
                    account.nickname = best_name
                    account.display_name = best_name
                    account.profile_source = "name_repaired"
                    account.last_profile_source_at = now
                    account.profile_synced_at = now

        if updated_accounts and not dry_run:
            await db.commit()

    records = _load_local_records()
    updated_reports = 0
    for record in records:
        account_uid = clean_text(record.get("xhs_user_id"))
        repaired_name = account_name_map.get(account_uid or "")
        if repaired_name and clean_text(record.get("nickname")) != repaired_name:
            record["nickname"] = repaired_name
            updated_reports += 1

    if updated_reports and not dry_run:
        _save_local_records(records)

    return {
        "updated_accounts": updated_accounts,
        "updated_reports": updated_reports,
        "log_candidates": {key: value["name"] for key, value in log_candidates.items()},
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="修复小红书账号昵称脏数据")
    parser.add_argument("--xhs-user-id", action="append", dest="xhs_user_ids", default=None, help="仅修复指定小红书号，可重复传入")
    parser.add_argument("--dry-run", action="store_true", help="只预览，不落库")
    return parser


def main() -> None:
    args = build_parser().parse_args()
    target_uids = {str(item).strip() for item in (args.xhs_user_ids or []) if str(item).strip()} or None
    result = asyncio.run(repair_accounts(target_uids=target_uids, dry_run=bool(args.dry_run)))
    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
