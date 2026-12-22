from __future__ import annotations

import asyncio
import json
import os
import threading
import time
from pathlib import Path
from typing import Any, Literal

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from langgraph.types import Command
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

load_dotenv()

from backend.agent.graph import build_agent_graph, build_checkpointer
from backend.agent.llm import (
    RootRelayLLMClient,
    get_runtime_llm_config,
    set_runtime_llm_config,
)
from backend.agent.schemas import CaseState
from backend.db import (
    ApprovalRow,
    IncidentRow,
    ProposalRow,
    append_audit,
    get_session,
    init_db,
    next_id,
    utc_iso,
)
from backend.events import event_bus
from backend.evidence.store import aggregate_incident_facts, get_evidence
from backend.executor import execute_action
from backend.gateway.approvals import compute_approval_token, default_expiry_iso
from backend.gateway.decide import ActionProposalInput, decide, load_catalog
from backend.reporting import build_incident_bundle
from backend.scenarios import SCENARIO_NAMES, inject_fault, reset_demo_stack
from backend.settings import get_pace_mode, set_pace_mode
from backend.tools.diagnostics import is_logs_blind, set_logs_blind
from backend.verifier import verify_recovery


app = FastAPI(title="RootRelay Control Plane API", version="1.0.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

_graph_lock = threading.Lock()
_checkpointer = None
_graph = None


def get_graph():
    global _checkpointer, _graph
    with _graph_lock:
        if _checkpointer is None:
            _checkpointer = build_checkpointer()
        if _graph is None:
            _graph = build_agent_graph(checkpointer=_checkpointer, llm_client=RootRelayLLMClient())
        return _graph


def reset_graph_cache() -> None:
    global _graph
    with _graph_lock:
        _graph = None


@app.on_event("startup")
def on_startup() -> None:
    init_db()
    get_graph()
    if not os.getenv("PYTEST_CURRENT_TEST"):
        client = RootRelayLLMClient()
        if client.uses_live_llm and client.is_gemini:
            threading.Thread(target=client.test_connection, daemon=True).start()


class CreateIncidentRequest(BaseModel):
    name: str = "Checkout500Spike"
    service: str = "shop-api"
    severity: Literal["critical", "warning", "info"] = "critical"
    description: str = "Alert triggered on shop-api"
    scenario: str | None = None
    requester_role: str = "admin"
    started_at: str | None = None


class ApprovalRequest(BaseModel):
    proposal_id: str
    decision: Literal["approve", "reject", "override"]
    approver: str = Field(min_length=1)
    role: Literal["viewer", "oncall", "admin"]
    reason: str = Field(min_length=1)


class LogsBlindRequest(BaseModel):
    enabled: bool


class LlmConfigRequest(BaseModel):
    mode: Literal["auto", "browser", "rules"] = "auto"
    base_url: str = ""
    model: str = ""
    api_key: str = ""


class LlmTestRequest(BaseModel):
    mode: Literal["auto", "browser", "rules"] | None = None
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None


class PaceRequest(BaseModel):
    pace: Literal["fast", "realtime"]


class GatewayEvalRequest(BaseModel):
    incident_id: str
    action: str
    target: str
    role: Literal["viewer", "oncall", "admin"] = "oncall"


def _run_graph_start(incident_id: str, initial_state: CaseState) -> None:
    graph = get_graph()
    config = {"configurable": {"thread_id": incident_id}}
    try:
        graph.invoke(initial_state.model_dump(), config=config)
    except Exception as exc:
        with get_session() as session:
            row = session.get(IncidentRow, incident_id)
            if row and row.status not in {"resolved", "escalated"}:
                row.status = "escalated"
                row.resolved_at = utc_iso()
                session.commit()
            append_audit(session, incident_id, "system", "escalated", {"reason": f"Agent exception: {exc}"})
        event_bus.publish(incident_id, "incident_escalated", "escalated", "Agent execution error", str(exc))


def _run_graph_resume(incident_id: str, resume_payload: dict[str, Any]) -> None:
    graph = get_graph()
    config = {"configurable": {"thread_id": incident_id}}
    try:
        graph.invoke(Command(resume=resume_payload), config=config)
    except Exception as exc:
        with get_session() as session:
            row = session.get(IncidentRow, incident_id)
            if row and row.status not in {"resolved", "escalated"}:
                row.status = "escalated"
                row.resolved_at = utc_iso()
                session.commit()
            append_audit(session, incident_id, "system", "escalated", {"reason": f"Resume error: {exc}"})
        event_bus.publish(incident_id, "incident_escalated", "escalated", "Agent resume error", str(exc))


def _run_override_execution(incident_id: str, proposal_id: str, approval_dict: dict[str, Any]) -> None:
    with get_session() as session:
        prop = session.get(ProposalRow, proposal_id)
        inc = session.get(IncidentRow, incident_id)
        if not prop or not inc:
            return
        inc.status = "executing"
        session.commit()
        params = json.loads(prop.params_json or "{}")
        ev_ids = json.loads(prop.evidence_ids or "[]")
        baseline = inc.baseline_p95_ms
        action = prop.action
        target = prop.target
        expected_impact = prop.expected_impact

    facts = aggregate_incident_facts(incident_id)
    ex_res = execute_action(
        incident_id=incident_id,
        proposal=ActionProposalInput(
            action=action,
            target=target,
            params=params,
            evidence_ids=ev_ids,
            expected_impact=expected_impact,
        ),
        facts=facts,
        requester_role="admin",
        approval=approval_dict,
    )
    event_bus.publish(
        incident_id,
        "action_executed" if ex_res.executed else "execution_failed",
        "executed" if ex_res.executed else "blocked",
        f"Admin Override Execute · {action}({target})",
        ex_res.output,
    )
    if not ex_res.executed:
        with get_session() as session:
            inc = session.get(IncidentRow, incident_id)
            if inc:
                inc.status = "escalated"
                inc.resolved_at = utc_iso()
                session.commit()
            append_audit(session, incident_id, "system", "escalated", {"reason": ex_res.output})
        return

    with get_session() as session:
        inc = session.get(IncidentRow, incident_id)
        if inc:
            inc.status = "verifying"
            session.commit()

    ver_res = verify_recovery(incident_id=incident_id, baseline_p95_ms=baseline)
    with get_session() as session:
        inc = session.get(IncidentRow, incident_id)
        if inc:
            inc.status = "resolved" if ver_res.recovered else "escalated"
            inc.resolved_at = utc_iso()
            session.commit()
        append_audit(session, incident_id, "system", "resolved" if ver_res.recovered else "escalated", ver_res.model_dump())


def start_incident_investigation(req: CreateIncidentRequest, background: bool = True) -> dict[str, Any]:
    alert_dict = {
        "name": req.name,
        "service": req.service,
        "severity": req.severity,
        "description": req.description,
        "started_at": req.started_at or utc_iso(),
    }
    with get_session() as session:
        inc_id = next_id(session, IncidentRow, "INC-", width=4)
        row = IncidentRow(
            id=inc_id,
            alert_json=json.dumps(alert_dict),
            service=req.service,
            status="investigating",
            created_at=utc_iso(),
            scenario=req.scenario,
            tool_calls=0,
            baseline_p95_ms=50.0,
            llm_mode=RootRelayLLMClient().mode_label,
        )
        session.add(row)
        session.commit()
        append_audit(session, inc_id, "system", "incident_created", {"alert": alert_dict, "scenario": req.scenario})

    event_bus.publish(
        inc_id,
        "incident_created",
        "info",
        f"Incident {inc_id} opened · {req.name}",
        req.description,
    )

    state = CaseState(
        incident_id=inc_id,
        alert=alert_dict,
        requester_role=req.requester_role,
        started_epoch=time.time(),
        status="investigating",
    )

    if background:
        t = threading.Thread(target=_run_graph_start, args=(inc_id, state), daemon=True, name=f"agent-{inc_id}")
        t.start()
    else:
        _run_graph_start(inc_id, state)

    return {"incident_id": inc_id, "status": "investigating", "alert": alert_dict}


@app.get("/health")
def health() -> dict[str, Any]:
    llm = RootRelayLLMClient()
    return {"status": "ok", "service": "rootrelay-backend", "llm_mode": llm.mode_label}


@app.post("/incidents")
def create_incident(req: CreateIncidentRequest) -> dict[str, Any]:
    return start_incident_investigation(req, background=True)


@app.get("/incidents")
def list_incidents() -> dict[str, Any]:
    with get_session() as session:
        rows = session.query(IncidentRow).order_by(IncidentRow.id.desc()).all()
    items = []
    for r in rows:
        alert = json.loads(r.alert_json or "{}")
        bundle = build_incident_bundle(r.id)
        inc_meta = bundle["incident"] if bundle else {}
        items.append(
            {
                "id": r.id,
                "alert_name": alert.get("name", "Incident"),
                "service": r.service,
                "severity": alert.get("severity", "critical"),
                "status": r.status,
                "scenario": r.scenario,
                "created_at": r.created_at,
                "resolved_at": r.resolved_at,
                "mttr_seconds": inc_meta.get("mttr_seconds"),
                "tool_calls": r.tool_calls,
                "llm_mode": r.llm_mode,
            }
        )
    return {"incidents": items}


@app.get("/incidents/{incident_id}")
def get_incident(incident_id: str) -> dict[str, Any]:
    bundle = build_incident_bundle(incident_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found")
    timeline = event_bus.history(incident_id)
    if not timeline:
        # Reconstruct timeline cleanly from persisted audit_log if server restarted
        for entry in bundle["audit_log"]:
            cat = "read"
            if "block" in entry["event"]:
                cat = "blocked"
            elif "approval" in entry["event"]:
                cat = "approval"
            elif "execute" in entry["event"]:
                cat = "executed"
            elif entry["event"] in {"resolved", "verify"}:
                cat = "verified"
            elif entry["event"] == "escalated":
                cat = "escalated"
            timeline.append(
                {
                    "ts": entry["ts"],
                    "incident_id": incident_id,
                    "type": entry["event"],
                    "category": cat,
                    "title": entry["event"].replace("_", " ").title(),
                    "detail": json.dumps(entry["payload"])[:220],
                    "data": entry["payload"],
                    "by": entry["payload"].get("by"),
                }
            )
    bundle["timeline"] = timeline
    return bundle


@app.get("/incidents/{incident_id}/stream")
async def stream_incident(incident_id: str):
    bundle = build_incident_bundle(incident_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found")

    past, queue = event_bus.subscribe(incident_id)

    async def event_generator():
        try:
            for item in past:
                yield {"event": item["type"], "data": json.dumps(item)}
            while True:
                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield {"event": msg["type"], "data": json.dumps(msg)}
                except asyncio.TimeoutError:
                    yield {"event": "heartbeat", "data": json.dumps({"ts": utc_iso()})}
        finally:
            event_bus.unsubscribe(incident_id, queue)

    return EventSourceResponse(event_generator())


@app.post("/incidents/{incident_id}/approvals")
def submit_approval(incident_id: str, req: ApprovalRequest) -> dict[str, Any]:
    with get_session() as session:
        inc = session.get(IncidentRow, incident_id)
        if inc is None:
            raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found")
        inc_status = inc.status
        prop = session.get(ProposalRow, req.proposal_id)
        if prop is None or prop.incident_id != incident_id:
            raise HTTPException(status_code=404, detail=f"Proposal {req.proposal_id} not found for {incident_id}")

        params = json.loads(prop.params_json or "{}")
        ev_ids = json.loads(prop.evidence_ids or "[]")
        action = prop.action
        target = prop.target

    catalog = load_catalog()
    spec = catalog.get(action, {})
    allowed_roles = spec.get("roles", [])

    if req.decision == "override":
        if req.role != "admin":
            with get_session() as session:
                append_audit(
                    session,
                    incident_id,
                    "human",
                    "override_denied",
                    {"approver": req.approver, "role": req.role, "proposal_id": req.proposal_id},
                )
            raise HTTPException(status_code=403, detail="Only 'admin' role may override a BLOCK decision")
    elif req.decision == "approve" and req.role not in allowed_roles:
        with get_session() as session:
            append_audit(
                session,
                incident_id,
                "human",
                "approval_denied_rbac",
                {"approver": req.approver, "role": req.role, "allowed_roles": allowed_roles, "proposal_id": req.proposal_id},
            )
        raise HTTPException(
            status_code=403,
            detail=f"Role '{req.role}' is not allowed to approve {action} (allowed: {allowed_roles})",
        )

    token_hash = compute_approval_token(action, target, params, ev_ids, incident_id)
    bundle = build_incident_bundle(incident_id)
    pending = (bundle or {}).get("pending_approval") or {}
    expires_at = pending.get("expires_at") or default_expiry_iso()

    approval_payload = {
        "proposal_id": req.proposal_id,
        "decision": req.decision,
        "approver": req.approver.strip(),
        "role": req.role,
        "reason": req.reason.strip(),
        "token_hash": token_hash,
        "expires_at": expires_at,
    }

    if req.decision == "override":
        with get_session() as session:
            app_id = next_id(session, ApprovalRow, "APP-", width=4)
            session.add(
                ApprovalRow(
                    id=app_id,
                    proposal_id=req.proposal_id,
                    incident_id=incident_id,
                    approver=req.approver.strip(),
                    role=req.role,
                    decision="override",
                    reason=req.reason.strip(),
                    token_hash=token_hash,
                    expires_at=expires_at,
                    created_at=utc_iso(),
                )
            )
            session.commit()
            append_audit(session, incident_id, "human", "admin_override", approval_payload)
        event_bus.publish(
            incident_id,
            "admin_override",
            "approval",
            f"Admin Override by {req.approver} ({req.role})",
            req.reason.strip(),
        )
        t = threading.Thread(
            target=_run_override_execution,
            args=(incident_id, req.proposal_id, approval_payload),
            daemon=True,
        )
        t.start()
        return {"accepted": True, "mode": "override", "token_hash": token_hash}

    if inc_status != "awaiting_approval":
        raise HTTPException(status_code=409, detail=f"Incident {incident_id} is not awaiting approval (status={inc_status})")

    t = threading.Thread(
        target=_run_graph_resume,
        args=(incident_id, approval_payload),
        daemon=True,
        name=f"resume-{incident_id}",
    )
    t.start()
    return {"accepted": True, "decision": req.decision, "token_hash": token_hash}


@app.get("/incidents/{incident_id}/report")
def get_incident_report(incident_id: str, format: Literal["json", "markdown"] = Query(default="json")):
    bundle = build_incident_bundle(incident_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"Incident {incident_id} not found")
    if format == "markdown":
        return PlainTextResponse(content=bundle["report"]["markdown"], media_type="text/markdown")
    return JSONResponse(content=bundle["report"]["json"])


@app.get("/evidence/{evidence_id}")
def read_evidence(evidence_id: str) -> dict[str, Any]:
    rec = get_evidence(evidence_id)
    if rec is None:
        raise HTTPException(status_code=404, detail=f"Evidence {evidence_id} not found")
    return rec.model_dump()


@app.post("/scenarios/reset")
def reset_scenario_endpoint() -> dict[str, Any]:
    try:
        return reset_demo_stack()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to reset demo stack: {exc}") from exc


@app.post("/scenarios/{name}/run")
def run_scenario(name: str) -> dict[str, Any]:
    if name not in SCENARIO_NAMES:
        raise HTTPException(status_code=400, detail=f"Unknown scenario '{name}'. Valid: {SCENARIO_NAMES}")
    try:
        injected = inject_fault(name)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Fault injection failed for '{name}': {exc}") from exc

    alert = injected["alert"]
    res = start_incident_investigation(
        CreateIncidentRequest(
            name=alert["name"],
            service=alert["service"],
            severity=alert["severity"],
            description=alert["description"],
            scenario=name,
            requester_role="admin",
        ),
        background=True,
    )
    return {"scenario": name, **res}


@app.post("/admin/tools/logs_blind")
def toggle_logs_blind(req: LogsBlindRequest) -> dict[str, Any]:
    set_logs_blind(req.enabled)
    return {"logs_blind": req.enabled}


@app.get("/metrics/live")
def live_metrics() -> dict[str, Any]:
    shop_url = os.getenv("SHOP_API_URL", "http://127.0.0.1:8001").rstrip("/")
    dep_url = os.getenv("DEPLOYER_URL", "http://127.0.0.1:8002").rstrip("/")
    metrics: dict[str, Any] = {}
    health_data: dict[str, Any] = {"status": "unreachable", "version": "unknown"}
    releases_data: dict[str, Any] = {}

    with httpx.Client(timeout=2.5) as client:
        try:
            r = client.get(f"{shop_url}/metrics/summary", params={"window_sec": 300, "bucket_sec": 10})
            if r.status_code == 200:
                metrics = r.json()
        except Exception:
            pass
        try:
            h = client.get(f"{shop_url}/health")
            health_data = h.json() if h.headers.get("content-type", "").startswith("application/json") else {"status": h.status_code}
            health_data["http_status"] = h.status_code
        except Exception:
            pass
        try:
            d = client.get(f"{dep_url}/releases", params={"limit": 5})
            if d.status_code == 200:
                releases_data = d.json()
        except Exception:
            pass

    return {"metrics": metrics, "health": health_data, "releases": releases_data}


@app.get("/llm/status")
def llm_status() -> dict[str, Any]:
    client = RootRelayLLMClient()
    return {
        "configured": client.uses_live_llm,
        "model": client.model if client.uses_live_llm else None,
        "provider": "gemini" if client.is_gemini else ("openai-compatible" if client.uses_live_llm else "rules"),
        "mode_label": client.mode_label,
        "runtime": get_runtime_llm_config(),
    }


@app.post("/llm/config")
def llm_config(req: LlmConfigRequest) -> dict[str, Any]:
    set_runtime_llm_config(mode=req.mode, base_url=req.base_url, model=req.model, api_key=req.api_key)
    reset_graph_cache()
    return llm_status()


@app.post("/llm/test")
def llm_test(req: LlmTestRequest | None = None) -> dict[str, Any]:
    req = req or LlmTestRequest()
    if req.mode == "rules":
        return {"ok": False, "model": None, "provider": "rules", "latency_ms": 0, "error": "Rule-based mode selected"}
    if req.mode == "browser":
        client = RootRelayLLMClient(
            base_url=req.base_url,
            model=req.model,
            api_key=req.api_key,
            provider="auto",
        )
    else:
        client = RootRelayLLMClient()
    return client.test_connection()


@app.get("/settings")
def get_settings() -> dict[str, Any]:
    return {"pace": get_pace_mode()}


@app.post("/settings")
def update_settings(req: PaceRequest) -> dict[str, Any]:
    return {"pace": set_pace_mode(req.pace)}


@app.get("/gateway/catalog")
def gateway_catalog() -> dict[str, Any]:
    return {"actions": load_catalog()}


@app.post("/gateway/evaluate")
def gateway_evaluate(req: GatewayEvalRequest) -> dict[str, Any]:
    bundle = build_incident_bundle(req.incident_id)
    if bundle is None:
        raise HTTPException(status_code=404, detail=f"Incident {req.incident_id} not found")
    facts = aggregate_incident_facts(req.incident_id)
    ev_ids = [e["id"] for e in bundle["evidence"] if e["status"] == "ok" and e["tool"] != "verify_window"]
    gd = decide(
        ActionProposalInput(action=req.action, target=req.target, evidence_ids=ev_ids),
        facts,
        requester_role=req.role,
    )
    return gd.model_dump()


@app.get("/telemetry/live")
def telemetry_live() -> dict[str, Any]:
    shop_url = os.getenv("SHOP_API_URL", "http://127.0.0.1:8001").rstrip("/")
    dep_url = os.getenv("DEPLOYER_URL", "http://127.0.0.1:8002").rstrip("/")
    metrics: dict[str, Any] = {}
    health_data: dict[str, Any] = {"status": "unreachable", "version": "unknown", "http_status": 0}
    logs_data: list[dict[str, Any]] = []
    db_health: dict[str, Any] = {"up": False}
    releases_data: dict[str, Any] = {"active_version": "unknown", "releases": []}

    with httpx.Client(timeout=2.5) as client:
        try:
            r = client.get(f"{shop_url}/metrics/summary", params={"window_sec": 300, "bucket_sec": 10})
            if r.status_code == 200:
                metrics = r.json()
        except Exception:
            pass
        try:
            h = client.get(f"{shop_url}/health")
            health_data = h.json() if h.headers.get("content-type", "").startswith("application/json") else {"status": str(h.status_code)}
            health_data["http_status"] = h.status_code
        except Exception:
            pass
        try:
            lg = client.get(f"{shop_url}/admin/logs", params={"since_sec": 600, "limit": 50})
            if lg.status_code == 200:
                logs_data = lg.json().get("logs", [])
        except Exception:
            pass
        try:
            db = client.get(f"{shop_url}/admin/db_health")
            if db.status_code == 200:
                db_health = db.json()
        except Exception:
            pass
        try:
            d = client.get(f"{dep_url}/releases", params={"limit": 10})
            if d.status_code == 200:
                releases_data = d.json()
        except Exception:
            pass

    return {
        "metrics": metrics,
        "health": health_data,
        "logs": logs_data,
        "db_health": db_health,
        "releases": releases_data,
        "logs_blind": is_logs_blind(),
    }


@app.get("/eval/latest")
def get_latest_eval() -> dict[str, Any]:
    results_dir = Path("eval/results")
    if not results_dir.exists():
        return {"available": False}
    json_files = sorted(results_dir.glob("*.json"))
    if not json_files:
        return {"available": False}
    latest = json_files[-1]
    data = json.loads(latest.read_text(encoding="utf-8"))
    md_path = latest.with_suffix(".md")
    return {
        "available": True,
        "file": latest.name,
        "data": data,
        "markdown": md_path.read_text(encoding="utf-8") if md_path.exists() else "",
    }


_DASHBOARD_DIST = Path(__file__).resolve().parent.parent / "dashboard" / "dist"
if _DASHBOARD_DIST.is_dir():
    app.mount("/", StaticFiles(directory=str(_DASHBOARD_DIST), html=True), name="dashboard")
