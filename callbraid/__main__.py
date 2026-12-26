"""Command line entry point."""

import argparse
import asyncio
import json
from pathlib import Path

from .adaptive import Adaptive
from .chat import ChatClient, ChatError
from .demo import demo
from .live import inventory
from .report import analyze, render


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
        if args.command in ("demo", "live"):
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
    except (ValueError, OSError, ChatError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
