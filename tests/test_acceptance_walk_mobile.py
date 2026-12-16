"""Đi hết bốn mục acceptance trên "điện thoại" 412×915 bằng Chromium thật (Playwright).

Bốn mục này là phần còn lại của đợt kiểm thử bằng Android-x86 + Chrome 75: trong lab TCG, mỗi
lần mở Chrome thì ``system_server`` bị watchdog giết rồi máy ảo reset (mất IPI đa luồng trong
TCG), nên không thể bấm hết chuỗi. Chúng được giữ ở đây, đúng viewport đo được trên máy ảo
(``w=412 h=915``, dpr=1, ``is_mobile`` + ``has_touch``):

1. B gửi lời mời kết bạn → A bấm **Chấp nhận** trên `/notifications`;
2. B gửi tin → A nhận **ngay** qua WebSocket, không kèm request poll nào;
3. A trả lời bằng chữ, rồi gửi **ảnh** qua `#image-input`;
4. A thả **cảm xúc**, **ghim** tin, đổi **theme** — B thấy cảm xúc/ghim realtime.

**Phạm vi:** luồng nghiệp vụ. Đây *không* phải kiểm chứng Chrome 75 — `min()` trong CSS, `gap`
cho flex, `inset`, `:focus-visible`, `overflow-wrap: anywhere` đều có trên Chromium mới, nên các
khác biệt của Chrome 75 vẫn chưa được canh (xem `docs/testing.md`, mục giới hạn).

Máy thiếu Playwright/Chromium thì test tự bỏ qua (skip) như các test trình duyệt khác.
"""

import struct
import time
import zlib

import pytest

import db
from conftest import be_friends, count_rows, make_user
from test_realtime_browser import (  # dùng lại fixture + helper đã có
    POLL_MS,
    _is_poll,
    _login,
    _open_chat,
    _transport,
    _wait_ready,
    browser,  # noqa: F401
    live_server,  # noqa: F401
)

#: Viewport đo được trên Android-x86 9.0-r2 (Chrome 75): ``w=412 h=787``, màn hình 412×915, dpr=1.
PHONE = {
    "viewport": {"width": 412, "height": 915},
    "device_scale_factor": 1,
    "is_mobile": True,
    "has_touch": True,
    "locale": "vi-VN",
}
ARRIVAL_TIMEOUT_MS = 6000
IMAGE_LOAD_TIMEOUT_MS = 15000
MEASURE_OVERFLOW = (
    "() => document.scrollingElement.scrollWidth - document.scrollingElement.clientWidth"
)


@pytest.fixture()
def phone_contexts(browser):
    """Hai context riêng biệt ở đúng khung nhìn điện thoại = hai máy độc lập."""
    context_a = browser.new_context(**PHONE)
    context_b = browser.new_context(**PHONE)
    try:
        yield context_a, context_b
    finally:
        context_a.close()
        context_b.close()


def _two_friends():
    """Cặp bạn bè đã kết bạn sẵn (bỏ qua bước lời mời — mục 1 canh riêng bước đó)."""
    an = make_user("an@example.com", "Nguyễn Văn A")
    binh = make_user("binh@example.com", "Trần Văn B")
    be_friends(an["id"], binh["id"])
    return an, binh


