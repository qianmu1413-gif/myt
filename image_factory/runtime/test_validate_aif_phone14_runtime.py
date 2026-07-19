#!/usr/bin/env python3

from __future__ import annotations

import importlib.util
import unittest
from pathlib import Path
from unittest import mock


MODULE_PATH = Path(__file__).with_name("validate_aif_phone14_runtime.py")
SPEC = importlib.util.spec_from_file_location("aif_runtime_gate", MODULE_PATH)
gate = importlib.util.module_from_spec(SPEC)
assert SPEC.loader is not None
SPEC.loader.exec_module(gate)


def capture(text: str, returncode: int | None = 0) -> dict[str, object]:
    return {"returncode": returncode, "stdout": text, "stderr": "", "command": []}


def passing_captures() -> dict[str, dict[str, object]]:
    properties = "\n".join(
        (
            "[sys.boot_completed]=[1]",
            "[ro.build.version.release]=[14]",
            "[ro.build.version.sdk]=[34]",
            "[gsm.operator.numeric]=[46000]",
            "[gsm.operator.alpha]=[China Mobile]",
            "[gsm.operator.iso-country]=[cn]",
            "[gsm.sim.operator.numeric]=[46000]",
            "[gsm.sim.operator.alpha]=[CMCC]",
            "[gsm.sim.operator.iso-country]=[cn]",
            "[gsm.sim.state]=[LOADED]",
            "[persist.sys.timezone]=[Asia/Shanghai]",
        )
    )
    return {
        "properties": capture(properties),
        "framework_services": capture("Service activity: found\nService package: found\nService telephony.registry: found\nService connectivity: found\n"),
        "subscription": capture("activeDataSubId=1\nmSimState[0]=LOADED\n"),
        "apn": capture("Row: 0 _id=1, name=CMCC, numeric=46000, mcc=460, mnc=00, apn=cmnet, type=default,supl, carrier_enabled=1\n"),
        "telephony": capture("mDataConnectionState=2\nmActiveDataSubId=1\n"),
        "connectivity": capture("NetworkAgentInfo{ Transports: CELLULAR Capabilities: INTERNET&VALIDATED LinkProperties: InterfaceName: rmnet_data0 }\n"),
        "network_stack": capture("Validation probe HTTPS success\n"),
        "rmnet": capture("inet 10.20.0.2/24 scope global rmnet_data0\n223.5.5.5 via 10.20.0.1 dev rmnet_data0\n"),
        "radio_log": capture("RILJ: > SETUP_DATA_CALL\nRILJ: < SETUP_DATA_CALL DataCallResponse cause=0\nAT< %CTZV: 26/07/19:20:00:00+32:0:Asia!Shanghai\n"),
        "dns": capture("PING docker.cnb.cool (43.154.134.43) 56(84) bytes of data.\n"),
        "tcp_connectivity": capture(""),
        "timezone_offset": capture("+0800\n"),
    }


