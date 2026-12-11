"""Tests for the Chaturbate one-time public-room reload retry."""
from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from scenarios.inspect_interface import InspectInterfaceScenario


class ChaturbateRoomReloadTests(unittest.TestCase):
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
            result = InspectInterfaceScenario._reload_chaturbate_room_once(
                self.context, self.platform, already_reloaded=False, timeout=18
            )

        self.assertTrue(result)
        gate_check.assert_called_once_with(self.context, self.platform)
        self.context.driver.refresh.assert_called_once_with()
        wait_page.assert_called_once()
        self.assertIn("Chaturbate public room after one reload", wait_page.call_args.args[1])

    def test_reload_is_not_repeated(self):
        result = InspectInterfaceScenario._reload_chaturbate_room_once(
            self.context, self.platform, already_reloaded=True, timeout=18
        )
        self.assertFalse(result)
        self.context.driver.refresh.assert_not_called()

    def test_reload_is_only_for_chaturbate(self):
        self.platform.name = "stripchat"
        result = InspectInterfaceScenario._reload_chaturbate_room_once(
            self.context, self.platform, already_reloaded=False, timeout=18
        )
        self.assertFalse(result)
        self.context.driver.refresh.assert_not_called()


if __name__ == "__main__":
    unittest.main()
