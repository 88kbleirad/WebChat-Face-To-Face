# WebChat — Flask + MySQL

Đồ án: **Xây dựng WebChat bằng Flask và quản trị cơ sở dữ liệu MySQL**

Website chat giữa người với người (không dùng AI/mô hình nào). Flask + Jinja2 ở phía giao diện,
MySQL lưu tài khoản, quan hệ bạn bè, tin nhắn, ảnh đính kèm, mốc đã đọc và tín hiệu “đang nhập”;
trang dashboard vẽ thống kê cơ sở dữ liệu bằng pandas + matplotlib.

## Tính năng

| Nhóm | Nội dung |
|---|---|
| Tài khoản | Đăng ký, đăng nhập, đăng xuất, đổi mật khẩu; mật khẩu băm, CSRF cho mọi thao tác ghi. |
| Hồ sơ | Onboarding và `/profile`: họ tên, ngôn ngữ bản ngữ/đang học, vị trí, giới thiệu, URL ảnh đại diện. |
| Bạn bè | Gợi ý, gửi/đồng ý/từ chối lời mời, danh sách bạn kèm số tin chưa đọc, huỷ kết bạn. |
| Tìm bạn | `/search?q=&page=` theo họ tên hoặc nơi ở, 12 kết quả/trang, ẩn người chưa onboarding và người bị chặn. |
| Chặn | `/blocked` và nút “Chặn”: huỷ kết bạn, ẩn hai chiều, hộp thư của người chặn bỏ qua người bị chặn. |
| Ghim tin | Tối đa 5 tin/hội thoại; thanh “Đã ghim” cập nhật qua WebSocket (poll chỉ là dự phòng). |
| Realtime | Tin nhắn, sửa/thu hồi, cảm xúc, ghim, “đang nhập”, “đã xem”, “đang hoạt động” qua WebSocket; mất kết nối tự về poll 2 giây. |
| Hộp thư | Mỗi cuộc trò chuyện một dòng; huy hiệu trên thanh điều hướng đẩy qua socket, nhịp HTTP 10 giây là lưới an toàn. |
| Chat | Trả lời kèm trích dẫn, sửa, thu hồi, tải tin cũ, tìm trong hội thoại, “Đã xem”, “đang nhập”. |
| Ảnh | Gửi ảnh 1-1 (png/jpeg/gif/webp kiểm bằng nội dung, tối đa 5 MiB, 30 ảnh/5 phút); chỉ hai người trong hội thoại xem được. |
| Cảm xúc | Mỗi người một emoji cho mỗi tin; thu hồi tin thì cảm xúc biến mất và không tính vào tin chưa đọc. |
| Giao diện | 6 bộ màu chọn trên thanh điều hướng, lưu trong `localStorage`; chữ/nền đạt tương phản WCAG 4,5:1 (chữ thường) ở cả 6 theme. |
| Dashboard | Chỉ email trong `ADMIN_EMAILS`; số liệu tổng hợp, lọc tối đa 366 ngày, không hiện nội dung tin. |
| Bảo mật | CSRF, chặn open redirect, hạn mức tần suất, `session_version`, CSP nonce, trần request 256 KB. |

Bảng chi tiết từng nhóm: [docs/features.md](docs/features.md).

## Chạy

```bash
pip install -r requirements.txt
# DB mới: import schema.sql (tạo webchat_db) — phpMyAdmin → Import, hoặc: mysql -u root < schema.sql
# DB đã tạo bằng schema.sql đời trước: chạy lần lượt migrations 001 → 006 (idempotent) thay vì xoá
for f in migrations/00*.sql; do mysql -u root webchat_db < "$f"; done
# Tài khoản MySQL cho app — BẮT BUỘC nếu giữ DB_USER=webchat_app (mặc định của .env.example):
# chạy script tạo 3 tài khoản ít quyền (app / migration / backup), rồi đặt DB_PASSWORD trong .env
# bằng đúng DB_APP_PASSWORD vừa sinh. Máy chỉ có client MySQL trong container (XAMPP Docker,
# MariaDB Docker…) thì thêm MYSQL_DOCKER=<tên container> vào lệnh dưới.
export DB_APP_PASSWORD="$(openssl rand -hex 16)"
DB_MIGRATION_PASSWORD="$(openssl rand -hex 16)" DB_BACKUP_PASSWORD="$(openssl rand -hex 16)" \
  bash scripts/create_db_users.sh
# Chỉ trên máy dev cho nhanh: bỏ qua bước trên và đặt DB_USER=root trong .env
# (root của XAMPP có toàn quyền — không dùng cách này khi chạy thật).
cp .env.example .env        # Windows: copy .env.example .env
python app.py               # http://127.0.0.1:5000
```
> Nếu bỏ bước tài khoản: `DB_USER=webchat_app` không tồn tại ⇒ app trả **503** ngay lần chạm DB
> (`Sai tài khoản hoặc mật khẩu MySQL`). Chi tiết quyền từng tài khoản: [docs/database-admin.md](docs/database-admin.md).

