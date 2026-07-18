#!/usr/bin/env python3

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import tempfile
import unittest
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


class ContractTests(unittest.TestCase):
    def test_contract_is_validation_only_and_fully_pinned(self):
        contract = json.loads((ROOT / "build_contract.json").read_text())
        self.assertEqual(contract["source"]["revision"], "android-14.0.0_r45")
        self.assertEqual(len(contract["source"]["manifest_commit"]), 40)
        self.assertEqual(contract["target"]["variant"], "userdebug")
        self.assertFalse(contract["runtime"]["kvm_required"])
        self.assertIn("G7", contract["gates"]["ineligible"])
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

    def test_modem_transport_binds_loopback_only(self):
        source = (
            ROOT
            / "device_tree/device/aif/aif_phone14_redroid"
            / "aif_modem_simulator_main.cpp"
        ).read_text()
        self.assertIn("INADDR_LOOPBACK", source)
        self.assertNotIn("SocketLocalServer(port", source)

    def test_cnb_pipeline_keeps_build_and_runtime_assertions_separate(self):
        workflow = (PROJECT / ".cnb/aif_redroid_build.yml").read_text()
        self.assertIn("android-14.0.0_r45", workflow)
        self.assertIn("CONFIRMED-AIF-PHONE14-REDROID-R45", workflow)
        self.assertIn("aif-phone14-redroid-a14-r45", workflow)
        self.assertIn("package_rootfs.py", workflow)
        self.assertIn('--rootfs "${work}/rootfs"', workflow)
        self.assertIn('test "$(id -u)" -eq 0', workflow)
        self.assertIn('"runtime": {"result": "NotRun", "status": "Unknown"}', workflow)
        self.assertNotIn("xiaohongshu.apk", workflow.lower())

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

    def test_bounded_patch_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            self.source_tree(root)
            first = patch_module.apply(root, True)
            self.assertEqual(first["result"], "Passed")
            self.assertNotIn("android.hardware.ethernet.xml", (root / "device/redroid/redroid.mk").read_text())
            self.assertIn("ro.radio.noril=no", (root / "device/redroid/redroid.prop").read_text())
            second = patch_module.apply(root, True)
            self.assertTrue(all(item["action"] == "already_patched" for item in second["files"]))

    def test_mixed_no_ril_state_fails_closed(self):
        with self.assertRaises(ValueError):
            patch_module.patch_prop("ro.radio.noril=yes\nro.radio.noril=no\n")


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
            "root/vendor/bin/hw/libcuttlefish-rild",
            "root/vendor/bin/hw/aif-modem-simulator",
            "root/vendor/etc/init/aif_modem_simulator.rc",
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
            (system / "init").write_text("init\n")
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


if __name__ == "__main__":
    unittest.main()
