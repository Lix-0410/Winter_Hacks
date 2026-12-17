"""Wedding event, violation, diff, and seating plan Pydantic models."""

from typing import Literal
from pydantic import BaseModel, Field

from .constraint import Constraint
from .guest import Guest
from .table import Table


class WeddingEvent(BaseModel):
    """Complete problem instance for a wedding seating plan."""

    id: str
    name: str
    rsvp_open: bool = True
    locked: bool = False
    tables: list[Table]
    guests: list[Guest]
    constraints: list[Constraint] = Field(default_factory=list)


class Violation(BaseModel):
    """Represents a hard or soft seating constraint violation."""

    severity: Literal["hard", "soft"]
    code: str
    message: str
    table_id: str | None = None
    guest_ids: list[str] = Field(default_factory=list)


class TableSummary(BaseModel):
    """Per-table occupancy, accessibility, and thermal status."""

    table_id: str
    table_name: str
    zone: str
    warmth_score: int
    near_draught: bool
    capacity: int
    effective_capacity: int
    wheelchair_spots: int
    wheelchair_used: int
    guest_ids: list[str] = Field(default_factory=list)
    guest_count: int = 0
    available: bool = True
    incident: str = "none"


class MovedGuest(BaseModel):
    """Describes a guest moved during a late-RSVP re-solve."""

    guest_id: str
    guest_name: str
    from_table: str
    to_table: str


class PlanDiff(BaseModel):
    """Tracks changes between a previous plan and a re-solved plan."""

    added_guests: list[str] = Field(default_factory=list)
    moved_guests: list[MovedGuest] = Field(default_factory=list)
    displaced_count: int = 0
    reason: str = ""


class SeatingPlan(BaseModel):
    """Output seating assignment and evaluation metadata."""

    event_id: str
    revision: int = 1
    assignments: dict[str, str] = Field(default_factory=dict)
    score: float = 0.0
    valid: bool = True
    violations: list[Violation] = Field(default_factory=list)
    solve_time_ms: float = 0.0
    notes: list[str] = Field(default_factory=list)
    diff: PlanDiff | None = None
    solver_status: str = ""
    objective: float | None = None
    best_bound: float | None = None
    gap_pct: float | None = None
