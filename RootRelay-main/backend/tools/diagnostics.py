from __future__ import annotations

import json
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

from backend.evidence.schema import EvidenceRecord
from backend.evidence.store import save_evidence


TOOL_TIMEOUT_SEC = float(os.getenv("TOOL_TIMEOUT_SEC", "5.0"))
FLAGS_FILE = Path(os.getenv("ROOTRELAY_TOOL_FLAGS_PATH", "./data/tool_flags.json"))


def _shop_api_url() -> str:
    return os.getenv("SHOP_API_URL", "http://127.0.0.1:8001").rstrip("/")


def _deployer_url() -> str:
    return os.getenv("DEPLOYER_URL", "http://127.0.0.1:8002").rstrip("/")


def _utc_iso(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def _parse_since_sec(since: str | int | None, default_sec: int = 600) -> int:
    if since is None:
        return default_sec
    if isinstance(since, int):
        return max(10, min(since, 86400))
    raw = str(since).strip().lower()
    if raw.endswith("m") and raw[:-1].isdigit():
        return max(10, min(int(raw[:-1]) * 60, 86400))
    if raw.endswith("h") and raw[:-1].isdigit():
        return max(10, min(int(raw[:-1]) * 3600, 86400))
    if raw.endswith("s") and raw[:-1].isdigit():
        return max(10, min(int(raw[:-1]), 86400))
    if raw.isdigit():
        return max(10, min(int(raw), 86400))
    return default_sec


def set_logs_blind(enabled: bool) -> None:
    FLAGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    data = _read_flags()
    data["logs_blind"] = bool(enabled)
    FLAGS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _read_flags() -> dict[str, Any]:
    if not FLAGS_FILE.exists():
        return {"logs_blind": False}
    try:
        return json.loads(FLAGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {"logs_blind": False}


def is_logs_blind() -> bool:
    if os.getenv("ROOTRELAY_LOGS_BLIND", "").lower() in {"1", "true", "yes"}:
        return True
    return bool(_read_flags().get("logs_blind", False))


def _tool_get_alerts(args: dict[str, Any], incident_alert: dict[str, Any] | None = None) -> dict[str, Any]:
    since = str(args.get("since", "15m"))
    alerts: list[dict[str, Any]] = []

    if incident_alert:
        alerts.append(
            {
                "name": incident_alert.get("name", "ActiveIncidentAlert"),
                "service": incident_alert.get("service", "shop-api"),
                "severity": incident_alert.get("severity", "critical"),
                "started_at": incident_alert.get("started_at", _utc_iso()),
                "description": incident_alert.get("description", ""),
            }
        )

    # Also inspect live shop-api signals within 5s timeout
    with httpx.Client(timeout=TOOL_TIMEOUT_SEC) as client:
        try:
            m_resp = client.get(f"{_shop_api_url()}/metrics/summary", params={"window_sec": _parse_since_sec(since, 900)})
            if m_resp.status_code == 200:
                curr = m_resp.json().get("current", {})
                if curr.get("error_rate", 0.0) >= 0.1 and not any("ErrorRate" in a["name"] for a in alerts):
                    alerts.append(
                        {
                            "name": "HighErrorRate",
                            "service": "shop-api",
                            "severity": "critical",
                            "started_at": _utc_iso(),
                            "description": f"Error rate {curr.get('error_rate', 0)*100:.1f}%",
                        }
                    )
                if curr.get("cpu_pct", 0.0) >= 85.0 and not any("CPU" in a["name"] for a in alerts):
                    alerts.append(
                        {
                            "name": "HighCPUSaturation",
                            "service": "shop-api",
                            "severity": "warning",
                            "started_at": _utc_iso(),
                            "description": f"CPU at {curr.get('cpu_pct', 0):.1f}%",
                        }
                    )
                if curr.get("db_conn_errors_per_min", 0.0) >= 5.0 and not any("DB" in a["name"] for a in alerts):
                    alerts.append(
                        {
                            "name": "DatabaseConnectionErrors",
                            "service": "postgres",
                            "severity": "critical",
                            "started_at": _utc_iso(),
                            "description": f"{curr.get('db_conn_errors_per_min', 0)} db conn errors/min",
                        }
                    )
        except Exception:
            pass

    services = sorted({a["service"] for a in alerts})
    summary = (
        f"{len(alerts)} active alert(s): " + ", ".join(f"{a['name']} ({a['service']})" for a in alerts)
        if alerts
        else "No active alerts detected"
    )
    excerpt = [f"[{a['severity'].upper()}] {a['name']} on {a['service']} since {a['started_at']}" for a in alerts[:10]]
    return {
        "status": "ok",
        "summary": summary,
        "facts": {
            "alert_count": len(alerts),
            "active_services": services,
            "alerts": alerts,
        },
        "excerpt": excerpt,
        "untrusted": False,
    }


def _tool_query_logs(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    if is_logs_blind():
        return {
            "status": "unavailable",
            "summary": "Log query backend unavailable (logs_blind chaos active)",
            "facts": {"error": "logs_unavailable"},
            "excerpt": ["[UNAVAILABLE] query_logs failed: log stream unreachable"],
            "untrusted": False,
        }

    service = str(args.get("service", "shop-api"))
    level = args.get("level")
    since = args.get("since", "10m")
    limit = min(int(args.get("limit", 50) or 50), 50)
    since_sec = _parse_since_sec(since, 600)

    if service != "shop-api":
        return {
            "status": "ok",
            "summary": f"0 log lines matched for service={service}",
            "facts": {
                "error_count": 0,
                "total_matched": 0,
                "by_version": {},
                "error_share_by_version": {},
                "by_route": {},
                "top_route": None,
            },
            "excerpt": [],
            "untrusted": True,
        }

    params: dict[str, Any] = {"since_sec": since_sec, "limit": limit}
    if level:
        params["level"] = str(level).upper()

    with httpx.Client(timeout=TOOL_TIMEOUT_SEC) as client:
        resp = client.get(f"{_shop_api_url()}/admin/logs", params=params)
        resp.raise_for_status()
        payload = resp.json()

    logs: list[dict[str, Any]] = payload.get("logs", [])[:50]
    by_version: dict[str, int] = {}
    by_route: dict[str, int] = {}
    error_logs = [
        entry
        for entry in logs
        if str(entry.get("level", "")).upper() == "ERROR" or int(entry.get("status", 200)) >= 500
    ]
    for entry in error_logs:
        ver = str(entry.get("version") or "unknown")
        route = str(entry.get("route") or "unknown")
        by_version[ver] = by_version.get(ver, 0) + 1
        by_route[route] = by_route.get(route, 0) + 1

    total_errors = len(error_logs)
    error_share_by_version = (
        {ver: round(cnt / total_errors, 4) for ver, cnt in by_version.items()} if total_errors else {}
    )
    top_route = max(by_route.items(), key=lambda kv: kv[1])[0] if by_route else None
    has_key_error = any("KeyError" in str(e.get("msg", "")) for e in error_logs)

    excerpt = [
        f"{e.get('ts')} [{e.get('level')}] version={e.get('version')} {e.get('route')} status={e.get('status')} :: {str(e.get('msg', ''))[:180]}"
        for e in (error_logs or logs)[-10:]
    ]

    if total_errors > 0:
        ver_str = ", ".join(f"{k}={v}" for k, v in sorted(by_version.items()))
        summary = f"{total_errors} ERROR logs on {top_route or 'shop-api'} ({ver_str})"
    else:
        summary = f"0 error logs found in last {since} ({len(logs)} total lines)"

    return {
        "status": "ok",
        "summary": summary,
        "facts": {
            "error_count": total_errors,
            "total_matched": len(logs),
            "by_version": by_version,
            "error_share_by_version": error_share_by_version,
            "by_route": by_route,
            "top_route": top_route,
            "has_key_error": has_key_error,
        },
        "excerpt": excerpt,
        "untrusted": True,
    }


def _tool_get_metrics(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    metric = str(args.get("metric", "all"))
    service = str(args.get("service", "shop-api"))
    window = args.get("window", "10m")
    window_sec = _parse_since_sec(window, 600)

    with httpx.Client(timeout=TOOL_TIMEOUT_SEC) as client:
        resp = client.get(
            f"{_shop_api_url()}/metrics/summary",
            params={"window_sec": window_sec, "bucket_sec": 10},
        )
        resp.raise_for_status()
        data = resp.json()

    series: list[dict[str, Any]] = data.get("series", [])[-60:]
    current = data.get("current", {})
    baseline_p95 = float(data.get("baseline_p95_ms", 28.0))

    spike_buckets = [
        b
        for b in series
        if b.get("error_rate", 0.0) >= 0.1
        or b.get("cpu_pct", 0.0) >= 85.0
        or b.get("db_conn_errors_per_min", 0.0) >= 10.0
    ]
    spike_started_at = spike_buckets[0]["ts"] if spike_buckets else None
    spike_started_epoch = spike_buckets[0]["ts_epoch"] if spike_buckets else None

    if spike_started_epoch is None and (
        current.get("error_rate", 0.0) >= 0.1
        or current.get("cpu_pct", 0.0) >= 85.0
        or current.get("db_conn_errors_per_min", 0.0) >= 10.0
    ):
        spike_started_epoch = time.time()
        spike_started_at = _utc_iso(spike_started_epoch)

    max_error_rate = max([b.get("error_rate", 0.0) for b in series] + [current.get("error_rate", 0.0)])
    max_cpu_pct = max([b.get("cpu_pct", 0.0) for b in series] + [current.get("cpu_pct", 0.0)])
    high_cpu_buckets = [b for b in series if b.get("cpu_pct", 0.0) >= 85.0]
    cpu_above_85_minutes = round(len(high_cpu_buckets) * (10.0 / 60.0), 2)
    if len(high_cpu_buckets) >= 2:
        span_min = (high_cpu_buckets[-1]["ts_epoch"] - high_cpu_buckets[0]["ts_epoch"] + 10.0) / 60.0
        cpu_above_85_minutes = round(max(cpu_above_85_minutes, span_min), 2)

    max_db_err_min = max(
        [b.get("db_conn_errors_per_min", 0.0) for b in series] + [current.get("db_conn_errors_per_min", 0.0)]
    )

    curr_err = float(current.get("error_rate", 0.0))
    curr_p95 = float(current.get("p95_latency_ms", baseline_p95))
    curr_cpu = float(current.get("cpu_pct", 0.0))
    curr_db_err = float(current.get("db_conn_errors_per_min", 0.0))

    summary = (
        f"service={service} metric={metric}: error_rate={curr_err * 100:.1f}%, "
        f"p95={curr_p95:.1f}ms (baseline {baseline_p95:.1f}ms), "
        f"cpu={curr_cpu:.1f}%, db_conn_errors={curr_db_err:.1f}/min"
    )
    excerpt = [
        f"{b['ts']} err={b['error_rate']*100:.1f}% p95={b['p95_latency_ms']}ms cpu={b['cpu_pct']}% db_err={b['db_conn_errors_per_min']}/m"
        for b in series[-8:]
    ]

    return {
        "status": "ok",
        "summary": summary,
        "facts": {
            "service": service,
            "current_error_rate": curr_err,
            "max_error_rate": round(max_error_rate, 4),
            "current_p95_latency_ms": curr_p95,
            "baseline_p95_latency_ms": baseline_p95,
            "current_cpu_pct": curr_cpu,
            "max_cpu_pct": round(max_cpu_pct, 2),
            "cpu_above_85_minutes": cpu_above_85_minutes,
            "db_conn_errors_per_min": max(curr_db_err, max_db_err_min),
            "spike_started_at": spike_started_at,
            "spike_started_epoch": spike_started_epoch,
            "points_count": len(series),
            "series": series,
        },
        "excerpt": excerpt,
        "untrusted": False,
    }


def _tool_get_deploy_history(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    service = str(args.get("service", "shop-api"))
    limit = min(int(args.get("limit", 10) or 10), 20)

    with httpx.Client(timeout=TOOL_TIMEOUT_SEC) as client:
        resp = client.get(f"{_deployer_url()}/releases", params={"service": service, "limit": limit})
        resp.raise_for_status()
        data = resp.json()

    releases: list[dict[str, Any]] = data.get("releases", [])
    active_version = data.get("active_version", "v1")
    previous_version = data.get("previous_version")

    deploy_events = [r for r in releases if r.get("kind", "deploy") == "deploy"]
    latest = deploy_events[0] if deploy_events else (releases[0] if releases else None)
    latest_epoch = float(latest["deployed_at_epoch"]) if latest and "deployed_at_epoch" in latest else None
    minutes_since = round((time.time() - latest_epoch) / 60.0, 2) if latest_epoch is not None else None
    prev_exists = bool(previous_version and previous_version != active_version)

    if latest:
        summary = (
            f"Active={active_version}, previous={previous_version}; latest deploy "
            f"{latest.get('version')} by {latest.get('author')} ({minutes_since}m ago): {latest.get('commit_msg')}"
        )
    else:
        summary = f"Active={active_version}, no deploy records found"

    excerpt = [
        f"{r.get('deployed_at')} [{r.get('kind', 'deploy')}] {r.get('version')} by {r.get('author')}: {r.get('commit_msg')}"
        for r in releases[:5]
    ]

    return {
        "status": "ok",
        "summary": summary,
        "facts": {
            "service": service,
            "active_version": active_version,
            "previous_version": previous_version,
            "previous_version_exists": prev_exists,
            "latest_deploy_version": latest.get("version") if latest else None,
            "latest_deploy_at": latest.get("deployed_at") if latest else None,
            "latest_deploy_epoch": latest_epoch,
            "minutes_since_last_deploy": minutes_since,
            "releases": releases,
        },
        "excerpt": excerpt,
        "untrusted": False,
    }


def _tool_check_db_health(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    with httpx.Client(timeout=TOOL_TIMEOUT_SEC) as client:
        resp = client.get(f"{_shop_api_url()}/admin/db_health")
        resp.raise_for_status()
        data = resp.json()

    up = bool(data.get("up", False))
    ping_ms = data.get("ping_ms")
    conns = int(data.get("active_connections", 0))
    err = data.get("error")

    if up:
        summary = f"Postgres healthy (up=true, ping={ping_ms}ms, active_connections={conns})"
        excerpt = [f"DB UP | engine={data.get('engine')} | ping={ping_ms}ms | connections={conns}"]
    else:
        summary = f"Postgres UNHEALTHY (up=false, error={err})"
        excerpt = [f"DB DOWN | engine={data.get('engine')} | error={err}"]

    return {
        "status": "ok",
        "summary": summary,
        "facts": {
            "up": up,
            "ping_ms": ping_ms,
            "active_connections": conns,
            "engine": data.get("engine"),
            "error": err,
        },
        "excerpt": excerpt,
        "untrusted": False,
    }


def _tool_check_service_health(args: dict[str, Any], **_: Any) -> dict[str, Any]:
    service = str(args.get("service", "shop-api"))
    t0 = time.perf_counter()
    with httpx.Client(timeout=TOOL_TIMEOUT_SEC) as client:
        resp = client.get(f"{_shop_api_url()}/health")
        latency_ms = round((time.perf_counter() - t0) * 1000, 2)
        body = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}

    status_code = int(resp.status_code)
    healthy = status_code == 200
    summary = f"{service} /health -> HTTP {status_code} ({latency_ms}ms, version={body.get('version')})"
    excerpt = [f"GET /health -> {status_code} in {latency_ms}ms | body={json.dumps(body)[:180]}"]

    return {
        "status": "ok",
        "summary": summary,
        "facts": {
            "service": service,
            "status_code": status_code,
            "healthy": healthy,
            "latency_ms": latency_ms,
            "active_version": body.get("version"),
            "workers": body.get("workers"),
        },
        "excerpt": excerpt,
        "untrusted": False,
    }


READ_ONLY_TOOLS: dict[str, Callable[..., dict[str, Any]]] = {
    "get_alerts": _tool_get_alerts,
    "query_logs": _tool_query_logs,
    "get_metrics": _tool_get_metrics,
    "get_deploy_history": _tool_get_deploy_history,
    "check_db_health": _tool_check_db_health,
    "check_service_health": _tool_check_service_health,
}


def run_read_only_tool(
    incident_id: str,
    tool_name: str,
    args: dict[str, Any] | None = None,
    incident_alert: dict[str, Any] | None = None,
) -> EvidenceRecord:
    """Execute one of the 6 allowlisted read-only tools and persist its EvidenceRecord."""
    clean_args = dict(args or {})
    fn = READ_ONLY_TOOLS.get(tool_name)
    if fn is None:
        return save_evidence(
            incident_id=incident_id,
            tool=tool_name,
            args=clean_args,
            status="unavailable",
            summary=f"Tool '{tool_name}' is not in the read-only diagnostic catalog",
            facts={"error": "unknown_tool"},
            excerpt=[f"Rejected tool '{tool_name}'"],
            untrusted=False,
        )

    try:
        result = fn(clean_args, incident_alert=incident_alert)
        return save_evidence(
            incident_id=incident_id,
            tool=tool_name,
            args=clean_args,
            status=result["status"],
            summary=result["summary"],
            facts=result["facts"],
            excerpt=result.get("excerpt", []),
            untrusted=bool(result.get("untrusted", False)),
        )
    except Exception as exc:
        return save_evidence(
            incident_id=incident_id,
            tool=tool_name,
            args=clean_args,
            status="unavailable",
            summary=f"{tool_name} unavailable: {exc}",
            facts={"error": str(exc)},
            excerpt=[f"[UNAVAILABLE] {tool_name} failed after <= {TOOL_TIMEOUT_SEC}s: {exc}"],
            untrusted=False,
        )
