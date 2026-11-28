"""Test đầu-cuối qua Flask test_client: đăng ký, đăng nhập, kết bạn, chat, dashboard.

Đây là lớp test kiểm tra hành vi thật của website: mọi request đi qua
before_request (nạp người dùng + kiểm tra CSRF) và ghi/đọc MySQL.
"""

import os
import re

import pytest
from conftest import TEST_DB, count_rows, make_admin, make_user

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
    """Lấy token CSRF từ meta của một trang (mô phỏng trình duyệt)."""
    html = client.get(path).get_data(as_text=True)
    match = CSRF_RE.search(html)
    assert match, f"không tìm thấy CSRF token khi mở {path}"
    return match.group(1)


def _post(client, path, data, token_path=None):
    token = _csrf(client, token_path or path)
    return client.post(path, data={**data, "csrf_token": token})


def _json(client, method, path, payload, token_path):
    token = _csrf(client, token_path)
    return client.open(path, method=method, json=payload, headers={"X-CSRF-Token": token})


def _post_json(client, path, payload, token_path):
    return _json(client, "POST", path, payload, token_path)


def _signup(client, email="an@example.com", name="Nguyễn Văn An"):
    return _post(
        client,
        "/signup",
        {"full_name": name, "email": email, "password": PASSWORD, "password2": PASSWORD},
    )


def _login(client, email, password=PASSWORD):
    return _post(client, "/login", {"email": email, "password": password})


def _onboard(client, **overrides):
    data = {
        "full_name": "Nguyễn Văn An",
        "native_language": "Vietnamese",
        "learning_language": "English",
        "bio": "",
        "location": "",
        "profile_pic": "",
    }
    data.update(overrides)
    return _post(client, "/onboarding", data, token_path="/onboarding")


# --------------------------------------------------------------------------- #
# Đăng nhập / CSRF
# --------------------------------------------------------------------------- #
def test_home_requires_login(client):
    resp = client.get("/")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]


def test_post_without_csrf_token_is_rejected(client):
    resp = client.post("/login", data={"email": "an@example.com", "password": PASSWORD})
    assert resp.status_code == 400
    assert "CSRF" in resp.get_data(as_text=True)


def test_api_requires_login_returns_json_401(client):
    resp = client.get("/api/messages/1")
    assert resp.status_code == 401
    assert resp.get_json()["error"]


def test_login_with_wrong_password_returns_401(client):
    make_user("an@example.com", "Nguyễn Văn An")
    resp = _login(client, "an@example.com", "sai-mat-khau")
    assert resp.status_code == 401
    assert "Email hoặc mật khẩu không đúng" in resp.get_data(as_text=True)


# --------------------------------------------------------------------------- #
# Đăng ký + onboarding
# --------------------------------------------------------------------------- #
def test_signup_then_onboarding_unlocks_home(client):
    resp = _signup(client)
    assert resp.status_code == 302
    assert "/onboarding" in resp.headers["Location"]

    assert count_rows("users") == 1
    stored = db.get_user_by_email("an@example.com")
    assert stored is not None
    assert stored["is_onboarded"] == 0
    assert stored["password_hash"] != PASSWORD  # mật khẩu đã được băm

    home = client.get("/")
    assert home.status_code == 302 and "/onboarding" in home.headers["Location"]

    resp = _onboard(client, location="Đà Nẵng")
    assert resp.status_code == 302
    assert db.get_user(stored["id"])["is_onboarded"] == 1

    home = client.get("/")
    assert home.status_code == 200
    assert "Bạn bè của bạn" in home.get_data(as_text=True)


