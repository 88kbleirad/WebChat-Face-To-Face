"""Realtime bằng WebSocket (Flask-SocketIO) cho trang chat — tầng transport.

Thiết kế
--------
- **Một room cho mỗi hội thoại**: ``chat:<id_nhỏ>:<id_lớn>`` (đúng quy ước
  ``user_a_id < user_b_id`` của bảng ``messages``), nên hai bên nhận cùng một luồng sự kiện.
  Sổ kết nối, danh sách room và mọi hàm phát sự kiện nằm ở ``services/events.py``; module này
  chỉ nhận sự kiện từ client và điều phối.
- **Xác thực bằng chính cookie phiên của HTTP** (``SameSite=Lax``, ``HttpOnly``): trong ``connect``
  đọc ``session['user_id']``, nạp người dùng rồi lặp lại đúng phép kiểm ``session_version`` như
  ``app._load_current_user`` (đổi mật khẩu là socket cũ bị từ chối).
- **Chống CSWSH**: kiểm header ``Origin`` theo allowlist **trước** khi vào bất kỳ room nào; thiếu
  Origin cũng bị từ chối. ``cors_allowed_origins="*"`` ở tầng engineio là có chủ ý: allowlist ở đây
  đọc động từ config/env, còn phép kiểm có thẩm quyền nằm ở ``connect`` — chạy trước mọi truy cập
  dữ liệu. Cookie ``SameSite=Lax`` là lớp thứ hai (handshake cross-site không mang cookie).
- **Không viết lại logic**: mọi sự kiện ghi đều gọi đúng hàm ``services.messaging._api_*`` mà route
  HTTP dùng, nên quyền (bạn bè/đã chặn), kiểm tra kiểu, hạn mức tần suất và thông báo lỗi y hệt
  HTTP; socket chỉ thêm phần phát sự kiện (cũng nằm trong ``services/events.py``).
- **Polling HTTP vẫn nguyên vẹn** làm đường dự phòng: mất socket thì trang chat quay lại vòng poll
  2 giây như trước.

Sự kiện (client -> server): ``join``, ``send``, ``edit``, ``recall``, ``react``, ``pin``, ``read``,
``typing``, ``presence``.
Sự kiện (server -> client): ``ready``, ``message:new``, ``message:updated``, ``read``, ``typing``,
``presence``, ``conversation:closed``, ``error``.

Chiều phụ thuộc: ``realtime`` -> ``services.events``, và ``realtime`` -> ``services.messaging``
(-> ``services.events``). Transport **không** nhập ``app``: ``python app.py`` chạy module dưới tên
``"__main__"`` nên một ``import app`` trong handler sẽ NẠP LẠI toàn bộ module (SocketIO mới, pool
mới) và làm hỏng phiên đang chạy.
"""

from __future__ import annotations

import json
import os
from typing import Any

from flask import current_app, request, session
from flask_socketio import SocketIO, emit
from ratelimit import LIMITER

import db
from services.events import (
    client_info,
    drop_client,
    register_client,
    remember_room,
    room_for,
    socketio,
)
from services.messaging import (
    _api_edit,
    _api_mark_delivered,
    _api_pin,
    _api_presence,
    _api_read,
    _api_recall,
    _api_remove_reaction,
    _api_send,
    _api_set_reaction,
    _api_typing,
    _friend_or_none,
)

#: Thân một sự kiện socket bị chặn ở mức này — bằng ``MAX_CONTENT_LENGTH`` của HTTP.
EVENT_MAX_BYTES = 256 * 1024
#: Hạn mức chung cho mọi sự kiện socket của một người (chặn flood qua WebSocket).
EVENT_LIMIT = 240
EVENT_WINDOW_SECONDS = 60.0


def init_app(app: Any, async_mode: str = "threading") -> SocketIO:
    """Gắn SocketIO vào app Flask (gọi một lần trong ``app.py``).

    ``async_mode="threading"`` là mặc định: không monkey-patch, hợp với mysql-connector/pandas
    và với bộ test (``SocketIOTestClient`` không cần server thật). Handler của transport đăng ký
    ở cấp module trên chính ``socketio`` dùng chung trong ``services/events.py``.
    """
    socketio.init_app(app, async_mode=async_mode, cors_allowed_origins="*")
    return socketio


