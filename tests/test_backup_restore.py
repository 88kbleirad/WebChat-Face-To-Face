"""Sao lưu / khôi phục thật: file không rỗng, khôi phục ra DB khác khớp từng dòng, và
từ chối ghi đè khi thiếu xác nhận.

Bộ test này **đỏ** khi chưa có ``scripts/backup.sh`` và ``scripts/restore.sh``.

Cần binary ``mysqldump`` + ``mysql``: có trên PATH, hoặc đặt ``MYSQL_DOCKER=<tên container>``
để chạy client trong container (máy dev chỉ có client trong Docker). Thiếu cả hai thì skip
kèm lý do.
"""

from __future__ import annotations

import hashlib
import os
import re
import secrets
import shutil
import subprocess
from pathlib import Path

import mysql.connector
import pytest

import db
from conftest import REPO_ROOT, TEST_DB, _admin_connection_scope, be_friends, make_user

BACKUP = REPO_ROOT / "scripts" / "backup.sh"
RESTORE = REPO_ROOT / "scripts" / "restore.sh"
TABLES = (
    "users",
    "friend_requests",
    "messages",
    "message_attachments",
    "message_reactions",
    "chat_states",
    "typing_state",
    "user_blocks",
)
IMAGE_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
IMAGE_NAME = "2026/11/abc123abc123abc123abc123abc123ab.png"
SECOND_IMAGE_NAME = "2026/11/zzz123abc123abc123abc123abc123ab.png"
DB_NAME_RE = re.compile(r"^[A-Za-z0-9_]+$")


def _requires_client() -> None:
    """Bỏ qua nếu không có đường chạy client MySQL (PATH hoặc container)."""
    if os.environ.get("MYSQL_DOCKER"):
        if shutil.which("docker") is None:
            pytest.skip("MYSQL_DOCKER đã đặt nhưng không có docker")
        return
    if shutil.which("mysqldump") is None or shutil.which("mysql") is None:
        pytest.skip("không có mysqldump/mysql trên PATH và MYSQL_DOCKER chưa đặt")


def _env(tmp_path: Path, **extra: str) -> dict[str, str]:
    """Env cho scripts: tài khoản admin của môi trường test đóng vai cả ba vai."""
    cfg = db._db_config()
    env = {
        **os.environ,
        "DB_HOST": str(cfg["host"]),
        "DB_PORT": str(cfg["port"]),
        "DB_NAME": TEST_DB,
        "DB_BACKUP_USER": str(cfg["user"]),
        "DB_BACKUP_PASSWORD": str(cfg["password"] or ""),
        "DB_MIGRATION_USER": str(cfg["user"]),
        "DB_MIGRATION_PASSWORD": str(cfg["password"] or ""),
        "BACKUP_DIR": str(tmp_path / "backups"),
        "UPLOAD_DIR": str(tmp_path / "uploads"),
        "BACKUP_KEEP": "3",
        "BACKUP_MIN_FREE_MB": "0",
    }
    env.update(extra)
    return env


def _run(script: Path, env: dict[str, str], *args: str) -> subprocess.CompletedProcess:
    assert script.is_file(), f"thiếu {script.relative_to(REPO_ROOT)} (kế hoạch bước 3)"
    return subprocess.run(
        ["bash", str(script), *args], env=env, capture_output=True, text=True
    )


def _drop_database(name: str) -> None:
    assert DB_NAME_RE.match(name)
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(f"DROP DATABASE IF EXISTS `{name}`")


def _admin_conn() -> mysql.connector.MySQLConnection:
    cfg = db._db_config()
    conn = mysql.connector.connect(
        host=cfg["host"], port=cfg["port"], user=cfg["user"],
        password=cfg["password"], autocommit=True,
    )
    return conn


def _fingerprint(conn, db_name: str, table: str) -> tuple[int, str]:
    """(số dòng, sha256 của toàn bộ dòng sắp theo khoá chính) — so được giữa hai DB."""
    with conn.cursor() as cursor:
        cursor.execute(
            "SELECT COLUMN_NAME FROM information_schema.KEY_COLUMN_USAGE "
            "WHERE TABLE_SCHEMA = %s AND TABLE_NAME = %s AND CONSTRAINT_NAME = 'PRIMARY' "
            "ORDER BY ORDINAL_POSITION",
            (db_name, table),
        )
        key = [row[0] for row in cursor.fetchall()]
        order = ", ".join(f"`{column}`" for column in key) or "1"
        cursor.execute(f"SELECT * FROM `{db_name}`.`{table}` ORDER BY {order}")
        rows = cursor.fetchall()
    return len(rows), hashlib.sha256(repr(rows).encode()).hexdigest()


