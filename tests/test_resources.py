"""Test tài nguyên: không rò connection, connection đóng khi có exception."""

import pytest
from conftest import TEST_DB, _admin_connect, count_rows, make_user
from mysql.connector import Error as MySQLError

import db


def _threads_connected() -> int:
    """Số connection đang mở (connection tạm dùng để đo cũng được tính)."""
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW STATUS LIKE 'Threads_connected'")
            return int(cur.fetchone()[1])
    finally:
        conn.close()


def test_200_calls_do_not_leak_connections():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")

    before = _threads_connected()
    for i in range(200):
        db.send_message(an["id"], binh["id"], f"tin nhắn {i}")
        db.fetch_messages(an["id"], binh["id"], limit=5)
    after = _threads_connected()

    # mỗi lần gọi mở rồi đóng 1 connection -> số connection không được tăng
    assert after - before <= 1, f"rò connection: {before} -> {after}"
    assert count_rows("messages") == 200


def test_connection_closed_when_python_exception():
    holder = {}
    with pytest.raises(RuntimeError, match="boom"), db.connection_scope() as conn:
        holder["conn"] = conn
        raise RuntimeError("boom")
    assert holder["conn"].is_connected() is False


def test_connection_closed_when_sql_exception():
    holder = {}
    with pytest.raises(MySQLError), db.connection_scope() as conn:
        holder["conn"] = conn
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bang_khong_ton_tai")
    assert holder["conn"].is_connected() is False


def test_sql_error_does_not_leak_connection_or_rows():
    """Lỗi SQL thật (dữ liệu vượt kích thước cột TEXT) vẫn đóng connection, không ghi dòng nào."""
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    user_a_id, user_b_id = sorted((an["id"], binh["id"]))

    before = _threads_connected()
    for _ in range(20):
        with pytest.raises(MySQLError):
            with db.connection_scope() as conn, conn.cursor() as cur:
                cur.execute(
                    f"INSERT INTO `{TEST_DB}`.messages (user_a_id, user_b_id, sender_id, body) "
                    "VALUES (%s, %s, %s, %s)",
                    (user_a_id, user_b_id, an["id"], "x" * (db.MAX_TEXT_BYTES + 100)),
                )

    assert _threads_connected() - before <= 1
    assert count_rows("messages") == 0


def test_validation_errors_never_touch_database():
    """Dữ liệu sai bị chặn ở lớp kiểm tra -> không mở connection nào."""
    an = make_user("an@example.com", "An")
    before = _threads_connected()
    for _ in range(50):
        with pytest.raises(ValueError):
            db.send_message(an["id"], an["id"], "tự nhắn")
        with pytest.raises(ValueError):
            db.create_user("email-sai", "hash", "An")
    assert _threads_connected() - before <= 1
