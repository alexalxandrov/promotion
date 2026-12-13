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


def read_cpu_package_temp_c(root: Path = Path("/sys/class/hwmon")) -> float | None:
    """Read the CPU package temperature from the Linux coretemp hwmon device."""
    try:
        devices = sorted(root.glob("hwmon*"))
    except OSError:
        return None

    for device in devices:
        try:
            name = (device / "name").read_text(encoding="ascii").strip().lower()
        except OSError:
            continue
        if name != "coretemp":
            continue

        for label_path in sorted(device.glob("temp*_label")):
            try:
                label = label_path.read_text(encoding="ascii").strip().lower()
            except OSError:
                continue
            if label not in {"package id 0", "package"}:
                continue

            input_path = device / label_path.name.replace("_label", "_input")
            try:
                millidegrees = float(input_path.read_text(encoding="ascii").strip())
            except (OSError, ValueError):
                return None
            return round(millidegrees / 1000.0, 1)
    return None


def temperature_color(temp_c: float | None) -> str:
    """Return a compact status color for CPU package temperature."""
    if temp_c is None:
        return COLORS["gray"]
    if temp_c >= 85:
        return COLORS["red"]
    if temp_c >= 70:
        return COLORS["yellow"]
    return COLORS["green"]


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
