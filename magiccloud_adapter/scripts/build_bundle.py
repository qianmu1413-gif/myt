#!/usr/bin/env python3
"""Build a deterministic, self-contained MagicCloud V3 adapter candidate."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import shutil
import struct
import tarfile
import tempfile
import zipfile
from pathlib import Path
from typing import Any


class BundleError(ValueError):
    pass


REQUIRED_FILES = (
    "oci-layout",
    "index.json",
    "bin/adb",
    "bin/aif-control-api",
    "init/aif-control-api.rc",
    "init/aif-identity.rc",
    "contract/runtime.json",
)
REQUIRED_LAYER_PATHS = {
    "system/framework/framework.jar",
    "vendor/bin/hw/android.hardware.radio-service.aif",
    "vendor/bin/hw/android.hardware.security.keymint-service.aif",
    "system/etc/init/aif-startup.rc",
}


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _elf_machine_bytes(payload: bytes, name: str) -> int:
    if len(payload) < 120 or payload[:4] != b"\x7fELF" or payload[4:7] != b"\x02\x01\x01":
        raise BundleError(f"runtime executable is not a 64-bit little-endian ELF: {name}")
    elf_type, machine, version = struct.unpack_from("<HHI", payload, 16)
    program_offset = struct.unpack_from("<Q", payload, 32)[0]
    header_size, program_entry_size, program_count = struct.unpack_from("<HHH", payload, 52)
    if elf_type not in {2, 3} or machine != 183 or version != 1:
        raise BundleError(f"runtime executable is not an ARM64 executable: {name}")
    if header_size != 64 or program_entry_size != 56 or program_count < 1:
        raise BundleError(f"runtime executable has no valid program table: {name}")
    if program_offset < header_size or program_offset + program_entry_size * program_count > len(payload):
        raise BundleError(f"runtime executable program table is truncated: {name}")
    executable_load = False
    for offset in range(program_offset, program_offset + program_entry_size * program_count, program_entry_size):
        segment_type, flags = struct.unpack_from("<II", payload, offset)
        file_offset = struct.unpack_from("<Q", payload, offset + 8)[0]
        file_size = struct.unpack_from("<Q", payload, offset + 32)[0]
        if file_offset + file_size > len(payload):
            raise BundleError(f"runtime executable segment is truncated: {name}")
        executable_load = executable_load or (segment_type == 1 and bool(flags & 1) and file_size > 0)
    if not executable_load:
        raise BundleError(f"runtime executable has no executable load segment: {name}")
    return machine


def _elf_machine(path: Path) -> int:
    return _elf_machine_bytes(path.read_bytes(), path.name)


def _oci_blob(root: Path, descriptor: dict[str, Any]) -> Path:
    digest = descriptor.get("digest")
    size = descriptor.get("size")
    if not isinstance(digest, str) or not digest.startswith("sha256:") or len(digest) != 71:
        raise BundleError("OCI descriptor digest is invalid")
    path = root / "blobs" / "sha256" / digest.removeprefix("sha256:")
    if not path.is_file() or path.is_symlink() or _sha(path) != digest.removeprefix("sha256:") or path.stat().st_size != size:
        raise BundleError("OCI descriptor blob digest or size mismatch")
    return path


def _validate_oci(root: Path) -> None:
    layout = json.loads((root / "oci-layout").read_text(encoding="utf-8"))
    index = json.loads((root / "index.json").read_text(encoding="utf-8"))
    if layout != {"imageLayoutVersion": "1.0.0"} or index.get("schemaVersion") != 2:
        raise BundleError("OCI layout or index is invalid")
    manifests = index.get("manifests")
    if not isinstance(manifests, list) or len(manifests) != 1:
        raise BundleError("OCI index must contain exactly one manifest")
    descriptor = manifests[0]
    if descriptor.get("mediaType") != "application/vnd.oci.image.manifest.v1+json" or descriptor.get("platform") != {"architecture": "arm64", "os": "linux"}:
        raise BundleError("OCI index descriptor is not the frozen linux/arm64 manifest")
    manifest = json.loads(_oci_blob(root, descriptor).read_text(encoding="utf-8"))
    if manifest.get("schemaVersion") != 2 or not isinstance(manifest.get("layers"), list) or not manifest["layers"]:
        raise BundleError("OCI manifest is invalid")
    config_descriptor = manifest.get("config", {})
    if config_descriptor.get("mediaType") != "application/vnd.oci.image.config.v1+json":
        raise BundleError("OCI config media type is invalid")
    config = json.loads(_oci_blob(root, config_descriptor).read_text(encoding="utf-8"))
    labels = config.get("config", {}).get("Labels", {})
    if config.get("architecture") != "arm64" or config.get("os") != "linux" or any(labels.get(name) != "true" for name in (
        "com.aif.android.framework", "com.aif.radio.standard_chain",
        "com.aif.keybox.instance_injection", "com.aif.startup.self_contained",
    )):
        raise BundleError("OCI config does not bind the required Android runtime capabilities")
    observed: dict[str, bytes] = {}
    for descriptor in manifest["layers"]:
        if descriptor.get("mediaType") not in {
            "application/vnd.oci.image.layer.v1.tar",
            "application/vnd.oci.image.layer.v1.tar+gzip",
        }:
            raise BundleError("OCI layer media type is invalid")
        layer = _oci_blob(root, descriptor)
        try:
            with tarfile.open(layer, "r:*") as archive:
                for member in archive.getmembers():
                    name = member.name.lstrip("./")
                    if member.issym() or member.islnk() or name.startswith("../") or "/../" in name:
                        raise BundleError("OCI layer contains an unsafe member")
                    if member.isfile() and name in REQUIRED_LAYER_PATHS:
                        handle = archive.extractfile(member)
                        if handle is None:
                            raise BundleError("OCI layer member cannot be read")
                        observed[name] = handle.read()
        except tarfile.TarError as exc:
            raise BundleError("OCI layer is not a readable tar archive") from exc
    if not REQUIRED_LAYER_PATHS <= set(observed):
        raise BundleError("OCI layers do not contain the required framework/radio/KeyMint/startup paths")
    try:
        with zipfile.ZipFile(io.BytesIO(observed["system/framework/framework.jar"])) as archive:
            if archive.testzip() is not None or not archive.namelist():
                raise BundleError("framework.jar is corrupt or empty")
    except zipfile.BadZipFile as exc:
        raise BundleError("framework.jar is not a readable JAR") from exc
    _elf_machine_bytes(observed["vendor/bin/hw/android.hardware.radio-service.aif"], "radio-service")
    _elf_machine_bytes(observed["vendor/bin/hw/android.hardware.security.keymint-service.aif"], "keymint-service")
    startup = observed["system/etc/init/aif-startup.rc"].decode("utf-8", errors="strict")
    if "service" not in startup or "aif" not in startup:
        raise BundleError("Android startup service contract is empty")


def build_bundle(*, runtime_root: Path, artifact_manifest_path: Path, output_tar: Path, output_manifest: Path) -> dict[str, Any]:
    root = runtime_root.resolve()
    if not root.is_dir() or root.is_symlink():
        raise BundleError("runtime root is missing or unsafe")
    artifact = json.loads(artifact_manifest_path.read_text(encoding="utf-8"))
    if (
        artifact.get("schema_version") != "aif.artifact-manifest/v1"
        or artifact.get("runtime_target") != "magiccloud_v3"
        or artifact.get("variant") != "formal"
        or artifact.get("formal_artifact_ready", {}).get("result") != "Passed"
    ):
        raise BundleError("MagicCloud bundle requires a passing formal artifact manifest")
    files: dict[str, dict[str, Any]] = {}
    for relative in REQUIRED_FILES:
        path = root / relative
        if not path.is_file() or path.is_symlink():
            raise BundleError(f"required self-contained runtime file is missing: {relative}")
    blob_root = root / "blobs" / "sha256"
    blobs = sorted(path for path in blob_root.glob("*") if path.is_file() and not path.is_symlink())
    if not blobs:
        raise BundleError("self-contained OCI blob set is empty")
    _validate_oci(root)
    for path in sorted(path for path in root.rglob("*") if path.is_file()):
        if path.is_symlink():
            raise BundleError("runtime bundle cannot contain symlinks")
        relative = path.relative_to(root).as_posix()
        if relative.startswith("dev/") or "/dev/" in relative:
            raise BundleError("runtime bundle cannot rely on staged /dev content")
        files[relative] = {"sha256": _sha(path), "size": path.stat().st_size}
    for relative in ("bin/adb", "bin/aif-control-api"):
        if not os.access(root / relative, os.X_OK):
            raise BundleError(f"runtime executable bit is missing: {relative}")
    machines = {_elf_machine(root / relative) for relative in ("bin/adb", "bin/aif-control-api")}
    if len(machines) != 1:
        raise BundleError("ADB and control API executable architectures differ")
    control_init = (root / "init/aif-control-api.rc").read_text(encoding="utf-8")
    identity_init = (root / "init/aif-identity.rc").read_text(encoding="utf-8")
    if "service aif-control-api /bin/aif-control-api" not in control_init or "service aif-identity" not in identity_init:
        raise BundleError("init service contracts are missing")
    contract = json.loads((root / "contract/runtime.json").read_text(encoding="utf-8"))
    if contract.get("schema_version") != "aif.magiccloud-runtime-contract/v1":
        raise BundleError("runtime contract is not the frozen MagicCloud V3 contract")
    if contract.get("forbidden_dependencies") != [
        "/dev_staged_runtime_script", "manual_adb_repair", "inherited_cuttlefish_avb_verdict"
    ]:
        raise BundleError("runtime contract safety boundary changed")
    output_tar.parent.mkdir(parents=True, exist_ok=True)
    if output_tar.exists() or output_manifest.exists():
        raise BundleError("refusing to overwrite MagicCloud adapter output")
    with tempfile.TemporaryDirectory(prefix="aif-magiccloud-bundle-") as temporary:
        raw_tar = Path(temporary) / "bundle.tar"
        with tarfile.open(raw_tar, "w", format=tarfile.PAX_FORMAT) as archive:
            for relative in sorted(files):
                path = root / relative
                info = archive.gettarinfo(str(path), arcname=relative)
                info.uid = info.gid = 0
                info.uname = info.gname = "root"
                info.mtime = 0
                with path.open("rb") as handle:
                    archive.addfile(info, handle)
        with raw_tar.open("rb") as source, output_tar.open("xb") as destination:
            with gzip.GzipFile(filename="", mode="wb", fileobj=destination, mtime=0) as compressed:
                shutil.copyfileobj(source, compressed)
    manifest = {
        "schema_version": "aif.magiccloud-adapter-candidate/v1",
        "source_artifact_manifest_sha256": _sha(artifact_manifest_path),
        "source_lineage_sha256": artifact.get("source_lineage_sha256"),
        "signed_partition_set_sha256": artifact.get("signed_partition_set_sha256"),
        "runtime_files": files,
        "host_executable_machine": next(iter(machines)),
        "bundle_sha256": _sha(output_tar),
        "self_contained": True,
        "manual_adb_repair_required": False,
        "cuttlefish_avb_verdict_inherited": False,
        "result": "Passed",
        "status": "Confirmed",
        "assertion_boundary": "Packaging passed; MagicCloud create, cold boot, and boot-chain evidence remain NotRun.",
    }
    descriptor = os.open(output_manifest, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", type=Path, required=True)
    parser.add_argument("--artifact-manifest", type=Path, required=True)
    parser.add_argument("--output-tar", type=Path, required=True)
    parser.add_argument("--output-manifest", type=Path, required=True)
    args = parser.parse_args()
    result = build_bundle(runtime_root=args.runtime_root, artifact_manifest_path=args.artifact_manifest, output_tar=args.output_tar, output_manifest=args.output_manifest)
    print(json.dumps({"result": result["result"], "bundle_sha256": result["bundle_sha256"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
