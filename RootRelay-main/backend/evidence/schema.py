from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class EvidenceRecord(BaseModel):
    id: str
    incident_id: str
    tool: str
    args: dict[str, Any] = Field(default_factory=dict)
    collected_at: str
    status: Literal["ok", "unavailable"]
    summary: str
    facts: dict[str, Any] = Field(default_factory=dict)
    excerpt: list[str] = Field(default_factory=list)
    untrusted: bool = False
