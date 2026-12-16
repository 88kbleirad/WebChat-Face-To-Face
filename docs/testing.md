# Kiểm thử

```bash
pip install -r requirements-dev.txt   # gồm -r requirements.txt, cộng pytest + playwright
playwright install chromium firefox webkit   # ba engine cho các test trình duyệt (bố cục, WebSocket, ảnh)
export DB_NAME=webchat_db_test        # Windows: set DB_NAME=webchat_db_test
pytest -q
```

Test tự dựng cơ sở dữ liệu test từ `schema.sql`, `TRUNCATE` giữa các test, và **từ chối chạy** khi
`DB_NAME=webchat_db`. Máy chưa có Playwright/Chromium (hay Firefox/WebKit) thì các test trình duyệt tự bỏ qua (skip);
CI trong `.github/workflows/tests.yml` cài cả MySQL 8.4, Chromium, Firefox và WebKit nên chúng chạy thật ở đó.

## File test canh gì

| File | Canh gì |
|---|---|
| `test_acceptance_walk_mobile.py` | Đi hết bốn mục acceptance trên khung nhìn điện thoại thật 412×915 (Chromium, `is_mobile` + `has_touch`, dpr=1): B gửi lời mời → A bấm **Chấp nhận** trên `/notifications` (hai phía đều thấy hệ quả, `/friends` có tên, người gửi được báo) → nhận tin của người kia **không kèm request poll nào** và nhanh hơn nhịp poll 2 s → trả lời bằng chữ rồi gửi ảnh 320×240 (giữ tỉ lệ, ≤ 400×300, không tràn 412 px) → thả cảm xúc, ghim tin, đổi theme (B thấy cảm xúc + ghim realtime); cảnh báo đỏ: bỏ `stopPolling()` ở nhánh `ready`, bỏ phát `message:new`, hay `set_pinned` không ghi gì đều làm test đỏ |
| `test_app_config.py` | Cấu hình bảo mật: khoá phiên, chế độ debug, cookie, giới hạn thân request |
| `test_backup_restore.py` | Backup/restore thật: strict attachment, kiểm mọi hàng, size mismatch, SHA-256 phát hiện đổi bytes cùng kích thước, ảnh legacy cảnh báo fallback, quyền backup và chốt production |
| `test_chat_features.py` | Chat: đã đọc/chưa đọc, hộp thư, đang nhập, trả lời, sửa |
| `test_chat_mobile_layout.py` | Bố cục màn hẹp bằng trình duyệt thật (tràn ngang, nút “Gửi”, bề rộng chip, **tap target** nút trong bong bóng tin ≥ 24 px); thanh soạn tin ở 320/375 px chạy trên **từng engine** (Chromium + Firefox — Firefox là engine lộ lỗi `<textarea>` không co được) |
| `test_chat_viewport_fit.py` | Ô nhập chat phải nằm trong khung nhìn ở 320×568 và 375×667 (`.composer` sticky đáy), danh sách tin vẫn cuộn độc lập; thanh trên không tràn ngang ở 768×1024 và 1024×768 khi tên người dùng dài đúng `db.MAX_NAME_LEN` = 120 ký tự; chạy trên cả 3 engine (Chromium + Firefox + WebKit), thiếu engine thì skip |
| `test_concurrency.py` | 10 thread gửi tin nhắn: không mất dữ liệu, không rò connection |
| `test_connection_errors.py` | Lỗi kết nối: `DatabaseConnectionError` tiếng Việt, không lộ mật khẩu; mặc định khi thiếu `DB_*` (tài khoản ít quyền `webchat_app`, không phải `root`) + cảnh báo nêu tên từng biến thiếu |
| `test_dashboard_admin.py` | Dashboard chỉ theo `ADMIN_EMAILS` và không lộ nội dung tin nhắn |
| `test_dashboard_chart_scroll.py` | Dashboard ở 320/375/768 px trên 3 engine: biểu đồ giữ ≥ 480 px và cuộn trong `.chart-scroll`, trang `scrollWidth − clientWidth = 0`; mọi khung cuộn (2 biểu đồ + ≥3 bảng) có `tabindex="0"`, `role="region"`, `aria-label`; ArrowRight thật sự cuộn khung khi nội dung rộng hơn khung |
| `test_dashboard_identity.py` | Hai tài khoản **trùng họ tên** vẫn là hai dòng/hai cột riêng trên dashboard: nhãn thêm `#id` chỉ khi tên trùng (`db.fetch_messages_between` → `sender_label`, `services.dashboard.sender_counts`), tên không trùng giữ nguyên nhãn, trang `/dashboard` có đúng hai dòng cho hai người |
| `test_db_pool.py` | Pool kết nối: tái sử dụng, giới hạn kích thước, hợp đồng lỗi |
| `test_friend_requests.py` | Bạn bè: gửi/chấp nhận/từ chối lời mời, danh sách, gợi ý |
| `test_image_dims.py` | Bộ đọc kích thước từ header (PNG/JPEG/GIF/WEBP, `VP8X`/`VP8 `/`VP8L`, WebP động): từ chối header hỏng; EXIF `Orientation` 5..8 ⇒ đổi chỗ rộng/cao (khớp `PIL.ImageOps.exif_transpose`); `image_dims` chạy được khi chặn Pillow; `requirements.txt` không có Pillow |
| `test_image_display.py` | Hiển thị kiểu Discord: `fit_within` (biên 1×5000/5000×1, không phóng to), kích thước lưu sau đổi chỗ theo EXIF, ảnh động giữ khung, trần 40 MP ⇒ 400 (header ~70 byte), JSON `url`/`display_*` khớp macro, ảnh cũ NULL không có width/height, migration 005, script backfill (idempotent, `--dry-run`) |
| `test_image_digest_migration.py` | Migration 006 từ schema 004+005: chạy lại giữ dòng cũ/NULL/digest đã có, metadata cột trùng schema mới |
| `test_image_digest_backfill.py` | SHA-256 backfill: dry-run, idempotent, không ghi đè, thiếu tệp/sai size/traversal/symlink escape |
| `test_image_error_layout.py` | Ảnh bị xoá tệp trên Chromium/Firefox/WebKit: 320/375/768/1280 px, cả hai phía bong bóng, 7 dạng ảnh kể cả dimensions NULL; bbox giữ tỉ lệ, nội dung không tràn/chồng ngày giờ, resize và retry bằng pointer thật |
| `test_image_metadata.py` | Tước metadata khi lưu ảnh: JPEG EXIF/GPS + IPTC + COM (chỉ giữ `Orientation` 2..8, cả đầu to), PNG `eXIf`/`tEXt`, WEBP chunk `EXIF` + cờ `VP8X`, tệp hỏng giữ nguyên byte, `/media` trả bản đã tước |
| `test_image_quota.py` | Hạn mức TỔNG dung lượng ảnh mỗi người (`IMAGE_QUOTA_MB`): vượt trần bị 413 và không ghi tệp, hạn mức theo từng người, thu hồi tin trả lại dung lượng |
| `test_images.py` | Ảnh (server): magic bytes, đổi đuôi html/svg/php, quá trần, người lạ/bị chặn, CSRF, header `/media`, traversal, lỗi DB, sửa/trả lời/tìm kiếm/inbox, migration 004 |
| `test_images_browser.py` | Ảnh (Chromium 2 context): nhận tức thì qua WebSocket (0 poll), 375 px, thu hồi xoá file; bbox ảnh khớp kích thước hiển thị ở 1280/768/375 px (bong bóng mình + người kia), lightbox (Esc/nền/nút, focus trả về, Tab không thoát), ảnh lỗi giữ đúng chỗ + “Thử lại”, không giật bố cục khi tin mới/“Tải tin cũ hơn” |
| `test_input_hardening.py` | Đầu vào sai kiểu ở mọi bề mặt (query, `reply_to`, đăng ký, hồ sơ, mật khẩu, thân tin, CSRF) với `[1, 2]`, `true`, `1.5`, `1e999`, NUL, chuỗi quá dài: `400`, không ghi dòng nào |
| `test_login_rate_limit.py` | Giới hạn tần suất đăng nhập/đăng ký/gửi tin/tìm kiếm |
| `test_login_redirect.py` | Chặn open redirect ở `/login` (`next` chỉ là đường dẫn nội bộ) |
| `test_log_privacy.py` | Log vận hành không chứa dữ liệu riêng tư: vòng đời bình thường (gửi/sửa/thu hồi/tìm kiếm/gửi ảnh + 403/413) **không sinh bản ghi `webchat*` nào** ở mức `DEBUG`; lỗi kết nối MySQL có chi tiết hạ tầng nhưng **không** có mật khẩu; đăng nhập sai 8 lần rồi bị khoá `429` không ghi email/mật khẩu; đường socket và `/media/<id>` cũng không ghi nội dung/tên tệp |
| `test_message_idempotency.py` | `client_op_id`: gửi lại cùng mã — kể cả khi phản hồi HTTP mất, hoặc hai lần gửi chạy song song — chỉ tạo **một** dòng; hai tin cố ý giống nhau (khác mã) vẫn là hai tin; cùng mã khác nội dung/người nhận/ảnh ⇒ `409` và không ghi thêm, mã sai định dạng ⇒ `400`, thiếu mã = hành vi cũ, mã chỉ tính trong phạm vi người gửi; HTTP và WebSocket đi chung một hàm dịch vụ; ảnh gửi lại không để lại tệp mồ côi; `delivered` chỉ ghi khi **người nhận** ack (người gửi không tự ack) và chỉ ghi một lần; migration 007 idempotent và quay lui được |
| `test_message_retry_browser.py` | Phần JS trong `templates/chat.html` trên Chromium thật (2 context): phản hồi hỏng/mất **sau khi** server đã ghi — có socket thì tin hiện đúng một lần và không báo lỗi sai, không socket thì giữ nội dung + nút “Thử lại” gửi lại **đúng mã thao tác** nên vẫn một tin; request không tới được server ⇒ “Thử lại” tạo đúng một tin; hai lần gửi cố ý cùng nội dung ⇒ hai bong bóng |
| `test_messages.py` | Tầng tin nhắn: gửi, đọc theo cặp, phân trang theo id, kiểm tra dữ liệu |
| `test_migration.py` | Migration 003 chạy hai lần: idempotent, dữ liệu cũ còn nguyên, từng cột/kiểu/thứ tự trùng `schema.sql`; migration 004 (bảng `message_attachments`) kiểm idempotent cạnh đó, trong `test_images.py::test_migration_004_is_idempotent`; migration 005 (cột `width`/`height`) trong `test_image_display.py`; migration 007/008 chạy cùng để "DB cũ + migrations" trùng `schema.sql`, và 008 **quay lui** (`DROP INDEX`) không mất dữ liệu rồi chạy lại được |
| `test_narrow_dashboard_table.py` | `/dashboard` không tràn ngang ở 320/360/375/390 px trên 3 engine (Chromium + Firefox + WebKit), trình duyệt thật: bảng 5 cột (min-content 418,7 px) phải cuộn ngang trong `.table-scroll` chứ không đẩy `body` (lỗi 164/148/149 px ở 320 px); test đòi có bảng + dòng dữ liệu nên không pass rỗng |
| `test_narrow_grid4.py` | `.grid-4` có thẻ dữ liệu trên `/`, `/friends`, `/blocked`: không tràn ngang ở 260/270/274/280/289/290/304/305/306/320/360/375/390 px trên Chromium, Firefox, WebKit; kiểm cả hai phía ngưỡng tràn cũ (305 px Chromium, 290 px Firefox/WebKit); chờ đăng nhập hoàn tất, thiếu engine thì skip |
| `test_narrow_home_grid.py` | Trang chủ không tràn ngang ở 320/360/375/390 px trên 3 engine (Chromium + Firefox + WebKit), trình duyệt thật: cột gợi ý `.grid-3` phải dùng `min(280px, 100%)` để không rộng hơn khung (lỗi 25/10/10 px ở 320 px); test đòi trang có ≥ 1 thẻ gợi ý nên không thể pass rỗng |
| `test_narrow_layout.py` | Bố cục màn hẹp 320/360/375/390 px trên **từng engine** (Chromium + Firefox + WebKit), trình duyệt thật: `/search` không tràn ngang (rule 120 px của ô tìm kiếm phải còn hiệu lực; ô nhập co được — `min-width: 0`), hàng nút trong bong bóng tin (Trả lời/Cảm xúc/Ghim/Sửa/Thu hồi) nằm trọn trong bong bóng và `#messages` không phải cuộn ngang |
| `test_new_features.py` | Chặn người dùng, tìm người dùng, ghim tin (IDOR ghim, trần 5 tin với 12 luồng, race chặn ↔ lời mời, XSS trong tên/nội dung) |
| `test_perf_index.py` | Index ở mức 10 000 tin: truy vấn theo ngày/cặp phải dùng index, không filesort; panel tin ghim (nhánh UNION của `fetch_poll_batch`) phải đọc `idx_messages_pinned` (range, ≤ 5 dòng) chứ không quét cả hội thoại |
| `test_poll_queries.py` | Tối ưu truy vấn: ngữ cảnh hội thoại 1 câu, mỗi lần poll ≤ 3 câu |
| `test_reactions.py` | Cảm xúc: một emoji/người/tin, tin đã thu hồi, hội thoại khác, emoji ngoài danh sách |
| `test_realtime.py` | WebSocket phía server (`SocketIOTestClient`): Origin/phiên/room, mọi broadcast, payload sai kiểu, polling dự phòng, logout/đổi mật khẩu ngắt socket, badge |
| `test_realtime_browser.py` | WebSocket trong Chromium thật: transport `websocket` + 0 poll, fallback khi thiếu client, badge tức thời |
| `test_reply_to.py` | Hợp đồng `reply_to` của API gửi tin: chỉ nhận số nguyên thật |
| `test_resources.py` | Tài nguyên: không rò connection, trả connection về pool khi có exception |
| `test_safety.py` | Bộ test từ chối chạy trên database thật `webchat_db` |
| `test_schema.py` | `schema.sql`: idempotent, bảng, cột, kiểu, index, khoá ngoại, charset utf8mb4 |
| `test_security.py` | SQL injection qua mọi tham số không làm hỏng dữ liệu |
| `test_small_image_no_zoom.py` | Ảnh tí hon không giả làm mục bấm được (3 engine, trình duyệt thật): 1×1, 10×10, 23×23 ⇒ không `role=button`/`tabindex`/`cursor: zoom-in`, bấm + Enter không mở lightbox; 24×24 và 300×200 vẫn mở + Esc đóng; hộp ảnh giữ đúng `display_*` (không phóng to) |
| `test_small_screen_targets.py` | Hai lỗi khó dùng của audit responsive 2026-12-02, trình duyệt thật trên 3 engine: `/search` có đủ 12 kết quả (trang cao, có thanh cuộn dọc) không tràn ngang ở 320 px (`.search-panel { min-width: 0 }`, trước sửa tràn 4 px trên Chromium); link trong câu ở `/login`, `/signup` cao ≥ 24 px (trước sửa 15–17 px) |
| `test_stats.py` | Số liệu thống kê dashboard: tổng quan, lọc theo ngày, kích thước bảng |
| `test_theme_contrast.py` | Tương phản màu ở **cả 6 theme** (Chromium thật, computed style): mọi cặp chữ/nền đạt 4,5:1 (chữ lớn ≥ 24 px / ≥ 18,66 px + bold: 3:1) theo công thức WCAG sRGB→linear; canh `.btn.danger`, `#unread-badge`, `.btn.ghost`, `.msg-me .meta`, `.reply-quote`, `.hint`/`.k`, huy hiệu, `.tag.match`; đo trên `/`, `/friends`, `/chat/<peer>`, `/dashboard`, `/login` nên không pass rỗng |
| `test_transport_parity.py` | Ma trận quyền giữa hai transport: người chưa kết bạn bị từ chối **cả 9 sự kiện ghi của socket** *và* mọi route `/api/*` (403), không ghi dòng nào/không để lại tệp; huỷ kết bạn giữa chừng phát `conversation:closed` cho hai socket đang mở, đá khỏi room và thu hồi quyền trên cả hai transport; ảnh mất quyền xem khi hết bạn bè (dữ liệu vẫn còn); người thứ ba (bạn của người nhận) không ghi được mốc "đã nhận" cho hội thoại khác |
| `test_test_db_script.py` | `test_db.py` (script kiểm thử thủ công) chạy đúng trên database test |
| `test_users.py` | Tầng người dùng: tạo tài khoản, chuẩn hoá email, lưu hồ sơ |
| `test_vulnerabilities.py` | Các lỗ hổng đã bịt: dashboard theo email, open redirect, `session_version`, header/CSP + nonce, 413, IDOR sửa/thu hồi tin, race lời mời 25 vòng, hash giả chống lộ email qua thời gian |
| `test_webapp.py` | Đầu-cuối qua Flask test_client: đăng ký → onboarding → lời mời → chat (trả lời, sửa, thu hồi, tìm kiếm, phân trang) → huy hiệu hộp thư → huỷ kết bạn → đổi mật khẩu; thân JSON không phải object ⇒ `400` (không `500`) ở gửi, sửa và cảm xúc |

