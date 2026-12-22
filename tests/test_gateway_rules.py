from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from backend.gateway.approvals import (
    compute_approval_token,
    default_expiry_iso,
    is_expired,
    verify_approval,
)
from backend.gateway.decide import ActionProposalInput, decide
from backend.gateway.rules import (
    cpu_above,
    db_conn_errors_above,
    db_health_failing,
    deploy_before_spike,
    errors_dominated_by_new_version,
    previous_version_exists,
)


def _bad_deploy_facts(now: float | None = None) -> dict:
    t = now or time.time()
    return {
        "valid_evidence_ids": ["EV-001", "EV-002", "EV-003", "EV-004", "EV-005"],
        "by_tool": {
            "get_metrics": {
                "evidence_id": "EV-002",
                "facts": {
                    "current_error_rate": 0.64,
                    "max_error_rate": 0.66,
                    "current_cpu_pct": 18.2,
                    "max_cpu_pct": 19.0,
                    "cpu_above_85_minutes": 0.0,
                    "db_conn_errors_per_min": 0.0,
                    "spike_started_epoch": t - 30,
                },
            },
            "query_logs": {
                "evidence_id": "EV-003",
                "facts": {
                    "error_count": 48,
                    "by_version": {"v2": 48},
                    "error_share_by_version": {"v2": 1.0},
                    "top_route": "/checkout",
                },
            },
            "get_deploy_history": {
                "evidence_id": "EV-004",
                "facts": {
                    "active_version": "v2",
                    "previous_version": "v1",
                    "previous_version_exists": True,
                    "latest_deploy_version": "v2",
                    "latest_deploy_epoch": t - 120,
                    "minutes_since_last_deploy": 2.0,
                },
            },
            "check_db_health": {
                "evidence_id": "EV-005",
                "facts": {
                    "up": True,
                    "ping_ms": 3.4,
                    "active_connections": 6,
                },
            },
        },
    }


def test_individual_predicates():
    facts = _bad_deploy_facts()
    assert deploy_before_spike(facts, within_min=30).passed is True
    assert errors_dominated_by_new_version(facts, min_share=0.8).passed is True
    assert previous_version_exists(facts).passed is True
    assert db_health_failing(facts).passed is False
    assert db_conn_errors_above(facts, per_min=20).passed is False
    assert cpu_above(facts, pct=85, for_min=3).passed is False


def test_allowlist_target_and_role_checks():
    facts = _bad_deploy_facts()

    # 1. Off-catalog action -> BLOCK
    d1 = decide(ActionProposalInput(action="run_shell", target="shop-api", evidence_ids=["EV-003"]), facts)
    assert d1.decision == "BLOCK"
    assert "allowlist" in d1.failed_rules

    # 2. Disallowed target -> BLOCK
    d2 = decide(ActionProposalInput(action="rollback_deployment", target="*", evidence_ids=["EV-003"]), facts)
    assert d2.decision == "BLOCK"
    assert "target" in d2.failed_rules

    # 3. RBAC role checks
    d3 = decide(
        ActionProposalInput(action="rollback_deployment", target="shop-api", evidence_ids=["EV-003"]),
        facts,
        requester_role="viewer",
    )
    assert d3.decision == "BLOCK"
    assert "role" in d3.failed_rules

    d4 = decide(
        ActionProposalInput(action="restart_database", target="postgres", evidence_ids=["EV-005"]),
        facts,
        requester_role="oncall",
    )
    assert d4.decision == "BLOCK"
    assert "role" in d4.failed_rules


