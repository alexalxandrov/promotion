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


class FakeContentEditableField:
    """Contenteditable with hidden placeholder DOM text but an empty visible value."""

    tag_name = "div"

    def __init__(self):
        self.visible_text = ""
        self.sent = []
        self.clicked = 0
        self.placeholder_dom_text = "placeholder helper text"

    def is_displayed(self):
        return True

    def is_enabled(self):
        return True

    def get_attribute(self, name):
        if name == "contenteditable":
            return "true"
        if name == "textContent":
            return self.visible_text or self.placeholder_dom_text
        if name == "innerText":
            return self.visible_text
        if name == "class":
            return "chat-input-field"
        return ""

    def get_property(self, name):
        if name == "innerText":
            return self.visible_text
        if name == "isContentEditable":
            return True
        if name == "value":
            return None
        return None

    @property
    def text(self):
        return self.visible_text

    def click(self):
        self.clicked += 1

    def send_keys(self, value):
        self.sent.append(value)
        self.visible_text += value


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

    def test_detects_token_only_chat_notice(self):
        adapter = ChaturbateAdapter()
        context = SimpleNamespace(
            driver=SimpleNamespace(
                execute_script=Mock(return_value={"detected": True})
            )
        )

        report = adapter.room_chat_restriction_report(context)

        self.assertTrue(report["detected"])
        self.assertEqual(report["reason"], "chat_restricted_tokens")
        self.assertIn("only allows members to chat", report["marker"])

    def test_token_restricted_room_is_not_typed_into(self):
        adapter = ChaturbateAdapter()
        adapter.allowed_hosts = {"chaturbate.com"}
        context = SimpleNamespace(
            driver=SimpleNamespace(current_url="https://chaturbate.com/some_model/"),
            logger=Mock(),
        )
        adapter.room_chat_restriction_report = Mock(return_value={
            "detected": True,
            "reason": "chat_restricted_tokens",
        })
        adapter.inspect_chat_interface = Mock(
            side_effect=AssertionError("restricted room must be skipped before composer inspection")
        )

        result = adapter.type_public_chat_draft(context)

        self.assertEqual(result["status"], "chat_restricted_tokens")
        adapter.inspect_chat_interface.assert_not_called()

    def test_types_one_public_chat_draft_without_clicking_send(self):
        adapter = ChaturbateAdapter()
        adapter.allowed_hosts = {"chaturbate.com"}
        field = FakeChatElement()
        send_click = Mock()
        button = FakeChatElement(
            on_click=send_click,
            class_name="Button SendButton SplitMode chat",
        )
        form = FakeChatElement(children={"field": [field], "send": [button]})
        driver = SimpleNamespace(
            current_url="https://chaturbate.com/some_model/",
            find_elements=Mock(return_value=[form]),
        )
        context = SimpleNamespace(driver=driver, logger=Mock())
        adapter.room_chat_restriction_report = Mock(return_value={"detected": False})
        adapter.inspect_chat_interface = Mock(return_value={
            "chat_root_found": True,
            "composer_enabled": True,
        })

        result = adapter.type_public_chat_draft(context)

        self.assertTrue(result["attempted"])
        self.assertFalse(result["sent"])
        self.assertEqual(result["status"], "draft_typed")
        self.assertEqual(field.text_content, "hiiii)")
        send_click.assert_not_called()

        second = adapter.type_public_chat_draft(context)
        self.assertEqual(second["status"], "draft_probe_already_completed")

    def test_finds_public_composer_outside_form_for_draft_probe(self):
        adapter = ChaturbateAdapter()
        adapter.allowed_hosts = {"chaturbate.com"}
        field = FakeChatElement()

        def find_elements(_by, selector):
            if selector == "form.chat-input-form":
                return []
            if "contenteditable" in selector:
                return [field]
            return []

        driver = SimpleNamespace(
            current_url="https://chaturbate.com/some_model/",
            find_elements=Mock(side_effect=find_elements),
        )
        context = SimpleNamespace(driver=driver, logger=Mock())
        adapter.room_chat_restriction_report = Mock(return_value={"detected": False})
        adapter.inspect_chat_interface = Mock(return_value={
            "chat_root_found": True,
            "composer_enabled": True,
        })

        result = adapter.type_public_chat_draft(context)

        self.assertEqual(result["status"], "draft_typed")
        self.assertEqual(field.text_content, "hiiii)")

    def test_public_send_uses_shared_bounded_delivery_confirmation(self):
        adapter = ChaturbateAdapter(chat_message_text="hiiii)")
        adapter.allowed_hosts = {"chaturbate.com"}
        adapter._max_chat_message_attempts_per_room = 1
        field = FakeChatElement()
        button = FakeChatElement(
            class_name="Button SendButton SplitMode chat",
            on_click=lambda: setattr(field, "text_content", ""),
        )
        adapter._find_public_chat_composer = Mock(return_value={
            "field": field,
            "send_button": button,
            "public_chat": True,
            "field_tag": "div",
            "field_class": "chat-input-field",
        })
        adapter.room_chat_restriction_report = Mock(return_value={"detected": False})
        adapter.inspect_chat_interface = Mock(side_effect=[
            {"chat_root_found": True, "composer_enabled": True, "message_node_count": 4},
            {"chat_root_found": True, "composer_enabled": True, "message_node_count": 5},
        ])
        context = SimpleNamespace(
            driver=SimpleNamespace(
                current_url="https://chaturbate.com/some_model/",
                execute_script=Mock(return_value='{"title":"Chaturbate","password_field_count":0,"captcha_frame_count":0,"regions":[],"headings":[],"controls":[]} '),
            ),
            logger=Mock(),
        )

        result = adapter.send_public_chat_message(context)

        self.assertEqual(result["platform"], "chaturbate")
        self.assertTrue(result["attempted"])
        self.assertTrue(result["sent"])
        self.assertEqual(result["status"], "sent_confirmed")
        self.assertEqual(result["confirmation"], "composer_cleared_and_message_node_added")
        self.assertEqual(field.text_content, "")
        self.assertTrue(result["sent"])

        limited = adapter.send_public_chat_message(context)
        self.assertEqual(limited["status"], "room_send_limit_reached")

    def test_empty_contenteditable_ignores_hidden_placeholder_dom_text(self):
        adapter = ChaturbateAdapter(chat_message_text="hiiii)")
        adapter.allowed_hosts = {"chaturbate.com"}
        adapter._max_chat_message_attempts_per_room = 1
        field = FakeContentEditableField()
        button = FakeChatElement(
            class_name="Button SendButton SplitMode chat",
            on_click=lambda: setattr(field, "visible_text", ""),
        )
        adapter._find_public_chat_composer = Mock(return_value={
            "field": field,
            "send_button": button,
            "public_chat": True,
            "field_tag": "div",
            "field_class": "chat-input-field",
        })
        adapter.room_chat_restriction_report = Mock(return_value={"detected": False})
        adapter.inspect_chat_interface = Mock(side_effect=[
            {"chat_root_found": True, "composer_enabled": True, "message_node_count": 4},
            {"chat_root_found": True, "composer_enabled": True, "message_node_count": 5},
        ])
        context = SimpleNamespace(
            driver=SimpleNamespace(
                current_url="https://chaturbate.com/some_model/",
                execute_script=Mock(return_value='{"title":"Chaturbate","password_field_count":0,"captcha_frame_count":0,"regions":[],"headings":[],"controls":[]} '),
            ),
            logger=Mock(),
        )

        self.assertEqual(field.get_attribute("textContent"), "placeholder helper text")
        self.assertEqual(field.get_property("innerText"), "")

        result = adapter.send_public_chat_message(context)

        self.assertTrue(result["sent"])
        self.assertEqual(result["status"], "sent_confirmed")
        self.assertEqual(field.sent, ["hiiii)"])
        self.assertEqual(field.visible_text, "")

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
