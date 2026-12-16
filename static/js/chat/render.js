/* Tầng vẽ của trang chat — chỉ tạo/sửa DOM, không gọi mạng.
 *
 * Mọi hàm nhận `view = {dom, state}` (xem boot.js) để không có biến toàn cục ẩn.
 * Giao diện ở đây phải khớp macro `message_bubble` trong templates/_macros.html:
 * tests/test_render_parity.py so từng lớp/thuộc tính của hai đường vẽ.
 */

import { noteMessage, notePrepended } from "./store.js";

const ZOOM_HINT = "Xem lớn ảnh đính kèm";

export function createDom() {
  return {
    box: document.getElementById("messages"),
    list: document.getElementById("bubbles"),
    form: document.getElementById("chat-form"),
    input: document.getElementById("chat-input"),
    sendBtn: document.getElementById("send-btn"),
    loadMore: document.getElementById("load-more"),
    loading: document.getElementById("chat-loading"),
    banner: document.getElementById("compose-banner"),
    bannerText: document.getElementById("banner-text"),
    bannerCancel: document.getElementById("banner-cancel"),
    typingEl: document.getElementById("peer-typing"),
    onlineEl: document.getElementById("peer-online"),
    errorEl: document.getElementById("chat-error"),
    connectionEl: document.getElementById("chat-connection"),
    liveEl: document.getElementById("chat-live"),
    pinnedBar: document.getElementById("pinned-bar"),
    pinnedList: document.getElementById("pinned-list"),
    imageInput: document.getElementById("image-input"),
    imageBtn: document.getElementById("image-btn"),
  };
}

/* ---------------------------------------------------------------- dấu vân tay -- */

/* Cảm xúc là một phần "dấu vân tay" của bong bóng: đổi cảm xúc thì phải vẽ lại.
   Chuỗi này phải khớp data-reactions do macro message_bubble in ra. */
export function reactionsKey(message) {
  return (message.reactions || [])
    .map((reaction) => `${reaction.user_id}:${reaction.emoji}`)
    .join(",");
}

export function signature(message) {
  return [
    String(message.sender_id),
    message.deleted ? "" : message.body,
    message.edited ? "1" : "0",
    message.deleted ? "1" : "0",
    message.pinned ? "1" : "0",
    String(message.reply_to ? message.reply_to.id : 0),
    String(message.attachment ? message.attachment.id : 0),
    reactionsKey(message),
    message.delivered ? "1" : "0",
  ].join("|");
}

export function currentSignature(node) {
  if (node.dataset.signature) return node.dataset.signature;
  const body = node.dataset.deleted === "1" ? "" : node.querySelector(".text").textContent;
  return [
    node.dataset.sender,
    body,
    node.dataset.edited,
    node.dataset.deleted,
    node.dataset.pinned || "0",
    node.dataset.reply,
    node.dataset.attachment || "0",
    node.dataset.reactions || "",
    node.dataset.delivered || "0",
  ].join("|");
}

/* ------------------------------------------------------------------- bong bóng -- */

