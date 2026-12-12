"""Unit tests for low-overhead performance metrics."""
import unittest
from unittest.mock import Mock

from core.performance import PerformanceMetrics


class PerformanceMetricsTests(unittest.TestCase):
    def setUp(self):
        self.logger = Mock()
        self.metrics = PerformanceMetrics(self.logger, "stripchat")

    def test_snapshot_aggregates_stage_samples(self):
        self.metrics.record("listing.scan", 0.10)
        self.metrics.record("listing.scan", 0.30)
        self.metrics.record("navigation.open_room", 0.50)

        snapshot = self.metrics.snapshot()
        scan = snapshot["stages"]["listing.scan"]

        self.assertEqual(snapshot["platform"], "stripchat")
        self.assertEqual(scan["count"], 2)
        self.assertEqual(scan["total_seconds"], 0.4)
        self.assertEqual(scan["average_seconds"], 0.2)
        self.assertEqual(scan["min_seconds"], 0.1)
        self.assertEqual(scan["max_seconds"], 0.3)
        self.assertEqual(snapshot["stages"]["navigation.open_room"]["count"], 1)

    def test_negative_duration_is_clamped_to_zero(self):
        self.metrics.record("listing.scan", -1.0)
        sample = self.metrics.snapshot()["stages"]["listing.scan"]
        self.assertEqual(sample["total_seconds"], 0.0)
        self.assertEqual(sample["min_seconds"], 0.0)

    def test_empty_metrics_snapshot_is_valid(self):
        self.assertEqual(
            self.metrics.snapshot(),
            {"platform": "stripchat", "stages": {}},
        )

    def test_each_sample_is_logged(self):
        self.metrics.record("listing.scan", 0.125)
        self.logger.info.assert_called_once()
        self.assertIn("[PERF]", self.logger.info.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
