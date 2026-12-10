# promotion

A modular Selenium framework with a single, no-argument entry point.

## Current status

The current inspection stage includes:

- `main.py` as the only application entry point;
- YAML-based runtime configuration;
- Selenium WebDriver with Chrome/Chromium or Firefox;
- non-blocking page navigation (`page_load_strategy: none`) followed by bounded DOM-stability polling;
- a read-only detector for links, buttons, inputs, ARIA roles and JavaScript click targets;
- a manual review checkpoint so the operator can inspect the visible browser and handle ordinary public-page navigation themselves;
- inspection details in the application log and an optional screenshot in `logs/public-page.png`.

The detector identifies likely action types but does not execute them. It does not log in, register accounts, enter rooms automatically, send messages, initiate private sessions, make purchases, confirm age, solve CAPTCHA, or bypass authentication/access controls.

## Requirements

- Python 3.10+
- Google Chrome or Chromium, or Mozilla Firefox
- A network connection to the configured public website

On Parrot OS, install Chromium and its matching driver:

```bash
sudo apt update
sudo apt install chromium chromium-driver
chromium --version
chromedriver --version
```

## Install and run

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python main.py
```

Run from the VS Code integrated terminal if you want to use the interactive manual-review pause. After the initial DOM inspection, the script pauses while the visible Chromium window remains open. Review the page, perform any appropriate public-page action manually, then return to the terminal and press Enter. The script waits again and captures the resulting public DOM.

There are no command-line flags. Platform and scenario selection are stored in `config/settings.yaml`.

## Configuration

- `runtime.headless`: set to `false` to display the browser.
- `runtime.page_load_strategy`: `none`, `eager`, or `normal`. The default `none` avoids waiting for all third-party network requests.
- `runtime.manual_review_pause`: pause for manual inspection between navigation and final capture.
- `inspection.dynamic_wait`: maximum time to wait for DOM stability in each phase.
- `inspection.save_screenshot`: save the final visible page to `logs/public-page.png`.

## Safety boundary

The project is for read-only inspection of public pages. It does not automate age/identity checks, CAPTCHA, login barriers, paid/private areas, or unsolicited communication. Any future communication workflow must be limited to test environments or recipients with documented, explicit opt-in.
