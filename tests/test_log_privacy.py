"""Log vận hành không được chứa dữ liệu riêng tư (bảo vệ tính riêng tư — test phòng thủ).

Các khẳng định:

1. **Vòng đời bình thường không ghi log ứng dụng nào** — gửi/sửa/thu hồi tin, tìm trong hội
   thoại, gửi ảnh, bị từ chối 403/413: không một bản ghi nào từ logger ``webchat*``. Ai thêm
   ``LOGGER.info("gửi %s", body)`` sẽ làm đỏ test này.
2. **Lỗi hạ tầng có log, nhưng không có mật khẩu** — đối chứng để chắc phép kiểm "không có dữ
   liệu riêng tư" không đúng một cách rỗng: lỗi kết nối MySQL **phải** vào log (host/port/
   user/database), còn mật khẩu thì không.
3. **Đăng nhập sai rồi bị khoá tần suất (429) không ghi email/mật khẩu.**
4. Đường **socket** và đường ``/media/<id>`` cũng không ghi nội dung/nội dung tệp.

Khoảng trống đã biết (không sửa ở đây vì là thay đổi hành vi): log truy cập của reverse proxy /
Werkzeug ghi **URL**, mà tìm trong hội thoại đi bằng ``GET /chat/<peer>?q=<chuỗi>`` — xem mục
"Log vận hành" trong docs/security.md để biết cách cấu hình log bỏ query string.
"""

import logging

import pytest
from conftest import make_user

import app as webapp
import db
from test_images import PNG, _upload
from test_realtime import _csrf, _join, _login, _names, _pair

ORIGIN = "http://localhost"  # origin mà Flask test_client dùng
_ABSENT = object()  # "thuộc tính chưa tồn tại" khi chụp trạng thái server dùng chung

#: Dấu vân tay nhận dạng được nếu chúng rò vào log. Chỉ dùng chữ/số ASCII để phép so khớp
#: ``in`` không phụ thuộc bảng mã.
SENTINEL_BODY = "noi-dung-rieng-tu-7f3a1c"
SENTINEL_QUERY = "truy-van-rieng-tu-21b0dd"
SENTINEL_FILENAME = "ten-tep-rieng-tu-c4d9aa"
SENTINEL_EMAIL = "khong-ton-tai-9be0f1@example.com"
SENTINEL_PASSWORD = "mat-khau-rieng-tu-5a2e77"
SENTINELS = (
    SENTINEL_BODY,
    SENTINEL_QUERY,
    SENTINEL_FILENAME,
    SENTINEL_EMAIL,
    SENTINEL_PASSWORD,
)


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


@pytest.fixture()
def origins():
    """Cho phép đúng một origin trong test, trả lại cấu hình cũ sau khi xong."""
    previous = webapp.app.config.get("SOCKETIO_ALLOWED_ORIGINS")
    webapp.app.config["SOCKETIO_ALLOWED_ORIGINS"] = [ORIGIN]
    yield ORIGIN
    if previous is None:
        webapp.app.config.pop("SOCKETIO_ALLOWED_ORIGINS", None)
    else:
        webapp.app.config["SOCKETIO_ALLOWED_ORIGINS"] = previous


@pytest.fixture()
def socket_factory(origins):
    """``SocketIOTestClient`` mang cookie phiên của một Flask test_client.

    Giống ``test_realtime.py``: ``SocketIOTestClient`` **gắn đè** ``_send_packet`` /
    ``_send_eio_packet`` lên ``realtime.socketio.server`` (đối tượng dùng chung cả tiến
    trình), nên phải trả nguyên trạng khi hết test — không thì socket **thật** mở sau đó
    không nhận được packet chào và handshake treo.
    """
    import realtime  # noqa: PLC0415 — chỉ tồn tại sau khi bật WebSocket
    from flask_socketio import SocketIOTestClient  # noqa: PLC0415

    server = realtime.socketio.server
    saved = {
        name: vars(server).get(name, _ABSENT)
        for name in ("_send_packet", "_send_eio_packet", "async_handlers")
    }
    saved_eio_async = vars(server.eio).get("async_handlers", _ABSENT)

    def make(flask_client=None):
        return SocketIOTestClient(
            webapp.app,
            realtime.socketio,
            headers={"Origin": ORIGIN},
            flask_test_client=flask_client,
        )

    try:
        yield make
    finally:
        for name, value in saved.items():
            if value is _ABSENT:
                vars(server).pop(name, None)  # bỏ ghi đè -> dùng lại phương thức của lớp
            else:
                setattr(server, name, value)
        if saved_eio_async is _ABSENT:
            vars(server.eio).pop("async_handlers", None)
        else:
            server.eio.async_handlers = saved_eio_async


def _application_records(caplog) -> list[str]:
    """Mọi bản ghi từ logger của ứng dụng (``webchat``, ``webchat.db``, ``webchat.media``)."""
    return [f"{r.name}: {r.getMessage()}" for r in caplog.records if r.name.startswith("webchat")]


def _leaked(caplog) -> list[str]:
    """Những dấu vân tay riêng tư xuất hiện trong **toàn bộ** log bắt được."""
    return [sentinel for sentinel in SENTINELS if sentinel in caplog.text]


