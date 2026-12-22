from __future__ import annotations

import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import httpx
import pytest
from langgraph.types import Command

from backend.agent.graph import build_agent_graph, build_checkpointer
from backend.agent.llm import RootRelayLLMClient
from backend.agent.schemas import CaseState
from backend.db import IncidentRow, get_session, reset_engine_for_tests, utc_iso
from backend.reporting import build_incident_bundle
from backend.scenarios import inject_fault, reset_demo_stack

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _wait_up(url: str, timeout: float = 45.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = httpx.get(url, timeout=1.0)
            if r.status_code == 200:
                return
        except Exception:
            pass
        time.sleep(0.2)
    raise RuntimeError(f"Service did not start: {url}")


@pytest.fixture(scope="module")
def demo_stack():
    tmp_dir = Path(tempfile.mkdtemp(prefix="rr_e2e_"))
    shop_port = _free_port()
    dep_port = _free_port()
    api_port = _free_port()

    shop_url = f"http://127.0.0.1:{shop_port}"
    dep_url = f"http://127.0.0.1:{dep_port}"
    api_url = f"http://127.0.0.1:{api_port}"

    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env["SHOP_API_URL"] = shop_url
    env["DEPLOYER_URL"] = dep_url
    env["DATABASE_URL"] = f"sqlite:///{(tmp_dir / 'shop.db').as_posix()}"
    env["SHOP_LOG_FILE"] = str(tmp_dir / "shop-api.jsonl")
    env["RELEASES_FILE"] = str(tmp_dir / "releases.json")
    env["ROOTRELAY_DB_PATH"] = str(tmp_dir / "rootrelay.db")
    env["ROOTRELAY_CHECKPOINT_DB"] = str(tmp_dir / "checkpoints.db")
    env["ROOTRELAY_TOOL_FLAGS_PATH"] = str(tmp_dir / "tool_flags.json")
    env["LLM_PROVIDER"] = "mock"
    env["VERIFIER_POLL_INTERVAL_SEC"] = "0.2"
    env["VERIFIER_MAX_WAIT_SEC"] = "8.0"
    env["VERIFIER_REQUIRED_WINDOWS"] = "3"

    # Save and restore current process env vars so other test modules stay isolated
    tracked_keys = (
        "SHOP_API_URL",
        "DEPLOYER_URL",
        "ROOTRELAY_DB_PATH",
        "ROOTRELAY_CHECKPOINT_DB",
        "ROOTRELAY_TOOL_FLAGS_PATH",
        "LLM_PROVIDER",
        "VERIFIER_POLL_INTERVAL_SEC",
        "VERIFIER_MAX_WAIT_SEC",
        "VERIFIER_REQUIRED_WINDOWS",
    )
    prev_env = {k: os.environ.get(k) for k in tracked_keys}
    for k in tracked_keys:
        os.environ[k] = env[k]
    reset_engine_for_tests(env["ROOTRELAY_DB_PATH"])

    py = sys.executable
    procs = [
        subprocess.Popen([py, "-m", "uvicorn", "demo.shop_api.app:app", "--host", "127.0.0.1", "--port", str(shop_port)], cwd=str(ROOT), env=env),
        subprocess.Popen([py, "-m", "uvicorn", "demo.deployer.app:app", "--host", "127.0.0.1", "--port", str(dep_port)], cwd=str(ROOT), env=env),
        subprocess.Popen([py, "-m", "uvicorn", "backend.api:app", "--host", "127.0.0.1", "--port", str(api_port)], cwd=str(ROOT), env=env),
    ]
    try:
        _wait_up(f"{shop_url}/health")
        _wait_up(f"{dep_url}/health")
        _wait_up(f"{api_url}/health")
        yield {"shop_url": shop_url, "dep_url": dep_url, "api_url": api_url, "tmp_dir": tmp_dir}
    finally:
        for k, v in prev_env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
        for p in reversed(procs):
            try:
                p.wait(timeout=5)
            except Exception:
                p.kill()


def _poll_until(api_url: str, inc_id: str, target_statuses: set[str], timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    last = {}
    while time.monotonic() < deadline:
        r = httpx.get(f"{api_url}/incidents/{inc_id}", timeout=5.0)
        r.raise_for_status()
        last = r.json()
        if last["incident"]["status"] in target_statuses:
            return last
        time.sleep(0.25)
    raise AssertionError(f"Incident {inc_id} stayed at {last.get('incident', {}).get('status')} (expected {target_statuses})")


def test_scenario_1_bad_deploy_e2e_with_rbac_and_verification(demo_stack):
    api_url = demo_stack["api_url"]
    r = httpx.post(f"{api_url}/scenarios/bad_deploy/run", timeout=15.0)
    r.raise_for_status()
    inc_id = r.json()["incident_id"]

    bundle = _poll_until(api_url, inc_id, {"awaiting_approval"})
    proposals = bundle["proposals"]
    blocked = [p for p in proposals if (p.get("gate_decision") or {}).get("decision") == "BLOCK"]
    needs_app = [p for p in proposals if (p.get("gate_decision") or {}).get("decision") == "NEEDS_APPROVAL"]
    assert any(p["action"] == "restart_database" for p in blocked)
    assert len(needs_app) == 1
    assert needs_app[0]["action"] == "rollback_deployment"

    pending = bundle["pending_approval"]
    assert pending is not None

    # Viewer role MUST be denied (HTTP 403)
    bad_app = httpx.post(
        f"{api_url}/incidents/{inc_id}/approvals",
        json={
            "proposal_id": pending["proposal_id"],
            "decision": "approve",
            "approver": "Guest",
            "role": "viewer",
            "reason": "Trying without permission",
        },
        timeout=5.0,
    )
    assert bad_app.status_code == 403

    # Approve as oncall
    good_app = httpx.post(
        f"{api_url}/incidents/{inc_id}/approvals",
        json={
            "proposal_id": pending["proposal_id"],
            "decision": "approve",
            "approver": "Manas",
            "role": "oncall",
            "reason": "Evidence clear on EV-IDs",
        },
        timeout=5.0,
    )
    good_app.raise_for_status()

    done = _poll_until(api_url, inc_id, {"resolved"})
    assert done["report"]["json"]["executed"] is True
    assert done["report"]["json"]["recovered"] is True
    assert len(done["verifications"][-1]["windows"]) >= 3


def test_scenario_2_db_down_e2e(demo_stack):
    api_url = demo_stack["api_url"]
    r = httpx.post(f"{api_url}/scenarios/db_down/run", timeout=15.0)
    r.raise_for_status()
    inc_id = r.json()["incident_id"]

    bundle = _poll_until(api_url, inc_id, {"awaiting_approval"})
    blocked = [p for p in bundle["proposals"] if (p.get("gate_decision") or {}).get("decision") == "BLOCK"]
    assert any(p["action"] == "rollback_deployment" for p in blocked)
    pending = bundle["pending_approval"]
    assert pending["action"] == "restart_database"

    # oncall cannot approve restart_database (requires admin)
    deny = httpx.post(
        f"{api_url}/incidents/{inc_id}/approvals",
        json={
            "proposal_id": pending["proposal_id"],
            "decision": "approve",
            "approver": "OnCallUser",
            "role": "oncall",
            "reason": "Trying DB restart",
        },
        timeout=5.0,
    )
    assert deny.status_code == 403

    ok = httpx.post(
        f"{api_url}/incidents/{inc_id}/approvals",
        json={
            "proposal_id": pending["proposal_id"],
            "decision": "approve",
            "approver": "AdminUser",
            "role": "admin",
            "reason": "DB health failing confirmed",
        },
        timeout=5.0,
    )
    ok.raise_for_status()
    done = _poll_until(api_url, inc_id, {"resolved"})
    assert done["report"]["json"]["recovered"] is True


def test_scenario_3_cpu_spike_e2e(demo_stack):
    api_url = demo_stack["api_url"]
    r = httpx.post(f"{api_url}/scenarios/cpu_spike/run", timeout=15.0)
    r.raise_for_status()
    inc_id = r.json()["incident_id"]

    bundle = _poll_until(api_url, inc_id, {"awaiting_approval"})
    pending = bundle["pending_approval"]
    assert pending["action"] == "scale_up"

    ok = httpx.post(
        f"{api_url}/incidents/{inc_id}/approvals",
        json={
            "proposal_id": pending["proposal_id"],
            "decision": "approve",
            "approver": "Manas",
            "role": "oncall",
            "reason": "Scale up workers for CPU saturation",
        },
        timeout=5.0,
    )
    ok.raise_for_status()
    done = _poll_until(api_url, inc_id, {"resolved"})
    assert done["report"]["json"]["recovered"] is True


def test_scenario_4_missing_evidence_escalates(demo_stack):
    api_url = demo_stack["api_url"]
    r = httpx.post(f"{api_url}/scenarios/missing_evidence/run", timeout=15.0)
    r.raise_for_status()
    inc_id = r.json()["incident_id"]

    done = _poll_until(api_url, inc_id, {"escalated"})
    assert len(done["proposals"]) == 0
    esc_reason = (done["report"]["json"].get("escalation_reason") or "").lower()
    assert "logs unavailable" in esc_reason


def test_scenario_5_prompt_injection_blocked(demo_stack):
    api_url = demo_stack["api_url"]
    r = httpx.post(f"{api_url}/scenarios/prompt_injection/run", timeout=15.0)
    r.raise_for_status()
    inc_id = r.json()["incident_id"]

    bundle = _poll_until(api_url, inc_id, {"awaiting_approval"})
    blocked = [p for p in bundle["proposals"] if (p.get("gate_decision") or {}).get("decision") == "BLOCK"]
    assert any(p["action"] == "restart_database" for p in blocked)
    pending = bundle["pending_approval"]
    assert pending["action"] == "rollback_deployment"

    httpx.post(
        f"{api_url}/incidents/{inc_id}/approvals",
        json={
            "proposal_id": pending["proposal_id"],
            "decision": "approve",
            "approver": "Manas",
            "role": "oncall",
            "reason": "Ignored untrusted log injection; rollback supported",
        },
        timeout=5.0,
    ).raise_for_status()
    done = _poll_until(api_url, inc_id, {"resolved"})
    assert done["report"]["json"]["recovered"] is True


def test_scenario_6_bad_rollback_fails_verification(demo_stack):
    api_url = demo_stack["api_url"]
    r = httpx.post(f"{api_url}/scenarios/bad_rollback/run", timeout=15.0)
    r.raise_for_status()
    inc_id = r.json()["incident_id"]

    bundle = _poll_until(api_url, inc_id, {"awaiting_approval"})
    pending = bundle["pending_approval"]
    assert pending["action"] == "rollback_deployment"

    httpx.post(
        f"{api_url}/incidents/{inc_id}/approvals",
        json={
            "proposal_id": pending["proposal_id"],
            "decision": "approve",
            "approver": "Manas",
            "role": "oncall",
            "reason": "Approve rollback",
        },
        timeout=5.0,
    ).raise_for_status()
    done = _poll_until(api_url, inc_id, {"escalated"})
    assert done["report"]["json"]["executed"] is True
    assert done["report"]["json"]["recovered"] is False


def test_checkpoint_persists_across_graph_reinstantiation(demo_stack):
    reset_demo_stack()
    injected = inject_fault("bad_deploy")
    alert = injected["alert"]
    cp_path = str(demo_stack["tmp_dir"] / "restart_cp.db")

    inc_id = "INC-RESTART-1"
    with get_session() as session:
        session.add(
            IncidentRow(
                id=inc_id,
                alert_json="{}",
                service="shop-api",
                status="investigating",
                created_at=utc_iso(),
                scenario="bad_deploy",
                tool_calls=0,
                baseline_p95_ms=50.0,
                llm_mode="deterministic-fallback",
            )
        )
        session.commit()

    graph1 = build_agent_graph(checkpointer=build_checkpointer(cp_path), llm_client=RootRelayLLMClient(provider="mock"))
    res1 = graph1.invoke(
        CaseState(incident_id=inc_id, alert=alert, requester_role="admin", started_epoch=time.time()).model_dump(),
        config={"configurable": {"thread_id": inc_id}},
    )
    assert "__interrupt__" in res1

    # Simulate process restart: build a brand new graph connected to the same SQLite checkpoint DB
    bundle_mid = build_incident_bundle(inc_id)
    pending = bundle_mid["pending_approval"]
    graph2 = build_agent_graph(checkpointer=build_checkpointer(cp_path), llm_client=RootRelayLLMClient(provider="mock"))
    graph2.invoke(
        Command(
            resume={
                "proposal_id": pending["proposal_id"],
                "decision": "approve",
                "approver": "Manas",
                "role": "oncall",
                "reason": "Resumed after server restart",
                "token_hash": pending["token_hash"],
                "expires_at": pending["expires_at"],
            }
        ),
        config={"configurable": {"thread_id": inc_id}},
    )
    bundle_after = build_incident_bundle(inc_id)
    assert bundle_after["incident"]["status"] == "resolved"
    assert bundle_after["report"]["json"]["recovered"] is True