def test_signup_rejects_duplicate_email_and_bad_passwords(client):
    _signup(client)
    with webapp.app.test_client() as other:
        resp = _signup(other)
    assert resp.status_code == 400
    assert "đã được đăng ký" in resp.get_data(as_text=True)

    with webapp.app.test_client() as third:
        token = _csrf(third, "/signup")
        resp = third.post(
            "/signup",
            data={
                "full_name": "Bình",
                "email": "binh@example.com",
                "password": PASSWORD,
                "password2": "khac-nhau",
                "csrf_token": token,
            },
        )
        assert resp.status_code == 400
        assert "không khớp" in resp.get_data(as_text=True)

        resp = third.post(
            "/signup",
            data={
                "full_name": "Bình",
                "email": "binh@example.com",
                "password": "123",
                "password2": "123",
                "csrf_token": token,
            },
        )
        assert resp.status_code == 400
        assert "ít nhất" in resp.get_data(as_text=True)

    assert count_rows("users") == 1


def test_onboarding_rejects_same_or_unknown_language(client):
    _signup(client)
    resp = _onboard(client, native_language="Vietnamese", learning_language="Vietnamese")
    assert resp.status_code == 400
    assert "khác ngôn ngữ bản xứ" in resp.get_data(as_text=True)

    resp = _onboard(client, learning_language="Klingon")
    assert resp.status_code == 400
    assert "không hợp lệ" in resp.get_data(as_text=True)


def test_profile_update_changes_languages(client):
    user = make_user("an@example.com", "Nguyễn Văn An")
    _login(client, "an@example.com")

    resp = _post(
        client,
        "/profile",
        {
            "full_name": "Nguyễn Văn An",
            "native_language": "Vietnamese",
            "learning_language": "Japanese",
            "bio": "Thích anime",
            "location": "Huế",
            "profile_pic": "https://example.com/a.png",
        },
        token_path="/profile",
    )
    assert resp.status_code == 302

    updated = db.get_user(user["id"])
    assert updated["learning_language"] == "Japanese"
    assert updated["bio"] == "Thích anime"
    assert updated["location"] == "Huế"

    # ảnh đại diện phải là http(s) — chặn javascript:
    resp = _post(
        client,
        "/profile",
        {
            "full_name": "Nguyễn Văn An",
            "native_language": "Vietnamese",
            "learning_language": "Japanese",
            "bio": "",
            "location": "",
            "profile_pic": "javascript:alert(1)",
        },
        token_path="/profile",
    )
    assert resp.status_code == 400


def test_logout_clears_session(client):
    make_user("an@example.com", "Nguyễn Văn An")
    _login(client, "an@example.com")
    assert client.get("/").status_code == 200

    resp = _post(client, "/logout", {}, token_path="/")
    assert resp.status_code == 302
    assert "/login" in resp.headers["Location"]
    assert client.get("/").status_code == 302


# --------------------------------------------------------------------------- #
# Kết bạn + chat + dashboard
# --------------------------------------------------------------------------- #
def _two_friends():
    an = make_user("an@example.com", "Nguyễn Văn An")
    binh = make_user(
        "binh@example.com",
        "Trần Thị Bình",
        native_language="English",
        learning_language="Vietnamese",
        location="Hà Nội",
    )
    return an, binh


