# Cơ sở dữ liệu

## Bảng

`schema.sql` tạo database `webchat_db` và **8 bảng** (bảng mới nhất là `message_attachments`):

- `users` — tài khoản (`email` duy nhất, `password_hash`, `role` ENUM(`user`/`admin`)), hồ sơ,
  `is_onboarded`, `last_seen_at` (chỉ ghi nhiều nhất một lần mỗi 30 giây),
  `session_version` (tăng mỗi lần đổi mật khẩu; cookie phiên mang `sv`, lệch là bị đăng xuất).
- `friend_requests` — một dòng cho mỗi cặp (`UNIQUE(sender_id, recipient_id)`), `status` ENUM, hai id đều là khoá ngoại.
- `messages` — `user_a_id < user_b_id` (CHECK) nên mỗi cặp luôn dùng chung một cuộc trò chuyện,
  `reply_to_id` là khoá ngoại trỏ về chính bảng, `edited_at`, `deleted_at` (xoá mềm),
  `pinned_at` (NULL = chưa ghim; thu hồi tin thì đặt lại NULL),
  `client_op_id` (mã thao tác do client sinh, `NULL` = client không gửi mã; khoá duy nhất
  `UNIQUE(sender_id, client_op_id)` nên **gửi lại cùng mã chỉ tạo một tin**, kể cả khi hai lần gửi
  chạy song song), `delivered_at` (`NULL` = **chưa có bằng chứng** người nhận đã nhận tin; chỉ được
  ghi khi người nhận ack qua socket `delivered`).
- `message_attachments` — **một ảnh cho mỗi tin**: `message_id` là khoá chính **và** khoá ngoại trỏ
  `messages` (`ON DELETE CASCADE`), `storage_name` (tên file do server sinh), `mime`, `byte_size`,
  `width`/`height` (kích thước ảnh **sau khi áp EXIF Orientation**; `NULL` = chưa đo — điền bằng
  `scripts/backfill_image_dims.py`), `sha256` (hex SHA-256 của bytes sau xử lý; `NULL` = ảnh cũ
  chưa backfill), `created_at`. Thu hồi tin xoá hàng và file trong `app.py` (xem [images.md](images.md)).
- `user_blocks` — `(blocker_id, blocked_id)` là khoá chính, FK `ON DELETE CASCADE`, CHECK không tự
  chặn mình; chặn một chiều nhưng hiệu ứng hai chiều (lời mời, gợi ý, tìm kiếm), hộp thư chỉ của
  người chặn bị ẩn.
- `chat_states` — theo từng người và người bạn: `last_read_message_id` (đếm tin chưa đọc, “Đã xem”).
- `message_reactions` — một dòng cho mỗi người và mỗi tin (`PRIMARY KEY (message_id, user_id)`), nên
  chính cơ sở dữ liệu chặn trùng khi ai đó đổi emoji; `emoji` chỉ nhận giá trị trong
  `db.VALID_REACTIONS` và chỉ hai người trong cuộc trò chuyện được thả. Thu hồi tin thì xoá các dòng này.
- `typing_state` — một dòng cho mỗi người với `typing_at`; quá vài giây (6 giây) thì coi như hết hiệu lực.

## Index

Mỗi index dưới đây phục vụ một truy vấn cụ thể đã **đo** (xem mục Hiệu năng); không có index
"để dành".

| Index | Phục vụ |
|---|---|
| `idx_messages_room (user_a_id, user_b_id, id)` | đọc/đếm tin của một hội thoại, phân trang theo `id` |
| `idx_messages_pinned (user_a_id, user_b_id, pinned_at)` | panel tin ghim (tối đa 5 tin/hội thoại) — không có nó thì quét cả hội thoại |
| `idx_messages_created_at (created_at)` | lọc theo khoảng ngày (dashboard) |
| `idx_messages_sender (sender_id, created_at)` | tin theo người gửi |
| `idx_messages_reply (reply_to_id)` | tin được trả lời |
| `uq_messages_op (sender_id, client_op_id)` | chống gửi trùng khi thử lại |
| `fk_messages_user_b (user_b_id)` | khoá ngoại + hướng "tôi là `user_b_id`" của `(user_a_id = ? OR user_b_id = ?)` |
| `idx_chat_states_peer (peer_id)`, `idx_typing_state_at (typing_at)` | khoá ngoại / dọn tín hiệu cũ |

## Hiệu năng

Số đo dưới đây lấy từ một database **cách ly** dựng bằng script trong repo (không phải database
thật), trên MySQL **8.4.13** (InnoDB, `innodb_buffer_pool_size` 128 MB), máy chạy một mình:

