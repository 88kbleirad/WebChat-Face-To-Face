"""Test schema.sql: idempotent, bảng, cột, kiểu, index, khoá ngoại, charset utf8mb4."""

import mysql.connector
from conftest import TEST_DB, _admin_connect, apply_schema


def _exec(conn, sql, params=None):
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = cur.fetchall()
    cur.close()
    return rows


def test_schema_import_idempotent(prepare_test_database):
    """Chạy schema.sql 2 lần liên tiếp không lỗi."""
    conn = _admin_connect()
    try:
        apply_schema(conn, TEST_DB)  # lần 1
        apply_schema(conn, TEST_DB)  # lần 2 — không được ném lỗi
    finally:
        conn.close()


def test_required_tables_exist():
    conn = _admin_connect()
    try:
        rows = _exec(
            conn,
            "SELECT table_name FROM information_schema.TABLES WHERE table_schema = %s",
            (TEST_DB,),
        )
    finally:
        conn.close()
    tables = {r[0] for r in rows}
    assert {
        "users",
        "friend_requests",
        "messages",
        "message_reactions",
        "chat_states",
        "typing_state",
        "user_blocks",
    } <= tables


def _columns(conn, table):
    rows = _exec(
        conn,
        """
        SELECT column_name, column_type, is_nullable, column_default, column_key
          FROM information_schema.COLUMNS
         WHERE table_schema = %s AND table_name = %s
        """,
        (TEST_DB, table),
    )
    return {
        name: {"type": ctype, "nullable": nullable, "default": default, "key": key}
        for name, ctype, nullable, default, key in rows
    }


def test_users_columns_types():
    conn = _admin_connect()
    try:
        cols = _columns(conn, "users")
    finally:
        conn.close()

    assert set(cols) == {
        "id",
        "email",
        "password_hash",
        "role",
        "full_name",
        "bio",
        "location",
        "native_language",
        "learning_language",
        "profile_pic",
        "is_onboarded",
        "session_version",
        "created_at",
        "last_seen_at",
    }
    assert cols["email"]["type"] == "varchar(190)"
    assert cols["password_hash"]["type"] == "varchar(255)"
    assert cols["role"]["type"] == "enum('user','admin')"
    assert (cols["role"]["default"] or "").strip("'") == "user"
    assert cols["role"]["nullable"] == "NO"
    assert cols["full_name"]["type"] == "varchar(120)"
    assert cols["bio"]["type"] == "text"
    assert cols["is_onboarded"]["type"] == "tinyint(1)"
    assert cols["is_onboarded"]["default"] == "0"
    assert cols["is_onboarded"]["nullable"] == "NO"
    # MySQL 8.0.19+ bỏ display width của INT ('int'); MySQL 5.7/MariaDB trả 'int(11)'
    assert cols["session_version"]["type"] in ("int", "int(11)")
    assert cols["session_version"]["default"] == "0"
    assert cols["session_version"]["nullable"] == "NO"
    assert cols["last_seen_at"]["nullable"] == "YES"
    assert "CURRENT_TIMESTAMP" in (cols["created_at"]["default"] or "").upper()


def test_friend_requests_columns_types():
    conn = _admin_connect()
    try:
        cols = _columns(conn, "friend_requests")
    finally:
        conn.close()

    assert set(cols) == {
        "id",
        "sender_id",
        "recipient_id",
        "status",
        "created_at",
        "responded_at",
    }
    assert cols["status"]["type"] == "enum('pending','accepted','rejected')"
    # MariaDB trả default của ENUM kèm dấu nháy ('pending'), MySQL thì không
    assert (cols["status"]["default"] or "").strip("'") == "pending"
    assert cols["responded_at"]["nullable"] == "YES"


