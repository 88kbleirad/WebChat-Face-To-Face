# Bảo mật, quyền riêng tư và cấu hình production

Tài liệu này là **nguồn duy nhất** cho: mô hình tin cậy, ma trận kiểm soát bảo mật (hành vi mong
đợi → cài đặt ở đâu → bằng chứng kiểm thử → khoảng trống), vòng đời phiên, chính sách log và dữ
liệu cá nhân, và checklist cấu hình production.

Đọc kèm: [endpoints.md](endpoints.md) (mã trạng thái), [realtime.md](realtime.md) (Origin, sự
kiện socket), [images.md](images.md) (ảnh/tệp), [database.md](database.md) (bảng/cột),
[database-admin.md](database-admin.md) (tài khoản MySQL ít quyền, sao lưu).

## Mô hình tin cậy

| Bề mặt | Giả định | Hệ quả |
|---|---|---|
| Trình duyệt (HTTP + Socket.IO) | **Không tin cậy.** Thân JSON/multipart, header `Origin`, tên tệp, `client_op_id`, mọi id trong payload socket đều có thể bị sửa | Quyền + kiểm tra kiểu làm **ở server**; không nhánh nào tin dữ liệu client để cấp quyền |
| Tiến trình app (Flask + Flask-SocketIO, chế độ `threading`) | **Tin cậy**, chạy **một tiến trình**; RAM dùng chung giữa các luồng | Bộ đếm rate limit, room/sổ socket, khoá phiên ngẫu nhiên đều nằm trong RAM — nhiều worker thì mỗi worker một bản (xem "Hạn chế đã biết") |
| MySQL | **Tin cậy**, nhưng app kết nối bằng tài khoản **ít quyền** (`webchat_app`), không dùng `root` | SQL tham số hoá toàn bộ; chi tiết lỗi kết nối chỉ vào log server, không vào phản hồi |
| `UPLOAD_DIR` (đĩa) | **Tin cậy**; chỉ tiến trình app ghi/đọc; tên tệp do server sinh | `/media/<id>` là đường duy nhất đưa tệp ra ngoài: kiểm phiên, kiểm hai người trong hội thoại, kiểm **còn là bạn bè**, chặn traversal |
| Reverse proxy | **Chỉ tin cậy khi đã bật `ProxyFix`**; chưa bật thì `request.remote_addr` là IP proxy | Giới hạn theo IP sai nếu chưa bật — xem "Sau reverse proxy" |
| Người vận hành / log | Tin cậy, nhưng log có thể được gửi sang hệ thống khác | Log **không** chứa nội dung tin nhắn, byte tệp, hay mật khẩu (xem "Log vận hành") |
| Client tĩnh (`static/*.js`) | Không tin cậy về mặt bảo mật (người dùng đọc/sửa được) | Mọi phép kiểm ở JS chỉ để **hiển thị**; quyết định vẫn ở server |

## Vòng đời phiên và uỷ quyền

### Đăng nhập

- Mật khẩu: `werkzeug.security.generate_password_hash` / `check_password_hash` (mặc định của
  thư viện hiện tại là **scrypt**), hash nằm trong `users.password_hash`.
- Email không tồn tại vẫn băm một hash giả (`_DUMMY_HASH`) để thời gian phản hồi không lộ email
  nào có thật; đăng nhập sai ghi vào bộ đếm hạn mức.
- Phiên: cookie Flask ký bằng `FLASK_SECRET_KEY`, `HttpOnly` + `SameSite=Lax` (đặt tường minh
  trong `app.py`), `Secure` khi `SESSION_COOKIE_SECURE=1`; đăng nhập thành công thì
  `session.clear()` trước khi ghi `user_id`/`sv` (chống cố định phiên).
- CSRF: token trong phiên, đối chiếu bằng `secrets.compare_digest` (dạng byte, chịu được chuỗi
  ngoài ASCII). Mọi POST/PATCH/DELETE **HTTP** cần token: form (`csrf_token`) hoặc header
  (`X-CSRF-Token`) — không đọc thân multipart trước khi kiểm.

