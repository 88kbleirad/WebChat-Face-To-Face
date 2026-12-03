"""Test lỗi kết nối: DatabaseConnectionError tiếng Việt, không lộ mật khẩu.

Lưu ý: nếu máy chủ MySQL đang chạy với ``--skip-grant-tables`` (môi trường test
tạm) thì mọi mật khẩu đều được chấp nhận — test kiểm tra sai mật khẩu sẽ tự bỏ qua.
"""

import logging

from conftest import TEST_DB, server_skips_grants

import pytest

import db


def test_wrong_port_raises_database_connection_error(monkeypatch, caplog):
    monkeypatch.setenv("DB_PORT", "3999")
    with caplog.at_level(logging.WARNING, logger="webchat.db"):
        with pytest.raises(db.DatabaseConnectionError) as excinfo:
            db.get_connection()
    msg = str(excinfo.value)
    assert "bật MySQL" in msg
    assert "XAMPP" in msg
    assert "DB_HOST/DB_PORT" in msg
    assert "3999" not in msg  # KHÔNG lộ host/port cho người dùng
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "3999" in logged  # chi tiết nằm ở log server


def test_wrong_password_raises_friendly_error(monkeypatch):
    if server_skips_grants():
        pytest.skip("MySQL đang chạy với --skip-grant-tables: không kiểm tra được mật khẩu")
    monkeypatch.setenv("DB_PASSWORD", "sai-mat-khau-123")
    with pytest.raises(db.DatabaseConnectionError) as excinfo:
        db.get_connection()
    msg = str(excinfo.value)
    assert "mật khẩu" in msg
    assert "sai-mat-khau-123" not in msg  # KHÔNG lộ password


def test_nonexistent_database_raises_friendly_error(monkeypatch, caplog):
    monkeypatch.setenv("DB_NAME", "db_khong_ton_tai_xyz")
    with caplog.at_level(logging.WARNING, logger="webchat.db"):
        with pytest.raises(db.DatabaseConnectionError) as excinfo:
            db.get_connection()
    msg = str(excinfo.value)
    assert "Không tìm thấy database" in msg
    assert "db_khong_ton_tai_xyz" not in msg  # tên DB là chi tiết hạ tầng
    assert "schema.sql" in msg
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "db_khong_ton_tai_xyz" in logged


def test_connection_error_message_never_contains_password_secrets(monkeypatch):
    """Kiểm tra mọi lỗi kết nối không lộ password/driver secrets."""
    monkeypatch.setenv("DB_PORT", "3999")
    with pytest.raises(Exception) as excinfo:
        db.get_connection()
    # lần theo toàn bộ chuỗi lỗi + nguyên nhân gốc
    parts = [str(excinfo.value)]
    error = excinfo.value
    while getattr(error, "__cause__", None) is not None:
        error = error.__cause__
        parts.append(str(error))
    joined = "\n".join(parts).lower()
    assert "password" not in joined
    assert "sai-mat-khau" not in joined


def test_invalid_port_configuration_raises_value_error(monkeypatch):
    monkeypatch.setenv("DB_PORT", "khong-phai-so")
    with pytest.raises(ValueError, match="DB_PORT không hợp lệ"):
        db.get_connection()


def test_environment_defaults_point_to_local_webchat_database(monkeypatch):
    for key in ("DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME"):
        monkeypatch.delenv(key, raising=False)
    config = db._db_config()
    assert config["host"] == "localhost"
    assert config["port"] == 3306
    assert config["database"] == "webchat_db"
    assert config["database"] != TEST_DB  # tên DB test luôn khác DB thật


def test_default_user_is_the_low_privilege_app_account(monkeypatch):
    """Thiếu hết ``DB_*``: mặc định là tài khoản ít quyền ``webchat_app``, không phải ``root``."""
    for key in ("DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME"):
        monkeypatch.delenv(key, raising=False)
    config = db._db_config()
    assert config["user"] == "webchat_app"
    assert config["user"] != "root"


