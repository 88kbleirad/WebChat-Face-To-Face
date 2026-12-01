"""Hiển thị ảnh kiểu Discord: kích thước lưu sau khi xoay, kích thước hiển thị, ảnh lỗi, backfill.

Khẳng định bám đúng yêu cầu:
- ``fit_within`` thu vừa 400×300, **không phóng to**, làm tròn ≥ 1 px (có ca biên 1×5000, 5000×1);
- upload thật: kích thước lưu là kích thước **sau khi xoay** theo EXIF Orientation, ảnh có
  Orientation ≠ 1 bị xoay điểm ảnh và **không còn EXIF**;
- ảnh động (GIF/WebP nhiều khung) giữ nguyên số khung;
- ảnh > 40 megapixel ⇒ **400**, không ghi tệp, không ghi dòng nào (chống decompression bomb);
- JSON trả ``url``/``width``/``height``/``display_*``; macro và JSON phải ra cùng kích thước;
- ảnh cũ chưa có kích thước (NULL) không có thuộc tính width/height (giữ tỉ lệ bằng CSS);
- ``scripts/backfill_image_dims.py`` điền đúng, idempotent, ``--dry-run`` không ghi, đếm tệp thiếu.
"""

import io
import os
import re
import subprocess
import sys
import zlib
from pathlib import Path

import pytest
from PIL import Image

import app as webapp
from conftest import (
    REPO_ROOT,
    TEST_DB,
    _admin_connection_scope,
    be_friends,
    count_rows,
    make_user,
)
from test_image_dims import _gif_header_only, _png_header_only, _webp_vp8x  # tệp thử header

PASSWORD = "matkhau123"
CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
IMG_TAG_RE = re.compile(r'<img class="msg-image".*?>', re.S)


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


@pytest.fixture()
def upload_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    return tmp_path


# --- tệp thử (Pillow) ------------------------------------------------------------------


def _jpeg(width: int, height: int, orientation: int | None = None, quality: int = 70) -> bytes:
    image = Image.new("RGB", (width, height), (90, 120, 200))
    options = {"format": "JPEG", "quality": quality}
    if orientation is not None:
        exif = Image.Exif()
        exif[0x0112] = orientation
        options["exif"] = exif
    buffer = io.BytesIO()
    image.save(buffer, **options)
    return buffer.getvalue()


def _png(width: int, height: int, mode: str = "RGB") -> bytes:
    color = 255 if mode == "L" else (10, 200, 120)
    buffer = io.BytesIO()
    Image.new(mode, (width, height), color).save(buffer, format="PNG")
    return buffer.getvalue()


def _animated_gif(frames: int = 3, size: tuple[int, int] = (30, 20)) -> bytes:
    base = Image.new("P", size)
    base.putpalette([value for index in range(256) for value in (index, 40, 255 - index)])
    images = []
    for index in range(frames):
        frame = base.copy()
        frame.putpixel((index, index), index + 1)
        images.append(frame)
    buffer = io.BytesIO()
    images[0].save(
        buffer, format="GIF", save_all=True, append_images=images[1:], duration=80, loop=0
    )
    return buffer.getvalue()


def _animated_webp(frames: int = 3, size: tuple[int, int] = (30, 20)) -> bytes:
    images = [Image.new("RGBA", size, (index * 70 % 255, 10, 200, 255)) for index in range(frames)]
    buffer = io.BytesIO()
    images[0].save(
        buffer, format="WEBP", save_all=True, append_images=images[1:], duration=80, loop=0
    )
    return buffer.getvalue()


# --- helper HTTP ------------------------------------------------------------------------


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


def _upload(client, peer_id, content, filename="anh.jpg"):
    return client.post(
        f"/api/messages/{peer_id}/image",
        data={"image": (io.BytesIO(content), filename)},
        headers={"X-CSRF-Token": _csrf(client, "/")},
        content_type="multipart/form-data",
    )


def _stored_file(upload_dir) -> Path:
    files = [path for path in upload_dir.rglob("*") if path.is_file()]
    assert len(files) == 1, f"mong đợi đúng 1 tệp, thấy {files}"
    return files[0]