### Thu hồi phiên (`users.session_version`)

| Việc | HTTP | Socket |
|---|---|---|
| Đổi mật khẩu | `update_password` tăng `session_version`; phiên đang đổi cập nhật `session["sv"]` mới, mọi phiên khác bị đăng xuất ở request kế tiếp | Ngay sau khi đổi: mọi socket của người đó bị xoá khỏi sổ (`events.disconnect_user`) |
| Đăng xuất | `session.clear()` + cookie hết hiệu lực | Xoá khỏi sổ + đóng transport |
| Cookie cũ còn `sv` cũ | `_load_current_user` so `session["sv"]` với DB → coi như chưa đăng nhập | `_current_user` lặp lại đúng phép so đó khi kết nối; sự kiện sau đó bị trả `error` "cần đăng nhập" |

Sổ socket là **phần có thẩm quyền**: sau khi bị xoá khỏi sổ, socket cũ không nhận sự kiện nào và
mọi thao tác ghi đều bị từ chối, kể cả khi transport chưa kịp đóng.

### Uỷ quyền giữa hai transport

Cả hai đường đi gọi **cùng** hàm dịch vụ trong `services/messaging.py`:

```mermaid
flowchart LR
  http["app.py<br/>route /api/*"] --> svc["services/messaging._api_*"]
  sock["realtime.py<br/>sự kiện socket"] --> svc
  svc --> authz["_friend_or_none<br/>(bạn bè và không bị chặn)"]
  svc --> limit["_limit_result<br/>(hạn mức theo người)"]
  svc --> json["_message_json<br/>(trường trả về)"]
```

Hệ quả bắt buộc, đã có test canh (`tests/test_transport_parity.py`):

- **chưa kết bạn** → HTTP `403`, socket `error`, **không** ghi dòng nào;
- **huỷ kết bạn giữa chừng** → quyền thu hồi ngay trên cả hai transport, hai socket mở nhận
  `conversation:closed` và bị đá khỏi room (giống đường "chặn");
- **ảnh** mất quyền xem khi hết bạn bè (dữ liệu cũ vẫn còn — huỷ kết bạn không xoá lịch sử);
- **"đã nhận"**: chỉ **người nhận** ack được, chỉ ghi một lần; người gửi không tự ack được, người
  thứ ba (dù là bạn của người nhận) cũng không ghi được mốc cho hội thoại mình không thuộc.

Khác biệt **có chủ ý** giữa hai transport: HTTP có CSRF (dựa trên cookie phiên), socket không có
CSRF nhưng bị chặn bằng **allowlist `Origin`** + kiểm phiên khi kết nối. Vì vậy đổi sang chạy sau
tên miền mà không đặt `SOCKETIO_ALLOWED_ORIGINS` sẽ làm mọi socket bị từ chối (fail closed).

## Ma trận kiểm soát bảo mật

Bằng chứng = file test trong `tests/` (chạy `DB_NAME=webchat_db_test pytest -q`).

### Xác thực và vòng đời phiên

