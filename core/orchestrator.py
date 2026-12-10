"""Coordinate configuration, browser, adapter, scenario and diagnostics."""
from __future__ import annotations

from collectors.diagnostics import DiagnosticsCollector
from core.context import ExecutionContext
from core.safety import validate_scenario


class Orchestrator:
    def __init__(self, config, registry, browser_manager, logger):
        self.config = config
        self.registry = registry
        self.browser_manager = browser_manager
        self.logger = logger

    def run(self) -> dict:
        runtime = self.config.runtime
        validate_scenario(runtime.scenario)

        platform = self.registry.create_platform(runtime.platform)
        scenario = self.registry.create_scenario(runtime.scenario)
        driver = self.browser_manager.start()

        diagnostics = DiagnosticsCollector(self.config, self.logger)
        context = ExecutionContext(
            config=self.config,
            driver=driver,
            logger=self.logger,
            diagnostics=diagnostics,
        )

        completed = False
        try:
            diagnostics.start()
            self.logger.info(
                "Starting platform=%s scenario=%s",
                runtime.platform,
                runtime.scenario,
            )
            platform.initialize(context)
            result = scenario.execute(context, platform)
            self.logger.info("[DONE] Inspection scenario completed successfully")
            completed = True

            report_info = diagnostics.finish(context, result=result)
            if report_info:
                result["diagnostics"] = report_info
            return result
        except Exception as exc:
            diagnostics.finish(context, error=exc)
            raise
        finally:
            if completed and runtime.manual_review_pause:
                try:
                    print(
                        "\n[REVIEW] Inspection finished. The browser is still open "
                        "for visual review. Press Enter to close it."
                    )
                    input()
                except EOFError:
                    self.logger.warning(
                        "No interactive terminal available; closing browser automatically"
                    )
            self.browser_manager.close()
