"""Tầng database cho ứng dụng AI Chat Monitor.

Chịu trách nhiệm kết nối MySQL và ghi/đọc dữ liệu
hội thoại (conversations) và log sử dụng API (api_logs).
"""
from __future__ import annotations

import math
import os
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, time, timedelta
from typing import Any, cast

import mysql.connector
import pandas as pd
from dotenv import load_dotenv
from mysql.connector import Error
from mysql.connector.abstracts import MySQLConnectionAbstract

load_dotenv()

# Tên biến môi trường tương ứng với từng tham số kết nối
ENV_KEYS: dict[str, str] = {
    "host": "DB_HOST",
    "port": "DB_PORT",
    "user": "DB_USER",
    "password": "DB_PASSWORD",
    "database": "DB_NAME",
}

# Cấu hình mặc định; có thể ghi đè qua file .env
DB_CONFIG_DEFAULTS: dict[str, Any] = {
    "host": "localhost",
    "port": 3306,
    "user": "root",
    "password": "",
    "database": "ai_chat_personal",
}

# Giới hạn lấy đúng theo schema.sql (kiểm tra trước khi ghi để báo lỗi rõ ràng)
MAX_TEXT_BYTES = 65535  # cột TEXT
MAX_SESSION_ID_LEN = 64  # VARCHAR(64)
MAX_PROVIDER_LEN = 32  # VARCHAR(32)
MAX_MODEL_NAME_LEN = 64  # VARCHAR(64)
VALID_ROLES = ("user", "assistant", "system")
VALID_STATUSES = ("success", "error")


class DatabaseConnectionError(Exception):
    """Lỗi kết nối MySQL.

    Được raise khi không thể kết nối với máy chủ MySQL,
    thường vì MySQL trong XAMPP chưa được bật.
    """

    def __init__(self, message: str = "Không thể kết nối MySQL. Hãy bật MySQL trong XAMPP.") -> None:
        super().__init__(message)
        self.message = message


def _db_config() -> dict[str, Any]:
    """Đọc cấu hình từ biến môi trường/.env, gộp với giá trị mặc định."""
    config = DB_CONFIG_DEFAULTS.copy()
    for key, env_name in ENV_KEYS.items():
        env_value = os.getenv(env_name)
        if env_value is not None:
            config[key] = env_value

    try:
        config["port"] = int(config["port"])
    except (TypeError, ValueError) as e:
        raise ValueError(f"DB_PORT không hợp lệ: {config['port']!r} (phải là số nguyên).") from e
    return config


def _friendly_message(error: Error, config: dict[str, Any]) -> str:
    """Dịch lỗi MySQL sang thông báo tiếng Việt dễ hiểu (không lộ mật khẩu)."""
    if error.errno == 1049:  # ER_BAD_DB_ERROR
        return (
            f"Không tìm thấy database '{config['database']}'. "
            "Hãy import schema.sql trước (phpMyAdmin → Import, hoặc: mysql -u root < schema.sql)."
        )
    if error.errno == 1045:  # ER_ACCESS_DENIED_ERROR
        return (
            "Sai tài khoản hoặc mật khẩu MySQL. "
            f"Kiểm tra DB_USER/DB_PASSWORD trong .env (đang dùng user '{config['user']}')."
        )
    return (
        "Không thể kết nối MySQL. Hãy bật MySQL trong XAMPP "
        f"(đang thử {config['host']}:{config['port']})."
    )


def get_connection() -> MySQLConnectionAbstract:
    """Trả về connection MySQL.

    Raises:
        DatabaseConnectionError: Nếu MySQL chưa bật hoặc không kết nối được.
    """
    config = _db_config()
    try:
        # connect() có thể trả về PooledMySQLConnection khi dùng pooling
        connection = mysql.connector.connect(**config)
        return cast(MySQLConnectionAbstract, connection)
    except Error as e:
        raise DatabaseConnectionError(_friendly_message(e, config)) from e


@contextmanager
def connection_scope() -> Iterator[MySQLConnectionAbstract]:
    """Context manager quản lý vòng đời connection.

    Tự động đóng connection khi thoát khối lệnh,
    kể cả khi có exception xảy ra.
    """
    connection = get_connection()
    try:
        yield connection
    finally:
        connection.close()