def test_friend_request_accept_chat_and_dashboard(client):
    an, binh = _two_friends()
    _login(client, "an@example.com")

    home = client.get("/").get_data(as_text=True)
    assert "Trần Thị Bình" in home  # gợi ý người học khớp ngôn ngữ
    assert "Khớp ngôn ngữ" in home

    resp = _post(client, f"/friend-request/{binh['id']}", {}, token_path="/")
    assert resp.status_code == 302
    request = db.get_friend_request_between(an["id"], binh["id"])
    assert request is not None and request["status"] == "pending"

    # người đang chờ vẫn hiện trong gợi ý nhưng nút bị khoá
    home = client.get("/").get_data(as_text=True)
    assert re.search(r"<button[^>]*disabled[^>]*>\s*Đã gửi lời mời", home), home

    # nhưng chưa là bạn bè -> chưa chat được
    assert client.get(f"/chat/{binh['id']}").status_code == 302
    assert client.get(f"/api/messages/{binh['id']}").status_code == 403

    # Bình đăng nhập ở một trình duyệt khác và chấp nhận lời mời
    with webapp.app.test_client() as binh_client:
        _login(binh_client, "binh@example.com")
        badge = binh_client.get("/api/notifications/count").get_json()
        assert badge["pending"] == 1

        notifications = binh_client.get("/notifications").get_data(as_text=True)
        assert "Nguyễn Văn An" in notifications

        resp = _post(
            binh_client,
            f"/friend-request/{request['id']}/accept",
            {},
            token_path="/notifications",
        )
        assert resp.status_code == 302
        assert binh_client.get("/api/notifications/count").get_json()["pending"] == 0

    assert [f["id"] for f in db.get_friends(an["id"])] == [binh["id"]]

    # An chat được với Bình
    chat = client.get(f"/chat/{binh['id']}")
    assert chat.status_code == 200
    assert "Trần Thị Bình" in chat.get_data(as_text=True)

    resp = _post_json(client, f"/api/messages/{binh['id']}", {"body": "Chào Bình!"}, token_path=f"/chat/{binh['id']}")
    assert resp.status_code == 201
    sent = resp.get_json()["message"]
    assert sent["body"] == "Chào Bình!" and sent["sender_id"] == an["id"]

    with webapp.app.test_client() as binh_client:
        _login(binh_client, "binh@example.com")
        data = binh_client.get(f"/api/messages/{an['id']}").get_json()
        assert [m["body"] for m in data["messages"]] == ["Chào Bình!"]

        resp = _post_json(binh_client, f"/api/messages/{an['id']}", {"body": "Chào An 👋"}, token_path=f"/chat/{an['id']}")
        assert resp.status_code == 201

    # An thấy tin nhắn mới khi polling
    data = client.get(f"/api/messages/{binh['id']}?after={sent['id']}").get_json()
    assert [m["body"] for m in data["messages"]] == ["Chào An 👋"]

    # dashboard có số liệu + biểu đồ + kích thước bảng (chỉ admin mới vào được)
    make_admin(an["id"])
    dash = client.get("/dashboard")
    body = dash.get_data(as_text=True)
    assert dash.status_code == 200
    assert "Thống kê cơ sở dữ liệu" in body
    assert "Kích thước các bảng" in body
    assert "data:image/png;base64," in body
    assert "<code>messages</code>" in body


def test_empty_message_and_stranger_chat_are_rejected(client):
    an, binh = _two_friends()
    _login(client, "an@example.com")

    resp = _post_json(client, f"/api/messages/{binh['id']}", {"body": "   "}, token_path="/")
    assert resp.status_code == 403  # chưa kết bạn thì bị chặn trước

    db.send_friend_request(an["id"], binh["id"])
    db.accept_friend_request(binh["id"], db.get_friend_request_between(an["id"], binh["id"])["id"])

    resp = _post_json(client, f"/api/messages/{binh['id']}", {"body": "   "}, token_path=f"/chat/{binh['id']}")
    assert resp.status_code == 400
    assert "trống" in resp.get_json()["error"]


def test_message_body_is_escaped_when_rendered(client):
    an, binh = _two_friends()
    _login(client, "an@example.com")
    request_id = db.send_friend_request(an["id"], binh["id"])
    db.accept_friend_request(binh["id"], request_id)

    payload = "<script>alert(1)</script>"
    resp = _post_json(client, f"/api/messages/{binh['id']}", {"body": payload}, token_path=f"/chat/{binh['id']}")
    assert resp.status_code == 201
    assert resp.get_json()["message"]["body"] == payload  # lưu nguyên văn trong MySQL

    html = client.get(f"/chat/{binh['id']}").get_data(as_text=True)
    assert payload not in html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in html


