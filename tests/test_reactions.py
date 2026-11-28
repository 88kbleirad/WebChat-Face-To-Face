"""Test tính năng cảm xúc tin nhắn (reaction emoji): tầng db và route /api/.../reaction.

Quy ước của tính năng:
- mỗi người chỉ có MỘT cảm xúc cho mỗi tin nhắn → thả emoji khác là đổi, DELETE là bỏ;
- chỉ hai người trong hội thoại thả được, và tin nhắn phải thuộc đúng hội thoại của URL;
- cảm xúc không tính vào số tin chưa đọc, và tin bị thu hồi thì mất cảm xúc.
"""

import re

import pytest
from conftest import be_friends, count_rows, make_user

import app as webapp
import db

CSRF_RE = re.compile(r'name="csrf-token" content="([^"]+)"')
PASSWORD = "matkhau123"


@pytest.fixture()
def client():
    webapp.app.config["TESTING"] = True
    with webapp.app.test_client() as test_client:
        yield test_client


def _csrf(client, path):
    """Lấy token CSRF từ meta của một trang (mô phỏng trình duyệt)."""
    match = CSRF_RE.search(client.get(path).get_data(as_text=True))
    assert match, f"không tìm thấy CSRF token khi mở {path}"
    return match.group(1)


def _login(client, email):
    token = _csrf(client, "/login")
    resp = client.post("/login", data={"email": email, "password": PASSWORD, "csrf_token": token})
    assert resp.status_code == 302, resp.status_code


def _json(client, method, path, payload, token_path):
    token = _csrf(client, token_path)
    return client.open(path, method=method, json=payload, headers={"X-CSRF-Token": token})


def _pair_with_message():
    an = make_user("an@example.com", "Nguyễn Văn An")
    binh = make_user("binh@example.com", "Trần Thị Bình")
    be_friends(an["id"], binh["id"])
    message_id = db.send_message(an["id"], binh["id"], "Chào Bình 👋")
    return an, binh, message_id


# --------------------------------------------------------------------------- #
# Tầng db
# --------------------------------------------------------------------------- #
def test_valid_reactions_cannot_break_the_group_concat_encoding():
    """Cột gộp mã hoá 'user_id:emoji' ngăn bằng ',' — emoji cho phép không được chứa 2 ký tự đó."""
    for emoji in db.VALID_REACTIONS:
        assert ":" not in emoji and "," not in emoji
    assert len(set(db.VALID_REACTIONS)) == len(db.VALID_REACTIONS)


def test_set_reaction_replaces_cannot_pile_up_and_removes():
    an, binh, message_id = _pair_with_message()

    assert db.set_reaction(an["id"], binh["id"], message_id, "👍") == [
        {"user_id": an["id"], "emoji": "👍"}
    ]
    # Thả emoji khác là ĐỔI, không thêm dòng (khoá chính message_id + user_id)
    assert db.set_reaction(an["id"], binh["id"], message_id, "🎉") == [
        {"user_id": an["id"], "emoji": "🎉"}
    ]
    assert count_rows("message_reactions") == 1

    # Người kia thả cùng tin: hai dòng, sắp theo user_id
    assert db.set_reaction(binh["id"], an["id"], message_id, "🔥") == [
        {"user_id": an["id"], "emoji": "🎉"},
        {"user_id": binh["id"], "emoji": "🔥"},
    ]
    assert count_rows("message_reactions") == 2

    assert db.remove_reaction(binh["id"], an["id"], message_id) == [
        {"user_id": an["id"], "emoji": "🎉"}
    ]
    # Bỏ lại khi không còn cảm xúc nào: vẫn trả về danh sách rỗng, không lỗi
    assert db.remove_reaction(binh["id"], an["id"], message_id) == [
        {"user_id": an["id"], "emoji": "🎉"}
    ]
    assert db.remove_reaction(an["id"], binh["id"], message_id) == []
    assert count_rows("message_reactions") == 0
    assert db.get_reactions(message_id) == []


def test_reactions_are_read_back_with_messages_and_poll_batch():
    an, binh, message_id = _pair_with_message()
    db.set_reaction(binh["id"], an["id"], message_id, "😂")

    row = db.get_message(message_id)
    assert db.parse_reactions(row["reactions_raw"]) == [{"user_id": binh["id"], "emoji": "😂"}]

    fetched = db.fetch_messages(an["id"], binh["id"])
    assert db.parse_reactions(fetched[0]["reactions_raw"]) == [{"user_id": binh["id"], "emoji": "😂"}]

    messages, _recent, _pinned = db.fetch_poll_batch(an["id"], binh["id"], after_id=0)
    assert db.parse_reactions(messages[0]["reactions_raw"]) == [{"user_id": binh["id"], "emoji": "😂"}]


