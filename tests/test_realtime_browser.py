"""Test realtime đầu-cuối trong trình duyệt thật (Chromium qua Playwright).

`tests/test_realtime.py` kiểm hợp đồng phía server bằng ``SocketIOTestClient`` — nó **không**
kiểm được phần JS trong ``templates/chat.html``: trang thật có nối bằng transport ``websocket``
không, có **tắt vòng poll HTTP** sau khi nhận ``ready`` không, và tin của người kia có hiện lên
DOM mà không cần request ``/api/messages/`` nào không. Bộ kiểm tay ``ws_check.py`` làm việc đó
nhưng nằm ngoài repo; test này đưa đúng hai khẳng định quan trọng nhất vào CI.

Hai đường phải cùng đúng (quyết định của chủ dự án: poll là lưới an toàn):
1. socket khoẻ ⇒ 0 request poll trong cửa sổ gửi tin, tin tới ngay;
2. không tải được client Socket.IO ⇒ vòng poll 2 giây vẫn giao tin (trang không chết).

Máy nào thiếu Playwright/Chromium thì test tự bỏ qua (skip) như ``tests/test_chat_mobile_layout.py``.
"""

import re
import threading
import time

import pytest
from conftest import be_friends, make_user
from werkzeug.serving import make_server

import app as webapp

PASSWORD = "matkhau123"
VIEWPORT = {"width": 375, "height": 720}
POLL_MS = 2000  # templates/chat.html: POLL_MS
POLL_WINDOW_MS = POLL_MS + 700  # cửa sổ quan sát dài hơn một nhịp poll
SOCKET_TIMEOUT_MS = 15000
ARRIVAL_TIMEOUT_MS = 6000
# Badge: `static/app.js` làm mới lúc tải trang rồi mỗi 10 giây, nên mốc 5 giây phân biệt
# được "server đẩy qua socket" với "nhờ nhịp poll".
BADGE_DEADLINE_MS = 5000

# Chỉ đếm request POLL (``GET /api/messages/<peer>?after=...``), không đếm POST gửi tin
# hay POST /read — hai đường đó cố ý vẫn đi qua HTTP.
POLL_RE = re.compile(r"/api/messages/\d+\?")


def _is_poll(request) -> bool:
    return request.method == "GET" and bool(POLL_RE.search(request.url))


