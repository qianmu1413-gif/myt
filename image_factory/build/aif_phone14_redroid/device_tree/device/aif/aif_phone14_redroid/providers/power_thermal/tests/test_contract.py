#!/usr/bin/env python3
"""Compile the power model and verify the Health/Thermal service contract."""

from __future__ import annotations

import pathlib
import json
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET


ROOT = pathlib.Path(__file__).resolve().parents[1]


class PowerThermalProviderContractTest(unittest.TestCase):
    def test_model_compiles_and_runs(self) -> None:
        compiler = shutil.which("c++") or shutil.which("clang++")
        self.assertIsNotNone(compiler, "a C++17 compiler is required")
        with tempfile.TemporaryDirectory(prefix="aif-power-test-") as directory:
            binary = pathlib.Path(directory) / "power_thermal_model_test"
            subprocess.run(
                [
                    compiler,
                    "-std=c++17",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-I",
                    str(ROOT),
                    str(ROOT / "PowerThermalModel.cpp"),
                    str(ROOT / "tests" / "power_thermal_model_test.cpp"),
                    "-o",
                    str(binary),
                ],
                check=True,
            )
            completed = subprocess.run(
                [str(binary), str(ROOT / "power_thermal.conf")],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.stdout.strip(), "POWER_THERMAL_MODEL_PASS")

    def test_aidl_and_dynamic_input_contract(self) -> None:
        manifest = ET.parse(ROOT / "aif-environment-service.xml").getroot()
        hals = {
            hal.findtext("name"): (hal.findtext("version"), hal.findtext("fqname"))
            for hal in manifest.findall("hal")
        }
        self.assertEqual(hals["android.hardware.health"], ("3", "IHealth/default"))
        self.assertEqual(hals["android.hardware.thermal"], ("2", "IThermal/default"))

        blueprint = (ROOT / "Android.bp").read_text(encoding="utf-8")
        runtime = (ROOT / "EnvironmentRuntime.cpp").read_text(encoding="utf-8")
        health = (ROOT / "AifHealth.cpp").read_text(encoding="utf-8")
        thermal = (ROOT / "AifThermal.cpp").read_text(encoding="utf-8")
        main = (ROOT / "main.cpp").read_text(encoding="utf-8")
        self.assertIn('"android.hardware.health-V3-ndk"', blueprint)
        self.assertIn('"android.hardware.thermal-V2-ndk"', blueprint)
        self.assertNotIn('"android.hardware.health-V2-ndk"', blueprint)
        self.assertNotIn('"android.hardware.thermal-V1-ndk"', blueprint)
        shared_section = blueprint.split("shared_libs:", 1)[1]
        self.assertIn('"android.hardware.health-V3-ndk"', shared_section)
        self.assertIn('"android.hardware.thermal-V2-ndk"', shared_section)
        self.assertIn('"-fexceptions"', blueprint)
        self.assertIn("/proc/loadavg", runtime)
        self.assertIn("persist.vendor.aif.power.scenario", runtime)
        self.assertIn("state->inFlight", runtime)
        self.assertIn("mObserverIdle.wait", runtime)
        self.assertIn("batteryPresent = true", health)
        self.assertIn("EX_UNSUPPORTED_OPERATION", health)
        self.assertIn("TemperatureType::CPU", thermal)
        self.assertIn("TemperatureType::BATTERY", thermal)
        self.assertIn("TemperatureType::SKIN", thermal)
        self.assertIn("registerCoolingDeviceChangedCallbackWithType", thermal)
        self.assertIn("unregisterCoolingDeviceChangedCallback", thermal)
        self.assertIn("notifyCoolingDeviceChanged", thermal)
        self.assertIn("powerLimitMw", thermal)
        self.assertIn("timeWindowMs", thermal)
        self.assertIn("BatteryStatus::NOT_CHARGING", health)
        self.assertIn("BatteryChargingState::TOO_HOT", health)
        self.assertIn("BatteryChargingPolicy::DEFAULT", health)
        self.assertIn("IHealth::STATUS_CALLBACK_DIED", health)
        self.assertGreaterEqual(health.count("EX_UNSUPPORTED_OPERATION"), 3)
        self.assertNotIn("vrThrottlingThreshold", thermal)
        self.assertNotIn("test temperature sensor", thermal.lower())
        self.assertIn("/vendor/etc/aif/power_thermal.conf", main)
        self.assertNotIn("fallback", main.lower())
        self.assertIn("ABinderProcess_setThreadPoolMaxThreadCount(2)", main)
        self.assertIn("ABinderProcess_startThreadPool", main)

    def test_legacy_services_must_be_replaced(self) -> None:
        contract = json.loads(
            (ROOT / "INTEGRATION_CONTRACT.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            contract["required_product_packages"],
            ["aif-environment-service", "aif-power-thermal-config"],
        )
        self.assertIn(
            "android.hardware.health-service.example",
            contract["removed_product_packages"],
        )
        self.assertIn(
            "android.hardware.thermal@2.0-service.mock",
            contract["removed_product_packages"],
        )
        self.assertTrue(contract["double_registration_forbidden"])
        self.assertEqual(
            contract["aidl_versions"],
            {"android.hardware.health": 3, "android.hardware.thermal": 2},
        )
        self.assertEqual(
            contract["callback_death_recipient"],
            {
                "result": "NotRun",
                "status": "Unknown",
                "failed_transaction_cleanup": True,
            },
        )
        self.assertIn(
            "service_restart_state_persistence",
            contract["unpassed_lifecycle_requirements"],
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
