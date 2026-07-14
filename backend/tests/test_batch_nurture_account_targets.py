import sys
import unittest
from pathlib import Path
from unittest import mock


PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = PROJECT_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.batch_nurture_service import BatchNurtureService  # noqa: E402
from app.services.xhs_proxy_reuse_guard import XHSProxyReuseGuard  # noqa: E402


class BatchNurtureAccountTargetTests(unittest.IsolatedAsyncioTestCase):
    def _hidden_account(self):
        return {
            "id": 704,
            "phone": "xa5e8696c72e8",
            "nickname": "小红薯69D8A08C",
            "display_name": "小红薯69D8A08C",
            "xhs_user_id": "95875950012",
            "profile_source": "readonly_sync",
            "is_auto_created": True,
            "current_ip": "1.194.219.251",
            "proxy_region": "河南",
            "runtime_history_preview": [
                {
                    "slot_index": 2,
                    "cloud_name": "old-cloud",
                    "device_id": 5,
                }
            ],
        }

    async def test_hidden_selected_account_can_restore_from_local_app_backup(self):
        service = BatchNurtureService(mock.MagicMock())
        try:
            with mock.patch(
                "app.services.batch_nurture_service.AccountOverviewService.get_overview",
                new=mock.AsyncMock(
                    side_effect=[
                        {"accounts": []},
                        {"accounts": [self._hidden_account()]},
                    ]
                ),
            ) as overview_mock, mock.patch.object(
                service,
                "_load_published_account_map",
                new=mock.AsyncMock(return_value={}),
            ), mock.patch.object(
                service,
                "_resolve_account_backup_map",
                return_value={704: {"archive_path": "/tmp/704-xhs-app.tar.gz"}},
            ), mock.patch.object(
                service,
                "_load_host_cloud_inventory",
                new=mock.AsyncMock(return_value={}),
            ), mock.patch.object(
                service,
                "_load_offline_cloud_fallbacks",
                new=mock.AsyncMock(return_value={}),
            ), mock.patch.object(
                service,
                "_build_restore_account_target",
                new=mock.AsyncMock(
                    return_value={
                        "account_id": 704,
                        "restore_required": True,
                        "target_source": "local_xhs_app_backup",
                    }
                ),
            ):
                targets = await service._load_account_targets([704])

            self.assertEqual(targets, [{"account_id": 704, "restore_required": True, "target_source": "local_xhs_app_backup"}])
            self.assertFalse(overview_mock.await_args_list[0].kwargs.get("include_hidden_accounts", False))
            self.assertTrue(overview_mock.await_args_list[1].kwargs.get("include_hidden_accounts"))
        finally:
            await service.close()

    async def test_hidden_selected_account_without_backup_is_not_run_from_runtime(self):
        service = BatchNurtureService(mock.MagicMock())
        try:
            with mock.patch(
                "app.services.batch_nurture_service.AccountOverviewService.get_overview",
                new=mock.AsyncMock(
                    side_effect=[
                        {"accounts": []},
                        {"accounts": [self._hidden_account()]},
                    ]
                ),
            ), mock.patch.object(
                service,
                "_load_published_account_map",
                new=mock.AsyncMock(return_value={}),
            ), mock.patch.object(
                service,
                "_resolve_account_backup_map",
                return_value={},
            ), mock.patch.object(
                service,
                "_load_host_cloud_inventory",
                new=mock.AsyncMock(return_value={}),
            ), mock.patch.object(
                service,
                "_load_offline_cloud_fallbacks",
                new=mock.AsyncMock(return_value={}),
            ):
                targets = await service._load_account_targets([704])

            self.assertEqual(targets, [])
        finally:
            await service.close()

    async def test_preview_prefers_current_online_runtime_over_backup(self):
        service = BatchNurtureService(mock.MagicMock())
        runtime = {
            "slot_index": 3,
            "local_index": 3,
            "cloud_instance_id": 165,
            "cloud_name": "xhs-regbackup-slot3",
            "device_id": 403,
            "device_name": "xhs-regbackup-slot3",
            "host_ip": "43.155.218.15",
            "api_port": 30201,
            "adb_port": 30200,
            "runtime_ip": "10.6.157.2",
            "proxy_ip": "117.82.84.244",
            "proxy_region": "江苏",
            "status": "running",
            "is_running": True,
            "is_current": True,
        }
        try:
            with mock.patch.object(
                service,
                "_load_published_account_map",
                new=mock.AsyncMock(return_value={}),
            ), mock.patch.object(
                service,
                "_resolve_account_backup_map",
                return_value={704: {"archive_path": "/tmp/704-xhs-app.tar.gz"}},
            ), mock.patch.object(
                service,
                "_load_account_runtime_preview_map",
                new=mock.AsyncMock(return_value={704: runtime}),
            ), mock.patch.object(
                service,
                "_load_account_proxy_history_map",
                new=mock.AsyncMock(
                    return_value={
                        704: {
                            "order_id": 3352246,
                            "current_ip": "117.82.84.244",
                            "ip_history": [],
                            "proxy_region": "江苏",
                        }
                    }
                ),
            ), mock.patch(
                "app.services.batch_nurture_service.XHSSlotProxyBindingService.resolve_slot_order_bindings",
                new=mock.AsyncMock(
                    return_value={
                        3: {
                            "order_id": 3352246,
                            "host_ip": "192.168.2.125",
                        }
                    }
                ),
            ), mock.patch.object(
                service,
                "_build_restore_account_target_preview",
                side_effect=AssertionError("online runtime must not restore backup"),
            ):
                targets = await service.load_account_targets_preview(
                    [self._hidden_account()],
                    prefer_online_runtime=True,
                )

            self.assertEqual(len(targets), 1)
            self.assertFalse(targets[0]["restore_required"])
            self.assertEqual(targets[0]["device_id"], 403)
            self.assertEqual(targets[0]["cloud_name"], "xhs-regbackup-slot3")
            self.assertEqual(targets[0]["slot_index"], 3)
            self.assertEqual(targets[0]["host_ip"], "192.168.2.125")
        finally:
            await service.close()

    def test_online_runtime_requires_current_running_connection(self):
        usable = {
            "cloud_name": "slot3",
            "device_id": 403,
            "host_ip": "192.168.2.125",
            "adb_port": 30200,
            "status": "running",
            "is_current": True,
        }
        self.assertTrue(BatchNurtureService._is_usable_online_runtime(usable))
        self.assertFalse(BatchNurtureService._is_usable_online_runtime({**usable, "is_current": False}))
        self.assertFalse(BatchNurtureService._is_usable_online_runtime({**usable, "status": "stopped"}))

    async def test_broken_preserved_proxy_is_repaired_with_same_slot_order(self):
        service = BatchNurtureService(mock.MagicMock())
        assign_proxy = mock.AsyncMock(
            return_value={
                "ip": "49.75.57.99",
                "port": 9125,
                "username": "3352246",
                "password": "new-secret",
                "source": "live_exchange",
            }
        )
        sync_fingerprint = mock.AsyncMock(
            return_value={"success": True, "attempts_used": 1, "error": None}
        )
        BatchNurtureService._ACTIVE_PROXY_IP_RESERVATIONS.clear()
        try:
            with mock.patch.object(
                service,
                "_query_runtime_active_proxy",
                new=mock.AsyncMock(
                    return_value={
                        "ip": "s34131.ips5.vip",
                        "port": 9125,
                        "username": "3352245",
                        "password": "expired-secret",
                        "addr": "socks5://3352245:expired-secret@s34131.ips5.vip:9125",
                    }
                ),
            ), mock.patch(
                "app.services.batch_nurture_service.XHSRegistrationPipeline._speedtest_proxy_sync",
                return_value={
                    "speedtest_ok": False,
                    "speedtest_error": "SOCKS5 credentials rejected",
                },
            ), mock.patch(
                "app.services.batch_nurture_service.XHSRegistrationPipeline._assign_proxy_if_needed",
                new=assign_proxy,
            ), mock.patch.object(
                service,
                "_append_task_log",
                new=mock.AsyncMock(),
            ), mock.patch.object(
                service,
                "_load_running_public_proxy_ips",
                new=mock.AsyncMock(return_value=[]),
            ), mock.patch.object(
                XHSProxyReuseGuard,
                "build_excluded_ips",
                new=mock.AsyncMock(
                    side_effect=lambda **kwargs: list(kwargs.get("base_excludes") or [])
                ),
            ), mock.patch.object(
                service,
                "_sync_fingerprint_with_retries",
                new=sync_fingerprint,
            ):
                result = await service._prepare_proxy_and_location(
                    {
                        "account_id": 646,
                        "device_id": 403,
                        "restore_required": False,
                        "current_ip": "58.208.158.194",
                        "proxy_region": "江苏",
                        "proxy_city": "",
                        "order_id": 3352246,
                        "slot_index": 3,
                        "ip_history": [],
                    },
                    {
                        "cloud_name": "xhs-regbackup-slot3",
                        "host_ip": "192.168.2.125",
                        "api_port": 30201,
                        "adb_port": 30200,
                        "slot_index": 3,
                    },
                    {
                        "proxy_provider": "benfuip",
                        "prefer_online_runtime": True,
                        "preserve_online_proxy": True,
                        "allow_reuse_current_proxy": True,
                        "force_new_proxy_ip": False,
                    },
                    batch_id="nurture_proxy_repair_test",
                    account_id=646,
                )

            self.assertEqual(result["ip"], "49.75.57.99")
            self.assertEqual(result["proxy_provider"], "benfuip")
            proxy_config = assign_proxy.await_args.args[1]
            self.assertEqual(proxy_config["benfuip_ipids"], ["3352246"])
            self.assertTrue(proxy_config["benfuip_live_exchange"])
            self.assertIn("58.208.158.194", proxy_config["exclude_proxy_ips"])
            sync_fingerprint.assert_awaited_once()
        finally:
            BatchNurtureService._ACTIVE_PROXY_IP_RESERVATIONS.clear()
            await service.close()


if __name__ == "__main__":
    unittest.main()
