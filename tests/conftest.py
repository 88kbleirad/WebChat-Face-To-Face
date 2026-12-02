"""Fixtures dùng chung cho bộ test database của WebChat.

- Luôn chạy trên database riêng ``webchat_db_test`` (từ biến môi trường
  ``DB_NAME``, không hard-code). CẤM tuyệt đối chạy trên ``webchat_db`` thật.
- Database test được xoá và tạo lại từ ``schema.sql`` một lần cho cả phiên,
  và bị TRUNCATE trước mỗi test để cách ly.
"""
import os
import secrets
import shutil
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Mặc định dùng database test riêng; có thể ghi đè qua env DB_NAME
os.environ.setdefault("DB_NAME", "webchat_db_test")
os.environ.setdefault("FLASK_SECRET_KEY", "khoa-bi-mat-cho-test")
# Bộ test cần TÀI KHOẢN ADMIN của database test (tạo/xoá database, TRUNCATE). Mặc định của
# app giờ là tài khoản ít quyền `webchat_app` (db.DB_CONFIG_DEFAULTS) nên phải đặt rõ ở đây,
# nếu không `pytest` trần sẽ kết nối bằng tài khoản không đủ quyền. CI cũng đặt root.
os.environ.setdefault("DB_USER", "root")
os.environ.setdefault("DB_PASSWORD", "")
TEST_DB = os.environ["DB_NAME"]

if TEST_DB == "webchat_db":
    raise RuntimeError(
        "CẤM: không được chạy test trên database thật webchat_db. "
        "Dùng DB_NAME=webchat_db_test"
    )

import mysql.connector  # noqa: E402
import pytest  # noqa: E402

from db import _db_config  # noqa: E402
from werkzeug.security import generate_password_hash  # noqa: E402

import db  # noqa: E402

TABLES = (
    "message_attachments",
    "user_blocks",
    "message_reactions",
    "messages",
    "chat_states",
    "typing_state",
    "friend_requests",
    "users",
)


def _admin_connect():
    """Kết nối MySQL không chọn database (để tạo/xoá DB test).

    BẮT BUỘC bật autocommit: nếu không, các lệnh SELECT của test
    giữ transaction mở → khoá metadata (MDL) → TRUNCATE ở fixture
    sau đó bị treo vô hạn chờ lock.
    """
    cfg = _db_config()
    cfg.pop("database", None)
    cfg.setdefault("autocommit", True)
    conn = mysql.connector.connect(**cfg)
    conn.autocommit = True
    return conn


def _schema_statements(db_name: str) -> list[str]:
    """Đọc schema.sql, thay tên database, trả về danh sách câu lệnh."""
    content = (REPO_ROOT / "schema.sql").read_text(encoding="utf-8")
    content = content.replace("webchat_db", db_name)
    return [s.strip() for s in content.split(";") if s.strip()]


def apply_schema(conn, db_name: str) -> None:
    """Chạy toàn bộ schema.sql (đã thay tên DB) trên connection cho trước."""
    cursor = conn.cursor()
    for stmt in _schema_statements(db_name):
        cursor.execute(stmt)
    conn.commit()
    cursor.close()


@contextmanager
def _admin_connection_scope():
    """Mở connection admin autocommit, đóng khi thoát."""
    conn = _admin_connect()
    try:
        yield conn
    finally:
        conn.close()


@pytest.fixture(scope="session", autouse=True)
def prepare_test_database():
    """Xoá và tạo lại database test từ schema.sql một lần cho cả phiên."""
    with _admin_connection_scope() as conn:
        cursor = conn.cursor()
        cursor.execute(f"DROP DATABASE IF EXISTS `{TEST_DB}`")
        cursor.close()
        apply_schema(conn, TEST_DB)
    yield


@pytest.fixture(autouse=True)
def clean_tables(prepare_test_database):
    """Xoá sạch dữ liệu của mọi bảng trước mỗi test để cách ly."""
    with _admin_connection_scope() as conn:
        cursor = conn.cursor()
        cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
        for table in TABLES:
            cursor.execute(f"TRUNCATE TABLE `{TEST_DB}`.{table}")
        cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
        conn.commit()
        cursor.close()
    yield


@pytest.fixture(autouse=True)
def clean_runtime_state():
    """Cách ly trạng thái nằm trong RAM: bộ đếm rate limit và danh sách ``ADMIN_EMAILS``."""
    from ratelimit import LIMITER

    LIMITER.reset()
    previous = os.environ.get("ADMIN_EMAILS")
    os.environ["ADMIN_EMAILS"] = ""
    yield
    LIMITER.reset()
    if previous is None:
        os.environ.pop("ADMIN_EMAILS", None)
    else:
        os.environ["ADMIN_EMAILS"] = previous


# --------------------------------------------------------------------------- #
# Hàm hỗ trợ dùng trong test
# --------------------------------------------------------------------------- #
def count_rows(table: str) -> int:
    """Số dòng hiện có của một bảng trong database test."""
    assert table in TABLES, f"bảng không hợp lệ: {table}"
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) FROM `{TEST_DB}`.{table}")
        row = cursor.fetchone()
        return int(row[0]) if row else 0


def mysql_client_available() -> bool:
    """True nếu máy có client MySQL dùng được: trên PATH, hoặc trong container qua MYSQL_DOCKER.

    Các script của repo (``create_db_users.sh``, ``backup.sh``/``restore.sh``) cần client này;
    thiếu nó thì test phải **skip** kèm lý do, không được đỏ giả (xem ``tests/test_db_users.py``).
    """
    if os.environ.get("MYSQL_DOCKER"):
        return shutil.which("docker") is not None
    return shutil.which("mysql") is not None


