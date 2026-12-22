import React, { useMemo } from "react";
import {
  Activity,
  ArrowRight,
  BookOpen,
  CheckCircle2,
  FileCheck2,
  GitBranch,
  HeartPulse,
  Play,
  Search,
  ShieldCheck,
  UserCheck,
} from "lucide-react";
import { Area, AreaChart, ResponsiveContainer, YAxis } from "recharts";
import type { IncidentSummary, LiveMetricsResponse } from "../types";
import { Button, Card } from "../components/ui";

const STEPS = [
  { icon: Search, title: "Investigate", text: "Check logs, metrics, releases, and DB health" },
  { icon: GitBranch, title: "Find the cause", text: "Compare competing explanations with EV-IDs" },
  { icon: ShieldCheck, title: "Approve a safe fix", text: "Block unsupported actions; ask a human" },
  { icon: HeartPulse, title: "Verify recovery", text: "Confirm 3 consecutive clean windows" },
];

const FEATURES = [
  { icon: ShieldCheck, title: "Wrong-fix prevention", text: "Unsupported fixes are blocked by zero-LLM rules." },
  { icon: GitBranch, title: "Evidence-led diagnosis", text: "Every claim cites verified EV-xxx IDs." },
  { icon: UserCheck, title: "Human approval", text: "Risky fixes pause via LangGraph interrupt()." },
  { icon: FileCheck2, title: "Recovery report", text: "Executed != recovered; export Markdown & JSON." },
];

interface Props {
  liveMetrics: LiveMetricsResponse | null;
  latestIncident: IncidentSummary | undefined;
  onStartDemo: () => void;
  onNavigate: (page: string) => void;
}

