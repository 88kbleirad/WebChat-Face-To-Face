"""WebChat AI — đề tài: "Xây dựng WebChat AI sử dụng Flask và kết nối CSDL MySQL".

Điểm vào của website:

- ``GET  /``             : trang chat (Flask + Jinja2).
- ``POST /api/chat``     : API chat JSON — gọi LLM rồi ghi log vào MySQL.
- ``POST /api/session``  : mở cuộc trò chuyện mới (xoá session_id hiện tại).
- ``GET  /dashboard``    : thống kê token / độ trễ / băng thông từ bảng api_logs.

Chạy: ``python app.py`` rồi mở http://127.0.0.1:5000
"""
from __future__ import annotations

import base64
import io
import os
import uuid
from datetime import date, timedelta

import matplotlib

matplotlib.use("Agg")  # vẽ biểu đồ phía server, không cần màn hình
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from flask import Flask, jsonify, render_template, request, session  # noqa: E402

import db  # noqa: E402
import llm  # noqa: E402

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("FLASK_SECRET_KEY", "doi-secret-key-nay-trong-file-env")

HISTORY_LIMIT = 20  # số tin nhắn cũ gửi kèm cho mô hình
TABLE_LIMIT = 50  # số dòng log hiển thị trên dashboard
CHART_DAYS = 7  # khoảng ngày mặc định của dashboard


# --------------------------------------------------------------------------- #
# Phiên hội thoại
# --------------------------------------------------------------------------- #
def _session_id() -> str:
    """Trả về session_id của trình duyệt hiện tại, tạo mới nếu chưa có."""
    if "session_id" not in session:
        session["session_id"] = uuid.uuid4().hex  # 32 ký tự, khớp VARCHAR(64)
    return session["session_id"]


# --------------------------------------------------------------------------- #
# Trang chat
# --------------------------------------------------------------------------- #
@app.get("/")
def chat_page():
    """Trang chat; hiển thị lại các tin nhắn cũ của phiên hiện tại."""
    session_id = _session_id()
    history = db.fetch_conversations(session_id, limit=200)
    return render_template("chat.html", history=history, session_id=session_id)


@app.post("/api/chat")
def api_chat():
    """Nhận tin nhắn, gọi mô hình, ghi log user/assistant và số liệu API."""
    session_id = _session_id()
    payload = request.get_json(silent=True) or {}
    message = str(payload.get("message") or "").strip()

    if not message:
        return jsonify({"error": "Tin nhắn không được để trống."}), 400
    if len(message.encode("utf-8")) > db.MAX_TEXT_BYTES:
        return jsonify({"error": f"Tin nhắn quá dài (tối đa {db.MAX_TEXT_BYTES} byte)."}), 400

    # 1) Lấy lịch sử TRƯỚC khi ghi tin nhắn mới, tránh trùng lượt hiện tại.
    previous = db.fetch_conversations(session_id, limit=HISTORY_LIMIT)
    history = [{"role": row["role"], "content": row["message"]} for row in previous]

    # 2) Ghi tin nhắn người dùng.
    db.log_chat(session_id, "user", message)

    # 3) Gọi mô hình (llm.generate không raise; lỗi nằm trong result.status).
    result = llm.generate(message, history=history)

    # 4) Ghi log sử dụng API ngay cả khi lỗi -> dashboard thấy được tỉ lệ lỗi.
    db.log_api_usage(
        session_id=session_id,
        provider=result.provider,
        model_name=result.model,
        prompt_tokens=result.prompt_tokens,
        completion_tokens=result.completion_tokens,
        latency_ms=result.latency_ms,
        request_size_bytes=result.request_bytes,
        response_size_bytes=result.response_bytes,
        status=result.status,
        error_message=result.error_message,
    )

    usage = {
        "provider": result.provider,
        "model": result.model,
        "prompt_tokens": result.prompt_tokens,
        "completion_tokens": result.completion_tokens,
        "total_tokens": result.total_tokens,
        "latency_ms": result.latency_ms,
        "request_size_bytes": result.request_bytes,
        "response_size_bytes": result.response_bytes,
    }

    if result.status != "success":
        return (
            jsonify(
                {
                    "status": "error",
                    "reply": None,
                    "error": result.error_message,
                    "usage": usage,
                }
            ),
            502,
        )

    # 5) Ghi câu trả lời của mô hình vào bảng conversations.
    db.log_chat(session_id, "assistant", result.text)
    return jsonify({"status": "success", "reply": result.text, "usage": usage})


