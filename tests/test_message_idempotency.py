"""Gửi tin an toàn khi thử lại (idempotency key) + trạng thái "đã nhận".

Canh các hợp đồng của Phase 2:

- gửi lại CÙNG ``client_op_id`` — kể cả khi phản hồi HTTP bị mất, hoặc hai lần gửi chạy
  song song — chỉ tạo MỘT tin;
- hai tin giống hệt nhau do người dùng cố ý gửi hai lần vẫn là HAI tin (khác mã thao tác);
- cùng mã nhưng khác nội dung/người nhận/ảnh -> 409, không ghi thêm dòng nào;
- HTTP và WebSocket dùng chung ngữ nghĩa (cả hai đi qua ``services.messaging._api_send``);
- ảnh: gửi lại không tạo tin thứ hai và KHÔNG để lại tệp mồ côi trên đĩa;
- "đã nhận" (``delivered``) chỉ được ghi khi NGƯỜI NHẬN ack qua socket, và chỉ ghi một lần.

Không ca nào phụ thuộc thứ tự giữa các test: mỗi test dùng ``clean_tables`` của conftest.
"""

import io
import re
import threading
from pathlib import Path

import pytest
from conftest import (
    REPO_ROOT,
    TEST_DB,
    _admin_connection_scope,
    be_friends,
    count_rows,
    make_user,
)

import app as webapp
import db

PASSWORD = "matkhau123"
CSRF = "csrf-idempotency-test"
ORIGIN = "http://localhost"
CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
PNG2 = b"\x89PNG\r\n\x1a\n" + b"\x01" * 64
_ABSENT = object()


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
    previous = webapp.app.config.get("SOCKETIO_ALLOWED_ORIGINS")
    webapp.app.config["SOCKETIO_ALLOWED_ORIGINS"] = [ORIGIN]
    yield
    if previous is None:
        webapp.app.config.pop("SOCKETIO_ALLOWED_ORIGINS", None)
    else:
        webapp.app.config["SOCKETIO_ALLOWED_ORIGINS"] = previous


@pytest.fixture()
def socket_factory(origins):
    """``SocketIOTestClient`` — trả lại nguyên trạng patch lên server dùng chung."""
    import realtime
    from flask_socketio import SocketIOTestClient

    server = realtime.socketio.server
    saved = {
        name: vars(server).get(name, _ABSENT)
        for name in ("_send_packet", "_send_eio_packet", "async_handlers")
    }
    saved_eio_async = vars(server.eio).get("async_handlers", _ABSENT)

    def make(flask_client=None):
        return SocketIOTestClient(
            webapp.app, realtime.socketio, headers={"Origin": ORIGIN},
            flask_test_client=flask_client,
        )

    try:
        yield make
    finally:
        for name, value in saved.items():
            if value is _ABSENT:
                vars(server).pop(name, None)
            else:
                setattr(server, name, value)
        if saved_eio_async is _ABSENT:
            vars(server.eio).pop("async_handlers", None)
        else:
            server.eio.async_handlers = saved_eio_async


@pytest.fixture()
def upload_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    return tmp_path


def _pair():
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    return an, binh


def _session_client(user_id: int):
    """Client đã đăng nhập sẵn (bỏ qua /login để test đua không đụng hạn mức login)."""
    test_client = webapp.app.test_client()
    with test_client.session_transaction() as session:
        session["user_id"] = user_id
        session["sv"] = 0
        session["csrf_token"] = CSRF
    return test_client


def _send(client, peer_id: int, body: str, op_id: str | None = None, **extra):
    payload = {"body": body, **extra}
    if op_id is not None:
        payload["client_op_id"] = op_id
    return client.post(
        f"/api/messages/{peer_id}", json=payload, headers={"X-CSRF-Token": CSRF}
    )


def _upload(client, peer_id: int, content=PNG, op_id: str | None = None):
    data = {"image": (io.BytesIO(content), "x.png")}
    if op_id is not None:
        data["client_op_id"] = op_id
    return client.post(
        f"/api/messages/{peer_id}/image",
        data=data,
        headers={"X-CSRF-Token": CSRF},
        content_type="multipart/form-data",
    )


