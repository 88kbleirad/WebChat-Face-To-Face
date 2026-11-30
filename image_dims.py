"""Đọc kích thước ảnh từ **header** — không giải mã điểm ảnh, không cần Pillow.

Dùng ở hai chỗ: :func:`app._process_image` (ghi ``message_attachments.width/height`` lúc upload)
và ``scripts/backfill_image_dims.py`` (điền cho ảnh cũ). Vì chỉ đọc header nên chi phí gần như
không đổi theo kích thước ảnh và không cấp phát bộ nhớ theo kích thước khai báo (an toàn với
ảnh "bom": PNG 8000×6000 chỉ ~70 byte nhưng giải mã ra hàng trăm MB).

Mọi hàm trả ``None`` khi header hỏng/không nhận ra — **không bao giờ ném** ra ngoài.
"""
from __future__ import annotations

import struct

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
GIF_SIGNATURES = (b"GIF87a", b"GIF89a")
# Orientation 5..8 là các phép xoay 90°/270°: kích thước người xem thấy là (cao, rộng).
ROTATING_ORIENTATIONS = (5, 6, 7, 8)
# Marker SOF của JPEG (bắt đầu khung ảnh, chứa rộng/cao); loại trừ các marker "không phải SOF".
_SOF_MARKERS = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def png_size(data: bytes) -> tuple[int, int] | None:
    """PNG: chunk ``IHDR`` ngay sau chữ ký 8 byte (rộng, cao big-endian u32)."""
    if len(data) < 24 or data[:8] != PNG_SIGNATURE or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return (width, height) if width and height else None


def gif_size(data: bytes) -> tuple[int, int] | None:
    """GIF: Logical Screen Descriptor ở offset 6..10 (little-endian u16 ×2)."""
    if len(data) < 10 or data[:6] not in GIF_SIGNATURES:
        return None
    width, height = struct.unpack("<HH", data[6:10])
    return (width, height) if width and height else None


def jpeg_size(data: bytes) -> tuple[int, int] | None:
    """JPEG: đi qua các segment tới marker SOF; payload SOF = ``[precision][cao(2)][rộng(2)]``.

    Dừng ở ``SOS`` (0xDA) vì từ đó là dữ liệu nén. Độ dài segment hỏng ⇒ ``None``.
    """
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            return None
        marker = data[pos + 1]
        if marker == 0xDA:  # SOS: không còn header chứa kích thước
            return None
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:  # marker không có trường độ dài
            pos += 2
            continue
        length = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
        if length < 2 or pos + 2 + length > len(data):
            return None
        if marker in _SOF_MARKERS:
            if length < 7:
                return None
            height, width = struct.unpack(">HH", data[pos + 5 : pos + 9])
            return (width, height) if width and height else None
        pos += 2 + length
    return None


def webp_size(data: bytes) -> tuple[int, int] | None:
    """WebP: ``VP8X`` (canvas 24-bit, lưu ``giá trị - 1``) hoặc ``VP8 ``/``VP8L`` (14-bit)."""
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return None
    pos = 12
    while pos + 8 <= len(data):
        kind = data[pos : pos + 4]
        length = struct.unpack("<I", data[pos + 4 : pos + 8])[0]
        payload = data[pos + 8 : pos + 8 + length]
        if len(payload) < length:
            return None
        if kind == b"VP8X":
            if length < 10:
                return None
            width = 1 + int.from_bytes(payload[4:7], "little")
            height = 1 + int.from_bytes(payload[7:10], "little")
            return (width, height) if width and height else None
        if kind == b"VP8 " and length >= 10 and payload[3:6] == b"\x9d\x01\x2a":
            width, height = struct.unpack("<HH", payload[6:10])
            width, height = width & 0x3FFF, height & 0x3FFF
            return (width, height) if width and height else None
        if kind == b"VP8L" and length >= 5 and payload[0] == 0x2F:
            bits = int.from_bytes(payload[1:5], "little")
            width = 1 + (bits & 0x3FFF)
            height = 1 + ((bits >> 14) & 0x3FFF)
            return (width, height) if width and height else None
        pos += 8 + length + (length & 1)
    return None


