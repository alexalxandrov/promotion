# promotion

A modular Selenium framework with a single, no-argument entry point.

## Current workflow

1. Open the repository in VS Code and press F5.
2. Chromium opens the configured public landing page.
3. The inspector waits for the DOM, then detects visible controls and media-backed public-room link candidates.
4. The operator reviews the page manually if a normal public landing-page prompt appears.
5. The script prints candidate public rooms. Enter one number to click exactly one selected room, enter M to open a public room manually, or press Enter to skip.
6. In the selected room, the inspector detects visible chat containers, chat-related controls, and composer fields.
7. If the public chat panel is collapsed, the operator may open it manually and press Enter for a second structural scan.

The room picker is deliberately one-room-at-a-time and requires an explicit operator choice. It does not iterate through or randomly join rooms.

## What the chat inspector collects

The chat inspector records DOM structure only: element tag, role, class, ID, input type, visibility, enabled state, and counts of chat containers/composer fields. It does not read message text, usernames from messages, conversation history, or message contents. It never fills a chat field or sends a message.

The only automated room navigation is a standard Selenium click on one selected, visible, same-site public room card. It rejects known login, registration, private, premium, payment, and checkout routes. Age verification, CAPTCHA, login barriers, paid rooms, and other access controls remain manual and are not bypassed.

## Local diagnostics

The collectors package creates a timestamped local run folder under diagnostics/runs/<run-id>/ with:
- manifest.json
- summary.json
- raw_inspection.local.json
- promotion.log
- browser_console.json
- screenshots taken before and after the selected-room inspection

Screenshots, raw inspection data, logs, and browser-console entries stay local. GitHub publication is disabled in code, not merely by a YAML switch. The repository's .gitignore excludes logs/, diagnostics/runs/, diagnostics/latest.json, Python caches, and virtual environments.

## Requirements

- Python 3.10+
- Google Chrome or Chromium, or Mozilla Firefox
- Selenium 4 and PyYAML

On Parrot OS, install chromium, chromium-driver and git using apt, then verify browser and driver versions.

## Run

Create and activate a Python virtual environment, install requirements.txt, then run python main.py. The VS Code F5 configuration launches main.py in the integrated terminal, which supports the manual checkpoints.

## Configuration

- runtime.headless: false displays Chromium.
- runtime.page_load_strategy: none, eager, or normal.
- runtime.manual_review_pause: pause for manual operator review.
- inspection.dynamic_wait: maximum DOM-stability wait per phase.
- inspection.max_room_candidates: maximum media-backed public room candidates to display.
- inspection.allow_single_room_open: enable the one-room manual selection step.
- inspection.save_screenshot: save local-only screenshots.
- diagnostics.enabled: enable local diagnostic collection.
- diagnostics.retain_local_runs: number of local runs to retain.

## Safety boundary

This project is for read-only inspection of public pages and one operator-selected public room. It does not automate age/identity checks, CAPTCHA, login barriers, paid/private areas, direct messages, or unsolicited communication.
