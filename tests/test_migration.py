"""Test migration 003: chạy hai lần liên tiếp phải idempotent, dữ liệu cũ còn nguyên,
và cấu trúc từng bảng sau migration phải trùng khít schema.sql mới.

Cách làm: dựng database tạm từ ``tests/fixtures/schema_v1.sql`` (bản schema.sql của HEAD,
chưa có session_version / pinned_at / user_blocks), nạp dữ liệu mẫu, chạy migration 003 hai
lần, rồi đối chiếu cấu trúc với database ``webchat_db_test`` mà conftest đã dựng từ
schema.sql hiện tại — so sánh bằng information_schema, không bằng mắt.
"""
from contextlib import contextmanager
from pathlib import Path

import mysql.connector
import pytest
from conftest import REPO_ROOT, TEST_DB, _admin_connect

# Database tạm riêng của test này (không đụng webchat_db_test lẫn webchat_db thật)
MIG_DB = "webchat_db_mig_test"
FIXTURE_V1 = REPO_ROOT / "tests" / "fixtures" / "schema_v1.sql"
MIGRATION_003 = REPO_ROOT / "migrations" / "003_blocks_pins_session_version.sql"
# 007 sửa bảng ``messages`` — cũng là bảng được so với schema.sql, nên phải chạy để phép so
# sánh "DB cũ + migrations" == "schema.sql mới" còn đúng. (004–006 chỉ đụng message_attachments,
# bảng không nằm trong TABLES của file này.)
MIGRATION_007 = REPO_ROOT / "migrations" / "007_message_op_id_delivery.sql"
# 008 chỉ thêm index cho ``messages`` — cũng là bảng được so với schema.sql, nên chạy để
# "DB cũ + migrations" trùng khít "schema.sql mới".
MIGRATION_008 = REPO_ROOT / "migrations" / "008_messages_pinned_index.sql"

TABLES = (
    "users",
    "friend_requests",
    "messages",
    "message_reactions",
    "chat_states",
    "typing_state",
    "user_blocks",
)

INSERT_USERS = (
    "INSERT INTO users (id, email, password_hash, full_name) VALUES "
    "(%s, %s, 'hash', %s)"
)


def _statements(path: Path, db_name: str | None = None) -> list[str]:
    """Đọc file .sql và tách thành các câu lệnh (bỏ dòng chú thích và dòng rỗng).

    ``db_name`` khác None thì thay tên database ``webchat_db`` trong file — giống hệt
    cách conftest dựng database test. Dòng bắt đầu bằng ``--`` bị bỏ trước khi tách, để dấu
    ``;`` nằm trong chú thích (ví dụ phần giải thích cú pháp MariaDB) không cắt sai câu lệnh.
    """
    content = path.read_text(encoding="utf-8")
    if db_name is not None:
        content = content.replace("webchat_db", db_name)
    content = "\n".join(
        line for line in content.splitlines() if not line.strip().startswith("--")
    )
    return [stmt.strip() for stmt in content.split(";") if stmt.strip()]


def _exec(conn, sql, params=None):
    with conn.cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def _seed(conn) -> None:
    """Nạp dữ liệu mẫu vào mọi bảng của schema cũ (id cố định để dễ đối chiếu)."""
    with conn.cursor() as cur:
        cur.executemany(
            INSERT_USERS,
            [
                (1, "an@example.com", "An"),
                (2, "binh@example.com", "Bình"),
                (3, "chi@example.com", "Chi"),
            ],
        )
        cur.execute(
            "INSERT INTO friend_requests (id, sender_id, recipient_id, status) VALUES "
            "(1, 1, 2, 'pending'), (2, 1, 3, 'accepted')"
        )
        cur.execute(
            "INSERT INTO messages (id, user_a_id, user_b_id, sender_id, body) VALUES "
            "(1, 1, 2, 1, 'tin một'), (2, 1, 2, 2, 'tin hai')"
        )
        cur.execute(
            "INSERT INTO message_reactions (message_id, user_id, emoji) VALUES "
            "(1, 2, '👍'), (2, 1, '❤️')"
        )
        cur.execute(
            "INSERT INTO chat_states (user_id, peer_id, last_read_message_id) VALUES (1, 2, 2)"
        )
        cur.execute(
            "INSERT INTO typing_state (user_id, peer_id, typing_at) VALUES (1, 2, '2026-01-01 00:00:00')"
        )
    conn.commit()


def _column_rows(conn, db_name: str, table: str) -> list[tuple]:
    """Danh sách (column_name, data_type, is_nullable, column_default, ordinal_position)."""
    return _exec(
        conn,
        """
        SELECT column_name, data_type, is_nullable, column_default, ordinal_position
          FROM information_schema.COLUMNS
         WHERE table_schema = %s AND table_name = %s
         ORDER BY ordinal_position
        """,
        (db_name, table),
    )


