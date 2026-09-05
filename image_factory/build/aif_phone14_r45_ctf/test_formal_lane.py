#!/usr/bin/env python3
"""Static and fixture tests for the r45 formal CNB lane."""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import os
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from image_factory.build.aif_phone14_r45_ctf.claim_build_context import claim_context
from image_factory.build.aif_phone14_r45_ctf.compile_ctf_instance import (
    _commit_deployment_output,
    _reserve_deployment_output,
    compile_instance,
)
from image_factory.build.aif_phone14_r45_ctf.finalize_build_evidence import (
    _scan_target_files,
    finalize,
)
from image_factory.build.aif_phone14_r45_ctf.lane_common import MANIFEST_COMMIT
from image_factory.build.aif_phone14_r45_ctf.produce_arm64_host_package_receipt import produce_receipt
from image_factory.build.aif_phone14_r45_ctf.sign_and_collect import (
    IMAGE_NAMES,
    _extract_images,
    verify_release_signing_inputs,
)
from image_factory.build.aif_phone14_r45_ctf.sync_source import SYNC_JOBS, sync_source
from image_factory.build.aif_phone14_r45_ctf.verify_arm64_host_package import (
    verify_host_package_input,
    verify_host_package_input_early,
)
from image_factory.build.aif_phone14.collect_cnb_build_outputs import host_package_architecture
from image_factory.ctf_control.artifact import BUILD_RECEIPT_NAMES, REQUIRED_ARTIFACTS
from image_factory.ctf_control.common import (
    ContractError,
    canonical_sha256,
    file_sha256,
    verify_signed_json_receipt_with_digests,
)
from image_factory.ctf_control.ctf_attestation import initialize_authority


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CONTRACT = HERE / "build_contract.json"
PIPELINE = ROOT / ".cnb/aif_r45_ctf_build.yml"


def _context(path: Path, build_id: str) -> dict:
    payload = {
        "schema_version": "aif.r45-cnb-build-context/v1",
        "source_revision": "android-14.0.0_r45",
        "contract_sha256": file_sha256(CONTRACT),
        "pipeline_sha256": file_sha256(PIPELINE),
        "pipeline_commit": "a" * 40,
        "repository_slug": "owner/project",
        "build_id": build_id,
        "request_id": "request-12345678",
        "shared_preflight_sha256": "b" * 64,
        "build_context_sha256": "c" * 64,
        "receipt_set_sha256": "d" * 64,
        "authorization_sha256": "e" * 64,
        "nonce_sha256": "f" * 64,
        "result": "Passed",
        "status": "Confirmed",
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return payload


def _verified_prerequisite_fields() -> tuple[dict[str, dict[str, str]], dict[str, dict], str]:
    prerequisites: dict[str, dict[str, str]] = {}
    checks: dict[str, dict] = {}
    for capability in sorted(BUILD_RECEIPT_NAMES):
        record = {
            field: hashlib.sha256(f"{capability}:{field}".encode()).hexdigest()
            for field in (
                "payload_sha256", "signer_public_key_sha256",
                "host_fingerprint_sha256", "evidence_sha256",
            )
        }
        prerequisites[capability] = {
            "role": "prerequisite_receipt", "capability": capability, **record,
        }
        checks[capability] = {
            "result": "Passed", "status": "Confirmed", "signed_evidence": record,
        }
    return prerequisites, checks, canonical_sha256({
        name: checks[name]["signed_evidence"] for name in sorted(checks)
    })


def _elf(machine: int) -> bytes:
    payload = bytearray(64)
    payload[:4] = b"\x7fELF"
    payload[4:7] = b"\x02\x01\x01"
    payload[18:20] = machine.to_bytes(2, "little")
    return bytes(payload)


def _host_package(path: Path, machine: int = 183, *, extra_machines: tuple[int, ...] = ()) -> None:
    with tarfile.open(path, "w:gz") as archive:
        entries = [("bin/cvd", machine), *(
            (f"bin/executable-helper-{index}", extra_machine)
            for index, extra_machine in enumerate(extra_machines)
        )]
        for name, entry_machine in entries:
            payload = _elf(entry_machine)
            info = tarfile.TarInfo(name)
            info.mode = 0o755
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))


def _producer_keys(root: Path) -> tuple[Path, Path]:
    private = root / "producer.pem"
    public = root / "producer.pub.pem"
    subprocess.run(["openssl", "genrsa", "-out", str(private), "2048"], check=True, capture_output=True)
    os.chmod(private, 0o600)
    subprocess.run(
        ["openssl", "pkey", "-in", str(private), "-pubout", "-out", str(public)],
        check=True, capture_output=True,
    )
    return private, public


