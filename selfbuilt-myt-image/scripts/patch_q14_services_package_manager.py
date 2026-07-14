#!/usr/bin/env python3
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import zlib
import zipfile
from pathlib import Path


SUPPORTED_SERVICES_SHA256 = "20f095b0e6221777988d4c29c3106a4ae005e51482eb0783bd1c1f7ab5410fd2"
TARGET_DEX = "classes2.dex"
CODE_ITEM_HEADER_SIZE = 16

LOADER_CODE_OFFSET = 2_379_008
LOADER_EXPECTED_ENTRY = bytes.fromhex("7100ab160000")
LOADER_PATCHED_ENTRY = bytes.fromhex("0e0000000000")

GET_INSTALLED_PACKAGES_CODE_OFFSET = 2_361_964
GET_INSTALLED_PACKAGES_EXPECTED_ENTRY = bytes.fromhex(
    "7100ba1300000a006e2008590b000c0113021027"
)
GET_INSTALLED_PACKAGES_PATCHED_ENTRY = bytes.fromhex(
    # Reuse the method's original AOSP delegate sequence, then return immediately.
    # The trailing nop keeps the replacement aligned to an existing instruction boundary.
    "6e1064590b000c0472402755c4ed0c0e110e0000"
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def repair_dex_header(data: bytearray) -> None:
    data[12:32] = hashlib.sha1(data[32:]).digest()
    checksum = zlib.adler32(data[12:]) & 0xFFFFFFFF
    data[8:12] = struct.pack("<I", checksum)


def patch_region(
    data: bytearray,
    *,
    method: str,
    code_item_offset: int,
    expected: bytes,
    replacement: bytes,
    behavior: str,
) -> dict[str, object]:
    if len(expected) != len(replacement):
        raise RuntimeError(f"{method}: replacement length must match expected length")
    instruction_offset = code_item_offset + CODE_ITEM_HEADER_SIZE
    actual = bytes(data[instruction_offset : instruction_offset + len(expected)])
    if actual != expected:
        raise RuntimeError(
            f"unsupported classes2.dex: expected {method} entry "
            f"{expected.hex()} at offset {instruction_offset}, found {actual.hex()}"
        )
    data[instruction_offset : instruction_offset + len(replacement)] = replacement
    return {
        "method": method,
        "code_item_offset": code_item_offset,
        "instruction_offset": instruction_offset,
        "before": expected.hex(),
        "after": replacement.hex(),
        "behavior": behavior,
    }


def patch_target_dex(data: bytes) -> tuple[bytes, list[dict[str, object]]]:
    patched = bytearray(data)
    patches = [
        patch_region(
            patched,
            method="com.android.server.pm.IPackageManagerBase.ensureFakePackagesLoaded()V",
            code_item_offset=LOADER_CODE_OFFSET,
            expected=LOADER_EXPECTED_ENTRY,
            replacement=LOADER_PATCHED_ENTRY,
            behavior="return-void at method entry; custom fake/hidden package catalog is not loaded",
        ),
        patch_region(
            patched,
            method=(
                "com.android.server.pm.IPackageManagerBase.getInstalledPackages(JI)"
                "Landroid/content/pm/ParceledListSlice;"
            ),
            code_item_offset=GET_INSTALLED_PACKAGES_CODE_OFFSET,
            expected=GET_INSTALLED_PACKAGES_EXPECTED_ENTRY,
            replacement=GET_INSTALLED_PACKAGES_PATCHED_ENTRY,
            behavior=(
                "delegate directly to Computer.getInstalledPackages and return; custom package "
                "injection, hiding, mapping, and signature-spoof branches are bypassed"
            ),
        ),
    ]
    repair_dex_header(patched)
    return bytes(patched), patches


def patch_services_jar(input_path: Path, output_path: Path) -> dict[str, object]:
    source = input_path.read_bytes()
    source_sha256 = sha256_bytes(source)
    if source_sha256 != SUPPORTED_SERVICES_SHA256:
        raise RuntimeError(
            "unsupported services.jar: "
            f"sha256={source_sha256}, expected={SUPPORTED_SERVICES_SHA256}"
        )
    if output_path.exists():
        raise RuntimeError(f"output already exists: {output_path}")

    with zipfile.ZipFile(input_path, "r") as src:
        names = src.namelist()
        if TARGET_DEX not in names:
            raise RuntimeError(f"missing {TARGET_DEX} in {input_path}")
        target_before = src.read(TARGET_DEX)
        target_after, patches = patch_target_dex(target_before)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(output_path, "w", allowZip64=True) as dst:
            for info in src.infolist():
                payload = target_after if info.filename == TARGET_DEX else src.read(info.filename)
                dst.writestr(info, payload)

    with zipfile.ZipFile(output_path, "r") as verified:
        if verified.namelist() != names:
            raise RuntimeError("patched services.jar entry order changed")
        if verified.testzip() is not None:
            raise RuntimeError("patched services.jar failed ZIP CRC verification")
        verified_dex = verified.read(TARGET_DEX)
        for patch in patches:
            instruction_offset = int(patch["instruction_offset"])
            replacement = bytes.fromhex(str(patch["after"]))
            if verified_dex[instruction_offset : instruction_offset + len(replacement)] != replacement:
                raise RuntimeError(
                    f"patched method entry was not preserved: {patch['method']}"
                )

    return {
        "status": "success",
        "input": str(input_path),
        "output": str(output_path),
        "input_sha256": source_sha256,
        "output_sha256": sha256_bytes(output_path.read_bytes()),
        "input_size": input_path.stat().st_size,
        "output_size": output_path.stat().st_size,
        "target_dex_sha256_before": sha256_bytes(target_before),
        "target_dex_sha256_after": sha256_bytes(target_after),
        "patches": patches,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Patch the supported Moyunteng Q14 services.jar so package enumeration uses the "
            "native Android path and the custom package catalog cannot inject or hide packages."
        )
    )
    parser.add_argument("--input", required=True, help="Supported Q14 services.jar")
    parser.add_argument("--output", required=True, help="Patched services.jar output")
    parser.add_argument("--summary", help="Optional JSON summary output")
    return parser


def main() -> int:
    args = build_parser().parse_args()
    result = patch_services_jar(
        Path(args.input).expanduser().resolve(),
        Path(args.output).expanduser().resolve(),
    )
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.summary:
        summary_path = Path(args.summary).expanduser().resolve()
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