READERS = {".png": png_size, ".jpg": jpeg_size, ".gif": gif_size, ".webp": webp_size}


def sniff_ext(data: bytes) -> str | None:
    """Đuôi file theo **magic bytes** (không tin đuôi client gửi); ``None`` nếu lạ."""
    if data[:8] == PNG_SIGNATURE:
        return ".png"
    if data[:3] == b"\xff\xd8\xff":
        return ".jpg"
    if data[:6] in GIF_SIGNATURES:
        return ".gif"
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return None


def read_size(data: bytes, ext: str | None = None) -> tuple[int, int] | None:
    """Kích thước (rộng, cao) **như lưu trong tệp**; ``None`` nếu header hỏng.

    Magic bytes là nguồn tin chính (đuôi client gửi không đáng tin); ``ext`` chỉ là phương án
    dự phòng khi không nhận ra chữ ký.
    """
    sniffed = sniff_ext(data)
    for candidate in (sniffed, (ext or "").lower() or None):
        reader = READERS.get(candidate or "")
        if reader is None:
            continue
        size = reader(data)
        if size:
            return size
    return None


def jpeg_orientation(data: bytes) -> int | None:
    """Thẻ EXIF ``Orientation`` (1..8) trong APP1 của JPEG; ``None`` nếu không có/không đọc được.

    (Bộ tước metadata của app cũng đọc thẻ này để *dựng lại* đoạn APP1 — xem
    ``app._jpeg_exif_orientation``; hai bên được test canh khớp nhau.)
    """
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    pos = 2
    while pos + 4 <= len(data):
        if data[pos] != 0xFF:
            return None
        marker = data[pos + 1]
        if marker == 0xDA:
            return None
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:
            pos += 2
            continue
        length = struct.unpack(">H", data[pos + 2 : pos + 4])[0]
        if length < 2 or pos + 2 + length > len(data):
            return None
        if marker == 0xE1 and data[pos + 4 : pos + 10] == b"Exif\x00\x00":
            value = _orientation_from_tiff(data[pos + 10 : pos + 2 + length])
            return value
        pos += 2 + length
    return None


def _orientation_from_tiff(tiff: bytes) -> int | None:
    """Đọc thẻ 0x0112 trong IFD0 của khối TIFF (II/MM) — chỉ đọc, không sửa."""
    if len(tiff) < 8 or tiff[:2] not in (b"II", b"MM"):
        return None
    order = "little" if tiff[:2] == b"II" else "big"
    if int.from_bytes(tiff[2:4], order) != 0x002A:
        return None
    ifd0 = int.from_bytes(tiff[4:8], order)
    if ifd0 + 2 > len(tiff):
        return None
    count = int.from_bytes(tiff[ifd0 : ifd0 + 2], order)
    if ifd0 + 2 + count * 12 > len(tiff):
        return None
    for index in range(count):
        entry = ifd0 + 2 + index * 12
        if int.from_bytes(tiff[entry : entry + 2], order) != 0x0112:
            continue
        if int.from_bytes(tiff[entry + 2 : entry + 4], order) != 3:  # kiểu SHORT
            return None
        value = int.from_bytes(tiff[entry + 8 : entry + 10], order)
        return value if 1 <= value <= 8 else None
    return None


def displayed_size(data: bytes, ext: str | None = None) -> tuple[int, int] | None:
    """Kích thước **người xem thấy**: đổi chỗ rộng/cao khi JPEG có EXIF Orientation 5..8.

    App không giải mã nên không xoay điểm ảnh; nó giữ thẻ Orientation (2..8) để trình duyệt tự
    xoay, vì vậy kích thước ghi vào DB phải là kích thước sau khi đổi chỗ.
    """
    size = read_size(data, ext)
    if size is None:
        return None
    real_ext = (ext or sniff_ext(data) or "").lower()
    if real_ext == ".jpg" and jpeg_orientation(data) in ROTATING_ORIENTATIONS:
        return (size[1], size[0])
    return size