def test_messages_columns_types():
    conn = _admin_connect()
    try:
        cols = _columns(conn, "messages")
    finally:
        conn.close()

    assert set(cols) == {
        "id",
        "user_a_id",
        "user_b_id",
        "sender_id",
        "body",
        "reply_to_id",
        "client_op_id",
        "created_at",
        "delivered_at",
        "edited_at",
        "deleted_at",
        "pinned_at",
    }
    assert cols["body"]["type"] == "text"
    assert cols["body"]["nullable"] == "NO"
    assert cols["reply_to_id"]["nullable"] == "YES"
    assert cols["edited_at"]["nullable"] == "YES"
    assert cols["deleted_at"]["nullable"] == "YES"
    assert cols["pinned_at"]["type"] == "datetime"
    assert cols["pinned_at"]["nullable"] == "YES"
    # Phase 2: mã thao tác (chống gửi trùng) + mốc người nhận đã nhận. Cả hai nullable để
    # tin cũ và client cũ không bị ảnh hưởng.
    assert cols["client_op_id"]["type"] == "varchar(64)"
    assert cols["client_op_id"]["nullable"] == "YES"
    assert cols["delivered_at"]["type"] == "datetime"
    assert cols["delivered_at"]["nullable"] == "YES"


def test_chat_states_columns_types():
    conn = _admin_connect()
    try:
        cols = _columns(conn, "chat_states")
    finally:
        conn.close()

    assert set(cols) == {"user_id", "peer_id", "last_read_message_id", "updated_at"}
    # MySQL 8.0.19+ bỏ display width của INT ('int'); MySQL 5.7/MariaDB trả 'int(11)'
    assert cols["last_read_message_id"]["type"] in ("int", "int(11)")
    assert cols["last_read_message_id"]["default"] == "0"


def test_typing_state_columns_types():
    conn = _admin_connect()
    try:
        cols = _columns(conn, "typing_state")
    finally:
        conn.close()

    assert set(cols) == {"user_id", "peer_id", "typing_at"}
    assert cols["typing_at"]["nullable"] == "NO"


def test_message_reactions_columns_types():
    conn = _admin_connect()
    try:
        cols = _columns(conn, "message_reactions")
    finally:
        conn.close()

    assert set(cols) == {"message_id", "user_id", "emoji", "created_at"}
    assert cols["emoji"]["type"] == "varchar(16)"
    assert cols["emoji"]["nullable"] == "NO"
    assert cols["message_id"]["nullable"] == "NO"
    assert cols["user_id"]["nullable"] == "NO"


def test_user_blocks_columns_types():
    conn = _admin_connect()
    try:
        cols = _columns(conn, "user_blocks")
    finally:
        conn.close()

    assert set(cols) == {"blocker_id", "blocked_id", "created_at"}
    assert cols["blocker_id"]["nullable"] == "NO"
    assert cols["blocked_id"]["nullable"] == "NO"
    assert cols["blocker_id"]["key"] == "PRI"
    assert cols["blocked_id"]["key"] == "PRI"
    assert cols["created_at"]["nullable"] == "NO"
    assert "CURRENT_TIMESTAMP" in (cols["created_at"]["default"] or "").upper()


def _indexes(conn, table):
    rows = _exec(
        conn,
        """
        SELECT index_name, GROUP_CONCAT(column_name ORDER BY seq_in_index) AS cols
          FROM information_schema.STATISTICS
         WHERE table_schema = %s AND table_name = %s
         GROUP BY index_name
        """,
        (TEST_DB, table),
    )
    return {name: cols for name, cols in rows}


def test_required_indexes():
    conn = _admin_connect()
    try:
        users = _indexes(conn, "users")
        requests = _indexes(conn, "friend_requests")
        messages = _indexes(conn, "messages")
    finally:
        conn.close()

    assert users["uq_users_email"] == "email"
    assert users["idx_users_languages"] == "native_language,learning_language"
    assert requests["uq_friend_requests_pair"] == "sender_id,recipient_id"
    assert requests["idx_friend_requests_recipient"] == "recipient_id,status"
    assert messages["idx_messages_room"] == "user_a_id,user_b_id,id"
    assert messages["idx_messages_pinned"] == "user_a_id,user_b_id,pinned_at"
    assert messages["idx_messages_created_at"] == "created_at"
    assert messages["idx_messages_reply"] == "reply_to_id"


