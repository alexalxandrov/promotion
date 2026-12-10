"""BongaCams public-page and chat-UI inspection adapter."""
from __future__ import annotations

import time
from urllib.parse import urlparse

from selenium.common.exceptions import TimeoutException, WebDriverException

from platforms.base import PlatformAdapter


class BongaCamsAdapter(PlatformAdapter):
    name = "bongacams"

    BLOCKED_PATH_SEGMENTS = {
        "login", "members", "join", "signup", "sign-up", "register",
        "private", "premium", "paid", "payment", "checkout", "purchase",
        "token", "contest", "support", "help", "terms", "privacy",
        "all-models", "models", "categories", "tags", "search",
    }

    def __init__(self) -> None:
        self.base_url = ""

    def initialize(self, context) -> None:
        platform_config = context.config.platforms[self.name]
        self.base_url = str(platform_config.get("base_url", "")).strip()
        parsed = urlparse(self.base_url)
        if parsed.scheme != "https" or parsed.hostname not in {
            "bongacams.com",
            "www.bongacams.com",
        }:
            raise ValueError("BongaCams base_url must be the official HTTPS domain")

        context.logger.info("Opening public landing page: %s", self.base_url)
        try:
            context.driver.get(self.base_url)
        except TimeoutException:
            context.logger.warning(
                "Navigation timed out; continuing with the DOM currently available"
            )

    @staticmethod
    def _attribute(element, name: str) -> str:
        try:
            return (element.get_attribute(name) or "").strip()
        except Exception:
            return ""

    @classmethod
    def is_allowed_public_room_url(cls, href: str) -> bool:
        try:
            parsed = urlparse(href)
            host = (parsed.hostname or "").lower()
            if parsed.scheme != "https":
                return False
            if host != "bongacams.com" and not host.endswith(".bongacams.com"):
                return False
            segments = [part.lower() for part in parsed.path.split("/") if part]
            if not segments:
                return False
            if any(part in cls.BLOCKED_PATH_SEGMENTS for part in segments):
                return False
            return True
        except Exception:
            return False

    @staticmethod
    def _action_metadata(element) -> dict:
        tag = (element.tag_name or "").lower()
        role = (element.get_attribute("role") or "").lower()
        kind = (element.get_attribute("type") or "").lower()
        text = (element.text or "").strip()
        aria = (element.get_attribute("aria-label") or "").strip()
        title = (element.get_attribute("title") or "").strip()
        value = (element.get_attribute("value") or "").strip()
        href = (element.get_attribute("href") or "").strip()
        label = " ".join(part for part in (aria, text, value, title) if part).strip()
        lowered = f"{label} {title}".lower()

        protected_terms = (
            "captcha", "recaptcha", "turnstile", "verify your age",
            "age verification", "date of birth", "over 18", "18+",
            "adult content",
        )
        ambiguous_continue = label.lower().strip() in {
            "continue", "continue to site", "enter", "enter site",
        }

        if any(term in lowered for term in protected_terms):
            action_type, handling = "protected_gate", "manual_only"
        elif ambiguous_continue:
            action_type, handling = "ambiguous_continue", "manual_review"
        elif href or tag == "a" or role == "link":
            action_type, handling = "navigation", "inspect_only"
        elif tag == "select":
            action_type, handling = "select_option", "inspect_only"
        elif tag == "textarea" or (
            tag == "input" and kind not in {"button", "submit"}
        ):
            action_type, handling = "text_or_form_input", "inspect_only"
        elif kind == "submit":
            action_type, handling = "form_submit", "inspect_only"
        elif tag == "button" or role == "button" or kind in {"button", "reset"}:
            action_type, handling = "button", "inspect_only"
        elif element.get_attribute("onclick"):
            action_type, handling = "javascript_click_target", "inspect_only"
        else:
            action_type, handling = "interactive_candidate", "inspect_only"

        try:
            visible = bool(element.is_displayed())
        except Exception:
            visible = False
        try:
            enabled = bool(element.is_enabled())
        except Exception:
            enabled = False

        return {
            "tag": tag,
            "role": role,
            "type": kind,
            "id": BongaCamsAdapter._attribute(element, "id")[:120],
            "name": BongaCamsAdapter._attribute(element, "name")[:120],
            "class": BongaCamsAdapter._attribute(element, "class")[:180],
            "aria_label": aria[:180],
            "title": title[:180],
            "text": text[:180],
            "value": value[:120],
            "href": href[:500],
            "visible": visible,
            "enabled": enabled,
            "action_type": action_type,
            "handling": handling,
            "outer_html": BongaCamsAdapter._attribute(element, "outerHTML")[:500],
        }

    def inspect_public_page(self, context) -> dict:
        limits = context.config.inspection
        driver = context.driver

        links = []
        for element in driver.find_elements(
            "css selector", "a[href]"
        )[: limits.max_links]:
            try:
                href = self._attribute(element, "href")
                label = (element.text or "").strip()
                links.append({
                    "text": label[:180],
                    "href": href[:500],
                    "visible": bool(element.is_displayed()),
                })
            except Exception as exc:
                context.logger.debug("Skipping stale link element: %s", exc)

        selector = (
            "button, input, select, textarea, "
            "[role='button'], [role='link'], [onclick], a[href]"
        )
        candidates = []
        for element in driver.find_elements(
            "css selector", selector
        )[: limits.max_controls]:
            try:
                candidates.append(self._action_metadata(element))
            except Exception as exc:
                context.logger.debug("Skipping stale action candidate: %s", exc)

        visible_actions = [item for item in candidates if item["visible"]]
        return {
            "platform": self.name,
            "url": driver.current_url,
            "title": driver.title,
            "links": links,
            "controls": candidates,
            "visible_action_candidates": visible_actions,
            "protected_or_ambiguous_gates": [
                item for item in visible_actions
                if item["handling"] in {"manual_only", "manual_review"}
            ],
            "note": (
                "The scenario may open one operator-selected public room card. "
                "It does not read chat messages, send messages, open private sessions, "
                "make purchases, or bypass age/CAPTCHA/authentication gates."
            ),
        }

    def find_public_room_candidates(self, context) -> list[dict]:
        """Find visible same-site anchors that look like media-backed room cards."""
        script = r"""
        const isVisible = (el) => {
          const rect = el.getBoundingClientRect();
          const style = getComputedStyle(el);
          return rect.width >= 110 && rect.height >= 90 &&
            style.display !== 'none' && style.visibility !== 'hidden' &&
            Number(style.opacity) !== 0;
        };

        return Array.from(document.querySelectorAll('a[href]')).map((a) => {
          let card = a;
          let node = a;
          let hasMedia = false;
          for (let depth = 0; node && depth < 5; depth += 1) {
            if (node.querySelector('img, video, picture, [style*="background-image"]')) {
              card = node;
              hasMedia = true;
              break;
            }
            node = node.parentElement;
          }

          const rect = card.getBoundingClientRect();
          const label = (
            a.getAttribute('aria-label') ||
            a.getAttribute('title') ||
            (a.innerText || '').replace(/\s+/g, ' ').trim()
          ).slice(0, 100);

          return {
            href: a.href,
            label: label,
            visible: hasMedia && isVisible(card) && isVisible(a),
            in_navigation: Boolean(a.closest('header, nav, footer, [role="navigation"]')),
            has_media: hasMedia,
            image_count: card.querySelectorAll('img, picture').length,
            video_count: card.querySelectorAll('video').length,
            width: Math.round(rect.width),
            height: Math.round(rect.height),
            card_class: String(card.className || '').slice(0, 240)
          };
        });
        """

        try:
            raw_candidates = context.driver.execute_script(script) or []
        except WebDriverException as exc:
            context.logger.warning(
                "Could not enumerate media-backed links: %s", type(exc).__name__
            )
            return []

        output = []
        seen = set()
        limit = context.config.inspection.max_room_candidates
        for item in raw_candidates:
            href = str(item.get("href") or "")
            if not item.get("visible") or item.get("in_navigation"):
                continue
            if not item.get("has_media") or not self.is_allowed_public_room_url(href):
                continue
            if href in seen:
                continue
            seen.add(href)
            output.append({
                "number": len(output) + 1,
                "label": str(item.get("label") or "Unnamed public room candidate")[:100],
                "href": href,
                "image_count": int(item.get("image_count") or 0),
                "video_count": int(item.get("video_count") or 0),
                "width": int(item.get("width") or 0),
                "height": int(item.get("height") or 0),
                "card_class": str(item.get("card_class") or "")[:240],
            })
            if len(output) >= limit:
                break

        context.logger.info("Detected %d visible public room candidates", len(output))
        return output

    def click_continue_interstitial(self, context) -> bool:
        """Click the site's explicit Continue entry control with a native WebDriver click."""
        selector = (
            "button, [role='button'], a, "
            "input[type='button'], input[type='submit']"
        )
        controls = context.driver.find_elements("css selector", selector)
        target = None
        matching_count = 0

        for element in controls:
            try:
                if not element.is_displayed() or not element.is_enabled():
                    continue
                label = (
                    element.text
                    or self._attribute(element, "aria-label")
                    or self._attribute(element, "title")
                    or self._attribute(element, "value")
                )
                normalized = " ".join(label.split()).strip().lower()
                if normalized in {"continue", "continue to site"}:
                    matching_count += 1
                    if target is None:
                        target = element
            except WebDriverException:
                continue

        if target is None:
            context.logger.info(
                "Site-entry Continue control not currently visible; matching controls=%s",
                matching_count,
            )
            return False

        try:
            label = (
                target.text
                or self._attribute(target, "aria-label")
                or self._attribute(target, "title")
                or self._attribute(target, "value")
            )
            tag = (target.tag_name or "").lower()
            class_name = self._attribute(target, "class")[:160]
            # WebDriver click generates the normal pointer/mouse interaction sequence.
            # Do not replace this with JavaScript element.click().
            target.click()
        except WebDriverException as exc:
            context.logger.warning(
                "Native site-entry Continue click failed: %s", type(exc).__name__
            )
            return False

        context.logger.info(
            "Dispatched native WebDriver click on site-entry Continue: "
            "label=%r tag=%s class=%r matches=%s",
            label, tag, class_name, matching_count,
        )

        # Verify whether the exact entry control was dismissed. Keep the result
        # diagnostic-only: a site may navigate asynchronously after the click.
        remaining_visible = None
        for _ in range(12):
            try:
                remaining_visible = context.driver.execute_script(
                    """
                    const visible = (el) => {
                      const r = el.getBoundingClientRect();
                      const s = getComputedStyle(el);
                      return r.width > 0 && r.height > 0 &&
                        s.display !== 'none' && s.visibility !== 'hidden' &&
                        Number(s.opacity) !== 0;
                    };
                    return Array.from(document.querySelectorAll(
                      'button, [role="button"], a, input[type="button"], input[type="submit"]'
                    )).filter((el) => {
                      if (!visible(el) || el.disabled) return false;
                      const label = (el.innerText || el.getAttribute('aria-label') ||
                        el.getAttribute('title') || el.value || '')
                        .replace(/\\s+/g, ' ').trim().toLowerCase();
                      return label === 'continue' || label === 'continue to site';
                    }).length;
                    """
                )
                if not remaining_visible:
                    context.logger.info(
                        "Site-entry Continue control is no longer visible after native click"
                    )
                    break
            except WebDriverException:
                # A navigation can temporarily invalidate the current document.
                remaining_visible = 0
                break
            time.sleep(0.5)

        if remaining_visible:
            context.logger.warning(
                "Native Continue click was dispatched, but the Continue control "
                "remained visible after 6 seconds"
            )
        return True