Đăng ký tài khoản đầu tiên trong trình duyệt; tài khoản thứ hai sẽ hiện ở mục “Kết nối người học mới”.
Muốn mở `/dashboard`, thêm email vào `ADMIN_EMAILS` (`users.role = 'admin'` **không** còn mở dashboard).

Nâng cấp từ bản cũ: sau migration 003 mọi phiên đăng nhập cũ bị đăng xuất đúng một lần (hãy đăng
nhập lại); chi tiết từng migration ở [docs/database.md](docs/database.md). Migration 006 thêm digest
SHA-256 cho ảnh mới; ảnh cũ cần backfill, xem [hướng dẫn backup/restore](docs/database-admin.md).

## Cấu hình

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `ADMIN_EMAILS` | rỗng | Email được xem `/dashboard`, cách nhau bởi dấu phẩy. |
| `SOCKETIO_ALLOWED_ORIGINS` | suy ra từ `FLASK_HOST`/`FLASK_PORT` | Origin được phép mở WebSocket; thiếu header `Origin` bị từ chối. |
| `UPLOAD_DIR` | `<repo>/instance/uploads` | Nơi lưu ảnh chat (ngoài `static/`), nên sao lưu cùng DB. |
| `FLASK_SECRET_KEY` | sinh ngẫu nhiên | Khoá ký cookie phiên — **phải đặt cố định khi chạy nhiều worker**. |
| `FLASK_DEBUG` | `0` | Chỉ bật dev khi đặt rõ `1`. |
| `SESSION_COOKIE_SECURE` | `0` | Đặt `1` khi chạy sau HTTPS (cookie `Secure` + HSTS). |

Chi tiết CSP, ProxyFix, hạn mức và cảnh báo nhiều worker: [docs/security.md](docs/security.md).

## Kiểm thử

```bash
pip install -r requirements-dev.txt && playwright install chromium firefox webkit
DB_NAME=webchat_db_test pytest -q        # Windows: set DB_NAME=webchat_db_test
# Máy KHÔNG có `mysql`/`mysqldump` trên PATH (client chỉ nằm trong container) — vd máy dev này:
MYSQL_DOCKER=ai-chat-mysql DB_NAME=webchat_db_test pytest -q
```

Thiếu `MYSQL_DOCKER` khi máy không có client MySQL: `test_backup_restore.py` và
`test_db_users.py` **tự skip** kèm lý do (không đỏ giả); CI trên GitHub cài client nên hai file
này chạy thật.

Test tự dựng DB test từ `schema.sql` và từ chối chạy trên `webchat_db`. Danh sách file test:
[docs/testing.md](docs/testing.md).

## Cấu trúc

| File | Vai trò |
|---|---|
| `app.py` | Route Flask + JSON API, header/CSP, xử lý lỗi. |
| `db.py` | Tầng MySQL: người dùng, bạn bè, tin nhắn, ảnh, đã đọc, đang nhập, thống kê. |
| `ratelimit.py` | Giới hạn tần suất trong RAM (cửa sổ trượt, có trần số khoá). |
| `schema.sql` | Tạo database `webchat_db` + **8 bảng**. |
| `templates/`, `static/` | Trang Jinja2, stylesheet, JavaScript thuần (nonce CSP, `data-confirm`). |
| `migrations/` | SQL tăng dần cho DB tạo bằng `schema.sql` đời trước (**001 → 004**). |
| `docs/` | Tài liệu chi tiết: endpoint, realtime, CSDL, ảnh, bảo mật, test. |
| `test_db.py` | Script smoke chạy tay (2 người dùng, một tình bạn, một tin trả lời, đã đọc, đang nhập). |

## Tài liệu

- [Endpoint và mã trạng thái](docs/endpoints.md)
- [Realtime: WebSocket, sự kiện, huy hiệu](docs/realtime.md)
- [Cơ sở dữ liệu và migrations](docs/database.md)
- [Ảnh trong chat](docs/images.md)
- [Bảo mật và triển khai](docs/security.md)
- [Kiểm thử](docs/testing.md)
- [Quản trị database: tài khoản, sao lưu, khôi phục](docs/database-admin.md)