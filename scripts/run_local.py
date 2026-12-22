from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


def _wait_ready(url: str, name: str, timeout: float = 15.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            r = httpx.get(url, timeout=1.0)
            if r.status_code < 500:
                print(f"[up] {name} -> {url}", flush=True)
                return
        except Exception:
            pass
        time.sleep(0.3)
    print(f"[warn] {name} did not become ready within {timeout}s", flush=True)


def main() -> None:
    env = os.environ.copy()
    env.setdefault("PYTHONPATH", str(ROOT))
    env.setdefault("SHOP_API_URL", "http://127.0.0.1:8001")
    env.setdefault("DEPLOYER_URL", "http://127.0.0.1:8002")
    env.setdefault("DATABASE_URL", f"sqlite:///{(ROOT / 'data' / 'shop.db').as_posix()}")
    env.setdefault("SHOP_LOG_FILE", str(ROOT / "data" / "shop-api.jsonl"))
    env.setdefault("RELEASES_FILE", str(ROOT / "data" / "releases.json"))
    env.setdefault("ROOTRELAY_DB_PATH", str(ROOT / "data" / "rootrelay.db"))
    env.setdefault("ROOTRELAY_CHECKPOINT_DB", str(ROOT / "data" / "checkpoints.db"))

    py = sys.executable
    procs: list[subprocess.Popen] = []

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
        print("[up] loadgen started", flush=True)

        procs.append(
            subprocess.Popen(
                [py, "-m", "uvicorn", "backend.api:app", "--host", "127.0.0.1", "--port", "8000"],
                cwd=str(ROOT),
                env=env,
            )
        )
        _wait_ready("http://127.0.0.1:8000/health", "rootrelay-backend")

        npm_cmd = "npm.cmd" if os.name == "nt" else "npm"
        procs.append(
            subprocess.Popen(
                [npm_cmd, "run", "dev"],
                cwd=str(ROOT / "dashboard"),
                env=env,
            )
        )
        print("\nRootRelay local stack running:")
        print("  Dashboard : http://127.0.0.1:5173")
        print("  Backend   : http://127.0.0.1:8000")
        print("  Shop API  : http://127.0.0.1:8001")
        print("  Deployer  : http://127.0.0.1:8002")
        print("Press Ctrl+C to stop all services.\n", flush=True)

        while True:
            time.sleep(1.0)
            for p in procs:
                if p.poll() is not None:
                    raise RuntimeError(f"Child process exited unexpectedly with code {p.returncode}")
    except KeyboardInterrupt:
        print("\nShutting down RootRelay local stack...", flush=True)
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
