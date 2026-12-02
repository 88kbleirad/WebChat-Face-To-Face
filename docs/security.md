# Bảo mật và triển khai

## Đăng nhập, CSRF, phiên

- Mật khẩu băm bằng `werkzeug.security`; cookie phiên `HttpOnly` + `SameSite=Lax`; token CSRF cho
  mọi POST/PATCH/DELETE (so sánh ở dạng byte — xem [endpoints.md](endpoints.md)).
- `next`/Referer chỉ nhận đường dẫn nội bộ (chặn `//`, `\`, `%5c`, `%2f%2f`, NUL, ký tự điều khiển).
- `users.session_version` đăng xuất mọi phiên khác khi đổi mật khẩu; đăng xuất/đổi mật khẩu cũng ngắt
  socket WebSocket đang mở.
- Dashboard chỉ theo `ADMIN_EMAILS` (không dựa vào `users.role`) và không bao giờ `SELECT` nội dung
  tin nhắn — chỉ hiện “[nội dung riêng tư · N ký tự]” (độ dài bằng `CHAR_LENGTH`).

## Giới hạn tần suất

Đăng nhập sai 8 lần/5 phút theo (IP, email) và 40 lần/5 phút theo IP → `429` + `Retry-After`; giới
hạn riêng cho signup, gửi tin, sửa/thu hồi/ghim/chặn, lời mời, đổi mật khẩu, tìm kiếm và upload ảnh
(`upload:<user>` 30 ảnh/5 phút).

**Rate limit nằm trong RAM của MỘT tiến trình.** Chạy nhiều worker (gunicorn/uWSGI) thì mỗi
worker đếm riêng, giới hạn thực tế nhân theo số worker; muốn chia sẻ đúng thì phải dùng Redis.
Bộ đếm có trần `ratelimit.MAX_KEYS` (50 000 khoá, bỏ khoá ít dùng nhất) nên đổi email/IP liên tục
không làm phình bộ nhớ.

## Header bảo mật và CSP

CSP: `script-src 'self' 'nonce-<mỗi request>'` — script inline phải mang `nonce="{{ csp_nonce() }}"`;
không dùng `onclick`/`onsubmit`/`javascript:` (form cần xác nhận dùng `data-confirm`, một listener
`submit` trong `static/app.js`). Header kèm `X-Content-Type-Options`, `X-Frame-Options: DENY`,
`Referrer-Policy: same-origin`, `Permissions-Policy`, và `Cache-Control: no-store` khi đã đăng nhập.
Ảnh `/media/<id>` có CSP riêng `default-src 'none'` (xem [images.md](images.md)).

## Kích thước request

Thân request tối đa **256 KB** (`MAX_CONTENT_LENGTH`), vượt là `413`. Riêng route upload ảnh
`POST /api/messages/<peer_id>/image` được nới lên **5 MiB** bằng ghi đè theo request
(`request.max_content_length`); mọi route khác giữ nguyên 256 KB.

## Biến môi trường liên quan

- `ADMIN_EMAILS` — email được xem `/dashboard`, cách nhau bởi dấu phẩy, **so sánh không phân biệt
  hoa/thường**; `users.role` không còn dùng cho việc này.
- `FLASK_SECRET_KEY` — khoá ký cookie phiên. Thiếu, ngắn hơn 16 ký tự hoặc bắt đầu bằng `doi-` thì
  app **không dừng** mà dùng `secrets.token_hex(32)` **riêng cho tiến trình này** và ghi cảnh báo —
  phiên cũ mất khi khởi động lại. **Chạy nhiều worker mà không đặt khoá cố định thì mỗi worker sinh
  một khoá khác nhau: phiên đăng nhập (và socket) sẽ không dùng chung được giữa các worker.** Đặt
  khoá cố định trong `.env` hoặc biến môi trường trước khi chạy nhiều worker.
- `SESSION_COOKIE_SECURE=1` — đặt khi chạy sau HTTPS (bật cookie `Secure` và header HSTS).
- `FLASK_DEBUG=0` — chỉ bật dev khi đặt rõ `1`; production không bao giờ bật nhầm.
- `SOCKETIO_ALLOWED_ORIGINS` — origin được phép mở WebSocket, cách nhau bởi dấu phẩy (ví dụ
  `https://chat.example.com`). Mặc định suy ra từ `FLASK_HOST`/`FLASK_PORT`; **chạy thật sau tên miền
  thì phải đặt biến này**, nếu không mọi kết nối socket sẽ bị từ chối vì sai Origin.
- `UPLOAD_DIR` — xem [images.md](images.md).

## Sau reverse proxy

**Sau reverse proxy (nginx, Caddy...) hãy bật `ProxyFix`** để `request.remote_addr` là IP thật:
`app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)`. Không bật thì mọi người dùng chung
một khoá giới hạn theo IP (và `X-Forwarded-For` do client tự đặt sẽ bị tin nếu bật quá nhiều lớp).

## Hạn chế đã biết

- Một tiến trình: room/badge/hạn mức nằm trong RAM — xem [realtime.md](realtime.md).
- Ảnh không re-encode (dữ liệu nén giữ nguyên), nhưng metadata EXIF/GPS/XMP/IPTC và văn bản chú thích
  bị tước ở mức container trước khi ghi (JPEG giữ lại thẻ `Orientation` 2..8) — xem [images.md](images.md).
  Chưa có chức năng xoá tài khoản nên file ảnh có thể mồ côi trên đĩa.
- Không dùng eventlet/gevent (phải monkey-patch `mysql-connector`/`pandas`/`matplotlib`).

Kiểm thử bảo mật: [testing.md](testing.md).