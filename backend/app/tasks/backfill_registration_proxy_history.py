#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ipaddress
import json
import re
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

LOCAL_TZ = ZoneInfo("Asia/Shanghai")
BACKFILL_SOURCE = "register_history_backfill"


@dataclass
class CandidateRecord:
    phone: str | None = None
    sms_phone: str | None = None
    xhs_user_id: str | None = None
    nickname: str | None = None
    proxy_ip: str | None = None
    proxy_region: str | None = None
    proxy_city: str | None = None
    previous_proxy_ip: str | None = None
    proxy_order_id: str | None = None
    observed_at: str | None = None
    backend_account_id: int | None = None
    backend_device_id: int | None = None
    backend_device_name: str | None = None
    device_name: str | None = None
    evidence_paths: list[str] = field(default_factory=list)
    evidence_types: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def merge(self, other: "CandidateRecord") -> None:
        for field_name in (
            "phone",
            "sms_phone",
            "xhs_user_id",
            "nickname",
            "proxy_ip",
            "proxy_region",
            "proxy_city",
            "previous_proxy_ip",
            "proxy_order_id",
            "backend_account_id",
            "backend_device_id",
            "backend_device_name",
            "device_name",
        ):
            current = getattr(self, field_name)
            incoming = getattr(other, field_name)
            if (not current) and incoming:
                setattr(self, field_name, incoming)

        merged_at = _pick_preferred_timestamp(self.observed_at, other.observed_at)
        if merged_at:
            self.observed_at = merged_at

        for path in other.evidence_paths:
            if path not in self.evidence_paths:
                self.evidence_paths.append(path)
        for evidence_type in other.evidence_types:
            if evidence_type not in self.evidence_types:
                self.evidence_types.append(evidence_type)
        for note in other.notes:
            if note not in self.notes:
                self.notes.append(note)


def _project_root() -> Path:
    return Path(__file__).resolve().parents[3]


def _default_db_path() -> Path:
    return _project_root() / "backend" / "moyunteng.db"


def _default_reports_path() -> Path:
    return _project_root() / "reports" / "xiaohongshu_accounts.jsonl"


def _default_logs_root() -> Path:
    return _project_root() / "run-logs"


def _clean_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _clean_phone(value: Any) -> str | None:
    text = _clean_str(value)
    if not text:
        return None
    return text.replace(" ", "")


def _parse_public_ip(value: Any) -> str | None:
    text = _clean_str(value)
    if not text:
        return None
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return None
    if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_unspecified:
        return None
    return text


def _should_fill_public_ip(existing_ip: Any, candidate_ip: str | None) -> bool:
    candidate_ip = _parse_public_ip(candidate_ip)
    if not candidate_ip:
        return False
    existing = _clean_str(existing_ip)
    if not existing:
        return True
    existing_public = _parse_public_ip(existing)
    return existing_public is None


