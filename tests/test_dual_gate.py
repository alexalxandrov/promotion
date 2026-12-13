"""Tests for non-interactive, per-platform protective-gate handling."""
from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from core.dual_gate import (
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

    def test_persistent_cloudflare_still_stops_stripchat_after_one_refresh(self):
        logger = Mock()
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), logger)
        platform = Mock()
        platform.name = "stripchat"
        platform.manual_gate_report.return_value = {
            "detected": True,
            "reason": "cloudflare_challenge",
            "marker": "just a moment",
        }
        driver = Mock()
        driver.current_url = "https://stripchat.com/example_room/"
        context = Mock(platform_name="stripchat", driver=driver)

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
            with self.assertRaises(PlatformGateDetected) as raised:
                coordinator.wait_if_needed(context, platform)

        self.assertEqual(raised.exception.platform_name, "stripchat")
        self.assertEqual(raised.exception.reason, "cloudflare_challenge_persisted")
        driver.refresh.assert_called_once_with()
        self.assertGreaterEqual(clock.now, CLOUDFLARE_REFRESH_GRACE_SECONDS)

    def test_persistent_cloudflare_waits_until_normal_public_page_returns(self):
        logger = Mock()
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), logger)
        platform = Mock()
        platform.name = "chaturbate"

        class FakeClock:
            now = 0.0

            def monotonic(self):
                return self.now

            def sleep(self, seconds):
                self.now += seconds

        clock = FakeClock()
        platform.manual_gate_report.side_effect = lambda _context: {
            "detected": clock.now < 50.0,
            "reason": "cloudflare_challenge" if clock.now < 50.0 else "no_visible_gate",
            "marker": "just a moment" if clock.now < 50.0 else None,
        }
        platform.classify_public_route.return_value = "public_room"

        driver = Mock()
        driver.current_url = "https://chaturbate.com/example_room/?__cf_chl_rt_tk=x"
        driver.execute_script.return_value = {"ready": "complete", "body": True}
        context = Mock(platform_name="chaturbate", driver=driver)

        with (
            patch("core.dual_gate.time.sleep", side_effect=clock.sleep),
            patch("core.dual_gate.time.monotonic", side_effect=clock.monotonic),
        ):
            result = coordinator.wait_if_needed(context, platform)

        self.assertFalse(result)
        self.assertEqual(driver.refresh.call_count, 3)
        self.assertGreaterEqual(clock.now, 50.0)
        self.assertGreater(platform.manual_gate_report.call_count, 90)
        logger.info.assert_any_call(
            "[CLOUDFLARE] Challenge cleared; ordinary public page is ready "
            "(route=%s, url=%s). Resuming %s.",
            "public_room",
            "https://chaturbate.com/example_room/",
            "chaturbate",
        )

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

    def test_indeterminate_gate_inspection_retries_until_diagnostic_recovers(self):
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), Mock())
        platform = Mock()
        platform.name = "stripchat"
        platform.manual_gate_report.side_effect = [
            {
                "detected": True,
                "reason": "gate_inspection_unavailable",
                "confirmed": False,
            },
            {
                "detected": True,
                "reason": "gate_inspection_unavailable",
                "confirmed": False,
            },
            {"detected": False, "reason": "no_visible_gate", "confirmed": True},
        ]
        driver = Mock()
        driver.current_url = "https://stripchat.com/example_room/"
        context = Mock(platform_name="stripchat", driver=driver)

        class FakeClock:
            now = 0.0

            def sleep(self, seconds):
                self.now += seconds

        clock = FakeClock()
        with patch("core.dual_gate.time.sleep", side_effect=clock.sleep):
            result = coordinator.wait_if_needed(context, platform)

        self.assertFalse(result)
        self.assertEqual(platform.manual_gate_report.call_count, 3)
        self.assertEqual(clock.now, 10.0)

    def test_indeterminate_gate_inspection_does_not_hide_a_later_confirmed_gate(self):
        coordinator = DualGateCoordinator(("stripchat", "chaturbate"), Mock())
        platform = Mock()
        platform.name = "stripchat"
        platform.manual_gate_report.side_effect = [
            {"detected": True, "reason": "gate_inspection_unavailable"},
            {"detected": True, "reason": "verification_phrase"},
        ]
        context = Mock(platform_name="stripchat", driver=Mock())
        with patch("core.dual_gate.time.sleep"):
            with self.assertRaises(PlatformGateDetected) as raised:
                coordinator.wait_if_needed(context, platform)

        self.assertEqual(raised.exception.reason, "verification_phrase")
        self.assertEqual(platform.manual_gate_report.call_count, 2)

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
