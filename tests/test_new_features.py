"""Test ba tính năng mới: chặn người dùng, tìm người dùng, ghim tin nhắn.

Mỗi ca ứng với một yêu cầu trong đề bài (mục B và D). Các lỗ hổng tương ứng đã được đo
ĐỎ trên mã HEAD trước khi làm (xem báo cáo), nên đây là test hồi quy.
"""

import re
import threading
from urllib.parse import quote

import pytest
from conftest import be_friends, count_rows, make_user

import app as webapp
import db

CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
PASSWORD = "matkhau123"
BLOCKED_MESSAGE = db.BLOCKED_REQUEST_MESSAGE


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


def _csrf(client, path="/login"):
    match = CSRF_RE.search(client.get(path).get_data(as_text=True))
    assert match, f"không tìm thấy CSRF token khi mở {path}"
    return match.group(1)


def _login(client, email="an@example.com", password=PASSWORD):
    token = _csrf(client)
    return client.post("/login", data={"email": email, "password": password, "csrf_token": token})


def _pair():
    an = make_user("an@example.com", "Nguyễn Văn An")
    binh = make_user("binh@example.com", "Trần Thị Bình")
    be_friends(an["id"], binh["id"])
    return an, binh


def _post_form(client, path, user_id, token_path="home_page"):
    token = _csrf(client, path if path.startswith("/blocked") else f"/chat/{user_id}")
    return client.post(path, data={"csrf_token": token})


# --------------------------------------------------------------------------- #
# B1 — chặn người dùng
# --------------------------------------------------------------------------- #
def test_block_is_idempotent_and_cuts_the_friendship():
    an, binh = _pair()
    message_id = db.send_message(an["id"], binh["id"], "tin cũ")

    assert db.block_user(an["id"], binh["id"]) is True
    assert db.block_user(an["id"], binh["id"]) is False  # đã chặn rồi
    assert db.is_blocked_between(an["id"], binh["id"]) is True
    assert db.is_blocked_between(binh["id"], an["id"]) is True  # cả hai chiều
    assert db.get_friend_request_between(an["id"], binh["id"]) is None
    # tin nhắn cũ được giữ nguyên
    assert db.get_message(message_id)["body"] == "tin cũ"

    assert db.unblock_user(an["id"], binh["id"]) is True
    assert db.unblock_user(an["id"], binh["id"]) is False
    assert db.is_blocked_between(an["id"], binh["id"]) is False


def test_block_rejects_self_and_unknown_user():
    an = make_user("an@example.com", "An")
    with pytest.raises(ValueError):
        db.block_user(an["id"], an["id"])
    with pytest.raises(ValueError):
        db.block_user(an["id"], 999999)


def test_invites_are_refused_in_both_directions_with_the_same_message():
    an, binh = _pair()
    db.block_user(an["id"], binh["id"])

    with pytest.raises(ValueError) as blocker_side:
        db.send_friend_request(an["id"], binh["id"])
    with pytest.raises(ValueError) as blocked_side:
        db.send_friend_request(binh["id"], an["id"])

    assert str(blocker_side.value) == BLOCKED_MESSAGE
    assert str(blocked_side.value) == BLOCKED_MESSAGE  # không lộ ai chặn ai


def test_block_hides_suggestions_search_and_inbox_for_the_blocker():
    an = make_user("an@example.com", "An")
    binh = make_user("binh@example.com", "Trần Thị Bình")
    be_friends(an["id"], binh["id"])
    db.send_message(binh["id"], an["id"], "tin chưa đọc")
    assert db.count_unread(an["id"]) == 1

    db.block_user(an["id"], binh["id"])

    assert [u["id"] for u in db.get_recommended_users(an["id"], limit=50)] == []
    assert db.search_users(an["id"], "Bình", 1)["users"] == []
    assert db.get_conversations(an["id"]) == []
    assert db.count_unread(an["id"]) == 0
    # người bị chặn vẫn thấy hộp thư của mình
    assert [c["peer_id"] for c in db.get_conversations(binh["id"])] == [an["id"]]


