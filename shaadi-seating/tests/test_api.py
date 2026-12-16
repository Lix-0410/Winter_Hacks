"""Integration tests for token auth, Cedar scoping, stale-plan cleanup, and capacity errors."""

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.api.app import create_app
from src.store import SeatingRepository


class TestApiEndpoints(unittest.TestCase):
    def test_auth_regeneration_family_scope_and_capacity_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = SeatingRepository(db_path=tmp_path / "test.db", json_dir=tmp_path / "json")
            client = TestClient(create_app(repo=repo))

            # Unauthenticated API call must be rejected (never defaults to WeddingPlanner)
            unauth = client.get("/api/events/test-wed")
            self.assertEqual(unauth.status_code, 401)

            # Generate initial 80-guest event as WeddingPlanner
            gen = client.post(
                "/api/events/generate",
                json={"event_id": "test-wed", "guest_count": 80, "table_count": 10, "seed": 7},
                headers={"Authorization": "Bearer planner-token"},
            )
            self.assertEqual(gen.status_code, 200)
            self.assertTrue(gen.json()["plan"]["valid"])
            self.assertEqual(len(gen.json()["event"]["guests"]), 80)

            # Coordinator adds two late RSVPs (revision advances to 2 and 3)
            for fam in ("Kapoor", "Verma"):
                rsvp = client.post(
                    "/api/events/test-wed/rsvp",
                    json={
                        "family_name": fam,
                        "family_size": 4,
                        "include_draught_free_elder": True,
                        "wheelchair_count": 1,
                        "separate_from_uncle": True,
                    },
                    headers={"Authorization": "Bearer coord-token"},
                )
                self.assertEqual(rsvp.status_code, 200)
                self.assertTrue(rsvp.json()["plan"]["valid"])

            # Regenerating the same event_id with 60 guests must clear stale revision 3 plans
            regen = client.post(
                "/api/events/generate",
                json={"event_id": "test-wed", "guest_count": 60, "table_count": 8, "seed": 9},
                headers={"Authorization": "Bearer planner-token"},
            )
            self.assertEqual(regen.status_code, 200)
            fetched = client.get(
                "/api/events/test-wed",
                headers={"Authorization": "Bearer planner-token"},
            )
            self.assertEqual(fetched.status_code, 200)
            fetched_body = fetched.json()
            self.assertEqual(fetched_body["plan"]["revision"], 1)
            self.assertEqual(len(fetched_body["plan"]["assignments"]), 60)
            self.assertTrue(fetched_body["plan"]["valid"])

            # FamilyHead cannot read full event (403) but CAN read /api/my-family
            full_denied = client.get(
                "/api/events/test-wed",
                headers={"Authorization": "Bearer family-001-token"},
            )
            self.assertEqual(full_denied.status_code, 403)

            my_fam = client.get(
                "/api/my-family?event_id=test-wed",
                headers={"Authorization": "Bearer family-001-token"},
            )
            self.assertEqual(my_fam.status_code, 200)
            fam_body = my_fam.json()
            self.assertEqual(fam_body["family_id"], "FAM-001")
            self.assertNotIn("constraints", fam_body)
            self.assertGreaterEqual(len(fam_body["seats"]), 1)

            # Oversized RSVP returns 409 Conflict with shortfall instead of saving an invalid plan
            # 8 tables * 10 = 80 base seats; adding 25 guests pushes 60 -> 85 > 80
            for idx in range(3):
                resp = client.post(
                    "/api/events/test-wed/rsvp",
                    json={
                        "family_name": f"BigFam{idx}",
                        "family_size": 9,
                        "include_draught_free_elder": False,
                        "wheelchair_count": 0,
                        "separate_from_uncle": False,
                    },
                    headers={"Authorization": "Bearer coord-token"},
                )
                if idx == 2:
                    self.assertEqual(resp.status_code, 409)
                    self.assertIn("more table", resp.json()["detail"])
