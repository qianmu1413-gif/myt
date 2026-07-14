#!/usr/bin/env python3
"""
从历史验证码夹具中回放成功结果，预热 selector memory。
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Iterable

import jshook as solver


ROOT = Path(__file__).resolve().parent
DEFAULT_ARTIFACT_ROOT = ROOT / "run-logs" / "registrations"


def iter_artifact_dirs(paths: Iterable[str]) -> list[Path]:
    dirs: list[Path] = []
    raw_items = [Path(item).expanduser() for item in paths if str(item).strip()]
    if not raw_items:
        raw_items = [DEFAULT_ARTIFACT_ROOT]
    for item in raw_items:
        if item.is_dir() and item.name.endswith("_artifacts"):
            dirs.append(item)
            continue
        if item.is_dir():
            dirs.extend(sorted(path for path in item.rglob("*_artifacts") if path.is_dir()))
    seen: set[str] = set()
    unique: list[Path] = []
    for path in dirs:
        key = str(path.resolve())
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def iter_fixture_pairs(artifact_dir: Path) -> Iterable[tuple[Path, Path]]:
    for png_path in sorted(artifact_dir.glob("*sms_send_captcha_attempt_*.png")):
        xml_path = png_path.with_suffix(".xml")
        if xml_path.exists():
            yield png_path, xml_path


def main() -> int:
    parser = argparse.ArgumentParser(description="从历史验证码夹具中回放成功结果，预热 selector memory")
    parser.add_argument("--artifact-dir", action="append", default=[], help="验证码 artifacts 目录，可重复传入")
    parser.add_argument("--limit", type=int, default=200, help="最多处理多少组夹具")
    args = parser.parse_args()

    artifact_dirs = iter_artifact_dirs(args.artifact_dir)
    fixture_pairs: list[tuple[Path, Path]] = []
    for artifact_dir in artifact_dirs:
        for pair in iter_fixture_pairs(artifact_dir):
            fixture_pairs.append(pair)
            if len(fixture_pairs) >= max(1, args.limit):
                break
        if len(fixture_pairs) >= max(1, args.limit):
            break

    fixtures_used = 0
    memory_images_added = 0
    failures: list[dict[str, str]] = []

    for png_path, xml_path in fixture_pairs:
        payload = {
            "screen": {
                "screenshot_path": str(png_path),
                "hierarchy_xml": xml_path.read_text(encoding="utf-8", errors="ignore"),
            }
        }
        try:
            analysis = solver.inspect_challenge_payload(payload)
            if not analysis.get("ready"):
                continue
            result = solver.solve_payload(payload)
            if not result.get("success"):
                continue
            if not result.get("selector") or len(result.get("selected_tiles") or []) != 2:
                continue
            memory_images_added += int(solver.save_selector_memory(payload=payload, analysis=analysis, solution=result) or 0)
            fixtures_used += 1
        except Exception as exc:
            failures.append({"png": str(png_path), "xml": str(xml_path), "error": str(exc)})

    print(
        json.dumps(
            {
                "artifact_dirs": [str(path) for path in artifact_dirs],
                "fixture_pairs": len(fixture_pairs),
                "fixtures_used": fixtures_used,
                "memory_images_added": memory_images_added,
                "failures": failures,
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
