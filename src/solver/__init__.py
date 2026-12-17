"""Seating solvers, validation, minimal-disruption re-solving, and explanation."""

from .cpsat import build_family_units, solve_seating, solve_seating_cpsat
from .explain import explain_plan
from .heuristic import PlacementState, build_incremental_hint, solve_seating_heuristic
from .resolve import INCIDENT_TYPES, apply_venue_incident, resolve_late_rsvp, resolve_venue_incident
from .validator import CapacityError, check_event_capacity, guest_warmth_score, validate_plan

__all__ = [
    "INCIDENT_TYPES",
    "apply_venue_incident",
    "resolve_venue_incident",
    "CapacityError",
    "PlacementState",
    "build_family_units",
    "build_incremental_hint",
    "check_event_capacity",
    "explain_plan",
    "guest_warmth_score",
    "resolve_late_rsvp",
    "solve_seating",
    "solve_seating_cpsat",
    "solve_seating_heuristic",
    "validate_plan",
]
