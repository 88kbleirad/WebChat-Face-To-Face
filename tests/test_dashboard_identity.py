"""Dashboard giữ **danh tính người dùng** khi nhiều tài khoản trùng họ tên.

``users.full_name`` không phải khoá — một lớp học có thể có nhiều "Nguyễn Văn An". Thống kê
theo người gửi phải là hai dòng/hai cột riêng cho hai tài khoản, không được cộng gộp. Nhãn
hiển thị thêm ``#id`` **chỉ khi** tên bị trùng, nên giao diện thường ngày không đổi.
"""

import re

import pytest
from conftest import be_friends, make_admin, make_user

import app as webapp
import db
from services.dashboard import sender_counts, top_sender_counts

CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
PASSWORD = "matkhau123"
DUPLICATE = "Nguyễn Văn An"


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


def _csrf(client, path):
    match = CSRF_RE.search(client.get(path).get_data(as_text=True))
    assert match, f"không tìm thấy CSRF token khi mở {path}"
    return match.group(1)


def _login(client, email, password=PASSWORD):
    token = _csrf(client, "/login")
    return client.post("/login", data={"email": email, "password": password, "csrf_token": token})


def _two_namesakes_and_a_peer() -> tuple[dict, dict, dict]:
    """Hai tài khoản cùng họ tên, mỗi người nhắn cho một người bạn chung."""
    first = make_user("an1@example.com", DUPLICATE)
    second = make_user("an2@example.com", DUPLICATE)
    peer = make_user("binh@example.com", "Trần Thị Bình")
    be_friends(first["id"], peer["id"])
    be_friends(second["id"], peer["id"])
    db.send_message(first["id"], peer["id"], "tin của An thứ nhất")
    db.send_message(second["id"], peer["id"], "tin của An thứ hai")
    return first, second, peer


def test_duplicate_full_names_get_distinct_labels():
    first, second, _ = _two_namesakes_and_a_peer()

    df = db.fetch_messages_between(with_body=False)
    labels = dict(zip(df["sender_id"], df["sender_label"], strict=True))

    assert labels[first["id"]] == f"{DUPLICATE} (#{first['id']})"
    assert labels[second["id"]] == f"{DUPLICATE} (#{second['id']})"
    # Hai tài khoản -> hai nhóm số liệu, mỗi nhóm một tin (không gộp thành một nhóm 2 tin).
    counts = sender_counts(df).to_dict()
    assert counts == {f"{DUPLICATE} (#{first['id']})": 1, f"{DUPLICATE} (#{second['id']})": 1}
    assert list(top_sender_counts(df, top=5).index) == sorted(counts)


def test_unique_full_name_keeps_plain_label():
    an = make_user("an@example.com", "Lê Thị Mai")
    binh = make_user("binh@example.com", "Trần Thị Bình")
    be_friends(an["id"], binh["id"])
    db.send_message(an["id"], binh["id"], "xin chào")

    df = db.fetch_messages_between(with_body=False)
    assert set(df["sender_label"]) == {"Lê Thị Mai"}  # không thêm hậu tố khi tên không trùng


def test_dashboard_lists_namesakes_as_separate_rows(client):
    first, second, _ = _two_namesakes_and_a_peer()
    make_admin(first["id"])
    assert _login(client, "an1@example.com").status_code == 302

    resp = client.get("/dashboard")
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)

    # Bảng "ai gửi nhiều nhất" có ĐÚNG hai dòng, mỗi tài khoản một dòng mang nhãn riêng.
    # (Không khẳng định trên cả trang: navbar hiện họ tên của chính người đang đăng nhập.)
    rows = re.findall(
        rf"<tr><td>({re.escape(DUPLICATE)} \(#\d+\))</td><td>([\d,]+)</td>", html
    )
    assert rows == [
        (f"{DUPLICATE} (#{first['id']})", "1"),
        (f"{DUPLICATE} (#{second['id']})", "1"),
    ], f"hai người trùng tên bị gộp hoặc thiếu dòng: {rows}"