def _parse_datetime(value: str | None) -> datetime | None:
    text = _clean_str(value)
    if not text:
        return None
    normalized = text.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        try:
            dt = datetime.strptime(text, "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=LOCAL_TZ)
    return dt.astimezone(LOCAL_TZ)


def _format_datetime(value: str | None) -> str | None:
    dt = _parse_datetime(value)
    if not dt:
        return None
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _pick_preferred_timestamp(current_value: str | None, incoming_value: str | None) -> str | None:
    current_dt = _parse_datetime(current_value)
    incoming_dt = _parse_datetime(incoming_value)
    if current_dt and incoming_dt:
        preferred = current_dt if current_dt <= incoming_dt else incoming_dt
        return preferred.strftime("%Y-%m-%d %H:%M:%S")
    if current_dt:
        return current_dt.strftime("%Y-%m-%d %H:%M:%S")
    if incoming_dt:
        return incoming_dt.strftime("%Y-%m-%d %H:%M:%S")
    return _clean_str(current_value) or _clean_str(incoming_value)


def _make_candidate_from_report(row: dict[str, Any], path: Path) -> CandidateRecord | None:
    phone = _clean_phone(row.get("registration_phone") or row.get("sms_phone"))
    xhs_user_id = _clean_str(row.get("xhs_user_id"))
    if not phone and not xhs_user_id:
        return None

    candidate = CandidateRecord(
        phone=phone,
        sms_phone=_clean_phone(row.get("sms_phone")),
        xhs_user_id=xhs_user_id,
        nickname=_clean_str(row.get("nickname")),
        proxy_ip=_parse_public_ip(row.get("proxy_public_ip")),
        proxy_region=_clean_str(row.get("proxy_region")),
        proxy_city=_clean_str(row.get("proxy_city")),
        observed_at=_format_datetime(row.get("collected_at")),
        backend_account_id=_coerce_int(row.get("backend_account_id")),
        backend_device_id=_coerce_int(row.get("backend_device_id")),
        backend_device_name=_clean_str(row.get("backend_device_name")),
        evidence_paths=[str(path)],
        evidence_types=["report"],
    )
    return candidate


def _coerce_int(value: Any) -> int | None:
    if value in (None, "", False):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_result_payload(message: str) -> dict[str, Any] | None:
    if "RESULT_JSON:" not in message:
        return None
    raw = message.split("RESULT_JSON:", 1)[1].strip()
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _make_candidate_from_jsonl(path: Path) -> CandidateRecord | None:
    success = False
    candidate = CandidateRecord(evidence_paths=[str(path)], evidence_types=["jsonl"])

    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except UnicodeDecodeError:
        return None

    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            payload = json.loads(line)
        except json.JSONDecodeError:
            continue

        message = _clean_str(payload.get("message")) or ""
        ts = _format_datetime(payload.get("ts"))

        if "账号统计已写入:" in message:
            match = re.search(r"昵称=([^\s]+)\s+小红书号=([^\s]+)\s+手机号=([^\s]+)", message)
            if match:
                success = True
                candidate.nickname = candidate.nickname or _clean_str(match.group(1))
                candidate.xhs_user_id = candidate.xhs_user_id or _clean_str(match.group(2))
                candidate.phone = candidate.phone or _clean_phone(match.group(3))
                candidate.sms_phone = candidate.sms_phone or candidate.phone
                candidate.observed_at = _pick_preferred_timestamp(candidate.observed_at, ts)

        result_payload = _parse_result_payload(message)
        if result_payload and result_payload.get("success"):
            success = True
            candidate.phone = candidate.phone or _clean_phone(
                result_payload.get("registration_phone") or result_payload.get("sms_phone")
            )
            candidate.sms_phone = candidate.sms_phone or _clean_phone(result_payload.get("sms_phone")) or candidate.phone
            candidate.xhs_user_id = candidate.xhs_user_id or _clean_str(result_payload.get("xhs_user_id"))
            candidate.nickname = candidate.nickname or _clean_str(result_payload.get("nickname"))
            candidate.observed_at = _pick_preferred_timestamp(candidate.observed_at, ts)

        if "沧海实时换 IP 成功:" in message:
            match = re.search(r"order_id=(\d+).*?(?:old_ip=([0-9.]+)\s+)?new_ip=([0-9.]+)", message)
            if match:
                candidate.proxy_order_id = candidate.proxy_order_id or _clean_str(match.group(1))
                candidate.previous_proxy_ip = candidate.previous_proxy_ip or _parse_public_ip(match.group(2))
                candidate.proxy_ip = _parse_public_ip(match.group(3)) or candidate.proxy_ip
            else:
                match = re.search(r"order_id=(\d+).*?proxies=([0-9.]+)", message)
                if match:
                    candidate.proxy_order_id = candidate.proxy_order_id or _clean_str(match.group(1))
                    candidate.proxy_ip = _parse_public_ip(match.group(2)) or candidate.proxy_ip
            area_match = re.search(r"area=([^\s]+)", message)
            if area_match and not candidate.proxy_region:
                candidate.proxy_region = _clean_str(area_match.group(1))
            candidate.observed_at = _pick_preferred_timestamp(candidate.observed_at, ts)

        if "已选代理:" in message:
            match = re.search(r"已选代理:\s*([0-9.]+):\d+\s+([^\s;]+)(?:\s+([^\s;]+))?", message)
            if match:
                candidate.proxy_ip = _parse_public_ip(match.group(1)) or candidate.proxy_ip
                candidate.proxy_region = candidate.proxy_region or _clean_str(match.group(2))
                candidate.proxy_city = candidate.proxy_city or _clean_str(match.group(3))
                candidate.observed_at = _pick_preferred_timestamp(candidate.observed_at, ts)

        if "回退使用地域匹配代理:" in message:
            match = re.search(r"回退使用地域匹配代理:\s*([0-9.]+):\d+\s+([^\s;]+)(?:\s+([^\s;]+))?", message)
            if match:
                candidate.proxy_ip = _parse_public_ip(match.group(1)) or candidate.proxy_ip
                candidate.proxy_region = candidate.proxy_region or _clean_str(match.group(2))
                candidate.proxy_city = candidate.proxy_city or _clean_str(match.group(3))
                candidate.observed_at = _pick_preferred_timestamp(candidate.observed_at, ts)

        if "注册成功后重命名云机:" in message:
            match = re.search(r"->\s*([^\s]+)$", message)
            if match:
                candidate.device_name = candidate.device_name or _clean_str(match.group(1))

    candidate.proxy_ip = _parse_public_ip(candidate.proxy_ip)
    if not success or not candidate.proxy_ip:
        return None
    if not candidate.phone and not candidate.xhs_user_id:
        return None
    return candidate


def _extract_checkpoint_value(*values: Any) -> Any:
    for value in values:
        if value not in (None, "", [], {}):
            return value
    return None


def _make_candidate_from_checkpoint(path: Path) -> CandidateRecord | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError):
        return None

    stages = data.get("stages") or {}
    final_stage = stages.get("final_result") or {}
    final_data = final_stage.get("data") or {}
    registration = final_data.get("registration") or (stages.get("registration") or {}).get("data") or {}
    proxy = final_data.get("proxy") or (stages.get("proxy_assignment") or {}).get("data") or {}
    device = final_data.get("device") or data.get("target") or {}

    phone = _clean_phone(_extract_checkpoint_value(registration.get("registration_phone"), registration.get("sms_phone")))
    xhs_user_id = _clean_str(_extract_checkpoint_value(registration.get("xhs_user_id"), final_data.get("xhs_user_id")))
    proxy_ip = _parse_public_ip(_extract_checkpoint_value(proxy.get("ip"), proxy.get("query"), (proxy.get("raw") or {}).get("ip")))

    if not proxy_ip or (not phone and not xhs_user_id):
        return None

    candidate = CandidateRecord(
        phone=phone,
        sms_phone=_clean_phone(registration.get("sms_phone")) or phone,
        xhs_user_id=xhs_user_id,
        nickname=_clean_str(_extract_checkpoint_value(registration.get("nickname"), final_data.get("nickname"))),
        proxy_ip=proxy_ip,
        proxy_region=_clean_str(_extract_checkpoint_value(proxy.get("regionName"), proxy.get("area_name"), proxy.get("region"))),
        proxy_city=_clean_str(_extract_checkpoint_value(proxy.get("city"), (proxy.get("raw") or {}).get("city"))),
        previous_proxy_ip=_parse_public_ip(_extract_checkpoint_value(proxy.get("previous_proxy_ip"))),
        proxy_order_id=_clean_str(_extract_checkpoint_value(proxy.get("order_id"), proxy.get("id"))),
        observed_at=_format_datetime(
            _extract_checkpoint_value(
                final_stage.get("updated_at"),
                (stages.get("registration") or {}).get("updated_at"),
                data.get("updated_at"),
            )
        ),
        device_name=_clean_str(_extract_checkpoint_value(device.get("device_name"), (device.get("cloud") or {}).get("name"))),
        evidence_paths=[str(path)],
        evidence_types=["checkpoint"],
    )
    return candidate


