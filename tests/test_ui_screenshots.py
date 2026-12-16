"""Capture real pages and interaction states with deterministic database fixtures.

UI_SCREENSHOT_DIR=docs/screenshots/after pytest tests/test_ui_screenshots.py -q
Default output uses pytest's temporary directory; historical before images are never overwritten.
"""

from datetime import datetime
import json
import os
from pathlib import Path

import pytest
from conftest import be_friends, make_admin, make_user
from playwright.sync_api import expect
from test_images_browser import _png_bytes
from test_realtime_browser import _login, browser, live_server  # noqa: F401

import db

pytestmark = pytest.mark.usefixtures("browser", "live_server")


@pytest.mark.parametrize("size", ["desktop", "mobile"])
def test_capture_pages_and_chat_states(browser, live_server, monkeypatch, tmp_path, size):  # noqa: F811
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "uploads"))
    alice = make_user("a@example.com", "Nguyễn Thị An")
    bob = make_user("b@example.com", "Trần Văn Bình")
    empty = make_user("empty@example.com", "Đỗ Văn Phong")
    carol = make_user("carol@example.com", "Lê Thị Chi")
    blocked = make_user("blocked@example.com", "Phạm Văn Dũng")
    be_friends(alice["id"], bob["id"])
    be_friends(alice["id"], empty["id"])
    db.send_friend_request(carol["id"], alice["id"])
    db.block_user(alice["id"], blocked["id"])
    make_admin(alice["id"])
    first = db.send_message(bob["id"], alice["id"], "Chào An! Cuối tuần cùng luyện tiếng Anh nhé?")
    db.send_message(alice["id"], bob["id"], "Được chứ! Mình sẽ chuẩn bị chủ đề du lịch.", reply_to_id=first)
    edited = db.send_message(alice["id"], bob["id"], "Hẹn bạn lúc 9 giờ.")
    db.edit_message(alice["id"], bob["id"], edited, "Hẹn bạn lúc 9 giờ sáng thứ Bảy.")
    db.set_pinned(alice["id"], bob["id"], edited, True)
    db.set_reaction(bob["id"], alice["id"], edited, "👍")
    recalled = db.send_message(bob["id"], alice["id"], "Tin nháp đã thu hồi")
    db.delete_message(bob["id"], alice["id"], recalled)
    for index in range(48):
        sender, recipient = (alice, bob) if index % 2 else (bob, alice)
        db.send_message(sender["id"], recipient["id"], f"Luyện hội thoại {index + 1:02d}: kể về chuyến đi yêu thích.")
    # Keep message dates fixed so captures do not depend on the local clock.
    with db.connection_scope() as conn, conn.cursor() as cur:
        cur.execute("UPDATE messages SET created_at = %s", (datetime(2026, 12, 1, 9, 30),))
        conn.commit()

    output = Path(os.environ.get("UI_SCREENSHOT_DIR", str(tmp_path / "screenshots")))
    output.mkdir(parents=True, exist_ok=True)
    viewport = {"width": 1440, "height": 900} if size == "desktop" else {"width": 390, "height": 844}
    context = browser.new_context(viewport=viewport, color_scheme="dark", reduced_motion="reduce")
    context.add_init_script("localStorage.setItem('webchat-theme', 'coffee')")
    page = context.new_page()
    errors = []
    page.on("pageerror", lambda error: errors.append(str(error)))

    def capture(name):
        expect(page.locator("h1")).to_have_count(1)
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), name
        page.screenshot(path=str(output / f"{size}-{name}.png"), animations="disabled")

    try:
        page.goto(live_server + "/login")
        capture("01-login")
        page.goto(live_server + "/signup")
        capture("02-signup")
        _login(page, live_server, "a@example.com")
        capture("03-home")
        paths = [
            ("04-inbox", "/inbox"), ("05-friends", "/friends"),
            ("06-search", "/search?q=Trần"), ("07-notifications", "/notifications"),
            ("09-chat-empty", f"/chat/{empty['id']}"), ("10-profile", "/profile"),
            ("11-blocked", "/blocked"), ("12-password", "/password"),
            ("30-dashboard", "/dashboard?start_date=2026-12-01&end_date=2026-12-01"),
        ]
        for name, path in paths:
            page.goto(live_server + path)
            capture(name)
        page.goto(f"{live_server}/chat/{bob['id']}")
        expect(page.locator("#chat-connection")).to_have_text("Đã kết nối trực tiếp")
        capture("08-chat-bob")
        metrics = page.evaluate("""() => ({
            viewport: {width: innerWidth, height: innerHeight},
            topbarHeight: document.querySelector('.topbar').getBoundingClientRect().height,
            tabbarHeight: document.querySelector('.tabbar').getBoundingClientRect().height,
            horizontalOverflow: document.scrollingElement.scrollWidth - document.documentElement.clientWidth,
            messageCount: document.querySelectorAll('.msg[data-id]').length,
            actionTabStops: [...document.querySelectorAll('.msg-actions button')].filter(n => n.tabIndex >= 0).length,
            liveRegions: document.querySelectorAll('[aria-live]').length
        })""")
        (output / f"{size}-metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")

        def capture_loading(route):
            expect(page.locator("#messages")).to_have_attribute("aria-busy", "true")
            expect(page.locator("#chat-loading")).to_be_visible()
            capture("25-loading-history")
            route.fulfill(response=route.fetch())

        history_url = f"**/api/messages/{bob['id']}?before=*"
        page.route(history_url, capture_loading)
        page.locator("#load-more").click()
        expect(page.locator("#messages")).to_have_attribute("aria-busy", "false")
        page.unroute(history_url)
        last = page.locator(".msg[data-id]").last
        last.locator(".act-reply").click()
        expect(page.locator("#compose-banner")).to_be_visible()
        capture("22-reply-open")
        page.locator("#banner-cancel").click()
        last.locator(".act-react").click()
        expect(page.locator(".reaction-picker")).to_be_visible()
        capture("23-reaction-picker")
        last.locator(".act-react").click()
        page.set_input_files("#image-input", {"name": "voyage.png", "mimeType": "image/png", "buffer": _png_bytes(480, 320)})
        image = page.locator("img.msg-image").last
        expect(image).to_be_visible()
        page.wait_for_function("() => { const i = document.querySelector('img.msg-image'); return i && i.naturalWidth === 480; }")
        expect(image).to_have_attribute("tabindex", "-1")
        image.locator("..").focus()
        page.keyboard.press("Enter")
        expect(image).to_be_focused()
        page.keyboard.press("Enter")
        expect(page.locator(".lightbox")).to_be_visible()
        capture("21-lightbox")
        page.keyboard.press("Escape")
        # Fail a real image request; retry must use the existing UI and restore it.
        context.route("**/media/*", lambda route: route.abort())
        page.reload()
        expect(page.locator(".msg-image-error")).to_be_visible()
        capture("20-chat-attachment-failed")
        context.unroute("**/media/*")
        page.locator(".msg-image-retry").click()
        expect(page.locator(".msg-image-error")).to_have_count(0)
        for theme in ("light", "dark", "dracula", "sunset", "forest"):
            page.locator("#theme-btn").click()
            page.locator(f'[data-theme-name="{theme}"]').click()
            expect(page.locator("html")).to_have_attribute("data-theme", theme)
            capture(f"theme-{theme}-chat")
        context.set_offline(True)
        expect(page.locator("#offline-banner")).to_be_visible()
        page.locator("#chat-input").fill("Tin nhắn được giữ lại khi mất mạng")
        page.locator("#send-btn").click()
        expect(page.locator(".msg.failed")).to_be_visible()
        capture("24-offline-send-failed")
        context.set_offline(False)
        page.locator(".act-retry").click()
        expect(page.locator(".msg.failed")).to_have_count(0)
        page.get_by_title("Đăng xuất", exact=True).click()
        page.wait_for_url(f"{live_server}/login")
        page.locator('input[name="email"]').fill("a@example.com")
        page.locator('input[name="password"]').fill("incorrect-password")
        page.locator('button[type="submit"]').click()
        expect(page.locator(".flash-error")).to_be_visible()
        capture("26-login-error")
        page.goto(live_server + "/signup")
        page.locator('input[name="full_name"]').fill("Người học mới")
        page.locator('input[name="email"]').fill("new-learner@example.com")
        page.locator('input[name="password"]').fill("matkhau123")
        page.locator('input[name="password2"]').fill("matkhau123")
        page.locator('button[type="submit"]').click()
        page.wait_for_url(f"{live_server}/onboarding")
        capture("13-onboarding")
        assert not errors, errors
    finally:
        context.close()
