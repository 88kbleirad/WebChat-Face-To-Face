"""Test fetch_usage_data: DataFrame rỗng, lọc theo ngày, thứ tự, lỗi ngày."""
from datetime import date, datetime, timedelta

import pytest
from conftest import TEST_DB, _admin_connect

import db

EXPECTED_COLUMNS = [
    "id", "session_id", "created_at", "provider", "model_name",
    "prompt_tokens", "completion_tokens", "total_tokens", "latency_ms",
    "request_size_bytes", "response_size_bytes", "status", "error_message",
]


def _insert_at(session_id, provider, model, created_at, **over):
    """Chèn trực tiếp (để chủ động đặt created_at)."""
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"INSERT INTO `{TEST_DB}`.api_logs (session_id, provider, model_name, "
                "prompt_tokens, completion_tokens, total_tokens, latency_ms, "
                "request_size_bytes, response_size_bytes, status, error_message, created_at) "
                "VALUES (%s,%s,%s,1,1,2,10,100,200,'success',NULL,%s)",
                (session_id, provider, model, created_at),
            )
        conn.commit()
    finally:
        conn.close()


def test_empty_table_returns_empty_dataframe_with_columns():
    df = db.fetch_usage_data()
    assert df.empty
    assert list(df.columns) == EXPECTED_COLUMNS


@pytest.fixture
def sample_rows(clean_tables):
    """3 dòng với created_at cố định: 2026-11-18, 19, 20."""
    _insert_at("s-a", "openai", "gpt-4o-mini", datetime(2026, 11, 18, 10, 0, 0))
    _insert_at("s-b", "gemini", "gemini-2.0-flash", datetime(2026, 11, 19, 23, 59, 59))
    _insert_at("s-c", "openai", "gpt-4o-mini", datetime(2026, 11, 20, 0, 0, 1))
    return "ok"


def test_str_and_date_objects_give_same_results(sample_rows):
    r_str = db.fetch_usage_data("2026-11-19", "2026-11-20")
    r_date = db.fetch_usage_data(date(2026, 11, 19), date(2026, 11, 20))
    pd = pytest.importorskip("pandas")
    pd.testing.assert_frame_equal(r_str, r_date)
    assert len(r_str) == 2  # s-b, s-c
    assert set(r_str["session_id"]) == {"s-b", "s-c"}


def test_end_date_is_inclusive(sample_rows):
    # end_date 2026-11-20 phải gồm cả dòng lúc 00:00:01 ngày 20
    df = db.fetch_usage_data("2026-11-19", "2026-11-20")
    assert set(df["session_id"]) == {"s-b", "s-c"}
    # start lẫn end cùng ngày 19
    df2 = db.fetch_usage_data("2026-11-19", "2026-11-19")
    assert set(df2["session_id"]) == {"s-b"}


def test_only_start_or_only_end(sample_rows):
    only_start = db.fetch_usage_data("2026-11-19")
    assert set(only_start["session_id"]) == {"s-b", "s-c"}
    only_end = db.fetch_usage_data(end_date="2026-11-19")
    assert set(only_end["session_id"]) == {"s-a", "s-b"}


def test_start_after_end_returns_empty(sample_rows):
    df = db.fetch_usage_data("2026-11-21", "2026-11-20")
    assert df.empty


def test_invalid_date_format_raises_vietnamese_valueerror():
    with pytest.raises(ValueError) as excinfo:
        db.fetch_usage_data("19-11-2026")
    assert "Ngày không hợp lệ" in str(excinfo.value)


def test_order_created_at_desc_id_desc():
    """Nhiều dòng cùng giây: thứ tự theo created_at DESC, rồi id DESC."""
    now = datetime(2026, 11, 20, 12, 0, 0)
    # chèn tuần tự nhưng cùng timestamp
    for i in range(1, 6):
        _insert_at(f"same-{i}", "openai", "m", now)
    df = db.fetch_usage_data()
    assert len(df) == 5
    assert list(df["session_id"]) == ["same-5", "same-4", "same-3", "same-2", "same-1"]
    assert list(df["id"]) == [5, 4, 3, 2, 1]

    # thêm dòng cũ hơn -> phải nằm sau
    _insert_at("older", "openai", "m", now - timedelta(seconds=1))
    df2 = db.fetch_usage_data()
    assert list(df2["session_id"])[-1] == "older"


def test_datetime_objects_accepted():
    db.log_api_usage("sess", "openai", "m", 1, 1, 1, 1, 1)
    start = datetime(2026, 11, 20, 10, 0, 0)
    end = datetime(2026, 11, 20, 23, 59, 59)
    df = db.fetch_usage_data(start, end)
    assert len(df) == 1
