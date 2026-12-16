# Tính năng — bảng chi tiết

Bản đầy đủ của bảng ở [README](../README.md) (mục “Tính năng” ở README chỉ giữ một dòng mỗi nhóm).
Sửa lệch so
với code: “Ghim tin” dùng WebSocket (poll là dự phòng), “Ảnh” có từ bản upload ảnh.

| Nhóm | Nội dung |
|---|---|
| Tài khoản | Đăng ký, đăng nhập, đăng xuất, đổi mật khẩu; mật khẩu băm bằng `werkzeug.security`, cookie phiên `HttpOnly` + `SameSite=Lax`, token CSRF cho mọi POST/PATCH/DELETE |
| Hồ sơ | Onboarding (họ tên, ngôn ngữ bản ngữ/đang học, vị trí, giới thiệu, URL ảnh đại diện), sửa lại ở `/profile` |
| Bạn bè | Gợi ý người học mới (khớp ngôn ngữ trước, lời mời đang chờ trước), gửi / đồng ý / từ chối lời mời, danh sách bạn kèm số tin chưa đọc, huỷ kết bạn |
| Tìm bạn | `/search?q=&page=` tìm theo **họ tên hoặc nơi ở** (không tìm theo email), 12 kết quả/trang, ẩn người chưa onboarding và người bị chặn hai chiều; thẻ dùng chung macro `suggest_card` với gợi ý ở trang chủ |
| Chặn | `/blocked` + nút “Chặn” (có hộp xác nhận) trên thẻ bạn và trang chat: bảng `user_blocks`, huỷ kết bạn, ẩn hai chiều khỏi gợi ý/tìm kiếm, hộp thư của **người chặn** bỏ qua người bị chặn; lời mời bị từ chối với cùng một thông báo để không lộ ai chặn ai; tin nhắn cũ vẫn giữ |
| Ghim tin | `messages.pinned_at`, tối đa 5 tin/hội thoại, cả hai bên ghim được; thanh “Đã ghim” cập nhật qua WebSocket (poll 2 giây chỉ là dự phòng), bấm một mục thì cuộn tới tin; thu hồi tin thì bỏ ghim |
| Realtime | Tin nhắn, sửa/thu hồi, cảm xúc, ghim, “đang nhập”, “đã xem”, “đang hoạt động”, “đã nhận” tới ngay qua **WebSocket** (Flask-SocketIO, chế độ `threading`); mất kết nối thì tự quay lại vòng poll 2 giây, mọi API `/api/*` vẫn nguyên vẹn làm đường dự phòng |
| Hộp thư | `/inbox` — mỗi cuộc trò chuyện một dòng: tin cuối, thời gian, số tin chưa đọc, chấm “đang hoạt động”; huy hiệu trên thanh điều hướng cập nhật **ngay** qua socket (nhịp poll 10 giây giữ làm lưới an toàn) |
| Chat | Trò chuyện một-một lưu trong `messages`: trả lời kèm trích dẫn, sửa, thu hồi (xoá mềm, xoá nội dung), tải tin cũ hơn, tìm trong cuộc trò chuyện, mốc “Đã xem”, báo “đang nhập...”, nhịp tim báo “đang hoạt động”; gửi tin an toàn khi thử lại — mỗi lần gửi mang mã thao tác `client_op_id`, bong bóng chờ server xác nhận mờ đi, lỗi thì hiện nút “Thử lại” (gửi lại **đúng** mã nên không nhân đôi tin); “· Đã nhận” chỉ hiện khi người nhận đã ack qua socket (cột `messages.delivered_at`) |
| Ảnh | Gửi ảnh trong chat 1-1: chỉ png/jpeg/gif/webp kiểm bằng **nội dung**, tối đa 5 MiB và 30 ảnh/5 phút; ảnh chỉ hai người trong hội thoại tải được qua `/media/<id>`; thu hồi tin thì xoá file |
| Cảm xúc | Reaction emoji trên từng tin nhắn (`message_reactions`): mỗi người **một** cảm xúc cho mỗi tin (thả emoji khác là đổi, bấm lại chính nó là bỏ), chip hiện emoji + số người, thu hồi tin thì cảm xúc biến mất, và cảm xúc **không** tính vào số tin chưa đọc |
| Giao diện | 6 bộ màu lưu trong `localStorage`, áp dụng trước lần vẽ đầu tiên; chưa chọn thì dùng light khi hệ điều hành sáng, coffee khi tối. Thanh tab đáy ở màn ≤760 px, ô soạn tin luôn chừa chỗ phía trên thanh tab. Token khoảng cách/bán kính và năm cỡ chữ 12/14/15/18/20 px; hỗ trợ giảm chuyển động theo hệ điều hành. Cả sáu theme được kiểm tương phản WCAG 4,5:1 bằng `tests/test_theme_contrast.py` |
| Bàn phím và trạng thái | Tab đi qua từng bong bóng; Enter/Space mở thao tác/ảnh, ←/→ và Home/End chuyển giữa các nút, Escape về bong bóng. Tin mới có thông báo cho trình đọc màn hình; tải tin cũ có trạng thái bận và thử lại khi lỗi. Banner báo mất mạng; tin gửi lỗi được giữ trong trang để chọn “Thử lại” khi mạng trở lại |
| Dashboard | **Chỉ email trong `ADMIN_EMAILS`** (không dựa vào `users.role`): thẻ số liệu, số tin theo ngày, người gửi nhiều tin nhất, kích thước bảng lấy từ `information_schema` (matplotlib vẽ ở server → PNG base64), khoảng lọc tối đa **366 ngày**; biểu đồ giữ bề rộng tối thiểu **480 px** và bảng/biểu đồ cuộn ngang trong **khung riêng** (`overflow-x: auto`, `tabindex="0"` + `role="region"` + `aria-label` để cuộn bằng bàn phím) — trang không tràn ở 320 px. Không hiện nội dung tin: chỉ “[nội dung riêng tư · N ký tự]” (độ dài lấy bằng `CHAR_LENGTH`, `body` không được `SELECT`) |
| Bảo mật | `next`/Referer chỉ nhận đường dẫn nội bộ (chặn `//`, `\`, `%5c`, `%2f%2f`, NUL, ký tự điều khiển); đăng nhập sai 8 lần/5 phút theo (IP, email) và 40 lần/5 phút theo IP → `429` + `Retry-After`; giới hạn cho signup/gửi tin/sửa-thu hồi-ghim-chặn/lời mời/đổi mật khẩu/tìm kiếm; `users.session_version` đăng xuất mọi phiên khác khi đổi mật khẩu; header bảo mật + CSP nonce; thân request tối đa 256 KB |

Chi tiết kỹ thuật: [endpoints.md](endpoints.md) · [realtime.md](realtime.md) ·
[database.md](database.md) · [images.md](images.md) · [security.md](security.md) ·
[testing.md](testing.md).