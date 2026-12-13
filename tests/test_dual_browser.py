"""Tests for the independent two-window browser launcher."""
from __future__ import annotations

import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core.config import load_config
from core.browser import BrowserManager
from core.dual_browser import DualBrowserManager
from core.orchestrator import Orchestrator
from main import CHAT_MESSAGE_TEMPLATES, CONTINUE_BUTTON_TEXTS, build_registry
from core.screen_layout import WindowRect


class DualBrowserManagerTests(unittest.TestCase):
    def test_browser_windows_receive_platform_specific_x11_classes(self):
        self.assertEqual(
            BrowserManager._window_class_for_platform("stripchat"),
            "promotion-stripchat",
        )
        self.assertEqual(
            BrowserManager._window_class_for_platform("chaturbate"),
            "promotion-chaturbate",
        )

    def test_config_uses_distinct_persistent_profiles(self):
        config = load_config()
        runtime = config.runtime

        self.assertTrue(runtime.dual_browser_enabled)
        self.assertFalse(runtime.manual_review_pause)
        self.assertEqual(runtime.platform, "stripchat")
        self.assertEqual(runtime.secondary_platform, "chaturbate")
        self.assertNotEqual(
            Path(runtime.chrome_user_data_dir).expanduser().resolve(),
            Path(runtime.secondary_chrome_user_data_dir).expanduser().resolve(),
        )
        self.assertEqual(
            config.platforms["chaturbate"]["base_url"],
            "https://chaturbate.com/",
        )
        registry = build_registry()
        chaturbate = registry.create_platform("chaturbate")
        stripchat = registry.create_platform("stripchat")
        self.assertEqual(chaturbate.continue_button_texts, CONTINUE_BUTTON_TEXTS)
        self.assertEqual(stripchat.continue_button_texts, CONTINUE_BUTTON_TEXTS)
        self.assertEqual(chaturbate.chat_message_templates, CHAT_MESSAGE_TEMPLATES)
        self.assertEqual(stripchat.chat_message_templates, CHAT_MESSAGE_TEMPLATES)
        self.assertEqual(len(set(chaturbate._chat_message_sequence)), 3)
        self.assertEqual(len(set(stripchat._chat_message_sequence)), 3)
        self.assertEqual(stripchat._max_chat_message_attempts_per_room, 2)
        self.assertEqual(chaturbate._max_chat_message_attempts_per_room, 2)
        self.assertEqual(stripchat._chat_message_attempts_by_room, {})
        self.assertEqual(chaturbate._chat_message_attempts_by_room, {})
        self.assertEqual(chaturbate.CHAT_DRAFT_PROBE_TEXT, "hiiii)")

    @patch("core.dual_browser.detect_primary_screen")
    @patch("core.dual_browser.BrowserManager")
    def test_starts_two_windows_and_opens_chaturbate_in_secondary(
        self,
        browser_manager_class,
        detect_screen,
    ):
        config = load_config()
        detect_screen.return_value = WindowRect(0, 0, 1920, 1080)

        primary_driver = Mock()
        secondary_driver = Mock()
        primary_manager = Mock()
        secondary_manager = Mock()
        primary_manager.start.return_value = primary_driver
        secondary_manager.start.return_value = secondary_driver
        browser_manager_class.side_effect = [primary_manager, secondary_manager]

        manager = DualBrowserManager(config, Mock())
        result = manager.start()

        self.assertIs(result, primary_driver)
        secondary_driver.get.assert_called_once_with("https://chaturbate.com/")
        self.assertEqual(browser_manager_class.call_count, 2)

        primary_call, secondary_call = browser_manager_class.call_args_list
        self.assertEqual(primary_call.kwargs["window_rect"], (0, 0, 960, 1080))
        self.assertEqual(secondary_call.kwargs["window_rect"], (960, 0, 960, 1080))
        self.assertEqual(
            secondary_call.args[0].chrome_user_data_dir,
            config.runtime.secondary_chrome_user_data_dir,
        )
        self.assertEqual(secondary_call.args[0].platform, "chaturbate")

        manager.close()
        secondary_manager.close.assert_called_once()
        primary_manager.close.assert_called_once()


class ManualReviewPauseTests(unittest.TestCase):
    @patch("builtins.input", return_value="")
    def test_manual_review_waits_for_operator_before_closing_browser_windows(self, input_mock):
        logger = Mock()
        Orchestrator._wait_for_manual_review(logger)
        input_mock.assert_called_once()
        self.assertIn(
            "[MANUAL REVIEW] Browser windows remain open",
            logger.info.call_args.args[0],
        )

    @patch("builtins.input", side_effect=EOFError)
    def test_manual_review_handles_noninteractive_terminal(self, input_mock):
        logger = Mock()
        Orchestrator._wait_for_manual_review(logger)
        input_mock.assert_called_once()
        logger.warning.assert_called_once()


if __name__ == "__main__":
    unittest.main()