def _check_choice(value: Any, name: str, allowed: tuple[str, ...]) -> str:
    """Kiểm tra giá trị thuộc tập cho phép."""
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(
            f"{name} không hợp lệ: {value!r}. Chỉ nhận: {', '.join(allowed)}."
        )
    return value


def _check_str(value: Any, name: str, max_len: int, allow_empty: bool = False) -> str:
    """Kiểm tra chuỗi có độ dài nằm trong giới hạn cột."""
    # ValueError (không phải TypeError) là hợp đồng lỗi dữ liệu của module này
    if not isinstance(value, str):
        raise ValueError(f"{name} phải là chuỗi, nhận {type(value).__name__}.")  # noqa: TRY004
    if not allow_empty and value == "":
        raise ValueError(f"{name} không được để rỗng.")
    if len(value) > max_len:
        raise ValueError(f"{name} tối đa {max_len} ký tự, nhận {len(value)} ký tự.")
    return value


def _check_text(value: Any, name: str) -> str:
    """Kiểm tra chuỗi không vượt giới hạn byte của cột TEXT (65.535 byte)."""
    # ValueError (không phải TypeError) là hợp đồng lỗi dữ liệu của module này
    if not isinstance(value, str):
        raise ValueError(f"{name} phải là chuỗi, nhận {type(value).__name__}.")  # noqa: TRY004
    size = len(value.encode("utf-8"))
    if size > MAX_TEXT_BYTES:
        raise ValueError(
            f"{name} tối đa {MAX_TEXT_BYTES} byte (cột TEXT), nhận {size} byte."
        )
    return value


def _check_non_negative_int(value: Any, name: str) -> int:
    """Kiểm tra số nguyên không âm; sai thì báo lỗi tiếng Việt."""
    if value is None:
        raise ValueError(f"{name} không được để trống (None).")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} phải là số, nhận {type(value).__name__}.")  # noqa: TRY004
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{name} phải là số hữu hạn, nhận {value}.")
        value = round(value)
    if value < 0:
        raise ValueError(f"{name} không được âm (nhận {value}).")
    return value