def _load_report_index(report_path: Path) -> dict[str, CandidateRecord]:
    index: dict[str, CandidateRecord] = {}
    if not report_path.exists():
        return index

    for line in report_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        candidate = _make_candidate_from_report(row, report_path)
        if not candidate or not candidate.phone:
            continue
        existing = index.get(candidate.phone)
        if existing is None:
            index[candidate.phone] = candidate
        else:
            existing.merge(candidate)
    return index


def _load_log_candidates(logs_root: Path) -> dict[str, CandidateRecord]:
    index: dict[str, CandidateRecord] = {}
    if not logs_root.exists():
        return index

    for path in logs_root.rglob("*.jsonl"):
        candidate = _make_candidate_from_jsonl(path)
        if not candidate or not candidate.phone:
            continue
        existing = index.get(candidate.phone)
        if existing is None:
            index[candidate.phone] = candidate
        else:
            existing.merge(candidate)
    return index


def _load_checkpoint_candidates(logs_root: Path) -> dict[str, CandidateRecord]:
    index: dict[str, CandidateRecord] = {}
    checkpoints_root = logs_root / "checkpoints"
    if not checkpoints_root.exists():
        return index

    for path in checkpoints_root.glob("register_*.json"):
        candidate = _make_candidate_from_checkpoint(path)
        if not candidate or not candidate.phone:
            continue
        existing = index.get(candidate.phone)
        if existing is None:
            index[candidate.phone] = candidate
        else:
            existing.merge(candidate)
    return index


