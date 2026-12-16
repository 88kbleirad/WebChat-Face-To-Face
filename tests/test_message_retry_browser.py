"""Gửi tin khi mạng hỏng, trong trình duyệt thật (Chromium).

``tests/test_message_idempotency.py`` canh hợp đồng phía server. File này canh phần JS trong
``templates/chat.html`` mà test server không chạm tới:

- phản hồi HTTP hỏng/mất SAU KHI server đã ghi: nếu socket đã giao tin thì tin phải hiện ĐÚNG
  MỘT LẦN và **không** được báo lỗi sai;
- cùng tình huống đó nhưng không có socket: người dùng thấy bong bóng lỗi (giữ nguyên nội dung)
  và "Thử lại" gửi lại ĐÚNG mã thao tác -> vẫn chỉ MỘT tin trong DB;
- request không tới được server: "Thử lại" tạo đúng MỘT tin;
- hai lần gửi cố ý cùng nội dung vẫn là HAI tin.
"""

import re
import threading

import pytest
from conftest import be_friends, count_rows, make_user

import app as webapp

PASSWORD = "matkhau123"
VIEWPORT = {"width": 420, "height": 900}
SEND_RE = re.compile(r"/api/messages/\d+$")
POLL_RE = re.compile(r"/api/messages/\d+\?")
SOCKET_JS = "**/static/socket.io.min.js"


@pytest.fixture(scope="module")
def live_server():
    """App thật trên cổng trống; Origin phải khớp allowlist thì socket mới nối."""
    from werkzeug.serving import make_server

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
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    with sync_api.sync_playwright() as playwright:
        try:
            launched = playwright.chromium.launch()
        except sync_api.Error as exc:
            pytest.skip(f"không mở được Chromium cho Playwright: {exc}")
        try:
            yield launched
        finally:
            launched.close()


def _pair():
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    return an, binh


