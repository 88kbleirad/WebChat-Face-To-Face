"""Test gửi ảnh trong chat 1-1 (server): kiểm nội dung, quyền, dọn file, tìm kiếm/hộp thư.

Bộ test này phải **đỏ** trước khi có tính năng: chưa có route upload, chưa có bảng
``message_attachments``, chưa có route ``/media/<id>``.

Các khẳng định bám đúng yêu cầu:
- chỉ nhận png/jpeg/webp/gif, kiểm bằng **magic bytes** (đuôi file không có ý nghĩa);
- ``.png`` chứa HTML/SVG/PHP bị từ chối;
- quá 5 MiB -> 413, nhưng route JSON khác vẫn giữ trần 256 KB;
- người lạ / người bị chặn không tải được ảnh (404);
- thiếu CSRF -> 400;
- thu hồi tin thì ảnh 404 và file bị xoá khỏi đĩa;
- ``storage_name`` chứa ``../`` không thoát được thư mục lưu;
- ghi file xong mà DB lỗi thì file bị xoá;
- tin ảnh: sửa, trả lời, tìm kiếm trong hội thoại, hộp thư hiện "📷 Ảnh".
"""

import io
import re
from base64 import b64decode
from pathlib import Path

import pytest

import app as webapp
import db
from conftest import REPO_ROOT, TEST_DB, _admin_connect, be_friends, count_rows, make_user

PASSWORD = "matkhau123"
CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')

# Chỉ cần đúng chữ ký + đệm: server kiểm magic bytes (không có Pillow để decode).
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
GIF = b"GIF89a" + b"\x00" * 64
WEBP = b"RIFF" + b"\x24\x00\x00\x00" + b"WEBP" + b"\x00" * 64
HTML_AS_PNG = b"<html><body><script>alert(1)</script></body></html>"
SVG_AS_PNG = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
PHP_AS_PNG = b"<?php system($_GET['c']); ?>"
# PNG 1x1 thật (dùng cho test trình duyệt, ở đây để chắc chắn chữ ký + nội dung hợp lệ)
PNG_1X1 = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

IMAGE_MAX_BYTES = 5 * 1024 * 1024


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


@pytest.fixture()
def upload_dir(tmp_path, monkeypatch):
    """Thư mục lưu ảnh riêng cho từng test — không ghi vào repo."""
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    return tmp_path


def _csrf(client, path="/"):
    html = client.get(path).get_data(as_text=True)
    match = CSRF_RE.search(html)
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


def _upload(client, peer_id, content=PNG, filename="x.png"):
    return client.post(
        f"/api/messages/{peer_id}/image",
        data={"image": (io.BytesIO(content), filename)},
        headers={"X-CSRF-Token": _csrf(client, "/")},
        content_type="multipart/form-data",
    )


def _attachments(upload_dir) -> list[Path]:
    return [path for path in upload_dir.rglob("*") if path.is_file()]


def test_accepts_known_types_by_content_not_extension(client, upload_dir):
    """png/jpeg/gif/webp nhận theo **nội dung**; tên file do client đặt bị bỏ qua."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    for content, mime, ext in (
        (PNG, "image/png", ".png"),
        (JPEG, "image/jpeg", ".jpg"),
        (GIF, "image/gif", ".gif"),
        (WEBP, "image/webp", ".webp"),
    ):
        resp = _upload(client, binh["id"], content, filename=f"tên người dùng.{ext}")
        assert resp.status_code == 201, resp.get_data(as_text=True)
        payload = resp.get_json()
        assert payload["message"]["body"] == ""
        assert payload["message"]["attachment"]["mime"] == mime
        stored = _attachments(upload_dir)
        assert any(path.suffix == ext for path in stored)
        assert all("tên người dùng" not in path.name for path in stored)


def test_rejects_script_payloads_disguised_as_png(client, upload_dir):
    """``.png`` chứa HTML / SVG / PHP bị từ chối, không để lại file hay tin nhắn."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    before = count_rows("messages")
    for content in (HTML_AS_PNG, SVG_AS_PNG, PHP_AS_PNG):
        resp = _upload(client, binh["id"], content, filename="anh.png")
        assert resp.status_code == 400, resp.get_data(as_text=True)
        assert "ảnh" in resp.get_json()["error"].lower()
    assert _attachments(upload_dir) == []
    assert count_rows("messages") == before


