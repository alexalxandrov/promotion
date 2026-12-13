"""Launch independent Stripchat and Chaturbate browser sessions side by side."""
from __future__ import annotations

from dataclasses import replace
from urllib.parse import urlparse

from core.browser import BrowserManager
from core.kwin_focus import ensure_kwin_focus_rules
from core.screen_layout import detect_primary_screen, split_screen


class DualBrowserManager:
    """Own two Chrome sessions with separate persistent profiles and windows.

    The primary (Stripchat) driver is returned to the existing inspection
    orchestrator. The secondary (Chaturbate) window is opened for manual use only.
    """

    def __init__(self, config, logger):
        self.config = config
        self.logger = logger
        self.primary_manager: BrowserManager | None = None
        self.secondary_manager: BrowserManager | None = None
        self.secondary_driver = None

        runtime = config.runtime
        if not runtime.dual_browser_enabled:
            raise ValueError("Dual browser mode is disabled in config/settings.yaml")
        if runtime.browser != "chrome":
            raise ValueError("Dual browser mode currently requires runtime.browser: chrome")
        if runtime.headless:
            raise ValueError("Dual browser mode requires a visible desktop browser")

        secondary = config.platforms.get(runtime.secondary_platform)
        if not secondary or not secondary.get("enabled", False):
            raise ValueError(
                f"Secondary platform is missing or disabled: {runtime.secondary_platform}"
            )
        self.secondary_url = str(secondary.get("base_url", "")).strip()
        parsed_url = urlparse(self.secondary_url)
        hostname = (parsed_url.hostname or "").lower()
        if (
            parsed_url.scheme != "https"
            or not (hostname == "chaturbate.com" or hostname.endswith(".chaturbate.com"))
        ):
            raise ValueError(
                "The secondary platform URL must be an official HTTPS Chaturbate URL"
            )

        if not runtime.secondary_chrome_user_data_dir:
            raise ValueError("A separate Chaturbate Chrome profile directory is required")

    def start(self):
        if self.primary_manager and self.primary_manager.driver is not None:
            return self.primary_manager.driver

        ensure_kwin_focus_rules(
            (self.config.runtime.platform, self.config.runtime.secondary_platform),
            self.logger,
        )

        screen = detect_primary_screen()
        left_rect, right_rect = split_screen(
            screen.width,
            screen.height,
            origin_x=screen.x,
            origin_y=screen.y,
        )

        runtime = self.config.runtime
        secondary_runtime = replace(
            runtime,
            platform=runtime.secondary_platform,
            chrome_user_data_dir=runtime.secondary_chrome_user_data_dir,
        )
        self.primary_manager = BrowserManager(
            runtime,
            self.logger,
            window_rect=left_rect.as_tuple(),
        )
        self.secondary_manager = BrowserManager(
            secondary_runtime,
            self.logger,
            window_rect=right_rect.as_tuple(),
        )

        try:
            primary_driver = self.primary_manager.start()
            secondary_driver = self.secondary_manager.start()
            self.secondary_driver = secondary_driver
            secondary_driver.get(self.secondary_url)
            self.logger.info(
                "[BROWSER] Split layout: Stripchat left (%sx%s), Chaturbate right (%sx%s)",
                left_rect.width,
                left_rect.height,
                right_rect.width,
                right_rect.height,
            )
            self.logger.info(
                "[BROWSER] Separate persistent profiles are active; sign in manually "
                "in each site window"
            )
            return primary_driver
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        # Close both sessions even if cleanup of one of them fails.
        managers = (self.secondary_manager, self.primary_manager)
        first_error: Exception | None = None
        for manager in managers:
            if manager is None:
                continue
            try:
                manager.close()
            except Exception as exc:
                if first_error is None:
                    first_error = exc
                self.logger.warning(
                    "[BROWSER] Could not close one browser session: %s",
                    type(exc).__name__,
                )
        self.secondary_driver = None
        if first_error is not None:
            raise first_error