def test_blocked_person_gets_403_on_every_chat_api(client):
    an, binh = _pair()
    message_id = db.send_message(an["id"], binh["id"], "tin")
    db.block_user(an["id"], binh["id"])

    _login(client, "binh@example.com")
    token = _csrf(client, "/inbox")
    headers = {"X-CSRF-Token": token}
    calls = [
        client.get(f"/api/messages/{an['id']}"),
        client.post(f"/api/messages/{an['id']}", json={"body": "x"}, headers=headers),
        client.patch(f"/api/messages/{an['id']}/{message_id}", json={"body": "x"}, headers=headers),
        client.delete(f"/api/messages/{an['id']}/{message_id}", headers=headers),
        client.put(f"/api/messages/{an['id']}/{message_id}/reaction", json={"emoji": "👍"}, headers=headers),
        client.delete(f"/api/messages/{an['id']}/{message_id}/reaction", headers=headers),
        client.post(f"/api/messages/{an['id']}/{message_id}/pin", headers=headers),
        client.delete(f"/api/messages/{an['id']}/{message_id}/pin", headers=headers),
        client.post(f"/api/messages/{an['id']}/read", headers=headers),
        client.post(f"/api/typing/{an['id']}", headers=headers),
    ]
    assert [resp.status_code for resp in calls] == [403] * len(calls)


def test_block_routes_need_csrf_and_update_the_blocked_page(client):
    an, binh = _pair()
    _login(client)

    assert client.post(f"/users/{binh['id']}/block").status_code == 400  # thiếu CSRF

    token = _csrf(client, f"/chat/{binh['id']}")
    assert client.post(f"/users/{binh['id']}/block", data={"csrf_token": token}).status_code == 302
    assert db.is_blocked_between(an["id"], binh["id"]) is True

    page = client.get("/blocked").get_data(as_text=True)
    assert "Trần Thị Bình" in page
    assert f"/users/{binh['id']}/unblock" in page

    token = _csrf(client, "/blocked")
    assert client.post(f"/users/{binh['id']}/unblock", data={"csrf_token": token}).status_code == 302
    assert db.is_blocked_between(an["id"], binh["id"]) is False
    assert "Trần Thị Bình" not in client.get("/blocked").get_data(as_text=True)


