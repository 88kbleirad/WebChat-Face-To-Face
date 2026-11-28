"""Tầng database cho WebChat.

Chịu trách nhiệm kết nối MySQL và ghi/đọc dữ liệu của ứng dụng:
- người dùng (``users``),
- lời mời kết bạn (``friend_requests``),
- tin nhắn giữa hai người (``messages``),
- số liệu thống kê cho dashboard quản trị.
"""
from __future__ import annotations

import hashlib
import math
import os
import re
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime, time as time_of_day, timedelta
from typing import Any, cast

import mysql.connector
import pandas as pd
from dotenv import load_dotenv
from mysql.connector import Error, pooling
from mysql.connector.abstracts import MySQLConnectionAbstract
from mysql.connector.errors import PoolError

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
    "database": "webchat_db",
}

# Giới hạn lấy đúng theo schema.sql (kiểm tra trước khi ghi để báo lỗi rõ ràng)
MAX_EMAIL_LEN = 190  # VARCHAR(190) — 190 ký tự utf8mb4 vừa giới hạn index 767 byte
MAX_PASSWORD_HASH_LEN = 255  # VARCHAR(255)
MAX_NAME_LEN = 120  # VARCHAR(120)
MAX_LOCATION_LEN = 120  # VARCHAR(120)
MAX_LANGUAGE_LEN = 40  # VARCHAR(40)
MAX_PROFILE_PIC_LEN = 255  # VARCHAR(255)
MAX_TEXT_BYTES = 65535  # cột TEXT

PASSWORD_MIN_LEN = 6
PASSWORD_MAX_LEN = 128

VALID_REQUEST_STATUSES = ("pending", "accepted", "rejected")

# Cảm xúc cho tin nhắn: chỉ nhận đúng danh sách này (frontend đọc lại từ đây), nên không
# có chuyện người dùng nhét văn bản tuỳ ý vào cột emoji. Không emoji nào chứa ':' hay ','.
VALID_REACTIONS: tuple[str, ...] = ("👍", "❤️", "😂", "😮", "😢", "🎉", "🔥")

# Kiểm tra email ở mức cơ bản: có phần trước @, tên miền và dấu chấm
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

# Các cột công khai của users (không bao giờ trả password_hash ra ngoài)
USER_FIELDS = (
    "id",
    "full_name",
    "role",
    "bio",
    "location",
    "native_language",
    "learning_language",
    "profile_pic",
    "is_onboarded",
    "created_at",
    "last_seen_at",
)


class DatabaseConnectionError(Exception):
    """Lỗi kết nối MySQL.

    Được raise khi không thể kết nối với máy chủ MySQL,
    thường vì MySQL trong XAMPP chưa được bật.
    """

    def __init__(self, message: str = "Không thể kết nối MySQL. Hãy bật MySQL trong XAMPP.") -> None:
        super().__init__(message)
        self.message = message


# Pool giữ lại các connection giữa request để mỗi request không phải mở connection mới.
POOL_SIZE = 5  # số connection tối đa trong pool
POOL_WAIT_ATTEMPTS = 100  # ~2 giây chờ khi pool tạm hết connection
POOL_WAIT_SECONDS = 0.02

_pools: dict[tuple[Any, ...], pooling.MySQLConnectionPool] = {}
_pools_lock = threading.Lock()


def _pool_key(config: dict[str, Any]) -> tuple[Any, ...]:
    """Khoá nhận diện pool: đổi bất kỳ tham số kết nối nào là đổi pool."""
    return (
        config["host"],
        config["port"],
        config["user"],
        config["password"],
        config["database"],
    )


def _get_pool(config: dict[str, Any]) -> pooling.MySQLConnectionPool:
    """Trả về pool của cấu hình hiện tại (tạo mới nếu chưa có hoặc cấu hình đã đổi)."""
    key = _pool_key(config)
    with _pools_lock:
        pool = _pools.get(key)
        if pool is None:
            pool = pooling.MySQLConnectionPool(
                pool_name="webchat_" + hashlib.sha1(repr(key).encode("utf-8")).hexdigest()[:16],
                pool_size=POOL_SIZE,
                **config,
            )
            _pools[key] = pool
        return pool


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
    """Trả về connection MySQL lấy từ pool dùng chung (tạo pool ở lần đầu).

    Pool nhỏ (``POOL_SIZE``) giữ lại connection giữa các request thay vì mở/đóng
    một connection mới mỗi lần gọi. Khi pool tạm hết connection, hàm chờ ngắn
    (``POOL_WAIT_ATTEMPTS`` x ``POOL_WAIT_SECONDS``) rồi mới báo lỗi.

    Raises:
        DatabaseConnectionError: Nếu MySQL chưa bật, sai cấu hình, hoặc pool đang bận.
    """
    config = _db_config()
    try:
        pool = _get_pool(config)
    except Error as e:
        raise DatabaseConnectionError(_friendly_message(e, config)) from e

    for attempt in range(POOL_WAIT_ATTEMPTS):
        try:
            return cast(MySQLConnectionAbstract, pool.get_connection())
        except PoolError:
            if attempt + 1 >= POOL_WAIT_ATTEMPTS:
                break
            time.sleep(POOL_WAIT_SECONDS)
        except Error as e:
            raise DatabaseConnectionError(_friendly_message(e, config)) from e

    raise DatabaseConnectionError(
        f"Không lấy được kết nối MySQL: pool đang bận (tối đa {POOL_SIZE} kết nối). Hãy thử lại."
    )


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


# --------------------------------------------------------------------------- #
# Kiểm tra dữ liệu đầu vào
# --------------------------------------------------------------------------- #
def reject_nul(value: str, name: str) -> str:
    """Từ chối ký tự NUL trong dữ liệu người dùng gửi lên (MySQL/HTML không dùng được).

    Raises:
        ValueError: Chuỗi chứa ``\\x00`` (kể cả ở giữa hoặc cuối).
    """
    if "\x00" in value:
        raise ValueError(f"{name} không được chứa ký tự NUL.")
    return value


def _check_str(value: Any, name: str, max_len: int, allow_empty: bool = False) -> str:
    """Kiểm tra chuỗi có độ dài nằm trong giới hạn cột."""
    # ValueError (không phải TypeError) là hợp đồng lỗi dữ liệu của module này
    if not isinstance(value, str):
        raise ValueError(f"{name} phải là chuỗi, nhận {type(value).__name__}.")  # noqa: TRY004
    if not allow_empty and value == "":
        raise ValueError(f"{name} không được để rỗng.")
    reject_nul(value, name)
    if len(value) > max_len:
        raise ValueError(f"{name} tối đa {max_len} ký tự, nhận {len(value)} ký tự.")
    return value


