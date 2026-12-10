"""BongaCams public-page and chat-UI inspection adapter."""
from __future__ import annotations

import time
from urllib.parse import urlparse

from selenium.common.exceptions import InvalidSessionIdException, TimeoutException, WebDriverException

from core.mirror_discovery import MirrorDiscovery
from platforms.base import PlatformAdapter


class BongaCamsAdapter(PlatformAdapter):
    name = "bongacams"

    BLOCKED_PATH_SEGMENTS = {
        "login", "members", "join", "signup", "sign-up", "register",
        "private", "premium", "paid", "payment", "checkout", "purchase",
        "token", "contest", "support", "help", "terms", "privacy",
        "all-models", "models", "categories", "tags", "search",
    }

    def __init__(
        self, page_keywords: tuple[str, ...] | list[str] | None = None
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
        self._last_page_keyword_match: tuple[str, str] | None = None
        self.current_room_path: str | None = None

    def initialize(self, context) -> None:
        platform_config = context.config.platforms[self.name]
        self.primary_base_url = str(platform_config.get("base_url", "")).strip()
        parsed = urlparse(self.primary_base_url)
        if parsed.scheme != "https" or parsed.hostname not in {
            "bongacams.com",
            "www.bongacams.com",
        }:
            raise ValueError("BongaCams base_url must start on the official HTTPS domain")

        self.base_url = self.primary_base_url
        self.allowed_hosts = {"bongacams.com"}
        mirror_settings = platform_config.get("mirror_discovery", {})
        if mirror_settings.get("enabled", True):
            try:
                self.mirror_report = MirrorDiscovery(
                    mirror_settings, context.logger
                ).discover(self.primary_base_url)
                self.mirror_candidate_urls = [
                    str(item.get("url"))
                    for item in self.mirror_report.get("ranked_candidate_urls", [])
                    if item.get("url")
                ]
                candidate_url = str(
                    self.mirror_report.get("selected_url") or self.primary_base_url
                )
                candidate = urlparse(candidate_url)
                candidate_host = (candidate.hostname or "").lower()
                if candidate.scheme == "https" and candidate_host:
                    self.base_url = candidate_url
                    self.allowed_hosts.add(candidate_host)
                    platform_config["base_url"] = self.base_url
            except Exception as exc:
                context.logger.exception(
                    "Mirror discovery failed; using configured primary domain: %s", exc
                )
                self.mirror_report = {
                    "enabled": True,
                    "error": f"{type(exc).__name__}: {exc}",
                    "selected_url": self.primary_base_url,
                }

        selected_host = (urlparse(self.base_url).hostname or "").lower()
        if selected_host:
            self.allowed_hosts.add(selected_host)
        self.attempted_mirror_hosts = {selected_host} if selected_host else set()
        for candidate_url in self.mirror_candidate_urls:
            candidate_host = (urlparse(candidate_url).hostname or "").lower()
            if candidate_host:
                self.allowed_hosts.add(candidate_host)
        if not self.mirror_candidate_urls:
            self.mirror_candidate_urls = [self.primary_base_url]
        context.logger.info(
            "[NAVIGATION] Opening selected public landing page: %s",
            self.base_url,
        )
        context.logger.debug(
            "[NAVIGATION DEBUG] Allowed public hosts: %s",
            ", ".join(sorted(self.allowed_hosts)),
        )
        try:
            context.driver.get(self.base_url)
            context.logger.info(
                "[NAVIGATION] Landing-page request dispatched: %s", self.base_url
            )
        except TimeoutException:
            context.logger.warning(
                "[NAVIGATION] Page-load timeout; continuing with the DOM currently available"
            )

    def adapt_preferred_room_url(self, value: str) -> str:
        """Keep the configured room path while moving it to the selected site host."""
        try:
            preferred = urlparse(value)
            selected = urlparse(self.base_url)
            if (
                preferred.scheme == "https"
                and preferred.hostname in {"bongacams.com", "www.bongacams.com"}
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

    def is_allowed_public_landing_url(self, href: str) -> bool:
        """Recognize the site root while a room navigation is still redirecting."""
        try:
            parsed = urlparse(href)
            return (
                self.is_allowed_public_site_url(href)
                and parsed.path in {"", "/"}
            )
        except Exception:
            return False

    def is_allowed_public_room_url(self, href: str) -> bool:
        try:
            if not self.is_allowed_public_site_url(href):
                return False
            parsed = urlparse(href)
            segments = [part.lower() for part in parsed.path.split("/") if part]
            if not segments:
                return False
            if any(part in self.BLOCKED_PATH_SEGMENTS for part in segments):
                return False
            return True
        except Exception:
            return False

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
            "age verification", "date of birth", "over 18", "18+",
            "adult content",
        )
        ambiguous_continue = label.lower().strip() in {
            "continue", "continue to site", "продолжить", "продолжить на сайт",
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
                "It does not read chat messages, send messages, open private sessions, "
                "make purchases, or bypass age/CAPTCHA/authentication gates."
            ),
        }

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
                "label": str(item.get("label") or "Unnamed public room candidate")[:100],
                "href": href,
                "image_count": int(item.get("image_count") or 0),
                "video_count": int(item.get("video_count") or 0),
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

    def _wait_for_mirror_navigation(
        self,
        context,
        previous_host: str,
        previous_time_origin: float | None,
        timeout: float,
    ) -> bool:
        """Wait until a new document is loaded on a different allowed site host."""
        driver = context.driver
        deadline = time.monotonic() + max(0.1, float(timeout))

        while time.monotonic() < deadline:
            try:
                current_url = driver.current_url
                state = driver.execute_script(
                    """
                    return {
                      url: window.location.href,
                      ready: document.readyState,
                      body: Boolean(document.body),
                      timeOrigin: window.performance
                        ? window.performance.timeOrigin : null
                    };
                    """
                ) or {}
                document_url = str(state.get("url") or current_url)
                current_host = (urlparse(document_url).hostname or "").lower()
                current_time_origin = state.get("timeOrigin")
                new_document = (
                    previous_time_origin is None
                    or current_time_origin is None
                    or current_time_origin != previous_time_origin
                )

                if (
                    current_host
                    and current_host != previous_host
                    and self.is_allowed_public_site_url(document_url)
                    and state.get("body")
                    and state.get("ready") in {"interactive", "complete"}
                    and new_document
                ):
                    context.logger.info(
                        "[MIRROR] Navigation confirmed: host=%s ready_state=%s",
                        current_host, state.get("ready"),
                    )
                    return True
            except InvalidSessionIdException:
                raise
            except WebDriverException:
                # Navigation may temporarily make the current browsing context unavailable.
                pass

            time.sleep(0.25)

        try:
            observed_url = driver.current_url
        except WebDriverException:
            observed_url = "unavailable"
        context.logger.warning(
            "[MIRROR] Navigation was not confirmed within %.1f seconds "
            "(expected host different from %s; current URL=%s)",
            max(0.1, float(timeout)), previous_host or "unknown", observed_url,
        )
        return False

    def _switch_to_next_mirror(self, context, matched_keyword: str) -> bool:
        """Try each unvisited checked mirror, confirming a new document before returning."""
        candidate_hosts = {
            (urlparse(candidate_url).hostname or "").lower()
            for candidate_url in self.mirror_candidate_urls
        }
        candidate_hosts.discard("")
        remaining_hosts = candidate_hosts - self.attempted_mirror_hosts
        context.logger.info(
            "[MIRROR] Checked candidates=%d attempted=%d remaining=%d",
            len(candidate_hosts), len(self.attempted_mirror_hosts), len(remaining_hosts),
        )

        for candidate_url in self.mirror_candidate_urls:
            parsed = urlparse(candidate_url)
            host = (parsed.hostname or "").lower()
            if not host or host in self.attempted_mirror_hosts:
                continue

            # Mark before navigation so even a failed host is never retried in this run.
            self.attempted_mirror_hosts.add(host)
            target_url = "https://" + host + (self.current_room_path or "/")
            self.allowed_hosts.add(host)

            try:
                previous_url = context.driver.current_url
                previous_host = (urlparse(previous_url).hostname or "").lower()
                previous_state = context.driver.execute_script(
                    """
                    return window.performance
                      ? window.performance.timeOrigin : null;
                    """
                )
            except InvalidSessionIdException:
                raise
            except WebDriverException as exc:
                context.logger.warning(
                    "[MIRROR] Cannot inspect current document before trying %s: %s",
                    host, type(exc).__name__,
                )
                continue

            context.logger.warning(
                "[MIRROR] Page keyword %r detected; trying mirror %s -> %s",
                matched_keyword, previous_host or "unknown", host,
            )
            try:
                context.driver.get(target_url)
            except TimeoutException:
                # With page_load_strategy='normal', a timeout can occur after the
                # navigation has started. Confirm the resulting document below.
                context.logger.warning(
                    "[MIRROR] Page-load timeout while navigating to %s; "
                    "waiting for the resulting document",
                    host,
                )
            except InvalidSessionIdException:
                raise
            except WebDriverException as exc:
                context.logger.warning(
                    "[MIRROR] Navigation request to %s failed: %s",
                    host, type(exc).__name__,
                )
                continue

            timeout = getattr(
                context.config.inspection, "landing_page_timeout", 30
            )
            if not self._wait_for_mirror_navigation(
                context, previous_host, previous_state, timeout
            ):
                continue

            final_url = context.driver.current_url
            final_host = (urlparse(final_url).hostname or host).lower()
            self.attempted_mirror_hosts.add(final_host)
            self.allowed_hosts.add(final_host)
            self.base_url = "https://" + final_host + "/"
            try:
                context.config.platforms[self.name]["base_url"] = self.base_url
            except (AttributeError, KeyError, TypeError):
                pass

            context.logger.info(
                "[MIRROR] Now using alternate mirror: %s",
                final_url,
            )
            return True

        context.logger.warning(
            "[MIRROR] Keyword %r matched, but no untried mirror could be loaded "
            "(candidate_pool=%d attempted=%d)",
            matched_keyword, len(candidate_hosts), len(self.attempted_mirror_hosts),
        )
        return False

    def handle_page_keyword_match(self, context) -> bool:
        """Switch mirrors when any operator-configured phrase appears in page text."""
        if not self.page_keywords:
            return False

        try:
            page_text = self._page_text(context).casefold()
        except InvalidSessionIdException:
            raise
        except WebDriverException as exc:
            context.logger.debug(
                "[PAGE RULE] Could not read page text: %s",
                type(exc).__name__,
            )
            return False

        matched_keyword = next(
            (keyword for keyword in self.page_keywords if keyword in page_text),
            None,
        )
        if matched_keyword is None:
            self._last_page_keyword_match = None
            return False

        try:
            current_host = (
                urlparse(context.driver.current_url).hostname or "unknown"
            ).lower()
        except InvalidSessionIdException:
            raise

        match_identity = (current_host, matched_keyword)
        if self._last_page_keyword_match == match_identity:
            return False

        self._last_page_keyword_match = match_identity
        self.page_keyword_matches += 1
        context.logger.warning(
            "[PAGE RULE] Matched configured phrase %r on %s",
            matched_keyword, current_host,
        )

        switched = self._switch_to_next_mirror(context, matched_keyword)
        if switched:
            self._last_page_keyword_match = None
        return switched

    def click_continue_interstitial(self, context) -> bool:
        """Click the site's explicit Continue entry control (not an age-check flow)."""
        script = r"""
        const visible = (el) => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && s.display !== 'none' &&
            s.visibility !== 'hidden' && Number(s.opacity) !== 0;
        };
        const controls = Array.from(document.querySelectorAll(
          'button, [role="button"], a, input[type="button"], input[type="submit"]'
        ));
        const englishLabels = new Set(['continue', 'continue to site']);
        const fallbackLabels = new Set(['продолжить', 'продолжить на сайт']);
        const matches = controls.map((el) => {
          if (!visible(el) || el.disabled) return null;
          const label = (el.innerText || el.getAttribute('aria-label') ||
            el.getAttribute('title') || el.value || '')
            .replace(/\s+/g, ' ').trim().toLowerCase();
          if (englishLabels.has(label)) return {el, label, priority: 0};
          if (fallbackLabels.has(label)) return {el, label, priority: 1};
          return null;
        }).filter(Boolean).sort((a, b) => a.priority - b.priority);
        if (!matches.length) {
          return {clicked:false, matching_controls:0, english_preferred:true};
        }
        const exact = matches.map(item => item.el);
        const el = matches[0].el;
        const label = (el.innerText || el.getAttribute('aria-label') ||
          el.getAttribute('title') || el.value || '').replace(/\s+/g, ' ').trim();
        el.click();
        return {clicked:true, label, matching_controls:exact.length,
          tag:el.tagName.toLowerCase(), class_name:String(el.className || '').slice(0,160)};
        """;
        try:
            outcome = context.driver.execute_script(script) or {"clicked": False};
        except WebDriverException as exc:
            context.logger.warning(
                "[NAVIGATION] Continue control click failed: %s", type(exc).__name__
            )
            return False
        if outcome.get("clicked"):
            context.logger.info(
                "[NAVIGATION] Clicked site-entry Continue control: label=%r tag=%s class=%r matches=%s",
                outcome.get("label"), outcome.get("tag"),
                outcome.get("class_name"), outcome.get("matching_controls")
            )
            return True
        context.logger.debug(
            "[NAVIGATION] Continue control is not visible yet; matching controls=%s",
            outcome.get("matching_controls", 0)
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
          ).length,
          login_control_visible: Array.from(document.querySelectorAll(
            'button, a, [role="button"]'
          )).some(el => {
            if (!visible(el)) return false;
            const label = (el.innerText || el.getAttribute('aria-label') ||
              el.getAttribute('title') || '').replace(/\\s+/g, ' ').trim().toLowerCase();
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
            "visible_chat_container_count": int(raw.get("visible_chat_container_count") or 0),
            "chat_containers": raw.get("chat_containers", []),
            "visible_chat_composer_count": int(raw.get("visible_chat_composer_count") or 0),
            "chat_composers": raw.get("chat_composers", []),
            "visible_chat_control_count": int(raw.get("visible_chat_control_count") or 0),
            "chat_controls": raw.get("chat_controls", []),
            "message_node_count": int(raw.get("message_node_count") or 0),
            "login_control_visible": bool(raw.get("login_control_visible")),
            "composer_enabled": any(
                bool(field.get("enabled")) for field in raw.get("chat_composers", [])
            ),
            "message_contents_read": False,
        }
