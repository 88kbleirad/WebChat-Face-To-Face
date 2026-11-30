"""Bộ đọc kích thước ảnh từ header (PNG/JPEG/GIF/WebP) — không giải mã, không cần Pillow.

Khẳng định bám đúng yêu cầu:
- đọc đúng rộng×cao cho cả 4 định dạng, kể cả WebP không có `VP8X` (chỉ `VP8 `/`VP8L`);
- từ chối header hỏng bằng cách trả ``None`` (không ném, không đoán);
- ảnh có EXIF Orientation 5..8: kích thước hiển thị là kích thước **sau khi đổi chỗ**;
- ``import app`` không được cần Pillow (app chạy bằng requirements.txt, không có Pillow).
"""

import io
import struct
import subprocess
import sys

import pytest
from PIL import Image, ImageOps

import image_dims
from conftest import REPO_ROOT


# --- tệp thử ---------------------------------------------------------------------------


def _png_header_only(width: int, height: int) -> bytes:
    """PNG chỉ có chữ ký + IHDR (không IDAT): đủ để đọc kích thước, không giải mã được."""
    signature = b"\x89PNG\r\n\x1a\n"
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    chunk = struct.pack(">I", 13) + b"IHDR" + ihdr + b"\x00\x00\x00\x00"  # CRC giả
    return signature + chunk + b"\x00\x00\x00\x00IEND\xaeB`\x82"


def _gif_header_only(width: int, height: int) -> bytes:
    return b"GIF89a" + struct.pack("<HH", width, height) + b"\x00\x00\x00" + b";"


def _webp_vp8x(width: int, height: int, flags: int = 0x00) -> bytes:
    payload = bytes([flags, 0, 0, 0]) + (width - 1).to_bytes(3, "little") + (height - 1).to_bytes(3, "little")
    chunk = b"VP8X" + len(payload).to_bytes(4, "little") + payload
    return b"RIFF" + (len(chunk) + 4).to_bytes(4, "little") + b"WEBP" + chunk


def _webp_vp8(width: int, height: int) -> bytes:
    """WebP lossy tối thiểu: frame tag 3 byte + start code + rộng/cao 14-bit."""
    payload = b"\x00\x00\x00" + b"\x9d\x01\x2a" + struct.pack("<HH", width & 0x3FFF, height & 0x3FFF)
    chunk = b"VP8 " + len(payload).to_bytes(4, "little") + payload
    return b"RIFF" + (len(chunk) + 4).to_bytes(4, "little") + b"WEBP" + chunk


def _webp_vp8l(width: int, height: int) -> bytes:
    bits = ((width - 1) & 0x3FFF) | (((height - 1) & 0x3FFF) << 14)
    payload = b"\x2f" + bits.to_bytes(4, "little")
    chunk = b"VP8L" + len(payload).to_bytes(4, "little") + payload
    return b"RIFF" + (len(chunk) + 4).to_bytes(4, "little") + b"WEBP" + chunk


def _real(fmt: str, size: tuple[int, int], **options) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, (30, 120, 200)).save(buffer, format=fmt, **options)
    return buffer.getvalue()


def _jpeg_with_orientation(size: tuple[int, int], orientation: int | None) -> bytes:
    buffer = io.BytesIO()
    options = {"format": "JPEG", "quality": 80}
    if orientation is not None:
        exif = Image.Exif()
        exif[0x0112] = orientation
        options["exif"] = exif
    Image.new("RGB", size, (30, 120, 200)).save(buffer, **options)
    return buffer.getvalue()


# --- đọc kích thước thô ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("ext", "data_factory", "expected"),
    [
        (".png", lambda: _png_header_only(1, 1), (1, 1)),
        (".png", lambda: _png_header_only(300, 2000), (300, 2000)),
        (".png", lambda: _png_header_only(2000, 300), (2000, 300)),
        (".png", lambda: _real("PNG", (50, 50)), (50, 50)),
        (".jpg", lambda: _real("JPEG", (4000, 3000)), (4000, 3000)),
        (".jpg", lambda: _real("JPEG", (3000, 4000)), (3000, 4000)),
        (".gif", lambda: _gif_header_only(60, 40), (60, 40)),
        (".webp", lambda: _webp_vp8x(300, 2000), (300, 2000)),
        (".webp", lambda: _webp_vp8(2000, 300), (2000, 300)),
        (".webp", lambda: _webp_vp8l(50, 50), (50, 50)),
        (".webp", lambda: _real("WEBP", (60, 40)), (60, 40)),
    ],
)
def test_reads_size_from_header(ext, data_factory, expected):
    assert image_dims.read_size(data_factory(), ext) == expected


