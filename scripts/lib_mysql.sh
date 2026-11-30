#!/usr/bin/env bash
# Thư viện dùng chung cho create_db_users.sh, backup.sh, restore.sh.
#
# Không hard-code mật khẩu: mọi mật khẩu đọc từ biến môi trường và truyền cho client MySQL
# qua MYSQL_PWD (không bao giờ nằm trong argv, không bao giờ được in ra).
#
# Biến môi trường chung:
#   DB_HOST   (mặc định 127.0.0.1), DB_PORT (3306)
#   MYSQL_DOCKER  — tên container chạy client MySQL (máy dev không cài client trên host);
#                   bỏ trống thì dùng mysql/mysqldump trên PATH.
#
# shellcheck shell=bash

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"

: "${DB_HOST:=127.0.0.1}"
: "${DB_PORT:=3306}"

# Tên database/tài khoản an toàn để nội suy vào SQL và đường dẫn.
db_name_is_safe() {
    case "$1" in
        "" | *[!A-Za-z0-9_]*) return 1 ;;
        *) return 0 ;;
    esac
}

account_name_is_safe() {
    local name="$1"
    [ -n "$name" ] && [ "${#name}" -le 32 ] && db_name_is_safe "$name"
}

# Escapes a value for a single-quoted MySQL string literal.
sql_escape() {
    printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e "s/'/\\\\'/g"
}

# mq_client <binary> <args...> — chạy client MySQL, tùy chọn qua `docker exec`.
# Mật khẩu phải được đặt trong MYSQL_PWD ở môi trường của tiến trình gọi.
mq_client() {
    local binary="$1"
    shift
    if [ -n "${MYSQL_DOCKER:-}" ]; then
        if ! command -v docker >/dev/null 2>&1; then
            echo "LỖI: MYSQL_DOCKER đã đặt nhưng không có lệnh docker" >&2
            return 127
        fi
        # LUÔN có -i: có lệnh đưa SQL qua stdin (create_db_users.sh, restore.sh), mà
        # không có -i thì docker bỏ luôn stdin và client chạy 0 câu lệnh mà vẫn exit 0.
        # Hệ quả cần nhớ: `docker exec -i` cũng ĐỌC stdin của tiến trình gọi, nên đừng gọi
        # client trong `while read` đang đọc từ pipe — hãy gom danh sách trước (for/mapfile).
        docker exec -i -e MYSQL_PWD "$MYSQL_DOCKER" "$binary" "$@"
    else
        if ! command -v "$binary" >/dev/null 2>&1; then
            echo "LỖI: không có '$binary' trên PATH (máy chỉ có client trong Docker thì đặt MYSQL_DOCKER=<container>)" >&2
            return 127
        fi
        "$binary" "$@"
    fi
}

# mq_mysql <user> <password> [args...] — client `mysql` với tham số kết nối đã chuẩn hoá.
mq_mysql() {
    local user="$1"
    local password="$2"
    shift 2
    MYSQL_PWD="$password" mq_client mysql \
        -h "$DB_HOST" -P "$DB_PORT" -u "$user" --default-character-set=utf8mb4 "$@"
}

# mq_dump <user> <password> <database> — mysqldump một database, dùng cho backup.sh.
mq_dump() {
    local user="$1"
    local password="$2"
    local database="$3"
    MYSQL_PWD="$password" mq_client mysqldump \
        -h "$DB_HOST" -P "$DB_PORT" -u "$user" \
        --single-transaction --routines --triggers --no-tablespaces \
        --default-character-set=utf8mb4 --set-gtid-purged=OFF \
        "$database"
}

# mq_scalar <user> <password> <db> <sql> — giá trị đầu tiên của truy vấn (rỗng nếu lỗi).
mq_scalar() {
    local user="$1"
    local password="$2"
    local database="$3"
    local sql="$4"
    mq_mysql "$user" "$password" --batch --skip-column-names -D "$database" -e "$sql" 2>/dev/null |
        head -n 1
}

# Đường dẫn thư mục ảnh (mặc định <repo>/instance/uploads, xem app.py).
mq_upload_dir() {
    printf '%s' "${UPLOAD_DIR:-$REPO_ROOT/instance/uploads}"
}
