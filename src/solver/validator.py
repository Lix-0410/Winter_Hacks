"""Plan validator, capacity pre-check, and canonical objective scorer."""

from __future__ import annotations

from collections import defaultdict

from src.config import Weights
from src.models import Guest, Table, TableSummary, Violation, WeddingEvent


class CapacityError(ValueError):
    """Raised when venue tables lack seats, wheelchair spots, or draught-free capacity."""

    def __init__(self, message: str, shortfall: int = 0, tables_needed: int = 0) -> None:
        super().__init__(message)
        self.shortfall = shortfall
        self.tables_needed = tables_needed


def guest_warmth_score(guest: Guest, table: Table, weights: Weights) -> float:
    """Canonical per-guest thermal score shared by validator, heuristic solver, and CP-SAT."""
    warmth_gap = max(0, guest.warmth_preference - table.warmth_score)
    return (
        table.warmth_score * guest.priority * 0.15
        - warmth_gap * guest.priority * (weights.warmth_match_weight / 10.0)
    )


def check_event_capacity(event: WeddingEvent) -> None:
    """Verify physical seat, wheelchair, and draught-free capacity before solving."""
    usable_tables = [t for t in event.tables if t.available]
    total_guests = len(event.guests)
    total_wc = sum(1 for g in event.guests if g.uses_wheelchair)
    total_base_cap = sum(t.capacity for t in usable_tables)

    slot_penalties = sorted(
        t.wheelchair_seat_penalty
        for t in usable_tables
        for _ in range(t.wheelchair_spots)
    )
    if total_wc > len(slot_penalties):
        shortfall_wc = total_wc - len(slot_penalties)
        raise CapacityError(
            f"Insufficient wheelchair capacity: {total_wc} wheelchair guests exceed "
            f"{len(slot_penalties)} accessible spots across {len(usable_tables)} usable tables. "
            f"You need at least {shortfall_wc} more wheelchair spot(s).",
            shortfall=shortfall_wc,
            tables_needed=shortfall_wc,
        )

    min_clearance_loss = sum(slot_penalties[:total_wc])
    max_seatable = total_base_cap - min_clearance_loss
    if total_guests > max_seatable:
        shortfall = total_guests - max_seatable
        avg_cap = max(1, round(total_base_cap / max(1, len(usable_tables))))
        tables_needed = (shortfall + avg_cap - 1) // avg_cap
        raise CapacityError(
            f"Insufficient seating capacity: {total_guests} guests with {total_wc} wheelchair "
            f"clearance(s) exceed venue capacity ({max_seatable} effective seats out of "
            f"{total_base_cap} total). Shortfall: {shortfall} seat(s) — you need at least "
            f"{tables_needed} more table(s).",
            shortfall=shortfall,
            tables_needed=tables_needed,
        )

    # Check draught-free zone capacity specifically
    df_guests = [g for g in event.guests if g.needs_draught_free]
    df_tables = [t for t in usable_tables if not t.near_draught]
    df_wc = sum(1 for g in df_guests if g.uses_wheelchair)
    df_slot_penalties = sorted(
        t.wheelchair_seat_penalty
        for t in df_tables
        for _ in range(t.wheelchair_spots)
    )
    if df_wc > len(df_slot_penalties):
        shortfall_wc = df_wc - len(df_slot_penalties)
        raise CapacityError(
            f"Insufficient draught-free wheelchair capacity: {df_wc} draught-free wheelchair "
            f"guests exceed {len(df_slot_penalties)} draught-free wheelchair spots.",
            shortfall=shortfall_wc,
            tables_needed=shortfall_wc,
        )

    df_max_seatable = sum(t.capacity for t in df_tables) - sum(df_slot_penalties[:df_wc])
    if len(df_guests) > df_max_seatable:
        shortfall = len(df_guests) - df_max_seatable
        avg_cap = max(1, round(sum(t.capacity for t in df_tables) / max(1, len(df_tables))))
        tables_needed = (shortfall + avg_cap - 1) // avg_cap
        raise CapacityError(
            f"Insufficient draught-free capacity: {len(df_guests)} draught-free guests exceed "
            f"{df_max_seatable} effective draught-free seats. Shortfall: {shortfall} seat(s) — "
            f"you need at least {tables_needed} more draught-free table(s).",
            shortfall=shortfall,
            tables_needed=tables_needed,
        )