def test_pending_incoming_and_outgoing_are_visible(client):
    an = make_user("an@example.com", "Nguyễn Văn An")
    binh = make_user(
        "binh@example.com",
        "Trần Thị Bình",
        native_language="English",
        learning_language="Vietnamese",
    )
    chi = make_user("chi@example.com", "Lê Minh Chi")
    db.send_friend_request(binh["id"], an["id"])  # Bình mời An -> pending_in
    db.send_friend_request(an["id"], chi["id"])  # An mời Chi -> pending_out

    _login(client, "an@example.com")
    home = client.get("/").get_data(as_text=True)

    assert "Xem lời mời" in home  # Bình đang chờ mình trả lời
    assert re.search(r"<button[^>]*disabled[^>]*>\s*Đã gửi lời mời", home)  # Chi: mình đã mời

    notifications = client.get("/notifications").get_data(as_text=True)
    assert "Lời mời đã gửi" in notifications
    incoming_part, rest = notifications.split("Lời mời đã gửi", 1)
    outgoing_part = rest.split("Kết nối mới", 1)[0]
    assert "Trần Thị Bình" in incoming_part  # lời mời Bình gửi mình
    assert "Lê Minh Chi" in outgoing_part  # lời mời mình gửi Chi
    assert "Lê Minh Chi" not in incoming_part


def test_chat_page_of_unknown_user_redirects(client):
    make_user("an@example.com", "Nguyễn Văn An")
    _login(client, "an@example.com")
    resp = client.get("/chat/999")
    assert resp.status_code == 302


def test_database_error_returns_503_page(client):
    make_user("an@example.com", "Nguyễn Văn An")
    _login(client, "an@example.com")

    original = os.environ["DB_NAME"]
    os.environ["DB_NAME"] = "khong_ton_tai_xyz"
    try:
        resp = client.get("/")
    finally:
        os.environ["DB_NAME"] = original

    assert resp.status_code == 503
    body = resp.get_data(as_text=True)
    assert "Không kết nối được cơ sở dữ liệu" in body
    assert "webchat_db" in body  # gợi ý import schema.sql


def test_dashboard_rejects_bad_date_range(client):
    an = make_user("an@example.com", "Nguyễn Văn An")
    make_admin(an["id"])
    _login(client, "an@example.com")
    resp = client.get("/dashboard?start_date=2026-13-99&end_date=abc")
    assert resp.status_code == 200
    assert "Ngày không hợp lệ" in resp.get_data(as_text=True)


# --------------------------------------------------------------------------- #
# Tính năng chat mới (đã đọc, hộp thư, trả lời, sửa, thu hồi, tìm kiếm, huỷ bạn, mật khẩu)
# --------------------------------------------------------------------------- #
def _friends_pair() -> tuple[dict, dict]:
    an, binh = _two_friends()
    request_id = db.send_friend_request(an["id"], binh["id"])
    db.accept_friend_request(binh["id"], request_id)
    return an, binh


@pytest.mark.parametrize("body", ["[1, 2]", '"abc"', "123", "true", "null", "", "{oops"])
def test_send_and_edit_reject_json_body_that_is_not_an_object(client, body):
    """Thân JSON không phải object (mảng, chuỗi, số) là 400 như thiếu ``body``, không được 500."""
    an, binh = _friends_pair()
    _login(client, "an@example.com")
    chat_url = f"/chat/{binh['id']}"
    token = _csrf(client, chat_url)
    message_id = db.send_message(an["id"], binh["id"], "tin gốc")

    for method, path in (
        ("POST", f"/api/messages/{binh['id']}"),
        ("PATCH", f"/api/messages/{binh['id']}/{message_id}"),
    ):
        resp = client.open(
            path,
            method=method,
            data=body,
            headers={"X-CSRF-Token": token},
            content_type="application/json",
        )
        assert resp.status_code == 400, (method, resp.status_code)
        assert resp.get_json()["error"]

    assert count_rows("messages") == 1  # không gửi thêm tin nào
    assert db.get_message(message_id)["body"] == "tin gốc"  # cũng không sửa gì


