from __future__ import annotations

import os
import time
from typing import Any, Callable

import httpx
from pydantic import BaseModel, Field

from backend.db import utc_iso
from backend.evidence.store import save_evidence


class VerificationWindow(BaseModel):
    window_index: int
    elapsed_sec: int
    evidence_id: str
    error_rate: float
    health_status: int
    p95_latency_ms: float
    baseline_p95_ms: float
    clean: bool
    checked_at: str


class VerificationResult(BaseModel):
    recovered: bool
    evidence_ids: list[str] = Field(default_factory=list)
    windows: list[VerificationWindow] = Field(default_factory=list)
    summary: str
    checked_at: str


def _shop_api_url() -> str:
    return os.getenv("SHOP_API_URL", "http://127.0.0.1:8001").rstrip("/")


def _default_probe() -> dict[str, Any]:
    with httpx.Client(timeout=5.0) as client:
        health_resp = client.get(f"{_shop_api_url()}/health")
        metrics_resp = client.get(f"{_shop_api_url()}/metrics/summary", params={"window_sec": 60, "bucket_sec": 10})
        metrics_resp.raise_for_status()
        metrics_data = metrics_resp.json()
        curr = metrics_data.get("current", {})
        # If background loadgen isn't actively generating >= 5 reqs/10s, send a lightweight live canary pair
        if int(curr.get("requests_30s", 0)) < 5:
            try:
                client.get(f"{_shop_api_url()}/products")
                client.post(f"{_shop_api_url()}/checkout", json={"product_id": "sku-101", "qty": 1})
                metrics_resp = client.get(f"{_shop_api_url()}/metrics/summary", params={"window_sec": 60, "bucket_sec": 10})
                if metrics_resp.status_code == 200:
                    curr = metrics_resp.json().get("current", {})
            except Exception:
                pass
    return {
        "health_status": int(health_resp.status_code),
        "error_rate": float(curr.get("error_rate", 0.0)),
        "p95_latency_ms": float(curr.get("p95_latency_ms", 0.0)),
    }


def verify_recovery(
    incident_id: str,
    baseline_p95_ms: float = 50.0,
    poll_interval_sec: float | None = None,
    max_wait_sec: float | None = None,
    required_windows: int | None = None,
    probe_fn: Callable[[], dict[str, Any]] | None = None,
    on_window: Callable[[VerificationWindow], None] | None = None,
) -> VerificationResult:
    """Verify service recovery across 3 consecutive clean windows (max 90s).

    Clean window requires:
      - error_rate < 0.01 (< 1%)
      - /health HTTP status == 200
      - p95_latency_ms <= baseline_p95_ms * 1.5
    """
    interval = float(
        poll_interval_sec if poll_interval_sec is not None else os.getenv("VERIFIER_POLL_INTERVAL_SEC", "10")
    )
    max_wait = float(max_wait_sec if max_wait_sec is not None else os.getenv("VERIFIER_MAX_WAIT_SEC", "90"))
    needed = int(required_windows if required_windows is not None else os.getenv("VERIFIER_REQUIRED_WINDOWS", "3"))
    probe = probe_fn or _default_probe

    start = time.monotonic()
    consecutive_clean = 0
    windows: list[VerificationWindow] = []
    evidence_ids: list[str] = []
    idx = 0

    while True:
        elapsed = time.monotonic() - start
        if elapsed >= max_wait and idx > 0:
            break
        sleep_time = min(interval, max(0.0, max_wait - elapsed))
        if sleep_time > 0:
            time.sleep(sleep_time)

        idx += 1
        elapsed_sec = max(1, int(round(time.monotonic() - start)))
        try:
            sample = probe()
            health_status = int(sample.get("health_status", 0))
            error_rate = float(sample.get("error_rate", 1.0))
            p95_ms = float(sample.get("p95_latency_ms", 9999.0))
            probe_err = None
        except Exception as exc:
            health_status = 0
            error_rate = 1.0
            p95_ms = 9999.0
            probe_err = str(exc)

        clean = (
            health_status == 200
            and error_rate < 0.01
            and p95_ms <= (baseline_p95_ms * 1.5)
        )
        consecutive_clean = (consecutive_clean + 1) if clean else 0

        status_str = "ok" if probe_err is None else "unavailable"
        summary_line = (
            f"Verification window {idx} (+{elapsed_sec}s): error_rate={error_rate * 100:.2f}%, "
            f"/health={health_status}, p95={p95_ms:.1f}ms (limit {baseline_p95_ms * 1.5:.1f}ms) -> "
            f"{'CLEAN' if clean else 'UNHEALTHY'} ({consecutive_clean}/{needed})"
        )
        ev = save_evidence(
            incident_id=incident_id,
            tool="verify_window",
            args={"window_index": idx, "elapsed_sec": elapsed_sec},
            status=status_str,
            summary=summary_line,
            facts={
                "window_index": idx,
                "elapsed_sec": elapsed_sec,
                "error_rate": error_rate,
                "health_status": health_status,
                "p95_latency_ms": p95_ms,
                "baseline_p95_ms": baseline_p95_ms,
                "clean": clean,
                "consecutive_clean": consecutive_clean,
            },
            excerpt=[summary_line],
            untrusted=False,
        )
        evidence_ids.append(ev.id)

        win = VerificationWindow(
            window_index=idx,
            elapsed_sec=elapsed_sec,
            evidence_id=ev.id,
            error_rate=error_rate,
            health_status=health_status,
            p95_latency_ms=p95_ms,
            baseline_p95_ms=baseline_p95_ms,
            clean=clean,
            checked_at=utc_iso(),
        )
        windows.append(win)
        if on_window is not None:
            on_window(win)

        if consecutive_clean >= needed:
            return VerificationResult(
                recovered=True,
                evidence_ids=evidence_ids,
                windows=windows,
                summary=f"Recovered: {needed} consecutive clean windows verified ({', '.join(evidence_ids[-needed:])})",
                checked_at=utc_iso(),
            )

        if (time.monotonic() - start) >= max_wait:
            break

    return VerificationResult(
        recovered=False,
        evidence_ids=evidence_ids,
        windows=windows,
        summary=(
            f"Not recovered within {int(max_wait)}s: only {consecutive_clean}/{needed} consecutive clean windows "
            f"(latest evidence: {evidence_ids[-1] if evidence_ids else 'none'})"
        ),
        checked_at=utc_iso(),
    )