class FormalLaneTests(unittest.TestCase):
    def test_signed_receipt_uses_one_frozen_snapshot_for_verify_and_parse(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            private, public = _producer_keys(root)
            receipt = root / "receipt.json"
            original = {"schema_version": "aif.test-receipt/v1", "value": "signed"}
            original_bytes = json.dumps(original).encode("utf-8")
            receipt.write_bytes(original_bytes)
            signature = root / "receipt.sig"
            subprocess.run(
                [
                    "openssl", "dgst", "-sha256", "-sign", str(private),
                    "-out", str(signature), str(receipt),
                ],
                check=True,
                capture_output=True,
            )
            real_run = subprocess.run

            def replace_original_after_snapshot(*args, **kwargs):
                receipt.write_text('{"value":"replaced"}', encoding="utf-8")
                return real_run(*args, **kwargs)

            with mock.patch(
                "image_factory.ctf_control.common.subprocess.run",
                side_effect=replace_original_after_snapshot,
            ):
                parsed, digests = verify_signed_json_receipt_with_digests(
                    receipt_path=receipt,
                    signature_path=signature,
                    public_key_path=public,
                    trusted_public_key_sha256={file_sha256(public)},
                )
            self.assertEqual(parsed, original)
            self.assertEqual(
                digests["receipt_sha256"], hashlib.sha256(original_bytes).hexdigest()
            )

    def test_instance_output_is_reserved_before_state_changes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "deployment.json"
            output.write_text("occupied", encoding="utf-8")
            with self.assertRaisesRegex(ContractError, "already exists"):
                _reserve_deployment_output(output)

            reserved = Path(temporary) / "reserved.json"
            _reserve_deployment_output(reserved)
            with self.assertRaisesRegex(ContractError, "already exists"):
                _reserve_deployment_output(reserved)

    def test_failed_commit_never_exposes_partial_deployment_json(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "deployment.json"
            reservation = _reserve_deployment_output(output)
            real_write = os.write
            calls = 0

            def interrupt_after_partial_write(descriptor, payload):
                nonlocal calls
                calls += 1
                if calls == 1:
                    return real_write(descriptor, payload[:8])
                raise OSError("simulated interrupted storage write")

            with mock.patch(
                "image_factory.build.aif_phone14_r45_ctf.compile_ctf_instance.os.write",
                side_effect=interrupt_after_partial_write,
            ):
                with self.assertRaisesRegex(OSError, "simulated interrupted"):
                    _commit_deployment_output(output, {"result": "Passed"}, reservation)
            self.assertEqual(output.read_bytes(), b"")
            self.assertEqual(list(output.parent.glob(f".{output.name}.*.tmp")), [])

    def test_instance_compiler_binds_project_ctf_keybox_without_runtime_claim(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact_path = root / "artifact.json"
            files = {
                name: {"sha256": hashlib.sha256(name.encode()).hexdigest(), "size": 4096}
                for name in REQUIRED_ARTIFACTS
            }
            signed_images = {
                name: files[name]["sha256"]
                for name in sorted(REQUIRED_ARTIFACTS)
                if name.endswith(".img") and name != "userdata.img"
            }
            artifact_path.write_text(
                json.dumps(
                    {
                        "schema_version": "aif.artifact-manifest/v1",
                        "source_revision": "android-14.0.0_r45",
                        "product": "AIF Phone 14",
                        "variant": "formal",
                        "runtime_target": "independent_arm64_kvm",
                        "build_contract_sha256": file_sha256(CONTRACT),
                        "build_context_sha256": "0" * 64,
                        "formal_artifact_ready": {"result": "Passed", "status": "Confirmed"},
                        "signing_gate": {"result": "Passed", "status": "Confirmed"},
                        "avb_gate": {"result": "Passed", "status": "Confirmed"},
                        "forbidden_payload_gate": {"result": "Passed", "status": "Confirmed"},
                        "files": files,
                        "artifact_set_sha256": canonical_sha256(files),
                        "source_lineage_sha256": "2" * 64,
                        "signed_partition_set_sha256": canonical_sha256(signed_images),
                        "claims": {
                            "oem_certification": False,
                            "gsma_assignment": False,
                            "google_certification": False,
                            "carrier_certification": False,
                        },
                    }
                ),
                encoding="utf-8",
            )
            signer_private, signer_public = _producer_keys(root)
            artifact_signature = root / "artifact.sig"
            subprocess.run(
                ["openssl", "dgst", "-sha256", "-sign", str(signer_private), "-out", str(artifact_signature), str(artifact_path)],
                check=True, capture_output=True,
            )
            authority = root / "authority"
            authority_manifest = initialize_authority(
                repository=ROOT,
                authority_dir=authority,
                authority_id="aif-test-lab-v1",
                validity_days=365,
            )
            collision_index = root / "sealed/identity-collision-index.json"
            issuance_index = root / "sealed/keybox-issuance-index.json"
            with mock.patch.dict(
                compile_instance.__globals__, {
                    "GLOBAL_COLLISION_INDEX": collision_index.resolve(),
                    "GLOBAL_KEYBOX_ISSUANCE_INDEX": issuance_index.resolve(),
                }
            ):
                deployment = compile_instance(
                    artifact_manifest_path=artifact_path,
                    artifact_manifest_signature_path=artifact_signature,
                    artifact_manifest_public_key_path=signer_public,
                    trusted_artifact_public_key_sha256={file_sha256(signer_public)},
                    profile_id="aif_phone14",
                    instance_id="ctf-instance-001",
                    generation=0,
                    collision_index_path=collision_index,
                    restricted_identity_path=root / "instance/identity.json",
                    public_identity_manifest_path=root / "instance/identity-manifest.json",
                    attestation_authority_dir=authority,
                    trusted_ctf_authorities={(
                        authority_manifest["authority_id"],
                        authority_manifest["files"]["authority_public_key"]["spki_sha256"],
                        authority_manifest["files"]["authority_certificate"]["certificate_sha256_fingerprint"],
                    )},
                    keybox_output_dir=root / "instance/keybox",
                    keybox_issuance_index_path=issuance_index,
                    keybox_validity_days=30,
                    output_path=root / "instance/deployment.json",
                )
            self.assertEqual(deployment["keybox"]["provisioning_state"], "material_issued_not_loaded")
            self.assertEqual(deployment["keybox"]["security_level"], "SOFTWARE")
            self.assertFalse(deployment["keybox"]["keymint_loaded"])
            self.assertEqual(deployment["keybox"]["keybox_verified"], "Blocked")
            self.assertEqual(
                deployment["identity_manifest_sha256"],
                deployment["keybox"]["identity_manifest_sha256"],
            )
            self.assertEqual(
                deployment["keybox"]["binding_manifest_sha256"],
                canonical_sha256(json.loads((root / "instance/keybox/keybox_binding_manifest.json").read_text())),
            )
            self.assertEqual(deployment["artifact"]["signer_public_key_sha256"], file_sha256(signer_public))

    def test_instance_compiler_rejects_unsigned_minimal_artifact_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            artifact_path = root / "artifact.json"
            artifact_path.write_text(
                json.dumps(
                    {
                        "schema_version": "aif.artifact-manifest/v1",
                        "source_revision": "android-14.0.0_r45",
                        "product": "AIF Phone 14",
                        "variant": "formal",
                        "formal_artifact_ready": {"result": "Passed", "status": "Confirmed"},
                    }
                ),
                encoding="utf-8",
            )
            signer_private, signer_public = _producer_keys(root)
            signature = root / "artifact.sig"
            signature.write_bytes(b"not-a-signature")
            with self.assertRaisesRegex(ContractError, "signed receipt verification failed"):
                compile_instance(
                    artifact_manifest_path=artifact_path,
                    artifact_manifest_signature_path=signature,
                    artifact_manifest_public_key_path=signer_public,
                    trusted_artifact_public_key_sha256={file_sha256(signer_public)},
                    profile_id="aif_phone14",
                    instance_id="ctf-instance-001",
                    generation=0,
                    collision_index_path=(root / "collision.json").resolve(),
                    restricted_identity_path=root / "identity.json",
                    public_identity_manifest_path=root / "identity-manifest.json",
                    attestation_authority_dir=root / "authority",
                    trusted_ctf_authorities={("test", "4" * 64, "5" * 64)},
                    keybox_output_dir=root / "keybox",
                    keybox_issuance_index_path=(root / "issuance.json").resolve(),
                    keybox_validity_days=30,
                    output_path=root / "deployment.json",
                )

    def test_pipeline_is_independent_r45_and_never_allows_incomplete(self) -> None:
        text = PIPELINE.read_text(encoding="utf-8")
        root_pipeline = (ROOT / ".cnb.yml").read_text(encoding="utf-8")
        web_trigger = (ROOT / ".cnb/web_trigger.yml").read_text(encoding="utf-8")
        lane_contract = json.loads((HERE / "cnb_node_contract.json").read_text())
        self.assertIn("api_trigger_aif_phone14_r45_formal_build", text)
        self.assertIn("android-14.0.0_r45", text)
        self.assertIn("--consume-authorization", text)
        self.assertIn("--preconditions /aif-authorization/authorized-preconditions.json", text)
        self.assertIn("--trust-policy /aif-authorization/build-evidence-trust.json", text)
        self.assertIn("--authorization-ledger \"${ledger}\"", text)
        self.assertIn("AIF_ARM64_HOST_PACKAGE_INPUT_ID", text)
        self.assertIn("arm64_host_package_trust.v1.json", text)
        self.assertIn("--arm64-host-package-early-verification", text)
        self.assertIn("--arm64-host-package-post-sync-verification", text)
        self.assertIn("--release-signing-input-verification", text)
        self.assertIn("docker import --platform=linux/arm64", text)
        self.assertIn("verify_oci.py", text)
        self.assertNotIn("--allow-incomplete", text)
        self.assertNotIn("android-platform-14.0.0_r28", text)
        self.assertNotIn("web_trigger", text)
        self.assertNotIn("push:", text)
        self.assertNotIn("cron:", text)
        for ordinary_entrypoint in (root_pipeline, web_trigger):
            self.assertNotIn("api_trigger_aif_phone14_r45_formal_build", ordinary_entrypoint)
            self.assertNotIn("aif_r45_ctf_build.yml", ordinary_entrypoint)
        self.assertTrue(lane_contract["safety"]["explicit_trigger_only"])
        self.assertTrue(lane_contract["safety"]["automatic_push_disabled"])

        early_gate = text.index("verify_arm64_host_package.py")
        reserve = text.index("build_reservation.py reserve")
        consume = text.index("--consume-authorization")
        self.assertLess(early_gate, reserve)
        self.assertLess(early_gate, consume)
        signing_inputs = text.index("verify_release_signing_inputs.py")
        source_sync = text.index("sync_source.py")
        post_sync = text.index("Verify post-sync ARM64 host package lineage")
        compilation = text.index("Build Android 14 r45 user target-files")
        self.assertLess(signing_inputs, source_sync)
        self.assertLess(source_sync, post_sync)
        self.assertLess(post_sync, compilation)

    def test_default_arm64_host_package_trust_is_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            context = root / "context.json"
            _context(context, "cnb-build-123")
            repo_manifest = root / "repo_manifest.xml"
            repo_manifest.write_text("<manifest/>\n", encoding="utf-8")
            with self.assertRaisesRegex(ContractError, "independent ARM64 producer remains required"):
                verify_host_package_input(
                    input_root=root, input_id="producer-12345678",
                    trust_policy_path=HERE / "arm64_host_package_trust.v1.json",
                    repo_manifest_path=repo_manifest, context_path=context,
                    contract_path=CONTRACT, build_id="cnb-build-123",
                )

    def test_host_package_receipt_can_precede_consumer_and_allow_x86_cross_builder(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "producer-host-package.tar.gz"
            _host_package(package)
            repo_manifest = root / "repo_manifest.xml"
            repo_manifest.write_text("<manifest/>\n", encoding="utf-8")
            private, public = _producer_keys(root)
            input_id = "producer-12345678"
            issued = dt.datetime(2026, 9, 5, 1, 0, tzinfo=dt.timezone.utc)
            receipt = produce_receipt(
                host_package=package,
                repo_manifest=repo_manifest,
                contract_path=CONTRACT,
                pipeline_commit="a" * 40,
                producer_build_id="producer-build-123",
                producer_runner_id="cnb-amd64-builder-1",
                producer_architecture="x86_64",
                private_key=private,
                public_key=public,
                output_dir=root / input_id,
                now=issued,
            )
            self.assertNotIn("build_id", receipt)
            self.assertNotIn("build_context_sha256", receipt)
            self.assertEqual(receipt["producer"]["build_id"], "producer-build-123")
            self.assertEqual(receipt["producer"]["runner_architecture"], "x86_64")
            self.assertEqual(
                receipt["expires_at"],
                (issued + dt.timedelta(hours=48)).isoformat().replace("+00:00", "Z"),
            )

            trust = root / "trust.json"
            trust.write_text(json.dumps({
                "schema_version": "aif.r45-arm64-host-package-trust/v1",
                "producer_public_key_sha256": [file_sha256(root / input_id / "host_package_receipt.pub.pem")],
            }), encoding="utf-8")
            context = root / "consumer-context.json"
            _context(context, "consumer-build-456")
            early_package, early_report = verify_host_package_input_early(
                input_root=root,
                input_id=input_id,
                trust_policy_path=trust,
                contract_path=CONTRACT,
                pipeline_commit="a" * 40,
                now=issued + dt.timedelta(hours=1),
            )
            self.assertEqual(early_package.name, "cvd-host_package.tar.gz")
            self.assertEqual(
                early_report["schema_version"],
                "aif.r45-arm64-host-package-input-verification/v2",
            )
            self.assertEqual(early_report["verification_phase"], "early")
            self.assertFalse(early_report["repo_manifest_verified"])
            self.assertEqual(early_report["minimum_remaining_seconds"], 24 * 60 * 60)
            self.assertEqual(early_report["remaining_validity_seconds"], 47 * 60 * 60)

            verified_package, report = verify_host_package_input(
                input_root=root,
                input_id=input_id,
                trust_policy_path=trust,
                repo_manifest_path=repo_manifest,
                context_path=context,
                contract_path=CONTRACT,
                build_id="consumer-build-456",
                now=issued + dt.timedelta(hours=1),
            )
            self.assertEqual(verified_package.name, "cvd-host_package.tar.gz")
            self.assertEqual(report["producer"]["runner_architecture"], "x86_64")
            self.assertEqual(report["architecture_report"]["architectures"], ["aarch64"])
            self.assertEqual(
                report["schema_version"],
                "aif.r45-arm64-host-package-input-verification/v2",
            )
            self.assertEqual(report["verification_phase"], "post_sync")
            self.assertTrue(report["repo_manifest_verified"])

            different_manifest = root / "different_manifest.xml"
            different_manifest.write_text("<manifest><project name='different'/></manifest>\n", encoding="utf-8")
            with self.assertRaisesRegex(ContractError, "repo_manifest_sha256"):
                verify_host_package_input(
                    input_root=root,
                    input_id=input_id,
                    trust_policy_path=trust,
                    repo_manifest_path=different_manifest,
                    context_path=context,
                    contract_path=CONTRACT,
                    build_id="consumer-build-456",
                    now=issued + dt.timedelta(hours=1),
                )

            with self.assertRaisesRegex(ContractError, "insufficient remaining validity"):
                verify_host_package_input_early(
                    input_root=root,
                    input_id=input_id,
                    trust_policy_path=trust,
                    contract_path=CONTRACT,
                    pipeline_commit="a" * 40,
                    now=issued + dt.timedelta(hours=24, minutes=1),
                )

            with self.assertRaisesRegex(ContractError, "pipeline_commit"):
                verify_host_package_input_early(
                    input_root=root,
                    input_id=input_id,
                    trust_policy_path=trust,
                    contract_path=CONTRACT,
                    pipeline_commit="b" * 40,
                    now=issued + dt.timedelta(hours=1),
                )

            _, still_valid_report = verify_host_package_input(
                input_root=root,
                input_id=input_id,
                trust_policy_path=trust,
                repo_manifest_path=repo_manifest,
                context_path=context,
                contract_path=CONTRACT,
                build_id="consumer-build-456",
                now=issued + dt.timedelta(hours=24, minutes=1),
            )
            self.assertEqual(still_valid_report["verification_phase"], "post_sync")

            different_context = root / "different-consumer-context.json"
            different_payload = _context(different_context, "consumer-build-789")
            different_payload["pipeline_commit"] = "b" * 40
            different_context.write_text(json.dumps(different_payload), encoding="utf-8")
            with self.assertRaisesRegex(ContractError, "pipeline_commit"):
                verify_host_package_input(
                    input_root=root,
                    input_id=input_id,
                    trust_policy_path=trust,
                    repo_manifest_path=repo_manifest,
                    context_path=different_context,
                    contract_path=CONTRACT,
                    build_id="consumer-build-789",
                    now=issued + dt.timedelta(hours=1),
                )

    def test_receipt_producer_rejects_non_aarch64_package(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "x86-host-package.tar.gz"
            _host_package(package, machine=62)
            repo_manifest = root / "repo_manifest.xml"
            repo_manifest.write_text("<manifest/>\n", encoding="utf-8")
            private, public = _producer_keys(root)
            with self.assertRaisesRegex(ContractError, "not AArch64"):
                produce_receipt(
                    host_package=package,
                    repo_manifest=repo_manifest,
                    contract_path=CONTRACT,
                    pipeline_commit="a" * 40,
                    producer_build_id="producer-build-123",
                    producer_runner_id="cnb-amd64-builder-1",
                    producer_architecture="x86_64",
                    private_key=private,
                    public_key=public,
                    output_dir=root / "producer-invalid",
                )

    def test_host_package_rejects_mixed_executable_elf_architectures(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root / "mixed-host-package.tar.gz"
            _host_package(package, extra_machines=(62,))
            architecture = host_package_architecture(package)
            self.assertEqual(architecture["result"], "Failed")
            self.assertEqual(architecture["architectures"], ["aarch64", "x86_64"])
            self.assertEqual(
                {item["path"] for item in architecture["evidence"]},
                {"bin/cvd", "bin/executable-helper-0"},
            )

            repo_manifest = root / "repo_manifest.xml"
            repo_manifest.write_text("<manifest/>\n", encoding="utf-8")
            private, public = _producer_keys(root)
            with self.assertRaisesRegex(ContractError, "not AArch64"):
                produce_receipt(
                    host_package=package,
                    repo_manifest=repo_manifest,
                    contract_path=CONTRACT,
                    pipeline_commit="a" * 40,
                    producer_build_id="producer-build-123",
                    producer_runner_id="cnb-amd64-builder-1",
                    producer_architecture="x86_64",
                    private_key=private,
                    public_key=public,
                    output_dir=root / "producer-mixed-invalid",
                )

    def test_default_release_policy_is_only_a_template_and_forbids_keybox(self) -> None:
        policy = json.loads((HERE / "release_signing_policy.template.json").read_text())
        self.assertFalse(policy["keybox_material_allowed"])
        self.assertEqual(policy["key_domain"], "aif_r45_release_signing")
        self.assertFalse(any((HERE / name).exists() for name in policy["required_private_key_files"]))

    def test_context_claim_requires_shared_nonce_consumption_and_is_one_shot(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary).resolve()
            preflight = root / "preflight.json"
            prerequisites, prerequisite_checks, receipt_set_sha256 = _verified_prerequisite_fields()
            report = {
                "schema_version": "aif.ctf-build-preflight-report/v1",
                "source_revision": "android-14.0.0_r45",
                "build_contract_sha256": file_sha256(CONTRACT),
                "build_context_sha256": "c" * 64,
                "receipt_set_sha256": receipt_set_sha256,
                "prerequisites": prerequisites,
                "result": "Passed", "status": "Confirmed", "build_may_start": True,
                "checks": {
                    **prerequisite_checks,
                    "pipeline_context": {
                        "result": "Passed", "status": "Confirmed",
                        "repository_slug": "owner/project", "pipeline_commit": "a" * 40,
                        "pipeline_sha256": file_sha256(PIPELINE),
                    },
                    "authorization_nonce_consumed": {
                        "result": "Passed", "status": "Confirmed",
                        "authorization_sha256": "e" * 64, "nonce_sha256": "f" * 64,
                    },
                },
            }
            preflight.write_text(json.dumps(report), encoding="utf-8")
            output = root / "build/evidence/context.json"
            first = claim_context(
                preflight_path=preflight, contract_path=CONTRACT, pipeline_path=PIPELINE,
                build_root=root / "build", build_lock=root / "build/locks/formal",
                pipeline_commit="a" * 40, repository_slug="owner/project",
                build_id="cnb-build-123", request_id="request-12345678", output_path=output,
            )
            self.assertEqual(first["nonce_sha256"], "f" * 64)
            with self.assertRaisesRegex(ContractError, "already claimed"):
                claim_context(
                    preflight_path=preflight, contract_path=CONTRACT, pipeline_path=PIPELINE,
                    build_root=root / "build", build_lock=root / "build/locks/formal",
                    pipeline_commit="a" * 40, repository_slug="owner/project",
                    build_id="cnb-build-123", request_id="request-12345678",
                    output_path=root / "build/evidence/second.json",
                )

    def test_release_signing_mount_is_fully_checked_before_build(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            key_mount = root / "release-keys"
            key_root = key_mount / "keys"
            (key_root / "release").mkdir(parents=True)
            (key_root / "evidence").mkdir()
            policy = json.loads((HERE / "release_signing_policy.template.json").read_text())
            policy_path = key_mount / "policy.json"
            policy_path.write_text(json.dumps(policy), encoding="utf-8")
            domain_path = key_mount / "key-domain-evidence.json"
            domain_path.write_text('{"keybox_material_allowed": false}\n', encoding="utf-8")
            for relative in policy["required_private_key_files"]:
                path = key_root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b"private")
                os.chmod(path, 0o600)
            for item in policy["public_certificates"]:
                (key_root / item["path"]).write_bytes(b"certificate")
            for field in ("signing_manifest_public_key", "build_evidence_public_key"):
                (key_root / policy[field]).write_bytes(b"public")

            prerequisites, checks, _receipt_set_sha256 = _verified_prerequisite_fields()
            for capability, evidence_path in {
                "apk_apex_release_sign_mapping": policy_path,
                "signing_key_domain_separated_from_keybox": domain_path,
            }.items():
                digest = file_sha256(evidence_path)
                prerequisites[capability]["evidence_sha256"] = digest
                checks[capability]["signed_evidence"]["evidence_sha256"] = digest
            receipt_set_sha256 = canonical_sha256({
                name: checks[name]["signed_evidence"] for name in sorted(checks)
            })
            preflight = root / "preflight.json"
            preflight.write_text(json.dumps({
                "result": "Passed", "status": "Confirmed", "build_may_start": True,
                "build_context_sha256": "c" * 64,
                "receipt_set_sha256": receipt_set_sha256,
                "prerequisites": prerequisites, "checks": checks,
            }), encoding="utf-8")
            context = root / "context.json"
            context_payload = _context(context, "cnb-build-123")
            context_payload["shared_preflight_sha256"] = file_sha256(preflight)
            context_payload["receipt_set_sha256"] = receipt_set_sha256
            context.write_text(json.dumps(context_payload), encoding="utf-8")

            verified = verify_release_signing_inputs(
                context_path=context, preflight_path=preflight,
                contract_path=CONTRACT, key_mount=key_mount,
                build_id="cnb-build-123",
            )
            self.assertEqual(verified[4]["keybox_material_allowed"], False)
            missing = key_root / policy["required_private_key_files"][0]
            missing.unlink()
            with self.assertRaisesRegex(ContractError, "release private key is missing"):
                verify_release_signing_inputs(
                    context_path=context, preflight_path=preflight,
                    contract_path=CONTRACT, key_mount=key_mount,
                    build_id="cnb-build-123",
                )
            missing.write_bytes(b"private")
            os.chmod(missing, 0o600)
            policy["extra_apks"] = {"bad=name.apk": "PRESIGNED"}
            policy_path.write_text(json.dumps(policy), encoding="utf-8")
            updated_policy_sha = file_sha256(policy_path)
            prerequisites["apk_apex_release_sign_mapping"]["evidence_sha256"] = updated_policy_sha
            checks["apk_apex_release_sign_mapping"]["signed_evidence"]["evidence_sha256"] = updated_policy_sha
            updated_receipt_set = canonical_sha256({
                name: checks[name]["signed_evidence"] for name in sorted(checks)
            })
            preflight.write_text(json.dumps({
                "result": "Passed", "status": "Confirmed", "build_may_start": True,
                "build_context_sha256": "c" * 64,
                "receipt_set_sha256": updated_receipt_set,
                "prerequisites": prerequisites, "checks": checks,
            }), encoding="utf-8")
            context_payload["shared_preflight_sha256"] = file_sha256(preflight)
            context_payload["receipt_set_sha256"] = updated_receipt_set
            context.write_text(json.dumps(context_payload), encoding="utf-8")
            with self.assertRaisesRegex(ContractError, "extra APK name is invalid"):
                verify_release_signing_inputs(
                    context_path=context, preflight_path=preflight,
                    contract_path=CONTRACT, key_mount=key_mount,
                    build_id="cnb-build-123",
                )

    def test_finalize_binds_early_post_sync_and_signing_execution_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            evidence = root / "evidence"
            artifact = root / "artifact"
            evidence.mkdir()
            artifact.mkdir()
            build_id = "cnb-build-123"
            preflight = evidence / "signed-preflight.json"
            preflight.write_text(json.dumps({
                "result": "Passed", "status": "Confirmed", "build_may_start": True,
            }), encoding="utf-8")
            context_path = evidence / "context.json"
            context = _context(context_path, build_id)
            context["shared_preflight_sha256"] = file_sha256(preflight)
            context_path.write_text(json.dumps(context), encoding="utf-8")
            manifest_sha = "1" * 64
            host_package_payload = b"{}\n"
            immutable = {
                "input_id": "producer-12345678",
                "receipt_sha256": "2" * 64,
                "signature_sha256": "3" * 64,
                "public_key_sha256": "4" * 64,
                "host_package_sha256": hashlib.sha256(host_package_payload).hexdigest(),
                "repo_manifest_sha256": manifest_sha,
                "pipeline_commit": context["pipeline_commit"],
                "build_contract_sha256": context["contract_sha256"],
                "producer": {"build_id": "producer-1", "runner_id": "runner-1", "runner_architecture": "x86_64"},
                "architecture_report": {"result": "Passed", "architectures": ["aarch64"]},
            }
            early = evidence / "early.json"
            early.write_text(json.dumps({
                **immutable, "verification_phase": "early", "repo_manifest_verified": False,
                "result": "Passed", "status": "Confirmed",
            }), encoding="utf-8")
            post = evidence / "post.json"
            post_report = {
                **immutable, "verification_phase": "post_sync", "repo_manifest_verified": True,
                "result": "Passed", "status": "Confirmed",
            }
            post.write_text(json.dumps(post_report), encoding="utf-8")
            signing_input = evidence / "signing-input.json"
            signing_input.write_text(json.dumps({
                "result": "Passed", "status": "Confirmed", "build_id": build_id,
                "context_sha256": file_sha256(context_path),
                "shared_preflight_sha256": context["shared_preflight_sha256"],
                "pipeline_commit": context["pipeline_commit"],
                "policy_sha256": "6" * 64, "key_domain_evidence_sha256": "7" * 64,
                "keybox_material_allowed": False,
            }), encoding="utf-8")

            def write_report(name: str, value: dict) -> Path:
                path = evidence / name
                path.write_text(json.dumps(value), encoding="utf-8")
                return path

            builder = write_report("builder.json", {"overall": {"result": "Passed"}})
            source = write_report("source.json", {
                "result": "Passed", "build_id": build_id,
                "repo_manifest_sha256": manifest_sha,
            })
            passed_overall = {"overall": {"result": "Passed", "status": "Confirmed"}}
            stage = write_report("stage.json", passed_overall)
            modem = write_report("modem.json", passed_overall)
            carrier = write_report("carrier.json", passed_overall)
            build_execution = write_report("build.json", {
                "result": "Passed", "build_id": build_id,
                "context_sha256": file_sha256(context_path), "variant": "user",
            })
            signing_execution = artifact / "release_signing_execution.json"
            signing_report = {
                "result": "Passed", "status": "Confirmed", "build_id": build_id,
                "context_sha256": file_sha256(context_path),
                "pipeline_commit": context["pipeline_commit"],
                "policy_sha256": "6" * 64, "key_domain_evidence_sha256": "7" * 64,
                "host_package_input": post_report,
            }
            signing_execution.write_text(json.dumps(signing_report), encoding="utf-8")
            (artifact / "arm64_host_package_input_verification.json").write_text(
                json.dumps(post_report), encoding="utf-8"
            )
            for name in IMAGE_NAMES:
                (artifact / name).write_bytes(b"x" * 4096)
            with zipfile.ZipFile(artifact / "signed_target_files.zip", "w") as archive:
                archive.writestr("META/misc_info.txt", "build_variant=user\n")
            (artifact / "cvd-host_package.tar.gz").write_bytes(host_package_payload)
            for name in ("sbom.spdx.json", "signing_manifest.json"):
                (artifact / name).write_text("{}\n", encoding="utf-8")
            (artifact / "oci-manifest.json").write_text(json.dumps({
                "schema_version": "aif.registry-live-readback/v1",
                "result": "Passed", "status": "Confirmed",
                "platform": {"os": "linux", "architecture": "arm64"},
                "verified_labels": {
                    "org.opencontainers.image.revision": context["pipeline_commit"],
                    "com.aif.contract.sha256": context["contract_sha256"],
                    "com.aif.build.context.sha256": context["build_context_sha256"],
                    "com.aif.build.nonce.sha256": context["nonce_sha256"],
                    "com.aif.build.id": build_id,
                },
            }), encoding="utf-8")
            key_mount = root / "keys"
            key_root = key_mount / "keys"
            key_root.mkdir(parents=True)
            private = key_root / "formal.pem"
            public = key_root / "formal.pub.pem"
            subprocess.run(["openssl", "genrsa", "-out", str(private), "2048"], check=True, capture_output=True)
            os.chmod(private, 0o600)
            subprocess.run(["openssl", "pkey", "-in", str(private), "-pubout", "-out", str(public)], check=True, capture_output=True)
            (key_mount / "policy.json").write_text(json.dumps({
                "build_evidence_private_key": private.name,
                "build_evidence_public_key": public.name,
            }), encoding="utf-8")
            output = evidence / "final.json"
            report = finalize(
                artifact_dir=artifact, context_path=context_path, contract_path=CONTRACT,
                builder_preflight_path=builder, signed_preflight_path=preflight,
                arm64_host_package_early_verification_path=early,
                arm64_host_package_post_sync_verification_path=post,
                release_signing_input_verification_path=signing_input,
                source_sync_path=source, stage_report_path=stage,
                modem_report_path=modem, carrier_report_path=carrier,
                build_execution_path=build_execution,
                signing_execution_path=signing_execution, key_mount=key_mount,
                build_id=build_id, output_path=output,
            )
            self.assertEqual(report["result"], "Passed")
            self.assertEqual(
                report["source_lineage"]["release_signing_execution_sha256"],
                file_sha256(signing_execution),
            )
            (artifact / "cvd-host_package.tar.gz").write_bytes(b"tampered\n")
            with self.assertRaisesRegex(ContractError, "collected host package"):
                finalize(
                    artifact_dir=artifact, context_path=context_path, contract_path=CONTRACT,
                    builder_preflight_path=builder, signed_preflight_path=preflight,
                    arm64_host_package_early_verification_path=early,
                    arm64_host_package_post_sync_verification_path=post,
                    release_signing_input_verification_path=signing_input,
                    source_sync_path=source, stage_report_path=stage,
                    modem_report_path=modem, carrier_report_path=carrier,
                    build_execution_path=build_execution,
                    signing_execution_path=signing_execution, key_mount=key_mount,
                    build_id=build_id, output_path=evidence / "tampered-host-final.json",
                )
            (artifact / "cvd-host_package.tar.gz").write_bytes(host_package_payload)
            tampered = json.loads(post.read_text())
            tampered["host_package_sha256"] = "8" * 64
            post.write_text(json.dumps(tampered), encoding="utf-8")
            with self.assertRaisesRegex(ContractError, "early and post-sync"):
                finalize(
                    artifact_dir=artifact, context_path=context_path, contract_path=CONTRACT,
                    builder_preflight_path=builder, signed_preflight_path=preflight,
                    arm64_host_package_early_verification_path=early,
                    arm64_host_package_post_sync_verification_path=post,
                    release_signing_input_verification_path=signing_input,
                    source_sync_path=source, stage_report_path=stage,
                    modem_report_path=modem, carrier_report_path=carrier,
                    build_execution_path=build_execution,
                    signing_execution_path=signing_execution, key_mount=key_mount,
                    build_id=build_id, output_path=evidence / "tampered-final.json",
                )

    def test_sync_uses_initial_j16_then_only_j8_and_j4_retries(self) -> None:
        self.assertEqual(SYNC_JOBS, (16, 8, 4))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            context = root / "context.json"
            _context(context, "cnb-build-123")
            source = root / "source"
            (source / ".repo/manifests").mkdir(parents=True)
            output = root / "evidence/source_sync.json"
            observed: list[int] = []

            def runner(command: list[str], cwd: Path) -> int:
                jobs = next(int(item[2:]) for item in command if item.startswith("-j"))
                observed.append(jobs)
                return {16: 1, 8: 1, 4: 0}[jobs]

            def fake_run(command: list[str], **kwargs):
                Path(command[-1]).write_text("<manifest/>\n", encoding="utf-8")
                return mock.Mock(returncode=0)

            with mock.patch(
                "image_factory.build.aif_phone14_r45_ctf.sync_source._manifest_head",
                return_value=MANIFEST_COMMIT,
            ), mock.patch(
                "image_factory.build.aif_phone14_r45_ctf.sync_source.subprocess.run",
                side_effect=fake_run,
            ):
                report = sync_source(
                    source_root=source, context_path=context, contract_path=CONTRACT,
                    build_id="cnb-build-123", output_path=output, runner=runner,
                )
            self.assertEqual(observed, [16, 8, 4])
            self.assertEqual(report["retry_count"], 2)

    def test_image_collection_rejects_placeholder_and_accepts_exact_set(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            small = root / "small.zip"
            with zipfile.ZipFile(small, "w") as archive:
                for name in IMAGE_NAMES:
                    archive.writestr(name, b"x")
            with self.assertRaisesRegex(ContractError, "implausibly small"):
                _extract_images(small, root / "small-out")
            output = root / "images"
            output.mkdir()
            exact = root / "exact.zip"
            with zipfile.ZipFile(exact, "w") as archive:
                for name in IMAGE_NAMES:
                    archive.writestr(name, b"x" * 4096)
            digests = _extract_images(exact, output)
            self.assertEqual(set(digests), set(IMAGE_NAMES))

    def test_forbidden_payload_scan_detects_xhs_and_hook_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "target.zip"
            with zipfile.ZipFile(target, "w") as archive:
                archive.writestr("SYSTEM/app/com.xingin.xhs/base.apk", b"apk")
                archive.writestr("META/filesystem_config.txt", "system/bin/frida 0 0 0755")
            result = _scan_target_files(target)
            self.assertEqual(result["result"], "Failed")
            self.assertFalse(result["xiaohongshu_absent"])
            self.assertFalse(result["debug_or_hook_components_absent"])


if __name__ == "__main__":
    unittest.main()
