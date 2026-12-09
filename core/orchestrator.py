"""Coordinate configuration, browser, adapter and scenario."""
from __future__ import annotations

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

        context = ExecutionContext(
            config=self.config,
            driver=driver,
            logger=self.logger,
        )
        self.logger.info(
            "Starting platform=%s scenario=%s",
            runtime.platform,
            runtime.scenario,
        )

        try:
            platform.initialize(context)
            result = scenario.execute(context, platform)
            self.logger.info("Scenario completed")
            return result
        finally:
            self.browser_manager.close()
