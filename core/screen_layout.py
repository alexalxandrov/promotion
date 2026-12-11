"""Detect the primary display and calculate two side-by-side window rectangles."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass


@dataclass(frozen=True)
class WindowRect:
    x: int
    y: int
    width: int
    height: int

    def as_tuple(self) -> tuple[int, int, int, int]:
        return self.x, self.y, self.width, self.height


def split_screen(
    width: int,
    height: int,
    *,
    origin_x: int = 0,
    origin_y: int = 0,
) -> tuple[WindowRect, WindowRect]:
    """Split one display into left and right rectangles without gaps or overlap."""
    if width < 2 or height < 1:
        raise ValueError("Screen must be at least 2 pixels wide and 1 pixel high")

    left_width = width // 2
    right_width = width - left_width
    left = WindowRect(origin_x, origin_y, left_width, height)
    right = WindowRect(origin_x + left_width, origin_y, right_width, height)
    return left, right


def _parse_xrandr_geometry(output: str) -> WindowRect | None:
    """Return the active primary output geometry from xrandr output."""
    candidates: list[tuple[bool, WindowRect]] = []
    geometry_pattern = re.compile(
        r"(?P<width>\d+)x(?P<height>\d+)(?P<x>[+-]\d+)(?P<y>[+-]\d+)"
    )

    for line in output.splitlines():
        if " connected " not in line:
            continue
        match = geometry_pattern.search(line)
        if not match:
            continue
        rect = WindowRect(
            x=int(match.group("x")),
            y=int(match.group("y")),
            width=int(match.group("width")),
            height=int(match.group("height")),
        )
        candidates.append((" primary " in f" {line} ", rect))

    if not candidates:
        return None
    for is_primary, rect in candidates:
        if is_primary:
            return rect
    return candidates[0][1]


def _parse_wlr_randr_geometry(output: str) -> WindowRect | None:
    """Read the current mode reported by wlr-randr (Wayland fallback)."""
    for line in output.splitlines():
        if "current" not in line.lower():
            continue
        match = re.search(r"(?P<width>\d+)x(?P<height>\d+)", line)
        if match:
            return WindowRect(
                x=0,
                y=0,
                width=int(match.group("width")),
                height=int(match.group("height")),
            )
    return None


def _run_display_command(command: list[str]) -> str | None:
    try:
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0:
        return None
    return result.stdout


def detect_primary_screen() -> WindowRect:
    """Detect the primary display using OS tools, then Tk as a cross-platform fallback."""
    if os.name == "nt":
        try:
            import ctypes

            user32 = ctypes.windll.user32
            width = int(user32.GetSystemMetrics(0))
            height = int(user32.GetSystemMetrics(1))
            if width > 0 and height > 0:
                return WindowRect(0, 0, width, height)
        except (AttributeError, OSError):
            pass

    xrandr = shutil.which("xrandr")
    if xrandr:
        output = _run_display_command([xrandr, "--query"])
        if output:
            rect = _parse_xrandr_geometry(output)
            if rect:
                return rect

    wlr_randr = shutil.which("wlr-randr")
    if wlr_randr:
        output = _run_display_command([wlr_randr])
        if output:
            rect = _parse_wlr_randr_geometry(output)
            if rect:
                return rect

    try:
        import tkinter

        root = tkinter.Tk()
        root.withdraw()
        root.update_idletasks()
        width = int(root.winfo_screenwidth())
        height = int(root.winfo_screenheight())
        root.destroy()
        if width > 0 and height > 0:
            return WindowRect(0, 0, width, height)
    except Exception:
        # Headless sessions and systems without Tk fall through to a clear error.
        pass

    raise RuntimeError(
        "Could not detect the primary display. Start the application in a graphical "
        "desktop session or disable runtime.dual_browser.enabled in config/settings.yaml."
    )
