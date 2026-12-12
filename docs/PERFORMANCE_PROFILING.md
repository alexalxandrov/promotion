# Performance profiling

This branch adds timing-only diagnostics to the inspection scenario. It does not change
navigation decisions, room selection, message counts, message intervals, retry limits,
browser settings, or protective/access-gate handling.

## Reading the measurements

Each worker emits periodic `[PERF SUMMARY]` records (at most once every 20 seconds
while measured operations are occurring), plus a final summary on normal completion
or when the worker stops at an access gate. Individual samples are aggregated in memory
to keep diagnostic logging overhead low. The final result includes a `performance_metrics`
object with sample count, total, average, minimum, and maximum duration per stage,
plus total worker wall time when the scenario completes normally.

Important stages:

- `page.readiness_probe`: elapsed time of an individual document-ready JavaScript probe.
  It deliberately excludes the existing protective-gate watchdog.
- `listing.scan` and `listing.scroll`: full visible public-room discovery and listing scrolls.
- `listing.dom_candidate_query`: only the browser-side JavaScript query that enumerates
  anchors, walks card ancestors, and reads visibility/media/name metadata. Compare this
  with `listing.scan` to identify Python-side filtering and adapter overhead.
- `navigation.card_dom_lookup_click`: fresh DOM lookup, card centering, and the atomic
  public-card click. It excludes the subsequent route verification and the optional
  diagnostic screenshot.
- `diagnostics.post_click_screenshot`: optional screenshot capture immediately after a
  successful card click; treat this as diagnostic overhead, not site navigation time.
- `navigation.direct_fallback_request_excluded`: Stripchat's existing validated
  `driver.get` fallback after a failed card click. This duration can include browser
  page-load waits or an access interstitial, so report it separately and **exclude it
  from normal navigation speedup comparisons**.
- `navigation.open_listing`, `navigation.open_room`, and `navigation.refresh_page`:
  public listing/room navigation and explicit page refreshes.
- `navigation.room_to_chat_ready`: elapsed time from the room-open timestamp until the
  public chat composer is detected as ready.
- `site.inspect_public_page`, `site.entry_control`, and `site.cookie_consent`: initial
  public-page structure inspection and site-entry controls.
- `room.inspect_chat`, `room.inspect_video`, `room.inspect_unlock`, and
  `room.open_chat_panel`: time spent inspecting or opening those UI structures.
- `chat.send_message_call`: duration of an existing message-send call. The configured
  message count and inter-message delay are not changed by this instrumentation.
- `diagnostics.screenshot` and `diagnostics.player_snapshot`: local diagnostic capture
  costs.

Do not sum durations across the two browser workers as though they were sequential:
the workers can run concurrently. Compare the same stage and platform over equivalent
runs. The room-to-chat metric is an end-to-end wall-clock interval from the room-open
timestamp to chat-composer readiness; it is not an isolated server-response measurement.

Cloudflare and other protective/access gates receive no new checks, no new timers, and
no behavior changes in this patch. The existing gate coordinator, detection, and waits
remain unchanged. The overall `scenario.total` and room-to-chat wall-clock intervals can
naturally include time spent in an existing gate wait if a challenge occurs. Exclude
runs with an active challenge when comparing local page/navigation performance. No
metric is used to shorten or bypass a gate.
