#!/usr/bin/env python3
"""Local, no-AOSP preflight for the AIF camera provider source contract."""

from __future__ import annotations

import json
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

    def test_private_yuv_and_jpeg_streams_have_real_capture_paths(self) -> None:
        source = (HERE / "AifVirtualCamera.cpp").read_text(encoding="utf-8")
        override = source[
            source.index("AifVirtualCamera::overrideStreamParams") :
            source.index("bool AifVirtualCamera::configure")
        ]
        advertised = source[
            source.index("AifVirtualCamera::getSupportedPixelFormats") :
            source.index("AifVirtualCamera::getSupportedResolutions")
        ]
        resolutions = source[
            source.index("AifVirtualCamera::getSupportedResolutions") :
            source.index("AifVirtualCamera::getMinFrameDurationNs")
        ]
        self.assertIn("case PixelFormat::IMPLEMENTATION_DEFINED", override)
        self.assertIn("return {PixelFormat::RGBA_8888", override)
        self.assertIn("case PixelFormat::YCBCR_420_888", override)
        self.assertIn("return {PixelFormat::YCBCR_420_888", override)
        self.assertIn("PixelFormat::YCBCR_420_888", advertised)
        self.assertIn("{1280, 720}", resolutions)
        self.assertNotIn("{1920, 1080}", resolutions)
        self.assertIn("captureFrameRgba", source)
        self.assertIn("captureFrameYuv", source)
        self.assertIn("lockYCbCr", source)
        self.assertIn("image.ystride", source)
        self.assertIn("image.cstride", source)
        self.assertIn("image.chroma_step", source)
        self.assertIn("isValidYuv420Layout", (HERE / "AifFramePattern.cpp").read_text())

        lineage = json.loads((HERE / "UPSTREAM_SOURCE.json").read_text())
        compatibility = lineage["runtime_compatibility"]
        self.assertEqual(compatibility["guest_gralloc"], "gralloc.redroid")
        self.assertEqual(
            compatibility["implementation_defined_override"], "RGBA_8888"
        )
        self.assertEqual(
            compatibility["explicit_ycbcr_420_888"],
            "source_staged_runtime_not_run",
        )

    def test_backward_compatible_stream_contract_uses_limited_level(self) -> None:
        metadata = (HERE / "CameraDevice.cpp").read_text(encoding="utf-8")
        self.assertIn("ANDROID_INFO_SUPPORTED_HARDWARE_LEVEL_LIMITED", metadata)
        self.assertNotIn("ANDROID_INFO_SUPPORTED_HARDWARE_LEVEL_LEGACY", metadata)

        source = (HERE / "AifVirtualCamera.cpp").read_text(encoding="utf-8")
        formats = source[
            source.index("AifVirtualCamera::getSupportedPixelFormats") :
            source.index("AifVirtualCamera::getSupportedResolutions")
        ]
        self.assertIn("PixelFormat::BLOB", formats)
        self.assertIn("PixelFormat::IMPLEMENTATION_DEFINED", formats)
        self.assertIn("PixelFormat::YCBCR_420_888", formats)
        self.assertIn("SYSTEM_TIME_BOOTTIME", source)
        self.assertIn("ANDROID_SENSOR_INFO_TIMESTAMP_SOURCE_REALTIME", metadata)
        for metadata_key in (
            "ANDROID_SCALER_AVAILABLE_STREAM_CONFIGURATIONS",
            "ANDROID_SCALER_AVAILABLE_MIN_FRAME_DURATIONS",
            "ANDROID_SCALER_AVAILABLE_STALL_DURATIONS",
        ):
            self.assertIn(metadata_key, metadata)
        self.assertIn("getSupportedPixelFormats()", metadata)
        session = (HERE / "CameraDeviceSession.cpp").read_text(encoding="utf-8")
        self.assertIn("getSupportedResolutions()", session)
        self.assertIn("getMaxNumOutputStreams()", session)
        self.assertEqual(session.count("CLOCK_BOOTTIME"), 3)
        self.assertNotIn("CLOCK_MONOTONIC", session)
        self.assertIn("metadataSetShutterTimestamp(&metadata, shutterTimestampNs)", session)

    def test_media_profiles_cover_both_cameras_and_product_copy(self) -> None:
        root = ET.parse(HERE / "media_profiles_V1_0.xml").getroot()
        cameras = {
            node.attrib["cameraId"]: node
            for node in root.findall("CamcorderProfiles")
        }
        self.assertEqual(set(cameras), {"0", "1"})
        for camera_id, camera in cameras.items():
            profiles = camera.findall("EncoderProfile")
            qualities = {profile.attrib["quality"] for profile in profiles}
            self.assertTrue({"low", "high", "480p", "720p"} <= qualities)
            for profile in profiles:
                video = profile.find("Video")
                audio = profile.find("Audio")
                self.assertIsNotNone(video, camera_id)
                self.assertIsNotNone(audio, camera_id)
                self.assertEqual(video.attrib["codec"], "h264")
                self.assertLessEqual(int(video.attrib["width"]), 1280)
                self.assertLessEqual(int(video.attrib["height"]), 720)
                self.assertEqual(audio.attrib["codec"], "aac")

        product = (HERE.parents[1] / "aif_phone14_redroid.mk").read_text()
        self.assertIn(
            "providers/camera/media_profiles_V1_0.xml:"
            "$(TARGET_COPY_OUT_VENDOR)/etc/media_profiles_V1_0.xml",
            product,
        )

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