def _merge_candidate_maps(*maps: dict[str, CandidateRecord]) -> dict[str, CandidateRecord]:
    merged: dict[str, CandidateRecord] = {}
    for candidate_map in maps:
        for phone, candidate in candidate_map.items():
            existing = merged.get(phone)
            if existing is None:
                merged[phone] = candidate
            else:
                existing.merge(candidate)
    return merged


def _fetch_row(cur: sqlite3.Cursor, query: str, params: tuple[Any, ...]) -> sqlite3.Row | None:
    return cur.execute(query, params).fetchone()


def _resolve_account(cur: sqlite3.Cursor, candidate: CandidateRecord) -> sqlite3.Row | None:
    if candidate.backend_account_id:
        row = _fetch_row(cur, "SELECT * FROM accounts WHERE id = ?", (candidate.backend_account_id,))
        if row:
            return row

    for field_name, value in (("sms_phone", candidate.sms_phone or candidate.phone), ("phone", candidate.phone)):
        if value:
            row = _fetch_row(cur, f"SELECT * FROM accounts WHERE {field_name} = ? ORDER BY id DESC LIMIT 1", (value,))
            if row:
                return row

    if candidate.xhs_user_id:
        rows = cur.execute(
            """
            SELECT *
            FROM accounts
            WHERE xhs_user_id = ?
            ORDER BY CASE WHEN sms_phone IS NULL OR TRIM(sms_phone) = '' THEN 1 ELSE 0 END,
                     CASE WHEN phone LIKE '+%' THEN 0 ELSE 1 END,
                     id DESC
            LIMIT 1
            """,
            (candidate.xhs_user_id,),
        ).fetchall()
        if rows:
            return rows[0]
    return None


