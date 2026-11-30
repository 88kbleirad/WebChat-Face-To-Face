#!/usr/bin/env bash
# Tạo (hoặc tạo lại) ba tài khoản MySQL ít quyền cho WebChat: app, migration, backup.
#
# Chạy TRƯỚC khi mở app. Tài khoản được DROP rồi CREATE lại nên quyền luôn đúng như mô tả;
# hãy khởi động lại app sau khi chạy (app giữ pool connection đã mở).
#
# Biến môi trường:
#   DB_NAME               (mặc định webchat_db)   DB_HOST, DB_PORT
#   DB_ADMIN_USER         (mặc định root)         DB_ADMIN_PASSWORD
#   DB_APP_USER           (webchat_app)           DB_APP_PASSWORD       — bắt buộc
#   DB_MIGRATION_USER     (webchat_migration)     DB_MIGRATION_PASSWORD — bắt buộc
#   DB_BACKUP_USER        (webchat_backup)        DB_BACKUP_PASSWORD    — bắt buộc
#   ALLOW_DEV_EMPTY=1     cho phép mật khẩu rỗng (CHỈ dùng trên máy dev)
#   MYSQL_DOCKER          (tuỳ chọn) chạy client trong container
#
# Ví dụ:
#   DB_APP_PASSWORD=... DB_MIGRATION_PASSWORD=... DB_BACKUP_PASSWORD=... scripts/create_db_users.sh

set -euo pipefail
# shellcheck source=lib_mysql.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib_mysql.sh"

DB_NAME="${DB_NAME:-webchat_db}"
DB_ADMIN_USER="${DB_ADMIN_USER:-root}"
DB_ADMIN_PASSWORD="${DB_ADMIN_PASSWORD-}"
DB_APP_USER="${DB_APP_USER:-webchat_app}"
DB_APP_PASSWORD="${DB_APP_PASSWORD-}"
DB_MIGRATION_USER="${DB_MIGRATION_USER:-webchat_migration}"
DB_MIGRATION_PASSWORD="${DB_MIGRATION_PASSWORD-}"
DB_BACKUP_USER="${DB_BACKUP_USER:-webchat_backup}"
DB_BACKUP_PASSWORD="${DB_BACKUP_PASSWORD-}"
ALLOW_DEV_EMPTY="${ALLOW_DEV_EMPTY:-0}"

usage() {
    sed -n '2,20p' "$0"
}

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
    usage
    exit 0
fi

if ! db_name_is_safe "$DB_NAME"; then
    echo "LỖI: DB_NAME không hợp lệ: '$DB_NAME' (chỉ chữ, số, dấu _)" >&2
    exit 2
fi
for name in "$DB_APP_USER" "$DB_MIGRATION_USER" "$DB_BACKUP_USER"; do
    if ! account_name_is_safe "$name"; then
        echo "LỖI: tên tài khoản không hợp lệ: '$name'" >&2
        exit 2
    fi
done

require_password() {
    local key="$1" value="$2"
    if [ -n "$value" ]; then
        return 0
    fi
    if [ "$ALLOW_DEV_EMPTY" = "1" ]; then
        echo "CẢNH BÁO: $key đang rỗng (ALLOW_DEV_EMPTY=1) — chỉ chấp nhận được trên máy dev" >&2
        return 0
    fi
    echo "LỖI: thiếu $key. Đặt mật khẩu (ví dụ: openssl rand -hex 16), hoặc ALLOW_DEV_EMPTY=1 nếu đây là máy dev." >&2
    return 2
}

require_password DB_APP_PASSWORD "$DB_APP_PASSWORD" || exit 2
require_password DB_MIGRATION_PASSWORD "$DB_MIGRATION_PASSWORD" || exit 2
require_password DB_BACKUP_PASSWORD "$DB_BACKUP_PASSWORD" || exit 2

echo "Tạo tài khoản cho database '$DB_NAME' trên $DB_HOST:$DB_PORT (admin: $DB_ADMIN_USER)"