| Kiểm soát | Hành vi mong đợi | Cài đặt ở đâu | Bằng chứng | Khoảng trống |
|---|---|---|---|---|
| Băm mật khẩu | Không lưu/log mật khẩu thô; chỉ `password_hash` | `app.py` (`generate_password_hash`), `db.py` | `test_security.py::test_your_own_secrets_are_never_written_to_logs_or_tables`, `test_log_privacy.py` | — |
| Chống dò email | Email sai vẫn băm hash giả; thời gian không lộ email có thật | `app.py` `_DUMMY_HASH` | `test_vulnerabilities.py::test_unknown_email_still_hashes`, `::test_login_timing_does_not_reveal_whether_the_email_exists` | — |
| Chống cố định phiên | `session.clear()` khi đăng nhập | `app.py::login_submit` | `test_webapp.py` (đăng nhập → onboarding → chat), `test_users.py` | — |
| Cookie phiên | `HttpOnly` + `SameSite=Lax` + `Secure` khi bật HTTPS | `app.py` `app.config.update` | `test_app_config.py::test_session_cookie_secure_reads_environment` | — |
| Thu hồi phiên | Đổi mật khẩu đăng xuất mọi phiên khác; cookie cũ bị từ chối | `users.session_version`, `app.py::_load_current_user`, `realtime.py::_current_user` | `test_vulnerabilities.py::test_password_change_logs_out_other_sessions`, `::test_stale_session_version_is_rejected`, `test_realtime.py::test_stale_session_version_is_rejected` | — |
| Đăng xuất ngắt socket | Đăng xuất/đổi mật khẩu đóng mọi socket đang mở | `services/events.disconnect_user` | `test_realtime.py::test_logout_kills_open_socket`, `::test_password_change_kills_open_socket` | — |
| Chống dò mật khẩu | Sai 8 lần/5 phút theo (IP, email), 40 lần/5 phút theo IP → `429` + `Retry-After` | `app.py::login_submit`, `ratelimit.py` | `test_login_rate_limit.py` | Đếm **trong RAM một tiến trình** |
| Đổi mật khẩu | Cần mật khẩu hiện tại + hạn mức riêng; từ chối NUL/quá dài | `app.py::password_submit`, `db.PASSWORD_MAX_LEN` | `test_input_hardening.py`, `test_realtime.py::test_password_change_kills_open_socket` | — |
| Bí mật ký phiên | Thiếu/ngắn/khoá mẫu `doi-…` → khoá ngẫu nhiên **riêng tiến trình** + cảnh báo | `app.py::_secret_key` | `test_app_config.py::test_missing_weak_or_short_secret_is_replaced_with_a_random_key`, `::test_strong_secret_is_used_as_is` | Nhiều worker mà không đặt khoá cố định → phiên không dùng chung (đã ghi trong "Checklist production") |

### Phân quyền (HTTP và Socket.IO)

| Kiểm soát | Hành vi mong đợi | Cài đặt ở đâu | Bằng chứng | Khoảng trống |
|---|---|---|---|---|
| Quyền chat | Chỉ hai người **đang là bạn bè** và **không bị chặn**; áp cho cả hai transport | `services/messaging._friend_or_none` | `test_transport_parity.py`, `test_new_features.py::test_blocked_person_gets_403_on_every_chat_api`, `test_realtime.py::test_stranger_cannot_join_room_or_send` | — |
| Xem hội thoại | `/chat/<peer>` và `GET /api/messages/<peer>` `403` nếu chưa kết bạn | `app.py::chat_page`, `::api_messages` | `test_webapp.py:263,679`, `test_poll_queries.py` | — |
| Sửa/thu hồi/ghim/cảm xúc | Chỉ tin của mình, trong đúng hội thoại; id không thuộc hội thoại → `404` | `db.py` (`edit_message`, `delete_message`, `revoke_message`, `set_pinned`, `set_reaction`) | `test_vulnerabilities.py::test_edit_and_delete_reject_a_foreign_peer`, `test_new_features.py` (IDOR ghim), `test_reactions.py` | — |
| "Đã nhận" | Chỉ người nhận ack, ghi một lần; người gửi/người thứ ba không ghi được | `db.mark_delivered`, `services/messaging._api_mark_delivered` | `test_message_idempotency.py::test_delivered_requires_recipient_ack`, `::test_delivered_ack_sets_marker_once`, `::test_sender_cannot_mark_own_message_delivered`, `test_transport_parity.py` | — |
| Dashboard | Chỉ email trong `ADMIN_EMAILS` (không dùng `users.role`), so khớp không phân biệt hoa/thường | `app.py::_is_admin`, `::admin_required` | `test_vulnerabilities.py::test_dashboard_ignores_role_and_uses_admin_emails`, `::test_admin_emails_are_case_insensitive`, `test_dashboard_admin.py` | `ADMIN_EMAILS` rỗng ⇒ không ai vào được (fail closed) |
| Hủy kết bạn | Thu hồi quyền tức thì, đóng hội thoại đang mở (`conversation:closed`), dọn `typing_state` của cặp | `app.py::remove_friend`, `db.remove_friend`, `services/events.close_conversation` | `test_transport_parity.py::test_unfriend_revokes_both_transports_and_closes_open_conversation` | — |
| Chặn | Huỷ kết bạn, ẩn hai chiều khỏi tìm kiếm/gợi ý/hộp thư của người chặn, đá socket khỏi room | `db.block_user`, `app.py::block_user`, `services/events.close_conversation` | `test_new_features.py::test_blocked_person_gets_403_on_every_chat_api`, `test_realtime.py::test_blocked_user_is_evicted_and_loses_realtime` | Tin nhắn cũ vẫn còn (thiết kế, xem "Dữ liệu cá nhân") |
| Lời mời kết bạn | Không thể tạo hai dòng cho một cặp, kể cả khi đua | `db.py`, `UNIQUE(sender_id, recipient_id)` | `test_vulnerabilities.py::test_cross_friend_requests_never_create_two_rows`, `test_new_features.py` (race chặn ↔ lời mời) | — |

