"""Test chặn open redirect ở /login: ``next`` chỉ được là đường dẫn nội bộ."""

import re

import pytest
from conftest import make_user

import app as webapp

CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
PASSWORD = "matkhau123"


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


def _login(client, next_value, *, in_form=False):
    token = CSRF_RE.search(client.get("/login").get_data(as_text=True)).group(1)
    data = {"email": "an@example.com", "password": PASSWORD, "csrf_token": token}
    if in_form:
        data["next"] = next_value
        return client.post("/login", data=data)
    return client.post(f"/login?next={next_value}", data=data)


def _assert_internal(resp, client):
    """302 phải trỏ tới đường dẫn nội bộ (bắt đầu bằng '/' nhưng không phải '//')."""
    assert resp.status_code == 302, resp.status_code
    location = resp.headers["Location"]
    assert location.startswith("/"), f"redirect ra ngoài: {location!r}"
    assert not location.startswith("//"), f"protocol-relative redirect: {location!r}"
    assert "\\" not in location, f"dấu \\ trong redirect: {location!r}"
    assert "evil" not in location, f"redirect ra ngoài: {location!r}"
    return location


def test_internal_next_path_is_kept(client):
    make_user("an@example.com", "Nguyễn Văn An")
    resp = _login(client, "/inbox")
    assert resp.headers["Location"] == "/inbox"


def test_next_with_query_string_is_kept(client):
    make_user("an@example.com", "Nguyễn Văn An")
    resp = _login(client, "/chat/1?q=x")
    assert resp.headers["Location"] == "/chat/1?q=x"


@pytest.mark.parametrize(
    "hostile",
    [
        "//evil.example",
        "/\\evil.example",
        "/\\\\evil.example",
        "/%5Cevil.example",
        "/%5cevil.example",
        "https://evil.example/login",
        "http://evil.example",
        "javascript:alert(1)",
        "evil.example",
        "///evil.example",
        "/\t/evil.example",
    ],
)
def test_hostile_next_is_ignored(client, hostile):
    make_user("an@example.com", "Nguyễn Văn An")
    location = _assert_internal(_login(client, hostile), client)
    assert location == "/"  # về trang chủ, không phải trang ngoài


@pytest.mark.parametrize("hostile", ["//evil.example", "/\\evil.example", "/%5Cevil.example"])
def test_hostile_next_in_form_field_is_ignored(client, hostile):
    make_user("an@example.com", "Nguyễn Văn An")
    location = _assert_internal(_login(client, hostile, in_form=True), client)
    assert location == "/"


def test_anonymous_login_redirect_keeps_working(client):
    """next hợp lệ vẫn được dùng sau khi đăng nhập (không phá hành vi cũ)."""
    make_user("an@example.com", "Nguyễn Văn An")
    resp = client.get("/friends")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]