#!/usr/bin/env python3
from __future__ import annotations

from typing import Optional, TextIO
import sys


LEGACY_NOTICE = """
======================================================================
[养号遗留入口提醒]

你当前运行的是历史兼容脚本：{script_name}

当前仓库已经统一到这一条生产主链路：
  BatchNurtureService -> xhs_nurture_runner.py -> xhs_nurture_flow.py

推荐入口：
  1. Web 批量养号: /api/v1/nurturing
  2. AccountOps 养号: /api/v1/account-ops/nurture-batches
  3. CLI 统一入口: python3 xhs_nurture_scheduler.py --config configs/xhs_nurture_scheduler_100.json
  4. 单号主流程: python3 xhs_nurture_flow.py <cloud_ip> <adb_port> ...

当前脚本仅保留兼容，不再作为推荐主入口，也不建议继续扩展功能。
{extra_hint}
统一说明见：
  NURTURING_ARCHITECTURE.md
======================================================================
""".strip()


def emit_legacy_nurture_notice(
    script_name: str,
    *,
    extra_hint: str = "",
    stream: Optional[TextIO] = None,
) -> None:
    target = stream or sys.stderr
    normalized_hint = str(extra_hint or "").strip()
    if normalized_hint:
        normalized_hint = f"补充说明：{normalized_hint}"
    text = LEGACY_NOTICE.format(
        script_name=str(script_name or "").strip() or "unknown",
        extra_hint=normalized_hint or "补充说明：如需继续保留该脚本，只做兼容修复，不新增业务能力。",
    )
    print(text, file=target, flush=True)
