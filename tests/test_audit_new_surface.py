"""Audit bề mặt MỚI: tải ảnh, quyền xem ảnh, tên tệp/thư mục lưu, thu hồi, quyền tài khoản DB.

Mỗi test nêu rõ **mutation** phải làm nó đỏ (đã kiểm chứng trong clone `mktemp -d`, xem báo cáo).
Không sửa code ứng dụng: mọi thứ đi qua HTTP test_client, kiểm CSDL/file bằng tài khoản admin.
"""

from __future__ import annotations

import io
import re
import secrets
from pathlib import Path

import mysql.connector
import pytest

import app as webapp
import db
from conftest import (
    TEST_DB,
    _admin_connection_scope,
    admin_can_create_users,
    be_friends,
    make_user,
)

PASSWORD = "matkhau123"
CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
#: Tên tệp do server sinh: <YYYY>/<MM>/<32 hex>.<đuôi từ magic bytes>
STORAGE_RE = re.compile(r"^\d{4}/\d{2}/[0-9a-f]{32}\.(png|jpg|gif|webp)$")

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64
GIF = b"GIF89a" + b"\x00" * 64
WEBP = b"RIFF" + b"\x24\x00\x00\x00" + b"WEBP" + b"\x00" * 64
HTML_BYTES = b"<html><body><script>alert(1)</script></body></html>"
SVG_BYTES = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
PHP_BYTES = b"<?php system($_GET['c']); ?>"
#: Polyglot: chữ ký PNG hợp lệ + payload HTML/JS phía sau.
POLYGLOT = b"\x89PNG\r\n\x1a\n" + b"<script>alert(document.domain)</script>" + b"\x00" * 32


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


@pytest.fixture()
def upload_dir(tmp_path, monkeypatch):
    """Thư mục lưu riêng cho từng test (ngoài static/, không ghi vào repo)."""
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path / "uploads"))
    return tmp_path / "uploads"


def _csrf(client, path="/"):
    html = client.get(path).get_data(as_text=True)
    match = CSRF_RE.search(html)
    assert match, f"không tìm thấy CSRF token ở {path}"
    return match.group(1)


def _login(client, email):
    return client.post(
        "/login",
        data={"email": email, "password": PASSWORD, "csrf_token": _csrf(client, "/login")},
    )


def _client_as(email):
    """Phiên riêng cho từng người (đăng nhập lại trên client đang có phiên sẽ bị redirect)."""
    fresh = webapp.app.test_client()
    assert _login(fresh, email).status_code == 302, f"đăng nhập {email} thất bại"
    return fresh


def _upload(client, peer_id, content, filename, declared_type="image/png"):
    return client.post(
        f"/api/messages/{peer_id}/image",
        data={"image": (io.BytesIO(content), filename, declared_type)},
        headers={"X-CSRF-Token": _csrf(client, "/")},
        content_type="multipart/form-data",
    )


def _pair():
    an = make_user("audit.a@example.com", "Audit A")
    binh = make_user("audit.b@example.com", "Audit B")
    be_friends(an["id"], binh["id"])
    return an, binh


def _attachment_rows(message_id: int) -> list[dict]:
    with _admin_connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(
            f"SELECT storage_name, mime, byte_size FROM `{TEST_DB}`.message_attachments "
            "WHERE message_id = %s",
            (message_id,),
        )
        return list(cursor.fetchall())


def _files(upload_dir: Path) -> list[Path]:
    return [p for p in upload_dir.rglob("*") if p.is_file()] if upload_dir.exists() else []


def _upload_ok(client, peer_id, content=PNG, filename="x.png", declared_type="image/png") -> dict:
    resp = _upload(client, peer_id, content, filename, declared_type)
    assert resp.status_code == 201, resp.get_data(as_text=True)
    return resp.get_json()["message"]


