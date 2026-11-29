-- 004: bảng message_attachments cho ảnh đính kèm tin nhắn (chat 1-1).
-- DB mới import schema.sql đã có sẵn bảng này nên KHÔNG cần chạy migration.
-- Chạy: mysql -u root webchat_db < migrations/004_message_attachments.sql
--
-- IDEMPOTENT: CREATE TABLE IF NOT EXISTS chạy 2 lần (hay bao nhiêu lần cũng được)
-- không lỗi và không đổi gì thêm. Không sửa cột/bảng cũ nên dữ liệu cũ còn nguyên.
CREATE TABLE IF NOT EXISTS message_attachments (
  message_id   INT PRIMARY KEY,
  storage_name VARCHAR(120) NOT NULL,
  mime         VARCHAR(32)  NOT NULL,
  byte_size    INT NOT NULL,
  created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_message_attachments_message
    FOREIGN KEY (message_id) REFERENCES messages (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;