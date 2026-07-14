#!/usr/bin/env python3
from __future__ import annotations

import sys

from legacy_nurture_notice import emit_legacy_nurture_notice


def main() -> int:
    emit_legacy_nurture_notice(
        "monitor_nurturing.py",
        extra_hint="实时监控脚本也已收口到统一主链路。",
        stream=sys.stderr,
    )
    print("请使用 xhs_nurture_flow.py / xhs_nurture_scheduler.py 排查养号流程。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
