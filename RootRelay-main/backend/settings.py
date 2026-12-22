from __future__ import annotations

import os
import threading
from typing import Literal

PaceMode = Literal["fast", "realtime"]

_lock = threading.Lock()
_pace_mode: PaceMode = "fast"


def set_pace_mode(mode: PaceMode) -> PaceMode:
    global _pace_mode
    with _lock:
        _pace_mode = "realtime" if mode == "realtime" else "fast"
        return _pace_mode


def get_pace_mode() -> PaceMode:
    with _lock:
        return _pace_mode


def get_verifier_timings() -> tuple[float, float, int]:
    """Return (poll_interval_sec, max_wait_sec, required_windows).

    Explicit env overrides (used in tests/eval) take precedence over UI pace toggle.
    """
    if "VERIFIER_POLL_INTERVAL_SEC" in os.environ or "VERIFIER_MAX_WAIT_SEC" in os.environ:
        interval = float(os.getenv("VERIFIER_POLL_INTERVAL_SEC", "10"))
        max_wait = float(os.getenv("VERIFIER_MAX_WAIT_SEC", "90"))
        needed = int(os.getenv("VERIFIER_REQUIRED_WINDOWS", "3"))
        return interval, max_wait, needed

    mode = get_pace_mode()
    if mode == "realtime":
        return 10.0, 90.0, int(os.getenv("VERIFIER_REQUIRED_WINDOWS", "3"))
    return 3.0, 27.0, int(os.getenv("VERIFIER_REQUIRED_WINDOWS", "3"))
