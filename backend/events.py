from __future__ import annotations

import asyncio
import json
import threading
from collections import defaultdict
from typing import Any

from backend.db import utc_iso


class IncidentEventBus:
    """In-memory per-incident timeline and SSE broadcast hub."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._history: dict[str, list[dict[str, Any]]] = defaultdict(list)
        self._subscribers: dict[str, list[tuple[asyncio.AbstractEventLoop, asyncio.Queue[dict[str, Any]]]]] = defaultdict(list)

    def publish(
        self,
        incident_id: str,
        event_type: str,
        category: str,
        title: str,
        detail: str = "",
        data: dict[str, Any] | None = None,
        by: str | None = None,
    ) -> dict[str, Any]:
        payload = {
            "ts": utc_iso(),
            "incident_id": incident_id,
            "type": event_type,
            "category": category,  # read | blocked | approval | executed | verified | escalated | info | plan
            "title": title,
            "detail": detail,
            "data": data or {},
            **({"by": by} if by else {}),
        }
        with self._lock:
            self._history[incident_id].append(payload)
            subs = list(self._subscribers.get(incident_id, []))

        for loop, queue in subs:
            try:
                loop.call_soon_threadsafe(queue.put_nowait, payload)
            except Exception:
                pass
        return payload

    def history(self, incident_id: str) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._history.get(incident_id, []))

    def subscribe(self, incident_id: str) -> tuple[list[dict[str, Any]], asyncio.Queue[dict[str, Any]]]:
        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        with self._lock:
            past = list(self._history.get(incident_id, []))
            self._subscribers[incident_id].append((loop, queue))
        return past, queue

    def unsubscribe(self, incident_id: str, queue: asyncio.Queue[dict[str, Any]]) -> None:
        with self._lock:
            subs = self._subscribers.get(incident_id, [])
            self._subscribers[incident_id] = [(lp, q) for (lp, q) in subs if q is not queue]

    def reset_incident(self, incident_id: str) -> None:
        with self._lock:
            self._history.pop(incident_id, None)


event_bus = IncidentEventBus()


def format_sse(event_name: str, data: dict[str, Any]) -> str:
    return f"event: {event_name}\ndata: {json.dumps(data)}\n\n"
