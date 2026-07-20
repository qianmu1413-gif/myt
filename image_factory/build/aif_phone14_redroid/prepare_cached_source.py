#!/usr/bin/env python3
"""Restore only exact Factory-managed dirty files before a pinned repo sync."""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import subprocess
from pathlib import Path
from typing import Callable


HERE = Path(__file__).resolve().parent


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


redroid_patch = load("aif_cached_redroid_patch", HERE / "patch_redroid_telephony.py")
modem_patch = load(
    "aif_cached_modem_patch", HERE.parent / "aif_phone14/patch_cuttlefish_modem.py"
)
gnss_patch = load(
    "aif_cached_gnss_patch",
    HERE
    / "device_tree/device/aif/aif_phone14_redroid/providers/gnss/patch_upstream_example.py",
)
gralloc_patch = load(
    "aif_cached_gralloc_patch", HERE / "patch_redroid_gralloc_ycbcr.py"
)


PatchFunction = Callable[[str], tuple[str, str]]


def managed_text_patch(patcher: Callable[[str], str]) -> PatchFunction:
    def apply(source: str) -> tuple[str, str]:
        updated = patcher(source)
        return updated, "already_patched" if updated == source else "patched"

    return apply


def patch_misc_service(source: str) -> tuple[str, str]:
    updated, timezone_action = redroid_patch.patch_modem_timezone(source)
    updated, identity_action = modem_patch.patched_source(updated)
    return (
        updated,
        "patched"
        if "patched" in (timezone_action, identity_action)
        else "already_patched",
    )


MANAGED_FILES: tuple[tuple[str, str, PatchFunction], ...] = (
    ("device/redroid", "redroid.prop", redroid_patch.patch_prop),
    ("device/redroid", "redroid.mk", redroid_patch.patch_product),
    (
        "device/google/cuttlefish",
        "host/commands/modem_simulator/Android.bp",
        redroid_patch.patch_android_bp,
    ),
    (
        "device/google/cuttlefish",
        "host/commands/modem_simulator/data_service.cpp",
        redroid_patch.patch_modem_data_service,
    ),
    (
        "device/google/cuttlefish",
        "host/commands/modem_simulator/network_service.cpp",
        redroid_patch.patch_network_service,
    ),
    (
        "device/google/cuttlefish",
        "guest/hals/ril/reference-ril/reference-ril.c",
        redroid_patch.patch_reference_ril,
    ),
    (
        "device/google/cuttlefish",
        "guest/hals/ril/reference-libril/RefRadioModem.cpp",
        redroid_patch.patch_ref_radio_modem,
    ),
    (
        "device/google/cuttlefish",
        "guest/hals/ril/reference-libril/Android.bp",
        redroid_patch.patch_reference_libril_bp,
    ),
    (
        "device/google/cuttlefish",
        "host/commands/modem_simulator/misc_service.cpp",
        patch_misc_service,
    ),
    (
        "device/google/cuttlefish",
        "host/commands/modem_simulator/sim_service.cpp",
        modem_patch.patched_sim_source,
    ),
    (
        "device/google/cuttlefish",
        "host/commands/modem_simulator/nvram_config.cpp",
        modem_patch.patched_nvram_source,
    ),
    (
        "hardware/interfaces",
        "gnss/aidl/default/Gnss.cpp",
        managed_text_patch(gnss_patch.patch_cpp),
    ),
    (
        "hardware/interfaces",
        "gnss/aidl/default/Gnss.h",
        managed_text_patch(gnss_patch.patch_header),
    ),
    (
        "hardware/interfaces",
        "gnss/aidl/default/Android.bp",
        managed_text_patch(gnss_patch.patch_blueprint),
    ),
    (
        "vendor/redroid",
        "gralloc/gralloc.cpp",
        gralloc_patch.patch_gralloc_cpp,
    ),
    (
        "vendor/redroid",
        "gralloc/mapper.cpp",
        gralloc_patch.patch_mapper_cpp,
    ),
    (
        "vendor/redroid",
        "gralloc/gralloc_priv.h",
        gralloc_patch.patch_gralloc_priv,
    ),
)

# The persistent CNB checkout can contain a byte-exact prior managed output.
# Accept only these two known predecessor transforms, restore HEAD, then let
# the normal R48 patch stage generate and seal the new combined output.
PREVIOUS_MANAGED_PATCHERS: dict[tuple[str, str], tuple[PatchFunction, ...]] = {
    (
        "device/google/cuttlefish",
        "host/commands/modem_simulator/network_service.cpp",
    ): (redroid_patch.patch_network_physical_channel,),
    (
        "device/google/cuttlefish",
        "host/commands/modem_simulator/misc_service.cpp",
    ): (modem_patch.patched_source,),
}


def git_head_file(repository: Path, relative: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(repository), "show", f"HEAD:{relative}"]
    ).decode("utf-8")


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def prepare(aosp_root: Path) -> dict[str, object]:
    root = aosp_root.resolve()
    reports: list[dict[str, str]] = []
    prepared: list[tuple[Path, str, str]] = []
    for project, relative, patcher in MANAGED_FILES:
        repository = root / project
        path = repository / relative
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError(f"managed cached source is missing: {path}")
        head_commit = subprocess.check_output(
            ["git", "-C", str(repository), "rev-parse", "HEAD"], text=True
        ).strip()
        head = git_head_file(repository, relative)
        expected, action = patcher(head)
        if action != "patched":
            raise ValueError(f"Git HEAD already contains a direct Factory patch: {path}")
        previous_outputs: set[str] = set()
        for previous_patcher in PREVIOUS_MANAGED_PATCHERS.get(
            (project, relative), ()
        ):
            previous, previous_action = previous_patcher(head)
            if previous_action != "patched" or previous in (head, expected):
                raise ValueError(
                    f"invalid previous managed patch contract for cached source: {path}"
                )
            previous_outputs.add(previous)
        current = path.read_text(encoding="utf-8")
        if current == head:
            result = "already_clean"
        elif current == expected:
            result = "restored_managed_patch"
            prepared.append((path, current, head))
        elif current in previous_outputs:
            result = "restored_previous_managed_patch"
            prepared.append((path, current, head))
        else:
            raise ValueError(f"refusing to overwrite unknown cached source change: {path}")
        reports.append(
            {
                "project": project,
                "path": relative,
                "head_commit": head_commit,
                "head_sha256": sha256(head),
                "managed_patch_sha256": sha256(expected),
                "observed_sha256": sha256(current),
                "action": result,
            }
        )

    restored: list[tuple[Path, str]] = []
    try:
        for path, current, head in prepared:
            redroid_patch.atomic_write(path, head)
            restored.append((path, current))
    except Exception:
        for path, current in reversed(restored):
            redroid_patch.atomic_write(path, current)
        raise

    return {
        "schema_version": "aif.redroid-cached-source-prepare/v1",
        "files": reports,
        "result": "Passed",
        "status": "Confirmed",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aosp-root", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    report = prepare(args.aosp_root)
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(rendered)
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