def _check_optional_str(value: Any, name: str, max_len: int) -> str | None:
    """Như _check_str nhưng cho phép None hoặc chuỗi rỗng (lưu thành NULL)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} phải là chuỗi, nhận {type(value).__name__}.")  # noqa: TRY004
    value = value.strip()
    if value == "":
        return None
    reject_nul(value, name)
    if len(value) > max_len:
        raise ValueError(f"{name} tối đa {max_len} ký tự, nhận {len(value)} ký tự.")
    return value


def _check_text(value: Any, name: str) -> str:
    """Kiểm tra chuỗi không vượt giới hạn byte của cột TEXT (65.535 byte)."""
    # ValueError (không phải TypeError) là hợp đồng lỗi dữ liệu của module này
    if not isinstance(value, str):
        raise ValueError(f"{name} phải là chuỗi, nhận {type(value).__name__}.")  # noqa: TRY004
    reject_nul(value, name)
    size = len(value.encode("utf-8"))
    if size > MAX_TEXT_BYTES:
        raise ValueError(f"{name} tối đa {MAX_TEXT_BYTES} byte (cột TEXT), nhận {size} byte.")
    return value


def _check_optional_text(value: Any, name: str) -> str | None:
    """Như _check_text nhưng cho phép None/rỗng (lưu thành NULL)."""
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{name} phải là chuỗi, nhận {type(value).__name__}.")  # noqa: TRY004
    value = value.strip()
    if value == "":
        return None
    return _check_text(value, name)


def _check_email(value: Any) -> str:
    """Kiểm tra email hợp lệ và trả về dạng chữ thường."""
    email = _check_str(value, "email", MAX_EMAIL_LEN).strip().lower()
    if not EMAIL_RE.match(email):
        raise ValueError(f"Email không hợp lệ: {value!r}.")
    return email


def _check_positive_int(value: Any, name: str) -> int:
    """Kiểm tra số nguyên dương (dùng cho id người dùng / id lời mời)."""
    result = _check_non_negative_int(value, name)
    if result == 0:
        raise ValueError(f"{name} phải là số nguyên dương (nhận {value!r}).")
    return result


def _check_non_negative_int(value: Any, name: str) -> int:
    """Kiểm tra số nguyên không âm; sai thì báo lỗi tiếng Việt."""
    if value is None:
        raise ValueError(f"{name} không được để trống (None).")
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{name} phải là số, nhận {type(value).__name__}.")  # noqa: TRY004
    if isinstance(value, str):
        text = value.strip()
        if not text.lstrip("+").isdigit():
            raise ValueError(f"{name} phải là số nguyên, nhận {value!r}.")
        value = int(text)
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError(f"{name} phải là số hữu hạn, nhận {value}.")
        value = round(value)
    if value < 0:
        raise ValueError(f"{name} không được âm (nhận {value}).")
    return value


def _check_choice(value: Any, name: str, allowed: tuple[str, ...]) -> str:
    """Kiểm tra giá trị thuộc tập cho phép."""
    if not isinstance(value, str) or value not in allowed:
        raise ValueError(f"{name} không hợp lệ: {value!r}. Chỉ nhận: {', '.join(allowed)}.")
    return value


def _check_pair(first: Any, second: Any) -> tuple[int, int]:
    """Kiểm tra hai id người dùng khác nhau, trả về (a, b) với a < b."""
    a = _check_positive_int(first, "user_id")
    b = _check_positive_int(second, "other_id")
    if a == b:
        raise ValueError("Không thể thao tác với chính mình.")
    return (a, b) if a < b else (b, a)


def _select_user_fields(alias: str = "u") -> str:
    """Danh sách cột công khai của users, có tiền tố bảng (VD: ``u.id``)."""
    return ", ".join(f"{alias}.{field}" for field in USER_FIELDS)


# --------------------------------------------------------------------------- #
# Người dùng
# --------------------------------------------------------------------------- #
def create_user(email: str, password_hash: str, full_name: str) -> int:
    """Tạo tài khoản mới, trả về id vừa tạo.

    Args:
        email: Email đăng nhập (duy nhất, không phân biệt hoa/thường).
        password_hash: Chuỗi đã băm (app.py băm bằng werkzeug, DB chỉ lưu).
        full_name: Họ tên hiển thị.

    Raises:
        ValueError: Email trùng hoặc dữ liệu không hợp lệ.
    """
    email = _check_email(email)
    _check_str(password_hash, "password_hash", MAX_PASSWORD_HASH_LEN)
    full_name = _check_str(full_name, "full_name", MAX_NAME_LEN).strip()
    if not full_name:
        raise ValueError("full_name không được để rỗng.")

    with connection_scope() as conn, conn.cursor() as cursor:
        try:
            cursor.execute(
                "INSERT INTO users (email, password_hash, full_name) VALUES (%s, %s, %s)",
                (email, password_hash, full_name),
            )
        except Error as e:
            if e.errno == 1062:  # ER_DUP_ENTRY
                raise ValueError(f"Email {email!r} đã được đăng ký.") from e
            raise
        conn.commit()
        return int(cursor.lastrowid or 0)


def get_user_by_email(email: str) -> dict[str, Any] | None:
    """Đọc người dùng theo email (kèm password_hash để kiểm tra mật khẩu).

    Returns:
        dict hoặc None nếu không có ai với email đó.
    """
    email = _check_email(email)
    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(
            f"SELECT {_select_user_fields()}, u.password_hash, u.email FROM users u WHERE u.email = %s",
            (email,),
        )
        return cast("dict[str, Any] | None", cursor.fetchone())


def get_user(user_id: int) -> dict[str, Any] | None:
    """Đọc người dùng theo id (không kèm password_hash)."""
    user_id = _check_positive_int(user_id, "user_id")
    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(f"SELECT {_select_user_fields()} FROM users u WHERE u.id = %s", (user_id,))
        return cast("dict[str, Any] | None", cursor.fetchone())


def get_password_hash(user_id: int) -> str | None:
    """Đọc hash mật khẩu của một người dùng (dùng khi đổi mật khẩu)."""
    user_id = _check_positive_int(user_id, "user_id")
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute("SELECT password_hash FROM users WHERE id = %s", (user_id,))
        row = cursor.fetchone()
    return str(row[0]) if row else None


def save_onboarding(
    user_id: int,
    full_name: str,
    bio: str | None = None,
    location: str | None = None,
    native_language: str | None = None,
    learning_language: str | None = None,
    profile_pic: str | None = None,
) -> None:
    """Lưu hồ sơ và bật cờ is_onboarded (dùng cho cả onboarding và sửa hồ sơ)."""
    user_id = _check_positive_int(user_id, "user_id")
    full_name = _check_str(full_name, "full_name", MAX_NAME_LEN).strip()
    if not full_name:
        raise ValueError("full_name không được để rỗng.")
    bio = _check_optional_text(bio, "bio")
    location = _check_optional_str(location, "location", MAX_LOCATION_LEN)
    native_language = _check_optional_str(native_language, "native_language", MAX_LANGUAGE_LEN)
    learning_language = _check_optional_str(learning_language, "learning_language", MAX_LANGUAGE_LEN)
    profile_pic = _check_optional_str(profile_pic, "profile_pic", MAX_PROFILE_PIC_LEN)

    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            """
            UPDATE users
               SET full_name = %s,
                   bio = %s,
                   location = %s,
                   native_language = %s,
                   learning_language = %s,
                   profile_pic = %s,
                   is_onboarded = 1
             WHERE id = %s
            """,
            (
                full_name,
                bio,
                location,
                native_language,
                learning_language,
                profile_pic,
                user_id,
            ),
        )
        conn.commit()
        if cursor.rowcount == 0:
            raise ValueError(f"Không tìm thấy người dùng id={user_id}.")


LAST_SEEN_MIN_INTERVAL_SECONDS = 30  # chỉ ghi last_seen_at khi đã cũ hơn 30 giây


def touch_last_seen(user_id: int) -> None:
    """Cập nhật thời điểm hoạt động gần nhất, nhưng chỉ khi bản ghi đã cũ hơn 30 giây.

    Nhờ vậy mỗi lần polling không phải ghi lại ``users`` (giảm tải); trạng thái
    "đang hoạt động" vẫn đúng vì cửa sổ online là 5 phút.
    """
    user_id = _check_positive_int(user_id, "user_id")
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            """
            UPDATE users
               SET last_seen_at = NOW()
             WHERE id = %s
               AND (last_seen_at IS NULL
                    OR last_seen_at < NOW() - INTERVAL %s SECOND)
            """,
            (user_id, LAST_SEEN_MIN_INTERVAL_SECONDS),
        )
        conn.commit()


# --------------------------------------------------------------------------- #
# Lời mời kết bạn / bạn bè
# --------------------------------------------------------------------------- #
def get_friend_request_between(user_id: int, other_id: int) -> dict[str, Any] | None:
    """Đọc lời mời kết bạn giữa hai người (bất kể ai là người gửi)."""
    a, b = _check_pair(user_id, other_id)
    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(
            """
            SELECT id, sender_id, recipient_id, status, created_at, responded_at
              FROM friend_requests
             WHERE (sender_id = %s AND recipient_id = %s)
                OR (sender_id = %s AND recipient_id = %s)
             LIMIT 1
            """,
            (a, b, b, a),
        )
        return cast("dict[str, Any] | None", cursor.fetchone())


def send_friend_request(sender_id: int, recipient_id: int) -> int:
    """Gửi lời mời kết bạn, trả về id của lời mời.

    Mỗi cặp người dùng chỉ có một dòng: nếu trước đó đã có lời mời bị từ chối,
    dòng đó được đặt lại thành 'pending' theo chiều mới.

    Raises:
        ValueError: Tự gửi cho mình, người nhận không tồn tại,
            đã là bạn bè, hoặc đang có lời mời chờ.
    """
    sender_id = _check_positive_int(sender_id, "sender_id")
    recipient_id = _check_positive_int(recipient_id, "recipient_id")
    if sender_id == recipient_id:
        raise ValueError("Không thể tự gửi lời mời kết bạn cho chính mình.")

    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute("SELECT id FROM users WHERE id = %s", (recipient_id,))
        if cursor.fetchone() is None:
            raise ValueError(f"Người dùng id={recipient_id} không tồn tại.")

        cursor.execute(
            """
            SELECT id, status FROM friend_requests
             WHERE (sender_id = %s AND recipient_id = %s)
                OR (sender_id = %s AND recipient_id = %s)
             LIMIT 1
            """,
            (sender_id, recipient_id, recipient_id, sender_id),
        )
        existing = cursor.fetchone()

        if existing is None:
            cursor.execute(
                "INSERT INTO friend_requests (sender_id, recipient_id) VALUES (%s, %s)",
                (sender_id, recipient_id),
            )
            request_id = int(cursor.lastrowid or 0)
        else:
            if existing["status"] == "accepted":
                raise ValueError("Hai người đã là bạn bè.")
            if existing["status"] == "pending":
                raise ValueError("Đã có lời mời kết bạn đang chờ xử lý.")
            # Lời mời cũ đã bị từ chối -> gửi lại (đổi chiều theo người gửi mới)
            cursor.execute(
                """
                UPDATE friend_requests
                   SET sender_id = %s, recipient_id = %s, status = 'pending',
                       created_at = NOW(), responded_at = NULL
                 WHERE id = %s
                """,
                (sender_id, recipient_id, existing["id"]),
            )
            request_id = int(existing["id"])

        conn.commit()
    return request_id


def _respond_to_request(user_id: int, request_id: int, status: str) -> bool:
    """Người nhận đổi trạng thái lời mời; trả về True nếu có dòng được cập nhật."""
    user_id = _check_positive_int(user_id, "user_id")
    request_id = _check_positive_int(request_id, "request_id")
    status = _check_choice(status, "status", VALID_REQUEST_STATUSES)
    if status == "pending":
        raise ValueError("Không thể đặt lại trạng thái 'pending' bằng hàm này.")

    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            """
            UPDATE friend_requests
               SET status = %s, responded_at = NOW()
             WHERE id = %s AND recipient_id = %s AND status = 'pending'
            """,
            (status, request_id, user_id),
        )
        conn.commit()
        return cursor.rowcount == 1


def accept_friend_request(user_id: int, request_id: int) -> bool:
    """Chấp nhận lời mời (chỉ người nhận, chỉ khi đang 'pending')."""
    return _respond_to_request(user_id, request_id, "accepted")


def reject_friend_request(user_id: int, request_id: int) -> bool:
    """Từ chối lời mời (chỉ người nhận, chỉ khi đang 'pending')."""
    return _respond_to_request(user_id, request_id, "rejected")


def get_friends(user_id: int) -> list[dict[str, Any]]:
    """Danh sách bạn bè (đã 'accepted') kèm số tin nhắn chưa đọc, sắp theo tên."""
    user_id = _check_positive_int(user_id, "user_id")
    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(
            f"""
            SELECT {_select_user_fields()},
                   (SELECT COUNT(*)
                      FROM messages m
                      LEFT JOIN chat_states cs
                             ON cs.user_id = %(me)s AND cs.peer_id = u.id
                     WHERE m.user_a_id = LEAST(%(me)s, u.id)
                       AND m.user_b_id = GREATEST(%(me)s, u.id)
                       AND m.sender_id = u.id
                       AND m.deleted_at IS NULL
                       AND m.id > COALESCE(cs.last_read_message_id, 0)) AS unread
              FROM friend_requests fr
              JOIN users u
                ON u.id = CASE WHEN fr.sender_id = %(me)s THEN fr.recipient_id ELSE fr.sender_id END
             WHERE fr.status = 'accepted'
               AND (fr.sender_id = %(me)s OR fr.recipient_id = %(me)s)
             ORDER BY u.full_name, u.id
            """,
            {"me": user_id},
        )
        return list(cursor.fetchall() or [])


def get_incoming_requests(user_id: int) -> list[dict[str, Any]]:
    """Lời mời đang chờ mà mình là người nhận (kèm thông tin người gửi)."""
    user_id = _check_positive_int(user_id, "user_id")
    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(
            f"""
            SELECT fr.id AS request_id, fr.created_at AS requested_at,
                   {_select_user_fields()}
              FROM friend_requests fr
              JOIN users u ON u.id = fr.sender_id
             WHERE fr.recipient_id = %s AND fr.status = 'pending'
             ORDER BY fr.created_at DESC, fr.id DESC
            """,
            (user_id,),
        )
        return list(cursor.fetchall() or [])


def get_outgoing_requests(user_id: int) -> list[dict[str, Any]]:
    """Lời mời đang chờ mà mình đã gửi (kèm thông tin người nhận)."""
    user_id = _check_positive_int(user_id, "user_id")
    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(
            f"""
            SELECT fr.id AS request_id, fr.created_at AS requested_at,
                   {_select_user_fields()}
              FROM friend_requests fr
              JOIN users u ON u.id = fr.recipient_id
             WHERE fr.sender_id = %s AND fr.status = 'pending'
             ORDER BY fr.created_at DESC, fr.id DESC
            """,
            (user_id,),
        )
        return list(cursor.fetchall() or [])


def get_accepted_requests(user_id: int, limit: int = 20) -> list[dict[str, Any]]:
    """Lời mời mình đã gửi và được chấp nhận (thông báo "đã chấp nhận lời mời")."""
    user_id = _check_positive_int(user_id, "user_id")
    limit = _check_non_negative_int(limit, "limit")
    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(
            f"""
            SELECT fr.id AS request_id, fr.responded_at AS accepted_at,
                   {_select_user_fields()}
              FROM friend_requests fr
              JOIN users u ON u.id = fr.recipient_id
             WHERE fr.sender_id = %s AND fr.status = 'accepted'
             ORDER BY fr.responded_at DESC, fr.id DESC
             LIMIT %s
            """,
            (user_id, limit),
        )
        return list(cursor.fetchall() or [])


def count_pending_requests(user_id: int) -> int:
    """Số lời mời kết bạn đang chờ mình xử lý (dùng cho badge trên navbar)."""
    user_id = _check_positive_int(user_id, "user_id")
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            "SELECT COUNT(*) FROM friend_requests WHERE recipient_id = %s AND status = 'pending'",
            (user_id,),
        )
        row = cursor.fetchone()
        return int(row[0]) if row else 0


def remove_friend(user_id: int, peer_id: int) -> bool:
    """Huỷ kết bạn (xoá dòng 'accepted'); tin nhắn cũ vẫn còn trong DB."""
    a, b = _check_pair(user_id, peer_id)
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            """
            DELETE FROM friend_requests
             WHERE status = 'accepted'
               AND ((sender_id = %s AND recipient_id = %s)
                 OR (sender_id = %s AND recipient_id = %s))
            """,
            (a, b, b, a),
        )
        conn.commit()
        return cursor.rowcount == 1


def update_password(user_id: int, password_hash: str) -> None:
    """Đổi hash mật khẩu (app.py kiểm tra mật khẩu cũ và băm mật khẩu mới)."""
    user_id = _check_positive_int(user_id, "user_id")
    _check_str(password_hash, "password_hash", MAX_PASSWORD_HASH_LEN)
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            "UPDATE users SET password_hash = %s WHERE id = %s",
            (password_hash, user_id),
        )
        conn.commit()
        if cursor.rowcount == 0:
            raise ValueError(f"Không tìm thấy người dùng id={user_id}.")


def get_friend_ids(user_id: int) -> set[int]:
    """Tập id của bạn bè (để kiểm tra nhanh quyền nhắn tin)."""
    return {int(friend["id"]) for friend in get_friends(user_id)}


def get_recommended_users(user_id: int, limit: int = 12) -> list[dict[str, Any]]:
    """Gợi ý người học mới, kèm trạng thái quan hệ để hiển thị nút phù hợp.

    - Bỏ qua chính mình, người chưa khai báo hồ sơ và người đã là bạn bè.
    - Người đang có lời mời chờ được xếp lên đầu (``relation`` = ``pending_out``
      nếu mình đã mời, ``pending_in`` nếu họ mời mình).
    - Ưu tiên khớp ngôn ngữ: họ đang học ngôn ngữ bản xứ của mình, hoặc ngược lại.

    Returns:
        Danh sách dict gồm hồ sơ công khai + ``language_match`` (1/0/NULL)
        và ``relation`` (None / 'pending_out' / 'pending_in' / 'rejected').
    """
    user_id = _check_positive_int(user_id, "user_id")
    limit = _check_non_negative_int(limit, "limit")
    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(
            """
            SELECT u.id, u.full_name, u.bio, u.location, u.profile_pic,
                   u.native_language, u.learning_language,
                   (u.native_language = me.learning_language
                    OR u.learning_language = me.native_language) AS language_match,
                   CASE
                       WHEN fr.id IS NULL THEN NULL
                       WHEN fr.status = 'pending' AND fr.sender_id = me.id THEN 'pending_out'
                       WHEN fr.status = 'pending' THEN 'pending_in'
                       ELSE fr.status
                   END AS relation
              FROM users u
              JOIN users me ON me.id = %s
              LEFT JOIN friend_requests fr
                     ON (fr.sender_id = me.id AND fr.recipient_id = u.id)
                     OR (fr.sender_id = u.id AND fr.recipient_id = me.id)
             WHERE u.id <> me.id
               AND u.is_onboarded = 1
               AND (fr.id IS NULL OR fr.status <> 'accepted')
             ORDER BY (fr.status = 'pending') DESC,
                      language_match DESC,
                      u.created_at DESC,
                      u.id DESC
             LIMIT %s
            """,
            (user_id, limit),
        )
        return list(cursor.fetchall() or [])


# --------------------------------------------------------------------------- #
# Tin nhắn
# --------------------------------------------------------------------------- #
def send_message(
    sender_id: int,
    recipient_id: int,
    body: str,
    reply_to_id: int | None = None,
) -> int:
    """Gửi tin nhắn (có thể trả lời một tin trước), trả về id vừa tạo.

    Raises:
        ValueError: Nội dung rỗng/quá dài, gửi cho chính mình, người nhận không tồn tại,
            hoặc tin được trả lời không nằm trong chính hội thoại này.
    """
    sender_id = _check_positive_int(sender_id, "sender_id")
    recipient_id = _check_positive_int(recipient_id, "recipient_id")
    if sender_id == recipient_id:
        raise ValueError("Không thể tự nhắn tin cho chính mình.")
    body = _check_text(body, "body")
    if body.strip() == "":
        raise ValueError("Nội dung tin nhắn không được để trống.")
    if reply_to_id is not None:
        reply_to_id = _check_positive_int(reply_to_id, "reply_to_id")

    user_a_id, user_b_id = sorted((sender_id, recipient_id))
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute("SELECT id FROM users WHERE id = %s", (recipient_id,))
        if cursor.fetchone() is None:
            raise ValueError(f"Người dùng id={recipient_id} không tồn tại.")

        if reply_to_id is not None:
            cursor.execute(
                "SELECT id FROM messages WHERE id = %s AND user_a_id = %s AND user_b_id = %s",
                (reply_to_id, user_a_id, user_b_id),
            )
            if cursor.fetchone() is None:
                raise ValueError("Tin nhắn được trả lời không nằm trong hội thoại này.")

        if reply_to_id is None:
            cursor.execute(
                """
                INSERT INTO messages (user_a_id, user_b_id, sender_id, body)
                VALUES (%s, %s, %s, %s)
                """,
                (user_a_id, user_b_id, sender_id, body),
            )
        else:
            cursor.execute(
                """
                INSERT INTO messages (user_a_id, user_b_id, sender_id, body, reply_to_id)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (user_a_id, user_b_id, sender_id, body, reply_to_id),
            )
        conn.commit()
        return int(cursor.lastrowid or 0)


