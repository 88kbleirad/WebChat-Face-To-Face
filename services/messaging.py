"""Dịch vụ miền tin nhắn: gửi ảnh/tin, sửa, thu hồi, ghim, cảm xúc, đã đọc, đang nhập.

Ranh giới trách nhiệm: module này sở hữu **quy tắc nghiệp vụ của một thao tác chat** — quyền
(hai người phải là bạn bè và không bị chặn), hạn mức tần suất, kiểm tra kiểu trường JSON, chuyển
một dòng tin nhắn thành JSON cho client, xử lý ảnh đính kèm và phát sự kiện realtime.

Nó **không** biết HTTP: hàm nhận ``user_id``/``peer_id``/payload tường minh và trả
:class:`ApiResult`. Nhờ vậy cùng một hàm phục vụ route ``/api/*`` (adapter HTTP ở ``app.py``) và
sự kiện WebSocket (adapter ở ``realtime.py``), nên hai đường đi không thể lệch nhau về quyền,
hạn mức hay thông báo lỗi — và không cần ``g.user`` nên kiểm thử được mà không cần request.

Phụ thuộc: ``db`` (SQL), ``services.media`` (xử lý ảnh), ``services.events`` (phát sự kiện),
``ratelimit`` (hạn mức). Không nhập ``app``/``realtime`` (tầng transport nhập ngược lại module này).
"""

from __future__ import annotations

import hashlib
from typing import Any, NamedTuple

import db
from ratelimit import LIMITER
from services import events
from services.media import (
    IMAGE_MAX_BYTES,
    IMAGE_MAX_PIXELS,
    _ImageTooLarge,
    _ImageTooManyPixels,
    _image_display_size,
    _image_quota_bytes,
    _process_image,
    _read_image_bytes,
    _remove_stored_image,
    _sniff_image,
    _store_image,
)

# Giới hạn tần suất của miền tin nhắn (xem ratelimit.py). Tất cả nằm trong RAM của MỘT tiến trình:
# chạy nhiều worker thì giới hạn thực tế nhân theo số worker — cần Redis nếu muốn chia sẻ.
SEND_LIMIT = 60  # 60 tin / phút / người dùng
SEND_WINDOW_SECONDS = 60
WRITE_LIMIT = 120  # sửa / thu hồi / ghim: 120 lần / phút / người dùng
WRITE_WINDOW_SECONDS = 60
UPLOAD_LIMIT = 30  # 30 ảnh / 5 phút / người dùng
UPLOAD_WINDOW_SECONDS = 300


class ApiResult(NamedTuple):
    """Kết quả của một thao tác JSON: dùng chung cho route HTTP và sự kiện WebSocket.

    ``realtime.py`` gọi đúng các hàm ``_api_*`` này rồi biến ``ApiResult`` thành sự kiện socket
    (``app._as_response`` thì biến nó thành phản hồi HTTP), nên quyền/hạn mức/kiểm tra kiểu chỉ
    tồn tại ở một chỗ.
    """

    status: int
    payload: dict[str, Any]
    headers: dict[str, str] = {}


def _ok_result(payload: dict[str, Any], status: int = 200) -> ApiResult:
    return ApiResult(status, payload)


def _error_result(message: str, status: int = 400) -> ApiResult:
    return ApiResult(status, {"error": message})


def _forbidden_result() -> ApiResult:
    """403 với thông báo dùng chung cho mọi thao tác cần quan hệ bạn bè."""
    return _error_result("Bạn chỉ có thể nhắn tin với người đã kết bạn.", status=403)


def _limit_result(key: str, limit: int, window: float) -> ApiResult | None:
    """429 kèm ``Retry-After`` y hệt ``app._limited``, nhưng ở dạng :class:`ApiResult`.

    Route HTTP dựng lại header từ ``headers``; sự kiện socket dùng nó làm ``retry``.
    """
    ok, retry = LIMITER.hit(key, limit, window)
    if ok:
        return None
    return ApiResult(
        429,
        {"error": "Bạn đã thao tác quá nhiều lần. Hãy thử lại sau ít phút."},
        {"Retry-After": str(max(1, int(retry)))},
    )


