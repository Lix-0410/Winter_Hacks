"""Constraint data model for seating rules between guests."""

from typing import Literal
from pydantic import BaseModel, Field


class Constraint(BaseModel):
    """Defines a seating constraint among two or more guests."""

    id: str
    type: Literal["must_separate", "must_together", "prefer_together"]
    guest_ids: list[str] = Field(min_length=2)
    reason: str = ""
