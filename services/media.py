"""Xử lý ảnh đính kèm: nhận dạng theo nội dung, tước metadata, đo kích thước, lưu và xoá tệp.

Ranh giới trách nhiệm: module này chỉ làm việc với **byte ảnh và đường dẫn tệp** — không biết
gì về Flask, session, CSDL hay hạn mức người dùng. ``app.py`` (route HTTP) và
``services.messaging`` (nghiệp vụ gửi tin) dùng lại cùng một hàm, nên các quy tắc an toàn ảnh
(magic bytes, tước EXIF/GPS, trần điểm ảnh, chống traversal khi xoá) chỉ tồn tại ở một chỗ.

Trần dung lượng/điểm ảnh/kích thước hiển thị thuộc về module này vì chúng là quy tắc của
**bản thân việc xử lý ảnh**; tầng HTTP chỉ giữ phần bao multipart.
"""

from __future__ import annotations

import logging
import os
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

import image_dims

LOGGER = logging.getLogger("webchat.media")

# Trần riêng cho MỖI ảnh (chỉ route upload được nới; mọi route khác vẫn 256 KB).
IMAGE_MAX_BYTES = 5 * 1024 * 1024
# Trần TỔNG dung lượng ảnh của MỘT người: chỉ tính ảnh còn trong CSDL (thu hồi tin là trả lại
# dung lượng). Đổi bằng biến môi trường IMAGE_QUOTA_MB (số nguyên MB; 0 = không cho gửi ảnh).
IMAGE_QUOTA_BYTES = 100 * 1024 * 1024
# Hiển thị ảnh kiểu Discord: khung tối đa 400×300 px và **không bao giờ phóng to** ảnh nhỏ hơn
# khung (ảnh 50×50 hiện 50×50). Server tính kích thước hiển thị để giao diện chừa chỗ trước khi
# ảnh tải xong (không giật bố cục).
IMAGE_DISPLAY_MAX_WIDTH = 400
IMAGE_DISPLAY_MAX_HEIGHT = 300
# Trần số điểm ảnh (chống ảnh "bom"): vượt ⇒ 400, không ghi gì. Chỉ đọc header nên không cấp phát
# bộ nhớ theo kích thước khai báo (PNG 8000×6000 chỉ ~70 byte).
IMAGE_MAX_PIXELS = 40_000_000


class _ImageTooLarge(Exception):
    """Ảnh vượt trần :data:`IMAGE_MAX_BYTES` (đọc theo luồng, không tin Content-Length)."""


def _sniff_image(head: bytes) -> tuple[str, str] | None:
    """Nhận diện ảnh bằng **magic bytes**; trả ``(mime, đuôi file)`` hoặc ``None``.

    Chỉ bốn loại: PNG, JPEG, GIF, WEBP. SVG/HTML/PHP (kể cả khi đặt tên ``.png``) đều
    không khớp chữ ký nào nên bị từ chối.
    """
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif", ".gif"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp", ".webp"
    return None


# Metadata bị bỏ trước khi ghi ảnh ra đĩa: EXIF/XMP (APP1), IPTC (APP13), chú thích (COM)
# ở JPEG; các chunk văn bản/EXIF ở PNG; EXIF/XMP ở WEBP. Nhờ vậy toạ độ GPS, thông tin
# thiết bị và ảnh thu nhỏ trong EXIF không còn nằm trong tệp phục vụ qua ``/media``.
_JPEG_DROP_MARKERS = (0xE1, 0xED, 0xFE)
_PNG_DROP_CHUNKS = (b"eXIf", b"tEXt", b"iTXt", b"zTXt", b"tIME")
_WEBP_DROP_CHUNKS = (b"EXIF", b"XMP ")


