import csv
import json
import unittest
from pathlib import Path

from callbraid import (
    Context,
    ContextualScheduler,
    Guardrails,
    Objective,
    Profile,
    Session,
    Specialist,
    Task,
    analyze,
    pareto_front,
    render,
)

ROOT = Path(__file__).resolve().parents[1]


class FrontTests(unittest.TestCase):
    def test_four_dimensions_ties_and_tradeoffs(self):
        points = {
            "cheap": [4, 2, 1, 0.5],
            "fast": [2, 2, 2, 0.5],
            "same": [2, 2, 2, 0.5],
            "waste": [4, 3, 2, 0.5],
            "busy": [5, 5, 5, 0.9],
        }
        self.assertEqual(pareto_front(points), ["cheap", "fast", "same", "busy"])
        self.assertEqual(pareto_front({}), [])
        for row in [[1, 2, -1, 0.7], [1, 2, 3, 2], [1, 2, float("nan"), 0.4]]:
            with self.assertRaises(ValueError):
                pareto_front({"bad": row})

    def test_inputs(self):
        self.assertEqual(Context(1024, 0.5).bucket, "long-busy")
        self.assertEqual(Context(1023, 0.49).bucket, "short-quiet")
        for options in [dict(pressure=1.1), dict(input_tokens=True), dict(transfer_from=" ")]:
            with self.assertRaises(ValueError):
                Context(**options)
        for options in [
            dict(probe_share=-0.1),
            dict(probe_share=2),
            dict(cooldown=0),
            dict(max_slowdown=0.8),
        ]:
            with self.assertRaises(ValueError):
                Guardrails(**options)


class ContextTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls = []
        self.alternate = 5
        self.menu = [Profile("base"), Profile("small", routes={"role": "other"})]
        self.options = dict(
            objective=Objective(0, 0, 1, 0, cost_target=20),
            metered=("role", "other"),
            discount=0.9,
            exploration=0,
        )

    def model(self, **kwargs):
        return ContextualScheduler(self.menu, **self.options, **kwargs)

    async def execute(self, model, scope="one", context=None, valid=True, workers=2):
        def bind(name):
            async def handler(task, parents):
                self.calls.append(name)
                return Session(
                    "only-memory",
                    {
                        "turns": [
                            dict(
                                prompt_tokens=100 if name == "role" else self.alternate,
                                completion_tokens=1,
                            )
                        ]
                    },
                    "stop",
                )

            return Specialist(name, handler, "api")

        run = await model.run(
            [Task("read", "role")],
            [bind("role"), bind("other")],
            scope=scope,
            workers=workers,
            capacities={"api": 2},
            context=context,
            verify=lambda _: valid,
        )
        self.trace = run.trace
        return analyze(run.trace)["team"]["learning"]

    async def test_budget_every_prefix_and_separate_contexts(self):
        model = self.model(guardrails=Guardrails(probe_share=0.25, max_slowdown=10000))
        for i in range(1, 13):
            item = await self.execute(model)
            self.assertLessEqual(item["decision"]["probes"], i * 0.25)
            if i < 4:
                self.assertEqual(item["profile"], "base")
            if i == 4:
                self.assertEqual(item["profile"], "small")
        self.assertEqual(len(self.calls), 12)
        for context in (Context(2000), Context(2000, 0.8), Context(10, 0.8)):
            item = await self.execute(model, context=context)
            self.assertEqual(item["round"], 1)
        pooled = self.model(use_context=False)
        await self.execute(pooled)
        item = await self.execute(pooled, context=Context(2000, 0.8))
        self.assertEqual((item["decision"]["bucket"], item["round"]), ("pooled", 2))

    async def test_zero_budget_and_rollback(self):
        model = self.model(guardrails=Guardrails(probe_share=0))
        for _ in range(4):
            self.assertEqual((await self.execute(model))["profile"], "base")
        model = self.model(guardrails=Guardrails(probe_share=1, cooldown=3))
        await self.execute(model)
        invalid = await self.execute(model, valid=False)
        self.assertEqual(invalid["reward"], -1)
        self.assertTrue(invalid["decision"]["breach"])
        following = await self.execute(model)
        self.assertEqual(following["decision"]["gate"], "rollback")
        self.assertEqual(following["decision"]["blocked"], ["small"])
        self.assertEqual(following["profile"], "base")

    async def test_transfer_is_explicit_scoped_and_not_a_target_visit(self):
        model = self.model(guardrails=None)
        await self.execute(model)
        await self.execute(model)
        saved = json.loads(json.dumps(model.snapshot()))
        self.assertNotIn("only-memory", json.dumps(saved))
        target = self.model(guardrails=Guardrails(probe_share=0.4))
        target.restore(saved)
        ctx = Context(transfer_from="one")
        item = await self.execute(target, "different", ctx)
        self.assertEqual(item["decision"]["priors"], ["base", "small"])
        self.assertEqual(item["reason"], "cold")
        self.assertEqual(
            (await self.execute(target, "different", ctx))["decision"]["gate"], "budget"
        )
        for other in (Context(), Context(transfer_from="no"), Context(3000, 0.5, "one")):
            self.assertFalse((await self.execute(target, "other", other))["decision"]["priors"])
        self.assertFalse(
            (await self.execute(target, "other", ctx, workers=1))["decision"]["priors"]
        )
        with self.assertRaises(ValueError):
            await self.execute(target, "one", ctx)
        target.restore(saved)
        self.assertEqual(target.snapshot(), saved)
        bad = json.loads(json.dumps(saved))
        next(iter(bad["contexts"].values()))["arms"][0]["mass"] = -1
        with self.assertRaises(ValueError):
            target.restore(bad)
        self.assertEqual(target.snapshot(), saved)

    async def test_bad_transfer_is_cut_and_front_is_validated(self):
        model = self.model(guardrails=None)
        await self.execute(model)
        await self.execute(model)
        ctx = Context(transfer_from="one")
        await self.execute(model, "new", ctx)
        self.alternate = 800
        item = await self.execute(model, "new", ctx)
        self.assertEqual(item["profile"], "small")
        self.assertTrue(item["decision"]["rejected"])
        item = await self.execute(model, "new", ctx)
        self.assertNotIn("small", item["decision"]["priors"])
        self.assertNotIn("only-memory", render(self.trace))
        self.trace["team"]["learning"]["decision"]["front"] = ["invented"]
        with self.assertRaises(ValueError):
            analyze(self.trace)

    async def test_source_over_cost_precheck(self):
        source = self.model(guardrails=None)
        await self.execute(source)
        self.alternate = 1000
        await self.execute(source)
        model = self.model(guardrails=Guardrails(max_cost=500))
        model.restore(source.snapshot())
        item = await self.execute(model, "new", Context(transfer_from="one"))
        self.assertIn("small", item["decision"]["blocked"])
        self.assertNotIn("small", item["decision"]["points"])

    def test_pareto_filter_changes_admission(self):
        def select(enabled):
            model = self.model(use_pareto=enabled, guardrails=None)
            model.exploration = 1

            def key(_):
                return "a" * 64

            arms = [
                dict(mass=4.0, reward=2.4, good=4.0, sums=[4, 4, 4, 3], visits=4),
                dict(mass=0.5, reward=0.25, good=0.5, sums=[1, 1, 1, 0.25], visits=1),
            ]
            model.restore(
                {
                    "version": 2,
                    "contexts": {"a" * 64: dict(round=5, probes=1, rollback=False, arms=arms)},
                }
            )
            return model._decide(key, "demo", None)[0]

        self.assertEqual(select(True), 0)
        self.assertEqual(select(False), 1)


