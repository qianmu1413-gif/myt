from __future__ import annotations

import errno
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from image_factory.build.aif_phone14_redroid import validate_empty_build_volume


class EmptyBuildVolumeTests(unittest.TestCase):
    def mountinfo(self, root: Path, options: str = "rw,relatime") -> str:
        return f"100 99 0:1 / {root} {options} - ext4 /dev/test rw\n"

    def test_accepts_only_an_empty_writable_mount(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            report = validate_empty_build_volume.validate_empty_volume(
                root,
                mountinfo=self.mountinfo(root),
                statvfs_flags=0,
            )
            self.assertEqual(report["result"], "Passed")
            self.assertEqual(report["initial_entries"], [])
            self.assertIn("rw", report["mount_options"])

    def test_rejects_every_nonempty_shape(self) -> None:
        for kind in ("file", "hidden_file", "directory", "symlink", "fifo"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                target = root / "residue"
                if kind == "file":
                    target.write_text("residue\n", encoding="utf-8")
                elif kind == "hidden_file":
                    target = root / ".residue"
                    target.write_text("residue\n", encoding="utf-8")
                elif kind == "directory":
                    target.mkdir()
                elif kind == "symlink":
                    target.symlink_to(root / "missing")
                else:
                    os.mkfifo(target)
                with self.assertRaisesRegex(ValueError, "completely empty"):
                    validate_empty_build_volume.validate_empty_volume(
                        root,
                        mountinfo=self.mountinfo(root),
                        statvfs_flags=0,
                    )

    def test_rejects_a_symlink_root(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            actual = base / "actual"
            actual.mkdir()
            linked = base / "linked"
            linked.symlink_to(actual, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "real directory"):
                validate_empty_build_volume.validate_empty_volume(
                    linked,
                    mountinfo=self.mountinfo(linked),
                    statvfs_flags=0,
                )

    def test_rejects_missing_duplicate_and_readonly_mount_entries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "exactly one"):
                validate_empty_build_volume.validate_empty_volume(
                    root,
                    mountinfo="",
                    statvfs_flags=0,
                )
            duplicate = self.mountinfo(root) + self.mountinfo(root)
            with self.assertRaisesRegex(ValueError, "observed 2"):
                validate_empty_build_volume.validate_empty_volume(
                    root,
                    mountinfo=duplicate,
                    statvfs_flags=0,
                )
            with self.assertRaisesRegex(ValueError, "not mounted read-write"):
                validate_empty_build_volume.validate_empty_volume(
                    root,
                    mountinfo=self.mountinfo(root, "ro,relatime"),
                    statvfs_flags=0,
                )

    def test_rejects_statvfs_readonly_flag(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "statvfs"):
                validate_empty_build_volume.validate_empty_volume(
                    root,
                    mountinfo=self.mountinfo(root),
                    statvfs_flags=os.ST_RDONLY,
                )

    def claimed_volume(self, root: Path) -> tuple[str, str]:
        build_id = "cnb-abc-123"
        commit = "a" * 40
        lock = root / "locks" / validate_empty_build_volume.LOCK_NAME
        lock.mkdir(parents=True)
        (lock / "build_id").write_text(build_id + "\n", encoding="ascii")
        (lock / "commit").write_text(commit + "\n", encoding="ascii")
        (lock / "build_id").chmod(0o444)
        (lock / "commit").chmod(0o444)
        return build_id, commit

    def test_accepts_only_the_exact_fresh_owner_lock(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_id, commit = self.claimed_volume(root)
            report = validate_empty_build_volume.validate_claimed_volume(
                root,
                build_id=build_id,
                commit=commit,
                mountinfo=self.mountinfo(root),
                statvfs_flags=0,
            )
            self.assertEqual(report["result"], "Passed")
            self.assertEqual(report["build_id"], build_id)
            self.assertEqual(report["pipeline_commit"], commit)

    def test_claim_rejects_extra_entries_and_symlink_owners(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_id, commit = self.claimed_volume(root)
            (root / "unexpected").write_text("unexpected\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "outside the owner lock"):
                validate_empty_build_volume.validate_claimed_volume(
                    root,
                    build_id=build_id,
                    commit=commit,
                    mountinfo=self.mountinfo(root),
                    statvfs_flags=0,
                )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_id, commit = self.claimed_volume(root)
            owner = root / "locks" / validate_empty_build_volume.LOCK_NAME / "commit"
            owner.chmod(0o644)
            owner.write_text(" " + commit + "\n", encoding="ascii")
            owner.chmod(0o444)
            with self.assertRaisesRegex(ValueError, "owner mismatch"):
                validate_empty_build_volume.validate_claimed_volume(
                    root,
                    build_id=build_id,
                    commit=commit,
                    mountinfo=self.mountinfo(root),
                    statvfs_flags=0,
                )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_id, commit = self.claimed_volume(root)
            lock = root / "locks" / validate_empty_build_volume.LOCK_NAME
            (lock / "commit").unlink()
            os.link(lock / "build_id", lock / "commit")
            with self.assertRaisesRegex(ValueError, "unsafe owner file"):
                validate_empty_build_volume.validate_claimed_volume(
                    root,
                    build_id=build_id,
                    commit=commit,
                    mountinfo=self.mountinfo(root),
                    statvfs_flags=0,
                )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_id, commit = self.claimed_volume(root)
            owner = root / "locks" / validate_empty_build_volume.LOCK_NAME / "commit"
            owner.chmod(0o644)
            with self.assertRaisesRegex(ValueError, "unsafe owner file"):
                validate_empty_build_volume.validate_claimed_volume(
                    root,
                    build_id=build_id,
                    commit=commit,
                    mountinfo=self.mountinfo(root),
                    statvfs_flags=0,
                )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_id, commit = self.claimed_volume(root)
            owner = root / "locks" / validate_empty_build_volume.LOCK_NAME / "commit"
            owner.chmod(0o644)
            owner.unlink()
            owner.symlink_to(root / "missing")
            with self.assertRaisesRegex(ValueError, "unsafe owner file"):
                validate_empty_build_volume.validate_claimed_volume(
                    root,
                    build_id=build_id,
                    commit=commit,
                    mountinfo=self.mountinfo(root),
                    statvfs_flags=0,
                )

    def test_atomic_claim_creates_only_the_reviewed_owner(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_id = "cnb-fresh-123"
            commit = "b" * 40
            report = validate_empty_build_volume.claim_empty_volume(
                root,
                build_id=build_id,
                commit=commit,
                mountinfo=self.mountinfo(root),
                statvfs_flags=0,
            )
            self.assertEqual(report["result"], "Passed")
            self.assertEqual(sorted(path.name for path in root.iterdir()), ["locks"])
            with self.assertRaisesRegex(ValueError, "completely empty"):
                validate_empty_build_volume.claim_empty_volume(
                    root,
                    build_id=build_id,
                    commit=commit,
                    mountinfo=self.mountinfo(root),
                    statvfs_flags=0,
                )

    def test_invalid_or_interrupted_claim_leaves_the_volume_empty(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "invalid claimed build ID"):
                validate_empty_build_volume.claim_empty_volume(
                    root,
                    build_id="INVALID",
                    commit="b" * 40,
                    mountinfo=self.mountinfo(root),
                    statvfs_flags=0,
                )
            self.assertEqual(list(root.iterdir()), [])

            with mock.patch.object(
                validate_empty_build_volume,
                "_create_owner",
                side_effect=OSError("injected owner write failure"),
            ):
                with self.assertRaisesRegex(OSError, "injected owner write failure"):
                    validate_empty_build_volume.claim_empty_volume(
                        root,
                        build_id="cnb-fresh-123",
                        commit="b" * 40,
                        mountinfo=self.mountinfo(root),
                        statvfs_flags=0,
                    )
            self.assertEqual(list(root.iterdir()), [])

    def test_claim_never_replaces_a_concurrent_owner_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original = validate_empty_build_volume._rename_directory_noreplace

            def inject_competitor(
                source_parent_fd: int,
                source_name: str,
                destination_parent_fd: int,
                destination_name: str,
            ) -> None:
                os.mkdir(destination_name, dir_fd=destination_parent_fd)
                original(
                    source_parent_fd,
                    source_name,
                    destination_parent_fd,
                    destination_name,
                )

            with mock.patch.object(
                validate_empty_build_volume,
                "_rename_directory_noreplace",
                side_effect=inject_competitor,
            ):
                with self.assertRaises(FileExistsError):
                    validate_empty_build_volume.claim_empty_volume(
                        root,
                        build_id="cnb-fresh-123",
                        commit="b" * 40,
                        mountinfo=self.mountinfo(root),
                        statvfs_flags=0,
                    )
            competitor = root / "locks" / validate_empty_build_volume.LOCK_NAME
            self.assertTrue(competitor.is_dir())
            self.assertEqual(list(competitor.iterdir()), [])

    def test_claim_fsync_uncertainty_is_machine_readable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            original_fsync = os.fsync
            calls = 0

            def fail_owner_parent(descriptor: int) -> None:
                nonlocal calls
                calls += 1
                if calls == 4:
                    raise OSError(errno.EIO, "injected owner parent fsync failure")
                original_fsync(descriptor)

            with mock.patch.object(
                validate_empty_build_volume.os,
                "fsync",
                side_effect=fail_owner_parent,
            ):
                report = validate_empty_build_volume.claim_empty_volume(
                    root,
                    build_id="cnb-fresh-123",
                    commit="b" * 40,
                    mountinfo=self.mountinfo(root),
                    statvfs_flags=0,
                )
            self.assertEqual(report["result"], "Blocked")
            self.assertEqual(
                report["claim_validation"]["commit_state"],
                "uncertain_after_atomic_publish",
            )
            self.assertEqual(
                report["claim_validation"]["failed_durability_boundary"],
                "owner_lock_parent",
            )
            self.assertTrue(report["claim_validation"]["recovery_required"])

    def test_fresh_out_is_created_and_sealed_without_overwrite(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_id, commit = self.claimed_volume(root)
            out_cache = (
                root
                / "out"
                / "android-14.0.0_r45-redroid-r48-fresh-aaaaaaaaaaaa"
            )
            seal = "c" * 64
            report = validate_empty_build_volume.initialize_fresh_out(
                root,
                out_cache=out_cache,
                source_seal=seal,
                build_id=build_id,
                commit=commit,
            )
            self.assertEqual(report["result"], "Passed")
            seal_path = out_cache / ".aif_source_seal"
            self.assertEqual(seal_path.read_text(encoding="ascii"), seal + "\n")
            self.assertFalse(seal_path.is_symlink())
            with self.assertRaisesRegex(ValueError, "parent already exists"):
                validate_empty_build_volume.initialize_fresh_out(
                    root,
                    out_cache=out_cache,
                    source_seal=seal,
                    build_id=build_id,
                    commit=commit,
                )

    def test_fresh_out_rejects_preexisting_parent_and_path_escape(self) -> None:
        for kind in ("directory", "symlink", "fifo"):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                build_id, commit = self.claimed_volume(root)
                out_parent = root / "out"
                if kind == "directory":
                    out_parent.mkdir()
                elif kind == "symlink":
                    out_parent.symlink_to(root / "missing", target_is_directory=True)
                else:
                    os.mkfifo(out_parent)
                out_cache = (
                    out_parent
                    / "android-14.0.0_r45-redroid-r48-fresh-aaaaaaaaaaaa"
                )
                with self.assertRaisesRegex(ValueError, "parent already exists"):
                    validate_empty_build_volume.initialize_fresh_out(
                        root,
                        out_cache=out_cache,
                        source_seal="c" * 64,
                        build_id=build_id,
                        commit=commit,
                    )

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_id, commit = self.claimed_volume(root)
            with self.assertRaisesRegex(ValueError, "outside the reviewed scope"):
                validate_empty_build_volume.initialize_fresh_out(
                    root,
                    out_cache=root / "outside",
                    source_seal="c" * 64,
                    build_id=build_id,
                    commit=commit,
                )

    def test_interrupted_fresh_out_initialization_is_cleanly_retryable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_id, commit = self.claimed_volume(root)
            out_cache = (
                root
                / "out"
                / "android-14.0.0_r45-redroid-r48-fresh-aaaaaaaaaaaa"
            )
            with mock.patch.object(
                validate_empty_build_volume,
                "_create_owner",
                side_effect=OSError("injected seal write failure"),
            ):
                with self.assertRaisesRegex(OSError, "injected seal write failure"):
                    validate_empty_build_volume.initialize_fresh_out(
                        root,
                        out_cache=out_cache,
                        source_seal="c" * 64,
                        build_id=build_id,
                        commit=commit,
                    )
            self.assertFalse((root / "out").exists())
            report = validate_empty_build_volume.initialize_fresh_out(
                root,
                out_cache=out_cache,
                source_seal="c" * 64,
                build_id=build_id,
                commit=commit,
            )
            self.assertEqual(report["result"], "Passed")

    def test_fresh_out_never_replaces_a_concurrent_target(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_id, commit = self.claimed_volume(root)
            out_cache = (
                root
                / "out"
                / "android-14.0.0_r45-redroid-r48-fresh-aaaaaaaaaaaa"
            )
            original = validate_empty_build_volume._rename_directory_noreplace

            def inject_competitor(
                source_parent_fd: int,
                source_name: str,
                destination_parent_fd: int,
                destination_name: str,
            ) -> None:
                os.mkdir(destination_name, dir_fd=destination_parent_fd)
                original(
                    source_parent_fd,
                    source_name,
                    destination_parent_fd,
                    destination_name,
                )

            with mock.patch.object(
                validate_empty_build_volume,
                "_rename_directory_noreplace",
                side_effect=inject_competitor,
            ):
                with self.assertRaises(FileExistsError):
                    validate_empty_build_volume.initialize_fresh_out(
                        root,
                        out_cache=out_cache,
                        source_seal="c" * 64,
                        build_id=build_id,
                        commit=commit,
                    )
            self.assertTrue(out_cache.is_dir())
            self.assertEqual(list(out_cache.iterdir()), [])

    def test_fresh_out_fsync_uncertainty_requires_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_id, commit = self.claimed_volume(root)
            out_cache = (
                root
                / "out"
                / "android-14.0.0_r45-redroid-r48-fresh-aaaaaaaaaaaa"
            )
            original_fsync = os.fsync
            calls = 0

            def fail_out_parent(descriptor: int) -> None:
                nonlocal calls
                calls += 1
                if calls == 3:
                    raise OSError(errno.EIO, "injected OUT parent fsync failure")
                original_fsync(descriptor)

            with mock.patch.object(
                validate_empty_build_volume.os,
                "fsync",
                side_effect=fail_out_parent,
            ):
                report = validate_empty_build_volume.initialize_fresh_out(
                    root,
                    out_cache=out_cache,
                    source_seal="c" * 64,
                    build_id=build_id,
                    commit=commit,
                )
            self.assertEqual(report["result"], "Blocked")
            self.assertEqual(report["commit_state"], "uncertain_after_atomic_publish")
            self.assertEqual(report["failed_durability_boundary"], "out_parent")
            self.assertTrue(report["recovery_required"])
            self.assertEqual(
                (out_cache / ".aif_source_seal").read_text(encoding="ascii"),
                "c" * 64 + "\n",
            )
            with self.assertRaisesRegex(ValueError, "parent already exists"):
                validate_empty_build_volume.initialize_fresh_out(
                    root,
                    out_cache=out_cache,
                    source_seal="c" * 64,
                    build_id=build_id,
                    commit=commit,
                )

    def test_fresh_out_suffix_must_match_owner_commit(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            build_id, commit = self.claimed_volume(root)
            with self.assertRaisesRegex(ValueError, "outside the reviewed scope"):
                validate_empty_build_volume.initialize_fresh_out(
                    root,
                    out_cache=(
                        root
                        / "out"
                        / "android-14.0.0_r45-redroid-r48-fresh-bbbbbbbbbbbb"
                    ),
                    source_seal="c" * 64,
                    build_id=build_id,
                    commit=commit,
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)
