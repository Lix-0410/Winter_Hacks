"""Heuristic seating solver (baseline) with unified scoring and fixed local swap optimization."""

from __future__ import annotations

import random
import time
from collections import defaultdict

from src.config import SolverConfig, Weights
from src.solver.validator import check_event_capacity, guest_warmth_score, validate_plan
from src.models import Guest, SeatingPlan, Table, WeddingEvent


class PlacementState:
    """Mutable incremental state for fast O(1) feasibility and canonical score checks."""

    def __init__(
        self,
        event: WeddingEvent,
        previous_assignments: dict[str, str] | None = None,
    ) -> None:
        self.event = event
        self.previous_assignments = previous_assignments or {}
        self.table_map: dict[str, Table] = {t.id: t for t in event.tables}
        self.guest_map: dict[str, Guest] = {g.id: g for g in event.guests}
        self.assignments: dict[str, str] = {}
        self.table_guests: dict[str, set[str]] = {t.id: set() for t in event.tables}
        self.table_wc_count: dict[str, int] = {t.id: 0 for t in event.tables}

        self.separate_adj: dict[str, set[str]] = defaultdict(set)
        self.together_adj: dict[str, set[str]] = defaultdict(set)
        for c in event.constraints:
            if c.type == "must_separate":
                for g1 in c.guest_ids:
                    for g2 in c.guest_ids:
                        if g1 != g2:
                            self.separate_adj[g1].add(g2)
            elif c.type == "must_together":
                for g1 in c.guest_ids:
                    for g2 in c.guest_ids:
                        if g1 != g2:
                            self.together_adj[g1].add(g2)

    def build_atomic_units(self, guest_ids: list[str] | None = None) -> list[list[str]]:
        """Group guests into connected components under must_together constraints."""
        target = set(guest_ids) if guest_ids is not None else set(self.guest_map.keys())
        visited: set[str] = set()
        units: list[list[str]] = []

        for gid in sorted(target):
            if gid in visited:
                continue
            stack = [gid]
            comp: list[str] = []
            visited.add(gid)
            while stack:
                curr = stack.pop()
                comp.append(curr)
                for nxt in self.together_adj.get(curr, ()):
                    if nxt in target and nxt not in visited:
                        visited.add(nxt)
                        stack.append(nxt)
            units.append(comp)
        return units

    def can_place_unit(self, unit: list[str], table_id: str) -> bool:
        """Check all hard constraints for adding an atomic unit to a table."""
        table = self.table_map[table_id]
        occupants = self.table_guests[table_id]

        unit_set = set(unit)
        for gid in unit:
            guest = self.guest_map[gid]
            if guest.needs_draught_free and table.near_draught:
                return False
            conflicts = self.separate_adj.get(gid, set())
            if conflicts & occupants or conflicts & (unit_set - {gid}):
                return False

        add_wc = sum(1 for gid in unit if self.guest_map[gid].uses_wheelchair)
        new_wc = self.table_wc_count[table_id] + add_wc
        if new_wc > table.wheelchair_spots:
            return False

        new_count = len(occupants) + len(unit)
        if new_count > table.effective_capacity(new_wc):
            return False

        return True

    def place_unit(self, unit: list[str], table_id: str) -> None:
        """Assign every guest in unit to table_id."""
        for gid in unit:
            old_tid = self.assignments.get(gid)
            if old_tid is not None:
                self.table_guests[old_tid].discard(gid)
                if self.guest_map[gid].uses_wheelchair:
                    self.table_wc_count[old_tid] -= 1
            self.assignments[gid] = table_id
            self.table_guests[table_id].add(gid)
            if self.guest_map[gid].uses_wheelchair:
                self.table_wc_count[table_id] += 1

    def remove_unit(self, unit: list[str]) -> str | None:
        """Unassign a unit and return its previous table_id."""
        prev_tid = self.assignments.get(unit[0]) if unit else None
        for gid in unit:
            tid = self.assignments.pop(gid, None)
            if tid is not None:
                self.table_guests[tid].discard(gid)
                if self.guest_map[gid].uses_wheelchair:
                    self.table_wc_count[tid] -= 1
        return prev_tid

    def score_unit_at_table(self, unit: list[str], table_id: str, weights: Weights) -> float:
        """Score placing an unassigned unit at table_id using the canonical validator weights."""
        table = self.table_map[table_id]
        occupants = self.table_guests[table_id]
        score = 0.0

        # Canonical family cohesion: reward joining existing family members at this table
        unit_families = {self.guest_map[g].family_id for g in unit}
        if any(self.guest_map[occ].family_id in unit_families for occ in occupants):
            score += weights.family_cohesion_weight

        for gid in unit:
            guest = self.guest_map[gid]
            score += guest_warmth_score(guest, table, weights)
            if self.previous_assignments and gid in self.previous_assignments:
                if self.previous_assignments[gid] != table_id:
                    score -= weights.disruption_penalty

        return score


