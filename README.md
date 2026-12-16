# Winter Wedding Seating Planner

An automated, constraint-aware seating planner built for a **400-guest winter wedding** using **AWS Amplify**, **AWS Step Functions**, and **AWS Lambda**.

## The Problem

Planning seating for 400 guests in a winter venue goes far beyond filling chairs:

- **Hard physical & accessibility constraints**
  - **Draught-free zones:** Grandparents and heat-sensitive guests must be placed at warm, sheltered tables away from doors and windows.
  - **Wheelchair accessibility:** Accessible tables require wider aisle clearance and adjusted seat counts so wheelchairs fit comfortably.
  - **Social separation:** Certain guests (like *those two uncles*) must never be assigned to the same table.
  - **Family & party grouping:** Households and plus-ones should stay together whenever possible.
- **The hard part**
  1. **Resource contention:** Almost everyone requests the same warm, centrally located tables, making naive greedy placement fail or leave VIPs out in the cold.
  2. **Last-minute RSVPs:** When an entire family RSVPs right before the wedding, inserting them cannot break existing accessibility, separation, or warmth rules—and shouldn't needlessly reshuffle all 400 guests.

---

## Architecture Overview

```mermaid
flowchart LR
    U["Wedding Planner / Guests"] --> A["AWS Amplify (Web UI & Auth)"]
    A --> API["API Gateway / AppSync"]
    API --> SFN["AWS Step Functions (Seating Orchestrator)"]
    SFN --> L1["Lambda: Validate Constraints & Venue Map"]
    SFN --> L2["Lambda: Hard-Constraint Placement (Accessibility, Draught-Free, Separation)"]
    SFN --> L3["Lambda: Thermal & Preference Optimizer"]
    SFN --> L4["Lambda: Incremental Late-RSVP Rebalancer"]
    L4 --> DB["Database (Guest List, Tables, Seating Plan)"]
```

### AWS Services Used

| Service | Role in the Solution |
| --- | --- |
| **AWS Amplify** | Hosts the planner dashboard and RSVP portal, manages authentication, and displays interactive table layouts, guest constraints, and conflict alerts. |
| **AWS Step Functions** | Orchestrates the multi-step seating pipeline—from constraint validation and solver execution to conflict resolution, incremental RSVP updates, and failure handling. |
| **AWS Lambda** | Runs stateless compute steps for constraint checking, initial seating optimization, minimum-disruption re-balancing for last-minute RSVPs, and rule verification. |

---

## Constraint Model

The seating engine separates requirements into **hard constraints** (must never be violated) and **soft preferences** (scored and balanced under contention):

| Constraint | Type | Rule |
| --- | --- | --- |
| **Table Capacity & Wheelchair Clearance** | Hard | Total seats plus wheelchair space allowances cannot exceed the table's accessible capacity. |
| **Draught-Free Priority** | Hard | Guests flagged as draught-sensitive (e.g., grandparents) are restricted to `warm` / `interior` zone tables. |
| **Must-Separate Pairs** | Hard | Conflicting guests (e.g., Uncle A and Uncle B) cannot share a `tableId`. |
| **Party / Family Cohesion** | Hard / High | Families and late-RSVP households are placed at the same table or adjacent tables if the group exceeds single-table capacity. |
| **Warm-Table Contention** | Soft (Weighted) | Remaining warm seats are allocated by priority score (age, mobility, health notes, relationship tier) rather than first-come, first-served. |
| **Minimal Disruption on Re-plan** | Soft (Weighted) | When re-balancing for a late RSVP, moves are penalized so most locked/existing guests stay at their assigned tables. |

---

## Workflow Design (Step Functions + Lambda)

### 1. Initial 400-Guest Plan Generation
1. **Load & Validate State (Lambda):** Validates all 400 guest profiles, family groups, mobility requirements, separation pairs, and venue table metadata (zone warmth, doorway proximity, wheelchair slots).
2. **Reserve & Lock Priority Zones (Lambda):** Assigns wheelchair-accessible tables and draught-free warm tables to grandparents and high-priority guests first.
3. **Solve Remaining Assignments (Lambda / Map State):** Runs candidate seating assignments across remaining guests while respecting separation rules and balancing warm-table contention.
4. **Verify & Persist (Lambda):** Audits the final 400-seat assignment for zero hard-constraint violations before saving the active seating chart.

### 2. Last-Minute Family RSVP Re-balancing
When a new family RSVPs late:
1. **Trigger Workflow (Amplify -> Step Functions):** Submits the late RSVP party size and constraints (e.g., wheelchair space, warm-zone need, separation rules).
2. **Local Fit Check (Lambda):** Searches for an existing table or small cluster of warm/accessible tables that can absorb the family with zero or minimal swaps.
3. **Bounded Re-optimization (Lambda):** If no direct fit exists, runs a localized swap search (e.g., moving flexible non-constrained parties from warm tables to standard tables) to free space without breaking separation or accessibility rules.
4. **Publish Diff (Amplify):** Highlights only the changed tables and updated place cards for the wedding coordinator to review and approve.

---

## Example Data Models

### Venue Table
```json
{
  "tableId": "T-04",
  "capacity": 10,
  "zone": "warm-interior",
  "nearDraught": false,
  "wheelchairSlots": 2,
  "wheelchairSeatPenalty": 1
}
```

### Guest / Party Constraint
```json
{
  "guestId": "G-108",
  "partyId": "P-042",
  "name": "Grandma Rose",
  "requiresDraughtFree": true,
  "requiresWheelchairSpace": true,
  "warmthPriority": 100,
  "separateFrom": [],
  "locked": true
}
```

---

## Getting Started (Project Structure Blueprint)

As you build out the project, organize components cleanly by service:

- `frontend/` — AWS Amplify web app (venue map, constraint editor, RSVP intake, diff viewer)
- `workflows/` — AWS Step Functions state machine definitions (`.asl.json`) for initial planning and late-RSVP re-balancing
- `functions/` — AWS Lambda handlers for validation, constraint solving, and minimum-disruption re-balancing
