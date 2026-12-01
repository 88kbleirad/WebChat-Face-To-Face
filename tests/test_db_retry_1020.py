"""Retry khi CSDL báo 1020 ("Record has changed since last read") ở tầng DB access.

Bối cảnh: 1020 là mã **chỉ có ở MariaDB**, xảy ra khi một transaction đã đọc một hàng rồi hàng
đó bị transaction khác đổi trước khi câu ghi chạy (đua thật: thu hồi tin ↔ điền kích thước ảnh
khi chạy backfill, hai tab cùng đánh dấu đã đọc, ...). `db.DEADLOCK_ERRNOS` đã gồm 1020, nhưng
chỉ 5 hàm ghi (đều khoá hai người) được bọc `_retry_on_deadlock`; các đường ghi idempotent khác
vẫn ném lỗi ra ngoài ⇒ client nhận 500 thay vì được thử lại.

Cách kiểm: tiêm `mysql.connector.Error(errno=1020)` vào lần gọi `connection_scope()` **đầu tiên**
của hàm cần kiểm, rồi khẳng định hàm vẫn hoàn thành (đã thử lại) và dữ liệu đúng.
"""

import mysql.connector
import pytest

import db
from conftest import be_friends, make_user


def _db_error(errno: int) -> mysql.connector.Error:
    return mysql.connector.Error(errno=errno, msg=f"lỗi giả errno={errno}")


@pytest.fixture()
def inject_error(monkeypatch):
    """`inject_error["enable"](errno, times)`: `times` lần gọi `connection_scope()` kế tiếp ném lỗi.

    `inject_error["calls"]` chỉ đếm số lần gọi SAU khi `enable` (setup của test không tính).
    """

    real = db.connection_scope

    class _State(dict):
        def enable(self, errno: int, times: int) -> None:
            self["errno"] = errno
            self["remaining"] = times
            self["calls"] = 0

    state = _State(errno=None, remaining=0, calls=0)

    def fake():
        state["calls"] += 1
        if state["remaining"] > 0:
            state["remaining"] -= 1
            raise _db_error(state["errno"])
        return real()

    monkeypatch.setattr(db, "connection_scope", fake)
    return state


def _pair():
    an = make_user("a@example.com", "Nguyễn Văn A")
    binh = make_user("b@example.com", "Trần Thị B")
    be_friends(an["id"], binh["id"])
    return an, binh


def test_set_attachment_dimensions_retries_after_1020(inject_error):
    """Backfill điền kích thước có thể chạm 1020 khi tin đang bị thu hồi ở tab khác."""
    an, binh = _pair()
    message_id = db.send_image_message(
        an["id"], binh["id"], "2026/11/abc.png", "image/png", 1234
    )  # width/height mặc định None ⇒ dòng đang NULL, đúng cảnh backfill gặp
    inject_error.enable(1020, 1)

    assert db.set_attachment_dimensions(message_id, 300, 2000) is True
    assert inject_error["calls"] == 2, "phải gọi lại sau lỗi 1020"


def test_mark_read_retries_after_1020(inject_error):
    """Hai tab cùng đánh dấu đã đọc ⇒ một tab có thể chạm 1020."""
    an, binh = _pair()
    last_id = db.send_message(an["id"], binh["id"], "tin mới nhất")
    inject_error.enable(1020, 1)

    assert db.mark_read(an["id"], binh["id"]) == last_id
    assert inject_error["calls"] == 2


def test_set_typing_retries_after_1020(inject_error):
    """Tín hiệu đang nhập ghi rất thường xuyên ⇒ 1020 ở đây không được làm hỏng request."""
    an, binh = _pair()
    inject_error.enable(1020, 1)

    db.set_typing(an["id"], binh["id"])

    calls = inject_error["calls"]
    assert calls == 2
    assert db.is_typing(an["id"], binh["id"]) is True


def test_revoke_message_retries_after_1020(inject_error):
    """Thu hồi tin (xoá dòng `message_attachments`) đua với backfill UPDATE cùng hàng."""
    an, binh = _pair()
    message_id = db.send_image_message(
        an["id"], binh["id"], "2026/11/xyz.png", "image/png", 4321, width=300, height=2000
    )
    inject_error.enable(1020, 1)

    revoked, storage_name = db.revoke_message(an["id"], binh["id"], message_id)

    assert revoked is True and storage_name == "2026/11/xyz.png"
    assert inject_error["calls"] == 2


def test_wrapped_function_retries_after_1020(inject_error):
    """Hàm đã bọc từ trước (`set_pinned`) là mốc so sánh: cũng phải thử lại đúng 2 lần."""
    an, binh = _pair()
    message_id = db.send_message(an["id"], binh["id"], "tin để ghim")
    inject_error.enable(1020, 1)

    assert db.set_pinned(an["id"], binh["id"], message_id, True) is True
    assert inject_error["calls"] == 2


def test_retry_gives_up_after_max_attempts(inject_error):
    """1020 ở MỌI lần thử ⇒ dừng đúng `DEADLOCK_MAX_ATTEMPTS` lần rồi ném lỗi ra ngoài."""
    an, binh = _pair()
    inject_error.enable(1020, db.DEADLOCK_MAX_ATTEMPTS)

    with pytest.raises(mysql.connector.Error) as excinfo:
        db.set_typing(an["id"], binh["id"])

    assert excinfo.value.errno == 1020
    assert inject_error["calls"] == db.DEADLOCK_MAX_ATTEMPTS


def test_non_retryable_errno_is_not_retried(inject_error):
    """Lỗi KHÁC 1020/1213/1205 không được thử lại (tránh che lỗi thật)."""
    an, binh = _pair()
    inject_error.enable(1062, 1)  # trùng khoá — lỗi thật, không được thử lại

    with pytest.raises(mysql.connector.Error):
        db.set_typing(an["id"], binh["id"])

    assert inject_error["calls"] == 1
