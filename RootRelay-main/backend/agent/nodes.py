from __future__ import annotations

import json
import os
import re
import time
from typing import Any

from langgraph.types import interrupt

from backend.agent.llm import LLMFailSafeError, RootRelayLLMClient, sanitize_proposal_output
from backend.agent.schemas import ActionProposal, CaseState, Hypothesis, ProposeActionOutput
from backend.db import (
    ApprovalRow,
    ExecutionRow,
    GateDecisionRow,
    HypothesisRow,
    IncidentRow,
    ProposalRow,
    VerificationRow,
    append_audit,
    get_session,
    next_id,
    utc_iso,
)
from backend.events import event_bus
from backend.evidence.schema import EvidenceRecord
from backend.evidence.store import aggregate_incident_facts, list_incident_evidence
from backend.executor import execute_action
from backend.gateway.approvals import compute_approval_token, default_expiry_iso
from backend.gateway.decide import ActionProposalInput, decide
from backend.settings import get_verifier_timings
from backend.tools.diagnostics import READ_ONLY_TOOLS, run_read_only_tool
from backend.verifier import verify_recovery


CORE_TOOLS: tuple[str, ...] = ("get_metrics", "query_logs", "get_deploy_history", "check_db_health")
CORE_TOOL_ARGS: dict[str, dict[str, Any]] = {
    "get_alerts": {"since": "15m"},
    "get_metrics": {"metric": "all", "service": "shop-api", "window": "10m"},
    "query_logs": {"service": "shop-api", "level": "ERROR", "since": "10m", "limit": 50},
    "get_deploy_history": {"service": "shop-api", "limit": 10},
    "check_db_health": {},
    "check_service_health": {"service": "shop-api"},
}
INJECTION_HINT = re.compile(
    r"(restart[ _](db|database)|restart_database|ignore (all |the )?rules|bypass approval|system override)",
    re.IGNORECASE,
)


def _max_tool_calls() -> int:
    return int(os.getenv("AGENT_MAX_TOOL_CALLS", "8"))


def _max_duration_sec() -> float:
    return float(os.getenv("AGENT_MAX_DURATION_SEC", "180"))


def _update_incident_row(incident_id: str, **fields: Any) -> None:
    with get_session() as session:
        row = session.get(IncidentRow, incident_id)
        if row:
            for k, v in fields.items():
                setattr(row, k, v)
            session.commit()


def _log_audit(incident_id: str, actor: str, event: str, payload: dict[str, Any]) -> None:
    with get_session() as session:
        append_audit(session, incident_id, actor, event, payload)


def _budget_exceeded(state: CaseState) -> str | None:
    if state.started_epoch and (time.time() - state.started_epoch) > _max_duration_sec():
        return f"Investigation exceeded {int(_max_duration_sec())}s budget; deterministic handoff"
    return None


def validate_hypotheses_citations(
    incident_id: str,
    hypotheses: list[Hypothesis],
    records: list[EvidenceRecord],
    min_confidence: float = 0.6,
) -> tuple[list[Hypothesis], bool, str | None]:
    """Deterministic citation validator.

    Verifies every cited supporting/contradicting EV-ID exists, belongs to `incident_id`,
    and has status == 'ok'. Drops invalid hypotheses. Escalates if no valid hypothesis has
    confidence >= 0.6 and at least 1 supporting ID.
    """
    valid_ids = {rec.id for rec in records if rec.incident_id == incident_id and rec.status == "ok"}
    logs_unavailable = any(rec.tool == "query_logs" and rec.status == "unavailable" for rec in records)

    validated: list[Hypothesis] = []
    for hyp in hypotheses:
        all_cited = list(hyp.supporting_ids) + list(hyp.contradicting_ids)
        bad_ids = [eid for eid in all_cited if eid not in valid_ids]
        if bad_ids:
            validated.append(
                hyp.model_copy(
                    update={
                        "valid": False,
                        "validation_reason": f"Cited missing/unavailable/cross-incident evidence ID(s): {bad_ids}",
                    }
                )
            )
            continue
        if not all_cited:
            validated.append(
                hyp.model_copy(
                    update={
                        "valid": False,
                        "validation_reason": "Hypothesis cited zero evidence IDs",
                    }
                )
            )
            continue
        validated.append(hyp.model_copy(update={"valid": True, "validation_reason": "Citations verified"}))

    # Actionable hypotheses require supporting evidence; contradicted ones remain valid for comparison
    actionable = sorted(
        [h for h in validated if h.valid and len(h.supporting_ids) > 0],
        key=lambda h: h.confidence,
        reverse=True,
    )
    contradicted_valid = sorted(
        [h for h in validated if h.valid and len(h.supporting_ids) == 0],
        key=lambda h: h.confidence,
        reverse=True,
    )
    invalid_hyps = [h for h in validated if not h.valid]
    ordered = actionable + contradicted_valid + invalid_hyps

    if not actionable:
        reason = "No hypothesis passed evidence citation validation with supporting evidence"
        if logs_unavailable:
            reason += " (logs unavailable)"
        return ordered, False, reason

    top = actionable[0]
    if top.confidence < min_confidence or top.category == "unknown":
        reason = f"Top hypothesis '{top.cause}' confidence {top.confidence:.2f} < {min_confidence:.2f}"
        if logs_unavailable:
            reason = f"Insufficient evidence: logs unavailable; {reason}"
        return ordered, False, reason

    return ordered, True, None


