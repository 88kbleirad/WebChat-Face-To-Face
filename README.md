# WebChat AI — Xây dựng WebChat AI sử dụng Flask và kết nối cơ sở dữ liệu MySQL

Website chat với mô hình ngôn ngữ lớn (LLM) bằng **Flask**, lưu hội thoại và **giám sát
sử dụng API** (token, độ trễ, băng thông) trong **MySQL**.

## Tính năng

- **Chat qua web** (Flask + Jinja2 + `fetch` JS): lịch sử hội thoại lưu trong MySQL nên tải
  lại trang vẫn còn; nút "Cuộc trò chuyện mới" tạo `session_id` khác.
- **Giám sát**: mỗi lượt gọi model ghi 1 dòng vào `api_logs` — provider, model, prompt/completion
  token, độ trễ (ms), kích thước request/response (byte), trạng thái, thông báo lỗi.
- **Dashboard** (`/dashboard`): lọc theo khoảng ngày, thẻ số liệu, biểu đồ token theo ngày,
  độ trễ trung bình theo model (matplotlib + pandas), bảng 50 dòng log mới nhất.
- **3 provider**: `mock` (chạy offline, mặc định), `openai` (mọi API tương thích OpenAI:
  OpenAI, Groq, DeepSeek, LM Studio…), `gemini`.
- Lỗi MySQL được dịch sang thông báo tiếng Việt, trang lỗi hướng dẫn bật XAMPP/import schema.

## Cấu trúc mã nguồn

| Tệp | Vai trò |
|---|---|
| `app.py` | Website Flask: route trang chat, API `/api/chat`, dashboard, xử lý lỗi |
| `llm.py` | Tầng gọi mô hình (mock / openai / gemini) + số liệu token, độ trễ, byte |
| `db.py` | Tầng MySQL: kết nối, kiểm tra dữ liệu, ghi/đọc `conversations`, `api_logs` |
| `schema.sql` | Tạo database `ai_chat_personal` và 2 bảng + index |
| `templates/`, `static/` | Giao diện (Jinja2 + CSS) |
| `tests/` | Pytest cho tầng database (chạy trên DB riêng `ai_chat_personal_test`) |

## Cài đặt

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows;  Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
```

1. Bật **MySQL** trong XAMPP, import schema: phpMyAdmin → Import → `schema.sql`
   (hoặc `mysql -u root < schema.sql`).
2. Sao chép `.env.example` thành `.env` rồi sửa `DB_USER` / `DB_PASSWORD` nếu cần.
3. Chạy:

```bash
python app.py                   # http://127.0.0.1:5000
```

Đổi sang model thật: đặt `LLM_PROVIDER=openai` + `OPENAI_API_KEY` (hoặc
`LLM_PROVIDER=gemini` + `GEMINI_API_KEY`) trong `.env`. Mặc định `mock` để chạy/demo
không cần mạng và không tốn phí.

## Endpoint

| Method | Đường dẫn | Mô tả |
|---|---|---|
| GET | `/` | Trang chat + lịch sử của phiên hiện tại |
| POST | `/api/chat` | `{"message": "..."}` → gọi model, ghi log, trả `{"status","reply","usage"}` |
| POST | `/api/session` | Mở cuộc trò chuyện mới |
| GET | `/dashboard?start_date=&end_date=` | Dashboard thống kê |

Mã trạng thái: `400` tin nhắn rỗng/quá dài, `502` lỗi provider, `503` không kết nối được MySQL.

## Cơ sở dữ liệu `ai_chat_personal`

| Bảng | Nội dung |
|---|---|
| `conversations` | Từng tin nhắn: `session_id`, `role` (user/assistant/system), `message`, `created_at` |
| `api_logs` | Mỗi lượt gọi API: token, `latency_ms`, `request_size_bytes`, `response_size_bytes`, `status`, `error_message` |

## Kiểm thử tầng database

```bash
set DB_NAME=ai_chat_personal_test     # Linux/macOS: export DB_NAME=ai_chat_personal_test
pytest -q
```

Bộ test tự tạo/xoá database test từ `schema.sql` và TRUNCATE trước mỗi test, **không** đụng
database thật `ai_chat_personal`.
