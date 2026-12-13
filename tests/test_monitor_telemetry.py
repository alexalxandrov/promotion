from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from monitor.telemetry import (
    driver_alive,
    format_duration,
    read_cpu_package_temp_c,
    status_color,
    tcp_probe,
    temperature_color,
)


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

    def test_reads_cpu_package_temperature_not_individual_core(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            device = root / "hwmon4"
            device.mkdir()
            (device / "name").write_text("coretemp\\n", encoding="ascii")
            (device / "temp1_label").write_text("Package id 0\\n", encoding="ascii")
            (device / "temp1_input").write_text("35000\\n", encoding="ascii")
            (device / "temp2_label").write_text("Core 0\\n", encoding="ascii")
            (device / "temp2_input").write_text("28000\\n", encoding="ascii")

            self.assertEqual(read_cpu_package_temp_c(root), 35.0)

    def test_cpu_temperature_missing_sensor_returns_none(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertIsNone(read_cpu_package_temp_c(Path(directory)))

    def test_cpu_temperature_colors(self):
        self.assertEqual(temperature_color(None), "#8B949E")
        self.assertEqual(temperature_color(45.0), "#39D98A")
        self.assertEqual(temperature_color(75.0), "#F5C451")
        self.assertEqual(temperature_color(90.0), "#FF5B62")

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