# --------------------------------------------------------------------------- #
# Origin (chống Cross-Site WebSocket Hijacking)
# --------------------------------------------------------------------------- #
def allowed_origins() -> set[str]:
    """Danh sách origin được phép mở socket.

    Ưu tiên ``app.config['SOCKETIO_ALLOWED_ORIGINS']`` (test/dựng app), rồi tới biến môi
    trường cùng tên (nhiều origin ngăn bằng dấu phẩy), cuối cùng mới suy ra từ
    ``FLASK_HOST``/``FLASK_PORT`` — chạy thật sau tên miền thì phải đặt biến môi trường.
    """
    configured = current_app.config.get("SOCKETIO_ALLOWED_ORIGINS")
    if configured:
        return {str(item).rstrip("/") for item in configured}
    env_value = (os.getenv("SOCKETIO_ALLOWED_ORIGINS") or "").strip()
    if env_value:
        return {item.strip().rstrip("/") for item in env_value.split(",") if item.strip()}
    port = os.getenv("FLASK_PORT", "5000")
    host = os.getenv("FLASK_HOST", "127.0.0.1")
    scheme = "https" if current_app.config.get("SESSION_COOKIE_SECURE") else "http"
    return {f"{scheme}://{host}:{port}", f"{scheme}://localhost:{port}"}


def origin_allowed(origin: str | None) -> bool:
    """True nếu ``Origin`` nằm trong allowlist (thiếu Origin = không phải trình duyệt -> từ chối)."""
    if not origin:
        return False
    return origin.rstrip("/") in allowed_origins()


# --------------------------------------------------------------------------- #
# Phiên của socket
# --------------------------------------------------------------------------- #
def _current_user() -> dict[str, Any] | None:
    """Người dùng của phiên đang mở socket, hoặc ``None`` nếu phiên không hợp lệ."""
    user_id = session.get("user_id")
    if not user_id:
        return None
    try:
        user = db.get_user(user_id)
    except ValueError:  # phiên cũ/hỏng
        return None
    if user is None or session.get("sv") != user["session_version"]:
        return None
    return user


# --------------------------------------------------------------------------- #
# Đọc payload: cùng quy tắc với HTTP (``app._json_object`` + hàm đọc trường)
# --------------------------------------------------------------------------- #
def _payload_object(payload: Any) -> dict[str, Any] | None:
    """Thân sự kiện phải là object JSON và không vượt :data:`EVENT_MAX_BYTES`."""
    if not isinstance(payload, dict):
        return None
    try:
        size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    except (TypeError, ValueError):
        return None
    if size > EVENT_MAX_BYTES:
        return None
    return payload


def _int_field(payload: dict[str, Any], name: str) -> int:
    """Số nguyên dương thật (``bool`` không tính là số, như HTTP)."""
    value = payload.get(name)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} phải là số nguyên, nhận {type(value).__name__}.")
    if value <= 0:
        raise ValueError(f"{name} phải là số nguyên dương.")
    return value


def _bool_field(payload: dict[str, Any], name: str) -> bool:
    """Trường true/false thật (chuỗi ``"true"`` cũng bị từ chối, như HTTP)."""
    value = payload.get(name)
    if not isinstance(value, bool):
        raise ValueError(f"{name} phải là true/false, nhận {type(value).__name__}.")
    return value


# --------------------------------------------------------------------------- #
# Điều phối sự kiện
# --------------------------------------------------------------------------- #
def _error(event: str, message: str, retry: int | None = None) -> None:
    """Lỗi ở một sự kiện socket: KHÔNG ngắt kết nối, chỉ trả sự kiện ``error``."""
    emit("error", {"event": event, "error": message, "retry": retry})


def _guard(event: str, payload: Any) -> tuple[int, dict[str, Any]] | None:
    """Kiểm tra chung: đã kết nối, payload hợp lệ, chưa vượt hạn mức.

    Trả về ``(user_id, payload)`` khi hợp lệ, ``None`` khi đã phát ``error``.
    """
    info = client_info(request.sid)
    if info is None:
        _error(event, "Bạn cần đăng nhập để tiếp tục.")
        return None
    data = _payload_object(payload)
    if data is None:
        _error(event, "Dữ liệu gửi lên không hợp lệ.")
        return None
    ok, retry = LIMITER.hit(f"socket:{info['user_id']}", EVENT_LIMIT, EVENT_WINDOW_SECONDS)
    if not ok:
        _error(event, "Bạn đã thao tác quá nhiều lần. Hãy thử lại sau ít phút.", max(1, int(retry)))
        return None
    return info["user_id"], data