{
    echo "DROP USER IF EXISTS '$(sql_escape "$DB_APP_USER")'@'%';"
    echo "CREATE USER '$(sql_escape "$DB_APP_USER")'@'%' IDENTIFIED BY '$(sql_escape "$DB_APP_PASSWORD")';"
    echo "DROP USER IF EXISTS '$(sql_escape "$DB_MIGRATION_USER")'@'%';"
    echo "CREATE USER '$(sql_escape "$DB_MIGRATION_USER")'@'%' IDENTIFIED BY '$(sql_escape "$DB_MIGRATION_PASSWORD")';"
    echo "DROP USER IF EXISTS '$(sql_escape "$DB_BACKUP_USER")'@'%';"
    echo "CREATE USER '$(sql_escape "$DB_BACKUP_USER")'@'%' IDENTIFIED BY '$(sql_escape "$DB_BACKUP_PASSWORD")';"

    # App: chỉ đọc/ghi dữ liệu. Không DROP/ALTER/CREATE/GRANT.
    echo "GRANT SELECT, INSERT, UPDATE, DELETE ON \`$DB_NAME\`.* TO '$(sql_escape "$DB_APP_USER")'@'%';"
    # Migration: thêm DDL để chạy schema.sql + migrations/.
    echo "GRANT SELECT, INSERT, UPDATE, DELETE, ALTER, CREATE, DROP, INDEX, REFERENCES ON \`$DB_NAME\`.* TO '$(sql_escape "$DB_MIGRATION_USER")'@'%';"
    # Backup: chỉ đọc, đủ cho mysqldump --single-transaction --routines --no-tablespaces.
    echo "GRANT SELECT, SHOW VIEW, TRIGGER ON \`$DB_NAME\`.* TO '$(sql_escape "$DB_BACKUP_USER")'@'%';"
    # SHOW_ROUTINE là quyền GLOBAL (MySQL 8.0.20+ không cho cấp ở mức database) và mysqldump
    # --routines cần nó. Chỉ cho xem định nghĩa routine, không cho sửa dữ liệu.
    echo "GRANT SHOW_ROUTINE ON *.* TO '$(sql_escape "$DB_BACKUP_USER")'@'%';"
} | mq_mysql "$DB_ADMIN_USER" "$DB_ADMIN_PASSWORD"

for account in "$DB_APP_USER" "$DB_MIGRATION_USER" "$DB_BACKUP_USER"; do
    echo "== $account"
    mq_mysql "$DB_ADMIN_USER" "$DB_ADMIN_PASSWORD" --batch --skip-column-names \
        -e "SHOW GRANTS FOR '$(sql_escape "$account")'@'%'"
done

# Tự kiểm: mỗi tài khoản phải đăng nhập được bằng đúng mật khẩu vừa đặt. Nếu phần SQL ở
# trên không tới được client (VD: thiếu -i khi chạy trong Docker) thì ở đây sẽ lộ ra ngay
# thay vì "thành công" mà mật khẩu cũ giữ nguyên.
verify_account() {
    local role="$1" user="$2" password="$3"
    local who
    who="$(mq_mysql "$user" "$password" --batch --skip-column-names \
        -e "SELECT CURRENT_USER()" 2>/dev/null || true)"
    if [ "$who" != "$user@%" ]; then
        echo "LỖI: tài khoản $user ($role) không đăng nhập được bằng mật khẩu vừa đặt." >&2
        exit 1
    fi
}
verify_account app "$DB_APP_USER" "$DB_APP_PASSWORD"
verify_account migration "$DB_MIGRATION_USER" "$DB_MIGRATION_PASSWORD"
verify_account backup "$DB_BACKUP_USER" "$DB_BACKUP_PASSWORD"
echo "Đã kiểm: 3/3 tài khoản đăng nhập được bằng mật khẩu vừa đặt."

echo "Xong. Khởi động lại app để pool connection dùng tài khoản mới."
