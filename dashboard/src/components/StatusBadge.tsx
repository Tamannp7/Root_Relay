import React from "react";
import type { GateDecisionType, IncidentStatus } from "../types";

const STATUS_STYLES: Record<IncidentStatus, string> = {
  investigating: "bg-sky-100 text-blue-800 border-sky-300",
  awaiting_approval: "bg-amber-100 text-amber-800 border-amber-300 animate-pulse",
  executing: "bg-indigo-100 text-indigo-800 border-indigo-300",
  verifying: "bg-violet-100 text-violet-800 border-violet-300",
  resolved: "bg-emerald-100 text-emerald-800 border-emerald-300",
  escalated: "bg-rose-100 text-rose-800 border-rose-300",
};

const GATE_STYLES: Record<GateDecisionType, string> = {
  ALLOW: "bg-emerald-100 text-emerald-800 border-emerald-300",
  NEEDS_APPROVAL: "bg-amber-100 text-amber-800 border-amber-300",
  BLOCK: "bg-rose-100 text-rose-800 border-rose-300",
};

export const StatusBadge: React.FC<{ status: IncidentStatus }> = ({ status }) => (
  <span
    className={`inline-flex items-center px-2.5 py-0.5 rounded-full text-xs font-semibold border uppercase tracking-wide ${
      STATUS_STYLES[status] || "bg-slate-100 text-slate-700 border-slate-300"
    }`}
  >
    {status.replace("_", " ")}
  </span>
);

export const GateBadge: React.FC<{ decision: GateDecisionType; size?: "sm" | "lg" }> = ({
  decision,
  size = "sm",
}) => (
  <span
    className={`inline-flex items-center rounded-md border font-bold uppercase tracking-wider ${
      size === "lg" ? "px-3 py-1 text-xs" : "px-2.5 py-0.5 text-[11px]"
    } ${GATE_STYLES[decision] || "bg-slate-100 text-slate-700 border-slate-300"}`}
  >
    {decision}
  </span>
);