class MatrixTests(unittest.TestCase):
    def test_paired_experiments_and_probes(self):
        for kind in ("local", "live"):
            live = kind == "live"
            with (ROOT / f"benchmarks/results/context-{kind}/runs.csv").open(
                encoding="utf-8"
            ) as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 14 if live else 1215)
            policies = (
                ["v06", "full"]
                if live
                else ["v06", "full", "no_context", "no_guard", "no_transfer", "no_pareto"]
            )
            scenes = ["flash"] if live else ["mixed", "size", "reverse", "steady"]
            expected = [
                (s, i, j, p)
                for s in scenes
                for i in range(1, 2 if live else 4)
                for j in range(1, 7 if live else 17)
                for p in policies
            ]
            self.assertCountEqual(
                [
                    (r["scenario"], int(r["stream"]), int(r["step"]), r["policy"])
                    for r in rows
                    if r["policy"] != "train"
                ],
                expected,
            )
            counts = {}
            for r in rows:
                self.assertEqual(r["status"], "ok")
                if live:
                    self.assertEqual(int(r["requests"]), 4)
                if r["policy"] == "no_transfer":
                    self.assertEqual(int(r["prior"]), 0)
                if r["policy"] == "full":
                    key = (r["scenario"], r["stream"], r["bucket"])
                    counts[key] = counts.get(key, 0) + 1
                    self.assertLessEqual(int(r["probes"]), counts[key] * 0.4)
            trace = json.loads(
                (
                    ROOT
                    / ("examples/context-live.json" if live else "examples/context-mixed.json")
                ).read_text(encoding="utf-8")
            )
            item = analyze(trace)["team"]["learning"]
            row = next(
                r
                for r in rows
                if r["scenario"] == scenes[0]
                and r["policy"] == "full"
                and r["stream"] == "1"
                and r["step"] == ("6" if live else "16")
            )
            self.assertAlmostEqual(item["reward"], float(row["reward"]))
