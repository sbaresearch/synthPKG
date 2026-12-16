"""Browser smoke test: clicking a circle in the Graph tab opens its branch (skipped without playwright/chromium)."""
from __future__ import annotations

import socket
import threading
import time
from pathlib import Path

import pytest
import uvicorn

from viewer.app import create_app

pw = pytest.importorskip("playwright.sync_api")
pytestmark = pytest.mark.slow
FIXTURES = Path(__file__).parent / "fixtures" / "viewer"


@pytest.fixture(scope="module")
def base_url():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(FIXTURES), host="127.0.0.1", port=port, log_level="error"))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    while not server.started:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    t.join(5)


def test_click_hub_opens_it_and_hubs_are_on_screen(base_url):
    with pw.sync_playwright() as p:
        try:
            browser = p.chromium.launch()
        except Exception as e:  # browser binary not installed
            pytest.skip(f"chromium unavailable: {e}")
        try:
            page = browser.new_page(viewport={"width": 1400, "height": 900})
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base_url + "/")
            page.wait_for_selector("#persona-chips [data-pid]")
            page.click("#persona-chips [data-pid] >> nth=0")
            page.wait_for_selector("#persona .card, #persona > *")
            page.click("[data-tab=graph]")
            page.wait_for_timeout(800)
            # coordinates of a hub in the page, relative to the viewport
            hub_xy = """() => { const g = window.__viewer.graph, r = document.querySelector('#canvas canvas').getBoundingClientRect();
              const n = g.graphData().nodes.find((m) => m.kind === 'hub' && m.label === 'contacts') || g.graphData().nodes.find((m) => m.kind === 'hub');
              const c = g.graph2ScreenCoords(n.x, n.y); return [c.x + r.left, c.y + r.top, r.left, r.top, r.right, r.bottom]; }"""
            x, y, left, top, right, bottom = page.evaluate(hub_xy)
            assert left < x < right and top < y < bottom, "hub is off screen on the first view of the Graph tab"
            before = page.evaluate("window.__viewer.graph.graphData().nodes.length")
            page.mouse.move(x, y)
            page.mouse.click(x, y)
            page.wait_for_timeout(1500)
            after = page.evaluate("window.__viewer.graph.graphData().nodes.length")
            assert after > before, f"single click did not open the hub ({before} -> {after})"
            assert not errors
            # a double click (two quick clicks) opens another hub and leaves it open
            page.click("#close-all")
            page.wait_for_timeout(1200)
            x, y, *_ = page.evaluate(hub_xy)
            n0 = page.evaluate("window.__viewer.graph.graphData().nodes.length")
            page.mouse.move(x, y)
            page.mouse.dblclick(x, y)
            page.wait_for_timeout(1500)
            n1 = page.evaluate("window.__viewer.graph.graphData().nodes.length")
            assert n1 > n0, f"double click left the hub closed ({n0} -> {n1})"
        finally:
            browser.close()
