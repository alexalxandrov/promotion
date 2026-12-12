# Performance profiling

This branch adds timing-only diagnostics to the inspection scenario. It does not change
navigation decisions, room selection, message counts, message intervals, retry limits,
browser settings, or protective/access-gate handling.

## Reading the measurements

Each worker emits `[PERF]` log records with the platform, stage, and elapsed milliseconds.
The final result also includes a `performance_metrics` object with sample count, total,
average, minimum, and maximum duration per stage.

Important stages:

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
runs. The room-to-chat metric can include normal page/render delay; it is not an
isolated server-response measurement.

Cloudflare and other protective/access gates are intentionally not instrumented or
modified by this patch. The existing gate coordinator and all of its waits remain
unchanged. No timing metric is used to shorten or bypass a gate.
