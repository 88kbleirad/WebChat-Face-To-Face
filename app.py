"""WebChat — đề tài: "Xây dựng WebChat sử dụng Flask và quản trị CSDL MySQL".

Website nhắn tin giữa người với người (không dùng mô hình AI), dữ liệu lưu trong MySQL:

- ``GET  /``                         : trang chủ — bạn bè + gợi ý người học mới.
- ``GET/POST /signup``               : đăng ký tài khoản.
- ``GET/POST /login``                : đăng nhập.
- ``POST /logout``                   : đăng xuất.
- ``GET/POST /onboarding``           : khai báo hồ sơ (bắt buộc sau khi đăng ký).
- ``GET/POST /profile``              : xem/sửa hồ sơ.
- ``GET  /friends``                  : danh sách bạn bè.
- ``GET  /notifications``            : lời mời kết bạn + thông báo kết nối mới.
- ``POST /friend-request/<user_id>`` : gửi lời mời kết bạn.
- ``POST /friend-request/<id>/accept`` / ``reject`` : chấp nhận / từ chối lời mời.
- ``GET  /chat/<peer_id>``           : cửa sổ chat với một người bạn.
- ``GET  /api/messages/<peer_id>``   : JSON tin nhắn mới (polling).
- ``POST /api/messages/<peer_id>``   : JSON gửi tin nhắn.
- ``PATCH/DELETE /api/messages/<peer_id>/<message_id>`` : sửa / thu hồi tin nhắn của mình.
- ``PUT/DELETE /api/messages/<peer_id>/<message_id>/reaction`` : thả / bỏ cảm xúc cho một tin.
- ``GET  /api/notifications/count``  : JSON số lời mời đang chờ (badge trên navbar).
- ``GET  /dashboard``                : thống kê CSDL (người dùng, tin nhắn, kích thước bảng).

Chạy: ``python app.py`` rồi mở http://127.0.0.1:5000
"""
from __future__ import annotations

import base64
import io
import logging
import os
import secrets
import time
import warnings
from datetime import date, datetime, timedelta
from functools import wraps
from pathlib import Path
from typing import Any, Callable, NamedTuple
from urllib.parse import urlparse

import matplotlib

matplotlib.use("Agg")  # vẽ biểu đồ phía server, không cần màn hình
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from PIL import Image, ImageOps, UnidentifiedImageError  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from flask import (  # noqa: E402
    Flask,
    abort,
    flash,
    g,
    jsonify,
    make_response,
    redirect,
    render_template,
    request,
    send_file,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash  # noqa: E402
from werkzeug.wrappers import Response  # noqa: E402

import db  # noqa: E402
import realtime  # noqa: E402
from ratelimit import LIMITER  # noqa: E402

load_dotenv()

LOGGER = logging.getLogger("webchat")

# --------------------------------------------------------------------------- #
# Cấu hình
# --------------------------------------------------------------------------- #
MIN_SECRET_LEN = 16  # khoá ký cookie ngắn hơn mức này coi như không dùng được
WEAK_SECRET_PREFIXES = ("doi-",)  # khoá mẫu trong tài liệu: ai cũng biết
MAX_CONTENT_LENGTH = 256 * 1024  # 256 KB cho một request (form + JSON thoải mái)
SESSION_COOKIE_SECURE = os.getenv("SESSION_COOKIE_SECURE", "0") == "1"


def _debug_enabled() -> bool:
    """Chế độ dev chỉ bật khi đặt rõ ``FLASK_DEBUG=1`` (mặc định 0 cho an toàn)."""
    return os.getenv("FLASK_DEBUG", "0") == "1"


DEBUG_MODE = _debug_enabled()


def _secret_key() -> str:
    """Khoá ký cookie phiên.

    Thiếu, ngắn hơn :data:`MIN_SECRET_LEN` hoặc bắt đầu bằng ``doi-`` (khoá mẫu ai cũng
    biết) thì sinh khoá ngẫu nhiên cho tiến trình này và ghi cảnh báo. App vẫn chạy, nhưng
    mọi phiên đăng nhập cũ mất khi khởi động lại.
    """
    key = os.getenv("FLASK_SECRET_KEY") or ""
    if len(key) >= MIN_SECRET_LEN and not key.startswith(WEAK_SECRET_PREFIXES):
        return key
    if not key:
        reason = "thiếu"
    elif len(key) < MIN_SECRET_LEN:
        reason = f"quá ngắn ({len(key)} ký tự)"
    else:
        reason = "là khoá mẫu 'doi-...'"
    LOGGER.warning(
        "FLASK_SECRET_KEY %s — cần ít nhất %d ký tự và không bắt đầu bằng 'doi-'. "
        "Đang dùng khoá ngẫu nhiên cho tiến trình này: mọi phiên đăng nhập sẽ mất khi khởi động lại.",
        reason,
        MIN_SECRET_LEN,
    )
    return secrets.token_hex(32)


app = Flask(__name__)
app.secret_key = _secret_key()
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,  # JavaScript không đọc được cookie phiên
    SESSION_COOKIE_SAMESITE="Lax",  # chặn gửi cookie từ site khác
    SESSION_COOKIE_SECURE=SESSION_COOKIE_SECURE,  # bật khi chạy sau HTTPS
    MAX_CONTENT_LENGTH=MAX_CONTENT_LENGTH,  # chặn thân request khổng lồ
)

# WebSocket cho trang chat (xem realtime.py). Polling HTTP vẫn chạy nguyên vẹn làm đường
# dự phòng: mất socket thì trang chat tự quay lại vòng poll.
realtime.init_app(app)

CHAT_PAGE_SIZE = 50  # số tin nhắn mỗi lần tải trong hội thoại
RECENT_SYNC = 20  # số tin gần nhất gửi kèm mỗi lần polling (để thấy tin sửa/thu hồi)
RECOMMEND_LIMIT = 12  # số gợi ý người học mới
CHART_DAYS = 7  # khoảng ngày mặc định của dashboard
CHART_MAX_DAYS = 366  # khoảng ngày tối đa một lần lọc dashboard
ONLINE_WINDOW = timedelta(minutes=5)  # coi là "đang hoạt động" nếu thấy trong 5 phút
PIN_LIMIT = 5  # số tin ghim tối đa trong một hội thoại
SEARCH_PAGE_SIZE = 12  # kết quả mỗi trang của /search
SEARCH_MAX_PAGE = 1000  # trang xa nhất được phép (kẹp lại, không báo lỗi)

# Giới hạn tần suất (xem ratelimit.py). Tất cả nằm trong RAM của MỘT tiến trình:
# chạy nhiều worker thì giới hạn thực tế nhân theo số worker — cần Redis nếu muốn chia sẻ.
LOGIN_ATTEMPTS_PER_KEY = 8  # sai 8 lần / 5 phút cho một cặp (IP, email)
LOGIN_ATTEMPTS_PER_IP = 40  # sai 40 lần / 5 phút cho một IP (chặn dò email hàng loạt)
LOGIN_WINDOW_SECONDS = 300
SIGNUP_LIMIT = 10  # 10 lần đăng ký / giờ / IP
SIGNUP_WINDOW_SECONDS = 3600
SEND_LIMIT = 60  # 60 tin / phút / người dùng
SEND_WINDOW_SECONDS = 60
WRITE_LIMIT = 120  # sửa / thu hồi / ghim / chặn: 120 lần / phút / người dùng
WRITE_WINDOW_SECONDS = 60
INVITE_LIMIT = 30  # 30 lời mời / giờ / người dùng
INVITE_WINDOW_SECONDS = 3600
PASSWORD_FAIL_LIMIT = 5  # sai mật khẩu hiện tại 5 lần / 15 phút
PASSWORD_WINDOW_SECONDS = 900
SEARCH_LIMIT = 30  # 30 lần tìm / phút / người dùng
SEARCH_WINDOW_SECONDS = 60

# Ảnh chat: trần riêng cho MỖI ảnh (chỉ route upload được nới; mọi route khác vẫn 256 KB),
# và hạn mức gửi ảnh riêng để không đốt băng thông bằng ảnh.
IMAGE_MAX_BYTES = 5 * 1024 * 1024
UPLOAD_LIMIT = 30  # 30 ảnh / 5 phút / người dùng
UPLOAD_WINDOW_SECONDS = 300
# Trần TỔNG dung lượng ảnh của MỘT người: chỉ tính ảnh còn trong CSDL (thu hồi tin là trả lại
# dung lượng). Đổi bằng biến môi trường IMAGE_QUOTA_MB (số nguyên MB; 0 = không cho gửi ảnh).
IMAGE_QUOTA_BYTES = 100 * 1024 * 1024
# Hiển thị ảnh kiểu Discord: khung tối đa 400×300 px và **không bao giờ phóng to** ảnh nhỏ hơn
# khung (ảnh 50×50 hiện 50×50). Server tính kích thước hiển thị để chừa chỗ trước khi tải xong.
IMAGE_DISPLAY_MAX_WIDTH = 400
IMAGE_DISPLAY_MAX_HEIGHT = 300
# Trần số điểm ảnh (chống decompression bomb): vượt ⇒ 400, không ghi gì. 40 MP đủ cho ảnh
# điện thoại 12–24 MP và ảnh chụp màn hình 4K, mà không cho phép một tệp vài chục KB làm app
# cấp phát hàng GB khi giải mã.
IMAGE_MAX_PIXELS = 40_000_000

# Hash giả cho email không tồn tại: vẫn băm để thời gian phản hồi không lộ email nào có thật.
_DUMMY_HASH = generate_password_hash(secrets.token_urlsafe(24))


def _admin_emails() -> set[str]:
    """Tập email được xem dashboard: biến môi trường ``ADMIN_EMAILS``, cách nhau bởi dấu phẩy."""
    raw = os.getenv("ADMIN_EMAILS", "")
    return {item.strip().lower() for item in raw.split(",") if item.strip()}


def _is_admin(user: dict[str, Any] | None = None) -> bool:
    """True nếu người dùng (mặc định: người đang đăng nhập) có email trong ``ADMIN_EMAILS``.

    Hồ sơ công khai (``db.USER_FIELDS``) cố tình **không** chứa ``email``, nên khi đã cấu
    hình admin mới tra email qua ``db.get_user_email`` — mặc định ``ADMIN_EMAILS`` rỗng thì
    không tốn truy vấn nào. Kết quả được nhớ trong ``g`` cho các lần gọi sau của cùng request.
    """
    emails = _admin_emails()
    if not emails:
        return False
    user = user if user is not None else getattr(g, "user", None)
    if not user:
        return False
    email = user.get("email") or db.get_user_email(user["id"])
    return str(email or "").strip().lower() in emails


# Ngôn ngữ cho ô chọn hồ sơ; cờ hiển thị bằng emoji nên không cần gọi mạng
LANGUAGES: tuple[tuple[str, str], ...] = (
    ("English", "🇬🇧"),
    ("Spanish", "🇪🇸"),
    ("French", "🇫🇷"),
    ("German", "🇩🇪"),
    ("Mandarin", "🇨🇳"),
    ("Japanese", "🇯🇵"),
    ("Korean", "🇰🇷"),
    ("Hindi", "🇮🇳"),
    ("Russian", "🇷🇺"),
    ("Portuguese", "🇵🇹"),
    ("Arabic", "🇸🇦"),
    ("Italian", "🇮🇹"),
    ("Turkish", "🇹🇷"),
    ("Dutch", "🇳🇱"),
    ("Vietnamese", "🇻🇳"),
)
LANGUAGE_NAMES: tuple[str, ...] = tuple(name for name, _ in LANGUAGES)
LANGUAGE_FLAGS: dict[str, str] = {name.lower(): flag for name, flag in LANGUAGES}