@pytest.mark.parametrize("body", [[1, 2], 123, {"a": 1}, True, ["<script>"]])
def test_send_and_edit_reject_a_non_string_body(client, body):
    """``body`` không phải chuỗi là 400 — không được ``str()`` ép rồi lưu vào MySQL."""
    an, binh = _friends_pair()
    _login(client, "an@example.com")
    chat_url = f"/chat/{binh['id']}"
    message_id = db.send_message(an["id"], binh["id"], "tin gốc")

    sent = _post_json(client, f"/api/messages/{binh['id']}", {"body": body}, chat_url)
    assert sent.status_code == 400, sent.status_code
    assert sent.get_json()["error"]

    edited = _json(
        client, "PATCH", f"/api/messages/{binh['id']}/{message_id}", {"body": body}, chat_url
    )
    assert edited.status_code == 400, edited.status_code
    assert edited.get_json()["error"]

    assert count_rows("messages") == 1  # không gửi thêm tin nào
    assert db.get_message(message_id)["body"] == "tin gốc"  # cũng không sửa gì

    # chuỗi vẫn chạy, và vẫn cắt khoảng trắng hai đầu
    ok = _post_json(client, f"/api/messages/{binh['id']}", {"body": "  xin chào  "}, chat_url)
    assert ok.status_code == 201
    assert ok.get_json()["message"]["body"] == "xin chào"


@pytest.mark.parametrize("body", ["[1, 2]", '"abc"', "123", "true", "null", "", "{oops"])
def test_signup_and_login_reject_a_non_form_body(client, body):
    """Thân không phải form gửi tới /signup, /login là form rỗng → 4xx, không tạo tài khoản/phiên."""
    webapp._login_failures.clear()
    users_before = count_rows("users")
    try:
        for path in ("/signup", "/login"):
            token = _csrf(client, path)
            resp = client.post(
                path,
                data=body,
                headers={"X-CSRF-Token": token},
                content_type="application/json",
            )
            assert resp.status_code < 500, (path, resp.status_code)
            assert resp.status_code in (400, 401, 429), (path, resp.status_code)
    finally:
        webapp._login_failures.clear()

    assert count_rows("users") == users_before
    assert client.get("/inbox").status_code == 302  # không có phiên đăng nhập nào được tạo


@pytest.mark.parametrize("body", ["[1, 2]", '"abc"', "123", "true", "null", "", "{oops"])
def test_profile_routes_reject_a_non_form_body(client, body):
    """Thân không phải form gửi tới /onboarding, /profile, /password là form rỗng → 400, không ghi DB."""
    an, _binh = _friends_pair()
    _login(client, "an@example.com")
    before = db.get_user(an["id"])
    before_hash = db.get_password_hash(an["id"])

    for path in ("/onboarding", "/profile", "/password"):
        token = _csrf(client, path)
        resp = client.post(
            path,
            data=body,
            headers={"X-CSRF-Token": token},
            content_type="application/json",
        )
        assert resp.status_code == 400, (path, resp.status_code)

    after = db.get_user(an["id"])
    assert db.get_password_hash(an["id"]) == before_hash
    for field in (
        "full_name",
        "bio",
        "location",
        "native_language",
        "learning_language",
        "profile_pic",
    ):
        assert after[field] == before[field], field


def test_poll_and_chat_reject_bad_int_query_params(client):
    """``after``/``before`` không phải số nguyên không được gây 500."""
    _an, binh = _friends_pair()
    _login(client, "an@example.com")

    for bad in ("abc", "1.5", "-1", "1 2", "0x10"):
        resp = client.get(f"/api/messages/{binh['id']}?after={bad}")
        assert resp.status_code == 400, bad
        assert resp.get_json()["error"]

    # trang chat: `?before=` hỏng thì quay lại chính trang đó kèm thông báo, không 500
    resp = client.get(f"/chat/{binh['id']}?before=abc")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith(f"/chat/{binh['id']}")