def _jpeg_exif_orientation(payload: bytes) -> tuple[int, bool] | None:
    """Đọc thẻ ``Orientation`` (0x0112) của một APP1 EXIF; trả ``(giá trị, little_endian)``.

    ``None`` khi payload không phải EXIF đọc được hoặc không có thẻ — khi đó cả khối EXIF
    bị bỏ, không giữ lại byte nào.
    """
    if not payload.startswith(b"Exif\x00\x00"):
        return None
    tiff = payload[6:]
    if len(tiff) < 8:
        return None
    if tiff[:2] == b"II":
        little = True
    elif tiff[:2] == b"MM":
        little = False
    else:
        return None
    order = "little" if little else "big"

    def u16(offset: int) -> int:
        return int.from_bytes(tiff[offset : offset + 2], order)

    def u32(offset: int) -> int:
        return int.from_bytes(tiff[offset : offset + 4], order)

    if u16(2) != 0x002A:
        return None
    ifd0 = u32(4)
    if ifd0 + 2 > len(tiff):
        return None
    count = u16(ifd0)
    if ifd0 + 2 + count * 12 > len(tiff):
        return None
    for index in range(count):
        entry = ifd0 + 2 + index * 12
        if u16(entry) != 0x0112:
            continue
        if u16(entry + 2) != 3:  # kiểu SHORT
            return None
        value = u16(entry + 8)
        return (value, little) if 1 <= value <= 8 else None
    return None


def _jpeg_orientation_only_exif(orientation: int, little: bool) -> bytes:
    """APP1 EXIF tối giản: **chỉ** có thẻ Orientation, không GPS/thiết bị/ảnh thu nhỏ.

    Giữ Orientation để ảnh chụp dọc không bị xoay sai khi trình duyệt áp EXIF; mọi thứ
    khác của EXIF gốc bị loại bỏ hẳn khỏi tệp.
    """
    order = "little" if little else "big"

    def u16(value: int) -> bytes:
        return value.to_bytes(2, order)

    def u32(value: int) -> bytes:
        return value.to_bytes(4, order)

    entry = u16(0x0112) + u16(3) + u32(1) + u16(orientation) + b"\x00\x00"
    tiff = (b"II" if little else b"MM") + u16(0x002A) + u32(8) + u16(1) + entry + u32(0)
    return b"Exif\x00\x00" + tiff


def _strip_jpeg_metadata(data: bytes) -> bytes:
    """Bỏ APP1 (EXIF/XMP), APP13 (IPTC), COM; đổi APP1 EXIF thành bản chỉ còn Orientation.

    Không giải mã và không nén lại: dữ liệu nén sau ``SOS`` được sao nguyên. Tệp hỏng thì
    trả nguyên bản — hàm này không bao giờ làm mất ảnh.
    """
    out = bytearray(data[:2])
    pos = 2
    while pos + 1 < len(data):
        if data[pos] != 0xFF:
            return data
        marker_pos = pos + 1
        while marker_pos < len(data) and data[marker_pos] == 0xFF:
            marker_pos += 1
        if marker_pos >= len(data):
            return data
        marker = data[marker_pos]
        if marker == 0xDA:  # SOS: phần còn lại là dữ liệu nén, giữ nguyên
            out += data[pos:]
            return bytes(out)
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:  # marker không có trường độ dài
            out += data[pos : marker_pos + 1]
            pos = marker_pos + 1
            continue
        if marker_pos + 3 > len(data):
            return data
        length = int.from_bytes(data[marker_pos + 1 : marker_pos + 3], "big")
        end = marker_pos + 1 + length
        if length < 2 or end > len(data):
            return data
        if marker in _JPEG_DROP_MARKERS:
            if marker == 0xE1:
                found = _jpeg_exif_orientation(bytes(data[marker_pos + 3 : end]))
                if found is not None:
                    segment = _jpeg_orientation_only_exif(*found)
                    out += b"\xff\xe1" + (len(segment) + 2).to_bytes(2, "big") + segment
        else:
            out += data[pos:end]
        pos = end
    return data


