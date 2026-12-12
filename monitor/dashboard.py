"""Frameless always-on-top desktop dashboard (Linux/X11 friendly)."""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QGridLayout, QLabel, QVBoxLayout, QWidget


NETWORK_TARGETS = {
    "entrypoint.us.ci": "entrypoint.us.ci",
    "stripchat": "stripchat.com",
    "chaturbate": "chaturbate.com",
}

COLORS = {
    "green": "#39D98A",
    "yellow": "#F5C451",
    "red": "#FF5B62",
    "gray": "#8B949E",
    "white": "#F2F4F8",
    "muted": "#9299A3",
}


def _tcp_probe(host: str, timeout: float = 3.0) -> dict:
    """Measure TCP connection setup time to HTTPS port 443 (not ICMP ping)."""
    started = time.perf_counter()
    try:
        with socket.create_connection((host, 443), timeout=timeout):
            elapsed_ms = round((time.perf_counter() - started) * 1000)
        return {"status": "ONLINE", "latency_ms": elapsed_ms}
    except OSError:
        return {"status": "OFFLINE", "latency_ms": None}


def _format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "--:--:--"
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def _status_color(status: str) -> str:
    value = str(status or "UNKNOWN").upper()
    if value in {"ACTIVE", "ONLINE", "OK", "RUNNING", "FINISHED"}:
        return COLORS["green"]
    if value in {"CHECKING", "STARTING", "WAITING"}:
        return COLORS["yellow"]
    if value in {"OFFLINE", "LOST", "SESSION EXPIRED", "ERROR", "FAILED"}:
        return COLORS["red"]
    return COLORS["gray"]


def _driver_alive(pid: int | None) -> bool | None:
    if not pid:
        return None
    try:
        os.kill(int(pid), 0)
        proc_stat = Path(f"/proc/{int(pid)}/stat")
        if proc_stat.exists():
            fields = proc_stat.read_text(encoding="utf-8").split()
            if len(fields) > 2 and fields[2] == "Z":
                return False
        return True
    except (OSError, ValueError, TypeError):
        return False


