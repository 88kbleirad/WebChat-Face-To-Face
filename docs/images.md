# Ảnh trong chat

Gửi ảnh một-một; ảnh chỉ hai người trong hội thoại xem được.

- **Nhận**: `POST /api/messages/<peer_id>/image` (multipart, trường `image`, CSRF gửi bằng header
  `X-CSRF-Token`). Chỉ nhận **PNG / JPEG / GIF / WEBP**, kiểm bằng **magic bytes** của nội dung —
  tên file và đuôi do client gửi bị bỏ qua; SVG/HTML/PHP đổi đuôi `.png` đều bị từ chối (400).
- **Giới hạn**: mỗi ảnh ≤ **5 MiB** (chỉ route này được nới trần; mọi route khác vẫn 256 KB),
  **30 ảnh / 5 phút / người dùng**, và **tổng dung lượng ảnh của mỗi người ≤ 100 MB**
  (`IMAGE_QUOTA_MB`; chỉ tính ảnh còn trong CSDL — thu hồi tin trả lại dung lượng).
  Vượt trần request **hoặc** vượt hạn mức dung lượng ⇒ **413** (hai thông báo khác nhau);
  quá hạn mức *tần suất* ⇒ 429 kèm `Retry-After`.
- **Lưu**: `UPLOAD_DIR` (mặc định `instance/uploads/`), tên file do server sinh
  `<YYYY>/<MM>/<32 hex>.<ext>`, **không** nằm dưới `static/` nên không có URL tĩnh nào chạm tới.
  Thư mục phải **ghi được** bởi tiến trình chạy app và nên sao lưu cùng DB. Ghi file xong mà giao
  dịch DB lỗi thì file bị xoá ngay (không để rác).
- **Phục vụ**: `GET /media/<attachment_id>` — chỉ hai người trong hội thoại **và** còn là bạn bè
  (bị chặn / huỷ kết bạn ⇒ 404), tin đã thu hồi ⇒ 404. Header: `Content-Type` lấy từ loại đã kiểm,
  `X-Content-Type-Options: nosniff`, `Content-Security-Policy: default-src 'none'`,
  `Cache-Control: private, no-store`. Tên file trong DB luôn được kiểm lại bằng `realpath` để
  không đọc ra ngoài `UPLOAD_DIR`.
- **Thu hồi**: xoá file trên đĩa ngay và xoá dòng `message_attachments`; `/media` trả 404.
- **Hiển thị**: ảnh đến ngay qua WebSocket (cùng payload `message:new`), dựng bằng `createElement`
  + `textContent` (không `innerHTML`). Tin chỉ có ảnh có `body = ''` — mọi nơi phân biệt "chỉ có
  ảnh" với "đã thu hồi" bằng `attachment` / `deleted_at`, **không** bằng `body`. Hộp thư và khung
  trả lời hiện `📷 Ảnh`; tìm trong hội thoại bằng chữ "ảnh" khớp mọi tin chỉ có ảnh.
- **Một ảnh mỗi tin**: bảng `message_attachments` đặt khoá chính là `message_id` nên mỗi tin tối đa
  một ảnh (bảng tách riêng để sau này mở rộng nhiều ảnh mà không đổi `messages`).
- **Metadata**: trước khi ghi, **EXIF/XMP/IPTC và chú thích bị tước bỏ** (JPEG: APP1/APP13/COM;
  PNG: `eXIf`/`tEXt`/`iTXt`/`zTXt`/`tIME`; WEBP: chunk `EXIF`/`XMP `) nên **toạ độ GPS, thông tin
  thiết bị và ảnh thu nhỏ không còn trong tệp** phục vụ qua `/media`. Phần dữ liệu nén không bị
  giải mã/nén lại (giữ nguyên chất lượng); JPEG chỉ **giữ lại thẻ `Orientation` (1..8)** để ảnh
  chụp dọc không bị xoay sai. Tệp không phân tích được thì ghi nguyên byte.
- **Hạn chế**: chưa có chức năng xoá tài khoản nên nếu có, file ảnh sẽ thành
  mồ côi trên đĩa — chấp nhận, dọn thủ công trong `UPLOAD_DIR`.

Bảng dữ liệu liên quan: [database.md](database.md). Kiểm thử: [testing.md](testing.md)
(`tests/test_images.py`, `tests/test_images_browser.py`).
