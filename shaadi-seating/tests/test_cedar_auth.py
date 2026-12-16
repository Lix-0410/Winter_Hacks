"""Tests for Cedar policy evaluation against policies/seating.cedar."""

import unittest

from src.core.cedar_auth import CedarAuthorizer


class TestCedarAuth(unittest.TestCase):
    def test_wedding_planner_full_permissions(self) -> None:
        auth = CedarAuthorizer()
        for action in ("view", "generate", "solve", "resolve", "explain", "override_lock"):
            decision = auth.authorize(
                principal={"role": "WeddingPlanner"},
                action=action,
                resource={"locked": True, "rsvp_open": True},
            )
            self.assertTrue(decision.allowed, f"Expected WeddingPlanner to be allowed for {action}")

    def test_coordinator_cannot_generate_locked_or_override_without_emergency(self) -> None:
        auth = CedarAuthorizer()

        self.assertTrue(auth.authorize({"role": "Coordinator"}, "resolve", {"locked": True}).allowed)
        self.assertFalse(auth.authorize({"role": "Coordinator"}, "generate", {"locked": True}).allowed)
        self.assertFalse(
            auth.authorize({"role": "Coordinator"}, "override_lock", {"locked": True}, {"emergency": False}).allowed
        )
        self.assertTrue(
            auth.authorize({"role": "Coordinator"}, "override_lock", {"locked": True}, {"emergency": True}).allowed
        )

    def test_family_head_scoped_view_and_rsvp(self) -> None:
        auth = CedarAuthorizer()

        own = auth.authorize(
            principal={"role": "FamilyHead", "family_id": "FAM-010"},
            action="view",
            resource={"family_id": "FAM-010"},
        )
        other = auth.authorize(
            principal={"role": "FamilyHead", "family_id": "FAM-010"},
            action="view",
            resource={"family_id": "FAM-099"},
        )
        self.assertTrue(own.allowed)
        self.assertFalse(other.allowed)

        rsvp_open = auth.authorize({"role": "FamilyHead"}, "submit_rsvp", {"rsvp_open": True})
        rsvp_closed = auth.authorize({"role": "FamilyHead"}, "submit_rsvp", {"rsvp_open": False})
        self.assertTrue(rsvp_open.allowed)
        self.assertFalse(rsvp_closed.allowed)
