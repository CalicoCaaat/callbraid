import asyncio
import json
import unittest
from pathlib import Path

import callbraid as cb
from benchmarks.budget_stats import DATA, draws, interval, summarize

PROBS = {"a": 0.5, "b": 0.5}


class EvaluationTests(unittest.TestCase):
    def test_cross_fit(self):
        # Both folds see one matching action. DR baseline is from the other fold.
        log = [
            cb.LoggedAction("x", a, PROBS, y, c)
            for a, y, c in [("a", 0.2, 2), ("a", 0.8, 8), ("b", -1, 0), ("b", -1, 0)]
        ]
        value = cb.evaluate(log, {"x": "a"})
        self.assertEqual((value.ess, value.matches, value.max_weight), (2, 2, 2))
        self.assertEqual(value.cost, cb.Estimate(5, 5, 5))
        self.assertAlmostEqual(value.reward.dr, 0.5)

    def test_nonuniform_and_two_buckets(self):
        log = [
            cb.LoggedAction("x", "a", dict(a=0.25, b=0.75), 1, 2),
            cb.LoggedAction("y", "b", PROBS, 0.5, 5),
        ]
        result = cb.evaluate(log, {"x": "a", "y": "b"})
        self.assertAlmostEqual(result.ess, 1.8)
        self.assertEqual(result.cost.ips, 9)
        self.assertEqual(result.cost.snips, 3)
        self.assertEqual(result.reward.dr, 2.5)  # raw estimator is never clipped

    def test_opposite_fold_imputation(self):
        log = [
            cb.LoggedAction("x", a, PROBS, 0, c)
            for a, c in [("a", 2), ("a", 5), ("a", 4), ("b", 1)]
        ]
        # predictions 5,3,5,3. DR contributions -1,7,3,3.
        self.assertEqual(cb.evaluate(log, {"x": "a"}).cost.dr, 3)

    def test_overlap_and_samples(self):
        row = cb.LoggedAction("x", "a", PROBS, 0, 5)
        for rows, policy in [
            ([], {}),
            ([row], {}),
            ([row], {"x": "z"}),
            ([row], {"x": "b"}),
            ([cb.LoggedAction("x", "a", {"a": 1, "b": 0}, 1, 1)], {"x": "b"}),
        ]:
            with self.assertRaises(ValueError):
                cb.evaluate(rows, policy)

    def test_reject_invalid_logs(self):
        for probs, r, c in [
            ({"a": 1.2}, 0, 1),
            ({"a": 0, "b": 1}, 0, 1),
            ({}, 0, 1),
            ({"a": float("nan")}, 0, 1),
            (PROBS, 1.2, 2),
            (PROBS, 0, -1),
        ]:
            with self.assertRaises(ValueError):
                cb.LoggedAction("x", "a", probs, r, c)

    def test_distribution_is_frozen(self):
        p = PROBS.copy()
        row = cb.LoggedAction("x", "a", p, 1, 2)
        p["a"] = 1
        self.assertEqual(row.probabilities["a"], 0.5)


