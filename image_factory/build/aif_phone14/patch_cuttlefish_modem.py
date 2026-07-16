#!/usr/bin/env python3
"""Apply the pinned, fail-closed AIF IMEI hook to Cuttlefish modem simulator source."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path


MARKER = "// AIF_MODEM_IDENTITY_V1"
SIM_MARKER = "// AIF_ICC_PROFILE_DIR_V1"
OLD_INCLUDE = '#include "host/commands/modem_simulator/misc_service.h"\n'
NEW_INCLUDE = OLD_INCLUDE + """#include <cstdlib>
#include <fstream>
#include <json/json.h>
#include <android-base/logging.h>
"""
OLD_IDENTITY_PATTERN = re.compile(
    r'^  const std::string identityGsmImei = "[0-9]{15}";$', re.MULTILINE
)
NEW_IDENTITY = """  const std::string identityGsmImei = AifImeiForModem(service_id_);
  if (identityGsmImei.empty()) {
    client.SendCommandResponse(kCmeErrorOperationNotAllowed);
    return;
  }
"""
HELPER = r'''
// AIF_MODEM_IDENTITY_V1
namespace {
std::string AifImeiForModem(int32_t modem_id) {
  const char* path = std::getenv("AIF_MODEM_IDENTITY_FILE");
  if (path == nullptr || path[0] == '\0') {
    LOG(ERROR) << "AIF_MODEM_IDENTITY_FILE is required";
    return {};
  }
  std::ifstream input(path);
  Json::Value root;
  Json::CharReaderBuilder builder;
  std::string errors;
  if (!input.is_open() || !Json::parseFromStream(builder, input, &root, &errors) ||
      root["schema_version"].asString() != "aif.cuttlefish-modem-identity/v1") {
    LOG(ERROR) << "Invalid AIF modem identity file";
    return {};
  }
  const auto& modems = root["modems"];
  if (!modems.isArray()) {
    return {};
  }
  for (const auto& modem : modems) {
    if (modem["modem_id"].asInt() != modem_id) {
      continue;
    }
    const std::string imei = modem["imei"].asString();
    if (imei.size() != 15 ||
        imei.find_first_not_of("0123456789") != std::string::npos) {
      LOG(ERROR) << "Invalid AIF IMEI for modem " << modem_id;
      return {};
    }
    return imei;
  }
  LOG(ERROR) << "Missing AIF IMEI for modem " << modem_id;
  return {};
}
}  // namespace
'''
SIM_OLD_INCLUDE = '#include "host/commands/modem_simulator/sim_service.h"\n'
SIM_NEW_INCLUDE = SIM_OLD_INCLUDE + "#include <cstdlib>\n"
SIM_PATH_ANCHOR = """  auto icc_profile_path = cuttlefish::modem::DeviceConfig::PerInstancePath(
      icc_profile_name.c_str());
  std::string file = icc_profile_path;
"""
SIM_PATH_REPLACEMENT = """  auto icc_profile_path = cuttlefish::modem::DeviceConfig::PerInstancePath(
      icc_profile_name.c_str());
  // AIF_ICC_PROFILE_DIR_V1
  bool aif_profile_required = false;
  const char* aif_profile_dir = std::getenv("AIF_ICC_PROFILE_DIR");
  if (aif_profile_dir != nullptr && aif_profile_dir[0] != '\\0') {
    aif_profile_required = true;
    icc_profile_path = std::string(aif_profile_dir) + "/" + icc_profile_name;
  }
  std::string file = icc_profile_path;
