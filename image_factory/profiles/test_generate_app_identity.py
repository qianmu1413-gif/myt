from __future__ import annotations

import unittest
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
BUILD = HERE.parent / "build" / "aif_phone14"
if str(BUILD) not in sys.path:
    sys.path.insert(0, str(BUILD))

from compile_instance import compile_instance  # noqa: E402
from generate_app_identity import generate_app_identity  # noqa: E402


SIGNER_A = "a" * 64
SIGNER_B = "b" * 64


class AppIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.deployment = compile_instance(
            HERE / "aif_phone14.json",
            HERE / "aif_phone14_identity_recipe.json",
            BUILD / "build_contract.json",
            "ctf-app-identity-001",
            0,
        )

    def _state(self, package="com.aif.ctf.probe", signer=SIGNER_A, user=0, provider=0, app=0):
        return generate_app_identity(
            self.deployment, package, signer, user, provider, app
        )

    def test_values_are_deterministic_and_distinct(self):
        first = self._state()
        second = self._state()
        self.assertEqual(first, second)
        self.assertEqual(len({first["oaid"], first["vaid"], first["aaid"]}), 3)
        for field in ("oaid", "vaid", "aaid"):
            self.assertRegex(first[field], r"^[0-9a-f]{32}$")

    def test_app_scope_changes_only_aaid_for_same_signer(self):
        first = self._state(package="com.aif.ctf.one")
        second = self._state(package="com.aif.ctf.two")
        self.assertEqual(first["oaid"], second["oaid"])
        self.assertEqual(first["vaid"], second["vaid"])
        self.assertNotEqual(first["aaid"], second["aaid"])

    def test_signer_and_user_scopes_are_isolated(self):
        baseline = self._state()
        signer = self._state(signer=SIGNER_B)
        user = self._state(user=10)
        for changed in (signer, user):
            self.assertEqual(baseline["oaid"], changed["oaid"])
            self.assertNotEqual(baseline["vaid"], changed["vaid"])
            self.assertNotEqual(baseline["aaid"], changed["aaid"])

    def test_reset_scopes_are_enforced(self):
        baseline = self._state()
        app_reset = self._state(app=1)
        provider_reset = self._state(provider=1)
        self.assertEqual(baseline["oaid"], app_reset["oaid"])
        self.assertEqual(baseline["vaid"], app_reset["vaid"])
        self.assertNotEqual(baseline["aaid"], app_reset["aaid"])
        for field in ("oaid", "vaid", "aaid"):
            self.assertNotEqual(baseline[field], provider_reset[field])

    def test_framework_and_gms_boundaries_are_explicit(self):
        state = self._state()
        self.assertEqual(state["android_id"]["owner"], "android_framework_ssaid")
        self.assertFalse(state["android_id"]["factory_value_generated_here"])
        self.assertFalse(state["gaid"]["available"])
        self.assertTrue(state["gaid"]["synthetic_fallback_forbidden"])
        self.assertEqual(state["runtime_integration"]["result"], "NotRun")
        self.assertEqual(state["runtime_integration"]["status"], "Unknown")


if __name__ == "__main__":
    unittest.main()
