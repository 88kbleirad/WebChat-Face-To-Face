"""Test các tính năng chat: đã đọc/chưa đọc, hộp thư, đang nhập, trả lời, sửa,
thu hồi, phân trang và tìm kiếm."""

import pytest
from conftest import be_friends, count_rows, make_user

import db


def _pair() -> tuple[dict, dict]:
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    be_friends(an["id"], binh["id"])
    return an, binh


# --------------------------------------------------------------------------- #
# Đã đọc / chưa đọc
# --------------------------------------------------------------------------- #
def test_unread_counts_and_mark_read():
    an, binh = _pair()

    assert db.count_unread(an["id"]) == 0
    db.send_message(binh["id"], an["id"], "tin 1")
    first = db.send_message(binh["id"], an["id"], "tin 2")

    assert db.count_unread(an["id"]) == 2
    assert db.count_unread(binh["id"]) == 0  # tin mình gửi không tính là chưa đọc
    assert db.get_friends(an["id"])[0]["unread"] == 2
    assert db.get_peer_last_read(an["id"], binh["id"]) == 0  # Bình chưa đọc gì

    assert db.mark_read(an["id"], binh["id"]) == first
    assert db.count_unread(an["id"]) == 0
    assert db.get_friends(an["id"])[0]["unread"] == 0
    # Bình thấy An đã đọc tới tin cuối -> hiện "Đã xem"
    assert db.get_peer_last_read(binh["id"], an["id"]) == first

    # con trỏ chỉ tiến, không lùi
    assert db.mark_read(an["id"], binh["id"]) == first


def test_mark_read_on_empty_conversation():
    an, binh = _pair()
    assert db.mark_read(an["id"], binh["id"]) == 0
    assert count_rows("chat_states") == 1
    assert db.count_unread(an["id"]) == 0


def test_recalled_messages_are_not_unread():
    an, binh = _pair()
    message_id = db.send_message(binh["id"], an["id"], "sắp thu hồi")
    assert db.count_unread(an["id"]) == 1

    assert db.delete_message(binh["id"], an["id"], message_id) is True
    assert db.count_unread(an["id"]) == 0
    assert db.fetch_messages(an["id"], binh["id"], query="thu hồi") == []


# --------------------------------------------------------------------------- #
# Hộp thư
# --------------------------------------------------------------------------- #
def test_inbox_lists_conversations_newest_first_with_unread():
    an, binh = _pair()
    chi = make_user("chi@example.com", "Chi")
    be_friends(an["id"], chi["id"])

    db.send_message(an["id"], binh["id"], "chào Bình")
    db.send_message(binh["id"], an["id"], "chào An")
    db.send_message(chi["id"], an["id"], "Chi đây")

    conversations = db.get_conversations(an["id"])
    assert [c["peer_id"] for c in conversations] == [chi["id"], binh["id"]]

    by_peer = {c["peer_id"]: c for c in conversations}
    assert by_peer[binh["id"]]["last_body"] == "chào An"
    assert by_peer[binh["id"]]["last_sender_id"] == binh["id"]
    assert by_peer[binh["id"]]["unread"] == 1
    assert by_peer[chi["id"]]["unread"] == 1

    db.mark_read(an["id"], binh["id"])
    by_peer = {c["peer_id"]: c for c in db.get_conversations(an["id"])}
    assert by_peer[binh["id"]]["unread"] == 0
    assert by_peer[chi["id"]]["unread"] == 1


def test_inbox_marks_recalled_last_message():
    an, binh = _pair()
    message_id = db.send_message(binh["id"], an["id"], "tin sẽ thu hồi")
    db.delete_message(binh["id"], an["id"], message_id)

    conversation = db.get_conversations(an["id"])[0]
    assert conversation["last_deleted_at"] is not None
    assert conversation["last_body"] == ""
    assert conversation["unread"] == 0


def test_inbox_is_empty_without_messages():
    an, _ = _pair()
    assert db.get_conversations(an["id"]) == []


# --------------------------------------------------------------------------- #
# Đang nhập...
# --------------------------------------------------------------------------- #
def test_typing_state():
    an, binh = _pair()
    assert db.is_typing(binh["id"], an["id"]) is False

    db.set_typing(binh["id"], an["id"])
    assert db.is_typing(binh["id"], an["id"]) is True
    assert db.is_typing(an["id"], binh["id"]) is False  # chỉ đúng chiều

    db.set_typing(binh["id"], an["id"])  # upsert: vẫn một dòng
    assert count_rows("typing_state") == 1

    with pytest.raises(ValueError):
        db.is_typing(binh["id"], an["id"], seconds=0)
    with pytest.raises(ValueError):
        db.set_typing(an["id"], an["id"])


