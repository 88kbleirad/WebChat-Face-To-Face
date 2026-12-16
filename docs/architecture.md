# Kiến trúc module

Ứng dụng là **modular monolith**: một tiến trình Flask, một CSDL MySQL, nhưng các miền nghiệp
vụ tách thành module có ranh giới rõ. Tài liệu này ghi lại ai sở hữu logic gì, chiều phụ thuộc,
và những phương án đã cân nhắc nhưng **không** chọn (kèm bằng chứng).

## Frontend không cần build

Jinja dựng trang và lịch sử chat ngay trong phản hồi HTML. Trang chat nạp module ES
`static/js/chat/boot.js` từ cùng origin; không cần framework, npm, CDN hay bước bundle.
CSP tiếp tục dùng `script-src 'self'` cho module ngoài và nonce cho phần khởi tạo theme.

| Tệp | Trách nhiệm |
|---|---|
| `static/js/chat/store.js` | Trạng thái soạn tin, con trỏ phân trang, mã gửi lại, thứ tự thao tác cảm xúc, vòng đời kết nối |
| `static/js/chat/api.js` | HTTP/CSRF, upload multipart, kết nối Socket.IO và chuyển sự kiện |
| `static/js/chat/render.js` | Bong bóng, thanh ghim, trạng thái tải/lỗi, focus và thông báo cho trình đọc màn hình |
| `static/js/chat/boot.js` | Nối sự kiện người dùng với mạng, cập nhật trạng thái và giao diện; WebSocket và poll dùng cùng đường vẽ |
| `static/app.js` | Theme, badge ở cả hai thanh điều hướng, offline, ảnh lỗi và lightbox |
| `static/style.css` | Token màu, khoảng cách, cỡ chữ, bán kính; responsive và giảm chuyển động |

Chọn module ES để giữ first paint từ server và cơ chế offline hiện có. Đổi sang framework sẽ
thêm pipeline mà các trang chủ yếu render từ server chưa cần. Đổi sang client-only rendering
sẽ bỏ lịch sử chat khỏi HTML ban đầu. Hai renderer Jinja/JS vẫn có chi phí bảo trì;
`tests/test_render_parity.py` so DOM cho cùng dữ liệu thật từ HTTP/API, gồm trả lời, ảnh,
cảm xúc, sửa/thu hồi, ghim, quyền thao tác và xác nhận đã nhận. `data-signature` chỉ là cache
phía trình duyệt để bỏ qua lần vẽ không đổi; không phải dữ liệu nghiệp vụ.

Server render sẵn lịch sử nên không có màn tải trống giả khi mở chat. Tải lịch sử cũ có
`aria-busy` và skeleton đặt ngoài luồng bố cục để không đẩy tin đang đọc. Lỗi HTTP/mạng gỡ
trạng thái bận và cho thử lại. Chỉ tắt poll sau sự kiện `ready`; mất socket thì tiếp tục
poll 2 giây. Banner offline không hứa tự gửi lại: nội dung lỗi được giữ trong trang, người
dùng chọn “Thử lại” với cùng mã thao tác. Focus trên bong bóng/nút được giữ khi cập nhật tin.

## Bản đồ module

| Module | Sở hữu | Không được biết tới |
|---|---|---|
| `app.py` | Route HTTP, phân tích request, CSRF, header bảo mật, render template, wiring extensions | Chi tiết xử lý ảnh, công thức biểu đồ, quy tắc nghiệp vụ chat |
| `db.py` | Toàn bộ SQL, pool connection, kiểm tra kiểu/độ dài, retry deadlock | Flask, session, request |
| `realtime.py` | Vòng đời socket: Origin, phiên, room, `_guard`, điều phối sự kiện | Chi tiết nghiệp vụ (gọi lại hàm dịch vụ) |
| `services/messaging.py` | Quy tắc một thao tác chat: quyền bạn bè/chặn, hạn mức, kiểm kiểu trường, dòng tin → JSON, `client_op_id` (gửi lại không nhân đôi), `delivered_at` | Flask, session, `request`, `g`, `app`, `realtime` |
| `services/events.py` | Đối tượng `SocketIO`, sổ `_clients`, mọi hàm `broadcast_*`, `close_conversation`, `disconnect_user` | CSDL, nghiệp vụ tin nhắn, HTTP |
| `services/media.py` | Xử lý ảnh thuần: magic bytes, tước EXIF/GPS, đo kích thước, lưu/xoá tệp | Flask, session, CSDL, hạn mức người dùng |
| `services/dashboard.py` | Biến DataFrame → số liệu + PNG base64 | HTTP, quyền admin, template, CSDL (nhận DataFrame từ `app.py`) |
| `ratelimit.py` | Sliding window theo khoá (trong RAM) | — |
| `image_dims.py` | Đọc kích thước từ header ảnh | — |

