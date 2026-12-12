"""Standard-library telemetry helpers used by the desktop dashboard."""
from __future__ import annotations

import os
import socket
import time
from pathlib import Path


COLORS = {
    "green": "#39D98A",
    "yellow": "#F5C451",
    "red": "#FF5B62",
    "gray": "#8B949E",
    "white": "#F2F4F8",
    "muted": "#9299A3",
}


def tcp_probe(host: str, timeout: float = 3.0) -> dict:
    """Measure TCP connection setup time to HTTPS port 443 (not ICMP ping)."""
    started = time.perf_counter()
    try:
        with socket.create_connection((host, 443), timeout=timeout):
            elapsed_ms = round((time.perf_counter() - started) * 1000)
        return {"status": "ONLINE", "latency_ms": elapsed_ms}
    except OSError:
        return {"status": "OFFLINE", "latency_ms": None}


def read_fan_rpm() -> int | None:
    """Return the first readable non-zero fan tachometer value from Linux hwmon."""
    root = Path("/sys/class/hwmon")
    try:
        devices = sorted(root.glob("hwmon*"))
    except OSError:
        return None

    for device in devices:
        for sensor in sorted(device.glob("fan*_input")):
            try:
                rpm = int(sensor.read_text(encoding="ascii").strip())
            except (OSError, ValueError):
                continue
            if rpm > 0:
                return rpm
    return None


def format_duration(seconds: float | None) -> str:
    if seconds is None:
        return "--:--:--"
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def status_color(status: str) -> str:
    value = str(status or "UNKNOWN").upper()
    if value in {"ACTIVE", "ONLINE", "OK", "RUNNING", "FINISHED"}:
        return COLORS["green"]
    if value in {"CHECKING", "STARTING", "WAITING"}:
        return COLORS["yellow"]
    if value in {"OFFLINE", "LOST", "SESSION EXPIRED", "ERROR", "FAILED"}:
        return COLORS["red"]
    return COLORS["gray"]


def driver_alive(pid: int | None) -> bool | None:
    """Check only local WebDriver-process liveness; never issue Selenium commands."""
    if not pid:
        return None
    try:
        numeric_pid = int(pid)
        if numeric_pid <= 0:
            return False
        os.kill(numeric_pid, 0)
        proc_stat = Path(f"/proc/{numeric_pid}/stat")
        if proc_stat.exists():
            fields = proc_stat.read_text(encoding="utf-8").split()
            if len(fields) > 2 and fields[2] == "Z":
                return False
        return True
    except (OSError, ValueError, TypeError):
        return False