def _png(width: int, height: int, color: tuple[int, int, int] = (60, 90, 200)) -> bytes:
    """PNG RGB một màu dựng tay (app không phụ thuộc Pillow; xem ``requirements.txt``)."""

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    raw = b"".join(b"\x00" + bytes(color) * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def _wait_text(page, body: str, timeout: int = ARRIVAL_TIMEOUT_MS) -> None:
    page.wait_for_function(
        "(t) => [...document.querySelectorAll('#bubbles .text')]"
        ".some(n => n.textContent.trim() === t)",
        arg=body,
        timeout=timeout,
    )


def _text_count(page, body: str) -> int:
    return page.locator(f'#bubbles .text:text-is("{body}")').count()


def _node_id(page, body: str) -> int:
    got = page.evaluate(
        """(t) => {
             const node = [...document.querySelectorAll('#bubbles .msg')].find((msg) => {
               const text = msg.querySelector('.text');
               return text && text.textContent.includes(t);
             });
             return node ? Number(node.dataset.id) : null;
           }""",
        body,
    )
    assert got, f"không tìm thấy bong bóng chứa {body!r}"
    return int(got)


def _wait_image(page, timeout_ms: int = IMAGE_LOAD_TIMEOUT_MS) -> dict:
    """`img.msg-image` là ảnh ``loading="lazy"``: phải cuộn tới rồi mới đo được."""
    page.wait_for_function(
        """() => {
             const img = document.querySelector('img.msg-image');
             if (!img) return false;
             img.scrollIntoView({ block: 'center' });
             return img.naturalWidth > 0;
           }""",
        timeout=timeout_ms,
    )
    return page.evaluate(
        """() => {
             const img = document.querySelector('img.msg-image');
             const box = img.getBoundingClientRect();
             return { natural_w: img.naturalWidth, natural_h: img.naturalHeight,
                      drawn_w: box.width, drawn_h: box.height };
           }"""
    )


def _wait_flash(page, text: str, timeout: int = ARRIVAL_TIMEOUT_MS) -> None:
    page.wait_for_function(
        "(t) => document.body.innerText.includes(t)", arg=text, timeout=timeout
    )


def _assert_fits_phone(page, label: str) -> None:
    assert page.evaluate(MEASURE_OVERFLOW) == 0, f"{label} tràn ngang ở 412 px"


# --------------------------------------------------------------------------- #
# 1. Chấp nhận lời mời kết bạn
# --------------------------------------------------------------------------- #
def test_accept_friend_invite_on_a_phone(phone_contexts, live_server):
    """B gửi lời mời qua `/search`, A bấm **Chấp nhận**; hai bên thấy đúng hệ quả."""
    an = make_user("an@example.com", "Nguyễn Văn A")
    binh = make_user("binh@example.com", "Trần Văn B")
    context_a, context_b = phone_contexts
    page_a = context_a.new_page()
    page_b = context_b.new_page()

    _login(page_b, live_server, "binh@example.com")

    page_b.goto(f"{live_server}/search?q=Nguy%E1%BB%85n")
    card = page_b.locator(".user-card", has_text="Nguyễn Văn A").first
    assert card.count() == 1, "B không thấy A trong /search"
    # Card còn một nút "Chặn" ⇒ phải scope theo role/tên, đừng `form button`.
    card.get_by_role("button", name="Gửi lời mời kết bạn").click()
    _wait_flash(page_b, "Đã gửi lời mời kết bạn")
    assert db.count_pending_requests(an["id"]) == 1, "lời mời không tới A"

    _login(page_a, live_server, "an@example.com")

    page_a.goto(f"{live_server}/notifications")
    page_a.wait_for_selector(".notif")
    assert "Trần Văn B" in (page_a.locator(".notif").first.text_content() or "")
    _assert_fits_phone(page_a, "/notifications (trước khi chấp nhận)")

    page_a.get_by_role("button", name="Chấp nhận").click()
    _wait_flash(page_a, "Đã chấp nhận lời mời kết bạn")

    assert db.count_pending_requests(an["id"]) == 0
    assert binh["id"] in [user["id"] for user in db.get_friends(an["id"])], (
        "hai người chưa thành bạn bè trong DB"
    )
    # Người NHẬN không thấy mục "Kết nối mới" (mục đó chỉ dành cho người đã gửi lời mời).
    assert page_a.locator(".notif").count() == 0

    page_a.goto(f"{live_server}/friends")
    assert "Trần Văn B" in page_a.content(), "/friends không liệt kê người vừa kết bạn"
    _assert_fits_phone(page_a, "/friends")

    page_b.goto(f"{live_server}/notifications")
    page_b.wait_for_selector(".notif")
    assert "đã chấp nhận lời mời kết bạn của bạn" in (
        page_b.locator(".notif").first.text_content() or ""
    ), "người gửi không được báo lời mời đã được chấp nhận"
    _assert_fits_phone(page_b, "/notifications (người gửi)")


# --------------------------------------------------------------------------- #
# 2 + 3. Nhận tin realtime, trả lời bằng chữ, rồi gửi ảnh
# --------------------------------------------------------------------------- #
def test_realtime_receive_then_text_and_image_reply_on_a_phone(
    phone_contexts, live_server, monkeypatch, tmp_path
):
    """Tin và ảnh tới bên kia **không kèm request poll nào**; ảnh giữ tỉ lệ, không tràn 412 px."""
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    an, binh = _two_friends()
    context_a, context_b = phone_contexts
    page_a = context_a.new_page()
    page_b = context_b.new_page()
    websockets_a: list = []
    polls_a: list = []
    polls_b: list = []
    page_a.on("websocket", lambda ws: websockets_a.append(ws.url))
    page_a.on("request", lambda r: polls_a.append(r.url) if _is_poll(r) else None)
    page_b.on("request", lambda r: polls_b.append(r.url) if _is_poll(r) else None)

    _open_chat(page_a, live_server, "an@example.com", binh["id"])
    _open_chat(page_b, live_server, "binh@example.com", an["id"])
    _wait_ready(page_a, polls_a)
    _wait_ready(page_b, polls_b)

    assert _transport(page_a) == "websocket" and _transport(page_b) == "websocket"
    assert any("/socket.io/" in url for url in websockets_a), (
        f"A không mở WebSocket thật: {websockets_a}"
    )

    # --- 2. B gửi → A nhận ngay, không poll ---------------------------------- #
    body_b = f"tin từ B {time.time_ns()}"
    mark_a, mark_b = len(polls_a), len(polls_b)
    started = time.monotonic()
    page_b.fill("#chat-input", body_b)
    page_b.click("#send-btn")
    _wait_text(page_a, body_b)
    elapsed = time.monotonic() - started

    assert elapsed < POLL_MS / 1000, (
        f"A nhận tin sau {elapsed:.2f}s — không nhanh hơn nhịp poll {POLL_MS} ms"
    )
    page_a.wait_for_timeout(POLL_MS + 700)
    assert len(polls_a) == mark_a, "A nhận tin nhưng vẫn poll HTTP — socket không giao tin"
    assert _text_count(page_a, body_b) == 1, "tin của B bị vẽ hai lần trên trang A"
    assert _text_count(page_b, body_b) == 1, "tin của B bị vẽ hai lần trên trang B"
    _assert_fits_phone(page_a, "/chat sau khi nhận tin")

    # --- 3a. A trả lời bằng chữ --------------------------------------------- #
    reply = f"chào B {time.time_ns()}"
    mark_b = len(polls_b)
    page_a.fill("#chat-input", reply)
    page_a.click("#send-btn")
    _wait_text(page_b, reply)
    page_b.wait_for_timeout(POLL_MS + 700)
    assert len(polls_b) == mark_b, "B nhận tin trả lời mà vẫn poll HTTP"

    # --- 3b. A gửi ảnh ------------------------------------------------------- #
    mark_b = len(polls_b)
    page_a.set_input_files(
        "#image-input",
        {"name": "anh-320x240.png", "mimeType": "image/png", "buffer": _png(320, 240)},
    )
    drawn_a = _wait_image(page_a)
    drawn_b = _wait_image(page_b)
    page_b.wait_for_timeout(POLL_MS + 700)
    assert len(polls_b) == mark_b, "B nhận ảnh mà vẫn poll HTTP"

    for label, drawn in (("A", drawn_a), ("B", drawn_b)):
        assert (drawn["natural_w"], drawn["natural_h"]) == (320, 240), (
            f"{label}: tệp lưu không giữ 320×240 — {drawn}"
        )
        assert 0 < drawn["drawn_w"] <= 400 and 0 < drawn["drawn_h"] <= 300, (
            f"{label}: ảnh vẽ ra {drawn['drawn_w']:.0f}×{drawn['drawn_h']:.0f} — vượt trần 400×300"
        )
        assert abs(drawn["drawn_w"] / drawn["drawn_h"] - 320 / 240) < 0.05, (
            f"{label}: ảnh mất tỉ lệ 4:3 — {drawn}"
        )
        assert drawn["drawn_w"] <= 412, f"{label}: ảnh rộng hơn khung 412 px — {drawn}"

    assert count_rows("message_attachments") == 1
    assert list(tmp_path.rglob("*.png")), "ảnh không được ghi ra thư mục lưu"
    _assert_fits_phone(page_a, "/chat sau khi gửi ảnh")
    _assert_fits_phone(page_b, "/chat sau khi nhận ảnh")


# --------------------------------------------------------------------------- #
# 4. Cảm xúc, ghim, theme
# --------------------------------------------------------------------------- #
def test_reaction_pin_and_theme_on_a_phone(phone_contexts, live_server):
    """A thả cảm xúc/ghim/đổi theme; B thấy cảm xúc và ghim **không kèm request poll nào**."""
    an, binh = _two_friends()
    context_a, context_b = phone_contexts
    page_a = context_a.new_page()
    page_b = context_b.new_page()
    polls_a: list = []
    polls_b: list = []
    page_a.on("request", lambda r: polls_a.append(r.url) if _is_poll(r) else None)
    page_b.on("request", lambda r: polls_b.append(r.url) if _is_poll(r) else None)

    _open_chat(page_a, live_server, "an@example.com", binh["id"])
    _open_chat(page_b, live_server, "binh@example.com", an["id"])
    _wait_ready(page_a, polls_a)
    _wait_ready(page_b, polls_b)

    body = f"tin để thả cảm xúc {time.time_ns()}"
    page_a.fill("#chat-input", body)
    page_a.click("#send-btn")
    _wait_text(page_b, body)
    message_id = _node_id(page_a, body)
    node = f'.msg[data-id="{message_id}"]'

    # --- cảm xúc ------------------------------------------------------------- #
    mark_b = len(polls_b)
    page_a.hover(node)
    page_a.click(f"{node} .act-react")
    picker = page_a.locator(f"{node} .reaction-picker .pick-emoji")
    picker.first.wait_for(state="visible")
    emoji = picker.first.get_attribute("data-emoji")
    assert emoji in db.VALID_REACTIONS, f"emoji ngoài danh sách server cấp: {emoji!r}"
    picker.first.click()
    page_a.wait_for_function(
        "(a) => { const n = document.querySelector('.msg[data-id=\"' + a.id + '\"]');"
        " return n && n.dataset.reactions === a.user_id + ':' + a.emoji; }",
        arg={"id": message_id, "user_id": an["id"], "emoji": emoji},
        timeout=ARRIVAL_TIMEOUT_MS,
    )
    assert page_a.locator(f"{node} .reaction-chip").first.text_content() == f"{emoji} 1"

    page_b.wait_for_function(
        "(a) => { const n = document.querySelector('.msg[data-id=\"' + a.id + '\"]');"
        " return !!n && (n.dataset.reactions || '').includes(a.emoji); }",
        arg={"id": message_id, "emoji": emoji},
        timeout=ARRIVAL_TIMEOUT_MS,
    )
    page_b.wait_for_timeout(POLL_MS + 700)
    assert len(polls_b) == mark_b, "B thấy cảm xúc nhưng vẫn poll HTTP"
    assert count_rows("message_reactions") == 1

    # --- ghim ---------------------------------------------------------------- #
    mark_b = len(polls_b)
    page_a.hover(node)
    page_a.click(f"{node} .act-pin")
    page_a.wait_for_function(
        "() => !document.getElementById('pinned-bar').hidden",
        timeout=ARRIVAL_TIMEOUT_MS,
    )
    assert body[:20] in (page_a.locator("#pinned-list").text_content() or "")
    page_b.wait_for_function(
        "() => !document.getElementById('pinned-bar').hidden",
        timeout=ARRIVAL_TIMEOUT_MS,
    )
    page_b.wait_for_timeout(POLL_MS + 700)
    assert len(polls_b) == mark_b, "B thấy ghim nhưng vẫn poll HTTP"
    assert [item["id"] for item in db.get_pinned(an["id"], binh["id"])] == [message_id]

    # --- theme --------------------------------------------------------------- #
    original_theme = page_a.evaluate("() => document.documentElement.dataset.theme")
    chosen_theme = "coffee" if original_theme == "light" else "light"
    page_a.click("#theme-btn")
    page_a.wait_for_selector("#theme-menu:not([hidden])")
    page_a.click(f'.theme-item[data-theme-name="{chosen_theme}"]')
    page_a.wait_for_function(
        "theme => document.documentElement.dataset.theme === theme",
        arg=chosen_theme, timeout=ARRIVAL_TIMEOUT_MS,
    )
    assert page_a.evaluate("() => localStorage.getItem('webchat-theme')") == chosen_theme

    _assert_fits_phone(page_a, f"/chat ở theme {chosen_theme}")
    _assert_fits_phone(page_b, "/chat của B")
