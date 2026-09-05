#!/usr/bin/env python3
"""Command-line entrypoint for the authorized Android 14 CTF control plane."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from .acceptance import evaluate_acceptance
from .artifact import bind_pipeline_context, create_artifact_manifest, evaluate_build_preconditions
from .common import ContractError, canonical_sha256, ensure_outside_repository, file_sha256, load_object, write_new_json
from .ctf_attestation import initialize_authority, issue_instance_keybox
from .identity_lifecycle import (
    create_identity,
    update_public_runtime_result,
    verify_three_chain,
)
from .keybox import audit_and_bind, finalize_binding
from .profiles import create_profile_stub, validate_complete_profile


ROOT = Path(__file__).resolve().parents[2]
CONTROL = Path(__file__).resolve().parent
DEFAULT_MATRIX = CONTROL / "config/profile_matrix.v1.json"
DEFAULT_RECIPE = ROOT / "image_factory/profiles/aif_phone14_identity_recipe.json"
DEFAULT_PRECONDITIONS = CONTROL / "config/build_preconditions.v1.json"
DEFAULT_TRUST_POLICY = CONTROL / "config/evidence_trust.v1.json"
DEFAULT_BUILD_TRUST_POLICY = CONTROL / "config/build_evidence_trust.v1.json"
DEFAULT_ATTESTATION_TRUST_POLICY = CONTROL / "config/ctf_attestation_trust.v1.json"
ATTESTATION_TRUST_POLICY_SHA256 = "00eed92f07152948934317842ebbbae49785d56d3591d359a62c85d18ba3b2f4"
SEALED_ROOT = Path(os.environ.get("AIF_CTF_SEALED_ROOT", "/sealed/aif")).expanduser().resolve()
GLOBAL_COLLISION_INDEX = SEALED_ROOT / "identity-collision-index.json"
GLOBAL_CHALLENGE_INDEX = SEALED_ROOT / "keybox-challenge-index.json"
GLOBAL_KEYBOX_ISSUANCE_INDEX = SEALED_ROOT / "keybox-issuance-index.json"
GLOBAL_BUILD_AUTHORIZATION_LEDGER = SEALED_ROOT / "build-authorization-ledger.json"


def _pipeline_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--repository-slug",
        default=os.environ.get("CNB_REPO_SLUG") or os.environ.get("CNB_REPOSITORY_SLUG"),
    )
    parser.add_argument(
        "--pipeline-commit",
        default=os.environ.get("CNB_COMMIT_SHA") or os.environ.get("CNB_COMMIT"),
    )
    parser.add_argument("--pipeline-sha256", default=os.environ.get("CNB_PIPELINE_SHA256"))
    configured_file = os.environ.get("CNB_PIPELINE_FILE")
    parser.add_argument("--pipeline-file", type=Path, default=Path(configured_file) if configured_file else None)


def _bind_actual_pipeline(document: dict[str, Any], args: argparse.Namespace) -> dict[str, Any]:
    supplied = (args.repository_slug, args.pipeline_commit, args.pipeline_sha256, args.pipeline_file)
    if not any(value is not None for value in supplied):
        return document
    if not all(value is not None for value in supplied):
        raise ContractError("repository slug, pipeline commit, pipeline SHA-256, and pipeline file are all required")
    return bind_pipeline_context(
        document, ROOT, repository_slug=args.repository_slug,
        pipeline_commit=args.pipeline_commit, pipeline_sha256=args.pipeline_sha256,
        pipeline_file=args.pipeline_file,
    )


def _emit(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True))


def _load_frozen_trust_policy(
    path: Path, frozen_path: Path, *, external_copy: bool = False,
) -> dict[str, Any]:
    """Load only the trust policy reviewed in the running Git revision."""
    if external_copy:
        ensure_outside_repository(path, ROOT)
    if file_sha256(path) != file_sha256(frozen_path):
        raise ContractError(
            "trust policy does not match the reviewed policy frozen in this pipeline revision"
        )
    return load_object(path)


def _load_attestation_trust_policy() -> set[tuple[str, str, str]]:
    if file_sha256(DEFAULT_ATTESTATION_TRUST_POLICY) != ATTESTATION_TRUST_POLICY_SHA256:
        raise ContractError("CTF attestation trust policy changed without review")
    policy = load_object(DEFAULT_ATTESTATION_TRUST_POLICY)
    values = policy.get("authorities")
    if policy.get("schema_version") != "aif.ctf-attestation-trust/v1" or not isinstance(values, list):
        raise ContractError("unsupported CTF attestation trust policy")
    trusted: set[tuple[str, str, str]] = set()
    for value in values:
        if not isinstance(value, dict) or set(value) != {"authority_id", "public_key_spki_sha256", "certificate_sha256_fingerprint"}:
            raise ContractError("CTF attestation trust policy contains a malformed authority")
        entry = (value["authority_id"], value["public_key_spki_sha256"], value["certificate_sha256_fingerprint"])
        if not isinstance(entry[0], str) or not entry[0] or any(not isinstance(digest, str) or len(digest) != 64 or any(character not in "0123456789abcdef" for character in digest) for digest in entry[1:]):
            raise ContractError("CTF attestation trust policy contains an invalid authority")
        trusted.add(entry)
    if len(trusted) != len(values):
        raise ContractError("CTF attestation trust policy contains an invalid or duplicate digest")
    expected_state = "Passed" if trusted else "Blocked"
    if policy.get("result") != expected_state or policy.get("status") != "Confirmed":
        raise ContractError("CTF attestation trust policy state does not match its authority set")
    return trusted


def _bootstrap(output: Path) -> dict[str, Any]:
    matrix = load_object(DEFAULT_MATRIX)
    output.mkdir(parents=True, exist_ok=False)
    profile_paths: list[Path] = []
    for profile_id in (
        "aif_phone14",
        "magiccloud_182_sm_s9210_v21",
        "magiccloud_162_24053py09c_v21",
        "magiccloud_160_23117rk66c_v21",
    ):
        path = output / "profiles" / f"{profile_id}.json"
        write_new_json(path, create_profile_stub(matrix, profile_id))
        profile_paths.append(path)
    preflight = evaluate_build_preconditions(
        load_object(DEFAULT_PRECONDITIONS), ROOT,
        trust_policy=load_object(DEFAULT_BUILD_TRUST_POLICY),
    )
    preflight_path = output / "build_preflight.json"
    write_new_json(preflight_path, preflight)
    acceptance_input = {
        "schema_version": "aif.ctf-acceptance-input/v1",
        "artifact": {}, "identity": {}, "keybox": {}, "profile": {},
        "runtime": {}, "lifecycle": {}, "xhs": {},
    }
    input_path = output / "acceptance_input.json"
    write_new_json(input_path, acceptance_input)
    report_path = output / "acceptance_report.json"
    write_new_json(report_path, evaluate_acceptance(acceptance_input))
    files = [preflight_path, input_path, report_path, *profile_paths]
    index = {
        "schema_version": "aif.ctf-control-bundle/v1",
        "source_revision": "android-14.0.0_r45",
        "files": {
            str(path.relative_to(output)): {"sha256": file_sha256(path), "size": path.stat().st_size}
            for path in files
        },
        "bundle_sha256": canonical_sha256(
            {str(path.relative_to(output)): file_sha256(path) for path in files}
        ),
        "result": "Blocked",
        "status": "Confirmed",
        "reason": "Keybox, KVM runtime, complete profiles, clean MagicCloud slot, and XHS evidence are not supplied.",
    }
    write_new_json(output / "bundle_manifest.json", index)
    return index


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    bootstrap = sub.add_parser("bootstrap")
    bootstrap.add_argument("--output-dir", type=Path, required=True)

    identity = sub.add_parser("generate-identity")
    identity.add_argument("--profile-matrix", type=Path, default=DEFAULT_MATRIX)
    identity.add_argument("--recipe-template", type=Path, default=DEFAULT_RECIPE)
    identity.add_argument("--profile-id", required=True)
    identity.add_argument("--instance-id", required=True)
    identity.add_argument("--generation", type=int, required=True)
    identity.add_argument("--collision-index", type=Path, default=GLOBAL_COLLISION_INDEX)
    identity.add_argument("--restricted-output", type=Path, required=True)
    identity.add_argument("--manifest-output", type=Path, required=True)

    verify_identity = sub.add_parser("verify-identity")
    verify_identity.add_argument("--restricted-identity", type=Path, required=True)
    verify_identity.add_argument("--public-manifest", type=Path, required=True)
    verify_identity.add_argument("--runtime-evidence", type=Path, required=True)
    verify_identity.add_argument("--output", type=Path, required=True)

    keybox = sub.add_parser("audit-keybox")
    keybox.add_argument("--material", type=Path, required=True)
    keybox.add_argument("--certificate-chain", type=Path, required=True)
    keybox.add_argument("--authorization", type=Path, required=True)
    keybox.add_argument("--authorization-signature", type=Path)
    keybox.add_argument("--authorization-public-key", type=Path)
    keybox.add_argument("--trusted-authority-public-key-sha256", action="append", default=[])
    keybox.add_argument("--identity-manifest", type=Path)
    keybox.add_argument("--profile-id", required=True)
    keybox.add_argument("--instance-id", required=True)
    keybox.add_argument("--generation", type=int, required=True)
    keybox.add_argument("--output", type=Path, required=True)

    authority = sub.add_parser("init-ctf-attestation-authority")
    authority.add_argument("--authority-dir", type=Path, required=True)
    authority.add_argument("--authority-id", required=True)
    authority.add_argument("--validity-days", type=int, default=3650)

    issue_keybox = sub.add_parser("issue-ctf-keybox")
    issue_keybox.add_argument("--authority-dir", type=Path, required=True)
    issue_keybox.add_argument("--identity-manifest", type=Path, required=True)
    issue_keybox.add_argument("--restricted-identity", type=Path, required=True)
    issue_keybox.add_argument("--collision-index", type=Path, default=GLOBAL_COLLISION_INDEX)
    issue_keybox.add_argument("--issuance-index", type=Path, default=GLOBAL_KEYBOX_ISSUANCE_INDEX)
    issue_keybox.add_argument("--profile-id", required=True)
    issue_keybox.add_argument("--instance-id", required=True)
    issue_keybox.add_argument("--generation", type=int, required=True)
    issue_keybox.add_argument("--validity-days", type=int, default=30)
    issue_keybox.add_argument("--output-dir", type=Path, required=True)

    finalize = sub.add_parser("finalize-keybox")
    finalize.add_argument("--binding", type=Path, required=True)
    finalize.add_argument("--runtime-evidence", type=Path, required=True)
    finalize.add_argument("--verifier-receipt", type=Path, required=True)
    finalize.add_argument("--verifier-signature", type=Path, required=True)
    finalize.add_argument("--verifier-public-key", type=Path, required=True)
    finalize.add_argument("--trust-policy", type=Path, default=DEFAULT_TRUST_POLICY)
    finalize.add_argument("--challenge-index", type=Path, default=GLOBAL_CHALLENGE_INDEX)
    finalize.add_argument("--output", type=Path, required=True)

    stub = sub.add_parser("profile-stub")
    stub.add_argument("--profile-matrix", type=Path, default=DEFAULT_MATRIX)
    stub.add_argument("--profile-id", required=True)
    stub.add_argument("--output", type=Path, required=True)

    validate_profile = sub.add_parser("validate-profile")
    validate_profile.add_argument("--manifest", type=Path, required=True)
    validate_profile.add_argument("--evidence-root", type=Path, required=True)
    validate_profile.add_argument("--output", type=Path, required=True)

    preflight = sub.add_parser("build-preflight")
    preflight.add_argument("--preconditions", type=Path, default=DEFAULT_PRECONDITIONS)
    preflight.add_argument("--trust-policy", type=Path, default=DEFAULT_BUILD_TRUST_POLICY)
    preflight.add_argument("--evidence-root", type=Path)
    preflight.add_argument("--authorization-ledger", type=Path, default=GLOBAL_BUILD_AUTHORIZATION_LEDGER)
    preflight.add_argument("--consume-authorization", action="store_true")
    preflight.add_argument("--output", type=Path, required=True)
    _pipeline_arguments(preflight)

    artifact = sub.add_parser("artifact-manifest")
    artifact.add_argument("--artifact-dir", type=Path, required=True)
    artifact.add_argument("--build-receipt", type=Path, required=True, help="detached-signed reference wrapper")
    artifact.add_argument("--signing-manifest-reference", type=Path, required=True)
    artifact.add_argument("--evidence-root", type=Path, required=True)
    artifact.add_argument("--preconditions", type=Path, default=DEFAULT_PRECONDITIONS)
    artifact.add_argument("--trust-policy", type=Path, default=DEFAULT_BUILD_TRUST_POLICY)
    artifact.add_argument("--runtime-target", required=True)
    artifact.add_argument("--variant", required=True)
    artifact.add_argument("--output", type=Path, required=True)
    _pipeline_arguments(artifact)

    acceptance = sub.add_parser("acceptance")
    acceptance.add_argument("--input", type=Path, required=True)
    acceptance.add_argument("--evidence-root", type=Path, required=True)
    acceptance.add_argument("--trust-policy", type=Path, default=DEFAULT_TRUST_POLICY)
    acceptance.add_argument("--output", type=Path, required=True)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    try:
        if args.command == "bootstrap":
            result = _bootstrap(args.output_dir)
        elif args.command == "generate-identity":
            if args.collision_index.resolve() != GLOBAL_COLLISION_INDEX:
                raise ContractError("CLI identity generation requires the sealed global collision index")
            ensure_outside_repository(args.collision_index, ROOT)
            ensure_outside_repository(args.restricted_output, ROOT)
            result = create_identity(
                matrix_path=args.profile_matrix,
                recipe_template_path=args.recipe_template,
                profile_id=args.profile_id,
                instance_id=args.instance_id,
                generation=args.generation,
                collision_index_path=args.collision_index,
                restricted_identity_path=args.restricted_output,
                public_manifest_path=args.manifest_output,
            )
        elif args.command == "verify-identity":
            restricted = load_object(args.restricted_identity)
            verification = verify_three_chain(restricted, load_object(args.runtime_evidence))
            result = update_public_runtime_result(load_object(args.public_manifest), verification)
            write_new_json(args.output, result)
        elif args.command == "audit-keybox":
            ensure_outside_repository(args.output, ROOT)
            authorization = load_object(args.authorization)
            trusted_authorities = (
                _load_attestation_trust_policy()
                if authorization.get("schema_version") == "aif.keybox-authorization/v2"
                else set()
            )
            result = audit_and_bind(
                repository=ROOT,
                material_path=args.material,
                certificate_chain_path=args.certificate_chain,
                authorization_path=args.authorization,
                authorization_signature_path=args.authorization_signature,
                authorization_public_key_path=args.authorization_public_key,
                trusted_authority_public_key_sha256=set(args.trusted_authority_public_key_sha256),
                trusted_ctf_authorities=trusted_authorities,
                identity_manifest_path=args.identity_manifest,
                profile_id=args.profile_id,
                instance_id=args.instance_id,
                generation=args.generation,
                output_path=args.output,
            )
        elif args.command == "init-ctf-attestation-authority":
            result = initialize_authority(
                repository=ROOT,
                authority_dir=args.authority_dir,
                authority_id=args.authority_id,
                validity_days=args.validity_days,
            )
        elif args.command == "issue-ctf-keybox":
            if args.collision_index.resolve() != GLOBAL_COLLISION_INDEX:
                raise ContractError("CLI Keybox issuance requires the sealed global collision index")
            if args.issuance_index.resolve() != GLOBAL_KEYBOX_ISSUANCE_INDEX:
                raise ContractError("CLI Keybox issuance requires the sealed global issuance index")
            trusted_authorities = _load_attestation_trust_policy()
            if not trusted_authorities:
                raise ContractError("no project CTF attestation authority is approved and pinned")
            result = issue_instance_keybox(
                repository=ROOT,
                authority_dir=args.authority_dir,
                identity_manifest_path=args.identity_manifest,
                restricted_identity_path=args.restricted_identity,
                collision_index_path=args.collision_index,
                issuance_index_path=args.issuance_index,
                trusted_ctf_authorities=trusted_authorities,
                profile_id=args.profile_id,
                instance_id=args.instance_id,
                generation=args.generation,
                output_dir=args.output_dir,
                validity_days=args.validity_days,
            )
        elif args.command == "finalize-keybox":
            ensure_outside_repository(args.output, ROOT)
            if args.challenge_index.resolve() != GLOBAL_CHALLENGE_INDEX:
                raise ContractError("CLI Keybox finalization requires the sealed global challenge ledger")
            ensure_outside_repository(args.challenge_index, ROOT)
            trust = _load_frozen_trust_policy(args.trust_policy, DEFAULT_TRUST_POLICY)
            result = finalize_binding(
                load_object(args.binding), load_object(args.runtime_evidence), repository=ROOT,
                verifier_receipt_path=args.verifier_receipt,
                signature_path=args.verifier_signature,
                public_key_path=args.verifier_public_key,
                trusted_public_key_sha256=set(trust.get("trusted_public_key_sha256", [])),
                challenge_index_path=args.challenge_index,
            )
            write_new_json(args.output, result, mode=0o600)
        elif args.command == "profile-stub":
            result = create_profile_stub(load_object(args.profile_matrix), args.profile_id)
            write_new_json(args.output, result)
        elif args.command == "validate-profile":
            result = validate_complete_profile(load_object(args.manifest), evidence_root=args.evidence_root)
            write_new_json(args.output, result)
        elif args.command == "build-preflight":
            if args.consume_authorization:
                if args.authorization_ledger.resolve() != GLOBAL_BUILD_AUTHORIZATION_LEDGER:
                    raise ContractError("CLI build authorization requires the sealed canonical ledger")
                ensure_outside_repository(args.authorization_ledger, ROOT)
                if args.evidence_root is None:
                    raise ContractError("formal build authorization requires an external evidence root")
                ensure_outside_repository(args.evidence_root, ROOT)
                ensure_outside_repository(args.preconditions, ROOT)
                build_trust = _load_frozen_trust_policy(
                    args.trust_policy, DEFAULT_BUILD_TRUST_POLICY, external_copy=True,
                )
            else:
                build_trust = _load_frozen_trust_policy(args.trust_policy, DEFAULT_BUILD_TRUST_POLICY)
            build_preconditions = _bind_actual_pipeline(load_object(args.preconditions), args)
            result = evaluate_build_preconditions(
                build_preconditions, ROOT,
                trust_policy=build_trust,
                authorization_ledger_path=args.authorization_ledger,
                consume_authorization=args.consume_authorization,
                evidence_root=args.evidence_root,
            )
            write_new_json(args.output, result)
        elif args.command == "artifact-manifest":
            ensure_outside_repository(args.evidence_root, ROOT)
            ensure_outside_repository(args.preconditions, ROOT)
            build_trust = _load_frozen_trust_policy(
                args.trust_policy, DEFAULT_BUILD_TRUST_POLICY, external_copy=True,
            )
            build_preconditions = _bind_actual_pipeline(load_object(args.preconditions), args)
            result = create_artifact_manifest(
                artifact_dir=args.artifact_dir,
                build_receipt_path=args.build_receipt,
                output_path=args.output,
                runtime_target=args.runtime_target,
                variant=args.variant,
                signing_manifest_reference_path=args.signing_manifest_reference,
                evidence_root=args.evidence_root,
                trust_policy=build_trust,
                preconditions=build_preconditions,
                repository=ROOT,
            )
        elif args.command == "acceptance":
            trust = _load_frozen_trust_policy(args.trust_policy, DEFAULT_TRUST_POLICY)
            result = evaluate_acceptance(
                load_object(args.input), evidence_root=args.evidence_root,
                trusted_public_key_sha256=set(trust.get("trusted_public_key_sha256", [])),
            )
            write_new_json(args.output, result)
        else:
            raise ContractError("unhandled command")
    except (ContractError, OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"CTF control refused: {exc}") from exc
    _emit(result)
    if args.command == "build-preflight" and result.get("result") != "Passed":
        return 2
    if args.command == "artifact-manifest" and result.get("formal_artifact_ready", {}).get("result") != "Passed":
        return 2
    if args.command == "validate-profile" and result.get("result") != "Passed":
        return 2
    if args.command == "verify-identity" and result.get("runtime_consistency", {}).get("result") != "Passed":
        return 2
    if args.command == "finalize-keybox" and result.get("keybox_verified", {}).get("result") != "Passed":
        return 2
    if args.command == "acceptance" and result.get("promotion", {}).get("result") != "Passed":
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
