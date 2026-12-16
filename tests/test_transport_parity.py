"""Ma trận quyền giữa hai transport (HTTP và Socket.IO) — test phòng thủ.

Mọi thao tác chat đi qua **cùng một hàm dịch vụ** trong ``services/messaging.py``, nên hai
đường đi phải từ chối giống hệt nhau. File này canh đúng những chỗ dễ lệch:

- người **chưa từng kết bạn**: cả 9 sự kiện ghi của socket *và* mọi route ``/api/*`` bị từ
  chối, không ghi dòng nào vào CSDL, không để lại tệp ảnh;
- **huỷ kết bạn giữa chừng**: quyền bị thu hồi ngay, hai socket đang mở nhận
  ``conversation:closed`` và bị đá khỏi room (giống hệt đường "chặn"), sau đó ghi bằng
  transport nào cũng bị từ chối;
- **ảnh đính kèm** mất quyền xem ngay khi hai người không còn là bạn bè (nhưng dữ liệu cũ
  vẫn nằm nguyên trong CSDL/đĩa — huỷ kết bạn không phải là xoá dữ liệu);
- **người thứ ba** (bạn của người nhận nhưng không thuộc hội thoại) không đánh dấu "đã nhận"
  cho tin của người khác được, còn người nhận thật thì được.

Thu hồi phiên (đăng xuất / đổi mật khẩu) đã có test riêng: ``test_realtime.py``
(``test_logout_kills_open_socket``, ``test_password_change_kills_open_socket``,
``test_stale_session_version_is_rejected``) và ``test_vulnerabilities.py``
(``test_password_change_logs_out_other_sessions``).
"""

import io

import pytest
from conftest import be_friends, count_rows, make_user

import app as webapp
import db
from services import events
from test_images import PNG, _attachments, _upload
from test_realtime import _csrf, _join, _login, _names, _pair

ORIGIN = "http://localhost"  # origin mà Flask test_client dùng
_ABSENT = object()  # "thuộc tính chưa tồn tại" khi chụp trạng thái server dùng chung


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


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


@pytest.fixture()
def upload_dir(tmp_path, monkeypatch):
    """Thư mục lưu ảnh riêng cho từng test — không ghi vào repo."""
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    return tmp_path


#: Chỉ tin đã tạo bằng tầng CSDL (không qua dịch vụ) mới có id để thử sửa/thu hồi/ghim.
SEED_BODY = "tin cũ giữa hai người"


def _socket_writes(peer_id: int, message_id: int) -> list[tuple[str, dict]]:
    """Mọi sự kiện ghi của một hội thoại, payload **hợp lệ về kiểu** (để chỉ còn lại phép
    kiểm quyền là thứ quyết định kết quả)."""
    return [
        ("join", {"peer_id": peer_id}),
        ("send", {"peer_id": peer_id, "body": "xuyên qua tường"}),
        ("edit", {"peer_id": peer_id, "message_id": message_id, "body": "sửa trộm"}),
        ("recall", {"peer_id": peer_id, "message_id": message_id}),
        ("react", {"peer_id": peer_id, "message_id": message_id, "emoji": "👍"}),
        ("pin", {"peer_id": peer_id, "message_id": message_id, "pinned": True}),
        ("read", {"peer_id": peer_id}),
        ("delivered", {"peer_id": peer_id, "message_id": message_id}),
        ("typing", {"peer_id": peer_id}),
    ]


