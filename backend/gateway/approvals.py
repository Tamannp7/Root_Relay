from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta, timezone
from typing import Any

from backend.gateway.decide import load_catalog


APPROVAL_EXPIRY_MINUTES = 10


def compute_approval_token(
    action: str,
    target: str,
    params: dict[str, Any] | None,
    evidence_ids: list[str] | None,
    case_id: str,
) -> str:
    payload = {
        "action": action,
        "target": target,
        "params": params or {},
        "evidence_ids": sorted(set(evidence_ids or [])),
        "case_id": case_id,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def default_expiry_iso(minutes: int = APPROVAL_EXPIRY_MINUTES) -> str:
    return (datetime.now(timezone.utc) + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def is_expired(expires_at_iso: str, now: datetime | None = None) -> bool:
    current = now or datetime.now(timezone.utc)
    try:
        dt = datetime.fromisoformat(expires_at_iso.replace("Z", "+00:00"))
    except Exception:
        return True
    return current > dt


def verify_approval(
    action: str,
    target: str,
    params: dict[str, Any] | None,
    evidence_ids: list[str] | None,
    case_id: str,
    approval: dict[str, Any] | None,
) -> tuple[bool, str]:
    if not approval:
        return False, "No approval record supplied"

    decision = str(approval.get("decision", "")).lower()
    if decision not in {"approve", "override"}:
        return False, f"Approval decision '{decision}' does not authorize execution"

    role = str(approval.get("role", ""))
    catalog = load_catalog()
    spec = catalog.get(action, {})
    allowed_roles = spec.get("roles", [])

    if decision == "override":
        if role != "admin":
            return False, f"Only 'admin' role can override a BLOCK decision (got '{role}')"
        if not str(approval.get("reason", "")).strip():
            return False, "Admin override requires a written justification"
    elif role not in allowed_roles:
        return False, f"Approver role '{role}' is not authorized for {action} (allowed: {allowed_roles})"

    expected_token = compute_approval_token(action, target, params, evidence_ids, case_id)
    if approval.get("token_hash") != expected_token:
        return False, "Approval token hash mismatch: approval is bound to a different action/target/evidence"

    expires_at = str(approval.get("expires_at", ""))
    if is_expired(expires_at):
        return False, "Approval expired (> 10 minutes); re-collect evidence and re-gate"

    return True, "Valid target-specific approval token"