`test_db.py` (gốc repo) là script smoke chạy tay, không phải một phần của `pytest -q`.

**Chưa có test nào canh khác biệt của Chrome 75** (máy thật trong lab là Android-x86 9.0-r2 +
Chrome/75): bộ test trình duyệt chạy trên Chromium/Firefox/WebKit hiện đại, nơi `min()` trong CSS,
`gap` cho flex, `inset`, `:focus-visible` và `overflow-wrap: anywhere` đều đã có. Đo trên Chrome 75
(2026-12-03) cho thấy `min()` (`grid-template-columns`, `max-width` của bong bóng tin), `gap` của
`display: flex`, `inset` của `.lightbox` và `:focus-visible` đều **bị bỏ qua** (flex `gap` có dấu
hiệu đo được: hai nút dính nhau), nên đây là khoảng trống đã biết của bộ test.

Upload SHA-256 được đối chiếu với lệnh `sha256sum` của tệp thực tế trong
`test_image_display.py::test_upload_persists_sha256_of_stored_file`.
Chạy kiểm tra digest và backup/restore (cần `mysql`, `mysqldump`, `sha256sum`; hoặc đặt
`MYSQL_DOCKER=<container>` để chạy hai client MySQL trong container):

```bash
DB_NAME=webchat_db_test pytest tests/test_backup_restore.py tests/test_image_digest_migration.py tests/test_image_digest_backfill.py tests/test_image_display.py -q
bash -n scripts/backup.sh && bash -n scripts/restore.sh
```

