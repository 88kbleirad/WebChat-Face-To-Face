"""Test log_chat: nội dung, giới hạn, role không hợp lệ, utf8mb4 round-trip."""
import pytest
from conftest import TEST_DB, _admin_connection_scope

import db


@pytest.fixture(scope="module")
def conn():
    """Connection admin autocommit dùng chung — SELECT không giữ transaction mở."""
    with _admin_connection_scope() as c:
        yield c


def _select_messages(cur, session_id):
    cur.execute(
        "SELECT role, message, CHAR_LENGTH(message), LENGTH(message) "
        f"FROM `{TEST_DB}`.conversations WHERE session_id=%s ORDER BY id",
        (session_id,),
    )
    return cur.fetchall()


def test_log_chat_inserts_correct_row(conn):
    db.log_chat("sess-1", "assistant", "Xin chào, tôi là chatbot local!")
    with conn.cursor() as cur:
        rows = _select_messages(cur, "sess-1")
    assert len(rows) == 1
    assert rows[0][0] == "assistant"
    assert rows[0][1] == "Xin chào, tôi là chatbot local!"


def test_log_chat_all_roles(conn):
    for role in ("user", "assistant", "system"):
        db.log_chat("sess-roles", role, f"nội dung {role}")
    with conn.cursor() as cur:
        rows = _select_messages(cur, "sess-roles")
    assert [r[0] for r in rows] == ["user", "assistant", "system"]


def test_log_chat_invalid_role_raises_clear_error(conn):
    """Role không thuộc ENUM phải báo lỗi rõ ràng."""
    with pytest.raises(Exception) as excinfo:
        db.log_chat("sess-bad-role", "hacker", "x")
    # Trong STRICT mode, MySQL báo lỗi rõ ràng
    assert "role" in str(excinfo.value)
    # Không được ghi nửa chừng
    with conn.cursor() as cur:
        rows = _select_messages(cur, "sess-bad-role")
    assert rows == []


def test_log_chat_empty_message(conn):
    db.log_chat("sess-empty", "user", "")
    with conn.cursor() as cur:
        rows = _select_messages(cur, "sess-empty")
    assert len(rows) == 1
    assert rows[0][1] == ""


def test_log_chat_text_boundary_65535_bytes(conn):
    """> 65.535 byte phải bị chặn; đúng 65.535 byte vẫn lưu được."""
    db.log_chat("sess-bndry", "user", "a" * 65535)
    with conn.cursor() as cur:
        rows = _select_messages(cur, "sess-bndry")
    assert len(rows) == 1
    assert rows[0][1] == "a" * 65535
    assert rows[0][3] == 65535  # LENGTH(message) = 65.535 byte

    # quá 65.535 byte bị chặn ở tầng Python (ValueError) trước khi ghi DB
    with pytest.raises(ValueError, match="message tối đa 65535 byte"):
        db.log_chat("sess-too-long", "user", "a" * 65536)
    with conn.cursor() as cur:
        rows = _select_messages(cur, "sess-too-long")
    assert rows == []


def test_log_chat_vietnamese_emoji_roundtrip(conn):
    """Tiếng Việt có dấu và emoji 4-byte phải round-trip nguyên vẹn."""
    msg = "Xin chào 👋 Tiếng Việt: ữ ộ ệ 🎓 д"
    db.log_chat("sess-utf8", "assistant", msg)
    with conn.cursor() as cur:
        rows = _select_messages(cur, "sess-utf8")
    assert rows[0][1] == msg
    # 4-byte (emoji) lưu đúng: CHAR_LENGTH tính theo ký tự, LENGTH theo byte
    assert rows[0][2] == len(msg)
    assert rows[0][3] > rows[0][2]  # có ký tự multi-byte


def test_log_chat_emoji_only_max_bytes(conn):
    """Chuỗi emoji đúng 65.535 byte lưu được, chars != bytes."""
    # 16383 emoji (4 byte/emoji) + 3 chữ "a" = 65.535 byte
    msg = "🎓" * 16383 + "aaa"
    db.log_chat("sess-emoji-max", "user", msg)
    with conn.cursor() as cur:
        rows = _select_messages(cur, "sess-emoji-max")
    assert rows[0][1] == msg
    assert rows[0][2] == 16386  # CHAR_LENGTH
    assert rows[0][3] == 65535  # LENGTH (byte)
