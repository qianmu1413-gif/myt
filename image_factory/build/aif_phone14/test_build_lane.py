from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import xml.etree.ElementTree as ET
import zipfile
from unittest import mock
from pathlib import Path

from compile_instance import CANONICAL_CONTRACT_SHA256, compile_instance
from audit_carrier_sources import audit as audit_carrier_sources
from collect_cnb_build_outputs import elf_architecture, package_build
from identity_collision_index import IdentityCollisionError, reserve
from patch_cuttlefish_modem import (
    MARKER,
    NVRAM_MARKER,
    SIM_MARKER,
    apply as apply_modem_patch,
    apply_pair,
    apply_nvram as apply_nvram_patch,
    apply_sim as apply_sim_patch,
    patched_nvram_source,
    patched_sim_source,
    patched_source,
)
from preflight import evaluate
from render_modem_identity import (
    _msisdn_record,
    _set_mnc_length,
    _spn_record,
    _swap_bcd,
    render,
)
from scan_target_files_keys import scan as scan_target_files_keys
from seal_candidate import seal as seal_candidate
from stage_device_tree import stage, tree_digest
from verify_oci_registry import RegistryVerificationError, verify_registry_artifact


ROOT = Path(__file__).resolve().parent
CONTRACT = json.loads((ROOT / "build_contract.json").read_text(encoding="utf-8"))
SOURCE = ROOT / "device_tree" / "device" / "aif" / "aif_phone14"
HARD_CODED_IMEI_LINE = (
    '  const std::string identityGsmImei = "' + "8" * 14 + "0" + '";\n'
)


class PreflightTests(unittest.TestCase):
    def test_synthetic_builder_passes(self):
        facts = {
            "system": "Linux",
            "machine": "x86_64",
            "ram_bytes": 64 * 1024**3,
            "free_disk_bytes": 400 * 1024**3,
            "tools": {name: f"/usr/bin/{name}" for name in CONTRACT["builder"]["required_tools"]},
        }
        self.assertEqual(evaluate("builder", facts, CONTRACT)["overall"]["result"], "Passed")

    def test_macos_builder_fails_honestly(self):
        facts = {
            "system": "Darwin",
            "machine": "arm64",
            "ram_bytes": 8 * 1024**3,
            "free_disk_bytes": 13 * 1024**3,
            "tools": {},
        }
        report = evaluate("builder", facts, CONTRACT)
        self.assertEqual(report["overall"]["result"], "Failed")
        self.assertIn("host.os", report["overall"]["failed_checks"])

    def test_synthetic_arm64_kvm_runtime_passes(self):
        facts = {
            "system": "Linux",
            "machine": "aarch64",
            "kvm": {"exists": True, "read_write": True},
            "render_nodes": ["/dev/dri/renderD128"],
            "tools": {"adb": "/usr/bin/adb", "cvd": "/usr/bin/cvd", "launch_cvd": None},
        }
        self.assertEqual(evaluate("runtime", facts, CONTRACT)["overall"]["result"], "Passed")