### CSRF, CSP và Origin

| Kiểm soát | Hành vi mong đợi | Cài đặt ở đâu | Bằng chứng | Khoảng trống |
|---|---|---|---|---|
| CSRF (HTTP) | Thiếu/sai token → `400`, không ghi gì; so sánh hằng thời gian, chịu được token ngoài ASCII | `app.py::_csrf_valid` | `test_webapp.py::test_post_without_csrf_token_is_rejected`, `::test_mutating_api_requires_csrf`, `test_images.py::test_upload_requires_csrf`, `test_reactions.py`, `test_new_features.py::test_pin_requires_csrf`, `test_input_hardening.py` (token ngoài ASCII) | — |
| Origin (socket) | Thiếu Origin hoặc Origin ngoài allowlist → từ chối kết nối | `realtime.py::origin_allowed`, `SOCKETIO_ALLOWED_ORIGINS` | `test_realtime.py::test_connect_with_foreign_origin_is_rejected`, `::test_connect_without_origin_header_is_rejected`, `::test_connect_without_session_is_rejected` | Chỉ một tiến trình: allowlist nằm trong cấu hình app |
| CSP + nonce | `script-src 'self' 'nonce-…'`; mọi script inline mang nonce; không `onclick`/`javascript:` | `app.py::_csp_nonce`, `::_security_headers`, templates | `test_vulnerabilities.py::test_security_headers_and_nonce_on_main_pages`, `::test_chat_page_nonce_and_security_headers` | — |
| Header khác | `X-Content-Type-Options`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `Cache-Control: no-store` khi đã đăng nhập, HSTS khi cookie `Secure` | `app.py::_security_headers` | `test_vulnerabilities.py::test_hsts_only_when_cookie_is_secure`, `test_images.py::test_media_serves_only_the_two_participants_with_safe_headers` | — |
| Tệp đính kèm | `/media/<id>`: CSP riêng `default-src 'none'`, `nosniff`, không cache công khai | `app.py::message_image` | `test_images.py::test_media_serves_only_the_two_participants_with_safe_headers` | — |

### Quyền riêng tư của tin nhắn và tệp

