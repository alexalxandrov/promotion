"""Detect protective/access gates without terminal prompts or cross-site pauses."""
from __future__ import annotations

import threading


class PlatformGateDetected(RuntimeError):
    """Raised when one platform presents a login or protective-access gate."""

    def __init__(self, platform_name: str, reason: str = "protective_or_access_gate"):
        self.platform_name = str(platform_name or "unknown")
        self.reason = str(reason or "protective_or_access_gate")
        super().__init__(
            f"{self.platform_name} presented a protective/access gate ({self.reason})"
        )


class DualGateCoordinator:
    """Check each browser independently; never pause a peer or prompt for input.

    A detected gate ends only the affected platform worker. It is not solved,
    clicked through, hidden, or retried on another host.
    """

    def __init__(self, platform_names, logger):
        self.platform_names = frozenset(str(name) for name in platform_names)
        if len(self.platform_names) < 2:
            raise ValueError("DualGateCoordinator requires at least two platforms")
        self.logger = logger
        self._lock = threading.Lock()
        self._failure = None

    def abort(self, error: BaseException) -> None:
        """Propagate unexpected worker failures to the peer at its next checkpoint."""
        with self._lock:
            if self._failure is None:
                self._failure = error

    def wait_if_needed(self, context, platform) -> bool:
        """Return immediately when clear; raise for a gate on this worker only."""
        site = str(getattr(context, "platform_name", platform.name))
        if site not in self.platform_names:
            raise RuntimeError(f"Unregistered platform worker: {site}")

        with self._lock:
            failure = self._failure
        if failure is not None:
            raise RuntimeError(
                "The parallel inspection was stopped because its peer failed"
            ) from failure

        try:
            report_method = getattr(platform, "manual_gate_report", None)
            if callable(report_method):
                report = report_method(context) or {}
                detected = bool(report.get("detected"))
                reason = str(report.get("reason") or "protective_or_access_gate")
            else:
                detected = bool(platform.has_manual_gate(context))
                reason = "protective_or_access_gate"
        except Exception as exc:
            self.abort(exc)
            raise RuntimeError(
                f"Could not verify account/access state for {site}; stopping safely"
            ) from exc

        if detected:
            self.logger.warning(
                "[ACCESS GATE] %s presented a protective/access gate (%s); "
                "stopping only this platform worker without a manual prompt",
                site,
                reason,
            )
            raise PlatformGateDetected(site, reason)

        return False
