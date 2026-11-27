"""Test tầng bạn bè: gửi/chấp nhận/từ chối lời mời, danh sách, gợi ý."""

import pytest
from conftest import TEST_DB, _admin_connect, be_friends, count_rows, make_user

import db


def test_send_friend_request_creates_pending_row():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")

    request_id = db.send_friend_request(an["id"], binh["id"])

    request = db.get_friend_request_between(an["id"], binh["id"])
    assert request is not None
    assert request["id"] == request_id
    assert request["status"] == "pending"
    assert request["sender_id"] == an["id"]
    assert request["recipient_id"] == binh["id"]
    assert request["responded_at"] is None


def test_send_friend_request_rejects_self_and_unknown_recipient():
    an = make_user("an@example.com", "An")
    with pytest.raises(ValueError, match="chính mình"):
        db.send_friend_request(an["id"], an["id"])
    with pytest.raises(ValueError, match="không tồn tại"):
        db.send_friend_request(an["id"], 999)


def test_send_friend_request_rejects_duplicate_pending():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    db.send_friend_request(an["id"], binh["id"])

    with pytest.raises(ValueError, match="đang chờ xử lý"):
        db.send_friend_request(binh["id"], an["id"])  # gửi ngược lại cũng bị chặn


def test_send_friend_request_rejects_when_already_friends():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    request_id = db.send_friend_request(an["id"], binh["id"])
    assert db.accept_friend_request(binh["id"], request_id)

    with pytest.raises(ValueError, match="đã là bạn bè"):
        db.send_friend_request(an["id"], binh["id"])


def test_accept_creates_friendship_for_both_sides():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    request_id = db.send_friend_request(an["id"], binh["id"])

    assert db.accept_friend_request(binh["id"], request_id) is True

    assert [f["id"] for f in db.get_friends(an["id"])] == [binh["id"]]
    assert [f["id"] for f in db.get_friends(binh["id"])] == [an["id"]]
    assert db.get_friend_ids(an["id"]) == {binh["id"]}

    request = db.get_friend_request_between(an["id"], binh["id"])
    assert request is not None
    assert request["status"] == "accepted"
    assert request["responded_at"] is not None


def test_accept_only_by_recipient_and_only_once():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    request_id = db.send_friend_request(an["id"], binh["id"])

    assert db.accept_friend_request(an["id"], request_id) is False  # người gửi không được tự chấp nhận
    assert db.accept_friend_request(binh["id"], request_id) is True
    assert db.accept_friend_request(binh["id"], request_id) is False  # đã xử lý rồi
    assert db.get_friends(an["id"]) != []


def test_reject_keeps_pair_without_friendship():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    request_id = db.send_friend_request(an["id"], binh["id"])

    assert db.reject_friend_request(binh["id"], request_id) is True
    assert db.get_friends(an["id"]) == []
    assert db.get_friends(binh["id"]) == []

    request = db.get_friend_request_between(an["id"], binh["id"])
    assert request is not None
    assert request["status"] == "rejected"


def test_resend_after_reject_reuses_single_row():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    request_id = db.send_friend_request(an["id"], binh["id"])
    db.reject_friend_request(binh["id"], request_id)

    new_id = db.send_friend_request(binh["id"], an["id"])  # Bình chủ động mời lại

    assert new_id == request_id  # mỗi cặp chỉ có một dòng
    request = db.get_friend_request_between(an["id"], binh["id"])
    assert request is not None
    assert request["status"] == "pending"
    assert request["sender_id"] == binh["id"]
    assert request["recipient_id"] == an["id"]
    assert request["responded_at"] is None

    with _admin_connect() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM `{TEST_DB}`.friend_requests")
        assert cur.fetchone()[0] == 1


def test_incoming_outgoing_and_accepted_lists():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    chi = make_user("chi@example.com", "Chi")

    incoming_id = db.send_friend_request(binh["id"], an["id"])
    outgoing_id = db.send_friend_request(an["id"], chi["id"])
    db.accept_friend_request(an["id"], incoming_id)

    incoming = db.get_incoming_requests(an["id"])
    outgoing = db.get_outgoing_requests(an["id"])
    assert incoming == []  # đã chấp nhận nên không còn "đang chờ"
    assert [r["request_id"] for r in outgoing] == [outgoing_id]
    assert outgoing[0]["full_name"] == "Chi"

    accepted = db.get_accepted_requests(binh["id"], limit=10)
    assert [r["id"] for r in accepted] == [an["id"]]  # người đã chấp nhận lời mời của Bình
    assert db.count_pending_requests(chi["id"]) == 1
    assert db.count_pending_requests(an["id"]) == 0


