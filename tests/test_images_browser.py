"""Test ảnh ở trình duyệt thật: gửi ảnh, B nhận **tức thì qua WebSocket**, 375 px, thu hồi.

Bộ test này cũng phải đỏ trước khi có tính năng (chưa có ``#image-input``, chưa có ``/media``).
"""

from base64 import b64decode
import io

import pytest
from PIL import Image

import app as webapp
import db
from services import media
from conftest import be_friends, make_user
from test_realtime_browser import (  # dùng lại fixture + helper đã có
    _is_poll,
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
    # `naturalWidth` chỉ có sau khi ảnh tải xong: chờ thay vì đo ngay (trước đây đo sát nên chập chờn).
    page_b.wait_for_function(
        "() => { const img = document.querySelector('img.msg-image');"
        " return img && img.complete && img.naturalWidth === 1; }",
        timeout=8000,
    )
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


# --------------------------------------------------------------------------- #
# Hiển thị kiểu Discord: kích thước hiển thị, chừa chỗ, lightbox, ảnh lỗi + thử lại
# --------------------------------------------------------------------------- #

VIEWPORTS = (
    {"width": 1280, "height": 800},
    {"width": 768, "height": 1024},
    {"width": 375, "height": 720},
)

SHIFT_INIT = """
window.__layoutShifts = [];
try {
  new PerformanceObserver(function (list) {
    list.getEntries().forEach(function (entry) {
      if (!entry.hadRecentInput) window.__layoutShifts.push(entry.value);
    });
  }).observe({ type: "layout-shift", buffered: true });
} catch (error) { /* trình duyệt không hỗ trợ layout-shift */ }
"""

MEASURE_IMAGES = """
() => [...document.querySelectorAll('#bubbles img.msg-image')].map(function (img) {
  const rect = img.getBoundingClientRect();
  return {
    mine: img.closest('.msg').classList.contains('msg-me'),
    width: +rect.width.toFixed(1),
    height: +rect.height.toFixed(1),
    attrWidth: img.getAttribute('width'),
    attrHeight: img.getAttribute('height'),
    naturalWidth: img.naturalWidth,
    complete: img.complete
  };
})
"""

SHIFT_TOTAL = "() => (window.__layoutShifts || []).reduce((a, b) => a + b, 0)"


def _png_bytes(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), (20, 120, 220)).save(buffer, format="PNG")
    return buffer.getvalue()


def _attach_bytes(page, data: bytes, name: str = "anh.png"):
    return page.set_input_files("#image-input", {"name": name, "mimeType": "image/png", "buffer": data})


def _open_in(context, live_server, email: str, peer_id: int):
    page = context.new_page()
    _open_chat(page, live_server, email, peer_id)
    return page


def _wait_images_loaded(page, count: int) -> None:
    page.wait_for_function(
        "(n) => { const list = [...document.querySelectorAll('#bubbles img.msg-image')];"
        " return list.length >= n && list.every(i => i.complete && i.naturalWidth > 0); }",
        arg=count,
        timeout=15000,
    )


@pytest.mark.parametrize("viewport", VIEWPORTS)
def test_image_boxes_match_display_size(browser, live_server, monkeypatch, tmp_path, viewport):
    """Bounding box thật = kích thước hiển thị do server tính, ở cả bong bóng mình và người kia."""
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    cases = [(300, 2000), (2000, 300), (50, 50), (1, 1), (4000, 3000)]
    an, binh = _two_friends()

    ctx_a = browser.new_context(viewport={"width": 1280, "height": 800})
    ctx_b = browser.new_context(viewport=viewport)
    try:
        page_a = _open_in(ctx_a, live_server, "a@example.com", binh["id"])
        for index, (width, height) in enumerate(cases, start=1):
            _attach_bytes(page_a, _png_bytes(width, height), f"{width}x{height}.png")
            page_a.wait_for_function(
                "(n) => document.querySelectorAll('#bubbles .msg-me img.msg-image').length >= n",
                arg=index,
                timeout=20000,
            )
        page_b = _open_in(ctx_b, live_server, "b@example.com", an["id"])

        for page, mine, label in ((page_a, True, "của mình"), (page_b, False, "người kia")):
            _wait_images_loaded(page, len(cases))
            measured = page.evaluate(MEASURE_IMAGES)
            assert len(measured) == len(cases), (label, measured)
            for (width, height), box in zip(cases, measured):
                expected = media._fit_within(width, height)
                where = (label, "bong bóng", (width, height), "mong đợi", expected, "đo được", box)
                assert box["mine"] is mine, where
                assert (int(box["attrWidth"]), int(box["attrHeight"])) == expected, where
                assert box["width"] <= expected[0] + 1, where  # không rộng hơn khung
                assert box["height"] <= expected[1] + 1, where  # không cao hơn khung
                ratio = expected[0] / expected[1]
                assert abs(box["width"] / box["height"] - ratio) <= 0.03, where
                if box["width"] >= expected[0] - 1:
                    assert abs(box["height"] - expected[1]) <= 1, where
                else:  # khung hẹp thu nhỏ ảnh: vẫn đúng tỉ lệ
                    assert abs(box["height"] - box["width"] / ratio) <= 2, where
    finally:
        ctx_a.close()
        ctx_b.close()


