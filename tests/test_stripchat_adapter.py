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
        adapter.has_manual_gate = Mock(return_value=True)
        self.assertFalse(adapter.click_continue_interstitial(self._context([exact])))
        exact.click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
