"""Recompute paired stream intervals without network access or git history."""

import argparse
import json
from pathlib import Path
from statistics import fmean

from .budget_stats import draws, interval, read
from .risk import BLOCKS, METRICS, POLICIES, SCENES, summary
from .risk_live import BOUNDS, STREAMS, TARGET, H

DATA = Path(__file__).parent / "results" / "risk"


def compare(matrix, policies, blocks, scenes, count):
    weights = list(draws(blocks, count))
    result = {p: {} for p in policies}
    for k in METRICS:
        vectors = {
            p: [fmean(float(matrix[s, b, p][k]) for s in scenes) for b in range(blocks)]
            for p in policies
        }
        for p, x in vectors.items():
            diff = [a - b for a, b in zip(vectors["full"], x, strict=True)]
            result[p][k] = dict(
                mean=interval(x, weights),
                delta=interval(diff, weights),
                worst=(min if k in ("reward", "quality") else max)(x),
            )
    return result


def simulations(path, count=5000):
    rows = read(path / "streams.csv")
    matrix = {(r["scene"], int(r["block"]), r["policy"]): r for r in rows}
    keys = {(s, b, p) for s in SCENES for b in range(BLOCKS) for p in POLICIES}
    if set(matrix) != keys or len(rows) != len(keys):
        raise ValueError("incomplete simulation matrix")
    return {
        s: compare(matrix, POLICIES, BLOCKS, SCENES if s == "all" else (s,), count)
        for s in ("all", *SCENES)
    }


def paid(path, count=5000):
    rows = read(path / "live.csv")
    history = [r for r in rows if r["policy"] == "log"]
    ids = [int(r["input"]) for r in history]
    held = BOUNDS["compact"] if 4 not in ids and 5 in ids else 0
    if not ids or ids != [i for i in range(len(ids) + int(bool(held))) if i != 4 or not held]:
        raise ValueError("unexpected history coverage")
    cost = sum(int(r["tokens"]) for r in history)
    policies = ("v08", "full")
    matrix = {}
    totals = {}
    if len(rows) != len(history) + STREAMS * H * 2 or any(
        int(r["requests"]) != 2 for r in rows
    ):
        raise ValueError("unexpected coverage")
    for p in policies:
        sample = [r for r in rows if r["policy"] == p]
        totals[p] = dict(
            tokens=sum(int(r["tokens"]) for r in sample),
            correct=sum(r["status"] == "ok" for r in sample),
            failed=sum(r["status"] == "failed" for r in sample),
            parallel=sum(r["profile"] == "parallel" for r in sample),
            alerts=sum(bool(r["alerts"]) for r in sample),
        )
        for s in range(STREAMS):
            group = [r for r in sample if int(r["stream"]) == s]
            if [int(r["input"]) for r in group] != list(
                range(100 + s * H, 100 + (s + 1) * H)
            ) or sum(r["order"] == "1" for r in group) != H // 2:
                raise ValueError("incomplete or imbalanced live stream")
            data = [
                dict(
                    status=r["status"],
                    wall_ms=float(r["wall_ms"]),
                    tokens=int(r["tokens"]),
                    reward=float(r["reward"]),
                )
                for r in group
            ]
            matrix["live", s, p] = summary(data, (cost + held) / STREAMS, TARGET * H)
    for i in range(100, 100 + STREAMS * H):
        if sorted(r["order"] for r in rows if int(r["input"]) == i) != ["1", "2"]:
            raise ValueError("inconsistent pair")
    return dict(
        history=cost,
        matched=sum(
            a["profile"] == b["profile"]
            for a, b in zip(
                [r for r in rows if r["policy"] == "v08"],
                [r for r in rows if r["policy"] == "full"],
                strict=True,
            )
        ),
        held=held,
        requests=len(rows) * 2,
        totals=totals,
        study=compare(matrix, policies, STREAMS, ["live"], count),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--out", type=Path, default=Path("out/risk-comparison.html"))
    args = parser.parse_args()
    result = dict(study=simulations(args.data), live=paid(args.data))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.with_suffix(".json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    template = Path(__file__).with_name("risk.html").read_text(encoding="utf-8")
    args.out.write_text(
        template.replace('"__STUDY__"', json.dumps(result, allow_nan=False)), encoding="utf-8"
    )
    print(args.out)


if __name__ == "__main__":
    main()
