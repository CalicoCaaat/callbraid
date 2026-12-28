"""Validate traces and replay them without importing or executing any tools."""

from __future__ import annotations

import heapq
import json
import math
from collections import Counter
from importlib.resources import files

from .core import _demand, _label, _number, _Queue, _validate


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
                demand = _demand(row)
                events.extend([(a["start"], 1, demand), (a["end"], -1, demand)])
    active = 0
    used = Counter()
    for _, delta, demand in sorted(events, key=lambda event: event[:2]):
        active += delta
        for pool, cost in demand.items():
            used[pool] += delta * cost
        if active > trace["workers"] or any(used[k] > trace["limits"][k] for k in demand):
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
                or (reason == "drift" and limit < prev)
                or (reason in ("latency", "overload") and limit == prev // 2)
            ):
                raise ValueError("invalid feedback transition")
        clean.append({"at": at, "limit": limit, "reason": reason})
    return dict(target_ms=target, events=clean)


def _placements(trace):
    nodes = {}
    events = []
    for name, node in trace["team"]["nodes"].items():
        _label(name)
        _number(node["slots"], "worker slots", integer=True, minimum=1)
        for resource, cost in node["capacities"].items():
            _label(resource)
            _number(cost, "capacity", integer=True, minimum=1)
        if not isinstance(node["roles"], list) or not node["roles"]:
            raise ValueError("missing roles")
        for role in node["roles"]:
            _label(role)
        nodes[name] = dict(
            slots=node["slots"], roles=node["roles"], capacities=node["capacities"], attempts=0
        )
    for row in trace["tools"]:
        for a in row["attempts"]:
            if "node" not in a and a["error"] == "Unavailable":
                continue
            k = a["node"]
            demand = _demand(row)
            if (
                k not in nodes
                or row["agent"] not in nodes[k]["roles"]
                or any(cost > nodes[k]["capacities"].get(r, 0) for r, cost in demand.items())
            ):
                raise ValueError("invalid worker assignment")
            nodes[k]["attempts"] += 1
            if a["start"] < a["end"]:
                events.extend([(a["start"], 1, k, demand), (a["end"], -1, k, demand)])
    used = {k: Counter() for k in nodes}
    count = Counter()
    for _, delta, k, demand in sorted(events, key=lambda event: event[:2]):
        count[k] += delta
        for r, cost in demand.items():
            used[k][r] += delta * cost
        if count[k] > nodes[k]["slots"] or any(
            used[k][r] > nodes[k]["capacities"][r] for r in demand
        ):
            raise ValueError("worker budget exceeded")
    return nodes


def _trust(team, windows, wall):
    result = {}
    for pool, item in team["confidence"].items():
        score = item["score"]
        _number(score, "confidence")
        if score > 1 or pool not in windows or not item["events"]:
            raise ValueError("invalid confidence")
        events = []
        for e in item["events"]:
            at, mode = e["at"], e["mode"]
            _number(at, "transition time", minimum=events[-1]["at"] if events else 0)
            if (
                at > wall + 1e-6
                or (not events and (at != 0 or mode not in ("trusted", "cautious")))
                or (
                    events
                    and mode
                    != ("recovered" if events[-1]["mode"] == "fallback" else "fallback")
                )
            ):
                raise ValueError("invalid confidence transition")
            events.append(dict(at=at, mode=mode))
        result[pool] = dict(score=score, events=events)
    return result


def _decision(d, step):
    from .contextual import pareto_front

    if d["bucket"] not in (
        "short-quiet",
        "short-busy",
        "long-quiet",
        "long-busy",
        "pooled",
    ) or d["gate"] not in ("baseline", "open", "budget", "rollback"):
        raise ValueError("invalid decision")
    for key in ("breach", "rejected", "pareto"):
        if type(d[key]) is not bool:
            raise ValueError("invalid decision flag")
    _number(d["probes"], "probes", integer=True)
    if d["probes"] >= step:
        raise ValueError("invalid probe count")
    for key in ("front", "blocked", "priors"):
        if not isinstance(d[key], list):
            raise ValueError("expected profile labels")
        for name in d[key]:
            _label(name)
    if any(not isinstance(v, list) for v in d["points"].values()) or sorted(
        pareto_front(d["points"])
    ) != sorted(d["front"]):
        raise ValueError("invalid Pareto front")
    return {
        k: d[k]
        for k in (
            "bucket",
            "gate",
            "probes",
            "blocked",
            "front",
            "priors",
            "points",
            "pareto",
            "breach",
            "rejected",
        )
    }


