# promotion

A modular Selenium automation framework with a single, no-argument entry point.

## Current status

The first implementation stage provides:

- `main.py` as the only application entry point and orchestrator starter;
- YAML-based runtime configuration;
- Selenium WebDriver lifecycle management;
- a registry for platform adapters and scenarios;
- a BongaCams adapter limited to the public landing page;
- an inspection scenario that records page title, URL, public links and visible form controls.

This initial build does **not** log in, register accounts, enter rooms, send messages, initiate private sessions, make purchases, or bypass age, CAPTCHA, authentication or other access controls.

## Requirements

- Python 3.10+
- Google Chrome or Mozilla Firefox
- A network connection to the configured public website

Selenium Manager normally resolves the matching browser driver automatically. If your environment blocks driver downloads, install a compatible driver using your distribution's package manager.

## Install

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
```

## Run

```bash
python main.py
```

There are no command-line flags. Platform and scenario selection are stored in `config/settings.yaml`.

## Configuration

Default settings:

- platform: `bongacams`
- scenario: `inspect`
- browser: `chrome`
- headless: `false`

Change these values in `config/settings.yaml`. Platform URLs and enablement are defined in `config/platforms.yaml`.

## Project layout

```text
main.py
core/
  browser.py
  config.py
  context.py
  logger.py
  orchestrator.py
  registry.py
  safety.py
platforms/
  base.py
  bongacams/
    adapter.py
scenarios/
  inspect_interface.py
config/
  settings.yaml
  platforms.yaml
logs/
requirements.txt
```

## Logs

Runtime logs are written to the console and `logs/promotion.log`. Optional page screenshots are disabled by default and can be enabled in `config/settings.yaml`.

## Adding a platform

1. Implement the `PlatformAdapter` contract in `platforms/<platform>/adapter.py`.
2. Add the platform's HTTPS public entry URL to `config/platforms.yaml`.
3. Register the adapter in `main.py`'s `build_registry()`.

## Adding a scenario

Create a scenario class with an `execute(context, platform)` method and register it in `build_registry()`. The current safety policy deliberately allows only the `inspect` scenario. Any future communication workflow must be restricted to test environments or recipients with documented, explicit opt-in.

## Design notes

- No Docker dependency.
- No stealth or anti-detection modifications.
- No automated interaction with age gates, CAPTCHA, login barriers or paid/private areas.
- Explicit Selenium waits are used instead of fixed sleeps.
