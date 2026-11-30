# Quản trị database: tài khoản, sao lưu, khôi phục

Tài liệu này là phần vận hành MySQL của WebChat: tài khoản nào được làm gì, sao lưu thế nào,
khôi phục ra đâu, và kiểm chứng bản sao lưu trước khi tin nó.

## 1. Tài khoản

App đọc `DB_HOST`/`DB_PORT`/`DB_USER`/`DB_PASSWORD`/`DB_NAME` từ `.env`; thiếu biến nào thì
**lấy giá trị mặc định và ghi cảnh báo nêu tên biến đó** (`db._db_config`). Mặc định của
`DB_USER` là tài khoản ít quyền `webchat_app` — app **không** mặc định về `root`. CI vẫn chạy
`root` (`tests/conftest.py` cần quyền tạo/xoá database) nhưng qua biến môi trường, không qua
mặc định. Máy chủ thật dùng ba tài khoản tách vai; quyền tối thiểu:

| Tài khoản (mặc định) | Quyền | Dùng cho |
|---|---|---|
| `webchat_app` | `SELECT, INSERT, UPDATE, DELETE` trên `webchat_db.*` | `python app.py` |
| `webchat_migration` | thêm `ALTER, CREATE, DROP, INDEX, REFERENCES` trên `webchat_db.*` | `schema.sql`, `migrations/001 → 004`, khôi phục |
| `webchat_backup` | `SELECT, SHOW VIEW, TRIGGER` trên `webchat_db.*` + `SHOW_ROUTINE` toàn cục | `mysqldump` |

Ghi chú về quyền:

- `SHOW_ROUTINE` là quyền **toàn cục** từ MySQL 8.0.20; không cấp được ở mức database
  (`ERROR 3619 … Illegal privilege level`). Nó chỉ cho *xem* định nghĩa routine — cần cho
  `mysqldump --routines`.
- Tài khoản app **không** có DROP/ALTER/CREATE/GRANT: thử các lệnh đó trả `1142` (hoặc `1045`
  khi thử cấp quyền toàn cục). Đây là điều `tests/test_db_users.py` canh.
- Không cấp `PROCESS`/`RELOAD`: `mysqldump --single-transaction --no-tablespaces` không cần.
  Nếu sau này có bảng **non-InnoDB**, thêm `LOCK TABLES` cho tài khoản sao lưu.

### Tạo tài khoản

```bash
export DB_APP_PASSWORD="$(openssl rand -hex 16)"
export DB_MIGRATION_PASSWORD="$(openssl rand -hex 16)"
export DB_BACKUP_PASSWORD="$(openssl rand -hex 16)"
DB_ADMIN_USER=root DB_ADMIN_PASSWORD=... DB_NAME=webchat_db scripts/create_db_users.sh
```

- Script `DROP USER IF EXISTS` rồi `CREATE USER` + `GRANT` cho từng vai, nên chạy lại luôn cho
  quyền đúng như bảng trên. **Khởi động lại app sau khi chạy** (app giữ pool connection).
- Mật khẩu đọc từ biến môi trường, truyền cho client qua `MYSQL_PWD` — không nằm trong `argv`,
  không in ra log. Script từ chối mật khẩu rỗng, trừ khi đặt `ALLOW_DEV_EMPTY=1` (máy dev).
- Tên tài khoản/database đổi được qua `DB_APP_USER`, `DB_MIGRATION_USER`, `DB_BACKUP_USER`,
  `DB_NAME`.
- MySQL 8.4 dùng `caching_sha2_password` mặc định; script không chỉ định auth plugin, và
  `mysql-connector` của app hỗ trợ sẵn — đừng ép `mysql_native_password`.
- Máy dev chỉ có client MySQL **trong Docker** (không cài trên host): đặt
  `MYSQL_DOCKER=<tên container>` cho mọi script dưới đây.

### App dùng tài khoản nào

Chỉ `.env` của app: `DB_USER=webchat_app`, `DB_PASSWORD=...` (xem `.env.example`). Biến
`DB_MIGRATION_*` / `DB_BACKUP_*` **chỉ** script đọc; app không dùng.

Bộ test **vẫn cần** tài khoản admin (CI: `root`): `tests/conftest.py` xoá/tạo lại database test
và `TRUNCATE` bảng trước mỗi test. Đó là lý do `.github/workflows/tests.yml` giữ `DB_USER: root`.

## 2. Sao lưu

```bash
DB_BACKUP_USER=webchat_backup DB_BACKUP_PASSWORD=... scripts/backup.sh
```

Mặc định: `BACKUP_DIR=<repo>/backups`, `UPLOAD_DIR=<repo>/instance/uploads`, giữ `BACKUP_KEEP=7`
bản, từ chối chạy khi ổ đĩa còn dưới `BACKUP_MIN_FREE_MB=300`.

Script làm theo thứ tự:

1. `mysqldump --single-transaction --routines --triggers --no-tablespaces` → `gzip -9`,
   tên `webchat_db-YYYYmmdd-HHMMSS.sql.gz` (ghi ra `.part` rồi mới đổi tên; kiểm `gzip -t`).
2. `tar czf uploads-<cùng mốc giờ>.tar.gz` cho thư mục ảnh (nếu chưa có thư mục thì chỉ sao lưu DB).
3. Đối chiếu `message_attachments.storage_name` với danh sách tệp trong tarball; in
   `database có N hàng, thiếu trong tarball: M` và cảnh báo nếu `M > 0`.
4. Xoá bản cũ hơn `BACKUP_KEEP` (kèm tarball ảnh cùng mốc), in dung lượng và số giây.

