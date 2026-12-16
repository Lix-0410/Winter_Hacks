"""Cedar policy evaluator backed strictly by cedarpy and policies/seating.cedar."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import cedarpy

from src.config import POLICY_PATH


@dataclass(frozen=True)
class DemoUser:
    """Authenticated demo user mapped from a fixed bearer token."""

    token: str
    id: str
    role: str
    family_id: str
    label: str


DEMO_USERS: dict[str, DemoUser] = {
    "planner-token": DemoUser(
        token="planner-token",
        id="priya_planner",
        role="WeddingPlanner",
        family_id="",
        label="Priya (WeddingPlanner)",
    ),
    "coord-token": DemoUser(
        token="coord-token",
        id="rohan_coord",
        role="Coordinator",
        family_id="",
        label="Rohan (Coordinator)",
    ),
    "family-001-token": DemoUser(
        token="family-001-token",
        id="sharma_head",
        role="FamilyHead",
        family_id="FAM-001",
        label="Dada Mohan (FamilyHead • FAM-001)",
    ),
    "family-007-token": DemoUser(
        token="family-007-token",
        id="harish_head",
        role="FamilyHead",
        family_id="FAM-007",
        label="Uncle Harish (FamilyHead • FAM-007)",
    ),
}


def resolve_token(token: str | None) -> DemoUser | None:
    """Resolve a bearer token to a DemoUser, or return None if missing/invalid."""
    if not token:
        return None
    cleaned = token.strip()
    if cleaned.lower().startswith("bearer "):
        cleaned = cleaned[7:].strip()
    return DEMO_USERS.get(cleaned)


@dataclass(frozen=True)
class AuthDecision:
    """Result of evaluating a Cedar authorization request via cedarpy."""

    allowed: bool
    effect: str
    reason: str
    matched_policies: list[str]


class CedarAuthorizer:
    """Loads policies/seating.cedar and evaluates authorization strictly via cedarpy."""

    def __init__(self, policy_path: Path | None = None) -> None:
        self.policy_path = policy_path or POLICY_PATH
        self.raw_text = self.policy_path.read_text(encoding="utf-8")

    def authorize(
        self,
        principal: dict,
        action: str,
        resource: dict | None = None,
        context: dict | None = None,
    ) -> AuthDecision:
        """Evaluate Cedar deny-by-default semantics using cedarpy."""
        res = resource or {}
        ctx = context or {}
        role = str(principal.get("role", "Anonymous"))
        user_id = str(principal.get("id", role.lower()))
        res_id = str(res.get("id", "winter-shaadi-2026"))

        entities = [
            {
                "uid": {"type": "User", "id": user_id},
                "attrs": {"family_id": str(principal.get("family_id", ""))},
                "parents": [{"type": "Role", "id": role}],
            },
            {"uid": {"type": "Role", "id": role}, "attrs": {}, "parents": []},
            {
                "uid": {"type": "Event", "id": res_id},
                "attrs": {
                    "family_id": str(res.get("family_id", "__all__")),
                    "locked": bool(res.get("locked", False)),
                    "rsvp_open": bool(res.get("rsvp_open", True)),
                },
                "parents": [],
            },
        ]
        request = {
            "principal": f'User::"{user_id}"',
            "action": f'Action::"{action}"',
            "resource": f'Event::"{res_id}"',
            "context": {"emergency": bool(ctx.get("emergency", False))},
        }

        result = cedarpy.is_authorized(request, self.raw_text, entities)
        if result.diagnostics.errors:
            raise RuntimeError(f"Cedar evaluation error: {result.diagnostics.errors}")

        allowed = result.decision == cedarpy.Decision.Allow
        reasons = list(result.diagnostics.reasons or [])
        return AuthDecision(
            allowed=allowed,
            effect="permit" if allowed else "deny",
            reason=f"Cedar ({'Allow' if allowed else 'Deny'}) for role={role}, action={action}.",
            matched_policies=reasons,
        )