def test_missing_environment_warns_which_keys_fell_back(monkeypatch, caplog):
    """Thiếu biến môi trường: ghi cảnh báo nêu **tên từng biến** và tài khoản đang dùng."""
    for key in ("DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(db, "_defaults_warned", False)
    with caplog.at_level(logging.WARNING, logger="webchat.db"):
        db._db_config()
    joined = "\n".join(record.getMessage() for record in caplog.records)
    for key in ("DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD", "DB_NAME"):
        assert key in joined
    assert "webchat_app" in joined
    assert "root" not in joined  # không gợi ý chạy bằng root


def test_complete_environment_logs_no_warning(monkeypatch, caplog):
    """Đủ 5 biến: không cảnh báo, và cấu hình dùng đúng giá trị trong môi trường."""
    monkeypatch.setenv("DB_HOST", "127.0.0.1")
    monkeypatch.setenv("DB_PORT", "3307")
    monkeypatch.setenv("DB_USER", "webchat_app")
    monkeypatch.setenv("DB_PASSWORD", "mat-khau-that")
    monkeypatch.setenv("DB_NAME", "webchat_db")
    monkeypatch.setattr(db, "_defaults_warned", False)
    with caplog.at_level(logging.WARNING, logger="webchat.db"):
        config = db._db_config()
    assert config == {
        "host": "127.0.0.1",
        "port": 3307,
        "user": "webchat_app",
        "password": "mat-khau-that",
        "database": "webchat_db",
    }
    assert caplog.records == []


def test_user_facing_message_never_leaks_connection_details(caplog):
    """Thông báo cho người dùng không chứa user/host/port/tên DB; chi tiết chỉ vào log."""
    config = {"host": "db-noi-bo.bi-mat", "port": 3307, "user": "nguoi-dung-bi-mat",
              "password": "khong-bao-gio-lo", "database": "db-bi-mat"}

    class LoiGia:
        errno = 1045

    msg = db._friendly_message(LoiGia(), config)
    for secret in ("nguoi-dung-bi-mat", "db-noi-bo.bi-mat", "3307", "db-bi-mat",
                   "khong-bao-gio-lo"):
        assert secret not in msg, f"lộ {secret!r} trong thông báo cho người dùng"

    LoiGia.errno = 1049
    msg = db._friendly_message(LoiGia(), config)
    assert "db-bi-mat" not in msg

    with caplog.at_level(logging.WARNING, logger="webchat.db"):
        db._log_connection_error(LoiGia(), config)
    logged = "\n".join(record.getMessage() for record in caplog.records)
    for detail in ("nguoi-dung-bi-mat", "db-noi-bo.bi-mat", "3307", "db-bi-mat"):
        assert detail in logged, f"thiếu {detail!r} trong log server"
    assert "khong-bao-gio-lo" not in logged  # mật khẩu không bao giờ được log


def test_503_page_and_api_do_not_leak_connection_details(monkeypatch, caplog):
    """Trang 503 và JSON 503 (đã đăng nhập) chỉ nêu gợi ý; chi tiết ở log server."""
    import app as webapp
    from flask import Flask
    from flask.sessions import SecureCookieSessionInterface

    monkeypatch.setenv("DB_PORT", "3999")
    monkeypatch.setenv("DB_USER", "nguoi-dung-bi-mat")
    monkeypatch.setenv("DB_NAME", "db-bi-mat")
    monkeypatch.setenv("DB_PASSWORD", "mat-khau-bi-mat")

    webapp.app.config["TESTING"] = True
    ky_tam = Flask("ky-tam")
    ky_tam.secret_key = webapp.app.secret_key
    cookie = SecureCookieSessionInterface().get_signing_serializer(ky_tam).dumps(
        {"user_id": 1, "sv": 0}
    )
    client = webapp.app.test_client()
    client.set_cookie("session", cookie, domain="localhost")

    with caplog.at_level(logging.WARNING, logger="webchat.db"):
        page = client.get("/")
        api = client.get("/api/messages/1")

    assert page.status_code == 503, page.status_code
    assert api.status_code == 503, api.status_code
    body = page.get_data(as_text=True) + api.get_data(as_text=True)
    for secret in ("3999", "nguoi-dung-bi-mat", "db-bi-mat", "mat-khau-bi-mat"):
        assert secret not in body, f"lộ {secret!r} ra phản hồi cho người dùng"
    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "3999" in logged and "nguoi-dung-bi-mat" in logged
    assert "mat-khau-bi-mat" not in logged
