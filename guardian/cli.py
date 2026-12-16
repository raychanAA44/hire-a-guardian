"""CLI: python -m guardian.cli "text" | --batch file.txt | (stdin)
One item per line in batch mode. Exit code: 0 PASS, 1 WARN, 2 BLOCK."""
from __future__ import annotations

import argparse
import json
import sys

from .llm import evaluate_with_llm
from .rules import evaluate_batch, format_card

_EXIT = {"PASS": 0, "WARN": 1, "BLOCK": 2}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="guardian", description="Hire-a-Guardian rule check")
    p.add_argument("text", nargs="?", help="text to review (default: read stdin)")
    p.add_argument("--batch", metavar="FILE", help="review one item per line")
    p.add_argument("--budget", type=float, default=None, help="budget cap for stated amounts")
    p.add_argument("--json", action="store_true", help="emit JSON instead of a card")
    args = p.parse_args(argv)

    if args.batch:
        with open(args.batch, encoding="utf-8") as fh:
            items = [ln.rstrip("\n") for ln in fh if ln.strip()]
        out = evaluate_batch(items, budget_limit=args.budget)
        if args.json:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        else:
            for item, r in zip(items, out["results"]):
                print(format_card(r), "\n---")
            print("Summary:", out["summary"], "total", out["total"])
        worst = max((r["verdict"] for r in out["results"]),
                    key=lambda v: _EXIT[v], default="PASS")
        return _EXIT[worst]

    text = args.text if args.text is not None else sys.stdin.read()
    result = evaluate_with_llm(text, budget_limit=args.budget)
    print(json.dumps(result, ensure_ascii=False, indent=2) if args.json
          else format_card(result))
    return _EXIT[result["verdict"]]


if __name__ == "__main__":
    raise SystemExit(main())
