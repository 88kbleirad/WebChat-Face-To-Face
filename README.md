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
| Tìm bạn | `/search?q=&page=` tìm theo **họ tên hoặc nơi ở** (không tìm theo email), 12 kết quả/trang, ẩn người chưa onboarding và người bị chặn hai chiều; thẻ dùng chung macro `suggest_card` với gợi ý ở trang chủ |
| Chặn | `/blocked` + nút “Chặn” (có hộp xác nhận) trên thẻ bạn và trang chat: bảng `user_blocks`, huỷ kết bạn, ẩn hai chiều khỏi gợi ý/tìm kiếm, hộp thư của **người chặn** bỏ qua người bị chặn; lời mời bị từ chối với cùng một thông báo để không lộ ai chặn ai; tin nhắn cũ vẫn giữ |
| Ghim tin | `messages.pinned_at`, tối đa 5 tin/hội thoại, cả hai bên ghim được; thanh “Đã ghim” tự cập nhật theo polling, bấm một mục thì cuộn tới tin; thu hồi tin thì bỏ ghim |
| Realtime | Tin nhắn, sửa/thu hồi, cảm xúc, ghim, “đang nhập”, “đã xem”, “đang hoạt động” tới ngay qua **WebSocket** (Flask-SocketIO, chế độ `threading`); mất kết nối thì tự quay lại vòng poll 2 giây, mọi API `/api/*` vẫn nguyên vẹn làm đường dự phòng |
| Hộp thư | `/inbox` — mỗi cuộc trò chuyện một dòng: tin cuối, thời gian, số tin chưa đọc, chấm “đang hoạt động”; huy hiệu trên thanh điều hướng cập nhật **ngay** qua socket (nhịp poll 10 giây giữ làm lưới an toàn) |
| Chat | Trò chuyện một-một lưu trong `messages`: trả lời kèm trích dẫn, sửa, thu hồi (xoá mềm, xoá nội dung), tải tin cũ hơn, tìm trong cuộc trò chuyện, mốc “Đã xem”, báo “đang nhập...”, nhịp tim báo “đang hoạt động” |
| Ảnh | Gửi ảnh trong chat 1-1: chỉ png/jpeg/gif/webp kiểm bằng **nội dung**, tối đa 5 MiB và 30 ảnh/5 phút; ảnh chỉ hai người trong hội thoại tải được qua `/media/<id>`; thu hồi tin thì xoá file |
| Cảm xúc | Reaction emoji trên từng tin nhắn (`message_reactions`): mỗi người **một** cảm xúc cho mỗi tin (thả emoji khác là đổi, bấm lại chính nó là bỏ), chip hiện emoji + số người, thu hồi tin thì cảm xúc biến mất, và cảm xúc **không** tính vào số tin chưa đọc |
| Giao diện | 6 bộ màu chọn trên thanh điều hướng, lưu trong `localStorage`, áp dụng trước lần vẽ đầu tiên |
| Dashboard | **Chỉ email trong `ADMIN_EMAILS`** (không dựa vào `users.role`): thẻ số liệu, số tin theo ngày, người gửi nhiều tin nhất, kích thước bảng lấy từ `information_schema` (matplotlib vẽ ở server → PNG base64), khoảng lọc tối đa **366 ngày**. Không hiện nội dung tin: chỉ “[nội dung riêng tư · N ký tự]” (độ dài lấy bằng `CHAR_LENGTH`, `body` không được `SELECT`) |
| Bảo mật | `next`/Referer chỉ nhận đường dẫn nội bộ (chặn `//`, `\`, `%5c`, `%2f%2f`, NUL, ký tự điều khiển); đăng nhập sai 8 lần/5 phút theo (IP, email) và 40 lần/5 phút theo IP → `429` + `Retry-After`; giới hạn cho signup/gửi tin/sửa-thu hồi-ghim-chặn/lời mời/đổi mật khẩu/tìm kiếm; `users.session_version` đăng xuất mọi phiên khác khi đổi mật khẩu; header bảo mật + CSP nonce; thân request tối đa 256 KB |

## Chạy

```bash
pip install -r requirements.txt
# khởi động MySQL (XAMPP) → import schema.sql (phpMyAdmin → Import) → tạo webchat_db
# đã có cơ sở dữ liệu tạo bằng schema.sql cũ? chạy migrations thay vì xoá:
#   mysql -u root webchat_db < migrations/001_add_users_role.sql
#   mysql -u root webchat_db < migrations/002_add_message_reactions.sql
#   mysql -u root webchat_db < migrations/003_blocks_pins_session_version.sql
cp .env.example .env        # Windows: copy .env.example .env
python app.py               # http://127.0.0.1:5000
```

Đăng ký tài khoản đầu tiên trong trình duyệt; tài khoản thứ hai sẽ hiện ở mục “Kết nối người học mới”.
`schema.sql` viết cho cơ sở dữ liệu mới — nếu đã có `webchat_db` cũ, chạy migrations trong
`migrations/` hoặc xoá nó trước khi import.

**Nâng cấp từ bản cũ:** migration `003` thêm `users.session_version`, `messages.pinned_at` và bảng
`user_blocks`. Sau khi chạy, **mọi phiên đăng nhập cũ bị đăng xuất đúng một lần** (cookie cũ không
có `sv` nên không khớp `session_version`) — hãy đăng nhập lại. Chạy file migration hai lần cũng an
toàn: mỗi cột được kiểm tra qua `information_schema` trước khi `ALTER` (MySQL 8 không hiểu
`ADD COLUMN IF NOT EXISTS`; MariaDB thì có, ghi chú trong file).

Muốn mở `/dashboard`, thêm email của bạn vào `ADMIN_EMAILS` (dấu phẩy nếu nhiều người):

```bash
ADMIN_EMAILS=ban@example.com python app.py     # .env: ADMIN_EMAILS=ban@example.com
```

`users.role = 'admin'` **không** còn mở dashboard — quyền xem thống kê chỉ theo `ADMIN_EMAILS`.

## Cấu trúc

| File | Vai trò |
|---|---|
| `app.py` | Route Flask: tài khoản, hồ sơ, bạn bè, tìm kiếm, chặn, hộp thư, chat + JSON API (ghim, cảm xúc), dashboard, header/CSP, xử lý lỗi |
| `db.py` | Tầng MySQL: người dùng, lời mời kết bạn, chặn, tin nhắn (kèm ghim), mốc đã đọc, đang nhập, tìm kiếm, thống kê |
| `ratelimit.py` | Giới hạn tần suất trong RAM (cửa sổ trượt, có trần số khoá) |
| `schema.sql` | Tạo cơ sở dữ liệu `webchat_db` + 7 bảng |
| `templates/`, `static/` | Trang Jinja2, stylesheet với các bộ màu, JavaScript thuần (nonce CSP, `data-confirm`) |
| `migrations/` | SQL tăng dần cho cơ sở dữ liệu tạo bằng `schema.sql` đời trước (001 → 003) |
| `test_db.py` | Script smoke chạy tay (tạo 2 người dùng, một tình bạn, một tin trả lời, mốc đã đọc, đang nhập) |

## Endpoints

| Method | Đường dẫn | Mô tả |
|---|---|---|
| GET/POST | `/signup`, `/login` | Tạo tài khoản / mở phiên đăng nhập (`?next=` phải là đường dẫn nội bộ) |
| POST | `/logout` | Đóng phiên |
| GET/POST | `/onboarding`, `/profile`, `/password` | Khai hồ sơ, sửa hồ sơ, đổi mật khẩu |
| GET | `/`, `/friends`, `/inbox`, `/notifications` | Trang chủ, bạn bè, danh sách cuộc trò chuyện, lời mời |
| GET | `/search?q=&page=` | Tìm người dùng theo họ tên/nơi ở, 12 kết quả/trang (`page` kẹp 1..1000) |
| GET | `/blocked` | Danh sách người mình đã chặn |
| POST | `/users/<user_id>/block` , `/users/<user_id>/unblock` | Chặn / bỏ chặn một người (huỷ kết bạn, ẩn hai chiều) |
| POST | `/friend-request/<user_id>` | Gửi lời mời kết bạn |
| POST | `/friend-request/<id>/accept` , `/reject` | Trả lời lời mời kết bạn |
| POST | `/friends/<peer_id>/remove` | Huỷ kết bạn (lịch sử tin nhắn vẫn nằm trong MySQL) |
| GET | `/chat/<peer_id>` | Cửa sổ chat (`?q=` tìm kiếm, `?before=<id>` tin cũ hơn) |
| GET | `/api/messages/<peer_id>` | Poll: tin mới, 20 tin gần nhất (trạng thái đã sửa/thu hồi), đang nhập, đang hoạt động, mốc đã đọc của bạn kia |
| POST | `/api/messages/<peer_id>` | Gửi tin (`body`, `reply_to` tuỳ chọn) |
| PATCH/DELETE | `/api/messages/<peer_id>/<message_id>` | Sửa / thu hồi tin của mình |
| PUT/DELETE | `/api/messages/<peer_id>/<message_id>/reaction` | Thả/đổi (`{"emoji": "👍"}`) hoặc bỏ cảm xúc của bạn cho một tin; trả về JSON tin nhắn kèm `reactions` |
| POST/DELETE | `/api/messages/<peer_id>/<message_id>/pin` | Ghim/bỏ ghim một tin (tối đa 5 tin/hội thoại); trả về tin nhắn + danh sách `pinned` |
| POST | `/api/messages/<peer_id>/read` | Đánh dấu đã đọc cuộc trò chuyện |
| POST | `/api/typing/<peer_id>` | Tín hiệu “đang nhập...” |
| POST | `/api/presence` | Nhịp tim báo đang hoạt động |
| GET | `/api/notifications/count` | `{pending, unread}` cho huy hiệu trên thanh điều hướng (lưới an toàn 10 giây; bình thường server đẩy số mới qua sự kiện socket `badge`) |
| GET | `/dashboard` | Thống kê cơ sở dữ liệu, chỉ email trong `ADMIN_EMAILS`, lọc theo `start_date`, `end_date` (tối đa 366 ngày); chỉ số liệu tổng hợp |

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
`/dashboard` khi email không nằm trong `ADMIN_EMAILS`, `404` sửa tin không phải của mình (cả thả cảm
xúc/ghim tin ngoài cuộc trò chuyện), `413` thân request vượt 256 KB, `429` vượt giới hạn tần suất
(kèm header `Retry-After`; JSON cho `/api/*`), `503` không kết nối được MySQL (trang HTML hoặc JSON
cho `/api/*`).

Token CSRF được so sánh ở dạng **byte**: `secrets.compare_digest` ném `TypeError` với chuỗi `str`
chứa ký tự ngoài ASCII, nên một POST có ô `csrf_token` (hoặc header `X-CSRF-Token`) chứa `ộ` từng
trả `500` ở mọi route. Mọi trường hợp không khớp — kể cả giá trị ngoài ASCII — đều là `400`.

## Sự kiện WebSocket (realtime)

Client ở `templates/chat.html`: thư viện **Socket.IO 4.8.1 (MIT)** đặt sẵn ở
`static/socket.io.min.js` (không gọi CDN lúc chạy, CSP `script-src 'self'` cho phép), cộng phần nối
sự kiện viết tay trong trang (JavaScript thuần, luôn dùng `textContent`).

**Xác thực & chống CSWSH:** socket dùng chính cookie phiên của HTTP (`SameSite=Lax`); trong `connect`,
server đọc `session['user_id']`, nạp người dùng và lặp lại phép kiểm `session_version` như HTTP, đồng
thời kiểm header `Origin` theo `SOCKETIO_ALLOWED_ORIGINS` — **thiếu Origin cũng bị từ chối**. Đổi mật
khẩu hoặc đăng xuất thì socket của người đó bị ngắt ngay.

**Client gửi → server** (mỗi sự kiện một object JSON, cùng quy tắc kiểm tra kiểu như API HTTP):

| Sự kiện | Payload | Ghi chú |
|---|---|---|
| `join` | `{peer_id}` | vào room của hội thoại; chỉ khi hai người đang là bạn bè |
| `send` | `{peer_id, body, reply_to?}` | giống `POST /api/messages/<peer>` |
| `edit` | `{peer_id, message_id, body}` | giống `PATCH` |
| `recall` | `{peer_id, message_id}` | giống `DELETE` |
| `react` | `{peer_id, message_id, emoji\|null}` | `null`/`""` là bỏ cảm xúc |
| `pin` | `{peer_id, message_id, pinned}` | `pinned` phải là true/false |
| `read` | `{peer_id}` | mốc “đã xem” |
| `typing` | `{peer_id}` | tín hiệu “đang nhập” (client tự hạn 3 giây/lần) |
| `presence` | `{}` | nhịp tim “đang hoạt động” |

**Server gửi → client**: `ready` (`{user_id, peer_id}` sau khi vào room), `message:new`
(`{message}`), `message:updated` (`{message, pinned}` — sửa/thu hồi/cảm xúc/ghim), `read`
(`{user_id, last_read_id}`), `typing` (`{user_id, typing}`), `presence` (`{user_id, online}`),
`conversation:closed` (`{reason: "blocked"}` khi bị chặn giữa chừng), `badge`
(`{pending?}`/`{unread?}` — chỉ trường vừa đổi; xem mục huy hiệu bên dưới), `error`
(`{event, error, retry?}` — payload sai/hết hạn mức thì chỉ trả lỗi, **không** ngắt kết nối).

**Huy hiệu trên thanh điều hướng** (lời mời kết bạn + tin chưa đọc) đi qua đúng socket đó: khi một
tin được gửi tới bạn, khi bạn đọc ở một tab khác, khi có lời mời kết bạn hoặc bạn chặn/bỏ chặn ai,
server phát `badge` cho **mọi tab** của bạn (`realtime.broadcast_badge` → `_emit_to_user`), nên huy
hiệu đổi ngay thay vì chờ nhịp HTTP. Trang chat dùng socket sẵn có của nó; các trang khác mở một
socket nhỏ trong `templates/base.html` (bỏ qua khi đã ở trang chat). Nhịp `GET
/api/notifications/count` mỗi 10 giây trong `static/app.js` vẫn giữ: mất sự kiện hay không mở được
socket thì huy hiệu vẫn đúng sau tối đa 10 giây.

Mọi sự kiện ghi gọi **đúng hàm dịch vụ** mà route HTTP dùng (`app._api_*`), nên quyền, kiểm tra kiểu,
hạn mức và thông báo lỗi giống hệt HTTP; phần phát sự kiện cũng nằm trong đó nên gửi bằng HTTP hay
bằng socket thì hai bên đều nhận như nhau. Thân sự kiện bị chặn ở 256 KB (bằng `MAX_CONTENT_LENGTH`)
và mỗi người có hạn mức riêng `socket:<user_id>` 240 sự kiện/phút.

**Ghi tin vẫn đi qua HTTP JSON** (`POST/PATCH/DELETE` giữ CSRF và kiểm tra như cũ); WebSocket lo phần
nhận tức thì và các tín hiệu. Vì vậy trang chat vẫn chạy đủ chức năng khi socket không mở được —
`poll()` 2 giây tự bật lại khi `disconnect`/`connect_error`.

## Ảnh trong chat

- **Nhận**: `POST /api/messages/<peer_id>/image` (multipart, trường `image`, CSRF gửi bằng header
  `X-CSRF-Token`). Chỉ nhận **PNG / JPEG / GIF / WEBP**, kiểm bằng **magic bytes** của nội dung —
  tên file và đuôi do client gửi bị bỏ qua; SVG/HTML/PHP đổi đuôi `.png` đều bị từ chối (400).
- **Giới hạn**: mỗi ảnh ≤ **5 MiB** (chỉ route này được nới trần; mọi route khác vẫn 256 KB), và
  **30 ảnh / 5 phút / người dùng**. Vượt trần request ⇒ 413; quá hạn mức ⇒ 429 kèm `Retry-After`.
- **Lưu**: `UPLOAD_DIR` (mặc định `instance/uploads/`), tên file do server sinh
  `<YYYY>/<MM>/<32 hex>.<ext>`, **không** nằm dưới `static/` nên không có URL tĩnh nào chạm tới.
  Ghi file xong mà giao dịch DB lỗi thì file bị xoá ngay (không để rác).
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
- **Hạn chế**: file **không được re-encode** (không thêm Pillow) nên **EXIF, kể cả toạ độ GPS,
  được giữ nguyên** trong ảnh gốc. Chưa có chức năng xoá tài khoản nên nếu có, file ảnh sẽ thành
  mồ côi trên đĩa — chấp nhận, dọn thủ công trong `UPLOAD_DIR`.

## Cấu hình triển khai

| Biến | Mặc định | Ý nghĩa |
|---|---|---|
| `ADMIN_EMAILS` | rỗng | Email được xem `/dashboard`, cách nhau bởi dấu phẩy, so sánh không phân biệt hoa/thường. `users.role` **không** còn dùng cho việc này |
| `SOCKETIO_ALLOWED_ORIGINS` | suy ra từ `FLASK_HOST`/`FLASK_PORT` | Origin được phép mở WebSocket, cách nhau bởi dấu phẩy (ví dụ `https://chat.example.com`). Kết nối thiếu header `Origin` bị từ chối; chạy thật sau tên miền thì **phải** đặt biến này |
| `UPLOAD_DIR` | `<repo>/instance/uploads` | Thư mục lưu ảnh chat (ngoài `static/`, không phục vụ trực tiếp); thư mục con `YYYY/MM/` tự tạo. Phải ghi được bởi tiến trình chạy app và nên sao lưu cùng DB |
| `FLASK_SECRET_KEY` | sinh ngẫu nhiên | Khoá ký cookie phiên. Thiếu, ngắn hơn 16 ký tự hoặc bắt đầu bằng `doi-` thì app **không dừng** mà dùng `secrets.token_hex(32)` cho tiến trình này và ghi cảnh báo — phiên cũ mất khi khởi động lại |
| `FLASK_DEBUG` | `0` | Chỉ bật dev khi đặt rõ `1`; production không bao giờ bật nhầm |
| `SESSION_COOKIE_SECURE` | `0` | Đặt `1` khi chạy sau HTTPS (bật cookie `Secure` và header HSTS) |

- **Rate limit nằm trong RAM của MỘT tiến trình.** Chạy nhiều worker (gunicorn/uWSGI) thì mỗi
  worker đếm riêng, giới hạn thực tế nhân theo số worker; muốn chia sẻ đúng thì phải dùng Redis.
  Bộ đếm có trần `ratelimit.MAX_KEYS` (50 000 khoá, bỏ khoá ít dùng nhất) nên đổi email/IP liên tục
  không làm phình bộ nhớ.
- **WebSocket chạy chế độ `threading` (một tiến trình).** Room của Socket.IO và danh sách kết nối
  đang mở (dùng cho `message:new`, `badge`, ngắt khi đăng xuất) đều nằm trong RAM: chạy
  nhiều worker thì hai người có thể rơi vào hai worker khác nhau và **không** thấy tin của nhau —
  phải thêm `message_queue` (Redis) và sticky session, hoặc giữ `--workers 1`. Không dùng
  eventlet/gevent vì phải monkey-patch cả `mysql-connector`/`pandas`/`matplotlib` đang dùng.
- **Sau reverse proxy (nginx, Caddy...) hãy bật `ProxyFix`** để `request.remote_addr` là IP thật:
  `app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)`. Không bật thì mọi người dùng chung
  một khoá giới hạn theo IP (và `X-Forwarded-For` do client tự đặt sẽ bị tin nếu bật quá nhiều lớp).
- Thân request tối đa 256 KB (`MAX_CONTENT_LENGTH`), vượt là `413`.
- CSP: `script-src 'self' 'nonce-<mỗi request>'` — script inline phải mang `nonce="{{ csp_nonce() }}"`;
  không dùng `onclick`/`onsubmit`/`javascript:` (form cần xác nhận dùng `data-confirm`, một listener
  `submit` trong `static/app.js`). Header kèm `X-Content-Type-Options`, `X-Frame-Options: DENY`,
  `Referrer-Policy: same-origin`, `Permissions-Policy`, và `Cache-Control: no-store` khi đã đăng nhập.

## Cơ sở dữ liệu

- `users` — tài khoản (`email` duy nhất, `password_hash`, `role` ENUM(`user`/`admin`)), hồ sơ,
  `is_onboarded`, `last_seen_at` (chỉ ghi nhiều nhất một lần mỗi 30 giây),
  `session_version` (tăng mỗi lần đổi mật khẩu; cookie phiên mang `sv`, lệch là bị đăng xuất).
- `friend_requests` — một dòng cho mỗi cặp (`UNIQUE(sender_id, recipient_id)`), `status` ENUM, hai id đều là khoá ngoại.
- `messages` — `user_a_id < user_b_id` (CHECK) nên mỗi cặp luôn dùng chung một cuộc trò chuyện,
  `reply_to_id` là khoá ngoại trỏ về chính bảng, `edited_at`, `deleted_at` (xoá mềm),
  `pinned_at` (NULL = chưa ghim; thu hồi tin thì đặt lại NULL).
- `user_blocks` — `(blocker_id, blocked_id)` là khoá chính, FK `ON DELETE CASCADE`, CHECK không tự
  chặn mình; chặn một chiều nhưng hiệu ứng hai chiều (lời mời, gợi ý, tìm kiếm), hộp thư chỉ của
  người chặn bị ẩn.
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
pip install -r requirements-dev.txt   # gồm -r requirements.txt, cộng pytest + playwright
playwright install chromium           # Chromium cho 2 test bố cục 375 px
export DB_NAME=webchat_db_test        # Windows: set DB_NAME=webchat_db_test
pytest -q
```

Test tự dựng cơ sở dữ liệu test từ `schema.sql`, `TRUNCATE` giữa các test, và từ chối chạy khi
`DB_NAME=webchat_db`. `tests/test_realtime.py` dựng kết nối `socketio.test_client` thật để canh
WebSocket: từ chối khi chưa đăng nhập / Origin lạ / thiếu Origin / phiên cũ, người lạ và người bị
chặn không vào được room, tin và các cập nhật (sửa, thu hồi, cảm xúc, ghim) tới đối phương ngay, tín
hiệu “đang nhập”/“đã xem”/“đang hoạt động”, payload sai kiểu không ghi CSDL, và **polling cũ vẫn
chạy** khi không mở socket. Bộ test phủ lược đồ (cột, index, khoá ngoại, utf8mb4), tầng dữ liệu (người
dùng, bạn bè, tin nhắn, mốc đã đọc, đang nhập, thống kê), quản lý kết nối và tài nguyên, các lần thử
SQL injection, việc dùng index ở mức 10 000 dòng, và các luồng trên trình duyệt qua test client của
Flask: đăng ký → onboarding → lời mời → chat (trả lời, sửa, thu hồi, tìm kiếm, phân trang) → huy hiệu
hộp thư → huỷ kết bạn → đổi mật khẩu — cộng với các quy tắc bảo mật và hiệu năng thêm sau:
dashboard chỉ theo `ADMIN_EMAILS` và không có nội dung tin nhắn (`tests/test_dashboard_admin.py`), chặn
open redirect (`tests/test_login_redirect.py`), quy tắc khoá phiên khi khởi động
(`tests/test_app_config.py`), giới hạn tần suất (`tests/test_login_rate_limit.py`), pool kết nối
(`tests/test_db_pool.py`) và hạn mức truy vấn của một lần poll (`tests/test_poll_queries.py`).
`tests/test_chat_mobile_layout.py` mở Chromium thật qua Playwright ở khung 375 px để canh thanh
“Đã ghim”: tin ghim dài không được kéo panel rộng ra (tràn ngang, đẩy nút “Gửi” khỏi màn) và tin ghim
ngắn phải giữ nguyên bề rộng tự nhiên. Máy chưa có trình duyệt thì test tự bỏ qua; muốn chạy đủ thì
cài `requirements-dev.txt` rồi `playwright install chromium`. CI trong `.github/workflows/tests.yml`
chạy đúng các lệnh trên (MySQL 8.4 + Chromium) nên 2 test bố cục cũng chạy ở đó.
Cảm xúc có bộ test riêng (`tests/test_reactions.py`: một emoji cho mỗi người mỗi tin, tin đã thu hồi,
cuộc trò chuyện khác, emoji ngoài danh sách cho phép), và `tests/test_webapp.py` kiểm tra rằng thân
JSON không phải object trả `400` — không bao giờ `500` — ở gửi, sửa và cảm xúc.
`tests/test_input_hardening.py` quét toàn bộ bề mặt nhận dữ liệu (tham số query, `reply_to`, đăng ký,
hồ sơ, mật khẩu, thân tin nhắn, token CSRF) với các giá trị sai kiểu — `[1, 2]`, `true`, `1.5`,
`1e999`, NUL, chuỗi quá dài — khẳng định `400` và không ghi dòng nào.
`tests/test_vulnerabilities.py` giữ các lỗ hổng đã bịt (dashboard theo email, open redirect,
`session_version`, header/CSP + nonce, 413, IDOR sửa/thu hồi tin, race lời mời 25 vòng, hash giả chống
lộ email qua thời gian); `tests/test_new_features.py` phủ chặn người dùng, tìm người dùng và ghim tin
(gồm IDOR ghim, trần 5 tin với 12 luồng, race chặn ↔ lời mời, XSS trong tên/nội dung);
`tests/test_migration.py` dựng DB từ `tests/fixtures/schema_v1.sql`, chạy migration **hai lần** rồi
so từng cột/kiểu/thứ tự với `schema.sql` mới.