Ví dụ cron (2 giờ sáng hằng ngày, log riêng):

```cron
0 2 * * * cd /srv/webchat && DB_BACKUP_PASSWORD=... scripts/backup.sh >> logs/backup.log 2>&1
```

Đừng để mật khẩu trong crontab; đọc từ file `chmod 600` (hoặc `EnvironmentFile` của systemd).

## 3. Khôi phục

```bash
# 1) Khôi phục vào database KIỂM TRA, không phải DB thật:
DB_MIGRATION_PASSWORD=... scripts/restore.sh \
  --from backups/webchat_db-20261130-020000.sql.gz \
  --into webchat_db_restore_check \
  --uploads backups/uploads-20261130-020000.tar.gz \
  --verify-against webchat_db

# 2) Chỉ khi bước 1 in "khớp N/N bảng" mới đổi hướng app sang DB kiểm tra,
#    hoặc khôi phục đè DB thật bằng cả hai cờ:
DB_MIGRATION_PASSWORD=... scripts/restore.sh --from ... --into webchat_db --yes --yes-production
```

Chốt an toàn:

- `--into` bắt buộc, tên DB chỉ chữ/số/`_`.
- DB đích **đã có bảng** mà thiếu `--yes` → từ chối (exit 4), không ghi gì.
- `--into webchat_db` (hoặc `PRODUCTION_DB`) cần thêm `--yes-production` (exit 3 nếu thiếu).
- Thư mục ảnh đích đang có tệp mà thiếu `--yes` → từ chối trước khi giải nén (exit 4).
- Khôi phục vào tên DB **mới** cần tài khoản có quyền tạo DB đó: dùng admin, hoặc cấp trước
  `GRANT ALL ON webchat_db_restore_check.* TO webchat_migration`.

Kiểm chứng (`--verify-against <DB gốc>`) so **số dòng** và **sha256 của toàn bộ dòng sắp theo
khoá chính** cho từng bảng; in `khớp: <bảng>` / `LỆCH: <bảng>` và exit 1 nếu có bảng lệch.

## 4. Ảnh và database

Mỗi ảnh là một tệp `<UPLOAD_DIR>/<storage_name>` (`storage_name` dạng `YYYY/MM/<hex>.<ext>`) cộng
một hàng `message_attachments` (`docs/database.md`). Vì vậy:

- Sao lưu/lưu trữ phải đi **cặp**: dump DB + tarball ảnh cùng mốc giờ.
- Dump và tar không phải một transaction: ảnh tạo/ thu hồi trong khoảng vài giây giữa hai bước
  có thể lệch. Script in số ảnh "có hàng, thiếu tệp" — kiểm con số đó thay vì mặc định bằng 0.
- Thu hồi tin xoá cả hàng `message_attachments` lẫn tệp (`app.py`), nên DB và đĩa luôn đi cùng nhau.

## 5. Khi mất DB / mất ảnh

1. Dừng app (không nhận ghi mới).
2. `scripts/restore.sh --from <bản mới nhất> --into webchat_db_restore_check --verify-against …`
   nếu còn DB gốc để đối chiếu; nếu không còn DB gốc, bỏ `--verify-against` nhưng phải xem log
   `Số dòng từng bảng` và mở thử vài trang.
3. Khôi phục đè DB thật bằng `--yes --yes-production`, kèm `--uploads` nếu thư mục ảnh cũng mất.
4. Mở app, đăng nhập một tài khoản, mở một hội thoại có ảnh và một hội thoại chỉ chữ.
5. Mất riêng ảnh: giải nén tarball vào `UPLOAD_DIR` (script làm việc này với `--uploads`); hàng
   `message_attachments` vẫn còn nên ảnh hiện lại.
6. Đĩa đầy: `scripts/backup.sh` từ chối khi dưới ngưỡng; dọn bản cũ (`BACKUP_KEEP`) trước khi
   tăng ngưỡng — đừng tắt kiểm tra.

## 6. Giới hạn (chưa làm)

- Chưa có sao lưu tự động/offsite: cron ở trên là gợi ý, chưa cài sẵn.
- Bản dump **chưa mã hoá** và chứa `password_hash` + nội dung tin nhắn: giữ `chmod 600`
  (script đã đặt), mã hoá khi chép ra ngoài máy (gpg/age), đừng để trong repo.
- Chưa có point-in-time recovery (chưa bật binlog).
- Chưa có xoay vòng theo dung lượng, chỉ theo số bản (`BACKUP_KEEP`).

## 7. Test

```bash
DB_NAME=webchat_db_test pytest tests/test_db_users.py tests/test_backup_restore.py -q
# máy dev chỉ có client trong Docker:
DB_NAME=webchat_db_test MYSQL_DOCKER=<container> pytest tests/test_db_users.py tests/test_backup_restore.py -q
```

- `tests/test_db_users.py`: gọi chính `scripts/create_db_users.sh` để tạo ba tài khoản tên ngẫu
  nhiên, chạy các luồng chính (đăng ký, kết bạn, chat, ghim, cảm xúc, ảnh, chặn) bằng tài khoản
  app, và chứng minh tài khoản đó không DROP/ALTER/CREATE/TRUNCATE/GRANT được.
- `tests/test_backup_restore.py`: chạy `backup.sh` thật (cả bằng tài khoản backup), khôi phục ra
  DB khác và so số dòng + checksum, và chứng minh `restore.sh` từ chối khi thiếu xác nhận.
- Skip (kèm lý do trong log) khi: admin không tạo được user, hoặc không có `mysqldump`/`mysql`
  trên PATH lẫn `MYSQL_DOCKER`. CI cài client trước khi chạy pytest nên hai file này chạy thật.