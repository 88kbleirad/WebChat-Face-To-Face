"""Fixtures dùng chung cho bộ test database ai-chat-monitor.

- Luôn chạy trên database riêng ai_chat_personal_test (từ biến môi
  trường DB_NAME, không hard-code). CẤM tuyệt đối chạy trên
  ai_chat_personal thật.
- Database test được xóa và tạo lại từ schema.sql một lần cho cả phiên,
  và bị TRUNCATE trước mỗi test để cách ly.
"""
import os
import sys
from contextlib import contextmanager
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Mặc định dùng database test riêng; có thể ghi đè qua env DB_NAME
os.environ.setdefault("DB_NAME", "ai_chat_personal_test")
TEST_DB = os.environ["DB_NAME"]

if TEST_DB == "ai_chat_personal":
    raise RuntimeError(
        "CẤM: không được chạy test trên database thật ai_chat_personal. "
        "Dùng DB_NAME=ai_chat_personal_test"
    )

import mysql.connector
import pytest

from db import _db_config


def _admin_connect():
    """Kết nối MySQL không chọn database (để tạo/xóa DB test).

    BẮT BUỘC bật autocommit: nếu không, các lệnh SELECT của test
    giữ transaction mở → khóa metadata (MDL) → TRUNCATE ở fixture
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
    content = content.replace("ai_chat_personal", db_name)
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
    """Xóa và tạo lại database test từ schema.sql một lần cho cả phiên."""
    with _admin_connection_scope() as conn:
        cursor = conn.cursor()
        cursor.execute(f"DROP DATABASE IF EXISTS `{TEST_DB}`")
        cursor.close()
        apply_schema(conn, TEST_DB)
    yield


@pytest.fixture(autouse=True)
def clean_tables(prepare_test_database):
    """TRUNCATE cả hai bảng trước mỗi test để cách ly dữ liệu."""
    with _admin_connection_scope() as conn:
        cursor = conn.cursor()
        cursor.execute(f"TRUNCATE TABLE `{TEST_DB}`.conversations")
        cursor.execute(f"TRUNCATE TABLE `{TEST_DB}`.api_logs")
        conn.commit()
        cursor.close()
    yield
