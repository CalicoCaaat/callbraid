import io
import json
import random
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from callbraid import analyze, render
from callbraid.__main__ import main


def row(name, start, end, needs=(), pool=None):
    return dict(
        name=name,
        needs=list(needs),
        pool=pool,
        status="ok",
        attempts=[dict(start=start, end=end, error=None)],
    )


def trace(*rows):
    return dict(version=1, workers=3, limits={"git": 1}, title="Test", tools=list(rows))


class ReplayTests(unittest.TestCase):
    def test_recorded_capacity(self):
        data = trace(row("a", 0, 3, pool="git"), row("b", 1, 4, pool="git"))
        with self.assertRaises(ValueError):
            analyze(data)
        data["limits"]["git"] = 2
        data["workers"] = 1
        with self.assertRaises(ValueError):
            analyze(data)
        data["tools"][1]["attempts"][0]["start"] = 3
        self.assertEqual(analyze(data)["measured"]["ms"], 4)

    def test_chain_and_work(self):
        data = trace(row("a", 0, 6), row("b", 0, 4), row("join", 7, 9, ("a", "b")))
        result = analyze(data)
        self.assertEqual(result["chain"], ["a", "join"])
        self.assertEqual(result["measured"]["ms"], 9)
        self.assertEqual(result["lower_ms"], 8)
        self.assertEqual([r["ms"] for r in result["replay"]], [12, 8, 8])

    def test_limited_pool(self):
        data = trace(row("a", 0, 5, pool="git"), row("b", 5, 8, pool="git"), row("c", 1, 6))
        result = analyze(data)
        self.assertEqual(result["replay"][1]["ms"], 8)
        self.assertEqual(result["replay"][1]["spans"][2], [[0, 5]])

    def test_retry_backoff_overlaps_work(self):
        data = trace(row("x", 0, 1), row("y", 1, 4))
        attempts = data["tools"][0]["attempts"]
        attempts[0].update(error="TimeoutError", retry_ms=5)
        attempts.append(dict(start=6, end=7, error=None))
        result = analyze(data)
        self.assertEqual(result["replay"][0]["ms"], 7)
        self.assertEqual(result["lower_ms"], 7)

    def test_simultaneous_finish_and_zero_cost(self):
        data = trace(row("a", 0, 0), row("b", 0, 0), row("c", 0, 0, ["a", "b"]))
        self.assertEqual(analyze(data)["replay"][1]["ms"], 0)

    def test_malformed(self):
        for bad in [
            {},
            [],
            trace(),
            trace(row("x", 4, 3)),
            trace(row("x", 0, float("inf"))),
            trace(row("x", 1, 3), row("z", 2, 4, ["x"])),
            trace(row("x", 1, 3, ["z"])),
            trace(row("x", 1, 3, ["x"])),
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                render(bad)

    def test_html_escape_and_export_projection(self):
        data = trace(row("</script><img src=x>", 0, 1))
        data["tools"][0]["output"] = "secret data"
        html = render(data)
        self.assertNotIn("</script><img", html)
        self.assertNotIn("secret data", html)
        self.assertIn(r"\u003c/script>", html)
        self.assertNotIn("__TRACE_JSON__", html)

    def test_seeded_dags(self):
        rng = random.Random(123)
        for _ in range(30):
            rows = []
            for i in range(14):
                deps = [str(j) for j in range(i) if rng.random() < 0.18]
                rows.append(
                    row(
                        str(i),
                        i * 10,
                        i * 10 + rng.randrange(1, 10),
                        deps,
                        rng.choice(["git", None]),
                    )
                )
            data = trace(*rows)
            stats = analyze(data)
            for workers, view in enumerate(stats["replay"], 1):
                self.assertGreaterEqual(view["ms"], stats["lower_ms"])
                spans = [group[0] for group in view["spans"]]
                for i, (start, _end) in enumerate(spans):
                    self.assertTrue(all(spans[int(p)][1] <= start for p in rows[i]["needs"]))
                    active = [k for k, (a, b) in enumerate(spans) if a <= start < b]
                    self.assertLessEqual(len(active), workers)
                    self.assertLessEqual(sum(rows[k]["pool"] == "git" for k in active), 1)

    def test_cli_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.json"
            path.write_text(json.dumps(trace(row("a", 0, 9))), encoding="utf-8")
            out = path.with_suffix(".html")
            with redirect_stdout(io.StringIO()) as stream:
                main(["stats", str(path)])
                self.assertEqual(json.loads(stream.getvalue())["measured_ms"], 9)
                main(["report", str(path), "-o", str(out)])
            self.assertEqual(
                out.read_text(encoding="utf-8"), render(json.loads(path.read_text()))
            )
            with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                main(["report", str(path), "-o", str(path)])
