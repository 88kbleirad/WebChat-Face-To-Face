-- Schema cơ sở dữ liệu cho WebChat (Flask + MySQL)
-- Chạy: mysql -u root < schema.sql (hoặc import qua phpMyAdmin)
--
-- Bảy bảng:
--   users             : tài khoản + hồ sơ học ngôn ngữ
--   friend_requests   : lời mời kết bạn (pending / accepted / rejected)
--   messages          : tin nhắn giữa hai người dùng (có trả lời / sửa / thu hồi / ghim)
--   message_reactions : cảm xúc (emoji) của từng người cho từng tin nhắn
--   chat_states       : con trỏ "đã đọc đến tin nhắn nào" của từng người trong từng cặp
--   typing_state      : tín hiệu "đang nhập..." (mỗi người một dòng, tự hết hạn theo thời gian)
--   user_blocks       : danh sách chặn một chiều (blocker_id chặn blocked_id)

CREATE DATABASE IF NOT EXISTS webchat_db
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE webchat_db;

-- Bảng người dùng: tài khoản đăng nhập + hồ sơ (onboarding)
CREATE TABLE IF NOT EXISTS users (
  id                INT AUTO_INCREMENT PRIMARY KEY,
  email             VARCHAR(190) NOT NULL,
  password_hash     VARCHAR(255) NOT NULL,
  role              ENUM('user', 'admin') NOT NULL DEFAULT 'user',
  full_name         VARCHAR(120) NOT NULL,
  bio               TEXT NULL,
  location          VARCHAR(120) NULL,
  native_language   VARCHAR(40) NULL,
  learning_language VARCHAR(40) NULL,
  profile_pic       VARCHAR(255) NULL,
  is_onboarded      TINYINT(1) NOT NULL DEFAULT 0,
  -- Tăng mỗi lần đổi / đặt lại mật khẩu: phiên cũ mang số cũ tự hết hiệu lực
  session_version   INT NOT NULL DEFAULT 0,
  created_at        DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  last_seen_at      DATETIME NULL,
  UNIQUE KEY uq_users_email (email),
  INDEX idx_users_languages (native_language, learning_language)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Bảng lời mời kết bạn: mỗi cặp người dùng chỉ có tối đa 1 dòng
CREATE TABLE IF NOT EXISTS friend_requests (
  id           INT AUTO_INCREMENT PRIMARY KEY,
  sender_id    INT NOT NULL,
  recipient_id INT NOT NULL,
  status       ENUM('pending', 'accepted', 'rejected') NOT NULL DEFAULT 'pending',
  created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  responded_at DATETIME NULL,
  UNIQUE KEY uq_friend_requests_pair (sender_id, recipient_id),
  INDEX idx_friend_requests_recipient (recipient_id, status),
  INDEX idx_friend_requests_sender (sender_id, status),
  CONSTRAINT fk_friend_requests_sender
    FOREIGN KEY (sender_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT fk_friend_requests_recipient
    FOREIGN KEY (recipient_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT chk_friend_requests_not_self CHECK (sender_id <> recipient_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Bảng tin nhắn: user_a_id < user_b_id để một cặp bạn luôn có một "phòng" duy nhất
CREATE TABLE IF NOT EXISTS messages (
  id          INT AUTO_INCREMENT PRIMARY KEY,
  user_a_id   INT NOT NULL,
  user_b_id   INT NOT NULL,
  sender_id   INT NOT NULL,
  body        TEXT NOT NULL,
  reply_to_id INT NULL,
  -- Mã thao tác do client sinh để gửi lại an toàn (idempotency key). NULL = client không gửi.
  -- UNIQUE (sender_id, client_op_id): gửi lại cùng mã chỉ tạo một dòng (nhiều NULL không đụng nhau).
  client_op_id VARCHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
  created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  -- Thời điểm NGƯỜI NHẬN xác nhận đã nhận (ack qua socket). NULL = chưa có bằng chứng đã nhận.
  delivered_at DATETIME NULL,
  edited_at   DATETIME NULL,
  deleted_at  DATETIME NULL,
  -- NULL = không ghim, có giá trị = thời điểm tin được ghim trong hội thoại
  pinned_at   DATETIME NULL,
  UNIQUE KEY uq_messages_op (sender_id, client_op_id),
  INDEX idx_messages_room (user_a_id, user_b_id, id),
  -- Tin ghim trong một hội thoại: mỗi lần tải/mở chat đọc panel ghim (tối đa 5 tin).
  -- Không có index này thì MySQL quét CẢ hội thoại chỉ để tìm dòng pinned_at IS NOT NULL
  -- (đo ở hội thoại 40k tin: 27,6 ms xuống 0,15 ms — xem docs/database.md mục Hiệu năng).
  INDEX idx_messages_pinned (user_a_id, user_b_id, pinned_at),
  INDEX idx_messages_created_at (created_at),
  INDEX idx_messages_sender (sender_id, created_at),
  INDEX idx_messages_reply (reply_to_id),
  CONSTRAINT fk_messages_user_a
    FOREIGN KEY (user_a_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT fk_messages_user_b
    FOREIGN KEY (user_b_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT fk_messages_sender
    FOREIGN KEY (sender_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT fk_messages_reply
    FOREIGN KEY (reply_to_id) REFERENCES messages (id) ON DELETE SET NULL,
  CONSTRAINT chk_messages_pair_order CHECK (user_a_id < user_b_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Ảnh đính kèm của một tin nhắn (hiện tại tối đa MỘT ảnh mỗi tin).
-- Tên file do server sinh (uuid + đuôi suy từ magic bytes), không bao giờ dùng tên client gửi.
-- Thu hồi tin thì dòng này bị xoá (FK CASCADE) và file trên đĩa bị xoá trong app.
-- width/height = kích thước điểm ảnh của tệp đang phục vụ (đã áp EXIF Orientation), để giao
-- diện chừa đúng chỗ trước khi ảnh tải xong. NULL = chưa đo (giao diện giữ tỉ lệ bằng CSS).
-- sha256 = SHA-256 của chính byte tệp đang lưu, NULL = ảnh cũ chưa có digest.
CREATE TABLE IF NOT EXISTS message_attachments (
  message_id   INT PRIMARY KEY,
  storage_name VARCHAR(120) NOT NULL,
  mime         VARCHAR(32)  NOT NULL,
  byte_size    INT NOT NULL,
  width        INT UNSIGNED NULL,
  height       INT UNSIGNED NULL,
  sha256       CHAR(64) CHARACTER SET ascii COLLATE ascii_bin NULL,
  created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT fk_message_attachments_message
    FOREIGN KEY (message_id) REFERENCES messages (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Cảm xúc cho tin nhắn: mỗi người chỉ có MỘT cảm xúc cho mỗi tin nhắn, nên khoá chính
-- (message_id, user_id) vừa chống trùng tự nhiên vừa cho phép "thả emoji khác = đổi".
-- Chỉ hai người trong hội thoại được thả (db.set_reaction kiểm tra), nên mỗi tin tối đa 2 dòng.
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

-- Con trỏ đã đọc: mỗi người có một dòng cho mỗi người bạn đã mở hội thoại
CREATE TABLE IF NOT EXISTS chat_states (
  user_id              INT NOT NULL,
  peer_id              INT NOT NULL,
  last_read_message_id INT NOT NULL DEFAULT 0,
  updated_at           DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (user_id, peer_id),
  INDEX idx_chat_states_peer (peer_id),
  CONSTRAINT fk_chat_states_user
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT fk_chat_states_peer
    FOREIGN KEY (peer_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT chk_chat_states_not_self CHECK (user_id <> peer_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Tín hiệu "đang nhập...": mỗi người chỉ giữ một dòng, coi là hết hạn sau vài giây
CREATE TABLE IF NOT EXISTS typing_state (
  user_id   INT NOT NULL,
  peer_id   INT NOT NULL,
  typing_at DATETIME NOT NULL,
  PRIMARY KEY (user_id),
  INDEX idx_typing_state_at (typing_at),
  CONSTRAINT fk_typing_state_user
    FOREIGN KEY (user_id) REFERENCES users (id) ON DELETE CASCADE,
  CONSTRAINT fk_typing_state_peer
    FOREIGN KEY (peer_id) REFERENCES users (id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Danh sách chặn MỘT CHIỀU: A chặn B không có nghĩa B chặn A, nên khoá chính là cả cặp
-- (blocker_id, blocked_id) và không có "trạng thái" nào khác. Tự chặn mình bị CHECK chặn,
-- còn xoá tài khoản thì dòng chặn liên quan cũng biến mất theo (ON DELETE CASCADE).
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