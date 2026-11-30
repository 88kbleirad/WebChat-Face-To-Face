#!/usr/bin/env bash
# Khôi phục bản sao lưu vào MỘT database được chỉ định rõ — không bao giờ tự đoán.
#
# Chốt an toàn:
#   * --into là bắt buộc; tên DB phải là chữ/số/dấu _.
#   * DB đích đã có bảng mà thiếu --yes  -> từ chối (exit 4), không ghi gì.
#   * --into trùng DB production (mặc định webchat_db) -> cần thêm --yes-production (exit 3).
#   * Thư mục ảnh đích đang có tệp mà thiếu --yes -> từ chối trước khi giải nén (exit 4).
#
# Biến môi trường:
#   DB_RESTORE_USER / DB_RESTORE_PASSWORD   (mặc định lấy DB_MIGRATION_USER/PASSWORD)
#   DB_HOST, DB_PORT, MYSQL_DOCKER (xem lib_mysql.sh)
#   UPLOAD_DIR        (mặc định <repo>/instance/uploads) — đích giải nén ảnh
#   PRODUCTION_DB     (mặc định webchat_db)
#
# Ví dụ:
#   DB_MIGRATION_PASSWORD=... scripts/restore.sh --from backups/webchat_db-....sql.gz \
#       --into webchat_db_restore_check --uploads backups/uploads-....tar.gz --verify-against webchat_db
#
# Khôi phục vào database MỚI cần tài khoản có quyền CREATE trên tên đó (admin, hoặc migration
# đã được cấp quyền trước) — xem docs/database-admin.md.

set -euo pipefail
umask 077
# shellcheck source=lib_mysql.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib_mysql.sh"

FROM=""
INTO=""
UPLOADS=""
VERIFY=""
CONFIRM=0
CONFIRM_PRODUCTION=0
DB_RESTORE_USER="${DB_RESTORE_USER:-${DB_MIGRATION_USER:-webchat_migration}}"
DB_RESTORE_PASSWORD="${DB_RESTORE_PASSWORD-${DB_MIGRATION_PASSWORD-}}"
PRODUCTION_DB="${PRODUCTION_DB:-webchat_db}"
export UPLOAD_DIR="${UPLOAD_DIR:-$(mq_upload_dir)}"

usage() {
    sed -n '2,26p' "$0"
}

while [ $# -gt 0 ]; do
    case "$1" in
        --from) FROM="${2:?--from cần đường dẫn}"; shift 2 ;;
        --into) INTO="${2:?--into cần tên database}"; shift 2 ;;
        --uploads) UPLOADS="${2:?--uploads cần đường dẫn}"; shift 2 ;;
        --verify-against) VERIFY="${2:?--verify-against cần tên database}"; shift 2 ;;
        --yes) CONFIRM=1; shift ;;
        --yes-production) CONFIRM_PRODUCTION=1; shift ;;
        -h | --help) usage; exit 0 ;;
        *) echo "Tham số lạ: $1" >&2; usage >&2; exit 2 ;;
    esac
done

if [ -z "$FROM" ] || [ -z "$INTO" ]; then
    echo "LỖI: bắt buộc có --from <file> và --into <database>." >&2
    usage >&2
    exit 2
fi
if [ ! -f "$FROM" ]; then
    echo "LỖI: không thấy tệp sao lưu: $FROM" >&2
    exit 2
fi
if ! db_name_is_safe "$INTO"; then
    echo "LỖI: tên database đích không hợp lệ: '$INTO'" >&2
    exit 2
fi
if [ "$INTO" = "$PRODUCTION_DB" ] && [ "$CONFIRM_PRODUCTION" != "1" ]; then
    echo "LỖI: '$INTO' là database production. Khôi phục đè lên nó cần thêm --yes-production." >&2
    echo "     Khuyến nghị: khôi phục vào DB kiểm tra trước, đối chiếu, rồi mới đổi tên/cấu hình." >&2
    exit 3
fi

exists="$(mq_scalar "$DB_RESTORE_USER" "$DB_RESTORE_PASSWORD" information_schema \
    "SELECT COUNT(*) FROM information_schema.SCHEMATA WHERE SCHEMA_NAME = '$INTO'")"
tables="$(mq_scalar "$DB_RESTORE_USER" "$DB_RESTORE_PASSWORD" information_schema \
    "SELECT COUNT(*) FROM information_schema.TABLES WHERE TABLE_SCHEMA = '$INTO'")"
exists="${exists:-0}"
tables="${tables:-0}"

if [ "$exists" != "0" ] && [ "$tables" != "0" ] && [ "$CONFIRM" != "1" ]; then
    echo "LỖI: database '$INTO' đã có $tables bảng — khôi phục sẽ ghi đè. Cần --yes để xác nhận." >&2
    exit 4
fi

if [ "$exists" = "0" ]; then
    echo "Tạo database '$INTO' (utf8mb4_unicode_ci)"
    mq_mysql "$DB_RESTORE_USER" "$DB_RESTORE_PASSWORD" \
        -e "CREATE DATABASE \`$INTO\` CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
