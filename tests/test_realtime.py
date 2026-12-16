"""Test realtime bằng WebSocket (Flask-SocketIO) — dùng ``socketio.test_client``.

Đây là hợp đồng giữa trang chat (JS thuần trong ``templates/chat.html``) và server:
tên sự kiện, payload, và các quy tắc bảo mật (Origin, phiên, bạn bè, chặn).

Bộ test này phải **đỏ** trước khi có ``realtime.py``; sau khi có, nó canh:
- chưa đăng nhập / Origin lạ / thiếu Origin -> không kết nối được;
- người lạ hoặc người đã bị chặn không vào được room và không nhận gì;
- A gửi thì B nhận ngay (không cần polling), sửa/thu hồi/cảm xúc/ghim đều đẩy;
- "đang nhập", "đã xem", "đang hoạt động";
- payload sai kiểu -> sự kiện lỗi, không ghi CSDL, không làm sập kết nối;
- đường polling cũ vẫn nguyên vẹn khi không mở socket.
"""

import re

import pytest
from conftest import be_friends, count_rows, make_user
from werkzeug.security import generate_password_hash

import app as webapp
import db
from services import messaging

PASSWORD = "matkhau123"
ORIGIN = "http://localhost"  # origin mà Flask test_client dùng
FOREIGN_ORIGIN = "https://evil.example"
CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
_ABSENT = object()  # "thuộc tính chưa tồn tại" khi chụp trạng thái server dùng chung


# --------------------------------------------------------------------------- #
# Fixture & helper
# --------------------------------------------------------------------------- #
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
    yield ORIGIN, FOREIGN_ORIGIN
    if previous is None:
        webapp.app.config.pop("SOCKETIO_ALLOWED_ORIGINS", None)
    else:
        webapp.app.config["SOCKETIO_ALLOWED_ORIGINS"] = previous


