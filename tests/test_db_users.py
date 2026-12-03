"""Tài khoản MySQL ít quyền: app chạy được đủ luồng chính, nhưng không đổi được cấu trúc.

Bộ test này **đỏ** khi chưa có ``scripts/create_db_users.sh``: nó không tự tạo tài khoản mà
gọi đúng script của repo (fixture ``db_accounts`` trong ``conftest.py``), nên vừa canh quyền
vừa canh script.

Ba tài khoản theo kế hoạch (xem ``docs/database-admin.md``):
- ``..._app`` — chỉ SELECT/INSERT/UPDATE/DELETE (tài khoản app dùng);
- ``..._migration`` — thêm ALTER/CREATE/DROP/INDEX/REFERENCES;
- ``..._backup`` — chỉ đọc, đủ cho ``mysqldump --single-transaction --routines``.

Máy chạy test thiếu client MySQL (không có `mysql` trên PATH và chưa đặt `MYSQL_DOCKER`), hoặc
tài khoản admin không tạo được user (thiếu CREATE USER), thì test **tự skip** kèm lý do — không
đỏ giả. Trên CI (có client) test chạy thật.
"""

from __future__ import annotations

import io
import secrets

import mysql.connector
import pytest

import app as webapp
import db
from conftest import TEST_DB, _admin_connection_scope, count_rows
from test_webapp import _csrf, _json, _onboard, _post, _post_json, _signup

# Lệnh bị từ chối vì thiếu quyền: 1045 (MySQL trả "Access denied" khi thử cấp quyền toàn
# cục), 1044 (không có quyền trên DB), 1142 (không có quyền chạy lệnh), 1227 (thiếu GRANT
# OPTION / không phải admin), 1370 (thiếu EXECUTE).
DENIED_ERRNOS = {1045, 1044, 1142, 1227, 1370}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def _random_suffix() -> str:
    return secrets.token_hex(4)


def _connect_as(account: dict, name: str) -> mysql.connector.MySQLConnection:
    """Kết nối thẳng tới database test bằng một trong ba tài khoản vừa tạo."""
    cfg = db._db_config()
    return mysql.connector.connect(
        host=cfg["host"],
        port=cfg["port"],
        user=account["names"][name],
        password=account["passwords"][name],
        database=TEST_DB,
        autocommit=True,
    )


def _use_app_account(monkeypatch, account: dict) -> None:
    """Chuyển app sang tài khoản ít quyền: đổi env rồi bỏ pool cũ của tài khoản admin."""
    monkeypatch.setenv("DB_USER", account["names"]["app"])
    monkeypatch.setenv("DB_PASSWORD", account["passwords"]["app"])
    with db._pools_lock:
        db._pools.clear()


def _create_users_over_http(client, email: str, full_name: str) -> int:
    """Đăng ký + onboarding qua HTTP (INSERT/UPDATE) rồi trả về id người dùng.

    ``/signup`` tự đặt phiên (đăng nhập luôn) nên không gọi ``/login`` nữa.
    """
    assert _signup(client, email, full_name).status_code == 302
    assert _onboard(client, full_name=full_name).status_code == 302
    user = db.get_user_by_email(email)
    assert user is not None, f"không tạo được {email} bằng tài khoản ít quyền"
    return int(user["id"])


