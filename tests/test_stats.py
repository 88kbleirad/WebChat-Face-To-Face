"""Test số liệu thống kê cho dashboard: tổng quan, lọc theo ngày, kích thước bảng."""

from datetime import date, datetime

import pytest
from conftest import TEST_DB, _admin_connect, be_friends, make_user

import db


def _set_created_at(message_id: int, when: datetime) -> None:
    """Đặt lại created_at của một tin nhắn (để test lọc theo ngày)."""
    with _admin_connect() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE `{TEST_DB}`.messages SET created_at = %s WHERE id = %s", (when, message_id))
        conn.commit()


def test_fetch_overview_counts_entities():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    make_user("chi@example.com", "Chi")  # chưa kết bạn với ai

    be_friends(an["id"], binh["id"])
    for i in range(3):
        db.send_message(an["id"], binh["id"], f"tin {i}")
    recalled = db.send_message(an["id"], binh["id"], "tin sắp thu hồi")
    db.delete_message(an["id"], binh["id"], recalled)

    overview = db.fetch_overview()
    assert overview["total_users"] == 3
    assert overview["onboarded_users"] == 3
    assert overview["total_requests"] == 1
    assert overview["pending_requests"] == 0
    assert overview["accepted_requests"] == 1
    assert overview["total_messages"] == 3  # không tính tin đã thu hồi
    assert overview["recalled_messages"] == 1
    assert overview["active_senders"] == 1
    assert overview["messages_7d"] == 3
    assert float(overview["avg_messages_per_pair"]) == 3.0


def test_fetch_overview_on_empty_database():
    overview = db.fetch_overview()
    assert overview["total_users"] == 0
    assert overview["total_messages"] == 0
    assert overview["pending_requests"] == 0
    assert float(overview["avg_messages_per_pair"] or 0) == 0.0


def test_fetch_messages_between_filters_by_day_and_joins_sender_name():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Bình")
    be_friends(an["id"], binh["id"])

    first = db.send_message(an["id"], binh["id"], "ngày 1")
    second = db.send_message(binh["id"], an["id"], "ngày 2 sáng")
    third = db.send_message(an["id"], binh["id"], "ngày 2 chiều")
    _set_created_at(first, datetime(2026, 1, 1, 9, 0, 0))
    _set_created_at(second, datetime(2026, 1, 2, 9, 0, 0))
    _set_created_at(third, datetime(2026, 1, 2, 18, 30, 0))

    df = db.fetch_messages_between("2026-01-02", "2026-01-02")
    assert len(df) == 2
    assert set(df["body"]) == {"ngày 2 sáng", "ngày 2 chiều"}
    assert set(df["created_at"].dt.date) == {date(2026, 1, 2)}
    assert set(df["sender_name"]) == {"An", "Bình"}
    # mới nhất trước
    assert df.iloc[0]["body"] == "ngày 2 chiều"

    assert len(db.fetch_messages_between("2026-01-01", "2026-01-01")) == 1
    assert len(db.fetch_messages_between("2026-01-01", "2026-01-02")) == 3
    assert len(db.fetch_messages_between(date(2026, 1, 2))) == 2  # chỉ start_date
    assert db.fetch_messages_between("2026-03-01", "2026-03-02").empty


def test_fetch_messages_between_rejects_bad_date():
    with pytest.raises(ValueError, match="Ngày không hợp lệ"):
        db.fetch_messages_between("2026-01-01' OR 1=1 --", "2026-01-02")
    with pytest.raises(ValueError):
        db.fetch_messages_between("01/02/2026")


def test_fetch_table_sizes_lists_every_table():
    rows = {row["table_name"]: row for row in db.fetch_table_sizes()}
    assert set(rows) == {
        "users",
        "friend_requests",
        "messages",
        "message_reactions",
        "message_attachments",
        "chat_states",
        "typing_state",
        "user_blocks",
    }
    for row in rows.values():
        assert row["total_kb"] >= 0
        assert int(row["data_length"]) >= 0
        assert int(row["index_length"]) >= 0
