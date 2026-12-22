import React, { useEffect, useState } from "react";
import { CheckCircle2, Cpu, Loader2, Sparkles, X, XCircle } from "lucide-react";
import { fetchLlmStatus, saveLlmConfig, testLlmConnection } from "../api";
import type { LlmStatusResponse } from "../types";
import { Button } from "./ui";

const PRESETS = [
  {
    label: "Gemini 4 Hydrogen",
    baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai/",
    model: "gemini-4-hydrogen",
  },
  {
    label: "Gemini 3.8 Flash",
    baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai/",
    model: "gemini-3.8-flash",
  },
  {
    label: "Gemini 3.5 Flash-Lite",
    baseUrl: "https://generativelanguage.googleapis.com/v1beta/openai/",
    model: "gemini-3.5-flash-lite",
  },
  {
    label: "TrueFoundry Gateway",
    baseUrl: "https://gateway.truefoundry.example/v1",
    model: "gemini-3.8-flash",
  },
  {
    label: "OpenAI",
    baseUrl: "https://api.openai.com/v1",
    model: "gpt-4o-mini",
  },
];

const MODES = [
  {
    key: "auto" as const,
    label: "This server's .env key",
    help: "Uses GEMINI_API_KEY or TrueFoundry LLM_BASE_URL configured on the backend.",
  },
  {
    key: "browser" as const,
    label: "Session API key",
    help: "Supply a Gemini, TrueFoundry, or OpenAI-compatible key for this running backend session.",
  },
  {
    key: "rules" as const,
    label: "Rule-based only",
    help: "No LLM calls — deterministic local reasoning for offline demos.",
  },
];

export const AiBadge: React.FC = () => {
  const [status, setStatus] = useState<LlmStatusResponse | null>(null);
  const [open, setOpen] = useState(false);

  const load = async () => {
    try {
      setStatus(await fetchLlmStatus());
    } catch {
      // backend may be starting
    }
  };

  useEffect(() => {
    load();
    const t = setInterval(load, 10000);
    return () => clearInterval(t);
  }, []);

  const live = Boolean(status?.configured);
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        title="Configure LLM or test Gemini / TrueFoundry connection"
        className={`inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1.5 font-medium transition-colors ${
          live
            ? "border-emerald-300 bg-emerald-50 text-emerald-800 hover:bg-emerald-100"
            : "border-slate-200 bg-white text-slate-700 hover:bg-slate-100"
        }`}
      >
        {live ? <Sparkles className="h-3.5 w-3.5 text-emerald-600" /> : <Cpu className="h-3.5 w-3.5 text-slate-500" />}
        <span>{live ? `LLM · ${status?.model}` : "Rule-based"}</span>
      </button>

      {open && (
        <AiSettingsModal
          initial={status}
          onClose={() => setOpen(false)}
          onSaved={(updated) => {
            setStatus(updated);
            setOpen(false);
          }}
        />
      )}
    </>
  );
};

