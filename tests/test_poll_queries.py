"""Test tối ưu số truy vấn: ngữ cảnh hội thoại 1 truy vấn, mỗi lần poll ≤ 3 truy vấn,
và chỉ cập nhật ``last_seen_at`` khi bản ghi đã cũ hơn 30 giây."""

import re
from contextlib import contextmanager
from datetime import datetime, timedelta

import pytest
from conftest import TEST_DB, _admin_connect, be_friends, make_user

import app as webapp
import db

CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
PASSWORD = "matkhau123"
APP_TABLES_RE = re.compile(
    r"\b(users|messages|message_reactions|chat_states|typing_state|friend_requests|user_blocks)\b"
)


@contextmanager
def _capture_queries():
    """Bắt lại đúng các câu SQL mà db.py phát ra."""
    captured: list[str] = []
    real_scope = db.connection_scope

    @contextmanager
    def spy_scope():
        with real_scope() as conn:
            real_cursor = conn.cursor

            def cursor(*args, **kwargs):
                cur = real_cursor(*args, **kwargs)
                real_execute = cur.execute

                def execute(sql, params=None):
                    captured.append(sql)
                    if params is None:
                        return real_execute(sql)
                    return real_execute(sql, params)

                cur.execute = execute
                return cur

            conn.cursor = cursor
            yield conn

    db.connection_scope = spy_scope
    try:
        yield captured
    finally:
        db.connection_scope = real_scope


def _friends_pair() -> tuple[dict, dict]:
    an = make_user("an@example.com", "Nguyễn Văn An")
    binh = make_user("binh@example.com", "Trần Thị Bình")
    be_friends(an["id"], binh["id"])
    return an, binh


def _set_last_seen(user_id: int, when: datetime) -> None:
    with _admin_connect() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE `{TEST_DB}`.users SET last_seen_at = %s WHERE id = %s", (when, user_id))
        conn.commit()


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


def _login(client, email: str) -> None:
    token = CSRF_RE.search(client.get("/login").get_data(as_text=True)).group(1)
    resp = client.post("/login", data={"email": email, "password": PASSWORD, "csrf_token": token})
    assert resp.status_code == 302, resp.status_code


def _app_queries(captured: list[str]) -> list[str]:
    return [sql for sql in captured if APP_TABLES_RE.search(sql)]


# --------------------------------------------------------------------------- #
# Tầng db
# --------------------------------------------------------------------------- #
def test_get_chat_context_returns_relation_and_state_in_one_query():
    an, binh = _friends_pair()
    message_id = db.send_message(an["id"], binh["id"], "xin chào")
    db.mark_read(binh["id"], an["id"])
    db.set_typing(binh["id"], an["id"])

    with _capture_queries() as captured:
        context = db.get_chat_context(an["id"], binh["id"])

    assert len(_app_queries(captured)) == 1
    assert context is not None
    assert context["id"] == binh["id"]
    assert context["full_name"] == "Trần Thị Bình"
    assert context["relation_status"] == "accepted"
    assert int(context["peer_last_read_id"]) == message_id
    assert bool(context["peer_typing"]) is True


def test_get_chat_context_returns_none_for_stranger():
    an = make_user("an@example.com", "An")
    chi = make_user("chi@example.com", "Chi")
    assert db.get_chat_context(an["id"], chi["id"]) is None

    # lời mời đang chờ cũng chưa phải bạn bè
    db.send_friend_request(an["id"], chi["id"])
    assert db.get_chat_context(an["id"], chi["id"]) is None


def test_get_chat_context_rejects_invalid_input():
    an = make_user("an@example.com", "An")
    with pytest.raises(ValueError):
        db.get_chat_context(an["id"], an["id"])  # chính mình
    with pytest.raises(ValueError):
        db.get_chat_context("1 OR 1=1", an["id"])


