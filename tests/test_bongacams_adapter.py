"""Unit tests for safe public-room URL matching in the BongaCams adapter."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from platforms.bongacams.adapter import BongaCamsAdapter


class PublicRoomUrlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = BongaCamsAdapter()
        self.adapter.allowed_hosts = {"bongacams.com", "bongacamsc.com"}

    def test_accepts_regional_subdomain_room_url(self) -> None:
        self.assertTrue(
            self.adapter.is_allowed_public_room_url(
                "https://en2.bongacamsc.com/auroraduval"
            )
        )

    def test_matches_configured_room_across_regional_subdomains(self) -> None:
        self.assertTrue(
            self.adapter.matches_preferred_room_url(
                "https://en2.bongacamsc.com/auroraduval/",
                "https://bongacamsc.com/auroraduval",
            )
        )

    def test_does_not_match_a_different_room_path(self) -> None:
        self.assertFalse(
            self.adapter.matches_preferred_room_url(
                "https://en2.bongacamsc.com/another-room",
                "https://bongacamsc.com/auroraduval",
            )
        )

    def test_rejects_untrusted_host_even_when_path_matches(self) -> None:
        self.assertFalse(
            self.adapter.matches_preferred_room_url(
                "https://untrusted.example/auroraduval",
                "https://bongacamsc.com/auroraduval",
            )
        )

    def test_rejects_private_or_payment_routes(self) -> None:
        for path in ("/private", "/login", "/checkout", "/purchase"):
            with self.subTest(path=path):
                self.assertFalse(
                    self.adapter.is_allowed_public_room_url(
                        "https://bongacamsc.com" + path
                    )
                )

    def test_site_root_is_allowed_as_navigation_but_not_as_a_room(self) -> None:
        self.assertTrue(
            self.adapter.is_allowed_public_landing_url(
                "https://en2.bongacamsc.com/"
            )
        )
        self.assertFalse(
            self.adapter.is_allowed_public_room_url(
                "https://en2.bongacamsc.com/"
            )
        )


class SecurityVerificationDetectionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.adapter = BongaCamsAdapter()

    def test_detects_any_english_security_keyword(self) -> None:
        self.assertTrue(
            self.adapter.is_security_verification_text(
                "Performing security verification. Please wait."
            )
        )
        self.assertTrue(
            self.adapter.is_security_verification_text(
                "The site's SECURITY section is currently unavailable."
            )
        )
        self.assertTrue(
            self.adapter.is_security_verification_text(
                "Checking your browser before accessing the site"
            )
        )
        self.assertTrue(self.adapter.is_security_verification_text("CAPTCHA required"))
        self.assertTrue(self.adapter.is_security_verification_text("Cloudflare challenge"))
        self.assertTrue(self.adapter.is_security_verification_text("cf_chl_rt_tk"))

    def test_russian_page_triggers_only_when_security_word_is_present(self) -> None:
        self.assertFalse(
            self.adapter.is_security_verification_text(
                "Выполняется проверка безопасности"
            )
        )
        self.assertTrue(
            self.adapter.is_security_verification_text(
                "Проверяем ваш браузер. Security check."
            )
        )

    def test_any_occurrence_of_security_in_page_text_triggers(self) -> None:
        self.assertTrue(
            self.adapter.is_security_verification_text(
                "The footer contains security information, not a challenge."
            )
        )
        self.assertTrue(
            self.adapter.is_security_verification_text(
                "SECURITY appears in the page title."
            )
        )

    def test_first_security_detection_pauses_without_rotating_mirror(self) -> None:
        self.adapter._security_page_text = Mock(return_value="footer: security policy")
        self.adapter._switch_to_next_mirror = Mock(return_value=True)
        self.adapter._click_security_back = Mock(return_value=True)
        context = SimpleNamespace(
            driver=SimpleNamespace(current_url="https://mirror-a.example/"),
            logger=Mock(),
        )

        self.assertTrue(self.adapter.handle_security_verification(context))
        self.adapter._switch_to_next_mirror.assert_not_called()
        self.adapter._click_security_back.assert_not_called()

    def test_same_security_page_does_not_rotate_repeatedly(self) -> None:
        self.adapter._security_page_text = Mock(return_value="security")
        self.adapter._switch_to_next_mirror = Mock(return_value=True)
        context = SimpleNamespace(
            driver=SimpleNamespace(current_url="https://mirror-a.example/"),
            logger=Mock(),
        )
        self.assertTrue(self.adapter.handle_security_verification(context))
        self.assertTrue(self.adapter.handle_security_verification(context))
        self.adapter._switch_to_next_mirror.assert_not_called()


if __name__ == "__main__":
    unittest.main()