# Cảm xúc của một tin được gộp ngay trong câu SQL đọc tin nhắn: một lần polling vẫn chỉ
# tốn một truy vấn cho phần tin nhắn (không đếm thêm truy vấn riêng cho reaction).
# Mỗi tin tối đa 2 người thả (``set_reaction`` chỉ cho người trong hội thoại) nên
# GROUP_CONCAT không thể chạm ``group_concat_max_len``.
_REACTION_FIELDS = (
    "(SELECT GROUP_CONCAT(CONCAT(rx.user_id, ':', rx.emoji) ORDER BY rx.user_id SEPARATOR ',')"
    " FROM message_reactions rx WHERE rx.message_id = m.id) AS reactions_raw"
)

_MESSAGE_FIELDS = (
    "m.id, m.sender_id, m.body, m.created_at, m.edited_at, m.deleted_at, m.reply_to_id, "
    "r.sender_id AS reply_sender_id, r.body AS reply_body, r.deleted_at AS reply_deleted_at, "
    f"{_REACTION_FIELDS}"
)

_MESSAGE_JOINS = """
      FROM messages m
      LEFT JOIN messages r ON r.id = m.reply_to_id
"""

_MESSAGE_COLUMNS = f"""
    SELECT {_MESSAGE_FIELDS}{_MESSAGE_JOINS}
"""