def _friend_or_none(user_id: int, peer_id: int) -> dict[str, Any] | None:
    """Hồ sơ người bạn nếu hai người đang là bạn bè, ngược lại ``None``.

    Dùng chung cho route HTTP (qua ``app._require_friend``) và sự kiện WebSocket — sự kiện
    socket không có ``g.user`` nên phải nhận ``user_id`` tường minh. Chặn người khác cũng
    làm mất quan hệ bạn bè (``db.block_user`` xoá lời mời đã chấp nhận), nên hàm này đồng
    thời là phép kiểm "không bị chặn".
    """
    peer = db.get_user(peer_id)
    if peer is None:
        return None
    relation = db.get_friend_request_between(user_id, peer_id)
    if relation is None or relation["status"] != "accepted":
        return None
    return peer


# --------------------------------------------------------------------------- #
# Chuyển một dòng tin nhắn thành JSON cho client
# --------------------------------------------------------------------------- #
def _reactions_of(message: dict[str, Any]) -> list[dict[str, Any]]:
    """Cảm xúc của một tin nhắn dưới dạng danh sách (rỗng nếu tin đã bị thu hồi)."""
    if message.get("deleted_at"):
        return []
    return db.parse_reactions(message.get("reactions_raw"))


def _reply_json(row: dict[str, Any]) -> dict[str, Any] | None:
    """Thông tin tin nhắn được trả lời (None nếu đây là tin thường)."""
    if not row.get("reply_to_id"):
        return None
    return {
        "id": int(row["reply_to_id"]),
        "sender_id": int(row["reply_sender_id"]),
        "body": row.get("reply_body") or "",
        "deleted": row.get("reply_deleted_at") is not None,
        # Tin được trả lời có thể chỉ có ảnh (body rỗng) — khác hẳn "đã thu hồi".
        "has_image": row.get("reply_attachment_id") is not None,
    }


def _attachment_json(row: dict[str, Any]) -> dict[str, Any] | None:
    """Thông tin ảnh đính kèm của một dòng tin nhắn (``None`` nếu tin không có ảnh).

    Kèm ``width``/``height`` gốc (kích thước người xem thấy, đã tính EXIF Orientation) và
    ``display_*`` đã thu vừa ``IMAGE_DISPLAY_MAX_WIDTH`` × ``IMAGE_DISPLAY_MAX_HEIGHT`` của
    ``services.media`` — giao diện dùng ``display_*`` cho thuộc tính ``width``/``height`` của
    ``<img>`` để chừa chỗ trước khi ảnh tải xong. Ảnh cũ chưa đo kích thước thì cả bốn trường
    là ``None``.
    """
    if row.get("attachment_id") is None:
        return None
    width = row.get("attachment_width")
    height = row.get("attachment_height")
    display = _image_display_size(width, height)
    attachment_id = int(row["attachment_id"])
    return {
        "id": attachment_id,
        "url": f"/media/{attachment_id}",
        "mime": row.get("attachment_mime") or "",
        "bytes": int(row.get("attachment_bytes") or 0),
        "width": int(width) if width else None,
        "height": int(height) if height else None,
        "display_width": display[0] if display else None,
        "display_height": display[1] if display else None,
    }


def _message_json(row: dict[str, Any]) -> dict[str, Any]:
    """Chuyển một dòng tin nhắn thành JSON (kèm chuỗi thời gian để hiển thị)."""
    created = row.get("created_at")
    return {
        "id": int(row["id"]),
        "sender_id": int(row["sender_id"]),
        "body": row["body"],
        "created_at": created.isoformat(sep=" ") if hasattr(created, "isoformat") else str(created),
        "created_at_display": created.strftime("%d/%m/%Y %H:%M")
        if hasattr(created, "strftime")
        else str(created),
        "edited": row.get("edited_at") is not None,
        "deleted": row.get("deleted_at") is not None,
        "pinned": row.get("pinned_at") is not None,
        # Mã thao tác của client (None với tin cũ/không gửi mã) — dùng để ghép bong bóng
        # "đang gửi" với tin thật khi phản hồi HTTP bị mất.
        "client_op_id": row.get("client_op_id"),
        # True CHỈ khi người nhận đã gửi ack qua socket (có cột delivered_at trong DB).
        "delivered": row.get("delivered_at") is not None,
        "reply_to": _reply_json(row),
        # Ảnh đính kèm (None nếu không có); body rỗng + attachment khác "đã thu hồi".
        "attachment": _attachment_json(row),
        # Tin bị thu hồi không hiện cảm xúc (db.delete_message cũng đã xoá chúng)
        "reactions": _reactions_of(row),
    }


