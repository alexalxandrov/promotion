"""Frameless always-on-top desktop dashboard (Linux/X11 friendly)."""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QApplication, QGridLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from monitor.telemetry import (
    COLORS,
    driver_alive,
    format_duration,
    read_cpu_package_temp_c,
    status_color,
    tcp_probe,
    temperature_color,
)


NETWORK_TARGETS = {
    "entrypoint.us.ci": "entrypoint.us.ci",
    "stripchat": "stripchat.com",
    "chaturbate": "chaturbate.com",
}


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
        self.close_button = QPushButton("×")
        self.close_button.setFixedSize(17, 17)
        self.close_button.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.close_button.setStyleSheet(
            "QPushButton { color: #8B949E; background: #17191D; border: 0; }"
            "QPushButton:hover { color: #FFFFFF; background: #8B3038; }"
        )
        self.close_button.clicked.connect(self.close)
        header.addWidget(self.title_label, 0, 0, Qt.AlignmentFlag.AlignLeft)
        header.addWidget(self.run_label, 0, 1, Qt.AlignmentFlag.AlignRight)
        header.addWidget(self.close_button, 0, 2, Qt.AlignmentFlag.AlignRight)
        header.addWidget(self.uptime_label, 1, 0, 1, 3, Qt.AlignmentFlag.AlignLeft)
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

        self.cpu_temp_label = self._label("CPU --°C", 9, True, COLORS["gray"])
        outer.addWidget(self.cpu_temp_label, 0, Qt.AlignmentFlag.AlignRight)
        outer.addWidget(self._separator())

        messages_row = QGridLayout()
        messages_row.setContentsMargins(0, 0, 0, 0)
        self.messages_label = self._label("MESSAGES TOTAL", 9, True, COLORS["muted"])
        self.messages_value = self._label("—", 15, True, COLORS["green"])
        messages_row.addWidget(self.messages_label, 0, 0)
        messages_row.addWidget(self.messages_value, 0, 1, Qt.AlignmentFlag.AlignRight)
        outer.addLayout(messages_row)


        for child in self.findChildren(QWidget):
            if child is not self.close_button:
                child.installEventFilter(self)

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
                self._network_futures[display_name] = self._network_pool.submit(tcp_probe, host)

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
            label.setStyleSheet(f"color: {status_color(status)};")

    def refresh(self) -> None:
        state = self._read_state()
        now = time.time()
        started_at = state.get("started_at")
        uptime = now - float(started_at) if isinstance(started_at, (int, float)) else None
        self.uptime_label.setText(f"UP {format_duration(uptime)}")

        run_status = str(state.get("status", "STARTING")).upper()
        self.run_label.setText(f"● {run_status}")
        self.run_label.setStyleSheet(f"color: {status_color(run_status)};")

        browsers = state.get("browsers") or {}
        accounts = state.get("accounts") or {}
        for platform in ("stripchat", "chaturbate"):
            browser = browsers.get(platform) or {}
            account_status = str(accounts.get(platform, "UNKNOWN")).upper()
            browser_started = browser.get("started_at")
            runtime = (
                format_duration(now - float(browser_started))
                if isinstance(browser_started, (int, float)) else "--:--:--"
            )
            alive = driver_alive(browser.get("driver_pid"))
            driver_status = "WAIT" if alive is None else ("OK" if alive else "LOST")

            time_label = self.browser_values[platform]["time"]
            time_label.setText(runtime)
            time_label.setStyleSheet(f"color: {COLORS['white'] if browser_started else COLORS['gray']};")

            driver_label = self.browser_values[platform]["driver"]
            driver_label.setText(driver_status)
            driver_label.setStyleSheet(f"color: {status_color(driver_status)};")

            account_label = self.browser_values[platform]["account"]
            account_label.setText(account_status.replace("_", " "))
            account_label.setStyleSheet(f"color: {status_color(account_status)};")

        total = state.get("message_total")
        self.messages_value.setText(f"{int(total):,}" if isinstance(total, (int, float)) and not isinstance(total, bool) else "—")

        cpu_temp = read_cpu_package_temp_c()
        self.cpu_temp_label.setText(
            f"CPU {cpu_temp:.0f}°C" if cpu_temp is not None else "CPU N/A"
        )
        self.cpu_temp_label.setStyleSheet(f"color: {temperature_color(cpu_temp)};")
        self._collect_network_results()
        self._start_network_checks()

    def eventFilter(self, watched, event):
        if watched is not self.close_button:
            event_type = event.type()
            if event_type == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
                self._drag_offset = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                return True
            if event_type == QEvent.Type.MouseMove and self._drag_offset is not None:
                if event.buttons() & Qt.MouseButton.LeftButton:
                    self.move(event.globalPosition().toPoint() - self._drag_offset)
                    return True
            if event_type == QEvent.Type.MouseButtonRelease:
                self._drag_offset = None
                return True
        return super().eventFilter(watched, event)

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