const AiSettingsModal: React.FC<{
  initial: LlmStatusResponse | null;
  onClose: () => void;
  onSaved: (s: LlmStatusResponse) => void;
}> = ({ initial, onClose, onSaved }) => {
  const [mode, setMode] = useState<"auto" | "browser" | "rules">(initial?.runtime.mode || "auto");
  const [baseUrl, setBaseUrl] = useState(
    initial?.runtime.base_url || "https://generativelanguage.googleapis.com/v1beta/openai/"
  );
  const [model, setModel] = useState(initial?.runtime.model || initial?.model || "gemini-4-hydrogen");
  const [apiKey, setApiKey] = useState("");
  const [testing, setTesting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [testResult, setTestResult] = useState<{ ok: boolean; msg: string } | null>(null);

  const handleTest = async () => {
    setTesting(true);
    setTestResult(null);
    try {
      const res = await testLlmConnection({
        mode,
        base_url: baseUrl,
        model,
        api_key: apiKey,
      });
      if (res.ok) {
        setTestResult({
          ok: true,
          msg: `Connected to ${res.provider} (${res.model}) in ${res.latency_ms} ms`,
        });
      } else {
        setTestResult({ ok: false, msg: res.error || "Connection test failed" });
      }
    } catch (e) {
      setTestResult({ ok: false, msg: (e as Error).message });
    } finally {
      setTesting(false);
    }
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      const updated = await saveLlmConfig({
        mode,
        base_url: baseUrl,
        model,
        api_key: apiKey,
      });
      onSaved(updated);
    } catch (e) {
      setTestResult({ ok: false, msg: (e as Error).message });
    } finally {
      setSaving(false);
    }
  };

  const fieldCls =
    "w-full rounded-xl border border-slate-200 bg-white px-3 py-2 text-sm text-slate-900 focus:border-blue-500 focus:outline-none";

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4 backdrop-blur-sm"
      onClick={onClose}
    >
      <div
        className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-start justify-between gap-3">
          <div>
            <h2 className="text-lg font-bold text-slate-900">AI Reasoning Settings</h2>
            <p className="mt-1 text-xs text-slate-500">
              LLM plans tools, ranks causes, and proposes fixes. Gateway rules and verifier remain deterministic.
            </p>
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-1 text-slate-500 hover:bg-slate-100"
            aria-label="Close"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        <fieldset className="mt-5 space-y-2">
          <legend className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-500">
            Reasoner Mode
          </legend>
          {MODES.map((m) => (
            <label
              key={m.key}
              className={`flex cursor-pointer gap-3 rounded-xl border p-3 ${
                mode === m.key ? "border-blue-400 bg-blue-50" : "border-slate-200 hover:bg-slate-50"
              }`}
            >
              <input
                type="radio"
                name="llm-mode"
                className="mt-1"
                checked={mode === m.key}
                onChange={() => setMode(m.key)}
              />
              <span>
                <span className="block text-sm font-medium text-slate-900">
                  {m.label}
                  {m.key === "auto" && (
                    <span
                      className={`ml-2 rounded-full px-2 py-0.5 text-[11px] font-medium ${
                        initial?.configured
                          ? "bg-emerald-100 text-emerald-800"
                          : "bg-slate-100 text-slate-600"
                      }`}
                    >
                      {initial?.configured ? `ready · ${initial.model}` : "no key in .env"}
                    </span>
                  )}
                </span>
                <span className="mt-0.5 block text-xs text-slate-600">{m.help}</span>
              </span>
            </label>
          ))}
        </fieldset>

        {mode === "browser" && (
          <div className="mt-4 space-y-3">
            <div className="flex flex-wrap gap-1.5">
              {PRESETS.map((p) => (
                <button
                  key={p.label}
                  type="button"
                  onClick={() => {
                    setBaseUrl(p.baseUrl);
                    setModel(p.model);
                  }}
                  className={`rounded-full border px-2.5 py-1 text-xs ${
                    baseUrl === p.baseUrl
                      ? "border-blue-400 bg-blue-50 text-blue-800"
                      : "border-slate-200 text-slate-700 hover:bg-slate-50"
                  }`}
                >
                  {p.label}
                </button>
              ))}
            </div>
            <label className="block">
              <span className="mb-1 block text-xs font-semibold text-slate-700">
                OpenAI-compatible Base URL
              </span>
              <input
                className={fieldCls}
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                placeholder="https://generativelanguage.googleapis.com/v1beta/openai/"
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs font-semibold text-slate-700">Model</span>
              <input
                className={fieldCls}
                value={model}
                onChange={(e) => setModel(e.target.value)}
              />
            </label>
            <label className="block">
              <span className="mb-1 block text-xs font-semibold text-slate-700">
                API Key (Gemini AIza... or TrueFoundry token)
              </span>
              <input
                className={fieldCls}
                type="password"
                autoComplete="off"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder="AIza..."
              />
            </label>
          </div>
        )}

        {testResult && (
          <div
            className={`mt-4 flex items-start gap-2 rounded-xl p-3 text-sm ${
              testResult.ok ? "bg-emerald-50 text-emerald-900" : "bg-rose-50 text-rose-900"
            }`}
          >
            {testResult.ok ? (
              <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-emerald-600" />
            ) : (
              <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-rose-600" />
            )}
            <span className="break-words text-xs">{testResult.msg}</span>
          </div>
        )}

        <div className="mt-6 flex flex-wrap items-center justify-between gap-2">
          <Button
            size="sm"
            variant="ghost"
            onClick={handleTest}
            disabled={testing || mode === "rules"}
          >
            {testing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : null} Test connection
          </Button>
          <div className="flex gap-2">
            <Button size="sm" variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button size="sm" variant="primary" onClick={handleSave} disabled={saving}>
              {saving ? "Saving..." : "Save"}
            </Button>
          </div>
        </div>
        <p className="mt-3 text-[11px] text-slate-500">
          Applies to the next incident started. Active incidents keep their checkpointed reasoner.
        </p>
      </div>
    </div>
  );
};
