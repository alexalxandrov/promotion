"""Runtime guardrails for permitted automation actions."""
from __future__ import annotations


ALLOWED_SCENARIOS = {"inspect"}
BLOCKED_ACTIONS = {
    "send_message",
    "send_private_message",
    "join_private_session",
    "purchase",
    "bypass_verification",
}


def validate_scenario(name: str) -> None:
    if name.lower() not in ALLOWED_SCENARIOS:
        allowed = ", ".join(sorted(ALLOWED_SCENARIOS))
        raise PermissionError(
            f"Scenario '{name}' is not enabled in this build. Allowed: {allowed}"
        )


def assert_action_allowed(action: str) -> None:
    if action.lower() in BLOCKED_ACTIONS:
        raise PermissionError(f"Action is blocked by the safety policy: {action}")
