import sys
import unittest
from io import StringIO
from unittest.mock import patch
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.xhs_android_env_preflight import (  # noqa: E402
    apply_strict_reusable_gate,
    boot_timeline_is_consistent,
    main,
    parse_appops_modes,
    parse_fake_package_probe,
    parse_first_int,
    parse_key_value_lines,
    parse_location_surface,
    parse_logcat_epoch_ms,
    parse_media_residue_probe,
    parse_partition_integrity,
    parse_push_guard_probe,
    parse_domain_resolution_probe,
    parse_davey_surface,
    parse_boot_timeline_probe,
    parse_modelportrait_observations,
    parse_oaid_probe,
    parse_runtime_tun_fake_dns_probe,
    parse_runtime_permission_grants,
    parse_telephony_surface,
    parse_xhs_private_state_probe,
    parse_xhs_preinstall_absence_evidence,
    preflight_result_metadata,
    q14_identity_surface,
)


class XHSAndroidEnvPreflightTests(unittest.TestCase):
    def test_davey_surface_rejects_cross_clock_duration(self):
        surface = parse_davey_surface(
            """
            __DAVEY_PROBE_COMPLETED__
            I OpenGLRenderer: Davey! duration=2653ms
            I OpenGLRenderer: Davey! duration=630390684ms
            """
        )

        self.assertEqual(surface["observation_count"], 2)
        self.assertTrue(surface["probe_completed"])
        self.assertEqual(surface["impossible_duration_count"], 1)
        self.assertEqual(surface["max_duration_ms"], 630390684)

    def test_davey_surface_does_not_treat_failed_probe_as_clean(self):
        surface = parse_davey_surface("__DAVEY_PROBE_FAILED__")

        self.assertFalse(surface["probe_completed"])
        self.assertEqual(surface["impossible_duration_count"], 0)

    def test_oaid_probe_keeps_only_redacted_metadata(self):
        surface = parse_oaid_probe(
            """
            cfg_present=1
            cfg_count=2
            cfg_valid_count=2
            cfg_unique_hash_count=1
            cfg_all_consistent=1
            provider_present=1
            cfg_length=16
            provider_length=16
            cfg_vivo16hex=1
            provider_vivo16hex=1
            cfg_hash=abc123
            provider_hash=abc123
            system_provider_match=1
            xhs_data_present=1
            xhs_cache_match=1
            """
        )

        self.assertTrue(surface["system_provider_match"])
        self.assertTrue(surface["cfg_all_consistent"])
        self.assertEqual(surface["cfg_count"], 2)
        self.assertTrue(surface["xhs_cache_match"])
        self.assertEqual(surface["cfg_hash"], "abc123")
        self.assertNotIn("value", surface)

    def test_fake_package_probe_reports_catalog_and_uid_injection_counts(self):
        surface = parse_fake_package_probe(
            "xhs_uid=10122\n"
            "catalog_file_count=1\n"
            "system_apps_key_count=0\n"
            "installed_app_count_key_count=0\n"
            "xhs_injection_log_count=0\n"
        )

        self.assertTrue(surface["xhs_uid_present"])
        self.assertEqual(surface["catalog_file_count"], 1)
        self.assertEqual(surface["xhs_injection_log_count"], 0)

    def test_xhs_private_state_probe_keeps_only_redacted_identity(self):
        surface = parse_xhs_private_state_probe(
            "data_present=1\n"
            "data_mtime_epoch_seconds=1783937986\n"
            "safe_mode_device_id_present=1\n"
            "safe_mode_device_id_length=36\n"
            "safe_mode_device_id_hash=def456\n"
            "safe_mode_user_id_present=0\n"
        )

        self.assertTrue(surface["data_present"])
        self.assertEqual(surface["safe_mode_device_id_hash"], "def456")
        self.assertFalse(surface["safe_mode_user_id_present"])
        self.assertNotIn("safe_mode_device_id", surface)

    def test_xhs_preinstall_absence_evidence_requires_all_three_absences(self):
        surface = parse_xhs_preinstall_absence_evidence(
            "captured_epoch=1783937967\n"
            "pm_path\n"
            "private_dir\n"
            "ABSENT\n"
            "external_dir\n"
            "ABSENT\n"
        )

        self.assertEqual(surface["captured_epoch_seconds"], 1783937967)
        self.assertTrue(surface["package_absent"])
        self.assertTrue(surface["private_dir_absent"])
        self.assertTrue(surface["external_dir_absent"])

    def test_push_guard_probe_rejects_single_address_family_guard(self):
        ipv4_only = parse_push_guard_probe(
            "uid=10123\n"
            "iptables_available=1\n"
            "ip6tables_available=1\n"
            "rules4:\n"
            "-A OUTPUT -m owner --uid-owner 10123 -p tcp -m multiport --dports 5226,7004 -j REJECT\n"
            "rules6:\n"
            "sockets:\n"
        )
        ipv6_only = parse_push_guard_probe(
            "uid=10123\n"
            "iptables_available=1\n"
            "ip6tables_available=1\n"
            "rules4:\n"
            "rules6:\n"
            "-A OUTPUT -m owner --uid-owner 10123 -p tcp -m multiport --dports 5226,7004 -j REJECT\n"
            "sockets:\n"
        )

        self.assertTrue(ipv4_only["has_guard"])
        self.assertTrue(ipv6_only["has_guard"])

    def test_push_guard_probe_detects_reversed_ports_drop_and_custom_chain(self):
        reversed_drop = parse_push_guard_probe(
            "uid=10123\n"
            "iptables_available=1\n"
            "ip6tables_available=1\n"
            "rules4_probe_ok=1\n"
            "rules6_probe_ok=1\n"
            "sockets_probe_ok=1\n"
            "rules4:\n"
            "-A OUTPUT -m owner --uid-owner 10123 -p tcp -m multiport --dports 7004,5226 -j DROP\n"
            "rules6:\n"
            "sockets:\n"
        )
        custom_chain = parse_push_guard_probe(
            "uid=10123\n"
            "iptables_available=1\n"
            "ip6tables_available=1\n"
            "rules4_probe_ok=1\n"
            "rules6_probe_ok=1\n"
            "sockets_probe_ok=1\n"
            "rules4:\n"
            "-A OUTPUT -m owner --uid-owner 10123 -j XHS_BLOCK\n"
            "-A XHS_BLOCK -p tcp --dport 5226 -j REJECT\n"
            "rules6:\n"
            "sockets:\n"
        )

        self.assertTrue(reversed_drop["has_guard"])
        self.assertTrue(custom_chain["has_guard"])
        self.assertTrue(custom_chain["probe_complete"])

    def test_push_guard_probe_fails_closed_when_probe_is_incomplete(self):
        surface = parse_push_guard_probe(
            "uid=\n"
            "iptables_available=0\n"
            "ip6tables_available=1\n"
            "rules4_probe_ok=0\n"
            "rules6_probe_ok=1\n"
            "sockets_probe_ok=0\n"
            "rules4:\n"
            "rules6:\n"
            "sockets:\n"
        )

        self.assertFalse(surface["probe_complete"])
        self.assertFalse(surface["has_guard"])

    def test_boot_timeline_probe_accepts_fresh_zero_offset_instance(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=125.50
            monotonic_now_seconds=120.25
            now_ms=1783870420667
            firstboot_ms=1783870295667
            timens_monotonic_seconds=0
            timens_boottime_seconds=0
            base_offset_seconds=0
            base_offset_count=1
            base_offset_unique_count=1
            base_offset_probe_completed=1
            """
        )

        self.assertTrue(boot_timeline_is_consistent(surface))
        self.assertEqual(surface["uptime_firstboot_drift_seconds"], 0.5)

    def test_boot_timeline_probe_accepts_host_managed_positive_offset_despite_firstboot_drift(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=587681.14
            monotonic_now_seconds=2353.14
            now_ms=1783870420667
            firstboot_ms=1783868677244
            timens_monotonic_seconds=0
            timens_boottime_seconds=585328
            base_offset_seconds=585328
            base_offset_count=1
            base_offset_unique_count=1
            base_offset_probe_completed=1
            """
        )

        self.assertTrue(boot_timeline_is_consistent(surface))
        self.assertGreater(surface["uptime_firstboot_drift_seconds"], 500000)

    def test_boot_timeline_probe_accepts_host_uptime_with_fresh_userdata(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=635807.25
            monotonic_now_seconds=635807.247
            now_ms=1783937776625
            firstboot_ms=1783937668853
            timens_monotonic_seconds=0
            timens_boottime_seconds=0
            base_offset_seconds=0
            base_offset_count=1
            base_offset_unique_count=1
            base_offset_probe_completed=1
            """
        )

        self.assertTrue(boot_timeline_is_consistent(surface))
        self.assertGreater(surface["uptime_firstboot_drift_seconds"], 600000)

    def test_boot_timeline_probe_accepts_consistent_positive_offset(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=3725
            monotonic_now_seconds=125
            now_ms=1783874020667
            firstboot_ms=1783870295667
            timens_monotonic_seconds=0
            timens_boottime_seconds=3600
            base_offset_seconds=3600
            base_offset_count=1
            base_offset_unique_count=1
            base_offset_probe_completed=1
            """
        )

        self.assertTrue(boot_timeline_is_consistent(surface))

    def test_boot_timeline_probe_rejects_configured_offset_that_is_not_observed(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=100
            monotonic_now_seconds=100
            now_ms=1783934020667
            firstboot_ms=1783933920667
            timens_monotonic_seconds=0
            timens_boottime_seconds=3600
            base_offset_seconds=3600
            base_offset_count=1
            base_offset_unique_count=1
            base_offset_probe_completed=1
            """
        )

        self.assertFalse(boot_timeline_is_consistent(surface))

    def test_boot_timeline_probe_rejects_multiple_base_offsets(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=100
            monotonic_now_seconds=100
            now_ms=1783934020667
            firstboot_ms=1783933920667
            timens_monotonic_seconds=0
            timens_boottime_seconds=0
            base_offset_seconds=0
            base_offset_count=2
            base_offset_unique_count=2
            base_offset_probe_completed=1
            """
        )

        self.assertFalse(boot_timeline_is_consistent(surface))

    def test_boot_timeline_probe_rejects_negative_boottime_only_offset(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=125.5
            monotonic_now_seconds=609968.5
            now_ms=1783912000000
            firstboot_ms=1783911874500
            timens_monotonic_seconds=0
            timens_boottime_seconds=-609843
            base_offset_seconds=-609843
            """
        )

        self.assertFalse(boot_timeline_is_consistent(surface))

    def test_boot_timeline_probe_rejects_dual_negative_offsets_with_nonzero_base(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=125.5
            monotonic_now_seconds=120.5
            now_ms=1783912000000
            firstboot_ms=1783911874500
            timens_monotonic_seconds=-609843
            timens_boottime_seconds=-609843
            base_offset_seconds=-609843
            """
        )

        self.assertFalse(boot_timeline_is_consistent(surface))

    def test_boot_timeline_probe_rejects_self_managed_dual_offsets_with_zero_base(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=59.23
            monotonic_now_seconds=59.228
            now_ms=1783916411429
            firstboot_ms=1783916400596
            timens_monotonic_seconds=-614383
            timens_boottime_seconds=-614383
            base_offset_seconds=0
            """
        )

        self.assertFalse(boot_timeline_is_consistent(surface))

    def test_boot_timeline_probe_rejects_monotonic_only_offset(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=614443
            monotonic_now_seconds=60
            now_ms=1783916500000
            firstboot_ms=1783302057000
            timens_monotonic_seconds=-614383
            timens_boottime_seconds=0
            base_offset_seconds=0
            """
        )

        self.assertFalse(boot_timeline_is_consistent(surface))

    def test_boot_timeline_probe_rejects_asymmetric_self_managed_offsets(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=125
            monotonic_now_seconds=120
            now_ms=1783916500000
            firstboot_ms=1783916375000
            timens_monotonic_seconds=-614383
            timens_boottime_seconds=-600000
            base_offset_seconds=0
            """
        )

        self.assertFalse(boot_timeline_is_consistent(surface))

    def test_boot_timeline_probe_rejects_positive_self_managed_offsets(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=725
            monotonic_now_seconds=720
            now_ms=1783916500000
            firstboot_ms=1783915775000
            timens_monotonic_seconds=600
            timens_boottime_seconds=600
            base_offset_seconds=0
            """
        )

        self.assertFalse(boot_timeline_is_consistent(surface))

    def test_boot_timeline_probe_rejects_base_and_boottime_offset_mismatch(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=125.5
            monotonic_now_seconds=120.5
            now_ms=1783912000000
            firstboot_ms=1783911874500
            timens_monotonic_seconds=0
            timens_boottime_seconds=0
            base_offset_seconds=3600
            """
        )

        self.assertFalse(boot_timeline_is_consistent(surface))

    def test_boot_timeline_probe_rejects_stale_firstboot_on_fresh_clocks(self):
        surface = parse_boot_timeline_probe(
            """
            uptime_seconds=125.5
            monotonic_now_seconds=120.5
            now_ms=1783912000000
            firstboot_ms=1783047874500
            timens_monotonic_seconds=-609843
            timens_boottime_seconds=-609843
            base_offset_seconds=-609843
            """
        )

        self.assertFalse(boot_timeline_is_consistent(surface))

    def test_modelportrait_parser_pairs_sanitized_request_and_response(self):
        observations = parse_modelportrait_observations(
            """
            D OkHttp: --> POST https://modelportrait.xiaohongshu.com/api/model_portrait/model_score
            07-12 23:19:20.000  1000  1000 D OkHttp: {"param":{"cpu_cur_freq":[0],"cpu_max_freq":[0],"cpu_name":"22101316UCP","cpu_rate":0.0,"cpu_temper":3.4028234E35,"service_type":2},"query_type":"dynamic"}
            07-12 23:19:20.500  1000  1000 D OkHttp: {"code":0,"success":true,"data":{"score":623,"level":"middle"}}
            """
        )

        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0]["request"]["cpu_name"], "22101316UCP")
        self.assertEqual(
            observations[0]["response"],
            {"code": 0, "success": True, "score": 623, "level": "middle"},
        )

    def test_modelportrait_parser_rejects_observation_before_explicit_window(self):
        reference_ms = 1783870200000
        since_ms = parse_logcat_epoch_ms("07-12 23:29:00.000 x", reference_ms)
        observations = parse_modelportrait_observations(
            """
07-12 23:19:20.000  1000  1000 D OkHttp: {"param":{"cpu_name":"old"},"query_type":"dynamic"}
07-12 23:19:20.500  1000  1000 D OkHttp: {"code":0,"success":true,"data":{"score":810,"level":"best"}}
07-12 23:29:10.000  1000  1000 D OkHttp: {"param":{"cpu_name":"new"},"query_type":"dynamic"}
07-12 23:29:10.500  1000  1000 D OkHttp: {"code":0,"success":true,"data":{"score":623,"level":"middle"}}
            """,
            since_epoch_ms=since_ms,
            reference_epoch_ms=reference_ms,
        )

        self.assertEqual(len(observations), 1)
        self.assertEqual(observations[0]["request"]["cpu_name"], "new")

    def test_modelportrait_parser_preserves_failed_response_status(self):
        observations = parse_modelportrait_observations(
            """
            D OkHttp: {"param":{"cpu_name":"device"},"query_type":"dynamic"}
            D OkHttp: {"code":-1,"success":false,"data":{"score":810,"level":"best"}}
            """
        )

        self.assertEqual(observations[0]["response"]["code"], -1)
        self.assertFalse(observations[0]["response"]["success"])

    def test_parse_appops_modes_extracts_media_modes(self):
        text = """
          READ_EXTERNAL_STORAGE: allow; time=+1h2m3s ago
          READ_MEDIA_IMAGES: allow
          READ_MEDIA_VIDEO: ignore
          READ_MEDIA_AUDIO: allow; rejectTime=+4s ago
          READ_MEDIA_VISUAL_USER_SELECTED: allow
          ACCESS_MEDIA_LOCATION: allow
          WRITE_MEDIA_IMAGES: allow
          WRITE_MEDIA_VIDEO: allow
          WRITE_MEDIA_AUDIO: allow
        """

        modes = parse_appops_modes(text)

        self.assertEqual(modes["READ_EXTERNAL_STORAGE"], "allow")
        self.assertEqual(modes["READ_MEDIA_IMAGES"], "allow")
        self.assertEqual(modes["READ_MEDIA_VIDEO"], "ignore")
        self.assertEqual(modes["READ_MEDIA_AUDIO"], "allow")
        self.assertEqual(modes["READ_MEDIA_VISUAL_USER_SELECTED"], "allow")
        self.assertEqual(modes["ACCESS_MEDIA_LOCATION"], "allow")
        self.assertEqual(modes["WRITE_MEDIA_IMAGES"], "allow")
        self.assertEqual(modes["WRITE_MEDIA_VIDEO"], "allow")
        self.assertEqual(modes["WRITE_MEDIA_AUDIO"], "allow")

    def test_parse_runtime_permission_grants_extracts_media_permissions(self):
        text = """
          runtime permissions:
            android.permission.POST_NOTIFICATIONS: granted=true, flags=[ USER_SET|USER_FIXED]
            android.permission.READ_EXTERNAL_STORAGE: granted=true
            android.permission.READ_MEDIA_IMAGES: granted=true
            android.permission.READ_MEDIA_VIDEO: granted=false
            android.permission.READ_MEDIA_AUDIO: granted=true
            android.permission.READ_MEDIA_VISUAL_USER_SELECTED: granted=true
            android.permission.ACCESS_MEDIA_LOCATION: granted=true
        """

        grants = parse_runtime_permission_grants(text)

        self.assertTrue(grants["android.permission.POST_NOTIFICATIONS"])
        self.assertTrue(grants["android.permission.READ_EXTERNAL_STORAGE"])
        self.assertTrue(grants["android.permission.READ_MEDIA_IMAGES"])
        self.assertFalse(grants["android.permission.READ_MEDIA_VIDEO"])
        self.assertTrue(grants["android.permission.READ_MEDIA_AUDIO"])
        self.assertTrue(grants["android.permission.READ_MEDIA_VISUAL_USER_SELECTED"])
        self.assertTrue(grants["android.permission.ACCESS_MEDIA_LOCATION"])

    def test_parse_media_residue_probe_extracts_paths(self):
        text = """
          path=/storage/emulated/0/Download/ks.sr0 owner=10109 group=1023 mode=660 size=6792 mtime=1781537837
          path=/storage/emulated/0/Download/ks.sr0.tmp owner=10134 group=1023 mode=660 size=12 mtime=1781537840
        """

        residue = parse_media_residue_probe(text)

        self.assertEqual(
            residue["paths"],
            [
                "/storage/emulated/0/Download/ks.sr0",
                "/storage/emulated/0/Download/ks.sr0.tmp",
            ],
        )
        self.assertEqual(residue["rows"][0]["owner"], "10109")
        self.assertEqual(residue["rows"][1]["size"], "12")

    def test_domain_resolution_rejects_runtime_proxy_marker_addresses(self):
        text = """
          domain=modelportrait.xiaohongshu.com
          PING modelportrait.xiaohongshu.com (198.18.0.148) 56(84) bytes of data.
          domain=upload.rnote.com
          PING upload.rnote.com (223.111.12.34) 56(84) bytes of data.
        """

        result = parse_domain_resolution_probe(text)

        self.assertEqual(result["unresolved"], ["modelportrait.xiaohongshu.com"])
        self.assertEqual(result["runtime_proxy_marker_domains"], ["modelportrait.xiaohongshu.com"])
        self.assertEqual(result["runtime_proxy_marker_addresses"], ["198.18.0.148"])
        self.assertFalse(result["rows"][0]["resolved"])
        self.assertTrue(result["rows"][1]["resolved"])

    def test_runtime_tun_fake_dns_probe_flags_moyunteng_tun_chain(self):
        text = """
          processes:
          shell        4000  1  /vendor/bin/s2.vendor
          ip_addr:
          8: t0: <POINTOPOINT,MULTICAST,NOARP,UP,LOWER_UP> mtu 1500
              inet 10.8.0.1/16 scope global t0
          ip_rule:
          10000: from all uidrange 0-99999 lookup 88
          table88:
          default dev t0 scope link
          198.18.0.0/15 dev t0 scope link
        """

        surface = parse_runtime_tun_fake_dns_probe(text)

        self.assertTrue(surface["has_s2_vendor"])
        self.assertTrue(surface["has_t0_interface"])
        self.assertTrue(surface["has_t0_gateway"])
        self.assertTrue(surface["has_lookup_88_rule"])
        self.assertTrue(surface["table88_routes"])
        self.assertEqual(surface["runtime_proxy_marker_addresses"], ["10.8.0.1", "198.18.0.0"])

    def test_local_surface_probe_parsers_are_tolerant(self):
        text = """
          contacts=10
          sms=6
          recent_log:
          seeded contacts sms and call logs
        """

        values = parse_key_value_lines(text)

        self.assertEqual(values["contacts"], "10")
        self.assertEqual(values["sms"], "6")
        self.assertNotIn("recent_log", values)
        self.assertEqual(parse_first_int("  media_images=7 "), 7)
        self.assertEqual(parse_first_int("no rows"), 0)

    def test_strict_reusable_gate_promotes_deep_warnings(self):
        checks = [
            {
                "name": "cloud_virtualization_markers_absent",
                "ok": False,
                "required": False,
                "detail": "warning only: cloud-phone boot markers should not leak",
                "value": {},
            },
            {
                "name": "xt_qtaguid_stats_available",
                "ok": False,
                "required": False,
                "detail": "warning only: legacy Android traffic stats path is absent",
                "value": "missing",
            },
        ]

        apply_strict_reusable_gate(checks)

        self.assertTrue(checks[0]["required"])
        self.assertTrue(checks[0]["detail"].startswith("deep-base-risk gate:"))
        self.assertFalse(checks[1]["required"])

    def test_strict_reusable_metadata_separates_deep_base_from_publish(self):
        metadata = preflight_result_metadata(strict_reusable=True, profile_ok=False)

        self.assertFalse(metadata["ok"])
        self.assertFalse(metadata["profile_ok"])
        self.assertEqual(metadata["validation_scope"], "deep-base-risk")
        self.assertFalse(metadata["deep_base_clean"])
        self.assertEqual(metadata["business_normal"], "not_evaluated")
        self.assertEqual(metadata["publish_proven"], "not_evaluated")
        self.assertIn("does not evaluate publish success", metadata["interpretation"])

    def test_strict_reusable_gate_keeps_proven_non_blockers_warning_only(self):
        checks = [
            {
                "name": "mobile_network_sub_id_consistent",
                "ok": False,
                "required": False,
                "detail": "warning only: subId may be slot-index-like on passing V3 controls",
                "value": {"network_sub_id": 0, "active_data_sub_id": 1},
            },
            {
                "name": "cpufreq_regular_files",
                "ok": False,
                "required": False,
                "detail": "warning only: cpufreq EISDIR was seen on a passing publish baseline",
                "value": {"bad_entries": ["cpu0"]},
            },
            {
                "name": "cpu_sysfs_not_data_backed",
                "ok": False,
                "required": False,
                "detail": "warning only: /sys/devices/system/cpu should not be overmounted by /data",
                "value": {"data_backed_cpu_sysfs_mounts": ["/sys/devices/system/cpu"]},
            },
        ]

        apply_strict_reusable_gate(checks)

        self.assertFalse(checks[0]["required"])
        self.assertFalse(checks[1]["required"])
        self.assertTrue(checks[2]["required"])

    def test_strict_reusable_gate_does_not_promote_q14_identity_by_default(self):
        checks = [
            {
                "name": "q14_identity_not_a16_route",
                "ok": False,
                "required": False,
                "detail": "warning only: Q14 validation must target Android 14",
                "value": {"release": "16"},
            }
        ]

        apply_strict_reusable_gate(checks)

        self.assertFalse(checks[0]["required"])

    def test_strict_reusable_gate_does_not_promote_phone_baseline_seed_script(self):
        checks = [
            {
                "name": "phone_local_surface_baseline_embedded",
                "ok": False,
                "required": False,
                "detail": "warning only: synthetic local-provider seeding is not proven necessary",
                "value": {},
            }
        ]

        apply_strict_reusable_gate(checks)

        self.assertFalse(checks[0]["required"])

    def test_q14_identity_surface_accepts_android_14_samsung(self):
        surface = q14_identity_surface(
            "14",
            "SM-S9010",
            "samsung/r0qzcx/r0q:14/UP1A.231005.007/S9010ZCS6EXE2:user/release-keys",
            "samsung",
        )

        self.assertTrue(surface["android_14"])
        self.assertEqual(surface["forbidden_markers"], [])

    def test_q14_identity_surface_rejects_a16_25019(self):
        surface = q14_identity_surface(
            "16",
            "25019PNF3C_16",
            "Xiaomi/xuanyuan/xuanyuan:16/BP4A.251205.006/123:user/release-keys",
            "Xiaomi",
        )

        self.assertFalse(surface["android_14"])
        self.assertIn("25019pnf3c", surface["forbidden_markers"])
        self.assertIn("xuanyuan", surface["forbidden_markers"])

    def test_partition_integrity_accepts_samsung_ota_kernel_dlkm_lineage(self):
        text = """
          ro.build.version.release=14
          ro.build.version.sdk=34
          ro.build.tags=release-keys
          ro.build.type=user
          ro.build.version.incremental=S9010ZCS6EXE2
          ro.build.fingerprint=samsung/dm1qzcx/dm1q:14/UP1A.231005.007/S9010ZCS6EXE2:user/release-keys
          ro.bootimage.build.version.release=12
          ro.bootimage.build.version.sdk=31
          ro.bootimage.build.tags=release-keys
          ro.bootimage.build.type=user
          ro.bootimage.build.version.incremental=S9010ZCS6EXE2
          ro.bootimage.build.fingerprint=samsung/dm1qzcx/dm1q:12/SP1A.210812.016/S9010ZCS6EXE2:user/release-keys
          ro.vendor.build.version.release=14
          ro.vendor.build.version.sdk=34
          ro.vendor.build.tags=release-keys
          ro.vendor.build.type=user
          ro.vendor.build.version.incremental=S9010ZCS6EXE2
          ro.vendor.build.fingerprint=samsung/dm1qzcx/dm1q:14/UP1A.231005.007/S9010ZCS6EXE2:user/release-keys
          ro.odm.build.version.release=14
          ro.odm.build.version.sdk=34
          ro.odm.build.tags=release-keys
          ro.odm.build.type=user
          ro.odm.build.version.incremental=S9010ZCS6EXE2
          ro.odm.build.fingerprint=samsung/dm1qzcx/dm1q:14/UP1A.231005.007/S9010ZCS6EXE2:user/release-keys
          ro.system_dlkm.build.version.release=14
          ro.system_dlkm.build.version.sdk=34
          ro.system_dlkm.build.tags=release-keys
          ro.system_dlkm.build.type=user
          ro.system_dlkm.build.version.incremental=S9010ZCS6EXE2
          ro.system_dlkm.build.fingerprint=samsung/dm1qzcx/dm1q:14/UP1A.231005.007/S9010ZCS6EXE2:user/release-keys
          ro.vendor_dlkm.build.version.release=12
          ro.vendor_dlkm.build.version.sdk=31
          ro.vendor_dlkm.build.tags=release-keys
          ro.vendor_dlkm.build.type=user
          ro.vendor_dlkm.build.version.incremental=S9010ZCS6EXE2
          ro.vendor_dlkm.build.fingerprint=samsung/dm1qzcx/dm1q:12/SP1A.210812.016/S9010ZCS6EXE2:user/release-keys
        """

        integrity = parse_partition_integrity(text)

        self.assertEqual(set(integrity["release_mismatches"]), {"bootimage", "vendor_dlkm"})
        self.assertEqual(set(integrity["sdk_mismatches"]), {"bootimage", "vendor_dlkm"})
        self.assertTrue(integrity["ota_kernel_dlkm_mismatch"]["accepted"])
        self.assertFalse(integrity["blocking_release_mismatches"])
        self.assertFalse(integrity["blocking_sdk_mismatches"])

    def test_partition_integrity_keeps_vendor_mismatch_blocking(self):
        text = """
          ro.build.version.release=14
          ro.build.version.sdk=34
          ro.build.tags=release-keys
          ro.build.type=user
          ro.build.version.incremental=S9010ZCS6EXE2
          ro.build.fingerprint=samsung/dm1qzcx/dm1q:14/UP1A.231005.007/S9010ZCS6EXE2:user/release-keys
          ro.bootimage.build.version.release=12
          ro.bootimage.build.version.sdk=31
          ro.bootimage.build.tags=release-keys
          ro.bootimage.build.type=user
          ro.bootimage.build.version.incremental=S9010ZCS6EXE2
          ro.bootimage.build.fingerprint=samsung/dm1qzcx/dm1q:12/SP1A.210812.016/S9010ZCS6EXE2:user/release-keys
          ro.vendor.build.version.release=13
          ro.vendor.build.version.sdk=33
          ro.vendor.build.tags=release-keys
          ro.vendor.build.type=user
          ro.vendor.build.version.incremental=S9010ZCS6EXE2
          ro.vendor.build.fingerprint=samsung/dm1qzcx/dm1q:13/TP1A.220624.014/S9010ZCS6EXE2:user/release-keys
        """

        integrity = parse_partition_integrity(text)

        self.assertFalse(integrity["ota_kernel_dlkm_mismatch"]["accepted"])
        self.assertIn("vendor", integrity["blocking_release_mismatches"])
        self.assertIn("vendor", integrity["blocking_sdk_mismatches"])

    def test_parse_telephony_surface_uses_registered_lte_cell(self):
        text = """
          mServiceState={mChannelNumber=2147483647,
            mNetworkRegistrationInfos=[
              NetworkRegistrationInfo{cellIdentity=CellIdentityLte:{ mCi=2147483647 mPci=2147483647 mTac=2147483647 }},
              NetworkRegistrationInfo{cellIdentity=CellIdentityLte:{ mCi=183724901 mPci=2147483647 mTac=43121 }}
            ]}
          mSignalStrength=SignalStrength:{mNr=CellSignalStrengthNr:{ ssRsrp = 2147483647 }}
          mCellInfo=[CellInfoLte:{mRegistered=YES CellIdentityLte:{ mCi=183724901 mPci=48 mTac=43121 mEarfcn=2147483647 }}]
        """

        surface = parse_telephony_surface(text)

        self.assertTrue(surface["has_plausible_registered_lte_cell"])
        self.assertFalse(surface["zero_lte_cell_identity"])
        self.assertFalse(surface["empty_cell_info"])
        self.assertEqual(surface["registered_lte_cell_count"], 1)

    def test_parse_telephony_surface_flags_placeholder_cell(self):
        text = """
          mCellIdentity=CellIdentityLte:{ mCi=0 mPci=2147483647 mTac=0 mEarfcn=2147483647}
          mCellInfo=[]
        """

        surface = parse_telephony_surface(text)

        self.assertFalse(surface["has_plausible_registered_lte_cell"])
        self.assertTrue(surface["zero_lte_cell_identity"])
        self.assertTrue(surface["empty_cell_info"])

    def test_parse_location_surface_marks_mock_locations(self):
        text = "last location=Location[myt 31.298900,120.585300 hAcc=30.0 et=+1s mock]"

        surface = parse_location_surface(text, expected_lat=31.2989, expected_lon=120.5853, expected_radius_km=150)

        self.assertTrue(surface["mock"])
        self.assertEqual(surface["last_provider"], "myt")
        self.assertEqual(surface["distance_to_expected_km"], 0.0)

    def test_strict_reusable_requires_expected_location(self):
        with patch.object(sys, "argv", ["xhs_android_env_preflight.py", "--serial", "127.0.0.1:5555", "--strict-reusable"]):
            with patch("sys.stderr", new_callable=StringIO):
                with self.assertRaises(SystemExit):
                    main()

    def test_modelportrait_gate_requires_explicit_validation_window(self):
        with patch.object(
            sys,
            "argv",
            [
                "xhs_android_env_preflight.py",
                "--serial",
                "127.0.0.1:5555",
                "--require-modelportrait-acceptable",
            ],
        ):
            with patch("sys.stderr", new_callable=StringIO):
                with self.assertRaises(SystemExit):
                    main()


if __name__ == "__main__":
    unittest.main()
