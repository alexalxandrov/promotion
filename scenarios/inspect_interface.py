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
        self._wait_for_document(context, "landing page")
        result = platform.inspect_public_page(context)
        candidate_deadline = time.monotonic() + context.config.inspection.dynamic_wait
        candidates = []
        while time.monotonic() < candidate_deadline:
            candidates = platform.find_public_room_candidates(context)
            if candidates:
                break
            time.sleep(0.5)
        if not candidates:
            context.logger.warning(
                "No visible public room candidates appeared within the discovery budget"
            )
        result["public_room_candidates"] = candidates

        if context.diagnostics:
            context.diagnostics.capture_screenshot(context, "landing_page")

        preferred = str(context.config.inspection.preferred_room_url or "").strip()
        selected = next((item for item in candidates if item.get("href") == preferred), None)

        if preferred and selected:
            context.logger.info("Configured public room candidate matched: %s", preferred)
            platform.open_selected_public_room(context, selected)
            self._wait_for_document(context, "selected public room", timeout=10)
            current_url = context.driver.current_url

            if not platform.is_allowed_public_room_url(current_url):
                result["room_inspection"] = {
                    "status": "stopped_on_non_public_or_restricted_route",
                    "url": current_url,
                    "chat_ui": None,
                }
                context.logger.warning("Stopped: destination is not an allowed public-room URL")
            else:
                chat_deadline = time.monotonic() + 8
                while time.monotonic() < chat_deadline:
                    try:
                        chat_root_present = context.driver.execute_script(
                            "return Boolean(document.querySelector("
                            "'#chatContainer, #mls_chatconsole, .chat_resizable_wrp'));"
                        )
                    except WebDriverException:
                        chat_root_present = False
                    if chat_root_present:
                        break
                    time.sleep(0.25)
                chat = platform.inspect_chat_interface(context)
                self._print_chat_summary(chat)
                result["room_inspection"] = {
                    "status": "inspected",
                    "url": current_url,
                    "chat_ui": chat,
                    "message_contents_read": False,
                    "messages_sent": 0,
                }
                if context.diagnostics:
                    context.diagnostics.capture_screenshot(context, "selected_public_room_chat")
        elif preferred:
            result["room_inspection"] = {
                "status": "configured_room_not_found_in_visible_candidates",
                "configured_url": preferred,
                "chat_ui": None,
            }
            context.logger.warning(
                "Configured room URL was not among visible public candidates; no substitute selected"
            )
        else:
            result["room_inspection"] = {
                "status": "skipped_no_preferred_room_configured",
                "chat_ui": None,
            }
            context.logger.info("No preferred room configured; candidate discovery only")

        context.logger.info(
            "Inspection: title=%r url=%s links=%d controls=%d room_candidates=%d",
            result.get("title", ""),
            context.driver.current_url,
            len(result.get("links", [])),
            len(result.get("controls", [])),
            len(candidates),
        )
        context.logger.info(
            "Inspection result:\n%s",
            json.dumps(result, ensure_ascii=False, indent=2),
        )
        return result
