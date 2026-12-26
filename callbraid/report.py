"""Validate traces and replay them without importing or executing any tools."""

from __future__ import annotations

import heapq
import json
from collections import Counter
from importlib.resources import files

from .core import _label, _number, _Queue, _validate


def _check(trace):
    if (
        not isinstance(trace, dict)
        or type(trace["version"]) is not int
        or trace["version"] != 1
    ):
        raise ValueError("expected CallBraid trace version 1")
    _label(trace["title"])
    rows = trace["tools"]
    if not isinstance(rows, list):
        raise ValueError("tools must be a list")
    order = _validate(rows, trace["workers"], trace["limits"])
    lookup = {r["name"]: r for r in rows}
    for name in order:
        row = lookup[name]
        attempts = row["attempts"]
        if not isinstance(attempts, list):
            raise ValueError("attempts must be a list")
        parents = [lookup[dep] for dep in row["needs"]]
        if any(p["status"] != "ok" for p in parents):
            if attempts or row["status"] != "skipped":
                raise ValueError(f"{name} must be skipped")
            continue
        if not attempts:
            raise ValueError(f"missing attempts for {name}")
        ready = max((p["attempts"][-1]["end"] for p in parents), default=0)
        for i, attempt in enumerate(attempts):
            _number(attempt["start"], "start")
            _number(attempt["end"], "end", minimum=attempt["start"])
            if attempt["start"] + 1e-6 < ready:
                raise ValueError(f"{name} starts before it is ready")
            if attempt["error"] is not None:
                _label(attempt["error"])
            if i < len(attempts) - 1:
                if not attempt["error"]:
                    raise ValueError("cannot retry a success")
                _number(attempt["retry_ms"], "retry_ms")
                ready = attempt["end"] + attempt["retry_ms"]
            elif "retry_ms" in attempt:
                raise ValueError("dangling retry")
        expected = "error" if attempts[-1]["error"] else "ok"
        if row["status"] != expected:
            raise ValueError(f"invalid outcome for {name}")
    # Half-open intervals: release finished calls before admitting ties.
    events = []
    for row in rows:
        for a in row["attempts"]:
            if a["end"] > a["start"]:
                events.extend([(a["start"], 1, row["pool"]), (a["end"], -1, row["pool"])])
    active = 0
    used = Counter()
    for _, delta, pool in sorted(events, key=lambda event: event[:2]):
        active += delta
        used[pool] += delta
        if active > trace["workers"] or (pool and used[pool] > trace["limits"][pool]):
            raise ValueError("recorded concurrency exceeds a declared limit")
    return order


def _replay(trace, order, workers):
    queue = _Queue(trace["tools"], workers, trace["limits"], order)
    spans = {name: [] for name in order}
    events = []
    now = 0
    while len(queue.done) < len(order):
        for name in queue.admit(now):
            attempt = queue.rows[name]["attempts"][len(spans[name])]
            end = now + (attempt["end"] - attempt["start"])
            spans[name].append([now, end])
            heapq.heappush(events, (end, name))
        if len(queue.done) == len(order):
            break
        now = min(events[0][0] if events else float("inf"), queue.wake(now))
        while events and events[0][0] <= now:
            _, name = heapq.heappop(events)
            row = queue.rows[name]
            last = row["attempts"][len(spans[name]) - 1]
            retry = now + last["retry_ms"] if "retry_ms" in last else None
            queue.finish(name, row["status"], retry)
    return {"ms": now, "spans": [spans[r["name"]] for r in trace["tools"]]}


def _model_stats(trace, lookup):
    turns = trace.get("turns", [])
    if not isinstance(turns, list):
        raise ValueError("turns must be a list")
    details = {}
    last_end = 0
    for turn in turns:
        name = turn["name"]
        row = lookup[name]
        if name in details or row["status"] != "ok" or len(row["attempts"]) != 1:
            raise ValueError("invalid model turn")
        attempt = row["attempts"][0]
        if attempt["start"] < last_end:
            raise ValueError("overlapping model requests")
        last_end = attempt["end"]
        detail = {}
        for key in ("prompt_tokens", "completion_tokens"):
            value = turn[key]
            if value is not None:
                _number(value, key, integer=True)
            detail[key] = value
        details[name] = detail
    if not details:
        return None

    def total(key):
        counts = [d[key] for d in details.values()]
        return None if None in counts else sum(counts)

    return dict(
        requests=len(details),
        calls=len(lookup) - len(details),
        prompt_tokens=total("prompt_tokens"),
        completion_tokens=total("completion_tokens"),
        ms=sum(
            lookup[n]["attempts"][0]["end"] - lookup[n]["attempts"][0]["start"] for n in details
        ),
        turns=details,
    )


