"""Test trang chủ không tràn ngang ở màn hẹp — trình duyệt thật, 3 engine.

Lỗi được canh: ``static/style.css`` có
``.grid-3 { grid-template-columns: repeat(auto-fill, minmax(280px, 1fr)) }``.
Cột có bề rộng nhỏ nhất cố định **280 px**; ở màn 320 px, phần nội dung của panel chỉ
còn ~273–288 px (trừ thanh cuộn và padding) nên track 280 px lớn hơn khung ⇒ panel
rộng 314 px ⇒ ``.main`` (grid một cột ``auto``) giãn theo min-content ⇒ **cả trang**
tràn ngang: đo được **25 px** (Chromium) và **10 px** (Firefox, WebKit) ở 320 px;
360/375/390 px không tràn. Cùng track đó cũng dùng ở ``/search`` (kết quả tìm kiếm).

Test chạy từng engine trong ``ENGINES`` ở 320/360/375/390 px; engine chưa cài thì
**skip** chứ không làm đỏ CI.
"""

import threading

import pytest
from conftest import be_friends, make_user
from werkzeug.serving import make_server

import app as webapp
import db

PASSWORD = "matkhau123"
WIDTHS = (320, 360, 375, 390)
ENGINES = ("chromium", "firefox", "webkit")

MEASURE = """
() => {
  const doc = document.scrollingElement;
  const cards = document.querySelectorAll('.grid-3 .user-card');
  return { overflow: doc.scrollWidth - doc.clientWidth,
           clientWidth: doc.clientWidth, scrollWidth: doc.scrollWidth,
           suggestionCards: cards.length,
           suggestionWidths: [...cards].map(
             (el) => +el.getBoundingClientRect().width.toFixed(1)) };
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
def test_homepage_no_horizontal_overflow(engine, live_server):
    """Trang chủ (có gợi ý trong ``.grid-3``) không tràn ngang ở 320/360/375/390 px."""
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    for index in range(2, 6):  # thêm người lạ để trang chủ có thẻ gợi ý (.grid-3)
        make_user(f"suggest{index}@example.com", f"Người Gợi Ý {index}")
    be_friends(an["id"], binh["id"])
    db.send_message(an["id"], binh["id"], "tin để có dữ liệu")

    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    with sync_api.sync_playwright() as playwright:
        browser, page = _engine_page(playwright, engine)
        try:
            page.goto(f"{live_server}/login")
            page.fill("input[name=email]", "a@example.com")
            page.fill("input[name=password]", PASSWORD)
            page.click("button[type=submit]")
            # WebKit không đợi điều hướng sau POST /login (load state thoả mãn ngay trên trang
            # cũ): chờ đúng URL, nếu không lệnh goto kế tiếp bị 302 về /login.
            page.wait_for_url(f"{live_server}/", wait_until="load")
            for width in WIDTHS:
                page.set_viewport_size({"width": width, "height": 720})
                page.goto(f"{live_server}/")
                page.wait_for_load_state("load")
                measured = page.evaluate(MEASURE)
                assert measured["suggestionCards"] >= 1, (
                    f"{engine} ở {width} px: trang chủ không có thẻ gợi ý "
                    f"(.grid-3) nên test không canh được lỗi — kiểm dữ liệu seed"
                )
                assert measured["overflow"] <= 0, (
                    f"{engine} ở {width} px: trang chủ tràn ngang "
                    f"{measured['overflow']} px (scrollWidth={measured['scrollWidth']}, "
                    f"clientWidth={measured['clientWidth']}, "
                    f"thẻ gợi ý rộng={measured['suggestionWidths']})"
                )
        finally:
            browser.close()