def parse_reactions(raw: Any) -> list[dict[str, Any]]:
    """Giải mã cột gộp ``reactions_raw`` ('user_id:emoji', ngăn bằng ',') thành danh sách.

    Mọi emoji trong ``VALID_REACTIONS`` đều không chứa ':' hay ',', nên chuỗi gộp này
    giải mã được một cách xác định (và mỗi tin tối đa 2 người thả).
    """
    if not raw:
        return []
    return [
        {"user_id": int(user_id), "emoji": emoji}
        for user_id, _, emoji in (item.partition(":") for item in str(raw).split(","))
    ]


def _like_pattern(text: str) -> str:
    """Bọc chuỗi tìm kiếm thành mẫu LIKE và escape % _ \\ của người dùng."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def fetch_messages(
    user_id: int,
    peer_id: int,
    after_id: int = 0,
    limit: int = 200,
    before_id: int = 0,
    query: str | None = None,
) -> list[dict[str, Any]]:
    """Đọc tin nhắn giữa hai người, cũ → mới.

    Args:
        user_id: Người đang xem.
        peer_id: Người trò chuyện cùng.
        after_id: Chỉ lấy tin có id lớn hơn (polling tin mới).
        limit: Số tin nhắn tối đa.
        before_id: Chỉ lấy tin có id nhỏ hơn (tải tin cũ hơn).
        query: Lọc theo nội dung (tìm kiếm trong hội thoại).

    Returns:
        Danh sách tin nhắn kèm thông tin tin được trả lời (nếu có).
    """
    user_a_id, user_b_id = _check_pair(user_id, peer_id)
    after_id = _check_non_negative_int(after_id, "after_id")
    before_id = _check_non_negative_int(before_id, "before_id")
    limit = _check_non_negative_int(limit, "limit")
    if query is not None:
        query = _check_str(query.strip(), "query", 100)
        if query == "":
            query = None

    conditions = ["m.user_a_id = %s", "m.user_b_id = %s"]
    params: list[Any] = [user_a_id, user_b_id]
    if query is not None:
        conditions.append("m.body LIKE %s")
        params.append(_like_pattern(query))

    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        if after_id:
            sql = (
                f"{_MESSAGE_COLUMNS} WHERE " + " AND ".join(conditions + ["m.id > %s"])
                + " ORDER BY m.id ASC LIMIT %s"
            )
            cursor.execute(sql, tuple(params + [after_id, limit]))
            return list(cursor.fetchall() or [])

        if before_id:
            conditions.append("m.id < %s")
            params.append(before_id)
        # Lấy N tin MỚI NHẤT (index duyệt ngược) rồi đảo lại thành cũ → mới
        sql = f"{_MESSAGE_COLUMNS} WHERE " + " AND ".join(conditions) + " ORDER BY m.id DESC LIMIT %s"
        cursor.execute(sql, tuple(params + [limit]))
        return list(reversed(cursor.fetchall() or []))


def get_chat_context(
    user_id: int,
    peer_id: int,
    typing_seconds: int = 6,
) -> dict[str, Any] | None:
    """Hồ sơ người bạn + quan hệ bạn bè + trạng thái đọc/đang nhập trong MỘT truy vấn.

    Gộp 3 truy vấn cũ (``get_user`` + ``get_friend_request_between`` +
    ``get_peer_last_read``/``is_typing``) để mỗi lần poll chỉ cần 1 truy vấn.

    Returns:
        dict gồm hồ sơ công khai của ``peer_id`` + ``relation_status``
        ('accepted' khi là bạn bè), ``peer_last_read_id`` và ``peer_typing``.
        None nếu người đó không tồn tại hoặc hai người chưa là bạn bè.

    Raises:
        ValueError: Id không hợp lệ (kể cả khi hai id trùng nhau).
    """
    user_id, peer_id = _check_pair(user_id, peer_id)
    typing_seconds = _check_non_negative_int(typing_seconds, "typing_seconds")
    if typing_seconds <= 0:
        raise ValueError("typing_seconds phải lớn hơn 0.")

    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(
            f"""
            SELECT {_select_user_fields()},
                   fr.status AS relation_status,
                   COALESCE(cs.last_read_message_id, 0) AS peer_last_read_id,
                   (t.typing_at > NOW() - INTERVAL %s SECOND) AS peer_typing
              FROM users u
              LEFT JOIN friend_requests fr
                     ON fr.status = 'accepted'
                    AND ((fr.sender_id = %s AND fr.recipient_id = u.id)
                      OR (fr.sender_id = u.id AND fr.recipient_id = %s))
              LEFT JOIN chat_states cs
                     ON cs.user_id = u.id AND cs.peer_id = %s
              LEFT JOIN typing_state t
                     ON t.user_id = u.id AND t.peer_id = %s
             WHERE u.id = %s
            """,
            (typing_seconds, user_id, user_id, user_id, user_id, peer_id),
        )
        row = cursor.fetchone()

    if row is None or row.get("relation_status") != "accepted":
        return None
    return cast("dict[str, Any]", row)


def fetch_poll_batch(
    user_id: int,
    peer_id: int,
    after_id: int = 0,
    before_id: int = 0,
    limit: int = 200,
    recent_limit: int = 20,
    query: str | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Đọc tin mới (hoặc tin cũ hơn) VÀ danh sách tin gần nhất trong MỘT truy vấn.

    Giống ``fetch_messages`` nhưng gộp thêm ``recent`` (để thấy tin vừa sửa/thu hồi)
    vào cùng câu SQL — một lần polling chỉ tốn 1 truy vấn cho phần tin nhắn.

    Returns:
        (messages, recent): ``messages`` sắp cũ → mới như ``fetch_messages``;
        ``recent`` là ``recent_limit`` tin gần nhất, cũng sắp cũ → mới.
    """
    user_a_id, user_b_id = _check_pair(user_id, peer_id)
    after_id = _check_non_negative_int(after_id, "after_id")
    before_id = _check_non_negative_int(before_id, "before_id")
    limit = _check_non_negative_int(limit, "limit")
    recent_limit = _check_non_negative_int(recent_limit, "recent_limit")
    if query is not None:
        query = _check_str(query.strip(), "query", 100)
        if query == "":
            query = None

    conditions = ["user_a_id = %s", "user_b_id = %s"]
    params: list[Any] = [user_a_id, user_b_id]
    if query is not None:
        conditions.append("body LIKE %s")
        params.append(_like_pattern(query))
    where = " AND ".join(conditions)

    if after_id:
        messages_sql = (
            f"SELECT 'new' AS src, id FROM messages WHERE {where} AND id > %s "
            "ORDER BY id ASC LIMIT %s"
        )
        messages_params = params + [after_id, limit]
    elif before_id:
        messages_sql = (
            f"SELECT 'new' AS src, id FROM messages WHERE {where} AND id < %s "
            "ORDER BY id DESC LIMIT %s"
        )
        messages_params = params + [before_id, limit]
    else:
        messages_sql = f"SELECT 'new' AS src, id FROM messages WHERE {where} ORDER BY id DESC LIMIT %s"
        messages_params = params + [limit]

    recent_sql = f"SELECT 'recent' AS src, id FROM messages WHERE {where} ORDER BY id DESC LIMIT %s"
    recent_params = params + [recent_limit]

    sql = (
        f"SELECT sel.src AS src, {_MESSAGE_FIELDS}\n"
        f"  FROM ( ({messages_sql}) UNION ALL ({recent_sql}) ) sel\n"
        "  JOIN messages m ON m.id = sel.id\n"
        "  LEFT JOIN messages r ON r.id = m.reply_to_id\n"
        " ORDER BY m.id ASC"
    )

    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(sql, tuple(messages_params + recent_params))
        rows = list(cursor.fetchall() or [])

    messages: dict[int, dict[str, Any]] = {}
    recent: dict[int, dict[str, Any]] = {}
    for row in rows:  # đã sắp theo id tăng dần
        target = messages if row["src"] == "new" else recent
        target[int(row["id"])] = row
    return list(messages.values()), list(recent.values())


