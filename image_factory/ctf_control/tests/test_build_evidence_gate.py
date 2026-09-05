from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tarfile
import tempfile
import unittest
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from image_factory.build.aif_phone14_r45_ctf.sign_and_collect import IMAGE_NAMES, sign_and_collect
from image_factory.ctf_control.artifact import (
    BUILD_RECEIPT_NAMES,
    REQUIRED_ARTIFACTS,
    ContractError,
    bind_pipeline_context,
    build_context_sha256,
    consume_build_authorization,
    create_artifact_manifest,
    evaluate_build_preconditions,
)
from image_factory.ctf_control.common import canonical_sha256, file_sha256
from image_factory.ctf_control.cli import _load_frozen_trust_policy


SOURCE_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_PRECONDITIONS = SOURCE_ROOT / "image_factory/ctf_control/config/build_preconditions.v1.json"
DEFAULT_TRUST = SOURCE_ROOT / "image_factory/ctf_control/config/build_evidence_trust.v1.json"
BUILD_CONTRACT = SOURCE_ROOT / "image_factory/build/aif_phone14_r45_ctf/build_contract.json"
NOW = datetime(2026, 9, 4, 4, 0, tzinfo=timezone.utc)


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


class FrozenTrustPolicyTests(unittest.TestCase):
    def test_external_policy_must_match_reviewed_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            external = Path(temporary) / "build-evidence-trust.json"
            shutil.copy2(DEFAULT_TRUST, external)
            self.assertEqual(
                _load_frozen_trust_policy(external, DEFAULT_TRUST, external_copy=True),
                load(DEFAULT_TRUST),
            )
            policy = load(external)
            policy["build_authorization_public_key_sha256"] = ["a" * 64]
            external.write_text(json.dumps(policy), encoding="utf-8")
            with self.assertRaisesRegex(ContractError, "reviewed policy"):
                _load_frozen_trust_policy(external, DEFAULT_TRUST, external_copy=True)


