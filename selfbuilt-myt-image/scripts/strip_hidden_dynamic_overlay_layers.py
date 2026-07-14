#!/usr/bin/env python3
from __future__ import annotations

import argparse
import copy
import hashlib
import io
import json
import shutil
import subprocess
import tarfile
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


DYNAMIC_PARTITION_PREFIXES = (
    "system/",
    "system_ext/",
    "vendor/",
    "product/",
    "odm/",
    "vendor_dlkm/",
    "system_dlkm/",
    "odm_dlkm/",
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def read_json(archive: tarfile.TarFile, name: str) -> Any:
    handle = archive.extractfile(name)
    if handle is None:
        raise RuntimeError(f"missing archive member: {name}")
    return json.load(handle)


def add_bytes(archive: tarfile.TarFile, name: str, data: bytes) -> None:
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    info.mode = 0o644
    info.uid = 0
    info.gid = 0
    info.mtime = 0
    archive.addfile(info, io.BytesIO(data))


def normalized(name: str) -> str:
    return name.lstrip("./")


def layer_members(image_path: Path, layer_name: str) -> list[str]:
    members: list[str] = []
    with tarfile.open(image_path) as image:
        handle = image.extractfile(layer_name)
        if handle is None:
            return []
        with tarfile.open(fileobj=handle, mode="r|") as layer:
            for member in layer:
                if member.isfile() or member.isdir() or member.issym() or member.islnk():
                    members.append(normalized(member.name))
    return members


def is_dynamic_path(path: str) -> bool:
    clean = path.rstrip("/")
    return any(clean == prefix.rstrip("/") or clean.startswith(prefix) for prefix in DYNAMIC_PARTITION_PREFIXES)


def removable_hidden_layer(members: list[str]) -> bool:
    if not members:
        return False
    return all(is_dynamic_path(item) for item in members)


def clone_without_members(input_path: Path, output_path: Path, skip_names: set[str]) -> None:
    if output_path.exists():
        raise RuntimeError(f"output already exists: {output_path}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(input_path) as src, tarfile.open(output_path, "w", format=tarfile.PAX_FORMAT) as dst:
        for member in src:
            if member.name in skip_names:
                continue
            source = src.extractfile(member) if member.isfile() else None
            dst.addfile(member, source)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Remove Docker overlay layers under system/vendor/product/etc that appear after super.img "
            "and are hidden by Android dynamic partitions."
        )
    )
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--summary")
    parser.add_argument("--keep-unused-blobs", action="store_true")
    args = parser.parse_args()

    input_path = Path(args.input).expanduser().resolve()
    output_path = Path(args.output).expanduser().resolve()

    with tarfile.open(input_path) as image:
        index = read_json(image, "index.json")
        manifest_digest = str(index["manifests"][0]["digest"]).split(":", 1)[1]
        manifest_name = f"blobs/sha256/{manifest_digest}"
        manifest = read_json(image, manifest_name)
        config_digest = str(manifest["config"]["digest"]).split(":", 1)[1]
        config_name = f"blobs/sha256/{config_digest}"
        config = read_json(image, config_name)
        manifest_json = read_json(image, "manifest.json")
        original_layers = list(manifest.get("layers") or [])

    super_index: int | None = None
    layer_reports: list[dict[str, Any]] = []
    for index_i, layer in enumerate(original_layers):
        layer_name = f"blobs/sha256/{str(layer['digest']).split(':', 1)[1]}"
        members = layer_members(input_path, layer_name)
        has_super = "super.img" in members
        if has_super and super_index is None:
            super_index = index_i
        dynamic_members = [item for item in members if is_dynamic_path(item)]
        removable = (
            super_index is not None
            and index_i > super_index
            and bool(dynamic_members)
            and removable_hidden_layer(members)
        )
        layer_reports.append(
            {
                "index": index_i,
                "digest": layer["digest"],
                "member_count": len(members),
                "dynamic_member_count": len(dynamic_members),
                "dynamic_members": dynamic_members,
                "has_super_img": has_super,
                "removed": removable,
            }
        )

    remove_indexes = {item["index"] for item in layer_reports if item["removed"]}
    if not remove_indexes:
        raise RuntimeError("no removable hidden dynamic overlay layers found")

    new_manifest = copy.deepcopy(manifest)
    new_manifest["layers"] = [
        layer for index_i, layer in enumerate(original_layers) if index_i not in remove_indexes
    ]

    old_diff_ids = list(config.get("rootfs", {}).get("diff_ids") or [])
    new_config = copy.deepcopy(config)
    new_config.setdefault("rootfs", {})["diff_ids"] = [
        diff_id for index_i, diff_id in enumerate(old_diff_ids) if index_i not in remove_indexes
    ]

    new_history = []
    non_empty_layer_index = 0
    removed_history: list[dict[str, Any]] = []
    for history in new_config.get("history") or []:
        if history.get("empty_layer"):
            new_history.append(history)
            continue
        if non_empty_layer_index in remove_indexes:
            removed_history.append(history)
        else:
            new_history.append(history)
        non_empty_layer_index += 1

    now = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    labels = new_config.setdefault("config", {}).setdefault("Labels", {})
    labels["myt.v3.hidden_dynamic_overlays_stripped"] = "true"
    labels["myt.v3.hidden_dynamic_overlays_removed"] = ",".join(str(item) for item in sorted(remove_indexes))
    new_history.append(
        {
            "created": now,
            "created_by": "strip_hidden_dynamic_overlay_layers.py",
            "empty_layer": True,
            "comment": "Removed Docker overlay layers hidden by super.img dynamic partition mounts.",
        }
    )
    new_config["history"] = new_history
    new_config["created"] = now

    config_bytes = json.dumps(new_config, ensure_ascii=False, separators=(",", ":")).encode()
    new_config_digest = sha256_bytes(config_bytes)
    new_manifest["config"] = {
        "mediaType": "application/vnd.oci.image.config.v1+json",
        "digest": f"sha256:{new_config_digest}",
        "size": len(config_bytes),
    }

    manifest_bytes = json.dumps(new_manifest, ensure_ascii=False, separators=(",", ":")).encode()
    new_manifest_digest = sha256_bytes(manifest_bytes)

    new_index = copy.deepcopy(index)
    new_index["manifests"][0]["digest"] = f"sha256:{new_manifest_digest}"
    new_index["manifests"][0]["size"] = len(manifest_bytes)
    new_index["manifests"][0]["mediaType"] = "application/vnd.oci.image.manifest.v1+json"
    new_index["manifests"][0].setdefault("annotations", {})[
        "org.opencontainers.image.ref.name"
    ] = args.tag.rsplit(":", 1)[-1]
    index_bytes = json.dumps(new_index, ensure_ascii=False, separators=(",", ":")).encode()

    if manifest_json:
        manifest_json[0]["Config"] = f"blobs/sha256/{new_config_digest}"
        manifest_json[0]["RepoTags"] = [args.tag]
        manifest_json[0]["Layers"] = [
            f"blobs/sha256/{str(layer['digest']).split(':', 1)[1]}"
            for layer in new_manifest["layers"]
        ]
        if "LayerSources" in manifest_json[0]:
            keep = set(manifest_json[0]["Layers"])
            manifest_json[0]["LayerSources"] = {
                key: value for key, value in manifest_json[0]["LayerSources"].items() if key in keep
            }
    manifest_json_bytes = json.dumps(manifest_json, ensure_ascii=False, separators=(",", ":")).encode()

    repo, tag_name = args.tag.rsplit(":", 1)
    repositories_bytes = json.dumps(
        {repo: {tag_name: new_manifest_digest}},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode()

    removed_blob_names = {
        f"blobs/sha256/{str(original_layers[index_i]['digest']).split(':', 1)[1]}"
        for index_i in remove_indexes
    }
    skip_names = {manifest_name, config_name, "index.json", "manifest.json", "repositories"}
    if not args.keep_unused_blobs:
        skip_names.update(removed_blob_names)

    with tempfile.NamedTemporaryFile(prefix="strip-hidden-overlays-", suffix=".tar", delete=False) as tmp:
        temp_output = Path(tmp.name)
    temp_output.unlink(missing_ok=True)
    try:
        clone_without_members(input_path, temp_output, skip_names)
        with tarfile.open(temp_output, "a") as output:
            add_bytes(output, f"blobs/sha256/{new_config_digest}", config_bytes)
            add_bytes(output, f"blobs/sha256/{new_manifest_digest}", manifest_bytes)
            add_bytes(output, "index.json", index_bytes)
            add_bytes(output, "manifest.json", manifest_json_bytes)
            add_bytes(output, "repositories", repositories_bytes)
        shutil.move(str(temp_output), str(output_path))
    finally:
        temp_output.unlink(missing_ok=True)

    result = {
        "status": "success",
        "input": str(input_path),
        "output": str(output_path),
        "tag": args.tag,
        "super_layer_index": super_index,
        "removed_layer_indexes": sorted(remove_indexes),
        "removed_layer_digests": [original_layers[index_i]["digest"] for index_i in sorted(remove_indexes)],
        "removed_history": removed_history,
        "new_manifest_digest": f"sha256:{new_manifest_digest}",
        "new_config_digest": f"sha256:{new_config_digest}",
        "layer_reports": layer_reports,
    }
    text = json.dumps(result, ensure_ascii=False, indent=2)
    print(text)
    if args.summary:
        summary_path = Path(args.summary).expanduser().resolve()
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(text + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
