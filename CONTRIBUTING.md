# Contributing

Try the demo first. When reporting a scheduling bug, include Python version, worker and pool limits, a small synthetic graph and the expected order. Never post private tool data. English and Chinese issues are welcome.

Run these from the checkout before submitting a change.

```sh
python -m unittest discover -s tests -v
python -m pip install ruff==0.17.8
ruff check callbraid examples tests benchmarks
ruff format --check callbraid examples tests benchmarks
```

For a report change, exercise the offline page with the optional browser smoke test.

```sh
python -m pip install playwright
python -m playwright install chromium
python -m callbraid demo
python -m callbraid report examples/deepseek-trace.json -o out/recorded.html
python -m callbraid report examples/adaptive-trace.json -o out/adaptive-report.html
python -m benchmarks.dashboard
python -m callbraid report examples/team-live.json -o out/team-live.html
python -m callbraid report examples/team-drift.json -o out/team-drift.html
python -m benchmarks.dashboard --teams
python -m callbraid report examples/dynamic-recovery.json -o out/dynamic-recovery.html
python -m callbraid report examples/cluster-live.json -o out/cluster-live.html
python -m benchmarks.dashboard --dynamic
python -m callbraid report examples/learn-live.json -o out/learn-live.html
python -m benchmarks.dashboard --online
python -m callbraid report examples/context-mixed.json -o out/context-mixed.html
python -m callbraid report examples/context-live.json -o out/context-live.html
python -m benchmarks.dashboard --context
python -m callbraid report examples/budget-live.json -o out/budget-live.html
python -m benchmarks.budget_stats
python -m callbraid report examples/risk-live.json -o out/risk-live.html
python -m benchmarks.risk_stats
python tests/browser_smoke.py
```

Set BROWSER_CHANNEL to msedge to use an installed Microsoft Edge instead. The test checks the demo, language switch, keyboard controls, mobile overflow and network requests. Screenshots go to out/.

Keep the runtime dependency-free. A replay change should include a hand-calculated example and coverage for ties or failures. Document any exported trace changes in docs/trace.md.
