# Ảnh trong chat

Gửi ảnh một-một; ảnh chỉ hai người trong hội thoại xem được.

- **Nhận**: `POST /api/messages/<peer_id>/image` (multipart, trường `image`, CSRF gửi bằng header
  `X-CSRF-Token`). Chỉ nhận **PNG / JPEG / GIF / WEBP**, kiểm bằng **magic bytes** của nội dung —
  tên file và đuôi do client gửi bị bỏ qua; SVG/HTML/PHP đổi đuôi `.png` đều bị từ chối (400).
- **Giới hạn**: mỗi ảnh ≤ **5 MiB** — đo theo **dung lượng tệp**; request của route này được nới
  lên `IMAGE_MAX_BYTES + 64 KiB` cho **phần bao multipart** (~247 B: headers + boundary + tên tệp),
  nếu không thì tệp *đúng* 5 MiB sẽ bị 413 ngay ở tầng request. Đây là ngưỡng **khác** với trần
  **độ phân giải 40 MP** (ảnh 8000×6000 vẫn bị **400** dù tệp chỉ vài chục KB — xem “Kích thước &
  chừa chỗ”). Ngoài ra: **30 ảnh / 5 phút / người dùng**, và **tổng dung lượng ảnh của mỗi người
  ≤ 100 MB**
  (`IMAGE_QUOTA_MB`; chỉ tính ảnh còn trong CSDL — thu hồi tin trả lại dung lượng).
  Vượt trần request **hoặc** vượt hạn mức dung lượng ⇒ **413** (hai thông báo khác nhau);
  quá hạn mức *tần suất* ⇒ 429 kèm `Retry-After`.
- **Lưu**: `UPLOAD_DIR` (mặc định `instance/uploads/`), tên file do server sinh
  `<YYYY>/<MM>/<32 hex>.<ext>`, **không** nằm dưới `static/` nên không có URL tĩnh nào chạm tới.
  Thư mục phải **ghi được** bởi tiến trình chạy app và nên sao lưu cùng DB. Ghi file xong mà giao
  dịch DB lỗi thì file bị xoá ngay (không để rác).
  App lưu SHA-256 của bytes sau xử lý vào `message_attachments.sha256` (migration 006).
  Restore kiểm digest để bắt cả corruption cùng kích thước; ảnh cũ `NULL` chỉ kiểm size và cảnh
  báo tới khi chạy `scripts/backfill_image_digests.py`. Xem [database-admin.md](database-admin.md).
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
  thiết bị và ảnh thu nhỏ không còn trong tệp** phục vụ qua `/media`. Với WEBP, khi chunk
  `EXIF`/`XMP ` bị bỏ thì cờ tương ứng trong `VP8X` (`0x08` cho EXIF, `0x04` cho XMP) cũng được
  đặt lại về `0`. Phần dữ liệu nén không bị
  giải mã/nén lại (giữ nguyên chất lượng); JPEG **giữ lại thẻ `Orientation` 2..8** để ảnh chụp dọc
  không bị xoay sai. Tệp không phân tích được thì ghi nguyên byte. App **không dùng Pillow**: kích
  thước đọc từ header bằng `image_dims.py` (PNG `IHDR`, JPEG `SOF`, GIF LSD, WEBP `VP8X`/`VP8 `/`VP8L`).
