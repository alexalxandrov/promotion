"""Detect protective/access gates without terminal prompts or cross-site pauses."""
from __future__ import annotations

import threading
import time
from urllib.parse import urlparse

from selenium.common.exceptions import TimeoutException, WebDriverException


CLOUDFLARE_REFRESH_GRACE_SECONDS = 15.0
CLOUDFLARE_REFRESH_POLL_SECONDS = 0.5
CLOUDFLARE_MANUAL_WAIT_POLL_SECONDS = 1.0


class PlatformGateDetected(RuntimeError):
    """Raised when one platform presents a login or protective-access gate."""

    def __init__(self, platform_name: str, reason: str = "protective_or_access_gate"):
        self.platform_name = str(platform_name or "unknown")
        self.reason = str(reason or "protective_or_access_gate")
        super().__init__(
            f"{self.platform_name} presented a protective/access gate ({self.reason})"
        )


class DualGateCoordinator:
    """Check browsers independently and isolate protective gates by platform.

    A persistent Cloudflare page pauses only its own worker for manual
    operator resolution. No challenge is solved, clicked, hidden, or bypassed.
    Other platform workers continue independently.
    """

    def __init__(self, platform_names, logger):
        self.platform_names = frozenset(str(name) for name in platform_names)
        if len(self.platform_names) < 2:
            raise ValueError("DualGateCoordinator requires at least two platforms")
        self.logger = logger
        self._lock = threading.Lock()
        self._failure = None
        self._cloudflare_refresh_attempted: set[str] = set()
        self._transient_error_refresh_attempted: set[str] = set()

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

        # Handle an explicit site-level error panel separately from access gates.
        # This is one ordinary refresh per public page, never a challenge bypass.
        transient_method = getattr(type(platform), "transient_page_error_report", None)
        if not detected and callable(transient_method):
            try:
                page_error_report = platform.transient_page_error_report(context) or {}
                if page_error_report.get("detected"):
                    try:
                        parsed = urlparse(str(context.driver.current_url or ""))
                        page_error_key = (
                            f"{site}:{parsed.scheme}://{parsed.netloc}{parsed.path}"
                        )
                    except Exception:
                        page_error_key = f"{site}:current-page-unavailable"

                    with self._lock:
                        should_refresh_error = (
                            page_error_key not in self._transient_error_refresh_attempted
                        )
                        if should_refresh_error:
                            self._transient_error_refresh_attempted.add(page_error_key)

                    marker = str(page_error_report.get("marker") or "site_error")
                    if not should_refresh_error:
                        self.logger.warning(
                            "[PAGE ERROR] %s still displays %r after its one ordinary refresh; "
                            "stopping this platform worker",
                            site,
                            marker,
                        )
                        raise PlatformGateDetected(site, "transient_page_error_persisted")

                    self.logger.warning(
                        "[PAGE ERROR] %s displays %r; performing one ordinary page refresh",
                        site,
                        marker,
                    )
                    try:
                        context.driver.refresh()
                    except TimeoutException:
                        self.logger.warning(
                            "[PAGE ERROR] Refresh reached its navigation timeout; checking current page"
                        )
                    except WebDriverException as exc:
                        self.logger.warning(
                            "[PAGE ERROR] Ordinary refresh failed (%s); rechecking current page",
                            type(exc).__name__,
                        )

                    error_deadline = time.monotonic() + 4.0
                    error_cleared = False
                    while time.monotonic() < error_deadline:
                        time.sleep(0.25)
                        page_error_report = (
                            platform.transient_page_error_report(context) or {}
                        )
                        if not page_error_report.get("detected"):
                            error_cleared = True
                            break

                    if error_cleared:
                        self.logger.info(
                            "[PAGE ERROR] Transient site error cleared after ordinary refresh; "
                            "continuing normal page checks"
                        )
                    else:
                        self.logger.warning(
                            "[PAGE ERROR] Transient site error remains after one ordinary refresh; "
                            "stopping this platform worker"
                        )
                        raise PlatformGateDetected(
                            site, "transient_page_error_persisted"
                        )
            except PlatformGateDetected:
                raise
            except Exception as exc:
                self.abort(exc)
                raise RuntimeError(
                    f"Could not verify transient page-error state for {site}; stopping safely"
                ) from exc

        if detected and reason == "cloudflare_challenge":
            # A single ordinary page refresh is allowed for an intermittent
            # Cloudflare interstitial. Wait passively for it to clear; never solve,
            # click, or repeatedly refresh the challenge. If it persists, stop this worker.
            try:
                parsed = urlparse(str(context.driver.current_url or ""))
                refresh_key = f"{site}:{parsed.scheme}://{parsed.netloc}{parsed.path}"
            except Exception:
                refresh_key = f"{site}:current-page-unavailable"

            with self._lock:
                should_refresh = refresh_key not in self._cloudflare_refresh_attempted
                if should_refresh:
                    self._cloudflare_refresh_attempted.add(refresh_key)

            if should_refresh:
                self.logger.warning(
                    "[CLOUDFLARE] Interstitial detected on %s (marker=%r); performing one normal page refresh "
                    "and rechecking without interacting with the challenge",
                    site,
                    report.get("marker"),
                )
                try:
                    context.driver.refresh()
                except TimeoutException:
                    self.logger.warning(
                        "[CLOUDFLARE] Refresh reached its navigation timeout; checking current page"
                    )
                except WebDriverException as exc:
                    self.logger.warning(
                        "[CLOUDFLARE] Normal refresh failed (%s); rechecking current page state",
                        type(exc).__name__,
                    )

                # Give the site's normal client-side challenge/interstitial
                # enough time to finish after the single ordinary reload. This is
                # passive observation only; the challenge is never interacted with.
                deadline = time.monotonic() + CLOUDFLARE_REFRESH_GRACE_SECONDS
                self.logger.info(
                    "[CLOUDFLARE] Waiting up to %.1f seconds for the refreshed page "
                    "to return normally; no challenge interaction will be attempted",
                    CLOUDFLARE_REFRESH_GRACE_SECONDS,
                )
                while time.monotonic() < deadline:
                    time.sleep(CLOUDFLARE_REFRESH_POLL_SECONDS)
                    try:
                        refreshed_report = report_method(context) if callable(report_method) else {}
                        refreshed_report = refreshed_report or {}
                        if not refreshed_report.get("detected"):
                            self.logger.info(
                                "[CLOUDFLARE] Interstitial cleared after ordinary refresh; "
                                "continuing normal page checks"
                            )
                            return False
                        reason = str(
                            refreshed_report.get("reason") or "protective_or_access_gate"
                        )
                        report = refreshed_report
                    except Exception as exc:
                        self.abort(exc)
                        raise RuntimeError(
                            f"Could not recheck account/access state for {site} after refresh"
                        ) from exc

                if reason == "cloudflare_challenge":
                    self.logger.warning(
                        "[CLOUDFLARE] Challenge is still visible after one ordinary refresh; "
                        "pausing only %s until it is cleared manually in its browser window. "
                        "No challenge interaction or further refresh will be attempted.",
                        site,
                    )
                    stop_event = getattr(context, "stop_event", None)
                    while True:
                        if stop_event is not None and stop_event.is_set():
                            self.logger.info(
                                "[CLOUDFLARE] Stop requested while %s was paused for manual review",
                                site,
                            )
                            return False
                        time.sleep(CLOUDFLARE_MANUAL_WAIT_POLL_SECONDS)
                        try:
                            refreshed_report = (
                                report_method(context) if callable(report_method) else {}
                            ) or {}
                        except Exception as exc:
                            self.abort(exc)
                            raise RuntimeError(
                                f"Could not recheck account/access state for {site} "
                                "while waiting for manual Cloudflare resolution"
                            ) from exc

                        if not refreshed_report.get("detected"):
                            self.logger.info(
                                "[CLOUDFLARE] Challenge cleared manually on %s; "
                                "resuming this platform worker",
                                site,
                            )
                            return False

                        refreshed_reason = str(
                            refreshed_report.get("reason") or "protective_or_access_gate"
                        )
                        if refreshed_reason != "cloudflare_challenge":
                            reason = refreshed_reason
                            report = refreshed_report
                            break

        if detected:
            self.logger.warning(
                "[ACCESS GATE] %s presented a protective/access gate (%s, marker=%r); "
                "stopping only this platform worker without a manual prompt",
                site,
                reason,
                report.get("marker") if callable(report_method) else None,
            )
            raise PlatformGateDetected(site, reason)

        return False