| Kiểm soát | Hành vi mong đợi | Cài đặt ở đâu | Bằng chứng | Khoảng trống |
|---|---|---|---|---|
| Nội dung tin | Chỉ hai người trong hội thoại đọc được; dashboard **không** `SELECT body` (chỉ độ dài) | `db.py` (mọi truy vấn đọc tin đều lọc theo cặp), `app.py::dashboard` | `test_vulnerabilities.py::test_dashboard_shows_only_redacted_content_and_navlink`, `test_dashboard_admin.py`, `test_poll_queries.py` | — |
| Ảnh | Chỉ tải được khi còn là bạn bè; tin đã thu hồi → `404` | `app.py::message_image` (đối chiếu cặp + quan hệ bạn bè + `deleted_at` trước khi trả tệp) | `test_images.py::test_media_serves_only_the_two_participants_with_safe_headers`, `::test_recall_deletes_file_and_media_becomes_404`, `test_transport_parity.py::test_attachment_access_dies_with_the_friendship` | — |
| Tên tệp | Tên do client đặt **không** dùng làm đường dẫn; `storage_name` do server sinh; traversal bị chặn | `services/media._store_image`, `app.py::message_image` | `test_images.py::test_storage_name_cannot_escape_upload_dir` (dòng chứa `../` không thoát được thư mục lưu) | — |
| Metadata ảnh | EXIF/GPS/XMP/IPTC + chú thích bị tước trước khi ghi (giữ `Orientation` nếu cần) | `services/media._strip_image_metadata` | `test_image_metadata.py` | Không re-encode: dữ liệu nén còn nguyên |
| Hạn mức ảnh | Trần 5 MiB/tệp, 30 ảnh/5 phút, tổng 100 MB/người; vượt → `413`, không ghi tệp | `services/media.py`, `services/messaging._api_send_image` | `test_image_quota.py`, `test_images.py::test_rejects_oversized_upload_but_json_keeps_256kb` | — |
| Kích thước request | 256 KB mọi route (upload ảnh nới 5 MiB + 64 KiB bao multipart) | `app.py::MAX_CONTENT_LENGTH`, `request.max_content_length` | `test_app_config.py::test_max_content_length_is_256_kb`, `test_vulnerabilities.py::test_oversized_body_is_413`, `::test_oversized_json_body_is_413_json` | — |

### Log vận hành

| Kiểm soát | Hành vi mong đợi | Cài đặt ở đâu | Bằng chứng | Khoảng trống |
|---|---|---|---|---|
| Không log nội dung người dùng | Không bản ghi nào chứa thân tin, chuỗi tìm kiếm, tên tệp client đặt, email/mật khẩu | Toàn bộ app chỉ ghi log ở 4 chỗ: `app._secret_key`, `db._db_config`, `db._log_connection_error`, `media._remove_stored_image` | `test_log_privacy.py` (6 ca), `test_security.py::test_your_own_secrets_are_never_written_to_logs_or_tables` | Log truy cập proxy/Werkzeug ghi **URL**, mà tìm trong hội thoại là `GET /chat/<peer>?q=<chuỗi>` — xem mục dưới |
| Chi tiết hạ tầng chỉ ở log | Người dùng thấy thông báo chung; host/port/user/database/errno chỉ vào log server | `db._friendly_message` vs `db._log_connection_error` | `test_connection_errors.py` (6 ca, kể cả `::test_user_facing_message_never_leaks_connection_details`) | — |
| Không log mật khẩu | Mật khẩu DB/mật khẩu người dùng không xuất hiện ở bất kỳ log nào | `db._log_connection_error` không nhận `password` | `test_connection_errors.py::test_connection_error_message_never_contains_password_secrets`, `test_log_privacy.py::test_connection_failure_is_logged_without_the_password` | — |
| Thư viện bên thứ ba | `mysql-connector-python` không log câu SQL/tham số ở mức DEBUG (đã kiểm bằng regex trên mã nguồn gói) | — | `test_log_privacy.py::test_user_flow_writes_no_application_log_records` (bắt ở `DEBUG`) | Log mức DEBUG của thư viện khác (nếu thêm) cần rà lại |

### Dữ liệu cá nhân: lưu, thời hạn, xoá