def test_fetch_poll_batch_matches_fetch_messages_semantics():
    an, binh = _friends_pair()
    ids = [
        db.send_message(an["id"] if index % 2 == 0 else binh["id"], binh["id"] if index % 2 == 0 else an["id"], f"tin {index}")
        for index in range(30)
    ]

    messages, recent, pinned = db.fetch_poll_batch(an["id"], binh["id"], after_id=ids[9], limit=5, recent_limit=3)
    assert [m["body"] for m in messages] == ["tin 10", "tin 11", "tin 12", "tin 13", "tin 14"]
    assert [m["body"] for m in recent] == ["tin 27", "tin 28", "tin 29"]
    assert pinned == []
    assert [m["id"] for m in messages] == [
        m["id"] for m in db.fetch_messages(an["id"], binh["id"], after_id=ids[9], limit=5)
    ]
    assert [m["id"] for m in recent] == [m["id"] for m in db.fetch_messages(an["id"], binh["id"], limit=3)]

    # tin được lấy 2 lần (vừa mới vừa nằm trong recent) vẫn trả về đúng ở cả hai danh sách
    messages, recent, _pinned = db.fetch_poll_batch(an["id"], binh["id"], after_id=ids[28], limit=10, recent_limit=5)
    assert [m["body"] for m in messages] == ["tin 29"]
    assert [m["body"] for m in recent] == [f"tin {index}" for index in range(25, 30)]


def test_fetch_poll_batch_before_and_search_and_empty():
    an, binh = _friends_pair()
    ids = [db.send_message(an["id"], binh["id"], f"tin {index}") for index in range(12)]

    older, recent, _pinned = db.fetch_poll_batch(an["id"], binh["id"], before_id=ids[6], limit=3, recent_limit=2)
    assert [m["body"] for m in older] == ["tin 3", "tin 4", "tin 5"]
    assert [m["body"] for m in recent] == ["tin 10", "tin 11"]
    assert [m["id"] for m in older] == [
        m["id"] for m in db.fetch_messages(an["id"], binh["id"], before_id=ids[6], limit=3)
    ]

    nothing, recent, _pinned = db.fetch_poll_batch(an["id"], binh["id"], after_id=ids[-1], limit=5, recent_limit=2)
    assert nothing == []
    assert len(recent) == 2

    found, _recent, _pinned = db.fetch_poll_batch(an["id"], binh["id"], limit=10, recent_limit=2, query="tin 7")
    assert [m["body"] for m in found] == ["tin 7"]


def test_fetch_poll_batch_uses_one_query():
    an, binh = _friends_pair()
    db.send_message(an["id"], binh["id"], "một tin")

    with _capture_queries() as captured:
        db.fetch_poll_batch(an["id"], binh["id"], after_id=0, limit=50, recent_limit=20)

    assert len(_app_queries(captured)) == 1


def test_poll_batch_carries_pinned_without_an_extra_query():
    """Tin ghim phải đi kèm trong chính câu SQL đọc tin nhắn, không thêm truy vấn."""
    an, binh = _friends_pair()
    ids = [db.send_message(an["id"], binh["id"], f"tin {index}") for index in range(3)]
    assert db.set_pinned(binh["id"], an["id"], ids[0], True) is True
    assert db.set_pinned(an["id"], binh["id"], ids[2], True) is True

    with _capture_queries() as captured:
        messages, recent, pinned = db.fetch_poll_batch(an["id"], binh["id"], after_id=0)

    assert len(_app_queries(captured)) == 1
    assert [row["id"] for row in pinned] == [ids[2], ids[0]]  # ghim mới nhất trước
    assert all(row["pinned_at"] is not None for row in pinned)
    assert all(row["body"] for row in pinned)  # row đầy đủ như ``messages``
    assert [m["id"] for m in messages] == ids  # nhánh ghim không lấn nhánh tin thường
    assert recent != []
    assert [row["id"] for row in pinned] == [row["id"] for row in db.get_pinned(an["id"], binh["id"])]


def test_poll_batch_pinned_branch_ignores_search_query():
    """Panel tin ghim là ghim của cả hội thoại, không lọc theo từ khoá tìm kiếm."""
    an, binh = _friends_pair()
    pinned = db.send_message(an["id"], binh["id"], "nội dung đặc biệt")
    db.send_message(an["id"], binh["id"], "tin thường")
    assert db.set_pinned(an["id"], binh["id"], pinned, True) is True

    found, _recent, pinned_rows = db.fetch_poll_batch(an["id"], binh["id"], query="tin thường")

    assert [m["body"] for m in found] == ["tin thường"]
    assert [row["id"] for row in pinned_rows] == [pinned]