## Frontend: parity, bàn phím và ảnh chụp

```bash
pytest -q tests/test_render_parity.py tests/test_ui_accessibility.py tests/test_ui_screenshots.py
UI_SCREENSHOT_DIR=docs/screenshots/after pytest -q tests/test_ui_screenshots.py
```

Dùng cùng cấu hình database test và Chromium như các test trình duyệt khác. Bộ ảnh dựng dữ
liệu cách ly bằng fixture, không cần đăng nhập demo hay truy cập database thật. Mặc định ảnh
được ghi vào thư mục tạm của pytest; biến `UI_SCREENSHOT_DIR` cho phép giữ lại để review.
Ảnh lịch sử trước thay đổi nằm ở [screenshots/before](screenshots/before/), ảnh giao diện mới
ở [screenshots/after](screenshots/after/). Baseline và bộ ảnh mới dùng cảnh dữ liệu khác nhau:
đây là bằng chứng review giao diện, không phải phép so sánh pixel tự động. Các assertion kiểm
DOM, hình học, bàn phím, trạng thái và lỗi JavaScript độc lập với ảnh PNG.

`test_render_parity.py` so HTML server và DOM từ API cho cả hai người dùng, gồm reply tới tin
thu hồi/ảnh, ảnh cũ thiếu kích thước, ghim/sửa, cảm xúc chung/riêng và trạng thái đã nhận.
`test_ui_accessibility.py` kiểm 320/390/1440 px, điều hướng khi chưa đăng nhập, thứ bậc heading,
focus, lựa chọn theme, reduced motion, offline và tải lịch sử lỗi HTTP/mạng rồi thử lại.
`test_ui_screenshots.py` chụp desktop/mobile cho login/signup/onboarding, các trang thành viên,
dashboard và các trạng thái reply/reaction/lightbox/ảnh lỗi/offline/loading. Theme đổi bằng
nút thật; offline và lỗi ảnh dùng điều kiện mạng thật của Playwright.

