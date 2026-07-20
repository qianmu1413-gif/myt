#!/usr/bin/env python3

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parent
PROJECT = ROOT.parents[2]


def load(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


stage_module = load("aif_stage_redroid", "stage_product.py")
patch_module = load("aif_patch_redroid", "patch_redroid_telephony.py")
strict_module = load("aif_strict_redroid", "apply_strict_redroid_patches.py")
audit_module = load("aif_audit_redroid", "audit_build_outputs.py")
rootfs_module = load("aif_package_redroid", "package_rootfs.py")
workspace_module = load("aif_render_redroid_workspace", "render_workspace_config.py")
cache_module = load("aif_prepare_redroid_cache", "prepare_cached_source.py")
clang_module = load("aif_prepare_clang_checkout", "prepare_clang_checkout.py")
descriptor_module = load("aif_validate_oci_descriptor", "validate_oci_descriptor.py")
lfs_module = load("aif_materialize_lfs_prebuilt", "materialize_lfs_prebuilt.py")

compiler_spec = importlib.util.spec_from_file_location(
    "aif_compile_instance",
    PROJECT / "image_factory/build/aif_phone14/compile_instance.py",
)
compiler_module = importlib.util.module_from_spec(compiler_spec)
assert compiler_spec.loader is not None
compiler_spec.loader.exec_module(compiler_module)


class ContractTests(unittest.TestCase):
    def test_contract_is_validation_only_and_fully_pinned(self):
        contract_path = ROOT / "build_contract.json"
        contract = json.loads(contract_path.read_text())
        self.assertEqual(
            hashlib.sha256(contract_path.read_bytes()).hexdigest(),
            compiler_module.REDROID_CONTRACT_SHA256,
        )
        self.assertEqual(contract["source"]["revision"], "android-14.0.0_r45")
        self.assertEqual(len(contract["source"]["manifest_commit"]), 40)
        self.assertEqual(contract["target"]["variant"], "userdebug")
        self.assertEqual(contract["target"]["profile_id"], "aif_phone14")
        self.assertFalse(contract["runtime"]["kvm_required"])
        self.assertEqual(
            {
                project: contract["source"]["projects"][project]
                for project in (
                    "prebuilts/clang/host/linux-x86",
                    "prebuilts/misc",
                    "prebuilts/remoteexecution-client",
                    "prebuilts/rust",
                )
            },
            {
                "prebuilts/clang/host/linux-x86": "084bfeee4305d1572309b4ac279a4125f6c7fa5e",
                "prebuilts/misc": "99bf27cd7053ec8d979614e5285cab1593bdff03",
                "prebuilts/remoteexecution-client": "b9c5368181bec1b954a41a599e92fb29645ca997",
                "prebuilts/rust": "85c53cd41ac4579014172eea24a2df5ec3e402bf",
            },
        )
        self.assertIn("G7", contract["gates"]["ineligible"])
        self.assertEqual(contract["runtime"]["modem"]["validation_modem_count"], 1)
        self.assertFalse(contract["runtime"]["modem"]["full_dual_slot_g11_claimed"])
        self.assertIn("G11_full_dual_slot", contract["gates"]["ineligible"])
        self.assertTrue(contract["outputs"]["validation_probe_required"])
        self.assertEqual(
            contract["outputs"]["validation_probe_repository"],
            "docker.cnb.cool/myt.vbb/xiaohongshu/aif-phone14-r48-capability-probe",
        )
        incremental_cache = contract["builder"]["incremental_cache"]
        self.assertEqual(
            incremental_cache["path"],
            "/aif/out/android-14.0.0_r45-redroid-r47-dev-b386",
        )
        self.assertEqual(
            incremental_cache["predecessor_build_id"], "cnb-1go-1jtsv8n9q"
        )
        self.assertEqual(
            incremental_cache["predecessor_source_seal_sha256"],
            "310eecea87b93db4f788d555b38882dd26b50db693669a8610889fa72428900a",
        )
        receipt = PROJECT / incremental_cache["terminal_receipt"]["path"]
        self.assertEqual(
            hashlib.sha256(receipt.read_bytes()).hexdigest(),
            incremental_cache["terminal_receipt"]["sha256"],
        )
        self.assertFalse(incremental_cache["runtime_evidence_inheritance_allowed"])
        acquisition = contract["builder"]["runner_acquisition"]
        self.assertEqual(
            acquisition["schema_version"],
            "aif.cnb-bounded-runner-acquisition/v1",
        )
        self.assertEqual(acquisition["initialization_mode"], "predecessor_upgrade")
        self.assertEqual(acquisition["volume_group"], "aif-phone14-redroid-r45")
        self.assertEqual(acquisition["expected_runner"], "10.235.16.13")
        self.assertFalse(acquisition["public_exact_runner_affinity_available"])
        self.assertEqual(acquisition["max_total_attempts"], 3)
        self.assertEqual(acquisition["permitted_remaining_attempts"], [])
        self.assertEqual(acquisition["allowed_attempt_variable_values"], [])
        self.assertFalse(acquisition["automatic_attempt_4_allowed"])
        self.assertFalse(acquisition["adaptive_fresh_fallback_allowed"])
        self.assertEqual(
            acquisition["forbidden_request_variables"],
            ["AIF_EMPTY_VOLUME_INITIALIZATION_AUTHORIZATION"],
        )
        self.assertEqual(acquisition["stage0_runner_gate"], "runner_acquisition_budget_open")
        self.assertEqual(
            acquisition["historical_stage0_runner_gate"],
            "predecessor_runner_match",
        )
        self.assertEqual(
            acquisition["terminal_state"],
            "target_runner_acquired_build_blocked_by_test_harness",
        )
        self.assertTrue(
            acquisition["build_recovery"]["separate_review_and_authorization_required"]
        )
        self.assertTrue(
            acquisition["runner_miss_policy"]["explicit_workspace_stop_required"]
        )
        self.assertFalse(
            acquisition["storage_observation_policy"][
                "cross_runner_subtraction_allowed"
            ]
        )
        self.assertEqual(
            acquisition["storage_observation_policy"][
                "source_tree_exclusive_size_gib"
            ]["status"],
            "Unknown",
        )
        self.assertEqual(
            acquisition["storage_observation_policy"]["out_exclusive_size_gib"][
                "status"
            ],
            "Unknown",
        )
        consumed = acquisition["consumed_attempts"]
        self.assertEqual(len(consumed), 3)
        self.assertEqual(consumed[0]["attempt"], 1)
        self.assertEqual(consumed[0]["build_id"], "cnb-pug-1jtvipioo")
        self.assertEqual(consumed[0]["assigned_runner"], "10.235.16.9")
        self.assertEqual(consumed[1]["attempt"], 2)
        self.assertEqual(consumed[1]["build_id"], "cnb-hfg-1jtvvkbe4")
        self.assertEqual(consumed[1]["assigned_runner"], "10.235.16.9")
        self.assertFalse(consumed[1]["aif_filesystem_observation_started"])
        self.assertEqual(consumed[2]["attempt"], 3)
        self.assertEqual(consumed[2]["build_id"], "cnb-89g-1ju00tfcc")
        self.assertEqual(consumed[2]["assigned_runner"], "10.235.16.13")
        self.assertEqual(consumed[2]["runner_acquisition_result"], "Passed / Confirmed")
        self.assertFalse(consumed[2]["build_lock_started"])
        for attempt in consumed:
            attempt_receipt = PROJECT / attempt["receipt"]["path"]
            self.assertEqual(
                hashlib.sha256(attempt_receipt.read_bytes()).hexdigest(),
                attempt["receipt"]["sha256"],
            )
        fresh = contract["builder"]["fresh_volume_initialization"]
        self.assertEqual(fresh["mode"], "empty_volume_fresh")
        self.assertEqual(
            fresh["volume_group"], "aif-phone14-redroid-r48-fresh-v2"
        )
        self.assertEqual(
            fresh["retired_volume_groups"],
            ["aif-phone14-redroid-r48-fresh-v1"],
        )
        self.assertEqual(
            fresh["volume_generation_reason"],
            "cnb-r88-1jtva96e9_failed_before_claim_without_node_local_volume_evidence",
        )
        self.assertEqual(fresh["minimum_free_gib"], 400)
        self.assertEqual(fresh["required_scope"], "smoke")
        self.assertEqual(fresh["cache_scope"], "cnb_runner_node_local")
        self.assertFalse(fresh["cross_runner_restore_available"])
        self.assertTrue(fresh["claim_after_local_validation"])
        self.assertEqual(
            fresh["out_publication"],
            "atomic_noreplace_directory_rename_after_source_seal",
        )
        self.assertEqual(
            fresh["post_publish_durability_failure"],
            "blocked_confirmed_manual_audit_required",
        )
        self.assertFalse(fresh["predecessor_artifact_restore_available"])
        self.assertFalse(fresh["runtime_evidence_inheritance_allowed"])
        self.assertFalse(fresh["adaptive_selection_allowed"])
        self.assertFalse(fresh["current_bounded_acquisition_fallback_allowed"])
        self.assertEqual(
            fresh["stage0_evidence"]["format"],
            "prefixed_jsonl_in_cnb_stage_log",
        )
        self.assertEqual(
            fresh["stage0_evidence"]["control_plane_capture_required"],
            ["build_status_json", "stage0_log_json", "runner_log"],
        )
        self.assertTrue(fresh["stage0_evidence"]["capture_before_retry"])
        validator = PROJECT / fresh["validator"]["path"]
        self.assertTrue(validator.is_file())
        validator_source = validator.read_text(encoding="utf-8")
        self.assertIn("RENAME_NOREPLACE", validator_source)
        self.assertIn("renameat2", validator_source)
        self.assertIn("uncertain_after_atomic_publish", validator_source)
        self.assertEqual(contract["assertion"]["result"], "NotRun")
        workflow = (PROJECT / ".cnb/aif_redroid_build.yml").read_text()
        stage_section = workflow[
            workflow.index("stage_product.py") : workflow.index(
                '--output "${evidence}/aif_redroid_product_stage.json"'
            )
        ]
        pipeline_previous_trees = set(
            re.findall(r"\n\s+([0-9a-f]{64}) \\", stage_section)
        )
        self.assertEqual(
            pipeline_previous_trees,
            set(contract["staging"]["accepted_previous_tree_sha256"]),
        )
        for revision in contract["source"]["projects"].values():
            self.assertRegex(revision, r"^[0-9a-f]{40}$")

    def test_product_contains_no_baked_identifiers_or_business_app(self):
        source = ROOT / "device_tree/device/aif/aif_phone14_redroid"
        text = "\n".join(
            path.read_text(encoding="utf-8", errors="replace")
            for path in source.rglob("*")
            if path.is_file()
        ).lower()
        for forbidden in ("ro.imei", "gsm.imei", "persist.radio.imei", "xiaohongshu.apk"):
            self.assertNotIn(forbidden, text)
        self.assertIn("aif_modem_identity_file", text)
        self.assertIn("libcuttlefish-rild", text)
        for required_reader_source in (
            "aif_modem_identity_reader.cpp",
            "aif_modem_identity_reader.h",
            "aif_modem_identity_reader_test.cpp",
        ):
            self.assertTrue((source / required_reader_source).is_file())

    def test_sensor_and_camera_providers_are_dynamic_and_feature_bounded(self):
        source = ROOT / "device_tree/device/aif/aif_phone14_redroid"
        product = (source / "aif_phone14_redroid.mk").read_text()
        sensor_sources = "\n".join(
            path.read_text(encoding="utf-8", errors="replace")
            for path in (source / "providers/sensor").rglob("*")
            if path.is_file()
        )
        unavailable = (
            source / "providers/permissions/aif-unavailable-features.xml"
        ).read_text()
        self.assertIn("aif-sensors-service", product)
        self.assertIn("android.hardware.sensor.light.xml", product)
        self.assertIn("android.hardware.sensor.proximity.xml", product)
        self.assertIn("elapsedRealtimeNano", sensor_sources)
        self.assertIn("AidlMessageQueue", sensor_sources)
        self.assertIn("META_DATA_FLUSH_COMPLETE", sensor_sources)
        camera_sources = "\n".join(
            path.read_text(encoding="utf-8", errors="replace")
            for path in (source / "providers/camera").rglob("*")
            if path.is_file()
        )
        self.assertIn("android.hardware.camera.provider.aif", product)
        self.assertIn("fillYuv420", camera_sources)
        self.assertIn("fillRgba8888", camera_sources)
        self.assertIn("nextMonotonicTimestamp", camera_sources)
        self.assertIn("media_profiles_V1_0.xml", product)
        self.assertNotIn('unavailable-feature name="android.hardware.camera"', unavailable)
        self.assertIn(
            'unavailable-feature name="android.hardware.camera.flash"', unavailable
        )
        self.assertNotIn("camera-provider-placeholder", sensor_sources)

    def test_camera_provider_has_an_enforcing_selinux_domain_mapping(self):
        source = ROOT / "device_tree/device/aif/aif_phone14_redroid"
        board_config = (source / "BoardConfig.mk").read_text()
        file_contexts = (source / "sepolicy/vendor/file_contexts").read_text()
        self.assertIn("BOARD_VENDOR_SEPOLICY_DIRS", board_config)
        self.assertIn("device/aif/aif_phone14_redroid/sepolicy/vendor", board_config)
        self.assertIn(
            "/vendor/bin/hw/android\\.hardware\\.camera\\.provider\\.aif "
            "u:object_r:hal_camera_default_exec:s0",
            file_contexts,
        )
        self.assertNotIn("permissive", file_contexts)

    def test_g14_product_and_enforcing_policy_are_integrated(self):
        source = ROOT / "device_tree/device/aif/aif_phone14_redroid"
        makefile = (source / "aif_phone14_redroid.mk").read_text()
        added = makefile[
            makefile.index("PRODUCT_PACKAGES +=") : makefile.index("PRODUCT_PACKAGES -=")
        ]
        removed = makefile[
            makefile.index("PRODUCT_PACKAGES -=") : makefile.index("PRODUCT_COPY_FILES +=")
        ]
        for package in (
            "com.android.hardware.gnss",
            "aif-gnss-route-config",
            "aif-environment-service",
            "aif-power-service",
            "aif-power-thermal-config",
        ):
            self.assertIn(package, added)
            self.assertNotIn(package, removed)
        for legacy in (
            "android.hardware.gnss-service.ranchu",
            "android.hardware.health-service.example",
            "android.hardware.power-service.example",
            "android.hardware.thermal@2.0-service.mock",
        ):
            self.assertIn(legacy, removed)
            self.assertNotIn(legacy, added)

        policy_dir = source / "sepolicy/vendor"
        environment_policy = (policy_dir / "hal_aif_environment.te").read_text()
        power_policy = (policy_dir / "hal_aif_power.te").read_text()
        gnss_policy = (policy_dir / "hal_gnss_default.te").read_text()
        file_contexts = (policy_dir / "file_contexts").read_text()
        property_contexts = (policy_dir / "property_contexts").read_text()
        types = (policy_dir / "file.te").read_text()
        self.assertIn(
            "hal_server_domain(hal_aif_environment, hal_health)",
            environment_policy,
        )
        self.assertIn(
            "hal_server_domain(hal_aif_environment, hal_thermal)",
            environment_policy,
        )
        self.assertIn("proc_loadavg:file r_file_perms", environment_policy)
        self.assertIn("vendor_aif_config_dir:dir r_dir_perms", environment_policy)
        self.assertIn("vendor_aif_config_file:file r_file_perms", environment_policy)
        self.assertIn("vendor_aif_power_prop", environment_policy)
        self.assertIn("hal_server_domain(hal_aif_power, hal_power)", power_policy)
        self.assertIn("vendor_aif_config_dir:dir r_dir_perms", gnss_policy)
        self.assertIn("vendor_aif_gnss_config_file:file r_file_perms", gnss_policy)
        self.assertIn("type vendor_aif_config_dir", types)
        self.assertIn("type vendor_aif_gnss_config_file", types)
        self.assertIn("type vendor_aif_config_file", types)
        self.assertIn(
            "/vendor/etc/aif u:object_r:vendor_aif_config_dir:s0", file_contexts
        )
        self.assertIn(
            "/vendor/etc/aif/gnss_route\\.csv "
            "u:object_r:vendor_aif_gnss_config_file:s0",
            file_contexts,
        )
        self.assertIn(
            "/vendor/etc/aif/power_thermal\\.conf "
            "u:object_r:vendor_aif_config_file:s0",
            file_contexts,
        )
        self.assertIn(
            "/vendor/bin/hw/android\\.hardware\\.power-service\\.aif "
            "u:object_r:hal_aif_power_exec:s0",
            file_contexts,
        )
        self.assertEqual(
            property_contexts.strip(),
            "persist.vendor.aif.power.scenario "
            "u:object_r:vendor_aif_power_prop:s0 exact string",
        )
        all_policy = "\n".join(
            path.read_text(encoding="utf-8")
            for path in policy_dir.iterdir()
            if path.is_file()
        )
        self.assertNotIn("permissive hal_aif_environment", all_policy)
        self.assertNotIn("permissive hal_aif_power", all_policy)

    def test_modem_transport_binds_loopback_only(self):
        source = (
            ROOT
            / "device_tree/device/aif/aif_phone14_redroid"
            / "aif_modem_simulator_main.cpp"
        ).read_text()
        self.assertIn("INADDR_LOOPBACK", source)
        self.assertNotIn("SocketLocalServer(port", source)
        self.assertNotIn("SharedFD::ErrorFD", source)
        self.assertIn("LoopbackServerResult", source)

    def test_g11_carrier_contract_is_image_native_and_fail_closed(self):
        product = ROOT / "device_tree/device/aif/aif_phone14_redroid"
        carrier = product / "aif_carrier_setup.sh"
        subprocess.run(["bash", "-n", str(carrier)], check=True)
        carrier_text = carrier.read_text()
        self.assertIn("management_interface=eth0", carrier_text)
        self.assertIn("ro.boot.aif_carrier_source", carrier_text)
        self.assertIn("ro.boot.aif_carrier_gateway", carrier_text)
        self.assertIn("ro.boot.aif_carrier_dns", carrier_text)
        self.assertIn("carrier_interface=rmnet_data0", carrier_text)
        self.assertIn("is_ipv4", carrier_text)
        self.assertIn("vendor.aif.carrier.ready 0", carrier_text)
        self.assertIn("vendor.aif.carrier.ready 1", carrier_text)
        self.assertLess(
            carrier_text.index('is_ipv4 "$carrier_dns"'),
            carrier_text.index('link set dev "$source_interface" down'),
        )
        self.assertIn('link set dev "$source_interface" name "$carrier_interface"', carrier_text)
        self.assertIn("both interfaces exist", carrier_text)
        self.assertIn('addr show dev "$management_interface"', carrier_text)
        self.assertNotIn('link set dev "$management_interface" down', carrier_text)
        self.assertNotIn("while ", carrier_text)
        self.assertNotIn("sleep ", carrier_text)
        self.assertNotIn("route replace", carrier_text)
        self.assertNotIn("ip rule", carrier_text)

        init_rc = (product / "aif_modem_simulator.rc").read_text()
        self.assertIn("on early-init", init_rc)
        self.assertLess(
            init_rc.index("exec_start aif-carrier-setup"),
            init_rc.index("start aif-modem-simulator"),
        )
        self.assertIn(
            "on post-fs-data && property:vendor.aif.carrier.ready=1",
            init_rc,
        )
        self.assertIn("oneshot", init_rc)

        device_config = (product / "aif_modem_device_config.cpp").read_text()
        modem_main = (product / "aif_modem_simulator_main.cpp").read_text()
        self.assertIn('kCarrierInterface[] = "rmnet_data0"', device_config)
        self.assertIn(
            'kCarrierGatewayProperty[] = "ro.boot.aif_carrier_gateway"',
            device_config,
        )
        self.assertIn(
            'kCarrierDnsProperty[] = "ro.boot.aif_carrier_dns"',
            device_config,
        )
        self.assertNotIn('property_get("net.dns1"', device_config)
        self.assertNotIn('return "223.5.5.5"', device_config)
        self.assertNotIn("/proc/net/route", device_config)
        self.assertNotIn('return "10.0.2.15/24"', device_config)
        self.assertNotIn('return "10.0.2.2"', device_config)
        self.assertIn("HasConvergedCarrierInterface()", modem_main)
        self.assertIn("ValidateCmccLteProfile()", modem_main)
        self.assertNotIn("set_modem_technoloy", modem_main)
        self.assertIn('kManagementInterface[] = "eth0"', modem_main)
        self.assertIn(
            "management == 0 || carrier == 0 || management == carrier",
            modem_main,
        )

        overlay = (
            product
            / "overlay/frameworks/base/core/res/res/values/config.xml"
        ).read_text()
        self.assertIn('name="config_ethernet_iface_regex"', overlay)
        self.assertIn(">^$</string>", overlay)
        self.assertIn('name="config_ntpServers"', overlay)
        self.assertIn("<item>ntp://ntp.aliyun.com</item>", overlay)
        self.assertNotIn("ntp://time.android.com", overlay)

        blueprint = (product / "Android.bp").read_text()
        makefile = (product / "aif_phone14_redroid.mk").read_text()
        self.assertIn('name: "aif-carrier-setup"', blueprint)
        self.assertIn("aif-carrier-setup", makefile)

    def test_g11_carrier_dns_accepts_only_unicast_ipv4(self):
        carrier = (
            ROOT
            / "device_tree/device/aif/aif_phone14_redroid/aif_carrier_setup.sh"
        ).read_text()
        start = carrier.index("is_ipv4() {")
        end = carrier.index("\n}\n", start) + len("\n}\n")
        function = carrier[start:end]
        for value in ("127.0.0.11", "223.5.5.5", "10.20.0.2"):
            result = subprocess.run(
                ["bash", "-c", function + f'\nis_ipv4 "{value}"'],
                check=False,
            )
            self.assertEqual(result.returncode, 0, value)
        for value in (
            "",
            "dns.example",
            "1.2.3",
            "1.2.3.4.5",
            "1..3.4",
            "256.1.1.1",
            "0.0.0.0",
            "224.0.0.1",
        ):
            result = subprocess.run(
                ["bash", "-c", function + f'\nis_ipv4 "{value}"'],
                check=False,
            )
            self.assertNotEqual(result.returncode, 0, value)

    def test_restricted_re_droid_instance_input_is_reproducible(self):
        profile = PROJECT / "image_factory/profiles/aif_phone14_redroid_validation.json"
        recipe = PROJECT / "image_factory/profiles/aif_phone14_identity_recipe.json"
        contract = ROOT / "build_contract.json"
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            first = base / "first.json"
            second = base / "second.json"
            descriptor_path = base / "remote_manifest_descriptor.json"
            receipt_path = base / "registry_receipt.json"
            contract_value = json.loads(contract.read_text())
            repository = contract_value["outputs"]["oci_repository"]
            probe_repository = contract_value["outputs"]["validation_probe_repository"]
            digest = "sha256:" + "1" * 64
            probe_digest = "sha256:" + "3" * 64
            descriptor_path.write_text(
                json.dumps(
                    {
                        "Descriptor": {
                            "digest": digest,
                            "platform": {"os": "linux", "architecture": "arm64"},
                        }
                    }
                )
            )
            receipt_path.write_text(
                json.dumps(
                    {
                        "schema_version": "aif.redroid-registry-receipt/v2",
                        "repository": repository,
                        "canonical_identity": f"{repository}@{digest}",
                        "digest": digest,
                        "build_scope": "smoke",
                        "factory_release_id": contract_value["factory_release_id"],
                        "pipeline_commit": "1" * 40,
                        "source_seal_sha256": "2" * 64,
                        "build_contract_sha256": hashlib.sha256(
                            contract.read_bytes()
                        ).hexdigest(),
                        "remote_manifest_descriptor_sha256": hashlib.sha256(
                            descriptor_path.read_bytes()
                        ).hexdigest(),
                        "platform": {"os": "linux", "architecture": "arm64"},
                        "promotion_complete": False,
                        "build": {"result": "Passed", "status": "Confirmed"},
                        "runtime": {"result": "NotRun", "status": "Unknown"},
                        "validation_probe": {
                            "schema_version": "aif.r48-probe-binding/v1",
                            "repository": probe_repository,
                            "canonical_identity": f"{probe_repository}@{probe_digest}",
                            "digest": probe_digest,
                            "main_artifact_digest": digest,
                            "pipeline_commit": "1" * 40,
                            "build_contract_sha256": hashlib.sha256(
                                contract.read_bytes()
                            ).hexdigest(),
                            "apk_sha256": "4" * 64,
                            "manifest_sha256": "5" * 64,
                            "remote_manifest_descriptor_sha256": "6" * 64,
                        },
                    }
                )
            )
            def registry_verifier(identity, labels):
                if identity == f"{repository}@{digest}":
                    self.assertEqual(labels["com.imagefactory.source-seal"], "2" * 64)
                else:
                    self.assertEqual(identity, f"{probe_repository}@{probe_digest}")
                    self.assertEqual(labels["com.imagefactory.bound-main-digest"], digest)
                    self.assertEqual(labels["com.imagefactory.probe-apk-sha256"], "4" * 64)
                return {
                    "schema_version": "aif.registry-live-readback/v1",
                    "result": "Passed",
                    "status": "Confirmed",
                    "canonical_identity": identity,
                }

            manifests = []
            for output in (first, second):
                with mock.patch.object(
                    compiler_module,
                    "verify_registry_artifact",
                    side_effect=registry_verifier,
                ):
                    manifest = compiler_module.compile_instance(
                        profile,
                        recipe,
                        contract,
                        "aif-r46-runtime-001",
                        0,
                        receipt_path,
                        descriptor_path,
                    )
                output.write_text(json.dumps(manifest, sort_keys=True))
                manifests.append(manifest)
            self.assertEqual(first.read_bytes(), second.read_bytes())
            deployment = json.loads(first.read_text())
            identity = deployment["instance"]["identity"]
            runtime = deployment["runtime"]
            self.assertEqual(runtime["kind"], "redroid_container")
            binding = deployment["build_contract"]["artifact_binding"]
            self.assertEqual(binding["result"], "Passed")
            self.assertEqual(binding["status"], "Confirmed")
            self.assertRegex(
                binding["canonical_identity"],
                r"@sha256:[0-9a-f]{64}$",
            )
            self.assertEqual(
                binding["live_registry_readback"]["status"], "Confirmed"
            )
            self.assertEqual(
                binding["validation_probe"]["canonical_identity"],
                f"{probe_repository}@{probe_digest}",
            )
            self.assertEqual(binding["validation_probe"]["apk_sha256"], "4" * 64)
            self.assertEqual(
                binding["validation_probe"]["remote_manifest_descriptor_sha256"],
                "6" * 64,
            )
            self.assertEqual(
                deployment["profile"]["runtime_role"],
                "lifecycle_and_provider_validation_only",
            )
            self.assertFalse(deployment["profile"]["canonical_artifact_inherited"])
            self.assertEqual(
                deployment["profile"]["reference_scope"],
                "summary_only_no_captures",
            )
            self.assertIn(
                "capability.telephony",
                deployment["profile"]["dependency_sha256"],
            )
            self.assertIn(
                f"androidboot.serialno={identity['serial']}",
                runtime["launch"]["boot_arguments"],
            )
            self.assertEqual(
                runtime["identity_handoff"]["wifi_mac"]["runtime_status"],
                "Unknown",
            )
            self.assertEqual(
                deployment["validation"]["runtime_eligible_gates"],
                json.loads(contract.read_text())["gates"]["eligible"],
            )
            self.assertEqual(manifests[0], manifests[1])

    def test_re_droid_artifact_binding_requires_live_registry_readback(self):
        compiler = (
            PROJECT / "image_factory/build/aif_phone14/compile_instance.py"
        ).read_text()
        self.assertIn("verify_registry_artifact(identity, expected_labels)", compiler)
        self.assertIn("source_seal_sha256", compiler)
        self.assertIn("com.imagefactory.build-contract-sha256", compiler)

    def test_upstream_modem_sign_compare_is_not_promoted_to_error(self):
        blueprint = (
            ROOT
            / "device_tree/device/aif/aif_phone14_redroid"
            / "Android.bp"
        ).read_text()
        self.assertIn('"-Werror"', blueprint)
        self.assertIn('"-Wno-error=sign-compare"', blueprint)

    def test_rild_port_argument_is_one_make_property_token(self):
        product = (
            ROOT
            / "device_tree/device/aif/aif_phone14_redroid"
            / "aif_phone14_redroid.mk"
        ).read_text()
        self.assertIn("vendor.rild.libargs=-p6520", product)
        self.assertNotIn("vendor.rild.libargs=-p\\ 6520", product)

    def test_cnb_pipeline_keeps_build_and_runtime_assertions_separate(self):
        workflow = (PROJECT / ".cnb/aif_redroid_build.yml").read_text()
        self.assertIn("android-14.0.0_r45", workflow)
        self.assertIn("CONFIRMED-AIF-PHONE14-REDROID-R45", workflow)
        self.assertIn("aif-phone14-redroid-a14-r45", workflow)
        self.assertIn("-s image_factory/build/aif_phone14", workflow)
        self.assertIn("package_rootfs.py", workflow)
        self.assertIn('--rootfs "${work}/rootfs"', workflow)
        self.assertIn('test "$(id -u)" -eq 0', workflow)
        self.assertIn('"runtime": {"result": "NotRun", "status": "Unknown"}', workflow)
        self.assertIn(
            "m -j24 aif-carrier-setup aif-modem-simulator \\",
            workflow,
        )
        self.assertIn(
            "aif-modem-identity-reader-test aif-sensors-service \\",
            workflow,
        )
        self.assertIn(
            "android.hardware.camera.provider.aif gralloc.redroid \\",
            workflow,
        )
        self.assertIn(
            "libril-modem-lib libcuttlefish-rild \\",
            workflow,
        )
        self.assertIn("com.android.hardware.gnss aif-gnss-route-config", workflow)
        self.assertIn(
            "aif-environment-service aif-power-service aif-power-thermal-config",
            workflow,
        )
        self.assertIn("providers/power/tests/test_contract.py", workflow)
        self.assertIn("gnss_route_source_patch.json", workflow)
        self.assertIn("redroid_gralloc_ycbcr_patch.json", workflow)
        self.assertIn("hardware/interfaces/gnss/aidl/default/Gnss.cpp", workflow)
        self.assertIn("vendor/redroid/gralloc/gralloc.cpp", workflow)
        self.assertIn("nm -D -C \"${gralloc_binary}\"", workflow)
        self.assertIn("./vendor/lib64/hw/gralloc.redroid.so", workflow)
        self.assertIn("./vendor/apex/com.android.hardware.gnss.apex", workflow)
        self.assertIn("./vendor/bin/hw/android.hardware.environment-service.aif", workflow)
        self.assertIn("./vendor/bin/hw/android.hardware.power-service.aif", workflow)
        self.assertIn("./vendor/etc/init/aif-power-service.rc", workflow)
        self.assertIn("./vendor/etc/vintf/manifest/aif-power-service.xml", workflow)
        self.assertIn("AIF_LEGACY_ENVIRONMENT_ARTIFACT_REJECTED", workflow)
        self.assertIn("./vendor/etc/media_profiles_V1_0.xml", workflow)
        self.assertIn("./system/etc/apns-conf.xml", workflow)
        self.assertIn("vendor_sepolicy.cil vendor_file_contexts", workflow)
        self.assertIn("vendor_property_contexts", workflow)
        self.assertIn("hal_camera_default_exec:s0", workflow)
        self.assertIn("selinux_component_outputs.sha256", workflow)
        self.assertIn("m -j24 systemimage vendorimage", workflow)
        self.assertIn("AIF_BUILD_SCOPE must be component or smoke", workflow)
        self.assertIn("/aif/locks/aif-phone14-redroid-r45", workflow)
        self.assertIn("AIF_REDROID_BUILD_LOCKED", workflow)
        self.assertNotIn("AIF_RECOVER_TERMINATED_LOCK_OWNER", workflow)
        self.assertNotIn("AIF_LOCK_RECOVERY_STATUS_EVIDENCE_SHA256", workflow)
        self.assertNotIn("aif.redroid-terminated-lock-recovery/v1", workflow)
        self.assertEqual(workflow.count('rm "${lock}/build_id"'), 2)
        self.assertNotIn("AIF_LEGACY_OUT_ADOPTION", workflow)
        self.assertNotIn("aif.redroid-legacy-out-adoption/v1", workflow)
        self.assertIn("AIF_OUT_SEAL_UPGRADE_FROM_BUILD_ID", workflow)
        self.assertIn("AIF_OUT_SEAL_UPGRADE_STATUS_EVIDENCE_SHA256", workflow)
        self.assertIn("AIF_OUT_INITIALIZATION_MODE", workflow)
        self.assertIn("predecessor_upgrade", workflow)
        self.assertIn("empty_volume_fresh", workflow)
        self.assertIn("AIF_EMPTY_VOLUME_INITIALIZATION_AUTHORIZATION", workflow)
        self.assertIn("CONFIRMED-AIF-REDROID-R48-EMPTY-VOLUME-V2", workflow)
        self.assertIn("${AIF_BUILD_VOLUME_GROUP}:/aif:read-write", workflow)
        self.assertIn("aif-phone14-redroid-r48-fresh-v2", workflow)
        self.assertNotIn("aif-phone14-redroid-r48-fresh-v1", workflow)
        self.assertNotRegex(
            workflow,
            r'"CONFIRMED-AIF-REDROID-R48-EMPTY-VOLUME"',
        )
        self.assertIn('AIF_STAGE0_GATE {"gate":"%s"', workflow)
        self.assertIn("minimum_volume_free_400g", workflow)
        self.assertIn('"gate":"fresh_empty_volume"', workflow)
        self.assertIn("AIF_STAGE0_OBSERVATION", workflow)
        self.assertIn("validate_empty_build_volume.py", workflow)
        self.assertIn("test_validate_empty_build_volume", workflow)
        self.assertNotIn("fresh_volume_initialization.json", workflow)
        self.assertIn("fresh_volume_claim.json", workflow)
        self.assertIn("aif.redroid-fresh-out-initialization/v1", workflow)
        self.assertIn("fresh_out_initialization.json", workflow)
        self.assertIn("--initialize-out-cache", workflow)
        self.assertNotIn('mkdir -p "${out_cache}"', workflow)
        self.assertLess(
            workflow.index("test_redroid_lane"),
            workflow.index('--claim-build-id "${CNB_BUILD_ID}"'),
        )
        self.assertIn('$((400 * 1024 * 1024))', workflow)
        self.assertIn(
            "/aif/out/android-14.0.0_r45-redroid-r47-dev-b386", workflow
        )
        self.assertIn(
            "/aif/out/android-14.0.0_r45-redroid-r48-fresh-${short_commit}",
            workflow,
        )
        self.assertIn("cnb-1go-1jtsv8n9q-terminal-receipt.json", workflow)
        self.assertIn(
            "857b37824593549f81ecd73330e652d0dd8dffe48b6744ccafaa372b5fc4fbca",
            workflow,
        )
        self.assertIn(
            "310eecea87b93db4f788d555b38882dd26b50db693669a8610889fa72428900a",
            workflow,
        )
        self.assertNotIn("observed_predecessor_out_seal", workflow)
        self.assertNotIn("AIF_CURRENT_OUT_SEAL_FROM_BUILD_ID", workflow)
        self.assertNotIn("AIF_CURRENT_OUT_SEAL_STATUS_EVIDENCE_SHA256", workflow)
        self.assertNotIn("AIF_TERMINATED_LOCK_STATUS_EVIDENCE_SHA256", workflow)
        self.assertIn("aif.redroid-out-seal-upgrade/v1", workflow)
        self.assertNotIn("AIF_ALLOWED_PREVIOUS_OUT_SEAL", workflow)
        self.assertNotIn("cnb-c5g-1jtptjl4k", workflow)
        self.assertIn(
            "3867f0d6f520cd26ff2e691fbc888c20d4bd71035706f825e85642047d24b6ec",
            workflow,
        )
        self.assertIn(
            "aef2f753ea5075f976d7c2220f0dac8e8c85dfcae7f521fb1e509aa53059b677",
            workflow,
        )
        self.assertIn(
            "e5ffcc7bb43b209057f3936cd3c45d3aebeb27b14ef93176e9937e0cc55b1234",
            workflow,
        )
        self.assertIn(
            "6bfbedfe6744b6608afb9828b42112fd54c4aaef2ac771a24052fe451385dc02",
            workflow,
        )
        self.assertNotIn("aif.redroid-legacy-out-adoption/v1", workflow)
        self.assertNotIn("m -j24 droid", workflow)
        self.assertNotIn("AIF_PROMOTION_AUTHORIZATION", workflow)
        self.assertIn("readelf -h", workflow)
        self.assertIn("managed_source_seal.sha256", workflow)
        self.assertIn(
            "grep -aFq '/data/vendor/aif/modem/aif_modem_identity.json'",
            workflow,
        )
        self.assertIn(
            "AIF_REDROID_RADIO_MODEM_LIBRARY_LITERAL_IMEI_REJECTED", workflow
        )
        self.assertIn(
            'radio_modem_library="${product_out}/vendor/lib64/libril-modem-lib.so"',
            workflow,
        )
        self.assertIn("'./vendor/lib64/libril-modem-lib.so'", workflow)
        self.assertIn("G7_G12_CONTRACT_GATE.json", workflow)
        self.assertIn("data_service.cpp", workflow)
        self.assertIn("network_service.cpp", workflow)
        self.assertIn("reference-ril/reference-ril.c", workflow)
        self.assertIn("reference-libril/RefRadioModem.cpp", workflow)
        self.assertIn("reference-libril/Android.bp", workflow)
        self.assertIn("com.imagefactory.g12-runtime-result=NotRun", workflow)
        self.assertIn("com.imagefactory.g10-runtime-result=NotRun", workflow)
        self.assertIn("com.imagefactory.build-contract-sha256", workflow)
        self.assertIn("aif.redroid-registry-receipt/v2", workflow)
        self.assertIn("aif.r48-capability-probe-manifest/v1", workflow)
        self.assertIn("aif.r48-probe-binding/v1", workflow)
        self.assertIn("aif-phone14-r48-capability-probe", workflow)
        self.assertIn("com.imagefactory.bound-main-digest", workflow)
        self.assertIn("com.imagefactory.probe-apk-sha256", workflow)
        self.assertIn("probe_remote_manifest_descriptor.json", workflow)
        self.assertIn("remote_manifest_descriptor_sha256", workflow)
        self.assertIn("image_factory/profiles", workflow)
        self.assertIn("image_factory/capability", workflow)
        self.assertIn("SOURCE_SEAL.json", workflow)
        self.assertIn("com.imagefactory.source-seal", workflow)
        self.assertIn("prepare_cached_source.py", workflow)
        self.assertIn("materialize_lfs_prebuilt.py", workflow)
        self.assertIn("webview_prebuilt_materialization.json", workflow)
        self.assertIn("repo sync -c -d", workflow)
        self.assertIn("prepare_clang_checkout.py", workflow)
        self.assertIn("checkout_deleted_entries_${checkout_slug}.porcelain-z", workflow)
        self.assertIn("--force-sync", workflow)
        cleanup_call = workflow.index("clean_stale_power_product_out.py")
        product_out_call = workflow.index("product_out=\"$(get_build_var PRODUCT_OUT)\"")
        component_build_call = workflow.index("m -j24 aif-carrier-setup")
        self.assertLess(product_out_call, cleanup_call)
        self.assertLess(cleanup_call, component_build_call)
        self.assertIn("stale_power_product_out_cleanup.json", workflow)
        self.assertIn("test_clean_stale_power_product_out", workflow)
        for project in (
            "prebuilts/clang/host/linux-x86",
            "prebuilts/misc",
            "prebuilts/remoteexecution-client",
            "prebuilts/rust",
        ):
            self.assertIn(project, workflow)
        self.assertNotIn("git clean", workflow)
        self.assertIn("--platform linux/arm64", workflow)
        self.assertIn("linux/arm64", workflow)
        self.assertNotIn("xiaohongshu.apk", workflow.lower())

    def test_cnb_predecessor_runner_acquisition_is_exhausted_and_ordered(self):
        workflow = (PROJECT / ".cnb/aif_redroid_build.yml").read_text()
        stage0 = workflow[
            workflow.index('initialization_mode="${AIF_OUT_INITIALIZATION_MODE:-}"') :
            workflow.index("python3 -m unittest -v image_factory.build")
        ]
        predecessor = workflow[
            workflow.index("              predecessor_upgrade)") : workflow.index(
                "              empty_volume_fresh)"
            )
        ]
        self.assertEqual(stage0.count("runner_acquisition_budget_open"), 1)
        self.assertIn("stage0_gate runner_acquisition_budget_open false", stage0)
        self.assertNotIn("AIF_RUNNER_ACQUISITION_ATTEMPT", stage0)
        self.assertNotIn("predecessor_runner_match", stage0)
        predecessor_gates = (
            "predecessor_volume_group",
            "predecessor_empty_authorization_absent",
            "predecessor_receipt_file_sha",
            "predecessor_status_file_sha",
            "predecessor_workspaces_file_sha",
            "predecessor_status_raw_sha",
            "predecessor_workspaces_raw_sha",
            "predecessor_receipt_schema",
            "predecessor_receipt_build_id",
            "predecessor_receipt_commit",
            "predecessor_terminal_status",
            "predecessor_artifact_push_status",
            "predecessor_workspace_inactive",
            "predecessor_upgrade_precondition",
            "predecessor_receipt_status_source",
            "predecessor_receipt_workspaces_source",
            "predecessor_status_success",
            "predecessor_push_stage_success",
            "predecessor_running_workspaces_total",
            "predecessor_running_workspaces_list",
            "predecessor_source_seal_frozen",
            "predecessor_out_directory",
            "predecessor_out_not_symlink",
            "predecessor_out_seal_file",
            "predecessor_out_seal_not_symlink",
            "predecessor_out_seal_match",
            "predecessor_source_out_symlink",
            "predecessor_source_out_target",
            "predecessor_upgrade_build_id",
            "predecessor_upgrade_status_sha",
        )
        gate_offsets = []
        for gate in predecessor_gates:
            self.assertEqual(predecessor.count(gate), 1, gate)
            gate_offsets.append(predecessor.index(gate))
        self.assertEqual(gate_offsets, sorted(gate_offsets))
        self.assertLess(
            workflow.index("runner_acquisition_budget_open"),
            workflow.index('observed_cpus="$(nproc)"'),
        )
        self.assertLess(
            workflow.index('observed_cpus="$(nproc)"'),
            workflow.index('provenance="image_factory/build'),
        )
        self.assertLess(
            workflow.index("runner_acquisition_budget_open"),
            workflow.index("python3 -m unittest -v image_factory.build"),
        )

    def test_first_runner_acquisition_attempt_failed_closed_before_build(self):
        contract = json.loads((ROOT / "build_contract.json").read_text())
        attempt = contract["builder"]["runner_acquisition"]["consumed_attempts"][0]
        receipt = json.loads((PROJECT / attempt["receipt"]["path"]).read_text())
        status_path = PROJECT / receipt["sources"]["build_status"]["archived_path"]
        status = json.loads(status_path.read_text())
        pipeline = status["pipelinesStatus"][receipt["pipeline_id"]]
        stages = {stage["id"]: stage for stage in pipeline["stages"]}
        self.assertEqual(receipt["failure_boundary"]["stage0"]["duration_ms"], 395)
        self.assertEqual(receipt["failure_boundary"]["assigned_runner"], "10.235.16.9")
        self.assertEqual(receipt["failure_boundary"]["predecessor_runner"], "10.235.16.13")
        self.assertFalse(receipt["failure_boundary"]["same_runner"])
        self.assertFalse(receipt["failure_boundary"]["runner_local_tests_started"])
        self.assertFalse(receipt["failure_boundary"]["volume_claimed"])
        for stage_id in ("stage-1", "stage-2", "stage-3", "stage-4", "stage-5"):
            self.assertEqual(stages[stage_id]["status"], "skipped", stage_id)
        self.assertEqual(
            receipt["terminal"]["workspace_stop"],
            {"result": "Passed", "status": "Confirmed"},
        )
        self.assertEqual(receipt["terminal"]["running_workspaces_after_stop"], 0)

    def test_final_runner_acquisition_hit_target_then_failed_only_in_test_harness(self):
        contract = json.loads((ROOT / "build_contract.json").read_text())
        attempt = contract["builder"]["runner_acquisition"]["consumed_attempts"][2]
        receipt = json.loads((PROJECT / attempt["receipt"]["path"]).read_text())
        status_path = PROJECT / receipt["sources"]["build_status"]["archived_path"]
        status = json.loads(status_path.read_text())
        pipeline = status["pipelinesStatus"][receipt["pipeline_id"]]
        stages = {stage["id"]: stage for stage in pipeline["stages"]}
        self.assertEqual(receipt["acquisition_attempt"], 3)
        self.assertEqual(receipt["acquisition"]["result"], "Passed")
        self.assertTrue(receipt["acquisition"]["same_runner"])
        self.assertEqual(receipt["acquisition"]["predecessor_lineage_gates"], "all_passed")
        self.assertEqual(
            receipt["failure_boundary"]["test_suite"]["error_type"],
            "git_fixture_commit_inherited_global_gpg_signing",
        )
        self.assertFalse(receipt["failure_boundary"]["build_lock_started"])
        for stage_id in ("stage-1", "stage-2", "stage-3", "stage-4", "stage-5"):
            self.assertEqual(stages[stage_id]["status"], "skipped", stage_id)
        self.assertFalse(receipt["decision"]["automatic_attempt_4_allowed"])
        self.assertEqual(receipt["terminal"]["running_workspaces_after_stop"], 0)

    def test_second_runner_acquisition_attempt_failed_at_named_runner_gate(self):
        contract = json.loads((ROOT / "build_contract.json").read_text())
        attempt = contract["builder"]["runner_acquisition"]["consumed_attempts"][1]
        receipt = json.loads((PROJECT / attempt["receipt"]["path"]).read_text())
        status_path = PROJECT / receipt["sources"]["build_status"]["archived_path"]
        status = json.loads(status_path.read_text())
        pipeline = status["pipelinesStatus"][receipt["pipeline_id"]]
        stages = {stage["id"]: stage for stage in pipeline["stages"]}
        self.assertEqual(receipt["acquisition_attempt"], 2)
        self.assertEqual(receipt["failure_boundary"]["stage0"]["duration_ms"], 173)
        self.assertEqual(receipt["failure_boundary"]["assigned_runner"], "10.235.16.9")
        self.assertEqual(receipt["failure_boundary"]["expected_runner"], "10.235.16.13")
        self.assertEqual(
            receipt["failure_boundary"]["exact_failed_gate"],
            "predecessor_runner_match",
        )
        self.assertFalse(
            receipt["failure_boundary"]["aif_filesystem_observation_started"]
        )
        self.assertFalse(receipt["failure_boundary"]["runner_local_tests_started"])
        self.assertFalse(receipt["failure_boundary"]["volume_claimed"])
        for stage_id in ("stage-1", "stage-2", "stage-3", "stage-4", "stage-5"):
            self.assertEqual(stages[stage_id]["status"], "skipped", stage_id)
        self.assertEqual(
            receipt["terminal"]["workspace_stop"],
            {"result": "Passed", "status": "Confirmed"},
        )
        self.assertEqual(receipt["terminal"]["running_workspaces_after_stop"], 0)

    def test_cnb_heredoc_terminators_survive_yaml_indentation(self):
        workflow = (PROJECT / ".cnb/aif_redroid_build.yml").read_text()
        terminators = {"PY", "AIF_BUILD", "AIF_PUSH"}
        observed = []
        for line in workflow.splitlines():
            if line.strip() in terminators:
                observed.append(line)
                self.assertEqual(line, "            " + line.strip())
        self.assertGreaterEqual(len(observed), 6)

    def test_workspace_config_is_a_deterministic_strict_derivative(self):
        source = (PROJECT / ".cnb/aif_redroid_build.yml").read_text()
        first = workspace_module.render(source)
        second = workspace_module.render(source)
        self.assertEqual(first, second)
        self.assertIn(workspace_module.EVENT_WORKSPACE, first)
        self.assertNotIn(workspace_module.EVENT_BUILD, first)
        self.assertIn(workspace_module.NAME_WORKSPACE, first)
        self.assertIn(workspace_module.SERVICES_WORKSPACE, first)
        self.assertIn('AIF_EXECUTION_SURFACE:-}" = "CNB_WORKSPACE"', first)
        self.assertIn("AIF_EXPECTED_WORKSPACE_CONFIG_SHA256", first)

        restored = first
        for original, replacement in (
            (workspace_module.WORKSPACE_GATE, workspace_module.ROOT_GATE),
            (workspace_module.SERVICES_WORKSPACE, workspace_module.SERVICES_BUILD),
            (workspace_module.NAME_WORKSPACE, workspace_module.NAME_BUILD),
            (workspace_module.EVENT_WORKSPACE, workspace_module.EVENT_BUILD),
        ):
            self.assertEqual(restored.count(original), 1)
            restored = restored.replace(original, replacement, 1)
        self.assertEqual(restored, source)

    def test_workspace_config_refuses_source_anchor_drift(self):
        source = (PROJECT / ".cnb/aif_redroid_build.yml").read_text()
        drifted = source.replace(
            workspace_module.EVENT_BUILD,
            "  api_trigger_unreviewed_redroid_build:\n",
            1,
        )
        with self.assertRaisesRegex(workspace_module.SourceDriftError, "event"):
            workspace_module.render(drifted)

    def test_workspace_config_digest_is_of_exact_output_bytes(self):
        source = (PROJECT / ".cnb/aif_redroid_build.yml").read_text()
        content = workspace_module.render(source).encode("utf-8")
        self.assertRegex(workspace_module.digest_bytes(content), r"^[0-9a-f]{64}$")

    def test_userdata_installer_is_fail_closed_and_preserves_readonly_radio_metadata(self):
        installer = (
            PROJECT / "image_factory/userdata/install_redroid_modem_inputs.sh"
        )
        subprocess.run(["bash", "-n", str(installer)], check=True)
        text = installer.read_text()
        self.assertIn('docker_bin" ps -a', text)
        self.assertIn('test ! -e "$target"', text)
        self.assertIn('chown 0:1001 "$stage/$name"', text)
        self.assertIn('chmod 0440 "$stage/$name"', text)
        self.assertIn('chown 0:1001 "$stage"', text)
        self.assertIn('chmod 0750 "$stage"', text)
        self.assertIn('"$docker_bin" create --rm --interactive', text)
        self.assertIn('"$docker_bin" start --attach --interactive "$helper_id"', text)
        self.assertIn('tar -C "$input_dir" -cf -', text)
        self.assertNotIn("type=bind", text)
        self.assertNotIn("docker volume create", text)
        readme = (PROJECT / "image_factory/userdata/README.md").read_text()
        self.assertIn("launch_nonce=", readme)
        self.assertIn('"$launch_nonce"', readme)

    def test_local_launcher_uses_digest_fresh_userdata_and_two_planes(self):
        launcher = PROJECT / "image_factory/runtime/run_aif_phone14_redroid.sh"
        subprocess.run(["bash", "-n", str(launcher)], check=True)
        text = launcher.read_text()
        self.assertIn("@sha256:[0-9a-f]{64}", text)
        self.assertIn("Refusing to reuse existing userdata volume", text)
        self.assertIn("--network bridge", text)
        self.assertIn('network connect "$carrier_network_id" "$container_id"', text)
        self.assertIn("androidboot.aif_carrier_source=eth1", text)
        self.assertIn("androidboot.aif_carrier_gateway=", text)
        self.assertIn("androidboot.aif_carrier_dns=127.0.0.11", text)
        self.assertIn("AIF_LOCAL_DEGRADED", text)
        self.assertIn("local_degraded_not_g12", text)

    def test_cached_source_recovery_covers_every_g11_upstream_patch(self):
        managed = {
            (project, relative): patcher
            for project, relative, patcher in cache_module.MANAGED_FILES
        }
        for expected in (
            (
                "device/google/cuttlefish",
                "host/commands/modem_simulator/data_service.cpp",
            ),
            (
                "device/google/cuttlefish",
                "host/commands/modem_simulator/network_service.cpp",
            ),
            (
                "device/google/cuttlefish",
                "host/commands/modem_simulator/misc_service.cpp",
            ),
            (
                "device/google/cuttlefish",
                "guest/hals/ril/reference-ril/reference-ril.c",
            ),
            (
                "device/google/cuttlefish",
                "guest/hals/ril/reference-libril/RefRadioModem.cpp",
            ),
            (
                "device/google/cuttlefish",
                "guest/hals/ril/reference-libril/Android.bp",
            ),
        ):
            self.assertIn(expected, managed)
        self.assertEqual(
            managed[
                (
                    "device/google/cuttlefish",
                    "host/commands/modem_simulator/network_service.cpp",
                )
            ].__name__,
            "patch_network_service",
        )
        self.assertEqual(
            {
                key: tuple(patcher.__name__ for patcher in patchers)
                for key, patchers in cache_module.PREVIOUS_MANAGED_PATCHERS.items()
            },
            {
                (
                    "device/google/cuttlefish",
                    "host/commands/modem_simulator/network_service.cpp",
                ): ("patch_network_physical_channel",),
                (
                    "device/google/cuttlefish",
                    "host/commands/modem_simulator/misc_service.cpp",
                ): ("patched_source",),
            },
        )

    def test_cached_misc_recovery_composes_timezone_and_identity_patches(self):
        source = (
            cache_module.modem_patch.OLD_INCLUDE
            + "namespace cuttlefish {\n"
            + patch_module.MISC_TIMEZONE_ANCHOR
            + patch_module.MISC_NITZ_ANCHOR
            + "void MiscService::IdentityAnchor() {\n"
            + '  const std::string identityGsmImei = "867400022047199";\n'
            + "}\n"
        )
        updated, action = cache_module.patch_misc_service(source)
        self.assertEqual(action, "patched")
        self.assertIn(cache_module.modem_patch.MARKER, updated)
        self.assertIn(patch_module.MISC_TIMEZONE_MARKER, updated)
        self.assertIn(patch_module.MISC_NITZ_MARKER, updated)
        converged, second_action = cache_module.patch_misc_service(updated)
        self.assertEqual(second_action, "already_patched")
        self.assertEqual(converged, updated)


class StageTests(unittest.TestCase):
    def test_stage_is_atomic_and_refuses_nonidentical_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            aosp = Path(directory)
            (aosp / "build").mkdir()
            (aosp / "build/envsetup.sh").write_text("# test\n")
            source = ROOT / "device_tree/device/aif/aif_phone14_redroid"
            first = stage_module.stage(aosp, source, True)
            self.assertEqual(first["action"], "staged")
            second = stage_module.stage(aosp, source, True)
            self.assertEqual(second["action"], "already_staged")
            destination = aosp / "device/aif/aif_phone14_redroid"
            (destination / "user-file").write_text("preserve\n")
            with self.assertRaises(FileExistsError):
                stage_module.stage(aosp, source, True)

    def test_stage_upgrades_only_an_explicit_known_digest(self):
        with tempfile.TemporaryDirectory() as directory:
            aosp = Path(directory)
            (aosp / "build").mkdir()
            (aosp / "build/envsetup.sh").write_text("# test\n")
            source = ROOT / "device_tree/device/aif/aif_phone14_redroid"
            stage_module.stage(aosp, source, True)
            destination = aosp / "device/aif/aif_phone14_redroid"
            (destination / "Android.bp").write_text("known old stage\n")
            old_digest = stage_module.tree_digest(destination)

            dry_run = stage_module.stage(aosp, source, False, {old_digest})
            self.assertEqual(dry_run["action"], "would_upgrade_known_stage")
            upgraded = stage_module.stage(aosp, source, True, {old_digest})
            self.assertEqual(upgraded["action"], "upgraded_known_stage")
            self.assertEqual(stage_module.tree_digest(destination), upgraded["tree_sha256"])

    def test_stage_recovers_interrupted_upgrade_and_rejects_root_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            aosp = Path(directory)
            (aosp / "build").mkdir()
            (aosp / "build/envsetup.sh").write_text("# test\n")
            source = ROOT / "device_tree/device/aif/aif_phone14_redroid"
            first = stage_module.stage(aosp, source, True)
            destination = aosp / "device/aif/aif_phone14_redroid"
            transaction = destination.parent / ".aif_phone14_redroid.transaction"
            transaction.mkdir()
            destination.rename(transaction / "previous")
            recovered = stage_module.stage(aosp, source, True)
            self.assertEqual(recovered["action"], "already_staged")
            self.assertTrue(destination.is_dir())

            shutil.rmtree(destination)
            destination.symlink_to(source, target_is_directory=True)
            with self.assertRaisesRegex(FileExistsError, "symlink"):
                stage_module.stage(aosp, source, True)


class ClangCheckoutRecoveryTests(unittest.TestCase):
    def create_checkout(self, root: Path) -> tuple[Path, str]:
        checkout = root / "clang"
        checkout.mkdir()
        subprocess.run(["git", "init", "-q", str(checkout)], check=True)
        subprocess.run(
            ["git", "-C", str(checkout), "config", "user.email", "test@invalid"],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(checkout), "config", "user.name", "Test"],
            check=True,
        )
        (checkout / "clang").write_text("toolchain\n")
        (checkout / "lld").write_text("linker\n")
        subprocess.run(["git", "-C", str(checkout), "add", "."], check=True)
        subprocess.run(
            [
                "git",
                "-c",
                "commit.gpgSign=false",
                "-C",
                str(checkout),
                "commit",
                "-qm",
                "fixture",
            ],
            check=True,
        )
        head = subprocess.check_output(
            ["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True
        ).strip()
        return checkout, head

    def test_missing_and_healthy_checkouts_are_non_destructive(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            missing = clang_module.prepare(
                root / "missing", "f" * 40, "0" * 40, root / "unused.zlist"
            )
            self.assertEqual(missing["action"], "sync_missing_checkout")
            self.assertFalse((root / "missing").exists())

            checkout, head = self.create_checkout(root)
            healthy = clang_module.prepare(
                checkout, head, "0" * 40, root / "unused.zlist"
            )
            self.assertEqual(healthy["action"], "already_healthy")
            self.assertFalse((root / "unused.zlist").exists())

    def test_exact_interrupted_checkout_is_reset_and_sealed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checkout, head = self.create_checkout(root)
            (checkout / "clang").unlink()
            subprocess.run(
                ["git", "-C", str(checkout), "rm", "-q", "lld"], check=True
            )
            (checkout / ".git/index.lock").write_bytes(b"")
            deletion_list = root / "evidence/deleted.zlist"
            report = clang_module.prepare(checkout, "f" * 40, head, deletion_list)
            self.assertEqual(
                report["action"], "reset_known_interrupted_checkout_then_sync"
            )
            self.assertEqual(report["deleted_entry_count"], 2)
            self.assertEqual(report["project"], "prebuilts/clang/host/linux-x86")
            self.assertEqual(
                report["deletion_status_counts"], {"index": 1, "worktree": 1}
            )
            self.assertEqual(
                report["deletion_list_sha256"],
                hashlib.sha256(deletion_list.read_bytes()).hexdigest(),
            )
            self.assertFalse((checkout / ".git/index.lock").exists())
            self.assertEqual(clang_module.porcelain(checkout), b"")

    def test_unknown_dirty_state_is_never_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checkout, head = self.create_checkout(root)
            (checkout / "clang").write_text("unknown change\n")
            (checkout / ".git/index.lock").write_bytes(b"")
            with self.assertRaisesRegex(ValueError, "other than pure tracked deletions"):
                clang_module.prepare(
                    checkout, "f" * 40, head, root / "deleted.zlist"
                )
            self.assertTrue((checkout / ".git/index.lock").exists())
            self.assertEqual((checkout / "clang").read_text(), "unknown change\n")

    def test_unapproved_head_is_never_reset(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checkout, head = self.create_checkout(root)
            (checkout / "clang").unlink()
            (checkout / ".git/index.lock").write_bytes(b"")
            with self.assertRaisesRegex(ValueError, "unexpected HEAD"):
                clang_module.prepare(
                    checkout, "f" * 40, "0" * 40, root / "deleted.zlist"
                )
            self.assertTrue((checkout / ".git/index.lock").exists())
            self.assertEqual(
                subprocess.check_output(
                    ["git", "-C", str(checkout), "rev-parse", "HEAD"], text=True
                ).strip(),
                head,
            )

    def test_checkout_root_symlink_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checkout, head = self.create_checkout(root)
            alias = root / "clang-alias"
            alias.symlink_to(checkout, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "root must not be a symlink"):
                clang_module.prepare(
                    alias, "f" * 40, head, root / "deleted.zlist"
                )

    def test_dangling_index_lock_is_not_healthy(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            checkout, head = self.create_checkout(root)
            (checkout / ".git/index.lock").symlink_to(root / "missing-lock-target")
            with self.assertRaisesRegex(ValueError, "unexpected HEAD"):
                clang_module.prepare(
                    checkout, head, "0" * 40, root / "deleted.zlist"
                )
            self.assertTrue((checkout / ".git/index.lock").is_symlink())


class SourcePatchTests(unittest.TestCase):
    def source_tree(self, root: Path) -> None:
        (root / "device/redroid").mkdir(parents=True)
        (root / "device/redroid/redroid.prop").write_text(
            "ro.hardware=redroid\nro.radio.noril=yes\n"
        )
        (root / "device/redroid/redroid.mk").write_text(
            "PRODUCT_COPY_FILES += \\\n"
            + patch_module.ETHERNET_FEATURE
            + "    frameworks/native/data/etc/handheld_core_hardware.xml:vendor/etc/permissions/handheld.xml \\\n"
        )
        modem = root / "device/google/cuttlefish/host/commands/modem_simulator"
        modem.mkdir(parents=True)
        (modem / "Android.bp").write_text(
            'cc_defaults {\n    name: "modem_simulator_base",\n}\n'
        )
        (modem / "data_service.cpp").write_text(patch_module.DATA_SERVICE_ANCHOR)
        (modem / "misc_service.cpp").write_text(
            patch_module.MISC_TIMEZONE_ANCHOR
            + "\n"
            + patch_module.MISC_NITZ_ANCHOR
        )
        (modem / "network_service.cpp").write_text(
            patch_module.NETWORK_OPERATOR_ANCHOR
            + "\n"
            + patch_module.NETWORK_PHYSICAL_ANCHOR
        )
        reference_ril = (
            root
            / "device/google/cuttlefish/guest/hals/ril/reference-ril/reference-ril.c"
        )
        reference_ril.parent.mkdir(parents=True)
        reference_ril.write_text(
            patch_module.RIL_INTERFACE_ANCHOR
            + "\n"
            + patch_module.RIL_QMI_DHCP_ANCHOR
            + "\n"
            + patch_module.RIL_DEACTIVATE_ANCHOR
            + "\n"
            + patch_module.RIL_LTE_CONSTANTS_ANCHOR
            + "\n"
            + patch_module.RIL_REGISTRATION_ANCHOR
            + "\n"
            + patch_module.RIL_MNC_RESPONSE_ANCHOR
            + "\n"
            + patch_module.RIL_CELL_INFO_ANCHOR
            + "\n"
            + patch_module.RIL_LTE_SWITCH_ANCHOR
        )
        reference_libril = reference_ril.parent.parent / "reference-libril"
        reference_libril.mkdir()
        (reference_libril / "RefRadioModem.cpp").write_text(
            patch_module.REF_RADIO_MODEM_INCLUDE_ANCHOR
            + "\nnamespace cf::ril {\n"
            + patch_module.REF_RADIO_MODEM_FUNCTION_ANCHOR
            + "}\n"
        )
        (reference_libril / "Android.bp").write_text(
            'cc_library {\n    name: "libril-modem-lib",\n'
            + "    shared_libs: [\n"
            + patch_module.REFERENCE_LIBRIL_SHARED_ANCHOR
            + "    ],\n"
            + patch_module.REFERENCE_LIBRIL_STATIC_ANCHOR
            + "}\n"
        )

    def test_bounded_patch_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.source_tree(root)
            first = patch_module.apply(root, True)
            self.assertEqual(first["result"], "Passed")
            self.assertNotIn("android.hardware.ethernet.xml", (root / "device/redroid/redroid.mk").read_text())
            self.assertIn("ro.radio.noril=no", (root / "device/redroid/redroid.prop").read_text())
            reference_ril = (
                root
                / "device/google/cuttlefish/guest/hals/ril/reference-ril/reference-ril.c"
            ).read_text()
            network_service = (
                root
                / "device/google/cuttlefish/host/commands/modem_simulator/network_service.cpp"
            ).read_text()
            misc_service = (
                root
                / "device/google/cuttlefish/host/commands/modem_simulator/misc_service.cpp"
            ).read_text()
            ref_radio_modem = (
                root
                / "device/google/cuttlefish/guest/hals/ril/reference-libril/RefRadioModem.cpp"
            ).read_text()
            reference_libril_bp = (
                root
                / "device/google/cuttlefish/guest/hals/ril/reference-libril/Android.bp"
            ).read_text()
            self.assertIn(patch_module.RIL_G11_MARKER, reference_ril)
            self.assertIn('PPP_TTY_PATH_ETH0 "rmnet_data0"', reference_ril)
            self.assertNotIn("buried_eth0", reference_ril)
            self.assertIn("aifEncodeMnc(AIF_MNC, AIF_MNC_DIGITS)", reference_ril)
            self.assertIn("#define AIF_MCC 460", reference_ril)
            self.assertIn("#define AIF_MNC 0", reference_ril)
            self.assertIn("#define AIF_MNC_DIGITS 2", reference_ril)
            self.assertIn("#define AIF_LTE_PCI 101", reference_ril)
            self.assertIn("#define AIF_LTE_TAC 8514", reference_ril)
            self.assertIn("#define AIF_LTE_CI 47108", reference_ril)
            self.assertIn("#define AIF_LTE_EARFCN 1650", reference_ril)
            self.assertIn("#define AIF_LTE_BAND 3", reference_ril)
            self.assertIn("#define AIF_LTE_BANDWIDTH_KHZ 20000", reference_ril)
            self.assertIn("ret = RADIO_TECH_LTE;\n            break;", reference_ril)
            self.assertIn("AT+CGACT=0,%d", reference_ril)
            self.assertNotIn("netcfg rmnet_data0 dhcp", reference_ril)
            self.assertIn("AIF preconfigured rmnet_data0", reference_ril)
            self.assertIn(patch_module.NETWORK_PHYSICAL_MARKER, network_service)
            self.assertIn("cellBandwidthDownlink = 20000", network_service)
            self.assertIn("freq = MID", network_service)
            self.assertIn(patch_module.NETWORK_OPERATOR_MARKER, network_service)
            self.assertIn('"46000", "China Mobile", "CMCC"', network_service)
            self.assertNotIn("311740", network_service)
            self.assertIn(patch_module.MISC_TIMEZONE_MARKER, misc_service)
            self.assertIn('timezone_ = "Asia!Shanghai"', misc_service)
            self.assertIn(patch_module.MISC_NITZ_MARKER, misc_service)
            self.assertIn("kChinaStandardTimeOffsetQuarterHours = 32", misc_service)
            self.assertNotIn('TIMEZONE_FILENAME[] = "/etc/timezone"', misc_service)
            self.assertIn("aif_modem_identity_reader.h", ref_radio_modem)
            self.assertIn("ReadImeiForModem(0, &imei)", ref_radio_modem)
            self.assertIn(
                "::aidl::android::hardware::radio::RadioError::INTERNAL_ERR",
                ref_radio_modem,
            )
            self.assertNotIn("867400022047199", ref_radio_modem)
            self.assertIn('"libaif_modem_identity_reader"', reference_libril_bp)
            self.assertIn('"libjsoncpp"', reference_libril_bp)
            second = patch_module.apply(root, True)
            self.assertTrue(all(item["action"] == "already_patched" for item in second["files"]))

    def test_ref_radio_modem_patch_is_fail_closed_and_rejects_drift(self):
        source = (
            patch_module.REF_RADIO_MODEM_INCLUDE_ANCHOR
            + "\nnamespace cf::ril {\n"
            + patch_module.REF_RADIO_MODEM_FUNCTION_ANCHOR
            + "}\n"
        )
        updated, action = patch_module.patch_ref_radio_modem(source)
        self.assertEqual(action, "patched")
        self.assertNotIn("867400022047199", updated)
        self.assertNotIn("getenv", updated)
        self.assertIn("ReadImeiForModem(0, &imei)", updated)
        self.assertIn(
            "::aidl::android::hardware::radio::RadioError::INTERNAL_ERR",
            updated,
        )
        self.assertLess(
            updated.index("::aidl::android::hardware::radio::RadioError::INTERNAL_ERR"),
            updated.index("imeiInfo.type"),
        )
        converged, second_action = patch_module.patch_ref_radio_modem(updated)
        self.assertEqual(second_action, "already_patched")
        self.assertEqual(converged, updated)

        drifted = source.replace('convertCharPtrToHidlString("01")', '"02"')
        with self.assertRaisesRegex(ValueError, "getImei anchor"):
            patch_module.patch_ref_radio_modem(drifted)

    def test_reference_libril_blueprint_patch_is_exact_and_idempotent(self):
        source = (
            'cc_library {\n    name: "libril-modem-lib",\n'
            + "    shared_libs: [\n"
            + patch_module.REFERENCE_LIBRIL_SHARED_ANCHOR
            + "    ],\n"
            + patch_module.REFERENCE_LIBRIL_STATIC_ANCHOR
            + "}\n"
        )
        updated, action = patch_module.patch_reference_libril_bp(source)
        self.assertEqual(action, "patched")
        self.assertEqual(updated.count('"libaif_modem_identity_reader"'), 1)
        self.assertEqual(updated.count('"libjsoncpp"'), 1)
        converged, second_action = patch_module.patch_reference_libril_bp(updated)
        self.assertEqual(second_action, "already_patched")
        self.assertEqual(converged, updated)

        drifted = source.replace('"libprotobuf-c-nano-enable_malloc"', '"other"')
        with self.assertRaisesRegex(ValueError, "static dependency anchor"):
            patch_module.patch_reference_libril_bp(drifted)

    def test_modem_identity_reader_enforces_canonical_file_contract(self):
        product = ROOT / "device_tree/device/aif/aif_phone14_redroid"
        source = (product / "aif_modem_identity_reader.cpp").read_text()
        source_test = (product / "aif_modem_identity_reader_test.cpp").read_text()
        blueprint = (product / "Android.bp").read_text()
        self.assertIn(
            '"/data/vendor/aif/modem/aif_modem_identity.json"', source
        )
        self.assertIn("O_NOFOLLOW", source)
        self.assertIn("fstat(fd.get(), &metadata)", source)
        self.assertIn("metadata.st_uid != kRequiredOwnerUid", source)
        self.assertIn("metadata.st_gid != kAndroidRadioGid", source)
        self.assertIn("(metadata.st_mode & 07777) != kRequiredMode", source)
        self.assertIn("constexpr mode_t kRequiredMode = 0440", source)
        self.assertIn('"aif.cuttlefish-modem-identity/v1"', source)
        self.assertIn('modem["modem_id"].isInt()', source)
        self.assertIn('modem["imei"].isString()', source)
        self.assertIn('builder["allowComments"] = false', source)
        self.assertIn('builder["allowTrailingCommas"] = false', source)
        self.assertIn('builder["failIfExtra"] = true', source)
        self.assertIn('builder["rejectDupKeys"] = true', source)
        self.assertIn('root["generation"].isInt64()', source)
        self.assertIn("HasValidImeiLuhn", source)
        self.assertIn("(sum % 10) == 0", source)
        self.assertIn("modem_id != kSupportedModemId", source)
        self.assertNotIn("getenv", source)
        self.assertNotIn("property_get", source)
        self.assertIsNone(re.search(r'"[0-9]{15}"', source))
        self.assertIn('name: "libaif_modem_identity_reader"', blueprint)
        self.assertIn('"libjsoncpp"', blueprint)
        self.assertIn('"com.google.cf.rild"', blueprint)
        self.assertIn('name: "aif-modem-identity-reader-test"', blueprint)
        contract = json.loads((ROOT / "build_contract.json").read_text())
        modem = contract["runtime"]["modem"]
        self.assertEqual(modem["restricted_input_directory_metadata"], "root:radio/0750")
        self.assertEqual(modem["restricted_input_file_metadata"], "root:radio/0440")
        self.assertFalse(modem["consumer_write_access_allowed"])
        for required_case in (
            "RejectsUnsupportedModemId",
            "RejectsWrongSchemaAndMissingModemZero",
            "RejectsDuplicateModemIds",
            "RejectsInvalidImeiShapeAndLuhn",
            "RejectsMissingAndUnknownSchemaMembers",
            "RejectsNonStrictJsonSyntax",
            "RejectsGenerationOutsideSignedInt64",
        ):
            self.assertIn(required_case, source_test)

    def test_mixed_no_ril_state_fails_closed(self):
        with self.assertRaises(ValueError):
            patch_module.patch_prop("ro.radio.noril=yes\nro.radio.noril=no\n")

    def test_g11_reference_ril_source_drift_fails_closed(self):
        source = (
            patch_module.RIL_INTERFACE_ANCHOR
            + patch_module.RIL_QMI_DHCP_ANCHOR
            + patch_module.RIL_DEACTIVATE_ANCHOR
            + patch_module.RIL_LTE_CONSTANTS_ANCHOR
            + patch_module.RIL_REGISTRATION_ANCHOR.replace(
                "mapNetworkRegistrationResponse", "unreviewedRegistrationMapper"
            )
            + patch_module.RIL_MNC_RESPONSE_ANCHOR
            + patch_module.RIL_CELL_INFO_ANCHOR
            + patch_module.RIL_LTE_SWITCH_ANCHOR
        )
        with self.assertRaisesRegex(ValueError, "LTE registration anchor"):
            patch_module.patch_reference_ril(source)

    def test_g11_partial_marker_is_rejected(self):
        incomplete = (
            patch_module.RIL_INTERFACE_REPLACEMENT
            + patch_module.RIL_DEACTIVATE_REPLACEMENT
            + patch_module.RIL_LTE_CONSTANTS_REPLACEMENT
        )
        with self.assertRaisesRegex(ValueError, "complete patch"):
            patch_module.patch_reference_ril(incomplete)

    def test_legacy_shared_carrier_patch_upgrades_without_thin_adapter(self):
        legacy = (
            patch_module.RIL_INTERFACE_REPLACEMENT
            + patch_module.RIL_QMI_DHCP_ANCHOR
            + patch_module.RIL_DEACTIVATE_REPLACEMENT
            + patch_module.RIL_LTE_CONSTANTS_ANCHOR
            + patch_module.RIL_REGISTRATION_ANCHOR
            + patch_module.RIL_MNC_RESPONSE_ANCHOR
            + patch_module.RIL_CELL_INFO_ANCHOR
            + patch_module.RIL_LTE_SWITCH_ANCHOR
        )
        upgraded, action = patch_module.patch_reference_ril(legacy)
        self.assertEqual(action, "patched")
        self.assertIn(patch_module.RIL_G11_MARKER, upgraded)
        self.assertNotIn("buried_eth0", upgraded)

    def test_g11_physical_channel_source_drift_fails_closed(self):
        drifted = patch_module.NETWORK_PHYSICAL_ANCHOR.replace(
            "cellBandwidthDownlink = 5000", "cellBandwidthDownlink = 4999"
        )
        with self.assertRaisesRegex(ValueError, "physical-channel anchor"):
            patch_module.patch_network_physical_channel(drifted)

    def test_g11_operator_and_timezone_source_drift_fail_closed(self):
        operator = patch_module.NETWORK_OPERATOR_ANCHOR.replace(
            "Android Virtual Operator", "Unreviewed Operator"
        )
        with self.assertRaisesRegex(ValueError, "CMCC operator anchor"):
            patch_module.patch_network_operator(operator)

        timezone = patch_module.MISC_TIMEZONE_ANCHOR.replace(
            'constexpr char TIMEZONE_FILENAME[] = "/etc/timezone";',
            'constexpr char TIMEZONE_FILENAME[] = "/tmp/timezone";',
        ) + patch_module.MISC_NITZ_ANCHOR
        with self.assertRaisesRegex(ValueError, "China timezone anchor"):
            patch_module.patch_modem_timezone(timezone)

    def test_g11_cmcc_apn_locale_and_timezone_are_consistent(self):
        product = ROOT / "device_tree/device/aif/aif_phone14_redroid"
        root = ET.parse(product / "apns-conf.xml").getroot()
        self.assertEqual(root.tag, "apns")
        self.assertEqual(root.attrib["version"], "8")
        apns = list(root.findall("apn"))
        self.assertEqual(len(apns), 1)
        self.assertEqual(
            apns[0].attrib,
            {
                "carrier": "CMCC",
                "mcc": "460",
                "mnc": "00",
                "apn": "cmnet",
                "type": "default,supl",
                "protocol": "IP",
                "roaming_protocol": "IP",
                "carrier_enabled": "true",
            },
        )

        makefile = (product / "aif_phone14_redroid.mk").read_text()
        self.assertIn("PRODUCT_LOCALES := zh_CN en_US", makefile)
        self.assertIn("persist.sys.timezone=Asia/Shanghai", makefile)
        self.assertIn(
            "apns-conf.xml:$(TARGET_COPY_OUT_SYSTEM)/etc/apns-conf.xml",
            makefile,
        )
        self.assertIn("vendor.rild.libargs=-p6520", makefile)
        self.assertNotIn("460009", makefile + ET.tostring(root, encoding="unicode"))


class CachedSourceTests(unittest.TestCase):
    def git(self, repository: Path, *args: str) -> bytes:
        return subprocess.check_output(["git", "-C", str(repository), *args])

    def create_repository(self, root: Path, relative: str, content: str) -> Path:
        repository = root / "repo"
        path = repository / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", str(repository)], check=True)
        self.git(repository, "config", "user.name", "AIF Test")
        self.git(repository, "config", "user.email", "aif-test@invalid.example")
        self.git(repository, "config", "commit.gpgsign", "false")
        path.write_text(content)
        self.git(repository, "add", relative)
        self.git(repository, "commit", "-q", "-m", "base")
        return repository

    def test_exact_managed_patch_can_be_restored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self.create_repository(
                root, "redroid.prop", "ro.radio.noril=yes\n"
            )
            path = repository / "redroid.prop"
            patched, _ = patch_module.patch_prop(path.read_text())
            path.write_text(patched)
            with mock.patch.object(
                cache_module,
                "MANAGED_FILES",
                (("repo", "redroid.prop", patch_module.patch_prop),),
            ):
                report = cache_module.prepare(root)
            self.assertEqual(report["files"][0]["action"], "restored_managed_patch")
            self.assertRegex(report["files"][0]["head_commit"], r"^[0-9a-f]{40}$")
            self.assertRegex(report["files"][0]["observed_sha256"], r"^[0-9a-f]{64}$")
            self.assertEqual(path.read_text(), "ro.radio.noril=yes\n")

    def test_ref_radio_modem_and_blueprint_managed_patches_can_be_restored(self):
        modem_source = (
            patch_module.REF_RADIO_MODEM_INCLUDE_ANCHOR
            + "\nnamespace cf::ril {\n"
            + patch_module.REF_RADIO_MODEM_FUNCTION_ANCHOR
            + "}\n"
        )
        blueprint_source = (
            'cc_library {\n    name: "libril-modem-lib",\n'
            + "    shared_libs: [\n"
            + patch_module.REFERENCE_LIBRIL_SHARED_ANCHOR
            + "    ],\n"
            + patch_module.REFERENCE_LIBRIL_STATIC_ANCHOR
            + "}\n"
        )
        for relative, source, patcher in (
            ("RefRadioModem.cpp", modem_source, patch_module.patch_ref_radio_modem),
            ("Android.bp", blueprint_source, patch_module.patch_reference_libril_bp),
        ):
            with self.subTest(relative=relative), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                repository = self.create_repository(root, relative, source)
                path = repository / relative
                patched, action = patcher(source)
                self.assertEqual(action, "patched")
                path.write_text(patched)
                with mock.patch.object(
                    cache_module,
                    "MANAGED_FILES",
                    (("repo", relative, patcher),),
                ):
                    report = cache_module.prepare(root)
                self.assertEqual(
                    report["files"][0]["action"], "restored_managed_patch"
                )
                self.assertEqual(path.read_text(), source)

    def test_previous_network_patch_is_migrated_without_accepting_unknown_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = (
                patch_module.NETWORK_OPERATOR_ANCHOR
                + "\n"
                + patch_module.NETWORK_PHYSICAL_ANCHOR
            )
            repository = self.create_repository(
                root, "network_service.cpp", source
            )
            path = repository / "network_service.cpp"
            previous, _ = patch_module.patch_network_physical_channel(source)
            path.write_text(previous)
            key = ("repo", "network_service.cpp")
            with mock.patch.object(
                cache_module,
                "MANAGED_FILES",
                ((key[0], key[1], patch_module.patch_network_service),),
            ), mock.patch.object(
                cache_module,
                "PREVIOUS_MANAGED_PATCHERS",
                {key: (patch_module.patch_network_physical_channel,)},
            ):
                report = cache_module.prepare(root)
            self.assertEqual(
                report["files"][0]["action"],
                "restored_previous_managed_patch",
            )
            self.assertEqual(path.read_text(), source)

    def test_previous_misc_identity_patch_is_migrated_to_combined_contract(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = (
                cache_module.modem_patch.OLD_INCLUDE
                + "namespace cuttlefish {\n"
                + patch_module.MISC_TIMEZONE_ANCHOR
                + patch_module.MISC_NITZ_ANCHOR
                + "void MiscService::IdentityAnchor() {\n"
                + '  const std::string identityGsmImei = "867400022047199";\n'
                + "}\n"
            )
            repository = self.create_repository(root, "misc_service.cpp", source)
            path = repository / "misc_service.cpp"
            previous, _ = cache_module.modem_patch.patched_source(source)
            path.write_text(previous)
            key = ("repo", "misc_service.cpp")
            with mock.patch.object(
                cache_module,
                "MANAGED_FILES",
                ((key[0], key[1], cache_module.patch_misc_service),),
            ), mock.patch.object(
                cache_module,
                "PREVIOUS_MANAGED_PATCHERS",
                {key: (cache_module.modem_patch.patched_source,)},
            ):
                report = cache_module.prepare(root)
            self.assertEqual(
                report["files"][0]["action"],
                "restored_previous_managed_patch",
            )
            self.assertEqual(path.read_text(), source)

    def test_unknown_cached_change_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = self.create_repository(
                root, "redroid.prop", "ro.radio.noril=yes\n"
            )
            (repository / "redroid.prop").write_text("unknown\n")
            with mock.patch.object(
                cache_module,
                "MANAGED_FILES",
                (("repo", "redroid.prop", patch_module.patch_prop),),
            ):
                with self.assertRaisesRegex(ValueError, "unknown cached source"):
                    cache_module.prepare(root)


class LfsPrebuiltTests(unittest.TestCase):
    COMMIT = "a" * 40

    def write_valid_apk(self, path: Path) -> None:
        with zipfile.ZipFile(path, "w", zipfile.ZIP_STORED) as archive:
            archive.writestr("AndroidManifest.xml", b"manifest")
            archive.writestr("assets/payload.bin", b"0" * (1024 * 1024))

    def test_lfs_pointer_is_never_accepted_as_an_apk(self):
        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / "webview.apk"
            apk.write_text(
                "version https://git-lfs.github.com/spec/v1\n"
                "oid sha256:" + "a" * 64 + "\n"
                "size 123456789\n"
            )
            observed = lfs_module.inspect_apk(apk)
            self.assertTrue(observed["lfs_pointer"])
            self.assertFalse(observed["valid_apk"])
            self.assertEqual(observed["lfs_declared_size_bytes"], 123456789)

    def test_valid_apk_requires_manifest_and_clean_zip_crc(self):
        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / "webview.apk"
            self.write_valid_apk(apk)
            observed = lfs_module.inspect_apk(apk)
            self.assertTrue(observed["valid_apk"])
            self.assertTrue(observed["android_manifest_present"])
            self.assertIsNone(observed["zip_crc_error_member"])

    def test_zip_without_android_manifest_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            apk = Path(directory) / "webview.apk"
            with zipfile.ZipFile(apk, "w") as archive:
                archive.writestr("assets/payload.bin", b"0" * (1024 * 1024))
            self.assertFalse(lfs_module.inspect_apk(apk)["valid_apk"])

    def test_materialize_repairs_only_the_pinned_lfs_artifact(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repository = root / lfs_module.PROJECT_PATH
            repository.mkdir(parents=True)
            apk = repository / lfs_module.APK_PATH
            apk.write_text(
                "version https://git-lfs.github.com/spec/v1\n"
                "oid sha256:" + "b" * 64 + "\n"
                "size 123456789\n"
            )
            contract = {
                "source": {"projects": {lfs_module.PROJECT_PATH: self.COMMIT}}
            }

            def fake_git(target: Path, arguments):
                self.assertEqual(target, repository)
                if arguments == ["rev-parse", "HEAD"]:
                    return self.COMMIT
                if arguments == ["lfs", "ls-files", "--name-only"]:
                    return lfs_module.APK_PATH
                if arguments == ["remote"]:
                    return "lineage"
                if arguments == [
                    "lfs",
                    "pull",
                    f"--include={lfs_module.APK_PATH}",
                    "--exclude=",
                    "lineage",
                ]:
                    return ""
                if arguments == ["lfs", "checkout", lfs_module.APK_PATH]:
                    self.write_valid_apk(apk)
                    return ""
                if arguments == ["status", "--porcelain"]:
                    return ""
                self.fail(f"unexpected git command: {arguments!r}")

            def fake_streaming(target: Path, arguments, **kwargs):
                fake_git(target, arguments)

            with mock.patch.object(lfs_module, "run_git", side_effect=fake_git), mock.patch.object(
                lfs_module, "run_git_streaming", side_effect=fake_streaming
            ):
                report = lfs_module.materialize(root, contract, repair=True)
            self.assertEqual(report["action"], "materialized_lfs_prebuilt")
            self.assertEqual(report["remote"], "lineage")
            self.assertTrue(report["after"]["valid_apk"])


class OciDescriptorTests(unittest.TestCase):
    DIGEST = "sha256:" + "a" * 64

    def descriptor(self, *, digest: str | None = None, architecture: str = "arm64"):
        return {
            "Descriptor": {
                "digest": digest or self.DIGEST,
                "platform": {"os": "linux", "architecture": architecture},
            }
        }

    def test_single_arm64_descriptor_passes(self):
        result = descriptor_module.validate(self.descriptor(), self.DIGEST)
        self.assertEqual(result["platform"], "linux/arm64")
        result = descriptor_module.validate([self.descriptor()], self.DIGEST)
        self.assertEqual(result["digest"], self.DIGEST)

    def test_multi_platform_or_wrong_digest_is_rejected(self):
        with self.assertRaises(descriptor_module.DescriptorValidationError):
            descriptor_module.validate(
                [self.descriptor(), self.descriptor(architecture="amd64")], self.DIGEST
            )
        with self.assertRaises(descriptor_module.DescriptorValidationError):
            descriptor_module.validate(
                self.descriptor(digest="sha256:" + "b" * 64), self.DIGEST
            )

    def test_missing_platform_or_wrong_architecture_is_rejected(self):
        with self.assertRaises(descriptor_module.DescriptorValidationError):
            descriptor_module.validate(
                {"Descriptor": {"digest": self.DIGEST}}, self.DIGEST
            )
        with self.assertRaises(descriptor_module.DescriptorValidationError):
            descriptor_module.validate(
                self.descriptor(architecture="amd64"), self.DIGEST
            )


class StrictPatchTests(unittest.TestCase):
    def git(self, repository: Path, *args: str) -> bytes:
        return subprocess.check_output(["git", "-C", str(repository), *args])

    def test_strict_patch_application_and_idempotence(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            project = base / "aosp/frameworks/base"
            project.mkdir(parents=True)
            subprocess.run(["git", "init", "-q", str(project)], check=True)
            self.git(project, "config", "user.name", "AIF Test")
            self.git(project, "config", "user.email", "aif-test@invalid.example")
            self.git(project, "config", "commit.gpgsign", "false")
            (project / "value.txt").write_text("before\n")
            self.git(project, "add", "value.txt")
            self.git(project, "commit", "-q", "-m", "base")
            base_commit = self.git(project, "rev-parse", "HEAD").decode().strip()
            (project / "value.txt").write_text("after\n")
            self.git(project, "commit", "-q", "-am", "bounded change")
            patch = self.git(project, "format-patch", "-1", "--stdout")
            self.git(project, "reset", "--hard", base_commit)
            self.git(project, "config", "commit.gpgsign", "true")
            patch_dir = base / "patches/android-14.0.0_r45/frameworks/base"
            patch_dir.mkdir(parents=True)
            (patch_dir / "0001-change.patch").write_bytes(patch)
            first = strict_module.apply(
                base / "aosp", base / "patches", "android-14.0.0_r45", True
            )
            self.assertEqual(first["patches"][0]["action"], "applied")
            self.assertEqual(
                self.git(project, "log", "-1", "--format=%G?").decode().strip(),
                "N",
            )
            self.assertEqual(
                self.git(project, "log", "-1", "--format=%at").decode().strip(),
                self.git(project, "log", "-1", "--format=%ct").decode().strip(),
            )
            second = strict_module.apply(
                base / "aosp", base / "patches", "android-14.0.0_r45", True
            )
            self.assertEqual(second["patches"][0]["action"], "already_applied")


class OutputAuditTests(unittest.TestCase):
    def create_product(self, root: Path) -> Path:
        product = root / "product"
        for relative in (
            "root/init",
            "root/system/bin/app_process64",
            "root/system/etc/apns-conf.xml",
            "root/vendor/bin/aif-carrier-setup",
            "root/vendor/bin/hw/libcuttlefish-rild",
            "root/vendor/lib64/libril-modem-lib.so",
            "root/vendor/bin/hw/aif-modem-simulator",
            "root/vendor/bin/hw/android.hardware.sensors-service",
            "root/vendor/bin/hw/android.hardware.camera.provider.aif",
            "root/vendor/lib64/hw/gralloc.redroid.so",
            "root/vendor/apex/com.android.hardware.gnss.apex",
            "root/vendor/etc/aif/gnss_route.csv",
            "root/vendor/bin/hw/android.hardware.environment-service.aif",
            "root/vendor/etc/init/aif-environment-service.rc",
            "root/vendor/etc/vintf/manifest/aif-environment-service.xml",
            "root/vendor/bin/hw/android.hardware.power-service.aif",
            "root/vendor/etc/init/aif-power-service.rc",
            "root/vendor/etc/vintf/manifest/aif-power-service.xml",
            "root/vendor/etc/aif/power_thermal.conf",
            "root/vendor/etc/selinux/vendor_property_contexts",
            "root/vendor/etc/init/aif_modem_simulator.rc",
            "root/vendor/etc/init/aif-sensors-service.rc",
            "root/vendor/etc/vintf/manifest/aif-sensors-service.xml",
            "root/vendor/etc/vintf/manifest/android.hardware.camera.provider.aif.xml",
            "root/vendor/etc/permissions/aif-camera-feature-permission.xml",
            "root/vendor/etc/media_profiles_V1_0.xml",
            "root/vendor/etc/permissions/aif-unavailable-features.xml",
        ):
            path = product / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("fixture\n")
        (
            product / "root/vendor/etc/selinux/vendor_property_contexts"
        ).write_text(
            "persist.vendor.aif.power.scenario "
            "u:object_r:vendor_aif_power_prop:s0 exact string\n"
        )
        (
            product / "root/vendor/etc/vintf/manifest/aif-power-service.xml"
        ).write_text(
            """<manifest version="1.0" type="device">
  <hal format="aidl"><name>android.hardware.power</name><version>5</version><fqname>IPower/default</fqname></hal>
</manifest>\n"""
        )
        (
            product
            / "root/vendor/etc/vintf/manifest/aif-environment-service.xml"
        ).write_text(
            """<manifest version="1.0" type="device">
  <hal format="aidl"><name>android.hardware.health</name><version>3</version><fqname>IHealth/default</fqname></hal>
  <hal format="aidl"><name>android.hardware.thermal</name><version>2</version><fqname>IThermal/default</fqname></hal>
</manifest>\n"""
        )
        (product / "root/vendor/lib64/libril-modem-lib.so").write_bytes(
            b"ELF fixture /data/vendor/aif/modem/aif_modem_identity.json\x00"
        )
        (product / "root/vendor/lib64/hw/gralloc.redroid.so").write_bytes(
            b"ELF fixture _Z20gralloc_lock_ycbcrv\x00"
        )
        (product / "system.img").write_bytes(b"system")
        (product / "vendor.img").write_bytes(b"vendor")
        return product

    def test_output_audit_separates_build_from_runtime(self):
        with tempfile.TemporaryDirectory() as directory:
            product = self.create_product(Path(directory))
            report = audit_module.audit(product, ROOT / "build_contract.json")
            self.assertEqual(report["overall"]["result"], "Passed")
            self.assertEqual(report["runtime"]["result"], "NotRun")
            self.assertEqual(report["g11"]["runtime_result"], "NotRun")
            self.assertEqual(report["g10"]["runtime_result"], "NotRun")
            self.assertEqual(report["g14"]["build_shape_result"], "Passed")
            self.assertEqual(report["g14"]["runtime_result"], "NotRun")
            self.assertTrue(report["power_property_context_present"])
            self.assertTrue(report["environment_vintf"]["single_owner"])
            self.assertTrue(report["power_vintf"]["single_owner"])
            self.assertFalse(report["g10"]["hardware_backed_claimed"])
            self.assertTrue(report["gralloc_ycbcr"]["lock_ycbcr_symbol_present"])
            self.assertEqual(
                report["gralloc_ycbcr"]["runtime_allocator_result"], "NotRun"
            )
            self.assertTrue(
                report["modem_identity_reader"]["canonical_path_present"]
            )
            self.assertTrue(
                report["modem_identity_reader"]["upstream_literal_imei_absent"]
            )
            self.assertEqual(
                report["rootfs"]["kind"],
                "composite_system_vendor_ext4_extraction",
            )

    def test_property_identity_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            product = self.create_product(Path(directory))
            prop = product / "root/vendor/build.prop"
            prop.parent.mkdir(parents=True, exist_ok=True)
            prop.write_text("gsm.imei=123456789012345\n")
            report = audit_module.audit(product, ROOT / "build_contract.json")
            self.assertEqual(report["overall"]["result"], "Failed")
            self.assertTrue(report["forbidden_identity_properties"])

    def test_upstream_literal_imei_or_missing_reader_path_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            product = self.create_product(Path(directory))
            radio_modem_library = product / "root/vendor/lib64/libril-modem-lib.so"
            radio_modem_library.write_bytes(b"ELF fixture 867400022047199\x00")
            report = audit_module.audit(product, ROOT / "build_contract.json")
            self.assertEqual(report["overall"]["result"], "Failed")
            self.assertFalse(
                report["modem_identity_reader"]["canonical_path_present"]
            )
            self.assertFalse(
                report["modem_identity_reader"]["upstream_literal_imei_absent"]
            )

    def test_missing_gralloc_ycbcr_symbol_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            product = self.create_product(Path(directory))
            gralloc = product / "root/vendor/lib64/hw/gralloc.redroid.so"
            gralloc.write_bytes(b"ELF fixture without required export\x00")
            report = audit_module.audit(product, ROOT / "build_contract.json")
            self.assertEqual(report["overall"]["result"], "Failed")
            self.assertFalse(report["gralloc_ycbcr"]["lock_ycbcr_symbol_present"])
            self.assertEqual(report["g10"]["build_shape_result"], "Failed")

    def test_legacy_environment_owner_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            product = self.create_product(Path(directory))
            legacy = (
                product
                / "root/vendor/bin/hw/android.hardware.health-service.example"
            )
            legacy.write_text("legacy\n")
            report = audit_module.audit(product, ROOT / "build_contract.json")
            self.assertEqual(report["overall"]["result"], "Failed")
            self.assertEqual(
                report["rootfs"]["present_forbidden_environment_paths"],
                ["vendor/bin/hw/android.hardware.health-service.example"],
            )

    def test_unknown_second_environment_vintf_owner_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            product = self.create_product(Path(directory))
            second_owner = product / "root/vendor/etc/vintf/manifest/other-health.xml"
            second_owner.write_text(
                """<manifest version="1.0" type="device">
  <hal format="aidl"><name>android.hardware.health</name><version>3</version><fqname>IHealth/default</fqname></hal>
</manifest>\n"""
            )
            report = audit_module.audit(product, ROOT / "build_contract.json")
            self.assertEqual(report["overall"]["result"], "Failed")
            self.assertFalse(report["environment_vintf"]["single_owner"])
            self.assertEqual(len(report["environment_vintf"]["owners"]), 3)

    def test_example_or_second_power_owner_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            product = self.create_product(Path(directory))
            legacy = (
                product
                / "root/vendor/bin/hw/android.hardware.power-service.example"
            )
            legacy.write_text("legacy\n")
            second_owner = product / "root/vendor/etc/vintf/manifest/other-power.xml"
            second_owner.write_text(
                """<manifest version="1.0" type="device">
  <hal format="aidl"><name>android.hardware.power</name><version>5</version><fqname>IPower/default</fqname></hal>
</manifest>\n"""
            )
            report = audit_module.audit(product, ROOT / "build_contract.json")
            self.assertEqual(report["overall"]["result"], "Failed")
            self.assertFalse(report["power_vintf"]["single_owner"])
            self.assertEqual(len(report["power_vintf"]["owners"]), 2)
            self.assertIn(
                "vendor/bin/hw/android.hardware.power-service.example",
                report["rootfs"]["present_forbidden_environment_paths"],
            )


class RootfsPackagingTests(unittest.TestCase):
    def test_packaging_refuses_non_root_metadata_extraction(self):
        with mock.patch.object(rootfs_module.os, "geteuid", return_value=1000):
            with self.assertRaisesRegex(PermissionError, "numeric ext4 ownership"):
                rootfs_module.package(Path("product"), Path("work"), Path("rootfs.tar"))

    def test_composition_replaces_vendor_mountpoint_with_extracted_partition(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            system = base / "system"
            vendor = base / "vendor-partition"
            rootfs = base / "rootfs"
            (system / "system/bin").mkdir(parents=True)
            (system / "init").symlink_to("/system/bin/init")
            (system / "system/bin/app_process64").write_text("app_process\n")
            (system / "vendor").symlink_to("/system/vendor")
            (vendor / "bin/hw").mkdir(parents=True)
            (vendor / "bin/hw/libcuttlefish-rild").write_text("rild\n")
            (vendor / "bin/hw/aif-modem-simulator").write_text("modem\n")

            rootfs_module.compose_extracted_trees(system, vendor, rootfs)

            self.assertFalse(system.exists())
            self.assertFalse(vendor.exists())
            self.assertTrue((rootfs / "system/bin/app_process64").is_file())
            self.assertTrue((rootfs / "vendor/bin/hw/libcuttlefish-rild").is_file())
            self.assertFalse((rootfs / "vendor").is_symlink())
            self.assertTrue((rootfs / "init").is_symlink())
            self.assertEqual(os.readlink(rootfs / "init"), "/system/bin/init")

    def test_composition_rejects_untrusted_init_symlink_target(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            system = base / "system"
            vendor = base / "vendor-partition"
            rootfs = base / "rootfs"
            system.mkdir()
            vendor.mkdir()
            (system / "init").symlink_to("/data/local/tmp/init")
            with self.assertRaisesRegex(ValueError, "unsafe target"):
                rootfs_module.compose_extracted_trees(system, vendor, rootfs)


if __name__ == "__main__":
    unittest.main()