@app.post("/api/session")
def api_new_session():
    """Mở cuộc trò chuyện mới: đổi session_id (lịch sử cũ vẫn còn trong MySQL)."""
    session["session_id"] = uuid.uuid4().hex
    return jsonify({"session_id": session["session_id"]})


# --------------------------------------------------------------------------- #
# Dashboard giám sát
# --------------------------------------------------------------------------- #
def _png(fig) -> str:
    """Chuyển figure matplotlib thành chuỗi base64 để nhúng thẳng vào HTML."""
    buffer = io.BytesIO()
    fig.savefig(buffer, format="png", bbox_inches="tight")
    plt.close(fig)
    return base64.b64encode(buffer.getvalue()).decode("ascii")


def _summary(df: pd.DataFrame) -> dict[str, float]:
    """Các chỉ số tổng hợp hiển thị trên thẻ số liệu."""
    total = len(df)
    errors = int((df["status"] == "error").sum()) if total else 0
    return {
        "total_requests": total,
        "success_requests": total - errors,
        "error_requests": errors,
        "total_tokens": int(df["total_tokens"].sum()) if total else 0,
        "avg_latency_ms": round(float(df["latency_ms"].mean()), 1) if total else 0.0,
        "total_bytes": int(df["request_size_bytes"].sum() + df["response_size_bytes"].sum())
        if total
        else 0,
    }


def _tokens_chart(df: pd.DataFrame) -> str:
    """Biểu đồ cột chồng: prompt/completion token theo từng ngày."""
    daily = (
        df.assign(ngay=pd.to_datetime(df["created_at"]).dt.date)
        .groupby("ngay")[["prompt_tokens", "completion_tokens"]]
        .sum()
    )
    fig, ax = plt.subplots(figsize=(7.5, 3.0), dpi=110)
    daily.plot(kind="bar", stacked=True, ax=ax, color=["#2563eb", "#16a34a"])
    ax.set_xlabel("Ngày")
    ax.set_ylabel("Token")
    ax.legend(["Prompt", "Completion"])
    ax.tick_params(axis="x", rotation=45)
    return _png(fig)


def _latency_chart(df: pd.DataFrame) -> str:
    """Biểu đồ cột ngang: độ trễ trung bình theo từng model."""
    by_model = df.groupby("model_name")["latency_ms"].mean().sort_values(ascending=True)
    fig, ax = plt.subplots(figsize=(7.5, 3.0), dpi=110)
    by_model.plot(kind="barh", ax=ax, color="#f59e0b")
    ax.set_xlabel("Độ trễ trung bình (ms)")
    return _png(fig)


@app.get("/dashboard")
def dashboard():
    """Bảng điều khiển: lọc theo khoảng ngày, thẻ số liệu, biểu đồ, bảng log."""
    today = date.today()
    default_start = today - timedelta(days=CHART_DAYS - 1)
    start = request.args.get("start_date") or default_start.isoformat()
    end = request.args.get("end_date") or today.isoformat()

    try:
        df = db.fetch_usage_data(start, end)
        date_error = None
    except ValueError as e:
        date_error = str(e)
        start, end = default_start.isoformat(), today.isoformat()
        df = db.fetch_usage_data(start, end)

    charts: dict[str, str] = {}
    if not df.empty:
        if df["created_at"].notna().any():
            charts["tokens"] = _tokens_chart(df)
        if df["model_name"].notna().any():
            charts["latency"] = _latency_chart(df)

    rows = [
        {
            "created_at": row["created_at"].strftime("%d/%m/%Y %H:%M:%S")
            if hasattr(row["created_at"], "strftime")
            else str(row["created_at"]),
            "provider": row["provider"],
            "model_name": row["model_name"],
            "total_tokens": row["total_tokens"],
            "latency_ms": row["latency_ms"],
            "size_kb": round(
                (row["request_size_bytes"] + row["response_size_bytes"]) / 1024, 2
            ),
            "status": row["status"],
        }
        for row in df.head(TABLE_LIMIT).to_dict("records")
    ]

    return render_template(
        "dashboard.html",
        summary=_summary(df),
        charts=charts,
        rows=rows,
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
    return render_template("error.html", message=error.message), 503


if __name__ == "__main__":
    app.run(
        host=os.getenv("FLASK_HOST", "127.0.0.1"),
        port=int(os.getenv("FLASK_PORT", "5000")),
        debug=os.getenv("FLASK_DEBUG", "1") == "1",
    )
