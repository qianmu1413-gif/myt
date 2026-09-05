#!/usr/bin/env python3
"""Tests for the pre-consumption r45 formal-build reservation."""

from __future__ import annotations

import hashlib
import json
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

from image_factory.build.aif_phone14_r45_ctf.build_reservation import (
    load_reservation,
    mark_consumption_started,
    release_reservation,
    reserve_build,
)
from image_factory.build.aif_phone14_r45_ctf.claim_build_context import claim_context
from image_factory.ctf_control.artifact import BUILD_RECEIPT_NAMES, consume_build_authorization
from image_factory.ctf_control.common import ContractError, canonical_sha256, file_sha256


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
CONTRACT = HERE / "build_contract.json"
PIPELINE = ROOT / ".cnb/aif_r45_ctf_build.yml"
COMMIT = "a" * 40
AUTHORIZATION_SHA256 = "e" * 64
IDENTITY = {
    "pipeline_commit": COMMIT,
    "repository_slug": "owner/project",
    "build_id": "cnb-build-123",
    "request_id": "request-12345678",
}


def _verified_prerequisites() -> tuple[dict[str, dict[str, str]], dict[str, dict]]:
    prerequisites: dict[str, dict[str, str]] = {}
    checks: dict[str, dict] = {}
    for capability in sorted(BUILD_RECEIPT_NAMES):
        record = {
            field: hashlib.sha256(f"{capability}:{field}".encode()).hexdigest()
            for field in (
                "payload_sha256", "signer_public_key_sha256",
                "host_fingerprint_sha256", "evidence_sha256",
            )
        }
        prerequisites[capability] = {
            "role": "prerequisite_receipt", "capability": capability, **record,
        }
        checks[capability] = {
            "result": "Passed", "status": "Confirmed", "signed_evidence": record,
        }
    return prerequisites, checks


class BuildReservationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name).resolve() / "build"
        self.lock = self.root / "locks/formal"
        self.ledger = self.root / "sealed/build-authorization-ledger.json"
        self.ledger.parent.mkdir(parents=True, mode=0o700)
        self.ledger.parent.chmod(0o700)
        self.ledger.write_text(json.dumps({
            "schema_version": "aif.ctf-build-authorization-ledger/v1",
            "consumed": {},
        }), encoding="utf-8")
        self.ledger.chmod(0o600)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def reserve(self) -> dict:
        return reserve_build(
            build_root=self.root, build_lock=self.lock,
            authorization_sha256=AUTHORIZATION_SHA256, **IDENTITY,
        )

    def test_existing_lock_rejects_before_ledger_changes(self) -> None:
        first = self.reserve()
        before = self.ledger.read_bytes()
        with self.assertRaisesRegex(ContractError, "already claimed or reserved"):
            self.reserve()
        self.assertEqual(self.ledger.read_bytes(), before)
        self.assertEqual(first["request_id"], IDENTITY["request_id"])

    def test_two_simultaneous_reservations_have_exactly_one_winner(self) -> None:
        start = threading.Barrier(3)
        successes: list[dict] = []
        errors: list[Exception] = []

        def attempt() -> None:
            start.wait()
            try:
                successes.append(self.reserve())
            except Exception as exc:
                errors.append(exc)

        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for thread in threads:
            thread.start()
        start.wait()
        for thread in threads:
            thread.join(timeout=2)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(len(successes), 1)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], ContractError)
        self.assertEqual(load_reservation(self.lock)["state"], "Reserved")

    def test_release_requires_matching_owner_and_unconsumed_authorization(self) -> None:
        self.reserve()
        with self.assertRaisesRegex(ContractError, "another build reservation"):
            release_reservation(
                build_lock=self.lock, authorization_ledger=self.ledger,
                **{**IDENTITY, "request_id": "request-other-123"},
            )
        self.assertTrue(self.lock.is_dir())
        release_reservation(
            build_lock=self.lock, authorization_ledger=self.ledger, **IDENTITY,
        )
        self.assertFalse(self.lock.exists())

    def test_consumed_authorization_retains_reservation_fail_closed(self) -> None:
        self.reserve()
        consume_build_authorization(
            {
                "build_nonce": "reservation-test-nonce-000000000001",
                "one_shot": True,
                "build_context_sha256": "b" * 64,
                "receipt_set_sha256": "c" * 64,
            },
            ledger_path=self.ledger,
            authorization_sha256=AUTHORIZATION_SHA256,
            consumed_at=datetime(2026, 9, 5, tzinfo=timezone.utc),
        )
        with self.assertRaisesRegex(ContractError, "must remain fail-closed"):
            release_reservation(
                build_lock=self.lock, authorization_ledger=self.ledger, **IDENTITY,
            )
        self.assertTrue((self.lock / "reservation.json").is_file())

    def test_consumption_marker_wins_before_async_cleanup_and_retains_lock(self) -> None:
        self.reserve()
        marker_written = threading.Event()
        errors: list[Exception] = []

        def cleanup_after_marker() -> None:
            marker_written.wait(timeout=2)
            try:
                release_reservation(
                    build_lock=self.lock, authorization_ledger=self.ledger, **IDENTITY,
                )
            except Exception as exc:  # Assertion inspects the fail-closed reason below.
                errors.append(exc)

        cleanup = threading.Thread(target=cleanup_after_marker)
        cleanup.start()
        started = mark_consumption_started(
            build_lock=self.lock, authorization_sha256=AUTHORIZATION_SHA256, **IDENTITY,
        )
        marker_written.set()
        cleanup.join(timeout=2)

        self.assertFalse(cleanup.is_alive())
        self.assertEqual(started["state"], "ConsumptionStarted")
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], ContractError)
        self.assertIn("consumption has started", str(errors[0]))
        self.assertEqual(load_reservation(self.lock)["state"], "ConsumptionStarted")
        self.assertTrue((self.lock / "reservation.lock").is_file())

    def test_mark_and_release_race_has_only_one_legal_outcome(self) -> None:
        self.reserve()
        start = threading.Barrier(3)
        outcomes: list[tuple[str, str]] = []

        def mark() -> None:
            start.wait()
            try:
                mark_consumption_started(
                    build_lock=self.lock,
                    authorization_sha256=AUTHORIZATION_SHA256,
                    **IDENTITY,
                )
                outcomes.append(("mark", "success"))
            except Exception as exc:
                outcomes.append(("mark", type(exc).__name__))

        def release() -> None:
            start.wait()
            try:
                release_reservation(
                    build_lock=self.lock,
                    authorization_ledger=self.ledger,
                    **IDENTITY,
                )
                outcomes.append(("release", "success"))
            except Exception as exc:
                outcomes.append(("release", type(exc).__name__))

        threads = [threading.Thread(target=mark), threading.Thread(target=release)]
        for thread in threads:
            thread.start()
        start.wait()
        for thread in threads:
            thread.join(timeout=2)
        self.assertTrue(all(not thread.is_alive() for thread in threads))
        self.assertEqual(sum(status == "success" for _, status in outcomes), 1)
        if ("mark", "success") in outcomes:
            self.assertEqual(load_reservation(self.lock)["state"], "ConsumptionStarted")
            self.assertIn(("release", "ContractError"), outcomes)
        else:
            self.assertFalse(self.lock.exists())
            self.assertIn(("mark", "ContractError"), outcomes)

    def test_release_rejects_noncanonical_empty_ledger(self) -> None:
        self.reserve()
        fake = self.root.parent / "fake-ledger.json"
        fake.write_text(json.dumps({
            "schema_version": "aif.ctf-build-authorization-ledger/v1",
            "consumed": {},
        }), encoding="utf-8")
        fake.chmod(0o600)
        with self.assertRaisesRegex(ContractError, "canonical build-root ledger"):
            release_reservation(
                build_lock=self.lock, authorization_ledger=fake, **IDENTITY,
            )
        self.assertTrue((self.lock / "reservation.json").is_file())

    def test_reserve_rejects_symlinked_locks_parent_without_escape(self) -> None:
        outside = Path(self.temporary.name) / "outside-locks"
        outside.mkdir(mode=0o700)
        (self.root / "locks").symlink_to(outside, target_is_directory=True)
        with self.assertRaisesRegex(ContractError, "symlink component"):
            self.reserve()
        self.assertFalse((outside / "formal").exists())

    def test_strict_claim_takes_over_only_an_exact_reservation(self) -> None:
        preflight = self.root / "evidence/preflight.json"
        preflight.parent.mkdir(parents=True)
        prerequisites, prerequisite_checks = _verified_prerequisites()
        receipt_set_sha256 = canonical_sha256({
            name: prerequisite_checks[name]["signed_evidence"]
            for name in sorted(BUILD_RECEIPT_NAMES)
        })
        report = {
            "schema_version": "aif.ctf-build-preflight-report/v1",
            "source_revision": "android-14.0.0_r45",
            "build_contract_sha256": file_sha256(CONTRACT),
            "build_context_sha256": "c" * 64,
            "receipt_set_sha256": receipt_set_sha256,
            "prerequisites": prerequisites,
            "result": "Passed", "status": "Confirmed", "build_may_start": True,
            "checks": {
                **prerequisite_checks,
                "pipeline_context": {
                    "result": "Passed", "status": "Confirmed",
                    "repository_slug": IDENTITY["repository_slug"],
                    "pipeline_commit": COMMIT,
                    "pipeline_sha256": file_sha256(PIPELINE),
                },
                "authorization_nonce_consumed": {
                    "result": "Passed", "status": "Confirmed",
                    "authorization_sha256": AUTHORIZATION_SHA256,
                    "nonce_sha256": "f" * 64,
                },
            },
        }
        preflight.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaisesRegex(ContractError, "no reservation"):
            claim_context(
                preflight_path=preflight, contract_path=CONTRACT,
                pipeline_path=PIPELINE, build_root=self.root,
                build_lock=self.lock, output_path=self.root / "evidence/early.json",
                require_existing_reservation=True, **IDENTITY,
            )
        self.reserve()
        with self.assertRaisesRegex(ContractError, "does not match"):
            claim_context(
                preflight_path=preflight, contract_path=CONTRACT,
                pipeline_path=PIPELINE, build_root=self.root,
                build_lock=self.lock, pipeline_commit=COMMIT,
                repository_slug=IDENTITY["repository_slug"],
                build_id=IDENTITY["build_id"], request_id="request-other-123",
                output_path=self.root / "evidence/wrong.json",
                require_existing_reservation=True,
            )
        self.assertTrue((self.lock / "reservation.json").is_file())
        mark_consumption_started(
            build_lock=self.lock, authorization_sha256=AUTHORIZATION_SHA256, **IDENTITY,
        )
        context = claim_context(
            preflight_path=preflight, contract_path=CONTRACT,
            pipeline_path=PIPELINE, build_root=self.root,
            build_lock=self.lock, output_path=self.root / "evidence/context.json",
            require_existing_reservation=True, **IDENTITY,
        )
        self.assertEqual(context["request_id"], IDENTITY["request_id"])
        self.assertFalse((self.lock / "reservation.json").exists())
        self.assertTrue((self.lock / "owner.json").is_file())

    def test_claim_rejects_missing_or_forged_prerequisites_before_takeover(self) -> None:
        preflight = self.root / "evidence/preflight-invalid.json"
        preflight.parent.mkdir(parents=True)
        prerequisites, prerequisite_checks = _verified_prerequisites()
        receipt_set_sha256 = canonical_sha256({
            name: prerequisite_checks[name]["signed_evidence"]
            for name in sorted(BUILD_RECEIPT_NAMES)
        })
        report = {
            "schema_version": "aif.ctf-build-preflight-report/v1",
            "source_revision": "android-14.0.0_r45",
            "build_contract_sha256": file_sha256(CONTRACT),
            "build_context_sha256": "c" * 64,
            "receipt_set_sha256": receipt_set_sha256,
            "result": "Passed", "status": "Confirmed", "build_may_start": True,
            "checks": {
                **prerequisite_checks,
                "pipeline_context": {
                    "result": "Passed", "status": "Confirmed",
                    "repository_slug": IDENTITY["repository_slug"],
                    "pipeline_commit": COMMIT,
                    "pipeline_sha256": file_sha256(PIPELINE),
                },
                "authorization_nonce_consumed": {
                    "result": "Passed", "status": "Confirmed",
                    "authorization_sha256": AUTHORIZATION_SHA256,
                    "nonce_sha256": "f" * 64,
                },
            },
        }
        self.reserve()
        preflight.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaisesRegex(ContractError, "omitted signed prerequisite"):
            claim_context(
                preflight_path=preflight, contract_path=CONTRACT,
                pipeline_path=PIPELINE, build_root=self.root,
                build_lock=self.lock, output_path=self.root / "evidence/missing.json",
                require_existing_reservation=True, **IDENTITY,
            )
        self.assertTrue((self.lock / "reservation.json").is_file())
        self.assertFalse((self.lock / "owner.json").exists())

        report["prerequisites"] = prerequisites
        report["checks"]["cnb_budget_live"]["signed_evidence"]["evidence_sha256"] = "f" * 64
        preflight.write_text(json.dumps(report), encoding="utf-8")
        with self.assertRaisesRegex(ContractError, "proof mismatch"):
            claim_context(
                preflight_path=preflight, contract_path=CONTRACT,
                pipeline_path=PIPELINE, build_root=self.root,
                build_lock=self.lock, output_path=self.root / "evidence/forged.json",
                require_existing_reservation=True, **IDENTITY,
            )
        self.assertTrue((self.lock / "reservation.json").is_file())
        self.assertFalse((self.lock / "owner.json").exists())

    def test_pipeline_reserves_before_consumption_and_has_safe_cleanup(self) -> None:
        text = PIPELINE.read_text(encoding="utf-8")
        reserve = text.index("build_reservation.py reserve")
        start = text.index("build_reservation.py start-consumption")
        consume = text.index("--consume-authorization")
        claim = text.index("claim_build_context.py")
        install = text.index('install -d -m 0700 "${root}/evidence"')
        self.assertLess(reserve, consume)
        self.assertLess(reserve, start)
        self.assertLess(start, consume)
        self.assertLess(consume, claim)
        self.assertLess(text.index('test ! -L "${root}/evidence"'), install)
        self.assertLess(text.index('test ! -L "${root}/locks"'), install)
        self.assertIn("build_reservation.py release", text)
        self.assertIn("authorization_consumed=1", text)
        self.assertIn("AIF_R45_RESERVATION_RETAINED_FAIL_CLOSED", text)


if __name__ == "__main__":
    unittest.main()
