"""Command line entry point."""

import argparse
import asyncio
import json
from pathlib import Path

from .adaptive import Adaptive
from .budget import BudgetError
from .chat import ChatClient, ChatError
from .cluster_demo import cluster_run
from .crew_demo import inventory_run
from .demo import demo
from .learning_demo import PRIORITIES, budget_demo, learn_demo
from .live import inventory
from .report import analyze, render
from .team import Predictive
from .trust import Confidence


def main(argv=None):
    cli = argparse.ArgumentParser(
        prog="callbraid", description="Trace and replay agent tools offline"
    )
    commands = cli.add_subparsers(dest="command", required=True)
    example = commands.add_parser("demo", help="run a simulated code review")
    example.add_argument("--workers", type=int, default=4)
    example.add_argument("--out", type=Path, default=Path("out"))
    live = commands.add_parser("live", help="run a paid inventory check with a real model")
    live.add_argument("--provider", choices=("deepseek", "openai"), default="deepseek")
    live.add_argument("--model", help="OpenAI model ID (required for OpenAI only)")
    live.add_argument("--key-file", type=Path, help="UTF-8 key file outside the checkout")
    live.add_argument("--out", type=Path, default=Path("out/live"))
    live.add_argument("--workers", type=int, default=3)
    team = commands.add_parser(
        "team", help="run a four-specialist inventory handoff offline by default"
    )
    team.add_argument("--live", action="store_true", help="paid: four DeepSeek Flash requests")
    team.add_argument("--key-file", type=Path, help="external UTF-8 key file for --live")
    team.add_argument(
        "--history",
        type=Path,
        action="append",
        default=[],
        help="earlier team trace (repeat oldest first)",
    )
    team.add_argument("--out", type=Path, default=Path("out/team"))
    team.add_argument(
        "--guard", action="store_true", help="discount old history and detect drift"
    )
    cluster = commands.add_parser("cluster", help="run two loopback worker processes offline")
    cluster.add_argument("--history", type=Path, action="append", default=[])
    cluster.add_argument("--out", type=Path, default=Path("out/cluster"))
    learn = commands.add_parser(
        "learn", help="learn a scheduling profile offline with simulated usage"
    )
    learn.add_argument("--priority", choices=PRIORITIES, default="budget")
    learn.add_argument("--rounds", type=int, default=8)
    learn.add_argument("--resume", type=Path)
    learn.add_argument("--out", type=Path, default=Path("out/learn"))
    context = commands.add_parser("context", help="alternate quiet and busy contexts offline")
    context.add_argument("--rounds", type=int, default=12)
    context.add_argument("--resume", type=Path)
    context.add_argument("--out", type=Path, default=Path("out/context"))
    context.add_argument("--priority", choices=PRIORITIES, default="balanced")
    context.add_argument("--scope", default="demo")
    context.add_argument("--transfer-from")
    context.add_argument("--probe-share", type=float, default=0.4)
    budget = commands.add_parser("budget", help="run a finite simulated token budget offline")
    budget.add_argument("--rounds", type=int, default=8)
    budget.add_argument("--target", type=int, default=1000)
    budget.add_argument("--out", type=Path, default=Path("out/budget"))
    budget.set_defaults(resume=None)
    risk = commands.add_parser(
        "risk", help="inspect constrained TD updates and latency risk offline"
    )
    risk.add_argument("--rounds", type=int, default=10)
    risk.add_argument("--target", type=int, default=1000)
    risk.add_argument("--tail-ms", type=float, default=110)
    risk.add_argument("--out", type=Path, default=Path("out/risk"))
    risk.set_defaults(resume=None)
    for cmd in (live, example):
        cmd.add_argument(
            "--adaptive", action="store_true", help="adapt tool concurrency up to --workers"
        )
        cmd.add_argument("--start", type=int, help="initial adaptive limit (default 2)")
        cmd.add_argument("--target-ms", type=float, help="optional per-attempt latency goal")
    report = commands.add_parser("report", help="turn an existing trace into standalone HTML")
    report.add_argument("trace", type=Path)
    report.add_argument("-o", "--output", type=Path, default=Path("report.html"))
    stats = commands.add_parser("stats", help="print timing estimates as JSON")
    stats.add_argument("trace", type=Path)
    args = cli.parse_args(argv)
    try:
        if args.command in ("learn", "context", "budget", "risk"):
            if not 1 <= args.rounds <= 1000:
                cli.error("choose 1 to 1000 rounds")
            if args.resume and args.resume.resolve() in {
                (args.out / p).resolve()
                for p in ("report.html", "trace.json", "rounds.json", "state.json")
            }:
                cli.error("use a separate output directory for resumed runs")
            state = json.loads(args.resume.read_text(encoding="utf-8")) if args.resume else None
            opts = {}
            if args.command == "context":
                if args.transfer_from and not args.resume:
                    cli.error("supply a snapshot with --resume to transfer evidence")
                opts = dict(
                    probe_share=args.probe_share,
                    scope=args.scope,
                    transfer_from=args.transfer_from,
                )
            if args.command in ("budget", "risk"):
                traces, state = asyncio.run(
                    budget_demo(
                        args.rounds, args.target, tail_ms=getattr(args, "tail_ms", None)
                    )
                )
            else:
                traces, state = asyncio.run(
                    learn_demo(args.priority, args.rounds, state, **opts)
                )
            if (
                args.command == "context"
                and args.transfer_from
                and not any(t["team"]["learning"]["decision"]["priors"] for t in traces)
            ):
                print("No compatible prior was used. Decisions relied on target evidence.")
            trace = traces[-1]
            args.out.mkdir(parents=True, exist_ok=True)
            for name, value in (
                ("state", state),
                ("rounds", [t["team"]["learning"] for t in traces]),
                ("trace", trace),
            ):
                (args.out / (name + ".json")).write_text(
                    json.dumps(value, indent=2, allow_nan=False), encoding="utf-8"
                )
            output = args.out / "report.html"
        elif args.command in ("team", "cluster"):
            if args.command == "cluster":
                args.key_file = None
                args.live = False
                args.guard = True
            if args.key_file and not args.live:
                cli.error("--key-file requires --live")
            files = {p.resolve() for p in args.history}
            if args.key_file:
                files.add(args.key_file.resolve())
            if any(
                (args.out / name).resolve() in files for name in ("trace.json", "report.html")
            ):
                cli.error("keep inputs separate from team output")
            policy = Predictive(
                history=[json.loads(p.read_text(encoding="utf-8")) for p in args.history[-3:]],
                confidence=Confidence() if args.guard else None,
            )
            client = (
                ChatClient.deepseek(key_file=args.key_file, max_tokens=64)
                if args.live
                else None
            )
            result = asyncio.run(
                cluster_run(policy.history)
                if args.command == "cluster"
                else inventory_run(client, policy=policy)
            )
            trace = result.trace
            print(
                f"Verified 4 specialists, available stock 24, history traces: {trace['team']['sources']}"
            )
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / "trace.json").write_text(json.dumps(trace, indent=2), encoding="utf-8")
            output = args.out / "report.html"
        elif args.command in ("demo", "live"):
            if not args.adaptive and (args.start is not None or args.target_ms is not None):
                cli.error("--start and --target-ms require --adaptive")
            policy = (
                Adaptive(2 if args.start is None else args.start, args.target_ms)
                if args.adaptive
                else None
            )
            if args.command == "live":
                if args.key_file and args.key_file.resolve() in {
                    (args.out / f).resolve() for f in ("trace.json", "report.html")
                }:
                    cli.error("choose an output directory separate from the key file")
                if args.provider == "deepseek":
                    if args.model:
                        cli.error("DeepSeek uses the deepseek-flash alias")
                    client = ChatClient.deepseek(key_file=args.key_file)
                else:
                    if not args.model:
                        cli.error("provide --model for OpenAI")
                    client = ChatClient.openai(args.model, key_file=args.key_file)
                result = asyncio.run(inventory(client, args.workers, adaptive=policy))
                trace = result.trace
                print(
                    f"{client.model}: verified total 23 from 3 SKUs in {len(trace['turns'])} model requests"
                )
            else:
                trace = asyncio.run(demo(args.workers, adaptive=policy)).trace
            args.out.mkdir(parents=True, exist_ok=True)
            (args.out / "trace.json").write_text(json.dumps(trace, indent=2), encoding="utf-8")
            output = args.out / "report.html"
        else:
            trace = json.loads(args.trace.read_text(encoding="utf-8"))
            if args.command == "stats":
                result = analyze(trace)
                print(
                    json.dumps(
                        {
                            "measured_ms": result["measured"]["ms"],
                            "dependency_floor_ms": result["lower_ms"],
                            "chain": result["chain"],
                            "model": result["model"],
                            "adaptive": result["adaptive"],
                            "team": result["team"],
                            "replay_ms": {
                                n: s["ms"] for n, s in enumerate(result["replay"], 1)
                            },
                        },
                        indent=2,
                        allow_nan=False,
                    )
                )
                return
            output = args.output
            if output.resolve() == args.trace.resolve():
                cli.error("output must differ from input")
        html = render(trace)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(html, encoding="utf-8")
        print(f"Open {output.resolve().as_uri()}")
    except (ValueError, OSError, ChatError, BudgetError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
