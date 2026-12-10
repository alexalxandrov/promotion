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
        # One shared three-minute budget starts at scenario entry.
        deadline = time.monotonic() + 180.0
        self._wait_for_document(
            context, "landing page", timeout=max(0.1, deadline - time.monotonic())
        )

        # Handle the site's explicit Continue interstitial before discovering rooms.
        # The adapter refuses controls whose surrounding text indicates an age/identity gate.
        continue_clicked = platform.click_continue_interstitial(context)
        platform.accept_cookie_consent(context)
        time.sleep(1.0)

        result = platform.inspect_public_page(context)
        candidates = []
        printed_candidates = False
        chat_toggle_attempted = False
        preferred = str(context.config.inspection.preferred_room_url or "").strip()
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
            "Starting continuous public-room and chat detection; total budget=180 seconds"
        )
        while time.monotonic() < deadline:
            try:
                if not continue_clicked:
                    continue_clicked = platform.click_continue_interstitial(context)
                    if continue_clicked:
                        time.sleep(2.0)
                        result = platform.inspect_public_page(context)
                        candidates = []
                        selected = None
                        printed_candidates = False
                        context.logger.info(
                            "Continue was clicked; refreshing room discovery against the entered site"
                        )
                        if context.diagnostics:
                            context.diagnostics.capture_screenshot(
                                context, "rooms_listing_after_continue"
                            )
                if selected is None:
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
                            result["room_navigation_url"] = context.driver.current_url

                if selected is not None:
                    current_url = context.driver.current_url
                    expected_url = str(selected.get("href") or "")
                    if current_url.rstrip("/") != expected_url.rstrip("/"):
                        # The site may be completing a client-side route transition.
                        # Keep polling within the shared 180-second budget.
                        if current_url.rstrip("/") == context.config.platforms[
                            context.config.runtime.platform
                        ].get("base_url", "").rstrip("/"):
                            time.sleep(0.5)
                            continue
                        if not platform.is_allowed_public_room_url(current_url):
                            result["room_inspection"] = {
                                "status": "stopped_on_non_public_or_restricted_route",
                                "url": current_url,
                                "chat_ui": None,
                            }
                            context.logger.warning(
                                "Stopped: navigation left the allowed public-room route"
                            )
                            break
                        # A valid room URL can differ due to canonical redirects.
                        if not platform.is_allowed_public_room_url(current_url):
                            time.sleep(0.5)
                            continue

                    chat = platform.inspect_chat_interface(context)
                    if not chat.get("chat_root_found") and not chat_toggle_attempted:
                        chat_toggle_attempted = True
                        if platform.open_public_chat_panel(context):
                            time.sleep(1.0)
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
                        break
            except WebDriverException as exc:
                context.logger.debug(
                    "Transient browser error during detection: %s", type(exc).__name__
                )

            time.sleep(0.5)

        if selected is None:
            result["room_inspection"] = {
                "status": "configured_room_not_found_within_180_seconds"
                if preferred else "skipped_no_preferred_room_configured",
                "configured_url": preferred or None,
                "chat_ui": None,
            }
            context.logger.warning(
                "Configured public room was not detected within the three-minute budget"
            )
        elif "room_inspection" not in result:
            result["room_inspection"] = {
                "status": "chat_ui_not_detected_within_180_seconds",
                "url": context.driver.current_url,
                "chat_ui": platform.inspect_chat_interface(context),
                "message_contents_read": False,
                "messages_sent": 0,
            }
            context.logger.warning(
                "Public room opened, but chat UI was not detected within the shared budget"
            )

        result["detection_budget_seconds"] = 180
        result["detection_elapsed_seconds"] = round(
            180.0 - max(0.0, deadline - time.monotonic()), 2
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
