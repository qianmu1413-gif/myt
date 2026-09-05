from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import tarfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from image_factory.ctf_control.acceptance import _adapter_binding_ok, _xhs_gate, evaluate_acceptance
from image_factory.ctf_control import ctf_attestation
from image_factory.ctf_control.artifact import (
    REQUIRED_ARTIFACTS,
    create_artifact_manifest,
    evaluate_build_preconditions,
)
from image_factory.ctf_control.common import ContractError, canonical_sha256, file_sha256
from image_factory.ctf_control.ctf_attestation import initialize_authority, issue_instance_keybox, validate_authority
from image_factory.ctf_control.identity_lifecycle import create_identity, verify_three_chain
from image_factory.build.aif_phone14.identity_collision_index import IdentityCollisionError
from image_factory.ctf_control.keybox import (
    audit_and_bind,
    finalize_binding,
    keybox_promotion_contract_ready,
)
from image_factory.ctf_control.profiles import REQUIRED_CAPABILITIES, REQUIRED_OBSERVATIONS, create_profile_stub, validate_complete_profile
from magiccloud_adapter.scripts.slot_gate import SlotGateError, evaluate_slot_inventory
from magiccloud_adapter.scripts.build_bundle import BundleError, _elf_machine_bytes, build_bundle


ROOT = Path(__file__).resolve().parents[3]
CONTROL = ROOT / "image_factory/ctf_control"
MATRIX = CONTROL / "config/profile_matrix.v1.json"
RECIPE = ROOT / "image_factory/profiles/aif_phone14_identity_recipe.json"


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def passed() -> dict:
    return {"result": "Passed", "status": "Confirmed"}


def authority_trust(manifest: dict) -> set[tuple[str, str, str]]:
    return {(
        manifest["authority_id"],
        manifest["files"]["authority_public_key"]["spki_sha256"],
        manifest["files"]["authority_certificate"]["certificate_sha256_fingerprint"],
    )}


