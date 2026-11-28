"""Test đầu vào sai kiểu cho mọi chỗ app.py/db.py ép dữ liệu lấy từ request.

Quy ước của repo: giá trị sai (mảng, object, bool, số thực, vô cực, chuỗi cực dài,
chuỗi rỗng, ký tự NUL) phải là ``400`` và **không ghi dòng nào** vào MySQL — không
được trả 2xx (âm thầm ép kiểu) và không được 500 (lỗi máy chủ).

Giá trị hợp lệ (`null`/`0` cho ``reply_to``, tên người là chuỗi bất kỳ…) vẫn phải chạy.
"""

import re
from urllib.parse import quote

import pytest
from conftest import count_rows, make_user

import app as webapp
import db

CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
PASSWORD = "matkhau123"
NUL = "\x00"

# Chuỗi sai cho query/form: ép kiểu sẽ nổ hoặc lặng lẽ nhận
TEXT_WEIRD = ["[1, 2]", '{"a": 1}', "true", "1e999", "x" * 5000, NUL, NUL + "abc"]


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


@pytest.fixture(autouse=True)
def _clean_login_failures():
    """Bộ đếm đăng nhập sai là biến toàn cục: dọn trước/sau mỗi test để không lây."""
    webapp._login_failures.clear()
    yield
    webapp._login_failures.clear()


def _csrf(client, path):
    html = client.get(path).get_data(as_text=True)
    match = CSRF_RE.search(html)
    assert match, f"không tìm thấy CSRF token khi mở {path}"
    return match.group(1)


def _login(client, email):
    token = _csrf(client, "/login")
    resp = client.post("/login", data={"email": email, "password": PASSWORD, "csrf_token": token})
    assert resp.status_code == 302, resp.status_code


def _json(client, method, path, payload, token_path):
    token = _csrf(client, token_path)
    return client.open(path, method=method, json=payload, headers={"X-CSRF-Token": token})


def _post_json(client, path, payload, token_path):
    return _json(client, "POST", path, payload, token_path)


def _post_form(client, path, data, token_path):
    """Gửi form (mọi giá trị là chuỗi) tới một route HTML."""
    token = _csrf(client, token_path)
    return client.post(path, data={**data, "csrf_token": token})


def _pair():
    """An + Bình đã là bạn bè, có sẵn một tin của An."""
    an = make_user("an@example.com", "Nguyễn Văn An")
    binh = make_user("binh@example.com", "Trần Thị Bình")
    request_id = db.send_friend_request(an["id"], binh["id"])
    db.accept_friend_request(binh["id"], request_id)
    message_id = db.send_message(an["id"], binh["id"], "tin gốc")
    return an, binh, message_id


def _profile_form(user, **overrides):
    data = {
        "full_name": user["full_name"],
        "bio": user["bio"] or "",
        "location": user["location"] or "",
        "native_language": user["native_language"],
        "learning_language": user["learning_language"],
        "profile_pic": user["profile_pic"] or "",
    }
    data.update(overrides)
    return data


# --------------------------------------------------------------------------- #
# Tham số query: int(_int_param) trong app.py
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("raw", TEXT_WEIRD + ["1.5", "abc", "-1", "9" * 5000])
def test_poll_rejects_bad_int_query_params(client, raw):
    _an, binh, _message_id = _pair()
    _login(client, "an@example.com")

    resp = client.get(f"/api/messages/{binh['id']}?after={quote(raw)}")
    assert resp.status_code == 400, (raw[:20], resp.status_code)
    assert resp.get_json()["error"]

    # trang chat: hỏng thì quay lại chính trang đó kèm thông báo, không 500
    page = client.get(f"/chat/{binh['id']}?before={quote(raw)}")
    assert page.status_code == 302, (raw[:20], page.status_code)


# --------------------------------------------------------------------------- #
# /signup
# --------------------------------------------------------------------------- #
BAD_EMAILS = [
    "[1, 2]",
    '{"a": 1}',
    "true",
    "1e999",
    "",
    "no-at-sign",
    "a" * 200 + "@example.com",
    "an" + NUL + "@example.com",
    "an@example.com" + NUL,
]
BAD_NAMES = ["", "   ", "x" * 121, NUL, NUL + "An"]
BAD_PASSWORDS = ["", "12345", "x" * 129, "x" * 5000, "mat" + NUL + "khau123"]


def _signup(client, **overrides):
    data = {
        "full_name": "Nguyễn Văn An",
        "email": "an@example.com",
        "password": PASSWORD,
        "password2": PASSWORD,
    }
    data.update(overrides)
    return _post_form(client, "/signup", data, "/signup")


@pytest.mark.parametrize("email", BAD_EMAILS)
def test_signup_rejects_bad_email(client, email):
    before = count_rows("users")
    resp = _signup(client, email=email)
    assert resp.status_code == 400, (email[:20], resp.status_code)
    assert count_rows("users") == before


