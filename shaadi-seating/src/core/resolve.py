"""Minimum-disruption re-solver for last-minute family RSVPs."""

from __future__ import annotations

import time

from src.config import SolverConfig, Weights
from src.core.solver import PlacementState, optimize_local_swaps, solve_seating
from src.core.validator import validate_plan
from src.models import Constraint, Guest, MovedGuest, PlanDiff, SeatingPlan, WeddingEvent


def _compute_diff(
    event: WeddingEvent,
    previous_assignments: dict[str, str],
    new_assignments: dict[str, str],
    added_guest_ids: list[str],
) -> PlanDiff:
    """Build a human-friendly diff showing added and moved guests."""
    guest_map = {g.id: g for g in event.guests}
    table_map = {t.id: t for t in event.tables}
    moved: list[MovedGuest] = []

    for gid, old_tid in previous_assignments.items():
        new_tid = new_assignments.get(gid)
        if new_tid and new_tid != old_tid:
            moved.append(
                MovedGuest(
                    guest_id=gid,
                    guest_name=guest_map[gid].name if gid in guest_map else gid,
                    from_table=table_map[old_tid].name if old_tid in table_map else old_tid,
                    to_table=table_map[new_tid].name if new_tid in table_map else new_tid,
                )
            )

    return PlanDiff(
        added_guests=added_guest_ids,
        moved_guests=moved,
        displaced_count=len(moved),
    )


def _try_direct_insertion(
    state: PlacementState,
    new_units: list[list[str]],
    weights: Weights,
) -> bool:
    """Try placing late-RSVP units into existing empty seats without moving anyone."""
    table_ids = [t.id for t in state.event.tables]

    # First try placing the entire late family at one table if it's a single cohesive group
    if len(new_units) > 1:
        combined = [gid for u in new_units for gid in u]
        has_internal_sep = any((state.separate_adj.get(g, set()) & set(combined)) for g in combined)
        if not has_internal_sep:
            candidates = [tid for tid in table_ids if state.can_place_unit(combined, tid)]
            if candidates:
                best_tid = max(candidates, key=lambda tid: state.score_unit_at_table(combined, tid, weights))
                state.place_unit(combined, best_tid)
                return True

    # Otherwise try placing each atomic unit directly
    placed_units: list[list[str]] = []
    for unit in new_units:
        candidates = [tid for tid in table_ids if state.can_place_unit(unit, tid)]
        if not candidates:
            for pu in placed_units:
                state.remove_unit(pu)
            return False
        best_tid = max(candidates, key=lambda tid: state.score_unit_at_table(unit, tid, weights))
        state.place_unit(unit, best_tid)
        placed_units.append(unit)
    return True


def _try_bounded_eviction_for_unit(
    state: PlacementState,
    unit: list[str],
    weights: Weights,
) -> bool:
    """Free space at a suitable warm/accessible table by relocating flexible guests."""
    table_ids = [t.id for t in state.event.tables]
    unit_needs_df = any(state.guest_map[g].needs_draught_free for g in unit)
    unit_wc = sum(1 for g in unit if state.guest_map[g].uses_wheelchair)

    candidate_tables = [
        t.id
        for t in sorted(state.event.tables, key=lambda tbl: tbl.warmth_score, reverse=True)
        if (not unit_needs_df or not t.near_draught) and t.wheelchair_spots >= unit_wc
    ]

    for tid in candidate_tables:
        if state.can_place_unit(unit, tid):
            state.place_unit(unit, tid)
            return True

        occupants = list(state.table_guests[tid])
        occ_units = state.build_atomic_units(occupants)
        flexible = [
            u
            for u in occ_units
            if not any(
                state.guest_map[g].locked
                or state.guest_map[g].needs_draught_free
                or state.guest_map[g].uses_wheelchair
                or state.guest_map[g].rsvp_wave == "late"
                for g in u
            )
        ]
        # Prefer moving lowest-priority, smallest flexible units
        flexible.sort(key=lambda u: (max(state.guest_map[g].priority for g in u), len(u)))

        evicted: list[list[str]] = []
        relocated: list[tuple[list[str], str]] = []
        for flex_u in flexible:
            state.remove_unit(flex_u)
            evicted.append(flex_u)

            if state.can_place_unit(unit, tid):
                # Relocate all evicted units to other tables with spare capacity
                ok = True
                for eu in evicted:
                    alts = [alt for alt in table_ids if alt != tid and state.can_place_unit(eu, alt)]
                    if not alts:
                        ok = False
                        break
                    best_alt = max(alts, key=lambda alt: state.score_unit_at_table(eu, alt, weights))
                    state.place_unit(eu, best_alt)
                    relocated.append((eu, best_alt))

                if ok and state.can_place_unit(unit, tid):
                    state.place_unit(unit, tid)
                    return True

                # Roll back relocations and continue trying
                for eu, _ in relocated:
                    state.remove_unit(eu)
                relocated.clear()

        # Restore evicted guests to tid if tid didn't succeed
        for eu in evicted:
            if eu[0] not in state.assignments:
                state.place_unit(eu, tid)

    return False


