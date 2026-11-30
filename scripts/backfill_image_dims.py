#!/usr/bin/env python3
"""Điền ``message_attachments.width/height`` cho ảnh cũ — chạy nhiều lần cũng không đổi gì.

Đọc tệp trong ``UPLOAD_DIR`` bằng Pillow để lấy kích thước hiển thị đúng như lúc upload
(kích thước **sau khi xoay** theo EXIF Orientation), KHÔNG sửa tệp và không tải lại ảnh.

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

from PIL import Image  # noqa: E402

import db  # noqa: E402

# Phải khớp app.IMAGE_MAX_PIXELS (app.py): trần điểm ảnh chống decompression bomb.
IMAGE_MAX_PIXELS = 40_000_000
# Orientation 5..8 là các phép xoay 90°/270°: kích thước sau xoay là (cao, rộng).
_ROTATING_ORIENTATIONS = (5, 6, 7, 8)


def _upload_root() -> Path:
    """Thư mục lưu ảnh — cùng logic với ``app._upload_root`` nhưng không import Flask."""
    raw = os.getenv("UPLOAD_DIR") or str(REPO_ROOT / "instance" / "uploads")
    return Path(raw).expanduser().resolve()


def _orientation(image: Image.Image) -> int:
    """Giá trị EXIF Orientation (1..8); 1 khi không có/không đọc được."""
    try:
        value = int(image.getexif().get(0x0112, 1) or 1)
    except (AttributeError, TypeError, ValueError, OSError):
        return 1
    return value if 1 <= value <= 8 else 1


def _measure(path: Path) -> tuple[int, int]:
    """Kích thước (rộng, cao) của tệp **sau khi xoay** theo Orientation (không giải mã đủ)."""
    with Image.open(path) as image:
        width, height = image.size
        if width * height > IMAGE_MAX_PIXELS:
            raise ValueError(f"{width}×{height} điểm ảnh vượt trần {IMAGE_MAX_PIXELS}")
        if _orientation(image) in _ROTATING_ORIENTATIONS:
            width, height = height, width
        return width, height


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
            width, height = _measure(target)
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            unreadable += 1
            print(f"  ! message_id={row['message_id']}: {type(exc).__name__}: {exc}")
            continue
        if args.dry_run:
            filled += 1
            continue
        if db.set_attachment_dimensions(int(row["message_id"]), width, height):
            filled += 1

    label = "sẽ điền" if args.dry_run else "đã điền"
    print(f"Ảnh chưa có kích thước: {len(rows)}")
    print(f"{label}: {filled} | thiếu tệp: {missing} | không đọc được: {unreadable}")
    if args.dry_run:
        print("(dry-run: KHÔNG ghi gì vào database)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())