"""Join two independent reads before producing an answer."""

import asyncio
from pathlib import Path

from callbraid import Tool, render, run


async def issue(_):
    await asyncio.sleep(0.12)
    return "Support CSV export"


async def tests(_):
    await asyncio.sleep(0.22)
    return {"passed": 12, "failed": 0}


async def brief(inputs):
    return f"{inputs['issue']} / {inputs['tests']['passed']} tests passed"


async def main():
    result = await run(
        [
            Tool("issue", issue, pool="git"),
            Tool("tests", tests, pool="git"),
            Tool("brief", brief, needs=("issue", "tests")),
        ],
        workers=3,
        limits={"git": 2},
        title="Release checklist",
    )
    print(result.values["brief"])
    return render(result.trace)


if __name__ == "__main__":
    path = Path("out/review.html")
    path.parent.mkdir(exist_ok=True)
    path.write_text(asyncio.run(main()), encoding="utf-8")
