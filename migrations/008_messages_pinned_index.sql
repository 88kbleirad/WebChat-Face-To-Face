-- 008: index cho tin ghim trong một hội thoại.
-- DB mới import schema.sql đã có index idx_messages_pinned nên KHÔNG cần chạy migration.
-- Chạy: mysql -u <tài khoản migration> webchat_db < migrations/008_messages_pinned_index.sql
--
-- Vì sao cần: panel tin ghim đọc "tin có pinned_at, trong đúng một hội thoại, mới nhất
-- trước" (db.fetch_poll_batch). Không có index, MySQL dùng idx_messages_room để quét TOÀN BỘ
-- tin của hội thoại rồi mới lọc pinned_at IS NOT NULL — chi phí tăng theo số tin của hội
-- thoại. Với index (user_a_id, user_b_id, pinned_at), câu này là một index range scan đọc
-- đúng số tin ghim (≤ MAX_PINNED_PER_CONVERSATION = 5). Đo trên dataset 120k tin
-- (scripts/seed_dataset.py --scale medium): 32,1 ms → 4,2 ms cho cả câu gộp của
-- fetch_poll_batch; riêng nhánh ghim 27,6 ms → 0,15 ms. Chi tiết ở docs/database.md.
--
-- IDEMPOTENT: chạy lại nhiều lần không lỗi (kiểm information_schema rồi PREPARE/EXECUTE).
-- KHÔNG đổi dữ liệu; chỉ thêm index.
--
-- ROLLBACK (chạy tay khi cần quay lui):
--   ALTER TABLE messages DROP INDEX idx_messages_pinned;
-- Rollback chỉ bỏ index (không mất dữ liệu); mọi câu SQL vẫn chạy đúng, chỉ chậm lại như cũ.
-- Không cần quay lui code.

SET @ddl := IF(
  (SELECT COUNT(*) FROM information_schema.STATISTICS
    WHERE table_schema = DATABASE() AND table_name = 'messages'
      AND index_name = 'idx_messages_pinned') = 0,
  'ALTER TABLE messages ADD INDEX idx_messages_pinned (user_a_id, user_b_id, pinned_at)',
  'DO 0');
PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;