def _http_calls(client, peer_id: int, message_id: int, headers: dict) -> list[tuple[str, object]]:
    """Mọi lời gọi ``/api/*`` của một hội thoại (kể cả upload ảnh)."""
    return [
        ("GET /api/messages", client.get(f"/api/messages/{peer_id}")),
        (
            "POST /api/messages",
            client.post(f"/api/messages/{peer_id}", json={"body": "x"}, headers=headers),
        ),
        (
            "PATCH /api/messages",
            client.patch(
                f"/api/messages/{peer_id}/{message_id}", json={"body": "x"}, headers=headers
            ),
        ),
        ("DELETE /api/messages", client.delete(f"/api/messages/{peer_id}/{message_id}", headers=headers)),
        (
            "PUT /api/messages/reaction",
            client.put(
                f"/api/messages/{peer_id}/{message_id}/reaction",
                json={"emoji": "👍"},
                headers=headers,
            ),
        ),
        (
            "DELETE /api/messages/reaction",
            client.delete(f"/api/messages/{peer_id}/{message_id}/reaction", headers=headers),
        ),
        ("POST /api/messages/pin", client.post(f"/api/messages/{peer_id}/{message_id}/pin", headers=headers)),
        (
            "DELETE /api/messages/pin",
            client.delete(f"/api/messages/{peer_id}/{message_id}/pin", headers=headers),
        ),
        ("POST /api/messages/read", client.post(f"/api/messages/{peer_id}/read", headers=headers)),
        ("POST /api/typing", client.post(f"/api/typing/{peer_id}", headers=headers)),
        (
            "POST /api/messages/image",
            client.post(
                f"/api/messages/{peer_id}/image",
                data={"image": (io.BytesIO(PNG), "x.png")},
                headers=headers,
                content_type="multipart/form-data",
            ),
        ),
    ]


def _assert_nothing_written(expected_messages: int):
    """Đúng ``expected_messages`` tin (dựng bằng tầng CSDL) và **không** dòng nào khác."""
    assert count_rows("messages") == expected_messages
    assert count_rows("message_reactions") == 0
    assert count_rows("chat_states") == 0
    assert count_rows("typing_state") == 0


def test_stranger_is_denied_every_chat_event_over_socket(socket_factory):
    """Chưa kết bạn: cả 9 sự kiện ghi trả ``error``, CSDL không đổi."""
    an = make_user("a@example.com", "Nguyễn Văn An")
    binh = make_user("b@example.com", "Trần Thị Bình")  # chưa kết bạn
    message_id = db.send_message(an["id"], binh["id"], SEED_BODY)

    client_b = webapp.app.test_client()
    assert _login(client_b, "b@example.com").status_code == 302
    sock_b = socket_factory(client_b)

    for event, payload in _socket_writes(an["id"], message_id):
        sock_b.emit(event, payload)
        received = sock_b.get_received()
        assert _names(received) == ["error"], (event, received)

    _assert_nothing_written(expected_messages=1)
    assert db.get_message(message_id)["deleted_at"] is None


def test_stranger_is_denied_every_chat_call_over_http(client, upload_dir):
    """Chưa kết bạn: mọi route ``/api/*`` trả 403, không ghi CSDL, không ghi tệp ảnh."""
    an = make_user("a@example.com", "Nguyễn Văn An")
    binh = make_user("b@example.com", "Trần Thị Bình")
    message_id = db.send_message(an["id"], binh["id"], SEED_BODY)

    assert _login(client, "b@example.com").status_code == 302
    headers = {"X-CSRF-Token": _csrf(client, "/")}

    results = [(name, resp.status_code) for name, resp in _http_calls(client, an["id"], message_id, headers)]
    assert results == [(name, 403) for name, _ in results], results

    _assert_nothing_written(expected_messages=1)
    assert _attachments(upload_dir) == []


