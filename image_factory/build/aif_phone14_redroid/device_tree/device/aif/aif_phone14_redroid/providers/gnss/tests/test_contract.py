#!/usr/bin/env python3
"""Compile the pure route model and verify the Android provider contract."""

from __future__ import annotations

import pathlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET


ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import patch_upstream_example  # noqa: E402


class GnssProviderContractTest(unittest.TestCase):
    def test_route_model_compiles_and_runs(self) -> None:
        compiler = shutil.which("c++") or shutil.which("clang++")
        self.assertIsNotNone(compiler, "a C++17 compiler is required")
        with tempfile.TemporaryDirectory(prefix="aif-gnss-test-") as directory:
            binary = pathlib.Path(directory) / "route_model_test"
            subprocess.run(
                [
                    compiler,
                    "-std=c++17",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-I",
                    str(ROOT),
                    str(ROOT / "RouteModel.cpp"),
                    str(ROOT / "tests" / "route_model_test.cpp"),
                    "-o",
                    str(binary),
                ],
                check=True,
            )
            completed = subprocess.run(
                [str(binary), str(ROOT / "gnss_route.csv")],
                check=True,
                capture_output=True,
                text=True,
            )
            self.assertEqual(completed.stdout.strip(), "GNSS_ROUTE_MODEL_PASS")

    def test_upstream_stable_aidl_contract(self) -> None:
        manifest = ET.parse(ROOT / "upstream-gnss-default.xml").getroot()
        self.assertEqual(manifest.findtext("./hal/name"), "android.hardware.gnss")
        self.assertEqual(manifest.findtext("./hal/version"), "3")
        self.assertEqual(manifest.findtext("./hal/interface/name"), "IGnss")
        self.assertEqual(manifest.findtext("./hal/interface/instance"), "default")

        blueprint = (ROOT / "Android.bp").read_text(encoding="utf-8")
        route_source = (ROOT / "AifGnssRouteSource.cpp").read_text(encoding="utf-8")
        rc = (ROOT / "upstream-gnss-default.rc").read_text(encoding="utf-8")
        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn('"android.hardware.gnss-V3-ndk"', blueprint)
        self.assertIn("vendor_available: true", blueprint)
        self.assertIn('"-fexceptions"', blueprint)
        self.assertNotIn("aif-gnss-service", blueprint)
        self.assertNotIn("vendor: true", blueprint.split("prebuilt_etc", 1)[0])
        self.assertIn("IGnssCallback::GnssSvInfo", route_source)
        self.assertIn("elapsedRealtimeNano", route_source)
        self.assertIn("system_clock", route_source)
        self.assertIn("com.android.hardware.gnss", readme)
        self.assertIn("sole", readme)
        self.assertIn("user nobody", rc)

    def test_pinned_upstream_patch_contract(self) -> None:
        header_fixture = (
            '#include "GnssPowerIndication.h"\n'
            "class Gnss {\n"
            "    mutable std::mutex mMutex;\n"
            "};\n"
        )
        patched_header = patch_upstream_example.patch_header(header_fixture)
        self.assertIn('#include "AifGnssRouteSource.h"', patched_header)
        self.assertIn("mAifRouteSource", patched_header)

        cpp_fixture = (
            "constexpr int TTFF_MILLIS = 2200;\n"
            "Gnss::Gnss() : mMinIntervalMs(1000), mFirstFixReceived(false) {}\n"
            "    IGnssCallback::GnssSystemInfo systemInfo = {\n"
            "            .yearOfHw = 2022,\n"
            '            .name = "Google, Cuttlefish, AIDL v3",\n'
            "    };\n"
            "std::unique_ptr<GnssLocation> Gnss::getLocationFromHW() {\n"
            "    if (!::android::hardware::gnss::common::ReplayUtils::hasFixedLocationDeviceFile()) {\n"
            "        return nullptr;\n"
            "    }\n"
            "    std::string inputStr =\n"
            "            ::android::hardware::gnss::common::DeviceFileReader::Instance().getLocationData();\n"
            "    return ::android::hardware::gnss::common::FixLocationParser::getLocationFromInputStr(inputStr);\n"
            "}\n"
            "    mIsActive = true;\n"
            "    mThreadBlocker.reset();\n"
            "        auto svStatus = filterBlocklistedSatellites(Utils::getMockSvInfoList());\n"
        )
        patched_cpp = patch_upstream_example.patch_cpp(cpp_fixture)
        self.assertIn("kAifRoutePath", patched_cpp)
        self.assertIn("mAifRouteSource->location()", patched_cpp)
        self.assertIn("mAifRouteSource->satellites()", patched_cpp)
        self.assertIn('AIF software GNSS provider', patched_cpp)
        self.assertNotIn('Google, Cuttlefish', patched_cpp)
        self.assertNotIn("Utils::getMockSvInfoList()", patched_cpp)

        blueprint_fixture = (
            'name: "android.hardware.gnss-service.example",\n'
            'name: "com.android.hardware.gnss",\n'
            'shared_libs: [\n'
            '        "android.hardware.gnss-V3-ndk",\n'
            ']\n'
            "static_libs: [\n"
            '        "android.hardware.gnss@common-default-lib",\n'
            "],\n"
        )
        patched_blueprint = patch_upstream_example.patch_blueprint(blueprint_fixture)
        self.assertIn('"libaif-gnss-route-source"', patched_blueprint)

        with self.assertRaises(ValueError):
            patch_upstream_example.patch_cpp(
                'constexpr char kAifRoutePath[] = "/vendor/etc/aif/gnss_route.csv";\n'
            )

    def test_reproducible_integration_contract(self) -> None:
        contract = json.loads(
            (ROOT / "INTEGRATION_CONTRACT.json").read_text(encoding="utf-8")
        )
        self.assertEqual(
            contract["required_product_packages"],
            ["com.android.hardware.gnss", "aif-gnss-route-config"],
        )
        self.assertEqual(len(contract["managed_upstream_files"]), 3)
        self.assertTrue(contract["cached_source_policy"]["exact_head_restore_before_patch"])
        self.assertTrue(contract["cached_source_policy"]["include_in_managed_source_seal"])
        self.assertEqual(contract["gate"], {"name": "G14", "result": "NotRun", "status": "Unknown"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
