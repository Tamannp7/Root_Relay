from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

from backend.scenarios import SCENARIO_NAMES, inject_fault, reset_demo_stack


def main() -> None:
    parser = argparse.ArgumentParser(description="RootRelay fault injection helper")
    parser.add_argument("action", choices=[*SCENARIO_NAMES, "reset", "logs_blind"], help="Fault or reset action")
    parser.add_argument("--no-reset", action="store_true", help="Do not reset the demo stack before injecting")
    args = parser.parse_args()

    if args.action == "reset":
        res = reset_demo_stack()
    elif args.action == "logs_blind":
        from backend.tools.diagnostics import set_logs_blind

        set_logs_blind(True)
        res = {"logs_blind": True}
    else:
        res = inject_fault(args.action, skip_reset=args.no_reset)

    print(json.dumps(res, indent=2))


if __name__ == "__main__":
    main()
