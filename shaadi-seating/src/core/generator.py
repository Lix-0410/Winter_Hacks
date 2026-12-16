"""Synthetic winter wedding event generator (400 guests, draughts, wheelchairs, feuds)."""

from __future__ import annotations

import random
from typing import Literal

from src.models import Constraint, Guest, Table, WeddingEvent

FIRST_NAMES = [
    "Aarav", "Vivaan", "Aditya", "Kabir", "Rohan", "Arjun", "Siddharth", "Karan",
    "Ananya", "Diya", "Meera", "Kavya", "Isha", "Naina", "Riya", "Tara",
    "Dev", "Nikhil", "Sameer", "Vikram", "Harish", "Rajesh", "Suresh", "Mohan",
    "Priya", "Sunita", "Rekha", "Geeta", "Lakshmi", "Shanti", "Neha", "Pooja",
]

SURNAMES = [
    "Sharma", "Kapoor", "Malhotra", "Mehta", "Verma", "Patel", "Nair", "Iyer",
    "Bhatia", "Khanna", "Chopra", "Singhania", "Gupta", "Joshi", "Rao", "Bose",
]


def _build_winter_hall_tables(table_count: int = 44) -> list[Table]:
    """Create a 44-table winter banquet layout with realistic thermal zones and draughts."""
    tables: list[Table] = []
    cols = 8
    rows = (table_count + cols - 1) // cols  # 6 rows for 44 tables

    idx = 0
    for r in range(rows):
        for c in range(cols):
            if idx >= table_count:
                break
            idx += 1
            x = round(10.0 + c * (80.0 / max(1, cols - 1)), 1)
            y = round(14.0 + r * (74.0 / max(1, rows - 1)), 1)

            # Top 2 rows near the hearth/mandap are warmest and sheltered.
            # Bottom/outer edges near doors and tall windows have winter draughts.
            if r == 0 and 1 <= c <= 6:
                zone = "hearth_side"
                warmth = 10 if 2 <= c <= 5 else 9
                near_draught = False
                wheelchair_spots = 2 if c in (2, 3, 4, 5) else 1
            elif r in (1, 2) and 1 <= c <= 6:
                zone = "warm_interior"
                warmth = 8 if r == 1 else 7
                near_draught = False
                wheelchair_spots = 2 if (r == 1 and c in (2, 5)) else 1
            elif r == rows - 1 and c in (0, 1, 6, 7):
                zone = "door_draught"
                warmth = 2
                near_draught = True
                wheelchair_spots = 1
            elif c in (0, cols - 1) or r == rows - 1:
                zone = "window_side"
                warmth = 3 if (c in (0, cols - 1) and r >= 2) else 4
                near_draught = c in (0, cols - 1) and r >= 1
                wheelchair_spots = 1
            else:
                zone = "center_hall"
                warmth = 6 if r == 3 else 5
                near_draught = False
                wheelchair_spots = 1

            tables.append(
                Table(
                    id=f"T-{idx:02d}",
                    name=f"Table {idx}",
                    capacity=10,
                    wheelchair_spots=wheelchair_spots,
                    wheelchair_seat_penalty=1,
                    warmth_score=warmth,
                    near_draught=near_draught,
                    zone=zone,
                    x=x,
                    y=y,
                )
            )
    return tables


