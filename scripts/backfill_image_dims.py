#!/usr/bin/env python3
"""Điền ``message_attachments.width/height`` cho ảnh cũ — chạy nhiều lần cũng không đổi gì.

Đọc **header** tệp trong ``UPLOAD_DIR`` (``image_dims.py`` — chỉ đọc vài chục byte đầu, không
giải mã, không cần Pillow) để lấy kích thước **người xem thấy** (đổi chỗ theo EXIF Orientation),
KHÔNG sửa tệp và không tải lại ảnh.

    python scripts/backfill_image_dims.py --dry-run   # xem trước, không ghi
    python scripts/backfill_image_dims.py             # ghi

Tài khoản DB: dùng đúng cấu hình của app (``.env``: ``DB_HOST``/``DB_PORT``/``DB_USER``/
``DB_PASSWORD``/``DB_NAME`` + ``UPLOAD_DIR``). Cần quyền UPDATE trên ``message_attachments`` —
dùng ``webchat_app`` hoặc ``webchat_migration``, **KHÔNG** dùng ``root`` trên máy chủ thật.

Idempotent: chỉ điền dòng còn ``width IS NULL``; lần chạy sau bỏ qua hết. Báo cáo cuối:
đã điền / thiếu tệp / không đọc được.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import db  # noqa: E402
import image_dims  # noqa: E402


def _upload_root() -> Path:
    """Thư mục lưu ảnh — cùng logic với ``app._upload_root`` nhưng không import Flask."""
    raw = os.getenv("UPLOAD_DIR") or str(REPO_ROOT / "instance" / "uploads")
    return Path(raw).expanduser().resolve()


def _measure(path: Path) -> tuple[int, int] | None:
    """Kích thước (rộng, cao) người xem thấy của tệp; ``None`` nếu header không đọc được."""
    return image_dims.displayed_size(path.read_bytes(), path.suffix)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Điền kích thước ảnh cũ vào message_attachments (idempotent)."
    )
    parser.add_argument("--dry-run", action="store_true", help="chỉ đếm, không ghi database")
    args = parser.parse_args(argv)

    root = _upload_root()
    rows = db.list_attachments_without_dimensions()
    filled = missing = unreadable = 0
    for row in rows:
        target = (root / str(row["storage_name"])).resolve()
        # Không bao giờ đọc ngoài UPLOAD_DIR, dù storage_name trong DB bị sửa tay.
        if root != target and root not in target.parents:
            unreadable += 1
            print(f"  ! message_id={row['message_id']}: storage_name trỏ ra ngoài UPLOAD_DIR")
            continue
        if not target.is_file():
            missing += 1
            continue
        try:
            size = _measure(target)
        except OSError as exc:
            unreadable += 1
            print(f"  ! message_id={row['message_id']}: {type(exc).__name__}: {exc}")
            continue
        if size is None:
            unreadable += 1
            continue
        if args.dry_run:
            filled += 1
            continue
        if db.set_attachment_dimensions(int(row["message_id"]), size[0], size[1]):
            filled += 1

    label = "sẽ điền" if args.dry_run else "đã điền"
    print(f"Ảnh chưa có kích thước: {len(rows)}")
    print(f"{label}: {filled} | thiếu tệp: {missing} | không đọc được: {unreadable}")
    if args.dry_run:
        print("(dry-run: KHÔNG ghi gì vào database)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())