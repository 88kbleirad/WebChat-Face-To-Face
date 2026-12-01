#!/usr/bin/env bash
# Sao lưu database + thư mục ảnh của WebChat.
#
# - mysqldump --single-transaction --routines (nhất quán, không khoá bảng InnoDB);
# - nén gzip -9, tên theo ngày giờ: <DB>-YYYYmmdd-HHMMSS.sql.gz;
# - ảnh: <UPLOAD_DIR> được tar.gz cùng mốc giờ (tệp trong DB là message_attachments.storage_name);
# - giữ BACKUP_KEEP bản gần nhất, xoá bản cũ hơn cùng tarball ảnh của nó;
# - fail khi kiểm tra ảnh không khớp (trừ khi đặt BACKUP_STRICT_ATTACHMENTS=0).
#
# Biến môi trường:
#   DB_NAME              (mặc định webchat_db)
#   DB_BACKUP_USER       (webchat_backup)   DB_BACKUP_PASSWORD
#   DB_HOST, DB_PORT, MYSQL_DOCKER (xem lib_mysql.sh)
#   BACKUP_DIR           (mặc định <repo>/backups)
#   UPLOAD_DIR           (mặc định <repo>/instance/uploads)
#   BACKUP_KEEP          (7)     BACKUP_MIN_FREE_MB (300)  BACKUP_STRICT_ATTACHMENTS (1)
#
# Ví dụ:
#   DB_BACKUP_PASSWORD=... scripts/backup.sh

set -euo pipefail
umask 077
# shellcheck source=lib_mysql.sh
source "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/lib_mysql.sh"

DB_NAME="${DB_NAME:-webchat_db}"
DB_BACKUP_USER="${DB_BACKUP_USER:-webchat_backup}"
DB_BACKUP_PASSWORD="${DB_BACKUP_PASSWORD-}"
BACKUP_DIR="${BACKUP_DIR:-$REPO_ROOT/backups}"
UPLOAD_DIR="$(mq_upload_dir)"
BACKUP_KEEP="${BACKUP_KEEP:-7}"
BACKUP_MIN_FREE_MB="${BACKUP_MIN_FREE_MB:-300}"

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
    sed -n '2,22p' "$0"
    exit 0
fi
if ! db_name_is_safe "$DB_NAME"; then
    echo "LỖI: DB_NAME không hợp lệ: '$DB_NAME'" >&2
    exit 2
fi
case "$BACKUP_KEEP" in
    '' | *[!0-9]*) echo "LỖI: BACKUP_KEEP phải là số nguyên" >&2; exit 2 ;;
esac
BACKUP_STRICT_ATTACHMENTS="${BACKUP_STRICT_ATTACHMENTS:-1}"
case "$BACKUP_STRICT_ATTACHMENTS" in
    0 | 1) ;;
    *) echo "LỖI: BACKUP_STRICT_ATTACHMENTS phải là 0 hoặc 1" >&2; exit 2 ;;
esac

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR" 2>/dev/null || true

free_kb="$(df -Pk "$BACKUP_DIR" | awk 'NR==2 {print $4}')"
if [ "$BACKUP_MIN_FREE_MB" -gt 0 ] && [ "${free_kb:-0}" -lt $((BACKUP_MIN_FREE_MB * 1024)) ]; then
    echo "LỖI: chỉ còn ${free_kb} KB trống trong $BACKUP_DIR (ngưỡng ${BACKUP_MIN_FREE_MB} MB)." >&2
    echo "     Dọn bản sao lưu cũ hoặc đặt BACKUP_MIN_FREE_MB thấp hơn." >&2
    exit 5
fi

start_epoch="$(date +%s)"
stamp="$(date +%Y%m%d-%H%M%S)"
dump="$BACKUP_DIR/$DB_NAME-$stamp.sql.gz"
partial="$dump.part"
uploads_tar=""

echo "Sao lưu '$DB_NAME' ($DB_HOST:$DB_PORT, user $DB_BACKUP_USER) -> $BACKUP_DIR"

if ! mq_dump "$DB_BACKUP_USER" "$DB_BACKUP_PASSWORD" "$DB_NAME" | gzip -9 >"$partial"; then
    rm -f "$partial"
    echo "LỖI: mysqldump thất bại — không tạo bản sao lưu." >&2
    exit 1
fi
if ! gzip -t "$partial" 2>/dev/null || [ ! -s "$partial" ]; then
    rm -f "$partial"
    echo "LỖI: bản dump rỗng hoặc hỏng." >&2
    exit 1
