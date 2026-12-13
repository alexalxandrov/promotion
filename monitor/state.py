"""Small, process-safe JSON state bridge for the desktop monitor."""
from __future__ import annotations

import json
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any


class MonitorState:
    """Publish monitoring snapshots atomically without coupling GUI and Selenium."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        now = time.time()
        self._data: dict[str, Any] = {
            "status": "STARTING",
            "started_at": now,
            "updated_at": now,
            "message_total": 0,
            "message_counts": {},
            "accounts": {},
            "browsers": {},
        }
        self._write_locked()

    def update(self, **values: Any) -> None:
        """Merge top-level values and write one complete JSON snapshot."""
        with self._lock:
            self._data.update(values)
            self._data["updated_at"] = time.time()
            self._write_locked()

    def update_browser(self, platform: str, **values: Any) -> None:
        """Update one platform's browser telemetry."""
        key = str(platform or "unknown").strip().lower()
        with self._lock:
            browsers = self._data.setdefault("browsers", {})
            browser = browsers.setdefault(key, {})
            browser.update(values)
            self._data["updated_at"] = time.time()
            self._write_locked()

    def update_message_count(self, platform: str, count: int) -> None:
        """Publish a cumulative per-platform count and recompute the total."""
        key = str(platform or "unknown").strip().lower()
        try:
            value = max(0, int(count))
        except (TypeError, ValueError, OverflowError):
            value = 0

        with self._lock:
            counts = self._data.setdefault("message_counts", {})
            counts[key] = value
            self._data["message_total"] = sum(
                max(0, int(current))
                for current in counts.values()
                if isinstance(current, (int, float)) and not isinstance(current, bool)
            )
            self._data["updated_at"] = time.time()
            self._write_locked()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return json.loads(json.dumps(self._data))

    def _write_locked(self) -> None:
        payload = json.dumps(self._data, ensure_ascii=False, sort_keys=True)
        fd, temporary_name = tempfile.mkstemp(
            prefix=f".{self.path.name}.", suffix=".tmp", dir=str(self.path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                stream.write(payload)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary_name, self.path)
        except Exception:
            try:
                os.unlink(temporary_name)
            except OSError:
                pass
            raise