| Dữ liệu | Lưu ở đâu | Khi nào bị xoá | Bằng chứng | Khoảng trống |
|---|---|---|---|---|
| Tin nhắn | `messages` (kể cả `body` đã sửa) | **Thu hồi**: xoá mềm — `body = ''`, `deleted_at`, `pinned_at = NULL`, xoá cảm xúc | `test_images.py::test_recall_deletes_file_and_media_becomes_404`, `test_new_features.py`, `db.revoke_message` | Không có "xoá vĩnh viễn" tin nhắn (bản ghi vẫn còn id/thời điểm) |
| Ảnh | `message_attachments` + tệp trong `UPLOAD_DIR` | **Thu hồi tin**: xoá dòng đính kèm + `unlink` tệp; `/media` → `404` | `test_images.py::test_recall_deletes_file_and_media_becomes_404`, `test_image_quota.py` | Không có chức năng **xoá tài khoản** ⇒ tệp/kỷ niệm của người không dùng nữa vẫn nằm trên đĩa cho tới khi thu hồi từng tin |
| Cảm xúc | `message_reactions` | Khi bỏ cảm xúc, khi thu hồi tin, khi chặn (FK CASCADE) | `test_reactions.py` | — |
| Con trỏ "đã xem" | `chat_states` | Chỉ xoá khi tài khoản bị xoá (chưa có chức năng) | `test_webapp.py` | Giữ lại sau khi huỷ kết bạn/chặn (dữ liệu nhỏ, có chủ ý) |
| Tín hiệu "đang nhập" | `typing_state` (một dòng/cặp) | Bị xoá khi **chặn hoặc huỷ kết bạn**; tự hết hạn khi đọc | `test_realtime.py::test_typing_read_and_presence_events`, `test_transport_parity.py::test_unfriend_revokes_both_transports_and_closes_open_conversation` | — |
| Lời mời kết bạn | `friend_requests` | Xoá khi từ chối / chấp nhận (dòng `accepted` bị xoá khi huỷ kết bạn) | `test_friend_requests.py` | — |
| Bản sao lưu | dump MySQL (`scripts/backup.sh`) | Theo chính sách của người vận hành | `test_backup_restore.py` | Sao lưu chứa cả tin nhắn ⇒ nơi lưu dump phải được bảo vệ như CSDL (xem database-admin.md) |

**Thời hạn lưu:** app không tự xoá dữ liệu theo thời gian (không có TTL/retention job). Dữ liệu
còn cho tới khi người dùng **thu hồi từng tin**, hoặc người vận hành xoá ở tầng CSDL/dump. Đây là
lựa chọn có chủ ý cho một đồ án chat 1-1, nhưng phải nói rõ vì đó là **khoảng trống về quyền riêng
tư** lớn nhất của hệ thống: thiếu "quyền được xoá" (xoá tài khoản kèm dữ liệu).

## Log vận hành

- Ứng dụng chỉ ghi log ở **4 chỗ**, tất cả đều không có dữ liệu người dùng:
  `app._secret_key` (khoá phiên yếu), `db._db_config` (biến môi trường MySQL còn thiếu),
  `db._log_connection_error` (host/port/user/database/errno khi kết nối thất bại),
  `services/media._remove_stored_image` (không xoá được tệp — chỉ log `storage_name` do server sinh).
- Vòng đời bình thường (gửi/sửa/thu hồi/tìm kiếm/gửi ảnh, kể cả các lỗi 403/404/413/429) **không
  sinh bản ghi nào** — `tests/test_log_privacy.py` canh đúng điều này ở mức `DEBUG`.
- Khoảng trống đã biết: log truy cập của Werkzeug (khi chạy `python app.py`) hoặc của reverse
  proxy ghi **URL đầy đủ, kể cả query string**. Tìm trong hội thoại là
  `GET /chat/<peer>?q=<chuỗi riêng tư>`, nên chuỗi đó có thể vào log truy cập. Cách xử lý **không
  đổi hành vi**: bỏ query string trong định dạng log của proxy, ví dụ
  `log_format chat '$remote_addr "$request_method $uri" $status;'` (nginx: `$uri` không gồm query,
  khác `$request`), hoặc `--access-logformat '%(h)s "%(r)s"'` với gunicorn đã lọc sẵn. Muốn bỏ hẳn
  thì phải chuyển ô tìm kiếm trong chat sang POST — thay đổi hành vi, cần bàn riêng.

## Quản lý bí mật

- `FLASK_SECRET_KEY`: **bắt buộc** đặt cố định khi chạy nhiều worker/restart (nếu không, mỗi tiến
  trình sinh khoá riêng ⇒ phiên và socket không dùng chung). Giá trị mẫu trong `.env.example` là
  `doi-chuoi-nay-thanh-ngau-nhien`, và app **cố tình từ chối** mọi khoá bắt đầu bằng `doi-`.
