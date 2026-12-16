"""Cedar policy evaluator backed by policies/seating.cedar (uses cedarpy when available)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from src.config import POLICY_PATH

try:
    import cedarpy
except ImportError:  # pragma: no cover - fallback for environments without cedarpy
    cedarpy = None


@dataclass(frozen=True)
class AuthDecision:
    """Result of evaluating a Cedar authorization request."""

    allowed: bool
    effect: str
    reason: str
    matched_policies: list[str]
    engine: str = "cedarpy"


@dataclass
class _ParsedPolicy:
    index: int
    effect: str  # "permit" | "forbid"
    principal_role: str | None
    actions: set[str] | None
    when_clause: str | None


def _strip_comments(text: str) -> str:
    lines = []
    for line in text.splitlines():
        stripped = line.split("//", 1)[0]
        if stripped.strip():
            lines.append(stripped)
    return "\n".join(lines)


def _parse_cedar_policies(policy_text: str) -> list[_ParsedPolicy]:
    """Parse permit/forbid statements from a Cedar policy file (fallback engine)."""
    clean = _strip_comments(policy_text)
    statements = [s.strip() for s in clean.split(";") if s.strip()]
    parsed: list[_ParsedPolicy] = []

    for idx, stmt in enumerate(statements, start=1):
        head_match = re.match(r"^(permit|forbid)\s*\((.*?)\)\s*(?:when\s*\{(.*)\})?$", stmt, re.DOTALL)
        if not head_match:
            continue
        effect, header, when_clause = head_match.groups()

        role_match = re.search(r'principal\s+in\s+Role::"([^"]+)"', header)
        principal_role = role_match.group(1) if role_match else None

        actions: set[str] | None = None
        eq_act = re.search(r'action\s*==\s*Action::"([^"]+)"', header)
        in_act = re.search(r"action\s+in\s*\[(.*?)\]", header, re.DOTALL)
        if eq_act:
            actions = {eq_act.group(1)}
        elif in_act:
            actions = set(re.findall(r'Action::"([^"]+)"', in_act.group(1)))

        parsed.append(
            _ParsedPolicy(
                index=idx,
                effect=effect,
                principal_role=principal_role,
                actions=actions,
                when_clause=when_clause.strip() if when_clause else None,
            )
        )
    return parsed


def _resolve_value(token: str, principal: dict, resource: dict, context: dict):
    token = token.strip()
    if token == "true":
        return True
    if token == "false":
        return False
    if token.startswith('"') and token.endswith('"'):
        return token[1:-1]
    if "." in token:
        root, attr = token.split(".", 1)
        mapping = {"principal": principal, "resource": resource, "context": context}.get(root, {})
        return mapping.get(attr)
    return token


def _eval_clause(clause: str, principal: dict, resource: dict, context: dict) -> bool:
    """Evaluate conjunctions of Cedar when-clauses."""
    parts = [p.strip() for p in clause.split("&&") if p.strip()]
    role = principal.get("role")

    for part in parts:
        neg_role = re.match(r'^!\(\s*principal\s+in\s+Role::"([^"]+)"\s*\)$', part)
        if neg_role:
            if role == neg_role.group(1):
                return False
            continue

        pos_role = re.match(r'^principal\s+in\s+Role::"([^"]+)"$', part)
        if pos_role:
            if role != pos_role.group(1):
                return False
            continue

        eq_match = re.match(r"^(.+?)\s*==\s*(.+)$", part)
        if eq_match:
            left = _resolve_value(eq_match.group(1), principal, resource, context)
            right = _resolve_value(eq_match.group(2), principal, resource, context)
            if left != right:
                return False
            continue

        return False
    return True


class CedarAuthorizer:
    """Loads policies/seating.cedar and evaluates permit/forbid authorization."""

    def __init__(self, policy_path: Path | None = None) -> None:
        self.policy_path = policy_path or POLICY_PATH
        self.raw_text = self.policy_path.read_text(encoding="utf-8")
        self.policies = _parse_cedar_policies(self.raw_text)

    def authorize(
        self,
        principal: dict,
        action: str,
        resource: dict | None = None,
        context: dict | None = None,
    ) -> AuthDecision:
        """Evaluate Cedar deny-by-default semantics (forbid overrides permit)."""
        res = resource or {}
        ctx = context or {}

        if cedarpy is not None:
            return self._authorize_cedarpy(principal, action, res, ctx)
        return self._authorize_fallback(principal, action, res, ctx)

    def _authorize_cedarpy(
        self,
        principal: dict,
        action: str,
        resource: dict,
        context: dict,
    ) -> AuthDecision:
        role = str(principal.get("role", "Guest"))
        user_id = str(principal.get("id", role.lower()))
        res_id = str(resource.get("id", "winter-shaadi-2026"))

        entities = [
            {
                "uid": {"type": "User", "id": user_id},
                "attrs": {"family_id": str(principal.get("family_id", ""))},
                "parents": [{"type": "Role", "id": role}],
            },
            {"uid": {"type": "Role", "id": role}, "attrs": {}, "parents": []},
            {
                "uid": {"type": "Event", "id": res_id},
                "attrs": {
                    "family_id": str(resource.get("family_id", "")),
                    "locked": bool(resource.get("locked", False)),
                    "rsvp_open": bool(resource.get("rsvp_open", True)),
                },
                "parents": [],
            },
        ]
        request = {
            "principal": f'User::"{user_id}"',
            "action": f'Action::"{action}"',
            "resource": f'Event::"{res_id}"',
            "context": {"emergency": bool(context.get("emergency", False))},
        }
        result = cedarpy.is_authorized(request, self.raw_text, entities)
        allowed = result.decision == cedarpy.Decision.Allow
        reasons = list(result.diagnostics.reasons or [])
        return AuthDecision(
            allowed=allowed,
            effect="permit" if allowed else "deny",
            reason=f"Cedar ({'Allow' if allowed else 'Deny'}) for role={role}, action={action}.",
            matched_policies=reasons,
            engine="cedarpy",
        )

    def _authorize_fallback(
        self,
        principal: dict,
        action: str,
        res: dict,
        ctx: dict,
    ) -> AuthDecision:
        role = principal.get("role")
        matched_permits: list[str] = []
        matched_forbids: list[str] = []

        for pol in self.policies:
            if pol.principal_role is not None and role != pol.principal_role:
                continue
            if pol.actions is not None and action not in pol.actions:
                continue
            if pol.when_clause and not _eval_clause(pol.when_clause, principal, res, ctx):
                continue

            label = f"policy#{pol.index}({pol.effect})"
            if pol.effect == "forbid":
                matched_forbids.append(label)
            else:
                matched_permits.append(label)

        if matched_forbids:
            return AuthDecision(
                allowed=False,
                effect="forbid",
                reason=f"Denied by {', '.join(matched_forbids)} for role={role}, action={action}.",
                matched_policies=matched_forbids,
                engine="fallback",
            )
        if matched_permits:
            return AuthDecision(
                allowed=True,
                effect="permit",
                reason=f"Permitted by {', '.join(matched_permits)} for role={role}, action={action}.",
                matched_policies=matched_permits,
                engine="fallback",
            )
        return AuthDecision(
            allowed=False,
            effect="deny_default",
            reason=f"No matching permit policy for role={role}, action={action}.",
            matched_policies=[],
            engine="fallback",
        )
