"""One-command entrypoint to seed the 400-guest winter wedding and launch the UI + API."""

from __future__ import annotations

import argparse
import uvicorn

from src.config import DATA_DIR, SolverConfig
from src.solver import solve_seating
from src.store import SeatingRepository
from src.synth import generate_winter_wedding


def bootstrap_default_event() -> None:
    """Ensure a default 400-guest winter wedding event and solved plan exist in data/."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    repo = SeatingRepository()
    event_id = "winter-shaadi-2026"
    event = repo.get_event(event_id)
    if event is None:
        event = generate_winter_wedding(event_id=event_id)
        repo.save_event(event)
    if repo.get_latest_plan(event_id) is None:
        plan = solve_seating(event, SolverConfig())
        repo.save_plan(plan)


def main() -> None:
    parser = argparse.ArgumentParser(description="Start Shaadi Seating winter wedding planner.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Bind port (default: 8000)")
    parser.add_argument("--reload", action="store_true", help="Enable auto-reload for development")
    args = parser.parse_args()

    bootstrap_default_event()
    print(f"Shaadi Seating running at http://{args.host}:{args.port}")
    uvicorn.run("src.api.app:app", host=args.host, port=args.port, reload=args.reload)


if __name__ == "__main__":
    main()
