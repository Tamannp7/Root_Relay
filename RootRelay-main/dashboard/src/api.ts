import type {
  EvidenceRecord,
  GateDecisionType,
  IncidentDetailData,
  IncidentSummary,
  LiveMetricsResponse,
  LlmStatusResponse,
  TelemetryLiveResponse,
} from "./types";

const envApiBase = import.meta.env.VITE_API_BASE as string | undefined;
const API_BASE =
  envApiBase !== undefined
    ? envApiBase.replace(/\/+$/, "")
    : import.meta.env.DEV
    ? "/api"
    : "";

async function req<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });
  if (!res.ok) {
    const text = await res.text();
    let msg = text;
    try {
      const parsed = JSON.parse(text);
      msg = parsed.detail || text;
    } catch {
      // keep raw text
    }
    throw new Error(msg || `HTTP ${res.status}`);
  }
  return (await res.json()) as T;
}

export async function fetchIncidents(): Promise<IncidentSummary[]> {
  const data = await req<{ incidents: IncidentSummary[] }>("/incidents");
  return data.incidents;
}

export async function fetchIncidentDetail(id: string): Promise<IncidentDetailData> {
  return await req<IncidentDetailData>(`/incidents/${id}`);
}

export async function fetchEvidence(id: string): Promise<EvidenceRecord> {
  return await req<EvidenceRecord>(`/evidence/${id}`);
}

export async function runScenario(name: string): Promise<{ scenario: string; incident_id: string }> {
  return await req<{ scenario: string; incident_id: string }>(`/scenarios/${name}/run`, {
    method: "POST",
  });
}

export async function resetDemoStack(): Promise<{ reset: boolean }> {
  return await req<{ reset: boolean }>("/scenarios/reset", { method: "POST" });
}

export async function submitApproval(
  incidentId: string,
  payload: {
    proposal_id: string;
    decision: "approve" | "reject" | "override";
    approver: string;
    role: "viewer" | "oncall" | "admin";
    reason: string;
  }
): Promise<{ accepted: boolean }> {
  return await req<{ accepted: boolean }>(`/incidents/${incidentId}/approvals`, {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function fetchLiveMetrics(): Promise<LiveMetricsResponse> {
  return await req<LiveMetricsResponse>("/metrics/live");
}

export async function fetchTelemetryLive(): Promise<TelemetryLiveResponse> {
  return await req<TelemetryLiveResponse>("/telemetry/live");
}

export async function fetchLatestEval(): Promise<{
  available: boolean;
  file?: string;
  data?: {
    generated_at?: string;
    llm_mode?: string;
    runs_per_scenario?: number;
    summary?: {
      rootrelay: Record<string, number | string | null>;
      baseline: Record<string, number | string | null>;
    };
  };
  markdown?: string;
}> {
  return await req("/eval/latest");
}

export async function fetchLlmStatus(): Promise<LlmStatusResponse> {
  return await req<LlmStatusResponse>("/llm/status");
}

export async function saveLlmConfig(payload: {
  mode: "auto" | "browser" | "rules";
  base_url: string;
  model: string;
  api_key: string;
}): Promise<LlmStatusResponse> {
  return await req<LlmStatusResponse>("/llm/config", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export async function testLlmConnection(payload?: {
  mode?: "auto" | "browser" | "rules";
  base_url?: string;
  model?: string;
  api_key?: string;
}): Promise<{
  ok: boolean;
  model: string | null;
  provider: string;
  latency_ms: number;
  error: string | null;
}> {
  return await req("/llm/test", {
    method: "POST",
    body: JSON.stringify(payload || {}),
  });
}

export async function fetchSettings(): Promise<{ pace: "fast" | "realtime" }> {
  return await req("/settings");
}

export async function updateSettings(pace: "fast" | "realtime"): Promise<{ pace: "fast" | "realtime" }> {
  return await req("/settings", {
    method: "POST",
    body: JSON.stringify({ pace }),
  });
}

export async function fetchGatewayCatalog(): Promise<{
  actions: Record<
    string,
    {
      targets: string[];
      roles: string[];
      risk: string;
      blast_radius: string;
      requires: Record<string, unknown>[];
    }
  >;
}> {
  return await req("/gateway/catalog");
}

export async function evaluateGateway(payload: {
  incident_id: string;
  action: string;
  target: string;
  role: "viewer" | "oncall" | "admin";
}): Promise<{
  decision: GateDecisionType;
  reasons: string[];
  failed_rules: string[];
  passed_rules: string[];
  risk: string;
  blast_radius: string;
}> {
  return await req("/gateway/evaluate", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function getIncidentStreamUrl(incidentId: string): string {
  return `${API_BASE}/incidents/${incidentId}/stream`;
}