def _strip_png_metadata(data: bytes) -> bytes:
    """Bỏ chunk chữ/EXIF của PNG (``eXIf``, ``tEXt``, ``iTXt``, ``zTXt``, ``tIME``).

    Giữ nguyên các chunk ảnh và CRC của chúng; tệp hỏng/thiếu ``IEND`` thì trả nguyên bản.
    """
    out = bytearray(data[:8])
    pos = 8
    saw_iend = False
    while pos + 8 <= len(data):
        length = int.from_bytes(data[pos : pos + 4], "big")
        kind = data[pos + 4 : pos + 8]
        end = pos + 12 + length
        if end > len(data):
            return data
        if kind not in _PNG_DROP_CHUNKS:
            out += data[pos:end]
        pos = end
        if kind == b"IEND":
            saw_iend = True
            break
    if not saw_iend or pos != len(data):
        return data
    return bytes(out) if len(out) != len(data) else data


def _strip_webp_metadata(data: bytes) -> bytes:
    """Bỏ chunk ``EXIF``/``XMP `` của WEBP và xoá cờ tương ứng trong ``VP8X``.

    RIFF không có chunk nào bị bỏ thì trả nguyên bản; tệp hỏng thì trả nguyên bản.
    """
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return data
    chunks = bytearray()
    pos = 12
    dropped = False
    while pos + 8 <= len(data):
        kind = data[pos : pos + 4]
        size = int.from_bytes(data[pos + 4 : pos + 8], "little")
        end = pos + 8 + size + (size & 1)
        if end > len(data):
            return data
        if kind in _WEBP_DROP_CHUNKS:
            dropped = True
        else:
            chunk = data[pos:end]
            if kind == b"VP8X" and len(chunk) >= 9:
                # Byte cờ của VP8X: 0x08 = có EXIF, 0x04 = có XMP.
                chunk = chunk[:8] + bytes([chunk[8] & ~0x0C]) + chunk[9:]
            chunks += chunk
        pos = end
    if not dropped or pos != len(data):
        return data
    return b"RIFF" + (len(chunks) + 4).to_bytes(4, "little") + b"WEBP" + bytes(chunks)


def _strip_image_metadata(data: bytes, ext: str) -> bytes:
    """Tước metadata (EXIF/GPS, XMP, IPTC, chú thích) trước khi ghi ảnh ra đĩa.

    JPEG giữ lại đúng thẻ Orientation ``1..8`` để ảnh chụp dọc không bị xoay sai. GIF
    (không có khối EXIF) và dữ liệu không phân tích được thì giữ nguyên. Kích thước chỉ
    giảm hoặc bằng ban đầu nên không phá trần :data:`IMAGE_MAX_BYTES`.
    """
    try:
        if ext == ".jpg":
            return _strip_jpeg_metadata(data)
        if ext == ".png":
            return _strip_png_metadata(data)
        if ext == ".webp":
            return _strip_webp_metadata(data)
    except Exception:  # phòng thủ: dọn metadata không được chặn upload
        return data
    return data


class _ImageTooManyPixels(Exception):
    """Ảnh khai báo nhiều điểm ảnh hơn trần :data:`IMAGE_MAX_PIXELS`."""


def _fit_within(
    width: int | None,
    height: int | None,
    max_width: int = IMAGE_DISPLAY_MAX_WIDTH,
    max_height: int = IMAGE_DISPLAY_MAX_HEIGHT,
) -> tuple[int, int] | None:
    """Thu ảnh vừa khung ``max_width × max_height``, giữ tỉ lệ, **không phóng to**.

    Trả ``(rộng, cao)`` để hiển thị (mỗi cạnh ≥ 1 px), hoặc ``None`` khi chưa biết kích thước
    gốc (``None``/0/âm) — khi đó giao diện giữ tỉ lệ bằng CSS.

    Ví dụ: ``400×300`` giữ nguyên, ``4000×3000 → 400×300``, ``300×2000 → 45×300``,
    ``2000×300 → 400×60``, ``50×50 → 50×50``, ``1×5000 → 1×300``.
    """
    if width is None or height is None or width < 1 or height < 1:
        return None
    scale = min(max_width / width, max_height / height, 1.0)
    return max(1, round(width * scale)), max(1, round(height * scale))


def _image_display_size(width: Any, height: Any) -> tuple[int, int] | None:
    """Kích thước hiển thị từ hai giá trị ``width``/``height``; ``None`` khi chưa biết."""
    if width is None or height is None:
        return None
    try:
        return _fit_within(int(width), int(height))
    except (TypeError, ValueError):
        return None


