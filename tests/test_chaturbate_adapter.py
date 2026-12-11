"""Tests for Chaturbate adapter and shared authentication pause."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from platforms.chaturbate.adapter import ChaturbateAdapter
from scenarios.inspect_interface import InspectInterfaceScenario
from core.dual_gate import PlatformGateDetected


class FakeChatElement:
    def __init__(self, *, text="", children=None, on_click=None, class_name=""):
        self.text_content = text
        self.children = children or {}
        self.on_click = on_click
        self.class_name = class_name
        self.selectors = []

    def is_displayed(self):
        return True

    def is_enabled(self):
        return True

    def get_attribute(self, name):
        if name in {"textContent", "innerText"}:
            return self.text_content
        if name == "value":
            return ""
        if name == "class":
            return self.class_name
        return ""

    def find_elements(self, _by, selector):
        self.selectors.append(selector)
        if "contenteditable" in selector:
            return self.children.get("field", [])
        if "SendButton" in selector:
            return self.children.get("send", [])
        return []

    def click(self):
        if self.on_click:
            self.on_click()

    def send_keys(self, value):
        self.text_content += value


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

    def test_stale_cloudflare_query_token_alone_is_not_a_manual_gate(self):
        adapter = ChaturbateAdapter()
        context = SimpleNamespace(
            driver=SimpleNamespace(
                current_url="https://chaturbate.com/some_model/?__cf_chl_rt_tk=temporary-token",
                execute_script=Mock(return_value={
                    "title": "Hayleex",
                    "password_field_count": 0,
                    "captcha_frame_count": 0,
                    "headings": [],
                    "controls": [],
                    "regions": [],
                }),
            )
        )
        gate = adapter.manual_gate_report(context)
        self.assertFalse(gate["detected"])
        self.assertEqual(gate["reason"], "no_visible_gate")

    def test_visible_cloudflare_interstitial_is_still_a_manual_gate(self):
        adapter = ChaturbateAdapter()
        context = SimpleNamespace(
            driver=SimpleNamespace(
                current_url="https://chaturbate.com/some_model/",
                execute_script=Mock(return_value={
                    "title": "Just a moment...",
                    "password_field_count": 0,
                    "captcha_frame_count": 0,
                    "headings": ["Checking your browser before accessing"],
                    "controls": [],
                    "regions": [],
                }),
            )
        )
        gate = adapter.manual_gate_report(context)
        self.assertTrue(gate["detected"])
        self.assertEqual(gate["reason"], "cloudflare_challenge")

    def test_detects_top_level_something_went_wrong_error(self):
        adapter = ChaturbateAdapter()
        context = SimpleNamespace(
            driver=SimpleNamespace(
                execute_script=Mock(return_value={
                    "title": "Chaturbate",
                    "texts": ["Something went wrong. Please refresh the page."],
                })
            )
        )
        report = adapter.transient_page_error_report(context)
        self.assertTrue(report["detected"])
        self.assertEqual(report["marker"], "something went wrong")

    def test_chaturbate_sends_only_to_the_public_composer(self):
        adapter = ChaturbateAdapter(chat_message_text="hiiii)")
        adapter.allowed_hosts = {"chaturbate.com"}
        field = FakeChatElement()
        button = FakeChatElement(
            on_click=lambda: setattr(field, "text_content", ""),
            class_name="Button SendButton SplitMode chat",
        )
        form = FakeChatElement(children={"field": [field], "send": [button]})
        driver = SimpleNamespace(
            current_url="https://chaturbate.com/some_model/",
            find_elements=Mock(return_value=[form]),
        )
        context = SimpleNamespace(driver=driver, logger=Mock())
        adapter.manual_gate_report = Mock(return_value={"detected": False})
        adapter.inspect_chat_interface = Mock(return_value={
            "chat_root_found": True,
            "composer_enabled": True,
        })

        result = adapter.send_public_chat_message(context)

        self.assertTrue(result["attempted"])
        self.assertTrue(result["sent"])
        self.assertEqual(result["status"], "sent_confirmed")
        self.assertEqual(field.text_content, "")
        self.assertEqual(driver.find_elements.call_args.args[1], "form.chat-input-form")

        second = adapter.send_public_chat_message(context)
        third = adapter.send_public_chat_message(context)
        self.assertEqual(second["status"], "sent_confirmed")
        self.assertEqual(third["status"], "room_send_limit_reached")

    def test_finds_public_composer_outside_form_using_logged_dom_classes(self):
        adapter = ChaturbateAdapter(chat_message_text="hiiii)")
        adapter.allowed_hosts = {"chaturbate.com"}
        field = FakeChatElement()
        button = FakeChatElement(
            on_click=lambda: setattr(field, "text_content", ""),
            class_name="Button SendButton SplitMode chat",
        )

        def find_elements(_by, selector):
            if selector == "form.chat-input-form":
                return []
            if "contenteditable" in selector:
                return [field]
            if "SendButton.chat" in selector:
                return [button]
            return []

        driver = SimpleNamespace(
            current_url="https://chaturbate.com/brazilians_doitbetter/",
            find_elements=Mock(side_effect=find_elements),
        )
        context = SimpleNamespace(driver=driver, logger=Mock())
        adapter.manual_gate_report = Mock(return_value={"detected": False})
        adapter.inspect_chat_interface = Mock(return_value={
            "chat_root_found": True,
            "composer_enabled": True,
        })

        result = adapter.send_public_chat_message(context)

        self.assertEqual(result["status"], "sent_confirmed")
        self.assertEqual(button.class_name, "Button SendButton SplitMode chat")

    def test_chaturbate_respects_two_attempts_per_room(self):
        adapter = ChaturbateAdapter(chat_message_text="hiiii)")
        self.assertTrue(adapter._reserve_public_chat_send_attempt("/room-a"))
        self.assertTrue(adapter._reserve_public_chat_send_attempt("/room-a"))
        self.assertFalse(adapter._reserve_public_chat_send_attempt("/room-a"))
        self.assertTrue(adapter._reserve_public_chat_send_attempt("/room-b"))

    def test_failed_card_click_does_not_fall_back_to_direct_navigation(self):
        adapter = ChaturbateAdapter()
        adapter.allowed_hosts = {"chaturbate.com"}
        adapter.open_selected_public_room = Mock(side_effect=RuntimeError("anchor_missing"))
        driver = SimpleNamespace(
            current_url="https://chaturbate.com/",
            get=Mock(),
        )
        context = SimpleNamespace(driver=driver)

        with self.assertRaises(RuntimeError):
            adapter.open_public_room_candidate(
                context, {"href": "https://chaturbate.com/some_model/"}
            )

        driver.get.assert_not_called()

    def test_auth_watchdog_stops_without_terminal_prompt(self):
        context = Mock()
        context.logger = Mock()
        context.gate_watchdog = Mock(
            side_effect=PlatformGateDetected("chaturbate", "cloudflare_challenge")
        )
        with patch("builtins.input", side_effect=AssertionError("input must not be called")) as input_mock:
            with self.assertRaises(PlatformGateDetected):
                InspectInterfaceScenario._wait_if_manual_gate(context, Mock())
        input_mock.assert_not_called()
        context.gate_watchdog.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