def _budget(b, item):
    for k in ("spent", "held", "bound", "price", "next_price"):
        _number(b[k], k)
    for k in ("completed", "horizon"):
        _number(b[k], k, integer=True, minimum=1)
    _number(b["target"], "target", minimum=1e-9)
    _number(b["remaining"], "remaining", minimum=-b["spent"])
    if (
        type(b["reserve"]) is not bool
        or b["completed"] > b["horizon"]
        or item["cost"] is None
        or item["cost"] > min(b["bound"], b["spent"])
        or not math.isclose(
            b["spent"] + b["remaining"], b["target"] * b["horizon"], abs_tol=1e-9
        )
        or (b["reserve"] and b["remaining"] + 1e-9 < b["held"] + b["bound"] - item["cost"])
        or (not b["reserve"] and b["held"] != 0)
    ):
        raise ValueError("inconsistent stream budget")
    for k in ("excluded", "offline"):
        if not isinstance(b[k], list):
            raise ValueError("invalid budget labels")
        for name in b[k]:
            _label(name)
    if item["profile"] in b["excluded"]:
        raise ValueError("excluded profile was run")
    return {
        k: b[k]
        for k in (
            "spent",
            "held",
            "bound",
            "price",
            "next_price",
            "completed",
            "horizon",
            "target",
            "remaining",
            "reserve",
            "excluded",
            "offline",
        )
    }


def _risk(r, b, profile):
    for k in ("alpha", "step", "history", "gross", "all_in", "tail_ms"):
        _number(r[k], k)
    if (
        r["band"] not in ("low", "even", "high")
        or type(r["adaptive"]) is not bool
        or r["alpha"] >= 1
        or r["tail_ms"] <= 0
        or not math.isclose(r["all_in"], b["spent"] + r["history"])
        or r["gross"] < b["target"] * b["horizon"] + r["history"] - 1e-8
    ):
        raise ValueError("invalid risk ledger")
    stats = {}
    for name, row in r["stats"].items():
        _label(name)
        _number(row["n"], "observations", integer=True)
        _number(row["posterior"], "posterior")
        if row["posterior"] > 1 or (row["cvar"] is None) != (row["n"] == 0):
            raise ValueError("invalid risk estimate")
        if row["cvar"] is not None:
            _number(row["cvar"], "CVaR")
        stats[name] = {k: row[k] for k in ("posterior", "n", "cvar")}
    for k in ("alerts", "blocked"):
        if not isinstance(r[k], list) or any(name not in stats for name in r[k]):
            raise ValueError("invalid risk labels")
    if (
        profile not in stats
        or profile in r["blocked"]
        or not set(r["blocked"]) <= set(r["alerts"])
    ):
        raise ValueError("invalid risk decision")
    return dict(
        stats=stats,
        **{
            k: r[k]
            for k in (
                "alpha",
                "band",
                "adaptive",
                "step",
                "history",
                "gross",
                "all_in",
                "tail_ms",
                "alerts",
                "blocked",
            )
        },
    )


