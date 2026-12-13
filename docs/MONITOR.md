# Compact desktop monitor

The Promotion monitor is a separate PySide6 process. It keeps the Qt event loop
out of Selenium's execution thread and reads a small atomically-written JSON
snapshot from `logs/monitor_state.json`.

## Linux/X11

Install the GUI dependency when it is not already available:

```bash
python -m pip install 'PySide6>=6.7,<7'
```

Run the application normally with `python main.py`. On a visible Linux session
with `DISPLAY` set, the compact 350 × 260 px monitor starts automatically.
The window is frameless, stays above ordinary windows, and can be dragged with
the left mouse button. Use the small `×` control or press `Esc` to close the
monitor only; the main run continues.

The three network indicators measure TCP connection setup time to port 443,
not ICMP echo latency. `DRIVER OK` means the local WebDriver service process is
alive; it is intentionally not a concurrent WebDriver command against a page.
Account labels come from the existing account preflight result. The total
message value counts confirmed messages and is updated as the scenario reports
completed room results.

The hardware line displays the CPU package temperature from the Linux
`coretemp` hwmon device (the `Package id 0` sensor), refreshed once per
second. It displays `CPU N/A` when that sensor is unavailable. The indicator
is green below 70°C, yellow from 70°C to below 85°C, and red at 85°C or higher.
Fan RPM is not displayed because this system does not currently expose a
supported fan tachometer reading through hwmon.

The monitor is optional: without PySide6 or a visible display, the normal
command-line run continues without opening a dashboard.

## Keep Promotion browsers in the background (KDE Plasma / X11)

On Linux/X11, Chrome is started with a platform-specific X11 window class:
`promotion-stripchat` and `promotion-chaturbate`. Chromium's Linux
`--class` switch sets the window's `WM_CLASS`, allowing KWin rules to target
only these Promotion windows rather than every Chrome window.

Promotion configures these two per-window rules automatically before launching
Chrome. It writes only its own uniquely named entries to the current user's
`kwinrulesrc`, preserves existing KWin rules, and asks KWin to reload its
configuration. No administrator privileges or manual KDE settings are needed.
The rules are scoped to the two Promotion window classes and do not change the
global focus-stealing policy for other applications.

The focus-stealing prevention level is forced to **Extreme** for these windows.
KWin denies unsolicited focus requests, while leaving **Accept focus** unchanged
so keyboard input still works after you manually activate a browser from its
ordinary KDE task-manager entry.

KWin documents that Extreme requires explicit user activation, and that window
rules can target individual applications. See
[KWin focus stealing prevention](https://docs.kde.org/stable_kf6/en/kwin-x11/kcontrol/windowbehaviour-x11/)
and [KWin window rules](https://docs.kde.org/stable_kf6/en/kwin-x11/kcontrol/windowspecific-x11/).
