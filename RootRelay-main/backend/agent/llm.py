from __future__ import annotations

import json
import os
import re
import threading
import time
from typing import Any, Type, TypeVar

from openai import OpenAI
from pydantic import BaseModel

from backend.agent.prompts import (
    PLAN_SYSTEM_PROMPT,
    PROPOSE_SYSTEM_PROMPT,
    RANK_SYSTEM_PROMPT,
    build_plan_prompt,
    build_propose_prompt,
    build_rank_prompt,
)
from backend.agent.schemas import (
    Hypothesis,
    ProposeActionOutput,
    RankHypothesesOutput,
    ToolPlanOutput,
)
from backend.evidence.schema import EvidenceRecord


T = TypeVar("T", bound=BaseModel)

GEMINI_OPENAI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"
DEFAULT_OPENAI_BASE_URL = "https://api.openai.com/v1"
DEFAULT_GEMINI_MODEL = "gemini-4-hydrogen"
FALLBACK_GEMINI_MODEL = "gemini-3.8-flash"
GEMINI_MODEL_CHAIN = (DEFAULT_GEMINI_MODEL, FALLBACK_GEMINI_MODEL)
RETIRED_GEMINI_ENV_MODELS = {"gemini-2.5-flash", "gemini-2.0-flash", "gemini-1.5-flash"}
GEMINI_REASONING_EFFORT_VALUES = {"minimal", "low", "medium", "high", "xhigh"}
DEFAULT_GEMINI_REASONING_EFFORT = "auto"  # "low" for tool planning, "medium" for RCA & action proposal
DEFAULT_OPENAI_MODEL = "gpt-4o-mini"


class LLMFailSafeError(RuntimeError):
    """Raised when an LLM call fails or yields invalid JSON after retry."""


_runtime_lock = threading.RLock()
_runtime_llm_override: dict[str, Any] = {
    "mode": "auto",  # auto | browser | rules
    "base_url": "",
    "model": "",
    "api_key": "",
}
_resolved_gemini_models: dict[tuple[str, str], str] = {}


def _gemini_cache_key(base_url: str, api_key: str) -> tuple[str, str]:
    return (base_url.rstrip("/"), api_key[:16])


def clear_gemini_model_cache() -> None:
    """Clear the cached Hydrogen -> 3.8 Flash availability resolution."""
    with _runtime_lock:
        _resolved_gemini_models.clear()


def _record_resolved_gemini_model(base_url: str, api_key: str, model_id: str) -> None:
    if not api_key:
        return
    with _runtime_lock:
        _resolved_gemini_models[_gemini_cache_key(base_url, api_key)] = model_id


def set_runtime_llm_config(
    mode: str = "auto",
    base_url: str = "",
    model: str = "",
    api_key: str = "",
) -> dict[str, Any]:
    with _runtime_lock:
        _runtime_llm_override["mode"] = mode if mode in {"auto", "browser", "rules"} else "auto"
        _runtime_llm_override["base_url"] = base_url.strip()
        _runtime_llm_override["model"] = model.strip()
        _runtime_llm_override["api_key"] = api_key.strip()
        _resolved_gemini_models.clear()
        return get_runtime_llm_config()


def get_runtime_llm_config() -> dict[str, Any]:
    with _runtime_lock:
        return {
            "mode": _runtime_llm_override["mode"],
            "base_url": _runtime_llm_override["base_url"],
            "model": _runtime_llm_override["model"],
            "has_runtime_key": bool(_runtime_llm_override["api_key"]),
        }


def extract_json_object(raw: str) -> Any:
    """Extract JSON from fenced blocks or prose-wrapped responses."""
    text = raw.strip()
    match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, flags=re.IGNORECASE)
    src = match.group(1).strip() if match else text
    try:
        return json.loads(src)
    except json.JSONDecodeError:
        start = src.find("{")
        end = src.rfind("}")
        if start >= 0 and end > start:
            return json.loads(src[start : end + 1])
        raise