turn False

    def accept_cookie_consent(self, context) -> bool:
        """Accept only an explicitly identified cookie-consent control."""
        script = r"""
        const visible = (el) => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && s.display !== 'none' &&
            s.visibility !== 'hidden' && Number(s.opacity) !== 0;
        };
        const controls = Array.from(document.querySelectorAll(
          'button, [role="button"], input[type="button"], input[type="submit"]'
        ));
        for (const el of controls) {
          if (!visible(el) || el.disabled) continue;
          const label = (el.innerText || el.getAttribute('aria-label') || el.getAttribute('title') || el.value || '').replace(/\s+/g, ' ').trim().toLowerCase();
          const region = el.closest(
            '[id*="cookie" i], [class*="cookie" i], [id*="consent" i], ' +
            '[class*="consent" i], [data-testid*="cookie" i], [data-testid*="consent" i]'
          );
          if (!region) continue;
          const exactAccept = /^(accept|accept all|accept cookies|accept all cookies|allow cookies|agree to cookies)$/.test(label);
          if (exactAccept) {
            el.click();
            return {clicked: true, label, region: String(region.id || region.className || '').slice(0,180)};
          }
        }
        return {clicked: false};
        """;
        try:
            outcome = context.driver.execute_script(script) or {"clicked": False};
        except WebDriverException as exc:
            context.logger.debug("Cookie consent inspection failed: %s", type(exc).__name__);
            return False
        if outcome.get("clicked"):
            context.logger.info(
                "Accepted cookie consent control: label=%r region=%r",
                outcome.get("label"), outcome.get("region")
            )
            return True
        context.logger.info(
            "No unambiguous cookie-consent Accept control found; no generic Accept button was clicked"
        )
        return False

    def open_selected_public_room(self, context, candidate: dict) -> None:
        """Scroll to and click the already-discovered public room card."""
        href = str(candidate.get("href") or "")
        if not self.is_allowed_public_room_url(href):
            raise PermissionError("Selected link is not an allowed public room URL")

        context.logger.info(
            "Selected room #%s: %s — %s",
            candidate.get("number", "?"), candidate.get("label", "Unnamed"), href
        )
        script = r"""
        const wanted = arguments[0];
        const anchors = Array.from(document.querySelectorAll('a[href]'));
        const a = anchors.find(el => el.href === wanted);
        if (!a) return {found:false};
        let card = a;
        for (let node = a, depth = 0; node && depth < 5; node = node.parentElement, depth++) {
          if (node.querySelector('img, video, picture, [style*="background-image"]')) {
            card = node;
            break;
          }
        }
        card.scrollIntoView({behavior:'instant', block:'center', inline:'center'});
        card.style.outline = '4px solid #00e676';
        card.style.outlineOffset = '3px';
        a.style.outline = '2px solid #00e676';
        return {found:true, label:(a.innerText || a.getAttribute('aria-label') || '').trim().slice(0,100)};
        """;
        outcome = context.driver.execute_script(script, href) or {"found": False}
        if not outcome.get("found"):
            raise RuntimeError("Detected room card could not be located in the current DOM")
        context.logger.info(
            "Room card scrolled into view and highlighted: %s", outcome.get("label") or href
        )
        anchors = context.driver.find_elements("css selector", "a[href]")
        target = None
        for element in anchors:
            try:
                if (
                    element.is_displayed()
                    and element.is_enabled()
                    and element.get_attribute("href") == href
                ):
                    target = element
                    break
            except WebDriverException:
                continue
        if target is None:
            raise RuntimeError("Detected room anchor is not currently clickable")
        if context.diagnostics:
            context.diagnostics.capture_screenshot(context, "selected_room_card_before_click")
        target.click()
        context.logger.info("Public room card click dispatched; waiting for browser navigation")

    def open_public_chat_panel(self, context) -> bool:
        """Open only a clearly labelled public Chat panel; never Private Chat."""
        script = r"""
        const visible = (el) => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && s.display !== 'none' &&
            s.visibility !== 'hidden' && Number(s.opacity) !== 0;
        };
        const controls = Array.from(document.querySelectorAll(
          'button, [role="button"], a, [role="tab"]'
        ));
        for (const el of controls) {
          if (!visible(el) || el.disabled) continue;
          const label = [
            el.innerText || '', el.getAttribute('aria-label') || '',
            el.getAttribute('title') || ''
          ].join(' ').replace(/\\s+/g, ' ').trim().toLowerCase();
          if (!/^(chat|public chat|show chat|open chat)$/.test(label)) continue;
          if (/private|message|tip|token|send/.test(label)) continue;
          el.click();
          return {clicked:true, label};
        }
        return {clicked:false};
        """;
        try:
            outcome = context.driver.execute_script(script) or {"clicked": False}
        except WebDriverException as exc:
            context.logger.debug("Public chat panel toggle failed: %s", type(exc).__name__)
            return False
        if outcome.get("clicked"):
            context.logger.info("Clicked public chat panel control: %s", outcome.get("label"))
            return True
        return False

    def inspect_chat_interface(self, context) -> dict:
        """Inspect only the public chat panel structure; never read message text."""
        script = r"""
        const rootSelector = '#chatContainer, #mls_chatconsole, .chat_resizable_wrp';
        const roots = Array.from(document.querySelectorAll(rootSelector));
        const visible = (el) => {
          const rect = el.getBoundingClientRect();
          const style = getComputedStyle(el);
          return rect.width > 0 && rect.height > 0 &&
            style.display !== 'none' && style.visibility !== 'hidden' &&
            Number(style.opacity) !== 0;
        };
        const root = roots.find(visible);
        if (!root) {
          return {
            ready_state: document.readyState,
            chat_root_found: false,
            visible_chat_container_count: 0,
            chat_containers: [],
            visible_chat_composer_count: 0,
            chat_composers: [],
            visible_chat_control_count: 0,
            chat_controls: [],
            message_node_count: 0
          };
        }

        const containers = roots.filter(visible).slice(0, 10).map((el) => ({
          tag: el.tagName.toLowerCase(),
          id: String(el.id || '').slice(0, 100),
          class_name: String(el.className || '').slice(0, 220),
          role: el.getAttribute('role') || ''
        }));
        const fields = Array.from(root.querySelectorAll(
          'textarea, input:not([type="hidden"]):not([type="password"]), ' +
          '[contenteditable="true"], [role="textbox"]'
        )).filter(visible);
        const composers = fields.map((el) => ({
          tag: el.tagName.toLowerCase(),
          type: el.getAttribute('type') || '',
          role: el.getAttribute('role') || '',
          id: String(el.id || '').slice(0, 100),
          class_name: String(el.className || '').slice(0, 220),
          contenteditable: el.getAttribute('contenteditable') === 'true',
          placeholder_present: Boolean(el.getAttribute('placeholder')),
          enabled: !el.disabled
        }));
        const controls = Array.from(root.querySelectorAll(
          'button, a, [role="button"], [aria-label]'
        )).filter(visible).slice(0, 30).map((el) => ({
          tag: el.tagName.toLowerCase(),
          role: el.getAttribute('role') || '',
          class_name: String(el.className || '').slice(0, 220),
          id: String(el.id || '').slice(0, 100),
          enabled: !el.disabled
        }));
        return {
          ready_state: document.readyState,
          chat_root_found: true,
          visible_chat_container_count: containers.length,
          chat_containers: containers,
          visible_chat_composer_count: composers.length,
          chat_composers: composers,
          visible_chat_control_count: controls.length,
          chat_controls: controls,
          message_node_count: root.querySelectorAll(
            '[class*="message" i], [data-testid*="message" i]'
          ).length
        };
        """;

        try:
            raw = context.driver.execute_script(script) or {}
        except WebDriverException as exc:
            return {
                "available": False,
                "error_type": type(exc).__name__,
                "note": "Chat UI structure could not be inspected.",
            }

        return {
            "available": True,
            "ready_state": raw.get("ready_state"),
            "chat_root_found": bool(raw.get("chat_root_found")),
            "visible_chat_container_count": int(raw.get("visible_chat_container_count") or 0),
            "chat_containers": raw.get("chat_containers", []),
            "visible_chat_composer_count": int(raw.get("visible_chat_composer_count") or 0),
            "chat_composers": raw.get("chat_composers", []),
            "visible_chat_control_count": int(raw.get("visible_chat_control_count") or 0),
            "chat_controls": raw.get("chat_controls", []),
            "message_node_count": int(raw.get("message_node_count") or 0),
            "message_contents_read": False,
        }
