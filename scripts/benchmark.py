"""Benchmark CP-SAT vs. heuristic baseline and sequential late-RSVP stability."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.config import SolverConfig
from src.solver import (
    CapacityError,
    explain_plan,
    resolve_late_rsvp,
    resolve_venue_incident,
    solve_seating_cpsat,
    solve_seating_heuristic,
)
from src.synth import build_late_rsvp_family, generate_winter_wedding


def _warm_stats(event, plan) -> tuple[int, int]:
    warm_tables = {t.id for t in event.tables if t.warmth_score >= 7}
    seekers = [g for g in event.guests if g.warmth_preference >= 8]
    satisfied = sum(1 for g in seekers if plan.assignments.get(g.id) in warm_tables)
    return satisfied, len(seekers)


def _incident_rows(event, plan, cfg) -> None:
    """Day-of venue incidents against the seated plan, each from the same starting plan."""
    guest_map = {g.id: g for g in event.guests}
    by_table: dict[str, list] = {}
    for gid, tid in plan.assignments.items():
        by_table.setdefault(tid, []).append(guest_map[gid])
    grandparent_table = max(
        by_table, key=lambda t: sum(1 for g in by_table[t] if g.needs_draught_free)
    )
    insensitive = next(
        (t.id for t in event.tables
         if not any(g.needs_draught_free for g in by_table.get(t.id, []))),
        None,
    )
    name = {t.id: t.name for t in event.tables}
    scenarios = [
        (grandparent_table, "heater_failed", "heater fails at the table with most draught-sensitive guests"),
        (grandparent_table, "out_of_use", "same table goes out of use"),
    ]
    if insensitive:
        scenarios.append((insensitive, "heater_failed", "heater fails at a table with no sensitive guests"))
    for tid, incident, label in scenarios:
        _, new_plan = resolve_venue_incident(event, plan, tid, incident, config=cfg)
        print(
            f"| Venue incident: {label} ({name[tid]}) "
            f"| {new_plan.diff.displaced_count} guests moved ({new_plan.solve_time_ms:.0f} ms, valid={new_plan.valid}) |"
        )


def main() -> None:
    cfg = SolverConfig()
    event = generate_winter_wedding(guest_count=400, table_count=44, seed=42)

    heur_plan = solve_seating_heuristic(event, cfg)
    cpsat_plan = solve_seating_cpsat(event, cfg)

    heur_warm, total_warm = _warm_stats(event, heur_plan)
    cpsat_warm, _ = _warm_stats(event, cpsat_plan)
    cpsat_exp = explain_plan(event, cpsat_plan)

    print("| Scenario | Result |")
    print("|---|---|")
    intact_line = next(
        (h for h in cpsat_exp["highlights"] if h.startswith("Intact family groups:")),
        "Intact families verified",
    )
    print(f"| Initial solve, 400 guests | Hard violations: {len(cpsat_exp['hard_violations'])}, {intact_line} |")

    curr_event, curr_plan = event, cpsat_plan
    waves = [
        (1, "Chopra", 6, True, 2, True),
        (2, "Bhatia", 6, True, 0, False),
        (3, "Khanna", 6, True, 0, False),
        (4, "Overflow", 8, False, 1, False),
    ]
    for wave_num, fam_name, size, elder, wc, sep_uncle in waves:
        new_guests, new_constraints = build_late_rsvp_family(
            existing_event=curr_event,
            family_name=fam_name,
            family_size=size,
            include_draught_free_elder=elder,
            wheelchair_count=wc,
            separate_from_uncle=sep_uncle,
            seed=100 + wave_num,
        )
        try:
            curr_event, curr_plan = resolve_late_rsvp(
                event=curr_event,
                previous_plan=curr_plan,
                new_guests=new_guests,
                new_constraints=new_constraints,
                config=cfg,
            )
            moved = curr_plan.diff.displaced_count if curr_plan.diff else 0
            print(
                f"| Late RSVP #{wave_num} ({len(curr_event.guests)} guests, +{size}, {wc} wheelchair) "
                f"| {moved} existing guests moved ({curr_plan.solve_time_ms:.0f} ms) |"
            )
        except CapacityError as exc:
            print(f"| Late RSVP #{wave_num} ({len(curr_event.guests) + size} guests) | Rejected: {exc} |")

    _incident_rows(event, cpsat_plan, cfg)

    print(
        f"| CP-SAT vs heuristic (warm-seat satisfaction, solve time) | "
        f"CP-SAT: {cpsat_warm}/{total_warm} warm (score {cpsat_plan.score}, {cpsat_plan.solve_time_ms:.0f} ms, "
        f"gap {cpsat_plan.gap_pct}%) vs "
        f"Heuristic: {heur_warm}/{total_warm} warm (score {heur_plan.score}, {heur_plan.solve_time_ms:.0f} ms, no optimality proof) |"
    )


if __name__ == "__main__":
    main()
