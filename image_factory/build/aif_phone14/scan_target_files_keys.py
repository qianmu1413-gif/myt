#!/usr/bin/env python3
"""Scan signed target-files metadata for forbidden default-key and tag surfaces."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path
from typing import Any


FORBIDDEN = {
    "testkey_token": re.compile(r"(?i)(?:^|[/_\\.-])testkey(?:$|[/_\\.-])"),
    "test_keys_tag": re.compile(r"(?i)\btest-keys\b"),
    "dev_keys_tag": re.compile(r"(?i)\bdev-keys\b"),
    "aosp_default_security_path": re.compile(
        r"(?i)build/target/product/security/(?:testkey|platform|shared|media|networkstack)"
    ),
}
TEXT_ENTRY = re.compile(
    r"(?:^|/)(?:apkcerts\.txt|apexkeys\.txt|misc_info\.txt|build\.prop|prop\.default)$"
)
TAG_LINE = re.compile(r"(?m)^ro(?:\.[A-Za-z0-9_.-]+)?\.build\.tags=([^\r\n]+)$")
AVB_LINE = re.compile(r"(?m)^avb_enable=(true|1)$")


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def scan(path: Path) -> dict[str, Any]:
    hits: list[dict[str, str]] = []
    scanned_entries: list[str] = []
    observed_tags: set[str] = set()
    avb_enabled = False
    try:
        with zipfile.ZipFile(path) as archive:
            for info in archive.infolist():
                if info.is_dir() or not TEXT_ENTRY.search(info.filename):
                    continue
                scanned_entries.append(info.filename)
                text = archive.read(info).decode("utf-8", errors="replace")
                for rule, pattern in FORBIDDEN.items():
                    if pattern.search(text):
                        hits.append({"entry": info.filename, "rule": rule})
                observed_tags.update(match.strip() for match in TAG_LINE.findall(text))
                if AVB_LINE.search(text):
                    avb_enabled = True
    except (OSError, zipfile.BadZipFile) as exc:
        return {
            "schema_version": "aif.test-key-scan/v1",
            "target_files_sha256": sha256_file(path) if path.is_file() else None,
            "result": "Failed",
            "status": "Confirmed",
            "reason": f"target-files cannot be inspected: {type(exc).__name__}",
            "hits": [],
            "assertion_boundary": "No signature or runtime assertion was made.",
        }

    release_tag = "release-keys" in observed_tags
    checks = {
        "metadata_entries_present": bool(scanned_entries),
        "forbidden_key_or_tag_hits_absent": not hits,
        "release_keys_tag_observed": release_tag,
        "avb_enable_observed": avb_enabled,
    }
    passed = all(checks.values())
    return {
        "schema_version": "aif.test-key-scan/v1",
        "target_files_sha256": sha256_file(path),
        "scanned_entries": sorted(scanned_entries),
        "observed_build_tags": sorted(observed_tags),
        "checks": checks,
        "hits": sorted(hits, key=lambda item: (item["entry"], item["rule"])),
        "result": "Passed" if passed else "Failed",
        "status": "Confirmed",
        "assertion_boundary": (
            "This scans target-files metadata and build tags. Public certificate fingerprints "
            "and runtime AVB evidence remain independently required."
        ),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("target_files", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = scan(args.target_files)
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        try:
            with args.output.open("x", encoding="utf-8") as handle:
                handle.write(rendered)
        except FileExistsError as exc:
            raise SystemExit(f"refusing to overwrite key scan report: {args.output}") from exc
    print(rendered, end="")
    return 0 if report["result"] == "Passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
