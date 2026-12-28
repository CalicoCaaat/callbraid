import json
import unittest
from pathlib import Path

import callbraid as cb
from benchmarks.budget_live import run
from benchmarks.budget_stats import read
from benchmarks.risk_live import learner, tasks
from benchmarks.risk_replay import missing
from benchmarks.risk_stats import DATA, paid, simulations

BOUNDS = {"a": 2, "b": 10}
KEY = "a" * 64


def scheduler(**overrides):
    opts = dict(target=6, horizon=8, bounds=BOUNDS, guardrails=None, exploration=0)
    return cb.RiskScheduler([cb.Profile("a"), cb.Profile("b")], **{**opts, **overrides})


def tick(s, *, wall=30, valid=True):
    i, _, decision = s._decide(lambda _: KEY, "stream", None)
    metrics = dict(
        status="ok" if valid else "invalid",
        cost=s.bounds[i],
        reward=0.75 if valid else -1,
        utilization=0.8,
        wall_ms=wall,
        p95_ms=10,
    )
    return i, s._update(decision, i, metrics)


class Estimates(unittest.TestCase):
    def test_fractional_tail(self):
        self.assertAlmostEqual(cb.cvar([1, 2, 3, 4], 0.625), 11 / 3)
        self.assertAlmostEqual(cb.cvar([2, 8], 0.90), 8)
        self.assertEqual(cb.cvar([1, 2, 3], 0), 2)
        for values, alpha in [([], 0), ([1], 1), ([-1], 0.1), ([float("nan")], 0)]:
            with self.assertRaises(ValueError):
                cb.cvar(values, alpha)

    def test_beta_posterior(self):
        self.assertAlmostEqual(cb.failure_probability(0, 0), 0.85**9)
        self.assertAlmostEqual(cb.failure_probability(1, 1), 0.85**10 + 10 * 0.15 * 0.85**9)
        self.assertLess(cb.failure_probability(1, 10), cb.failure_probability(1, 1))
        with self.assertRaises(ValueError):
            cb.failure_probability(2, 1)

    def test_options(self):
        for opts in (
            dict(window=0),
            dict(window=257),
            dict(rate=-1),
            dict(alpha=1),
            dict(tail_ms=0),
            dict(gamma=1),
            dict(bayesian=1),
        ):
            with self.assertRaises(ValueError):
                cb.RiskPolicy(**opts)

    def test_reserve_before_randomization(self):
        h = cb.Acquisition(BOUNDS, total=23, share=0.5)
        self.assertTrue(h.reserve())
        with self.assertRaises(cb.BudgetError):
            h.reserve()
        row = cb.LoggedAction("short-quiet", "a", {"a": 0.5, "b": 0.5}, 0.4, 2)
        h.settle(row)
        self.assertFalse(h.reserve())
        self.assertEqual(h.log, (row,))
        with self.assertRaises(cb.BudgetError):
            h.settle(row)

    def test_bad_settlement_blocks_collection(self):
        h = cb.Acquisition(BOUNDS, total=30, share=1)
        h.reserve()
        with self.assertRaises(cb.BudgetError):
            h.settle(cb.LoggedAction("x", "a", {"a": 0.5, "b": 0.5}, 0.5, 3))
        with self.assertRaises(cb.BudgetError):
            _ = h.log
        with self.assertRaises(cb.BudgetError):
            h.reserve()


