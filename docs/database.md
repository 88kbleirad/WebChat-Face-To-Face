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

Index phủ cặp trò chuyện (`user_a_id, user_b_id, id`), lọc theo ngày (`created_at`), người gửi,
tin được trả lời và tra cứu tin chưa đọc.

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

Thứ tự chạy 001 → 007. Mỗi file **idempotent**: chạy hai lần không lỗi và không đổi gì thêm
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

Kiểm thử lược đồ/migration: [testing.md](testing.md) (`tests/test_schema.py`, `tests/test_migration.py`,
`tests/test_message_idempotency.py::test_migration_007_is_idempotent_and_reversible`).