@pytest.mark.parametrize("name", BAD_NAMES)
def test_signup_rejects_bad_full_name(client, name):
    before = count_rows("users")
    resp = _signup(client, full_name=name)
    assert resp.status_code == 400, (name[:20], resp.status_code)
    assert count_rows("users") == before


@pytest.mark.parametrize("password", BAD_PASSWORDS)
def test_signup_rejects_bad_password(client, password):
    before = count_rows("users")
    resp = _signup(client, password=password, password2=password)
    assert resp.status_code == 400, (password[:12], resp.status_code)
    assert count_rows("users") == before


# --------------------------------------------------------------------------- #
# /onboarding và /profile
# --------------------------------------------------------------------------- #
BAD_PROFILE_VALUES = [
    ("full_name", ""),
    ("full_name", "x" * 121),
    ("full_name", NUL),
    ("location", "x" * 121),
    ("location", NUL),
    ("bio", NUL),
    ("bio", "x" * 70000),
    ("native_language", "[1, 2]"),
    ("native_language", "true"),
    ("native_language", "1e999"),
    ("native_language", "Klingon"),
    ("native_language", NUL),
    ("learning_language", "[1, 2]"),
    ("learning_language", NUL),
    ("profile_pic", "khong-phai-url"),
    ("profile_pic", "javascript:alert(1)"),
    ("profile_pic", "x" * 256),
    ("profile_pic", NUL),
]


@pytest.mark.parametrize("field,value", BAD_PROFILE_VALUES)
def test_profile_rejects_weird_values(client, field, value):
    an, _binh, _message_id = _pair()
    _login(client, "an@example.com")
    before = db.get_user(an["id"])

    resp = _post_form(client, "/onboarding", _profile_form(before, **{field: value}), "/onboarding")

    assert resp.status_code == 400, (field, value[:12], resp.status_code)
    after = db.get_user(an["id"])
    for key in ("full_name", "bio", "location", "native_language", "learning_language", "profile_pic"):
        assert after[key] == before[key], key


def test_profile_accepts_a_plain_edit(client):
    an, _binh, _message_id = _pair()
    _login(client, "an@example.com")
    before = db.get_user(an["id"])

    resp = _post_form(
        client,
        "/profile",
        _profile_form(before, full_name="An (đã sửa)", location="Hà Nội"),
        "/profile",
    )

    assert resp.status_code == 302, resp.status_code
    assert db.get_user(an["id"])["full_name"] == "An (đã sửa)"


# --------------------------------------------------------------------------- #
# /password
# --------------------------------------------------------------------------- #
BAD_PASSWORD_ROUTE = [
    {"current_password": "", "new_password": "matkhaumoi123", "confirm_password": "matkhaumoi123"},
    {"current_password": "sai-mat-khau", "new_password": "matkhaumoi123", "confirm_password": "matkhaumoi123"},
    {"current_password": PASSWORD, "new_password": "12345", "confirm_password": "12345"},
    {"current_password": PASSWORD, "new_password": "x" * 5000, "confirm_password": "x" * 5000},
    {"current_password": PASSWORD, "new_password": "matkhaumoi123", "confirm_password": "khac-nhau"},
    {
        "current_password": PASSWORD,
        "new_password": "matkhaumoi" + NUL + "123",
        "confirm_password": "matkhaumoi" + NUL + "123",
    },
    {"current_password": PASSWORD + NUL, "new_password": "matkhaumoi123", "confirm_password": "matkhaumoi123"},
]


@pytest.mark.parametrize("data", BAD_PASSWORD_ROUTE)
def test_password_route_rejects_bad_values(client, data):
    an, _binh, _message_id = _pair()
    _login(client, "an@example.com")
    before_hash = db.get_password_hash(an["id"])

    resp = _post_form(client, "/password", data, "/password")

    assert resp.status_code == 400, (list(data.values())[1][:12], resp.status_code)
    assert db.get_password_hash(an["id"]) == before_hash


# --------------------------------------------------------------------------- #
# Thân tin nhắn
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "body",
    [[1, 2], {"a": 1}, True, 1.5, 1e999, -1, "", "   ", NUL, "tin" + NUL, "x" * 70000],
)
def test_message_body_rejects_weird_values(client, body):
    an, binh, _message_id = _pair()
    _login(client, "an@example.com")
    before = count_rows("messages")

    sent = _post_json(client, f"/api/messages/{binh['id']}", {"body": body}, f"/chat/{binh['id']}")
    assert sent.status_code == 400, (type(body).__name__, sent.status_code)
    assert sent.get_json()["error"]

    edited = _json(
        client,
        "PATCH",
        f"/api/messages/{binh['id']}/{_message_id}",
        {"body": body},
        f"/chat/{binh['id']}",
    )
    assert edited.status_code == 400, (type(body).__name__, edited.status_code)

    assert count_rows("messages") == before
    assert db.get_message(_message_id)["body"] == "tin gốc"


