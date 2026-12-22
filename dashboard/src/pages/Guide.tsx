import React from "react";
import { ArrowRight, FileCheck2, GitBranch, Play, ShieldCheck, UserCheck } from "lucide-react";
import { Button, Card, PageHeader } from "../components/ui";

const STEPS = [
  {
    title: "1. Start a scenario",
    description: "Open the Console and inject Bad Deploy (v2) or Missing Evidence to trigger a real FastAPI outage.",
    target: "console",
    cta: "Open Console",
  },
  {
    title: "2. Watch the live timeline",
    description: "LangGraph streams each read-only tool call (EV-xxx) and tags LLM vs Rules reasoning live over SSE.",
    target: "console",
    cta: "Inspect Timeline",
  },
  {
    title: "3. Inspect blocked wrong fixes",
    description: "In Bad Deploy, restart_database is blocked deterministically because check_db_health shows DB up.",
    target: "policy",
    cta: "Open Policy Playground",
  },
  {
    title: "4. Approve & verify 3 clean windows",
    description: "Approve rollback_deployment with your name & RBAC role, then watch the 3-window recovery chart drop below 1%.",
    target: "telemetry",
    cta: "View Live Telemetry",
  },
];

const FEATURES = [
  { icon: GitBranch, name: "Evidence-led diagnosis", where: "Incident detail", desc: "Compares deploy, database, and CPU evidence with clickable EV-xxx chips." },
  { icon: ShieldCheck, name: "Wrong-fix prevention", where: "Incident detail / Policy", desc: "Zero-LLM rules block unsupported or unauthorized actions regardless of log text." },
  { icon: UserCheck, name: "Target-specific approval", where: "Incident detail", desc: "Pauses LangGraph via interrupt() with a SHA-256 token bound to action, target, and evidence." },
  { icon: FileCheck2, name: "Executed != recovered", where: "Incident detail", desc: "Requires 3 consecutive clean health + error_rate + latency windows before resolving." },
];

export const Guide: React.FC<{
  onStartDemo: () => void;
  onNavigate: (page: string) => void;
}> = ({ onStartDemo, onNavigate }) => (
  <div className="mx-auto max-w-5xl space-y-8">
    <PageHeader
      eyebrow="Guide"
      title="How to demo RootRelay in 5 minutes"
      lead="A concise walkthrough of the stage demo flow and where every safety mechanism lives."
    />

    <Card tone="sky">
      <div className="flex flex-wrap items-center justify-between gap-4">
        <div>
          <h2 className="text-lg font-bold text-slate-900">Try the primary demo (Scenario 1)</h2>
          <p className="mt-1 text-sm text-slate-600">
            Inject a broken v2 release, watch DB restart get blocked, approve the rollback, and verify recovery.
          </p>
        </div>
        <Button variant="primary" onClick={onStartDemo}>
          <Play className="h-4 w-4" /> Start Bad Deploy
        </Button>
      </div>
    </Card>

    <div className="grid gap-4 md:grid-cols-2">
      {STEPS.map((s) => (
        <Card key={s.title}>
          <h3 className="font-semibold text-slate-900">{s.title}</h3>
          <p className="mt-1.5 text-sm leading-relaxed text-slate-600">{s.description}</p>
          <button
            onClick={() => onNavigate(s.target)}
            className="mt-3 inline-flex items-center gap-1 text-xs font-semibold text-blue-700 hover:underline"
          >
            {s.cta} <ArrowRight className="h-3.5 w-3.5" />
          </button>
        </Card>
      ))}
    </div>

    <div className="grid gap-4 md:grid-cols-2">
      {FEATURES.map(({ icon: Icon, name, where, desc }) => (
        <Card key={name}>
          <div className="flex items-center gap-2 font-semibold text-slate-900">
            <Icon className="h-4 w-4 text-blue-700" /> {name}
          </div>
          <p className="mt-1.5 text-sm text-slate-600">{desc}</p>
          <div className="mt-2 text-xs text-slate-500">Where: {where}</div>
        </Card>
      ))}
    </div>
  </div>
);
