"""Test bố cục màn hình điện thoại (375 px) cho thanh "Đã ghim" — chạy Chromium thật.

Lỗi được canh: một tin ghim dài (``.pinned-jump`` có ``white-space: nowrap`` và
``max-width: 22rem``) kéo ô lưới của ``section.panel.chat`` rộng ra, làm trang tràn
ngang và đẩy nút "Gửi" ra khỏi mép phải màn 375 px.

``test_client`` của Flask không dựng layout nên không bắt được lỗi này; test ở đây mở
trình duyệt thật rồi đo hình học. Máy nào thiếu Playwright, cài Playwright hỏng hoặc
thiếu Chromium thì test tự bỏ qua (skip) chứ không báo lỗi, để bộ test vẫn chạy được ở
môi trường khác (ví dụ runner CI chỉ cài requirements.txt).
"""

import threading

import pytest
from conftest import be_friends, make_user
from werkzeug.serving import make_server

import app as webapp
import db

PASSWORD = "matkhau123"
VIEWPORT = {"width": 375, "height": 720}
LONG_BODY = ("Dòng tin rất dài để kiểm tra thanh ghim trên màn hẹp: hôm nay trời đẹp, "
             "mình đi học tiếng Anh ở thư viện rồi về nhà ôn lại từ vựng buổi sáng, "
             "bạn có muốn cùng luyện nói hai mươi phút mỗi tối không?")

# Đo hình học của trang chat: tràn ngang, nút Gửi, và bề rộng từng mục ghim.
MEASURE = """
() => {
  const doc = document.scrollingElement;
  const btn = document.querySelector('#send-btn');
  const chips = [...document.querySelectorAll('#pinned-list .pinned-jump')];
  const actions = [...document.querySelectorAll('.msg-actions button')];
  const rect = (el) => { const b = el.getBoundingClientRect();
    return {left: +b.left.toFixed(1), right: +b.right.toFixed(1), width: +b.width.toFixed(1)}; };
  return {
    overflowX: doc.scrollWidth - doc.clientWidth,
    scrollWidth: doc.scrollWidth,
    clientWidth: doc.clientWidth,
    viewportWidth: window.innerWidth,
    chipCount: chips.length,
    chipWidths: chips.map(c => rect(c).width),
    actionSizes: actions.map(b => ({width: +b.getBoundingClientRect().width.toFixed(1),
                                    height: +b.getBoundingClientRect().height.toFixed(1)})),
    send: btn ? rect(btn) : null,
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


@pytest.fixture()
def mobile_page():
    """Trang Chromium mới với khung nhìn 375x720 (điện thoại nhỏ)."""
    # pytest >= 9.1 chỉ bỏ qua khi module *thiếu* (ModuleNotFoundError). Cài Playwright
    # hỏng (ImportError lúc import) cũng là "không có trình duyệt", phải bỏ qua chứ
    # không làm đỏ CI — nên khai rõ exc_type.
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except sync_api.Error as exc:  # thiếu Chromium: bỏ qua, không làm đỏ bộ test
            pytest.skip(f"không mở được Chromium cho Playwright: {exc}")
        try:
            yield browser.new_context(viewport=VIEWPORT, has_touch=True).new_page()
        finally:
            browser.close()


def _login(page, base: str, email: str) -> None:
    page.goto(f"{base}/login")
    page.fill("input[name=email]", email)
    page.fill("input[name=password]", PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_load_state("load")


def _open_chat(page, base: str, email: str, peer_id: int):
    _login(page, base, email)
    page.goto(f"{base}/chat/{peer_id}")
    page.wait_for_load_state("load")
    return page.evaluate(MEASURE)


def _two_friends():
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    return an, binh


def test_pinned_long_message_keeps_send_button_inside_375px_screen(mobile_page, live_server):
    """Ghim một tin dài: trang không được tràn ngang và nút Gửi phải nằm trọn trong màn."""
    an, binh = _two_friends()
    short_id = db.send_message(an["id"], binh["id"], "tin ngắn")
    long_id = db.send_message(an["id"], binh["id"], LONG_BODY)
    assert db.set_pinned(an["id"], binh["id"], short_id, True)
    assert db.set_pinned(an["id"], binh["id"], long_id, True)

    measured = _open_chat(mobile_page, live_server, "a@example.com", binh["id"])

    assert measured["chipCount"] == 2, measured
    assert measured["overflowX"] <= 0, (
        f"trang tràn ngang {measured['overflowX']} px ở màn {measured['viewportWidth']} px "
        f"(scrollWidth={measured['scrollWidth']}, clientWidth={measured['clientWidth']})"
    )
    assert measured["send"]["right"] <= measured["viewportWidth"] + 0.5, (
        f"nút Gửi vượt mép phải: right={measured['send']['right']} > {measured['viewportWidth']}"
    )


def test_short_pinned_chip_keeps_its_natural_width_at_375px(mobile_page, live_server):
    """Tin ghim ngắn phải giữ nguyên bề rộng tự nhiên (không bị kéo giãn hết dòng)."""
    an, binh = _two_friends()
    short_id = db.send_message(an["id"], binh["id"], "tin ngắn")
    assert db.set_pinned(an["id"], binh["id"], short_id, True)

    measured = _open_chat(mobile_page, live_server, "a@example.com", binh["id"])

    assert measured["chipCount"] == 1, measured
    assert measured["overflowX"] <= 0, measured
    assert measured["chipWidths"][0] < 150, (
        f"mục ghim ngắn bị kéo rộng thành {measured['chipWidths'][0]} px"
    )


def test_message_action_buttons_are_at_least_24px_tall_at_375px(mobile_page, live_server):
    """Nút trong bong bóng tin (Trả lời/Cảm xúc/Ghim...) cao ≥ 24 px — đủ để chạm.

    Trên màn cảm ứng các nút này **luôn hiện** (`@media (hover: none)`), nên chiều cao là
    kích thước điểm chạm thật; trước đây chúng chỉ cao 18 px (đo trong báo cáo audit).
    Đo trên bong bóng của **người kia** (B xem tin A gửi) — đúng như phép đo audit; bong bóng
    của chính mình trong môi trường này có hộp dòng chữ cao hơn nên không dùng để canh.
    """
    an, binh = _two_friends()
    db.send_message(an["id"], binh["id"], "tin để đo nút trong bong bóng")

    measured = _open_chat(mobile_page, live_server, "b@example.com", an["id"])

    assert measured["actionSizes"], measured
    too_small = [size for size in measured["actionSizes"] if size["height"] < 24]
    assert not too_small, f"nút trong bong bóng thấp hơn 24 px: {too_small}"
    assert measured["overflowX"] <= 0, measured
