from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _wait_ready(url: str, name: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = httpx.get(url, timeout=1.0)
            if r.status_code < 500:
                print(f"[prod] {name} ready at {url}", flush=True)
                return
        except Exception:
            pass
        time.sleep(0.3)
    print(f"[prod] warning: {name} did not respond within {timeout}s", flush=True)


def main() -> None:
    data_dir = Path(os.getenv("ROOTRELAY_DATA_DIR", "/tmp/rootrelay_data"))
    data_dir.mkdir(parents=True, exist_ok=True)

    env = os.environ.copy()
    env.setdefault("PYTHONPATH", str(ROOT))
    env.setdefault("SHOP_API_URL", "http://127.0.0.1:8001")
    env.setdefault("DEPLOYER_URL", "http://127.0.0.1:8002")
    env.setdefault("DATABASE_URL", f"sqlite:///{(data_dir / 'shop.db').as_posix()}")
    env.setdefault("SHOP_LOG_FILE", str(data_dir / "shop-api.jsonl"))
    env.setdefault("RELEASES_FILE", str(data_dir / "releases.json"))
    env.setdefault("ROOTRELAY_DB_PATH", str(data_dir / "rootrelay.db"))
    env.setdefault("ROOTRELAY_CHECKPOINT_DB", str(data_dir / "checkpoints.db"))
    env.setdefault("ROOTRELAY_TOOL_FLAGS_PATH", str(data_dir / "tool_flags.json"))

    port = str(os.getenv("PORT", "8000"))
    py = sys.executable
    procs: list[subprocess.Popen] = []

    def _shutdown(*_: object) -> None:
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    try:
        procs.append(
            subprocess.Popen(
                [py, "-m", "uvicorn", "demo.shop_api.app:app", "--host", "127.0.0.1", "--port", "8001"],
                cwd=str(ROOT),
                env=env,
            )
        )
        _wait_ready("http://127.0.0.1:8001/health", "shop-api")

        procs.append(
            subprocess.Popen(
                [py, "-m", "uvicorn", "demo.deployer.app:app", "--host", "127.0.0.1", "--port", "8002"],
                cwd=str(ROOT),
                env=env,
            )
        )
        _wait_ready("http://127.0.0.1:8002/health", "deployer")

        procs.append(
            subprocess.Popen(
                [py, str(ROOT / "demo" / "loadgen.py")],
                cwd=str(ROOT),
                env=env,
            )
        )
        print("[prod] loadgen started", flush=True)

        procs.append(
            subprocess.Popen(
                [py, "-m", "uvicorn", "backend.api:app", "--host", "0.0.0.0", "--port", port],
                cwd=str(ROOT),
                env=env,
            )
        )
        print(f"[prod] RootRelay full stack listening on 0.0.0.0:{port}", flush=True)

        while True:
            time.sleep(2.0)
            for p in procs:
                if p.poll() is not None:
                    raise RuntimeError(f"Child process exited with code {p.returncode}")
    finally:
        for p in reversed(procs):
            if p.poll() is None:
                p.terminate()
        for p in reversed(procs):
            try:
                p.wait(timeout=5)
            except Exception:
                p.kill()


if __name__ == "__main__":
    main()
