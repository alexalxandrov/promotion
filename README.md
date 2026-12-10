# promotion

A modular Selenium framework with a single, no-argument entry point.

## Current workflow

1. Open the repository in VS Code and press F5.
2. The browser requests English UI text using the `en-US` locale and Accept-Language preferences. The site-entry button detector prefers `Continue`; localized `Продолжить` is only a fallback.
3. At startup, the mirror discovery module searches the configured web search engines and BongaCash affiliate announcements over a direct connection. Ukrainian mirror domains (`.ua` and `.укр`) are excluded, including legacy entries already stored in SQLite.
4. The local SQLite registry keeps at most 20 non-primary mirror candidates. Every run refreshes search evidence and probes the saved/current candidates; ICMP is preferred, with TCP/443 and HTTPS response-time fallbacks when ICMP is filtered.
5. Candidates that are unreachable, fail the BongaCams page check, or exceed the configured latency threshold are removed while the registry has more than 10 mirrors. The pool is never pruned below 10; when it reaches that floor, the next startup search replenishes it toward 20. The configured primary domain is tracked separately and does not count toward the mirror pool.
6. Chromium opens the selected public landing page and enters through the site's ordinary Continue control when present.
7. The inspector scrolls the public room listing, accumulates unique visible public-room cards, and selects one at random after the configured collection delay.
8. Selenium clicks that public room card and waits for the room page to load.
9. The inspector opens a clearly labelled public Chat panel when needed, then detects visible chat containers, controls, and composer fields.

Search-engine results are actively used as candidate inputs on every run, not merely archived. Candidates are opened only after an HTTPS probe confirms a reachable page, BongaCams branding, and acceptable response latency. This is still not cryptographic proof of ownership: a lookalike site can copy branding. Do not enter credentials or payment data on discovered mirror domains.

## Mirror registry

The local database keeps up to 20 non-primary mirror candidates and their provenance:
- Domain and first/last discovery timestamps.
- Search query or official-source URL that produced the candidate.
- Latest HTTP status, final URL, page title, and classification.
- ICMP ping, TCP/443 connect time, HTTPS response time, and the selected latency source.
- A timestamped history of individual health checks and ping measurements.

Ukrainian `.ua` and `.укр` domains are rejected at discovery and removed from older databases. The health pass deletes bad/slow mirror entries only while more than 10 remain; fresh discovery runs on every startup so the pool can be replenished.

The registry is local and is excluded from Git. It is not uploaded to diagnostics or GitHub. Remove `data/mirrors.sqlite3` to reset the local history.

The discovery module does not configure Tor, OnionHop, SOCKS, or HTTP proxies. Its own HTTP requests explicitly ignore environment proxy settings. Chromium is launched with `--no-proxy-server`, and Firefox is configured with `network.proxy.type=0`. A system-level VPN or network tunnel is outside the application and must be disabled separately by the operator.

## What the chat inspector collects

The chat inspector records DOM structure only: element tag, role, class, ID, input type, visibility, enabled state, and counts of chat containers/composer fields. It does not read message text, usernames from messages, conversation history, or message contents. It never fills a chat field or sends a message.

Automated room navigation is limited to one randomly selected, visible public room card per run on the selected host. It rejects known login, registration, private, premium, payment, and checkout routes. Age verification, CAPTCHA, login barriers, paid rooms, and other access controls are not solved or bypassed.

When a page visibly reports a security verification/check (English or Russian), the inspector uses an explicit page Back/Назад control, falling back to browser history Back if no such control exists. If the verification interstitial appears again after the browser has left it, the adapter switches to the next already-probed healthy mirror, preserving the selected public-room path where possible. If no alternate mirror is available, it backs out and stops rather than attempting to defeat the verification.

## Local diagnostics

The collectors package creates a timestamped local run folder under `diagnostics/runs/<run-id>/` with:
- manifest.json
- summary.json
- raw_inspection.local.json
- promotion.log
- browser_console.json
- screenshots taken before and after the selected-room inspection

Screenshots, raw inspection data, logs, browser-console entries, and the mirror database stay local. GitHub publication is disabled in code. The repository's .gitignore excludes logs/, diagnostics/runs/, local SQLite files, Python caches, and virtual environments.

## Requirements

- Python 3.10+
- Google Chrome or Chromium, or Mozilla Firefox
- Selenium 4 and PyYAML

The mirror discovery module uses only the Python standard library; no additional package is required.

On Parrot OS, install chromium, chromium-driver, git, and `iputils-ping` using apt, then verify browser and driver versions. The script falls back to TCP/443 timing if the `ping` executable is unavailable or ICMP replies are filtered.

## Run

Create and activate a Python virtual environment, install requirements.txt, then run `python main.py`. The VS Code F5 configuration launches main.py in the integrated terminal, which supports the manual checkpoints.

## Configuration

Console output defaults to `DEBUG` in `config/settings.yaml`. Search-provider requests, discovered domains, DNS resolution, each ICMP ping, TCP/443 fallback, HTTPS response, selection reason, and browser navigation are printed as they happen. The browser and document language are also logged so you can check whether the site honored the English locale request.

The mirror settings are under `platforms.bongacams.mirror_discovery` in `config/platforms.yaml`:
- `enabled`: enable or disable discovery.
- `database_path`: local SQLite registry path.
- `request_timeout`: timeout per direct HTTP request.
- `search_engines` and `search_queries`: sources checked at each run (Yandex, DuckDuckGo, and Bing are configured by default).
- `official_sources`: BongaCash pages used to identify operator-mentioned domains.
- `max_candidates`: number of recent domains shown in the run summary; every discovered domain and source is still saved.
- `max_probe_candidates`: maximum number of mirror candidates actively pinged/probed on each run; fresh search results are checked before older saved candidates.
- `max_latency_ms`: maximum acceptable network latency for automatic host selection (default 1500 ms). The fastest reachable branded host below the threshold is selected. If every valid host is slower, the fastest valid host is selected and reported as degraded.
- `ping_timeout_seconds`: per-host ICMP timeout before TCP/443 fallback (default 1.5 seconds).

Inspection settings remain in `config/settings.yaml`, including random room-selection mode, the candidate collection delay, and page/room time budgets.

## Safety boundary

This project is for read-only inspection of public pages and one operator-selected public room. It does not automate age/identity checks, CAPTCHA, login barriers, paid/private areas, direct messages, or unsolicited communication. Search results are actively used, probed, and ranked. A branded result can be opened automatically for read-only inspection, but its ownership is not cryptographically verified.