class RuntimeGateTests(unittest.TestCase):
    def test_default_connectivity_endpoint_is_cnb_https(self):
        self.assertEqual(
            gate.DEFAULT_CONNECTIVITY_ENDPOINT,
            "https://docker.cnb.cool/v2/",
        )
        self.assertEqual(
            gate.parse_connectivity_endpoint(gate.DEFAULT_CONNECTIVITY_ENDPOINT),
            ("docker.cnb.cool", 443),
        )

    def test_complete_fixture_passes_and_uses_only_allowed_statuses(self):
        checks = gate.evaluate(passing_captures())
        self.assertTrue(all(item["status"] == "Passed" for item in checks.values()))
        report = {
            "status": gate.aggregate(list(checks.values())),
            "checks": checks,
        }
        gate.validate_status_values(report)
        self.assertEqual(report["status"], "Passed")

    def test_missing_apn_and_disconnected_data_fail(self):
        captures = passing_captures()
        captures["apn"] = capture("No result found.\n")
        captures["telephony"] = capture("mDataConnectionState=-1\n")
        captures["radio_log"] = capture("DPM-0: NO_SUITABLE_DATA_PROFILE\n")
        checks = gate.evaluate(captures)
        self.assertEqual(checks["apn_cmnet"]["status"], "Failed")
        self.assertEqual(checks["data_call"]["status"], "Failed")
        self.assertEqual(gate.aggregate(list(checks.values())), "Failed")

    def test_missing_nitz_is_unknown_not_falsely_passed(self):
        captures = passing_captures()
        captures["radio_log"] = capture(
            "RILJ: > SETUP_DATA_CALL\nRILJ: < SETUP_DATA_CALL DataCallResponse cause=0\n"
        )
        checks = gate.evaluate(captures)
        self.assertEqual(checks["data_call"]["status"], "Passed")
        self.assertEqual(checks["timezone_nitz"]["status"], "Unknown")

    def test_continuity_records_every_sample(self):
        clock = {"value": 0.0}

        def monotonic() -> float:
            return clock["value"]

        def sleep(seconds: float) -> None:
            clock["value"] += seconds

        def runner(_command: list[str], _timeout: int) -> dict[str, object]:
            return capture("device\n")

        result = gate.monitor_adb(
            "adb",
            "127.0.0.1:5555",
            duration_seconds=10,
            interval_seconds=5,
            runner=runner,
            monotonic=monotonic,
            sleeper=sleep,
        )
        self.assertEqual(result["status"], "Passed")
        self.assertEqual(result["sample_count"], 3)
        self.assertGreaterEqual(result["observed_seconds"], 10)

    def test_nonlocal_serial_cannot_claim_digest_binding(self):
        result = gate.inspect_artifact_binding(
            "device.example:5555", "sha256:" + "1" * 64, "docker"
        )
        self.assertEqual(result["status"], "Unknown")

    def test_custom_https_endpoint_drives_dns_tcp_probes_and_is_recorded(self):
        endpoint = "https://connectivity.example.cn:8443/generate_204"
        commands: dict[str, str] = {}

        def fake_shell(
            _adb_bin: str,
            _serial: str,
            command: str,
            timeout: int = 30,
        ) -> dict[str, object]:
            del timeout
            if command.startswith("ping "):
                commands["dns"] = command
            if " nc " in f" {command} ":
                commands["tcp_connectivity"] = command
            return capture("")

        with mock.patch.object(gate, "shell", side_effect=fake_shell):
            captures = gate.capture_runtime("adb", "127.0.0.1:5555", endpoint)
        self.assertIn("connectivity.example.cn", commands["dns"])
        self.assertIn("connectivity.example.cn 8443", commands["tcp_connectivity"])
        self.assertNotIn("gstatic", "\n".join(commands.values()))
        self.assertIn("tcp_connectivity", captures)

        captures = passing_captures()
        captures["dns"] = capture(
            "PING connectivity.example.cn (203.0.113.10) 56(84) bytes of data.\n"
        )
        checks = gate.evaluate(captures, endpoint)
        self.assertEqual(checks["dns"]["endpoint"], endpoint)
        self.assertEqual(checks["tcp_connectivity"]["endpoint"], endpoint)
        self.assertEqual(checks["tcp_connectivity"]["resolved_port"], 8443)
        self.assertFalse(checks["tcp_connectivity"]["tls_handshake_asserted"])
        self.assertFalse(checks["tcp_connectivity"]["http_response_asserted"])

    def test_execute_records_default_connectivity_endpoint(self):
        passed = gate.status("Passed")
        with (
            mock.patch.object(gate, "inspect_artifact_binding", return_value=passed),
            mock.patch.object(gate, "monitor_adb", return_value=passed),
            mock.patch.object(gate, "capture_runtime", return_value=passing_captures()),
            mock.patch.object(
                gate,
                "evaluate",
                return_value={"network": passed},
            ),
        ):
            report = gate.execute(
                "adb", "127.0.0.1:5555", "sha256:" + "1" * 64, "docker"
            )
        self.assertEqual(
            report["input"]["connectivity_endpoint"],
            gate.DEFAULT_CONNECTIVITY_ENDPOINT,
        )

    def test_connectivity_endpoint_rejects_non_https_and_credentials(self):
        for endpoint in (
            "http://connectivity.example.cn/generate_204",
            "https://user:secret@connectivity.example.cn/generate_204",
            "https://connectivity.example.cn/generate_204?token=secret",
            "connectivity.example.cn",
        ):
            with self.subTest(endpoint=endpoint):
                with self.assertRaises(ValueError):
                    gate.parse_connectivity_endpoint(endpoint)

    def test_connectivity_endpoint_port_boundaries(self):
        self.assertEqual(
            gate.parse_connectivity_endpoint("https://connectivity.example.cn:1/probe"),
            ("connectivity.example.cn", 1),
        )
        self.assertEqual(
            gate.parse_connectivity_endpoint(
                "https://connectivity.example.cn:65535/probe"
            ),
            ("connectivity.example.cn", 65535),
        )
        for port in (0, 65536):
            with self.subTest(port=port):
                with self.assertRaises(ValueError):
                    gate.parse_connectivity_endpoint(
                        f"https://connectivity.example.cn:{port}/probe"
                    )


if __name__ == "__main__":
    unittest.main()