export function bubble(message, meId) {
  const mine = message.sender_id === meId;
  const el = document.createElement("div");
  el.className = `msg ${mine ? "msg-me" : "msg-them"}${message.deleted ? " is-deleted" : ""}`;
  if (message.pinned) el.classList.add("is-pinned");
  // Một điểm dừng Tab cho cả bong bóng; nút bên trong nhận tabindex="-1" (xem _macros.html).
  el.tabIndex = 0;
  el.setAttribute("role", "listitem");
  el.setAttribute("aria-label", bubbleLabel(message, mine));
  el.dataset.id = message.id;
  el.dataset.sender = message.sender_id;
  el.dataset.edited = message.edited ? "1" : "0";
  el.dataset.deleted = message.deleted ? "1" : "0";
  el.dataset.pinned = message.pinned ? "1" : "0";
  el.dataset.delivered = message.delivered ? "1" : "0";
  el.dataset.reply = message.reply_to ? message.reply_to.id : 0;
  el.dataset.attachment = message.attachment ? message.attachment.id : 0;
  el.dataset.reactions = reactionsKey(message);
  el.dataset.signature = signature(message);

  if (message.reply_to) {
    const quote = document.createElement("div");
    quote.className = "reply-quote";
    const who = document.createElement("span");
    who.className = "reply-who";
    who.textContent = message.reply_to.sender_id === meId ? "Bạn" : "Họ";
    const quoted = document.createElement("span");
    quoted.className = "reply-text";
    quoted.textContent = message.reply_to.deleted
      ? "Tin nhắn đã bị thu hồi"
      : message.reply_to.body || (message.reply_to.has_image ? "📷 Ảnh" : "");
    quote.append(who, quoted);
    el.append(quote);
  }

  if (message.attachment && !message.deleted) {
    const image = document.createElement("img");
    image.className = "msg-image";
    image.alt = "Ảnh đính kèm";
    image.loading = "lazy";
    image.decoding = "async";
    // Cùng kích thước hiển thị với macro message_bubble (server tính display_*): phải có
    // width/height để trình duyệt chừa chỗ trước khi ảnh tải xong (không giật bố cục).
    if (message.attachment.display_width && message.attachment.display_height) {
      image.width = message.attachment.display_width;
      image.height = message.attachment.display_height;
    }
    image.title = ZOOM_HINT;
    image.src = message.attachment.url || `/media/${message.attachment.id}`;
    el.append(image);
  }

  const text = document.createElement("div");
  text.className = "text";
  text.textContent = message.deleted ? "Tin nhắn đã bị thu hồi" : message.body;

  const meta = document.createElement("div");
  meta.className = "meta";
  meta.textContent = message.created_at_display || "";
  if (message.edited) {
    const edited = document.createElement("span");
    edited.className = "edited-mark";
    edited.textContent = "· đã chỉnh sửa";
    meta.append(edited);
  }
  // "Đã nhận" CHỈ hiện khi server có bằng chứng: người nhận đã ack qua socket
  // (cột messages.delivered_at). Không ack thì không tuyên bố gì.
  const delivered = document.createElement("span");
  delivered.className = "delivered-mark";
  delivered.textContent = "· Đã nhận";
  delivered.hidden = !(mine && message.delivered);
  meta.append(delivered);
  const seen = document.createElement("span");
  seen.className = "seen-mark";
  seen.textContent = "· Đã xem";
  seen.hidden = true;
  meta.append(seen);

  el.append(text, meta);

  if (!message.deleted) {
    const reactions = document.createElement("div");
    reactions.className = "reactions";
    chipList(message.reactions || []).forEach((chip) => {
      reactions.append(reactionChip(chip, meId));
    });
    const actions = document.createElement("div");
    actions.className = "msg-actions";
    actions.append(actionButton("act-reply", "Trả lời"), actionButton("act-react", "Cảm xúc"));
    actions.append(actionButton("act-pin", message.pinned ? "Bỏ ghim" : "Ghim"));
    if (mine) {
      actions.append(actionButton("act-edit", "Sửa"), actionButton("act-del", "Thu hồi"));
    }
    el.append(reactions, actions);
  }
  return el;
}

function bubbleLabel(message, mine) {
  const parts = [`Tin nhắn ${mine ? "của bạn" : "của người kia"}`];
  const display = message.created_at_display || "";
  const time = display.match(/(\d{1,2}:\d{2})/);
  if (time) parts.push(time[1]);
  if (message.pinned) parts.push("đã ghim");
  if (message.edited) parts.push("đã chỉnh sửa");
  if (message.deleted) parts.push("đã thu hồi");
  return parts.join(", ");
}

// Gộp cảm xúc theo emoji: mỗi emoji một chip, kèm danh sách người đã thả
export function chipList(reactions) {
  const chips = [];
  reactions.forEach((reaction) => {
    let chip = null;
    chips.forEach((candidate) => {
      if (!chip && candidate.emoji === reaction.emoji) chip = candidate;
    });
    if (!chip) {
      chip = { emoji: reaction.emoji, users: [] };
      chips.push(chip);
    }
    chip.users.push(reaction.user_id);
  });
  return chips;
}

function reactionChip(chip, meId) {
  const mine = chip.users.indexOf(meId) >= 0;
  const button = document.createElement("button");
  button.type = "button";
  button.className = `reaction-chip${mine ? " mine" : ""}`;
  button.dataset.emoji = chip.emoji;
  button.tabIndex = -1;
  button.title = chip.users.length > 1 ? "Bạn và người kia" : mine ? "Bạn" : "Người kia";
  button.textContent = `${chip.emoji} ${chip.users.length}`;
  return button;
}

