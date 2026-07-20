#!/usr/bin/env python3
"""Bind the pinned AOSP GNSS example service to the AIF route source."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import pathlib
import re
import tempfile


GNSS_CPP = pathlib.Path("hardware/interfaces/gnss/aidl/default/Gnss.cpp")
GNSS_H = pathlib.Path("hardware/interfaces/gnss/aidl/default/Gnss.h")
ANDROID_BP = pathlib.Path("hardware/interfaces/gnss/aidl/default/Android.bp")


def replace_once(source: str, old: str, new: str, label: str) -> str:
    count = source.count(old)
    if count != 1:
        raise ValueError(f"pinned upstream anchor mismatch for {label}: {count}")
    return source.replace(old, new, 1)


def require_markers(source: str, markers: tuple[str, ...], label: str) -> None:
    for marker in markers:
        count = source.count(marker)
        if count != 1:
            raise ValueError(f"incomplete managed patch for {label}: {marker!r} count={count}")


def verify_header(source: str) -> None:
    require_markers(
        source,
        ('#include "AifGnssRouteSource.h"', "mAifRouteSource;"),
        "Gnss.h",
    )


def verify_cpp(source: str) -> None:
    require_markers(
        source,
        (
            "constexpr char kAifRoutePath[]",
            "              kAifRoutePath)) {}",
            "mAifRouteSource->location()",
            "mAifRouteSource->reset()",
            "mAifRouteSource->satellites()",
            'AIF software GNSS provider',
        ),
        "Gnss.cpp",
    )
    if "Utils::getMockSvInfoList()" in source or "Google, Cuttlefish" in source:
        raise ValueError("incomplete managed patch for Gnss.cpp: upstream identity/data remains")


def verify_blueprint(source: str) -> None:
    require_markers(
        source,
        (
            'name: "android.hardware.gnss-service.example"',
            '"android.hardware.gnss-V3-ndk"',
            'name: "com.android.hardware.gnss"',
            '"libaif-gnss-route-source"',
        ),
        "Android.bp",
    )


def verify_pinned_upstream_blueprint(source: str) -> None:
    require_markers(
        source,
        (
            'name: "android.hardware.gnss-service.example"',
            '"android.hardware.gnss-V3-ndk"',
            'name: "com.android.hardware.gnss"',
            '        "android.hardware.gnss@common-default-lib",',
        ),
        "pinned r45 Android.bp",
    )
    if '"android.hardware.gnss-V4-ndk"' in source:
        raise ValueError("pinned r45 GNSS unexpectedly links AIDL V4")


def patch_header(source: str) -> str:
    marker = '#include "AifGnssRouteSource.h"\n'
    if marker in source:
        verify_header(source)
        return source
    source = replace_once(
        source,
        '#include "GnssPowerIndication.h"\n',
        '#include "GnssPowerIndication.h"\n#include "AifGnssRouteSource.h"\n',
        "Gnss.h include",
    )
    source = replace_once(
        source,
        "    mutable std::mutex mMutex;\n",
        "    mutable std::mutex mMutex;\n"
        "    std::unique_ptr<aif::gnss::AifGnssRouteSource> mAifRouteSource;\n",
        "Gnss.h route member",
    )
    verify_header(source)
    return source


def patch_cpp(source: str) -> str:
    marker = "kAifRoutePath"
    if marker in source:
        verify_cpp(source)
        return source
    source = replace_once(
        source,
        "constexpr int TTFF_MILLIS = 2200;\n",
        'constexpr int TTFF_MILLIS = 2200;\n'
        'constexpr char kAifRoutePath[] = "/vendor/etc/aif/gnss_route.csv";\n',
        "Gnss.cpp route path",
    )
    source = replace_once(
        source,
        "Gnss::Gnss() : mMinIntervalMs(1000), mFirstFixReceived(false) {}\n",
        "Gnss::Gnss()\n"
        "    : mMinIntervalMs(1000),\n"
        "      mFirstFixReceived(false),\n"
        "      mAifRouteSource(std::make_unique<aif::gnss::AifGnssRouteSource>(\n"
        "              kAifRoutePath)) {}\n",
        "Gnss.cpp constructor",
    )
    source, name_count = re.subn(
        r'            \.name = "Google, Cuttlefish, AIDL v[0-9]+",\n',
        '            .name = "AIF software GNSS provider",\n',
        source,
        count=1,
    )
    if name_count != 1:
        raise ValueError(f"pinned upstream anchor mismatch for GnssSystemInfo.name: {name_count}")
    source = replace_once(
        source,
        "std::unique_ptr<GnssLocation> Gnss::getLocationFromHW() {\n"
        "    if (!::android::hardware::gnss::common::ReplayUtils::hasFixedLocationDeviceFile()) {\n"
        "        return nullptr;\n"
        "    }\n"
        "    std::string inputStr =\n"
        "            ::android::hardware::gnss::common::DeviceFileReader::Instance().getLocationData();\n"
        "    return ::android::hardware::gnss::common::FixLocationParser::getLocationFromInputStr(inputStr);\n"
        "}\n",
        "std::unique_ptr<GnssLocation> Gnss::getLocationFromHW() {\n"
        "    return std::make_unique<GnssLocation>(mAifRouteSource->location());\n"
        "}\n",
        "Gnss.cpp location source",
    )
    source = replace_once(
        source,
        "    mIsActive = true;\n"
        "    mThreadBlocker.reset();\n",
        "    mIsActive = true;\n"
        "    mAifRouteSource->reset();\n"
        "    mThreadBlocker.reset();\n",
        "Gnss.cpp route reset",
    )
    source = replace_once(
        source,
        "        auto svStatus = filterBlocklistedSatellites(Utils::getMockSvInfoList());\n",
        "        auto svStatus = filterBlocklistedSatellites(mAifRouteSource->satellites());\n",
        "Gnss.cpp satellite source",
    )
    verify_cpp(source)
    return source


def patch_blueprint(source: str) -> str:
    verify_pinned_upstream_blueprint(source)
    marker = '"libaif-gnss-route-source"'
    if marker in source:
        verify_blueprint(source)
        return source
    source = replace_once(
        source,
        '        "android.hardware.gnss@common-default-lib",\n',
        '        "android.hardware.gnss@common-default-lib",\n'
        '        "libaif-gnss-route-source",\n',
        "GNSS Android.bp static library",
    )
    verify_blueprint(source)
    return source


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def atomic_write(path: pathlib.Path, text: str) -> None:
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except Exception:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def apply(root: pathlib.Path, write: bool) -> dict[str, object]:
    patchers = {
        GNSS_CPP: patch_cpp,
        GNSS_H: patch_header,
        ANDROID_BP: patch_blueprint,
    }
    pending: list[tuple[pathlib.Path, str]] = []
    files: list[dict[str, str]] = []
    for relative, patcher in patchers.items():
        path = root / relative
        if path.is_symlink() or not path.is_file():
            raise FileNotFoundError(f"pinned upstream GNSS source is missing: {path}")
        before = path.read_text(encoding="utf-8")
        after = patcher(before)
        action = "already_patched" if before == after else "patched"
        pending.append((path, after))
        files.append(
            {
                "path": str(relative),
                "before_sha256": digest(before),
                "after_sha256": digest(after),
                "action": action,
            }
        )
    if write:
        for path, content in pending:
            atomic_write(path, content)
    return {
        "schema_version": "aif.gnss-upstream-route-patch/v1",
        "source_revision": "android-14.0.0_r45",
        "files": files,
        "result": "Passed",
        "status": "Confirmed",
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aosp-root", type=pathlib.Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--output", type=pathlib.Path)
    args = parser.parse_args()
    report = apply(args.aosp_root.resolve(), args.apply)
    rendered = json.dumps(report, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as handle:
            handle.write(rendered)
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
