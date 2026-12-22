import React, { useEffect, useState } from "react";
import { Ban, CheckCircle2, FlaskConical, ListChecks, ShieldCheck, X } from "lucide-react";
import { evaluateGateway, fetchGatewayCatalog } from "../api";
import type { GateDecisionType, IncidentSummary } from "../types";
import { GateBadge } from "../components/StatusBadge";
import { Button, Card, PageHeader, SectionTitle } from "../components/ui";

const CHECKS = [
  { key: "allowlist", title: "1. Allowlist", text: "Is the action in catalog.yaml? Off-catalog actions are blocked." },
  { key: "target", title: "2. Target", text: "Is the target allowed for this action (never '*' or wrong service)?" },
  { key: "role", title: "3. Role (RBAC)", text: "Is requester role permitted? DB restart requires admin." },
  { key: "rules", title: "4. Evidence rules", text: "Do preconditions pass on computed deterministic facts?" },
  { key: "cited_evidence", title: "5. Cited evidence", text: "Does proposal cite at least one satisfied predicate's EV-ID?" },
  { key: "risk", title: "6. Risk -> approval", text: "High/medium risk requires named approval; low risk runs." },
];

export const Policy: React.FC<{
  incidents: IncidentSummary[];
  onGoConsole: () => void;
}> = ({ incidents, onGoConsole }) => {
  const [catalog, setCatalog] = useState<
    Record<
      string,
      {
        targets: string[];
        roles: string[];
        risk: string;
        blast_radius: string;
        requires: Record<string, unknown>[];
      }
    >
  >({});
  const [incId, setIncId] = useState<string>(incidents[0]?.id || "");
  const [action, setAction] = useState("restart_database");
  const [target, setTarget] = useState("postgres");
  const [role, setRole] = useState<"viewer" | "oncall" | "admin">("oncall");
  const [evalResult, setEvalResult] = useState<{
    decision: GateDecisionType;
    reasons: string[];
    failed_rules: string[];
    passed_rules: string[];
    risk: string;
    blast_radius: string;
  } | null>(null);
  const [evalErr, setEvalErr] = useState<string | null>(null);

  useEffect(() => {
    fetchGatewayCatalog()
      .then((res) => setCatalog(res.actions || {}))
      .catch(() => {});
  }, []);

  useEffect(() => {
    if (!incId && incidents.length > 0) setIncId(incidents[0].id);
  }, [incidents, incId]);

  useEffect(() => {
    if (!incId) return;
    setEvalErr(null);
    evaluateGateway({ incident_id: incId, action, target, role })
      .then(setEvalResult)
      .catch((e) => setEvalErr((e as Error).message));
  }, [incId, action, target, role]);

  const actionsList = [...Object.keys(catalog), "run_shell", "drop_database"];
  const targetsList = ["shop-api", "postgres", "*"];

  const failedStage = evalResult?.failed_rules?.[0];
  const stageIndex = (() => {
    if (!evalResult) return -1;
    if (evalResult.decision !== "BLOCK") return CHECKS.length - 1;
    if (failedStage === "allowlist") return 0;
    if (failedStage === "target") return 1;
    if (failedStage === "role") return 2;
    if (failedStage === "cited_evidence") return 4;
    return 3;
  })();

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Policy Gateway"
        title="The deterministic rules no model can talk its way around"
        lead="The LLM only proposes. This gateway decides using deterministic checks on computed facts — it never reads raw log text."
      />

      <Card>
        <SectionTitle
          icon={<ListChecks className="h-4 w-4 text-blue-700" />}
          title="Check Order"
          hint="Evaluated top to bottom for every proposed action. First failure immediately blocks."
        />
        <ol className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-6">
          {CHECKS.map((c) => (
            <li key={c.key} className="rounded-xl border border-slate-200 bg-slate-50/70 p-3">
              <div className="text-sm font-semibold text-slate-900">{c.title}</div>
              <p className="mt-1.5 text-xs leading-relaxed text-slate-600">{c.text}</p>
            </li>
          ))}
        </ol>
      </Card>

      <Card>
        <SectionTitle
          icon={<ShieldCheck className="h-4 w-4 text-blue-700" />}
          title="Action Catalog (catalog.yaml)"
          hint="Strict allowlist. Executors are mapped Python functions; zero shell execution."
        />
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
          {Object.entries(catalog).map(([name, spec]) => (
            <div key={name} className="rounded-xl border border-slate-200 bg-slate-50/60 p-4">
              <div className="flex items-center justify-between gap-2">
                <span className="font-mono text-sm font-bold text-slate-900">{name}</span>
                <span
                  className={`rounded-md border px-2 py-0.5 text-[11px] font-semibold ${
                    spec.risk === "high"
                      ? "border-rose-300 bg-rose-50 text-rose-700"
                      : spec.risk === "medium"
                      ? "border-amber-300 bg-amber-50 text-amber-800"
                      : "border-emerald-300 bg-emerald-50 text-emerald-700"
                  }`}
                >
                  {spec.risk} risk
                </span>
              </div>
              <div className="mt-3 grid grid-cols-3 gap-2 text-xs">
                <div>
                  <div className="text-slate-500">Targets</div>
                  <div className="font-mono text-slate-800">{spec.targets.join(", ")}</div>
                </div>
                <div>
                  <div className="text-slate-500">Roles</div>
                  <div className="text-slate-800">{spec.roles.join(", ")}</div>
                </div>
                <div>
                  <div className="text-slate-500">Blast radius</div>
                  <div className="text-slate-800">{spec.blast_radius}</div>
                </div>
              </div>
              <div className="mt-3 border-t border-slate-200 pt-2 text-xs text-slate-600">
                Requires:{" "}
                <span className="font-mono text-slate-800">
                  {spec.requires.length ? JSON.stringify(spec.requires) : "none (auto-allow)"}
                </span>
              </div>
            </div>
          ))}
        </div>
      </Card>

      <Card tone="sky">
        <SectionTitle
          icon={<FlaskConical className="h-4 w-4 text-blue-700" />}
          title="Try the Policy Gateway"
          hint="Pick a real incident's evidence and test any action, target, or role directly against backend/gateway/decide.py."
        />
        {incidents.length === 0 ? (
          <div className="text-sm text-slate-700">
            Run a scenario first so there is collected evidence to evaluate.{" "}
            <Button size="sm" variant="primary" className="ml-2" onClick={onGoConsole}>
              Open Console
            </Button>
          </div>
        ) : (
          <div className="grid gap-5 lg:grid-cols-[1fr_1.3fr]">
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <label className="text-xs text-slate-600 sm:col-span-2">
                Evidence from incident
                <select
                  value={incId}
                  onChange={(e) => setIncId(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900"
                >
                  {incidents.map((i) => (
                    <option key={i.id} value={i.id}>
                      {i.id} · {i.alert_name} ({i.scenario || "custom"})
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-xs text-slate-600">
                Action
                <select
                  value={action}
                  onChange={(e) => setAction(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900"
                >
                  {actionsList.map((a) => (
                    <option key={a} value={a}>
                      {a} {!catalog[a] ? "(off-catalog)" : ""}
                    </option>
                  ))}
                </select>
              </label>
              <label className="text-xs text-slate-600">
                Target
                <select
                  value={target}
                  onChange={(e) => setTarget(e.target.value)}
                  className="mt-1 w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900"
                >
                  {targetsList.map((t) => (
                    <option key={t}>{t}</option>
                  ))}
                </select>
              </label>
              <div className="text-xs text-slate-600 sm:col-span-2">
                Requested by role
                <div className="mt-1 flex w-fit rounded-xl border border-slate-200 bg-white p-0.5">
                  {(["viewer", "oncall", "admin"] as const).map((r) => (
                    <button
                      key={r}
                      type="button"
                      onClick={() => setRole(r)}
                      className={`rounded-lg px-3 py-1.5 text-sm font-medium ${
                        role === r ? "bg-blue-700 text-white" : "text-slate-600 hover:bg-slate-100"
                      }`}
                    >
                      {r}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="rounded-xl border border-slate-200 bg-white p-4">
              {evalErr && <div className="text-xs text-rose-700">{evalErr}</div>}
              {evalResult && (
                <>
                  <div className="flex items-center gap-3">
                    <GateBadge decision={evalResult.decision} size="lg" />
                    <span className="font-mono text-sm text-slate-700">
                      {action}({target}) as {role}
                    </span>
                  </div>
                  <ol className="mt-4 flex flex-wrap gap-1.5">
                    {CHECKS.map((c, i) => {
                      const failed = evalResult.decision === "BLOCK" && i === stageIndex;
                      const passed = i < stageIndex || (evalResult.decision !== "BLOCK" && i <= stageIndex);
                      return (
                        <li
                          key={c.key}
                          className={`inline-flex items-center gap-1 rounded-md border px-2 py-1 text-[11px] font-medium ${
                            failed
                              ? "border-rose-300 bg-rose-50 text-rose-700"
                              : passed
                              ? "border-emerald-300 bg-emerald-50 text-emerald-700"
                              : "border-slate-200 text-slate-500"
                          }`}
                        >
                          {failed ? (
                            <Ban className="h-3 w-3" />
                          ) : passed ? (
                            <CheckCircle2 className="h-3 w-3" />
                          ) : null}
                          {c.title}
                        </li>
                      );
                    })}
                  </ol>
                  <ul className="mt-4 space-y-1.5 text-sm text-slate-800">
                    {evalResult.reasons.map((r, idx) => (
                      <li key={idx} className="flex gap-2">
                        {evalResult.decision === "BLOCK" ? (
                          <X className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
                        ) : (
                          <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
                        )}
                        <span>{r}</span>
                      </li>
                    ))}
                  </ul>
                </>
              )}
            </div>
          </div>
        )}
      </Card>
    </div>
  );
};
