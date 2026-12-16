#!/usr/bin/env python3
"""Sinh **bộ dữ liệu tái lập được** cho WebChat vào một database cách ly (Phase 5).

Mục đích: đo kế hoạch truy vấn / độ trễ / số dòng đọc trên dữ liệu có phân bố **giống
thật** (nhiều người dùng, tên trùng nhau, vài hội thoại rất đông tin và rất nhiều hội
thoại lèo tèo) thay vì vài chục dòng mẫu.

Tính tái lập: mọi id đều được gán tường minh và toàn bộ ngẫu nhiên đi qua một
``random.Random(seed)`` duy nhất, nên cùng bộ tham số luôn cho cùng dữ liệu.

Ví dụ::

    python scripts/seed_dataset.py --db webchat_db_perf \\
        --users 2000 --pairs 3000 --messages 300000
    python scripts/seed_dataset.py --db webchat_db_perf --drop   # xoá trước khi dựng lại

Script này **chỉ** ghi dữ liệu; nó không dùng ``db.py`` (không cần pool của app) và không
bao giờ chạm database của app trừ khi ``--db`` trỏ đúng vào tên đó.
"""

from __future__ import annotations

import argparse
import os
import random
import sys
from datetime import datetime, timedelta
from pathlib import Path

import mysql.connector as mc

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA = REPO_ROOT / "schema.sql"

#: Họ tên trong một lớp học thật: nhiều người trùng tên (để test giữ danh tính người dùng
#: trên dashboard) và không ai có email trùng.
GIVEN_NAMES = (
    "Nguyễn Văn An", "Trần Thị Bình", "Lê Văn Cường", "Phạm Thị Dung", "Hoàng Văn Em",
    "Vũ Thị Giang", "Đặng Văn Hùng", "Bùi Thị Ính", "Đỗ Văn Khánh", "Ngô Thị Lan",
    "Nguyễn Văn An", "Trần Thị Bình", "Nguyễn Văn An", "Lê Thị Mai", "Phạm Văn Nam",
    "Hoàng Thị Oanh", "Vũ Văn Phúc", "Đặng Thị Quỳnh", "Bùi Văn Sơn", "Đỗ Thị Trang",
    "Nguyễn Thị Uyên", "Trần Văn Việt", "Lê Văn An", "Phạm Thị Xuân", "Hoàng Văn Yên",
)
LANGUAGES = ("Vietnamese", "English", "Japanese", "Korean", "Chinese", "French")
LOCATIONS = ("Hà Nội", "Đà Nẵng", "TP. Hồ Chí Minh", "Cần Thơ", "Huế", "Hải Phòng")
EMOJIS = ("👍", "❤️", "😂", "😮", "😢", "🎉")
WORDS = (
    "học", "bài", "ngày", "bạn", "trường", "giáo", "viên", "từ", "vựng", "ngữ",
    "pháp", "luyện", "thi", "buổi", "sáng", "chiều", "tối", "cảm", "ơn", "vui",
)

DAY = timedelta(days=1)


def _connect(db_name: str | None):
    """Kết nối MySQL admin (mặc định root@localhost), hoặc bỏ trống database."""
    cfg = {
        "host": os.getenv("DB_HOST", "localhost"),
        "port": int(os.getenv("DB_PORT", "3306")),
        "user": os.getenv("DB_USER", "root"),
        "password": os.getenv("DB_PASSWORD", ""),
        "autocommit": True,
    }
    if db_name:
        cfg["database"] = db_name
    return mc.connect(**cfg)


def _schema_statements(db_name: str) -> list[str]:
    """Đọc schema.sql, thay tên database bằng ``db_name``, tách thành câu lệnh."""
    content = SCHEMA.read_text(encoding="utf-8").replace("webchat_db", db_name)
    return [stmt.strip() for stmt in content.split(";") if stmt.strip()]


def create_schema(conn, db_name: str) -> None:
    """Tạo database ``db_name`` từ schema.sql (thay tên DB)."""
    cursor = conn.cursor()
    for stmt in _schema_statements(db_name):
        cursor.execute(stmt)
    cursor.close()


