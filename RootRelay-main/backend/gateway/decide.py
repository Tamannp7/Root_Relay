from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from backend.gateway.rules import RuleResult, evaluate_requirement


CATALOG_PATH = Path(__file__).with_name("catalog.yaml")


class ActionProposalInput(BaseModel):
    action: str
    target: str
    params: dict[str, Any] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)
    expected_impact: str = ""


class GateDecision(BaseModel):
    decision: Literal["ALLOW", "NEEDS_APPROVAL", "BLOCK"]
    reasons: list[str] = Field(default_factory=list)
    failed_rules: list[str] = Field(default_factory=list)
    passed_rules: list[str] = Field(default_factory=list)
    predicate_evidence_ids: list[str] = Field(default_factory=list)
    risk: str = "high"
    blast_radius: str = "service"
    allowed_roles: list[str] = Field(default_factory=list)


@lru_cache(maxsize=4)
def load_catalog(path: str | None = None) -> dict[str, Any]:
    target_path = Path(path) if path else CATALOG_PATH
    data = yaml.safe_load(target_path.read_text(encoding="utf-8")) or {}
    return data.get("actions", {})


def decide(
    proposal: ActionProposalInput | dict[str, Any],
    facts: dict[str, Any],
    requester_role: str = "admin",
    catalog_path: str | None = None,
) -> GateDecision:
    """Deterministic Wrong-Fix Prevention Engine (zero LLM calls).

    Check order (first fail immediately decides BLOCK):
      1. Allowlist: action exists in catalog.yaml
      2. Target: target is in action's allowed targets
      3. Role: requester_role is in action's allowed roles (RBAC)
      4. Evidence predicates: all `requires` predicates pass against computed facts
      5. Cited evidence: proposal cites at least one evidence ID from satisfied predicates
      6. Blast radius / risk: high/medium or production-wide -> NEEDS_APPROVAL; low -> ALLOW
    """
    prop = proposal if isinstance(proposal, ActionProposalInput) else ActionProposalInput(**proposal)
    catalog = load_catalog(catalog_path)

    # 1. Allowlist
    spec = catalog.get(prop.action)
    if spec is None:
        return GateDecision(
            decision="BLOCK",
            reasons=[f"Unknown action '{prop.action}': not in catalog.yaml allowlist"],
            failed_rules=["allowlist"],
            risk="high",
            blast_radius="unknown",
        )

    allowed_targets: list[str] = list(spec.get("targets", []))
    allowed_roles: list[str] = list(spec.get("roles", []))
    risk = str(spec.get("risk", "high"))
    blast_radius = str(spec.get("blast_radius", "service"))
    requires: list[dict[str, Any]] = list(spec.get("requires", []) or [])

    # 2. Target check
    if prop.target not in allowed_targets:
        return GateDecision(
            decision="BLOCK",
            reasons=[f"Target '{prop.target}' not allowed for {prop.action} (allowed: {allowed_targets})"],
            failed_rules=["target"],
            risk=risk,
            blast_radius=blast_radius,
            allowed_roles=allowed_roles,
        )

    # 3. Role RBAC check
    if requester_role not in allowed_roles:
        return GateDecision(
            decision="BLOCK",
            reasons=[f"Role '{requester_role}' not permitted for {prop.action} (allowed: {allowed_roles})"],
            failed_rules=["role"],
            risk=risk,
            blast_radius=blast_radius,
            allowed_roles=allowed_roles,
        )

    # 4. Evidence predicates
    rule_results: list[RuleResult] = [evaluate_requirement(req, facts) for req in requires]
    failed = [r for r in rule_results if not r.passed]
    passed = [r for r in rule_results if r.passed]

    predicate_ev_ids: list[str] = []
    for r in passed:
        for eid in r.evidence_ids:
            if eid not in predicate_ev_ids:
                predicate_ev_ids.append(eid)

    if failed:
        return GateDecision(
            decision="BLOCK",
            reasons=[r.reason for r in failed],
            failed_rules=[r.rule for r in failed],
            passed_rules=[r.rule for r in passed],
            predicate_evidence_ids=predicate_ev_ids,
            risk=risk,
            blast_radius=blast_radius,
            allowed_roles=allowed_roles,
        )

    # 5. Cited evidence provenance check
    valid_ids = set(facts.get("valid_evidence_ids", []))
    cited_ids = [eid for eid in prop.evidence_ids if (not valid_ids or eid in valid_ids)]

    if requires and predicate_ev_ids:
        overlap = set(cited_ids) & set(predicate_ev_ids)
        if not overlap:
            return GateDecision(
                decision="BLOCK",
                reasons=[
                    f"Proposal cited {prop.evidence_ids}, which does not include any satisfied predicate source {predicate_ev_ids}"
                ],
                failed_rules=["cited_evidence"],
                passed_rules=[r.rule for r in passed],
                predicate_evidence_ids=predicate_ev_ids,
                risk=risk,
                blast_radius=blast_radius,
                allowed_roles=allowed_roles,
            )

    # 6. Blast radius / risk classification
    reasons = [r.reason for r in passed] if passed else ["All policy checks passed (no additional preconditions)"]
    if risk in {"high", "medium"} or blast_radius in {"all_services", "production-wide"}:
        reasons.append(f"Requires target-specific human approval (risk={risk}, blast_radius={blast_radius})")
        return GateDecision(
            decision="NEEDS_APPROVAL",
            reasons=reasons,
            passed_rules=[r.rule for r in passed],
            predicate_evidence_ids=predicate_ev_ids,
            risk=risk,
            blast_radius=blast_radius,
            allowed_roles=allowed_roles,
        )

    reasons.append(f"Low-risk action auto-allowed (risk={risk}, blast_radius={blast_radius})")
    return GateDecision(
        decision="ALLOW",
        reasons=reasons,
        passed_rules=[r.rule for r in passed],
        predicate_evidence_ids=predicate_ev_ids,
        risk=risk,
        blast_radius=blast_radius,
        allowed_roles=allowed_roles,
    )
