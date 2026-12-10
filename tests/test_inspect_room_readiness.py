"""Regression tests for room-document readiness gating."""
import unittest
from types import SimpleNamespace

from scenarios.inspect_interface import InspectInterfaceScenario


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


if __name__ == "__main__":
    unittest.main()
