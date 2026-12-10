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
        context.logger.info("Waiting up to %.1f seconds for document readiness (%s)", budget, phase)

        while time.monotonic() < deadline:
            try:
                state = driver.execute_script(
                    "return {ready: document.readyState, body: Boolean(document.body)};"
                )
                if state and state.get("body") and state.get("ready") in {"interactive", "complete"}:
                    context.logger.info(
                        "Document ready: state=%s (%s)", state.get("ready"), phase
                    )
                    return
            except WebDriverException:
                pass
            time.sleep(0.25)

        context.logger.warning("Document readiness budget expired (%s); inspecting current DOM", phase)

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
        self._wait_for_document(
            context, "landing page", timeout=landing_timeout
        )

        continue_clicked = platform.click_continue_interstitial(context)
        platform.accept_cookie_consent(context)
        time.sleep(1.0)

        result = platform.inspect_public_page(context)
        candidates = []
        printed_candidates = False
        configured_preferred = str(inspection.preferred_room_url or "").strip()
        preferred = (
            platform.adapt_preferred_room_url(configured_preferred)
            if configured_preferred and hasattr(platform, "adapt_preferred_room_url")
            else configured_preferred
        )
        if preferred and hasattr(platform, "adapt_preferred_room_url"):
            mapped_preferred = platform.adapt_preferred_room_url(preferred)
            if mapped_preferred != preferred:
                context.logger.info(
                    "Mapped configured room path to selected mirror: %s",
                    mapped_preferred,
                )
                preferred = mapped_preferred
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
            "Starting public-room discovery: budget=%s seconds; "
            "room-load budget after click=%s seconds",
            discovery_timeout, room_load_timeout,
        )
        discovery_started = time.monotonic()
        discovery_deadline = discovery_started + discovery_timeout
        room_started = None

        while selected is None and time.monotonic() < discovery_deadline:
            try:
                if not continue_clicked:
                    continue_clicked = platform.click_continue_interstitial(context)
                    if continue_clicked:
                        time.sleep(2.0)
                        result = platform.inspect_public_page(context)
                        candidates = []
                        printed_candidates = False
                        context.logger.info(
                            "Continue was clicked; refreshing room discovery against the entered site"
                        )
                        if context.diagnostics:
                            context.diagnostics.capture_screenshot(
                                context, "rooms_listing_after_continue"
                            )

                candidates = platform.find_public_room_candidates(context)
                result["public_room_candidates"] = candidates
                if candidates and not printed_candidates:
                    print("\n[PUBLIC ROOM CANDIDATES]")
                    for item in candidates:
                        print(
                            f"#{item.get('number', '?'):>2}  "
                            f"{item.get('label') or 'Unnamed'}  {item.get('href')}"
                        )
                    printed_candidates = True

                if preferred:
                    selected = next(
                        (item for item in candidates if item.get("href") == preferred),
                        None,
                    )
                    if selected:
                        context.logger.info(
                            "Configured public room detected: %s", preferred
                        )
                        platform.open_selected_public_room(context, selected)
                        room_started = time.monotonic()
                        result["room_navigation_url"] = preferred
                        context.logger.info(
                            "Room navigation dispatched; starting a fresh %s-second "
                            "room-load/chat-detection budget",
                            room_load_timeout,
                        )
                        break
            except WebDriverException as exc:
                context.logger.debug(
                    "Transient browser error during room discovery: %s",
                    type(exc).__name__,
                )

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
                "Configured public room was not detected within %s seconds",
                discovery_timeout,
            )
        else:
            room_deadline = room_started + room_load_timeout
            base_url = str(getattr(platform, "base_url", "")).rstrip("/")
            last_status_log = 0.0
            last_chat_toggle = 0.0
            room_inspected = False

            while time.monotonic() < room_deadline:
                try:
                    current_url = context.driver.current_url
                    normalized_url = current_url.rstrip("/")

                    # Do not mistake the still-visible listing URL for a loaded room.
                    if normalized_url == base_url:
                        pass
                    elif not platform.is_allowed_public_room_url(current_url):
                        result["room_inspection"] = {
                            "status": "stopped_on_non_public_or_restricted_route",
                            "url": current_url,
                            "chat_ui": None,
                        }
                        context.logger.warning(
                            "Stopped: room navigation left the allowed public-room route"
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
                                    "Public Chat panel opened; checking its structure again"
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
                            "Room still loading/being inspected: elapsed=%.1fs/%ss "
                            "url=%s ready_state=%s body=%s links=%s images=%s",
                            elapsed, room_load_timeout, context.driver.current_url,
                            page_state.get("ready_state"),
                            page_state.get("body_present"),
                            page_state.get("link_count"),
                            page_state.get("image_count"),
                        )
                        last_status_log = now
                except WebDriverException as exc:
                    context.logger.debug(
                        "Transient browser error during room load/chat detection: %s",
                        type(exc).__name__,
                    )

                time.sleep(0.5)

            if not room_inspected and "room_inspection" not in result:
                final_url = context.driver.current_url
                final_chat = platform.inspect_chat_interface(context)
                if final_url.rstrip("/") == base_url:
                    status = "room_navigation_not_completed_within_timeout"
                    context.logger.warning(
                        "Room URL was not reached within the %s-second room-load budget",
                        room_load_timeout,
                    )
                else:
                    status = "chat_ui_not_detected_within_room_load_timeout"
                    context.logger.warning(
                        "Room route was reached, but public chat UI was not detected "
                        "within the %s-second room-load budget",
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
            "Inspection: title=%r url=%s links=%d controls=%d room_candidates=%d",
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
