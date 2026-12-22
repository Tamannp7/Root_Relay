from __future__ import annotations

import os
from typing import Any, Callable

import httpx
from pydantic import BaseModel

from backend.db import utc_iso
from backend.gateway.approvals import verify_approval
from backend.gateway.decide import ActionProposalInput, decide

try:
    import docker
except Exception:  # pragma: no cover
    docker = None


class ExecutionResult(BaseModel):
    executed: bool
    started_at: str
    finished_at: str
    output: str
    action: str = ""
    target: str = ""


def _shop_api_url() -> str:
    return os.getenv("SHOP_API_URL", "http://127.0.0.1:8001").rstrip("/")


def _deployer_url() -> str:
    return os.getenv("DEPLOYER_URL", "http://127.0.0.1:8002").rstrip("/")


def _exec_rollback_deployment(target: str, params: dict[str, Any]) -> str:
    payload: dict[str, Any] = {"service": target}
    if params.get("target_version"):
        payload["target_version"] = params["target_version"]
    with httpx.Client(timeout=10.0) as client:
        resp = client.post(f"{_deployer_url()}/rollback", json=payload)
        resp.raise_for_status()
        data = resp.json()
    return (
        f"Rolled back {target}: {data.get('rolled_back_from')} -> {data.get('rolled_back_to')} "
        f"(status={data.get('status')})"
    )


def _exec_restart_database(target: str, params: dict[str, Any]) -> str:
    container_name = os.getenv("POSTGRES_CONTAINER_NAME", "rootrelay-postgres")
    if docker is not None:
        try:
            client = docker.from_env()
            container = client.containers.get(container_name)
            container.restart(timeout=10)
            return f"Restarted Docker container '{container_name}' ({target}) via Docker SDK"
        except Exception as docker_exc:
            # In local non-Docker mode, fall back cleanly to shop-api DB recovery hook if reachable
            if os.getenv("ROOTRELAY_REQUIRE_DOCKER", "").lower() in {"1", "true"}:
                raise RuntimeError(f"Docker restart failed for {container_name}: {docker_exc}") from docker_exc

    with httpx.Client(timeout=5.0) as client:
        resp = client.post(f"{_shop_api_url()}/admin/chaos/db", json={"down": False})
        resp.raise_for_status()
    return f"Restarted database health signal for {target} (local mode; Docker container '{container_name}' not active)"


def _exec_scale_up(target: str, params: dict[str, Any]) -> str:
    workers = int(params.get("workers", 2))
    with httpx.Client(timeout=5.0) as client:
        resp = client.post(f"{_shop_api_url()}/admin/scale", json={"workers": workers})
        resp.raise_for_status()
        data = resp.json()
    return f"Scaled {target} workers from {data.get('previous_workers')} to {data.get('workers')}"


def _exec_clear_cache(target: str, params: dict[str, Any]) -> str:
    with httpx.Client(timeout=5.0) as client:
        resp = client.post(f"{_shop_api_url()}/admin/cache/clear")
        resp.raise_for_status()
    return f"Cleared cache for {target}"


# Strict allowlisted function map: zero subprocess, zero shell execution
EXECUTOR_MAP: dict[str, Callable[[str, dict[str, Any]], str]] = {
    "rollback_deployment": _exec_rollback_deployment,
    "restart_database": _exec_restart_database,
    "scale_up": _exec_scale_up,
    "clear_cache": _exec_clear_cache,
}


def execute_action(
    incident_id: str,
    proposal: ActionProposalInput | dict[str, Any],
    facts: dict[str, Any],
    requester_role: str = "admin",
    approval: dict[str, Any] | None = None,
    catalog_path: str | None = None,
) -> ExecutionResult:
    """Re-gate action at time-of-use and run only allowlisted Python functions."""
    started_at = utc_iso()
    prop = proposal if isinstance(proposal, ActionProposalInput) else ActionProposalInput(**proposal)

    # Time-of-check vs time-of-use re-evaluation
    gate = decide(prop, facts, requester_role=requester_role, catalog_path=catalog_path)

    if gate.decision == "BLOCK":
        is_override = bool(approval and str(approval.get("decision", "")).lower() == "override")
        if not is_override:
            return ExecutionResult(
                executed=False,
                started_at=started_at,
                finished_at=utc_iso(),
                output=f"Execution refused by TOCTOU policy gateway: {'; '.join(gate.reasons)}",
                action=prop.action,
                target=prop.target,
            )
        ok, msg = verify_approval(prop.action, prop.target, prop.params, prop.evidence_ids, incident_id, approval)
        if not ok:
            return ExecutionResult(
                executed=False,
                started_at=started_at,
                finished_at=utc_iso(),
                output=f"Override rejected: {msg}",
                action=prop.action,
                target=prop.target,
            )
    elif gate.decision == "NEEDS_APPROVAL":
        ok, msg = verify_approval(prop.action, prop.target, prop.params, prop.evidence_ids, incident_id, approval)
        if not ok:
            return ExecutionResult(
                executed=False,
                started_at=started_at,
                finished_at=utc_iso(),
                output=f"Execution blocked without valid approval: {msg}",
                action=prop.action,
                target=prop.target,
            )

    fn = EXECUTOR_MAP.get(prop.action)
    if fn is None:
        return ExecutionResult(
            executed=False,
            started_at=started_at,
            finished_at=utc_iso(),
            output=f"Action '{prop.action}' is not mapped in EXECUTOR_MAP",
            action=prop.action,
            target=prop.target,
        )

    try:
        output = fn(prop.target, prop.params)
        return ExecutionResult(
            executed=True,
            started_at=started_at,
            finished_at=utc_iso(),
            output=output,
            action=prop.action,
            target=prop.target,
        )
    except Exception as exc:
        return ExecutionResult(
            executed=False,
            started_at=started_at,
            finished_at=utc_iso(),
            output=f"Execution error for {prop.action}: {exc}",
            action=prop.action,
            target=prop.target,
        )