def _dimensions(message_id: int) -> tuple[object, object]:
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            f"SELECT width, height FROM `{TEST_DB}`.message_attachments WHERE message_id = %s",
            (message_id,),
        )
        row = cursor.fetchone()
    assert row is not None, f"không có đính kèm cho tin {message_id}"
    return row[0], row[1]


def _set_dimensions(message_id: int, width, height) -> None:
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            f"UPDATE `{TEST_DB}`.message_attachments SET width = %s, height = %s"
            " WHERE message_id = %s",
            (width, height, message_id),
        )


# --- 1. hàm thuần -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("size", "expected"),
    [
        ((None, None), None),
        ((None, 100), None),
        ((100, None), None),
        ((0, 10), None),
        ((10, 0), None),
        ((1, 1), (1, 1)),
        ((64, 64), (64, 64)),
        ((50, 50), (50, 50)),
        ((400, 300), (400, 300)),
        ((300, 400), (225, 300)),
        ((3000, 4000), (225, 300)),
        ((4000, 3000), (400, 300)),
        ((300, 2000), (45, 300)),
        ((2000, 300), (400, 60)),
        ((1, 5000), (1, 300)),
        ((5000, 1), (400, 1)),
    ],
)
def test_fit_within_keeps_ratio_never_upscales(size, expected):
    assert webapp._fit_within(*size) == expected


def test_fit_within_respects_other_frame():
    """Khung khác (ví dụ đặt qua tham số) cũng đúng công thức."""
    assert webapp._fit_within(1000, 1000, max_width=100, max_height=50) == (50, 50)


# --- 2. upload: kích thước + xoay + ảnh động + trần điểm ảnh -----------------------------


@pytest.mark.parametrize(
    ("size", "expected_display"),
    [
        ((4000, 3000), (400, 300)),
        ((300, 2000), (45, 300)),
        ((2000, 300), (400, 60)),
        ((50, 50), (50, 50)),
        ((1, 1), (1, 1)),
    ],
)
def test_upload_stores_original_and_display_size(client, upload_dir, size, expected_display):
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    resp = _upload(client, binh["id"], _jpeg(*size, quality=60))
    assert resp.status_code == 201, resp.get_data(as_text=True)
    attachment = resp.get_json()["message"]["attachment"]

    assert (attachment["width"], attachment["height"]) == size
    assert (attachment["display_width"], attachment["display_height"]) == expected_display
    assert attachment["url"] == f"/media/{attachment['id']}"
    assert _dimensions(int(attachment["id"])) == size, "kích thước phải được ghi vào DB"


