import csv
import io
import json
import unittest
from contextlib import redirect_stderr
from pathlib import Path

from benchmarks.compare import measure
from benchmarks.dashboard import build
from callbraid import analyze
from callbraid.__main__ import main

ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "benchmarks" / "results"


class BenchmarkTests(unittest.TestCase):
    def test_team_results(self):
        for group, scenarios, n, policies, calibrations in [
            (
                "team-local",
                ["mixed", "pipeline", "weighted", "drift"],
                5,
                ["v03", "fixed", "cold", "warm"],
                3,
            ),
            ("team-live", ["flash"], 3, ["v03", "warm"], 1),
        ]:
            with (RESULTS / group / "runs.csv").open(encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            expected = [(s, i, p) for s in scenarios for i in range(1, n + 1) for p in policies]
            expected += [(s, 0, "train") for s in scenarios for _ in range(calibrations)]
            self.assertCountEqual(
                [(r["scenario"], int(r["repeat"]), r["policy"]) for r in rows], expected
            )
            for r in rows:
                live = group == "team-live"
                self.assertLessEqual(int(r["peak"]), 3 if live else 8)
                self.assertEqual(int(r["requests"]), 4 if live else 0)
                self.assertGreaterEqual(float(r["elapsed_ms"]), float(r["p95_ms"]))
            trace = json.loads(
                (
                    ROOT / "examples" / ("team-live.json" if live else "team-drift.json")
                ).read_text(encoding="utf-8")
            )
            self.assertEqual(analyze(trace)["team"]["sources"], calibrations)

    def test_recording_matches_csv(self):
        for kind, fixture, scenario, repeat in [
            ("local", "adaptive-trace.json", "shift", "1"),
            ("live", "adaptive-live.json", "deepseek", "2"),
        ]:
            trace = json.loads((ROOT / "examples" / fixture).read_text(encoding="utf-8"))
            with (RESULTS / kind / "runs.csv").open(encoding="utf-8") as f:
                row = next(
                    r
                    for r in csv.DictReader(f)
                    if r["policy"] == "adaptive"
                    and r["scenario"] == scenario
                    and r["repeat"] == repeat
                )
            for name, value in measure(trace).items():
                self.assertEqual(float(row[name]) if row[name] else None, value, name)
            self.assertTrue(analyze(trace)["adaptive"]["events"])

    def test_full_comparison_matrix(self):
        for group, scenarios, n, policies in [
            ("local", ["open", "limited", "shift"], 5, [*map(str, range(1, 9)), "adaptive"]),
            ("live", ["deepseek"], 3, ["1", "3", "adaptive"]),
        ]:
            with (RESULTS / group / "runs.csv").open(encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            expected = [
                (s, str(i), p) for s in scenarios for i in range(1, n + 1) for p in policies
            ]
            self.assertCountEqual(
                [(r["scenario"], r["repeat"], r["policy"]) for r in rows], expected
            )
            for r in rows:
                cap = (
                    int(r["policy"])
                    if r["policy"] != "adaptive"
                    else (3 if group == "live" else 8)
                )
                self.assertLessEqual(int(r["peak"]), cap)
                self.assertGreaterEqual(float(r["elapsed_ms"]), float(r["tool_span_ms"]))

    def test_no_network_dashboard(self):
        html = build(RESULTS / "local" / "runs.csv", RESULTS / "live" / "runs.csv")
        self.assertNotIn("__RESULTS__", html)
        self.assertNotIn("https://", html)

    def test_invalid_cli_switches(self):
        for args in [
            ["--start", "3"],
            ["--adaptive", "--target-ms", "0"],
            ["--adaptive", "--start", "0"],
        ]:
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                main(["demo", *args])
