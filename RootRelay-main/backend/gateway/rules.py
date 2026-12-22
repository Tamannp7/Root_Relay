from __future__ import annotations

import time
from typing import Any, Callable

from pydantic import BaseModel, Field


class RuleResult(BaseModel):
    rule: str
    passed: bool
    reason: str
    evidence_ids: list[str] = Field(default_factory=list)


def _tool_entry(facts: dict[str, Any], tool_name: str) -> tuple[str | None, dict[str, Any]]:
    by_tool = facts.get("by_tool", {})
    entry = by_tool.get(tool_name)
    if not entry:
        return None, {}
    return entry.get("evidence_id"), entry.get("facts", {})


def deploy_before_spike(facts: dict[str, Any], within_min: float = 30) -> RuleResult:
    dep_ev, dep_facts = _tool_entry(facts, "get_deploy_history")
    met_ev, met_facts = _tool_entry(facts, "get_metrics")

    if not dep_ev:
        return RuleResult(
            rule="deploy_before_spike",
            passed=False,
            reason="No valid deploy history evidence available",
            evidence_ids=[],
        )

    latest_epoch = dep_facts.get("latest_deploy_epoch")
    latest_ver = dep_facts.get("latest_deploy_version") or dep_facts.get("active_version")
    minutes_since = dep_facts.get("minutes_since_last_deploy")

    if latest_epoch is None:
        return RuleResult(
            rule="deploy_before_spike",
            passed=False,
            reason=f"No recent deployment timestamp found ({dep_ev})",
            evidence_ids=[dep_ev],
        )

    if minutes_since is None:
        minutes_since = round((time.time() - float(latest_epoch)) / 60.0, 2)

    ev_ids = [ev for ev in (dep_ev, met_ev) if ev]
    spike_epoch = met_facts.get("spike_started_epoch") if met_ev else None

    if spike_epoch is not None:
        delta_sec = float(spike_epoch) - float(latest_epoch)
        delta_min = round(delta_sec / 60.0, 2)
        # Allow -20s tolerance for 10s metric bucket quantization
        if -20.0 <= delta_sec <= within_min * 60.0:
            return RuleResult(
                rule="deploy_before_spike",
                passed=True,
                reason=f"Deploy {latest_ver} occurred {max(0.0, delta_min):.1f}m before error spike ({dep_ev}, {met_ev})",
                evidence_ids=ev_ids,
            )
        if delta_sec < -20.0:
            return RuleResult(
                rule="deploy_before_spike",
                passed=False,
                reason=f"Error spike started {abs(delta_min):.1f}m before deploy {latest_ver} ({dep_ev}, {met_ev})",
                evidence_ids=ev_ids,
            )
        return RuleResult(
            rule="deploy_before_spike",
            passed=False,
            reason=f"Latest deploy {latest_ver} was {delta_min:.1f}m before spike (> {within_min}m limit, {dep_ev})",
            evidence_ids=ev_ids,
        )

    if float(minutes_since) <= float(within_min):
        return RuleResult(
            rule="deploy_before_spike",
            passed=True,
            reason=f"Deploy {latest_ver} occurred {float(minutes_since):.1f}m ago (within {within_min}m window, {dep_ev})",
            evidence_ids=[dep_ev],
        )

    return RuleResult(
        rule="deploy_before_spike",
        passed=False,
        reason=f"No deploy within {within_min}m (last deploy {latest_ver} was {float(minutes_since):.1f}m ago, {dep_ev})",
        evidence_ids=[dep_ev],
    )


