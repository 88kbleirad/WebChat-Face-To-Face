# WebChat AI — Flask + MySQL

Đề tài: **Xây dựng WebChat AI sử dụng Flask và kết nối cơ sở dữ liệu MySQL**

Website chat với LLM (Flask + Jinja2), lưu hội thoại và log sử dụng API (token, độ trễ,
băng thông) vào MySQL; dashboard thống kê bằng pandas + matplotlib.

## Chạy

```bash
pip install -r requirements.txt
# bật MySQL (XAMPP) → import schema.sql
copy .env.example .env        # Windows;  Linux/macOS: cp .env.example .env
python app.py                 # http://127.0.0.1:5000
```

Mặc định `LLM_PROVIDER=mock` — chạy offline, không cần mạng, không tốn phí.
Đổi sang `openai` hoặc `gemini` + API key trong `.env` để dùng model thật.

## Cấu trúc

| Tệp | Vai trò |
|---|---|
| `app.py` | Flask: trang chat, `/api/chat`, dashboard, xử lý lỗi |
| `llm.py` | Gọi model (mock/openai/gemini), đo token – độ trễ – byte |
| `db.py` | Tầng MySQL: kết nối, ghi/đọc `conversations`, `api_logs` |
| `schema.sql` | Tạo database `ai_chat_personal` + 2 bảng |
| `templates/`, `static/` | Giao diện |

## Endpoint

| Method | Đường dẫn | Mô tả |
|---|---|---|
| GET | `/` | Trang chat + lịch sử phiên hiện tại |
| POST | `/api/chat` | `{"message": "..."}` → `{"status", "reply", "usage"}` |
| POST | `/api/session` | Mở cuộc trò chuyện mới |
| GET | `/dashboard` | Thống kê token/độ trễ/băng thông, lọc `start_date`, `end_date` |

Mã lỗi: `400` tin nhắn rỗng, `502` lỗi provider, `503` không kết nối được MySQL.

## Cơ sở dữ liệu

- `conversations` — `session_id`, `role`, `message`, `created_at`.
- `api_logs` — token, `latency_ms`, `request_size_bytes`, `response_size_bytes`, `status`, `error_message`.

## Test tầng database

```bash
set DB_NAME=ai_chat_personal_test    # Linux/macOS: export DB_NAME=ai_chat_personal_test
pytest -q
```

Test tự tạo database test từ `schema.sql`, không đụng database thật `ai_chat_personal`.