def _stored_files(upload_dir: Path) -> list[Path]:
    return [path for path in upload_dir.rglob("*") if path.is_file()]


def _only_message_id(an, binh) -> int:
    rows = db.fetch_messages(an["id"], binh["id"])
    assert len(rows) == 1, rows
    return int(rows[0]["id"])


# --------------------------------------------------------------------------- #
# 1. Gửi lại cùng một thao tác
# --------------------------------------------------------------------------- #
def test_retry_with_same_op_id_creates_one_message():
    """Gửi lại cùng mã thao tác: một dòng, và trả về ĐÚNG tin đã tạo."""
    an, binh = _pair()
    client = _session_client(an["id"])
    op = "8f14e45f-ceea-467a-9c1e-3d6a3b1c0001"

    first = _send(client, binh["id"], "xin chào", op)
    second = _send(client, binh["id"], "xin chào", op)

    assert first.status_code == 201, first.get_data(as_text=True)
    assert second.status_code == 201, second.get_data(as_text=True)
    assert count_rows("messages") == 1
    assert first.get_json()["message"]["id"] == second.get_json()["message"]["id"] == _only_message_id(an, binh)


def test_retry_after_lost_response_does_not_duplicate():
    """Fault injection: DB đã commit nhưng client không nhận được phản hồi -> thử lại."""
    an, binh = _pair()
    client = _session_client(an["id"])
    op = "8f14e45f-ceea-467a-9c1e-3d6a3b1c0002"

    committed = db.send_message(an["id"], binh["id"], "tin bị mất phản hồi", client_op_id=op)
    assert count_rows("messages") == 1

    resp = _send(client, binh["id"], "tin bị mất phản hồi", op)

    assert resp.status_code == 201, resp.get_data(as_text=True)
    assert resp.get_json()["message"]["id"] == committed
    assert count_rows("messages") == 1


def test_two_intentional_identical_messages_stay_distinct():
    """Hai lần gửi cố ý (hai mã thao tác khác nhau) là HAI tin, dù nội dung giống hệt."""
    an, binh = _pair()
    client = _session_client(an["id"])

    first = _send(client, binh["id"], "giống nhau", "op-aaaaaaaa-0001")
    second = _send(client, binh["id"], "giống nhau", "op-bbbbbbbb-0002")

    assert first.status_code == second.status_code == 201
    assert count_rows("messages") == 2
    assert first.get_json()["message"]["id"] != second.get_json()["message"]["id"]


def test_concurrent_retries_create_one_row():
    """Bốn lần gửi SONG SONG cùng một mã: ràng buộc uq_messages_op chặn nhân đôi."""
    an, binh = _pair()
    op = "8f14e45f-ceea-467a-9c1e-3d6a3b1c0003"
    results: list[tuple[int, int]] = []
    errors: list[BaseException] = []
    barrier = threading.Barrier(4)

    def worker() -> None:
        try:
            client = _session_client(an["id"])
            barrier.wait(timeout=15)
            resp = _send(client, binh["id"], "tin đua", op)
            results.append((resp.status_code, resp.get_json()["message"]["id"]))
        except BaseException as exc:  # noqa: BLE001 — gom lại để assert ở luồng chính
            errors.append(exc)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert not errors, errors
    assert count_rows("messages") == 1
    assert {status for status, _ in results} == {201}
    assert len({message_id for _, message_id in results}) == 1


# --------------------------------------------------------------------------- #
# 2. Nội dung / người nhận không khớp
# --------------------------------------------------------------------------- #
def test_same_op_id_with_different_body_conflicts():
    """Cùng mã thao tác nhưng nội dung khác: 409, không ghi thêm, không đổi tin cũ."""
    an, binh = _pair()
    client = _session_client(an["id"])
    op = "8f14e45f-ceea-467a-9c1e-3d6a3b1c0004"

    assert _send(client, binh["id"], "bản gốc", op).status_code == 201
    resp = _send(client, binh["id"], "bản khác", op)

    assert resp.status_code == 409, resp.get_data(as_text=True)
    assert "Mã thao tác" in resp.get_json()["error"]
    assert count_rows("messages") == 1
    assert db.get_message(_only_message_id(an, binh))["body"] == "bản gốc"


