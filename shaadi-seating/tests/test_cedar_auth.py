"""Tests for strict cedarpy evaluation against policies/seating.cedar and token resolution."""

import unittest

from src.core.cedar_auth import CedarAuthorizer, resolve_token


class TestCedarAuth(unittest.TestCase):
    def test_wedding_planner_full_permissions(self) -> None:
        auth = CedarAuthorizer()
        for action in ("view", "generate", "solve", "resolve", "explain", "override_lock"):
            decision = auth.authorize(
                principal={"id": "priya", "role": "WeddingPlanner", "family_id": ""},
                action=action,
                resource={"id": "e1", "family_id": "__all__", "locked": True, "rsvp_open": True},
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

    def test_family_head_scoped_view_and_non_empty_family_id_required(self) -> None:
        auth = CedarAuthorizer()

        own = auth.authorize(
            principal={"id": "f1", "role": "FamilyHead", "family_id": "FAM-010"},
            action="view",
            resource={"id": "e1", "family_id": "FAM-010"},
        )
        other = auth.authorize(
            principal={"id": "f1", "role": "FamilyHead", "family_id": "FAM-010"},
            action="view",
            resource={"id": "e1", "family_id": "FAM-099"},
        )
        full_event = auth.authorize(
            principal={"id": "f1", "role": "FamilyHead", "family_id": "FAM-010"},
            action="view",
            resource={"id": "e1", "family_id": "__all__"},
        )
        empty_bypass = auth.authorize(
            principal={"id": "f_empty", "role": "FamilyHead", "family_id": ""},
            action="view",
            resource={"id": "e1", "family_id": ""},
        )
        self.assertTrue(own.allowed)
        self.assertFalse(other.allowed)
        self.assertFalse(full_event.allowed)
        self.assertFalse(empty_bypass.allowed)

        rsvp_open = auth.authorize(
            {"role": "FamilyHead", "family_id": "FAM-010"}, "submit_rsvp", {"rsvp_open": True}
        )
        rsvp_closed = auth.authorize(
            {"role": "FamilyHead", "family_id": "FAM-010"}, "submit_rsvp", {"rsvp_open": False}
        )
        self.assertTrue(rsvp_open.allowed)
        self.assertFalse(rsvp_closed.allowed)

    def test_resolve_token(self) -> None:
        self.assertIsNone(resolve_token(None))
        self.assertIsNone(resolve_token("invalid-token"))
        planner = resolve_token("Bearer planner-token")
        self.assertIsNotNone(planner)
        self.assertEqual(planner.role, "WeddingPlanner")
