-- 006: lưu SHA-256 của chính byte tệp ảnh đang lưu để kiểm tra khi khôi phục.
-- DB mới import schema.sql đã có sẵn cột này nên KHÔNG cần chạy migration.
-- Chạy: mysql -u <tài khoản migration> webchat_db < migrations/006_message_attachment_sha256.sql
--
-- NULL = ảnh cũ chưa có digest. Migration không đọc tệp hoặc tự điền digest.
-- IDEMPOTENT: chạy lại giữ nguyên cả NULL lẫn digest đã có.
-- MySQL 8.4 và MariaDB: kiểm tra information_schema rồi PREPARE/EXECUTE
-- vì MySQL không hỗ trợ ADD COLUMN IF NOT EXISTS.

-- message_attachments.sha256 — sau height cho khớp schema.sql
SET @ddl := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE table_schema = DATABASE() AND table_name = 'message_attachments'
      AND column_name = 'sha256') = 0,
  'ALTER TABLE message_attachments ADD COLUMN sha256 CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL AFTER height',
  'DO 0');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
