"""Test các lỗ hổng bảo mật đã bịt (mỗi ca ứng với một mục A trong đề bài).

Mỗi test ở đây từng ĐỎ trên mã HEAD (bằng chứng: probe chạy trên worktree HEAD, xem báo cáo):
- /dashboard: chỉ email trong ADMIN_EMAILS, không lộ nội dung tin;
- ``next``/Referer: chặn open redirect và biến thể mã hoá;
- ``session_version``: đổi mật khẩu đăng xuất các phiên khác;
- header/CSP + nonce, ``Cache-Control: no-store``;
- IDOR sửa/thu hồi tin bằng peer của hội thoại khác;
- race gửi lời mời chéo (25 vòng, hai luồng);
- độ trễ đăng nhập không lộ email có thật (hash giả).
"""

import re
import threading
import time

import pytest
from conftest import be_friends, count_rows, make_admin, make_user

import app as webapp
import db

CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
SCRIPT_RE = re.compile(r"<script\b[^>]*>", re.I)
NONCE_RE = re.compile(r"'nonce-([^']+)'")
PASSWORD = "matkhau123"
NEW_PASSWORD = "matkhau456"


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


def _csrf(client, path="/login"):
    html = client.get(path).get_data(as_text=True)
    match = CSRF_RE.search(html)
    assert match, f"không tìm thấy CSRF token khi mở {path}"
    return match.group(1)


def _login(client, email="an@example.com", password=PASSWORD):
    token = _csrf(client)
    return client.post("/login", data={"email": email, "password": password, "csrf_token": token})


def _pair():
    an = make_user("an@example.com", "Nguyễn Văn An")
    binh = make_user("binh@example.com", "Trần Thị Bình")
    be_friends(an["id"], binh["id"])
    return an, binh


def _set_role(user_id: int, role: str) -> None:
    with db.connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute("UPDATE users SET role = %s WHERE id = %s", (role, user_id))
        conn.commit()


# --------------------------------------------------------------------------- #
# A1 — dashboard chỉ ADMIN_EMAILS
# --------------------------------------------------------------------------- #
def test_dashboard_ignores_role_and_uses_admin_emails(client):
    an = make_user("an@example.com", "An")
    _set_role(an["id"], "admin")  # role admin KHÔNG còn đủ để xem dashboard
    assert _login(client).status_code == 302

    resp = client.get("/dashboard")
    assert resp.status_code == 403
    assert "Thống kê cơ sở dữ liệu" not in resp.get_data(as_text=True)

    make_admin(an["id"])  # thêm email vào ADMIN_EMAILS
    assert client.get("/dashboard").status_code == 200


def test_admin_emails_are_case_insensitive(client):
    an = make_user("An@Example.com", "An")
    make_admin(an["id"])
    assert db.get_user_by_email("an@example.com")["id"] == an["id"]
    _login(client, email="an@example.com")
    assert client.get("/dashboard").status_code == 200


def test_dashboard_shows_only_redacted_content_and_navlink(client):
    an, binh = _pair()
    secret = "BÍ-MẬT-NỘI-DUNG-TIN-NHẮN"
    db.send_message(an["id"], binh["id"], secret)
    make_admin(an["id"])
    _login(client)

    home = client.get("/").get_data(as_text=True)
    assert 'href="/dashboard"' in home

    html = client.get("/dashboard").get_data(as_text=True)
    assert secret not in html
    assert "[nội dung riêng tư · " in html
    assert f"{len(secret)} ký tự]" in html

    # người thường: không thấy link
    other = webapp.app.test_client()
    make_user("chi@example.com", "Chi")
    _login(other, "chi@example.com")
    assert 'href="/dashboard"' not in other.get("/").get_data(as_text=True)


def test_dashboard_date_range_is_capped_at_366_days(client):
    an = make_user("an@example.com", "An")
    make_admin(an["id"])
    _login(client)

    resp = client.get("/dashboard?start_date=2020-01-01&end_date=2021-06-01")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "tối đa 366 ngày" in body
    # quay về khoảng mặc định 7 ngày
    assert "Ngày không hợp lệ" in body


# --------------------------------------------------------------------------- #
# A2 — open redirect
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "hostile",
    [
        "//evil.example",
        "/\\evil.example",
        "/%5Cevil.example",
        "/%2f%2fevil.example",
        "/%2F%2Fevil.example",
        "/%00abc",
        "/a\x00b",
        "/a\x7fb",
        "/a\x01b",
        "/a\rb",
        "https://evil.example",
        "javascript:alert(1)",
    ],
)
def test_safe_next_rejects_hostile_targets(hostile):
    assert webapp._safe_next(hostile) is None


@pytest.mark.parametrize("safe", ["/", "/inbox", "/chat/1?q=x", "/search?q=an"])
def test_safe_next_keeps_internal_paths(safe):
    assert webapp._safe_next(safe) == safe