def _unit_priority_key(unit: list[str], state: PlacementState) -> tuple[int, int, int, int, int]:
    """Order hardest-to-place and highest-priority units first."""
    guests = [state.guest_map[g] for g in unit]
    needs_df = int(any(g.needs_draught_free for g in guests))
    uses_wc = int(any(g.uses_wheelchair for g in guests))
    has_sep = int(any(bool(state.separate_adj.get(g.id)) for g in guests))
    max_prio = max(g.priority for g in guests)
    return (needs_df, uses_wc, has_sep, max_prio, len(unit))


def _place_family_clusters(
    state: PlacementState,
    units: list[list[str]],
    weights: Weights,
) -> list[list[str]]:
    """Try placing whole families together first, then fall back to atomic units."""
    family_groups: dict[str, list[list[str]]] = defaultdict(list)
    for unit in units:
        fam_id = state.guest_map[unit[0]].family_id
        family_groups[fam_id].append(unit)

    ordered_families = sorted(
        family_groups.values(),
        key=lambda fam_units: max(_unit_priority_key(u, state) for u in fam_units),
        reverse=True,
    )

    unplaced_units: list[list[str]] = []
    table_ids = [t.id for t in state.event.tables]

    for fam_units in ordered_families:
        combined = [gid for u in fam_units for gid in u]
        has_internal_sep = any(
            (state.separate_adj.get(g, set()) & set(combined)) for g in combined
        )
        if len(fam_units) > 1 and not has_internal_sep:
            candidates = [tid for tid in table_ids if state.can_place_unit(combined, tid)]
            if candidates:
                best_tid = max(candidates, key=lambda tid: state.score_unit_at_table(combined, tid, weights))
                state.place_unit(combined, best_tid)
                continue

        for unit in sorted(fam_units, key=lambda u: _unit_priority_key(u, state), reverse=True):
            candidates = [tid for tid in table_ids if state.can_place_unit(unit, tid)]
            if candidates:
                best_tid = max(candidates, key=lambda tid: state.score_unit_at_table(unit, tid, weights))
                state.place_unit(unit, best_tid)
            else:
                unplaced_units.append(unit)

    return unplaced_units


def _repair_unplaced_with_eviction(
    state: PlacementState,
    unplaced: list[list[str]],
    weights: Weights,
) -> None:
    """Attempt eviction of flexible guests to seat any unplaced constrained units."""
    table_ids = [t.id for t in state.event.tables]
    for unit in unplaced:
        placed = False
        for tid in sorted(table_ids, key=lambda t: state.table_map[t].warmth_score, reverse=True):
            table = state.table_map[tid]
            if any(state.guest_map[g].needs_draught_free for g in unit) and table.near_draught:
                continue
            occupants = list(state.table_guests[tid])
            occ_units = state.build_atomic_units(occupants)
            flexible = [
                u for u in occ_units
                if not any(state.guest_map[g].locked or state.guest_map[g].needs_draught_free for g in u)
            ]
            flexible.sort(key=lambda u: max(state.guest_map[g].priority for g in u))

            evicted: list[tuple[list[str], str]] = []
            for flex_u in flexible:
                state.remove_unit(flex_u)
                evicted.append((flex_u, tid))
                if state.can_place_unit(unit, tid):
                    relocated_all = True
                    reloc_targets: list[tuple[list[str], str]] = []
                    for eu, _ in evicted:
                        alt = [t for t in table_ids if t != tid and state.can_place_unit(eu, t)]
                        if not alt:
                            relocated_all = False
                            break
                        best_alt = max(alt, key=lambda t: state.score_unit_at_table(eu, t, weights))
                        state.place_unit(eu, best_alt)
                        reloc_targets.append((eu, best_alt))

                    if relocated_all:
                        state.place_unit(unit, tid)
                        placed = True
                        break
                    for eu, _ in reloc_targets:
                        state.remove_unit(eu)
            if placed:
                break
            for eu, orig_tid in evicted:
                if eu[0] not in state.assignments:
                    state.place_unit(eu, orig_tid)

        if not placed:
            fallback_tid = max(
                [t for t in table_ids if state.table_map[t].available] or table_ids,
                key=lambda t: state.table_map[t].capacity - len(state.table_guests[t]),
            )
            state.place_unit(unit, fallback_tid)


