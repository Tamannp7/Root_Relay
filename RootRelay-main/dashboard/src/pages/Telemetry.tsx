import React, { useEffect, useMemo, useState } from "react";
import { Database, GitCommitHorizontal, ScrollText, ServerCog, ShieldAlert } from "lucide-react";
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
import { fetchTelemetryLive } from "../api";
import type { TelemetryLiveResponse } from "../types";
import { Card, PageHeader, SectionTitle, Stat } from "../components/ui";

const MiniChart: React.FC<{
  data: { t: string; v: number }[];
  color: string;
  unit: string;
  max?: number;
  threshold?: number;
  label: string;
}> = ({ data, color, unit, max, threshold, label }) => (
  <div className="h-40">
    <ResponsiveContainer width="100%" height="100%">
      <LineChart data={data} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
        <CartesianGrid stroke="#e2e8f0" vertical={false} />
        <XAxis dataKey="t" stroke="#64748b" fontSize={10} />
        <YAxis
          domain={[0, max ?? "auto"]}
          stroke="#64748b"
          fontSize={10}
          width={44}
          tickFormatter={(v) => `${v}${unit}`}
        />
        <Tooltip
          formatter={(v: number) => [`${v}${unit}`, label]}
          contentStyle={{
            backgroundColor: "#0f172a",
            borderColor: "#334155",
            color: "#f8fafc",
            borderRadius: 8,
            fontSize: 12,
          }}
        />
        {threshold !== undefined && (
          <ReferenceLine y={threshold} stroke="#94a3b8" strokeDasharray="4 4" />
        )}
        <Line
          type="monotone"
          dataKey="v"
          stroke={color}
          strokeWidth={2}
          dot={false}
          isAnimationActive={false}
        />
      </LineChart>
    </ResponsiveContainer>
  </div>
);