fi

echo "Khôi phục $(basename "$FROM") -> '$INTO'"
if ! gzip -dc "$FROM" | mq_mysql "$DB_RESTORE_USER" "$DB_RESTORE_PASSWORD" -D "$INTO"; then
    echo "LỖI: khôi phục database thất bại." >&2
    exit 1
fi

if [ -n "$UPLOADS" ]; then
    if [ ! -f "$UPLOADS" ]; then
        echo "LỖI: không thấy tarball ảnh: $UPLOADS" >&2
        exit 2
    fi
    if [ -n "$(ls -A "$UPLOAD_DIR" 2>/dev/null || true)" ] && [ "$CONFIRM" != "1" ]; then
        echo "LỖI: thư mục ảnh '$UPLOAD_DIR' đang có tệp — giải nén sẽ ghi đè. Cần --yes." >&2
        exit 4
    fi
    # Tarball có một thư mục gốc (tên lúc sao lưu); giải nén ra thư mục tạm rồi trộn vào
    # UPLOAD_DIR, để khôi phục được vào thư mục có tên khác (VD: .../restored_uploads).
    extract_dir="$(mktemp -d)"
    trap 'rm -rf "$extract_dir"' EXIT
    tar xzf "$UPLOADS" -C "$extract_dir"
    mapfile -t tops < <(ls -A "$extract_dir")
    if [ "${#tops[@]}" -ne 1 ] || [ ! -d "$extract_dir/${tops[0]}" ]; then
        echo "LỖI: tarball ảnh phải có đúng một thư mục gốc." >&2
        exit 2
    fi
    mkdir -p "$UPLOAD_DIR"
    cp -a "$extract_dir/${tops[0]}/." "$UPLOAD_DIR/"
    rm -rf "$extract_dir"
    trap - EXIT
    echo "Đã giải nén ảnh vào $UPLOAD_DIR"
fi

echo "Số dòng từng bảng trong '$INTO':"
for table in $(mq_mysql "$DB_RESTORE_USER" "$DB_RESTORE_PASSWORD" --batch --skip-column-names \
    -D "$INTO" -e "SELECT table_name FROM information_schema.TABLES
                   WHERE table_schema = '$INTO' AND table_type = 'BASE TABLE' ORDER BY table_name"); do
    count="$(mq_scalar "$DB_RESTORE_USER" "$DB_RESTORE_PASSWORD" "$INTO" "SELECT COUNT(*) FROM \`$table\`")"
    printf '  %-24s %s\n' "$table" "$count"
done

# Đối chiếu với database gốc: số dòng + sha256 của toàn bộ dòng sắp theo khoá chính.
if [ -n "$VERIFY" ]; then
    if ! db_name_is_safe "$VERIFY"; then
        echo "LỖI: --verify-against không hợp lệ: '$VERIFY'" >&2
        exit 2
    fi
    fingerprint() {
        local database="$1" table="$2" key="$3" order=""
        local column
        IFS=',' read -ra columns <<<"$key"
        for column in "${columns[@]}"; do
            order+="\`$column\`,"
        done
        order="${order%,}"
        # --batch: tab/enter được escape ổn định nên hai DB cùng client cho cùng chuỗi.
        mq_mysql "$DB_RESTORE_USER" "$DB_RESTORE_PASSWORD" --batch --skip-column-names -D "$database" \
            -e "SELECT * FROM \`$table\` ORDER BY $order" | sha256sum | cut -d' ' -f1
    }
    mismatch=0
    checked=0
    for table in $(mq_mysql "$DB_RESTORE_USER" "$DB_RESTORE_PASSWORD" --batch --skip-column-names -D "$INTO" -e "
        SELECT table_name FROM information_schema.TABLES
        WHERE table_schema = '$INTO' AND table_type = 'BASE TABLE' ORDER BY table_name"); do
        key="$(mq_mysql "$DB_RESTORE_USER" "$DB_RESTORE_PASSWORD" --batch --skip-column-names -e "
            SELECT GROUP_CONCAT(COLUMN_NAME ORDER BY ORDINAL_POSITION)
            FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA = '$INTO' AND TABLE_NAME = '$table'
              AND CONSTRAINT_NAME = 'PRIMARY'")"
        if [ -z "$key" ]; then
            echo "GHI CHÚ: bảng '$table' không có khoá chính — bỏ qua đối chiếu." >&2
            continue
        fi
        a="$(fingerprint "$INTO" "$table" "$key")"
        b="$(fingerprint "$VERIFY" "$table" "$key")"
        checked=$((checked + 1))
        if [ "$a" = "$b" ]; then
            echo "  khớp: $table"
        else
            echo "  LỆCH: $table ($a != $b)" >&2
            mismatch=$((mismatch + 1))
        fi
    done
    if [ "$mismatch" -gt 0 ]; then
        echo "KẾT QUẢ: $mismatch/$checked bảng lệch so với '$VERIFY'." >&2
        exit 1
    fi
    echo "KẾT QUẢ: khớp $checked/$checked bảng với '$VERIFY' (số dòng + sha256)."
fi