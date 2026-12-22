import React, { useEffect, useState } from "react";
import {
  Activity,
  BookOpen,
  Cpu,
  Gauge,
  Home,
  LayoutDashboard,
  Monitor,
  Scale,
  ShieldCheck,
  Zap,
} from "lucide-react";
import {
  fetchIncidents,
  fetchLiveMetrics,
  fetchSettings,
  resetDemoStack,
  runScenario,
  updateSettings,
} from "./api";
import { AiBadge } from "./components/AiSettings";
import { Console } from "./pages/Console";
import { Evaluation } from "./pages/Evaluation";
import { Guide } from "./pages/Guide";
import { IncidentDetail } from "./pages/IncidentDetail";
import { Overview } from "./pages/Overview";
import { Policy } from "./pages/Policy";
import { Telemetry } from "./pages/Telemetry";
import type { IncidentSummary, LiveMetricsResponse } from "./types";

type PageKey = "overview" | "console" | "incident" | "telemetry" | "policy" | "eval" | "guide";

export const App: React.FC = () => {
  const [page, setPage] = useState<PageKey>("overview");
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [incidents, setIncidents] = useState<IncidentSummary[]>([]);
  const [liveMetrics, setLiveMetrics] = useState<LiveMetricsResponse | null>(null);
  const [projector, setProjector] = useState(false);
  const [pace, setPace] = useState<"fast" | "realtime">("fast");
  const [moreOpen, setMoreOpen] = useState(false);

  const refreshAll = async () => {
    try {
      const [list, live] = await Promise.all([fetchIncidents(), fetchLiveMetrics()]);
      setIncidents(list);
      setLiveMetrics(live);
    } catch {
      // backend starting
    }
  };

  useEffect(() => {
    refreshAll();
    fetchSettings()
      .then((s) => setPace(s.pace))
      .catch(() => {});
    const timer = setInterval(refreshAll, 2500);
    return () => clearInterval(timer);
  }, []);

  const navigate = (target: string) => {
    setMoreOpen(false);
    if (target.startsWith("incident:")) {
      const id = target.split(":")[1];
      setSelectedId(id);
      setPage("incident");
      return;
    }
    setSelectedId(null);
    setPage(target as PageKey);
  };

  const handleRunScenario = async (name: string) => {
    const res = await runScenario(name);
    await refreshAll();
    setSelectedId(res.incident_id);
    setPage("incident");
  };

  const handleResetStack = async () => {
    await resetDemoStack();
    await refreshAll();
  };

  const handlePace = async (next: "fast" | "realtime") => {
    setPace(next);
    try {
      await updateSettings(next);
    } catch {
      // ignore
    }
  };

  const waiting = incidents.filter((i) => i.status === "awaiting_approval").length;
  const curr = liveMetrics?.metrics?.current;
  const activeVersion = liveMetrics?.releases?.active_version || liveMetrics?.health?.version || "v1";
  const activeNav = page === "incident" ? "console" : page;

  return (
    <div className={`min-h-screen bg-slate-50 text-slate-900 ${projector ? "projector-mode" : ""}`}>
      <header className="sticky top-0 z-30 border-b border-slate-200 bg-white/95 shadow-sm backdrop-blur-md">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center gap-x-5 gap-y-3 px-5 py-3 sm:px-8">
          <button
            onClick={() => navigate("overview")}
            className="flex items-center gap-2.5 text-left"
          >
            <div className="grid h-9 w-9 place-items-center rounded-xl border border-sky-300 bg-blue-50 text-blue-700">
              <ShieldCheck className="h-5 w-5" />
            </div>
            <div className="leading-tight">
              <div className="text-[15px] font-bold tracking-tight text-slate-900">RootRelay</div>
              <div className="text-[11px] text-slate-500">Evidence-gated incident response</div>
            </div>
          </button>

          <nav className="flex flex-wrap items-center gap-1 rounded-xl border border-slate-200 bg-slate-50 p-1">
            {[
              { key: "overview", label: "Overview", icon: <Home className="h-4 w-4" /> },
              { key: "console", label: "Console", icon: <LayoutDashboard className="h-4 w-4" /> },
              { key: "guide", label: "Guide", icon: <BookOpen className="h-4 w-4" /> },
            ].map((item) => (
              <button
                key={item.key}
                onClick={() => navigate(item.key)}
                className={`inline-flex items-center gap-1.5 rounded-lg px-3 py-1.5 text-sm font-medium transition-colors ${
                  activeNav === item.key
                    ? "bg-white text-blue-700 shadow-sm ring-1 ring-slate-200"
                    : "text-slate-600 hover:bg-white hover:text-slate-900"
                }`}
              >
                {item.icon}
                {item.label}
                {item.key === "console" && waiting > 0 && (
                  <span className="rounded-full bg-amber-400 px-1.5 text-xs font-bold text-slate-950">
                    {waiting}
                  </span>
                )}
              </button>
            ))}

            <div className="relative">
              <button
                type="button"
                onClick={() => setMoreOpen(!moreOpen)}
                className={`rounded-lg px-3 py-1.5 text-sm font-medium ${
                  ["telemetry", "policy", "eval"].includes(activeNav)
                    ? "bg-blue-50 text-blue-700"
                    : "text-slate-600 hover:bg-white hover:text-slate-900"
                }`}
              >
                More ▾
              </button>
              {moreOpen && (
                <div className="absolute left-0 top-full z-50 mt-2 w-48 rounded-xl border border-slate-200 bg-white p-1.5 shadow-xl">
                  {[
                    { key: "telemetry", label: "Telemetry", icon: <Gauge className="h-4 w-4" /> },
                    { key: "policy", label: "Policy Gateway", icon: <Scale className="h-4 w-4" /> },
                    { key: "eval", label: "Evaluation", icon: <Cpu className="h-4 w-4" /> },
                  ].map((m) => (
                    <button
                      key={m.key}
                      onClick={() => navigate(m.key)}
                      className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm text-slate-800 hover:bg-slate-100"
                    >
                      {m.icon}
                      {m.label}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </nav>

          <div className="ml-auto flex flex-wrap items-center gap-2 text-xs">
            <span className="hidden items-center gap-1.5 rounded-lg border border-slate-200 bg-white px-2.5 py-1.5 text-slate-700 xl:inline-flex">
              <Activity className="h-3.5 w-3.5 text-blue-700" />
              shop-api {activeVersion} · {((curr?.error_rate ?? 0) * 100).toFixed(0)}% err
            </span>

            <AiBadge />

            <div className="inline-flex rounded-lg border border-slate-200 bg-white p-0.5">
              {(["fast", "realtime"] as const).map((mode) => (
                <button
                  key={mode}
                  onClick={() => handlePace(mode)}
                  title={
                    mode === "fast"
                      ? "3s verification windows (quick demo)"
                      : "10s verification windows (per spec)"
                  }
                  className={`inline-flex items-center gap-1 rounded-md px-2 py-1 font-medium ${
                    pace === mode ? "bg-slate-200 text-slate-900" : "text-slate-500 hover:text-slate-800"
                  }`}
                >
                  {mode === "fast" && <Zap className="h-3.5 w-3.5" />}
                  {mode === "fast" ? "Fast" : "Real-time"}
                </button>
              ))}
            </div>

            <button
              onClick={() => setProjector(!projector)}
              className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 font-medium ${
                projector
                  ? "border-blue-400 bg-blue-50 text-blue-700"
                  : "border-slate-200 bg-white text-slate-700 hover:bg-slate-100"
              }`}
            >
              <Monitor className="h-3.5 w-3.5" />
              <span className="hidden sm:inline">Projector</span>
            </button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl px-5 py-7 sm:px-8">
        {page === "overview" && (
          <Overview
            liveMetrics={liveMetrics}
            latestIncident={incidents[0]}
            onStartDemo={() => handleRunScenario("bad_deploy")}
            onNavigate={navigate}
          />
        )}
        {page === "console" && (
          <Console
            incidents={incidents}
            liveMetrics={liveMetrics}
            onSelectIncident={(id) => navigate(`incident:${id}`)}
            onRunScenario={handleRunScenario}
            onResetStack={handleResetStack}
            onRefresh={refreshAll}
          />
        )}
        {page === "incident" && selectedId && (
          <IncidentDetail
            incidentId={selectedId}
            liveMetrics={liveMetrics}
            onBack={() => navigate("console")}
          />
        )}
        {page === "telemetry" && <Telemetry />}
        {page === "policy" && (
          <Policy incidents={incidents} onGoConsole={() => navigate("console")} />
        )}
        {page === "eval" && <Evaluation />}
        {page === "guide" && (
          <Guide
            onStartDemo={() => handleRunScenario("bad_deploy")}
            onNavigate={navigate}
          />
        )}
      </main>
    </div>
  );
};

export default App;
