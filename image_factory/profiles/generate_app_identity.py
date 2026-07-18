#!/usr/bin/env python3
"""Derive AIF-owned OAID/VAID/AAID state with explicit reset scopes."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from pathlib import Path
from typing import Any


SCHEMA = "aif.app-identity-state/v1"
PACKAGE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(?:\.[A-Za-z][A-Za-z0-9_]*)+$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")


def _derive(root: str, label: str, *parts: object) -> str:
    material = "\0".join((root, label, *(str(part) for part in parts)))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()[:32]


def generate_app_identity(
    deployment: dict[str, Any],
    package_name: str,
    signer_sha256: str,
    user_id: int,
    provider_generation: int,
    app_generation: int,
) -> dict[str, Any]:
    if deployment.get("schema_version") != "aif.instance-deployment-input/v1":
        raise ValueError("unsupported deployment input")
    if deployment.get("classification") != "restricted_instance_configuration":
        raise ValueError("deployment input must remain restricted")
    identity = deployment.get("instance", {}).get("identity", {})
    if identity.get("schema_version") != "aif.telephony-identity/v1":
        raise ValueError("deployment input has no AIF device identity")
    if not PACKAGE.fullmatch(package_name):
        raise ValueError("package_name must be a valid dotted Android package")
    if not HEX64.fullmatch(signer_sha256):
        raise ValueError("signer_sha256 must contain 64 lowercase hex characters")
    for name, value in (
        ("user_id", user_id),
        ("provider_generation", provider_generation),
        ("app_generation", app_generation),
    ):
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")

    root = identity.get("identity_sha256")
    if not isinstance(root, str) or not HEX64.fullmatch(root):
        raise ValueError("device identity_sha256 is invalid")
    instance = deployment["instance"]
    oaid = _derive(root, "oaid", provider_generation)
    vaid = _derive(root, "vaid", provider_generation, user_id, signer_sha256)
    aaid = _derive(
        root,
        "aaid",
        provider_generation,
        user_id,
        signer_sha256,
        package_name,
        app_generation,
    )
    return {
        "schema_version": SCHEMA,
        "classification": "restricted_instance_configuration",
        "profile_id": deployment["profile"]["id"],
        "instance_id": instance["id"],
        "instance_generation": instance["generation"],
        "user_id": user_id,
        "package_name": package_name,
        "signer_sha256": signer_sha256,
        "provider_generation": provider_generation,
        "app_generation": app_generation,
        "oaid": oaid,
        "vaid": vaid,
        "aaid": aaid,
        "format": "32-lowercase-hex",
        "scope": {
            "oaid": "device_provider_generation",
            "vaid": "device_provider_generation+android_user+signer",
            "aaid": "device_provider_generation+android_user+signer+package+app_generation",
        },
        "reset_semantics": {
            "provider_reset_rotates": ["oaid", "vaid", "aaid"],
            "app_reset_rotates": ["aaid"],
            "android_user_change_rotates": ["vaid", "aaid"],
        },
        "android_id": {
            "owner": "android_framework_ssaid",
            "factory_value_generated_here": False,
        },
        "gaid": {
            "available": False,
            "reason": "AIF Phone 14 AOSP profile has no GMS",
            "synthetic_fallback_forbidden": True,
        },
        "claims": {
            "msa_certification": False,
            "oem_identity": False,
            "google_advertising_identity": False,
        },
        "runtime_integration": {
            "provider": "aif_app_identity_provider",
            "result": "NotRun",
            "status": "Unknown",
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--deployment-input", type=Path, required=True)
    parser.add_argument("--package-name", required=True)
    parser.add_argument("--signer-sha256", required=True)
    parser.add_argument("--user-id", type=int, default=0)
    parser.add_argument("--provider-generation", type=int, default=0)
    parser.add_argument("--app-generation", type=int, default=0)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    deployment = json.loads(args.deployment_input.read_text(encoding="utf-8"))
    state = generate_app_identity(
        deployment,
        args.package_name,
        args.signer_sha256,
        args.user_id,
        args.provider_generation,
        args.app_generation,
    )
    rendered = json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    try:
        descriptor = os.open(args.output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise SystemExit(f"refusing to overwrite app identity state: {args.output}") from exc
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(rendered)
    receipt = {
        "schema_version": "aif.restricted-output-receipt/v1",
        "kind": "app_identity",
        "output_sha256": hashlib.sha256(rendered.encode()).hexdigest(),
        "raw_identifiers_emitted_to_stdout": False,
        "result": "Passed",
        "status": "Confirmed",
    }
    print(json.dumps(receipt, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