## Chiều phụ thuộc

```mermaid
flowchart TD
  app["app.py<br/>route HTTP + template"] --> realtime["realtime.py<br/>socket transport"]
  app --> msg["services/messaging.py<br/>nghiệp vụ chat"]
  app --> ev["services/events.py<br/>phát sự kiện"]
  app --> dash["services/dashboard.py"]
  app --> media["services/media.py"]
  app --> db["db.py<br/>repository"]
  realtime --> msg
  realtime --> ev
  realtime --> db
  msg --> ev
  msg --> media
  msg --> db
  media --> dims["image_dims.py"]
  app --> rl["ratelimit.py"]
  realtime --> rl
  msg --> rl
```

:::important Không có vòng import
`realtime.py` **không** `import app` — và `services/messaging.py` cũng không. Chiều phụ thuộc đi
một hướng `app → realtime → services`, nên `python app.py` nạp mỗi module đúng một lần. Một thao
tác chat chỉ có **một** chỗ cài quy tắc: cả route HTTP (`app.py`) lẫn sự kiện socket
(`realtime.py`) đều gọi hàm `_api_*` trong `services/messaging.py`, và hàm đó phát sự kiện qua
`services/events.py`. Đồ thị import đã được kiểm chứng bằng AST (`ast.walk` trên từng tệp):

```
app.py                -> db, ratelimit, realtime, services.{dashboard,events,media,messaging}
db.py                 -> (không có module nội bộ)
realtime.py           -> db, ratelimit, services.{events,messaging}
services/messaging.py -> db, ratelimit, services.{events,media}
services/events.py    -> (không có module nội bộ)
services/media.py     -> image_dims
services/dashboard.py -> (không có module nội bộ)
ratelimit.py          -> (không có module nội bộ)
image_dims.py         -> (không có module nội bộ)
```
:::

## Ranh giới nghiệp vụ hiện tại

| Miền | Nơi giữ logic | Trạng thái |
|---|---|---|
| Xác thực & người dùng | `app.py` (route) + `db.py` (SQL) | chưa tách module |
| Bạn bè & chặn | `app.py` (route) + `db.py` (máy trạng thái lời mời/chặn) | chưa tách module |
| Tin nhắn | **`services/messaging.py`** (`_api_*`, JSON, idempotency) + `db.py` (SQL) | ✅ đã tách |
| Realtime | `realtime.py` (transport) + **`services/events.py`** (phát sự kiện) | ✅ đã tách |
| Ảnh | **`services/media.py`** | ✅ đã tách (Phase 3) |
| Dashboard | **`services/dashboard.py`** | ✅ đã tách (Phase 3) |
| Cấu hình & hạ tầng dùng chung | `app.py` (hằng số chính sách), `db.py`/`realtime.py` (đọc env riêng) | chưa tách module (xem dưới) |

## Phương án đã cân nhắc

### Flask Blueprints — **KHÔNG chọn**

Bằng chứng: 27 endpoint khác nhau được gọi qua `url_for` trong `templates/` (ví dụ
`url_for('chat_page')`, `url_for('accept_friend_request')`) và 8 lần trong `app.py`. Blueprint
luôn gắn tiền tố tên vào endpoint (`<tên_blueprint>.<endpoint>`), và Flask **không cho** tên
blueprint rỗng. Vì yêu cầu là giữ nguyên endpoint/URL, dùng Blueprint sẽ buộc đổi ~35 điểm gọi
`url_for` cùng toàn bộ test dùng URL cứng — đổi lấy lợi ích không có (không tách deployment,
không tái dùng blueprint ở app khác). Ứng dụng một-tiến-trình không hưởng lợi gì.

### Application factory (`create_app()`) — **KHÔNG chọn (hiện tại)**