def server_skips_grants() -> bool:
    """True nếu máy chủ MySQL đang chạy với ``--skip-grant-tables``."""
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute("SHOW VARIABLES LIKE 'skip_grant_tables'")
        row = cursor.fetchone()
    return bool(row) and str(row[1]).upper() in ("ON", "1")


def make_user(
    email: str,
    full_name: str = "Người dùng",
    password: str = "matkhau123",
    native_language: str = "Vietnamese",
    learning_language: str = "English",
    **profile: object,
) -> dict:
    """Tạo người dùng đã khai báo hồ sơ (mật khẩu thật, đăng nhập được).

    Returns:
        dict hồ sơ người dùng (có ``id``, ``is_onboarded`` = 1).
    """
    user_id = db.create_user(email, generate_password_hash(password), full_name)
    db.save_onboarding(
        user_id,
        full_name=full_name,
        native_language=native_language,
        learning_language=learning_language,
        bio=profile.get("bio"),
        location=profile.get("location"),
        profile_pic=profile.get("profile_pic"),
    )
    user = db.get_user(user_id)
    assert user is not None
    return user


def be_friends(sender_id: int, recipient_id: int) -> int:
    """Gửi lời mời rồi chấp nhận; trả về id lời mời."""
    request_id = db.send_friend_request(sender_id, recipient_id)
    assert db.accept_friend_request(recipient_id, request_id)
    return request_id


def make_admin(user_id: int) -> None:
    """Cho một người dùng vào nhóm quản trị: ``role = 'admin'`` + email trong ``ADMIN_EMAILS``.

    Dashboard giờ chỉ xét ``ADMIN_EMAILS`` (không còn dựa vào ``role``), nên helper phải
    làm cả hai việc để test cũ giữ nguyên ý nghĩa "người này là admin".
    """
    email = db.get_user_email(user_id)
    assert email, f"không tìm thấy người dùng id={user_id}"
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(f"UPDATE `{TEST_DB}`.users SET role = 'admin' WHERE id = %s", (user_id,))
        conn.commit()

    registered = {
        item.strip().lower()
        for item in os.environ.get("ADMIN_EMAILS", "").split(",")
        if item.strip()
    }
    registered.add(email.strip().lower())
    os.environ["ADMIN_EMAILS"] = ",".join(sorted(registered))


# --------------------------------------------------------------------------- #
# Tài khoản MySQL ít quyền (scripts/create_db_users.sh)
# --------------------------------------------------------------------------- #
CREATE_DB_USERS_SCRIPT = REPO_ROOT / "scripts" / "create_db_users.sh"


def admin_can_create_users() -> bool:
    """Máy chủ có cho tài khoản admin tạo user không (CI: có; vài máy dev: không)."""
    name = f"webchat_probe_{secrets.token_hex(4)}"
    try:
        with _admin_connection_scope() as conn, conn.cursor() as cursor:
            cursor.execute(f"CREATE USER '{name}'@'%' IDENTIFIED BY 'probe-only'")
            cursor.execute(f"DROP USER '{name}'@'%'")
        return True
    except mysql.connector.Error:
        return False


@pytest.fixture()
def db_accounts():
    """Ba tài khoản ít quyền tên ngẫu nhiên, tạo bằng chính script của repo; xoá sau test."""
    if not CREATE_DB_USERS_SCRIPT.is_file():
        pytest.fail(f"thiếu {CREATE_DB_USERS_SCRIPT.relative_to(REPO_ROOT)} (kế hoạch bước 3)")
    if not mysql_client_available():
        pytest.skip(
            "không có 'mysql' trên PATH và MYSQL_DOCKER chưa đặt — scripts/create_db_users.sh "
            "cần client MySQL (máy chỉ có client trong Docker thì đặt MYSQL_DOCKER=<container>)"
        )
    if not admin_can_create_users():
        pytest.skip("tài khoản admin của máy này không tạo được user (thiếu CREATE USER)")

    suffix = secrets.token_hex(4)
    names = {
        "app": f"wct_app_{suffix}",
        "migration": f"wct_mig_{suffix}",
        "backup": f"wct_bak_{suffix}",
    }
    passwords = {key: secrets.token_hex(16) for key in names}
    env = {
        **os.environ,
        "DB_ADMIN_USER": os.environ.get("DB_USER", "root"),
        "DB_ADMIN_PASSWORD": os.environ.get("DB_PASSWORD", ""),
        "DB_NAME": TEST_DB,
        "DB_APP_USER": names["app"],
        "DB_APP_PASSWORD": passwords["app"],
        "DB_MIGRATION_USER": names["migration"],
        "DB_MIGRATION_PASSWORD": passwords["migration"],
        "DB_BACKUP_USER": names["backup"],
        "DB_BACKUP_PASSWORD": passwords["backup"],
    }
    try:
        proc = subprocess.run(
            ["bash", str(CREATE_DB_USERS_SCRIPT)], env=env, capture_output=True, text=True
        )
        assert proc.returncode == 0, f"script tạo tài khoản lỗi:\n{proc.stdout}\n{proc.stderr}"
        for secret in passwords.values():  # mật khẩu không được lộ ra output
            assert secret not in proc.stdout + proc.stderr

        yield {"names": names, "passwords": passwords}
    finally:
        # Chạy cả khi script lỗi hoặc assert ngay trên đây ném: ba tài khoản có thể đã được
        # tạo nửa chừng, không dọn thì chúng nằm lại trong MySQL (DROP ... IF EXISTS vô hại
        # nếu chưa tạo được tài khoản nào).
        with _admin_connection_scope() as conn, conn.cursor() as cursor:
            for name in names.values():
                cursor.execute(f"DROP USER IF EXISTS '{name}'@'%'")