def test_block_race_with_invite_never_leaves_a_relationship():
    rounds = 15
    leftovers = 0
    unexpected: list[str] = []
    for index in range(rounds):
        first = make_user(f"blk-a-{index}@example.com", "A")
        second = make_user(f"blk-b-{index}@example.com", "B")
        barrier = threading.Barrier(2)

        def blocker() -> None:
            try:
                barrier.wait(timeout=10)
                db.block_user(first["id"], second["id"])
            except ValueError:
                pass
            except Exception as error:  # deadlock/lỗi khác: phải làm test đỏ
                unexpected.append(f"blocker: {type(error).__name__}: {error}")

        def inviter() -> None:
            try:
                barrier.wait(timeout=10)
                request_id = db.send_friend_request(second["id"], first["id"])
                db.accept_friend_request(first["id"], request_id)
            except ValueError:
                pass  # chặn trước -> không gửi được / không chấp nhận được
            except Exception as error:  # deadlock/lỗi khác: phải làm test đỏ
                unexpected.append(f"inviter: {type(error).__name__}: {error}")

        threads = [threading.Thread(target=blocker), threading.Thread(target=inviter)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()

        assert db.get_friend_request_between(first["id"], second["id"]) is None or (
            db.get_friend_request_between(first["id"], second["id"])["status"] == "pending"
        )
        with db.connection_scope() as conn, conn.cursor() as cursor:
            cursor.execute(
                "SELECT COUNT(*) FROM friend_requests WHERE status = 'accepted' AND "
                "((sender_id = %s AND recipient_id = %s) OR (sender_id = %s AND recipient_id = %s))",
                (first["id"], second["id"], second["id"], first["id"]),
            )
            if int(cursor.fetchone()[0]):
                leftovers += 1

    assert unexpected == [], f"lỗi không mong đợi trong luồng: {unexpected}"
    assert leftovers == 0, f"{leftovers}/{rounds} vòng còn quan hệ bạn bè sau khi chặn"


# --------------------------------------------------------------------------- #
# B2 — tìm người dùng
# --------------------------------------------------------------------------- #
def _search_user(**profile):
    defaults = dict(full_name="Người Tìm", native_language="Vietnamese", learning_language="English")
    defaults.update(profile)
    return defaults


def test_search_matches_name_and_location_but_not_email():
    searcher = make_user("searcher@example.com", "Người Tìm")
    target = make_user("an@example.com", "An Nguyễn", location="Hà Nội")
    make_user("email-only@example.com", "Không Liên Quan")

    by_name = db.search_users(searcher["id"], "An Nguyễn", 1)
    assert [u["id"] for u in by_name["users"]] == [target["id"]]

    by_location = db.search_users(searcher["id"], "Hà Nội", 1)
    assert [u["id"] for u in by_location["users"]] == [target["id"]]

    assert db.search_users(searcher["id"], "email-only", 1)["users"] == []


def test_search_escapes_like_wildcards_and_sql_payloads():
    searcher = make_user("searcher@example.com", "Người Tìm")
    make_user("a@example.com", "Bình thường")
    percent = make_user("b@example.com", "Một 100% thật")
    underscore = make_user("c@example.com", "Có __ hai gạch")

    assert [u["id"] for u in db.search_users(searcher["id"], "100%", 1)["users"]] == [percent["id"]]
    assert [u["id"] for u in db.search_users(searcher["id"], "__", 1)["users"]] == [underscore["id"]]

    for payload in ("' OR 1=1 --", "'; DROP TABLE users; --", "_%", "%_%"):
        result = db.search_users(searcher["id"], payload, 1)
        assert result["users"] == []  # không nổ, không trả cả bảng khi không ai khớp
    assert count_rows("users") == 4

    with pytest.raises(ValueError):
        db.search_users(searcher["id"], "%", 1)  # 1 ký tự: dưới giới hạn tối thiểu


def test_search_skips_self_unonboarded_and_blocked():
    searcher = make_user("searcher@example.com", "Tìm Kiếm")
    target = make_user("an@example.com", "Tìm Thấy")
    hidden = db.create_user("unonboarded@example.com", "hash", "Tìm Ẩn")  # chưa onboarding
    blocked = make_user("blocked@example.com", "Tìm Bị Chặn")
    db.block_user(blocked["id"], searcher["id"])

    ids = [u["id"] for u in db.search_users(searcher["id"], "Tìm", 1)["users"]]
    assert target["id"] in ids
    assert searcher["id"] not in ids
    assert hidden not in ids
    assert blocked["id"] not in ids


def test_search_paginates_twelve_per_page():
    searcher = make_user("searcher@example.com", "Người Tìm")
    for index in range(13):
        make_user(f"u{index}@example.com", f"Tìm Kiếm {index:02d}")

    first = db.search_users(searcher["id"], "Tìm Kiếm", 1)
    assert len(first["users"]) == 12
    assert first["has_more"] is True

    second = db.search_users(searcher["id"], "Tìm Kiếm", 2)
    assert len(second["users"]) == 1
    assert second["has_more"] is False


@pytest.mark.parametrize("query", ["page=abc", "page=-5", "page=99999999999", f"q={quote(chr(0))}"])
def test_search_page_survives_dirty_parameters(client, query):
    make_user("an@example.com", "An")
    _login(client)
    resp = client.get(f"/search?q=An&{query}")
    assert resp.status_code == 200, (query, resp.status_code)


def test_search_page_escapes_xss_in_names(client):
    make_user("an@example.com", "An")
    make_user("evil@example.com", '<script>alert("xss")</script>')
    _login(client)

    html = client.get("/search?q=" + quote('<script>')).get_data(as_text=True)
    assert '<script>alert("xss")</script>' not in html
    assert "&lt;script&gt;" in html


def test_search_rejects_a_too_short_or_nul_query(client):
    make_user("an@example.com", "An")
    _login(client)
    short = client.get("/search?q=a")
    assert short.status_code == 200
    assert "2 đến 50" in short.get_data(as_text=True)

    nul = client.get("/search?q=" + quote("a\x00b"))
    assert nul.status_code == 200
    assert "NUL" in nul.get_data(as_text=True) or "không hợp lệ" in nul.get_data(as_text=True)


# --------------------------------------------------------------------------- #
# B3 — ghim tin nhắn
# --------------------------------------------------------------------------- #
def test_both_sides_can_pin_and_unpin_is_idempotent():
    an, binh = _pair()
    message_id = db.send_message(an["id"], binh["id"], "ghim tôi")

    assert db.set_pinned(an["id"], binh["id"], message_id, True) is True
    assert db.set_pinned(an["id"], binh["id"], message_id, True) is True  # ghim lại: không đổi
    assert [m["id"] for m in db.get_pinned(binh["id"], an["id"])] == [message_id]

    assert db.set_pinned(binh["id"], an["id"], message_id, False) is True  # bên kia bỏ ghim
    assert db.get_pinned(an["id"], binh["id"]) == []
    assert db.set_pinned(binh["id"], an["id"], message_id, False) is True  # bỏ ghim lần nữa


def test_pin_cap_is_five_even_with_concurrent_writers():
    an, binh = _pair()
    message_ids = [db.send_message(an["id"], binh["id"], f"tin {i}") for i in range(12)]
    results: list[bool] = []
    unexpected: list[str] = []
    lock = threading.Lock()
    barrier = threading.Barrier(len(message_ids))

    def pin(message_id: int) -> None:
        try:
            barrier.wait(timeout=10)
            ok = db.set_pinned(an["id"], binh["id"], message_id, True)
        except ValueError:
            ok = False  # hết chỗ ghim là lỗi hợp lệ
        except Exception as error:
            with lock:
                unexpected.append(f"{type(error).__name__}: {error}")
            return
        with lock:
            results.append(ok)

    threads = [threading.Thread(target=pin, args=(mid,)) for mid in message_ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    pinned = db.get_pinned(an["id"], binh["id"])
    assert unexpected == [], f"lỗi không mong đợi trong luồng: {unexpected}"
    assert len(pinned) <= webapp.PIN_LIMIT
    assert len(pinned) == sum(1 for ok in results if ok)


def test_pin_rejects_recalled_and_foreign_messages():
    an, binh = _pair()
    chi = make_user("chi@example.com", "Chi")
    be_friends(an["id"], chi["id"])
    message_id = db.send_message(an["id"], binh["id"], "tin sắp thu hồi")
    db.delete_message(an["id"], binh["id"], message_id)

    assert db.set_pinned(an["id"], binh["id"], message_id, True) is False  # đã thu hồi
    assert db.set_pinned(an["id"], chi["id"], message_id, True) is False  # ngoài hội thoại
    assert db.get_pinned(an["id"], binh["id"]) == []


def test_pin_api_idor_and_stranger(client):
    an, binh = _pair()
    chi = make_user("chi@example.com", "Chi")
    be_friends(an["id"], chi["id"])
    message_id = db.send_message(an["id"], binh["id"], "BÍ-MẬT-của-An-và-Bình")

    # Chi là bạn của An nhưng không thuộc hội thoại An–Bình: 404, không lộ nội dung
    _login(client, "chi@example.com")
    token = _csrf(client, f"/chat/{an['id']}")
    resp = client.post(f"/api/messages/{an['id']}/{message_id}/pin", headers={"X-CSRF-Token": token})
    assert resp.status_code == 404
    assert "BÍ-MẬT" not in resp.get_data(as_text=True)

    # người lạ: 403
    stranger = make_user("stranger@example.com", "Người Lạ")
    outsider = webapp.app.test_client()
    _login(outsider, "stranger@example.com")
    token = _csrf(outsider, "/inbox")
    resp = outsider.post(f"/api/messages/{an['id']}/{message_id}/pin", headers={"X-CSRF-Token": token})
    assert resp.status_code == 403
    assert "BÍ-MẬT" not in resp.get_data(as_text=True)


def test_pin_api_returns_pinned_list_and_poll_carries_it(client):
    an, binh = _pair()
    message_id = db.send_message(an["id"], binh["id"], "ghim xong thấy ngay")
    _login(client)
    token = _csrf(client, f"/chat/{binh['id']}")

    pinned = client.post(f"/api/messages/{binh['id']}/{message_id}/pin", headers={"X-CSRF-Token": token})
    assert pinned.status_code == 200
    payload = pinned.get_json()
    assert payload["message"]["pinned"] is True
    assert [m["id"] for m in payload["pinned"]] == [message_id]

    poll = client.get(f"/api/messages/{binh['id']}")
    assert [m["id"] for m in poll.get_json()["pinned"]] == [message_id]

    unpinned = client.delete(f"/api/messages/{binh['id']}/{message_id}/pin", headers={"X-CSRF-Token": token})
    assert unpinned.status_code == 200
    assert unpinned.get_json()["pinned"] == []


def test_pinned_body_is_escaped_in_the_page(client):
    an, binh = _pair()
    payload = '<img src=x onerror=alert(1)>'
    message_id = db.send_message(an["id"], binh["id"], payload)
    db.set_pinned(an["id"], binh["id"], message_id, True)
    _login(client)

    html = client.get(f"/chat/{binh['id']}").get_data(as_text=True)
    assert payload not in html
    assert "&lt;img src=x onerror=alert(1)&gt;" in html


def test_pin_requires_csrf(client):
    an, binh = _pair()
    message_id = db.send_message(an["id"], binh["id"], "tin")
    _login(client)
    assert client.post(f"/api/messages/{binh['id']}/{message_id}/pin").status_code == 400
    assert db.get_pinned(an["id"], binh["id"]) == []


def test_pin_with_dirty_message_id_is_404_not_a_crash(client):
    """Ghim không có trường văn bản nào; id rác (NUL, chữ) rơi vào converter int -> 404."""
    from urllib.parse import quote

    an, binh = _pair()
    db.send_message(an["id"], binh["id"], "tin")
    _login(client)
    token = _csrf(client, f"/chat/{binh['id']}")

    for dirty in (quote("1\x00"), "abc", "1.5", "-1"):
        resp = client.post(
            f"/api/messages/{binh['id']}/{dirty}/pin", headers={"X-CSRF-Token": token}
        )
        assert resp.status_code in (404, 405), (dirty, resp.status_code)
    assert db.get_pinned(an["id"], binh["id"]) == []