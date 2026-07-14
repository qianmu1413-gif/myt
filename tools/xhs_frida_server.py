#!/usr/bin/env python3
"""Manage frida-server on an authorized Android test device."""

from __future__ import annotations

import argparse
import lzma
import os
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path


DEFAULT_REMOTE = "/data/local/tmp/frida-server"


def run(args: list[str], *, timeout: int = 60, check: bool = False) -> subprocess.CompletedProcess[str]:
    completed = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    if check and completed.returncode != 0:
        raise RuntimeError(
            f"command failed: {' '.join(args)}\nstdout={completed.stdout.strip()}\nstderr={completed.stderr.strip()}"
        )
    return completed


def adb(serial: str, *args: str, timeout: int = 60, check: bool = False) -> subprocess.CompletedProcess[str]:
    return run(["adb", "-s", serial, *args], timeout=timeout, check=check)


def shell(serial: str, command: str, *, timeout: int = 60, check: bool = False) -> subprocess.CompletedProcess[str]:
    return adb(serial, "shell", command, timeout=timeout, check=check)


def detect_frida_version() -> str:
    try:
        import frida  # type: ignore
    except Exception as exc:
        raise SystemExit(f"Python frida module is not available: {exc}") from exc
    return str(frida.__version__)


def detect_arch(serial: str) -> str:
    result = shell(serial, "getprop ro.product.cpu.abi", timeout=10, check=True)
    abi = result.stdout.strip()
    mapping = {
        "arm64-v8a": "android-arm64",
        "armeabi-v7a": "android-arm",
        "x86_64": "android-x86_64",
        "x86": "android-x86",
    }
    if abi not in mapping:
        raise SystemExit(f"Unsupported Android ABI for frida-server auto download: {abi}")
    return mapping[abi]


def download_server(version: str, arch: str, cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    binary = cache_dir / f"frida-server-{version}-{arch}"
    if binary.exists() and binary.stat().st_size > 0:
        return binary

    archive = cache_dir / f"{binary.name}.xz"
    url = f"https://github.com/frida/frida/releases/download/{version}/{archive.name}"
    print(f"Downloading {url}", file=sys.stderr)
    with urllib.request.urlopen(url, timeout=120) as response:
        archive.write_bytes(response.read())
    binary.write_bytes(lzma.decompress(archive.read_bytes()))
    binary.chmod(0o755)
    return binary


def ensure_adb(serial: str) -> None:
    if not shutil.which("adb"):
        raise SystemExit("adb not found in PATH")
    if ":" in serial:
        run(["adb", "connect", serial], timeout=10)


def install(serial: str, local_binary: Path, remote_path: str) -> None:
    adb(serial, "push", str(local_binary), remote_path, timeout=120, check=True)
    shell(serial, f"chmod 755 {remote_path}", check=True)


def stop(serial: str, remote_path: str) -> None:
    escaped = remote_path.replace("'", "'\\''")
    shell(serial, f"pkill -f '{escaped}' >/dev/null 2>&1 || true", timeout=10)
    shell(serial, "pkill -f frida-server >/dev/null 2>&1 || true", timeout=10)


def start(serial: str, remote_path: str, port: int) -> None:
    stop(serial, remote_path)
    shell(
        serial,
        f"nohup {remote_path} -l 127.0.0.1:{port} >/data/local/tmp/frida-server.log 2>&1 &",
        timeout=10,
    )
    adb(serial, "forward", f"tcp:{port}", f"tcp:{port}", timeout=10, check=True)


def status(serial: str, port: int) -> dict[str, str]:
    ps = shell(serial, "ps -A | grep -i frida || true", timeout=10)
    sockets = shell(serial, f"ss -ltnp 2>/dev/null | grep ':{port}' || true", timeout=10)
    forwards = run(["adb", "forward", "--list"], timeout=10)
    return {
        "processes": ps.stdout.strip(),
        "sockets": sockets.stdout.strip(),
        "forwards": "\n".join(line for line in forwards.stdout.splitlines() if str(port) in line),
    }


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial", required=True, help="ADB serial, for example 192.168.2.125:30200")
    parser.add_argument("--remote-path", default=DEFAULT_REMOTE)
    parser.add_argument("--port", type=int, default=27042)
    parser.add_argument("--cache-dir", default="run-logs/frida")
    parser.add_argument("--version", default="", help="Defaults to installed Python frida module version")
    parser.add_argument("--arch", default="", help="Defaults to detected Android ABI")
    parser.add_argument("--local-binary", default="", help="Use an existing local frida-server binary")
    parser.add_argument("--install", action="store_true", help="Push frida-server to the device")
    parser.add_argument("--start", action="store_true", help="Start frida-server and adb forward")
    parser.add_argument("--stop", action="store_true", help="Stop frida-server")
    parser.add_argument("--status", action="store_true", help="Print device frida status")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    ensure_adb(args.serial)

    if args.stop:
        stop(args.serial, args.remote_path)

    if args.install:
        if args.local_binary:
            local_binary = Path(args.local_binary).expanduser().resolve()
            if not local_binary.exists():
                raise SystemExit(f"local frida-server not found: {local_binary}")
        else:
            version = args.version or detect_frida_version()
            arch = args.arch or detect_arch(args.serial)
            local_binary = download_server(version, arch, Path(args.cache_dir).resolve())
        install(args.serial, local_binary, args.remote_path)

    if args.start:
        start(args.serial, args.remote_path, args.port)

    if args.status or not any([args.install, args.start, args.stop]):
        print(status(args.serial, args.port))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
