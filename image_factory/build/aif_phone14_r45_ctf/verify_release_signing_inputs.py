#!/usr/bin/env python3
"""Verify governed release-signing inputs before source sync or compilation."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from image_factory.build.aif_phone14_r45_ctf.sign_and_collect import (
    verify_release_signing_inputs,
)
from image_factory.ctf_control.common import ContractError, file_sha256, write_new_json


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--preflight", type=Path, required=True)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--key-mount", type=Path, required=True)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        context, _prerequisites, policy_path, domain_path, policy, _key_root = (
            verify_release_signing_inputs(
                context_path=args.context, preflight_path=args.preflight,
                contract_path=args.contract, key_mount=args.key_mount,
                build_id=args.build_id,
            )
        )
        report = {
            "schema_version": "aif.r45-release-signing-input-verification/v1",
            "source_revision": "android-14.0.0_r45",
            "build_id": args.build_id,
            "context_sha256": file_sha256(args.context),
            "shared_preflight_sha256": context["shared_preflight_sha256"],
            "pipeline_commit": context["pipeline_commit"],
            "policy_sha256": file_sha256(policy_path),
            "key_domain_evidence_sha256": file_sha256(domain_path),
            "profile": policy["profile"],
            "key_domain": policy["key_domain"],
            "keybox_material_allowed": policy["keybox_material_allowed"],
            "required_private_key_count": len(policy["required_private_key_files"]),
            "public_certificate_count": len(policy["public_certificates"]),
            "result": "Passed",
            "status": "Confirmed",
        }
        write_new_json(args.output, report, mode=0o600)
    except (ContractError, OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"AIF_R45_SIGNING_INPUT_BLOCKED: {exc}") from exc
    print(json.dumps({"result": report["result"], "build_id": report["build_id"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
