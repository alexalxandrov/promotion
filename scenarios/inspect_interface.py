"""Inspect public room cards and one operator-selected room."""
from __future__ import annotations

import json
import time

from selenium.common.exceptions import WebDriverException


class InspectInterfaceScenario:
    name = "inspect"

    @staticmethod
    def _wait_for_dom_to_settle(context, phase: str) -> None:
        driver = context.driver
        timeout = context.config.inspection.dynamic_wait
        stable_for = 1.8
        deadline = time.monotonic() + timeout
        previous_signature = None
        unchanged_since = time.monotonic()

        context.logger.info(
            "Waiting up to %s seconds for DOM to settle (%s)",
            timeout,
            phase,
        )

        while time.monotonic() < deadline:
            try:
                snapshot = driver.execute_script(
                    """
                    const body = document.body;
                    return {
                      ready: document.readyState,
                      text: body ? (body.innerText || '').length : 0,
                      links: document.querySelectorAll('a[href]').length,
                      controls: document.querySelectorAll(
                        'button, input, select, textarea, [role="button"], [onclick]'
                      ).length
                    };
                    """
                )
            except WebDriverException as exc:
                context.logger.debug("DOM polling not ready yet: %s", exc)
                time.sleep(0.5)
                continue

            if not snapshot:
                time.sleep(0.5)
                continue

            signature = (
                snapshot.get("ready"),
                snapshot.get("text"),
                snapshot.get("links"),
                snapshot.get("controls"),
            )
            now = time.monotonic()
            if signature != previous_signature:
                previous_signature = signature
                unchanged_since = now
            elif now - unchanged_since >= stable_for:
                context.logger.info(
                    "DOM stable: ready=%s text_chars=%s links=%s controls=%s",
                    snapshot.get("ready"),
                    snapshot.get("text"),
                    snapshot.get("links"),
                    snapshot.get("controls"),
                )
                return

            time.sleep(0.4)

        context.logger.warning(
            "DOM did not fully settle within %s seconds; inspecting current state",
            timeout,
        )

    @staticmethod
    def _manual_pause(message: str) -> bool:
        print("\n" + message)
        try:
            input("> ")
            return True
        except EOFError:
            print("Interactive terminal input is unavailable; skipping this step.")
            return False

    @staticmethod
    def _print_action_candidates(result: dict) -> None:
        candidates = result.get("visible_action_candidates", [])
        print("\n[VISIBLE ACTION CANDIDATES]")
        if not candidates:
            print("No visible buttons or clickable elements detected in the current DOM.")
            return

        for index, item in enumerate(candidates, start=1):
            label = (
                item.get("aria_label")
                or item.get("text")
                or item.get("value")
                or item.get("title")
                or item.get("tag")
            )
            print(
                f"{index:02d}. [{item.get('action_type')}] "
                f"{label!r} | enabled={item.get('enabled')} "
                f"| handling={item.get('handling')}"
            )

    @staticmethod
    def _choose_room(context, platform, candidates: list[dict]) -> dict | None:
        if not context.config.inspection.allow_single_room_open:
            print("\n[ROOM SELECTION] Disabled in config.")
            return None

        print("\n[PUBLIC ROOM CANDIDATES]")
        if not candidates:
            print("No media-backed public room links were detected.")
            manual = InspectInterfaceScenario._manual_pause(
                "Открой одну обычную публичную комнату вручную в Chromium. "
                "Не переходи в private/paid-разделы и не проходи проверки доступа. "
                "Затем нажми Enter — программа найдёт элементы публичного чата."
            )
            return {"manual_navigation": True} if manual else None

        for item in candidates:
            label = item.get("label") or "Unnamed public room candidate"
            print(
                f"{item['number']:02d}. {label[:80]} "
                f"| media={item['image_count'] + item['video_count']} "
                f"| {item['width']}x{item['height']} "
                f"| {item['href']}"
            )

        print(
            "\nВыбери номер одной публичной комнаты. "
            "M — открыть комнату вручную; Enter — пропустить."
        )
        try:
            answer = input("> ").strip()
        except EOFError:
            return None

        if not answer:
            return None
        if answer.lower() == "m":
            manual = InspectInterfaceScenario._manual_pause(
                "Открой одну публичную комнату вручную в Chromium. "
                "Не проходи возрастные/CAPTCHA/login/paid-проверки. "
                "После открытия нажми Enter."
            )
            return {"manual_navigation": True} if manual else None
        if not answer.isdigit():
            print("Invalid selection; skipping room navigation.")
            return None

        selected_index = int(answer)
        if selected_index < 1 or selected_index > len(candidates):
            print("Selection is outside the available room list.")
            return None

        selected = candidates[selected_index - 1]
        platform.open_selected_public_room(context, selected)
        return selected

    @staticmethod
    def _print_chat_summary(chat: dict) -> None:
        print("\n[CHAT UI INSPECTION]")
        if not chat.get("available"):
            print("Chat UI inspection failed:", chat.get("error_type", "unknown"))
            return

        print(
            "Visible chat containers:",
            chat.get("visible_chat_container_count", 0),
        )
        print(
            "Visible chat composer fields:",
            chat.get("visible_chat_composer_count", 0),
        )
        print(
            "Visible chat-related controls:",
            chat.get("visible_chat_control_count", 0),
        )
        print("Message contents read: no")

        for index, field in enumerate(chat.get("chat_composers", []), start=1):
            print(
                f"{index:02d}. tag={field.get('tag')} "
                f"type={field.get('type') or '-'} "
                f"role={field.get('role') or '-'} "
                f"enabled={field.get('enabled')}"
            )

    def execute(self, context, platform) -> dict:
        self._wait_for_dom_to_settle(context, "initial page load")

        before_manual_review = platform.inspect_public_page(context)
        self._print_action_candidates(before_manual_review)
        if context.diagnostics:
            context.diagnostics.capture_screenshot(
                context, "before_manual_review"
            )

        if context.config.runtime.manual_review_pause:
            self._manual_pause(
                "Проверь публичную страницу. Если появился обычный экран продолжения, "
                "выполни разрешённое действие вручную. Не проходи возрастные проверки, "
                "CAPTCHA, авторизацию или платные барьеры. После этого нажми Enter."
            )

        self._wait_for_dom_to_settle(context, "after landing-page review")
        result = platform.inspect_public_page(context)
        room_candidates = platform.find_public_room_candidates(context)
        result["public_room_candidates"] = room_candidates
        result["before_manual_review"] = {
            "title": before_manual_review.get("title", ""),
            "url": before_manual_review.get("url", ""),
            "visible_action_candidates": before_manual_review.get(
                "visible_action_candidates", []
            ),
        }

        if context.diagnostics:
            context.diagnostics.capture_screenshot(
                context, "after_manual_review"
            )

        selected = self._choose_room(context, platform, room_candidates)
        if selected:
            if not selected.get("manual_navigation"):
                result["selected_public_room"] = selected

            self._wait_for_dom_to_settle(context, "selected public room")
            current_url = context.driver.current_url
            if not platform.is_allowed_public_room_url(current_url):
                result["room_inspection"] = {
                    "status": "stopped_on_non_public_or_restricted_route",
                    "chat_ui": None,
                }
                context.logger.warning(
                    "Stopped room inspection because current route is not an allowed public-room URL"
                )
            else:
                chat_before = platform.inspect_chat_interface(context)
                self._print_chat_summary(chat_before)

                if (
                    chat_before.get("visible_chat_container_count", 0) == 0
                    or chat_before.get("visible_chat_composer_count", 0) == 0
                ):
                    self._manual_pause(
                        "Если публичный чат свёрнут, открой его вручную в Chromium. "
                        "Не вводи и не отправляй сообщения. Нажми Enter для повторного поиска."
                    )
                    self._wait_for_dom_to_settle(context, "after opening public chat UI")

                chat_after = platform.inspect_chat_interface(context)
                self._print_chat_summary(chat_after)
                result["room_inspection"] = {
                    "status": "inspected",
                    "url": current_url,
                    "chat_before_manual_open": chat_before,
                    "chat_ui": chat_after,
                    "message_contents_read": False,
                    "messages_sent": 0,
                }

                if context.diagnostics:
                    context.diagnostics.capture_screenshot(
                        context, "selected_public_room_chat"
                    )

        context.logger.info(
            "Inspection: title=%r links=%d controls=%d visible_actions=%d room_candidates=%d",
            result.get("title", ""),
            len(result.get("links", [])),
            len(result.get("controls", [])),
            len(result.get("visible_action_candidates", [])),
            len(room_candidates),
        )
        context.logger.info(
            "Inspection result:\n%s",
            json.dumps(result, ensure_ascii=False, indent=2),
        )
        return result
