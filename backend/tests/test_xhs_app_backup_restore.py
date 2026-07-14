import os
import sys
import hashlib
import tarfile
import tempfile
import unittest
from unittest import mock
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"


os.environ.setdefault("SLOT_RUNTIME_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_AUTO_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_MESSAGE_REALTIME_ENABLED", "false")
os.environ.setdefault("XHS_ACCOUNT_PROFILE_SYNC_ENABLED", "false")
os.environ.setdefault("XHS_JSHOOK_COMMAND", str((PROJECT_ROOT / "jshook").resolve()))

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

import app.services.xhs_app_backup_restore as restore_module  # noqa: E402
from app.services.xhs_app_backup_restore import XHSAppBackupRestoreService  # noqa: E402
from app.services.xhs_readonly_scan import RemoteFileInfo, XHSReadonlyScanService  # noqa: E402


class _FakeRefreshClient:
    def __init__(self, existing_paths):
        self.existing_paths = dict(existing_paths)
        self.commands = []

    def execute_adb_command(self, command):
        self.commands.append(command)
        output = []
        for path, (size, mtime) in self.existing_paths.items():
            quoted_single = f"'{path}'"
            quoted_double = f'"{path}"'
            if path in command or quoted_single in command or quoted_double in command:
                output.append(f"{path}|{size}|{mtime}")
        return "\n".join(output)


class _FakePlanClient:
    def __init__(self):
        self.commands = []

    def execute_adb_command(self, command):
        self.commands.append(command)
        if "find " in command:
            return "\n".join(
                [
                    "/data/data/com.xingin.xhs/shared_prefs/com.xingin.xhs_preferences.xml|12|100",
                    "/data/data/com.xingin.xhs/files/mmkv/login_user_info_kv|34|101",
                    "/data/data/com.xingin.xhs/databases/msgDB|56|102",
                ]
            )
        if "app_webview/Cookies" in command:
            return "/data/data/com.xingin.xhs/app_webview/Cookies|78|103"
        return ""


class _FakeProfileClient:
    def __init__(self, package_dump):
        self.package_dump = package_dump
        self.commands = []

    def execute_adb_command(self, command):
        self.commands.append(command)
        if "pm path" in command:
            return "package:/data/app/com.xingin.xhs/base.apk"
        if "[ -e " in command:
            return "1"
        if "dumpsys package" in command:
            return self.package_dump
        return ""


class _FakeEnvironmentClient:
    def __init__(self):
        self.commands = []

    def execute_adb_command(self, command):
        self.commands.append(command)
        if "wm size" in command and "wm density" in command:
            return "Physical size: 1080x2400\nPhysical density: 420"
        if "cmd webviewupdate" in command and "dumpsys webviewupdate" in command:
            return "com.google.android.webview (version 123.0.1)"
        if "getprop" in command:
            return "[ro.build.version.security_patch]: [2026-04-01]"
        return ""


class _FakeRuntimeValidationClient:
    def __init__(self):
        self.commands = []

    def execute_adb_command(self, command):
        self.commands.append(command)
        if "uiautomator dump" in command:
            return ""
        if "cat /sdcard/xhs_ui_dump.xml" in command:
            return "<hierarchy />"
        return ""

    def download_file(self, remote_path):
        return b"<hierarchy />"


class _Runtime:
    def __init__(self, cloud_name="xhs-regbackup-slot1", host_ip="192.168.2.156"):
        self.cloud_name = cloud_name
        self.host_ip = host_ip


class _FakeDeviceOverlayClient:
    def __init__(self):
        self.commands = []

    def execute_adb_command(self, command):
        self.commands.append(command)
        if command.strip().startswith("getprop"):
            return "\n".join(
                [
                    "[ro.product.manufacturer]: [samsung]",
                    "[ro.product.brand]: [samsung]",
                    "[ro.product.model]: [SM-S711B]",
                    "[ro.serialno]: [serial1]",
                    "[ro.build.version.release]: [14]",
                    "[persist.sys.timezone]: [Asia/Shanghai]",
                    "[gsm.sim.operator.numeric]: [46001]",
                    "[gsm.sim.operator.alpha]: [Carrier]",
                    "[gsm.operator.iso-country]: [cn]",
                    "[persist.sys.locale]: [zh-CN]",
                ]
            )
        if "settings get secure android_id" in command:
            return "android123"
        if "dumpsys wifi" in command:
            return "SSID: \"wifi-one\"\nBSSID: aa:bb:cc:dd:ee:ff"
        if "dumpsys telephony.registry" in command:
            return "mLac=123 mCid=456"
        if "dumpsys phone" in command:
            return "IMEI: 123456789012345\nIMSI: 460011234567890\nLine1 Number: 13800138000"
        if "dumpsys location" in command:
            return "latitude=31.2 longitude=121.4"
        if "content query --uri content://telephony/siminfo" in command:
            return "Row: 0 icc_id=89860012345678901234, carrier_name=Carrier, number=13800138000"
        return ""


class _FakeApplyOverlayClient:
    def __init__(self):
        self.timeout = 30
        self.commands = []
        self.props = {"persist.sys.timezone": "Asia/Brunei"}
        self.secure_settings = {"android_id": "android123"}

    def execute_adb_command(self, command):
        self.commands.append(command)
        command_text = str(command or "")
        if "getprop" in command_text:
            return "\n".join(
                f"[{name}]: [{value}]"
                for name, value in sorted(self.props.items())
            )
        if "setprop persist.sys.timezone" in command_text:
            self.props["persist.sys.timezone"] = "Asia/Shanghai"
            return {"code": 200, "ret": ""}
        if "settings get secure android_id" in command_text:
            return {"code": 200, "ret": self.secure_settings["android_id"]}
        return {"code": 200, "ret": ""}

    def update_fingerprint(self, fingerprint):
        return {"code": 200, "msg": "ok"}

    def update_device_info(self, device_data):
        return {"code": 500, "msg": "task is not support!"}


class _FakeProxyPlanClient:
    pass


class _FakeRefreshRuntimeClient:
    def __init__(self, ready):
        self.ready = ready
        self.closed = False
        self.commands = []

    def execute_adb_command(self, command):
        self.commands.append(command)
        if self.ready:
            return "ready"
        raise RuntimeError("connection refused")

    def close(self):
        self.closed = True


class _FakeStrictCompareClient:
    pass


class _FakeDownloadResponse:
    def __init__(self, content):
        self.content = content
        self.headers = {}

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def raise_for_status(self):
        return None

    def iter_content(self, chunk_size):
        for start in range(0, len(self.content), chunk_size):
            yield self.content[start : start + chunk_size]


class _FakeDownloadSession:
    def __init__(self, content):
        self.content = content

    def get(self, url, timeout, stream):
        return _FakeDownloadResponse(self.content)


class _FakeDownloadClient:
    def __init__(self, content):
        self.session = _FakeDownloadSession(content)
        self.base_url = "http://127.0.0.1:30001"
        self.timeout = 30

    def upload_file(self):
        return None


