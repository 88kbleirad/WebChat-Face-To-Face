"""Test giới hạn tần suất (ratelimit.py): đăng nhập, đăng ký, gửi tin, tìm kiếm.

Ngưỡng lấy từ hằng số trong ``services/messaging.py``/``app.py`` (không viết lại số ở đây) để đổi
ngưỡng chỉ phải sửa một chỗ; riêng các ca cần ít request thì hạ ngưỡng bằng ``monkeypatch``.
"""

import re

import pytest
from conftest import make_user

import app as webapp
from ratelimit import LIMITER, RateLimiter
from services import messaging

CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
PASSWORD = "matkhau123"
EMAIL = "an@example.com"


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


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


# --------------------------------------------------------------------------- #
# Đăng nhập
# --------------------------------------------------------------------------- #
def test_blocks_after_the_configured_number_of_failures(client):
    make_user(EMAIL, "Nguyễn Văn An")

    for _ in range(webapp.LOGIN_ATTEMPTS_PER_KEY):
        assert _attempt(client).status_code == 401

    resp = _attempt(client)
    assert resp.status_code == 429
    assert "quá nhiều" in resp.get_data(as_text=True).lower()
    assert int(resp.headers["Retry-After"]) >= 1

    # đúng mật khẩu vẫn bị chặn khi đang trong thời gian phạt
    assert _attempt(client, password=PASSWORD).status_code == 429


def test_successful_login_resets_the_counter(client):
    make_user(EMAIL, "Nguyễn Văn An")

    for _ in range(webapp.LOGIN_ATTEMPTS_PER_KEY - 1):
        assert _attempt(client).status_code == 401
    assert _attempt(client, password=PASSWORD).status_code == 302

    # sau khi đăng nhập đúng, được phép sai lại đủ số lần
    for _ in range(webapp.LOGIN_ATTEMPTS_PER_KEY):
        assert _attempt(client).status_code == 401
    assert _attempt(client).status_code == 429


def test_limit_is_per_email_and_ip(client):
    make_user(EMAIL, "Nguyễn Văn An")
    make_user("binh@example.com", "Trần Thị Bình")

    for _ in range(webapp.LOGIN_ATTEMPTS_PER_KEY):
        assert _attempt(client).status_code == 401

    # email khác từ cùng IP: chưa bị chặn
    assert _attempt(client, email="binh@example.com").status_code == 401
    # cùng email từ IP khác: chưa bị chặn
    assert _attempt(client, ip="198.51.100.9").status_code == 401
    # đúng cặp (IP, email) đã sai đủ số lần: bị chặn
    assert _attempt(client).status_code == 429


def test_ip_wide_limit_stops_email_spraying(client):
    """Đổi email liên tục không né được giới hạn theo IP."""
    rounds = webapp.LOGIN_ATTEMPTS_PER_IP // webapp.LOGIN_ATTEMPTS_PER_KEY
    for index in range(rounds):
        for _ in range(webapp.LOGIN_ATTEMPTS_PER_KEY):
            _attempt(client, email=f"spray{index}@example.com")

    resp = _attempt(client, email="mot-email-khac@example.com")
    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) >= 1


def test_limit_window_expires(client, monkeypatch):
    make_user(EMAIL, "Nguyễn Văn An")
    clock = {"now": 1_000.0}
    monkeypatch.setattr(LIMITER, "_clock", lambda: clock["now"])

    for _ in range(webapp.LOGIN_ATTEMPTS_PER_KEY):
        assert _attempt(client).status_code == 401
    assert _attempt(client).status_code == 429

    clock["now"] += webapp.LOGIN_WINDOW_SECONDS + 0.001
    assert _attempt(client, password=PASSWORD).status_code == 302


def test_unknown_email_is_limited_the_same_way(client):
    """Không lộ email có tồn tại hay không: email lạ cũng bị chặn y hệt."""
    for _ in range(webapp.LOGIN_ATTEMPTS_PER_KEY):
        assert _attempt(client, email="khong-ton-tai@example.com").status_code == 401
    resp = _attempt(client, email="khong-ton-tai@example.com")
    assert resp.status_code == 429
    assert "Email hoặc mật khẩu không đúng" not in resp.get_data(as_text=True)


