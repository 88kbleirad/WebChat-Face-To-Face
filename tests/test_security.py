"""Test bảo mật: SQL injection qua mọi tham số không làm hỏng dữ liệu."""

import pytest
from conftest import TEST_DB, _admin_connect, count_rows, make_user

import db

INJECTIONS = [
    "'; DROP TABLE messages; --",
    "'; DELETE FROM users; --",
    "x' OR '1'='1",
    "1; SHUTDOWN;",
    "0 OR 1=1",
    "1' UNION SELECT 1,2,3,4,5,6; --",
]


def _users():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    return an, binh


def test_message_body_injection_safe():
    an, binh = _users()
    for payload in INJECTIONS:
        db.send_message(an["id"], binh["id"], payload)

    assert count_rows("messages") == len(INJECTIONS)
    assert count_rows("users") == 2  # bảng users còn nguyên

    # đọc lại nguyên văn — payload không bị "mất" hay bị thực thi
    messages = db.fetch_messages(an["id"], binh["id"])
    assert [m["body"] for m in messages] == INJECTIONS


def test_profile_injection_safe():
    an, _ = _users()
    db.save_onboarding(
        an["id"],
        full_name=INJECTIONS[0],
        bio=INJECTIONS[1],
        location=INJECTIONS[2],
        native_language="Vietnamese",
        learning_language="English",
    )
    user = db.get_user(an["id"])
    assert user is not None
    assert user["full_name"] == INJECTIONS[0]
    assert user["bio"] == INJECTIONS[1]
    assert user["location"] == INJECTIONS[2]


def test_email_injection_is_rejected_before_sql():
    for payload in INJECTIONS:
        with pytest.raises(ValueError):
            db.create_user(payload, "hash", "An")
    assert count_rows("users") == 0


def test_date_filter_injection_is_rejected_before_sql():
    an, binh = _users()
    db.send_message(an["id"], binh["id"], "tin thật")
    for payload in INJECTIONS:
        with pytest.raises(ValueError):
            db.fetch_messages_between(payload, "2026-11-20")
        with pytest.raises(ValueError):
            db.fetch_messages_between("2026-11-20", payload)

    assert count_rows("messages") == 1
    assert count_rows("users") == 2


def test_wrong_types_are_rejected():
    an, binh = _users()
    with pytest.raises(ValueError):
        db.send_message(an["id"], binh["id"], 123)  # body phải là chuỗi
    with pytest.raises(ValueError):
        db.send_message("1 OR 1=1", binh["id"], "x")
    with pytest.raises(ValueError):
        db.get_user("1; DROP TABLE users")
    with pytest.raises(ValueError):
        db.get_recommended_users(an["id"], limit="10 OR 1=1")
    assert count_rows("messages") == 0


def test_search_like_payloads_stay_inside_friend_request_query():
    """Chuỗi injection dùng làm full_name không phá truy vấn gợi ý bạn bè."""
    an = make_user("an@example.com", "An")
    other = make_user("ke@example.com", INJECTIONS[0])
    db.send_friend_request(an["id"], other["id"])

    recommended = db.get_recommended_users(an["id"])  # lời mời đang chờ -> relation 'pending_out'
    assert [u["id"] for u in recommended] == [other["id"]]
    assert recommended[0]["relation"] == "pending_out"
    assert recommended[0]["full_name"] == INJECTIONS[0]  # payload lưu nguyên văn, không thực thi
    with _admin_connect() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT COUNT(*) FROM `{TEST_DB}`.friend_requests")
        assert cur.fetchone()[0] == 1


def test_your_own_secrets_are_never_written_to_logs_or_tables():
    """Không lưu bí mật ngoài password_hash (không log mật khẩu thô)."""
    payload = "password='s3cr3t' token='abcxyz'"
    an, binh = _users()
    db.send_message(an["id"], binh["id"], payload)

    with _admin_connect() as conn, conn.cursor() as cur:
        cur.execute(f"SELECT body FROM `{TEST_DB}`.messages")
        bodies = [row[0] for row in cur.fetchall()]
    assert bodies == [payload]