# Bộ giao diện cho người dùng chọn (màu tương ứng trong static/style.css)
THEMES: tuple[dict[str, Any], ...] = (
    {"name": "coffee", "label": "Cà phê", "colors": ["#302e2b", "#a78bfa", "#f5a97f", "#eceff4"]},
    {"name": "light", "label": "Sáng", "colors": ["#ffffff", "#5a67d8", "#8b5cf6", "#1a202c"]},
    {"name": "dark", "label": "Tối", "colors": ["#1f2937", "#8b5cf6", "#ec4899", "#e5e7eb"]},
    {"name": "forest", "label": "Rừng", "colors": ["#1f1d1d", "#3ebc96", "#70c217", "#e2e8f0"]},
    {"name": "dracula", "label": "Dracula", "colors": ["#282a36", "#ff79c6", "#bd93f9", "#f8f8f2"]},
    {"name": "sunset", "label": "Hoàng hôn", "colors": ["#221527", "#f97316", "#fbbf24", "#f5e6d3"]},
)


# --------------------------------------------------------------------------- #
# Hàm dùng chung cho template
# --------------------------------------------------------------------------- #
def _language_flag(language: Any) -> str:
    """Emoji cờ của một ngôn ngữ (rỗng nếu chưa khai báo)."""
    if not language:
        return ""
    return LANGUAGE_FLAGS.get(str(language).strip().lower(), "")


def _initials(name: Any) -> str:
    """Chữ cái đầu của họ tên, dùng làm avatar khi chưa có ảnh."""
    parts = [p for p in str(name or "").split() if p]
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0][:2].upper()
    return (parts[0][0] + parts[-1][0]).upper()


def _is_online(user: dict[str, Any]) -> bool:
    """True nếu người dùng vừa hoạt động trong ONLINE_WINDOW."""
    last_seen = user.get("last_seen_at")
    if not isinstance(last_seen, datetime):
        return False
    return datetime.now() - last_seen <= ONLINE_WINDOW


def _touch_presence(user: dict[str, Any]) -> None:
    """Ghi ``last_seen_at`` chỉ khi bản ghi đã cũ hơn 30 giây.

    ``user`` là dữ liệu đã nạp ở ``before_request`` nên khi còn mới thì bỏ luôn
    câu UPDATE — mỗi lần poll không tốn thêm truy vấn ghi nào.
    """
    last_seen = user.get("last_seen_at")
    fresh = isinstance(last_seen, datetime) and (
        datetime.now() - last_seen < timedelta(seconds=db.LAST_SEEN_MIN_INTERVAL_SECONDS)
    )
    if not fresh:
        db.touch_last_seen(user["id"])


def _csrf_token() -> str:
    """Token CSRF của phiên hiện tại (tạo mới nếu chưa có)."""
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return str(token)


def _csrf_valid() -> bool:
    """Đối chiếu token CSRF mà form/fetch gửi lên với token trong phiên.

    So sánh ở dạng byte: ``secrets.compare_digest`` **không** nhận chuỗi ``str`` có ký tự
    ngoài ASCII (ném ``TypeError``), nên một POST với ``csrf_token=ộ`` từng làm sập cả
    request bằng 500 — dù token đúng luôn là ASCII (``token_urlsafe``).
    """
    expected = session.get("csrf_token")
    if not expected:
        return False
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    return secrets.compare_digest(
        str(sent).encode("utf-8", "surrogatepass"),
        str(expected).encode("utf-8", "surrogatepass"),
    )


def _csp_nonce() -> str:
    """Nonce CSP của request hiện tại (sinh một lần, dùng cho mọi thẻ script inline).

    Lưu trong ``request.environ`` chứ không phải ``g``: ``g`` thuộc app context, mà app
    context có thể sống lâu hơn một request (test client, shell) — khi đó nonce của
    request trước sẽ bị dùng lại.
    """
    key = "webchat.csp_nonce"
    nonce = request.environ.get(key)
    if not nonce:
        nonce = secrets.token_urlsafe(16)
        request.environ[key] = nonce
    return str(nonce)


def _reactions_of(message: dict[str, Any]) -> list[dict[str, Any]]:
    """Cảm xúc của một tin nhắn dưới dạng danh sách (rỗng nếu tin đã bị thu hồi)."""
    if message.get("deleted_at"):
        return []
    return db.parse_reactions(message.get("reactions_raw"))


