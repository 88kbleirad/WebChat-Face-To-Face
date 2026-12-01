"""Canh grid-4 trên mọi trang dùng nó, gồm viewport sát ngưỡng tràn cũ."""

import threading

import pytest
from conftest import be_friends, make_user
from werkzeug.serving import make_server

import app as webapp
import db

WIDTHS = (260, 270, 274, 280, 289, 290, 304, 305, 306, 320, 360, 375, 390)
ENGINES = ("chromium", "firefox", "webkit")
PATHS = ("/", "/friends", "/blocked")
MEASURE = """() => {
  const doc = document.scrollingElement;
  const grids = [...document.querySelectorAll('.grid-4')];
  return {overflow: doc.scrollWidth - doc.clientWidth,
          clientWidth: doc.clientWidth, scrollWidth: doc.scrollWidth,
          grids: grids.length,
          cards: grids.reduce((n, grid) => n + grid.querySelectorAll('.user-card').length, 0),
          tracks: grids.map(grid => getComputedStyle(grid).gridTemplateColumns)};
}"""


@pytest.fixture(scope="module")
def live_server():
    server = make_server("127.0.0.1", 0, webapp.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.mark.parametrize("path", PATHS)
@pytest.mark.parametrize("engine", ENGINES)
def test_grid4_no_horizontal_overflow(engine, path, live_server):
    an = make_user("a@example.com", "Nguyễn Văn A")
    friend = make_user("b@example.com", "Trần Thị B")
    blocked = make_user("c@example.com", "Người bị chặn")
    be_friends(an["id"], friend["id"])
    assert db.block_user(an["id"], blocked["id"])

    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    with sync_api.sync_playwright() as playwright:
        try:
            browser = getattr(playwright, engine).launch()
        except sync_api.Error as exc:
            pytest.skip(f"không mở được {engine} cho Playwright: {exc}")
        try:
            # Firefox cần mở khung lớn trước khi thu viewport xuống dưới ~450 px.
            context = browser.new_context(viewport={"width": 1280, "height": 800}, has_touch=True)
            page = context.new_page()
            page.goto(f"{live_server}/login")
            page.fill("input[name=email]", "a@example.com")
            page.fill("input[name=password]", "matkhau123")
            page.click("button[type=submit]")
            page.wait_for_url(f"{live_server}/", wait_until="load")
            measurements = {}
            for width in WIDTHS:
                page.set_viewport_size({"width": width, "height": 720})
                response = page.goto(f"{live_server}{path}")
                assert response.status == 200 and page.url == f"{live_server}{path}"
                measured = page.evaluate(MEASURE)
                assert measured["grids"] >= 1 and measured["cards"] >= 1, (
                    f"{engine} {path} ở {width} px: thiếu grid-4/thẻ dữ liệu: {measured}"
                )
                measurements[width] = measured
            overflow = {width: value for width, value in measurements.items() if value["overflow"] > 0}
            assert not overflow, f"{engine} {path}: grid-4 làm trang tràn ngang: {overflow}"
        finally:
            browser.close()
