-- Schema cơ sở dữ liệu cho ứng dụng AI Chat Monitor
-- Chạy: mysql -u root < schema.sql (hoặc import qua phpMyAdmin)

CREATE DATABASE IF NOT EXISTS ai_chat_personal
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE ai_chat_personal;

-- Bảng hội thoại: lưu từng tin nhắn
CREATE TABLE IF NOT EXISTS conversations (
  id         INT AUTO_INCREMENT PRIMARY KEY,
  session_id VARCHAR(64) NOT NULL,
  role       ENUM('user', 'assistant', 'system') NOT NULL,
  message    TEXT NOT NULL,
  created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  INDEX idx_conversations_session_id (session_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- Bảng log gọi API LLM: phục vụ dashboard token/latency/bandwidth
CREATE TABLE IF NOT EXISTS api_logs (
  id                 INT AUTO_INCREMENT PRIMARY KEY,
  session_id         VARCHAR(64) NOT NULL,
  created_at         DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  provider           VARCHAR(32) NOT NULL,
  model_name         VARCHAR(64) NOT NULL,
  prompt_tokens      INT NOT NULL DEFAULT 0,
  completion_tokens  INT NOT NULL DEFAULT 0,
  total_tokens       INT NOT NULL DEFAULT 0,
  latency_ms         INT NOT NULL DEFAULT 0,
  request_size_bytes  INT NOT NULL DEFAULT 0,
  response_size_bytes INT NOT NULL DEFAULT 0,
  status             ENUM('success', 'error') NOT NULL DEFAULT 'success',
  error_message      TEXT NULL,
  INDEX idx_api_logs_created_at (created_at),
  INDEX idx_api_logs_model_name (model_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
