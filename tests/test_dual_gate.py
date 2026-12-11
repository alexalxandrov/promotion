"""Tests for non-interactive, per-platform protective-gate handling."""
from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from core.dual_gate import DualGateCoordinator, PlatformGateDetected


class DualGateCoordinatorTests(unittest.TestCase):
    def test_gate_stops_only_affected_platform_without_terminal_input(self):
        logger = Mock()
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), logger)

        blocked_platform = Mock()
        blocked_platform.name = "chaturbate"
        blocked_platform.manual_gate_report.return_value = {
            "detected": True,
            "reason": "cloudflare_challenge",
        }
        peer_platform = Mock()
        peer_platform.name = "stripchat"
        peer_platform.manual_gate_report.return_value = {"detected": False}

        blocked_context = Mock(platform_name="chaturbate")
        peer_context = Mock(platform_name="stripchat")

        with patch("builtins.input", side_effect=AssertionError("input must not be called")) as prompt:
            with self.assertRaises(PlatformGateDetected) as raised:
                coordinator.wait_if_needed(blocked_context, blocked_platform)

            self.assertEqual(raised.exception.platform_name, "chaturbate")
            self.assertEqual(raised.exception.reason, "cloudflare_challenge")
            self.assertFalse(coordinator.wait_if_needed(peer_context, peer_platform))

        prompt.assert_not_called()
        peer_platform.manual_gate_report.assert_called_once_with(peer_context)

    def test_verification_error_aborts_peer_at_its_next_checkpoint(self):
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), Mock())
        blocked_platform = Mock()
        blocked_platform.name = "chaturbate"
        blocked_platform.manual_gate_report.side_effect = RuntimeError("webdriver lost")
        blocked_context = Mock(platform_name="chaturbate")

        with self.assertRaisesRegex(RuntimeError, "Could not verify"):
            coordinator.wait_if_needed(blocked_context, blocked_platform)

        peer_platform = Mock()
        peer_platform.name = "stripchat"
        peer_context = Mock(platform_name="stripchat")
        with self.assertRaisesRegex(RuntimeError, "peer failed"):
            coordinator.wait_if_needed(peer_context, peer_platform)


if __name__ == "__main__":
    unittest.main()
