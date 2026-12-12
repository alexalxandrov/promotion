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

# Message drafts are shown to the operator for individual approval before sending.
CHAT_MESSAGE_TEMPLATES = (
    "Hi everyone! How's your day going? 😊",
    "Hello everyone! Hope you're having a great time here.",
    "Nice to see you all! What's everyone up to today?",
    "Welcome everyone! Hope you're enjoying the room.",
)
# Delay between operator-approved messages within the same room visit.
# When more gaps are needed, the last configured interval is reused.
MESSAGE_INTERVALS_SECONDS = (5, 10)
STRIPCHAT_CHAT_SEND_ENABLED = True
CHATURBATE_CHAT_SEND_ENABLED = True
# Maximum public-chat send attempts per room; the adapter enforces the documented 2-4 range.
MAX_PUBLIC_MESSAGES_PER_ROOM = 2


def build_registry() -> Registry:
    registry = Registry()
    registry.register_platform(
        "stripchat",
        lambda: StripchatAdapter(
            continue_button_text=CONTINUE_BUTTON_TEXTS,
            chat_message_templates=(
                CHAT_MESSAGE_TEMPLATES if STRIPCHAT_CHAT_SEND_ENABLED else ()
            ),
            max_public_messages_per_room=MAX_PUBLIC_MESSAGES_PER_ROOM,
            message_intervals_seconds=MESSAGE_INTERVALS_SECONDS,
        ),
    )
    registry.register_platform(
        "chaturbate",
        lambda: ChaturbateAdapter(
            continue_button_text=CONTINUE_BUTTON_TEXTS,
            chat_message_templates=(
                CHAT_MESSAGE_TEMPLATES if CHATURBATE_CHAT_SEND_ENABLED else ()
            ),
            max_public_messages_per_room=MAX_PUBLIC_MESSAGES_PER_ROOM,
            message_intervals_seconds=MESSAGE_INTERVALS_SECONDS,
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
