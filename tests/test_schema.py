"""Test schema.sql: idempotent, bảng, cột, kiểu, index, charset utf8mb4."""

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
        tables = {r[0] for r in _exec(
            conn,
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema=%s",
            (TEST_DB,),
        )}
    finally:
        conn.close()
    assert {"conversations", "api_logs"} <= tables


def _columns(conn, table):
    return {
        r[0]: {"type": r[1], "null": r[2], "default": r[3], "extra": r[4]}
        for r in _exec(
            conn,
            "SELECT column_name, column_type, is_nullable, column_default, extra "
            "FROM information_schema.columns WHERE table_schema=%s AND table_name=%s",
            (TEST_DB, table),
        )
    }


def test_conversations_columns_types():
    conn = _admin_connect()
    try:
        cols = _columns(conn, "conversations")
    finally:
        conn.close()
    assert cols["id"]["type"] == "int"
    assert cols["id"]["extra"] == "auto_increment"
    assert cols["session_id"]["type"] == "varchar(64)"
    assert cols["session_id"]["null"] == "NO"
    assert cols["role"]["type"] == "enum('user','assistant','system')"
    assert cols["role"]["null"] == "NO"
    assert cols["message"]["type"] == "text"
    assert cols["message"]["null"] == "NO"
    assert cols["created_at"]["type"] == "datetime"
    assert cols["created_at"]["default"] is not None
    assert "CURRENT_TIMESTAMP" in (cols["created_at"]["default"] or "").upper()


def test_api_logs_columns_types():
    conn = _admin_connect()
    try:
        cols = _columns(conn, "api_logs")
    finally:
        conn.close()
    expected = {
        "id": "int",
        "session_id": "varchar(64)",
        "created_at": "datetime",
        "provider": "varchar(32)",
        "model_name": "varchar(64)",
        "prompt_tokens": "int",
        "completion_tokens": "int",
        "total_tokens": "int",
        "latency_ms": "int",
        "request_size_bytes": "int",
        "response_size_bytes": "int",
        "status": "enum('success','error')",
        "error_message": "text",
    }
    for col, typ in expected.items():
        assert col in cols, f"thiếu cột {col}"
        assert cols[col]["type"] == typ, f"{col}: {cols[col]['type']} != {typ}"
    assert cols["error_message"]["null"] == "YES"
    assert cols["status"]["default"] == "success"
    assert cols["prompt_tokens"]["default"] == "0"


def test_required_indexes():
    conn = _admin_connect()
    try:
        rows = _exec(
            conn,
            "SELECT table_name, index_name, seq_in_index, column_name, non_unique "
            "FROM information_schema.statistics WHERE table_schema=%s",
            (TEST_DB,),
        )
    finally:
        conn.close()
    idx = {}
    for table, name, seq, column, non_unique in rows:
        if name == "PRIMARY":
            continue
        entry = idx.setdefault((table, name), {"cols": {}, "non_unique": bool(non_unique)})
        entry["cols"][seq] = column

    expected = {
        ("api_logs", "idx_api_logs_created_at"): "created_at",
        ("api_logs", "idx_api_logs_model_name"): "model_name",
        ("conversations", "idx_conversations_session_id"): "session_id",
    }
    for key, column in expected.items():
        assert key in idx, f"thiếu index {key[1]} trên bảng {key[0]}"
        assert idx[key]["cols"] == {1: column}, (
            f"{key[1]} phải index đúng cột {column}, nhận {idx[key]['cols']}"
        )
        assert idx[key]["non_unique"] is True
    # không có index lạc (ngoài PRIMARY và 3 index yêu cầu)
    assert set(idx) == set(expected)


def test_charset_utf8mb4():
    conn = _admin_connect()
    try:
        db = _exec(
            conn,
            "SELECT default_character_set_name, default_collation_name "
            "FROM information_schema.schemata WHERE schema_name=%s",
            (TEST_DB,),
        )[0]
        colls = {
            r[0]
            for r in _exec(
                conn,
                "SELECT table_collation FROM information_schema.tables "
                "WHERE table_schema=%s AND table_name IN ('conversations','api_logs')",
                (TEST_DB,),
            )
        }
    finally:
        conn.close()
    assert db[0] == "utf8mb4"
    assert db[1] == "utf8mb4_unicode_ci"
    assert colls == {"utf8mb4_unicode_ci"}
