# Performance profiling

This branch adds timing-only diagnostics to the inspection scenario. It does not change
navigation decisions, room selection, message counts, message intervals, retry limits,
browser settings, or protective/access-gate handling.

## Reading the measurements

Each worker emits one `[PERF SUMMARY]` log record. Individual samples are aggregated
in memory to keep diagnostic logging overhead low. The final result includes a
`performance_metrics` object with sample count, total, average, minimum, and maximum
duration per stage.

Important stages:

- `page.readiness_probe`: elapsed time of an individual document-ready JavaScript probe.
- `listing.scan`: scanning visible public-room cards in the current listing DOM.
- `listing.scroll`: advancing the listing to expose additional cards.
- `navigation.open_listing`: dispatching navigation back to the configured public listing.
- `navigation.open_room`: opening a selected public-room candidate.
- `navigation.room_to_chat_ready`: elapsed time from the room-open timestamp until the
  public chat composer is detected as ready.
- `room.inspect_chat`, `room.inspect_video`, and `room.inspect_unlock`: time spent
  inspecting those page structures.
- `diagnostics.screenshot` and `diagnostics.player_snapshot`: local diagnostic capture
  costs.

Do not sum durations across the two browser workers as though they were sequential:
the workers can run concurrently. Compare the same stage and platform over equivalent
runs. The room-to-chat metric is an end-to-end wall-clock interval from the room-open
timestamp to chat-composer readiness; it is not an isolated server-response measurement.

Cloudflare and other protective/access gates are not given new checks or special-case
timers by this patch. The existing gate coordinator, detection, and waits are unchanged.
The overall `scenario.total` and room-to-chat wall-clock intervals can naturally include
time spent in an existing gate wait if a challenge occurs. Exclude such challenge periods
when comparing local page/navigation performance. No metric is used to shorten or bypass
a gate.