class RegistryReadbackTests(unittest.TestCase):
    def setUp(self):
        self.labels = {
            "org.opencontainers.image.revision": "b" * 40,
            "com.imagefactory.source-seal": "c" * 64,
        }
        self.config_payload = json.dumps(
            {
                "os": "linux",
                "architecture": "arm64",
                "config": {"Labels": dict(self.labels)},
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        self.config_digest = "sha256:" + hashlib.sha256(
            self.config_payload
        ).hexdigest()
        self.manifest_payload = json.dumps(
            {
                "schemaVersion": 2,
                "config": {"digest": self.config_digest},
                "layers": [],
            },
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        self.digest = "sha256:" + hashlib.sha256(self.manifest_payload).hexdigest()
        self.identity = "registry.example/aif/phone@" + self.digest

    def manifest_loader(self, host, repository, digest):
        self.assertEqual((host, repository, digest), (
            "registry.example", "aif/phone", self.digest
        ))
        return self.manifest_payload, {"Docker-Content-Digest": self.digest}

    def blob_loader(self, host, repository, digest):
        self.assertEqual((host, repository, digest), (
            "registry.example", "aif/phone", self.config_digest
        ))
        return self.config_payload

    def test_live_manifest_config_and_labels_are_bound(self):
        report = verify_registry_artifact(
            self.identity,
            self.labels,
            manifest_loader=self.manifest_loader,
            blob_loader=self.blob_loader,
        )
        self.assertEqual(report["result"], "Passed")
        self.assertEqual(report["manifest_digest"], self.digest)

    def test_label_or_manifest_digest_drift_fails(self):
        with self.assertRaisesRegex(RegistryVerificationError, "label mismatch"):
            verify_registry_artifact(
                self.identity,
                {**self.labels, "com.imagefactory.source-seal": "e" * 64},
                manifest_loader=self.manifest_loader,
                blob_loader=self.blob_loader,
            )

        def wrong_digest_loader(host, repository, digest):
            manifest, _ = self.manifest_loader(host, repository, digest)
            return manifest, {"Docker-Content-Digest": "sha256:" + "f" * 64}

        with self.assertRaisesRegex(RegistryVerificationError, "manifest header digest"):
            verify_registry_artifact(
                self.identity,
                self.labels,
                manifest_loader=wrong_digest_loader,
                blob_loader=self.blob_loader,
            )

    def test_manifest_body_tamper_fails_even_when_header_is_unchanged(self):
        def tampered_loader(host, repository, digest):
            manifest, headers = self.manifest_loader(host, repository, digest)
            return manifest + b"\n", headers

        with self.assertRaisesRegex(RegistryVerificationError, "manifest body digest"):
            verify_registry_artifact(
                self.identity,
                self.labels,
                manifest_loader=tampered_loader,
                blob_loader=self.blob_loader,
            )

    def test_config_body_tamper_fails_before_config_is_parsed(self):
        def tampered_loader(host, repository, digest):
            config = self.blob_loader(host, repository, digest)
            return config + b"\n"

        with self.assertRaisesRegex(RegistryVerificationError, "config body digest"):
            verify_registry_artifact(
                self.identity,
                self.labels,
                manifest_loader=self.manifest_loader,
                blob_loader=tampered_loader,
            )


class CnbBuildOutputTests(unittest.TestCase):
    def test_canonical_partition_model_does_not_fake_runtime_outputs(self):
        self.assertNotIn("dtbo.img", CONTRACT["required_outputs"])
        self.assertNotIn("metadata.img", CONTRACT["required_outputs"])
        self.assertEqual(
            CONTRACT["partition_model"]["dtb"]["mode"], "embedded_in_boot"
        )
        self.assertEqual(
            CONTRACT["partition_model"]["metadata"]["mode"],
            "runtime_generated_per_instance",
        )
        self.assertEqual(
            CONTRACT["partition_model"]["dtbo"]["result"], "NotApplicable"
        )

    @staticmethod
    def _arm64_elf() -> bytes:
        data = bytearray(64)
        data[:4] = b"\x7fELF"
        data[4] = 2
        data[5] = 1
        data[18:20] = (183).to_bytes(2, "little")
        return bytes(data)

    def _fixture(self, root: Path, *, missing_image: bool = False):
        contract = {
            "contract_id": "fixture",
            "target": {"product": "aif_phone14", "variant": "user"},
            "required_outputs": ["boot.img", "userdata.img"],
            "required_runtime_paths": ["bootloader"],
        }
        contract_path = root / "contract.json"
        contract_path.write_text(json.dumps(contract), encoding="utf-8")
        product_out = root / "product"
        product_out.mkdir()
        (product_out / "boot.img").write_bytes(b"boot")
        if not missing_image:
            (product_out / "userdata.img").write_bytes(b"userdata")
        (product_out / "bootloader").write_bytes(b"bootloader")
        dist = root / "dist"
        dist.mkdir()
        (dist / "aif-target_files-fixture.zip").write_bytes(b"target files")
        with tarfile.open(dist / "cvd-host_package.tar.gz", "w:gz") as archive:
            info = tarfile.TarInfo("bin/launch_cvd")
            payload = self._arm64_elf()
            info.size = len(payload)
            archive.addfile(info, io.BytesIO(payload))
        evidence = root / "evidence"
        evidence.mkdir()
        for name in (
            "repo_manifest.xml",
            "builder_preflight.json",
            "device_tree_stage.json",
            "modem_source_patch.json",
            "carrier_source_audit.json",
            "build_metadata.json",
        ):
            (evidence / name).write_text(name, encoding="utf-8")
        return contract_path, product_out, dist, evidence

    def test_elf_architecture_reads_aarch64(self):
        self.assertEqual(elf_architecture(self._arm64_elf()), "aarch64")

    def test_complete_bringup_package_is_hashed_but_never_promoted(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            contract, product_out, dist, evidence = self._fixture(root)
            report = package_build(
                contract_path=contract,
                product_out=product_out,
                dist_dir=dist,
                evidence_dir=evidence,
                output_dir=root / "release",
                build_id="build-1",
                source_commit="abc",
                repository="example/repo",
            )
            self.assertEqual(report["overall"], {"result": "Passed", "status": "Confirmed"})
            self.assertEqual(report["host_package_architecture"]["architectures"], ["aarch64"])
            self.assertFalse(report["promotion_eligible"])
            self.assertTrue((root / "release" / "AIF_BRINGUP_MANIFEST.json").is_file())

    def test_missing_partition_is_reported_without_false_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            contract, product_out, dist, evidence = self._fixture(root, missing_image=True)
            report = package_build(
                contract_path=contract,
                product_out=product_out,
                dist_dir=dist,
                evidence_dir=evidence,
                output_dir=root / "release",
                build_id="build-2",
                source_commit="abc",
                repository="example/repo",
            )
            self.assertEqual(report["overall"]["result"], "Failed")
            self.assertEqual(report["missing_outputs"], ["userdata.img"])


class DeviceTreeStageTests(unittest.TestCase):
    def _aosp_root(self, base: Path) -> Path:
        root = base / "aosp"
        (root / ".repo").mkdir(parents=True)
        (root / "build").mkdir()
        (root / "build" / "envsetup.sh").write_text("#!/bin/sh\n", encoding="utf-8")
        base_product = root / "device" / "google" / "cuttlefish" / "vsoc_arm64_only" / "phone"
        base_product.mkdir(parents=True)
        (base_product / "aosp_cf.mk").write_text("# fixture\n", encoding="utf-8")
        return root

    def test_check_is_non_mutating_and_stage_is_reproducible(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._aosp_root(Path(directory))
            check = stage(root, SOURCE, execute=False)
            self.assertEqual(check["action"], "would_stage")
            self.assertFalse((root / "device" / "aif" / "aif_phone14").exists())
            first = stage(root, SOURCE, execute=True)
            second = stage(root, SOURCE, execute=True)
            self.assertEqual(first["action"], "staged")
            self.assertEqual(second["action"], "already_identical")
            self.assertEqual(first["source_sha256"], second["destination_sha256"])

    def test_nonidentical_destination_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._aosp_root(Path(directory))
            destination = root / "device" / "aif" / "aif_phone14"
            destination.mkdir(parents=True)
            (destination / "user-file.txt").write_text("keep\n", encoding="utf-8")
            report = stage(root, SOURCE, execute=True)
            self.assertEqual(report["overall"]["result"], "Failed")
            self.assertEqual(report["action"], "refuse_overwrite_nonidentical_tree")
            self.assertTrue((destination / "user-file.txt").is_file())

    def test_copy_failure_leaves_no_partial_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._aosp_root(Path(directory))
            destination = root / "device" / "aif" / "aif_phone14"
            with mock.patch(
                "stage_device_tree.shutil.copytree", side_effect=OSError("synthetic failure")
            ):
                with self.assertRaisesRegex(OSError, "synthetic failure"):
                    stage(root, SOURCE, execute=True)
            self.assertFalse(destination.exists())
            self.assertEqual(
                list(destination.parent.glob(".aif_phone14-stage.*")), []
            )

    def test_identical_legacy_directory_is_atomically_migrated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._aosp_root(Path(directory))
            legacy = root / "device" / "aif" / "phone14"
            shutil.copytree(SOURCE, legacy)
            report = stage(root, SOURCE, execute=True)
            destination = root / "device" / "aif" / "aif_phone14"
            self.assertEqual(report["action"], "migrated_identical_legacy_tree")
            self.assertFalse(legacy.exists())
            self.assertEqual(tree_digest(destination), tree_digest(SOURCE))

    def test_nonidentical_legacy_directory_is_never_migrated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = self._aosp_root(Path(directory))
            legacy = root / "device" / "aif" / "phone14"
            legacy.mkdir(parents=True)
            (legacy / "user-file.txt").write_text("keep\n", encoding="utf-8")
            report = stage(root, SOURCE, execute=True)
            self.assertEqual(report["action"], "refuse_migrate_nonidentical_legacy_tree")
            self.assertTrue((legacy / "user-file.txt").is_file())
            self.assertFalse((root / "device" / "aif" / "aif_phone14").exists())


class InstanceCompilerTests(unittest.TestCase):
    def test_canonical_contract_is_immutable_and_cross_bound(self):
        contract_path = ROOT / "build_contract.json"
        self.assertEqual(
            hashlib.sha256(contract_path.read_bytes()).hexdigest(),
            CANONICAL_CONTRACT_SHA256,
        )
        with tempfile.TemporaryDirectory() as directory:
            modified = Path(directory) / "build_contract.json"
            contract = json.loads(contract_path.read_text())
            contract["runtime"]["launch"]["cpus"] = 8
            modified.write_text(json.dumps(contract))
            with self.assertRaisesRegex(ValueError, "reviewed immutable contract"):
                compile_instance(
                    ROOT.parents[1] / "profiles/aif_phone14.json",
                    ROOT.parents[1] / "profiles/aif_phone14_identity_recipe.json",
                    modified,
                    "ctf-001",
                    0,
                )

    def test_instance_input_is_byte_deterministic_for_same_inputs(self):
        profile = ROOT.parents[1] / "profiles" / "aif_phone14.json"
        recipe = ROOT.parents[1] / "profiles" / "aif_phone14_identity_recipe.json"
        first = compile_instance(profile, recipe, ROOT / "build_contract.json", "ctf-001", 0)
        second = compile_instance(profile, recipe, ROOT / "build_contract.json", "ctf-001", 0)
        self.assertEqual(first, second)
        self.assertFalse(first["safety"]["generated_msisdn_external_use_allowed"])
        self.assertEqual(first["validation"]["status"], "Unknown")

    def test_profile_recipe_mismatch_is_rejected(self):
        profile = ROOT.parents[1] / "profiles" / "aif_phone14.json"
        legacy_recipe = ROOT.parents[1] / "profiles" / "android14_ctf_identity_recipe.json"
        with self.assertRaisesRegex(ValueError, "profile_id"):
            compile_instance(profile, legacy_recipe, ROOT / "build_contract.json", "ctf-001", 0)

    def test_cli_writes_restricted_file_without_raw_stdout(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "deployment.json"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "compile_instance.py"),
                    "--instance-id",
                    "ctf-cli-001",
                    "--output",
                    str(output),
                ],
                check=True,
                capture_output=True,
                text=True,
            )
            deployment = json.loads(output.read_text(encoding="utf-8"))
            identity = deployment["instance"]["identity"]
            self.assertNotIn(identity["imei1"], completed.stdout)
            self.assertNotIn(identity["msisdn_national"], completed.stdout)
            self.assertEqual(os.stat(output).st_mode & 0o777, 0o600)
            receipt = json.loads(completed.stdout)
            self.assertFalse(receipt["raw_identifiers_emitted_to_stdout"])


class ModemIdentityTests(unittest.TestCase):
    def _deployment(self):
        profile = ROOT.parents[1] / "profiles" / "aif_phone14.json"
        recipe = ROOT.parents[1] / "profiles" / "aif_phone14_identity_recipe.json"
        return compile_instance(profile, recipe, ROOT / "build_contract.json", "ctf-001", 0)

    def _template(self, path: Path):
        path.write_text(
            """<IccProfile><MF path="3F00">
<EF name="EF_ICCID" id="2FE2"><SIMIO cmd="B0">144,0,00</SIMIO><CCID>0</CCID></EF>
<ADF name="USIM" path="7FFF"><EF name="EF_IMSI" id="6F07"><CIMI>0</CIMI></EF>
<EF name="EF_AD" id="6FAD"><SIMIO cmd="B0">144,0,00000003</SIMIO></EF>
<EF name="EF_MSISDN" id="6F40"><SIMIO cmd="B2">144,0,00</SIMIO></EF></ADF>
</MF></IccProfile>""",
            encoding="utf-8",
        )

    def test_bcd_encoders_are_expected_shape(self):
        self.assertEqual(_swap_bcd("12345"), "2143F5")
        self.assertEqual(len(_msisdn_record("10000000000")), 56)
        self.assertEqual(_set_mnc_length("144,0,00000003", 2), "144,0,00000002")
        self.assertEqual(_spn_record("CMCC"), "00434D4343" + "FF" * 12)

    def test_rendered_sim_profile_contains_factory_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            template = base / "template.xml"
            self._template(template)
            output = base / "out"
            deployment = self._deployment()
            report = render(deployment, template, output)
            root = ET.parse(output / "iccprofile_for_sim0.xml").getroot()
            identity = deployment["instance"]["identity"]
            self.assertEqual(root.find(".//EF[@id='2FE2']/CCID").text, identity["iccid"])
            self.assertEqual(root.find(".//EF[@id='6F07']/CIMI").text, identity["imsi"])
            self.assertEqual(
                root.find(".//EF[@id='6FAD']/SIMIO[@cmd='B0']").text,
                "144,0,00000002",
            )
            self.assertEqual(
                root.find(".//EF[@id='6F46']/SIMIO[@cmd='B0']").text,
                "144,0,00434D4343" + "FF" * 12,
            )
            modem_identity = json.loads((output / "aif_modem_identity.json").read_text())
            self.assertEqual(modem_identity["sim"]["mnc_length"], 2)
            self.assertEqual(modem_identity["sim"]["sim_spn"], "CMCC")
            self.assertEqual(report["runtime_integration"], {"result": "NotRun", "status": "Unknown"})
            self.assertEqual(os.stat(output).st_mode & 0o777, 0o700)
            for path in output.iterdir():
                self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)

    def test_invalid_sim_template_leaves_no_partial_output(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            template = base / "invalid.xml"
            template.write_text("<not-an-icc-profile />\n", encoding="utf-8")
            output = base / "out"
            with self.assertRaisesRegex(ValueError, "IccProfile"):
                render(self._deployment(), template, output)
            self.assertFalse(output.exists())

    def test_modem_source_patch_is_idempotent_and_removes_hardcoded_imei(self):
        fixture = (
            '#include "host/commands/modem_simulator/misc_service.h"\n'
            "namespace cuttlefish {\n"
            "void F() {\n"
            + HARD_CODED_IMEI_LINE
            + "}\n} // namespace cuttlefish\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "misc_service.cpp"
            path.write_text(fixture, encoding="utf-8")
            check = apply_modem_patch(path, execute=False)
            self.assertEqual(check["action"], "would_patch")
            first = apply_modem_patch(path, execute=True)
            second = apply_modem_patch(path, execute=True)
            patched = path.read_text(encoding="utf-8")
            self.assertEqual(first["action"], "patched")
            self.assertEqual(second["action"], "already_patched")
            self.assertIn(MARKER, patched)
            self.assertNotIn(HARD_CODED_IMEI_LINE, patched)

    def test_sim_source_patch_prefers_required_external_profile(self):
        fixture = """#include "host/commands/modem_simulator/sim_service.h"
  auto icc_profile_path = cuttlefish::modem::DeviceConfig::PerInstancePath(
      icc_profile_name.c_str());
  std::string file = icc_profile_path;
  if (!cuttlefish::FileExists(icc_profile_path) ||
      !cuttlefish::FileHasContent(icc_profile_path.c_str())) {
    fallback();
  }
"""
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sim_service.cpp"
            path.write_text(fixture, encoding="utf-8")
            first = apply_sim_patch(path, execute=True)
            second = apply_sim_patch(path, execute=True)
            patched = path.read_text(encoding="utf-8")
            self.assertEqual(first["action"], "patched")
            self.assertEqual(second["action"], "already_patched")
            self.assertIn(SIM_MARKER, patched)
            self.assertIn("AIF_ICC_PROFILE_DIR", patched)
            self.assertIn("SIM_STATUS_ABSENT", patched)

    def test_pair_validation_never_partially_patches_on_source_drift(self):
        misc_fixture = (
            '#include "host/commands/modem_simulator/misc_service.h"\n'
            "namespace cuttlefish {\nvoid F() {\n"
            + HARD_CODED_IMEI_LINE
            + "}\n}\n"
        )
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            misc_path = base / "misc_service.cpp"
            sim_path = base / "sim_service.cpp"
            misc_path.write_text(misc_fixture, encoding="utf-8")
            sim_path.write_text("source drift\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "anchor"):
                apply_pair(misc_path, sim_path, execute=True)
            self.assertEqual(misc_path.read_text(encoding="utf-8"), misc_fixture)

    def test_marker_only_sources_are_rejected(self):
        cases = (
            (patched_source, MARKER),
            (patched_sim_source, SIM_MARKER),
            (patched_nvram_source, NVRAM_MARKER),
        )
        for patcher, marker in cases:
            with self.subTest(marker=marker):
                with self.assertRaisesRegex(ValueError, "complete pinned patch"):
                    patcher(marker + "\n")

    def test_nvram_source_patch_requires_external_state_without_fallback(self):
        fixture = '''#include "host/commands/modem_simulator/nvram_config.h"
NvramConfig* NvramConfig::BuildConfigImpl(size_t num_instances, int sim_type) {
  auto nvram_config_path =
      cuttlefish::modem::DeviceConfig::PerInstancePath("modem_nvram.json");
  auto ret = new NvramConfig(num_instances, sim_type);
    if (ret) {
    if (!cuttlefish::FileExists(nvram_config_path) ||
        !cuttlefish::FileHasContent(nvram_config_path.c_str())) {
      ret->InitDefaultNvramConfig();
    } else {
      auto loaded = ret->LoadFromFile(nvram_config_path.c_str());
      if (!loaded) {
        ret->InitDefaultNvramConfig();
      }
    }
  }
  return ret;
}
'''
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nvram_config.cpp"
            path.write_text(fixture, encoding="utf-8")
            first = apply_nvram_patch(path, execute=True)
            second = apply_nvram_patch(path, execute=True)
            patched = path.read_text(encoding="utf-8")
            self.assertEqual(first["action"], "patched")
            self.assertEqual(second["action"], "already_patched")
            self.assertIn(NVRAM_MARKER, patched)
            self.assertIn("AIF_MODEM_NVRAM_FILE", patched)
            self.assertIn("return nullptr", patched)
            self.assertIn("Required AIF modem NVRAM is invalid", patched)


class IdentityCollisionIndexTests(unittest.TestCase):
    def _deployment(self, instance_id: str):
        profile = ROOT.parents[1] / "profiles" / "aif_phone14.json"
        recipe = ROOT.parents[1] / "profiles" / "aif_phone14_identity_recipe.json"
        return compile_instance(profile, recipe, ROOT / "build_contract.json", instance_id, 0)

    def test_reservation_is_atomic_idempotent_and_raw_free(self):
        with tempfile.TemporaryDirectory() as directory:
            index = Path(directory) / "identity-index.json"
            deployment = self._deployment("ctf-001")
            first = reserve(deployment, index)
            second = reserve(deployment, index)
            stored = index.read_text(encoding="utf-8")
            self.assertEqual(first["action"], "reserved")
            self.assertEqual(second["action"], "already_reserved")
            self.assertNotIn(deployment["instance"]["identity"]["imei1"], stored)
            self.assertNotIn(deployment["instance"]["identity"]["msisdn_national"], stored)

    def test_cross_instance_collision_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            index = Path(directory) / "identity-index.json"
            first = self._deployment("ctf-001")
            second = self._deployment("ctf-002")
            second["instance"]["identity"] = first["instance"]["identity"]
            reserve(first, index)
            with self.assertRaises(IdentityCollisionError):
                reserve(second, index)


class CandidateSealingTests(unittest.TestCase):
    def test_support_archives_are_not_duplicated_as_partition_outputs(self):
        self.assertNotIn("target_files.zip", CONTRACT["required_outputs"])
        self.assertNotIn("cvd-host_package.tar.gz", CONTRACT["required_outputs"])
        self.assertIn("signed_target_files.zip", CONTRACT["required_support_outputs"])
        self.assertIn("cvd-host_package.tar.gz", CONTRACT["required_support_outputs"])

    def _target_files(
        self,
        path: Path,
        dirty: bool = False,
        product_out: Path | None = None,
        build_id: str = "synthetic-build",
    ):
        certificate = (
            "build/target/product/security/testkey" if dirty else "aif_release"
        )
        with zipfile.ZipFile(path, "w") as archive:
            if product_out is not None:
                for name in CONTRACT["required_outputs"]:
                    archive.write(product_out / name, "IMAGES/" + name)
            archive.writestr(
                "SYSTEM/build.prop",
                f"ro.build.tags=release-keys\nro.build.id={build_id}\n",
            )
            archive.writestr("META/misc_info.txt", "avb_enable=true\n")
            archive.writestr(
                "META/apkcerts.txt",
                f'name="Probe.apk" certificate="{certificate}" private_key="{certificate}"\n',
            )

    def _host_package(self, path: Path, machine: int = 183):
        header = bytearray(64)
        header[:4] = b"\x7fELF"
        header[4] = 2
        header[5] = 1
        header[18:20] = machine.to_bytes(2, "little")
        with tarfile.open(path, "w:gz") as archive:
            for name in ("bin/cvd", "bin/launch_cvd", "bin/stop_cvd", "bin/adb"):
                info = tarfile.TarInfo(name)
                info.size = len(header)
                archive.addfile(info, io.BytesIO(header))
            for index in range(8):
                payload = f"fixture-{index}".encode()
                info = tarfile.TarInfo(f"share/fixture-{index}.txt")
                info.size = len(payload)
                archive.addfile(info, io.BytesIO(payload))

    def _fixture(self, root: Path):
        product_out = root / "product"
        product_out.mkdir()
        artifacts = {}
        for name in CONTRACT["required_outputs"]:
            path = product_out / name
            path.write_bytes(("signed:" + name).encode())
            artifacts[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        bootloader = product_out / "bootloader"
        bootloader.mkdir()
        (bootloader / "u-boot.bin").write_bytes(b"synthetic-arm64-bootloader")
        target_files = root / "signed-target_files.zip"
        fixture_build_id = "synthetic-build"
        self._target_files(
            target_files, product_out=product_out, build_id=fixture_build_id
        )
        key_scan = scan_target_files_keys(target_files)
        key_scan_path = root / "key-scan.json"
        key_scan_path.write_text(json.dumps(key_scan), encoding="utf-8")
        signing_path = root / "signing.json"
        signing_path.write_text(
            json.dumps(
                {
                    "schema_version": "aif.release-signing-manifest/v1",
                    "profile": CONTRACT["signing"]["profile"],
                    "result": "Passed",
                    "status": "Confirmed",
                    "default_aosp_test_keys_absent": True,
                    "signed_target_files_sha256": hashlib.sha256(
                        target_files.read_bytes()
                    ).hexdigest(),
                    "public_certificates": [
                        {"key_id": "aif-release", "certificate_sha256": "c" * 64}
                    ],
                    "artifacts": artifacts,
                }
            ),
            encoding="utf-8",
        )
        staged_tree = root / "staged-device-tree"
        shutil.copytree(SOURCE, staged_tree)
        staged_digest = tree_digest(staged_tree)
        stage_path = root / "stage.json"
        stage_path.write_text(
            json.dumps(
                {
                    "schema_version": "aif.device-tree-stage/v1",
                    "mode": "stage",
                    "source": str(SOURCE),
                    "source_sha256": staged_digest,
                    "destination": str(staged_tree),
                    "destination_sha256": staged_digest,
                    "missing_requirements": [],
                    "action": "staged",
                    "overall": {"result": "Passed", "status": "Confirmed"},
                }
            ),
            encoding="utf-8",
        )
        modem_source_dir = root / "modem-source"
        modem_source_dir.mkdir()
        misc_original = (
            '#include "host/commands/modem_simulator/misc_service.h"\n'
            "namespace cuttlefish {\nvoid F() {\n"
            + HARD_CODED_IMEI_LINE
            + "}\n}\n"
        )
        sim_original = """#include "host/commands/modem_simulator/sim_service.h"
  auto icc_profile_path = cuttlefish::modem::DeviceConfig::PerInstancePath(
      icc_profile_name.c_str());
  std::string file = icc_profile_path;
  if (!cuttlefish::FileExists(icc_profile_path) ||
      !cuttlefish::FileHasContent(icc_profile_path.c_str())) {
    fallback();
  }
"""
        nvram_original = '''#include "host/commands/modem_simulator/nvram_config.h"
NvramConfig* F() {
    const auto nvram_config_path = ConfigFileLocation();
    if (!cuttlefish::FileExists(nvram_config_path) ||
        !cuttlefish::FileHasContent(nvram_config_path.c_str())) {
      return nullptr;
    }
      if (!loaded) {
        ret->InitDefaultNvramConfig();
      }
    return ret;
}
'''
        modem_sources = {
            "misc_service.cpp": (misc_original, patched_source(misc_original)[0]),
            "sim_service.cpp": (sim_original, patched_sim_source(sim_original)[0]),
            "nvram_config.cpp": (
                nvram_original,
                patched_nvram_source(nvram_original)[0],
            ),
        }
        modem_paths = {}
        patch_files = {}
        for name, (before, after) in modem_sources.items():
            path = modem_source_dir / name
            path.write_text(after, encoding="utf-8")
            modem_paths[name] = path
            patch_files[name] = {
                "action": "patched",
                "before_sha256": hashlib.sha256(before.encode()).hexdigest(),
                "after_sha256": hashlib.sha256(after.encode()).hexdigest(),
            }
        patch_path = root / "patch.json"
        patch_path.write_text(
            json.dumps(
                {
                    "schema_version": "aif.cuttlefish-modem-source-patch/v1",
                    "mode": "apply",
                    "files": patch_files,
                    "overall": {"result": "Passed", "status": "Confirmed"},
                }
            ),
            encoding="utf-8",
        )
        identity_recipe = root / "identity-recipe.json"
        identity_recipe.write_text(
            json.dumps(
                {
                    "operator": {
                        "plmn": "46000",
                        "mcc": "460",
                        "mnc": "00",
                        "spn": "China Mobile",
                        "spn_short": "CMCC",
                        "apn": "cmnet",
                    }
                }
            ),
            encoding="utf-8",
        )
        numeric_operator = root / "numeric_operator.xml"
        numeric_operator.write_text(
            '<resources><string-array><item numeric="46000">'
            "China Mobile=CMCC</item></string-array></resources>",
            encoding="utf-8",
        )
        apn_config = root / "apns-full-conf.xml"
        apn_config.write_text(
            '<apns><apn mcc="460" mnc="00" apn="cmnet" '
            'type="default,supl" /></apns>',
            encoding="utf-8",
        )
        product_makefile = root / "aosp_product.mk"
        product_makefile.write_text(
            "PRODUCT_COPY_FILES += device/sample/etc/apns-full-conf.xml:"
            "$(TARGET_COPY_OUT_PRODUCT)/etc/apns-conf.xml\n",
            encoding="utf-8",
        )
        carrier_path = root / "carrier-audit.json"
        carrier_path.write_text(
            json.dumps(
                audit_carrier_sources(
                    identity_recipe,
                    numeric_operator,
                    apn_config,
                    product_makefile,
                )
            ),
            encoding="utf-8",
        )
        host_path = root / "host.tar.gz"
        self._host_package(host_path)
        repo_path = root / "repo.xml"
        projects = "".join(
            '<project name="{name}" path="{path}" revision="{revision}" />'.format(
                name=item["name"], path=item["path"], revision="a" * 40
            )
            for item in CONTRACT["source"]["required_projects"]
        )
        repo_path.write_text("<manifest>" + projects + "</manifest>\n", encoding="utf-8")
        host_provenance = root / "host-package-provenance.json"
        host_provenance.write_text(
            json.dumps(
                {
                    "schema_version": "aif.host-package-provenance/v1",
                    "result": "Passed",
                    "status": "Confirmed",
                    "source_kind": "same_source_build",
                    "build_id": fixture_build_id,
                    "target_files_sha256": hashlib.sha256(
                        target_files.read_bytes()
                    ).hexdigest(),
                    "host_package_sha256": hashlib.sha256(
                        host_path.read_bytes()
                    ).hexdigest(),
                    "repo_manifest_sha256": hashlib.sha256(
                        repo_path.read_bytes()
                    ).hexdigest(),
                    "architecture": "arm64",
                }
            ),
            encoding="utf-8",
        )
        contract_path = root / "contract.json"
        contract_path.write_text(json.dumps(CONTRACT), encoding="utf-8")
        return {
            "contract": contract_path,
            "product_out": product_out,
            "repo_manifest": repo_path,
            "target_files": target_files,
            "host_package": host_path,
            "host_provenance": host_provenance,
            "signing": signing_path,
            "key_scan": key_scan_path,
            "stage": stage_path,
            "device_tree_source": SOURCE,
            "staged_device_tree": staged_tree,
            "patch": patch_path,
            "modem_misc_source": modem_paths["misc_service.cpp"],
            "modem_sim_source": modem_paths["sim_service.cpp"],
            "modem_nvram_source": modem_paths["nvram_config.cpp"],
            "carrier": carrier_path,
            "identity_recipe": identity_recipe,
            "numeric_operator": numeric_operator,
            "apn_config": apn_config,
            "product_makefile": product_makefile,
            "build_id": fixture_build_id,
        }

    def _seal(self, inputs):
        return seal_candidate(
            inputs["contract"],
            inputs["product_out"],
            inputs["repo_manifest"],
            inputs["target_files"],
            inputs["host_package"],
            inputs["host_provenance"],
            inputs["signing"],
            inputs["key_scan"],
            inputs["stage"],
            inputs["device_tree_source"],
            inputs["staged_device_tree"],
            inputs["patch"],
            inputs["modem_misc_source"],
            inputs["modem_sim_source"],
            inputs["modem_nvram_source"],
            inputs["carrier"],
            inputs["identity_recipe"],
            inputs["numeric_operator"],
            inputs["apn_config"],
            inputs["product_makefile"],
            inputs["build_id"],
        )

    def test_target_files_scanner_rejects_default_test_key(self):
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "target.zip"
            self._target_files(target, dirty=True)
            report = scan_target_files_keys(target)
            self.assertEqual(report["result"], "Failed")
            self.assertTrue(report["hits"])

    def test_signed_candidate_seals_but_runtime_gates_remain_not_run(self):
        with tempfile.TemporaryDirectory() as directory:
            inputs = self._fixture(Path(directory))
            report = self._seal(inputs)
            self.assertEqual(
                report["candidate_artifact"],
                {
                    "result": "Passed",
                    "status": "Confirmed",
                    "issues": [],
                    "assurance": "lineage_and_metadata_only",
                    "promotion_eligible": False,
                },
            )
            self.assertEqual(
                report["runtime_gates"]["result"], "NotRun"
            )
            self.assertEqual(report["runtime_gates"]["status"], "Unknown")

    def test_missing_partition_prevents_candidate_seal(self):
        with tempfile.TemporaryDirectory() as directory:
            inputs = self._fixture(Path(directory))
            (inputs["product_out"] / "vbmeta.img").unlink()
            report = self._seal(inputs)
            self.assertEqual(report["candidate_artifact"]["result"], "Failed")
            self.assertTrue(
                any("vbmeta.img" in issue for issue in report["candidate_artifact"]["issues"])
            )

    def test_forged_carrier_audit_prevents_candidate_seal(self):
        with tempfile.TemporaryDirectory() as directory:
            inputs = self._fixture(Path(directory))
            inputs["carrier"].write_text(
                json.dumps(
                    {
                        "schema_version": "aif.carrier-source-audit/v1",
                        "result": "Passed",
                        "status": "Confirmed",
                        "runtime_result": "NotRun",
                        "runtime_status": "Unknown",
                    }
                ),
                encoding="utf-8",
            )
            report = self._seal(inputs)
            self.assertEqual(report["candidate_artifact"]["result"], "Failed")
            self.assertTrue(
                any(
                    "independent recomputation" in issue
                    for issue in report["candidate_artifact"]["issues"]
                )
            )

    def test_source_or_image_provenance_drift_prevents_candidate_seal(self):
        mutators = {
            "repo_manifest": lambda inputs: inputs["repo_manifest"].write_text(
                "<manifest />\n", encoding="utf-8"
            ),
            "staged_tree": lambda inputs: (
                inputs["staged_device_tree"] / "aif_phone14.mk"
            ).write_text("drift\n", encoding="utf-8"),
            "modem_source": lambda inputs: inputs["modem_misc_source"].write_text(
                "// marker-only drift\n", encoding="utf-8"
            ),
            "target_files_image": lambda inputs: (
                inputs["product_out"] / "boot.img"
            ).write_bytes(b"changed-after-target-files"),
        }
        for name, mutate in mutators.items():
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                inputs = self._fixture(Path(directory))
                mutate(inputs)
                report = self._seal(inputs)
                self.assertEqual(report["candidate_artifact"]["result"], "Failed")

    def test_carrier_source_audit_binds_operator_and_default_apn(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            recipe = root / "recipe.json"
            recipe.write_text(
                json.dumps(
                    {
                        "operator": {
                            "plmn": "46000",
                            "mcc": "460",
                            "mnc": "00",
                            "spn": "China Mobile",
                            "spn_short": "CMCC",
                            "apn": "cmnet",
                        }
                    }
                ),
                encoding="utf-8",
            )
            numeric = root / "numeric.xml"
            numeric.write_text(
                '<resources><string-array><item numeric="46000">China Mobile=CMCC</item></string-array></resources>',
                encoding="utf-8",
            )
            apns = root / "apns.xml"
            apns.write_text(
                '<apns><apn mcc="460" mnc="00" apn="cmnet" type="default,supl" /></apns>',
                encoding="utf-8",
            )
            product_makefile = root / "aosp_product.mk"
            product_makefile.write_text(
                "PRODUCT_COPY_FILES += device/sample/etc/apns-full-conf.xml:"
                "$(TARGET_COPY_OUT_PRODUCT)/etc/apns-conf.xml\n",
                encoding="utf-8",
            )
            passed = audit_carrier_sources(recipe, numeric, apns, product_makefile)
            self.assertEqual(passed["result"], "Passed")
            apns.write_text('<apns />', encoding="utf-8")
            failed = audit_carrier_sources(recipe, numeric, apns, product_makefile)
            self.assertEqual(failed["result"], "Failed")
            apns.write_text(
                '<apns><apn mcc="460" mnc="00" apn="cmnet" type="default,supl" /></apns>',
                encoding="utf-8",
            )
            product_makefile.write_text("# missing APN copy mapping\n", encoding="utf-8")
            missing_copy = audit_carrier_sources(
                recipe, numeric, apns, product_makefile
            )
            self.assertFalse(
                missing_copy["checks"]["product_apn_copy_mapping_present"]
            )


if __name__ == "__main__":
    unittest.main()
