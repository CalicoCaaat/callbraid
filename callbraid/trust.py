"""Age-weighted admission priors with per-pool drift detection."""

from dataclasses import dataclass
from statistics import median

from .core import _number


@dataclass(frozen=True, slots=True)
class Confidence:
    """Opt into guarded prediction. Half-life and explicit trace ages are in seconds."""

    half_life: float = 3600
    ages: tuple[float, ...] | None = None
    threshold: float = 0.6
    recovery: int = 4

    def __post_init__(self):
        _number(self.half_life, "half_life", minimum=1e-6)
        _number(self.threshold, "threshold", minimum=1e-6)
        if self.threshold > 1:
            raise ValueError("threshold must be at most one")
        _number(self.recovery, "recovery", integer=True, minimum=1)
        if self.ages is not None:
            for value in self.ages:
                _number(value, "history age")


def weight(config, trace, index, now):
    if config.ages is not None:
        age = config.ages[index]
    else:
        then = trace["team"].get("recorded_at")
        if then is None:
            return 0.0
        _number(then, "recorded_at")
        if then > now:
            return 0.0
        age = now - then
    return 2.0 ** (-age / config.half_life)


def weighted_median(samples):
    midpoint = sum(w for _, w in samples) / 2
    total = 0
    for value, w in sorted(samples):
        total += w
        if total >= midpoint:
            return value
    return median(x for x, _ in samples)


class Guard:
    def __init__(self, config, observations, start):
        self.config = config
        self.streak = 0
        scores = {}
        for level, records in observations.items():
            mass = sum(w for _, w, _ in records)
            if not mass:
                continue
            ratio = sum(w for ok, w, _ in records if ok) / mass
            evidence = sum(dict((i, w) for _, w, i in records).values())
            # Independent runs matter more than extra attempts in the same run.
            scores[level] = (
                ratio * min(1, mass / 4) * min(1, evidence / 2) if ratio >= 0.75 else 0.0
            )
        trusted = [n for n, score in scores.items() if score >= config.threshold]
        self.start = max(trusted, default=start)
        self.score = scores.get(self.start, 0) if trusted else max(scores.values(), default=0.0)
        self.mode = "trusted" if trusted else "cautious"
        self.start_cap = start
        self.deadlines = {}
        self.events = [dict(at=0, mode=self.mode)]
        self.slow = 0

    def change(self, at, mode):
        self.mode = mode
        self.events.append(dict(at=at, mode=mode))
        self.streak = self.slow = 0

    def watch(self, name, ctrl, at):
        if ctrl.target is not None:
            self.deadlines[name] = (ctrl.epoch, at + ctrl.target)

    def poll(self, ctrl, now):
        # A long-running task is evidence even before its completion callback.
        deadline = min(
            (d for epoch, d in self.deadlines.values() if epoch == ctrl.epoch),
            default=float("inf"),
        )
        if now < deadline:
            return deadline
        self.alarm(ctrl, deadline, "latency")
        return float("inf")

    def alarm(self, ctrl, at, reason):
        if self.mode != "fallback":
            self.change(at, "fallback")
        self.streak = self.slow = 0
        previous = ctrl.limit
        ctrl._cut(at, reason)
        if ctrl.limit > self.start_cap:
            ctrl.limit = self.start_cap
            ctrl.events[-1].update(limit=ctrl.limit, reason="drift")
        ctrl.probe_at = min(previous, ctrl.limit + 1)

    def observe(self, ctrl, at, records, estimates):
        fresh = [(tag, d, s, role) for tag, d, s, role in records if tag[0] == ctrl.epoch]
        if not fresh:
            return
        alarm = None
        results = []
        for tag, duration, signal, role in fresh:
            target = ctrl.target
            if target is None and role in estimates:
                target = max(5, 2.5 * estimates[role])
            late = target is not None and duration > target
            results.append((tag, duration, signal))
            if signal == "overload":
                alarm = "overload"
                break
            if late:
                self.slow += 1
                self.streak = 0
                if self.slow >= 2 or duration >= 1.5 * target:
                    alarm = "latency"
                    break
            else:
                self.slow = 0
                self.streak = self.streak + 1 if signal == "ok" else 0
        if alarm:
            self.alarm(ctrl, at, alarm)
            return
        if self.mode == "fallback":
            if self.streak < self.config.recovery:
                return
            self.change(at, "recovered")
            ctrl.probe_at = ctrl.limit + 1
        ctrl.observe(at, results)

    def export(self):
        return dict(score=round(self.score, 6), events=self.events)
