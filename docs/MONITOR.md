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
