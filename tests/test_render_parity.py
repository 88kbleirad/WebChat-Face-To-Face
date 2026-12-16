"""Keep server-rendered chat history and client-rendered API arrivals equivalent."""

import struct
import zlib

import db
from conftest import be_friends, make_user
from test_realtime_browser import (  # reuse the real app and Chromium fixtures
    _login,
    browser,  # noqa: F401
    live_server,  # noqa: F401
)


def _png(width, height):
    def chunk(kind, payload):
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    # A valid image without a Pillow dependency or a checked-in binary fixture.
    row = b"\x00" + b"\x36\x79\xb2" * width
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(row * height))
        + chunk(b"IEND", b"")
    )


def _seed_conversation(upload_dir):
    an = {**make_user("parity-an@example.com", "Nguyễn Văn An"), "email": "parity-an@example.com"}
    binh = {**make_user("parity-binh@example.com", "Trần Thị Bình"), "email": "parity-binh@example.com"}
    a, b = an["id"], binh["id"]
    be_friends(a, b)
    ids = {}

    def send(name, sender, recipient, text, reply_to=None):
        ids[name] = db.send_message(sender, recipient, text, reply_to_id=reply_to)
        return ids[name]

    send("outgoing", a, b, "Xin chào <b> & \"bạn\" 👋\nDòng thứ hai")
    send("incoming", b, a, "  Nội dung   có khoảng trắng\nở hai dòng  ")
    edited = send("edited_pinned", a, b, "Nội dung ban đầu")
    assert db.edit_message(a, b, edited, "Đã sửa <script> & tiếng Việt")
    assert db.set_pinned(a, b, edited, True)
    assert db.mark_delivered(edited, b)
    assert db.set_reaction(a, b, edited, "❤️") is not None
    assert db.set_reaction(b, a, edited, "❤️") is not None

    reacted = send("separate_reactions", b, a, "Hai cảm xúc khác nhau")
    assert db.set_reaction(a, b, reacted, "👍") is not None
    assert db.set_reaction(b, a, reacted, "😂") is not None
    assert db.mark_delivered(reacted, a)
    send("reply_to_text", b, a, "Trả lời tin đã sửa", edited)

    recalled = send("recalled_original", b, a, "Nội dung riêng tư sẽ thu hồi")
    send("reply_to_recalled", a, b, "Trả lời vẫn còn sau khi gốc thu hồi", recalled)
    assert db.delete_message(b, a, recalled)

    deleted_reply = send("deleted_reply", a, b, "Thu hồi câu trả lời", reacted)
    assert db.edit_message(a, b, deleted_reply, "Câu trả lời đã sửa rồi thu hồi")
    assert db.set_pinned(a, b, deleted_reply, True)
    assert db.set_reaction(b, a, deleted_reply, "👍") is not None
    assert db.delete_message(a, b, deleted_reply)

    # Landscape, portrait and small images exercise scaling and no upscaling;
    # an older attachment with no stored dimensions must omit width/height.
    image_sizes = {
        "landscape": (800, 200, (400, 100)),
        "portrait": (200, 800, (75, 300)),
        "small": (32, 18, (32, 18)),
        "legacy_image": (None, None, None),
    }
    for index, (name, (width, height, _display)) in enumerate(image_sizes.items()):
        content = _png(width or 16, height or 12)
        filename = f"parity-{name}.png"
        (upload_dir / filename).write_bytes(content)
        sender, recipient = (a, b) if index % 2 == 0 else (b, a)
        ids[name] = db.send_image_message(
            sender, recipient, filename, "image/png", len(content),
            width=width, height=height,
        )
    send("reply_to_image", b, a, "Trả lời ảnh không có chú thích", ids["landscape"])

    # Stable display time, independent of wall clock and local midnight.
    with db.connection_scope() as conn, conn.cursor() as cursor:
        cursor.executemany(
            "UPDATE messages SET created_at = %s WHERE id = %s",
            [("2026-06-15 09:07:00", message_id) for message_id in ids.values()],
        )
        conn.commit()
    return (an, binh), ids, image_sizes