def _signature(conn, db_name: str, table: str) -> dict:
    """Chữ ký ràng buộc của một bảng: khoá chính, khoá ngoại, CHECK, engine, charset."""
    pk = _exec(
        conn,
        """
        SELECT GROUP_CONCAT(column_name ORDER BY seq_in_index)
          FROM information_schema.STATISTICS
         WHERE table_schema = %s AND table_name = %s AND index_name = 'PRIMARY'
        """,
        (db_name, table),
    )[0][0]
    fks = set(
        _exec(
            conn,
            """
            SELECT k.constraint_name, k.column_name, k.referenced_table_name,
                   k.referenced_column_name, r.delete_rule
              FROM information_schema.KEY_COLUMN_USAGE k
              JOIN information_schema.REFERENTIAL_CONSTRAINTS r
                ON r.constraint_schema = k.constraint_schema
               AND r.constraint_name = k.constraint_name
             WHERE k.table_schema = %s AND k.table_name = %s
               AND k.referenced_table_name IS NOT NULL
             ORDER BY 1
            """,
            (db_name, table),
        )
    )
    checks = _exec(
        conn,
        """
        SELECT c.constraint_name, c.check_clause
          FROM information_schema.CHECK_CONSTRAINTS c
          JOIN information_schema.TABLE_CONSTRAINTS t
            ON t.constraint_schema = c.constraint_schema
           AND t.constraint_name = c.constraint_name
         WHERE t.table_schema = %s AND t.table_name = %s
           AND t.constraint_type = 'CHECK'
         ORDER BY 1
        """,
        (db_name, table),
    )
    meta = _exec(
        conn,
        """
        SELECT engine, table_collation, table_type
          FROM information_schema.TABLES
         WHERE table_schema = %s AND table_name = %s
        """,
        (db_name, table),
    )
    return {
        "primary_key": pk,
        "foreign_keys": fks,
        "checks": checks,
        "meta": tuple(meta[0]) if meta else None,
    }


