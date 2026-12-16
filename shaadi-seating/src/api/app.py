"""FastAPI routes and static floor plan UI serving for Shaadi Seating."""

from __future__ import annotations

from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.config import STATIC_DIR, SolverConfig
from src.core import (
    CedarAuthorizer,
    build_late_rsvp_family,
    explain_plan,
    generate_winter_wedding,
    resolve_late_rsvp,
    solve_seating,
)
from src.models import SeatingPlan, WeddingEvent
from src.store import SeatingRepository


class GenerateRequest(BaseModel):
    event_id: str = "winter-shaadi-2026"
    name: str = "Royal Winter Shaadi (400 Guests)"
    guest_count: int = Field(default=400, ge=10, le=800)
    table_count: int = Field(default=44, ge=4, le=100)
    seed: int = 42


class LateRsvpRequest(BaseModel):
    family_name: str = "Chopra"
    family_size: int = Field(default=5, ge=1, le=10)
    include_draught_free_elder: bool = True
    wheelchair_count: int = Field(default=1, ge=0, le=3)
    separate_from_uncle: bool = True


class AuthCheckRequest(BaseModel):
    role: str = "WeddingPlanner"
    action: str = "resolve"
    family_id: str = ""
    resource_family_id: str = ""
    locked: bool = False
    rsvp_open: bool = True
    emergency: bool = False


def create_app(
    repo: SeatingRepository | None = None,
    authorizer: CedarAuthorizer | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(title="Shaadi Seating — Winter Wedding Planner", version="1.0.0")
    store = repo or SeatingRepository()
    auth = authorizer or CedarAuthorizer()

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    def _require_auth(role: str, action: str, event: WeddingEvent | None = None, emergency: bool = False) -> None:
        resource = {
            "locked": event.locked if event else False,
            "rsvp_open": event.rsvp_open if event else True,
        }
        decision = auth.authorize(
            principal={"role": role},
            action=action,
            resource=resource,
            context={"emergency": emergency},
        )
        if not decision.allowed:
            raise HTTPException(status_code=403, detail=decision.reason)

    def _ensure_default_event() -> tuple[WeddingEvent, SeatingPlan]:
        event = store.get_event("winter-shaadi-2026")
        if event is None:
            event = generate_winter_wedding()
            store.save_event(event)
        plan = store.get_latest_plan(event.id)
        if plan is None:
            plan = solve_seating(event, SolverConfig())
            store.save_plan(plan)
        return event, plan

    @app.get("/")
    def serve_index() -> FileResponse:
        index_path = STATIC_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="UI static/index.html not found.")
        return FileResponse(str(index_path))

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "shaadi-seating"}

    @app.get("/api/events")
    def list_events() -> dict:
        _ensure_default_event()
        return {"events": store.list_events()}

    @app.post("/api/events/generate")
    def generate_event(
        req: GenerateRequest,
        x_role: str = Header(default="WeddingPlanner"),
    ) -> dict:
        existing = store.get_event(req.event_id)
        _require_auth(x_role, "generate", existing)

        event = generate_winter_wedding(
            event_id=req.event_id,
            name=req.name,
            guest_count=req.guest_count,
            table_count=req.table_count,
            seed=req.seed,
        )
        plan = solve_seating(event, SolverConfig(random_seed=req.seed))
        store.save_event(event)
        store.save_plan(plan)
        return {
            "event": event.model_dump(),
            "plan": plan.model_dump(),
            "explanation": explain_plan(event, plan),
        }

    @app.get("/api/events/{event_id}")
    def get_event_details(
        event_id: str,
        x_role: str = Header(default="WeddingPlanner"),
    ) -> dict:
        if event_id == "winter-shaadi-2026":
            event, plan = _ensure_default_event()
        else:
            event = store.get_event(event_id)
            if event is None:
                raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")
            plan = store.get_latest_plan(event_id) or solve_seating(event)
            store.save_plan(plan)

        _require_auth(x_role, "view", event)
        return {
            "event": event.model_dump(),
            "plan": plan.model_dump(),
            "explanation": explain_plan(event, plan),
        }

    @app.post("/api/events/{event_id}/solve")
    def solve_event(
        event_id: str,
        x_role: str = Header(default="WeddingPlanner"),
    ) -> dict:
        event = store.get_event(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")
        _require_auth(x_role, "solve", event)

        prev = store.get_latest_plan(event_id)
        plan = solve_seating(event, SolverConfig())
        if prev is not None:
            plan.revision = prev.revision + 1
        store.save_plan(plan)
        return {
            "plan": plan.model_dump(),
            "explanation": explain_plan(event, plan),
        }

    @app.post("/api/events/{event_id}/rsvp")
    def add_late_rsvp(
        event_id: str,
        req: LateRsvpRequest,
        x_role: str = Header(default="WeddingPlanner"),
    ) -> dict:
        event = store.get_event(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")
        _require_auth(x_role, "resolve", event)

        prev_plan = store.get_latest_plan(event_id) or solve_seating(event)
        new_guests, new_constraints = build_late_rsvp_family(
            existing_event=event,
            family_name=req.family_name,
            family_size=req.family_size,
            include_draught_free_elder=req.include_draught_free_elder,
            wheelchair_count=req.wheelchair_count,
            separate_from_uncle=req.separate_from_uncle,
        )
        updated_event, new_plan = resolve_late_rsvp(
            event=event,
            previous_plan=prev_plan,
            new_guests=new_guests,
            new_constraints=new_constraints,
        )
        store.save_event(updated_event)
        store.save_plan(new_plan)
        return {
            "event": updated_event.model_dump(),
            "plan": new_plan.model_dump(),
            "explanation": explain_plan(updated_event, new_plan),
        }

    @app.get("/api/events/{event_id}/explain")
    def get_explanation(
        event_id: str,
        x_role: str = Header(default="WeddingPlanner"),
    ) -> dict:
        event = store.get_event(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")
        _require_auth(x_role, "explain", event)
        plan = store.get_latest_plan(event_id) or solve_seating(event)
        return explain_plan(event, plan)

    @app.post("/api/auth/check")
    def check_cedar_auth(req: AuthCheckRequest) -> dict:
        decision = auth.authorize(
            principal={"role": req.role, "family_id": req.family_id},
            action=req.action,
            resource={
                "family_id": req.resource_family_id,
                "locked": req.locked,
                "rsvp_open": req.rsvp_open,
            },
            context={"emergency": req.emergency},
        )
        return {
            "allowed": decision.allowed,
            "effect": decision.effect,
            "reason": decision.reason,
            "matched_policies": decision.matched_policies,
        }

    return app


app = create_app()
