"""Vòng đời kết nối socket và API phát sự kiện realtime.

Ranh giới trách nhiệm: module này sở hữu **đối tượng SocketIO dùng chung**, sổ kết nối
(``sid`` -> người dùng + các room đang mở) và mọi hàm phát sự kiện ``broadcast_*``. Nó không
biết HTTP, không biết phiên đăng nhập, không biết nghiệp vụ tin nhắn: các miền khác
(``services/messaging.py``, ``app.py``) gọi vào đây để báo "vừa có gì đổi".

``realtime.py`` là tầng transport: nhận sự kiện từ client, kiểm Origin/phiên/payload rồi gọi
hàm dịch vụ. Nó **nhập** module này, không phải ngược lại — nhờ vậy ``services/messaging.py``
phát được sự kiện mà không tạo vòng import với ``realtime.py``.

Vì sao room do module này tự quản lý thay vì dùng room của engineio: xem
:func:`_emit_to_room`.
"""

from __future__ import annotations

import threading
from typing import Any

from flask_socketio import SocketIO

#: Đối tượng SocketIO dùng chung cho cả tiến trình. ``realtime.init_app`` gắn nó vào app Flask
#: và các handler của transport đăng ký trên chính nó.
socketio = SocketIO()

#: ``sid`` -> ``{"user_id": int, "rooms": set[str]}``. Chế độ threading dùng chung bộ nhớ
#: giữa các luồng nên mọi truy cập phải qua khoá này.
_clients: dict[str, dict[str, Any]] = {}
_clients_lock = threading.Lock()


# --------------------------------------------------------------------------- #
# Room và sổ kết nối
# --------------------------------------------------------------------------- #
def room_for(first_id: int, second_id: int) -> str:
    """Tên room của một hội thoại (không phụ thuộc ai là người gửi)."""
    low, high = sorted((int(first_id), int(second_id)))
    return f"chat:{low}:{high}"


def register_client(sid: str, user_id: int) -> None:
    """Ghi nhận một socket vừa qua ``connect`` (chưa vào room nào)."""
    with _clients_lock:
        _clients[sid] = {"user_id": int(user_id), "rooms": set()}


def client_info(sid: str) -> dict[str, Any] | None:
    """Thông tin kết nối (bản sao) của ``sid`` đã qua ``connect``."""
    with _clients_lock:
        info = _clients.get(sid)
        return {"user_id": info["user_id"], "rooms": set(info["rooms"])} if info else None


def drop_client(sid: str) -> dict[str, Any] | None:
    """Xoá ``sid`` khỏi sổ kết nối; trả về thông tin cũ (``None`` nếu chưa từng có)."""
    with _clients_lock:
        return _clients.pop(sid, None)


def remember_room(sid: str, room: str) -> None:
    with _clients_lock:
        info = _clients.get(sid)
        if info is not None:
            info["rooms"].add(room)


def _forget_room(sid: str, room: str) -> None:
    with _clients_lock:
        info = _clients.get(sid)
        if info is not None:
            info["rooms"].discard(room)


def _sids_in_room(room: str) -> list[str]:
    with _clients_lock:
        return [sid for sid, info in _clients.items() if room in info["rooms"]]


def rooms_of_user(user_id: int) -> set[str]:
    """Các room mà người này đang có socket mở."""
    with _clients_lock:
        return {
            room
            for info in _clients.values()
            if info["user_id"] == int(user_id)
            for room in info["rooms"]
        }


# --------------------------------------------------------------------------- #
# Phát sự kiện
# --------------------------------------------------------------------------- #
def _emit_to_room(room: str, event: str, data: dict[str, Any]) -> None:
    """Phát một sự kiện cho các socket đang ở trong room.

    Room do module này tự quản lý (``_clients[sid]["rooms"]``) chứ không dùng room của
    engineio: với kết nối WebSocket trực tiếp, ``sid`` mà Flask-SocketIO đưa vào handler
    không trùng sid đã đăng ký trong manager (``ValueError: sid is not connected to
    requested namespace``), còn danh sách ở đây là thứ duy nhất ta cần — cùng tiến trình,
    cùng một worker (xem hạn chế nhiều worker trong README).
    """
    for sid in _sids_in_room(room):
        socketio.emit(event, data, to=sid)


def _emit_to_user(user_id: int, event: str, data: dict[str, Any]) -> None:
    """Phát một sự kiện cho **mọi tab** của một người, bất kể họ đang mở trang nào.

    Badge không thuộc room hội thoại: người dùng có thể đang ở trang chủ, trang bạn bè hay
    chat với người khác — mọi tab đều phải nhận cùng một số đếm.
    """
    with _clients_lock:
        sids = [sid for sid, info in _clients.items() if info["user_id"] == int(user_id)]
    for sid in sids:
        socketio.emit(event, data, to=sid)


