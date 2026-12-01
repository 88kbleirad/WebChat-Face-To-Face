"""Kiểm chứng backfill SHA-256 cho ảnh cũ, an toàn với tệp và chạy lại được."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

import pytest

import db
from conftest import REPO_ROOT, _admin_connection_scope, be_friends, make_user

SCRIPT = REPO_ROOT / "scripts" / "backfill_image_digests.py"


@pytest.fixture()
def attachment_factory(tmp_path, monkeypatch):
    """Tạo attachment thật trong DB và file tương ứng trong UPLOAD_DIR tạm."""
    root = tmp_path / "uploads"
    monkeypatch.setenv("UPLOAD_DIR", str(root))
    an = make_user("digest.a@example.com", "Nguyễn Văn A")
    binh = make_user("digest.b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])

    def create(name: str, content: bytes, *, recorded_size: int | None = None) -> int:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)
        return db.send_image_message(
            an["id"], binh["id"], name, "image/png",
            len(content) if recorded_size is None else recorded_size,
        )

    return root, create


def _run(root: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "UPLOAD_DIR": str(root)}
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _digest(message_id: int) -> str | None:
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            f"SELECT sha256 FROM `{db._db_config()['database']}`.message_attachments "
            "WHERE message_id = %s",
            (message_id,),
        )
        row = cursor.fetchone()
    assert row is not None
    return row[0]


def _set_digest(message_id: int, digest: str | None) -> None:
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            f"UPDATE `{db._db_config()['database']}`.message_attachments "
            "SET sha256 = %s WHERE message_id = %s",
            (digest, message_id),
        )


def test_dry_run_does_not_write_digest(attachment_factory):
    root, create = attachment_factory
    message_id = create("2026/12/dry.png", b"dry-run bytes")

    result = _run(root, "--dry-run")

    assert result.returncode == 0, result.stderr
    assert "dry-run" in result.stdout
    assert _digest(message_id) is None


def test_backfills_real_sha256_and_is_idempotent(attachment_factory):
    root, create = attachment_factory
    content = b"actual file contents\x00"
    message_id = create("2026/12/hash.png", content)
    expected = hashlib.sha256(content).hexdigest()

    first = _run(root)
    assert first.returncode == 0, first.stderr
    assert _digest(message_id) == expected

    second = _run(root)
    assert second.returncode == 0, second.stderr
    assert _digest(message_id) == expected
    assert "Ảnh chưa có SHA-256: 0" in second.stdout
    assert "đã điền: 0" in second.stdout


def test_backfill_never_overwrites_known_digest(attachment_factory):
    root, create = attachment_factory
    message_id = create("2026/12/known.png", b"file bytes")
    known = "a" * 64
    _set_digest(message_id, known)

    result = _run(root)

    assert result.returncode == 0, result.stderr
    assert _digest(message_id) == known


def test_missing_file_is_counted_and_same_size_content_is_hashed_as_present(attachment_factory):
    root, create = attachment_factory
    message_id = create("2026/12/changed.png", b"original")
    missing_id = create("2026/12/missing.png", b"gone")
    (root / "2026/12/missing.png").unlink()
    changed = b"modified"
    (root / "2026/12/changed.png").write_bytes(changed)

    result = _run(root)

    assert result.returncode == 0, result.stderr
    assert _digest(message_id) == hashlib.sha256(changed).hexdigest()
    assert _digest(missing_id) is None
    assert "thiếu tệp: 1" in result.stdout


def test_wrong_size_and_path_escape_are_skipped(attachment_factory):
    root, create = attachment_factory
    wrong_size_id = create("2026/12/size.png", b"short", recorded_size=99)
    outside_id = create("2026/12/outside.png", b"outside")
    outside = root.parent / "outside-target.png"
    outside.write_bytes(b"outside")
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            f"UPDATE `{db._db_config()['database']}`.message_attachments "
            "SET storage_name = %s WHERE message_id = %s",
            ("../outside-target.png", outside_id),
        )

    result = _run(root)

    assert result.returncode == 0, result.stderr
    assert _digest(wrong_size_id) is None
    assert _digest(outside_id) is None
    assert "byte_size" in result.stdout
    assert "trỏ ra ngoài UPLOAD_DIR" in result.stdout


def test_symlink_escape_is_skipped(attachment_factory):
    root, create = attachment_factory
    message_id = create("2026/12/link.png", b"outside")
    outside = root.parent / "outside-link-target.png"
    outside.write_bytes(b"outside")
    link = root / "2026/12/link.png"
    link.unlink()
    link.symlink_to(outside)

    result = _run(root)

    assert result.returncode == 0, result.stderr
    assert _digest(message_id) is None
    assert "trỏ ra ngoài UPLOAD_DIR" in result.stdout