def _resolve_device(cur: sqlite3.Cursor, candidate: CandidateRecord, account_row: sqlite3.Row | None) -> sqlite3.Row | None:
    device_ids = [candidate.backend_device_id]
    if account_row is not None:
        device_ids.append(account_row["device_id"])
    for device_id in device_ids:
        if device_id:
            row = _fetch_row(cur, "SELECT * FROM devices WHERE id = ?", (device_id,))
            if row:
                return row

    for device_name in (candidate.backend_device_name, candidate.device_name):
        if device_name:
            row = _fetch_row(cur, "SELECT * FROM devices WHERE device_name = ? ORDER BY id DESC LIMIT 1", (device_name,))
            if row:
                return row
    return None


def _observation_exists(cur: sqlite3.Cursor, account_id: int, proxy_ip: str) -> bool:
    row = _fetch_row(
        cur,
        """
        SELECT 1
        FROM account_profile_observations
        WHERE account_id = ?
          AND source = ?
          AND observed_ip = ?
        LIMIT 1
        """,
        (account_id, BACKFILL_SOURCE, proxy_ip),
    )
    return row is not None


def _insert_observation(cur: sqlite3.Cursor, account_row: sqlite3.Row, device_row: sqlite3.Row | None, candidate: CandidateRecord) -> None:
    payload = {
        "recovered": True,
        "source_types": candidate.evidence_types,
        "evidence_paths": candidate.evidence_paths,
        "registration_phone": candidate.phone,
        "sms_phone": candidate.sms_phone,
        "xhs_user_id": candidate.xhs_user_id,
        "proxy_city": candidate.proxy_city,
        "previous_proxy_ip": candidate.previous_proxy_ip,
        "proxy_order_id": candidate.proxy_order_id,
        "backend_account_id": candidate.backend_account_id,
        "backend_device_id": candidate.backend_device_id,
        "backend_device_name": candidate.backend_device_name,
        "device_name": candidate.device_name,
        "notes": candidate.notes,
    }

    cur.execute(
        """
        INSERT INTO account_profile_observations (
            account_id,
            source,
            observed_name,
            observed_display_name,
            observed_nickname,
            observed_xhs_user_id,
            observed_ip,
            proxy_region,
            device_id,
            observed_at,
            payload_json,
            created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        """,
        (
            account_row["id"],
            BACKFILL_SOURCE,
            account_row["nickname"],
            account_row["display_name"],
            candidate.nickname or account_row["nickname"],
            candidate.xhs_user_id or account_row["xhs_user_id"],
            candidate.proxy_ip,
            candidate.proxy_region or candidate.proxy_city,
            device_row["id"] if device_row else account_row["device_id"],
            candidate.observed_at or CURRENT_TIMESTAMP_SQL,
            json.dumps(payload, ensure_ascii=False),
        ),
    )


def _update_account(cur: sqlite3.Cursor, account_row: sqlite3.Row, candidate: CandidateRecord) -> bool:
    updates: dict[str, Any] = {}

    if not _clean_phone(account_row["sms_phone"]) and candidate.sms_phone:
        updates["sms_phone"] = candidate.sms_phone
    if not _clean_str(account_row["xhs_user_id"]) and candidate.xhs_user_id:
        updates["xhs_user_id"] = candidate.xhs_user_id
    if _should_fill_public_ip(account_row["current_ip"], candidate.proxy_ip):
        updates["current_ip"] = candidate.proxy_ip
    if (not _clean_str(account_row["proxy_region"])) and (candidate.proxy_region or candidate.proxy_city):
        updates["proxy_region"] = candidate.proxy_region or candidate.proxy_city

    if not updates:
        return False

    columns = ", ".join(f"{key} = ?" for key in updates)
    params = list(updates.values()) + [account_row["id"]]
    cur.execute(f"UPDATE accounts SET {columns}, updated_at = CURRENT_TIMESTAMP WHERE id = ?", params)
    return True