def generate_winter_wedding(
    event_id: str = "winter-shaadi-2026",
    name: str = "Royal Winter Shaadi (400 Guests)",
    guest_count: int = 400,
    table_count: int = 44,
    seed: int = 42,
) -> WeddingEvent:
    """Generate a deterministic 400-guest winter wedding dataset with real constraints."""
    rng = random.Random(seed)
    tables = _build_winter_hall_tables(table_count=table_count)
    guests: list[Guest] = []
    constraints: list[Constraint] = []

    guest_idx = 1
    family_idx = 1

    def next_guest_id() -> str:
        nonlocal guest_idx
        gid = f"G-{guest_idx:03d}"
        guest_idx += 1
        return gid

    # 1. Create 12 grandparents across 4 extended families (highest draught-free priority)
    grandparent_names = [
        ("Dadi Savitri", "bride", True),
        ("Dada Mohan", "bride", False),
        ("Nani Kamla", "bride", False),
        ("Nana Prakash", "bride", True),
        ("Dadi Pushpa", "groom", True),
        ("Dada Raghav", "groom", False),
        ("Nani Sumitra", "groom", False),
        ("Nana Kishore", "groom", True),
        ("Badi Dadi Saroj", "bride", False),
        ("Bade Dada Prem", "bride", False),
        ("Badi Nani Shakuntala", "groom", True),
        ("Bade Nana Devendra", "groom", False),
    ]
    for i in range(0, len(grandparent_names), 2):
        fam_id = f"FAM-{family_idx:03d}"
        family_idx += 1
        surname = SURNAMES[i % len(SURNAMES)]
        pair_ids: list[str] = []
        for g_name, side, wc in grandparent_names[i : i + 2]:
            if len(guests) >= guest_count:
                break
            gid = next_guest_id()
            pair_ids.append(gid)
            guests.append(
                Guest(
                    id=gid,
                    name=f"{g_name} {surname}",
                    family_id=fam_id,
                    side=side,
                    category="grandparent",
                    priority=10,
                    warmth_preference=10,
                    needs_draught_free=True,
                    uses_wheelchair=wc,
                    locked=False,
                    rsvp_wave="initial",
                )
            )
        if len(pair_ids) == 2:
            constraints.append(
                Constraint(
                    id=f"C-TOGETHER-{len(constraints) + 1:03d}",
                    type="must_together",
                    guest_ids=pair_ids,
                    reason="Grandparent couple sits together",
                )
            )

    # 2. Explicitly add the two feuding uncles (must stay at separate tables!)
    uncle_harish_id = next_guest_id()
    uncle_vikram_id = next_guest_id()
    guests.append(
        Guest(
            id=uncle_harish_id,
            name="Uncle Harish Sharma",
            family_id=f"FAM-{family_idx:03d}",
            side="bride",
            category="elder",
            priority=7,
            warmth_preference=9,
            needs_draught_free=True,
            uses_wheelchair=False,
        )
    )
    family_idx += 1
    guests.append(
        Guest(
            id=uncle_vikram_id,
            name="Uncle Vikram Malhotra",
            family_id=f"FAM-{family_idx:03d}",
            side="groom",
            category="elder",
            priority=7,
            warmth_preference=9,
            needs_draught_free=True,
            uses_wheelchair=False,
        )
    )
    family_idx += 1
    constraints.append(
        Constraint(
            id="C-UNCLE-FEUD-001",
            type="must_separate",
            guest_ids=[uncle_harish_id, uncle_vikram_id],
            reason="Keep Uncle Harish and Uncle Vikram at separate tables",
        )
    )

    # 3. Fill remaining guests up to guest_count in realistic family/friend groups
    vip_candidates: list[str] = []
    while len(guests) < guest_count:
        remaining = guest_count - len(guests)
        group_size = min(remaining, rng.choice([2, 3, 4, 4, 5, 6, 7]))
        fam_id = f"FAM-{family_idx:03d}"
        family_idx += 1
        surname = rng.choice(SURNAMES)
        side: Literal["bride", "groom", "both"] = rng.choice(["bride", "groom", "both"])

        # Simulate realistic winter contention: almost everyone wants warm tables (7-10)
        fam_ids: list[str] = []
        for member_idx in range(group_size):
            gid = next_guest_id()
            fam_ids.append(gid)
            first = rng.choice(FIRST_NAMES)
            is_elder = member_idx == 0 and rng.random() < 0.14
            is_vip = not is_elder and member_idx == 0 and rng.random() < 0.12
            is_child = member_idx >= 2 and rng.random() < 0.22
            uses_wc = rng.random() < 0.032  # ~12-13 additional wheelchair users across 400 guests
            needs_df = is_elder or uses_wc or (rng.random() < 0.05)

            category: Literal["grandparent", "elder", "vip", "family", "friend", "child"]
            if is_elder:
                category = "elder"
                priority = 8
            elif is_vip:
                category = "vip"
                priority = 7
            elif is_child:
                category = "child"
                priority = 4
            elif rng.random() < 0.35:
                category = "friend"
                priority = rng.randint(2, 4)
            else:
                category = "family"
                priority = rng.randint(3, 6)

            warmth_pref = rng.randint(8, 10) if (is_elder or is_vip or rng.random() < 0.68) else rng.randint(6, 8)

            guests.append(
                Guest(
                    id=gid,
                    name=f"{first} {surname}",
                    family_id=fam_id,
                    side=side,
                    category=category,
                    priority=priority,
                    warmth_preference=warmth_pref,
                    needs_draught_free=needs_df,
                    uses_wheelchair=uses_wc,
                    locked=False,
                    rsvp_wave="initial",
                )
            )
            if is_vip or is_elder:
                vip_candidates.append(gid)

        # Young children or spouses must sit with the first family member
        if len(fam_ids) >= 2:
            constraints.append(
                Constraint(
                    id=f"C-TOGETHER-{len(constraints) + 1:03d}",
                    type="must_together",
                    guest_ids=fam_ids[:2],
                    reason=f"Core household pair for {surname} family",
                )
            )

    # 4. Add 3 more must_separate constraints among older/VIP relatives for realism
    for k in range(3):
        if len(vip_candidates) >= 2 * (k + 1):
            g1 = vip_candidates[k * 2]
            g2 = vip_candidates[k * 2 + 1]
            if g1 != g2:
                constraints.append(
                    Constraint(
                        id=f"C-SEP-{len(constraints) + 1:03d}",
                        type="must_separate",
                        guest_ids=[g1, g2],
                        reason="Avoid seating rival extended-family heads together",
                    )
                )

    return WeddingEvent(
        id=event_id,
        name=name,
        rsvp_open=True,
        locked=False,
        tables=tables,
        guests=guests,
        constraints=constraints,
    )