def _process_image(data: bytes, ext: str) -> tuple[bytes, int | None, int | None]:
    """Tước metadata + đo kích thước ảnh **trước khi ghi ra đĩa**.

    Kích thước đọc từ **header** (``image_dims``, không giải mã, không cần Pillow) và đã tính
    EXIF Orientation: ảnh chụp dọc lưu kích thước sau khi đổi chỗ để chừa đúng chỗ người xem
    thấy (điểm ảnh giữ nguyên, thẻ Orientation 2..8 vẫn được giữ cho trình duyệt tự xoay).
    Header hỏng ⇒ ``(None, None)`` — ảnh chỉ có chữ ký vẫn lưu nguyên bản như trước.

    Raises:
        _ImageTooManyPixels: Ảnh khai báo hơn :data:`IMAGE_MAX_PIXELS` điểm ảnh.
    """
    size = image_dims.displayed_size(data, ext)
    if size is not None and size[0] * size[1] > IMAGE_MAX_PIXELS:
        raise _ImageTooManyPixels
    width, height = size if size else (None, None)
    return _strip_image_metadata(data, ext), width, height


def repo_root() -> Path:
    """Gốc repo (thư mục chứa ``app.py``): module này nằm trong ``services/`` nên lùi hai cấp.

    Dùng ``__file__`` thay vì ``app.root_path`` để module không phải biết tới Flask.
    """
    return Path(__file__).resolve().parent.parent


def _upload_root() -> Path:
    """Thư mục gốc lưu ảnh: ``UPLOAD_DIR`` hoặc ``<repo>/instance/uploads`` (ngoài static)."""
    raw = os.getenv("UPLOAD_DIR") or str(repo_root() / "instance" / "uploads")
    root = Path(raw).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _read_image_bytes(stream: Any) -> bytes:
    """Đọc toàn bộ ảnh theo luồng, trần :data:`IMAGE_MAX_BYTES` (không tin ``Content-Length``).

    Tách khỏi phần ghi tệp để còn kiểm hạn mức dung lượng **trước khi** ghi ra đĩa.

    Raises:
        _ImageTooLarge: Dữ liệu vượt trần.
    """
    data = stream.read(IMAGE_MAX_BYTES + 1)
    if len(data) > IMAGE_MAX_BYTES:
        raise _ImageTooLarge
    return data


def _image_quota_bytes() -> int:
    """Trần TỔNG dung lượng ảnh của một người, đọc ``IMAGE_QUOTA_MB`` (mặc định 100 MB)."""
    raw = (os.getenv("IMAGE_QUOTA_MB") or "").strip()
    if not raw:
        return IMAGE_QUOTA_BYTES
    try:
        megabytes = int(raw)
    except ValueError:
        return IMAGE_QUOTA_BYTES
    return max(0, megabytes) * 1024 * 1024


def _store_image(data: bytes, ext: str) -> tuple[str, int]:
    """Ghi ảnh (đã đọc sẵn) vào ``<root>/<YYYY>/<MM>/<uuid4>.<ext>``; trả ``(storage_name, số byte)``.

    Tên file do **server** sinh (không dùng tên client gửi, không có ``..``).
    """
    now = datetime.now()
    storage_name = f"{now:%Y}/{now:%m}/{secrets.token_hex(16)}{ext}"
    target = _upload_root() / storage_name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return storage_name, len(data)


def _remove_stored_image(storage_name: str | None) -> None:
    """Xoá file ảnh (best-effort): lỗi dọn dẹp không được làm hỏng request.

    Không bao giờ xoá ngoài ``_upload_root`` dù ``storage_name`` trong DB bị sửa tay.
    """
    if not storage_name:
        return
    try:
        root = _upload_root()
        target = (root / storage_name).resolve()
        if target.is_relative_to(root):
            target.unlink(missing_ok=True)
    except OSError:  # pragma: no cover — quyền/đĩa hỏng: chỉ cảnh báo
        logging.getLogger(__name__).warning("Không xoá được ảnh %r", storage_name)
