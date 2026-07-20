#!/usr/bin/env python3
"""Verify the AIF Stable AIDL Power service integration contract."""

from __future__ import annotations

import json
import pathlib
import unittest
import xml.etree.ElementTree as ET


ROOT = pathlib.Path(__file__).resolve().parents[1]


class AifPowerProviderContractTest(unittest.TestCase):
    def test_v5_service_and_binary_contract(self) -> None:
        manifest = ET.parse(ROOT / "aif-power-service.xml").getroot()
        hal = manifest.find("hal")
        self.assertIsNotNone(hal)
        self.assertEqual(hal.attrib["format"], "aidl")
        self.assertEqual(hal.findtext("name"), "android.hardware.power")
        self.assertEqual(hal.findtext("version"), "5")
        self.assertEqual(hal.findtext("fqname"), "IPower/default")

        blueprint = (ROOT / "Android.bp").read_text(encoding="utf-8")
        init = (ROOT / "aif-power-service.rc").read_text(encoding="utf-8")
        self.assertIn('name: "aif-power-service"', blueprint)
        self.assertIn('defaults: ["android.hardware.power-ndk_shared"]', blueprint)
        self.assertIn('stem: "android.hardware.power-service.aif"', blueprint)
        self.assertIn("/vendor/bin/hw/android.hardware.power-service.aif", init)

    def test_all_v5_methods_are_implemented_without_fake_capabilities(self) -> None:
        header = (ROOT / "AifPower.h").read_text(encoding="utf-8")
        implementation = (ROOT / "AifPower.cpp").read_text(encoding="utf-8")
        for method in (
            "setMode",
            "isModeSupported",
            "setBoost",
            "isBoostSupported",
            "createHintSession",
            "getHintSessionPreferredRate",
            "createHintSessionWithConfig",
            "getSessionChannel",
            "closeSessionChannel",
        ):
            self.assertIn(method, header)
            self.assertIn(f"AifPower::{method}", implementation)
        self.assertGreaterEqual(implementation.count("*aidlReturn = false"), 2)
        self.assertGreaterEqual(implementation.count("return unsupported()"), 4)
        self.assertNotIn("FIXED_PERFORMANCE", implementation)

    def test_contract_keeps_runtime_and_vts_unpassed(self) -> None:
        contract = json.loads(
            (ROOT / "INTEGRATION_CONTRACT.json").read_text(encoding="utf-8")
        )
        self.assertEqual(contract["aidl_version"], 5)
        self.assertEqual(
            contract["service_instance"], "android.hardware.power.IPower/default"
        )
        self.assertIn(
            "android.hardware.power-service.example",
            contract["removed_product_packages"],
        )
        self.assertEqual(
            contract["required_sepolicy_contract"]["service_domain"],
            "hal_aif_power",
        )
        self.assertEqual(
            contract["vts"],
            {
                "result": "NotRun",
                "status": "Unknown",
                "known_requirement": (
                    "FIXED_PERFORMANCE requires a real controllable performance backend"
                ),
            },
        )
        self.assertTrue(contract["double_registration_forbidden"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
