"""Kiểm thử nhanh tầng database.

Chèn 1 bản ghi mẫu vào mỗi bảng (conversations, api_logs),
đọc lại qua fetch_usage_data() và in DataFrame ra console.

Chạy:
    python test_db.py
"""
from db import fetch_usage_data, log_api_usage, log_chat


def main() -> None:
    session_id = "test-session-001"

    # 1. Chèn 1 bản ghi mẫu vào bảng conversations
    log_chat(session_id, "user", "Xin chào, tôi đang kiểm thử tầng database.")
    print(f"[OK] Đã chèn 1 bản ghi vào bảng conversations (session_id={session_id})")

    # 2. Chèn bản ghi mẫu vào bảng api_logs
    log_api_usage(
        session_id=session_id,
        provider="openai",
        model_name="gpt-4o-mini",
        prompt_tokens=120,
        completion_tokens=80,
        latency_ms=850,
        request_size_bytes=4300,
        response_size_bytes=2100,
        status="success",
    )
    print("[OK] Đã chèn 1 bản ghi vào bảng api_logs")

    # 3. Đọc lại dữ liệu từ api_logs
    df = fetch_usage_data()
    print("\n=== Dữ liệu từ bảng api_logs ===")
    print(df.to_string(index=False))
    print(f"\nTổng số dòng trong api_logs: {len(df)}")


if __name__ == "__main__":
    main()