def test_lightbox_fits_viewport_closes_with_keyboard_and_traps_focus(
    browser, live_server, monkeypatch, tmp_path
):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    an, binh = _two_friends()
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    try:
        page = _open_in(ctx, live_server, "a@example.com", binh["id"])
        _attach_bytes(page, _png_bytes(300, 2000), "doc.png")
        _wait_images_loaded(page, 1)

        page.click("#bubbles img.msg-image")
        page.wait_for_selector(".lightbox", timeout=5000)
        state = page.evaluate(
            """() => {
              const img = document.querySelector('.lightbox-img');
              const rect = img.getBoundingClientRect();
              const link = document.querySelector('.lightbox-open');
              const overlay = document.querySelector('.lightbox');
              return {
                width: +rect.width.toFixed(1), height: +rect.height.toFixed(1),
                vw: window.innerWidth, vh: window.innerHeight,
                href: link.getAttribute('href'), target: link.getAttribute('target'),
                rel: link.getAttribute('rel'), role: overlay.getAttribute('role'),
                modal: overlay.getAttribute('aria-modal'),
                focus: document.activeElement.className,
                focusTag: document.activeElement.tagName
              };
            }"""
        )
        assert state["width"] <= state["vw"] * 0.9 + 1, state
        assert state["height"] <= state["vh"] * 0.9 + 1, state
        assert abs(state["width"] / state["height"] - 300 / 2000) <= 0.02, state
        assert "/media/" in state["href"], state
        assert state["target"] == "_blank", state
        assert set(state["rel"].split()) == {"noopener", "noreferrer"}, state
        assert state["role"] == "dialog" and state["modal"] == "true", state
        assert state["focus"] == "lightbox-close", state

        # Tab bị giữ trong lớp phủ (chỉ nút đóng + link "Mở ảnh gốc").
        seen = set()
        for _ in range(4):
            page.keyboard.press("Tab")
            seen.add(page.evaluate("() => document.activeElement.className"))
        assert seen <= {"lightbox-close", "lightbox-open"}, seen

        page.keyboard.press("Escape")
        page.wait_for_function("() => !document.querySelector('.lightbox')", timeout=5000)
        focused = page.evaluate(
            "() => ({tag: document.activeElement.tagName, cls: document.activeElement.className})"
        )
        assert focused["tag"] == "IMG" and "msg-image" in focused["cls"], focused

        # Bấm nền cũng đóng.
        page.click("#bubbles img.msg-image")
        page.wait_for_selector(".lightbox", timeout=5000)
        page.mouse.click(5, 5)
        page.wait_for_function("() => !document.querySelector('.lightbox')", timeout=5000)
    finally:
        ctx.close()


