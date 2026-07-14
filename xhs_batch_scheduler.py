#!/usr/bin/env python3
from __future__ import annotations

import argparse
import asyncio
import contextlib
import copy
import json
import random
import shlex
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT_DIR / 'backend'))

from app.config import get_settings  # noqa: E402
from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402
from app.services.moyunteng_endpoint_resolver import resolve_host_api_config  # noqa: E402
from app.services.proxy_order_lease_service import ProxyOrderLeaseService  # noqa: E402
from app.services.register_slot_binding_service import collect_register_slot_bindings  # noqa: E402
from app.services.xhs_cloud_safety import is_registered_cloud  # noqa: E402
from app.services.xhs_persona_service import XHSPersonaService  # noqa: E402
from app.services.xhs_profile_history import XHSProfileHistory  # noqa: E402
from app.services.xhs_proxy_reuse_guard import XHSProxyReuseGuard  # noqa: E402
from app.services.xhs_registration_pipeline import CANGHAI_PROXY_CACHE_FILE, XHSRegistrationPipeline  # noqa: E402

FINAL_JOB_STATES = {'success', 'failed_final'}
DEFAULT_JSHOOK_COMMAND = str(ROOT_DIR / 'jshook') if (ROOT_DIR / 'jshook').exists() else f'python3 {ROOT_DIR / "jshook.py"}'
_KEEP = object()


def _is_truthy(value: Any) -> bool:
    return str(value or '').strip().lower() in {'1', 'true', 'yes', 'on', 'ai', 'openai', 'hybrid'}


def now_ts() -> float:
    return time.time()


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _clone_jsonable(value: Any) -> Any:
    # [优化点：用于在锁内快速复制可 JSON 化状态，避免锁外对象继续变化导致持久化快照失真]
    try:
        return json.loads(json.dumps(value, ensure_ascii=False))
    except Exception:
        return copy.deepcopy(value)


@dataclass
class SlotBinding:
    slot: int
    order_id: Optional[int] = None
    name: str = ''
    device_name: str = ''
    device_ip: str = ''
    api_port: Optional[int] = None
    adb_port: Optional[int] = None
    api_version: str = 'v3'
    ensure_running: bool = False
    host_api_url: str = ''
    proxy_endpoint: str = ''
    proxy_username: str = ''
    proxy_password: str = ''
    pipeline_overrides: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, payload: Dict[str, Any]) -> 'SlotBinding':
        known = {
            'slot', 'order_id', 'name',
            'device_name', 'device_ip', 'api_port', 'adb_port', 'api_version', 'ensure_running',
            'host_api_url', 'proxy_endpoint', 'proxy_username', 'proxy_password', 'pipeline_overrides',
        }
        overrides = dict(payload.get('pipeline_overrides') or {})
        for key, value in payload.items():
            if key not in known:
                overrides[key] = value
        order_id = payload.get('order_id')
        try:
            order_id = int(order_id) if order_id is not None else None
        except Exception:
            order_id = None
        if order_id is not None and order_id <= 0:
            order_id = None
        api_port = payload.get('api_port')
        adb_port = payload.get('adb_port')
        try:
            api_port = int(api_port) if api_port is not None else None
        except Exception:
            api_port = None
        try:
            adb_port = int(adb_port) if adb_port is not None else None
        except Exception:
            adb_port = None
        return cls(
            slot=int(payload['slot']),
            order_id=order_id,
            name=str(payload.get('name') or ''),
            device_name=str(payload.get('device_name') or ''),
            device_ip=str(payload.get('device_ip') or ''),
            api_port=api_port,
            adb_port=adb_port,
            api_version=str(payload.get('api_version') or 'v3'),
            ensure_running=bool(payload.get('ensure_running', False)),
            host_api_url=str(payload.get('host_api_url') or ''),
            proxy_endpoint=str(payload.get('proxy_endpoint') or ''),
            proxy_username=str(payload.get('proxy_username') or ''),
            proxy_password=str(payload.get('proxy_password') or ''),
            pipeline_overrides=overrides,
        )


@dataclass
class SlotRuntime:
    slot: int
    order_id: Optional[int] = None
    state: str = 'idle'
    running_job_id: Optional[str] = None
    success_count: int = 0
    failure_count: int = 0
    consecutive_failures: int = 0
    cooldown_until: float = 0.0
    last_error: str = ''
    updated_at: str = field(default_factory=now_iso)


@dataclass
class OrderRuntime:
    order_id: int
    state: str = 'idle'
    leased_job_id: Optional[str] = None
    leased_slot: Optional[int] = None
    last_proxy_ip: str = ''
    last_error: str = ''
    failure_count: int = 0
    consecutive_failures: int = 0
    cooldown_until: float = 0.0
    candidate_ips: List[str] = field(default_factory=list)
    active_candidate_ips: List[str] = field(default_factory=list)
    bandwidth_labels: List[str] = field(default_factory=list)
    updated_at: str = field(default_factory=now_iso)


@dataclass
class Job:
    job_id: str
    seq: int
    state: str = 'pending'
    attempt: int = 0
    slot: Optional[int] = None
    order_id: Optional[int] = None
    error: str = ''
    next_retry_at: float = 0.0
    started_at: Optional[str] = None
    started_ts: Optional[float] = None
    finished_at: Optional[str] = None
    finished_ts: Optional[float] = None
    log_file: str = ''
    xhs_user_id: str = ''
    nickname: str = ''
    registration_phone: str = ''
    proxy_public_ip: str = ''
    persona_plan: Dict[str, Any] = field(default_factory=dict)
    result: Dict[str, Any] = field(default_factory=dict)

    @property
    def duration_seconds(self) -> Optional[float]:
        if self.started_ts is None or self.finished_ts is None:
            return None
        return max(0.0, round(self.finished_ts - self.started_ts, 3))


