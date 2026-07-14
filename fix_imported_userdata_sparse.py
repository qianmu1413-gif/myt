#!/usr/bin/env python3
"""修复魔云腾导入云机后 userdata.img 失去稀疏特性导致宿主机磁盘暴涨。

默认只检查，不做修改。

示例：
  python3 /Users/qian/Downloads/魔云腾/fix_imported_userdata_sparse.py --list
  python3 /Users/qian/Downloads/魔云腾/fix_imported_userdata_sparse.py --targets 2 4
  python3 /Users/qian/Downloads/魔云腾/fix_imported_userdata_sparse.py --targets codex-xhs-fresh-20260331_220221 --apply --stop-start
"""
from __future__ import annotations

import argparse
import json
import re
import shlex
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional
from urllib.parse import urlparse

import requests

SCRIPT_PATH = Path("/tmp/myt_sparse_fix.sh")


@dataclass
class Cloud:
    name: str
    index: int
    status: str
    data_path: str
    created: str
    started: str
    ip: str


@dataclass
class ImageUsage:
    path: str
    apparent_bytes: int
    actual_bytes: int
    block_count: Optional[int]
    free_blocks: Optional[int]
    block_size: Optional[int]

    @property
    def internal_used_bytes(self) -> Optional[int]:
        if self.block_count is None or self.free_blocks is None or self.block_size is None:
            return None
        return (self.block_count - self.free_blocks) * self.block_size

    @property
    def sparse_waste_bytes(self) -> Optional[int]:
        internal = self.internal_used_bytes
        if internal is None:
            return None
        return max(self.actual_bytes - internal, 0)


def fmt_bytes(n: Optional[int]) -> str:
    if n is None:
        return "?"
    value = float(n)
    units = ["B", "K", "M", "G", "T"]
    idx = 0
    while value >= 1024 and idx < len(units) - 1:
        value /= 1024
        idx += 1
    if idx == 0:
        return f"{int(value)}{units[idx]}"
    if value >= 100:
        return f"{value:.0f}{units[idx]}"
    return f"{value:.1f}{units[idx]}"


