"""FastAPI routes, token auth + Cedar enforcement, and static floor plan UI serving."""

from __future__ import annotations

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.auth import DEMO_USERS, CedarAuthorizer, DemoUser, resolve_token
from src.config import STATIC_DIR, SolverConfig
from src.models import SeatingPlan, WeddingEvent
from src.solver import (
    CapacityError,
    explain_plan,
    resolve_late_rsvp,
    resolve_venue_incident,
    solve_seating_cpsat,
    solve_seating_heuristic,
    validate_plan,
)
from src.store import SeatingRepository
from src.synth import build_late_rsvp_family, generate_winter_wedding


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


class IncidentRequest(BaseModel):
    incident: str = Field(pattern="^(heater_failed|draught|out_of_use|none)$")
    note: str = Field(default="", max_length=200)
    preview: bool = False


class LoginRequest(BaseModel):
    token: str


class AuthCheckRequest(BaseModel):
    role: str = "FamilyHead"
    action: str = "view"
    family_id: str = ""
    resource_family_id: str = "__all__"
    locked: bool = False
    rsvp_open: bool = True
    emergency: bool = False


def create_app(
    repo: SeatingRepository | None = None,
    authorizer: CedarAuthorizer | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(title="Shaadi Seating — Winter Wedding Planner", version="1.1.0")
    store = repo or SeatingRepository()
    auth = authorizer or CedarAuthorizer()

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    def _current_user(
        authorization: str | None = Header(default=None),
        x_auth_token: str | None = Header(default=None),
    ) -> DemoUser:
        user = resolve_token(authorization or x_auth_token)
        if user is None:
            raise HTTPException(
                status_code=401,
                detail="Authentication required. Provide a valid Bearer token via /api/auth/login.",
            )
        return user

    def _require_auth(
        user: DemoUser,
        action: str,
        event: WeddingEvent | None = None,
        resource_family_id: str = "__all__",
        emergency: bool = False,
    ) -> None:
        resource = {
            "id": event.id if event else "winter-shaadi-2026",
            "family_id": resource_family_id,
            "locked": event.locked if event else False,
            "rsvp_open": event.rsvp_open if event else True,
        }
        decision = auth.authorize(
            principal={"id": user.id, "role": user.role, "family_id": user.family_id},
            action=action,
            resource=resource,
            context={"emergency": emergency},
        )
        if not decision.allowed:
            raise HTTPException(status_code=403, detail=decision.reason)

    def _verify_plan_on_read(event: WeddingEvent, plan: SeatingPlan) -> SeatingPlan:
        """Recompute validity, violations, and score instead of trusting stored valid flag."""
        is_valid, violations, score, _ = validate_plan(event, plan.assignments)
        return plan.model_copy(
            update={"valid": is_valid, "violations": violations, "score": score}
        )

    def _ensure_default_event() -> tuple[WeddingEvent, SeatingPlan]:
        event = store.get_event("winter-shaadi-2026")
        if event is None:
            event = generate_winter_wedding()
            store.save_event(event)
        plan = store.get_latest_plan(event.id)
        if plan is None:
            plan = solve_seating_cpsat(event, SolverConfig())
            store.save_plan(plan)
        return event, _verify_plan_on_read(event, plan)

    @app.get("/")
    def serve_index() -> FileResponse:
        index_path = STATIC_DIR / "index.html"
        if not index_path.exists():
            raise HTTPException(status_code=404, detail="UI static/index.html not found.")
        return FileResponse(str(index_path))

    @app.get("/api/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "service": "shaadi-seating"}

    @app.get("/api/auth/demo-users")
    def list_demo_users() -> dict:
        return {
            "users": [
                {
                    "token": u.token,
                    "id": u.id,
                    "role": u.role,
                    "family_id": u.family_id,
                    "label": u.label,
                }
                for u in DEMO_USERS.values()
            ]
        }

    @app.post("/api/auth/login")
    def login(req: LoginRequest) -> dict:
        user = resolve_token(req.token)
        if user is None:
            raise HTTPException(status_code=401, detail="Invalid demo login token.")
        return {
            "token": user.token,
            "user": {
                "id": user.id,
                "role": user.role,
                "family_id": user.family_id,
                "label": user.label,
            },
        }

    @app.get("/api/my-family")
    def get_my_family(
        event_id: str = Query(default="winter-shaadi-2026"),
        user: DemoUser = Depends(_current_user),
    ) -> dict:
        if event_id == "winter-shaadi-2026":
            event, plan = _ensure_default_event()
        else:
            event = store.get_event(event_id)
            if event is None:
                raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")
            raw_plan = store.get_latest_plan(event_id)
            if raw_plan is None:
                raise HTTPException(status_code=404, detail="No plan generated yet.")
            plan = _verify_plan_on_read(event, raw_plan)

        # FamilyHead can only view their own family_id; Planners/Coordinators can view any requested family
        target_family = user.family_id or (event.guests[0].family_id if event.guests else "")
        _require_auth(user, "view", event, resource_family_id=target_family)

        table_map = {t.id: t for t in event.tables}
        family_guests = [g for g in event.guests if g.family_id == target_family]
        seats = []
        for g in family_guests:
            tid = plan.assignments.get(g.id)
            tbl = table_map.get(tid) if tid else None
            seats.append(
                {
                    "guest_id": g.id,
                    "name": g.name,
                    "category": g.category,
                    "uses_wheelchair": g.uses_wheelchair,
                    "needs_draught_free": g.needs_draught_free,
                    "table_id": tbl.id if tbl else None,
                    "table_name": tbl.name if tbl else "Unassigned",
                    "zone": tbl.zone if tbl else None,
                    "warmth_score": tbl.warmth_score if tbl else None,
                    "near_draught": tbl.near_draught if tbl else None,
                }
            )

        return {
            "event_id": event.id,
            "event_name": event.name,
            "family_id": target_family,
            "plan_valid": plan.valid,
            "revision": plan.revision,
            "seats": seats,
        }

    @app.get("/api/events")
    def list_events(user: DemoUser = Depends(_current_user)) -> dict:
        _ensure_default_event()
        _require_auth(user, "view")
        return {"events": store.list_events()}

    @app.post("/api/events/generate")
    def generate_event(
        req: GenerateRequest,
        user: DemoUser = Depends(_current_user),
    ) -> dict:
        existing = store.get_event(req.event_id)
        _require_auth(user, "generate", existing)

        event = generate_winter_wedding(
            event_id=req.event_id,
            name=req.name,
            guest_count=req.guest_count,
            table_count=req.table_count,
            seed=req.seed,
        )
        try:
            plan = solve_seating_cpsat(event, SolverConfig(random_seed=req.seed))
        except CapacityError as exc:
            return JSONResponse(
                status_code=409,
                content={
                    "detail": str(exc),
                    "shortfall": exc.shortfall,
                    "tables_needed": exc.tables_needed,
                },
            )

        store.delete_plans(req.event_id)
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
        user: DemoUser = Depends(_current_user),
    ) -> dict:
        if event_id == "winter-shaadi-2026":
            event, plan = _ensure_default_event()
        else:
            event = store.get_event(event_id)
            if event is None:
                raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")
            raw_plan = store.get_latest_plan(event_id)
            if raw_plan is None:
                plan = solve_seating_cpsat(event)
                store.save_plan(plan)
            else:
                plan = _verify_plan_on_read(event, raw_plan)

        _require_auth(user, "view", event, resource_family_id="__all__")
        return {
            "event": event.model_dump(),
            "plan": plan.model_dump(),
            "explanation": explain_plan(event, plan),
        }

    @app.post("/api/events/{event_id}/solve")
    def solve_event(
        event_id: str,
        solver: str = Query(default="cpsat", pattern="^(cpsat|heuristic)$"),
        user: DemoUser = Depends(_current_user),
    ) -> dict:
        event = store.get_event(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")
        _require_auth(user, "solve", event)

        prev = store.get_latest_plan(event_id)
        try:
            if solver == "heuristic":
                plan = solve_seating_heuristic(event, SolverConfig())
            else:
                plan = solve_seating_cpsat(event, SolverConfig())
        except CapacityError as exc:
            return JSONResponse(
                status_code=409,
                content={
                    "detail": str(exc),
                    "shortfall": exc.shortfall,
                    "tables_needed": exc.tables_needed,
                },
            )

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
        user: DemoUser = Depends(_current_user),
    ) -> dict:
        event = store.get_event(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")
        _require_auth(user, "resolve", event)

        raw_prev = store.get_latest_plan(event_id)
        prev_plan = _verify_plan_on_read(event, raw_prev) if raw_prev else solve_seating_cpsat(event)
        new_guests, new_constraints = build_late_rsvp_family(
            existing_event=event,
            family_name=req.family_name,
            family_size=req.family_size,
            include_draught_free_elder=req.include_draught_free_elder,
            wheelchair_count=req.wheelchair_count,
            separate_from_uncle=req.separate_from_uncle,
        )
        try:
            updated_event, new_plan = resolve_late_rsvp(
                event=event,
                previous_plan=prev_plan,
                new_guests=new_guests,
                new_constraints=new_constraints,
            )
        except CapacityError as exc:
            return JSONResponse(
                status_code=409,
                content={
                    "detail": str(exc),
                    "shortfall": exc.shortfall,
                    "tables_needed": exc.tables_needed,
                },
            )

        store.save_event(updated_event)
        store.save_plan(new_plan)
        return {
            "event": updated_event.model_dump(),
            "plan": new_plan.model_dump(),
            "explanation": explain_plan(updated_event, new_plan),
        }

    @app.post("/api/events/{event_id}/tables/{table_id}/incident")
    def report_table_incident(
        event_id: str,
        table_id: str,
        req: IncidentRequest,
        user: DemoUser = Depends(_current_user),
    ) -> dict:
        """Heater failed / draught / table out of use: re-seat with minimal moves."""
        event = store.get_event(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")
        _require_auth(user, "report_incident", event)
        if all(t.id != table_id for t in event.tables):
            raise HTTPException(status_code=404, detail=f"Table '{table_id}' not found.")

        raw_prev = store.get_latest_plan(event_id)
        prev_plan = _verify_plan_on_read(event, raw_prev) if raw_prev else solve_seating_cpsat(event)
        try:
            updated_event, new_plan = resolve_venue_incident(
                event=event,
                previous_plan=prev_plan,
                table_id=table_id,
                incident=req.incident,
                note=req.note,
            )
        except CapacityError as exc:
            return JSONResponse(
                status_code=409,
                content={
                    "detail": str(exc),
                    "shortfall": exc.shortfall,
                    "tables_needed": exc.tables_needed,
                },
            )

        if not req.preview:
            store.save_event(updated_event)
            store.save_plan(new_plan)
        return {
            "preview": req.preview,
            "event": updated_event.model_dump(),
            "plan": new_plan.model_dump(),
            "explanation": explain_plan(updated_event, new_plan),
        }

    @app.get("/api/events/{event_id}/explain")
    def get_explanation(
        event_id: str,
        user: DemoUser = Depends(_current_user),
    ) -> dict:
        event = store.get_event(event_id)
        if event is None:
            raise HTTPException(status_code=404, detail=f"Event '{event_id}' not found.")
        _require_auth(user, "explain", event)
        raw_plan = store.get_latest_plan(event_id)
        plan = _verify_plan_on_read(event, raw_plan) if raw_plan else solve_seating_cpsat(event)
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
