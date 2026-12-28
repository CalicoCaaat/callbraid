"""Build an offline comparison from local and live runs.csv files."""

import argparse
import csv
import json
from pathlib import Path


def build(local, live, online=False, contextual=False):
    rows = []
    for path in (local, live):
        with path.open("r", encoding="utf-8", newline="") as stream:
            for raw in csv.DictReader(stream):
                if contextual:
                    rows.append(
                        {
                            k: raw[k]
                            if k
                            in (
                                "scenario",
                                "policy",
                                "profile",
                                "signal",
                                "reason",
                                "gate",
                                "front",
                            )
                            else float(raw[k])
                            for k in (
                                "scenario",
                                "policy",
                                "profile",
                                "signal",
                                "reason",
                                "gate",
                                "front",
                                "stream",
                                "step",
                                "elapsed_ms",
                                "p95_ms",
                                "cost",
                                "tokens",
                                "utilization",
                                "reward",
                                "blocked",
                                "prior",
                                "rejected",
                            )
                        }
                    )
                    continue
                if online:
                    rows.append(
                        {
                            k: raw[k]
                            if k in ("scenario", "policy", "profile", "reason")
                            else float(raw[k])
                            for k in (
                                "scenario",
                                "policy",
                                "profile",
                                "reason",
                                "stream",
                                "step",
                                "reward",
                                "elapsed_ms",
                                "p95_ms",
                                "tokens",
                                "requests",
                                "cost",
                                "utilization",
                            )
                        }
                    )
                    continue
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
    template = (
        Path(__file__)
        .with_name(
            "context.html" if contextual else "online.html" if online else "dashboard.html"
        )
        .read_text(encoding="utf-8")
    )
    return template.replace(
        "__RESULTS__", json.dumps(rows, allow_nan=False).replace("<", r"\u003c")
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    base = Path(__file__).parent / "results"
    group = p.add_mutually_exclusive_group()
    group.add_argument(
        "--context", action="store_true", help="compare v0.6, v0.7 and four ablations"
    )
    group.add_argument(
        "--online", action="store_true", help="compare v0.5 and the online learner"
    )
    group.add_argument("--dynamic", action="store_true", help="compare v0.4 and v0.5")
    group.add_argument(
        "--teams", action="store_true", help="compare v0.3 with the v0.4 team runner"
    )
    p.add_argument("--local", type=Path)
    p.add_argument("--live", type=Path)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    prefix = (
        "context-"
        if args.context
        else "online-"
        if args.online
        else "dynamic-"
        if args.dynamic
        else "team-"
        if args.teams
        else ""
    )
    args.local = args.local or base / (prefix + "local") / "runs.csv"
    args.live = args.live or base / (prefix + "live") / "runs.csv"
    args.output = args.output or Path("out") / (prefix + "comparison.html")
    if args.output.resolve() in (args.live.resolve(), args.local.resolve()):
        p.error("choose a new output path")
    html = build(args.local, args.live, args.online, args.context)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(html, encoding="utf-8")
    print(args.output.resolve().as_uri())


if __name__ == "__main__":
    main()
