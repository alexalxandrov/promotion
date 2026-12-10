"""BongaCams adapter limited to public-page inspection."""
from __future__ import annotations

from urllib.parse import urlparse

from selenium.common.exceptions import TimeoutException

from platforms.base import PlatformAdapter


class BongaCamsAdapter(PlatformAdapter):
    name = "bongacams"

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
            "captcha",
            "recaptcha",
            "turnstile",
            "verify your age",
            "age verification",
            "date of birth",
            "over 18",
            "18+",
            "adult content",
        )
        ambiguous_continue = label.lower().strip() in {
            "continue",
            "continue to site",
            "enter",
            "enter site",
        }

        if any(term in lowered for term in protected_terms):
            action_type = "protected_gate"
            handling = "manual_only"
        elif ambiguous_continue:
            action_type = "ambiguous_continue"
            handling = "manual_review"
        elif href or tag == "a" or role == "link":
            action_type = "navigation"
            handling = "inspect_only"
        elif tag == "select":
            action_type = "select_option"
            handling = "inspect_only"
        elif tag == "textarea" or (
            tag == "input" and kind not in {"button", "submit"}
        ):
            action_type = "text_or_form_input"
            handling = "inspect_only"
        elif kind == "submit":
            action_type = "form_submit"
            handling = "inspect_only"
        elif tag == "button" or role == "button" or kind in {"button", "reset"}:
            action_type = "button"
            handling = "inspect_only"
        elif element.get_attribute("onclick"):
            action_type = "javascript_click_target"
            handling = "inspect_only"
        else:
            action_type = "interactive_candidate"
            handling = "inspect_only"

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
                links.append(
                    {
                        "text": label[:180],
                        "href": href[:500],
                        "visible": bool(element.is_displayed()),
                    }
                )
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
                "Read-only DOM inspection. The program does not click controls, "
                "submit forms, pass age checks, solve CAPTCHA, enter private areas "
                "or send messages. Review listed actions manually."
            ),
        }