def test_failed_image_keeps_reserved_box_full_text_and_retry_works(
    browser, live_server, monkeypatch, tmp_path
):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    an, binh = _two_friends()
    ctx = browser.new_context(viewport={"width": 768, "height": 1024})
    try:
        page = _open_in(ctx, live_server, "a@example.com", binh["id"])
        _attach_bytes(page, _png_bytes(300, 200), "anh.png")
        _wait_images_loaded(page, 1)
        reserved = page.evaluate(
            "() => { const i = document.querySelector('#bubbles img.msg-image');"
            " return {w: +i.getAttribute('width'), h: +i.getAttribute('height')}; }"
        )
        assert reserved == {"w": 300, "h": 200}, reserved

        stored = [path for path in tmp_path.rglob("*") if path.is_file()]
        assert len(stored) == 1, stored
        payload = stored[0].read_bytes()
        stored[0].unlink()

        page.reload()
        page.wait_for_selector(".msg-image-error", timeout=8000)
        shown = page.evaluate(
            """() => {
              const box = document.querySelector('.msg-image-error');
              const rect = box.getBoundingClientRect();
              const img = document.querySelector('#bubbles img.msg-image');
              return {text: box.textContent, width: +rect.width.toFixed(1),
                      height: +rect.height.toFixed(1),
                      imgWidth: img ? +img.getBoundingClientRect().width.toFixed(1) : null,
                      imgHeight: img ? +img.getBoundingClientRect().height.toFixed(1) : null,
                      retry: box.querySelector('button') ? box.querySelector('button').textContent : '',
                      imgHidden: img ? img.hidden : null};
            }"""
        )
        assert "Không tải được ảnh" in shown["text"], shown
        assert shown["retry"] == "Thử lại", shown
        assert (shown["width"], shown["height"]) == (300, 200), shown
        assert shown["imgHidden"] is True, shown
        # Ảnh lỗi phải biến mất HẲN (CSS .msg-image có display:block nên [hidden] phải thắng),
        # nếu không nó vẫn chiếm chỗ và hộp lỗi bị đẩy xuống.
        assert shown["imgWidth"] == 0 and shown["imgHeight"] == 0, shown

        stored[0].write_bytes(payload)
        page.click(".msg-image-error button")
        page.wait_for_function(
            "() => { const i = document.querySelector('#bubbles img.msg-image');"
            " return i && !i.hidden && i.complete && i.naturalWidth > 0; }",
            timeout=8000,
        )
        assert page.query_selector(".msg-image-error") is None
    finally:
        ctx.close()


def test_new_image_keeps_peer_at_bottom_without_layout_shift(
    browser, live_server, monkeypatch, tmp_path
):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    an, binh = _two_friends()
    for index in range(5):
        db.send_message(an["id"], binh["id"], f"tin {index}")
    ctx_a = browser.new_context(viewport={"width": 1280, "height": 800})
    ctx_b = browser.new_context(viewport={"width": 1280, "height": 800})
    ctx_b.add_init_script(SHIFT_INIT)
    try:
        page_a = _open_in(ctx_a, live_server, "a@example.com", binh["id"])
        page_b = _open_in(ctx_b, live_server, "b@example.com", an["id"])
        page_b.wait_for_function(
            "() => { const box = document.getElementById('messages');"
            " return box.scrollHeight - box.scrollTop - box.clientHeight < 60; }",
            timeout=8000,
        )
        before = page_b.evaluate("() => (window.__layoutShifts || []).reduce((a, b) => a + b, 0)")

        _attach_bytes(page_a, _png_bytes(300, 2000), "doc.png")
        _wait_images_loaded(page_b, 1)
        state = page_b.evaluate(
            """() => { const box = document.getElementById('messages');
              return {distance: box.scrollHeight - box.scrollTop - box.clientHeight,
                      shift: (window.__layoutShifts || []).reduce((a, b) => a + b, 0)}; }"""
        )
        assert state["distance"] < 60, state  # vẫn ở cuối cuộc trò chuyện
        assert state["shift"] - before <= 0.02, (before, state)  # chừa chỗ nên không giật
        # Bong bóng do JS (polling/socket) dựng cũng phải chừa đúng kích thước hiển thị như macro.
        rendered = page_b.evaluate(
            "() => { const img = [...document.querySelectorAll('#bubbles img.msg-image')].pop();"
            " const r = img.getBoundingClientRect();"
            " return {attrs: [img.getAttribute('width'), img.getAttribute('height')],"
            "         box: [+r.width.toFixed(1), +r.height.toFixed(1)]}; }"
        )
        expected = media._fit_within(300, 2000)
        assert rendered["attrs"] == [str(expected[0]), str(expected[1])], rendered
        assert abs(rendered["box"][0] - expected[0]) <= 1 and abs(rendered["box"][1] - expected[1]) <= 1, rendered
    finally:
        ctx_a.close()
        ctx_b.close()


