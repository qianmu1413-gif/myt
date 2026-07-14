#!/usr/bin/env python3
from __future__ import annotations

import sys

from legacy_nurture_notice import emit_legacy_nurture_notice


def main() -> int:
    emit_legacy_nurture_notice(
        "batch_nurturing.py",
        extra_hint="批量养号已收口到 xhs_nurture_scheduler.py / Web 批量入口。",
        stream=sys.stderr,
    )
    print("请使用 xhs_nurture_scheduler.py 作为批量养号统一入口。")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
