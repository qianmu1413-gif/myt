#!/usr/bin/env python3
from __future__ import annotations

import argparse
import json
import os
import sys
import tarfile
from pathlib import Path
from typing import Any

import requests
from requests.auth import HTTPBasicAuth


OCI_INDEX = "application/vnd.oci.image.index.v1+json"
OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
OCI_CONFIG = "application/vnd.oci.image.config.v1+json"
OCI_LAYER = "application/vnd.oci.image.layer.v1.tar"
DOCKER_MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"


class RegistryPusher:
    def __init__(self, *, registry: str, repo: str, username: str, token: str, insecure: bool = False) -> None:
        self.registry = registry.rstrip("/")
        self.repo = repo.strip("/")
        self.username = username
        self.token = token
        self.scheme = "http" if insecure else "https"
        self.base = f"{self.scheme}://{self.registry}/v2/{self.repo}"
        self.session = requests.Session()
        self.session.trust_env = False
        self.bearer = self._get_bearer("pull,push")

    def _get_bearer(self, actions: str) -> str:
        url = f"{self.scheme}://{self.registry}/service/token"
        response = self.session.get(
            url,
            params={"service": "cnb-registry", "scope": f"repository:{self.repo}:{actions}"},
            auth=HTTPBasicAuth(self.username, self.token),
            timeout=30,
        )
        response.raise_for_status()
        payload = response.json()
        bearer = payload.get("token") or payload.get("access_token")
        if not bearer:
            raise RuntimeError("registry token response did not include token")
        return str(bearer)

    @property
    def auth_headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.bearer}"}

    def blob_exists(self, digest: str) -> bool:
        response = self.session.head(f"{self.base}/blobs/{digest}", headers=self.auth_headers, timeout=30)
        if response.status_code == 200:
            return True
        if response.status_code == 404:
            return False
        response.raise_for_status()
        return False

    def upload_blob(self, digest: str, handle: Any, size: int) -> None:
        if self.blob_exists(digest):
            print(f"blob exists {digest} size={size}", flush=True)
            return

        start = self.session.post(f"{self.base}/blobs/uploads/", headers=self.auth_headers, timeout=30)
        start.raise_for_status()
        location = start.headers.get("Location")
        if not location:
            raise RuntimeError(f"upload start missing Location for {digest}")
        if location.startswith("/"):
            location = f"{self.scheme}://{self.registry}{location}"

        params = {"digest": digest}
        headers = {
            **self.auth_headers,
            "Content-Type": "application/octet-stream",
            "Content-Length": str(size),
        }
        print(f"upload blob {digest} size={size}", flush=True)
        response = self.session.put(location, params=params, data=handle, headers=headers, timeout=7200)
        response.raise_for_status()

    def put_manifest(self, tag: str, manifest_bytes: bytes, media_type: str) -> str:
        headers = {
            **self.auth_headers,
            "Content-Type": media_type,
            "Accept": f"{media_type}, {OCI_MANIFEST}, {DOCKER_MANIFEST}",
        }
        response = self.session.put(
            f"{self.base}/manifests/{tag}",
            data=manifest_bytes,
            headers=headers,
            timeout=120,
        )
        response.raise_for_status()
        return response.headers.get("Docker-Content-Digest", "")


def _json_member(archive: tarfile.TarFile, name: str) -> dict[str, Any]:
    handle = archive.extractfile(name)
    if handle is None:
        raise RuntimeError(f"missing tar member {name}")
    return json.load(handle)


def _bytes_member(archive: tarfile.TarFile, name: str) -> bytes:
    handle = archive.extractfile(name)
    if handle is None:
        raise RuntimeError(f"missing tar member {name}")
    return handle.read()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Push an OCI/Docker archive tar to a registry without Docker daemon.")
    parser.add_argument("--archive", required=True, help="OCI/Docker archive tar path")
    parser.add_argument("--image", required=True, help="Remote image, e.g. docker.cnb.cool/myt.vbb/xiaohongshu:tag")
    parser.add_argument("--username", default=os.environ.get("CNB_USERNAME", "cnb"))
    parser.add_argument("--token", default=os.environ.get("CNB_TOKEN") or os.environ.get("REGISTRY_TOKEN") or "")
    parser.add_argument("--insecure", action="store_true")
    return parser


def parse_image(value: str) -> tuple[str, str, str]:
    image = str(value or "").strip()
    if "/" not in image or ":" not in image.rsplit("/", 1)[-1]:
        raise ValueError("image must look like registry/repo/name:tag")
    registry, rest = image.split("/", 1)
    repo, tag = rest.rsplit(":", 1)
    return registry, repo, tag


def main() -> int:
    args = build_parser().parse_args()
    if not args.token:
        print("missing --token or CNB_TOKEN/REGISTRY_TOKEN", file=sys.stderr)
        return 2

    archive_path = Path(args.archive).expanduser().resolve()
    if not archive_path.exists():
        print(f"archive not found: {archive_path}", file=sys.stderr)
        return 2

    registry, repo, tag = parse_image(args.image)
    pusher = RegistryPusher(
        registry=registry,
        repo=repo,
        username=str(args.username),
        token=str(args.token),
        insecure=bool(args.insecure),
    )

    with tarfile.open(archive_path) as archive:
        index = _json_member(archive, "index.json")
        manifests = index.get("manifests") or []
        if not manifests:
            raise RuntimeError("archive index has no manifests")
        manifest_desc = manifests[0]
        manifest_digest = str(manifest_desc["digest"])
        manifest_name = "blobs/sha256/" + manifest_digest.split(":", 1)[1]
        manifest_bytes = _bytes_member(archive, manifest_name)
        manifest = json.loads(manifest_bytes)

        descriptors = [manifest["config"], *list(manifest.get("layers") or [])]
        for desc in descriptors:
            digest = str(desc["digest"])
            size = int(desc.get("size") or 0)
            member_name = "blobs/sha256/" + digest.split(":", 1)[1]
            handle = archive.extractfile(member_name)
            if handle is None:
                raise RuntimeError(f"missing blob member {member_name}")
            with handle:
                pusher.upload_blob(digest, handle, size)

        media_type = str(manifest.get("mediaType") or manifest_desc.get("mediaType") or OCI_MANIFEST)
        pushed_digest = pusher.put_manifest(tag, manifest_bytes, media_type)

    print(json.dumps({
        "status": "success",
        "image": args.image,
        "repo": repo,
        "tag": tag,
        "manifest_digest": pushed_digest or manifest_digest,
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
