from __future__ import annotations

import json
from typing import Any

from backend.db import EvidenceRow, get_session, next_id, utc_iso
from backend.evidence.schema import EvidenceRecord


def _row_to_record(row: EvidenceRow) -> EvidenceRecord:
    return EvidenceRecord(
        id=row.id,
        incident_id=row.incident_id,
        tool=row.tool,
        args=json.loads(row.args_json or "{}"),
        collected_at=row.collected_at,
        status=row.status,  # type: ignore[arg-type]
        summary=row.summary,
        facts=json.loads(row.facts_json or "{}"),
        excerpt=json.loads(row.excerpt or "[]"),
        untrusted=bool(row.untrusted),
    )


def save_evidence(
    incident_id: str,
    tool: str,
    args: dict[str, Any],
    status: str,
    summary: str,
    facts: dict[str, Any],
    excerpt: list[str] | None = None,
    untrusted: bool = False,
) -> EvidenceRecord:
    with get_session() as session:
        ev_id = next_id(session, EvidenceRow, "EV-", width=3)
        now = utc_iso()
        row = EvidenceRow(
            id=ev_id,
            incident_id=incident_id,
            tool=tool,
            args_json=json.dumps(args),
            status=status,
            facts_json=json.dumps(facts),
            summary=summary,
            excerpt=json.dumps(excerpt or []),
            untrusted=untrusted,
            collected_at=now,
        )
        session.add(row)
        session.commit()
        return _row_to_record(row)


def get_evidence(ev_id: str) -> EvidenceRecord | None:
    with get_session() as session:
        row = session.get(EvidenceRow, ev_id)
        return _row_to_record(row) if row else None


def list_incident_evidence(incident_id: str) -> list[EvidenceRecord]:
    with get_session() as session:
        rows = (
            session.query(EvidenceRow)
            .filter(EvidenceRow.incident_id == incident_id)
            .order_by(EvidenceRow.id.asc())
            .all()
        )
        return [_row_to_record(r) for r in rows]


def aggregate_incident_facts(incident_id: str) -> dict[str, Any]:
    """Build deterministic fact bundle from all valid (`status == 'ok'`) evidence for an incident."""
    records = list_incident_evidence(incident_id)
    by_tool: dict[str, dict[str, Any]] = {}
    all_valid_ids: list[str] = []
    unavailable_tools: list[str] = []

    for rec in records:
        if rec.status == "ok":
            all_valid_ids.append(rec.id)
            if rec.tool == "verify_window":
                # Verification polling windows must never alter gateway predicate facts
                continue
            # Keep the most recent valid evidence per tool, preserving ID provenance
            by_tool[rec.tool] = {
                "evidence_id": rec.id,
                "collected_at": rec.collected_at,
                "facts": rec.facts,
            }
        else:
            unavailable_tools.append(rec.tool)

    return {
        "incident_id": incident_id,
        "valid_evidence_ids": all_valid_ids,
        "unavailable_tools": unavailable_tools,
        "by_tool": by_tool,
    }