class HostClient:
    def __init__(
        self,
        host_api_url: str,
        ssh_user: str,
        ssh_password: str,
        sudo_password: str,
        connect_timeout: int = 10,
    ) -> None:
        self.host_api_url = host_api_url.rstrip("/")
        parsed = urlparse(self.host_api_url)
        self.ssh_host = parsed.hostname or "192.168.2.125"
        self.ssh_user = ssh_user
        self.ssh_password = ssh_password
        self.sudo_password = sudo_password
        self.connect_timeout = connect_timeout
        self.session = requests.Session()
        self.session.trust_env = False

    def _ssh_base(self) -> List[str]:
        return [
            "sshpass",
            "-p",
            self.ssh_password,
            "ssh",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "PreferredAuthentications=password",
            "-o",
            "PubkeyAuthentication=no",
            "-o",
            f"ConnectTimeout={self.connect_timeout}",
            f"{self.ssh_user}@{self.ssh_host}",
        ]

    def upload_script(self, content: str) -> None:
        cmd = self._ssh_base() + [f"cat > {shlex.quote(str(SCRIPT_PATH))}"]
        proc = subprocess.run(cmd, input=content, text=True, capture_output=True)
        if proc.returncode != 0:
            raise RuntimeError(f"上传远程脚本失败: {proc.stderr.strip()}")

    def run_sudo_script(self, content: str) -> str:
        self.upload_script(content)
        cmd = self._ssh_base() + [f"sudo -S bash {shlex.quote(str(SCRIPT_PATH))}"]
        proc = subprocess.run(cmd, input=self.sudo_password + "\n", text=True, capture_output=True)
        if proc.returncode != 0:
            raise RuntimeError(f"执行远程脚本失败: {proc.stderr.strip() or proc.stdout.strip()}")
        return proc.stdout

    def api_json(self, method: str, path: str, **kwargs) -> Dict:
        resp = self.session.request(method, self.host_api_url + path, timeout=15, **kwargs)
        resp.raise_for_status()
        return resp.json()

    def list_clouds(self) -> List[Cloud]:
        data = self.api_json("GET", "/android")["data"]["list"]
        clouds = [
            Cloud(
                name=item["name"],
                index=int(item["indexNum"]),
                status=item["status"],
                data_path=item["dataPath"],
                created=item.get("created", "-"),
                started=item.get("started", "-"),
                ip=item.get("ip", "-"),
            )
            for item in data
        ]
        return sorted(clouds, key=lambda c: c.index)

    def wait_cloud_status(self, name: str, desired: str, timeout: int = 180) -> Cloud:
        deadline = time.time() + timeout
        while time.time() < deadline:
            for cloud in self.list_clouds():
                if cloud.name == name and cloud.status == desired:
                    return cloud
            time.sleep(2)
        raise TimeoutError(f"等待云机 {name} 进入状态 {desired} 超时")

    def stop_cloud(self, name: str) -> None:
        result = self.api_json("POST", "/android/stop", json={"name": name})
        if result.get("code") not in {0, 200}:
            raise RuntimeError(f"关闭云机失败: {result}")
        self.wait_cloud_status(name, "exited")

    def start_cloud(self, name: str) -> None:
        result = self.api_json("POST", "/android/start", json={"name": name})
        if result.get("code") not in {0, 200}:
            raise RuntimeError(f"启动云机失败: {result}")
        self.wait_cloud_status(name, "running")

    def inspect_image(self, image_path: str) -> ImageUsage:
        script = f"""
set -eu
img={shlex.quote(image_path)}
apparent=$(stat -c %s "$img")
blocks=$(stat -c %b "$img")
block512=$(stat -c %B "$img")
actual=$((blocks * block512))
block_count=$(dumpe2fs -h "$img" 2>/dev/null | awk -F: '/Block count:/{{gsub(/ /,\"\",$2); print $2; exit}}')
free_blocks=$(dumpe2fs -h "$img" 2>/dev/null | awk -F: '/Free blocks:/{{gsub(/ /,\"\",$2); print $2; exit}}')
block_size=$(dumpe2fs -h "$img" 2>/dev/null | awk -F: '/Block size:/{{gsub(/ /,\"\",$2); print $2; exit}}')
printf '{{"path":"%s","apparent_bytes":%s,"actual_bytes":%s,"block_count":%s,"free_blocks":%s,"block_size":%s}}\n' \
  "$img" "$apparent" "$actual" "${{block_count:-null}}" "${{free_blocks:-null}}" "${{block_size:-null}}"
"""
        out = self.run_sudo_script(script).strip().splitlines()[-1]
        obj = json.loads(out)
        return ImageUsage(**obj)

    def punch_holes(self, image_path: str) -> None:
        script = f"set -eu\nfallocate -d {shlex.quote(image_path)}\nsync\n"
        self.run_sudo_script(script)

    def repack_sparse(self, image_path: str) -> None:
        tmp = image_path + ".sparse.tmp"
        bak = image_path + ".bak.pre_sparse"
        script = f"""
set -eu
src={shlex.quote(image_path)}
tmp={shlex.quote(tmp)}
bak={shlex.quote(bak)}
rm -f "$tmp"
cp --sparse=always "$src" "$tmp"
chmod --reference="$src" "$tmp"
chown --reference="$src" "$tmp"
mv "$src" "$bak"
mv "$tmp" "$src"
sync
"""
        self.run_sudo_script(script)


def parse_targets(clouds: Iterable[Cloud], raw_targets: List[str]) -> List[Cloud]:
    clouds = list(clouds)
    by_name = {c.name: c for c in clouds}
    by_index = {str(c.index): c for c in clouds}
    selected: List[Cloud] = []
    for target in raw_targets:
        cloud = by_name.get(target) or by_index.get(target)
        if not cloud:
            raise SystemExit(f"未找到目标云机: {target}")
        selected.append(cloud)
    # 去重保序
    seen = set()
    uniq = []
    for c in selected:
        if c.name in seen:
            continue
        seen.add(c.name)
        uniq.append(c)
    return uniq