def test_back_uses_only_the_path_and_query_of_the_referrer(client):
    make_user("an@example.com", "An")
    with webapp.app.test_request_context("/login", headers={"Referer": "http://localhost/inbox?x=1"}):
        assert webapp._back("home_page") == "/inbox?x=1"
    with webapp.app.test_request_context("/login", headers={"Referer": "https://evil.example/x"}):
        assert webapp._back("home_page") == "/"
    with webapp.app.test_request_context("/login", headers={"Referer": "http://localhost/\x00x"}):
        assert webapp._back("home_page") == "/"
    with webapp.app.test_request_context("/login"):
        assert webapp._back("home_page") == "/"


def test_login_never_redirects_off_site(client):
    make_user("an@example.com", "An")
    token = _csrf(client)
    resp = client.post(
        "/login?next=/%2f%2fevil.example",
        data={"email": "an@example.com", "password": PASSWORD, "csrf_token": token},
    )
    assert resp.status_code == 302
    assert resp.headers["Location"].startswith("/")
    assert "evil" not in resp.headers["Location"]


# --------------------------------------------------------------------------- #
# A3 — session_version
# --------------------------------------------------------------------------- #
def test_password_change_logs_out_other_sessions(client):
    user = make_user("an@example.com", "An")
    other = webapp.app.test_client()
    assert _login(client).status_code == 302
    assert _login(other).status_code == 302
    assert client.get("/inbox").status_code == 200

    token = _csrf(other, "/password")
    changed = other.post(
        "/password",
        data={
            "current_password": PASSWORD,
            "new_password": NEW_PASSWORD,
            "confirm_password": NEW_PASSWORD,
            "csrf_token": token,
        },
    )
    assert changed.status_code == 302

    assert db.get_user(user["id"])["session_version"] == 1
    assert other.get("/inbox").status_code == 200  # phiên đang đổi nhận version mới
    assert client.get("/inbox").status_code == 302  # phiên khác bị đăng xuất


def test_stale_session_version_is_rejected(client):
    user = make_user("an@example.com", "An")
    _login(client)
    assert client.get("/inbox").status_code == 200

    # phiên hợp lệ nhưng version trong cookie đã cũ -> đăng xuất
    with client.session_transaction() as session:
        session["sv"] = 99
    assert client.get("/inbox").status_code == 302


# --------------------------------------------------------------------------- #
# A5 — header bảo mật + CSP nonce cho mọi script inline
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "path",
    ["/", "/inbox", "/friends", "/notifications", "/search?q=an", "/blocked", "/password"],
)
def test_security_headers_and_nonce_on_main_pages(client, path):
    an, binh = _pair()
    db.send_message(an["id"], binh["id"], "chào")
    _login(client)

    resp = client.get(path)
    assert resp.status_code == 200, path
    headers = resp.headers
    assert headers["X-Content-Type-Options"] == "nosniff"
    assert headers["X-Frame-Options"] == "DENY"
    assert headers["Referrer-Policy"] == "same-origin"
    assert "camera=()" in headers["Permissions-Policy"]
    assert headers["Cache-Control"] == "no-store"
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert "object-src 'none'" in headers["Content-Security-Policy"]
    assert "script-src 'self' 'nonce-" in headers["Content-Security-Policy"]

    nonce = NONCE_RE.search(headers["Content-Security-Policy"]).group(1)
    html = resp.get_data(as_text=True)
    inline = [tag for tag in SCRIPT_RE.findall(html) if "src=" not in tag]
    assert inline, f"{path} không có script inline nào để kiểm tra"
    for tag in inline:
        assert f'nonce="{nonce}"' in tag, (path, tag)
    assert "onclick=" not in html
    assert "onsubmit=" not in html
    assert "javascript:" not in html


def test_chat_page_nonce_and_security_headers(client):
    an, binh = _pair()
    db.send_message(an["id"], binh["id"], "chào")
    _login(client)

    resp = client.get(f"/chat/{binh['id']}")
    assert resp.status_code == 200
    nonce = NONCE_RE.search(resp.headers["Content-Security-Policy"]).group(1)
    html = resp.get_data(as_text=True)
    inline = [tag for tag in SCRIPT_RE.findall(html) if "src=" not in tag]
    assert len(inline) >= 2  # base.html + chat.html
    for tag in inline:
        assert f'nonce="{nonce}"' in tag, tag
    assert resp.headers["Cache-Control"] == "no-store"


def test_hsts_only_when_cookie_is_secure(client, monkeypatch):
    make_user("an@example.com", "An")
    _login(client)
    assert "Strict-Transport-Security" not in client.get("/inbox").headers

    monkeypatch.setitem(webapp.app.config, "SESSION_COOKIE_SECURE", True)
    assert "Strict-Transport-Security" in client.get("/inbox").headers


# --------------------------------------------------------------------------- #
# A8 — giới hạn thân request
# --------------------------------------------------------------------------- #
def test_oversized_body_is_413(client):
    token = _csrf(client)
    resp = client.post(
        "/login",
        data={"email": "an@example.com", "password": "x" * (300 * 1024), "csrf_token": token},
    )
    assert resp.status_code == 413
    assert "KB" in resp.get_data(as_text=True)


