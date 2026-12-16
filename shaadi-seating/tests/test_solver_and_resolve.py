"""Tests for 400-guest generation, constraint solving, and minimal-disruption late RSVP re-solving."""

import unittest

from src.config import SolverConfig
from src.core import (
    build_late_rsvp_family,
    explain_plan,
    generate_winter_wedding,
    resolve_late_rsvp,
    solve_seating,
    validate_plan,
)


class TestSolverAndResolve(unittest.TestCase):
    def test_400_guest_solve_satisfies_all_hard_constraints(self) -> None:
        event = generate_winter_wedding(guest_count=400, table_count=44, seed=42)
        self.assertEqual(len(event.guests), 400)
        self.assertEqual(len(event.tables), 44)

        plan = solve_seating(event, SolverConfig(initial_time_limit_sec=3.0))
        self.assertTrue(plan.valid)
        self.assertEqual(len(plan.assignments), 400)

        is_valid, violations, _, _ = validate_plan(event, plan.assignments)
        self.assertTrue(is_valid)
        self.assertEqual([v for v in violations if v.severity == "hard"], [])

        table_map = {t.id: t for t in event.tables}
        for guest in event.guests:
            if guest.category == "grandparent":
                self.assertFalse(table_map[plan.assignments[guest.id]].near_draught)

        harish = next(g for g in event.guests if "Uncle Harish" in g.name)
        vikram = next(g for g in event.guests if "Uncle Vikram" in g.name)
        self.assertNotEqual(plan.assignments[harish.id], plan.assignments[vikram.id])

    def test_late_rsvp_family_rebalances_with_minimal_disruption(self) -> None:
        event = generate_winter_wedding(guest_count=400, table_count=44, seed=42)
        initial_plan = solve_seating(event, SolverConfig(initial_time_limit_sec=2.5))
        self.assertTrue(initial_plan.valid)

        new_guests, new_constraints = build_late_rsvp_family(
            existing_event=event,
            family_name="Chopra",
            family_size=5,
            include_draught_free_elder=True,
            wheelchair_count=1,
            separate_from_uncle=True,
        )
        updated_event, new_plan = resolve_late_rsvp(
            event=event,
            previous_plan=initial_plan,
            new_guests=new_guests,
            new_constraints=new_constraints,
        )

        self.assertEqual(len(updated_event.guests), 405)
        self.assertTrue(new_plan.valid)
        self.assertEqual(new_plan.revision, 2)
        self.assertIsNotNone(new_plan.diff)
        self.assertEqual(len(new_plan.diff.added_guests), 5)
        self.assertLessEqual(new_plan.diff.displaced_count, 20)

        explanation = explain_plan(updated_event, new_plan)
        self.assertEqual(explanation["hard_violations"], [])
        self.assertEqual(explanation["total_guests"], 405)
