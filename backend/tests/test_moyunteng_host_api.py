import os
import sys
import tempfile
import unittest
import importlib.util
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"

os.environ.setdefault("SLOT_RUNTIME_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_AUTO_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_REALTIME_ENABLED", "false")
os.environ.setdefault("XHS_ACCOUNT_PROFILE_SYNC_ENABLED", "false")

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.services.moyunteng_host_api import MoyuntengHostAPI  # noqa: E402
from app.services.moyunteng_v3_client import MoyuntengV3Client  # noqa: E402
from tools.xhs_ctf_audit import (  # noqa: E402
    Analysis,
    PcapSummary,
    analysis_verdict,
    collect_input_files,
    decode_tls_name,
    pcap_reuse_stability,
)


SMOKE_SCRIPT = PROJECT_ROOT / "selfbuilt-myt-image" / "scripts" / "myt_smoke_create.py"
SMOKE_SPEC = importlib.util.spec_from_file_location("myt_smoke_create", SMOKE_SCRIPT)
assert SMOKE_SPEC and SMOKE_SPEC.loader
myt_smoke_create = importlib.util.module_from_spec(SMOKE_SPEC)
SMOKE_SPEC.loader.exec_module(myt_smoke_create)


class RecordingHostAPI(MoyuntengHostAPI):
    def __init__(self):
        super().__init__("http://127.0.0.1:8000")
        self.calls = []

    async def _request_any(self, method, endpoint, **kwargs):
        self.calls.append((method, endpoint, kwargs))
        return {"success": True, "code": 200}


class MoyuntengHostAPITests(unittest.IsolatedAsyncioTestCase):
    def test_is_success_respects_explicit_failure(self):
        self.assertFalse(MoyuntengHostAPI.is_success({"success": False, "code": 200}))
        self.assertTrue(MoyuntengHostAPI.is_success({"success": True, "code": 500}))
        self.assertTrue(MoyuntengHostAPI.is_success({"code": 200}))

    async def test_image_management_request_shapes(self):
        api = RecordingHostAPI()

        await api.pull_android_image(" local/myt:test ", timeout=90)
        await api.list_android_images("local/myt:test")
        await api.export_android_image("local/myt:test", timeout=120)

        self.assertEqual(
            api.calls,
            [
                (
                    "POST",
                    "/android/pullImage",
                    {"json": {"imageUrl": "local/myt:test"}, "timeout": 90.0},
                ),
                (
                    "GET",
                    "/android/image",
                    {"params": {"imageName": "local/myt:test"}},
                ),
                (
                    "POST",
                    "/android/image/export",
                    {"json": {"imageName": "local/myt:test"}, "timeout": 120.0},
                ),
            ],
        )


class RecordingV3Client(MoyuntengV3Client):
    def __init__(self):
        super().__init__("127.0.0.1", 30001)
        self.calls = []

    def _request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        return {"code": 200, "msg": "OK"}


class MoyuntengV3ClientTests(unittest.TestCase):
    def test_location_requests_include_locale_fields(self):
        client = RecordingV3Client()

        client.set_language_and_country("zh", "CN", 31.2989, 120.5853)
        client.set_location(31.2989, 120.5853, "zh", "CN")

        self.assertIn("cmd=12", client.calls[0][1])
        self.assertIn("language=zh", client.calls[0][1])
        self.assertIn("country=CN", client.calls[0][1])
        self.assertIn("lat=31.2989", client.calls[0][1])
        self.assertIn("lng=120.5853", client.calls[0][1])
        self.assertIn("cmd=13", client.calls[1][1])
        self.assertIn("lat=31.2989", client.calls[1][1])
        self.assertIn("lon=120.5853", client.calls[1][1])
        self.assertIn("lng=120.5853", client.calls[1][1])
        self.assertIn("language=zh", client.calls[1][1])
        self.assertIn("country=CN", client.calls[1][1])