def print_cloud_table(clouds: List[Cloud], client: HostClient, inspect: bool = False) -> None:
    for cloud in clouds:
        print(f"[{cloud.index}] {cloud.name} | status={cloud.status} | dataPath={cloud.data_path}")
        if inspect:
            usage = client.inspect_image(f"{cloud.data_path}/userdata.img")
            internal = usage.internal_used_bytes
            waste = usage.sparse_waste_bytes
            print(
                f"    apparent={fmt_bytes(usage.apparent_bytes)} actual={fmt_bytes(usage.actual_bytes)} "
                f"internal_used={fmt_bytes(internal)} sparse_waste={fmt_bytes(waste)}"
            )


def main() -> int:
    parser = argparse.ArgumentParser(description="修复魔云腾导入云机 userdata.img 失去稀疏特性的工具")
    parser.add_argument("--host-api-url", default="http://192.168.2.125:8000")
    parser.add_argument("--ssh-user", default="user")
    parser.add_argument("--ssh-password", default="myt")
    parser.add_argument("--sudo-password", default="myt")
    parser.add_argument("--list", action="store_true", help="列出当前云机")
    parser.add_argument("--targets", nargs="*", default=[], help="云机名称或坑位号，例如: 2 4 或云机名")
    parser.add_argument("--apply", action="store_true", help="实际执行修复；默认只检查")
    parser.add_argument("--stop-start", action="store_true", help="若目标在运行，则自动停机→修复→重启")
    parser.add_argument("--repack-sparse", action="store_true", help="若 dig-holes 后仍不理想，再执行 cp --sparse=always 重打包")
    args = parser.parse_args()

    client = HostClient(
        host_api_url=args.host_api_url,
        ssh_user=args.ssh_user,
        ssh_password=args.ssh_password,
        sudo_password=args.sudo_password,
    )

    clouds = client.list_clouds()
    if args.list or not args.targets:
        print_cloud_table(clouds, client, inspect=True)
        if not args.targets:
            return 0

    targets = parse_targets(clouds, args.targets)

    for cloud in targets:
        image_path = f"{cloud.data_path}/userdata.img"
        before = client.inspect_image(image_path)
        print(f"\n=== [{cloud.index}] {cloud.name} ===")
        print(f"状态: {cloud.status}")
        print(f"镜像: {image_path}")
        print(
            f"修复前: apparent={fmt_bytes(before.apparent_bytes)} actual={fmt_bytes(before.actual_bytes)} "
            f"internal_used={fmt_bytes(before.internal_used_bytes)} sparse_waste={fmt_bytes(before.sparse_waste_bytes)}"
        )

        if not args.apply:
            continue

        restarted = False
        if cloud.status == "running":
            if not args.stop_start:
                print("跳过：云机正在运行。请加 --stop-start，或先手动停机后再执行 --apply。")
                continue
            print("正在停机...")
            client.stop_cloud(cloud.name)
            restarted = True

        print("执行 fallocate -d ...")
        client.punch_holes(image_path)
        after = client.inspect_image(image_path)
        print(
            f"dig-holes 后: apparent={fmt_bytes(after.apparent_bytes)} actual={fmt_bytes(after.actual_bytes)} "
            f"internal_used={fmt_bytes(after.internal_used_bytes)} sparse_waste={fmt_bytes(after.sparse_waste_bytes)}"
        )

        if args.repack_sparse and after.sparse_waste_bytes and after.sparse_waste_bytes > 512 * 1024 * 1024:
            print("执行 cp --sparse=always 重打包 ...")
            client.repack_sparse(image_path)
            after2 = client.inspect_image(image_path)
            print(
                f"重打包后: apparent={fmt_bytes(after2.apparent_bytes)} actual={fmt_bytes(after2.actual_bytes)} "
                f"internal_used={fmt_bytes(after2.internal_used_bytes)} sparse_waste={fmt_bytes(after2.sparse_waste_bytes)}"
            )

        if restarted:
            print("正在重启云机...")
            client.start_cloud(cloud.name)
            print("已恢复运行")

    return 0


if __name__ == "__main__":
    sys.exit(main())