"""
SIM_FALLBACK_ANCHOR = """  if (!cuttlefish::FileExists(icc_profile_path) ||
      !cuttlefish::FileHasContent(icc_profile_path.c_str())) {
"""
SIM_FALLBACK_REPLACEMENT = SIM_FALLBACK_ANCHOR + """    if (aif_profile_required) {
      LOG(ERROR) << "Required AIF ICC profile is missing: " << icc_profile_path;
      sim_status_ = SIM_STATUS_ABSENT;
      return;
    }
"""
NVRAM_MARKER = "// AIF_MODEM_NVRAM_FILE_V1"
NVRAM_OLD_INCLUDE = '#include "host/commands/modem_simulator/nvram_config.h"\n'
NVRAM_NEW_INCLUDE = NVRAM_OLD_INCLUDE + "#include <cstdlib>\n"
NVRAM_OLD_PATHS = (
    """  auto nvram_config_path =
      cuttlefish::modem::DeviceConfig::PerInstancePath("modem_nvram.json");
""",
    """    const auto nvram_config_path = ConfigFileLocation();
""",
)
NVRAM_NEW_PATHS = (
    """  auto nvram_config_path =
      cuttlefish::modem::DeviceConfig::PerInstancePath("modem_nvram.json");
  // AIF_MODEM_NVRAM_FILE_V1
  bool aif_nvram_required = false;
  const char* aif_nvram_path = std::getenv("AIF_MODEM_NVRAM_FILE");
  if (aif_nvram_path != nullptr && aif_nvram_path[0] != '\\0') {
    aif_nvram_required = true;
    nvram_config_path = aif_nvram_path;
  }
""",
    """    auto nvram_config_path = ConfigFileLocation();
    // AIF_MODEM_NVRAM_FILE_V1
    bool aif_nvram_required = false;
    const char* aif_nvram_path = std::getenv("AIF_MODEM_NVRAM_FILE");
    if (aif_nvram_path != nullptr && aif_nvram_path[0] != '\\0') {
      aif_nvram_required = true;
      nvram_config_path = aif_nvram_path;
    }
""",
)
NVRAM_MISSING_ANCHOR = """    if (!cuttlefish::FileExists(nvram_config_path) ||
        !cuttlefish::FileHasContent(nvram_config_path.c_str())) {
"""
NVRAM_MISSING_REPLACEMENT = NVRAM_MISSING_ANCHOR + """      if (aif_nvram_required) {
        LOG(ERROR) << "Required AIF modem NVRAM is missing: " << nvram_config_path;
        delete ret;
        return nullptr;
      }
"""
NVRAM_LOAD_FAILURE_ANCHOR = """      if (!loaded) {
"""
NVRAM_LOAD_FAILURE_REPLACEMENT = NVRAM_LOAD_FAILURE_ANCHOR + """        if (aif_nvram_required) {
          LOG(ERROR) << "Required AIF modem NVRAM is invalid: " << nvram_config_path;
          delete ret;
          return nullptr;
        }
"""


def _sha256(data: str) -> str:
    return hashlib.sha256(data.encode()).hexdigest()


def _atomic_write(path: Path, data: str) -> None:
    """Replace one source file atomically while preserving its permission bits."""
    mode = path.stat().st_mode
    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{path.name}.", dir=str(path.parent)
    )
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


def patched_source(source: str) -> tuple[str, str]:
    if MARKER in source:
        if (
            source.count(MARKER) != 1
            or OLD_IDENTITY_PATTERN.search(source)
            or source.count(HELPER) != 1
            or source.count(NEW_IDENTITY) != 1
            or source.count("AIF_MODEM_IDENTITY_FILE") < 1
        ):
            raise ValueError("AIF modem marker exists without the complete pinned patch")
        return source, "already_patched"
    if source.count(OLD_INCLUDE) != 1:
        raise ValueError("pinned misc_service include anchor is missing or ambiguous")
    if len(OLD_IDENTITY_PATTERN.findall(source)) != 1:
        raise ValueError("pinned hard-coded IMEI anchor is missing or ambiguous")
    source = source.replace(OLD_INCLUDE, NEW_INCLUDE, 1)
    namespace_anchor = "namespace cuttlefish {\n"
    if source.count(namespace_anchor) != 1:
        raise ValueError("pinned cuttlefish namespace anchor is missing or ambiguous")
    source = source.replace(namespace_anchor, namespace_anchor + HELPER, 1)
    source = OLD_IDENTITY_PATTERN.sub(NEW_IDENTITY.rstrip("\n"), source, count=1)
    return source, "patched"


def patched_sim_source(source: str) -> tuple[str, str]:
    if SIM_MARKER in source:
        if (
            source.count(SIM_MARKER) != 1
            or source.count(SIM_PATH_REPLACEMENT) != 1
            or source.count(SIM_FALLBACK_REPLACEMENT) != 1
            or source.count("#include <cstdlib>") != 1
        ):
            raise ValueError("AIF SIM marker exists without the complete pinned patch")
        return source, "already_patched"
    anchors = (
        (SIM_OLD_INCLUDE, SIM_NEW_INCLUDE, "sim_service include"),
        (SIM_PATH_ANCHOR, SIM_PATH_REPLACEMENT, "ICC profile path"),
        (SIM_FALLBACK_ANCHOR, SIM_FALLBACK_REPLACEMENT, "ICC fallback"),
    )
    for old, _new, name in anchors:
        if source.count(old) != 1:
            raise ValueError(f"pinned {name} anchor is missing or ambiguous")
    for old, new, _name in anchors:
        source = source.replace(old, new, 1)
    return source, "patched"


def patched_nvram_source(source: str) -> tuple[str, str]:
    if NVRAM_MARKER in source:
        if (
            source.count(NVRAM_MARKER) != 1
            or sum(source.count(item) for item in NVRAM_NEW_PATHS) != 1
            or source.count(NVRAM_MISSING_REPLACEMENT) != 1
            or source.count(NVRAM_LOAD_FAILURE_REPLACEMENT) != 1
            or source.count("#include <cstdlib>") != 1
        ):
            raise ValueError("AIF NVRAM marker exists without the complete pinned patch")
        return source, "already_patched"
    if source.count(NVRAM_OLD_INCLUDE) != 1:
        raise ValueError("pinned nvram_config include anchor is missing or ambiguous")
    matching_paths = [
        (old, new)
        for old, new in zip(NVRAM_OLD_PATHS, NVRAM_NEW_PATHS)
        if source.count(old) == 1
    ]
    if len(matching_paths) != 1:
        raise ValueError("pinned modem NVRAM path anchor is missing or ambiguous")
    if source.count(NVRAM_MISSING_ANCHOR) != 1:
        raise ValueError("pinned modem NVRAM missing-file anchor is missing or ambiguous")
    if source.count(NVRAM_LOAD_FAILURE_ANCHOR) != 1:
        raise ValueError("pinned modem NVRAM load-failure anchor is missing or ambiguous")
    source = source.replace(NVRAM_OLD_INCLUDE, NVRAM_NEW_INCLUDE, 1)
    source = source.replace(matching_paths[0][0], matching_paths[0][1], 1)
    source = source.replace(NVRAM_MISSING_ANCHOR, NVRAM_MISSING_REPLACEMENT, 1)
    source = source.replace(
        NVRAM_LOAD_FAILURE_ANCHOR, NVRAM_LOAD_FAILURE_REPLACEMENT, 1
    )
    return source, "patched"


def apply(path: Path, execute: bool) -> dict[str, object]:
    original = path.read_text(encoding="utf-8")
    updated, action = patched_source(original)
    if execute and action == "patched":
        _atomic_write(path, updated)
    return {
        "schema_version": "aif.cuttlefish-modem-source-patch/v1",
        "mode": "apply" if execute else "check",
        "path": str(path.resolve()),
        "action": action if execute else ("would_patch" if action == "patched" else action),
        "before_sha256": _sha256(original),
        "after_sha256": _sha256(updated),
        "overall": {"result": "Passed", "status": "Confirmed"},
        "runtime_result": "NotRun",
        "runtime_status": "Unknown",
    }


def apply_sim(path: Path, execute: bool) -> dict[str, object]:
    original = path.read_text(encoding="utf-8")
    updated, action = patched_sim_source(original)
    if execute and action == "patched":
        _atomic_write(path, updated)
    return {
        "path": str(path.resolve()),
        "action": action if execute else ("would_patch" if action == "patched" else action),
        "before_sha256": _sha256(original),
        "after_sha256": _sha256(updated),
    }


def apply_nvram(path: Path, execute: bool) -> dict[str, object]:
    original = path.read_text(encoding="utf-8")
    updated, action = patched_nvram_source(original)
    if execute and action == "patched":
        _atomic_write(path, updated)
    return {
        "path": str(path.resolve()),
        "action": action if execute else ("would_patch" if action == "patched" else action),
        "before_sha256": _sha256(original),
        "after_sha256": _sha256(updated),
    }


def apply_pair(
    misc_path: Path, sim_path: Path, execute: bool
) -> dict[str, dict[str, object]]:
    """Validate both pinned sources before changing either source file."""
    misc_original = misc_path.read_text(encoding="utf-8")
    sim_original = sim_path.read_text(encoding="utf-8")
    misc_updated, misc_action = patched_source(misc_original)
    sim_updated, sim_action = patched_sim_source(sim_original)

    changed: list[tuple[Path, str, str]] = []
    if execute:
        try:
            if misc_action == "patched":
                _atomic_write(misc_path, misc_updated)
                changed.append((misc_path, misc_original, misc_updated))
            if sim_action == "patched":
                _atomic_write(sim_path, sim_updated)
                changed.append((sim_path, sim_original, sim_updated))
        except Exception:
            for path, original, _updated in reversed(changed):
                _atomic_write(path, original)
            raise

    def report(path: Path, original: str, updated: str, action: str) -> dict[str, object]:
        return {
            "path": str(path.resolve()),
            "action": action if execute else ("would_patch" if action == "patched" else action),
            "before_sha256": _sha256(original),
            "after_sha256": _sha256(updated),
        }

    return {
        "misc_service.cpp": report(
            misc_path, misc_original, misc_updated, misc_action
        ),
        "sim_service.cpp": report(sim_path, sim_original, sim_updated, sim_action),
    }


def apply_all(
    misc_path: Path, sim_path: Path, nvram_path: Path, execute: bool
) -> dict[str, dict[str, object]]:
    """Validate all identity/state sources before changing any source file."""
    paths = {
        "misc_service.cpp": (misc_path, patched_source),
        "sim_service.cpp": (sim_path, patched_sim_source),
        "nvram_config.cpp": (nvram_path, patched_nvram_source),
    }
    prepared: dict[str, tuple[Path, str, str, str]] = {}
    for name, (path, patcher) in paths.items():
        original = path.read_text(encoding="utf-8")
        updated, action = patcher(original)
        prepared[name] = (path, original, updated, action)
    changed: list[tuple[Path, str]] = []
    if execute:
        try:
            for path, original, updated, action in prepared.values():
                if action == "patched":
                    _atomic_write(path, updated)
                    changed.append((path, original))
        except Exception:
            for path, original in reversed(changed):
                _atomic_write(path, original)
            raise
    return {
        name: {
            "path": str(path.resolve()),
            "action": action if execute else ("would_patch" if action == "patched" else action),
            "before_sha256": _sha256(original),
            "after_sha256": _sha256(updated),
        }
        for name, (path, original, updated, action) in prepared.items()
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--aosp-root", type=Path, required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    misc_path = (
        args.aosp_root.resolve()
        / "device/google/cuttlefish/host/commands/modem_simulator/misc_service.cpp"
    )
    sim_path = (
        args.aosp_root.resolve()
        / "device/google/cuttlefish/host/commands/modem_simulator/sim_service.cpp"
    )
    nvram_path = (
        args.aosp_root.resolve()
        / "device/google/cuttlefish/host/commands/modem_simulator/nvram_config.cpp"
    )
    for path in (misc_path, sim_path, nvram_path):
        if not path.is_file():
            raise SystemExit(f"pinned Cuttlefish source is missing: {path}")
    file_reports = apply_all(misc_path, sim_path, nvram_path, args.apply)
    report = {
        "schema_version": "aif.cuttlefish-modem-source-patch/v1",
        "mode": "apply" if args.apply else "check",
        "files": file_reports,
        "overall": {"result": "Passed", "status": "Confirmed"},
        "runtime_result": "NotRun",
        "runtime_status": "Unknown",
    }
    rendered = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        try:
            with args.output.open("x", encoding="utf-8") as handle:
                handle.write(rendered)
        except FileExistsError as exc:
            raise SystemExit(f"refusing to overwrite report: {args.output}") from exc
    print(rendered, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