def test_parse_reactions_ignores_empty_column():
    assert db.parse_reactions(None) == []
    assert db.parse_reactions("") == []


def test_reaction_only_inside_the_pair():
    an, binh, message_id = _pair_with_message()
    chi = make_user("chi@example.com", "Lê Thị Chi")
    other_pair = db.send_message(an["id"], chi["id"], "tin của cặp khác")

    # Người ngoài hội thoại: không thả được, không ghi gì
    assert db.set_reaction(chi["id"], binh["id"], message_id, "👍") is None
    assert count_rows("message_reactions") == 0

    # Tin nhắn của cặp an–chi không thả được qua hội thoại an–binh
    assert db.set_reaction(an["id"], binh["id"], other_pair, "👍") is None
    assert db.remove_reaction(an["id"], binh["id"], other_pair) is None
    assert count_rows("message_reactions") == 0


def test_reaction_rejects_unknown_message():
    an, binh, _message_id = _pair_with_message()
    assert db.set_reaction(an["id"], binh["id"], 999999, "👍") is None
    assert db.remove_reaction(an["id"], binh["id"], 999999) is None


@pytest.mark.parametrize("emoji", ["", "  ", "x", "🚀", "👍👍", ":👍", "👍,❤️", "<script>alert(1)</script>"])
def test_reaction_rejects_emoji_outside_the_allowed_list(emoji):
    an, binh, message_id = _pair_with_message()
    with pytest.raises(ValueError, match="emoji không hợp lệ"):
        db.set_reaction(an["id"], binh["id"], message_id, emoji)
    assert count_rows("message_reactions") == 0


@pytest.mark.parametrize("bad_id", ["1 OR 1=1", -1, 0, None])
def test_reaction_validates_ids(bad_id):
    an, binh, message_id = _pair_with_message()
    with pytest.raises(ValueError):
        db.set_reaction(an["id"], binh["id"], bad_id, "👍")
    with pytest.raises(ValueError):
        db.set_reaction(bad_id, binh["id"], message_id, "👍")
    # Tự thả cho mình (hai id trùng nhau) cũng là id không hợp lệ
    with pytest.raises(ValueError):
        db.set_reaction(an["id"], an["id"], message_id, "👍")


def test_recall_message_drops_its_reactions():
    an, binh, message_id = _pair_with_message()
    db.set_reaction(an["id"], binh["id"], message_id, "👍")
    db.set_reaction(binh["id"], an["id"], message_id, "❤️")
    assert count_rows("message_reactions") == 2

    assert db.delete_message(an["id"], binh["id"], message_id) is True
    assert count_rows("message_reactions") == 0
    assert db.get_reactions(message_id) == []


def test_reaction_on_recalled_message_is_rejected():
    an, binh, message_id = _pair_with_message()
    db.delete_message(an["id"], binh["id"], message_id)
    with pytest.raises(ValueError, match="thu hồi"):
        db.set_reaction(binh["id"], an["id"], message_id, "👍")


def test_reactions_do_not_count_as_unread():
    an, binh, message_id = _pair_with_message()
    db.mark_read(binh["id"], an["id"])
    before = db.count_unread(binh["id"])

    db.set_reaction(binh["id"], an["id"], message_id, "👍")
    db.set_reaction(an["id"], binh["id"], message_id, "🎉")

    assert db.count_unread(binh["id"]) == before == 0
    conversations = db.get_conversations(binh["id"])
    assert [c["unread"] for c in conversations] == [0]
    assert count_rows("message_reactions") == 2


# --------------------------------------------------------------------------- #
# Route /api/messages/<peer_id>/<message_id>/reaction
# --------------------------------------------------------------------------- #
def test_reaction_api_requires_login(client):
    _an, binh, message_id = _pair_with_message()
    path = f"/api/messages/{binh['id']}/{message_id}/reaction"
    # Phiên ẩn danh vẫn có CSRF token (trang /login phát token) nên đi qua được cổng CSRF
    token = _csrf(client, "/login")
    assert client.put(path, json={"emoji": "👍"}, headers={"X-CSRF-Token": token}).status_code == 401
    assert client.delete(path, headers={"X-CSRF-Token": token}).status_code == 401
    assert count_rows("message_reactions") == 0


def test_reaction_api_requires_csrf_token(client):
    an, binh, message_id = _pair_with_message()
    _login(client, "an@example.com")
    path = f"/api/messages/{binh['id']}/{message_id}/reaction"
    assert client.put(path, json={"emoji": "👍"}).status_code == 400
    assert client.delete(path).status_code == 400
    assert count_rows("message_reactions") == 0


