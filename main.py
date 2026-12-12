"""Single entry point for promotion.

Run with: python main.py
Runtime selection is read from config/settings.yaml.
"""
from __future__ import annotations

import sys

from core.browser import BrowserManager
from core.config import load_config
from core.dual_browser import DualBrowserManager
from core.logger import configure_logging
from core.orchestrator import Orchestrator
from core.registry import Registry
from platforms.stripchat.adapter import StripchatAdapter
from platforms.chaturbate.adapter import ChaturbateAdapter
from scenarios.inspect_interface import InspectInterfaceScenario


# Match only one of these exact visible labels. Protective/access gates remain manual.
CONTINUE_BUTTON_TEXTS = (
    "Continue",
    "Continue to site",
    "Next",
)

# Three distinct public-chat templates. Two are selected in random order per run.
CHAT_MESSAGE_TEMPLATES = (
    "Hi everyone! How's your day going? 😊",
    "Hello everyone! Hope you're having a great time here.",
    "Nice to see you all! What's everyone up to today?",
)
STRIPCHAT_CHAT_SEND_ENABLED = True
CHATURBATE_CHAT_SEND_ENABLED = True
# Independent limit for each platform worker. The scenario continues room rotation
# after this cap is reached, but does not send more messages during the same run.
MAX_PUBLIC_MESSAGES_PER_PLATFORM_RUN = 2


def build_registry() -> Registry:
    registry = Registry()
    registry.register_platform(
        "stripchat",
        lambda: StripchatAdapter(
            continue_button_text=CONTINUE_BUTTON_TEXTS,
            chat_message_templates=(
                CHAT_MESSAGE_TEMPLATES if STRIPCHAT_CHAT_SEND_ENABLED else ()
            ),
            max_public_messages_per_run=MAX_PUBLIC_MESSAGES_PER_PLATFORM_RUN,
        ),
    )
    registry.register_platform(
        "chaturbate",
        lambda: ChaturbateAdapter(
            continue_button_text=CONTINUE_BUTTON_TEXTS,
            chat_message_templates=(
                CHAT_MESSAGE_TEMPLATES if CHATURBATE_CHAT_SEND_ENABLED else ()
            ),
            max_public_messages_per_run=MAX_PUBLIC_MESSAGES_PER_PLATFORM_RUN,
        ),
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
        if config.runtime.dual_browser_enabled:
            browser_manager = DualBrowserManager(config, logger)
            logger.info(
                "Dual-window mode enabled: %s left, %s right",
                config.runtime.platform,
                config.runtime.secondary_platform,
            )
        else:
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

# Optional pacing reference for a future one-room sequence (documentation only).
# These intervals are not applied by the current room-inspection flow.
# MESSAGE_INTERVALS_SECONDS = [
#     45,  # pause between message 1 and message 2
#     60,  # pause between message 2 and message 3
# ]