def test_oversized_json_body_is_413_json(client):
    an, binh = _pair()
    _login(client)
    token = _csrf(client, f"/chat/{binh['id']}")

    resp = client.post(
        f"/api/messages/{binh['id']}",
        json={"body": "x" * (300 * 1024)},
        headers={"X-CSRF-Token": token},
    )
    assert resp.status_code == 413
    assert resp.is_json
    assert count_rows("messages") == 0


# --------------------------------------------------------------------------- #
# A9 — IDOR sửa / thu hồi tin qua peer khác
# --------------------------------------------------------------------------- #
def test_edit_and_delete_reject_a_foreign_peer(client):
    an, binh = _pair()
    chi = make_user("chi@example.com", "Chi")
    be_friends(an["id"], chi["id"])
    message_id = db.send_message(an["id"], binh["id"], "tin của An–Bình")
    _login(client)
    token = _csrf(client, f"/chat/{chi['id']}")

    patched = client.patch(
        f"/api/messages/{chi['id']}/{message_id}", json={"body": "ĐÃ-BỊ-SỬA"},
        headers={"X-CSRF-Token": token},
    )
    assert patched.status_code == 404
    assert "ĐÃ-BỊ-SỬA" not in patched.get_data(as_text=True)
    assert db.get_message(message_id)["body"] == "tin của An–Bình"

    deleted = client.delete(f"/api/messages/{chi['id']}/{message_id}", headers={"X-CSRF-Token": token})
    assert deleted.status_code == 404
    assert db.get_message(message_id)["deleted_at"] is None


# --------------------------------------------------------------------------- #
# A10 — race gửi lời mời chéo
# --------------------------------------------------------------------------- #
def test_cross_friend_requests_never_create_two_rows():
    rounds = 25
    doubles = 0
    for index in range(rounds):
        first = make_user(f"race-a-{index}@example.com", "A")
        second = make_user(f"race-b-{index}@example.com", "B")
        barrier = threading.Barrier(2)

        def send(sender: int, recipient: int) -> None:
            try:
                barrier.wait(timeout=10)
                db.send_friend_request(sender, recipient)
            except ValueError:
                pass  # câu thua cuộc bị từ chối là hành vi đúng

        threads = [
            threading.Thread(target=send, args=(first["id"], second["id"])),
            threading.Thread(target=send, args=(second["id"], first["id"])),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        with db.connection_scope() as conn, conn.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) FROM friend_requests WHERE "
                "(sender_id = %s AND recipient_id = %s) OR (sender_id = %s AND recipient_id = %s)",
                (first["id"], second["id"], second["id"], first["id"]),
            )
            rows = int(cursor.fetchone()[0])
        if rows != 1:
            doubles += 1

    assert doubles == 0, f"{doubles}/{rounds} vòng có số dòng khác 1"


# --------------------------------------------------------------------------- #
# A11 — không lộ email qua thời gian phản hồi
# --------------------------------------------------------------------------- #
def _attempt(client, email, password, ip="203.0.113.7"):
    token = _csrf(client)
    return client.post(
        "/login",
        data={"email": email, "password": password, "csrf_token": token},
        environ_overrides={"REMOTE_ADDR": ip},
    )


def test_unknown_email_still_hashes(client, monkeypatch):
    calls: list[str] = []
    real = webapp.check_password_hash

    def spy(hash_value, password):
        calls.append(hash_value)
        return real(hash_value, password)

    monkeypatch.setattr(webapp, "check_password_hash", spy)
    _attempt(client, "khong-ton-tai@example.com", "mat-khau-hop-le")
    assert calls == [webapp._DUMMY_HASH]


@pytest.mark.parametrize("password", ["x" * 5000, PASSWORD + "\x00"])
def test_rejected_password_is_not_hashed(client, monkeypatch, password):
    make_user("an@example.com", "An")
    calls: list[str] = []
    real = webapp.check_password_hash

    def spy(hash_value, value):
        calls.append(hash_value)
        return real(hash_value, value)

    monkeypatch.setattr(webapp, "check_password_hash", spy)
    resp = _attempt(client, "an@example.com", password)
    assert resp.status_code == 401
    assert calls == []


def test_login_timing_does_not_reveal_whether_the_email_exists(client):
    make_user("an@example.com", "An")

    def median_ms(email: str) -> float:
        samples = []
        for _ in range(5):
            start = time.perf_counter()
            _attempt(client, email, "sai-mat-khau", ip="198.51.100.77")
            samples.append((time.perf_counter() - start) * 1000)
        samples.sort()
        return samples[len(samples) // 2]

    known = median_ms("an@example.com")
    unknown = median_ms("khong-ton-tai@example.com")
    ratio = known / max(unknown, 0.001)
    assert 0.25 <= ratio <= 4.0, f"thời gian lệch: có email {known:.1f} ms, lạ {unknown:.1f} ms"