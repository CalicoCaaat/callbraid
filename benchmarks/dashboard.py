"""Build an offline comparison from local and live runs.csv files."""

import argparse
import csv
import json
from pathlib import Path


def build(local, live):
    rows = []
    for path in (local, live):
        with path.open("r", encoding="utf-8", newline="") as stream:
            for raw in csv.DictReader(stream):
                row = {"scenario": raw["scenario"], "policy": raw["policy"]}
                for k in (
                    "elapsed_ms",
                    "p95_ms",
                    "over_capacity",
                    "tool_span_ms",
                    "model_ms",
                    "repeat",
                ):
                    row[k] = float(raw[k]) if raw.get(k) else None
                rows.append(row)
    template = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    return template.replace(
        "__RESULTS__", json.dumps(rows, allow_nan=False).replace("<", r"\u003c")
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    base = Path(__file__).parent / "results"
    group = p.add_mutually_exclusive_group()
    group.add_argument("--dynamic", action="store_true", help="compare v0.4 and v0.5")
    group.add_argument(
        "--teams", action="store_true", help="compare v0.3 with the v0.4 team runner"
    )
    p.add_argument("--local", type=Path)
    p.add_argument("--live", type=Path)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    prefix = "dynamic-" if args.dynamic else "team-" if args.teams else ""
    args.local = args.local or base / (prefix + "local") / "runs.csv"
    args.live = args.live or base / (prefix + "live") / "runs.csv"
    args.output = args.output or Path("out") / (prefix + "comparison.html")
    if args.output.resolve() in (args.live.resolve(), args.local.resolve()):
        p.error("choose a new output path")
    html = build(args.local, args.live)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(html, encoding="utf-8")
    print(args.output.resolve().as_uri())


if __name__ == "__main__":
    main()
