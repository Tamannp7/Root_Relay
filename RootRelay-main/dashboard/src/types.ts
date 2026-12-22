export type IncidentStatus =
  | "investigating"
  | "awaiting_approval"
  | "executing"
  | "verifying"
  | "resolved"
  | "escalated";

export type GateDecisionType = "ALLOW" | "NEEDS_APPROVAL" | "BLOCK";

export interface IncidentSummary {
  id: string;
  alert_name: string;
  service: string;
  severity: string;
  status: IncidentStatus;
  scenario: string | null;
  created_at: string;
  resolved_at: string | null;
  mttr_seconds: number | null;
  tool_calls: number;
  llm_mode: string | null;
}

export interface EvidenceRecord {
  id: string;
  incident_id: string;
  tool: string;
  args: Record<string, unknown>;
  collected_at: string;
  status: "ok" | "unavailable";
  summary: string;
  facts: Record<string, unknown>;
  excerpt: string[];
  untrusted: boolean;
}

export interface HypothesisItem {
  id: string;
  cause: string;
  description: string;
  confidence: number;
  supporting_ids: string[];
  contradicting_ids: string[];
  valid: boolean;
  validation_reason: string | null;
  created_at: string;
}

export interface GateDecisionItem {
  id: string;
  decision: GateDecisionType;
  reasons: string[];
  failed_rules: string[];
  risk: string;
  blast_radius: string;
  allowed_roles: string[];
  checked_at: string;
}

export interface ProposalItem {
  id: string;
  action: string;
  target: string;
  params: Record<string, unknown>;
  evidence_ids: string[];
  expected_impact: string;
  hypothesis_cause: string | null;
  created_at: string;
  gate_decision: GateDecisionItem | null;
}

export interface ApprovalItem {
  id: string;
  proposal_id: string;
  approver: string;
  role: string;
  decision: string;
  reason: string;
  token_hash: string;
  expires_at: string;
  created_at: string;
}

export interface ExecutionItem {
  id: string;
  proposal_id: string;
  action: string;
  target: string;
  executed: boolean;
  output: string;
  started_at: string;
  finished_at: string;
}

export interface VerificationWindowItem {
  window_index: number;
  elapsed_sec: number;
  evidence_id: string;
  error_rate: number;
  health_status: number;
  p95_latency_ms: number;
  baseline_p95_ms: number;
  clean: boolean;
  checked_at: string;
}

export interface VerificationItem {
  id: string;
  recovered: boolean;
  evidence_ids: string[];
  windows: VerificationWindowItem[];
  summary: string;
  checked_at: string;
}

export interface TimelineEvent {
  ts: string;
  incident_id: string;
  type: string;
  category: "read" | "blocked" | "approval" | "executed" | "verified" | "escalated" | "info" | "plan";
  title: string;
  detail: string;
  by?: "llm" | "rules" | "system";
  data?: Record<string, unknown>;
}

export interface EvidencePassport {
  proposed_action: string;
  root_cause_claim: string;
  supporting_evidence: { id: string; summary: string }[];
  contradicting_or_blocked: { action: string; target: string; reasons: string[] }[];
  gate_decision: string;
  expected_impact: string;
  approval: string;
  outcome: {
    executed: boolean;
    recovered: boolean;
    verification_evidence_ids: string[];
    escalation_reason: string | null;
  };
}

export interface PendingApproval {
  proposal_id: string;
  action: string;
  target: string;
  params: Record<string, unknown>;
  evidence_ids: string[];
  expected_impact: string;
  risk: string;
  blast_radius: string;
  allowed_roles: string[];
  token_hash: string;
  expires_at: string;
}

export interface IncidentDetailData {
  incident: {
    id: string;
    service: string;
    status: IncidentStatus;
    scenario: string | null;
    alert: Record<string, unknown>;
    created_at: string;
    resolved_at: string | null;
    mttr_seconds: number | null;
    tool_calls: number;
    baseline_p95_ms: number;
    llm_mode: string | null;
  };
  evidence: EvidenceRecord[];
  hypotheses: HypothesisItem[];
  proposals: ProposalItem[];
  approvals: ApprovalItem[];
  executions: ExecutionItem[];
  verifications: VerificationItem[];
  audit_log: { id: number; actor: string; event: string; payload: Record<string, unknown>; ts: string }[];
  pending_approval: PendingApproval | null;
  evidence_passport: EvidencePassport;
  timeline: TimelineEvent[];
  report: {
    json: Record<string, unknown>;
    markdown: string;
  };
}

export interface MetricPoint {
  ts: string;
  ts_epoch: number;
  requests: number;
  errors: number;
  error_rate: number;
  p95_latency_ms: number;
  cpu_pct: number;
  db_conn_errors_per_min: number;
}

export interface LiveMetricsResponse {
  metrics: {
    version?: string;
    workers?: number;
    baseline_p95_ms?: number;
    current?: {
      error_rate: number;
      p95_latency_ms: number;
      cpu_pct: number;
      db_conn_errors_per_min: number;
      requests_30s: number;
    };
    series?: MetricPoint[];
  };
  health: {
    status?: string;
    version?: string;
    http_status?: number;
    workers?: number;
  };
  releases: {
    active_version?: string;
    previous_version?: string | null;
  };
}

export interface TelemetryLiveResponse extends LiveMetricsResponse {
  logs: {
    ts: string;
    level: string;
    version: string;
    route: string;
    status: number;
    msg: string;
    trace_id: string;
  }[];
  db_health: {
    up: boolean;
    ping_ms?: number | null;
    active_connections?: number;
    engine?: string;
    error?: string | null;
  };
  releases: {
    active_version?: string;
    previous_version?: string | null;
    releases?: {
      id: string;
      version: string;
      deployed_at: string;
      author: string;
      commit_msg: string;
      kind?: string;
    }[];
  };
  logs_blind: boolean;
}

export interface LlmStatusResponse {
  configured: boolean;
  model: string | null;
  provider: string;
  mode_label: string;
  runtime: {
    mode: "auto" | "browser" | "rules";
    base_url: string;
    model: string;
    has_runtime_key: boolean;
  };
}