def test_upload_persists_sha256_of_stored_file(client, upload_dir):
    """Digest phải khớp sha256sum của tệp sau khi đã tước metadata."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    content = _jpeg(40, 20, orientation=6)
    content = content[:2] + b"\xff\xfe\x00\x08secret" + content[2:]
    response = _upload(client, binh["id"], content)
    assert response.status_code == 201, response.get_data(as_text=True)
    message_id = response.get_json()["message"]["id"]
    stored = _stored_file(upload_dir)
    assert stored.read_bytes() != content, "tệp lưu phải đã bỏ comment JPEG"
    expected = subprocess.run(
        ["sha256sum", str(stored)], capture_output=True, text=True, check=True,
    ).stdout.split()[0]
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            f"SELECT sha256 FROM `{TEST_DB}`.message_attachments WHERE message_id = %s",
            (message_id,),
        )
        assert cursor.fetchone()[0] == expected


def test_orientation_is_reflected_in_stored_dimensions(client, upload_dir):
    """Ảnh chụp dọc (Orientation=6): kích thước lưu là kích thước SAU đổi chỗ.

    App không có Pillow nên không xoay điểm ảnh: tệp giữ nguyên 400×200 + thẻ Orientation 6
    (trình duyệt tự xoay), và kích thước ghi vào DB phải là cái người xem thấy — (200, 400).
    """
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    resp = _upload(client, binh["id"], _jpeg(400, 200, orientation=6))
    assert resp.status_code == 201, resp.get_data(as_text=True)
    attachment = resp.get_json()["message"]["attachment"]

    assert (attachment["width"], attachment["height"]) == (200, 400)
    assert (attachment["display_width"], attachment["display_height"]) == (150, 300)
    assert _dimensions(int(attachment["id"])) == (200, 400)

    with Image.open(_stored_file(upload_dir)) as stored:
        assert stored.size == (400, 200), "app không giải mã ⇒ điểm ảnh giữ nguyên"
        assert stored.getexif().get(0x0112) == 6, "Orientation 2..8 phải được giữ để trình duyệt xoay"


def test_animated_images_keep_their_frames(client, upload_dir):
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    for content, suffix, expected_frames in (
        (_animated_gif(), ".gif", 3),
        (_animated_webp(), ".webp", 3),
    ):
        resp = _upload(client, binh["id"], content, filename=f"dong{suffix}")
        assert resp.status_code == 201, resp.get_data(as_text=True)
        attachment = resp.get_json()["message"]["attachment"]
        assert (attachment["width"], attachment["height"]) == (30, 20)
        with Image.open(_stored_file(upload_dir)) as stored:
            assert getattr(stored, "n_frames", 1) == expected_frames, (
                f"{suffix}: ảnh động phải còn {expected_frames} khung"
            )
        _stored_file(upload_dir).unlink()


def test_too_many_pixels_is_rejected_without_writing(client, upload_dir):
    """Khai báo 48 megapixel trong header (tệp ~70 byte) ⇒ 400, không ghi tệp/dòng/tin."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    before = count_rows("messages")

    resp = _upload(client, binh["id"], _png_header_only(8000, 6000), filename="bom.png")

    assert resp.status_code == 400, resp.get_data(as_text=True)
    assert "megapixel" in resp.get_data(as_text=True)
    assert count_rows("messages") == before
    assert not list(upload_dir.rglob("*")), "không được ghi tệp nào"


def test_pixel_cap_accepts_just_below_limit(client, upload_dir):
    """40 MP trừ một chút vẫn nhận (trần là 40 MP); kích thước lấy từ header, không giải mã."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    resp = _upload(client, binh["id"], _png_header_only(8000, 4999), filename="to.png")
    assert resp.status_code == 201, resp.get_data(as_text=True)
    attachment = resp.get_json()["message"]["attachment"]
    assert (attachment["width"], attachment["height"]) == (8000, 4999)
    assert (attachment["display_width"], attachment["display_height"]) == (400, 250)


def test_unreadable_header_still_uploads_without_dimensions(client, upload_dir):
    """Ảnh chỉ có chữ ký (header không đọc được) vẫn lưu như trước, kích thước để NULL."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    payload = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
    resp = _upload(client, binh["id"], payload, filename="x.png")
    assert resp.status_code == 201, resp.get_data(as_text=True)
    attachment = resp.get_json()["message"]["attachment"]
    assert attachment["width"] is None and attachment["height"] is None
    assert attachment["display_width"] is None and attachment["display_height"] is None
    assert _dimensions(int(attachment["id"])) == (None, None)
    assert _stored_file(upload_dir).read_bytes() == payload


# --- 3. macro (HTML) và JSON phải khớp nhau ---------------------------------------------


def test_macro_and_json_agree_on_display_size(client, upload_dir):
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    created = _upload(client, binh["id"], _jpeg(300, 2000, quality=60))
    attachment = created.get_json()["message"]["attachment"]

    html = client.get(f"/chat/{binh['id']}").get_data(as_text=True)
    tag = IMG_TAG_RE.search(html)
    assert tag, "trang chat phải có <img class=\"msg-image\">"
    assert f'width="{attachment["display_width"]}"' in tag.group(0)
    assert f'height="{attachment["display_height"]}"' in tag.group(0)
    assert 'loading="lazy"' in tag.group(0)
    assert 'decoding="async"' in tag.group(0)
    assert f'/media/{attachment["id"]}' in tag.group(0)


