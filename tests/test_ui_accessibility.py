"""Consumer-facing navigation, keyboard, preference and recovery checks in Chromium.

Colour contrast for all six themes remains covered by test_theme_contrast.py.
"""

import re

import pytest
from conftest import be_friends, make_user
from test_realtime_browser import _login, browser, live_server  # noqa: F401

import app as webapp
import db


@pytest.fixture
def expect():
    return pytest.importorskip("playwright.sync_api", exc_type=ImportError).expect


@pytest.fixture
def conversation():
    me = {**make_user("ui@example.com", "Nguyễn An"), "email": "ui@example.com"}
    peer = {**make_user("ui-peer@example.com", "Trần Bình"), "email": "ui-peer@example.com"}
    be_friends(me["id"], peer["id"])
    message_ids = [
        db.send_message(me["id"], peer["id"], "Lời chào đầu tiên"),
        db.send_message(peer["id"], me["id"], "Chào bạn, cùng luyện tiếng Anh nhé"),
        db.send_message(me["id"], peer["id"], "Hẹn gặp bạn vào buổi tối"),
    ]
    return me, peer, message_ids


@pytest.fixture
def page(browser):
    context = browser.new_context(viewport={"width": 390, "height": 844})
    try:
        yield context.new_page()
    finally:
        context.close()


def _open_chat(page, base, conversation):
    me, peer, _ = conversation
    _login(page, base, me["email"])
    page.goto(f"{base}/chat/{peer['id']}")
    # Module scripts run after parsing: this observable state means handlers are mounted.
    page.wait_for_function(
        "() => document.getElementById('load-more').getAttribute('aria-busy') === 'false'"
    )


def _assert_no_horizontal_overflow(page):
    measured = page.evaluate(
        """() => ({width: document.documentElement.clientWidth,
                    scrollWidth: document.scrollingElement.scrollWidth})"""
    )
    assert measured["scrollWidth"] <= measured["width"], measured


@pytest.mark.parametrize("width", [320, 390, 1440])
def test_signed_out_navigation_remains_available(page, live_server, expect, width):
    page.set_viewport_size({"width": width, "height": 844})
    page.goto(f"{live_server}/login")
    navigation = page.get_by_role("navigation")
    expect(navigation).to_have_count(1)
    expect(navigation).to_be_visible()
    expect(navigation.get_by_role("link", name="Đăng nhập", exact=True)).to_be_visible()
    navigation.get_by_role("link", name="Đăng ký", exact=True).click()
    expect(page).to_have_url(f"{live_server}/signup")
    expect(page.get_by_role("heading", level=1, name="Tạo tài khoản")).to_be_visible()
    _assert_no_horizontal_overflow(page)