# --------------------------------------------------------------------------- #
# (a) Tải ảnh: traversal, magic bytes, giả ảnh, trần dung lượng, polyglot
# --------------------------------------------------------------------------- #
def test_client_filename_cannot_escape_upload_dir(client, upload_dir):
    """Tên tệp client không được ảnh hưởng đường dẫn lưu.

    Mutation phải làm đỏ: đổi ``_store_image`` sang ghép tên client (hoặc thêm ``../`` vào
    ``storage_name``) → tệp phải xuất hiện ngoài ``UPLOAD_DIR`` (bị assert bắt).
    """
    _, binh = _pair()
    client = _client_as("audit.a@example.com")
    outside = Path("/tmp") / f"audit-pwned-{secrets.token_hex(4)}.png"

    names = [
        f"../../../../{outside.name}",
        "..\\..\\pwned.png",
        "/tmp/pwned-absolute.png",
        "norm.png",
    ]
    for name in names:
        message = _upload_ok(client, binh["id"], PNG, name)
        rows = _attachment_rows(int(message["id"]))
        assert len(rows) == 1
        stored = rows[0]["storage_name"]
        assert STORAGE_RE.match(stored), f"tên lưu không do server sinh: {stored!r}"
        assert ".." not in stored and not stored.startswith("/")
        assert (upload_dir / stored).is_file(), "tệp không nằm trong UPLOAD_DIR"
        assert not (Path("/tmp") / outside.name).exists()
        assert not (upload_dir.parent / "pwned.png").exists()

    # Không tệp nào rơi ra ngoài thư mục gốc upload
    for path in _files(upload_dir):
        assert path.resolve().is_relative_to(upload_dir.resolve())


@pytest.mark.parametrize(
    "content,filename,declared",
    [
        (HTML_BYTES, "x.png", "image/png"),
        (SVG_BYTES, "x.svg", "image/svg+xml"),
        (PHP_BYTES, "x.php.png", "image/png"),
        (b"", "x.png", "image/png"),
    ],
)
def test_fake_images_rejected_by_magic_bytes(client, upload_dir, content, filename, declared):
    """Đuôi tệp và Content-Type client khai không có giá trị; chữ ký nội dung mới quyết định.

    Mutation phải làm đỏ: cho ``_sniff_image`` tin đuôi tệp/Content-Type → các ca HTML/SVG/PHP
    sẽ được nhận (201) và test đỏ.
    """
    _, binh = _pair()
    client = _client_as("audit.a@example.com")
    resp = _upload(client, binh["id"], content, filename, declared)
    assert resp.status_code != 201, resp.get_data(as_text=True)[:200]
    assert _files(upload_dir) == []
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) FROM `{TEST_DB}`.message_attachments")
        assert int(cursor.fetchone()[0]) == 0


def test_magic_only_header_is_accepted_but_not_executable(client, upload_dir):
    """Quan sát (Info): tệp chỉ có 8 byte chữ ký PNG vẫn được nhận (201) — app chỉ kiểm magic bytes.

    Không phải lỗ hổng thực thi: phục vụ với ``image/png`` + ``nosniff`` + CSP ``default-src 'none'``.
    Test này ghi lại đúng hành vi để báo cáo phân loại, không đòi app phải decode ảnh.
    """
    _, binh = _pair()
    client = _client_as("audit.a@example.com")
    message = _upload_ok(client, binh["id"], PNG[:8], "sig-only.png")
    served = client.get(f"/media/{message['attachment']['id']}")
    assert served.status_code == 200
    assert served.headers["Content-Type"].startswith("image/png")
    assert served.headers["X-Content-Type-Options"] == "nosniff"
    assert served.headers["Content-Security-Policy"] == "default-src 'none'"
    assert served.data == PNG[:8]


def test_real_image_accepted_regardless_of_declared_type(client, upload_dir):
    """Ảnh thật: đuôi/tên/Content-Type sai vẫn nhận, nhưng lưu theo magic bytes.

    Mutation phải làm đỏ: đổi ``_sniff_image`` sang đọc đuôi tệp → ``x.php`` bị từ chối (400).
    """
    _, binh = _pair()
    client = _client_as("audit.a@example.com")
    for content, filename, declared, want_suffix, want_mime in (
        (PNG, "x.php", "application/x-php", ".png", "image/png"),
        (JPEG, "x.txt", "text/plain", ".jpg", "image/jpeg"),
        (GIF, "no-extension", "application/octet-stream", ".gif", "image/gif"),
        (WEBP, "x.png", "image/png", ".webp", "image/webp"),
    ):
        message = _upload_ok(client, binh["id"], content, filename, declared)
        rows = _attachment_rows(int(message["id"]))
        assert len(rows) == 1, rows
        assert rows[0]["mime"] == want_mime, rows
        assert rows[0]["storage_name"].endswith(want_suffix), rows
        assert message["attachment"]["mime"] == want_mime