def test_reaction_api_requires_friendship(client):
    _an, _binh, message_id = _pair_with_message()
    chi = make_user("chi@example.com", "Lê Thị Chi")
    _login(client, "an@example.com")
    resp = _json(client, "PUT", f"/api/messages/{chi['id']}/{message_id}/reaction", {"emoji": "👍"}, "/")
    assert resp.status_code == 403
    assert count_rows("message_reactions") == 0


@pytest.mark.parametrize("body", ["[1, 2]", '"abc"', "123", "true", "null", "", "{oops"])
def test_reaction_api_rejects_json_body_that_is_not_an_object(client, body):
    """Thân request phải là object JSON; kiểu khác là 400, không được 500."""
    an, binh, message_id = _pair_with_message()
    _login(client, "an@example.com")
    token = _csrf(client, f"/chat/{binh['id']}")

    resp = client.open(
        f"/api/messages/{binh['id']}/{message_id}/reaction",
        method="PUT",
        data=body,
        headers={"X-CSRF-Token": token},
        content_type="application/json",
    )

    assert resp.status_code == 400, resp.status_code
    assert resp.get_json()["error"]
    assert count_rows("message_reactions") == 0


def test_reaction_api_sets_changes_and_removes(client):
    an, binh, message_id = _pair_with_message()
    _login(client, "an@example.com")
    path = f"/api/messages/{binh['id']}/{message_id}/reaction"
    chat = f"/chat/{binh['id']}"

    resp = _json(client, "PUT", path, {"emoji": "👍"}, chat)
    assert resp.status_code == 200
    assert resp.get_json()["message"]["reactions"] == [{"user_id": an["id"], "emoji": "👍"}]

    # Đổi emoji: vẫn một dòng trong MySQL
    resp = _json(client, "PUT", path, {"emoji": "😂"}, chat)
    assert resp.get_json()["message"]["reactions"] == [{"user_id": an["id"], "emoji": "😂"}]
    assert count_rows("message_reactions") == 1

    resp = _json(client, "DELETE", path, None, chat)
    assert resp.status_code == 200
    assert resp.get_json()["message"]["reactions"] == []
    # Bỏ lần nữa vẫn là 200 (không có gì để bỏ)
    assert _json(client, "DELETE", path, None, chat).status_code == 200
    assert count_rows("message_reactions") == 0


def test_reaction_api_rejects_bad_input_and_foreign_messages(client):
    an, binh, message_id = _pair_with_message()
    chi = make_user("chi@example.com", "Lê Thị Chi")
    foreign_id = db.send_message(an["id"], chi["id"], "tin của cặp khác")
    _login(client, "an@example.com")
    chat = f"/chat/{binh['id']}"

    bad = _json(client, "PUT", f"/api/messages/{binh['id']}/{message_id}/reaction", {"emoji": "🚀"}, chat)
    assert bad.status_code == 400
    empty = _json(client, "PUT", f"/api/messages/{binh['id']}/{message_id}/reaction", {}, chat)
    assert empty.status_code == 400
    unknown = _json(client, "PUT", f"/api/messages/{binh['id']}/999999/reaction", {"emoji": "👍"}, chat)
    assert unknown.status_code == 404
    foreign = _json(client, "PUT", f"/api/messages/{binh['id']}/{foreign_id}/reaction", {"emoji": "👍"}, chat)
    assert foreign.status_code == 404
    assert count_rows("message_reactions") == 0


def test_reaction_api_hides_reactions_of_recalled_message(client):
    an, binh, message_id = _pair_with_message()
    db.set_reaction(binh["id"], an["id"], message_id, "👍")
    _login(client, "an@example.com")
    wait = _json(client, "DELETE", f"/api/messages/{binh['id']}/{message_id}", None, f"/chat/{binh['id']}")
    assert wait.status_code == 200
    assert wait.get_json()["message"]["reactions"] == []

    polled = client.get(f"/api/messages/{binh['id']}?after=0").get_json()
    assert polled["messages"][0]["reactions"] == []
    assert count_rows("message_reactions") == 0


def test_chat_page_and_poll_show_reactions_of_both_people(client):
    an, binh, message_id = _pair_with_message()
    db.set_reaction(an["id"], binh["id"], message_id, "👍")
    db.set_reaction(binh["id"], an["id"], message_id, "❤️")

    _login(client, "an@example.com")
    html = client.get(f"/chat/{binh['id']}").get_data(as_text=True)
    assert f'data-reactions="{an["id"]}:👍,{binh["id"]}:❤️"' in html
    assert "reaction-chip" in html and "👍" in html and "❤️" in html

    data = client.get(f"/api/messages/{binh['id']}?after={message_id - 1}").get_json()
    assert data["messages"][0]["reactions"] == [
        {"user_id": an["id"], "emoji": "👍"},
        {"user_id": binh["id"], "emoji": "❤️"},
    ]
