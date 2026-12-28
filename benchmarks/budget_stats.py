"""Rebuild uncertainty intervals and a standalone viewer from stream summaries."""

import argparse
import csv
import json
import random
from itertools import starmap
from operator import mul
from pathlib import Path
from statistics import fmean

from .budget import METRICS, POLICIES, SCENES, SEEDS

DATA = Path(__file__).parent / "results" / "budget"
B = 5000


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def draws(n=SEEDS, count=B):
    rng = random.Random(8080)
    for _ in range(count):
        weights = [0] * n
        for _ in range(n):
            weights[rng.randrange(n)] += 1
        yield weights


def interval(x, weights):
    n = len(x)
    if max(x) == min(x):
        return [x[0]] * 5
    ys = sorted(sum(starmap(mul, zip(w, x, strict=True))) / n for w in weights)

    def quantile(p):
        index = (len(ys) - 1) * p
        i = int(index)
        return ys[i] + (ys[i + 1] - ys[i]) * (index - i)

    return [fmean(x), quantile(0.025), quantile(0.975), quantile(0.0125), quantile(0.9875)]


def summarize(path, count=B):
    rows = read(path / "streams.csv")
    by_key = {(r["scene"], int(r["block"]), r["policy"]): r for r in rows}
    if len(rows) != len(by_key) or len(rows) != len(SCENES) * SEEDS * len(POLICIES):
        raise ValueError("incomplete or duplicate stream matrix")
    weights = list(draws(count=count))
    data = {}
    for scene in ("all", *SCENES):
        scenarios = SCENES if scene == "all" else (scene,)
        table = data[scene] = {p: {} for p in POLICIES}
        for k in METRICS:
            vectors = {
                p: [fmean(float(by_key[s, b, p][k]) for s in scenarios) for b in range(SEEDS)]
                for p in POLICIES
            }
            for p, x in vectors.items():
                diff = [a - b for a, b in zip(vectors["full"], x, strict=True)]
                table[p][k] = dict(mean=interval(x, weights), delta=interval(diff, weights))
    audits = read(path / "ope.csv")
    if sorted(int(a["seed"]) for a in audits) != [
        1000 * j + i for j in range(len(SCENES)) for i in range(SEEDS)
    ]:
        raise ValueError("incomplete OPE data")
    ope = dict(
        ess=fmean(float(a["ess"]) for a in audits),
        min_ess=min(float(a["ess"]) for a in audits),
        max_weight=max(float(a["max_weight"]) for a in audits),
        logging_tokens=fmean(float(a["logging_tokens"]) for a in audits),
    )
    for field in ("cost", "reward"):
        for m in ("ips", "snips", "dr"):
            errors = [float(a[field + "_" + m]) - float(a[field]) for a in audits]
            ope[field + "_" + m] = dict(
                bias=fmean(errors),
                mae=fmean(map(abs, errors)),
                rmse=fmean(e * e for e in errors) ** 0.5,
            )
    paid = read(path / "live.csv")
    live = {}
    for p in ("log", "v07", "full"):
        runs = [r for r in paid if r["policy"] == p]
        if sorted(int(r["input"]) for r in runs) != list(
            range(16) if p == "log" else range(16, 28)
        ):
            raise ValueError("incomplete live study")
        live[p] = dict(
            n=len(runs),
            tokens=sum(int(r["tokens"]) for r in runs),
            requests=sum(int(r["requests"]) for r in runs),
            parallel=sum(r["profile"] == "parallel" for r in runs),
            correct=sum(r["status"] == "ok" for r in runs),
            **{k: fmean(float(r[k]) for r in runs) for k in ("wall_ms", "p95_ms", "reward")},
        )
    return dict(study=data, ope=ope, live=live)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--out", type=Path, default=Path("out/budget-comparison.html"))
    args = parser.parse_args()
    result = summarize(args.data)
    args.out.parent.mkdir(exist_ok=True, parents=True)
    args.out.with_suffix(".json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    template = Path(__file__).with_name("budget.html")
    args.out.write_text(
        template.read_text(encoding="utf-8").replace(
            '"__STUDY__"', json.dumps(result, allow_nan=False)
        ),
        encoding="utf-8",
    )
    print(args.out)


if __name__ == "__main__":
    main()
