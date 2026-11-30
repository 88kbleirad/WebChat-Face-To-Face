-- 005: thêm cột width/height (kích thước GỐC của ảnh, SAU khi xoay theo EXIF) vào
-- message_attachments, phục vụ hiển thị kiểu Discord: chừa đúng chỗ TRƯỚC khi ảnh tải xong.
-- DB mới import schema.sql đã có sẵn hai cột này nên KHÔNG cần chạy migration.
-- Chạy: mysql -u <tài khoản migration> webchat_db < migrations/005_message_attachment_dimensions.sql
--
-- IDEMPOTENT: chạy 2 lần (hay bao nhiêu lần cũng được) không lỗi và không đổi gì thêm.
-- Cú pháp phải chạy trên CẢ MySQL 8.4 và MariaDB: MySQL không hiểu
-- `ADD COLUMN IF NOT EXISTS`, nên mỗi cột được kiểm qua information_schema rồi
-- PREPARE/EXECUTE (cùng cách với migration 003).
--
-- Ý nghĩa:
--   width, height : kích thước điểm ảnh của chính tệp đang phục vụ ở /media, đã áp
--                   EXIF Orientation (ảnh chụp dọc không còn lưu kích thước nằm ngang).
--                   NULL = ảnh cũ chưa đo, hoặc tệp không đọc được header (ảnh chỉ có chữ ký
--                   như trong test) → giao diện giữ tỉ lệ bằng CSS, có thể giật một lần.
--                   Điền cho ảnh cũ: python scripts/backfill_image_dims.py

-- message_attachments.width — đặt sau byte_size cho khớp schema.sql
SET @ddl := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE table_schema = DATABASE() AND table_name = 'message_attachments'
      AND column_name = 'width') = 0,
  'ALTER TABLE message_attachments ADD COLUMN width INT UNSIGNED NULL AFTER byte_size',
  'DO 0');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- message_attachments.height — sau width cho khớp schema.sql
SET @ddl := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE table_schema = DATABASE() AND table_name = 'message_attachments'
      AND column_name = 'height') = 0,
  'ALTER TABLE message_attachments ADD COLUMN height INT UNSIGNED NULL AFTER width',
  'DO 0');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;