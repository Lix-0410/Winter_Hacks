"""Table data model for the winter wedding venue floor plan."""

from typing import Literal
from pydantic import BaseModel, Field


class Table(BaseModel):
    """Represents a banquet table with thermal, draught, and accessibility attributes."""

    id: str
    name: str
    capacity: int = Field(default=10, ge=2, le=20)
    wheelchair_spots: int = Field(default=1, ge=0, le=6)
    wheelchair_seat_penalty: int = Field(default=1, ge=0, le=3)
    warmth_score: int = Field(default=6, ge=1, le=10)
    near_draught: bool = False
    zone: Literal["hearth_side", "warm_interior", "center_hall", "window_side", "door_draught"] = "center_hall"
    x: float = Field(default=50.0, ge=0.0, le=100.0)
    y: float = Field(default=50.0, ge=0.0, le=100.0)

    def effective_capacity(self, wheelchair_guests_count: int) -> int:
        """Compute available seats after reserving wheelchair clearance."""
        return max(0, self.capacity - wheelchair_guests_count * self.wheelchair_seat_penalty)