def optimize_local_swaps(
    state: PlacementState,
    units: list[list[str]],
    weights: Weights,
    time_limit_sec: float,
    max_iterations: int,
    seed: int,
    locked_guests: set[str] | None = None,
) -> None:
    """Improve warmth satisfaction and family cohesion via feasible swaps and moves."""
    rng = random.Random(seed)
    start = time.monotonic()
    locked = locked_guests or set()
    movable_units = [u for u in units if not any(g in locked or state.guest_map[g].locked for g in u)]
    if len(movable_units) < 2:
        return

    table_ids = [t.id for t in state.event.tables]

    for _ in range(max_iterations):
        if time.monotonic() - start >= time_limit_sec:
            break

        if rng.random() < 0.45:
            u = rng.choice(movable_units)
            old_tid = state.assignments.get(u[0])
            if not old_tid:
                continue
            new_tid = rng.choice(table_ids)
            if new_tid == old_tid:
                continue

            # Remove u first so both old_tid and new_tid are scored consistently
            state.remove_unit(u)
            old_score = state.score_unit_at_table(u, old_tid, weights)
            if state.can_place_unit(u, new_tid):
                new_score = state.score_unit_at_table(u, new_tid, weights)
                if new_score > old_score + 0.01:
                    state.place_unit(u, new_tid)
                    continue
            state.place_unit(u, old_tid)
        else:
            u1 = rng.choice(movable_units)
            u2 = rng.choice(movable_units)
            t1 = state.assignments.get(u1[0])
            t2 = state.assignments.get(u2[0])
            if not t1 or not t2 or t1 == t2:
                continue

            state.remove_unit(u1)
            state.remove_unit(u2)
            before = state.score_unit_at_table(u1, t1, weights) + state.score_unit_at_table(u2, t2, weights)
            if state.can_place_unit(u1, t2) and state.can_place_unit(u2, t1):
                state.place_unit(u1, t2)
                state.place_unit(u2, t1)
                state.remove_unit(u1)
                state.remove_unit(u2)
                # Score in swapped positions cleanly without self-counting
                state.place_unit(u1, t2)
                s2 = state.score_unit_at_table(u2, t1, weights)
                state.remove_unit(u1)
                state.place_unit(u2, t1)
                s1 = state.score_unit_at_table(u1, t2, weights)
                if s1 + s2 > before + 0.01:
                    state.place_unit(u1, t2)
                    continue
                state.remove_unit(u2)

            state.place_unit(u1, t1)
            state.place_unit(u2, t2)


def solve_seating_heuristic(
    event: WeddingEvent,
    config: SolverConfig | None = None,
    weights: Weights | None = None,
    previous_assignments: dict[str, str] | None = None,
) -> SeatingPlan:
    """Heuristic baseline solver for comparing against OR-Tools CP-SAT."""
    check_event_capacity(event)
    cfg = config or SolverConfig()
    w = weights or Weights()
    t0 = time.monotonic()

    state = PlacementState(event, previous_assignments=previous_assignments)
    units = state.build_atomic_units()
    unplaced = _place_family_clusters(state, units, w)
    if unplaced:
        _repair_unplaced_with_eviction(state, unplaced, w)

    optimize_local_swaps(
        state=state,
        units=units,
        weights=w,
        time_limit_sec=cfg.initial_time_limit_sec,
        max_iterations=cfg.max_iterations,
        seed=cfg.random_seed,
    )

    is_valid, violations, score, _ = validate_plan(
        event,
        state.assignments,
        weights=w,
        previous_assignments=previous_assignments,
    )
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 2)

    notes = [
        f"[Heuristic] Seated {len(state.assignments)}/{len(event.guests)} guests across {len(event.tables)} tables.",
        f"Hard violations: {sum(1 for v in violations if v.severity == 'hard')}.",
    ]

    return SeatingPlan(
        event_id=event.id,
        revision=1,
        assignments=state.assignments,
        score=score,
        valid=is_valid,
        violations=violations,
        solve_time_ms=elapsed_ms,
        notes=notes,
    )


def build_incremental_hint(
    event: WeddingEvent,
    previous_assignments: dict[str, str],
    weights: Weights | None = None,
) -> SeatingPlan:
    """Create a fast low-disruption warm-start plan by keeping previous_assignments intact."""
    w = weights or Weights()
    t0 = time.monotonic()
    state = PlacementState(event, previous_assignments=previous_assignments)

    for gid, tid in previous_assignments.items():
        if gid in state.guest_map and tid in state.table_map:
            state.place_unit([gid], tid)

    unseated_ids = [g.id for g in event.guests if g.id not in state.assignments]
    if unseated_ids:
        new_units = state.build_atomic_units(unseated_ids)
        still_unplaced = _place_family_clusters(state, new_units, w)
        if still_unplaced:
            _repair_unplaced_with_eviction(state, still_unplaced, w)

    is_valid, violations, score, _ = validate_plan(
        event,
        state.assignments,
        weights=w,
        previous_assignments=previous_assignments,
    )
    return SeatingPlan(
        event_id=event.id,
        revision=1,
        assignments=state.assignments,
        score=score,
        valid=is_valid,
        violations=violations,
        solve_time_ms=round((time.monotonic() - t0) * 1000.0, 2),
        notes=["Incremental warm-start hint."],
    )
