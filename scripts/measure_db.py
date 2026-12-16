#!/usr/bin/env python3
"""Đo hiệu năng tầng CSDL trên một database đã nạp dữ liệu (Phase 5).

Chạy trên database do ``scripts/seed_dataset.py`` dựng::

    python scripts/seed_dataset.py --db webchat_db_perf --scale medium
    python scripts/measure_db.py --db webchat_db_perf

Với mỗi truy vấn của ứng dụng, script:

1. gọi **đúng hàm trong ``db.py``** (không chép lại SQL) và bắt lấy câu SQL thật đã phát ra;
2. đo thời gian tường và số dòng trả về (chạy ``--repeat`` lần, lấy trung vị);
3. chạy ``EXPLAIN ANALYZE`` trên chính câu SQL đó và in cây kế hoạch (ước lượng **và** số
   dòng thực tế đã đọc/sinh ra) — cơ sở để quyết định thêm/bỏ index.

Dùng ``--json <file>`` để lưu số đo (dùng lại trong báo cáo/so sánh trước–sau).
"""

from __future__ import annotations

import argparse
import json
import os
import statistics
import sys
import time
from contextlib import contextmanager
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


class _Recorder:
    """Ghi lại (sql, params) của mọi ``cursor.execute`` trong một lần đo."""

    def __init__(self) -> None:
        self.current: list[tuple[str, Any]] = []

    def start(self) -> None:
        self.current = []


RECORDER = _Recorder()


class _RecCursor:
    def __init__(self, cursor: Any) -> None:
        self._cursor = cursor

    def execute(self, sql: str, params: Any = None) -> Any:
        RECORDER.current.append((sql, params))
        return self._cursor.execute(sql, params)

    def executemany(self, sql: str, seq: Any) -> Any:
        RECORDER.current.append((sql, seq))
        return self._cursor.executemany(sql, seq)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._cursor, name)

    def __enter__(self) -> "_RecCursor":
        self._cursor.__enter__()
        return self

    def __exit__(self, *exc: Any) -> Any:
        return self._cursor.__exit__(*exc)


class _RecConn:
    def __init__(self, conn: Any) -> None:
        self._conn = conn

    def cursor(self, *args: Any, **kwargs: Any) -> _RecCursor:
        return _RecCursor(self._conn.cursor(*args, **kwargs))

    def __getattr__(self, name: str) -> Any:
        return getattr(self._conn, name)


@contextmanager
def _recorded_scope(real_scope: Callable[..., Any]):
    with real_scope() as conn:
        yield _RecConn(conn)


def _explain_analyze(db_module, sql: str, params: Any) -> str:
    """Chạy ``EXPLAIN ANALYZE`` cho một câu SQL đã bắt được, trả về cây kế hoạch."""
    with db_module.connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute("EXPLAIN ANALYZE " + sql, params or ())
        rows = cursor.fetchall()
    return "\n".join(str(row[0]) for row in rows)


def _result_size(value: Any) -> int:
    if isinstance(value, list):
        return len(value)
    if hasattr(value, "shape"):  # pandas DataFrame/Series: số DÒNG
        return int(getattr(value, "shape")[0])
    if isinstance(value, tuple):
        return sum(len(part) if isinstance(part, list) else 0 for part in value)
    if isinstance(value, dict):
        return len(value)
    return 0


def _median_ms(db_module, func: Callable[[], Any], repeat: int) -> tuple[float, Any]:
    func()  # hâm nóng
    timings = []
    result = None
    for _ in range(repeat):
        RECORDER.start()
        started = time.perf_counter()
        result = func()
        timings.append((time.perf_counter() - started) * 1000)
    return statistics.median(timings), result


def _pick_targets(db_module) -> dict[str, Any]:
    """Chọn người dùng/cặp tiêu biểu: đông nhất, trung bình, và một người lẻ."""
    with db_module.connection_scope() as conn, conn.cursor(dictionary=True) as cursor:
        cursor.execute(
            """
            SELECT user_a_id, user_b_id, COUNT(*) AS c
              FROM messages GROUP BY user_a_id, user_b_id ORDER BY c DESC LIMIT 1
            """
        )
        top = cursor.fetchone()
        cursor.execute(
            "SELECT COUNT(DISTINCT user_a_id, user_b_id) AS pairs FROM messages"
        )
        pairs = int(cursor.fetchone()["pairs"])
        cursor.execute(
            """
            SELECT sender_id, COUNT(*) AS c FROM messages
             GROUP BY sender_id ORDER BY c DESC LIMIT 1
            """
        )
        busiest = int(cursor.fetchone()["sender_id"])
        cursor.execute("SELECT MIN(id) AS lo, MAX(id) AS hi FROM users")
        bounds = cursor.fetchone()
    median_user = (int(bounds["lo"]) + int(bounds["hi"])) // 2
    heavy_a, heavy_b = int(top["user_a_id"]), int(top["user_b_id"])
    with db_module.connection_scope() as conn, conn.cursor() as cursor:
        cursor.execute(
            "SELECT body FROM messages WHERE user_a_id=%s AND user_b_id=%s"
            " AND body <> '' LIMIT 1",
            (heavy_a, heavy_b),
        )
        sample = cursor.fetchone()
    return {
        "heavy_a": heavy_a,
        "heavy_b": heavy_b,
        "heavy_user": busiest,
        "median_user": median_user,
        "pairs": pairs,
        "sample_word": (sample[0].split()[0] if sample else "học"),
    }