export const Telemetry: React.FC = () => {
  const [data, setData] = useState<TelemetryLiveResponse | null>(null);
  const [filter, setFilter] = useState<"errors" | "all">("errors");

  useEffect(() => {
    const load = async () => {
      try {
        setData(await fetchTelemetryLive());
      } catch {
        // ignore transient error
      }
    };
    load();
    const timer = setInterval(load, 2500);
    return () => clearInterval(timer);
  }, []);

  const curr = data?.metrics?.current;
  const series = data?.metrics?.series || [];
  const errSeries = useMemo(
    () => series.map((p) => ({ t: p.ts.slice(11, 19), v: Number((p.error_rate * 100).toFixed(1)) })),
    [series]
  );
  const p95Series = useMemo(
    () => series.map((p) => ({ t: p.ts.slice(11, 19), v: p.p95_latency_ms })),
    [series]
  );
  const cpuSeries = useMemo(
    () => series.map((p) => ({ t: p.ts.slice(11, 19), v: p.cpu_pct })),
    [series]
  );
  const dbErrSeries = useMemo(
    () => series.map((p) => ({ t: p.ts.slice(11, 19), v: p.db_conn_errors_per_min })),
    [series]
  );

  const logs = useMemo(() => {
    const list = data?.logs || [];
    const filtered = filter === "errors" ? list.filter((l) => l.level === "ERROR" || l.status >= 500) : list;
    return [...filtered].reverse().slice(0, 40);
  }, [data, filter]);

  const activeFlags = [
    data?.releases?.active_version === "v2" ? "Faulty release v2 active" : null,
    data?.db_health && !data.db_health.up ? "Postgres unreachable" : null,
    (curr?.cpu_pct ?? 0) >= 85 ? "CPU saturation > 85%" : null,
    data?.logs_blind ? "Log query backend unavailable (logs_blind)" : null,
  ].filter(Boolean) as string[];

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Telemetry"
        title="What the agent can see"
        lead="Live signals from the FastAPI shop-api, mock deployer, and Postgres health checks — the exact inputs queried by RootRelay's 6 read-only tools."
      />

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <SectionTitle
            icon={<ServerCog className="h-4 w-4 text-blue-700" />}
            title="shop-api right now"
            hint="Rolling 10-second window (bounded by latest release/scale/DB transition)."
          />
          <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
            <Stat
              label="Active Version"
              value={data?.releases?.active_version || data?.health?.version || "v1"}
              tone={data?.releases?.active_version === "v2" ? "warn" : "ok"}
            />
            <Stat
              label="Error Rate"
              value={`${((curr?.error_rate ?? 0) * 100).toFixed(1)}%`}
              tone={(curr?.error_rate ?? 0) >= 0.05 ? "bad" : "ok"}
            />
            <Stat label="p95 Latency" value={`${(curr?.p95_latency_ms ?? 0).toFixed(1)} ms`} />
            <Stat
              label="CPU"
              value={`${(curr?.cpu_pct ?? 0).toFixed(1)}%`}
              tone={(curr?.cpu_pct ?? 0) >= 85 ? "warn" : "default"}
            />
          </div>
          {activeFlags.length > 0 && (
            <div className="mt-4 flex flex-wrap gap-2">
              {activeFlags.map((flag) => (
                <span
                  key={flag}
                  className="inline-flex items-center gap-1 rounded-full border border-rose-300 bg-rose-50 px-3 py-1 text-xs font-medium text-rose-800"
                >
                  <ShieldAlert className="h-3.5 w-3.5" /> {flag}
                </span>
              ))}
            </div>
          )}
        </Card>

        <Card>
          <SectionTitle
            icon={<Database className="h-4 w-4 text-blue-700" />}
            title="Database Health"
            hint="Direct SELECT 1 + active connections probe."
          />
          <div className="grid grid-cols-2 gap-3">
            <Stat
              label="Postgres"
              value={data?.db_health?.up ? "UP" : "DOWN"}
              tone={data?.db_health?.up ? "ok" : "bad"}
            />
            <Stat
              label="Ping"
              value={data?.db_health?.ping_ms != null ? `${data.db_health.ping_ms} ms` : "—"}
            />
            <Stat label="Connections" value={data?.db_health?.active_connections ?? 0} />
            <Stat label="Engine" value={data?.db_health?.engine || "sqlite"} />
          </div>
        </Card>
      </div>

      <div className="grid grid-cols-1 gap-5 md:grid-cols-2">
        <Card>
          <SectionTitle title="HTTP Error Rate (%)" hint="Recovery threshold < 1% dashed." />
          <MiniChart data={errSeries} color="#e11d48" unit="%" max={100} threshold={1} label="Error Rate" />
        </Card>
        <Card>
          <SectionTitle title="p95 Latency (ms)" hint="Recovery threshold <= 75 ms (1.5x 50ms baseline)." />
          <MiniChart data={p95Series} color="#0284c7" unit=" ms" threshold={75} label="p95 Latency" />
        </Card>
        <Card>
          <SectionTitle title="CPU Usage (%)" hint="scale_up requires >= 85% for 3+ min." />
          <MiniChart data={cpuSeries} color="#d97706" unit="%" max={100} threshold={85} label="CPU" />
        </Card>
        <Card>
          <SectionTitle title="DB Connection Errors / min" hint="restart_database passes if > 20/min or DB down." />
          <MiniChart data={dbErrSeries} color="#7c3aed" unit="/m" threshold={20} label="DB Errors" />
        </Card>
      </div>

      <div className="grid grid-cols-1 gap-5 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <ScrollText className="h-4 w-4 text-blue-700" />
              <h2 className="text-base font-semibold text-slate-900">Structured JSON Logs (Untrusted Data)</h2>
            </div>
            <div className="inline-flex rounded-lg border border-slate-200 bg-slate-50 p-0.5 text-xs">
              {(["errors", "all"] as const).map((f) => (
                <button
                  key={f}
                  onClick={() => setFilter(f)}
                  className={`rounded-md px-2.5 py-1 font-medium capitalize ${
                    filter === f ? "bg-white text-slate-900 shadow-sm" : "text-slate-500"
                  }`}
                >
                  {f}
                </button>
              ))}
            </div>
          </div>
          <div className="max-h-72 space-y-1.5 overflow-y-auto rounded-xl bg-slate-950 p-3 font-mono text-xs text-slate-200">
            {logs.length === 0 ? (
              <div className="text-slate-400">No matching logs yet.</div>
            ) : (
              logs.map((l, i) => (
                <div key={i} className="break-all">
                  <span className="text-slate-400">{l.ts.slice(11, 19)}</span>{" "}
                  <span className={l.level === "ERROR" ? "text-rose-400" : "text-emerald-400"}>
                    [{l.level}]
                  </span>{" "}
                  <span className="text-sky-300">{l.version}</span> {l.route} ({l.status}) :: {l.msg}
                </div>
              ))
            )}
          </div>
        </Card>

        <Card>
          <SectionTitle
            icon={<GitCommitHorizontal className="h-4 w-4 text-blue-700" />}
            title="Deploy History"
            hint="Latest releases & rollbacks from deployer."
          />
          <div className="space-y-2.5">
            {(data?.releases?.releases || []).map((r) => (
              <div key={r.id} className="rounded-xl border border-slate-200 bg-slate-50 p-3 text-xs">
                <div className="flex items-center justify-between font-mono font-semibold text-slate-900">
                  <span>
                    {r.version} ({r.kind || "deploy"})
                  </span>
                  <span className="text-slate-500">{r.deployed_at.slice(11, 19)}</span>
                </div>
                <div className="mt-1 text-slate-700">{r.commit_msg}</div>
                <div className="mt-0.5 text-slate-500">by {r.author}</div>
              </div>
            ))}
          </div>
        </Card>
      </div>
    </div>
  );
};
