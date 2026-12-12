"""Low-overhead per-platform timing aggregation for inspection runs."""
from __future__ import annotations

import json
import time
from threading import Lock


class PerformanceMetrics:
    """Collect elapsed-time samples and emit bounded periodic summaries."""

    def __init__(
        self,
        logger,
        platform_name: str,
        report_interval_seconds: float = 20.0,
    ) -> None:
        self.logger = logger
        self.platform_name = str(platform_name or "unknown")
        self.report_interval_seconds = max(1.0, float(report_interval_seconds))
        self._lock = Lock()
        self._samples: dict[str, list[float]] = {}
        self._last_summary_at = time.monotonic()

    def record(self, stage: str, elapsed_seconds: float) -> None:
        """Store one non-negative duration and emit a summary at most periodically."""
        name = str(stage or "unknown")
        elapsed = max(0.0, float(elapsed_seconds))
        now = time.monotonic()
        should_report = False

        with self._lock:
            self._samples.setdefault(name, []).append(elapsed)
            if now - self._last_summary_at >= self.report_interval_seconds:
                self._last_summary_at = now
                should_report = True

        if should_report:
            self.emit_summary(reason="periodic")

    def snapshot(self, total_seconds: float | None = None) -> dict:
        """Return stable per-stage aggregates, suitable for run-result JSON."""
        with self._lock:
            samples = {
                name: tuple(values)
                for name, values in self._samples.items()
            }

        stages = {}
        for name, values in sorted(samples.items()):
            total = sum(values)
            stages[name] = {
                "count": len(values),
                "total_seconds": round(total, 3),
                "average_seconds": round(total / len(values), 3),
                "min_seconds": round(min(values), 3),
                "max_seconds": round(max(values), 3),
            }

        result = {
            "platform": self.platform_name,
            "stages": stages,
        }
        if total_seconds is not None:
            result["worker_wall_seconds"] = round(max(0.0, float(total_seconds)), 3)
        return result

    def emit_summary(
        self,
        reason: str = "manual",
        total_seconds: float | None = None,
    ) -> dict:
        """Log and return the aggregate snapshot without modifying runtime behavior."""
        metrics = self.snapshot(total_seconds=total_seconds)
        self.logger.info(
            "[PERF SUMMARY] platform=%s reason=%s metrics=%s",
            self.platform_name,
            str(reason or "manual"),
            json.dumps(metrics, ensure_ascii=False, sort_keys=True),
        )
        return metrics
