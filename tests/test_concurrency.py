"""Test đồng thời: 10 thread ghi log_api_usage không mất dữ liệu."""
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


def test_10_threads_write_all_rows():
    errors: list[Exception] = []
    barrier = threading.Barrier(10)

    def worker(i: int) -> None:
        try:
            barrier.wait(timeout=20)  # cùng ghi một lúc
            db.log_api_usage(
                session_id=f"thr-{i}",
                provider="openai",
                model_name="gpt-4o-mini",
                prompt_tokens=i,
                completion_tokens=i * 2,
                latency_ms=100 + i,
                request_size_bytes=1000 + i,
                response_size_bytes=2000 + i,
            )
        except Exception as e:  # noqa: BLE001 - gom mọi lỗi để báo cáo
            errors.append(e)

    before = _threads_connected()
    threads = [threading.Thread(target=worker, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=60)

    assert errors == [], f"thread gặp lỗi: {errors}"
    assert all(not t.is_alive() for t in threads)

    df = db.fetch_usage_data()
    assert len(df) == 10, f"mất dữ liệu: chỉ có {len(df)} dòng"
    assert sorted(df["session_id"]) == sorted(f"thr-{i}" for i in range(10))
    # total_tokens của từng dòng đúng
    for _, row in df.iterrows():
        assert row["total_tokens"] == row["prompt_tokens"] + row["completion_tokens"]
    # không rò connection sau khi các thread kết thúc
    assert _threads_connected() - before <= 1
