#!/usr/bin/env python3
"""Pure parsing and verdict tests for the R48 capability runtime validator."""

from __future__ import annotations

import hashlib
import base64
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock


MODULE_PATH = Path(__file__).with_name("validate_r48_capabilities.py")
SPEC = importlib.util.spec_from_file_location("aif_r48_capabilities", MODULE_PATH)
gate = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(gate)


def capture(text: str, returncode: int | None = 0, elapsed: int = 1) -> dict[str, object]:
    return {
        "returncode": returncode,
        "stdout": text,
        "stderr": "",
        "command": [],
        "collected_monotonic_ns": elapsed,
    }


def make_imei(body: str) -> str:
    assert len(body) == 14 and body.isdigit()
    total = 0
    for index, character in enumerate(body):
        digit = int(character)
        if index % 2 == 1:
            digit *= 2
            digit = digit // 10 + digit % 10
        total += digit
    return body + str((10 - total % 10) % 10)


IMEIS = [make_imei("49015420323751"), make_imei("35693803564380")]
IDENTITY_HASH = "b" * 64


def deployment() -> dict[str, object]:
    return {
        "schema_version": "aif.instance-deployment-input/v1",
        "instance": {
            "identity": {
                "imeis": IMEIS,
                "identity_sha256": IDENTITY_HASH,
            }
        },
    }


def modem() -> dict[str, object]:
    return {
        "schema_version": "aif.cuttlefish-modem-identity/v1",
        "identity_sha256": IDENTITY_HASH,
        "modems": [
            {"modem_id": 0, "imei": IMEIS[0]},
            {"modem_id": 1, "imei": IMEIS[1]},
        ],
    }


def all_services() -> str:
    instances = [
        gate.CAMERA_INTERFACE,
        gate.GNSS_INTERFACE,
        gate.HEALTH_INTERFACE,
        gate.THERMAL_INTERFACE,
        gate.POWER_INTERFACE,
        *gate.RADIO_INTERFACES,
    ]
    return "\n".join(f"{index}\t{value}: [descriptor]" for index, value in enumerate(instances))


def base_report() -> dict[str, object]:
    names = (
        "operator_sim_spn",
        "data_call",
        "cellular_network_agent",
        "dns",
        "tcp_connectivity",
        "timezone_nitz",
    )
    return {"checks": {name: {"status": "Passed"} for name in names}}


def g11_captures(modem_hash: str = "a" * 64) -> dict[str, object]:
    framework = (
        f"AIF_SLOT_0_BEGIN\nDevice IMEI: {IMEIS[0]}\nAIF_SLOT_0_END\n"
    )
    return {
        "services": capture(all_services()),
        "framework_imei": capture(framework),
        "runtime_modem_manifest_hash": capture(f"{modem_hash}  /data/vendor/aif/modem/aif_modem_identity.json\n"),
        "radio_log": capture(
            f"RILJ: > GET_IMEI slot0\nRILJ: < GET_IMEI {IMEIS[0]}\n"
        ),
    }


def minimal_jpeg(width: int, height: int, salt: int) -> bytes:
    comment = b"\xff\xfe\x00\x03" + bytes([salt])
    sof = (
        b"\xff\xc0\x00\x0b\x08"
        + height.to_bytes(2, "big")
        + width.to_bytes(2, "big")
        + b"\x01\x01\x11\x00"
    )
    return b"\xff\xd8" + comment + sof + b"\xff\xd9"