def resolve_late_rsvp(
    event: WeddingEvent,
    previous_plan: SeatingPlan,
    new_guests: list[Guest],
    new_constraints: list[Constraint] | None = None,
    config: SolverConfig | None = None,
    weights: Weights | None = None,
) -> tuple[WeddingEvent, SeatingPlan]:
    """Insert a last-minute RSVP family with minimal disruption to existing guests."""
    cfg = config or SolverConfig()
    w = weights or Weights()
    t0 = time.monotonic()

    updated_event = event.model_copy(
        update={
            "guests": [*event.guests, *new_guests],
            "constraints": [*event.constraints, *(new_constraints or [])],
        }
    )
    prev_assignments = dict(previous_plan.assignments)
    added_ids = [g.id for g in new_guests]

    state = PlacementState(updated_event)
    # Seed state with all previous assignments
    for gid, tid in prev_assignments.items():
        if gid in state.guest_map and tid in state.table_map:
            state.place_unit([gid], tid)

    new_units = state.build_atomic_units(added_ids)
    # Sort hardest new units first
    new_units.sort(
        key=lambda u: (
            int(any(state.guest_map[g].needs_draught_free for g in u)),
            int(any(state.guest_map[g].uses_wheelchair for g in u)),
            len(u),
        ),
        reverse=True,
    )

    placed_cleanly = _try_direct_insertion(state, new_units, w)
    if not placed_cleanly:
        # Try bounded eviction per unit
        placed_cleanly = all(_try_bounded_eviction_for_unit(state, u, w) for u in new_units)

    if placed_cleanly:
        # Gentle optimization only among the newly added guests so existing guests stay put
        optimize_local_swaps(
            state=state,
            units=new_units,
            weights=w,
            time_limit_sec=min(0.6, cfg.resolve_time_limit_sec),
            max_iterations=300,
            seed=cfg.random_seed,
            locked_guests=set(prev_assignments.keys()),
        )

    is_valid, violations, score, _ = validate_plan(
        updated_event,
        state.assignments,
        weights=w,
        previous_assignments=prev_assignments,
    )

    if not is_valid:
        # Fallback: full re-solve with disruption awareness if bounded repair could not satisfy all hard rules
        fallback = solve_seating(updated_event, config=cfg, weights=w)
        state.assignments = fallback.assignments
        is_valid, violations, score, _ = validate_plan(
            updated_event,
            state.assignments,
            weights=w,
            previous_assignments=prev_assignments,
        )

    diff = _compute_diff(updated_event, prev_assignments, state.assignments, added_ids)
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)

    notes = [
        f"Added {len(added_ids)} late-RSVP guest(s); displaced {diff.displaced_count} existing guest(s).",
        f"Re-solved in {elapsed_ms} ms with {sum(1 for v in violations if v.severity == 'hard')} hard violations.",
    ]

    new_plan = SeatingPlan(
        event_id=updated_event.id,
        revision=previous_plan.revision + 1,
        assignments=state.assignments,
        score=score,
        valid=is_valid,
        violations=violations,
        solve_time_ms=elapsed_ms,
        notes=notes,
        diff=diff,
    )
    return updated_event, new_plan
