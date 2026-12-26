"""Feedback control for global tool admission. All times are milliseconds."""

from __future__ import annotations

import math
from dataclasses import dataclass


class Overloaded(ConnectionError):
    """A tool may raise this to signal throttling, e.g. an HTTP 429 response."""


@dataclass(frozen=True, slots=True)
class Adaptive:
    """Immutable policy. Each top-level call gets independent feedback state."""

    start: int = 2
    target_ms: float | None = None

    def __post_init__(self):
        if type(self.start) is not int or self.start < 1:
            raise ValueError("start must be a positive integer")
        t = self.target_ms
        if t is not None and (type(t) not in (int, float) or not math.isfinite(t) or t <= 0):
            raise ValueError("target_ms must be a positive finite number")


class _Controller:
    """Windowed additive increase, multiplicative decrease with stale-sample suppression."""

    def __init__(self, policy: Adaptive, ceiling: int, origin: float = 0):
        self.origin = origin
        self.limit = min(policy.start, ceiling)
        self.ceiling = ceiling
        self.target = policy.target_ms
        self.epoch = 0
        self.slow = 0
        self.good = 0
        self.probe_at = ceiling + 1
        self.events = [{"at": 0, "limit": self.limit, "reason": "start"}]

    def _cut(self, at, reason):
        self.slow = self.good = 0
        self.probe_at = self.limit
        self.epoch += 1
        new = max(1, self.limit // 2)
        if new != self.limit:
            self.limit = new
            self.events.append({"at": at, "limit": new, "reason": reason})

    def observe(self, at, results):
        """Consume one scheduler tick, with overload taking priority over growth.

        A ticket captures (cut epoch, window size, saturated) at admission.
        After a cut, older calls may drain but cannot influence recovery.
        """
        fresh = [
            (ticket, duration, signal)
            for ticket, duration, signal in results
            if ticket[0] == self.epoch
        ]
        if any(signal == "overload" for _, _, signal in fresh):
            self._cut(at, "overload")
            return
        for (_, size, full), duration, signal in fresh:
            if not full or size != self.limit:
                continue
            if signal != "ok":
                self.slow = self.good = 0
                continue
            if self.target is not None and duration > self.target:
                self.good = 0
                self.slow += 1
                if self.slow >= 2:
                    self._cut(at, "latency")
                    return
                continue
            self.slow = 0
            self.good += 1
            # Require a longer quiet period before revisiting the last congested size.
            threshold = size * (4 if size + 1 >= self.probe_at else 1)
            if self.good >= threshold and size < self.ceiling:
                self.good = 0
                self.limit += 1
                if self.limit >= self.probe_at:
                    self.probe_at = self.ceiling + 1
                self.events.append({"at": at, "limit": self.limit, "reason": "healthy"})

    def export(self):
        return {"target_ms": self.target, "events": list(self.events)}


def _controller(policy, workers, origin):
    if policy is None or isinstance(policy, _Controller):
        return policy
    if not isinstance(policy, Adaptive):
        raise ValueError("adaptive must be an Adaptive policy")
    return _Controller(policy, workers, origin)