def test_app_account_runs_main_flows(db_accounts, monkeypatch, tmp_path):
    """Đăng ký/kết bạn/chat/ghim/cảm xúc/ảnh/chặn đều chạy bằng tài khoản chỉ có DML."""
    _use_app_account(monkeypatch, db_accounts)
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    webapp.app.config["TESTING"] = True
    client_a = webapp.app.test_client()
    client_b = webapp.app.test_client()

    an_id = _create_users_over_http(client_a, "limited.a@example.com", "Nguyễn Văn A")
    binh_id = _create_users_over_http(client_b, "limited.b@example.com", "Trần Thị B")

    assert _post(client_a, f"/friend-request/{binh_id}", {}, token_path="/").status_code == 302
    request = db.get_friend_request_between(an_id, binh_id)
    assert request is not None
    assert _post(
        client_b, f"/friend-request/{request['id']}/accept", {}, token_path="/"
    ).status_code == 302

    sent = _post_json(
        client_a, f"/api/messages/{binh_id}", {"body": "xin chào B"}, f"/chat/{binh_id}"
    )
    assert sent.status_code == 201, sent.get_data(as_text=True)
    message_id = int(sent.get_json()["message"]["id"])

    pinned = _json(
        client_a, "POST", f"/api/messages/{binh_id}/{message_id}/pin",
        {"pinned": True}, token_path=f"/chat/{binh_id}",
    )
    assert pinned.status_code == 200, pinned.get_data(as_text=True)
    reacted = _json(
        client_a, "PUT", f"/api/messages/{binh_id}/{message_id}/reaction",
        {"emoji": "👍"}, token_path=f"/chat/{binh_id}",
    )
    assert reacted.status_code == 200, reacted.get_data(as_text=True)

    uploaded = client_a.post(
        f"/api/messages/{binh_id}/image",
        data={"image": (io.BytesIO(PNG), "anh.png")},
        headers={"X-CSRF-Token": _csrf(client_a, f"/chat/{binh_id}")},
        content_type="multipart/form-data",
    )
    assert uploaded.status_code == 201, uploaded.get_data(as_text=True)
    attachment_id = uploaded.get_json()["message"]["attachment"]["id"]
    assert client_b.get(f"/media/{attachment_id}").status_code == 200

    assert _post(client_a, f"/users/{binh_id}/block", {}, token_path="/").status_code == 302
    assert count_rows("user_blocks") == 1
    assert count_rows("messages") == 2  # tin chữ + tin ảnh


def test_app_account_cannot_change_structure_or_grants(db_accounts):
    """Tài khoản app không DROP/ALTER/CREATE/TRUNCATE/GRANT được — dù đọc/ghi thì được."""
    conn = _connect_as(db_accounts, "app")
    try:
        with conn.cursor() as cursor:
            denied = (
                "DROP TABLE messages",
                "TRUNCATE TABLE messages",
                "ALTER TABLE users ADD COLUMN probe_col INT",
                f"CREATE TABLE probe_{_random_suffix()} (id INT)",
                "CREATE INDEX probe_idx ON messages (id)",
                "GRANT SELECT ON *.* TO 'someone'@'%'",
                "USE mysql",
            )
            for statement in denied:
                with pytest.raises(mysql.connector.Error) as excinfo:
                    cursor.execute(statement)
                assert excinfo.value.errno in DENIED_ERRNOS, (statement, excinfo.value)

            cursor.execute("SELECT COUNT(*) FROM users")
            cursor.fetchone()
            cursor.execute("UPDATE users SET role = role WHERE 1 = 0")
            cursor.execute("DELETE FROM message_reactions WHERE 1 = 0")
    finally:
        conn.close()


def test_migration_account_has_ddl_but_no_grant_option(db_accounts):
    """Tài khoản migration chạy được DDL (schema/migrations) nhưng không cấp quyền cho ai."""
    conn = _connect_as(db_accounts, "migration")
    table = f"probe_{_random_suffix()}"
    try:
        with conn.cursor() as cursor:
            cursor.execute(f"CREATE TABLE `{table}` (id INT)")
            cursor.execute(f"ALTER TABLE `{table}` ADD COLUMN note VARCHAR(20)")
            cursor.execute(f"CREATE INDEX idx_{table} ON `{table}` (note)")
            cursor.execute(f"DROP TABLE `{table}`")
            with pytest.raises(mysql.connector.Error) as excinfo:
                cursor.execute("GRANT SELECT ON *.* TO 'someone'@'%'")
            assert excinfo.value.errno in DENIED_ERRNOS
    finally:
        conn.close()


def test_backup_account_reads_but_cannot_write(db_accounts):
    """Tài khoản sao lưu chỉ đọc: mysqldump cần SELECT, nhưng không sửa được dữ liệu."""
    conn = _connect_as(db_accounts, "backup")
    try:
        with conn.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) FROM messages")
            cursor.fetchone()
            for statement in (
                "INSERT INTO friend_requests (sender_id, recipient_id) VALUES (1, 2)",
                "UPDATE users SET role = 'admin' WHERE 1 = 0",
                "DELETE FROM messages WHERE 1 = 0",
                "DROP TABLE messages",
            ):
                with pytest.raises(mysql.connector.Error) as excinfo:
                    cursor.execute(statement)
                assert excinfo.value.errno in DENIED_ERRNOS, (statement, excinfo.value)
    finally:
        conn.close()
