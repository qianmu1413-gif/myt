#!/usr/bin/env python3
"""Tests for the isolated r45 compile-only CNB lane."""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from image_factory.build.aif_phone14_r45_ctf.claim_compile_only_request import claim
from image_factory.build.aif_phone14_r45_ctf.collect_compile_only_outputs import (
    EVIDENCE_NAMES,
    IMAGE_NAMES,
    collect,
)


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
PIPELINE = ROOT / ".cnb.yml"
FORMAL_PIPELINE = ROOT / ".cnb/aif_r45_ctf_build.yml"
CONTRACT = HERE / "build_contract.json"


class CompileOnlyLaneTests(unittest.TestCase):
    def test_compile_only_event_is_explicit_and_cannot_claim_promotion(self) -> None:
        pipeline = PIPELINE.read_text(encoding="utf-8")
        self.assertIn("api_trigger_aif_phone14_r45_compile_volume_preflight", pipeline)
        self.assertIn("api_trigger_aif_phone14_r45_compile_only", pipeline)
        self.assertNotIn("AIF_R45_COMPILE_ONLY_AUTHORIZATION", pipeline)
        self.assertIn("aif-phone14-r45-compile-only:/aif:copy-on-write", pipeline)
        self.assertNotIn("aif-phone14-r45-compile-only:/aif:read-write", pipeline)
        self.assertIn("key: aif-phone14-r45-compile-only", pipeline)
        self.assertIn("expires: 72000", pipeline)
        self.assertIn("cancel-in-progress: false", pipeline)
        self.assertIn("claim_compile_only_request.py", pipeline)
        self.assertGreaterEqual(pipeline.count("mktemp -d /aif/.aif-r45-write-probe.XXXXXX"), 2)
        self.assertIn("builds/${CNB_BUILD_ID}", pipeline)
        self.assertNotIn("push:\n", pipeline)
        section = pipeline.split("api_trigger_aif_phone14_r45_compile_only:", 1)[1]
        self.assertLess(section.index("cnb_node_preflight.py"), section.index("claim_compile_only_request.py"))
        self.assertLess(section.index("mktemp -d /aif/.aif-r45-write-probe.XXXXXX"), section.index("claim_compile_only_request.py"))
        for forbidden in (
            "sign_and_collect.py",
            "compile_ctf_instance.py",
            "aif-release-keys",
            "aif-authorization",
            "aif-arm64-host-package",
        ):
            self.assertNotIn(forbidden, section)

    def test_formal_lane_remains_separate(self) -> None:
        formal = FORMAL_PIPELINE.read_text(encoding="utf-8")
        self.assertIn("api_trigger_aif_phone14_r45_formal_build", formal)
        self.assertIn("sign_and_collect.py", formal)
        self.assertNotIn("api_trigger_aif_phone14_r45_compile_only", formal)

    def test_collector_freezes_exact_non_promotable_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            product = root / "product"
            dist = root / "dist"
            evidence = root / "evidence"
            output = root / "release"
            product.mkdir()
            dist.mkdir()
            evidence.mkdir()
            for name in IMAGE_NAMES:
                (product / name).write_bytes(f"image:{name}".encode())
            with zipfile.ZipFile(dist / "aif_phone14-target_files-test.zip", "w") as archive:
                archive.writestr("META/misc_info.txt", "test")
            for name in EVIDENCE_NAMES:
                payload = f"evidence:{name}".encode()
                if name == "request_claim.json":
                    payload = json.dumps({
                        "schema_version": "aif.r45-compile-only-request-claim/v1",
                        "request_id": "r45co-" + "1" * 32,
                        "build_id": "cnb-test",
                        "pipeline_commit": "a" * 40,
                        "consumed_at": "2026-09-05T00:00:00Z",
                    }).encode()
                if name == "builder_preflight.json":
                    payload = json.dumps({"overall": {"result": "Passed"}}).encode()
                if name == "build_execution.json":
                    payload = json.dumps({
                        "schema_version": "aif.r45-compile-only-execution/v1",
                        "source_revision": "android-14.0.0_r45",
                        "build_id": "cnb-test",
                        "request_id": "r45co-" + "1" * 32,
                        "pipeline_commit": "a" * 40,
                        "result": "Passed",
                        "status": "Confirmed",
                        "promotion_eligible": False,
                    }).encode()
                (evidence / name).write_bytes(payload)

            manifest = collect(
                product_out=product,
                dist_dir=dist,
                evidence_dir=evidence,
                output_dir=output,
                build_root=root,
                contract_path=CONTRACT,
                pipeline_path=PIPELINE,
                build_id="cnb-test",
                request_id="r45co-" + "1" * 32,
                factory_commit="a" * 40,
                repository="owner/repo",
            )
            on_disk = json.loads((output / "AIF_R45_COMPILE_ONLY_MANIFEST.json").read_text())
            self.assertEqual(on_disk, manifest)
            self.assertEqual(manifest["compile_result"]["result"], "Passed")
            self.assertFalse(manifest["promotion_eligible"])
            self.assertEqual(manifest["signing"], "aosp_test_keys_not_release_keys")
            self.assertEqual(manifest["gates"]["keybox"]["result"], "NotRun")
            self.assertIn("images/super.img", manifest["files"])
            self.assertIn("support/unsigned_target_files.zip", manifest["files"])
            self.assertIn("support/build_contract.json", manifest["files"])
            self.assertIn("support/pipeline.yml", manifest["files"])
            self.assertIn("evidence/request_claim.json", manifest["files"])
            (product / "boot.img").write_bytes(b"changed-after-collection")
            self.assertEqual((output / "images/boot.img").read_bytes(), b"image:boot.img")
            with self.assertRaisesRegex(ValueError, "refusing to overwrite"):
                collect(
                    product_out=product,
                    dist_dir=dist,
                    evidence_dir=evidence,
                    output_dir=output,
                    build_root=root,
                    contract_path=CONTRACT,
                    pipeline_path=PIPELINE,
                    build_id="cnb-test",
                    request_id="r45co-" + "1" * 32,
                    factory_commit="a" * 40,
                    repository="owner/repo",
                )

    def test_collector_rejects_missing_partition(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            product = root / "product"
            dist = root / "dist"
            evidence = root / "evidence"
            product.mkdir()
            dist.mkdir()
            evidence.mkdir()
            for name in IMAGE_NAMES:
                if name != "super.img":
                    (product / name).write_bytes(b"image")
            with zipfile.ZipFile(dist / "target_files.zip", "w") as archive:
                archive.writestr("META/misc_info.txt", "test")
            for name in EVIDENCE_NAMES:
                payload = b"evidence"
                if name == "request_claim.json":
                    payload = json.dumps({
                        "schema_version": "aif.r45-compile-only-request-claim/v1",
                        "request_id": "r45co-" + "2" * 32,
                        "build_id": "cnb-test",
                        "pipeline_commit": "a" * 40,
                        "consumed_at": "2026-09-05T00:00:00Z",
                    }).encode()
                if name == "builder_preflight.json":
                    payload = json.dumps({"overall": {"result": "Passed"}}).encode()
                if name == "build_execution.json":
                    payload = json.dumps({
                        "schema_version": "aif.r45-compile-only-execution/v1",
                        "source_revision": "android-14.0.0_r45",
                        "build_id": "cnb-test",
                        "request_id": "r45co-" + "2" * 32,
                        "pipeline_commit": "a" * 40,
                        "result": "Passed",
                        "status": "Confirmed",
                        "promotion_eligible": False,
                    }).encode()
                (evidence / name).write_bytes(payload)
            with self.assertRaisesRegex(ValueError, "super.img"):
                collect(
                    product_out=product,
                    dist_dir=dist,
                    evidence_dir=evidence,
                    output_dir=root / "release",
                    build_root=root,
                    contract_path=CONTRACT,
                    pipeline_path=PIPELINE,
                    build_id="cnb-test",
                    request_id="r45co-" + "2" * 32,
                    factory_commit="a" * 40,
                    repository="owner/repo",
                )

    def test_request_claim_rejects_replay_and_uses_isolated_build_root(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            request_id = "r45co-" + "3" * 32
            payload = claim(
                root=root,
                request_id=request_id,
                build_id="cnb-test-001",
                pipeline_commit="a" * 40,
            )
            self.assertEqual(payload["request_id"], request_id)
            self.assertTrue((root / "builds/cnb-test-001/request_claim.json").is_file())
            with self.assertRaisesRegex(ValueError, "already consumed"):
                claim(
                    root=root,
                    request_id=request_id,
                    build_id="cnb-test-002",
                    pipeline_commit="a" * 40,
                )

    def test_collector_rejects_symlinked_partition(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            product = root / "product"
            dist = root / "dist"
            evidence = root / "evidence"
            product.mkdir()
            dist.mkdir()
            evidence.mkdir()
            outside = root / "outside.img"
            outside.write_bytes(b"outside")
            for name in IMAGE_NAMES:
                if name == "boot.img":
                    (product / name).symlink_to(outside)
                else:
                    (product / name).write_bytes(b"image")
            with zipfile.ZipFile(dist / "target_files.zip", "w") as archive:
                archive.writestr("META/misc_info.txt", "test")
            for name in EVIDENCE_NAMES:
                payload = b"evidence"
                if name == "request_claim.json":
                    payload = json.dumps({
                        "schema_version": "aif.r45-compile-only-request-claim/v1",
                        "request_id": "r45co-" + "4" * 32,
                        "build_id": "cnb-test",
                        "pipeline_commit": "a" * 40,
                        "consumed_at": "2026-09-05T00:00:00Z",
                    }).encode()
                if name == "builder_preflight.json":
                    payload = json.dumps({"overall": {"result": "Passed"}}).encode()
                if name == "build_execution.json":
                    payload = json.dumps({
                        "schema_version": "aif.r45-compile-only-execution/v1",
                        "source_revision": "android-14.0.0_r45",
                        "build_id": "cnb-test",
                        "request_id": "r45co-" + "4" * 32,
                        "pipeline_commit": "a" * 40,
                        "result": "Passed",
                        "status": "Confirmed",
                        "promotion_eligible": False,
                    }).encode()
                (evidence / name).write_bytes(payload)
            self.assertTrue((product / "boot.img").is_symlink())
            with self.assertRaisesRegex(ValueError, "boot.img"):
                collect(
                    product_out=product,
                    dist_dir=dist,
                    evidence_dir=evidence,
                    output_dir=root / "release",
                    build_root=root,
                    contract_path=CONTRACT,
                    pipeline_path=PIPELINE,
                    build_id="cnb-test",
                    request_id="r45co-" + "4" * 32,
                    factory_commit="a" * 40,
                    repository="owner/repo",
                )


if __name__ == "__main__":
    unittest.main()
