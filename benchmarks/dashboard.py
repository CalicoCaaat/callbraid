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
                    row[k] = float(raw[k]) if raw[k] else None
                rows.append(row)
    template = Path(__file__).with_name("dashboard.html").read_text(encoding="utf-8")
    return template.replace(
        "__RESULTS__", json.dumps(rows, allow_nan=False).replace("<", r"\u003c")
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    base = Path(__file__).parent / "results"
    p.add_argument("--local", type=Path, default=base / "local" / "runs.csv")
    p.add_argument("--live", type=Path, default=base / "live" / "runs.csv")
    p.add_argument("--output", type=Path, default=Path("out/comparison.html"))
    args = p.parse_args()
    if args.output.resolve() in (args.live.resolve(), args.local.resolve()):
        p.error("choose a new output path")
    html = build(args.local, args.live)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(html, encoding="utf-8")
    print(args.output.resolve().as_uri())


if __name__ == "__main__":
    main()
