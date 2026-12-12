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
message value is populated from the completed run result, so it remains `—`
while that result is not yet available.

The monitor is optional: without PySide6 or a visible display, the normal
command-line run continues without opening a dashboard.
