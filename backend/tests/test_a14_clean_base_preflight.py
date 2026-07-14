import json
import hashlib
import subprocess
import sys
import tempfile
import unittest
from io import StringIO
from pathlib import Path
from unittest.mock import patch


PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from tools.a14_clean_base_preflight import (  # noqa: E402
    FULL_SOURCE_INPUT_IDS,
    REQUIRED_TOOLS,
    collect_tool_checks,
    load_requirements,
    main,
    preflight,
    run_tool_version,
    validate_requirements,
    version_output_matches,
)


def valid_requirements():
    return {
        "schema_version": 1,
        "android_version": 14,
        "build_modes": [
            {
                "id": "full_source",
                "status": "blocked",
                "definition": "Every component is source-built.",
                "allows_vendor_binary_blobs": False,
            },
            {
                "id": "audited_hybrid",
                "status": "blocked",
                "definition": "Authorized blobs remain inventoried.",
                "allows_vendor_binary_blobs": True,
            },
        ],
        "target": {"product": "myt_a14", "arch": "arm64"},
        "required_outputs": ["super.img", "boot.img", "init_boot.img", "vendor_boot.img", "vbmeta.img", "userdata.img"],
        "inputs": [
            {
                "id": input_id,
                "required_for": ["full_source"],
                "status": "verified",
                "evidence": (
                    {
                        "builder_image_digest": "sha256:" + "b" * 64,
                        "tools": {tool: {"expected_version": f"expected-{tool}"} for tool in REQUIRED_TOOLS},
                    }
                    if input_id == "reproducible_builder_toolchain_lock"
                    else {
                        "manifest_lock_path": "locks/manifest.lock",
                        "pinned_revision": "android-14.0.0_r1",
                    }
                    if input_id == "aosp14_manifest_and_revision_lock"
                    else f"evidence/{input_id}"
                ),
                "sha256": "a" * 64,
                "license_or_authority": "authorized for the A14 Clean Base build",
            }
            for input_id in sorted(FULL_SOURCE_INPUT_IDS)
        ],
    }