def test_image_route_allows_more_than_the_json_cap(client, upload_dir):
    """Route ảnh nới trần lên 5 MiB; 4 MiB phải qua được (JSON thường vẫn 256 KB).

    Mutation phải làm đỏ: bỏ ``request.max_content_length = IMAGE_MAX_BYTES`` trong route → 413.
    """
    _, binh = _pair()
    client = _client_as("audit.a@example.com")
    four_mib = PNG + b"\x00" * (4 * 1024 * 1024)
    message = _upload_ok(client, binh["id"], four_mib, "big.png")
    assert _attachment_rows(int(message["id"]))[0]["byte_size"] == len(four_mib)


def test_oversized_image_is_413_and_writes_nothing(client, upload_dir):
    """Vượt 5 MiB: 413 (JSON cho /api/*), không hàng CSDL, không tệp.

    Mutation phải làm đỏ: nâng ``IMAGE_MAX_BYTES`` (VD ×10) → 201 và tệp được ghi.
    """
    _, binh = _pair()
    client = _client_as("audit.a@example.com")
    too_big = PNG + b"\x00" * (5 * 1024 * 1024 + 64 * 1024)
    resp = _upload(client, binh["id"], too_big, "huge.png")
    assert resp.status_code == 413, resp.status_code
    assert resp.get_json() and "error" in resp.get_json()
    assert _files(upload_dir) == []
    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(f"SELECT COUNT(*) FROM `{TEST_DB}`.message_attachments")
        assert int(cursor.fetchone()[0]) == 0


def test_polyglot_png_is_served_unexecutable(client, upload_dir):
    """Polyglot PNG+HTML: nếu nhận thì phục vụ như ảnh, không thực thi (nosniff + CSP riêng).

    Mutation phải làm đỏ: cho ``/media`` trả ``text/html``, hoặc bỏ header nosniff/CSP.
    """
    an, binh = _pair()
    client = _client_as("audit.a@example.com")
    message = _upload_ok(client, binh["id"], POLYGLOT, "poly.png")
    attachment_id = message["attachment"]["id"]

    served = client.get(f"/media/{attachment_id}")
    assert served.status_code == 200
    assert served.headers["Content-Type"].startswith("image/png"), served.headers["Content-Type"]
    assert served.headers["X-Content-Type-Options"] == "nosniff"
    assert served.headers["Content-Security-Policy"] == "default-src 'none'"
    assert "no-store" in served.headers["Cache-Control"]
    assert served.data == POLYGLOT, "nội dung phục vụ không được biến đổi"

    # Người nhận vẫn xem được (đúng hai người), nhưng dưới dạng ảnh
    as_peer = _client_as("audit.b@example.com").get(f"/media/{attachment_id}")
    assert as_peer.status_code == 200 and as_peer.headers["X-Content-Type-Options"] == "nosniff"


# --------------------------------------------------------------------------- #
# (b) Quyền xem ảnh: chỉ hai người, hết bạn/bị chặn thì mất
# --------------------------------------------------------------------------- #
def test_media_is_404_for_everyone_but_the_two_participants(client, upload_dir):
    """Người thứ ba (đã đăng nhập) và khách vãng lai không xem được ảnh của người khác.

    Mutation phải làm đỏ: bỏ kiểm ``user_id not in (user_a_id, user_b_id)`` trong ``message_image``
    → người thứ ba nhận 200.
    """
    an, binh = _pair()
    # C là BẠN của A nhưng không thuộc hội thoại A–B: chỉ phép kiểm "hai người trong hội thoại"
    # mới chặn được C (phép kiểm bạn bè một mình sẽ cho qua). Đây là ca làm M1 đỏ.
    chi_email = "audit.c@example.com"
    chi = make_user(chi_email, "Audit C")
    be_friends(an["id"], chi["id"])
    stranger_email = "audit.d@example.com"
    make_user(stranger_email, "Audit D")

    as_a = _client_as("audit.a@example.com")
    message = _upload_ok(as_a, binh["id"], PNG, "private.png")
    attachment_id = int(message["attachment"]["id"])

    # Người thứ ba: 404, và không dò được id nào khác (bảng rỗng thông tin)
    for email in (chi_email, stranger_email):
        as_x = _client_as(email)
        assert as_x.get(f"/media/{attachment_id}").status_code == 404, email
        for candidate in range(1, 6):
            assert as_x.get(f"/media/{candidate}").status_code == 404, (email, candidate)
    as_c = _client_as(chi_email)
    assert f"/media/{attachment_id}" not in as_c.get("/").get_data(as_text=True)

    # Khách vãng lai: chuyển về /login
    guest = webapp.app.test_client()
    assert guest.get(f"/media/{attachment_id}").status_code == 302

    # Bị chặn: cả hai phía mất quyền (phiên cũ vẫn hợp lệ, chỉ mất quyền xem ảnh)
    assert db.block_user(binh["id"], an["id"])
    assert as_a.get(f"/media/{attachment_id}").status_code == 404
    as_b = _client_as("audit.b@example.com")
    assert as_b.get(f"/media/{attachment_id}").status_code == 404

    # Huỷ kết bạn (bỏ chặn trước): cũng mất quyền
    assert db.unblock_user(binh["id"], an["id"])
    db.remove_friend(an["id"], binh["id"])
    assert as_a.get(f"/media/{attachment_id}").status_code == 404
    assert chi["id"] != an["id"]  # người thứ ba vẫn không liên quan