class XHSCTFAuditHelperTests(unittest.TestCase):
    def test_collect_input_files_skips_prior_analysis_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            capture_dir = root / "capture"
            analysis_dir = capture_dir / "analysis"
            analysis_dir.mkdir(parents=True)
            (capture_dir / "device_capture.pcap").write_bytes(b"pcap")
            (analysis_dir / "analysis_summary.json").write_text("{}", encoding="utf-8")
            (analysis_dir / "analysis_report.md").write_text("report", encoding="utf-8")

            files = collect_input_files([capture_dir])

        self.assertEqual([path.name for path in files], ["device_capture.pcap"])

    def test_decode_tls_name_falls_back_for_invalid_idna(self):
        self.assertEqual(decode_tls_name(b"edith.xiaohongshu.com"), "edith.xiaohongshu.com")
        self.assertEqual(decode_tls_name(b"\xffbad.example"), "bad.example")

    def test_pcap_reuse_stability_accepts_publish_baseline_with_udp_19000(self):
        summary = PcapSummary()
        summary.dns_names.update(
            {
                "upload.rnote.com": 1,
                "mediacloud.xiaohongshu.com": 1,
                "modelportrait.xiaohongshu.com": 1,
                "s4.xiaohongshu.com": 1,
            }
        )
        summary.udp_flows["10.0.0.2:43000->113.46.133.13:19000"] = 1

        stability = pcap_reuse_stability(summary)

        self.assertEqual(stability["status"], "pass")
        self.assertEqual(stability["jpush_easymessage"]["target_ports"]["19000"], 1)

    def test_pcap_reuse_stability_flags_jpush_refresh_cluster(self):
        summary = PcapSummary()
        summary.dns_names.update(
            {
                "easytomessage.com": 1,
                "sis-ipv6.jpush.cn": 1,
                "sis.jpush.io": 1,
                "s.jpush.cn": 1,
                "upload.rnote.com": 1,
                "mediacloud.xiaohongshu.com": 1,
                "modelportrait.xiaohongshu.com": 1,
                "s4.xiaohongshu.com": 1,
            }
        )
        summary.udp_flows["10.0.0.2:43000->113.46.133.13:19000"] = 1
        summary.tcp_flows["10.0.0.2:45000->121.37.164.60:7004"] = 11
        summary.tcp_flows["10.0.0.2:46000->218.205.76.69:5226"] = 2

        stability = pcap_reuse_stability(summary)

        self.assertEqual(stability["status"], "fail")
        self.assertIn("jpush_refresh_cluster", stability["findings"])
        self.assertEqual(stability["jpush_easymessage"]["strong_port_hits"], 13)

    def test_pcap_reuse_stability_flags_hard_network_markers(self):
        summary = PcapSummary()
        summary.tcp_flows["10.8.0.1:40000->198.18.0.2:443"] = 1
        summary.udp_flows["10.0.0.2:54000->1.1.1.1:853"] = 1

        stability = pcap_reuse_stability(summary)

        self.assertEqual(stability["status"], "fail")
        self.assertEqual(stability["hard_network"]["fake_ip_198_18_hits"], 1)
        self.assertEqual(stability["hard_network"]["proxy_marker_10_8_0_1_hits"], 1)
        self.assertEqual(stability["hard_network"]["dot_853_hits"], 1)

    def test_pcap_reuse_stability_tracks_broader_push_domains(self):
        summary = PcapSummary()
        summary.dns_names.update(
            {
                "apppush.xiaohongshu.com": 1,
                "config.xingin.com": 1,
                "pulse.xiaohongshu.com": 1,
                "status.xingin.com": 1,
                "getui.com": 1,
                "gepush.com": 1,
            }
        )

        stability = pcap_reuse_stability(summary)

        self.assertEqual(stability["status"], "warn")
        self.assertGreaterEqual(stability["jpush_easymessage"]["domain_hits"], 6)

    def test_publish_window_verdict_fails_missing_publish_domains(self):
        summary = PcapSummary()
        summary.dns_names.update({"upload.rnote.com": 1})
        analysis = Analysis(pcap={"capture.pcap": summary})

        verdict = analysis_verdict(analysis, mode="publish-window")

        self.assertEqual(verdict["status"], "fail")
        self.assertIn("missing_publish_domains", verdict["findings"])

    def test_verdict_includes_logcat_and_local_surface_signals(self):
        analysis = Analysis(
            log_hits=[{"source": "logcat.txt", "line": "1", "keywords": "xhs", "text": "xhs warning"}],
            device_snapshot={
                "device": {
                    "local_surface": {
                        "counts": {"contacts": 0, "installed_packages": 1},
                        "errors": [],
                    }
                }
            },
        )

        verdict = analysis_verdict(analysis, mode="baseline")

        self.assertEqual(verdict["status"], "warn")
        self.assertIn("logcat_hits", verdict["findings"])
        self.assertIn("local_surface_present", verdict["findings"])
        self.assertIn("local_surface_thin", verdict["findings"])

    def test_clean_verdict_stays_pass_without_log_hits_or_thin_surface(self):
        summary = PcapSummary()
        summary.dns_names.update(
            {
                "upload.rnote.com": 1,
                "mediacloud.xiaohongshu.com": 1,
                "modelportrait.xiaohongshu.com": 1,
                "s4.xiaohongshu.com": 1,
            }
        )
        analysis = Analysis(
            pcap={"capture.pcap": summary},
            device_snapshot={
                "device": {
                    "local_surface": {
                        "counts": {
                            "contacts": 8,
                            "sms": 5,
                            "call_log": 8,
                            "media_images": 5,
                            "storage_media_files": 10,
                            "usage_stats_xhs_lines": 8,
                        },
                        "errors": [],
                    }
                }
            },
        )

        verdict = analysis_verdict(analysis, mode="publish-window")

        self.assertEqual(verdict["status"], "pass")
        self.assertNotIn("logcat_hits", verdict["findings"])
        self.assertNotIn("local_surface_thin", verdict["findings"])


class SelfbuiltSmokeParserTests(unittest.TestCase):
    def test_outside_test_slot_requires_explicit_override(self):
        myt_smoke_create.validate_test_index(5, allow_outside_test_slots=False)
        with self.assertRaises(SystemExit):
            myt_smoke_create.validate_test_index(8, allow_outside_test_slots=False)
        myt_smoke_create.validate_test_index(8, allow_outside_test_slots=True)


if __name__ == "__main__":
    unittest.main()