@pytest.mark.parametrize("width,height", [(320, 568), (390, 844), (1440, 900)])
def test_navigation_and_headings_at_mobile_and_desktop_sizes(
    page, live_server, conversation, expect, width, height
):
    me, peer, _ = conversation
    page.set_viewport_size({"width": width, "height": height})
    _login(page, live_server, me["email"])
    mobile = width < 761
    desktop_nav = page.get_by_role("navigation", name="Điều hướng chính", exact=True)
    mobile_nav = page.get_by_role("navigation", name="Điều hướng chính (di động)")
    active_nav = mobile_nav if mobile else desktop_nav
    inactive_nav = desktop_nav if mobile else mobile_nav
    destinations = [
        ("/", "Trang chủ", "Bạn bè của bạn"),
        ("/inbox", "Trò chuyện", "Trò chuyện"),
        ("/friends", "Bạn bè", "Bạn bè của bạn"),
        ("/search", "Tìm bạn", "Tìm người dùng"),
        ("/notifications", "Thông báo", "Thông báo"),
    ]
    for path, label, heading in destinations:
        active_nav.get_by_role("link", name=re.compile(r"^" + re.escape(label) + r"(?:\s*\d+)?$")).click()
        expect(page).to_have_url(f"{live_server}{path}")
        expect(active_nav).to_be_visible()
        expect(inactive_nav).to_be_hidden()
        expect(active_nav.get_by_role("link")).to_have_count(len(destinations))
        current = active_nav.locator('[aria-current="page"]')
        expect(current).to_have_count(1)
        expect(current).to_have_accessible_name(re.compile(r"^" + re.escape(label) + r"(?:\s*\d+)?$"))
        expect(page.get_by_role("heading", level=1, name=re.compile(heading))).to_be_visible()
        _assert_no_horizontal_overflow(page)

        if mobile:
            # Every destination stays inside the viewport and offers a full touch target.
            for link in active_nav.get_by_role("link").all():
                box = link.bounding_box()
                assert box is not None
                assert box["width"] >= 44 and box["height"] >= 44, box
                assert box["x"] >= 0 and box["x"] + box["width"] <= width + 0.5, box
                assert box["y"] >= 0 and box["y"] + box["height"] <= height + 0.5, box
            # The final content can be scrolled fully above the fixed tabs.
            last_panel = page.locator("main > section").last
            last_panel.scroll_into_view_if_needed()
            page.evaluate("() => window.scrollTo(0, document.scrollingElement.scrollHeight)")
            panel_box = last_panel.bounding_box()
            tab_box = mobile_nav.bounding_box()
            assert panel_box is not None and tab_box is not None
            assert panel_box["y"] + panel_box["height"] <= tab_box["y"] + 0.5, (
                panel_box, tab_box
            )

    expect(page.get_by_role("heading", level=1)).to_have_count(1)
    for section in ("Lời mời kết bạn", "Lời mời đã gửi", "Kết nối mới"):
        expect(page.get_by_role("heading", level=2, name=re.compile(section))).to_be_visible()

    page.goto(f"{live_server}/chat/{peer['id']}")
    expect(page.get_by_role("heading", level=1, name=peer["full_name"], exact=True)).to_be_visible()
    expect(page.get_by_role("heading", level=1)).to_have_count(1)
    expect(active_nav.locator('[aria-current="page"]')).to_have_accessible_name(re.compile(r"^Trò chuyện(?:\s*\d+)?$"))
    _assert_no_horizontal_overflow(page)
    composer = page.locator("#chat-form").bounding_box()
    assert composer is not None
    bottom = mobile_nav.bounding_box()["y"] if mobile else height
    assert composer["y"] >= 0 and composer["y"] + composer["height"] <= bottom + 0.5, (
        composer, bottom
    )


def _send_live_message(page, expect):
    text = "Tin nhắn mới để thao tác bằng bàn phím"
    page.locator("#chat-input").fill(text)
    page.locator("#chat-input").press("Enter")
    bubble = page.get_by_role("listitem").filter(has=page.get_by_text(text, exact=True))
    expect(bubble).to_have_count(1)
    expect(bubble).to_have_attribute("data-deleted", "0")
    expect(bubble).to_have_attribute("data-id", re.compile(r"^[1-9]\d*$"))
    return bubble


@pytest.mark.parametrize("open_key", ["Enter", "Space"])
def test_live_bubble_keyboard_opens_moves_wraps_and_returns_focus(
    page, live_server, conversation, expect, open_key
):
    _open_chat(page, live_server, conversation)
    bubble = _send_live_message(page, expect)
    reply = bubble.get_by_role("button", name="Trả lời", exact=True)
    reaction = bubble.get_by_role("button", name="Cảm xúc", exact=True)
    last_action = bubble.get_by_role("button", name="Thu hồi", exact=True)
    bubble.focus()
    bubble.press(open_key)
    expect(reply).to_be_focused()
    page.keyboard.press("ArrowRight")
    expect(reaction).to_be_focused()
    page.keyboard.press("ArrowLeft")
    expect(reply).to_be_focused()
    page.keyboard.press("ArrowLeft")
    expect(last_action).to_be_focused()
    page.keyboard.press("ArrowRight")
    expect(reply).to_be_focused()
    page.keyboard.press("End")
    expect(last_action).to_be_focused()
    page.keyboard.press("Home")
    expect(reply).to_be_focused()
    page.keyboard.press("Escape")
    expect(bubble).to_be_focused()

    # Opening the controls also makes the actual action usable without a mouse.
    bubble.press(open_key)
    page.keyboard.press("Enter")
    expect(page.locator("#compose-banner")).to_be_visible()
    expect(page.locator("#banner-text")).to_contain_text("Tin nhắn mới để thao tác bằng bàn phím")
    expect(page.locator("#chat-input")).to_be_focused()