class Controller(unittest.TestCase):
    def test_history_charge(self):
        s = scheduler(history_cost=9)
        self.assertEqual(s.target, 4)
        for _ in range(8):
            _, row = tick(s)
            self.assertLessEqual(row["risk"]["all_in"], 48)
        self.assertEqual(s.spent + 9, row["risk"]["all_in"])
        with self.assertRaises(ValueError):
            scheduler(history_cost=33)

    def test_posterior_and_cvar_independent(self):
        for valid, wall, config, blocked in [
            (False, 30, cb.RiskPolicy(), True),
            (False, 30, cb.RiskPolicy(bayesian=False), False),
            (True, 201, cb.RiskPolicy(), True),
            (True, 201, cb.RiskPolicy(tail=False), False),
        ]:
            s = scheduler(risk=config)
            tick(s)
            self.assertEqual(tick(s, wall=wall, valid=valid)[0], 1)
            i, row = tick(s)
            self.assertEqual("b" in row["risk"]["blocked"], blocked)
            if blocked:
                self.assertEqual(i, 0)

    def test_window_expires_and_preserves_baseline(self):
        s = scheduler(risk=cb.RiskPolicy(window=1))
        tick(s, wall=300)
        _, row = tick(s, wall=300)
        self.assertIn("a", row["risk"]["alerts"])
        self.assertNotIn("a", row["risk"]["blocked"])
        self.assertIn("b", tick(s)[1]["risk"]["blocked"])
        self.assertFalse(tick(s)[1]["risk"]["blocked"])

    def test_projected_price(self):
        for adaptive in [True, False]:
            s = scheduler(risk=cb.RiskPolicy(adaptive=adaptive))
            tick(s)
            self.assertEqual(s.price, 0)
            _, row = tick(s)
            step = 0.12 / (1 + 2 * (2 / 3) ** 2) ** 0.5 if adaptive else 0.12
            self.assertAlmostEqual(row["risk"]["step"], step)
            self.assertAlmostEqual(s.price, step * 2 / 3)

    def test_delayed_td_and_terminal(self):
        s = scheduler(horizon=2)
        tick(s)
        self.assertFalse(s.snapshot()["q"])
        self.assertIsNotNone(s.snapshot()["pending"])
        tick(s)
        self.assertIsNone(s.snapshot()["pending"])
        self.assertAlmostEqual(s.snapshot()["q"][KEY + ".even"][0], 0.35 * 0.25)
        disabled = scheduler(risk=cb.RiskPolicy(blend=0))
        for _ in range(4):
            tick(disabled)
        self.assertEqual(disabled.snapshot()["q"], {})

    def test_bootstrap_uses_next_value(self):
        # Cost equals target at every step. A single state and action permit hand calculation.
        s = cb.RiskScheduler([cb.Profile("a")], bounds={"a": 2}, target=2, horizon=4)
        for _ in range(3):
            tick(s)
        q = 0.35 * 0.25
        self.assertAlmostEqual(
            s.snapshot()["q"][KEY + ".even"][0], q + 0.35 * (0.25 + 0.7 * q - q)
        )

    def test_checkpoint_equivalence(self):
        s = scheduler()
        for _ in range(3):
            tick(s)
        restored = scheduler()
        restored.restore(json.loads(json.dumps(s.snapshot())))
        for _ in range(5):
            self.assertEqual(tick(s), tick(restored))
        self.assertEqual(s.snapshot(), restored.snapshot())

    def test_checkpoint_validation(self):
        s = scheduler()
        tick(s)
        snap = s.snapshot()
        for bad in [
            dict(squares=-1),
            dict(observations={}),
            dict(pending=None),
            dict(q={"x.even": [None, None]}),
        ]:
            with self.assertRaises(ValueError):
                scheduler().restore({**snap, **bad})
        with self.assertRaises(ValueError):
            scheduler(risk=cb.RiskPolicy(gamma=0)).restore(snap)


class Study(unittest.IsolatedAsyncioTestCase):
    async def test_truncation_counts_usage(self):
        async def client(messages, tools):
            return dict(
                choices=[dict(finish_reason="length", message=dict(role="assistant"))],
                usage=dict(prompt_tokens=13, completion_tokens=12),
            )

        s = learner(cb, [], 0)
        item, _ = await run(cb, client, s, 101, tasks=tasks(101))
        self.assertEqual((item["status"], item["requests"], item["tokens"]), ("failed", 2, 50))
        self.assertEqual(s.spent, 50)

    def test_report_projection(self):
        path = Path(__file__).resolve().parents[1] / "examples" / "risk-live.json"
        trace = json.loads(path.read_text(encoding="utf-8"))
        risk = trace["team"]["learning"]["risk"]
        risk["stats"]["compact"]["private"] = "private-example"
        self.assertNotIn("private-example", cb.render(trace))
        risk["all_in"] += 1
        with self.assertRaises(ValueError):
            cb.analyze(trace)

    def test_released_matrix(self):
        result = simulations(DATA, 30)
        self.assertEqual(result["all"]["full"]["breach"]["mean"][0], 0)
        live = paid(DATA, 30)
        self.assertEqual((live["requests"], live["held"]), (514, 106))
        self.assertEqual(live["totals"]["full"]["correct"], 103)
        self.assertEqual(live["matched"], 118)

    def test_replay_coverage(self):
        self.assertEqual(
            missing(read(DATA / "live.csv")),
            [(int(r["input"]), r["profile"]) for r in read(DATA / "supplement.csv")],
        )
        rows = read(DATA / "replay.csv")
        self.assertEqual(len(rows), 2 * 7 * (12 + 4 + 1))
        for h in (10, 30, 120):
            subset = [r for r in rows if int(r["horizon"]) == h]
            arms = [[r["actions"] for r in subset if r["policy"] == p] for p in ("v08", "full")]
            self.assertEqual(sum(len(a) for a in arms[0]), 240)
            self.assertEqual(arms[0] == arms[1], h < 120)
