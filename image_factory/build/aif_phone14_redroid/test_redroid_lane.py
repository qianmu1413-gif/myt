#!/usr/bin/env python3

from __future__ import annotations

import hashlib
import importlib.util
import json
import os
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
        self.assertEqual(contract["assertion"]["result"], "NotRun")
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
        self.assertEqual(
            file_contexts.strip(),
            "/vendor/bin/hw/android\\.hardware\\.camera\\.provider\\.aif "
            "u:object_r:hal_camera_default_exec:s0",
        )
        self.assertNotIn("permissive", file_contexts)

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
            digest = "sha256:" + "1" * 64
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
                    }
                )
            )
            def registry_verifier(identity, labels):
                self.assertEqual(identity, f"{repository}@{digest}")
                self.assertEqual(labels["com.imagefactory.source-seal"], "2" * 64)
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
            "m -j24 aif-carrier-setup aif-modem-simulator aif-sensors-service \\",
            workflow,
        )
        self.assertIn(
            "android.hardware.camera.provider.aif libcuttlefish-rild \\", workflow
        )
        self.assertIn("./vendor/etc/media_profiles_V1_0.xml", workflow)
        self.assertIn("./system/etc/apns-conf.xml", workflow)
        self.assertIn("vendor_sepolicy.cil vendor_file_contexts", workflow)
        self.assertIn("hal_camera_default_exec:s0", workflow)
        self.assertIn("selinux_component_outputs.sha256", workflow)
        self.assertIn("m -j24 systemimage vendorimage", workflow)
        self.assertIn("AIF_BUILD_SCOPE must be component or smoke", workflow)
        self.assertIn("/aif/locks/aif-phone14-redroid-r45", workflow)
        self.assertIn("AIF_RECOVER_TERMINATED_LOCK_OWNER", workflow)
        self.assertIn("AIF_LOCK_RECOVERY_STATUS_EVIDENCE_SHA256", workflow)
        self.assertIn("aif.redroid-terminated-lock-recovery/v1", workflow)
        self.assertIn("AIF_LEGACY_OUT_ADOPTION", workflow)
        self.assertIn("AIF_OUT_SEAL_UPGRADE_FROM_BUILD_ID", workflow)
        self.assertIn("AIF_OUT_SEAL_UPGRADE_STATUS_EVIDENCE_SHA256", workflow)
        self.assertNotIn("AIF_TERMINATED_LOCK_STATUS_EVIDENCE_SHA256", workflow)
        self.assertIn("aif.redroid-out-seal-upgrade/v1", workflow)
        self.assertNotIn("AIF_ALLOWED_PREVIOUS_OUT_SEAL", workflow)
        self.assertIn("cnb-c5g-1jtptjl4k", workflow)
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
        self.assertIn("aif.redroid-legacy-out-adoption/v1", workflow)
        self.assertNotIn("m -j24 droid", workflow)
        self.assertNotIn("AIF_PROMOTION_AUTHORIZATION", workflow)
        self.assertIn("readelf -h", workflow)
        self.assertIn("managed_source_seal.sha256", workflow)
        self.assertIn("G7_G12_CONTRACT_GATE.json", workflow)
        self.assertIn("data_service.cpp", workflow)
        self.assertIn("network_service.cpp", workflow)
        self.assertIn("reference-ril/reference-ril.c", workflow)
        self.assertIn("com.imagefactory.g12-runtime-result=NotRun", workflow)
        self.assertIn("com.imagefactory.g10-runtime-result=NotRun", workflow)
        self.assertIn("com.imagefactory.build-contract-sha256", workflow)
        self.assertIn("aif.redroid-registry-receipt/v2", workflow)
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

    def test_userdata_installer_is_fail_closed_and_preserves_radio_metadata(self):
        installer = (
            PROJECT / "image_factory/userdata/install_redroid_modem_inputs.sh"
        )
        subprocess.run(["bash", "-n", str(installer)], check=True)
        text = installer.read_text()
        self.assertIn('docker_bin" ps -a', text)
        self.assertIn('test ! -e "$target"', text)
        self.assertIn('chown 1001:1001 "$stage/$name"', text)
        self.assertIn('chmod 0600 "$stage/$name"', text)
        self.assertNotIn("docker volume create", text)

    def test_local_launcher_uses_digest_fresh_userdata_and_two_planes(self):
        launcher = PROJECT / "image_factory/runtime/run_aif_phone14_redroid.sh"
        subprocess.run(["bash", "-n", str(launcher)], check=True)
        text = launcher.read_text()
        self.assertIn("@sha256:[0-9a-f]{64}", text)
        self.assertIn("Refusing to reuse existing userdata volume", text)
        self.assertIn("--network bridge", text)
        self.assertIn('network connect "$carrier_network" "$instance"', text)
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
            second = patch_module.apply(root, True)
            self.assertTrue(all(item["action"] == "already_patched" for item in second["files"]))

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
            "root/vendor/bin/hw/aif-modem-simulator",
            "root/vendor/bin/hw/android.hardware.sensors-service",
            "root/vendor/bin/hw/android.hardware.camera.provider.aif",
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
            self.assertFalse(report["g10"]["hardware_backed_claimed"])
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