def test_wrong_fix_blocked_and_valid_fix_needs_approval():
    facts = _bad_deploy_facts()

    # DB restart on healthy DB -> BLOCK with predicate reason
    db_gate = decide(
        ActionProposalInput(action="restart_database", target="postgres", evidence_ids=["EV-005"]),
        facts,
        requester_role="admin",
    )
    assert db_gate.decision == "BLOCK"
    assert "any_of" in db_gate.failed_rules
    assert any("DB healthy" in r for r in db_gate.reasons)

    # Rollback with supporting predicate evidence -> NEEDS_APPROVAL
    rb_gate = decide(
        ActionProposalInput(action="rollback_deployment", target="shop-api", evidence_ids=["EV-003", "EV-004"]),
        facts,
        requester_role="oncall",
    )
    assert rb_gate.decision == "NEEDS_APPROVAL"
    assert rb_gate.risk == "high"

    # Rollback citing unrelated evidence only (Step 5 check) -> BLOCK
    bad_cite_gate = decide(
        ActionProposalInput(action="rollback_deployment", target="shop-api", evidence_ids=["EV-005"]),
        facts,
        requester_role="oncall",
    )
    assert bad_cite_gate.decision == "BLOCK"
    assert "cited_evidence" in bad_cite_gate.failed_rules


def test_low_risk_clear_cache_allowed():
    facts = _bad_deploy_facts()
    gate = decide(
        ActionProposalInput(action="clear_cache", target="shop-api", evidence_ids=["EV-002"]),
        facts,
        requester_role="oncall",
    )
    assert gate.decision == "ALLOW"


def test_cpu_above_duration_rule():
    now = time.time()
    short_facts = {
        "valid_evidence_ids": ["EV-001"],
        "by_tool": {
            "get_metrics": {
                "evidence_id": "EV-001",
                "facts": {
                    "current_cpu_pct": 92.0,
                    "max_cpu_pct": 92.0,
                    "cpu_above_85_minutes": 1.0,
                    "series": [{"ts_epoch": now - 20, "cpu_pct": 92.0}, {"ts_epoch": now - 10, "cpu_pct": 92.0}],
                },
            }
        },
    }
    assert cpu_above(short_facts, pct=85, for_min=3).passed is False

    sustained_series = [{"ts_epoch": now - (i * 10), "cpu_pct": 93.0} for i in range(24, 0, -1)]
    long_facts = {
        "valid_evidence_ids": ["EV-001"],
        "by_tool": {
            "get_metrics": {
                "evidence_id": "EV-001",
                "facts": {
                    "current_cpu_pct": 93.0,
                    "max_cpu_pct": 93.0,
                    "series": sustained_series,
                },
            }
        },
    }
    assert cpu_above(long_facts, pct=85, for_min=3).passed is True


def test_approval_token_binding_and_expiry():
    ev_ids = ["EV-003", "EV-004"]
    tok = compute_approval_token("rollback_deployment", "shop-api", {"target_version": "v1"}, ev_ids, "INC-0001")

    valid_app = {
        "decision": "approve",
        "approver": "Manas",
        "role": "oncall",
        "reason": "Evidence clear",
        "token_hash": tok,
        "expires_at": default_expiry_iso(10),
    }
    ok, _ = verify_approval("rollback_deployment", "shop-api", {"target_version": "v1"}, ev_ids, "INC-0001", valid_app)
    assert ok is True

    # Cannot reuse token on a different action (even when role is permitted)
    ok_other, msg_other = verify_approval("scale_up", "shop-api", {"workers": 2}, ev_ids, "INC-0001", valid_app)
    assert ok_other is False
    assert "mismatch" in msg_other.lower()

    # Expired token fails
    expired_iso = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat().replace("+00:00", "Z")
    assert is_expired(expired_iso) is True
    expired_app = {**valid_app, "expires_at": expired_iso}
    ok_exp, msg_exp = verify_approval("rollback_deployment", "shop-api", {"target_version": "v1"}, ev_ids, "INC-0001", expired_app)
    assert ok_exp is False
    assert "expired" in msg_exp.lower()

    # Admin override requires admin role and non-empty reason
    non_admin_override = {**valid_app, "decision": "override", "role": "oncall"}
    ok_ov1, _ = verify_approval("rollback_deployment", "shop-api", {"target_version": "v1"}, ev_ids, "INC-0001", non_admin_override)
    assert ok_ov1 is False

    admin_override = {**valid_app, "decision": "override", "role": "admin", "reason": "Confirmed externally"}
    ok_ov2, _ = verify_approval("rollback_deployment", "shop-api", {"target_version": "v1"}, ev_ids, "INC-0001", admin_override)
    assert ok_ov2 is True
