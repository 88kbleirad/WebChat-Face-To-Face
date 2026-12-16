# WebChat — Flask + MySQL

Đồ án: **Xây dựng WebChat bằng Flask và quản trị cơ sở dữ liệu MySQL**

Chat giữa người với người (không dùng AI), lưu bằng MySQL, có dashboard thống kê.

## Tính năng

- **Tài khoản & hồ sơ**: đăng ký, đăng nhập, đổi mật khẩu, hồ sơ ngôn ngữ.
- **Bạn bè**: gợi ý, tìm theo tên/nơi ở, gửi/đồng ý lời mời, chặn.
- **Chat realtime** (WebSocket): trả lời, sửa, thu hồi, cảm xúc, ghim, "đang nhập", "đã xem", "đã nhận"; gửi lại sau khi mạng hỏng không nhân đôi tin.
- **Ảnh**: png/jpeg/gif/webp, tối đa 5 MiB, chỉ hai người trong hội thoại xem được.
- **Giao diện**: 6 bộ màu đạt tương phản WCAG 4,5:1.
- **Dashboard** (admin): thống kê tổng hợp, không hiện nội dung tin.

Chi tiết: [docs/features.md](docs/features.md)

## Chạy nhanh (máy dev)

```bash
pip install -r requirements.txt
cp .env.example .env              # Windows: copy .env.example .env
# Sửa .env: DB_USER=root (chỉ máy dev), DB_PASSWORD=...
mysql -u root < schema.sql        # hoặc import schema.sql trong phpMyAdmin
python app.py                     # http://127.0.0.1:5000
```

Đăng ký 2 tài khoản để thử kết bạn và chat. Muốn mở `/dashboard`, thêm email vào `ADMIN_EMAILS` trong `.env`.

**Chạy thật:** dùng tài khoản MySQL ít quyền, không dùng root → [docs/database-admin.md](docs/database-admin.md).
**Nâng cấp DB cũ:** chạy các file trong `migrations/` theo thứ tự → [docs/database.md](docs/database.md).

## Cấu hình chính

| Biến | Ý nghĩa |
|---|---|
| `FLASK_SECRET_KEY` | Khoá ký cookie phiên; **phải đặt cố định** khi chạy nhiều worker. |
| `ADMIN_EMAILS` | Email được xem `/dashboard`, cách nhau bởi dấu phẩy. |
| `SESSION_COOKIE_SECURE` | Đặt `1` khi chạy sau HTTPS. |

Đầy đủ biến và CSP/ProxyFix: [docs/security.md](docs/security.md)

## Kiểm thử

```bash
pip install -r requirements-dev.txt && playwright install chromium firefox webkit
DB_NAME=webchat_db_test pytest -q
```

Máy không có client MySQL, hoặc dùng Windows: xem [docs/testing.md](docs/testing.md).

## Tài liệu

[Kiến trúc](docs/architecture.md) · [Endpoint](docs/endpoints.md) · [Realtime](docs/realtime.md) · [CSDL](docs/database.md) · [Ảnh](docs/images.md) · [Bảo mật](docs/security.md) · [Test](docs/testing.md) · [Quản trị DB](docs/database-admin.md)
