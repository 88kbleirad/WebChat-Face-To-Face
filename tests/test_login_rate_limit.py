"""Test giới hạn đăng nhập sai: 5 lần / 10 phút theo (email + IP)."""

import re

import pytest
from conftest import make_user

import app as webapp

CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
PASSWORD = "matkhau123"
EMAIL = "an@example.com"


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def _clean_login_failures():
    webapp._login_failures.clear()
    yield
    webapp._login_failures.clear()


def _csrf(client) -> str:
    """Token CSRF hiện tại: lấy từ /login (khách) hoặc trang chủ (đã đăng nhập)."""
    for path in ("/login", "/"):
        match = CSRF_RE.search(client.get(path).get_data(as_text=True))
        if match:
            return match.group(1)
    raise AssertionError("không tìm thấy CSRF token")


def _attempt(client, email=EMAIL, password="sai-mat-khau", ip="203.0.113.7"):
    token = _csrf(client)
    return client.post(
        "/login",
        data={"email": email, "password": password, "csrf_token": token},
        environ_overrides={"REMOTE_ADDR": ip},
    )


def test_blocks_after_five_failed_attempts(client):
    make_user(EMAIL, "Nguyễn Văn An")

    for _ in range(5):
        assert _attempt(client).status_code == 401

    resp = _attempt(client)
    assert resp.status_code == 429
    assert "quá nhiều" in resp.get_data(as_text=True).lower()

    # đúng mật khẩu vẫn bị chặn trong cửa sổ 10 phút
    assert _attempt(client, password=PASSWORD).status_code == 429


def test_successful_login_resets_the_counter(client):
    make_user(EMAIL, "Nguyễn Văn An")

    for _ in range(4):
        assert _attempt(client).status_code == 401
    assert _attempt(client, password=PASSWORD).status_code == 302

    # sau khi đăng nhập đúng, được phép sai lại 5 lần nữa
    for _ in range(5):
        assert _attempt(client).status_code == 401
    assert _attempt(client).status_code == 429


def test_limit_is_per_email_and_ip(client):
    make_user(EMAIL, "Nguyễn Văn An")
    make_user("binh@example.com", "Trần Thị Bình")

    for _ in range(5):
        assert _attempt(client).status_code == 401

    # email khác từ cùng IP: chưa bị chặn
    assert _attempt(client, email="binh@example.com").status_code == 401
    # cùng email từ IP khác: chưa bị chặn
    assert _attempt(client, ip="198.51.100.9").status_code == 401
    # đúng cặp (email, IP) đã sai 5 lần: bị chặn
    assert _attempt(client).status_code == 429


def test_limit_window_expires(client, monkeypatch):
    make_user(EMAIL, "Nguyễn Văn An")
    clock = {"now": 1_000.0}
    monkeypatch.setattr(webapp, "_now", lambda: clock["now"])

    for _ in range(5):
        assert _attempt(client).status_code == 401
    assert _attempt(client).status_code == 429

    clock["now"] += webapp.LOGIN_WINDOW_SECONDS + 1
    assert _attempt(client, password=PASSWORD).status_code == 302


def test_unknown_email_is_limited_the_same_way(client):
    """Không lộ email có tồn tại hay không: email lạ cũng bị chặn y hệt."""
    for _ in range(5):
        assert _attempt(client, email="khong-ton-tai@example.com").status_code == 401
    assert _attempt(client, email="khong-ton-tai@example.com").status_code == 429


def test_failure_map_stays_bounded_when_emails_change(client, monkeypatch):
    """Dội email lạ liên tục không được làm bộ đếm phình vô hạn (trần bộ nhớ phải giữ)."""
    monkeypatch.setattr(webapp, "MAX_TRACKED_LOGIN_FAILURES", 5)

    for index in range(20):
        _attempt(client, email=f"u{index}@example.com")

    assert len(webapp._login_failures) <= 5
    # mục mới nhất vẫn được đếm, mục cũ nhất đã bị bỏ
    assert ("u19@example.com", "203.0.113.7") in webapp._login_failures
    assert ("u0@example.com", "203.0.113.7") not in webapp._login_failures


def test_bounded_map_still_blocks_the_same_key_at_the_cap(client, monkeypatch):
    """Cùng một email sai 5 lần vẫn bị chặn dù bộ đếm đang ở sát trần."""
    monkeypatch.setattr(webapp, "MAX_TRACKED_LOGIN_FAILURES", 5)
    for index in range(4):
        _attempt(client, email=f"u{index}@example.com")

    for _ in range(5):
        assert _attempt(client).status_code == 401
    assert _attempt(client).status_code == 429