def get_message(message_id: int) -> dict[str, Any]:
    """Đọc một tin nhắn theo id (dùng để trả JSON ngay sau khi gửi/sửa).

    Raises:
        ValueError: Không tìm thấy tin nhắn.
    """
    message_id = _check_positive_int(message_id, "message_id")
    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(f"{_MESSAGE_COLUMNS} WHERE m.id = %s", (message_id,))
        row = cursor.fetchone()
    if row is None:
        raise ValueError(f"Không tìm thấy tin nhắn id={message_id}.")
    return cast("dict[str, Any]", row)


def count_messages(user_id: int, peer_id: int) -> int:
    """Số tin nhắn còn hiển thị giữa hai người (bỏ tin đã thu hồi)."""
    user_a_id, user_b_id = _check_pair(user_id, peer_id)
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            "SELECT COUNT(*) FROM messages "
            "WHERE user_a_id = %s AND user_b_id = %s AND deleted_at IS NULL",
            (user_a_id, user_b_id),
        )
        row = cursor.fetchone()
        return int(row[0]) if row else 0


def edit_message(user_id: int, message_id: int, body: str) -> bool:
    """Sửa nội dung tin nhắn của chính mình; trả về True nếu có dòng được sửa."""
    user_id = _check_positive_int(user_id, "user_id")
    message_id = _check_positive_int(message_id, "message_id")
    body = _check_text(body, "body")
    if body.strip() == "":
        raise ValueError("Nội dung tin nhắn không được để trống.")

    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            """
            UPDATE messages
               SET body = %s, edited_at = NOW()
             WHERE id = %s AND sender_id = %s AND deleted_at IS NULL
            """,
            (body, message_id, user_id),
        )
        conn.commit()
        return cursor.rowcount == 1


