"""Single entry point for promotion.

Run with: python main.py
Runtime selection is read from config/settings.yaml.
"""
from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

from core.browser import BrowserManager
from core.config import load_config
from core.dual_browser import DualBrowserManager
from core.logger import configure_logging
from core.orchestrator import Orchestrator
from core.registry import Registry
from platforms.stripchat.adapter import StripchatAdapter
from monitor.state import MonitorState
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
# Maximum public-chat send attempts in each individual room.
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
        ),
    )
    registry.register_scenario("inspect", InspectInterfaceScenario)
    return registry



def _start_monitor(state_file: Path, logger):
    """Start the optional desktop overlay in an isolated Qt process."""
    if not sys.platform.startswith("linux") or not os.environ.get("DISPLAY"):
        return None
    try:
        if importlib.util.find_spec("PySide6") is None:
            logger.info("[MONITOR] PySide6 is unavailable; continuing without overlay")
            return None
        log_path = state_file.parent / "monitor.log"
        log_stream = log_path.open("a", encoding="utf-8")
        try:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "monitor.dashboard",
                    "--state-file",
                    str(state_file),
                ],
                cwd=Path(__file__).resolve().parent,
                env=os.environ.copy(),
                stdin=subprocess.DEVNULL,
                stdout=log_stream,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        finally:
            log_stream.close()
        logger.info("[MONITOR] Desktop overlay process started (pid=%s)", process.pid)
        return process
    except Exception as exc:
        logger.warning("[MONITOR] Could not start desktop overlay: %s", type(exc).__name__)
        return None


def _stop_monitor(process) -> None:
    """Stop the overlay child process without affecting the promotion run."""
    if process is None or process.poll() is not None:
        return
    try:
        process.terminate()
        process.wait(timeout=1.5)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=1.0)
    except OSError:
        # The child may have exited between poll() and terminate().
        return


def main() -> int:
    browser_manager = None
    monitor_state = None
    monitor_process = None
    try:
        config = load_config()
        logger = configure_logging(config.log_level)
        logger.info("Starting %s", config.name)

        state_file = Path(__file__).resolve().parent / "logs" / "monitor_state.json"
        try:
            monitor_state = MonitorState(state_file)
            monitor_process = _start_monitor(state_file, logger)
        except Exception as exc:
            logger.warning("[MONITOR] State bridge unavailable: %s", type(exc).__name__)
            monitor_state = None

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
            monitor=monitor_state,
        )
        result = orchestrator.run()
        if monitor_state is not None:
            monitor_state.update(status="FINISHED")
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
        if monitor_state is not None:
            monitor_state.update(status="STOPPED")
        print("\nInterrupted by user.", file=sys.stderr)
        return 130
    except Exception as exc:
        if monitor_state is not None:
            monitor_state.update(status="ERROR")
        if browser_manager is not None:
            browser_manager.close()
        print(f"ERROR: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    finally:
        _stop_monitor(monitor_process)


if __name__ == "__main__":
    raise SystemExit(main())


MESSAGE_INTERVALS_SECONDS = [
    5,  # pause between message 1 and message 2
   10,  # pause between message 2 and message 3
]