def _login(page, base: str, email: str) -> None:
    page.goto(f"{base}/login")
    page.fill("input[name=email]", email)
    page.fill("input[name=password]", PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/", wait_until="load")


def _open_chat(page, base: str, peer_id: int, with_socket: bool = True) -> None:
    """Mở cửa sổ chat; ``with_socket=False`` chặn script socket.io để chỉ còn vòng poll."""
    if not with_socket:
        page.route(
            SOCKET_JS,
            lambda route: route.fulfill(
                status=200, headers={"Content-Type": "application/javascript"}, body=""
            ),
        )
    _login(page, base, "a@example.com")
    page.goto(f"{base}/chat/{peer_id}")
    if with_socket:
        page.wait_for_function(
            "() => document.getElementById('messages').dataset.transport === 'websocket'",
            timeout=15000,
        )


def _send(page, text: str) -> None:
    page.fill("#chat-input", text)
    page.press("#chat-input", "Enter")


def _error_shown(page) -> bool:
    return page.evaluate(
        "() => { var e = document.getElementById('chat-error'); return !!e && !e.hidden; }"
    )


def test_socket_echo_recovers_broken_response_without_false_error(browser, live_server):
    """Server đã ghi, phản hồi HTTP hỏng, socket đã giao tin: một tin, MỘT bong bóng, không báo lỗi."""
    an, binh = _pair()
    context = browser.new_context(viewport=VIEWPORT)
    page = context.new_page()
    try:
        _open_chat(page, live_server, binh["id"])
        attempts = []

        def break_response(route):
            if route.request.method == "POST" and SEND_RE.search(route.request.url):
                attempts.append(route.request.post_data)
                route.fetch()  # request tới server và được COMMIT thật
                # Thân rỗng: client không parse được -> không biết là đã thành công.
                route.fulfill(
                    status=201, headers={"Content-Type": "application/json"}, body=""
                )
                return
            route.continue_()

        page.route(SEND_RE, break_response)
        _send(page, "tin bị hỏng phản hồi")
        page.wait_for_selector(".msg[data-id]", timeout=10000)
        page.wait_for_timeout(1200)

        assert len(attempts) == 1, attempts
        assert "client_op_id" in attempts[0]
        assert count_rows("messages") == 1
        assert page.locator(".msg[data-id]").count() == 1
        assert page.locator(".msg.failed").count() == 0
        assert not _error_shown(page), "báo lỗi sai dù tin đã hiện"
        assert "tin bị hỏng phản hồi" in page.inner_text(".msg[data-id]")
    finally:
        context.close()


def test_committed_but_unreadable_response_without_socket_keeps_draft(browser, live_server):
    """Không có socket + phản hồi hỏng: bong bóng lỗi giữ nội dung; "Thử lại" -> vẫn MỘT tin."""
    an, binh = _pair()
    context = browser.new_context(viewport=VIEWPORT)
    page = context.new_page()
    try:
        _open_chat(page, live_server, binh["id"], with_socket=False)

        broken = []
        seen: list[str] = []
        page.on(
            "request",
            lambda r: seen.append(f"{r.method} {r.url}") if "api/messages" in r.url else None,
        )
        page.on("console", lambda m: seen.append(f"console:{m.type}:{m.text}"))
        page.on("pageerror", lambda e: seen.append(f"pageerror:{e}"))

        def handler(route):
            url = route.request.url
            if route.request.method == "POST" and SEND_RE.search(url):
                broken.append(route.request.post_data)
                route.fetch()  # server đã COMMIT
                route.fulfill(
                    status=201, headers={"Content-Type": "application/json"}, body=""
                )
                return
            if route.request.method == "GET" and POLL_RE.search(url):
                route.abort()  # chặn vòng poll để trạng thái lỗi không tự "lành"
                return
            route.continue_()

        page.route(re.compile(r"/api/messages/\d+"), handler)
        _send(page, "tin đã ghi nhưng client không biết")

        try:
            page.wait_for_selector(".msg.failed", timeout=10000)
        except Exception as exc:  # noqa: BLE001 — kèm bằng chứng để chẩn đoán
            diagnostics = {
                "broken": broken,
                "typeof_io": page.evaluate("() => typeof io"),
                "input": page.input_value("#chat-input"),
                "bubbles": page.evaluate(
                    "() => document.getElementById('bubbles').innerHTML"
                ),
                "seen": seen,
            }
            raise AssertionError(f"không thấy bong bóng lỗi: {diagnostics}") from exc
        assert len(broken) == 1
        assert count_rows("messages") == 1, "server phải đã ghi"
        assert "tin đã ghi nhưng client không biết" in page.inner_text(".msg.failed")

        # Nội dung lấy lại được vào ô nhập (không mất chữ người dùng đã gõ).
        page.click(".msg.failed .text")
        assert page.input_value("#chat-input") == "tin đã ghi nhưng client không biết"

        # Gửi lại: cùng nội dung -> dùng lại đúng mã thao tác vừa khôi phục.
        # Bỏ chặn POST (để lần gửi lại tới được server) nhưng vẫn chặn vòng poll, nhờ đó
        # kết quả chỉ có thể đến từ chính lần gửi lại chứ không phải từ nhịp poll.
        page.unroute(re.compile(r"/api/messages/\d+"))
        page.route(POLL_RE, lambda route: route.abort())
        _send(page, "tin đã ghi nhưng client không biết")
        page.wait_for_selector(".msg[data-id]", timeout=10000)
        page.wait_for_timeout(800)

        assert count_rows("messages") == 1, "gửi lại đã tạo tin thứ hai"
        assert page.locator(".msg.failed").count() == 0
        assert page.locator(".msg[data-id]").count() == 1
    finally:
        context.close()


def test_request_never_reaches_server_then_retry_creates_one_message(browser, live_server):
    """Không có phản hồi nào (server không nhận được gì): "Thử lại" tạo đúng MỘT tin."""
    an, binh = _pair()
    context = browser.new_context(viewport=VIEWPORT)
    page = context.new_page()
    try:
        _open_chat(page, live_server, binh["id"], with_socket=False)

        def drop(route):
            url = route.request.url
            if route.request.method == "POST" and SEND_RE.search(url):
                route.abort()  # server KHÔNG nhận được gì
                return
            if route.request.method == "GET" and POLL_RE.search(url):
                route.abort()
                return
            route.continue_()

        page.route(re.compile(r"/api/messages/\d+"), drop)
        _send(page, "tin chưa lên server")
        page.wait_for_selector(".msg.failed", timeout=10000)
        assert count_rows("messages") == 0

        page.unroute(re.compile(r"/api/messages/\d+"))
        page.click(".msg.failed .act-retry")  # gửi lại, giữ nguyên mã thao tác

        page.wait_for_selector(".msg[data-id]", timeout=10000)
        page.wait_for_timeout(800)

        assert count_rows("messages") == 1
        assert page.locator(".msg.failed").count() == 0
        assert page.locator(".msg[data-id]").count() == 1
    finally:
        context.close()


def test_two_identical_sends_are_two_bubbles(browser, live_server):
    """Hai lần gửi cố ý cùng nội dung = hai tin (mỗi lần một mã thao tác mới)."""
    an, binh = _pair()
    context = browser.new_context(viewport=VIEWPORT)
    page = context.new_page()
    try:
        _open_chat(page, live_server, binh["id"])
        for _ in range(2):
            _send(page, "y hệt nhau")
            page.wait_for_timeout(900)

        assert count_rows("messages") == 2
        assert page.locator(".msg[data-id]").count() == 2
        ids = page.evaluate(
            "() => Array.from(document.querySelectorAll('.msg[data-id]'))"
            ".map(n => Number(n.dataset.id))"
        )
        assert len(set(ids)) == 2
        assert ids == sorted(ids)
    finally:
        context.close()