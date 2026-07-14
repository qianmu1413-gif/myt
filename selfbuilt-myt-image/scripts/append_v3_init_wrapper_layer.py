#!/usr/bin/env python3
from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import subprocess
import tarfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
OCI_CONFIG = "application/vnd.oci.image.config.v1+json"
OCI_LAYER = "application/vnd.oci.image.layer.v1.tar"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(archive: tarfile.TarFile, name: str) -> Any:
    handle = archive.extractfile(name)
    if handle is None:
        raise RuntimeError(f"missing archive member {name}")
    return json.load(handle)


def read_bytes(archive: tarfile.TarFile, name: str) -> bytes:
    handle = archive.extractfile(name)
    if handle is None:
        raise RuntimeError(f"missing archive member {name}")
    return handle.read()


def add_bytes(archive: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    info.mode = 0o644
    info.uid = 0
    info.gid = 0
    info.mtime = 0
    archive.addfile(info, io.BytesIO(data))


def tar_add_bytes(archive: tarfile.TarFile, name: str, data: bytes, *, mode: int) -> None:
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    info.mode = mode
    info.uid = 0
    info.gid = 0
    info.uname = "root"
    info.gname = "root"
    info.mtime = 0
    archive.addfile(info, io.BytesIO(data))


def normalized_member_name(name: str) -> str:
    return name.lstrip("./")


def find_member_bytes_in_layers(
    archive: tarfile.TarFile,
    layers: list[dict[str, Any]],
    names: set[str],
) -> bytes | None:
    for layer in layers:
        digest = str(layer["digest"]).split(":", 1)[1]
        layer_bytes = read_bytes(archive, f"blobs/sha256/{digest}")
        with tarfile.open(fileobj=io.BytesIO(layer_bytes)) as layer_tar:
            for member in layer_tar.getmembers():
                if not member.isfile():
                    continue
                if normalized_member_name(member.name) not in names:
                    continue
                handle = layer_tar.extractfile(member)
                if handle is None:
                    continue
                return handle.read()
    return None


def find_android_init(archive: tarfile.TarFile, layers: list[dict[str, Any]]) -> bytes:
    existing_saved_init = find_member_bytes_in_layers(archive, layers, {"init.redroid"})
    if existing_saved_init:
        return existing_saved_init

    original_init = find_member_bytes_in_layers(archive, layers, {"init"})
    if original_init:
        return original_init

    raise RuntimeError("could not find original /init in image layers")


def merge_env(existing: list[str] | None, updates: dict[str, str]) -> list[str]:
    env = list(existing or [])
    positions: dict[str, int] = {}
    for index, item in enumerate(env):
        key = item.split("=", 1)[0]
        positions[key] = index

    for key, value in updates.items():
        item = f"{key}={value}"
        if key in positions:
            env[positions[key]] = item
        else:
            env.append(item)
    return env


def label_truthy(value: Any) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "included"}


