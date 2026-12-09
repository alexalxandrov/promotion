"""Inspect the currently loaded public platform page."""
from __future__ import annotations

import json
from pathlib import Path

from selenium.common.exceptions import TimeoutException
from selenium.webdriver.support.ui import WebDriverWait


class InspectInterfaceScenario:
    name = "inspect"

    def execute(self, context, platform) -> dict:
        try:
            WebDriverWait(
                context.driver, context.config.runtime.explicit_wait
            ).until(lambda driver: bool(driver.title or driver.find_elements("tag name", "body")))
        except TimeoutException:
            context.logger.warning("Page did not reach the expected ready state in time")

        result = platform.inspect_public_page(context)

        if context.config.inspection.save_screenshot:
            output_dir = Path(__file__).resolve().parent.parent / "logs"
            output_dir.mkdir(parents=True, exist_ok=True)
            screenshot = output_dir / "public-page.png"
            if context.driver.save_screenshot(str(screenshot)):
                result["screenshot"] = str(screenshot)

        context.logger.info(
            "Inspection: title=%r links=%d controls=%d",
            result.get("title", ""),
            len(result.get("links", [])),
            len(result.get("controls", [])),
        )
        context.logger.info("Inspection result:\n%s", json.dumps(result, ensure_ascii=False, indent=2))
        return result
