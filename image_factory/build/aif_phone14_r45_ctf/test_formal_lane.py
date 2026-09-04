#!/usr/bin/env python3
"""Static and fixture tests for the r45 formal CNB lane."""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from image_factory.build.aif_phone14_r45_ctf.claim_build_context import claim_context
from image_factory.build.aif_phone14_r45_ctf.finalize_build_evidence import _scan_target_files
from image_factory.build.aif_phone14_r45_ctf.lane_common import MANIFEST_COMMIT
from image_factory.build.aif_phone14_r45_ctf.sign_and_collect import IMAGE_NAMES, _extract_images
from image_factory.build.aif_phone14_r45_ctf.sync_source import SYNC_JOBS, sync_source
from image_factory.build.aif_phone14_r45_ctf.verify_arm64_host_package import verify_host_package_input
from image_factory.ctf_control.common import ContractError, file_sha256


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


class FormalLaneTests(unittest.TestCase):
    def test_pipeline_is_independent_r45_and_never_allows_incomplete(self) -> None:
        text = PIPELINE.read_text(encoding="utf-8")
        lane_contract = json.loads((HERE / "cnb_node_contract.json").read_text())
        self.assertIn("api_trigger_aif_phone14_r45_formal_build", text)
        self.assertIn("android-14.0.0_r45", text)
        self.assertIn("--consume-authorization", text)
        self.assertIn("--preconditions /aif-authorization/authorized-preconditions.json", text)
        self.assertIn("--trust-policy /aif-authorization/build-evidence-trust.json", text)
        self.assertIn("--authorization-ledger \"${ledger}\"", text)
        self.assertIn("AIF_ARM64_HOST_PACKAGE_INPUT_ID", text)
        self.assertIn("arm64_host_package_trust.v1.json", text)
        self.assertIn("docker import --platform=linux/arm64", text)
        self.assertIn("verify_oci.py", text)
        self.assertNotIn("--allow-incomplete", text)
        self.assertNotIn("android-platform-14.0.0_r28", text)
        self.assertTrue(lane_contract["safety"]["explicit_trigger_only"])
        self.assertTrue(lane_contract["safety"]["automatic_push_disabled"])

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

    def test_default_release_policy_is_only_a_template_and_forbids_keybox(self) -> None:
        policy = json.loads((HERE / "release_signing_policy.template.json").read_text())
        self.assertFalse(policy["keybox_material_allowed"])
        self.assertEqual(policy["key_domain"], "aif_r45_release_signing")
        self.assertFalse(any((HERE / name).exists() for name in policy["required_private_key_files"]))

    def test_context_claim_requires_shared_nonce_consumption_and_is_one_shot(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            preflight = root / "preflight.json"
            report = {
                "schema_version": "aif.ctf-build-preflight-report/v1",
                "source_revision": "android-14.0.0_r45",
                "build_contract_sha256": file_sha256(CONTRACT),
                "build_context_sha256": "c" * 64,
                "receipt_set_sha256": "d" * 64,
                "result": "Passed", "status": "Confirmed", "build_may_start": True,
                "checks": {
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
