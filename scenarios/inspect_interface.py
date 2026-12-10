"""Inspect a dynamic public page without waiting for every network request."""
from __future__ import annotations

import json
import time
from pathlib import Path

from selenium.common.exceptions import WebDriverException


class InspectInterfaceScenario:
    name = "inspect"

    @staticmethod
    def _wait_for_dom_to_settle(context, phase: str) -> None:
        driver = context.driver
        timeout = context.config.inspection.dynamic_wait
        stable_for = 1.8
        deadline = time.monotonic() + timeout
        previous_signature = None
        unchanged_since = time.monotonic()

        context.logger.info(
            "Waiting up to %s seconds for DOM to settle (%s)",
            timeout,
            phase,
        )

        while time.monotonic() < deadline:
            try:
                snapshot = driver.execute_script(
                    """
                    const body = document.body;
                    return {
                      ready: document.readyState,
                      text: body ? (body.innerText || '').length : 0,
                      links: document.querySelectorAll('a[href]').length,
                      controls: document.querySelectorAll(
                        'button, input, select, textarea, [role="button"], [onclick]'
                      ).length
                    };
                    """
                )
            except WebDriverException as exc:
                context.logger.debug("DOM polling not ready yet: %s", exc)
                time.sleep(0.5)
                continue

            if not snapshot:
                time.sleep(0.5)
                continue

            signature = (
                snapshot.get("ready"),
                snapshot.get("text"),
                snapshot.get("links"),
                snapshot.get("controls"),
            )
            now = time.monotonic()
            if signature != previous_signature:
                previous_signature = signature
                unchanged_since = now
            elif now - unchanged_since >= stable_for:
                context.logger.info(
                    "DOM stable: ready=%s text_chars=%s links=%s controls=%s",
                    snapshot.get("ready"),
                    snapshot.get("text"),
                    snapshot.get("links"),
                    snapshot.get("controls"),
                )
                return

            time.sleep(0.4)

        context.logger.warning(
            "DOM did not fully settle within %s seconds; inspecting current state",
            timeout,
        )

    @staticmethod
    def _print_action_candidates(context, result: dict) -> None:
        candidates = result.get("visible_action_candidates", [])
        context.logger.info(
            "Visible action candidates before manual review: %d",
            len(candidates),
        )
        print("\n[VISIBLE ACTION CANDIDATES]")
        if not candidates:
            print("No visible buttons or clickable elements detected in the current DOM.")
            return

        for index, item in enumerate(candidates, start=1):
            label = (
                item.get("aria_label")
                or item.get("text")
                or item.get("value")
                or item.get("title")
                or item.get("href")
                or item.get("tag")
            )
            print(
                f"{index:02d}. [{item.get('action_type')}] "
                f"{label!r} | enabled={item.get('enabled')} "
                f"| handling={item.get('handling')}"
            )

    @staticmethod
    def _manual_checkpoint(context) -> None:
        if not context.config.runtime.manual_review_pause:
            return

        print(
            "\n[MANUAL CHECKPOINT] Проверьте открытый Chromium. "
            "Если сайт показывает обычный публичный экран продолжения, "
            "можете пройти его вручную. Программа не нажимает Continue и "
            "не подтверждает возраст/CAPTCHA/проверки доступа.\n"
            "После ручного действия вернитесь в терминал и нажмите Enter, "
            "чтобы собрать обновлённый список ссылок и элементов."
        )
        try:
            input("> ")
        except EOFError:
            context.logger.warning(
                "No interactive stdin; skipping manual checkpoint. "
                "Run 'python main.py' in the VS Code integrated terminal "
                "to use the manual pause."
            )

    def execute(self, context, platform) -> dict:
        self._wait_for_dom_to_settle(context, "initial page load")

        before_manual_review = platform.inspect_public_page(context)
        self._print_action_candidates(context, before_manual_review)

        self._manual_checkpoint(context)
        self._wait_for_dom_to_settle(context, "after manual review")

        result = platform.inspect_public_page(context)
        result["before_manual_review"] = {
            "title": before_manual_review.get("title", ""),
            "url": before_manual_review.get("url", ""),
            "visible_action_candidates": before_manual_review.get(
                "visible_action_candidates", []
            ),
        }

        if context.config.inspection.save_screenshot:
            output_dir = Path(__file__).resolve().parent.parent / "logs"
            output_dir.mkdir(parents=True, exist_ok=True)
            screenshot = output_dir / "public-page.png"
            try:
                if context.driver.save_screenshot(str(screenshot)):
                    result["screenshot"] = str(screenshot)
            except WebDriverException as exc:
                context.logger.warning("Could not save screenshot: %s", exc)

        context.logger.info(
            "Inspection: title=%r links=%d controls=%d visible_actions=%d",
            result.get("title", ""),
            len(result.get("links", [])),
            len(result.get("controls", [])),
            len(result.get("visible_action_candidates", [])),
        )
        context.logger.info(
            "Inspection result:\n%s",
            json.dumps(result, ensure_ascii=False, indent=2),
        )
        return result
