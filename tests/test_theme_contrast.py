"""Tương phản chữ/nền theo WCAG ở **cả 6 theme** — đo computed style trong trình duyệt thật.

Ngưỡng (WCAG 2.1 SC 1.4.3): chữ thường **4.5:1**; chữ lớn **3:1** (≥ 24 px, hoặc ≥ 18,66 px với
`font-weight ≥ 700`). Công thức: đổi sRGB sang linear, `(L1 + 0,05) / (L2 + 0,05)`.

Vì sao cần test này: bản đo 2026-12-02 (main = `06a3420`) tìm thấy 150–644 cặp dưới ngưỡng mỗi
theme, tất cả quy về 5 nhóm biến:
- `.btn.danger` / `#unread-badge` / `#notif-badge` / `.unread-pill`: chữ trắng trên `--error`
  (coffee/dark/forest 2,77:1; sunset 2,69:1; dracula 3,14:1);
- `.btn.ghost` / link: `--accent` làm chữ trên nền trang (dark 3,14–3,47:1; coffee 4,29; light 4,30);
- `.msg-me .meta` (alpha .75) và `.reply-quote` (alpha .9): chữ `--accent-fg` trên `--accent`
  (light 3,46; dark 3,08);
- light theme: `--muted` trên `--surface-2` 4,32:1, `--success` 3,30:1, `--warning` 3,19:1;
- dark theme: nút/nav dùng `--accent-fg` trên `--accent` 4,23:1.

Sửa bằng biến màu của từng theme (xem khối `:root` + `[data-theme=…]`); test này canh lại toàn
bộ. Chạy một engine (Chromium) là đủ: màu lấy từ CSS variable, không phụ thuộc engine; máy thiếu
Playwright/Chromium thì skip.
"""

import json

import pytest
from conftest import be_friends, make_admin, make_user

import db
from test_realtime_browser import live_server  # noqa: F401  (app thật, module scope)

PASSWORD = "matkhau123"
THEMES = ("coffee", "light", "dark", "forest", "dracula", "sunset")
PAGES = ("/", "/friends", "/chat/{peer}", "/dashboard")

INIT_THEME = "try { localStorage.setItem('webchat-theme', %s); } catch (e) {}"

# Mọi phần tử có text node trực tiếp: màu chữ, nền hiệu dụng (đi lên tổ tiên, trộn alpha), cỡ chữ.
COLLECT = """
() => {
  const parse = (c) => {
    const m = /rgba?\\(([^)]+)\\)/.exec(c);
    if (!m) return null;
    const p = m[1].split(",").map((v) => parseFloat(v));
    return { r: p[0], g: p[1], b: p[2], a: p.length > 3 ? p[3] : 1 };
  };
  const over = (fg, bg) => ({ r: fg.r * fg.a + bg.r * (1 - fg.a),
                              g: fg.g * fg.a + bg.g * (1 - fg.a),
                              b: fg.b * fg.a + bg.b * (1 - fg.a), a: 1 });
  const bgOf = (el) => {
    let node = el, acc = null;
    while (node && node.nodeType === 1) {
      const own = parse(getComputedStyle(node).backgroundColor);
      if (own && own.a > 0) { acc = acc ? over(acc, own) : own; if (acc.a >= 0.999) return acc; }
      node = node.parentElement;
    }
    return acc || { r: 255, g: 255, b: 255, a: 1 };
  };
  const opacityOf = (el) => {
    let o = 1, node = el;
    while (node && node.nodeType === 1) {
      o *= parseFloat(getComputedStyle(node).opacity || "1");
      node = node.parentElement;
    }
    return o;
  };
  const label = (el) => el.tagName.toLowerCase()
    + (el.id ? "#" + el.id : "")
    + (el.className ? "." + String(el.className).trim().split(/\\s+/).slice(0, 3).join(".") : "");
  const hasOwnText = (el) => [...el.childNodes].some(
    (n) => n.nodeType === 3 && n.textContent.trim().length > 0);
  const out = [];
  for (const el of document.querySelectorAll("body *")) {
    if (!hasOwnText(el)) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || cs.display === "none") continue;
    const box = el.getBoundingClientRect();
    if (box.width < 1 || box.height < 1) continue;
    const fg = parse(cs.color);
    if (!fg) continue;
    const bg = bgOf(el);
    out.push({ sel: label(el),
               text: (el.textContent || "").replace(/\\s+/g, " ").trim().slice(0, 24),
               fg: [fg.r, fg.g, fg.b], bg: [bg.r, bg.g, bg.b],
               alpha: opacityOf(el) * fg.a, size: parseFloat(cs.fontSize),
               weight: parseInt(cs.fontWeight, 10) || 400 });
  }
  return out;
}
"""


def _lin(value: float) -> float:
    value /= 255.0
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


