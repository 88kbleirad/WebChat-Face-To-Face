"""Hai lỗi "khó dùng" của audit responsive 2026-12-02 — chạy trình duyệt thật.

Đo trên ``main`` = ``06a3420`` (Chromium, DPR 1) rồi sửa tối thiểu trong ``static/style.css``:

1. ``/search`` tràn ngang **4 px ở 320x568** khi trang đủ cao để có thanh cuộn dọc (12 kết
   quả): panel rộng 292,8 px (mép phải 308,8 > ``clientWidth`` 305). Nguyên nhân: panel là ô
   lưới ``.main`` mang ``min-width: auto`` nên track giãn theo min-content của form (ô nhập
   intrinsic 216 px). Sửa: ``.search-panel { min-width: 0 }``.
   Lưu ý: ``test_narrow_layout.py`` chỉ tìm ``q=tin`` (không có kết quả) nên trang ngắn, không
   có thanh cuộn dọc và không lộ lỗi này — vì vậy test dưới đây đòi đủ 12 thẻ + trang cao.
2. Link trong câu ở ``/login``, ``/signup`` cao **15 px**. Sửa: ``.auth-card p a {
   display: inline-block; padding: 5px 0 }`` → 30,1 px.

Lỗi B2 của audit (ảnh chat 1x1 vẽ đúng 1x1 px) **không** sửa ở đây: ``min-width`` cho
``.msg-image`` làm hộp ảnh lệch khỏi ``display_*`` do server tính và làm đỏ
``test_images_browser.py::test_image_boxes_match_display_size`` — hợp đồng "ảnh nhỏ không
phóng to, hộp = kích thước hiển thị" cần quyết định riêng của chủ repo.

Test chạy cho từng engine trong ``ENGINES``; engine chưa cài thì **skip** (CI cài cả ba).
"""

import pytest
from conftest import make_user

from test_realtime_browser import live_server  # noqa: F401  (app thật, module scope)

PASSWORD = "matkhau123"
ENGINES = ("chromium", "firefox", "webkit")

# Tràn ngang + bằng chứng trang đủ cao (có thanh cuộn dọc) và có đủ thẻ kết quả.
MEASURE_SEARCH = """
() => {
  const doc = document.scrollingElement;
  const panel = document.querySelector('.search-panel');
  const box = panel ? panel.getBoundingClientRect() : null;
  const cards = document.querySelectorAll('.grid-3 .user-card').length;
  return {
    overflow: doc.scrollWidth - doc.clientWidth,
    scrollWidth: doc.scrollWidth,
    clientWidth: doc.clientWidth,
    scrollHeight: doc.scrollHeight,
    clientHeight: doc.clientHeight,
    cards,
    panelRight: box ? +box.right.toFixed(1) : null,
  };
}
"""


def _engine_page(playwright, engine: str):
    """Mở engine với cửa sổ lớn trước; engine chưa cài thì skip.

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


def _login(page, base: str, email: str) -> None:
    page.goto(f"{base}/login")
    page.fill("input[name=email]", email)
    page.fill("input[name=password]", PASSWORD)
    page.click("button[type=submit]")
    # WebKit không đợi điều hướng sau POST /login: chờ đúng URL sau đăng nhập, nếu không lệnh
    # goto kế tiếp bị 302 về /login và test đo nhầm trang (đã gặp trên CI ở PR #37).
    page.wait_for_url(f"{base}/", wait_until="load")


@pytest.mark.parametrize("engine", ENGINES)
def test_search_page_with_a_full_result_page_does_not_overflow_at_320(engine, live_server):
    """`/search` có 12 kết quả (trang cao, có thanh cuộn dọc) không tràn ngang ở 320 px."""
    an = make_user("a@example.com", "Nguyễn Văn A")
    for index in range(12):  # đủ một trang kết quả (per_page=12) + "còn trang sau"
        make_user(f"zed{index:02d}@example.com", f"Zed Tìm {index:02d}")
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    with sync_api.sync_playwright() as playwright:
        browser, page = _engine_page(playwright, engine)
        try:
            _login(page, live_server, "a@example.com")
            page.goto(f"{live_server}/search?q=Zed")
            page.wait_for_load_state("load")
            page.set_viewport_size({"width": 320, "height": 568})
            measured = page.evaluate(MEASURE_SEARCH)

            assert measured["cards"] == 12, (
                f"{engine}: /search phải có đủ 12 thẻ kết quả (guard chống pass rỗng): "
                f"{measured}"
            )
            assert measured["scrollHeight"] > measured["clientHeight"], (
                f"{engine}: trang phải đủ cao để có thanh cuộn dọc — nếu không, lỗi tràn "
                f"ngang bị che mất: {measured}"
            )
            assert measured["overflow"] <= 0, (
                f"{engine} ở 320x568: /search tràn ngang {measured['overflow']} px "
                f"(scrollWidth={measured['scrollWidth']}, clientWidth={measured['clientWidth']}, "
                f"panelRight={measured['panelRight']})"
            )
        finally:
            browser.close()


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize(("path", "text"), [("/login", "Đăng ký ngay"), ("/signup", "Đăng nhập")])
def test_auth_page_inline_links_are_tappable(engine, path, text, live_server):
    """Link trong câu ở `/login` và `/signup` cao ≥ 24 px, trang không tràn ngang ở 320 px."""
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    with sync_api.sync_playwright() as playwright:
        browser, page = _engine_page(playwright, engine)
        try:
            page.goto(f"{live_server}{path}")
            page.wait_for_load_state("load")
            page.set_viewport_size({"width": 320, "height": 568})
            link = page.locator(".auth-card p a", has_text=text)
            assert link.count() == 1, f"{engine}: {path} phải có đúng 1 link “{text}”"
            box = link.bounding_box()
            assert box is not None, f"{engine}: link “{text}” không có hộp bao"
            overflow = page.evaluate(
                "() => document.scrollingElement.scrollWidth"
                " - document.scrollingElement.clientWidth"
            )
            assert box["height"] >= 24, (
                f"{engine} ở {path}: link “{text}” cao {box['height']:.1f} px — "
                f"dưới chuẩn chạm 24 px của repo"
            )
            assert overflow <= 0, f"{engine} ở {path}: trang tràn ngang {overflow} px"
        finally:
            browser.close()