def test_chat_state_indexes():
    conn = _admin_connect()
    try:
        states = _indexes(conn, "chat_states")
        typing = _indexes(conn, "typing_state")
    finally:
        conn.close()

    assert states["PRIMARY"] == "user_id,peer_id"
    assert "idx_chat_states_peer" in states
    assert typing["PRIMARY"] == "user_id"


def test_message_reaction_indexes():
    conn = _admin_connect()
    try:
        reactions = _indexes(conn, "message_reactions")
    finally:
        conn.close()

    # Một người một cảm xúc cho mỗi tin: khoá chính chính là chống trùng
    assert reactions["PRIMARY"] == "message_id,user_id"
    assert reactions["idx_message_reactions_user"] == "user_id"


def test_user_block_indexes():
    conn = _admin_connect()
    try:
        blocks = _indexes(conn, "user_blocks")
    finally:
        conn.close()

    # Chặn là theo cặp (người chặn, người bị chặn): khoá chính chống trùng cặp
    assert blocks["PRIMARY"] == "blocker_id,blocked_id"


def test_foreign_keys():
    conn = _admin_connect()
    try:
        rows = _exec(
            conn,
            """
            SELECT table_name, column_name, referenced_table_name
              FROM information_schema.KEY_COLUMN_USAGE
             WHERE table_schema = %s AND referenced_table_name IS NOT NULL
            """,
            (TEST_DB,),
        )
    finally:
        conn.close()
    pairs = {(t, c, r) for t, c, r in rows}
    assert ("friend_requests", "sender_id", "users") in pairs
    assert ("friend_requests", "recipient_id", "users") in pairs
    assert ("messages", "user_a_id", "users") in pairs
    assert ("messages", "user_b_id", "users") in pairs
    assert ("messages", "sender_id", "users") in pairs
    assert ("messages", "reply_to_id", "messages") in pairs
    assert ("message_reactions", "message_id", "messages") in pairs
    assert ("message_reactions", "user_id", "users") in pairs
    assert ("chat_states", "user_id", "users") in pairs
    assert ("chat_states", "peer_id", "users") in pairs
    assert ("typing_state", "user_id", "users") in pairs
    assert ("typing_state", "peer_id", "users") in pairs
    assert ("user_blocks", "blocker_id", "users") in pairs
    assert ("user_blocks", "blocked_id", "users") in pairs


def test_charset_utf8mb4():
    conn = _admin_connect()
    try:
        rows = _exec(
            conn,
            """
            SELECT table_collation FROM information_schema.TABLES
             WHERE table_schema = %s
            """,
            (TEST_DB,),
        )
    finally:
        conn.close()
    collations = {r[0] for r in rows}
    assert collations == {"utf8mb4_unicode_ci"}


def test_unique_email_enforced_by_database():
    """DB tự chặn email trùng (kể cả khi ghi thẳng, không qua db.py)."""
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO `{TEST_DB}`.users (email, password_hash, full_name) "
                "VALUES ('trung@example.com', 'h', 'A')"
            )
            try:
                cur.execute(
                    f"INSERT INTO `{TEST_DB}`.users (email, password_hash, full_name) "
                    "VALUES ('trung@example.com', 'h', 'B')"
                )
                raise AssertionError("email trùng phải bị chặn")
            except mysql.connector.Error as e:
                assert e.errno == 1062  # ER_DUP_ENTRY
        conn.commit()
    finally:
        conn.close()


def test_messages_pair_order_check_constraint():
    """user_a_id < user_b_id được ràng buộc; ghi sai chiều bị chặn."""
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO `{TEST_DB}`.users (email, password_hash, full_name) VALUES "
                "('a@example.com','h','A'), ('b@example.com','h','B')"
            )
            cur.execute(f"SELECT MIN(id), MAX(id) FROM `{TEST_DB}`.users")
            low, high = cur.fetchone()
            conn.commit()
            try:
                cur.execute(
                    f"INSERT INTO `{TEST_DB}`.messages (user_a_id, user_b_id, sender_id, body) "
                    "VALUES (%s, %s, %s, 'sai chieu')",
                    (high, low, high),
                )
                raise AssertionError("chk_messages_pair_order phải chặn dữ liệu sai chiều")
            except mysql.connector.Error as e:
                assert e.errno in (3819, 4025)  # CHECK constraint failed (MySQL / MariaDB)
    finally:
        conn.close()