def validate_plan(
    event: WeddingEvent,
    assignments: dict[str, str],
    weights: Weights | None = None,
    previous_assignments: dict[str, str] | None = None,
) -> tuple[bool, list[Violation], float, list[TableSummary]]:
    """Validate all hard/soft rules and return (is_valid, violations, score, table_summaries)."""
    w = weights or Weights()
    table_map = {t.id: t for t in event.tables}
    guest_map = {g.id: g for g in event.guests}
    violations: list[Violation] = []

    table_guests: dict[str, list[str]] = {t.id: [] for t in event.tables}
    unseated: list[str] = []

    for guest in event.guests:
        tid = assignments.get(guest.id)
        if tid is None or tid not in table_map:
            unseated.append(guest.id)
        else:
            table_guests[tid].append(guest.id)

    if unseated:
        violations.append(
            Violation(
                severity="hard",
                code="UNSEATED_GUESTS",
                message=f"{len(unseated)} guest(s) are not assigned to a valid table.",
                guest_ids=unseated,
            )
        )

    summaries: list[TableSummary] = []
    warmth_score_sum = 0.0

    for table in event.tables:
        gids = table_guests[table.id]
        wc_used = sum(1 for gid in gids if guest_map[gid].uses_wheelchair)
        eff_cap = table.effective_capacity(wc_used)

        if wc_used > table.wheelchair_spots:
            violations.append(
                Violation(
                    severity="hard",
                    code="WHEELCHAIR_OVERFLOW",
                    message=(
                        f"{table.name} has {wc_used} wheelchair guest(s), "
                        f"exceeding {table.wheelchair_spots} accessible spot(s)."
                    ),
                    table_id=table.id,
                    guest_ids=[gid for gid in gids if guest_map[gid].uses_wheelchair],
                )
            )

        if not table.available and gids:
            violations.append(
                Violation(
                    severity="hard",
                    code="TABLE_UNAVAILABLE",
                    message=f"{table.name} is out of use but still has {len(gids)} guest(s) assigned.",
                    table_id=table.id,
                    guest_ids=gids,
                )
            )
        elif len(gids) > eff_cap:
            violations.append(
                Violation(
                    severity="hard",
                    code="TABLE_OVERCAPACITY",
                    message=(
                        f"{table.name} has {len(gids)} guest(s), exceeding effective capacity {eff_cap} "
                        f"(base {table.capacity}, wheelchair clearance {wc_used * table.wheelchair_seat_penalty})."
                    ),
                    table_id=table.id,
                    guest_ids=gids,
                )
            )

        for gid in gids:
            guest = guest_map[gid]
            if guest.needs_draught_free and table.near_draught:
                violations.append(
                    Violation(
                        severity="hard",
                        code="DRAUGHT_EXPOSURE",
                        message=f"{guest.name} requires draught-free seating but is at {table.name} ({table.zone}).",
                        table_id=table.id,
                        guest_ids=[gid],
                    )
                )
            warmth_score_sum += guest_warmth_score(guest, table, w)

        summaries.append(
            TableSummary(
                table_id=table.id,
                table_name=table.name,
                zone=table.zone,
                warmth_score=table.warmth_score,
                near_draught=table.near_draught,
                capacity=table.capacity,
                effective_capacity=eff_cap,
                wheelchair_spots=table.wheelchair_spots,
                wheelchair_used=wc_used,
                guest_ids=gids,
                guest_count=len(gids),
                available=table.available,
                incident=table.incident,
            )
        )

    for constraint in event.constraints:
        assigned_tables = [assignments.get(gid) for gid in constraint.guest_ids if gid in guest_map]
        if len(assigned_tables) < 2 or any(t is None for t in assigned_tables):
            continue

        if constraint.type == "must_separate":
            seen: dict[str, list[str]] = defaultdict(list)
            for gid in constraint.guest_ids:
                tid = assignments.get(gid)
                if tid:
                    seen[tid].append(gid)
            for tid, conflicting in seen.items():
                if len(conflicting) > 1:
                    tname = table_map[tid].name if tid in table_map else tid
                    names = ", ".join(guest_map[g].name for g in conflicting)
                    violations.append(
                        Violation(
                            severity="hard",
                            code="MUST_SEPARATE_VIOLATED",
                            message=f"Separated guests seated together at {tname}: {names}.",
                            table_id=tid,
                            guest_ids=conflicting,
                        )
                    )
        elif constraint.type == "must_together":
            if len(set(assigned_tables)) > 1:
                names = ", ".join(guest_map[g].name for g in constraint.guest_ids if g in guest_map)
                violations.append(
                    Violation(
                        severity="hard",
                        code="MUST_TOGETHER_VIOLATED",
                        message=f"Required group split across tables: {names}.",
                        guest_ids=constraint.guest_ids,
                    )
                )
        elif constraint.type == "prefer_together":
            if len(set(assigned_tables)) > 1:
                violations.append(
                    Violation(
                        severity="soft",
                        code="PREFER_TOGETHER_SPLIT",
                        message=f"Preferred group split across {len(set(assigned_tables))} tables.",
                        guest_ids=constraint.guest_ids,
                    )
                )

    family_tables: dict[str, set[str]] = defaultdict(set)
    for guest in event.guests:
        tid = assignments.get(guest.id)
        if tid:
            family_tables[guest.family_id].add(tid)

    split_family_penalty = 0.0
    for tids in family_tables.values():
        if len(tids) > 1:
            split_family_penalty += (len(tids) - 1) * w.family_cohesion_weight

    disruption_cost = 0.0
    if previous_assignments:
        for gid, old_tid in previous_assignments.items():
            if gid in guest_map and assignments.get(gid) != old_tid:
                disruption_cost += w.disruption_penalty

    hard_count = sum(1 for v in violations if v.severity == "hard")
    soft_count = sum(1 for v in violations if v.severity == "soft")

    total_score = (
        10000.0
        + warmth_score_sum
        - split_family_penalty
        - soft_count * w.prefer_together_weight
        - disruption_cost
        - len(unseated) * w.unseated_penalty
        - hard_count * w.hard_violation_penalty
    )

    is_valid = hard_count == 0
    return is_valid, violations, round(total_score, 2), summaries
