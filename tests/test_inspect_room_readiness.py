"""Regression tests for room-document readiness gating."""
import unittest
from types import SimpleNamespace

from scenarios.inspect_interface import InspectInterfaceScenario
from core.dual_gate import PlatformGateDetected


class StubDriver:
    def __init__(self, state):
        self.state = state

    def execute_script(self, _script):
        return self.state


class RoomDocumentReadinessTests(unittest.TestCase):
    def test_interactive_document_with_body_is_ready(self):
        context = SimpleNamespace(
            driver=StubDriver({"ready_state": "interactive", "body_present": True})
        )
        state = InspectInterfaceScenario._room_document_state(context)
        self.assertEqual(state, {
            "ready_state": "interactive",
            "body_present": True,
        })

    def test_loading_document_is_not_ready(self):
        context = SimpleNamespace(
            driver=StubDriver({"ready_state": "loading", "body_present": False})
        )
        state = InspectInterfaceScenario._room_document_state(context)
        self.assertFalse(
            state["body_present"]
            and state["ready_state"] in {"interactive", "complete"}
        )

    def test_complete_document_without_body_is_not_ready(self):
        context = SimpleNamespace(
            driver=StubDriver({"ready_state": "complete", "body_present": False})
        )
        state = InspectInterfaceScenario._room_document_state(context)
        self.assertFalse(state["body_present"])


    def test_next_room_candidates_exclude_attempted_and_paid_rooms(self):
        candidate_pool = {
            "ready": {"href": "https://stripchat.com/ready"},
            "attempted": {"href": "https://stripchat.com/attempted"},
            "paid": {
                "href": "https://stripchat.com/paid",
                "unlock_present": True,
            },
            "missing": {"href": ""},
        }
        eligible = InspectInterfaceScenario._eligible_unattempted_candidates(
            candidate_pool, {"https://stripchat.com/attempted"}
        )
        self.assertEqual(
            [item["href"] for item in eligible],
            ["https://stripchat.com/ready"],
        )

    def test_refresh_finds_new_rooms_after_cached_candidates_are_exhausted(self):
        from unittest.mock import Mock

        candidate_pool = {
            "locked": {
                "href": "https://stripchat.com/locked",
                "unlock_present": True,
            }
        }
        new_candidate = {
            "href": "https://stripchat.com/new-room",
            "unlock_present": False,
        }
        platform = SimpleNamespace(
            find_public_room_candidates=Mock(return_value=[new_candidate]),
            scroll_public_room_listing=Mock(return_value={"moved": False}),
        )
        context = SimpleNamespace(
            logger=SimpleNamespace(info=Mock(), debug=Mock())
        )

        remaining = InspectInterfaceScenario._refresh_public_room_candidates(
            context,
            platform,
            candidate_pool,
            {"https://stripchat.com/locked"},
            timeout=1.0,
            scan_interval=0.1,
            scroll_interval=0.1,
            poll_interval=0.05,
        )

        self.assertEqual(
            [item["href"] for item in remaining],
            ["https://stripchat.com/new-room"],
        )
        platform.find_public_room_candidates.assert_called_once_with(context)


    def test_fresh_only_refresh_does_not_return_stale_cached_cards(self):
        from unittest.mock import Mock

        candidate_pool = {
            "stale": {"href": "https://chaturbate.com/stale-room/"}
        }
        platform = SimpleNamespace(
            find_public_room_candidates=Mock(return_value=[]),
            scroll_public_room_listing=Mock(return_value={"moved": False}),
        )
        context = SimpleNamespace(
            logger=SimpleNamespace(info=Mock(), debug=Mock())
        )

        remaining = InspectInterfaceScenario._refresh_public_room_candidates(
            context,
            platform,
            candidate_pool,
            set(),
            timeout=0.12,
            scan_interval=0.05,
            scroll_interval=0.05,
            poll_interval=0.02,
            fresh_only=True,
        )

        self.assertEqual(remaining, [])
        self.assertIn("stale", candidate_pool)
        self.assertEqual(candidate_pool["stale"]["href"], "https://chaturbate.com/stale-room/")

    def test_room_dwell_duration_is_randomized_within_configured_bounds(self):
        from unittest.mock import patch

        inspection = SimpleNamespace(
            room_dwell_min_seconds=3.0,
            room_dwell_max_seconds=15.0,
        )
        with patch(
            "scenarios.inspect_interface.random.uniform", return_value=7.25
        ) as choose:
            result = InspectInterfaceScenario._choose_room_dwell_seconds(inspection)
        choose.assert_called_once_with(3.0, 15.0)
        self.assertEqual(result, 7.25)

    def test_video_wait_uses_visible_play_control_and_finishes_when_frame_decodes(self):
        import time
        from unittest.mock import Mock

        context = SimpleNamespace(
            driver=SimpleNamespace(current_url="https://chaturbate.com/sample/"),
            logger=Mock(),
            platform_name="chaturbate",
        )
        not_ready = {"playable_video_found": False, "visible_video_count": 1}
        ready = {"playable_video_found": True, "visible_video_count": 1}
        platform = SimpleNamespace(
            name="chaturbate",
            classify_public_route=lambda _url: "public_room",
            manual_gate_report=lambda _context: {"detected": False},
            inspect_video_player=Mock(side_effect=[not_ready, ready]),
            activate_public_video_control=Mock(return_value={
                "clicked": True, "status": "clicked", "control_kind": "semantic_control"
            }),
        )
        inspection = SimpleNamespace(
            video_probe_after_seconds=0.5,
            video_control_wait_seconds=1.0,
            room_poll_interval_seconds=0.1,
        )

        result_video, wait_result = InspectInterfaceScenario._wait_for_public_video(
            context,
            platform,
            inspection,
            room_ready_at=time.monotonic() - 1.0,
            room_deadline=time.monotonic() + 3.0,
            initial_video=not_ready,
        )

        self.assertTrue(result_video["playable_video_found"])
        self.assertEqual(wait_result["status"], "video_ready")
        platform.activate_public_video_control.assert_called_once_with(context)

    def test_operator_stop_event_is_detected(self):
        from threading import Event

        event = Event()
        context = SimpleNamespace(stop_event=event)

        self.assertFalse(InspectInterfaceScenario._operator_stop_requested(context))
        event.set()
        self.assertTrue(InspectInterfaceScenario._operator_stop_requested(context))

    def test_ready_room_dwell_returns_on_cooperative_stop(self):
        from threading import Event
        import time

        event = Event()
        event.set()
        context = SimpleNamespace(
            logger=SimpleNamespace(info=lambda *args: None),
            driver=SimpleNamespace(current_url="https://stripchat.com/sample"),
            stop_event=event,
        )
        platform = SimpleNamespace(
            classify_public_route=lambda _url: "public_room",
        )

        result = InspectInterfaceScenario._hold_ready_room(
            context, platform, deadline=time.monotonic() + 10.0
        )

        self.assertEqual(result["status"], "operator_stop")

    def test_room_recovery_returns_without_browser_actions_after_stop(self):
        from threading import Event
        from unittest.mock import Mock

        event = Event()
        event.set()
        context = SimpleNamespace(
            stop_event=event,
            logger=Mock(),
            driver=SimpleNamespace(current_url="https://stripchat.com/"),
        )
        platform = Mock()

        selected = InspectInterfaceScenario._open_public_room_until_available(
            context,
            platform,
            candidate_pool={},
            attempted_candidates=set(),
            discovery_timeout=1,
            scan_interval=0.1,
            scroll_interval=0.1,
            poll_interval=0.1,
        )

        self.assertEqual(selected, {})
        platform.find_public_room_candidates.assert_not_called()
        platform.open_public_landing.assert_not_called()

    def test_ready_room_dwell_is_skipped_when_configured_duration_is_zero(self):
        import time

        context = SimpleNamespace(
            logger=SimpleNamespace(info=lambda *args: None),
            driver=SimpleNamespace(current_url="https://stripchat.com/sample"),
        )
        platform = SimpleNamespace(
            classify_public_route=lambda _url: "public_room",
            has_manual_gate=lambda _context: False,
        )
        result = InspectInterfaceScenario._hold_ready_room(
            context, platform, deadline=time.monotonic()
        )
        self.assertEqual(result["status"], "duration_elapsed")
        self.assertEqual(result["configured_seconds"], 0.0)

    def test_ready_room_dwell_stops_when_a_protective_gate_is_detected(self):
        from unittest.mock import Mock, patch

        context = SimpleNamespace(
            logger=Mock(),
            driver=SimpleNamespace(current_url="https://stripchat.com/sample"),
        )
        platform = SimpleNamespace(
            name="stripchat",
            classify_public_route=lambda _url: "public_room",
            manual_gate_report=lambda _context: {
                "detected": True, "reason": "cloudflare_challenge"
            },
        )
        with (
            patch("scenarios.inspect_interface.time.monotonic", side_effect=[10.0, 11.0]),
            patch("scenarios.inspect_interface.time.sleep"),
            patch("builtins.input", side_effect=AssertionError("input must not be called")) as input_mock,
        ):
            with self.assertRaises(PlatformGateDetected):
                InspectInterfaceScenario._hold_ready_room(
                    context, platform, deadline=20.0
                )
        input_mock.assert_not_called()