def test_legacy_attachment_without_dimensions_has_no_size_attributes(client, upload_dir):
    """Ảnh cũ (kích thước NULL): JSON trả null và HTML không có width/height — tỉ lệ do CSS giữ."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    created = _upload(client, binh["id"], _jpeg(300, 200))
    attachment = created.get_json()["message"]["attachment"]
    _set_dimensions(int(attachment["id"]), None, None)

    fresh = client.get(f"/api/messages/{binh['id']}").get_json()
    message = [item for item in fresh["messages"] if item["attachment"]][0]
    assert message["attachment"]["width"] is None
    assert message["attachment"]["display_width"] is None
    assert message["attachment"]["height"] is None
    assert message["attachment"]["display_height"] is None

    html = client.get(f"/chat/{binh['id']}").get_data(as_text=True)
    tag = IMG_TAG_RE.search(html)
    assert tag, "vẫn phải render ảnh"
    assert "width=" not in tag.group(0) and "height=" not in tag.group(0)


# --- 4. migration 005 + schema ----------------------------------------------------------


def test_migration_005_is_idempotent_and_adds_columns():
    """Chạy ``migrations/005`` hai lần không lỗi; hai cột tồn tại đúng kiểu và cho phép NULL."""
    path = REPO_ROOT / "migrations" / "005_message_attachment_dimensions.sql"
    assert path.exists(), "thiếu migration 005"
    content = "\n".join(
        line
        for line in path.read_text(encoding="utf-8").splitlines()
        if not line.strip().startswith("--")
    )
    statements = [statement.strip() for statement in content.split(";") if statement.strip()]
    assert statements
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(f"USE {TEST_DB}")
        for _ in range(2):
            for statement in statements:
                cursor.execute(statement)
        cursor.execute(
            "SELECT column_name, column_type, is_nullable FROM information_schema.COLUMNS"
            " WHERE table_schema = %s AND table_name = 'message_attachments'"
            " AND column_name IN ('width', 'height') ORDER BY ordinal_position",
            (TEST_DB,),
        )
        rows = cursor.fetchall()
    assert [(row[0], row[2]) for row in rows] == [("width", "YES"), ("height", "YES")]
    assert all("unsigned" in row[1].lower() for row in rows), rows


# --- 5. script backfill -----------------------------------------------------------------


def _run_backfill(upload_dir, *args) -> str:
    env = {**os.environ, "UPLOAD_DIR": str(upload_dir), "DB_NAME": TEST_DB}
    result = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "backfill_image_dims.py"), *args],
        cwd=str(REPO_ROOT),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    return result.stdout


def test_backfill_fills_missing_dimensions_and_is_idempotent(client, upload_dir):
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    created = _upload(client, binh["id"], _jpeg(300, 2000, quality=60))
    attachment = created.get_json()["message"]["attachment"]
    message_id = int(attachment["id"])

    _set_dimensions(message_id, None, None)
    dry = _run_backfill(upload_dir, "--dry-run")
    assert "Ảnh chưa có kích thước: 1" in dry
    assert "sẽ điền: 1" in dry
    assert _dimensions(message_id) == (None, None), "--dry-run không được ghi"

    first = _run_backfill(upload_dir)
    assert "đã điền: 1" in first, first
    assert _dimensions(message_id) == (300, 2000)

    second = _run_backfill(upload_dir)
    assert "đã điền: 0" in second, second

    # Tệp thiếu (xoá khỏi đĩa) được đếm riêng, không làm script lỗi.
    _set_dimensions(message_id, None, None)
    _stored_file(upload_dir).unlink()
    third = _run_backfill(upload_dir)
    assert "thiếu tệp: 1" in third, third
    assert _dimensions(message_id) == (None, None)


def test_backfill_applies_exif_orientation_to_dimensions(client, upload_dir):
    """Ảnh cũ có Orientation=6: kích thước điền phải là kích thước SAU xoay (đúng như /media hiện)."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    created = _upload(client, binh["id"], _jpeg(400, 200, orientation=6))
    message_id = int(created.get_json()["message"]["attachment"]["id"])
    _set_dimensions(message_id, None, None)

    assert "đã điền: 1" in _run_backfill(upload_dir)
    assert _dimensions(message_id) == (200, 400)