def test_unfriend_revokes_both_transports_and_closes_open_conversation(socket_factory):
    """Huỷ kết bạn: hai socket được báo, bị đá khỏi room, và mọi transport bị từ chối."""
    an, binh = _pair()
    client_a = webapp.app.test_client()
    client_b = webapp.app.test_client()
    assert _login(client_a, "a@example.com").status_code == 302
    assert _login(client_b, "b@example.com").status_code == 302
    sock_a = socket_factory(client_a)
    sock_b = socket_factory(client_b)
    assert _names(_join(sock_a, binh["id"])) == ["ready"]
    assert _names(_join(sock_b, an["id"])) == ["ready"]

    # Tín hiệu "đang nhập" đang có phải biến mất khi hết bạn bè (dữ liệu của quan hệ đã
    # kết thúc, không còn đường đọc nào dùng tới).
    sock_a.emit("typing", {"peer_id": binh["id"]})
    sock_a.get_received()  # bỏ sự kiện `typing` phát lại cho chính người gửi
    sock_b.get_received()  # ... và cho người kia
    assert count_rows("typing_state") == 1

    removed = client_a.post(
        f"/friends/{binh['id']}/remove", data={"csrf_token": _csrf(client_a, "/friends")}
    )
    assert removed.status_code == 302
    assert count_rows("typing_state") == 0

    # Cả hai phía được báo và không còn room nào (không nhận sự kiện của hội thoại nữa).
    assert "conversation:closed" in _names(sock_a.get_received())
    assert "conversation:closed" in _names(sock_b.get_received())
    assert events.rooms_of_user(an["id"]) == set()
    assert events.rooms_of_user(binh["id"]) == set()

    # Sau khi huỷ: HTTP và socket đều bị từ chối, không thêm dòng nào, bên kia không nhận gì.
    headers = {"X-CSRF-Token": _csrf(client_a, "/")}
    sent = client_a.post(f"/api/messages/{binh['id']}", json={"body": "sau khi huỷ"}, headers=headers)
    assert sent.status_code == 403

    sock_a.emit("send", {"peer_id": binh["id"], "body": "qua socket"})
    assert _names(sock_a.get_received()) == ["error"]
    assert sock_b.get_received() == []
    _assert_nothing_written(expected_messages=0)


def test_attachment_access_dies_with_the_friendship(client, upload_dir):
    """Ảnh: người trong hội thoại xem được, hết bạn bè thì cả hai phía đều 404.

    Huỷ kết bạn **không** xoá dữ liệu: tin và tệp vẫn nằm nguyên (chỉ quyền truy cập đổi).
    """
    an, binh = _pair()
    client_a = webapp.app.test_client()
    client_b = webapp.app.test_client()
    assert _login(client_a, "a@example.com").status_code == 302
    assert _login(client_b, "b@example.com").status_code == 302

    created = _upload(client_a, binh["id"])
    assert created.status_code == 201
    attachment_id = created.get_json()["message"]["attachment"]["id"]
    assert client_b.get(f"/media/{attachment_id}").status_code == 200

    removed = client_b.post(
        f"/friends/{an['id']}/remove", data={"csrf_token": _csrf(client_b, "/friends")}
    )
    assert removed.status_code == 302

    assert client_a.get(f"/media/{attachment_id}").status_code == 404
    assert client_b.get(f"/media/{attachment_id}").status_code == 404
    # Không có chức năng xoá khi huỷ kết bạn: dữ liệu vẫn còn (kể cả tệp trên đĩa).
    assert count_rows("messages") == 1
    assert count_rows("message_attachments") == 1
    assert _attachments(upload_dir)


def test_third_party_cannot_mark_a_foreign_message_delivered(socket_factory):
    """Người thứ ba (bạn của người nhận) không ghi được mốc "đã nhận" cho hội thoại khác."""
    an, binh = _pair()
    chi = make_user("c@example.com", "Lê Thị Chi")
    be_friends(binh["id"], chi["id"])
    message_id = db.send_message(an["id"], binh["id"], "tin riêng của A và B")

    client_c = webapp.app.test_client()
    assert _login(client_c, "c@example.com").status_code == 302
    sock_c = socket_factory(client_c)
    assert _names(_join(sock_c, binh["id"])) == ["ready"]

    sock_c.emit("delivered", {"peer_id": binh["id"], "message_id": message_id})
    received = sock_c.get_received()
    assert _names(received) == []  # không lỗi (C là bạn của B) nhưng cũng không ghi gì
    assert db.get_message(message_id)["delivered_at"] is None

    # Đối chứng: người nhận thật ack thì mốc được ghi.
    client_b = webapp.app.test_client()
    assert _login(client_b, "b@example.com").status_code == 302
    sock_b = socket_factory(client_b)
    assert _names(_join(sock_b, an["id"])) == ["ready"]
    sock_b.emit("delivered", {"peer_id": an["id"], "message_id": message_id})
    assert db.get_message(message_id)["delivered_at"] is not None
