"""Autonomous inspection of public room cards and chat UI structure."""
from __future__ import annotations

import json
import time

from selenium.common.exceptions import WebDriverException


class InspectInterfaceScenario:
    name = "inspect"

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
            try:
                state = driver.execute_script(
                    "return {ready: document.readyState, body: Boolean(document.body)};"
                )
                if state and state.get("body") and state.get("ready") in {"interactive", "complete"}:
                    context.logger.info(
                        "[PAGE] Ready: state=%s phase=%s",
                        state.get("ready"), phase,
                    )
                    return
            except WebDriverException:
                pass
            time.sleep(0.25)

        context.logger.warning(
            "[PAGE] Readiness timeout (%s); inspecting the DOM currently available",
            phase,
        )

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

    def execute(self, context, platform) -> dict:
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

        context.logger.info("[STEP 2/5] Checking the site-entry Continue control")
        continue_clicked = platform.click_continue_interstitial(context)
        if continue_clicked:
            context.logger.info(
                "[NAVIGATION] Continue clicked; waiting for the public site content"
            )
        else:
            context.logger.info(
                "[NAVIGATION] Continue is not visible yet; discovery will keep checking"
            )
        platform.accept_cookie_consent(context)
        time.sleep(1.0)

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

        result = platform.inspect_public_page(context)
        candidates = []
        printed_candidates = False
        configured_preferred = str(inspection.preferred_room_url or "").strip()
        preferred = (
            platform.adapt_preferred_room_url(configured_preferred)
            if configured_preferred and hasattr(platform, "adapt_preferred_room_url")
            else configured_preferred
        )
        if preferred != configured_preferred:
            context.logger.info(
                "Mapped configured room path to selected mirror: %s", preferred
            )
        selected = None

        if context.diagnostics:
            context.diagnostics.capture_screenshot(
                context,
                "rooms_listing_after_continue" if continue_clicked
                else "page_before_continue_or_room_detection"
            )
        if continue_clicked:
            time.sleep(2.0)
            result = platform.inspect_public_page(context)

        context.logger.info(
            "[STEP 3/5] Discovering the configured public room: target=%s budget=%s s",
            preferred or "not configured", discovery_timeout,
        )
        context.logger.info(
            "[DEBUG] Room-load budget after room click: %s s",
            room_load_timeout,
        )
        discovery_started = time.monotonic()
        discovery_deadline = discovery_started + discovery_timeout
        room_started = None
        last_discovery_status = 0.0
        last_candidate_count = -1

        last_scroll_at = discovery_started
        last_scroll_bottom = False
        last_scan_at = 0.0
        direct_fallback_after = min(30.0, max(5.0, discovery_timeout * 0.25))

        while selected is None and time.monotonic() < discovery_deadline:
            try:
                if not continue_clicked:
                    continue_clicked = platform.click_continue_interstitial(context)
                    if continue_clicked:
                        time.sleep(2.0)
                        result = platform.inspect_public_page(context)
                        candidates = []
                        printed_candidates = False
                        last_scan_at = 0.0
                        context.logger.info(
                            "[NAVIGATION] Continue clicked; refreshing discovery on the entered site"
                        )
                        if context.diagnostics:
                            context.diagnostics.capture_screenshot(
                                context, "rooms_listing_after_continue"
                            )

                now = time.monotonic()
                if now - last_scan_at >= 1.0:
                    candidates = platform.find_public_room_candidates(
                        context, preferred_url=preferred
                    )
                    result["public_room_candidates"] = candidates
                    last_scan_at = now

                    if candidates and not printed_candidates:
                        print("\n[PUBLIC ROOM CANDIDATES]")
                        for item in candidates:
                            print(
                                f"#{item.get('number', '?'):>2}  "
                                f"{item.get('label') or 'Unnamed'}  {item.get('href')}"
                            )
                        printed_candidates = True

                    if preferred:
                        matching_candidate = next(
                            (
                                item for item in candidates
                                if platform.matches_preferred_room_url(
                                    item.get("href", ""), preferred
                                )
                            ),
                            None,
                        )
                        if matching_candidate:
                            context.logger.info(
                                "[NAVIGATION] Configured public room card found: %s",
                                matching_candidate.get("href"),
                            )
                            # Set selected only after the click succeeds. A stale or
                            # detached card must not start the room-load timer.
                            platform.open_selected_public_room(
                                context, matching_candidate
                            )
                            selected = matching_candidate
                            room_started = time.monotonic()
                            result["room_navigation_url"] = matching_candidate["href"]
                            result["room_navigation_mode"] = "public_room_card_click"
                            context.logger.info(
                                "[NAVIGATION] Room card clicked; starting %s-second "
                                "room-load and chat-detection timer",
                                room_load_timeout,
                            )
                            break

            except (WebDriverException, RuntimeError) as exc:
                context.logger.debug(
                    "[DISCOVERY DEBUG] Transient room-card scan/click issue: %s",
                    type(exc).__name__,
                )

            now = time.monotonic()
            elapsed = now - discovery_started

            if now - last_discovery_status >= 10.0:
                context.logger.info(
                    "[DISCOVERY] Still scanning: visible_public_room_candidates=%d "
                    "elapsed=%.1f/%s s target=%s url=%s",
                    len(candidates), elapsed, discovery_timeout,
                    preferred or "not configured", context.driver.current_url,
                )
                last_discovery_status = now

            if now - last_scroll_at >= 2.5:
                try:
                    scroll_state = platform.scroll_public_room_listing(context)
                except WebDriverException as exc:
                    scroll_state = {"moved": False, "error": type(exc).__name__}

                if scroll_state.get("moved"):
                    context.logger.info(
                        "[SCROLL] Advanced room listing: container=%s position=%s/%s "
                        "at_bottom=%s",
                        scroll_state.get("container", "unknown"),
                        scroll_state.get("position", "?"),
                        scroll_state.get("maximum", "?"),
                        scroll_state.get("at_bottom", False),
                    )
                elif scroll_state.get("at_bottom") and not last_scroll_bottom:
                    context.logger.info(
                        "[SCROLL] Reached the current end of the room listing; "
                        "waiting for any lazy-loaded cards"
                    )
                last_scroll_bottom = bool(scroll_state.get("at_bottom"))
                last_scroll_at = now

            # The configured room URL is an explicit operator choice. If its card
            # is not exposed by the listing after a short scan, open that same
            # public URL directly rather than selecting an unrelated room.
            if preferred and elapsed >= direct_fallback_after:
                try:
                    platform.open_configured_public_room(context, preferred)
                    selected = {
                        "number": "configured",
                        "label": "Configured public room",
                        "href": preferred,
                    }
                    room_started = time.monotonic()
                    result["room_navigation_url"] = preferred
                    result["room_navigation_mode"] = "direct_configured_url_fallback"
                    context.logger.info(
                        "[NAVIGATION] Direct room navigation started; "
                        "starting %s-second room-load and chat-detection timer",
                        room_load_timeout,
                    )
                    break
                except (WebDriverException, RuntimeError, PermissionError) as exc:
                    context.logger.exception(
                        "[NAVIGATION] Could not open configured public room URL: %s",
                        exc,
                    )
                    break

            time.sleep(0.5)

        result["room_discovery_elapsed_seconds"] = round(
            time.monotonic() - discovery_started, 2
        )

        if selected is None:
            result["room_inspection"] = {
                "status": "configured_room_not_found_within_discovery_budget",
                "configured_url": preferred or None,
                "chat_ui": None,
            }
            context.logger.warning(
                "[DISCOVERY] Configured public room was not detected within %s seconds",
                discovery_timeout,
            )
        else:
            context.logger.info(
                "[STEP 4/5] Waiting for the public room and its chat interface"
            )
            room_deadline = room_started + room_load_timeout
            base_url = str(getattr(platform, "base_url", "")).rstrip("/")
            last_status_log = 0.0
            last_chat_toggle = 0.0
            room_inspected = False

            while time.monotonic() < room_deadline:
                try:
                    current_url = context.driver.current_url
                    normalized_url = current_url.rstrip("/")

                    # A regional host may briefly redirect through its site root.
                    # Wait there instead of misclassifying it as a restricted route.
                    if platform.is_allowed_public_landing_url(current_url):
                        pass
                    elif not platform.is_allowed_public_room_url(current_url):
                        result["room_inspection"] = {
                            "status": "stopped_on_non_public_or_restricted_route",
                            "url": current_url,
                            "chat_ui": None,
                        }
                        context.logger.warning(
                            "[NAVIGATION] Stopped: room navigation left the allowed public-room route"
                        )
                        break
                    else:
                        chat = platform.inspect_chat_interface(context)
                        if chat.get("chat_root_found"):
                            self._print_chat_summary(chat)
                            result["room_inspection"] = {
                                "status": "inspected",
                                "url": current_url,
                                "chat_ui": chat,
                                "message_contents_read": False,
                                "messages_sent": 0,
                            }
                            if context.diagnostics:
                                context.diagnostics.capture_screenshot(
                                    context, "selected_public_room_chat"
                                )
                            room_inspected = True
                            break

                        now = time.monotonic()
                        # Public chat may be behind a collapsed Chat tab. Retry
                        # occasionally because the control can appear after rendering.
                        if now - last_chat_toggle >= 8.0:
                            if platform.open_public_chat_panel(context):
                                context.logger.info(
                                    "[CHAT] Public Chat panel opened; checking its structure again"
                                )
                                time.sleep(1.0)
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
                except WebDriverException as exc:
                    context.logger.debug(
                        "[DEBUG] Transient browser error during room load/chat detection: %s",
                        type(exc).__name__,
                    )

                time.sleep(0.5)

            if not room_inspected and "room_inspection" not in result:
                final_url = context.driver.current_url
                final_chat = platform.inspect_chat_interface(context)
                if platform.is_allowed_public_landing_url(final_url):
                    status = "room_navigation_not_completed_within_timeout"
                    context.logger.warning(
                        "[NAVIGATION] Room URL was not reached within the %s-second budget",
                        room_load_timeout,
                    )
                else:
                    status = "chat_ui_not_detected_within_room_load_timeout"
                    context.logger.warning(
                        "[CHAT] Room loaded, but public chat UI was not detected "
                        "within the %s-second budget",
                        room_load_timeout,
                    )
                result["room_inspection"] = {
                    "status": status,
                    "url": final_url,
                    "chat_ui": final_chat,
                    "message_contents_read": False,
                    "messages_sent": 0,
                }

        result["landing_page_budget_seconds"] = landing_timeout
        result["room_discovery_budget_seconds"] = discovery_timeout
        result["room_load_budget_seconds"] = room_load_timeout
        result["room_load_elapsed_seconds"] = (
            round(time.monotonic() - room_started, 2) if room_started else 0.0
        )
        context.logger.info(
            "[STEP 5/5] Inspection complete: title=%r url=%s links=%d controls=%d room_candidates=%d",
            result.get("title", ""),
            context.driver.current_url,
            len(result.get("links", [])),
            len(result.get("controls", [])),
            len(candidates),
        )
        context.logger.info(
            "Inspection result:\\n%s",
            json.dumps(result, ensure_ascii=False, indent=2),
        )
        return result