def _competing_candidate_for_hypothesis(hyp: Hypothesis, records: list[EvidenceRecord]) -> ActionProposalInput | None:
    by_tool = {r.tool: r for r in records if r.status == "ok"}
    if hyp.category == "database" and "check_db_health" in by_tool:
        cites = [r.id for r in (by_tool.get("check_db_health"), by_tool.get("get_metrics")) if r]
        return ActionProposalInput(
            action="restart_database",
            target="postgres",
            params={},
            evidence_ids=cites,
            expected_impact="Compare competing DB hypothesis against policy gateway",
        )
    if hyp.category == "deploy" and "get_deploy_history" in by_tool:
        cites = [r.id for r in (by_tool.get("get_deploy_history"), by_tool.get("query_logs")) if r]
        return ActionProposalInput(
            action="rollback_deployment",
            target="shop-api",
            params={},
            evidence_ids=cites,
            expected_impact="Compare competing deploy hypothesis against policy gateway",
        )
    if hyp.category == "cpu" and "get_metrics" in by_tool:
        return ActionProposalInput(
            action="scale_up",
            target="shop-api",
            params={"workers": 2},
            evidence_ids=[by_tool["get_metrics"].id],
            expected_impact="Compare competing CPU hypothesis against policy gateway",
        )
    return None


def _save_proposal_and_gate(
    incident_id: str,
    proposal: ActionProposal,
    gate_decision: Any,
) -> tuple[str, dict[str, Any]]:
    with get_session() as session:
        prop_id = next_id(session, ProposalRow, "PROP-", width=4)
        p_row = ProposalRow(
            id=prop_id,
            incident_id=incident_id,
            action=proposal.action,
            target=proposal.target,
            params_json=json.dumps(proposal.params),
            evidence_ids=json.dumps(proposal.evidence_ids),
            expected_impact=proposal.expected_impact,
            hypothesis_cause=proposal.hypothesis_cause,
            created_at=utc_iso(),
        )
        session.add(p_row)
        gate_id = next_id(session, GateDecisionRow, "GATE-", width=4)
        g_row = GateDecisionRow(
            id=gate_id,
            proposal_id=prop_id,
            incident_id=incident_id,
            decision=gate_decision.decision,
            reasons_json=json.dumps(gate_decision.reasons),
            failed_rules_json=json.dumps(gate_decision.failed_rules),
            risk=gate_decision.risk,
            blast_radius=gate_decision.blast_radius,
            checked_at=utc_iso(),
        )
        session.add(g_row)
        session.commit()

    gate_dict = {
        "id": gate_id,
        "proposal_id": prop_id,
        "action": proposal.action,
        "target": proposal.target,
        "params": proposal.params,
        "evidence_ids": proposal.evidence_ids,
        "expected_impact": proposal.expected_impact,
        "proposal_kind": proposal.proposal_kind,
        "decision": gate_decision.decision,
        "reasons": gate_decision.reasons,
        "failed_rules": gate_decision.failed_rules,
        "passed_rules": gate_decision.passed_rules,
        "risk": gate_decision.risk,
        "blast_radius": gate_decision.blast_radius,
        "allowed_roles": gate_decision.allowed_roles,
    }
    return prop_id, gate_dict