def camera_evidence(root: Path, allocation_succeeded: bool = True) -> dict[str, object]:
    cameras: list[dict[str, object]] = []
    for camera_id, facing in (("0", "BACK"), ("1", "FRONT")):
        streams: list[dict[str, object]] = []
        for image_format in ("YUV_420_888", "JPEG"):
            frames: list[dict[str, object]] = []
            for index in range(3):
                if image_format == "YUV_420_888":
                    data = bytes([index + int(camera_id), 2, 3, 4, 5, 6])
                    planes = [
                        {"name": "Y", "row_stride": 2, "pixel_stride": 1},
                        {"name": "Cb", "row_stride": 1, "pixel_stride": 1},
                        {"name": "Cr", "row_stride": 1, "pixel_stride": 1},
                    ]
                    suffix = "yuv"
                else:
                    data = minimal_jpeg(2, 2, index + int(camera_id))
                    planes = None
                    suffix = "jpg"
                name = f"camera{camera_id}-{index}.{suffix}"
                (root / name).write_bytes(data)
                frame: dict[str, object] = {
                    "artifact": name,
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "byte_count": len(data),
                    "timestamp_ns": 1_000_000_000 + index,
                    "width": 2,
                    "height": 2,
                }
                if planes is not None:
                    frame["planes"] = planes
                frames.append(frame)
            streams.append(
                {
                    "format": image_format,
                    "allocation_succeeded": allocation_succeeded,
                    "frames": frames,
                }
            )
        cameras.append(
            {
                "camera_id": camera_id,
                "facing": facing,
                "streams": streams,
            }
        )
    return {"cameras": cameras, "provider_restart_recovered": True}


def g14_evidence() -> dict[str, object]:
    locations = [
        {
            "latitude": 31.298900 + index * 0.0001,
            "longitude": 120.585300 + index * 0.0001,
            "accuracy_m": 3.0,
            "speed_mps": 1.5,
            "bearing_deg": 35.0,
            "elapsed_realtime_ns": 1_000_000_000 + index * 1_000_000_000,
        }
        for index in range(3)
    ]
    satellite_samples = [
        [
            {"svid": svid, "cn0_dbhz": 30.0 + svid + index}
            for svid in range(1, 5)
        ]
        for index in range(3)
    ]
    power_samples = [
        {
            "elapsed_realtime_ns": index + 1,
            "capacity_percent": 80.0 - index * 0.01,
            "current_microamps": -250_000.0 - index * 1_000,
            "battery_temperature_c": 30.0 + index * 0.1,
            "charging": False,
        }
        for index in range(3)
    ]
    thermal_samples = [
        {
            "elapsed_realtime_ns": index + 1,
            "cpu_c": 40.0 + index,
            "battery_c": 30.0 + index * 0.1,
            "skin_c": 31.0 + index * 0.2,
        }
        for index in range(3)
    ]
    return {
        "gnss": {
            "locations": locations,
            "satellite_samples": satellite_samples,
        },
        "environment": {
            "power_samples": power_samples,
            "thermal_samples": thermal_samples,
            "wifi": {
                "source": "controlled_wifi_probe",
                "framework_transport_available": True,
                "controlled_scan_completed": True,
            },
            "power_hal": {
                "source": "controlled_power_hal_probe",
                "interactive_mode_transition_observed": True,
                "sustained_performance_probe_observed": True,
            },
        },
        "provider_restart_and_snapshot_consistent": True,
    }


def g14_captures(route_hash: str = "c" * 64) -> dict[str, object]:
    return {
        "services": capture(all_services()),
        "processes": capture(
            "aif-environment-service\naif-power-service\n"
            "android.hardware.gnss-service.example\n"
        ),
        "gnss_route_hash": capture(f"{route_hash}  /vendor/etc/aif/gnss_route.csv\n"),
        "selinux": capture("Enforcing\n"),
        "avc": capture("normal log line\n"),
        "network_time_refresh": capture("true\n"),
        "network_time_state": capture(
            "getNtpConfig()=NtpConnectionInfo{mServerUris=[ntp://ntp.aliyun.com]}\n"
            "mLastSuccessfulNtpServerUri=ntp://ntp.aliyun.com\n"
            "mTimeResult=TimeResult{unixEpochTime=2026-07-20T03:58:17Z}\n"
        ),
        "hal_inventory": capture(
            "android.hardware.wifi@1.6::IWifi/default\n"
            "android.hardware.power@1.3::IPower/default\n"
        ),
        "wifi_interface": capture(
            "3: wlan0: <BROADCAST,MULTICAST,UP> mtu 1500 state UP\n"
        ),
        "samples": [],
    }