class IdentityLifecycleTests(unittest.TestCase):
    def test_cli_accepts_fixed_external_sealed_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            sealed = root / "sealed"
            instance = sealed / "instances" / "ctf-a14-cli"
            env = os.environ.copy()
            env["AIF_CTF_SEALED_ROOT"] = str(sealed)
            result = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "image_factory.ctf_control.cli",
                    "generate-identity",
                    "--profile-id",
                    "aif_phone14",
                    "--instance-id",
                    "ctf-a14-cli",
                    "--generation",
                    "0",
                    "--collision-index",
                    str(sealed / "identity-collision-index.json"),
                    "--restricted-output",
                    str(instance / "identity.json"),
                    "--manifest-output",
                    str(instance / "ctf_identity_manifest.json"),
                ],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((sealed / "identity-collision-index.json").is_file())
            self.assertEqual(load(instance / "ctf_identity_manifest.json")["instance"]["generation"], 0)

            unsafe_root = ROOT / ".unsafe-ctf-sealed-test"
            unsafe_env = env.copy()
            unsafe_env["AIF_CTF_SEALED_ROOT"] = str(unsafe_root)
            rejected = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "image_factory.ctf_control.cli",
                    "generate-identity",
                    "--profile-id",
                    "aif_phone14",
                    "--instance-id",
                    "ctf-a14-unsafe",
                    "--generation",
                    "0",
                    "--collision-index",
                    str(unsafe_root / "identity-collision-index.json"),
                    "--restricted-output",
                    str(root / "unsafe-identity.json"),
                    "--manifest-output",
                    str(root / "unsafe-public.json"),
                ],
                cwd=ROOT,
                env=unsafe_env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(rejected.returncode, 0)
            self.assertIn("outside the repository", rejected.stderr)
            self.assertFalse((unsafe_root / "identity-collision-index.json").exists())

    def test_profile_matrix_has_globally_unique_test_tacs_and_fixed_order(self) -> None:
        matrix = load(MATRIX)
        self.assertEqual(
            [item["display_name"] for item in matrix["profiles"]],
            ["AIF Phone 14", "SM-S9210", "24053PY09C", "23117RK66C", "SM-F7210", "RMX3841"],
        )
        tacs = [tac for item in matrix["profiles"] for tac in item["ctf_tacs"]]
        self.assertEqual(len(tacs), len(set(tacs)))
        self.assertFalse(matrix["tac_policy"]["external_use_allowed"])

    def test_profile_bound_identity_and_three_chain_gate(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            manifest = create_identity(
                matrix_path=MATRIX,
                recipe_template_path=RECIPE,
                profile_id="magiccloud_182_sm_s9210_v21",
                instance_id="ctf-instance-001",
                generation=0,
                collision_index_path=root / "collision.json",
                restricted_identity_path=root / "restricted.json",
                public_manifest_path=root / "public.json",
            )
            restricted = load(root / "restricted.json")
            identity = restricted["instance"]["identity"]
            imeis = identity["imeis"]
            self.assertEqual([value[:8] for value in imeis], ["99001411", "99001412"])
            self.assertNotIn(imeis[0], json.dumps(manifest))
            evidence = {
                "schema_version": "aif.ctf-identity-runtime-evidence/v1",
                "observed_at": "2026-09-04T00:00:00+00:00",
                "chains": {
                    name: {"imeis": imeis, "imsi": identity["imsi"], "iccid": identity["iccid"]}
                    for name in ("framework", "at_command", "ctf_factory_api")
                },
                "property_or_settings_fallback_used": False,
                "identity_egress_filter_active": True,
                "external_radio_registration": False,
                "radio_state": {
                    "radio_aidl_path_observed": True, "sim_state": "READY",
                    "active_subscription_ids": [1], "default_data_sub_id": 1,
                    "cell_info_result": "Passed", "modem_activity_result": "Passed",
                    "data_network_state": "CONNECTED",
                },
            }
            self.assertEqual(verify_three_chain(restricted, evidence)["result"], "Passed")
            evidence["chains"]["at_command"]["imeis"] = list(reversed(imeis))
            self.assertEqual(verify_three_chain(restricted, evidence)["result"], "Failed")

    def test_unknown_profile_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises(ContractError):
                create_identity(
                    matrix_path=MATRIX,
                    recipe_template_path=RECIPE,
                    profile_id="unknown",
                    instance_id="ctf-instance-001",
                    generation=0,
                    collision_index_path=root / "collision.json",
                    restricted_identity_path=root / "restricted.json",
                    public_manifest_path=root / "public.json",
                )

    def test_generation_is_monotonic_and_rollback_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            common = {
                "matrix_path": MATRIX, "recipe_template_path": RECIPE,
                "profile_id": "aif_phone14", "instance_id": "lineage-1",
                "collision_index_path": root / "collision.json",
            }
            for generation in (0, 1):
                create_identity(
                    **common, generation=generation,
                    restricted_identity_path=root / f"restricted-{generation}.json",
                    public_manifest_path=root / f"public-{generation}.json",
                )
            with self.assertRaises(IdentityCollisionError):
                create_identity(
                    **common, generation=0,
                    restricted_identity_path=root / "rollback.json",
                    public_manifest_path=root / "rollback-public.json",
                )
            with self.assertRaises(IdentityCollisionError):
                create_identity(
                    **common, generation=3,
                    restricted_identity_path=root / "skip.json",
                    public_manifest_path=root / "skip-public.json",
                )


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL is required")
class CtfAttestationProvisioningTests(unittest.TestCase):
    @staticmethod
    def _identity(root: Path, *, profile: str = "aif_phone14", instance: str = "instance-1", generation: int = 0) -> tuple[Path, Path, Path]:
        restricted = root / f"{instance}-{generation}-restricted.json"
        public = root / f"{instance}-{generation}-identity.json"
        collision = root / "identity-collision-index.json"
        create_identity(
            matrix_path=MATRIX,
            recipe_template_path=RECIPE,
            profile_id=profile,
            instance_id=instance,
            generation=generation,
            collision_index_path=collision,
            restricted_identity_path=restricted,
            public_manifest_path=public,
        )
        return restricted, public, collision

    def test_project_ctf_authority_issues_identity_bound_software_material(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            authority_dir = root / "authority"
            manifest = initialize_authority(
                repository=ROOT,
                authority_dir=authority_dir,
                authority_id="aif-test-lab-v1",
                validity_days=365,
            )
            self.assertEqual(manifest["trust_scope"], "project_owned_isolated_ctf")
            self.assertFalse(manifest["claims"]["hardware_backed"])
            self.assertEqual(os.stat(authority_dir).st_mode & 0o777, 0o700)
            self.assertEqual(os.stat(authority_dir / "authority-private.pem").st_mode & 0o777, 0o600)

            restricted, identity, collision = self._identity(root)
            self._identity(root, instance="instance-2")
            output = root / "instance-keybox"
            issuance = issue_instance_keybox(
                repository=ROOT,
                authority_dir=authority_dir,
                identity_manifest_path=identity,
                restricted_identity_path=restricted,
                collision_index_path=collision,
                issuance_index_path=root / "keybox-issuance-index.json",
                trusted_ctf_authorities=authority_trust(manifest),
                profile_id="aif_phone14",
                instance_id="instance-1",
                generation=0,
                output_dir=output,
                validity_days=30,
            )
            binding = load(output / "keybox_binding_manifest.json")
            authorization = load(output / "authorization.json")
            self.assertEqual(issuance["provisioning_state"], "material_issued_not_loaded")
            self.assertFalse(issuance["keymint_loaded"])
            self.assertEqual(binding["keybox_verified"]["result"], "Blocked")
            self.assertEqual(binding["layers"]["file_integrity"]["result"], "Passed")
            self.assertEqual(binding["authorization"]["schema_version"], "aif.keybox-authorization/v2")
            self.assertTrue(binding["authorization"]["signature"]["verified"])
            self.assertEqual(binding["binding"]["identity_manifest_sha256"], hashlib.sha256(identity.read_bytes()).hexdigest())
            self.assertEqual(binding["binding"]["identity_sha256"], load(identity)["identity_sha256"])
            self.assertEqual(authorization["allowed_security_levels"], ["SOFTWARE"])
            self.assertFalse(binding["claims"]["google_root"])
            self.assertFalse(binding["claims"]["oem_root"])
            self.assertFalse(binding["claims"]["hardware_backed"])
            self.assertEqual(os.stat(output / "attestation-private.pem").st_mode & 0o777, 0o600)
            combined_json = "\n".join(
                (output / name).read_text(encoding="utf-8")
                for name in ("authorization.json", "keybox_binding_manifest.json", "issuance_manifest.json")
            )
            self.assertNotIn("BEGIN PRIVATE KEY", combined_json)
            runtime = {
                "schema_version": "aif.keybox-runtime-evidence/v1",
                "binding_manifest_sha256": canonical_sha256(binding),
                "generation": 0,
            }
            with self.assertRaisesRegex(ContractError, "remote append-only CAS"):
                finalize_binding(
                    binding,
                    runtime,
                    repository=ROOT,
                    verifier_receipt_path=root / "not-read-receipt.json",
                    signature_path=root / "not-read-receipt.sig",
                    public_key_path=root / "not-read-public.pem",
                    trusted_public_key_sha256=set(),
                    challenge_index_path=root / "not-written-challenges.json",
                )
            downgraded = json.loads(json.dumps(binding))
            downgraded["authorization"]["schema_version"] = "aif.keybox-authorization/v1"
            self.assertFalse(keybox_promotion_contract_ready(binding))
            self.assertFalse(keybox_promotion_contract_ready(downgraded))
            with self.assertRaisesRegex(ContractError, "already issued"):
                issue_instance_keybox(
                    repository=ROOT,
                    authority_dir=authority_dir,
                    identity_manifest_path=identity,
                    restricted_identity_path=restricted,
                    collision_index_path=collision,
                    issuance_index_path=root / "keybox-issuance-index.json",
                    trusted_ctf_authorities=authority_trust(manifest),
                    profile_id="aif_phone14",
                    instance_id="instance-1",
                    generation=0,
                    output_dir=root / "duplicate-keybox",
                )
            self.assertFalse((root / "duplicate-keybox").exists())

    def test_authority_pin_hardlink_and_certificate_anchor_are_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            authority_dir = root / "authority"
            authority = initialize_authority(
                repository=ROOT,
                authority_dir=authority_dir,
                authority_id="aif-test-lab-v1",
                validity_days=365,
            )
            trusted_spki = authority["files"]["authority_public_key"]["spki_sha256"]
            with self.assertRaisesRegex(ContractError, "frozen attestation trust policy"):
                validate_authority(
                    repository=ROOT,
                    authority_dir=authority_dir,
                    trusted_ctf_authorities={(authority["authority_id"], "f" * 64, authority["files"]["authority_certificate"]["certificate_sha256_fingerprint"])},
                )

    def test_pending_issuance_blocks_retry_after_interrupted_generation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            authority_dir = root / "authority"
            authority = initialize_authority(
                repository=ROOT,
                authority_dir=authority_dir,
                authority_id="aif-test-lab-v1",
                validity_days=365,
            )
            restricted, identity, collision = self._identity(root)
            issuance_index = root / "keybox-issuance-index.json"
            arguments = {
                "repository": ROOT,
                "authority_dir": authority_dir,
                "identity_manifest_path": identity,
                "restricted_identity_path": restricted,
                "collision_index_path": collision,
                "issuance_index_path": issuance_index,
                "trusted_ctf_authorities": authority_trust(authority),
                "profile_id": "aif_phone14",
                "instance_id": "instance-1",
                "generation": 0,
                "output_dir": root / "interrupted",
            }
            with mock.patch(
                "image_factory.ctf_control.ctf_attestation._new_private_directory",
                side_effect=ContractError("simulated interruption after Pending"),
            ):
                with self.assertRaisesRegex(ContractError, "simulated interruption"):
                    issue_instance_keybox(**arguments)
            ledger = load(issuance_index)
            self.assertEqual(next(iter(ledger["records"].values()))["state"], "Pending")
            with self.assertRaisesRegex(ContractError, "pending"):
                issue_instance_keybox(**arguments)

    def test_generation_cannot_advance_during_keybox_issuance(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            authority_dir = root / "authority"
            authority = initialize_authority(
                repository=ROOT,
                authority_dir=authority_dir,
                authority_id="aif-test-lab-v1",
                validity_days=365,
            )
            restricted, identity, collision = self._identity(root)
            pending_reserved = threading.Event()
            allow_issuance_to_finish = threading.Event()
            generation_advanced = threading.Event()
            errors: list[BaseException] = []
            real_reserve = ctf_attestation._reserve_issuance

            def pause_after_pending(**kwargs):
                result = real_reserve(**kwargs)
                if kwargs["binding_sha256"] is None:
                    pending_reserved.set()
                    if not allow_issuance_to_finish.wait(5):
                        raise RuntimeError("test timed out waiting to finish issuance")
                return result

            def issue() -> None:
                try:
                    issue_instance_keybox(
                        repository=ROOT,
                        authority_dir=authority_dir,
                        identity_manifest_path=identity,
                        restricted_identity_path=restricted,
                        collision_index_path=collision,
                        issuance_index_path=root / "keybox-issuance-index.json",
                        trusted_ctf_authorities=authority_trust(authority),
                        profile_id="aif_phone14",
                        instance_id="instance-1",
                        generation=0,
                        output_dir=root / "issued",
                    )
                except BaseException as exc:
                    errors.append(exc)

            def advance_generation() -> None:
                try:
                    self._identity(root, generation=1)
                    generation_advanced.set()
                except BaseException as exc:
                    errors.append(exc)

            with mock.patch.object(
                ctf_attestation, "_reserve_issuance", side_effect=pause_after_pending
            ):
                issuer = threading.Thread(target=issue)
                issuer.start()
                self.assertTrue(pending_reserved.wait(5))
                advancer = threading.Thread(target=advance_generation)
                advancer.start()
                self.assertFalse(generation_advanced.wait(0.2))
                allow_issuance_to_finish.set()
                issuer.join(10)
                advancer.join(10)
            self.assertFalse(issuer.is_alive())
            self.assertFalse(advancer.is_alive())
            self.assertEqual(errors, [])
            self.assertTrue(generation_advanced.is_set())

    def test_v2_binding_records_the_exact_signed_authorization_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            authority_dir = root / "authority"
            authority = initialize_authority(
                repository=ROOT,
                authority_dir=authority_dir,
                authority_id="aif-test-lab-v1",
                validity_days=365,
            )
            second_authority_dir = root / "authority-b"
            initialize_authority(
                repository=ROOT,
                authority_dir=second_authority_dir,
                authority_id="aif-test-lab-b-v1",
                validity_days=365,
            )
            restricted, identity, collision = self._identity(root)
            issued = root / "issued"
            issue_instance_keybox(
                repository=ROOT,
                authority_dir=authority_dir,
                identity_manifest_path=identity,
                restricted_identity_path=restricted,
                collision_index_path=collision,
                issuance_index_path=root / "keybox-issuance-index.json",
                trusted_ctf_authorities=authority_trust(authority),
                profile_id="aif_phone14",
                instance_id="instance-1",
                generation=0,
                output_dir=issued,
            )
            authorization_path = issued / "authorization.json"
            signed_digest = file_sha256(authorization_path)
            real_run = subprocess.run
            mutated = False

            def mutate_live_path_after_snapshot(*args, **kwargs):
                nonlocal mutated
                if not mutated:
                    authorization_path.write_bytes(
                        authorization_path.read_bytes() + b" \n"
                    )
                    shutil.copyfile(
                        second_authority_dir / "authority-public.pem",
                        issued / "authority-public.pem",
                    )
                    mutated = True
                return real_run(*args, **kwargs)

            with mock.patch(
                "image_factory.ctf_control.common.subprocess.run",
                side_effect=mutate_live_path_after_snapshot,
            ):
                rebound = audit_and_bind(
                    repository=ROOT,
                    material_path=issued / "attestation-private.pem",
                    certificate_chain_path=issued / "attestation-chain.pem",
                    authorization_path=authorization_path,
                    authorization_signature_path=issued / "authorization.sig",
                    authorization_public_key_path=issued / "authority-public.pem",
                    trusted_authority_public_key_sha256={file_sha256(issued / "authority-public.pem")},
                    trusted_ctf_authorities=authority_trust(authority),
                    identity_manifest_path=identity,
                    profile_id="aif_phone14",
                    instance_id="instance-1",
                    generation=0,
                    output_path=root / "rebound.json",
                )
            self.assertNotEqual(file_sha256(authorization_path), signed_digest)
            self.assertEqual(rebound["authorization"]["authorization_sha256"], signed_digest)
            self.assertEqual(
                rebound["authorization"]["signature"]["authority_public_key_spki_sha256"],
                authority["files"]["authority_public_key"]["spki_sha256"],
            )

    def test_authority_preflight_checks_remaining_certificate_lifetime(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            authority_dir = root / "authority"
            authority = initialize_authority(
                repository=ROOT,
                authority_dir=authority_dir,
                authority_id="aif-short-lab-v1",
                validity_days=30,
            )
            with self.assertRaisesRegex(ContractError, "expires before"):
                validate_authority(
                    repository=ROOT,
                    authority_dir=authority_dir,
                    trusted_ctf_authorities=authority_trust(authority),
                    minimum_validity_days=31,
                )

    def test_authority_hardlink_and_certificate_anchor_are_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            authority_dir = root / "authority"
            authority = initialize_authority(
                repository=ROOT,
                authority_dir=authority_dir,
                authority_id="aif-test-lab-v1",
                validity_days=365,
            )
            hardlink = root / "authority-private-hardlink.pem"
            os.link(authority_dir / "authority-private.pem", hardlink)
            try:
                with self.assertRaisesRegex(ContractError, "owner-controlled"):
                    validate_authority(
                        repository=ROOT,
                        authority_dir=authority_dir,
                        trusted_ctf_authorities=authority_trust(authority),
                    )
            finally:
                hardlink.unlink()

            restricted, identity, collision = self._identity(root)
            output = root / "issued"
            issue_instance_keybox(
                repository=ROOT,
                authority_dir=authority_dir,
                identity_manifest_path=identity,
                restricted_identity_path=restricted,
                collision_index_path=collision,
                issuance_index_path=root / "keybox-issuance-index.json",
                trusted_ctf_authorities=authority_trust(authority),
                profile_id="aif_phone14",
                instance_id="instance-1",
                generation=0,
                output_dir=output,
            )
            authorization_path = output / "authorization.json"
            authorization = load(authorization_path)
            authorization["authority_certificate_sha256_fingerprint"] = "f" * 64
            authorization_path.write_text(json.dumps(authorization), encoding="utf-8")
            subprocess.run(
                [
                    "openssl", "dgst", "-sha256", "-sign",
                    str(authority_dir / "authority-private.pem"),
                    "-out", str(output / "authorization.sig"), str(authorization_path),
                ],
                check=True, capture_output=True,
            )
            with self.assertRaisesRegex(ContractError, "pinned CTF certificate authority"):
                audit_and_bind(
                    repository=ROOT,
                    material_path=output / "attestation-private.pem",
                    certificate_chain_path=output / "attestation-chain.pem",
                    authorization_path=authorization_path,
                    authorization_signature_path=output / "authorization.sig",
                    authorization_public_key_path=output / "authority-public.pem",
                    trusted_authority_public_key_sha256={file_sha256(output / "authority-public.pem")},
                    trusted_ctf_authorities=authority_trust(authority),
                    identity_manifest_path=identity,
                    profile_id="aif_phone14",
                    instance_id="instance-1",
                    generation=0,
                    output_path=root / "bad-anchor-binding.json",
                )

    def test_issue_rejects_wrong_identity_generation_and_authorization_tamper(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            authority_dir = root / "authority"
            authority = initialize_authority(
                repository=ROOT,
                authority_dir=authority_dir,
                authority_id="aif-test-lab-v1",
                validity_days=365,
            )
            restricted, identity, collision = self._identity(root)
            with self.assertRaisesRegex(ContractError, "generation"):
                issue_instance_keybox(
                    repository=ROOT,
                    authority_dir=authority_dir,
                    identity_manifest_path=identity,
                    restricted_identity_path=restricted,
                    collision_index_path=collision,
                    issuance_index_path=root / "keybox-issuance-index.json",
                    trusted_ctf_authorities=authority_trust(authority),
                    profile_id="aif_phone14",
                    instance_id="instance-1",
                    generation=1,
                    output_dir=root / "rejected",
                )
            output = root / "issued"
            issue_instance_keybox(
                repository=ROOT,
                authority_dir=authority_dir,
                identity_manifest_path=identity,
                restricted_identity_path=restricted,
                collision_index_path=collision,
                issuance_index_path=root / "keybox-issuance-index.json",
                trusted_ctf_authorities=authority_trust(authority),
                profile_id="aif_phone14",
                instance_id="instance-1",
                generation=0,
                output_dir=output,
            )
            authorization_path = output / "authorization.json"
            authorization = load(authorization_path)
            authorization["allowed_profiles"] = ["tampered"]
            authorization_path.write_text(json.dumps(authorization), encoding="utf-8")
            with self.assertRaisesRegex(ContractError, "signed receipt verification failed"):
                audit_and_bind(
                    repository=ROOT,
                    material_path=output / "attestation-private.pem",
                    certificate_chain_path=output / "attestation-chain.pem",
                    authorization_path=authorization_path,
                    authorization_signature_path=output / "authorization.sig",
                    authorization_public_key_path=output / "authority-public.pem",
                    trusted_authority_public_key_sha256={file_sha256(output / "authority-public.pem")},
                    trusted_ctf_authorities=authority_trust(authority),
                    identity_manifest_path=identity,
                    profile_id="aif_phone14",
                    instance_id="instance-1",
                    generation=0,
                    output_path=root / "tampered-binding.json",
                )


class KeyboxTests(unittest.TestCase):
    def test_keybox_four_layers_and_negative_tests(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            key = root / "lab.key"
            chain = root / "chain.pem"
            subprocess.run(
                [
                    "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
                    "-keyout", str(key), "-out", str(chain), "-days", "2",
                    "-subj", "/CN=AIF Authorized CTF Test Root",
                    "-addext", "basicConstraints=critical,CA:TRUE",
                    "-addext", "keyUsage=critical,keyCertSign,digitalSignature",
                ],
                check=True,
                capture_output=True,
            )
            material = key
            public_key = root / "verifier-public.pem"
            public_der = root / "material-public.der"
            subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(public_key)], check=True, capture_output=True)
            subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-outform", "DER", "-out", str(public_der)], check=True, capture_output=True)
            authorization = root / "authorization.json"
            authorization.write_text(
                json.dumps(
                    {
                        "schema_version": "aif.keybox-authorization/v1",
                        "authorization_id": "test-authorization",
                        "issuer": "AIF test",
                        "allowed_environment": "authorized_isolated_ctf",
                        "allowed_profiles": ["aif_phone14"],
                        "allowed_instance_ids": ["instance-1"],
                        "valid_from": "2026-01-01T00:00:00+00:00",
                        "expires_at": "2027-01-01T00:00:00+00:00",
                        "multi_instance_allowed": False,
                        "material_sha256": hashlib.sha256(material.read_bytes()).hexdigest(),
                        "certificate_chain_sha256": hashlib.sha256(chain.read_bytes()).hexdigest(),
                        "material_public_key_sha256": hashlib.sha256(public_der.read_bytes()).hexdigest(),
                        "revoked_certificate_sha256": [],
                        "allowed_security_levels": ["SOFTWARE"],
                        "oem_or_google_trust_claimed": False,
                    }
                ),
                encoding="utf-8",
            )
            binding = audit_and_bind(
                repository=ROOT,
                material_path=material,
                certificate_chain_path=chain,
                authorization_path=authorization,
                profile_id="aif_phone14",
                instance_id="instance-1",
                generation=0,
                output_path=root / "binding.json",
                now=dt.datetime(2026, 9, 4, tzinfo=dt.timezone.utc),
            )
            self.assertEqual(binding["layers"]["file_integrity"]["result"], "Passed")
            self.assertEqual(binding["keybox_verified"]["result"], "Blocked")
            challenge = "a" * 64
            receipt = {
                "schema_version": "aif.keybox-verifier-receipt/v1",
                "binding_manifest_sha256": canonical_sha256(binding),
                "profile_id": "aif_phone14", "instance_id_sha256": canonical_sha256("instance-1"),
                "generation": 0, "issued_at": "2026-09-04T00:00:00+00:00",
                "expires_at": "2026-09-05T00:00:00+00:00",
                "keymint_loaded": {**passed(), "evidence_sha256": "1" * 64},
                "challenge": {
                    **passed(), "evidence_sha256": "2" * 64, "challenge_id": "one-time-challenge-001",
                    "challenge_sha256": challenge, "returned_challenge_sha256": challenge,
                    "replay_protection": True, "device_state_sha256": "3" * 64,
                },
                "remote_verifier": {
                    **passed(), "evidence_sha256": "4" * 64,
                    **{name: "Passed" for name in ("certificate_chain", "security_level", "verified_boot", "revocation")},
                    "security_level_value": "SOFTWARE", "boot_state_sha256": "5" * 64,
                },
                "negative_tests": {
                    name: {**passed(), "evidence_sha256": str(index) * 64}
                    for index, name in enumerate(binding["negative_tests"], start=5)
                },
            }
            receipt_path = root / "receipt.json"
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            signature = root / "receipt.sig"
            subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(key), "-out", str(signature), str(receipt_path)], check=True, capture_output=True)
            runtime = {
                "schema_version": "aif.keybox-runtime-evidence/v1",
                "binding_manifest_sha256": canonical_sha256(binding),
                "generation": 0,
                "verifier_receipt_sha256": hashlib.sha256(receipt_path.read_bytes()).hexdigest(),
            }
            kwargs = {
                "repository": ROOT, "verifier_receipt_path": receipt_path, "signature_path": signature,
                "public_key_path": public_key,
                "trusted_public_key_sha256": {hashlib.sha256(public_key.read_bytes()).hexdigest()},
                "challenge_index_path": root / "challenge-index.json",
                "now": dt.datetime(2026, 9, 4, 12, tzinfo=dt.timezone.utc),
            }
            with self.assertRaisesRegex(ContractError, "promotion contract is not implemented"):
                finalize_binding(binding, runtime, **kwargs)
            receipt["challenge"]["returned_challenge_sha256"] = "b" * 64
            receipt_path.write_text(json.dumps(receipt), encoding="utf-8")
            subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(key), "-out", str(signature), str(receipt_path)], check=True, capture_output=True)
            runtime["verifier_receipt_sha256"] = hashlib.sha256(receipt_path.read_bytes()).hexdigest()
            with self.assertRaisesRegex(ContractError, "promotion contract is not implemented"):
                finalize_binding(binding, runtime, **kwargs)


