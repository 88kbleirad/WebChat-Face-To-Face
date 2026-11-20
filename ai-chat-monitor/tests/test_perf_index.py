"""Test hiệu năng index: 10.000 dòng, truy vấn lọc theo ngày phải dùng index."""
from contextlib import contextmanager
from datetime import datetime, timedelta

from conftest import TEST_DB, _admin_connect

import db

ROWS = 10_000
BASE = datetime(2026, 1, 1, 0, 0, 0)
DAY2 = datetime(2026, 1, 2, 0, 0, 0)
DAY3 = datetime(2026, 1, 3, 0, 0, 0)


def _seed(rows: int = ROWS) -> None:
    """Chèn nhanh bằng executemany: mỗi dòng cách nhau 1 phút."""
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.executemany(
                f"INSERT INTO `{TEST_DB}`.api_logs (session_id, provider, model_name, "
                "prompt_tokens, completion_tokens, total_tokens, latency_ms, "
                "request_size_bytes, response_size_bytes, status, error_message, created_at) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,'success',NULL,%s)",
                [
                    ("s", "openai", "gpt-4o-mini", 10, 20, 30, 100, 500, 900,
                     BASE + timedelta(minutes=i))
                    for i in range(rows)
                ],
            )
        conn.commit()
    finally:
        conn.close()


@contextmanager
def _capture_queries():
    """Bắt lại đúng câu SQL mà db.py phát ra khi gọi fetch_usage_data."""
    captured: list[tuple[str, tuple]] = []
    real_scope = db.connection_scope

    @contextmanager
    def spy_scope():
        with real_scope() as conn:
            real_cursor = conn.cursor

            def cursor(*args, **kwargs):
                cur = real_cursor(*args, **kwargs)
                real_execute = cur.execute

                def execute(sql, params=None):
                    captured.append((sql, params))
                    if params is None:
                        return real_execute(sql)
                    return real_execute(sql, params)

                cur.execute = execute
                return cur

            conn.cursor = cursor
            yield conn

    db.connection_scope = spy_scope
    try:
        yield captured
    finally:
        db.connection_scope = real_scope


def _explain(conn, sql: str, params) -> dict:
    with conn.cursor() as cur:
        cur.execute("EXPLAIN " + sql.replace("FROM api_logs", f"FROM `{TEST_DB}`.api_logs"), params)
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall()
    return dict(zip(cols, rows[0]))


def test_10000_rows_and_index_used_for_date_filter():
    _seed()

    # 1. Chèn đủ 10.000 dòng
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM `{TEST_DB}`.api_logs")
            assert cur.fetchone()[0] == ROWS

        # 2. Lấy đúng câu SQL mà db.py phát ra
        with _capture_queries() as captured:
            df = db.fetch_usage_data("2026-01-02", "2026-01-02")
        assert len(captured) == 1
        sql, params = captured[0]
        assert "DATE(" not in sql.upper(), "không được bọc cột trong DATE() — mất index"
        assert "created_at >= %s" in sql and "created_at < %s" in sql
        assert sql.endswith("ORDER BY created_at DESC, id DESC")

        # 3. Ngày 2026-01-02 có 1440 dòng (mỗi phút 1 dòng)
        assert len(df) == 1440
        assert set(df["created_at"].dt.date) == {DAY2.date()}

        # 4. EXPLAIN chính câu SQL đó -> phải dùng idx_api_logs_created_at, type=range
        plan = _explain(conn, sql, params)
    finally:
        conn.close()

    assert plan["type"] == "range", f"kế hoạch truy vấn không dùng range: {plan}"
    assert plan["key"] == "idx_api_logs_created_at", f"không dùng index mong đợi: {plan}"
    assert int(plan["rows"]) > 0
    assert int(plan["rows"]) < ROWS, "ước lượng phải nhỏ hơn toàn bảng (index có chọn lọc)"


def test_filter_range_boundaries_at_scale():
    _seed()
    # [2026-01-01, 2026-01-02] = 2 ngày = 2880 dòng
    assert len(db.fetch_usage_data("2026-01-01", "2026-01-02")) == 2880
    # chỉ start: từ 2026-01-02 trở đi = 10000 - 1440
    assert len(db.fetch_usage_data("2026-01-02")) == ROWS - 1440
    # khoảng rỗng
    assert db.fetch_usage_data(DAY3, DAY2).empty
