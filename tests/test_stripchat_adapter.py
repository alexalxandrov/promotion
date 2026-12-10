"""Tests for Stripchat public URL policy and safe configured button handling."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from platforms.stripchat.adapter import StripchatAdapter


class PublicRoomUrlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = StripchatAdapter()
        self.adapter.allowed_hosts = {"stripchat.com"}

    def test_accepts_official_language_subdomain(self) -> None:
        self.assertTrue(self.adapter.is_allowed_public_room_url("https://es.stripchat.com/some-public-room"))

    def test_rejects_lookalike_and_third_party_hosts(self) -> None:
        for url in ("https://stripchat.example/some-room", "https://stripchat.com.example.org/some-room", "https://third-party.example/some-room"):
            with self.subTest(url=url):
                self.assertFalse(self.adapter.is_allowed_public_room_url(url))

    def test_rejects_private_or_payment_routes(self) -> None:
        for path in ("/private", "/login", "/checkout", "/purchase"):
            with self.subTest(path=path):
                self.assertFalse(self.adapter.is_allowed_public_room_url("https://stripchat.com" + path))

    def test_site_root_is_landing_page_not_room(self) -> None:
        self.assertTrue(self.adapter.is_allowed_public_landing_url("https://stripchat.com/"))
        self.assertFalse(self.adapter.is_allowed_public_room_url("https://stripchat.com/"))


class PublicRoomLabelTests(unittest.TestCase):
    def test_uses_url_slug_when_card_label_is_missing(self):
        self.assertEqual(
            StripchatAdapter._resolve_public_room_label(
                "Unnamed public room candidate",
                "https://stripchat.com/Taylorlove303",
            ),
            "Taylorlove303",
        )

    def test_keeps_a_real_card_label(self):
        self.assertEqual(
            StripchatAdapter._resolve_public_room_label(
                "Taylor Love",
                "https://stripchat.com/Taylorlove303",
            ),
            "Taylor Love",
        )


class ConfiguredContinueButtonTests(unittest.TestCase):
    def _context(self, elements):
        driver = SimpleNamespace(find_elements=Mock(return_value=elements), execute_script=Mock(return_value={"title": "Public page", "text": "Welcome"}), current_url="https://stripchat.com/")
        return SimpleNamespace(driver=driver, logger=Mock())

    def test_empty_label_disables_clicking(self) -> None:
        element = Mock()
        adapter = StripchatAdapter(continue_button_text="")
        self.assertFalse(adapter.click_continue_interstitial(self._context([element])))
        element.click.assert_not_called()

    def test_clicks_only_exact_visible_enabled_label(self) -> None:
        other = Mock()
        other.text = "Continue to site"
        exact = Mock()
        exact.text = "Continue"
        exact.tag_name = "button"
        adapter = StripchatAdapter(continue_button_text="continue")
        adapter.has_manual_gate = Mock(return_value=False)
        self.assertTrue(adapter.click_continue_interstitial(self._context([other, exact])))
        other.click.assert_not_called()
        exact.click.assert_called_once()

    def test_does_not_click_when_protective_gate_is_detected(self) -> None:
        exact = Mock()
        exact.text = "Continue"
        adapter = StripchatAdapter(continue_button_text="Continue")
        adapter.manual_gate_report = Mock(return_value={
            "detected": True, "reason": "verification_phrase", "marker": "verify your age"
        })
        self.assertFalse(adapter.click_continue_interstitial(self._context([exact])))
        exact.click.assert_not_called()


class ManualGateDetectionTests(unittest.TestCase):
    def test_ordinary_18_plus_copy_is_not_enough_to_mark_a_gate(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(execute_script=Mock(return_value={
            'title': 'Stripchat', 'captcha_frame_count': 0,
            'regions': [{'text': '18+ public page'}],
        }))
        report = adapter.manual_gate_report(SimpleNamespace(driver=driver))
        self.assertFalse(report['detected'])

    def test_visible_age_verification_dialog_is_a_manual_gate(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(execute_script=Mock(return_value={
            'title': 'Stripchat', 'captcha_frame_count': 0,
            'regions': [{'text': 'Please verify your age to continue'}],
        }))
        report = adapter.manual_gate_report(SimpleNamespace(driver=driver))
        self.assertTrue(report['detected'])
        self.assertEqual(report['marker'], 'verify your age')


class ChatStructureTests(unittest.TestCase):
    def test_returns_structural_chat_metadata_without_message_text(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(execute_script=Mock(return_value={
            'ready_state': 'complete', 'chat_root_found': True,
            'chat_candidate_count': 5, 'visible_chat_container_count': 1,
            'chat_containers': [{'id': 'chat', 'message_nodes': 6}],
            'visible_chat_composer_count': 1,
            'chat_composers': [{'tag': 'textarea', 'enabled': True}],
            'visible_chat_control_count': 2,
            'chat_controls': [{'tag': 'button'}], 'message_node_count': 6,
            'chat_root_evidence': {'id': 'chat', 'score': 12},
            'login_control_visible': True,
        }))
        chat = adapter.inspect_chat_interface(SimpleNamespace(driver=driver))
        self.assertTrue(chat['chat_root_found'])
        self.assertEqual(chat['chat_candidate_count'], 5)
        self.assertTrue(chat['composer_enabled'])
        self.assertFalse(chat['message_contents_read'])
        self.assertNotIn('messages', chat)

class PublicChatMessageTests(unittest.TestCase):
    class FakeElement:
        def __init__(self, value="", click_action=None):
            self.value = value
            self.click_action = click_action
            self.clicked = 0
            self.sent = []

        def is_displayed(self):
            return True

        def is_enabled(self):
            return True

        def get_attribute(self, name):
            return self.value if name in {"value", "textContent"} else ""

        @property
        def text(self):
            return self.value

        def click(self):
            self.clicked += 1
            if self.click_action:
                self.click_action()

        def send_keys(self, value):
            self.sent.append(value)
            self.value += value

    class FakeRoot:
        def __init__(self, field, button):
            self.field = field
            self.button = button

        def is_displayed(self):
            return True

        def find_elements(self, _by, selector):
            if "ChatInput__input" in selector:
                return [self.field]
            if "ChatInput__sendBtn" in selector:
                return [self.button]
            return []

    class FakeDriver:
        current_url = "https://stripchat.com/samplemodel"

        def __init__(self, root):
            self.root = root

        def find_elements(self, _by, _selector):
            return [self.root]

    def _adapter_context(self):
        field = self.FakeElement()
        button = self.FakeElement(click_action=lambda: setattr(field, "value", ""))
        root = self.FakeRoot(field, button)
        driver = self.FakeDriver(root)
        adapter = StripchatAdapter(chat_message_text="Hello!")
        adapter.allowed_hosts = {"stripchat.com"}
        adapter.manual_gate_report = Mock(return_value={"detected": False})
        adapter.inspect_chat_interface = Mock(return_value={
            "chat_root_found": True,
            "composer_enabled": True,
            "login_control_visible": False,
        })
        return adapter, SimpleNamespace(driver=driver, logger=Mock()), field, button

    def test_sends_at_most_one_message_to_the_public_composer(self):
        adapter, context, field, button = self._adapter_context()
        result = adapter.send_public_chat_message(context)
        self.assertTrue(result["attempted"])
        self.assertTrue(result["sent"])
        self.assertEqual(result["status"], "sent_confirmed")
        self.assertEqual(field.sent, ["Hello!"])
        self.assertEqual(button.clicked, 1)
        second = adapter.send_public_chat_message(context)
        self.assertEqual(second["status"], "already_attempted")
        self.assertEqual(button.clicked, 1)

    def test_ignores_site_wide_login_link_when_public_composer_is_enabled(self):
        adapter, context, field, button = self._adapter_context()
        adapter.inspect_chat_interface = Mock(return_value={
            "chat_root_found": True,
            "composer_enabled": True,
            "login_control_visible": True,
        })
        result = adapter.send_public_chat_message(context)
        self.assertEqual(result["status"], "sent_confirmed")
        self.assertEqual(field.sent, ["Hello!"])
        self.assertEqual(button.clicked, 1)

    def test_skips_when_public_composer_is_disabled(self):
        adapter, context, field, button = self._adapter_context()
        adapter.inspect_chat_interface = Mock(return_value={
            "chat_root_found": True,
            "composer_enabled": False,
            "login_control_visible": False,
        })
        result = adapter.send_public_chat_message(context)
        self.assertEqual(result["status"], "composer_disabled")
        self.assertEqual(field.sent, [])
        self.assertEqual(button.clicked, 0)

    def test_empty_message_disables_sending(self):
        adapter, context, field, button = self._adapter_context()
        adapter.chat_message_text = ""
        result = adapter.send_public_chat_message(context)
        self.assertEqual(result["status"], "disabled")
        self.assertEqual(field.sent, [])
        self.assertEqual(button.clicked, 0)


if __name__ == "__main__":
    unittest.main()
