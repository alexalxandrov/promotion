"""BongaCams adapter limited to public landing-page inspection."""
from __future__ import annotations

from urllib.parse import urlparse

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
        context.driver.get(self.base_url)

    def inspect_public_page(self, context) -> dict:
        limits = context.config.inspection
        driver = context.driver

        links = []
        for element in driver.find_elements("tag name", "a")[: limits.max_links]:
            try:
                href = element.get_attribute("href")
                label = (element.text or "").strip()
                if href:
                    links.append({"text": label[:160], "href": href})
            except Exception as exc:
                context.logger.debug("Skipping stale link element: %s", exc)

        controls = []
        for element in driver.find_elements(
            "css selector", "button, input, select, textarea"
        )[: limits.max_controls]:
            try:
                controls.append(
                    {
                        "tag": element.tag_name,
                        "type": element.get_attribute("type") or "",
                        "name": element.get_attribute("name") or "",
                        "aria_label": element.get_attribute("aria-label") or "",
                        "text": (element.text or "").strip()[:120],
                    }
                )
            except Exception as exc:
                context.logger.debug("Skipping stale control element: %s", exc)

        return {
            "platform": self.name,
            "url": driver.current_url,
            "title": driver.title,
            "links": links,
            "controls": controls,
            "note": (
                "Public page inspection only. No account, room, chat, message, "
                "payment or verification interaction was attempted."
            ),
        }
