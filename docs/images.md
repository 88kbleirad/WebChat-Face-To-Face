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
- **Xử lý khi lưu** (`app._process_image`): ảnh có EXIF `Orientation` ≠ 1 (ảnh chụp điện thoại)
  được **xoay điểm ảnh TRƯỚC khi tước EXIF** rồi ghi lại một lần (JPEG/WebP chất lượng 95, giữ
  ICC) — nếu không ảnh sẽ nằm ngang; ảnh còn lại **không giải mã/nén lại**, chỉ bỏ metadata
  (JPEG: APP1/APP13/COM — chỉ giữ `Orientation` 2..8; PNG: `eXIf`/`tEXt`/`iTXt`/`zTXt`/`tIME`;
  WEBP: chunk `EXIF`/`XMP `). Nhờ vậy **toạ độ GPS, thông tin thiết bị, ảnh thu nhỏ** không còn
  trong tệp phục vụ qua `/media`. Ảnh động (GIF/WebP) giữ nguyên số khung; ảnh **> 40 megapixel**
  bị từ chối (**400**, không ghi gì) để chống decompression bomb. Tệp không đọc được header (chỉ
  có chữ ký) vẫn được lưu nguyên byte như trước.
- **Kích thước**: `message_attachments.width/height` lưu kích thước **sau khi xoay**; server tính
  kích thước hiển thị bằng `fit_within(w, h, 400, 300)` — thu vừa khung, **không phóng to**
  (50×50 hiện 50×50, 300×2000 hiện 45×300, 2000×300 hiện 400×60). JSON trả
  `width`/`height`/`display_width`/`display_height`; `<img>` mang `width`/`height` hiển thị để
  trình duyệt **chừa đúng chỗ trước khi ảnh tải xong** (không giật khi polling 3 giây hay khi bấm
  “Tải tin cũ hơn”). Ảnh cũ chưa có kích thước (`NULL`) vẫn đúng tỉ lệ nhờ CSS nhưng có thể giật
  một lần; điền bằng `python scripts/backfill_image_dims.py` (idempotent, `--dry-run`).
- **Xem lớn (lightbox)**: bấm ảnh → lớp phủ tối đa **90vw/90vh**, `object-fit: contain`, đóng
  bằng **Esc** / bấm nền / nút đóng, focus **trả về ảnh**, có link **Mở ảnh gốc**
  (`target="_blank"`, `rel="noopener noreferrer"`). Toàn bộ nằm trong `static/app.js` (không
  handler inline). Ảnh lỗi hiện “**Không tải được ảnh**” + nút **Thử lại**, giữ đúng kích thước
  đã chừa (bắt lỗi bằng listener `error` ở pha capture, kể cả ảnh lỗi trước khi script chạy).
- **Hạn chế**: ảnh đã lưu từ trước bản này vẫn còn EXIF trong tệp (script chỉ điền kích thước,
  không sửa tệp) — tệp mới thì sạch. Chưa có chức năng xoá tài khoản nên nếu có, file ảnh sẽ
  thành mồ côi trên đĩa — chấp nhận, dọn thủ công trong `UPLOAD_DIR`.

Bảng dữ liệu liên quan: [database.md](database.md). Kiểm thử: [testing.md](testing.md)
(`tests/test_image_dims.py`, `tests/test_image_display.py`, `tests/test_images.py`,
`tests/test_images_browser.py`).
