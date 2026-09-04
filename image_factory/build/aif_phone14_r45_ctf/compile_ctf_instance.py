#!/usr/bin/env python3
"""Compile a restricted r45 CTF instance from a formal artifact and frozen profile."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
from typing import Any

from image_factory.ctf_control.common import ContractError, canonical_sha256, ensure_outside_repository, file_sha256, load_object, write_new_json
from image_factory.ctf_control.identity_lifecycle import create_identity


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CONTRACT = HERE / "build_contract.json"
CONTRACT_SHA256 = "d7a4f438ca0c5383ae5526a14353d0a1d4fb58acee05cdb7e06131487164ecb9"
MATRIX = ROOT / "image_factory/ctf_control/config/profile_matrix.v1.json"
RECIPE = ROOT / "image_factory/profiles/aif_phone14_identity_recipe.json"
SEALED_ROOT = Path(os.environ.get("AIF_CTF_SEALED_ROOT", "/sealed/aif")).expanduser().resolve()
GLOBAL_COLLISION_INDEX = SEALED_ROOT / "identity-collision-index.json"


def compile_instance(
    *, artifact_manifest_path: Path, profile_id: str, instance_id: str, generation: int,
    collision_index_path: Path, restricted_identity_path: Path, public_identity_manifest_path: Path,
    output_path: Path,
) -> dict[str, Any]:
    if file_sha256(CONTRACT) != CONTRACT_SHA256:
        raise ContractError("r45 build contract digest changed without review")
    contract = load_object(CONTRACT)
    if (
        contract.get("schema_version") != "aif.phone14-r45-ctf-build-contract/v1"
        or contract.get("source", {}).get("revision") != "android-14.0.0_r45"
        or contract.get("product", {}).get("product") != "aif_phone14"
    ):
        raise ContractError("r45 build contract is inconsistent")
    artifact = load_object(artifact_manifest_path)
    if (
        artifact.get("schema_version") != "aif.artifact-manifest/v1"
        or artifact.get("source_revision") != "android-14.0.0_r45"
        or artifact.get("product") != "AIF Phone 14" or artifact.get("variant") != "formal"
        or artifact.get("formal_artifact_ready", {}).get("result") != "Passed"
    ):
        raise ContractError("instance compilation requires a passing formal r45 artifact")
    if collision_index_path.resolve() != GLOBAL_COLLISION_INDEX:
        raise ContractError("instance compilation requires the sealed global collision index")
    for path in (restricted_identity_path, output_path):
        ensure_outside_repository(path, ROOT)
    identity_manifest = create_identity(
        matrix_path=MATRIX, recipe_template_path=RECIPE, profile_id=profile_id,
        instance_id=instance_id, generation=generation,
        collision_index_path=collision_index_path,
        restricted_identity_path=restricted_identity_path,
        public_manifest_path=public_identity_manifest_path,
    )
    deployment = {
        "schema_version": "aif.r45-ctf-instance/v1",
        "allowed_environment": "authorized_isolated_ctf",
        "build_contract_sha256": CONTRACT_SHA256,
        "artifact": {
            "manifest_sha256": file_sha256(artifact_manifest_path),
            "artifact_set_sha256": artifact.get("artifact_set_sha256"),
            "source_lineage_sha256": artifact.get("source_lineage_sha256"),
            "signed_partition_set_sha256": artifact.get("signed_partition_set_sha256"),
            "runtime_target": artifact.get("runtime_target"),
        },
        "profile_id": profile_id,
        "instance_id_sha256": canonical_sha256(instance_id),
        "generation": generation,
        "identity_manifest_sha256": canonical_sha256(identity_manifest),
        "identity_sha256": identity_manifest["identity_sha256"],
        "runtime_requirements": contract["runtime_requirements"],
        "business_apps_bundled": False,
        "account_data_bundled": False,
        "result": "Passed", "status": "Confirmed",
        "assertion_boundary": "Compilation binds inputs; boot, KeyMint, MagicCloud, and XHS gates remain NotRun.",
    }
    write_new_json(output_path, deployment, mode=0o600)
    return deployment


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-manifest", type=Path, required=True)
    parser.add_argument("--profile-id", required=True)
    parser.add_argument("--instance-id", required=True)
    parser.add_argument("--generation", type=int, required=True)
    parser.add_argument("--collision-index", type=Path, default=GLOBAL_COLLISION_INDEX)
    parser.add_argument("--restricted-identity", type=Path, required=True)
    parser.add_argument("--public-identity-manifest", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = compile_instance(
        artifact_manifest_path=args.artifact_manifest, profile_id=args.profile_id,
        instance_id=args.instance_id, generation=args.generation,
        collision_index_path=args.collision_index,
        restricted_identity_path=args.restricted_identity,
        public_identity_manifest_path=args.public_identity_manifest, output_path=args.output,
    )
    print(json.dumps({"result": result["result"], "instance_id_sha256": result["instance_id_sha256"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
