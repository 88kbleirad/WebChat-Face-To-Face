-- 002: thêm bảng message_reactions (cảm xúc emoji cho tin nhắn) cho database đã tạo
-- từ schema.sql cũ. DB mới import schema.sql đã có sẵn bảng này nên KHÔNG cần chạy migration.
-- Chạy: mysql -u root webchat_db < migrations/002_add_message_reactions.sql
--
-- Mỗi người chỉ có một cảm xúc cho mỗi tin nhắn: thả emoji khác là đổi (khoá chính
-- message_id + user_id), bỏ cảm xúc là xoá dòng. Thu hồi tin nhắn sẽ xoá luôn cảm xúc.

CREATE TABLE IF NOT EXISTS message_reactions (
  message_id INT NOT NULL,
  user_id    INT NOT NULL,
  emoji      VARCHAR(16) NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (message_id, user_id),
  INDEX idx_message_reactions_user (user_id),
  CONSTRAINT fk_message_reactions_message
    FOREIGN KEY (message_id) REFERENCES messages (id) ON DELETE CASCADE,
  CONSTRAINT fk_message_reactions_user
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
