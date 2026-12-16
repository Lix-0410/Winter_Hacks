"""Integration tests for FastAPI endpoints and Cedar role enforcement."""

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.api.app import create_app
from src.store import SeatingRepository


class TestApiEndpoints(unittest.TestCase):
    def test_api_generate_solve_rsvp_and_auth(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = SeatingRepository(db_path=tmp_path / "test.db", json_dir=tmp_path / "json")
            client = TestClient(create_app(repo=repo))

            health = client.get("/api/health")
            self.assertEqual(health.status_code, 200)
            self.assertEqual(health.json()["status"], "ok")

            index = client.get("/")
            self.assertEqual(index.status_code, 200)
            self.assertIn("Shaadi Seating", index.text)

            gen = client.post(
                "/api/events/generate",
                json={"event_id": "test-wed", "guest_count": 80, "table_count": 10, "seed": 7},
                headers={"X-Role": "WeddingPlanner"},
            )
            self.assertEqual(gen.status_code, 200)
            body = gen.json()
            self.assertTrue(body["plan"]["valid"])
            self.assertEqual(len(body["event"]["guests"]), 80)

            rsvp = client.post(
                "/api/events/test-wed/rsvp",
                json={
                    "family_name": "Kapoor",
                    "family_size": 4,
                    "include_draught_free_elder": True,
                    "wheelchair_count": 1,
                    "separate_from_uncle": True,
                },
                headers={"X-Role": "Coordinator"},
            )
            self.assertEqual(rsvp.status_code, 200)
            rsvp_data = rsvp.json()
            self.assertTrue(rsvp_data["plan"]["valid"])
            self.assertEqual(len(rsvp_data["event"]["guests"]), 84)
            self.assertTrue(len(rsvp_data["plan"]["diff"]["added_guests"]) == 4)

            forbidden = client.post(
                "/api/events/test-wed/solve",
                headers={"X-Role": "FamilyHead"},
            )
            self.assertEqual(forbidden.status_code, 403)