def log_chat(session_id: str, role: str, message: str) -> None:
    """Ghi một tin nhắn hội thoại vào bảng conversations.

    Args:
        session_id: Mã phiên hội thoại (tối đa 64 ký tự).
        role: 'user', 'assistant' hoặc 'system'.
        message: Nội dung tin nhắn (rỗng được, tối đa 65.535 byte).
    """
    _check_str(session_id, "session_id", MAX_SESSION_ID_LEN)
    _check_choice(role, "role", VALID_ROLES)
    _check_text(message, "message")

    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO conversations (session_id, role, message)
            VALUES (%s, %s, %s)
            """,
            (session_id, role, message),
        )
        conn.commit()


def log_api_usage(
    session_id: str,
    provider: str,
    model_name: str,
    prompt_tokens: int,
    completion_tokens: int,
    latency_ms: int,
    request_size_bytes: int,
    response_size_bytes: int,
    status: str = "success",
    error_message: str | None = None,
) -> None:
    """Ghi log sử dụng API LLM vào bảng api_logs.

    total_tokens được tự động tính = prompt_tokens + completion_tokens.
    Mọi số liệu phải là số không âm; None hoặc số âm bị từ chối bằng ValueError.

    Args:
        session_id: Mã phiên hội thoại (tối đa 64 ký tự).
        provider: Nhà cung cấp model (VD: 'openai', 'gemini'), tối đa 32 ký tự.
        model_name: Tên model (VD: 'gpt-4o-mini'), tối đa 64 ký tự.
        prompt_tokens: Số token phần prompt.
        completion_tokens: Số token phần sinh.
        latency_ms: Thời gian phản hồi (miligiây).
        request_size_bytes: Kích thước request (byte).
        response_size_bytes: Kích thước response (byte).
        status: 'success' hoặc 'error'.
        error_message: Thông báo lỗi (tối đa 65.535 byte), thường dùng khi status='error'.
    """
    _check_str(session_id, "session_id", MAX_SESSION_ID_LEN)
    _check_str(provider, "provider", MAX_PROVIDER_LEN)
    _check_str(model_name, "model_name", MAX_MODEL_NAME_LEN)
    _check_choice(status, "status", VALID_STATUSES)

    prompt = _check_non_negative_int(prompt_tokens, "prompt_tokens")
    completion = _check_non_negative_int(completion_tokens, "completion_tokens")
    latency = _check_non_negative_int(latency_ms, "latency_ms")
    req_bytes = _check_non_negative_int(request_size_bytes, "request_size_bytes")
    resp_bytes = _check_non_negative_int(response_size_bytes, "response_size_bytes")

    if error_message is not None:
        _check_text(error_message, "error_message")

    total_tokens = prompt + completion
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO api_logs (
                session_id, provider, model_name,
                prompt_tokens, completion_tokens, total_tokens,
                latency_ms, request_size_bytes, response_size_bytes,
                status, error_message
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (
                session_id,
                provider,
                model_name,
                prompt,
                completion,
                total_tokens,
                latency,
                req_bytes,
                resp_bytes,
                status,
                error_message,
            ),
        )
        conn.commit()


def fetch_conversations(session_id: str, limit: int | None = None) -> list[dict[str, Any]]:
    """Đọc hội thoại của một phiên, sắp xếp cũ → mới (để hiển thị lại trang chat).

    Args:
        session_id: Mã phiên hội thoại (tối đa 64 ký tự).
        limit: Chỉ lấy N tin nhắn MỚI NHẤT (None = lấy hết). Kết quả vẫn trả về
            theo thứ tự cũ → mới để hiển thị/nuôi mô hình đúng mạch hội thoại.

    Returns:
        Danh sách dict với các khoá: id, role, message, created_at.
    """
    _check_str(session_id, "session_id", MAX_SESSION_ID_LEN)

    if limit is None:
        query = (
            "SELECT id, role, message, created_at FROM conversations "
            "WHERE session_id = %s ORDER BY created_at ASC, id ASC"
        )
        params: tuple[Any, ...] = (session_id,)
    else:
        limit = _check_non_negative_int(limit, "limit")
        # Lấy N dòng mới nhất trong subquery rồi đảo lại thành cũ → mới
        query = (
            "SELECT * FROM ("
            " SELECT id, role, message, created_at FROM conversations "
            " WHERE session_id = %s ORDER BY created_at DESC, id DESC LIMIT %s"
            ") AS recent ORDER BY created_at ASC, id ASC"
        )
        params = (session_id, limit)

    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(query, params)
        return list(cursor.fetchall() or [])


def _day_start(value: str | date | datetime) -> datetime:
    """Chuẩn hóa start_date/end_date (str 'YYYY-MM-DD' hoặc date) về 00:00:00."""
    if isinstance(value, datetime):
        return value.replace(hour=0, minute=0, second=0, microsecond=0)
    if isinstance(value, date):
        return datetime.combine(value, time.min)
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d")
    except ValueError as e:
        raise ValueError(
            f"Ngày không hợp lệ: {value!r}. Định dạng đúng là 'YYYY-MM-DD'."
        ) from e


def fetch_usage_data(
    start_date: str | date | datetime | None = None,
    end_date: str | date | datetime | None = None,
) -> pd.DataFrame:
    """Đọc dữ liệu từ bảng api_logs thành pandas DataFrame.

    Args:
        start_date: Lọc từ ngày này (YYYY-MM-DD, bao gồm cả ngày). None = không lọc.
        end_date: Lọc đến hết ngày này (YYYY-MM-DD, bao gồm cả ngày). None = không lọc.

    Returns:
        DataFrame với các cột trong bảng api_logs, sắp xếp mới nhất trước.
    """
    # So sánh trực tiếp trên created_at để tận dụng index idx_api_logs_created_at
    query = "SELECT * FROM api_logs WHERE 1=1"
    params: list[Any] = []

    if start_date is not None:
        query += " AND created_at >= %s"
        params.append(_day_start(start_date))
    if end_date is not None:
        query += " AND created_at < %s"
        params.append(_day_start(end_date) + timedelta(days=1))

    # Thêm id DESC để thứ tự ổn định khi nhiều dòng cùng created_at
    query += " ORDER BY created_at DESC, id DESC"

    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(query, tuple(params))
        columns = [desc[0] for desc in (cursor.description or [])]
        rows = cursor.fetchall() or []

    return pd.DataFrame(rows, columns=columns)