def test_same_op_id_with_different_reply_conflicts():
    an, binh = _pair()
    client = _session_client(an["id"])
    op = "8f14e45f-ceea-467a-9c1e-3d6a3b1c0005"
    target = db.send_message(binh["id"], an["id"], "tin được trả lời")

    assert _send(client, binh["id"], "trả lời", op, reply_to=target).status_code == 201
    resp = _send(client, binh["id"], "trả lời", op, reply_to=None)

    assert resp.status_code == 409
    assert count_rows("messages") == 2  # tin đích + một tin trả lời, không thêm dòng nào


def test_op_id_is_scoped_per_sender():
    """Cùng mã nhưng HAI người gửi khác nhau -> hai tin riêng (khoá là sender_id + mã)."""
    an, binh = _pair()
    op = "8f14e45f-ceea-467a-9c1e-3d6a3b1c0006"

    assert _send(_session_client(an["id"]), binh["id"], "của A", op).status_code == 201
    assert _send(_session_client(binh["id"]), an["id"], "của B", op).status_code == 201

    assert count_rows("messages") == 2


@pytest.mark.parametrize(
    "op_id",
    ["short", "x" * 65, "has space in it", "dấu-cách", 123, ["a"], "ok-with_underscore-and-9"],
)
def test_invalid_op_ids_rejected(op_id):
    """Mã sai định dạng -> 400 và không ghi dòng nào (kể cả mã đúng độ dài nhưng sai ký tự)."""
    an, binh = _pair()
    client = _session_client(an["id"])
    body = "tin hợp lệ"
    resp = client.post(
        f"/api/messages/{binh['id']}",
        json={"body": body, "client_op_id": op_id},
        headers={"X-CSRF-Token": CSRF},
    )
    if op_id == "ok-with_underscore-and-9":
        assert resp.status_code == 201, resp.get_data(as_text=True)
        assert count_rows("messages") == 1
    else:
        assert resp.status_code == 400, resp.get_data(as_text=True)
        assert count_rows("messages") == 0


def test_missing_op_id_keeps_legacy_behavior():
    """Client cũ không gửi mã: hai lần gửi vẫn là hai tin (không đổi hành vi)."""
    an, binh = _pair()
    client = _session_client(an["id"])

    assert _send(client, binh["id"], "một").status_code == 201
    assert _send(client, binh["id"], "một").status_code == 201
    assert count_rows("messages") == 2


# --------------------------------------------------------------------------- #
# 3. HTTP và WebSocket cùng ngữ nghĩa
# --------------------------------------------------------------------------- #
def test_socket_send_is_idempotent_like_http(socket_factory):
    """Đường socket dùng chung ``_api_send`` nên gửi lại cùng mã cũng chỉ tạo một tin."""
    an, binh = _pair()
    client = _session_client(an["id"])
    socket = socket_factory(client)
    assert socket.is_connected()
    op = "8f14e45f-ceea-467a-9c1e-3d6a3b1c0007"

    socket.emit("send", {"peer_id": binh["id"], "body": "qua socket", "client_op_id": op})
    socket.emit("send", {"peer_id": binh["id"], "body": "qua socket", "client_op_id": op})

    assert count_rows("messages") == 1
    assert _only_message_id(an, binh) > 0
    socket.disconnect()


def test_socket_and_http_share_the_same_operation(socket_factory):
    """Gửi qua socket rồi thử lại qua HTTP (phản hồi socket bị mất) -> vẫn một tin."""
    an, binh = _pair()
    client = _session_client(an["id"])
    socket = socket_factory(client)
    op = "8f14e45f-ceea-467a-9c1e-3d6a3b1c0008"

    socket.emit("send", {"peer_id": binh["id"], "body": "nửa socket", "client_op_id": op})
    resp = _send(client, binh["id"], "nửa socket", op)

    assert resp.status_code == 201
    assert count_rows("messages") == 1
    assert resp.get_json()["message"]["id"] == _only_message_id(an, binh)
    socket.disconnect()


