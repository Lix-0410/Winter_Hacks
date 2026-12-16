"""Human-readable seating plan explanation and diagnostics."""

from __future__ import annotations

from collections import defaultdict

from src.models import SeatingPlan, WeddingEvent
from src.solver.validator import validate_plan


def explain_plan(event: WeddingEvent, plan: SeatingPlan) -> dict:
    """Build a structured explanation of thermal contention, accessibility, feuds, and diffs."""
    is_valid, violations, score, summaries = validate_plan(event, plan.assignments)
    guest_map = {g.id: g for g in event.guests}
    table_map = {t.id: t for t in event.tables}

    grandparents = [g for g in event.guests if g.category == "grandparent"]
    draught_free_guests = [g for g in event.guests if g.needs_draught_free]
    wheelchair_guests = [g for g in event.guests if g.uses_wheelchair]

    gp_details = []
    for gp in grandparents:
        tid = plan.assignments.get(gp.id)
        tbl = table_map.get(tid) if tid else None
        gp_details.append(
            {
                "guest_id": gp.id,
                "name": gp.name,
                "table": tbl.name if tbl else "Unassigned",
                "zone": tbl.zone if tbl else None,
                "warmth_score": tbl.warmth_score if tbl else None,
                "near_draught": tbl.near_draught if tbl else None,
                "uses_wheelchair": gp.uses_wheelchair,
            }
        )

    feud_checks = []
    for c in event.constraints:
        if c.type != "must_separate":
            continue
        placements = [
            f"{guest_map[g].name} -> {table_map[plan.assignments[g]].name}"
            for g in c.guest_ids
            if g in guest_map and g in plan.assignments and plan.assignments[g] in table_map
        ]
        table_ids = {plan.assignments.get(g) for g in c.guest_ids}
        feud_checks.append(
            {
                "constraint_id": c.id,
                "reason": c.reason,
                "separated": len(table_ids) == len(c.guest_ids),
                "placements": placements,
            }
        )

    # Thermal contention stats
    warm_tables = {t.id for t in event.tables if t.warmth_score >= 7}
    warm_seekers = [g for g in event.guests if g.warmth_preference >= 8]
    warm_seekers_satisfied = sum(
        1 for g in warm_seekers if plan.assignments.get(g.id) in warm_tables
    )

    # Family cohesion stats
    fam_tables: dict[str, set[str]] = defaultdict(set)
    for g in event.guests:
        tid = plan.assignments.get(g.id)
        if tid:
            fam_tables[g.family_id].add(tid)
    intact_families = sum(1 for tids in fam_tables.values() if len(tids) == 1)

    highlights = [
        f"Grandparents seated draught-free: {sum(1 for d in gp_details if d['near_draught'] is False)}/{len(gp_details)}.",
        f"Wheelchair guests accommodated: {len(wheelchair_guests)} across {sum(1 for s in summaries if s.wheelchair_used > 0)} accessible tables.",
        f"Must-separate pairs kept apart: {sum(1 for f in feud_checks if f['separated'])}/{len(feud_checks)}.",
        f"Warm-table contention: {warm_seekers_satisfied}/{len(warm_seekers)} warmth-preferring guests in warm zones (warmth >= 7).",
        f"Intact family groups: {intact_families}/{len(fam_tables)}.",
    ]

    if plan.diff:
        highlights.append(
            f"Last-minute RSVP diff: +{len(plan.diff.added_guests)} guest(s), "
            f"{plan.diff.displaced_count} existing guest(s) moved."
        )

    return {
        "event_id": event.id,
        "revision": plan.revision,
        "valid": is_valid,
        "score": score,
        "total_guests": len(event.guests),
        "total_tables": len(event.tables),
        "draught_free_guests": len(draught_free_guests),
        "wheelchair_guests": len(wheelchair_guests),
        "hard_violations": [v.model_dump() for v in violations if v.severity == "hard"],
        "soft_violations": [v.model_dump() for v in violations if v.severity == "soft"],
        "highlights": highlights,
        "grandparents": gp_details,
        "feud_checks": feud_checks,
        "diff": plan.diff.model_dump() if plan.diff else None,
        "table_summaries": [s.model_dump() for s in summaries],
    }
