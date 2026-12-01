#!/usr/bin/env python3
"""Điền SHA-256 cho ảnh cũ; chỉ xử lý dòng ``sha256 IS NULL``.

Hash tuần tự các byte hiện có trong ``UPLOAD_DIR``; không tải toàn bộ tệp vào bộ nhớ.
Kiểm tra kích thước theo metadata trước khi tin cậy tệp. Một tệp bị thay bằng nội dung khác
nhưng cùng kích thước không thể được phát hiện nếu không có digest tham chiếu trước đó.

    python scripts/backfill_image_digests.py --dry-run   # xem trước, không ghi
    python scripts/backfill_image_digests.py             # ghi

Đọc cấu hình DB từ cùng môi trường với ứng dụng (``.env`` hoặc ``DB_HOST``/``DB_PORT``/
``DB_USER``/``DB_PASSWORD``/``DB_NAME``) và ``UPLOAD_DIR``. Tài khoản cần SELECT, UPDATE.
"""
from __future__ import annotations

import argparse
import hashlib
import os
import sys
from pathlib import Path


REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import db  # noqa: E402

PAGE_SIZE = 200


def _upload_root() -> Path:
    """Resolve thư mục upload theo cùng quy ước với ứng dụng và backfill kích thước."""
    raw = os.getenv("UPLOAD_DIR") or str(REPO_ROOT / "instance" / "uploads")
    return Path(raw).expanduser().resolve()


def _safe_file(root: Path, storage_name: str) -> Path | None:
    """Trả về đường dẫn tệp đã resolve nếu nằm trong UPLOAD_DIR, kể cả symlink."""
    target = (root / storage_name).resolve()
    if target != root and root not in target.parents:
        return None
    return target


def _attachment_digest(path: Path, expected_size: int) -> str:
    """Hash tuần tự tệp sau khi xác nhận kích thước trên chính file descriptor."""
    with path.open("rb") as source:
        if os.fstat(source.fileno()).st_size != expected_size:
            raise ValueError("kích thước tệp khác byte_size trong database")
        return hashlib.file_digest(source, "sha256").hexdigest()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Điền SHA-256 cho ảnh cũ trong message_attachments."
    )
    parser.add_argument("--dry-run", action="store_true", help="chỉ đếm, không ghi database")
    args = parser.parse_args(argv)
    root = _upload_root()

    examined = filled = missing = unreadable = wrong_size = changed = 0
    last_id = 0
    with db.connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        while True:
            cursor.execute(
                "SELECT message_id, storage_name, byte_size FROM message_attachments "
                "WHERE sha256 IS NULL AND message_id > %s ORDER BY message_id LIMIT %s",
                (last_id, PAGE_SIZE),
            )
            rows = cursor.fetchall() or []
            if not rows:
                break
            for row in rows:
                message_id = int(row["message_id"])
                last_id = message_id
                examined += 1
                storage_name = str(row["storage_name"])
                try:
                    target = _safe_file(root, storage_name)
                    if target is None:
                        unreadable += 1
                        print(f"  ! message_id={message_id}: storage_name trỏ ra ngoài UPLOAD_DIR")
                        continue
                    if not target.is_file():
                        missing += 1
                        continue
                    try:
                        digest = _attachment_digest(target, int(row["byte_size"]))
                    except ValueError as exc:
                        wrong_size += 1
                        print(f"  ! message_id={message_id}: {exc}")
                        continue
                except OSError as exc:
                    unreadable += 1
                    print(f"  ! message_id={message_id}: {type(exc).__name__}: {exc}")
                    continue

                if args.dry_run:
                    filled += 1
                    continue
                cursor.execute(
                    "UPDATE message_attachments SET sha256 = %s "
                    "WHERE message_id = %s AND sha256 IS NULL "
                    "AND storage_name = %s AND byte_size = %s",
                    (digest, message_id, row["storage_name"], row["byte_size"]),
                )
                conn.commit()
                if cursor.rowcount == 1:
                    filled += 1
                else:
                    changed += 1

    label = "sẽ điền" if args.dry_run else "đã điền"
    print(f"Ảnh chưa có SHA-256: {examined}")
    print(
        f"{label}: {filled} | thiếu tệp: {missing} | kích thước sai: {wrong_size} "
        f"| không đọc được: {unreadable} | dòng đã đổi: {changed}"
    )
    if args.dry_run:
        print("(dry-run: KHÔNG ghi gì vào database)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
