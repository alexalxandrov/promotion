"""Load and validate application configuration."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


ROOT_DIR = Path(__file__).resolve().parent.parent
SETTINGS_FILE = ROOT_DIR / "config" / "settings.yaml"
PLATFORMS_FILE = ROOT_DIR / "config" / "platforms.yaml"


@dataclass(frozen=True)
class RuntimeConfig:
    platform: str
    scenario: str
    browser: str
    headless: bool
    page_load_timeout: int
    implicit_wait: int
    explicit_wait: int
    browser_binary: str | None = None
    driver_path: str | None = None
    page_load_strategy: str = "none"
    manual_review_pause: bool = True


@dataclass(frozen=True)
class InspectionConfig:
    max_links: int
    max_controls: int
    save_screenshot: bool
    dynamic_wait: int = 25
    max_room_candidates: int = 60
    allow_single_room_open: bool = True
    preferred_room_url: str | None = None
    landing_page_timeout: int = 180
    room_discovery_timeout: int = 180
    room_load_timeout: int = 300


@dataclass(frozen=True)
class DiagnosticsConfig:
    enabled: bool = True
    retain_local_runs: int = 5


@dataclass(frozen=True)
class AppConfig:
    name: str
    log_level: str
    runtime: RuntimeConfig
    inspection: InspectionConfig
    diagnostics: DiagnosticsConfig
    platforms: dict[str, dict[str, Any]]


def _read_yaml(path: Path) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(f"Configuration file not found: {path}")
    with path.open("r", encoding="utf-8") as stream:
        data = yaml.safe_load(stream) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Top-level YAML value must be a mapping: {path}")
    return data


def load_config() -> AppConfig:
    settings = _read_yaml(SETTINGS_FILE)
    platform_data = _read_yaml(PLATFORMS_FILE)

    app = settings.get("app", {})
    runtime = settings.get("runtime", {})
    inspection = settings.get("inspection", {})
    diagnostics = settings.get("diagnostics", {})
    platforms = platform_data.get("platforms", {})

    required_runtime = ("platform", "scenario", "browser")
    missing = [key for key in required_runtime if not runtime.get(key)]
    if missing:
        raise ValueError(f"Missing runtime settings: {', '.join(missing)}")

    if runtime["browser"].lower() not in {"chrome", "firefox"}:
        raise ValueError("runtime.browser must be 'chrome' or 'firefox'")

    page_load_strategy = str(runtime.get("page_load_strategy", "none")).lower()
    if page_load_strategy not in {"normal", "eager", "none"}:
        raise ValueError(
            "runtime.page_load_strategy must be 'normal', 'eager' or 'none'"
        )

    platform_name = str(runtime["platform"]).lower()
    if platform_name not in platforms:
        raise ValueError(f"Unknown platform configured: {platform_name}")
    if not platforms[platform_name].get("enabled", False):
        raise ValueError(f"Platform is disabled in config: {platform_name}")

    browser_binary = runtime.get("browser_binary")
    driver_path = runtime.get("driver_path")

    return AppConfig(
        name=str(app.get("name", "promotion")),
        log_level=str(app.get("log_level", "INFO")).upper(),
        runtime=RuntimeConfig(
            platform=platform_name,
            scenario=str(runtime["scenario"]).lower(),
            browser=str(runtime["browser"]).lower(),
            headless=bool(runtime.get("headless", False)),
            page_load_timeout=max(60, int(runtime.get("page_load_timeout", 60))),
            implicit_wait=max(60, int(runtime.get("implicit_wait", 60))),
            explicit_wait=max(60, int(runtime.get("explicit_wait", 60))),
            browser_binary=str(browser_binary) if browser_binary else None,
            driver_path=str(driver_path) if driver_path else None,
            page_load_strategy=page_load_strategy,
            manual_review_pause=bool(runtime.get("manual_review_pause", True)),
        ),
        inspection=InspectionConfig(
            max_links=max(1, int(inspection.get("max_links", 120))),
            max_controls=max(1, int(inspection.get("max_controls", 150))),
            save_screenshot=bool(inspection.get("save_screenshot", True)),
            dynamic_wait=max(60, int(inspection.get("dynamic_wait", 60))),
            max_room_candidates=max(
                1, int(inspection.get("max_room_candidates", 60))
            ),
            allow_single_room_open=bool(
                inspection.get("allow_single_room_open", True)
            ),
            preferred_room_url=(
                str(inspection.get("preferred_room_url")).strip()
                if inspection.get("preferred_room_url") else None
            ),
            landing_page_timeout=max(
                60, int(inspection.get("landing_page_timeout", 60))
            ),
            room_discovery_timeout=max(
                60, int(inspection.get("room_discovery_timeout", 60))
            ),
            room_load_timeout=max(
                60, int(inspection.get("room_load_timeout", 60))
            ),
        ),
        diagnostics=DiagnosticsConfig(
            enabled=bool(diagnostics.get("enabled", True)),
            retain_local_runs=max(1, int(diagnostics.get("retain_local_runs", 5))),
        ),
        platforms=platforms,
    )
