"""Test bố cục "khung nhìn" của trang chat + thanh trên (topbar) — chạy trình duyệt thật.

Canh hai lỗi đo được trong audit responsive 2026-12-02 (Chromium, DPR 1, `main` = 13a86d8):

1. **Ô nhập chat nằm dưới khung nhìn**: ở 375x667 `.composer` có `y = 964,5` (khung cao 667),
   ở 320x568 `y = 963,4` (khung cao 568) — người dùng phải cuộn trang mới gõ được. Nguyên nhân:
   `.chat-head` cao 163,8 px + `.messages { max-height: 58vh }` (387 px) + thanh "Đã ghim" nên
   cả `section.panel.chat` cao hơn màn hình. CSS sửa: `.composer { position: sticky; bottom: 0 }`.
2. **Tràn ngang ở 768x1024**: `div.topbar-right` rộng 792,2 px (mốc 753) vì `span.me-name` dài
   120 ký tự (mức tối đa của `db.MAX_NAME_LEN`) không co lại — cả trang tràn 57 px. CSS sửa:
   `.me { min-width: 0 }` + `.me-name { max-width: 22rem; overflow: hidden; text-overflow: ellipsis }`.

``test_client`` của Flask không dựng layout nên phải mở trình duyệt thật. Máy nào thiếu
Playwright/engine thì test tự bỏ qua (skip) chứ không làm đỏ bộ test. CI cài cả ba engine
(``playwright install --with-deps chromium firefox webkit``) nên ba tham số đều chạy thật.
"""

import threading

import pytest
from conftest import be_friends, make_user
from werkzeug.serving import make_server

import app as webapp
import db

PASSWORD = "matkhau123"
# Đúng db.MAX_NAME_LEN ký tự — tên dài nhất mà người dùng thật có thể khai (lỗi audit 2026-12-02
# đo với tên 120 ký tự: `a.me` rộng 708,2 px, `div.topbar-right` 792,2 px ⇒ trang tràn 57 px ở 768).
LONG_NAME = "Nguyễn Văn A — tên rất dài để thử bố cục thanh trên " + "X" * (
    db.MAX_NAME_LEN - len("Nguyễn Văn A — tên rất dài để thử bố cục thanh trên ")
)

# Đo hình học: ô nhập, danh sách tin, thanh trên, tràn ngang.
MEASURE = """
() => {
  const doc = document.scrollingElement;
  const rect = (el) => { const b = el.getBoundingClientRect();
    return { top: +b.top.toFixed(1), bottom: +b.bottom.toFixed(1), left: +b.left.toFixed(1),
             right: +b.right.toFixed(1), width: +b.width.toFixed(1), height: +b.height.toFixed(1) }; };
  const composer = document.querySelector('.composer');
  const input = document.querySelector('#chat-input');
  const messages = document.querySelector('#messages');
  const name = document.querySelector('.me-name');
  const topbarRight = document.querySelector('.topbar-right');
  return {
    overflowX: doc.scrollWidth - doc.clientWidth,
    scrollWidth: doc.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
    viewportWidth: window.innerWidth,
    viewportHeight: window.innerHeight,
    composer: composer ? rect(composer) : null,
    input: input ? rect(input) : null,
    messages: messages ? { rect: rect(messages), scrollable: messages.scrollHeight - messages.clientHeight > 4,
                           clientHeight: messages.clientHeight } : null,
    topbarRight: topbarRight ? rect(topbarRight) : null,
    name: name ? rect(name) : null,
  };
}
"""