- **Kích thước & chừa chỗ**: lúc upload, `image_dims.displayed_size` đọc rộng/cao từ header (không
  giải mã) và **đổi chỗ nếu JPEG có `Orientation` 5..8** (đúng cái người xem thấy); ảnh khai báo
  **> 40 megapixel** bị từ chối (**400**, không ghi gì) — chặn ảnh "bom" mà không cần giải mã.
  Cặp `width/height` lưu vào `message_attachments` (migration `005`). Server tính kích thước hiển thị
  bằng `fit_within(w, h, 400, 300)` — thu vừa khung, **không phóng to** (50×50 hiện 50×50,
  300×2000 hiện 45×300, 2000×300 hiện 400×60). JSON trả `url`/`width`/`height`/`display_width`/
  `display_height`; `<img>` mang `width`/`height` hiển thị + `loading="lazy"` + `decoding="async"`
  nên trình duyệt **chừa đúng chỗ trước khi ảnh tải xong** (không giật bố cục khi WebSocket/poll
  chèn tin mới, khi bấm “Tải tin cũ hơn”, và khi đang ở cuối cuộc trò chuyện). CSS: `max-width:
  min(100%, 400px)`, `max-height: 300px`, `height: auto`, `object-fit: contain` (tỉ lệ lấy từ cặp
  thuộc tính). Ảnh cũ chưa có kích thước (`NULL`) hiển thị đúng tỉ lệ bằng CSS và **có thể giật một
  lần**; điền bằng `python scripts/backfill_image_dims.py` (idempotent, `--dry-run`, không sửa tệp).
  Chừa chỗ dựa vào **cặp thuộc tính `width`/`height`** ở cả hai đường render (macro = lần vẽ đầu,
  JS = sau khi hydrate): đo `layout-shift` = **0** (3 lần, ảnh 300×2000 / 2000×300 / 4000×3000);
  gỡ cặp thuộc tính thì CLS nhảy lên **0,04–0,23**. Thêm `aspect-ratio` inline **không** đổi bbox
  (đo được delta = 0) nên không dùng.
- **Xem lớn (lightbox)**: bấm ảnh → lớp phủ tối đa **90vw/90vh**, `object-fit: contain`, đóng bằng
  **Esc** / bấm nền / nút đóng, focus **trả về ảnh**, có link **Mở ảnh gốc** (`target="_blank"`,
  `rel="noopener noreferrer"`). Toàn bộ trong `static/app.js` (delegation + `createElement`/
  `textContent`, không handler inline, không `<style>` mới ⇒ CSP giữ nguyên).
  Ảnh có `display_width` **hoặc** `display_height` < **24 px** (1×1, 10×10, 23×23 …) **không** mở
  lightbox: không `role="button"`, không `tabindex`, không con trỏ `zoom-in`, bấm/Enter cũng không
  hiện lớp phủ — ảnh 1 px là mục bấm vô nghĩa (audit 2026-12-02). Hộp ảnh vẫn giữ đúng
  `display_*` (không phóng to); từ 24×24 trở lên hoạt động như cũ.
- **Ảnh lỗi**: bắt bằng listener `error` ở pha **capture** (ảnh lỗi trước khi script chạy thì kiểm
  `img.complete && naturalWidth === 0` lúc khởi tạo) → ẩn hẳn `<img>` và hiện hộp có tỉ lệ co theo
  khung, với chữ “Không tải được ảnh” + nút **Thử lại**. Riêng ảnh nhỏ/quá dẹt, hộp lỗi nở tối
  thiểu 160 px (không vượt bong bóng) × 5rem để chữ/nút không đè ngày giờ; ảnh tải được giữ nguyên
  kích thước. Nút thử lại thêm tham số `retry=` để trình duyệt gửi request mới. Ảnh cũ chưa có
  dimensions dùng khung mặc định 240×180, vẫn co theo chiều rộng màn hình.
- **Hạn chế**: chưa có chức năng xoá tài khoản nên nếu có, file ảnh sẽ thành
  mồ côi trên đĩa — chấp nhận, dọn thủ công trong `UPLOAD_DIR`. Ảnh đã lưu trước bản tước metadata
  vẫn còn EXIF trong tệp (script backfill chỉ điền kích thước, không sửa tệp).

Bảng dữ liệu liên quan: [database.md](database.md). Kiểm thử: [testing.md](testing.md)
(`tests/test_image_dims.py`, `tests/test_image_display.py`, `tests/test_images.py`,
`tests/test_images_browser.py`).
