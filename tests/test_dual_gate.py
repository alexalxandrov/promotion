"""Tests for coordinated manual-auth pauses across parallel site workers."""
from __future__ import annotations

import threading
import unittest
from unittest.mock import Mock, patch

from core.dual_gate import DualGateCoordinator


class DualGateCoordinatorTests(unittest.TestCase):
    def test_gate_in_one_site_waits_for_both_sites_to_clear(self):
        logger = Mock()
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), logger)
        primary = Mock()
        secondary = Mock()
        primary.name = "stripchat"
        secondary.name = "chaturbate"
        primary.has_manual_gate.side_effect = [True, False]
        secondary.has_manual_gate.side_effect = [False, False]
        primary_context = Mock(platform_name="stripchat")
        secondary_context = Mock(platform_name="chaturbate")
        entered = threading.Event()
        completed = []

        def primary_worker():
            with patch("builtins.input", side_effect=lambda *_: entered.set()):
                completed.append(
                    coordinator.wait_if_needed(primary_context, primary)
                )

        def secondary_worker():
            # The secondary worker reaches its checkpoint while Stripchat is gated.
            completed.append(
                coordinator.wait_if_needed(secondary_context, secondary)
            )

        first = threading.Thread(target=primary_worker)
        second = threading.Thread(target=secondary_worker)
        first.start()
        self.assertTrue(entered.wait(timeout=2))
        second.start()
        first.join(timeout=3)
        second.join(timeout=3)

        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(len(completed), 2)
        self.assertTrue(all(completed))
        self.assertEqual(primary.has_manual_gate.call_count, 2)
        self.assertGreaterEqual(secondary.has_manual_gate.call_count, 1)

    def test_verification_error_aborts_both_workers(self):
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), Mock())
        platform = Mock()
        platform.name = "stripchat"
        platform.has_manual_gate.side_effect = RuntimeError("webdriver lost")
        context = Mock(platform_name="stripchat")
        with self.assertRaisesRegex(RuntimeError, "Could not verify"):
            coordinator.wait_if_needed(context, platform)


if __name__ == "__main__":
    unittest.main()
