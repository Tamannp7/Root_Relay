import React from "react";
import { ShieldAlert, X } from "lucide-react";
import type { EvidenceRecord } from "../types";

interface Props {
  evidence: EvidenceRecord | null;
  onClose: () => void;
}

export const EvidenceModal: React.FC<Props> = ({ evidence, onClose }) => {
  if (!evidence) return null;

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="w-full max-w-2xl overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-200 bg-slate-50 px-5 py-3.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <span className="rounded-md border border-sky-300 bg-sky-100 px-2.5 py-0.5 font-mono text-sm font-bold text-blue-800">
              {evidence.id}
            </span>
            <span className="font-mono text-sm font-semibold text-slate-800">{evidence.tool}</span>
            <span
              className={`rounded border px-2 py-0.5 text-xs font-semibold ${
                evidence.status === "ok"
                  ? "border-emerald-300 bg-emerald-50 text-emerald-700"
                  : "border-rose-300 bg-rose-50 text-rose-700"
              }`}
            >
              {evidence.status}
            </span>
            {evidence.untrusted && (
              <span className="inline-flex items-center gap-1 rounded border border-amber-300 bg-amber-50 px-2 py-0.5 text-xs font-semibold text-amber-800">
                <ShieldAlert className="h-3.5 w-3.5" />
                untrusted: true
              </span>
            )}
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-1 text-slate-500 hover:bg-slate-200 hover:text-slate-900"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <div className="max-h-[75vh] space-y-4 overflow-y-auto p-5">
          <div>
            <div className="mb-1 text-xs font-semibold uppercase tracking-wider text-slate-500">
              Summary
            </div>
            <div className="text-sm font-medium text-slate-900">{evidence.summary}</div>
          </div>

          <div className="grid grid-cols-1 gap-3 text-xs sm:grid-cols-2">
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
              <div className="mb-1 font-medium text-slate-500">Args</div>
              <pre className="whitespace-pre-wrap break-all font-mono text-slate-800">
                {JSON.stringify(evidence.args, null, 2)}
              </pre>
            </div>
            <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
              <div className="mb-1 font-medium text-slate-500">Collected At</div>
              <div className="font-mono text-slate-800">{evidence.collected_at}</div>
            </div>
          </div>

          <div>
            <div className="mb-1 text-xs font-semibold uppercase tracking-wider text-slate-500">
              Computed Facts (Deterministic)
            </div>
            <pre className="max-h-48 overflow-x-auto rounded-xl border border-slate-200 bg-slate-900 p-3 font-mono text-xs text-emerald-300">
              {JSON.stringify(evidence.facts, null, 2)}
            </pre>
          </div>

          {evidence.excerpt && evidence.excerpt.length > 0 && (
            <div>
              <div className="mb-1 text-xs font-semibold uppercase tracking-wider text-slate-500">
                Excerpt {evidence.untrusted ? "(Untrusted Data — Never Executed)" : ""}
              </div>
              <div className="max-h-48 space-y-1 overflow-y-auto rounded-xl border border-slate-200 bg-slate-950 p-3 font-mono text-xs text-slate-200">
                {evidence.excerpt.map((line, i) => (
                  <div key={i} className="break-all">
                    {line}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};