def _cases(db_module, t: dict[str, Any]) -> list[tuple[str, Callable[[], Any]]]:
    heavy_a, heavy_b = t["heavy_a"], t["heavy_b"]
    today = date.today()
    return [
        ("count_unread(heavy)", lambda: db_module.count_unread(t["heavy_user"])),
        ("count_unread(median)", lambda: db_module.count_unread(t["median_user"])),
        ("get_conversations(heavy,20)",
         lambda: db_module.get_conversations(t["heavy_user"], limit=20)),
        ("get_conversations(median,20)",
         lambda: db_module.get_conversations(t["median_user"], limit=20)),
        ("fetch_poll_batch(new,200)",
         lambda: db_module.fetch_poll_batch(heavy_a, heavy_b, after_id=0, limit=200)),
        ("fetch_messages(id ASC,200)",
         lambda: db_module.fetch_messages(heavy_a, heavy_b, before_id=0, limit=200)),
        ("fetch_messages(search)",
         lambda: db_module.fetch_messages(heavy_a, heavy_b, limit=200, query=t["sample_word"])),
        ("get_chat_context",
         lambda: db_module.get_chat_context(heavy_a, heavy_b)),
        ("search_users(word)",
         lambda: db_module.search_users(t["median_user"], "học", page=1)),
        ("get_recommended_users(12)",
         lambda: db_module.get_recommended_users(t["median_user"], limit=12)),
        ("fetch_overview", db_module.fetch_overview),
        ("fetch_table_sizes", db_module.fetch_table_sizes),
        ("fetch_messages_between(7d,dashboard)",
         lambda: db_module.fetch_messages_between(today - timedelta(days=6), today, with_body=False)),
        ("fetch_messages_between(30d,dashboard)",
         lambda: db_module.fetch_messages_between(today - timedelta(days=29), today, with_body=False)),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Đo hiệu năng tầng CSDL WebChat")
    parser.add_argument("--db", default="webchat_db_perf")
    parser.add_argument("--repeat", type=int, default=5)
    parser.add_argument("--json", default=None, help="ghi số đo ra file JSON")
    parser.add_argument("--memory", action="store_true", help="đo bộ nhớ pandas của dashboard")
    args = parser.parse_args(argv)

    os.environ["DB_NAME"] = args.db
    os.environ.setdefault("DB_USER", "root")
    os.environ.setdefault("DB_PASSWORD", "")

    import db as db_module  # noqa: PLC0415 — env phải đặt trước khi import

    targets = _pick_targets(db_module)
    print(f"database: {args.db}  cặp={targets['pairs']:,}  "
          f"người đông nhất={targets['heavy_user']}  cặp đông nhất=({targets['heavy_a']},{targets['heavy_b']})")

    real_scope = db_module.connection_scope
    db_module.connection_scope = lambda: _recorded_scope(real_scope)

    records: list[dict[str, Any]] = []
    try:
        for label, func in _cases(db_module, targets):
            ms, result = _median_ms(db_module, func, args.repeat)
            sqls = [(sql, params) for sql, params in RECORDER.current]
            rows = _result_size(result)
            first_sql = sqls[0][0].strip().splitlines()[0][:70] if sqls else ""
            print(f"\n=== {label}\n    {ms:8.2f} ms · {len(sqls)} truy vấn · {rows} dòng trả về · {first_sql}")
            plan = ""
            if sqls:
                plan = _explain_analyze(db_module, sqls[0][0], sqls[0][1])
                for line in plan.splitlines():
                    print("    " + line)
            records.append({"label": label, "ms": round(ms, 3), "queries": len(sqls),
                            "rows": rows, "sql": first_sql, "plan": plan})
    finally:
        db_module.connection_scope = real_scope

    if args.memory:
        df = db_module.fetch_messages_between(
            date.today() - timedelta(days=365), date.today(), with_body=False
        )
        deep = int(df.memory_usage(deep=True).sum())
        print(f"\n=== bộ nhớ dashboard (365 ngày): {len(df):,} dòng · "
              f"{deep / (1024 * 1024):.1f} MiB")
        records.append({"label": "dashboard_memory_365d", "rows": len(df),
                        "memory_bytes": deep})

    if args.json:
        Path(args.json).write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nđã ghi {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
