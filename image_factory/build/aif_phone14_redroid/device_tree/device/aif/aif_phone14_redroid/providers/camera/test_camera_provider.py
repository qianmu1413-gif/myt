#!/usr/bin/env python3
"""Local, no-AOSP preflight for the AIF camera provider source contract."""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path


HERE = Path(__file__).resolve().parent


class CameraProviderContractTest(unittest.TestCase):
    def test_frame_pattern_changes_and_is_host_compilable(self) -> None:
        compiler = shutil.which("c++") or shutil.which("clang++")
        self.assertIsNotNone(compiler, "a host C++ compiler is required")
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / "frame-pattern-test"
            subprocess.run(
                [
                    compiler,
                    "-std=c++17",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    str(HERE / "AifFramePattern.cpp"),
                    str(HERE / "AifFramePattern_test.cpp"),
                    "-o",
                    str(binary),
                ],
                check=True,
            )
            subprocess.run([str(binary)], check=True)

    def test_provider_has_two_stable_facing_factories(self) -> None:
        source = (HERE / "list_aif_cameras.cpp").read_text(encoding="utf-8")
        self.assertEqual(source.count("make_unique<AifVirtualCamera>"), 2)
        self.assertIn("AifVirtualCamera>(true)", source)
        self.assertIn("AifVirtualCamera>(false)", source)

    def test_runtime_sources_have_no_external_camera_transport(self) -> None:
        forbidden = (
            "qemu_pipe",
            "qemud",
            "libqemupipe",
            "libvsock",
            "/dev/video",
            "videodev2",
            "gralloc_cb",
        )
        runtime_files = [
            path
            for path in HERE.iterdir()
            if path.suffix in {".cpp", ".h", ".bp", ".rc", ".xml"}
            and path.name != "test_camera_provider.py"
        ]
        combined = "\n".join(
            path.read_text(encoding="utf-8") for path in runtime_files
        )
        for token in forbidden:
            self.assertNotIn(token, combined)

    def test_blueprint_sources_exist(self) -> None:
        blueprint = (HERE / "Android.bp").read_text(encoding="utf-8")
        srcs = re.findall(r'^\s+"([^\"]+\.(?:cpp|c))",$', blueprint, re.MULTILINE)
        self.assertTrue(srcs)
        for source in srcs:
            self.assertTrue((HERE / source).is_file(), source)

    def test_aidl_instance_matches_registration(self) -> None:
        manifest = ET.parse(HERE / "android.hardware.camera.provider.aif.xml")
        instances = [node.text for node in manifest.findall(".//instance")]
        self.assertEqual(instances, ["internal/0"])
        registration = (HERE / "service_entry.cpp").read_text(encoding="utf-8")
        self.assertIn('"/internal/0"', registration)

    def test_only_implemented_camera_features_are_declared(self) -> None:
        permissions = ET.parse(HERE / "aif-camera-feature-permission.xml")
        features = {node.attrib["name"] for node in permissions.findall("feature")}
        self.assertEqual(
            features,
            {
                "android.hardware.camera",
                "android.hardware.camera.any",
                "android.hardware.camera.front",
            },
        )
        self.assertNotIn("android.hardware.camera.flash", features)
        self.assertNotIn("android.hardware.camera.raw", features)

    def test_jpeg_blob_is_bounded_and_written_before_unlock(self) -> None:
        source = (HERE / "HwCamera.cpp").read_text(encoding="utf-8")
        self.assertIn(
            "jpegBufferSize <= sizeof(struct camera3_jpeg_blob)", source
        )
        self.assertLess(source.index("memcpy("), source.index("gbm.unlock(jpegBuffer)"))

    def test_stream_metadata_is_owned_and_session_close_is_serialized(self) -> None:
        cache = (HERE / "CachedStreamBuffer.h").read_text(encoding="utf-8")
        session_h = (HERE / "CameraDeviceSession.h").read_text(encoding="utf-8")
        session_cpp = (HERE / "CameraDeviceSession.cpp").read_text(encoding="utf-8")
        self.assertIn("std::shared_ptr<const void> mStreamInfo", cache)
        self.assertNotIn("const void* mStreamInfoPtr", cache)
        self.assertIn("std::mutex mApiMutex", session_h)
        self.assertIn("bool mClosed = false", session_h)
        self.assertIn("if (mClosed)", session_cpp)

if __name__ == "__main__":
    unittest.main()
