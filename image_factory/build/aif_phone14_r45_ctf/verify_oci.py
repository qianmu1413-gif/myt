#!/usr/bin/env python3
"""Read back and bind the immutable r45 OCI artifact from the live registry."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from image_factory.build.aif_phone14.verify_oci_registry import (
    RegistryVerificationError,
    verify_registry_artifact,
)
from image_factory.build.aif_phone14_r45_ctf.lane_common import load_bound_context
from image_factory.ctf_control.common import ContractError, write_new_json


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--identity", required=True)
    parser.add_argument("--context", type=Path, required=True)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        context = load_bound_context(args.context, contract_path=args.contract, build_id=args.build_id)
        labels = {
            "org.opencontainers.image.revision": context["pipeline_commit"],
            "com.aif.contract.sha256": context["contract_sha256"],
            "com.aif.build.context.sha256": context["build_context_sha256"],
            "com.aif.build.nonce.sha256": context["nonce_sha256"],
            "com.aif.build.id": args.build_id,
        }
        report = verify_registry_artifact(args.identity, labels)
        write_new_json(args.output, report, mode=0o600)
    except (ContractError, RegistryVerificationError, OSError) as exc:
        raise SystemExit(f"AIF_R45_OCI_READBACK_BLOCKED: {exc}") from exc
    print(json.dumps({"result": report["result"], "canonical_identity": report["canonical_identity"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
