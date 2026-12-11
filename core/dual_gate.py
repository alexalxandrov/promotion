"""Coordinate authentication/access pauses across independent browser workers."""
from __future__ import annotations

import threading


class DualGateCoordinator:
    """Pause every worker when either platform requires manual account verification.

    Each worker inspects only its own WebDriver, avoiding cross-thread Selenium
    access. Workers meet at scenario checkpoints and resume only after every
    configured platform has independently cleared its gate.
    """

    def __init__(self, platform_names, logger):
        self.platform_names = frozenset(str(name) for name in platform_names)
        if len(self.platform_names) < 2:
            raise ValueError("DualGateCoordinator requires at least two platforms")
        self.logger = logger
        self._condition = threading.Condition()
        self._prompt_lock = threading.Lock()
        self._paused = False
        self._ready = set()
        self._failure = None

    def abort(self, error: BaseException) -> None:
        with self._condition:
            if self._failure is None:
                self._failure = error
            self._condition.notify_all()

    def wait_if_needed(self, context, platform) -> bool:
        site = str(getattr(context, "platform_name", platform.name))
        if site not in self.platform_names:
            raise RuntimeError(f"Unregistered platform worker: {site}")

        was_paused = False
        while True:
            with self._condition:
                if self._failure is not None:
                    raise RuntimeError(
                        "The parallel inspection was stopped because its peer failed"
                    ) from self._failure

            try:
                # This call is made only by the worker that owns this WebDriver.
                gate_detected = bool(platform.has_manual_gate(context))
            except Exception as exc:
                self.abort(exc)
                raise RuntimeError(
                    f"Could not verify account/access state for {site}; stopping both sites"
                ) from exc

            with self._condition:
                if self._failure is not None:
                    raise RuntimeError(
                        "The parallel inspection was stopped because its peer failed"
                    ) from self._failure

                if gate_detected:
                    if not self._paused:
                        self.logger.warning(
                            "[AUTH PAUSE] %s requires manual verification; pausing both sites",
                            site,
                        )
                        self._paused = True
                        self._ready.clear()
                    self._ready.discard(site)
                elif self._paused:
                    self._ready.add(site)

                if not self._paused:
                    return was_paused

                was_paused = True

                if self._ready == self.platform_names:
                    self._paused = False
                    self._ready.clear()
                    resumed = True
                    self.logger.info(
                        "[AUTH PAUSE] Both sites are clear; resuming parallel inspection"
                    )
                    self._condition.notify_all()
                    return True

                self._condition.notify_all()

            if gate_detected:
                # Only one terminal prompt is active at a time. Recheck after
                # acquiring the lock because another worker may have cleared
                # its gate while this worker waited for the prompt.
                with self._prompt_lock:
                    try:
                        if platform.has_manual_gate(context):
                            print(
                                f"\n[AUTH PAUSE] {site} needs manual login/verification. "
                                "Both browser windows are paused and remain open."
                            )
                            input(
                                "[AUTH PAUSE] Complete the check in the browser, "
                                "then press Enter..."
                            )
                    except EOFError as exc:
                        error = RuntimeError(
                            "No interactive terminal is available for manual account verification"
                        )
                        self.abort(error)
                        raise error from exc
                    except Exception as exc:
                        self.abort(exc)
                        raise RuntimeError(
                            f"Could not recheck account/access state for {site}"
                        ) from exc
            else:
                with self._condition:
                    self._condition.wait(timeout=0.35)
