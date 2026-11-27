"""Test tầng tin nhắn: gửi, đọc theo cặp, phân trang theo id, kiểm tra dữ liệu."""

import pytest
from conftest import TEST_DB, _admin_connect, make_user

import db

from mysql.connector import Error as MySQLError


def _two_users():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    return an, binh


def test_send_message_stores_sorted_pair():
    an, binh = _two_users()

    message_id = db.send_message(an["id"], binh["id"], "Chào Bình!")

    assert message_id > 0
    with _admin_connect() as conn, conn.cursor() as cur:
        cur.execute(
            f"SELECT user_a_id, user_b_id, sender_id, body FROM `{TEST_DB}`.messages WHERE id = %s",
            (message_id,),
        )
        user_a_id, user_b_id, sender_id, body = cur.fetchone()
    assert user_a_id < user_b_id  # luôn xếp nhỏ trước
    assert {user_a_id, user_b_id} == {an["id"], binh["id"]}
    assert sender_id == an["id"]
    assert body == "Chào Bình!"


def test_fetch_messages_returns_both_directions_oldest_first():
    an, binh = _two_users()
    db.send_message(an["id"], binh["id"], "tin 1")
    db.send_message(binh["id"], an["id"], "tin 2")
    db.send_message(an["id"], binh["id"], "tin 3")

    for viewer, peer in ((an, binh), (binh, an)):
        messages = db.fetch_messages(viewer["id"], peer["id"])
        assert [m["body"] for m in messages] == ["tin 1", "tin 2", "tin 3"]
        assert len({m["id"] for m in messages}) == 3
    assert db.count_messages(an["id"], binh["id"]) == 3


def test_fetch_messages_after_id_for_polling():
    an, binh = _two_users()
    first = db.send_message(an["id"], binh["id"], "tin 1")
    second = db.send_message(binh["id"], an["id"], "tin 2")

    messages = db.fetch_messages(an["id"], binh["id"], after_id=first)
    assert [m["id"] for m in messages] == [second]
    assert db.fetch_messages(an["id"], binh["id"], after_id=second) == []


def test_fetch_messages_limit_keeps_newest():
    an, binh = _two_users()
    for i in range(5):
        db.send_message(an["id"], binh["id"], f"tin {i}")

    messages = db.fetch_messages(an["id"], binh["id"], limit=2)
    assert [m["body"] for m in messages] == ["tin 3", "tin 4"]  # 2 tin mới nhất, vẫn cũ → mới


def test_messages_of_different_pairs_are_isolated():
    an, binh = _two_users()
    chi = make_user("chi@example.com", "Chi")
    db.send_message(an["id"], binh["id"], "cho Bình")
    db.send_message(an["id"], chi["id"], "cho Chi")

    assert [m["body"] for m in db.fetch_messages(an["id"], binh["id"])] == ["cho Bình"]
    assert [m["body"] for m in db.fetch_messages(chi["id"], an["id"])] == ["cho Chi"]


def test_get_message_returns_row_or_raises():
    an, binh = _two_users()
    message_id = db.send_message(an["id"], binh["id"], "nội dung")

    message = db.get_message(message_id)
    assert message["id"] == message_id
    assert message["body"] == "nội dung"
    assert message["created_at"] is not None

    with pytest.raises(ValueError, match="Không tìm thấy tin nhắn"):
        db.get_message(999)


@pytest.mark.parametrize("body", ["", "   ", "\n\t "])
def test_send_message_rejects_empty_body(body):
    an, binh = _two_users()
    with pytest.raises(ValueError, match="không được để trống"):
        db.send_message(an["id"], binh["id"], body)


def test_send_message_rejects_too_long_body():
    an, binh = _two_users()
    with pytest.raises(ValueError, match="byte"):
        db.send_message(an["id"], binh["id"], "x" * (db.MAX_TEXT_BYTES + 1))


def test_send_message_rejects_self_and_unknown_recipient():
    an, _ = _two_users()
    with pytest.raises(ValueError, match="chính mình"):
        db.send_message(an["id"], an["id"], "tự nói chuyện")
    with pytest.raises(ValueError, match="không tồn tại"):
        db.send_message(an["id"], 999, "gửi cho ma")


def test_send_message_keeps_unicode_and_emoji():
    an, binh = _two_users()
    body = "Xin chào 👋 — tiếng Việt có dấu, 日本語も OK"
    message_id = db.send_message(an["id"], binh["id"], body)
    assert db.get_message(message_id)["body"] == body


def test_database_rejects_message_for_unknown_user():
    """Khoá ngoại chặn dữ liệu rác, kể cả khi ghi thẳng không qua db.py."""
    an, _ = _two_users()
    with _admin_connect() as conn, conn.cursor() as cur:
        with pytest.raises(MySQLError) as excinfo:
            cur.execute(
                f"INSERT INTO `{TEST_DB}`.messages (user_a_id, user_b_id, sender_id, body) "
                "VALUES (%s, %s, %s, 'rác')",
                (an["id"], 9999, an["id"]),
            )
        assert excinfo.value.errno == 1452  # ER_NO_REFERENCED_ROW_2


def test_fetch_messages_validates_ids():
    an, binh = _two_users()
    with pytest.raises(ValueError):
        db.fetch_messages(an["id"], an["id"])  # chat với chính mình
    with pytest.raises(ValueError):
        db.fetch_messages(an["id"], binh["id"], after_id=-1)
