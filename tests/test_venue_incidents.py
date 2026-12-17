"""Tests for day-of venue incidents: heater failure, draught, and out-of-use tables."""

import tempfile
import unittest
from pathlib import Path

from fastapi.testclient import TestClient

from src.api.app import create_app
from src.solver import (
    CapacityError,
    apply_venue_incident,
    resolve_venue_incident,
    solve_seating_cpsat,
    validate_plan,
)
from src.config import SolverConfig
from src.store import SeatingRepository
from src.synth import generate_winter_wedding


def _small_event():
    event = generate_winter_wedding(event_id="inc", guest_count=80, table_count=12, seed=3)
    plan = solve_seating_cpsat(event, SolverConfig(initial_time_limit_sec=4.0, num_workers=2))
    assert plan.valid
    return event, plan


def _busiest_table(event, plan):
    counts: dict[str, int] = {}
    for tid in plan.assignments.values():
        counts[tid] = counts.get(tid, 0) + 1
    return max(counts, key=counts.get)


class TestVenueIncidents(unittest.TestCase):
    def test_incidents_do_not_stack_and_restore_is_exact(self) -> None:
        event, _ = _small_event()
        tid = event.tables[0].id
        orig = event.tables[0]

        hit = apply_venue_incident(event, tid, "heater_failed", "tripped")
        t = next(x for x in hit.tables if x.id == tid)
        self.assertEqual(t.warmth_score, max(1, orig.warmth_score - 5))
        self.assertTrue(t.near_draught)

        # Applying another incident starts from the original values, not the damaged ones
        again = apply_venue_incident(hit, tid, "draught")
        t2 = next(x for x in again.tables if x.id == tid)
        self.assertEqual(t2.warmth_score, max(1, orig.warmth_score - 2))

        restored = apply_venue_incident(again, tid, "none")
        t3 = next(x for x in restored.tables if x.id == tid)
        self.assertEqual((t3.warmth_score, t3.near_draught, t3.available, t3.incident),
                         (orig.warmth_score, orig.near_draught, True, "none"))

    def test_out_of_use_table_is_emptied_and_plan_stays_valid(self) -> None:
        event, plan = _small_event()
        tid = _busiest_table(event, plan)
        new_event, new_plan = resolve_venue_incident(event, plan, tid, "out_of_use", "flooded")
        self.assertTrue(new_plan.valid)
        self.assertNotIn(tid, new_plan.assignments.values())
        self.assertGreater(new_plan.diff.displaced_count, 0)
        self.assertIn("out of use", new_plan.diff.reason)
        # Only the guests who sat there should have to move
        at_table = {g for g, t in plan.assignments.items() if t == tid}
        moved = {m.guest_id for m in new_plan.diff.moved_guests}
        self.assertTrue(at_table <= moved)

    def test_unavailable_table_is_flagged_by_validator(self) -> None:
        event, plan = _small_event()
        tid = _busiest_table(event, plan)
        broken = apply_venue_incident(event, tid, "out_of_use")
        valid, violations, _, _ = validate_plan(broken, plan.assignments)
        self.assertFalse(valid)
        self.assertIn("TABLE_UNAVAILABLE", {v.code for v in violations})

    def test_harmless_incident_moves_nobody(self) -> None:
        event, plan = _small_event()
        empty = [t.id for t in event.tables if t.id not in set(plan.assignments.values())]
        sensitive_tables = {
            plan.assignments[g.id] for g in event.guests if g.needs_draught_free
        }
        target = empty[0] if empty else next(
            t.id for t in event.tables if t.id not in sensitive_tables and t.near_draught
        )
        _, new_plan = resolve_venue_incident(event, plan, target, "draught")
        self.assertTrue(new_plan.valid)
        self.assertEqual(new_plan.diff.displaced_count, 0)

    def test_losing_too_many_tables_is_rejected_with_shortfall(self) -> None:
        event, plan = _small_event()
        # Knock out tables one by one until the venue can no longer seat everyone
        current_event, current_plan = event, plan
        with self.assertRaises(CapacityError) as ctx:
            for t in event.tables:
                current_event, current_plan = resolve_venue_incident(
                    current_event, current_plan, t.id, "out_of_use"
                )
        self.assertGreaterEqual(ctx.exception.shortfall, 1)


class TestIncidentApi(unittest.TestCase):
    def test_roles_preview_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            repo = SeatingRepository(db_path=tmp_path / "t.db", json_dir=tmp_path / "json")
            client = TestClient(create_app(repo=repo))
            planner = {"Authorization": "Bearer planner-token"}
            coord = {"Authorization": "Bearer coord-token"}
            family = {"Authorization": "Bearer family-001-token"}

            gen = client.post(
                "/api/events/generate",
                json={"event_id": "inc-api", "guest_count": 80, "table_count": 12, "seed": 3},
                headers=planner,
            )
            self.assertEqual(gen.status_code, 200)
            plan = gen.json()["plan"]
            counts: dict[str, int] = {}
            for tid in plan["assignments"].values():
                counts[tid] = counts.get(tid, 0) + 1
            busiest = max(counts, key=counts.get)
            url = f"/api/events/inc-api/tables/{busiest}/incident"

            # FamilyHead is forbidden; unknown table is 404
            self.assertEqual(client.post(url, json={"incident": "out_of_use"}, headers=family).status_code, 403)
            self.assertEqual(
                client.post("/api/events/inc-api/tables/NOPE/incident", json={"incident": "draught"}, headers=planner).status_code,
                404,
            )
            self.assertEqual(client.post(url, json={"incident": "bogus"}, headers=planner).status_code, 422)

            # Preview does not persist anything
            prev = client.post(url, json={"incident": "out_of_use", "preview": True}, headers=coord)
            self.assertEqual(prev.status_code, 200)
            self.assertTrue(prev.json()["preview"])
            stored = client.get("/api/events/inc-api", headers=planner).json()
            self.assertEqual(stored["plan"]["revision"], 1)
            self.assertTrue(next(t for t in stored["event"]["tables"] if t["id"] == busiest)["available"])

            # Applying it for real persists and bumps the revision
            real = client.post(url, json={"incident": "out_of_use", "note": "flooded"}, headers=coord)
            self.assertEqual(real.status_code, 200)
            self.assertTrue(real.json()["plan"]["valid"])
            stored = client.get("/api/events/inc-api", headers=planner).json()
            self.assertEqual(stored["plan"]["revision"], 2)
            tbl = next(t for t in stored["event"]["tables"] if t["id"] == busiest)
            self.assertFalse(tbl["available"])
            self.assertEqual(tbl["incident_note"], "flooded")

            # Restore brings it back
            back = client.post(url, json={"incident": "none"}, headers=planner)
            self.assertEqual(back.status_code, 200)
            stored = client.get("/api/events/inc-api", headers=planner).json()
            self.assertTrue(next(t for t in stored["event"]["tables"] if t["id"] == busiest)["available"])


if __name__ == "__main__":
    unittest.main()