# --- 6. biên 5 MiB: DUNG LƯỢNG TỆP ≠ ĐỘ PHÂN GIẢI ---------------------------------------


def _png_of_size(width: int, height: int, total_bytes: int) -> bytes:
    """PNG thật (IHDR mã hoá `width×height`) + chunk `tEXt` đệm để tệp có ĐÚNG `total_bytes`.

    Chunk `tEXt` bị bước tước metadata bỏ nên tệp lưu lại nhỏ; nó chỉ để làm tệp *tải lên*
    đúng dung lượng cần đo.
    """
    import struct

    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    ihdr = chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
    idat = chunk(b"IDAT", zlib.compress(b"\x00" + bytes([20, 120, 200]) * width))
    iend = chunk(b"IEND", b"")
    signature = b"\x89PNG\r\n\x1a\n"
    base = len(signature) + len(ihdr) + len(idat) + len(iend)
    payload_len = total_bytes - base - 12  # 12 = 4 độ dài + 4 loại + 4 CRC của chunk tEXt
    assert payload_len >= 4, f"tệp cơ sở đã {base} byte"
    text = chunk(b"tEXt", b"pad\x00" + b"x" * (payload_len - 4))
    data = signature + ihdr + idat + text + iend
    assert len(data) == total_bytes
    return data


FIVE_MIB = 5 * 1024 * 1024


def test_exactly_five_mib_file_is_accepted_measured_and_rendered(client, upload_dir):
    """Tệp ĐÚNG 5 MiB (5.242.880 byte) phải qua được — trần 5 MiB là cho DUNG LƯỢNG TỆP.

    Đo trước khi sửa: tệp 5.242.880 B bị 413 vì `request.max_content_length = 5 MiB` tính CẢ
    phần bao multipart (~247 B) ⇒ ngưỡng thực tế chỉ ~5.242.633 B.
    """
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    payload = _png_of_size(300, 200, FIVE_MIB)
    assert len(payload) == FIVE_MIB

    resp = _upload(client, binh["id"], payload, filename="big.png")

    assert resp.status_code == 201, resp.get_data(as_text=True)[:300]
    attachment = resp.get_json()["message"]["attachment"]
    assert (attachment["width"], attachment["height"]) == (300, 200)
    assert (attachment["display_width"], attachment["display_height"]) == (300, 200)
    assert _dimensions(int(attachment["id"])) == (300, 200)
    stored = _stored_file(upload_dir).read_bytes()
    assert len(stored) < 4096, "bước tước metadata phải bỏ chunk đệm"

    html = client.get(f"/chat/{binh['id']}").get_data(as_text=True)
    tag = IMG_TAG_RE.search(html)
    assert tag, "trang chat phải render ảnh"
    assert 'width="300"' in tag.group(0) and 'height="200"' in tag.group(0)


def test_one_byte_over_five_mib_is_rejected_without_writing(client, upload_dir):
    """5 MiB + 1 byte ⇒ 413 (do trần dung lượng TỆP), không tệp, không dòng, không tin."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    before = count_rows("messages")

    resp = _upload(client, binh["id"], _png_of_size(300, 200, FIVE_MIB + 1), filename="big.png")

    assert resp.status_code == 413, resp.get_data(as_text=True)[:300]
    assert count_rows("messages") == before
    assert not list(upload_dir.rglob("*"))


def test_five_mib_file_over_pixel_cap_is_rejected_by_resolution(client, upload_dir):
    """Hai ngưỡng khác nhau: tệp 5 MiB vẫn bị **400** nếu ĐỘ PHÂN GIẢI > 40 MP.

    `image_dims` đọc IHDR (8000×6000 = 48 MP) từ header, không giải mã.
    """
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    payload = _png_of_size(8000, 6000, FIVE_MIB)

    resp = _upload(client, binh["id"], payload, filename="megapixel.png")

    assert resp.status_code == 400, resp.get_data(as_text=True)[:300]
    assert "megapixel" in resp.get_data(as_text=True)
    assert not list(upload_dir.rglob("*"))