def test_rejects_oversized_upload_but_json_keeps_256kb(client, upload_dir):
    """Ảnh quá 5 MiB -> 413; route JSON khác vẫn bị chặn ở 256 KB."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302

    too_big = PNG + b"0" * IMAGE_MAX_BYTES
    resp = _upload(client, binh["id"], too_big)
    assert resp.status_code == 413
    assert _attachments(upload_dir) == []

    text = client.post(
        f"/api/messages/{binh['id']}",
        json={"body": "x" * (300 * 1024)},
        headers={"X-CSRF-Token": _csrf(client, "/")},
    )
    assert text.status_code == 413, "nới trần cho ảnh không được nới cho route JSON"


def test_stranger_and_blocked_cannot_upload(client, upload_dir):
    """Người lạ (chưa kết bạn) và người bị chặn không gửi được ảnh."""
    an = make_user("a@example.com", "Nguyễn Văn A")
    chi = make_user("c@example.com", "Lê Thị C")
    assert _login(client, "a@example.com").status_code == 302
    assert _upload(client, chi["id"]).status_code == 403
    assert _attachments(upload_dir) == []

    be_friends(an["id"], chi["id"])
    assert db.block_user(chi["id"], an["id"])  # C chặn A
    assert _upload(client, chi["id"]).status_code == 403
    assert _attachments(upload_dir) == []


def test_upload_requires_csrf(client, upload_dir):
    """Thiếu header CSRF -> 400, không ghi file."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    resp = client.post(
        f"/api/messages/{binh['id']}/image",
        data={"image": (io.BytesIO(PNG), "x.png")},
        content_type="multipart/form-data",
    )
    assert resp.status_code == 400
    assert _attachments(upload_dir) == []


def test_media_serves_only_the_two_participants_with_safe_headers(client, upload_dir):
    """A và B tải được; người lạ 404; header chặn script + không cache."""
    an, binh = _pair()
    chi = make_user("c@example.com", "Lê Thị C")
    client_a = webapp.app.test_client()
    client_b = webapp.app.test_client()
    client_c = webapp.app.test_client()
    assert _login(client_a, "a@example.com").status_code == 302
    assert _login(client_b, "b@example.com").status_code == 302
    assert _login(client_c, "c@example.com").status_code == 302
    created = _upload(client_a, binh["id"])
    attachment_id = created.get_json()["message"]["attachment"]["id"]

    for who in (client_a, client_b):
        resp = who.get(f"/media/{attachment_id}")
        assert resp.status_code == 200
        assert resp.headers["Content-Type"].startswith("image/png")
        assert resp.headers["X-Content-Type-Options"] == "nosniff"
        assert resp.headers["Content-Security-Policy"] == "default-src 'none'"
        assert "private" in resp.headers["Cache-Control"]
        assert "no-store" in resp.headers["Cache-Control"]

    assert client_c.get(f"/media/{attachment_id}").status_code == 404
    # B chặn A -> cả hai phía đều mất quyền xem ảnh cũ
    assert db.block_user(binh["id"], an["id"])
    assert client_a.get(f"/media/{attachment_id}").status_code == 404
    assert client_b.get(f"/media/{attachment_id}").status_code == 404


def test_recall_deletes_file_and_media_becomes_404(client, upload_dir):
    """Thu hồi: file bị xoá, ``/media`` 404, JSON không còn ``attachment``."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    created = _upload(client, binh["id"])
    message = created.get_json()["message"]
    attachment_id = message["attachment"]["id"]
    assert _attachments(upload_dir), "phải có file sau khi gửi ảnh"

    # Trang chat dựng bong bóng ở server (macro) cũng phải vẽ ảnh.
    page = client.get(f"/chat/{binh['id']}").get_data(as_text=True)
    assert 'class="msg-image"' in page
    assert f'/media/{attachment_id}"' in page

    resp = client.delete(
        f"/api/messages/{binh['id']}/{message['id']}",
        headers={"X-CSRF-Token": _csrf(client, "/")},
    )
    assert resp.status_code == 200
    recalled = resp.get_json()["message"]
    assert recalled["deleted"] is True
    assert recalled["attachment"] is None
    assert _attachments(upload_dir) == []
    assert client.get(f"/media/{attachment_id}").status_code == 404
    page = client.get(f"/chat/{binh['id']}").get_data(as_text=True)
    assert 'class="msg-image"' not in page
    assert "Tin nhắn đã bị thu hồi" in page


def test_storage_name_cannot_escape_upload_dir(client, upload_dir):
    """Dù DB có tên file chứa ``../``, route /media không đọc ra ngoài thư mục lưu."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    created = _upload(client, binh["id"])
    attachment_id = created.get_json()["message"]["attachment"]["id"]
    secret = upload_dir.parent / "bi-mat.txt"
    secret.write_text("không được đọc", encoding="utf-8")

    with db.connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            "UPDATE message_attachments SET storage_name = %s WHERE message_id = %s",
            ("../../bi-mat.txt", attachment_id),
        )
        conn.commit()

    assert client.get(f"/media/{attachment_id}").status_code == 404


