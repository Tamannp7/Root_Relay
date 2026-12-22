from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class Hypothesis(BaseModel):
    cause: str
    category: Literal["deploy", "database", "cpu", "unknown"] = "unknown"
    description: str = ""
    confidence: float = Field(ge=0.0, le=1.0)
    supporting_ids: list[str] = Field(default_factory=list)
    contradicting_ids: list[str] = Field(default_factory=list)
    valid: bool = True
    validation_reason: str = ""


class ActionProposal(BaseModel):
    proposal_id: str = ""
    action: str
    target: str
    params: dict[str, Any] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)
    expected_impact: str = ""
    hypothesis_cause: str = ""
    proposal_kind: Literal["primary", "competing_screen"] = "primary"


class ToolPlanOutput(BaseModel):
    decision: Literal["call_tool", "enough_evidence"] = "call_tool"
    tool: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    reason: str = ""

    @field_validator("decision", mode="before")
    @classmethod
    def normalize_decision(cls, v: Any, info: Any) -> str:
        if isinstance(v, str) and v.strip().lower() in {"call_tool", "enough_evidence"}:
            return v.strip().lower()
        return "call_tool"

    @model_validator(mode="after")
    def normalize_enough_evidence_tool(self) -> "ToolPlanOutput":
        if self.tool and self.tool.strip().lower() == "enough_evidence":
            self.decision = "enough_evidence"
            self.tool = None
        return self


class RankHypothesesOutput(BaseModel):
    hypotheses: list[Hypothesis] = Field(default_factory=list)


class ProposeActionOutput(BaseModel):
    action: str
    target: str
    params: dict[str, Any] = Field(default_factory=dict)
    evidence_ids: list[str] = Field(default_factory=list)
    expected_impact: str = ""
    reason: str = ""


class CaseState(BaseModel):
    incident_id: str
    alert: dict[str, Any] = Field(default_factory=dict)
    requester_role: str = "admin"
    evidence_ids: list[str] = Field(default_factory=list)
    tool_calls: int = 0
    started_epoch: float = 0.0
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    candidate_hypothesis_idx: int = 0
    tried_actions: list[str] = Field(default_factory=list)
    proposals: list[ActionProposal] = Field(default_factory=list)
    gate_decisions: list[dict[str, Any]] = Field(default_factory=list)
    active_proposal_id: str | None = None
    approval: dict[str, Any] | None = None
    execution: dict[str, Any] | None = None
    verification: dict[str, Any] | None = None
    escalation_reason: str | None = None
    status: Literal[
        "investigating",
        "awaiting_approval",
        "executing",
        "verifying",
        "resolved",
        "escalated",
    ] = "investigating"
    llm_mode: str = "unknown"
    llm_failures: int = 0
    llm_fallback_active: bool = False
    proposal_retry_count: int = 0
    baseline_p95_ms: float = 50.0
    screened_competing: bool = False
    pending_tool: dict[str, Any] | None = None
    investigation_complete: bool = False
    blocked_reasons: list[str] = Field(default_factory=list)
    last_gate_decision: str | None = None
    graceful_llm_fallback: bool = True
