"""OR-Tools CP-SAT optimal seating solver with warm-start hints and RSVP stability objective."""

from __future__ import annotations

import time
from collections import defaultdict

from ortools.sat.python import cp_model

from src.config import SolverConfig, Weights
from src.solver.heuristic import PlacementState, build_incremental_hint, solve_seating_heuristic
from src.solver.validator import (
    CapacityError,
    check_event_capacity,
    guest_warmth_score,
    validate_plan,
)
from src.models import SeatingPlan, WeddingEvent

_SCALE = 100


def solve_seating_cpsat(
    event: WeddingEvent,
    config: SolverConfig | None = None,
    weights: Weights | None = None,
    previous_assignments: dict[str, str] | None = None,
    time_limit_sec: float | None = None,
) -> SeatingPlan:
    """Solve seating using OR-Tools CP-SAT with exact constraints and stability objective."""
    check_event_capacity(event)
    cfg = config or SolverConfig()
    w = weights or Weights()
    t0 = time.monotonic()

    state = PlacementState(event)
    units = state.build_atomic_units()
    guest_map = state.guest_map
    tables = event.tables
    table_idx_by_id = {t.id: idx for idx, t in enumerate(tables)}

    for unit in units:
        u_set = set(unit)
        for gid in unit:
            if state.separate_adj.get(gid, set()) & (u_set - {gid}):
                raise CapacityError(
                    "Conflicting must_together and must_separate constraints on the same guests."
                )

    # Generate a fast valid warm-start solution so CP-SAT has an immediate feasible incumbent
    # and spends its time budget optimizing rather than breaking table symmetry from scratch.
    hint_budget = min(0.5, (time_limit_sec or cfg.initial_time_limit_sec) * 0.25)
    if previous_assignments:
        hint_plan = build_incremental_hint(event, previous_assignments, weights=w)
        if not hint_plan.valid:
            hint_plan = solve_seating_heuristic(
                event,
                config=SolverConfig(
                    initial_time_limit_sec=hint_budget,
                    max_iterations=800,
                    random_seed=cfg.random_seed,
                ),
                weights=w,
                previous_assignments=previous_assignments,
            )
    else:
        hint_plan = solve_seating_heuristic(
            event,
            config=SolverConfig(
                initial_time_limit_sec=hint_budget,
                max_iterations=800,
                random_seed=cfg.random_seed,
            ),
            weights=w,
        )
    hint_assignments = hint_plan.assignments if hint_plan.valid else {}

    model = cp_model.CpModel()
    x: dict[tuple[int, int], cp_model.IntVar] = {}
    feasible_tables_for_unit: list[list[int]] = [[] for _ in units]
    unit_wc = [sum(1 for g in u if guest_map[g].uses_wheelchair) for u in units]
    unit_needs_df = [any(guest_map[g].needs_draught_free for g in u) for u in units]

    # 1. Decision variables x[u_idx, t_idx] with domain pruning
    for u_idx, unit in enumerate(units):
        wc = unit_wc[u_idx]
        needs_df = unit_needs_df[u_idx]
        hint_tid = hint_assignments.get(unit[0])
        for t_idx, tbl in enumerate(tables):
            if needs_df and tbl.near_draught:
                continue
            if wc > tbl.wheelchair_spots:
                continue
            if len(unit) + wc * tbl.wheelchair_seat_penalty > tbl.capacity:
                continue
            var = model.NewBoolVar(f"x_{u_idx}_{t_idx}")
            x[(u_idx, t_idx)] = var
            feasible_tables_for_unit[u_idx].append(t_idx)
            if hint_assignments:
                model.AddHint(var, 1 if tbl.id == hint_tid else 0)

        if not feasible_tables_for_unit[u_idx]:
            names = ", ".join(guest_map[g].name for g in unit)
            raise CapacityError(
                f"No feasible table exists for group [{names}] (needs_draught_free={needs_df}, wheelchairs={wc}).",
                shortfall=len(unit),
                tables_needed=1,
            )

        model.AddExactlyOne(x[(u_idx, t_idx)] for t_idx in feasible_tables_for_unit[u_idx])

    # Locked guests stay at their previous table when present
    if previous_assignments:
        for u_idx, unit in enumerate(units):
            if any(guest_map[g].locked for g in unit):
                prev_tids = {previous_assignments.get(g) for g in unit if g in previous_assignments}
                if len(prev_tids) == 1:
                    prev_tid = next(iter(prev_tids))
                    if prev_tid in table_idx_by_id:
                        t_idx = table_idx_by_id[prev_tid]
                        if (u_idx, t_idx) in x:
                            model.Add(x[(u_idx, t_idx)] == 1)

    # 2. Table capacity & wheelchair clearance constraints
    for t_idx, tbl in enumerate(tables):
        vars_at_t = [(u_idx, x[(u_idx, t_idx)]) for u_idx in range(len(units)) if (u_idx, t_idx) in x]
        if not vars_at_t:
            continue
        model.Add(sum(unit_wc[u_idx] * var for u_idx, var in vars_at_t) <= tbl.wheelchair_spots)
        model.Add(
            sum(
                (len(units[u_idx]) + unit_wc[u_idx] * tbl.wheelchair_seat_penalty) * var
                for u_idx, var in vars_at_t
            )
            <= tbl.capacity
        )

    # 3. must_separate constraints between units
    unit_of_guest = {}
    for u_idx, unit in enumerate(units):
        for gid in unit:
            unit_of_guest[gid] = u_idx

    sep_unit_pairs: set[tuple[int, int]] = set()
    for c in event.constraints:
        if c.type != "must_separate":
            continue
        for i, g1 in enumerate(c.guest_ids):
            for g2 in c.guest_ids[i + 1 :]:
                if g1 in unit_of_guest and g2 in unit_of_guest:
                    u1, u2 = unit_of_guest[g1], unit_of_guest[g2]
                    if u1 != u2:
                        sep_unit_pairs.add((min(u1, u2), max(u1, u2)))

    for u1, u2 in sep_unit_pairs:
        shared_tables = set(feasible_tables_for_unit[u1]) & set(feasible_tables_for_unit[u2])
        for t_idx in shared_tables:
            model.Add(x[(u1, t_idx)] + x[(u2, t_idx)] <= 1)

    # 4. Objective: canonical warmth + family cohesion + stability (minimal moves)
    objective_terms = []

    for (u_idx, t_idx), var in x.items():
        tbl = tables[t_idx]
        coeff = sum(guest_warmth_score(guest_map[g], tbl, w) for g in units[u_idx])
        if previous_assignments:
            for gid in units[u_idx]:
                if previous_assignments.get(gid) == tbl.id:
                    coeff += w.disruption_penalty
        scaled = round(coeff * _SCALE)
        if scaled != 0:
            objective_terms.append(scaled * var)

    fam_units: dict[str, list[int]] = defaultdict(list)
    for u_idx, unit in enumerate(units):
        fam_units[guest_map[unit[0]].family_id].append(u_idx)

    split_penalty = round(w.family_cohesion_weight * _SCALE)
    for fam_id, u_indices in fam_units.items():
        if len(u_indices) < 2:
            continue
        for t_idx in range(len(tables)):
            u_here = [u_idx for u_idx in u_indices if (u_idx, t_idx) in x]
            if not u_here:
                continue
            fam_used = model.NewBoolVar(f"fam_{fam_id}_{t_idx}")
            for u_idx in u_here:
                model.Add(fam_used >= x[(u_idx, t_idx)])
            model.Add(fam_used <= sum(x[(u_idx, t_idx)] for u_idx in u_here))
            if hint_assignments:
                tid = tables[t_idx].id
                hinted_here = any(hint_assignments.get(units[u][0]) == tid for u in u_here)
                model.AddHint(fam_used, 1 if hinted_here else 0)
            objective_terms.append(-split_penalty * fam_used)

    model.Maximize(sum(objective_terms))

    remaining_budget = max(0.5, (time_limit_sec or cfg.initial_time_limit_sec) - (time.monotonic() - t0))
    solver = cp_model.CpSolver()
    solver.parameters.max_time_in_seconds = remaining_budget
    solver.parameters.num_search_workers = 8
    solver.parameters.random_seed = cfg.random_seed

    status = solver.Solve(model)
    if status in (cp_model.OPTIMAL, cp_model.FEASIBLE):
        assignments: dict[str, str] = {}
        for (u_idx, t_idx), var in x.items():
            if solver.Value(var) == 1:
                tid = tables[t_idx].id
                for gid in units[u_idx]:
                    assignments[gid] = tid
        status_name = solver.StatusName(status)
    elif hint_plan.valid:
        assignments = hint_plan.assignments
        status_name = "HINT_FALLBACK"
    else:
        raise CapacityError(
            "CP-SAT could not find a feasible seating plan satisfying all constraints.",
            shortfall=0,
            tables_needed=1,
        )

    is_valid, violations, score, _ = validate_plan(
        event,
        assignments,
        weights=w,
        previous_assignments=previous_assignments,
    )
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)

    notes = [
        f"[CP-SAT {status_name}] Seated {len(assignments)}/{len(event.guests)} guests across {len(tables)} tables in {elapsed_ms} ms.",
        f"Hard violations: {sum(1 for v in violations if v.severity == 'hard')}.",
    ]

    return SeatingPlan(
        event_id=event.id,
        revision=1,
        assignments=assignments,
        score=score,
        valid=is_valid,
        violations=violations,
        solve_time_ms=elapsed_ms,
        notes=notes,
    )


def solve_seating(
    event: WeddingEvent,
    config: SolverConfig | None = None,
    weights: Weights | None = None,
    previous_assignments: dict[str, str] | None = None,
) -> SeatingPlan:
    """Primary seating solver entrypoint (OR-Tools CP-SAT)."""
    return solve_seating_cpsat(
        event=event,
        config=config,
        weights=weights,
        previous_assignments=previous_assignments,
    )