@unittest.skipUnless(shutil.which("openssl"), "OpenSSL is required")
class BuildEvidenceGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.base = Path(self.temporary.name)
        self.root = self.base / "repo"
        self.root.mkdir()
        self.evidence_root = self.base / "evidence"
        self.evidence_root.mkdir()
        contract = self.root / "image_factory/build/aif_phone14_r45_ctf/build_contract.json"
        contract.parent.mkdir(parents=True)
        shutil.copy2(BUILD_CONTRACT, contract)
        pipeline = self.root / ".cnb/aif_r45_ctf_build.yml"
        pipeline.parent.mkdir(parents=True)
        pipeline.write_text("main:\n  push:\n    - stages: []\n", encoding="utf-8")
        subprocess.run(["git", "init", str(self.root)], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.name", "CTF Test"], check=True)
        subprocess.run(["git", "-C", str(self.root), "config", "user.email", "ctf@example.invalid"], check=True)
        subprocess.run(["git", "-C", str(self.root), "remote", "add", "cnb", "https://cnb.cool/test/ctf.git"], check=True)
        subprocess.run(["git", "-C", str(self.root), "add", "."], check=True)
        subprocess.run(["git", "-C", str(self.root), "commit", "-m", "fixture"], check=True, capture_output=True)
        self.private = self.evidence_root / "private.pem"
        self.public = self.evidence_root / "public.pem"
        self.private.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["openssl", "genrsa", "-out", str(self.private), "2048"], check=True, capture_output=True)
        subprocess.run(["openssl", "pkey", "-in", str(self.private), "-pubout", "-out", str(self.public)], check=True, capture_output=True)
        key_digest = file_sha256(self.public)
        self.trust = {
            "schema_version": "aif.ctf-build-evidence-trust/v1",
            "prerequisite_receipt_public_key_sha256": [key_digest],
            "build_authorization_public_key_sha256": [key_digest],
            "formal_build_receipt_public_key_sha256": [key_digest],
            "release_signing_manifest_public_key_sha256": [key_digest],
        }
        raw_preconditions = load(DEFAULT_PRECONDITIONS)
        commit = subprocess.run(
            ["git", "-C", str(self.root), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        self.preconditions = bind_pipeline_context(
            raw_preconditions, self.root, repository_slug="test/ctf",
            pipeline_commit=commit, pipeline_sha256=file_sha256(pipeline),
            pipeline_file=pipeline,
        )
        self.context = build_context_sha256(self.preconditions, self.root)
        self.contract_digest = self.preconditions["build_contract"]["sha256"]

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _write_json(self, relative: str, value: dict) -> Path:
        path = self.evidence_root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True) + "\n", encoding="utf-8")
        return path

    def _signed_reference(self, relative: str, payload: dict) -> dict:
        payload_path = self._write_json(relative, payload)
        signature_path = payload_path.with_suffix(payload_path.suffix + ".sig")
        subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", str(self.private), "-out", str(signature_path), str(payload_path)],
            check=True, capture_output=True,
        )
        return {
            "schema_version": "aif.detached-signed-json-reference/v1",
            "path": str(payload_path.relative_to(self.evidence_root)),
            "sha256": file_sha256(payload_path),
            "signature_path": str(signature_path.relative_to(self.evidence_root)),
            "public_key_path": str(self.public.relative_to(self.evidence_root)),
        }

    def _authorized_preconditions(self, evidence_digests: dict[str, str] | None = None) -> dict:
        document = copy.deepcopy(self.preconditions)
        hosts = {}
        for index, name in enumerate(sorted(BUILD_RECEIPT_NAMES), 1):
            host = hashlib.sha256(f"host-{index}".encode()).hexdigest()
            hosts[name] = host
            document["required_receipts"][name] = self._signed_reference(
                f"evidence/receipts/{name}.json",
                {
                    "schema_version": "aif.ctf-prerequisite-receipt/v1",
                    "capability": name,
                    "result": "Passed", "status": "Confirmed",
                    "evidence_sha256": (
                        evidence_digests[name] if evidence_digests and name in evidence_digests
                        else hashlib.sha256(f"evidence-{name}".encode()).hexdigest()
                    ),
                    "host_fingerprint_sha256": host,
                    "producer": "ctf-test-verifier",
                    "source_revision": "android-14.0.0_r45",
                    "build_contract_sha256": self.contract_digest,
                    "build_context_sha256": self.context,
                    "issued_at": "2026-09-04T03:55:00Z",
                    "observed_at": "2026-09-04T03:56:00Z",
                    "expires_at": "2026-09-04T04:10:00Z",
                },
            )
        dry = evaluate_build_preconditions(
            document, self.root, trust_policy=self.trust,
            evidence_root=self.evidence_root, now=NOW,
        )
        self.assertIsNotNone(dry["receipt_set_sha256"])
        document["build_authorization"] = self._signed_reference(
            "evidence/authorization.json",
            {
                "schema_version": "aif.ctf-one-shot-build-authorization/v1",
                "approved": True, "one_shot": True,
                "build_nonce": "test-build-nonce-0000000000000001",
                "source_revision": "android-14.0.0_r45",
                "build_contract_sha256": self.contract_digest,
                "build_context_sha256": self.context,
                "receipt_set_sha256": dry["receipt_set_sha256"],
                "receipt_host_fingerprints": hosts,
                "repository_slug": self.preconditions["pipeline"]["repository_slug"],
                "pipeline_commit": self.preconditions["pipeline"]["pipeline_commit"],
                "pipeline_sha256": self.preconditions["pipeline"]["pipeline_sha256"],
                "issued_at": "2026-09-04T03:59:00Z",
                "observed_at": "2026-09-04T03:59:00Z",
                "expires_at": "2026-09-04T04:09:00Z",
            },
        )
        return document

    def test_default_empty_trust_and_unsigned_self_report_remain_blocked(self) -> None:
        missing_pipeline = evaluate_build_preconditions(
            load(DEFAULT_PRECONDITIONS), self.root, trust_policy=load(DEFAULT_TRUST), now=NOW
        )
        self.assertEqual(missing_pipeline["checks"]["pipeline_context"]["result"], "Blocked")
        default = evaluate_build_preconditions(
            self.preconditions, self.root, trust_policy=load(DEFAULT_TRUST),
            evidence_root=self.evidence_root, now=NOW,
        )
        self.assertEqual(default["result"], "Blocked")
        document = self._authorized_preconditions()
        document["build_authorization"] = {
            "schema_version": "aif.ctf-one-shot-build-authorization/v1",
            "approved": True, "one_shot": True,
            "signature_verified": True,
            "build_nonce": "test-build-nonce-0000000000000001",
        }
        report = evaluate_build_preconditions(
            document, self.root, trust_policy=self.trust,
            evidence_root=self.evidence_root, now=NOW,
        )
        self.assertEqual(report["checks"]["explicit_build_authorization"]["result"], "Blocked")

    def test_signed_authorization_is_consumed_once_and_replay_is_blocked(self) -> None:
        document = self._authorized_preconditions()
        ledger = self.base / "sealed/build-authorization-ledger.json"
        ledger.parent.mkdir(mode=0o700)
        ledger.parent.chmod(0o700)
        first = evaluate_build_preconditions(
            document, self.root, trust_policy=self.trust,
            authorization_ledger_path=ledger, consume_authorization=True,
            evidence_root=self.evidence_root, now=NOW,
        )
        self.assertEqual(first["result"], "Passed")
        self.assertTrue(first["build_may_start"])
        replay = evaluate_build_preconditions(
            document, self.root, trust_policy=self.trust,
            authorization_ledger_path=ledger, consume_authorization=True,
            evidence_root=self.evidence_root, now=NOW,
        )
        self.assertEqual(replay["result"], "Blocked")
        self.assertIn("already been consumed", replay["checks"]["authorization_nonce_consumed"]["reason"])

    def test_verified_prerequisites_are_stable_and_consumed_by_release_signing(self) -> None:
        build_id = "cnb-build-verified-prerequisites"
        key_mount = self.base / "release-keys"
        key_root = key_mount / "keys"
        (key_root / "release").mkdir(parents=True)
        (key_root / "evidence").mkdir()
        for name in ("releasekey", "platform", "shared", "media", "networkstack"):
            shutil.copy2(self.private, key_root / f"release/{name}.pk8")
            shutil.copy2(self.public, key_root / f"release/{name}.x509.pem")
        shutil.copy2(self.private, key_root / "evidence/signing-manifest.pem")
        shutil.copy2(self.public, key_root / "evidence/signing-manifest.pub.pem")
        shutil.copy2(self.private, key_root / "evidence/formal-build.pem")
        shutil.copy2(self.public, key_root / "evidence/formal-build.pub.pem")
        for path in key_root.rglob("*"):
            if path.is_file():
                path.chmod(0o600)
        policy = {
            "schema_version": "aif.r45-release-signing-policy/v1",
            "profile": "aif_phone14_ctf_release_v1",
            "key_domain": "aif_r45_release_signing",
            "keybox_material_allowed": False,
            "default_key_directory": "release",
            "key_mappings": {}, "extra_apks": {}, "extra_apex_payload_keys": {},
            "required_private_key_files": [
                "release/releasekey.pk8", "release/platform.pk8", "release/shared.pk8",
                "release/media.pk8", "release/networkstack.pk8",
                "evidence/signing-manifest.pem", "evidence/formal-build.pem",
            ],
            "public_certificates": [
                {"key_id": "release", "path": "release/releasekey.x509.pem"},
            ],
            "signing_manifest_private_key": "evidence/signing-manifest.pem",
            "signing_manifest_public_key": "evidence/signing-manifest.pub.pem",
            "build_evidence_private_key": "evidence/formal-build.pem",
            "build_evidence_public_key": "evidence/formal-build.pub.pem",
        }
        policy_path = key_mount / "policy.json"
        policy_path.write_text(json.dumps(policy), encoding="utf-8")
        domain_path = key_mount / "key-domain-evidence.json"
        domain_path.write_text(json.dumps({"keybox_material_allowed": False}), encoding="utf-8")

        document = self._authorized_preconditions({
            "apk_apex_release_sign_mapping": file_sha256(policy_path),
            "signing_key_domain_separated_from_keybox": file_sha256(domain_path),
        })
        document["prerequisites"] = {
            name: {"evidence_sha256": "f" * 64} for name in BUILD_RECEIPT_NAMES
        }
        ledger = self.base / "sealed/build-authorization-ledger.json"
        ledger.parent.mkdir(mode=0o700)
        report = evaluate_build_preconditions(
            document, self.root, trust_policy=self.trust,
            authorization_ledger_path=ledger, consume_authorization=True,
            evidence_root=self.evidence_root, now=NOW,
        )
        self.assertEqual(report["result"], "Passed")
        self.assertEqual(set(report["prerequisites"]), BUILD_RECEIPT_NAMES)
        for capability, prerequisite in report["prerequisites"].items():
            self.assertEqual(prerequisite["role"], "prerequisite_receipt")
            self.assertEqual(prerequisite["capability"], capability)
            self.assertEqual(
                prerequisite["evidence_sha256"],
                report["checks"][capability]["signed_evidence"]["evidence_sha256"],
            )
            self.assertNotEqual(prerequisite["evidence_sha256"], "f" * 64)

        preflight_path = self.base / "signed-build-preflight.json"
        preflight_path.write_text(json.dumps(report), encoding="utf-8")
        context = {
            "schema_version": "aif.r45-cnb-build-context/v1",
            "source_revision": "android-14.0.0_r45",
            "contract_sha256": file_sha256(BUILD_CONTRACT),
            "pipeline_sha256": self.preconditions["pipeline"]["pipeline_sha256"],
            "pipeline_commit": self.preconditions["pipeline"]["pipeline_commit"],
            "repository_slug": "test/ctf", "build_id": build_id,
            "request_id": "request-verified-prerequisites",
            "shared_preflight_sha256": file_sha256(preflight_path),
            "build_context_sha256": self.context,
            "receipt_set_sha256": report["receipt_set_sha256"],
            "authorization_sha256": "a" * 64, "nonce_sha256": "b" * 64,
            "result": "Passed", "status": "Confirmed",
        }
        context_path = self.base / "build-context.json"
        context_path.write_text(json.dumps(context), encoding="utf-8")
        source_root = self.base / "aosp"
        tools = source_root / "build/make/tools/releasetools"
        tools.mkdir(parents=True)
        (tools / "sign_target_files_apks.py").touch()
        (tools / "img_from_target_files.py").touch()
        dist = self.base / "dist"
        dist.mkdir()
        target_files = dist / "aif-target_files.zip"
        with zipfile.ZipFile(target_files, "w") as archive:
            archive.writestr("META/apkcerts.txt", "release\n")
            archive.writestr("META/apexkeys.txt", "release\n")
        (dist / "sbom.spdx.json").write_text(json.dumps({
            "spdxVersion": "SPDX-2.3", "packages": [],
        }), encoding="utf-8")
        host_package = self.base / "cvd-host_package.tar.gz"
        host_package.write_bytes(b"host-package")

        def fake_run(command: list[str], _cwd: Path) -> None:
            output = Path(command[-1])
            if Path(command[0]).name == "sign_target_files_apks.py":
                shutil.copy2(target_files, output)
            else:
                with zipfile.ZipFile(output, "w") as archive:
                    for name in IMAGE_NAMES:
                        archive.writestr(name, b"x" * 4096)

        with mock.patch(
            "image_factory.build.aif_phone14_r45_ctf.sign_and_collect.verify_host_package_input",
            return_value=(host_package, {
                "result": "Passed", "status": "Confirmed",
                "host_package_sha256": file_sha256(host_package),
            }),
        ), mock.patch(
            "image_factory.build.aif_phone14_r45_ctf.sign_and_collect.host_package_architecture",
            return_value={"result": "Passed", "architectures": ["aarch64"]},
        ), mock.patch(
            "image_factory.build.aif_phone14_r45_ctf.sign_and_collect.scan_target_files_keys",
            return_value={"result": "Passed", "status": "Confirmed"},
        ), mock.patch(
            "image_factory.build.aif_phone14_r45_ctf.sign_and_collect._run",
            side_effect=fake_run,
        ):
            result = sign_and_collect(
                source_root=source_root, dist_dir=dist, context_path=context_path,
                preflight_path=preflight_path, contract_path=BUILD_CONTRACT,
                key_mount=key_mount, repo_manifest_path=self.base / "repo-manifest.xml",
                host_package_input_root=self.base, host_package_input_id="producer-fixture",
                host_package_trust_policy=self.base / "trust.json", build_id=build_id,
                output_dir=self.base / "release-output",
            )
        self.assertEqual(result["result"], "Passed")

        forged = copy.deepcopy(report)
        forged["prerequisites"]["apk_apex_release_sign_mapping"]["evidence_sha256"] = "f" * 64
        preflight_path.write_text(json.dumps(forged), encoding="utf-8")
        context["shared_preflight_sha256"] = file_sha256(preflight_path)
        context_path.write_text(json.dumps(context), encoding="utf-8")
        with self.assertRaisesRegex(ContractError, "proof mismatch"):
            sign_and_collect(
                source_root=source_root, dist_dir=dist, context_path=context_path,
                preflight_path=preflight_path, contract_path=BUILD_CONTRACT,
                key_mount=key_mount, repo_manifest_path=self.base / "repo-manifest.xml",
                host_package_input_root=self.base, host_package_input_id="producer-fixture",
                host_package_trust_policy=self.base / "trust.json", build_id=build_id,
                output_dir=self.base / "forged-release-output",
            )

    def test_tampered_or_non_utc_prerequisite_is_blocked(self) -> None:
        document = self._authorized_preconditions()
        name = sorted(BUILD_RECEIPT_NAMES)[0]
        payload = self.evidence_root / document["required_receipts"][name]["path"]
        payload.write_text(payload.read_text(encoding="utf-8") + " ", encoding="utf-8")
        report = evaluate_build_preconditions(
            document, self.root, trust_policy=self.trust,
            evidence_root=self.evidence_root, now=NOW,
        )
        self.assertEqual(report["checks"][name]["result"], "Blocked")
        self.assertNotIn(name, report["prerequisites"])
        document = self._authorized_preconditions()
        name = sorted(BUILD_RECEIPT_NAMES)[1]
        bad = load(self.evidence_root / document["required_receipts"][name]["path"])
        bad["issued_at"] = "2026-09-04T11:55:00+08:00"
        document["required_receipts"][name] = self._signed_reference(f"evidence/non-utc-{name}.json", bad)
        report = evaluate_build_preconditions(
            document, self.root, trust_policy=self.trust,
            evidence_root=self.evidence_root, now=NOW,
        )
        self.assertEqual(report["checks"][name]["result"], "Blocked")
        self.assertNotIn(name, report["prerequisites"])
        self.assertIn("must use UTC", report["checks"][name]["reason"])

    def test_pipeline_context_is_checked_against_head_and_tracked_lane_bytes(self) -> None:
        raw = load(DEFAULT_PRECONDITIONS)
        commit = subprocess.run(
            ["git", "-C", str(self.root), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True,
        ).stdout.strip()
        pipeline = self.root / ".cnb/aif_r45_ctf_build.yml"
        with self.assertRaisesRegex(ContractError, "real .*aif_r45_ctf_build"):
            bind_pipeline_context(
                raw, self.root, repository_slug="test/ctf", pipeline_commit=commit,
                pipeline_sha256="0" * 64, pipeline_file=pipeline,
            )
        pipeline.write_text("changed after commit\n", encoding="utf-8")
        with self.assertRaisesRegex(ContractError, "pipeline content"):
            build_context_sha256(self.preconditions, self.root)

    def _artifact_fixture(self) -> tuple[Path, Path, Path]:
        artifact_dir = self.evidence_root / "artifacts"
        artifact_dir.mkdir()
        for name in REQUIRED_ARTIFACTS:
            if name != "signing_manifest.json":
                path = artifact_dir / name
                if name in {"boot.img", "init_boot.img"}:
                    path.write_bytes(b"ANDROID!" + b"\0" * 64)
                elif name == "vendor_boot.img":
                    path.write_bytes(b"VNDRBOOT" + b"\0" * 64)
                elif name.startswith("vbmeta") and name.endswith(".img"):
                    path.write_bytes(b"AVB0" + b"\0" * 64)
                elif name.endswith(".img"):
                    header = struct.pack("<IHHHHIIII", 0xED26FF3A, 1, 0, 28, 12, 4096, 1, 1, 0)
                    fill = struct.pack("<HHII", 0xCAC2, 0, 1, 16) + b"\0\0\0\0"
                    path.write_bytes(header + fill)
                elif name == "signed_target_files.zip":
                    with zipfile.ZipFile(path, "w") as archive:
                        archive.writestr("META/misc_info.txt", "avb_enable=true\n")
                elif name == "cvd-host_package.tar.gz":
                    member = artifact_dir / "cvd"
                    member.write_text("host package", encoding="utf-8")
                    with tarfile.open(path, "w:gz") as archive:
                        archive.add(member, arcname="bin/cvd")
                    member.unlink()
                elif name == "sbom.spdx.json":
                    path.write_text(json.dumps({
                        "spdxVersion": "SPDX-2.3", "SPDXID": "SPDXRef-DOCUMENT",
                        "name": "aif-phone14", "dataLicense": "CC0-1.0",
                    }), encoding="utf-8")
                elif name == "oci-manifest.json":
                    path.write_text(json.dumps({
                        "schemaVersion": 2,
                        "mediaType": "application/vnd.oci.image.manifest.v1+json",
                        "config": {
                            "mediaType": "application/vnd.oci.image.config.v1+json",
                            "digest": "sha256:" + "1" * 64, "size": 2,
                        },
                        "layers": [{
                            "mediaType": "application/vnd.oci.image.layer.v1.tar+gzip",
                            "digest": "sha256:" + "2" * 64, "size": 1,
                        }],
                    }), encoding="utf-8")
        signed_images = {
            name: file_sha256(artifact_dir / name)
            for name in REQUIRED_ARTIFACTS if name.endswith(".img") and name != "userdata.img"
        }
        signing = {
            "schema_version": "aif.release-signing-manifest/v1",
            "profile": "aif_phone14_ctf_release_v1",
            "result": "Passed", "status": "Confirmed",
            "default_aosp_test_keys_absent": True,
            "source_revision": "android-14.0.0_r45",
            "build_contract_sha256": self.contract_digest,
            "build_context_sha256": self.context,
            "signed_target_files_sha256": file_sha256(artifact_dir / "signed_target_files.zip"),
            "artifacts": signed_images,
            "apk_apex_mapping_evidence_sha256": "a" * 64,
            "public_certificates": [{"key_id": "release", "sha256": "b" * 64}],
            "issued_at": "2026-09-04T03:55:00Z",
            "observed_at": "2026-09-04T03:56:00Z",
            "expires_at": "2026-09-04T04:10:00Z",
        }
        signing_ref = self._signed_reference("artifacts/signing_manifest.json", signing)
        signing_ref_path = self._write_json("evidence/signing.reference.json", signing_ref)
        files = {
            name: {"sha256": file_sha256(artifact_dir / name), "size": (artifact_dir / name).stat().st_size}
            for name in REQUIRED_ARTIFACTS
        }
        receipt = {
            "schema_version": "aif.ctf-formal-build-receipt/v1",
            "result": "Passed", "status": "Confirmed",
            "source_revision": "android-14.0.0_r45",
            "build_contract_sha256": self.contract_digest,
            "build_context_sha256": self.context,
            "source_lineage_sha256": "c" * 64,
            "host_fingerprint_sha256": "d" * 64,
            "runtime_target": "independent_arm64_kvm", "variant": "formal",
            "artifact_set_sha256": canonical_sha256(files),
            "signing_manifest_sha256": files["signing_manifest.json"]["sha256"],
            "avb": {"positive_boot": "Passed", "tamper_negative": "Passed", "evidence_sha256": "e" * 64},
            "forbidden_payload_scan": {
                "xiaohongshu_absent": True, "account_data_absent": True,
                "gms_absent": True, "debug_or_hook_components_absent": True,
                "evidence_sha256": "f" * 64,
            },
            "issued_at": "2026-09-04T03:55:00Z",
            "observed_at": "2026-09-04T03:56:00Z",
            "expires_at": "2026-09-04T04:10:00Z",
        }
        receipt_ref = self._signed_reference("evidence/formal-build-receipt.json", receipt)
        receipt_ref_path = self._write_json("evidence/formal-build-receipt.reference.json", receipt_ref)
        return artifact_dir, receipt_ref_path, signing_ref_path

    def test_formal_artifact_requires_signed_wrappers_and_rejects_empty_or_symlink(self) -> None:
        artifact_dir, receipt_ref, signing_ref = self._artifact_fixture()
        result = create_artifact_manifest(
            artifact_dir=artifact_dir, build_receipt_path=receipt_ref,
            signing_manifest_reference_path=signing_ref, evidence_root=self.evidence_root,
            trust_policy=self.trust, preconditions=self.preconditions, repository=self.root,
            runtime_target="independent_arm64_kvm", variant="formal",
            output_path=self.root / "manifest.json", now=NOW,
        )
        self.assertEqual(result["formal_artifact_ready"]["result"], "Passed")
        (artifact_dir / "system.img").write_text("this is not an Android image", encoding="utf-8")
        with self.assertRaisesRegex(ContractError, "incomplete or unsafe"):
            create_artifact_manifest(
                artifact_dir=artifact_dir, build_receipt_path=receipt_ref,
                signing_manifest_reference_path=signing_ref, evidence_root=self.evidence_root,
                trust_policy=self.trust, preconditions=self.preconditions, repository=self.root,
                runtime_target="independent_arm64_kvm", variant="formal",
                output_path=self.root / "fake-image.json", now=NOW,
            )
        header = struct.pack("<IHHHHIIII", 0xED26FF3A, 1, 0, 28, 12, 4096, 1, 1, 0)
        (artifact_dir / "system.img").write_bytes(header + struct.pack("<HHII", 0xCAC2, 0, 1, 16) + b"\0\0\0\0")
        unsigned = self.evidence_root / load(receipt_ref)["path"]
        with self.assertRaisesRegex(ContractError, "detached-signed"):
            create_artifact_manifest(
                artifact_dir=artifact_dir, build_receipt_path=unsigned,
                signing_manifest_reference_path=signing_ref, evidence_root=self.evidence_root,
                trust_policy=self.trust, preconditions=self.preconditions, repository=self.root,
                runtime_target="independent_arm64_kvm", variant="formal",
                output_path=self.root / "unsigned.json", now=NOW,
            )
        (artifact_dir / "boot.img").write_bytes(b"")
        with self.assertRaisesRegex(ContractError, "incomplete or unsafe"):
            create_artifact_manifest(
                artifact_dir=artifact_dir, build_receipt_path=receipt_ref,
                signing_manifest_reference_path=signing_ref, evidence_root=self.evidence_root,
                trust_policy=self.trust, preconditions=self.preconditions, repository=self.root,
                runtime_target="independent_arm64_kvm", variant="formal",
                output_path=self.root / "empty.json", now=NOW,
            )
        (artifact_dir / "boot.img").unlink()
        (artifact_dir / "boot.img").symlink_to(artifact_dir / "init_boot.img")
        with self.assertRaisesRegex(ContractError, "incomplete or unsafe"):
            create_artifact_manifest(
                artifact_dir=artifact_dir, build_receipt_path=receipt_ref,
                signing_manifest_reference_path=signing_ref, evidence_root=self.evidence_root,
                trust_policy=self.trust, preconditions=self.preconditions, repository=self.root,
                runtime_target="independent_arm64_kvm", variant="formal",
                output_path=self.root / "symlink.json", now=NOW,
            )

    def test_authorization_ledger_requires_preprovisioned_private_regular_files(self) -> None:
        authorization = {
            "build_nonce": "test-ledger-nonce-000000000000001",
            "one_shot": True,
            "build_context_sha256": "a" * 64,
            "receipt_set_sha256": "b" * 64,
        }
        missing = self.root / "missing/ledger.json"
        with self.assertRaisesRegex(ContractError, "pre-provisioned"):
            consume_build_authorization(
                authorization, ledger_path=missing,
                authorization_sha256="c" * 64, consumed_at=NOW,
            )
        public_parent = self.root / "public-ledger"
        public_parent.mkdir(mode=0o755)
        public_parent.chmod(0o755)
        with self.assertRaisesRegex(ContractError, "mode 700"):
            consume_build_authorization(
                authorization, ledger_path=public_parent / "ledger.json",
                authorization_sha256="c" * 64, consumed_at=NOW,
            )
        private_parent = self.root / "private-ledger"
        private_parent.mkdir(mode=0o700)
        private_parent.chmod(0o700)
        ledger = private_parent / "ledger.json"
        ledger.write_text(json.dumps({
            "schema_version": "aif.ctf-build-authorization-ledger/v1", "consumed": {}
        }), encoding="utf-8")
        ledger.chmod(0o600)
        os.link(ledger, private_parent / "second-link.json")
        with self.assertRaisesRegex(ContractError, "hard-linked"):
            consume_build_authorization(
                authorization, ledger_path=ledger,
                authorization_sha256="c" * 64, consumed_at=NOW,
            )


if __name__ == "__main__":
    unittest.main()
