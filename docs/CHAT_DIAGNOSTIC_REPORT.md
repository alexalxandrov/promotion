# Public Chat Diagnostic Report

Date: 2026-12-12
Branch: `main`

## Scope

Read-only review of the public-chat path after the three-template configuration change. No live platform session was available, so this report distinguishes code-confirmed behavior from runtime hypotheses.

## Current configuration

- Three distinct message templates are configured in `main.py`.
- Chat sending is enabled in configuration for both platform adapters.
- The per-platform worker limit remains `MAX_PUBLIC_MESSAGES_PER_PLATFORM_RUN = 2`.
- The Stripchat and Chaturbate adapters share the bounded sender implementation.
- The scenario invokes the sender after the public-room inspection reports a usable chat composer, and records the returned status in the room result/log.

## Findings

### 1. A configured message does not prove a message was sent

The sender has several early-exit outcomes, including:
- no configured message;
- per-run send limit reached;
- current page is not classified as a public room;
- protective/access gate detected;
- room-level chat restriction;
- public chat or composer unavailable/disabled;
- send control unavailable or disabled;
- click attempted but delivery could not be confirmed.

Therefore, the most useful evidence from a real run is the structured `message_send.status` and the corresponding `[CHAT MESSAGE]` log line. A room being opened successfully is not equivalent to a successful chat send.

### 2. The Chaturbate diagnostic draft is still a separate legacy string

`platforms/chaturbate/adapter.py` retains `CHAT_DRAFT_PROBE_TEXT = "hiiii)"`. The active sender uses the configured template pool, but the separate draft-probe path can still use the legacy string. This can make a diagnostic draft differ from the message selected by the active sender. The scenario's active send path calls `send_public_chat_message`, not the draft-probe method.

### 3. The two-message cap is per platform worker, not per room

The counter `_send_attempt_count` is held by the adapter instance and is not reset on room navigation. The configured value of 2 therefore caps attempts across the worker's run. It is not a promise that two messages will be sent: attempts may be blocked by room state or platform restrictions.

### 4. Template selection advances on reserved send attempts

The selected template index is based on `_send_attempt_count`. The counter is consumed immediately before the send-control interaction. If execution exits before that reservation point, a later attempt may select the same template again. This is distinct from successful-delivery counting.

## Runtime diagnosis needed

To establish why chat appears not to work, inspect one run's log/report and capture:
1. platform name and room URL (redact account-identifying information);
2. `chat_ui.chat_root_found` and `chat_ui.composer_enabled`;
3. `message_send.status`, `attempted`, and `sent`;
4. the matching `[CHAT MESSAGE]` log line;
5. whether the platform itself displays a room-level chat restriction or account-level limitation.

Do not infer success from a click alone; the implementation requires delivery confirmation.

## Verification status

- The GitHub Actions run associated with commit `5c722a8af0ff205a849e85fd31586b73aa5ff1d7` completed successfully.
- The job's Python compilation and unit-test steps both passed.
- This is static/code-path verification only; it is not a live-platform delivery test.

## Conclusion

The configuration and sender wiring are present, and the unit-test workflow passed. The available repository evidence does not establish a single definitive runtime cause for the user's observation. The next diagnostic input should be the structured `message_send.status` from an actual run, not a speculative change to the sending logic.

## Runtime evidence: `output.log` (2026-12-12)

The repository's `output.log` contains a real dual-window run beginning at 11:46:56.

Observed delivery confirmations:
- Stripchat: `sent_confirmed` twice, with counters `1/2` and `2/2`.
- Chaturbate: `sent_confirmed` twice, with counters `1/2` and `2/2`.
- After the Stripchat cap was reached, subsequent room visits correctly returned `send_limit_reached`.
- No `ERROR` or `Traceback` entries were found in the captured log.

This is positive runtime evidence that both public-chat send paths worked during this run. The confirmation is stronger than a button-click event: the sender requires the composer to clear and the chat message-node count to increase (`composer_cleared_and_message_node_added`).

Limitations:
- The log records message lengths and delivery status, not the actual text, so it cannot prove which of the three templates appeared or whether the two delivered texts were different.
- The captured log ends at 11:50:01 without a final `Finished.` line. It is therefore a partial run capture, not evidence that the entire process shut down cleanly.
- Continued room navigation after two sends is expected: the cap applies to chat sends per platform worker, not to room inspection/navigation.

The `output.log` file is already present in the repository root on `main`: [output.log](../output.log).
