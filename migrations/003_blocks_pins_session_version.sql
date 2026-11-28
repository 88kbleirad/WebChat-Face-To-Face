-- 003: thêm cột users.session_version, cột messages.pinned_at và bảng user_blocks
-- (chặn một chiều) cho database đã tạo từ schema.sql cũ. DB mới import schema.sql đã có
-- sẵn cả ba thứ này nên KHÔNG cần chạy migration.
-- Chạy: mysql -u root webchat_db < migrations/003_blocks_pins_session_version.sql
--
-- IDEMPOTENT: chạy 2 lần (hay bao nhiêu lần cũng được) không lỗi và không đổi gì thêm.
--
-- LƯU Ý CÚ PHÁP: MariaDB có sẵn `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` và
-- `CREATE TABLE IF NOT EXISTS`; MySQL (đã thử với 8.4.13) CHỈ hiểu `CREATE TABLE IF NOT
-- EXISTS`, còn `ADD COLUMN IF NOT EXISTS` báo lỗi cú pháp 1064. Vì vậy mỗi cột được bọc
-- trong một khối kiểm tra information_schema rồi PREPARE/EXECUTE để file chạy được trên cả
-- hai hệ quản trị. Trên MariaDB có thể rút gọn mỗi cột thành một câu duy nhất, ví dụ:
--   ALTER TABLE users ADD COLUMN IF NOT EXISTS session_version INT NOT NULL DEFAULT 0
--     AFTER is_onboarded;
--
-- Ý nghĩa:
--   users.session_version : tăng mỗi lần đổi / đặt lại mật khẩu → phiên cũ tự hết hiệu lực.
--   messages.pinned_at    : NULL = không ghim; có giá trị = thời điểm ghim trong hội thoại.
--   user_blocks           : A chặn B là một chiều, mỗi cặp tối đa một dòng; tự chặn mình bị CHECK.

-- users.session_version — đặt sau is_onboarded cho khớp schema.sql
SET @ddl := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE table_schema = DATABASE() AND table_name = 'users' AND column_name = 'session_version') = 0,
  'ALTER TABLE users ADD COLUMN session_version INT NOT NULL DEFAULT 0 AFTER is_onboarded',
  'DO 0');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- messages.pinned_at — đặt sau deleted_at cho khớp schema.sql
SET @ddl := IF(
  (SELECT COUNT(*) FROM information_schema.COLUMNS
    WHERE table_schema = DATABASE() AND table_name = 'messages' AND column_name = 'pinned_at') = 0,
  'ALTER TABLE messages ADD COLUMN pinned_at DATETIME NULL AFTER deleted_at',
  'DO 0');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;

-- Bảng chặn một chiều — giống hệt định nghĩa trong schema.sql
CREATE TABLE IF NOT EXISTS user_blocks (
  blocker_id INT NOT NULL,
  blocked_id INT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (blocker_id, blocked_id),
  CONSTRAINT fk_user_blocks_blocker
    FOREIGN KEY (blocker_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT fk_user_blocks_blocked
    FOREIGN KEY (blocked_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT chk_user_blocks_not_self CHECK (blocker_id <> blocked_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
