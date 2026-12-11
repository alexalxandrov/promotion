"""Coordinate parallel inspections with independent protective-gate stops."""
from __future__ import annotations

from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from threading import Event

from collectors.diagnostics import DiagnosticsCollector
from core.context import ExecutionContext
from core.dual_gate import DualGateCoordinator, PlatformGateDetected
from core.safety import validate_scenario


class Orchestrator:
    def __init__(self, config, registry, browser_manager, logger):
        self.config = config
        self.registry = registry
        self.browser_manager = browser_manager
        self.logger = logger

    @staticmethod
    def _gate_stop_result(context, gate: PlatformGateDetected) -> dict:
        try:
            url = str(context.driver.current_url or "")
            url = url.split("?", 1)[0].split("#", 1)[0]
        except Exception:
            url = "unavailable"
        return {
            "room_inspection": {
                "status": "stopped_by_protective_or_access_gate",
                "url": url,
                "chat_ui": None,
                "message_contents_read": False,
                "messages_sent": 0,
            },
            "room_batch": {"status": "stopped_by_protective_or_access_gate"},
            "access_gate": {
                "platform": gate.platform_name,
                "reason": gate.reason,
            },
            "messages_sent": 0,
        }

    @staticmethod
    def _wait_for_manual_review(logger) -> None:
        """Keep browser sessions alive until the operator has reviewed the public-room drafts."""
        logger.info(
            "[MANUAL REVIEW] Browser windows remain open. Review each public chat; "
            "send manually in the browser, then press Enter here to close both windows."
        )
        try:
            input(
                "\n[MANUAL REVIEW] Press Enter after reviewing the open browser windows..."
            )
        except EOFError:
            logger.warning(
                "[MANUAL REVIEW] No interactive terminal input is available; "
                "browser windows will now close."
            )

    def run(self) -> dict:
        runtime = self.config.runtime
        stop_event = Event()
        validate_scenario(runtime.scenario)
        scenario = self.registry.create_scenario(runtime.scenario)
        primary_driver = self.browser_manager.start()
        diagnostics = DiagnosticsCollector(self.config, self.logger)
        primary_platform = self.registry.create_platform(runtime.platform)
        primary_context = ExecutionContext(
            config=self.config, driver=primary_driver, logger=self.logger,
            diagnostics=diagnostics, stop_event=stop_event,
        )
        primary_context.platform_name = runtime.platform

        secondary_platform = None
        secondary_context = None
        coordinator = None
        if runtime.dual_browser_enabled:
            secondary_manager = getattr(self.browser_manager, "secondary_manager", None)
            secondary_driver = getattr(secondary_manager, "driver", None)
            if secondary_driver is None:
                raise RuntimeError("Chaturbate browser window did not start")
            secondary_platform = self.registry.create_platform(runtime.secondary_platform)
            secondary_context = ExecutionContext(
                config=self.config, driver=secondary_driver, logger=self.logger,
                diagnostics=diagnostics, stop_event=stop_event,
            )
            secondary_context.platform_name = runtime.secondary_platform

            # Initialize both independent sessions before starting either worker.
            primary_platform.initialize(primary_context)
            secondary_platform.initialize(secondary_context)
            coordinator = DualGateCoordinator(
                (runtime.platform, runtime.secondary_platform), self.logger
            )
            primary_context.coordinated_gate_watchdog = True
            primary_context.gate_watchdog = (
                lambda: coordinator.wait_if_needed(primary_context, primary_platform)
            )
            secondary_context.coordinated_gate_watchdog = True
            secondary_context.gate_watchdog = (
                lambda: coordinator.wait_if_needed(secondary_context, secondary_platform)
            )

        completed = False
        try:
            diagnostics.start()
            self.logger.info(
                "Starting platform=%s scenario=%s",
                runtime.platform, runtime.scenario,
            )
            if secondary_platform is None:
                primary_platform.initialize(primary_context)
                try:
                    primary_result = scenario.execute(primary_context, primary_platform)
                except PlatformGateDetected as gate:
                    self.logger.warning(
                        "[ACCESS GATE] %s inspection ended without a terminal prompt",
                        gate.platform_name,
                    )
                    primary_result = self._gate_stop_result(primary_context, gate)
                results = {"platform": runtime.platform, "primary": primary_result}
            else:
                self.logger.info(
                    "[DUAL] Running the same inspection scenario concurrently on %s and %s",
                    runtime.platform, runtime.secondary_platform,
                )

                def execute_worker(context, platform):
                    try:
                        return scenario.execute(context, platform)
                    except PlatformGateDetected as gate:
                        self.logger.warning(
                            "[ACCESS GATE] %s worker stopped; the other platform continues",
                            gate.platform_name,
                        )
                        return self._gate_stop_result(context, gate)
                    except BaseException as exc:
                        coordinator.abort(exc)
                        raise

                with ThreadPoolExecutor(
                    max_workers=2, thread_name_prefix="platform-inspection"
                ) as executor:
                    try:
                        primary_future = executor.submit(
                            execute_worker, primary_context, primary_platform
                        )
                        secondary_future = executor.submit(
                            execute_worker, secondary_context, secondary_platform
                        )
                        futures = (primary_future, secondary_future)
                        done, _ = wait(futures, return_when=FIRST_EXCEPTION)
                        failed = next(
                            (future for future in done if future.exception() is not None),
                            None,
                        )
                        if failed is not None:
                            coordinator.abort(failed.exception())
                        # The executor joins both workers; an unexpected failure
                        # is propagated to the peer at its next safety checkpoint.
                        primary_result = primary_future.result()
                        secondary_result = secondary_future.result()
                    except KeyboardInterrupt:
                        # This handler must cover wait() as well as future.result():
                        # in a continuous run both workers normally stay active.
                        stop_event.set()
                        self.logger.info(
                            "[STOP] Ctrl+C received; asking both platform workers to stop cleanly"
                        )
                        raise

                results = {
                    "platform": runtime.platform,
                    "primary": primary_result,
                    "secondary": secondary_result,
                    "platform_results": {
                        runtime.platform: primary_result,
                        runtime.secondary_platform: secondary_result,
                    },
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
            stop_event.set()
            if completed and runtime.manual_review_pause:
                self._wait_for_manual_review(self.logger)
            self.browser_manager.close()
