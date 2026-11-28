# WebChat — Flask + MySQL

Đồ án: **Xây dựng WebChat bằng Flask và quản trị cơ sở dữ liệu MySQL**

Website chat giữa người với người (không dùng AI/mô hình nào). Flask + Jinja2 ở phía giao diện,
MySQL lưu tài khoản, quan hệ bạn bè, tin nhắn, mốc đã đọc và tín hiệu “đang nhập”; trang dashboard
vẽ thống kê cơ sở dữ liệu bằng pandas + matplotlib.

## Tính năng

| Nhóm | Nội dung |
|---|---|
| Tài khoản | Đăng ký, đăng nhập, đăng xuất, đổi mật khẩu; mật khẩu băm bằng `werkzeug.security`, cookie phiên `HttpOnly` + `SameSite=Lax`, token CSRF cho mọi POST/PATCH/DELETE |
| Hồ sơ | Onboarding (họ tên, ngôn ngữ bản ngữ/đang học, vị trí, giới thiệu, URL ảnh đại diện), sửa lại ở `/profile` |
| Bạn bè | Gợi ý người học mới (khớp ngôn ngữ trước, lời mời đang chờ trước), gửi / đồng ý / từ chối lời mời, danh sách bạn kèm số tin chưa đọc, huỷ kết bạn |
| Hộp thư | `/inbox` — mỗi cuộc trò chuyện một dòng: tin cuối, thời gian, số tin chưa đọc, chấm “đang hoạt động”; huy hiệu trên thanh điều hướng poll mỗi 10 giây |
| Chat | Trò chuyện một-một lưu trong `messages`: trả lời kèm trích dẫn, sửa, thu hồi (xoá mềm, xoá nội dung), tải tin cũ hơn, tìm trong cuộc trò chuyện, mốc “Đã xem”, báo “đang nhập...”, nhịp tim báo “đang hoạt động” |
| Cảm xúc | Reaction emoji trên từng tin nhắn (`message_reactions`): mỗi người **một** cảm xúc cho mỗi tin (thả emoji khác là đổi, bấm lại chính nó là bỏ), chip hiện emoji + số người, thu hồi tin thì cảm xúc biến mất, và cảm xúc **không** tính vào số tin chưa đọc |
| Giao diện | 6 bộ màu chọn trên thanh điều hướng, lưu trong `localStorage`, áp dụng trước lần vẽ đầu tiên |
| Dashboard | **Chỉ quản trị viên** (`users.role = 'admin'`): thẻ số liệu, số tin theo ngày, người gửi nhiều tin nhất, kích thước bảng lấy từ `information_schema` (matplotlib vẽ ở server → PNG base64). Không bao giờ hiện nội dung tin nhắn (`body` còn không được `SELECT` khỏi MySQL) |
| Bảo mật | `next` khi đăng nhập phải là đường dẫn nội bộ (chặn open redirect), sai 5 lần / email + IP trong 10 phút → `429`, production từ chối chạy nếu thiếu `FLASK_SECRET_KEY` |

## Chạy

```bash
pip install -r requirements.txt
# khởi động MySQL (XAMPP) → import schema.sql (phpMyAdmin → Import) → tạo webchat_db
# đã có cơ sở dữ liệu tạo bằng schema.sql cũ? chạy migrations thay vì xoá:
#   mysql -u root webchat_db < migrations/001_add_users_role.sql
cp .env.example .env        # Windows: copy .env.example .env
python app.py               # http://127.0.0.1:5000
```

Đăng ký tài khoản đầu tiên trong trình duyệt; tài khoản thứ hai sẽ hiện ở mục “Kết nối người học mới”.
`schema.sql` viết cho cơ sở dữ liệu mới — nếu đã có `webchat_db` cũ, chạy migrations trong
`migrations/` hoặc xoá nó trước khi import.

Muốn mở `/dashboard`, đặt tài khoản của bạn thành admin một lần:

```sql
UPDATE users SET role = 'admin' WHERE email = 'ban@example.com';
```

## Cấu trúc

| File | Vai trò |
|---|---|
| `app.py` | Route Flask: tài khoản, hồ sơ, bạn bè, hộp thư, chat + JSON API, dashboard, xử lý lỗi |
| `db.py` | Tầng MySQL: người dùng, lời mời kết bạn, tin nhắn, mốc đã đọc, đang nhập, thống kê |
| `schema.sql` | Tạo cơ sở dữ liệu `webchat_db` + 6 bảng |
| `templates/`, `static/` | Trang Jinja2, stylesheet với các bộ màu, JavaScript thuần |
| `migrations/` | SQL tăng dần cho cơ sở dữ liệu tạo bằng `schema.sql` đời trước |
| `test_db.py` | Script smoke chạy tay (tạo 2 người dùng, một tình bạn, một tin trả lời, mốc đã đọc, đang nhập) |

