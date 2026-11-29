"""Test ảnh ở trình duyệt thật: gửi ảnh, B nhận **tức thì qua WebSocket**, 375 px, thu hồi.

Bộ test này cũng phải đỏ trước khi có tính năng (chưa có ``#image-input``, chưa có ``/media``).
"""

from base64 import b64decode

from conftest import be_friends, make_user
from test_realtime_browser import (  # dùng lại fixture + helper đã có
    _is_poll,
    _login,
    _open_chat,
    _wait_ready,
    browser,  # noqa: F401
    live_server,  # noqa: F401
    two_contexts,  # noqa: F401
)

PNG_1X1 = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
MEASURE_OVERFLOW = (
    "() => document.scrollingElement.scrollWidth - document.scrollingElement.clientWidth"
)


def _two_friends():
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    return an, binh


def _open_pair(live_server, two_contexts, an, binh):
    ctx_a, ctx_b = two_contexts
    page_a, page_b = ctx_a.new_page(), ctx_b.new_page()
    polls_a: list = []
    polls_b: list = []
    page_a.on("request", lambda r: polls_a.append(r.url) if _is_poll(r) else None)
    page_b.on("request", lambda r: polls_b.append(r.url) if _is_poll(r) else None)
    _open_chat(page_a, live_server, "a@example.com", binh["id"])
    _open_chat(page_b, live_server, "b@example.com", an["id"])
    _wait_ready(page_a, polls_a)
    _wait_ready(page_b, polls_b)
    return page_a, page_b, polls_a, polls_b


def _attach(page_a):
    return page_a.set_input_files(
        "#image-input", {"name": "anh.png", "mimeType": "image/png", "buffer": PNG_1X1}
    )


def test_image_arrives_instantly_over_socket_and_fits_375px(
    two_contexts, live_server, monkeypatch, tmp_path
):
    """Ảnh A gửi hiện ở B **không kèm request poll nào**, đúng ảnh, không tràn 375 px."""
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    an, binh = _two_friends()
    page_a, page_b, _polls_a, polls_b = _open_pair(live_server, two_contexts, an, binh)

    mark = len(polls_b)
    _attach(page_a)
    page_b.wait_for_selector("img.msg-image", timeout=8000)

    assert len(polls_b) == mark, "B nhận ảnh nhờ poll HTTP, không phải WebSocket"
    assert page_b.evaluate("() => document.querySelector('img.msg-image').naturalWidth") == 1
    assert page_b.evaluate(MEASURE_OVERFLOW) <= 0, "ảnh làm tràn ngang màn 375 px"
    assert list(tmp_path.rglob("*.png")), "ảnh không được ghi ra thư mục lưu"


def test_recalled_image_disappears_for_the_peer(
    two_contexts, live_server, monkeypatch, tmp_path
):
    """A thu hồi: ảnh biến mất ở B ngay (qua socket) và bong bóng đổi thành "đã bị thu hồi"."""
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    an, binh = _two_friends()
    page_a, page_b, _polls_a, _polls_b = _open_pair(live_server, two_contexts, an, binh)

    _attach(page_a)
    page_b.wait_for_selector("img.msg-image", timeout=8000)

    page_a.click(".msg-me .act-del")
    page_b.wait_for_function(
        "() => !document.querySelector('img.msg-image')", timeout=6000
    )
    seen = page_b.evaluate(
        "() => [...document.querySelectorAll('#bubbles .text')].map(n => n.textContent)"
    )
    assert "Tin nhắn đã bị thu hồi" in seen
    assert not list(tmp_path.rglob("*.png")), "thu hồi phải xoá file trên đĩa"