def test_user_flow_writes_no_application_log_records(client, upload_dir, caplog):
    """Gửi/sửa/thu hồi/tìm kiếm/gửi ảnh + 403/413: không bản ghi ``webchat*`` nào."""
    _an, binh = _pair()
    stranger = make_user("c@example.com", "Lê Thị Chi")
    assert _login(client, "a@example.com").status_code == 302
    headers = {"X-CSRF-Token": _csrf(client, "/")}

    with caplog.at_level(logging.DEBUG):
        created = client.post(
            f"/api/messages/{binh['id']}", json={"body": SENTINEL_BODY}, headers=headers
        )
        assert created.status_code == 201
        message_id = created.get_json()["message"]["id"]

        edited = client.patch(
            f"/api/messages/{binh['id']}/{message_id}",
            json={"body": SENTINEL_BODY + "-sua"},
            headers=headers,
        )
        assert edited.status_code == 200

        # Tìm trong hội thoại: chuỗi tìm kiếm đi qua URL (query string).
        assert client.get(f"/chat/{binh['id']}?q={SENTINEL_QUERY}").status_code == 200

        # Tên tệp do client đặt đi qua phần bao multipart.
        assert _upload(client, binh["id"], filename=f"{SENTINEL_FILENAME}.png").status_code == 201

        # Lỗi có kiểm soát: 403 (người lạ) và 413 (thân quá lớn — dấu vân tay cũng nằm
        # trong thân bị từ chối).
        denied = client.post(
            f"/api/messages/{stranger['id']}", json={"body": SENTINEL_BODY}, headers=headers
        )
        assert denied.status_code == 403
        too_big = client.post(
            f"/api/messages/{binh['id']}",
            json={"body": SENTINEL_BODY + "x" * (300 * 1024)},
            headers=headers,
        )
        assert too_big.status_code == 413

        recalled = client.delete(f"/api/messages/{binh['id']}/{message_id}", headers=headers)
        assert recalled.status_code == 200

    assert _application_records(caplog) == []
    assert _leaked(caplog) == []


def test_connection_failure_is_logged_without_the_password(monkeypatch, caplog):
    """Đối chứng: log lỗi kết nối **có** chi tiết hạ tầng nhưng **không** có mật khẩu."""
    monkeypatch.setenv("DB_PORT", "3999")
    monkeypatch.setenv("DB_PASSWORD", SENTINEL_PASSWORD)

    with caplog.at_level(logging.WARNING, logger="webchat.db"):
        with pytest.raises(db.DatabaseConnectionError):
            db.get_connection()

    logged = "\n".join(record.getMessage() for record in caplog.records)
    assert "3999" in logged  # bắt được log thật -> phép kiểm bên dưới không rỗng
    assert SENTINEL_PASSWORD not in logged
    assert SENTINEL_PASSWORD not in caplog.text


def test_wrong_password_and_lockout_log_nothing_about_credentials(client, caplog):
    """8 lần sai (401) rồi bị chặn (429): email/mật khẩu không vào log."""
    make_user("an@example.com", "Nguyễn Văn An")
    attempt = {"email": SENTINEL_EMAIL, "password": SENTINEL_PASSWORD}

    with caplog.at_level(logging.DEBUG):
        for _ in range(webapp.LOGIN_ATTEMPTS_PER_KEY):
            token = _csrf(client, "/login")
            rejected = client.post("/login", data={**attempt, "csrf_token": token})
            assert rejected.status_code == 401

        token = _csrf(client, "/login")
        blocked = client.post("/login", data={**attempt, "csrf_token": token})

    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) >= 1
    assert _application_records(caplog) == []
    assert SENTINEL_EMAIL not in caplog.text
    assert SENTINEL_PASSWORD not in caplog.text


def test_socket_flow_does_not_log_message_content(socket_factory, caplog):
    """Đường socket cũng vậy: gửi/sửa/thu hồi qua WebSocket không ghi log nội dung."""
    _an, binh = _pair()
    client_a = webapp.app.test_client()
    assert _login(client_a, "a@example.com").status_code == 302
    sock_a = socket_factory(client_a)

    with caplog.at_level(logging.DEBUG):
        assert _names(_join(sock_a, binh["id"])) == ["ready"]
        sock_a.emit("send", {"peer_id": binh["id"], "body": SENTINEL_BODY})
        # Tin phát lại cho chính người gửi là nguồn id duy nhất cần cho sửa/thu hồi.
        broadcast = [e for e in sock_a.get_received() if e["name"] == "message:new"]
        assert broadcast, "tin gửi qua socket phải được phát lại"
        message_id = broadcast[-1]["args"][0]["message"]["id"]

        sock_a.emit(
            "edit",
            {"peer_id": binh["id"], "message_id": message_id, "body": SENTINEL_BODY + "-sua"},
        )
        assert "message:updated" in _names(sock_a.get_received())
        sock_a.emit("recall", {"peer_id": binh["id"], "message_id": message_id})
        assert "message:updated" in _names(sock_a.get_received())

    assert db.get_message(message_id)["deleted_at"] is not None
    assert _application_records(caplog) == []
    assert SENTINEL_BODY not in caplog.text


def test_image_upload_does_not_log_the_client_supplied_filename(upload_dir, caplog):
    """Tên tệp do client đặt (chuỗi riêng tư của người dùng) không vào log."""
    an, binh = _pair()
    client_a = webapp.app.test_client()
    assert _login(client_a, "a@example.com").status_code == 302

    with caplog.at_level(logging.DEBUG):
        uploaded = _upload(client_a, binh["id"], content=PNG, filename=f"{SENTINEL_FILENAME}.png")
        assert uploaded.status_code == 201

    assert _application_records(caplog) == []
    assert SENTINEL_FILENAME not in caplog.text


def test_media_lookup_writes_no_application_log_records(caplog):
    """``/media/<id>`` (kể cả id không tồn tại) không ghi log."""
    make_user("c@example.com", "Lê Thị Chi")
    client_c = webapp.app.test_client()
    assert _login(client_c, "c@example.com").status_code == 302

    with caplog.at_level(logging.DEBUG):
        assert client_c.get("/media/424242").status_code == 404

    assert _application_records(caplog) == []