## Endpoints

| Method | Đường dẫn | Mô tả |
|---|---|---|
| GET/POST | `/signup`, `/login` | Tạo tài khoản / mở phiên đăng nhập (`?next=` phải là đường dẫn nội bộ) |
| POST | `/logout` | Đóng phiên |
| GET/POST | `/onboarding`, `/profile`, `/password` | Khai hồ sơ, sửa hồ sơ, đổi mật khẩu |
| GET | `/`, `/friends`, `/inbox`, `/notifications` | Trang chủ, bạn bè, danh sách cuộc trò chuyện, lời mời |
| POST | `/friend-request/<user_id>` | Gửi lời mời kết bạn |
| POST | `/friend-request/<id>/accept` , `/reject` | Trả lời lời mời kết bạn |
| POST | `/friends/<peer_id>/remove` | Huỷ kết bạn (lịch sử tin nhắn vẫn nằm trong MySQL) |
| GET | `/chat/<peer_id>` | Cửa sổ chat (`?q=` tìm kiếm, `?before=<id>` tin cũ hơn) |
| GET | `/api/messages/<peer_id>` | Poll: tin mới, 20 tin gần nhất (trạng thái đã sửa/thu hồi), đang nhập, đang hoạt động, mốc đã đọc của bạn kia |
| POST | `/api/messages/<peer_id>` | Gửi tin (`body`, `reply_to` tuỳ chọn) |
| PATCH/DELETE | `/api/messages/<peer_id>/<message_id>` | Sửa / thu hồi tin của mình |
| PUT/DELETE | `/api/messages/<peer_id>/<message_id>/reaction` | Thả/đổi (`{"emoji": "👍"}`) hoặc bỏ cảm xúc của bạn cho một tin; trả về JSON tin nhắn kèm `reactions` |
| POST | `/api/messages/<peer_id>/read` | Đánh dấu đã đọc cuộc trò chuyện |
| POST | `/api/typing/<peer_id>` | Tín hiệu “đang nhập...” |
| POST | `/api/presence` | Nhịp tim báo đang hoạt động |
| GET | `/api/notifications/count` | `{pending, unread}` cho huy hiệu trên thanh điều hướng |
| GET | `/dashboard` | Thống kê cơ sở dữ liệu, chỉ quản trị viên (`role = 'admin'`), lọc theo `start_date`, `end_date`; chỉ số liệu tổng hợp |

Thân JSON: mọi route nhận thân (gửi, sửa, cảm xúc) đều đọc bằng `app._json_object()`, hàm này
**chỉ nhận object JSON** và coi mọi thứ khác — `[1, 2]`, `"abc"`, `123`, `true`, thân thiếu hoặc
hỏng — là rỗng, nên route trả về lỗi thường lệ `400` và không ghi gì. Đừng dùng
`request.get_json(silent=True) or {}` thay cho nó: `get_json` trả về nguyên giá trị khi JSON hợp lệ
mà không phải object (nó chỉ đổi JSON thiếu/hỏng thành `None`), nên `payload.get(...)` ném
`AttributeError` → `500`. Trường văn bản đọc bằng `app._text_field()`, chỉ nhận chuỗi:
`{"body": [1, 2]}`, `123` hay một object là `400` — không bị `str()` ép thành nội dung tin nhắn.

Mã trạng thái: `400` đầu vào sai (kể cả thân JSON không phải object) hoặc thiếu token CSRF,
`302` về `/login` khi chưa đăng nhập,
`401` sai thông tin đăng nhập / gọi API khi chưa có phiên, `403` chat với người chưa kết bạn hoặc mở
`/dashboard` bằng tài khoản thường, `404` sửa tin không phải của mình (cả thả cảm xúc cho tin ngoài
cuộc trò chuyện), `429` đăng nhập sai quá nhiều lần
(5 lần / email + IP / 10 phút, tối đa `MAX_TRACKED_LOGIN_FAILURES` cặp được giữ trong bộ nhớ),
`503` không kết nối được MySQL (trang HTML hoặc JSON cho `/api/*`).