```bash
python scripts/seed_dataset.py --db webchat_db_perf --scale medium   # ~4 giây
python scripts/measure_db.py --db webchat_db_perf --repeat 5 --memory --json /tmp/do.json
```

Bộ dữ liệu `medium`: **1.000 người** (họ tên lấy từ một danh sách **có trùng** — "Nguyễn Văn An"
xuất hiện 120 lần), **1.500 cặp bạn bè**, **120.000 tin nhắn** trải 180 ngày kết thúc ở hôm nay
(phân bố luỹ thừa: cặp đông nhất 40.346 tin, 40 cặp chỉ 1 tin), 21.941 cảm xúc (≤ 2/tin),
9.359 ảnh, 2.092 con trỏ "đã đọc", 36 cặp bị chặn. Sinh theo `--seed` cố định nên tái lập được.

### Trước khi thêm `idx_messages_pinned` (trung vị của 5 lần chạy)

| Truy vấn (`db.*`) | ms | Kế hoạch / dòng đọc |
|---|---|---|
| `count_unread` (người đông nhất, 40k tin) | **22,5** | **Table scan** 120.034 dòng |
| `count_unread` (người trung bình) | 0,6 | index merge (`idx_messages_room` + `fk_messages_user_b`), 4 dòng |
| `get_conversations` (người đông nhất, limit 20) | **26,8** | covering index scan 120.034 dòng + bảng tạm |
| `get_conversations` (người trung bình) | 1,2 | index merge, 4 dòng |
| `fetch_poll_batch` (200 + 20 gần nhất + 5 ghim) | **32,1** | nhánh ghim quét **40.346** dòng để tìm `pinned_at` |
| `fetch_messages` (200 tin, id ASC) | 2,7 | `idx_messages_room` (reverse), 200 dòng |
| `fetch_messages` (tìm trong hội thoại) | 3,1 | `idx_messages_room` + lọc `LIKE`, 316 dòng |
| `get_chat_context` / `search_users` / `get_recommended_users` | 0,8 / 1,3 / 1,9 | đều dùng index, ≤ 999 dòng |
| `fetch_overview` (dashboard) | **126,5** | 4 lần quét toàn bảng + nhóm 120.034 dòng |
| `fetch_messages_between` 7 ngày / 30 ngày | 14,7 / 71,5 | `idx_messages_created_at`, ≈ 4,4k / 19,8k dòng |
| `fetch_messages_between` 366 ngày | — | ≈ 116k dòng → **15,5 MiB** trong pandas |

Điểm nóng là hai chỗ dùng `(user_a_id = ? OR user_b_id = ?)`: khi phần tin của người dùng là một
tỉ lệ lớn của bảng, MySQL bỏ index-merge và **quét toàn bảng** (`count_unread`) hoặc quét cả index
(`get_conversations`).

### Đã thêm: `idx_messages_pinned`

`fetch_poll_batch` có một nhánh tìm tin ghim bằng `WHERE user_a_id = ? AND user_b_id = ? AND
pinned_at IS NOT NULL ... ORDER BY pinned_at DESC LIMIT 5`; không có index, MySQL quét **mọi** tin
của hội thoại rồi mới lọc `pinned_at`. Đây là câu chạy mỗi lần mở chat và mỗi nhịp poll.

| | trước | sau |
|---|---|---|
| `fetch_poll_batch` (cả câu gộp) | 32,1 ms | **4,2 ms** (7,6×) |
| riêng nhánh tin ghim | 27,6 ms | **0,15 ms** |
| kế hoạch nhánh ghim | quét 40.346 dòng | `range` trên `idx_messages_pinned`, **5 dòng** |

Được canh bằng `tests/test_perf_index.py::test_pinned_panel_reads_the_pinned_index_not_the_whole_conversation`
(EXPLAIN câu SQL thật do `db.fetch_poll_batch` phát ra) và `tests/test_schema.py::test_required_indexes`.

### Đã cân nhắc và **KHÔNG** thêm (đo không lợi)

