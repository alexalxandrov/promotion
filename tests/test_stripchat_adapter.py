"""Tests for Stripchat public URL policy and safe configured button handling."""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from selenium.common.exceptions import InvalidSessionIdException, WebDriverException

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


class ManualGateInspectionFailureTests(unittest.TestCase):
    def test_transient_webdriver_error_is_not_reported_as_a_confirmed_gate(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(
            execute_script=Mock(side_effect=WebDriverException("document is navigating")),
            current_url="https://stripchat.com/example_room/",
        )

        report = adapter.manual_gate_report(SimpleNamespace(driver=driver))

        self.assertTrue(report["detected"])
        self.assertFalse(report["confirmed"])
        self.assertEqual(report["reason"], "gate_inspection_unavailable")
        self.assertTrue(report["detail"].startswith("WebDriverException:"))
        self.assertIn("document is navigating", report["detail"])

    def test_lost_webdriver_session_is_classified_separately(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(
            execute_script=Mock(side_effect=InvalidSessionIdException("session deleted")),
            current_url="https://stripchat.com/example_room/",
        )

        report = adapter.manual_gate_report(SimpleNamespace(driver=driver))

        self.assertTrue(report["detected"])
        self.assertFalse(report["confirmed"])
        self.assertEqual(report["reason"], "webdriver_session_lost")

    def test_successful_inspection_marks_the_result_as_confirmed(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(
            execute_script=Mock(return_value={
                "title": "Stripchat",
                "captcha_frame_count": 0,
                "regions": [],
                "headings": [],
                "controls": [],
                "password_field_count": 0,
            }),
            current_url="https://stripchat.com/example_room/",
        )

        report = adapter.manual_gate_report(SimpleNamespace(driver=driver))

        self.assertFalse(report["detected"])
        self.assertTrue(report["confirmed"])
        self.assertEqual(report["reason"], "no_visible_gate")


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

    def test_accepts_any_one_of_three_exact_labels(self) -> None:
        next_button = Mock()
        next_button.text = "Next"
        next_button.tag_name = "button"
        adapter = StripchatAdapter(
            continue_button_text=("Continue", "Continue to site", "Next")
        )
        adapter.manual_gate_report = Mock(return_value={"detected": False})
        self.assertTrue(adapter.click_continue_interstitial(self._context([next_button])))
        next_button.click.assert_called_once()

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
    def test_manual_gate_report_parses_json_serialized_webdriver_snapshot(self):
        import json

        adapter = StripchatAdapter()
        driver = SimpleNamespace(
            execute_script=Mock(return_value=json.dumps({
                "title": "Stripchat",
                "captcha_frame_count": 0,
                "password_field_count": 0,
                "regions": [],
                "headings": [],
                "controls": [],
            })),
            current_url="https://stripchat.com/example_room/",
        )

        report = adapter.manual_gate_report(SimpleNamespace(driver=driver))

        self.assertFalse(report["detected"])
        self.assertTrue(report["confirmed"])
        self.assertIn("JSON.stringify", driver.execute_script.call_args.args[0])

    def test_invalid_json_gate_snapshot_is_indeterminate(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(
            execute_script=Mock(return_value="not-json"),
            current_url="https://stripchat.com/example_room/",
        )

        report = adapter.manual_gate_report(SimpleNamespace(driver=driver))

        self.assertTrue(report["detected"])
        self.assertFalse(report["confirmed"])
        self.assertEqual(report["reason"], "gate_inspection_unavailable")
        self.assertEqual(report["detail"], "invalid_json_snapshot")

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
        self.assertEqual(report['marker_source'], 'gate_region')

    def test_forbidden_in_an_ordinary_control_label_is_not_a_gate(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(
            execute_script=Mock(return_value={
                'title': 'Chaturbate',
                'captcha_frame_count': 0,
                'password_field_count': 0,
                'regions': [],
                'headings': ['Live rooms'],
                'controls': ['Forbidden: report a user'],
            }),
            current_url='https://chaturbate.com/example_room/',
        )
        report = adapter.manual_gate_report(SimpleNamespace(driver=driver))

        self.assertFalse(report['detected'])
        self.assertIsNone(report['marker'])

    def test_explicit_forbidden_page_title_is_still_detected(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(
            execute_script=Mock(return_value={
                'title': '403 Forbidden',
                'captcha_frame_count': 0,
                'password_field_count': 0,
                'regions': [],
                'headings': [],
                'controls': [],
            }),
            current_url='https://chaturbate.com/example_room/',
        )
        report = adapter.manual_gate_report(SimpleNamespace(driver=driver))

        self.assertTrue(report['detected'])
        self.assertEqual(report['marker'], 'forbidden')
        self.assertEqual(report['marker_source'], 'title')

    def test_explicit_forbidden_gate_region_is_still_detected(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(
            execute_script=Mock(return_value={
                'title': 'Chaturbate',
                'captcha_frame_count': 0,
                'password_field_count': 0,
                'regions': [{'text': '403 Forbidden'}],
                'headings': [],
                'controls': [],
            }),
            current_url='https://chaturbate.com/example_room/',
        )
        report = adapter.manual_gate_report(SimpleNamespace(driver=driver))

        self.assertTrue(report['detected'])
        self.assertEqual(report['marker'], 'forbidden')
        self.assertEqual(report['marker_source'], 'gate_region')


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


class PublicComposerLocatorTests(unittest.TestCase):
    def test_locator_walks_outward_when_send_is_sibling_of_chat_form(self) -> None:
        adapter = StripchatAdapter()
        field = Mock()
        send_button = Mock()
        driver = SimpleNamespace(execute_script=Mock(return_value={
            "field": field,
            "send_button": send_button,
            "public_chat": True,
            "field_tag": "div",
            "field_class": "chat-input-field",
            "root_identity": "chat-row-div",
            "send_control_found": True,
            "send_control_count": 1,
        }))
        context = SimpleNamespace(driver=driver, logger=Mock())

        result = adapter._find_public_chat_composer(context)

        self.assertIs(result["field"], field)
        self.assertIs(result["send_button"], send_button)
        self.assertTrue(result["public_chat"])
        script = driver.execute_script.call_args.args[0]
        self.assertIn("for (let depth = 0; node && depth < 10", script)
        self.assertIn("findSendControl(node)", script)
        self.assertIn("privatePattern.test(identityOf(parent))", script)
        self.assertIn("send_control_count", script)
        self.assertNotIn("const scope = form || root;", script)

    def test_locator_rejects_a_private_chat_ancestor(self) -> None:
        adapter = StripchatAdapter()
        driver = SimpleNamespace(execute_script=Mock(return_value={
            "field": None,
            "send_button": None,
            "public_chat": False,
            "send_control_count": 0,
        }))
        context = SimpleNamespace(driver=driver, logger=Mock())

        result = adapter._find_public_chat_composer(context)

        self.assertFalse(result["public_chat"])
        script = driver.execute_script.call_args.args[0]
        self.assertIn("privatePattern.test(identity)", script)


class PublicChatDraftTests(unittest.TestCase):
    def test_three_templates_are_distinct_and_run_order_uses_two_first(self):
        templates = ("message one", "message two", "message three")
        adapter = StripchatAdapter(chat_message_templates=templates)
        self.assertEqual(set(adapter.chat_message_templates), set(templates))
        first = adapter._message_for_next_send()
        adapter._send_attempt_count += 1
        second = adapter._message_for_next_send()
        self.assertIn(first, templates)
        self.assertIn(second, templates)
        self.assertNotEqual(first, second)
        self.assertEqual(adapter._max_chat_message_attempts_per_room, 2)
        self.assertEqual(adapter._chat_message_attempts_by_room, {})

    class FakeField:
        def __init__(self, value=""):
            self.value = value
            self.sent = []
            self.clicked = 0

        def is_displayed(self):
            return True

        def is_enabled(self):
            return True

        def get_attribute(self, name):
            return self.value if name in {"value", "textContent", "innerText"} else ""

        @property
        def text(self):
            return self.value

        def click(self):
            self.clicked += 1

        def send_keys(self, value):
            self.sent.append(value)
            self.value += value

    def _context(self, field, current_url="https://stripchat.com/sample-room"):
        adapter = StripchatAdapter(chat_message_text="hiiii)")
        adapter.allowed_hosts = {"stripchat.com"}
        adapter.manual_gate_report = Mock(return_value={"detected": False})
        adapter.inspect_chat_interface = Mock(return_value={
            "chat_root_found": True,
            "composer_enabled": True,
        })
        driver = SimpleNamespace(
            current_url=current_url,
            execute_script=Mock(return_value={
                "field": field,
                "public_chat": True,
                "field_tag": "div",
                "field_class": "chat-input-field",
                "root_identity": "public chat",
            }),
        )
        context = SimpleNamespace(driver=driver, logger=Mock())
        return adapter, context

    def test_types_one_draft_into_detected_public_composer_without_send(self):
        field = self.FakeField()
        adapter, context = self._context(field)

        result = adapter.type_public_chat_draft(context)

        self.assertEqual(result["status"], "draft_typed")
        self.assertEqual(field.sent, ["hiiii)"])
        self.assertEqual(field.value, "hiiii)")
        self.assertEqual(field.clicked, 1)
        self.assertIn("closest(", context.driver.execute_script.call_args.args[0])
        self.assertIn("private|whisper|direct.?message", context.driver.execute_script.call_args.args[0])

        second = adapter.type_public_chat_draft(context)
        self.assertEqual(second["status"], "draft_probe_already_completed")
        self.assertEqual(field.sent, ["hiiii)"])

    def test_does_not_overwrite_existing_composer_text(self):
        field = self.FakeField("my existing draft")
        adapter, context = self._context(field)

        result = adapter.type_public_chat_draft(context)

        self.assertEqual(result["status"], "composer_not_empty")
        self.assertEqual(field.sent, [])
        self.assertEqual(field.clicked, 0)

    def test_does_not_type_when_a_protective_gate_is_present(self):
        field = self.FakeField()
        adapter, context = self._context(field)
        adapter.manual_gate_report = Mock(return_value={"detected": True})

        result = adapter.type_public_chat_draft(context)

        self.assertEqual(result["status"], "protective_gate")
        context.driver.execute_script.assert_not_called()
        self.assertEqual(field.sent, [])

    def test_public_send_is_confirmed_and_room_limit_is_enforced(self):
        field = self.FakeField()
        adapter, context = self._context(field)
        adapter._max_chat_message_attempts_per_room = 1
        adapter._find_public_chat_composer = Mock(return_value={
            "field": field,
            "send_button": None,
            "public_chat": True,
            "field_tag": "div",
            "field_class": "chat-input-field",
        })

        class SendButton:
            def __init__(self):
                self.clicked = 0

            def is_displayed(self):
                return True

            def is_enabled(self):
                return True

            def click(self):
                self.clicked += 1
                field.value = ""

            def get_attribute(self, name):
                return ""

        button = SendButton()
        adapter._find_public_chat_composer.return_value["send_button"] = button
        adapter.inspect_chat_interface = Mock(side_effect=[
            {"chat_root_found": True, "composer_enabled": True, "message_node_count": 2},
            {"chat_root_found": True, "composer_enabled": True, "message_node_count": 3},
        ])

        result = adapter.send_public_chat_message(context)

        self.assertTrue(result["attempted"])
        self.assertTrue(result["sent"])
        self.assertEqual(result["status"], "sent_confirmed")
        self.assertEqual(result["confirmation"], "composer_cleared_and_message_node_added")
        self.assertEqual(field.sent, ["hiiii)"])
        self.assertEqual(button.clicked, 1)

        limited = adapter.send_public_chat_message(context)
        self.assertEqual(limited["status"], "room_send_limit_reached")
        self.assertEqual(button.clicked, 1)

        # A different public-room path has an independent allowance.
        context.driver.current_url = "https://stripchat.com/another-room"
        adapter._find_public_chat_composer.return_value["field"] = field
        adapter.inspect_chat_interface = Mock(side_effect=[
            {"chat_root_found": True, "composer_enabled": True, "message_node_count": 3},
            {"chat_root_found": True, "composer_enabled": True, "message_node_count": 4},
        ])
        field.value = ""
        second_room = adapter.send_public_chat_message(context)
        self.assertTrue(second_room["sent"])
        self.assertEqual(second_room["messages_sent_this_room"], 1)
        self.assertEqual(button.clicked, 2)


class PublicRoomAccessAndVideoControlTests(unittest.TestCase):
    def test_detects_visible_unlock_offer(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(execute_script=Mock(return_value={
            "unlock_visible": True,
            "label": "Unlock",
        }))
        result = adapter.inspect_room_unlock(SimpleNamespace(driver=driver))
        self.assertTrue(result["unlock_visible"])
        self.assertEqual(result["label"], "Unlock")

    def test_does_not_mark_room_locked_without_unlock_offer(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(execute_script=Mock(return_value={
            "unlock_visible": False,
            "label": "",
        }))
        result = adapter.inspect_room_unlock(SimpleNamespace(driver=driver))
        self.assertFalse(result["unlock_visible"])

    def test_unlock_detector_includes_public_chat_composer_controls(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(execute_script=Mock(return_value={
            "unlock_visible": True,
            "label": "Unlock for 10 tokens",
        }))
        result = adapter.inspect_room_unlock(SimpleNamespace(driver=driver))
        self.assertTrue(result["unlock_visible"])
        self.assertEqual(result["label"], "Unlock for 10 tokens")
        script = driver.execute_script.call_args.args[0]
        self.assertIn("An Unlock control inside the public composer", script)
        self.assertIn("header, nav, footer, [role=\"navigation\"]", script)
        self.assertNotIn(".model-chat-container", script)

    def test_clicks_only_reported_explicit_play_or_live_control_with_native_webdriver(self):
        adapter = StripchatAdapter()
        target = SimpleNamespace(
            is_displayed=Mock(return_value=True),
            click=Mock(),
        )
        driver = SimpleNamespace(execute_script=Mock(return_value={
            "candidate": target,
            "label": "Play",
            "control_kind": "semantic_control",
            "player_root_count": 1,
            "live_overlay_count": 0,
        }))
        result = adapter.activate_public_video_control(SimpleNamespace(driver=driver))
        self.assertTrue(result["clicked"])
        self.assertEqual(result["label"], "Play")
        self.assertEqual(result["status"], "clicked")
        self.assertEqual(result["click_method"], "webdriver_native")
        target.is_displayed.assert_called_once()
        target.click.assert_called_once()
        script = driver.execute_script.call_args.args[0]
        self.assertNotIn("el.click()", script)
        self.assertIn("candidate: el", script)

    def test_recognizes_stripchat_live_overlay_only_inside_a_video_player(self):
        adapter = StripchatAdapter()
        target = SimpleNamespace(
            is_displayed=Mock(return_value=True),
            click=Mock(),
        )
        driver = SimpleNamespace(execute_script=Mock(return_value={
            "candidate": target,
            "label": "Stripchat toggle overlay",
            "control_kind": "stripchat_toggle_overlay",
            "player_root_count": 6,
            "live_overlay_count": 1,
        }))
        result = adapter.activate_public_video_control(SimpleNamespace(driver=driver))

        self.assertTrue(result["clicked"])
        self.assertEqual(result["label"], "Stripchat toggle overlay")
        self.assertEqual(result["control_kind"], "stripchat_toggle_overlay")
        self.assertEqual(result["player_root_count"], 6)
        self.assertEqual(result["live_overlay_count"], 1)
        target.click.assert_called_once()

        script = driver.execute_script.call_args.args[0]
        self.assertIn(".player-controls-layers__layer--toggle", script)
        self.assertIn("root.matches('video') || Boolean(root.querySelector('video'))", script)
        self.assertIn("const overlayElements = new Set();", script)
        self.assertIn("label: label || 'Stripchat toggle overlay'", script)
        self.assertIn("control_kind: label ? 'live_overlay' : 'stripchat_toggle_overlay'", script)
        overlay_logic = script.split("// Keep the semantic fallback", 1)[0]
        self.assertNotIn("el.click()", overlay_logic)
        self.assertIn("candidate: el", script)
        self.assertIn("button, [role=\"button\"]", script)
        self.assertIn("excludedChat", script)
        self.assertIn("#ChatTabContainer", script)
        self.assertIn(".model-chat-container", script)
        self.assertNotIn('[class*="chat" i]', script)
        self.assertNotIn("[onclick]", script)

    def test_reports_missing_player_control_without_click(self):
        adapter = StripchatAdapter()
        driver = SimpleNamespace(execute_script=Mock(return_value={
            "clicked": False,
            "reason": "play_or_live_control_not_found",
        }))
        result = adapter.activate_public_video_control(SimpleNamespace(driver=driver))
        self.assertFalse(result["clicked"])
        self.assertEqual(result["status"], "play_or_live_control_not_found")

    def test_video_probe_preserves_hidden_video_state_for_diagnosis(self):
        adapter = StripchatAdapter()
        video_state = {
            "visible": False,
            "ready_state": 0,
            "network_state": 3,
            "width": 0,
            "height": 0,
            "paused": True,
            "current_source_present": False,
            "css_display": "none",
            "css_visibility": "visible",
            "css_opacity": "1",
            "rect_width": 0,
            "rect_height": 0,
            "parent_class": "VideoPlayer",
            "error_code": 0,
            "has_decoded_frame": False,
            "playable": False,
        }
        driver = SimpleNamespace(execute_script=Mock(return_value={
            "video_element_count": 1,
            "visible_video_count": 0,
            "decoded_video_count": 0,
            "ready_video_count": 0,
            "playable_video_found": False,
            "videos": [video_state],
        }))
        result = adapter.inspect_video_player(SimpleNamespace(driver=driver))
        self.assertFalse(result["playable_video_found"])
        self.assertEqual(result["video_element_count"], 1)
        self.assertEqual(result["videos"][0]["network_state"], 3)
        self.assertEqual(result["videos"][0]["css_display"], "none")
        self.assertEqual(result["videos"][0]["parent_class"], "VideoPlayer")
        script = driver.execute_script.call_args.args[0]
        self.assertIn("network_state", script)
        self.assertIn("error_code", script)
        self.assertIn("parent_class", script)
        self.assertNotIn("currentSrc:", script)

    def test_candidate_metadata_preserves_unlock_marker(self):
        adapter = StripchatAdapter()
        adapter.allowed_hosts = {"stripchat.com"}
        driver = SimpleNamespace(execute_script=Mock(return_value=[{
            "href": "https://stripchat.com/sample-room",
            "label": "sample",
            "visible": True,
            "in_navigation": False,
            "has_media": True,
            "unlock_present": True,
            "image_count": 1,
            "video_count": 0,
            "width": 320,
            "height": 240,
            "card_class": "room-card",
        }]))
        context = SimpleNamespace(
            driver=driver,
            logger=Mock(),
            config=SimpleNamespace(
                inspection=SimpleNamespace(max_room_candidates=20)
            ),
        )
        candidates = adapter.find_public_room_candidates(context)
        self.assertEqual(len(candidates), 1)
        self.assertTrue(candidates[0]["unlock_present"])


class PublicRoomNavigationFallbackTests(unittest.TestCase):
    def test_reopens_configured_official_listing_without_browser_history(self):
        adapter = StripchatAdapter()
        adapter.base_url = "https://stripchat.com/"
        adapter.allowed_hosts = {"stripchat.com"}
        driver = SimpleNamespace(get=Mock(), current_url="https://stripchat.com/")
        context = SimpleNamespace(driver=driver, logger=Mock())

        adapter.open_public_landing(context)

        driver.get.assert_called_once_with("https://stripchat.com/")

    def test_rejects_a_non_official_listing_url(self):
        adapter = StripchatAdapter()
        adapter.base_url = "https://stripchat.example/"
        adapter.allowed_hosts = {"stripchat.com"}
        driver = SimpleNamespace(get=Mock(), current_url="https://stripchat.com/")
        context = SimpleNamespace(driver=driver, logger=Mock())

        with self.assertRaises(PermissionError):
            adapter.open_public_landing(context)

        driver.get.assert_not_called()

    def test_uses_direct_official_url_when_listing_card_is_missing(self):
        adapter = StripchatAdapter()
        adapter.allowed_hosts = {"stripchat.com"}
        candidate = {"href": "https://stripchat.com/sample-room"}
        context = SimpleNamespace(logger=Mock())

        adapter.open_selected_public_room = Mock(
            side_effect=RuntimeError("anchor_not_found")
        )
        adapter.open_configured_public_room = Mock()

        mode = adapter.open_public_room_candidate(context, candidate)

        self.assertEqual(mode, "direct_navigation")
        adapter.open_selected_public_room.assert_called_once_with(context, candidate)
        adapter.open_configured_public_room.assert_called_once_with(
            context, candidate["href"]
        )

    def test_keeps_card_click_when_candidate_anchor_exists(self):
        adapter = StripchatAdapter()
        adapter.allowed_hosts = {"stripchat.com"}
        candidate = {"href": "https://stripchat.com/sample-room"}
        context = SimpleNamespace(logger=Mock())

        adapter.open_selected_public_room = Mock()
        adapter.open_configured_public_room = Mock()

        mode = adapter.open_public_room_candidate(context, candidate)

        self.assertEqual(mode, "card_click")
        adapter.open_selected_public_room.assert_called_once_with(context, candidate)
        adapter.open_configured_public_room.assert_not_called()

    def test_does_not_fallback_for_a_restricted_candidate(self):
        adapter = StripchatAdapter()
        adapter.allowed_hosts = {"stripchat.com"}
        candidate = {"href": "https://stripchat.com/private"}
        context = SimpleNamespace(logger=Mock())

        adapter.open_selected_public_room = Mock()
        adapter.open_configured_public_room = Mock()

        with self.assertRaises(PermissionError):
            adapter.open_public_room_candidate(context, candidate)

        adapter.open_selected_public_room.assert_not_called()
        adapter.open_configured_public_room.assert_not_called()


if __name__ == "__main__":
    unittest.main()