@pytest.fixture(scope="module")
def live_server():
    """Chạy app thật trên một cổng trống để trình duyệt mở được (không dùng test_client)."""
    server = make_server("127.0.0.1", 0, webapp.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def _login(page, base: str, email: str) -> None:
    page.goto(f"{base}/login")
    page.fill("input[name=email]", email)
    page.fill("input[name=password]", PASSWORD)
    page.click("button[type=submit]")
    # WebKit không đợi điều hướng sau POST /login: `wait_for_load_state("load")` thoả mãn ngay
    # trên trang đăng nhập cũ, rồi lệnh goto kế tiếp bị 302 về /login và test đo nhầm trang
    # (đã gặp trên CI: POST /login 302 → GET /chat/2 302 → GET /login 200, composer = None).
    page.wait_for_url(f"{base}/", wait_until="load")


def _two_friends(name_a: str = "Nguyễn Văn A"):
    an = make_user("a@example.com", name_a)
    binh = make_user("b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    return an, binh


# --- engine -------------------------------------------------------------------
# `min-width: auto` của mục flex và cách engine tính bề rộng nội dung khác nhau, nên đo trên
# cả ba engine có mặt; thiếu engine nào thì tham số đó bỏ qua (CI cài đủ ba).
ENGINES = ("chromium", "firefox", "webkit")


def _engine_page(playwright, engine: str):
    """Mở engine với cửa sổ lớn trước, engine chưa cài thì skip test đó.

    Firefox headless không tạo nổi cửa sổ nhỏ hơn ~450 px ("Failed to resize window"), nên
    khung nhỏ phải đặt sau bằng ``page.set_viewport_size``.
    """
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    try:
        browser = getattr(playwright, engine).launch()
    except sync_api.Error as exc:  # engine chưa cài trên máy này
        pytest.skip(f"không mở được {engine} cho Playwright: {exc}")
    context = browser.new_context(viewport={"width": 1280, "height": 800}, has_touch=True)
    return browser, context.new_page()


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("size", [(320, 568), (375, 667)])
def test_composer_stays_inside_viewport_on_small_screens(engine, size, live_server):
    """Ở 320x568 và 375x667: ô nhập chat phải nằm trọn trong khung nhìn ngay khi mở trang."""
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    width, height = size
    an, binh = _two_friends()
    for index in range(30):  # đủ tin để danh sách có thanh cuộn riêng
        db.send_message(an["id"], binh["id"], f"tin {index + 1:02d} để đo bố cục khung nhìn")
    long_id = db.send_message(an["id"], binh["id"], "Y" * 300)
    assert db.set_pinned(an["id"], binh["id"], long_id, True)  # thanh ghim cao nhất có thể

    with sync_api.sync_playwright() as playwright:
        browser, page = _engine_page(playwright, engine)
        try:
            _login(page, live_server, "a@example.com")
            page.goto(f"{live_server}/chat/{binh['id']}")
            page.wait_for_load_state("load")
            page.set_viewport_size({"width": width, "height": height})
            measured = page.evaluate(MEASURE)

            assert measured["composer"] is not None, measured
            assert measured["overflowX"] <= 0, (
                f"{engine} ở {width}x{height}: trang tràn ngang {measured['overflowX']} px "
                f"(scrollWidth={measured['scrollWidth']}, clientWidth={measured['clientWidth']})"
            )
            composer = measured["composer"]
            assert composer["bottom"] <= measured["viewportHeight"] + 0.5, (
                f"{engine} ở {width}x{height}: ô nhập chat nằm dưới khung nhìn "
                f"(bottom={composer['bottom']} > viewportHeight={measured['viewportHeight']})"
            )
            assert composer["top"] >= -0.5, f"{engine}: ô nhập bị cắt ở mép trên {composer}"
            assert measured["input"]["bottom"] <= measured["viewportHeight"] + 0.5, (
                f"{engine}: ô soạn tin không nằm trong khung nhìn: {measured['input']}"
            )
            assert measured["messages"]["scrollable"], (
                f"{engine}: danh sách tin không còn cuộn độc lập: {measured['messages']}"
            )
        finally:
            browser.close()


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("size", [(768, 1024), (1024, 768)])
def test_topbar_does_not_overflow_with_a_very_long_name(engine, size, live_server):
    """Tên người dùng 120 ký tự không được đẩy thanh trên (và cả trang) tràn ngang."""
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    width, height = size
    an, binh = _two_friends(name_a=LONG_NAME)

    with sync_api.sync_playwright() as playwright:
        browser, page = _engine_page(playwright, engine)
        try:
            _login(page, live_server, "a@example.com")
            page.goto(f"{live_server}/")  # trang chủ: thanh trên có đủ mục điều hướng
            page.wait_for_load_state("load")
            page.set_viewport_size({"width": width, "height": height})
            measured = page.evaluate(MEASURE)

            assert measured["overflowX"] <= 0, (
                f"{engine} ở {width}x{height}: trang tràn ngang {measured['overflowX']} px "
                f"(scrollWidth={measured['scrollWidth']}, clientWidth={measured['clientWidth']})"
            )
            topbar_right = measured["topbarRight"]
            assert topbar_right is not None, measured
            assert topbar_right["right"] <= measured["clientWidth"] + 0.5, (
                f"{engine} ở {width}x{height}: cụm bên phải thanh trên vượt mép "
                f"(right={topbar_right['right']} > clientWidth={measured['clientWidth']})"
            )
            name = measured["name"]
            if name is not None:  # tên có thể bị ẩn ở màn hẹp — khi hiện thì không được tràn
                assert name["right"] <= measured["clientWidth"] + 0.5, (
                    f"{engine} ở {width}x{height}: tên người dùng vượt mép phải {name}"
                )
        finally:
            browser.close()
