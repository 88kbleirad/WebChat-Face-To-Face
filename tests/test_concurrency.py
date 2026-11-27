"""Test đồng thời: 10 thread gửi tin nhắn không mất dữ liệu, không rò connection."""

import threading

from conftest import _admin_connect

import db


def _threads_connected() -> int:
    conn = _admin_connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW STATUS LIKE 'Threads_connected'")
            return int(cur.fetchone()[1])
    finally:
        conn.close()


def _make_users(count: int) -> list[dict]:
    from conftest import make_user

    return [make_user(f"user{i}@example.com", f"Người {i}") for i in range(count)]


def test_10_threads_send_messages_without_data_loss():
    senders = _make_users(10)
    recipient = senders[0]  # nhận tin từ 9 người còn lại + chính mình không tính
    errors: list[Exception] = []
    barrier = threading.Barrier(10)

    def worker(index: int) -> None:
        try:
            barrier.wait(timeout=20)  # cùng gửi một lúc
            sender = senders[index]
            target = senders[(index + 1) % 10]
            db.send_message(sender["id"], target["id"], f"tin {index}")
        except Exception as e:  # noqa: BLE001 - gom mọi lỗi để báo cáo
            errors.append(e)

    before = _threads_connected()
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert errors == [], f"thread gặp lỗi: {errors}"
    assert all(not thread.is_alive() for thread in threads)

    # mỗi người i gửi đúng 1 tin cho người i+1
    for index, sender in enumerate(senders):
        target = senders[(index + 1) % 10]
        messages = db.fetch_messages(sender["id"], target["id"])
        assert [m["body"] for m in messages] == [f"tin {index}"], f"mất dữ liệu ở thread {index}"

    # không rò connection sau khi các thread kết thúc
    assert _threads_connected() - before <= 1
    assert recipient["id"] > 0
