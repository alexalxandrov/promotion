"""Unit tests for safe public-room URL matching in the BongaCams adapter."""
from __future__ import annotations

import unittest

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

    def test_detects_english_security_verification_pages(self) -> None:
        self.assertTrue(
            self.adapter.is_security_verification_text(
                "Performing security verification. Please wait."
            )
        )
        self.assertTrue(
            self.adapter.is_security_verification_text(
                "Checking your browser before accessing the site"
            )
        )

    def test_detects_russian_security_verification_pages(self) -> None:
        self.assertTrue(
            self.adapter.is_security_verification_text(
                "Выполняется проверка безопасности"
            )
        )
        self.assertTrue(
            self.adapter.is_security_verification_text(
                "Проверяем ваш браузер"
            )
        )

    def test_does_not_flag_ordinary_public_page_text(self) -> None:
        self.assertFalse(
            self.adapter.is_security_verification_text(
                "Welcome to the public rooms. Continue to site."
            )
        )


if __name__ == "__main__":
    unittest.main()
