"""Tước metadata khi lưu ảnh: EXIF (kể cả GPS), XMP, IPTC, chú thích, chunk chữ của PNG/WEBP.

Bộ test này **đỏ** trước khi có ``app._strip_image_metadata``: ảnh được ghi nguyên byte
xuống đĩa nên toạ độ GPS vẫn phục vụ được qua ``GET /media/<id>``.

Khẳng định bám đúng yêu cầu:
- JPEG: APP1/EXIF và APP13/COM bị bỏ, **chỉ** thẻ Orientation được dựng lại (1..8);
- EXIF đầu to (``MM``) cũng đọc được;
- PNG: ``eXIf``/``tEXt`` bị bỏ, ``IHDR``/``IDAT``/``IEND`` giữ nguyên byte;
- WEBP: chunk ``EXIF`` bị bỏ và cờ EXIF trong ``VP8X`` bị xoá, kích thước RIFF cập nhật;
- tệp hỏng/thiếu chữ ký (như ảnh giả trong ``test_images.py``) vẫn ghi **nguyên byte**;
- ``GET /media`` trả đúng bản đã tước, không phải bản gốc.
"""

import io
import re
import zlib
from base64 import b64decode

import pytest

import app as webapp
from conftest import be_friends, make_user

PASSWORD = "matkhau123"
CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')

PNG_1X1 = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)
# Ảnh "hợp lệ theo chữ ký" nhưng không giải mã được — server chỉ kiểm magic bytes.
FAKE_PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
FAKE_JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
FAKE_GIF = b"GIF89a" + b"\x00" * 64
FAKE_WEBP = b"RIFF" + b"\x24\x00\x00\x00" + b"WEBP" + b"\x00" * 64

# APP0/JFIF hợp lệ (dài 16 byte) để tệp thử vẫn đúng cấu trúc JPEG.
JFIF_APP0 = b"\xff\xe0" + (16).to_bytes(2, "big") + b"JFIF\x00\x01\x02\x00\x00\x01\x00\x01\x00\x00"
# Từ SOS trở đi là "dữ liệu nén" — hàm tước phải sao nguyên byte.
SOS_AND_DATA = (
    b"\xff\xda" + (8).to_bytes(2, "big") + b"\x01\x01\x00\x00\x3f\x00" + b"\x12\x34\x56\x78" + b"\xff\xd9"
)


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


@pytest.fixture()
def upload_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    return tmp_path


def _csrf(client, path="/"):
    match = CSRF_RE.search(client.get(path).get_data(as_text=True))
    assert match, f"không tìm thấy CSRF token khi mở {path}"
    return match.group(1)


def _login(client, email):
    token = _csrf(client, "/login")
    return client.post("/login", data={"email": email, "password": PASSWORD, "csrf_token": token})


def _pair():
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    return an, binh


def _upload(client, peer_id, content, filename="x.bin"):
    return client.post(
        f"/api/messages/{peer_id}/image",
        data={"image": (io.BytesIO(content), filename)},
        headers={"X-CSRF-Token": _csrf(client, "/")},
        content_type="multipart/form-data",
    )


def _stored(upload_dir):
    files = [path for path in upload_dir.rglob("*") if path.is_file()]
    assert len(files) == 1, f"mong đợi đúng 1 tệp, thấy {files}"
    return files[0].read_bytes()