class ProfileAndAcceptanceTests(unittest.TestCase):
    def test_magiccloud_bundle_and_source_artifact_hashes_are_distinct_bindings(self) -> None:
        binding = {
            "source_lineage_sha256": "a" * 64,
            "signed_partition_set_sha256": "b" * 64,
            "source_artifact_set_sha256": "c" * 64,
            "magiccloud_bundle_sha256": "d" * 64,
        }
        adapter = {
            "schema_version": "aif.magiccloud-adapter-candidate/v1",
            "result": "Passed", "status": "Confirmed", "self_contained": True,
            "manual_adb_repair_required": False,
            "cuttlefish_avb_verdict_inherited": False,
            "source_artifact_manifest_sha256": "e" * 64,
            "source_lineage_sha256": "a" * 64,
            "signed_partition_set_sha256": "b" * 64,
            "bundle_sha256": "d" * 64,
        }
        self.assertTrue(_adapter_binding_ok(
            adapter, {"sha256": "d" * 64}, {"artifact_set_sha256": "c" * 64},
            binding, "e" * 64,
        ))
        self.assertNotEqual(binding["source_artifact_set_sha256"], binding["magiccloud_bundle_sha256"])

    def complete_profile(self, root: Path) -> dict:
        matrix = load(MATRIX)
        document = create_profile_stub(matrix, "aif_phone14")
        observations = {
            "build": {field: "placeholder-replaced-below" for field in REQUIRED_OBSERVATIONS["build"]},
            "partitions": {
                "build_fingerprint": "placeholder-replaced-below",
                "partition_versions": {"system": "14"}, "signatures": {"system": "release"},
                "patch_level": "2026-09-01", "boot_arguments": {"androidboot.verifiedbootstate": "green"},
            },
            "display_gpu": {"resolution": {"width": 1080, "height": 2400}, "dpi": 420, "refresh_rate": 60,
                            "hwc_product": "aif-hwc", "gpu_capabilities": ["gles3"]},
            "telephony": {"sim_state": "READY", "subscription_ids": [1], "default_data_sub_id": 1,
                          "cell_info": [{"registered": True}], "modem_activity": {"sleep_ms": 1},
                          "data_network": "CONNECTED"},
            "sensors": {"sensor_list": [{"name": "accelerometer"}]},
            "camera": {"camera_ids": ["0", "1"], "capabilities": {"0": ["BACKWARD_COMPATIBLE"]}},
            "audio": {"input_devices": ["BUILTIN_MIC"], "output_devices": ["SPEAKER"]},
            "battery_thermal": {"battery": {"status": "CHARGING"}, "thermal_zones": [{"type": "cpu"}]},
            "gnss": {"provider": "gps", "fix_evidence": {"result": "Passed", "status": "Confirmed"}},
            "security": {"keymint": {"version": 3}, "strongbox": {"available": False},
                         "keyguard": {"secure": True}, "biometric": {"declared": False}},
            "packages_webview": {"install_source": "ctf-package-installer", "webview": {"package": "com.android.webview"},
                                 "system_packages": ["android", "com.android.webview"]},
        }
        capture = root / "profile-capture.json"
        capture.write_text(json.dumps({
            "schema_version": "aif.profile-source-capture/v1", "profile_id": "aif_phone14",
            "zero_account_disposable_instance": False, "captured_at": "2026-09-04T00:00:00+00:00",
        }) + "\n", encoding="utf-8")
        document["source"]["capture_path"] = capture.name
        document["source"]["capture_sha256"] = hashlib.sha256(capture.read_bytes()).hexdigest()
        document["system_binary_lineage_sha256"] = "b" * 64
        for name, section in document["sections"].items():
            evidence = root / f"profile-{name}.json"
            evidence.write_text(json.dumps({
                "schema_version": "aif.profile-section-evidence/v1", "section": name,
                "profile_id": "aif_phone14", "captured_at": "2026-09-04T00:00:00+00:00",
                "result": "Passed", "status": "Confirmed",
                "backend": f"aif_{name}" if name in REQUIRED_CAPABILITIES else None,
                "observations": observations[name],
            }) + "\n", encoding="utf-8")
            section.update({
                "result": "Passed", "status": "Confirmed",
                "evidence_path": evidence.name,
                "evidence_sha256": hashlib.sha256(evidence.read_bytes()).hexdigest(),
            })
        document["sections"]["build"]["identity"] = {
            "brand": "AIF", "manufacturer": "AIF Project", "model": "AIF Phone 14",
            "product": "aif_phone14", "device": "aif_phone14", "board": "cutf_cvm",
            "fingerprint": "aif/aif_phone14/aif_phone14:14/r45/release:user/release-keys",
        }
        document["sections"]["partitions"]["build_fingerprint"] = document["sections"]["build"]["identity"]["fingerprint"]
        for name in ("build", "partitions"):
            evidence_path = root / document["sections"][name]["evidence_path"]
            evidence_doc = json.loads(evidence_path.read_text(encoding="utf-8"))
            if name == "build":
                evidence_doc["observations"].update(document["sections"]["build"]["identity"])
            else:
                evidence_doc["observations"]["build_fingerprint"] = document["sections"]["partitions"]["build_fingerprint"]
            evidence_path.write_text(json.dumps(evidence_doc) + "\n", encoding="utf-8")
            document["sections"][name]["evidence_sha256"] = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
        document["capability_declarations"] = [
            {"name": name, "declared": True, "backend": f"aif_{name}", "runtime_result": "Passed", "runtime_status": "Confirmed"}
            for name in REQUIRED_CAPABILITIES
        ]
        document["cross_layer_consistency"] = passed()
        document["profile_eligible"] = True
        return document

    def test_profile_requires_every_cross_layer_section(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            profile = self.complete_profile(root)
            self.assertEqual(validate_complete_profile(profile, evidence_root=root)["result"], "Passed")
            profile["sections"]["gnss"]["result"] = "NotRun"
            self.assertEqual(validate_complete_profile(profile, evidence_root=root)["result"], "Failed")

    def test_profile_rejects_placeholder_observations(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            profile = self.complete_profile(root)
            evidence_path = root / profile["sections"]["telephony"]["evidence_path"]
            evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
            evidence["observations"] = {
                field: "observed" for field in REQUIRED_OBSERVATIONS["telephony"]
            }
            evidence_path.write_text(json.dumps(evidence) + "\n", encoding="utf-8")
            profile["sections"]["telephony"]["evidence_sha256"] = hashlib.sha256(evidence_path.read_bytes()).hexdigest()
            result = validate_complete_profile(profile, evidence_root=root)
            self.assertEqual(result["result"], "Failed")
            self.assertIn("section_evidence_contract_mismatch:telephony", result["issues"])

    def test_hand_filled_acceptance_verdicts_are_rejected(self) -> None:
        bundle = {
            "schema_version": "aif.ctf-acceptance-input/v1",
            "artifact": {"formal_artifact_ready": passed()},
            "identity": {"runtime_consistency": passed()},
            "keybox": {"keybox_verified": passed()},
            "profile": {}, "runtime": {"targets": {}}, "lifecycle": {}, "xhs": {},
        }
        with self.assertRaises(ContractError):
            evaluate_acceptance(bundle)

    def test_xhs_future_24h_receipt_cannot_pass_early(self) -> None:
        common = {
            "profile_id": "aif_phone14", "instance_id_sha256": "1" * 64, "generation": 0,
            "identity_sha256": "2" * 64, "keybox_binding_sha256": "3" * 64,
            "source_lineage_sha256": "4" * 64, "signed_partition_set_sha256": "5" * 64,
            "source_artifact_set_sha256": "6" * 64, "magiccloud_bundle_sha256": "f" * 64,
            "magiccloud_host_fingerprint_sha256": "7" * 64,
            "magiccloud_slot": 1,
        }
        version_bindings = {}
        records = []
        for offset, (name, code) in enumerate((("9.33.4", 9334801), ("9.43.1", 9431801)), start=8):
            version = {
                "account_sha256": str(offset) * 64, "userdata_lineage_sha256": ("a" if offset == 8 else "b") * 64,
                "xhs_session_sha256": ("c" if offset == 8 else "d") * 64, "install_apk_sha256": "a" * 64,
                "comment_action_id_sha256": "b" * 64, "publish_action_id_sha256": "c" * 64,
            }
            version_bindings[name] = version
            def ev(at: str) -> dict:
                return {**passed(), "evidence_sha256": "d" * 64, "observed_at": at}
            records.append({
                "version_name": name, "version_code": code, "fresh_userdata": True,
                "independent_ctf_account": True, "single_comment_submission": True,
                "single_publish_submission": True, "readonly_rechecks": ["immediate", "2h", "24h"],
                "binding": {**common, **version}, "response_field_allowlist": ["status"],
                "preflight_evidence": ev("2026-09-04T00:00:00+00:00"),
                "login_evidence": ev("2026-09-04T00:10:00+00:00"),
                "business_normal": ev("2026-09-04T00:20:00+00:00"),
                "comment_proven": ev("2026-09-04T00:30:00+00:00"),
                "other_account_visible": ev("2026-09-04T00:40:00+00:00"),
                "publish_proven": ev("2026-09-04T01:00:00+00:00"),
                "detail_or_link_sha256": "e" * 64,
                "recheck_evidence": {
                    "immediate": ev("2026-09-04T01:05:00+00:00"),
                    "2h": ev("2026-09-04T03:00:00+00:00"),
                    "24h": ev("2026-09-05T01:00:00+00:00"),
                },
            })
        binding = {**common, "xhs_versions": version_bindings}
        xhs = {"schema_version": "aif.xhs-business-evidence/v1", "versions": records, "evidence_policy": {
            "pcap_is_metadata_only": True, "repeat_submission_for_recheck_allowed": False,
            "diagnostic_image_business_proof_allowed": False,
        }}
        _, _, publish = _xhs_gate(
            xhs, binding, now=dt.datetime(2026, 9, 4, 4, tzinfo=dt.timezone.utc),
            index_issued_at=dt.datetime(2026, 9, 5, 2, tzinfo=dt.timezone.utc),
            evidence_root=Path("/tmp"),
        )
        self.assertEqual(publish["result"], "Failed")

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL is required")
    def test_acceptance_index_requires_trusted_signature_and_exact_hashes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            key, public = root / "key.pem", root / "public.pem"
            subprocess.run(["openssl", "genrsa", "-out", str(key), "2048"], check=True, capture_output=True)
            subprocess.run(["openssl", "pkey", "-in", str(key), "-pubout", "-out", str(public)], check=True, capture_output=True)
            names = {
                "artifact_independent", "artifact_magiccloud", "identity", "keybox", "profile",
                "keybox_verifier_receipt", "keybox_verifier_signature", "keybox_verifier_public_key",
                "identity_runtime_verification", "runtime", "lifecycle", "xhs", "slot_gate",
                "magiccloud_adapter_candidate", "magiccloud_adapter_bundle", "deployment_request",
                "magiccloud_pre_inventory", "magiccloud_pre_inventory_signature",
                "magiccloud_post_inventory", "magiccloud_post_inventory_signature",
                "magiccloud_inventory_public_key", "deployment_receipt",
                "deployment_receipt_signature", "deployment_receipt_public_key",
            }
            refs = {}
            for name in names:
                path = root / f"{name}.json"
                path.write_text("{}\n", encoding="utf-8")
                refs[name] = {"path": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
            index = root / "index.json"
            index.write_text(json.dumps({
                "schema_version": "aif.ctf-evidence-index/v1",
                "issued_at": "2026-09-04T00:00:00+00:00", "expires_at": "2026-09-05T00:00:00+00:00",
                "binding": {}, "files": refs,
            }), encoding="utf-8")
            signature = root / "index.sig"
            subprocess.run(["openssl", "dgst", "-sha256", "-sign", str(key), "-out", str(signature), str(index)], check=True, capture_output=True)
            bundle = {"schema_version": "aif.ctf-acceptance-input/v2", "signed_evidence_index": {
                "path": index.name, "sha256": hashlib.sha256(index.read_bytes()).hexdigest(),
                "signature_path": signature.name, "public_key_path": public.name,
            }}
            trusted = {hashlib.sha256(public.read_bytes()).hexdigest()}
            now = dt.datetime(2026, 9, 4, 12, tzinfo=dt.timezone.utc)
            with self.assertRaisesRegex(ContractError, "binding is incomplete"):
                evaluate_acceptance(bundle, evidence_root=root, trusted_public_key_sha256=trusted, now=now)
            (root / "runtime.json").unlink()
            (root / "runtime.json").symlink_to(root / "artifact_independent.json")
            with self.assertRaisesRegex(ContractError, "cannot contain symlinks"):
                evaluate_acceptance(bundle, evidence_root=root, trusted_public_key_sha256=trusted, now=now)
            (root / "runtime.json").unlink()
            (root / "runtime.json").write_text('{"tampered":true}\n', encoding="utf-8")
            with self.assertRaisesRegex(ContractError, "digest mismatch"):
                evaluate_acceptance(bundle, evidence_root=root, trusted_public_key_sha256=trusted, now=now)


class PreflightAndSlotTests(unittest.TestCase):
    def test_magiccloud_bundle_rejects_header_only_fake_elf(self) -> None:
        fake = bytearray(120)
        fake[:7] = b"\x7fELF\x02\x01\x01"
        fake[18:20] = (183).to_bytes(2, "little")
        with self.assertRaises(BundleError):
            _elf_machine_bytes(bytes(fake), "fake")

    def test_magiccloud_adapter_bundle_is_self_contained_and_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            runtime = root / "runtime"
            for relative in ("bin/adb", "bin/aif-control-api", "init/aif-control-api.rc", "init/aif-identity.rc"):
                path = runtime / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(relative + "\n", encoding="utf-8")
            elf = bytearray(120)
            elf[:7] = b"\x7fELF\x02\x01\x01"
            struct.pack_into("<HHI", elf, 16, 3, 183, 1)
            struct.pack_into("<Q", elf, 32, 64)
            struct.pack_into("<HHH", elf, 52, 64, 56, 1)
            struct.pack_into("<II", elf, 64, 1, 5)
            struct.pack_into("<Q", elf, 72, 0)
            struct.pack_into("<Q", elf, 96, len(elf))
            elf[18:20] = (183).to_bytes(2, "little")
            (runtime / "bin/adb").write_bytes(elf)
            (runtime / "bin/aif-control-api").write_bytes(elf)
            (runtime / "bin/adb").chmod(0o755)
            (runtime / "bin/aif-control-api").chmod(0o755)
            (runtime / "init/aif-control-api.rc").write_text("service aif-control-api /bin/aif-control-api\n", encoding="utf-8")
            (runtime / "init/aif-identity.rc").write_text("service aif-identity /bin/aif-identity\n", encoding="utf-8")
            (runtime / "oci-layout").write_text('{"imageLayoutVersion":"1.0.0"}\n', encoding="utf-8")
            blob_root = runtime / "blobs/sha256"
            blob_root.mkdir(parents=True)
            layer_temp = root / "layer.tar"
            jar = io.BytesIO()
            with zipfile.ZipFile(jar, "w") as archive:
                archive.writestr("classes.dex", b"dex\n035\0fixture")
            layer_payloads = {
                "system/framework/framework.jar": jar.getvalue(),
                "vendor/bin/hw/android.hardware.radio-service.aif": bytes(elf),
                "vendor/bin/hw/android.hardware.security.keymint-service.aif": bytes(elf),
                "system/etc/init/aif-startup.rc": b"service aif-startup /system/bin/aif-startup\n",
            }
            with tarfile.open(layer_temp, "w") as archive:
                for name, payload in layer_payloads.items():
                    info = tarfile.TarInfo(name)
                    info.size = len(payload)
                    archive.addfile(info, io.BytesIO(payload))
            layer_digest = hashlib.sha256(layer_temp.read_bytes()).hexdigest()
            layer_path = blob_root / layer_digest
            layer_path.write_bytes(layer_temp.read_bytes())
            config_payload = json.dumps({
                "architecture": "arm64", "os": "linux", "config": {"Labels": {
                    "com.aif.android.framework": "true", "com.aif.radio.standard_chain": "true",
                    "com.aif.keybox.instance_injection": "true", "com.aif.startup.self_contained": "true",
                }},
            }).encode()
            config_digest = hashlib.sha256(config_payload).hexdigest()
            (blob_root / config_digest).write_bytes(config_payload)
            manifest_payload = json.dumps({
                "schemaVersion": 2,
                "config": {"mediaType": "application/vnd.oci.image.config.v1+json", "digest": f"sha256:{config_digest}", "size": len(config_payload)},
                "layers": [{"mediaType": "application/vnd.oci.image.layer.v1.tar", "digest": f"sha256:{layer_digest}", "size": layer_path.stat().st_size}],
            }).encode()
            manifest_digest = hashlib.sha256(manifest_payload).hexdigest()
            (blob_root / manifest_digest).write_bytes(manifest_payload)
            (runtime / "index.json").write_text(json.dumps({
                "schemaVersion": 2,
                "manifests": [{"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": f"sha256:{manifest_digest}", "size": len(manifest_payload), "platform": {"architecture": "arm64", "os": "linux"}}],
            }) + "\n", encoding="utf-8")
            contract = runtime / "contract/runtime.json"
            contract.parent.mkdir(parents=True)
            contract.write_bytes((ROOT / "magiccloud_adapter/contract/aif_phone14_ctf_runtime.v1.json").read_bytes())
            artifact = root / "artifact.json"
            artifact.write_text(json.dumps({
                "schema_version": "aif.artifact-manifest/v1", "runtime_target": "magiccloud_v3",
                "variant": "formal", "formal_artifact_ready": passed(),
                "source_lineage_sha256": "a" * 64, "signed_partition_set_sha256": "b" * 64,
            }), encoding="utf-8")
            first = build_bundle(runtime_root=runtime, artifact_manifest_path=artifact, output_tar=root / "one.tar.gz", output_manifest=root / "one.json")
            second = build_bundle(runtime_root=runtime, artifact_manifest_path=artifact, output_tar=root / "two.tar.gz", output_manifest=root / "two.json")
            self.assertTrue(first["self_contained"])
            self.assertEqual(first["bundle_sha256"], second["bundle_sha256"])

    def test_default_build_preflight_is_blocked(self) -> None:
        document = load(CONTROL / "config/build_preconditions.v1.json")
        result = evaluate_build_preconditions(document, ROOT)
        self.assertEqual(result["result"], "Blocked")
        self.assertFalse(result["build_may_start"])
        document["required_receipts"] = {}
        document["build_authorization"] = {
            "schema_version": "aif.ctf-one-shot-build-authorization/v1",
            "approved": True,
            "source_revision": "android-14.0.0_r45",
            "build_nonce": "cannot-bypass-receipts",
            "signature_verified": True,
        }
        bypass = evaluate_build_preconditions(document, ROOT)
        self.assertEqual(bypass["result"], "Blocked")
        self.assertFalse(bypass["build_may_start"])

    def test_slot_gate_rejects_the_legacy_unsigned_inventory_api(self) -> None:
        inventory = {
            "schema_version": "aif.magiccloud-slot-inventory/v1",
            "host": "192.0.2.10",
            "host_fingerprint_sha256": "a" * 64,
            "inventory_revision": "etag-1", "server_signature_verified": True,
            "captured_at": "2026-09-04T00:00:00+00:00",
            "read_only_capture": True,
            "slots": [
                {"slot": number, "occupied": True, "running": True, "historical_resource_count": 1}
                for number in range(1, 6)
            ],
        }
        with self.assertRaises(SlotGateError):
            evaluate_slot_inventory(inventory)  # type: ignore[misc]

    def test_artifact_manifest_rejects_legacy_unsigned_self_reports(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact_dir = root / "artifacts"
            artifact_dir.mkdir()
            for name in REQUIRED_ARTIFACTS:
                (artifact_dir / name).write_bytes((name + "\n").encode())
            (artifact_dir / "signing_manifest.json").write_text(
                json.dumps(
                    {
                        "schema_version": "aif.release-signing-manifest/v1",
                        "profile": "aif_phone14_ctf_release_v1",
                        "result": "Passed", "status": "Confirmed",
                        "default_aosp_test_keys_absent": True,
                        "signed_target_files_sha256": hashlib.sha256(("signed_target_files.zip\n").encode()).hexdigest(),
                        "public_certificates": [{"key_id": "test", "certificate_sha256": "a" * 64}],
                        "artifacts": {
                            name: hashlib.sha256((name + "\n").encode()).hexdigest()
                            for name in REQUIRED_ARTIFACTS if name.endswith(".img") and name != "userdata.img"
                        },
                    }
                ),
                encoding="utf-8",
            )
            receipt = root / "build.json"
            receipt.write_text(
                json.dumps(
                    {
                        "schema_version": "aif.ctf-formal-build-receipt/v1",
                        "result": "Passed", "status": "Confirmed",
                        "source_revision": "android-14.0.0_r45",
                        "source_lineage_sha256": "e" * 64,
                        "avb": {"positive_boot": "Passed", "tamper_negative": "Passed"},
                        "forbidden_payload_scan": {
                            "xiaohongshu_absent": True, "account_data_absent": True,
                            "gms_absent": True, "debug_or_hook_components_absent": True,
                        },
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ContractError):
                create_artifact_manifest(
                    artifact_dir=artifact_dir,
                    build_receipt_path=receipt,
                    output_path=root / "manifest.json",
                    runtime_target="independent_arm64_kvm",
                    variant="formal",
                )

    def test_history_ledger_uses_only_four_status_classes(self) -> None:
        ledger = load(CONTROL / "config/history_ledger.v1.json")
        allowed = set(ledger["classification_policy"])
        self.assertEqual(
            allowed,
            {"publish-proven", "business-normal", "engineering-candidate", "failed/unknown"},
        )
        self.assertTrue(all(item["classification"] in allowed for item in ledger["samples"]))


if __name__ == "__main__":
    unittest.main()
