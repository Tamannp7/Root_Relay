from __future__ import annotations

from backend.agent.nodes import validate_hypotheses_citations
from backend.agent.schemas import Hypothesis
from backend.evidence.schema import EvidenceRecord


def _rec(eid: str, incident_id: str = "INC-0001", tool: str = "query_logs", status: str = "ok") -> EvidenceRecord:
    return EvidenceRecord(
        id=eid,
        incident_id=incident_id,
        tool=tool,
        args={},
        collected_at="2026-12-11T12:00:00Z",
        status=status,  # type: ignore[arg-type]
        summary=f"{tool} ({status})",
        facts={},
        excerpt=[],
        untrusted=False,
    )


def test_fake_and_cross_incident_and_unavailable_ids_rejected():
    records = [
        _rec("EV-001", "INC-0001", "get_alerts", "ok"),
        _rec("EV-002", "INC-0001", "query_logs", "unavailable"),
        _rec("EV-003", "INC-0002", "get_metrics", "ok"),
        _rec("EV-004", "INC-0001", "get_deploy_history", "ok"),
    ]
    hyps = [
        Hypothesis(
            cause="Invented ID",
            category="deploy",
            confidence=0.95,
            supporting_ids=["EV-999"],
        ),
        Hypothesis(
            cause="Cross-incident ID",
            category="cpu",
            confidence=0.90,
            supporting_ids=["EV-003"],
        ),
        Hypothesis(
            cause="Unavailable tool ID",
            category="deploy",
            confidence=0.88,
            supporting_ids=["EV-002"],
        ),
        Hypothesis(
            cause="Valid grounded deploy",
            category="deploy",
            confidence=0.85,
            supporting_ids=["EV-004"],
        ),
    ]
    ordered, ok, reason = validate_hypotheses_citations("INC-0001", hyps, records)
    assert ok is True
    assert reason is None
    assert ordered[0].cause == "Valid grounded deploy"
    assert ordered[0].valid is True
    assert sum(1 for h in ordered if not h.valid) == 3


def test_low_confidence_or_missing_logs_escalates():
    records = [
        _rec("EV-001", "INC-0001", "get_metrics", "ok"),
        _rec("EV-002", "INC-0001", "query_logs", "unavailable"),
    ]
    hyps = [
        Hypothesis(
            cause="Uncertain outage",
            category="unknown",
            confidence=0.45,
            supporting_ids=["EV-001"],
        )
    ]
    _, ok, reason = validate_hypotheses_citations("INC-0001", hyps, records)
    assert ok is False
    assert reason is not None
    assert "logs unavailable" in reason.lower()


def test_zero_supporting_ids_rejected():
    records = [_rec("EV-001", "INC-0001", "get_metrics", "ok")]
    hyps = [
        Hypothesis(
            cause="Unsupported guess",
            category="deploy",
            confidence=0.91,
            supporting_ids=[],
            contradicting_ids=["EV-001"],
        )
    ]
    ordered, ok, reason = validate_hypotheses_citations("INC-0001", hyps, records)
    assert ok is False
    assert reason is not None

    # Hypothesis with zero supporting AND zero contradicting IDs is marked invalid
    empty_hyps = [
        Hypothesis(
            cause="Completely ungrounded",
            category="deploy",
            confidence=0.91,
            supporting_ids=[],
            contradicting_ids=[],
        )
    ]
    ordered2, ok2, _ = validate_hypotheses_citations("INC-0001", empty_hyps, records)
    assert ok2 is False
    assert ordered2[0].valid is False