fi
mv "$partial" "$dump"

if [ -d "$UPLOAD_DIR" ]; then
    uploads_tar="$BACKUP_DIR/uploads-$stamp.tar.gz"
    upload_base="$(basename "$UPLOAD_DIR")"
    if ! tar czf "$uploads_tar" -C "$(dirname "$UPLOAD_DIR")" "$upload_base"; then
        rm -f "$uploads_tar" "$dump"
        echo "LỖI: không nén được thư mục ảnh $UPLOAD_DIR — không giữ lại bản sao dở dang." >&2
        exit 1
    fi
    echo "Ảnh: $UPLOAD_DIR -> $(basename "$uploads_tar")"
else
    attachment_count="$(mq_scalar "$DB_BACKUP_USER" "$DB_BACKUP_PASSWORD" "$DB_NAME" \
        "SELECT COUNT(*) FROM message_attachments")"
    if [ "${attachment_count:-0}" -gt 0 ]; then
        echo "Đối chiếu ảnh: database có $attachment_count hàng, không có tarball ảnh" >&2
        if [ "$BACKUP_STRICT_ATTACHMENTS" = "1" ]; then
            rm -f "$dump"
            echo "LỖI: database có ảnh nhưng chưa có thư mục ảnh — đã xoá bản sao dở dang." >&2
            exit 1
        fi
    fi
    echo "GHI CHÚ: chưa có thư mục ảnh $UPLOAD_DIR — chỉ sao lưu database." >&2
fi

# Đối chiếu hàng message_attachments với tệp trong tarball. Mặc định fail-closed để không
# tạo một cặp sao lưu tự nhận là đầy đủ nhưng khôi phục lại thiếu ảnh.
if [ -n "$uploads_tar" ]; then
    upload_base="$(basename "$UPLOAD_DIR")"
    db_list="$(mktemp)"
    tar_list="$(mktemp)"
    trap 'rm -f "$db_list" "$tar_list"' EXIT
    if ! mq_mysql "$DB_BACKUP_USER" "$DB_BACKUP_PASSWORD" --batch --skip-column-names \
        -D "$DB_NAME" -e "SELECT storage_name FROM message_attachments ORDER BY storage_name" >"$db_list"; then
        rm -f "$dump" "$uploads_tar"
        echo "LỖI: không đọc được danh sách ảnh trong database — đã xoá bản sao dở dang." >&2
        exit 1
    fi
    sort -o "$db_list" "$db_list"
    tar tzf "$uploads_tar" | sed -e "s|^${upload_base}/||" | sort >"$tar_list"
    db_count="$(wc -l <"$db_list" | tr -d ' ')"
    missing="$(comm -23 "$db_list" "$tar_list" | wc -l | tr -d ' ')"
    if [ "$db_count" -gt 0 ]; then
        echo "Đối chiếu ảnh: database có $db_count hàng, thiếu trong tarball: $missing"
        if [ "$missing" -gt 0 ]; then
            if [ "$BACKUP_STRICT_ATTACHMENTS" = "1" ]; then
                rm -f "$dump" "$uploads_tar"
                echo "LỖI: $missing ảnh có hàng trong database nhưng không có tệp trong tarball — đã xoá bản sao dở dang." >&2
                exit 1
            fi
            echo "CẢNH BÁO: $missing ảnh có hàng trong database nhưng không có tệp trong tarball." >&2
        fi
    fi
fi

# Giữ BACKUP_KEEP bản mới nhất; xoá bản cũ hơn cùng tarball ảnh tương ứng.
ls -1t "$BACKUP_DIR/$DB_NAME"-*.sql.gz 2>/dev/null | tail -n +$((BACKUP_KEEP + 1)) |
    while IFS= read -r old; do
        old_base="${old##*/}"
        old_stamp="${old_base#"$DB_NAME-"}"
        old_stamp="${old_stamp%.sql.gz}"
        rm -f "$old" "$BACKUP_DIR/uploads-$old_stamp.tar.gz"
        echo "Xoá bản cũ: $old_base"
    done

dump_bytes="$(wc -c <"$dump" | tr -d ' ')"
uploads_bytes="0"
if [ -n "$uploads_tar" ]; then
    uploads_bytes="$(wc -c <"$uploads_tar" | tr -d ' ')"
fi
echo "Xong: dump=$(basename "$dump") (${dump_bytes} byte) uploads=$(basename "${uploads_tar:--}") (${uploads_bytes} byte) giữ=${BACKUP_KEEP} giây=$(( $(date +%s) - start_epoch ))s"