class DashboardWindow(QWidget):
    def __init__(self, state_file: Path) -> None:
        super().__init__()
        self.state_file = state_file
        self._drag_offset = None
        self._network_pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="monitor-net")
        self._network_futures: dict[str, Future] = {}
        self._network_results: dict[str, dict] = {}
        self._last_network_start = 0.0

        flags = (
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
        )
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(350, 260)
        self.setStyleSheet(
            "QWidget { background: #000000; color: #F2F4F8; }"
            "QLabel { background: transparent; border: 0; padding: 0; }"
        )

        font = QFont("DejaVu Sans Mono")
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPixelSize(10)
        self.setFont(font)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(4)

        header = QGridLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setHorizontalSpacing(4)
        self.title_label = self._label("PROMOTION", 11, True, COLORS["white"])
        self.run_label = self._label("● STARTING", 9, True, COLORS["yellow"])
        self.uptime_label = self._label("UP --:--:--", 9, False, COLORS["muted"])
        header.addWidget(self.title_label, 0, 0, Qt.AlignmentFlag.AlignLeft)
        header.addWidget(self.run_label, 0, 1, Qt.AlignmentFlag.AlignRight)
        header.addWidget(self.uptime_label, 1, 0, 1, 2, Qt.AlignmentFlag.AlignLeft)
        outer.addLayout(header)
        outer.addWidget(self._separator())

        self.network_labels: dict[str, QLabel] = {}
        for display_name in NETWORK_TARGETS:
            row = QGridLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setHorizontalSpacing(4)
            name = self._label(display_name, 9, False, COLORS["white"])
            value = self._label("● CHECKING", 9, True, COLORS["yellow"])
            row.addWidget(name, 0, 0)
            row.addWidget(value, 0, 1, Qt.AlignmentFlag.AlignRight)
            outer.addLayout(row)
            self.network_labels[display_name] = value

        outer.addWidget(self._separator())
        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(5)
        grid.addWidget(self._label("BROWSER", 8, True, COLORS["muted"]), 0, 0)
        grid.addWidget(self._label("STRIP", 8, True, COLORS["muted"]), 0, 1, Qt.AlignmentFlag.AlignRight)
        grid.addWidget(self._label("CHATU", 8, True, COLORS["muted"]), 0, 2, Qt.AlignmentFlag.AlignRight)

        self.browser_values: dict[str, dict[str, QLabel]] = {"stripchat": {}, "chaturbate": {}}
        row_specs = (("TIME", "time"), ("DRIVER", "driver"), ("ACCOUNT", "account"))
        for row_index, (caption, key) in enumerate(row_specs, start=1):
            grid.addWidget(self._label(caption, 9, False, COLORS["muted"]), row_index, 0)
            for col, platform in ((1, "stripchat"), (2, "chaturbate")):
                value = self._label("--", 9, True, COLORS["gray"])
                grid.addWidget(value, row_index, col, Qt.AlignmentFlag.AlignRight)
                self.browser_values[platform][key] = value
        outer.addLayout(grid)
        outer.addWidget(self._separator())

        messages_row = QGridLayout()
        messages_row.setContentsMargins(0, 0, 0, 0)
        self.messages_label = self._label("MESSAGES TOTAL", 9, True, COLORS["muted"])
        self.messages_value = self._label("—", 15, True, COLORS["green"])
        messages_row.addWidget(self.messages_label, 0, 0)
        messages_row.addWidget(self.messages_value, 0, 1, Qt.AlignmentFlag.AlignRight)
        outer.addLayout(messages_row)

        footer = self._label("DRAG TO MOVE  ·  ESC TO CLOSE", 7, False, "#555B64")
        outer.addWidget(footer, 0, Qt.AlignmentFlag.AlignRight)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh)
        self.timer.start(1000)
        self._start_network_checks(force=True)
        self.refresh()

        screen = QApplication.primaryScreen()
        if screen is not None:
            area = screen.availableGeometry()
            self.move(area.right() - self.width() - 12, area.top() + 12)

    @staticmethod
    def _label(text: str, pixels: int, bold: bool, color: str) -> QLabel:
        label = QLabel(text)
        font = label.font()
        font.setPixelSize(pixels)
        font.setBold(bold)
        label.setFont(font)
        label.setStyleSheet(f"color: {color};")
        return label

    @staticmethod
    def _separator() -> QLabel:
        line = QLabel()
        line.setFixedHeight(1)
        line.setStyleSheet("background-color: #30343A;")
        return line

    def _read_state(self) -> dict:
        try:
            with self.state_file.open("r", encoding="utf-8") as stream:
                value = json.load(stream)
            return value if isinstance(value, dict) else {}
        except (OSError, json.JSONDecodeError):
            return {}

    def _start_network_checks(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._last_network_start < 15:
            return
        self._last_network_start = now
        for display_name, host in NETWORK_TARGETS.items():
            current = self._network_futures.get(display_name)
            if current is None or current.done():
                self._network_futures[display_name] = self._network_pool.submit(_tcp_probe, host)

    def _collect_network_results(self) -> None:
        for display_name, future in tuple(self._network_futures.items()):
            if not future.done():
                continue
            try:
                self._network_results[display_name] = future.result()
            except Exception:
                self._network_results[display_name] = {"status": "OFFLINE", "latency_ms": None}
            del self._network_futures[display_name]

        for display_name, label in self.network_labels.items():
            result = self._network_results.get(display_name)
            if result is None:
                status, latency = "CHECKING", None
            else:
                status, latency = result.get("status", "UNKNOWN"), result.get("latency_ms")
            suffix = f"  {latency}ms" if latency is not None else ""
            label.setText(f"● {status}{suffix}")
            label.setStyleSheet(f"color: {_status_color(status)};")

    def refresh(self) -> None:
        state = self._read_state()
        now = time.time()
        started_at = state.get("started_at")
        uptime = now - float(started_at) if isinstance(started_at, (int, float)) else None
        self.uptime_label.setText(f"UP {_format_duration(uptime)}")

        run_status = str(state.get("status", "STARTING")).upper()
        self.run_label.setText(f"● {run_status}")
        self.run_label.setStyleSheet(f"color: {_status_color(run_status)};")

        browsers = state.get("browsers") or {}
        accounts = state.get("accounts") or {}
        for platform in ("stripchat", "chaturbate"):
            browser = browsers.get(platform) or {}
            account_status = str(accounts.get(platform, "UNKNOWN")).upper()
            browser_started = browser.get("started_at")
            runtime = (
                _format_duration(now - float(browser_started))
                if isinstance(browser_started, (int, float)) else "--:--:--"
            )
            alive = _driver_alive(browser.get("driver_pid"))
            driver_status = "WAIT" if alive is None else ("OK" if alive else "LOST")

            time_label = self.browser_values[platform]["time"]
            time_label.setText(runtime)
            time_label.setStyleSheet(f"color: {COLORS['white'] if browser_started else COLORS['gray']};")

            driver_label = self.browser_values[platform]["driver"]
            driver_label.setText(driver_status)
            driver_label.setStyleSheet(f"color: {_status_color(driver_status)};")

            account_label = self.browser_values[platform]["account"]
            account_label.setText(account_status.replace("_", " "))
            account_label.setStyleSheet(f"color: {_status_color(account_status)};")

        total = state.get("message_total")
        self.messages_value.setText(f"{int(total):,}" if isinstance(total, (int, float)) else "—")
        self._collect_network_results()
        self._start_network_checks()

    def mousePressEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:
        self._drag_offset = None
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def closeEvent(self, event) -> None:
        self.timer.stop()
        self._network_pool.shutdown(wait=False, cancel_futures=True)
        super().closeEvent(event)


def main() -> int:
    parser = argparse.ArgumentParser(description="Promotion compact desktop monitor")
    parser.add_argument("--state-file", required=True, type=Path)
    args = parser.parse_args()

    app = QApplication(sys.argv[:1])
    app.setApplicationName("Promotion Monitor")
    window = DashboardWindow(args.state_file.expanduser().resolve())
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
