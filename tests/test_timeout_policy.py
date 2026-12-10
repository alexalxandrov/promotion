"""Regression tests for the faster configurable inspection timing."""
import unittest

from core.config import load_config


class TimeoutPolicyTests(unittest.TestCase):
    def test_runtime_waits_use_the_faster_configured_values(self):
        config = load_config()
        self.assertEqual(config.runtime.page_load_timeout, 30)
        self.assertEqual(config.runtime.implicit_wait, 2)
        self.assertEqual(config.runtime.explicit_wait, 10)

    def test_inspection_waits_use_the_faster_configured_values(self):
        config = load_config()
        self.assertEqual(config.inspection.dynamic_wait, 20)
        self.assertEqual(config.inspection.landing_page_timeout, 20)
        self.assertEqual(config.inspection.room_discovery_timeout, 15)
        self.assertEqual(config.inspection.room_load_timeout, 18)
        self.assertEqual(config.inspection.random_selection_delay_seconds, 2)
        self.assertEqual(config.inspection.scan_interval_seconds, 0.5)
        self.assertEqual(config.inspection.scroll_interval_seconds, 1.5)
        self.assertEqual(config.inspection.room_poll_interval_seconds, 0.35)
        self.assertEqual(config.inspection.video_probe_after_seconds, 2)
        self.assertEqual(config.inspection.video_control_wait_seconds, 6)
        self.assertEqual(config.inspection.max_room_attempts, 12)

    def test_automatic_mirror_discovery_is_disabled(self):
        config = load_config()
        self.assertFalse(config.platforms["stripchat"]["mirror_discovery"]["enabled"])


if __name__ == "__main__":
    unittest.main()