Token CSRF được so sánh ở dạng **byte**: `secrets.compare_digest` ném `TypeError` với chuỗi `str`
chứa ký tự ngoài ASCII, nên một POST có ô `csrf_token` (hoặc header `X-CSRF-Token`) chứa `ộ` từng
trả `500` ở mọi route. Mọi trường hợp không khớp — kể cả giá trị ngoài ASCII — đều là `400`.

## Cơ sở dữ liệu

- `users` — tài khoản (`email` duy nhất, `password_hash`, `role` ENUM(`user`/`admin`)), hồ sơ,
  `is_onboarded`, `last_seen_at` (chỉ ghi nhiều nhất một lần mỗi 30 giây).
- `friend_requests` — một dòng cho mỗi cặp (`UNIQUE(sender_id, recipient_id)`), `status` ENUM, hai id đều là khoá ngoại.
- `messages` — `user_a_id < user_b_id` (CHECK) nên mỗi cặp luôn dùng chung một cuộc trò chuyện,
  `reply_to_id` là khoá ngoại trỏ về chính bảng, `edited_at`, `deleted_at` (xoá mềm).
- `chat_states` — theo từng người và người bạn: `last_read_message_id` (đếm tin chưa đọc, “Đã xem”).
- `message_reactions` — một dòng cho mỗi người và mỗi tin (`PRIMARY KEY (message_id, user_id)`), nên
  chính cơ sở dữ liệu chặn trùng khi ai đó đổi emoji; `emoji` chỉ nhận giá trị trong
  `db.VALID_REACTIONS` và chỉ hai người trong cuộc trò chuyện được thả. Thu hồi tin thì xoá các dòng này.
- `typing_state` — một dòng cho mỗi người với `typing_at`; quá vài giây thì coi như hết hiệu lực.

Index phủ cặp trò chuyện (`user_a_id, user_b_id, id`), lọc theo ngày (`created_at`), người gửi,
tin được trả lời và tra cứu tin chưa đọc.

Kết nối lấy từ một pool nhỏ (`db.POOL_SIZE`, reset khi trả về); một lần poll `/api/messages` đầy đủ
chỉ chạy tối đa 3 câu lệnh (người dùng của phiên + ngữ cảnh trò chuyện gộp + tin nhắn/tin mới gộp),
và nhịp tim chỉ ghi khi `last_seen_at` đã cũ hơn 30 giây.

## Test cơ sở dữ liệu

```bash
export DB_NAME=webchat_db_test    # Windows: set DB_NAME=webchat_db_test
pytest -q
```

Test tự dựng cơ sở dữ liệu test từ `schema.sql`, `TRUNCATE` giữa các test, và từ chối chạy khi
`DB_NAME=webchat_db`. Bộ test phủ lược đồ (cột, index, khoá ngoại, utf8mb4), tầng dữ liệu (người
dùng, bạn bè, tin nhắn, mốc đã đọc, đang nhập, thống kê), quản lý kết nối và tài nguyên, các lần thử
SQL injection, việc dùng index ở mức 10 000 dòng, và các luồng trên trình duyệt qua test client của
Flask: đăng ký → onboarding → lời mời → chat (trả lời, sửa, thu hồi, tìm kiếm, phân trang) → huy hiệu
hộp thư → huỷ kết bạn → đổi mật khẩu — cộng với các quy tắc bảo mật và hiệu năng thêm sau:
dashboard chỉ quản trị viên và không có nội dung tin nhắn (`tests/test_dashboard_admin.py`), chặn
open redirect (`tests/test_login_redirect.py`), quy tắc bắt buộc `FLASK_SECRET_KEY` khi khởi động
(`tests/test_app_config.py`), giới hạn đăng nhập sai (`tests/test_login_rate_limit.py`), pool kết nối
(`tests/test_db_pool.py`) và hạn mức truy vấn của một lần poll (`tests/test_poll_queries.py`).
Cảm xúc có bộ test riêng (`tests/test_reactions.py`: một emoji cho mỗi người mỗi tin, tin đã thu hồi,
cuộc trò chuyện khác, emoji ngoài danh sách cho phép), và `tests/test_webapp.py` kiểm tra rằng thân
JSON không phải object trả `400` — không bao giờ `500` — ở gửi, sửa và cảm xúc.
`tests/test_input_hardening.py` quét toàn bộ bề mặt nhận dữ liệu (tham số query, `reply_to`, đăng ký,
hồ sơ, mật khẩu, thân tin nhắn, token CSRF) với các giá trị sai kiểu — `[1, 2]`, `true`, `1.5`,
`1e999`, NUL, chuỗi quá dài — khẳng định `400` và không ghi dòng nào.
