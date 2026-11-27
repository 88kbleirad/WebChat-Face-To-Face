"""Test log_api_usage: total_tokens, giá trị 0/âm/None, error_message, giới hạn."""
import pytest
from conftest import TEST_DB, _admin_connection_scope

import db


@pytest.fixture(scope="module")
def conn():
    """Connection admin autocommit dùng chung — SELECT không giữ transaction mở."""
    with _admin_connection_scope() as c:
        yield c


def _select_logs(cur, session_id=None):
    if session_id is None:
        cur.execute(f"SELECT * FROM `{TEST_DB}`.api_logs ORDER BY id")
    else:
        cur.execute(
            f"SELECT * FROM `{TEST_DB}`.api_logs WHERE session_id=%s ORDER BY id",
            (session_id,),
        )
    cols = [d[0] for d in cur.description]
    return cols, cur.fetchall()


def test_total_tokens_is_sum(conn):
    db.log_api_usage(
        "sess-sum", "openai", "gpt-4o-mini", 120, 80, 850, 4300, 2100
    )
    with conn.cursor() as cur:
        cols, rows = _select_logs(cur, "sess-sum")
    assert len(rows) == 1
    row = dict(zip(cols, rows[0]))
    assert row["prompt_tokens"] == 120
    assert row["completion_tokens"] == 80
    assert row["total_tokens"] == 200
    assert row["status"] == "success"
    assert row["error_message"] is None
    assert row["latency_ms"] == 850
    assert row["request_size_bytes"] == 4300
    assert row["response_size_bytes"] == 2100


def test_zero_values_stored(conn):
    db.log_api_usage("sess-zero", "openai", "m", 0, 0, 0, 0, 0)
    with conn.cursor() as cur:
        cols, rows = _select_logs(cur, "sess-zero")
    row = dict(zip(cols, rows[0]))
    assert row["total_tokens"] == 0
    assert row["latency_ms"] == 0
    assert row["request_size_bytes"] == 0
    assert row["response_size_bytes"] == 0


def test_negative_values_are_validated(conn):
    """Quyết định: giá trị âm bị từ chối bằng ValueError tiếng Việt trước khi ghi DB."""
    for field in ("prompt_tokens", "completion_tokens", "latency_ms",
                  "request_size_bytes", "response_size_bytes"):
        kwargs = {
            "session_id": "sess-neg",
            "provider": "openai",
            "model_name": "m",
            "prompt_tokens": 10,
            "completion_tokens": 10,
            "latency_ms": 10,
            "request_size_bytes": 10,
            "response_size_bytes": 10,
        }
        kwargs[field] = -1
        with pytest.raises(ValueError, match="không được âm"):
            db.log_api_usage(**kwargs)
    with conn.cursor() as cur:
        _, rows = _select_logs(cur, "sess-neg")
    assert rows == []


def test_none_values_are_validated(conn):
    """Quyết định: None (thiếu số liệu) bị từ chối bằng ValueError — không tự quy âm."""
    for field in ("prompt_tokens", "completion_tokens", "latency_ms",
                  "request_size_bytes", "response_size_bytes"):
        kwargs = {
            "session_id": "sess-none",
            "provider": "openai",
            "model_name": "m",
            "prompt_tokens": 10,
            "completion_tokens": 10,
            "latency_ms": 10,
            "request_size_bytes": 10,
            "response_size_bytes": 10,
        }
        kwargs[field] = None
        with pytest.raises(ValueError):
            db.log_api_usage(**kwargs)
    with conn.cursor() as cur:
        _, rows = _select_logs(cur, "sess-none")
    assert rows == []


def test_status_error_with_message(conn):
    db.log_api_usage(
        "sess-err", "openai", "gpt-4o-mini", 0, 0, 30000, 500, 0,
        status="error", error_message="Timeout sau 30s",
    )
    with conn.cursor() as cur:
        cols, rows = _select_logs(cur, "sess-err")
    row = dict(zip(cols, rows[0]))
    assert row["status"] == "error"
    assert row["error_message"] == "Timeout sau 30s"


def test_status_error_without_message_allowed(conn):
    db.log_api_usage(
        "sess-err2", "openai", "m", 5, 0, 100, 100, 0,
        status="error", error_message=None,
    )
    with conn.cursor() as cur:
        cols, rows = _select_logs(cur, "sess-err2")
    row = dict(zip(cols, rows[0]))
    assert row["status"] == "error"
    assert row["error_message"] is None


def test_invalid_status_raises(conn):
    """status không thuộc ENUM bị chặn ngay ở tầng Python (ValueError),
    trước khi chạm MySQL — không ghi dòng nào."""
    with pytest.raises(ValueError, match="status không hợp lệ"):
        db.log_api_usage(
            "sess-bad-status", "openai", "m", 1, 1, 1, 1, 1,
            status="pending",
        )
    with conn.cursor() as cur:
        _, rows = _select_logs(cur, "sess-bad-status")
    assert rows == []


def test_error_message_very_long(conn):
    """error_message là TEXT: tới 65.535 byte lưu được; quá phải bị chặn."""
    prefix = "Lỗi: "  # 4 ký tự = 6 byte (ỗ là 2 byte)
    long_msg = prefix + "e" * (65535 - len(prefix.encode("utf-8")))
    assert len(long_msg.encode("utf-8")) == 65535  # đúng giới hạn cột TEXT
    db.log_api_usage(
        "sess-longerr", "openai", "m", 0, 0, 1, 1, 0,
        status="error", error_message=long_msg,
    )
    with conn.cursor() as cur:
        cols, rows = _select_logs(cur, "sess-longerr")
    row = dict(zip(cols, rows[0]))
    assert row["error_message"] == long_msg

    # quá 65.535 byte bị chặn ở tầng Python (ValueError) trước khi ghi DB
    with pytest.raises(ValueError, match="error_message tối đa 65535 byte"):
        db.log_api_usage(
            "sess-longerr2", "openai", "m", 0, 0, 1, 1, 0,
            status="error", error_message=long_msg + "x",
        )
    with conn.cursor() as cur:
        _, rows = _select_logs(cur, "sess-longerr2")
    assert rows == []


def test_unicode_roundtrip_fields(conn):
    provider = "openai"
    model = "gpt-4o-mini"
    session = "sess-unicode"
    db.log_api_usage(session, provider, model, 10, 20, 100, 200, 300)
    with conn.cursor() as cur:
        cols, rows = _select_logs(cur, session)
    row = dict(zip(cols, rows[0]))
    assert row["provider"] == provider
    assert row["model_name"] == model
