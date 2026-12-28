"""Optional visual smoke test. Run after python -m callbraid demo."""

import os
from pathlib import Path

from playwright.sync_api import sync_playwright

with sync_playwright() as pw:
    browser = pw.chromium.launch(channel=os.getenv("BROWSER_CHANNEL") or None)
    page = browser.new_page(viewport={"width": 1320, "height": 900})
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on(
        "request",
        lambda req: errors.append(req.url) if req.url.startswith("http") else None,
    )
    page.goto(Path("out/report.html").resolve().as_uri())
    assert page.locator(".row").count() == 9
    page.screenshot(path="out/desktop.png", full_page=True)
    page.locator("#columns button").first.click()
    assert page.locator("#count").inner_text() == "1"
    assert "1.00" in page.locator(".metric").nth(1).inner_text()
    page.locator("#workers").press("ArrowRight")
    assert page.locator("#count").inner_text() == "2"
    page.locator("#actual").click()
    page.locator(".row").last.click()
    assert "Write brief" in page.locator("#detail").inner_text()
    page.locator("#lang").click()
    assert "实测" in page.locator("#mode").inner_text()
    page.screenshot(path="out/desktop-zh.png", full_page=True)
    for width in (1024, 768, 390, 320):
        page.set_viewport_size({"width": width, "height": 820})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
        if width == 390:
            page.screenshot(path="out/mobile.png", full_page=True)
    page.set_viewport_size({"width": 1320, "height": 870})
    page.goto(Path("out/recorded.html").resolve().as_uri())
    assert page.locator(".row").count() == 5
    assert "817" in page.locator("#usage").inner_text()
    assert "3 / 3" in page.locator("#metrics").inner_text()
    page.locator(".row").last.click()
    assert "485" in page.locator("#detail").inner_text()
    page.screenshot(path="out/model.png", full_page=True)
    page.locator("#lang").click()
    page.screenshot(path="out/model-zh.png", full_page=True)
    page.locator("#columns button").first.click()
    assert "817" in page.locator("#usage").inner_text()
    assert "1.00" in page.locator(".metric").nth(1).inner_text()
    for width in (1024, 768, 390, 320):
        page.set_viewport_size({"width": width, "height": 820})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), width
    page.set_viewport_size({"width": 1320, "height": 870})
    page.goto(Path("out/adaptive-report.html").resolve().as_uri())
    assert page.locator("#feedback").is_visible()
    page.locator("#changes .down").first.click()
    assert "Latency" in page.locator("#status").inner_text()
    page.locator("#forecast").click()
    assert not page.locator("#feedback").is_visible()
    page.locator("#actual").click()
    page.locator("#lang").click()
    page.screenshot(path="out/window-zh.png")
    page.set_viewport_size({"width": 360, "height": 820})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.goto(Path("out/comparison.html").resolve().as_uri())
    assert page.locator("#bars .row").count() == 9
    page.locator("#lang").click()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size({"width": 1180, "height": 820})
    page.screenshot(path="out/comparison-zh.png", full_page=True)
    page.locator("#tabs button").last.click()
    page.locator("#metric").select_option("tool_span_ms")
    assert page.locator("#bars .row").count() == 3
    assert "251.2" in page.locator("#bars .hot").inner_text()
    page.goto(Path("out/team-live.html").resolve().as_uri())
    assert "116 tokens" in page.locator("#history").inner_text()
    page.locator(".row").last.click()
    assert "Planner" in page.locator("#detail").inner_text()
    page.locator("#lang").click()
    page.screenshot(path="out/team-live-zh.png", full_page=True)
    page.locator("#forecast").click()
    assert not page.locator("#team").is_visible()
    page.goto(Path("out/team-drift.html").resolve().as_uri())
    assert page.locator("#pools > div").count() == 2
    page.set_viewport_size({"width": 360, "height": 820})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.goto(Path("out/team-comparison.html").resolve().as_uri())
    page.locator("#lang").click()
    assert page.locator("#bars .row").count() == 4
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size({"width": 1180, "height": 820})
    page.screenshot(path="out/teams-zh.png", full_page=True)
    page.locator("#tabs button").last.click()
    assert page.locator("#bars .row").count() == 2
    assert "17.3%" in page.locator("#headline").inner_text()
    page.locator("#metric").select_option("p95_ms")
    assert "657.6" in page.locator("#bars .hot").inner_text()
    page.goto(Path("out/dynamic-recovery.html").resolve().as_uri())
    assert "Fallback" in page.locator(".phases").first.inner_text()
    page.locator("#lang").click()
    assert "恢复" in page.locator(".phases").first.inner_text()
    page.goto(Path("out/cluster-live.html").resolve().as_uri())
    assert page.locator(".worker").count() == 2
    page.locator(".row").last.click()
    assert "east" in page.locator("#detail").inner_text()
    page.locator("#lang").click()
    page.screenshot(path="out/nodes-zh.png", full_page=True)
    page.set_viewport_size({"width": 350, "height": 820})
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.goto(Path("out/dynamic-comparison.html").resolve().as_uri())
    page.locator("#lang").click()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.locator("#tabs button").count() == 6
    page.set_viewport_size({"width": 1180, "height": 820})
    page.locator("#metric").select_option("p95_ms")
    assert "60.0%" in page.locator("#headline").inner_text()
    page.screenshot(path="out/dynamic-zh.png", full_page=True)
    page.locator("#tabs button").last.click()
    assert "17.8%" in page.locator("#headline").inner_text()
    page.goto(Path("out/learn-live.html").resolve().as_uri())
    assert "brief" in page.locator("#learning").inner_text()
    page.locator("#forecast").click()
    assert not page.locator("#learning").is_visible()
    page.goto(Path("out/online-comparison.html").resolve().as_uri())
    assert page.locator("#map button").count() == 48
    page.locator("#lang").click()
    page.locator("#map button").nth(3).click()
    assert "240 tokens" in page.locator("#detail").inner_text()
    assert "55.2%" in page.locator("#change").inner_text()
    page.screenshot(path="out/online-zh.png", full_page=True)
    page.locator("#tabs button").last.click()
    assert page.locator("#map button").count() == 6
    page.locator("#metric").select_option("tokens")
    assert "-40.9%" in page.locator("#change").inner_text()
    page.locator("#map button").last.click()
    assert "59 tokens" in page.locator("#detail").inner_text()
    for width in (768, 390, 320):
        page.set_viewport_size({"width": width, "height": 820})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size({"width": 1200, "height": 920})
    page.goto(Path("out/context-mixed.html").resolve().as_uri())
    assert page.locator(".frontier .efficient").count() >= 1
    page.locator("#lang").click()
    assert "迁移先验" in page.locator("#learning").inner_text()
    page.locator("#forecast").click()
    assert not page.locator("#learning").is_visible()
    page.goto(Path("out/context-live.html").resolve().as_uri())
    assert "brief" in page.locator(".frontier").inner_text()
    page.goto(Path("out/context-comparison.html").resolve().as_uri())
    page.locator("#lang").click()
    assert page.locator("#map button").count() == 48
    assert "3.4%" in page.locator("#summary").inner_text()
    page.locator("#map button").nth(4).click()
    page.screenshot(path="out/context-zh.png", full_page=True)
    page.locator("#choice").select_option("no_transfer")
    assert "迁移先验 无" in page.locator("#detail").inner_text()
    page.locator("#metric").select_option("elapsed_ms")
    assert "-25.5%" in page.locator("#summary").inner_text()
    for width in (768, 390, 320):
        page.set_viewport_size({"width": width, "height": 820})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#tabs button").last.click()
    assert page.locator("#map button").count() == 6
    assert page.locator("#choice option").count() == 2
    page.set_viewport_size({"width": 1200, "height": 940})
    page.goto(Path("out/budget-live.html").resolve().as_uri())
    page.locator("#lang").click()
    assert "离线先验" in page.locator("#learning").inner_text()
    page.goto(Path("out/budget-comparison.html").resolve().as_uri())
    assert "-193.43" in page.locator("#plot").inner_text()
    page.locator("#lang").click()
    assert "2474" in page.locator("#live").inner_text()
    page.screenshot(path="out/budget-zh.png", full_page=True)
    page.locator("#scene").select_option("shift")
    page.locator("#metric").select_option("wall_ms")
    assert "+6.92" in page.locator("#plot").inner_text()
    page.locator("#mode").select_option("mean")
    assert page.locator(".row").count() == 15
    for width in (768, 390, 320):
        page.set_viewport_size({"width": width, "height": 820})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.set_viewport_size({"width": 1200, "height": 940})
    page.goto(Path("out/risk-live.html").resolve().as_uri())
    page.locator("#lang").click()
    assert "调度前风险" in page.locator("#learning").inner_text()
    page.goto(Path("out/risk-comparison.html").resolve().as_uri())
    assert "-4.54" in page.locator("#plot").inner_text()
    page.locator("#lang").click()
    assert "去时序差分" in page.locator("#plot").inner_text()
    page.screenshot(path="out/risk-zh.png", full_page=True)
    page.locator("#scene").select_option("live")
    page.locator("#metric").select_option("quality")
    page.locator("#mode").select_option("mean")
    assert page.locator(".row").count() == 2
    for width in (768, 390, 320):
        page.set_viewport_size({"width": width, "height": 820})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not errors, errors
    browser.close()