def _reaction_chips(reactions: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gộp cảm xúc theo emoji: mỗi emoji một chip kèm số người và cờ 'của mình'."""
    me_id = g.user["id"] if g.user else 0
    chips: list[dict[str, Any]] = []
    for reaction in reactions:
        mine = reaction["user_id"] == me_id
        for chip in chips:
            if chip["emoji"] == reaction["emoji"]:
                chip["count"] += 1
                chip["mine"] = chip["mine"] or mine
                break
        else:
            chips.append({"emoji": reaction["emoji"], "count": 1, "mine": mine})
    return chips


app.jinja_env.globals.update(
    csrf_token=_csrf_token,
    csp_nonce=_csp_nonce,
    flag=_language_flag,
    initials=_initials,
    is_admin=_is_admin,
    is_online=_is_online,
    languages=LANGUAGE_NAMES,
    reactions_of=_reactions_of,
    reaction_chips=_reaction_chips,
    themes=THEMES,
)


# --------------------------------------------------------------------------- #
# Phiên đăng nhập & bảo vệ route
# --------------------------------------------------------------------------- #
@app.before_request
def _load_current_user() -> Any:
    """Nạp người dùng đang đăng nhập vào ``g``, kiểm phiên còn hiệu lực, và chặn CSRF."""
    g.user = None
    if request.endpoint == "static":
        return None

    user_id = session.get("user_id")
    if user_id:
        try:
            g.user = db.get_user(user_id)
        except ValueError:  # session cũ/hỏng -> coi như chưa đăng nhập
            g.user = None
        if g.user is not None and session.get("sv") != g.user["session_version"]:
            # Phiên cũ: mật khẩu đã đổi ở nơi khác (hoặc DB vừa nâng cấp) -> đăng xuất.
            g.user = None
        if g.user is None:
            session.clear()

    if request.method in ("POST", "PUT", "PATCH", "DELETE") and not _csrf_valid():
        message = "Phiên làm việc đã hết hạn hoặc thiếu mã CSRF. Hãy tải lại trang và thử lại."
        if request.path.startswith("/api/"):
            return jsonify({"error": message}), 400
        return render_template("error.html", message=message), 400
    return None


@app.after_request
def _security_headers(response: Response) -> Response:
    """Gắn header bảo mật cho mọi phản hồi (kể cả trang lỗi và tệp tĩnh).

    CSP chỉ cho phép script từ nguồn của mình hoặc script inline có ``nonce`` khớp
    (xem ``_csp_nonce``); không có ``unsafe-inline`` cho script nên mọi handler kiểu
    ``onclick``/``onsubmit`` đều bị chặn — form dùng ``data-confirm`` + app.js.
    """
    nonce = _csp_nonce()
    response.headers.setdefault(
        "Content-Security-Policy",
        "; ".join(
            (
                "default-src 'self'",
                f"script-src 'self' 'nonce-{nonce}'",
                "style-src 'self' 'unsafe-inline'",  # theme đổi màu bằng thuộc tính style
                "img-src 'self' data: https: http:",
                "object-src 'none'",
                "base-uri 'self'",
                "form-action 'self'",
                "frame-ancestors 'none'",
            )
        ),
    )
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault(
        "Permissions-Policy", "camera=(), microphone=(), geolocation=(), payment=()"
    )
    if g.user is not None:
        # Trang có dữ liệu riêng: đừng để trình duyệt/proxy lưu lại.
        response.headers.setdefault("Cache-Control", "no-store")
    if app.config.get("SESSION_COOKIE_SECURE"):
        response.headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
    return response


@app.errorhandler(413)
def handle_payload_too_large(error: Any) -> Any:
    """Thân request vượt trần của request đó -> 413 (JSON cho ``/api/*``).

    Trần có thể được nới theo từng route (upload ảnh: :data:`IMAGE_MAX_BYTES`), nên thông
    báo đọc ``request.max_content_length`` thay vì hằng số toàn cục.
    """
    limit = request.max_content_length or MAX_CONTENT_LENGTH
    message = (
        f"Dữ liệu gửi lên quá lớn (tối đa {limit // 1024} KB). "
        "Hãy rút ngắn nội dung rồi thử lại."
    )
    if request.path.startswith("/api/"):
        return jsonify({"error": message}), 413
    return render_template("error.html", message=message), 413


def _login_redirect() -> Any:
    """Phản hồi khi chưa đăng nhập: JSON 401 cho ``/api/*``, còn lại chuyển về /login."""
    if request.path.startswith("/api/"):
        return jsonify({"error": "Bạn cần đăng nhập để tiếp tục."}), 401
    if request.method == "POST":
        flash("Hãy đăng nhập để tiếp tục.", "error")
    return redirect(url_for("login_page"))


def login_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Chỉ cho phép truy cập khi đã đăng nhập."""

    @wraps(view)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if g.user is None:
            return _login_redirect()
        return view(*args, **kwargs)

    return wrapper


def admin_required(view: Callable[..., Any]) -> Callable[..., Any]:
    """Chỉ email trong ``ADMIN_EMAILS`` (biến môi trường) được vào dashboard.

    Chưa đăng nhập thì chuyển về /login (như login_required), đã đăng nhập nhưng không
    nằm trong danh sách thì trả 403 — trang thống kê không lộ dữ liệu cho người thường.
    """

    @wraps(view)
    def wrapper(*args: Any, **kwargs: Any) -> Any:
        if g.user is None:
            return _login_redirect()
        if not _is_admin():
            return render_template(
                "error.html",
                message="Chỉ quản trị viên mới xem được trang thống kê cơ sở dữ liệu.",
            ), 403
        return view(*args, **kwargs)

    return wrapper


def _require_onboarded() -> Any:
    """Chuyển sang trang onboarding nếu người dùng chưa khai báo hồ sơ."""
    if not g.user["is_onboarded"]:
        return redirect(url_for("onboarding_page"))
    return None


def _back(default_endpoint: str) -> str:
    """Quay lại trang trước nếu referrer cùng host — chỉ lấy path + query đã lọc.

    Trả về URL nội bộ (đi qua :func:`_safe_next`) chứ không trả nguyên referrer, để không
    bao giờ redirect ra host khác dù header ``Referer`` bị giả mạo.
    """
    target = request.referrer
    if target:
        parsed = urlparse(target)
        if parsed.netloc == request.host:
            candidate = parsed.path or "/"
            if parsed.query:
                candidate = f"{candidate}?{parsed.query}"
            safe = _safe_next(candidate)
            if safe:
                return safe
    return url_for(default_endpoint)


#: Ký tự điều khiển (\x00-\x1f, \x7f): trình duyệt/proxy có thể cắt chuỗi ở đây.
_CONTROL_CHARS = frozenset(chr(code) for code in range(0x20)) | {"\x7f"}
#: Biến thể mã hoá của "\" và "//" — nếu để lọt, Location có thể thành URL ngoài.
_ENCODED_ESCAPES = ("%5c", "%2f%2f", "%5c%5c", "%00")


def _safe_next(target: str) -> str | None:
    """Trả về ``next`` nếu là đường dẫn nội bộ hợp lệ, ngược lại ``None``.

    Chặn open redirect: phải bắt đầu bằng ``/`` nhưng không phải ``//`` (protocol-relative),
    không chứa ``\\`` (trình duyệt coi như ``/``), không chứa ký tự điều khiển, không chứa
    biến thể mã hoá của ``\\``/``//``/NUL, và không có scheme/netloc.
    """
    if not target.startswith("/") or target.startswith("//"):
        return None
    lowered = target.lower()
    if "\\" in target or any(escape in lowered for escape in _ENCODED_ESCAPES):
        return None
    if any(char in _CONTROL_CHARS for char in target):
        return None
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc:
        return None
    return target


def _reply_json(row: dict[str, Any]) -> dict[str, Any] | None:
    """Thông tin tin nhắn được trả lời (None nếu đây là tin thường)."""
    if not row.get("reply_to_id"):
        return None
    return {
        "id": int(row["reply_to_id"]),
        "sender_id": int(row["reply_sender_id"]),
        "body": row.get("reply_body") or "",
        "deleted": row.get("reply_deleted_at") is not None,
        # Tin được trả lời có thể chỉ có ảnh (body rỗng) — khác hẳn "đã thu hồi".
        "has_image": row.get("reply_attachment_id") is not None,
    }


def _message_json(row: dict[str, Any]) -> dict[str, Any]:
    """Chuyển một dòng tin nhắn thành JSON (kèm chuỗi thời gian để hiển thị)."""
    created = row.get("created_at")
    return {
        "id": int(row["id"]),
        "sender_id": int(row["sender_id"]),
        "body": row["body"],
        "created_at": created.isoformat(sep=" ") if hasattr(created, "isoformat") else str(created),
        "created_at_display": created.strftime("%d/%m/%Y %H:%M")
        if hasattr(created, "strftime")
        else str(created),
        "edited": row.get("edited_at") is not None,
        "deleted": row.get("deleted_at") is not None,
        "pinned": row.get("pinned_at") is not None,
        "reply_to": _reply_json(row),
        # Ảnh đính kèm (None nếu không có); body rỗng + attachment khác "đã thu hồi".
        "attachment": _attachment_json(row),
        # Tin bị thu hồi không hiện cảm xúc (db.delete_message cũng đã xoá chúng)
        "reactions": _reactions_of(row),
    }


def _attachment_json(row: dict[str, Any]) -> dict[str, Any] | None:
    """Thông tin ảnh đính kèm của một dòng tin nhắn (``None`` nếu tin không có ảnh).

    Kèm ``width``/``height`` gốc (sau khi xoay theo EXIF) và ``display_*`` đã thu vừa
    :data:`IMAGE_DISPLAY_MAX_WIDTH` × :data:`IMAGE_DISPLAY_MAX_HEIGHT` — giao diện dùng
    ``display_*`` cho thuộc tính ``width``/``height`` của ``<img>`` để chừa chỗ trước khi ảnh
    tải xong. Ảnh cũ chưa đo kích thước thì cả bốn trường là ``None``.
    """
    if row.get("attachment_id") is None:
        return None
    width = row.get("attachment_width")
    height = row.get("attachment_height")
    display = _image_display_size(width, height)
    attachment_id = int(row["attachment_id"])
    return {
        "id": attachment_id,
        "url": f"/media/{attachment_id}",
        "mime": row.get("attachment_mime") or "",
        "bytes": int(row.get("attachment_bytes") or 0),
        "width": int(width) if width else None,
        "height": int(height) if height else None,
        "display_width": display[0] if display else None,
        "display_height": display[1] if display else None,
    }


class _ImageTooLarge(Exception):
    """Ảnh vượt trần :data:`IMAGE_MAX_BYTES` (đọc theo luồng, không tin Content-Length)."""


def _sniff_image(head: bytes) -> tuple[str, str] | None:
    """Nhận diện ảnh bằng **magic bytes**; trả ``(mime, đuôi file)`` hoặc ``None``.

    Chỉ bốn loại: PNG, JPEG, GIF, WEBP. SVG/HTML/PHP (kể cả khi đặt tên ``.png``) đều
    không khớp chữ ký nào nên bị từ chối.
    """
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", ".png"
    if head.startswith(b"\xff\xd8\xff"):
        return "image/jpeg", ".jpg"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif", ".gif"
    if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "image/webp", ".webp"
    return None


# Metadata bị bỏ trước khi ghi ảnh ra đĩa: EXIF/XMP (APP1), IPTC (APP13), chú thích (COM)
# ở JPEG; các chunk văn bản/EXIF ở PNG; EXIF/XMP ở WEBP. Nhờ vậy toạ độ GPS, thông tin
# thiết bị và ảnh thu nhỏ trong EXIF không còn nằm trong tệp phục vụ qua ``/media``.
_JPEG_DROP_MARKERS = (0xE1, 0xED, 0xFE)
_PNG_DROP_CHUNKS = (b"eXIf", b"tEXt", b"iTXt", b"zTXt", b"tIME")
_WEBP_DROP_CHUNKS = (b"EXIF", b"XMP ")


def _jpeg_exif_orientation(payload: bytes) -> tuple[int, bool] | None:
    """Đọc thẻ ``Orientation`` (0x0112) của một APP1 EXIF; trả ``(giá trị, little_endian)``.

    ``None`` khi payload không phải EXIF đọc được hoặc không có thẻ — khi đó cả khối EXIF
    bị bỏ, không giữ lại byte nào.
    """
    if not payload.startswith(b"Exif\x00\x00"):
        return None
    tiff = payload[6:]
    if len(tiff) < 8:
        return None
    if tiff[:2] == b"II":
        little = True
    elif tiff[:2] == b"MM":
        little = False
    else:
        return None
    order = "little" if little else "big"

    def u16(offset: int) -> int:
        return int.from_bytes(tiff[offset : offset + 2], order)

    def u32(offset: int) -> int:
        return int.from_bytes(tiff[offset : offset + 4], order)

    if u16(2) != 0x002A:
        return None
    ifd0 = u32(4)
    if ifd0 + 2 > len(tiff):
        return None
    count = u16(ifd0)
    if ifd0 + 2 + count * 12 > len(tiff):
        return None
    for index in range(count):
        entry = ifd0 + 2 + index * 12
        if u16(entry) != 0x0112:
            continue
        if u16(entry + 2) != 3:  # kiểu SHORT
            return None
        value = u16(entry + 8)
        # 1 = ảnh đã đúng chiều ⇒ không cần giữ thẻ nào; 2..8 phải giữ để không bị xoay sai.
        return (value, little) if 2 <= value <= 8 else None
    return None


def _jpeg_orientation_only_exif(orientation: int, little: bool) -> bytes:
    """APP1 EXIF tối giản: **chỉ** có thẻ Orientation, không GPS/thiết bị/ảnh thu nhỏ.

    Giữ Orientation để ảnh chụp dọc không bị xoay sai khi trình duyệt áp EXIF; mọi thứ
    khác của EXIF gốc bị loại bỏ hẳn khỏi tệp.
    """
    order = "little" if little else "big"

    def u16(value: int) -> bytes:
        return value.to_bytes(2, order)

    def u32(value: int) -> bytes:
        return value.to_bytes(4, order)

    entry = u16(0x0112) + u16(3) + u32(1) + u16(orientation) + b"\x00\x00"
    tiff = (b"II" if little else b"MM") + u16(0x002A) + u32(8) + u16(1) + entry + u32(0)
    return b"Exif\x00\x00" + tiff


def _strip_jpeg_metadata(data: bytes) -> bytes:
    """Bỏ APP1 (EXIF/XMP), APP13 (IPTC), COM; đổi APP1 EXIF thành bản chỉ còn Orientation.

    Không giải mã và không nén lại: dữ liệu nén sau ``SOS`` được sao nguyên. Tệp hỏng thì
    trả nguyên bản — hàm này không bao giờ làm mất ảnh.
    """
    out = bytearray(data[:2])
    pos = 2
    while pos + 1 < len(data):
        if data[pos] != 0xFF:
            return data
        marker_pos = pos + 1
        while marker_pos < len(data) and data[marker_pos] == 0xFF:
            marker_pos += 1
        if marker_pos >= len(data):
            return data
        marker = data[marker_pos]
        if marker == 0xDA:  # SOS: phần còn lại là dữ liệu nén, giữ nguyên
            out += data[pos:]
            return bytes(out)
        if marker == 0x01 or 0xD0 <= marker <= 0xD8:  # marker không có trường độ dài
            out += data[pos : marker_pos + 1]
            pos = marker_pos + 1
            continue
        if marker_pos + 3 > len(data):
            return data
        length = int.from_bytes(data[marker_pos + 1 : marker_pos + 3], "big")
        end = marker_pos + 1 + length
        if length < 2 or end > len(data):
            return data
        if marker in _JPEG_DROP_MARKERS:
            if marker == 0xE1:
                found = _jpeg_exif_orientation(bytes(data[marker_pos + 3 : end]))
                if found is not None:
                    segment = _jpeg_orientation_only_exif(*found)
                    out += b"\xff\xe1" + (len(segment) + 2).to_bytes(2, "big") + segment
        else:
            out += data[pos:end]
        pos = end
    return data


def _strip_png_metadata(data: bytes) -> bytes:
    """Bỏ chunk chữ/EXIF của PNG (``eXIf``, ``tEXt``, ``iTXt``, ``zTXt``, ``tIME``).

    Giữ nguyên các chunk ảnh và CRC của chúng; tệp hỏng/thiếu ``IEND`` thì trả nguyên bản.
    """
    out = bytearray(data[:8])
    pos = 8
    saw_iend = False
    while pos + 8 <= len(data):
        length = int.from_bytes(data[pos : pos + 4], "big")
        kind = data[pos + 4 : pos + 8]
        end = pos + 12 + length
        if end > len(data):
            return data
        if kind not in _PNG_DROP_CHUNKS:
            out += data[pos:end]
        pos = end
        if kind == b"IEND":
            saw_iend = True
            break
    if not saw_iend or pos != len(data):
        return data
    return bytes(out) if len(out) != len(data) else data


def _strip_webp_metadata(data: bytes) -> bytes:
    """Bỏ chunk ``EXIF``/``XMP `` của WEBP và xoá cờ tương ứng trong ``VP8X``.

    RIFF không có chunk nào bị bỏ thì trả nguyên bản; tệp hỏng thì trả nguyên bản.
    """
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        return data
    chunks = bytearray()
    pos = 12
    dropped = False
    while pos + 8 <= len(data):
        kind = data[pos : pos + 4]
        size = int.from_bytes(data[pos + 4 : pos + 8], "little")
        end = pos + 8 + size + (size & 1)
        if end > len(data):
            return data
        if kind in _WEBP_DROP_CHUNKS:
            dropped = True
        else:
            chunk = data[pos:end]
            if kind == b"VP8X" and len(chunk) >= 9:
                # Byte cờ của VP8X: 0x08 = có EXIF, 0x04 = có XMP.
                chunk = chunk[:8] + bytes([chunk[8] & ~0x0C]) + chunk[9:]
            chunks += chunk
        pos = end
    if not dropped or pos != len(data):
        return data
    return b"RIFF" + (len(chunks) + 4).to_bytes(4, "little") + b"WEBP" + bytes(chunks)


def _strip_image_metadata(data: bytes, ext: str) -> bytes:
    """Tước metadata (EXIF/GPS, XMP, IPTC, chú thích) trước khi ghi ảnh ra đĩa.

    JPEG giữ lại đúng thẻ Orientation ``2..8`` để ảnh chụp dọc không bị xoay sai. GIF
    (không có khối EXIF) và dữ liệu không phân tích được thì giữ nguyên. Kích thước chỉ
    giảm hoặc bằng ban đầu nên không phá trần :data:`IMAGE_MAX_BYTES`.
    """
    try:
        if ext == ".jpg":
            return _strip_jpeg_metadata(data)
        if ext == ".png":
            return _strip_png_metadata(data)
        if ext == ".webp":
            return _strip_webp_metadata(data)
    except Exception:  # phòng thủ: dọn metadata không được chặn upload
        return data
    return data


class _ImageTooManyPixels(Exception):
    """Ảnh vượt trần số điểm ảnh :data:`IMAGE_MAX_PIXELS` (chống decompression bomb)."""


# Đuôi file (suy từ magic bytes) → định dạng để Pillow ghi lại khi cần xoay ảnh.
_EXT_IMAGE_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".gif": "GIF", ".webp": "WEBP"}


def _fit_within(
    width: int | None,
    height: int | None,
    max_width: int = IMAGE_DISPLAY_MAX_WIDTH,
    max_height: int = IMAGE_DISPLAY_MAX_HEIGHT,
) -> tuple[int, int] | None:
    """Thu ảnh vừa khung ``max_width × max_height``, giữ tỉ lệ, **không phóng to**.

    Trả ``(rộng, cao)`` để hiển thị (mỗi cạnh ≥ 1 px), hoặc ``None`` khi chưa biết kích
    thước gốc (``None``/0/âm) — khi đó giao diện giữ tỉ lệ bằng CSS.

    Ví dụ: ``400×300`` giữ nguyên, ``4000×3000 → 400×300``, ``300×2000 → 45×300``,
    ``2000×300 → 400×60``, ``50×50 → 50×50``, ``1×5000 → 1×300``.
    """
    if width is None or height is None or width < 1 or height < 1:
        return None
    scale = min(max_width / width, max_height / height, 1.0)
    return max(1, round(width * scale)), max(1, round(height * scale))


def _image_display_size(width: Any, height: Any) -> tuple[int, int] | None:
    """Kích thước hiển thị từ hai giá trị ``width``/``height``; ``None`` khi chưa biết."""
    if width is None or height is None:
        return None
    try:
        return _fit_within(int(width), int(height))
    except (TypeError, ValueError):
        return None


# Jinja dùng hàm này trong macro ``message_bubble``; đăng ký ngay sau định nghĩa vì khối
# ``app.jinja_env.globals.update(...)`` phía trên chạy trước khi hàm này tồn tại.
app.jinja_env.globals["image_display_size"] = _image_display_size


def _open_image_header(data: bytes) -> Any | None:
    """Mở ảnh bằng Pillow để đọc **header** (chưa giải mã điểm ảnh); ``None`` nếu không đọc được.

    Ảnh chỉ có chữ ký + đệm (như trong test) rơi vào nhánh ``None``: vẫn được lưu như trước.
    """
    try:
        with warnings.catch_warnings():
            # Pillow đọc cả EXIF ngay khi mở ảnh: EXIF hỏng sinh "Corrupt EXIF data" (UserWarning).
            # Ta tự xử lý (tước metadata, coi như không xoay) nên không cần cảnh báo này.
            warnings.simplefilter("ignore", UserWarning)
            return Image.open(io.BytesIO(data))
    except (UnidentifiedImageError, OSError, ValueError):
        return None


def _image_orientation(image: Any) -> int:
    """Giá trị thẻ EXIF ``Orientation`` (1..8); ``1`` khi không có hoặc không đọc được.

    EXIF hỏng làm Pillow phát ``UserWarning: Corrupt EXIF data`` — ở đây ta chủ động bỏ qua
    cảnh báo đó (kết quả vẫn là "coi như không xoay") và metadata hỏng sẽ bị tước như mọi
    metadata khác.
    """
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            value = int(image.getexif().get(0x0112, 1) or 1)
    except (AttributeError, TypeError, ValueError, OSError):
        return 1
    return value if 1 <= value <= 8 else 1


def _save_rotated_image(image: Any, ext: str) -> bytes:
    """Ghi lại ảnh **sau khi xoay**, không kèm EXIF/XMP/IPTC (chỉ giữ ICC để màu không lệch).

    Chỉ ảnh có EXIF Orientation ≠ 1 mới đi qua đây (ảnh chụp điện thoại): phải xoay điểm ảnh
    TRƯỚC khi bỏ EXIF, nếu không ảnh hiện nằm ngang. Ảnh thường vẫn đi đường tước metadata
    không giải mã/nén lại.
    """
    options: dict[str, Any] = {"format": _EXT_IMAGE_FORMATS.get(ext, "PNG")}
    if options["format"] in ("JPEG", "WEBP"):
        # Nén lại một lần ở chất lượng cao: 95 (Pillow mặc định cho WebP là 80 — quá thấp).
        options["quality"] = 95
    icc = getattr(image, "info", {}).get("icc_profile")
    if icc:
        options["icc_profile"] = icc
    buffer = io.BytesIO()
    image.save(buffer, **options)
    return buffer.getvalue()


def _process_image(data: bytes, ext: str) -> tuple[bytes, int | None, int | None]:
    """Chuẩn hoá ảnh trước khi lưu: xoay theo EXIF Orientation, tước metadata, đo kích thước.

    Trả ``(dữ liệu, rộng, cao)``; kích thước là **sau khi xoay** và ``None`` khi không đọc
    được header (ảnh chỉ có chữ ký — vẫn lưu nguyên bản như trước).

    Raises:
        _ImageTooManyPixels: Ảnh vượt trần :data:`IMAGE_MAX_PIXELS`.
    """
    try:
        image = _open_image_header(data)
    except Image.DecompressionBombError:
        raise _ImageTooManyPixels from None
    if image is None:
        return _strip_image_metadata(data, ext), None, None

    width, height = image.size
    if width * height > IMAGE_MAX_PIXELS:
        raise _ImageTooManyPixels
    orientation = _image_orientation(image)
    animated = bool(getattr(image, "is_animated", False))
    if orientation != 1 and not animated:
        rotated = None
        try:
            rotated = ImageOps.exif_transpose(image)
        except (OSError, ValueError):  # ảnh hỏng giữa chừng: bỏ xoay, vẫn tước metadata
            rotated = None
        if rotated is not None and rotated is not image:
            data = _save_rotated_image(rotated, ext)
            width, height = rotated.size
        else:
            data = _strip_image_metadata(data, ext)
    else:
        # Không có Orientation cần áp (hoặc ảnh động): giữ nguyên dữ liệu nén, chỉ tước metadata.
        data = _strip_image_metadata(data, ext)
    return data, width, height


def _upload_root() -> Path:
    """Thư mục gốc lưu ảnh: ``UPLOAD_DIR`` hoặc ``<repo>/instance/uploads`` (ngoài static)."""
    raw = os.getenv("UPLOAD_DIR") or str(Path(app.root_path) / "instance" / "uploads")
    root = Path(raw).expanduser().resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def _read_image_bytes(stream: Any) -> bytes:
    """Đọc toàn bộ ảnh theo luồng, trần :data:`IMAGE_MAX_BYTES` (không tin ``Content-Length``).

    Tách khỏi phần ghi tệp để còn kiểm hạn mức dung lượng **trước khi** ghi ra đĩa.

    Raises:
        _ImageTooLarge: Dữ liệu vượt trần.
    """
    data = stream.read(IMAGE_MAX_BYTES + 1)
    if len(data) > IMAGE_MAX_BYTES:
        raise _ImageTooLarge
    return data


def _image_quota_bytes() -> int:
    """Trần TỔNG dung lượng ảnh của một người, đọc ``IMAGE_QUOTA_MB`` (mặc định 100 MB)."""
    raw = (os.getenv("IMAGE_QUOTA_MB") or "").strip()
    if not raw:
        return IMAGE_QUOTA_BYTES
    try:
        megabytes = int(raw)
    except ValueError:
        return IMAGE_QUOTA_BYTES
    return max(0, megabytes) * 1024 * 1024


def _store_image(data: bytes, ext: str) -> tuple[str, int]:
    """Ghi ảnh (đã đọc sẵn) vào ``<root>/<YYYY>/<MM>/<uuid4>.<ext>``; trả ``(storage_name, số byte)``.

    Tên file do **server** sinh (không dùng tên client gửi, không có ``..``).
    """
    now = datetime.now()
    storage_name = f"{now:%Y}/{now:%m}/{secrets.token_hex(16)}{ext}"
    target = _upload_root() / storage_name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return storage_name, len(data)


def _remove_stored_image(storage_name: str | None) -> None:
    """Xoá file ảnh (best-effort): lỗi dọn dẹp không được làm hỏng request.

    Không bao giờ xoá ngoài ``_upload_root`` dù ``storage_name`` trong DB bị sửa tay.
    """
    if not storage_name:
        return
    try:
        root = _upload_root()
        target = (root / storage_name).resolve()
        if target.is_relative_to(root):
            target.unlink(missing_ok=True)
    except OSError:  # pragma: no cover — quyền/đĩa hỏng: chỉ cảnh báo
        logging.getLogger(__name__).warning("Không xoá được ảnh %r", storage_name)


def _profile_form(user: dict[str, Any]) -> dict[str, str]:
    """Dữ liệu hồ sơ để đổ vào form (None -> chuỗi rỗng)."""
    fields = (
        "full_name",
        "bio",
        "location",
        "native_language",
        "learning_language",
        "profile_pic",
    )
    return {field: str(user.get(field) or "") for field in fields}


# --------------------------------------------------------------------------- #
# Đăng ký / đăng nhập / đăng xuất
# --------------------------------------------------------------------------- #
@app.get("/signup")
def signup_page():
    """Form đăng ký."""
    if g.user:
        return redirect(url_for("home_page"))
    return render_template("signup.html", form={})


@app.post("/signup")
def signup_submit():
    """Tạo tài khoản mới rồi đưa sang trang onboarding."""
    if g.user:
        return redirect(url_for("home_page"))

    if (limited := _limited(f"signup:{_client_ip()}", SIGNUP_LIMIT, SIGNUP_WINDOW_SECONDS)):
        return limited

    form = {
        "full_name": (request.form.get("full_name") or "").strip(),
        "email": (request.form.get("email") or "").strip(),
    }
    password = request.form.get("password") or ""
    password2 = request.form.get("password2") or ""

    try:
        db.reject_nul(password, "Mật khẩu")
        if password != password2:
            raise ValueError("Mật khẩu nhập lại không khớp.")
        if len(password) < db.PASSWORD_MIN_LEN:
            raise ValueError(f"Mật khẩu phải có ít nhất {db.PASSWORD_MIN_LEN} ký tự.")
        if len(password) > db.PASSWORD_MAX_LEN:
            raise ValueError(f"Mật khẩu tối đa {db.PASSWORD_MAX_LEN} ký tự.")
        user_id = db.create_user(form["email"], generate_password_hash(password), form["full_name"])
    except ValueError as e:
        return render_template("signup.html", form=form, error=str(e)), 400

    session.clear()
    session["user_id"] = user_id
    session["sv"] = 0  # tài khoản mới: users.session_version mặc định 0
    flash("Đăng ký thành công. Hãy hoàn thiện hồ sơ của bạn.", "success")
    return redirect(url_for("onboarding_page"))


@app.get("/login")
def login_page():
    """Form đăng nhập."""
    if g.user:
        return redirect(url_for("home_page"))
    return render_template("login.html", form={})


# --------------------------------------------------------------------------- #
# Giới hạn tần suất (ratelimit.py — một cơ chế duy nhất cho cả app)
# --------------------------------------------------------------------------- #
def _client_ip() -> str:
    """IP của client.

    Sau reverse proxy, ``remote_addr`` là IP của proxy: bật ``ProxyFix`` (xem README) để
    lấy IP thật từ ``X-Forwarded-For`` — nếu không, mọi người dùng chung một khoá IP.
    """
    return request.remote_addr or ""


def _rate_limit_response(retry: int, message: str) -> Any:
    """429 kèm ``Retry-After``: JSON cho ``/api/*``, trang lỗi cho phần còn lại."""
    if request.path.startswith("/api/"):
        response = make_response(jsonify({"error": message}), 429)
    else:
        response = make_response(render_template("error.html", message=message), 429)
    response.headers["Retry-After"] = str(max(1, int(retry)))
    return response


def _too_many_requests(retry: int) -> Any:
    """Thông báo dùng chung khi vượt giới hạn tần suất."""
    return _rate_limit_response(
        retry, "Bạn đã thao tác quá nhiều lần. Hãy thử lại sau ít phút."
    )


def _limited(key: str, limit: int, window: float) -> Any:
    """Ghi nhận một lần gọi; trả về phản hồi 429 nếu đã vượt giới hạn, ngược lại ``None``."""
    ok, retry = LIMITER.hit(key, limit, window)
    if ok:
        return None
    return _too_many_requests(retry)


def _login_attempt_keys(email: str) -> tuple[str, str]:
    """Khoá đếm lần đăng nhập sai: theo cặp (IP, email) và theo riêng IP."""
    ip = _client_ip()
    return f"login:{ip}:{email.strip().lower()}", f"login-ip:{ip}"


def _password_cannot_match(password: str) -> bool:
    """Mật khẩu nhập vào chắc chắn không khớp mật khẩu đã lưu → từ chối trước khi băm.

    Lý do: ``check_password_hash`` bỏ qua ký tự NUL ở cuối (``"đúng\\x00"`` vẫn khớp), và
    mật khẩu lưu trong DB luôn ≤ ``PASSWORD_MAX_LEN`` nên băm chuỗi dài hơn là việc vô ích.
    """
    if len(password) > db.PASSWORD_MAX_LEN:
        return True
    try:
        db.reject_nul(password, "Mật khẩu")
    except ValueError:
        return True
    return False


@app.post("/login")
def login_submit():
    """Kiểm tra email/mật khẩu và mở phiên đăng nhập."""
    email = (request.form.get("email") or "").strip()
    password = request.form.get("password") or ""

    key_email, key_ip = _login_attempt_keys(email)
    ok_email, retry_email = LIMITER.allow(key_email, LOGIN_ATTEMPTS_PER_KEY, LOGIN_WINDOW_SECONDS)
    ok_ip, retry_ip = LIMITER.allow(key_ip, LOGIN_ATTEMPTS_PER_IP, LOGIN_WINDOW_SECONDS)
    if not (ok_email and ok_ip):
        # Đang bị chặn thì mật khẩu đúng cũng không qua được (chặn dò mật khẩu).
        return _too_many_requests(max(retry_email, retry_ip))

    try:
        user = db.get_user_by_email(email) if email else None
    except ValueError:
        user = None

    if _password_cannot_match(password):
        # Mật khẩu chắc chắn sai: không băm (chuỗi khổng lồ/NUL) — vẫn tính là một lần sai.
        LIMITER.record(key_email, LOGIN_WINDOW_SECONDS)
        LIMITER.record(key_ip, LOGIN_WINDOW_SECONDS)
        flash("Email hoặc mật khẩu không đúng.", "error")
        return render_template("login.html", form={"email": email}), 401

    # Email không tồn tại thì vẫn băm một hash giả: thời gian phản hồi không lộ email nào có thật.
    matched = check_password_hash(user["password_hash"] if user else _DUMMY_HASH, password)
    if user is None or not matched:
        LIMITER.record(key_email, LOGIN_WINDOW_SECONDS)
        LIMITER.record(key_ip, LOGIN_WINDOW_SECONDS)
        flash("Email hoặc mật khẩu không đúng.", "error")
        return render_template("login.html", form={"email": email}), 401

    LIMITER.clear(key_email)  # đăng nhập đúng -> xoá bộ đếm của cặp (IP, email) này
    session.clear()
    session["user_id"] = user["id"]
    session["sv"] = int(user["session_version"])
    db.touch_last_seen(user["id"])
    flash(f"Xin chào {user['full_name']}!", "success")

    target = request.args.get("next") or request.form.get("next") or ""
    next_url = _safe_next(target)
    if next_url:
        return redirect(next_url)
    if user["is_onboarded"]:
        return redirect(url_for("home_page"))
    return redirect(url_for("onboarding_page"))


@app.post("/logout")
@login_required
def logout():
    """Đóng phiên đăng nhập (ngắt luôn socket đang mở của người này)."""
    if g.user is not None:
        realtime.disconnect_user(g.user["id"])
    session.clear()
    flash("Đã đăng xuất.", "success")
    return redirect(url_for("login_page"))


# --------------------------------------------------------------------------- #
# Hồ sơ (onboarding & sửa hồ sơ)
# --------------------------------------------------------------------------- #
def _save_profile(template: str, mode: str, redirect_to: str) -> Any:
    """Đọc form hồ sơ, kiểm tra và lưu; lỗi thì hiện lại form."""
    form = {
        "full_name": (request.form.get("full_name") or "").strip(),
        "bio": (request.form.get("bio") or "").strip(),
        "location": (request.form.get("location") or "").strip(),
        "native_language": (request.form.get("native_language") or "").strip(),
        "learning_language": (request.form.get("learning_language") or "").strip(),
        "profile_pic": (request.form.get("profile_pic") or "").strip(),
    }

    try:
        if not form["full_name"]:
            raise ValueError("Họ và tên không được để trống.")
        if not form["native_language"]:
            raise ValueError("Hãy chọn ngôn ngữ bản xứ của bạn.")
        if not form["learning_language"]:
            raise ValueError("Hãy chọn ngôn ngữ bạn đang học.")
        for field, label in (
            ("native_language", "Ngôn ngữ bản xứ"),
            ("learning_language", "Ngôn ngữ đang học"),
        ):
            if form[field] not in LANGUAGE_NAMES:
                raise ValueError(f"{label} không hợp lệ: {form[field]!r}.")
        if form["native_language"] == form["learning_language"]:
            raise ValueError("Ngôn ngữ đang học phải khác ngôn ngữ bản xứ.")
        if form["profile_pic"] and not form["profile_pic"].startswith(("http://", "https://")):
            raise ValueError("Ảnh đại diện phải là đường dẫn http:// hoặc https://.")

        db.save_onboarding(
            g.user["id"],
            full_name=form["full_name"],
            bio=form["bio"],
            location=form["location"],
            native_language=form["native_language"],
            learning_language=form["learning_language"],
            profile_pic=form["profile_pic"],
        )
    except ValueError as e:
        return render_template(template, mode=mode, form=form, error=str(e)), 400

    db.touch_last_seen(g.user["id"])
    flash("Đã lưu hồ sơ.", "success")
    return redirect(redirect_to)


@app.get("/onboarding")
@login_required
def onboarding_page():
    """Trang khai báo hồ sơ sau khi đăng ký."""
    return render_template("onboarding.html", mode="onboarding", form=_profile_form(g.user))


@app.post("/onboarding")
@login_required
def onboarding_submit():
    """Lưu hồ sơ lần đầu (bật is_onboarded)."""
    return _save_profile("onboarding.html", "onboarding", url_for("home_page"))


@app.get("/profile")
@login_required
def profile_page():
    """Trang xem/sửa hồ sơ."""
    return render_template("onboarding.html", mode="profile", form=_profile_form(g.user))


@app.post("/profile")
@login_required
def profile_submit():
    """Lưu hồ sơ đã sửa."""
    return _save_profile("onboarding.html", "profile", url_for("profile_page"))


# --------------------------------------------------------------------------- #
# Trang chủ / bạn bè / thông báo
# --------------------------------------------------------------------------- #
@app.get("/")
@login_required
def home_page():
    """Trang chủ: bạn bè hiện có + gợi ý người học mới."""
    if (resp := _require_onboarded()):
        return resp
    db.touch_last_seen(g.user["id"])
    friends = db.get_friends(g.user["id"])
    recommended = db.get_recommended_users(g.user["id"], limit=RECOMMEND_LIMIT)
    return render_template("home.html", friends=friends, recommended=recommended)


@app.get("/inbox")
@login_required
def inbox_page():
    """Hộp thư: các hội thoại đã có tin nhắn, kèm tin cuối và số chưa đọc."""
    if (resp := _require_onboarded()):
        return resp
    db.touch_last_seen(g.user["id"])
    return render_template(
        "inbox.html",
        conversations=db.get_conversations(g.user["id"], limit=20),
        unread_total=db.count_unread(g.user["id"]),
    )


@app.get("/friends")
@login_required
def friends_page():
    """Danh sách bạn bè."""
    if (resp := _require_onboarded()):
        return resp
    return render_template("friends.html", friends=db.get_friends(g.user["id"]))


@app.get("/search")
@login_required
def search_page():
    """Tìm người dùng theo tên hoặc nơi ở (không tìm theo email), 12 kết quả mỗi trang."""
    if (resp := _require_onboarded()):
        return resp
    if (limited := _limited(f"search:{g.user['id']}", SEARCH_LIMIT, SEARCH_WINDOW_SECONDS)):
        return limited

    query = (request.args.get("q") or "").strip()
    try:
        page = _int_param("page", default=1)
    except ValueError:
        page = 1
    page = max(1, min(SEARCH_MAX_PAGE, page or 1))

    users: list[dict[str, Any]] = []
    has_more = False
    error = None
    if query:
        try:
            result = db.search_users(g.user["id"], query, page, per_page=SEARCH_PAGE_SIZE)
        except ValueError as e:
            error = str(e)
        else:
            users = result["users"]
            has_more = bool(result["has_more"])
            page = int(result["page"])

    return render_template(
        "search.html",
        query=query,
        users=users,
        has_more=has_more,
        page=page,
        error=error,
    )


@app.get("/notifications")
@login_required
def notifications_page():
    """Lời mời kết bạn đang chờ + thông báo được chấp nhận."""
    if (resp := _require_onboarded()):
        return resp
    return render_template(
        "notifications.html",
        incoming=db.get_incoming_requests(g.user["id"]),
        outgoing=db.get_outgoing_requests(g.user["id"]),
        accepted=db.get_accepted_requests(g.user["id"]),
    )


# --------------------------------------------------------------------------- #
# Kết bạn
# --------------------------------------------------------------------------- #
@app.post("/friend-request/<int:user_id>")
@login_required
def send_friend_request(user_id: int):
    """Gửi lời mời kết bạn cho một người dùng."""
    if (resp := _require_onboarded()):
        return resp
    if (limited := _limited(f"invite:{g.user['id']}", INVITE_LIMIT, INVITE_WINDOW_SECONDS)):
        return limited
    try:
        db.send_friend_request(g.user["id"], user_id)
    except ValueError as e:
        flash(str(e), "error")
    else:
        realtime.broadcast_badge(user_id, pending=db.count_pending_requests(user_id))
        flash("Đã gửi lời mời kết bạn.", "success")
    return redirect(_back("home_page"))


@app.post("/friend-request/<int:request_id>/accept")
@login_required
def accept_friend_request(request_id: int):
    """Chấp nhận lời mời kết bạn (chỉ người nhận)."""
    if db.accept_friend_request(g.user["id"], request_id):
        realtime.broadcast_badge(g.user["id"], pending=db.count_pending_requests(g.user["id"]))
        flash("Đã chấp nhận lời mời kết bạn.", "success")
    else:
        flash("Không tìm thấy lời mời đang chờ để chấp nhận.", "error")
    return redirect(_back("notifications_page"))


@app.post("/friend-request/<int:request_id>/reject")
@login_required
def reject_friend_request(request_id: int):
    """Từ chối lời mời kết bạn (chỉ người nhận)."""
    if db.reject_friend_request(g.user["id"], request_id):
        realtime.broadcast_badge(g.user["id"], pending=db.count_pending_requests(g.user["id"]))
        flash("Đã từ chối lời mời kết bạn.", "success")
    else:
        flash("Không tìm thấy lời mời đang chờ để từ chối.", "error")
    return redirect(_back("notifications_page"))


@app.post("/friends/<int:peer_id>/remove")
@login_required
def remove_friend(peer_id: int):
    """Huỷ kết bạn với một người (tin nhắn cũ vẫn nằm trong DB)."""
    if db.remove_friend(g.user["id"], peer_id):
        flash("Đã huỷ kết bạn.", "success")
    else:
        flash("Hai người chưa phải bạn bè.", "error")
    return redirect(_back("friends_page"))


@app.post("/users/<int:user_id>/block")
@login_required
def block_user(user_id: int):
    """Chặn một người: huỷ kết bạn, ẩn khỏi gợi ý/tìm kiếm và hộp thư của MÌNH.

    Người bị chặn không biết mình bị chặn (lời mời kết bạn trả cùng một thông báo chung).
    """
    if (resp := _require_onboarded()):
        return resp
    if (limited := _limited(f"write:{g.user['id']}", WRITE_LIMIT, WRITE_WINDOW_SECONDS)):
        return limited
    try:
        blocked = db.block_user(g.user["id"], user_id)
    except ValueError as e:
        flash(str(e), "error")
    else:
        if blocked:
            # Đá hai bên khỏi room WebSocket: người bị chặn không được thấy tin mới nữa.
            realtime.close_conversation(g.user["id"], user_id)
            # Tin của người vừa chặn không còn được tính là chưa đọc.
            realtime.broadcast_badge(g.user["id"], unread=db.count_unread(g.user["id"]))
        flash("Đã chặn người dùng này." if blocked else "Người dùng này đã bị chặn.", "success")
    return redirect(_back("friends_page"))


@app.post("/users/<int:user_id>/unblock")
@login_required
def unblock_user(user_id: int):
    """Bỏ chặn một người (không tự kết bạn lại)."""
    if (resp := _require_onboarded()):
        return resp
    if (limited := _limited(f"write:{g.user['id']}", WRITE_LIMIT, WRITE_WINDOW_SECONDS)):
        return limited
    try:
        removed = db.unblock_user(g.user["id"], user_id)
    except ValueError as e:
        flash(str(e), "error")
    else:
        if removed:
            realtime.broadcast_badge(g.user["id"], unread=db.count_unread(g.user["id"]))
        flash("Đã bỏ chặn." if removed else "Người này không nằm trong danh sách chặn.", "success")
    return redirect(_back("blocked_page"))


@app.get("/blocked")
@login_required
def blocked_page():
    """Danh sách người mình đã chặn, kèm nút bỏ chặn."""
    if (resp := _require_onboarded()):
        return resp
    return render_template("blocked.html", users=db.get_blocked_users(g.user["id"]))


@app.get("/password")
@login_required
def password_page():
    """Trang đổi mật khẩu."""
    return render_template("password.html")


@app.post("/password")
@login_required
def password_submit():
    """Kiểm tra mật khẩu hiện tại rồi lưu hash mật khẩu mới.

    Đổi thành công thì tăng ``users.session_version``: mọi phiên khác bị đăng xuất, còn
    phiên đang đổi nhận version mới (nếu không chính nó cũng bị văng ra).
    """
    current = request.form.get("current_password") or ""
    new = request.form.get("new_password") or ""
    confirm = request.form.get("confirm_password") or ""

    key = f"password:{g.user['id']}"
    ok, retry = LIMITER.allow(key, PASSWORD_FAIL_LIMIT, PASSWORD_WINDOW_SECONDS)
    if not ok:
        return _too_many_requests(retry)

    stored = db.get_password_hash(g.user["id"])
    try:
        db.reject_nul(current, "Mật khẩu hiện tại")
        db.reject_nul(new, "Mật khẩu mới")
        if stored is None or not check_password_hash(stored, current):
            raise ValueError("Mật khẩu hiện tại không đúng.")
        if new != confirm:
            raise ValueError("Mật khẩu nhập lại không khớp.")
        if len(new) < db.PASSWORD_MIN_LEN:
            raise ValueError(f"Mật khẩu mới phải có ít nhất {db.PASSWORD_MIN_LEN} ký tự.")
        if len(new) > db.PASSWORD_MAX_LEN:
            raise ValueError(f"Mật khẩu mới tối đa {db.PASSWORD_MAX_LEN} ký tự.")
        if check_password_hash(stored, new):
            raise ValueError("Mật khẩu mới phải khác mật khẩu hiện tại.")
        new_version = db.update_password(g.user["id"], generate_password_hash(new))
    except ValueError as e:
        LIMITER.record(key, PASSWORD_WINDOW_SECONDS)  # chỉ đếm lần sai
        return render_template("password.html", error=str(e)), 400

    LIMITER.clear(key)
    session["sv"] = int(new_version)
    # session_version vừa tăng: mọi socket đang mở cũng phải đăng xuất như phiên HTTP.
    realtime.disconnect_user(g.user["id"])
    flash("Đã đổi mật khẩu. Hãy dùng mật khẩu mới ở lần đăng nhập sau.", "success")
    return redirect(url_for("password_page"))


# --------------------------------------------------------------------------- #
# Chat
# --------------------------------------------------------------------------- #
def _friend_or_none(user_id: int, peer_id: int) -> dict[str, Any] | None:
    """Hồ sơ người bạn nếu hai người đang là bạn bè, ngược lại ``None``.

    Dùng chung cho route HTTP (qua :func:`_require_friend`) và sự kiện WebSocket — sự kiện
    socket không có ``g.user`` nên phải nhận ``user_id`` tường minh. Chặn người khác cũng
    làm mất quan hệ bạn bè (``db.block_user`` xoá lời mời đã chấp nhận), nên hàm này đồng
    thời là phép kiểm "không bị chặn".
    """
    peer = db.get_user(peer_id)
    if peer is None:
        return None
    relation = db.get_friend_request_between(user_id, peer_id)
    if relation is None or relation["status"] != "accepted":
        return None
    return peer


class ApiResult(NamedTuple):
    """Kết quả của một thao tác JSON: dùng chung cho route HTTP và sự kiện WebSocket.

    ``app.realtime`` gọi đúng các hàm ``_api_*`` này rồi biến ``ApiResult`` thành sự kiện
    socket, nên quyền/hạn mức/kiểm tra kiểu chỉ tồn tại ở một chỗ.
    """

    status: int
    payload: dict[str, Any]
    headers: dict[str, str] = {}


def _ok_result(payload: dict[str, Any], status: int = 200) -> ApiResult:
    return ApiResult(status, payload)


def _error_result(message: str, status: int = 400) -> ApiResult:
    return ApiResult(status, {"error": message})


def _forbidden_result() -> ApiResult:
    """403 như :func:`_forbidden` nhưng ở dạng :class:`ApiResult`."""
    return _error_result("Bạn chỉ có thể nhắn tin với người đã kết bạn.", status=403)


def _limit_result(key: str, limit: int, window: float) -> ApiResult | None:
    """Như :func:`_limited` nhưng trả :class:`ApiResult` để socket cũng dùng được.

    429 kèm ``Retry-After`` y hệt HTTP (route HTTP dựng lại header từ ``headers``).
    """
    ok, retry = LIMITER.hit(key, limit, window)
    if ok:
        return None
    return ApiResult(
        429,
        {"error": "Bạn đã thao tác quá nhiều lần. Hãy thử lại sau ít phút."},
        {"Retry-After": str(max(1, int(retry)))},
    )


def _as_response(result: ApiResult) -> Any:
    """Phản hồi HTTP từ một :class:`ApiResult` (giữ nguyên mã trạng thái và header)."""
    return jsonify(result.payload), result.status, result.headers


def _require_friend(peer_id: int) -> dict[str, Any] | None:
    """Trả về hồ sơ người bạn, hoặc None nếu không phải bạn bè."""
    return _friend_or_none(g.user["id"], peer_id)


def _int_param(name: str, default: int = 0) -> int:
    """Đọc tham số số nguyên từ query string (thiếu = default)."""
    raw = (request.args.get(name) or "").strip()
    if raw == "":
        return default
    try:
        value = int(raw)
    except ValueError as e:
        raise ValueError(f"{name} phải là số nguyên, nhận {raw!r}.") from e
    if value < 0:
        raise ValueError(f"{name} không được âm.")
    return value


def _json_object() -> dict[str, Any]:
    """Thân request dạng object JSON; thân khác kiểu (mảng, chuỗi, số) coi như rỗng.

    ``request.get_json`` trả về ``None`` khi thiếu/sai JSON, nhưng trả về nguyên giá trị
    khi JSON hợp lệ mà không phải object — dùng thẳng ``.get()`` trên đó sẽ nổ 500.
    """
    payload = request.get_json(silent=True)
    return payload if isinstance(payload, dict) else {}


def _text_field(payload: dict[str, Any], name: str) -> str:
    """Đọc một trường văn bản trong thân JSON, đã cắt khoảng trắng hai đầu.

    Thiếu trường hoặc ``null`` → chuỗi rỗng (route tự báo "không được để trống").

    Raises:
        ValueError: Giá trị không phải chuỗi (số, mảng, object). Trước đây ``str()`` ép
            `{"body": [1, 2]}` thành ``"[1, 2]"`` nên vẫn ghi vào MySQL.
    """
    value = payload.get(name)
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError(f"{name} phải là chuỗi, nhận {type(value).__name__}.")
    return value.strip()


def _optional_int_field(payload: dict[str, Any], name: str) -> int | None:
    """Đọc một trường id tuỳ chọn trong thân JSON; ``null``/``0`` nghĩa là không có.

    Chỉ nhận số nguyên thật: ``true``/``1.5``/``"1"``/``1e999`` (vô cực) là 400 — trước đây
    ``int()`` ép chúng thành 1 (và ``int(inf)`` ném OverflowError → 500).

    Raises:
        ValueError: Giá trị không phải số nguyên, hoặc là số âm.
    """
    value = payload.get(name)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{name} phải là số nguyên, nhận {type(value).__name__}.")
    if value == 0:
        return None
    if value < 0:
        raise ValueError(f"{name} phải là số nguyên dương, nhận {value}.")
    return value


@app.get("/chat/<int:peer_id>")
@login_required
def chat_page(peer_id: int):
    """Cửa sổ chat: phân trang, tìm kiếm, đánh dấu đã đọc, trạng thái online/đang nhập."""
    if (resp := _require_onboarded()):
        return resp
    peer = _require_friend(peer_id)
    if peer is None:
        flash("Bạn chỉ có thể nhắn tin với người đã kết bạn.", "error")
        return redirect(url_for("friends_page"))

    search = (request.args.get("q") or "").strip()[:100]
    try:
        before = _int_param("before")
    except ValueError as e:
        flash(str(e), "error")
        return redirect(url_for("chat_page", peer_id=peer_id))

    # Lấy dư 1 dòng để biết còn tin cũ hơn hay không
    rows = db.fetch_messages(
        g.user["id"], peer_id, limit=CHAT_PAGE_SIZE + 1, before_id=before, query=search or None
    )
    has_more = len(rows) > CHAT_PAGE_SIZE
    messages = rows[-CHAT_PAGE_SIZE:] if has_more else rows
    if not search:
        db.mark_read(g.user["id"], peer_id)  # mở hội thoại = đã đọc
    db.touch_last_seen(g.user["id"])

    return render_template(
        "chat.html",
        peer=peer,
        messages=messages,
        last_id=messages[-1]["id"] if messages else 0,
        first_id=messages[0]["id"] if messages else 0,
        has_more=has_more,
        search=search,
        total=db.count_messages(g.user["id"], peer_id),
        pinned=db.get_pinned(g.user["id"], peer_id),
        peer_last_read=db.get_peer_last_read(g.user["id"], peer_id),
        peer_typing=db.is_typing(peer_id, g.user["id"]),
        peer_online=_is_online(peer),
        reaction_emojis=db.VALID_REACTIONS,
    )


@app.get("/api/messages/<int:peer_id>")
@login_required
def api_messages(peer_id: int):
    """JSON cho trang chat: tin mới, tin cũ hơn, trạng thái đang nhập/đã xem.

    Mỗi lần poll chỉ dùng tối đa 3 truy vấn: presence (chỉ ghi khi đã cũ hơn 30 giây),
    một truy vấn gộp hồ sơ người bạn + quan hệ + trạng thái đọc/đang nhập, và một truy
    vấn gộp tin nhắn mới với 20 tin gần nhất (để hai bên thấy tin vừa sửa hoặc thu hồi).
    """
    search = (request.args.get("q") or "").strip()[:100]
    try:
        context = db.get_chat_context(g.user["id"], peer_id)
        if context is None:
            return _as_response(_forbidden_result())
        messages, recent, pinned = db.fetch_poll_batch(
            g.user["id"],
            peer_id,
            after_id=_int_param("after"),
            before_id=_int_param("before"),
            limit=CHAT_PAGE_SIZE,
            recent_limit=RECENT_SYNC,
            query=search or None,
        )
    except ValueError as e:
        return jsonify({"error": str(e)}), 400

    _touch_presence(g.user)  # chỉ ghi khi last_seen_at đã cũ hơn 30 giây
    return jsonify(
        {
            "messages": [_message_json(row) for row in messages],
            "recent": [_message_json(row) for row in recent],
            "pinned": [_message_json(row) for row in pinned],
            "peer_typing": bool(context["peer_typing"]),
            "peer_online": _is_online(context),
            "peer_last_read_id": int(context["peer_last_read_id"]),
            "has_more": len(messages) >= CHAT_PAGE_SIZE,
        }
    )


def _api_send(user_id: int, peer_id: int, payload: dict[str, Any]) -> ApiResult:
    """Gửi một tin nhắn: quyền, hạn mức, kiểm tra kiểu — dùng chung HTTP và WebSocket."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    if (limited := _limit_result(f"send:{user_id}", SEND_LIMIT, SEND_WINDOW_SECONDS)):
        return limited

    try:
        body = _text_field(payload, "body")
        reply_to_id = _optional_int_field(payload, "reply_to")
        message_id = db.send_message(user_id, peer_id, body, reply_to_id=reply_to_id)
    except (TypeError, ValueError) as e:
        return _error_result(str(e))

    db.touch_last_seen(user_id)
    created = db.get_message(message_id)
    payload = {"status": "success", "message": _message_json(created)}
    realtime.broadcast_message_new(user_id, peer_id, payload["message"])
    realtime.broadcast_badge(peer_id, unread=db.count_unread(peer_id))
    return _ok_result(payload, status=201)


def _api_send_image(
    user_id: int, peer_id: int, upload: Any, reply_to: Any = None
) -> ApiResult:
    """Nhận một ảnh (multipart): kiểm magic bytes -> chuẩn hoá ảnh -> ghi file -> ghi DB -> phát realtime.

    Chỉ nhận png/jpeg/webp/gif theo **nội dung**. Trước khi ghi, :func:`_process_image` xoay
    theo EXIF Orientation (ảnh chụp điện thoại), tước metadata (EXIF/GPS, XMP, IPTC, chú thích)
    và đo kích thước **sau khi xoay**; ảnh quá nhiều điểm ảnh bị từ chối (400). Nếu ghi file
    xong mà DB lỗi thì file vừa ghi bị xoá rồi mới ném lỗi ra ngoài (không để rác trên đĩa).
    """
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    if (limited := _limit_result(f"upload:{user_id}", UPLOAD_LIMIT, UPLOAD_WINDOW_SECONDS)):
        return limited
    if upload is None or not getattr(upload, "filename", ""):
        return _error_result("Thiếu tệp ảnh (trường 'image').")

    head = upload.stream.read(16)
    upload.stream.seek(0)
    sniffed = _sniff_image(head)
    if sniffed is None:
        return _error_result("Tệp không phải ảnh png/jpeg/webp/gif hợp lệ.")
    mime, ext = sniffed

    try:
        reply_to_id = None if reply_to in (None, "") else int(reply_to)
    except (TypeError, ValueError):
        return _error_result("reply_to phải là số nguyên.")

    try:
        data = _read_image_bytes(upload.stream)
    except _ImageTooLarge:
        return _error_result(
            f"Ảnh quá lớn (tối đa {IMAGE_MAX_BYTES // (1024 * 1024)} MB).", status=413
        )

    try:
        data, width, height = _process_image(data, ext)
    except _ImageTooManyPixels:
        return _error_result(
            f"Ảnh quá nhiều điểm ảnh (tối đa {IMAGE_MAX_PIXELS // 1_000_000} megapixel).",
            status=400,
        )

    quota = _image_quota_bytes()
    if db.image_storage_bytes(user_id) + len(data) > quota:
        return _error_result(
            f"Bạn đã dùng hết dung lượng ảnh ({quota // (1024 * 1024)} MB). "
            "Hãy thu hồi bớt ảnh cũ rồi thử lại.",
            status=413,
        )

    storage_name, byte_size = _store_image(data, ext)

    try:
        message_id = db.send_image_message(
            user_id, peer_id, storage_name, mime, byte_size, reply_to_id,
            width=width, height=height,
        )
    except BaseException:
        _remove_stored_image(storage_name)  # DB lỗi -> không để file mồ côi
        raise

    db.touch_last_seen(user_id)
    payload = {"status": "success", "message": _message_json(db.get_message(message_id))}
    realtime.broadcast_message_new(user_id, peer_id, payload["message"])
    realtime.broadcast_badge(peer_id, unread=db.count_unread(peer_id))
    return _ok_result(payload, status=201)


@app.post("/api/messages/<int:peer_id>/image")
@login_required
def api_send_image(peer_id: int):
    """JSON gửi một ảnh (multipart, trường ``image``; CSRF gửi bằng header)."""
    # Chỉ route này được nới trần; mọi route khác giữ MAX_CONTENT_LENGTH 256 KB.
    # Client phải gửi ``X-CSRF-Token`` bằng header: hook CSRF đọc header trước nên không
    # parse multipart ở trần cũ.
    request.max_content_length = IMAGE_MAX_BYTES
    return _as_response(
        _api_send_image(
            g.user["id"], peer_id, request.files.get("image"), request.form.get("reply_to")
        )
    )


@app.get("/media/<int:attachment_id>")
@login_required
def message_image(attachment_id: int):
    """Phục vụ ảnh đính kèm: chỉ hai người trong hội thoại, và chỉ khi còn là bạn bè.

    Trả **404** cho mọi trường hợp không có quyền (không lộ ảnh có tồn tại hay không),
    kể cả khi tin đã bị thu hồi hoặc một bên đã chặn bên kia.
    """
    row = db.get_attachment(attachment_id)
    user_id = g.user["id"]
    if row is None or row.get("deleted_at") is not None:
        abort(404)
    if user_id not in (row["user_a_id"], row["user_b_id"]):
        abort(404)
    peer_id = row["user_b_id"] if user_id == row["user_a_id"] else row["user_a_id"]
    if _friend_or_none(user_id, peer_id) is None:  # đã huỷ kết bạn hoặc bị chặn
        abort(404)

    root = _upload_root()
    target = (root / str(row["storage_name"])).resolve()
    if not target.is_relative_to(root) or not target.is_file():
        abort(404)

    response = send_file(target, mimetype=str(row["mime"]), conditional=False, max_age=0)
    # Không cho trình duyệt coi ảnh là tài liệu có thể chạy script; không cache.
    response.headers["Content-Security-Policy"] = "default-src 'none'"
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    suffix = Path(str(row["storage_name"])).suffix
    response.headers["Content-Disposition"] = f'inline; filename="image{suffix}"'
    return response


@app.post("/api/messages/<int:peer_id>")
@login_required
def api_send_message(peer_id: int):
    """JSON gửi một tin nhắn (có thể kèm ``reply_to`` là id tin được trả lời)."""
    return _as_response(_api_send(g.user["id"], peer_id, _json_object()))


def _api_edit(user_id: int, peer_id: int, message_id: int, payload: dict[str, Any]) -> ApiResult:
    """Sửa nội dung tin nhắn của chính mình (dùng chung HTTP và WebSocket)."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    if (limited := _limit_result(f"write:{user_id}", WRITE_LIMIT, WRITE_WINDOW_SECONDS)):
        return limited

    try:
        body = _text_field(payload, "body")
        updated = db.edit_message(user_id, peer_id, message_id, body)
    except (TypeError, ValueError) as e:
        return _error_result(str(e))
    if not updated:
        return _error_result("Không tìm thấy tin nhắn của bạn để sửa.", status=404)

    payload = {"status": "success", "message": _message_json(db.get_message(message_id))}
    realtime.broadcast_message_update(user_id, peer_id, payload["message"])
    return _ok_result(payload)


@app.patch("/api/messages/<int:peer_id>/<int:message_id>")
@login_required
def api_edit_message(peer_id: int, message_id: int):
    """JSON sửa nội dung tin nhắn của chính mình."""
    return _as_response(_api_edit(g.user["id"], peer_id, message_id, _json_object()))


def _api_recall(user_id: int, peer_id: int, message_id: int) -> ApiResult:
    """Thu hồi tin nhắn của chính mình (xoá mềm, nội dung bị xoá)."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    if (limited := _limit_result(f"write:{user_id}", WRITE_LIMIT, WRITE_WINDOW_SECONDS)):
        return limited

    revoked, storage_name = db.revoke_message(user_id, peer_id, message_id)
    if not revoked:
        return _error_result("Không tìm thấy tin nhắn của bạn để thu hồi.", status=404)
    _remove_stored_image(storage_name)  # dọn file ảnh ngay, không để truy cập lại

    payload = {
        "status": "success",
        "message": _message_json(db.get_message(message_id)),
        "pinned": [_message_json(row) for row in db.get_pinned(user_id, peer_id)],
    }
    realtime.broadcast_message_update(user_id, peer_id, payload["message"], payload["pinned"])
    return _ok_result(payload)


@app.delete("/api/messages/<int:peer_id>/<int:message_id>")
@login_required
def api_delete_message(peer_id: int, message_id: int):
    """JSON thu hồi tin nhắn của chính mình (xoá mềm, nội dung bị xoá)."""
    return _as_response(_api_recall(g.user["id"], peer_id, message_id))


def _api_pin(user_id: int, peer_id: int, message_id: int, pinned: bool) -> ApiResult:
    """Ghim/bỏ ghim một tin: trả JSON tin nhắn + danh sách ghim của hội thoại."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    if (limited := _limit_result(f"write:{user_id}", WRITE_LIMIT, WRITE_WINDOW_SECONDS)):
        return limited
    try:
        changed = db.set_pinned(user_id, peer_id, message_id, pinned)
    except ValueError as e:
        return _error_result(str(e))
    if not changed:
        return _error_result("Không tìm thấy tin nhắn này trong hội thoại.", status=404)
    payload = {
        "status": "success",
        "message": _message_json(db.get_message(message_id)),
        "pinned": [_message_json(row) for row in db.get_pinned(user_id, peer_id)],
    }
    realtime.broadcast_message_update(user_id, peer_id, payload["message"], payload["pinned"])
    return _ok_result(payload)


@app.post("/api/messages/<int:peer_id>/<int:message_id>/pin")
@login_required
def api_pin_message(peer_id: int, message_id: int):
    """JSON ghim một tin trong hội thoại (tối đa :data:`PIN_LIMIT` tin mỗi hội thoại)."""
    return _as_response(_api_pin(g.user["id"], peer_id, message_id, True))


@app.delete("/api/messages/<int:peer_id>/<int:message_id>/pin")
@login_required
def api_unpin_message(peer_id: int, message_id: int):
    """JSON bỏ ghim một tin trong hội thoại (bỏ tin chưa ghim vẫn là 200)."""
    return _as_response(_api_pin(g.user["id"], peer_id, message_id, False))


def _api_set_reaction(
    user_id: int, peer_id: int, message_id: int, payload: dict[str, Any]
) -> ApiResult:
    """Thả (hoặc đổi) cảm xúc của mình cho một tin — như ``PUT /reaction``."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()

    try:
        if db.set_reaction(user_id, peer_id, message_id, payload.get("emoji")) is None:
            return _error_result("Không tìm thấy tin nhắn này trong hội thoại.", status=404)
    except ValueError as e:
        return _error_result(str(e))

    payload_out = {"status": "success", "message": _message_json(db.get_message(message_id))}
    realtime.broadcast_message_update(user_id, peer_id, payload_out["message"])
    return _ok_result(payload_out)


@app.put("/api/messages/<int:peer_id>/<int:message_id>/reaction")
@login_required
def api_set_reaction(peer_id: int, message_id: int):
    """JSON thả (hoặc đổi) cảm xúc của mình cho một tin nhắn trong hội thoại."""
    return _as_response(_api_set_reaction(g.user["id"], peer_id, message_id, _json_object()))


def _api_remove_reaction(user_id: int, peer_id: int, message_id: int) -> ApiResult:
    """Bỏ cảm xúc của mình khỏi một tin — như ``DELETE /reaction``."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()

    try:
        if db.remove_reaction(user_id, peer_id, message_id) is None:
            return _error_result("Không tìm thấy tin nhắn này trong hội thoại.", status=404)
    except ValueError as e:
        return _error_result(str(e))

    payload_out = {"status": "success", "message": _message_json(db.get_message(message_id))}
    realtime.broadcast_message_update(user_id, peer_id, payload_out["message"])
    return _ok_result(payload_out)


@app.delete("/api/messages/<int:peer_id>/<int:message_id>/reaction")
@login_required
def api_remove_reaction(peer_id: int, message_id: int):
    """JSON bỏ cảm xúc của mình khỏi một tin nhắn (bỏ khi chưa thả cũng trả về 200)."""
    return _as_response(_api_remove_reaction(g.user["id"], peer_id, message_id))


def _api_read(user_id: int, peer_id: int) -> ApiResult:
    """Đánh dấu đã đọc hội thoại (route HTTP và sự kiện socket ``read``)."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    last_read_id = db.mark_read(user_id, peer_id)
    realtime.broadcast_read(user_id, peer_id, last_read_id)
    # Tab khác của chính người vừa đọc cũng phải mất số chưa đọc ngay.
    realtime.broadcast_badge(user_id, unread=db.count_unread(user_id))
    return _ok_result({"status": "success", "last_read_id": last_read_id})


@app.post("/api/messages/<int:peer_id>/read")
@login_required
def api_mark_read(peer_id: int):
    """JSON đánh dấu đã đọc hội thoại (gọi sau khi nhận tin mới)."""
    return _as_response(_api_read(g.user["id"], peer_id))


def _api_typing(user_id: int, peer_id: int) -> ApiResult:
    """Báo cho người kia biết mình đang nhập tin."""
    if _friend_or_none(user_id, peer_id) is None:
        return _forbidden_result()
    db.set_typing(user_id, peer_id)
    realtime.broadcast_typing(user_id, peer_id)
    return _ok_result({"status": "success"})


@app.post("/api/typing/<int:peer_id>")
@login_required
def api_typing(peer_id: int):
    """JSON báo cho người kia biết mình đang nhập tin."""
    return _as_response(_api_typing(g.user["id"], peer_id))


def _api_presence(user_id: int) -> ApiResult:
    """Nhịp tim giữ trạng thái 'đang hoạt động' chính xác."""
    db.touch_last_seen(user_id)
    realtime.broadcast_presence(user_id)
    return _ok_result({"status": "success"})


@app.post("/api/presence")
@login_required
def api_presence():
    """JSON heartbeat giữ trạng thái 'đang hoạt động' chính xác."""
    return _as_response(_api_presence(g.user["id"]))


@app.get("/api/notifications/count")
@login_required
def api_notification_count():
    """JSON số lời mời đang chờ + số tin chưa đọc (badge trên navbar tự cập nhật)."""
    return jsonify(
        {
            "pending": db.count_pending_requests(g.user["id"]),
            "unread": db.count_unread(g.user["id"]),
        }
    )


# --------------------------------------------------------------------------- #
# Dashboard quản trị CSDL
# --------------------------------------------------------------------------- #
def _png(fig: Any) -> str:
    """Chuyển figure matplotlib thành chuỗi base64 để nhúng thẳng vào HTML."""
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _summary(df: pd.DataFrame, overview: dict[str, Any]) -> dict[str, Any]:
    """Các chỉ số hiển thị trên thẻ số liệu của dashboard."""
    total_requests = int(overview.get("total_requests") or 0)
    accepted = int(overview.get("accepted_requests") or 0)
    return {
        "total_users": int(overview.get("total_users") or 0),
        "onboarded_users": int(overview.get("onboarded_users") or 0),
        "total_messages": int(overview.get("total_messages") or 0),
        "recalled_messages": int(overview.get("recalled_messages") or 0),
        "messages_in_range": len(df),
        "pending_requests": int(overview.get("pending_requests") or 0),
        "accepted_requests": accepted,
        "accept_rate": round(100 * accepted / total_requests, 1) if total_requests else 0.0,
        "active_senders": int(overview.get("active_senders") or 0),
        "messages_7d": int(overview.get("messages_7d") or 0),
        "avg_messages_per_pair": overview.get("avg_messages_per_pair") or 0,
    }


def _daily_chart(df: pd.DataFrame) -> str:
    """Biểu đồ cột: số tin nhắn theo từng ngày."""
    daily = df.assign(ngay=pd.to_datetime(df["created_at"]).dt.date).groupby("ngay").size()
    fig, ax = plt.subplots(figsize=(7.5, 3.0), dpi=110)
    daily.plot(kind="bar", ax=ax, color="#2563eb")
    ax.set_xlabel("Ngày")
    ax.set_ylabel("Số tin nhắn")
    ax.tick_params(axis="x", rotation=45)
    return _png(fig)


def _top_senders_chart(df: pd.DataFrame, top: int = 5) -> str:
    """Biểu đồ cột ngang: những người gửi nhiều tin nhắn nhất."""
    counts = df.groupby("sender_name").size().sort_values(ascending=True).tail(top)
    fig, ax = plt.subplots(figsize=(7.5, 3.0), dpi=110)
    counts.plot(kind="barh", ax=ax, color="#16a34a")
    ax.set_xlabel("Số tin nhắn")
    return _png(fig)


@app.get("/dashboard")
@admin_required
def dashboard():
    """Bảng điều khiển CSDL: thẻ số liệu, biểu đồ, kích thước bảng, tin gần đây đã che nội dung.

    Chỉ email trong ``ADMIN_EMAILS`` vào được. Trang **không** hiển thị nội dung tin nhắn:
    chỉ độ dài, dạng “[nội dung riêng tư · N ký tự]” (``body`` không được SELECT khỏi MySQL).
    Khoảng lọc tối đa :data:`CHART_MAX_DAYS` ngày để một request không phải kéo cả bảng.
    """
    today = date.today()
    default_start = today - timedelta(days=CHART_DAYS - 1)
    start = request.args.get("start_date") or default_start.isoformat()
    end = request.args.get("end_date") or today.isoformat()

    try:
        start_day = date.fromisoformat(start)
        end_day = date.fromisoformat(end)
        if end_day < start_day:
            raise ValueError("ngày kết thúc trước ngày bắt đầu")
        if (end_day - start_day).days + 1 > CHART_MAX_DAYS:
            raise ValueError(f"khoảng ngày tối đa {CHART_MAX_DAYS} ngày")
        df = db.fetch_messages_between(start, end, with_body=False)
        date_error = None
    except ValueError as e:
        date_error = str(e)
        start, end = default_start.isoformat(), today.isoformat()
        df = db.fetch_messages_between(start, end, with_body=False)

    charts: dict[str, str] = {}
    if not df.empty:
        charts["daily"] = _daily_chart(df)
        charts["senders"] = _top_senders_chart(df)

    # Bảng chỉ gồm số liệu tổng hợp theo người gửi — không có nội dung tin nhắn nào
    total = len(df)
    rows = [
        {"sender_name": name, "count": int(count), "share": round(100 * count / total, 1)}
        for name, count in df.groupby("sender_name").size().sort_values(ascending=False).items()
    ] if total else []

    # 10 tin gần nhất: chỉ người gửi, thời điểm và ĐỘ DÀI nội dung (nội dung bị thay bằng
    # chuỗi che); body không hề được đọc lên khỏi MySQL.
    recent: list[dict[str, Any]] = []
    if total and "body_len" in df.columns:
        latest = df.sort_values("created_at", ascending=False).head(10)
        recent = [
            {
                "sender_name": row.sender_name,
                "created_at": row.created_at,
                "body_len": int(row.body_len or 0),
            }
            for row in latest.itertuples()
        ]

    return render_template(
        "dashboard.html",
        summary=_summary(df, db.fetch_overview()),
        charts=charts,
        rows=rows,
        recent=recent,
        tables=db.fetch_table_sizes(),
        start=start,
        end=end,
        date_error=date_error,
        has_data=not df.empty,
    )


# --------------------------------------------------------------------------- #
# Xử lý lỗi
# --------------------------------------------------------------------------- #
@app.errorhandler(db.DatabaseConnectionError)
def handle_db_error(error: db.DatabaseConnectionError):
    """MySQL chưa bật / sai cấu hình -> trả 503 với thông báo tiếng Việt."""
    if request.path.startswith("/api/"):
        return jsonify({"error": error.message}), 503
    return render_template("error.html", db_help=True, message=error.message), 503


if __name__ == "__main__":
    # socketio.run dùng chính server werkzeug (chế độ threading) — cùng cổng với HTTP.
    realtime.socketio.run(
        app,
        host=os.getenv("FLASK_HOST", "127.0.0.1"),
        port=int(os.getenv("FLASK_PORT", "5000")),
        debug=DEBUG_MODE,
        allow_unsafe_werkzeug=True,
    )