def _insert_many(conn, sql: str, rows: list[tuple], chunk: int = 2000) -> None:
    """INSERT nhiều dòng theo lô (executemany theo từng lô để giới hạn bộ nhớ)."""
    if not rows:
        return
    cursor = conn.cursor()
    for start in range(0, len(rows), chunk):
        cursor.executemany(sql, rows[start : start + chunk])
    cursor.close()


def _body(rng: random.Random, short: bool = False) -> str:
    n = rng.randint(1, 4) if short else rng.randint(3, 40)
    return " ".join(rng.choice(WORDS) for _ in range(n))


def build_dataset(
    conn,
    *,
    users: int,
    pairs: int,
    messages: int,
    seed: int = 20260501,
    days: int = 180,
    conv_alpha: float = 1.4,
    reaction_rate: float = 0.15,
    attachment_rate: float = 0.08,
    block_rate: float = 0.02,
) -> dict[str, int]:
    """Dựng dữ liệu vào ``conn`` (đã trỏ vào database đã có schema).

    Phân bố:
      - ``users`` người, họ tên lấy từ một danh sách **có trùng** (nhiều người cùng tên).
      - ``pairs`` cặp bạn bè (một dòng ``friend_requests`` status ``accepted``).
      - ``messages`` tin nhắn chia theo luật luỹ thừa bậc ``conv_alpha`` trên các cặp: vài
        hội thoại rất đông, phần lớn lèo tèo. Mốc thời gian rải trong ``days`` ngày.
      - ``reaction_rate`` / ``attachment_rate`` tỉ lệ tin có cảm xúc / có ảnh.
      - ``block_rate`` tỉ lệ cặp bị chặn một chiều.

    Returns:
        dict đếm số dòng đã ghi theo bảng.
    """
    if users < 2 or pairs < 1 or messages < 1:
        raise ValueError("cần users >= 2, pairs >= 1, messages >= 1")
    if pairs > users * (users - 1) // 2:
        raise ValueError("số cặp vượt số cặp phân biệt có thể có")

    rng = random.Random(seed)
    # Dữ liệu trải trên ``days`` ngày **kết thúc ở hôm nay** để các truy vấn theo khoảng ngày
    # của dashboard (7/30/366 ngày) có dữ liệu thật để đo. Bộ số đo vì thế phụ thuộc ngày
    # chạy — chấp nhận được và ghi rõ trong báo cáo.
    base = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=days)

    # ---- users ---------------------------------------------------------------
    user_rows = []
    for uid in range(1, users + 1):
        name = GIVEN_NAMES[(uid - 1) % len(GIVEN_NAMES)]
        native = LANGUAGES[(uid * 7) % len(LANGUAGES)]
        learn = LANGUAGES[(uid * 3 + 1) % len(LANGUAGES)]
        user_rows.append(
            (
                uid,
                f"user{uid}@example.com",
                "$2b$12$" + "x" * 53,  # hash giả, không cần đăng nhập trong đo lường
                name,
                f"bio {uid}",
                LOCATIONS[uid % len(LOCATIONS)],
                native,
                learn,
                1,
                base + timedelta(seconds=uid),
                base + timedelta(days=rng.randint(0, days)),
            )
        )
    _insert_many(
        conn,
        "INSERT INTO users (id, email, password_hash, full_name, bio, location,"
        " native_language, learning_language, is_onboarded, created_at, last_seen_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        user_rows,
    )

    # ---- friend_requests (accepted) -----------------------------------------
    seen: set[tuple[int, int]] = set()
    pair_list: list[tuple[int, int]] = []
    while len(pair_list) < pairs:
        a = rng.randint(1, users)
        b = rng.randint(1, users)
        if a == b:
            continue
        key = (min(a, b), max(a, b))
        if key in seen:
            continue
        seen.add(key)
        pair_list.append(key)
    started = base + timedelta(days=rng.randint(0, days // 2))
    _insert_many(
        conn,
        "INSERT INTO friend_requests (id, sender_id, recipient_id, status, created_at,"
        " responded_at) VALUES (%s, %s, %s, 'accepted', %s, %s)",
        [
            (idx, a, b, started + timedelta(seconds=idx), started + timedelta(seconds=idx + 60))
            for idx, (a, b) in enumerate(pair_list, start=1)
        ],
    )

    # ---- messages ------------------------------------------------------------
    # Trọng số luỹ thừa, gán ngẫu nhiên cho các cặp (không để cặp đầu tiên luôn đông nhất).
    weights = [1.0 / ((rank + 1) ** conv_alpha) for rank in range(pairs)]
    rng.shuffle(weights)
    total_weight = sum(weights)
    targets = [max(1, round(messages * w / total_weight)) for w in weights]
    # Bù chênh lệch làm tròn vào hội thoại **đông nhất** để tổng đúng bằng ``messages`` và
    # không đẩy một hội thoại nhỏ xuống 0 (chênh lệch có thể hàng nghìn vì mỗi cặp lèo tèo
    # được nâng lên tối thiểu 1 tin).
    largest = max(range(pairs), key=lambda index: targets[index])
    targets[largest] += messages - sum(targets)
    if min(targets) < 1:
        raise ValueError("tham số làm phân bố tin nhắn không hợp lệ")

    pairs_by_message_owner: list[list[int]] = [[] for _ in range(pairs)]
    msg_rows: list[tuple] = []
    reaction_rows: list[tuple] = []
    attachment_rows: list[tuple] = []
    message_id = 0
    for pair_index, (a, b) in enumerate(pair_list):
        count = targets[pair_index]
        ids: list[int] = []
        pinned_used = 0  # trần MAX_PINNED_PER_CONVERSATION = 5 của ứng dụng
        for _ in range(count):
            message_id += 1
            ids.append(message_id)
            sender = a if rng.random() < 0.5 else b
            created = base + timedelta(seconds=rng.randint(0, days * 86400))
            reply_to = rng.choice(ids[:-1]) if len(ids) > 1 and rng.random() < 0.1 else None
            deleted = rng.random() < 0.03
            # Thu hồi tin (xoá mềm) xoá luôn ghim/cảm xúc/đính kèm — đúng như revoke_message.
            pinned = None
            if not deleted and pinned_used < 5 and rng.random() < 0.02:
                pinned = created + timedelta(minutes=1)
                pinned_used += 1
            msg_rows.append(
                (
                    message_id, a, b, sender, _body(rng), reply_to,
                    f"op-{message_id:08d}" if rng.random() < 0.4 else None,
                    created,
                    created + timedelta(seconds=30) if rng.random() < 0.5 else None,
                    None,
                    created + timedelta(minutes=5) if deleted else None,
                    pinned,
                )
            )
            if deleted:
                continue
            if rng.random() < reaction_rate:
                reaction_rows.append((message_id, sender, rng.choice(EMOJIS), created))
                # ~25% tin có cảm xúc được CẢ HAI người thả (khoá chính chống trùng per-user).
                if rng.random() < 0.25:
                    other = b if sender == a else a
                    reaction_rows.append((message_id, other, rng.choice(EMOJIS), created))
            if rng.random() < attachment_rate:
                width, height = rng.choice([(800, 600), (1200, 900), (640, 480), (1080, 1080)])
                attachment_rows.append(
                    (
                        message_id, f"{message_id:032x}.png", "image/png",
                        rng.randint(20_000, 2_000_000), width, height,
                        f"{message_id:064x}"[-64:], created,
                    )
                )
        pairs_by_message_owner[pair_index] = ids

    _insert_many(
        conn,
        "INSERT INTO messages (id, user_a_id, user_b_id, sender_id, body, reply_to_id,"
        " client_op_id, created_at, delivered_at, edited_at, deleted_at, pinned_at)"
        " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
        msg_rows,
    )
    _insert_many(
        conn,
        "INSERT INTO message_reactions (message_id, user_id, emoji, created_at)"
        " VALUES (%s, %s, %s, %s)",
        reaction_rows,
    )
    _insert_many(
        conn,
        "INSERT INTO message_attachments (message_id, storage_name, mime, byte_size,"
        " width, height, sha256, created_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
        attachment_rows,
    )

    # ---- chat_states: ~70% số cặp, mỗi chiều một con trỏ đọc -----------------
    state_rows = []
    for pair_index, (a, b) in enumerate(pair_list):
        if rng.random() >= 0.7:
            continue
        ids = pairs_by_message_owner[pair_index]
        cut = ids[int(len(ids) * rng.uniform(0.3, 0.95))]
        state_rows.append((a, b, cut))
        state_rows.append((b, a, cut))
    _insert_many(
        conn,
        "INSERT INTO chat_states (user_id, peer_id, last_read_message_id, updated_at)"
        " VALUES (%s, %s, %s, NOW())",
        state_rows,
    )

    # ---- user_blocks: một tỉ lệ nhỏ cặp bị chặn một chiều ---------------------
    blocked = 0
    for (a, b) in pair_list:
        if rng.random() < block_rate:
            conn.cursor().execute(
                "INSERT IGNORE INTO user_blocks (blocker_id, blocked_id) VALUES (%s, %s)",
                (a, b),
            )
            blocked += 1

    # ---- typing_state: vài tín hiệu đang gõ ----------------------------------
    typing_rows = [(uid, (uid % users) + 1) for uid in range(1, min(users, 20) + 1)]
    _insert_many(
        conn,
        "INSERT INTO typing_state (user_id, peer_id, typing_at) VALUES (%s, %s, NOW())",
        typing_rows,
    )

    return {
        "users": len(user_rows),
        "friend_requests": len(pair_list),
        "messages": len(msg_rows),
        "message_reactions": len(reaction_rows),
        "message_attachments": len(attachment_rows),
        "chat_states": len(state_rows),
        "user_blocks": blocked,
        "typing_state": len(typing_rows),
    }


def _scale_counts(scale: str) -> tuple[int, int, int]:
    """Bộ ba (users, pairs, messages) cho từng mức ``--scale``."""
    return {
        "small": (200, 300, 20_000),
        "medium": (1_000, 1_500, 120_000),
        "large": (2_000, 3_000, 500_000),
    }[scale]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Sinh dữ liệu đo lường cho WebChat")
    parser.add_argument("--db", default="webchat_db_perf", help="database đích (cách ly)")
    parser.add_argument("--scale", choices=("small", "medium", "large"), default="medium")
    parser.add_argument("--users", type=int, default=None)
    parser.add_argument("--pairs", type=int, default=None)
    parser.add_argument("--messages", type=int, default=None)
    parser.add_argument("--days", type=int, default=180)
    parser.add_argument("--seed", type=int, default=20260501)
    parser.add_argument("--drop", action="store_true", help="xoá database trước khi dựng")
    parser.add_argument("--recreate", action="store_true", help="dựng lại schema (xoá dữ liệu cũ)")
    args = parser.parse_args(argv)

    default_users, default_pairs, default_messages = _scale_counts(args.scale)
    users = args.users if args.users is not None else default_users
    pairs = args.pairs if args.pairs is not None else default_pairs
    messages = args.messages if args.messages is not None else default_messages

    if args.db == "webchat_db":
        print("TỪ CHỐI: không ghi dữ liệu đo lường vào database thật webchat_db.", file=sys.stderr)
        return 2

    admin = _connect(None)
    cursor = admin.cursor()
    if args.drop:
        cursor.execute(f"DROP DATABASE IF EXISTS `{args.db}`")
    cursor.execute(
        f"CREATE DATABASE IF NOT EXISTS `{args.db}` CHARACTER SET utf8mb4"
        " COLLATE utf8mb4_unicode_ci"
    )
    cursor.close()
    admin.close()

    conn = _connect(args.db)
    try:
        if args.recreate:
            cursor = conn.cursor()
            cursor.execute("SET FOREIGN_KEY_CHECKS = 0")
            for table in (
                "message_attachments", "message_reactions", "chat_states", "typing_state",
                "user_blocks", "messages", "friend_requests", "users",
            ):
                try:
                    cursor.execute(f"TRUNCATE TABLE `{table}`")
                except mc.Error:
                    pass
            cursor.execute("SET FOREIGN_KEY_CHECKS = 1")
            cursor.close()
        create_schema(conn, args.db)
        conn.cursor().execute(f"USE `{args.db}`")

        started = datetime.now()
        counts = build_dataset(
            conn,
            users=users,
            pairs=pairs,
            messages=messages,
            seed=args.seed,
            days=args.days,
        )
        elapsed = (datetime.now() - started).total_seconds()
    finally:
        conn.close()

    print(f"database: {args.db}  (scale={args.scale}, seed={args.seed}, {elapsed:.1f}s)")
    for table, count in counts.items():
        print(f"  {table:22s} {count:>9,}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
