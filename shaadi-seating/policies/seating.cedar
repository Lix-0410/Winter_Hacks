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
        Action::"override_lock"
    ],
    resource
);

// 2. Day-of coordinators can view plans, explain placements, and resolve last-minute RSVPs.
permit(
    principal in Role::"Coordinator",
    action in [
        Action::"view",
        Action::"resolve",
        Action::"explain"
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

// 4. Explicit safety guardrail: nobody except a WeddingPlanner can delete or regenerate an approved plan.
forbid(
    principal,
    action == Action::"generate",
    resource
) when {
    resource.locked == true && !(principal in Role::"WeddingPlanner")
};

// 5. Family heads can view their own seating assignment and submit a late RSVP while RSVPs are open.
permit(
    principal in Role::"FamilyHead",
    action == Action::"view",
    resource
) when {
    principal.family_id == resource.family_id
};

permit(
    principal in Role::"FamilyHead",
    action == Action::"submit_rsvp",
    resource
) when {
    resource.rsvp_open == true
};
