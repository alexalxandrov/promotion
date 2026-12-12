"""Unit tests for the read-only account preflight."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from core.account_preflight import (
    ACCESS_GATE,
    ACCOUNT_RESTRICTED,
    AUTHENTICATED,
    NO_SESSION,
    UNKNOWN,
    AccountPreflight,
)


class AccountPreflightClassificationTests(unittest.TestCase):
    def setUp(self):
        self.classify = AccountPreflight.classify

    def test_authenticated_requires_a_positive_visible_account_signal(self):
        status, reason = self.classify(
            "stripchat",
            "https://stripchat.com/",
            {"account_control_visible": True},
            {"detected": False},
        )
        self.assertEqual(status, AUTHENTICATED)
        self.assertEqual(reason, "visible_authenticated_account_control")

    def test_chaturbate_user_header_menu_is_a_positive_signal(self):
        status, reason = self.classify(
            "chaturbate",
            "https://chaturbate.com/",
            {
                "account_control_visible": True,
                "account_signal": "chaturbate_user_header_menu",
            },
            {"detected": False},
        )
        self.assertEqual(status, AUTHENTICATED)
        self.assertEqual(reason, "chaturbate_user_header_menu")

    def test_stripchat_header_avatar_control_is_a_positive_signal(self):
        status, reason = self.classify(
            "stripchat",
            "https://stripchat.com/",
            {
                "account_control_visible": True,
                "account_signal": "header_account_or_avatar_control",
            },
            {"detected": False},
        )
        self.assertEqual(status, AUTHENTICATED)
        self.assertEqual(reason, "header_account_or_avatar_control")

    def test_logout_control_is_a_positive_authentication_signal(self):
        status, _ = self.classify(
            "chaturbate",
            "https://chaturbate.com/",
            {"logout_visible": True, "login_visible": True},
            {"detected": False},
        )
        self.assertEqual(status, AUTHENTICATED)

    def test_missing_login_session_is_not_misreported_as_banned(self):
        for surface, url in (
            ({"login_visible": True}, "https://stripchat.com/"),
            ({"anonymous": True}, "https://chaturbate.com/"),
            ({}, "https://chaturbate.com/auth/login/"),
            ({"password_visible": True}, "https://stripchat.com/"),
        ):
            with self.subTest(surface=surface, url=url):
                status, _ = self.classify(
                    "stripchat", url, surface, {"detected": False}
                )
                self.assertEqual(status, NO_SESSION)

    def test_explicit_account_restriction_has_priority(self):
        status, reason = self.classify(
            "stripchat",
            "https://stripchat.com/",
            {
                "account_control_visible": True,
                "restriction_marker": "your account has been suspended",
            },
            {"detected": False},
        )
        self.assertEqual(status, ACCOUNT_RESTRICTED)
        self.assertEqual(reason, "your account has been suspended")

    def test_captcha_and_cloudflare_are_access_gates_not_account_bans(self):
        for reason in ("captcha_element", "cloudflare_challenge", "verification_phrase"):
            with self.subTest(reason=reason):
                status, actual_reason = self.classify(
                    "chaturbate",
                    "https://chaturbate.com/",
                    {"account_control_visible": True},
                    {"detected": True, "reason": reason},
                )
                self.assertEqual(status, ACCESS_GATE)
                self.assertEqual(actual_reason, reason)

    def test_failed_gate_inspection_is_unknown_and_fails_closed(self):
        status, reason = self.classify(
            "stripchat",
            "https://stripchat.com/",
            {},
            {"detected": True, "reason": "gate_inspection_unavailable"},
        )
        self.assertEqual(status, UNKNOWN)
        self.assertEqual(reason, "gate_inspection_unavailable")

    def test_ambiguous_surface_is_unknown(self):
        status, reason = self.classify(
            "stripchat",
            "https://stripchat.com/",
            {},
            {"detected": False},
        )
        self.assertEqual(status, UNKNOWN)
        self.assertEqual(reason, "no_conclusive_account_signal")


class AccountPreflightCheckTests(unittest.TestCase):
    def _context(self, surface, url="https://stripchat.com/"):
        driver = SimpleNamespace(
            current_url=url,
            execute_script=Mock(return_value=surface),
        )
        context = SimpleNamespace(driver=driver)
        return context

    def _platform(self, name="stripchat", gate=None, allowed=True):
        platform = SimpleNamespace(
            name=name,
            is_allowed_public_site_url=Mock(return_value=allowed),
            manual_gate_report=Mock(return_value=gate or {"detected": False}),
        )
        return platform

    def test_check_returns_authenticated_for_positive_account_control(self):
        context = self._context({
            "ready_state": "complete",
            "body_present": True,
            "account_control_visible": True,
        })
        platform = self._platform()
        logger = Mock()

        result = AccountPreflight(logger, timeout_seconds=0).check(context, platform)

        self.assertEqual(result["status"], AUTHENTICATED)
        self.assertEqual(result["platform"], "stripchat")
        self.assertEqual(result["url"], "https://stripchat.com/")
        platform.manual_gate_report.assert_called_once_with(context)

    def test_check_refuses_a_non_official_current_url(self):
        context = self._context({}, url="https://example.com/")
        platform = self._platform(allowed=False)

        result = AccountPreflight(Mock(), timeout_seconds=0).check(context, platform)

        self.assertEqual(result["status"], UNKNOWN)
        self.assertEqual(result["reason"], "current_url_not_on_official_site")
        context.driver.execute_script.assert_not_called()

    def test_check_returns_no_session_when_login_control_is_visible(self):
        context = self._context({
            "ready_state": "complete",
            "body_present": True,
            "login_visible": True,
        })
        platform = self._platform()

        result = AccountPreflight(Mock(), timeout_seconds=0).check(context, platform)

        self.assertEqual(result["status"], NO_SESSION)

    def test_check_returns_unknown_when_surface_cannot_be_classified(self):
        context = self._context({
            "ready_state": "complete",
            "body_present": True,
        })
        platform = self._platform()

        result = AccountPreflight(Mock(), timeout_seconds=0).check(context, platform)

        self.assertEqual(result["status"], UNKNOWN)
        self.assertEqual(result["reason"], "no_conclusive_account_signal")

    def test_check_redacts_query_and_fragment_from_report_url(self):
        context = self._context(
            {"ready_state": "complete", "body_present": True, "login_visible": True},
            url="https://stripchat.com/?session_hint=not-for-logs#fragment",
        )
        platform = self._platform()

        result = AccountPreflight(Mock(), timeout_seconds=0).check(context, platform)

        self.assertEqual(result["url"], "https://stripchat.com/")
        self.assertNotIn("session_hint", result["url"])
        self.assertNotIn("fragment", result["url"])

    def test_inspection_exception_fails_closed(self):
        context = self._context({})
        context.driver.execute_script.side_effect = RuntimeError("webdriver unavailable")
        platform = self._platform()

        result = AccountPreflight(Mock(), timeout_seconds=0).check(context, platform)

        self.assertEqual(result["status"], UNKNOWN)
        self.assertEqual(result["reason"], "inspection_failed:RuntimeError")


if __name__ == "__main__":
    unittest.main()
