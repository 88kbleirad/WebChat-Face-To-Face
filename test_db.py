"""Kiểm thử nhanh tầng database (chạy tay).

Tạo 2 người dùng, kết bạn, gửi tin nhắn + trả lời, đánh dấu đã đọc, báo "đang nhập",
rồi in hộp thư và thống kê ra console.

Chạy:
    python test_db.py
"""
from db import (
    accept_friend_request,
    count_unread,
    create_user,
    fetch_overview,
    fetch_table_sizes,
    get_conversations,
    get_user_by_email,
    is_typing,
    mark_read,
    save_onboarding,
    send_friend_request,
    send_message,
    set_typing,
)


def main() -> None:
    email_a = "an@example.com"
    email_b = "binh@example.com"

    if get_user_by_email(email_a) is None:
        create_user(email_a, "hash-gia-lap", "Nguyễn Văn An")
        print(f"[OK] Đã tạo người dùng {email_a}")
    if get_user_by_email(email_b) is None:
        create_user(email_b, "hash-gia-lap", "Trần Thị Bình")
        print(f"[OK] Đã tạo người dùng {email_b}")

    an = get_user_by_email(email_a)
    binh = get_user_by_email(email_b)
    assert an and binh

    save_onboarding(
        an["id"], full_name=an["full_name"], native_language="Vietnamese",
        learning_language="English", location="Đà Nẵng",
    )
    save_onboarding(
        binh["id"], full_name=binh["full_name"], native_language="English",
        learning_language="Vietnamese", location="Hà Nội",
    )
    print("[OK] Đã lưu hồ sơ (users.is_onboarded = 1)")

    request_id = send_friend_request(an["id"], binh["id"])
    print(f"[OK] An đã gửi lời mời kết bạn (friend_requests.id={request_id})")
    print(f"[OK] Bình chấp nhận lời mời: {accept_friend_request(binh['id'], request_id)}")

    message_id = send_message(an["id"], binh["id"], "Chào Bình, cùng luyện tiếng Anh nhé!")
    reply_id = send_message(binh["id"], an["id"], "Đồng ý luôn!", reply_to_id=message_id)
    print(f"[OK] Đã gửi tin nhắn (messages.id={message_id}) và tin trả lời (id={reply_id})")

    print(f"[OK] Bình đã đọc tới tin id={mark_read(binh['id'], an['id'])} "
          f"(chat_states) — An còn {count_unread(an['id'])} tin chưa đọc")

    set_typing(an["id"], binh["id"])
    print(f"[OK] An đang nhập? {is_typing(an['id'], binh['id'])} (typing_state)")

    print("\n=== Hộp thư của Bình (bảng messages + chat_states) ===")
    for conversation in get_conversations(binh["id"]):
        print(f"- {conversation['full_name']}: “{conversation['last_body']}” "
              f"({conversation['last_at']}) chưa đọc = {conversation['unread']}")

    print("\n=== Thống kê tổng quan ===")
    for key, value in fetch_overview().items():
        print(f"{key:24} = {value}")

    print("\n=== Kích thước các bảng ===")
    for table in fetch_table_sizes():
        print(f"{table['table_name']:18} rows={table['table_rows']:>6}  {table['total_kb']:>7.1f} KB")


if __name__ == "__main__":
    main()