def _image_message(client, upload_dir, content, filename="x.bin"):
    """Đăng nhập A, gửi ảnh, trả ``(phản hồi, byte đã lưu)``."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    resp = _upload(client, binh["id"], content, filename=filename)
    return resp, an, binh


# --- tệp thử tự dựng ------------------------------------------------------------------


def _exif_app1(orientation: int, with_gps: bool, little: bool = True) -> bytes:
    """APP1/EXIF tự dựng: IFD0 có Orientation, tuỳ chọn kèm con trỏ IFD GPS."""
    order = "little" if little else "big"

    def u16(value):
        return value.to_bytes(2, order)

    def u32(value):
        return value.to_bytes(4, order)

    entries = [(0x0112, 3, 1, u16(orientation) + b"\x00\x00")]
    if with_gps:
        entries.append((0x8825, 4, 1, u32(38)))  # IFD GPS nằm ngay sau IFD0
    ifd0 = bytearray(u16(len(entries)))
    for tag, kind, count, value in entries:
        ifd0 += u16(tag) + u16(kind) + u32(count) + value
    ifd0 += u32(0)
    tiff = bytearray((b"II" if little else b"MM") + u16(0x002A) + u32(8)) + ifd0
    if with_gps:
        assert len(tiff) == 38, "con trỏ GPS phải đúng chỗ"
        tiff += u16(1) + u16(0x0001) + u16(2) + u32(2) + b"N\x00\x00\x00" + u32(0)
    payload = b"Exif\x00\x00" + bytes(tiff)
    return b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload


def _orientation_only_app1(orientation: int, little: bool = True) -> bytes:
    """APP1 tối giản đúng như mong đợi sau khi tước: chỉ còn thẻ Orientation."""
    order = "little" if little else "big"
    tiff = (b"II" if little else b"MM")
    tiff += (0x002A).to_bytes(2, order) + (8).to_bytes(4, order)
    tiff += (1).to_bytes(2, order)
    tiff += (0x0112).to_bytes(2, order) + (3).to_bytes(2, order) + (1).to_bytes(4, order)
    tiff += orientation.to_bytes(2, order) + b"\x00\x00" + (0).to_bytes(4, order)
    payload = b"Exif\x00\x00" + tiff
    return b"\xff\xe1" + (len(payload) + 2).to_bytes(2, "big") + payload


def _segment(marker: int, payload: bytes) -> bytes:
    return bytes([0xFF, marker]) + (len(payload) + 2).to_bytes(2, "big") + payload


def _png_chunk(kind: bytes, payload: bytes) -> bytes:
    return (
        len(payload).to_bytes(4, "big")
        + kind
        + payload
        + zlib.crc32(kind + payload).to_bytes(4, "big")
    )


PNG_SIG = b"\x89PNG\r\n\x1a\n"
PNG_IHDR = _png_chunk(b"IHDR", (1).to_bytes(4, "big") + (1).to_bytes(4, "big") + bytes([8, 6, 0, 0, 0]))
PNG_IDAT = _png_chunk(b"IDAT", b"\x78\x9c\x63\x00\x01\x00\x00\x05\x00\x01")
PNG_IEND = _png_chunk(b"IEND", b"")


def _webp_chunk(kind: bytes, payload: bytes) -> bytes:
    return kind + len(payload).to_bytes(4, "little") + payload + (b"\x00" if len(payload) % 2 else b"")


def _webp_body(flags: int, with_exif: bool) -> bytes:
    chunks = _webp_chunk(b"VP8X", bytes([flags, 0, 0, 0]) + (0).to_bytes(3, "little") + (0).to_bytes(3, "little"))
    chunks += _webp_chunk(b"VP8 ", b"\x00" * 8)
    if with_exif:
        chunks += _webp_chunk(b"EXIF", _exif_app1(6, with_gps=True)[4:])
    return chunks


def _riff(body: bytes) -> bytes:
    return b"RIFF" + (len(body) + 4).to_bytes(4, "little") + b"WEBP" + body


# --- JPEG -----------------------------------------------------------------------------


def test_jpeg_exif_gps_and_comment_are_removed_orientation_kept(client, upload_dir):
    """EXIF có GPS + XMP + COM: tệp lưu chỉ còn APP0, APP1 tối giản và dữ liệu nén."""
    original = (
        b"\xff\xd8"
        + JFIF_APP0
        + _exif_app1(6, with_gps=True)
        + _segment(0xE1, b"http://ns.adobe.com/xap/1.0/\x00GPS 21.0278,105.8342")
        + _segment(0xFE, b"GPS: 21.0278,105.8342")
        + _segment(0xED, b"8BIM\x04\x04\x00\x00\x00\x00\x00\x08")
        + SOS_AND_DATA
    )
    resp, _, _ = _image_message(client, upload_dir, original, filename="anh.jpg")
    assert resp.status_code == 201, resp.get_data(as_text=True)
    stored = _stored(upload_dir)

    assert stored == b"\xff\xd8" + JFIF_APP0 + _orientation_only_app1(6) + SOS_AND_DATA
    assert b"GPS" not in stored
    assert b"8825" not in stored
    assert stored.endswith(SOS_AND_DATA)  # dữ liệu nén không bị đụng


def test_jpeg_big_endian_exif_orientation_is_kept(client, upload_dir):
    """EXIF đầu to (``MM``) vẫn giữ đúng Orientation và bỏ GPS."""
    original = b"\xff\xd8" + JFIF_APP0 + _exif_app1(8, with_gps=True, little=False) + SOS_AND_DATA
    resp, _, _ = _image_message(client, upload_dir, original, filename="anh.jpg")
    assert resp.status_code == 201, resp.get_data(as_text=True)
    stored = _stored(upload_dir)
    assert stored == b"\xff\xd8" + JFIF_APP0 + _orientation_only_app1(8, little=False) + SOS_AND_DATA


def test_jpeg_without_orientation_loses_the_whole_exif(client, upload_dir):
    """EXIF không có thẻ Orientation thì bị bỏ hẳn (không giữ byte nào của khối cũ)."""
    no_orientation = _segment(0xE1, b"Exif\x00\x00MM\x00\x2a" + b"\x00" * 40 + b"GPSDATA")
    original = b"\xff\xd8" + JFIF_APP0 + no_orientation + SOS_AND_DATA
    resp, _, _ = _image_message(client, upload_dir, original, filename="anh.jpg")
    assert resp.status_code == 201, resp.get_data(as_text=True)
    assert _stored(upload_dir) == b"\xff\xd8" + JFIF_APP0 + SOS_AND_DATA


# --- PNG / WEBP -----------------------------------------------------------------------


def test_png_text_and_exif_chunks_are_removed(client, upload_dir):
    """``tEXt``/``eXIf`` bị bỏ; ``IHDR``/``IDAT``/``IEND`` giữ nguyên byte và CRC.

    ``eXIf`` ở đây là TIFF **không có thẻ Orientation** nên đường xử lý là tước metadata
    không giải mã/nén lại (ảnh có Orientation ≠ 1 được xoay rồi ghi lại — xem
    ``tests/test_image_display.py``).
    """
    plain_tiff = b"II*\x00" + (8).to_bytes(4, "little") + (0).to_bytes(2, "little") + (0).to_bytes(4, "little")
    original = (
        PNG_SIG
        + PNG_IHDR
        + _png_chunk(b"tEXt", b"Comment\x00GPS 21.0278,105.8342")
        + _png_chunk(b"eXIf", plain_tiff)
        + PNG_IDAT
        + PNG_IEND
    )
    resp, _, _ = _image_message(client, upload_dir, original, filename="anh.png")
    assert resp.status_code == 201, resp.get_data(as_text=True)
    stored = _stored(upload_dir)
    assert stored == PNG_SIG + PNG_IHDR + PNG_IDAT + PNG_IEND


def test_webp_exif_chunk_and_flag_are_removed(client, upload_dir):
    """Chunk ``EXIF`` bị bỏ, cờ 0x08 trong ``VP8X`` bị xoá, kích thước RIFF được cập nhật."""
    original = _riff(_webp_body(flags=0x08, with_exif=True))
    resp, _, _ = _image_message(client, upload_dir, original, filename="anh.webp")
    assert resp.status_code == 201, resp.get_data(as_text=True)
    stored = _stored(upload_dir)
    assert stored == _riff(_webp_body(flags=0x00, with_exif=False))
    assert b"EXIF" not in stored


# --- giữ nguyên khi không phân tích được ------------------------------------------------


@pytest.mark.parametrize(
    ("content", "filename"),
    [
        (FAKE_PNG, "x.png"),
        (FAKE_JPEG, "x.jpg"),
        (FAKE_GIF, "x.gif"),
        (FAKE_WEBP, "x.webp"),
    ],
)
def test_unparsable_files_are_stored_unchanged(client, upload_dir, content, filename):
    """Tệp không phân tích được ghi **nguyên byte** — việc tước metadata không chặn upload."""
    resp, _, _ = _image_message(client, upload_dir, content, filename=filename)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    assert _stored(upload_dir) == content


# --- /media phục vụ bản đã tước --------------------------------------------------------


def test_media_serves_the_stripped_bytes(client, upload_dir):
    """``GET /media/<id>`` trả đúng bản đã tước: không còn GPS, vẫn còn Orientation."""
    original = b"\xff\xd8" + JFIF_APP0 + _exif_app1(6, with_gps=True) + SOS_AND_DATA
    resp, _, binh = _image_message(client, upload_dir, original, filename="anh.jpg")
    assert resp.status_code == 201, resp.get_data(as_text=True)
    attachment_id = resp.get_json()["message"]["attachment"]["id"]

    served = client.get(f"/media/{attachment_id}")
    assert served.status_code == 200
    assert served.data == _stored(upload_dir)
    assert b"GPS" not in served.data
    assert b"Exif" in served.data and b"8825" not in served.data
    assert binh["id"]  # B là người nhận, không liên quan tới nội dung byte


def test_png_fixture_of_repo_still_round_trips(client, upload_dir):
    """PNG 1×1 thật (không metadata) không bị đổi byte nào."""
    resp, _, _ = _image_message(client, upload_dir, PNG_1X1, filename="x.png")
    assert resp.status_code == 201, resp.get_data(as_text=True)
    assert _stored(upload_dir) == PNG_1X1