def test_load_older_with_image_keeps_scroll_position(browser, live_server, monkeypatch, tmp_path):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    an, binh = _two_friends()
    ctx_a = browser.new_context(viewport={"width": 1280, "height": 800})
    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    ctx.add_init_script(SHIFT_INIT)
    try:
        page_a = _open_in(ctx_a, live_server, "a@example.com", binh["id"])
        _attach_bytes(page_a, _png_bytes(300, 2000), "old.png")
        page_a.wait_for_selector("#bubbles img.msg-image", timeout=8000)
        # CHAT_PAGE_SIZE = 50: cần hơn 50 tin để nút "Tải tin cũ hơn" xuất hiện và ảnh nằm
        # trong phần cũ hơn (chunk tải thêm).
        for index in range(webapp.CHAT_PAGE_SIZE + 5):
            db.send_message(an["id"], binh["id"], f"tin {index}")

        page = _open_in(ctx, live_server, "a@example.com", binh["id"])
        page.wait_for_selector("#load-more", state="attached", timeout=8000)
        start = page.evaluate(
            "() => ({hidden: document.getElementById('load-more').hidden,"
            " bubbles: document.querySelectorAll('#bubbles .msg').length,"
            " hasMore: document.getElementById('bubbles').dataset.hasMore})"
        )
        assert start["hidden"] is False, start
        before = page.evaluate(
            """() => { const box = document.getElementById('messages');
              const first = box.querySelector('#bubbles .msg');
              return {top: +first.getBoundingClientRect().top.toFixed(1),
                      firstId: first.dataset.id,
                      shift: (window.__layoutShifts || []).reduce((a, b) => a + b, 0)}; }"""
        )
        # Bấm bằng JS: `page.click` sẽ tự cuộn nút (nằm ở đầu #messages) vào tầm nhìn, làm mất
        # vị trí đang xem — đúng thứ phép đo này cần kiểm.
        page.evaluate("() => document.getElementById('load-more').click()")
        page.wait_for_function(
            "(id) => { const first = document.querySelector('#bubbles .msg');"
            " return first && first.dataset.id !== id; }",
            arg=before["firstId"],
            timeout=8000,
        )
        after = page.evaluate(
            """(id) => { const box = document.getElementById('messages');
              const ref = [...box.querySelectorAll('.msg')].find(n => n.dataset.id === id);
              const img = box.querySelector('img.msg-image');
              return {top: +ref.getBoundingClientRect().top.toFixed(1),
                      shift: (window.__layoutShifts || []).reduce((a, b) => a + b, 0),
                      imgWidth: img ? +img.getAttribute('width') : null,
                      imgHeight: img ? +img.getAttribute('height') : null,
                      imgBoxWidth: img ? +img.getBoundingClientRect().width.toFixed(1) : null,
                      imgBoxHeight: img ? +img.getBoundingClientRect().height.toFixed(1) : null,
                      imgLoaded: img ? (img.complete && img.naturalWidth > 0) : null}; }""",
            before["firstId"],
        )
        assert abs(after["top"] - before["top"]) <= 1, (before, after)  # vị trí đang xem giữ nguyên
        assert after["shift"] - before["shift"] <= 0.02, (before, after)
        # Ảnh cũ hơn (lazy, có thể chưa tải) vẫn chừa đúng chỗ theo kích thước hiển thị.
        assert (after["imgWidth"], after["imgHeight"]) == (45, 300), after
        assert abs(after["imgBoxWidth"] - 45) <= 1 and abs(after["imgBoxHeight"] - 300) <= 1, after
    finally:
        ctx_a.close()
        ctx.close()

# --------------------------------------------------------------------------- #
# Chừa chỗ: (a) width/height attribute vs (b) thêm CSS aspect-ratio inline
# --------------------------------------------------------------------------- #

RESERVED_INIT = """
window.__layoutShifts = [];
try {
  new PerformanceObserver(function (list) {
    list.getEntries().forEach(function (e) { if (!e.hadRecentInput) window.__layoutShifts.push(e.value); });
  }).observe({ type: "layout-shift", buffered: true });
} catch (error) {}
"""

MEASURE_RESERVED = """
() => [...document.querySelectorAll('#bubbles img.msg-image')].map(function (img) {
  const rect = img.getBoundingClientRect();
  return {
    width: +rect.width.toFixed(1),
    height: +rect.height.toFixed(1),
    attrWidth: img.getAttribute('width'),
    attrHeight: img.getAttribute('height'),
    complete: img.complete,
    naturalWidth: img.naturalWidth
  };
})
"""


