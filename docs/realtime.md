# Realtime: WebSocket, sự kiện và huy hiệu

Client ở `templates/chat.html` (và socket badge nhỏ ở `templates/base.html`): thư viện
**Socket.IO 4.8.1 (MIT)** đặt sẵn ở `static/socket.io.min.js` (không gọi CDN lúc chạy, CSP
`script-src 'self'` cho phép), cộng phần nối sự kiện viết tay trong trang (JavaScript thuần, luôn
dùng `textContent`).

**Xác thực & chống CSWSH:** socket dùng chính cookie phiên của HTTP (`SameSite=Lax`); trong `connect`,
server đọc `session['user_id']`, nạp người dùng và lặp lại phép kiểm `session_version` như HTTP, đồng
thời kiểm header `Origin` theo `SOCKETIO_ALLOWED_ORIGINS` — **thiếu Origin cũng bị từ chối**. Đổi mật
khẩu hoặc đăng xuất thì socket của người đó bị ngắt ngay.

## Client gửi → server

Mỗi sự kiện một object JSON, cùng quy tắc kiểm tra kiểu như API HTTP:

| Sự kiện | Payload | Ghi chú |
|---|---|---|
| `join` | `{peer_id}` | vào room của hội thoại; chỉ khi hai người đang là bạn bè |
| `send` | `{peer_id, body, reply_to?, client_op_id?}` | giống `POST /api/messages/<peer>`; gửi lại cùng `client_op_id` chỉ tạo một tin |
| `edit` | `{peer_id, message_id, body}` | giống `PATCH` |
| `recall` | `{peer_id, message_id}` | giống `DELETE` |
| `react` | `{peer_id, message_id, emoji\|null}` | `null`/`""` là bỏ cảm xúc |
| `pin` | `{peer_id, message_id, pinned}` | `pinned` phải là true/false |
| `read` | `{peer_id}` | mốc “đã xem” |
| `delivered` | `{peer_id, message_id}` | người **nhận** xác nhận đã nhận tin; ghi `messages.delivered_at` một lần |
| `typing` | `{peer_id}` | tín hiệu “đang nhập” (client tự hạn 3 giây/lần) |
| `presence` | `{}` | nhịp tim “đang hoạt động” |

## Server gửi → client

`ready` (`{user_id, peer_id}` sau khi vào room), `message:new`
(`{message}`), `message:updated` (`{message, pinned}` — sửa/thu hồi/cảm xúc/ghim), `read`
(`{user_id, last_read_id}`), `typing` (`{user_id, typing}`), `presence` (`{user_id, online}`),
`conversation:closed` (`{reason: "blocked"}` khi bị chặn, `{reason: "unfriended"}` khi bị huỷ kết
bạn giữa chừng — cả hai đều đá mọi socket của cặp đó ra khỏi room), `badge`
(`{pending?}`/`{unread?}` — chỉ trường vừa đổi; xem mục huy hiệu bên dưới), `error`
(`{event, error, retry?}` — payload sai/hết hạn mức thì chỉ trả lỗi, **không** ngắt kết nối),
`message:delivered` (`{message}` — người nhận vừa ack, nên `message.delivered = true`).

### Bốn trạng thái của một tin (theo bằng chứng, không suy đoán)

| Trạng thái | Nghĩa | Bằng chứng |
|---|---|---|
| `pending` | client đã vẽ bong bóng tạm, server **chưa** xác nhận | bong bóng `.msg.pending` không có `data-id` |
| `sent` | server đã COMMIT một dòng trong `messages` | phản hồi có `message.id` (hoặc tin tới qua `message:new`) |
| `delivered` | máy người nhận đã xử lý tin và ack | `messages.delivered_at IS NOT NULL` |
| `read` | người nhận đã đọc tới tin đó | `chat_states.last_read_message_id >= messages.id` |

`failed` là trạng thái **chỉ có ở client**: phản hồi lỗi/timeout sau khi đã thử. Nó không chứng minh
server chưa ghi — vì vậy lần "Thử lại" **phải** dùng lại đúng `client_op_id`, nếu không sẽ nhân đôi.

## Huy hiệu trên thanh điều hướng

Huy hiệu (lời mời kết bạn + tin chưa đọc) đi qua đúng socket đó: khi một tin được gửi tới bạn, khi
bạn đọc ở một tab khác, khi có lời mời kết bạn hoặc bạn chặn/bỏ chặn ai, server phát `badge` cho
**mọi tab** của bạn (`services.events.broadcast_badge` → `_emit_to_user`), nên huy hiệu đổi ngay thay
vì chờ nhịp HTTP. Trang chat dùng socket sẵn có của nó; các trang khác mở một socket nhỏ trong
`templates/base.html` (bỏ qua khi đã ở trang chat). Nhịp `GET /api/notifications/count` mỗi 10 giây
trong `static/app.js` vẫn giữ: mất sự kiện hay không mở được socket thì huy hiệu vẫn đúng sau tối đa
10 giây.

## Dùng chung hàm dịch vụ với HTTP

Mọi sự kiện ghi gọi **đúng hàm dịch vụ** mà route HTTP dùng (`services.messaging._api_*`), nên quyền,
kiểm tra kiểu, hạn mức và thông báo lỗi giống hệt HTTP; phần phát sự kiện cũng nằm trong đó nên gửi
bằng HTTP hay bằng socket thì hai bên đều nhận như nhau. Thân sự kiện bị chặn ở 256 KB (bằng
`MAX_CONTENT_LENGTH`) và mỗi người có hạn mức riêng `socket:<user_id>` 240 sự kiện/phút.

**Ghi tin vẫn đi qua HTTP JSON** (`POST/PATCH/DELETE` giữ CSRF và kiểm tra như cũ); WebSocket lo phần
nhận tức thì và các tín hiệu. Vì vậy trang chat vẫn chạy đủ chức năng khi socket không mở được —
`poll()` 2 giây tự bật lại khi `disconnect`/`connect_error`. Ảnh cũng gửi bằng HTTP multipart
(`POST /api/messages/<peer_id>/image`) rồi phát qua cùng sự kiện `message:new`.

## Hạn chế khi chạy nhiều worker

**WebSocket chạy chế độ `threading` (một tiến trình).** Room của Socket.IO và danh sách kết nối
đang mở (dùng cho `message:new`, `badge`, ngắt khi đăng xuất) đều nằm trong RAM: chạy nhiều worker
thì hai người có thể rơi vào hai worker khác nhau và **không** thấy tin của nhau — phải thêm
`message_queue` (Redis) và sticky session, hoặc giữ `--workers 1`. Không dùng eventlet/gevent vì phải
monkey-patch cả `mysql-connector`/`pandas`/`matplotlib` đang dùng. Giới hạn tần suất cũng nằm trong
RAM của một tiến trình (xem [security.md](security.md)).

## Kiểm thử realtime

`tests/test_realtime.py` (hợp đồng phía server) và `tests/test_realtime_browser.py` (Chromium thật,
2 context) — xem [testing.md](testing.md).