def test_media_path_variants_do_not_bypass_the_check(client, upload_dir):
    """Biến thể đường dẫn quanh ``/media/<id>`` không phục vụ tệp (không traversal qua static).

    Mutation phải làm đỏ: cho route ``/media`` dùng thẳng tên tệp từ URL (thay vì id rồi tra CSDL).
    """
    _, binh = _pair()
    client = _client_as("audit.a@example.com")
    message = _upload_ok(client, binh["id"], PNG, "path.png")
    attachment_id = message["attachment"]["id"]
    stored = _attachment_rows(int(message["id"]))[0]["storage_name"]

    for path in (
        f"/media/{attachment_id}/",
        "/media/not-a-number",
        "/media/../../etc/passwd",
        f"/static/{stored}",
        f"/static/../uploads/{stored}",
        "/static/../instance/uploads/2026/11/deadbeef.png",
    ):
        resp = client.get(path)
        assert resp.status_code != 200, (path, resp.status_code)
        assert PNG not in resp.data

    # Query string không đổi quyền (vẫn đúng route, vẫn chỉ hai người)
    assert client.get(f"/media/{attachment_id}?x=1").status_code == 200

    # Tệp thật vẫn phục vụ qua đúng route
    assert client.get(f"/media/{attachment_id}").status_code == 200


# --------------------------------------------------------------------------- #
# (c) Tên tệp ngẫu nhiên + thư mục upload không nằm trong static
# --------------------------------------------------------------------------- #
def test_storage_names_are_random_and_not_from_the_client(client, upload_dir):
    """Hai lần tải cùng một tên tệp → hai đường dẫn khác nhau, đều do server sinh.

    Mutation phải làm đỏ: dùng tên client (hoặc hằng số) làm ``storage_name`` → tên trùng nhau.
    """
    _, binh = _pair()
    client = _client_as("audit.a@example.com")
    seen = set()
    for _ in range(3):
        message = _upload_ok(client, binh["id"], PNG, "same-name.png")
        stored = _attachment_rows(int(message["id"]))[0]["storage_name"]
        assert STORAGE_RE.match(stored), stored
        assert "same-name" not in stored
        seen.add(stored)
    assert len(seen) == 3, "tên lưu bị trùng/không ngẫu nhiên"


def test_upload_root_is_outside_static_and_not_served_by_static_route(upload_dir):
    """Gốc upload mặc định nằm ngoài ``static/`` nên web server không bao giờ "chạy" tệp ở đó.

    Mutation phải làm đỏ: đổi ``_upload_root`` về ``static/uploads`` → assert đường dẫn thất bại
    (và tệp sẽ phục vụ được qua ``/static/...`` như một tài liệu).
    """
    static_root = Path(webapp.app.static_folder).resolve()
    default_root = (Path(webapp.app.root_path) / "instance" / "uploads").resolve()
    assert not default_root.is_relative_to(static_root), "gốc upload nằm trong static/"
    assert "instance" in default_root.parts
    assert not (static_root / "uploads").exists()