def build_layer(project_root: Path, android_init: bytes, *, include_xhs_preload: bool) -> bytes:
    wrapper = project_root / "build/init-wrapper"
    runtime_fix = project_root / "rootfs/usr/local/bin/myt-v3-runtime-fix.sh"
    phone_baseline = project_root / "rootfs/system/bin/myt-phone-baseline.sh"
    android_init_rc = project_root / "rootfs/myt-v3-runtime.rc"
    data_local_boot = project_root / "rootfs/data-local/boot.sh"
    data_local_runner = project_root / "rootfs/data-local/myt-v3-runtime-runner.sh"
    if not wrapper.is_file():
        raise RuntimeError(f"missing init wrapper binary: {wrapper}")
    if not runtime_fix.is_file():
        raise RuntimeError(f"missing runtime fix script: {runtime_fix}")
    if not phone_baseline.is_file():
        raise RuntimeError(f"missing phone baseline script: {phone_baseline}")
    if not android_init_rc.is_file():
        raise RuntimeError(f"missing Android init rc: {android_init_rc}")
    if not data_local_boot.is_file():
        raise RuntimeError(f"missing data-local boot hook: {data_local_boot}")
    if not data_local_runner.is_file():
        raise RuntimeError(f"missing data-local runtime runner: {data_local_runner}")
    xhs_apk = project_root / "rootfs/usr/local/share/myt-preload/Xiaohongshu.apk"
    if include_xhs_preload and not xhs_apk.is_file():
        raise RuntimeError(f"missing Xiaohongshu preload APK: {xhs_apk}")

    layer = io.BytesIO()
    with tarfile.open(fileobj=layer, mode="w") as archive:
        tar_add_bytes(archive, "init.redroid", android_init, mode=0o755)
        tar_add_bytes(archive, "init", wrapper.read_bytes(), mode=0o755)
        tar_add_bytes(
            archive,
            "myt-v3-runtime.rc",
            android_init_rc.read_bytes(),
            mode=0o644,
        )
        tar_add_bytes(
            archive,
            "usr/local/bin/myt-v3-runtime-fix.sh",
            runtime_fix.read_bytes(),
            mode=0o755,
        )
        tar_add_bytes(
            archive,
            "usr/local/bin/myt-phone-baseline.sh",
            phone_baseline.read_bytes(),
            mode=0o755,
        )
        tar_add_bytes(
            archive,
            "usr/local/bin/myt-v3-runtime-boot.sh",
            data_local_boot.read_bytes(),
            mode=0o755,
        )
        tar_add_bytes(
            archive,
            "usr/local/bin/myt-v3-runtime-runner.sh",
            data_local_runner.read_bytes(),
            mode=0o755,
        )
        if include_xhs_preload:
            tar_add_bytes(
                archive,
                "usr/local/share/myt-preload/Xiaohongshu.apk",
                xhs_apk.read_bytes(),
                mode=0o644,
            )
    return layer.getvalue()


def copy_archive_members(src: tarfile.TarFile, dst: tarfile.TarFile, skip: set[str]) -> None:
    for member in src.getmembers():
        if member.name in skip:
            continue
        handle = src.extractfile(member) if member.isfile() else None
        dst.addfile(member, handle)
        if handle is not None:
            handle.close()


def clone_archive(input_path: Path, output_path: Path) -> None:
    if output_path.exists():
        raise RuntimeError(f"output already exists: {output_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["/bin/cp", "-c", str(input_path), str(output_path)], check=True)


def append_overlay_members(
    output_path: Path,
    *,
    config_digest: str,
    config_bytes: bytes,
    manifest_digest: str,
    manifest_bytes: bytes,
    layer_digest: str,
    layer_bytes: bytes,
    index_bytes: bytes,
    manifest_json_bytes: bytes,
    repositories_bytes: bytes,
) -> None:
    with tarfile.open(output_path, "a") as dst:
        add_bytes(dst, f"blobs/sha256/{config_digest}", config_bytes)
        add_bytes(dst, f"blobs/sha256/{manifest_digest}", manifest_bytes)
        add_bytes(dst, f"blobs/sha256/{layer_digest}", layer_bytes)
        add_bytes(dst, "index.json", index_bytes)
        add_bytes(dst, "manifest.json", manifest_json_bytes)
        add_bytes(dst, "repositories", repositories_bytes)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Append a Linux-layer /init wrapper to a Moyunteng V3 OCI/Docker archive. "
            "This can change the root /init entrypoint, but it does not patch Android "
            "dynamic partitions inside super.img; system/vendor files appended here may "
            "be hidden after Android mounts super.img."
        )
    )
    parser.add_argument("--input", required=True, help="Source OCI/Docker archive tar")
    parser.add_argument("--output", required=True, help="Output OCI/Docker archive tar")
    parser.add_argument("--tag", required=True, help="Repo tag to write into manifest.json/repositories")
    parser.add_argument(
        "--apfs-clone-append",
        action="store_true",
        help="Create output with macOS APFS clone copy and append updated OCI members in place.",
    )
    parser.add_argument(
        "--no-xhs-preload",
        action="store_true",
        help="Do not include or auto-install the Xiaohongshu preload APK in the appended layer.",
    )
    parser.add_argument(
        "--project-root",
        default=str(Path(__file__).resolve().parents[1]),
        help="selfbuilt-myt-image project root",
    )
    return parser


