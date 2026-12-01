"""Migration 006 phải giữ ảnh cũ và khớp schema mới trong database tạm riêng."""

import secrets

from conftest import REPO_ROOT, TEST_DB, _admin_connection_scope, apply_schema


MIGRATIONS = REPO_ROOT / "migrations"


def _run_migration(cursor, filename):
    content = "\n".join(
        line
        for line in (MIGRATIONS / filename).read_text(encoding="utf-8").splitlines()
        if not line.strip().startswith("--")
    )
    for statement in content.split(";"):
        if statement.strip():
            cursor.execute(statement)


def _attachment_columns(cursor, database):
    cursor.execute(
        "SELECT column_name, column_type, character_set_name, collation_name,"
        " is_nullable, column_default, ordinal_position"
        " FROM information_schema.COLUMNS"
        " WHERE table_schema = %s AND table_name = 'message_attachments'"
        " ORDER BY ordinal_position",
        (database,),
    )
    return cursor.fetchall()


def test_migration_006_preserves_legacy_rows_and_existing_digest():
    """Nâng schema 004+005 hai lần giữ NULL, rồi chạy lại không ghi đè digest đã có."""
    scratch_db = "wct_image_digest_mig_" + secrets.token_hex(6)
    with _admin_connection_scope() as conn:
        try:
            apply_schema(conn, scratch_db)
            with conn.cursor() as cursor:
                # Dùng users/messages từ schema hiện tại, nhưng tạo bảng ảnh thật sự
                # theo 004+005 để kiểm tra nhánh thêm cột, không chỉ nhánh bỏ qua.
                cursor.execute("DROP TABLE message_attachments")
                _run_migration(cursor, "004_message_attachments.sql")
                _run_migration(cursor, "005_message_attachment_dimensions.sql")
                before_columns = _attachment_columns(cursor, scratch_db)
                assert "sha256" not in {row[0] for row in before_columns}

                cursor.execute(
                    "INSERT INTO users (id, email, password_hash, full_name) VALUES"
                    " (1, 'legacy-a@example.com', 'hash-a', 'Ảnh cũ A'),"
                    " (2, 'legacy-b@example.com', 'hash-b', 'Ảnh cũ B')"
                )
                cursor.execute(
                    "INSERT INTO messages (id, user_a_id, user_b_id, sender_id, body)"
                    " VALUES (1, 1, 2, 1, '')"
                )
                cursor.execute(
                    "INSERT INTO message_attachments"
                    " (message_id, storage_name, mime, byte_size, width, height, created_at)"
                    " VALUES (1, 'legacy-image.png', 'image/png', 234, 320, 200,"
                    " '2026-01-02 03:04:05')"
                )
                legacy_fields = (
                    "message_id, storage_name, mime, byte_size, width, height, created_at"
                )
                cursor.execute(f"SELECT {legacy_fields} FROM message_attachments")
                legacy_rows = cursor.fetchall()

                for _ in range(2):
                    _run_migration(cursor, "006_message_attachment_sha256.sql")
                    cursor.execute(f"SELECT {legacy_fields} FROM message_attachments")
                    assert cursor.fetchall() == legacy_rows
                    cursor.execute("SELECT sha256 FROM message_attachments")
                    assert cursor.fetchall() == [(None,)]

                migrated_columns = _attachment_columns(cursor, scratch_db)
                assert migrated_columns == _attachment_columns(cursor, TEST_DB)
                assert next(row for row in migrated_columns if row[0] == "sha256") == (
                    "sha256", "char(64)", "ascii", "ascii_bin", "YES", None, 7
                )

                digest = "0123456789abcdef" * 4
                cursor.execute(
                    "UPDATE message_attachments SET sha256 = %s WHERE message_id = 1",
                    (digest,),
                )
                _run_migration(cursor, "006_message_attachment_sha256.sql")
                cursor.execute(f"SELECT {legacy_fields}, sha256 FROM message_attachments")
                assert cursor.fetchall() == [(*legacy_rows[0], digest)]
                assert _attachment_columns(cursor, scratch_db) == migrated_columns
        finally:
            with conn.cursor() as cursor:
                cursor.execute(f"USE `{TEST_DB}`")
                cursor.execute(f"DROP DATABASE IF EXISTS `{scratch_db}`")
