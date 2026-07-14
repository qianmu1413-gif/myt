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


def tar_add_bytes(archive: tarfile.TarFile, name: str, data: bytes, *, mode: int = 0o755) -> None:
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    info.mode = mode
    info.uid = 0
    info.gid = 0
    info.uname = "root"
    info.gname = "root"
    info.mtime = 0
    archive.addfile(info, io.BytesIO(data))


def build_layer(root: Path) -> bytes:
    files = [
        (
            root / "rootfs/usr/local/bin/myt-v3-entrypoint.sh",
            "usr/local/bin/myt-v3-entrypoint.sh",
            0o755,
        ),
        (
            root / "rootfs/usr/local/bin/myt-v3-runtime-fix.sh",
            "usr/local/bin/myt-v3-runtime-fix.sh",
            0o755,
        ),
        (
            root / "rootfs/system/bin/myt-v3-health-fix.sh",
            "system/bin/myt-v3-health-fix.sh",
            0o755,
        ),
        (
            root / "rootfs/system/bin/myt-phone-baseline.sh",
            "system/bin/myt-phone-baseline.sh",
            0o755,
        ),
        (
            root / "rootfs/system/etc/init/myt-v3-health-fix.rc",
            "system/etc/init/myt-v3-health-fix.rc",
            0o644,
        ),
        (
            root / "rootfs/usr/local/share/myt-preload/Xiaohongshu.apk",
            "usr/local/share/myt-preload/Xiaohongshu.apk",
            0o644,
        ),
    ]

    layer = io.BytesIO()
    with tarfile.open(fileobj=layer, mode="w") as archive:
        for source, target, mode in files:
            data = source.read_bytes()
            tar_add_bytes(archive, target, data, mode=mode)
    return layer.getvalue()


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


def copy_archive_members(src: tarfile.TarFile, dst: tarfile.TarFile, skip: set[str]) -> None:
    for member in src.getmembers():
        if member.name in skip:
            continue
        handle = src.extractfile(member) if member.isfile() else None
        dst.addfile(member, handle)
        if handle is not None:
            handle.close()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Append rootfs helper files to an OCI/Docker archive without Docker. "
            "This does not patch Android dynamic partitions inside super.img; "
            "system/vendor paths appended here may be hidden after Android mounts super.img."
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
        "--project-root",
        default=str(Path(__file__).resolve().parents[1]),
        help="selfbuilt-myt-image project root",
    )
    return parser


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


def main() -> int:
    args = build_parser().parse_args()
    project_root = Path(args.project_root).resolve()
    input_path = Path(args.input).expanduser().resolve()
    output_path = Path(args.output).expanduser().resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)

    layer_bytes = build_layer(project_root)
    layer_digest = sha256_bytes(layer_bytes)
    layer_desc = {
        "mediaType": OCI_LAYER,
        "digest": f"sha256:{layer_digest}",
        "size": len(layer_bytes),
    }

    with tarfile.open(input_path) as src:
        index = read_json(src, "index.json")
        manifest_desc = index["manifests"][0]
        old_manifest_digest = str(manifest_desc["digest"]).split(":", 1)[1]
        old_manifest_name = f"blobs/sha256/{old_manifest_digest}"
        manifest = read_json(src, old_manifest_name)
        old_config_digest = str(manifest["config"]["digest"]).split(":", 1)[1]
        old_config_name = f"blobs/sha256/{old_config_digest}"
        config = read_json(src, old_config_name)

        new_config = copy.deepcopy(config)
        new_config.setdefault("config", {})
        new_config["config"]["Entrypoint"] = [
            "/system/bin/sh",
            "/usr/local/bin/myt-v3-entrypoint.sh",
            "ro.setupwizard.mode=DISABLED",
        ]
        labels = new_config["config"].setdefault("Labels", {})
        labels["org.opencontainers.image.description"] = (
            str(labels.get("org.opencontainers.image.description") or "")
            + " V3 helper overlay included; Android dynamic partitions are not patched."
        ).strip()
        labels["myt.v3.overlay_only"] = "true"
        labels["myt.v3.dynamic_partitions_patched"] = "false"
        labels["myt.v3.runtime_fix"] = "overlay-helper-included"
        labels["myt.v3.phone_local_surface_baseline"] = "overlay-helper-included"
        labels["myt.v3.cpufreq_whole_tree_default"] = "disabled"
        labels["myt.v3.xhs_preload"] = "apk-file-only-not-package-installed"
        labels["myt.v3.ntp_direct_route"] = "included"
        labels["myt.v3.new_device_self_heal"] = "not-proven-overlay-only"
        labels["com.xingin.xhs.version"] = "9.33.4"
        labels["com.xingin.xhs.version_code"] = "9334801"
        env = list(new_config["config"].get("Env") or [])
        env_updates = {
            "MYT_DISABLE_CPUFREQ_WHOLE_TREE": "1",
            "MYT_NTP_DIRECT_SERVERS": "203.107.6.88 120.25.115.20",
            "MYT_RUNTIME_FIX_SUPERVISE_PASSES": "21600",
            "MYT_RUNTIME_FIX_SUPERVISE_INTERVAL_SECONDS": "4",
        }
        env = [item for item in env if item.split("=", 1)[0] not in env_updates]
        env.extend(f"{key}={value}" for key, value in env_updates.items())
        new_config["config"]["Env"] = env
        now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        new_config["created"] = now
        new_config.setdefault("rootfs", {}).setdefault("diff_ids", []).append(f"sha256:{layer_digest}")
        new_config.setdefault("history", []).append(
            {
                "created": now,
                "created_by": "append_v3_runtime_fix_layer.py",
                "comment": "Append V3 helper overlay files. This does not patch Android dynamic partitions inside super.img.",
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
        new_index["manifests"][0].setdefault("annotations", {})["org.opencontainers.image.ref.name"] = args.tag.rsplit(":", 1)[-1]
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

    print(json.dumps({
        "status": "success",
        "output": str(output_path),
        "tag": args.tag,
        "manifest_digest": f"sha256:{manifest_digest}",
        "layer_digest": f"sha256:{layer_digest}",
        "dynamic_partitions_patched": False,
        "warning": "system/vendor overlay files may be hidden by Android dynamic partitions mounted from super.img",
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
