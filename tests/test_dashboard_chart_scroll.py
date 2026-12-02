"""Dashboard ở màn hẹp: biểu đồ và bảng cuộn trong KHUNG RIÊNG, cuộn được bằng bàn phím.

Bối cảnh (audit responsive 2026-12-02, B5): biểu đồ matplotlib (724–1793 px ngang) bị `width: 100%`
co còn ~239 px ở 320 px — scale 0,33 (và 0,13 cho biểu đồ dài) nên chữ trong biểu đồ không đọc
được. Sửa: giữ `min-width: 480px` cho ảnh biểu đồ và bọc trong `.chart-scroll { overflow-x: auto }`
(bảng đã có `.table-scroll`), cả hai có `tabindex="0"` + `role="region"` + `aria-label` để cuộn
bằng bàn phím; panel `.charts` thêm `min-width: 0` để track lưới không giãn theo bề rộng biểu đồ.

Test: 320/375/768 px trên từng engine; trang không tràn ngang (`scrollWidth − clientWidth = 0`),
khung cuộn có nhãn/`tabindex`, biểu đồ ≥ 480 px, và ArrowRight thật sự cuộn khung khi nó hẹp hơn
nội dung. Engine chưa cài thì skip (CI cài cả ba).
"""

import pytest
from conftest import be_friends, make_admin, make_user

import db
from test_realtime_browser import live_server  # noqa: F401  (app thật, module scope)

PASSWORD = "matkhau123"
ENGINES = ("chromium", "firefox", "webkit")
WIDTHS = (320, 375, 768)

MEASURE = """
() => {
  const doc = document.scrollingElement;
  const rows = [...document.querySelectorAll(".chart-scroll, .table-scroll")].map((el) => {
    const img = el.querySelector("img");
    const box = el.getBoundingClientRect();
    return { cls: String(el.className), tabIndex: el.tabIndex,
             role: el.getAttribute("role"), label: el.getAttribute("aria-label") || "",
             clientW: el.clientWidth, scrollW: el.scrollWidth,
             width: +box.width.toFixed(1),
             imgW: img ? +img.getBoundingClientRect().width.toFixed(1) : null };
  });
  return { overflow: doc.scrollWidth - doc.clientWidth,
           scrollWidth: doc.scrollWidth, clientWidth: doc.clientWidth,
           charts: rows.filter((r) => r.cls.indexOf("chart-scroll") !== -1),
           tables: rows.filter((r) => r.cls.indexOf("table-scroll") !== -1) };
}
"""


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


def _seed() -> None:
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    for index in range(6):  # đủ dữ liệu để dashboard vẽ 2 biểu đồ + 3 bảng
        db.send_message(an["id"], binh["id"], f"tin {index + 1:02d} để vẽ biểu đồ")
        db.send_message(binh["id"], an["id"], f"trả lời {index + 1:02d}")
    make_admin(an["id"])  # /dashboard chỉ mở cho ADMIN_EMAILS


@pytest.mark.parametrize("engine", ENGINES)
@pytest.mark.parametrize("width", WIDTHS)
def test_dashboard_scrolls_charts_and_tables_inside_their_own_frames(engine, width, live_server):
    _seed()
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    with sync_api.sync_playwright() as playwright:
        browser, page = _engine_page(playwright, engine)
        try:
            _login(page, live_server, "a@example.com")
            page.goto(f"{live_server}/dashboard")
            page.wait_for_load_state("load")
            page.set_viewport_size({"width": width, "height": 900})
            page.wait_for_timeout(250)
            measured = page.evaluate(MEASURE)

            assert len(measured["charts"]) == 2, (
                f"{engine} ở {width} px: phải có 2 khung biểu đồ (guard chống pass rỗng): "
                f"{measured}"
            )
            assert len(measured["tables"]) >= 3, measured
            assert measured["overflow"] <= 0, (
                f"{engine} ở {width} px: trang tràn ngang {measured['overflow']} px "
                f"(scrollWidth={measured['scrollWidth']}, clientWidth={measured['clientWidth']})"
            )
            for row in measured["charts"] + measured["tables"]:
                where = f"{engine} ở {width} px: {row['cls']} {row}"
                assert row["tabIndex"] == 0, f"khung cuộn phải vào được bằng Tab — {where}"
                assert row["role"] == "region", f"khung cuộn phải có role=region — {where}"
                assert row["label"].strip(), f"khung cuộn phải có aria-label — {where}"
            for row in measured["charts"]:
                assert row["imgW"] is not None and row["imgW"] >= 480, (
                    f"{engine} ở {width} px: biểu đồ phải rộng ≥ 480 px (không co còn ~{row['imgW']}): "
                    f"{row}"
                )
                if width == 768:  # đủ chỗ: không cần cuộn
                    assert row["scrollW"] <= row["clientW"] + 1, row
                else:
                    assert row["scrollW"] > row["clientW"], (
                        f"{engine} ở {width} px: khung biểu đồ phải cuộn ngang: {row}"
                    )

            # Cuộn bằng bàn phím: focus khung rồi bấm ArrowRight.
            narrow = next((r for r in measured["charts"] if r["scrollW"] > r["clientW"]), None)
            if narrow is not None:
                before = page.evaluate(
                    "() => { const el = document.querySelector('.chart-scroll');"
                    " el.focus(); return el.scrollLeft; }")
                assert page.evaluate("() => document.activeElement.className") == "chart-scroll", (
                    f"{engine} ở {width} px: khung biểu đồ không nhận focus"
                )
                # WebKit cuộn bằng phím theo kiểu "mượt": trên runner CI chậm, 120 ms chưa đủ
                # nên lần đầu đọc vẫn 0 (đã đỏ ở CI cho 375-webkit, cùng lúc 320-webkit xanh).
                # Bấm lại + chờ scrollLeft thay đổi tối đa ~3 s thay vì một mốc thời gian cứng.
                moved = before
                for attempt in range(2):
                    page.keyboard.press("ArrowRight")
                    for _ in range(6):
                        page.wait_for_timeout(250)
                        moved = page.evaluate(
                            "() => document.querySelector('.chart-scroll').scrollLeft")
                        if moved > before:
                            break
                    if moved > before:
                        break
                assert moved > before, (
                    f"{engine} ở {width} px: ArrowRight không cuộn khung biểu đồ "
                    f"({before} → {moved}) sau 2 lần bấm"
                )
        finally:
            browser.close()