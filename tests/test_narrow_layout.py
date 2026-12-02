"""Test bố cục màn hẹp cho các hàng flex có con "cứng" — chạy trình duyệt thật.

Đợt rà soát `display: flex|inline-flex` trong `static/style.css` (36 rule) tìm hai chỗ
lặp lại cơ chế của lỗi `.composer` (PR #29): mục flex mặc định `min-width: auto` nên
không co nhỏ hơn kích thước nội dung nhỏ nhất của nó.

1. ``.search-form`` (trang ``/search``): ``<input>`` có bề rộng nội tại suy từ ``size``
   (mặc định 20 ký tự, ~177 px ở Chromium), nên cả form rộng cứng ~318,8 px ⇒ panel rộng
   352,8 px ⇒ trang tràn ngang 49 px ở 320 px, 9 px ở 360 px — **cả ba engine**.
2. ``.msg-actions`` (bong bóng tin của chính mình, 5 nút Trả lời/Cảm xúc/Ghim/Sửa/Xoá):
   hàng flex không xuống dòng, nút "Xoá" thò ra ngoài bong bóng ~25,6 px (Chromium),
   ~19,1 px (Firefox), ~19,2 px (WebKit) ở 320 px.

Test chạy cho từng engine trong ``ENGINES``; engine chưa cài thì **skip** (CI cài cả ba,
xem ``.github/workflows/tests.yml``).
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

# Tràn ngang của tài liệu + hình học hàng nút trong bong bóng.
MEASURE = """
() => {
  const doc = document.scrollingElement;
  const box = (el) => { const b = el.getBoundingClientRect();
    return {l: +b.left.toFixed(1), r: +b.right.toFixed(1), w: +b.width.toFixed(1)}; };
  const actions = [...document.querySelectorAll('#messages .msg-actions')].map((el) => {
    const bubble = el.closest('.msg');
    return { actions: box(el), bubble: bubble ? box(bubble) : null,
             buttons: [...el.querySelectorAll('button')]
               .map((b) => ({ text: (b.textContent || '').trim(), ...box(b) })) };
  });
  const messages = document.querySelector('#messages');
  return { clientWidth: doc.clientWidth, scrollWidth: doc.scrollWidth,
           overflow: doc.scrollWidth - doc.clientWidth,
           messages: messages ? { clientW: messages.clientWidth,
                                  scrollW: messages.scrollWidth } : null,
           actions };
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
    """Mở engine với khung lớn; engine chưa cài thì skip test đó.

    Firefox headless không tạo nổi cửa sổ nhỏ hơn ~450 px (Playwright báo
    "Failed to resize window"), nên khung nhỏ được đặt sau bằng ``set_viewport_size``.
    """
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    try:
        browser = getattr(playwright, engine).launch()
    except sync_api.Error as exc:
        pytest.skip(f"không mở được {engine} cho Playwright: {exc}")
    context = browser.new_context(viewport={"width": 1280, "height": 800}, has_touch=True)
    return browser, context.new_page()


def _open(page, base: str, path: str, width: int) -> None:
    page.set_viewport_size({"width": width, "height": 720})
    page.goto(f"{base}{path}")
    page.wait_for_load_state("load")


def _login(page, base: str, email: str) -> None:
    page.goto(f"{base}/login")
    page.fill("input[name=email]", email)
    page.fill("input[name=password]", PASSWORD)
    page.click("button[type=submit]")
    # WebKit không đợi điều hướng sau POST /login (load state thoả mãn ngay trên trang cũ):
    # chờ đúng URL sau đăng nhập, nếu không lệnh goto kế tiếp bị 302 về /login.
    page.wait_for_url(f"{base}/", wait_until="load")


def _two_friends():
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    return an, binh


@pytest.mark.parametrize("engine", ENGINES)
def test_search_form_does_not_widen_the_page_on_narrow_screen(engine, live_server):
    """`/search?q=...` không tràn ngang ở 320/360 px (ô nhập phải co được)."""
    _two_friends()
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    with sync_api.sync_playwright() as playwright:
        browser, page = _engine_page(playwright, engine)
        try:
            _login(page, live_server, "a@example.com")
            for width in WIDTHS:
                _open(page, live_server, "/search?q=tin", width)
                measured = page.evaluate(MEASURE)
                assert measured["overflow"] <= 0, (
                    f"{engine} ở {width} px: /search tràn ngang {measured['overflow']} px "
                    f"(scrollWidth={measured['scrollWidth']}, "
                    f"clientWidth={measured['clientWidth']})"
                )
        finally:
            browser.close()


@pytest.mark.parametrize("engine", ENGINES)
def test_message_action_buttons_stay_inside_their_bubble(engine, live_server):
    """Hàng 5 nút (Trả lời/Cảm xúc/Ghim/Sửa/Xoá) phải nằm trong bong bóng ở 320 px."""
    an, binh = _two_friends()
    db.send_message(an["id"], binh["id"], "tin ngắn để hàng nút không có chỗ co")
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    with sync_api.sync_playwright() as playwright:
        browser, page = _engine_page(playwright, engine)
        try:
            _login(page, live_server, "a@example.com")
            for width in WIDTHS:
                _open(page, live_server, f"/chat/{binh['id']}", width)
                measured = page.evaluate(MEASURE)
                assert measured["actions"], f"{engine} ở {width} px: không thấy .msg-actions"
                for row in measured["actions"]:
                    assert row["bubble"] is not None
                    outside = [b for b in row["buttons"]
                               if b["r"] > row["bubble"]["r"] + 0.5]
                    assert not outside, (
                        f"{engine} ở {width} px: nút thò ra ngoài bong bóng "
                        f"(bong bóng right={row['bubble']['r']}): {outside}"
                    )
                assert measured["messages"]["scrollW"] <= measured["messages"]["clientW"] + 1, (
                    f"{engine} ở {width} px: #messages phải cuộn ngang "
                    f"({measured['messages']})"
                )
        finally:
            browser.close()