# --------------------------------------------------------------------------- #
# Route khác
# --------------------------------------------------------------------------- #
def test_signup_is_limited_per_ip(client):
    """Đăng ký bị đếm cả lần sai (chặn dội form), 10 lần/giờ/IP."""

    def attempt():
        token = _csrf(client)
        return client.post(
            "/signup",
            data={
                "full_name": "X",
                "email": "x@example.com",
                "password": "ngan",  # quá ngắn -> 400, nhưng vẫn tính một lần
                "password2": "ngan",
                "csrf_token": token,
            },
            environ_overrides={"REMOTE_ADDR": "198.51.100.5"},
        )

    for _ in range(webapp.SIGNUP_LIMIT):
        assert attempt().status_code == 400
    resp = attempt()
    assert resp.status_code == 429
    assert int(resp.headers["Retry-After"]) >= 1


def test_api_send_message_returns_json_429(client, monkeypatch):
    """Route /api/* trả JSON + Retry-After khi vượt giới hạn (không phải trang HTML)."""
    an = make_user("an@example.com", "Nguyễn Văn An")
    binh = make_user("binh@example.com", "Trần Thị Bình")
    from conftest import be_friends

    be_friends(an["id"], binh["id"])
    # Ngưỡng gửi tin nằm ở services.messaging (dùng chung cho route HTTP và sự kiện socket);
    # ``app.py`` chỉ nhập lại các hằng số của miền ghi, không còn ``SEND_LIMIT``.
    monkeypatch.setattr(messaging, "SEND_LIMIT", 2)

    token = _csrf(client)
    client.post("/login", data={"email": "an@example.com", "password": PASSWORD, "csrf_token": token})
    chat_token = CSRF_RE.search(client.get(f"/chat/{binh['id']}").get_data(as_text=True)).group(1)

    for _ in range(2):
        resp = client.post(
            f"/api/messages/{binh['id']}", json={"body": "chào"},
            headers={"X-CSRF-Token": chat_token},
        )
        assert resp.status_code == 201

    resp = client.post(
        f"/api/messages/{binh['id']}", json={"body": "chào"},
        headers={"X-CSRF-Token": chat_token},
    )
    assert resp.status_code == 429
    assert resp.is_json
    assert resp.get_json()["error"]
    assert int(resp.headers["Retry-After"]) >= 1


# --------------------------------------------------------------------------- #
# Bộ đếm (đơn vị)
# --------------------------------------------------------------------------- #
def test_limiter_sliding_window_and_retry_after():
    clock = {"now": 100.0}
    limiter = RateLimiter(clock=lambda: clock["now"])

    for _ in range(3):
        ok, retry = limiter.hit("k", limit=3, window=10)
        assert ok and retry == 0

    ok, retry = limiter.hit("k", limit=3, window=10)
    assert ok is False
    assert 1 <= retry <= 10

    clock["now"] += 10  # hết cửa sổ: dùng lại được
    assert limiter.hit("k", limit=3, window=10)[0] is True


def test_limiter_evicts_keys_at_the_cap():
    """Trần bộ nhớ là thật: đổi khoá liên tục không làm bộ đếm phình vô hạn."""
    limiter = RateLimiter(max_keys=5, clock=lambda: 0.0)
    for index in range(50):
        limiter.hit(f"k{index}", limit=10, window=60)
    assert len(limiter) <= 5


def test_limiter_clear_and_reset():
    limiter = RateLimiter(clock=lambda: 0.0)
    assert limiter.hit("k", limit=1, window=60)[0] is True
    assert limiter.hit("k", limit=1, window=60)[0] is False
    limiter.clear("k")
    assert limiter.hit("k", limit=1, window=60)[0] is True
    limiter.reset()
    assert len(limiter) == 0