def _learning(item, workers):
    from .optimize import Objective

    _label(item["profile"])
    for k, options in (
        ("reason", ("cold", "explore", "exploit")),
        ("status", ("ok", "invalid", "failed", "unmetered")),
    ):
        if item[k] not in options:
            raise ValueError("invalid learner label")
    _number(item["round"], "round", integer=True, minimum=1)
    _number(item["workers"], "worker budget", integer=True, minimum=workers)
    for key in ("wall_ms", "p95_ms", "utilization"):
        _number(item[key], key)
    for key in ("cost", "tokens", "requests"):
        if item[key] is not None:
            _number(item[key], key, integer=key != "cost")
    _number(item["reward"], "reward", minimum=-1)
    objective = Objective(**item["objective"])
    if (
        item["utilization"] > 1
        or (objective.cost and item["cost"] is None and item["status"] == "ok")
        or abs(objective.score(item) - item["reward"]) > 1e-8
    ):
        raise ValueError("invalid learning metrics")
    result = {
        k: item[k]
        for k in (
            "profile",
            "round",
            "reason",
            "status",
            "workers",
            "objective",
            "wall_ms",
            "p95_ms",
            "utilization",
            "cost",
            "tokens",
            "requests",
            "reward",
        )
    }
    if "decision" in item:
        result["decision"] = _decision(item["decision"], item["round"])
    if "budget" in item:
        result["budget"] = _budget(item["budget"], item)
    if "risk" in item:
        result["risk"] = _risk(item["risk"], result["budget"], item["profile"])
    return result


def _team_stats(trace, wall):
    if "team" not in trace:
        return None
    team = trace["team"]
    _label(team["scope"])
    if "recorded_at" in team:
        _number(team["recorded_at"], "recorded_at")
    _number(team["sources"], "history count", integer=True)
    names = set()
    pools = set()
    roles = set()
    for row in trace["tools"]:
        _label(row["agent"])
        _label(row["pool"])
        names.add(row["name"])
        roles.add(row["agent"])
        pools.add(row["pool"])
        for a in row["attempts"]:
            _number(a["units"], "admitted units", integer=True, minimum=1)
            if a["units"] > trace["limits"][row["pool"]]:
                raise ValueError("team occupancy exceeds capacity")
    estimates = {}
    for role, value in team["estimates_ms"].items():
        if role not in roles:
            raise ValueError("unknown specialist estimate")
        _number(value, "duration estimate")
        estimates[role] = value
    windows = {}
    for pool, window in team["windows"].items():
        if pool not in pools:
            raise ValueError("unknown resource window")
        windows[pool] = _feedback({"workers": trace["limits"][pool], "adaptive": window}, wall)
    usage = {}
    for name, value in team["usage"].items():
        if name not in names:
            raise ValueError("unknown session")
        _number(value["requests"], "requests", integer=True)
        if value["tokens"] is not None:
            _number(value["tokens"], "tokens", integer=True)
        usage[name] = dict(requests=value["requests"], tokens=value["tokens"])
    return dict(
        scope=team["scope"],
        sources=team["sources"],
        windows=windows,
        usage=usage,
        estimates_ms=estimates,
        agents=sorted(roles),
        **(
            {"learning": _learning(team["learning"], trace["workers"])}
            if "learning" in team
            else {}
        ),
        **({"nodes": _placements(trace)} if "nodes" in team else {}),
        **({"confidence": _trust(team, windows, wall)} if "confidence" in team else {}),
    )


def _inspect(trace):
    """Validate a trace without running counterfactual simulations."""
    try:
        order = _check(trace)
        model = _model_stats(trace, {r["name"]: r for r in trace["tools"]})
        wall = max(a["end"] for r in trace["tools"] for a in r["attempts"])
        adaptive = _feedback(trace, wall)
        team = _team_stats(trace, wall)
    except (TypeError, KeyError, OverflowError, AttributeError) as exc:
        raise ValueError(f"malformed trace: {exc}") from None
    return order, model, wall, adaptive, team


def analyze(trace: dict) -> dict:
    """Return measured spans, the dependency lower bound and 1–16 worker forecasts."""
    order, model, wall, adaptive, team = _inspect(trace)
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
    return dict(
        measured={"ms": wall, "spans": spans},
        chain=path[::-1],
        lower_ms=max(score.values()),
        model=model,
        adaptive=adaptive,
        team=team,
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
            resources=_demand(r),
            agent=r["agent"] if stats["team"] else None,
            nodes=[a.get("node") for a in r["attempts"]]
            if stats["team"] and "nodes" in stats["team"]
            else [],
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
