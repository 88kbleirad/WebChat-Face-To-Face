"""Test dashboard không tràn ngang ở màn hẹp — trình duyệt thật, 3 engine.

Lỗi được canh: bảng 5 cột "Kích thước các bảng" (và bảng 3 cột) có **min-content tự nhiên**
rộng hơn khung chứa trên màn hẹp; không thể "co" như chữ flex. Panel chứa bảng rộng 452,7 px
và ``.main`` (grid một cột ``auto``) giãn theo min-content ⇒ cả trang tràn ngang:
đo được 164/148/149 px (Chromium/Firefox/WebKit) ở 320 px, 94/93/94 px ở 375 px,
78–79 px ở 390 px; 360 px: 124/108/109 px.

Cách sửa được canh: bọc mỗi bảng trong ``.table-scroll { overflow-x: auto }`` để bảng **tự
cuộn trong khung của nó**, còn tài liệu (``body``) không tràn ngang.

Test chạy từng engine trong ``ENGINES`` ở 320/360/375/390 px; engine chưa cài thì **skip**.
Test đòi trang có bảng và có dòng dữ liệu, nên không thể pass rỗng.
"""

import threading

import pytest
from conftest import be_friends, make_admin, make_user
from werkzeug.serving import make_server

import app as webapp
import db

PASSWORD = "matkhau123"
WIDTHS = (320, 360, 375, 390)
ENGINES = ("chromium", "firefox", "webkit")

MEASURE = """
() => {
  const doc = document.scrollingElement;
  const tables = [...document.querySelectorAll('table')];
  return { overflow: doc.scrollWidth - doc.clientWidth,
           clientWidth: doc.clientWidth, scrollWidth: doc.scrollWidth,
           tables: tables.length,
           rows: tables.reduce((n, t) => n + t.querySelectorAll('tbody tr').length, 0),
           tableWidths: tables.map((t) => +t.getBoundingClientRect().width.toFixed(1)) };
}
"""


@pytest.fixture(scope="module")
def live_server():
    """App thật trên cổng trống để trình duyệt mở được (không dùng test_client)."""
    server = make_server("127.0.0.1", 0, webapp.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _engine_page(playwright, engine: str):
    """Mở engine ở khung lớn; engine chưa cài thì skip.

    Firefox headless không tạo nổi cửa sổ nhỏ hơn ~450 px (Playwright báo
    "Failed to resize window"), nên khung nhỏ đặt sau bằng ``set_viewport_size``.
    """
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    try:
        browser = getattr(playwright, engine).launch()
    except sync_api.Error as exc:
        pytest.skip(f"không mở được {engine} cho Playwright: {exc}")
    context = browser.new_context(viewport={"width": 1280, "height": 800}, has_touch=True)
    return browser, context.new_page()


@pytest.mark.parametrize("engine", ENGINES)
def test_dashboard_no_horizontal_overflow(engine, live_server):
    """Trang /dashboard (có bảng 5 cột) không tràn ngang ở 320/360/375/390 px."""
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    make_admin(an["id"])
    be_friends(an["id"], binh["id"])
    for index in range(3):
        db.send_message(an["id"], binh["id"], f"tin {index} cho dashboard")

    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    with sync_api.sync_playwright() as playwright:
        browser, page = _engine_page(playwright, engine)
        try:
            page.goto(f"{live_server}/login")
            page.fill("input[name=email]", "a@example.com")
            page.fill("input[name=password]", PASSWORD)
            page.click("button[type=submit]")
            page.wait_for_url(f"{live_server}/", wait_until="load")
            for width in WIDTHS:
                page.set_viewport_size({"width": width, "height": 720})
                page.goto(f"{live_server}/dashboard")
                page.wait_for_load_state("load")
                measured = page.evaluate(MEASURE)
                assert measured["tables"] >= 1 and measured["rows"] >= 1, (
                    f"{engine} ở {width} px: /dashboard không có bảng/dòng dữ liệu "
                    f"nên test không canh được lỗi: {measured}"
                )
                assert measured["overflow"] <= 0, (
                    f"{engine} ở {width} px: /dashboard tràn ngang "
                    f"{measured['overflow']} px (scrollWidth={measured['scrollWidth']}, "
                    f"clientWidth={measured['clientWidth']}, "
                    f"bảng rộng={measured['tableWidths']})"
                )
        finally:
            browser.close()