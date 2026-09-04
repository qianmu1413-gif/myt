from __future__ import annotations

import copy
import datetime as dt
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from image_factory.ctf_control.common import file_sha256
from magiccloud_adapter.scripts.slot_gate import (
    SlotGateError,
    _canonical_sha256,
    create_cas_deployment_request,
    evaluate_slot_inventory,
    validate_deployment_receipt,
)


UTC = dt.timezone.utc


class SignedSlotGateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        self.private_key = self.root / "server-private.pem"
        self.public_key = self.root / "server-public.pem"
        subprocess.run(
            ["openssl", "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048", "-out", str(self.private_key)],
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["openssl", "pkey", "-in", str(self.private_key), "-pubout", "-out", str(self.public_key)],
            check=True,
            capture_output=True,
        )
        self.trusted = {file_sha256(self.public_key)}
        self.base_time = dt.datetime(2026, 9, 4, 0, 0, tzinfo=UTC)

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def _write_signed(self, name: str, value: dict) -> tuple[Path, Path]:
        document = self.root / f"{name}.json"
        signature = self.root / f"{name}.sig"
        document.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", str(self.private_key), "-out", str(signature), str(document)],
            check=True,
            capture_output=True,
        )
        return document, signature

    def _inventory(self, *, revision: str, captured_second: int, issued_second: int) -> dict:
        slots = []
        for number in range(1, 6):
            slots.append({
                "slot": number,
                "occupied": number != 4,
                "running": number != 4,
                "historical_resource_count": 0 if number == 4 else 1,
                "resource_id_sha256": None if number == 4 else str(number) * 64,
            })
        captured = self.base_time + dt.timedelta(seconds=captured_second)
        issued = self.base_time + dt.timedelta(seconds=issued_second)
        return {
            "schema_version": "aif.magiccloud-slot-inventory/v2",
            "host": "magiccloud-ctf.example",
            "host_fingerprint_sha256": "a" * 64,
            "inventory_revision": revision,
            "captured_at": captured.isoformat(),
            "issued_at": issued.isoformat(),
            "expires_at": (captured + dt.timedelta(seconds=60)).isoformat(),
            "read_only_capture": True,
            "slots": slots,
        }

    def _request(self) -> tuple[dict, Path, Path, dict]:
        pre = self._inventory(revision="etag-1", captured_second=0, issued_second=1)
        pre_path, pre_signature = self._write_signed("pre", pre)
        gate = evaluate_slot_inventory(
            inventory_path=pre_path,
            signature_path=pre_signature,
            public_key_path=self.public_key,
            trusted_public_key_sha256=self.trusted,
            now=self.base_time + dt.timedelta(seconds=5),
        )
        request = create_cas_deployment_request(
            gate,
            live_inventory_path=pre_path,
            live_inventory_signature_path=pre_signature,
            server_public_key_path=self.public_key,
            trusted_public_key_sha256=self.trusted,
            artifact_sha256="b" * 64,
            instance_id_sha256="c" * 64,
            now=self.base_time + dt.timedelta(seconds=5),
            request_ttl_seconds=15,
            cas_timeout_seconds=10,
        )
        return request, pre_path, pre_signature, pre

    def _post_and_receipt(
        self,
        request: dict,
        pre: dict,
        *,
        change_other_slot: bool = False,
        conflict: bool = False,
        timed_out: bool = False,
        created_second: int = 6,
    ) -> tuple[Path, Path, Path, Path]:
        post = copy.deepcopy(pre)
        post["inventory_revision"] = "etag-2"
        post["captured_at"] = (self.base_time + dt.timedelta(seconds=7)).isoformat()
        post["issued_at"] = (self.base_time + dt.timedelta(seconds=8)).isoformat()
        post["expires_at"] = (self.base_time + dt.timedelta(seconds=67)).isoformat()
        post["slots"][3] = {
            "slot": 4,
            "occupied": True,
            "running": False,
            "historical_resource_count": 1,
            "resource_id_sha256": "e" * 64,
        }
        if change_other_slot:
            post["slots"][0]["running"] = False
        post_path, post_signature = self._write_signed("post", post)

        created_at = self.base_time + dt.timedelta(seconds=created_second)
        receipt = {
            "schema_version": "aif.magiccloud-deployment-receipt/v2",
            "host": request["host"],
            "host_fingerprint_sha256": request["host_fingerprint_sha256"],
            "slot": request["slot"],
            "artifact_sha256": request["artifact_sha256"],
            "instance_id_sha256": request["instance_id_sha256"],
            "request_sha256": _canonical_sha256(request),
            "request_nonce": request["request_nonce"],
            "idempotency_key": request["idempotency_key"],
            "expected_inventory_revision": request["expected_inventory_revision"],
            "pre_inventory_sha256": request["pre_inventory_sha256"],
            "post_inventory_sha256": file_sha256(post_path),
            "post_create_inventory_revision": post["inventory_revision"],
            "created_resource_id_sha256": "e" * 64,
            "created_at": created_at.isoformat(),
            "issued_at": (self.base_time + dt.timedelta(seconds=9)).isoformat(),
            "expires_at": (self.base_time + dt.timedelta(hours=24)).isoformat(),
            "cas_result": {
                "result": "Created" if not conflict and not timed_out else "Blocked",
                "status": "Confirmed",
                "conflict": conflict,
                "timed_out": timed_out,
                "expected_inventory_revision": request["expected_inventory_revision"],
                "observed_inventory_revision": request["expected_inventory_revision"],
            },
            "create_result": {
                "result": "Passed",
                "status": "Confirmed",
                "evidence_sha256": "f" * 64,
                "observed_at": created_at.isoformat(),
                "producer": "magiccloud-server",
            },
            "stop_existing": False,
            "replace": False,
            "delete": False,
        }
        receipt_path, receipt_signature = self._write_signed("receipt", receipt)
        return post_path, post_signature, receipt_path, receipt_signature

    def _validate(
        self,
        request: dict,
        pre_path: Path,
        pre_signature: Path,
        post_path: Path,
        post_signature: Path,
        receipt_path: Path,
        receipt_signature: Path,
    ) -> dict:
        return validate_deployment_receipt(
            request,
            receipt_path=receipt_path,
            receipt_signature_path=receipt_signature,
            receipt_public_key_path=self.public_key,
            pre_inventory_path=pre_path,
            pre_inventory_signature_path=pre_signature,
            post_inventory_path=post_path,
            post_inventory_signature_path=post_signature,
            inventory_public_key_path=self.public_key,
            trusted_public_key_sha256=self.trusted,
            now=self.base_time + dt.timedelta(seconds=10),
        )

    def test_signed_inventory_request_and_receipt_chain_passes(self) -> None:
        request, pre_path, pre_signature, pre = self._request()
        post_path, post_signature, receipt_path, receipt_signature = self._post_and_receipt(request, pre)
        result = self._validate(
            request, pre_path, pre_signature, post_path, post_signature, receipt_path, receipt_signature
        )
        self.assertEqual(result["result"], "Passed")
        self.assertTrue(result["existing_slots_unchanged"])
        self.assertFalse(result["unsafe_actions_used"])
        self.assertEqual(request["idempotency_key"], _canonical_sha256({
            "domain": "aif.magiccloud-create/v2",
            **{key: value for key, value in request.items() if key != "idempotency_key"},
        }))

    def test_inventory_requires_valid_detached_signature_and_pinned_key(self) -> None:
        inventory = self._inventory(revision="etag-1", captured_second=0, issued_second=1)
        path, signature = self._write_signed("inventory", inventory)
        path.write_text(path.read_text(encoding="utf-8").replace("etag-1", "etag-forged"), encoding="utf-8")
        with self.assertRaises(SlotGateError):
            evaluate_slot_inventory(
                inventory_path=path,
                signature_path=signature,
                public_key_path=self.public_key,
                trusted_public_key_sha256=self.trusted,
                now=self.base_time + dt.timedelta(seconds=5),
            )
        path, signature = self._write_signed("inventory-untrusted", inventory)
        with self.assertRaises(SlotGateError):
            evaluate_slot_inventory(
                inventory_path=path,
                signature_path=signature,
                public_key_path=self.public_key,
                trusted_public_key_sha256={"0" * 64},
                now=self.base_time + dt.timedelta(seconds=5),
            )

    def test_signed_post_inventory_cannot_change_an_existing_slot(self) -> None:
        request, pre_path, pre_signature, pre = self._request()
        artifacts = self._post_and_receipt(request, pre, change_other_slot=True)
        with self.assertRaisesRegex(SlotGateError, "changed an existing slot"):
            self._validate(request, pre_path, pre_signature, *artifacts)

    def test_deployment_receipt_requires_a_valid_detached_signature(self) -> None:
        request, pre_path, pre_signature, pre = self._request()
        post_path, post_signature, receipt_path, receipt_signature = self._post_and_receipt(request, pre)
        receipt_path.write_text(
            receipt_path.read_text(encoding="utf-8").replace('"replace": false', '"replace": true'),
            encoding="utf-8",
        )
        with self.assertRaisesRegex(SlotGateError, "detached server signature"):
            self._validate(
                request, pre_path, pre_signature,
                post_path, post_signature, receipt_path, receipt_signature,
            )

    def test_cas_conflict_and_timeout_fail_closed(self) -> None:
        for field in ("conflict", "timed_out"):
            with self.subTest(field=field):
                request, pre_path, pre_signature, pre = self._request()
                artifacts = self._post_and_receipt(
                    request,
                    pre,
                    conflict=field == "conflict",
                    timed_out=field == "timed_out",
                )
                with self.assertRaisesRegex(SlotGateError, "CAS conflict, timeout"):
                    self._validate(request, pre_path, pre_signature, *artifacts)

    def test_receipt_timeline_and_unsigned_legacy_receipt_fail_closed(self) -> None:
        request, pre_path, pre_signature, pre = self._request()
        artifacts = self._post_and_receipt(request, pre, created_second=21)
        with self.assertRaisesRegex(SlotGateError, "timeline"):
            self._validate(request, pre_path, pre_signature, *artifacts)
        with self.assertRaisesRegex(SlotGateError, "signed receipt"):
            validate_deployment_receipt(request, {"result": "Passed"})


if __name__ == "__main__":
    unittest.main()
