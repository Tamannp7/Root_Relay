import React, { useEffect, useMemo, useState } from "react";
import {
  AlertOctagon,
  ArrowLeft,
  CheckCircle2,
  Clock,
  Download,
  FileText,
  KeyRound,
  ShieldAlert,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import {
  fetchEvidence,
  fetchIncidentDetail,
  getIncidentStreamUrl,
  submitApproval,
} from "../api";
import type {
  EvidenceRecord,
  IncidentDetailData,
  LiveMetricsResponse,
  TimelineEvent,
} from "../types";
import { EvidenceModal } from "../components/EvidenceModal";
import { GateBadge, StatusBadge } from "../components/StatusBadge";
import { Button, Card, EvChip, SectionTitle, clockTime, downloadText } from "../components/ui";

interface Props {
  incidentId: string;
  liveMetrics: LiveMetricsResponse | null;
  onBack: () => void;
}

type StepState = "done" | "active" | "todo" | "failed" | "skipped";

function computeSteps(detail: IncidentDetailData) {
  const inc = detail.incident;
  const st = inc.status;
  const isFinal = st === "resolved" || st === "escalated";
  const gated = detail.proposals.filter((p) => p.gate_decision);
  const top = detail.hypotheses.find((h) => h.valid && h.supporting_ids.length > 0);
  const confident = !!top && top.confidence >= 0.6;
  const approved = detail.approvals.find((a) => a.decision === "approve" || a.decision === "override");
  const rejected = detail.approvals.find((a) => a.decision === "reject");
  const exec = detail.executions[detail.executions.length - 1];
  const ver = detail.verifications[detail.verifications.length - 1];

  const investigate: StepState = detail.hypotheses.length > 0 || isFinal ? "done" : "active";
  let diagnose: StepState = "todo";
  if (detail.hypotheses.length > 0) diagnose = confident ? "done" : isFinal ? "failed" : "active";
  else if (isFinal) diagnose = "failed";

  let validate: StepState = "todo";
  if (gated.length > 0) validate = "done";
  else if (diagnose === "failed") validate = "skipped";
  else if (diagnose === "done") validate = isFinal ? "failed" : "active";

  let approve: StepState = "todo";
  if (approved) approve = "done";
  else if (rejected) approve = "failed";
  else if (st === "awaiting_approval") approve = "active";
  else if (exec) approve = "skipped";
  else if (isFinal)
    approve = gated.length && gated.every((p) => p.gate_decision?.decision === "BLOCK") ? "failed" : "skipped";

  let remediate: StepState = "todo";
  if (exec) remediate = exec.executed ? "done" : "failed";
  else if (st === "executing") remediate = "active";
  else if (isFinal) remediate = "skipped";

  let verify: StepState = "todo";
  if (ver && (isFinal || ver.recovered)) verify = ver.recovered ? "done" : "failed";
  else if (st === "verifying") verify = "active";
  else if (isFinal) verify = "skipped";

  const blockedCount = gated.filter((p) => p.gate_decision?.decision === "BLOCK").length;

  return [
    { label: "Detect", state: "done" as StepState, note: String(inc.alert?.name || "Alert") },
    { label: "Investigate", state: investigate, note: `${inc.tool_calls}/8 tools` },
    { label: "Diagnose", state: diagnose, note: top ? `${Math.round(top.confidence * 100)}% top cause` : undefined },
    { label: "Validate", state: validate, note: gated.length ? `${blockedCount} blocked` : undefined },
    { label: "Approve", state: approve, note: approved ? approved.approver : st === "awaiting_approval" ? "Waiting" : undefined },
    { label: "Remediate", state: remediate, note: exec ? (exec.executed ? "Executed" : "Refused") : undefined },
    { label: "Verify", state: verify, note: ver ? (ver.recovered ? "3 clean" : "Failed") : undefined },
  ];
}

const STEP_STYLES: Record<StepState, string> = {
  done: "border-emerald-300 bg-emerald-50 text-emerald-800",
  active: "border-blue-400 bg-blue-50 text-blue-800 ring-2 ring-blue-200",
  todo: "border-slate-200 bg-slate-50 text-slate-500",
  failed: "border-rose-300 bg-rose-50 text-rose-800",
  skipped: "border-slate-200 bg-slate-50 text-slate-400 opacity-70",
};

const TIMELINE_STYLES: Record<string, string> = {
  read: "border-l-slate-400 bg-slate-50 text-slate-900",
  plan: "border-l-sky-500 bg-sky-50/70 text-slate-900",
  info: "border-l-slate-400 bg-slate-50 text-slate-900",
  blocked: "border-l-rose-500 bg-rose-50/70 text-rose-950",
  approval: "border-l-amber-500 bg-amber-50/80 text-amber-950",
  executed: "border-l-blue-600 bg-blue-50/70 text-blue-950",
  verified: "border-l-emerald-500 bg-emerald-50/80 text-emerald-950",
  escalated: "border-l-rose-600 bg-rose-50 text-rose-950",
};

export const IncidentDetail: React.FC<Props> = ({ incidentId, liveMetrics, onBack }) => {
  const [detail, setDetail] = useState<IncidentDetailData | null>(null);
  const [timeline, setTimeline] = useState<TimelineEvent[]>([]);
  const [selectedEvidence, setSelectedEvidence] = useState<EvidenceRecord | null>(null);
  const [approver, setApprover] = useState("Manas");
  const [role, setRole] = useState<"oncall" | "admin" | "viewer">("oncall");
  const [reason, setReason] = useState("Evidence verified; proceed with remediation");
  const [overrideTargetId, setOverrideTargetId] = useState<string | null>(null);
  const [overrideReason, setOverrideReason] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);

  const loadDetail = async () => {
    try {
      const data = await fetchIncidentDetail(incidentId);
      setDetail(data);
      setTimeline((prev) => (data.timeline.length >= prev.length ? data.timeline : prev));
      if (data.pending_approval) {
        const allowed = data.pending_approval.allowed_roles;
        if (allowed.length > 0 && !allowed.includes(role)) {
          setRole((allowed[0] as "oncall" | "admin") || "admin");
        }
      }
    } catch {
      // ignore transient polling errors
    }
  };

  useEffect(() => {
    loadDetail();
    const timer = setInterval(loadDetail, 2000);
    return () => clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [incidentId]);

  useEffect(() => {
    const es = new EventSource(getIncidentStreamUrl(incidentId));
    const handleEvent = (ev: MessageEvent) => {
      try {
        const parsed = JSON.parse(ev.data) as TimelineEvent;
        if (!parsed.title) return;
        setTimeline((prev) => {
          const exists = prev.some(
            (item) => item.ts === parsed.ts && item.title === parsed.title && item.detail === parsed.detail
          );
          if (exists) return prev;
          return [...prev, parsed];
        });
        loadDetail();
      } catch {
        // ignore heartbeat
      }
    };
    const eventNames = [
      "incident_created",
      "tool_result",
      "agent_plan",
      "agent_propose",
      "untrusted_instruction_flagged",
      "llm_step_fallback",
      "llm_fallback",
      "hypotheses_validated",
      "citation_escalation",
      "gate_decision",
      "approval_granted",
      "approval_rejected",
      "admin_override",
      "action_executed",
      "execution_failed",
      "verification_started",
      "verification_window",
      "incident_resolved",
      "incident_escalated",
    ];
    eventNames.forEach((name) => es.addEventListener(name, handleEvent));
    return () => es.close();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [incidentId]);

  const evidenceMap = useMemo(() => {
    const map: Record<string, EvidenceRecord> = {};
    for (const ev of detail?.evidence || []) map[ev.id] = ev;
    return map;
  }, [detail]);

  const openEvidenceChip = async (evId: string) => {
    if (evidenceMap[evId]) {
      setSelectedEvidence(evidenceMap[evId]);
      return;
    }
    try {
      setSelectedEvidence(await fetchEvidence(evId));
    } catch {
      // ignore
    }
  };

  const handleApproval = async (decision: "approve" | "reject") => {
    if (!detail?.pending_approval) return;
    setActionError(null);
    setSubmitting(true);
    try {
      await submitApproval(incidentId, {
        proposal_id: detail.pending_approval.proposal_id,
        decision,
        approver,
        role,
        reason,
      });
      await loadDetail();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  const handleOverride = async (proposalId: string) => {
    setActionError(null);
    setSubmitting(true);
    try {
      await submitApproval(incidentId, {
        proposal_id: proposalId,
        decision: "override",
        approver,
        role: "admin",
        reason: overrideReason || "Manual admin override after external verification",
      });
      setOverrideTargetId(null);
      setOverrideReason("");
      await loadDetail();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  const chartData = useMemo(() => {
    const series = liveMetrics?.metrics?.series || [];
    if (series.length > 0) {
      return series.slice(-30).map((pt) => ({
        time: pt.ts.slice(11, 19),
        error_pct: Number((pt.error_rate * 100).toFixed(2)),
        p95: pt.p95_latency_ms,
      }));
    }
    const verWindows = detail?.verifications?.[0]?.windows || [];
    return verWindows.map((w) => ({
      time: `+${w.elapsed_sec}s`,
      error_pct: Number((w.error_rate * 100).toFixed(2)),
      p95: w.p95_latency_ms,
    }));
  }, [liveMetrics, detail]);

  const executionMarkerLabel = useMemo(() => {
    const exec = detail?.executions?.[0];
    if (!exec?.started_at || chartData.length === 0) return undefined;
    const execTime = exec.started_at.slice(11, 19);
    let best = chartData[0].time;
    for (const pt of chartData) {
      if (pt.time <= execTime) best = pt.time;
    }
    return best;
  }, [detail, chartData]);

  if (!detail) {
    return <div className="p-10 text-center text-slate-500">Loading incident {incidentId}...</div>;
  }

  const { incident, hypotheses, proposals, pending_approval, evidence_passport, verifications, report } = detail;
  const steps = computeSteps(detail);
  const elapsedDisplay =
    incident.mttr_seconds !== null
      ? `${incident.mttr_seconds}s`
      : `${Math.max(1, Math.round((Date.now() - Date.parse(incident.created_at)) / 1000))}s`;

  return (
    <div className="space-y-6">
      {/* 1. Header + 7-Step Progress Bar */}
      <Card>
        <div className="flex flex-wrap items-center justify-between gap-4">
          <div className="flex items-center gap-3">
            <button
              onClick={onBack}
              className="rounded-xl border border-slate-200 bg-slate-50 p-2 text-slate-700 hover:bg-slate-100"
              title="Back to Console"
            >
              <ArrowLeft className="h-4 w-4" />
            </button>
            <div>
              <div className="flex flex-wrap items-center gap-2.5">
                <span className="font-mono text-lg font-bold text-blue-700">{incident.id}</span>
                <h1 className="text-xl font-bold text-slate-900">
                  {String(incident.alert?.name || "Incident")}
                </h1>
                <StatusBadge status={incident.status} />
              </div>
              <p className="mt-1 text-xs text-slate-600">
                Service: <span className="font-mono font-semibold text-slate-800">{incident.service}</span> ·{" "}
                {String(incident.alert?.description || "")}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-5 text-sm">
            <div className="text-right">
              <div className="flex items-center justify-end gap-1 text-xs text-slate-500">
                <Clock className="h-3.5 w-3.5" /> Elapsed / MTTR
              </div>
              <div className="font-mono font-bold text-slate-900">{elapsedDisplay}</div>
            </div>
            <div className="text-right">
              <div className="text-xs text-slate-500">Tool Calls</div>
              <div className="font-mono font-bold text-slate-900">{incident.tool_calls}/8</div>
            </div>
            <div className="text-right">
              <div className="text-xs text-slate-500">Reasoning</div>
              <div className="font-mono text-xs font-medium text-slate-700">
                {incident.llm_mode || "rules"}
              </div>
            </div>
          </div>
        </div>

        {/* 7-Step Flow Progress Bar */}
        <ol className="mt-5 grid grid-cols-2 gap-2 sm:grid-cols-4 lg:grid-cols-7">
          {steps.map((s, idx) => (
            <li key={s.label} className={`rounded-xl border px-3 py-2 text-xs ${STEP_STYLES[s.state]}`}>
              <div className="font-mono text-[10px] opacity-75">
                {idx + 1}. {s.state.toUpperCase()}
              </div>
              <div className="font-semibold">{s.label}</div>
              {s.note && <div className="mt-0.5 truncate text-[11px] opacity-85">{s.note}</div>}
            </li>
          ))}
        </ol>
      </Card>

      {/* 2. Live Timeline (SSE) */}
      <Card>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <SectionTitle title="Live Investigation Timeline (SSE)" />
          <div className="flex flex-wrap gap-1.5 text-[11px]">
            <span className="rounded bg-slate-100 px-2 py-0.5 text-slate-700">Read</span>
            <span className="rounded border border-rose-200 bg-rose-50 px-2 py-0.5 text-rose-700">Blocked</span>
            <span className="rounded border border-amber-200 bg-amber-50 px-2 py-0.5 text-amber-800">Approval</span>
            <span className="rounded border border-blue-200 bg-blue-50 px-2 py-0.5 text-blue-800">Executed</span>
            <span className="rounded border border-emerald-200 bg-emerald-50 px-2 py-0.5 text-emerald-800">Verified</span>
          </div>
        </div>

        <div className="max-h-80 space-y-2 overflow-y-auto pr-1">
          {timeline.map((ev, idx) => (
            <div
              key={`${ev.ts}-${idx}`}
              className={`rounded-r-xl border border-l-4 border-slate-200 px-3.5 py-2.5 text-sm ${
                TIMELINE_STYLES[ev.category] || TIMELINE_STYLES.info
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <span className="font-semibold">{ev.title}</span>
                  {ev.by && ev.by !== "system" && (
                    <span
                      className={`rounded px-1.5 py-0.5 font-mono text-[10px] font-bold uppercase ${
                        ev.by === "llm"
                          ? "bg-emerald-100 text-emerald-800"
                          : "bg-slate-200 text-slate-700"
                      }`}
                    >
                      {ev.by}
                    </span>
                  )}
                </div>
                <span className="font-mono text-[11px] text-slate-500">{clockTime(ev.ts)}</span>
              </div>
              {ev.detail && <div className="mt-0.5 break-words text-xs opacity-90">{ev.detail}</div>}
            </div>
          ))}
        </div>
      </Card>

      {/* 3. Hypotheses Table */}
      <Card>
        <SectionTitle
          title="Competing Root-Cause Hypotheses"
          hint="Click any EV-xxx chip to inspect raw deterministic facts and excerpt."
        />
        {hypotheses.length === 0 ? (
          <div className="text-sm text-slate-500">Collecting evidence before ranking hypotheses...</div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-sm">
              <thead className="border-b border-slate-200 text-xs uppercase text-slate-500">
                <tr>
                  <th className="py-2.5 pr-4">Cause</th>
                  <th className="w-44 py-2.5 pr-4">Confidence</th>
                  <th className="py-2.5 pr-4">Supporting</th>
                  <th className="py-2.5 pr-4">Contradicting</th>
                  <th className="py-2.5">Citation Check</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-200">
                {hypotheses.map((h) => (
                  <tr key={h.id} className={!h.valid ? "opacity-60" : ""}>
                    <td className="py-3 pr-4">
                      <div className="font-semibold text-slate-900">{h.cause}</div>
                      <div className="text-xs text-slate-500">{h.description}</div>
                    </td>
                    <td className="py-3 pr-4">
                      <div className="flex items-center gap-2">
                        <div className="h-2 w-24 overflow-hidden rounded-full bg-slate-200">
                          <div
                            className={`h-full rounded-full ${
                              h.confidence >= 0.6 ? "bg-blue-600" : "bg-amber-500"
                            }`}
                            style={{ width: `${Math.round(h.confidence * 100)}%` }}
                          />
                        </div>
                        <span className="font-mono text-xs font-semibold text-slate-700">
                          {Math.round(h.confidence * 100)}%
                        </span>
                      </div>
                    </td>
                    <td className="py-3 pr-4">
                      <div className="flex flex-wrap gap-1.5">
                        {h.supporting_ids.length === 0 ? (
                          <span className="text-xs text-slate-400">—</span>
                        ) : (
                          h.supporting_ids.map((eid) => (
                            <EvChip key={eid} id={eid} tone="ok" onClick={() => openEvidenceChip(eid)} />
                          ))
                        )}
                      </div>
                    </td>
                    <td className="py-3 pr-4">
                      <div className="flex flex-wrap gap-1.5">
                        {h.contradicting_ids.length === 0 ? (
                          <span className="text-xs text-slate-400">—</span>
                        ) : (
                          h.contradicting_ids.map((eid) => (
                            <EvChip key={eid} id={eid} tone="bad" onClick={() => openEvidenceChip(eid)} />
                          ))
                        )}
                      </div>
                    </td>
                    <td className="py-3 text-xs">
                      {h.valid ? (
                        <span className="font-semibold text-emerald-700">Valid</span>
                      ) : (
                        <span className="font-semibold text-rose-700">
                          Dropped ({h.validation_reason})
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* 4. Policy Gateway Decisions */}
      <Card>
        <SectionTitle
          icon={<ShieldAlert className="h-4 w-4 text-blue-700" />}
          title="Policy Gateway Decisions (Deterministic · Zero LLM)"
        />
        {proposals.length === 0 ? (
          <div className="text-sm text-slate-500">
            No remediation action proposed (waiting on evidence or escalated cleanly).
          </div>
        ) : (
          <div className="space-y-3">
            {proposals.map((p) => {
              const gd = p.gate_decision;
              return (
                <div
                  key={p.id}
                  className={`rounded-xl border p-4 ${
                    gd?.decision === "BLOCK"
                      ? "border-rose-300 bg-rose-50/70"
                      : gd?.decision === "NEEDS_APPROVAL"
                      ? "border-amber-300 bg-amber-50/70"
                      : "border-emerald-300 bg-emerald-50/70"
                  }`}
                >
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-2.5">
                      {gd && <GateBadge decision={gd.decision} />}
                      <span className="font-mono text-sm font-bold text-slate-900">
                        {p.action}({p.target})
                      </span>
                      {p.hypothesis_cause && (
                        <span className="text-xs text-slate-500">for {p.hypothesis_cause}</span>
                      )}
                    </div>
                    <div className="font-mono text-xs text-slate-500">
                      risk={gd?.risk} · blast_radius={gd?.blast_radius}
                    </div>
                  </div>
                  <ul className="mt-2 list-inside list-disc space-y-1 text-xs text-slate-700">
                    {(gd?.reasons || []).map((r, idx) => (
                      <li key={idx}>{r}</li>
                    ))}
                  </ul>
                  {gd?.decision === "BLOCK" && incident.status === "escalated" && (
                    <div className="mt-3 border-t border-rose-200 pt-2.5">
                      {overrideTargetId === p.id ? (
                        <div className="flex flex-wrap items-center gap-2">
                          <input
                            type="text"
                            value={overrideReason}
                            onChange={(e) => setOverrideReason(e.target.value)}
                            placeholder="Admin written justification for override..."
                            className="min-w-[220px] flex-1 rounded-xl border border-slate-300 bg-white px-3 py-1.5 text-xs text-slate-900"
                          />
                          <Button size="sm" variant="danger" onClick={() => handleOverride(p.id)} disabled={submitting}>
                            Confirm Admin Override
                          </Button>
                          <Button size="sm" onClick={() => setOverrideTargetId(null)}>
                            Cancel
                          </Button>
                        </div>
                      ) : (
                        <button
                          onClick={() => setOverrideTargetId(p.id)}
                          className="text-xs font-medium text-rose-700 underline hover:text-rose-900"
                        >
                          Admin Override (logged to append-only audit trail)
                        </button>
                      )}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </Card>

      {/* 5. Approval Card + Evidence Passport */}
      <Card tone={incident.status === "awaiting_approval" ? "amber" : "default"}>
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <KeyRound className="h-4 w-4 text-amber-700" />
            <h2 className="text-base font-semibold text-slate-900">
              Evidence Passport & Target-Specific Approval
            </h2>
          </div>
          {pending_approval && (
            <span className="font-mono text-xs text-amber-800">
              token: {pending_approval.token_hash.slice(0, 14)}…
            </span>
          )}
        </div>

        <div className="grid grid-cols-1 gap-3 rounded-xl border border-slate-200 bg-slate-50/70 p-4 text-sm md:grid-cols-2">
          <div>
            <div className="text-xs text-slate-500">Proposed Action</div>
            <div className="mt-0.5 font-mono font-semibold text-slate-900">
              {evidence_passport.proposed_action}
            </div>
          </div>
          <div>
            <div className="text-xs text-slate-500">Root Cause Claim</div>
            <div className="mt-0.5 font-semibold text-slate-900">
              {evidence_passport.root_cause_claim}
            </div>
          </div>
          <div>
            <div className="text-xs text-slate-500">Supporting Evidence</div>
            <div className="mt-1 flex flex-wrap gap-1.5">
              {evidence_passport.supporting_evidence.map((s) => (
                <EvChip key={s.id} id={s.id} onClick={() => openEvidenceChip(s.id)} />
              ))}
            </div>
          </div>
          <div>
            <div className="text-xs text-slate-500">Gate Decision & Expected Impact</div>
            <div className="mt-0.5 text-xs font-medium text-slate-800">
              {evidence_passport.gate_decision}
            </div>
            <div className="mt-0.5 text-xs text-slate-600">{evidence_passport.expected_impact}</div>
          </div>
          <div>
            <div className="text-xs text-slate-500">Contradicted / Blocked Alternatives</div>
            {evidence_passport.contradicting_or_blocked.length === 0 ? (
              <div className="mt-0.5 text-xs text-slate-400">None</div>
            ) : (
              evidence_passport.contradicting_or_blocked.map((b, i) => (
                <div key={i} className="mt-0.5 text-xs text-rose-700">
                  {b.action}({b.target}) BLOCKED: {b.reasons[0]}
                </div>
              ))
            )}
          </div>
          <div>
            <div className="text-xs text-slate-500">Approval & Outcome</div>
            <div className="mt-0.5 text-xs text-slate-800">{evidence_passport.approval}</div>
            <div className="mt-1 font-mono text-xs">
              executed:{" "}
              <span className={evidence_passport.outcome.executed ? "font-bold text-blue-700" : "text-slate-500"}>
                {String(evidence_passport.outcome.executed)}
              </span>{" "}
              · recovered:{" "}
              <span
                className={`font-bold ${
                  evidence_passport.outcome.recovered ? "text-emerald-700" : "text-rose-700"
                }`}
              >
                {String(evidence_passport.outcome.recovered)}
              </span>
            </div>
          </div>
        </div>

        {actionError && (
          <div className="mt-3 rounded-xl border border-rose-300 bg-rose-50 px-3 py-2 text-xs text-rose-800">
            {actionError}
          </div>
        )}

        {incident.status === "awaiting_approval" && pending_approval && (
          <div className="mt-4 space-y-3 border-t border-amber-300 pt-4">
            <div className="grid grid-cols-1 gap-3 md:grid-cols-3">
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">Approver Name</label>
                <input
                  type="text"
                  value={approver}
                  onChange={(e) => setApprover(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
                />
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">Role (RBAC enforced)</label>
                <select
                  value={role}
                  onChange={(e) => setRole(e.target.value as "oncall" | "admin" | "viewer")}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
                >
                  <option value="oncall">oncall</option>
                  <option value="admin">admin</option>
                  <option value="viewer">viewer (denied)</option>
                </select>
              </div>
              <div>
                <label className="mb-1 block text-xs font-medium text-slate-700">Justification Reason</label>
                <input
                  type="text"
                  value={reason}
                  onChange={(e) => setReason(e.target.value)}
                  className="w-full rounded-xl border border-slate-300 bg-white px-3 py-2 text-sm text-slate-900"
                />
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-3">
              <Button
                variant="emerald"
                onClick={() => handleApproval("approve")}
                disabled={submitting || !approver.trim() || !reason.trim()}
              >
                <CheckCircle2 className="h-4 w-4" />
                Approve {pending_approval.action} ({pending_approval.target})
              </Button>
              <Button
                variant="danger"
                onClick={() => handleApproval("reject")}
                disabled={submitting || !approver.trim() || !reason.trim()}
              >
                <XCircle className="h-4 w-4" />
                Reject & Escalate
              </Button>
              <span className="text-xs text-slate-600">
                Allowed roles: {pending_approval.allowed_roles.join(", ")} · Expires:{" "}
                {clockTime(pending_approval.expires_at)}
              </span>
            </div>
          </div>
        )}
      </Card>

      {/* 6. Verification Chart */}
      <Card>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <div className="flex items-center gap-2">
            <ShieldCheck className="h-4 w-4 text-emerald-600" />
            <h2 className="text-base font-semibold text-slate-900">
              Recovery Verification Chart (Error Rate % & 3 Clean Windows)
            </h2>
          </div>
          {verifications.length > 0 && (
            <span
              className={`rounded-lg border px-2.5 py-1 text-xs font-semibold ${
                verifications[verifications.length - 1].recovered
                  ? "border-emerald-300 bg-emerald-50 text-emerald-800"
                  : "border-rose-300 bg-rose-50 text-rose-800"
              }`}
            >
              {verifications[verifications.length - 1].summary}
            </span>
          )}
        </div>

        <div className="h-64 w-full">
          {chartData.length === 0 ? (
            <div className="flex h-full items-center justify-center text-sm text-slate-400">
              Waiting for time-series telemetry...
            </div>
          ) : (
            <ResponsiveContainer width="100%" height="100%">
              <LineChart data={chartData} margin={{ top: 12, right: 24, left: 0, bottom: 5 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                <XAxis dataKey="time" stroke="#64748b" fontSize={12} />
                <YAxis
                  stroke="#64748b"
                  fontSize={12}
                  domain={[0, 100]}
                  tickFormatter={(v) => `${v}%`}
                />
                <Tooltip
                  contentStyle={{
                    backgroundColor: "#0f172a",
                    borderColor: "#334155",
                    color: "#f8fafc",
                    borderRadius: 8,
                  }}
                />
                <ReferenceLine
                  y={1}
                  stroke="#059669"
                  strokeDasharray="6 4"
                  label={{ value: "Recovery < 1%", position: "right", fill: "#059669", fontSize: 11 }}
                />
                {executionMarkerLabel && (
                  <ReferenceLine
                    x={executionMarkerLabel}
                    stroke="#2563eb"
                    strokeWidth={2}
                    label={{ value: "Action Executed", position: "top", fill: "#2563eb", fontSize: 11 }}
                  />
                )}
                <Line
                  type="monotone"
                  dataKey="error_pct"
                  name="Error Rate (%)"
                  stroke="#e11d48"
                  strokeWidth={2.5}
                  dot={false}
                  isAnimationActive={false}
                />
              </LineChart>
            </ResponsiveContainer>
          )}
        </div>

        {verifications.length > 0 && (
          <div className="mt-4 flex flex-wrap gap-2">
            {verifications[verifications.length - 1].windows.map((w) => (
              <button
                key={w.evidence_id}
                onClick={() => openEvidenceChip(w.evidence_id)}
                className={`rounded-xl border px-3 py-1.5 font-mono text-xs font-medium ${
                  w.clean
                    ? "border-emerald-300 bg-emerald-50 text-emerald-800"
                    : "border-rose-300 bg-rose-50 text-rose-800"
                }`}
              >
                {w.evidence_id} · +{w.elapsed_sec}s · err={(w.error_rate * 100).toFixed(1)}% ·{" "}
                {w.clean ? "CLEAN" : "FAIL"}
              </button>
            ))}
          </div>
        )}
      </Card>

      {/* 7. Final Report */}
      <Card>
        <div className="mb-3 flex flex-wrap items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <FileText className="h-4 w-4 text-blue-700" />
            <h2 className="text-base font-semibold text-slate-900">Final Incident Report</h2>
          </div>
          <div className="flex items-center gap-2">
            <Button
              size="sm"
              onClick={() =>
                downloadText(
                  JSON.stringify(report.json, null, 2),
                  `${incident.id}-report.json`,
                  "application/json"
                )
              }
            >
              <Download className="h-3.5 w-3.5" /> Export JSON
            </Button>
            <Button
              size="sm"
              onClick={() =>
                downloadText(report.markdown, `${incident.id}-report.md`, "text/markdown")
              }
            >
              <Download className="h-3.5 w-3.5" /> Export Markdown
            </Button>
          </div>
        </div>

        {evidence_passport.outcome.escalation_reason && (
          <div className="mb-3 flex items-center gap-2 rounded-xl border border-rose-300 bg-rose-50 px-4 py-2.5 text-sm text-rose-800">
            <AlertOctagon className="h-4 w-4 shrink-0" />
            <span>Escalated: {evidence_passport.outcome.escalation_reason}</span>
          </div>
        )}

        <pre className="overflow-x-auto whitespace-pre-wrap rounded-xl border border-slate-200 bg-slate-950 p-4 font-mono text-xs text-slate-200">
          {report.markdown}
        </pre>
      </Card>

      <EvidenceModal evidence={selectedEvidence} onClose={() => setSelectedEvidence(null)} />
    </div>
  );
};