def test_db_failure_after_write_removes_file(client, upload_dir, monkeypatch):
    """Ghi file xong mà giao dịch DB lỗi thì file vừa ghi bị xoá (không rác trên đĩa)."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302

    def boom(*args, **kwargs):
        raise RuntimeError("DB hỏng giữa chừng")

    monkeypatch.setattr(db, "send_image_message", boom, raising=False)
    with pytest.raises(RuntimeError):
        _upload(client, binh["id"])
    assert _attachments(upload_dir) == [], "file mồ côi còn lại sau lỗi DB"
    assert count_rows("messages") == 0


def test_image_message_can_be_edited_but_empty_body_needs_attachment(client, upload_dir):
    """Tin ảnh sửa được; body rỗng hợp lệ khi có ảnh, vẫn bị từ chối với tin chữ."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    image_id = _upload(client, binh["id"]).get_json()["message"]["id"]
    token = _csrf(client, "/")

    resp = client.patch(
        f"/api/messages/{binh['id']}/{image_id}",
        json={"body": "chú thích cho ảnh"},
        headers={"X-CSRF-Token": token},
    )
    assert resp.status_code == 200
    assert resp.get_json()["message"]["body"] == "chú thích cho ảnh"
    assert resp.get_json()["message"]["attachment"] is not None

    resp = client.patch(
        f"/api/messages/{binh['id']}/{image_id}",
        json={"body": ""},
        headers={"X-CSRF-Token": token},
    )
    assert resp.status_code == 200, "tin ảnh được phép có body rỗng"

    text_id = db.send_message(an["id"], binh["id"], "tin chữ")
    resp = client.patch(
        f"/api/messages/{binh['id']}/{text_id}",
        json={"body": ""},
        headers={"X-CSRF-Token": token},
    )
    assert resp.status_code == 400, "tin chữ vẫn không được rỗng"


def test_reply_to_image_message_reports_image(client, upload_dir):
    """Trả lời tin ảnh: quote mang cờ ``has_image`` và body rỗng (không phải 'đã thu hồi')."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    image_id = _upload(client, binh["id"]).get_json()["message"]["id"]

    resp = client.post(
        f"/api/messages/{binh['id']}",
        json={"body": "ảnh đẹp", "reply_to": image_id},
        headers={"X-CSRF-Token": _csrf(client, "/")},
    )
    assert resp.status_code == 201
    reply_to = resp.get_json()["message"]["reply_to"]
    assert reply_to["id"] == image_id
    assert reply_to["body"] == ""
    assert reply_to["has_image"] is True
    assert reply_to["deleted"] is False


def test_search_in_conversation_finds_image_message(client, upload_dir):
    """Tìm "ảnh" trong hội thoại khớp tin chỉ có ảnh (nhãn hiển thị), không chỉ theo body."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    image_id = _upload(client, binh["id"]).get_json()["message"]["id"]
    db.send_message(binh["id"], an["id"], "tin chữ bình thường")

    resp = client.get(
        f"/api/messages/{binh['id']}", query_string={"q": "ảnh", "after": 0}
    )
    assert resp.status_code == 200
    ids = [message["id"] for message in resp.get_json()["messages"]]
    assert image_id in ids
    assert all(
        message["attachment"] is not None or "ảnh" in message["body"].lower()
        for message in resp.get_json()["messages"]
    )


def test_inbox_shows_photo_placeholder_and_recalled_text(client, upload_dir):
    """Hộp thư: tin cuối chỉ có ảnh hiện "📷 Ảnh"; thu hồi thì hiện "đã bị thu hồi"."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    created = _upload(client, binh["id"])
    html = client.get("/inbox").get_data(as_text=True)
    assert "📷 Ảnh" in html

    client.delete(
        f"/api/messages/{binh['id']}/{created.get_json()['message']['id']}",
        headers={"X-CSRF-Token": _csrf(client, "/")},
    )
    html = client.get("/inbox").get_data(as_text=True)
    assert "Tin nhắn đã bị thu hồi" in html
    assert "📷 Ảnh" not in html


def test_migration_004_is_idempotent():
    """Chạy ``migrations/004_message_attachments.sql`` hai lần không lỗi, bảng tồn tại."""
    path = REPO_ROOT / "migrations" / "004_message_attachments.sql"
    assert path.exists(), "thiếu migration 004"
    content = "\n".join(
        line for line in path.read_text(encoding="utf-8").splitlines()
        if not line.strip().startswith("--")
    )
    statements = [stmt.strip() for stmt in content.split(";") if stmt.strip()]
    assert statements
    conn = _admin_connect()
    try:
        cursor = conn.cursor()
        cursor.execute(f"USE {TEST_DB}")
        for _ in range(2):
            for stmt in statements:
                cursor.execute(stmt)
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.TABLES "
            "WHERE table_schema = %s AND table_name = 'message_attachments'",
            (TEST_DB,),
        )
        assert cursor.fetchone()[0] == 1
        cursor.close()
    finally:
        conn.close()