export const Overview: React.FC<Props> = ({
  liveMetrics,
  latestIncident,
  onStartDemo,
  onNavigate,
}) => {
  const curr = liveMetrics?.metrics?.current;
  const activeVersion = liveMetrics?.releases?.active_version || liveMetrics?.health?.version || "v1";
  const degraded = (curr?.error_rate ?? 0) >= 0.05 || liveMetrics?.health?.http_status !== 200;

  const series = useMemo(
    () =>
      (liveMetrics?.metrics?.series || []).slice(-18).map((pt) => ({
        err: Number((pt.error_rate * 100).toFixed(1)),
      })),
    [liveMetrics]
  );

  return (
    <div className="space-y-12">
      <section className="grid items-center gap-8 lg:grid-cols-[1.08fr_.92fr]">
        <div className="max-w-2xl">
          <div className="inline-flex items-center gap-2 rounded-full border border-sky-300 bg-sky-50 px-3 py-1.5 text-xs font-semibold text-blue-700">
            <span className="h-1.5 w-1.5 rounded-full bg-blue-600" />
            INCIDENT RESPONSE · EVIDENCE-GATED PROTOTYPE
          </div>
          <h1 className="mt-5 text-4xl font-bold leading-[1.12] tracking-tight text-slate-900 sm:text-5xl">
            Find the cause.
            <br />
            <span className="text-blue-700">Fix with confidence.</span>
          </h1>
          <p className="mt-5 max-w-xl text-[15px] leading-7 text-slate-600">
            RootRelay investigates live outages on the FastAPI demo stack, checks proposed fixes
            against deterministic evidence rules, pauses for target-specific approval on risky
            actions, and verifies recovery before closing.
          </p>
          <div className="mt-7 flex flex-wrap items-center gap-3">
            <Button
              variant="primary"
              className="!rounded-xl !px-5 !py-3 shadow-lg shadow-blue-100"
              onClick={onStartDemo}
            >
              <Play className="h-4 w-4" /> Start live demo
            </Button>
            <Button className="!rounded-xl !px-4 !py-3" onClick={() => onNavigate("guide")}>
              <BookOpen className="h-4 w-4" /> Simple guide
            </Button>
          </div>
          <div className="mt-5 flex items-center gap-2 text-xs text-slate-500">
            <CheckCircle2 className="h-4 w-4 text-emerald-500" />
            FastAPI + LangGraph backend · Gemini / TrueFoundry / Rule-based fallback
          </div>
        </div>

        <Card className="!overflow-hidden !rounded-3xl !p-0 shadow-xl shadow-slate-200/70">
          <div className="flex items-center justify-between border-b border-slate-200 px-6 py-4">
            <div className="flex items-center gap-2 font-semibold text-slate-900">
              <Activity className="h-4 w-4 text-blue-700" /> Demo service (shop-api)
            </div>
            <span className="rounded-full border border-slate-200 px-2.5 py-1 text-[11px] text-slate-500">
              Live telemetry
            </span>
          </div>
          <div className="grid grid-cols-3 gap-2 px-6 py-5">
            <div>
              <div className="text-xs text-slate-500">Release</div>
              <div className="mt-1.5 font-mono text-2xl font-bold text-slate-900">
                {activeVersion}
              </div>
            </div>
            <div>
              <div className="text-xs text-slate-500">Error rate</div>
              <div
                className={`mt-1.5 font-mono text-2xl font-bold ${
                  (curr?.error_rate ?? 0) >= 0.05 ? "text-rose-700" : "text-emerald-700"
                }`}
              >
                {((curr?.error_rate ?? 0) * 100).toFixed(1)}%
              </div>
            </div>
            <div>
              <div className="text-xs text-slate-500">Status</div>
              <div
                className={`mt-1.5 text-base font-bold ${
                  degraded ? "text-amber-700" : "text-emerald-700"
                }`}
              >
                {degraded ? "Degraded" : "Healthy"}
              </div>
            </div>
          </div>
          <div className="px-6 pb-1 text-xs font-medium text-slate-500">
            Error rate · recent window
          </div>
          <div className="h-32 px-3 pb-3">
            <ResponsiveContainer width="100%" height="100%">
              <AreaChart data={series.length ? series : [{ err: 0 }]}>
                <YAxis hide domain={[0, 100]} />
                <Area
                  type="monotone"
                  dataKey="err"
                  stroke="#0284c7"
                  strokeWidth={2}
                  fill="#0ea5e9"
                  fillOpacity={0.14}
                  isAnimationActive={false}
                />
              </AreaChart>
            </ResponsiveContainer>
          </div>
          <div className="border-t border-slate-200 bg-slate-50/70 px-6 py-4 text-xs text-slate-600">
            {latestIncident ? (
              <button
                onClick={() => onNavigate(`incident:${latestIncident.id}`)}
                className="flex w-full items-center justify-between font-medium text-blue-700 hover:underline"
              >
                <span>
                  Latest: {latestIncident.id} · {latestIncident.alert_name} ({latestIncident.status})
                </span>
                <ArrowRight className="h-3.5 w-3.5" />
              </button>
            ) : (
              <span>No incidents yet — click “Start live demo” to inject Scenario 1.</span>
            )}
          </div>
        </Card>
      </section>

      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {STEPS.map(({ icon: Icon, title, text }, i) => (
          <Card key={title}>
            <div className="flex items-center gap-2 text-blue-700">
              <span className="grid h-6 w-6 place-items-center rounded-full bg-blue-50 font-mono text-xs font-bold">
                {i + 1}
              </span>
              <Icon className="h-4 w-4" />
              <span className="font-semibold text-slate-900">{title}</span>
            </div>
            <p className="mt-2 text-xs leading-relaxed text-slate-600">{text}</p>
          </Card>
        ))}
      </section>

      <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        {FEATURES.map(({ icon: Icon, title, text }) => (
          <Card key={title} tone="sky">
            <div className="flex items-center gap-2 font-semibold text-slate-900">
              <Icon className="h-4 w-4 text-blue-700" />
              {title}
            </div>
            <p className="mt-2 text-xs leading-relaxed text-slate-600">{text}</p>
          </Card>
        ))}
      </section>
    </div>
  );
};