# --------------------------------------------------------------------------- #
# 4. Trạng thái "đã nhận" (delivered)
# --------------------------------------------------------------------------- #
def test_delivered_requires_recipient_ack(socket_factory):
    """Chưa có ack của người nhận thì ``delivered`` phải là false (không tuyên bố suông)."""
    an, binh = _pair()
    a_client = _session_client(an["id"])
    socket = socket_factory(a_client)
    socket.emit("send", {"peer_id": binh["id"], "body": "chưa ai nhận"})
    message_id = _only_message_id(an, binh)

    assert db.get_message(message_id)["delivered_at"] is None
    payload = a_client.get(f"/api/messages/{binh['id']}").get_json()
    assert payload["messages"][0]["delivered"] is False
    socket.disconnect()


def test_delivered_ack_sets_marker_once(socket_factory):
    """Ack của người nhận ghi mốc một lần, và người gửi nhận ``message:delivered``."""
    an, binh = _pair()
    a_client = _session_client(an["id"])
    b_client = _session_client(binh["id"])
    a_socket = socket_factory(a_client)
    b_socket = socket_factory(b_client)
    a_socket.emit("join", {"peer_id": binh["id"]})
    b_socket.emit("join", {"peer_id": an["id"]})

    a_socket.emit("send", {"peer_id": binh["id"], "body": "đã tới chưa?"})
    message_id = _only_message_id(an, binh)
    b_socket.get_received()  # bỏ sự kiện message:new của B

    b_socket.emit("delivered", {"peer_id": an["id"], "message_id": message_id})
    first = db.get_message(message_id)["delivered_at"]
    assert first is not None

    b_socket.emit("delivered", {"peer_id": an["id"], "message_id": message_id})
    assert db.get_message(message_id)["delivered_at"] == first  # không ghi đè

    received = a_socket.get_received()
    assert any(item["name"] == "message:delivered" for item in received), received
    a_socket.disconnect()
    b_socket.disconnect()


def test_sender_cannot_mark_own_message_delivered(socket_factory):
    """Người GỬI không thể tự đánh dấu "đã nhận" cho tin của mình."""
    an, binh = _pair()
    a_client = _session_client(an["id"])
    socket = socket_factory(a_client)
    socket.emit("send", {"peer_id": binh["id"], "body": "tự ack"})
    message_id = _only_message_id(an, binh)

    socket.emit("delivered", {"peer_id": binh["id"], "message_id": message_id})

    assert db.get_message(message_id)["delivered_at"] is None
    socket.disconnect()


def test_json_exposes_delivered_after_ack(socket_factory):
    an, binh = _pair()
    a_client = _session_client(an["id"])
    b_client = _session_client(binh["id"])
    a_socket = socket_factory(a_client)
    b_socket = socket_factory(b_client)
    a_socket.emit("send", {"peer_id": binh["id"], "body": "kiểm JSON"})
    message_id = _only_message_id(an, binh)
    b_socket.emit("delivered", {"peer_id": an["id"], "message_id": message_id})

    message = a_client.get(f"/api/messages/{binh['id']}").get_json()["messages"][0]
    assert message["delivered"] is True
    a_socket.disconnect()
    b_socket.disconnect()


# --------------------------------------------------------------------------- #
# 5. Ảnh: gửi lại không nhân đôi, không để tệp mồ côi
# --------------------------------------------------------------------------- #
def test_image_retry_creates_one_message_and_removes_duplicate_file(upload_dir):
    an, binh = _pair()
    client = _session_client(an["id"])
    op = "8f14e45f-ceea-467a-9c1e-3d6a3b1c0009"

    first = _upload(client, binh["id"], PNG, op)
    second = _upload(client, binh["id"], PNG, op)

    assert first.status_code == 201, first.get_data(as_text=True)
    assert second.status_code == 201, second.get_data(as_text=True)
    assert first.get_json()["message"]["id"] == second.get_json()["message"]["id"]
    assert count_rows("messages") == 1
    assert count_rows("message_attachments") == 1
    # Lần ghi thứ hai tạo tệp mới rồi bị xoá: trên đĩa chỉ còn MỘT tệp của tin đã thắng.
    assert len(_stored_files(upload_dir)) == 1, _stored_files(upload_dir)


