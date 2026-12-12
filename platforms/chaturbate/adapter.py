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
    CHAT_RESTRICTION_PHRASE = "This room only allows members to chat if they have tokens."
    CHAT_DRAFT_PROBE_TEXT = "hiiii)"

    def __init__(
        self,
        page_keywords=None,
        continue_button_text: str | tuple[str, ...] | list[str] = "",
        chat_message_text: str = "",
        max_public_messages_per_room: int = 2,
        chat_message_templates: tuple[str, ...] | list[str] | None = None,
        message_intervals_seconds: tuple[float, ...] | list[float] | None = None,
    ) -> None:
        super().__init__(
            page_keywords=page_keywords,
            continue_button_text=continue_button_text,
            chat_message_text=chat_message_text,
            max_public_messages_per_room=max_public_messages_per_room,
            chat_message_templates=chat_message_templates,
            message_intervals_seconds=message_intervals_seconds,
        )
        self._draft_probe_completed = False
        self._send_attempt_used = False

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
        """Detect a visible Cloudflare/access interstitial, not a stale URL token.

        Cloudflare challenge query parameters can remain in the address after an
        ordinary refresh has already restored the room. The URL token alone is
        therefore not evidence that a challenge is still displayed.
        """
        return super().manual_gate_report(context)

    def room_chat_restriction_report(self, context) -> dict:
        """Detect the room's token-only chat notice without interacting with it."""
        script = r"""
        const phrase = 'this room only allows members to chat if they have tokens';
        const visible = (el) => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && s.display !== 'none' &&
            s.visibility !== 'hidden' && Number(s.opacity) !== 0;
        };
        const normalize = (value) => String(value || '')
          .replace(/\s+/g, ' ').trim().toLowerCase();
        const candidates = Array.from(document.querySelectorAll(
          '[role="alert"], [role="status"], [class*="notice" i], ' +
          '[class*="alert" i], [class*="restriction" i], ' +
          '[class*="chat" i], [data-testid*="chat" i]'
        ));
        const detected = candidates.some(el => visible(el) &&
          normalize(el.innerText || el.textContent).includes(phrase));
        return {detected};
        """;
        try:
            raw = context.driver.execute_script(script) or {}
        except WebDriverException as exc:
            return {
                "detected": False,
                "reason": "inspection_unavailable",
                "error_type": type(exc).__name__,
            }
        return {
            "detected": bool(raw.get("detected")),
            "reason": (
                "chat_restricted_tokens"
                if raw.get("detected")
                else "no_chat_restriction"
            ),
            "marker": self.CHAT_RESTRICTION_PHRASE if raw.get("detected") else None,
        }

    def type_public_chat_draft(self, context) -> dict:
        """Type one diagnostic draft in public chat; never click Send."""
        if self._draft_probe_completed:
            return {
                "attempted": False,
                "sent": False,
                "status": "draft_probe_already_completed",
            }

        if self.classify_public_route(context.driver.current_url) != "public_room":
            return {"attempted": False, "sent": False, "status": "not_a_public_room"}

        restriction = self.room_chat_restriction_report(context)
        if restriction.get("detected"):
            return {
                "attempted": False,
                "sent": False,
                "status": "chat_restricted_tokens",
            }

        chat = self.inspect_chat_interface(context)
        if not chat.get("chat_root_found"):
            return {"attempted": False, "sent": False, "status": "public_chat_not_found"}
        if not chat.get("composer_enabled"):
            return {"attempted": False, "sent": False, "status": "composer_disabled"}

        draft_text = self.chat_message_text or self.CHAT_DRAFT_PROBE_TEXT
        try:
            forms = context.driver.find_elements("css selector", "form.chat-input-form")
            fields = []
            for form in forms:
                if not form.is_displayed():
                    continue
                fields.extend(form.find_elements(
                    "css selector",
                    'div.chat-input-field[contenteditable="true"], '
                    '[contenteditable="true"].chat-input-field',
                ))

            if not fields:
                fields = context.driver.find_elements(
                    "css selector",
                    'div.chat-input-field[contenteditable="true"], '
                    '[contenteditable="true"].chat-input-field',
                )

            for field in fields:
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

                # Reserve the one input attempt before typing so a partial WebDriver
                # failure cannot cause a retry in a different room during this run.
                self._draft_probe_completed = True
                field.click()
                field.send_keys(draft_text)
                entered_text = (
                    self._attribute(field, "textContent")
                    or self._attribute(field, "innerText")
                    or str(getattr(field, "text", "") or "")
                ).strip()
                if entered_text != draft_text:
                    context.logger.warning(
                        "[CHAT DRAFT] Chaturbate composer did not retain the diagnostic text"
                    )
                    return {
                        "attempted": True,
                        "sent": False,
                        "status": "composer_input_unverified",
                        "message_length": len(draft_text),
                    }

                context.logger.info(
                    "[CHAT DRAFT] Chaturbate public composer accepted the diagnostic text; "
                    "Send was not clicked"
                )
                return {
                    "attempted": True,
                    "sent": False,
                    "status": "draft_typed",
                    "message_length": len(draft_text),
                }

            return {
                "attempted": False,
                "sent": False,
                "status": "public_composer_not_found",
            }
        except WebDriverException as exc:
            context.logger.warning(
                "[CHAT DRAFT] Chaturbate input test failed: %s",
                type(exc).__name__,
            )
            return {
                "attempted": True,
                "sent": False,
                "status": "webdriver_error",
                "error_type": type(exc).__name__,
                "message_length": len(draft_text),
            }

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
        """Send through the verified public composer using the shared bounded sender."""
        return super().send_public_chat_message(context)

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
