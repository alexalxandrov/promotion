"""Selenium WebDriver lifecycle management."""
from __future__ import annotations

from selenium import webdriver
from selenium.webdriver.chrome.options import Options as ChromeOptions
from selenium.webdriver.firefox.options import Options as FirefoxOptions
from selenium.webdriver.remote.webdriver import WebDriver

from core.config import RuntimeConfig


class BrowserManager:
    def __init__(self, config: RuntimeConfig, logger):
        self.config = config
        self.logger = logger
        self.driver: WebDriver | None = None

    def start(self) -> WebDriver:
        if self.driver is not None:
            return self.driver

        if self.config.browser == "chrome":
            options = ChromeOptions()
            if self.config.headless:
                options.add_argument("--headless=new")
            options.add_argument("--window-size=1440,1000")
            driver = webdriver.Chrome(options=options)
        else:
            options = FirefoxOptions()
            if self.config.headless:
                options.add_argument("-headless")
            driver = webdriver.Firefox(options=options)

        driver.set_page_load_timeout(self.config.page_load_timeout)
        driver.implicitly_wait(self.config.implicit_wait)
        self.driver = driver
        self.logger.info("Browser started: %s", self.config.browser)
        return driver

    def close(self) -> None:
        if self.driver is not None:
            try:
                self.driver.quit()
                self.logger.info("Browser session closed")
            finally:
                self.driver = None