def test_history_and_live_bubbles_each_have_one_tab_stop(
    page, live_server, conversation, expect
):
    _open_chat(page, live_server, conversation)
    live = _send_live_message(page, expect)
    bubbles = page.get_by_role("list", name="Danh sách tin nhắn").get_by_role("listitem")
    expect(bubbles).to_have_count(len(conversation[2]) + 1)
    for bubble in bubbles.all():
        expect(bubble).to_have_attribute("tabindex", "0")
        assert bubble.evaluate(
            """node => [...node.querySelectorAll('button, a[href], input, textarea, select, [tabindex]')]
                       .every(control => control.tabIndex < 0)"""
        ), "A message action adds an unwanted stop to the conversation's Tab sequence"
    bubbles.first.focus()
    for bubble in bubbles.all()[1:]:
        page.keyboard.press("Tab")
        expect(bubble).to_be_focused()
    page.keyboard.press("Shift+Tab")
    expect(bubbles.nth(2)).to_be_focused()
    page.keyboard.press("Tab")
    expect(live).to_be_focused()


@pytest.mark.parametrize("scheme,theme", [("light", "light"), ("dark", "coffee")])
def test_system_theme_without_a_saved_preference(page, live_server, expect, scheme, theme):
    page.emulate_media(color_scheme=scheme)
    page.goto(f"{live_server}/login")
    expect(page.locator("html")).to_have_attribute("data-theme", theme)
    assert page.evaluate("() => localStorage.getItem('webchat-theme')") is None
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", theme)


@pytest.mark.parametrize("scheme,choice", [("light", "coffee"), ("dark", "light")])
def test_explicit_theme_choice_survives_reload_and_system_changes(
    page, live_server, conversation, expect, scheme, choice
):
    page.emulate_media(color_scheme=scheme)
    _login(page, live_server, conversation[0]["email"])
    page.get_by_title("Đổi giao diện", exact=True).click()
    page.locator(f'.theme-item[data-theme-name="{choice}"]').click()
    expect(page.locator("html")).to_have_attribute("data-theme", choice)
    assert page.evaluate("() => localStorage.getItem('webchat-theme')") == choice
    expect(page.locator("#theme-menu")).to_be_hidden()
    page.get_by_title("Đổi giao diện", exact=True).click()
    expect(page.get_by_title("Đổi giao diện", exact=True)).to_have_attribute("aria-expanded", "true")
    page.keyboard.press("Escape")
    expect(page.locator("#theme-menu")).to_be_hidden()
    expect(page.get_by_title("Đổi giao diện", exact=True)).to_be_focused()
    expect(page.get_by_title("Đổi giao diện", exact=True)).to_have_attribute("aria-expanded", "false")
    page.reload()
    expect(page.locator("html")).to_have_attribute("data-theme", choice)
    page.emulate_media(color_scheme="dark" if scheme == "light" else "light")
    expect(page.locator("html")).to_have_attribute("data-theme", choice)
    page.emulate_media(color_scheme=scheme)
    page.goto(f"{live_server}/friends")
    expect(page.locator("html")).to_have_attribute("data-theme", choice)


def test_reduced_motion_disables_chat_action_transitions(page, live_server, conversation, expect):
    page.emulate_media(reduced_motion="reduce")
    _open_chat(page, live_server, conversation)
    bubble = page.get_by_role("listitem").first
    bubble.focus()
    expect(bubble.get_by_role("button", name="Trả lời", exact=True)).to_be_visible()
    styles = bubble.locator(".msg-actions").evaluate(
        """node => {
            const style = getComputedStyle(node);
            return {transition: style.transitionDuration, animation: style.animationDuration,
                    scroll: getComputedStyle(document.getElementById('messages')).scrollBehavior};
        }"""
    )
    for property_name in ("transition", "animation"):
        assert all(float(value.strip().removesuffix("s")) <= 0.0001
                   for value in styles[property_name].split(",")), styles
    assert styles["scroll"] == "auto", styles


def test_browser_offline_banner_announces_disconnect_and_recovers(
    page, live_server, conversation, expect
):
    _open_chat(page, live_server, conversation)
    banner = page.get_by_role("status").filter(has_text="Mất kết nối mạng")
    expect(banner).to_be_hidden()
    try:
        page.context.set_offline(True)
        expect(banner).to_be_visible()
        expect(banner).to_contain_text("Mất kết nối mạng")
        page.context.set_offline(False)
        expect(banner).to_be_hidden()
        # Online recovery leaves the composer functional against the real server.
        _send_live_message(page, expect)
    finally:
        page.context.set_offline(False)


