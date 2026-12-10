"""Single entry point for promotion.

Run with: python main.py
Runtime selection is read from config/settings.yaml.
"""
from __future__ import annotations

import sys

from core.browser import BrowserManager
from core.config import load_config
from core.logger import configure_logging
from core.orchestrator import Orchestrator
from core.registry import Registry
from platforms.bongacams.adapter import BongaCamsAdapter
from scenarios.inspect_interface import InspectInterfaceScenario


# Add two or more phrases that should trigger a mirror switch.
# Matching is case-insensitive and checks the page title + visible body text.
# Example:
#     "stream is offline",
#     "room is unavailable",
PAGE_KEYWORDS: tuple[str, ...] = (
    # "your phrase 1",
    # "your phrase 2",
)


def build_registry() -> Registry:
    registry = Registry()
    registry.register_platform(
        "bongacams",
        lambda: BongaCamsAdapter(page_keywords=PAGE_KEYWORDS),
    )
    registry.register_scenario("inspect", InspectInterfaceScenario)
    return registry


def main() -> int:
    browser_manager = None
    try:
        config = load_config()
        logger = configure_logging(config.log_level)
        logger.info("Starting %s", config.name)

        registry = build_registry()
        browser_manager = BrowserManager(config.runtime, logger)
        orchestrator = Orchestrator(
            config=config,
            registry=registry,
            browser_manager=browser_manager,
            logger=logger,
        )
        result = orchestrator.run()
        room_inspection = result.get("room_inspection") or {}
        final_url = (
            room_inspection.get("url")
            or result.get("room_navigation_url")
            or result.get("url")
            or "unknown"
        )
        logger.info(
            "Finished. Platform=%s URL=%s",
            result.get("platform"),
            final_url,
        )
        return 0
    except KeyboardInterrupt:
        print("\nInterrupted by user.", file=sys.stderr)
        return 130
    except Exception as exc:
        if browser_manager is not None:
            browser_manager.close()
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
