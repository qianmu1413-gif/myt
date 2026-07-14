#!/usr/bin/env python3
"""缩小魔云腾云机 userdata.img 的虚拟大小，解决复制后主机显示占用暴涨。

说明：
- 该脚本用于“停机状态”的云机。
- 目标是把 userdata.img 从较大的 apparent size（例如 28G）缩到更接近真实使用量的大小。
- 默认只检查，不做修改。

典型流程：
1. 先复制一个“专用母体模板云机”
2. 停机
3. 用本脚本 shrink userdata.img
4. 验证可正常启动
5. 以后都从这个缩小后的母体复制
"""

from __future__ import annotations

import argparse
import json
import math
import shlex
import sys
import time
from pathlib import Path
from typing import Optional

from fix_imported_userdata_sparse import Cloud, HostClient, fmt_bytes, parse_targets


def _parse_size_to_bytes(value: str) -> int:
    raw = str(value).strip().upper()
    if raw.endswith("G"):
        return int(float(raw[:-1]) * 1024 ** 3)
    if raw.endswith("M"):
        return int(float(raw[:-1]) * 1024 ** 2)
    if raw.endswith("K"):
        return int(float(raw[:-1]) * 1024)
    return int(raw)


def _round_up(value: int, unit: int) -> int:
    return int(math.ceil(value / unit) * unit)


def _recommend_target_bytes(internal_used_bytes: Optional[int], reserve_gb: float) -> Optional[int]:
    if internal_used_bytes is None:
        return None
    reserve_bytes = int(reserve_gb * 1024 ** 3)
    # 预留空间 + 256MB 对齐
    return _round_up(internal_used_bytes + reserve_bytes, 256 * 1024 ** 2)


def _remote_shrink_image(
    client: HostClient,
    image_path: str,
    target_bytes: int,
    *,
    repunch_sparse: bool = True,
) -> str:
    target = str(target_bytes)
    script = f"""
set -eu
img={shlex.quote(image_path)}
target={shlex.quote(target)}

if [ ! -f "$img" ]; then
  echo "ERROR: image not found: $img" >&2
  exit 1
fi

e2fsck -fy "$img" >/tmp/xhs_shrink_fsck.log 2>&1
resize2fs "$img" "$target" >/tmp/xhs_shrink_resize.log 2>&1
truncate -s "$target" "$img"
"""
    if repunch_sparse:
        script += f"\nfallocate -d {shlex.quote(image_path)}\n"
    script += f"""
sync
stat -c 'FINAL_SIZE=%s' "$img"
"""
    return client.run_sudo_script(script)


def main() -> int:
    parser = argparse.ArgumentParser(description="缩小云机 userdata.img 的虚拟大小")
    parser.add_argument("--host-api-url", default="http://192.168.2.125:8000")
    parser.add_argument("--ssh-user", default="user")
    parser.add_argument("--ssh-password", default="myt")
    parser.add_argument("--sudo-password", default="myt")
    parser.add_argument("--list", action="store_true", help="列出当前云机和推荐缩小目标")
    parser.add_argument("--targets", nargs="*", default=[], help="云机名称或坑位号")
    parser.add_argument("--apply", action="store_true", help="实际执行 shrink；默认仅检查")
    parser.add_argument("--stop-start", action="store_true", help="若目标在运行，则自动停机/恢复")
    parser.add_argument("--reserve-gb", type=float, default=3.0, help="在内部已用空间上额外预留多少 GB，默认 3GB")
    parser.add_argument("--target-size", default="", help="显式指定目标大小，例如 8G / 12G；不传则自动推荐")
    args = parser.parse_args()

    client = HostClient(
        host_api_url=args.host_api_url,
        ssh_user=args.ssh_user,
        ssh_password=args.ssh_password,
        sudo_password=args.sudo_password,
    )

    clouds = client.list_clouds()
    if args.list or not args.targets:
        for cloud in clouds:
            image_path = f"{cloud.data_path}/userdata.img"
            usage = client.inspect_image(image_path)
            recommended = _recommend_target_bytes(usage.internal_used_bytes, args.reserve_gb)
            print(f"[{cloud.index}] {cloud.name} | status={cloud.status} | image={image_path}")
            print(
                f"    apparent={fmt_bytes(usage.apparent_bytes)} actual={fmt_bytes(usage.actual_bytes)} "
                f"internal_used={fmt_bytes(usage.internal_used_bytes)} sparse_waste={fmt_bytes(usage.sparse_waste_bytes)}"
            )
            print(f"    recommended_target={fmt_bytes(recommended) if recommended else '?'}")
        if not args.targets:
            return 0

    targets = parse_targets(clouds, args.targets)

    for cloud in targets:
        image_path = f"{cloud.data_path}/userdata.img"
        before = client.inspect_image(image_path)
        target_bytes = _parse_size_to_bytes(args.target_size) if args.target_size else _recommend_target_bytes(before.internal_used_bytes, args.reserve_gb)
        if not target_bytes:
            print(f"[{cloud.index}] {cloud.name} 无法计算目标大小，跳过")
            continue

        print(f"\n=== [{cloud.index}] {cloud.name} ===")
        print(f"状态: {cloud.status}")
        print(
            f"修复前: apparent={fmt_bytes(before.apparent_bytes)} actual={fmt_bytes(before.actual_bytes)} "
            f"internal_used={fmt_bytes(before.internal_used_bytes)}"
        )
        print(f"目标大小: {fmt_bytes(target_bytes)}")

        if target_bytes >= before.apparent_bytes:
            print("跳过：目标大小不小于当前 apparent size")
            continue

        if not args.apply:
            continue

        restarted = False
        if cloud.status == "running":
            if not args.stop_start:
                print("跳过：云机正在运行，请加 --stop-start 或先手动停机。")
                continue
            print("正在停机...")
            client.stop_cloud(cloud.name)
            restarted = True
            time.sleep(2)

        print("执行 shrink ...")
        out = _remote_shrink_image(client, image_path, target_bytes)
        print(out.strip())

        after = client.inspect_image(image_path)
        print(
            f"修复后: apparent={fmt_bytes(after.apparent_bytes)} actual={fmt_bytes(after.actual_bytes)} "
            f"internal_used={fmt_bytes(after.internal_used_bytes)}"
        )

        if restarted:
            print("正在重启云机...")
            client.start_cloud(cloud.name)
            print("已恢复运行")

    return 0


if __name__ == "__main__":
    sys.exit(main())
