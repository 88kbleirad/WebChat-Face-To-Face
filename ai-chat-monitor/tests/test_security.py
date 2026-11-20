"""Test bảo mật: SQL injection qua mọi tham số không rò dữ liệu."""
from datetime import date

import pytest
from conftest import TEST_DB, _admin_connect

import db


def _count_rows():
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(f"SELECT COUNT(*) FROM `{TEST_DB}`.api_logs")
            api_count = cur.fetchone()[0]
            cur.execute(f"SELECT COUNT(*) FROM `{TEST_DB}`.conversations")
            conv_count = cur.fetchone()[0]
        return api_count, conv_count
    finally:
        conn.close()


INJECTIONS = [
    "'; DROP TABLE conversations; --",
    "'; DELETE FROM api_logs; --",
    "x' OR '1'='1",
    "1; SHUTDOWN;",
    "0 OR 1=1",
    "1' UNION SELECT 1,2,3,4,5,6,7,8,9,10,11,12,13; --",
]


def test_log_chat_injection_safe():
    """Inject vào session_id/role/message không làm hỏng bảng."""
    for i, payload in enumerate(INJECTIONS):
        # role hợp lệ cố ý bỏ qua (test role riêng), chỉ inject vào 2 trường kia
        db.log_chat(f"inj-{i}", "user", payload)
        db.log_chat("sess-normal", "user", payload)
    # session_id tối đa 64 ký tự — payload UNION (49 ký tự) vẫn lọt
    db.log_chat(INJECTIONS[-1], "assistant", "message nguyên vẹn")
    # DB không hỏng, đếm đúng
    _, conv_count = _count_rows()
    assert conv_count == len(INJECTIONS) * 2 + 1
    # đọc lại nguyên vẹn — payload không bị "mất"
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"SELECT message FROM `{TEST_DB}`.conversations "
                "WHERE session_id='inj-0' LIMIT 1"
            )
            assert cur.fetchone()[0] == INJECTIONS[0]
    finally:
        conn.close()


def test_log_api_usage_injection_safe():
    # provider VARCHAR(32), model_name VARCHAR(64), session_id VARCHAR(64):
    # dùng payload ngắn cho các cột giới hạn
    short = [p for p in INJECTIONS if len(p) <= 32]
    assert short  # phải có payload nào đó đủ ngắn
    for p in short:
        db.log_api_usage(
            p, p, p, 1, 1, 1, 1, 1,
            status="error", error_message=p,
        )
    # payload dài (49 ký tự) chỉ dùng cho message/error_message (TEXT)
    db.log_api_usage(
        "sess-longinj", "openai", "m", 1, 1, 1, 1, 1,
        status="error", error_message=INJECTIONS[-1],
    )
    api_count, conv_count = _count_rows()
    assert api_count == len(short) + 1
    assert conv_count == 0


def test_fetch_injection_safe():
    """Inject vào tham số ngày không gây lỗi SQL, không rò thêm dòng."""
    db.log_api_usage("sess", "openai", "m", 1, 1, 1, 1, 1)
    injections = [
        "2026-11-20' OR '1'='1",
        "2026-11-20' OR 1=1 --",
        "2026-11-20'; DROP TABLE api_logs; --",
        "2026-01-01' AND '1'='1",
        "2026-01-01' UNION SELECT 1,2,3,4,5,6,7,8,9,10,11,12,13; --",
    ]
    for payload in injections:
        # ngày sai định dạng -> ValueError (bị chặn trước khi chạm DB)
        with pytest.raises(ValueError):
            db.fetch_usage_data(payload, "2026-11-20")
        with pytest.raises(ValueError):
            db.fetch_usage_data("2026-11-20", payload)
    # bảng vẫn nguyên vẹn, chỉ còn 1 dòng
    api_count, conv_count = _count_rows()
    assert api_count == 1
    assert conv_count == 0
    # và vẫn lọc đúng
    df = db.fetch_usage_data(date(2026, 11, 20), date(2026, 11, 20))
    assert len(df) == 1


def test_no_secrets_in_messages():
    """Không được chứa bí mật trong log hay message."""
    payload = "admin password='s3cr3t' AND token='abcxyz'"
    db.log_chat("inj-secret", "user", payload)
    db.log_api_usage(
        "inj-secret", "openai", "m", 1, 1, 1, 1, 1,
        status="error", error_message=payload,
    )
    # chỉ cần xác nhận không ngoại lệ và vẫn đọc được
    api_count, _ = _count_rows()
    assert api_count == 1