# --------------------------------------------------------------------------- #
# Đọc trường trong thân JSON (cùng quy tắc với HTTP)
# --------------------------------------------------------------------------- #
def _text_field(payload: dict[str, Any], name: str) -> str:
    """Đọc một trường văn bản trong thân JSON, đã cắt khoảng trắng hai đầu.

    Thiếu trường hoặc ``null`` → chuỗi rỗng (route tự báo "không được để trống").

    Raises:
        ValueError: Giá trị không phải chuỗi (số, mảng, object). Trước đây ``str()`` ép
            `{"body": [1, 2]}` thành ``"[1, 2]"`` nên vẫn ghi vào MySQL.
    """
    value = payload.get(name)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{name} phải là chuỗi, nhận {type(value).__name__}.")
    return value.strip()


def _optional_int_field(payload: dict[str, Any], name: str) -> int | None:
    """Đọc một trường id tuỳ chọn trong thân JSON; ``null``/``0`` nghĩa là không có.

    Chỉ nhận số nguyên thật: ``true``/``1.5``/``"1"``/``1e999`` (vô cực) là 400 — trước đây
    ``int()`` ép chúng thành 1 (và ``int(inf)`` ném OverflowError → 500).

    Raises:
        ValueError: Giá trị không phải số nguyên, hoặc là số âm.
    """
    value = payload.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} phải là số nguyên, nhận {type(value).__name__}.")
    if value == 0:
        return None
    if value < 0:
        raise ValueError(f"{name} phải là số nguyên dương, nhận {value}.")
    return value


