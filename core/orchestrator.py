"""Coordinate both independent platform sessions and shared safety pauses."""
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
        scenario = self.registry.create_scenario(runtime.scenario)
        primary_driver = self.browser_manager.start()
        diagnostics = DiagnosticsCollector(self.config, self.logger)
        primary_platform = self.registry.create_platform(runtime.platform)
        primary_context = ExecutionContext(
            config=self.config, driver=primary_driver, logger=self.logger,
            diagnostics=diagnostics,
        )

        secondary_platform = None
        secondary_context = None
        if runtime.dual_browser_enabled:
            secondary_manager = getattr(self.browser_manager, "secondary_manager", None)
            secondary_driver = getattr(secondary_manager, "driver", None)
            if secondary_driver is None:
                raise RuntimeError("Chaturbate browser window did not start")
            secondary_platform = self.registry.create_platform(runtime.secondary_platform)
            secondary_context = ExecutionContext(
                config=self.config, driver=secondary_driver, logger=self.logger,
                diagnostics=diagnostics,
            )
            primary_platform.initialize(primary_context)
            secondary_platform.initialize(secondary_context)

            def gate_watchdog() -> bool:
                return bool(
                    primary_platform.has_manual_gate(primary_context)
                    or secondary_platform.has_manual_gate(secondary_context)
                )

            primary_context.gate_watchdog = gate_watchdog
            secondary_context.gate_watchdog = gate_watchdog

        completed = False
        try:
            diagnostics.start()
            self.logger.info("Starting platform=%s scenario=%s", runtime.platform, runtime.scenario)
            if not runtime.dual_browser_enabled:
                primary_platform.initialize(primary_context)

            primary_result = scenario.execute(primary_context, primary_platform)
            results = {"platform": runtime.platform, "primary": primary_result}

            if secondary_platform is not None and secondary_context is not None:
                self.logger.info(
                    "[DUAL] Running the same inspection scenario on %s; both windows remain open",
                    runtime.secondary_platform,
                )
                secondary_result = scenario.execute(secondary_context, secondary_platform)
                results["secondary"] = secondary_result
                results["platform_results"] = {
                    runtime.platform: primary_result,
                    runtime.secondary_platform: secondary_result,
                }

            self.logger.info("[DONE] All configured platform inspections completed")
            completed = True
            report_info = diagnostics.finish(primary_context, result=results)
            if report_info:
                results["diagnostics"] = report_info
            return results
        except Exception as exc:
            diagnostics.finish(primary_context, error=exc)
            raise
        finally:
            if completed and runtime.manual_review_pause:
                try:
                    print("\n[REVIEW] Both browser windows are still open. Press Enter to close both sessions.")
                    input()
                except EOFError:
                    self.logger.warning("No interactive terminal available; closing both browser sessions")
            self.browser_manager.close()