def _luminance(rgb) -> float:
    r, g, b = (_lin(c) for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _ratio(fg, bg) -> float:
    hi, lo = sorted((_luminance(fg), _luminance(bg)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def _need(row: dict) -> float:
    large = row["size"] >= 24 or (row["size"] >= 18.66 and row["weight"] >= 700)
    return 3.0 if large else 4.5


def _seed() -> dict:
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    pair = (an["id"], binh["id"])
    db.send_message(*pair, "Tin nhắn thường để đo màu chữ trên bong bóng.")
    edited = db.send_message(*pair, "Tin này sẽ được sửa nội dung.")
    assert db.edit_message(an["id"], binh["id"], edited, "Tin đã sửa — hiện dấu “đã chỉnh sửa”.")
    recalled = db.send_message(binh["id"], an["id"], "Tin này sẽ bị thu hồi.")
    assert db.delete_message(binh["id"], an["id"], recalled)
    pinned = db.send_message(an["id"], binh["id"], "Tin được ghim để đo thanh “Đã ghim”.")
    assert db.set_pinned(an["id"], binh["id"], pinned, True)
    db.send_message(binh["id"], an["id"], "Tin chưa đọc để hiện huy hiệu trên thanh điều hướng.")
    make_admin(an["id"])  # /dashboard chỉ mở cho ADMIN_EMAILS
    return binh


def _login(page, base: str, email: str) -> None:
    page.goto(f"{base}/login")
    page.fill("input[name=email]", email)
    page.fill("input[name=password]", PASSWORD)
    page.click("button[type=submit]")
    page.wait_for_url(f"{base}/", wait_until="load")


@pytest.mark.parametrize("theme", THEMES)
def test_text_contrast_meets_wcag_in_every_theme(theme, live_server):
    """Mọi cặp chữ/nền đạt 4,5:1 (chữ lớn 3:1) ở theme đang xét."""
    sync_api = pytest.importorskip("playwright.sync_api", exc_type=ImportError)
    binh = _seed()
    init = INIT_THEME % json.dumps(theme)
    rows: list = []
    with sync_api.sync_playwright() as playwright:
        try:
            browser = playwright.chromium.launch()
        except sync_api.Error as exc:  # Chromium chưa cài trên máy này
            pytest.skip(f"không mở được chromium cho Playwright: {exc}")
        try:
            context = browser.new_context(viewport={"width": 1280, "height": 900})
            context.add_init_script(script=init)
            page = context.new_page()
            _login(page, live_server, "a@example.com")
            for path in PAGES:
                page.goto(live_server + path.format(peer=binh["id"]))
                page.wait_for_load_state("load")
                page.wait_for_timeout(150)
                rows.extend(page.evaluate(COLLECT))
            context.close()

            anon = browser.new_context(viewport={"width": 1280, "height": 900})
            anon.add_init_script(script=init)
            page = anon.new_page()
            page.goto(f"{live_server}/login")
            page.wait_for_load_state("load")
            rows.extend(page.evaluate(COLLECT))
            anon.close()
        finally:
            browser.close()

    selectors = {row["sel"] for row in rows}
    # Phần tử có `opacity` hiệu dụng = 0 (ví dụ `.msg-actions` khi `@media (hover: none)` không
    # khớp) không được vẽ ra ⇒ không có yêu cầu tương phản. Chromium trên runner CI báo
    # `hover: hover` còn máy local báo `hover: none`, nên nếu không lọc thì test phụ thuộc môi
    # trường (đã gặp trên CI: 18 cặp `button.mini.act-*` alpha=0.00 bị tính là vi phạm). Mọi chữ
    # chỉ mờ một phần (`.msg-me .meta` .9) vẫn bị kiểm.
    visible = [row for row in rows if row["alpha"] > 0]
    assert len(visible) >= 120, (
        f"{theme}: chỉ đo được {len(visible)} cặp chữ hiển thị trong {len(rows)} cặp — "
        f"guard chống pass rỗng"
    )
    assert any("btn.danger" in sel for sel in selectors), f"{theme}: không thấy .btn.danger"
    assert any("badge" in sel for sel in selectors), f"{theme}: không thấy .badge"

    failures = []
    for row in visible:
        alpha = row["alpha"]
        fg = [row["fg"][i] * alpha + row["bg"][i] * (1 - alpha) for i in range(3)]
        ratio = _ratio(fg, row["bg"])
        need = _need(row)
        if ratio < need - 1e-9:
            failures.append(
                f'{row["sel"]} “{row["text"]}” {ratio:.2f} < {need} '
                f'(fg={list(map(round, row["fg"]))} bg={list(map(round, row["bg"]))} '
                f"alpha={alpha:.2f} size={row['size']})"
            )
    assert not failures, (
        f"theme {theme}: {len(failures)}/{len(visible)} cặp chữ/nền dưới ngưỡng WCAG "
        f"(4.5:1 chữ thường, 3:1 chữ lớn):\n" + "\n".join(failures[:10])
    )