class A14CleanBasePreflightTests(unittest.TestCase):
    def write_requirements(self, value):
        temporary = tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False, encoding="utf-8")
        with temporary:
            json.dump(value, temporary)
        self.addCleanup(Path(temporary.name).unlink, missing_ok=True)
        return Path(temporary.name)

    def test_load_requirements_parses_minimal_contract(self):
        path = self.write_requirements(valid_requirements())

        requirements = load_requirements(path)

        self.assertEqual(requirements["android_version"], 14)
        self.assertEqual(requirements["target"]["arch"], "arm64")

    def test_validate_requirements_keeps_missing_full_source_input_as_failure(self):
        requirements = valid_requirements()
        radio_input = next(
            item
            for item in requirements["inputs"]
            if item["id"] == "radio_ril_sim_mobile_network_source_and_profile_contract"
        )
        radio_input["status"] = "missing"
        radio_input["evidence"] = None
        radio_input["sha256"] = None

        checks = validate_requirements(requirements, "full_source")
        radio_check = next(
            item
            for item in checks
            if item["name"].startswith("requirements.inputs[") and item["value"].get("id") == radio_input["id"]
        )
        fixed_id_check = next(
            item
            for item in checks
            if item["name"] == "requirements.required_input.radio_ril_sim_mobile_network_source_and_profile_contract"
        )

        self.assertFalse(radio_check["ok"])
        self.assertTrue(radio_check["required"])
        self.assertEqual(radio_check["value"]["status"], "missing")
        self.assertFalse(fixed_id_check["ok"])

    def test_verified_inputs_without_evidence_hash_or_authority_fail(self):
        requirements = valid_requirements()
        for item in requirements["inputs"]:
            item["evidence"] = None
            item["sha256"] = None
            item["license_or_authority"] = "missing: no authorization"

        checks = validate_requirements(requirements, "full_source")
        input_checks = [item for item in checks if item["name"].startswith("requirements.inputs[")]

        self.assertEqual(len(input_checks), len(FULL_SOURCE_INPUT_IDS))
        self.assertTrue(all(not item["ok"] and item["required"] for item in input_checks))
        self.assertTrue(all(item["value"]["verification_issues"] for item in input_checks))

    def test_verified_toolchain_requires_machine_readable_lock(self):
        requirements = valid_requirements()
        toolchain_input = next(
            item for item in requirements["inputs"] if item["id"] == "reproducible_builder_toolchain_lock"
        )
        toolchain_input["evidence"]["tools"].pop("ninja")

        checks = validate_requirements(requirements, "full_source")
        toolchain_check = next(
            item
            for item in checks
            if item["name"].startswith("requirements.inputs[")
            and item["value"].get("id") == "reproducible_builder_toolchain_lock"
        )

        self.assertFalse(toolchain_check["ok"])
        self.assertIn("tools.ninja.expected_version is required", toolchain_check["value"]["verification_issues"])

    def test_source_root_is_a_required_gate(self):
        requirements = valid_requirements()
        manifest_contents = b"manifest revision android-14.0.0_r1\n"
        manifest_input = next(
            item for item in requirements["inputs"] if item["id"] == "aosp14_manifest_and_revision_lock"
        )
        manifest_input["sha256"] = hashlib.sha256(manifest_contents).hexdigest()
        path = self.write_requirements(requirements)
        with patch("tools.a14_clean_base_preflight.collect_host_checks", return_value=[]):
            with patch("tools.a14_clean_base_preflight.collect_tool_checks", return_value=[]):
                missing_root = preflight(path)

        self.assertFalse(missing_root["ok"])
        self.assertIn("source_root.provided", missing_root["required_failures"])

        with tempfile.TemporaryDirectory() as directory:
            source_root = Path(directory)
            (source_root / ".repo").mkdir()
            (source_root / "build").mkdir()
            (source_root / "build" / "envsetup.sh").write_text("# test\n", encoding="utf-8")
            (source_root / "locks").mkdir()
            (source_root / "locks" / "manifest.lock").write_bytes(manifest_contents)
            with patch("tools.a14_clean_base_preflight.collect_host_checks", return_value=[]):
                with patch("tools.a14_clean_base_preflight.collect_tool_checks", return_value=[]):
                    with patch("tools.a14_clean_base_preflight.run_repo_manifest", return_value=(True, manifest_contents.decode("utf-8"))):
                        provided_root = preflight(path, source_root)

        self.assertTrue(provided_root["ok"])

    def test_manifest_lock_path_hash_and_revision_are_enforced(self):
        manifest_contents = b"manifest revision android-14.0.0_r1\n"
        with tempfile.TemporaryDirectory() as directory:
            source_root = Path(directory)
            (source_root / ".repo").mkdir()
            (source_root / "build").mkdir()
            (source_root / "build" / "envsetup.sh").write_text("# test\n", encoding="utf-8")
            (source_root / "locks").mkdir()
            (source_root / "locks" / "manifest.lock").write_bytes(manifest_contents)

            requirements = valid_requirements()
            manifest_input = next(
                item for item in requirements["inputs"] if item["id"] == "aosp14_manifest_and_revision_lock"
            )
            manifest_input["sha256"] = hashlib.sha256(manifest_contents).hexdigest()
            good_path = self.write_requirements(requirements)
            with patch("tools.a14_clean_base_preflight.collect_host_checks", return_value=[]):
                with patch("tools.a14_clean_base_preflight.collect_tool_checks", return_value=[]):
                    with patch("tools.a14_clean_base_preflight.run_repo_manifest", return_value=(True, manifest_contents.decode("utf-8"))):
                        self.assertTrue(preflight(good_path, source_root)["ok"])

            failures = {
                "sha256": ("sha256", "b" * 64, "aosp_manifest_lock.sha256"),
                "path": ("manifest_lock_path", "locks/missing.lock", "aosp_manifest_lock.path"),
                "revision": ("pinned_revision", "android-14.0.0_r2", "aosp_manifest_lock.pinned_revision"),
            }
            for _, (field, value, expected_failure) in failures.items():
                broken = valid_requirements()
                broken_manifest = next(
                    item for item in broken["inputs"] if item["id"] == "aosp14_manifest_and_revision_lock"
                )
                broken_manifest["sha256"] = hashlib.sha256(manifest_contents).hexdigest()
                if field == "sha256":
                    broken_manifest["sha256"] = value
                else:
                    broken_manifest["evidence"][field] = value
                broken_path = self.write_requirements(broken)
                with patch("tools.a14_clean_base_preflight.collect_host_checks", return_value=[]):
                    with patch("tools.a14_clean_base_preflight.collect_tool_checks", return_value=[]):
                        with patch("tools.a14_clean_base_preflight.run_repo_manifest", return_value=(True, manifest_contents.decode("utf-8"))):
                            result = preflight(broken_path, source_root)

                self.assertFalse(result["ok"])
                self.assertIn(expected_failure, result["required_failures"])

            with patch("tools.a14_clean_base_preflight.collect_host_checks", return_value=[]):
                with patch("tools.a14_clean_base_preflight.collect_tool_checks", return_value=[]):
                    with patch("tools.a14_clean_base_preflight.run_repo_manifest", return_value=(True, "different manifest\n")):
                        repo_mismatch = preflight(good_path, source_root)

            self.assertFalse(repo_mismatch["ok"])
            self.assertIn("aosp_manifest_lock.repo_manifest_sha256", repo_mismatch["required_failures"])

            r10_contents = b"manifest revision android-14.0.0_r10\n"
            (source_root / "locks" / "manifest.lock").write_bytes(r10_contents)
            r1_declared = valid_requirements()
            r1_manifest = next(
                item for item in r1_declared["inputs"] if item["id"] == "aosp14_manifest_and_revision_lock"
            )
            r1_manifest["sha256"] = hashlib.sha256(r10_contents).hexdigest()
            r1_path = self.write_requirements(r1_declared)
            with patch("tools.a14_clean_base_preflight.collect_host_checks", return_value=[]):
                with patch("tools.a14_clean_base_preflight.collect_tool_checks", return_value=[]):
                    with patch("tools.a14_clean_base_preflight.run_repo_manifest", return_value=(True, r10_contents.decode("utf-8"))):
                        r1_vs_r10 = preflight(r1_path, source_root)

            self.assertFalse(r1_vs_r10["ok"])
            self.assertIn("aosp_manifest_lock.pinned_revision", r1_vs_r10["required_failures"])
            self.assertIn("aosp_manifest_lock.repo_manifest_pinned_revision", r1_vs_r10["required_failures"])

    def test_verified_toolchain_compares_each_declared_version(self):
        toolchain_input = next(
            item for item in valid_requirements()["inputs"] if item["id"] == "reproducible_builder_toolchain_lock"
        )
        for spec in toolchain_input["evidence"]["tools"].values():
            spec["expected_version"] = "version-1"
        with patch("tools.a14_clean_base_preflight.shutil.which", return_value="/tools/fake"):
            with patch("tools.a14_clean_base_preflight.run_tool_version", return_value=(True, "tool version-1")) as run_version:
                checks = collect_tool_checks(toolchain_input)

        version_checks = [item for item in checks if item["name"].startswith("tool_version.")]
        self.assertEqual(len(version_checks), len(REQUIRED_TOOLS))
        self.assertTrue(all(item["ok"] for item in version_checks))
        self.assertEqual(run_version.call_count, len(REQUIRED_TOOLS))

    def test_java_version_output_may_be_on_stderr(self):
        completed = subprocess.CompletedProcess(["java", "--version"], 0, "", "openjdk 21.0.1")
        with patch("tools.a14_clean_base_preflight.subprocess.run", return_value=completed):
            ok, output = run_tool_version("java")

        self.assertTrue(ok)
        self.assertIn("openjdk 21.0.1", output)

    def test_tool_version_matching_uses_full_tokens(self):
        self.assertTrue(version_output_matches("21.0.1", "openjdk 21.0.1"))
        self.assertFalse(version_output_matches("21.0.1", "openjdk 21.0.10"))

    def test_missing_aosp_input_does_not_run_repo_manifest(self):
        path = PROJECT_ROOT / "configs" / "a14_clean_base_inputs.json"
        with patch("tools.a14_clean_base_preflight.collect_host_checks", return_value=[]):
            with patch("tools.a14_clean_base_preflight.collect_tool_checks", return_value=[]):
                with patch("tools.a14_clean_base_preflight.run_repo_manifest") as run_manifest:
                    preflight(path)

        run_manifest.assert_not_called()

    def test_repository_contract_accepts_mode_arrays_without_schema_failures(self):
        requirements = load_requirements(PROJECT_ROOT / "configs" / "a14_clean_base_inputs.json")

        checks = validate_requirements(requirements, "audited_hybrid")
        schema_failures = [
            item["name"]
            for item in checks
            if not item["ok"]
            and (
                item["name"] in {"requirements.schema_version", "requirements.android_version", "requirements.build_modes", "selected_build_mode"}
                or item["name"].startswith("requirements.inputs[") and "expects" in item["detail"]
            )
        ]

        self.assertEqual(schema_failures, [])
        mode_checks = [item for item in checks if item["name"].startswith("requirements.build_modes[")]
        self.assertEqual(len(mode_checks), 2)
        self.assertTrue(all(item["ok"] for item in mode_checks))

    def test_json_output_is_machine_readable(self):
        result = {"ok": False, "checks": [], "required_failures": ["host.linux"]}
        with patch("tools.a14_clean_base_preflight.preflight", return_value=result):
            with patch.object(
                sys,
                "argv",
                ["a14_clean_base_preflight.py", "--requirements", "contract.json", "--build-mode", "audited_hybrid", "--json"],
            ):
                with patch("sys.stdout", new_callable=StringIO) as stdout:
                    exit_code = main()

        self.assertEqual(exit_code, 1)
        self.assertEqual(json.loads(stdout.getvalue()), result)


if __name__ == "__main__":
    unittest.main()
