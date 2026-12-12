from __future__ import annotations

import os
import unittest
from unittest.mock import patch

from monitor.telemetry import driver_alive, format_duration, status_color, tcp_probe


class MonitorTelemetryTests(unittest.TestCase):
    def test_duration_formatting(self):
        self.assertEqual(format_duration(None), "--:--:--")
        self.assertEqual(format_duration(0), "00:00:00")
        self.assertEqual(format_duration(3661), "01:01:01")

    def test_status_colors(self):
        self.assertEqual(status_color("ACTIVE"), "#39D98A")
        self.assertEqual(status_color("CHECKING"), "#F5C451")
        self.assertEqual(status_color("SESSION EXPIRED"), "#FF5B62")
        self.assertEqual(status_color("UNMAPPED"), "#8B949E")

    def test_driver_liveness_checks_local_pid(self):
        self.assertIsNone(driver_alive(None))
        self.assertTrue(driver_alive(os.getpid()))
        self.assertFalse(driver_alive(-1))

    @patch("monitor.telemetry.socket.create_connection", side_effect=OSError("offline"))
    def test_tcp_probe_fails_cleanly(self, _mock_connection):
        result = tcp_probe("unreachable.example", timeout=0.2)
        self.assertEqual(result["status"], "OFFLINE")
        self.assertIsNone(result["latency_ms"])


if __name__ == "__main__":
    unittest.main()