@contextmanager
def _temp_database():
    """Dựng database tạm từ fixture schema cũ, nạp dữ liệu mẫu, và dọn ở cuối."""
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{MIG_DB}`")
        for stmt in _statements(FIXTURE_V1, MIG_DB):
            with conn.cursor() as cur:
                cur.execute(stmt)
        conn.commit()
        _seed(conn)
        yield conn
    finally:
        try:
            with conn.cursor() as cur:
                cur.execute(f"DROP DATABASE IF EXISTS `{MIG_DB}`")
        finally:
            conn.close()


@pytest.fixture()
def migrated():
    """Connection đang trỏ vào database tạm, sau khi đã chạy migration 2 lần."""
    with _temp_database() as conn:
        # Trước migration: schema cũ thật sự chưa có cột/bảng mới
        assert _exec(
            conn,
            "SELECT COUNT(*) FROM information_schema.TABLES WHERE table_schema = %s",
            (MIG_DB,),
        )[0][0] == 6
        assert "session_version" not in {r[0] for r in _column_rows(conn, MIG_DB, "users")}

        for _ in range(2):  # chạy 2 lần: lần hai không được lỗi, không đổi gì thêm
            for path in (MIGRATION_003, MIGRATION_007, MIGRATION_008):
                for stmt in _statements(path):
                    with conn.cursor() as cur:
                        cur.execute(stmt)
            conn.commit()

        yield conn


def test_migration_003_is_idempotent_and_keeps_data(migrated):
    """Chạy hai lần vẫn idempotent và dữ liệu mẫu còn nguyên vẹn."""
    conn = migrated

    counts = {
        "users": 3,
        "friend_requests": 2,
        "messages": 2,
        "message_reactions": 2,
        "chat_states": 1,
        "typing_state": 1,
    }
    for table, expected in counts.items():
        assert _exec(conn, f"SELECT COUNT(*) FROM `{MIG_DB}`.{table}")[0][0] == expected, table

    # Nội dung vài dòng tiêu biểu còn nguyên
    assert {r[0] for r in _exec(conn, f"SELECT email FROM `{MIG_DB}`.users")} == {
        "an@example.com",
        "binh@example.com",
        "chi@example.com",
    }
    assert {r[0] for r in _exec(conn, f"SELECT body FROM `{MIG_DB}`.messages")} == {
        "tin một",
        "tin hai",
    }
    assert {r[0] for r in _exec(conn, f"SELECT emoji FROM `{MIG_DB}`.message_reactions")} == {
        "👍",
        "❤️",
    }
    assert _exec(
        conn, f"SELECT user_id, peer_id, last_read_message_id FROM `{MIG_DB}`.chat_states"
    ) == [(1, 2, 2)]
    assert _exec(conn, f"SELECT user_id, peer_id FROM `{MIG_DB}`.typing_state") == [(1, 2)]
    assert sorted(r[0] for r in _exec(conn, f"SELECT status FROM `{MIG_DB}`.friend_requests")) == [
        "accepted",
        "pending",
    ]


def test_migration_003_adds_columns_with_correct_defaults(migrated):
    """Cột mới đúng vị trí và mang giá trị mặc định cho các dòng đã có."""
    conn = migrated

    users_cols = [r[0] for r in _column_rows(conn, MIG_DB, "users")]
    assert users_cols.index("session_version") == users_cols.index("is_onboarded") + 1
    assert users_cols.index("created_at") == users_cols.index("session_version") + 1

    messages_cols = [r[0] for r in _column_rows(conn, MIG_DB, "messages")]
    assert messages_cols.index("pinned_at") == messages_cols.index("deleted_at") + 1

    assert _exec(conn, f"SELECT DISTINCT session_version FROM `{MIG_DB}`.users") == [(0,)]
    assert _exec(conn, f"SELECT DISTINCT pinned_at FROM `{MIG_DB}`.messages") == [(None,)]


def test_migration_003_table_structure_matches_new_schema(migrated):
    """Từng bảng phải có đúng danh sách cột/kiểu/vị trí như schema.sql hiện tại."""
    conn = migrated

    for table in TABLES:
        old = _column_rows(conn, MIG_DB, table)
        new = _column_rows(conn, TEST_DB, table)
        assert old == new, f"cột của {table} khác schema.sql:\n cũ: {old}\n mới: {new}"
    assert set(r[0] for r in _exec(
        conn,
        "SELECT table_name FROM information_schema.TABLES WHERE table_schema = %s",
        (MIG_DB,),
    )) == set(TABLES)


def test_migration_003_user_blocks_matches_new_schema(migrated):
    """user_blocks tồn tại với PK / FK / CHECK / engine / charset như schema mới."""
    conn = migrated

    old = _signature(conn, MIG_DB, "user_blocks")
    new = _signature(conn, TEST_DB, "user_blocks")
    assert old == new, f"user_blocks khác schema.sql:\n cũ: {old}\n mới: {new}"

    assert old["primary_key"] == "blocker_id,blocked_id"
    assert old["foreign_keys"] == {
        ("fk_user_blocks_blocked", "blocked_id", "users", "id", "CASCADE"),
        ("fk_user_blocks_blocker", "blocker_id", "users", "id", "CASCADE"),
    }
    assert [name for name, _ in old["checks"]] == ["chk_user_blocks_not_self"]
    assert "blocker_id" in old["checks"][0][1] and "blocked_id" in old["checks"][0][1]
    assert old["meta"] == ("InnoDB", "utf8mb4_unicode_ci", "BASE TABLE")

    # DB tự chặn tự chặn mình (CHECK) và dòng trùng cặp (khoá chính)
    with conn.cursor() as cur:
        cur.execute(f"INSERT INTO `{MIG_DB}`.user_blocks (blocker_id, blocked_id) VALUES (1, 2)")
        with pytest.raises(mysql.connector.Error) as dup:
            cur.execute(
                f"INSERT INTO `{MIG_DB}`.user_blocks (blocker_id, blocked_id) VALUES (1, 2)"
            )
        assert dup.value.errno == 1062  # ER_DUP_ENTRY
        with pytest.raises(mysql.connector.Error) as selfblock:
            cur.execute(
                f"INSERT INTO `{MIG_DB}`.user_blocks (blocker_id, blocked_id) VALUES (3, 3)"
            )
        assert selfblock.value.errno in (3819, 4025)  # CHECK constraint failed (MySQL / MariaDB)
    conn.commit()


def _pinned_index_columns(conn, db_name: str) -> str | None:
    """Các cột của ``idx_messages_pinned`` (None nếu index chưa có)."""
    return _exec(
        conn,
        """
        SELECT GROUP_CONCAT(column_name ORDER BY seq_in_index)
          FROM information_schema.STATISTICS
         WHERE table_schema = %s AND table_name = 'messages'
           AND index_name = 'idx_messages_pinned'
        """,
        (db_name,),
    )[0][0]


def test_migration_008_pinned_index_matches_schema_and_is_reversible(migrated):
    """008: thêm index tin ghim, trùng schema.sql; chạy lại không lỗi; rollback rồi chạy lại được."""
    conn = migrated

    assert _pinned_index_columns(conn, MIG_DB) == "user_a_id,user_b_id,pinned_at"
    # DB cũ + migrations phải bằng schema.sql hiện tại (đây là điều fixture không so được:
    # ``_signature`` chỉ đối chiếu PK/FK/CHECK, không đối chiếu index phụ).
    assert _pinned_index_columns(conn, MIG_DB) == _pinned_index_columns(conn, TEST_DB)

    # ROLLBACK: bỏ index — dữ liệu còn nguyên, tra cứu vẫn chạy (chỉ chậm hơn như trước 008).
    with conn.cursor() as cur:
        cur.execute(f"ALTER TABLE `{MIG_DB}`.messages DROP INDEX idx_messages_pinned")
    conn.commit()
    assert _pinned_index_columns(conn, MIG_DB) is None
    assert _exec(conn, f"SELECT COUNT(*) FROM `{MIG_DB}`.messages")[0][0] == 2

    # Chạy lại migration hai lần: idempotent, index trở lại.
    for _ in range(2):
        for stmt in _statements(MIGRATION_008):
            with conn.cursor() as cur:
                cur.execute(stmt)
    conn.commit()
    assert _pinned_index_columns(conn, MIG_DB) == "user_a_id,user_b_id,pinned_at"