def _update_device(
    cur: sqlite3.Cursor,
    device_row: sqlite3.Row | None,
    candidate: CandidateRecord,
    account_row: sqlite3.Row | None,
) -> bool:
    if device_row is None:
        return False

    current_account_id = _coerce_int(device_row["current_account_id"])
    if account_row is not None and current_account_id not in (None, account_row["id"]):
        return False

    updates: dict[str, Any] = {}
    if _should_fill_public_ip(device_row["proxy_ip"], candidate.proxy_ip):
        updates["proxy_ip"] = candidate.proxy_ip
    if (not _clean_str(device_row["proxy_region"])) and (candidate.proxy_region or candidate.proxy_city):
        updates["proxy_region"] = candidate.proxy_region or candidate.proxy_city

    if not updates:
        return False

    columns = ", ".join(f"{key} = ?" for key in updates)
    params = list(updates.values()) + [device_row["id"]]
    cur.execute(f"UPDATE devices SET {columns}, updated_at = CURRENT_TIMESTAMP WHERE id = ?", params)
    return True


CURRENT_TIMESTAMP_SQL = datetime.now(LOCAL_TZ).strftime("%Y-%m-%d %H:%M:%S")


def run_backfill(db_path: Path, reports_path: Path, logs_root: Path, dry_run: bool = False) -> dict[str, Any]:
    report_candidates = _load_report_index(reports_path)
    jsonl_candidates = _load_log_candidates(logs_root)
    checkpoint_candidates = _load_checkpoint_candidates(logs_root)
    merged_candidates = _merge_candidate_maps(report_candidates, jsonl_candidates, checkpoint_candidates)

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()

    stats = {
        "candidate_count": len(merged_candidates),
        "matched_accounts": 0,
        "inserted_observations": 0,
        "updated_accounts": 0,
        "updated_devices": 0,
        "unmatched_candidates": [],
        "skipped_existing_observations": 0,
    }

    for phone, candidate in sorted(merged_candidates.items()):
        if not candidate.proxy_ip:
            continue
        account_row = _resolve_account(cur, candidate)
        if account_row is None:
            stats["unmatched_candidates"].append({
                "phone": phone,
                "xhs_user_id": candidate.xhs_user_id,
                "proxy_ip": candidate.proxy_ip,
            })
            continue

        stats["matched_accounts"] += 1
        device_row = _resolve_device(cur, candidate, account_row)

        if not _observation_exists(cur, account_row["id"], candidate.proxy_ip):
            if not dry_run:
                _insert_observation(cur, account_row, device_row, candidate)
            stats["inserted_observations"] += 1
        else:
            stats["skipped_existing_observations"] += 1

        if _update_account(cur, account_row, candidate):
            stats["updated_accounts"] += 1

        if _update_device(cur, device_row, candidate, account_row):
            stats["updated_devices"] += 1

    missing_public_ip_accounts = cur.execute(
        """
        SELECT id, phone, sms_phone, xhs_user_id
        FROM accounts
        WHERE phone LIKE '+%'
        ORDER BY id
        """
    ).fetchall()

    post_missing = []
    for row in missing_public_ip_accounts:
        phone = _clean_phone(row["sms_phone"] or row["phone"])
        current_ip = _fetch_row(cur, "SELECT current_ip FROM accounts WHERE id = ?", (row["id"],))
        if current_ip is None or not _parse_public_ip(current_ip["current_ip"]):
            post_missing.append({
                "id": row["id"],
                "phone": phone,
                "xhs_user_id": row["xhs_user_id"],
            })

    stats["accounts_still_missing_public_ip"] = post_missing

    if dry_run:
        conn.rollback()
    else:
        conn.commit()
    conn.close()
    return stats


def main() -> None:
    parser = argparse.ArgumentParser(description="从历史 run-logs / checkpoint / reports 回填注册期真实代理 IP")
    parser.add_argument("--db", type=Path, default=_default_db_path())
    parser.add_argument("--reports", type=Path, default=_default_reports_path())
    parser.add_argument("--logs-root", type=Path, default=_default_logs_root())
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    summary = run_backfill(
        db_path=args.db,
        reports_path=args.reports,
        logs_root=args.logs_root,
        dry_run=args.dry_run,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
