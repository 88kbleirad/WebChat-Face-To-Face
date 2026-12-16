-- 007: chống gửi trùng khi thử lại (idempotency key) + mốc "người nhận đã nhận".
-- DB mới import schema.sql đã có sẵn hai cột này và khoá duy nhất nên KHÔNG cần chạy migration.
-- Chạy: mysql -u <tài khoản migration> webchat_db < migrations/007_message_op_id_delivery.sql
--
-- client_op_id  Mã thao tác do client sinh cho mỗi lần gửi. Gửi lại cùng mã (kể cả sau khi
--               mất phản hồi HTTP, hoặc hai lần gửi chạy song song) chỉ tạo MỘT dòng nhờ
--               khoá duy nhất uq_messages_op. NULL = client không gửi mã (bản cũ vẫn chạy).
-- delivered_at  Thời điểm NGƯỜI NHẬN xác nhận đã nhận tin qua socket ("delivered").
--               NULL = chưa có bằng chứng đã nhận; giao diện KHÔNG được hiện "đã nhận" khi NULL.
--
-- IDEMPOTENT: chạy lại nhiều lần không lỗi và không đổi dữ liệu.
-- MySQL 8.4 và MariaDB: kiểm tra information_schema rồi PREPARE/EXECUTE
-- vì MySQL không hỗ trợ ADD COLUMN IF NOT EXISTS.
--
-- ROLLBACK (chạy tay khi cần quay lui; mất dữ liệu của hai cột, KHÔNG mất tin nhắn):
--   ALTER TABLE messages DROP INDEX uq_messages_op;
--   ALTER TABLE messages DROP COLUMN client_op_id;
--   ALTER TABLE messages DROP COLUMN delivered_at;
-- Sau khi rollback, code cũ (không có hai cột) chạy lại được ngay: mọi câu SQL đọc tin đều
-- nhắc tên cột, nên phải khôi phục CẢ code lẫn schema cùng lúc (xem docs/database.md).

-- messages.client_op_id — sau reply_to_id cho khớp schema.sql
SET @ddl := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE table_schema = DATABASE() AND table_name = 'messages'
      AND column_name = 'client_op_id') = 0,
  'ALTER TABLE messages ADD COLUMN client_op_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL AFTER reply_to_id',
  'DO 0');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- messages.delivered_at — sau created_at cho khớp schema.sql
SET @ddl := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE table_schema = DATABASE() AND table_name = 'messages'
      AND column_name = 'delivered_at') = 0,
  'ALTER TABLE messages ADD COLUMN delivered_at DATETIME NULL AFTER created_at',
  'DO 0');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- Khoá duy nhất (sender_id, client_op_id) — chốt chặn cuối chống nhân đôi khi đua.
SET @ddl := IF(
  (SELECT COUNT(*) FROM information_schema.STATISTICS
    WHERE table_schema = DATABASE() AND table_name = 'messages'
      AND index_name = 'uq_messages_op') = 0,
  'ALTER TABLE messages ADD UNIQUE KEY uq_messages_op (sender_id, client_op_id)',
  'DO 0');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