class XHSAppBackupRestoreTests(unittest.TestCase):
    def test_new_device_register_slots_use_fast_restore_validation(self):
        self.assertTrue(
            XHSAppBackupRestoreService._is_dedicated_register_backup_cloud(
                "xhs-reg-device2-slot1"
            )
        )
        self.assertTrue(
            XHSAppBackupRestoreService._prefer_fast_post_restore_validation(
                _Runtime(cloud_name="xhs-reg-device2-slot1", host_ip="192.168.2.156")
            )
        )

    def test_non_register_private_lan_runtime_keeps_standard_validation(self):
        self.assertFalse(
            XHSAppBackupRestoreService._is_dedicated_register_backup_cloud("slot2")
        )
        self.assertFalse(
            XHSAppBackupRestoreService._prefer_fast_post_restore_validation(
                _Runtime(cloud_name="slot2", host_ip="192.168.2.156")
            )
        )

    def test_validate_local_archive_tolerates_volatile_bak_entries(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            archive_path = Path(temp_dir) / "xhs.tar.gz"
            existing = Path(temp_dir) / "login_user_info_kv"
            existing.write_text("ok", encoding="utf-8")
            with tarfile.open(archive_path, "w:gz") as archive:
                archive.add(
                    existing,
                    arcname="data/data/com.xingin.xhs/files/mmkv/login_user_info_kv",
                )

            result = XHSAppBackupRestoreService._validate_local_archive(
                archive_path,
                profile="state",
                expected_remote_paths=[
                    "/data/data/com.xingin.xhs/files/mmkv/login_user_info_kv",
                    "/data/data/com.xingin.xhs/shared_prefs/sp_cold_start.xml.bak",
                ],
            )

            self.assertTrue(result["valid"])
            self.assertEqual(
                result["tolerated_missing_entries"],
                ["data/data/com.xingin.xhs/shared_prefs/sp_cold_start.xml.bak"],
            )

    def test_validate_local_archive_still_blocks_missing_core_entries(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            archive_path = Path(temp_dir) / "xhs.tar.gz"
            existing = Path(temp_dir) / "sp_cold_start.xml"
            existing.write_text("ok", encoding="utf-8")
            with tarfile.open(archive_path, "w:gz") as archive:
                archive.add(
                    existing,
                    arcname="data/data/com.xingin.xhs/shared_prefs/sp_cold_start.xml",
                )

            with self.assertRaisesRegex(RuntimeError, "login_user_info_kv"):
                XHSAppBackupRestoreService._validate_local_archive(
                    archive_path,
                    profile="state",
                    expected_remote_paths=[
                        "/data/data/com.xingin.xhs/files/mmkv/login_user_info_kv",
                        "/data/data/com.xingin.xhs/shared_prefs/sp_cold_start.xml",
                    ],
                )

    def test_shared_pref_selection_prefers_live_xml_over_bak(self):
        files = [
            RemoteFileInfo("/data/data/com.xingin.xhs/shared_prefs/sp_cold_start.xml.bak", 10, 20),
            RemoteFileInfo("/data/data/com.xingin.xhs/shared_prefs/sp_cold_start.xml", 10, 10),
        ]

        selected = XHSReadonlyScanService.select_remote_files(
            files,
            hints=("sp_cold_start",),
            limit=2,
            require_suffix=(".xml", ".xml.bak", ".bak"),
        )

        self.assertEqual(selected[0].remote_path, "/data/data/com.xingin.xhs/shared_prefs/sp_cold_start.xml")

    def test_refresh_backup_plan_batches_file_stats_and_tolerates_volatile_missing(self):
        existing_path = "/data/data/com.xingin.xhs/files/mmkv/login_user_info_kv"
        missing_volatile_path = "/data/data/com.xingin.xhs/shared_prefs/sp_cold_start.xml.bak"
        client = _FakeRefreshClient({existing_path: (123, 456)})

        result = XHSAppBackupRestoreService._refresh_backup_plan_before_archive(
            client,
            {
                "profile": "state",
                "selected_files": [
                    RemoteFileInfo(existing_path, 1, 2),
                    RemoteFileInfo(missing_volatile_path, 3, 4),
                ],
            },
        )

        self.assertEqual(result["selected_remote_paths"], [existing_path])
        self.assertEqual(result["raw_size_bytes"], 123)
        self.assertEqual(result["skipped_volatile_paths"], [missing_volatile_path])
        self.assertEqual(len(client.commands), 1)

    def test_download_archive_returns_streaming_sha256(self):
        content = b"backup-data" * 1024
        with tempfile.TemporaryDirectory() as temp_dir:
            local_path = Path(temp_dir) / "xhs.tar.gz"

            result = XHSAppBackupRestoreService._download_archive(
                _FakeDownloadClient(content),
                "/sdcard/Download/xhs.tar.gz",
                local_path,
                expected_size=len(content),
            )

            self.assertEqual(local_path.read_bytes(), content)
            self.assertEqual(result["sha256"], hashlib.sha256(content).hexdigest())
            self.assertEqual(result["local_size_bytes"], len(content))

    def test_collect_app_state_file_infos_uses_batched_directory_scans(self):
        client = _FakePlanClient()

        files = XHSAppBackupRestoreService._collect_app_state_private_file_infos(
            client,
            "/data/data/com.xingin.xhs",
        )

        self.assertEqual(
            [file.remote_path for file in files],
            [
                "/data/data/com.xingin.xhs/shared_prefs/com.xingin.xhs_preferences.xml",
                "/data/data/com.xingin.xhs/files/mmkv/login_user_info_kv",
                "/data/data/com.xingin.xhs/databases/msgDB",
                "/data/data/com.xingin.xhs/app_webview/Cookies",
            ],
        )
        self.assertEqual(len(client.commands), 2)

    def test_package_profile_and_permissions_can_share_dumpsys_output(self):
        package_dump = "\n".join(
            [
                "  versionName=8.33.0",
                "  versionCode=8330000 minSdk=23 targetSdk=35",
                "  firstInstallTime=2026-05-01 10:00:00",
                "  lastUpdateTime=2026-05-01 10:00:00",
                "  runtime permissions:",
                "    android.permission.CAMERA: granted=true",
                "    android.permission.POST_NOTIFICATIONS: granted=false",
            ]
        )
        client = _FakeProfileClient(package_dump)

        package_profile = XHSAppBackupRestoreService._capture_package_profile(
            client,
            package_dump=package_dump,
        )
        permission_state = XHSAppBackupRestoreService._capture_runtime_permission_state(
            client,
            package_dump=package_dump,
        )

        self.assertEqual(package_profile["version_name"], "8.33.0")
        self.assertIn("android.permission.CAMERA", permission_state["granted_permissions"])
        self.assertIn("android.permission.POST_NOTIFICATIONS", permission_state["denied_permissions"])
        self.assertFalse(any("dumpsys package" in command for command in client.commands))

    def test_environment_profile_combines_screen_and_webview_commands(self):
        class Runtime:
            cloud_item = {
                "androidType": "android",
                "modelPath": "SM-S721B_v9",
                "image": "xhs-image",
            }

        client = _FakeEnvironmentClient()

        profile = XHSAppBackupRestoreService._capture_environment_profile(client, Runtime())

        self.assertEqual(profile["wm_size"], "1080x2400")
        self.assertEqual(profile["wm_density"], "420")
        self.assertEqual(profile["webview_package"], "com.google.android.webview")
        self.assertEqual(profile["webview_version"], "123.0.1")
        self.assertEqual(len([command for command in client.commands if "wm size" in command]), 1)
        self.assertEqual(len([command for command in client.commands if "cmd webviewupdate" in command]), 1)

    def test_runtime_validation_reuses_known_package_running_state(self):
        client = _FakeRuntimeValidationClient()

        result = XHSAppBackupRestoreService._capture_runtime_validation(
            client,
            snapshot={"owner_profile": {"owner_name": "tester"}},
            launch_if_needed=False,
            package_running_before=True,
            settle_seconds=0,
        )

        self.assertEqual(result["status"], "logged_in_hint")
        self.assertFalse(any("pidof" in command for command in client.commands))

    def test_device_overlay_reuses_collected_wifi_and_phone_dumps(self):
        client = _FakeDeviceOverlayClient()

        overlay = XHSAppBackupRestoreService._capture_explicit_device_overlay(client)

        self.assertEqual(overlay["summary"]["wifi_ssid"], "wifi-one")
        self.assertEqual(overlay["summary"]["wifi_bssid"], "aa:bb:cc:dd:ee:ff")
        self.assertEqual(overlay["summary"]["imei"], "123456789012345")
        self.assertEqual(overlay["summary"]["imsi"], "460011234567890")
        self.assertEqual(overlay["summary"]["phone_number"], "13800138000")
        self.assertEqual(len([command for command in client.commands if "dumpsys wifi" in command]), 1)
        self.assertEqual(len([command for command in client.commands if "dumpsys phone" in command]), 1)

    def test_explicit_device_overlay_replays_timezone_when_v3_props_fail(self):
        client = _FakeApplyOverlayClient()

        result = XHSAppBackupRestoreService._apply_explicit_device_overlay(
            client,
            {
                "supported": True,
                "fingerprint": {"timezone": "Asia/Shanghai"},
                "summary": {
                    "android_id": "android123",
                    "timezone": "Asia/Shanghai",
                },
                "device_props": [
                    {
                        "id": 0,
                        "name": "PropRw",
                        "description": "persist.sys.timezone",
                        "value": "Asia/Shanghai",
                    }
                ],
            },
        )

        self.assertTrue(result["applied"])
        self.assertEqual(result["device_props_error"], "回放设备属性返回失败: task is not support!")
        self.assertTrue(result["timezone_shell_fallback"]["matched"])
        self.assertEqual(result["timezone_shell_fallback"]["previous"], "Asia/Brunei")
        self.assertEqual(client.props["persist.sys.timezone"], "Asia/Shanghai")
        self.assertTrue(any("setprop persist.sys.timezone" in command for command in client.commands))

    def test_restore_proxy_plan_prefers_target_order_when_slots_differ(self):
        class Runtime:
            cloud_name = "xhs-regbackup-slot3"

        manifest = {
            "cloud_name": "xhs-regbackup-slot6",
            "myt_device_profile": {
                "cloud_name": "xhs-regbackup-slot6",
                "proxy": {
                    "ip": "s34444.ips5.vip",
                    "port": 9125,
                    "username": "u",
                    "password": "p",
                    "type": 2,
                },
            },
            "live_proxy_profile": {
                "ready": True,
                "proxy": {
                    "ip": "s34444.ips5.vip",
                    "port": 9125,
                    "username": "u",
                    "password": "p",
                    "type": 2,
                },
            },
        }
        fallback_calls = []
        evaluate_calls = []
        original_resolve_source = XHSAppBackupRestoreService._resolve_source_proxy_order_binding
        original_resolve_target = XHSAppBackupRestoreService._resolve_target_proxy_order_binding
        original_target_override = XHSAppBackupRestoreService._resolve_target_order_proxy_override
        original_evaluate = XHSAppBackupRestoreService._evaluate_proxy_candidate
        original_fallback = XHSAppBackupRestoreService._build_same_city_proxy_override
        try:
            XHSAppBackupRestoreService._resolve_source_proxy_order_binding = classmethod(
                lambda cls, source_manifest: {"slot": 6, "order_id": 3174297}
            )
            XHSAppBackupRestoreService._resolve_target_proxy_order_binding = classmethod(
                lambda cls, runtime: {"slot": 3, "order_id": 3174302}
            )

            def fake_target_override(cls, target_binding, *, client, **kwargs):
                return {
                    "status": "success",
                    "selected_proxy": {
                        "ip": "117.62.233.17",
                        "port": 9125,
                        "username": "3174302",
                        "password": "target",
                        "type": 2,
                    },
                    "target_binding": dict(target_binding or {}),
                }

            def fake_evaluate(cls, client, candidate):
                evaluate_calls.append(candidate)
                return {"available": True}

            XHSAppBackupRestoreService._resolve_target_order_proxy_override = classmethod(fake_target_override)
            XHSAppBackupRestoreService._evaluate_proxy_candidate = classmethod(fake_evaluate)

            def fake_fallback(cls, *args, **kwargs):
                fallback_calls.append((args, kwargs))
                return {"status": "failed"}

            XHSAppBackupRestoreService._build_same_city_proxy_override = classmethod(fake_fallback)

            plan = XHSAppBackupRestoreService._resolve_restore_proxy_plan(
                manifest,
                runtime=Runtime(),
                client=_FakeProxyPlanClient(),
            )
        finally:
            XHSAppBackupRestoreService._resolve_source_proxy_order_binding = original_resolve_source
            XHSAppBackupRestoreService._resolve_target_proxy_order_binding = original_resolve_target
            XHSAppBackupRestoreService._resolve_target_order_proxy_override = original_target_override
            XHSAppBackupRestoreService._evaluate_proxy_candidate = original_evaluate
            XHSAppBackupRestoreService._build_same_city_proxy_override = original_fallback

        self.assertEqual(plan["status"], "success")
        self.assertEqual(plan["selected_source"], "target_slot_order_proxy")
        self.assertEqual(plan["selected_proxy"]["ip"], "117.62.233.17")
        self.assertTrue(plan["rebind_to_target_slot"])
        self.assertEqual(evaluate_calls, [])
        self.assertEqual(fallback_calls, [])

    def test_target_proxy_binding_prefers_active_slot_order_over_runtime_inventory(self):
        class Runtime:
            cloud_name = "xhs-reg-device2-slot4"
            device_payload = {"target_index": 4}
            cloud_item = {
                "name": "xhs-reg-device2-slot4",
                "indexNum": 4,
                "s5User": "3283372",
                "s5IP": "124.236.76.166",
                "s5Port": "9125",
                "s5Type": "2",
            }

        binding = XHSAppBackupRestoreService._resolve_target_proxy_order_binding(Runtime())

        self.assertEqual(binding["order_id"], 3789504)
        self.assertEqual(binding["slot"], 4)
        self.assertEqual(binding["source"], "active_slot_binding")
        self.assertEqual(binding["runtime_order_id"], 3283372)
        self.assertEqual(binding["runtime_proxy"]["username"], "3283372")

    def test_running_proxy_guard_uses_runtime_host_api(self):
        class Runtime:
            host_api_url = "http://192.168.2.156:8000"

        created_host_apis = []
        load_calls = []

        class FakeSession:
            def __init__(self):
                self.closed = False

            def close(self):
                self.closed = True

        class FakeHostAPI:
            def __init__(self, base_url, timeout):
                self.base_url = base_url
                self.timeout = timeout
                self.session = FakeSession()
                created_host_apis.append(self)

        original_host_api = restore_module.MoyuntengHostAPI
        original_load = restore_module.XHSSlotProxyBindingService.load_running_proxy_usages_sync
        try:
            restore_module.MoyuntengHostAPI = FakeHostAPI

            def fake_load_running_proxy_usages_sync(*, config=None, host_api=None):
                load_calls.append({"config": config, "host_api": host_api})
                return [{"cloud_name": "xhs-reg-device2-slot4"}]

            restore_module.XHSSlotProxyBindingService.load_running_proxy_usages_sync = (
                fake_load_running_proxy_usages_sync
            )

            result = XHSAppBackupRestoreService._load_running_proxy_usages_for_runtime(Runtime())
        finally:
            restore_module.MoyuntengHostAPI = original_host_api
            restore_module.XHSSlotProxyBindingService.load_running_proxy_usages_sync = original_load

        self.assertEqual(result, [{"cloud_name": "xhs-reg-device2-slot4"}])
        self.assertEqual(len(created_host_apis), 1)
        self.assertEqual(created_host_apis[0].base_url, "http://192.168.2.156:8000")
        self.assertEqual(created_host_apis[0].timeout, 20)
        self.assertIs(load_calls[0]["host_api"], created_host_apis[0])
        self.assertTrue(created_host_apis[0].session.closed)

    def test_restore_proxy_plan_live_exchanges_same_benfu_order_when_original_proxy_fails(self):
        class Runtime:
            cloud_name = "xhs-regbackup-slot2"

        manifest = {
            "cloud_name": "xhs-regbackup-slot2",
            "myt_device_profile": {
                "cloud_name": "xhs-regbackup-slot2",
                "index_num": 2,
                "proxy": {
                    "ip": "117.62.235.80",
                    "port": 9125,
                    "username": "3174300",
                    "password": "old",
                    "type": 2,
                },
            },
            "live_proxy_profile": {
                "ready": True,
                "proxy": {
                    "ip": "1.194.219.251",
                    "port": 9125,
                    "username": "3174300",
                    "password": "old",
                    "type": 2,
                },
            },
        }
        target_override_calls = []
        fallback_calls = []
        original_resolve_source = XHSAppBackupRestoreService._resolve_source_proxy_order_binding
        original_resolve_target = XHSAppBackupRestoreService._resolve_target_proxy_order_binding
        original_target_override = XHSAppBackupRestoreService._resolve_target_order_proxy_override
        original_evaluate = XHSAppBackupRestoreService._evaluate_proxy_candidate
        original_fallback = XHSAppBackupRestoreService._build_same_city_proxy_override
        original_source_location = XHSAppBackupRestoreService._resolve_source_proxy_location
        try:
            XHSAppBackupRestoreService._resolve_source_proxy_order_binding = classmethod(
                lambda cls, source_manifest: {"slot": 2, "order_id": 3174300, "device_name": "xhs-regbackup-slot2"}
            )
            XHSAppBackupRestoreService._resolve_target_proxy_order_binding = classmethod(
                lambda cls, runtime: {"slot": 2, "order_id": 3174300, "device_name": "xhs-regbackup-slot2"}
            )
            XHSAppBackupRestoreService._resolve_source_proxy_location = classmethod(
                lambda cls, source_manifest, proxy, *, binding=None: {
                    "effective_region_raw": "河南",
                    "effective_city_raw": "郑州",
                }
            )
            XHSAppBackupRestoreService._evaluate_proxy_candidate = classmethod(
                lambda cls, client, candidate: {"available": True}
            )

            def fake_target_override(cls, target_binding, *, client, **kwargs):
                target_override_calls.append((dict(target_binding or {}), kwargs))
                return {
                    "status": "success",
                    "selected_proxy": {
                        "ip": "s104732.ips5.vip",
                        "port": 9125,
                        "username": "3174300",
                        "password": "new",
                        "type": 2,
                        "provider": "benfuip",
                    },
                    "exchange": {"requested": kwargs.get("require_live_exchange")},
                }

            XHSAppBackupRestoreService._resolve_target_order_proxy_override = classmethod(fake_target_override)

            def fake_fallback(cls, *args, **kwargs):
                fallback_calls.append((args, kwargs))
                return {"status": "failed"}

            XHSAppBackupRestoreService._build_same_city_proxy_override = classmethod(fake_fallback)

            plan = XHSAppBackupRestoreService._resolve_restore_proxy_plan(
                manifest,
                runtime=Runtime(),
                client=_FakeProxyPlanClient(),
                proxy_target_regions=["江苏"],
                proxy_target_cities=["苏州"],
            )
        finally:
            XHSAppBackupRestoreService._resolve_source_proxy_order_binding = original_resolve_source
            XHSAppBackupRestoreService._resolve_target_proxy_order_binding = original_resolve_target
            XHSAppBackupRestoreService._resolve_target_order_proxy_override = original_target_override
            XHSAppBackupRestoreService._evaluate_proxy_candidate = original_evaluate
            XHSAppBackupRestoreService._build_same_city_proxy_override = original_fallback
            XHSAppBackupRestoreService._resolve_source_proxy_location = original_source_location

        self.assertEqual(plan["status"], "success")
        self.assertEqual(plan["selected_source"], "target_order_live_exchange")
        self.assertFalse(plan["rebind_to_target_slot"])
        self.assertEqual(plan["proxy_target_regions"], ["江苏"])
        self.assertEqual(plan["proxy_target_cities"], ["苏州"])
        self.assertIsNone(plan["original_proxy_check"])
        self.assertEqual(len(target_override_calls), 1)
        self.assertTrue(target_override_calls[0][1]["require_live_exchange"])
        self.assertEqual(target_override_calls[0][1]["unavailable_proxy"]["ip"], "1.194.219.251")
        self.assertEqual(fallback_calls, [])

    def test_restore_proxy_plan_keeps_explicit_target_order_proxy_locked(self):
        class Runtime:
            cloud_name = "xhs-reg-device2-slot1"

        manifest = {
            "myt_device_profile": {
                "index_num": 2,
                "proxy": {
                    "ip": "1.194.219.251",
                    "port": 9125,
                    "username": "3174300",
                    "password": "old",
                    "type": 2,
                },
            },
        }
        target_override_calls = []
        registration_calls = []
        fallback_calls = []
        original_resolve_source = XHSAppBackupRestoreService._resolve_source_proxy_order_binding
        original_resolve_target = XHSAppBackupRestoreService._resolve_target_proxy_order_binding
        original_target_override = XHSAppBackupRestoreService._resolve_target_order_proxy_override
        original_registration = XHSAppBackupRestoreService._assign_restore_proxy_with_registration_flow
        original_evaluate = XHSAppBackupRestoreService._evaluate_proxy_candidate
        original_fallback = XHSAppBackupRestoreService._build_same_city_proxy_override
        try:
            XHSAppBackupRestoreService._resolve_source_proxy_order_binding = classmethod(
                lambda cls, source_manifest: {"slot": 2, "order_id": 3174300}
            )
            XHSAppBackupRestoreService._resolve_target_proxy_order_binding = classmethod(
                lambda cls, runtime: {"slot": 8, "order_id": 3271066}
            )

            def fake_registration(cls, *args, **kwargs):
                registration_calls.append((args, kwargs))
                return {"status": "failed"}

            def fake_target_override(cls, target_binding, *, client, **kwargs):
                target_override_calls.append((dict(target_binding or {}), kwargs))
                return {"status": "failed"}

            def fake_fallback(cls, *args, **kwargs):
                fallback_calls.append((args, kwargs))
                return {"status": "failed"}

            XHSAppBackupRestoreService._assign_restore_proxy_with_registration_flow = classmethod(fake_registration)
            XHSAppBackupRestoreService._resolve_target_order_proxy_override = classmethod(fake_target_override)
            XHSAppBackupRestoreService._build_same_city_proxy_override = classmethod(fake_fallback)
            XHSAppBackupRestoreService._evaluate_proxy_candidate = classmethod(
                lambda cls, client, candidate: {"available": True}
            )

            plan = XHSAppBackupRestoreService._resolve_restore_proxy_plan(
                manifest,
                runtime=Runtime(),
                client=_FakeProxyPlanClient(),
                explicit_proxy_override={
                    "ip": "121.238.245.112",
                    "port": 9125,
                    "username": "3271066",
                    "password": "pw",
                    "type": 2,
                },
                proxy_target_regions=["江苏"],
                proxy_target_cities=["苏州"],
            )
        finally:
            XHSAppBackupRestoreService._resolve_source_proxy_order_binding = original_resolve_source
            XHSAppBackupRestoreService._resolve_target_proxy_order_binding = original_resolve_target
            XHSAppBackupRestoreService._resolve_target_order_proxy_override = original_target_override
            XHSAppBackupRestoreService._assign_restore_proxy_with_registration_flow = original_registration
            XHSAppBackupRestoreService._evaluate_proxy_candidate = original_evaluate
            XHSAppBackupRestoreService._build_same_city_proxy_override = original_fallback

        self.assertEqual(plan["status"], "success")
        self.assertEqual(plan["selected_source"], "explicit_target_order_proxy_locked")
        self.assertEqual(plan["selected_proxy"]["ip"], "121.238.245.112")
        self.assertFalse(plan["rebind_to_target_slot"])
        self.assertTrue(plan["explicit_proxy_matches_target_order"])
        self.assertEqual(registration_calls, [])
        self.assertEqual(target_override_calls, [])
        self.assertEqual(fallback_calls, [])

    def test_restore_proxy_plan_keeps_explicit_source_order_same_region_proxy(self):
        class Runtime:
            cloud_name = "xhs-regbackup-slot1"

        manifest = {
            "myt_device_profile": {
                "index_num": 2,
                "proxy": {
                    "ip": "180.106.99.182",
                    "port": 9125,
                    "username": "3174300",
                    "password": "old",
                    "type": 2,
                },
            },
        }
        registration_calls = []
        target_override_calls = []
        original_resolve_source = XHSAppBackupRestoreService._resolve_source_proxy_order_binding
        original_resolve_target = XHSAppBackupRestoreService._resolve_target_proxy_order_binding
        original_registration = XHSAppBackupRestoreService._assign_restore_proxy_with_registration_flow
        original_target_override = XHSAppBackupRestoreService._resolve_target_order_proxy_override
        original_evaluate = XHSAppBackupRestoreService._evaluate_proxy_candidate
        try:
            XHSAppBackupRestoreService._resolve_source_proxy_order_binding = classmethod(
                lambda cls, source_manifest: {"slot": 2, "order_id": 3174300}
            )
            XHSAppBackupRestoreService._resolve_target_proxy_order_binding = classmethod(
                lambda cls, runtime: {"slot": 1, "order_id": 3172200}
            )

            def fake_registration(cls, *args, **kwargs):
                registration_calls.append((args, kwargs))
                return {"status": "failed"}

            def fake_target_override(cls, target_binding, *, client, **kwargs):
                target_override_calls.append((dict(target_binding or {}), kwargs))
                return {"status": "failed"}

            XHSAppBackupRestoreService._assign_restore_proxy_with_registration_flow = classmethod(fake_registration)
            XHSAppBackupRestoreService._resolve_target_order_proxy_override = classmethod(fake_target_override)
            XHSAppBackupRestoreService._evaluate_proxy_candidate = classmethod(
                lambda cls, client, candidate: {"available": True}
            )

            plan = XHSAppBackupRestoreService._resolve_restore_proxy_plan(
                manifest,
                runtime=Runtime(),
                client=_FakeProxyPlanClient(),
                explicit_proxy_override={
                    "ip": "121.238.245.148",
                    "port": 9125,
                    "username": "3174300",
                    "password": "new",
                    "type": 2,
                },
                proxy_target_regions=["江苏省"],
                proxy_target_cities=[],
            )
        finally:
            XHSAppBackupRestoreService._resolve_source_proxy_order_binding = original_resolve_source
            XHSAppBackupRestoreService._resolve_target_proxy_order_binding = original_resolve_target
            XHSAppBackupRestoreService._assign_restore_proxy_with_registration_flow = original_registration
            XHSAppBackupRestoreService._resolve_target_order_proxy_override = original_target_override
            XHSAppBackupRestoreService._evaluate_proxy_candidate = original_evaluate

        self.assertEqual(plan["status"], "success")
        self.assertEqual(plan["selected_source"], "explicit_source_order_same_region_proxy")
        self.assertEqual(plan["selected_proxy"]["username"], "3174300")
        self.assertFalse(plan["rebind_to_target_slot"])
        self.assertEqual(registration_calls, [])
        self.assertEqual(target_override_calls, [])

    def test_restore_registration_proxy_config_rejects_speedtest_fallback_by_default(self):
        class Runtime:
            cloud_name = "xhs-reg-device2-slot1"
            host_api_url = "http://192.168.2.156:8000"

        original_load = XHSAppBackupRestoreService._load_registration_proxy_config
        try:
            XHSAppBackupRestoreService._load_registration_proxy_config = classmethod(lambda cls: {})
            config = XHSAppBackupRestoreService._build_registration_proxy_config_for_restore(
                Runtime(),
                {"order_id": 3271066, "slot": 8},
                target_regions=["江苏省"],
                target_cities=[],
            )
        finally:
            XHSAppBackupRestoreService._load_registration_proxy_config = original_load

        self.assertTrue(config["restore_proxy_assignment"])
        self.assertFalse(config["allow_proxy_fallback_without_speedtest"])
        self.assertFalse(config["proxy_reuse_live_exchange_on_speedtest_failure"])
        self.assertEqual(config["proxy_target_region"], [])
        self.assertEqual(config["restore_reference_target_region"], ["江苏省"])
        self.assertFalse(config["require_proxy_region_match"])

    def test_restore_registration_proxy_config_can_opt_into_speedtest_fallback(self):
        class Runtime:
            cloud_name = "xhs-reg-device2-slot1"
            host_api_url = "http://192.168.2.156:8000"

        original_load = XHSAppBackupRestoreService._load_registration_proxy_config
        try:
            XHSAppBackupRestoreService._load_registration_proxy_config = classmethod(lambda cls: {})
            with mock.patch.dict(
                os.environ,
                {"XHS_RESTORE_ALLOW_PROXY_FALLBACK_WITHOUT_SPEEDTEST": "true"},
                clear=False,
            ):
                config = XHSAppBackupRestoreService._build_registration_proxy_config_for_restore(
                    Runtime(),
                    {"order_id": 3271066, "slot": 8},
                    target_regions=["江苏省"],
                    target_cities=[],
                )
        finally:
            XHSAppBackupRestoreService._load_registration_proxy_config = original_load

        self.assertTrue(config["allow_proxy_fallback_without_speedtest"])
        self.assertTrue(config["proxy_reuse_live_exchange_on_speedtest_failure"])

    def test_trusted_explicit_proxy_failure_retries_same_order_registration_flow(self):
        class Runtime:
            cloud_name = "xhs-regbackup-slot3"

        replacement = {
            "ip": "socks.example.test",
            "port": 9125,
            "username": "3352246",
            "password": "new",
            "type": 2,
        }
        with (
            mock.patch.object(
                XHSAppBackupRestoreService,
                "_resolve_source_proxy_order_binding",
                return_value={"slot": 3, "order_id": 3352246},
            ),
            mock.patch.object(
                XHSAppBackupRestoreService,
                "_resolve_target_proxy_order_binding",
                return_value={"slot": 3, "order_id": 3352246},
            ),
            mock.patch.object(
                XHSAppBackupRestoreService,
                "_resolve_source_proxy_location",
                return_value={},
            ),
            mock.patch.object(
                XHSAppBackupRestoreService,
                "_evaluate_proxy_candidate",
                return_value={"available": False},
            ),
            mock.patch.object(
                XHSAppBackupRestoreService,
                "_assign_restore_proxy_with_registration_flow",
                return_value={"status": "success", "selected_proxy": replacement},
            ) as assign_proxy,
        ):
            plan = XHSAppBackupRestoreService._resolve_restore_proxy_plan(
                {},
                runtime=Runtime(),
                client=object(),
                explicit_proxy_override={
                    "ip": "slow.example.test",
                    "port": 9125,
                    "username": "3352246",
                    "password": "old",
                    "type": 2,
                },
                proxy_target_regions=["江苏省"],
                proxy_target_cities=[],
                trust_explicit_proxy_override=True,
            )

        self.assertEqual(plan["status"], "success")
        self.assertEqual(plan["selected_source"], "target_order_registration_proxy_flow")
        self.assertEqual(plan["selected_proxy"], replacement)
        self.assertEqual(assign_proxy.call_args.kwargs["target_regions"], ["江苏省"])
        self.assertEqual(assign_proxy.call_args.kwargs["unavailable_proxy"]["ip"], "slow.example.test")

    def test_restore_proxy_plan_does_not_use_provider_node_name_as_target_city(self):
        class Runtime:
            cloud_name = "xhs-regbackup-slot4"
            host_api_url = "http://192.168.2.156:8000"

        manifest = {
            "myt_device_profile": {
                "index_num": 13,
                "proxy": {
                    "ip": "171.111.198.186",
                    "port": 9125,
                    "username": "3285143",
                    "password": "old",
                    "type": 2,
                },
            },
        }
        original_resolve_source = XHSAppBackupRestoreService._resolve_source_proxy_order_binding
        original_resolve_target = XHSAppBackupRestoreService._resolve_target_proxy_order_binding
        original_lookup = XHSAppBackupRestoreService._lookup_ip_location_sync
        original_find_checkpoint = XHSAppBackupRestoreService._find_checkpoint_proxy_record_for_proxy
        original_registration = XHSAppBackupRestoreService._assign_restore_proxy_with_registration_flow
        try:
            XHSAppBackupRestoreService._resolve_source_proxy_order_binding = classmethod(
                lambda cls, source_manifest: {"slot": 13, "order_id": 3285143}
            )
            XHSAppBackupRestoreService._resolve_target_proxy_order_binding = classmethod(
                lambda cls, runtime: {"slot": 10, "order_id": 3352245}
            )
            XHSAppBackupRestoreService._lookup_ip_location_sync = classmethod(
                lambda cls, ip: {"regionName": "广西", "city": "柳州"}
            )
            XHSAppBackupRestoreService._find_checkpoint_proxy_record_for_proxy = classmethod(
                lambda cls, proxy, slot_index=None, limit=200: {
                    "record": {
                        "provider_region": "",
                        "provider_city": "T南宁天翼云一区",
                        "provider_city_label": "南宁",
                        "regionName": "广西",
                        "city": "柳州",
                    },
                }
            )
            captured = {}

            def fake_registration(cls, runtime, target_binding, *, target_regions=None, target_cities=None, unavailable_proxy=None):
                captured["target_regions"] = list(target_regions or [])
                captured["target_cities"] = list(target_cities or [])
                return {
                    "status": "success",
                    "selected_proxy": {
                        "ip": "s55225.ips5.vip",
                        "port": 9125,
                        "username": "3352245",
                        "password": "new",
                        "type": 2,
                    },
                }

            XHSAppBackupRestoreService._assign_restore_proxy_with_registration_flow = classmethod(fake_registration)

            plan = XHSAppBackupRestoreService._resolve_restore_proxy_plan(
                manifest,
                runtime=Runtime(),
                client=_FakeProxyPlanClient(),
            )
        finally:
            XHSAppBackupRestoreService._resolve_source_proxy_order_binding = original_resolve_source
            XHSAppBackupRestoreService._resolve_target_proxy_order_binding = original_resolve_target
            XHSAppBackupRestoreService._lookup_ip_location_sync = original_lookup
            XHSAppBackupRestoreService._find_checkpoint_proxy_record_for_proxy = original_find_checkpoint
            XHSAppBackupRestoreService._assign_restore_proxy_with_registration_flow = original_registration

        self.assertEqual(plan["status"], "success")
        self.assertEqual(plan["source_geo"]["effective_region_raw"], "广西")
        self.assertEqual(plan["source_geo"]["effective_city_raw"], "柳州")
        self.assertEqual(plan["source_geo"]["checkpoint_labels"]["provider_city_raw"], "南宁")
        self.assertEqual(captured["target_regions"], ["广西"])
        self.assertEqual(captured["target_cities"], [])

    def test_target_runtime_rebind_relaxes_operator_overlay_mismatch(self):
        strict_compare = {
            "exact_match": False,
            "blocking_mismatches": {
                "device_overlay": {
                    "operator_code": {"source": "460073", "target": "460052"},
                    "operator_name": {"source": "中国移动", "target": "China Telecom"},
                }
            },
            "warnings": {},
        }
        proxy_plan = {
            "rebind_to_target_slot": True,
            "selected_source": "target_order_live_exchange",
        }

        relaxed = XHSAppBackupRestoreService._relax_strict_compare_for_target_runtime_rebind(
            strict_compare,
            proxy_plan,
            overlay_apply={"device_overlay": {"device_props_error": "task is not support!"}},
        )

        self.assertTrue(relaxed["exact_match"])
        self.assertEqual(relaxed["blocking_mismatches"], {})
        self.assertIn("target_runtime_rebind_overlay", relaxed["warnings"])

    def test_registration_proxy_flow_relaxes_strict_proxy_mismatch(self):
        strict_compare = {
            "exact_match": False,
            "blocking_mismatches": {
                "proxy": {
                    "username": {"source": "3174299", "target": "3271066"},
                    "ip": {"source": "old", "target": "new"},
                }
            },
            "warnings": {},
        }
        proxy_plan = {
            "selected_source": "target_order_registration_proxy_flow",
            "target_registration_proxy_assignment": {"status": "success"},
        }

        relaxed = XHSAppBackupRestoreService._relax_strict_compare_for_proxy_fallback(
            strict_compare,
            proxy_plan,
        )

        self.assertTrue(relaxed["exact_match"])
        self.assertEqual(relaxed["blocking_mismatches"], {})
        self.assertEqual(
            relaxed["warnings"]["proxy_fallback"]["match_scope"],
            "target_order_registration_proxy_flow",
        )

    def test_explicit_target_order_proxy_lock_relaxes_strict_proxy_mismatch(self):
        strict_compare = {
            "exact_match": False,
            "blocking_mismatches": {
                "proxy": {
                    "username": {"source": "3283372", "target": "3174300"},
                    "ip": {"source": "old", "target": "new"},
                    "password": {"source": "oldpw", "target": "newpw"},
                }
            },
            "warnings": {},
        }
        proxy_plan = {
            "selected_source": "explicit_target_order_proxy_locked",
            "explicit_proxy_matches_target_order": True,
        }

        relaxed = XHSAppBackupRestoreService._relax_strict_compare_for_proxy_fallback(
            strict_compare,
            proxy_plan,
        )

        self.assertTrue(relaxed["exact_match"])
        self.assertEqual(relaxed["blocking_mismatches"], {})
        self.assertEqual(
            relaxed["warnings"]["proxy_fallback"]["match_scope"],
            "explicit_target_order_proxy_locked",
        )

    def test_explicit_source_order_same_region_proxy_relaxes_strict_proxy_mismatch(self):
        strict_compare = {
            "exact_match": False,
            "blocking_mismatches": {
                "proxy": {
                    "ip": {"source": "s104814.ips5.vip", "target": "s55363.ips5.vip"},
                    "password": {"source": "oldpw", "target": "newpw"},
                }
            },
            "warnings": {},
        }
        proxy_plan = {
            "selected_source": "explicit_source_order_same_region_proxy",
            "selected_proxy": {
                "username": "3174298",
                "ip": "121.227.217.104",
            },
        }

        relaxed = XHSAppBackupRestoreService._relax_strict_compare_for_proxy_fallback(
            strict_compare,
            proxy_plan,
        )

        self.assertTrue(relaxed["exact_match"])
        self.assertEqual(relaxed["blocking_mismatches"], {})
        self.assertEqual(relaxed["warnings"]["proxy_fallback"]["match_scope"], "region")
        self.assertEqual(
            relaxed["warnings"]["proxy_fallback"]["selected_source"],
            "explicit_source_order_same_region_proxy",
        )

    def test_trusted_explicit_proxy_override_relaxes_strict_proxy_mismatch(self):
        strict_compare = {
            "exact_match": False,
            "blocking_mismatches": {
                "proxy": {
                    "ip": {"source": "s104957.ips5.vip", "target": "s55329.ips5.vip"},
                }
            },
            "warnings": {},
        }
        proxy_plan = {
            "selected_source": "trusted_explicit_proxy_override",
            "selected_proxy": {
                "username": "3174298",
                "ip": "s55329.ips5.vip",
                "public_ip": "114.218.88.195",
            },
            "trust_explicit_proxy_override": True,
        }

        relaxed = XHSAppBackupRestoreService._relax_strict_compare_for_proxy_fallback(
            strict_compare,
            proxy_plan,
        )

        self.assertTrue(relaxed["exact_match"])
        self.assertEqual(relaxed["blocking_mismatches"], {})
        self.assertEqual(relaxed["warnings"]["proxy_fallback"]["match_scope"], "explicit")
        self.assertEqual(
            relaxed["warnings"]["proxy_fallback"]["selected_source"],
            "trusted_explicit_proxy_override",
        )

    def test_target_runtime_rebind_keeps_non_operator_overlay_mismatch_blocking(self):
        strict_compare = {
            "exact_match": False,
            "blocking_mismatches": {
                "device_overlay": {
                    "operator_code": {"source": "460073", "target": "460052"},
                    "imei": {"source": "123456789012345", "target": "923456789012345"},
                }
            },
            "warnings": {},
        }
        proxy_plan = {
            "rebind_to_target_slot": True,
            "selected_source": "target_slot_order_proxy",
        }

        relaxed = XHSAppBackupRestoreService._relax_strict_compare_for_target_runtime_rebind(
            strict_compare,
            proxy_plan,
        )

        self.assertFalse(relaxed["exact_match"])
        self.assertEqual(
            relaxed["blocking_mismatches"]["device_overlay"],
            {"imei": {"source": "123456789012345", "target": "923456789012345"}},
        )

    def test_final_strict_clone_overlay_replays_overlay_without_proxy_or_model(self):
        class Runtime:
            cloud_name = "xhs-reg-device2-slot1"
            api_version = "v3"

        calls = []
        original_apply = XHSAppBackupRestoreService._apply_manifest_device_info
        original_shell = XHSAppBackupRestoreService._shell
        try:
            def fake_apply(cls, runtime, local_manifest, **kwargs):
                calls.append(kwargs)
                return {"applied": True, "device_overlay": {"android_id_shell_fallback": {"matched": True}}}

            XHSAppBackupRestoreService._apply_manifest_device_info = classmethod(fake_apply)
            XHSAppBackupRestoreService._shell = staticmethod(lambda client, command: "")

            result = XHSAppBackupRestoreService._apply_final_strict_clone_overlay(
                Runtime(),
                {"device_overlay": {"supported": True, "summary": {"android_id": "android1"}}},
                client=object(),
                enabled=True,
            )
        finally:
            XHSAppBackupRestoreService._apply_manifest_device_info = original_apply
            XHSAppBackupRestoreService._shell = original_shell

        self.assertTrue(result["applied"])
        self.assertEqual(result["phase"], "final_strict_clone_overlay")
        self.assertEqual(len(calls), 1)
        self.assertFalse(calls[0]["apply_native_device_info"])
        self.assertTrue(calls[0]["apply_explicit_overlay"])
        self.assertFalse(calls[0]["apply_host_model"])
        self.assertFalse(calls[0]["apply_proxy"])
        self.assertTrue(calls[0]["allow_v3_overlay_without_native_payload"])

    def test_evaluate_proxy_candidate_rejects_runtime_ready_when_endpoint_fails(self):
        original_endpoint_probe = XHSAppBackupRestoreService._probe_proxy_endpoint_with_retries
        original_runtime_probe = XHSAppBackupRestoreService._probe_proxy_via_runtime
        try:
            XHSAppBackupRestoreService._probe_proxy_endpoint_with_retries = classmethod(
                lambda cls, proxy: {
                    "available": False,
                    "final": {
                        "return_code": 97,
                        "stderr": "User was rejected by the SOCKS5 server",
                    },
                }
            )
            XHSAppBackupRestoreService._probe_proxy_via_runtime = classmethod(
                lambda cls, client, proxy: {
                    "available": True,
                    "ready_payload": {"ready": True},
                }
            )

            result = XHSAppBackupRestoreService._evaluate_proxy_candidate(
                _FakeProxyPlanClient(),
                {"ip": "203.55.129.166", "port": 9125, "username": "u", "password": "p", "type": 2},
            )
        finally:
            XHSAppBackupRestoreService._probe_proxy_endpoint_with_retries = original_endpoint_probe
            XHSAppBackupRestoreService._probe_proxy_via_runtime = original_runtime_probe

        self.assertFalse(result["available"])
        self.assertIsNone(result["accepted_by"])
        self.assertTrue(result["runtime_probe"]["available"])

    def test_refresh_client_after_runtime_changes_waits_for_new_ready_client(self):
        class Runtime:
            cloud_name = "xhs-regbackup-slot3"
            host_ip = "192.168.2.125"
            api_port = 30201
            adb_port = 30200
            api_version = "v3"

        stale_client = _FakeRefreshRuntimeClient(ready=False)
        ready_client = _FakeRefreshRuntimeClient(ready=True)
        original_wait = XHSAppBackupRestoreService._wait_runtime_command_ready
        original_client = XHSAppBackupRestoreService._client
        try:
            XHSAppBackupRestoreService._wait_runtime_command_ready = classmethod(
                lambda cls, runtime, timeout_seconds=120, interval_seconds=3.0, stable_successes_required=1: runtime
            )
            XHSAppBackupRestoreService._client = staticmethod(
                lambda runtime, timeout_seconds=30: ready_client
            )

            runtime, client, refresh = XHSAppBackupRestoreService._refresh_client_after_runtime_changes(
                Runtime(),
                stale_client,
                timeout_seconds=120,
                wait_timeout_seconds=1,
            )
        finally:
            XHSAppBackupRestoreService._wait_runtime_command_ready = original_wait
            XHSAppBackupRestoreService._client = original_client

        self.assertIs(client, ready_client)
        self.assertTrue(stale_client.closed)
        self.assertTrue(refresh["refreshed"])
        self.assertEqual(refresh["reason"], "runtime_changed_or_restarted")

    def test_strict_clone_compare_reuses_cached_target_profiles(self):
        class Runtime:
            host_api_url = "http://127.0.0.1:8000"
            cloud_name = "xhs-regbackup-slot3"

        calls = {
            "environment": 0,
            "permissions": 0,
            "package": 0,
            "overlay": 0,
            "proxy": 0,
        }
        source_manifest = {
            "environment_profile": {
                "android_type": "V3",
                "image": "image",
                "model_path": "SM-S711B",
                "webview_package": "com.google.android.webview",
                "webview_version": "128",
                "wm_size": "1080x2340",
                "wm_density": "450",
            },
            "myt_device_profile": {
                "android_type": "V3",
                "model_path": "SM-S711B",
                "image": "image",
                "dns": "223.5.5.5",
                "dobox_fps": "24",
            },
            "device_overlay": {
                "summary": {
                    "model": "SM-S711B",
                    "serial_number": "serial1",
                    "android_id": "android1",
                    "imei": "123456789012345",
                    "imsi": "460011234567890",
                    "iccid": "89860012345678901234",
                    "operator_code": "46001",
                    "operator_name": "Carrier",
                    "timezone": "Asia/Shanghai",
                    "language": "zh",
                    "country": "CN",
                }
            },
            "runtime_permission_state": {
                "supported": True,
                "granted_permissions": ["android.permission.POST_NOTIFICATIONS"],
            },
            "live_proxy_profile": {
                "ready": True,
                "proxy": {
                    "ip": "proxy.example",
                    "port": 9125,
                    "username": "u",
                    "password": "p",
                    "type": 2,
                },
            },
            "package_profile": {
                "version_name": "9.17.3",
                "version_code": "9173801",
            },
        }
        cached_env = dict(source_manifest["environment_profile"])
        cached_permissions = dict(source_manifest["runtime_permission_state"])
        cached_package = dict(source_manifest["package_profile"])

        original_resolve = XHSAppBackupRestoreService.resolve_cloud_runtime
        original_capture_env = XHSAppBackupRestoreService._capture_environment_profile
        original_build_host = XHSAppBackupRestoreService._build_myt_device_profile
        original_capture_overlay = XHSAppBackupRestoreService._capture_explicit_device_overlay
        original_capture_permissions = XHSAppBackupRestoreService._capture_runtime_permission_state
        original_capture_proxy = XHSAppBackupRestoreService._capture_live_proxy_profile
        original_capture_package = XHSAppBackupRestoreService._capture_package_profile
        try:
            XHSAppBackupRestoreService.resolve_cloud_runtime = classmethod(
                lambda cls, host_api_url, cloud_name: Runtime()
            )

            def capture_env(cls, client, runtime):
                calls["environment"] += 1
                return cached_env

            def capture_permissions(cls, client):
                calls["permissions"] += 1
                return cached_permissions

            def capture_package(cls, client):
                calls["package"] += 1
                return cached_package

            def capture_overlay(cls, client):
                calls["overlay"] += 1
                return source_manifest["device_overlay"]

            def capture_proxy(cls, client):
                calls["proxy"] += 1
                return source_manifest["live_proxy_profile"]

            XHSAppBackupRestoreService._capture_environment_profile = classmethod(capture_env)
            XHSAppBackupRestoreService._build_myt_device_profile = classmethod(
                lambda cls, runtime: source_manifest["myt_device_profile"]
            )
            XHSAppBackupRestoreService._capture_explicit_device_overlay = classmethod(capture_overlay)
            XHSAppBackupRestoreService._capture_runtime_permission_state = classmethod(capture_permissions)
            XHSAppBackupRestoreService._capture_live_proxy_profile = classmethod(capture_proxy)
            XHSAppBackupRestoreService._capture_package_profile = classmethod(capture_package)

            compare = XHSAppBackupRestoreService._build_strict_clone_compare(
                source_manifest=source_manifest,
                runtime=Runtime(),
                client=_FakeStrictCompareClient(),
                target_environment_profile=cached_env,
                target_runtime_permission_state=cached_permissions,
                target_package_profile=cached_package,
            )
        finally:
            XHSAppBackupRestoreService.resolve_cloud_runtime = original_resolve
            XHSAppBackupRestoreService._capture_environment_profile = original_capture_env
            XHSAppBackupRestoreService._build_myt_device_profile = original_build_host
            XHSAppBackupRestoreService._capture_explicit_device_overlay = original_capture_overlay
            XHSAppBackupRestoreService._capture_runtime_permission_state = original_capture_permissions
            XHSAppBackupRestoreService._capture_live_proxy_profile = original_capture_proxy
            XHSAppBackupRestoreService._capture_package_profile = original_capture_package

        self.assertTrue(compare["exact_match"])
        self.assertEqual(calls["environment"], 0)
        self.assertEqual(calls["permissions"], 0)
        self.assertEqual(calls["package"], 0)
        self.assertEqual(calls["overlay"], 1)
        self.assertEqual(calls["proxy"], 1)

    def test_strict_clone_compare_warns_when_target_screen_metrics_missing(self):
        class Runtime:
            host_api_url = "http://127.0.0.1:8000"
            cloud_name = "xhs-regbackup-slot3"

        source_manifest = {
            "environment_profile": {
                "android_type": "V3",
                "image": "image",
                "model_path": "SM-S711B",
                "webview_package": "com.google.android.webview",
                "webview_version": "128",
                "wm_size": "1080x2340",
                "wm_density": "450",
            },
            "myt_device_profile": {
                "android_type": "V3",
                "model_path": "SM-S711B",
                "image": "image",
                "dns": "223.5.5.5",
                "dobox_fps": "24",
            },
            "device_overlay": {
                "summary": {
                    "model": "SM-S711B",
                    "serial_number": "serial1",
                    "android_id": "android1",
                    "imei": "123456789012345",
                    "imsi": "460011234567890",
                    "iccid": "89860012345678901234",
                    "operator_code": "46001",
                    "operator_name": "Carrier",
                    "timezone": "Asia/Shanghai",
                    "language": "zh",
                    "country": "CN",
                }
            },
            "runtime_permission_state": {
                "supported": True,
                "granted_permissions": ["android.permission.POST_NOTIFICATIONS"],
            },
            "live_proxy_profile": {
                "ready": True,
                "proxy": {
                    "ip": "proxy.example",
                    "port": 9125,
                    "username": "u",
                    "password": "p",
                    "type": 2,
                },
            },
            "package_profile": {
                "version_name": "9.17.3",
                "version_code": "9173801",
            },
        }
        target_env = dict(source_manifest["environment_profile"])
        target_env["wm_size"] = None
        target_env["wm_density"] = ""

        original_resolve = XHSAppBackupRestoreService.resolve_cloud_runtime
        original_build_host = XHSAppBackupRestoreService._build_myt_device_profile
        original_capture_overlay = XHSAppBackupRestoreService._capture_explicit_device_overlay
        original_capture_proxy = XHSAppBackupRestoreService._capture_live_proxy_profile
        try:
            XHSAppBackupRestoreService.resolve_cloud_runtime = classmethod(
                lambda cls, host_api_url, cloud_name: Runtime()
            )
            XHSAppBackupRestoreService._build_myt_device_profile = classmethod(
                lambda cls, runtime: source_manifest["myt_device_profile"]
            )
            XHSAppBackupRestoreService._capture_explicit_device_overlay = classmethod(
                lambda cls, client: source_manifest["device_overlay"]
            )
            XHSAppBackupRestoreService._capture_live_proxy_profile = classmethod(
                lambda cls, client: source_manifest["live_proxy_profile"]
            )

            compare = XHSAppBackupRestoreService._build_strict_clone_compare(
                source_manifest=source_manifest,
                runtime=Runtime(),
                client=_FakeStrictCompareClient(),
                target_environment_profile=target_env,
                target_runtime_permission_state=source_manifest["runtime_permission_state"],
                target_package_profile=source_manifest["package_profile"],
            )
        finally:
            XHSAppBackupRestoreService.resolve_cloud_runtime = original_resolve
            XHSAppBackupRestoreService._build_myt_device_profile = original_build_host
            XHSAppBackupRestoreService._capture_explicit_device_overlay = original_capture_overlay
            XHSAppBackupRestoreService._capture_live_proxy_profile = original_capture_proxy

        self.assertTrue(compare["exact_match"])
        self.assertNotIn("environment", compare["blocking_mismatches"])
        self.assertEqual(
            compare["warnings"].get("environment_unverified_fields"),
            ["wm_size", "wm_density"],
        )

    def test_strict_clone_compare_recaptures_when_target_required_fields_missing(self):
        class Runtime:
            host_api_url = "http://127.0.0.1:8000"
            cloud_name = "xhs-regbackup-slot3"

        source_manifest = {
            "environment_profile": {
                "android_type": "V3",
                "image": "image",
                "model_path": "SM-S711B",
                "webview_package": "com.google.android.webview",
                "webview_version": "128",
            },
            "myt_device_profile": {
                "android_type": "V3",
                "model_path": "SM-S711B",
                "image": "image",
                "dns": "223.5.5.5",
                "dobox_fps": "24",
            },
            "device_overlay": {
                "summary": {
                    "model": "SM-S711B",
                    "serial_number": "serial1",
                    "android_id": "android1",
                    "imei": "123456789012345",
                    "imsi": "460011234567890",
                    "iccid": "89860012345678901234",
                    "operator_code": "46001",
                    "operator_name": "Carrier",
                    "timezone": "Asia/Shanghai",
                    "language": "zh",
                    "country": "CN",
                }
            },
            "runtime_permission_state": {
                "supported": True,
                "granted_permissions": ["android.permission.POST_NOTIFICATIONS"],
            },
            "live_proxy_profile": {
                "ready": True,
                "proxy": {
                    "ip": "proxy.example",
                    "port": 9125,
                    "username": "u",
                    "password": "p",
                    "type": 2,
                },
            },
            "package_profile": {
                "version_name": "9.17.3",
                "version_code": "9173801",
            },
        }
        stale_env = {
            "android_type": "V3",
            "image": "image",
            "model_path": "SM-S711B",
            "webview_package": None,
            "webview_version": None,
        }
        stale_overlay = {
            "summary": {
                "serial_number": "serial1",
                "android_id": "android1",
                "imei": "123456789012345",
                "imsi": "460011234567890",
                "iccid": "89860012345678901234",
                "operator_code": "46001",
                "operator_name": "Carrier",
            }
        }
        calls = {"refresh": 0}

        original_resolve = XHSAppBackupRestoreService.resolve_cloud_runtime
        original_wait = XHSAppBackupRestoreService._wait_runtime_command_ready
        original_build_host = XHSAppBackupRestoreService._build_myt_device_profile
        original_capture_overlay = XHSAppBackupRestoreService._capture_explicit_device_overlay
        original_capture_proxy = XHSAppBackupRestoreService._capture_live_proxy_profile
        original_capture_env = XHSAppBackupRestoreService._capture_environment_profile
        original_capture_permissions = XHSAppBackupRestoreService._capture_runtime_permission_state
        original_capture_package = XHSAppBackupRestoreService._capture_package_profile
        original_sleep = restore_module.time.sleep
        try:
            XHSAppBackupRestoreService.resolve_cloud_runtime = classmethod(
                lambda cls, host_api_url, cloud_name: Runtime()
            )
            XHSAppBackupRestoreService._wait_runtime_command_ready = classmethod(
                lambda cls, runtime, timeout_seconds=30, interval_seconds=1.0, stable_successes_required=1: runtime
            )
            XHSAppBackupRestoreService._build_myt_device_profile = classmethod(
                lambda cls, runtime: source_manifest["myt_device_profile"]
            )
            XHSAppBackupRestoreService._capture_explicit_device_overlay = classmethod(
                lambda cls, client: stale_overlay
            )
            XHSAppBackupRestoreService._capture_live_proxy_profile = classmethod(
                lambda cls, client: source_manifest["live_proxy_profile"]
            )
            XHSAppBackupRestoreService._capture_environment_profile = classmethod(
                lambda cls, client, runtime: source_manifest["environment_profile"]
            )
            XHSAppBackupRestoreService._capture_runtime_permission_state = classmethod(
                lambda cls, client: source_manifest["runtime_permission_state"]
            )
            XHSAppBackupRestoreService._capture_package_profile = classmethod(
                lambda cls, client: source_manifest["package_profile"]
            )
            restore_module.time.sleep = lambda seconds: None

            def refresh_profiles(cls, *, runtime, client):
                calls["refresh"] += 1
                return {
                    "runtime": runtime,
                    "client": client,
                    "environment": source_manifest["environment_profile"],
                    "overlay": source_manifest["device_overlay"],
                    "permissions": source_manifest["runtime_permission_state"],
                    "proxy": source_manifest["live_proxy_profile"],
                    "package": source_manifest["package_profile"],
                }

            with mock.patch.object(
                XHSAppBackupRestoreService,
                "_refresh_strict_clone_target_profiles",
                new=classmethod(refresh_profiles),
            ):
                compare = XHSAppBackupRestoreService._build_strict_clone_compare(
                    source_manifest=source_manifest,
                    runtime=Runtime(),
                    client=_FakeStrictCompareClient(),
                    target_environment_profile=stale_env,
                    target_runtime_permission_state=source_manifest["runtime_permission_state"],
                    target_package_profile=source_manifest["package_profile"],
                )
        finally:
            XHSAppBackupRestoreService.resolve_cloud_runtime = original_resolve
            XHSAppBackupRestoreService._wait_runtime_command_ready = original_wait
            XHSAppBackupRestoreService._build_myt_device_profile = original_build_host
            XHSAppBackupRestoreService._capture_explicit_device_overlay = original_capture_overlay
            XHSAppBackupRestoreService._capture_live_proxy_profile = original_capture_proxy
            XHSAppBackupRestoreService._capture_environment_profile = original_capture_env
            XHSAppBackupRestoreService._capture_runtime_permission_state = original_capture_permissions
            XHSAppBackupRestoreService._capture_package_profile = original_capture_package
            restore_module.time.sleep = original_sleep

        self.assertEqual(calls["refresh"], 1)
        self.assertTrue(compare["exact_match"])
        self.assertEqual(
            compare["warnings"]["target_profiles_recaptured"]["reason"],
            "target_missing_fields",
        )


if __name__ == "__main__":
    unittest.main()
