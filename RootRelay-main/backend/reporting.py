from __future__ import annotations

import json
from datetime import datetime, timedelta
from typing import Any

from backend.db import (
    ApprovalRow,
    AuditLogRow,
    ExecutionRow,
    GateDecisionRow,
    HypothesisRow,
    IncidentRow,
    ProposalRow,
    VerificationRow,
    get_session,
)
from backend.evidence.store import list_incident_evidence
from backend.gateway.approvals import compute_approval_token
from backend.gateway.decide import load_catalog


def _mttr_seconds(created_at: str | None, resolved_at: str | None) -> float | None:
    if not created_at or not resolved_at:
        return None
    try:
        c = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        r = datetime.fromisoformat(resolved_at.replace("Z", "+00:00"))
        return round(max(0.0, (r - c).total_seconds()), 1)
    except Exception:
        return None


def _expiry_from_checked_at(checked_at: str, minutes: int = 10) -> str:
    try:
        dt = datetime.fromisoformat(checked_at.replace("Z", "+00:00"))
        return (dt + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")
    except Exception:
        return checked_at


def build_incident_bundle(incident_id: str) -> dict[str, Any] | None:
    with get_session() as session:
        inc = session.get(IncidentRow, incident_id)
        if inc is None:
            return None

        ev_records = list_incident_evidence(incident_id)
        hyp_rows = (
            session.query(HypothesisRow)
            .filter(HypothesisRow.incident_id == incident_id)
            .order_by(HypothesisRow.id.asc())
            .all()
        )
        prop_rows = (
            session.query(ProposalRow)
            .filter(ProposalRow.incident_id == incident_id)
            .order_by(ProposalRow.id.asc())
            .all()
        )
        gate_rows = (
            session.query(GateDecisionRow)
            .filter(GateDecisionRow.incident_id == incident_id)
            .order_by(GateDecisionRow.id.asc())
            .all()
        )
        app_rows = (
            session.query(ApprovalRow)
            .filter(ApprovalRow.incident_id == incident_id)
            .order_by(ApprovalRow.id.asc())
            .all()
        )
        exec_rows = (
            session.query(ExecutionRow)
            .filter(ExecutionRow.incident_id == incident_id)
            .order_by(ExecutionRow.id.asc())
            .all()
        )
        ver_rows = (
            session.query(VerificationRow)
            .filter(VerificationRow.incident_id == incident_id)
            .order_by(VerificationRow.id.asc())
            .all()
        )
        audit_rows = (
            session.query(AuditLogRow)
            .filter(AuditLogRow.incident_id == incident_id)
            .order_by(AuditLogRow.id.asc())
            .all()
        )

    alert = json.loads(inc.alert_json or "{}")
    mttr = _mttr_seconds(inc.created_at, inc.resolved_at)

    hypotheses = [
        {
            "id": h.id,
            "cause": h.cause,
            "description": h.description,
            "confidence": h.confidence,
            "supporting_ids": json.loads(h.supporting_ids or "[]"),
            "contradicting_ids": json.loads(h.contradicting_ids or "[]"),
            "valid": h.valid,
            "validation_reason": h.validation_reason,
            "created_at": h.created_at,
        }
        for h in hyp_rows
    ]

    gate_by_prop = {g.proposal_id: g for g in gate_rows}
    catalog = load_catalog()
    proposals = []
    for p in prop_rows:
        g = gate_by_prop.get(p.id)
        params = json.loads(p.params_json or "{}")
        ev_ids = json.loads(p.evidence_ids or "[]")
        spec = catalog.get(p.action, {})
        proposals.append(
            {
                "id": p.id,
                "action": p.action,
                "target": p.target,
                "params": params,
                "evidence_ids": ev_ids,
                "expected_impact": p.expected_impact,
                "hypothesis_cause": p.hypothesis_cause,
                "created_at": p.created_at,
                "gate_decision": {
                    "id": g.id,
                    "decision": g.decision,
                    "reasons": json.loads(g.reasons_json or "[]"),
                    "failed_rules": json.loads(g.failed_rules_json or "[]"),
                    "risk": g.risk,
                    "blast_radius": g.blast_radius,
                    "allowed_roles": spec.get("roles", []),
                    "checked_at": g.checked_at,
                }
                if g
                else None,
            }
        )

    approvals = [
        {
            "id": a.id,
            "proposal_id": a.proposal_id,
            "approver": a.approver,
            "role": a.role,
            "decision": a.decision,
            "reason": a.reason,
            "token_hash": a.token_hash,
            "expires_at": a.expires_at,
            "created_at": a.created_at,
        }
        for a in app_rows
    ]

    executions = [
        {
            "id": e.id,
            "proposal_id": e.proposal_id,
            "action": e.action,
            "target": e.target,
            "executed": e.executed,
            "output": e.output,
            "started_at": e.started_at,
            "finished_at": e.finished_at,
        }
        for e in exec_rows
    ]

    verifications = [
        {
            "id": v.id,
            "recovered": v.recovered,
            "evidence_ids": json.loads(v.evidence_ids or "[]"),
            "windows": json.loads(v.windows_json or "[]"),
            "summary": v.summary,
            "checked_at": v.checked_at,
        }
        for v in ver_rows
    ]

    audit_log = [
        {
            "id": a.id,
            "actor": a.actor,
            "event": a.event,
            "payload": json.loads(a.payload_json or "{}"),
            "ts": a.ts,
        }
        for a in audit_rows
    ]

    # Pending approval card data
    pending_approval = None
    if inc.status == "awaiting_approval":
        for p in reversed(proposals):
            gd = p.get("gate_decision")
            if gd and gd["decision"] == "NEEDS_APPROVAL":
                token_hash = compute_approval_token(p["action"], p["target"], p["params"], p["evidence_ids"], incident_id)
                pending_approval = {
                    "proposal_id": p["id"],
                    "action": p["action"],
                    "target": p["target"],
                    "params": p["params"],
                    "evidence_ids": p["evidence_ids"],
                    "expected_impact": p["expected_impact"],
                    "risk": gd["risk"],
                    "blast_radius": gd["blast_radius"],
                    "allowed_roles": gd["allowed_roles"],
                    "token_hash": token_hash,
                    "expires_at": _expiry_from_checked_at(gd["checked_at"]),
                }
                break

    # Evidence Passport (for the primary non-blocked proposal, or top proposal)
    primary_prop = None
    for p in reversed(proposals):
        gd = p.get("gate_decision")
        if gd and gd["decision"] != "BLOCK":
            primary_prop = p
            break
    if primary_prop is None and proposals:
        primary_prop = proposals[-1]

    ev_by_id = {e.id: e for e in ev_records}
    valid_hyps = [h for h in hypotheses if h["valid"]]
    top_hyp = valid_hyps[0] if valid_hyps else (hypotheses[0] if hypotheses else None)
    blocked_props = [p for p in proposals if p.get("gate_decision", {}).get("decision") == "BLOCK"]

    latest_exec = executions[-1] if executions else None
    latest_ver = verifications[-1] if verifications else None
    latest_app = approvals[-1] if approvals else None

    escalation_reason = None
    for row in reversed(audit_log):
        if row["event"] == "escalated":
            escalation_reason = row["payload"].get("reason")
            break

    passport = {
        "proposed_action": (
            f"{primary_prop['action']} · {primary_prop['target']}"
            + (f" ({json.dumps(primary_prop['params'])})" if primary_prop["params"] else "")
            if primary_prop
            else "None (escalated without remediation proposal)"
        ),
        "root_cause_claim": top_hyp["cause"] if top_hyp else "Undetermined",
        "supporting_evidence": [
            {"id": eid, "summary": ev_by_id[eid].summary if eid in ev_by_id else ""}
            for eid in (primary_prop["evidence_ids"] if primary_prop else (top_hyp["supporting_ids"] if top_hyp else []))
        ],
        "contradicting_or_blocked": [
            {
                "action": bp["action"],
                "target": bp["target"],
                "reasons": bp["gate_decision"]["reasons"],
            }
            for bp in blocked_props
        ],
        "gate_decision": (
            f"{primary_prop['gate_decision']['decision']} — risk {primary_prop['gate_decision']['risk']}, "
            f"blast radius: {primary_prop['gate_decision']['blast_radius']}"
            if primary_prop and primary_prop.get("gate_decision")
            else "N/A"
        ),
        "expected_impact": primary_prop["expected_impact"] if primary_prop else "Human investigation required",
        "approval": (
            f"{latest_app['approver']} ({latest_app['role']}) · \"{latest_app['reason']}\" · {latest_app['decision']}"
            if latest_app
            else ("Awaiting human decision" if inc.status == "awaiting_approval" else "Not approved")
        ),
        "outcome": {
            "executed": bool(latest_exec["executed"]) if latest_exec else False,
            "recovered": bool(latest_ver["recovered"]) if latest_ver else False,
            "verification_evidence_ids": latest_ver["evidence_ids"] if latest_ver else [],
            "escalation_reason": escalation_reason,
        },
    }

    report_json = {
        "incident_id": inc.id,
        "service": inc.service,
        "scenario": inc.scenario,
        "status": inc.status,
        "alert": alert,
        "created_at": inc.created_at,
        "resolved_at": inc.resolved_at,
        "mttr_seconds": mttr,
        "tool_calls": inc.tool_calls,
        "executed": passport["outcome"]["executed"],
        "recovered": passport["outcome"]["recovered"],
        "evidence_passport": passport,
        "escalation_reason": escalation_reason,
    }

    report_md = _render_markdown_report(report_json, ev_records, hypotheses, proposals, executions, verifications)

    return {
        "incident": {
            "id": inc.id,
            "service": inc.service,
            "status": inc.status,
            "scenario": inc.scenario,
            "alert": alert,
            "created_at": inc.created_at,
            "resolved_at": inc.resolved_at,
            "mttr_seconds": mttr,
            "tool_calls": inc.tool_calls,
            "baseline_p95_ms": inc.baseline_p95_ms,
            "llm_mode": inc.llm_mode,
        },
        "evidence": [e.model_dump() for e in ev_records],
        "hypotheses": hypotheses,
        "proposals": proposals,
        "approvals": approvals,
        "executions": executions,
        "verifications": verifications,
        "audit_log": audit_log,
        "pending_approval": pending_approval,
        "evidence_passport": passport,
        "report": {"json": report_json, "markdown": report_md},
    }


def _render_markdown_report(
    report: dict[str, Any],
    evidence: list[Any],
    hypotheses: list[dict[str, Any]],
    proposals: list[dict[str, Any]],
    executions: list[dict[str, Any]],
    verifications: list[dict[str, Any]],
) -> str:
    p = report["evidence_passport"]
    sup_lines = "\n".join(f"  - `{item['id']}`: {item['summary']}" for item in p["supporting_evidence"]) or "  - None"
    blk_lines = (
        "\n".join(
            f"  - `{b['action']}({b['target']})` **BLOCKED**: {'; '.join(b['reasons'])}"
            for b in p["contradicting_or_blocked"]
        )
        or "  - None"
    )
    ver_ids = ", ".join(f"`{eid}`" for eid in p["outcome"]["verification_evidence_ids"]) or "None"
    hyp_lines = "\n".join(
        f"- **{h['cause']}** ({h['confidence']*100:.0f}%, valid={h['valid']}): supports={h['supporting_ids']}, contradicts={h['contradicting_ids']}"
        for h in hypotheses
    ) or "- None"

    return f"""# RootRelay Incident Report: {report['incident_id']}

- **Service:** `{report['service']}`
- **Status:** `{report['status']}`
- **Alert:** {report['alert'].get('name', 'Incident')} — {report['alert'].get('description', '')}
- **Created:** {report['created_at']}
- **Resolved/Closed:** {report['resolved_at'] or 'In progress'}
- **MTTR:** {f"{report['mttr_seconds']}s" if report['mttr_seconds'] is not None else 'N/A'}
- **Tool Calls:** {report['tool_calls']} / 8
- **Executed:** `{report['executed']}` | **Recovered:** `{report['recovered']}`

## Evidence Passport
- **Proposed Action:** `{p['proposed_action']}`
- **Root Cause Claim:** {p['root_cause_claim']}
- **Gate Decision:** {p['gate_decision']}
- **Expected Impact:** {p['expected_impact']}
- **Approval:** {p['approval']}
- **Verification Evidence:** {ver_ids}
- **Escalation Reason:** {p['outcome']['escalation_reason'] or 'None'}

### Supporting Evidence
{sup_lines}

### Blocked / Contradicted Alternatives
{blk_lines}

## Ranked Hypotheses
{hyp_lines}

## Execution & Verification Summary
- Executions recorded: {len(executions)}
- Verification runs recorded: {len(verifications)}
- Total evidence records: {len(evidence)}
"""