def _fingerprints(conn, db_name: str) -> dict[str, tuple[int, str]]:
    return {table: _fingerprint(conn, db_name, table) for table in TABLES}


@pytest.fixture()
def sample(tmp_path):
    """Dữ liệu mẫu trong DB test: 2 người bạn, tin chữ, cảm xúc, 1 ảnh trên đĩa."""
    an = make_user("bak.a@example.com", "Nguyễn Văn A")
    binh = make_user("bak.b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    message_id = db.send_message(an["id"], binh["id"], "tin để sao lưu")
    assert db.set_reaction(binh["id"], an["id"], message_id, "👍") is not None

    uploads = tmp_path / "uploads"
    target = uploads / IMAGE_NAME
    target.parent.mkdir(parents=True)
    target.write_bytes(IMAGE_BYTES)
    db.send_image_message(an["id"], binh["id"], IMAGE_NAME, "image/png", len(IMAGE_BYTES))
    return {
        "uploads": uploads,
        "message_id": message_id,
        "sender_id": an["id"],
        "recipient_id": binh["id"],
    }


def test_backup_creates_non_empty_dump_and_uploads_tar(tmp_path, sample):
    """Sao lưu tạo ra bản dump nén đọc được và tarball ảnh chứa đúng tệp."""
    _requires_client()
    env = _env(tmp_path)
    proc = _run(BACKUP, env)
    assert proc.returncode == 0, proc.stdout + proc.stderr

    dumps = sorted((tmp_path / "backups").glob("*.sql.gz"))
    assert len(dumps) == 1, f"phải có đúng 1 bản dump, thấy {dumps}"
    assert dumps[0].stat().st_size > 0
    with dumps[0].open("rb") as handle:
        assert handle.read(2) == b"\x1f\x8b", "dump không phải gzip"
    assert b"CREATE TABLE" in subprocess.run(
        ["gzip", "-dc", str(dumps[0])], capture_output=True
    ).stdout

    tars = sorted((tmp_path / "backups").glob("uploads-*.tar.gz"))
    assert len(tars) == 1, f"phải có đúng 1 tarball ảnh, thấy {tars}"
    listing = subprocess.run(["tar", "tzf", str(tars[0])], capture_output=True, text=True).stdout
    assert IMAGE_NAME in listing, listing
    assert dumps[0].stat().st_size + tars[0].stat().st_size > 0


def test_backup_strictly_rejects_missing_upload(tmp_path, sample):
    """Chế độ nghiêm ngặt không giữ lại bản sao khi database thiếu tệp ảnh."""
    _requires_client()
    sample["uploads"].joinpath(IMAGE_NAME).unlink()
    env = _env(tmp_path, BACKUP_STRICT_ATTACHMENTS="1")
    proc = _run(BACKUP, env)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert not list((tmp_path / "backups").glob("*.sql.gz"))
    assert not list((tmp_path / "backups").glob("uploads-*.tar.gz"))

def test_backup_strictly_checks_every_attachment(tmp_path, sample):
    """Danh sách đối chiếu phải bao gồm cả attachment sau dòng đầu tiên."""
    _requires_client()
    db.send_image_message(
        sample["sender_id"], sample["recipient_id"],
        SECOND_IMAGE_NAME, "image/png", len(IMAGE_BYTES),
    )
    env = _env(tmp_path, BACKUP_STRICT_ATTACHMENTS="1")
    proc = _run(BACKUP, env)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert "thiếu trong tarball: 1" in proc.stdout
    assert not list((tmp_path / "backups").glob("*.sql.gz"))
    assert not list((tmp_path / "backups").glob("uploads-*.tar.gz"))

def test_backup_strictly_rejects_missing_upload_directory(tmp_path, sample):
    """Chế độ nghiêm ngặt không giữ dump khi thư mục ảnh chưa tồn tại."""
    _requires_client()
    shutil.rmtree(sample["uploads"])
    env = _env(tmp_path, BACKUP_STRICT_ATTACHMENTS="1")
    proc = _run(BACKUP, env)
    assert proc.returncode != 0, proc.stdout + proc.stderr
    assert not list((tmp_path / "backups").glob("*.sql.gz"))

def test_backup_warning_mode_keeps_incomplete_pair(tmp_path, sample):
    """Chế độ tương thích cảnh báo mismatch nhưng vẫn ghi cặp backup."""
    _requires_client()
    sample["uploads"].joinpath(IMAGE_NAME).unlink()
    env = _env(tmp_path, BACKUP_STRICT_ATTACHMENTS="0")
    proc = _run(BACKUP, env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "CẢNH BÁO" in proc.stderr
    assert len(list((tmp_path / "backups").glob("*.sql.gz"))) == 1
    assert len(list((tmp_path / "backups").glob("uploads-*.tar.gz"))) == 1


def test_backup_rejects_invalid_strict_mode_value(tmp_path, sample):
    """Giá trị chế độ strict không hợp lệ bị từ chối trước khi tạo backup."""
    _requires_client()
    env = _env(tmp_path, BACKUP_STRICT_ATTACHMENTS="yes")
    proc = _run(BACKUP, env)
    assert proc.returncode == 2
    assert "BACKUP_STRICT_ATTACHMENTS phải là 0 hoặc 1" in proc.stderr
    assert not list((tmp_path / "backups").glob("*.sql.gz"))

def test_restore_into_new_db_matches_counts_and_checksums(tmp_path, sample):
    """Khôi phục ra DB mới: từng bảng khớp số dòng + checksum, và ảnh về đúng chỗ."""
    _requires_client()
    dst = f"webchat_db_restore_check_{secrets.token_hex(4)}"
    assert DB_NAME_RE.match(dst)
    restored_uploads = tmp_path / "restored_uploads"
    # Sao lưu đọc thư mục ảnh gốc (tmp_path/uploads của fixture), khôi phục ghi vào thư mục mới.
    env = _env(tmp_path)
    restore_env = _env(tmp_path, UPLOAD_DIR=str(restored_uploads))
    try:
        assert _run(BACKUP, env).returncode == 0
        dump = next((tmp_path / "backups").glob("*.sql.gz"))
        tarball = next((tmp_path / "backups").glob("uploads-*.tar.gz"))

        restored = _run(
            RESTORE, restore_env,
            "--from", str(dump), "--into", dst, "--uploads", str(tarball),
        )
        assert restored.returncode == 0, restored.stdout + restored.stderr

        conn = _admin_conn()
        try:
            before = _fingerprints(conn, TEST_DB)
            after = _fingerprints(conn, dst)
        finally:
            conn.close()
        assert after == before, f"khác bản gốc:\n{before}\n{after}"
        assert sum(row for row, _ in after.values()) > 0

        restored_image = restored_uploads / IMAGE_NAME
        assert restored_image.read_bytes() == IMAGE_BYTES

        verified = _run(RESTORE, restore_env, "--from", str(dump), "--into", dst,
                        "--yes", "--verify-against", TEST_DB)
        assert verified.returncode == 0, verified.stdout + verified.stderr
        assert "khớp" in verified.stdout
    finally:
        _drop_database(dst)


def test_restore_verify_rejects_missing_restored_attachment(tmp_path, sample):
    """``--verify-against`` phải phát hiện hàng ảnh không còn tệp khôi phục."""
    _requires_client()
    dst = f"webchat_db_restore_check_{secrets.token_hex(4)}"
    restored_uploads = tmp_path / "restored_uploads"
    env = _env(tmp_path)
    restore_env = _env(tmp_path, UPLOAD_DIR=str(restored_uploads))
    try:
        assert _run(BACKUP, env).returncode == 0
        dump = next((tmp_path / "backups").glob("*.sql.gz"))
        tarball = next((tmp_path / "backups").glob("uploads-*.tar.gz"))
        restored = _run(
            RESTORE, restore_env,
            "--from", str(dump), "--into", dst, "--uploads", str(tarball),
        )
        assert restored.returncode == 0, restored.stdout + restored.stderr

        (restored_uploads / IMAGE_NAME).unlink()
        verified = _run(
            RESTORE, restore_env,
            "--from", str(dump), "--into", dst,
            "--yes", "--verify-against", TEST_DB,
        )
        assert verified.returncode != 0, verified.stdout + verified.stderr
        assert "tệp ảnh" in (verified.stdout + verified.stderr)
    finally:
        _drop_database(dst)

def test_restore_verify_rejects_wrong_sized_attachment(tmp_path, sample):
    """Verify phải phát hiện tệp phục hồi lệch kích thước so với metadata DB."""
    _requires_client()
    dst = f"webchat_db_restore_check_{secrets.token_hex(4)}"
    restored_uploads = tmp_path / "restored_uploads"
    env = _env(tmp_path)
    restore_env = _env(tmp_path, UPLOAD_DIR=str(restored_uploads))
    try:
        assert _run(BACKUP, env).returncode == 0
        dump = next((tmp_path / "backups").glob("*.sql.gz"))
        tarball = next((tmp_path / "backups").glob("uploads-*.tar.gz"))
        restored = _run(
            RESTORE, restore_env,
            "--from", str(dump), "--into", dst, "--uploads", str(tarball),
        )
        assert restored.returncode == 0, restored.stdout + restored.stderr

        (restored_uploads / IMAGE_NAME).write_bytes(IMAGE_BYTES + b"corrupt")
        verified = _run(
            RESTORE, restore_env,
            "--from", str(dump), "--into", dst,
            "--yes", "--verify-against", TEST_DB,
        )
        assert verified.returncode != 0, verified.stdout + verified.stderr
        assert "tệp ảnh sai kích thước" in (verified.stdout + verified.stderr)
    finally:
        _drop_database(dst)

def test_restore_verify_rejects_same_size_corruption(tmp_path, sample):
    """Đổi một byte và giữ nguyên độ dài vẫn phải làm SHA-256 thất bại."""
    _requires_client()
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            f"UPDATE `{TEST_DB}`.message_attachments SET sha256 = %s",
            (hashlib.sha256(IMAGE_BYTES).hexdigest(),),
        )
    dst = f"webchat_db_restore_check_{secrets.token_hex(4)}"
    restored_uploads = tmp_path / "restored_uploads"
    env = _env(tmp_path)
    restore_env = _env(tmp_path, UPLOAD_DIR=str(restored_uploads))
    try:
        backup = _run(BACKUP, env)
        assert backup.returncode == 0, backup.stdout + backup.stderr
        dump = next((tmp_path / "backups").glob("*.sql.gz"))
        tarball = next((tmp_path / "backups").glob("uploads-*.tar.gz"))
        restored = _run(RESTORE, restore_env, "--from", str(dump), "--into", dst,
                        "--uploads", str(tarball))
        assert restored.returncode == 0, restored.stdout + restored.stderr
        valid = _run(RESTORE, restore_env, "--from", str(dump), "--into", dst,
                     "--yes", "--verify-against", TEST_DB)
        assert valid.returncode == 0, valid.stdout + valid.stderr
        assert "SHA-256: 1; chỉ kích thước: 0" in valid.stdout
        changed = bytearray(IMAGE_BYTES)
        changed[len(changed) // 2] ^= 1
        target = restored_uploads / IMAGE_NAME
        target.write_bytes(changed)
        assert target.stat().st_size == len(IMAGE_BYTES)
        verified = _run(RESTORE, restore_env, "--from", str(dump), "--into", dst,
                        "--yes", "--verify-against", TEST_DB)
        assert verified.returncode == 1, verified.stdout + verified.stderr
        assert "SHA-256" in verified.stderr
        assert "tệp ảnh sai kích thước" not in verified.stderr
    finally:
        _drop_database(dst)


def test_restore_verify_warns_for_legacy_null_digest(tmp_path, sample):
    """Ảnh cũ thiếu digest vẫn kiểm kích thước và cảnh báo giới hạn."""
    _requires_client()
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(f"UPDATE `{TEST_DB}`.message_attachments SET sha256 = NULL")
    env = _env(tmp_path)
    dst = f"webchat_db_restore_check_{secrets.token_hex(4)}"
    try:
        backup = _run(BACKUP, env)
        assert backup.returncode == 0, backup.stdout + backup.stderr
        dump = next((tmp_path / "backups").glob("*.sql.gz"))
        verified = _run(RESTORE, env, "--from", str(dump), "--into", dst,
                        "--verify-against", TEST_DB)
        assert verified.returncode == 0, verified.stdout + verified.stderr
        assert "digest không có, chỉ kiểm kích thước" in verified.stderr
        assert "chỉ kích thước: 1" in verified.stdout
    finally:
        _drop_database(dst)


def test_restore_verify_warns_for_backup_before_digest_column(tmp_path, sample):
    """Dump trước migration 006 chưa có cột digest vẫn fallback rõ ràng."""
    _requires_client()
    source = f"webchat_db_restore_check_{secrets.token_hex(4)}"
    dst = f"webchat_db_restore_check_{secrets.token_hex(4)}"
    env = _env(tmp_path)
    try:
        backup = _run(BACKUP, env)
        assert backup.returncode == 0, backup.stdout + backup.stderr
        dump = next((tmp_path / "backups").glob("*.sql.gz"))
        copied = _run(RESTORE, env, "--from", str(dump), "--into", source)
        assert copied.returncode == 0, copied.stdout + copied.stderr
        with _admin_connection_scope() as conn, conn.cursor() as cursor:
            cursor.execute(f"ALTER TABLE `{source}`.message_attachments DROP COLUMN sha256")
        old_env = _env(tmp_path, DB_NAME=source, BACKUP_DIR=str(tmp_path / "old_backups"))
        backup = _run(BACKUP, old_env)
        assert backup.returncode == 0, backup.stdout + backup.stderr
        old_dump = next((tmp_path / "old_backups").glob("*.sql.gz"))
        verified = _run(RESTORE, old_env, "--from", str(old_dump), "--into", dst,
                        "--verify-against", source)
        assert verified.returncode == 0, verified.stdout + verified.stderr
        assert "digest không có, chỉ kiểm kích thước" in verified.stderr
        assert "chỉ kích thước: 1" in verified.stdout
    finally:
        _drop_database(dst)
        _drop_database(source)


def test_backup_account_can_run_the_real_backup(tmp_path, sample, db_accounts):
    """Tài khoản sao lưu (chỉ SELECT/SHOW VIEW/TRIGGER + SHOW_ROUTINE) chạy được backup.sh."""
    _requires_client()
    env = _env(
        tmp_path,
        DB_BACKUP_USER=db_accounts["names"]["backup"],
        DB_BACKUP_PASSWORD=db_accounts["passwords"]["backup"],
    )
    proc = _run(BACKUP, env)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    dumps = sorted((tmp_path / "backups").glob("*.sql.gz"))
    assert len(dumps) == 1 and dumps[0].stat().st_size > 0
    body = subprocess.run(["gzip", "-dc", str(dumps[0])], capture_output=True).stdout
    assert b"CREATE TABLE" in body
    assert b"INSERT INTO" in body


def test_restore_refuses_to_overwrite_without_confirmation(tmp_path, sample):
    """Khôi phục đè lên DB đang có dữ liệu mà thiếu cờ xác nhận thì bị từ chối, dữ liệu còn nguyên."""
    _requires_client()
    dst = f"webchat_db_restore_check_{secrets.token_hex(4)}"
    env = _env(tmp_path)
    try:
        assert _run(BACKUP, env).returncode == 0
        dump = next((tmp_path / "backups").glob("*.sql.gz"))
        assert _run(RESTORE, env, "--from", str(dump), "--into", dst).returncode == 0

        conn = _admin_conn()
        try:
            before = _fingerprints(conn, dst)
        finally:
            conn.close()
        assert sum(row for row, _ in before.values()) > 0

        refused = _run(RESTORE, env, "--from", str(dump), "--into", dst)
        assert refused.returncode != 0, "khôi phục đè lên DB có dữ liệu phải bị từ chối"
        assert "xác nhận" in (refused.stdout + refused.stderr).lower()

        conn = _admin_conn()
        try:
            assert _fingerprints(conn, dst) == before, "dữ liệu đích bị đổi dù thiếu xác nhận"
        finally:
            conn.close()
    finally:
        _drop_database(dst)


def test_restore_never_touches_production_db_without_flag(tmp_path, sample):
    """``--into <PRODUCTION_DB>`` bị từ chối khi thiếu ``--yes-production``; không tạo DB đích.

    Test dùng tên production **riêng** (đổi qua ``PRODUCTION_DB``) nên không đọc/ghi
    ``webchat_db`` và đạt cả khi database thật có mặt hay không.
    """
    _requires_client()
    production = f"webchat_restore_check_{secrets.token_hex(4)}"
    env = _env(tmp_path, PRODUCTION_DB=production)
    try:
        assert _run(BACKUP, env).returncode == 0
        dump = next((tmp_path / "backups").glob("*.sql.gz"))

        refused = _run(RESTORE, env, "--from", str(dump), "--into", production)
        assert refused.returncode == 3, refused.stdout + refused.stderr
        assert "production" in (refused.stdout + refused.stderr).lower()

        with _admin_connection_scope() as conn, conn.cursor() as cursor:
            cursor.execute(
                "SELECT SCHEMA_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = %s",
                (production,),
            )
            assert cursor.fetchall() == [], "không được tạo DB production đích"
    finally:
        _drop_database(production)