# --------------------------------------------------------------------------- #
# (d) Thu hồi tin thì tệp bị xoá
# --------------------------------------------------------------------------- #
def test_recall_deletes_the_file_from_disk(client, upload_dir):
    """Thu hồi (DELETE) xoá cả hàng ``message_attachments`` lẫn tệp trên đĩa; /media 404.

    Mutation phải làm đỏ: để ``_api_recall`` không gọi ``_remove_stored_image`` (hoặc cho hàm đó
    trở thành no-op) → tệp còn lại sau khi thu hồi.
    """
    an, binh = _pair()
    client = _client_as("audit.a@example.com")
    message = _upload_ok(client, binh["id"], PNG, "recall.png")
    message_id = int(message["id"])
    stored = _attachment_rows(message_id)[0]["storage_name"]
    target = upload_dir / stored
    assert target.is_file()

    resp = client.delete(
        f"/api/messages/{binh['id']}/{message_id}",
        headers={"X-CSRF-Token": _csrf(client, "/"), "Accept": "application/json"},
    )
    assert resp.status_code in (200, 204), resp.get_data(as_text=True)
    assert not target.exists(), "tệp ảnh vẫn còn sau khi thu hồi"
    assert _attachment_rows(message_id) == []
    assert client.get(f"/media/{message['attachment']['id']}").status_code == 404
    assert an["id"] != binh["id"]


# --------------------------------------------------------------------------- #
# (e) Tài khoản DB của ứng dụng không có quyền ngoài database của nó
# --------------------------------------------------------------------------- #
DENIED_ERRNOS = {1044, 1045, 1142, 1145, 1227, 1370}


def test_app_db_account_has_no_rights_outside_its_database():
    """Tài khoản app (chỉ DML trên webchat_db_test) không đọc/ghi được DB khác, không DDL/GRANT.

    Mutation phải làm đỏ: cấp thêm ``ALL ON *.*`` cho tài khoản app → các assert "bị từ chối" đỏ.
    """
    if not admin_can_create_users():
        pytest.skip("tài khoản admin của máy này không tạo được user (thiếu CREATE USER)")

    other_db = f"webchat_audit_other_{secrets.token_hex(3)}"
    user = f"audit_app_{secrets.token_hex(4)}"
    password = secrets.token_hex(16)
    cfg = db._db_config()

    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(f"CREATE DATABASE `{other_db}` CHARACTER SET utf8mb4")
        cursor.execute(f"CREATE TABLE `{other_db}`.secrets (id INT PRIMARY KEY, body TEXT)")
        cursor.execute(f"INSERT INTO `{other_db}`.secrets VALUES (1, 'du-lieu-khong-lien-quan')")
        cursor.execute(f"CREATE USER '{user}'@'%' IDENTIFIED BY '{password}'")
        cursor.execute(
            f"GRANT SELECT, INSERT, UPDATE, DELETE ON `{TEST_DB}`.* TO '{user}'@'%'"
        )
    try:
        app_conn = mysql.connector.connect(
            host=cfg["host"], port=cfg["port"], user=user, password=password,
            database=TEST_DB, autocommit=True,
        )
        try:
            with app_conn.cursor() as cursor:
                cursor.execute("SELECT COUNT(*) FROM users")  # đọc DB của mình: được
                cursor.fetchone()
                denied = (
                    f"SELECT * FROM `{other_db}`.secrets",
                    f"USE `{other_db}`",
                    "SELECT * FROM mysql.user",
                    "CREATE TABLE audit_probe (id INT)",
                    "DROP TABLE messages",
                    "ALTER TABLE users ADD COLUMN audit_col INT",
                    "CREATE INDEX audit_idx ON messages (id)",
                    "GRANT SELECT ON *.* TO 'someone'@'%'",
                )
                for statement in denied:
                    with pytest.raises(mysql.connector.Error) as excinfo:
                        cursor.execute(statement)
                    assert excinfo.value.errno in DENIED_ERRNOS, (statement, excinfo.value)
                cursor.execute("DELETE FROM message_reactions WHERE 1 = 0")  # DML trong DB mình: được
        finally:
            app_conn.close()
    finally:
        with _admin_connection_scope() as conn, conn.cursor() as cursor:
            cursor.execute(f"DROP USER IF EXISTS '{user}'@'%'")
            cursor.execute(f"DROP DATABASE IF EXISTS `{other_db}`")