def main() -> int:
    args = build_parser().parse_args()
    project_root = Path(args.project_root).resolve()
    input_path = Path(args.input).expanduser().resolve()
    output_path = Path(args.output).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with tarfile.open(input_path) as src:
        index = read_json(src, "index.json")
        manifest_desc = index["manifests"][0]
        old_manifest_digest = str(manifest_desc["digest"]).split(":", 1)[1]
        old_manifest_name = f"blobs/sha256/{old_manifest_digest}"
        manifest = read_json(src, old_manifest_name)
        old_config_digest = str(manifest["config"]["digest"]).split(":", 1)[1]
        old_config_name = f"blobs/sha256/{old_config_digest}"
        config = read_json(src, old_config_name)

        android_init = find_android_init(src, list(manifest.get("layers") or []))
        include_xhs_preload = not args.no_xhs_preload
        layer_bytes = build_layer(project_root, android_init, include_xhs_preload=include_xhs_preload)
        layer_digest = sha256_bytes(layer_bytes)
        layer_desc = {
            "mediaType": OCI_LAYER,
            "digest": f"sha256:{layer_digest}",
            "size": len(layer_bytes),
        }

        new_config = copy.deepcopy(config)
        image_config = new_config.setdefault("config", {})
        image_config["Entrypoint"] = ["/init"]
        image_config.pop("Cmd", None)
        image_config["Env"] = merge_env(
            image_config.get("Env"),
            {
                "MYT_ANDROID_INIT": "/init.redroid",
                "MYT_ANDROID_ARGV0": "/init",
                "MYT_PREINIT_RUNTIME_FIX": "1",
                "MYT_RUNTIME_FIX_SRC": "/usr/local/bin/myt-v3-runtime-fix.sh",
                "MYT_PHONE_BASELINE_SRC": "/usr/local/bin/myt-phone-baseline.sh",
                "MYT_DISABLE_DEFAULT_INIT_ARGS": "1",
                "MYT_DISABLE_CPUFREQ_WHOLE_TREE": "1",
                "MYT_NTP_DIRECT_SERVERS": "203.107.6.88 120.25.115.20",
                "MYT_RUNTIME_FIX_SUPERVISE_PASSES": "21600",
                "MYT_RUNTIME_FIX_SUPERVISE_INTERVAL_SECONDS": "4",
                "MYT_PREINIT_MODEL_DATA_FIX": "1",
                "MYT_PREINIT_XHS_PRELOAD": "1" if include_xhs_preload else "0",
                "MYT_XHS_PRELOAD_APK": "/usr/local/share/myt-preload/Xiaohongshu.apk",
            },
        )

        labels = image_config.setdefault("Labels", {})
        had_dynamic_partition_patch = label_truthy(labels.get("myt.v3.dynamic_partitions_patched")) or (
            str(labels.get("myt.v3.normal_base_vendor_patch") or "") == "included"
        )
        labels["myt.v3.init_wrapper"] = "included"
        labels["myt.v3.overlay_only"] = "false" if had_dynamic_partition_patch else "true"
        labels["myt.v3.dynamic_partitions_patched"] = "true" if had_dynamic_partition_patch else "false"
        labels["myt.v3.runtime_fix"] = "preinit-staged-overlay"
        labels["myt.v3.runtime_fix_media"] = "included"
        labels["myt.v3.phone_local_surface_baseline"] = "preinit-staged-overlay"
        labels["myt.v3.android_init_runtime_fix"] = "included"
        labels["myt.v3.data_local_runtime_fix"] = "included"
        labels["myt.v3.cpufreq_whole_tree_default"] = "disabled"
        labels["myt.v3.modeldata_preinit_fix"] = "included"
        labels["myt.v3.xhs_preload"] = (
            "apk-file-only-not-package-installed" if include_xhs_preload else "disabled"
        )
        labels["myt.v3.ntp_direct_route"] = "included"
        labels["myt.v3.new_device_self_heal"] = (
            "vendor-super-plus-init-wrapper" if had_dynamic_partition_patch else "not-proven-overlay-only"
        )
        labels["com.xingin.xhs.version"] = "9.33.4"
        labels["com.xingin.xhs.version_code"] = "9334801"
        labels["org.opencontainers.image.description"] = (
            str(labels.get("org.opencontainers.image.description") or "")
            + (
                " V3 root init wrapper, data-local runtime hook, and helper overlay included."
                if had_dynamic_partition_patch
                else " V3 root init wrapper and helper overlay included; Android dynamic partitions are not patched."
            )
        ).strip()

        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        new_config["created"] = now
        new_config.setdefault("rootfs", {}).setdefault("diff_ids", []).append(f"sha256:{layer_digest}")
        new_config.setdefault("history", []).append(
            {
                "created": now,
                "created_by": "append_v3_init_wrapper_layer.py",
                "comment": "Save original /init as /init.redroid and install helper overlay files. This does not patch Android dynamic partitions inside super.img.",
            }
        )
        config_bytes = json.dumps(new_config, ensure_ascii=False, separators=(",", ":")).encode()
        config_digest = sha256_bytes(config_bytes)

        new_manifest = copy.deepcopy(manifest)
        new_manifest["config"] = {
            "mediaType": OCI_CONFIG,
            "digest": f"sha256:{config_digest}",
            "size": len(config_bytes),
        }
        new_manifest.setdefault("layers", []).append(layer_desc)
        manifest_bytes = json.dumps(new_manifest, ensure_ascii=False, separators=(",", ":")).encode()
        manifest_digest = sha256_bytes(manifest_bytes)

        new_index = copy.deepcopy(index)
        new_index["manifests"][0]["digest"] = f"sha256:{manifest_digest}"
        new_index["manifests"][0]["size"] = len(manifest_bytes)
        new_index["manifests"][0]["mediaType"] = OCI_MANIFEST
        new_index["manifests"][0].setdefault("annotations", {})[
            "org.opencontainers.image.ref.name"
        ] = args.tag.rsplit(":", 1)[-1]
        index_bytes = json.dumps(new_index, ensure_ascii=False, separators=(",", ":")).encode()

        manifest_json = read_json(src, "manifest.json")
        if manifest_json:
            manifest_json[0]["Config"] = f"blobs/sha256/{config_digest}"
            manifest_json[0]["RepoTags"] = [args.tag]
            manifest_json[0].setdefault("Layers", []).append(f"blobs/sha256/{layer_digest}")
            manifest_json[0].setdefault("LayerSources", {})[f"sha256:{layer_digest}"] = layer_desc
        manifest_json_bytes = json.dumps(manifest_json, ensure_ascii=False, separators=(",", ":")).encode()

        repo, tag = args.tag.rsplit(":", 1)
        repositories = {repo: {tag: manifest_digest}}
        repositories_bytes = json.dumps(repositories, ensure_ascii=False, separators=(",", ":")).encode()

        if args.apfs_clone_append:
            clone_archive(input_path, output_path)
            append_overlay_members(
                output_path,
                config_digest=config_digest,
                config_bytes=config_bytes,
                manifest_digest=manifest_digest,
                manifest_bytes=manifest_bytes,
                layer_digest=layer_digest,
                layer_bytes=layer_bytes,
                index_bytes=index_bytes,
                manifest_json_bytes=manifest_json_bytes,
                repositories_bytes=repositories_bytes,
            )
        else:
            skip = {
                "index.json",
                "manifest.json",
                "repositories",
                old_manifest_name,
                old_config_name,
            }
            with tarfile.open(output_path, "w") as dst:
                copy_archive_members(src, dst, skip)
                add_bytes(dst, f"blobs/sha256/{config_digest}", config_bytes)
                add_bytes(dst, f"blobs/sha256/{manifest_digest}", manifest_bytes)
                add_bytes(dst, f"blobs/sha256/{layer_digest}", layer_bytes)
                add_bytes(dst, "index.json", index_bytes)
                add_bytes(dst, "manifest.json", manifest_json_bytes)
                add_bytes(dst, "repositories", repositories_bytes)

    print(
        json.dumps(
            {
                "status": "success",
                "output": str(output_path),
                "tag": args.tag,
                "manifest_digest": f"sha256:{manifest_digest}",
                "layer_digest": f"sha256:{layer_digest}",
                "android_init_sha256": sha256_bytes(android_init),
                "modeldata_preinit_fix": True,
                "xhs_preload": include_xhs_preload,
                "dynamic_partitions_patched": had_dynamic_partition_patch,
                "data_local_runtime_fix": True,
                "warning": (
                    "input already had a patched dynamic partition layer; appended init wrapper preserves that label"
                    if had_dynamic_partition_patch
                    else "system/vendor overlay files may be hidden by Android dynamic partitions mounted from super.img"
                ),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
