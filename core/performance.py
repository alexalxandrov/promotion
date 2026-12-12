"""Low-overhead per-platform timing aggregation for inspection runs."""
from __future__ import annotations

from threading import Lock


class PerformanceMetrics:
    """Collect elapsed-time samples without changing the measured operations."""

    def __init__(self, platform_name: str) -> None:
        self.platform_name = str(platform_name or "unknown")
        self._lock = Lock()
        self._samples: dict[str, list[float]] = {}

    def record(self, stage: str, elapsed_seconds: float) -> None:
        """Store one non-negative duration sample without per-event logging."""
        name = str(stage or "unknown")
        elapsed = max(0.0, float(elapsed_seconds))
        with self._lock:
            self._samples.setdefault(name, []).append(elapsed)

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
