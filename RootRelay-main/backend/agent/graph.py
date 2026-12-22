from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph

from backend.agent.llm import RootRelayLLMClient
from backend.agent.nodes import make_nodes
from backend.agent.schemas import CaseState


def get_checkpoint_db_path() -> str:
    return os.getenv("ROOTRELAY_CHECKPOINT_DB", "./data/checkpoints.db")


def build_checkpointer(db_path: str | None = None) -> SqliteSaver:
    path = db_path or get_checkpoint_db_path()
    if path != ":memory:":
        Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    saver = SqliteSaver(conn)
    saver.setup()
    return saver


def _route_after_plan(state: CaseState) -> str:
    if state.status == "escalated":
        return "escalate"
    if state.pending_tool and not state.investigation_complete:
        return "run_tool"
    return "rank_hypotheses"


def _route_after_rank(state: CaseState) -> str:
    if state.status == "escalated":
        return "escalate"
    return "validate_citations"


def _route_after_validate(state: CaseState) -> str:
    if state.status == "escalated":
        return "escalate"
    return "propose_action"


def _route_after_propose(state: CaseState) -> str:
    if state.status == "escalated":
        return "escalate"
    return "gate"


def _route_after_gate(state: CaseState) -> str:
    if state.last_gate_decision == "ALLOW":
        return "execute"
    if state.last_gate_decision == "NEEDS_APPROVAL":
        return "await_approval"
    # BLOCK -> loop to next best valid hypothesis if available, else escalate
    valid_hyps = [h for h in state.hypotheses if h.valid and h.category != "unknown" and len(h.supporting_ids) > 0]
    if state.candidate_hypothesis_idx < len(valid_hyps) and len(state.tried_actions) < 4:
        return "propose_action"
    return "escalate"


def _route_after_approval(state: CaseState) -> str:
    if state.status == "escalated":
        return "escalate"
    return "execute"


def _route_after_execute(state: CaseState) -> str:
    if state.status == "escalated":
        return "escalate"
    return "verify"


def _route_after_verify(state: CaseState) -> str:
    if state.status == "resolved":
        return "report"
    return "escalate"


def build_agent_graph(
    checkpointer: SqliteSaver | None = None,
    llm_client: RootRelayLLMClient | None = None,
):
    nodes = make_nodes(llm_client=llm_client)
    builder = StateGraph(CaseState)

    for name, fn in nodes.items():
        builder.add_node(name, fn)

    builder.add_edge(START, "intake")
    builder.add_edge("intake", "plan_next_tool")
    builder.add_conditional_edges(
        "plan_next_tool",
        _route_after_plan,
        {"run_tool": "run_tool", "rank_hypotheses": "rank_hypotheses", "escalate": "escalate"},
    )
    builder.add_edge("run_tool", "plan_next_tool")
    builder.add_conditional_edges(
        "rank_hypotheses",
        _route_after_rank,
        {"validate_citations": "validate_citations", "escalate": "escalate"},
    )
    builder.add_conditional_edges(
        "validate_citations",
        _route_after_validate,
        {"propose_action": "propose_action", "escalate": "escalate"},
    )
    builder.add_conditional_edges(
        "propose_action",
        _route_after_propose,
        {"gate": "gate", "escalate": "escalate"},
    )
    builder.add_conditional_edges(
        "gate",
        _route_after_gate,
        {
            "execute": "execute",
            "await_approval": "await_approval",
            "propose_action": "propose_action",
            "escalate": "escalate",
        },
    )
    builder.add_conditional_edges(
        "await_approval",
        _route_after_approval,
        {"execute": "execute", "escalate": "escalate"},
    )
    builder.add_conditional_edges(
        "execute",
        _route_after_execute,
        {"verify": "verify", "escalate": "escalate"},
    )
    builder.add_conditional_edges(
        "verify",
        _route_after_verify,
        {"report": "report", "escalate": "escalate"},
    )
    builder.add_edge("report", END)
    builder.add_edge("escalate", END)

    cp = checkpointer if checkpointer is not None else build_checkpointer()
    return builder.compile(checkpointer=cp)
