"""Chaturbate public-page and public-room inspection adapter."""
from __future__ import annotations

import time
from urllib.parse import parse_qs, urlparse

from selenium.common.exceptions import TimeoutException, WebDriverException

from platforms.stripchat.adapter import StripchatAdapter


class ChaturbateAdapter(StripchatAdapter):
    """Reuse public-room inspection with strict Chaturbate host scoping."""

    name = "chaturbate"
    fresh_room_candidates_only = True

    def initialize(self, context) -> None:
        platform_config = context.config.platforms[self.name]
        self.primary_base_url = str(platform_config.get("base_url", "")).strip()
        parsed = urlparse(self.primary_base_url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not (host == "chaturbate.com" or host.endswith(".chaturbate.com")):
            raise ValueError("Chaturbate base_url must use HTTPS on chaturbate.com or its official subdomains")
        self.base_url = self.primary_base_url
        self.allowed_hosts = {"chaturbate.com", host}
        self.mirror_report = {"enabled": False, "reason": "Automatic third-party mirror discovery is disabled"}
        self.mirror_candidate_urls = [self.primary_base_url]
        self.attempted_mirror_hosts = {host}
        context.logger.info("[NAVIGATION] Opening configured official Chaturbate page: %s", self.base_url)
        try:
            context.driver.get(self.base_url)
            context.logger.info("[NAVIGATION] Chaturbate landing-page request dispatched: %s", self.base_url)
        except TimeoutException:
            context.logger.warning("[NAVIGATION] Chaturbate landing-page timeout; continuing with current DOM")


    def manual_gate_report(self, context) -> dict:
        """Detect Cloudflare challenges and leave their resolution to the operator."""
        try:
            parsed = urlparse(context.driver.current_url)
            query_keys = parse_qs(parsed.query)
            if any(key.startswith("__cf_chl") for key in query_keys):
                return {
                    "detected": True,
                    "reason": "cloudflare_challenge",
                    "marker": "Cloudflare challenge URL",
                    "captcha_frame_count": 0,
                    "password_field_count": 0,
                    "authentication_path": False,
                    "visible_gate_regions": 0,
                }
        except WebDriverException:
            return {
                "detected": True,
                "reason": "gate_inspection_unavailable",
                "detail": "WebDriverException",
            }
        return super().manual_gate_report(context)

    def open_selected_public_room(self, context, candidate: dict) -> None:
        """Click a room card and verify the browser reached that exact room.

        Chaturbate can present a Cloudflare interstitial at the room URL. Such
        pages are never retried through direct navigation or otherwise bypassed.
        """
        href = str(candidate.get("href") or "")
        if not self.is_allowed_public_room_url(href):
            raise PermissionError("Selected link is not an allowed public Chaturbate room URL")

        super().open_selected_public_room(context, candidate)
        configured_timeout = float(
            getattr(context.config.inspection, "room_load_timeout", 18.0)
        )
        deadline = time.monotonic() + min(8.0, max(3.0, configured_timeout / 2.0))

        while time.monotonic() < deadline:
            current_url = context.driver.current_url
            gate = self.manual_gate_report(context)
            if gate.get("detected"):
                context.logger.warning(
                    "[SAFETY] Chaturbate challenge/access gate appeared after room click; "
                    "stopping automated navigation on this page (%s)",
                    gate.get("reason"),
                )
                return

            if self.matches_preferred_room_url(current_url, href):
                context.logger.info(
                    "[NAVIGATION] Chaturbate room URL verified after card click: %s",
                    current_url.split("?", 1)[0],
                )
                return

            route = self.classify_public_route(current_url)
            if route not in {"landing", "public_room"}:
                raise PermissionError(
                    f"Chaturbate navigation stopped on a non-public route ({route})"
                )
            time.sleep(0.2)

        raise RuntimeError(
            "Chaturbate card click did not navigate to the selected room; "
            "direct-URL fallback is disabled"
        )

    def open_public_room_candidate(self, context, candidate: dict) -> str:
        """Open only a freshly discovered card; never fall back to driver.get()."""
        self.open_selected_public_room(context, candidate)
        return "card_click"

    def send_public_chat_message(self, context) -> dict:
        """Send only through Chaturbate public chat; never use private messaging."""
        message = self.chat_message_text
        if not message:
            return {"attempted": False, "sent": False, "status": "disabled"}
        if len(message) > 500:
            context.logger.warning(
                "[CHAT MESSAGE] Skipped: configured text exceeds 500 characters"
            )
            return {"attempted": False, "sent": False, "status": "message_too_long"}

        try:
            current_url = context.driver.current_url
            if self.classify_public_route(current_url) != "public_room":
                return {"attempted": False, "sent": False, "status": "not_a_public_room"}

            room_path = urlparse(current_url).path.rstrip("/") or "/"
            room_key = room_path.casefold()
            self.current_room_path = room_path
            attempts_for_room = self._chat_message_attempts_by_room.get(room_key, 0)
            if attempts_for_room >= self._max_chat_message_attempts_per_room:
                return {
                    "attempted": False,
                    "sent": False,
                    "status": "room_send_limit_reached",
                    "attempts_for_room": attempts_for_room,
                }

            gate = self.manual_gate_report(context)
            if gate.get("detected"):
                context.logger.warning(
                    "[CHAT MESSAGE] Skipped because a protective/access gate is present (%s)",
                    gate.get("reason"),
                )
                return {"attempted": False, "sent": False, "status": "protective_gate"}

            chat = self.inspect_chat_interface(context)
            if not chat.get("chat_root_found"):
                return {"attempted": False, "sent": False, "status": "public_chat_not_found"}
            if not chat.get("composer_enabled"):
                return {"attempted": False, "sent": False, "status": "composer_disabled"}

            # The public composer may be nested in form.chat-input-form or
            # rendered directly under the current room root (the latter is
            # present in the supplied run's DOM diagnostics).
            forms = context.driver.find_elements("css selector", "form.chat-input-form")
            composer_pairs = []
            for form in forms:
                if not form.is_displayed():
                    continue
                fields = form.find_elements(
                    "css selector",
                    'div.chat-input-field[contenteditable="true"], '
                    '[contenteditable="true"].chat-input-field',
                )
                send_controls = form.find_elements(
                    "css selector",
                    "button.SendButton.chat, button.SendButton, button[class~='SendButton']",
                )
                composer_pairs.extend((field, send_controls) for field in fields)

            if not composer_pairs:
                fields = context.driver.find_elements(
                    "css selector",
                    'div.chat-input-field[contenteditable="true"], '
                    '[contenteditable="true"].chat-input-field',
                )
                send_controls = context.driver.find_elements(
                    "css selector",
                    "button.SendButton.chat, button[class~='SendButton'].chat",
                )
                composer_pairs.extend((field, send_controls) for field in fields)

            for field, send_controls in composer_pairs:
                if not field.is_displayed() or not field.is_enabled():
                    continue

                existing_text = (
                    self._attribute(field, "textContent")
                    or self._attribute(field, "innerText")
                    or str(getattr(field, "text", "") or "")
                ).strip()
                if existing_text:
                    return {
                        "attempted": False,
                        "sent": False,
                        "status": "composer_not_empty",
                    }

                send_button = next(
                    (
                        item for item in send_controls
                        if item.is_displayed()
                        and "chat" in str(self._attribute(item, "class")).casefold()
                    ),
                    None,
                )
                if send_button is None:
                    continue

                if not self._reserve_public_chat_send_attempt(room_key):
                    return {
                        "attempted": False,
                        "sent": False,
                        "status": "room_send_limit_reached",
                        "attempts_for_room": self._chat_message_attempts_by_room.get(room_key, 0),
                    }

                field.click()
                field.send_keys(message)
                entered_text = (
                    self._attribute(field, "textContent")
                    or self._attribute(field, "innerText")
                    or str(getattr(field, "text", "") or "")
                )
                if entered_text.strip() != message:
                    context.logger.warning(
                        "[CHAT MESSAGE] Chaturbate composer did not retain the configured text"
                    )
                    return {
                        "attempted": True,
                        "sent": False,
                        "status": "composer_input_unverified",
                        "message_length": len(message),
                    }
                if not send_button.is_enabled():
                    return {
                        "attempted": True,
                        "sent": False,
                        "status": "send_control_disabled",
                        "message_length": len(message),
                    }

                send_button.click()
                clear_deadline = time.monotonic() + 2.0
                remaining_text = entered_text.strip()
                while time.monotonic() < clear_deadline:
                    remaining_text = (
                        self._attribute(field, "textContent")
                        or self._attribute(field, "innerText")
                        or str(getattr(field, "text", "") or "")
                    ).strip()
                    if not remaining_text:
                        break
                    time.sleep(0.1)

                confirmed = not remaining_text
                context.logger.info(
                    "[CHAT MESSAGE] Chaturbate public send attempted; "
                    "composer_cleared_after_click=%s",
                    confirmed,
                )
                return {
                    "attempted": True,
                    "sent": confirmed,
                    "status": "sent_confirmed" if confirmed else "send_clicked_unconfirmed",
                    "message_length": len(message),
                }

            return {
                "attempted": False,
                "sent": False,
                "status": "public_composer_or_send_control_not_found",
            }
        except WebDriverException as exc:
            context.logger.warning(
                "[CHAT MESSAGE] Chaturbate send attempt failed: %s",
                type(exc).__name__,
            )
            return {
                "attempted": True,
                "sent": False,
                "status": "webdriver_error",
                "error_type": type(exc).__name__,
                "message_length": len(message),
            }

    def adapt_preferred_room_url(self, value: str) -> str:
        """Accept only an explicitly configured Chaturbate public-room URL."""
        try:
            parsed = urlparse(value)
            host = (parsed.hostname or "").lower()
            if parsed.scheme == "https" and (host == "chaturbate.com" or host.endswith(".chaturbate.com")):
                return value
        except Exception:
            pass
        return ""
