from __future__ import annotations

import tempfile
import time
from pathlib import Path

from backend.db import reset_engine_for_tests
from backend.executor import execute_action
from backend.gateway.approvals import compute_approval_token, default_expiry_iso
from backend.gateway.decide import ActionProposalInput
from backend.verifier import verify_recovery


def _setup_temp_db() -> None:
    tmp_dir = Path(tempfile.mkdtemp(prefix="rr_ver_test_"))
    reset_engine_for_tests(str(tmp_dir / "test.db"))


def _healthy_deploy_facts() -> dict:
    now = time.time()
    return {
        "valid_evidence_ids": ["EV-001", "EV-002", "EV-003"],
        "by_tool": {
            "get_metrics": {
                "evidence_id": "EV-001",
                "facts": {"current_error_rate": 0.6, "db_conn_errors_per_min": 0.0, "spike_started_epoch": now - 10},
            },
            "query_logs": {
                "evidence_id": "EV-002",
                "facts": {"error_count": 20, "by_version": {"v2": 20}},
            },
            "get_deploy_history": {
                "evidence_id": "EV-003",
                "facts": {
                    "active_version": "v2",
                    "previous_version": "v1",
                    "previous_version_exists": True,
                    "latest_deploy_version": "v2",
                    "latest_deploy_epoch": now - 60,
                    "minutes_since_last_deploy": 1.0,
                },
            },
        },
    }


def test_executor_blocks_without_valid_approval():
    _setup_temp_db()
    facts = _healthy_deploy_facts()
    prop = ActionProposalInput(
        action="rollback_deployment",
        target="shop-api",
        params={"target_version": "v1"},
        evidence_ids=["EV-002", "EV-003"],
    )
    res_no_app = execute_action("INC-0001", prop, facts, requester_role="oncall", approval=None)
    assert res_no_app.executed is False
    assert "approval" in res_no_app.output.lower()

    # Wrong token hash rejected
    bad_app = {
        "decision": "approve",
        "approver": "Manas",
        "role": "oncall",
        "reason": "ok",
        "token_hash": "deadbeef",
        "expires_at": default_expiry_iso(10),
    }
    res_bad_tok = execute_action("INC-0001", prop, facts, requester_role="oncall", approval=bad_app)
    assert res_bad_tok.executed is False
    assert "mismatch" in res_bad_tok.output.lower()

    # Mismatched action TOCTOU: even with matching token for clear_cache, off-catalog fails
    off_prop = ActionProposalInput(action="drop_table", target="postgres", evidence_ids=["EV-001"])
    res_off = execute_action("INC-0001", off_prop, facts, requester_role="admin", approval=None)
    assert res_off.executed is False
    assert "policy gateway" in res_off.output.lower()


def test_verifier_requires_3_consecutive_clean_windows():
    _setup_temp_db()
    # First window fails (error_rate 0.2), then 3 clean windows -> recovered=True
    samples = iter(
        [
            {"health_status": 200, "error_rate": 0.2, "p95_latency_ms": 25.0},
            {"health_status": 200, "error_rate": 0.0, "p95_latency_ms": 22.0},
            {"health_status": 200, "error_rate": 0.005, "p95_latency_ms": 24.0},
            {"health_status": 200, "error_rate": 0.0, "p95_latency_ms": 21.0},
        ]
    )
    res = verify_recovery(
        incident_id="INC-0001",
        baseline_p95_ms=50.0,
        poll_interval_sec=0.01,
        max_wait_sec=2.0,
        required_windows=3,
        probe_fn=lambda: next(samples),
    )
    assert res.recovered is True
    assert len(res.windows) == 4
    assert len(res.evidence_ids) == 4


def test_verifier_fails_when_errors_persist_or_latency_high():
    _setup_temp_db()
    res_err = verify_recovery(
        incident_id="INC-0002",
        baseline_p95_ms=50.0,
        poll_interval_sec=0.01,
        max_wait_sec=0.1,
        required_windows=3,
        probe_fn=lambda: {"health_status": 200, "error_rate": 0.5, "p95_latency_ms": 20.0},
    )
    assert res_err.recovered is False

    # Latency > 1.5x baseline (80ms > 75ms) fails clean check
    res_lat = verify_recovery(
        incident_id="INC-0003",
        baseline_p95_ms=50.0,
        poll_interval_sec=0.01,
        max_wait_sec=0.1,
        required_windows=3,
        probe_fn=lambda: {"health_status": 200, "error_rate": 0.0, "p95_latency_ms": 80.0},
    )
    assert res_lat.recovered is False