@pytest.fixture()
def socket_factory(origins):
    """Tạo ``SocketIOTestClient`` mang cookie phiên của một Flask test_client.

    ``SocketIOTestClient`` không chỉ *bắt* packet: nó **gắn đè** ``_send_packet`` /
    ``_send_eio_packet`` lên ``realtime.socketio.server`` (đối tượng dùng chung cho cả
    tiến trình) và tắt ``async_handlers`` để xử lý đồng bộ. Không trả lại nguyên trạng thì
    mọi socket **thật** mở sau đó sẽ không nhận được packet chào: handshake treo, trang chat
    rơi về vòng poll — đúng lỗi làm CI đỏ ở ``tests/test_realtime_browser.py`` (file này chạy
    trước nên để lại patch).
    """
    import realtime  # noqa: PLC0415 — chỉ tồn tại sau khi bật WebSocket
    from flask_socketio import SocketIOTestClient  # noqa: PLC0415

    server = realtime.socketio.server
    saved = {
        name: vars(server).get(name, _ABSENT)
        for name in ("_send_packet", "_send_eio_packet", "async_handlers")
    }
    saved_eio_async = vars(server.eio).get("async_handlers", _ABSENT)

    def make(flask_client=None, origin=ORIGIN):
        headers = {} if origin is None else {"Origin": origin}
        return SocketIOTestClient(
            webapp.app, realtime.socketio, headers=headers, flask_test_client=flask_client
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


def _csrf(client, path):
    html = client.get(path).get_data(as_text=True)
    match = CSRF_RE.search(html)
    assert match, f"không tìm thấy CSRF token khi mở {path}"
    return match.group(1)


def _login(client, email):
    token = _csrf(client, "/login")
    return client.post("/login", data={"email": email, "password": PASSWORD, "csrf_token": token})


def _post(client, path, data):
    return client.post(path, data={**data, "csrf_token": _csrf(client, "/")})


def _pair():
    """Hai người đã là bạn bè."""
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    return an, binh


def _logged_sockets(socket_factory, an, binh):
    """Hai kết nối socket: A và B, đã đăng nhập."""
    client_a = webapp.app.test_client()
    client_b = webapp.app.test_client()
    assert _login(client_a, "a@example.com").status_code == 302
    assert _login(client_b, "b@example.com").status_code == 302
    return socket_factory(client_a), socket_factory(client_b)


def _join(sock, peer_id):
    """Vào room và trả về danh sách sự kiện nhận được (``ready`` hoặc ``error``)."""
    sock.emit("join", {"peer_id": peer_id})
    return sock.get_received()


def _names(events):
    return [event["name"] for event in events]


def _events(sock, name):
    return [event for event in sock.get_received() if event["name"] == name]


def _last(sock, name):
    found = _events(sock, name)
    assert found, f"không nhận được sự kiện {name!r}"
    return found[-1]["args"][0]


def _sent_via_http(client, peer_id, body, reply_to=None):
    payload = {"body": body}
    if reply_to is not None:
        payload["reply_to"] = reply_to
    return client.post(
        f"/api/messages/{peer_id}",
        json=payload,
        headers={"X-CSRF-Token": _csrf(client, f"/chat/{peer_id}")},
    )


# --------------------------------------------------------------------------- #
# Kết nối: phiên, Origin
# --------------------------------------------------------------------------- #
def test_connect_without_session_is_rejected(socket_factory):
    """Không có cookie phiên -> bị từ chối (không có kết nối nào để nhận sự kiện)."""
    sock = socket_factory()
    assert sock.is_connected() is False


def test_connect_with_foreign_origin_is_rejected(socket_factory):
    """Origin khác (kể cả khi có cookie phiên) -> bị từ chối (chống CSWSH)."""
    an = make_user("a@example.com", "Nguyễn Văn A")
    client_a = webapp.app.test_client()
    assert _login(client_a, "a@example.com").status_code == 302

    sock = socket_factory(client_a, origin=FOREIGN_ORIGIN)

    assert sock.is_connected() is False
    assert db.get_user(an["id"]) is not None  # không có tác dụng phụ nào


def test_connect_without_origin_header_is_rejected(socket_factory):
    """Thiếu hẳn header Origin (không phải trình duyệt) -> bị từ chối."""
    make_user("a@example.com", "Nguyễn Văn A")
    client_a = webapp.app.test_client()
    assert _login(client_a, "a@example.com").status_code == 302

    sock = socket_factory(client_a, origin=None)

    assert sock.is_connected() is False


def test_connect_succeeds_for_logged_in_user(socket_factory):
    """Có phiên + Origin hợp lệ -> kết nối được (điều kiện tiên quyết của mọi test dưới)."""
    an, binh = _pair()
    sock_a, _ = _logged_sockets(socket_factory, an, binh)
    assert sock_a.is_connected() is True
    assert "ready" in _names(_join(sock_a, binh["id"]))


def test_stale_session_version_is_rejected(socket_factory):
    """Phiên cũ (đổi mật khẩu ở nơi khác) -> socket bị từ chối như HTTP."""
    an, _ = _pair()
    client_a = webapp.app.test_client()
    assert _login(client_a, "a@example.com").status_code == 302
    db.update_password(an["id"], generate_password_hash("matkhaulamoi123"))  # "nơi khác" -> sv lệch

    sock = socket_factory(client_a)

    assert sock.is_connected() is False


# --------------------------------------------------------------------------- #
# Vào room: chỉ bạn bè
# --------------------------------------------------------------------------- #
def test_stranger_cannot_join_room_or_send(socket_factory):
    """Không phải bạn bè: ``join`` bị từ chối và ``send`` cũng bị chặn."""
    an = make_user("a@example.com", "Nguyễn Văn A")
    chi = make_user("c@example.com", "Lê Thị C")  # chưa kết bạn
    client_a = webapp.app.test_client()
    assert _login(client_a, "a@example.com").status_code == 302
    sock = socket_factory(client_a)

    events = _join(sock, chi["id"])
    assert "ready" not in _names(events)
    joined_errors = [e for e in events if e["name"] == "error"]
    assert joined_errors and joined_errors[0]["args"][0]["error"]

    socket_send = count_rows("messages")
    sock.emit("send", {"peer_id": chi["id"], "body": "xin chào người lạ"})
    assert _last(sock, "error")["error"]
    assert count_rows("messages") == socket_send  # không ghi gì
    assert db.get_friend_request_between(an["id"], chi["id"]) is None


def test_blocked_user_is_evicted_and_loses_realtime(client, socket_factory):
    """Đang chat mà bị chặn: bị đá khỏi room, không nhận thêm gì, không join lại được."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    client_b = webapp.app.test_client()
    assert _login(client_b, "b@example.com").status_code == 302
    sock_a = socket_factory(client)
    sock_b = socket_factory(client_b)
    assert "ready" in _names(_join(sock_a, binh["id"]))
    assert "ready" in _names(_join(sock_b, an["id"]))

    sock_a.emit("send", {"peer_id": binh["id"], "body": "trước khi chặn"})
    assert _last(sock_b, "message:new")["message"]["body"] == "trước khi chặn"

    response = _post(client, f"/users/{binh['id']}/block", {})
    assert response.status_code == 302, response.status_code

    closed = _last(sock_b, "conversation:closed")
    assert closed["reason"] == "blocked"

    sock_a.emit("send", {"peer_id": binh["id"], "body": "sau khi chặn"})
    assert _events(sock_b, "message:new") == []
    assert "ready" not in _names(_join(sock_b, an["id"]))


# --------------------------------------------------------------------------- #
# Tin nhắn: gửi / sửa / thu hồi / cảm xúc / ghim
# --------------------------------------------------------------------------- #
def test_message_reaches_peer_immediately(socket_factory):
    """A gửi qua socket -> B nhận ngay, không cần gọi polling."""
    an, binh = _pair()
    sock_a, sock_b = _logged_sockets(socket_factory, an, binh)
    _join(sock_a, binh["id"])
    _join(sock_b, an["id"])

    sock_a.emit("send", {"peer_id": binh["id"], "body": "chào B"})

    mine = _last(sock_a, "message:new")["message"]  # bản echo cho chính người gửi
    theirs = _last(sock_b, "message:new")["message"]
    assert mine["id"] == theirs["id"]
    assert theirs["body"] == "chào B"
    assert theirs["sender_id"] == an["id"]
    assert set(theirs) >= {
        "id", "sender_id", "body", "created_at_display", "edited", "deleted",
        "pinned", "reply_to", "reactions",
    }
    assert db.get_message(theirs["id"])["body"] == "chào B"


def test_edit_recall_reaction_pin_are_pushed(socket_factory):
    """Sửa / thu hồi / cảm xúc / ghim đều đẩy cập nhật cho đối phương."""
    an, binh = _pair()
    sock_a, sock_b = _logged_sockets(socket_factory, an, binh)
    _join(sock_a, binh["id"])
    _join(sock_b, an["id"])

    sock_a.emit("send", {"peer_id": binh["id"], "body": "bản gốc"})
    message_id = _last(sock_b, "message:new")["message"]["id"]

    sock_a.emit("edit", {"peer_id": binh["id"], "message_id": message_id, "body": "bản sửa"})
    edited = _last(sock_b, "message:updated")["message"]
    assert edited["body"] == "bản sửa" and edited["edited"] is True

    sock_a.emit("react", {"peer_id": binh["id"], "message_id": message_id, "emoji": "👍"})
    reacted = _last(sock_b, "message:updated")["message"]
    assert [r["emoji"] for r in reacted["reactions"]] == ["👍"]

    sock_a.emit("pin", {"peer_id": binh["id"], "message_id": message_id, "pinned": True})
    pinned_event = _last(sock_b, "message:updated")
    assert pinned_event["message"]["pinned"] is True
    assert [item["id"] for item in pinned_event["pinned"]] == [message_id]

    sock_a.emit("recall", {"peer_id": binh["id"], "message_id": message_id})
    recalled = _last(sock_b, "message:updated")
    assert recalled["message"]["deleted"] is True
    assert recalled["message"]["body"] == ""
    assert recalled["pinned"] == []  # thu hồi thì bỏ ghim


def test_typing_read_and_presence_events(socket_factory):
    """"đang nhập", "đã xem" và "đang hoạt động" đi qua socket."""
    an, binh = _pair()
    sock_a, sock_b = _logged_sockets(socket_factory, an, binh)
    _join(sock_a, binh["id"])
    _join(sock_b, an["id"])

    sock_a.emit("typing", {"peer_id": binh["id"]})
    typing = _last(sock_b, "typing")
    assert typing == {"user_id": an["id"], "typing": True}

    sock_a.emit("send", {"peer_id": binh["id"], "body": "đã xem chưa"})
    message_id = _last(sock_a, "message:new")["message"]["id"]
    sock_b.emit("read", {"peer_id": an["id"]})
    read = _last(sock_a, "read")
    assert read["user_id"] == binh["id"]
    assert read["last_read_id"] == message_id

    sock_a.emit("presence", {})
    presence = _last(sock_b, "presence")
    assert presence["user_id"] == an["id"] and presence["online"] is True


# --------------------------------------------------------------------------- #
# Payload sai kiểu: lỗi, không sập, không ghi
# --------------------------------------------------------------------------- #
BAD_PAYLOADS = [
    ("send", {"peer_id": "không-phải-số", "body": "x"}),
    ("send", {"peer_id": "2", "body": "chuỗi số cũng bị từ chối, phải gửi số thật"}),
    ("join", {"peer_id": "2"}),
    ("send", {"body": "thiếu peer_id"}),
    ("send", {"peer_id": None, "body": "x"}),
    ("send", {"peer_id": True, "body": "x"}),
    ("edit", {"peer_id": 1, "message_id": "x", "body": "x"}),
    ("recall", {"peer_id": 1, "message_id": 1.5}),
    ("react", {"peer_id": 1, "message_id": True, "emoji": "👍"}),
    ("pin", {"peer_id": 1, "message_id": 1, "pinned": "có"}),
    ("read", {"peer_id": []}),
    ("typing", {"peer_id": {}}),
]


@pytest.mark.parametrize("event,payload", BAD_PAYLOADS)
def test_bad_payload_is_rejected_without_crash(socket_factory, event, payload):
    """Payload sai kiểu -> sự kiện ``error``, không ghi CSDL, kết nối vẫn sống."""
    an, binh = _pair()
    sock_a, _ = _logged_sockets(socket_factory, an, binh)
    _join(sock_a, binh["id"])

    before = count_rows("messages")
    sock_a.emit(event, payload)
    error = _last(sock_a, "error")

    assert isinstance(error["error"], str) and error["error"]
    assert count_rows("messages") == before
    assert sock_a.is_connected() is True  # không bị ngắt vì payload hỏng

    # kết nối vẫn dùng được bình thường sau đó
    sock_a.emit("send", {"peer_id": binh["id"], "body": "vẫn gửi được"})
    assert _last(sock_a, "message:new")["message"]["body"] == "vẫn gửi được"


@pytest.mark.parametrize("payload", [[1, 2], "chuỗi", 123, True, None])
def test_non_object_payload_is_rejected(socket_factory, payload):
    """Thân không phải object (như ``_json_object`` của HTTP) -> lỗi 400, không 500."""
    an, binh = _pair()
    sock_a, _ = _logged_sockets(socket_factory, an, binh)
    _join(sock_a, binh["id"])

    before = count_rows("messages")
    sock_a.emit("send", payload)

    assert _last(sock_a, "error")["error"]
    assert count_rows("messages") == before


def test_oversized_body_is_rejected_like_http(socket_factory):
    """Thân quá dài (vượt cột TEXT) bị từ chối y như HTTP, không ghi dòng nào."""
    an, binh = _pair()
    sock_a, _ = _logged_sockets(socket_factory, an, binh)
    _join(sock_a, binh["id"])

    before = count_rows("messages")
    sock_a.emit("send", {"peer_id": binh["id"], "body": "x" * (db.MAX_TEXT_BYTES + 1)})

    assert _last(sock_a, "error")["error"]
    assert count_rows("messages") == before


def test_reaction_outside_allowlist_is_rejected(socket_factory):
    """Emoji ngoài ``db.VALID_REACTIONS`` -> lỗi, không tạo dòng cảm xúc."""
    an, binh = _pair()
    sock_a, _ = _logged_sockets(socket_factory, an, binh)
    _join(sock_a, binh["id"])
    sock_a.emit("send", {"peer_id": binh["id"], "body": "tin"})
    message_id = _last(sock_a, "message:new")["message"]["id"]

    before = count_rows("message_reactions")
    sock_a.emit("react", {"peer_id": binh["id"], "message_id": message_id, "emoji": "🚀"})

    assert _last(sock_a, "error")["error"]
    assert count_rows("message_reactions") == before


def test_socket_and_http_share_rate_limit(socket_factory, monkeypatch):
    """Đổi kênh không nhân đôi hạn mức: socket và HTTP dùng chung bộ đếm."""
    an, binh = _pair()
    # Ngưỡng gửi tin nằm ở services.messaging — cùng bộ đếm cho cả hai kênh.
    monkeypatch.setattr(messaging, "SEND_LIMIT", 2)
    client_a = webapp.app.test_client()
    assert _login(client_a, "a@example.com").status_code == 302
    sock_a = socket_factory(client_a)
    _join(sock_a, binh["id"])

    assert _sent_via_http(client_a, binh["id"], "tin 1").status_code == 201
    assert _sent_via_http(client_a, binh["id"], "tin 2").status_code == 201

    sock_a.emit("send", {"peer_id": binh["id"], "body": "tin 3 qua socket"})

    error = _last(sock_a, "error")
    assert "quá nhiều" in error["error"].lower() or "chờ" in error["error"].lower()
    # tin thứ ba bị chặn nên chỉ có 2 dòng trong CSDL
    assert db.count_messages(an["id"], binh["id"]) == 2


# --------------------------------------------------------------------------- #
# Polling cũ vẫn là đường dự phòng
# --------------------------------------------------------------------------- #
def test_http_write_is_broadcast_to_socket_peer(client, socket_factory):
    """Gửi bằng HTTP (đúng đường đi của trang chat) vẫn tới đối phương ngay qua socket.

    Trang chat vẫn ghi tin bằng ``POST /api/messages`` để giữ CSRF và validate; phần
    realtime chỉ lo phát tin — nên đường HTTP **phải** phát sự kiện giống đường socket.
    """
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    client_b = webapp.app.test_client()
    assert _login(client_b, "b@example.com").status_code == 302
    sock_a = socket_factory(client)
    sock_b = socket_factory(client_b)
    assert "ready" in _names(_join(sock_a, binh["id"]))
    assert "ready" in _names(_join(sock_b, an["id"]))

    created = _sent_via_http(client, binh["id"], "gửi bằng HTTP")
    assert created.status_code == 201
    message_id = created.get_json()["message"]["id"]

    assert _last(sock_b, "message:new")["message"]["id"] == message_id
    # Tab của chính người gửi cũng nhận bản echo (JS tự bỏ qua vì đã có cùng data-id)
    assert _last(sock_a, "message:new")["message"]["id"] == message_id


# --------------------------------------------------------------------------- #
# Đăng xuất / đổi mật khẩu: socket cũ phải chết ngay
# --------------------------------------------------------------------------- #
def _logged_pair(socket_factory, an, binh):
    """Hai Flask client + hai socket đã vào room, trả về cả bốn thứ."""
    client_a = webapp.app.test_client()
    client_b = webapp.app.test_client()
    assert _login(client_a, "a@example.com").status_code == 302
    assert _login(client_b, "b@example.com").status_code == 302
    sock_a = socket_factory(client_a)
    sock_b = socket_factory(client_b)
    assert "ready" in _names(_join(sock_a, binh["id"]))
    assert "ready" in _names(_join(sock_b, an["id"]))
    return client_a, client_b, sock_a, sock_b


def test_logout_kills_open_socket(socket_factory):
    """Đăng xuất bằng HTTP ngắt ngay socket đang mở của chính người đó.

    Không ngắt thì tab cũ vẫn nhận tin mới sau khi phiên HTTP đã bị xoá, và mở lại trang
    bằng cùng cookie vẫn thấy hội thoại.
    """
    an, binh = _pair()
    client_a, client_b, sock_a, sock_b = _logged_pair(socket_factory, an, binh)
    from services import events  # noqa: PLC0415 — sổ kết nối socket nằm ở đây

    assert _sent_via_http(client_b, an["id"], "trước khi đăng xuất").status_code == 201
    assert _last(sock_a, "message:new")["message"]["body"] == "trước khi đăng xuất"

    resp = client_a.post("/logout", data={"csrf_token": _csrf(client_a, "/")})
    assert resp.status_code == 302

    # Server đã bỏ socket khỏi sổ và khỏi mọi room: đây là phần có thẩm quyền.
    assert events.rooms_of_user(an["id"]) == set()
    # Transport bị server đóng theo -> client biết và không gửi được gì nữa.
    assert sock_a.is_connected() is False
    with pytest.raises(RuntimeError):
        sock_a.emit("typing", {"peer_id": binh["id"]})
    # Phiên HTTP đã xoá: mở socket mới bằng cookie cũ cũng bị từ chối.
    assert client_a.get(f"/chat/{binh['id']}").status_code == 302
    assert socket_factory(client_a).is_connected() is False
    # Người kia không bị ảnh hưởng.
    assert _sent_via_http(client_b, an["id"], "sau khi A đăng xuất").status_code == 201
    assert _last(sock_b, "message:new")["message"]["body"] == "sau khi A đăng xuất"


def test_password_change_kills_open_socket(socket_factory):
    """Đổi mật khẩu ngắt mọi socket cũ, nhưng phiên vừa đổi vẫn dùng được ngay.

    Đổi mật khẩu nghĩa là "đăng xuất mọi nơi khác": nếu socket cũ sống sót, kẻ đã chiếm
    được phiên vẫn đọc tiếp tin mới sau khi chủ tài khoản đổi mật khẩu.
    """
    an, binh = _pair()
    client_a, _client_b, sock_a, sock_b = _logged_pair(socket_factory, an, binh)
    from services import events  # noqa: PLC0415 — sổ kết nối socket nằm ở đây

    resp = client_a.post(
        "/password",
        data={
            "csrf_token": _csrf(client_a, "/"),
            "current_password": PASSWORD,
            "new_password": "matkhaumoi456",
            "confirm_password": "matkhaumoi456",
        },
    )
    assert resp.status_code == 302

    assert events.rooms_of_user(an["id"]) == set()
    assert sock_a.is_connected() is False
    with pytest.raises(RuntimeError):
        sock_a.emit("typing", {"peer_id": binh["id"]})

    # Phiên vừa đổi nhận ``session_version`` mới nên không bị văng ra.
    assert socket_factory(client_a).is_connected() is True
    # Socket của người khác không liên quan.
    assert sock_b.is_connected() is True


def test_polling_still_works_without_socket(client):
    """Không mở socket: ``GET /api/messages`` vẫn trả tin mới như trước."""
    an, binh = _pair()
    assert _login(client, "a@example.com").status_code == 302
    created = _sent_via_http(client, binh["id"], "tin qua HTTP")
    assert created.status_code == 201

    polled = client.get(f"/api/messages/{binh['id']}?after=0")
    assert polled.status_code == 200
    payload = polled.get_json()
    assert [m["body"] for m in payload["messages"]] == ["tin qua HTTP"]
    assert payload["pinned"] == []
    assert payload["peer_last_read_id"] == 0


# --------------------------------------------------------------------------- #
# Badge tức thời: server đẩy số đếm cho mọi tab của người liên quan
# --------------------------------------------------------------------------- #
def test_badge_pushed_to_every_tab_when_a_message_arrives(socket_factory):
    """B gửi A: **mọi tab** của A nhận ``badge`` số chưa đọc; tab của B thì không."""
    an, binh = _pair()
    sockets_a = []
    for _ in range(2):
        client_a = webapp.app.test_client()
        assert _login(client_a, "a@example.com").status_code == 302
        sock_a = socket_factory(client_a)
        assert "ready" in _names(_join(sock_a, binh["id"]))
        sockets_a.append(sock_a)

    client_b = webapp.app.test_client()
    assert _login(client_b, "b@example.com").status_code == 302
    sock_b = socket_factory(client_b)
    assert "ready" in _names(_join(sock_b, an["id"]))

    assert _sent_via_http(client_b, an["id"], "tin mới").status_code == 201

    for sock_a in sockets_a:
        assert _last(sock_a, "badge") == {"unread": 1}
    assert "badge" not in _names(sock_b.get_received()), "người gửi không được tự tăng badge"


def test_badge_clears_when_reading_from_another_tab(socket_factory):
    """Đọc ở tab này thì tab kia mất số chưa đọc ngay (không chờ nhịp HTTP 10 giây)."""
    an, binh = _pair()
    client_a1 = webapp.app.test_client()
    client_a2 = webapp.app.test_client()
    assert _login(client_a1, "a@example.com").status_code == 302
    assert _login(client_a2, "a@example.com").status_code == 302
    for _ in range(2):
        db.send_message(binh["id"], an["id"], "tin chưa đọc")

    sock_a1 = socket_factory(client_a1)
    sock_a2 = socket_factory(client_a2)
    assert "ready" in _names(_join(sock_a1, binh["id"]))
    assert "ready" in _names(_join(sock_a2, binh["id"]))
    assert db.count_unread(an["id"]) == 2

    assert _post(client_a1, f"/api/messages/{binh['id']}/read", {}).status_code == 200

    assert _last(sock_a1, "badge") == {"unread": 0}
    assert _last(sock_a2, "badge") == {"unread": 0}


def test_friend_request_pushes_pending_badge_without_any_conversation(socket_factory):
    """Lời mời kết bạn cũng đẩy badge, dù chưa có hội thoại nào để vào room."""
    make_user("a@example.com", "Nguyễn Văn A")
    chi = make_user("c@example.com", "Lê Thị C")  # chưa kết bạn với A
    client_an = webapp.app.test_client()
    assert _login(client_an, "a@example.com").status_code == 302
    client_chi = webapp.app.test_client()
    assert _login(client_chi, "c@example.com").status_code == 302
    sock_an = socket_factory(client_an)
    sock_chi = socket_factory(client_chi)

    assert _post(client_an, f"/friend-request/{chi['id']}", {}).status_code == 302

    assert _last(sock_chi, "badge") == {"pending": 1}
    assert "badge" not in _names(sock_an.get_received()), "người gửi lời mời không bị đổi badge"
