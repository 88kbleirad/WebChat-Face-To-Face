"""Test tài nguyên: không rò connection, connection đóng khi có exception."""
import mysql.connector
import pytest
from conftest import TEST_DB, _admin_connect

import db


def _threads_connected() -> int:
    """Số connection đang mở (đo bằng 1 connection tạm, connection đó cũng được tính)."""
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW STATUS LIKE 'Threads_connected'")
            return int(cur.fetchone()[1])
    finally:
        conn.close()


def _count_api_logs() -> int:
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM `{TEST_DB}`.api_logs")
            return cur.fetchone()[0]
    finally:
        conn.close()


def test_200_calls_do_not_leak_connections():
    before = _threads_connected()
    for i in range(200):
        db.log_chat(f"sess-{i}", "user", f"tin nhắn {i}")
        db.log_api_usage(f"sess-{i}", "openai", "m", i, i, 10, 100, 200)
    after = _threads_connected()
    # mỗi lần gọi mở rồi đóng 1 connection -> số connection không được tăng
    assert after - before <= 1, f"rò connection: {before} -> {after}"
    assert _count_api_logs() == 200


def test_connection_closed_when_python_exception():
    holder = {}
    with pytest.raises(RuntimeError, match="boom"), db.connection_scope() as conn:
        holder["conn"] = conn
        raise RuntimeError("boom")
    assert holder["conn"].is_connected() is False


def test_connection_closed_when_sql_exception():
    holder = {}
    with pytest.raises(mysql.connector.Error), db.connection_scope() as conn:
        holder["conn"] = conn
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM bang_khong_ton_tai")
    assert holder["conn"].is_connected() is False


def test_sql_error_does_not_leak_connection_or_rows():
    """Lỗi SQL thật (tràn INT) vẫn phải đóng connection và không ghi dòng nào."""
    before = _threads_connected()
    for _ in range(20):
        with pytest.raises(mysql.connector.Error):
            db.log_api_usage("sess-overflow", "openai", "m", 2**31, 0, 1, 1, 1)
    assert _threads_connected() - before <= 1
    assert _count_api_logs() == 0
