from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import unittest
from pathlib import Path

from image_factory.build.aif_phone14_redroid import audit_build_outputs as output_audit
from image_factory.build.aif_phone14_redroid import clean_stale_power_product_out as cleanup


class StalePowerProductOutCleanupTests(unittest.TestCase):
    def product_out(self, base: Path) -> Path:
        product_out = base / cleanup.EXPECTED_PRODUCT
        product_out.mkdir()
        return product_out

    def write(self, root: Path, relative: str, content: bytes) -> Path:
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_removes_only_allowlisted_regular_files_and_records_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            product_out = self.product_out(base)
            first_relative, second_relative = cleanup.ALLOWED_RELATIVE_PATHS[:2]
            first_bytes = b"legacy power binary\n"
            second_bytes = b"legacy init rc\n"
            first = self.write(product_out, first_relative, first_bytes)
            second = self.write(product_out, second_relative, second_bytes)
            unrelated = self.write(product_out, "vendor/bin/hw/keep-me", b"keep\n")
            evidence = base / "evidence" / "cleanup.json"

            report = cleanup.clean(product_out, evidence)

            self.assertFalse(first.exists())
            self.assertFalse(second.exists())
            self.assertEqual(unrelated.read_bytes(), b"keep\n")
            self.assertEqual(report["removed_count"], 2)
            self.assertEqual(
                report["absent_before_count"],
                len(cleanup.ALLOWED_RELATIVE_PATHS) - 2,
            )
            self.assertEqual(json.loads(evidence.read_text()), report)
            indexed = {item["path"]: item for item in report["files"]}
            self.assertEqual(
                indexed[first_relative]["before"],
                {
                    "state": "present",
                    "type": "regular_file",
                    "size_bytes": len(first_bytes),
                    "sha256": hashlib.sha256(first_bytes).hexdigest(),
                },
            )
            self.assertEqual(indexed[first_relative]["after"]["state"], "absent")
            self.assertEqual(indexed[cleanup.ALLOWED_RELATIVE_PATHS[-1]]["action"], "absent_before")

            second_evidence = base / "evidence" / "cleanup-second.json"
            second_report = cleanup.clean(product_out, second_evidence)
            self.assertEqual(second_report["removed_count"], 0)
            self.assertEqual(
                second_report["absent_before_count"],
                len(cleanup.ALLOWED_RELATIVE_PATHS),
            )

    def test_allowlist_exactly_matches_the_post_build_forbidden_gate(self) -> None:
        contract = json.loads(
            (Path(cleanup.__file__).with_name("build_contract.json")).read_text()
        )
        contract_paths = tuple(
            contract["builder"]["incremental_cache"]
            ["stale_environment_output_cleanup"]["paths"]
        )
        workflow = (
            Path(cleanup.__file__).resolve().parents[3]
            / ".cnb/aif_redroid_build.yml"
        ).read_text()
        forbidden_start = workflow.index("for forbidden in \\")
        forbidden_end = workflow.index("; do", forbidden_start)
        forbidden_block = workflow[forbidden_start:forbidden_end]
        workflow_paths = tuple(
            re.findall(r"'\./([^']+)'", forbidden_block)
        )
        self.assertEqual(len(cleanup.ALLOWED_RELATIVE_PATHS), 11)
        self.assertEqual(
            cleanup.ALLOWED_RELATIVE_PATHS,
            output_audit.FORBIDDEN_ENVIRONMENT_ROOTFS,
        )
        self.assertEqual(cleanup.ALLOWED_RELATIVE_PATHS, contract_paths)
        self.assertEqual(cleanup.ALLOWED_RELATIVE_PATHS, workflow_paths)
        self.assertTrue(
            contract["builder"]["incremental_cache"]
            ["stale_environment_output_cleanup"]
            ["post_build_forbidden_gate_retained"]
        )

    def test_preflight_rejects_symlink_before_removing_any_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            product_out = self.product_out(base)
            valid = self.write(
                product_out, cleanup.ALLOWED_RELATIVE_PATHS[0], b"must remain\n"
            )
            outside = base / "outside"
            outside.write_text("outside\n")
            symlink = product_out / cleanup.ALLOWED_RELATIVE_PATHS[1]
            symlink.parent.mkdir(parents=True, exist_ok=True)
            symlink.symlink_to(outside)

            with self.assertRaisesRegex(ValueError, "symlink"):
                cleanup.clean(product_out, base / "evidence.json")

            self.assertEqual(valid.read_bytes(), b"must remain\n")
            self.assertEqual(outside.read_text(), "outside\n")
            self.assertTrue(symlink.is_symlink())

    def test_rejects_directory_and_fifo_targets(self) -> None:
        for kind in ("directory", "fifo"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                base = Path(directory)
                product_out = self.product_out(base)
                target = product_out / cleanup.ALLOWED_RELATIVE_PATHS[0]
                target.parent.mkdir(parents=True, exist_ok=True)
                if kind == "directory":
                    target.mkdir()
                else:
                    os.mkfifo(target)
                with self.assertRaisesRegex(ValueError, "non_regular"):
                    cleanup.clean(product_out, base / "evidence.json")

    def test_rejects_symlink_parent_escape_and_product_out_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            product_out = self.product_out(base)
            outside = base / "outside"
            (outside / "bin/hw").mkdir(parents=True)
            outside_file = outside / "bin/hw/android.hardware.power-service.example"
            outside_file.write_text("outside\n")
            (product_out / "vendor").symlink_to(outside)
            with self.assertRaisesRegex(ValueError, "symlink"):
                cleanup.clean(product_out, base / "evidence.json")
            self.assertEqual(outside_file.read_text(), "outside\n")

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            actual = base / "actual"
            actual.mkdir()
            linked = base / cleanup.EXPECTED_PRODUCT
            linked.symlink_to(actual, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "must not be a symlink"):
                cleanup.clean(linked, base / "evidence.json")

    def test_scope_and_evidence_overwrite_are_fail_closed(self) -> None:
        for value in (
            "../outside",
            "/vendor/bin/hw/android.hardware.power-service.example",
            "vendor/bin/hw/unlisted",
        ):
            with self.subTest(value=value), self.assertRaises(ValueError):
                cleanup.validate_relative_path(value)

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            product_out = self.product_out(base)
            target = self.write(
                product_out, cleanup.ALLOWED_RELATIVE_PATHS[0], b"must remain\n"
            )
            evidence = base / "evidence.json"
            evidence.write_text("existing\n")
            with self.assertRaises(FileExistsError):
                cleanup.clean(product_out, evidence)
            self.assertEqual(target.read_bytes(), b"must remain\n")
            self.assertEqual(evidence.read_text(), "existing\n")


if __name__ == "__main__":
    unittest.main(verbosity=2)
