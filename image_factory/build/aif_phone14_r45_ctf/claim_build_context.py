#!/usr/bin/env python3
"""Claim one CNB r45 execution after the shared signed preflight passes."""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from pathlib import Path
from typing import Any

from image_factory.ctf_control.common import ContractError, file_sha256, load_object, write_new_json
from image_factory.build.aif_phone14_r45_ctf.build_reservation import (
    mark_consumption_started,
    require_matching_reservation,
    reserve_build,
    take_over_reservation,
)
from image_factory.build.aif_phone14_r45_ctf.lane_common import validate_verified_prerequisites


SOURCE_REVISION = "android-14.0.0_r45"
SAFE_VALUE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{2,255}$")


def _require_safe(value: str, field: str) -> str:
    if not isinstance(value, str) or not SAFE_VALUE.fullmatch(value) or ".." in value:
        raise ContractError(f"{field} is invalid")
    return value


def claim_context(
    *, preflight_path: Path, contract_path: Path, pipeline_path: Path,
    build_root: Path, build_lock: Path, pipeline_commit: str,
    repository_slug: str, build_id: str, request_id: str,
    output_path: Path, require_existing_reservation: bool = False,
) -> dict[str, Any]:
    for field, value in {
        "repository_slug": repository_slug, "build_id": build_id, "request_id": request_id,
    }.items():
        _require_safe(value, field)
    if not re.fullmatch(r"[0-9a-f]{40}", pipeline_commit):
        raise ContractError("pipeline_commit must be a full Git commit")
    preflight = load_object(preflight_path)
    nonce_check = preflight.get("checks", {}).get("authorization_nonce_consumed", {})
    pipeline_check = preflight.get("checks", {}).get("pipeline_context", {})
    if (
        preflight.get("schema_version") != "aif.ctf-build-preflight-report/v1"
        or preflight.get("source_revision") != SOURCE_REVISION
        or preflight.get("result") != "Passed"
        or preflight.get("build_may_start") is not True
        or nonce_check.get("result") != "Passed"
        or pipeline_check.get("result") != "Passed"
    ):
        raise ContractError("shared signed preflight and nonce consumption did not pass")
    contract_sha256 = file_sha256(contract_path)
    if preflight.get("build_contract_sha256") != contract_sha256:
        raise ContractError("preflight build contract digest mismatch")
    expected_pipeline = {
        "repository_slug": repository_slug,
        "pipeline_commit": pipeline_commit,
        "pipeline_sha256": file_sha256(pipeline_path),
    }
    if any(pipeline_check.get(field) != value for field, value in expected_pipeline.items()):
        raise ContractError("signed preflight pipeline binding does not match this invocation")
    validate_verified_prerequisites(preflight)
    root = build_root.expanduser().absolute()
    lock = build_lock.expanduser().absolute()
    output = output_path.expanduser().absolute()
    for path, field in ((root, "build_root"), (lock, "build_lock"), (output, "output")):
        if not path.is_absolute() or path.is_symlink():
            raise ContractError(f"{field} is unsafe")
    if root not in lock.parents or root not in output.parents:
        raise ContractError("lock and output must remain under the persistent build root")
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    authorization_sha256 = nonce_check.get("authorization_sha256")
    if require_existing_reservation or lock.exists():
        require_matching_reservation(
            build_lock=lock, pipeline_commit=pipeline_commit,
            repository_slug=repository_slug, build_id=build_id,
            request_id=request_id, authorization_sha256=authorization_sha256,
            required_state="ConsumptionStarted",
        )
    else:
        # Library callers keep an atomic one-shot claim.  The CNB CLI always
        # requires the separate reservation created before nonce consumption.
        reserve_build(
            build_root=root, build_lock=lock, pipeline_commit=pipeline_commit,
            repository_slug=repository_slug, build_id=build_id,
            request_id=request_id, authorization_sha256=authorization_sha256,
        )
        mark_consumption_started(
            build_lock=lock, pipeline_commit=pipeline_commit,
            repository_slug=repository_slug, build_id=build_id,
            request_id=request_id, authorization_sha256=authorization_sha256,
        )
    context = {
        "schema_version": "aif.r45-cnb-build-context/v1",
        "source_revision": SOURCE_REVISION,
        "contract_sha256": contract_sha256,
        "pipeline_sha256": file_sha256(pipeline_path),
        "pipeline_commit": pipeline_commit,
        "repository_slug": repository_slug,
        "build_id": build_id,
        "request_id": request_id,
        "shared_preflight_sha256": file_sha256(preflight_path),
        "build_context_sha256": preflight.get("build_context_sha256"),
        "receipt_set_sha256": preflight.get("receipt_set_sha256"),
        "authorization_sha256": nonce_check.get("authorization_sha256"),
        "nonce_sha256": nonce_check.get("nonce_sha256"),
        "claimed_at": dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z"),
        "result": "Passed",
        "status": "Confirmed",
        "assertion_boundary": "This binds one CNB execution to the consumed shared authorization; no build, signing, boot, AVB runtime, MagicCloud, or XHS result is asserted.",
    }
    if any(not isinstance(context[key], str) or not context[key] for key in (
        "build_context_sha256", "receipt_set_sha256", "authorization_sha256", "nonce_sha256"
    )):
        raise ContractError("shared preflight omitted a required signed binding")
    take_over_reservation(lock, context)
    write_new_json(output, context, mode=0o600)
    return context


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preflight", type=Path, required=True)
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--pipeline", type=Path, required=True)
    parser.add_argument("--build-root", type=Path, required=True)
    parser.add_argument("--build-lock", type=Path, required=True)
    parser.add_argument("--pipeline-commit", required=True)
    parser.add_argument("--repository-slug", required=True)
    parser.add_argument("--build-id", required=True)
    parser.add_argument("--request-id", required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = claim_context(
            preflight_path=args.preflight, contract_path=args.contract,
            pipeline_path=args.pipeline, build_root=args.build_root,
            build_lock=args.build_lock, pipeline_commit=args.pipeline_commit,
            repository_slug=args.repository_slug, build_id=args.build_id,
            request_id=args.request_id, output_path=args.output,
            require_existing_reservation=True,
        )
    except (ContractError, OSError) as exc:
        raise SystemExit(f"AIF_R45_CONTEXT_BLOCKED: {exc}") from exc
    print(json.dumps({"result": result["result"], "build_id": result["build_id"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
