"""Test hiệu năng index: 10.000 tin nhắn, truy vấn phải dùng đúng index."""

from contextlib import contextmanager
from datetime import datetime, timedelta

from conftest import TEST_DB, _admin_connect, make_user

import db

ROWS = 10_000
BASE = datetime(2026, 1, 1, 0, 0, 0)
DAY2 = datetime(2026, 1, 2, 0, 0, 0)
DAY3 = datetime(2026, 1, 3, 0, 0, 0)


def _seed(rows: int = ROWS) -> tuple[dict, dict]:
    """Tạo 2 người dùng rồi chèn nhanh ``rows`` tin nhắn (mỗi dòng cách 1 phút)."""
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    user_a_id, user_b_id = sorted((an["id"], binh["id"]))

    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.executemany(
                f"INSERT INTO `{TEST_DB}`.messages "
                "(user_a_id, user_b_id, sender_id, body, created_at) "
                "VALUES (%s, %s, %s, %s, %s)",
                [
                    (user_a_id, user_b_id, an["id"], "tin", BASE + timedelta(minutes=i))
                    for i in range(rows)
                ],
            )
        conn.commit()
    finally:
        conn.close()
    return an, binh


@contextmanager
def _capture_queries():
    """Bắt lại đúng câu SQL mà db.py phát ra."""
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


def _scope_sql(sql: str) -> str:
    """Trỏ câu SQL chưa định danh bảng sang database test."""
    return (
        sql.replace("user_blocks", f"`{TEST_DB}`.user_blocks")
        .replace("message_reactions", f"`{TEST_DB}`.message_reactions")
        # Phải thay tên DÀI trước: "message_attachments" không chứa "messages" nhưng giữ
        # thứ tự này để sau này thêm bảng có tiền tố trùng cũng không bị thay sai.
        .replace("message_attachments", f"`{TEST_DB}`.message_attachments")
        .replace("messages", f"`{TEST_DB}`.messages")
        .replace("users", f"`{TEST_DB}`.users")
    )


def _explain_all(conn, sql: str, params) -> list[dict]:
    """Mọi dòng kế hoạch của EXPLAIN (một truy vấn UNION trả nhiều dòng)."""
    with conn.cursor() as cur:
        cur.execute("EXPLAIN " + _scope_sql(sql), params)
        cols = [d[0] for d in cur.description]
        rows = cur.fetchall() or []
    assert rows, "EXPLAIN không trả về dòng nào"
    return [dict(zip(cols, row)) for row in rows]


def _explain(conn, sql: str, params) -> dict:
    """EXPLAIN câu SQL (trỏ sang database test) và trả về dòng kế hoạch đầu tiên."""
    plans = _explain_all(conn, sql, params)
    # Với JOIN, EXPLAIN trả nhiều dòng: chọn dòng của bảng messages
    for plan in plans:
        if plan.get("table") in ("messages", "m"):
            return plan
    return plans[0]


def test_10000_rows_and_index_used_for_date_filter():
    an, binh = _seed()

    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM `{TEST_DB}`.messages")
            assert cur.fetchone()[0] == ROWS

        # 1. Lấy đúng câu SQL mà db.py phát ra (tin nhắn theo ngày + tên người gửi)
        with _capture_queries() as captured:
            df = db.fetch_messages_between("2026-01-02", "2026-01-02")
        assert len(captured) == 2
        sql, params = next((s, p) for s, p in captured if "FROM messages" in s)
        assert "DATE(" not in sql.upper(), "không được bọc cột trong DATE() — mất index"
        assert "created_at >= %s" in sql and "created_at < %s" in sql
        assert sql.endswith("ORDER BY created_at DESC, id DESC")

        # 2. Ngày 2026-01-02 có 1440 dòng (mỗi phút 1 dòng)
        assert len(df) == 1440
        assert set(df["created_at"].dt.date) == {DAY2.date()}
        assert set(df["sender_name"]) == {"An"}

        # 3. EXPLAIN chính câu SQL đó -> phải dùng idx_messages_created_at, type=range
        plan = _explain(conn, sql, params)
    finally:
        conn.close()

    assert plan["type"] == "range", f"kế hoạch truy vấn không dùng range: {plan}"
    assert plan["key"] == "idx_messages_created_at", f"không dùng index mong đợi: {plan}"
    assert 0 < int(plan["rows"]) < ROWS, "ước lượng phải nhỏ hơn toàn bảng (index có chọn lọc)"


