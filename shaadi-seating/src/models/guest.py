"""Guest data model for wedding seating."""

from typing import Literal
from pydantic import BaseModel, Field


class Guest(BaseModel):
    """Represents a single wedding guest and their seating requirements."""

    id: str
    name: str
    family_id: str
    side: Literal["bride", "groom", "both"] = "both"
    category: Literal["grandparent", "elder", "vip", "family", "friend", "child"] = "family"
    priority: int = Field(default=3, ge=1, le=10)
    warmth_preference: int = Field(default=7, ge=1, le=10)
    needs_draught_free: bool = False
    uses_wheelchair: bool = False
    locked: bool = False
    rsvp_wave: Literal["initial", "late"] = "initial"