class BudgetTests(unittest.IsolatedAsyncioTestCase):
    def make(self, **kwargs):
        opts = dict(
            target=5,
            horizon=4,
            bounds={"a": 2, "b": 10},
            guardrails=cb.Guardrails(probe_share=1, max_slowdown=100),
            metered=["a", "b"],
            exploration=0,
        )
        return cb.BudgetedScheduler(
            [cb.Profile("a"), cb.Profile("b", routes={"a": "b"})], **{**opts, **kwargs}
        )

    async def execute(self, scheduler, cost=2, valid=True, context=None):
        def specialist(role):
            async def handle(name, parents):
                if cost == "cancel":
                    raise asyncio.CancelledError
                if cost is None:
                    return "missing"
                return cb.Session(
                    "answer",
                    {
                        "turns": [
                            dict(prompt_tokens=cost if role == "a" else 10, completion_tokens=0)
                        ]
                    },
                    "stop",
                )

            return cb.Specialist(role, handle, "pool")

        result = await scheduler.run(
            [cb.Task("call", "a")],
            [specialist("a"), specialist("b")],
            scope="stream",
            capacities={"pool": 1},
            verify=lambda _: valid,
            context=context,
        )
        return cb.analyze(result.trace)["team"]["learning"]

    async def test_reserve_price_and_horizon(self):
        s = self.make()
        rows = [await self.execute(s) for _ in range(4)]
        self.assertEqual([r["profile"] for r in rows], ["a", "b", "a", "a"])
        self.assertEqual(rows[1]["budget"]["next_price"], 0.12)
        self.assertEqual(rows[2]["budget"]["excluded"], ["b"])
        self.assertEqual(s.price, 0)
        self.assertEqual(s.remaining, 4)
        with self.assertRaises(cb.BudgetError):
            await self.execute(s)

    async def test_zero_budget_arm_and_invalid_charged(self):
        s = self.make(bounds=dict(a=0, b=10))
        row = await self.execute(s, 0)
        self.assertEqual(row["budget"]["spent"], 0)
        row = await self.execute(s, valid=False)
        self.assertEqual((row["status"], s.spent), ("invalid", 10))

    async def test_strict_equality_and_shared_wallet(self):
        s = self.make(target=2)
        for i in range(4):
            row = await self.execute(s, context=cb.Context(pressure=i % 2))
            self.assertEqual(row["budget"]["completed"], i + 1)
            self.assertEqual(row["budget"]["held"], s.remaining)
        self.assertEqual(s.remaining, 0)

    async def test_cancel_overrun_missing_lock(self):
        for cost, error in [
            (None, cb.BudgetError),
            (3, cb.BudgetError),
            ("cancel", asyncio.CancelledError),
        ]:
            s = self.make()
            with self.assertRaises(error):
                await self.execute(s, cost)
            with self.assertRaises(cb.BudgetError):
                s.snapshot()
            with self.assertRaises(cb.BudgetError):
                await self.execute(s)

    async def test_restore(self):
        s = self.make()
        await self.execute(s)
        await self.execute(s)
        data = json.loads(json.dumps(s.snapshot()))
        restored = self.make()
        restored.restore(data)
        self.assertEqual(restored.snapshot(), data)
        self.assertEqual((await self.execute(restored))["budget"]["spent"], 14)
        with self.assertRaises(cb.BudgetError):
            restored.restore(data)
        with self.assertRaises(ValueError):
            self.make(target=6).restore(data)
        for key, x in [("completed", 3), ("spent", 21), ("price", float("nan"))]:
            with self.assertRaises(ValueError):
                self.make().restore({**data, key: x})

    async def test_ess_gate_and_priors(self):
        log = [cb.LoggedAction("short-quiet", a, PROBS, 1, 1) for a in "aabbaabb"]
        for minimum, expected in [(4, ["a", "b"]), (5, [])]:
            row = await self.execute(self.make(log=log, min_ess=minimum))
            self.assertEqual(row["budget"]["offline"], expected)

    def test_configuration(self):
        for opts in [
            dict(target=0),
            dict(target=1),
            dict(horizon=True),
            dict(bounds={"a": 2}),
            dict(bounds={"a": 2, "b": -1}),
            dict(step_size=-1),
            dict(log=[cb.LoggedAction("x", "a", dict(a=1, b=0), 0, 1)]),
            dict(log=[cb.LoggedAction("x", "a", PROBS, 0, 3)]),
        ]:
            with self.assertRaises(ValueError):
                self.make(**opts)

    def test_report_projection(self):
        sample = Path(__file__).resolve().parents[1] / "examples" / "budget-live.json"
        trace = json.loads(sample.read_text(encoding="utf-8"))
        b = trace["team"]["learning"]["budget"]
        b["internal"] = "do-not-include"
        self.assertNotIn("do-not-include", cb.render(trace))
        b["spent"] += 1
        with self.assertRaises(ValueError):
            cb.analyze(trace)


class ExperimentTests(unittest.TestCase):
    def test_pairing(self):
        weights = list(draws(n=3, count=100))
        self.assertEqual(weights, list(draws(n=3, count=100)))
        self.assertEqual(interval([2, 2, 2], weights), [2] * 5)
        self.assertEqual(interval([1, 2, 3], weights)[0], 2)

    def test_complete_matrix(self):
        results = summarize(DATA, count=30)
        rows = results["study"]["all"]
        self.assertEqual(rows["full"]["breach"]["mean"][0], 0)
        self.assertAlmostEqual(rows["no_reserve"]["breach"]["mean"][0], 11 / 120)
        self.assertAlmostEqual(
            rows["v07"]["tokens"]["delta"][0],
            rows["full"]["tokens"]["mean"][0] - rows["v07"]["tokens"]["mean"][0],
        )
        self.assertEqual(sum(r["requests"] for r in results["live"].values()), 80)
