-- 001: thêm cột users.role ('user' / 'admin') cho database đã tạo từ schema.sql cũ.
-- DB mới import schema.sql đã có sẵn cột này nên KHÔNG cần chạy migration.
-- Chạy: mysql -u root webchat_db < migrations/001_add_users_role.sql
--
-- Nâng một tài khoản lên admin (dashboard chỉ admin mới vào được):
--   UPDATE users SET role = 'admin' WHERE email = 'ban@example.com';

ALTER TABLE users
  ADD COLUMN role ENUM('user', 'admin') NOT NULL DEFAULT 'user' AFTER password_hash;
