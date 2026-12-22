import React from "react";

export const Card: React.FC<{
  children: React.ReactNode;
  className?: string;
  tone?: "default" | "sky" | "amber" | "rose";
}> = ({ children, className = "", tone = "default" }) => {
  const tones = {
    default: "border-slate-200 bg-white",
    sky: "border-sky-300 bg-blue-50/60",
    amber: "border-amber-300 bg-amber-50/70",
    rose: "border-rose-300 bg-rose-50/70",
  };
  return (
    <div className={`rounded-2xl border p-5 shadow-sm shadow-slate-200/70 ${tones[tone]} ${className}`}>
      {children}
    </div>
  );
};

export const Button: React.FC<
  React.ButtonHTMLAttributes<HTMLButtonElement> & {
    variant?: "default" | "primary" | "ghost" | "danger" | "emerald";
    size?: "sm" | "md";
  }
> = ({ variant = "default", size = "md", className = "", children, ...rest }) => {
  const variants = {
    default: "border border-slate-200 bg-white text-slate-800 hover:bg-slate-50",
    primary: "border border-blue-700 bg-blue-700 text-white hover:bg-blue-800",
    emerald: "border border-emerald-600 bg-emerald-600 text-white hover:bg-emerald-700",
    danger: "border border-rose-600 bg-rose-600 text-white hover:bg-rose-700",
    ghost: "border border-transparent bg-transparent text-slate-700 hover:bg-slate-100",
  };
  const sizes = {
    sm: "px-3 py-1.5 text-xs",
    md: "px-4 py-2 text-sm",
  };
  return (
    <button
      {...rest}
      className={`inline-flex items-center justify-center gap-1.5 rounded-xl font-medium transition-colors disabled:cursor-not-allowed disabled:opacity-50 ${variants[variant]} ${sizes[size]} ${className}`}
    >
      {children}
    </button>
  );
};

export const PageHeader: React.FC<{
  eyebrow: string;
  title: string;
  lead: string;
}> = ({ eyebrow, title, lead }) => (
  <div>
    <div className="text-xs font-semibold uppercase tracking-wider text-blue-700">{eyebrow}</div>
    <h1 className="mt-1 text-2xl font-bold tracking-tight text-slate-900 sm:text-3xl">{title}</h1>
    <p className="mt-1.5 max-w-3xl text-sm leading-relaxed text-slate-600">{lead}</p>
  </div>
);

export const SectionTitle: React.FC<{
  icon?: React.ReactNode;
  title: string;
  hint?: string;
}> = ({ icon, title, hint }) => (
  <div className="mb-4">
    <div className="flex items-center gap-2">
      {icon}
      <h2 className="text-base font-semibold text-slate-900">{title}</h2>
    </div>
    {hint && <p className="mt-0.5 text-xs text-slate-500">{hint}</p>}
  </div>
);

export const Stat: React.FC<{
  label: string;
  value: string | number;
  tone?: "default" | "ok" | "warn" | "bad";
}> = ({ label, value, tone = "default" }) => {
  const color =
    tone === "ok"
      ? "text-emerald-700"
      : tone === "warn"
      ? "text-amber-700"
      : tone === "bad"
      ? "text-rose-700"
      : "text-slate-900";
  return (
    <div className="rounded-xl border border-slate-200 bg-slate-50/70 px-3.5 py-2.5">
      <div className="text-[11px] font-medium text-slate-500">{label}</div>
      <div className={`mt-1 font-mono text-base font-bold ${color}`}>{value}</div>
    </div>
  );
};

export const EvChip: React.FC<{
  id: string;
  tone?: "ok" | "bad" | "neutral";
  onClick?: () => void;
}> = ({ id, tone = "neutral", onClick }) => {
  const styles = {
    ok: "border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100",
    bad: "border-rose-300 bg-rose-50 text-rose-800 hover:bg-rose-100",
    neutral: "border-sky-300 bg-sky-50 text-blue-800 hover:bg-sky-100",
  };
  return (
    <button
      type="button"
      onClick={onClick}
      className={`rounded-md border px-2 py-0.5 font-mono text-xs font-medium transition-colors ${styles[tone]}`}
    >
      {id}
    </button>
  );
};

export function clockTime(iso?: string | null): string {
  if (!iso) return "—";
  try {
    return new Date(iso).toLocaleTimeString([], {
      hour12: false,
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
    });
  } catch {
    return iso.slice(11, 19);
  }
}

export function downloadText(content: string, filename: string, mime: string): void {
  const blob = new Blob([content], { type: mime });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}