@pytest.mark.parametrize("body", ["1", "1.5", "x" * 5000, "  có khoảng trắng  "])
def test_message_body_accepts_plain_text(client, body):
    """Chuỗi bình thường (kể cả trông giống số) vẫn gửi được — chỉ khác KIỂU mới là 400."""
    an, binh, _message_id = _pair()
    _login(client, "an@example.com")

    sent = _post_json(client, f"/api/messages/{binh['id']}", {"body": body}, f"/chat/{binh['id']}")

    assert sent.status_code == 201, (body[:12], sent.status_code)
    assert sent.get_json()["message"]["body"] == body.strip()


# --------------------------------------------------------------------------- #
# /login: mật khẩu NUL và mật khẩu khổng lồ
# --------------------------------------------------------------------------- #
def test_login_rejects_a_nul_appended_password(client):
    """``"<mật khẩu đúng>\\x00"`` không được đăng nhập: werkzeug bỏ qua NUL ở cuối khi kiểm tra."""
    make_user("an@example.com", "Nguyễn Văn An")

    resp = _post_form(client, "/login", {"email": "an@example.com", "password": PASSWORD + NUL}, "/login")

    assert resp.status_code == 401, resp.status_code
    # cùng thông báo như sai mật khẩu, không lộ lý do
    assert "Email hoặc mật khẩu không đúng" in resp.get_data(as_text=True)
    assert client.get("/inbox").status_code == 302  # không có phiên nào được mở


def test_login_rejects_an_overlong_password_without_hashing(client, monkeypatch):
    """Mật khẩu 1 triệu ký tự bị từ chối trước khi băm (mật khẩu lưu DB luôn ≤ 128 ký tự)."""
    make_user("an@example.com", "Nguyễn Văn An")
    hashed: list[tuple] = []
    real = webapp.check_password_hash

    def spy(*args, **kwargs):
        hashed.append(args)
        return real(*args, **kwargs)

    monkeypatch.setattr(webapp, "check_password_hash", spy)

    resp = _post_form(client, "/login", {"email": "an@example.com", "password": "x" * 1_000_000}, "/login")

    assert resp.status_code == 401, resp.status_code
    assert hashed == []  # không tốn công băm chuỗi khổng lồ
    assert client.get("/inbox").status_code == 302


def test_login_still_works_with_the_right_password(client):
    """Chốt chặn mới không được làm hỏng đăng nhập bình thường."""
    make_user("an@example.com", "Nguyễn Văn An")

    resp = _post_form(client, "/login", {"email": "an@example.com", "password": PASSWORD}, "/login")

    assert resp.status_code == 302, resp.status_code
    assert client.get("/inbox").status_code == 200


# --------------------------------------------------------------------------- #
# Token CSRF cũng là dữ liệu request: ký tự ngoài ASCII từng làm mọi POST nổ 500
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize("token", ["é", "ộ", "👍", "abc" + NUL, "é" * 500])
def test_form_post_with_a_non_ascii_csrf_token_is_400_not_500(client, token):
    """``secrets.compare_digest`` chỉ so được chuỗi ASCII: token lạ phải là 400, không phải 500."""
    _csrf(client, "/login")  # phiên đã có token thật

    resp = client.post("/login", data={"email": "an@example.com", "password": PASSWORD, "csrf_token": token})

    assert resp.status_code == 400, (token[:12], resp.status_code)
    assert "CSRF" in resp.get_data(as_text=True)
    assert count_rows("users") == 0  # route không hề chạy
    assert client.get("/inbox").status_code == 302  # cũng không mở phiên


def test_json_post_with_a_non_ascii_csrf_header_is_400_not_500(client):
    """Cùng lỗi qua header của các route API (request không đăng nhập cũng chạm tới)."""
    _csrf(client, "/login")

    resp = client.post("/api/messages/1", json={"body": "xin chào"}, headers={"X-CSRF-Token": "ộ"})

    assert resp.status_code == 400, resp.status_code
    assert resp.get_json()["error"].startswith("Phiên làm việc")
    assert count_rows("messages") == 0


def test_correct_csrf_token_still_passes_after_a_non_ascii_attempt(client):
    """Chặn mới không được làm hỏng đường đúng: token trong phiên vẫn phải khớp."""
    make_user("an@example.com", "Nguyễn Văn An")
    token = _csrf(client, "/login")
    bad = client.post("/login", data={"email": "an@example.com", "password": PASSWORD, "csrf_token": "é"})
    assert bad.status_code == 400, bad.status_code

    resp = client.post("/login", data={"email": "an@example.com", "password": PASSWORD, "csrf_token": token})

    assert resp.status_code == 302, resp.status_code
    assert client.get("/inbox").status_code == 200
