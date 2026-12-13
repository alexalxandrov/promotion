"""Install narrowly-scoped KWin focus-stealing rules for Promotion Chrome windows."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
from collections.abc import Callable, Mapping, Sequence


_RULES = {
    "wmclassmatch": "1",       # ExactMatch
    "wmclasscomplete": "false",
    "fsplevel": "4",           # Extreme
    "fsplevelrule": "2",       # Force
}
_DESCRIPTIONS = {
    "stripchat": "Promotion focus protection - Stripchat",
    "chaturbate": "Promotion focus protection - Chaturbate",
}


def ensure_kwin_focus_rules(
    platforms: Sequence[str],
    logger: logging.Logger,
    *,
    environ: Mapping[str, str] | None = None,
    which: Callable[[str], str | None] = shutil.which,
    run: Callable = subprocess.run,
) -> bool:
    """Install/update per-window Extreme focus rules on KDE Plasma X11.

    Only Promotion's unique Chrome WM_CLASS values are affected. The user's
    existing KWin rules are retained; entries are added or updated idempotently.
    """
    env = os.environ if environ is None else environ
    desktop = env.get("XDG_CURRENT_DESKTOP", "").lower()
    if (
        env.get("XDG_SESSION_TYPE", "").lower() != "x11"
        or "kde" not in desktop and "plasma" not in desktop
        or not env.get("DISPLAY")
    ):
        logger.debug("[KWIN] Automatic focus rules skipped (not KDE on X11)")
        return False

    kwrite = which("kwriteconfig6") or which("kwriteconfig5")
    kread = which("kreadconfig6") or which("kreadconfig5")
    qdbus = which("qdbus6") or which("qdbus")
    if not kwrite or not kread or not qdbus:
        logger.warning(
            "[KWIN] Could not configure browser focus rules automatically: "
            "KDE config/DBus utilities are unavailable"
        )
        return False

    def read_value(group: str, key: str, default: str = "") -> str:
        result = run(
            [
                kread, "--file", "kwinrulesrc", "--group", group,
                "--key", key, "--default", default,
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        return result.stdout.strip()

    def write_value(group: str, key: str, value: str) -> None:
        run(
            [
                kwrite, "--file", "kwinrulesrc", "--group", group,
                "--key", key, value,
            ],
            check=True,
            capture_output=True,
            text=True,
        )

    try:
        count = max(0, int(read_value("General", "count", "0") or "0"))
        existing: dict[str, str] = {}
        for index in range(1, count + 1):
            group = str(index)
            description = read_value(group, "Description")
            for platform, expected in _DESCRIPTIONS.items():
                if description == expected:
                    existing[platform] = group

        next_index = count
        for platform in platforms:
            normalized = str(platform).strip().lower()
            if normalized not in _DESCRIPTIONS:
                continue
            group = existing.get(normalized)
            if group is None:
                next_index += 1
                group = str(next_index)

            values = {
                "Description": _DESCRIPTIONS[normalized],
                "wmclass": f"promotion-{normalized}",
                **_RULES,
            }
            for key, value in values.items():
                write_value(group, key, value)

        if next_index != count:
            write_value("General", "count", str(next_index))

        run(
            [qdbus, "org.kde.KWin", "/KWin", "reconfigure"],
            check=True,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        logger.warning(
            "[KWIN] Automatic browser focus protection could not be applied: %s",
            type(exc).__name__,
        )
        return False

    logger.info(
        "[KWIN] Extreme focus protection enabled for Promotion browser windows; "
        "activate either window manually from the KDE task manager"
    )
    return True
