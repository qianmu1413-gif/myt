#!/usr/bin/env python3
"""Verify an immutable OCI artifact against its live registry manifest and config."""

from __future__ import annotations

import hashlib
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping


OCI_IDENTITY = re.compile(
    r"^(?P<host>[a-z0-9.-]+(?:\:\d+)?)/(?P<repository>[^@]+)@"
    r"(?P<digest>sha256:[0-9a-f]{64})$"
)
BEARER_PARAMETER = re.compile(r'(\w+)="([^"]*)"')
MANIFEST_ACCEPT = ", ".join(
    (
        "application/vnd.oci.image.manifest.v1+json",
        "application/vnd.docker.distribution.manifest.v2+json",
    )
)


class RegistryVerificationError(ValueError):
    pass


def _decode_object(payload: bytes, subject: str) -> dict[str, Any]:
    try:
        value = json.loads(payload)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RegistryVerificationError(
            f"{subject} response is not valid JSON: {exc}"
        ) from exc
    if not isinstance(value, dict):
        raise RegistryVerificationError(f"{subject} response root must be an object")
    return value


def _request_bytes(
    url: str,
    accept: str,
    authorization: str | None = None,
) -> tuple[bytes, Mapping[str, str]]:
    headers = {"Accept": accept, "User-Agent": "aif-registry-verifier/1"}
    if authorization:
        headers["Authorization"] = authorization
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.read(), response.headers
    except urllib.error.HTTPError as exc:
        if exc.code != 401 or authorization is not None:
            raise RegistryVerificationError(
                f"registry request failed with HTTP {exc.code}"
            ) from exc
        challenge = exc.headers.get("WWW-Authenticate", "")
        if not challenge.startswith("Bearer "):
            raise RegistryVerificationError("registry did not provide a Bearer challenge")
        parameters = dict(BEARER_PARAMETER.findall(challenge))
        realm = parameters.get("realm")
        if not realm or urllib.parse.urlsplit(realm).scheme != "https":
            raise RegistryVerificationError("registry Bearer realm must use HTTPS")
        query = urllib.parse.urlencode(
            {
                key: parameters[key]
                for key in ("service", "scope")
                if parameters.get(key)
            }
        )
        token_url = realm + ("?" + query if query else "")
        token_payload, _ = _request_bytes(token_url, "application/json", "")
        token_response = _decode_object(token_payload, "registry token")
        token = token_response.get("token") or token_response.get("access_token")
        if not isinstance(token, str) or not token:
            raise RegistryVerificationError("registry token response is missing a token")
        return _request_bytes(url, accept, f"Bearer {token}")
    except OSError as exc:
        raise RegistryVerificationError(f"registry response could not be read: {exc}") from exc


def _live_registry_manifest(
    host: str,
    repository: str,
    digest: str,
) -> tuple[bytes, Mapping[str, str]]:
    base = f"https://{host}/v2/{repository}"
    return _request_bytes(
        f"{base}/manifests/{digest}", MANIFEST_ACCEPT
    )


def _live_registry_blob(host: str, repository: str, digest: str) -> bytes:
    base = f"https://{host}/v2/{repository}"
    payload, _ = _request_bytes(
        f"{base}/blobs/{digest}", "application/vnd.oci.image.config.v1+json"
    )
    return payload


def verify_registry_artifact(
    canonical_identity: str,
    expected_labels: Mapping[str, str],
    manifest_loader: Callable[
        [str, str, str],
        tuple[bytes, Mapping[str, str]],
    ] = _live_registry_manifest,
    blob_loader: Callable[[str, str, str], bytes] = _live_registry_blob,
) -> dict[str, Any]:
    match = OCI_IDENTITY.fullmatch(canonical_identity)
    if match is None:
        raise RegistryVerificationError("canonical OCI identity is invalid")
    host = match.group("host")
    repository = match.group("repository")
    digest = match.group("digest")
    manifest_payload, headers = manifest_loader(host, repository, digest)

    manifest_body_digest = "sha256:" + hashlib.sha256(manifest_payload).hexdigest()
    if manifest_body_digest != digest:
        raise RegistryVerificationError("live registry manifest body digest mismatch")
    observed_digest = headers.get("Docker-Content-Digest")
    if observed_digest != digest:
        raise RegistryVerificationError("live registry manifest header digest mismatch")
    manifest = _decode_object(manifest_payload, "OCI manifest")
    if manifest.get("schemaVersion") != 2:
        raise RegistryVerificationError("live registry manifest must use schemaVersion 2")
    config_descriptor = manifest.get("config")
    if not isinstance(config_descriptor, dict):
        raise RegistryVerificationError("OCI manifest is missing its config descriptor")
    config_digest = config_descriptor.get("digest")
    if not isinstance(config_digest, str) or re.fullmatch(
        r"sha256:[0-9a-f]{64}", config_digest
    ) is None:
        raise RegistryVerificationError("OCI config digest is invalid")
    config_payload = blob_loader(host, repository, config_digest)
    config_body_digest = "sha256:" + hashlib.sha256(config_payload).hexdigest()
    if config_body_digest != config_digest:
        raise RegistryVerificationError("live registry config body digest mismatch")
    config = _decode_object(config_payload, "OCI config")
    if (config.get("os"), config.get("architecture")) != ("linux", "arm64"):
        raise RegistryVerificationError("live OCI config platform must be linux/arm64")
    labels = config.get("config", {}).get("Labels", {})
    if not isinstance(labels, dict):
        raise RegistryVerificationError("live OCI config labels are missing")
    mismatched = sorted(
        name for name, expected in expected_labels.items() if labels.get(name) != expected
    )
    if mismatched:
        raise RegistryVerificationError(
            "live OCI config label mismatch: " + ", ".join(mismatched)
        )

    return {
        "schema_version": "aif.registry-live-readback/v1",
        "result": "Passed",
        "status": "Confirmed",
        "canonical_identity": canonical_identity,
        "manifest_digest": manifest_body_digest,
        "config_digest": config_body_digest,
        "platform": {"os": "linux", "architecture": "arm64"},
        "verified_labels": dict(sorted(expected_labels.items())),
        "assertion_boundary": (
            "The immutable manifest and config bodies were read from the live registry "
            "and locally matched to their SHA-256 digests before parsing. "
            "This does not prove Android boot or runtime gates."
        ),
    }
