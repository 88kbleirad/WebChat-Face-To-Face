# Endpoint và mã trạng thái

Toàn bộ route của app (`app.py`). Mọi route `/api/*` trả JSON; route trang trả HTML.

| Method | Đường dẫn | Mô tả |
|---|---|---|
| GET/POST | `/signup`, `/login` | Tạo tài khoản / mở phiên đăng nhập (`?next=` phải là đường dẫn nội bộ) |
| POST | `/logout` | Đóng phiên (ngắt luôn socket đang mở của người đó) |
| GET/POST | `/onboarding`, `/profile`, `/password` | Khai hồ sơ, sửa hồ sơ, đổi mật khẩu |
| GET | `/`, `/friends`, `/inbox`, `/notifications` | Trang chủ, bạn bè, danh sách cuộc trò chuyện, lời mời |
| GET | `/search?q=&page=` | Tìm người dùng theo họ tên/nơi ở, 12 kết quả/trang (`page` kẹp 1..1000) |
| GET | `/blocked` | Danh sách người mình đã chặn |
| POST | `/users/<user_id>/block` , `/users/<user_id>/unblock` | Chặn / bỏ chặn một người (huỷ kết bạn, ẩn hai chiều) |
| POST | `/friend-request/<user_id>` | Gửi lời mời kết bạn |
| POST | `/friend-request/<id>/accept` , `/reject` | Trả lời lời mời kết bạn |
| POST | `/friends/<peer_id>/remove` | Huỷ kết bạn (lịch sử tin nhắn vẫn nằm trong MySQL) |
| GET | `/chat/<peer_id>` | Cửa sổ chat (`?q=` tìm kiếm, `?before=<id>` tin cũ hơn) |
| GET | `/api/messages/<peer_id>` | Poll: tin mới, 20 tin gần nhất (trạng thái đã sửa/thu hồi), đang nhập, đang hoạt động, mốc đã đọc của bạn kia. Mỗi tin mang `delivered` (true **chỉ khi** người nhận đã ack `delivered` qua socket) |
| POST | `/api/messages/<peer_id>` | Gửi tin (`body`, `reply_to`, `client_op_id` tuỳ chọn). Gửi lại **cùng** `client_op_id` (8-64 ký tự `A-Za-z0-9_-`) trả về **đúng tin đã tạo** và không tạo dòng mới, kể cả khi hai lần gửi chạy song song; cùng mã nhưng khác nội dung/người nhận/ảnh → `409`. Không gửi mã = hành vi cũ |
| POST | `/api/messages/<peer_id>/image` | Gửi một ảnh (multipart, trường `image`, CSRF bằng header `X-CSRF-Token`); trần **5 MiB** chỉ cho route này và **hạn mức tổng 100 MB/người** (`IMAGE_QUOTA_MB`) — xem [images.md](images.md) |
| GET | `/media/<attachment_id>` | Ảnh đính kèm: chỉ hai người trong hội thoại **và** còn là bạn bè, tin đã thu hồi ⇒ `404` — xem [images.md](images.md) |
| PATCH/DELETE | `/api/messages/<peer_id>/<message_id>` | Sửa / thu hồi tin của mình |
| PUT/DELETE | `/api/messages/<peer_id>/<message_id>/reaction` | Thả/đổi (`{"emoji": "👍"}`) hoặc bỏ cảm xúc của bạn cho một tin; trả về JSON tin nhắn kèm `reactions` |
| POST/DELETE | `/api/messages/<peer_id>/<message_id>/pin` | Ghim/bỏ ghim một tin (tối đa 5 tin/hội thoại); trả về tin nhắn + danh sách `pinned` |
| POST | `/api/messages/<peer_id>/read` | Đánh dấu đã đọc cuộc trò chuyện |
| POST | `/api/typing/<peer_id>` | Tín hiệu “đang nhập...” |
| POST | `/api/presence` | Nhịp tim báo đang hoạt động |
| GET | `/api/notifications/count` | `{pending, unread}` cho huy hiệu trên thanh điều hướng (lưới an toàn 10 giây; bình thường server đẩy số mới qua sự kiện socket `badge`) |
| GET | `/dashboard` | Thống kê cơ sở dữ liệu, chỉ email trong `ADMIN_EMAILS`, lọc theo `start_date`, `end_date` (tối đa 366 ngày); chỉ số liệu tổng hợp |