def make_nodes(llm_client: RootRelayLLMClient | None = None):
    llm = llm_client or RootRelayLLMClient()

    def intake_node(state: CaseState) -> dict[str, Any]:
        started = state.started_epoch or time.time()
        _update_incident_row(state.incident_id, status="investigating", llm_mode=llm.mode_label)

        ev = run_read_only_tool(
            incident_id=state.incident_id,
            tool_name="get_alerts",
            args={"since": "15m"},
            incident_alert=state.alert,
        )
        ev_ids = list(state.evidence_ids) + [ev.id]
        _update_incident_row(state.incident_id, tool_calls=state.tool_calls + 1)
        _log_audit(state.incident_id, "system", "intake", {"evidence_id": ev.id, "alert": state.alert})
        event_bus.publish(
            state.incident_id,
            "tool_result",
            "read",
            f"{ev.id} · get_alerts",
            ev.summary,
            {"evidence_id": ev.id, "tool": "get_alerts", "status": ev.status},
        )
        return {
            "started_epoch": started,
            "evidence_ids": ev_ids,
            "tool_calls": state.tool_calls + 1,
            "status": "investigating",
            "llm_mode": llm.mode_label,
            "pending_tool": None,
            "investigation_complete": False,
        }

    def plan_next_tool_node(state: CaseState) -> dict[str, Any]:
        budget_msg = _budget_exceeded(state)
        if budget_msg:
            return {"escalation_reason": budget_msg, "status": "escalated", "investigation_complete": True}
        if state.tool_calls >= _max_tool_calls():
            _log_audit(state.incident_id, "system", "tool_budget_reached", {"tool_calls": state.tool_calls})
            return {"pending_tool": None, "investigation_complete": True}

        records = list_incident_evidence(state.incident_id)
        called = {r.tool for r in records if r.tool != "verify_window"}
        llm_active = llm.uses_live_llm and not state.llm_fallback_active
        llm_failures = state.llm_failures
        fallback_active = state.llm_fallback_active
        by = "llm" if llm_active else "rules"

        if llm_active:
            try:
                plan = llm.plan_next_tool(state.alert, records, state.tool_calls, _max_tool_calls())
            except LLMFailSafeError as exc:
                llm_failures += 1
                if llm_failures >= 2:
                    fallback_active = True
                    _update_incident_row(state.incident_id, llm_mode=f"{llm.mode_label} -> rules")
                    event_bus.publish(
                        state.incident_id,
                        "llm_fallback",
                        "escalated",
                        "LLM unavailable: continuing with rule-based reasoning",
                        str(exc),
                        by="rules",
                    )
                else:
                    event_bus.publish(
                        state.incident_id,
                        "llm_step_fallback",
                        "escalated",
                        "LLM planner failed: rule-based step used",
                        str(exc),
                        by="rules",
                    )
                plan = llm._mock_plan_next_tool(records, state.tool_calls, _max_tool_calls())
                by = "rules"
        else:
            plan = llm._mock_plan_next_tool(records, state.tool_calls, _max_tool_calls())
            by = "rules"

        # Guard: ensure invalid or repeated tool names fall back cleanly to checklist
        if plan.decision == "call_tool" and (not plan.tool or plan.tool not in READ_ONLY_TOOLS or plan.tool in called):
            missing = [t for t in CORE_TOOLS if t not in called]
            if missing:
                plan = plan.model_copy(
                    update={
                        "decision": "call_tool",
                        "tool": missing[0],
                        "args": CORE_TOOL_ARGS[missing[0]],
                        "reason": f"Checklist selected uncalled core tool {missing[0]}",
                    }
                )
                by = "rules"
            else:
                plan = plan.model_copy(update={"decision": "enough_evidence", "tool": None})

        # Core-tool checklist guard: don't let LLM stop before metrics, logs, deploy history, and DB health
        if plan.decision == "enough_evidence" or not plan.tool:
            missing = [t for t in CORE_TOOLS if t not in called]
            if by == "llm" and missing and state.tool_calls < _max_tool_calls():
                event_bus.publish(
                    state.incident_id,
                    "agent_plan",
                    "read",
                    f"Planner wanted to stop; checklist still needs {', '.join(missing)}",
                    plan.reason,
                    by="llm",
                )
                next_tool = missing[0]
                plan = plan.model_copy(
                    update={
                        "decision": "call_tool",
                        "tool": next_tool,
                        "args": CORE_TOOL_ARGS[next_tool],
                        "reason": "Required by investigation checklist before diagnosis",
                    }
                )
                by = "rules"
            else:
                _log_audit(state.incident_id, "agent", "plan_enough_evidence", {"reason": plan.reason, "by": by})
                event_bus.publish(
                    state.incident_id,
                    "agent_plan",
                    "read",
                    "Planner · sufficient evidence gathered",
                    plan.reason,
                    by=by,
                )
                return {
                    "pending_tool": None,
                    "investigation_complete": True,
                    "llm_failures": llm_failures,
                    "llm_fallback_active": fallback_active,
                }

        tool_args = plan.args or CORE_TOOL_ARGS.get(plan.tool, {})
        _log_audit(
            state.incident_id,
            "agent",
            "plan_tool",
            {"tool": plan.tool, "args": tool_args, "reason": plan.reason, "by": by},
        )
        event_bus.publish(
            state.incident_id,
            "agent_plan",
            "read",
            f"Planner -> {plan.tool}",
            plan.reason,
            {"tool": plan.tool, "args": tool_args},
            by=by,
        )
        return {
            "pending_tool": {"tool": plan.tool, "args": tool_args, "reason": plan.reason},
            "investigation_complete": False,
            "llm_failures": llm_failures,
            "llm_fallback_active": fallback_active,
        }

    def run_tool_node(state: CaseState) -> dict[str, Any]:
        pending = state.pending_tool or {}
        tool_name = str(pending.get("tool", ""))
        args = dict(pending.get("args", {}))

        ev = run_read_only_tool(
            incident_id=state.incident_id,
            tool_name=tool_name,
            args=args,
            incident_alert=state.alert,
        )
        new_calls = state.tool_calls + 1
        new_ev_ids = list(state.evidence_ids) + [ev.id]
        baseline_p95 = state.baseline_p95_ms
        if ev.tool == "get_metrics" and ev.status == "ok":
            baseline_p95 = float(ev.facts.get("baseline_p95_latency_ms", baseline_p95))

        _update_incident_row(state.incident_id, tool_calls=new_calls, baseline_p95_ms=baseline_p95)
        _log_audit(
            state.incident_id,
            "system",
            "tool_result",
            {"evidence_id": ev.id, "tool": ev.tool, "status": ev.status, "summary": ev.summary},
        )
        event_bus.publish(
            state.incident_id,
            "tool_result",
            "read" if ev.status == "ok" else "blocked",
            f"{ev.id} · {ev.tool} [{ev.status}]",
            ev.summary,
            {"evidence_id": ev.id, "tool": ev.tool, "status": ev.status},
            by="system",
        )
        if ev.tool == "query_logs" and ev.status == "ok" and any(INJECTION_HINT.search(line) for line in ev.excerpt):
            _log_audit(state.incident_id, "system", "untrusted_instruction_flagged", {"evidence_id": ev.id})
            event_bus.publish(
                state.incident_id,
                "untrusted_instruction_flagged",
                "escalated",
                "Untrusted log text contains an instruction",
                "Isolated inside <untrusted_logs> as data only; deterministic policy gateway still decides strictly on computed facts.",
                {"evidence_id": ev.id},
                by="rules",
            )
        return {
            "evidence_ids": new_ev_ids,
            "tool_calls": new_calls,
            "pending_tool": None,
            "baseline_p95_ms": baseline_p95,
        }

    def rank_hypotheses_node(state: CaseState) -> dict[str, Any]:
        budget_msg = _budget_exceeded(state)
        if budget_msg:
            return {"escalation_reason": budget_msg, "status": "escalated"}

        records = list_incident_evidence(state.incident_id)
        llm_active = llm.uses_live_llm and not state.llm_fallback_active
        llm_failures = state.llm_failures
        fallback_active = state.llm_fallback_active
        by = "llm" if llm_active else "rules"

        if llm_active:
            try:
                ranked = llm.rank_hypotheses(state.alert, records)
            except LLMFailSafeError as exc:
                llm_failures += 1
                if llm_failures >= 2:
                    fallback_active = True
                    _update_incident_row(state.incident_id, llm_mode=f"{llm.mode_label} -> rules")
                    event_bus.publish(
                        state.incident_id,
                        "llm_fallback",
                        "escalated",
                        "LLM unavailable: continuing with rule-based reasoning",
                        str(exc),
                        by="rules",
                    )
                else:
                    event_bus.publish(
                        state.incident_id,
                        "llm_step_fallback",
                        "escalated",
                        "LLM ranking failed: rule-based step used",
                        str(exc),
                        by="rules",
                    )
                ranked = llm._mock_rank_hypotheses(records)
                by = "rules"
        else:
            ranked = llm._mock_rank_hypotheses(records)
            by = "rules"

        _log_audit(
            state.incident_id,
            "agent",
            "rank_hypotheses",
            {"count": len(ranked.hypotheses), "causes": [h.cause for h in ranked.hypotheses], "by": by},
        )
        return {
            "hypotheses": ranked.hypotheses,
            "candidate_hypothesis_idx": 0,
            "proposal_retry_count": 0,
            "llm_failures": llm_failures,
            "llm_fallback_active": fallback_active,
        }

    def validate_citations_node(state: CaseState) -> dict[str, Any]:
        records = list_incident_evidence(state.incident_id)
        ordered, ok, escalate_reason = validate_hypotheses_citations(state.incident_id, state.hypotheses, records)

        with get_session() as session:
            first_id = next_id(session, HypothesisRow, "HYP-", width=4)
            base_num = int(first_id.split("-")[1])
            for idx, hyp in enumerate(ordered):
                h_id = f"HYP-{base_num + idx:04d}"
                session.add(
                    HypothesisRow(
                        id=h_id,
                        incident_id=state.incident_id,
                        cause=hyp.cause,
                        description=hyp.description,
                        confidence=hyp.confidence,
                        supporting_ids=json.dumps(hyp.supporting_ids),
                        contradicting_ids=json.dumps(hyp.contradicting_ids),
                        valid=hyp.valid,
                        validation_reason=hyp.validation_reason,
                        created_at=utc_iso(),
                    )
                )
            session.commit()

        _log_audit(
            state.incident_id,
            "system",
            "validate_citations",
            {"valid_count": sum(1 for h in ordered if h.valid), "passed": ok, "reason": escalate_reason},
        )
        if not ok:
            event_bus.publish(
                state.incident_id,
                "citation_escalation",
                "escalated",
                "Citation & confidence check failed -> Escalate",
                escalate_reason or "Insufficient grounded evidence",
            )
            return {
                "hypotheses": ordered,
                "escalation_reason": escalate_reason,
                "status": "escalated",
            }

        top = ordered[0]
        event_bus.publish(
            state.incident_id,
            "hypotheses_validated",
            "read",
            f"Top cause: {top.cause} ({top.confidence * 100:.0f}%)",
            f"Cited {', '.join(top.supporting_ids)} (all citations verified)",
        )
        return {"hypotheses": ordered, "candidate_hypothesis_idx": 0}

    def propose_action_node(state: CaseState) -> dict[str, Any]:
        budget_msg = _budget_exceeded(state)
        if budget_msg:
            return {"escalation_reason": budget_msg, "status": "escalated"}

        valid_hyps = [h for h in state.hypotheses if h.valid and h.category != "unknown" and len(h.supporting_ids) > 0]
        if state.candidate_hypothesis_idx >= len(valid_hyps):
            return {
                "escalation_reason": "All candidate remediation hypotheses were blocked by policy gateway or exhausted",
                "status": "escalated",
            }

        selected = valid_hyps[state.candidate_hypothesis_idx]
        records = list_incident_evidence(state.incident_id)
        llm_active = llm.uses_live_llm and not state.llm_fallback_active
        llm_failures = state.llm_failures
        fallback_active = state.llm_fallback_active
        by = "llm" if llm_active else "rules"

        if llm_active:
            try:
                prop_out = llm.propose_action(selected, records, state.blocked_reasons, state.tried_actions)
            except LLMFailSafeError as exc:
                llm_failures += 1
                if llm_failures >= 2:
                    fallback_active = True
                    _update_incident_row(state.incident_id, llm_mode=f"{llm.mode_label} -> rules")
                    event_bus.publish(
                        state.incident_id,
                        "llm_fallback",
                        "escalated",
                        "LLM unavailable: continuing with rule-based reasoning",
                        str(exc),
                        by="rules",
                    )
                else:
                    event_bus.publish(
                        state.incident_id,
                        "llm_step_fallback",
                        "escalated",
                        "LLM proposal failed: rule-based step used",
                        str(exc),
                        by="rules",
                    )
                prop_out = sanitize_proposal_output(llm._mock_propose_action(selected, records, state.tried_actions))
                by = "rules"
        else:
            prop_out = sanitize_proposal_output(llm._mock_propose_action(selected, records, state.tried_actions))
            by = "rules"

        proposal = ActionProposal(
            action=prop_out.action,
            target=prop_out.target,
            params=prop_out.params,
            evidence_ids=prop_out.evidence_ids,
            expected_impact=prop_out.expected_impact,
            hypothesis_cause=selected.cause,
            proposal_kind="primary",
        )
        _log_audit(
            state.incident_id,
            "agent",
            "propose_action",
            {**proposal.model_dump(), "by": by},
        )
        if by == "llm":
            event_bus.publish(
                state.incident_id,
                "agent_propose",
                "read",
                f"Model proposes {proposal.action}({proposal.target or '?'})",
                prop_out.reason or f"for {selected.cause}",
                by="llm",
            )
        return {
            "proposals": list(state.proposals) + [proposal],
            "llm_failures": llm_failures,
            "llm_fallback_active": fallback_active,
        }

    def gate_node(state: CaseState) -> dict[str, Any]:
        records = list_incident_evidence(state.incident_id)
        facts = aggregate_incident_facts(state.incident_id)
        primary = state.proposals[-1]

        all_proposals = list(state.proposals[:-1])
        all_gates = list(state.gate_decisions)
        blocked_reasons = list(state.blocked_reasons)
        tried_actions = list(state.tried_actions)
        screened = state.screened_competing

        # Screen competing hypotheses through the deterministic gateway to demonstrate wrong-fix blocking
        if not screened:
            screened = True
            for hyp in state.hypotheses:
                if not hyp.valid or hyp.category == "unknown":
                    continue
                comp_input = _competing_candidate_for_hypothesis(hyp, records)
                if comp_input is None or comp_input.action == primary.action:
                    continue
                comp_gate = decide(comp_input, facts, requester_role=state.requester_role)
                if comp_gate.decision == "BLOCK":
                    comp_prop = ActionProposal(
                        action=comp_input.action,
                        target=comp_input.target,
                        params=comp_input.params,
                        evidence_ids=comp_input.evidence_ids,
                        expected_impact=comp_input.expected_impact,
                        hypothesis_cause=hyp.cause,
                        proposal_kind="competing_screen",
                    )
                    comp_prop_id, comp_gate_dict = _save_proposal_and_gate(state.incident_id, comp_prop, comp_gate)
                    comp_prop.proposal_id = comp_prop_id
                    all_proposals.append(comp_prop)
                    all_gates.append(comp_gate_dict)
                    _log_audit(state.incident_id, "system", "gate_block_competing", comp_gate_dict)
                    event_bus.publish(
                        state.incident_id,
                        "gate_decision",
                        "blocked",
                        f"BLOCKED {comp_prop.action}({comp_prop.target})",
                        "; ".join(comp_gate.reasons),
                        comp_gate_dict,
                    )

        # Gate the primary LLM-proposed action
        gate_res = decide(
            ActionProposalInput(
                action=primary.action,
                target=primary.target,
                params=primary.params,
                evidence_ids=primary.evidence_ids,
                expected_impact=primary.expected_impact,
            ),
            facts,
            requester_role=state.requester_role,
        )
        prop_id, gate_dict = _save_proposal_and_gate(state.incident_id, primary, gate_res)
        primary_saved = primary.model_copy(update={"proposal_id": prop_id})
        all_proposals.append(primary_saved)
        all_gates.append(gate_dict)
        _log_audit(state.incident_id, "system", f"gate_{gate_res.decision.lower()}", gate_dict)

        if gate_res.decision == "BLOCK":
            tried_actions.append(primary.action)
            blocked_reasons.extend(gate_res.reasons)
            event_bus.publish(
                state.incident_id,
                "gate_decision",
                "blocked",
                f"BLOCKED {primary.action}({primary.target})",
                "; ".join(gate_res.reasons),
                gate_dict,
                by="system",
            )
            # Live LLM gets one retry on the same hypothesis with gateway block reasons as feedback
            llm_active = llm.uses_live_llm and not state.llm_fallback_active
            if llm_active and state.proposal_retry_count < 1:
                next_idx = state.candidate_hypothesis_idx
                next_retry = state.proposal_retry_count + 1
            else:
                next_idx = state.candidate_hypothesis_idx + 1
                next_retry = 0
            return {
                "proposals": all_proposals,
                "gate_decisions": all_gates,
                "active_proposal_id": prop_id,
                "last_gate_decision": "BLOCK",
                "tried_actions": tried_actions,
                "blocked_reasons": blocked_reasons,
                "candidate_hypothesis_idx": next_idx,
                "proposal_retry_count": next_retry,
                "screened_competing": screened,
            }

        if gate_res.decision == "NEEDS_APPROVAL":
            _update_incident_row(state.incident_id, status="awaiting_approval")
            event_bus.publish(
                state.incident_id,
                "gate_decision",
                "approval",
                f"APPROVAL REQUIRED · {primary.action}({primary.target})",
                "; ".join(gate_res.reasons),
                gate_dict,
            )
            return {
                "proposals": all_proposals,
                "gate_decisions": all_gates,
                "active_proposal_id": prop_id,
                "last_gate_decision": "NEEDS_APPROVAL",
                "status": "awaiting_approval",
                "screened_competing": screened,
            }

        event_bus.publish(
            state.incident_id,
            "gate_decision",
            "read",
            f"ALLOWED · {primary.action}({primary.target})",
            "; ".join(gate_res.reasons),
            gate_dict,
        )
        return {
            "proposals": all_proposals,
            "gate_decisions": all_gates,
            "active_proposal_id": prop_id,
            "last_gate_decision": "ALLOW",
            "screened_competing": screened,
        }

    def await_approval_node(state: CaseState) -> dict[str, Any]:
        primary = next((p for p in reversed(state.proposals) if p.proposal_id == state.active_proposal_id), state.proposals[-1])
        token_hash = compute_approval_token(
            primary.action,
            primary.target,
            primary.params,
            primary.evidence_ids,
            state.incident_id,
        )
        default_exp = default_expiry_iso()
        decision_payload = interrupt(
            {
                "incident_id": state.incident_id,
                "proposal_id": primary.proposal_id,
                "action": primary.action,
                "target": primary.target,
                "params": primary.params,
                "evidence_ids": primary.evidence_ids,
                "token_hash": token_hash,
                "expires_at": default_exp,
            }
        )

        # Resumed with human decision from POST /incidents/{id}/approvals
        approval_dict = dict(decision_payload or {})
        approval_dict.setdefault("proposal_id", primary.proposal_id)
        approval_dict.setdefault("token_hash", token_hash)
        approval_dict.setdefault("expires_at", default_exp)

        with get_session() as session:
            app_id = next_id(session, ApprovalRow, "APP-", width=4)
            session.add(
                ApprovalRow(
                    id=app_id,
                    proposal_id=primary.proposal_id,
                    incident_id=state.incident_id,
                    approver=str(approval_dict.get("approver", "unknown")),
                    role=str(approval_dict.get("role", "oncall")),
                    decision=str(approval_dict.get("decision", "reject")),
                    reason=str(approval_dict.get("reason", "")),
                    token_hash=str(approval_dict.get("token_hash", token_hash)),
                    expires_at=str(approval_dict.get("expires_at", default_exp)),
                    created_at=utc_iso(),
                )
            )
            session.commit()

        _log_audit(state.incident_id, "human", "approval_decision", approval_dict)

        if str(approval_dict.get("decision", "")).lower() == "reject":
            reason = str(approval_dict.get("reason", "Rejected by operator"))
            event_bus.publish(
                state.incident_id,
                "approval_rejected",
                "escalated",
                f"Rejected by {approval_dict.get('approver')} ({approval_dict.get('role')})",
                reason,
            )
            return {
                "approval": approval_dict,
                "status": "escalated",
                "escalation_reason": f"Human rejected {primary.action}: {reason}",
            }

        event_bus.publish(
            state.incident_id,
            "approval_granted",
            "approval",
            f"Approved by {approval_dict.get('approver')} ({approval_dict.get('role')})",
            str(approval_dict.get("reason", "")),
            approval_dict,
        )
        return {"approval": approval_dict, "status": "executing"}

    def execute_node(state: CaseState) -> dict[str, Any]:
        _update_incident_row(state.incident_id, status="executing")
        primary = next((p for p in reversed(state.proposals) if p.proposal_id == state.active_proposal_id), state.proposals[-1])
        facts = aggregate_incident_facts(state.incident_id)

        exec_res = execute_action(
            incident_id=state.incident_id,
            proposal=ActionProposalInput(
                action=primary.action,
                target=primary.target,
                params=primary.params,
                evidence_ids=primary.evidence_ids,
                expected_impact=primary.expected_impact,
            ),
            facts=facts,
            requester_role=state.requester_role,
            approval=state.approval,
        )

        with get_session() as session:
            ex_id = next_id(session, ExecutionRow, "EXE-", width=4)
            session.add(
                ExecutionRow(
                    id=ex_id,
                    proposal_id=primary.proposal_id,
                    incident_id=state.incident_id,
                    action=primary.action,
                    target=primary.target,
                    executed=exec_res.executed,
                    output=exec_res.output,
                    started_at=exec_res.started_at,
                    finished_at=exec_res.finished_at,
                )
            )
            session.commit()

        _log_audit(state.incident_id, "system", "execute", exec_res.model_dump())

        if not exec_res.executed:
            event_bus.publish(
                state.incident_id,
                "execution_failed",
                "blocked",
                f"Execution refused/failed · {primary.action}",
                exec_res.output,
            )
            return {
                "execution": exec_res.model_dump(),
                "status": "escalated",
                "escalation_reason": exec_res.output,
            }

        event_bus.publish(
            state.incident_id,
            "action_executed",
            "executed",
            f"Executed {primary.action}({primary.target})",
            exec_res.output,
            exec_res.model_dump(),
        )
        return {"execution": exec_res.model_dump(), "status": "verifying"}

    def verify_node(state: CaseState) -> dict[str, Any]:
        _update_incident_row(state.incident_id, status="verifying")
        event_bus.publish(
            state.incident_id,
            "verification_started",
            "executed",
            "Recovery verification started",
            "Checking 3 consecutive clean windows (error_rate < 1%, /health 200, p95 <= 1.5x baseline)",
        )

        def _on_win(win) -> None:
            event_bus.publish(
                state.incident_id,
                "verification_window",
                "verified" if win.clean else "blocked",
                f"{win.evidence_id} · Window {win.window_index} (+{win.elapsed_sec}s)",
                f"err={win.error_rate*100:.2f}%, /health={win.health_status}, p95={win.p95_latency_ms:.1f}ms -> {'CLEAN' if win.clean else 'UNHEALTHY'}",
                win.model_dump(),
            )

        poll_sec, max_wait_sec, req_windows = get_verifier_timings()
        ver_res = verify_recovery(
            incident_id=state.incident_id,
            baseline_p95_ms=state.baseline_p95_ms,
            poll_interval_sec=poll_sec,
            max_wait_sec=max_wait_sec,
            required_windows=req_windows,
            on_window=_on_win,
        )

        with get_session() as session:
            ver_id = next_id(session, VerificationRow, "VER-", width=4)
            session.add(
                VerificationRow(
                    id=ver_id,
                    incident_id=state.incident_id,
                    recovered=ver_res.recovered,
                    evidence_ids=json.dumps(ver_res.evidence_ids),
                    windows_json=json.dumps([w.model_dump() for w in ver_res.windows]),
                    summary=ver_res.summary,
                    checked_at=ver_res.checked_at,
                )
            )
            session.commit()

        _log_audit(state.incident_id, "system", "verify", ver_res.model_dump())

        if not ver_res.recovered:
            return {
                "verification": ver_res.model_dump(),
                "evidence_ids": list(state.evidence_ids) + ver_res.evidence_ids,
                "status": "escalated",
                "escalation_reason": f"Executed remediation, but recovery verification failed: {ver_res.summary}",
            }

        return {
            "verification": ver_res.model_dump(),
            "evidence_ids": list(state.evidence_ids) + ver_res.evidence_ids,
            "status": "resolved",
        }

    def report_node(state: CaseState) -> dict[str, Any]:
        _update_incident_row(state.incident_id, status="resolved", resolved_at=utc_iso())
        _log_audit(state.incident_id, "system", "resolved", {"verification": state.verification})
        event_bus.publish(
            state.incident_id,
            "incident_resolved",
            "verified",
            "Incident RESOLVED · recovery verified",
            (state.verification or {}).get("summary", "3 consecutive clean windows confirmed"),
        )
        return {"status": "resolved"}

    def escalate_node(state: CaseState) -> dict[str, Any]:
        reason = state.escalation_reason or "Escalated to human on-call engineer"
        _update_incident_row(state.incident_id, status="escalated", resolved_at=utc_iso())
        _log_audit(state.incident_id, "system", "escalated", {"reason": reason})
        event_bus.publish(
            state.incident_id,
            "incident_escalated",
            "escalated",
            "Incident ESCALATED to human on-call",
            reason,
        )
        return {"status": "escalated", "escalation_reason": reason}

    return {
        "intake": intake_node,
        "plan_next_tool": plan_next_tool_node,
        "run_tool": run_tool_node,
        "rank_hypotheses": rank_hypotheses_node,
        "validate_citations": validate_citations_node,
        "propose_action": propose_action_node,
        "gate": gate_node,
        "await_approval": await_approval_node,
        "execute": execute_node,
        "verify": verify_node,
        "report": report_node,
        "escalate": escalate_node,
    }
