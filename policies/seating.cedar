// Cedar authorization policies for Shaadi Seating (400-guest winter wedding planner)

// 1. Wedding planners have full control over events, seating generation, solving, and lock overrides.
permit(
    principal in Role::"WeddingPlanner",
    action in [
        Action::"view",
        Action::"generate",
        Action::"solve",
        Action::"resolve",
        Action::"explain",
        Action::"override_lock",
        Action::"report_incident"
    ],
    resource
);

// 2. Day-of coordinators can view plans, explain placements, and resolve last-minute RSVPs.
permit(
    principal in Role::"Coordinator",
    action in [
        Action::"view",
        Action::"resolve",
        Action::"explain",
        Action::"report_incident"
    ],
    resource
);

// 3. Coordinators can only override locked VIP/grandparent seats during an active emergency.
permit(
    principal in Role::"Coordinator",
    action == Action::"override_lock",
    resource
) when {
    context.emergency == true
};

// 4. Explicit safety guardrail: nobody except a WeddingPlanner can regenerate a locked plan.
forbid(
    principal,
    action == Action::"generate",
    resource
) when {
    resource.locked == true && !(principal in Role::"WeddingPlanner")
};

// 5. Family heads can only view their own family's assignment (non-empty family_id required).
permit(
    principal in Role::"FamilyHead",
    action == Action::"view",
    resource
) when {
    principal.family_id != "" && principal.family_id == resource.family_id
};

// 6. Family heads can submit a late RSVP while RSVPs are open.
permit(
    principal in Role::"FamilyHead",
    action == Action::"submit_rsvp",
    resource
) when {
    principal.family_id != "" && resource.rsvp_open == true
};
