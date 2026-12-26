"""Command line entry point."""

import argparse
import asyncio
import json
from pathlib import Path

from .demo import demo
from .report import analyze, render


def main(argv=None):
    cli = argparse.ArgumentParser(
        prog="callbraid", description="Trace and replay agent tools offline"
    )
    commands = cli.add_subparsers(dest="command", required=True)
    example = commands.add_parser("demo", help="run a simulated code review")
    example.add_argument("--workers", type=int, default=4)
    example.add_argument("--out", type=Path, default=Path("out"))
    report = commands.add_parser("report", help="turn an existing trace into standalone HTML")
    report.add_argument("trace", type=Path)
    report.add_argument("-o", "--output", type=Path, default=Path("report.html"))
    stats = commands.add_parser("stats", help="print timing estimates as JSON")
    stats.add_argument("trace", type=Path)
    args = cli.parse_args(argv)
    try:
        if args.command == "demo":
            trace = asyncio.run(demo(args.workers)).trace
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
    except (ValueError, OSError) as exc:
        cli.error(str(exc))


if __name__ == "__main__":
    main()