def _feedback(trace, wall):
    if "adaptive" not in trace:
        return None
    adaptive = trace["adaptive"]
    target = adaptive["target_ms"]
    if target is not None:
        _number(target, "target_ms")
        if not target:
            raise ValueError("target must be positive")
    events = adaptive["events"]
    if not isinstance(events, list) or not events:
        raise ValueError("missing adaptive history")
    clean = []
    for event in events:
        at, limit, reason = event["at"], event["limit"], event["reason"]
        _number(at, "event time", minimum=clean[-1]["at"] if clean else 0)
        _number(limit, "adaptive limit", integer=True, minimum=1)
        if at > wall + 1e-6 or limit > trace["workers"]:
            raise ValueError("adaptive event out of bounds")
        if not clean:
            if at != 0 or reason != "start":
                raise ValueError("invalid initial limit")
        else:
            prev = clean[-1]["limit"]
            if not (
                (reason == "healthy" and limit == prev + 1)
                or (reason in ("latency", "overload") and limit == prev // 2)
            ):
                raise ValueError("invalid feedback transition")
        clean.append({"at": at, "limit": limit, "reason": reason})
    return dict(target_ms=target, events=clean)


def analyze(trace: dict) -> dict:
    """Return measured spans, the dependency lower bound and 1–16 worker forecasts."""
    try:
        order = _check(trace)
        model = _model_stats(trace, {r["name"]: r for r in trace["tools"]})
    except (TypeError, KeyError, OverflowError, AttributeError) as exc:
        raise ValueError(f"malformed trace: {exc}") from None
    rows = trace["tools"]
    lookup = {r["name"]: r for r in rows}
    score, prev = {}, {}
    for name in order:
        row = lookup[name]
        if row["status"] == "skipped":
            continue
        prev[name] = max(row["needs"], key=score.get, default=None)
        cost = sum(a["end"] - a["start"] + a.get("retry_ms", 0) for a in row["attempts"])
        score[name] = cost + score.get(prev[name], 0)
    tip = max(score, key=score.get)
    path = []
    while tip is not None:
        path.append(tip)
        tip = prev[tip]
    spans = [[[a["start"], a["end"]] for a in r["attempts"]] for r in rows]
    wall = max(span[1] for group in spans for span in group)
    try:
        adaptive = _feedback(trace, wall)
    except (TypeError, KeyError, OverflowError) as exc:
        raise ValueError(f"malformed adaptive history: {exc}") from None
    return dict(
        measured={"ms": wall, "spans": spans},
        chain=path[::-1],
        lower_ms=max(score.values()),
        model=model,
        adaptive=adaptive,
        replay=[_replay(trace, order, n) for n in range(1, min(16, len(rows)) + 1)],
    )


def render(trace: dict) -> str:
    """Build a single offline HTML file. Only include projected schema fields."""
    stats = analyze(trace)
    labels = [
        dict(
            name=r["name"],
            needs=r["needs"],
            pool=r["pool"],
            status=r["status"],
            errors=[a["error"] for a in r["attempts"]],
            delays=[a.get("retry_ms", 0) for a in r["attempts"]],
        )
        for r in trace["tools"]
    ]
    data = dict(
        title=trace["title"],
        tools=labels,
        limits=trace["limits"],
        workers=trace["workers"],
        **stats,
    )
    payload = json.dumps(data, ensure_ascii=True, allow_nan=False).replace("<", r"\u003c")
    template = files("callbraid").joinpath("report.html").read_text(encoding="utf-8")
    return template.replace("__TRACE_JSON__", payload)