def build_late_rsvp_family(
    existing_event: WeddingEvent,
    family_name: str = "Chopra",
    family_size: int = 5,
    include_draught_free_elder: bool = True,
    wheelchair_count: int = 1,
    separate_from_uncle: bool = False,
    seed: int = 99,
) -> tuple[list[Guest], list[Constraint]]:
    """Create a last-minute RSVP family batch compatible with an existing WeddingEvent."""
    rng = random.Random(seed + len(existing_event.guests))
    next_num = len(existing_event.guests) + 1
    fam_id = f"FAM-LATE-{next_num:03d}"

    new_guests: list[Guest] = []
    new_constraints: list[Constraint] = []

    for i in range(family_size):
        gid = f"G-{next_num + i:03d}"
        is_elder = include_draught_free_elder and i == 0
        uses_wc = i < wheelchair_count
        first = "Bua Asha" if is_elder else rng.choice(FIRST_NAMES)
        new_guests.append(
            Guest(
                id=gid,
                name=f"{first} {family_name}",
                family_id=fam_id,
                side="bride",
                category="elder" if is_elder else ("child" if i == family_size - 1 and family_size >= 4 else "family"),
                priority=9 if is_elder else 5,
                warmth_preference=10 if is_elder else 8,
                needs_draught_free=is_elder or uses_wc,
                uses_wheelchair=uses_wc,
                locked=False,
                rsvp_wave="late",
            )
        )

    if len(new_guests) >= 2:
        new_constraints.append(
            Constraint(
                id=f"C-LATE-TOGETHER-{next_num:03d}",
                type="must_together",
                guest_ids=[new_guests[0].id, new_guests[1].id],
                reason=f"Keep primary {family_name} late-RSVP pair together",
            )
        )

    if separate_from_uncle and existing_event.guests:
        uncle = next((g for g in existing_event.guests if "Harish" in g.name), existing_event.guests[0])
        new_constraints.append(
            Constraint(
                id=f"C-LATE-SEP-{next_num:03d}",
                type="must_separate",
                guest_ids=[new_guests[0].id, uncle.id],
                reason=f"Keep late guest {new_guests[0].name} separate from {uncle.name}",
            )
        )

    return new_guests, new_constraints
