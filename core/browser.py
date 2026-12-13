"""Selenium WebDriver lifecycle management."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

from selenium import webdriver
from selenium.common.exceptions import NoSuchDriverException, WebDriverException
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.chrome.service import Service as ChromeService
from selenium.webdriver.firefox.options import Options as FirefoxOptions
from selenium.webdriver.remote.webdriver import WebDriver

from core.config import RuntimeConfig


class BrowserManager:
    def __init__(
        self,
        config: RuntimeConfig,
        logger,
        window_rect: tuple[int, int, int, int] | None = None,
    ):
        self.config = config
        self.logger = logger
        self.window_rect = window_rect
        self.driver: WebDriver | None = None

    @staticmethod
    def _find_chromium_binary() -> str | None:
        for name in (
            "google-chrome",
            "google-chrome-stable",
            "chrome",
            "chromium",
            "chromium-browser",
        ):
            binary = shutil.which(name)
            if binary:
                return binary
        return None

    @staticmethod
    def _window_class_for_platform(platform: str) -> str:
        """Give each Promotion browser a stable, independently matchable X11 WM_CLASS."""
        normalized = str(platform or "unknown").strip().lower()
        safe_name = "".join(
            character if character.isalnum() or character in "-_" else "-"
            for character in normalized
        )
        return f"promotion-{safe_name or 'browser'}"

    def _start_chrome(self) -> WebDriver:
        options = ChromeOptions()
        options.page_load_strategy = self.config.page_load_strategy
        if sys.platform.startswith("linux") and os.environ.get("DISPLAY"):
            window_class = self._window_class_for_platform(self.config.platform)
            options.add_argument(f"--class={window_class}")
            self.logger.info(
                "[BROWSER] X11 window class: %s (KWin rules can target this browser only)",
                window_class,
            )
        if self.config.headless:
            options.add_argument("--headless=new")
        if self.window_rect:
            x, y, width, height = self.window_rect
            options.add_argument(f"--window-size={width},{height}")
            options.add_argument(f"--window-position={x},{y}")
        else:
            options.add_argument("--window-size=1440,1000")
        options.add_argument("--no-proxy-server")
        options.add_argument("--lang=en-US")
        if self.config.chrome_user_data_dir:
            profile_dir = Path(self.config.chrome_user_data_dir).expanduser()
            profile_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            if os.name == "posix":
                os.chmod(profile_dir, 0o700)
            profile_path = profile_dir.resolve()
            options.add_argument(f"--user-data-dir={profile_path}")
            self.logger.info("[BROWSER] Persistent Chrome profile: %s", profile_path)
        options.add_experimental_option(
            "prefs",
            {
                "intl.accept_languages": "en-US,en",
                "translate": {"enabled": False},
            },
        )
        self.logger.info("[BROWSER] Preferred interface language: English (en-US)")

        browser_binary = self.config.browser_binary or self._find_chromium_binary()
        if browser_binary:
            if not Path(browser_binary).is_file():
                raise FileNotFoundError(
                    f"Configured browser_binary does not exist: {browser_binary}"
                )
            options.binary_location = browser_binary
            self.logger.info("Using browser binary: %s", browser_binary)

        driver_path = self.config.driver_path or shutil.which("chromedriver")
        try:
            if driver_path:
                if not Path(driver_path).is_file():
                    raise FileNotFoundError(
                        f"Configured driver_path does not exist: {driver_path}"
                    )
                self.logger.info("Using ChromeDriver: %s", driver_path)
                return webdriver.Chrome(
                    service=ChromeService(executable_path=driver_path),
                    options=options,
                )

            self.logger.info(
                "ChromeDriver was not found on PATH; trying Selenium Manager"
            )
            return webdriver.Chrome(options=options)
        except NoSuchDriverException as exc:
            raise RuntimeError(
                "Selenium could not obtain ChromeDriver. On Parrot OS, install "
                "the browser and its matching driver with: "
                "'sudo apt update && sudo apt install chromium chromium-driver'."
            ) from exc

    def start(self) -> WebDriver:
        if self.driver is not None:
            return self.driver

        if self.config.browser == "chrome":
            driver = self._start_chrome()
        else:
            options = FirefoxOptions()
            options.page_load_strategy = self.config.page_load_strategy
            options.set_preference("network.proxy.type", 0)
            options.set_preference("intl.accept_languages", "en-US,en")
            options.set_preference("general.useragent.locale", "en-US")
            if self.config.headless:
                options.add_argument("-headless")
            driver = webdriver.Firefox(options=options)

        driver.set_page_load_timeout(self.config.page_load_timeout)
        driver.set_script_timeout(self.config.page_load_timeout)
        driver.implicitly_wait(self.config.implicit_wait)
        if self.window_rect:
            x, y, width, height = self.window_rect
            try:
                driver.set_window_rect(x=x, y=y, width=width, height=height)
                actual = driver.get_window_rect()
                requested = {"x": x, "y": y, "width": width, "height": height}
                if any(actual.get(key) != value for key, value in requested.items()):
                    self.logger.warning(
                        "[BROWSER] Desktop changed requested window geometry: requested=%s actual=%s",
                        requested,
                        actual,
                    )
                else:
                    self.logger.info("[BROWSER] Window geometry confirmed: %s", actual)
            except WebDriverException as exc:
                # Some Wayland compositors ignore client-requested window geometry.
                self.logger.warning(
                    "[BROWSER] Could not apply/verify requested window geometry: %s",
                    type(exc).__name__,
                )
        self.driver = driver
        self.logger.info(
            "[BROWSER] Started: %s (page_load_strategy=%s, locale=en-US)",
            self.config.browser,
            self.config.page_load_strategy,
        )
        return driver

    def close(self) -> None:
        if self.driver is not None:
            try:
                self.driver.quit()
                self.logger.info("Browser session closed")
            except WebDriverException as exc:
                # A page or a manual action may already have closed the last window.
                # Cleanup must not hide the actual inspection result/error.
                self.logger.warning(
                    "[BROWSER] Session was already unavailable during shutdown: %s",
                    type(exc).__name__,
                )
            finally:
                self.driver = None
