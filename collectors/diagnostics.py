"""Collect local diagnostics and optionally publish scoped player artifacts."""
from __future__ import annotations

import json
import os
import platform as host_platform
import re
import shutil
import subprocess
import sys
import tempfile
import uuid
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

import selenium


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

    @staticmethod
    def _safe_stage(stage: str) -> str:
        value = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(stage)).strip("-")
        return value[:40] or "room"

    @staticmethod
    def _is_expected_remote(remote: str) -> bool:
        value = str(remote or "").strip()
        if not value:
            return False
        if re.fullmatch(
            r"(?:[^@/:]+@)?github\.com:alexalxandrov/promotion(?:\.git)?",
            value,
            flags=re.IGNORECASE,
        ):
            return True
        parsed = urlparse(value)
        return (
            parsed.scheme in {"https", "ssh"}
            and (parsed.hostname or "").lower() == "github.com"
            and parsed.path.strip("/").removesuffix(".git").casefold()
            == "alexalxandrov/promotion"
        )

    def capture_player_diagnostics(self, context, stage: str) -> dict:
        """Capture only the visible player subtree and its structural metadata."""
        if not self.started:
            return {"captured": False, "reason": "collector_not_started"}

        stage_name = self._safe_stage(stage)
        script = r"""
        const visible = (el) => {
          const r = el.getBoundingClientRect();
          const s = getComputedStyle(el);
          return r.width > 0 && r.height > 0 &&
            s.display !== 'none' && s.visibility !== 'hidden' &&
            Number(s.opacity) !== 0;
        };
        const playerSized = (el) => {
          const r = el.getBoundingClientRect();
          return visible(el) && r.width >= 160 && r.height >= 90;
        };
        const chatSelector = [
          '.model-chat-container', '.model-chat-public',
          '[class*="chat" i]', '[id*="chat" i]'
        ].join(',');
        const rootSelector = [
          '[class*="player" i]', '[id*="player" i]',
          '[data-testid*="player" i]', '[class*="video" i]',
          '[data-testid*="video" i]'
        ].join(',');
        const roots = new Set(
          Array.from(document.querySelectorAll(rootSelector)).slice(0, 100)
        );
        for (const media of document.querySelectorAll('video,canvas')) {
          for (let node = media, depth = 0; node && depth < 5;
               node = node.parentElement, depth += 1) {
            roots.add(node);
          }
        }
        const candidates = Array.from(roots).filter((el) => {
          return playerSized(el) &&
            !el.closest(chatSelector) &&
            !el.querySelector(chatSelector);
        }).map((el) => {
          const r = el.getBoundingClientRect();
          const videos = Array.from(el.querySelectorAll('video')).slice(0, 5);
          const canvases = Array.from(el.querySelectorAll('canvas')).slice(0, 5);
          const controls = Array.from(
            el.querySelectorAll('button,[role="button"],[aria-label],[title]')
          ).filter(visible).slice(0, 30).map((item) => ({
            tag: item.tagName.toLowerCase(),
            role: item.getAttribute('role') || '',
            class_name: String(item.className || '').slice(0, 180),
            aria_label: String(item.getAttribute('aria-label') || '').slice(0, 100),
            title: String(item.getAttribute('title') || '').slice(0, 100),
            label: String(item.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 100),
            disabled: Boolean(item.disabled) ||
              item.getAttribute('aria-disabled') === 'true'
          }));
          return {
            element: el,
            tag: el.tagName.toLowerCase(),
            id: String(el.id || '').slice(0, 100),
            class_name: String(el.className || '').slice(0, 300),
            role: el.getAttribute('role') || '',
            test_id: String(el.getAttribute('data-testid') || '').slice(0, 100),
            rect: {
              x: Math.round(r.x), y: Math.round(r.y),
              width: Math.round(r.width), height: Math.round(r.height)
            },
            video_count: videos.length,
            canvas_count: canvases.length,
            videos: videos.map((video) => ({
              ready_state: Number(video.readyState || 0),
              network_state: Number(video.networkState || 0),
              width: Number(video.videoWidth || 0),
              height: Number(video.videoHeight || 0),
              paused: Boolean(video.paused),
              source_present: Boolean(video.currentSrc || video.src)
            })),
            canvases: canvases.map((canvas) => {
              const cr = canvas.getBoundingClientRect();
              return {
                width: Math.round(cr.width), height: Math.round(cr.height),
                bitmap_width: Number(canvas.width || 0),
                bitmap_height: Number(canvas.height || 0)
              };
            }),
            controls: controls
          };
        }).sort((a, b) =>
          (b.rect.width * b.rect.height) - (a.rect.width * a.rect.height)
        ).slice(0, 12);

        return {
          ready_state: document.readyState,
          origin: location.origin,
          path: location.pathname,
          language: document.documentElement.lang || '',
          viewport: {width: window.innerWidth, height: window.innerHeight},
          counts: {
            body_children: document.body ? document.body.children.length : 0,
            links: document.querySelectorAll('a[href]').length,
            images: document.querySelectorAll('img').length,
            videos: document.querySelectorAll('video').length,
            canvases: document.querySelectorAll('canvas').length,
            buttons: document.querySelectorAll('button,[role="button"]').length
          },
          candidates: candidates
        };
        """

        try:
            raw = context.driver.execute_script(script) or {}
        except Exception as exc:
            self.logger.warning(
                "Could not inspect player structure: %s", type(exc).__name__
            )
            raw = {"capture_error": type(exc).__name__, "candidates": []}

        share_dir = self.run_dir / "share"
        share_dir.mkdir(parents=True, exist_ok=True)
        json_path = share_dir / f"{stage_name}.json"

        candidates = raw.get("candidates") or []
        safe_candidates = []
        for candidate in candidates:
            if not isinstance(candidate, dict):
                continue
            safe_candidates.append({
                key: value for key, value in candidate.items()
                if key != "element"
            })

        parsed_url = urlparse(str(getattr(context.driver, "current_url", "") or ""))
        structure = {
            "schema_version": 1,
            "run_id": self.run_id,
            "stage": stage_name,
            "captured_at_utc": datetime.now(timezone.utc).isoformat(),
            "page": {
                "origin": self._safe_origin(raw.get("origin")),
                "path": str(raw.get("path") or parsed_url.path or "")[:240],
                "ready_state": str(raw.get("ready_state") or "unknown"),
                "language": str(raw.get("language") or "")[:20],
                "viewport": raw.get("viewport") or {},
                "counts": raw.get("counts") or {},
            },
            "candidate_count": len(safe_candidates),
            "candidates": safe_candidates,
            "capture_error": raw.get("capture_error"),
            "privacy": {
                "chat_subtrees_excluded": True,
                "chat_messages_read": False,
                "cookies_or_storage_read": False,
                "network_urls_or_tokens_collected": False,
                "full_page_screenshot": False,
            },
        }
        self._write_json(json_path, structure)

        screenshot_path = None
        for candidate in candidates:
            element = candidate.get("element") if isinstance(candidate, dict) else None
            if element is None:
                continue
            try:
                image_bytes = element.screenshot_as_png
                if not image_bytes or len(image_bytes) > 2_500_000:
                    continue
                target = share_dir / f"{stage_name}.png"
                target.write_bytes(image_bytes)
                screenshot_path = target
                break
            except Exception:
                continue

        self.logger.info(
            "[DIAGNOSTICS] Player structure captured: stage=%s candidates=%d screenshot=%s",
            stage_name,
            len(safe_candidates),
            bool(screenshot_path),
        )
        return {
            "captured": True,
            "candidate_count": len(safe_candidates),
            "screenshot_saved": bool(screenshot_path),
        }

    def _publish_player_diagnostics(self) -> dict:
        """Publish only the selected player PNG/JSON files to a dedicated branch."""
        share_dir = self.run_dir / "share"
        selected = sorted(
            path for path in share_dir.iterdir()
            if path.is_file()
            and re.fullmatch(r"room-[0-9]{2}\.(?:json|png)", path.name)
        ) if share_dir.is_dir() else []
        if not selected:
            return {"status": "no_player_diagnostics"}

        def git(args, env=None):
            return subprocess.run(
                ["git", "-C", str(self.root_dir), *args],
                check=False,
                capture_output=True,
                text=True,
                timeout=60,
                env=env,
            )

        try:
            root = git(["rev-parse", "--show-toplevel"])
            if root.returncode != 0 or Path(root.stdout.strip()).resolve() != self.root_dir:
                return {"status": "not_a_git_repository"}
            remote = git(["remote", "get-url", "origin"])
            if remote.returncode != 0 or not self._is_expected_remote(remote.stdout):
                return {"status": "repository_remote_not_allowed"}
            head = git(["rev-parse", "HEAD"])
            if head.returncode != 0:
                return {"status": "could_not_resolve_head"}
            parent_sha = head.stdout.strip()

            with tempfile.TemporaryDirectory(prefix="promotion-diagnostics-index-") as tmp:
                env = os.environ.copy()
                env["GIT_INDEX_FILE"] = str(Path(tmp) / "index")

                read_tree = git(["read-tree", parent_sha], env=env)
                if read_tree.returncode != 0:
                    return {"status": "could_not_create_temporary_index"}

                relative_paths = [
                    path.relative_to(self.root_dir).as_posix() for path in selected
                ]
                add = git(["add", "-f", "--", *relative_paths], env=env)
                if add.returncode != 0:
                    return {"status": "could_not_stage_diagnostics"}

                tree = git(["write-tree"], env=env)
                if tree.returncode != 0:
                    return {"status": "could_not_write_diagnostics_tree"}

                commit = git([
                    "-c", "user.name=Promotion diagnostics",
                    "-c", "user.email=promotion-diagnostics@users.noreply.github.com",
                    "-c", "commit.gpgSign=false",
                    "commit-tree", tree.stdout.strip(),
                    "-p", parent_sha,
                    "-m", f"Publish sanitized player diagnostics {self.run_id}",
                ], env=env)
                if commit.returncode != 0:
                    return {"status": "could_not_create_diagnostics_commit"}
                commit_sha = commit.stdout.strip()

            push = git([
                "push", "--force", "origin",
                f"{commit_sha}:refs/heads/diagnostics/latest",
            ])
            if push.returncode != 0:
                return {"status": "git_push_failed"}

            branch = "diagnostics%2Flatest"
            folder = f"diagnostics/runs/{self.run_id}/share"
            return {
                "status": "published",
                "branch": "diagnostics/latest",
                "commit": commit_sha,
                "url": f"https://github.com/alexalxandrov/promotion/tree/{branch}/{folder}",
                "files": [path.name for path in selected],
            }
        except subprocess.TimeoutExpired:
            return {"status": "git_operation_timeout"}
        except Exception as exc:
            self.logger.warning(
                "Could not publish player diagnostics: %s", type(exc).__name__
            )
            return {"status": "publisher_error", "error_type": type(exc).__name__}

    def _make_local_summary(self, context, result, error, console_summary) -> dict:
        result = result or {}
        candidates = result.get("visible_action_candidates", [])
        before = result.get("before_manual_review", {}).get(
            "visible_action_candidates", []
        )
        action_counts = Counter(item.get("action_type", "unknown") for item in candidates)
        handling_counts = Counter(item.get("handling", "unknown") for item in candidates)

        browser = self._browser_snapshot(context)
        page = browser.pop("page", {})
        room_inspection = result.get("room_inspection", {}) or {}
        chat_ui = room_inspection.get("chat_ui", {}) or {}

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
                "room_candidate_count": len(result.get("public_room_candidates", [])),
                "action_type_counts": dict(action_counts),
                "handling_counts": dict(handling_counts),
                "chat_container_count": chat_ui.get("visible_chat_container_count", 0),
                "chat_composer_count": chat_ui.get("visible_chat_composer_count", 0),
                "message_contents_read": False,
                "messages_sent": 0,
            },
            "browser_console": console_summary,
            "local_artifacts": {
                "screenshots": len(self.screenshot_files),
                "folder": "diagnostics/runs/<run-id>/",
                "raw_log": "local-only",
                "raw_inspection": "local-only",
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

            summary = self._make_local_summary(
                context, result, error, console_summary
            )
            self._write_json(self.run_dir / "summary.json", summary)

            manifest = {
                "run_id": self.run_id,
                "outcome": "error" if error else "success",
                "error_type": type(error).__name__ if error else None,
                "created_at_utc": datetime.now(timezone.utc).isoformat(),
                "screenshots": self.screenshot_files,
                "local_only_files": [
                    "raw_inspection.local.json",
                    "promotion.log",
                    "browser_console.json",
                    "summary.json",
                ],
            }
            self._write_json(self.run_dir / "manifest.json", manifest)

            self._prune_old_runs()
            publication = {"status": "disabled"}
            if self.config.diagnostics.publish_player_diagnostics:
                publication = self._publish_player_diagnostics()
            self.logger.info(
                "Diagnostics ready: local=%s publication=%s",
                self.run_dir.relative_to(self.root_dir),
                publication.get("status", "unknown"),
            )
            if publication.get("url"):
                self.logger.info(
                    "[DIAGNOSTICS] Public player diagnostic branch: %s",
                    publication["url"],
                )
            return {
                "run_id": self.run_id,
                "local_artifacts": self.run_dir.relative_to(self.root_dir).as_posix(),
                "publication": publication.get("status", "unknown"),
                "publication_url": publication.get("url"),
            }
        except Exception as exc:
            self.logger.exception(
                "Diagnostics collector failed: %s", type(exc).__name__
            )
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
