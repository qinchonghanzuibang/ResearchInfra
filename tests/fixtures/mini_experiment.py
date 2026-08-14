"""Deterministic CPU-only experiment used for product dogfooding."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--treatment", type=float, default=0.0)
    parser.add_argument("--metrics", default="metrics.jsonl")
    parser.add_argument("--artifact", default="artifact.txt")
    parser.add_argument("--sleep", type=float, default=0.0)
    parser.add_argument("--fail", action="store_true")
    args = parser.parse_args()

    print(f"starting deterministic seed={args.seed}", flush=True)
    if args.sleep:
        time.sleep(args.sleep)
    score = 0.70 + args.seed * 0.01 + args.treatment
    metric_path = Path(args.metrics)
    metric_path.write_text(
        json.dumps({"metric": "score", "value": score - 0.02, "step": 1})
        + "\n"
        + json.dumps({"metric": "score", "value": score, "step": 2})
        + "\n",
        encoding="utf-8",
    )
    Path(args.artifact).write_text(f"seed={args.seed}\nscore={score:.6f}\n", encoding="utf-8")
    if args.fail:
        print("intentional failure requested", file=sys.stderr, flush=True)
        return 7
    print(f"completed score={score:.6f}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