# --------------------------------------------------------------------------- #
# Trả lời / sửa / thu hồi
# --------------------------------------------------------------------------- #
def test_reply_edit_and_recall():
    an, binh = _pair()
    original = db.send_message(an["id"], binh["id"], "tin gốc")
    reply_id = db.send_message(binh["id"], an["id"], "trả lời", reply_to_id=original)

    reply = db.get_message(reply_id)
    assert reply["reply_to_id"] == original
    assert reply["reply_body"] == "tin gốc"
    assert reply["reply_sender_id"] == an["id"]

    # trả lời tin của hội thoại khác bị chặn
    chi = make_user("chi@example.com", "Chi")
    be_friends(an["id"], chi["id"])
    other = db.send_message(an["id"], chi["id"], "hội thoại khác")
    with pytest.raises(ValueError, match="không nằm trong hội thoại"):
        db.send_message(binh["id"], an["id"], "sai hội thoại", reply_to_id=other)

    # sửa: chỉ người gửi
    assert db.edit_message(binh["id"], an["id"], original, "hack") is False
    assert db.edit_message(an["id"], binh["id"], original, "tin gốc (đã sửa)") is True
    edited = db.get_message(original)
    assert edited["body"] == "tin gốc (đã sửa)"
    assert edited["edited_at"] is not None

    # thu hồi: chỉ người gửi, nội dung bị xoá khỏi DB
    assert db.delete_message(binh["id"], an["id"], original) is False
    assert db.delete_message(an["id"], binh["id"], original) is True
    deleted = db.get_message(original)
    assert deleted["deleted_at"] is not None
    assert deleted["body"] == ""

    # không sửa / thu hồi lại tin đã thu hồi
    assert db.edit_message(an["id"], binh["id"], original, "sửa lại") is False
    assert db.delete_message(an["id"], binh["id"], original) is False

    # tin trả lời vẫn còn, trích dẫn biết tin gốc đã bị thu hồi
    still_there = db.get_message(reply_id)
    assert still_there["reply_deleted_at"] is not None
    assert still_there["body"] == "trả lời"


def test_edit_and_delete_validate_input():
    an, binh = _pair()
    message_id = db.send_message(an["id"], binh["id"], "nội dung")
    with pytest.raises(ValueError, match="không được để trống"):
        db.edit_message(an["id"], binh["id"], message_id, "   ")
    with pytest.raises(ValueError):
        db.edit_message(an["id"], binh["id"], message_id, "x" * (db.MAX_TEXT_BYTES + 1))
    assert db.edit_message(an["id"], binh["id"], 999, "không tồn tại") is False
    assert db.delete_message(an["id"], binh["id"], 999) is False


# --------------------------------------------------------------------------- #
# Phân trang + tìm kiếm
# --------------------------------------------------------------------------- #
def test_pagination_with_before_id():
    an, binh = _pair()
    ids = [db.send_message(an["id"], binh["id"], f"tin {i}") for i in range(5)]

    newest = db.fetch_messages(an["id"], binh["id"], limit=2)
    assert [m["id"] for m in newest] == [ids[3], ids[4]]

    older = db.fetch_messages(an["id"], binh["id"], limit=2, before_id=ids[3])
    assert [m["id"] for m in older] == [ids[1], ids[2]]

    oldest = db.fetch_messages(an["id"], binh["id"], limit=2, before_id=ids[1])
    assert [m["id"] for m in oldest] == [ids[0]]


def test_search_inside_conversation_escapes_wildcards():
    an, binh = _pair()
    chi = make_user("chi@example.com", "Chi")
    be_friends(an["id"], chi["id"])
    db.send_message(an["id"], binh["id"], "giảm 20% hôm nay")
    db.send_message(an["id"], binh["id"], "tin thường")
    db.send_message(an["id"], chi["id"], "giảm 20% ở hội thoại khác")

    found = db.fetch_messages(an["id"], binh["id"], query="20%")
    assert [m["body"] for m in found] == ["giảm 20% hôm nay"]  # chỉ trong cặp này
    assert [m["body"] for m in db.fetch_messages(an["id"], binh["id"], query="thường")] == ["tin thường"]
    assert db.fetch_messages(an["id"], binh["id"], query="20_") == []  # _ không phải wildcard
    assert db.fetch_messages(an["id"], binh["id"], query="không có gì") == []

    with pytest.raises(ValueError, match="query"):
        db.fetch_messages(an["id"], binh["id"], query="x" * 101)