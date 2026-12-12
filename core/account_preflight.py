"""Read-only account/session preflight for configured public platforms.

The check uses only visible page structure and visible account notices. It does not
read cookies, browser storage, credentials, private messages, or network tokens.
"""
from __future__ import annotations

import time
from urllib.parse import urlsplit


AUTHENTICATED = "AUTHENTICATED"
NO_SESSION = "NO_SESSION"
ACCOUNT_RESTRICTED = "ACCOUNT_RESTRICTED"
ACCESS_GATE = "ACCESS_GATE"
UNKNOWN = "UNKNOWN"

DEFAULT_TIMEOUT_SECONDS = 8.0
DEFAULT_POLL_INTERVAL_SECONDS = 0.5

_ACCOUNT_SURFACE_SCRIPT = r"""
const site = String(arguments[0] || '').toLowerCase();
const visible = (el) => {
  if (!el) return false;
  const rect = el.getBoundingClientRect();
  const style = getComputedStyle(el);
  return rect.width > 0 && rect.height > 0 &&
    style.display !== 'none' && style.visibility !== 'hidden' &&
    Number(style.opacity) !== 0;
};
const normalize = (value) => String(value || '')
  .replace(/\s+/g, ' ').trim().toLowerCase();
const labelOf = (el) => normalize([
  el.innerText || '', el.getAttribute('aria-label') || '',
  el.getAttribute('title') || '', el.value || ''
].join(' '));
// Collect every plausible page-header root. querySelector() can otherwise
// select an unrelated nested "header" component and miss the real account menu.
const headerRoots = Array.from(document.querySelectorAll(
  'header, [role="banner"], #header, .header, [class*="header" i]'
)).filter(visible).slice(0, 30);
const headerNodes = Array.from(new Set(headerRoots.flatMap(root => [
  root, ...Array.from(root.querySelectorAll('*'))
])));
const controls = headerNodes.filter(el =>
  el.matches && el.matches(
    'a, button, [role="button"], input[type="button"], input[type="submit"], ' +
    '[data-testid*="login" i], [aria-label*="login" i], [aria-label*="log in" i]'
  ) && visible(el)
);
const exactLogin = /^(log ?in|sign ?in|login|signin|войти|авторизация)$/i;
const loginVisible = controls.some(el => exactLogin.test(labelOf(el))) ||
  (site === 'chaturbate' && visible(document.querySelector('#header_login'))) ||
  (site === 'chaturbate' && visible(document.querySelector('.HeaderTopRow__anon-buttons')));
const passwordVisible = Array.from(document.querySelectorAll('input[type="password"]'))
  .some(visible);
const logoutVisible = controls.some(el => /^(log ?out|sign ?out|logout|выйти)$/i.test(labelOf(el)));
const accountSelectors = [
  // Chaturbate's authenticated header has a dedicated, documented UI test id;
  // its anonymous header instead uses HeaderTopRow__anon-buttons / #header_login.
  '[data-testid="user-header-menu"]',
  // Shared semantic account controls.
  '[data-testid*="account" i]', '[data-testid*="profile" i]',
  '[data-testid*="user-menu" i]', '[aria-label*="account" i]',
  '[aria-label*="profile" i]', '[aria-label*="user menu" i]',
  '[title*="profile" i]', '[title*="account" i]',
  '[id="header_user"]', '[id="header_user_info"]',
  '[class~="header_user"]', '[class*="user-menu" i]',
  '[id*="account-menu" i]', '[class*="account-menu" i]',
  // Stripchat presents the signed-in account as a profile/avatar control in
  // its site header. Scope these selectors to header roots, not model cards.
  '[data-testid*="avatar" i]', '[class*="avatar" i]',
  '[class*="profile-icon" i]', '[class*="user-icon" i]',
  '[class*="account-icon" i]',
  'a[href*="/settings" i]', 'a[href*="/profile" i]', 'a[href*="/logout" i]'
].join(',');
const accountNodes = headerNodes.filter(el =>
  el.matches && el.matches(accountSelectors) && visible(el)
);
const positiveLabels = /^(log ?out|sign ?out|logout|выйти|my account|my profile|account settings|profile settings)$/i;
const labelledAccountControl = controls.some(el => positiveLabels.test(labelOf(el)));
const accountControlVisible = accountNodes.length > 0 || labelledAccountControl;
const accountSignal = logoutVisible ? 'visible_logout_control' :
  (accountNodes.some(el => el.matches('[data-testid="user-header-menu"]'))
    ? 'chaturbate_user_header_menu'
    : (accountNodes.length > 0 ? 'header_account_or_avatar_control' :
      (labelledAccountControl ? 'labelled_account_control' : null)));
const headerText = normalize(headerRoots.map(el => el.innerText || '').join(' '));
const bodyText = normalize(document.body ? document.body.innerText : '');
const anonymous = /\bstatus\s*:\s*anonymous\b/i.test(headerText + ' ' + bodyText.slice(0, 5000));

const chatRelated = (el) => Boolean(el.closest(
  '[id*="chat" i], [class*="chat" i], [data-testid*="chat" i], ' +
  '[id*="message" i], [class*="message" i], [data-testid*="message" i]'
));
const noticeNodes = Array.from(document.querySelectorAll(
  'h1, h2, h3, [role="alert"], [role="status"], ' +
  '[data-testid*="account" i], [data-testid*="restriction" i], ' +
  '[id*="account" i], [class*="account" i], [role="dialog"], [class*="modal" i]'
)).filter(el => visible(el) && !chatRelated(el)).slice(0, 60);
const noticeText = normalize([
  document.title || '',
  ...noticeNodes.map(el => el.innerText || el.textContent || '')
].join(' '));
const restrictionMarkers = [
  'your account has been suspended',
  'account has been suspended',
  'your account is suspended',
  'account suspended',
  'your account has been disabled',
  'account has been disabled',
  'account disabled',
  'your account has been banned',
  'account has been banned',
  'account banned',
  'your account has been restricted',
  'account has been restricted',
  'account restricted',
  'your account has been blocked',
  'account has been blocked',
  'account blocked',
  'your account has been locked',
  'account has been locked',
  'account locked',
  'your account is currently limited',
  'account temporarily limited',
  'account deactivated',
  'account terminated'
];
const restrictionMarker = restrictionMarkers.find(marker => noticeText.includes(marker)) || null;
return {
  ready_state: document.readyState || 'unknown',
  body_present: Boolean(document.body),
  login_visible: loginVisible,
  password_visible: passwordVisible,
  anonymous,
  account_control_visible: accountControlVisible,
  account_signal: accountSignal,
  logout_visible: logoutVisible,
  restriction_marker: restrictionMarker
};
"""


