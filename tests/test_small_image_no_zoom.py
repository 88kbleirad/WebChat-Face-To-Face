"""Ảnh tí hon không được giả làm mục bấm được — chạy trình duyệt thật.

Quy ước (2026-12-02): ảnh có ``display_width`` **hoặc** ``display_height`` < 24 px thì không mở
lightbox — không ``role="button"``, không ``tabindex``, không con trỏ ``zoom-in``, bấm cũng không
hiện lớp phủ. **Hộp ảnh vẫn giữ đúng ``display_*``** do server tính (không phóng to — hợp đồng
của ``test_images_browser.py::test_image_boxes_match_display_size``).

Lý do: audit responsive 2026-12-02 đo ảnh 1×1 vẽ đúng 1×1 px — vừa vô hình vừa là mục bấm 1 px.
Từ 24×24 trở lên (đúng chuẩn chạm tối thiểu của repo) thì lightbox hoạt động như cũ.

Test chạy cho từng engine; engine chưa cài thì skip (CI cài cả ba).
"""

import pytest
from conftest import be_friends, make_user

import app as webapp
from test_image_display import _login as _http_login, _png, _upload
from test_realtime_browser import live_server  # noqa: F401  (app thật, module scope)

PASSWORD = "matkhau123"
ENGINES = ("chromium", "firefox", "webkit")
CASES = (
    (1, 1, False),
    (10, 10, False),
    (23, 23, False),
    (24, 24, True),
    (300, 200, True),
)


@pytest.fixture()
def client():
    """Flask test_client để tạo ảnh qua đúng API upload (CSRF + magic bytes)."""
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


def _engine_page(playwright, engine: str):
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    try:
        browser = getattr(playwright, engine).launch()
    except sync_api.Error as exc:  # engine chưa cài trên máy này
        pytest.skip(f"không mở được {engine} cho Playwright: {exc}")
    context = browser.new_context(viewport={"width": 1280, "height": 900})
    return browser, context.new_page()


def _login(page, base: str, email: str) -> None:
    page.goto(f"{base}/login")
    page.fill("input[name=email]", email)
    page.fill("input[name=password]", PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/", wait_until="load")


def _seed_images(client) -> dict:
    """Tạo A/B là bạn, rồi A gửi 5 ảnh đúng các ca biên; trả về {message_id: (w, h, zoomable)}."""
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    _http_login(client, "a@example.com")
    cases = {}
    for width, height, zoomable in CASES:
        response = _upload(client, binh["id"], _png(width, height), f"{width}x{height}.png")
        assert response.status_code == 201, response.get_data(as_text=True)
        message = response.get_json()["message"]
        display = (message["attachment"]["display_width"], message["attachment"]["display_height"])
        assert display == (width, height), (display, (width, height))
        cases[message["id"]] = (width, height, zoomable)
    return cases, binh["id"]


@pytest.mark.parametrize("engine", ENGINES)
def test_tiny_images_are_not_interactive_but_larger_ones_still_zoom(
    engine, client, live_server, tmp_path, monkeypatch,
):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    cases, peer_id = _seed_images(client)
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)

    with sync_api.sync_playwright() as playwright:
        browser, page = _engine_page(playwright, engine)
        try:
            _login(page, live_server, "a@example.com")
            page.goto(f"{live_server}/chat/{peer_id}")
            page.wait_for_load_state("load")
            page.wait_for_function(
                "(n) => [...document.querySelectorAll('#bubbles img.msg-image')].length >= n"
                " && [...document.querySelectorAll('#bubbles img.msg-image')].every("
                "i => i.complete && i.naturalWidth > 0)",
                arg=len(cases),
                timeout=15000,
            )
            for message_id, (width, height, zoomable) in cases.items():
                selector = f'.msg[data-id="{message_id}"] img.msg-image'
                state = page.evaluate(
                    """(sel) => { const img = document.querySelector(sel);
                        if (!img) return null;
                        const box = img.getBoundingClientRect();
                        return { role: img.getAttribute("role"),
                                 tabIndex: img.tabIndex,
                                 hasTabindex: img.hasAttribute("tabindex"),
                                 zoomClass: img.classList.contains("can-zoom"),
                                 zoomFlag: img.dataset.imageZoom || "",
                                 cursor: getComputedStyle(img).cursor,
                                 box: [+box.width.toFixed(1), +box.height.toFixed(1)],
                                 display: [img.getAttribute("width"), img.getAttribute("height")] };
                    }""",
                    selector,
                )
                assert state is not None, f"{engine}: không thấy ảnh {width}x{height}"
                assert state["box"] == [float(width), float(height)], (
                    f"{engine}: hộp ảnh {width}x{height} phải giữ đúng display_* "
                    f"(đo {state['box']}) — không phóng to"
                )
                if not zoomable:
                    assert state["role"] is None, f"{engine}: ảnh {width}x{height} không được role=button"
                    assert state["hasTabindex"] is False and state["tabIndex"] == -1, (
                        f"{engine}: ảnh {width}x{height} không được vào Tab: {state}"
                    )
                    assert state["zoomFlag"] != "1" and state["zoomClass"] is False, state
                    assert state["cursor"] != "zoom-in", (
                        f"{engine}: ảnh {width}x{height} vẫn có con trỏ zoom-in"
                    )
                    page.evaluate("(sel) => document.querySelector(sel).click()", selector)
                    page.wait_for_timeout(150)
                    assert page.locator(".lightbox").count() == 0, (
                        f"{engine}: bấm ảnh {width}x{height} không được mở lightbox"
                    )
                    # Enter/Space cũng không mở (không có handler vì không phải mục bấm được).
                    page.evaluate(
                        "(sel) => document.querySelector(sel).dispatchEvent("
                        "new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }))",
                        selector,
                    )
                    page.wait_for_timeout(100)
                    assert page.locator(".lightbox").count() == 0
                else:
                    assert state["role"] == "button", f"{engine}: ảnh {width}x{height} phải role=button"
                    assert state["tabIndex"] == -1 and state["hasTabindex"] is True, state
                    assert state["cursor"] == "zoom-in", state
                    page.locator(f'.msg[data-id="{message_id}"]').focus()
                    page.keyboard.press("Enter")
                    assert page.locator(selector).evaluate("img => img === document.activeElement")
                    page.keyboard.press("Enter")
                    page.wait_for_selector(".lightbox", timeout=5000)
                    page.keyboard.press("Escape")
                    page.wait_for_function(
                        "() => !document.querySelector('.lightbox')", timeout=5000
                    )
        finally:
            browser.close()