# --------------------------------------------------------------------------- #
# Thao tác ghi (route HTTP và sự kiện socket gọi cùng hàm này)
# --------------------------------------------------------------------------- #
def _api_send(user_id: int, peer_id: int, payload: dict[str, Any]) -> ApiResult:
    """Gửi một tin nhắn: quyền, hạn mức, kiểm tra kiểu — dùng chung HTTP và WebSocket."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    if (limited := _limit_result(f"send:{user_id}", SEND_LIMIT, SEND_WINDOW_SECONDS)):
        return limited

    try:
        body = _text_field(payload, "body")
        reply_to_id = _optional_int_field(payload, "reply_to")
        # Mã thao tác do client sinh: gửi lại cùng mã chỉ tạo một tin (kể cả khi đua).
        client_op_id = db.check_client_op_id(payload.get("client_op_id"))
        message_id = db.send_message(
            user_id, peer_id, body, reply_to_id=reply_to_id, client_op_id=client_op_id
        )
    except db.OperationConflictError as e:  # cùng mã thao tác nhưng khác nội dung
        return _error_result(str(e), status=409)
    except (TypeError, ValueError) as e:
        return _error_result(str(e))

    db.touch_last_seen(user_id)
    created = db.get_message(message_id)
    payload = {"status": "success", "message": _message_json(created)}
    events.broadcast_message_new(user_id, peer_id, payload["message"])
    events.broadcast_badge(peer_id, unread=db.count_unread(peer_id))
    return _ok_result(payload, status=201)


def _api_send_image(
    user_id: int,
    peer_id: int,
    upload: Any,
    reply_to: Any = None,
    client_op_id: Any = None,
) -> ApiResult:
    """Nhận một ảnh (multipart): kiểm magic bytes -> xử lý ảnh -> ghi file -> ghi DB -> phát realtime.

    Chỉ nhận png/jpeg/webp/gif theo **nội dung**. Trước khi ghi, ``services.media._process_image``
    tước metadata (EXIF/GPS, XMP, IPTC, chú thích), đo kích thước từ header (đổi chỗ theo EXIF
    Orientation) và từ chối ảnh khai báo quá nhiều điểm ảnh (400). Nếu ghi file xong mà DB lỗi
    thì file vừa ghi bị xoá rồi mới ném lỗi ra ngoài (không để rác trên đĩa).

    ``upload`` là đối tượng tệp của Werkzeug (``request.files['image']``), không phải request.
    """
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    if (limited := _limit_result(f"upload:{user_id}", UPLOAD_LIMIT, UPLOAD_WINDOW_SECONDS)):
        return limited
    if upload is None or not getattr(upload, "filename", ""):
        return _error_result("Thiếu tệp ảnh (trường 'image').")

    head = upload.stream.read(16)
    upload.stream.seek(0)
    sniffed = _sniff_image(head)
    if sniffed is None:
        return _error_result("Tệp không phải ảnh png/jpeg/webp/gif hợp lệ.")
    mime, ext = sniffed

    try:
        reply_to_id = None if reply_to in (None, "") else int(reply_to)
    except (TypeError, ValueError):
        return _error_result("reply_to phải là số nguyên.")

    try:
        # Kiểm tra trước khi đọc/ghi tệp: mã sai thì không tốn công xử lý ảnh.
        client_op_id = db.check_client_op_id(client_op_id)
    except ValueError as e:
        return _error_result(str(e))

    try:
        data = _read_image_bytes(upload.stream)
    except _ImageTooLarge:
        return _error_result(
            f"Ảnh quá lớn (tối đa {IMAGE_MAX_BYTES // (1024 * 1024)} MB).", status=413
        )

    try:
        data, width, height = _process_image(data, ext)
    except _ImageTooManyPixels:
        return _error_result(
            f"Ảnh quá nhiều điểm ảnh (tối đa {IMAGE_MAX_PIXELS // 1_000_000} megapixel).",
            status=400,
        )

    quota = _image_quota_bytes()
    if db.image_storage_bytes(user_id) + len(data) > quota:
        return _error_result(
            f"Bạn đã dùng hết dung lượng ảnh ({quota // (1024 * 1024)} MB). "
            "Hãy thu hồi bớt ảnh cũ rồi thử lại.",
            status=413,
        )

    storage_name, byte_size = _store_image(data, ext)

    digest = hashlib.sha256(data).hexdigest()
    try:
        message_id = db.send_image_message(
            user_id,
            peer_id,
            storage_name,
            mime,
            byte_size,
            reply_to_id,
            width=width,
            height=height,
            sha256=digest,
            client_op_id=client_op_id,
        )
    except db.OperationConflictError as e:
        _remove_stored_image(storage_name)  # cùng mã thao tác nhưng ảnh khác
        return _error_result(str(e), status=409)
    except BaseException:
        _remove_stored_image(storage_name)  # DB lỗi -> không để file mồ côi
        raise

    if client_op_id is not None:
        # Gửi lại: tin đã có đính kèm của lần trước, nên tệp vừa ghi là bản trùng -> xoá.
        stored = db.get_attachment(message_id)
        if stored is None or stored["storage_name"] != storage_name:
            _remove_stored_image(storage_name)

    db.touch_last_seen(user_id)
    payload = {"status": "success", "message": _message_json(db.get_message(message_id))}
    events.broadcast_message_new(user_id, peer_id, payload["message"])
    events.broadcast_badge(peer_id, unread=db.count_unread(peer_id))
    return _ok_result(payload, status=201)


def _api_mark_delivered(user_id: int, peer_id: int, message_id: int) -> ApiResult:
    """Người NHẬN xác nhận đã nhận tin (socket ``delivered``) — ghi mốc một lần.

    Chỉ ghi khi thật sự đổi trạng thái, rồi phát ``message:delivered`` cho cả hai bên để
    người gửi thấy "đã nhận". Không có ack thì ``delivered_at`` vẫn NULL và giao diện
    KHÔNG được hiện "đã nhận" (không tuyên bố điều chưa có bằng chứng).
    """
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    try:
        changed = db.mark_delivered(message_id, user_id)
    except (TypeError, ValueError) as e:
        return _error_result(str(e))
    if changed:
        created = db.get_message(message_id)
        events.broadcast_message_delivered(user_id, peer_id, _message_json(created))
    return _ok_result({"status": "success"})


def _api_edit(user_id: int, peer_id: int, message_id: int, payload: dict[str, Any]) -> ApiResult:
    """Sửa nội dung tin nhắn của chính mình (dùng chung HTTP và WebSocket)."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    if (limited := _limit_result(f"write:{user_id}", WRITE_LIMIT, WRITE_WINDOW_SECONDS)):
        return limited

    try:
        body = _text_field(payload, "body")
        updated = db.edit_message(user_id, peer_id, message_id, body)
    except (TypeError, ValueError) as e:
        return _error_result(str(e))
    if not updated:
        return _error_result("Không tìm thấy tin nhắn của bạn để sửa.", status=404)

    payload = {"status": "success", "message": _message_json(db.get_message(message_id))}
    events.broadcast_message_update(user_id, peer_id, payload["message"])
    return _ok_result(payload)