class R48CapabilityValidatorTests(unittest.TestCase):
    def test_verdict_vocabulary_is_strict(self) -> None:
        gate.validate_vocabulary(
            {
                "gates": {
                    "G10": gate.verdict("Passed", "Confirmed"),
                    "G11": gate.verdict("Failed", "Confirmed"),
                    "G14": gate.verdict("NotRun", "Unknown"),
                }
            }
        )
        with self.assertRaises(ValueError):
            gate.verdict("Unknown", "Unknown")
        with self.assertRaises(ValueError):
            gate.verdict("Passed", "Unknown")

    def test_framework_imei_parser_accepts_real_device_imei_output(self) -> None:
        parsed = gate.parse_framework_imeis(
            f"AIF_SLOT_0_BEGIN\nDevice IMEI: {IMEIS[0]}\nAIF_SLOT_0_END\n"
        )
        self.assertEqual(parsed, {0: IMEIS[0]})
        self.assertEqual(gate.parse_framework_imeis("IMEI=123456789012345"), {})

    def test_g10_passes_only_with_raw_front_back_yuv_and_jpeg_frames(self) -> None:
        captures = {
            "services": capture(all_services()),
            "camera": capture("Camera ID: 0\nCamera ID: 1\n"),
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = gate.evaluate_g10(
                captures, camera_evidence(root), root, False
            )
        self.assertEqual(report["result"], "Passed")
        self.assertEqual(
            report["checks"]["actual_frames"]["streams"]
            ["camera_0_yuv_420_888"]["frame_count"],
            3,
        )

    def test_g10_metadata_without_frame_evidence_is_notrun(self) -> None:
        captures = {
            "services": capture(all_services()),
            "camera": capture("Camera ID: 0\nCamera ID: 1\nYUV_420_888 JPEG\n"),
        }
        report = gate.evaluate_g10(captures, None, None, False)
        self.assertEqual(report["result"], "NotRun")
        self.assertEqual(report["status"], "Unknown")

    def test_g10_rejects_r46_format35_allocation_failure(self) -> None:
        captures = {
            "services": capture(all_services()),
            "camera": capture("Camera ID: 0\nCamera ID: 1\n"),
        }
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            report = gate.evaluate_g10(
                captures,
                camera_evidence(root, allocation_succeeded=False),
                root,
                False,
            )
        self.assertEqual(report["result"], "Failed")
        self.assertIn(
            "format-35 allocation",
            report["checks"]["actual_frames"]["streams"]
            ["camera_0_yuv_420_888"]["reason"],
        )

    def test_g10_rejects_static_or_short_frame_series(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            evidence = camera_evidence(root)
            stream = evidence["cameras"][0]["streams"][0]
            stream["frames"] = stream["frames"][:2]
            result = gate.validate_camera_evidence(evidence, root, False)
        self.assertEqual(result["result"], "Failed")

    def test_g11_compares_deployment_modem_runtime_framework_and_radio(self) -> None:
        modem_hash = "a" * 64
        report = gate.evaluate_g11(
            g11_captures(modem_hash),
            deployment(),
            modem(),
            modem_hash,
            {"restart_snapshot_generation_consistent": True},
            base_report(),
        )
        self.assertEqual(report["result"], "Passed")
        self.assertEqual(report["scope"], "G11_single_modem_surface")
        self.assertEqual(report["full_dual_slot"]["result"], "NotRun")
        self.assertEqual(report["full_dual_slot"]["status"], "Unknown")
        self.assertEqual(report["full_dual_slot"]["validation_modem_count"], 1)
        serialized = json.dumps(report)
        self.assertNotIn(IMEIS[0], serialized)
        self.assertNotIn(IMEIS[1], serialized)

    def test_g11_manifest_or_framework_mismatch_fails(self) -> None:
        bad_modem = modem()
        bad_modem["modems"][1]["imei"] = IMEIS[0]
        report = gate.evaluate_g11(
            g11_captures(),
            deployment(),
            bad_modem,
            "a" * 64,
            {"restart_snapshot_generation_consistent": True},
            base_report(),
        )
        self.assertEqual(report["result"], "Failed")

    def test_g11_missing_privileged_framework_evidence_is_notrun(self) -> None:
        captures = g11_captures()
        captures["framework_imei"] = capture("Security exception\n")
        report = gate.evaluate_g11(
            captures,
            deployment(),
            modem(),
            "a" * 64,
            {"restart_snapshot_generation_consistent": True},
            base_report(),
        )
        self.assertEqual(report["result"], "NotRun")
        self.assertEqual(report["checks"]["framework_imei"]["result"], "NotRun")

    def test_g11_unbound_radio_response_boolean_cannot_pass(self) -> None:
        captures = g11_captures()
        captures["radio_log"] = capture("radio buffer empty\n")
        report = gate.evaluate_g11(
            captures,
            deployment(),
            modem(),
            "a" * 64,
            {
                "radio_get_imei_request_seen": True,
                "radio_get_imei_response_seen": True,
                "restart_snapshot_generation_consistent": True,
            },
            base_report(),
        )
        self.assertEqual(report["result"], "NotRun")
        self.assertEqual(report["checks"]["radio_observation"]["result"], "NotRun")
        self.assertFalse(
            report["checks"]["radio_observation"]
            ["controlled_radio_probe_hash_match"]
        )

    def test_g11_controlled_radio_hash_can_prove_active_imei_response(self) -> None:
        captures = g11_captures()
        captures["radio_log"] = capture("radio buffer empty\n")
        report = gate.evaluate_g11(
            captures,
            deployment(),
            modem(),
            "a" * 64,
            {
                "radio_source": "controlled_radio_probe",
                "radio_get_imei_request_seen": True,
                "radio_active_imei_sha256": hashlib.sha256(IMEIS[0].encode()).hexdigest(),
                "restart_snapshot_generation_consistent": True,
            },
            base_report(),
        )
        self.assertEqual(report["result"], "Passed")
        serialized = json.dumps(report)
        self.assertNotIn(IMEIS[0], serialized)

    def test_g14_passes_dynamic_gnss_environment_owner_and_selinux_evidence(self) -> None:
        route_hash = "c" * 64
        report = gate.evaluate_g14(
            g14_captures(route_hash), g14_evidence(), base_report(), route_hash
        )
        self.assertEqual(report["result"], "Passed")

    def test_g14_duplicate_or_legacy_owner_fails(self) -> None:
        captures = g14_captures()
        captures["services"] = capture(all_services() + f"\n99 {gate.HEALTH_INTERFACE}: [duplicate]\n")
        captures["processes"] = capture(
            "aif-environment-service\nandroid.hardware.health-service.example\n"
        )
        report = gate.evaluate_g14(
            captures, g14_evidence(), base_report(), "c" * 64
        )
        self.assertEqual(report["result"], "Failed")
        self.assertEqual(
            report["checks"]["single_owners_and_legacy_absence"]["legacy_owner_count"],
            1,
        )

    def test_g14_example_power_owner_prevents_complete_gate_pass(self) -> None:
        captures = g14_captures()
        captures["processes"] = capture(
            "aif-environment-service\nandroid.hardware.power-service.example\n"
        )
        report = gate.evaluate_g14(
            captures, g14_evidence(), base_report(), "c" * 64
        )
        self.assertEqual(report["result"], "Failed")
        owners = report["checks"]["single_owners_and_legacy_absence"]
        self.assertEqual(owners["owner_counts"]["power"], 1)
        self.assertEqual(owners["unqualified_power_owner_count"], 1)

    def test_g14_static_environment_and_relevant_avc_fail(self) -> None:
        evidence = g14_evidence()
        for sample in evidence["environment"]["power_samples"]:
            sample.update(
                {
                    "capacity_percent": 80.0,
                    "current_microamps": -250_000.0,
                    "battery_temperature_c": 30.0,
                }
            )
        captures = g14_captures()
        captures["avc"] = capture(
            "avc: denied { read } for comm=\"aif-environment-service\" scontext=u:r:hal_aif_environment:s0\n"
        )
        report = gate.evaluate_g14(
            captures, evidence, base_report(), "c" * 64
        )
        self.assertEqual(report["result"], "Failed")
        self.assertEqual(report["checks"]["selinux_avc"]["relevant_avc_count"], 1)

    def test_g14_missing_wifi_or_failed_network_time_is_confirmed_failure(self) -> None:
        captures = g14_captures()
        captures["hal_inventory"] = capture(
            "android.hardware.power@1.3::IPower/default\n"
        )
        captures["wifi_interface"] = capture("", returncode=1)
        captures["network_time_refresh"] = capture("false\n")
        report = gate.evaluate_g14(
            captures, g14_evidence(), base_report(), "c" * 64
        )
        self.assertEqual(report["result"], "Failed")
        self.assertEqual(
            report["checks"]["wifi_hal_and_controlled_scan"]["result"],
            "Failed",
        )
        self.assertEqual(
            report["checks"]["trusted_network_time_refresh"]["result"],
            "Failed",
        )

    def test_g14_declared_power_hal_without_functional_probe_is_notrun(self) -> None:
        evidence = g14_evidence()
        del evidence["environment"]["power_hal"]
        report = gate.evaluate_g14(
            g14_captures(), evidence, base_report(), "c" * 64
        )
        self.assertEqual(report["result"], "NotRun")
        self.assertEqual(
            report["checks"]["power_hal_functional"]["status"], "Unknown"
        )

    def test_duplicate_external_and_probe_gate_evidence_is_rejected(self) -> None:
        source = {"schema_version": gate.EXTERNAL_EVIDENCE_SCHEMA, "g10": {}}
        with self.assertRaisesRegex(ValueError, "duplicate g10"):
            gate.merge_evidence(source, source)

    def test_probe_apk_grants_checks_and_cleans_camera_permission(self) -> None:
        document = {"schema_version": gate.EXTERNAL_EVIDENCE_SCHEMA, "g10": {}}
        encoded = base64.b64encode(json.dumps(document).encode()).decode()
        calls: list[tuple[str, ...]] = []

        def fake_adb(_adb: str, _serial: str, *arguments: str, timeout: int = 30):
            del timeout
            calls.append(arguments)
            if arguments[:2] == ("shell", "cmd"):
                return capture("granted\n")
            if arguments[:3] == ("shell", "am", "instrument"):
                return capture(
                    "INSTRUMENTATION_RESULT: AIF_R48_EVIDENCE_B64="
                    + encoded
                    + "\nINSTRUMENTATION_CODE: 0\n"
                )
            return capture("Success\n")

        with tempfile.TemporaryDirectory() as temporary:
            apk = Path(temporary) / "probe.apk"
            apk.write_bytes(b"test-apk")
            with mock.patch.object(gate, "adb", side_effect=fake_adb):
                result, evidence = gate.run_test_apk(
                    "adb",
                    "serial",
                    apk,
                    "com.imagefactory.r48.capabilityprobe",
                    "com.imagefactory.r48.capabilityprobe/.CapabilityProbeInstrumentation",
                )
        self.assertEqual(result["result"], "Passed")
        self.assertEqual(evidence, document)
        install = next(call for call in calls if call and call[0] == "install")
        self.assertIn("-g", install)
        self.assertIn(
            (
                "shell",
                "pm",
                "grant",
                "com.imagefactory.r48.capabilityprobe",
                "android.permission.CAMERA",
            ),
            calls,
        )
        self.assertEqual(calls[-1], ("uninstall", "com.imagefactory.r48.capabilityprobe"))


if __name__ == "__main__":
    unittest.main()
