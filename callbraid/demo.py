"""A synthetic release review. No network, credentials or model downloads."""

import asyncio

from .core import Tool, run


async def demo(workers=4, *, adaptive=None):
    def stub(ms, text, transient=False):
        count = 0

        async def call(inputs):
            nonlocal count
            count += 1
            await asyncio.sleep(ms / 1000)
            if transient and count == 1:
                raise ConnectionError("simulated transient failure")
            return (text, tuple(inputs))

        return call

    tools = [
        Tool("Read issue", stub(115, "Fix export bug"), pool="git"),
        Tool("Fetch patch", stub(210, "export.py"), pool="git"),
        Tool("Load CI logs", stub(185, "CI passed"), pool="git"),
        Tool("Search docs", stub(295, "CSV format"), ("Read issue",), "search"),
        Tool(
            "Find duplicates",
            stub(130, "No duplicates", True),
            ("Read issue",),
            "search",
            retries=1,
            backoff=0.08,
        ),
        Tool("Check types", stub(235, "Clean"), ("Fetch patch",), "local"),
        Tool("Run tests", stub(410, "32 passed"), ("Fetch patch",), "local"),
        Tool(
            "Review changes",
            stub(260, "Looks good"),
            ("Search docs", "Check types", "Load CI logs"),
            "model",
        ),
        Tool(
            "Write brief",
            stub(145, "Ready for review"),
            ("Review changes", "Run tests", "Find duplicates"),
            "model",
        ),
    ]
    return await run(
        tools,
        title="Pull request review",
        workers=workers,
        adaptive=adaptive,
        limits={"git": 2, "search": 2, "local": 2, "model": 1},
    )