| Đề xuất | Số đo | Kết luận |
|---|---|---|
| `messages (user_b_id, user_a_id, id)` | `count_unread` 18,5 → 18,7 ms; `get_conversations` 26,3 → 26,0 ms | không cải thiện (planner vẫn chọn quét) |
| `messages (sender_id, user_a_id, user_b_id, id)` | không đổi | không dùng tới |
| Viết lại `count_unread` bằng `UNION ALL` hai phía | 18,9 → **28,8** ms (materialize 19.583 dòng) | **chậm hơn** |
| Viết lại `get_conversations` (UNION + `GROUP BY`) | 26,8 → 26,0 ms, vẫn bảng tạm | không lợi, SQL phức tạp hơn |
| Gộp số liệu dashboard bằng SQL (`GROUP BY DATE(created_at)`, `GROUP BY sender_id`) | 16 ms + 108 ms + 13 ms = **137 ms** so với 71 ms (30 ngày) của một lần đọc | không lợi; chỉ đáng làm nếu phải cắt bộ nhớ |

### Khoảng trống đã biết (đo được, chưa xử lý)

- **`count_unread` và `get_conversations` tăng theo TỔNG số tin**, không theo số tin của người dùng:
  người chỉ có 3 hội thoại vẫn chịu 22–27 ms khi bảng có 120k tin. Đếm chính xác buộc phải đi qua
  mọi tin của người đó, nên cách sửa đúng là **bảng tổng hợp theo cặp** (`last_message_id`,
  `unread_count`) cập nhật khi gửi/đọc — thay đổi lớn, **hoãn** cho tới khi có nhu cầu thật.
- **Dashboard đọc cả khoảng ngày vào pandas**: 366 ngày × 116k tin = **15,5 MiB** cho một request;
  chi phí tăng tuyến tính theo số tin trong khoảng. Route đã chặn khoảng ở 366 ngày
  (`CHART_MAX_DAYS`). Khi bảng lớn hơn, việc cần làm là gộp số liệu ngay trong SQL (đã đo, xem trên).
- `fetch_overview` (126 ms) gồm 4 lần quét toàn bảng cho các `COUNT(*)` chính xác — không có index
  nào giúp `COUNT` không điều kiện theo `deleted_at`; chỉ giảm được bằng bảng tổng hợp.

### Pool, giao dịch và khoá (đo trên cùng bộ dữ liệu)

- **Pool**: `POOL_SIZE = 5`; 100 lời gọi tuần tự chỉ dùng **5** `connection_id` khác nhau (có tái sử
  dụng). Hết pool thì chờ `POOL_WAIT_ATTEMPTS × POOL_WAIT_SECONDS` (~2 s) rồi báo lỗi thân thiện.
- **Đồng thời**: 20 luồng × 10 lần `send_message` = 200 tin trong **159 ms**, **0 lỗi**;
  `Threads_connected` giữ nguyên 6 trước và sau (không rò kết nối).
- **Khoá/deadlock**: mọi hàm ghi chạm hai người đều khoá hàng `users` theo chiều tăng id
  (`db._lock_users`) trước mọi câu ghi hàng con, và các hàm ghi ngắn idempotent được bọc
  `_retry_on_deadlock` (1213/1205/1020, tối đa 3 lần). Đo đua thật: 3 luồng × 60 thao tác
  "chặn ↔ gửi tin" trên cùng một cặp (chặn hai chiều) ⇒ **0 lỗi** lộ ra ngoài.
  `send_message` **không** được bọc retry (chạy lại sau một lỗi đã-commit sẽ tạo tin thứ hai) —
  xem chú thích `db._retry_on_deadlock`.
- **Toàn vẹn tham chiếu**: mọi khoá ngoại khai báo `ON DELETE CASCADE` (riêng `messages.reply_to_id`
  là `SET NULL`); `CHECK` chặn tự nhắn/tự chặn và chặn `user_a_id >= user_b_id`
  (`tests/test_schema.py::test_foreign_keys`, `::test_messages_pair_order_check_constraint`).

## Pool kết nối và chi phí truy vấn

Kết nối lấy từ một pool nhỏ (`db.POOL_SIZE`, reset khi trả về); một lần poll `/api/messages` đầy đủ
chỉ chạy tối đa 3 câu lệnh (người dùng của phiên + ngữ cảnh trò chuyện gộp + tin nhắn/tin mới gộp),
và nhịp tim chỉ ghi khi `last_seen_at` đã cũ hơn 30 giây.

## Migrations

`schema.sql` viết cho cơ sở dữ liệu **mới**. Nếu đã có `webchat_db` tạo bằng bản cũ, chạy các file
trong `migrations/` thay vì xoá dữ liệu:

