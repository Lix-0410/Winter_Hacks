"""Plan validator and objective scorer for winter wedding seating."""

from __future__ import annotations

from collections import defaultdict

from src.config import Weights
from src.models import TableSummary, Violation, WeddingEvent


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

        if len(gids) > eff_cap:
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
            # Reward warmth satisfaction weighted by guest priority
            warmth_gap = max(0, guest.warmth_preference - table.warmth_score)
            warmth_score_sum -= warmth_gap * guest.priority * (w.warmth_match_weight / 10.0)
            warmth_score_sum += table.warmth_score * guest.priority * 0.15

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
            )
        )

    # Check explicit constraints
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

    # Family cohesion soft score
    family_tables: dict[str, set[str]] = defaultdict(set)
    for guest in event.guests:
        tid = assignments.get(guest.id)
        if tid:
            family_tables[guest.family_id].add(tid)

    split_family_penalty = 0.0
    for fam_id, tids in family_tables.items():
        if len(tids) > 1:
            split_family_penalty += (len(tids) - 1) * w.family_cohesion_weight

    # Disruption penalty when re-solving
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