def test_incoming_messages_announce_without_taking_composer_focus(
    page, browser, live_server, conversation, expect
):
    _open_chat(page, live_server, conversation)
    live = page.locator("#chat-live")
    expect(live).to_have_attribute("role", "status")
    expect(live).to_have_attribute("aria-live", "polite")
    expect(live).to_have_text("")
    composer = page.locator("#chat-input")
    composer.fill("Đang soạn dở câu trả lời")
    context = browser.new_context(viewport={"width": 390, "height": 844})
    try:
        peer_page = context.new_page()
        me, peer, _ = conversation
        _open_chat(peer_page, live_server, (peer, me, []))
        _send_live_message(peer_page, expect)
        expect(page.get_by_role("listitem").filter(
            has=page.get_by_text("Tin nhắn mới để thao tác bằng bàn phím", exact=True)
        )).to_have_count(1)
        expect(live).to_have_text("Tin nhắn mới: Tin nhắn mới để thao tác bằng bàn phím")
        expect(composer).to_be_focused()
        expect(composer).to_have_value("Đang soạn dở câu trả lời")
    finally:
        context.close()


def test_reaction_updates_preserve_bubble_and_action_focus(
    page, browser, live_server, conversation, expect
):
    _open_chat(page, live_server, conversation)
    bubble = _send_live_message(page, expect)
    reaction_action = bubble.get_by_role("button", name="Cảm xúc", exact=True)
    reaction_action.focus()
    context = browser.new_context(viewport={"width": 390, "height": 844})
    try:
        peer_page = context.new_page()
        me, peer, _ = conversation
        _open_chat(peer_page, live_server, (peer, me, []))
        peer_bubble = peer_page.get_by_role("listitem").filter(
            has=peer_page.get_by_text("Tin nhắn mới để thao tác bằng bàn phím", exact=True)
        )
        peer_bubble.get_by_role("button", name="Cảm xúc", exact=True).click()
        peer_bubble.locator(".pick-emoji").first.click()
        expect(bubble.locator(".reaction-chip")).to_have_count(1)
        expect(reaction_action).to_be_focused()
        bubble.focus()
        peer_bubble.locator(".reaction-chip").click()
        expect(bubble.locator(".reaction-chip")).to_have_count(0)
        expect(bubble).to_be_focused()
    finally:
        context.close()


@pytest.mark.parametrize("failure", ["http", "network"])
def test_load_more_reports_busy_and_can_retry_after_failure(
    page, live_server, conversation, expect, failure
):
    me, peer, initial_ids = conversation
    for index in range(webapp.CHAT_PAGE_SIZE):
        db.send_message(me["id"], peer["id"], f"Tin lịch sử {index:02d}")
    _open_chat(page, live_server, conversation)
    load_more = page.get_by_role("button", name="Tải tin cũ hơn", exact=True)
    expect(load_more).to_be_visible()
    bubbles = page.get_by_role("list", name="Danh sách tin nhắn").get_by_role("listitem")
    expect(bubbles).to_have_count(webapp.CHAT_PAGE_SIZE)
    oldest = page.locator(f'.msg[data-id="{initial_ids[0]}"]')
    expect(oldest).to_have_count(0)

    attempts = []

    def intercept_history(route):
        # Assert the transient UI while this actual request is held by Playwright.
        expect(page.locator("#load-more")).to_have_attribute("aria-busy", "true")
        expect(page.locator("#load-more")).to_be_disabled()
        expect(page.locator("#load-more")).to_have_text("Đang tải…")
        expect(page.locator("#messages")).to_have_attribute("aria-busy", "true")
        expect(page.locator("#chat-loading")).to_be_visible()
        attempts.append(route.request.url)
        if len(attempts) == 1:
            if failure == "http":
                route.fulfill(status=503, json={"error": "Không tải được tin cũ, hãy thử lại"})
            else:
                route.abort("failed")
        else:
            response = route.fetch()
            assert response.ok
            route.fulfill(response=response)

    page.route(f"**/api/messages/{peer['id']}?before=*", intercept_history)
    load_more.click()
    expect(page.get_by_role("alert")).to_be_visible()
    expect(load_more).to_have_attribute("aria-busy", "false")
    expect(load_more).to_be_enabled()
    expect(page.locator("#messages")).to_have_attribute("aria-busy", "false")
    expect(page.locator("#chat-loading")).to_be_hidden()
    expect(bubbles).to_have_count(webapp.CHAT_PAGE_SIZE)
    assert len(attempts) == 1

    load_more.click()
    expect(oldest).to_be_visible()
    assert len(attempts) == 2
    expect(bubbles).to_have_count(webapp.CHAT_PAGE_SIZE + len(initial_ids))
    expect(bubbles.first).to_have_attribute("data-id", str(initial_ids[0]))
    expect(page.locator("#load-more")).to_have_attribute("aria-busy", "false")
    expect(page.locator("#load-more")).to_be_hidden()