def test_webp_animation_uses_canvas_size():
    """WebP động: kích thước lấy từ `VP8X` (canvas), không phải khung đầu."""
    buffer = io.BytesIO()
    frames = [Image.new("RGBA", (60, 40), (index * 90 % 255, 10, 200, 255)) for index in range(3)]
    frames[0].save(buffer, format="WEBP", save_all=True, append_images=frames[1:], duration=80, loop=0)
    data = buffer.getvalue()
    assert image_dims.read_size(data, ".webp") == (60, 40)
    assert image_dims.read_size(data) == (60, 40), "tự nhận đuôi cũng phải đúng"


@pytest.mark.parametrize(
    ("data", "ext"),
    [
        (b"", ".png"),
        (b"\x89PNG\r\n\x1a\n", ".png"),
        (b"\x89PNG\r\n\x1a\nIHDR", ".png"),
        (b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, ".png"),
        (b"\xff\xd8\xff\xe0" + b"\x00" * 64, ".jpg"),
        (b"\xff\xd8\xff\xd9", ".jpg"),
        (b"GIF89a", ".gif"),
        (b"RIFF\x00\x00\x00\x00WEBP", ".webp"),
        (b"RIFF" + b"\x04\x00\x00\x00" + b"WEBP" + b"JUNK", ".webp"),
        (b"\x00" * 32, ".jpg"),
    ],
)
def test_rejects_broken_headers_without_raising(data, ext):
    assert image_dims.read_size(data, ext) is None


def test_wrong_extension_still_uses_magic_bytes():
    """Đuôi sai không quan trọng: nhận dạng theo chữ ký."""
    assert image_dims.read_size(_png_header_only(7, 5), ".jpg") == (7, 5)


# --- EXIF Orientation ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("orientation", "expected_swapped"),
    [(None, False), (1, False), (3, False), (6, True), (8, True)],
)
def test_displayed_size_applies_exif_orientation(orientation, expected_swapped):
    data = _jpeg_with_orientation((400, 200), orientation)
    raw = image_dims.read_size(data, ".jpg")
    displayed = image_dims.displayed_size(data, ".jpg")
    assert raw == (400, 200)
    assert displayed == ((200, 400) if expected_swapped else (400, 200))
    # Đối chiếu với bộ giải mã: kích thước "người xem thấy" phải trùng exif_transpose.
    with Image.open(io.BytesIO(data)) as opened:
        assert displayed == ImageOps.exif_transpose(opened).size


def test_reads_orientation_tag():
    assert image_dims.jpeg_orientation(_jpeg_with_orientation((10, 10), 6)) == 6
    assert image_dims.jpeg_orientation(_jpeg_with_orientation((10, 10), None)) in (None, 1)


def test_displayed_size_never_raises_on_junk():
    assert image_dims.displayed_size(b"\xff\xd8\xff\xd9", ".jpg") is None
    assert image_dims.displayed_size(b"", ".png") is None


# --- app không được phụ thuộc Pillow (bộ đọc kích thước phải chạy độc lập) ---------------


def test_image_dims_works_with_pillow_blocked():
    """`image_dims` chỉ đọc header: phải chạy được khi PIL bị chặn hẳn."""
    code = """
import sys, importlib.abc

class Blocker(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if fullname == "PIL" or fullname.startswith("PIL."):
            raise ModuleNotFoundError("PIL bị chặn")
        return None

sys.meta_path.insert(0, Blocker())
import image_dims
assert image_dims.read_size(b"GIF89a" + bytes([60, 0, 40, 0]) + b"\\x00\\x00\\x00;") == (60, 40)
print("OK")
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().endswith("OK")


def test_requirements_txt_has_no_direct_pillow_dependency():
    """App chạy bằng requirements.txt **không** có Pillow (matplotlib có thể kéo nó theo, nhưng
    bộ đọc kích thước và tước metadata của app không được dựa vào nó)."""
    requirements = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
    assert not [line for line in requirements.splitlines() if line.strip().startswith("pillow")]