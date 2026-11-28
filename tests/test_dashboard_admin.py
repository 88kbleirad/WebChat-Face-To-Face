"""Test phân quyền dashboard: chỉ admin, và không bao giờ lộ nội dung tin nhắn."""

import re

import pytest
from conftest import be_friends, make_admin, make_user

import app as webapp
import db

CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
PASSWORD = "matkhau123"


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


def _csrf(client, path):
    html = client.get(path).get_data(as_text=True)
    match = CSRF_RE.search(html)
    assert match, f"không tìm thấy CSRF token khi mở {path}"
    return match.group(1)


def _login(client, email, password=PASSWORD):
    token = _csrf(client, "/login")
    return client.post("/login", data={"email": email, "password": password, "csrf_token": token})


def test_new_account_has_role_user_and_make_admin_promotes():
    an = make_user("an@example.com", "An")
    assert an["role"] == "user"
    assert db.get_user(an["id"])["role"] == "user"
    assert db.get_user_by_email("an@example.com")["role"] == "user"

    make_admin(an["id"])
    assert db.get_user(an["id"])["role"] == "admin"


def test_dashboard_requires_login(client):
    resp = client.get("/dashboard")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_dashboard_forbidden_for_normal_user(client):
    make_user("an@example.com", "An")
    assert _login(client, "an@example.com").status_code == 302

    resp = client.get("/dashboard")
    assert resp.status_code == 403
    body = resp.get_data(as_text=True)
    assert "quản trị viên" in body
    assert "Thống kê cơ sở dữ liệu" not in body  # không lộ số liệu khi bị chặn


def test_dashboard_navlink_only_shown_to_admin(client):
    an = make_user("an@example.com", "An")
    _login(client, "an@example.com")
    assert 'href="/dashboard"' not in client.get("/").get_data(as_text=True)

    make_admin(an["id"])
    assert 'href="/dashboard"' in client.get("/").get_data(as_text=True)


def test_dashboard_never_exposes_message_body(client):
    an = make_user("an@example.com", "Nguyễn Văn An")
    binh = make_user("binh@example.com", "Trần Thị Bình")
    be_friends(an["id"], binh["id"])
    secret = "BÍ-MẬT-NỘI-DUNG-TIN-NHẮN"
    db.send_message(an["id"], binh["id"], secret)
    make_admin(an["id"])
    _login(client, "an@example.com")

    resp = client.get("/dashboard")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert secret not in html
    assert "Thống kê cơ sở dữ liệu" in html
    assert "Người gửi nhiều tin nhất" in html  # chỉ số liệu tổng hợp
    assert "Nguyễn Văn An" in html


def test_dashboard_post_without_csrf_is_rejected(client):
    an = make_user("an@example.com", "An")
    make_admin(an["id"])
    _login(client, "an@example.com")

    resp = client.post("/dashboard")
    assert resp.status_code == 400
    assert "CSRF" in resp.get_data(as_text=True)


def test_fetch_messages_between_can_skip_body_column():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    be_friends(an["id"], binh["id"])
    db.send_message(an["id"], binh["id"], "nội dung nhạy cảm")

    df = db.fetch_messages_between(with_body=False)
    assert "body" not in df.columns
    assert len(df) == 1
    assert {"id", "sender_id", "sender_name", "created_at"} <= set(df.columns)

    # mặc định vẫn trả body như trước (không phá hợp đồng cũ)
    assert "body" in db.fetch_messages_between().columns
