# Player diagnostics

The app keeps full logs, browser console output, full-page screenshots and raw inspection data on the local machine.

When `diagnostics.publish_player_diagnostics` is enabled, the first three failed room attempts also produce a narrowly scoped player diagnostic:
- A screenshot of the largest visible player/video subtree only, when such an element exists.
- A JSON snapshot of player/video containers, their visible controls, video readiness values and basic page DOM counts.

Chat subtrees are excluded from candidate screenshots. Chat messages, cookies, browser storage, account/session profile data, full-page screenshots and network request URLs are never included in the published bundle.

The selected PNG/JSON files are pushed to the dedicated `diagnostics/latest` branch of the configured `alexalxandrov/promotion` GitHub repository. That repository is public, so the published player-area screenshot and structural JSON are publicly readable. The uploader uses the existing local Git remote credentials and never reads or stores a GitHub token.

Set `publish_player_diagnostics: false` in `config/settings.yaml` to disable publication.