def _api_recall(user_id: int, peer_id: int, message_id: int) -> ApiResult:
    """Thu hồi tin nhắn của chính mình (xoá mềm, nội dung bị xoá)."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    if (limited := _limit_result(f"write:{user_id}", WRITE_LIMIT, WRITE_WINDOW_SECONDS)):
        return limited

    revoked, storage_name = db.revoke_message(user_id, peer_id, message_id)
    if not revoked:
        return _error_result("Không tìm thấy tin nhắn của bạn để thu hồi.", status=404)
    _remove_stored_image(storage_name)  # dọn file ảnh ngay, không để truy cập lại

    payload = {
        "status": "success",
        "message": _message_json(db.get_message(message_id)),
        "pinned": [_message_json(row) for row in db.get_pinned(user_id, peer_id)],
    }
    events.broadcast_message_update(user_id, peer_id, payload["message"], payload["pinned"])
    return _ok_result(payload)


def _api_pin(user_id: int, peer_id: int, message_id: int, pinned: bool) -> ApiResult:
    """Ghim/bỏ ghim một tin: trả JSON tin nhắn + danh sách ghim của hội thoại."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    if (limited := _limit_result(f"write:{user_id}", WRITE_LIMIT, WRITE_WINDOW_SECONDS)):
        return limited
    try:
        changed = db.set_pinned(user_id, peer_id, message_id, pinned)
    except ValueError as e:
        return _error_result(str(e))
    if not changed:
        return _error_result("Không tìm thấy tin nhắn này trong hội thoại.", status=404)
    payload = {
        "status": "success",
        "message": _message_json(db.get_message(message_id)),
        "pinned": [_message_json(row) for row in db.get_pinned(user_id, peer_id)],
    }
    events.broadcast_message_update(user_id, peer_id, payload["message"], payload["pinned"])
    return _ok_result(payload)


def _api_set_reaction(
    user_id: int, peer_id: int, message_id: int, payload: dict[str, Any]
) -> ApiResult:
    """Thả (hoặc đổi) cảm xúc của mình cho một tin — như ``PUT /reaction``."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()

    try:
        if db.set_reaction(user_id, peer_id, message_id, payload.get("emoji")) is None:
            return _error_result("Không tìm thấy tin nhắn này trong hội thoại.", status=404)
    except ValueError as e:
        return _error_result(str(e))

    payload_out = {"status": "success", "message": _message_json(db.get_message(message_id))}
    events.broadcast_message_update(user_id, peer_id, payload_out["message"])
    return _ok_result(payload_out)


def _api_remove_reaction(user_id: int, peer_id: int, message_id: int) -> ApiResult:
    """Bỏ cảm xúc của mình khỏi một tin — như ``DELETE /reaction``."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()

    try:
        if db.remove_reaction(user_id, peer_id, message_id) is None:
            return _error_result("Không tìm thấy tin nhắn này trong hội thoại.", status=404)
    except ValueError as e:
        return _error_result(str(e))

    payload_out = {"status": "success", "message": _message_json(db.get_message(message_id))}
    events.broadcast_message_update(user_id, peer_id, payload_out["message"])
    return _ok_result(payload_out)


def _api_read(user_id: int, peer_id: int) -> ApiResult:
    """Đánh dấu đã đọc hội thoại (route HTTP và sự kiện socket ``read``)."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    last_read_id = db.mark_read(user_id, peer_id)
    events.broadcast_read(user_id, peer_id, last_read_id)
    # Tab khác của chính người vừa đọc cũng phải mất số chưa đọc ngay.
    events.broadcast_badge(user_id, unread=db.count_unread(user_id))
    return _ok_result({"status": "success", "last_read_id": last_read_id})


def _api_typing(user_id: int, peer_id: int) -> ApiResult:
    """Báo cho người kia biết mình đang nhập tin."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    db.set_typing(user_id, peer_id)
    events.broadcast_typing(user_id, peer_id)
    return _ok_result({"status": "success"})


def _api_presence(user_id: int) -> ApiResult:
    """Nhịp tim giữ trạng thái 'đang hoạt động' chính xác."""
    db.touch_last_seen(user_id)
    events.broadcast_presence(user_id)
    return _ok_result({"status": "success"})
