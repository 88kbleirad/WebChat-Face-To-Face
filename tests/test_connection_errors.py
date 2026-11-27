"""Test lỗi kết nối: DatabaseConnectionError tiếng Việt, không lộ mật khẩu."""
import os

import pytest
from conftest import TEST_DB

import db


def test_wrong_port_raises_database_connection_error():
    os.environ["DB_PORT"] = "3999"
    try:
        with pytest.raises(db.DatabaseConnectionError) as excinfo:
            db.get_connection()
        msg = str(excinfo.value)
        assert "bật MySQL" in msg
        assert "XAMPP" in msg
        assert "3999" in msg  # hiển thị cổng đang thử
    finally:
        os.environ["DB_PORT"] = "3306"


def test_wrong_password_raises_friendly_error():
    os.environ["DB_PASSWORD"] = "sai-mat-khau-123"
    try:
        with pytest.raises(db.DatabaseConnectionError) as excinfo:
            db.get_connection()
        msg = str(excinfo.value)
        assert "mật khẩu" in msg
        assert "sai-mat-khau-123" not in msg  # KHÔNG lộ password
    finally:
        os.environ["DB_PASSWORD"] = ""


def test_nonexistent_database_raises_friendly_error():
    os.environ["DB_NAME"] = "db_khong_ton_tai_xyz"
    try:
        with pytest.raises(db.DatabaseConnectionError) as excinfo:
            db.get_connection()
        msg = str(excinfo.value)
        assert "Không tìm thấy database" in msg
        assert "db_khong_ton_tai_xyz" in msg
        assert "schema.sql" in msg
    finally:
        os.environ["DB_NAME"] = TEST_DB


def test_connection_error_message_never_contains_password_secrets():
    """Kiểm tra mọi lỗi kết nối không lộ password/driver secrets."""
    os.environ["DB_PORT"] = "3999"
    try:
        with pytest.raises(Exception) as excinfo:
            db.get_connection()
        # lần theo toàn bộ chuỗi lỗi + nguyên nhân gốc
        parts = [str(excinfo.value)]
        e = excinfo.value
        while getattr(e, "__cause__", None) is not None:
            e = e.__cause__
            parts.append(str(e))
        joined = "\n".join(parts).lower()
        assert "password" not in joined
        assert "sai-mat-khau" not in joined
    finally:
        os.environ["DB_PORT"] = "3306"