def delete_message(user_id: int, message_id: int) -> bool:
    """Thu hồi tin nhắn của chính mình (xoá mềm nội dung, xoá luôn cảm xúc của tin)."""
    user_id = _check_positive_int(user_id, "user_id")
    message_id = _check_positive_int(message_id, "message_id")

    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            """
            UPDATE messages
               SET body = '', deleted_at = NOW()
             WHERE id = %s AND sender_id = %s AND deleted_at IS NULL
            """,
            (message_id, user_id),
        )
        revoked = cursor.rowcount == 1
        if revoked:  # thu hồi rồi thì cảm xúc không còn nghĩa lý gì
            cursor.execute("DELETE FROM message_reactions WHERE message_id = %s", (message_id,))
        conn.commit()
        return revoked


def _fetch_reactions(cursor: Any, message_id: int) -> list[dict[str, Any]]:
    """Đọc cảm xúc hiện có của một tin, sắp theo ``user_id`` (kết quả ổn định)."""
    cursor.execute(
        "SELECT user_id, emoji FROM message_reactions WHERE message_id = %s ORDER BY user_id",
        (message_id,),
    )
    return [
        {"user_id": int(row["user_id"]), "emoji": row["emoji"]} for row in cursor.fetchall() or []
    ]


def get_reactions(message_id: int) -> list[dict[str, Any]]:
    """Danh sách cảm xúc của một tin nhắn (rỗng nếu chưa ai thả)."""
    message_id = _check_positive_int(message_id, "message_id")
    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        return _fetch_reactions(cursor, message_id)


