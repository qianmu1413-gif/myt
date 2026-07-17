#!/usr/bin/env python3
"""Apply the bounded ReDroid Radio/transport source changes, fail closed."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
from pathlib import Path


NORIL_ON = "ro.radio.noril=yes\n"
NORIL_OFF = "ro.radio.noril=no\n"
ETHERNET_FEATURE = (
    "    frameworks/native/data/etc/android.hardware.ethernet.xml:"
    "$(TARGET_COPY_OUT_VENDOR)/etc/permissions/android.hardware.ethernet.xml \\\n"
)
FILEGROUP_MARKER = "// AIF_MODEM_SIMULATOR_DEVICE_SOURCES_V1"
FILEGROUP = """

// AIF_MODEM_SIMULATOR_DEVICE_SOURCES_V1
filegroup {
    name: "aif_modem_simulator_upstream_sources",
    srcs: [
        "channel_monitor.cpp",
        "thread_looper.cpp",
        "command_parser.cpp",
        "modem_simulator.cpp",
        "modem_service.cpp",
        "sim_service.cpp",
        "network_service.cpp",
        "misc_service.cpp",
        "call_service.cpp",
        "data_service.cpp",
        "sms_service.cpp",
        "sup_service.cpp",
        "stk_service.cpp",
        "pdu_parser.cpp",
        "nvram_config.cpp",
    ],
}
"""


def sha256(data: str) -> str:
    return hashlib.sha256(data.encode()).hexdigest()


def atomic_write(path: Path, data: str) -> None:
    mode = path.stat().st_mode
    descriptor, temporary_name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(temporary, mode)
        os.replace(temporary, path)
    except Exception:
        temporary.unlink(missing_ok=True)
        raise


def patch_prop(source: str) -> tuple[str, str]:
    if source.count(NORIL_ON) == 1 and NORIL_OFF not in source:
        return source.replace(NORIL_ON, NORIL_OFF, 1), "patched"
    if source.count(NORIL_OFF) == 1 and NORIL_ON not in source:
        return source, "already_patched"
    raise ValueError("ReDroid no-RIL anchor is missing or ambiguous")


def patch_product(source: str) -> tuple[str, str]:
    if source.count(ETHERNET_FEATURE) == 1:
        return source.replace(ETHERNET_FEATURE, "", 1), "patched"
    if "android.hardware.ethernet.xml" not in source:
        return source, "already_patched"
    raise ValueError("ReDroid Ethernet feature anchor is missing or ambiguous")


def patch_android_bp(source: str) -> tuple[str, str]:
    if FILEGROUP_MARKER in source:
        if source.count(FILEGROUP_MARKER) != 1 or source.count(FILEGROUP.strip()) != 1:
            raise ValueError("AIF modem filegroup marker is incomplete or ambiguous")
        return source, "already_patched"
    if 'name: "modem_simulator_base"' not in source:
        raise ValueError("pinned Cuttlefish modem Android.bp anchor is missing")
    return source.rstrip() + FILEGROUP, "patched"


def apply(aosp_root: Path, execute: bool) -> dict[str, object]:
    root = aosp_root.resolve()
    targets = {
        "device/redroid/redroid.prop": patch_prop,
        "device/redroid/redroid.mk": patch_product,
        "device/google/cuttlefish/host/commands/modem_simulator/Android.bp": patch_android_bp,
    }
    prepared: list[tuple[Path, str, str, str]] = []
    for relative, patcher in targets.items():
        path = root / relative
        if not path.is_file():
            raise FileNotFoundError(f"pinned source is missing: {path}")
        original = path.read_text(encoding="utf-8")
        updated, action = patcher(original)
        prepared.append((path, original, updated, action))
    if execute:
        changed: list[tuple[Path, str]] = []
        try:
            for path, original, updated, action in prepared:
                if action == "patched":
                    atomic_write(path, updated)
                    changed.append((path, original))
        except Exception:
            for path, original in reversed(changed):
                atomic_write(path, original)
            raise
    return {
        "schema_version": "aif.redroid-telephony-source-patch/v1",
        "mode": "apply" if execute else "check",
        "files": [
            {
                "path": str(path),
                "before_sha256": sha256(original),
                "after_sha256": sha256(updated),
                "action": action if execute else ("would_patch" if action == "patched" else action),
            }
            for path, original, updated, action in prepared
        ],
        "identity_property_fallback": False,
        "result": "Passed",
        "status": "Confirmed",
        "runtime_result": "NotRun",
        "runtime_status": "Unknown",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aosp-root", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = apply(args.aosp_root, args.apply)
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(rendered)
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