## Quy ước thân JSON

Thân JSON: mọi route nhận thân (gửi, sửa, cảm xúc) đều đọc bằng `app._json_object()`, hàm này
**chỉ nhận object JSON** và coi mọi thứ khác — `[1, 2]`, `"abc"`, `123`, `true`, thân thiếu hoặc
hỏng — là rỗng, nên route trả về lỗi thường lệ `400` và không ghi gì. Đừng dùng
`request.get_json(silent=True) or {}` thay cho nó: `get_json` trả về nguyên giá trị khi JSON hợp lệ
mà không phải object (nó chỉ đổi JSON thiếu/hỏng thành `None`), nên `payload.get(...)` ném
`AttributeError` → `500`. Trường văn bản đọc bằng `services.messaging._text_field()`, chỉ nhận chuỗi:
`{"body": [1, 2]}`, `123` hay một object là `400` — không bị `str()` ép thành nội dung tin nhắn.

## Ảnh đính kèm trong JSON

Mỗi tin nhắn có `attachment`:
`{id, url, mime, bytes, width, height, display_width, display_height}` hoặc `null`.
`width`/`height` là kích thước **gốc sau khi xoay theo EXIF**; `display_*` do server tính bằng
`services.media._fit_within(w, h, 400, 300)` — thu vừa khung và **không phóng to** (ảnh 50×50 hiện 50×50) —
giao diện đặt vào thuộc tính `width`/`height` của `<img>` để chừa đúng chỗ trước khi ảnh tải xong.
Ảnh cũ chưa đo kích thước trả cả bốn trường `null` (giữ tỉ lệ bằng CSS, có thể giật một lần;
điền bằng `scripts/backfill_image_dims.py`).

## Mã trạng thái

`400` đầu vào sai (kể cả thân JSON không phải object) hoặc thiếu token CSRF,
`302` về `/login` khi chưa đăng nhập,
`401` sai thông tin đăng nhập / gọi API khi chưa có phiên, `403` chat với người chưa kết bạn hoặc mở
`/dashboard` khi email không nằm trong `ADMIN_EMAILS`, `404` sửa tin không phải của mình (cả thả cảm
xúc/ghim tin ngoài cuộc trò chuyện) và mọi trường hợp không có quyền xem ảnh,
`409` mã thao tác (`client_op_id`) đã dùng cho một thao tác khác nội dung — **không** ghi thêm dòng
nào, `413` thân request vượt trần — **256 KB cho mọi route, riêng `POST /api/messages/<peer_id>/image`
được nới lên 5 MiB (dung lượng **tệp**; request cộng thêm 64 KiB cho phần bao multipart)** — hoặc người dùng đã hết **hạn mức tổng dung lượng ảnh** (`IMAGE_QUOTA_MB`,
mặc định 100 MB), `429` vượt giới hạn tần suất
(kèm header `Retry-After`; JSON cho `/api/*`), `503` không kết nối được MySQL (trang HTML hoặc JSON
cho `/api/*`).

## CSRF

Token CSRF được so sánh ở dạng **byte**: `secrets.compare_digest` ném `TypeError` với chuỗi `str`
chứa ký tự ngoài ASCII, nên một POST có ô `csrf_token` (hoặc header `X-CSRF-Token`) chứa `ộ` từng
trả `500` ở mọi route. Mọi trường hợp không khớp — kể cả giá trị ngoài ASCII — đều là `400`.

Route upload ảnh bắt buộc gửi token bằng **header** `X-CSRF-Token`: hook CSRF đọc header trước, nếu
không có mới đọc `request.form` — đọc form sẽ parse multipart theo trần 256 KB *trước khi* view kịp
nới trần cho ảnh (chi tiết ở [images.md](images.md)).