function actionButton(cls, label) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = `mini ${cls}`;
  button.tabIndex = -1;
  button.textContent = label;
  return button;
}

/* Bong bóng "đang gửi": CỐ Ý không có data-id (server chưa xác nhận) nên không đụng
   lastId/firstId và không ảnh hưởng phân trang. */
export function pendingNode(opId, body) {
  const el = document.createElement("div");
  el.className = "msg msg-me pending";
  el.dataset.op = opId;
  el.dataset.draft = body;
  const text = document.createElement("div");
  text.className = "text";
  text.textContent = body;
  const meta = document.createElement("div");
  meta.className = "meta";
  const state = document.createElement("span");
  state.className = "state-mark";
  state.textContent = "đang gửi…";
  meta.append(state);
  const retry = document.createElement("button");
  retry.type = "button";
  retry.className = "mini act-retry";
  retry.textContent = "Thử lại";
  retry.hidden = true;
  el.append(text, meta, retry);
  return el;
}

/* ------------------------------------------------------------- tìm & cuộn ------- */

export function existing(list, id) {
  return list.querySelector(`.msg[data-id="${id}"]`);
}

export function pendingOf(list, opId) {
  return list.querySelector(`.msg[data-op="${opId}"]`);
}

export function atBottom(box) {
  return box.scrollHeight - box.scrollTop - box.clientHeight < 60;
}

export function scrollDown(box) {
  box.scrollTop = box.scrollHeight;
}

function dropEmptyState() {
  const empty = document.getElementById("empty-chat");
  if (empty) empty.remove();
}

/* ------------------------------------------------------- thêm / cập nhật tin ---- */

/* Chèn tin mới vào cuối; trả về true nếu thật sự thêm mới. */
export function append(view, message) {
  const { dom, state } = view;
  const node = existing(dom.list, message.id);
  if (node) {
    sync(view, node, message);
    return false;
  }
  dropEmptyState();
  const wasAtBottom = atBottom(dom.box);
  dom.list.append(bubble(message, state.meId));
  noteMessage(state, message);
  if (wasAtBottom) scrollDown(dom.box);
  return true;
}

/* Chèn tin cũ lên đầu (phân trang ngược); trả về true nếu thật sự thêm. */
export function prepend(view, message) {
  const { dom, state } = view;
  if (existing(dom.list, message.id)) return false;
  dropEmptyState();
  dom.list.prepend(bubble(message, state.meId));
  notePrepended(state, message);
  return true;
}

/* Cập nhật bong bóng đã có khi tin bị sửa / thu hồi / đổi cảm xúc. */
export function sync(view, node, message) {
  if (currentSignature(node) === signature(message)) return;
  const active = document.activeElement;
  const hadFocus = node.contains(active);
  const action = hadFocus && active !== node ? active.className.split(" ").find((name) => name.startsWith("act-")) : null;
  const replacement = bubble(message, view.state.meId);
  node.replaceWith(replacement);
  if (hadFocus) {
    const control = action ? replacement.querySelector(`.${action}`) : null;
    (control || replacement).focus({ preventScroll: true });
  }
}

export function syncExisting(view, message) {
  const node = existing(view.dom.list, message.id);
  if (node) sync(view, node, message);
}

/* ---------------------------------------------------------------- thanh trạng thái */

export function setTyping(view, isTyping) {
  view.dom.typingEl.hidden = !isTyping;
}

export function setConnection(view, text) {
  view.dom.connectionEl.textContent = text;
}

export function setOnline(view, isOnline) {
  view.dom.onlineEl.hidden = !isOnline;
}

export function showError(view, text) {
  view.dom.errorEl.textContent = `Lỗi: ${text}`;
  view.dom.errorEl.hidden = false;
}

export function clearError(view) {
  view.dom.errorEl.hidden = true;
}

/* Thông báo cho trình đọc màn hình (vùng aria-live ẩn). Không đổi giao diện. */
export function announce(view, text) {
  if (!view.dom.liveEl) return;
  view.dom.liveEl.textContent = text;
}