- `DB_PASSWORD`/`DB_*`: chỉ đọc từ biến môi trường/`.env`; `.env` nằm trong `.gitignore`; không
  giá trị nào được ghi vào phản hồi HTTP (xem `db._friendly_message`) hay log.
- Tài khoản MySQL: app chạy bằng `webchat_app` (ít quyền), migration/backup dùng tài khoản riêng
  (`scripts/create_db_users.sh`) — chi tiết ở [database-admin.md](database-admin.md).
- Bí mật của **người dùng**: mật khẩu chỉ tồn tại dưới hash; token CSRF và nonce CSP sinh bằng
  `secrets`, chỉ sống trong phiên/request.

## Giới hạn tần suất

Đăng nhập sai 8 lần/5 phút theo (IP, email) và 40 lần/5 phút theo IP → `429` + `Retry-After`; giới
hạn riêng cho signup, gửi tin, sửa/thu hồi/ghim/chặn, lời mời, đổi mật khẩu, tìm kiếm, upload ảnh
(`upload:<user>` 30 ảnh/5 phút) và sự kiện socket (`socket:<user>` 240 sự kiện/phút).

**Rate limit nằm trong RAM của MỘT tiến trình.** Chạy nhiều worker (gunicorn/uWSGI) thì mỗi worker
đếm riêng, giới hạn thực tế nhân theo số worker; muốn chia sẻ đúng thì phải dùng Redis. Bộ đếm có
trần `ratelimit.MAX_KEYS` (50 000 khoá, bỏ khoá ít dùng nhất) nên đổi email/IP liên tục không làm
phình bộ nhớ. HTTP và socket của cùng một người dùng **chung** một bộ đếm cho thao tác gửi
(`send:<user_id>`), nên đổi kênh không nhân đôi hạn mức.

## Header bảo mật và CSP

CSP: `script-src 'self' 'nonce-<mỗi request>'` — script inline phải mang `nonce="{{ csp_nonce() }}"`;
không dùng `onclick`/`onsubmit`/`javascript:` (form cần xác nhận dùng `data-confirm`, một listener
`submit` trong `static/app.js`). Header kèm `X-Content-Type-Options`, `X-Frame-Options: DENY`,
`Referrer-Policy: same-origin`, `Permissions-Policy`, và `Cache-Control: no-store` khi đã đăng nhập.
Ảnh `/media/<id>` có CSP riêng `default-src 'none'` (xem [images.md](images.md)).

## Kích thước request

Thân request tối đa **256 KB** (`MAX_CONTENT_LENGTH`), vượt là `413`. Riêng route upload ảnh
`POST /api/messages/<peer_id>/image` được nới lên **5 MiB** bằng ghi đè theo request
(`request.max_content_length`); mọi route khác giữ nguyên 256 KB.

## Biến môi trường liên quan

- `ADMIN_EMAILS` — email được xem `/dashboard`, cách nhau bởi dấu phẩy, **so sánh không phân biệt
  hoa/thường**; `users.role` không còn dùng cho việc này.
- `FLASK_SECRET_KEY` — khoá ký cookie phiên. Thiếu, ngắn hơn 16 ký tự hoặc bắt đầu bằng `doi-` thì
  app **không dừng** mà dùng `secrets.token_hex(32)` **riêng cho tiến trình này** và ghi cảnh báo —
  phiên cũ mất khi khởi động lại. **Chạy nhiều worker mà không đặt khoá cố định thì mỗi worker sinh
  một khoá khác nhau: phiên đăng nhập (và socket) sẽ không dùng chung được giữa các worker.** Đặt
  khoá cố định trong `.env` hoặc biến môi trường trước khi chạy nhiều worker.
