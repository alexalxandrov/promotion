"""Tests for non-interactive, per-platform protective-gate handling."""
from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from core.dual_gate import (
    CLOUDFLARE_MANUAL_WAIT_POLL_SECONDS,
    CLOUDFLARE_REFRESH_GRACE_SECONDS,
    DualGateCoordinator,
    PlatformGateDetected,
)


class DualGateCoordinatorTests(unittest.TestCase):
    def test_gate_stops_only_affected_platform_without_terminal_input(self):
        logger = Mock()
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), logger)

        blocked_platform = Mock()
        blocked_platform.name = "chaturbate"
        blocked_platform.manual_gate_report.return_value = {
            "detected": True,
            "reason": "captcha_element",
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
            self.assertEqual(raised.exception.reason, "captcha_element")
            self.assertFalse(coordinator.wait_if_needed(peer_context, peer_platform))

        prompt.assert_not_called()
        peer_platform.manual_gate_report.assert_called_once_with(peer_context)

    def test_cloudflare_interstitial_gets_one_normal_refresh_and_is_rechecked(self):
        logger = Mock()
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), logger)
        platform = Mock()
        platform.name = "chaturbate"
        platform.manual_gate_report.side_effect = [
            {"detected": True, "reason": "cloudflare_challenge"},
            {"detected": False, "reason": "no_visible_gate"},
        ]
        driver = Mock()
        driver.current_url = "https://chaturbate.com/example_room/?__cf_chl_rt_tk=x"
        context = Mock(platform_name="chaturbate", driver=driver)

        with patch("core.dual_gate.time.sleep"):
            result = coordinator.wait_if_needed(context, platform)

        self.assertFalse(result)
        driver.refresh.assert_called_once_with()
        self.assertEqual(platform.manual_gate_report.call_count, 2)

    def test_cloudflare_challenge_that_clears_during_grace_period_resumes(self):
        logger = Mock()
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), logger)
        platform = Mock()
        platform.name = "chaturbate"
        # First report detects Cloudflare; subsequent passive checks remain blocked
        # briefly, then show the ordinary page has loaded.
        platform.manual_gate_report.side_effect = [
            {"detected": True, "reason": "cloudflare_challenge"},
            {"detected": True, "reason": "cloudflare_challenge"},
            {"detected": True, "reason": "cloudflare_challenge"},
            {"detected": False, "reason": "no_visible_gate"},
        ]
        driver = Mock()
        driver.current_url = "https://chaturbate.com/example_room/?__cf_chl_rt_tk=x"
        context = Mock(platform_name="chaturbate", driver=driver)

        class FakeClock:
            now = 0.0

            def monotonic(self):
                return self.now

            def sleep(self, seconds):
                self.now += seconds

        clock = FakeClock()
        with (
            patch("core.dual_gate.time.sleep", side_effect=clock.sleep),
            patch("core.dual_gate.time.monotonic", side_effect=clock.monotonic),
        ):
            result = coordinator.wait_if_needed(context, platform)

        self.assertFalse(result)
        driver.refresh.assert_called_once_with()
        self.assertEqual(platform.manual_gate_report.call_count, 4)
        self.assertLessEqual(clock.now, CLOUDFLARE_REFRESH_GRACE_SECONDS)

    def test_persistent_cloudflare_waits_for_manual_clear_without_second_refresh(self):
        logger = Mock()
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), logger)
        platform = Mock()
        platform.name = "chaturbate"
        # Initial detection + passive refresh grace + one manual-clear poll.
        platform.manual_gate_report.side_effect = (
            [{"detected": True, "reason": "cloudflare_challenge"}]
            + [{"detected": True, "reason": "cloudflare_challenge"}] * 30
            + [{"detected": False, "reason": "no_visible_gate"}]
        )
        driver = Mock()
        driver.current_url = "https://chaturbate.com/example_room/?__cf_chl_rt_tk=x"
        context = Mock(
            platform_name="chaturbate",
            driver=driver,
            stop_event=None,
        )

        class FakeClock:
            now = 0.0

            def monotonic(self):
                return self.now

            def sleep(self, seconds):
                self.now += seconds

        clock = FakeClock()
        with (
            patch("core.dual_gate.time.sleep", side_effect=clock.sleep),
            patch("core.dual_gate.time.monotonic", side_effect=clock.monotonic),
        ):
            result = coordinator.wait_if_needed(context, platform)

        self.assertFalse(result)
        driver.refresh.assert_called_once_with()
        self.assertGreaterEqual(clock.now, CLOUDFLARE_REFRESH_GRACE_SECONDS)
        self.assertEqual(platform.manual_gate_report.call_count, 32)
        logger.assert_not_called()

    def test_manual_cloudflare_wait_exits_on_operator_stop_event(self):
        logger = Mock()
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), logger)
        platform = Mock()
        platform.name = "chaturbate"
        platform.manual_gate_report.return_value = {
            "detected": True,
            "reason": "cloudflare_challenge",
        }
        driver = Mock()
        driver.current_url = "https://chaturbate.com/example_room/"
        event = Mock()
        event.is_set.return_value = False
        context = Mock(
            platform_name="chaturbate",
            driver=driver,
            stop_event=event,
        )

        class FakeClock:
            now = 0.0

            def monotonic(self):
                return self.now

            def sleep(self, seconds):
                self.now += seconds
                if self.now >= CLOUDFLARE_REFRESH_GRACE_SECONDS + CLOUDFLARE_MANUAL_WAIT_POLL_SECONDS:
                    event.is_set.return_value = True

        clock = FakeClock()
        with (
            patch("core.dual_gate.time.sleep", side_effect=clock.sleep),
            patch("core.dual_gate.time.monotonic", side_effect=clock.monotonic),
        ):
            result = coordinator.wait_if_needed(context, platform)

        self.assertFalse(result)
        driver.refresh.assert_called_once_with()
        self.assertTrue(event.is_set())


    def test_transient_site_error_gets_one_normal_refresh_and_is_rechecked(self):
        logger = Mock()
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), logger)

        class TransientErrorPlatform:
            name = "chaturbate"

            def __init__(self):
                self.error_reports = iter([
                    {"detected": True, "marker": "something went wrong"},
                    {"detected": False, "marker": None},
                ])

            def manual_gate_report(self, _context):
                return {"detected": False, "reason": "no_visible_gate"}

            def transient_page_error_report(self, _context):
                return next(self.error_reports)

        platform = TransientErrorPlatform()
        driver = Mock()
        driver.current_url = "https://chaturbate.com/example_room/"
        context = Mock(platform_name="chaturbate", driver=driver)

        with patch("core.dual_gate.time.sleep"):
            result = coordinator.wait_if_needed(context, platform)

        self.assertFalse(result)
        driver.refresh.assert_called_once_with()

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
