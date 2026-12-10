"""Collect local diagnostics and publish only a privacy-filtered report."""
from __future__ import annotations

import json
import platform as host_platform
import shutil
import sys
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import selenium

from collectors.git_publisher import GitPublisher


SAFE_LABELS = {
    "continue", "continue to site", "enter", "enter site", "next",
    "load more", "show more", "show all", "view all", "close",
    "accept", "reject", "cancel", "back", "agree", "i agree",
    "no thanks", "confirm", "submit", "продолжить", "далее",
    "показать ещё", "показать еще", "войти", "закрыть", "принять",
    "отклонить", "назад",
}


class DiagnosticsCollector:
    def __init__(self, config, logger, root_dir: Path | None = None):
        self.config = config
        self.logger = logger
        self.root_dir = (root_dir or Path(__file__).resolve().parent.parent).resolve()
        self.run_id = (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            + "-" + uuid.uuid4().hex[:6]
        )
        self.run_dir = self.root_dir / "diagnostics" / "runs" / self.run_id
        self.screenshot_files: list[str] = []
        self.started = False

    def start(self) -> None:
        if not self.config.diagnostics.enabled:
            return
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.started = True
        self.logger.info("Diagnostics collection started: %s", self.run_id)

    def capture_screenshot(self, context, stage: str) -> str | None:
        if not self.started or not self.config.inspection.save_screenshot:
            return None
        try:
            screenshot_dir = self.run_dir / "screenshots"
            screenshot_dir.mkdir(parents=True, exist_ok=True)
            target = screenshot_dir / f"{stage}.png"
            if context.driver.save_screenshot(str(target)):
                relative = target.relative_to(self.root_dir).as_posix()
                self.screenshot_files.append(relative)
                self.logger.info("Local diagnostic screenshot saved: %s", relative)
                return relative
        except Exception as exc:
            self.logger.warning(
                "Could not capture %s screenshot: %s", stage, type(exc).__name__
            )
        return None

    @staticmethod
    def _safe_origin(url: str | None) -> str | None:
        try:
            parsed = urlparse(url or "")
            if parsed.scheme in {"http", "https"} and parsed.hostname:
                return f"{parsed.scheme}://{parsed.hostname}"
        except Exception:
            pass
        return None

    @staticmethod
    def _safe_label(item: dict) -> str:
        raw = (
            item.get("aria_label") or item.get("text")
            or item.get("value") or item.get("title") or ""
        )
        label = " ".join(str(raw).split()).strip().lower()
        return label if label in SAFE_LABELS else "[redacted]"

    @classmethod
    def _safe_candidates(cls, items) -> list[dict]:
        return [
            {
                "tag": item.get("tag", ""),
                "role": item.get("role", ""),
                "type": item.get("type", ""),
                "label": cls._safe_label(item),
                "visible": bool(item.get("visible")),
                "enabled": bool(item.get("enabled")),
                "action_type": item.get("action_type", "unknown"),
                "handling": item.get("handling", "inspect_only"),
            }
            for item in (items or [])[:100]
        ]

    @staticmethod
    def _browser_console(context) -> tuple[list[dict], dict]:
        try:
            entries = context.driver.get_log("browser")[-500:]
        except Exception as exc:
            return [], {"available": False, "error_type": type(exc).__name__}
        counts = Counter(str(entry.get("level", "UNKNOWN")).upper() for entry in entries)
        return entries, {
            "available": True,
            "entries": len(entries),
            "levels": dict(counts),
        }

    @staticmethod
    def _browser_snapshot(context) -> dict:
        capabilities = getattr(context.driver, "capabilities", {}) or {}
        chrome = capabilities.get("chrome", {}) or {}
        chrome_driver = chrome.get("chromedriver", {}) or {}
        snapshot = {
            "browser_name": capabilities.get("browserName", ""),
            "browser_version": capabilities.get("browserVersion", ""),
            "driver_version": chrome_driver.get("driverVersion", ""),
            "selenium_version": selenium.__version__,
            "python_version": sys.version.split()[0],
            "os": host_platform.system(),
            "os_release": host_platform.release(),
        }
        try:
            page = context.driver.execute_script(
                """
                const nav = performance.getEntriesByType('navigation')[0];
                const count = (selector) => document.querySelectorAll(selector).length;
                return {
                  ready_state: document.readyState,
                  origin: location.origin,
                  language: document.documentElement.lang || '',
                  viewport: {width: window.innerWidth, height: window.innerHeight},
                  dom: {
                    links: count('a[href]'),
                    buttons: count('button, [role="button"]'),
                    inputs: count('input'),
                    selects: count('select'),
                    textareas: count('textarea'),
                    images: count('img')
                  },
                  timing_ms: nav ? {
                    response_start: Math.round(nav.responseStart),
                    dom_interactive: Math.round(nav.domInteractive),
                    dom_content_loaded: Math.round(nav.domContentLoadedEventEnd),
                    load_event: Math.round(nav.loadEventEnd)
                  } : {}
                };
                """
            )
            if isinstance(page, dict):
                snapshot["page"] = page
        except Exception as exc:
            snapshot["page_snapshot_error"] = type(exc).__name__
        return snapshot

    @staticmethod
    def _write_json(path: Path, data) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n",
            encoding="utf-8",
        )

    def _make_public_report(self, context, result, error, console_summary) -> dict:
        result = result or {}
        candidates = result.get("visible_action_candidates", [])
        before = result.get("before_manual_review", {}).get(
            "visible_action_candidates", []
        )
        action_counts = Counter(item.get("action_type", "unknown") for item in candidates)
        handling_counts = Counter(item.get("handling", "unknown") for item in candidates)

        browser = self._browser_snapshot(context)
        page = browser.pop("page", {})
        return {
            "schema_version": 1,
            "run_id": self.run_id,
            "timestamp_utc": datetime.now(timezone.utc).isoformat(),
            "outcome": "error" if error else "success",
            "error_type": type(error).__name__ if error else None,
            "platform": self.config.runtime.platform,
            "scenario": self.config.runtime.scenario,
            "browser": browser,
            "page": {
                "origin": self._safe_origin(page.get("origin")),
                "ready_state": page.get("ready_state"),
                "language": page.get("language"),
                "viewport": page.get("viewport"),
                "dom_counts": page.get("dom", {}),
                "timing_ms": page.get("timing_ms", {}),
            },
            "inspection": {
                "link_count": len(result.get("links", [])),
                "control_count": len(result.get("controls", [])),
                "visible_action_count": len(candidates),
                "before_manual_review_count": len(before),
                "action_type_counts": dict(action_counts),
                "handling_counts": dict(handling_counts),
                "visible_actions": self._safe_candidates(candidates),
                "before_manual_review": self._safe_candidates(before),
            },
            "browser_console": console_summary,
            "local_artifacts": {
                "screenshots": len(self.screenshot_files),
                "folder": "diagnostics/runs/<run-id>/ (not uploaded)",
                "raw_log": "local-only",
                "raw_inspection": "local-only",
            },
            "privacy": {
                "raw_screenshots_uploaded": False,
                "raw_html_uploaded": False,
                "raw_page_text_uploaded": False,
                "raw_console_uploaded": False,
                "arbitrary_button_text_uploaded": False,
            },
        }

    def finish(self, context, result=None, error: Exception | None = None):
        if not self.started:
            return None
        try:
            if not self.screenshot_files:
                self.capture_screenshot(context, "final")

            console_entries, console_summary = self._browser_console(context)
            self._write_json(self.run_dir / "browser_console.json", console_entries)
            if result is not None:
                self._write_json(self.run_dir / "raw_inspection.local.json", result)

            log_path = self.root_dir / "logs" / "promotion.log"
            if log_path.is_file():
                shutil.copy2(log_path, self.run_dir / "promotion.log")

            public_report = self._make_public_report(
                context, result, error, console_summary
            )
            report_path = self.root_dir / "diagnostics" / "latest.json"
            self._write_json(report_path, public_report)

            manifest = {
                "run_id": self.run_id,
                "outcome": "error" if error else "success",
                "error_type": type(error).__name__ if error else None,
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "screenshots": self.screenshot_files,
                "local_only_files": [
                    "raw_inspection.local.json", "promotion.log",
                    "browser_console.json",
                ],
                "public_report": "diagnostics/latest.json",
            }
            self._write_json(self.run_dir / "manifest.json", manifest)

            publication = "disabled"
            if self.config.diagnostics.publish_safe_report:
                publication = GitPublisher(self.root_dir).publish(report_path)

            self._prune_old_runs()
            self.logger.info(
                "Diagnostics ready: local=%s public_report=diagnostics/latest.json publication=%s",
                self.run_dir.relative_to(self.root_dir),
                publication,
            )
            return {
                "run_id": self.run_id,
                "local_artifacts": self.run_dir.relative_to(self.root_dir).as_posix(),
                "public_report": "diagnostics/latest.json",
                "publication": publication,
            }
        except Exception as exc:
            self.logger.exception("Diagnostics collector failed: %s", type(exc).__name__)
            return {
                "run_id": self.run_id,
                "local_artifacts": self.run_dir.relative_to(self.root_dir).as_posix(),
                "publication": "collector_error",
            }

    def _prune_old_runs(self) -> None:
        keep = max(1, int(self.config.diagnostics.retain_local_runs))
        runs_dir = self.run_dir.parent
        if not runs_dir.exists():
            return
        run_dirs = sorted(
            (path for path in runs_dir.iterdir() if path.is_dir()),
            key=lambda path: path.stat().st_mtime,
            reverse=True,
        )
        for old_dir in run_dirs[keep:]:
            if old_dir != self.run_dir:
                shutil.rmtree(old_dir, ignore_errors=True)