def errors_dominated_by_new_version(facts: dict[str, Any], min_share: float = 0.8) -> RuleResult:
    log_ev, log_facts = _tool_entry(facts, "query_logs")
    dep_ev, dep_facts = _tool_entry(facts, "get_deploy_history")

    if not log_ev:
        return RuleResult(
            rule="errors_dominated_by_new_version",
            passed=False,
            reason="Cannot verify error share by version: valid log evidence unavailable",
            evidence_ids=[],
        )

    error_count = int(log_facts.get("error_count", 0))
    by_version: dict[str, int] = log_facts.get("by_version", {}) or {}
    if error_count <= 0 or not by_version:
        return RuleResult(
            rule="errors_dominated_by_new_version",
            passed=False,
            reason=f"No error logs observed to attribute to a release ({log_ev})",
            evidence_ids=[log_ev],
        )

    active_ver = dep_facts.get("active_version")
    if not active_ver:
        active_ver = max(by_version.items(), key=lambda kv: kv[1])[0]

    ver_errors = int(by_version.get(active_ver, 0))
    share = ver_errors / max(1, error_count)
    ev_ids = [ev for ev in (log_ev, dep_ev) if ev]

    if share >= float(min_share):
        return RuleResult(
            rule="errors_dominated_by_new_version",
            passed=True,
            reason=f"{share * 100:.0f}% of errors ({ver_errors}/{error_count}) came from active version {active_ver} ({log_ev})",
            evidence_ids=ev_ids,
        )

    return RuleResult(
        rule="errors_dominated_by_new_version",
        passed=False,
        reason=f"Only {share * 100:.0f}% of errors came from {active_ver} (< {float(min_share) * 100:.0f}% threshold, {log_ev})",
        evidence_ids=ev_ids,
    )


def previous_version_exists(facts: dict[str, Any]) -> RuleResult:
    dep_ev, dep_facts = _tool_entry(facts, "get_deploy_history")
    if not dep_ev:
        return RuleResult(
            rule="previous_version_exists",
            passed=False,
            reason="No deploy history evidence available to confirm rollback target",
            evidence_ids=[],
        )

    prev = dep_facts.get("previous_version")
    active = dep_facts.get("active_version")
    exists = bool(dep_facts.get("previous_version_exists", bool(prev and prev != active)))
    if exists and prev:
        return RuleResult(
            rule="previous_version_exists",
            passed=True,
            reason=f"Previous stable release {prev} exists to roll back from {active} ({dep_ev})",
            evidence_ids=[dep_ev],
        )

    return RuleResult(
        rule="previous_version_exists",
        passed=False,
        reason=f"No previous release distinct from {active} exists ({dep_ev})",
        evidence_ids=[dep_ev],
    )


def db_health_failing(facts: dict[str, Any]) -> RuleResult:
    db_ev, db_facts = _tool_entry(facts, "check_db_health")
    if not db_ev:
        return RuleResult(
            rule="db_health_failing",
            passed=False,
            reason="No valid check_db_health evidence available",
            evidence_ids=[],
        )

    up = db_facts.get("up")
    if up is False:
        err = db_facts.get("error", "database unreachable")
        return RuleResult(
            rule="db_health_failing",
            passed=True,
            reason=f"DB health failing ({db_ev}: up=false, {err})",
            evidence_ids=[db_ev],
        )

    ping = db_facts.get("ping_ms")
    conns = db_facts.get("active_connections")
    return RuleResult(
        rule="db_health_failing",
        passed=False,
        reason=f"DB healthy ({db_ev}: up=true, {ping} ms ping, {conns} active connections)",
        evidence_ids=[db_ev],
    )


def db_conn_errors_above(facts: dict[str, Any], per_min: float = 20) -> RuleResult:
    met_ev, met_facts = _tool_entry(facts, "get_metrics")
    if not met_ev:
        return RuleResult(
            rule="db_conn_errors_above",
            passed=False,
            reason="No metrics evidence for db_conn_errors",
            evidence_ids=[],
        )

    rate = float(met_facts.get("db_conn_errors_per_min", 0.0))
    if rate > float(per_min):
        return RuleResult(
            rule="db_conn_errors_above",
            passed=True,
            reason=f"db_conn_errors={rate:.1f}/min > {per_min}/min ({met_ev})",
            evidence_ids=[met_ev],
        )

    return RuleResult(
        rule="db_conn_errors_above",
        passed=False,
        reason=f"db_conn_errors={rate:.1f}/min (<= {per_min}/min threshold, {met_ev})",
        evidence_ids=[met_ev],
    )