def test_index_used_for_pair_conversation():
    an, binh = _seed(rows=2000)

    conn = _admin_connect()
    try:
        with _capture_queries() as captured:
            messages = db.fetch_messages(an["id"], binh["id"], limit=200)
        assert len(captured) == 1
        sql, params = captured[0]
        assert "m.user_a_id = %s AND m.user_b_id = %s" in sql
        assert len(messages) == 200  # LIMIT vẫn giữ 200 tin mới nhất
        plan = _explain(conn, sql, params)
    finally:
        conn.close()

    # MySQL 8.4 có thể chọn fk_messages_user_b (index (user_b_id, id) quét ngược theo id DESC)
    # thay cho idx_messages_room: cả hai đều là index của bảng messages và đều không phải
    # quét toàn bảng. Điều cần chứng minh là có dùng index, không full scan và không sort lại.
    assert plan["key"] in ("idx_messages_room", "fk_messages_user_b"), (
        f"truy vấn theo cặp không dùng index nào của messages: {plan}"
    )
    assert plan["type"] in ("range", "ref", "index"), f"kế hoạch truy vấn bất thường: {plan}"
    assert "filesort" not in str(plan.get("Extra") or "").lower(), f"không đọc theo index: {plan}"


def test_pinned_panel_reads_the_pinned_index_not_the_whole_conversation():
    """Panel tin ghim (nhánh UNION của ``fetch_poll_batch``) phải đọc ``idx_messages_pinned``.

    Không có index này, MySQL quét toàn bộ tin của hội thoại chỉ để tìm dòng có ``pinned_at``
    — chi phí tăng theo số tin của hội thoại, không theo số tin ghim (≤ 5).
    """
    an, binh = _seed(rows=5000)
    user_a_id, user_b_id = sorted((an["id"], binh["id"]))

    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"UPDATE `{TEST_DB}`.messages SET pinned_at = created_at"
                " WHERE user_a_id = %s AND user_b_id = %s ORDER BY id DESC LIMIT 5",
                (user_a_id, user_b_id),
            )
        conn.commit()

        with _capture_queries() as captured:
            messages, _recent, pinned = db.fetch_poll_batch(
                an["id"], binh["id"], limit=50, recent_limit=10
            )
        assert len(captured) == 1, "một lần poll chỉ được một truy vấn cho phần tin nhắn"
        sql, params = captured[0]
        assert "pinned_at IS NOT NULL" in sql
        assert len(pinned) == 5, "panel ghim phải trả đủ 5 tin đang ghim"
        assert len(messages) == 50

        plans = _explain_all(conn, sql, params)
    finally:
        conn.close()

    keys = {plan.get("key") for plan in plans}
    assert "idx_messages_pinned" in keys, f"nhánh tin ghim không dùng index: {plans}"
    pinned_plan = next(plan for plan in plans if plan.get("key") == "idx_messages_pinned")
    assert pinned_plan["type"] == "range", pinned_plan
    assert int(pinned_plan["rows"]) <= 5 + 1, f"đọc quá nhiều dòng cho panel ghim: {pinned_plan}"


def test_filter_range_boundaries_at_scale():
    an, binh = _seed()
    # [2026-01-01, 2026-01-02] = 2 ngày = 2880 dòng
    assert len(db.fetch_messages_between("2026-01-01", "2026-01-02")) == 2880
    # chỉ start: từ 2026-01-02 trở đi
    assert len(db.fetch_messages_between("2026-01-02")) == ROWS - 1440
    # khoảng rỗng
    assert db.fetch_messages_between(DAY3, DAY2).empty
