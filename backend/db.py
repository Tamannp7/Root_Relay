from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import Boolean, Column, Float, Integer, String, Text, create_engine
from sqlalchemy.orm import Session, declarative_base, sessionmaker

Base = declarative_base()


def utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


class IncidentRow(Base):
    __tablename__ = "incidents"

    id = Column(String, primary_key=True)
    alert_json = Column(Text, nullable=False)
    service = Column(String, nullable=False)
    status = Column(String, nullable=False, default="investigating")
    created_at = Column(String, nullable=False)
    resolved_at = Column(String, nullable=True)
    scenario = Column(String, nullable=True)
    tool_calls = Column(Integer, nullable=False, default=0)
    baseline_p95_ms = Column(Float, nullable=False, default=28.0)
    llm_mode = Column(String, nullable=True)


class EvidenceRow(Base):
    __tablename__ = "evidence"

    id = Column(String, primary_key=True)
    incident_id = Column(String, index=True, nullable=False)
    tool = Column(String, nullable=False)
    args_json = Column(Text, nullable=False)
    status = Column(String, nullable=False)
    facts_json = Column(Text, nullable=False)
    summary = Column(Text, nullable=False)
    excerpt = Column(Text, nullable=False)
    untrusted = Column(Boolean, nullable=False, default=False)
    collected_at = Column(String, nullable=False)


class HypothesisRow(Base):
    __tablename__ = "hypotheses"

    id = Column(String, primary_key=True)
    incident_id = Column(String, index=True, nullable=False)
    cause = Column(String, nullable=False)
    description = Column(Text, nullable=False, default="")
    confidence = Column(Float, nullable=False)
    supporting_ids = Column(Text, nullable=False)
    contradicting_ids = Column(Text, nullable=False)
    valid = Column(Boolean, nullable=False, default=True)
    validation_reason = Column(Text, nullable=True)
    created_at = Column(String, nullable=False)


class ProposalRow(Base):
    __tablename__ = "proposals"

    id = Column(String, primary_key=True)
    incident_id = Column(String, index=True, nullable=False)
    action = Column(String, nullable=False)
    target = Column(String, nullable=False)
    params_json = Column(Text, nullable=False)
    evidence_ids = Column(Text, nullable=False)
    expected_impact = Column(Text, nullable=False)
    hypothesis_cause = Column(String, nullable=True)
    created_at = Column(String, nullable=False)


class GateDecisionRow(Base):
    __tablename__ = "gate_decisions"

    id = Column(String, primary_key=True)
    proposal_id = Column(String, index=True, nullable=False)
    incident_id = Column(String, index=True, nullable=False)
    decision = Column(String, nullable=False)
    reasons_json = Column(Text, nullable=False)
    failed_rules_json = Column(Text, nullable=False, default="[]")
    risk = Column(String, nullable=False, default="high")
    blast_radius = Column(String, nullable=False, default="service")
    checked_at = Column(String, nullable=False)


class ApprovalRow(Base):
    __tablename__ = "approvals"

    id = Column(String, primary_key=True)
    proposal_id = Column(String, index=True, nullable=False)
    incident_id = Column(String, index=True, nullable=False)
    approver = Column(String, nullable=False)
    role = Column(String, nullable=False)
    decision = Column(String, nullable=False)
    reason = Column(Text, nullable=False)
    token_hash = Column(String, nullable=False)
    expires_at = Column(String, nullable=False)
    created_at = Column(String, nullable=False)


class ExecutionRow(Base):
    __tablename__ = "executions"

    id = Column(String, primary_key=True)
    proposal_id = Column(String, index=True, nullable=False)
    incident_id = Column(String, index=True, nullable=False)
    action = Column(String, nullable=False)
    target = Column(String, nullable=False)
    executed = Column(Boolean, nullable=False)
    output = Column(Text, nullable=False)
    started_at = Column(String, nullable=False)
    finished_at = Column(String, nullable=False)


class VerificationRow(Base):
    __tablename__ = "verifications"

    id = Column(String, primary_key=True)
    incident_id = Column(String, index=True, nullable=False)
    recovered = Column(Boolean, nullable=False)
    evidence_ids = Column(Text, nullable=False)
    windows_json = Column(Text, nullable=False, default="[]")
    summary = Column(Text, nullable=False, default="")
    checked_at = Column(String, nullable=False)


class AuditLogRow(Base):
    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    incident_id = Column(String, index=True, nullable=False)
    actor = Column(String, nullable=False)  # agent | human | system
    event = Column(String, nullable=False)
    payload_json = Column(Text, nullable=False)
    ts = Column(String, nullable=False)


def get_db_path() -> str:
    return os.getenv("ROOTRELAY_DB_PATH", "./data/rootrelay.db")


def build_engine(db_path: str | None = None):
    path = db_path or get_db_path()
    if path.startswith("postgresql://") or path.startswith("sqlite:///"):
        url = path
    else:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        url = f"sqlite:///{Path(path).as_posix()}"
    connect_args = {"check_same_thread": False} if url.startswith("sqlite") else {}
    return create_engine(url, connect_args=connect_args, future=True)


_ENGINE = None
_SessionLocal = None


def init_db(db_path: str | None = None):
    global _ENGINE, _SessionLocal
    _ENGINE = build_engine(db_path)
    Base.metadata.create_all(bind=_ENGINE)
    _SessionLocal = sessionmaker(bind=_ENGINE, autoflush=False, autocommit=False, expire_on_commit=False)
    return _ENGINE


def get_session() -> Session:
    global _ENGINE, _SessionLocal
    if _SessionLocal is None:
        init_db()
    return _SessionLocal()


def reset_engine_for_tests(db_path: str) -> None:
    global _ENGINE, _SessionLocal
    if _ENGINE is not None:
        _ENGINE.dispose()
    _ENGINE = None
    _SessionLocal = None
    init_db(db_path)


def next_id(session: Session, model: Any, prefix: str, width: int = 4) -> str:
    rows = session.query(model.id).all()
    max_num = 0
    for (row_id,) in rows:
        if isinstance(row_id, str) and row_id.startswith(prefix):
            suffix = row_id[len(prefix) :]
            if suffix.isdigit():
                max_num = max(max_num, int(suffix))
    return f"{prefix}{max_num + 1:0{width}d}"


def append_audit(session: Session, incident_id: str, actor: str, event: str, payload: dict[str, Any]) -> AuditLogRow:
    import json

    row = AuditLogRow(
        incident_id=incident_id,
        actor=actor,
        event=event,
        payload_json=json.dumps(payload),
        ts=utc_iso(),
    )
    session.add(row)
    session.commit()
    return row
