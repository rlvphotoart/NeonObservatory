"""Keep the version shown in the app in step with the VERSION file used by the builds."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class VersionTests(unittest.TestCase):
    def test_app_version_matches_version_file(self) -> None:
        source = (ROOT / "neon_observatory_macos.py").read_text(encoding="utf-8")
        match = re.search(r'^APP_VERSION = "([^"]+)"$', source, re.MULTILINE)
        self.assertIsNotNone(match, "APP_VERSION constant not found")
        self.assertEqual(match.group(1), (ROOT / "VERSION").read_text(encoding="utf-8").strip())


if __name__ == "__main__":
    unittest.main()
