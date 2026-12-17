"""Minimum-disruption re-solver for last-minute family RSVPs."""

from __future__ import annotations

import time

from src.config import SolverConfig, Weights
from src.solver.cpsat import solve_seating_cpsat
from src.solver.heuristic import PlacementState
from src.solver.validator import check_event_capacity, validate_plan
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

    if len(new_units) > 1:
        combined = [gid for u in new_units for gid in u]
        has_internal_sep = any((state.separate_adj.get(g, set()) & set(combined)) for g in combined)
        if not has_internal_sep:
            candidates = [tid for tid in table_ids if state.can_place_unit(combined, tid)]
            if candidates:
                best_tid = max(candidates, key=lambda tid: state.score_unit_at_table(combined, tid, weights))
                state.place_unit(combined, best_tid)
                return True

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


def resolve_late_rsvp(
    event: WeddingEvent,
    previous_plan: SeatingPlan,
    new_guests: list[Guest],
    new_constraints: list[Constraint] | None = None,
    config: SolverConfig | None = None,
    weights: Weights | None = None,
) -> tuple[WeddingEvent, SeatingPlan]:
    """Insert a last-minute RSVP family with minimal disruption (capacity-checked + CP-SAT)."""
    cfg = config or SolverConfig()
    w = weights or Weights()
    t0 = time.monotonic()

    updated_event = event.model_copy(
        update={
            "guests": [*event.guests, *new_guests],
            "constraints": [*event.constraints, *(new_constraints or [])],
        }
    )

    # Pre-check capacity before touching any solver or saving anything
    check_event_capacity(updated_event)

    prev_assignments = dict(previous_plan.assignments)
    added_ids = [g.id for g in new_guests]

    state = PlacementState(updated_event, previous_assignments=prev_assignments)
    for gid, tid in prev_assignments.items():
        if gid in state.guest_map and tid in state.table_map:
            state.place_unit([gid], tid)

    new_units = state.build_atomic_units(added_ids)
    new_units.sort(
        key=lambda u: (
            int(any(state.guest_map[g].needs_draught_free for g in u)),
            int(any(state.guest_map[g].uses_wheelchair for g in u)),
            len(u),
        ),
        reverse=True,
    )

    direct_ok = _try_direct_insertion(state, new_units, w)
    if direct_ok:
        is_valid, violations, score, _ = validate_plan(
            updated_event,
            state.assignments,
            weights=w,
            previous_assignments=prev_assignments,
        )
        if is_valid:
            diff = _compute_diff(updated_event, prev_assignments, state.assignments, added_ids)
            elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
            return updated_event, SeatingPlan(
                event_id=updated_event.id,
                revision=previous_plan.revision + 1,
                assignments=state.assignments,
                score=score,
                valid=True,
                violations=violations,
                solve_time_ms=elapsed_ms,
                notes=[
                    f"Direct insertion of {len(added_ids)} late-RSVP guest(s) with 0 moves.",
                ],
                diff=diff,
            )

    # Stability-aware CP-SAT fallback: minimizes moved guests while guaranteeing validity
    cpsat_plan = solve_seating_cpsat(
        updated_event,
        config=cfg,
        weights=w,
        previous_assignments=prev_assignments,
        time_limit_sec=cfg.resolve_time_limit_sec,
    )

    diff = _compute_diff(updated_event, prev_assignments, cpsat_plan.assignments, added_ids)
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)

    cpsat_plan.revision = previous_plan.revision + 1
    cpsat_plan.solve_time_ms = elapsed_ms
    cpsat_plan.diff = diff
    cpsat_plan.notes = [
        f"[CP-SAT Rebalance] Added {len(added_ids)} late-RSVP guest(s); displaced {diff.displaced_count} existing guest(s).",
        f"Re-solved in {elapsed_ms} ms with {sum(1 for v in cpsat_plan.violations if v.severity == 'hard')} hard violations.",
    ]
    return updated_event, cpsat_plan


