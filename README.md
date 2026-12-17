# 🪑 Shaadi Seating Solver

**Seat 400 guests at a winter wedding: grandparents away from the draught, space for wheelchairs, the two uncles at separate tables, and a late family RSVP added without reshuffling everyone.**

![Tests](https://github.com/Lix-0410/Winter_Hacks/actions/workflows/tests.yml/badge.svg)

Built for **AWS Winter Hacks** (problem statement: *Shaadi Seating Solver*) on the **open-source track**. It runs fully on your machine with no AWS account.

<!-- Replace with a real screenshot or GIF of the floor plan -->
![Architecture diagram](docs/architecture.svg)

▶️ **Demo video:** _add link_ · 🌐 **Live demo:** _add link if hosted_

---

## The problem

Seating a big Indian wedding in winter is a constraint puzzle:

- **Everyone wants the warm tables** near the mandap or heaters, but there are only so many of them.
- **Hard rules can't be broken:** draught-sensitive elders can't sit near doors or windows, wheelchair users need accessible tables (which then have fewer chairs), and some relatives must never share a table.
- **Families RSVP at the last minute,** and adding them shouldn't move 300 people who already have place cards.

## What it does

| Feature | How |
|---|---|
| Seats 400+ guests across 44 tables | **OR-Tools CP-SAT** with families as the decision unit; stops once the plan is proven within 1% of the optimum. A greedy + local-search heuristic is kept as a baseline and warm start |
| Hard constraints always hold | Capacity (with wheelchair clearance), accessible spots, draught-free seating, must-separate, must-together |
| Soft preferences are balanced | Warmth preference × guest priority, family cohesion, prefer-together groups |
| **Late RSVPs with minimal disruption** | Re-solve starts from the previous plan and penalises every moved guest; the UI highlights only changed tables |
| Clear errors when a plan is impossible | Capacity is checked up front ("426 guests with 15 wheelchair clearances exceed 425 effective seats — you need at least 1 more table") |
| **Day-of venue incidents** | Planner/Coordinator marks a table *heater failed*, *draught* or *out of use* (with an optional note and a **preview-only** what-if). Only guests who have to move are re-seated; a harmless incident moves nobody |
| **Role-based access with Cedar** | Planner, Coordinator and FamilyHead roles enforced by AWS's open-source **Cedar** policy language |
| Explainable plans | Per-table summaries, feud checks, grandparent placement, warm-table contention stats |

## Architecture

```mermaid
flowchart LR
    UI["Floor-plan UI<br/>(static HTML/JS)"] -->|Bearer token| API["FastAPI"]
    API --> AUTH["Cedar authorizer<br/>(cedarpy + seating.cedar)"]
    API --> PIPE["Seating pipeline"]
    PIPE --> V["Pre-check capacity"]
    V --> S["Solve<br/>CP-SAT / heuristic"]
    S --> R["Late-RSVP re-solve<br/>(minimal disruption)"]
    R --> X["Validate + explain"]
    X --> DB[("SQLite + JSON")]
```

### Where AWS fits

| AWS open-source tool | Role in this project |
|---|---|
| **Cedar** | Every API call is authorised against `policies/seating.cedar`. FamilyHeads see only their own family's table, so private constraints like feud reasons stay with the planner. Coordinators can override locked seats only when `context.emergency == true`. |

**Path to AWS cloud.** The pipeline is built so each stage maps to a managed service: FastAPI routes → **Lambda + API Gateway**, the pipeline stages → **Step Functions**, SQLite → **DynamoDB**, the static UI → **Amplify Hosting**, and Cedar policies → **Amazon Verified Permissions**.

## How the solver works

1. **Pre-check:** reject impossible events up front (seats after wheelchair clearance, accessible spots, draught-free seats).
2. **Build units:** each family (plus anyone it must sit with) becomes one unit if it fits at a table. Families that can't fit fall back to smaller must-together groups, with a penalty per extra table used.
3. **Warm start:** the greedy heuristic produces a valid plan in milliseconds, which is passed to CP-SAT as a hint.
4. **Optimise:** CP-SAT maximises warmth × priority (plus stability on re-solves) under the hard constraints and stops once the plan is proven within 1% of the optimum (`relative_gap_limit`).
5. **Report:** each plan stores `solver_status`, `objective`, `best_bound` and `gap_pct`, and is re-validated independently.

## Constraint model

| Constraint | Type | Rule |
|---|---|---|
| Table capacity | Hard | Guests ≤ capacity − (wheelchair users × clearance) |
| Wheelchair spots | Hard | Wheelchair users ≤ accessible spots at the table |
| Draught-free | Hard | `needs_draught_free` guests never sit at `near_draught` tables |
| Must-separate | Hard | Listed guests are all at different tables (e.g. the two uncles) |
| Must-together | Hard | Couples and core household pairs share a table |
| Warmth | Soft | Penalise (preference − table warmth) × guest priority |
| Family cohesion | Soft | Penalise each extra table a family is split across |
| Prefer-together | Soft | Penalise split preference groups |
| Stability (re-solve) | Soft | Penalise every previously seated guest who moves |

## Roles (Cedar)

| Demo token | User | Role | Can do |
|---|---|---|---|
| `planner-token` | Priya | WeddingPlanner | Everything: generate, solve, resolve, explain, report incidents, override locks |
| `coord-token` | Rohan | Coordinator | View, explain, add late RSVPs, report venue incidents; override locks only in an emergency |
| `family-001-token` | Dada Mohan | FamilyHead (FAM-001) | View **own family's** seating, submit an RSVP while RSVPs are open |
| `family-007-token` | Uncle Harish | FamilyHead (FAM-007) | Same, for FAM-007 |

> These are demo tokens for the hackathon, not production authentication.

## Quick start

```bash
git clone https://github.com/Lix-0410/Winter_Hacks.git
cd Winter_Hacks
python -m venv .venv
# Windows: .venv\Scripts\activate    macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python run.py
```

Open <http://127.0.0.1:8000>, pick a demo user, and explore. The first run generates a 400-guest wedding and solves it.

Run the tests:

```bash
pip install -r requirements-dev.txt
pytest -v
```

## API

| Method | Route | Purpose |
|---|---|---|
| POST | `/api/auth/login` | Exchange a demo token for a user |
| GET | `/api/auth/demo-users` | List demo users |
| GET | `/api/my-family` | FamilyHead: own family's seating only |
| GET | `/api/events` | List events |
| POST | `/api/events/generate` | Generate a synthetic wedding and solve it |
| GET | `/api/events/{id}` | Event + latest plan + explanation |
| POST | `/api/events/{id}/solve?solver=cpsat\|heuristic` | Re-solve from scratch |
| POST | `/api/events/{id}/rsvp` | Add a late family with a minimal-disruption re-solve |
| POST | `/api/events/{id}/tables/{table_id}/incident` | Report `heater_failed` / `draught` / `out_of_use` / `none` (restore); `preview: true` previews without saving |
| GET | `/api/events/{id}/explain` | Plan explanation |
| POST | `/api/auth/check` | Try a Cedar decision (for the demo) |

Interactive docs: <http://127.0.0.1:8000/docs>

## Results

Measured on the default generated wedding (400 guests, 44 tables, seed 42). Regenerate with `python scripts/benchmark.py`.

| Scenario | Result |
|---|---|
| Initial solve, 400 guests | 0 hard violations, 93/93 families intact |
| CP-SAT vs greedy heuristic | **CP-SAT: 150/318** warmth-seekers at warm tables, score 8004.6, **gap 0.96%** (7.9 s) · Heuristic: 130/318, score 7346.1, no optimality proof (39 ms) |
| Late RSVP #1 (406 guests, +6, 2 wheelchair) | 10 existing guests moved (0.6 s) |
| Late RSVP #2 (412 guests, +6) | 0 moved: fitted into free seats without re-solving (<1 ms) |
| Late RSVP #3 (418 guests, +6) | 19 existing guests moved (0.7 s) |
| Venue incident: heater fails at the table with most draught-sensitive guests | 17 guests moved (0.6 s), plan valid |
| Venue incident: same table out of use | 18 guests moved (0.9 s), plan valid |
| Venue incident: heater fails at a table with no sensitive guests | 0 guests moved (1 ms) |
| Late RSVP #4 (426 guests > 425 effective seats) | Rejected: "Shortfall: 1 seat(s) — you need at least 1 more table(s)" |

## Project structure

```
├── run.py                  # one-command start (seeds a demo wedding)
├── policies/seating.cedar  # Cedar authorization rules
├── src/
│   ├── api/                # FastAPI routes
│   ├── auth/               # Cedar authorizer + demo users
│   ├── solver/             # CP-SAT, heuristic, re-solve, validator, explain
│   ├── synth/              # synthetic wedding generator
│   ├── models/             # Pydantic models (Guest, Table, Constraint, Plan)
│   └── store/              # SQLite/JSON persistence
├── static/                 # floor-plan UI
├── scripts/benchmark.py    # solver comparison
├── tests/
└── docs/                   # architecture diagram, screenshots
```

## Roadmap

- [ ] CSV import for real guest lists
- [ ] Constraint editor in the UI
- [x] Day-of venue incidents (heater failed / draught / out of use) with minimal-move re-solve and preview
- [ ] Explanation of which constraints conflict when a plan is infeasible
- [ ] Export place cards / seating chart (CSV, PDF)
- [ ] Deploy on AWS (Lambda + Step Functions + DynamoDB + Amplify)

## Team

- Amy Rangari ([@Lix-0410](https://github.com/Lix-0410))
- _add teammates_

## License

MIT
