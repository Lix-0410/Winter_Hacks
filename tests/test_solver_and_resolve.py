"""Tests for CP-SAT solver, heuristic baseline comparison, sequential late RSVPs, and capacity pre-checks."""

import unittest

from src.config import SolverConfig
from src.solver import (
    CapacityError,
    explain_plan,
    resolve_late_rsvp,
    solve_seating_cpsat,
    solve_seating_heuristic,
    validate_plan,
)
from src.synth import build_late_rsvp_family, generate_winter_wedding


class TestSolverAndResolve(unittest.TestCase):
    def test_cpsat_400_guests_satisfies_constraints_and_outperforms_heuristic(self) -> None:
        event = generate_winter_wedding(guest_count=400, table_count=44, seed=42)
        cpsat_plan = solve_seating_cpsat(event, SolverConfig(initial_time_limit_sec=3.5))
        heur_plan = solve_seating_heuristic(event, SolverConfig(initial_time_limit_sec=1.0))

        self.assertTrue(cpsat_plan.valid)
        self.assertTrue(heur_plan.valid)
        self.assertEqual(len(cpsat_plan.assignments), 400)
        self.assertGreaterEqual(cpsat_plan.score, heur_plan.score)
        self.assertIn(cpsat_plan.solver_status, ("OPTIMAL", "FEASIBLE"))
        self.assertIsNotNone(cpsat_plan.objective)
        self.assertIsNotNone(cpsat_plan.best_bound)
        self.assertIsNotNone(cpsat_plan.gap_pct)

        is_valid, violations, _, _ = validate_plan(event, cpsat_plan.assignments)
        self.assertTrue(is_valid)
        self.assertEqual([v for v in violations if v.severity == "hard"], [])

        table_map = {t.id: t for t in event.tables}
        for guest in event.guests:
            if guest.category == "grandparent":
                self.assertFalse(table_map[cpsat_plan.assignments[guest.id]].near_draught)

        harish = next(g for g in event.guests if "Uncle Harish" in g.name)
        vikram = next(g for g in event.guests if "Uncle Vikram" in g.name)
        self.assertNotEqual(cpsat_plan.assignments[harish.id], cpsat_plan.assignments[vikram.id])

    def test_sequential_late_rsvps_minimize_moves_and_enforce_capacity(self) -> None:
        event = generate_winter_wedding(guest_count=400, table_count=44, seed=42)
        plan = solve_seating_cpsat(event, SolverConfig(initial_time_limit_sec=3.0))
        self.assertTrue(plan.valid)

        # Add 3 sequential late families of 5-6 guests each (400 -> 406 -> 412 -> 417)
        for wave, fam_name in enumerate(["Chopra", "Bhatia", "Khanna"], start=1):
            size = 6 if wave <= 2 else 5
            new_guests, new_constraints = build_late_rsvp_family(
                existing_event=event,
                family_name=fam_name,
                family_size=size,
                include_draught_free_elder=True,
                wheelchair_count=1 if wave == 1 else 0,
                separate_from_uncle=(wave == 1),
                seed=100 + wave,
            )
            event, plan = resolve_late_rsvp(
                event=event,
                previous_plan=plan,
                new_guests=new_guests,
                new_constraints=new_constraints,
            )
            self.assertTrue(plan.valid)
            self.assertIsNotNone(plan.diff)
            # Stability objective prevents wedding-wide reshuffles across all waves
            self.assertLessEqual(plan.diff.displaced_count, 15)

        explanation = explain_plan(event, plan)
        self.assertEqual(explanation["hard_violations"], [])
        self.assertEqual(explanation["total_guests"], 417)

        # Adding a 4th large family exceeds effective seat capacity and must raise CapacityError
        too_many, extra_c = build_late_rsvp_family(
            existing_event=event,
            family_name="Overflow",
            family_size=10,
            include_draught_free_elder=False,
            wheelchair_count=1,
            seed=200,
        )
        with self.assertRaises(CapacityError) as ctx:
            resolve_late_rsvp(event=event, previous_plan=plan, new_guests=too_many, new_constraints=extra_c)
        self.assertGreater(ctx.exception.shortfall, 0)
        self.assertGreaterEqual(ctx.exception.tables_needed, 1)
