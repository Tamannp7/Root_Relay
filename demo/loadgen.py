from __future__ import annotations

import os
import random
import signal
import sys
import time

import httpx


SHOP_API_URL = os.getenv("SHOP_API_URL", "http://127.0.0.1:8001")
RPS = float(os.getenv("LOADGEN_RPS", "7.0"))
CHECKOUT_RATIO = float(os.getenv("CHECKOUT_RATIO", "0.65"))

_running = True


def _handle_sig(*_: object) -> None:
    global _running
    _running = False


signal.signal(signal.SIGINT, _handle_sig)
signal.signal(signal.SIGTERM, _handle_sig)


def main() -> None:
    interval = 1.0 / max(1.0, RPS)
    products = ["sku-101", "sku-102", "sku-103", "sku-104"]
    print(f"[loadgen] Sending ~{RPS} req/s to {SHOP_API_URL} (checkout ratio={CHECKOUT_RATIO})", flush=True)

    with httpx.Client(timeout=3.0) as client:
        while _running:
            t0 = time.perf_counter()
            try:
                if random.random() < CHECKOUT_RATIO:
                    payload = {"product_id": random.choice(products), "qty": random.randint(1, 3)}
                    client.post(f"{SHOP_API_URL}/checkout", json=payload)
                else:
                    client.get(f"{SHOP_API_URL}/products")
            except Exception:
                pass
            elapsed = time.perf_counter() - t0
            sleep_for = interval - elapsed
            if sleep_for > 0:
                time.sleep(sleep_for)


if __name__ == "__main__":
    main()
    sys.exit(0)
