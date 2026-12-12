"""Unit tests for low-overhead performance metrics."""
import unittest
from unittest.mock import Mock, patch

from core.performance import PerformanceMetrics


class PerformanceMetricsTests(unittest.TestCase):
    def setUp(self):
        self.logger = Mock()
        self.metrics = PerformanceMetrics(
            self.logger, "stripchat", report_interval_seconds=3600
        )

    def test_snapshot_aggregates_stage_samples(self):
        self.metrics.record("listing.scan", 0.10)
        self.metrics.record("listing.scan", 0.30)
        self.metrics.record("navigation.open_room", 0.50)

        snapshot = self.metrics.snapshot(total_seconds=1.25)
        scan = snapshot["stages"]["listing.scan"]

        self.assertEqual(snapshot["platform"], "stripchat")
        self.assertEqual(snapshot["worker_wall_seconds"], 1.25)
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

    def test_collection_keeps_samples_for_aggregate_output(self):
        self.metrics.record("listing.scan", 0.125)
        self.assertEqual(
            self.metrics.snapshot()["stages"]["listing.scan"]["count"],
            1,
        )

    def test_empty_metrics_snapshot_is_valid(self):
        self.assertEqual(
            self.metrics.snapshot(),
            {"platform": "stripchat", "stages": {}},
        )

    def test_periodic_summary_is_emitted_after_interval(self):
        with patch("core.performance.time.monotonic", side_effect=[100.0, 121.0]):
            metrics = PerformanceMetrics(
                self.logger, "chaturbate", report_interval_seconds=20
            )
            metrics.record("listing.scan", 0.25)

        self.logger.info.assert_called_once()
        self.assertIn("[PERF SUMMARY]", self.logger.info.call_args.args[0])
        self.assertIn("periodic", self.logger.info.call_args.args[1])

    def test_explicit_summary_returns_and_logs_snapshot(self):
        self.metrics.record("listing.scan", 0.5)
        snapshot = self.metrics.emit_summary(reason="worker_stopped_by_access_gate")

        self.assertEqual(snapshot["stages"]["listing.scan"]["count"], 1)
        self.logger.info.assert_called_once()
        self.assertIn("worker_stopped_by_access_gate", self.logger.info.call_args.args[2])


if __name__ == "__main__":
    unittest.main()
