from __future__ import annotations

import copy
import json
import unittest
from pathlib import Path

from .g7_g12_gate import evaluate_contract, evaluate_g7_evidence, evaluate_g12_evidence


HERE = Path(__file__).resolve().parent


class GateContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.contract = json.loads((HERE / "build_contract.json").read_text(encoding="utf-8"))

    def test_repository_contract_separates_g7_and_g12(self):
        report = evaluate_contract(self.contract)
        self.assertEqual(report["overall"]["result"], "Passed")
        self.assertEqual(report["g7"]["redroid_result"], "NotApplicable")
        self.assertEqual(report["g7"]["canonical_result"], "NotRun")
        self.assertEqual(report["g12"]["runtime_result"], "NotRun")

    def test_redroid_cannot_claim_g7(self):
        contract = copy.deepcopy(self.contract)
        contract["gates"]["eligible"].append("G7")
        self.assertEqual(evaluate_contract(contract)["overall"]["result"], "Failed")

    def test_canonical_g7_requirements_fail_closed(self):
        contract = copy.deepcopy(self.contract)
        contract["integrity"]["canonical_requirements"]["build_tags"] = "test-keys"
        self.assertEqual(evaluate_contract(contract)["overall"]["result"], "Failed")


class RuntimeEvidenceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.contract = json.loads((HERE / "build_contract.json").read_text(encoding="utf-8"))
        self.identity = "registry.invalid/aif@sha256:" + "a" * 64

    def test_cuttlefish_g7_evidence_passes_only_complete_contract(self):
        evidence = {
            "canonical_identity": self.identity,
            "runtime": "cuttlefish_arm64_kvm",
            "guest_architecture": "arm64",
            "build_variant": "user",
            "build_tags": "release-keys",
            "selinux_mode": "Enforcing",
            "immutable_partitions": ["system", "system_ext", "product", "vendor", "odm"],
            "independent_guest_boot_chain": True,
            "avb_positive": True,
            "avb_tamper_negative": True,
        }
        self.assertEqual(evaluate_g7_evidence(self.contract, evidence)["overall"]["result"], "Passed")
        evidence["avb_tamper_negative"] = False
        self.assertEqual(evaluate_g7_evidence(self.contract, evidence)["overall"]["result"], "Failed")

    def g12_evidence(self) -> dict[str, object]:
        return {
            "canonical_identity": self.identity,
            "runtime": "redroid_container",
            "architecture": "arm64",
            "gpu": {
                "mode": "host",
                "render_nodes": ["/dev/dri/renderD128"],
                "hardware_accelerated": True,
                "egl_renderer": "Virtio-GPU",
                "gles_renderer": "Mesa VirGL",
                "vulkan_device": "Virtio-GPU Vulkan",
            },
            "display": {
                "width": 1080,
                "height": 2400,
                "dpi": 420,
                "observed_refresh_rate_hz": 60.0,
            },
        }

    def test_host_gpu_60hz_passes_g12(self):
        self.assertEqual(
            evaluate_g12_evidence(self.contract, self.g12_evidence())["overall"]["result"],
            "Passed",
        )

    def test_swiftshader_never_passes_g12(self):
        evidence = self.g12_evidence()
        evidence["gpu"]["egl_renderer"] = "Google SwiftShader"  # type: ignore[index]
        report = evaluate_g12_evidence(self.contract, evidence)
        self.assertEqual(report["overall"]["result"], "Failed")
        self.assertIn("gpu.software_renderer_absent", report["overall"]["failed_checks"])

    def test_30hz_or_missing_render_node_fails_g12(self):
        evidence = self.g12_evidence()
        evidence["display"]["observed_refresh_rate_hz"] = 30.0  # type: ignore[index]
        evidence["gpu"]["render_nodes"] = []  # type: ignore[index]
        report = evaluate_g12_evidence(self.contract, evidence)
        self.assertEqual(report["overall"]["result"], "Failed")
        self.assertIn("display.refresh_rate", report["overall"]["failed_checks"])
        self.assertIn("gpu.render_node", report["overall"]["failed_checks"])


if __name__ == "__main__":
    unittest.main()
