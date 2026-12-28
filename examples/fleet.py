"""Run a single worker or the coordinator. See docs/cluster.md."""

import argparse
import asyncio
import json
import os
from dataclasses import replace
from pathlib import Path

from callbraid import Confidence, Predictive, render, run_team, serve
from callbraid.cluster_demo import manifest
from callbraid.crew_demo import EXPECTED, inventory_team


async def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("command", choices=["west", "east", "run"])
    cli.add_argument("--west-port", type=int, default=9131)
    cli.add_argument("--east-port", type=int, default=9132)
    cli.add_argument("--out", type=Path, default=Path("out/fleet"))
    args = cli.parse_args()
    jobs, roles, caps = inventory_team()
    nodes = []
    for spec, port in zip(manifest("inventory"), (args.west_port, args.east_port), strict=True):
        if args.command not in ("run", spec.name):
            continue
        variable = "CALLBRAID_" + spec.name.upper() + "_TOKEN"
        if variable not in os.environ:
            cli.error(f"set {variable}")
        node = replace(spec, port=port, token=os.environ[variable])
        nodes.append(node)
        if args.command == spec.name:
            async with await serve(node, roles) as server:
                print(
                    f"{spec.name} ready on loopback port {server.sockets[0].getsockname()[1]}",
                    flush=True,
                )
                await server.serve_forever()
    result = await run_team(
        jobs,
        roles,
        capacities=caps,
        scope="inventory-fleet",
        nodes=nodes,
        policy=Predictive(confidence=Confidence()),
    )
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "trace.json").write_text(json.dumps(result.trace, indent=2), encoding="utf-8")
    (args.out / "report.html").write_text(render(result.trace), encoding="utf-8")
    if result.values != EXPECTED:
        raise SystemExit("Check worker connections and trace.json")
    print("Verified 24 units across two workers")


if __name__ == "__main__":
    asyncio.run(main())
