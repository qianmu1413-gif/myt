#!/usr/bin/env python3
"""Host-side source contract tests for the pinned ReDroid YUV gralloc patch."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import pathlib
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock


HERE = pathlib.Path(__file__).resolve().parent


def load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


patch_module = load(
    "aif_redroid_gralloc_ycbcr", HERE / "patch_redroid_gralloc_ycbcr.py"
)
cache_module = load("aif_redroid_cached_source", HERE / "prepare_cached_source.py")
CAMERA_SOURCE = (
    HERE
    / "device_tree/device/aif/aif_phone14_redroid/providers/camera/AifVirtualCamera.cpp"
)


def synthetic_gralloc_cpp() -> str:
    return (
        patch_module.ALLOC_DECLARATION_ANCHOR
        + patch_module.DECLARATION_ANCHOR
        + patch_module.VERSION_ANCHOR
        + patch_module.MODULE_ANCHOR
        + patch_module.BUFFER_FUNCTION_START
        + patch_module.BUFFER_FUNCTION_END
        + "{\n    return value + alignment;\n}\n\n"
        + "static int gralloc_alloc(alloc_device_t*, int, int, int, int, "
        + "buffer_handle_t*, int*)\n{\n    return 0;\n}\n\n"
        + patch_module.ALLOCATION_REGION_END
        + "        buffer_handle_t)\n{\n    return 0;\n}\n"
    )


def synthetic_mapper_cpp() -> str:
    return (
        patch_module.GENERIC_LOCK_ANCHOR
        + "\n"
        + patch_module.MAPPER_INSERT_ANCHOR
        + "\n{\n    return 0;\n}\n"
    )


def synthetic_private_handle() -> str:
    return (
        "struct private_handle_t {\n"
        + patch_module.HANDLE_FIELDS_ANCHOR
        + "#ifdef __cplusplus\n"
        + "    static inline int sNumInts() { return 8; }\n"
        + patch_module.HANDLE_VALIDATION_ANCHOR
        + "\n"
        + patch_module.HANDLE_CONSTRUCTOR_ANCHOR
        + "    { }\n"
        + "    static int validate(const native_handle* h) {\n"
        + "        const private_handle_t* hnd = (const private_handle_t*)h;\n"
        + patch_module.HANDLE_VALIDATE_BODY_ANCHOR
        + "        { return -1; }\n        return 0;\n    }\n"
        + "#endif\n};\n"
    )


class GrallocPatchTests(unittest.TestCase):
    def test_pinned_source_identity_is_frozen(self) -> None:
        self.assertEqual(
            patch_module.PINNED_COMMIT,
            "1686c1825c146891d06004e35e7c362b58d3f1bc",
        )
        self.assertEqual(set(patch_module.PATCHERS), set(patch_module.PINNED_FILE_SHA256))
        for digest in patch_module.PINNED_FILE_SHA256.values():
            self.assertRegex(digest, r"^[0-9a-f]{64}$")
        for digest in patch_module.PATCHED_FILE_SHA256.values():
            self.assertRegex(digest, r"^[0-9a-f]{64}$")

    def test_cached_source_restore_owns_all_three_gralloc_files(self) -> None:
        managed = {
            (project, relative): patcher
            for project, relative, patcher in cache_module.MANAGED_FILES
        }
        self.assertIs(
            managed[("vendor/redroid", "gralloc/gralloc.cpp")],
            cache_module.gralloc_patch.patch_gralloc_cpp,
        )
        self.assertIs(
            managed[("vendor/redroid", "gralloc/mapper.cpp")],
            cache_module.gralloc_patch.patch_mapper_cpp,
        )
        self.assertIs(
            managed[("vendor/redroid", "gralloc/gralloc_priv.h")],
            cache_module.gralloc_patch.patch_gralloc_priv,
        )

    def test_camera_format35_requests_declared_cpu_write_usage(self) -> None:
        source = CAMERA_SOURCE.read_text(encoding="utf-8")
        self.assertIn("BufferUsage::CAMERA_OUTPUT", source)
        self.assertIn("BufferUsage::CPU_WRITE_OFTEN", source)
        self.assertIn("return {PixelFormat::YCBCR_420_888, yuvUsage", source)

    def test_cnb_integration_contract_covers_build_seal_and_runtime(self) -> None:
        contract = json.loads(
            (HERE / "gralloc_ycbcr_integration.json").read_text(encoding="utf-8")
        )
        self.assertEqual(contract["source"]["commit"], patch_module.PINNED_COMMIT)
        self.assertEqual(
            set(contract["patch"]["managed_source_seal"]),
            {
                "vendor/redroid/gralloc/gralloc.cpp",
                "vendor/redroid/gralloc/mapper.cpp",
                "vendor/redroid/gralloc/gralloc_priv.h",
            },
        )
        self.assertEqual(contract["cnb_component_gate"]["build_targets"], ["gralloc.redroid"])
        self.assertEqual(contract["cnb_component_gate"]["result"], "NotRun")
        self.assertEqual(contract["runtime_gate"]["result"], "NotRun")
        self.assertEqual(contract["layout"]["plane_order"], ["Y", "Cr", "Cb"])

    def test_layout_and_legacy_handle_model_compiles_and_runs(self) -> None:
        compiler = shutil.which("c++") or shutil.which("clang++")
        self.assertIsNotNone(compiler)
        with tempfile.TemporaryDirectory(prefix="aif-gralloc-model-") as directory:
            binary = pathlib.Path(directory) / "layout_test"
            subprocess.run(
                [
                    compiler,
                    "-std=c++17",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    str(HERE / "tests/redroid_gralloc_ycbcr_layout_test.cpp"),
                    "-o",
                    str(binary),
                ],
                check=True,
            )
            subprocess.run([str(binary)], check=True)

    def test_allocator_adds_planar_format35_with_checked_arithmetic(self) -> None:
        patched, action = patch_module.patch_gralloc_cpp(synthetic_gralloc_cpp())
        self.assertEqual(action, "patched")
        self.assertIn("HAL_PIXEL_FORMAT_YCBCR_420_888", patched)
        self.assertIn("HAL_PIXEL_FORMAT_YV12", patched)
        self.assertIn("GRALLOC_USAGE_PROTECTED", patched)
        self.assertIn("GRALLOC_MODULE_API_VERSION_0_2", patched)
        self.assertIn("checkedMultiply", patched)
        self.assertIn("checkedAdd", patched)
        self.assertIn("(width & 1) != 0", patched)
        self.assertIn(".lock_ycbcr = gralloc_lock_ycbcr", patched)
        self.assertIn("chromaStep, pHandle", patched)
        self.assertNotIn(patch_module.ALLOC_DECLARATION_ANCHOR, patched)
        self.assertIn("format == HAL_PIXEL_FORMAT_YCBCR_420_888\n            ? 0", patched)
        second, second_action = patch_module.patch_gralloc_cpp(patched)
        self.assertEqual(second_action, "already_patched")
        self.assertEqual(second, patched)

    def test_mapper_uses_serialized_plane_metadata_and_cpu_usage(self) -> None:
        patched, action = patch_module.patch_mapper_cpp(synthetic_mapper_cpp())
        self.assertEqual(action, "patched")
        self.assertIn("hasExtendedMetadata", patched)
        self.assertIn(patch_module.GENERIC_LOCK_MARKER, patched)
        self.assertIn("requestedCpuUsage", patched)
        self.assertIn("~hnd->usage", patched)
        self.assertIn("hnd->chromaStride", patched)
        self.assertIn("hnd->cbOffset", patched)
        self.assertIn("hnd->crOffset", patched)
        self.assertIn("ycbcr->chroma_step = 1", patched)
        self.assertIn("((l | t | w | h) & 1) != 0", patched)
        second, second_action = patch_module.patch_mapper_cpp(patched)
        self.assertEqual(second_action, "already_patched")
        self.assertEqual(second, patched)

    def test_extended_handle_keeps_legacy_prefix_and_validation(self) -> None:
        patched, action = patch_module.patch_gralloc_priv(synthetic_private_handle())
        self.assertEqual(action, "patched")
        self.assertLess(patched.index("int     pid;"), patched.index(patch_module.HANDLE_MARKER))
        for field in (
            "width",
            "height",
            "format",
            "stride",
            "usage",
            "chromaStride",
            "yOffset",
            "cbOffset",
            "crOffset",
            "chromaStep",
        ):
            self.assertIn(f"int     {field};", patched)
        self.assertIn("sLegacyNumInts = 8", patched)
        self.assertIn("h->numInts != sLegacyNumInts", patched)
        second, second_action = patch_module.patch_gralloc_priv(patched)
        self.assertEqual(second_action, "already_patched")
        self.assertEqual(second, patched)

    def test_partial_marker_and_source_drift_fail_closed(self) -> None:
        with self.assertRaisesRegex(ValueError, "marker"):
            patch_module.patch_mapper_cpp(
                patch_module.GENERIC_LOCK_ANCHOR + patch_module.MAPPER_MARKER
            )
        drifted = synthetic_gralloc_cpp().replace(
            ".unlock = gralloc_unlock", ".unlock = unreviewed_unlock"
        )
        with self.assertRaisesRegex(ValueError, "module hook"):
            patch_module.patch_gralloc_cpp(drifted)

    def test_apply_is_atomic_and_reports_runtime_unknown(self) -> None:
        sources = {
            "gralloc/gralloc.cpp": synthetic_gralloc_cpp(),
            "gralloc/mapper.cpp": synthetic_mapper_cpp(),
            "gralloc/gralloc_priv.h": synthetic_private_handle(),
        }
        patched = {
            relative: patch_module.PATCHERS[relative](source)[0]
            for relative, source in sources.items()
        }
        with tempfile.TemporaryDirectory(prefix="aif-gralloc-test-") as directory:
            root = pathlib.Path(directory)
            repository = root / "vendor/redroid"
            subprocess.run(["git", "init", "-q", str(repository)], check=True)
            subprocess.run(
                ["git", "-C", str(repository), "config", "user.name", "AIF Test"],
                check=True,
            )
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repository),
                    "config",
                    "user.email",
                    "aif-test@invalid.example",
                ],
                check=True,
            )
            for relative, source in sources.items():
                path = repository / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(source, encoding="utf-8")
            subprocess.run(["git", "-C", str(repository), "add", "gralloc"], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repository),
                    "-c",
                    "commit.gpgsign=false",
                    "commit",
                    "-q",
                    "-m",
                    "fixture",
                ],
                check=True,
            )
            commit = subprocess.check_output(
                ["git", "-C", str(repository), "rev-parse", "HEAD"], text=True
            ).strip()
            baseline_hashes = {
                relative: hashlib.sha256(source.encode()).hexdigest()
                for relative, source in sources.items()
            }
            patched_hashes = {
                relative: hashlib.sha256(source.encode()).hexdigest()
                for relative, source in patched.items()
            }
            with mock.patch.object(patch_module, "PINNED_COMMIT", commit), mock.patch.object(
                patch_module, "PINNED_FILE_SHA256", baseline_hashes
            ), mock.patch.object(patch_module, "PATCHED_FILE_SHA256", patched_hashes):
                report = patch_module.apply(root, True)
            self.assertEqual(report["source_result"], "Passed")
            self.assertEqual(report["component_build_result"], "NotRun")
            self.assertEqual(report["runtime_allocate_lock_result"], "NotRun")
            for relative, expected in patched.items():
                self.assertEqual((repository / relative).read_text(), expected)

    def test_cached_checkout_restores_exact_gralloc_patch_to_head(self) -> None:
        sources = {
            "gralloc/gralloc.cpp": synthetic_gralloc_cpp(),
            "gralloc/mapper.cpp": synthetic_mapper_cpp(),
            "gralloc/gralloc_priv.h": synthetic_private_handle(),
        }
        with tempfile.TemporaryDirectory(prefix="aif-gralloc-cache-") as directory:
            root = pathlib.Path(directory)
            repository = root / "vendor/redroid"
            subprocess.run(["git", "init", "-q", str(repository)], check=True)
            subprocess.run(
                ["git", "-C", str(repository), "config", "user.name", "AIF Test"],
                check=True,
            )
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repository),
                    "config",
                    "user.email",
                    "aif-test@invalid.example",
                ],
                check=True,
            )
            for relative, source in sources.items():
                path = repository / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(source, encoding="utf-8")
            subprocess.run(["git", "-C", str(repository), "add", "gralloc"], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(repository),
                    "-c",
                    "commit.gpgsign=false",
                    "commit",
                    "-q",
                    "-m",
                    "fixture",
                ],
                check=True,
            )
            for relative, source in sources.items():
                patched, action = patch_module.PATCHERS[relative](source)
                self.assertEqual(action, "patched")
                (repository / relative).write_text(patched, encoding="utf-8")
            managed = tuple(
                ("vendor/redroid", relative, patch_module.PATCHERS[relative])
                for relative in sources
            )
            with mock.patch.object(cache_module, "MANAGED_FILES", managed), mock.patch.object(
                cache_module, "PREVIOUS_MANAGED_PATCHERS", {}
            ):
                report = cache_module.prepare(root)
            self.assertEqual(report["result"], "Passed")
            self.assertTrue(
                all(
                    item["action"] == "restored_managed_patch"
                    for item in report["files"]
                )
            )
            for relative, source in sources.items():
                self.assertEqual((repository / relative).read_text(), source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