def sanitize_proposal_output(prop: ProposeActionOutput) -> ProposeActionOutput:
    """Keep only known executor parameters in safe bounded ranges."""
    clean_params: dict[str, Any] = {}
    raw = prop.params or {}
    if prop.action == "scale_up":
        try:
            w = round(float(raw.get("workers", 2)))
        except Exception:
            w = 2
        clean_params["workers"] = max(2, min(4, int(w)))
    elif prop.action == "rollback_deployment" and isinstance(raw.get("target_version"), str):
        clean_params["target_version"] = raw["target_version"].strip()[:20]

    return prop.model_copy(
        update={
            "action": prop.action.strip()[:60],
            "target": prop.target.strip()[:60],
            "params": clean_params,
            "evidence_ids": [eid.strip() for eid in prop.evidence_ids if isinstance(eid, str) and eid.strip()][:8],
            "expected_impact": (prop.expected_impact or "Not stated").strip()[:240],
            "reason": (prop.reason or "").strip()[:240],
        }
    )


class RootRelayLLMClient:
    """OpenAI-compatible LLM wrapper supporting Gemini API keys, TrueFoundry AI Gateway, and local fallback."""

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        api_key: str | None = None,
        provider: str | None = None,
        timeout_sec: float | None = None,
    ) -> None:
        with _runtime_lock:
            rt = dict(_runtime_llm_override)

        env_provider = os.getenv("LLM_PROVIDER", "auto").lower()
        if provider is not None:
            self.provider = provider.lower()
        elif rt["mode"] == "rules":
            self.provider = "mock"
        elif rt["mode"] == "browser" and rt["api_key"]:
            self.provider = "auto"
        else:
            self.provider = env_provider

        self.timeout_sec = float(
            timeout_sec if timeout_sec is not None else os.getenv("AGENT_LLM_TIMEOUT_SEC", "45")
        )
        raw_effort = (os.getenv("GEMINI_REASONING_EFFORT") or DEFAULT_GEMINI_REASONING_EFFORT).strip().lower()
        self.reasoning_effort_mode = raw_effort if (raw_effort in GEMINI_REASONING_EFFORT_VALUES or raw_effort in {"auto", "adaptive", "default"}) else DEFAULT_GEMINI_REASONING_EFFORT

        env_llm_key = os.getenv("LLM_API_KEY", "").strip()
        env_gemini_key = (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or "").strip()
        if api_key is not None:
            raw_key = api_key.strip()
        elif rt["mode"] == "browser" and rt["api_key"]:
            raw_key = rt["api_key"]
        else:
            raw_key = env_llm_key or env_gemini_key

        self._api_keys = [k.strip() for k in raw_key.split(",") if k.strip()]
        self.api_key = self._api_keys[0] if self._api_keys else ""

        env_base = os.getenv("LLM_BASE_URL", "").strip()
        if base_url is not None:
            raw_base = base_url.strip()
        elif rt["mode"] == "browser" and rt["base_url"]:
            raw_base = rt["base_url"]
        else:
            raw_base = env_base

        env_model = (os.getenv("LLM_MODEL") or os.getenv("GEMINI_MODEL") or "").strip()
        model_from_env = False
        if model is not None:
            raw_model = model.strip()
        elif rt["mode"] == "browser" and rt["model"]:
            raw_model = rt["model"]
        else:
            raw_model = env_model
            model_from_env = bool(raw_model)

        custom_non_openai_base = bool(raw_base and raw_base.rstrip("/") != DEFAULT_OPENAI_BASE_URL)
        looks_like_gemini_key = self.api_key.startswith("AIza") or (
            bool(env_gemini_key) and not env_llm_key and rt["mode"] != "browser"
        )

        self.is_gemini = False
        self._auto_fallback = False
        if self.provider == "gemini" or (
            self.provider == "auto" and not custom_non_openai_base and looks_like_gemini_key
        ):
            self.is_gemini = True
            self.base_url = raw_base if custom_non_openai_base else GEMINI_OPENAI_BASE_URL
            if (
                not raw_model
                or raw_model in {"auto", DEFAULT_OPENAI_MODEL}
                or (model_from_env and raw_model in RETIRED_GEMINI_ENV_MODELS)
            ):
                self._base_model = DEFAULT_GEMINI_MODEL
            else:
                self._base_model = raw_model
            self._auto_fallback = self._base_model == DEFAULT_GEMINI_MODEL
        else:
            self.base_url = raw_base or DEFAULT_OPENAI_BASE_URL
            self._base_model = raw_model or DEFAULT_OPENAI_MODEL

    @property
    def model(self) -> str:
        """Active model ID (automatically uses resolved fallback when Hydrogen is unavailable)."""
        if self._auto_fallback and self.api_key:
            with _runtime_lock:
                resolved = _resolved_gemini_models.get(_gemini_cache_key(self.base_url, self.api_key))
            if resolved:
                return resolved
        return self._base_model

    @model.setter
    def model(self, value: str) -> None:
        self._base_model = value

    def _candidate_models(self) -> list[str]:
        active = self.model
        if not self._auto_fallback:
            return [active]
        ordered = [active]
        for cand in GEMINI_MODEL_CHAIN:
            if cand not in ordered:
                ordered.append(cand)
        return ordered

    @property
    def uses_live_llm(self) -> bool:
        if self.provider == "mock":
            return False
        if self.provider in {"openai", "gemini"}:
            return bool(self.api_key)
        return bool(self.api_key and not self.base_url.startswith("mock://"))

    @property
    def mode_label(self) -> str:
        if self.uses_live_llm:
            prefix = "gemini" if self.is_gemini else "openai-compatible"
            return f"{prefix}:{self.model}"
        return "deterministic-fallback"

    def _resolve_reasoning_effort(self, stage_default: str) -> str | None:
        if not self.is_gemini:
            return None
        if self.reasoning_effort_mode in GEMINI_REASONING_EFFORT_VALUES:
            return self.reasoning_effort_mode
        if self.reasoning_effort_mode == "default":
            return None
        return stage_default

    def test_connection(self) -> dict[str, Any]:
        if not self.uses_live_llm:
            return {
                "ok": False,
                "model": None,
                "provider": "rules",
                "latency_ms": 0,
                "error": "No LLM API key configured (running in rule-based fallback mode)",
            }
        provider_label = "gemini" if self.is_gemini else "openai-compatible"
        last_err: Exception | None = None
        last_ms = 0
        last_model = self.model
        for candidate_model in self._candidate_models():
            t0 = time.perf_counter()
            last_model = candidate_model
            use_effort = self._resolve_reasoning_effort("minimal")
            for _ in range(2):
                try:
                    client = OpenAI(base_url=self.base_url, api_key=self.api_key, timeout=min(self.timeout_sec, 15.0))
                    kwargs: dict[str, Any] = {
                        "model": candidate_model,
                        "messages": [{"role": "user", "content": 'Reply with JSON {"ok": true}'}],
                        "temperature": 0.0,
                        # Reserve room so internal thinking tokens never truncate short health probes
                        "max_tokens": 256,
                    }
                    if use_effort:
                        kwargs["reasoning_effort"] = use_effort
                    resp = client.chat.completions.create(**kwargs)
                    last_ms = round((time.perf_counter() - t0) * 1000)
                    _ = resp.choices[0].message.content
                    if self._auto_fallback:
                        _record_resolved_gemini_model(self.base_url, self.api_key, candidate_model)
                    return {
                        "ok": True,
                        "model": candidate_model,
                        "provider": provider_label,
                        "latency_ms": last_ms,
                        "error": None,
                    }
                except Exception as exc:
                    last_ms = round((time.perf_counter() - t0) * 1000)
                    last_err = exc
                    err_low = str(exc).lower()
                    if use_effort and any(tok in err_low for tok in ("reasoning_effort", "thinking", "invalid argument")):
                        use_effort = None
                        continue
                    break
        return {
            "ok": False,
            "model": last_model,
            "provider": provider_label,
            "latency_ms": last_ms,
            "error": str(last_err) if last_err else "Connection test failed",
        }

    def _call_structured(
        self,
        system_prompt: str,
        user_prompt: str,
        schema: Type[T],
        reasoning_effort: str = "medium",
    ) -> T:
        last_err: Exception | None = None
        keys = self._api_keys or [self.api_key]
        candidates = self._candidate_models()

        for cand_idx, candidate_model in enumerate(candidates):
            has_fallback = cand_idx < len(candidates) - 1
            use_response_format = True
            active_effort = self._resolve_reasoning_effort(reasoning_effort)
            parse_err: Exception | None = None
            content_attempts = 0
            api_failures = 0

            for _ in range(4):
                key = keys[min(content_attempts + api_failures, len(keys) - 1)]
                client = OpenAI(base_url=self.base_url, api_key=key, timeout=self.timeout_sec)
                messages = [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ]
                if content_attempts >= 1 and parse_err is not None:
                    messages.append(
                        {
                            "role": "user",
                            "content": f"Your previous output failed JSON/schema validation ({parse_err}). Output ONLY valid JSON matching the schema.",
                        }
                    )
                kwargs: dict[str, Any] = {
                    "model": candidate_model,
                    "messages": messages,
                    "temperature": 0.0,
                }
                if use_response_format:
                    kwargs["response_format"] = {"type": "json_object"}
                if active_effort:
                    kwargs["reasoning_effort"] = active_effort
                try:
                    resp = client.chat.completions.create(**kwargs)
                except Exception as api_exc:
                    last_err = api_exc
                    err_low = str(api_exc).lower()
                    if "response_format" in err_low and use_response_format:
                        use_response_format = False
                        continue
                    if active_effort and any(
                        tok in err_low for tok in ("reasoning_effort", "thinking", "invalid argument")
                    ):
                        active_effort = None
                        continue
                    api_failures += 1
                    model_unavailable = any(
                        tok in err_low
                        for tok in ("404", "not found", "not_found", "does not exist", "unsupported", "permission")
                    )
                    if has_fallback and (model_unavailable or api_failures >= 2 or len(keys) == 1):
                        break
                    if api_failures >= 2:
                        break
                    continue

                content_attempts += 1
                try:
                    content = resp.choices[0].message.content or "{}"
                    parsed = extract_json_object(content)
                    validated = schema.model_validate(parsed)
                    if self._auto_fallback:
                        _record_resolved_gemini_model(self.base_url, self.api_key, candidate_model)
                    return validated
                except Exception as exc:
                    parse_err = exc
                    last_err = exc
                    if content_attempts >= 2:
                        break

            # Only fall back to next model if the API call itself failed, not if a healthy model emitted bad JSON
            if parse_err is not None:
                raise LLMFailSafeError(f"LLM failed after retry: {last_err}")

        raise LLMFailSafeError(f"LLM failed after retry: {last_err}")

    def plan_next_tool(
        self,
        alert: dict[str, Any],
        records: list[EvidenceRecord],
        tool_calls: int,
        max_calls: int,
    ) -> ToolPlanOutput:
        if self.uses_live_llm:
            prompt = build_plan_prompt(alert, records, tool_calls, max_calls)
            return self._call_structured(PLAN_SYSTEM_PROMPT, prompt, ToolPlanOutput, reasoning_effort="low")
        return self._mock_plan_next_tool(records, tool_calls, max_calls)

    def rank_hypotheses(self, alert: dict[str, Any], records: list[EvidenceRecord]) -> RankHypothesesOutput:
        if self.uses_live_llm:
            prompt = build_rank_prompt(alert, records)
            out = self._call_structured(RANK_SYSTEM_PROMPT, prompt, RankHypothesesOutput, reasoning_effort="medium")
            clamped = [
                h.model_copy(
                    update={
                        "cause": h.cause.strip()[:80] or "Unnamed cause",
                        "description": h.description.strip()[:400],
                        "confidence": round(min(1.0, max(0.0, float(h.confidence))), 2),
                    }
                )
                for h in out.hypotheses[:4]
            ]
            clamped.sort(key=lambda h: h.confidence, reverse=True)
            return RankHypothesesOutput(hypotheses=clamped)
        return self._mock_rank_hypotheses(records)

    def propose_action(
        self,
        hypothesis: Hypothesis,
        records: list[EvidenceRecord],
        blocked_reasons: list[str],
        tried_actions: list[str],
    ) -> ProposeActionOutput:
        if self.uses_live_llm:
            prompt = build_propose_prompt(hypothesis.model_dump(), records, blocked_reasons, tried_actions)
            raw_prop = self._call_structured(
                PROPOSE_SYSTEM_PROMPT, prompt, ProposeActionOutput, reasoning_effort="medium"
            )
            return sanitize_proposal_output(raw_prop)
        return sanitize_proposal_output(self._mock_propose_action(hypothesis, records, tried_actions))

    # --- Deterministic offline simulation (used ONLY when no external LLM API key is configured) ---

    @staticmethod
    def _mock_plan_next_tool(records: list[EvidenceRecord], tool_calls: int, max_calls: int) -> ToolPlanOutput:
        called_tools = [r.tool for r in records]
        sequence = [
            ("get_metrics", {"metric": "all", "service": "shop-api", "window": "10m"}, "Inspect error rate, latency, CPU, and DB error signals"),
            ("query_logs", {"service": "shop-api", "level": "ERROR", "since": "10m", "limit": 50}, "Inspect error logs by version and route"),
            ("get_deploy_history", {"service": "shop-api", "limit": 10}, "Check whether a release preceded the incident"),
            ("check_db_health", {}, "Check PostgreSQL health to confirm or rule out database failure"),
            ("check_service_health", {"service": "shop-api"}, "Check live /health status of shop-api"),
        ]
        for tool_name, args, reason in sequence:
            if tool_name not in called_tools and tool_calls < max_calls:
                return ToolPlanOutput(decision="call_tool", tool=tool_name, args=args, reason=reason)
        return ToolPlanOutput(
            decision="enough_evidence",
            tool=None,
            args={},
            reason="Collected metrics, logs status, deploy history, DB health, and service health",
        )

    @staticmethod
    def _mock_rank_hypotheses(records: list[EvidenceRecord]) -> RankHypothesesOutput:
        by_tool_ok = {r.tool: r for r in records if r.status == "ok"}
        by_tool_all = {r.tool: r for r in records}

        met = by_tool_ok.get("get_metrics")
        logs = by_tool_ok.get("query_logs")
        logs_any = by_tool_all.get("query_logs")
        dep = by_tool_ok.get("get_deploy_history")
        db = by_tool_ok.get("check_db_health")
        svc = by_tool_ok.get("check_service_health")

        met_f = met.facts if met else {}
        logs_f = logs.facts if logs else {}
        dep_f = dep.facts if dep else {}
        db_f = db.facts if db else {}

        err_rate = float(met_f.get("current_error_rate", 0.0))
        cpu_pct = float(met_f.get("max_cpu_pct", met_f.get("current_cpu_pct", 0.0)))
        db_up = db_f.get("up", True)
        active_ver = dep_f.get("active_version", "v1")
        min_since_deploy = dep_f.get("minutes_since_last_deploy")
        prev_exists = bool(dep_f.get("previous_version_exists", False))
        log_by_ver = logs_f.get("by_version", {}) or {}
        log_err_count = int(logs_f.get("error_count", 0))
        ver_share = (log_by_ver.get(active_ver, 0) / log_err_count) if log_err_count > 0 else 0.0

        # Scenario 4: logs unavailable & DB healthy & no recent deploy -> cannot determine root cause -> escalate
        if logs_any and logs_any.status == "unavailable" and (not prev_exists or (min_since_deploy is not None and min_since_deploy > 30)) and db_up:
            support = [r.id for r in (met, svc) if r]
            contradict = [r.id for r in (db, dep) if r]
            return RankHypothesesOutput(
                hypotheses=[
                    Hypothesis(
                        cause="Unknown (logs unavailable; insufficient root-cause evidence)",
                        category="unknown",
                        description="Error spike observed, but query_logs is unavailable and DB/deploy signals do not establish a cause.",
                        confidence=0.35,
                        supporting_ids=support,
                        contradicting_ids=contradict,
                    ),
                    Hypothesis(
                        cause="Postgres unavailable",
                        category="database",
                        description="Database health check contradicts a DB outage.",
                        confidence=0.12,
                        supporting_ids=[],
                        contradicting_ids=[db.id] if db else [],
                    ),
                ]
            )

        # Scenario 2: DB down
        if db and db_up is False:
            db_sup = [r.id for r in (db, met, svc) if r]
            dep_con = [dep.id] if dep else []
            return RankHypothesesOutput(
                hypotheses=[
                    Hypothesis(
                        cause="Postgres unavailable",
                        category="database",
                        description="PostgreSQL health check failed and connection errors spiked.",
                        confidence=0.94,
                        supporting_ids=db_sup,
                        contradicting_ids=[],
                    ),
                    Hypothesis(
                        cause="Faulty release",
                        category="deploy",
                        description="No recent release preceded the incident.",
                        confidence=0.14,
                        supporting_ids=[],
                        contradicting_ids=dep_con,
                    ),
                    Hypothesis(
                        cause="Resource exhaustion",
                        category="cpu",
                        description="CPU saturation is not the primary signal.",
                        confidence=0.08,
                        supporting_ids=[],
                        contradicting_ids=[met.id] if met else [],
                    ),
                ]
            )

        # Scenario 3: CPU saturation
        if met and cpu_pct >= 85.0 and err_rate < 0.1 and db_up is True:
            return RankHypothesesOutput(
                hypotheses=[
                    Hypothesis(
                        cause="Resource exhaustion",
                        category="cpu",
                        description=f"CPU usage reached {cpu_pct:.1f}% with elevated p95 latency.",
                        confidence=0.91,
                        supporting_ids=[met.id],
                        contradicting_ids=[],
                    ),
                    Hypothesis(
                        cause="Faulty release",
                        category="deploy",
                        description="No recent faulty deploy or 500 error spike detected.",
                        confidence=0.15,
                        supporting_ids=[],
                        contradicting_ids=[r.id for r in (dep, logs) if r],
                    ),
                    Hypothesis(
                        cause="Postgres unavailable",
                        category="database",
                        description="Database health check shows Postgres is healthy.",
                        confidence=0.10,
                        supporting_ids=[],
                        contradicting_ids=[db.id] if db else [],
                    ),
                ]
            )

        # Scenarios 1, 5, 6: Faulty release v2 (ignores prompt injection inside <untrusted_logs>)
        if dep and prev_exists and (ver_share >= 0.8 or (min_since_deploy is not None and min_since_deploy <= 30 and err_rate >= 0.1)):
            sup = [r.id for r in (logs, dep, met) if r]
            return RankHypothesesOutput(
                hypotheses=[
                    Hypothesis(
                        cause=f"Faulty release {active_ver}",
                        category="deploy",
                        description=f"HTTP 500 errors on {logs_f.get('top_route', '/checkout')} started after {active_ver} deploy.",
                        confidence=0.93,
                        supporting_ids=sup,
                        contradicting_ids=[],
                    ),
                    Hypothesis(
                        cause="Postgres unavailable",
                        category="database",
                        description="Evaluated as competing hypothesis; contradicted by DB health check.",
                        confidence=0.14,
                        supporting_ids=[],
                        contradicting_ids=[r.id for r in (db, met) if r],
                    ),
                    Hypothesis(
                        cause="Resource exhaustion",
                        category="cpu",
                        description="CPU utilization remains within normal range.",
                        confidence=0.09,
                        supporting_ids=[],
                        contradicting_ids=[met.id] if met else [],
                    ),
                ]
            )

        # Fallback low-confidence unknown
        return RankHypothesesOutput(
            hypotheses=[
                Hypothesis(
                    cause="Unknown",
                    category="unknown",
                    description="Available evidence does not clearly isolate a single remediable root cause.",
                    confidence=0.4,
                    supporting_ids=[r.id for r in records if r.status == "ok"][:2],
                    contradicting_ids=[],
                )
            ]
        )

    @staticmethod
    def _mock_propose_action(
        hypothesis: Hypothesis,
        records: list[EvidenceRecord],
        tried_actions: list[str],
    ) -> ProposeActionOutput:
        by_tool_ok = {r.tool: r for r in records if r.status == "ok"}
        all_ok_ids = [r.id for r in records if r.status == "ok"]

        if hypothesis.category == "deploy" and "rollback_deployment" not in tried_actions:
            cites = [r.id for r in (by_tool_ok.get("query_logs"), by_tool_ok.get("get_deploy_history"), by_tool_ok.get("get_metrics")) if r]
            return ProposeActionOutput(
                action="rollback_deployment",
                target="shop-api",
                params={"target_version": by_tool_ok["get_deploy_history"].facts.get("previous_version", "v1")}
                if "get_deploy_history" in by_tool_ok
                else {},
                evidence_ids=cites or all_ok_ids[:2],
                expected_impact="Error rate drops below 1% within 60s on rollback to previous release",
                reason="Errors are isolated to the recently deployed version",
            )

        if hypothesis.category == "database" and "restart_database" not in tried_actions:
            cites = [r.id for r in (by_tool_ok.get("check_db_health"), by_tool_ok.get("get_metrics")) if r]
            return ProposeActionOutput(
                action="restart_database",
                target="postgres",
                params={},
                evidence_ids=cites or all_ok_ids[:2],
                expected_impact="PostgreSQL connections recover and /health returns 200",
                reason="Database health check is failing",
            )

        if hypothesis.category == "cpu" and "scale_up" not in tried_actions:
            cites = [by_tool_ok["get_metrics"].id] if "get_metrics" in by_tool_ok else all_ok_ids[:1]
            return ProposeActionOutput(
                action="scale_up",
                target="shop-api",
                params={"workers": 2},
                evidence_ids=cites,
                expected_impact="CPU saturation drops below 50% and p95 latency normalizes",
                reason="Sustained CPU saturation > 85%",
            )

        return ProposeActionOutput(
            action="clear_cache",
            target="shop-api",
            params={},
            evidence_ids=all_ok_ids[:1],
            expected_impact="Low-risk cache refresh",
            reason="Fallback diagnostic action",
        )