def test_user_blocks_check_constraint_and_primary_key():
    """Tự chặn mình bị CHECK chặn, chặn trùng cặp bị khoá chính chặn.

    ``user_blocks`` chưa nằm trong danh sách TRUNCATE của conftest, nên test tự dọn dòng
    mình vừa ghi ở ``finally`` để không làm hỏng các test chạy sau.
    """
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT c.check_clause
                  FROM information_schema.CHECK_CONSTRAINTS c
                  JOIN information_schema.TABLE_CONSTRAINTS t
                    ON t.constraint_schema = c.constraint_schema
                   AND t.constraint_name = c.constraint_name
                 WHERE t.table_schema = %s AND t.table_name = 'user_blocks'
                   AND t.constraint_type = 'CHECK'
                """,
                (TEST_DB,),
            )
            clauses = [row[0] for row in cur.fetchall()]
            assert len(clauses) == 1, f"user_blocks phải có đúng 1 CHECK: {clauses}"
            assert "blocker_id" in clauses[0] and "blocked_id" in clauses[0]

            cur.execute(
                f"INSERT INTO `{TEST_DB}`.users (email, password_hash, full_name) VALUES "
                "('a@example.com','h','A'), ('b@example.com','h','B')"
            )
            cur.execute(f"SELECT MIN(id), MAX(id) FROM `{TEST_DB}`.users")
            low, high = cur.fetchone()
            conn.commit()

            try:
                cur.execute(
                    f"INSERT INTO `{TEST_DB}`.user_blocks (blocker_id, blocked_id) "
                    "VALUES (%s, %s)",
                    (low, low),
                )
                raise AssertionError("chk_user_blocks_not_self phải chặn tự chặn mình")
            except mysql.connector.Error as e:
                assert e.errno in (3819, 4025)  # CHECK constraint failed (MySQL / MariaDB)

            cur.execute(
                f"INSERT INTO `{TEST_DB}`.user_blocks (blocker_id, blocked_id) VALUES (%s, %s)",
                (low, high),
            )
            try:
                cur.execute(
                    f"INSERT INTO `{TEST_DB}`.user_blocks (blocker_id, blocked_id) "
                    "VALUES (%s, %s)",
                    (low, high),
                )
                raise AssertionError("khoá chính phải chặn chặn trùng cặp")
            except mysql.connector.Error as e:
                assert e.errno == 1062  # ER_DUP_ENTRY
        conn.commit()
    finally:
        with conn.cursor() as cur:
            cur.execute(f"DELETE FROM `{TEST_DB}`.user_blocks")
        conn.commit()
        conn.close()


def test_message_attachments_columns_types():
    """Bảng ảnh đính kèm: width/height là INT UNSIGNED NULL (kích thước ảnh sau khi xoay EXIF)."""
    conn = _admin_connect()
    try:
        cols = _columns(conn, "message_attachments")
    finally:
        conn.close()

    assert set(cols) == {
        "message_id",
        "storage_name",
        "mime",
        "byte_size",
        "width",
        "height",
        "sha256",
        "created_at",
    }
    assert cols["message_id"]["key"] == "PRI"
    assert cols["storage_name"]["type"] == "varchar(120)"
    assert cols["mime"]["type"] == "varchar(32)"
    # MySQL 8.0.19+ bỏ display width ('int unsigned'); MariaDB trả 'int(10) unsigned'
    assert cols["width"]["type"] in ("int unsigned", "int(10) unsigned")
    assert cols["height"]["type"] in ("int unsigned", "int(10) unsigned")
    assert cols["width"]["nullable"] == "YES"
    assert cols["height"]["nullable"] == "YES"
    # MySQL trả None cho "không có DEFAULT"; MariaDB trả chuỗi 'NULL'.
    assert cols["width"]["default"] in (None, "NULL")
    assert cols["height"]["default"] in (None, "NULL")
    assert cols["sha256"]["type"] == "char(64)"
    assert cols["sha256"]["nullable"] == "YES"
    assert cols["sha256"]["default"] in (None, "NULL")
