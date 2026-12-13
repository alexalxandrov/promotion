"""Detect protective/access gates without terminal prompts or cross-site pauses."""
from __future__ import annotations

import threading
import time
from urllib.parse import urlparse

from selenium.common.exceptions import TimeoutException, WebDriverException


CLOUDFLARE_REFRESH_GRACE_SECONDS = 15.0
CLOUDFLARE_REFRESH_POLL_SECONDS = 0.5
CLOUDFLARE_RECOVERY_POLL_SECONDS = 5.0
GATE_INSPECTION_RETRY_SECONDS = 5.0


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

    Chaturbate gets bounded ordinary refreshes, then waits passively until
    its normal public page returns. Other platforms retain their existing
    bounded handling. No challenge is solved, clicked, or hidden.
    """

    def __init__(self, platform_names, logger):
        self.platform_names = frozenset(str(name) for name in platform_names)
        if len(self.platform_names) < 2:
            raise ValueError("DualGateCoordinator requires at least two platforms")
        self.logger = logger
        self._lock = threading.Lock()
        self._failure = None
        self._cloudflare_refresh_attempts: dict[str, int] = {}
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

        # A failed DOM inspection is indeterminate, not proof that an access gate
        # is visible. Keep this worker passive and retry until inspection recovers
        # or a concrete gate/session failure can be classified.
        if detected and reason == "gate_inspection_unavailable":
            self.logger.warning(
                "[ACCESS GATE] %s gate inspection is temporarily unavailable; "
                "no gate is confirmed (webdriver_error=%s). Retrying passive inspection every %.1f seconds.",
                site,
                report.get("detail") or "unknown",
                GATE_INSPECTION_RETRY_SECONDS,
            )
            inspection_checks = 0
            while True:
                time.sleep(GATE_INSPECTION_RETRY_SECONDS)
                inspection_checks += 1
                try:
                    report = report_method(context) if callable(report_method) else {}
                    report = report or {}
                except WebDriverException as exc:
                    error_message = getattr(exc, "msg", None) or str(exc)
                    error_message = " ".join(str(error_message).split())
                    detail = type(exc).__name__
                    if error_message:
                        detail = f"{detail}: {error_message[:240]}"
                    report = {
                        "detected": True,
                        "reason": "gate_inspection_unavailable",
                        "detail": detail,
                    }
                except Exception as exc:
                    self.abort(exc)
                    raise RuntimeError(
                        f"Could not recheck account/access state for {site}"
                    ) from exc

                reason = str(report.get("reason") or "protective_or_access_gate")
                detected = bool(report.get("detected"))
                if reason != "gate_inspection_unavailable":
                    if detected:
                        self.logger.warning(
                            "[ACCESS GATE] %s inspection recovered and confirmed "
                            "a gate (%s); applying normal gate handling",
                            site,
                            reason,
                        )
                    else:
                        self.logger.info(
                            "[ACCESS GATE] %s inspection recovered; no visible "
                            "access gate was found. Resuming normal checks.",
                            site,
                        )
                    break

                if inspection_checks % 12 == 0:
                    self.logger.warning(
                        "[ACCESS GATE] %s DOM inspection is still unavailable; "
                        "no gate has been confirmed (webdriver_error=%s). Passive retry #%d; next check in %.1f seconds.",
                        site,
                        report.get("detail") or "unknown",
                        inspection_checks,
                        GATE_INSPECTION_RETRY_SECONDS,
                    )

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
            try:
                parsed = urlparse(str(context.driver.current_url or ""))
                refresh_key = f"{site}:{parsed.scheme}://{parsed.netloc}{parsed.path}"
            except Exception:
                refresh_key = f"{site}:current-page-unavailable"

            # Chaturbate may show this interstitial intermittently. Permit up to
            # three ordinary refreshes there; keep the existing one-refresh limit
            # on every other platform. No challenge controls are ever used.
            maximum_attempts = 3 if site == "chaturbate" else 1

            while True:
                with self._lock:
                    attempts_used = self._cloudflare_refresh_attempts.get(refresh_key, 0)
                    if attempts_used >= maximum_attempts:
                        attempt = attempts_used
                        should_refresh = False
                    else:
                        attempt = attempts_used + 1
                        self._cloudflare_refresh_attempts[refresh_key] = attempt
                        should_refresh = True

                if not should_refresh:
                    self.logger.warning(
                        "[CLOUDFLARE] The %d ordinary refresh attempts for %s were "
                        "already used; no additional refresh will be issued.",
                        maximum_attempts,
                        site,
                    )
                    break

                self.logger.warning(
                    "[CLOUDFLARE] Interstitial detected on %s (marker=%r); "
                    "performing ordinary page refresh %d/%d without interacting "
                    "with the challenge",
                    site,
                    report.get("marker"),
                    attempt,
                    maximum_attempts,
                )
                try:
                    context.driver.refresh()
                except TimeoutException:
                    self.logger.warning(
                        "[CLOUDFLARE] Refresh %d/%d reached its navigation timeout; "
                        "checking current page",
                        attempt,
                        maximum_attempts,
                    )
                except WebDriverException as exc:
                    self.logger.warning(
                        "[CLOUDFLARE] Ordinary refresh %d/%d failed (%s); "
                        "rechecking current page state",
                        attempt,
                        maximum_attempts,
                        type(exc).__name__,
                    )

                # Wait passively for the normal page/challenge state to settle.
                deadline = time.monotonic() + CLOUDFLARE_REFRESH_GRACE_SECONDS
                self.logger.info(
                    "[CLOUDFLARE] Waiting up to %.1f seconds after refresh %d/%d; "
                    "no challenge interaction will be attempted",
                    CLOUDFLARE_REFRESH_GRACE_SECONDS,
                    attempt,
                    maximum_attempts,
                )
                while time.monotonic() < deadline:
                    time.sleep(CLOUDFLARE_REFRESH_POLL_SECONDS)
                    try:
                        refreshed_report = (
                            report_method(context) if callable(report_method) else {}
                        )
                        refreshed_report = refreshed_report or {}
                    except Exception as exc:
                        self.abort(exc)
                        raise RuntimeError(
                            f"Could not recheck account/access state for {site} after refresh"
                        ) from exc

                    if not refreshed_report.get("detected"):
                        self.logger.info(
                            "[CLOUDFLARE] Interstitial cleared after ordinary refresh "
                            "%d/%d; continuing normal page checks",
                            attempt,
                            maximum_attempts,
                        )
                        return False

                    reason = str(
                        refreshed_report.get("reason") or "protective_or_access_gate"
                    )
                    report = refreshed_report
                    if reason != "cloudflare_challenge":
                        self.logger.warning(
                            "[SAFETY] A different protective/access gate appeared "
                            "after refresh (%s); stopping %s without interaction",
                            reason,
                            site,
                        )
                        raise PlatformGateDetected(site, reason)

                if attempt < maximum_attempts:
                    self.logger.warning(
                        "[CLOUDFLARE] Challenge remains after ordinary refresh %d/%d; "
                        "trying the next bounded refresh",
                        attempt,
                        maximum_attempts,
                    )
                    continue

                # All permitted ordinary refreshes have been used. Leave the
                # refresh loop and wait passively without reloading the page.
                break

            if site != "chaturbate":
                self.logger.warning(
                    "[CLOUDFLARE] Challenge remains after the ordinary refresh "
                    "and passive grace period; stopping only %s for this run. "
                    "No challenge interaction will be attempted.",
                    site,
                )
                raise PlatformGateDetected(site, "cloudflare_challenge_persisted")

            self.logger.warning(
                "[CLOUDFLARE] Challenge remains after %d ordinary refreshes and "
                "passive grace periods; %s will now wait indefinitely for the "
                "normal public page. No further refresh or challenge interaction "
                "will be attempted.",
                maximum_attempts,
                site,
            )

            # This blocks only the affected platform worker; the peer platform
            # continues independently while Chaturbate is checked every five seconds.
            recovery_checks = 0
            while True:
                time.sleep(CLOUDFLARE_RECOVERY_POLL_SECONDS)
                recovery_checks += 1
                try:
                    refreshed_report = (
                        report_method(context) if callable(report_method) else {}
                    )
                    refreshed_report = refreshed_report or {}
                except Exception as exc:
                    self.abort(exc)
                    raise RuntimeError(
                        f"Could not recheck account/access state for {site} while waiting"
                    ) from exc

                if refreshed_report.get("detected"):
                    recovery_reason = str(
                        refreshed_report.get("reason") or "protective_or_access_gate"
                    )
                    if recovery_reason != "cloudflare_challenge":
                        self.logger.warning(
                            "[SAFETY] A different protective/access gate appeared "
                            "while waiting (%s); stopping %s without interaction",
                            recovery_reason,
                            site,
                        )
                        raise PlatformGateDetected(site, recovery_reason)

                    if recovery_checks % 12 == 0:
                        self.logger.info(
                            "[CLOUDFLARE] Still waiting for %s; challenge remains "
                            "visible. Passive check #%d; next check in %.1f seconds.",
                            site,
                            recovery_checks,
                            CLOUDFLARE_RECOVERY_POLL_SECONDS,
                        )
                    continue

                # A missing challenge marker alone is not enough: wait until
                # the browser has a ready document on an allowed public route.
                try:
                    page_state = context.driver.execute_script(
                        "return {ready: document.readyState, body: Boolean(document.body)};"
                    ) or {}
                    if (
                        page_state.get("ready") not in {"interactive", "complete"}
                        or not page_state.get("body")
                    ):
                        if recovery_checks % 12 == 0:
                            self.logger.info(
                                "[CLOUDFLARE] Challenge marker is gone, but %s's "
                                "document is not ready yet; continuing passive wait",
                                site,
                            )
                        continue

                    current_url = str(context.driver.current_url or "")
                    route_method = getattr(platform, "classify_public_route", None)
                    route = route_method(current_url) if callable(route_method) else ""
                except WebDriverException as exc:
                    if recovery_checks % 12 == 0:
                        self.logger.info(
                            "[CLOUDFLARE] Browser page is still settling (%s); "
                            "continuing passive wait",
                            type(exc).__name__,
                        )
                    continue
                except Exception as exc:
                    self.abort(exc)
                    raise RuntimeError(
                        f"Could not validate the recovered public page for {site}"
                    ) from exc

                if route not in {"public_room", "landing"}:
                    if recovery_checks % 12 == 0:
                        self.logger.info(
                            "[CLOUDFLARE] Challenge marker is gone, but the current "
                            "route is %r; waiting for an allowed public page",
                            route or "unknown",
                        )
                    continue

                self.logger.info(
                    "[CLOUDFLARE] Challenge cleared; ordinary public page is ready "
                    "(route=%s, url=%s). Resuming %s.",
                    route,
                    current_url.split("?", 1)[0],
                    site,
                )
                return False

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