def test_message_actions_reply_edit_delete(client):
    an, binh = _friends_pair()
    _login(client, "an@example.com")
    chat_url = f"/chat/{binh['id']}"

    first = _post_json(client, f"/api/messages/{binh['id']}", {"body": "tin gốc"}, token_path=chat_url)
    assert first.status_code == 201
    first_id = first.get_json()["message"]["id"]

    reply = _post_json(
        client,
        f"/api/messages/{binh['id']}",
        {"body": "trả lời", "reply_to": first_id},
        token_path=chat_url,
    )
    assert reply.status_code == 201
    reply_json = reply.get_json()["message"]
    assert reply_json["reply_to"]["id"] == first_id
    assert reply_json["reply_to"]["body"] == "tin gốc"

    # người khác không sửa được tin của An, nhưng đọc được hội thoại
    with webapp.app.test_client() as binh_client:
        _login(binh_client, "binh@example.com")
        forbidden = _json(
            binh_client,
            "PATCH",
            f"/api/messages/{an['id']}/{first_id}",
            {"body": "hack"},
            token_path=f"/chat/{an['id']}",
        )
        assert forbidden.status_code == 404
        data = binh_client.get(f"/api/messages/{an['id']}").get_json()
        assert [m["body"] for m in data["recent"]] == ["tin gốc", "trả lời"]

    edited = _json(
        client,
        "PATCH",
        f"/api/messages/{binh['id']}/{first_id}",
        {"body": "tin gốc (sửa)"},
        token_path=chat_url,
    )
    assert edited.status_code == 200
    assert edited.get_json()["message"]["edited"] is True
    assert edited.get_json()["message"]["body"] == "tin gốc (sửa)"

    html = client.get(chat_url).get_data(as_text=True)
    assert "tin gốc (sửa)" in html
    assert "đã chỉnh sửa" in html

    deleted = _json(client, "DELETE", f"/api/messages/{binh['id']}/{first_id}", None, token_path=chat_url)
    assert deleted.status_code == 200
    assert deleted.get_json()["message"]["deleted"] is True

    html = client.get(chat_url).get_data(as_text=True)
    assert "Tin nhắn đã bị thu hồi" in html
    data = client.get(f"/api/messages/{binh['id']}").get_json()
    reply_row = next(m for m in data["recent"] if m["body"] == "trả lời")
    assert reply_row["reply_to"]["deleted"] is True


def test_read_state_inbox_badges_and_typing(client):
    an, binh = _friends_pair()
    _login(client, "an@example.com")
    chat_url = f"/chat/{binh['id']}"

    _post_json(client, f"/api/messages/{binh['id']}", {"body": "tin 1"}, token_path=chat_url)
    _post_json(client, f"/api/messages/{binh['id']}", {"body": "tin 2"}, token_path=chat_url)

    with webapp.app.test_client() as binh_client:
        _login(binh_client, "binh@example.com")
        sent = _post_json(
            binh_client, f"/api/messages/{an['id']}", {"body": "chào An"}, token_path=f"/chat/{an['id']}"
        )
        assert sent.status_code == 201
        typing = _json(binh_client, "POST", f"/api/typing/{an['id']}", {}, token_path=f"/chat/{an['id']}")
        assert typing.status_code == 200

    counts = client.get("/api/notifications/count").get_json()
    assert counts == {"pending": 0, "unread": 1}

    inbox = client.get("/inbox").get_data(as_text=True)
    assert "Trần Thị Bình" in inbox
    assert "chào An" in inbox
    assert 'class="inbox-item unread"' in inbox
    assert '<span class="badge unread-pill">1</span>' in inbox

    data = client.get(f"/api/messages/{binh['id']}").get_json()
    assert data["peer_typing"] is True
    assert data["peer_online"] is True

    # mở hội thoại = đã đọc
    assert client.get(chat_url).status_code == 200
    assert client.get("/api/notifications/count").get_json()["unread"] == 0
    assert 'class="inbox-item unread"' not in client.get("/inbox").get_data(as_text=True)

    # Bình thấy An đã đọc tin của mình -> "Đã xem"
    with webapp.app.test_client() as binh_client:
        _login(binh_client, "binh@example.com")
        peer_state = binh_client.get(f"/api/messages/{an['id']}").get_json()
        assert peer_state["peer_last_read_id"] > 0