class AccountPreflight:
    """Classify one platform session and fail closed when the result is uncertain."""

    def __init__(
        self,
        logger,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        poll_interval_seconds: float = DEFAULT_POLL_INTERVAL_SECONDS,
    ) -> None:
        self.logger = logger
        self.timeout_seconds = max(0.0, float(timeout_seconds))
        self.poll_interval_seconds = max(0.1, float(poll_interval_seconds))

    @staticmethod
    def _result(platform_name: str, status: str, reason: str, url: str) -> dict:
        try:
            parsed = urlsplit(url)
            safe_url = f"{parsed.scheme}://{parsed.netloc}{parsed.path}"
        except Exception:
            safe_url = "unavailable"
        return {
            "platform": platform_name,
            "status": status,
            "reason": reason,
            "url": safe_url,
        }

    @staticmethod
    def classify(
        platform_name: str,
        url: str,
        surface: dict,
        gate: dict,
    ) -> tuple[str, str]:
        """Pure status classification, separated from Selenium for unit testing."""
        path_parts = {
            part.casefold()
            for part in urlsplit(url).path.split("/")
            if part
        }
        auth_path = bool(
            path_parts.intersection(
                {"login", "log-in", "signin", "sign-in", "auth", "authenticate"}
            )
        )

        restriction = str(surface.get("restriction_marker") or "").strip()
        if restriction:
            return ACCOUNT_RESTRICTED, restriction

        if gate.get("detected"):
            gate_reason = str(gate.get("reason") or "protective_or_access_gate")
            if gate_reason in {
                "authentication_page",
                "login_required",
                "sign_in_required",
            }:
                return NO_SESSION, gate_reason
            if gate_reason == "gate_inspection_unavailable":
                return UNKNOWN, "gate_inspection_unavailable"
            return ACCESS_GATE, gate_reason

        if auth_path or surface.get("password_visible"):
            return NO_SESSION, "authentication_page"

        # A strong positive account signal wins over a generic login link elsewhere
        # in a site's navigation. No username or account identifier is collected.
        if surface.get("logout_visible") or surface.get("account_control_visible"):
            return AUTHENTICATED, str(
                surface.get("account_signal") or "visible_authenticated_account_control"
            )

        if surface.get("anonymous"):
            return NO_SESSION, "anonymous_session"
        if surface.get("login_visible"):
            return NO_SESSION, "login_control_visible"

        return UNKNOWN, "no_conclusive_account_signal"

    def check(self, context, platform) -> dict:
        """Check one already-opened official site landing page; never log in or click."""
        platform_name = str(getattr(platform, "name", "unknown") or "unknown")
        started = time.monotonic()
        deadline = started + self.timeout_seconds
        last_reason = "account_surface_not_ready"

        while True:
            try:
                current_url = str(context.driver.current_url or "")
                allowed_url_check = getattr(platform, "is_allowed_public_site_url", None)
                if not callable(allowed_url_check) or not allowed_url_check(current_url):
                    return self._result(
                        platform_name, UNKNOWN, "current_url_not_on_official_site", current_url
                    )

                surface = context.driver.execute_script(
                    _ACCOUNT_SURFACE_SCRIPT, platform_name
                ) or {}
                gate = platform.manual_gate_report(context) or {}
            except Exception as exc:
                result = self._result(
                    platform_name,
                    UNKNOWN,
                    f"inspection_failed:{type(exc).__name__}",
                    locals().get("current_url", ""),
                )
                self.logger.warning(
                    "[PREFLIGHT] %s status=%s reason=%s",
                    platform_name, result["status"], result["reason"],
                )
                return result

            status, reason = self.classify(
                platform_name, current_url, surface, gate
            )
            if status != UNKNOWN:
                result = self._result(platform_name, status, reason, current_url)
                self.logger.info(
                    "[PREFLIGHT] %s status=%s reason=%s",
                    platform_name, status, reason,
                )
                return result

            last_reason = reason
            ready = (
                surface.get("ready_state") in {"interactive", "complete"}
                and bool(surface.get("body_present"))
            )
            now = time.monotonic()
            if now >= deadline:
                result = self._result(
                    platform_name,
                    UNKNOWN,
                    last_reason if ready else "document_not_ready",
                    current_url,
                )
                self.logger.warning(
                    "[PREFLIGHT] %s status=%s reason=%s; platform work will be skipped",
                    platform_name, result["status"], result["reason"],
                )
                return result

            time.sleep(min(self.poll_interval_seconds, max(0.0, deadline - now)))