def test_image_same_op_id_different_bytes_conflicts(upload_dir):
    an, binh = _pair()
    client = _session_client(an["id"])
    op = "8f14e45f-ceea-467a-9c1e-3d6a3b1c0010"

    assert _upload(client, binh["id"], PNG, op).status_code == 201
    resp = _upload(client, binh["id"], PNG2, op)

    assert resp.status_code == 409, resp.get_data(as_text=True)
    assert count_rows("messages") == 1
    assert len(_stored_files(upload_dir)) == 1  # ảnh của lần gửi lại đã bị xoá


def test_image_with_op_id_already_used_by_text_conflicts(upload_dir):
    """Cùng mã mà lần đầu là tin chữ, lần sau là ảnh -> 409 (khác loại thao tác)."""
    an, binh = _pair()
    client = _session_client(an["id"])
    op = "8f14e45f-ceea-467a-9c1e-3d6a3b1c0011"

    assert _send(client, binh["id"], "tin chữ", op).status_code == 201
    resp = _upload(client, binh["id"], PNG, op)

    assert resp.status_code == 409
    assert count_rows("messages") == 1
    assert count_rows("message_attachments") == 0
    assert _stored_files(upload_dir) == []


# --------------------------------------------------------------------------- #
# 6. Migration 007
# --------------------------------------------------------------------------- #
def test_migration_007_is_idempotent_and_reversible():
    """Chạy 2 lần không đổi gì; rollback gỡ đúng ba đối tượng; chạy lại dựng lại được."""
    path = REPO_ROOT / "migrations" / "007_message_op_id_delivery.sql"
    assert path.exists(), "thiếu migration 007"
    content = "\n".join(
        line for line in path.read_text(encoding="utf-8").splitlines()
        if not line.strip().startswith("--")
    )
    statements = [statement.strip() for statement in content.split(";") if statement.strip()]
    assert statements

    def column_names(cursor) -> set[str]:
        cursor.execute(
            "SELECT column_name FROM information_schema.COLUMNS"
            " WHERE table_schema = %s AND table_name = 'messages'"
            " AND column_name IN ('client_op_id', 'delivered_at')",
            (TEST_DB,),
        )
        return {row[0] for row in cursor.fetchall()}

    def has_index(cursor) -> bool:
        cursor.execute(
            "SELECT COUNT(*) FROM information_schema.STATISTICS"
            " WHERE table_schema = %s AND table_name = 'messages'"
            " AND index_name = 'uq_messages_op'",
            (TEST_DB,),
        )
        return int(cursor.fetchone()[0]) > 0

    with _admin_connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(f"USE {TEST_DB}")
        for _ in range(2):  # IDEMPOTENT: schema.sql đã có sẵn nên đây là no-op
            for statement in statements:
                cursor.execute(statement)
        assert column_names(cursor) == {"client_op_id", "delivered_at"}
        assert has_index(cursor)

        # ROLLBACK (đúng như phần ghi chú trong file migration)
        cursor.execute("ALTER TABLE messages DROP INDEX uq_messages_op")
        cursor.execute("ALTER TABLE messages DROP COLUMN client_op_id")
        cursor.execute("ALTER TABLE messages DROP COLUMN delivered_at")
        assert column_names(cursor) == set()
        assert not has_index(cursor)

        for statement in statements:  # chạy lại -> dựng lại đủ
            cursor.execute(statement)
        assert column_names(cursor) == {"client_op_id", "delivered_at"}
        assert has_index(cursor)
        conn.commit()