def cpu_above(facts: dict[str, Any], pct: float = 85, for_min: float = 3) -> RuleResult:
    met_ev, met_facts = _tool_entry(facts, "get_metrics")
    if not met_ev:
        return RuleResult(
            rule="cpu_above",
            passed=False,
            reason="No metrics evidence for CPU usage",
            evidence_ids=[],
        )

    series = met_facts.get("series") or []
    if series:
        high_buckets = [b for b in series if float(b.get("cpu_pct", 0.0)) >= float(pct)]
        duration_min = round(len(high_buckets) * (10.0 / 60.0), 2)
        if len(high_buckets) >= 2 and "ts_epoch" in high_buckets[0] and "ts_epoch" in high_buckets[-1]:
            span_min = (float(high_buckets[-1]["ts_epoch"]) - float(high_buckets[0]["ts_epoch"]) + 10.0) / 60.0
            duration_min = round(max(duration_min, span_min), 2)
        peak_cpu = max([float(b.get("cpu_pct", 0.0)) for b in series] + [float(met_facts.get("current_cpu_pct", 0.0))])
    else:
        duration_min = float(met_facts.get("cpu_above_85_minutes", 0.0))
        peak_cpu = float(met_facts.get("max_cpu_pct", met_facts.get("current_cpu_pct", 0.0)))

    curr_cpu = float(met_facts.get("current_cpu_pct", peak_cpu))

    if peak_cpu >= float(pct) and duration_min >= float(for_min):
        return RuleResult(
            rule="cpu_above",
            passed=True,
            reason=f"CPU at {curr_cpu:.1f}% (peak {peak_cpu:.1f}% >= {pct}% for {duration_min:.1f}m >= {for_min}m, {met_ev})",
            evidence_ids=[met_ev],
        )

    return RuleResult(
        rule="cpu_above",
        passed=False,
        reason=f"CPU condition not met (current={curr_cpu:.1f}%, peak={peak_cpu:.1f}%, duration_above_{pct}%={duration_min:.1f}m < {for_min}m, {met_ev})",
        evidence_ids=[met_ev],
    )


PREDICATES: dict[str, Callable[..., RuleResult]] = {
    "deploy_before_spike": deploy_before_spike,
    "errors_dominated_by_new_version": errors_dominated_by_new_version,
    "previous_version_exists": previous_version_exists,
    "db_health_failing": db_health_failing,
    "db_conn_errors_above": db_conn_errors_above,
    "cpu_above": cpu_above,
}


def evaluate_requirement(req: dict[str, Any], facts: dict[str, Any]) -> RuleResult:
    """Evaluate a single requirement entry from catalog.yaml (`{name: params}` or `any_of`)."""
    if "any_of" in req:
        sub_results: list[RuleResult] = []
        for sub_req in req["any_of"]:
            sub_results.append(evaluate_requirement(sub_req, facts))
        passing = [r for r in sub_results if r.passed]
        if passing:
            ev_ids: list[str] = []
            for r in passing:
                for eid in r.evidence_ids:
                    if eid not in ev_ids:
                        ev_ids.append(eid)
            return RuleResult(
                rule="any_of",
                passed=True,
                reason=" ; ".join(r.reason for r in passing),
                evidence_ids=ev_ids,
            )
        ev_ids = []
        for r in sub_results:
            for eid in r.evidence_ids:
                if eid not in ev_ids:
                    ev_ids.append(eid)
        return RuleResult(
            rule="any_of",
            passed=False,
            reason=" ; ".join(r.reason for r in sub_results),
            evidence_ids=ev_ids,
        )

    if len(req) != 1:
        return RuleResult(rule="invalid", passed=False, reason=f"Malformed rule entry: {req}", evidence_ids=[])

    name, params = next(iter(req.items()))
    fn = PREDICATES.get(name)
    if fn is None:
        return RuleResult(rule=name, passed=False, reason=f"Unknown predicate: {name}", evidence_ids=[])
    kwargs = params if isinstance(params, dict) else {}
    return fn(facts, **kwargs)
