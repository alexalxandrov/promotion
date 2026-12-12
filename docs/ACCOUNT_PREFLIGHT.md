# Account preflight

Account preflight runs after each configured adapter opens its official landing page and before the room-inspection scenario starts.

## Statuses

- `AUTHENTICATED`: a positive, visible account-control signal was found (for example, an account/profile control or a sign-out control). Only this status admits the platform worker.
- `NO_SESSION`: a login control, authentication form/path, or Chaturbate anonymous-session label was found. This means the browser profile is not visibly signed in; it does **not** prove that an account does not exist.
- `ACCOUNT_RESTRICTED`: a visible top-level account notice contains an explicit suspension, ban, disablement, lock, or account-restriction phrase. Room-specific chat restrictions are excluded.
- `ACCESS_GATE`: a visible CAPTCHA, Cloudflare, age-verification, or other manual access gate is present. The gate is not solved or bypassed.
- `UNKNOWN`: the page has no conclusive account signal, the page did not become ready, the current URL is not on the configured official host, or an inspection failed.

## Admission rules

Only `AUTHENTICATED` is admitted. In dual-browser mode each platform is evaluated independently:

- If both pass, both workers run concurrently.
- If one passes, only that worker runs; the other platform is skipped.
- If neither passes, room discovery, chat inspection, and message actions are not started.

The check waits up to eight seconds for visible account UI to settle. An inconclusive result fails closed.

## Privacy and limitations

The check reads only the current URL and visible DOM structure/text needed to classify the page. It does not read cookies, local/session storage, credentials, private messages, or network tokens. It does not click controls, submit forms, sign in, refresh access challenges, switch accounts, or attempt account recovery.

This is a conservative UI check, not a platform API verification. Site markup can change; ambiguous pages intentionally return `UNKNOWN` instead of assuming authentication.

## Site-specific positive UI signals

- Chaturbate: the visible `[data-testid="user-header-menu"]` account header control is treated as authenticated. Its known anonymous header markers (`#header_login` and `.HeaderTopRow__anon-buttons`) are treated as unauthenticated signals.
- Stripchat: visible avatar/profile/user-menu controls are searched across all discovered header roots, rather than only the first element matching a generic header selector. The selectors are scoped to the site header to avoid matching model cards elsewhere on the page.
- A visible sign-out control is a positive signal on either platform.

The preflight result's `reason` field records the positive signal used. If a site redesign changes these elements, the result remains `UNKNOWN` until the selectors are updated and tested.
