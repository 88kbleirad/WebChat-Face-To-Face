"""Test hợp đồng ``reply_to`` của API gửi tin: chỉ nhận số nguyên thật.

``null``/``0`` = không trả lời; ``true``, ``1.5``, ``"1"``, ``1e999`` (vô cực) là ``400`` —
trước đây ``int()`` ép chúng thành 1 (và ``int(inf)`` ném ``OverflowError`` → ``500``).
"""

import re

import pytest
from conftest import count_rows, make_user

import app as webapp
import db

CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
PASSWORD = "matkhau123"

# Kiểu JSON sai: mảng, object, bool, số thực, vô cực, chuỗi số, chuỗi dài, rỗng, âm
TYPE_WEIRD = [[1, 2], {"a": 1}, True, 1.5, 1e999, "1", "1.5", "x" * 5000, "", -1]


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


def _csrf(client, path):
    match = CSRF_RE.search(client.get(path).get_data(as_text=True))
    assert match, f"không tìm thấy CSRF token khi mở {path}"
    return match.group(1)


def _login(client, email):
    token = _csrf(client, "/login")
    resp = client.post("/login", data={"email": email, "password": PASSWORD, "csrf_token": token})
    assert resp.status_code == 302, resp.status_code


def _post_json(client, path, payload, token_path):
    token = _csrf(client, token_path)
    return client.post(path, json=payload, headers={"X-CSRF-Token": token})


def _pair():
    """An + Bình đã là bạn bè, có sẵn một tin của An."""
    an = make_user("an@example.com", "Nguyễn Văn An")
    binh = make_user("binh@example.com", "Trần Thị Bình")
    request_id = db.send_friend_request(an["id"], binh["id"])
    db.accept_friend_request(binh["id"], request_id)
    message_id = db.send_message(an["id"], binh["id"], "tin gốc")
    return an, binh, message_id


@pytest.mark.parametrize("value", TYPE_WEIRD)
def test_reply_to_must_be_an_integer(client, value):
    _an, binh, _message_id = _pair()
    _login(client, "an@example.com")
    before = count_rows("messages")

    resp = _post_json(
        client,
        f"/api/messages/{binh['id']}",
        {"body": "có trả lời", "reply_to": value},
        f"/chat/{binh['id']}",
    )

    assert resp.status_code == 400, (value, resp.status_code)
    assert resp.get_json()["error"]
    assert count_rows("messages") == before


def test_reply_to_accepts_an_integer_and_none(client):
    _an, binh, message_id = _pair()
    _login(client, "an@example.com")
    chat = f"/chat/{binh['id']}"

    quoted = _post_json(client, f"/api/messages/{binh['id']}", {"body": "trả lời", "reply_to": message_id}, chat)
    assert quoted.status_code == 201
    assert quoted.get_json()["message"]["reply_to"]["id"] == message_id

    for missing in (None, 0):
        plain = _post_json(client, f"/api/messages/{binh['id']}", {"body": "không trả lời", "reply_to": missing}, chat)
        assert plain.status_code == 201, missing
        assert plain.get_json()["message"]["reply_to"] is None