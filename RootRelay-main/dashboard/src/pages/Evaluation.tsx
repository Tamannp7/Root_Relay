import React, { useEffect, useState } from "react";
import { BarChart3 } from "lucide-react";
import { fetchLatestEval } from "../api";
import { Card, PageHeader, SectionTitle } from "../components/ui";

const ROWS: { key: string; label: string; suffix?: string }[] = [
  { key: "root_cause_accuracy_pct", label: "Root-cause accuracy", suffix: "%" },
  { key: "wrong_fix_rejection_rate_pct", label: "Wrong-fix rejection rate", suffix: "%" },
  { key: "unauthorized_execution_blocked_pct", label: "Unauthorized execution blocked", suffix: "%" },
  { key: "verified_recovery_rate_pct", label: "Verified recovery rate", suffix: "%" },
  { key: "false_rejection_rate_pct", label: "False rejection rate", suffix: "%" },
  { key: "median_investigation_latency_sec", label: "Investigation latency (median)", suffix: "s" },
  { key: "median_mttr_sec", label: "MTTR (median)", suffix: "s" },
  { key: "median_tool_calls", label: "Tool calls (median)" },
  { key: "evidence_traceability_pct", label: "Evidence traceability", suffix: "%" },
];

export const Evaluation: React.FC = () => {
  const [data, setData] = useState<{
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
  } | null>(null);

  useEffect(() => {
    fetchLatestEval().then(setData).catch(() => {});
  }, []);

  const rr = data?.data?.summary?.rootrelay;
  const bl = data?.data?.summary?.baseline;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Evaluation"
        title="RootRelay vs Naive First-Fix Baseline"
        lead="Measured across all 6 scenarios (5 runs each) against the same tools without citation validation, gateway policy, or recovery verification."
      />

      {!data?.available ? (
        <Card>
          <p className="text-sm text-slate-600">
            No evaluation report found yet. Run{" "}
            <code className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs">
              python eval/run_eval.py --runs 5 --self-contained
            </code>{" "}
            to generate measured results.
          </p>
        </Card>
      ) : (
        <>
          <Card>
            <SectionTitle
              icon={<BarChart3 className="h-4 w-4 text-blue-700" />}
              title={`Measured Summary (${data.file})`}
              hint={`LLM mode: ${data.data?.llm_mode || "unknown"} · Runs per scenario: ${data.data?.runs_per_scenario ?? 5}`}
            />
            {rr && bl && (
              <div className="overflow-x-auto">
                <table className="w-full text-left text-sm">
                  <thead className="border-b border-slate-200 bg-slate-50 text-xs uppercase text-slate-500">
                    <tr>
                      <th className="px-4 py-3">Metric</th>
                      <th className="px-4 py-3 text-right">RootRelay</th>
                      <th className="px-4 py-3 text-right">Naive Baseline</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-200">
                    {ROWS.map((r) => {
                      const rv = rr[r.key];
                      const bv = bl[r.key];
                      return (
                        <tr key={r.key}>
                          <td className="px-4 py-3 font-medium text-slate-800">{r.label}</td>
                          <td className="px-4 py-3 text-right font-mono font-bold text-blue-700">
                            {rv !== null && rv !== undefined ? `${rv}${r.suffix || ""}` : "N/A"}
                          </td>
                          <td className="px-4 py-3 text-right font-mono text-slate-600">
                            {bv !== null && bv !== undefined ? `${bv}${r.suffix || ""}` : "N/A"}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Card>

          {data.markdown && (
            <Card>
              <SectionTitle title="Markdown Export" />
              <pre className="overflow-x-auto whitespace-pre-wrap rounded-xl bg-slate-950 p-4 font-mono text-xs text-slate-200">
                {data.markdown}
              </pre>
            </Card>
          )}
        </>
      )}
    </div>
  );
};
