#!/usr/bin/env python3
from __future__ import annotations

import sys

from legacy_nurture_notice import emit_legacy_nurture_notice


def main() -> int:
    emit_legacy_nurture_notice(
        "run_xiaohongshu_nurturing.py",
        extra_hint="单号养号已收口到 xhs_nurture_flow.py。",
        stream=sys.stderr,
    )
    print("请使用 xhs_nurture_flow.py 作为单号养号统一入口。")
    print("示例：python3 xhs_nurture_flow.py <cloud_ip> <adb_port> --keyword 中铁咏月台 --target-users 示例博主A")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
