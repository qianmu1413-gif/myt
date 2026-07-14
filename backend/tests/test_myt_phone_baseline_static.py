import re
import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
PHONE_BASELINE = PROJECT_ROOT / "selfbuilt-myt-image" / "rootfs" / "system" / "bin" / "myt-phone-baseline.sh"


class MytPhoneBaselineStaticTests(unittest.TestCase):
    def test_sms_seed_has_at_least_three_inbox_rows(self):
        source = PHONE_BASELINE.read_text(encoding="utf-8")
        match = re.search(r"seed_sms_rows\(\) \{\n(?P<body>.*?)\n\}", source, re.S)

        self.assertIsNotNone(match)
        inbox_rows = re.findall(r"^\s*insert_sms inbox\b", match.group("body"), re.M)
        self.assertGreaterEqual(len(inbox_rows), 3)


if __name__ == "__main__":
    unittest.main()
