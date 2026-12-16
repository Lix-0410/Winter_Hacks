"""Fixed demo users and token resolution for hackathon authentication."""

from __future__ import annotations

from dataclasses import dataclass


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