Bằng chứng: `app = Flask(...)` ở cấp module; `import app` xuất hiện ở 25+ file test
(`webapp.app`, `webapp.g`, monkeypatch `webapp.SEND_LIMIT`), `realtime.init_app(app)` gọi một
lần, và `app.jinja_env.globals` đăng ký ở cấp module. Chuyển sang factory là thay đổi cơ học
lớn trên toàn bộ test mà **không** giải quyết vấn đề coupling nào đang tồn tại (không có nhu cầu
nhiều cấu hình app trong cùng tiến trình).

### Repository modules (chia nhỏ `db.py`) — **HOÃN, có bằng chứng**

`db.py` (2 300+ dòng) là một repository phẳng: mọi hàm dùng chung pool + hàm kiểm tra đầu vào,
**không có vòng phụ thuộc nội bộ**. Chia theo miền (users/messages/media/stats) sẽ tạo 4–5 module
phải chia sẻ pool, `_retry_on_deadlock`, các `_check_*` — tức là tách file mà **tăng** số cạnh
phụ thuộc. Muốn tách đúng phải tách cả tầng hạ tầng (pool + validation) trước. Không làm trong
phase này.

### Module cấu hình dùng chung — **KHÔNG chọn (hiện tại)**

Bằng chứng: hằng số hạn mức đã nằm cạnh miền dùng chúng — `services/messaging.py` giữ hạn mức
gửi/sửa-ghim/tải ảnh, `app.py` giữ hạn mức đăng nhập/đăng ký/lời mời/tìm kiếm — và test hạ ngưỡng
bằng `monkeypatch` **đúng module đọc biến** (`tests/test_realtime.py` và
`tests/test_login_rate_limit.py` patch `services.messaging.SEND_LIMIT`, không còn `app.SEND_LIMIT`).
Gom hết vào `config.py` chỉ đổi chỗ ghi tên đó ở vài test, không gỡ được vòng import nào (hiện đã
không có). `db.py` và `realtime.py` đọc biến môi trường **của riêng chúng**, không trùng nhau.

## Tách miền tin nhắn & phát sự kiện — **đã xong**

Thiết kế chốt ở mục trên đã được thực hiện, đúng thứ tự bắt buộc (nền trước, để không sinh vòng
import):

1. `services/events.py` — dời `socketio`, sổ `_clients` và mọi `broadcast_*` ra khỏi `realtime.py`.
   Module này không nhập module nội bộ nào, nên `services/messaging.py` phát được sự kiện mà
   không phải nhập `realtime.py`.
2. `services/messaging.py` — dời `_api_*`, bộ chuyển JSON (`_message_json`/`_reply_json`/
   `_attachment_json`), `ApiResult` + các hàm kết quả, `_friend_or_none`, `_text_field`,
   `_optional_int_field` ra khỏi `app.py`.

Kết quả đo được cho cả đợt tách module (`wc -l`, so với bản trước khi tách): `app.py`
2 144 → 1 396 dòng, `realtime.py` 489 → 338; thêm `services/messaging.py` 495 dòng và
`services/events.py` 214 dòng (cùng `services/media.py`, `services/dashboard.py` của lần tách
trước, cũng nằm trong đợt này).

Ở lại `app.py` đúng phần HTTP: `_as_response` (đổi `ApiResult` → phản hồi), `_json_object`,
`_int_param`, `_require_friend`, `_reaction_chips`. `realtime.py` chỉ còn transport.

Hai hệ quả cần nhớ khi sửa tiếp:

- Hằng số hạn mức của miền chat (`SEND_LIMIT`, `WRITE_LIMIT`, `UPLOAD_LIMIT`, …) nằm ở
  `services.messaging`; test muốn hạ ngưỡng phải `monkeypatch` **module đó**, không phải `app`
  (`tests/test_realtime.py`, `tests/test_login_rate_limit.py` đã đổi theo).
- Đường HTTP và đường socket gọi **cùng** hàm `_api_*`, nên quyền/hạn mức/thông báo lỗi chỉ tồn
  tại một chỗ — sửa một bên là sửa cả hai.

## Việc còn lại (chưa làm, có bằng chứng)

- Xác thực/người dùng và bạn bè/chặn vẫn nằm ở `app.py` (route) + `db.py` (máy trạng thái +
  SQL) — lý do chưa tách ở mục "Phương án đã cân nhắc".
- `db.py` vẫn là repository phẳng 2 300+ dòng (chia theo miền đã **hoãn**, cùng mục trên).
