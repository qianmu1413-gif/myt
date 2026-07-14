#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import tarfile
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


def normalized(name: str) -> str:
    return name.lstrip("./")


def read_json(archive: tarfile.TarFile, name: str) -> Any:
    handle = archive.extractfile(name)
    if handle is None:
        raise RuntimeError(f"missing archive member: {name}")
    return json.load(handle)


def iter_layer_members(image: tarfile.TarFile, layer_name: str) -> list[str]:
    handle = image.extractfile(layer_name)
    if handle is None:
        return []
    members: list[str] = []
    with tarfile.open(fileobj=handle, mode="r|") as layer:
        for member in layer:
            if member.isfile() or member.isdir() or member.issym() or member.islnk():
                members.append(normalized(member.name))
    return members


def is_dynamic_partition_path(path: str) -> bool:
    return path.startswith(DYNAMIC_PARTITION_PREFIXES)


def audit_image(path: Path, *, sample_limit: int) -> dict[str, Any]:
    with tarfile.open(path) as image:
        manifest_json = read_json(image, "manifest.json")
        if not manifest_json:
            raise RuntimeError("manifest.json is empty")
        manifest_entry = manifest_json[0]
        layers = list(manifest_entry.get("Layers") or [])
        if not layers:
            # OCI layout fallback.
            index = read_json(image, "index.json")
            manifest_digest = str(index["manifests"][0]["digest"]).split(":", 1)[1]
            manifest = read_json(image, f"blobs/sha256/{manifest_digest}")
            layers = [
                f"blobs/sha256/{str(item['digest']).split(':', 1)[1]}"
                for item in manifest.get("layers") or []
            ]

        layer_reports: list[dict[str, Any]] = []
        super_layer_indexes: list[int] = []
        for index, layer_name in enumerate(layers):
            members = iter_layer_members(image, layer_name)
            has_super = "super.img" in members
            if has_super:
                super_layer_indexes.append(index)
            dynamic_members = [item for item in members if is_dynamic_partition_path(item)]
            layer_reports.append(
                {
                    "index": index,
                    "layer": layer_name,
                    "has_super_img": has_super,
                    "dynamic_partition_members_count": len(dynamic_members),
                    "dynamic_partition_members_sample": dynamic_members[:sample_limit],
                }
            )

    effective_super_layer_index = max(super_layer_indexes) if super_layer_indexes else None
    hidden_after_super: list[dict[str, Any]] = []
    if effective_super_layer_index is not None:
        for report in layer_reports[effective_super_layer_index + 1 :]:
            if report["dynamic_partition_members_count"]:
                hidden_after_super.append(report)

    conclusions: list[str] = []
    if effective_super_layer_index is None:
        conclusions.append("未发现 super.img；无法判断 Android 动态分区覆盖关系。")
    elif hidden_after_super:
        conclusions.append(
            "发现最后生效的 super.img 之后仍有 system/vendor/product 等路径的 Docker overlay 文件；"
            "这些路径在 Android 启动后会被动态分区挂载覆盖，不能当作镜像本体已修改。"
        )
    else:
        conclusions.append("未发现最后生效的 super.img 之后追加 system/vendor/product 等动态分区路径。")

    return {
        "image": str(path),
        "repo_tags": manifest_entry.get("RepoTags") or [],
        "super_layer_index": effective_super_layer_index,
        "effective_super_layer_index": effective_super_layer_index,
        "all_super_layer_indexes": super_layer_indexes,
        "dynamic_partition_prefixes": list(DYNAMIC_PARTITION_PREFIXES),
        "hidden_dynamic_overlay_after_super": hidden_after_super,
        "layer_reports": layer_reports,
        "conclusions": conclusions,
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Audit a Moyunteng Android image tar for Docker overlay files that are "
            "hidden by Android dynamic partitions mounted from super.img."
        )
    )
    parser.add_argument("--image", required=True, help="OCI/Docker archive tar")
    parser.add_argument("--sample-limit", type=int, default=40)
    args = parser.parse_args()

    result = audit_image(Path(args.image).expanduser().resolve(), sample_limit=max(args.sample_limit, 1))
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