@pytest.fixture(scope="module")
def live_server():
    """App thật trên một cổng trống (``live_server`` ở test_chat_mobile_layout.py cũng vậy).

    Socket chỉ nối khi ``Origin`` nằm trong allowlist; app suy ra mặc định từ
    ``FLASK_HOST``/``FLASK_PORT`` (5000), không biết cổng ngẫu nhiên của fixture này — nên
    phải ghi thẳng origin vào config (đúng đường ``SOCKETIO_ALLOWED_ORIGINS`` mà test_realtime
    cũng dùng).
    """
    server = make_server("127.0.0.1", 0, webapp.app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    origin = f"http://127.0.0.1:{server.server_port}"
    previous = webapp.app.config.get("SOCKETIO_ALLOWED_ORIGINS")
    webapp.app.config["SOCKETIO_ALLOWED_ORIGINS"] = [origin]
    try:
        yield origin
    finally:
        if previous is None:
            webapp.app.config.pop("SOCKETIO_ALLOWED_ORIGINS", None)
        else:
            webapp.app.config["SOCKETIO_ALLOWED_ORIGINS"] = previous
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


@pytest.fixture()
def browser():
    """Chromium một lần cho mỗi test; thiếu Playwright/Chromium thì bỏ qua."""
    # pytest >= 9.1: importorskip mặc định chỉ bắt ModuleNotFoundError, còn Playwright
    # cài hỏng (ImportError) cũng phải là "bỏ qua" chứ không làm đỏ CI.
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    with sync_api.sync_playwright() as playwright:
        try:
            launched = playwright.chromium.launch()
        except sync_api.Error as exc:  # thiếu Chromium: bỏ qua, không làm đỏ bộ test
            pytest.skip(f"không mở được Chromium cho Playwright: {exc}")
        try:
            yield launched
        finally:
            launched.close()


@pytest.fixture()
def two_contexts(browser):
    """Hai context riêng = hai trình duyệt độc lập (cookie phiên khác nhau)."""
    context_a = browser.new_context(viewport=VIEWPORT)
    context_b = browser.new_context(viewport=VIEWPORT)
    try:
        yield context_a, context_b
    finally:
        context_a.close()
        context_b.close()


def _login(page, base: str, email: str) -> None:
    page.goto(f"{base}/login")
    page.fill("input[name=email]", email)
    page.fill("input[name=password]", PASSWORD)
    page.click("button[type=submit]")
    # WebKit không đợi điều hướng sau POST /login (load state thoả mãn ngay trên trang cũ):
    # chờ đúng URL sau đăng nhập, nếu không lệnh goto kế tiếp bị 302 về /login.
    page.wait_for_url(f"{base}/", wait_until="load")


def _transport(page) -> str:
    return page.evaluate("() => document.getElementById('messages').dataset.transport || ''")


def _open_chat(page, base: str, email: str, peer_id: int) -> None:
    _login(page, base, email)
    page.goto(f"{base}/chat/{peer_id}")
    page.wait_for_load_state("load")


def _has_message(page, text: str) -> bool:
    return page.evaluate(
        """(t) => [...document.querySelectorAll('#bubbles .text')]
             .some(n => n.textContent.trim() === t)""",
        text,
    )


def _wait_ready(page, polls: list) -> None:
    """Chờ tới khi server đã cho vào room: transport đã là ``websocket`` và poll im một nhịp.

    ``ready`` là mốc duy nhất an toàn để tắt poll (xem chat.html), và nó không lộ ra ngoài
    closure — nên nhận biết bằng hệ quả: hết request poll.
    """
    page.wait_for_function(
        "() => (document.getElementById('messages').dataset.transport || '') !== ''",
        timeout=SOCKET_TIMEOUT_MS,
    )
    deadline = time.monotonic() + SOCKET_TIMEOUT_MS / 1000
    while time.monotonic() < deadline:
        mark = len(polls)
        page.wait_for_timeout(POLL_WINDOW_MS)
        if len(polls) == mark:
            return
    raise AssertionError(
        f"vòng poll HTTP không tắt sau {SOCKET_TIMEOUT_MS / 1000:.0f}s "
        f"(transport={_transport(page)!r}, {len(polls)} request poll)"
    )


def _two_friends():
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    return an, binh


def test_browser_socket_replaces_polling_and_delivers_instantly(two_contexts, live_server):
    """Trình duyệt thật: WS thay vòng poll, và tin tới B **không kèm request poll nào**."""
    an, binh = _two_friends()
    context_a, context_b = two_contexts
    page_a = context_a.new_page()
    page_b = context_b.new_page()
    polls_a: list = []
    polls_b: list = []
    page_a.on("request", lambda r: polls_a.append(r.url) if _is_poll(r) else None)
    page_b.on("request", lambda r: polls_b.append(r.url) if _is_poll(r) else None)

    _open_chat(page_a, live_server, "a@example.com", binh["id"])
    _open_chat(page_b, live_server, "b@example.com", an["id"])
    _wait_ready(page_a, polls_a)
    _wait_ready(page_b, polls_b)

    assert _transport(page_a) == "websocket", f"A không nối bằng websocket: {polls_a}"
    assert _transport(page_b) == "websocket", f"B không nối bằng websocket: {polls_b}"

    body = f"tin realtime {time.time_ns()}"
    mark_a, mark_b = len(polls_a), len(polls_b)
    started = time.monotonic()
    page_a.fill("#chat-input", body)
    page_a.click("#send-btn")

    page_b.wait_for_function(
        "(t) => [...document.querySelectorAll('#bubbles .text')]"
        ".some(n => n.textContent.trim() === t)",
        arg=body,
        timeout=ARRIVAL_TIMEOUT_MS,
    )
    elapsed = time.monotonic() - started

    assert len(polls_b) == mark_b, (
        f"B nhận tin nhưng đã poll HTTP {len(polls_b) - mark_b} lần — "
        f"socket không phải đường giao tin ({elapsed:.2f}s)"
    )
    assert len(polls_a) == mark_a, "A poll HTTP sau khi socket đã vào room"
    # Tab người gửi vẽ tin từ phản hồi HTTP của chính mình (cùng bong bóng, không nhân đôi)
    assert _has_message(page_a, body), "A không thấy tin mình vừa gửi"
    assert page_a.locator(f'#bubbles .text:text-is("{body}")').count() == 1, (
        "tin của A bị vẽ hai lần (echo qua socket + phản hồi HTTP)"
    )


def test_browser_falls_back_to_polling_when_socket_client_is_missing(browser, live_server):
    """Chặn ``socket.io.min.js`` (không có ``io``) ⇒ vòng poll cứu trang, tin vẫn tới."""
    an, binh = _two_friends()
    context_a = browser.new_context(viewport=VIEWPORT)
    context_b = browser.new_context(viewport=VIEWPORT)
    try:
        # Không có client Socket.IO: chat.html rơi vào nhánh ``typeof io !== "function"``.
        context_b.route("**/socket.io.min.js", lambda route: route.abort())
        page_a = context_a.new_page()
        page_b = context_b.new_page()
        polls_a: list = []
        polls_b: list = []
        page_a.on("request", lambda r: polls_a.append(r.url) if _is_poll(r) else None)
        page_b.on("request", lambda r: polls_b.append(r.url) if _is_poll(r) else None)

        _open_chat(page_a, live_server, "a@example.com", binh["id"])
        _open_chat(page_b, live_server, "b@example.com", an["id"])
        _wait_ready(page_a, polls_a)

        assert _transport(page_b) == "", "không có client Socket.IO mà vẫn báo transport"

        body = f"tin dự phòng {time.time_ns()}"
        page_a.fill("#chat-input", body)
        page_a.click("#send-btn")

        page_b.wait_for_function(
            "(t) => [...document.querySelectorAll('#bubbles .text')]"
            ".some(n => n.textContent.trim() === t)",
            arg=body,
            timeout=ARRIVAL_TIMEOUT_MS,
        )
        assert polls_b, "B nhận tin mà không có request poll nào — không phải đường dự phòng"
    finally:
        context_a.close()
        context_b.close()


def test_badge_updates_instantly_on_a_page_without_a_chat_socket(two_contexts, live_server):
    """A ở trang Bạn bè (không có socket hội thoại): badge hiện **ngay** khi B gửi tin.

    Chỉ việc đẩy qua socket mới thoả được mốc này: ``static/app.js`` làm mới badge lúc tải
    trang rồi mỗi 10 giây, nên nếu server không đẩy ``badge`` thì tới giây thứ 5 badge vẫn ẩn.
    """
    an, binh = _two_friends()
    context_a, context_b = two_contexts
    page_a = context_a.new_page()
    page_b = context_b.new_page()

    _login(page_a, live_server, "a@example.com")
    page_a.goto(f"{live_server}/friends")
    page_a.wait_for_load_state("load")
    assert page_a.evaluate("() => document.getElementById('unread-badge').hidden") is True

    _open_chat(page_b, live_server, "b@example.com", an["id"])
    page_b.fill("#chat-input", f"tin badge {time.time_ns()}")
    page_b.click("#send-btn")

    page_a.wait_for_function(
        """() => {
             var b = document.getElementById('unread-badge');
             return !!b && !b.hidden && b.textContent === '1';
           }""",
        timeout=BADGE_DEADLINE_MS,
    )


def test_badge_on_the_chat_page_updates_for_a_message_from_another_friend(browser, live_server):
    """Đang chat với B, tin từ **người khác** (C) vẫn làm huy hiệu trên trang chat đổi ngay.

    Đây là ca mà cách sửa rẻ ("refresh khi có sự kiện của hội thoại đang mở") không làm được:
    A không ở trong room của C, nên chỉ đường đẩy theo **người** mới tới được. Trang chat nhận
    `badge` trên chính socket của nó (base.html bỏ qua vì đã có socket riêng).
    """
    an, binh = _two_friends()
    chi = make_user("c@example.com", "Lê Thị C")
    be_friends(an["id"], chi["id"])
    context_a = browser.new_context(viewport=VIEWPORT)
    context_c = browser.new_context(viewport=VIEWPORT)
    try:
        page_a = context_a.new_page()
        page_c = context_c.new_page()
        _open_chat(page_a, live_server, "a@example.com", binh["id"])
        _open_chat(page_c, live_server, "c@example.com", an["id"])
        assert page_a.evaluate("() => document.getElementById('unread-badge').hidden") is True

        page_c.fill("#chat-input", f"tin từ C {time.time_ns()}")
        page_c.click("#send-btn")

        page_a.wait_for_function(
            """() => {
                 var b = document.getElementById('unread-badge');
                 return !!b && !b.hidden && b.textContent === '1';
               }""",
            timeout=BADGE_DEADLINE_MS,
        )
    finally:
        context_a.close()
        context_c.close()