def _checked_message_in_pair(cursor: Any, message_id: int, user_a_id: int, user_b_id: int) -> bool:
    """True nếu tin nhắn thuộc đúng hội thoại (và chưa bị thu hồi).

    Raises:
        ValueError: Tin nhắn đã bị thu hồi nên không thể thả cảm xúc.
    """
    cursor.execute(
        "SELECT user_a_id, user_b_id, deleted_at FROM messages WHERE id = %s", (message_id,)
    )
    row = cursor.fetchone()
    if row is None or (int(row["user_a_id"]), int(row["user_b_id"])) != (user_a_id, user_b_id):
        return False
    if row["deleted_at"] is not None:
        raise ValueError("Tin nhắn đã bị thu hồi nên không thể thả cảm xúc.")
    return True


def set_reaction(
    user_id: int, peer_id: int, message_id: int, emoji: str
) -> list[dict[str, Any]] | None:
    """Thả / đổi cảm xúc của mình cho một tin trong hội thoại.

    Mỗi người chỉ có một cảm xúc cho mỗi tin (khoá chính ``message_id, user_id``) nên
    thả emoji khác là đổi; dùng ``ON DUPLICATE KEY UPDATE`` để không có khe hở chèn trùng.

    Returns:
        Danh sách cảm xúc của tin sau khi ghi, hoặc ``None`` nếu tin nhắn không nằm
        trong hội thoại giữa hai người này.

    Raises:
        ValueError: Id không hợp lệ, emoji ngoài ``VALID_REACTIONS``, hoặc tin đã bị thu hồi.
    """
    # _check_pair trả về cặp đã sắp xếp nên phải giữ riêng id người thả, nếu không
    # người có id nhỏ hơn trong cặp sẽ bị ghi thay.
    reactor_id = _check_positive_int(user_id, "user_id")
    user_a_id, user_b_id = _check_pair(user_id, peer_id)
    message_id = _check_positive_int(message_id, "message_id")
    emoji = _check_choice(emoji, "emoji", VALID_REACTIONS)

    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        if not _checked_message_in_pair(cursor, message_id, user_a_id, user_b_id):
            return None
        cursor.execute(
            """
            INSERT INTO message_reactions (message_id, user_id, emoji)
            VALUES (%s, %s, %s)
            ON DUPLICATE KEY UPDATE emoji = VALUES(emoji), created_at = NOW()
            """,
            (message_id, reactor_id, emoji),
        )
        conn.commit()
        return _fetch_reactions(cursor, message_id)


def remove_reaction(user_id: int, peer_id: int, message_id: int) -> list[dict[str, Any]] | None:
    """Bỏ cảm xúc của mình khỏi một tin (bỏ khi chưa thả cũng không lỗi).

    Returns:
        Danh sách cảm xúc còn lại của tin, hoặc ``None`` nếu tin nhắn không nằm trong
        hội thoại giữa hai người này.

    Raises:
        ValueError: Id không hợp lệ.
    """
    reactor_id = _check_positive_int(user_id, "user_id")
    user_a_id, user_b_id = _check_pair(user_id, peer_id)
    message_id = _check_positive_int(message_id, "message_id")

    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        if not _checked_message_in_pair(cursor, message_id, user_a_id, user_b_id):
            return None
        cursor.execute(
            "DELETE FROM message_reactions WHERE message_id = %s AND user_id = %s",
            (message_id, reactor_id),
        )
        conn.commit()
        return _fetch_reactions(cursor, message_id)


# --------------------------------------------------------------------------- #
# Trạng thái đã đọc / đang nhập
# --------------------------------------------------------------------------- #
def mark_read(user_id: int, peer_id: int) -> int:
    """Đánh dấu đã đọc tới tin nhắn mới nhất của hội thoại, trả về mốc id đó."""
    user_a_id, user_b_id = _check_pair(user_id, peer_id)
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO chat_states (user_id, peer_id, last_read_message_id, updated_at)
            SELECT %(me)s, %(peer)s, COALESCE(MAX(id), 0), NOW()
              FROM messages
             WHERE user_a_id = %(a)s AND user_b_id = %(b)s
            ON DUPLICATE KEY UPDATE
                last_read_message_id =
                    GREATEST(chat_states.last_read_message_id, VALUES(last_read_message_id)),
                updated_at = NOW()
            """,
            {"me": user_id, "peer": peer_id, "a": user_a_id, "b": user_b_id},
        )
        conn.commit()
        cursor.execute(
            "SELECT last_read_message_id FROM chat_states WHERE user_id = %s AND peer_id = %s",
            (user_id, peer_id),
        )
        row = cursor.fetchone()
        return int(row[0]) if row else 0


def get_peer_last_read(user_id: int, peer_id: int) -> int:
    """Mốc tin nhắn mà người kia đã đọc trong hội thoại (0 nếu chưa đọc gì)."""
    _check_pair(user_id, peer_id)
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            "SELECT last_read_message_id FROM chat_states WHERE user_id = %s AND peer_id = %s",
            (peer_id, user_id),
        )
        row = cursor.fetchone()
        return int(row[0]) if row else 0


def count_unread(user_id: int) -> int:
    """Tổng số tin nhắn chưa đọc từ mọi người bạn (dùng cho badge trên navbar)."""
    user_id = _check_positive_int(user_id, "user_id")
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT COUNT(*)
              FROM messages m
              LEFT JOIN chat_states cs
                     ON cs.user_id = %(me)s AND cs.peer_id = m.sender_id
             WHERE (m.user_a_id = %(me)s OR m.user_b_id = %(me)s)
               AND m.sender_id <> %(me)s
               AND m.deleted_at IS NULL
               AND m.id > COALESCE(cs.last_read_message_id, 0)
            """,
            {"me": user_id},
        )
        row = cursor.fetchone()
        return int(row[0]) if row else 0


def get_conversations(user_id: int, limit: int = 20) -> list[dict[str, Any]]:
    """Hộp thư: mỗi người bạn đã nhắn tin, tin cuối cùng và số tin chưa đọc."""
    user_id = _check_positive_int(user_id, "user_id")
    limit = _check_non_negative_int(limit, "limit")
    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(
            """
            SELECT c.peer_id, u.full_name, u.profile_pic, u.native_language,
                   u.learning_language, u.last_seen_at,
                   m.id AS last_message_id, m.sender_id AS last_sender_id,
                   m.body AS last_body, m.created_at AS last_at, m.deleted_at AS last_deleted_at,
                   (SELECT COUNT(*)
                      FROM messages m2
                     WHERE m2.user_a_id = LEAST(%(me)s, c.peer_id)
                       AND m2.user_b_id = GREATEST(%(me)s, c.peer_id)
                       AND m2.sender_id <> %(me)s
                       AND m2.deleted_at IS NULL
                       AND m2.id > COALESCE(cs.last_read_message_id, 0)) AS unread
              FROM (SELECT CASE WHEN user_a_id = %(me)s THEN user_b_id ELSE user_a_id END AS peer_id,
                           MAX(id) AS last_id
                      FROM messages
                     WHERE user_a_id = %(me)s OR user_b_id = %(me)s
                     GROUP BY peer_id) c
              JOIN messages m ON m.id = c.last_id
              JOIN users u ON u.id = c.peer_id
              LEFT JOIN chat_states cs ON cs.user_id = %(me)s AND cs.peer_id = c.peer_id
             ORDER BY m.created_at DESC, m.id DESC
             LIMIT %(limit)s
            """,
            {"me": user_id, "limit": limit},
        )
        return list(cursor.fetchall() or [])