class OperatorApprovedPublicMessageTests(unittest.TestCase):
    class TTY:
        def isatty(self):
            return True

    def test_messages_are_sent_only_after_explicit_approval(self):
        from unittest.mock import Mock, patch

        from scenarios.inspect_interface import InspectInterfaceScenario

        platform = Mock()
        platform.name = "stripchat"
        platform.max_public_messages_per_room = 2
        platform.message_intervals_seconds = (0,)
        platform.preview_next_public_chat_message.side_effect = ["first", "second"]
        platform.send_public_chat_message.side_effect = [
            {"attempted": True, "sent": True, "status": "sent_confirmed"},
            {"attempted": True, "sent": True, "status": "sent_confirmed"},
        ]
        context = SimpleNamespace(
            driver=SimpleNamespace(current_url="https://stripchat.com/sample"),
            logger=Mock(),
        )

        with (
            patch("scenarios.inspect_interface.sys.stdin", self.TTY()),
            patch("builtins.input", side_effect=["SEND", "SEND"]),
        ):
            result = InspectInterfaceScenario._send_public_messages_with_operator_approval(
                context, platform
            )

        self.assertEqual(result["messages_sent"], 2)
        self.assertEqual(result["messages_attempted"], 2)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(platform.send_public_chat_message.call_count, 2)

    def test_declining_a_message_stops_the_sequence_without_sending(self):
        from unittest.mock import Mock, patch

        from scenarios.inspect_interface import InspectInterfaceScenario

        platform = Mock()
        platform.name = "chaturbate"
        platform.max_public_messages_per_room = 4
        platform.message_intervals_seconds = (0, 0, 0)
        platform.preview_next_public_chat_message.return_value = "preview"
        context = SimpleNamespace(
            driver=SimpleNamespace(current_url="https://chaturbate.com/sample/"),
            logger=Mock(),
        )

        with (
            patch("scenarios.inspect_interface.sys.stdin", self.TTY()),
            patch("builtins.input", return_value="n"),
        ):
            result = InspectInterfaceScenario._send_public_messages_with_operator_approval(
                context, platform
            )

        self.assertEqual(result["status"], "operator_declined")
        self.assertEqual(result["messages_sent"], 0)
        platform.send_public_chat_message.assert_not_called()

    def test_non_interactive_run_never_sends_automatically(self):
        from unittest.mock import Mock, patch

        from scenarios.inspect_interface import InspectInterfaceScenario

        platform = Mock()
        platform.name = "stripchat"
        platform.max_public_messages_per_room = 2
        platform.preview_next_public_chat_message.return_value = "preview"
        context = SimpleNamespace(
            driver=SimpleNamespace(current_url="https://stripchat.com/sample"),
            logger=Mock(),
        )

        with patch("scenarios.inspect_interface.sys.stdin", SimpleNamespace(isatty=lambda: False)):
            result = InspectInterfaceScenario._send_public_messages_with_operator_approval(
                context, platform
            )

        self.assertEqual(result["status"], "operator_declined")
        platform.send_public_chat_message.assert_not_called()

    def test_sequence_stops_after_first_unconfirmed_send(self):
        from unittest.mock import Mock, patch

        from scenarios.inspect_interface import InspectInterfaceScenario

        platform = Mock()
        platform.name = "stripchat"
        platform.max_public_messages_per_room = 4
        platform.message_intervals_seconds = (0, 0, 0)
        platform.preview_next_public_chat_message.return_value = "preview"
        platform.send_public_chat_message.return_value = {
            "attempted": True, "sent": False, "status": "send_not_confirmed"
        }
        context = SimpleNamespace(
            driver=SimpleNamespace(current_url="https://stripchat.com/sample"),
            logger=Mock(),
        )

        with (
            patch("scenarios.inspect_interface.sys.stdin", self.TTY()),
            patch("builtins.input", return_value="SEND"),
        ):
            result = InspectInterfaceScenario._send_public_messages_with_operator_approval(
                context, platform
            )

        self.assertEqual(result["status"], "send_not_confirmed")
        self.assertEqual(result["messages_sent"], 0)
        self.assertEqual(platform.send_public_chat_message.call_count, 1)


if __name__ == "__main__":
    unittest.main()
