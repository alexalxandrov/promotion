"""Coordinate platform inspections after a fail-closed account preflight."""
from __future__ import annotations

from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from threading import Event
import time

from collectors.diagnostics import DiagnosticsCollector
from core.account_preflight import AUTHENTICATED, AccountPreflight
from core.context import ExecutionContext
from core.dual_gate import DualGateCoordinator, PlatformGateDetected
from core.safety import validate_scenario


class Orchestrator:
    def __init__(self, config, registry, browser_manager, logger, monitor=None):
        self.config = config
        self.registry = registry
        self.browser_manager = browser_manager
        self.logger = logger
        self.monitor = monitor

    def _monitor_update(self, **values) -> None:
        if self.monitor is None:
            return
        try:
            self.monitor.update(**values)
        except Exception as exc:
            self.logger.debug("[MONITOR] Snapshot update failed: %s", type(exc).__name__)

    def _monitor_browser(self, platform_name: str, driver) -> None:
        if self.monitor is None:
            return
        service = getattr(driver, "service", None)
        process = getattr(service, "process", None)
        driver_pid = getattr(process, "pid", None)
        try:
            self.monitor.update_browser(
                platform_name,
                started_at=time.time(),
                driver_pid=driver_pid,
            )
        except Exception as exc:
            self.logger.debug("[MONITOR] Browser snapshot failed: %s", type(exc).__name__)

    @staticmethod
    def _monitor_account_status(report: dict) -> str:
        status = str(report.get("status") or "").strip().lower()
        if status == str(AUTHENTICATED).strip().lower():
            return "ACTIVE"
        if "expired" in status:
            return "SESSION EXPIRED"
        if any(token in status for token in ("unauthenticated", "logged_out", "offline")):
            return "OFFLINE"
        return "UNKNOWN"

    @staticmethod
    def _monitor_message_total(platform_results: dict) -> int | None:
        total = 0
        found = False
        for result in platform_results.values():
            if not isinstance(result, dict):
                continue
            if "messages_sent" in result:
                candidates = (result.get("messages_sent"),)
            else:
                candidates = tuple(
                    nested.get("messages_sent")
                    for key in ("room_inspection", "room_batch")
                    if isinstance((nested := result.get(key)), dict)
                    and "messages_sent" in nested
                )
            for value in candidates:
                try:
                    total += max(0, int(value))
                    found = True
                except (TypeError, ValueError):
                    continue
        if found:
            return total

        # Some scenario results expose confirmed counts as per-room records.
        for result in platform_results.values():
            if not isinstance(result, dict):
                continue
            room_records = result.get("room_attempts")
            if not isinstance(room_records, list):
                for key in ("room_inspection", "room_batch"):
                    nested = result.get(key)
                    if isinstance(nested, dict):
                        room_records = nested.get("room_attempts")
                        if isinstance(room_records, list):
                            break
            if isinstance(room_records, list):
                for record in room_records:
                    if not isinstance(record, dict):
                        continue
                    try:
                        total += max(0, int(record.get("messages_sent_confirmed") or 0))
                        found = True
                    except (TypeError, ValueError, OverflowError):
                        continue
        return total if found else None

    @staticmethod
    def _gate_stop_result(context, gate: PlatformGateDetected) -> dict:
        metrics = getattr(context, "performance_metrics", None)
        performance_snapshot = (
            metrics.emit_summary(reason="worker_stopped_by_access_gate")
            if metrics is not None else None
        )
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
            **({"performance_metrics": performance_snapshot} if performance_snapshot is not None else {}),
        }

    @staticmethod
    def _preflight_stop_result(report: dict) -> dict:
        """Return a room-result-compatible record without starting the scenario."""
        return {
            "room_inspection": {
                "status": "skipped_by_account_preflight",
                "url": report.get("url", "unavailable"),
                "chat_ui": None,
                "message_contents_read": False,
                "messages_sent": 0,
            },
            "room_batch": {"status": "skipped_by_account_preflight"},
            "account_preflight": report,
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
        self._monitor_browser(runtime.platform, primary_driver)
        initial_accounts = {runtime.platform: "CHECKING"}
        if runtime.dual_browser_enabled:
            initial_accounts[runtime.secondary_platform] = "CHECKING"
        self._monitor_update(status="STARTING", accounts=initial_accounts)
        diagnostics = DiagnosticsCollector(self.config, self.logger)
        primary_platform = self.registry.create_platform(runtime.platform)
        primary_context = ExecutionContext(
            config=self.config, driver=primary_driver, logger=self.logger,
            diagnostics=diagnostics, stop_event=stop_event,
            monitor=self.monitor,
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
            self._monitor_browser(runtime.secondary_platform, secondary_driver)
            secondary_platform = self.registry.create_platform(runtime.secondary_platform)
            secondary_context = ExecutionContext(
                config=self.config, driver=secondary_driver, logger=self.logger,
                diagnostics=diagnostics, stop_event=stop_event,
                monitor=self.monitor,
            )
            secondary_context.platform_name = runtime.secondary_platform

        completed = False
        diagnostics_started = False
        manual_review_needed = False
        diagnostics_context = primary_context
        try:
            # Initialize both sessions before checking either account. This stage
            # opens only each adapter's configured official landing page.
            primary_platform.initialize(primary_context)
            if secondary_platform is not None:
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

            preflight = AccountPreflight(self.logger)
            preflight_reports = {
                runtime.platform: preflight.check(primary_context, primary_platform)
            }
            if secondary_platform is not None:
                preflight_reports[runtime.secondary_platform] = preflight.check(
                    secondary_context, secondary_platform
                )

            ready_platforms = {
                name for name, report in preflight_reports.items()
                if report.get("status") == AUTHENTICATED
            }
            self._monitor_update(
                accounts={
                    name: self._monitor_account_status(report)
                    for name, report in preflight_reports.items()
                }
            )
            for name, report in preflight_reports.items():
                self.logger.info(
                    "[PREFLIGHT] Admission %s: %s",
                    name,
                    "allowed" if name in ready_platforms else "blocked",
                )

            if not ready_platforms:
                platform_results = {
                    name: self._preflight_stop_result(report)
                    for name, report in preflight_reports.items()
                }
                results = {
                    "platform": runtime.platform,
                    "primary": platform_results[runtime.platform],
                    "platform_results": platform_results,
                    "account_preflight": preflight_reports,
                    "inspection_started": False,
                }
                if secondary_platform is not None:
                    results["secondary"] = platform_results[runtime.secondary_platform]
                self.logger.warning(
                    "[PREFLIGHT] No platform passed account verification; "
                    "room discovery and chat actions were not started."
                )
                final_message_total = self._monitor_message_total(platform_results)
                if final_message_total is None:
                    self._monitor_update(status="FINISHED")
                else:
                    self._monitor_update(
                        status="FINISHED", message_total=final_message_total
                    )
                completed = True
                return results

            diagnostics_context = (
                primary_context
                if runtime.platform in ready_platforms
                else secondary_context
            )
            diagnostics.start()
            diagnostics_started = True
            self._monitor_update(status="RUNNING")
            self.logger.info(
                "Starting platform=%s scenario=%s",
                runtime.platform, runtime.scenario,
            )

            if secondary_platform is None:
                try:
                    primary_result = scenario.execute(primary_context, primary_platform)
                except PlatformGateDetected as gate:
                    self.logger.warning(
                        "[ACCESS GATE] %s inspection ended without a terminal prompt",
                        gate.platform_name,
                    )
                    primary_result = self._gate_stop_result(primary_context, gate)
                platform_results = {runtime.platform: primary_result}
            else:
                self.logger.info(
                    "[DUAL] Account preflight admitted %s; running only verified platform workers",
                    ", ".join(sorted(ready_platforms)),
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

                worker_specs = []
                if runtime.platform in ready_platforms:
                    worker_specs.append((runtime.platform, primary_context, primary_platform))
                if runtime.secondary_platform in ready_platforms:
                    worker_specs.append((
                        runtime.secondary_platform, secondary_context, secondary_platform
                    ))

                worker_results = {}
                if len(worker_specs) == 1:
                    name, context, platform = worker_specs[0]
                    worker_results[name] = execute_worker(context, platform)
                else:
                    self.logger.info(
                        "[DUAL] Running the same inspection scenario concurrently on %s and %s",
                        runtime.platform, runtime.secondary_platform,
                    )
                    with ThreadPoolExecutor(
                        max_workers=2, thread_name_prefix="platform-inspection"
                    ) as executor:
                        try:
                            futures_by_name = {
                                name: executor.submit(execute_worker, context, platform)
                                for name, context, platform in worker_specs
                            }
                            futures = tuple(futures_by_name.values())
                            done, _ = wait(futures, return_when=FIRST_EXCEPTION)
                            failed = next(
                                (future for future in done if future.exception() is not None),
                                None,
                            )
                            if failed is not None:
                                coordinator.abort(failed.exception())
                            # Join both workers; unexpected failures are propagated
                            # to the peer at its next safety checkpoint.
                            worker_results = {
                                name: future.result()
                                for name, future in futures_by_name.items()
                            }
                        except KeyboardInterrupt:
                            stop_event.set()
                            self.logger.info(
                                "[STOP] Ctrl+C received; asking both platform workers "
                                "to stop cleanly"
                            )
                            raise

                platform_results = {}
                for name in (runtime.platform, runtime.secondary_platform):
                    if name in worker_results:
                        platform_results[name] = worker_results[name]
                    else:
                        platform_results[name] = self._preflight_stop_result(
                            preflight_reports[name]
                        )

            results = {
                "platform": runtime.platform,
                "primary": platform_results[runtime.platform],
                "platform_results": platform_results,
                "account_preflight": preflight_reports,
                "inspection_started": True,
            }
            if secondary_platform is not None:
                results["secondary"] = platform_results[runtime.secondary_platform]

            final_message_total = self._monitor_message_total(platform_results)
            if final_message_total is None:
                self._monitor_update(status="FINISHED")
            else:
                self._monitor_update(
                    status="FINISHED", message_total=final_message_total
                )
            self.logger.info("[DONE] All admitted platform inspections completed")
            completed = True
            manual_review_needed = True
            report_info = diagnostics.finish(diagnostics_context, result=results)
            if report_info:
                results["diagnostics"] = report_info
            return results
        except Exception as exc:
            if diagnostics_started:
                diagnostics.finish(diagnostics_context, error=exc)
            raise
        finally:
            stop_event.set()
            if completed and manual_review_needed and runtime.manual_review_pause:
                self._wait_for_manual_review(self.logger)
            self.browser_manager.close()
