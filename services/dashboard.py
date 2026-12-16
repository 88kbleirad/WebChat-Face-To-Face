"""Số liệu tổng hợp và biểu đồ cho trang quản trị ``/dashboard``.

Ranh giới trách nhiệm: module này chỉ biến **dữ liệu đã đọc sẵn** (pandas DataFrame + dict
overview của ``db``) thành số liệu và ảnh PNG base64. Route ``/dashboard`` giữ phần HTTP
(kiểm tra quyền admin, đọc ``request.args``, render template); nhờ tách như vậy, công thức số
liệu kiểm thử được mà không cần trình duyệt, và đổi thư viện biểu đồ không đụng tới route.

``matplotlib.use("Agg")`` phải chạy trước khi nhập ``pyplot`` (không có màn hình trên server).
"""

from __future__ import annotations

import base64
import io
from typing import Any

import matplotlib

matplotlib.use("Agg")  # vẽ biểu đồ phía server, không cần màn hình
import matplotlib.pyplot as plt  # noqa: E402
import pandas as pd  # noqa: E402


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


def sender_counts(df: pd.DataFrame) -> pd.Series:
    """Số tin theo **người gửi**, nhiều nhất trước.

    Nhóm theo ``sender_label`` (duy nhất theo ``sender_id``) chứ KHÔNG theo ``sender_name``:
    hai tài khoản trùng họ tên vẫn là hai mục riêng — thống kê giữ đúng danh tính người dùng.
    """
    return df.groupby("sender_label").size().sort_values(ascending=False)


def top_sender_counts(df: pd.DataFrame, top: int = 5) -> pd.Series:
    """``top`` người gửi nhiều tin nhất, xếp tăng dần để vẽ biểu đồ cột ngang."""
    return sender_counts(df).head(top).sort_values(ascending=True)


def _top_senders_chart(df: pd.DataFrame, top: int = 5) -> str:
    """Biểu đồ cột ngang: những người gửi nhiều tin nhắn nhất."""
    counts = top_sender_counts(df, top)
    fig, ax = plt.subplots(figsize=(7.5, 3.0), dpi=110)
    counts.plot(kind="barh", ax=ax, color="#16a34a")
    ax.set_xlabel("Số tin nhắn")
    return _png(fig)