def _handle(event: str, payload: Any) -> None:
    """Một sự kiện ghi: kiểm tra chung -> hàm dịch vụ của HTTP (hàm này tự phát sự kiện).

    Ở đây chỉ còn việc biến lỗi thành sự kiện ``error`` — phần phát tin thành công nằm
    trong ``services.messaging._api_*`` để đường HTTP và đường socket phát giống hệt nhau.
    """
    checked = _guard(event, payload)
    if checked is None:
        return
    user_id, data = checked

    try:
        if event == "presence":
            result = _api_presence(user_id)
        else:
            peer_id = _int_field(data, "peer_id")
            if event == "send":
                result = _api_send(user_id, peer_id, data)
            elif event == "edit":
                result = _api_edit(user_id, peer_id, _int_field(data, "message_id"), data)
            elif event == "recall":
                result = _api_recall(user_id, peer_id, _int_field(data, "message_id"))
            elif event == "react":
                message_id = _int_field(data, "message_id")
                # emoji rỗng/null = bỏ cảm xúc (tương ứng DELETE /reaction của HTTP)
                if data.get("emoji") in (None, ""):
                    result = _api_remove_reaction(user_id, peer_id, message_id)
                else:
                    result = _api_set_reaction(user_id, peer_id, message_id, data)
            elif event == "pin":
                result = _api_pin(
                    user_id, peer_id, _int_field(data, "message_id"), _bool_field(data, "pinned")
                )
            elif event == "read":
                result = _api_read(user_id, peer_id)
            elif event == "delivered":
                result = _api_mark_delivered(user_id, peer_id, _int_field(data, "message_id"))
            else:  # typing
                result = _api_typing(user_id, peer_id)
    except ValueError as exc:
        _error(event, str(exc))
        return
    except db.DatabaseConnectionError as exc:  # tương đương 503 của HTTP
        _error(event, exc.message)
        return

    if result.status >= 400:
        retry = result.headers.get("Retry-After")
        message = result.payload.get("error") or "Không thực hiện được thao tác."
        _error(event, message, int(retry) if retry else None)


# --------------------------------------------------------------------------- #
# Handler
# --------------------------------------------------------------------------- #

@socketio.on("connect")
def socket_connect(auth: Any = None) -> bool:
    """Nhận kết nối khi Origin hợp lệ và phiên còn hiệu lực."""
    if not origin_allowed(request.headers.get("Origin")):
        return False
    user = _current_user()
    if user is None:
        return False
    register_client(request.sid, int(user["id"]))
    return True


@socketio.on("disconnect")
def socket_disconnect(reason: Any = None) -> None:
    """Đóng tab/mất mạng: báo cho các hội thoại đang mở là mình đã offline.

    Trạng thái "đang hoạt động" thật vẫn do nhịp tim HTTP quyết định; sự kiện này chỉ giúp
    giao diện cập nhật ngay.
    """
    info = drop_client(request.sid)
    if not info:
        return
    for room in info["rooms"]:
        socketio.emit("presence", {"user_id": info["user_id"], "online": False}, to=room)


@socketio.on("join")
def socket_join(payload: Any = None) -> None:
    """Vào room của một hội thoại (chỉ khi hai người đang là bạn bè)."""
    checked = _guard("join", payload)
    if checked is None:
        return
    user_id, data = checked
    try:
        peer_id = _int_field(data, "peer_id")
    except ValueError as exc:
        _error("join", str(exc))
        return

    if _friend_or_none(user_id, peer_id) is None:
        _error("join", "Bạn chỉ có thể nhắn tin với người đã kết bạn.")
        return

    remember_room(request.sid, room_for(user_id, peer_id))
    emit("ready", {"user_id": user_id, "peer_id": peer_id})


@socketio.on("send")
def socket_send(payload: Any = None) -> None:
    _handle("send", payload)


@socketio.on("edit")
def socket_edit(payload: Any = None) -> None:
    _handle("edit", payload)


@socketio.on("recall")
def socket_recall(payload: Any = None) -> None:
    _handle("recall", payload)


@socketio.on("react")
def socket_react(payload: Any = None) -> None:
    _handle("react", payload)


@socketio.on("pin")
def socket_pin(payload: Any = None) -> None:
    _handle("pin", payload)


@socketio.on("read")
def socket_read(payload: Any = None) -> None:
    _handle("read", payload)


@socketio.on("delivered")
def socket_delivered(payload: Any = None) -> None:
    """Người nhận báo đã nhận được tin (kèm ``message_id``)."""
    _handle("delivered", payload)


@socketio.on("typing")
def socket_typing(payload: Any = None) -> None:
    _handle("typing", payload)


@socketio.on("presence")
def socket_presence(payload: Any = None) -> None:
    _handle("presence", payload)
