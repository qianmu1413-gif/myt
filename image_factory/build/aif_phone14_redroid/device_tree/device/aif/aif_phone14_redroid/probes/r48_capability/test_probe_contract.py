#!/usr/bin/env python3
"""Static contract checks for the install-on-demand R48 probe APK."""

from __future__ import annotations

import re
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


HERE = Path(__file__).resolve().parent
ROOT = next(parent for parent in HERE.parents if (parent / ".git").exists())
PRODUCT = HERE.parents[1] / "aif_phone14_redroid.mk"
WORKFLOW = ROOT / ".cnb/aif_redroid_build.yml"


class CapabilityProbeContractTests(unittest.TestCase):
    def test_android_test_is_not_bundled_in_product(self) -> None:
        blueprint = (HERE / "Android.bp").read_text(encoding="utf-8")
        product = PRODUCT.read_text(encoding="utf-8")
        self.assertIn('android_test {', blueprint)
        self.assertIn('name: "AifR48CapabilityProbe"', blueprint)
        self.assertIn('sdk_version: "test_current"', blueprint)
        self.assertNotIn("AifR48CapabilityProbe", product)

    def test_manifest_is_camera_only_test_instrumentation(self) -> None:
        manifest = ET.parse(HERE / "AndroidManifest.xml").getroot()
        android = "{http://schemas.android.com/apk/res/android}"
        permissions = {
            node.attrib[android + "name"] for node in manifest.findall("uses-permission")
        }
        self.assertEqual(permissions, {"android.permission.CAMERA"})
        instrumentation = manifest.find("instrumentation")
        self.assertIsNotNone(instrumentation)
        self.assertEqual(
            instrumentation.attrib[android + "targetPackage"],
            "com.imagefactory.r48.capabilityprobe",
        )
        application = manifest.find("application")
        self.assertEqual(application.attrib[android + "testOnly"], "true")

    def test_source_reads_real_camera2_buffers(self) -> None:
        source = next((HERE / "src").rglob("CapabilityProbeInstrumentation.java")).read_text(
            encoding="utf-8"
        )
        required = (
            "CameraCharacteristics.LENS_FACING_BACK",
            "CameraCharacteristics.LENS_FACING_FRONT",
            "ImageFormat.YUV_420_888",
            "ImageFormat.JPEG",
            "ImageReader.newInstance",
            "FRAME_COUNT = 3",
            "image.getTimestamp()",
            "image.getPlanes()",
            "plane.getRowStride()",
            "plane.getPixelStride()",
            'MessageDigest.getInstance("SHA-256")',
            "BitmapFactory.decodeByteArray",
            'frame.put("decoder_succeeded"',
            'stream.put("allocation_succeeded"',
            'result.putString("AIF_R48_EVIDENCE_B64"',
            '"aif.r48-capability-evidence/v1"',
        )
        for token in required:
            self.assertIn(token, source)
        self.assertRegex(source, r"request\.addTarget\(yuvReader\.getSurface\(\)\)")
        self.assertRegex(source, r"request\.addTarget\(jpegReader\.getSurface\(\)\)")

    def test_probe_has_no_business_or_identity_surface(self) -> None:
        combined = "\n".join(
            path.read_text(encoding="utf-8")
            for path in HERE.rglob("*")
            if path.is_file() and path.suffix in {".java", ".xml", ".bp"}
        ).lower()
        for forbidden in (
            "xiaohongshu",
            "account",
            "imei",
            "subscriber",
            "build.prop",
            "setprop",
            "screenshot",
        ):
            self.assertNotIn(forbidden, combined)

    def test_cnb_component_lane_builds_and_preserves_probe_only_as_evidence(self) -> None:
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("m -j24", workflow)
        self.assertIn("AifR48CapabilityProbe", workflow)
        self.assertIn("aif_r48_capability_probe_apk.sha256", workflow)
        self.assertIn("AifR48CapabilityProbe.apk", workflow)
        self.assertNotRegex(
            workflow,
            re.compile(r"tar -tf[^\n]*AifR48CapabilityProbe", re.IGNORECASE),
        )


if __name__ == "__main__":
    unittest.main()
