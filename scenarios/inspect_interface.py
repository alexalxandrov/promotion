"""Autonomous inspection of public room cards and chat UI structure."""
from __future__ import annotations

import json
import random
import time

from selenium.common.exceptions import InvalidSessionIdException, WebDriverException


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
            except InvalidSessionIdException:
                raise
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
        if platform.handle_page_keyword_match(context):
            self._wait_for_document(
                context, "page after keyword-triggered mirror switch",
                timeout=landing_timeout,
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
        candidate_pool: dict[str, dict] = {}
        failed_candidates: set[str] = set()
        printed_candidates = False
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
        except InvalidSessionIdException:
            browser_session_lost = True
        discovery_started = time.monotonic()
        discovery_deadline = discovery_started + discovery_timeout
        room_started = None
        room_total_budget = room_load_timeout
        last_discovery_status = 0.0
        last_scroll_at = discovery_started
        last_scan_at = 0.0
        last_scroll_bottom = False
        random_selection_delay = max(
            0.0,
            float(getattr(inspection, "random_selection_delay_seconds", 8.0)),
        )

        while selected is None and time.monotonic() < discovery_deadline:
            try:
                if platform.handle_page_keyword_match(context):
                    self._wait_for_document(
                        context, "page after keyword-triggered mirror switch",
                        timeout=min(landing_timeout, 10),
                    )
                    continue

                if not continue_clicked:
                    continue_clicked = platform.click_continue_interstitial(context)
                    if continue_clicked:
                        time.sleep(2.0)
                        result = platform.inspect_public_page(context)
                        context.logger.info(
                            "[NAVIGATION] Continue clicked; scanning the entered public site"
                        )
                        if context.diagnostics:
                            context.diagnostics.capture_screenshot(
                                context, "rooms_listing_after_continue"
                            )

                now = time.monotonic()
                elapsed = now - discovery_started

                if now - last_scan_at >= 1.0:
                    candidates = platform.find_public_room_candidates(context)
                    result["public_room_candidates"] = candidates
                    new_candidates = []
                    for item in candidates:
                        href = str(item.get("href") or "")
                        if href and href not in candidate_pool and href not in failed_candidates:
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
                    pool = list(candidate_pool.values())
                    selected = random.choice(pool)
                    context.logger.info(
                        "[SELECTION] Random public room selected from %d unique candidate(s): %s — %s",
                        len(pool), selected.get("label") or "Unnamed",
                        selected.get("href"),
                    )
                    try:
                        platform.open_selected_public_room(context, selected)
                    except (WebDriverException, RuntimeError, PermissionError) as exc:
                        context.logger.warning(
                            "[NAVIGATION] Random room card could not be opened; "
                            "will retry with another candidate: %s",
                            type(exc).__name__,
                        )
                        failed_href = str(selected.get("href") or "")
                        failed_candidates.add(failed_href)
                        candidate_pool.pop(failed_href, None)
                        selected = None
                    else:
                        room_started = time.monotonic()
                        result["room_navigation_url"] = selected["href"]
                        result["room_navigation_mode"] = "random_public_room_card_click"
                        result["random_room_candidates"] = len(pool)
                        context.logger.info(
                            "[NAVIGATION] Random public room card clicked; starting %s-second "
                            "room-load and chat-detection timer",
                            room_load_timeout,
                        )
                        break

            except InvalidSessionIdException as exc:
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

            if now - last_scroll_at >= 2.5:
                try:
                    scroll_state = platform.scroll_public_room_listing(context)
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

            time.sleep(0.5)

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
            # Give every discovered mirror its own room/chat detection window.
            # The overall deadline remains finite: one configured timeout per
            # unvisited mirror plus the currently selected mirror.
            remaining_mirrors = platform.untried_mirror_count()
            mirror_readiness_timeout = min(room_load_timeout, 10)
            room_total_budget = (
                room_load_timeout
                + remaining_mirrors * (room_load_timeout + mirror_readiness_timeout)
            )
            room_deadline = room_started + room_total_budget
            mirror_deadline = room_started + room_load_timeout
            last_status_log = 0.0
            last_chat_toggle = 0.0
            room_inspected = False

            last_known_url = str(result.get("room_navigation_url") or last_known_url)
            context.logger.info(
                "[MIRROR] Room/chat phase budget: %s seconds per mirror, "
                "%d untried mirror(s), total budget=%s seconds",
                room_load_timeout, remaining_mirrors, room_total_budget,
            )
            while time.monotonic() < room_deadline:
                try:
                    gate_reason = platform.manual_gate_reason(context)
                    if gate_reason:
                        result["room_inspection"] = {
                            "status": "manual_gate_requires_operator",
                            "manual_gate": gate_reason,
                            "url": context.driver.current_url,
                            "chat_ui": None,
                            "message_contents_read": False,
                            "messages_sent": 0,
                        }
                        context.logger.warning(
                            "[CHAT] Stopped on manual gate %r; operator action is required",
                            gate_reason,
                        )
                        break

                    if platform.handle_page_keyword_match(context):
                        self._wait_for_document(
                            context, "room page after keyword-triggered mirror switch",
                            timeout=mirror_readiness_timeout,
                        )
                        mirror_deadline = time.monotonic() + room_load_timeout
                        continue

                    matched_keyword = platform.matched_page_keyword(context)
                    if matched_keyword:
                        if platform.has_untried_mirrors() and platform.advance_to_next_mirror(
                            context, matched_keyword
                        ):
                            self._wait_for_document(
                                context, "room page after persistent page trigger",
                                timeout=mirror_readiness_timeout,
                            )
                            mirror_deadline = time.monotonic() + room_load_timeout
                            continue

                        result["room_inspection"] = {
                            "status": "page_trigger_persisted_all_mirrors_exhausted",
                            "matched_trigger": matched_keyword,
                            "url": context.driver.current_url,
                            "chat_ui": None,
                            "message_contents_read": False,
                            "messages_sent": 0,
                        }
                        context.logger.warning(
                            "[MIRROR] Page trigger %r remains, but no further mirror "
                            "can be used; chat detection is stopping",
                            matched_keyword,
                        )
                        break

                    current_url = context.driver.current_url
                    last_known_url = current_url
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
                            composer_ready = bool(chat.get("composer_enabled"))
                            login_visible = bool(chat.get("login_control_visible"))
                            if composer_ready:
                                status = "public_chat_composer_ready"
                            elif login_visible:
                                status = "public_chat_requires_manual_login"
                            else:
                                status = "public_chat_found_composer_disabled"
                            result["room_inspection"] = {
                                "status": status,
                                "url": current_url,
                                "chat_ui": chat,
                                "manual_action_required": not composer_ready,
                                "message_contents_read": False,
                                "messages_sent": 0,
                            }
                            context.logger.info(
                                "[CHAT] root_found=true composer_enabled=%s login_control_visible=%s status=%s",
                                composer_ready, login_visible, status,
                            )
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
                    if now >= mirror_deadline:
                        if platform.has_untried_mirrors():
                            context.logger.warning(
                                "[MIRROR] Chat UI was not detected on the current mirror "
                                "within %s seconds; trying the next unvisited mirror",
                                room_load_timeout,
                            )
                            if platform.advance_to_next_mirror(
                                context, "public chat UI not detected within mirror time budget"
                            ):
                                self._wait_for_document(
                                    context, "room page after chat-driven mirror fallback",
                                    timeout=mirror_readiness_timeout,
                                )
                                mirror_deadline = time.monotonic() + room_load_timeout
                                continue

                            gate_reason = platform.manual_gate_reason(context)
                            if gate_reason:
                                result["room_inspection"] = {
                                    "status": "manual_gate_requires_operator",
                                    "manual_gate": gate_reason,
                                    "url": context.driver.current_url,
                                    "chat_ui": None,
                                    "message_contents_read": False,
                                    "messages_sent": 0,
                                }
                            else:
                                result["room_inspection"] = {
                                    "status": "mirror_rotation_failed",
                                    "url": context.driver.current_url,
                                    "chat_ui": None,
                                    "message_contents_read": False,
                                    "messages_sent": 0,
                                }
                                context.logger.warning(
                                    "[MIRROR] Could not advance to another mirror; ending mirror fallback"
                                )
                            break

                        context.logger.warning(
                            "[MIRROR] No unvisited mirrors remain and the public chat UI "
                            "was not detected"
                        )
                        break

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
                            elapsed, room_total_budget, context.driver.current_url,
                            page_state.get("ready_state"),
                            page_state.get("body_present"),
                            page_state.get("link_count"),
                            page_state.get("image_count"),
                        )
                        last_status_log = now
                except InvalidSessionIdException as exc:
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

                time.sleep(0.5)

            if not room_inspected and "room_inspection" not in result and not browser_session_lost:
                try:
                    final_url = context.driver.current_url
                    last_known_url = final_url
                    final_chat = platform.inspect_chat_interface(context)
                except InvalidSessionIdException:
                    browser_session_lost = True
                    final_url = last_known_url
                    final_chat = None
                if platform.is_allowed_public_landing_url(final_url):
                    status = "room_navigation_not_completed_within_timeout"
                    context.logger.warning(
                        "[NAVIGATION] Room URL was not reached within the %s-second mirror budget",
                        room_total_budget,
                    )
                else:
                    status = "chat_ui_not_detected_within_room_load_timeout"
                    context.logger.warning(
                        "[CHAT] Room loaded, but public chat UI was not detected "
                        "within the %s-second total mirror budget",
                        room_total_budget,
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
        result["room_load_budget_seconds"] = room_total_budget
        result["room_load_budget_per_mirror_seconds"] = room_load_timeout
        result["room_load_elapsed_seconds"] = (
            round(time.monotonic() - room_started, 2) if room_started else 0.0
        )
        try:
            final_page_url = context.driver.current_url
        except InvalidSessionIdException:
            final_page_url = last_known_url or result.get("room_navigation_url") or "browser-session-lost"
        context.logger.info(
            "[STEP 5/5] Inspection complete: title=%r url=%s links=%d controls=%d room_candidates=%d",
            result.get("title", ""),
            final_page_url,
            len(result.get("links", [])),
            len(result.get("controls", [])),
            len(candidates),
        )
        context.logger.info(
            "Inspection result:\\n%s",
            json.dumps(result, ensure_ascii=False, indent=2),
        )
        return result