def test_reserved_space_comes_from_width_height_not_css_aspect_ratio(
    browser, live_server, monkeypatch, tmp_path
):
    """(a) attribute `width`/`height` chừa đủ chỗ khi ảnh CHƯA tải; (b) `aspect-ratio` inline không đổi gì.

    Đo trên Chromium, giữ request `/media/*` **treo** (handler không continue/fulfill/abort) để ảnh
    ở đúng trạng thái "chưa tải xong" mà không rơi vào nhánh ảnh lỗi. Kỳ vọng:
      1. bbox khi chưa tải = kích thước hiển thị (300×2000 → 45×300; 2000×300 → 400×60);
      2. gán `img.style.aspectRatio` (biến thể b) ⇒ bbox **không đổi** (attribute đã đủ);
      3. bỏ attribute (mutation) ⇒ bbox khác hẳn ⇒ phép đo thật sự canh việc chừa chỗ;
      4. tải ảnh thật + observer `layout-shift` ⇒ tổng ≈ 0.
    """
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    an, binh = _two_friends()
    ctx_a = browser.new_context(viewport={"width": 1280, "height": 800})
    page_a = _open_in(ctx_a, live_server, "a@example.com", binh["id"])
    for index, (width, height) in enumerate(((300, 2000), (2000, 300)), start=1):
        _attach_bytes(page_a, _png_bytes(width, height), f"{width}x{height}.png")
        page_a.wait_for_function(
            "(n) => document.querySelectorAll('#bubbles .msg-me img.msg-image').length >= n",
            arg=index,
            timeout=20000,
        )

    ctx = browser.new_context(viewport={"width": 1280, "height": 800})
    ctx.add_init_script(RESERVED_INIT)
    try:
        page = ctx.new_page()
        # Giữ request ảnh treo: ảnh không bao giờ tải xong, cũng không phát sự kiện 'error'.
        page.route("**/media/*", lambda route: None)
        _open_chat(page, live_server, "a@example.com", binh["id"])
        page.wait_for_function(
            "() => document.querySelectorAll('#bubbles img.msg-image').length === 2",
            timeout=10000,
        )
        page.wait_for_timeout(300)  # để layout ổn định

        before = page.evaluate(MEASURE_RESERVED)
        assert [box["complete"] for box in before] == [False, False], before
        assert [(box["width"], box["height"]) for box in before] == [(45.0, 300.0), (400.0, 60.0)], before
        assert [(box["attrWidth"], box["attrHeight"]) for box in before] == [("45", "300"), ("400", "60")], before

        # (b) biến thể thêm CSS aspect-ratio inline: KHÔNG được đổi bbox.
        page.evaluate(
            """() => document.querySelectorAll('#bubbles img.msg-image').forEach(function (img) {
                 const width = img.getAttribute('width');
                 const height = img.getAttribute('height');
                 img.style.aspectRatio = width + ' / ' + height;
               })"""
        )
        with_ratio = page.evaluate(MEASURE_RESERVED)
        assert [(box["width"], box["height"]) for box in with_ratio] == [
            (box["width"], box["height"]) for box in before
        ], (before, with_ratio)

        # (3) mutation: bỏ width/height attribute ⇒ hộp không còn được chừa đúng.
        page.evaluate(
            """() => document.querySelectorAll('#bubbles img.msg-image').forEach(function (img) {
                 img.removeAttribute('width');
                 img.removeAttribute('height');
                 img.style.aspectRatio = '';
               })"""
        )
        without_attrs = page.evaluate(MEASURE_RESERVED)
        assert [(box["width"], box["height"]) for box in without_attrs] != [
            (box["width"], box["height"]) for box in before
        ], ("mutation không làm đổi bbox — phép đo không nhạy", before, without_attrs)

        # (4) tải ảnh thật: tổng layout-shift phải ≈ 0 (chừa chỗ đúng nên không giật).
        page.unroute("**/media/*")
        page.reload(wait_until="domcontentloaded")
        _wait_images_loaded(page, 2)
        shifts = page.evaluate("() => (window.__layoutShifts || []).reduce((a, b) => a + b, 0)")
        assert shifts <= 0.02, shifts
    finally:
        ctx.close()
        ctx_a.close()
