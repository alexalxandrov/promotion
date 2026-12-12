"""Shared objects passed to platform adapters and scenarios."""
from dataclasses import dataclass
from typing import Any

from core.config import AppConfig
from selenium.webdriver.remote.webdriver import WebDriver


@dataclass
class ExecutionContext:
    config: AppConfig
    driver: WebDriver
    logger: Any
    diagnostics: Any = None
    gate_watchdog: Any = None
    stop_event: Any = None
    monitor: Any = None
