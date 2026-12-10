"""Regression tests for the one-minute timeout policy."""
import unittest

from core.config import load_config


class TimeoutPolicyTests(unittest.TestCase):
    def test_runtime_timeouts_are_exactly_one_minute(self):
        config = load_config()
        self.assertEqual(config.runtime.page_load_timeout, 60)
        self.assertEqual(config.runtime.implicit_wait, 60)
        self.assertEqual(config.runtime.explicit_wait, 60)

    def test_inspection_timeouts_are_exactly_one_minute(self):
        config = load_config()
        self.assertEqual(config.inspection.dynamic_wait, 60)
        self.assertEqual(config.inspection.landing_page_timeout, 60)
        self.assertEqual(config.inspection.room_discovery_timeout, 60)
        self.assertEqual(config.inspection.room_load_timeout, 60)

    def test_automatic_mirror_discovery_is_disabled(self):
        config = load_config()
        self.assertFalse(config.platforms["stripchat"]["mirror_discovery"]["enabled"])


if __name__ == "__main__":
    unittest.main()
