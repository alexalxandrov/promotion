from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from monitor.state import MonitorState


class MonitorStateTests(unittest.TestCase):
    def test_initial_state_is_written(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "monitor.json"
            state = MonitorState(path)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "STARTING")
            self.assertEqual(payload["message_total"], 0)
            self.assertEqual(payload["message_counts"], {})
            self.assertIn("started_at", payload)
            self.assertEqual(state.snapshot()["status"], "STARTING")

    def test_update_merges_values_and_updates_timestamp(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "monitor.json"
            state = MonitorState(path)
            state.update(status="RUNNING", message_total=7)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["status"], "RUNNING")
            self.assertEqual(payload["message_total"], 7)
            self.assertIn("accounts", payload)

    def test_message_counts_are_cumulative_and_platform_scoped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "monitor.json"
            state = MonitorState(path)

            state.update_message_count("stripchat", 1)
            state.update_message_count("chaturbate", 2)
            state.update_message_count("stripchat", 3)

            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(
                payload["message_counts"],
                {"stripchat": 3, "chaturbate": 2},
            )
            self.assertEqual(payload["message_total"], 5)

    def test_browser_updates_are_platform_scoped(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "monitor.json"
            state = MonitorState(path)
            state.update_browser("Stripchat", started_at=123.0, driver_pid=456)
            state.update_browser("chaturbate", started_at=124.0)
            payload = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(payload["browsers"]["stripchat"]["driver_pid"], 456)
            self.assertEqual(payload["browsers"]["chaturbate"]["started_at"], 124.0)


if __name__ == "__main__":
    unittest.main()
