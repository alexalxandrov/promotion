"""Chaturbate public-page and public-room inspection adapter."""
from __future__ import annotations

from urllib.parse import urlparse
from selenium.common.exceptions import TimeoutException

from platforms.stripchat.adapter import StripchatAdapter


class ChaturbateAdapter(StripchatAdapter):
    """Reuse public-room inspection with strict Chaturbate host scoping."""

    name = "chaturbate"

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