class SchedulerStateStore:
    # [优化点：状态存储改为“内存排队 + 后台批量 flush”，彻底移除热路径上的 sqlite commit]
    def __init__(self, db_path: Path, *, run_id: str, run_dir: Path, config: Dict[str, Any]):
        self.db_path = db_path
        self.run_id = run_id
        self.run_dir = run_dir
        self._initial_config_json = json.dumps(config, ensure_ascii=False)
        self.conn: Optional[sqlite3.Connection] = None
        self._queue_lock = asyncio.Lock()
        self._open_lock = asyncio.Lock()
        self._flush_lock = asyncio.Lock()
        self._db_lock = threading.Lock()
        self._dirty_event: Optional[asyncio.Event] = None
        self._pending_jobs: Dict[str, tuple[Any, ...]] = {}
        self._pending_slots: Dict[int, tuple[Any, ...]] = {}
        self._pending_orders: Dict[int, tuple[Any, ...]] = {}
        self._pending_events: List[tuple[Any, ...]] = []
        self._pending_run_summary: Optional[tuple[str, str]] = None

    def bind_dirty_event(self, dirty_event: asyncio.Event) -> None:
        self._dirty_event = dirty_event

    async def open(self) -> None:
        if self.conn is not None:
            return
        async with self._open_lock:
            if self.conn is not None:
                return
            await asyncio.to_thread(self._open_sync)

    def _open_sync(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        self.conn = conn
        self._init_schema_sync()
        self._upsert_run_sync(self._initial_config_json, json.dumps({}, ensure_ascii=False))
        conn.commit()

    def _init_schema_sync(self) -> None:
        assert self.conn is not None
        self.conn.executescript(
            '''
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                run_dir TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                config_json TEXT NOT NULL,
                summary_json TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS jobs (
                run_id TEXT NOT NULL,
                job_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                state TEXT NOT NULL,
                attempt INTEGER NOT NULL,
                slot INTEGER,
                order_id INTEGER,
                error TEXT,
                next_retry_at REAL,
                started_at TEXT,
                started_ts REAL,
                finished_at TEXT,
                finished_ts REAL,
                log_file TEXT,
                xhs_user_id TEXT,
                nickname TEXT,
                registration_phone TEXT,
                proxy_public_ip TEXT,
                result_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (run_id, job_id)
            );

            CREATE TABLE IF NOT EXISTS slot_runtime (
                run_id TEXT NOT NULL,
                slot INTEGER NOT NULL,
                order_id INTEGER,
                state TEXT NOT NULL,
                running_job_id TEXT,
                success_count INTEGER NOT NULL,
                failure_count INTEGER NOT NULL,
                consecutive_failures INTEGER NOT NULL,
                cooldown_until REAL NOT NULL,
                last_error TEXT,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (run_id, slot)
            );

            CREATE TABLE IF NOT EXISTS order_runtime (
                run_id TEXT NOT NULL,
                order_id INTEGER NOT NULL,
                state TEXT NOT NULL,
                leased_job_id TEXT,
                leased_slot INTEGER,
                last_proxy_ip TEXT,
                last_error TEXT,
                failure_count INTEGER NOT NULL,
                consecutive_failures INTEGER NOT NULL,
                cooldown_until REAL NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY (run_id, order_id)
            );

            CREATE TABLE IF NOT EXISTS events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT NOT NULL,
                ts TEXT NOT NULL,
                slot INTEGER,
                job_id TEXT,
                level TEXT NOT NULL,
                event_type TEXT NOT NULL,
                message TEXT NOT NULL,
                payload_json TEXT NOT NULL
            );
            '''
        )

    def _upsert_run_sync(self, config_json: str, summary_json: str) -> None:
        assert self.conn is not None
        timestamp = now_iso()
        self.conn.execute(
            '''
            INSERT INTO runs (run_id, run_dir, created_at, updated_at, config_json, summary_json)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(run_id) DO UPDATE SET
                updated_at = excluded.updated_at,
                config_json = excluded.config_json,
                summary_json = excluded.summary_json
            ''',
            (
                self.run_id,
                str(self.run_dir),
                timestamp,
                timestamp,
                config_json,
                summary_json,
            ),
        )

    def _serialize_job(self, job: Job) -> tuple[Any, ...]:
        result_payload = _clone_jsonable(job.result)
        if job.persona_plan:
            result_payload.setdefault('_scheduler_persona_plan', _clone_jsonable(job.persona_plan))
        return (
            self.run_id,
            job.job_id,
            job.seq,
            job.state,
            job.attempt,
            job.slot,
            job.order_id,
            job.error,
            job.next_retry_at,
            job.started_at,
            job.started_ts,
            job.finished_at,
            job.finished_ts,
            job.log_file,
            job.xhs_user_id,
            job.nickname,
            job.registration_phone,
            job.proxy_public_ip,
            json.dumps(result_payload, ensure_ascii=False),
            now_iso(),
        )

    def _serialize_slot(self, runtime: SlotRuntime) -> tuple[Any, ...]:
        return (
            self.run_id,
            runtime.slot,
            runtime.order_id,
            runtime.state,
            runtime.running_job_id,
            runtime.success_count,
            runtime.failure_count,
            runtime.consecutive_failures,
            runtime.cooldown_until,
            runtime.last_error,
            runtime.updated_at,
        )

    def _serialize_order(self, runtime: OrderRuntime) -> tuple[Any, ...]:
        return (
            self.run_id,
            runtime.order_id,
            runtime.state,
            runtime.leased_job_id,
            runtime.leased_slot,
            runtime.last_proxy_ip,
            runtime.last_error,
            runtime.failure_count,
            runtime.consecutive_failures,
            runtime.cooldown_until,
            runtime.updated_at,
        )

    async def upsert_job(self, job: Job) -> None:
        row = self._serialize_job(job)
        async with self._queue_lock:
            self._pending_jobs[job.job_id] = row
        if self._dirty_event is not None:
            self._dirty_event.set()

    async def upsert_slot(self, runtime: SlotRuntime) -> None:
        row = self._serialize_slot(runtime)
        async with self._queue_lock:
            self._pending_slots[runtime.slot] = row
        if self._dirty_event is not None:
            self._dirty_event.set()

    async def upsert_order(self, runtime: OrderRuntime) -> None:
        row = self._serialize_order(runtime)
        async with self._queue_lock:
            self._pending_orders[runtime.order_id] = row
        if self._dirty_event is not None:
            self._dirty_event.set()

    async def append_event(
        self,
        *,
        slot: Optional[int],
        job_id: Optional[str],
        level: str,
        event_type: str,
        message: str,
        payload: Optional[Dict[str, Any]] = None,
    ) -> None:
        row = (
            self.run_id,
            now_iso(),
            slot,
            job_id,
            level,
            event_type,
            message,
            json.dumps(payload or {}, ensure_ascii=False),
        )
        async with self._queue_lock:
            self._pending_events.append(row)
        if self._dirty_event is not None:
            self._dirty_event.set()

    async def update_run_summary(self, summary: Dict[str, Any], config: Dict[str, Any]) -> None:
        config_json = json.dumps(config, ensure_ascii=False)
        summary_json = json.dumps(summary, ensure_ascii=False)
        async with self._queue_lock:
            self._pending_run_summary = (config_json, summary_json)
        if self._dirty_event is not None:
            self._dirty_event.set()

    async def flush_pending(self) -> None:
        await self.open()
        async with self._flush_lock:
            async with self._queue_lock:
                pending_jobs = list(self._pending_jobs.values())
                pending_slots = list(self._pending_slots.values())
                pending_orders = list(self._pending_orders.values())
                pending_events = list(self._pending_events)
                pending_run_summary = self._pending_run_summary
                self._pending_jobs.clear()
                self._pending_slots.clear()
                self._pending_orders.clear()
                self._pending_events.clear()
                self._pending_run_summary = None

            if not pending_jobs and not pending_slots and not pending_orders and not pending_events and pending_run_summary is None:
                return

            await asyncio.to_thread(
                self._flush_pending_sync,
                pending_jobs,
                pending_slots,
                pending_orders,
                pending_events,
                pending_run_summary,
            )

    def _flush_pending_sync(
        self,
        pending_jobs: List[tuple[Any, ...]],
        pending_slots: List[tuple[Any, ...]],
        pending_orders: List[tuple[Any, ...]],
        pending_events: List[tuple[Any, ...]],
        pending_run_summary: Optional[tuple[str, str]],
    ) -> None:
        assert self.conn is not None
        with self._db_lock:
            with self.conn:
                if pending_jobs:
                    self.conn.executemany(
                        '''
                        INSERT INTO jobs (
                            run_id, job_id, seq, state, attempt, slot, order_id, error, next_retry_at,
                            started_at, started_ts, finished_at, finished_ts, log_file, xhs_user_id,
                            nickname, registration_phone, proxy_public_ip, result_json, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(run_id, job_id) DO UPDATE SET
                            seq = excluded.seq,
                            state = excluded.state,
                            attempt = excluded.attempt,
                            slot = excluded.slot,
                            order_id = excluded.order_id,
                            error = excluded.error,
                            next_retry_at = excluded.next_retry_at,
                            started_at = excluded.started_at,
                            started_ts = excluded.started_ts,
                            finished_at = excluded.finished_at,
                            finished_ts = excluded.finished_ts,
                            log_file = excluded.log_file,
                            xhs_user_id = excluded.xhs_user_id,
                            nickname = excluded.nickname,
                            registration_phone = excluded.registration_phone,
                            proxy_public_ip = excluded.proxy_public_ip,
                            result_json = excluded.result_json,
                            updated_at = excluded.updated_at
                        ''',
                        pending_jobs,
                    )

                if pending_slots:
                    self.conn.executemany(
                        '''
                        INSERT INTO slot_runtime (
                            run_id, slot, order_id, state, running_job_id, success_count, failure_count,
                            consecutive_failures, cooldown_until, last_error, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(run_id, slot) DO UPDATE SET
                            order_id = excluded.order_id,
                            state = excluded.state,
                            running_job_id = excluded.running_job_id,
                            success_count = excluded.success_count,
                            failure_count = excluded.failure_count,
                            consecutive_failures = excluded.consecutive_failures,
                            cooldown_until = excluded.cooldown_until,
                            last_error = excluded.last_error,
                            updated_at = excluded.updated_at
                        ''',
                        pending_slots,
                    )

                if pending_orders:
                    self.conn.executemany(
                        '''
                        INSERT INTO order_runtime (
                            run_id, order_id, state, leased_job_id, leased_slot, last_proxy_ip, last_error,
                            failure_count, consecutive_failures, cooldown_until, updated_at
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(run_id, order_id) DO UPDATE SET
                            state = excluded.state,
                            leased_job_id = excluded.leased_job_id,
                            leased_slot = excluded.leased_slot,
                            last_proxy_ip = excluded.last_proxy_ip,
                            last_error = excluded.last_error,
                            failure_count = excluded.failure_count,
                            consecutive_failures = excluded.consecutive_failures,
                            cooldown_until = excluded.cooldown_until,
                            updated_at = excluded.updated_at
                        ''',
                        pending_orders,
                    )

                if pending_events:
                    self.conn.executemany(
                        '''
                        INSERT INTO events (run_id, ts, slot, job_id, level, event_type, message, payload_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ''',
                        pending_events,
                    )

                if pending_run_summary is not None:
                    config_json, summary_json = pending_run_summary
                    self._upsert_run_sync(config_json, summary_json)

    def close(self) -> None:
        conn = self.conn
        self.conn = None
        if conn is None:
            return
        with self._db_lock:
            try:
                conn.close()
            except Exception:
                pass


class XHSBatchScheduler:
    def __init__(self, config: Dict[str, Any], *, config_path: Path):
        self.config = config
        self.config_path = config_path
        self.settings = get_settings()

        self.scheduler_config = dict(config.get('scheduler') or {})
        self.pipeline_config = dict(config.get('pipeline') or {})
        self.pipeline_defaults = dict(config.get('pipeline_defaults') or {})
        self.job_payloads = self._index_job_payloads(config.get('job_payloads') or [])
        self.use_dynamic_order_pool = bool(config.get('use_dynamic_order_pool'))

        self.slot_bindings = [SlotBinding.from_dict(item) for item in (config.get('slot_bindings') or [])]
        if not self.slot_bindings:
            raise ValueError('配置缺少 slot_bindings')
        self.slot_bindings.sort(key=lambda item: item.slot)
        self.slot_binding_map = {item.slot: item for item in self.slot_bindings}

        raw_order_pool = config.get('order_pool') or []
        order_pool: List[int] = []
        for item in raw_order_pool:
            try:
                order_value = int(item)
            except Exception:
                continue
            if order_value <= 0:
                continue
            if order_value not in order_pool:
                order_pool.append(order_value)
        self.order_pool = order_pool

        self.total_jobs = max(1, int(config.get('total_jobs') or 1))
        self.max_job_attempts = max(1, int(self.scheduler_config.get('max_job_attempts') or 2))
        self.retry_backoff_seconds = [max(1, int(item)) for item in (self.scheduler_config.get('retry_backoff_seconds') or [30, 120])]
        self.slot_cooldown_seconds = max(1, int(self.scheduler_config.get('slot_cooldown_seconds') or 600))
        self.slot_cooldown_failure_threshold = max(1, int(self.scheduler_config.get('slot_cooldown_failure_threshold') or 3))
        self.order_cooldown_seconds = max(1, int(self.scheduler_config.get('order_cooldown_seconds') or 300))
        self.order_cooldown_failure_threshold = max(1, int(self.scheduler_config.get('order_cooldown_failure_threshold') or 2))
        self.poll_interval_seconds = max(0.2, float(self.scheduler_config.get('poll_interval_seconds') or 1.0))
        self.job_start_stagger_seconds = max(
            0.0,
            float(self.scheduler_config.get('job_start_stagger_seconds') or 0.0),
        )
        self.job_timeout_seconds = max(
            60,
            int(
                self.scheduler_config.get('job_timeout_seconds')
                or self.pipeline_config.get('device_attempt_timeout_seconds')
                or 2100
            ),
        )

        self.run_id = self._build_run_id(str(config.get('name') or 'xhs-batch'))
        self.run_dir = ROOT_DIR / 'run-logs' / 'scheduler' / self.run_id
        self._latest_summary_path = ROOT_DIR / 'run-logs' / 'scheduler' / 'latest_run.json'
        self._config_snapshot_path = self.run_dir / 'config.snapshot.json'
        self._plan_path = self.run_dir / 'plan.json'
        self._summary_path = self.run_dir / 'summary.json'
        self._state_db_path = self.run_dir / 'scheduler_state.db'

        configured_host_api_url = str(
            self.pipeline_config.get('host_api_url')
            or self.scheduler_config.get('host_api_url')
            or config.get('host_api_url')
            or ''
        ).strip()
        configured_host_ip = str(
            self.pipeline_config.get('host_ip')
            or self.scheduler_config.get('host_ip')
            or config.get('host_ip')
            or ''
        ).strip()
        if not configured_host_api_url:
            binding_host_api_urls = {
                str((binding.pipeline_overrides or {}).get('host_api_url') or '').strip()
                for binding in self.slot_bindings
                if str((binding.pipeline_overrides or {}).get('host_api_url') or '').strip()
            }
            if len(binding_host_api_urls) == 1:
                configured_host_api_url = next(iter(binding_host_api_urls))
        host_api_config = resolve_host_api_config(
            host_api_url=configured_host_api_url or None,
            host_ip=configured_host_ip or None,
            timeout=max(int(self.settings.MYT_HOST_API_TIMEOUT), 20),
        )
        self.host_api = MoyuntengHostAPI(
            host_api_config.base_url,
            timeout=int(host_api_config.timeout),
        )
        self.host_api_config = host_api_config

        self.jobs: List[Job] = [Job(job_id=f'job-{seq:03d}', seq=seq) for seq in range(1, self.total_jobs + 1)]
        for job in self.jobs:
            target_slot = self._extract_payload_slot(self.job_payloads.get(int(job.seq)) or {})
            if target_slot is not None:
                job.slot = target_slot
        self.slot_runtime: Dict[int, SlotRuntime] = {
            binding.slot: SlotRuntime(slot=binding.slot, order_id=binding.order_id)
            for binding in self.slot_bindings
        }

        configured_order_ids: List[int] = []
        if self.use_dynamic_order_pool:
            configured_order_ids.extend(self.order_pool)
        else:
            for binding in self.slot_bindings:
                if binding.order_id is not None and binding.order_id not in configured_order_ids:
                    configured_order_ids.append(binding.order_id)
        self.order_runtime: Dict[int, OrderRuntime] = {
            order_id: OrderRuntime(order_id=order_id)
            for order_id in configured_order_ids
        }

        self.proxy_binding_status: Dict[str, Any] = {}
        self.preflight_checks: Dict[str, Any] = {}
        self._used_proxy_ips: set[str] = set()
        self._last_proxy_ip_by_order: Dict[int, str] = {}

        self.state_store = SchedulerStateStore(
            self._state_db_path,
            run_id=self.run_id,
            run_dir=self.run_dir,
            config=self.config,
        )
        self._state_lock = asyncio.Lock()
        self._summary_dirty = asyncio.Event()
        self.state_store.bind_dirty_event(self._summary_dirty)
        self._summary_task: Optional[asyncio.Task[Any]] = None
        self._proxy_status_task: Optional[asyncio.Task[Any]] = None
        self._summary_flush_lock = asyncio.Lock()
        self._stop_requested = False
        self._initialized = False
        self._closed = False
        self._last_proxy_status_refresh_at = 0.0
        self._next_claim_available_at = 0.0
        self._slot_last_restart_at: Dict[int, float] = {}
        self._slot_restart_counts: Dict[int, int] = {}
        self._slot_restart_min_interval_seconds = max(
            45.0,
            float(self.scheduler_config.get('slot_restart_min_interval_seconds') or 60.0),
        )
        self._slot_restart_ready_timeout_seconds = max(
            30.0,
            float(self.scheduler_config.get('slot_restart_ready_timeout_seconds') or 120.0),
        )
        self._slot_restart_stable_checks = max(
            1,
            int(self.scheduler_config.get('slot_restart_stable_checks') or 2),
        )
        self._proxy_status_refresh_interval_seconds = max(
            2.0,
            float(self.scheduler_config.get('proxy_status_refresh_interval_seconds') or 10.0),
        )
        self._persona_pool: List[Dict[str, Any]] = []
        self._persona_pool_lock = asyncio.Lock()
        self._persona_pool_last_fill_error: str = ''
        self._persona_pool_last_fill_at: float = 0.0
        self._persona_pool_target_size: int = 0
        self._persona_pool_min_buffer: int = 0
        self._persona_pool_refill_chunk_size: int = 0
        self._persona_pool_refill_interval_seconds: float = max(
            2.0,
            float(self.scheduler_config.get('persona_pool_refill_interval_seconds') or 6.0),
        )
        self._persona_pool_task: Optional[asyncio.Task[Any]] = None

    @staticmethod
    def _index_job_payloads(raw_payloads: Any) -> Dict[int, Dict[str, Any]]:
        if not isinstance(raw_payloads, list):
            return {}
        indexed: Dict[int, Dict[str, Any]] = {}
        for fallback_seq, item in enumerate(raw_payloads, start=1):
            if not isinstance(item, dict):
                continue
            try:
                seq = int(item.get('seq') or item.get('job_seq') or fallback_seq)
            except Exception:
                seq = fallback_seq
            if seq <= 0:
                continue
            payload = dict(item)
            payload.pop('seq', None)
            payload.pop('job_seq', None)
            indexed[seq] = payload
        return indexed

    @staticmethod
    def _extract_payload_slot(payload: Dict[str, Any]) -> Optional[int]:
        for key in ('slot', 'target_slot', 'slot_index', 'target_index'):
            try:
                value = payload.get(key)
                if value not in (None, ''):
                    return int(value)
            except Exception:
                continue
        return None

    @staticmethod
    def _build_run_id(label: str) -> str:
        safe = ''.join(ch if ch.isalnum() or ch in {'-', '_'} else '-' for ch in label).strip('-_') or 'xhs-batch'
        return f"{datetime.now().strftime('%Y%m%d_%H%M%S')}_{safe}"

    @staticmethod
    def _clone_job(job: Job) -> Job:
        return replace(job, result=_clone_jsonable(job.result))

    @staticmethod
    def _clone_slot_runtime(runtime: SlotRuntime) -> SlotRuntime:
        return replace(runtime)

    @staticmethod
    def _clone_order_runtime(runtime: OrderRuntime) -> OrderRuntime:
        return OrderRuntime(
            order_id=runtime.order_id,
            state=runtime.state,
            leased_job_id=runtime.leased_job_id,
            leased_slot=runtime.leased_slot,
            last_proxy_ip=runtime.last_proxy_ip,
            last_error=runtime.last_error,
            failure_count=runtime.failure_count,
            consecutive_failures=runtime.consecutive_failures,
            cooldown_until=runtime.cooldown_until,
            candidate_ips=list(runtime.candidate_ips),
            active_candidate_ips=list(runtime.active_candidate_ips),
            bandwidth_labels=list(runtime.bandwidth_labels),
            updated_at=runtime.updated_at,
        )

    @staticmethod
    def _write_text_sync(path: Path, payload: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(payload, encoding='utf-8')

    @staticmethod
    def _read_json_sync(path: Path) -> Any:
        return json.loads(path.read_text(encoding='utf-8'))

    @staticmethod
    def _extract_host_port(item: Dict[str, Any], container_port: str) -> Optional[int]:
        bindings = (item.get('portBindings') or {}).get(container_port) or []
        if not bindings:
            return None
        try:
            return int(bindings[0].get('HostPort'))
        except Exception:
            return None

    @staticmethod
    def _extract_slot_index(item: Dict[str, Any]) -> Optional[int]:
        value = item.get('indexNum') or item.get('index_num')
        try:
            return int(value)
        except Exception:
            return None

    def _summarize_cloud(self, item: Dict[str, Any]) -> Dict[str, Any]:
        api_port = self._extract_host_port(item, '9082/tcp') or self._extract_host_port(item, '3001/tcp')
        adb_port = self._extract_host_port(item, '5555/tcp')
        if not api_port:
            raise RuntimeError(f'云机缺少 api_port: {item.get("name")}')
        return {
            'cloud_name': item.get('name'),
            'slot': self._extract_slot_index(item),
            'host_ip': self.settings.MYT_HOST_IP,
            'runtime_ip': item.get('ip'),
            'api_port': api_port,
            'adb_port': adb_port,
            'api_version': 'v3',
            'v3_bridged_mode': bool(api_port == 9082),
        }

    async def initialize(self) -> None:
        if self._initialized:
            return

        # [优化点：目录创建改为 to_thread，避免事件循环里直接做同步文件系统操作]
        await asyncio.to_thread(self.run_dir.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(self._latest_summary_path.parent.mkdir, parents=True, exist_ok=True)

        await self.state_store.open()
        await self._refresh_proxy_binding_status(force=True)
        self.preflight_checks = await self._build_preflight_checks()
        await self._prepare_persona_pool()

        config_payload = json.dumps(self.config, ensure_ascii=False, indent=2)
        plan_payload = json.dumps(self._build_plan(), ensure_ascii=False, indent=2)
        await asyncio.gather(
            asyncio.to_thread(self._write_text_sync, self._config_snapshot_path, config_payload),
            asyncio.to_thread(self._write_text_sync, self._plan_path, plan_payload),
        )

        for job in self.jobs:
            await self.state_store.upsert_job(self._clone_job(job))
        for runtime in self.slot_runtime.values():
            await self.state_store.upsert_slot(self._clone_slot_runtime(runtime))
        for runtime in self.order_runtime.values():
            await self.state_store.upsert_order(self._clone_order_runtime(runtime))

        self._summary_task = asyncio.create_task(self._summary_flusher(), name='scheduler-summary-flusher')
        self._proxy_status_task = asyncio.create_task(
            self._proxy_status_refresher(),
            name='scheduler-proxy-status-refresher',
        )
        self._initialized = True
        self._summary_dirty.set()
        await self._write_summary_snapshot()

    async def _prepare_persona_pool(self) -> None:
        profile_cfg = dict(self.pipeline_config.get('post_register_profile') or {})
        if not bool(profile_cfg.get('enabled', False)):
            return
        if bool(profile_cfg.get('skip_avatar', False)) and bool(profile_cfg.get('skip_nickname', False)):
            return

        target_size = max(len(self.jobs), len(self.slot_bindings), 1)
        initial_size = max(1, min(target_size, max(len(self.slot_bindings) * 4, 12)))
        self._persona_pool_target_size = target_size
        self._persona_pool_min_buffer = max(initial_size, min(target_size, max(len(self.slot_bindings) * 4, 12)))
        self._persona_pool_refill_chunk_size = max(4, min(target_size, max(len(self.slot_bindings) * 3, 10)))
        gender = str(profile_cfg.get('gender') or 'female').strip()
        age_range = str(profile_cfg.get('age_range') or '25-28').strip()
        keyword_text = str(profile_cfg.get('keyword_text') or '生活日常,家居,苏州,美食,通勤,周末').strip()
        artifact_dir = self.run_dir / 'persona_pool'


        def _generate_fast_nicknames(count: int) -> List[str]:
            from app.services.xhs_nickname_generator import XHSNicknameGenerator

            requested = max(1, int(count or 1))
            values = XHSNicknameGenerator.generate_batch(
                count=requested,
                mode='fragmented',
                gender=gender,
                age_range=age_range,
                keyword_text=keyword_text,
                remember_history=False,
            )
            XHSProfileHistory.remember_nicknames(values)
            return values

        def _collect_local_avatar_paths_fallback(
            limit: int,
            *,
            exclude_avatar_keys: Optional[List[str]] = None,
        ) -> List[Dict[str, Any]]:
            from app.services.xhs_avatar_provider import XHSAvatarProvider

            avatar_cache_root = ROOT_DIR / 'run-logs' / 'profile-pools' / 'avatar-cache'
            allowed_suffixes = {'.jpg', '.jpeg', '.png', '.webp'}
            candidates: List[Path] = []
            if not avatar_cache_root.exists():
                return []
            for candidate in avatar_cache_root.rglob('*'):
                if not candidate.is_file() or candidate.suffix.lower() not in allowed_suffixes:
                    continue
                candidates.append(candidate.resolve())
            import random

            random.Random().shuffle(candidates)
            blocked_index = XHSAvatarProvider._build_avatar_key_index([
                *(exclude_avatar_keys or []),
            ])
            selected: List[Dict[str, Any]] = []
            for candidate in candidates:
                try:
                    avatar_key = XHSAvatarProvider._image_fingerprint(candidate.read_bytes())
                except Exception:
                    continue
                if not avatar_key or XHSAvatarProvider._avatar_key_conflicts(avatar_key, blocked_index):
                    continue
                XHSAvatarProvider._remember_avatar_key(avatar_key, blocked_index)
                selected.append(
                    {
                        'path': str(candidate),
                        'filename': candidate.name,
                        'source': 'avatar_cache_fallback',
                        'avatar_key': avatar_key,
                        'gender': gender,
                        'age_range': age_range,
                        'tag': '',
                    }
                )
                if len(selected) >= limit:
                    break
            return selected

        def _build_persona_items(count: int) -> List[Dict[str, Any]]:
            from app.services.xhs_nickname_generator import XHSNicknameGenerator
            from app.services.xhs_avatar_pool_service import XHSAvatarPoolService
            from app.services.xhs_avatar_provider import XHSAvatarProvider

            requested_count = max(1, min(int(count or 0), target_size))
            nicknames = _generate_fast_nicknames(requested_count)
            # 正式注册流程优先走本地“头像池索引 + 历史去重”。
            # 如果指定性别/年龄段已用尽，先从本地其它未用头像兜底；只有本地池也不够时才触发网络补货。
            # 这样避免注册启动前卡在头像源网络请求上。
            buffer_target = max(requested_count * 2, self._persona_pool_min_buffer)
            avatar_items = XHSAvatarPoolService.select_batch_sync(
                count=requested_count,
                gender=gender,
                age_range=age_range,
                exclude_avatar_keys=[],
                remember_history=False,
            )
            if len(avatar_items) < requested_count:
                # 指定性别/年龄段头像用尽时，不再阻塞等网络补货；直接从本地头像池的其它未用头像兜底。
                # 这样仍然保持“随机头像 + 历史去重”，但启动速度稳定。
                try:
                    payload = XHSAvatarPoolService._normalize_index_items(
                        XHSAvatarPoolService._load_index_sync()
                    )
                    pool_items = list(payload.get('items') or [])
                    random.Random().shuffle(pool_items)
                    blocked_index = XHSAvatarProvider._build_avatar_key_index([
                        *[
                            str(item.get('avatar_key') or '').strip()
                            for item in avatar_items
                            if str(item.get('avatar_key') or '').strip()
                        ],
                    ])
                    for item in pool_items:
                        if len(avatar_items) >= requested_count:
                            break
                        avatar_key = str(item.get('avatar_key') or '').strip()
                        avatar_path = Path(str(item.get('path') or '')).expanduser()
                        if not avatar_key or not avatar_path.exists():
                            continue
                        if XHSAvatarProvider._avatar_key_conflicts(avatar_key, blocked_index):
                            continue
                        XHSAvatarProvider._remember_avatar_key(avatar_key, blocked_index)
                        fallback_item = dict(item)
                        fallback_item['source'] = str(fallback_item.get('source') or 'avatar_pool_any_gender_fallback')
                        fallback_item['fallback_reason'] = 'requested_gender_age_pool_exhausted'
                        avatar_items.append(fallback_item)
                except Exception as exc:
                    self._persona_pool_last_fill_error = f'头像池跨性别兜底失败: {type(exc).__name__}: {exc}'
                    self._persona_pool_last_fill_at = now_ts()
            if len(avatar_items) < requested_count:
                try:
                    existing_size = len(XHSAvatarPoolService._existing_avatar_keys_from_index_sync())
                    available_size = XHSAvatarPoolService.count_available_sync(
                        gender=gender,
                        age_range=age_range,
                        exclude_avatar_keys=[],
                    )
                    XHSAvatarPoolService._fill_pool_sync(
                        target_size=max(existing_size + max(buffer_target, available_size, requested_count) * 2, existing_size + 80, 160),
                        batch_size=max(requested_count * 2, self._persona_pool_refill_chunk_size),
                        preferred_gender=gender,
                        preferred_age_range=age_range,
                    )
                    avatar_items = XHSAvatarPoolService.select_batch_sync(
                        count=requested_count,
                        gender=gender,
                        age_range=age_range,
                        exclude_avatar_keys=[],
                        remember_history=False,
                    )
                except Exception as exc:
                    self._persona_pool_last_fill_error = f'头像池二次补货失败: {type(exc).__name__}: {exc}'
                    self._persona_pool_last_fill_at = now_ts()
            if len(avatar_items) < requested_count:
                fallback_items = _collect_local_avatar_paths_fallback(
                    requested_count - len(avatar_items),
                    exclude_avatar_keys=[
                        str(item.get('avatar_key') or '').strip()
                        for item in avatar_items
                        if str(item.get('avatar_key') or '').strip()
                    ],
                )
                avatar_items.extend(fallback_items)
                fallback_keys = [
                    str(item.get('avatar_key') or '').strip()
                    for item in fallback_items
                    if str(item.get('avatar_key') or '').strip()
                ]
                if fallback_keys:
                    XHSProfileHistory.remember_avatar_keys(fallback_keys)
            if len(avatar_items) < requested_count:
                raise RuntimeError(f'头像池可用头像不足：需要 {requested_count} 张，实际只有 {len(avatar_items)} 张')
            results: List[Dict[str, Any]] = []
            for index, (nickname, avatar_item) in enumerate(zip(nicknames, avatar_items[:requested_count]), start=1):
                avatar_path = Path(str(avatar_item.get('path') or '')).expanduser().resolve()
                slot_dir = artifact_dir / f'persona_{index:03d}'
                slot_dir.mkdir(parents=True, exist_ok=True)
                local_avatar_path = slot_dir / avatar_path.name
                try:
                    local_avatar_path.write_bytes(avatar_path.read_bytes())
                except Exception:
                    local_avatar_path = avatar_path
                results.append(
                    {
                        'nickname': str(nickname).strip(),
                        'avatar_path': str(avatar_path),
                        'avatar_artifact_path': str(local_avatar_path),
                        'avatar_candidate': {
                            'source': str(avatar_item.get('source') or 'avatar_pool'),
                            'filename': str(avatar_item.get('filename') or avatar_path.name),
                            'path': str(avatar_path),
                            'avatar_key': str(avatar_item.get('avatar_key') or '').strip(),
                            'gender': str(avatar_item.get('gender') or gender).strip(),
                            'age_range': str(avatar_item.get('age_range') or age_range).strip(),
                            'tag': str(avatar_item.get('tag') or '').strip(),
                        },
                        'artifact_dir': str(slot_dir),
                    }
                )
            return results

        async with self._persona_pool_lock:
            if self._persona_pool:
                return
            try:
                self._persona_pool = await asyncio.wait_for(
                    asyncio.to_thread(_build_persona_items, initial_size),
                    timeout=max(10.0, float(self.scheduler_config.get('persona_prepare_timeout_seconds') or 35.0)),
                )
                self._persona_pool_last_fill_error = ''
                self._persona_pool_last_fill_at = now_ts()
            except Exception as exc:
                self._persona_pool = []
                self._persona_pool_last_fill_error = f'{type(exc).__name__}: {exc}'
                self._persona_pool_last_fill_at = now_ts()

        if self._persona_pool_task is None or self._persona_pool_task.done():
            self._ensure_persona_pool_refill_task()

    def _ensure_persona_pool_refill_task(self) -> None:
        if self._persona_pool_target_size <= 0:
            return
        if self._persona_pool_task is None or self._persona_pool_task.done():
            self._persona_pool_task = asyncio.create_task(
                self._persona_pool_refill_loop(),
                name='scheduler-persona-pool-refill',
            )

    async def _persona_pool_refill_loop(self) -> None:
        if self._persona_pool_target_size <= 0:
            return
        while not self._stop_requested and not self._closed:
            await asyncio.sleep(self._persona_pool_refill_interval_seconds)
            try:
                async with self._state_lock:
                    remaining_persona_need = sum(
                        1
                        for job in self.jobs
                        if job.state not in FINAL_JOB_STATES
                        and not job.persona_plan
                        and self._job_requires_persona_plan(job)
                    )
                if remaining_persona_need <= 0:
                    continue
                async with self._persona_pool_lock:
                    current_size = len(self._persona_pool)
                buffer_goal = min(self._persona_pool_min_buffer, max(1, remaining_persona_need))
                if current_size >= buffer_goal:
                    continue
                refill_count = max(
                    1,
                    min(
                        self._persona_pool_refill_chunk_size or 1,
                        self._persona_pool_target_size - current_size,
                        remaining_persona_need - current_size,
                    ),
                )
                if refill_count <= 0:
                    continue
                extra_items = await asyncio.wait_for(
                    asyncio.to_thread(
                        self._build_persona_pool_batch_for_refill,
                        refill_count,
                    ),
                    timeout=max(10.0, float(self.scheduler_config.get('persona_prepare_timeout_seconds') or 35.0)),
                )
                if not extra_items:
                    continue
                async with self._persona_pool_lock:
                    if len(self._persona_pool) < self._persona_pool_target_size:
                        self._persona_pool.extend(extra_items)
                        self._persona_pool_last_fill_error = ''
                        self._persona_pool_last_fill_at = now_ts()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._persona_pool_last_fill_error = f'{type(exc).__name__}: {exc}'
                self._persona_pool_last_fill_at = now_ts()

    def _build_persona_pool_batch_for_refill(self, count: int) -> List[Dict[str, Any]]:
        profile_cfg = dict(self.pipeline_config.get('post_register_profile') or {})
        gender = str(profile_cfg.get('gender') or 'female').strip()
        age_range = str(profile_cfg.get('age_range') or '25-28').strip()
        keyword_text = str(profile_cfg.get('keyword_text') or '生活日常,家居,苏州,美食,通勤,周末').strip()
        artifact_dir = self.run_dir / 'persona_pool'
        return self._build_persona_pool_batch_sync(count, gender, age_range, keyword_text, artifact_dir)

    def _build_persona_pool_batch_sync(
        self,
        count: int,
        gender: str,
        age_range: str,
        keyword_text: str,
        artifact_dir: Path,
    ) -> List[Dict[str, Any]]:
        from app.services.xhs_nickname_generator import XHSNicknameGenerator
        from app.services.xhs_avatar_pool_service import XHSAvatarPoolService
        from app.services.xhs_avatar_provider import XHSAvatarProvider

        requested_count = max(1, int(count or 0))
        def _generate_fast_nicknames(count: int) -> List[str]:
            requested = max(1, int(count or 1))
            values = XHSNicknameGenerator.generate_batch(
                count=requested,
                mode='fragmented',
                gender=gender,
                age_range=age_range,
                keyword_text=keyword_text,
                remember_history=False,
            )
            XHSProfileHistory.remember_nicknames(values)
            return values

        nicknames = _generate_fast_nicknames(requested_count)

        def _select_any_pool_fallback(avatar_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            try:
                payload = XHSAvatarPoolService._normalize_index_items(
                    XHSAvatarPoolService._load_index_sync()
                )
                pool_items = list(payload.get('items') or [])
                random.Random().shuffle(pool_items)
                blocked_index = XHSAvatarProvider._build_avatar_key_index([
                    *[
                        str(item.get('avatar_key') or '').strip()
                        for item in avatar_items
                        if str(item.get('avatar_key') or '').strip()
                    ],
                ])
                for item in pool_items:
                    if len(avatar_items) >= requested_count:
                        break
                    avatar_key = str(item.get('avatar_key') or '').strip()
                    avatar_path = Path(str(item.get('path') or '')).expanduser()
                    if not avatar_key or not avatar_path.exists():
                        continue
                    if XHSAvatarProvider._avatar_key_conflicts(avatar_key, blocked_index):
                        continue
                    XHSAvatarProvider._remember_avatar_key(avatar_key, blocked_index)
                    fallback_item = dict(item)
                    fallback_item['source'] = str(fallback_item.get('source') or 'avatar_pool_any_gender_fallback')
                    fallback_item['fallback_reason'] = 'requested_gender_age_pool_exhausted'
                    avatar_items.append(fallback_item)
            except Exception:
                pass
            return avatar_items

        def _select_cache_fallback(avatar_items: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
            avatar_cache_root = ROOT_DIR / 'run-logs' / 'profile-pools' / 'avatar-cache'
            allowed_suffixes = {'.jpg', '.jpeg', '.png', '.webp'}
            candidates: List[Path] = []
            if avatar_cache_root.exists():
                for candidate in avatar_cache_root.rglob('*'):
                    if candidate.is_file() and candidate.suffix.lower() in allowed_suffixes:
                        candidates.append(candidate.resolve())
            random.Random().shuffle(candidates)
            blocked_index = XHSAvatarProvider._build_avatar_key_index([
                *[str(item.get('avatar_key') or '').strip() for item in avatar_items if str(item.get('avatar_key') or '').strip()],
            ])
            fallback_keys: List[str] = []
            for candidate in candidates:
                if len(avatar_items) >= requested_count:
                    break
                try:
                    avatar_key = XHSAvatarProvider._image_fingerprint(candidate.read_bytes())
                except Exception:
                    continue
                if not avatar_key or XHSAvatarProvider._avatar_key_conflicts(avatar_key, blocked_index):
                    continue
                XHSAvatarProvider._remember_avatar_key(avatar_key, blocked_index)
                fallback_keys.append(avatar_key)
                avatar_items.append({
                    'path': str(candidate),
                    'filename': candidate.name,
                    'source': 'avatar_cache_fallback',
                    'avatar_key': avatar_key,
                    'gender': gender,
                    'age_range': age_range,
                    'tag': '',
                })
            if fallback_keys:
                XHSProfileHistory.remember_avatar_keys(fallback_keys)
            return avatar_items

        # 先直接从本地头像池取；不够时先跨性别/跨年龄兜底，再用缓存兜底。
        # 只有本地完全不够时才触发一次网络补货，避免调度一直 waiting_persona 空转。
        avatar_items = XHSAvatarPoolService.select_batch_sync(
            count=requested_count,
            gender=gender,
            age_range=age_range,
            exclude_avatar_keys=[],
            remember_history=False,
        )
        if len(avatar_items) < requested_count:
            avatar_items = _select_any_pool_fallback(avatar_items)
        if len(avatar_items) < requested_count:
            avatar_items = _select_cache_fallback(avatar_items)

        if len(avatar_items) < requested_count:
            try:
                existing_size = len(XHSAvatarPoolService._existing_avatar_keys_from_index_sync())
                buffer_target = max(requested_count * 2, self._persona_pool_min_buffer or requested_count)
                XHSAvatarPoolService._fill_pool_sync(
                    target_size=max(existing_size + buffer_target * 2, requested_count * 4, 120),
                    batch_size=max(requested_count * 2, self._persona_pool_refill_chunk_size or requested_count),
                    preferred_gender=gender,
                    preferred_age_range=age_range,
                )
                avatar_items = XHSAvatarPoolService.select_batch_sync(
                    count=requested_count,
                    gender=gender,
                    age_range=age_range,
                    exclude_avatar_keys=[],
                    remember_history=False,
                )
                if len(avatar_items) < requested_count:
                    avatar_items = _select_any_pool_fallback(avatar_items)
                if len(avatar_items) < requested_count:
                    avatar_items = _select_cache_fallback(avatar_items)
            except Exception as exc:
                self._persona_pool_last_fill_error = f'头像池补货失败，已尝试本地兜底: {type(exc).__name__}: {exc}'
                self._persona_pool_last_fill_at = now_ts()

        if len(avatar_items) < requested_count:
            raise RuntimeError(f'头像池可用头像不足：需要 {requested_count} 张，实际只有 {len(avatar_items)} 张')

        batch_stamp = int(now_ts() * 1000)
        results: List[Dict[str, Any]] = []
        for index, (nickname, avatar_item) in enumerate(zip(nicknames, avatar_items[:requested_count]), start=1):
            avatar_path = Path(str(avatar_item.get('path') or '')).expanduser().resolve()
            slot_dir = artifact_dir / f'refill_{batch_stamp}_{index:03d}'
            slot_dir.mkdir(parents=True, exist_ok=True)
            local_avatar_path = slot_dir / avatar_path.name
            try:
                local_avatar_path.write_bytes(avatar_path.read_bytes())
            except Exception:
                local_avatar_path = avatar_path
            results.append(
                {
                    'nickname': str(nickname).strip(),
                    'avatar_path': str(avatar_path),
                    'avatar_artifact_path': str(local_avatar_path),
                    'avatar_candidate': {
                        'source': str(avatar_item.get('source') or 'avatar_pool'),
                        'filename': str(avatar_item.get('filename') or avatar_path.name),
                        'path': str(avatar_path),
                        'avatar_key': str(avatar_item.get('avatar_key') or '').strip(),
                        'gender': str(avatar_item.get('gender') or gender).strip(),
                        'age_range': str(avatar_item.get('age_range') or age_range).strip(),
                        'tag': str(avatar_item.get('tag') or '').strip(),
                    },
                    'artifact_dir': str(slot_dir),
                }
            )
        return results

    def request_stop(self) -> None:
        self._stop_requested = True
        self._summary_dirty.set()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True

        summary_task = self._summary_task
        self._summary_task = None
        proxy_status_task = self._proxy_status_task
        self._proxy_status_task = None
        if summary_task is not None and summary_task is not asyncio.current_task():
            summary_task.cancel()
            await asyncio.gather(summary_task, return_exceptions=True)
        if proxy_status_task is not None and proxy_status_task is not asyncio.current_task():
            proxy_status_task.cancel()
            await asyncio.gather(proxy_status_task, return_exceptions=True)
        persona_pool_task = self._persona_pool_task
        self._persona_pool_task = None
        if persona_pool_task is not None and persona_pool_task is not asyncio.current_task():
            persona_pool_task.cancel()
            await asyncio.gather(persona_pool_task, return_exceptions=True)

        with contextlib.suppress(Exception):
            await self.state_store.flush_pending()
        with contextlib.suppress(Exception):
            await self.host_api.close()
        with contextlib.suppress(Exception):
            await asyncio.to_thread(self.state_store.close)

    async def run(self) -> Dict[str, Any]:
        await self.initialize()
        workers = [
            asyncio.create_task(self._slot_worker(binding), name=f'xhs-slot-{binding.slot}')
            for binding in self.slot_bindings
        ]
        try:
            results = await asyncio.gather(*workers, return_exceptions=True)
            for result in results:
                if isinstance(result, Exception) and not isinstance(result, asyncio.CancelledError):
                    self._print(f'worker 异常已隔离: {type(result).__name__}: {result}')
            return await self._write_summary_snapshot()
        finally:
            for worker in workers:
                if not worker.done():
                    worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)
            with contextlib.suppress(Exception):
                await self._write_summary_snapshot()
            await self.close()

    async def _slot_worker(self, binding: SlotBinding) -> None:
        # [优化点：worker 最外层异常隔离，单个槽位崩溃不会向上传播炸毁整个调度器]
        while True:
            try:
                claim = await self._claim_next_job(binding)
                if claim is None:
                    return
                if isinstance(claim, (int, float)):
                    await asyncio.sleep(max(0.1, float(claim)))
                    continue
                await self._execute_job(binding, claim)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                message = f'slot worker crashed: slot={binding.slot} error={type(exc).__name__}: {exc}'
                self._print(message)
                with contextlib.suppress(Exception):
                    await self.state_store.append_event(
                        slot=binding.slot,
                        job_id=None,
                        level='error',
                        event_type='worker',
                        message=message,
                        payload={'traceback': traceback.format_exc()},
                    )
                self._summary_dirty.set()
                await asyncio.sleep(3.0)

    async def _claim_next_job(self, binding: SlotBinding) -> Optional[object]:
        runtime_snapshot: Optional[SlotRuntime] = None
        should_persist_runtime = False
        waiting_message = ''

        async with self._state_lock:
            if self._stop_requested:
                return None

            runtime = self.slot_runtime[binding.slot]
            now_value = now_ts()
            if runtime.cooldown_until > now_value:
                if runtime.state != 'cooldown':
                    runtime.state = 'cooldown'
                    runtime.updated_at = now_iso()
                    runtime_snapshot = self._clone_slot_runtime(runtime)
                    should_persist_runtime = True
                return min(runtime.cooldown_until - now_value, self.poll_interval_seconds)

            if self.job_start_stagger_seconds > 0 and self._next_claim_available_at > now_value:
                return max(
                    self.poll_interval_seconds,
                    min(self._next_claim_available_at - now_value, 5.0),
                )

            runnable_exists = any(
                job.state == 'pending'
                or (
                    job.state == 'retry_wait'
                    and job.next_retry_at <= now_value
                    and self._retry_job_matches_slot(job, binding.slot)
                )
                for job in self.jobs
            )
            if not runnable_exists:
                unfinished = [job for job in self.jobs if job.state not in FINAL_JOB_STATES]
                if not unfinished:
                    return None
                future_retry = [job for job in unfinished if job.state == 'retry_wait']
                if future_retry:
                    next_retry_at = min(job.next_retry_at for job in future_retry)
                    return max(self.poll_interval_seconds, min(next_retry_at - now_value, 5.0))
                return self.poll_interval_seconds

        if should_persist_runtime and runtime_snapshot is not None:
            await self.state_store.upsert_slot(runtime_snapshot)

        # [优化点：所有网络预检都移出 _state_lock，锁只负责内存状态切换]
        if self._binding_missing_required_order(binding):
            await self._update_slot_runtime_waiting(
                binding,
                'blocked_config',
                f'槽位 {binding.slot} 未绑定有效 IP 订单，已禁止领取任务',
            )
            return None

        if not await self._slot_registered_safe(binding):
            await self._update_slot_runtime_waiting(binding, 'blocked', f'槽位 {binding.slot} 命中已注册云机保护，跳过领取')
            return max(self.poll_interval_seconds, 2.0)

        if not await self._slot_device_ready(binding):
            await self._update_slot_runtime_waiting(binding, 'waiting_device', f'槽位 {binding.slot} 设备暂未就绪')
            return self.poll_interval_seconds

        if not await self._slot_proxy_ready(binding):
            await self._update_slot_runtime_waiting(binding, 'waiting_proxy', f'槽位 {binding.slot} 代理资源暂未就绪')
            return self.poll_interval_seconds

        claim_job: Optional[Job] = None
        claim_job_snapshot: Optional[Job] = None
        claim_slot_snapshot: Optional[SlotRuntime] = None
        claim_order_snapshot: Optional[OrderRuntime] = None
        claim_order_id: Optional[int] = None
        deferred_wait_seconds: Optional[float] = None

        async with self._state_lock:
            if self._stop_requested:
                return None

            runtime = self.slot_runtime[binding.slot]
            now_value = now_ts()
            if runtime.cooldown_until > now_value:
                runtime.state = 'cooldown'
                runtime.updated_at = now_iso()
                claim_slot_snapshot = self._clone_slot_runtime(runtime)
                return min(runtime.cooldown_until - now_value, self.poll_interval_seconds)

            if self.job_start_stagger_seconds > 0 and self._next_claim_available_at > now_value:
                return max(
                    self.poll_interval_seconds,
                    min(self._next_claim_available_at - now_value, 5.0),
                )

            due_retry = [
                job
                for job in self.jobs
                if (
                    job.state == 'retry_wait'
                    and job.next_retry_at <= now_value
                    and self._retry_job_matches_slot(job, binding.slot)
                )
            ]
            if due_retry:
                due_retry.sort(key=lambda item: (item.next_retry_at, item.seq))
                job = due_retry[0]
            else:
                pending = [
                    job
                    for job in self.jobs
                    if (
                        job.state == 'pending'
                        and self._retry_job_matches_slot(job, binding.slot)
                        and (
                            self._extract_payload_slot(self.job_payloads.get(int(job.seq)) or {}) in (None, binding.slot)
                        )
                    )
                ]
                if pending:
                    pending.sort(key=lambda item: item.seq)
                    job = pending[0]
                else:
                    unfinished = [job for job in self.jobs if job.state not in FINAL_JOB_STATES]
                    if not unfinished:
                        return None
                    future_retry = [job for job in unfinished if job.state == 'retry_wait']
                    if future_retry:
                        next_retry_at = min(item.next_retry_at for item in future_retry)
                        return max(self.poll_interval_seconds, min(next_retry_at - now_value, 5.0))
                    return self.poll_interval_seconds

            # [稳定性修复] preparing 之前必须先拿到预生成的人设。
            # 否则一旦 claim 后再卡在 persona 生成，job 会长时间停留在 preparing。
            persona_plan_ready = self._assign_persona_plan_from_pool_locked(job)
            if not persona_plan_ready and self._job_requires_persona_plan(job):
                self._ensure_persona_pool_refill_task()
                deferred_wait_seconds = self.poll_interval_seconds
                waiting_message = self._persona_pool_last_fill_error or f'槽位 {binding.slot} 头像/昵称池补货中，稍后自动重试'
            else:
                claim_order_id, claim_order_snapshot = self._acquire_order_for_job_locked(binding, job)
                if self.pipeline_config.get('assign_proxy_before_register') and self._needs_bound_proxy_order() and claim_order_id is None:
                    deferred_wait_seconds = self.poll_interval_seconds
                else:
                    job.attempt += 1
                    job.state = 'preparing'
                    job.slot = binding.slot
                    job.order_id = claim_order_id
                    job.error = ''
                    job.next_retry_at = 0.0
                    job.started_ts = now_value
                    job.started_at = now_iso()
                    job.finished_ts = None
                    job.finished_at = None
                    job.log_file = str(self._job_log_path(binding, job))
                    job.result = {}

                    runtime.state = 'running'
                    runtime.running_job_id = job.job_id
                    runtime.order_id = claim_order_id if self.use_dynamic_order_pool else binding.order_id
                    runtime.last_error = ''
                    runtime.updated_at = now_iso()

                    if self.job_start_stagger_seconds > 0:
                        self._next_claim_available_at = now_value + self.job_start_stagger_seconds

                    claim_job = job
                    claim_job_snapshot = self._clone_job(job)
                    claim_slot_snapshot = self._clone_slot_runtime(runtime)

        if deferred_wait_seconds is not None:
            if claim_order_snapshot is not None:
                await self.state_store.upsert_order(claim_order_snapshot)
                self._summary_dirty.set()
                if claim_order_snapshot.last_error:
                    await self._update_slot_runtime_waiting(
                        binding,
                        'waiting_order',
                        claim_order_snapshot.last_error,
                    )
            elif waiting_message:
                await self._update_slot_runtime_waiting(
                    binding,
                    'waiting_persona',
                    waiting_message,
                )
            return deferred_wait_seconds

        assert claim_job is not None and claim_job_snapshot is not None and claim_slot_snapshot is not None
        await asyncio.to_thread(self._slot_log_dir(binding).mkdir, parents=True, exist_ok=True)
        await self.state_store.upsert_job(claim_job_snapshot)
        await self.state_store.upsert_slot(claim_slot_snapshot)
        if claim_order_snapshot is not None:
            await self.state_store.upsert_order(claim_order_snapshot)
        await self.state_store.append_event(
            slot=binding.slot,
            job_id=claim_job.job_id,
            level='info',
            event_type='scheduler',
            message=f'领取任务 {claim_job.job_id} attempt={claim_job.attempt} slot={binding.slot} order_id={claim_order_id}',
            payload={'slot': binding.slot, 'order_id': claim_order_id, 'attempt': claim_job.attempt},
        )
        self._summary_dirty.set()
        self._print(f'[slot {binding.slot}] 开始 {claim_job.job_id} attempt={claim_job.attempt} order={claim_order_id}')
        return claim_job

    def _job_requires_persona_plan(self, job: Job) -> bool:
        if job.persona_plan:
            return False
        profile_cfg = dict(self.pipeline_config.get('post_register_profile') or {})
        if not bool(profile_cfg.get('enabled', False)):
            return False
        job_payload = self.job_payloads.get(int(job.seq)) or {}
        job_profile = job_payload.get('post_register_profile') if isinstance(job_payload, dict) else None
        if isinstance(job_profile, dict):
            merged_profile = dict(profile_cfg)
            merged_profile.update(job_profile)
            needs_nickname = not bool(merged_profile.get('skip_nickname', False))
            needs_avatar = not bool(merged_profile.get('skip_avatar', False))
            has_nickname = bool(str(merged_profile.get('nickname') or '').strip())
            has_avatar = bool(str(merged_profile.get('avatar_path') or '').strip())
            if (not needs_nickname or has_nickname) and (not needs_avatar or has_avatar):
                return False
        if bool(profile_cfg.get('skip_avatar', False)) and bool(profile_cfg.get('skip_nickname', False)):
            return False
        return True

    def _assign_persona_plan_from_pool_locked(self, job: Job) -> bool:
        if job.persona_plan:
            return True
        if not self._job_requires_persona_plan(job):
            return True
        if not self._persona_pool:
            return False
        import random

        index = random.randrange(len(self._persona_pool))
        job.persona_plan = dict(self._persona_pool.pop(index))
        return True

    @staticmethod
    def _retry_job_matches_slot(job: Job, slot: int) -> bool:
        if job.slot is None:
            return True
        return int(job.slot) == int(slot)

    def _needs_canghai_order_id(self) -> bool:
        if not bool(self.pipeline_config.get('assign_proxy_before_register')):
            return False
        provider = str(self.pipeline_config.get('proxy_provider') or 'benfuip').strip().lower()
        return provider == 'canghaiip'

    def _needs_bound_proxy_order(self) -> bool:
        if not bool(self.pipeline_config.get('assign_proxy_before_register')):
            return False
        provider = str(self.pipeline_config.get('proxy_provider') or 'benfuip').strip().lower()
        return provider in {'canghaiip', 'benfuip'}

    def _binding_missing_required_order(self, binding: SlotBinding) -> bool:
        return (
            self._needs_bound_proxy_order()
            and not self.use_dynamic_order_pool
            and binding.order_id is None
        )

    async def _update_slot_runtime_waiting(self, binding: SlotBinding, state: str, message: str) -> None:
        slot_snapshot: Optional[SlotRuntime] = None
        async with self._state_lock:
            runtime = self.slot_runtime[binding.slot]
            if runtime.running_job_id is None and (runtime.state != state or runtime.last_error != message):
                runtime.state = state
                runtime.last_error = message
                runtime.updated_at = now_iso()
                slot_snapshot = self._clone_slot_runtime(runtime)
        if slot_snapshot is not None:
            await self.state_store.upsert_slot(slot_snapshot)
            self._summary_dirty.set()

    def _acquire_order_for_job_locked(self, binding: SlotBinding, job: Job) -> tuple[Optional[int], Optional[OrderRuntime]]:
        if not self._needs_bound_proxy_order():
            return binding.order_id, None
        now_value = now_ts()

        if not self.use_dynamic_order_pool:
            order_id = binding.order_id
            if order_id is None:
                return None, None
            runtime = self.order_runtime.get(order_id)
            if runtime is None:
                runtime = OrderRuntime(order_id=order_id)
                self.order_runtime[order_id] = runtime
            external_lease = ProxyOrderLeaseService.get_active_lease_sync(order_id)
            if external_lease:
                runtime.state = 'leased'
                runtime.leased_job_id = None
                runtime.leased_slot = None
                runtime.last_error = (
                    "订单已被其他计划占用: "
                    f"{ProxyOrderLeaseService.describe_active_lease(external_lease)}"
                )
                runtime.updated_at = now_iso()
                return None, self._clone_order_runtime(runtime)
            if runtime.cooldown_until > now_value:
                runtime.state = 'cooldown'
                runtime.updated_at = now_iso()
                return None, self._clone_order_runtime(runtime)
            runtime.state = 'leased'
            runtime.leased_job_id = job.job_id
            runtime.leased_slot = binding.slot
            runtime.updated_at = now_iso()
            return order_id, self._clone_order_runtime(runtime)

        active_external_leases = ProxyOrderLeaseService.list_active_leases_sync(self.order_pool)
        candidates: List[OrderRuntime] = []
        for order_id in self.order_pool:
            runtime = self.order_runtime.get(order_id)
            if runtime is None:
                runtime = OrderRuntime(order_id=order_id)
                self.order_runtime[order_id] = runtime
            external_lease = active_external_leases.get(order_id)
            if external_lease:
                runtime.state = 'leased'
                runtime.leased_job_id = None
                runtime.leased_slot = None
                runtime.last_error = (
                    "订单已被其他计划占用: "
                    f"{ProxyOrderLeaseService.describe_active_lease(external_lease)}"
                )
                runtime.updated_at = now_iso()
                continue
            if runtime.leased_job_id is not None:
                continue
            if runtime.cooldown_until > now_value:
                runtime.state = 'cooldown'
                continue
            candidates.append(runtime)

        if not candidates:
            return None, None

        status_orders = {
            int(item.get('order_id')): item
            for item in (self.proxy_binding_status.get('orders') or [])
            if item.get('order_id') not in {None, ''}
        }

        def candidate_sort_key(runtime: OrderRuntime) -> tuple[int, int, str, int]:
            status_item = status_orders.get(runtime.order_id) or {}
            ready = self._is_order_ready_from_status_item(status_item)
            reused_ip = 1 if runtime.last_proxy_ip and runtime.last_proxy_ip in self._used_proxy_ips else 0
            updated_at = runtime.updated_at or ''
            return (0 if ready else 1, reused_ip, updated_at, runtime.order_id)

        candidates.sort(key=candidate_sort_key)
        selected = candidates[0]
        selected.state = 'leased'
        selected.leased_job_id = job.job_id
        selected.leased_slot = binding.slot
        selected.updated_at = now_iso()
        return selected.order_id, self._clone_order_runtime(selected)

    async def _slot_registered_safe(self, binding: SlotBinding) -> bool:
        if bool(self.pipeline_config.get('use_fresh_cloud')):
            return True
        if bool(self.pipeline_config.get('allow_reuse_registered_cloud')):
            return True
        if bool(self.pipeline_config.get('skip_cloud_safety_check')):
            return True

        candidates = [str(binding.device_name or '').strip(), str(binding.name or '').strip()]
        for candidate in candidates:
            if not candidate:
                continue
            # [优化点：同步注册表读取通过 to_thread 包装，避免事件循环阻塞]
            if await asyncio.to_thread(is_registered_cloud, candidate):
                return False
        return True

    async def _slot_device_ready(self, binding: SlotBinding) -> bool:
        if bool(self.pipeline_config.get('use_fresh_cloud')):
            return True

        if binding.ensure_running and binding.device_name:
            with contextlib.suppress(Exception):
                await self._ensure_binding_cloud_running(binding)

        host = str(binding.device_ip or '').strip()
        api_port = binding.api_port
        adb_port = binding.adb_port
        if not host or api_port is None:
            return True

        if not await self._slot_ports_ready(binding, timeout=3.0):
            if binding.ensure_running and binding.device_name:
                restarted = await self._restart_binding_cloud(
                    binding,
                    reason='api_or_adb_port_unreachable',
                    wait_ready=True,
                )
                if not restarted or not await self._slot_ports_ready(binding, timeout=2.0):
                    return False
            else:
                return False

        # 面板/宿主接口的 running 只能说明容器进程存在，不能说明安卓环境和 ADB 已经真正可用。
        # 5/6/7 曾出现 running 但 5555/9082 不可用或 ADB offline 的“假启动”，
        # 这里默认做一次轻量深度检查，避免任务买号后才失败。
        if adb_port is not None and bool(self.pipeline_config.get('slot_deep_ready_check', True)):
            if await asyncio.to_thread(self._slot_adb_deep_ready_sync, host, int(adb_port)):
                return True
            if binding.ensure_running and binding.device_name:
                restarted = await self._restart_binding_cloud(
                    binding,
                    reason='adb_offline_or_shell_probe_failed',
                    wait_ready=True,
                )
                return bool(restarted) and await asyncio.to_thread(self._slot_adb_deep_ready_sync, host, int(adb_port))
            return False
        return True

    async def _slot_ports_ready(self, binding: SlotBinding, *, timeout: float = 3.0) -> bool:
        host = str(binding.device_ip or '').strip()
        if not host or binding.api_port is None:
            return True
        checks = [self._tcp_port_reachable(host, int(binding.api_port), timeout=timeout)]
        if binding.adb_port is not None:
            checks.append(self._tcp_port_reachable(host, int(binding.adb_port), timeout=timeout))
        results = await asyncio.gather(*checks, return_exceptions=True)
        return all(result is True for result in results)

    @staticmethod
    def _slot_adb_deep_ready_sync(host: str, adb_port: int) -> bool:
        serial = f'{host}:{adb_port}'
        try:
            subprocess.run(
                ['adb', 'connect', serial],
                check=False,
                capture_output=True,
                text=True,
                timeout=8,
            )
            state = subprocess.run(
                ['adb', '-s', serial, 'get-state'],
                check=False,
                capture_output=True,
                text=True,
                timeout=8,
            )
            state_output = '\n'.join(
                part.strip() for part in (state.stdout, state.stderr) if part and part.strip()
            ).lower()
            if state.returncode != 0 or state_output.strip() != 'device' or 'offline' in state_output:
                return False
            probe = subprocess.run(
                ['adb', '-s', serial, 'shell', 'echo ready'],
                check=False,
                capture_output=True,
                text=True,
                timeout=8,
            )
            probe_output = '\n'.join(
                part.strip() for part in (probe.stdout, probe.stderr) if part and part.strip()
            ).lower()
            return probe.returncode == 0 and 'ready' in probe_output and 'offline' not in probe_output
        except Exception:
            return False

    async def _ensure_binding_cloud_running(self, binding: SlotBinding) -> None:
        if not binding.device_name:
            return
        payload = await self.host_api.list_android_clouds(name=binding.device_name)
        items = self.host_api.extract_items(payload)
        target = None
        for item in items:
            if str(item.get('name') or '').strip() == binding.device_name:
                target = item
                break
        if target is None:
            return
        if str(target.get('status') or '').strip().lower() == 'running':
            return
        result = await self.host_api.start_android_cloud(binding.device_name)
        if not self.host_api.is_success(result):
            return
        await self.host_api.wait_for_cloud(binding.device_name, desired_status='running', timeout=180)

    async def _restart_binding_cloud(
        self,
        binding: SlotBinding,
        *,
        reason: str = '',
        wait_ready: bool = False,
    ) -> bool:
        if not binding.device_name:
            return False
        now_value = now_ts()
        last_restart_at = self._slot_last_restart_at.get(binding.slot, 0.0)
        if now_value - last_restart_at < self._slot_restart_min_interval_seconds:
            message = (
                f'槽位 {binding.slot} 云机刚重启过，跳过重复重启，等待自动恢复'
                f' ({reason})'
            )
            await self.state_store.append_event(
                slot=binding.slot,
                job_id=None,
                level='warning',
                event_type='scheduler',
                message=message,
                payload={
                    'slot': binding.slot,
                    'device_name': binding.device_name,
                    'reason': reason,
                    'last_restart_at': last_restart_at,
                },
            )
            self._print(message)
            if wait_ready:
                return await self._wait_binding_cloud_ports_ready(binding)
            return False
        message = f'槽位 {binding.slot} 云机健康异常，执行重启恢复'
        if reason:
            message += f' ({reason})'
        await self.state_store.append_event(
            slot=binding.slot,
            job_id=None,
            level='warning',
            event_type='scheduler',
            message=message,
            payload={'slot': binding.slot, 'device_name': binding.device_name, 'reason': reason},
        )
        self._print(message)
        self._slot_last_restart_at[binding.slot] = now_value
        self._slot_restart_counts[binding.slot] = self._slot_restart_counts.get(binding.slot, 0) + 1
        result = await self.host_api.restart_android_cloud(binding.device_name)
        if not self.host_api.is_success(result):
            result = await self.host_api.start_android_cloud(binding.device_name)
        if not self.host_api.is_success(result):
            raise RuntimeError(f'云机重启失败: {binding.device_name}')
        await self.host_api.wait_for_cloud(binding.device_name, desired_status='running', timeout=180)
        if wait_ready:
            return await self._wait_binding_cloud_ports_ready(binding)
        return True

    async def _wait_binding_cloud_ports_ready(self, binding: SlotBinding) -> bool:
        deadline = now_ts() + self._slot_restart_ready_timeout_seconds
        stable_count = 0
        while now_ts() < deadline:
            if await self._slot_ports_ready(binding, timeout=2.0):
                if binding.adb_port is None or await asyncio.to_thread(
                    self._slot_adb_deep_ready_sync,
                    str(binding.device_ip or '').strip(),
                    int(binding.adb_port),
                ):
                    stable_count += 1
                    if stable_count >= self._slot_restart_stable_checks:
                        return True
                else:
                    stable_count = 0
            else:
                stable_count = 0

            remaining = max(0.0, deadline - now_ts())
            elapsed = self._slot_restart_ready_timeout_seconds - remaining
            if elapsed < 20:
                sleep_seconds = 2.0
            elif elapsed < 60:
                sleep_seconds = 3.0
            else:
                sleep_seconds = 5.0
            await asyncio.sleep(min(sleep_seconds, remaining))
        return False

    async def _slot_proxy_ready(self, binding: SlotBinding) -> bool:
        if not bool(self.pipeline_config.get('assign_proxy_before_register')):
            return True
        provider = str(self.pipeline_config.get('proxy_provider') or 'benfuip').strip().lower()
        if provider != 'canghaiip':
            return True

        if self._slot_proxy_ready_from_status(binding):
            return True

        stale_seconds = now_ts() - self._last_proxy_status_refresh_at
        if not self.proxy_binding_status or stale_seconds >= (self._proxy_status_refresh_interval_seconds * 2):
            # [优化点：仅在本地没有快照或快照明显过期时主动刷新，其余依赖后台 refresher]
            await self._refresh_live_order_status(force=True)
        return self._slot_proxy_ready_from_status(binding)

    def _slot_proxy_ready_from_status(self, binding: SlotBinding) -> bool:
        status = self.proxy_binding_status or {}
        bindings_map = {
            int(item.get('slot')): item
            for item in (status.get('bindings') or [])
            if item.get('slot') not in {None, ''}
        }
        binding_status = bindings_map.get(binding.slot) or {}
        if bool(binding_status.get('inventory_present')):
            return True
        if self.use_dynamic_order_pool:
            if not self.order_pool:
                return True
            for item in status.get('orders') or []:
                try:
                    order_id = int(item.get('order_id'))
                except Exception:
                    continue
                if order_id not in self.order_runtime:
                    continue
                if self._is_order_ready_from_status_item(item):
                    return True
            return False
        if binding.order_id is None:
            return bool(binding.proxy_endpoint)
        for item in status.get('orders') or []:
            try:
                order_id = int(item.get('order_id'))
            except Exception:
                continue
            if order_id == binding.order_id:
                return self._is_order_ready_from_status_item(item) or bool(binding_status.get('inventory_present'))
        return False

    def _is_order_ready_from_status_item(self, item: Dict[str, Any]) -> bool:
        if bool(self.pipeline_config.get('canghaiip_live_exchange')):
            return True
        return bool(item.get('active_present') or item.get('cache_present') or item.get('candidate_ips'))

    async def _refresh_live_order_status(self, *, force: bool = False) -> Dict[str, Any]:
        return await self._refresh_proxy_binding_status(force=force)

    async def _refresh_proxy_binding_status(self, *, force: bool = False) -> Dict[str, Any]:
        now_value = now_ts()
        if not force and self.proxy_binding_status and (now_value - self._last_proxy_status_refresh_at) < self._proxy_status_refresh_interval_seconds:
            return _clone_jsonable(self.proxy_binding_status)

        payload = await self.host_api.list_android_clouds()
        items = self.host_api.extract_items(payload)
        inventory = {
            str(item.get('name') or '').strip(): item
            for item in items
            if str(item.get('name') or '').strip()
        }
        status = await asyncio.to_thread(self._inspect_proxy_bindings_sync, inventory)

        order_updates: List[OrderRuntime] = []
        async with self._state_lock:
            self.proxy_binding_status = status
            self._last_proxy_status_refresh_at = now_ts()
            order_meta_by_id = {
                int(item.get('order_id')): item
                for item in (status.get('orders') or [])
                if item.get('order_id') not in {None, ''}
            }
            for order_id, runtime in self.order_runtime.items():
                meta = order_meta_by_id.get(order_id) or {}
                runtime.candidate_ips = list(meta.get('candidate_ips') or [])
                runtime.active_candidate_ips = list(meta.get('active_candidate_ips') or [])
                runtime.bandwidth_labels = list(meta.get('bandwidth_labels') or [])
                runtime.updated_at = runtime.updated_at or now_iso()
                order_updates.append(self._clone_order_runtime(runtime))

        for runtime in order_updates:
            await self.state_store.upsert_order(runtime)
        self._summary_dirty.set()
        return _clone_jsonable(status)

    def _inspect_proxy_bindings_sync(self, inventory: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        status: Dict[str, Any] = {
            'cache_file': str(CANGHAI_PROXY_CACHE_FILE),
            'cache_exists': CANGHAI_PROXY_CACHE_FILE.exists(),
            'bindings': [],
            'orders': [],
        }

        cache_items: List[Dict[str, Any]] = []
        if CANGHAI_PROXY_CACHE_FILE.exists():
            try:
                payload = json.loads(CANGHAI_PROXY_CACHE_FILE.read_text(encoding='utf-8'))
                if isinstance(payload, list):
                    cache_items = [item for item in payload if isinstance(item, dict)]
            except Exception:
                cache_items = []

        index: Dict[int, List[Dict[str, Any]]] = {}
        active_markers = {'active', 'running', 'ready', 'ok', 'success'}
        for item in cache_items:
            raw_order_id = item.get('order_id')
            if raw_order_id in {None, ''}:
                raw_order_id = item.get('id')
            try:
                order_id = int(raw_order_id)
            except Exception:
                continue
            index.setdefault(order_id, []).append(item)

        for binding in self.slot_bindings:
            items = index.get(int(binding.order_id), []) if binding.order_id is not None else []
            active = [
                item for item in items
                if str(item.get('status') or '').strip().lower() in active_markers
            ]
            inventory_items = [
                item for item in inventory.values()
                if self._extract_slot_index(item) == binding.slot
                and str(item.get('s5IP') or '').strip()
                and str(item.get('s5Port') or '').strip()
                and str(item.get('s5User') or '').strip()
                and str(item.get('s5Password') or '').strip()
            ]
            status['bindings'].append(
                {
                    'slot': binding.slot,
                    'order_id': binding.order_id,
                    'cache_entries': len(items),
                    'active_entries': len(active),
                    'cache_present': bool(items),
                    'active_present': bool(active),
                    'inventory_entries': len(inventory_items),
                    'inventory_present': bool(inventory_items),
                    'inventory_proxy_ips': [str(item.get('s5IP') or '') for item in inventory_items],
                }
            )

        configured_orders = list(self.order_runtime.keys()) if self.order_runtime else []
        for order_id in configured_orders:
            items = index.get(int(order_id), [])
            active = [
                item for item in items
                if str(item.get('status') or '').strip().lower() in active_markers
            ]
            candidate_ips = []
            active_candidate_ips = []
            bandwidth_labels = []
            for item in items:
                ip = str(item.get('ip') or '').strip()
                if ip and ip not in candidate_ips:
                    candidate_ips.append(ip)
                if ip and str(item.get('status') or '').strip().lower() in active_markers and ip not in active_candidate_ips:
                    active_candidate_ips.append(ip)
                label = str(item.get('node_title') or item.get('cate_name') or item.get('project_title') or '').strip()
                if label and label not in bandwidth_labels:
                    bandwidth_labels.append(label)
            status['orders'].append(
                {
                    'order_id': order_id,
                    'cache_entries': len(items),
                    'active_entries': len(active),
                    'cache_present': bool(items),
                    'active_present': bool(active),
                    'candidate_ips': candidate_ips,
                    'active_candidate_ips': active_candidate_ips,
                    'bandwidth_labels': bandwidth_labels,
                }
            )

        return status

    async def _build_preflight_checks(self) -> Dict[str, Any]:
        template_backup_file = str(self.pipeline_config.get('template_backup_file') or '').strip()
        template_exists = False
        if template_backup_file:
            template_exists = await asyncio.to_thread(Path(template_backup_file).expanduser().exists)

        jshook_command = str(self.pipeline_config.get('jshook_command') or DEFAULT_JSHOOK_COMMAND or '').strip()
        script_path = ''
        script_exists = False
        if jshook_command:
            parts = shlex.split(jshook_command)
            candidate = ''
            if parts:
                if parts[0].endswith('python') or parts[0].endswith('python3') or parts[0] == 'python3' or parts[0] == sys.executable:
                    if len(parts) >= 2:
                        candidate = parts[1]
                else:
                    candidate = parts[0]
            if candidate:
                script_path = str(Path(candidate).expanduser())
                script_exists = await asyncio.to_thread(Path(script_path).exists)

        configured_orders = list(self.order_runtime.keys())
        order_status_map = {
            int(item.get('order_id')): item
            for item in (self.proxy_binding_status.get('orders') or [])
            if item.get('order_id') not in {None, ''}
        }
        if bool(self.pipeline_config.get('canghaiip_live_exchange')):
            ready_orders = list(configured_orders)
            missing_orders: List[int] = []
        else:
            ready_orders = [
                order_id for order_id in configured_orders
                if self._is_order_ready_from_status_item(order_status_map.get(order_id) or {})
            ]
            missing_orders = [order_id for order_id in configured_orders if order_id not in ready_orders]

        proxy_ready_slots = 0
        proxy_missing_slots: List[int] = []
        missing_required_order_slots = [
            binding.slot
            for binding in self.slot_bindings
            if self._binding_missing_required_order(binding)
        ]
        for binding in self.slot_bindings:
            if binding.slot in missing_required_order_slots:
                proxy_missing_slots.append(binding.slot)
            elif self._slot_proxy_ready_from_status(binding) or not bool(self.pipeline_config.get('assign_proxy_before_register')):
                proxy_ready_slots += 1
            else:
                proxy_missing_slots.append(binding.slot)

        return {
            'template_backup_file': {
                'path': template_backup_file,
                'exists': template_exists,
                'template_cloud_name': self.pipeline_config.get('template_cloud_name'),
            },
            'jshook_command': {
                'command': jshook_command,
                'script_path': script_path,
                'script_exists': script_exists,
            },
            'proxy_slots': {
                'configured_slots': len(self.slot_bindings),
                'ready_slots': proxy_ready_slots,
                'missing_slots': proxy_missing_slots,
                'missing_required_order_slots': missing_required_order_slots,
            },
            'order_pool': {
                'enabled': bool(self.order_runtime),
                'live_exchange': bool(self.pipeline_config.get('canghaiip_live_exchange')),
                'configured_orders': len(configured_orders),
                'ready_orders': len(ready_orders),
                'missing_orders': missing_orders,
            },
        }

    def _build_plan(self) -> Dict[str, Any]:
        return {
            'generated_at': now_iso(),
            'run_id': self.run_id,
            'config_path': str(self.config_path),
            'total_jobs': self.total_jobs,
            'use_dynamic_order_pool': self.use_dynamic_order_pool,
            'slot_bindings': [
                {
                    'slot': binding.slot,
                    'order_id': binding.order_id,
                    'name': binding.name,
                }
                for binding in self.slot_bindings
            ],
            'order_pool': list(self.order_pool),
            'job_payloads': [
                {
                    'seq': seq,
                    'slot': self._extract_payload_slot(payload),
                    'post_register_publish': (payload.get('post_register_publish') or {}),
                }
                for seq, payload in sorted(self.job_payloads.items())
            ],
            'preflight_checks': self.preflight_checks,
            'proxy_binding_status': self.proxy_binding_status,
        }

    def _slot_log_dir(self, binding: SlotBinding) -> Path:
        return self.run_dir / f'slot_{binding.slot:02d}'

    def _job_log_path(self, binding: SlotBinding, job: Job) -> Path:
        # [优化点：这里仅做路径计算，不在热路径里直接 mkdir，避免把同步文件 I/O 带入锁内/事件循环]
        return self._slot_log_dir(binding) / f'{job.job_id}_attempt_{job.attempt}.jsonl'

    def _build_cloud_name(self, binding: SlotBinding, job: Job) -> str:
        return f'{self.run_id}-slot{binding.slot}-job{job.seq:03d}-try{job.attempt}'

    async def _build_pipeline_config(self, binding: SlotBinding, job: Job) -> Dict[str, Any]:
        # [优化点：配置组装全部基于内存快照，不在锁内做任何文件/网络操作]
        config = _clone_jsonable(self.pipeline_defaults)
        config.update(_clone_jsonable(self.pipeline_config))
        if binding.pipeline_overrides:
            config.update(_clone_jsonable(binding.pipeline_overrides))
        job_payload = self.job_payloads.get(int(job.seq)) or {}
        if job_payload:
            config.update(_clone_jsonable(job_payload))

        provider = str(config.get('proxy_provider') or 'benfuip').strip().lower()
        if provider == 'benfuip' and binding.order_id is not None:
            configured_ipids = [str(item).strip() for item in (config.get('benfuip_ipids') or []) if str(item).strip()]
            if not configured_ipids:
                config['benfuip_ipids'] = [str(binding.order_id)]
                config.setdefault('benfuip_live_exchange', True)

        config['log_file_path'] = job.log_file
        config['checkpoint_key'] = f'{self.run_id}-{job.job_id}'
        config['_scheduler_job_id'] = job.job_id
        config['_scheduler_job_attempt'] = job.attempt
        config['_scheduler_slot'] = binding.slot
        config['retry_times'] = 1
        config['concurrent'] = 1

        if job.attempt > 1 and not bool(config.get('use_fresh_cloud')):
            previous_error = str(job.error or '').lower()
            needs_fresh_device_retry = any(
                marker in previous_error
                for marker in (
                    'device_risk_send_code_failed',
                    'still_login_page',
                    '验证码已提交但仍停留短信登录页',
                    'sms_code_received_but_login_not_confirmed',
                )
            )
            if bool(config.get('fast_retry_skip_device_refresh', True)) and not needs_fresh_device_retry:
                config['skip_switch_model_on_existing_device'] = True
                config['one_click_new_device_before_register'] = False
                config['switch_model_before_one_click_on_existing_device'] = False
                config['switch_model_after_one_click_on_existing_device'] = False
                config['preclear_existing_device_before_prepare'] = True
                config['reset_app_before_register'] = True
            elif needs_fresh_device_retry:
                config['skip_switch_model_on_existing_device'] = False
                config['one_click_new_device_before_register'] = True
                config['switch_model_before_one_click_on_existing_device'] = True
                config['switch_model_after_one_click_on_existing_device'] = False
                config['preclear_existing_device_before_prepare'] = True
                config['reset_app_before_register'] = True

        if bool(config.get('use_fresh_cloud')):
            config['target_index'] = binding.slot
            config['cloud_name'] = self._build_cloud_name(binding, job)
            if bool(config.get('assign_proxy_before_register')):
                config.setdefault('allow_proxy_fallback_without_speedtest', False)
        else:
            config['use_fresh_cloud'] = False

        if self._needs_bound_proxy_order() and job.order_id is not None:
            exclude_proxy_ips = set()
            async with self._state_lock:
                order_runtime = self.order_runtime.get(job.order_id)
                if order_runtime and order_runtime.last_proxy_ip:
                    exclude_proxy_ips.add(order_runtime.last_proxy_ip)
                exclude_proxy_ips.update(self._used_proxy_ips)
            historical_used_ips = await XHSProxyReuseGuard.build_excluded_ips(
                current_cloud_name=str(config.get('cloud_name') or '').strip() or None,
                base_excludes=sorted(exclude_proxy_ips),
            )
            exclude_proxy_ips.update(historical_used_ips)

            if exclude_proxy_ips:
                config['exclude_proxy_ips'] = sorted(exclude_proxy_ips)
                config['require_new_proxy_ip'] = True

            provider_for_bound_order = str(config.get('proxy_provider') or 'benfuip').strip().lower()
            if provider_for_bound_order == 'canghaiip':
                config['canghaiip_order_ids'] = [job.order_id]
                config['include_host_inventory_for_bound_orders'] = True
                config['canghaiip_inventory_slot'] = binding.slot
            elif provider_for_bound_order == 'benfuip':
                config['benfuip_ipids'] = [str(job.order_id)]
                config.setdefault('benfuip_live_exchange', True)

        if binding.proxy_endpoint:
            config['proxy_endpoint'] = binding.proxy_endpoint
        if binding.proxy_username:
            config['proxy_username'] = binding.proxy_username
        if binding.proxy_password:
            config['proxy_password'] = binding.proxy_password

        if not config.get('jshook_command') and DEFAULT_JSHOOK_COMMAND:
            config['jshook_command'] = DEFAULT_JSHOOK_COMMAND

        persona_plan = dict(job.persona_plan or {})
        if persona_plan:
            profile_payload = dict(config.get('post_register_profile') or {})
            profile_payload.setdefault('enabled', True)
            if persona_plan.get('nickname') and not str(profile_payload.get('nickname') or '').strip():
                profile_payload['nickname'] = str(persona_plan.get('nickname') or '').strip()
            if persona_plan.get('avatar_path') and not str(profile_payload.get('avatar_path') or '').strip():
                profile_payload['avatar_path'] = str(persona_plan.get('avatar_path') or '').strip()
            avatar_candidate = dict(persona_plan.get('avatar_candidate') or {})
            avatar_key = str(avatar_candidate.get('avatar_key') or '').strip()
            if avatar_key and not str(profile_payload.get('avatar_key') or '').strip():
                profile_payload['avatar_key'] = avatar_key
            config['post_register_profile'] = profile_payload

        return config

    async def _ensure_job_persona_plan(self, job: Job) -> None:
        if job.persona_plan or not self._job_requires_persona_plan(job):
            return
        async with self._state_lock:
            if self._assign_persona_plan_from_pool_locked(job):
                return
        raise RuntimeError('persona_pool_unavailable')

    def _build_direct_device(self, binding: SlotBinding) -> Optional[Dict[str, Any]]:
        if bool(self.pipeline_config.get('use_fresh_cloud')):
            return None
        if not binding.device_ip or binding.api_port is None:
            return None
        return {
            'device_name': binding.device_name or binding.name or f'slot-{binding.slot}',
            'ip_address': binding.device_ip,
            'port': int(binding.api_port),
            'adb_port': int(binding.adb_port) if binding.adb_port is not None else None,
            'api_version': str(binding.api_version or 'v3'),
            'v3_bridged_mode': bool(str(binding.api_version or 'v3') == 'v3' and int(binding.api_port) == 9082),
            'host_api_url': binding.host_api_url or binding.pipeline_overrides.get('host_api_url') or binding.pipeline_overrides.get('moyunteng_host_api_url'),
        }

    def _build_event_callback(self, binding: SlotBinding, job: Job):
        async def _callback(payload: Dict[str, Any]) -> None:
            event_type = str(payload.get('type') or 'log')
            level = str(payload.get('level') or 'info')
            message = str(payload.get('message') or '').strip()

            job_snapshot: Optional[Job] = None
            async with self._state_lock:
                if job.state not in FINAL_JOB_STATES:
                    next_state = self._derive_job_state_from_event(job.state, payload)
                    if next_state and next_state != job.state:
                        job.state = next_state
                        job_snapshot = self._clone_job(job)

            await self.state_store.append_event(
                slot=binding.slot,
                job_id=job.job_id,
                level=level,
                event_type=event_type,
                message=message,
                payload=_clone_jsonable(payload),
            )
            if job_snapshot is not None:
                await self.state_store.upsert_job(job_snapshot)
            self._summary_dirty.set()

        return _callback

    def _derive_job_state_from_event(self, current_state: str, payload: Dict[str, Any]) -> Optional[str]:
        event_type = str(payload.get('type') or 'log')
        message = str(payload.get('message') or '').strip()
        lowered = message.lower()

        if '等待验证码' in message or '收到验证码' in message or '获取验证码' in message or '重新发送' in message or '接码平台' in message:
            return 'waiting_sms'
        if 'jshook' in lowered or '验证码' in message or '图片验证' in message or '安全验证' in message or 'captcha' in lowered:
            return 'captcha_jshook'

        if event_type == 'stage':
            try:
                progress = int(payload.get('progress') or 0)
            except Exception:
                progress = 0
            if progress >= 60 and progress < 100:
                return 'running'
            if progress < 60:
                return 'preparing'
        return current_state

    async def _execute_job(self, binding: SlotBinding, job: Job) -> None:
        config = await self._build_pipeline_config(binding, job)
        direct_device = self._build_direct_device(binding)
        pipeline = XHSRegistrationPipeline(db=None, event_callback=self._build_event_callback(binding, job))
        result: Dict[str, Any]

        try:
            # [优化点：增加任务级 watchdog，总时长超限后强制中断，防止 slot 永久卡死]
            if hasattr(asyncio, 'timeout'):
                async with asyncio.timeout(self.job_timeout_seconds):  # type: ignore[attr-defined]
                    result = await pipeline.run(config=config, device=direct_device)
            else:
                # [优化点：兼容 Python 3.9/3.10，语义等价地回退到 wait_for，避免现网因 asyncio.timeout 缺失而报错]
                result = await asyncio.wait_for(
                    pipeline.run(config=config, device=direct_device),
                    timeout=self.job_timeout_seconds,
                )
        except asyncio.TimeoutError:
            result = {
                'success': False,
                'error_type': 'job_timeout',
                'error': f'任务超过 {self.job_timeout_seconds}s 未完成，已强制结束',
                'device': direct_device,
                'log_file': job.log_file,
            }
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            result = {
                'success': False,
                'error_type': type(exc).__name__,
                'error': str(exc),
                'traceback': traceback.format_exc(),
                'device': direct_device,
                'log_file': job.log_file,
            }
        finally:
            with contextlib.suppress(Exception):
                await pipeline.host_api.close()

        await self._finalize_job(binding, job, result)

    async def _finalize_job(self, binding: SlotBinding, job: Job, result: Dict[str, Any]) -> None:
        success = bool(result.get('success'))
        backup_result_for_finalize = result.get('post_register_backup') or {}
        profile_result_for_finalize = result.get('post_register_profile') or {}
        publish_result_for_finalize = result.get('post_register_publish') or {}
        salvage_backup_only = (
            bool(backup_result_for_finalize.get('success'))
            and profile_result_for_finalize.get('success') is False
            and publish_result_for_finalize.get('success') is not True
        )
        error = self._extract_error(result)
        if salvage_backup_only:
            error = error or 'profile_failed_but_backup_saved'
            result = dict(result)
            result['salvage_backup_only'] = True
        proxy_ip = str((result.get('proxy') or {}).get('ip') or '').strip()
        identity = self._extract_identity_fields(result)
        if success and not identity['xhs_user_id']:
            success = False
            error = error or 'account_not_collected_after_login'
            result = dict(result)
            result['success'] = False
            result.setdefault('error', error)
            registration = dict(result.get('registration') or {})
            registration['success'] = False
            registration.setdefault('error', error)
            registration.setdefault('login_likely_success', True)
            registration.setdefault('account_collect_error', '未采集到小红书号，调度器不计有效成功')
            result['registration'] = registration
        finished_at = now_iso()
        finished_ts = now_ts()

        job_snapshot: Optional[Job] = None
        slot_snapshot: Optional[SlotRuntime] = None
        order_snapshot: Optional[OrderRuntime] = None
        final_state = 'success' if success else 'failed_final'

        async with self._state_lock:
            runtime = self.slot_runtime[binding.slot]
            runtime.running_job_id = None

            job.finished_at = finished_at
            job.finished_ts = finished_ts
            job.result = _clone_jsonable(result)
            job.xhs_user_id = identity['xhs_user_id']
            job.nickname = identity['nickname']
            job.registration_phone = identity['registration_phone']
            job.proxy_public_ip = proxy_ip

            if success:
                job.state = 'success'
                job.error = ''
                job.next_retry_at = 0.0
                runtime.state = 'idle'
                runtime.success_count += 1
                runtime.consecutive_failures = 0
                runtime.cooldown_until = 0.0
                runtime.last_error = ''
                final_state = 'success'
            else:
                runtime.failure_count += 1
                if salvage_backup_only:
                    # 账号已经备份成功，只是资料失败/禁止发布；不要把坑位打入冷却，
                    # 后续可以直接补跑资料或新任务，效率最高。
                    runtime.consecutive_failures = 0
                else:
                    runtime.consecutive_failures += 1
                runtime.last_error = error
                job.error = error
                if (not salvage_backup_only) and self._should_retry(job, error):
                    job.state = 'retry_wait'
                    job.next_retry_at = finished_ts + self._retry_backoff(job.attempt)
                    runtime.state = 'idle'
                    final_state = 'retry_wait'
                else:
                    job.state = 'failed_final'
                    job.next_retry_at = 0.0
                    runtime.state = 'idle'
                    final_state = 'failed_final'
                if (
                    self._should_cooldown_slot_error(error)
                    and runtime.consecutive_failures >= self.slot_cooldown_failure_threshold
                ):
                    runtime.cooldown_until = finished_ts + self.slot_cooldown_seconds
                    runtime.state = 'cooldown'

            runtime.updated_at = finished_at

            if job.order_id is not None:
                order_runtime = self.order_runtime.get(job.order_id)
                if order_runtime is None:
                    order_runtime = OrderRuntime(order_id=job.order_id)
                    self.order_runtime[job.order_id] = order_runtime
                order_runtime.leased_job_id = None
                order_runtime.leased_slot = None
                order_runtime.last_error = '' if success else error
                if proxy_ip:
                    order_runtime.last_proxy_ip = proxy_ip
                    self._used_proxy_ips.add(proxy_ip)
                    self._last_proxy_ip_by_order[job.order_id] = proxy_ip
                if success:
                    order_runtime.state = 'idle'
                    order_runtime.consecutive_failures = 0
                    order_runtime.cooldown_until = 0.0
                else:
                    order_runtime.failure_count += 1
                    if self._should_cooldown_order_error(error):
                        order_runtime.consecutive_failures += 1
                    else:
                        order_runtime.consecutive_failures = 0
                    if order_runtime.consecutive_failures >= self.order_cooldown_failure_threshold:
                        order_runtime.cooldown_until = finished_ts + self.order_cooldown_seconds
                        order_runtime.state = 'cooldown'
                    else:
                        order_runtime.state = 'idle'
                order_runtime.updated_at = finished_at
                order_snapshot = self._clone_order_runtime(order_runtime)

            runtime.order_id = None if self.use_dynamic_order_pool else binding.order_id
            job_snapshot = self._clone_job(job)
            slot_snapshot = self._clone_slot_runtime(runtime)

        assert job_snapshot is not None and slot_snapshot is not None
        await self.state_store.upsert_job(job_snapshot)
        await self.state_store.upsert_slot(slot_snapshot)
        if order_snapshot is not None:
            await self.state_store.upsert_order(order_snapshot)
        await self.state_store.append_event(
            slot=binding.slot,
            job_id=job.job_id,
            level='info' if success else 'warning',
            event_type='scheduler',
            message=(f'任务成功 {job.job_id}' if success else f'任务失败 {job.job_id}: {error}'),
            payload={
                'job_id': job.job_id,
                'state': final_state,
                'duration_seconds': job.duration_seconds,
                'slot': binding.slot,
                'order_id': job.order_id,
                'traceback': result.get('traceback'),
            },
        )
        self._summary_dirty.set()
        self._print(
            f'[slot {binding.slot}] 结束 {job.job_id} '
            f'{"成功" if success else "失败"} state={job.state} order={job.order_id}'
        )

    def _extract_identity_fields(self, result: Dict[str, Any]) -> Dict[str, str]:
        registration = result.get('registration') or {}
        profile = result.get('post_register_profile') or {}
        fallback = registration.get('fallback_account_record') or {}
        xhs_user_id = str(
            registration.get('xhs_user_id')
            or fallback.get('xhs_user_id')
            or result.get('xhs_user_id')
            or ''
        ).strip()
        nickname = str(
            profile.get('nickname')
            or registration.get('nickname')
            or fallback.get('nickname')
            or result.get('nickname')
            or ''
        ).strip()
        registration_phone = str(
            registration.get('registration_phone')
            or registration.get('sms_phone')
            or fallback.get('registration_phone')
            or fallback.get('sms_phone')
            or result.get('registration_phone')
            or ''
        ).strip()
        return {
            'xhs_user_id': xhs_user_id,
            'nickname': nickname,
            'registration_phone': registration_phone,
        }

    def _job_has_publish_submission_risk(self, job: Job, error: str = '') -> bool:
        publish = job.result.get('post_register_publish') or {}
        if bool(publish.get('publish_submission_possible')):
            return True
        if str(publish.get('retry_policy') or '') == 'recover_link_only_no_republish':
            return True
        checkpoint_path = str(job.result.get('checkpoint_path') or '').strip()
        if checkpoint_path:
            try:
                payload = json.loads(Path(checkpoint_path).read_text(encoding='utf-8'))
                stage = ((payload.get('stages') or {}).get('post_register_publish') or {})
                if stage.get('status') == 'submitted':
                    return True
                data = stage.get('data') if isinstance(stage.get('data'), dict) else {}
                if bool(data.get('publish_submission_possible')):
                    return True
            except Exception:
                pass
        lowered_error = str(error or job.error or '').lower()
        return 'recover_link_only_no_republish' in lowered_error or 'publish_submitted_link_pending' in lowered_error

    def _should_retry(self, job: Job, error: str) -> bool:
        if self._stop_requested:
            return False
        if self._job_has_publish_submission_risk(job, error):
            return False
        if job.attempt >= self.max_job_attempts:
            return False
        lowered = str(error or '').lower()
        fatal_markers = [
            '配置缺少',
            '配置文件必须是',
            '缺少 api_port',
            '已标记为注册成功账号',
            'template_backup_file',
            '导入备份文件不存在',
            '验证码自动处理必须提供 jshook_command',
            'jshook 脚本不存在',
            'no_numbers_exhausted',
            '暂时无号',
            '接码请求被限流',
            '接码平台当前没有可用手机号',
            '接码平台当前被限流',
            '接码平台鉴权失败',
            '鉴权失败',
            '缺少实时换 ip 订单绑定',
            '未找到指定 order_ids',
        ]
        if any(marker.lower() in lowered for marker in fatal_markers):
            return False
        return True

    @staticmethod
    def _should_cooldown_slot_error(error: str) -> bool:
        lowered = str(error or '').lower()
        hard_failure_markers = [
            'device offline',
            'device not found',
            '设备离线',
            '设备未连接',
            '连接云机失败',
            'api 调用失败',
            'adb connect',
            '端口',
            'port unreachable',
            'api 未就绪',
            'device ready timeout',
            'proxy apply failed',
            '代理设置失败',
            '代理未就绪',
            '测速失败',
            'network unreachable',
            'connection refused',
        ]
        return any(marker in lowered for marker in hard_failure_markers)

    @staticmethod
    def _should_cooldown_order_error(error: str) -> bool:
        lowered = str(error or '').lower()
        cooldown_markers = [
            'proxy',
            '代理',
            '测速',
            'speedtest',
            '沧海',
            'live exchange',
            '换 ip',
            'new ip',
            'order',
        ]
        return any(marker.lower() in lowered for marker in cooldown_markers)

    def _retry_backoff(self, attempt: int) -> int:
        index = max(0, min(attempt - 1, len(self.retry_backoff_seconds) - 1))
        return self.retry_backoff_seconds[index]

    def _extract_error(self, result: Dict[str, Any]) -> str:
        registration = result.get('registration') or {}
        profile = result.get('post_register_profile') or {}
        nurture = result.get('post_register_nurture') or {}
        publish = result.get('post_register_publish') or {}
        return str(
            result.get('error')
            or registration.get('error')
            or profile.get('error')
            or nurture.get('error')
            or publish.get('error')
            or result.get('message')
            or 'unknown_error'
        )

    async def _summary_flusher(self) -> None:
        while True:
            await self._summary_dirty.wait()
            self._summary_dirty.clear()
            await asyncio.sleep(0.6)
            try:
                await self._write_summary_snapshot()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._print(f'刷新 summary 失败: {type(exc).__name__}: {exc}')

    async def _proxy_status_refresher(self) -> None:
        while True:
            try:
                await asyncio.sleep(self._proxy_status_refresh_interval_seconds)
                if self._stop_requested:
                    return
                if not self._needs_canghai_order_id():
                    continue
                await self._refresh_proxy_binding_status(force=True)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                self._print(f'刷新代理状态失败: {type(exc).__name__}: {exc}')

    async def _write_summary_snapshot(self) -> Dict[str, Any]:
        async with self._summary_flush_lock:
            summary = await self._collect_summary_locked()
            payload = json.dumps(summary, ensure_ascii=False, indent=2)
            await asyncio.gather(
                asyncio.to_thread(self._write_text_sync, self._summary_path, payload),
                asyncio.to_thread(self._write_text_sync, self._latest_summary_path, payload),
            )
            await self.state_store.update_run_summary(summary, self.config)
            await self.state_store.flush_pending()
            return summary

    async def _collect_summary_locked(self) -> Dict[str, Any]:
        async with self._state_lock:
            jobs = [self._clone_job(job) for job in self.jobs]
            slots = {slot: self._clone_slot_runtime(runtime) for slot, runtime in self.slot_runtime.items()}
            orders = {order_id: self._clone_order_runtime(runtime) for order_id, runtime in self.order_runtime.items()}
            proxy_binding_status = _clone_jsonable(self.proxy_binding_status)
            preflight_checks = _clone_jsonable(self.preflight_checks)
            used_proxy_ips = sorted(self._used_proxy_ips)
        return self._build_summary_from_snapshots(
            jobs=jobs,
            slots=slots,
            orders=orders,
            proxy_binding_status=proxy_binding_status,
            preflight_checks=preflight_checks,
            used_proxy_ips=used_proxy_ips,
        )

    def _build_summary(self) -> Dict[str, Any]:
        jobs = [self._clone_job(job) for job in self.jobs]
        slots = {slot: self._clone_slot_runtime(runtime) for slot, runtime in self.slot_runtime.items()}
        orders = {order_id: self._clone_order_runtime(runtime) for order_id, runtime in self.order_runtime.items()}
        return self._build_summary_from_snapshots(
            jobs=jobs,
            slots=slots,
            orders=orders,
            proxy_binding_status=_clone_jsonable(self.proxy_binding_status),
            preflight_checks=_clone_jsonable(self.preflight_checks),
            used_proxy_ips=sorted(self._used_proxy_ips),
        )

    def _build_summary_from_snapshots(
        self,
        *,
        jobs: List[Job],
        slots: Dict[int, SlotRuntime],
        orders: Dict[int, OrderRuntime],
        proxy_binding_status: Dict[str, Any],
        preflight_checks: Dict[str, Any],
        used_proxy_ips: List[str],
    ) -> Dict[str, Any]:
        counts = {
            'pending': 0,
            'preparing': 0,
            'running': 0,
            'captcha_jshook': 0,
            'waiting_sms': 0,
            'retry_wait': 0,
            'success': 0,
            'failed_final': 0,
        }
        for job in jobs:
            counts[job.state] = counts.get(job.state, 0) + 1

        active_slots = 0
        for runtime in slots.values():
            if runtime.state in {'preparing', 'running', 'captcha_jshook', 'waiting_sms'}:
                active_slots += 1

        success_durations = [job.duration_seconds for job in jobs if job.state == 'success' and job.duration_seconds is not None]
        avg_success_duration = round(sum(success_durations) / len(success_durations), 3) if success_durations else None
        remaining_jobs = counts['pending'] + counts['retry_wait'] + counts['preparing'] + counts['running'] + counts['captcha_jshook'] + counts['waiting_sms']
        eta_seconds = None
        if avg_success_duration is not None and active_slots > 0 and remaining_jobs > 0:
            eta_seconds = round((remaining_jobs / max(active_slots, 1)) * avg_success_duration, 3)

        profile_counts = {'success': 0, 'failed': 0}
        backup_counts = {'success': 0, 'failed': 0}
        publish_counts = {'success': 0, 'failed': 0}

        job_rows = []
        for job in jobs:
            profile_result = job.result.get('post_register_profile') or {}
            backup_result = job.result.get('post_register_backup') or {}
            publish_result = job.result.get('post_register_publish') or {}
            checkpoint_path = str(
                job.result.get('checkpoint_path')
                or (job.result.get('registration') or {}).get('checkpoint_path')
                or ''
            ).strip() or None
            profile_success = profile_result.get('success')
            backup_success = backup_result.get('success')
            publish_success = publish_result.get('success')
            if profile_success is True:
                profile_counts['success'] += 1
            elif profile_success is False:
                profile_counts['failed'] += 1
            if backup_success is True:
                backup_counts['success'] += 1
            elif backup_success is False:
                backup_counts['failed'] += 1
            if publish_success is True:
                publish_counts['success'] += 1
            elif publish_success is False:
                publish_counts['failed'] += 1

            job_rows.append(
                {
                    'job_id': job.job_id,
                    'seq': job.seq,
                    'state': job.state,
                    'attempt': job.attempt,
                    'slot': job.slot,
                    'order_id': job.order_id,
                    'error': job.error,
                    'next_retry_at': job.next_retry_at,
                    'started_at': job.started_at,
                    'finished_at': job.finished_at,
                    'duration_seconds': job.duration_seconds,
                    'log_file': job.log_file,
                    'xhs_user_id': job.xhs_user_id,
                    'nickname': job.nickname,
                    'registration_phone': job.registration_phone,
                    'proxy_public_ip': job.proxy_public_ip,
                    'profile_success': profile_success,
                    'profile_error': profile_result.get('error'),
                    'profile_nickname': profile_result.get('nickname') or profile_result.get('final_nickname'),
                    'backup_success': backup_success,
                    'backup_error': backup_result.get('error'),
                    'backup_archive': backup_result.get('archive_local_path') or backup_result.get('archive_name'),
                    'backup_after_profile_update': backup_result.get('after_profile_update'),
                    'profile_success_before_backup': backup_result.get('profile_success_before_backup'),
                    'salvage_backup_only': bool(job.result.get('salvage_backup_only')),
                    'publish_success': publish_success,
                    'published_link': job.result.get('published_link') or publish_result.get('note_link') or publish_result.get('published_link'),
                    'publish_error': publish_result.get('error'),
                    'publish_submission_possible': bool(publish_result.get('publish_submission_possible')),
                    'publish_retry_policy': publish_result.get('retry_policy'),
                    'checkpoint_path': checkpoint_path,
                }
            )

        slot_rows = []
        for binding in self.slot_bindings:
            runtime = slots[binding.slot]
            slot_rows.append(
                {
                    'slot': binding.slot,
                    'configured_order_id': binding.order_id,
                    'leased_order_id': runtime.order_id,
                    'name': binding.name,
                    'state': runtime.state,
                    'running_job_id': runtime.running_job_id,
                    'success_count': runtime.success_count,
                    'failure_count': runtime.failure_count,
                    'consecutive_failures': runtime.consecutive_failures,
                    'cooldown_until': runtime.cooldown_until,
                    'last_error': runtime.last_error,
                }
            )

        order_rows = []
        for order_id in sorted(orders):
            runtime = orders[order_id]
            order_rows.append(
                {
                    'order_id': runtime.order_id,
                    'state': runtime.state,
                    'leased_job_id': runtime.leased_job_id,
                    'leased_slot': runtime.leased_slot,
                    'last_proxy_ip': runtime.last_proxy_ip,
                    'last_error': runtime.last_error,
                    'failure_count': runtime.failure_count,
                    'consecutive_failures': runtime.consecutive_failures,
                    'cooldown_until': runtime.cooldown_until,
                    'candidate_ips': list(runtime.candidate_ips),
                    'active_candidate_ips': list(runtime.active_candidate_ips),
                    'bandwidth_labels': list(runtime.bandwidth_labels),
                }
            )

        return {
            'run_id': self.run_id,
            'run_dir': str(self.run_dir),
            'config_path': str(self.config_path),
            'updated_at': now_iso(),
            'total_jobs': self.total_jobs,
            'use_dynamic_order_pool': self.use_dynamic_order_pool,
            'preflight_checks': preflight_checks,
            'proxy_binding_status': proxy_binding_status,
            'counts': counts,
            'active_slots': active_slots,
            'avg_success_duration_seconds': avg_success_duration,
            'eta_seconds': eta_seconds,
            'profile_counts': profile_counts,
            'backup_counts': backup_counts,
            'publish_counts': publish_counts,
            'slots': slot_rows,
            'orders': order_rows,
            'used_proxy_ips': used_proxy_ips,
            'jobs': job_rows,
        }

    async def _tcp_port_reachable(self, host: str, port: int, *, timeout: float = 3.0) -> bool:
        # [优化点：用 asyncio.open_connection 替代 socket.create_connection，彻底消除同步网络阻塞]
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout=timeout)
            del reader
            writer.close()
            with contextlib.suppress(Exception):
                await writer.wait_closed()
            return True
        except Exception:
            return False

    @staticmethod
    def _print(message: str) -> None:
        print(f'[{datetime.now().strftime("%H:%M:%S")}] {message}', flush=True)

    async def _log(self, message: str, level: str = 'info') -> None:
        self._print(f'[{level.upper()}] {message}')


def _deep_merge_dict(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    result = dict(base or {})
    for key, value in (override or {}).items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge_dict(dict(result[key]), dict(value))
        else:
            result[key] = value
    return result


def load_config(path: Path, *, _seen: Optional[set[str]] = None) -> Dict[str, Any]:
    resolved_path = Path(path).expanduser().resolve()
    seen = set(_seen or set())
    path_key = str(resolved_path)
    if path_key in seen:
        raise ValueError(f'配置文件存在循环 extends: {resolved_path}')
    seen.add(path_key)

    payload = json.loads(resolved_path.read_text(encoding='utf-8'))
    if not isinstance(payload, dict):
        raise ValueError('配置文件必须是 JSON object')

    extends = payload.pop('extends', None)
    if not extends:
        return payload

    parent_payload: Dict[str, Any] = {}
    extends_list = extends if isinstance(extends, list) else [extends]
    for item in extends_list:
        parent_path = Path(str(item)).expanduser()
        if not parent_path.is_absolute():
            parent_path = (resolved_path.parent / parent_path).resolve()
        parent_payload = _deep_merge_dict(parent_payload, load_config(parent_path, _seen=seen))
    return _deep_merge_dict(parent_payload, payload)


def _slot_from_binding(item: Dict[str, Any]) -> Optional[int]:
    try:
        slot = int(item.get('slot') or item.get('target_index') or 0)
    except Exception:
        return None
    return slot if slot > 0 else None


def _order_from_binding(item: Dict[str, Any]) -> Optional[int]:
    try:
        order_id = int(item.get('order_id') or 0)
    except Exception:
        return None
    return order_id if order_id > 0 else None


def _order_conflict_message(binding: Dict[str, Any]) -> str:
    conflict = binding.get('order_conflict') if isinstance(binding.get('order_conflict'), dict) else {}
    message = str(conflict.get('message') or '').strip()
    if message:
        return message
    order_id = _order_from_binding(binding)
    return f"IP订单 {order_id or '未知'} 存在重复绑定，已禁止用于注册以避免互相换 IP"


def _conflicted_order_slots(bindings: List[Dict[str, Any]]) -> Dict[int, str]:
    conflicts: Dict[int, str] = {}
    by_order: Dict[int, List[Dict[str, Any]]] = {}
    for item in bindings:
        if not isinstance(item, dict):
            continue
        order_id = _order_from_binding(item)
        if order_id is None:
            continue
        by_order.setdefault(order_id, []).append(item)
    for order_id, rows in by_order.items():
        if len(rows) <= 1:
            continue
        slots = sorted(slot for slot in (_slot_from_binding(row) for row in rows) if slot is not None)
        message = f"IP订单 {order_id} 同时绑定坑位 {','.join(str(slot) for slot in slots)}，已禁止用于注册以避免互相换 IP"
        for row in rows:
            slot = _slot_from_binding(row)
            if slot is not None:
                conflicts[slot] = message
    return conflicts


def _configured_order_conflicts_for_slots(slots: set[int]) -> Dict[int, str]:
    if not slots:
        return {}
    conflicts: Dict[int, str] = {}
    try:
        discovered = collect_register_slot_bindings()
    except Exception as exc:
        print(f"[WARN] 读取全局坑位订单配置失败，跳过全局重复订单预检: {exc}", flush=True)
        discovered = []
    for binding in discovered:
        if not isinstance(binding, dict):
            continue
        slot = _slot_from_binding(binding)
        if slot is None or slot not in slots:
            continue
        if isinstance(binding.get('order_conflict'), dict) and binding.get('order_conflict'):
            conflicts[slot] = _order_conflict_message(binding)
    return conflicts


def _drop_or_raise_conflicted_order_slots(
    config: Dict[str, Any],
    *,
    explicit_slots: bool,
) -> None:
    bindings = [item for item in (config.get('slot_bindings') or []) if isinstance(item, dict)]
    selected_slots = {slot for slot in (_slot_from_binding(item) for item in bindings) if slot is not None}
    conflicts = _conflicted_order_slots(bindings)
    conflicts.update(_configured_order_conflicts_for_slots(selected_slots))
    if not conflicts:
        return

    messages = []
    seen_messages: set[str] = set()
    for slot in sorted(conflicts):
        message = conflicts[slot]
        if message not in seen_messages:
            messages.append(message)
            seen_messages.add(message)

    if explicit_slots:
        raise ValueError('；'.join(messages))

    blocked_slots = set(conflicts)
    config['slot_bindings'] = [
        item for item in bindings
        if (_slot_from_binding(item) not in blocked_slots)
    ]
    print(
        f"[WARN] 已跳过重复 IP 订单坑位 {sorted(blocked_slots)}；"
        f"{'；'.join(messages)}；其他坑位继续正常调度",
        flush=True,
    )
    if not config['slot_bindings']:
        raise ValueError('重复 IP 订单冲突导致没有可用 slot_bindings：' + '；'.join(messages))


def _resolve_reserved_slots(config: Dict[str, Any]) -> set[int]:
    scheduler = config.get('scheduler') if isinstance(config.get('scheduler'), dict) else {}
    raw = scheduler.get('reserved_slots', [3, 7])
    if raw in (None, '', False):
        return set()
    if isinstance(raw, str):
        values = [part.strip() for part in raw.split(',')]
    elif isinstance(raw, (list, tuple, set)):
        values = list(raw)
    else:
        values = [raw]
    reserved: set[int] = set()
    for value in values:
        try:
            parsed = int(value)
        except Exception:
            continue
        if parsed > 0:
            reserved.add(parsed)
    return reserved


async def async_main() -> int:
    parser = argparse.ArgumentParser(description='小红书批量注册调度器（高并发工程化版）')
    parser.add_argument(
        '--config',
        default=str(ROOT_DIR / 'configs' / 'xhs_register_backup_standard.json'),
        help='调度配置 JSON 路径',
    )
    parser.add_argument(
        '--init-only',
        action='store_true',
        help='只生成 plan/summary，不真正执行调度',
    )
    parser.add_argument(
        '--total-jobs',
        type=int,
        default=None,
        help='临时覆盖本次任务数，例如 1/7/14',
    )
    parser.add_argument(
        '--slots',
        default='',
        help='临时覆盖本次使用的坑位，逗号分隔，例如 7 或 1,2,3,4,5,6,7',
    )
    parser.add_argument(
        '--allow-reserved-slots',
        action='store_true',
        help='允许使用保留坑位 3/7；默认禁止，避免误碰用户占用云机',
    )
    args = parser.parse_args()

    config_path = Path(str(args.config)).expanduser().resolve()
    # [优化点：即使是配置文件读取，也通过 to_thread 放到线程池，避免在事件循环里直接同步读文件]
    config = await asyncio.to_thread(load_config, config_path)
    if args.total_jobs is not None:
        config['total_jobs'] = max(1, int(args.total_jobs))
    if str(args.slots or '').strip():
        selected_slots = {
            int(part.strip())
            for part in str(args.slots).split(',')
            if part.strip()
        }
        reserved_slots = _resolve_reserved_slots(config)
        selected_reserved = sorted(selected_slots & reserved_slots)
        if selected_reserved and not args.allow_reserved_slots:
            raise ValueError(f'默认禁止使用保留坑位 {selected_reserved}；如确需使用请显式加 --allow-reserved-slots')
        config['slot_bindings'] = [
            item for item in (config.get('slot_bindings') or [])
            if int(item.get('slot')) in selected_slots
            and item.get('enabled') is not False
            and item.get('disabled') is not True
        ]
        if not config['slot_bindings']:
            raise ValueError(f'--slots 未匹配任何 slot_bindings: {args.slots}')
    elif not args.allow_reserved_slots:
        reserved_slots = _resolve_reserved_slots(config)
        if reserved_slots:
            config['slot_bindings'] = [
                item for item in (config.get('slot_bindings') or [])
                if int(item.get('slot')) not in reserved_slots
                and item.get('enabled') is not False
                and item.get('disabled') is not True
            ]
        else:
            config['slot_bindings'] = [
                item for item in (config.get('slot_bindings') or [])
                if item.get('enabled') is not False
                and item.get('disabled') is not True
            ]
        if not config['slot_bindings']:
            raise ValueError('过滤保留坑位后没有可用 slot_bindings')
    _drop_or_raise_conflicted_order_slots(config, explicit_slots=bool(str(args.slots or '').strip()))
    if args.total_jobs is not None or str(args.slots or '').strip():
        slot_label = str(args.slots or 'all').replace(',', '-')
        job_label = str(config.get('total_jobs') or 'default')
        config['name'] = f"{config.get('name') or 'xhs-batch'}-jobs{job_label}-slots{slot_label}"
    scheduler = XHSBatchScheduler(config, config_path=config_path)

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, scheduler.request_stop)
        except NotImplementedError:
            pass

    try:
        if args.init_only:
            await scheduler.initialize()
            summary = await scheduler._write_summary_snapshot()
            print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
            return 0

        summary = await scheduler.run()
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
        return 0 if summary.get('counts', {}).get('failed_final', 0) == 0 else 1
    finally:
        await scheduler.close()


def main() -> int:
    return asyncio.run(async_main())


if __name__ == '__main__':
    raise SystemExit(main())