def test_chat_search_and_pagination(client):
    an, binh = _friends_pair()
    _login(client, "an@example.com")
    chat_url = f"/chat/{binh['id']}"

    for i in range(55):
        db.send_message(an["id"], binh["id"], f"tin {i}")
    db.send_message(an["id"], binh["id"], "giảm 20% hôm nay")

    html = client.get(chat_url).get_data(as_text=True)
    assert "Tải tin cũ hơn" in html
    assert html.count('class="msg ') == 50  # chỉ 50 tin mới nhất
    assert "giảm 20% hôm nay" in html
    assert "tin 0" not in html  # tin cũ nhất nằm ở trang trước

    first_id = int(re.search(r'data-first-id="(\d+)"', html).group(1))
    older = client.get(chat_url, query_string={"before": first_id}).get_data(as_text=True)
    assert "tin 0" in older
    assert "giảm 20% hôm nay" not in older

    found = client.get(chat_url, query_string={"q": "20%"}).get_data(as_text=True)
    assert "giảm 20% hôm nay" in found
    assert "Đang lọc theo" in found
    assert "tin 0" not in found


def test_unfriend_blocks_chat(client):
    an, binh = _friends_pair()
    _login(client, "an@example.com")
    db.send_message(an["id"], binh["id"], "còn lịch sử")
    assert client.get(f"/chat/{binh['id']}").status_code == 200

    resp = _post(client, f"/friends/{binh['id']}/remove", {}, token_path="/friends")
    assert resp.status_code == 302
    assert db.get_friends(an["id"]) == []
    assert count_rows("messages") == 1  # lịch sử vẫn còn trong DB

    assert client.get(f"/chat/{binh['id']}").status_code == 302
    assert client.get(f"/api/messages/{binh['id']}").status_code == 403
    assert "Bạn chưa kết nối với ai" in client.get("/friends").get_data(as_text=True)


def test_change_password_flow(client):
    make_user("an@example.com", "Nguyễn Văn An", password="matkhau123")
    _login(client, "an@example.com")

    resp = _post(
        client,
        "/password",
        {"current_password": "sai", "new_password": "matkhaumoi", "confirm_password": "matkhaumoi"},
        token_path="/password",
    )
    assert resp.status_code == 400
    assert "Mật khẩu hiện tại không đúng" in resp.get_data(as_text=True)

    resp = _post(
        client,
        "/password",
        {"current_password": "matkhau123", "new_password": "matkhaumoi", "confirm_password": "khac"},
        token_path="/password",
    )
    assert resp.status_code == 400
    assert "không khớp" in resp.get_data(as_text=True)

    resp = _post(
        client,
        "/password",
        {"current_password": "matkhau123", "new_password": "matkhaumoi", "confirm_password": "matkhaumoi"},
        token_path="/password",
    )
    assert resp.status_code == 302

    assert _post(client, "/logout", {}, token_path="/").status_code == 302
    assert _login(client, "an@example.com", "matkhau123").status_code == 401
    assert _login(client, "an@example.com", "matkhaumoi").status_code == 302


def test_mutating_api_requires_csrf(client):
    an, binh = _friends_pair()
    _login(client, "an@example.com")

    resp = client.open(
        f"/api/messages/{binh['id']}/{1}",
        method="DELETE",
        headers={"Accept": "application/json"},
    )
    assert resp.status_code == 400
    assert "CSRF" in resp.get_json()["error"]
