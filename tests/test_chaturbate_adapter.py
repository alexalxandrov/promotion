"""Tests for Chaturbate adapter and shared authentication pause."""
from __future__ import annotations

import unittest
from unittest.mock import Mock, patch

from platforms.chaturbate.adapter import ChaturbateAdapter
from scenarios.inspect_interface import InspectInterfaceScenario


class ChaturbateAdapterTests(unittest.TestCase):
    def test_only_official_chaturbate_host_is_allowed(self):
        adapter = ChaturbateAdapter()
        context = Mock()
        context.config.platforms = {"chaturbate": {"base_url": "https://chaturbate.com/"}}
        context.driver.get = Mock()
        adapter.initialize(context)
        self.assertEqual(adapter.name, "chaturbate")
        self.assertTrue(adapter.is_allowed_public_landing_url("https://chaturbate.com/"))
        self.assertTrue(adapter.is_allowed_public_room_url("https://chaturbate.com/some_model/"))
        self.assertFalse(adapter.is_allowed_public_room_url("https://example.com/some_model/"))
        self.assertFalse(adapter.is_allowed_public_room_url("http://chaturbate.com/some_model/"))
        context.driver.get.assert_called_once_with("https://chaturbate.com/")

    def test_rejects_non_official_configured_url(self):
        adapter = ChaturbateAdapter()
        context = Mock()
        context.config.platforms = {"chaturbate": {"base_url": "https://example.com/"}}
        with self.assertRaises(ValueError):
            adapter.initialize(context)

    def test_auth_watchdog_waits_until_both_sites_are_clear(self):
        context = Mock()
        context.logger = Mock()
        context.gate_watchdog = Mock(side_effect=[True, True, False])
        with patch("builtins.input") as input_mock, patch("scenarios.inspect_interface.time.sleep"):
            resumed = InspectInterfaceScenario._wait_if_manual_gate(context, Mock())
        self.assertTrue(resumed)
        self.assertEqual(input_mock.call_count, 2)
        self.assertEqual(context.gate_watchdog.call_count, 3)


if __name__ == "__main__":
    unittest.main()