def test_poll_batch_carries_reactions_without_an_extra_query():
    """Cảm xúc phải đi kèm trong chính câu SQL đọc tin nhắn, không thêm truy vấn."""
    an, binh = _friends_pair()
    message_id = db.send_message(an["id"], binh["id"], "tin có cảm xúc")
    db.set_reaction(binh["id"], an["id"], message_id, "❤️")

    with _capture_queries() as captured:
        messages, _recent, _pinned = db.fetch_poll_batch(an["id"], binh["id"], after_id=0)

    assert len(_app_queries(captured)) == 1
    assert db.parse_reactions(messages[0]["reactions_raw"]) == [
        {"user_id": binh["id"], "emoji": "❤️"}
    ]


def test_touch_last_seen_only_when_stale():
    an = make_user("an@example.com", "An")

    _set_last_seen(an["id"], datetime.now() - timedelta(seconds=5))
    fresh = db.get_user(an["id"])["last_seen_at"]
    db.touch_last_seen(an["id"])
    assert db.get_user(an["id"])["last_seen_at"] == fresh  # mới cập nhật -> không ghi lại

    _set_last_seen(an["id"], datetime.now() - timedelta(seconds=60))
    stale = db.get_user(an["id"])["last_seen_at"]
    db.touch_last_seen(an["id"])
    assert db.get_user(an["id"])["last_seen_at"] > stale  # đã cũ -> cập nhật

    _set_last_seen(an["id"], None)
    db.touch_last_seen(an["id"])
    assert db.get_user(an["id"])["last_seen_at"] is not None  # chưa từng thấy -> cập nhật


# --------------------------------------------------------------------------- #
# Route /api/messages
# --------------------------------------------------------------------------- #
def test_poll_uses_at_most_three_queries(client):
    an, binh = _friends_pair()
    for index in range(30):
        db.send_message(an["id"], binh["id"], f"tin {index}")
    db.mark_read(binh["id"], an["id"])
    last_id = db.fetch_messages(an["id"], binh["id"])[-1]["id"]
    db.set_reaction(binh["id"], an["id"], last_id, "🎉")
    _set_last_seen(binh["id"], datetime.now())  # Bình đang hoạt động
    _login(client, "an@example.com")

    with _capture_queries() as captured:
        resp = client.get(f"/api/messages/{binh['id']}?after={last_id}")

    assert resp.status_code == 200
    # 3 truy vấn: nạp phiên đăng nhập (before_request) + ngữ cảnh hội thoại + tin nhắn
    assert len(_app_queries(captured)) <= 3, _app_queries(captured)
    data = resp.get_json()
    assert data["messages"] == []
    assert len(data["recent"]) == 20
    assert data["recent"][-1]["reactions"] == [{"user_id": binh["id"], "emoji": "🎉"}]
    assert data["peer_last_read_id"] == last_id
    assert data["peer_online"] is True
    assert data["peer_typing"] is False
    assert data["has_more"] is False


def test_poll_does_not_rewrite_fresh_presence(client):
    an, binh = _friends_pair()
    db.send_message(an["id"], binh["id"], "xin chào")
    _login(client, "an@example.com")
    client.get(f"/api/messages/{binh['id']}")  # lần đầu: last_seen_at được ghi

    with _capture_queries() as captured:
        resp = client.get(f"/api/messages/{binh['id']}")

    assert resp.status_code == 200
    queries = _app_queries(captured)
    assert not [sql for sql in queries if sql.strip().upper().startswith("UPDATE")], queries
    assert len(queries) <= 3, queries


def test_poll_rejects_non_friend_and_bad_params(client):
    an = make_user("an@example.com", "An")
    chi = make_user("chi@example.com", "Chi")
    _login(client, "an@example.com")

    assert client.get(f"/api/messages/{chi['id']}").status_code == 403

    be_friends(an["id"], chi["id"])
    assert client.get(f"/api/messages/{chi['id']}?after=abc").status_code == 400
    assert client.get(f"/api/messages/{chi['id']}?before=-5").status_code == 400


def test_poll_requires_login(client):
    an = make_user("an@example.com", "An")
    resp = client.get(f"/api/messages/{an['id']}")
    assert resp.status_code == 401
