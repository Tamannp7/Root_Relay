from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel


SHOP_API_URL = os.getenv("SHOP_API_URL", "http://127.0.0.1:8001")
RELEASES_FILE = Path(os.getenv("RELEASES_FILE", "./data/releases.json"))
RELEASES_FILE.parent.mkdir(parents=True, exist_ok=True)

_lock = threading.Lock()


def _utc_iso(ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(ts if ts is not None else time.time(), tz=timezone.utc)
    return dt.isoformat().replace("+00:00", "Z")


def _seed_releases() -> dict[str, Any]:
    baseline_ts = time.time() - 7200  # 2 hours ago so "recent deploy" predicate is false on clean baseline
    return {
        "service": "shop-api",
        "active_version": "v1",
        "previous_version": None,
        "releases": [
            {
                "id": "rel-0001",
                "service": "shop-api",
                "version": "v1",
                "deployed_at": _utc_iso(baseline_ts),
                "deployed_at_epoch": baseline_ts,
                "author": "ci-bot",
                "commit_msg": "Initial stable shop-api baseline (v1)",
                "kind": "deploy",
            }
        ],
    }


def _load_state() -> dict[str, Any]:
    if not RELEASES_FILE.exists():
        data = _seed_releases()
        _save_state(data)
        return data
    try:
        return json.loads(RELEASES_FILE.read_text(encoding="utf-8"))
    except Exception:
        data = _seed_releases()
        _save_state(data)
        return data


def _save_state(data: dict[str, Any]) -> None:
    RELEASES_FILE.parent.mkdir(parents=True, exist_ok=True)
    RELEASES_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")


app = FastAPI(title="RootRelay Mock Deployer", version="1.0.0")


class DeployRequest(BaseModel):
    version: str
    service: str = "shop-api"
    author: str = "release-bot"
    commit_msg: str = "Require coupon_code validation in /checkout"


class RollbackRequest(BaseModel):
    target_version: str | None = None
    service: str = "shop-api"
    author: str = "rootrelay-executor"


@app.get("/health")
def health() -> dict[str, Any]:
    return {"status": "ok", "service": "deployer"}


@app.get("/releases")
def get_releases(
    service: str = Query(default="shop-api"),
    limit: int = Query(default=10, ge=1, le=50),
) -> dict[str, Any]:
    with _lock:
        data = _load_state()
    releases = [r for r in data.get("releases", []) if r.get("service", "shop-api") == service]
    releases_sorted = list(reversed(releases))[:limit]
    return {
        "service": service,
        "active_version": data.get("active_version", "v1"),
        "previous_version": data.get("previous_version"),
        "releases": releases_sorted,
    }


@app.post("/deploy")
def deploy(req: DeployRequest) -> dict[str, Any]:
    if req.version not in {"v1", "v2"}:
        raise HTTPException(status_code=400, detail=f"Unsupported release version: {req.version}")

    try:
        resp = httpx.post(f"{SHOP_API_URL}/admin/release", json={"version": req.version}, timeout=4.0)
        resp.raise_for_status()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to notify shop-api: {exc}") from exc

    now = time.time()
    with _lock:
        data = _load_state()
        prev = data.get("active_version")
        next_num = len(data.get("releases", [])) + 1
        entry = {
            "id": f"rel-{next_num:04d}",
            "service": req.service,
            "version": req.version,
            "deployed_at": _utc_iso(now),
            "deployed_at_epoch": now,
            "author": req.author,
            "commit_msg": req.commit_msg,
            "kind": "deploy",
        }
        data["previous_version"] = prev if prev != req.version else data.get("previous_version")
        data["active_version"] = req.version
        data.setdefault("releases", []).append(entry)
        _save_state(data)

    return {"status": "deployed", "active_version": req.version, "previous_version": prev, "release": entry}


@app.post("/rollback")
def rollback(req: RollbackRequest | None = None) -> dict[str, Any]:
    req = req or RollbackRequest()
    with _lock:
        data = _load_state()
        current = data.get("active_version", "v1")
        target = req.target_version or data.get("previous_version") or "v1"

    if target == current and current == "v1":
        return {"status": "noop", "rolled_back_from": current, "rolled_back_to": target, "active_version": current}

    try:
        resp = httpx.post(f"{SHOP_API_URL}/admin/release", json={"version": target}, timeout=4.0)
        resp.raise_for_status()
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Failed to roll back shop-api: {exc}") from exc

    now = time.time()
    with _lock:
        data = _load_state()
        next_num = len(data.get("releases", [])) + 1
        entry = {
            "id": f"rel-{next_num:04d}",
            "service": req.service,
            "version": target,
            "deployed_at": _utc_iso(now),
            "deployed_at_epoch": now,
            "author": req.author,
            "commit_msg": f"Rollback {current} -> {target}",
            "kind": "rollback",
        }
        data["previous_version"] = current
        data["active_version"] = target
        data.setdefault("releases", []).append(entry)
        _save_state(data)

    return {
        "status": "rolled_back",
        "rolled_back_from": current,
        "rolled_back_to": target,
        "active_version": target,
        "release": entry,
    }


@app.post("/reset")
def reset() -> dict[str, Any]:
    try:
        httpx.post(f"{SHOP_API_URL}/admin/release", json={"version": "v1"}, timeout=4.0)
    except Exception:
        pass
    with _lock:
        data = _seed_releases()
        _save_state(data)
    return {"reset": True, "active_version": "v1"}
