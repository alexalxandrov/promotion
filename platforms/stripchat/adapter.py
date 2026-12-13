"""Stripchat public-page and chat-UI inspection adapter."""
from __future__ import annotations

import json
import random
import time
from urllib.parse import unquote, urlparse

from selenium.common.exceptions import InvalidSessionIdException, StaleElementReferenceException, TimeoutException, WebDriverException

from platforms.base import PlatformAdapter


def _webdriver_error_detail(exc: WebDriverException) -> str:
    """Return a compact, single-line Selenium error summary for diagnostics."""
    message = getattr(exc, "msg", None) or str(exc)
    message = " ".join(str(message).split())
    if not message:
        return type(exc).__name__
    return f"{type(exc).__name__}: {message[:240]}"


class StripchatAdapter(PlatformAdapter):
    name = "stripchat"

    BLOCKED_PATH_SEGMENTS = {
        "login", "members", "join", "signup", "sign-up", "register",
        "private", "premium", "paid", "payment", "checkout", "purchase",
        "token", "contest", "support", "help", "terms", "privacy",
        "all-models", "models", "categories", "tags", "search",
    }

    def __init__(
        self,
        page_keywords: tuple[str, ...] | list[str] | None = None,
        continue_button_text: str | tuple[str, ...] | list[str] = "",
        chat_message_text: str = "",
        max_public_messages_per_room: int = 2,
        chat_message_templates: tuple[str, ...] | list[str] | None = None,
    ) -> None:
        self.base_url = ""
        self.primary_base_url = ""
        self.allowed_hosts: set[str] = set()
        self.mirror_report: dict = {}
        self.mirror_candidate_urls: list[str] = []
        self.attempted_mirror_hosts: set[str] = set()
        self.page_keywords = tuple(
            dict.fromkeys(
                str(keyword).strip().casefold()
                for keyword in (page_keywords or ())
                if str(keyword).strip()
            )
        )
        self.page_keyword_matches = 0
        raw_button_labels = (
            [continue_button_text]
            if isinstance(continue_button_text, str)
            else list(continue_button_text or ())
        )
        self.continue_button_texts = tuple(dict.fromkeys(
            " ".join(str(label or "").split())
            for label in raw_button_labels
            if str(label or "").strip()
        ))
        # Keep the legacy attribute for callers that inspect a single label.
        self.continue_button_text = (
            self.continue_button_texts[0] if self.continue_button_texts else ""
        )

        raw_messages = (
            (chat_message_text,)
            if chat_message_templates is None
            else (
                [chat_message_templates]
                if isinstance(chat_message_templates, str)
                else list(chat_message_templates)
            )
        )
        self.chat_message_templates = tuple(dict.fromkeys(
            " ".join(str(message or "").split())
            for message in raw_messages
            if str(message or "").strip()
        ))
        self.chat_message_text = (
            self.chat_message_templates[0] if self.chat_message_templates else ""
        )
        # Randomize once per worker so a two-message run uses two distinct
        # templates from the configured pool, without changing the send cap.
        self._chat_message_sequence = list(self.chat_message_templates)
        random.shuffle(self._chat_message_sequence)
        # Bound public-composer attempts independently for each room.
        self._chat_message_attempts_by_room: dict[str, int] = {}
        self._max_chat_message_attempts_per_room = max(
            0, int(max_public_messages_per_room)
        )
        # Run-wide count is used only for template rotation and diagnostics.
        self._send_attempt_count = 0
        self._messages_sent_count = 0
        self._send_attempt_used = False
        self._draft_probe_completed = False
        self._last_page_keyword_match: tuple[str, str] | None = None
        self.current_room_path: str | None = None

    def initialize(self, context) -> None:
        platform_config = context.config.platforms[self.name]
        self.primary_base_url = str(platform_config.get("base_url", "")).strip()
        parsed = urlparse(self.primary_base_url)
        host = (parsed.hostname or "").lower()
        if parsed.scheme != "https" or not (host == "stripchat.com" or host.endswith(".stripchat.com")):
            raise ValueError("Stripchat base_url must use HTTPS on stripchat.com or its official subdomains")
        self.base_url = self.primary_base_url
        self.allowed_hosts = {"stripchat.com", host}
        self.mirror_report = {"enabled": False, "reason": "Automatic third-party mirror discovery is disabled"}
        self.mirror_candidate_urls = [self.primary_base_url]
        self.attempted_mirror_hosts = {host}
        context.logger.info("[NAVIGATION] Opening configured official Stripchat page: %s", self.base_url)
        try:
            context.driver.get(self.base_url)
            context.logger.info("[NAVIGATION] Landing-page request dispatched: %s", self.base_url)
        except TimeoutException:
            context.logger.warning("[NAVIGATION] Page-load timeout; continuing with the DOM currently available")

    def adapt_preferred_room_url(self, value: str) -> str:
        """Keep the configured room path while moving it to the selected site host."""
        try:
            preferred = urlparse(value)
            selected = urlparse(self.base_url)
            if (
                preferred.scheme == "https"
                and ((preferred.hostname or "").lower() == "stripchat.com" or (preferred.hostname or "").lower().endswith(".stripchat.com"))
                and selected.hostname
            ):
                return preferred._replace(
                    scheme="https", netloc=selected.netloc
                ).geturl()
        except Exception:
            pass
        return value

    @staticmethod
    def _attribute(element, name: str):
        try:
            return (element.get_attribute(name) or "").strip()
        except Exception:
            return ""

    def is_allowed_public_site_url(self, href: str) -> bool:
        """Return whether an HTTPS URL belongs to the selected public site host."""
        try:
            parsed = urlparse(href)
            host = (parsed.hostname or "").lower()
            return parsed.scheme == "https" and any(
                host == allowed or host.endswith("." + allowed)
                for allowed in self.allowed_hosts
            )
        except Exception:
            return False

    def classify_public_route(self, href: str) -> str:
        """Classify the current URL without permitting off-site or restricted navigation."""
        try:
            parsed = urlparse(href)
            if parsed.scheme != "https":
                return "insecure_or_non_https"
            if not self.is_allowed_public_site_url(href):
                return "offsite"
            segments = [part.lower() for part in parsed.path.split("/") if part]
            if not segments:
                return "landing"
            if any(part in self.BLOCKED_PATH_SEGMENTS for part in segments):
                return "restricted_path"
            return "public_room"
        except Exception:
            return "unparseable"

    def is_allowed_public_landing_url(self, href: str) -> bool:
        return self.classify_public_route(href) == "landing"

    def is_allowed_public_room_url(self, href: str) -> bool:
        return self.classify_public_route(href) == "public_room"

    def matches_preferred_room_url(self, candidate_url: str, preferred_url: str) -> bool:
        """Match the configured room by path, allowing a site's regional subdomain."""
        if not (
            self.is_allowed_public_room_url(candidate_url)
            and self.is_allowed_public_room_url(preferred_url)
        ):
            return False
        candidate_path = "/" + "/".join(
            part for part in urlparse(candidate_url).path.split("/") if part
        )
        preferred_path = "/" + "/".join(
            part for part in urlparse(preferred_url).path.split("/") if part
        )
        return candidate_path.casefold() == preferred_path.casefold()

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
            "age verification", "date of birth", "over 18",
            "i am 18", "i\'m 18", "confirm age", "age confirmation",
        )
        if any(term in lowered for term in protected_terms):
            action_type, handling = "protected_gate", "manual_only"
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
            "id": StripchatAdapter._attribute(element, "id")[:120],
            "name": StripchatAdapter._attribute(element, "name")[:120],
            "class": StripchatAdapter._attribute(element, "class")[:180],
            "aria_label": aria[:180],
            "title": title[:180],
            "text": text[:180],
            "value": value[:120],
            "href": href[:500],
            "visible": visible,
            "enabled": enabled,
            "action_type": action_type,
            "handling": handling,
            "outer_html": StripchatAdapter._attribute(element, "outerHTML")[:500],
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
            "mirror_discovery": self.mirror_report,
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
                "It does not read chat messages. If CHAT_DRAFT_TEXT is configured, it may type "
                "one unsent draft into the visible public composer per program run. It never "
                "clicks Send and does not open private sessions, make purchases, or bypass "
                "age/CAPTCHA/authentication gates."
            ),
        }

    @staticmethod
    def _resolve_public_room_label(label: str, href: str) -> str:
        """Prefer a visible card name; fall back to the public room's URL slug."""
        value = " ".join(str(label or "").split())
        if value and not value.casefold().startswith("unnamed"):
            return value[:100]
        try:
            segments = [part for part in urlparse(href).path.split("/") if part]
            if segments:
                slug = unquote(segments[-1]).strip()
                if slug:
                    return slug[:100]
        except (TypeError, ValueError):
            pass
        return "Unnamed public room candidate"

    def find_public_room_candidates(
        self, context, preferred_url: str | None = None
    ) -> list[dict]:
        """Find visible public room cards and retain a preferred match beyond the display cap."""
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
          const cleanName = (value) => String(value || '')
            .replace(/\s+/g, ' ').trim();
          const genericName = /^(live|offline|online|chat|public chat|new|hd|4k|vr|unnamed|unnamed public room candidate)$/i;
          const usableName = (value) => {
            const candidate = String(value || '').split(/\r?\n/)
              .map(line => cleanName(line)).find(Boolean) || '';
            return candidate && !genericName.test(candidate) ? candidate.slice(0, 100) : '';
          };
          const nameSelector = [
            '[data-model-name]', '[data-username]', '[data-nickname]', '[data-name]',
            '[class*="nickname" i]', '[class*="username" i]',
            '[class*="model-name" i]', '[class*="modelName" i]',
            '[data-testid*="name" i]', '[data-testid*="nickname" i]',
            '[data-testid*="username" i]'
          ].join(',');
          const nameNodes = Array.from(card.querySelectorAll(nameSelector)).slice(0, 24);
          const nameElements = [a, card, ...nameNodes];
          let label = '';
          for (const el of nameElements) {
            for (const attr of [
              'data-model-name', 'data-username', 'data-nickname', 'data-name',
              'aria-label', 'title'
            ]) {
              label = usableName(el.getAttribute(attr));
              if (label) break;
            }
            if (label) break;
          }
          if (!label) {
            for (const el of nameNodes) {
              label = usableName(el.innerText || el.textContent || '');
              if (label) break;
            }
          }
          if (!label) {
            const textLines = String(card.innerText || '').split(/\r?\n/)
              .map(line => cleanName(line)).filter(Boolean);
            for (const line of textLines) {
              label = usableName(line);
              if (label) break;
            }
          }
          if (!label) label = usableName(a.innerText || '');
          if (!label) {
            try {
              const parts = new URL(a.href).pathname.split('/').filter(Boolean);
              label = usableName(decodeURIComponent(parts[parts.length - 1] || ''));
            } catch (_) {}
          }
          if (!label) label = 'Unnamed public room candidate';

          return {
            href: a.href,
            label: label,
            visible: hasMedia && isVisible(card) && isVisible(a),
            in_navigation: Boolean(a.closest('header, nav, footer, [role="navigation"]')),
            has_media: hasMedia,
            unlock_present: /\bunlock\b/i.test(String(card.innerText || '')),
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
                "[DISCOVERY] Could not enumerate public room cards: %s",
                type(exc).__name__,
            )
            return []

        output = []
        preferred_candidate = None
        seen = set()
        limit = int(context.config.inspection.max_room_candidates)
        discovered_number = 0

        for item in raw_candidates:
            href = str(item.get("href") or "")
            if not item.get("visible") or item.get("in_navigation"):
                continue
            if not item.get("has_media") or not self.is_allowed_public_room_url(href):
                continue
            if href in seen:
                continue
            seen.add(href)
            discovered_number += 1
            candidate = {
                "number": discovered_number,
                "label": self._resolve_public_room_label(str(item.get("label") or ""), href)[:100],
                "href": href,
                "image_count": int(item.get("image_count") or 0),
                "video_count": int(item.get("video_count") or 0),
                "unlock_present": bool(item.get("unlock_present")),
                "width": int(item.get("width") or 0),
                "height": int(item.get("height") or 0),
                "card_class": str(item.get("card_class") or "")[:240],
            }

            if (
                preferred_url
                and preferred_candidate is None
                and self.matches_preferred_room_url(href, preferred_url)
            ):
                preferred_candidate = candidate

            if len(output) < limit:
                output.append(candidate)

            if preferred_candidate is not None and len(output) >= limit:
                break

        if (
            preferred_candidate is not None
            and all(item["href"] != preferred_candidate["href"] for item in output)
        ):
            if output:
                output[-1] = preferred_candidate
            else:
                output.append(preferred_candidate)

        return output

    def scroll_public_room_listing(self, context) -> dict:
        """Advance the room-list scroll container to trigger lazy-loaded public cards."""
        script = r"""
        const scrollables = Array.from(document.querySelectorAll('body *')).filter((el) => {
          const style = getComputedStyle(el);
          const overflow = style.overflowY + ' ' + style.overflow;
          return /(auto|scroll)/.test(overflow) &&
            el.clientHeight > 160 &&
            el.scrollHeight > el.clientHeight + 80 &&
            el.querySelector('a[href]');
        });
        scrollables.sort((a, b) =>
          (b.scrollHeight - b.clientHeight) - (a.scrollHeight - a.clientHeight)
        );

        const target = scrollables[0] || document.scrollingElement ||
          document.documentElement;
        const before = target.scrollTop;
        const max = Math.max(0, target.scrollHeight - target.clientHeight);
        const step = Math.max(400, Math.floor(target.clientHeight * 0.75));
        target.scrollTop = Math.min(max, before + step);
        if (target === document.scrollingElement) {
          window.scrollTo(0, target.scrollTop);
        }
        const after = target.scrollTop;

        return {
          moved: after > before + 2,
          position: Math.round(after),
          maximum: Math.round(max),
          at_bottom: after >= max - 2,
          container: target === document.scrollingElement
            ? 'document'
            : target.tagName.toLowerCase() + '#' + (target.id || '') + '.' +
              String(target.className || '').slice(0, 80)
        };
        """;
        try:
            return context.driver.execute_script(script) or {
                "moved": False, "at_bottom": False
            }
        except WebDriverException as exc:
            context.logger.debug(
                "[SCROLL DEBUG] Public room-list scrolling failed: %s",
                type(exc).__name__,
            )
            return {"moved": False, "at_bottom": False, "error": type(exc).__name__}

    def _page_text(self, context) -> str:
        """Return the page title and visible body text for keyword matching."""
        state = context.driver.execute_script(
            """
            return {
              title: document.title || '',
              text: document.body ? (document.body.innerText || '') : ''
            };
            """
        ) or {}
        return " ".join((
            str(state.get("title") or ""),
            str(state.get("text") or ""),
        ))

    def manual_gate_report(self, context) -> dict:
        """Inspect visible verification dialogs/challenge nodes without reading chat text."""
        script = r"""
        const visible = (el) => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && s.display !== 'none' &&
            s.visibility !== 'hidden' && Number(s.opacity) !== 0;
        };
        const selectors = [
          '[role="dialog"]', '[aria-modal="true"]',
          '[id*="modal" i]', '[class*="modal" i]',
          '[id*="captcha" i]', '[class*="captcha" i]',
          '[id*="age" i]', '[class*="age" i]', '[data-testid*="age" i]',
          '[id*="verification" i]', '[class*="verification" i]',
          '[id*="challenge" i]', '[class*="challenge" i]',
          'iframe[src*="captcha" i]', 'iframe[src*="turnstile" i]'
        ].join(',');
        const nodes = Array.from(new Set(document.querySelectorAll(selectors)))
          .filter(visible).slice(0, 40);
        const headings = Array.from(document.querySelectorAll(
          'h1, h2, h3, [role="heading"]'
        )).filter(visible).slice(0, 20).map(el =>
          String(el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 220)
        );
        const controls = Array.from(document.querySelectorAll(
          'button, [role="button"], input[type="submit"], input[type="button"], a'
        )).filter(visible).slice(0, 80).map(el => [
          el.innerText || '', el.getAttribute('aria-label') || '',
          el.getAttribute('title') || '', el.value || ''
        ].join(' ').replace(/\s+/g, ' ').trim().slice(0, 220));
        return JSON.stringify({
          title: document.title || '',
          password_field_count: Array.from(document.querySelectorAll('input[type="password"]')).filter(visible).length,
          captcha_frame_count: Array.from(document.querySelectorAll(
            'iframe[src*="captcha" i], iframe[src*="turnstile" i], ' +
            '[data-sitekey], [id*="captcha" i], [class*="captcha" i]'
          )).filter(visible).length,
          headings,
          controls,
          regions: nodes.map(el => ({
            id: String(el.id || '').slice(0, 100),
            class_name: String(el.className || '').slice(0, 180),
            role: el.getAttribute('role') || '',
            aria_modal: el.getAttribute('aria-modal') || '',
            text: String(el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 700),
            src: String(el.getAttribute('src') || '').slice(0, 300)
          }))
        });
        """;
        try:
            raw_result = context.driver.execute_script(script)
            if isinstance(raw_result, str):
                try:
                    raw = json.loads(raw_result)
                except (TypeError, ValueError):
                    return {
                        "detected": True,
                        "confirmed": False,
                        "reason": "gate_inspection_unavailable",
                        "detail": "invalid_json_snapshot",
                    }
            else:
                raw = raw_result

            if not isinstance(raw, dict):
                return {
                    "detected": True,
                    "confirmed": False,
                    "reason": "gate_inspection_unavailable",
                    "detail": f"unexpected_snapshot_type:{type(raw).__name__}",
                }
        except InvalidSessionIdException as exc:
            return {
                "detected": True,
                "confirmed": False,
                "reason": "webdriver_session_lost",
                "detail": _webdriver_error_detail(exc),
            }
        except WebDriverException as exc:
            return {
                "detected": True,
                "confirmed": False,
                "reason": "gate_inspection_unavailable",
                "detail": _webdriver_error_detail(exc),
            }

        current_path = ""
        try:
            current_path = urlparse(context.driver.current_url).path.casefold()
        except Exception:
            pass
        auth_path = any(part in {"login", "log-in", "signin", "sign-in", "auth", "authenticate"} for part in current_path.split("/"))
        password_fields = int(raw.get("password_field_count") or 0)
        markers = (
            "captcha", "recaptcha", "turnstile", "cloudflare",
            "just a moment", "checking your browser", "verify you are human",
            "verify your age", "age verification", "date of birth", "access denied",
            "forbidden", "login required", "sign in to continue",
            "authentication required", "are you 18", "confirm your age",
            "age check", "i am 18", "i'm 18",
        )
        title = str(raw.get("title") or "").casefold()
        region_text = " ".join(
            str(item.get("text") or "")
            for item in raw.get("regions", [])
        ).casefold()
        heading_text = " ".join(
            str(item or "") for item in (raw.get("headings") or [])
        ).casefold()
        # Buttons and links are ordinary site UI and often contain generic words
        # that also occur in access-error copy. Do not classify a page from their
        # labels alone; require evidence in the title, headings, or gate regions.
        combined = title + " " + region_text + " " + heading_text
        marker = next((item for item in markers if item != "forbidden" and item in combined), None)

        # "Forbidden" is especially ambiguous when found in arbitrary UI copy.
        # Accept it only as an explicit page title/heading or in a gate region.
        explicit_forbidden = {
            "forbidden",
            "403 forbidden",
            "403 - forbidden",
            "access forbidden",
        }
        forbidden_evidence = (
            title.strip() in explicit_forbidden
            or any(
                str(item or "").strip().casefold() in explicit_forbidden
                for item in (raw.get("headings") or [])
            )
            or any(
                str(item.get("text") or "").strip().casefold() in explicit_forbidden
                or "403 forbidden" in str(item.get("text") or "").casefold()
                or "access forbidden" in str(item.get("text") or "").casefold()
                for item in raw.get("regions", [])
            )
        )
        if marker is None and forbidden_evidence:
            marker = "forbidden"

        marker_source = None
        if marker:
            if marker in title:
                marker_source = "title"
            elif marker in region_text:
                marker_source = "gate_region"
            elif marker in heading_text or (marker == "forbidden" and forbidden_evidence):
                marker_source = "heading"
        captcha_frames = int(raw.get("captcha_frame_count") or 0)
        detected = bool(captcha_frames or marker or auth_path or password_fields)
        cloudflare_markers = {
            "cloudflare", "just a moment", "checking your browser",
            "verify you are human",
        }
        reason = "captcha_element" if captcha_frames else (
            "authentication_page" if auth_path or password_fields else (
                "cloudflare_challenge" if marker in cloudflare_markers else (
                    "verification_phrase" if marker else "no_visible_gate"
                )
            )
        )
        return {
            "detected": detected,
            "confirmed": True,
            "reason": reason,
            "marker": marker,
            "marker_source": marker_source,
            "captcha_frame_count": captcha_frames,
            "password_field_count": password_fields,
            "authentication_path": auth_path,
            "visible_gate_regions": len(raw.get("regions") or []),
        }

    def transient_page_error_report(self, context) -> dict:
        """Detect a top-level transient error without inspecting public-chat messages."""
        script = r"""
        const visible = (el) => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && s.display !== 'none' &&
            s.visibility !== 'hidden' && Number(s.opacity) !== 0;
        };
        const isChatRelated = (el) => Boolean(el.closest(
          '[id*="chat" i], [class*="chat" i], [data-testid*="chat" i], ' +
          '[id*="message" i], [class*="message" i], [data-testid*="message" i]'
        ));
        const candidates = Array.from(document.querySelectorAll(
          'h1, h2, h3, [role="alert"], [data-testid*="error" i], [class*="error" i]'
        )).filter(el => visible(el) && !isChatRelated(el)).slice(0, 30);
        const texts = candidates.map(el =>
          String(el.innerText || el.textContent || '').replace(/\s+/g, ' ').trim().slice(0, 300)
        ).filter(Boolean);
        return { title: document.title || '', texts };
        """;
        try:
            raw = context.driver.execute_script(script) or {}
        except WebDriverException as exc:
            return {
                "detected": False,
                "reason": "inspection_unavailable",
                "detail": type(exc).__name__,
            }

        candidates = [str(raw.get("title") or "")] + [
            str(item or "") for item in raw.get("texts", [])
        ]
        normalized = " ".join(" ".join(item.split()) for item in candidates).casefold()
        markers = (
            "something went wrong",
            "something has gone wrong",
            "unexpected error",
            "we hit a snag",
        )
        marker = next((item for item in markers if item in normalized), None)
        return {
            "detected": marker is not None,
            "reason": "transient_page_error" if marker else "no_transient_page_error",
            "marker": marker,
        }

    def has_manual_gate(self, context) -> bool:
        """Return True only for a visible protective/access gate or failed inspection."""
        return bool(self.manual_gate_report(context).get("detected"))

    def switch_to_next_mirror_for_chat_retry(self, context) -> bool:
        """Mirror rotation is intentionally disabled for this adapter."""
        return False

    def _switch_to_next_mirror(self, context, matched_keyword: str) -> bool:
        """Never route around regional, network, or platform access restrictions."""
        context.logger.info("[MIRROR] Automatic mirror switching is disabled; no alternate host will be tried")
        return False

    def handle_page_keyword_match(self, context) -> bool:
        """Page keywords do not trigger alternate-host navigation."""
        return False

    def click_continue_interstitial(self, context) -> bool:
        """Click only one of the exact configured labels, never a protective gate."""
        expected = {label.casefold() for label in self.continue_button_texts}
        if not expected:
            context.logger.info("[NAVIGATION] CONTINUE_BUTTON_TEXTS is empty; Continue auto-click is disabled")
            return False
        gate = self.manual_gate_report(context)
        if gate.get("detected"):
            context.logger.warning(
                "[SAFETY] A protective/access gate was detected (%s, marker=%r); Continue remains manual",
                gate.get("reason"), gate.get("marker"),
            )
            return False
        selector = "button, [role='button'], a, input[type='button'], input[type='submit']"
        try:
            elements = context.driver.find_elements("css selector", selector)
        except WebDriverException as exc:
            context.logger.warning("[NAVIGATION] Could not inspect configured Continue control: %s", type(exc).__name__)
            return False
        for element in elements:
            try:
                if not element.is_displayed() or not element.is_enabled():
                    continue
                label_parts = (
                    getattr(element, "text", ""),
                    element.get_attribute("aria-label"),
                    element.get_attribute("title"),
                    element.get_attribute("value"),
                )
                labels = [
                    " ".join(str(part or "").split())
                    for part in label_parts if str(part or "").strip()
                ]
                label = next((item for item in labels if item.casefold() in expected), "")
                if not label:
                    continue
                element.click()
                context.logger.info(
                    "[NAVIGATION] Clicked exact configured control: label=%r tag=%s",
                    label, getattr(element, "tag_name", "unknown"),
                )
                return True
            except StaleElementReferenceException:
                continue
            except WebDriverException as exc:
                context.logger.warning("[NAVIGATION] Configured control click failed: %s", type(exc).__name__)
                return False
        context.logger.info(
            "[NAVIGATION] No visible, enabled control matched CONTINUE_BUTTON_TEXTS=%r",
            self.continue_button_texts,
        )
        return False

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
        """Re-find and click a public room link atomically in the current DOM."""
        href = str(candidate.get("href") or "")
        if not self.is_allowed_public_room_url(href):
            raise PermissionError("Selected link is not an allowed public room URL")
        self.current_room_path = urlparse(href).path or "/"
        context.logger.info(
            "[NAVIGATION] Re-resolving public room card immediately before click: %s",
            href,
        )
        script = r"""
        const wanted = arguments[0];
        const visible = (el) => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && s.display !== 'none' &&
            s.visibility !== 'hidden' && Number(s.opacity) !== 0;
        };
        const a = Array.from(document.querySelectorAll('a[href]'))
          .find(el => el.href === wanted && visible(el) && !el.closest('header,nav,footer,[role="navigation"]'));
        if (!a) return {clicked:false, reason:'anchor_not_found'};
        let card = a;
        for (let node = a, depth = 0; node && depth < 5; node = node.parentElement, depth++) {
          if (node.querySelector('img,video,picture,[style*="background-image"]')) {
            card = node;
            break;
          }
        }
        card.scrollIntoView({behavior:'instant', block:'center', inline:'center'});
        card.style.outline = '3px solid #00e676';
        const label = (a.innerText || a.getAttribute('aria-label') || '').trim().slice(0,100);
        // Click in the same JS task as the fresh DOM lookup. No WebElement is
        // retained across layout changes, eliminating stale-element races.
        a.click();
        return {clicked:true, label, href:a.href};
        """;
        try:
            outcome = context.driver.execute_script(script, href) or {"clicked": False}
        except WebDriverException as exc:
            context.logger.warning(
                "[NAVIGATION] Atomic public-room click failed: %s",
                type(exc).__name__,
            )
            raise
        if not outcome.get("clicked"):
            raise RuntimeError(
                "Fresh public room anchor could not be clicked: "
                + str(outcome.get("reason") or "unknown")
            )
        context.logger.info(
            "[NAVIGATION] Public room link clicked from fresh DOM: %s label=%r",
            outcome.get("href") or href,
            outcome.get("label") or "unnamed",
        )
        if context.diagnostics:
            context.diagnostics.capture_screenshot(
                context, "selected_room_card_after_click"
            )

    def open_public_landing(self, context) -> None:
        """Return to the configured official public listing without relying on history."""
        landing_url = str(self.base_url or "").strip()
        if not self.is_allowed_public_landing_url(landing_url):
            raise PermissionError("Configured listing URL is not an allowed official landing URL")

        context.logger.info(
            "[NAVIGATION] Reopening configured official public listing: %s",
            landing_url,
        )
        try:
            context.driver.get(landing_url)
        except TimeoutException:
            context.logger.warning(
                "[NAVIGATION] Listing page-load timeout; continuing with the current DOM"
            )

    def open_public_room_candidate(self, context, candidate: dict) -> str:
        """Open a known public candidate, falling back to its validated official URL."""
        href = str(candidate.get("href") or "")
        if not self.is_allowed_public_room_url(href):
            raise PermissionError("Selected candidate is not an allowed public room URL")
        try:
            self.open_selected_public_room(context, candidate)
            return "card_click"
        except (WebDriverException, RuntimeError) as exc:
            context.logger.warning(
                "[NAVIGATION] Card click failed (%s); retrying the same public room "
                "through its validated official URL",
                type(exc).__name__,
            )
            self.open_configured_public_room(context, href)
            return "direct_navigation"

    def open_configured_public_room(self, context, href: str) -> None:
        """Open the operator-configured public room URL when its card is not listed."""
        if not self.is_allowed_public_room_url(href):
            raise PermissionError("Configured URL is not an allowed public room URL")
        context.logger.warning(
            "[NAVIGATION] Configured room card was not found; opening the configured public URL directly: %s",
            href,
        )
        try:
            context.driver.get(href)
        except TimeoutException:
            context.logger.warning(
                "[NAVIGATION] Room page-load timeout; continuing with the current DOM"
            )
        context.logger.info(
            "[NAVIGATION] Direct public-room request dispatched: requested=%s current=%s",
            href, context.driver.current_url,
        )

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
        const accepted = /^(chat|public chat|show chat|open chat|toggle chat|expand chat|chat \d+|chat \(\d+\))$/;
        for (const el of controls) {
          if (!visible(el) || el.disabled) continue;
          const labels = [
            el.innerText || '',
            el.getAttribute('aria-label') || '',
            el.getAttribute('title') || ''
          ].map(value => String(value).replace(/\s+/g, ' ').trim().toLowerCase())
           .filter(Boolean);
          const label = labels.find(value => accepted.test(value));
          if (!label) continue;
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

    def inspect_room_unlock(self, context) -> dict:
        """Detect a visible Unlock offer without clicking or reading chat contents."""
        script = r"""
        const visible = (el) => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && s.display !== 'none' &&
            s.visibility !== 'hidden' && Number(s.opacity) !== 0;
        };
        const controls = Array.from(document.querySelectorAll(
          'button, [role="button"], a, [class*="unlock" i]'
        ));
        const found = controls.find((el) => {
          // An Unlock control inside the public composer can mean that
          // sending requires tokens. Detect it, but never click it.
          if (!visible(el) || el.closest(
            'header, nav, footer, [role="navigation"]'
          )) return false;
          const label = [
            el.innerText || '', el.getAttribute('aria-label') || '',
            el.getAttribute('title') || ''
          ].join(' ').replace(/\s+/g, ' ').trim();
          return /^unlock(?:\b.*)?$/i.test(label);
        });
        return {
          unlock_visible: Boolean(found),
          label: found ? String(found.innerText || found.getAttribute('aria-label') || found.getAttribute('title') || '').replace(/\s+/g, ' ').trim().slice(0, 100) : ''
        };
        """;
        try:
            raw = context.driver.execute_script(script) or {}
        except InvalidSessionIdException:
            raise
        except WebDriverException as exc:
            return {
                "available": False,
                "unlock_visible": False,
                "error_type": type(exc).__name__,
            }
        return {
            "available": True,
            "unlock_visible": bool(raw.get("unlock_visible")),
            "label": str(raw.get("label") or "")[:100],
        }

    def activate_public_video_control(self, context) -> dict:
        """Use a native WebDriver click on the verified public-player Play/Live target."""
        script = r"""
        const visible = (el) => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && s.display !== 'none' &&
            s.visibility !== 'hidden' && Number(s.opacity) !== 0;
        };
        const excludedChat = [
          '.model-chat-container', '.model-chat-public',
          '#ChatTabContainer', '[data-testid="chat-tab-container"]',
          '[data-testid="chat-panel"]', '[role="log"]'
        ].join(',');
        const roots = new Set();
        const rootSelector = [
          '[class*="player" i]', '[id*="player" i]',
          '[data-testid*="player" i]', '[class*="video" i]',
          '[data-testid*="video" i]'
        ].join(',');
        for (const root of Array.from(document.querySelectorAll(rootSelector)).slice(0, 80)) {
          const r = root.getBoundingClientRect();
          const containsVideo = root.matches('video') || Boolean(root.querySelector('video'));
          if (containsVideo && visible(root) && r.width >= 120 && r.height >= 80 &&
              !root.closest(excludedChat)) {
            roots.add(root);
          }
        }
        const accepted = /^(play|play video|resume|resume video|watch live|view live|live)$/i;
        const labelsFor = (el) => Array.from(new Set([
          el.innerText || '', el.textContent || '',
          el.getAttribute('aria-label') || '', el.getAttribute('title') || ''
        ].map(value => String(value).replace(/\s+/g, ' ').trim()).filter(Boolean)));

        // The exact Stripchat toggle layer is accepted only inside a visible
        // player root that owns a video element. Return the DOM node to Python:
        // Selenium's native click dispatches real pointer input events, whereas
        // HTMLElement.click() creates a synthetic event that some players ignore.
        const liveOverlaySelector = '.player-controls-layers__layer--toggle';
        const overlayElements = new Set();
        let visibleLiveOverlayCount = 0;
        let unlabeledLiveOverlayCount = 0;
        for (const root of roots) {
          if (root.matches(liveOverlaySelector)) overlayElements.add(root);
          for (const el of root.querySelectorAll(liveOverlaySelector)) {
            overlayElements.add(el);
          }
        }
        for (const el of overlayElements) {
          if (!visible(el) || el.getAttribute('aria-disabled') === 'true') continue;
          visibleLiveOverlayCount += 1;
          const label = labelsFor(el).find(value => accepted.test(value));
          if (!label) unlabeledLiveOverlayCount += 1;
          if (getComputedStyle(el).pointerEvents === 'none') continue;
          return {
            candidate: el,
            label: label || 'Stripchat toggle overlay',
            control_kind: label ? 'live_overlay' : 'stripchat_toggle_overlay',
            player_root_count: roots.size,
            live_overlay_count: visibleLiveOverlayCount
          };
        }

        // Keep the semantic fallback, also returning the node for a native click.
        for (const root of roots) {
          const controls = Array.from(root.querySelectorAll('button, [role="button"]'));
          for (const el of controls) {
            if (!visible(el) || el.disabled || el.getAttribute('aria-disabled') === 'true') continue;
            const label = labelsFor(el).find(value => accepted.test(value));
            if (!label) continue;
            return {
              candidate: el,
              label: label,
              control_kind: 'semantic_control',
              player_root_count: roots.size,
              live_overlay_count: visibleLiveOverlayCount
            };
          }
        }
        return {
          candidate: null,
          reason: roots.size
            ? (unlabeledLiveOverlayCount ? 'live_overlay_without_explicit_label' : 'play_or_live_control_not_found')
            : 'player_container_not_found',
          player_root_count: roots.size,
          live_overlay_count: visibleLiveOverlayCount
        };
        """;
        try:
            raw = context.driver.execute_script(script) or {}
            candidate = raw.get("candidate")
            if candidate is None:
                return {
                    "clicked": False,
                    "status": str(raw.get("reason") or "control_not_found"),
                    "player_root_count": int(raw.get("player_root_count") or 0),
                    "live_overlay_count": int(raw.get("live_overlay_count") or 0),
                }
            if not candidate.is_displayed():
                return {
                    "clicked": False,
                    "status": "candidate_not_visible",
                    "player_root_count": int(raw.get("player_root_count") or 0),
                    "live_overlay_count": int(raw.get("live_overlay_count") or 0),
                }
            candidate.click()
            return {
                "clicked": True,
                "label": str(raw.get("label") or "")[:80],
                "control_kind": str(raw.get("control_kind") or "")[:40],
                "player_root_count": int(raw.get("player_root_count") or 0),
                "live_overlay_count": int(raw.get("live_overlay_count") or 0),
                "status": "clicked",
                "click_method": "webdriver_native",
            }
        except InvalidSessionIdException:
            raise
        except WebDriverException as exc:
            return {
                "clicked": False,
                "status": "webdriver_click_error",
                "error_type": type(exc).__name__,
                "player_root_count": int((raw or {}).get("player_root_count") or 0)
                    if "raw" in locals() else 0,
                "live_overlay_count": int((raw or {}).get("live_overlay_count") or 0)
                    if "raw" in locals() else 0,
            }

    def inspect_video_player(self, context) -> dict:
        """Inspect visible/decoded video state without collecting media URLs or content."""
        script = r"""
        const videos = Array.from(document.querySelectorAll('video'));
        const details = videos.slice(0, 10).map((video) => {
          const rect = video.getBoundingClientRect();
          const style = getComputedStyle(video);
          const visible = rect.width > 0 && rect.height > 0 &&
            style.display !== 'none' && style.visibility !== 'hidden' &&
            Number(style.opacity) !== 0;
          const readyState = Number(video.readyState || 0);
          const width = Number(video.videoWidth || 0);
          const height = Number(video.videoHeight || 0);
          const hasDecodedFrame = readyState >= 2 && width > 0 && height > 0;
          return {
            visible,
            ready_state: readyState,
            network_state: Number(video.networkState || 0),
            width,
            height,
            paused: Boolean(video.paused),
            current_time: Number.isFinite(video.currentTime)
              ? Math.round(video.currentTime * 10) / 10 : 0,
            current_source_present: Boolean(video.currentSrc || video.src),
            muted: Boolean(video.muted),
            autoplay: Boolean(video.autoplay),
            css_display: String(style.display || ''),
            css_visibility: String(style.visibility || ''),
            css_opacity: String(style.opacity || ''),
            rect_width: Math.round(rect.width),
            rect_height: Math.round(rect.height),
            parent_class: String(video.parentElement && video.parentElement.className || '').slice(0, 140),
            error_code: video.error ? Number(video.error.code || 0) : 0,
            has_decoded_frame: hasDecodedFrame,
            playable: visible && hasDecodedFrame
          };
        });
        return {
          video_element_count: videos.length,
          visible_video_count: details.filter(item => item.visible).length,
          decoded_video_count: details.filter(item => item.has_decoded_frame).length,
          ready_video_count: details.filter(item => item.playable).length,
          playable_video_found: details.some(item => item.playable),
          videos: details
        };
        """;
        try:
            raw = context.driver.execute_script(script) or {}
        except InvalidSessionIdException:
            raise
        except WebDriverException as exc:
            return {
                "available": False,
                "playable_video_found": False,
                "error_type": type(exc).__name__,
                "videos": [],
            }
        return {
            "available": True,
            "video_element_count": int(raw.get("video_element_count") or 0),
            "visible_video_count": int(raw.get("visible_video_count") or 0),
            "decoded_video_count": int(raw.get("decoded_video_count") or 0),
            "ready_video_count": int(raw.get("ready_video_count") or 0),
            "playable_video_found": bool(raw.get("playable_video_found")),
            "videos": raw.get("videos", []),
        }

    @staticmethod
    def _room_key_for_url(room_url: str) -> str:
        """Use the normalized public-room path as its stable per-platform key."""
        parsed = urlparse(str(room_url or ""))
        return (parsed.path.rstrip("/") or "/").casefold()

    def _reserve_public_chat_send_attempt(self, room_key: str) -> bool:
        """Reserve one public-chat attempt within this room's independent limit."""
        attempts = self._chat_message_attempts_by_room.get(room_key, 0)
        if attempts >= self._max_chat_message_attempts_per_room:
            return False
        self._chat_message_attempts_by_room[room_key] = attempts + 1
        return True

    def type_public_chat_draft(self, context) -> dict:
        """Type one diagnostic draft in the visible public chat composer; never click Send."""
        if self._draft_probe_completed:
            return {
                "attempted": False,
                "sent": False,
                "status": "draft_probe_already_completed",
            }

        message = self.chat_message_text or "hiiii)"
        if len(message) > 500:
            return {"attempted": False, "sent": False, "status": "message_too_long"}

        try:
            if self.classify_public_route(context.driver.current_url) != "public_room":
                return {"attempted": False, "sent": False, "status": "not_a_public_room"}

            gate = self.manual_gate_report(context)
            if gate.get("detected"):
                return {"attempted": False, "sent": False, "status": "protective_gate"}

            chat = self.inspect_chat_interface(context)
            if not chat.get("chat_root_found"):
                return {"attempted": False, "sent": False, "status": "public_chat_not_found"}
            if not chat.get("composer_enabled"):
                return {"attempted": False, "sent": False, "status": "composer_disabled"}

            # Reuse the same semantic evidence as inspect_chat_interface, but
            # return the actual visible editable node to Selenium. This avoids
            # assuming a site-specific React class such as ChatInput__input.
            script = r"""
            const visible = (el) => {
              const r = el.getBoundingClientRect();
              const s = getComputedStyle(el);
              return r.width > 0 && r.height > 0 &&
                s.display !== 'none' && s.visibility !== 'hidden' &&
                Number(s.opacity) !== 0;
            };
            const editable = [
              'textarea',
              'input:not([type="hidden"]):not([type="password"]):not([type="submit"]):not([type="button"])',
              '[contenteditable="true"]',
              '[role="textbox"]'
            ].join(',');
            const fields = Array.from(document.querySelectorAll(editable)).filter((field) => {
              if (!visible(field) || field.disabled ||
                  field.getAttribute('aria-disabled') === 'true') return false;
              const root = field.closest(
                '[id*="chat" i], [class*="chat" i], [data-testid*="chat" i], ' +
                '[aria-label*="chat" i], [id*="message" i], [class*="message" i], ' +
                '[data-testid*="message" i]'
              );
              if (!root) return false;
              const identity = [
                root.id || '',
                typeof root.className === 'string' ? root.className : '',
                root.getAttribute('data-testid') || '',
                root.getAttribute('aria-label') || ''
              ].join(' ').toLowerCase();
              return /chat|conversation/.test(identity) &&
                !/private|whisper|direct.?message/.test(identity);
            });
            if (!fields.length) return {field: null, public_chat: false};
            const field = fields[0];
            const root = field.closest(
              '[id*="chat" i], [class*="chat" i], [data-testid*="chat" i], ' +
              '[aria-label*="chat" i], [id*="message" i], [class*="message" i], ' +
              '[data-testid*="message" i]'
            );
            return {
              field,
              public_chat: true,
              field_tag: field.tagName.toLowerCase(),
              field_class: String(field.className || '').slice(0, 180),
              root_identity: [
                root.id || '',
                typeof root.className === 'string' ? root.className : '',
                root.getAttribute('data-testid') || ''
              ].join(' ').slice(0, 240)
            };
            """;
            raw = context.driver.execute_script(script) or {}
            field = raw.get("field")
            if field is None or not raw.get("public_chat"):
                return {
                    "attempted": False,
                    "sent": False,
                    "status": "public_composer_element_not_found",
                }
            if not field.is_displayed() or not field.is_enabled():
                return {"attempted": False, "sent": False, "status": "composer_disabled"}

            existing_text = (
                self._attribute(field, "value")
                or self._attribute(field, "textContent")
                or self._attribute(field, "innerText")
                or str(getattr(field, "text", "") or "")
            ).strip()
            if existing_text:
                return {
                    "attempted": False,
                    "sent": False,
                    "status": "composer_not_empty",
                }

            # Reserve the only draft-input probe before browser interaction.
            # A partial WebDriver failure must not cause another room to be tried.
            self._draft_probe_completed = True
            field.click()
            field.send_keys(message)
            entered_text = (
                self._attribute(field, "value")
                or self._attribute(field, "textContent")
                or self._attribute(field, "innerText")
                or str(getattr(field, "text", "") or "")
            ).strip()
            if entered_text != message:
                context.logger.warning(
                    "[CHAT DRAFT] Stripchat composer did not retain the diagnostic text; tag=%s class=%s",
                    raw.get("field_tag"), raw.get("field_class"),
                )
                return {
                    "attempted": True,
                    "sent": False,
                    "status": "composer_input_unverified",
                    "field_tag": raw.get("field_tag"),
                    "field_class": raw.get("field_class"),
                    "message_length": len(message),
                }

            self._draft_probe_completed = True
            context.logger.info(
                "[CHAT DRAFT] Stripchat public composer accepted the diagnostic text; "
                "Send was not clicked; field=%s.%s",
                raw.get("field_tag"), raw.get("field_class"),
            )
            return {
                "attempted": True,
                "sent": False,
                "status": "draft_typed",
                "field_tag": raw.get("field_tag"),
                "field_class": raw.get("field_class"),
                "message_length": len(message),
            }
        except WebDriverException as exc:
            context.logger.warning(
                "[CHAT DRAFT] Stripchat input test failed: %s", type(exc).__name__
            )
            return {
                "attempted": True,
                "sent": False,
                "status": "webdriver_error",
                "error_type": type(exc).__name__,
                "message_length": len(message),
            }

    @staticmethod
    def _public_chat_field_text(field) -> str:
        """Read the live, user-visible composer contents without placeholder DOM text.

        Form controls use their live value property. Contenteditable controls use
        rendered innerText (or Selenium's visible-text view), never textContent:
        frameworks may keep hidden placeholder/accessibility nodes in the DOM even
        while the composer looks empty on screen.
        """
        tag = str(getattr(field, "tag_name", "") or "").lower()

        def property_value(name):
            try:
                return field.get_property(name)
            except Exception:
                try:
                    return field.get_attribute(name)
                except Exception:
                    return None

        if tag in {"input", "textarea"}:
            value = property_value("value")
            return str(value or "").strip()

        contenteditable = ""
        role = ""
        try:
            contenteditable = str(field.get_attribute("contenteditable") or "").lower()
            role = str(field.get_attribute("role") or "").lower()
        except Exception:
            pass

        is_contenteditable = contenteditable == "true" or role == "textbox"
        if not is_contenteditable:
            try:
                is_contenteditable = bool(property_value("isContentEditable"))
            except Exception:
                is_contenteditable = False

        if is_contenteditable:
            rendered = property_value("innerText")
            if rendered is not None:
                return str(rendered or "").strip()
            try:
                return str(field.text or "").strip()
            except Exception:
                return ""

        # Unknown editable element: prefer a live value or rendered text. Do not
        # fall back to textContent, which can include hidden framework markup.
        value = property_value("value")
        if value not in (None, ""):
            return str(value).strip()
        rendered = property_value("innerText")
        if rendered is not None:
            return str(rendered or "").strip()
        try:
            return str(field.text or "").strip()
        except Exception:
            return ""

    def _find_public_chat_composer(self, context) -> dict:
        """Return a visible editable field and its Send control from a public chat only."""
        script = r"""
        const visible = (el) => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 &&
            s.display !== 'none' && s.visibility !== 'hidden' &&
            Number(s.opacity) !== 0;
        };
        const fieldSelector =
          'textarea, input:not([type="hidden"]):not([type="password"]):not([type="submit"]):not([type="button"]), ' +
          '[contenteditable="true"], [role="textbox"]';
        const sendSelector = [
          'button[type="submit"]', '[role="button"][type="submit"]',
          'button[aria-label*="send" i]', 'button[title*="send" i]',
          'button[data-testid*="send" i]', '[class*="SendButton"]',
          '[class*="send-button" i]', '[class*="chat-send" i]'
        ].join(',');
        const candidates = [];
        const privatePattern = /private|whisper|direct.?message|inbox/;
        const chatPattern = /chat|conversation/;
        const identityOf = (node) => [
          node.id || '',
          typeof node.className === 'string' ? node.className : '',
          node.getAttribute('data-testid') || '',
          node.getAttribute('aria-label') || ''
        ].join(' ').toLowerCase();
        const findSendControl = (scope) => {
          if (!scope) return {send: null, count: 0};
          const controls = Array.from(scope.querySelectorAll(sendSelector)).filter((el) => {
            if (!visible(el)) return false;
            // A broad chat container can also contain a private-chat widget.
            // Never select a control nested under a private/whisper subtree.
            let parent = el;
            while (parent && parent !== scope) {
              if (privatePattern.test(identityOf(parent))) return false;
              parent = parent.parentElement;
            }
            return parent === scope;
          });
          const send = controls.find((el) => {
            const identity = [
              el.innerText || '', el.getAttribute('aria-label') || '',
              el.getAttribute('title') || '', el.className || '',
              el.getAttribute('data-testid') || ''
            ].join(' ').toLowerCase();
            return el.type === 'submit' || /send|отправить/.test(identity);
          }) || null;
          return {send, count: controls.length};
        };

        for (const field of Array.from(document.querySelectorAll(fieldSelector))) {
          if (!visible(field) || field.disabled ||
              field.readOnly || field.getAttribute('aria-disabled') === 'true') continue;

          // Start at the field's nearest chat/form wrapper. Some site layouts
          // place Send beside (not inside) the form, so walk outward through
          // chat ancestors until the matching public Send control is found.
          let nearestChatRoot = null;
          let selectedScope = null;
          let send = null;
          let sendControlCount = 0;
          let node = field.parentElement;
          for (let depth = 0; node && depth < 10; depth += 1, node = node.parentElement) {
            const identity = identityOf(node);
            if (privatePattern.test(identity)) {
              nearestChatRoot = null;
              selectedScope = null;
              send = null;
              break;
            }
            if (!chatPattern.test(identity)) continue;
            if (!nearestChatRoot) nearestChatRoot = node;

            const found = findSendControl(node);
            if (found.send) {
              selectedScope = node;
              send = found.send;
              sendControlCount = found.count;
              break;
            }
            // Preserve the closest verified public chat ancestor for useful
            // diagnostics if no Send control exists in any enclosing chat node.
          }

          if (!selectedScope) selectedScope = nearestChatRoot;
          if (!selectedScope) continue;
          if (!send) {
            const found = findSendControl(selectedScope);
            send = found.send;
            sendControlCount = found.count;
          }

          const identity = [
            selectedScope.id || '',
            typeof selectedScope.className === 'string' ? selectedScope.className : '',
            selectedScope.getAttribute('data-testid') || ''
          ].join(' ').slice(0, 240);
          candidates.push({
            field,
            send_button: send,
            public_chat: true,
            field_tag: field.tagName.toLowerCase(),
            field_class: String(field.className || '').slice(0, 180),
            root_identity: identity,
            send_control_found: Boolean(send),
            send_control_count: sendControlCount
          });
        }
        return candidates[0] || {
          field: null, send_button: null, public_chat: false, send_control_count: 0
        };
        """;
        try:
            return context.driver.execute_script(script) or {}
        except InvalidSessionIdException:
            raise
        except WebDriverException as exc:
            context.logger.warning(
                "[CHAT] Could not locate a public composer: %s",
                type(exc).__name__,
            )
            return {}

    def _message_for_next_send(self) -> str:
        """Return the next distinct template in this worker's randomized run order."""
        if not self._chat_message_sequence:
            return ""
        index = self._send_attempt_count % len(self._chat_message_sequence)
        return self._chat_message_sequence[index]

    def send_public_chat_message(self, context) -> dict:
        """Send one configured message in a verified public chat, with delivery confirmation."""
        message = self._message_for_next_send()
        if not message:
            return {"attempted": False, "sent": False, "status": "message_not_configured"}
        if len(message) > 500:
            return {"attempted": False, "sent": False, "status": "message_too_long"}
        try:
            current_url = str(context.driver.current_url or "")
            if self.classify_public_route(current_url) != "public_room":
                return {"attempted": False, "sent": False, "status": "not_a_public_room"}

            room_key = self._room_key_for_url(current_url)
            room_attempts = self._chat_message_attempts_by_room.get(room_key, 0)
            if room_attempts >= self._max_chat_message_attempts_per_room:
                return {
                    "attempted": False,
                    "sent": False,
                    "status": "room_send_limit_reached",
                    "room_send_attempts": room_attempts,
                    "limit": self._max_chat_message_attempts_per_room,
                }

            gate = self.manual_gate_report(context)
            if gate.get("detected"):
                return {"attempted": False, "sent": False, "status": "protective_gate"}

            restriction_method = getattr(self, "room_chat_restriction_report", None)
            if callable(restriction_method):
                restriction = restriction_method(context) or {}
                if restriction.get("detected"):
                    return {
                        "attempted": False,
                        "sent": False,
                        "status": str(restriction.get("reason") or "chat_restricted"),
                    }

            chat = self.inspect_chat_interface(context)
            if not chat.get("chat_root_found"):
                return {"attempted": False, "sent": False, "status": "public_chat_not_found"}
            if not chat.get("composer_enabled"):
                return {"attempted": False, "sent": False, "status": "composer_disabled"}

            before_count = int(chat.get("message_node_count") or 0)
            field = None
            send_button = None
            selected = {}
            input_error = None

            # A React/Vue render can replace the composer between inspection and
            # interaction. Re-resolve it once after a normal WebDriver failure.
            for input_attempt in range(2):
                selected = self._find_public_chat_composer(context)
                field = selected.get("field")
                send_button = selected.get("send_button")
                if field is None or not selected.get("public_chat", True):
                    return {
                        "attempted": False,
                        "sent": False,
                        "status": "public_composer_element_not_found",
                    }
                try:
                    if not field.is_displayed() or not field.is_enabled():
                        return {
                            "attempted": False,
                            "sent": False,
                            "status": "composer_not_interactable",
                        }
                    if self._public_chat_field_text(field):
                        return {
                            "attempted": False,
                            "sent": False,
                            "status": "composer_not_empty",
                        }
                    try:
                        context.driver.execute_script(
                            "arguments[0].scrollIntoView({block:'center', inline:'nearest'});",
                            field,
                        )
                    except WebDriverException:
                        pass
                    field.click()
                    field.send_keys(message)
                    if self._public_chat_field_text(field) == message:
                        input_error = None
                        break
                    input_error = "composer_input_unverified"
                except WebDriverException as exc:
                    input_error = type(exc).__name__
                    if self._public_chat_field_text(field) == message:
                        input_error = None
                        break
                    if input_attempt == 1:
                        break

            if input_error or self._public_chat_field_text(field) != message:
                context.logger.warning(
                    "[CHAT] Public composer input did not verify after re-resolving the field: %s",
                    input_error or "text_mismatch",
                )
                return {
                    "attempted": False,
                    "sent": False,
                    "status": "composer_input_unverified",
                    "error_type": input_error,
                    "field_tag": selected.get("field_tag"),
                    "field_class": selected.get("field_class"),
                    "message_length": len(message),
                }

            # Typing can cause the site to enable Send or replace the composer
            # subtree. Re-resolve both elements after the input event and retain
            # the refreshed pair only when it still contains this exact text.
            refreshed = self._find_public_chat_composer(context)
            refreshed_field = refreshed.get("field")
            if (
                refreshed_field is not None
                and self._public_chat_field_text(refreshed_field) == message
            ):
                field = refreshed_field
                send_button = refreshed.get("send_button")
                selected = refreshed

            if send_button is None:
                return {
                    "attempted": False,
                    "sent": False,
                    "status": "public_send_control_not_found",
                    "field_tag": selected.get("field_tag"),
                    "field_class": selected.get("field_class"),
                    "chat_scope_identity": selected.get("root_identity"),
                    "send_control_count": selected.get("send_control_count", 0),
                }
            if (
                not send_button.is_displayed()
                or not send_button.is_enabled()
                or send_button.get_attribute("aria-disabled") == "true"
            ):
                return {
                    "attempted": False,
                    "sent": False,
                    "status": "public_send_control_disabled",
                }

            # Reserve this room's slot before clicking. A stale response after a
            # successful click must never trigger a duplicate retry in this room.
            if not self._reserve_public_chat_send_attempt(room_key):
                room_attempts = self._chat_message_attempts_by_room.get(room_key, 0)
                return {
                    "attempted": False,
                    "sent": False,
                    "status": "room_send_limit_reached",
                    "room_send_attempts": room_attempts,
                    "limit": self._max_chat_message_attempts_per_room,
                }
            self._send_attempt_count += 1
            self._send_attempt_used = True
            try:
                send_button.click()
            except WebDriverException as exc:
                context.logger.warning(
                    "[CHAT] Send control interaction failed: %s",
                    type(exc).__name__,
                )
                return {
                    "attempted": True,
                    "sent": False,
                    "status": "send_click_error",
                    "error_type": type(exc).__name__,
                    "message_length": len(message),
                }

            deadline = time.monotonic() + 3.0
            last_count = before_count
            while time.monotonic() < deadline:
                composer_text = self._public_chat_field_text(field)
                try:
                    after_chat = self.inspect_chat_interface(context)
                    last_count = int(after_chat.get("message_node_count") or 0)
                except WebDriverException:
                    pass
                if not composer_text and last_count > before_count:
                    self._messages_sent_count += 1
                    room_attempts = self._chat_message_attempts_by_room.get(room_key, 0)
                    context.logger.info(
                        "[CHAT MESSAGE] platform=%s public message delivery confirmed: room_count=%d/%d total_run_count=%d",
                        self.name,
                        room_attempts,
                        self._max_chat_message_attempts_per_room,
                        self._messages_sent_count,
                    )
                    return {
                        "platform": self.name,
                        "attempted": True,
                        "sent": True,
                        "status": "sent_confirmed",
                        "message_length": len(message),
                        "messages_sent_this_run": self._messages_sent_count,
                        "messages_sent_this_room": room_attempts,
                        "room_key": room_key,
                        "limit": self._max_chat_message_attempts_per_room,
                        "confirmation": "composer_cleared_and_message_node_added",
                    }
                time.sleep(0.2)

            context.logger.warning(
                "[CHAT MESSAGE] platform=%s Send was clicked but delivery could not be confirmed; "
                "no duplicate retry will be attempted",
                self.name,
            )
            return {
                "attempted": True,
                "sent": False,
                "status": "send_not_confirmed",
                "message_length": len(message),
                "messages_sent_this_run": self._messages_sent_count,
                "messages_attempted_this_room": self._chat_message_attempts_by_room.get(room_key, 0),
                "room_key": room_key,
                "limit": self._max_chat_message_attempts_per_room,
                "composer_cleared": not bool(self._public_chat_field_text(field)),
                "message_nodes_before": before_count,
                "message_nodes_after": last_count,
            }
        except InvalidSessionIdException:
            raise
        except WebDriverException as exc:
            context.logger.warning(
                "[CHAT MESSAGE] Public chat send failed: %s",
                type(exc).__name__,
            )
            return {
                "attempted": False,
                "sent": False,
                "status": "webdriver_error",
                "error_type": type(exc).__name__,
                "message_length": len(message),
            }

    def inspect_chat_interface(self, context) -> dict:
        """Inspect public chat DOM structure only; never read message contents."""
        script = r"""
        const visible = (el) => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 &&
            s.display !== 'none' && s.visibility !== 'hidden' &&
            Number(s.opacity) !== 0;
        };
        const fieldSelector =
          'textarea, input:not([type="hidden"]):not([type="password"]), ' +
          '[contenteditable="true"], [role="textbox"]';
        const candidateSelector = [
          '[id*="chat" i]', '[class*="chat" i]',
          '[data-testid*="chat" i]', '[aria-label*="chat" i]',
          '[id*="message" i]', '[class*="message" i]',
          '[data-testid*="message" i]', '[role="log"]', '[aria-live]'
        ].join(',');
        const candidates = Array.from(new Set(
          document.querySelectorAll(candidateSelector)
        )).filter(visible);

        const details = candidates.map(el => {
          const id = String(el.id || '').slice(0, 100);
          const className = String(el.className || '').slice(0, 220);
          const testId = String(el.getAttribute('data-testid') || '').slice(0, 100);
          const aria = String(el.getAttribute('aria-label') || '').slice(0, 100);
          const identity = (id + ' ' + className + ' ' + testId + ' ' + aria).toLowerCase();
          const fields = Array.from(el.querySelectorAll(fieldSelector)).filter(visible);
          const messageNodes = el.querySelectorAll(
            '[class*="message" i], [data-testid*="message" i], ' +
            '[role="listitem"], [role="log"], [aria-live]'
          ).length + (/message/.test(identity) ? 1 : 0);
          const controls = Array.from(el.querySelectorAll(
            'button, a, [role="button"], [aria-label]'
          )).filter(visible);
          const chatNamed = /chat|conversation/.test(identity);
          const messageNamed = /message/.test(identity);
          const semanticLog = el.getAttribute('role') === 'log' ||
            Boolean(el.getAttribute('aria-live'));
          const qualifies =
            (chatNamed && (fields.length > 0 || messageNodes > 0 || controls.length > 0)) ||
            (messageNamed && (fields.length > 0 || messageNodes > 1 || semanticLog)) ||
            (semanticLog && (fields.length > 0 || messageNodes > 0));
          const score = (chatNamed ? 5 : 0) + (messageNamed ? 2 : 0) +
            (fields.length ? 5 : 0) + Math.min(messageNodes, 5) +
            (semanticLog ? 2 : 0) + Math.min(controls.length, 2);
          const rect = el.getBoundingClientRect();
          return {
            element: el,
            id, class_name: className, test_id: testId, aria_label: aria,
            role: el.getAttribute('role') || '',
            message_nodes: messageNodes,
            composer_fields: fields.length,
            control_count: controls.length,
            semantic_log: semanticLog,
            score,
            area: Math.round(rect.width * rect.height),
            qualifies
          };
        }).filter(item => item.qualifies)
          .sort((a, b) => b.score - a.score || b.area - a.area);

        const chosen = details[0] || null;
        if (!chosen) {
          return {
            ready_state: document.readyState,
            chat_root_found: false,
            chat_candidate_count: candidates.length,
            visible_chat_container_count: 0,
            chat_containers: candidates.slice(0, 12).map(el => ({
              tag: el.tagName.toLowerCase(),
              id: String(el.id || '').slice(0, 100),
              class_name: String(el.className || '').slice(0, 220),
              test_id: String(el.getAttribute('data-testid') || '').slice(0, 100),
              role: el.getAttribute('role') || ''
            })),
            visible_chat_composer_count: 0,
            chat_composers: [],
            visible_chat_control_count: 0,
            chat_controls: [],
            message_node_count: 0,
            chat_root_evidence: null
          };
        }

        const root = chosen.element;
        const containers = details.slice(0, 10).map(item => ({
          tag: item.element.tagName.toLowerCase(),
          id: item.id,
          class_name: item.class_name,
          test_id: item.test_id,
          role: item.role,
          message_nodes: item.message_nodes,
          composer_fields: item.composer_fields,
          score: item.score
        }));
        const fields = Array.from(root.querySelectorAll(fieldSelector)).filter(visible);
        const composers = fields.slice(0, 20).map(el => ({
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
        )).filter(visible).slice(0, 30).map(el => ({
          tag: el.tagName.toLowerCase(),
          role: el.getAttribute('role') || '',
          class_name: String(el.className || '').slice(0, 220),
          id: String(el.id || '').slice(0, 100),
          enabled: !el.disabled
        }));
        return {
          ready_state: document.readyState,
          chat_root_found: true,
          chat_candidate_count: candidates.length,
          visible_chat_container_count: containers.length,
          chat_containers: containers,
          visible_chat_composer_count: composers.length,
          chat_composers: composers,
          visible_chat_control_count: controls.length,
          chat_controls: controls,
          message_node_count: chosen.message_nodes,
          chat_root_evidence: {
            id: chosen.id,
            class_name: chosen.class_name,
            test_id: chosen.test_id,
            role: chosen.role,
            score: chosen.score
          },
          login_control_visible: Array.from(document.querySelectorAll(
            'button, a, [role="button"]'
          )).some(el => {
            if (!visible(el)) return false;
            const label = (el.innerText || el.getAttribute('aria-label') ||
              el.getAttribute('title') || '').replace(/\s+/g, ' ').trim().toLowerCase();
            return /^(log in|login|sign in|войти|авторизация)$/.test(label);
          })
        };
        """;

        try:
            raw = context.driver.execute_script(script) or {}
        except InvalidSessionIdException:
            raise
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
            "chat_candidate_count": int(raw.get("chat_candidate_count") or 0),
            "visible_chat_container_count": int(raw.get("visible_chat_container_count") or 0),
            "chat_containers": raw.get("chat_containers", []),
            "visible_chat_composer_count": int(raw.get("visible_chat_composer_count") or 0),
            "chat_composers": raw.get("chat_composers", []),
            "visible_chat_control_count": int(raw.get("visible_chat_control_count") or 0),
            "chat_controls": raw.get("chat_controls", []),
            "message_node_count": int(raw.get("message_node_count") or 0),
            "chat_root_evidence": raw.get("chat_root_evidence"),
            "login_control_visible": bool(raw.get("login_control_visible")),
            "composer_enabled": any(
                bool(field.get("enabled")) for field in raw.get("chat_composers", [])
            ),
            "message_contents_read": False,
        }