def test_count_pending_requests_and_missing_request_ids():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    request_id = db.send_friend_request(an["id"], binh["id"])

    assert db.count_pending_requests(binh["id"]) == 1
    assert db.accept_friend_request(binh["id"], 999) is False  # lời mời không tồn tại
    assert db.accept_friend_request(binh["id"], request_id) is True
    assert db.reject_friend_request(binh["id"], request_id) is False  # đã chấp nhận rồi
    with pytest.raises(ValueError):
        db.accept_friend_request(binh["id"], 0)


def test_remove_friend_keeps_messages_and_allows_reconnect():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    be_friends(an["id"], binh["id"])
    db.send_message(an["id"], binh["id"], "còn lịch sử")

    assert db.remove_friend(an["id"], binh["id"]) is True
    assert db.get_friends(an["id"]) == []
    assert db.get_friends(binh["id"]) == []
    assert count_rows("messages") == 1  # tin nhắn không bị xoá theo
    assert db.remove_friend(an["id"], binh["id"]) is False  # giờ không còn là bạn

    request_id = db.send_friend_request(an["id"], binh["id"])
    assert db.accept_friend_request(binh["id"], request_id) is True
    assert [f["id"] for f in db.get_friends(an["id"])] == [binh["id"]]


def test_recommended_users_exclude_self_friends_and_prioritize_language_match():
    an = make_user("an@example.com", "An", native_language="Vietnamese", learning_language="English")
    match = make_user("match@example.com", "Match", native_language="English", learning_language="Vietnamese")
    other = make_user("other@example.com", "Other", native_language="French", learning_language="German")
    friend = make_user("friend@example.com", "Friend", native_language="English", learning_language="Vietnamese")
    db.create_user("chua-onboard@example.com", "hash", "Chưa khai báo")  # is_onboarded = 0

    request_id = db.send_friend_request(an["id"], friend["id"])
    db.accept_friend_request(friend["id"], request_id)

    recommended = db.get_recommended_users(an["id"], limit=12)
    ids = [u["id"] for u in recommended]

    assert ids == [match["id"], other["id"]]  # bạn bè và người chưa onboarding bị loại
    assert recommended[0]["language_match"] in (1, "1")
    assert recommended[1]["language_match"] in (0, "0")
    assert recommended[0]["relation"] is None  # chưa có lời mời nào


def test_recommended_users_report_relation_state():
    an = make_user("an@example.com", "An")
    pending_out = make_user("po@example.com", "Pending Out")
    pending_in = make_user("pi@example.com", "Pending In")
    rejected = make_user("rj@example.com", "Rejected")
    accepted = make_user("ac@example.com", "Accepted")

    db.send_friend_request(an["id"], pending_out["id"])  # mình đã mời
    db.send_friend_request(pending_in["id"], an["id"])  # họ mời mình
    rejected_id = db.send_friend_request(an["id"], rejected["id"])
    db.reject_friend_request(rejected["id"], rejected_id)
    accepted_id = db.send_friend_request(an["id"], accepted["id"])
    db.accept_friend_request(accepted["id"], accepted_id)

    recommended = {u["id"]: u for u in db.get_recommended_users(an["id"], limit=12)}
    assert set(recommended) == {pending_out["id"], pending_in["id"], rejected["id"]}
    assert recommended[pending_out["id"]]["relation"] == "pending_out"
    assert recommended[pending_in["id"]]["relation"] == "pending_in"
    assert recommended[rejected["id"]]["relation"] == "rejected"

    # người đang chờ được xếp lên đầu, lời mời bị từ chối xuống cuối
    ordered = [u["relation"] for u in db.get_recommended_users(an["id"], limit=12)]
    assert set(ordered[:2]) == {"pending_out", "pending_in"}
    assert ordered[-1] == "rejected"


def test_recommended_users_respects_limit_and_rejects_invalid_ids():
    an = make_user("an@example.com", "An")
    for i in range(5):
        make_user(f"user{i}@example.com", f"User {i}")
    assert len(db.get_recommended_users(an["id"], limit=2)) == 2
    with pytest.raises(ValueError):
        db.get_recommended_users(0)
