"""Configuration defaults for weights, solver limits, and filesystem paths."""

from pathlib import Path
from pydantic import BaseModel

ROOT_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT_DIR / "data"
STATIC_DIR = ROOT_DIR / "static"
POLICY_PATH = ROOT_DIR / "policies" / "seating.cedar"
DEFAULT_DB_PATH = DATA_DIR / "shaadi.db"


class Weights(BaseModel):
    """Objective weights for balancing seating quality vs. disruption."""

    warmth_match_weight: float = 10.0
    family_cohesion_weight: float = 60.0
    prefer_together_weight: float = 30.0
    disruption_penalty: float = 45.0
    unseated_penalty: float = 20000.0
    hard_violation_penalty: float = 50000.0


class SolverConfig(BaseModel):
    """Runtime and scale defaults for the seating solver."""

    initial_time_limit_sec: float = 15.0
    relative_gap_limit: float = 0.01  # stop early once within 1% of the proven optimum
    num_workers: int = 8
    resolve_time_limit_sec: float = 2.5
    max_iterations: int = 4000
    random_seed: int = 42
    default_guest_count: int = 400
    default_table_count: int = 44
