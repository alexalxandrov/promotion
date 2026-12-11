"""Tests for the one-time public-room reload retry on both platforms."""
from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from scenarios.inspect_interface import InspectInterfaceScenario


class PublicRoomReloadTests(unittest.TestCase):
    def setUp(self):
        self.context = Mock()
        self.context.driver.current_url = "https://chaturbate.com/example_room/"
        self.platform = Mock()
        self.platform.name = "chaturbate"
        self.platform.classify_public_route.return_value = "public_room"

    def test_reload_refreshes_same_public_room_and_returns_to_scenario(self):
        with (
            patch.object(InspectInterfaceScenario, "_wait_if_manual_gate") as gate_check,
            patch.object(InspectInterfaceScenario, "_wait_for_document") as wait_page,
        ):
            result = InspectInterfaceScenario._reload_public_room_once(
                self.context, self.platform, already_reloaded=False, timeout=18
            )

        self.assertTrue(result)
        gate_check.assert_called_once_with(self.context, self.platform)
        self.context.driver.refresh.assert_called_once_with()
        wait_page.assert_called_once()
        self.assertIn("public room after one reload", wait_page.call_args.args[1])

    def test_continuous_room_scan_retries_after_an_empty_chaturbate_listing(self):
        from types import SimpleNamespace

        candidate = {
            "href": "https://chaturbate.com/example_room/",
            "label": "Example",
        }
        driver = SimpleNamespace(
            current_url="https://chaturbate.com/",
            refresh=Mock(),
        )
        context = SimpleNamespace(driver=driver, logger=Mock())
        platform = Mock()
        platform.name = "chaturbate"
        platform.is_allowed_public_landing_url.side_effect = (
            lambda url: url == "https://chaturbate.com/"
        )
        platform.is_allowed_public_room_url.side_effect = (
            lambda url: url == candidate["href"]
        )
        platform.matches_preferred_room_url.side_effect = (
            lambda current, expected: current == expected
        )
        platform.find_public_room_candidates.side_effect = [[], [candidate]]

        def open_candidate(_context, selected):
            driver.current_url = selected["href"]
            return "card_click"

        platform.open_public_room_candidate.side_effect = open_candidate

        with (
            patch.object(InspectInterfaceScenario, "_wait_if_manual_gate"),
            patch.object(InspectInterfaceScenario, "_wait_for_document"),
            patch.object(
                InspectInterfaceScenario,
                "_refresh_public_room_candidates",
                return_value=[],
            ),
            patch("scenarios.inspect_interface.time.sleep"),
        ):
            selected = InspectInterfaceScenario._open_public_room_until_available(
                context,
                platform,
                candidate_pool={},
                attempted_candidates=set(),
                discovery_timeout=0,
                scan_interval=0.1,
                scroll_interval=0.1,
                poll_interval=0.1,
            )

        self.assertEqual(selected, candidate)
        self.assertEqual(platform.find_public_room_candidates.call_count, 2)
        driver.refresh.assert_called_once_with()

    def test_continuous_room_scan_also_recovers_stripchat(self):
        from types import SimpleNamespace

        candidate = {
            "href": "https://stripchat.com/example_room/",
            "label": "Example",
        }
        driver = SimpleNamespace(
            current_url="https://stripchat.com/",
            refresh=Mock(),
        )
        context = SimpleNamespace(driver=driver, logger=Mock())
        platform = Mock()
        platform.name = "stripchat"
        platform.fresh_room_candidates_only = False
        platform.is_allowed_public_landing_url.side_effect = (
            lambda url: url == "https://stripchat.com/"
        )
        platform.is_allowed_public_room_url.side_effect = (
            lambda url: url == candidate["href"]
        )
        platform.matches_preferred_room_url.side_effect = (
            lambda current, expected: current == expected
        )
        platform.find_public_room_candidates.side_effect = [[], [candidate]]

        def open_candidate(_context, selected):
            driver.current_url = selected["href"]
            return "card_click"

        platform.open_public_room_candidate.side_effect = open_candidate

        with (
            patch.object(InspectInterfaceScenario, "_wait_if_manual_gate"),
            patch.object(InspectInterfaceScenario, "_wait_for_document"),
            patch.object(
                InspectInterfaceScenario,
                "_refresh_public_room_candidates",
                return_value=[],
            ),
            patch("scenarios.inspect_interface.time.sleep"),
        ):
            selected = InspectInterfaceScenario._open_public_room_until_available(
                context,
                platform,
                candidate_pool={},
                attempted_candidates=set(),
                discovery_timeout=0,
                scan_interval=0.1,
                scroll_interval=0.1,
                poll_interval=0.1,
            )

        self.assertEqual(selected, candidate)
        self.assertEqual(platform.find_public_room_candidates.call_count, 2)
        driver.refresh.assert_called_once_with()

    def test_reload_is_not_repeated(self):
        result = InspectInterfaceScenario._reload_public_room_once(
            self.context, self.platform, already_reloaded=True, timeout=18
        )
        self.assertFalse(result)
        self.context.driver.refresh.assert_not_called()

    def test_reload_also_supports_stripchat(self):
        self.platform.name = "stripchat"
        self.context.driver.current_url = "https://stripchat.com/example_room/"
        with (
            patch.object(InspectInterfaceScenario, "_wait_if_manual_gate"),
            patch.object(InspectInterfaceScenario, "_wait_for_document"),
        ):
            result = InspectInterfaceScenario._reload_public_room_once(
                self.context, self.platform, already_reloaded=False, timeout=18
            )
        self.assertTrue(result)
        self.context.driver.refresh.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