# Parse the HTTP response in a detached document: app.js image wrappers, lightbox
# controls and live read receipts must not mutate either side of the comparison.
# data-signature is a client-only cache, not an attribute consumed by the user.
_COMPARE_BUBBLES = """async ({html, messages, meId}) => {
    const {bubble} = await import('/static/js/chat/render.js');
    const documentFromServer = new DOMParser().parseFromString(html, 'text/html');
    const normalize = text => text.replace(/\\s+/gu, ' ').trim();
    const snapshot = node => ({
        tag: node.localName,
        attributes: Object.fromEntries(Array.from(node.attributes)
            .filter(attribute => attribute.name !== 'data-signature')
            .map(attribute => [attribute.name, attribute.name === 'class'
                ? Array.from(node.classList).sort().join(' ')
                : attribute.value])
            .sort(([left], [right]) => left.localeCompare(right))),
        text: normalize(Array.from(node.childNodes)
            .filter(child => child.nodeType === Node.TEXT_NODE)
            .map(child => child.textContent).join('')),
        children: Array.from(node.children).map(snapshot),
    });
    return {
        serverIds: Array.from(documentFromServer.querySelectorAll('#bubbles > .msg'))
            .map(node => Number(node.dataset.id)),
        pairs: messages.map(message => ({
            id: message.id,
            server: snapshot(documentFromServer.querySelector(
                `#bubbles > .msg[data-id="${message.id}"]`)),
            client: snapshot(bubble(message, meId)),
        })),
    };
}"""


def _with_class(tree, name):
    found = []
    if name in tree["attributes"].get("class", "").split():
        found.append(tree)
    for child in tree["children"]:
        found.extend(_with_class(child, name))
    return found


def test_server_and_api_bubbles_have_the_same_meaningful_dom(
    browser, live_server, tmp_path, monkeypatch,
):
    monkeypatch.setenv("UPLOAD_DIR", str(tmp_path))
    users, ids, image_sizes = _seed_conversation(tmp_path)
    names = {message_id: name for name, message_id in ids.items()}

    # Each participant sees both sides of the conversation. In particular the
    # same reaction changes its "mine" title, and delivery is sender-only.
    for viewer, peer in (users, users[::-1]):
        context = browser.new_context()
        try:
            page = context.new_page()
            _login(page, live_server, viewer["email"])
            response = context.request.get(f"{live_server}/chat/{peer['id']}")
            assert response.status == 200
            html = response.text()
            response = context.request.get(f"{live_server}/api/messages/{peer['id']}?after=0")
            assert response.status == 200
            messages = response.json()["messages"]
            assert {message["id"] for message in messages} == set(ids.values())
            comparison = page.evaluate(
                _COMPARE_BUBBLES,
                {"html": html, "messages": messages, "meId": viewer["id"]},
            )
            assert comparison["serverIds"] == [message["id"] for message in messages]
            trees = {}
            for pair in comparison["pairs"]:
                name = names[pair["id"]]
                assert pair["server"] == pair["client"], (
                    f"{name}, viewer={viewer['email']}: server/client DOM differs"
                )
                trees[name] = pair["server"]

            # Anchor the comparison in visible behavior as well as equality.
            for message in messages:
                tree = trees[names[message["id"]]]
                attrs = tree["attributes"]
                mine = message["sender_id"] == viewer["id"]
                assert attrs["role"] == "listitem"
                assert attrs["tabindex"] == "0"
                assert ("msg-me" in attrs["class"].split()) == mine
                assert _with_class(tree, "meta")[0]["text"] == "15/06/2026 09:07"
                for button in _with_class(tree, "mini") + _with_class(tree, "reaction-chip"):
                    assert button["attributes"]["tabindex"] == "-1"
                delivered = _with_class(tree, "delivered-mark")[0]
                assert ("hidden" not in delivered["attributes"]) == (mine and message["delivered"])
                assert "hidden" in _with_class(tree, "seen-mark")[0]["attributes"]
                if message["deleted"]:
                    assert _with_class(tree, "text")[0]["text"] == "Tin nhắn đã bị thu hồi"
                    assert not _with_class(tree, "msg-actions")
                    assert not _with_class(tree, "reactions")
                    assert not _with_class(tree, "msg-image")
                else:
                    assert bool(_with_class(tree, "act-edit")) == mine
                    assert bool(_with_class(tree, "act-del")) == mine

            assert _with_class(trees["reply_to_recalled"], "reply-text")[0]["text"] == "Tin nhắn đã bị thu hồi"
            assert _with_class(trees["reply_to_image"], "reply-text")[0]["text"] == "📷 Ảnh"
            assert _with_class(trees["reply_to_text"], "reply-text")[0]["text"] == "Đã sửa <script> & tiếng Việt"
            for name, (_width, _height, display) in image_sizes.items():
                attrs = _with_class(trees[name], "msg-image")[0]["attributes"]
                if display is None:
                    assert "width" not in attrs and "height" not in attrs
                else:
                    assert (attrs["width"], attrs["height"]) == tuple(map(str, display))
            shared_reaction = _with_class(trees["edited_pinned"], "reaction-chip")
            assert len(shared_reaction) == 1
            assert shared_reaction[0]["text"] == "❤️ 2"
            assert shared_reaction[0]["attributes"]["title"] == "Bạn và người kia"
        finally:
            context.close()