INCIDENT_TYPES = ("heater_failed", "draught", "out_of_use", "none")
_WARMTH_DROP = {"heater_failed": 5, "draught": 2}
_INCIDENT_LABEL = {
    "heater_failed": "heater failed",
    "draught": "draught reported",
    "out_of_use": "table out of use",
    "none": "incident cleared",
}


def apply_venue_incident(
    event: WeddingEvent,
    table_id: str,
    incident: str,
    note: str = "",
) -> WeddingEvent:
    """Return a copy of event with the incident applied to one table.

    Every incident starts from the table's remembered original values, so incidents never
    stack and ``none`` (restore) always returns the table to how it started.
    """
    if incident not in INCIDENT_TYPES:
        raise ValueError(f"Unknown incident '{incident}'. Use one of: {', '.join(INCIDENT_TYPES)}.")

    new_tables = []
    found = False
    for t in event.tables:
        if t.id != table_id:
            new_tables.append(t)
            continue
        found = True
        base_warmth = t.base_warmth_score if t.base_warmth_score is not None else t.warmth_score
        base_draught = t.base_near_draught if t.base_near_draught is not None else t.near_draught
        update: dict = {
            "base_warmth_score": base_warmth,
            "base_near_draught": base_draught,
            "warmth_score": base_warmth,
            "near_draught": base_draught,
            "available": True,
            "incident": incident,
            "incident_note": note.strip() if incident != "none" else "",
        }
        if incident in _WARMTH_DROP:
            update["warmth_score"] = max(1, base_warmth - _WARMTH_DROP[incident])
            update["near_draught"] = True  # draught-sensitive guests must leave
        elif incident == "out_of_use":
            update["available"] = False
        new_tables.append(t.model_copy(update=update))

    if not found:
        raise KeyError(table_id)
    return event.model_copy(update={"tables": new_tables})


def resolve_venue_incident(
    event: WeddingEvent,
    previous_plan: SeatingPlan,
    table_id: str,
    incident: str,
    note: str = "",
    config: SolverConfig | None = None,
    weights: Weights | None = None,
) -> tuple[WeddingEvent, SeatingPlan]:
    """Apply a day-of venue incident and re-seat with as few moves as possible."""
    cfg = config or SolverConfig()
    w = weights or Weights()
    t0 = time.monotonic()

    updated_event = apply_venue_incident(event, table_id, incident, note)
    table_name = next(t.name for t in updated_event.tables if t.id == table_id)
    reason = f"{table_name}: {_INCIDENT_LABEL[incident]}" + (f" ({note.strip()})" if note.strip() and incident != "none" else "")

    # Clear error (with shortfall) if the venue can no longer seat everyone
    check_event_capacity(updated_event)

    prev_assignments = dict(previous_plan.assignments)
    is_valid, violations, score, _ = validate_plan(
        updated_event, prev_assignments, weights=w, previous_assignments=prev_assignments
    )

    if is_valid:
        elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
        return updated_event, SeatingPlan(
            event_id=updated_event.id,
            revision=previous_plan.revision + 1,
            assignments=prev_assignments,
            score=score,
            valid=True,
            violations=violations,
            solve_time_ms=elapsed_ms,
            notes=[f"{reason}: current plan still satisfies every hard rule, so 0 guests moved."],
            diff=PlanDiff(displaced_count=0, reason=reason),
        )

    plan = solve_seating_cpsat(
        updated_event,
        config=cfg,
        weights=w,
        previous_assignments=prev_assignments,
        time_limit_sec=cfg.resolve_time_limit_sec,
    )
    diff = _compute_diff(updated_event, prev_assignments, plan.assignments, [])
    diff.reason = reason
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)
    plan.revision = previous_plan.revision + 1
    plan.solve_time_ms = elapsed_ms
    plan.diff = diff
    plan.notes = [
        f"[Venue incident] {reason}: moved {diff.displaced_count} guest(s) to restore a valid plan.",
        f"Re-solved in {elapsed_ms} ms with {sum(1 for v in plan.violations if v.severity == 'hard')} hard violations.",
    ]
    return updated_event, plan
