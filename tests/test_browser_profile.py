"""Tests for persistent local browser-profile configuration."""
from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core.browser import BrowserManager
from core.config import RuntimeConfig


class TestPersistentChromeProfile(unittest.TestCase):
    def test_chrome_uses_configured_persistent_profile_directory(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            profile_dir = Path(temp_dir) / "promotion-profile"
            config = RuntimeConfig(
                platform="stripchat",
                scenario="inspect",
                browser="chrome",
                headless=False,
                page_load_timeout=60,
                implicit_wait=60,
                explicit_wait=60,
                chrome_user_data_dir=str(profile_dir),
            )
            manager = BrowserManager(config, Mock())
            fake_driver = Mock()

            with (
                patch.object(BrowserManager, "_find_chromium_binary", return_value=None),
                patch("core.browser.webdriver.Chrome", return_value=fake_driver) as chrome,
            ):
                result = manager._start_chrome()

            self.assertIs(result, fake_driver)
            self.assertTrue(profile_dir.is_dir())
            options = chrome.call_args.kwargs["options"]
            expected_argument = f"--user-data-dir={profile_dir.resolve()}"
            self.assertIn(expected_argument, options.arguments)

            if os.name == "posix":
                self.assertEqual(stat.S_IMODE(profile_dir.stat().st_mode), 0o700)


if __name__ == "__main__":
    unittest.main()