def set_typing(user_id: int, peer_id: int) -> None:
    """Ghi nhận người dùng đang nhập tin cho một người bạn."""
    user_id = _check_positive_int(user_id, "user_id")
    peer_id = _check_positive_int(peer_id, "peer_id")
    if user_id == peer_id:
        raise ValueError("Không thể tự nhập tin cho chính mình.")
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            """
            INSERT INTO typing_state (user_id, peer_id, typing_at)
            VALUES (%s, %s, NOW())
            ON DUPLICATE KEY UPDATE peer_id = VALUES(peer_id), typing_at = NOW()
            """,
            (user_id, peer_id),
        )
        conn.commit()


def is_typing(peer_id: int, viewer_id: int, seconds: int = 6) -> bool:
    """True nếu ``peer_id`` vừa nhập tin trong ``seconds`` giây gần đây cho ``viewer_id``."""
    peer_id = _check_positive_int(peer_id, "peer_id")
    viewer_id = _check_positive_int(viewer_id, "viewer_id")
    seconds = _check_non_negative_int(seconds, "seconds")
    if seconds <= 0:
        raise ValueError("seconds phải lớn hơn 0.")
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            """
            SELECT 1 FROM typing_state
             WHERE user_id = %s AND peer_id = %s
               AND typing_at > NOW() - INTERVAL %s SECOND
            """,
            (peer_id, viewer_id, seconds),
        )
        return cursor.fetchone() is not None


# --------------------------------------------------------------------------- #
# Thống kê cho dashboard quản trị CSDL
# --------------------------------------------------------------------------- #
def _day_start(value: str | date | datetime) -> datetime:
    """Chuẩn hóa start_date/end_date (str 'YYYY-MM-DD' hoặc date) về 00:00:00."""
    if isinstance(value, datetime):
        return value.replace(hour=0, minute=0, second=0, microsecond=0)
    if isinstance(value, date):
        return datetime.combine(value, time_of_day.min)
    try:
        return datetime.strptime(str(value).strip(), "%Y-%m-%d")
    except ValueError as e:
        raise ValueError(
            f"Ngày không hợp lệ: {value!r}. Định dạng đúng là 'YYYY-MM-DD'."
        ) from e


def fetch_user_names(user_ids: list[int] | set[int] | tuple[int, ...]) -> dict[int, str]:
    """Đọc nhanh ``id -> họ tên`` cho một tập id (một truy vấn IN)."""
    ids = sorted({int(user_id) for user_id in user_ids if int(user_id) > 0})
    if not ids:
        return {}
    placeholders = ", ".join(["%s"] * len(ids))
    with connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(f"SELECT id, full_name FROM users WHERE id IN ({placeholders})", tuple(ids))
        return {int(row[0]): row[1] for row in cursor.fetchall() or []}


def fetch_messages_between(
    start_date: str | date | datetime | None = None,
    end_date: str | date | datetime | None = None,
    with_body: bool = True,
) -> pd.DataFrame:
    """Đọc tin nhắn trong khoảng ngày thành pandas DataFrame (kèm tên người gửi).

    Args:
        start_date: Lọc từ ngày này (YYYY-MM-DD, bao gồm cả ngày). None = không lọc.
        end_date: Lọc đến hết ngày này (YYYY-MM-DD, bao gồm cả ngày). None = không lọc.
        with_body: False thì KHÔNG đọc cột ``body`` (dashboard chỉ cần số liệu tổng hợp,
            nhờ vậy nội dung tin nhắn không bao giờ rời khỏi MySQL vì trang thống kê).

    Returns:
        DataFrame các cột: id, sender_id, user_a_id, user_b_id (và body nếu with_body),
        created_at — sắp xếp mới nhất trước.
    """
    # Không JOIN trong truy vấn này: so sánh trực tiếp trên created_at để dùng
    # index idx_messages_created_at (JOIN sẽ khiến optimizer chọn index khác).
    columns = "id, sender_id, user_a_id, user_b_id, created_at"
    if with_body:
        columns += ", body"
    query = f"SELECT {columns} FROM messages WHERE deleted_at IS NULL"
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

    df = pd.DataFrame(rows, columns=columns)
    if not df.empty:
        df["sender_name"] = df["sender_id"].map(fetch_user_names(df["sender_id"].tolist()))
    return df


def fetch_overview() -> dict[str, Any]:
    """Các chỉ số tổng hợp của toàn hệ thống (1 truy vấn, dùng cho thẻ số liệu)."""
    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(
            """
            SELECT
              (SELECT COUNT(*) FROM users)                                        AS total_users,
              (SELECT COUNT(*) FROM users WHERE is_onboarded = 1)                 AS onboarded_users,
              (SELECT COUNT(*) FROM friend_requests)                              AS total_requests,
              (SELECT COUNT(*) FROM friend_requests WHERE status = 'pending')     AS pending_requests,
              (SELECT COUNT(*) FROM friend_requests WHERE status = 'accepted')    AS accepted_requests,
              (SELECT COUNT(*) FROM messages WHERE deleted_at IS NULL)            AS total_messages,
              (SELECT COUNT(*) FROM messages WHERE deleted_at IS NOT NULL)        AS recalled_messages,
              (SELECT COUNT(DISTINCT sender_id) FROM messages
                WHERE deleted_at IS NULL)                                         AS active_senders,
              (SELECT COUNT(*) FROM messages
                WHERE deleted_at IS NULL
                  AND created_at >= NOW() - INTERVAL 7 DAY)                       AS messages_7d,
              (SELECT COALESCE(ROUND(AVG(c), 1), 0) FROM (
                    SELECT COUNT(*) AS c FROM messages
                     WHERE deleted_at IS NULL
                     GROUP BY user_a_id, user_b_id
               ) AS per_pair)                                                     AS avg_messages_per_pair
            """
        )
        row = cursor.fetchone() or {}
    return dict(row)


def fetch_table_sizes() -> list[dict[str, Any]]:
    """Kích thước từng bảng trong database đang dùng (đọc information_schema)."""
    with connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        # MySQL 8 trả tên cột INFORMATION_SCHEMA bằng CHỮ HOA (TABLE_NAME, DATA_LENGTH...)
        # nên phải đặt alias tường minh để luôn nhận được khoá chữ thường.
        cursor.execute(
            """
            SELECT table_name   AS table_name,
                   table_rows   AS table_rows,
                   data_length  AS data_length,
                   index_length AS index_length
              FROM information_schema.TABLES
             WHERE table_schema = DATABASE()
             ORDER BY table_name
            """
        )
        rows = list(cursor.fetchall() or [])
    for row in rows:
        row["total_kb"] = round((int(row["data_length"] or 0) + int(row["index_length"] or 0)) / 1024, 1)
    return rows