/* Hiện "Đã xem" ở tin cuối cùng mà người kia đã đọc. */
export function applySeen(view, peerLastReadId) {
  const { dom, state } = view;
  if (peerLastReadId) state.peerLastRead = peerLastReadId;
  const mine = Array.from(dom.list.querySelectorAll(".msg-me"));
  mine.forEach((node) => {
    node.classList.toggle("seen", Number(node.dataset.id) <= state.peerLastRead);
  });
  dom.list.querySelectorAll(".seen-mark").forEach((mark) => {
    mark.hidden = true;
  });
  const seenNodes = mine.filter((node) => node.classList.contains("seen"));
  if (seenNodes.length) {
    const mark = seenNodes[seenNodes.length - 1].querySelector(".seen-mark");
    if (mark) mark.hidden = false;
  }
}

/* Thanh "Đã ghim": dựng lại mỗi lần server trả về danh sách ghim mới. */
export function renderPinned(view, items) {
  const { pinnedBar, pinnedList } = view.dom;
  if (!pinnedBar || !pinnedList) return;
  while (pinnedList.firstChild) pinnedList.removeChild(pinnedList.firstChild);
  (items || []).forEach((message) => {
    const li = document.createElement("li");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "mini pinned-jump";
    button.dataset.id = message.id;
    button.textContent = message.deleted ? "Tin nhắn đã bị thu hồi" : message.body;
    li.append(button);
    pinnedList.append(li);
  });
  pinnedBar.hidden = !(items && items.length);
}

/* ------------------------------------------------------------------ cảm xúc ------ */

/* Đọc chuỗi data-reactions ("user_id:emoji,...") của một bong bóng. */
export function parsedReactions(node) {
  const raw = node.dataset.reactions || "";
  if (!raw) return [];
  return raw.split(",").map((item) => {
    const cut = item.indexOf(":");
    return { user_id: Number(item.slice(0, cut)), emoji: item.slice(cut + 1) };
  });
}

export function myReactionOf(node, meId) {
  const mine = parsedReactions(node).filter((reaction) => reaction.user_id === meId);
  return mine.length ? mine[0].emoji : "";
}

/* Bảng chọn emoji: mở/đóng trong chính bong bóng; trả về node đã tạo (null nếu đóng). */
export function togglePicker(view, node) {
  const open = node.querySelector(".reaction-picker");
  if (open) {
    open.remove();
    return null;
  }
  const picker = document.createElement("div");
  picker.className = "reaction-picker";
  view.state.emojis.forEach((emoji) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "mini pick-emoji";
    button.dataset.emoji = emoji;
    button.tabIndex = -1;
    button.textContent = emoji;
    picker.append(button);
  });
  node.querySelector(".reactions").append(picker);
  return picker;
}

/* ------------------------------------------------------- bàn phím & trạng thái --- */

/* Các nút bên trong một bong bóng, theo đúng thứ tự hiển thị. */
export function controlsIn(node) {
  return Array.from(node.querySelectorAll(".msg-image.can-zoom, .msg-image-retry, .reactions button, .msg-actions button"));
}

export function focusFirstControl(node) {
  const controls = controlsIn(node);
  if (!controls.length) return false;
  controls[0].focus();
  return true;
}

/* Di chuyển giữa các nút trong MỘT bong bóng bằng ←/→/Home/End. */
export function moveFocus(node, current, key) {
  const controls = controlsIn(node);
  const index = controls.indexOf(current);
  if (index < 0) return;
  let next = index;
  if (key === "ArrowRight") next = (index + 1) % controls.length;
  else if (key === "ArrowLeft") next = (index - 1 + controls.length) % controls.length;
  else if (key === "Home") next = 0;
  else if (key === "End") next = controls.length - 1;
  controls[next].focus();
}

/* Nút "Tải tin cũ hơn": báo đang tải bằng aria-busy (không đổi chữ nút). */
export function setLoadMoreBusy(dom, busy, hasMore) {
  if (!dom.loadMore) return;
  dom.loadMore.setAttribute("aria-busy", busy ? "true" : "false");
  dom.box.setAttribute("aria-busy", busy ? "true" : "false");
  if (dom.loading) dom.loading.hidden = !busy;
  dom.loadMore.disabled = !!busy;
  if (busy) dom.loadMore.textContent = "Đang tải…";
  else dom.loadMore.textContent = "Tải tin cũ hơn";
  if (!busy) dom.loadMore.hidden = !hasMore;
}
