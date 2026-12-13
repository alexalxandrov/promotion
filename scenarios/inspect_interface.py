"""Autonomous inspection of public room cards and chat UI structure."""
from __future__ import annotations

import json
import random
import time

from selenium.common.exceptions import InvalidSessionIdException, NoSuchWindowException, TimeoutException, WebDriverException

from core.dual_gate import PlatformGateDetected
from core.performance import PerformanceMetrics


class InspectInterfaceScenario:
    name = "inspect"

    @staticmethod
    def _timed_call(context, stage: str, callback, *args, **kwargs):
        """Measure one operation without altering its arguments, result, or timing policy."""
        started = time.perf_counter()
        try:
            return callback(*args, **kwargs)
        finally:
            metrics = getattr(context, "performance_metrics", None)
            if metrics is not None:
                metrics.record(stage, time.perf_counter() - started)

    @staticmethod
    def _wait_for_document(context, phase: str, timeout: float | None = None) -> None:
        driver = context.driver
        budget = float(timeout or context.config.inspection.dynamic_wait)
        deadline = time.monotonic() + budget
        context.logger.info(
            "[WAIT] Waiting up to %.1f seconds for page readiness (%s)",
            budget, phase,
        )

        while time.monotonic() < deadline:
            if callable(getattr(context, "gate_watchdog", None)):
                InspectInterfaceScenario._wait_if_manual_gate(context, None)
            try:
                state = InspectInterfaceScenario._timed_call(
                    context,
                    "page.readiness_probe",
                    driver.execute_script,
                    "return {ready: document.readyState, body: Boolean(document.body)};",
                )
                if state and state.get("body") and state.get("ready") in {"interactive", "complete"}:
                    context.logger.info(
                        "[PAGE] Ready: state=%s phase=%s",
                        state.get("ready"), phase,
                    )
                    return
            except (InvalidSessionIdException, NoSuchWindowException):
                raise
            except WebDriverException:
                pass
            time.sleep(0.25)

        context.logger.warning(
            "[PAGE] Readiness timeout (%s); inspecting the DOM currently available",
            phase,
        )

    @staticmethod
    def _room_document_state(context) -> dict:
        """Return document readiness without reading page or chat text."""
        raw = context.driver.execute_script(
            "return {ready_state: document.readyState, "
            "body_present: Boolean(document.body)};"
        ) or {}
        return {
            "ready_state": str(raw.get("ready_state") or "unknown"),
            "body_present": bool(raw.get("body_present")),
        }

    @staticmethod
    def _operator_stop_requested(context) -> bool:
        event = getattr(context, "stop_event", None)
        return bool(event is not None and event.is_set())

    @staticmethod
    def _publish_monitor_message_count(
        context, platform, completed_attempts: list[dict], current_room_count: int = 0
    ) -> None:
        """Publish the cumulative confirmed count without touching browser state."""
        monitor = getattr(context, "monitor", None)
        updater = getattr(monitor, "update_message_count", None)
        if not callable(updater):
            return

        total = max(0, int(current_room_count or 0))
        for attempt in completed_attempts:
            try:
                total += max(0, int(attempt.get("messages_sent_confirmed") or 0))
            except (TypeError, ValueError, OverflowError):
                continue

        platform_name = str(
            getattr(context, "platform_name", None)
            or getattr(platform, "name", "unknown")
        )
        try:
            updater(platform_name, total)
        except Exception as exc:
            logger = getattr(context, "logger", None)
            if logger is not None:
                logger.debug(
                    "[MONITOR] Message counter update failed: %s",
                    type(exc).__name__,
                )

    @staticmethod
    def _eligible_unattempted_candidates(
        candidate_pool: dict[str, dict], attempted_candidates: set[str]
    ) -> list[dict]:
        """Return public candidates not already attempted or marked with a paid offer."""
        return [
            item for item in candidate_pool.values()
            if str(item.get("href") or "")
            and str(item.get("href") or "") not in attempted_candidates
            and not item.get("unlock_present")
        ]

    @staticmethod
    def _refresh_public_room_candidates(
        context,
        platform,
        candidate_pool: dict[str, dict],
        attempted_candidates: set[str],
        timeout: float,
        scan_interval: float,
        scroll_interval: float,
        poll_interval: float,
        fresh_only: bool = False,
    ) -> list[dict]:
        """Rescan and scroll the listing, optionally returning only cards seen in this DOM."""
        deadline = time.monotonic() + max(0.0, float(timeout))
        scan_interval = max(0.05, float(scan_interval))
        scroll_interval = max(0.05, float(scroll_interval))
        poll_interval = max(0.05, float(poll_interval))
        last_scan = float("-inf")
        last_scroll = float("-inf")
        freshly_seen: dict[str, dict] = {}

        while (
            time.monotonic() < deadline
            and not InspectInterfaceScenario._operator_stop_requested(context)
        ):
            now = time.monotonic()
            if now - last_scan >= scan_interval:
                try:
                    discovered = InspectInterfaceScenario._timed_call(context, "listing.scan", platform.find_public_room_candidates, context)
                except (InvalidSessionIdException, NoSuchWindowException):
                    raise
                except WebDriverException as exc:
                    context.logger.debug(
                        "[DISCOVERY DEBUG] Could not refresh public room candidates: %s",
                        type(exc).__name__,
                    )
                    discovered = []

                for item in discovered:
                    href = str(item.get("href") or "")
                    if not href:
                        continue
                    if href in candidate_pool:
                        # Refresh card metadata: an Unlock marker may have appeared
                        # or disappeared since the first listing scan.
                        candidate_pool[href].update(item)
                    else:
                        candidate_pool[href] = item
                    freshly_seen[href] = candidate_pool[href]

                source_pool = freshly_seen if fresh_only else candidate_pool
                eligible = InspectInterfaceScenario._eligible_unattempted_candidates(
                    source_pool, attempted_candidates
                )
                if eligible:
                    context.logger.info(
                        "[DISCOVERY] Refreshed listing yielded %d eligible public room(s)",
                        len(eligible),
                    )
                    return eligible
                last_scan = time.monotonic()

            now = time.monotonic()
            if now - last_scroll >= scroll_interval:
                try:
                    scroll_state = InspectInterfaceScenario._timed_call(context, "listing.scroll", platform.scroll_public_room_listing, context)
                except (InvalidSessionIdException, NoSuchWindowException):
                    raise
                except WebDriverException as exc:
                    context.logger.debug(
                        "[SCROLL DEBUG] Could not advance listing during room refresh: %s",
                        type(exc).__name__,
                    )
                    scroll_state = {}
                if scroll_state.get("moved"):
                    context.logger.info(
                        "[SCROLL] Looking for additional rooms after a skipped candidate: "
                        "position=%s/%s",
                        scroll_state.get("position", "?"),
                        scroll_state.get("maximum", "?"),
                    )
                last_scroll = time.monotonic()

            remaining = deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(poll_interval, remaining))

        source_pool = freshly_seen if fresh_only else candidate_pool
        return InspectInterfaceScenario._eligible_unattempted_candidates(
            source_pool, attempted_candidates
        )

    @staticmethod
    def _choose_room_dwell_seconds(inspection) -> float:
        """Choose a random dwell duration within the configured inclusive range."""
        minimum = max(
            0.0, float(getattr(inspection, "room_dwell_min_seconds", 3.0))
        )
        maximum = max(
            minimum, float(getattr(inspection, "room_dwell_max_seconds", 15.0))
        )
        return random.uniform(minimum, maximum)

    @staticmethod
    def _send_public_chat_messages(context, platform) -> list[dict]:
        """Send a second public-chat message only after the first is confirmed."""
        first = InspectInterfaceScenario._timed_call(
            context, "chat.send_message_call", platform.send_public_chat_message, context
        )
        sends = [first]
        if not first.get("sent"):
            return sends

        interval = 5.0
        context.logger.info(
            "[CHAT MESSAGE] First public message confirmed; waiting %.1f seconds before the second",
            interval,
        )
        deadline = time.monotonic() + interval
        while time.monotonic() < deadline:
            if InspectInterfaceScenario._operator_stop_requested(context):
                context.logger.info(
                    "[CHAT MESSAGE] Operator stop requested; skipping the second message"
                )
                return sends
            time.sleep(min(0.2, deadline - time.monotonic()))

        second = InspectInterfaceScenario._timed_call(
            context, "chat.send_message_call", platform.send_public_chat_message, context
        )
        sends.append(second)
        context.logger.info(
            "[CHAT MESSAGE] Second public message attempted=%s sent_confirmed=%s status=%s",
            second.get("attempted"),
            second.get("sent"),
            second.get("status"),
        )
        return sends

    @staticmethod
    def _hold_ready_room(
        context,
        platform,
        deadline: float,
        started_at: float | None = None,
    ) -> dict:
        """Keep a ready public room open until its dwell deadline or a safety stop."""
        started = time.monotonic() if started_at is None else float(started_at)
        last_gate_check = started - 2.0
        last_status_log = started
        status = "duration_elapsed"

        while True:
            now = time.monotonic()
            remaining = deadline - now
            if remaining <= 0:
                break
            if InspectInterfaceScenario._operator_stop_requested(context):
                status = "operator_stop"
                break

            if now - last_gate_check >= 2.0:
                try:
                    current_url = context.driver.current_url
                    if platform.classify_public_route(current_url) != "public_room":
                        status = "public_room_route_changed"
                        break
                    if InspectInterfaceScenario._wait_if_manual_gate(context, platform):
                        continue
                except (InvalidSessionIdException, NoSuchWindowException):
                    status = "browser_session_lost"
                    break
                except WebDriverException as exc:
                    context.logger.warning(
                        "[ROOM DWELL] Stopping dwell after browser error: %s",
                        type(exc).__name__,
                    )
                    status = "webdriver_error"
                    break
                last_gate_check = now

            if now - last_status_log >= 5.0:
                context.logger.info(
                    "[ROOM DWELL] elapsed=%.1f/%.1fs after public chat and video became ready",
                    now - started, max(0.0, deadline - started),
                )
                last_status_log = now

            time.sleep(min(1.0, remaining))

        elapsed = max(0.0, time.monotonic() - started)
        context.logger.info(
            "[ROOM DWELL] Finished: status=%s elapsed=%.1f/%.1fs",
            status, elapsed, max(0.0, deadline - started),
        )
        return {
            "status": status,
            "elapsed_seconds": round(elapsed, 2),
            "configured_seconds": round(max(0.0, deadline - started), 2),
        }

    @staticmethod
    def _wait_for_public_video(
        context,
        platform,
        inspection,
        room_ready_at: float,
        room_deadline: float,
        initial_video: dict,
        control_attempted: bool = False,
        control_deadline: float = 0.0,
    ) -> tuple[dict, dict]:
        """Wait for a public player to decode a frame; click one explicit Play/Live control at most once."""
        video = initial_video or {}
        if video.get("playable_video_found"):
            return video, {"status": "already_playable", "waited_seconds": 0.0}

        started = time.monotonic()
        probe_after = max(
            0.5, float(getattr(inspection, "video_probe_after_seconds", 5.0))
        )
        control_wait = max(
            1.0, float(getattr(inspection, "video_control_wait_seconds", 6.0))
        )
        poll_interval = max(
            0.1, float(getattr(inspection, "room_poll_interval_seconds", 0.35))
        )
        probe_deadline = room_ready_at + probe_after
        deadline = min(
            room_deadline,
            control_deadline if control_attempted and control_deadline > started
            else max(started, probe_deadline) + control_wait,
        )
        control_result = {
            "clicked": bool(control_attempted and control_deadline > 0),
            "status": "already_attempted" if control_attempted else "not_attempted",
        }

        while True:
            now = time.monotonic()
            if now >= deadline:
                break
            try:
                if platform.classify_public_route(context.driver.current_url) != "public_room":
                    return video, {
                        "status": "public_room_route_changed",
                        "waited_seconds": round(time.monotonic() - started, 2),
                        "control": control_result,
                    }
                InspectInterfaceScenario._wait_if_manual_gate(context, platform)
                video = InspectInterfaceScenario._timed_call(context, "room.inspect_video", platform.inspect_video_player, context) or {}
                if video.get("playable_video_found"):
                    elapsed = round(time.monotonic() - started, 2)
                    context.logger.info(
                        "[VIDEO] Public player decoded a frame after %.1fs", elapsed
                    )
                    return video, {
                        "status": "video_ready",
                        "waited_seconds": elapsed,
                        "control": control_result,
                    }

                now = time.monotonic()
                if not control_attempted and now >= probe_deadline:
                    control_attempted = True
                    control_result = platform.activate_public_video_control(context) or {}
                    context.logger.info(
                        "[VIDEO] Play/Live control check: clicked=%s status=%s kind=%s",
                        control_result.get("clicked"),
                        control_result.get("status"),
                        control_result.get("control_kind", "-"),
                    )
                    if control_result.get("clicked"):
                        deadline = min(
                            room_deadline, time.monotonic() + control_wait
                        )
                time.sleep(min(poll_interval, max(0.0, deadline - time.monotonic())))
            except PlatformGateDetected as exc:
                return video, {
                    "status": "protective_gate_detected",
                    "reason": exc.reason,
                    "waited_seconds": round(time.monotonic() - started, 2),
                    "control": control_result,
                }
            except (InvalidSessionIdException, NoSuchWindowException):
                return video, {
                    "status": "browser_session_lost",
                    "waited_seconds": round(time.monotonic() - started, 2),
                    "control": control_result,
                }
            except WebDriverException as exc:
                context.logger.warning(
                    "[VIDEO] Player wait stopped after WebDriver error: %s",
                    type(exc).__name__,
                )
                return video, {
                    "status": "webdriver_error",
                    "error_type": type(exc).__name__,
                    "waited_seconds": round(time.monotonic() - started, 2),
                    "control": control_result,
                }

        elapsed = round(time.monotonic() - started, 2)
        context.logger.info(
            "[VIDEO] Player did not decode a frame before the wait deadline (%.1fs)",
            elapsed,
        )
        return video, {
            "status": "video_not_ready_timeout",
            "waited_seconds": elapsed,
            "control": control_result,
        }

    @staticmethod
    def _print_chat_summary(chat: dict) -> None:
        context_available = chat.get("available", False)
        print("\n[CHAT UI INSPECTION]")
        if not context_available:
            print("Chat UI inspection failed:", chat.get("error_type", "unknown"))
            return
        print("Visible chat containers:", chat.get("visible_chat_container_count", 0))
        print("Visible chat composer fields:", chat.get("visible_chat_composer_count", 0))
        print("Visible chat-related controls:", chat.get("visible_chat_control_count", 0))
        print("Message contents read: no")
        for index, field in enumerate(chat.get("chat_composers", []), start=1):
            print(
                f"{index:02d}. tag={field.get('tag')} type={field.get('type') or '-'} "
                f"role={field.get('role') or '-'} enabled={field.get('enabled')}"
            )

    @staticmethod
    def _wait_if_manual_gate(context, platform) -> bool:
        """Check for protective gates without pausing or interacting with them."""
        watchdog = getattr(context, "gate_watchdog", None)
        if callable(watchdog):
            return bool(watchdog())
        if platform is None:
            return False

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
            context.logger.error(
                "[SAFETY] Could not verify account/access state; stopping this platform: %s",
                type(exc).__name__,
            )
            raise RuntimeError(
                "Account/access state could not be verified; browser session will stop"
            ) from exc

        if detected:
            platform_name = str(
                getattr(context, "platform_name", getattr(platform, "name", "unknown"))
            )
            context.logger.warning(
                "[ACCESS GATE] %s presented a protective/access gate (%s); "
                "this platform worker will stop without a manual prompt",
                platform_name,
                reason,
            )
            raise PlatformGateDetected(platform_name, reason)
        return False

    @staticmethod
    def _reload_public_room_once(
        context, platform, already_reloaded: bool, timeout: float
    ) -> bool:
        """Reload the same public room once after a transient UI-readiness failure."""
        if already_reloaded:
            return False

        # Never refresh through a login, CAPTCHA, age, or other access gate.
        InspectInterfaceScenario._wait_if_manual_gate(context, platform)
        context.logger.warning(
            "[ROOM RELOAD] Public-room UI was not ready; "
            "refreshing the same room once before skipping it"
        )
        try:
            InspectInterfaceScenario._timed_call(
                        context, "navigation.refresh_page", context.driver.refresh
                    )
        except TimeoutException:
            context.logger.warning(
                "[ROOM RELOAD] Refresh reached its page-load timeout; checking the current DOM"
            )
        except WebDriverException as exc:
            context.logger.warning(
                "[ROOM RELOAD] Could not refresh the current room: %s",
                type(exc).__name__,
            )
            return False

        InspectInterfaceScenario._wait_for_document(
            context,
            "public room after one reload",
            timeout=min(8.0, max(2.0, float(timeout))),
        )
        try:
            current_url = context.driver.current_url
        except WebDriverException:
            return False
        if platform.classify_public_route(current_url) != "public_room":
            context.logger.warning(
                "[ROOM RELOAD] Refresh did not remain on the selected public room; "
                "the room will be skipped"
            )
            return False

        context.logger.info(
            "[ROOM RELOAD] Refreshed the same public room; room inspection continues"
        )
        return True

    @staticmethod
    def _open_public_room_until_available(
        context,
        platform,
        candidate_pool: dict[str, dict],
        attempted_candidates: set[str],
        discovery_timeout: float,
        scan_interval: float,
        scroll_interval: float,
        poll_interval: float,
    ) -> dict:
        """Rescan the official public listing until a room card opens successfully.

        This loop is intentionally unbounded for Chaturbate. It retries transient
        listing/card failures but stops immediately when a protective/access gate
        is detected or the browser session is gone.
        """
        cycle = 0
        backoff = max(1.0, min(3.0, float(poll_interval) * 4.0))

        while True:
            if InspectInterfaceScenario._operator_stop_requested(context):
                return {}
            InspectInterfaceScenario._wait_if_manual_gate(context, platform)
            try:
                current_url = str(context.driver.current_url or "")
                if not platform.is_allowed_public_landing_url(current_url):
                    InspectInterfaceScenario._timed_call(context, "navigation.open_listing", platform.open_public_landing, context)
                    InspectInterfaceScenario._wait_for_document(
                        context,
                        "public listing recovery",
                        timeout=min(8.0, max(2.0, float(discovery_timeout))),
                    )

                listing_url = str(context.driver.current_url or "")
                if not platform.is_allowed_public_landing_url(listing_url):
                    raise RuntimeError(
                        "Platform did not return to its configured public listing"
                    )

                candidate_pool.clear()
                discovered = InspectInterfaceScenario._timed_call(context, "listing.scan", platform.find_public_room_candidates, context)
                for item in discovered:
                    href = str(item.get("href") or "")
                    if href:
                        candidate_pool[href] = item

                eligible = InspectInterfaceScenario._eligible_unattempted_candidates(
                    candidate_pool, attempted_candidates
                )
                if not eligible:
                    eligible = InspectInterfaceScenario._refresh_public_room_candidates(
                        context,
                        platform,
                        candidate_pool,
                        attempted_candidates,
                        timeout=discovery_timeout,
                        scan_interval=scan_interval,
                        scroll_interval=scroll_interval,
                        poll_interval=poll_interval,
                        fresh_only=bool(getattr(platform, "fresh_room_candidates_only", False)),
                    )

                if not eligible:
                    cycle += 1
                    attempted_candidates.clear()
                    candidate_pool.clear()
                    context.logger.warning(
                        "[DISCOVERY] public listing pass %d found no unused room; "
                        "refreshing the public listing and starting another pass",
                        cycle,
                    )
                    InspectInterfaceScenario._timed_call(
                        context, "navigation.refresh_page", context.driver.refresh
                    )
                    InspectInterfaceScenario._wait_for_document(
                        context,
                        "public listing after retry refresh",
                        timeout=min(8.0, max(2.0, float(discovery_timeout))),
                    )
                    time.sleep(backoff)
                    continue

                while eligible:
                    selected = random.choice(eligible)
                    href = str(selected.get("href") or "")
                    InspectInterfaceScenario._wait_if_manual_gate(context, platform)
                    try:
                        InspectInterfaceScenario._timed_call(context, "navigation.open_room", platform.open_public_room_candidate, context, selected)
                    except (InvalidSessionIdException, NoSuchWindowException):
                        raise
                    except (WebDriverException, RuntimeError, PermissionError) as exc:
                        if href:
                            attempted_candidates.add(href)
                        eligible = [
                            item for item in eligible
                            if str(item.get("href") or "") != href
                        ]
                        context.logger.warning(
                            "[NAVIGATION] Public room card attempt failed; "
                            "the room is marked for this scan pass and another is tried: %s",
                            type(exc).__name__,
                        )
                        # A failed click can leave the tab on a partial route.
                        # Check the gate outside the retryable exception handler.
                        InspectInterfaceScenario._wait_if_manual_gate(context, platform)
                        try:
                            InspectInterfaceScenario._timed_call(context, "navigation.open_listing", platform.open_public_landing, context)
                            InspectInterfaceScenario._wait_for_document(
                                context,
                                "public listing after failed room click",
                                timeout=min(8.0, max(2.0, float(discovery_timeout))),
                            )
                        except (InvalidSessionIdException, NoSuchWindowException):
                            raise
                        except WebDriverException as recovery_exc:
                            context.logger.warning(
                                "[NAVIGATION] public listing recovery will retry: %s",
                                type(recovery_exc).__name__,
                            )
                            break
                        continue

                    InspectInterfaceScenario._wait_if_manual_gate(context, platform)
                    opened_url = str(context.driver.current_url or "")
                    if (
                        not platform.is_allowed_public_room_url(opened_url)
                        or not platform.matches_preferred_room_url(opened_url, href)
                    ):
                        if href:
                            attempted_candidates.add(href)
                        eligible = [
                            item for item in eligible
                            if str(item.get("href") or "") != href
                        ]
                        context.logger.warning(
                            "[NAVIGATION] Public room card click landed on an unexpected "
                            "public route; returning to the listing for another candidate",
                        )
                        InspectInterfaceScenario._timed_call(context, "navigation.open_listing", platform.open_public_landing, context)
                        InspectInterfaceScenario._wait_for_document(
                            context,
                            "public listing after unexpected room route",
                            timeout=min(8.0, max(2.0, float(discovery_timeout))),
                        )
                        continue

                    context.logger.info(
                        "[NAVIGATION] Public room opened in continuous recovery loop: %s",
                        opened_url.split("?", 1)[0],
                    )
                    return selected

                cycle += 1
                attempted_candidates.clear()
                candidate_pool.clear()
                context.logger.warning(
                    "[DISCOVERY] Public listing pass %d exhausted its visible cards; "
                    "the listing will be rescanned",
                    cycle,
                )
                time.sleep(backoff)

            except PlatformGateDetected:
                raise
            except (InvalidSessionIdException, NoSuchWindowException):
                raise
            except WebDriverException as exc:
                context.logger.warning(
                    "[RECOVERY] Public listing cycle failed; retrying without ending inspection: %s",
                    type(exc).__name__,
                )
                time.sleep(backoff)

    def execute(self, context, platform) -> dict:
        performance_started = time.perf_counter()
        platform_label = str(getattr(context, "platform_name", platform.name))
        context.performance_metrics = PerformanceMetrics(context.logger, platform_label)
        inspection = context.config.inspection
        landing_timeout = int(inspection.landing_page_timeout)
        discovery_timeout = int(inspection.room_discovery_timeout)
        room_load_timeout = int(inspection.room_load_timeout)
        # Each phase has its own clock. In particular, room navigation receives
        # the full room_load_timeout AFTER the selected card has been clicked.
        context.logger.info("[STEP 1/5] Waiting for the selected landing page")
        self._wait_for_document(
            context, "landing page", timeout=landing_timeout
        )
        self._wait_if_manual_gate(context, platform)
        if InspectInterfaceScenario._timed_call(
                    context, "navigation.keyword_match", platform.handle_page_keyword_match, context
                ):
            self._wait_for_document(
                context, "page after keyword-triggered mirror switch",
                timeout=landing_timeout,
            )

        context.logger.info("[STEP 2/5] Checking the site-entry Continue control")
        continue_clicked = InspectInterfaceScenario._timed_call(
                context, "site.entry_control", platform.click_continue_interstitial, context
            )
        if continue_clicked:
            context.logger.info(
                "[NAVIGATION] Continue clicked; waiting for the public site content"
            )
        else:
            context.logger.info(
                "[NAVIGATION] Continue is not visible yet; discovery will keep checking"
            )
        InspectInterfaceScenario._timed_call(
            context, "site.cookie_consent", platform.accept_cookie_consent, context
        )
        time.sleep(0.4)

        try:
            locale_info = context.driver.execute_script(
                "return {navigator: navigator.language || '', "
                "document: document.documentElement ? "
                "(document.documentElement.lang || '') : ''};"
            ) or {}
            context.logger.info(
                "[LOCALE] Browser language=%s page language=%s",
                locale_info.get("navigator") or "unknown",
                locale_info.get("document") or "not declared",
            )
        except WebDriverException as exc:
            context.logger.debug(
                "[LOCALE DEBUG] Could not inspect page language: %s",
                type(exc).__name__,
            )

        result = InspectInterfaceScenario._timed_call(
            context, "site.inspect_public_page", platform.inspect_public_page, context
        )
        candidates = []
        candidate_pool: dict[str, dict] = {}
        attempted_candidates: set[str] = set()
        printed_candidates = False
        selected = None
        attempted_room_count = 0
        skipped_room_count = 0
        skip_current_room = False
        skip_reason = ""
        completed_room_count = 0
        room_attempt_results: list[dict] = []
        last_successful_room_result: dict | None = None

        if context.diagnostics:
            InspectInterfaceScenario._timed_call(context, "diagnostics.screenshot", context.diagnostics.capture_screenshot, 
                context,
                f"{platform_label}_"
                + ("rooms_listing_after_continue" if continue_clicked
                   else "page_before_continue_or_room_detection")
            )
        if continue_clicked:
            time.sleep(0.8)
            result = InspectInterfaceScenario._timed_call(
            context, "site.inspect_public_page", platform.inspect_public_page, context
        )

        context.logger.info(
            "[STEP 3/5] Discovering a random public room: budget=%s s",
            discovery_timeout,
        )
        context.logger.info(
            "[DEBUG] Room-load budget after room click: %s s",
            room_load_timeout,
        )
        browser_session_lost = False
        last_known_url = ""
        try:
            last_known_url = context.driver.current_url
        except (InvalidSessionIdException, NoSuchWindowException):
            browser_session_lost = True
        discovery_started = time.monotonic()
        discovery_deadline = discovery_started + discovery_timeout
        room_started = None
        last_discovery_status = 0.0
        last_scroll_at = discovery_started
        last_scan_at = 0.0
        last_scroll_bottom = False
        random_selection_delay = max(
            0.0,
            float(getattr(inspection, "random_selection_delay_seconds", 2.0)),
        )
        scan_interval = float(getattr(inspection, "scan_interval_seconds", 0.5))
        scroll_interval = float(getattr(inspection, "scroll_interval_seconds", 1.5))
        room_poll_interval = float(getattr(inspection, "room_poll_interval_seconds", 0.35))

        while (
            selected is None
            and time.monotonic() < discovery_deadline
            and not self._operator_stop_requested(context)
        ):
            try:
                self._wait_if_manual_gate(context, platform)
                if InspectInterfaceScenario._timed_call(
                    context, "navigation.keyword_match", platform.handle_page_keyword_match, context
                ):
                    self._wait_for_document(
                        context, "page after keyword-triggered mirror switch",
                        timeout=min(landing_timeout, 10),
                    )
                    continue

                if not continue_clicked:
                    continue_clicked = InspectInterfaceScenario._timed_call(
                context, "site.entry_control", platform.click_continue_interstitial, context
            )
                    if continue_clicked:
                        time.sleep(0.8)
                        result = InspectInterfaceScenario._timed_call(
            context, "site.inspect_public_page", platform.inspect_public_page, context
        )
                        context.logger.info(
                            "[NAVIGATION] Continue clicked; scanning the entered public site"
                        )
                        if context.diagnostics:
                            InspectInterfaceScenario._timed_call(context, "diagnostics.screenshot", context.diagnostics.capture_screenshot, 
                                context, f"{platform_label}_rooms_listing_after_continue"
                            )

                now = time.monotonic()
                elapsed = now - discovery_started

                if now - last_scan_at >= scan_interval:
                    candidates = InspectInterfaceScenario._timed_call(context, "listing.scan", platform.find_public_room_candidates, context)
                    result["public_room_candidates"] = candidates
                    new_candidates = []
                    for item in candidates:
                        href = str(item.get("href") or "")
                        if href and href not in candidate_pool and href not in attempted_candidates:
                            candidate_pool[href] = item
                            new_candidates.append(item)

                    if new_candidates:
                        context.logger.info(
                            "[DISCOVERY] Added %d new public room(s); unique_pool=%d",
                            len(new_candidates), len(candidate_pool),
                        )
                        if not printed_candidates:
                            print("\n[PUBLIC ROOM CANDIDATES]")
                            printed_candidates = True
                        for item in new_candidates:
                            print(
                                f"#{item.get('number', '?'):>2}  "
                                f"{item.get('label') or 'Unnamed'}  {item.get('href')}"
                            )
                    last_scan_at = now

                # Give lazy-loaded listings a short collection window, then
                # select one room at random from all unique public cards found.
                if candidate_pool and elapsed >= random_selection_delay:
                    pool = self._eligible_unattempted_candidates(
                        candidate_pool, attempted_candidates
                    )
                    if not pool:
                        context.logger.info(
                            "[SELECTION] Current listing contains no candidate without an Unlock offer"
                        )
                    else:
                        selected = random.choice(pool)
                        context.logger.info(
                            "[SELECTION] Random public room selected from %d eligible candidate(s): %s — %s",
                            len(pool), selected.get("label") or "Unnamed",
                            selected.get("href"),
                        )
                    if selected is not None:
                        try:
                            InspectInterfaceScenario._timed_call(context, "navigation.open_room", platform.open_selected_public_room, context, selected)
                        except (WebDriverException, RuntimeError, PermissionError) as exc:
                            context.logger.warning(
                                "[NAVIGATION] Random room card could not be opened; "
                                "will retry with another candidate: %s",
                                type(exc).__name__,
                            )
                            failed_href = str(selected.get("href") or "")
                            attempted_candidates.add(failed_href)
                            candidate_pool.pop(failed_href, None)
                            selected = None
                        else:
                            room_started = time.monotonic()
                            attempted_room_count = 1
                            result["room_navigation_url"] = selected["href"]
                            result["room_navigation_mode"] = "random_public_room_card_click"
                            result["random_room_candidates"] = len(pool)
                            context.logger.info(
                                "[NAVIGATION] Random public room card clicked; starting %s-second "
                                "room-load and chat-detection timer",
                                room_load_timeout,
                            )
                            break

            except (InvalidSessionIdException, NoSuchWindowException) as exc:
                browser_session_lost = True
                context.logger.error(
                    "[BROWSER] Selenium session was lost during room discovery: %s",
                    type(exc).__name__,
                )
                break
            except WebDriverException as exc:
                context.logger.debug(
                    "[DISCOVERY DEBUG] Transient room-card scan issue: %s",
                    type(exc).__name__,
                )

            now = time.monotonic()
            elapsed = now - discovery_started
            if now - last_discovery_status >= 10.0:
                context.logger.info(
                    "[DISCOVERY] Still scanning: visible=%d unique_pool=%d "
                    "elapsed=%.1f/%s s url=%s",
                    len(candidates), len(candidate_pool), elapsed,
                    discovery_timeout, context.driver.current_url,
                )
                last_discovery_status = now

            if now - last_scroll_at >= scroll_interval:
                try:
                    scroll_state = InspectInterfaceScenario._timed_call(context, "listing.scroll", platform.scroll_public_room_listing, context)
                except WebDriverException as exc:
                    scroll_state = {"moved": False, "error": type(exc).__name__}

                if scroll_state.get("moved"):
                    context.logger.info(
                        "[SCROLL] Advanced public room listing: container=%s position=%s/%s "
                        "at_bottom=%s",
                        scroll_state.get("container", "unknown"),
                        scroll_state.get("position", "?"),
                        scroll_state.get("maximum", "?"),
                        scroll_state.get("at_bottom", False),
                    )
                elif scroll_state.get("at_bottom") and not last_scroll_bottom:
                    context.logger.info(
                        "[SCROLL] Reached current listing end; waiting for lazy-loaded rooms"
                    )
                last_scroll_bottom = bool(scroll_state.get("at_bottom"))
                last_scroll_at = now

            time.sleep(room_poll_interval)

        if (
            selected is None
            and platform.name == "chaturbate"
            and not browser_session_lost
            and not result.get("challenge_detected")
            and not self._operator_stop_requested(context)
        ):
            context.logger.warning(
                "[DISCOVERY] Initial Chaturbate scan found no room; "
                "switching to the continuous recovery loop"
            )
            selected = self._open_public_room_until_available(
                context,
                platform,
                candidate_pool,
                attempted_candidates,
                discovery_timeout,
                scan_interval,
                scroll_interval,
                room_poll_interval,
            )
            attempted_room_count = 1
            room_started = time.monotonic()
            result["room_navigation_url"] = selected["href"]
            result["room_navigation_mode"] = "continuous_public_room_recovery"
            result["random_room_candidates"] = len(candidate_pool)

        result["random_room_discovered_count"] = len(candidate_pool)
        result["room_discovery_elapsed_seconds"] = round(
            time.monotonic() - discovery_started, 2
        )

        if selected is None and not result.get("challenge_detected"):
            result["room_inspection"] = {
                "status": (
                    "browser_session_lost"
                    if browser_session_lost
                    else "no_public_room_candidates_found"
                    if not candidate_pool
                    else "random_public_room_navigation_not_completed"
                ),
                "chat_ui": None,
            }
            context.logger.warning(
                "[DISCOVERY] No random public room was opened within %s seconds; "
                "unique_candidates=%d",
                discovery_timeout, len(candidate_pool),
            )
        elif selected is not None and not result.get("challenge_detected"):
            context.logger.info(
                "[STEP 4/5] Waiting for the public room and its chat interface"
            )
            room_inspected = False
            last_known_url = str(result.get("room_navigation_url") or last_known_url)
            room_reload_attempted = False

            # Each room has a fresh load budget; Chaturbate may receive one
            # same-room reload before the candidate is skipped.
            while (
                not room_inspected
                and "room_inspection" not in result
                and not browser_session_lost
                and not self._operator_stop_requested(context)
            ):
                room_deadline = time.monotonic() + room_load_timeout
                last_status_log = 0.0
                last_chat_status_log = 0.0
                last_chat_toggle = 0.0
                last_gate_check = 0.0
                video_control_attempted = False
                video_control_deadline = 0.0
                room_ready_at: float | None = None
                last_document_wait_log = 0.0
                skip_current_room = False
                skip_reason = ""
                player_diagnostics_captured = False

                while (
                    time.monotonic() < room_deadline
                    and not self._operator_stop_requested(context)
                ):
                    try:
                        if InspectInterfaceScenario._timed_call(
                    context, "navigation.keyword_match", platform.handle_page_keyword_match, context
                ):
                            self._wait_for_document(
                                context, "room page after keyword-triggered mirror switch",
                                timeout=min(room_load_timeout, 10),
                            )
                            continue

                        current_url = context.driver.current_url
                        last_known_url = current_url

                        # The site root can be a transient redirect while the room route loads.
                        route_class = platform.classify_public_route(current_url)
                        if route_class == "landing":
                            pass
                        elif route_class != "public_room":
                            safe_current_url = current_url.split("?", 1)[0].split("#", 1)[0]
                            self._wait_if_manual_gate(context, platform)
                            if platform.name == "chaturbate":
                                skip_current_room = True
                                skip_reason = "unexpected_non_public_route"
                                context.logger.warning(
                                    "[NAVIGATION] Chaturbate left the public-room route "
                                    "(%s); recovering through the official listing",
                                    route_class,
                                )
                            else:
                                result["room_inspection"] = {
                                    "status": "stopped_on_non_public_or_restricted_route",
                                    "url": safe_current_url,
                                    "route_class": route_class,
                                    "chat_ui": None,
                                }
                                context.logger.warning(
                                    "[NAVIGATION] Stopped: room route rejected by policy; route_class=%s url=%s",
                                    route_class, safe_current_url,
                                )
                            break
                        else:
                            now = time.monotonic()
                            if now - last_gate_check >= 2.0:
                                if self._wait_if_manual_gate(context, platform):
                                    last_gate_check = time.monotonic()
                                    continue
                                last_gate_check = now

                            document_state = self._timed_call(
                                context, "page.room_document_probe",
                                self._room_document_state, context
                            )
                            if not (
                                document_state.get("body_present")
                                and document_state.get("ready_state") in {"interactive", "complete"}
                            ):
                                if now - last_document_wait_log >= 2.0:
                                    context.logger.info(
                                        "[ROOM LOAD] Waiting for document readiness: state=%s body=%s",
                                        document_state.get("ready_state"),
                                        document_state.get("body_present"),
                                    )
                                    last_document_wait_log = now
                                time.sleep(room_poll_interval)
                                continue

                            if room_ready_at is None:
                                room_ready_at = now
                                context.logger.info(
                                    "[ROOM LOAD] Room document is ready; allowing %.1f seconds "
                                    "for player and chat interface rendering",
                                    float(getattr(inspection, "video_probe_after_seconds", 5.0)),
                                )

                            access = InspectInterfaceScenario._timed_call(context, "room.inspect_unlock", platform.inspect_room_unlock, context)
                            if access.get("unlock_visible"):
                                skip_current_room = True
                                skip_reason = "unlock_offer_visible"
                                context.logger.info(
                                    "[ROOM FILTER] Unlock offer detected (%s); skipping this room",
                                    access.get("label") or "Unlock",
                                )
                                break

                            if platform.name == "chaturbate":
                                restriction = platform.room_chat_restriction_report(context)
                                if restriction.get("detected"):
                                    skip_current_room = True
                                    skip_reason = "chat_restricted_tokens"
                                    context.logger.info(
                                        "[ROOM FILTER] Chaturbate token-only chat notice detected; "
                                        "skipping this room and returning to the public listing"
                                    )
                                    break

                            chat = InspectInterfaceScenario._timed_call(context, "room.inspect_chat", platform.inspect_chat_interface, context)
                            video = InspectInterfaceScenario._timed_call(context, "room.inspect_video", platform.inspect_video_player, context)
                            now = time.monotonic()
                            if not video.get("playable_video_found"):
                                elapsed_in_room = now - (room_ready_at or now)
                                if (
                                    not player_diagnostics_captured
                                    and elapsed_in_room >= float(
                                        getattr(inspection, "video_probe_after_seconds", 5.0)
                                    )
                                ):
                                    player_diagnostics_captured = True
                                    if context.diagnostics and attempted_room_count <= 3:
                                        InspectInterfaceScenario._timed_call(context, "diagnostics.player_snapshot", context.diagnostics.capture_player_diagnostics, 
                                            context,
                                            f"{platform_label}_room-{attempted_room_count:02d}",
                                        )
                                if (
                                    not video_control_attempted
                                    and elapsed_in_room >= float(
                                        getattr(inspection, "video_probe_after_seconds", 5.0)
                                    )
                                ):
                                    video_control_attempted = True
                                    control = platform.activate_public_video_control(context)
                                    if control.get("clicked"):
                                        video_control_deadline = now + float(
                                            getattr(inspection, "video_control_wait_seconds", 6.0)
                                        )
                                        context.logger.info(
                                            "[VIDEO] Clicked explicit player control %r (kind=%s method=%s player_roots=%s live_overlays=%s); waiting for decoded frame",
                                            control.get("label"),
                                            control.get("control_kind") or "semantic_control",
                                            control.get("click_method") or "unknown",
                                            control.get("player_root_count", 0),
                                            control.get("live_overlay_count", 0),
                                        )
                                    else:
                                        context.logger.info(
                                            "[VIDEO] No Play/Live control (%s); not skipping yet because chat has its own load budget",
                                            control.get("status") or "not_found",
                                        )
                                elif (
                                    video_control_attempted
                                    and video_control_deadline
                                    and now >= video_control_deadline
                                ):
                                    context.logger.info(
                                        "[VIDEO] Video did not decode after Play/Live; continuing chat detection "
                                        "until the independent room-load deadline"
                                    )
                                    video_control_deadline = 0.0

                            if not chat.get("chat_root_found") and now - last_chat_status_log >= 5.0:
                                context.logger.info(
                                    "[CHAT] root_found=false candidates=%s containers=%s composers=%s "
                                    "ready_state=%s; continuing structural detection",
                                    chat.get("chat_candidate_count", 0),
                                    chat.get("visible_chat_container_count", 0),
                                    chat.get("visible_chat_composer_count", 0),
                                    chat.get("ready_state", "unknown"),
                                )
                                last_chat_status_log = now
                            if chat.get("chat_root_found") and chat.get("composer_enabled"):
                                # Public chat is ready independently of the video stream.
                                # A missing decoded frame must not block text entry.
                                public_ready_at = time.monotonic()
                                if room_started is not None:
                                    context.performance_metrics.record(
                                        "navigation.room_to_chat_ready",
                                        public_ready_at - room_started,
                                    )
                                dwell_seconds = self._choose_room_dwell_seconds(inspection)
                                self._print_chat_summary(chat)
                                composer_ready = bool(chat.get("composer_enabled"))
                                login_visible = bool(chat.get("login_control_visible"))
                                if composer_ready and video.get("playable_video_found"):
                                    status = "public_chat_and_video_ready"
                                elif composer_ready:
                                    status = "public_chat_ready_video_not_ready"
                                elif login_visible:
                                    status = "public_chat_and_video_ready_login_required"
                                else:
                                    status = "public_chat_and_video_ready_composer_disabled"
                                room_result = {
                                    "status": status,
                                    "url": current_url,
                                    "chat_ui": chat,
                                    "video": video,
                                    "manual_action_required": not composer_ready,
                                    "message_contents_read": False,
                                    "messages_sent": 0,
                                }
                                message_sends = self._send_public_chat_messages(
                                    context, platform
                                )
                                message_send = message_sends[0]
                                second_message_send = (
                                    message_sends[1] if len(message_sends) > 1 else None
                                )
                                if message_send.get("sent"):
                                    room_result["status"] = "public_chat_message_sent"
                                    room_result["manual_action_required"] = False
                                elif message_send.get("attempted"):
                                    room_result["status"] = (
                                        "public_chat_message_" + str(message_send.get("status") or "unconfirmed")
                                    )
                                room_result["message_send"] = message_send
                                room_result["second_message_send"] = second_message_send
                                room_result["messages_sent"] = sum(
                                    1 for item in message_sends if item.get("sent")
                                )
                                self._publish_monitor_message_count(
                                    context,
                                    platform,
                                    room_attempt_results,
                                    current_room_count=room_result["messages_sent"],
                                )
                                video_wait = {
                                    "status": "already_playable",
                                    "waited_seconds": 0.0,
                                }
                                if not video.get("playable_video_found"):
                                    video, video_wait = self._wait_for_public_video(
                                        context,
                                        platform,
                                        inspection,
                                        room_ready_at or time.monotonic(),
                                        room_deadline,
                                        video,
                                        control_attempted=video_control_attempted,
                                        control_deadline=video_control_deadline,
                                    )
                                    room_result["video"] = video
                                    if video.get("playable_video_found"):
                                        if room_result.get("status") == "public_chat_ready_video_not_ready":
                                            room_result["status"] = "public_chat_and_video_ready"
                                    if video_wait.get("status") == "browser_session_lost":
                                        browser_session_lost = True
                                room_result["video_wait"] = video_wait
                                context.logger.info(
                                    "[CHAT MESSAGE] platform=%s attempted=%s sent_confirmed=%s status=%s field=%s class=%s",
                                    platform.name,
                                    message_send.get("attempted"),
                                    message_send.get("sent"),
                                    message_send.get("status"),
                                    message_send.get("field_tag", "-"),
                                    message_send.get("field_class", "-"),
                                )
                                context.logger.info(
                                    "[ROOM DWELL] Holding ready public room for random %.1f seconds",
                                    dwell_seconds,
                                )
                                dwell_result = self._hold_ready_room(
                                    context,
                                    platform,
                                    public_ready_at + dwell_seconds,
                                    started_at=public_ready_at,
                                )
                                room_result["room_dwell"] = dwell_result
                                if dwell_result.get("status") == "manual_protective_gate_detected":
                                    room_result["status"] = "manual_protective_gate_detected"
                                    room_result["manual_action_required"] = True
                                elif dwell_result.get("status") == "browser_session_lost":
                                    browser_session_lost = True
                                    room_result["status"] = "browser_session_lost"
                                elif dwell_result.get("status") == "public_room_route_changed":
                                    room_result["status"] = "public_room_route_changed_during_dwell"
                                context.logger.info(
                                    "[CHAT] root_found=true composer_enabled=%s login_control_visible=%s status=%s",
                                    composer_ready, login_visible, status,
                                )
                                context.logger.info(
                                    "[VIDEO] playable_video_found=%s visible=%s ready=%s elements=%s",
                                    video.get("playable_video_found"),
                                    video.get("visible_video_count"),
                                    video.get("ready_video_count"),
                                    video.get("video_element_count"),
                                )
                                if context.diagnostics:
                                    InspectInterfaceScenario._timed_call(context, "diagnostics.screenshot", context.diagnostics.capture_screenshot, 
                                        context, f"{platform_label}_selected_public_room_chat"
                                    )
                                result["room_inspection"] = room_result
                                room_inspected = True
                                break
                            elif not video.get("playable_video_found"):
                                now = time.monotonic()
                                if now - last_status_log >= 5.0:
                                    first_video = (video.get("videos") or [{}])[0]
                                    context.logger.info(
                                        "[VIDEO] No visible decoded frame: visible=%s ready=%s elements=%s "
                                        "first[ready=%s network=%s frame=%sx%s paused=%s css=%s/%s "
                                        "rect=%sx%s source=%s error=%s parent=%s]",
                                        video.get("visible_video_count"),
                                        video.get("ready_video_count"),
                                        video.get("video_element_count"),
                                        first_video.get("ready_state", "-"),
                                        first_video.get("network_state", "-"),
                                        first_video.get("width", 0),
                                        first_video.get("height", 0),
                                        first_video.get("paused", "-"),
                                        first_video.get("css_display", "-"),
                                        first_video.get("css_visibility", "-"),
                                        first_video.get("rect_width", 0),
                                        first_video.get("rect_height", 0),
                                        first_video.get("current_source_present", False),
                                        first_video.get("error_code", 0),
                                        first_video.get("parent_class", "-"),
                                    )
                                    last_status_log = now

                            now = time.monotonic()
                            # Public chat may be behind a collapsed Chat tab.
                            if now - last_chat_toggle >= 8.0:
                                if InspectInterfaceScenario._timed_call(
                                    context, "room.open_chat_panel",
                                    platform.open_public_chat_panel, context
                                ):
                                    context.logger.info(
                                        "[CHAT] Public Chat panel opened; checking its structure again"
                                    )
                                    time.sleep(0.4)
                                last_chat_toggle = now

                        now = time.monotonic()
                        if now - last_status_log >= 10.0:
                            try:
                                page_state = context.driver.execute_script(
                                    """
                                    return {
                                      ready_state: document.readyState,
                                      body_present: Boolean(document.body),
                                      title: document.title || '',
                                      link_count: document.querySelectorAll('a[href]').length,
                                      image_count: document.images ? document.images.length : 0
                                    };
                                    """
                                ) or {}
                            except WebDriverException:
                                page_state = {"ready_state": "navigation_in_progress"}
                            elapsed = now - room_started
                            context.logger.info(
                                "[ROOM LOAD] elapsed=%.1fs/%ss url=%s ready_state=%s "
                                "body=%s links=%s images=%s",
                                elapsed, room_load_timeout, context.driver.current_url,
                                page_state.get("ready_state"),
                                page_state.get("body_present"),
                                page_state.get("link_count"),
                                page_state.get("image_count"),
                            )
                            last_status_log = now
                    except (InvalidSessionIdException, NoSuchWindowException) as exc:
                        browser_session_lost = True
                        result["room_inspection"] = {
                            "status": "browser_session_lost",
                            "url": last_known_url,
                            "chat_ui": None,
                            "message_contents_read": False,
                            "messages_sent": 0,
                        }
                        context.logger.error(
                            "[BROWSER] Selenium session was lost while waiting for public chat: %s",
                            type(exc).__name__,
                        )
                        break
                    except WebDriverException as exc:
                        context.logger.debug(
                            "[DEBUG] Transient browser error during room load/chat detection: %s",
                            type(exc).__name__,
                        )

                    time.sleep(room_poll_interval)

                if (
                    not room_inspected
                    and not skip_current_room
                    and not browser_session_lost
                    and not self._operator_stop_requested(context)
                    and "room_inspection" not in result
                ):
                    # Final readiness is based on the public chat composer only.
                    # Video playback is useful diagnostics, but is not a chat prerequisite.
                    try:
                        timeout_chat = InspectInterfaceScenario._timed_call(context, "room.inspect_chat", platform.inspect_chat_interface, context)
                        timeout_video = InspectInterfaceScenario._timed_call(context, "room.inspect_video", platform.inspect_video_player, context)
                    except WebDriverException as exc:
                        timeout_chat = {"chat_root_found": False, "composer_enabled": False}
                        timeout_video = {"playable_video_found": False}
                        context.logger.warning(
                            "[ROOM LOAD] Final public chat check failed: %s",
                            type(exc).__name__,
                        )

                    if timeout_chat.get("chat_root_found") and timeout_chat.get("composer_enabled"):
                        self._print_chat_summary(timeout_chat)
                        timeout_sends = self._send_public_chat_messages(
                            context, platform
                        )
                        timeout_send = timeout_sends[0]
                        timeout_second_send = (
                            timeout_sends[1] if len(timeout_sends) > 1 else None
                        )
                        timeout_url = context.driver.current_url
                        timeout_status = (
                            "public_chat_message_sent"
                            if timeout_send.get("sent")
                            else "public_chat_message_" + str(timeout_send.get("status") or "unconfirmed")
                        )
                        result["room_inspection"] = {
                            "status": timeout_status,
                            "url": timeout_url,
                            "chat_ui": timeout_chat,
                            "video": timeout_video,
                            "manual_action_required": False,
                            "message_contents_read": False,
                            "messages_sent": sum(
                                1 for item in timeout_sends if item.get("sent")
                            ),
                            "message_send": timeout_send,
                            "second_message_send": timeout_second_send,
                            "room_dwell": {
                                "status": "duration_elapsed",
                                "elapsed_seconds": 0.0,
                                "configured_seconds": 0.0,
                            },
                        }
                        room_inspected = True
                        context.logger.info(
                            "[CHAT DRAFT] Final composer check: attempted=%s status=%s field=%s class=%s",
                            timeout_send.get("attempted"),
                            timeout_send.get("sent"),
                            timeout_send.get("status"),
                            timeout_send.get("field_tag", "-"),
                            timeout_send.get("field_class", "-"),
                        )
                    else:
                        skip_current_room = True
                        skip_reason = "chat_composer_not_ready_after_timeout"
                        context.logger.warning(
                            "[ROOM FILTER] Public chat composer did not become ready within the room-load budget; "
                            "video readiness was not used to decide chat availability"
                        )

                stop_after_current_room = self._operator_stop_requested(context)
                if stop_after_current_room and not room_inspected:
                    result["room_inspection"] = (
                        result.get("room_inspection")
                        or last_successful_room_result
                        or {
                            "status": "stopped_by_operator",
                            "url": last_known_url,
                            "chat_ui": None,
                            "messages_sent": 0,
                        }
                    )
                    break

                continue_to_next_room = False

                if room_inspected:
                    completed_href = str(selected.get("href") or "")
                    if completed_href:
                        attempted_candidates.add(completed_href)
                    completed_result = result.pop("room_inspection", {})
                    last_successful_room_result = completed_result
                    completed_room_count += 1
                    message_send_result = completed_result.get("message_send") or {}
                    second_message_send_result = completed_result.get("second_message_send") or {}
                    dwell_result = completed_result.get("room_dwell") or {}
                    room_attempt_results.append({
                        "attempt": attempted_room_count,
                        "url": completed_href,
                        "status": completed_result.get("status"),
                        "message_attempted": bool(message_send_result.get("attempted"))
                        or bool(second_message_send_result.get("attempted")),
                        "message_sent_confirmed": bool(message_send_result.get("sent"))
                        or bool(second_message_send_result.get("sent")),
                        "messages_sent_confirmed": int(bool(message_send_result.get("sent")))
                        + int(bool(second_message_send_result.get("sent"))),
                        "message_status": message_send_result.get("status"),
                        "second_message_status": second_message_send_result.get("status"),
                        "dwell_status": dwell_result.get("status"),
                        "dwell_seconds": dwell_result.get("elapsed_seconds"),
                    })
                    context.logger.info(
                        "[ROOM BATCH] Ready room inspected: completed=%d skipped=%d attempted=%d",
                        completed_room_count, skipped_room_count, attempted_room_count,
                    )
                    result["room_attempts"] = room_attempt_results

                    if message_send_result.get("attempted"):
                        context.logger.info(
                            "[CHAT MESSAGE] Message attempt finished for this room; "
                            "continuing public-room rotation (sent_confirmed=%s)",
                            message_send_result.get("sent"),
                        )

                    if browser_session_lost:
                        result["room_inspection"] = completed_result
                        break

                    if stop_after_current_room:
                        result["room_inspection"] = completed_result
                        context.logger.info(
                            "[STOP] Completed current room and honored operator stop request"
                        )
                        break

                    if (
                        platform.name == "chaturbate"
                        and dwell_result.get("status") != "duration_elapsed"
                    ):
                        # Route changes may be recovered only after checking for
                        # a login, CAPTCHA, age, or other protective/access gate.
                        self._wait_if_manual_gate(context, platform)
                        context.logger.warning(
                            "[RECOVERY] Chaturbate room dwell ended with %s; "
                            "returning to the public listing cycle",
                            dwell_result.get("status"),
                        )
                    elif dwell_result.get("status") != "duration_elapsed":
                        result["room_inspection"] = completed_result
                        break

                    room_inspected = False
                    continue_to_next_room = True

                elif skip_current_room:
                    retryable_room_state = skip_reason in {
                        "video_missing_no_play_live_control",
                        "video_not_decoded_after_play_live",
                        "room_ui_not_ready_after_timeout",
                        "chat_composer_not_ready_after_timeout",
                    }
                    if retryable_room_state:
                        context.logger.info(
                            "[ROOM RELOAD] Evaluating same-room reload: reason=%s already_reloaded=%s",
                            skip_reason,
                            room_reload_attempted,
                        )
                    if (
                        retryable_room_state
                        and not room_reload_attempted
                        and self._reload_public_room_once(
                            context, platform, room_reload_attempted, room_load_timeout
                        )
                    ):
                        room_reload_attempted = True
                        room_started = time.monotonic()
                        context.logger.info(
                            "[ROOM RELOAD] Continuing the same room after its one allowed reload"
                        )
                        continue

                    skipped_href = str(selected.get("href") or "")
                    if skipped_href:
                        attempted_candidates.add(skipped_href)
                    skipped_room_count += 1
                    room_attempt_results.append({
                        "attempt": attempted_room_count,
                        "url": skipped_href,
                        "status": "skipped",
                        "reason": skip_reason,
                        "unlock_detected": skip_reason == "unlock_offer_visible",
                    })
                    context.logger.info(
                        "[ROOM FILTER] Returning to listing after %s; skipped=%d completed=%d attempted=%d",
                        skip_reason, skipped_room_count, completed_room_count,
                        attempted_room_count,
                    )
                    result["room_attempts"] = room_attempt_results
                    continue_to_next_room = True

                elif "room_inspection" in result or browser_session_lost:
                    break

                if continue_to_next_room:
                    try:
                        InspectInterfaceScenario._timed_call(context, "navigation.open_listing", platform.open_public_landing, context)
                        self._wait_for_document(
                            context, "configured public listing after room inspection",
                            timeout=min(landing_timeout, 8),
                        )
                        listing_url = context.driver.current_url
                    except (InvalidSessionIdException, NoSuchWindowException):
                        browser_session_lost = True
                        break
                    except (WebDriverException, RuntimeError, PermissionError) as exc:
                        if last_successful_room_result is not None:
                            result["room_inspection"] = last_successful_room_result
                        else:
                            result["room_inspection"] = {
                                "status": "could_not_return_to_public_listing",
                                "url": last_known_url,
                                "skipped_rooms": skipped_room_count,
                                "attempted_rooms": attempted_room_count,
                                "chat_ui": None,
                                "messages_sent": 0,
                            }
                        context.logger.warning(
                            "[NAVIGATION] Could not reopen the configured public listing: %s",
                            type(exc).__name__,
                        )
                        break

                    if not platform.is_allowed_public_landing_url(listing_url):
                        if last_successful_room_result is not None:
                            result["room_inspection"] = last_successful_room_result
                        else:
                            result["room_inspection"] = {
                                "status": "could_not_return_to_public_listing",
                                "url": listing_url,
                                "skipped_rooms": skipped_room_count,
                                "attempted_rooms": attempted_room_count,
                                "chat_ui": None,
                                "messages_sent": 0,
                            }
                        context.logger.warning(
                            "[NAVIGATION] Configured listing navigation did not return to the public root: %s",
                            listing_url,
                        )
                        break

                    fresh_candidates_only = bool(
                        getattr(platform, "fresh_room_candidates_only", False)
                    )
                    if fresh_candidates_only:
                        # Chaturbate's listing is dynamic. Cached hrefs can disappear
                        # or be replaced after a room view; use only cards present in
                        # the newly loaded listing DOM.
                        candidate_pool.clear()
                        live_candidates = InspectInterfaceScenario._timed_call(context, "listing.scan", platform.find_public_room_candidates, context)
                        for item in live_candidates:
                            href = str(item.get("href") or "")
                            if href:
                                candidate_pool[href] = item
                        context.logger.info(
                            "[DISCOVERY] Rebuilt Chaturbate candidate pool from the "
                            "current listing DOM: %d card(s)",
                            len(candidate_pool),
                        )

                    remaining = self._eligible_unattempted_candidates(
                        candidate_pool, attempted_candidates
                    )
                    if not remaining:
                        context.logger.info(
                            "[DISCOVERY] Current listing has no unused eligible cards; "
                            "rescanning and scrolling for live candidates"
                        )
                        remaining = self._refresh_public_room_candidates(
                            context,
                            platform,
                            candidate_pool,
                            attempted_candidates,
                            timeout=discovery_timeout,
                            scan_interval=scan_interval,
                            scroll_interval=scroll_interval,
                            poll_interval=room_poll_interval,
                            fresh_only=fresh_candidates_only,
                        )
                    opened_next = False
                    while remaining:
                        selected = random.choice(remaining)
                        try:
                            open_mode = InspectInterfaceScenario._timed_call(context, "navigation.open_room", platform.open_public_room_candidate, context, selected)
                            context.logger.info(
                                "[NAVIGATION] Next candidate opened using %s",
                                open_mode,
                            )
                            opened_next = True
                            break
                        except (WebDriverException, RuntimeError, PermissionError) as exc:
                            failed_href = str(selected.get("href") or "")
                            if failed_href:
                                attempted_candidates.add(failed_href)
                            remaining = [
                                item for item in remaining
                                if str(item.get("href") or "") != failed_href
                            ]
                            context.logger.warning(
                                "[NAVIGATION] Could not open candidate; trying another one: %s",
                                type(exc).__name__,
                            )

                    if not opened_next:
                        selected = self._open_public_room_until_available(
                            context,
                            platform,
                            candidate_pool,
                            attempted_candidates,
                            discovery_timeout,
                            scan_interval,
                            scroll_interval,
                            room_poll_interval,
                        )
                        if not selected and self._operator_stop_requested(context):
                            result["room_inspection"] = (
                                last_successful_room_result
                                or {
                                    "status": "stopped_by_operator",
                                    "url": listing_url,
                                    "chat_ui": None,
                                    "messages_sent": 0,
                                }
                            )
                            break
                        attempted_room_count += 1
                        room_reload_attempted = False
                        room_started = time.monotonic()
                        result["room_navigation_url"] = selected["href"]
                        result["room_navigation_mode"] = "continuous_public_room_recovery"
                        result["random_room_candidates"] = len(candidate_pool)
                        context.logger.info(
                            "[NAVIGATION] Continuous public-room loop opened next room "
                            "(attempt=%d): %s — %s",
                            attempted_room_count,
                            selected.get("label") or "Unnamed",
                            selected.get("href"),
                        )
                        continue

                    if not opened_next:
                        if last_successful_room_result is not None:
                            result["room_inspection"] = last_successful_room_result
                        else:
                            result["room_inspection"] = {
                                "status": "no_eligible_public_room_candidates",
                                "url": listing_url,
                                "skipped_rooms": skipped_room_count,
                                "attempted_rooms": attempted_room_count,
                                "chat_ui": None,
                                "messages_sent": 0,
                            }
                        result["room_batch"] = {
                            "status": "candidate_pool_exhausted",
                            "attempted_rooms": attempted_room_count,
                            "completed_rooms": completed_room_count,
                            "skipped_rooms": skipped_room_count,
                            "remaining_candidates": 0,
                        }
                        break

                    attempted_room_count += 1
                    room_reload_attempted = False
                    room_started = time.monotonic()
                    result["room_navigation_url"] = selected["href"]
                    result["random_room_candidates"] = len(candidate_pool)
                    context.logger.info(
                        "[NAVIGATION] Opened next public room (%d/%s): %s — %s",
                        attempted_room_count,
                        "∞",
                        selected.get("label") or "Unnamed",
                        selected.get("href"),
                    )
                    continue


                try:
                    final_url = context.driver.current_url
                    last_known_url = final_url
                except (InvalidSessionIdException, NoSuchWindowException):
                    browser_session_lost = True
                    break

                # Never switch hosts to get around CAPTCHA, age, login, or
                # other protective gates. Those require an operator's action.
                self._wait_if_manual_gate(context, platform)

                if (
                    platform.is_allowed_public_room_url(final_url)
                    and InspectInterfaceScenario._timed_call(
                    context, "navigation.mirror_retry", platform.switch_to_next_mirror_for_chat_retry, context
                )
                ):
                    context.logger.info(
                        "[MIRROR] Chat UI was not detected; retrying the same public room "
                        "on the next untried mirror"
                    )
                    self._wait_for_document(
                        context, "public room after chat-UI mirror retry",
                        timeout=min(room_load_timeout, 10),
                    )
                    continue

                try:
                    final_chat = InspectInterfaceScenario._timed_call(context, "room.inspect_chat", platform.inspect_chat_interface, context)
                except (InvalidSessionIdException, NoSuchWindowException):
                    browser_session_lost = True
                    final_url = last_known_url
                    final_chat = None
                if platform.is_allowed_public_landing_url(final_url):
                    status = "room_navigation_not_completed_within_timeout"
                    context.logger.warning(
                        "[NAVIGATION] Room URL was not reached within the %s-second budget",
                        room_load_timeout,
                    )
                else:
                    status = "chat_ui_not_detected_on_configured_host"
                    context.logger.warning(
                        "[CHAT] Public chat UI was not detected on the configured official host"
                    )
                final_video = InspectInterfaceScenario._timed_call(context, "room.inspect_video", platform.inspect_video_player, context)
                if not final_video.get("playable_video_found") and status == "chat_ui_not_detected_on_configured_host":
                    status = "public_video_not_detected_on_configured_host"
                result["room_inspection"] = {
                    "status": status,
                    "url": final_url,
                    "chat_ui": final_chat,
                    "video": final_video,
                    "message_contents_read": False,
                    "messages_sent": 0,
                }

        result["landing_page_budget_seconds"] = landing_timeout
        result["room_discovery_budget_seconds"] = discovery_timeout
        result["room_load_budget_seconds"] = room_load_timeout
        result["attempted_room_count"] = attempted_room_count
        result["skipped_room_count"] = skipped_room_count
        result["completed_room_count"] = completed_room_count
        result["room_attempts"] = room_attempt_results
        result["messages_sent"] = sum(
            1 for item in room_attempt_results
            if item.get("message_sent_confirmed")
        )
        if "room_inspection" not in result and last_successful_room_result is not None:
            result["room_inspection"] = last_successful_room_result
        if "room_batch" not in result and room_attempt_results:
            result["room_batch"] = {
                "status": "inspection_stopped",
                "attempted_rooms": attempted_room_count,
                "completed_rooms": completed_room_count,
                "skipped_rooms": skipped_room_count,
                "max_room_attempts": None,
            }
        result["room_load_elapsed_seconds"] = (
            round(time.monotonic() - room_started, 2) if room_started else 0.0
        )
        try:
            final_page_url = context.driver.current_url
        except (InvalidSessionIdException, NoSuchWindowException):
            final_page_url = last_known_url or result.get("room_navigation_url") or "browser-session-lost"
        context.logger.info(
            "[STEP 5/5] Inspection complete: title=%r url=%s links=%d controls=%d room_candidates=%d",
            result.get("title", ""),
            final_page_url,
            len(result.get("links", [])),
            len(result.get("controls", [])),
            len(candidates),
        )
        total_elapsed = time.perf_counter() - performance_started
        context.performance_metrics.record("scenario.total", total_elapsed)
        result["performance_metrics"] = context.performance_metrics.emit_summary(
            reason="scenario_completed",
            total_seconds=total_elapsed,
        )
        context.logger.info(
            "Inspection result:\\n%s",
            json.dumps(result, ensure_ascii=False, indent=2),
        )
        return result
