# promotion

A modular Selenium framework with a single, no-argument entry point.

## Current workflow

1. Open the repository in VS Code and press F5.
2. The browser requests English UI text using the `en-US` locale and Accept-Language preferences. The site-entry button detector prefers `Continue`; localized `Продолжить` is only a fallback.
3. The persistent SQLite mirror pool is checked at startup. Search engines and BongaCash sources are contacted only when the pool has 10 or fewer entries; when it contains 11–20 entries, discovery reuses the saved domains and skips all search requests.
4. The registry keeps at most 20 non-primary mirrors. Each saved domain is re-probed with DNS, IP-country, ICMP, TCP/443 and HTTPS checks. IP-country results are cached locally for 30 days; a failed GeoIP lookup is retried after one hour.
5. Ukrainian `.ua` / `.укр` domains and mirror hosts whose resolved public IP is geolocated to Ukraine are excluded. A mirror with unknown IP-country data is not eligible for automatic selection. Confirmed Ukrainian hosts are deleted even if that drops the pool below 10. Other unhealthy/slow entries are deleted only while more than 10 mirrors remain. When the pool reaches 10, the next run searches to refill it toward 20.
6. Chromium opens the selected public landing page and enters through the site's ordinary Continue control when present.
7. The inspector scrolls the public room listing, accumulates unique visible public-room cards, and selects one at random after the configured collection delay.
8. Selenium clicks that public room card and waits for the room page to load.
9. The inspector opens a clearly labelled public Chat panel when needed, then detects visible chat containers, controls, and composer fields.

Search results are refreshed at the 10-entry low-water mark, not on every launch. A mirror is opened only after its HTTPS page is reachable, has BongaCams branding, and its resolved IP-country lookup has succeeded without identifying Ukraine. IP geolocation describes the resolved public address; a CDN or reverse proxy can hide the origin server's actual country. Branding and IP geolocation are indicators, not cryptographic proof of domain ownership. Do not enter credentials or payment data on discovered mirror domains.

## Mirror registry

The local database keeps up to 20 non-primary mirror candidates and their provenance:
- Domain and first/last discovery timestamps.
- Search query or official-source URL that produced the candidate.
- Latest HTTP status, final URL, page title, and classification.
- ICMP ping, TCP/443 connect time, HTTPS response time, and the selected latency source.
- A timestamped history of individual health checks and ping measurements.

Ukrainian `.ua` and `.укр` domains, plus hosts containing explicit `ua`, `ukr`, or `ukraine` labels (for example `ua.example.com` or `mirror-ua.example.com`), are rejected at discovery and removed from older databases. Resolved public IPs are also checked using the HTTPS IP geolocation endpoint; country codes are cached in SQLite. Confirmed `UA` hosts are deleted without observing the 10-entry floor. Hosts for which country lookup fails are retained for later re-checking but cannot be selected. Other unhealthy/slow entries are pruned only down to 10. Search is skipped while the pool has 11–20 entries and starts again at 10 or fewer.

The registry is local and is excluded from Git. It is not uploaded to diagnostics or GitHub. Remove `data/mirrors.sqlite3` to reset the local history.

The discovery module does not configure Tor, OnionHop, SOCKS, or HTTP proxies. Its own HTTP requests explicitly ignore environment proxy settings. Chromium is launched with `--no-proxy-server`, and Firefox is configured with `network.proxy.type=0`. A system-level VPN or network tunnel is outside the application and must be disabled separately by the operator.

## What the chat inspector collects

The chat inspector records DOM structure only: element tag, role, class, ID, input type, visibility, enabled state, and counts of chat containers/composer fields. It does not read message text, usernames from messages, conversation history, or message contents. It never fills a chat field or sends a message.

Automated room navigation is limited to one randomly selected, visible public room card per run on the selected host. It rejects known login, registration, private, premium, payment, and checkout routes. Age verification, CAPTCHA, login barriers, paid rooms, and other access controls are not solved or bypassed.

Whenever the word `security` appears anywhere in the page title or visible body text (case-insensitive), the adapter immediately switches to the next already-probed eligible mirror, preserving the selected public-room path where possible. The first detection also switches; there is no initial Back attempt. If no alternate mirror remains, it uses Back and stops rather than attempting to defeat the page's security checks. This deliberately broad rule can also match ordinary page text that mentions security.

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
- `search_engines` and `search_queries`: sources used when the saved pool reaches the 10-entry low-water mark (Yandex, DuckDuckGo, and Bing are configured by default).
- `official_sources`: BongaCash pages used during a low-water refill to identify operator-mentioned domains.
- `max_mirrors` / `min_mirrors`: pool capacity and search low-water mark (20 / 10).
- `geoip_timeout_seconds` / `geoip_cache_days`: IP-country lookup timeout and successful-result cache lifetime.
- `max_candidates`: number of recent domains shown in the run summary; the persistent registry itself is capped at 20 non-primary mirrors.
- `max_probe_candidates`: maximum number of saved mirror candidates actively pinged/probed on each run (capped at 20).
- `max_latency_ms`: maximum acceptable network latency for automatic host selection (default 1500 ms). The fastest reachable branded host below the threshold is selected. If every valid host is slower, the fastest valid host is selected and reported as degraded.
- `ping_timeout_seconds`: per-host ICMP timeout before TCP/443 fallback (default 1.5 seconds).

Inspection settings remain in `config/settings.yaml`, including random room-selection mode, the candidate collection delay, and page/room time budgets.

## Safety boundary

This project is for read-only inspection of public pages and one operator-selected public room. It does not automate age/identity checks, CAPTCHA, login barriers, paid/private areas, direct messages, or unsolicited communication. Search is refreshed only at the 10-mirror low-water mark. Mirror country checks use resolved public IP addresses and do not establish the physical location of an origin hidden behind a CDN or reverse proxy.