Số đo trong `screenshots/after/*-metrics.json` lấy trực tiếp từ trình duyệt. Header mobile
390×844 px cao 57 px, so với baseline đã ghi 188 px; không tràn ngang ở cảnh chụp desktop/mobile.
50 bong bóng không thêm điểm Tab từ hàng nút thao tác; có vùng `aria-live` cho tin đến.
Sáu theme được kiểm bằng `test_theme_contrast.py`; realtime, gửi lại không nhân đôi, ảnh,
cuộn lịch sử và bố cục ba engine tiếp tục được canh bởi các test trình duyệt hiện có.

## Đo hiệu năng tầng CSDL

Hai script chỉ dùng khi **đo**, không nằm trong bộ test (không tự chạy trong CI):

```bash
python scripts/seed_dataset.py --db webchat_db_perf --scale medium   # bộ dữ liệu cách ly, tái lập được
python scripts/measure_db.py --db webchat_db_perf --repeat 5 --memory   # độ trễ + EXPLAIN ANALYZE
```

`seed_dataset.py` **từ chối** ghi vào `webchat_db` thật. Số đo và kết luận (index nào thêm, đề xuất
nào đã đo mà không lợi) ở [database.md](database.md) §Hiệu năng.

Không chạy hai pytest process cùng lúc vì dùng chung DB test.