# Public Chat Diagnostic Report

Date: 2026-12-12
Branch: `main`

## Scope

Read-only review of the public-chat path after the three-template configuration change. No live platform session was available, so this report distinguishes code-confirmed behavior from runtime hypotheses.

## Current configuration

- Four distinct message templates are configured in `main.py`.
- Chat sending is enabled in configuration for both platform adapters.
- The per-room send limit is `MAX_PUBLIC_MESSAGES_PER_ROOM = 2`; each normalized public-room path has its own counter.
- The Stripchat and Chaturbate adapters share the bounded sender implementation.
- The scenario offers messages after the public-room inspection reports a usable chat composer. Each message requires a separate exact `SEND` confirmation in an interactive terminal; non-interactive runs do not send messages. The room result/log records each attempted send and its delivery confirmation.

## Findings

### 1. A configured message does not prove a message was sent

The sender has several early-exit outcomes, including:
- no configured message;
- per-room send limit reached;
- current page is not classified as a public room;
- protective/access gate detected;
- room-level chat restriction;
- public chat or composer unavailable/disabled;
- send control unavailable or disabled;
- click attempted but delivery could not be confirmed.

Therefore, the most useful evidence from a real run is the structured `message_send.status` and the corresponding `[CHAT MESSAGE]` log line. A room being opened successfully is not equivalent to a successful chat send.

### 2. The Chaturbate diagnostic draft is still a separate legacy string

`platforms/chaturbate/adapter.py` retains `CHAT_DRAFT_PROBE_TEXT = "hiiii)"`. The active sender uses the configured template pool, but the separate draft-probe path can still use the legacy string. This can make a diagnostic draft differ from the message selected by the active sender. The scenario's active send path calls `send_public_chat_message`, not the draft-probe method.

### 3. The configured 2–4 cap is per room visit

The adapter derives a stable room key from the normalized public-room URL path and reserves at most the configured number of attempts for the current visit. The counter is reset when a new room visit begins, including a later visit to the same path. A same-room page reload does not begin a new visit. The run-wide attempt counter is used only for template rotation and diagnostics; it does not impose a platform-wide send cap. A room may receive fewer messages when the operator declines, the composer is unavailable, or a platform restriction is detected.

### 4. Template selection advances on reserved send attempts

The selected template index is based on `_send_attempt_count`. Previewing a message does not consume an attempt; the counter advances immediately before the send-control interaction. The first four configured templates are distinct, so a room configured for up to four messages can present distinct drafts during that visit.

## Runtime diagnosis needed

To establish why chat appears not to work, inspect one run's log/report and capture:
1. platform name and room URL (redact account-identifying information);
2. `chat_ui.chat_root_found` and `chat_ui.composer_enabled`;
3. each entry in `message_batch.message_sends`, including `status`, `attempted`, and `sent`;
4. the matching `[CHAT APPROVAL]` and `[CHAT MESSAGE]` log lines;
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
- The captured run predates this per-room correction and shows two confirmed sends per platform worker.
- It does not demonstrate the new independent per-room behavior; that must be verified by the updated unit tests and a fresh run.
- No `ERROR` or `Traceback` entries were found in the captured log.

This is positive runtime evidence that both public-chat send paths worked during this run. The confirmation is stronger than a button-click event: the sender requires the composer to clear and the chat message-node count to increase (`composer_cleared_and_message_node_added`).

Limitations:
- The log records message lengths and delivery status, not the actual text, so it cannot prove which of the three templates appeared or whether the two delivered texts were different.
- The captured log ends at 11:50:01 without a final `Finished.` line. It is therefore a partial run capture, not evidence that the entire process shut down cleanly.
- Continued room navigation after two sends is expected: the cap applies to chat sends per room, not to room inspection/navigation.

The legacy root-level `output.log` has been removed from the active branch and added to `.gitignore`. This PR does not rewrite Git history, so the previously committed copy remains accessible in earlier commits; do not add new runtime logs to the public repository.


## Per-room limit correction

The active implementation validates a configured limit of 2–4 messages, resets the attempt counter at the start of every new room visit, and records sends per room visit rather than enforcing a platform-wide cap. Each public message is presented to the operator and requires an exact `SEND` confirmation; non-interactive runs cannot send. Configured intervals are applied between confirmed sends. A send that is clicked but not confirmed is never retried automatically. Protective/access checks, room-level chat restrictions, public-composer validation, and delivery confirmation remain unchanged. The historical `output.log` predates this workflow and does not demonstrate the current approval path.
