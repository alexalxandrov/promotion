# promotion

A modular Selenium framework with a single, no-argument entry point.

## Current workflow

1. Press F5 in VS Code (or run \`python main.py\`).
2. Chromium opens the configured public landing page.
3. The DOM inspector identifies visible controls and prints safe action classifications.
4. The program pauses for the operator to review the page manually.
5. After Enter, it inspects the resulting public page and runs the diagnostics collectors.
6. A privacy-filtered report is written to \`diagnostics/latest.json\`. When the local Git checkout is clean, on branch \`main\`, synced with \`origin/main\`, and authenticated, the collector attempts to publish that one report file to this repository.

## Diagnostics collectors

The \`collectors/\` package creates a timestamped local run folder:

\`\`\`text
diagnostics/
  latest.json                 # filtered report; safe for GitHub
  runs/
    <run-id>/
      manifest.json           # local run manifest
      raw_inspection.local.json
      promotion.log
      browser_console.json
      screenshots/
        before_manual_review.png
        after_manual_review.png
\`\`\`

The local \`diagnostics/runs/\` directory is Git-ignored. Screenshots, raw logs, raw inspection output, browser-console messages, page text, full URLs, and arbitrary button labels are **not uploaded**. The tracked \`diagnostics/latest.json\` contains browser/driver versions, timings, DOM element counts, action-type counts, and allowlisted generic labels such as "Continue"; unknown labels are redacted.

Automatic publishing is deliberately conservative. It only targets this repository's \`origin\`, only on branch \`main\`, only when the worktree has no unrelated changes, and only when local \`main\` exactly matches \`origin/main\` before the diagnostics commit. If these conditions are not met or Git authentication is unavailable, the report remains locally at \`diagnostics/latest.json\` and the run still completes.

The collector retains the five most recent local runs by default. Configure this under \`diagnostics.retain_local_runs\` in \`config/settings.yaml\`.

## Requirements

- Python 3.10+
- Google Chrome or Chromium, or Mozilla Firefox
- Selenium 4 and PyYAML
- A network connection to the configured public website
- Git installed and authenticated for automatic report publication

On Parrot OS:

\`\`\`bash
sudo apt update
sudo apt install chromium chromium-driver git
chromium --version
chromedriver --version
\`\`\`

## Install and run

\`\`\`bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py
\`\`\`

For the manual checkpoint, run with the VS Code integrated terminal selected for the Python debugger (not the Debug Console), or run \`python main.py\` in that terminal.

## Configuration

- \`runtime.headless\`: \`false\` displays Chromium.
- \`runtime.page_load_strategy\`: \`none\`, \`eager\`, or \`normal\`.
- \`runtime.manual_review_pause\`: pause for manual operator review.
- \`inspection.dynamic_wait\`: maximum DOM-stability wait per phase.
- \`inspection.save_screenshot\`: capture local-only screenshots.
- \`diagnostics.enabled\`: enable diagnostic collection.
- \`diagnostics.publish_safe_report\`: attempt to publish the filtered report.
- \`diagnostics.retain_local_runs\`: number of local runs to retain.

## Safety boundary

The project is for read-only inspection of public pages. It does not automate age/identity checks, CAPTCHA, login barriers, paid/private areas, or unsolicited communication. Any future communication workflow must be limited to test environments or recipients with documented, explicit opt-in.