| File | Thêm gì |
|---|---|
| `001_add_users_role.sql` | cột `users.role` |
| `002_add_message_reactions.sql` | bảng `message_reactions` |
| `003_blocks_pins_session_version.sql` | `users.session_version`, `messages.pinned_at`, bảng `user_blocks` |
| `004_message_attachments.sql` | bảng `message_attachments` (ảnh chat) — không sửa cột/bảng cũ |
| `005_message_attachment_dimensions.sql` | `message_attachments.width/height` (kích thước ảnh để chừa chỗ khi hiển thị) |
| `006_message_attachment_sha256.sql` | `message_attachments.sha256` (SHA-256, nullable cho ảnh cũ) |
| `007_message_op_id_delivery.sql` | `messages.client_op_id` + `messages.delivered_at` + khoá duy nhất `uq_messages_op` |
| `008_messages_pinned_index.sql` | index `idx_messages_pinned (user_a_id, user_b_id, pinned_at)` cho panel tin ghim (xem §Hiệu năng) |

Thứ tự chạy 001 → 008. Mỗi file **idempotent**: chạy hai lần không lỗi và không đổi gì thêm
(MariaDB có `ADD COLUMN IF NOT EXISTS`, MySQL 8 thì không, nên cột được kiểm qua `information_schema`
rồi `PREPARE`/`EXECUTE`; bảng dùng `CREATE TABLE IF NOT EXISTS`).

**Nâng cấp từ bản cũ:** migration `003` thêm `users.session_version`, `messages.pinned_at` và bảng
`user_blocks`. Sau khi chạy, **mọi phiên đăng nhập cũ bị đăng xuất đúng một lần** (cookie cũ không
có `sv` nên không khớp `session_version`) — hãy đăng nhập lại. Migration `004` chỉ thêm bảng mới nên
không ảnh hưởng phiên hay dữ liệu tin nhắn cũ. Migration `005` thêm hai cột `NULL` nên cũng không đổi
dữ liệu; ảnh cũ hiển thị đúng tỉ lệ bằng CSS và có thể giật một lần khi tải, chạy
`python scripts/backfill_image_dims.py` (thêm `--dry-run` để xem trước) để điền kích thước.

Migration `006` chỉ thêm cột, không băm ảnh cũ. Chạy `python scripts/backfill_image_digests.py
--dry-run` rồi bỏ `--dry-run` để điền SHA-256 cho dòng còn `NULL`. Thiếu tệp hoặc sai kích thước
thì giữ `NULL` và báo cáo. Backfill tin cậy nội dung hiện tại, không chứng minh ảnh chưa hỏng từ
trước đó; dump trước 006 vẫn fallback kích thước khi restore. Xem [database-admin.md](database-admin.md).

Migration `007` chỉ thêm cột/khoá, **không đổi dữ liệu tin nhắn cũ**: tin cũ có `client_op_id = NULL`
(nhiều `NULL` không đụng khoá duy nhất) và `delivered_at = NULL` (không tuyên bố "đã nhận" cho tin
cũ). Không cần backfill. Client cũ không gửi `client_op_id` vẫn chạy y như trước.

**Rollback migration 007** (chạy tay, cùng lúc với việc quay lui code — các câu SQL đọc tin đều nhắc
tên hai cột nên schema và code phải đi cùng nhau):

```sql
ALTER TABLE messages DROP INDEX uq_messages_op;
ALTER TABLE messages DROP COLUMN client_op_id;
ALTER TABLE messages DROP COLUMN delivered_at;
```

Rollback **không mất tin nhắn**; chỉ mất mã thao tác và mốc "đã nhận". Sau rollback, gửi lại một
request đã commit sẽ tạo tin thứ hai (hành vi trước Phase 2) — đây là lý do rollback phải đi kèm
quay lui code client.

Migration `008` chỉ thêm **một index**, không đổi cột hay dữ liệu, không cần backfill, và không ảnh
hưởng phiên đăng nhập. DB mới import `schema.sql` đã có sẵn index.

**Rollback migration 008** (chạy tay; **không** cần quay lui code):

```sql
ALTER TABLE messages DROP INDEX idx_messages_pinned;
```

Rollback **không mất dữ liệu**: mọi truy vấn vẫn đúng, chỉ chậm lại như trước 008
(`fetch_poll_batch` ~32 ms thay vì ~4 ms trên bộ dữ liệu đo). Thêm lại index bất kỳ lúc nào bằng
cách chạy lại `008_messages_pinned_index.sql`.

Kiểm thử lược đồ/migration: [testing.md](testing.md) (`tests/test_schema.py`, `tests/test_migration.py`,
`tests/test_message_idempotency.py::test_migration_007_is_idempotent_and_reversible`,
`tests/test_migration.py::test_migration_008_pinned_index_matches_schema_and_is_reversible`).