- `SESSION_COOKIE_SECURE=1` — đặt khi chạy sau HTTPS (bật cookie `Secure` và header HSTS).
- `FLASK_DEBUG=0` — chỉ bật dev khi đặt rõ `1`; production không bao giờ bật nhầm.
- `SOCKETIO_ALLOWED_ORIGINS` — origin được phép mở WebSocket, cách nhau bởi dấu phẩy (ví dụ
  `https://chat.example.com`). Mặc định suy ra từ `FLASK_HOST`/`FLASK_PORT`; **chạy thật sau tên miền
  thì phải đặt biến này**, nếu không mọi kết nối socket sẽ bị từ chối vì sai Origin.
- `UPLOAD_DIR` — xem [images.md](images.md).

## Checklist cấu hình production

1. `FLASK_SECRET_KEY`: chuỗi ngẫu nhiên **cố định** ≥ 32 byte (`python -c
   "import secrets;print(secrets.token_hex(32))"`), **không** bắt đầu bằng `doi-`, không commit vào
   repo — lưu trong secret manager/biến môi trường của máy chủ.
2. `SESSION_COOKIE_SECURE=1` và chạy sau HTTPS (cookie `Secure` + HSTS).
3. `FLASK_DEBUG` để trống/`0` (mặc định đã là 0).
4. `SOCKETIO_ALLOWED_ORIGINS=https://<tên miền thật>` (nhiều origin thì cách nhau bởi dấu phẩy).
5. `ADMIN_EMAILS` chỉ gồm email thật của người quản trị (rỗng ⇒ không ai vào `/dashboard`).
6. Tài khoản MySQL ít quyền cho app (`webchat_app`) + tài khoản riêng cho migration/backup; import
   `schema.sql` hoặc chạy `migrations/001…007`.
7. Bật `ProxyFix` **khi và chỉ khi** chạy sau reverse proxy tin cậy (xem mục dưới) — để hạn mức
   theo IP hoạt động đúng.
8. Cổng/định dạng log của proxy: bỏ query string (xem "Log vận hành") và giới hạn quyền đọc log.
9. Sao lưu định kỳ + kiểm tra khôi phục (`scripts/backup.sh`, `scripts/restore.sh`), và bảo vệ nơi
   lưu dump như bảo vệ CSDL (dump chứa tin nhắn).
10. **Một tiến trình** (chế độ `threading`): nếu chạy nhiều worker thì rate limit, room socket và
    khoá phiên ngẫu nhiên không dùng chung — cần Redis (rate limit/socket) và bắt buộc khoá phiên
    cố định. Chưa có cấu hình nhiều worker được kiểm thử.

## Sau reverse proxy

**Sau reverse proxy (nginx, Caddy...) hãy bật `ProxyFix`** để `request.remote_addr` là IP thật:
`app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1)`. Không bật thì mọi người dùng chung
một khoá giới hạn theo IP (và `X-Forwarded-For` do client tự đặt sẽ bị tin nếu bật quá nhiều lớp).

## Hạn chế đã biết

- Một tiến trình: room/badge/hạn mức nằm trong RAM — xem [realtime.md](realtime.md).
- Không có chức năng xoá tài khoản và không có job xoá dữ liệu theo thời gian ⇒ tệp ảnh có thể mồ
  côi trên đĩa nếu ai đó xoá dòng CSDL bằng tay (xem "Dữ liệu cá nhân").
- Log truy cập proxy ghi query string (chuỗi tìm kiếm trong chat) — cách xử lý ở "Log vận hành".
- Ảnh không re-encode (dữ liệu nén giữ nguyên), nhưng metadata EXIF/GPS/XMP/IPTC và văn bản chú thích
  bị tước ở mức container trước khi ghi (JPEG giữ lại thẻ `Orientation` 2..8) — xem [images.md](images.md).
- Không dùng eventlet/gevent (phải monkey-patch `mysql-connector`/`pandas`/`matplotlib`).

Kiểm thử bảo mật: [testing.md](testing.md) (`test_security.py`, `test_vulnerabilities.py`,
`test_input_hardening.py`, `test_transport_parity.py`, `test_log_privacy.py`, `test_app_config.py`,
`test_connection_errors.py`, `test_db_users.py`, `test_backup_restore.py`).