def broadcast_message_new(user_id: int, peer_id: int, message: dict[str, Any]) -> None:
    """Phát tin mới cho cả hai bên — gọi NGAY SAU khi ghi thành công.

    Cả đường HTTP lẫn đường socket đều đi qua đây (hàm ``services.messaging._api_*`` gọi),
    nên hai bên nhận sự kiện giống hệt nhau dù ai gửi bằng kênh nào.
    """
    _emit_to_room(room_for(user_id, peer_id), "message:new", {"message": message})


def broadcast_message_update(
    user_id: int, peer_id: int, message: dict[str, Any], pinned: list[dict[str, Any]] | None = None
) -> None:
    """Phát tin vừa sửa/thu hồi/đổi cảm xúc/ghim, kèm danh sách ghim mới (nếu có)."""
    _emit_to_room(
        room_for(user_id, peer_id), "message:updated", {"message": message, "pinned": pinned}
    )


def broadcast_read(user_id: int, peer_id: int, last_read_id: int) -> None:
    """Phát mốc "đã xem" của người vừa đọc cho người kia."""
    _emit_to_room(
        room_for(user_id, peer_id),
        "read",
        {"user_id": int(user_id), "last_read_id": int(last_read_id)},
    )


def broadcast_message_delivered(user_id: int, peer_id: int, message: dict[str, Any]) -> None:
    """Phát ``message:delivered`` cho cả hai bên khi NGƯỜI NHẬN đã xác nhận đã nhận tin.

    Đây là bằng chứng duy nhất để giao diện hiện "đã nhận": không có ack này thì
    ``delivered_at`` vẫn NULL và hai bên chỉ biết tin đã được ghi (``sent``).
    """
    _emit_to_room(room_for(user_id, peer_id), "message:delivered", {"message": message})


def broadcast_typing(user_id: int, peer_id: int) -> None:
    """Phát tín hiệu "đang nhập" (chỉ id, không kèm nội dung)."""
    _emit_to_room(room_for(user_id, peer_id), "typing", {"user_id": int(user_id), "typing": True})


def broadcast_presence(user_id: int) -> None:
    """Phát "đang hoạt động" cho mọi hội thoại người này đang mở."""
    for room in sorted(rooms_of_user(user_id)):
        _emit_to_room(room, "presence", {"user_id": int(user_id), "online": True})


def broadcast_badge(
    user_id: int, *, pending: int | None = None, unread: int | None = None
) -> None:
    """Phát số badge vừa đổi cho mọi tab của một người.

    Chỉ gửi trường **thật sự đổi** (``pending`` = lời mời đang chờ, ``unread`` = tin chưa
    đọc) để không tốn thêm câu COUNT nào; sai số còn lại do nhịp poll 10 giây của
    ``static/app.js`` sửa (quyết định: badge vẫn đi HTTP, socket chỉ làm nó tức thời).
    """
    data: dict[str, Any] = {}
    if pending is not None:
        data["pending"] = int(pending)
    if unread is not None:
        data["unread"] = int(unread)
    if data:
        _emit_to_user(user_id, "badge", data)


# --------------------------------------------------------------------------- #
# Hook gọi từ HTTP (chặn / đăng xuất / đổi mật khẩu)
# --------------------------------------------------------------------------- #
def close_conversation(first_id: int, second_id: int, reason: str = "blocked") -> None:
    """Đóng hội thoại đang mở: phát ``conversation:closed`` rồi đá mọi socket khỏi room.

    Gọi khi một bên chặn bên kia — nếu không, người bị chặn vẫn thấy tin mới qua socket dù
    HTTP đã trả 403.
    """
    room = room_for(first_id, second_id)
    _emit_to_room(room, "conversation:closed", {"reason": reason})
    for sid in _sids_in_room(room):
        _forget_room(sid, room)


def disconnect_user(user_id: int) -> None:
    """Ngắt mọi socket của một người (đăng xuất, đổi mật khẩu).

    Xoá khỏi ``_clients`` là phần có thẩm quyền: sau đó socket cũ không nhận sự kiện nào
    (không còn room) và mọi sự kiện gửi lên bị trả lỗi "cần đăng nhập". Việc đóng transport
    chỉ là dọn dẹp, nên lỗi ở tầng engineio không được phép làm hỏng request HTTP
    (đăng xuất/đổi mật khẩu vẫn phải thành công).
    """
    with _clients_lock:
        sids = [sid for sid, info in _clients.items() if info["user_id"] == int(user_id)]
    for sid in sids:
        drop_client(sid)
        try:
            socketio.server.disconnect(sid)
        except Exception:  # noqa: BLE001 — transport đã đóng/không thuộc namespace này
            continue
